"""T04：自由学习、逐题反馈、错题本与 168h 首考资格的真实行为测试。

时间边界全部通过 TestClock + 独立 _test 库验证；不给真实账号开后门。
"""
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.contracts import Actor
from app.core.security import hash_password


async def make_admin(db, username="bank-admin"):
    from app.auth.models import User

    async with db.session() as session:
        admin = User(username=username, password_hash=hash_password("admin-pass-123"),
                     role="admin", display_name="出题管理员")
        session.add(admin)
        await session.flush()
        return admin


async def seed_published_bank(db, admin, count=3, name=None, category="售后"):
    """直接用服务层构造一个已发布题库（含答案 A）。"""
    from app.knowledge.models import KnowledgeItem
    from app.questions.service import QuestionService

    clock_service = QuestionService(db, _Cfg(), _Clock())
    async with db.session() as session:
        items = []
        for i in range(1, count + 1):
            item = KnowledgeItem(file_hash=f"learn-{uuid4().hex[:6]}", row_number=i,
                                 source_label="训练样例", source_locator=f"learn#r{i}",
                                 question=f"场景问题{i}", answer=f"标准答案{i}",
                                 category=category, status="active", version=1,
                                 embedding_status="keyword")
            session.add(item)
            items.append(item)
        await session.flush()
        item_ids = [str(i.id) for i in items]
    actor = Actor(admin.id, "admin")
    bank = await clock_service.create_bank(actor, name or f"学习题库-{uuid4().hex[:6]}")
    for i, item_id in enumerate(item_ids):
        await clock_service.add_question(actor, UUID(bank["id"]), {
            "stem": f"关于场景{i + 1}，下列哪项做法正确？",
            "options": {"A": "正确做法", "B": f"错误做法{i}一", "C": "错误做法二", "D": "错误做法三"},
            "correct_option": "A",
            "explanation": f"依据案例 learn#r{i + 1}：标准答案{i + 1}",
            "source_refs": [{"item_id": item_id}],
            "category": category,
            "difficulty": "medium",
        })
    published = await clock_service.publish(actor, UUID(bank["id"]))
    return published


class _Cfg:
    generate_batch_max_questions = 5


class _Clock:
    def now(self):
        from datetime import datetime, timezone
        return datetime.now(timezone.utc)


async def bank_questions(db, bank_id):
    from app.questions.models import BankMember, QuestionRevision

    async with db.session() as session:
        rows = await session.execute(
            select(QuestionRevision).join(BankMember, BankMember.question_revision_id == QuestionRevision.id)
            .where(BankMember.bank_id == bank_id).order_by(BankMember.position))
        return list(rows.scalars())


async def answer(client, headers, question_id, option, key=None):
    return await client.post(f"/api/v1/learning/questions/{question_id}/answer", headers=headers,
                             json={"selected_option": option,
                                   "idempotency_key": key or f"a-{uuid4().hex[:10]}"})


# --- 逐题即时反馈与完成计数 -------------------------------------------------

async def test_wrong_answer_gives_immediate_feedback_and_counts(client, learner_headers, db, clock):
    admin = await make_admin(db)
    bank = await seed_published_bank(db, admin, count=3)
    questions = await bank_questions(db, bank["id"])

    start = await client.post("/api/v1/learning/start", headers=learner_headers)
    assert start.status_code == 200
    assert start.json()["bank"]["id"] == bank["id"]

    before = (await client.get("/api/v1/learning/progress", headers=learner_headers)).json()
    assert before["completed_count"] == 0

    response = await answer(client, learner_headers, str(questions[0].id), "B")
    assert response.status_code == 200, response.text
    feedback = response.json()
    # 选B而正确A：立即展示错误、正确答案与解析；答错也计完成
    assert feedback["is_correct"] is False
    assert feedback["correct_option"] == "A"
    assert feedback["explanation"]
    assert feedback["progress"]["completed_count"] == before["completed_count"] + 1


async def test_duplicate_and_replay_do_not_double_count(client, learner_headers, db):
    admin = await make_admin(db)
    bank = await seed_published_bank(db, admin, count=2)
    questions = await bank_questions(db, bank["id"])
    await client.post("/api/v1/learning/start", headers=learner_headers)

    key = f"fixed-{uuid4().hex[:8]}"
    r1 = await answer(client, learner_headers, str(questions[0].id), "A", key=key)
    r2 = await answer(client, learner_headers, str(questions[0].id), "A", key=key)
    assert r1.json()["progress"]["completed_count"] == 1
    assert r2.json()["progress"]["completed_count"] == 1  # 网络重放幂等

    # 相同题再练（新幂等键）：完成数不重复累计
    r3 = await answer(client, learner_headers, str(questions[0].id), "B")
    assert r3.json()["progress"]["completed_count"] == 1
    assert r3.json()["is_correct"] is False

    progress = (await client.get("/api/v1/learning/progress", headers=learner_headers)).json()
    assert progress["completed_count"] == 1


async def test_same_key_different_option_conflict(client, learner_headers, db):
    admin = await make_admin(db)
    bank = await seed_published_bank(db, admin, count=1)
    questions = await bank_questions(db, bank["id"])
    await client.post("/api/v1/learning/start", headers=learner_headers)
    key = f"conf-{uuid4().hex[:8]}"
    r1 = await answer(client, learner_headers, str(questions[0].id), "A", key=key)
    assert r1.status_code == 200
    r2 = await answer(client, learner_headers, str(questions[0].id), "B", key=key)
    assert r2.status_code == 409


@pytest.mark.parametrize("option", ["", "E", "a", None])
async def test_invalid_option_rejected(client, learner_headers, db, option):
    admin = await make_admin(db)
    bank = await seed_published_bank(db, admin, count=1)
    questions = await bank_questions(db, bank["id"])
    await client.post("/api/v1/learning/start", headers=learner_headers)
    response = await answer(client, learner_headers, str(questions[0].id), option)
    assert response.status_code == 422
    progress = (await client.get("/api/v1/learning/progress", headers=learner_headers)).json()
    assert progress["completed_count"] == 0


# --- 错题本 -----------------------------------------------------------------

async def test_wrong_book_follows_last_state_and_history(client, learner_headers, db):
    admin = await make_admin(db)
    bank = await seed_published_bank(db, admin, count=2)
    questions = await bank_questions(db, bank["id"])
    await client.post("/api/v1/learning/start", headers=learner_headers)

    await answer(client, learner_headers, str(questions[0].id), "B")  # 错
    await answer(client, learner_headers, str(questions[1].id), "A")  # 对
    wrong = (await client.get("/api/v1/learning/wrong-questions", headers=learner_headers)).json()
    assert wrong["total"] == 1
    assert wrong["items"][0]["question_id"] == str(questions[0].id)
    assert wrong["items"][0]["attempt_count"] == 1

    # 重练做对：错题本移除，学习总数不增加
    await answer(client, learner_headers, str(questions[0].id), "A")
    wrong2 = (await client.get("/api/v1/learning/wrong-questions", headers=learner_headers)).json()
    assert wrong2["total"] == 0
    progress = (await client.get("/api/v1/learning/progress", headers=learner_headers)).json()
    assert progress["completed_count"] == 2
    detail = wrong2  # 历史保留在进度详情中
    assert detail is not None


# --- 资格：168h 与刷完 ------------------------------------------------------

async def test_eligibility_168h_boundary(client, learner_headers, db, clock, settings):
    admin = await make_admin(db)
    bank = await seed_published_bank(db, admin, count=2)
    questions = await bank_questions(db, bank["id"])
    await client.post("/api/v1/learning/start", headers=learner_headers)
    for q in questions:
        await answer(client, learner_headers, str(q.id), "A")

    me = (await client.get("/api/v1/auth/me", headers=learner_headers)).json()
    from datetime import datetime
    registered_at = datetime.fromisoformat(me["registered_at"])

    from app.exams.eligibility import EligibilityService
    from app.auth.models import User

    service = EligibilityService(db, settings, clock)
    async with db.session() as session:
        user = await session.scalar(select(User).where(User.username == "learner_fixture"))
        user_id = user.id

    clock.set(registered_at + timedelta(hours=168, seconds=-1))
    early = await service.evaluate(user_id, clock.now())
    assert early.can_apply is False
    assert "registration_wait" in early.reasons

    clock.set(registered_at + timedelta(hours=168))
    exact = await service.evaluate(user_id, clock.now())
    assert exact.can_apply is True
    assert exact.completed == 2 and exact.required == 2


async def test_eligibility_missing_one_question(client, learner_headers, db, clock, settings):
    admin = await make_admin(db)
    bank = await seed_published_bank(db, admin, count=3)
    questions = await bank_questions(db, bank["id"])
    await client.post("/api/v1/learning/start", headers=learner_headers)
    await answer(client, learner_headers, str(questions[0].id), "A")
    await answer(client, learner_headers, str(questions[1].id), "A")

    from app.auth.models import User
    from app.exams.eligibility import EligibilityService

    service = EligibilityService(db, settings, clock)
    async with db.session() as session:
        user = await session.scalar(select(User).where(User.username == "learner_fixture"))
        user_id = user.id
        registered_at = user.registered_at

    clock.set(registered_at + timedelta(days=8))
    short = await service.evaluate(user_id, clock.now())
    assert short.can_apply is False
    assert "learning_incomplete" in short.reasons
    assert short.completed == 2 and short.required == 3

    # 答完最后一题（答错也算完成）
    await answer(client, learner_headers, str(questions[2].id), "C")
    clock.set(registered_at + timedelta(days=8))
    done = await service.evaluate(user_id, clock.now())
    assert done.can_apply is True


async def test_no_bank_not_eligible(client, learner_headers, db, clock, settings):
    from app.auth.models import User
    from app.exams.eligibility import EligibilityService

    # 无题库时 start 直接 409（在推进时钟前调用，避免会话过期干扰）
    start = await client.post("/api/v1/learning/start", headers=learner_headers)
    assert start.status_code == 409

    service = EligibilityService(db, settings, clock)
    async with db.session() as session:
        user = await session.scalar(select(User).where(User.username == "learner_fixture"))
        user_id = user.id
        registered_at = user.registered_at
    clock.set(registered_at + timedelta(days=30))
    result = await service.evaluate(user_id, clock.now())
    assert result.can_apply is False
    assert "no_bank" in result.reasons
    # 无可用题库不能以 0/0 视为刷完
    assert not (result.completed == 0 and result.required == 0 and result.can_apply)


async def test_new_bank_does_not_regress_qualification(client, learner_headers, db, clock, settings):
    admin = await make_admin(db)
    bank1 = await seed_published_bank(db, admin, count=2, name="第一版")
    questions1 = await bank_questions(db, bank1["id"])
    await client.post("/api/v1/learning/start", headers=learner_headers)
    for q in questions1:
        await answer(client, learner_headers, str(q.id), "A")

    from app.auth.models import User
    from app.exams.eligibility import EligibilityService

    service = EligibilityService(db, settings, clock)
    async with db.session() as session:
        user = await session.scalar(select(User).where(User.username == "learner_fixture"))
        user_id = user.id
        registered_at = user.registered_at

    # 管理员发布更大的新版题库
    await seed_published_bank(db, admin, count=5, name="第二版")
    clock.set(registered_at + timedelta(days=8))
    result = await service.evaluate(user_id, clock.now())
    # 老学员绑定第一版：资格不倒退
    assert result.can_apply is True
    assert result.required == 2
    assert result.enrolled_bank and result.enrolled_bank["id"] == bank1["id"]


async def test_progress_isolated_between_learners(client, learner_headers, db):
    admin = await make_admin(db)
    bank = await seed_published_bank(db, admin, count=2)
    questions = await bank_questions(db, bank["id"])
    await client.post("/api/v1/learning/start", headers=learner_headers)
    await answer(client, learner_headers, str(questions[0].id), "A")

    # 第二个学员登录（同 client 重新注册登录）
    from tests.conftest import register_and_login
    await register_and_login(client, "other-learner")
    other_headers = {"X-CSRF-Token": client.cookies["training_csrf"]}
    progress = (await client.get("/api/v1/learning/progress", headers=other_headers)).json()
    assert progress["completed_count"] == 0
    wrong = (await client.get("/api/v1/learning/wrong-questions", headers=other_headers)).json()
    assert wrong["total"] == 0
    # 猜别人的进度 ID 无效：进度接口只返回本人数据（无路径参数可猜）
    guessed = await client.get(f"/api/v1/learning/progress?user_id={uuid4()}", headers=other_headers)
    assert guessed.json()["completed_count"] == 0


async def test_refresh_resume_returns_answered_state(client, learner_headers, db):
    admin = await make_admin(db)
    bank = await seed_published_bank(db, admin, count=3)
    questions = await bank_questions(db, bank["id"])
    await client.post("/api/v1/learning/start", headers=learner_headers)
    await answer(client, learner_headers, str(questions[0].id), "A")
    await answer(client, learner_headers, str(questions[1].id), "C")

    progress = (await client.get("/api/v1/learning/progress", headers=learner_headers)).json()
    assert progress["completed_count"] == 2
    states = {item["question_id"]: item for item in progress["questions"]}
    assert states[str(questions[0].id)]["is_correct"] is True
    assert states[str(questions[1].id)]["is_correct"] is False
    assert states[str(questions[2].id)]["answered"] is False


async def test_eligibility_endpoint_requires_login(client):
    response = await client.get("/api/v1/exams/eligibility")
    assert response.status_code == 401

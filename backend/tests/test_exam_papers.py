"""T05：申请、20题80/20组卷、快照冻结与权限隔离的真实行为测试。"""
import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest_asyncio
from asgi_lifespan import LifespanManager
from sqlalchemy import select

from tests.fake_chat import FakeChat
from tests.test_learning_eligibility import (answer, bank_questions,
                                             seed_published_bank)


def subjective_payload(count: int, evidence: list[dict]) -> str:
    questions = []
    for i in range(count):
        ev = evidence[i % len(evidence)]
        questions.append({
            "scenario": f"场景{i + 1}：顾客在购买后提出与「{ev['question']}」相关但条件不同的诉求，作为导购请说明处理思路。",
            "reference_points": [f"依据 {ev['source_locator']}：{ev['answer']}",
                                 "先核实订单与政策条件", "需要主管确认的事项要明确"],
            "grading_rubric": "满分10分：正确引用公司案例4分；条件差异分析3分；待确认事项3分。不得凭空承诺折扣或退换。",
            "category": "售后",
            "source_refs": [{"item_id": ev["item_id"]}],
        })
    return json.dumps({"questions": questions}, ensure_ascii=False)


async def _admin_user(db, cfg):
    from app.auth.models import User

    async with db.session() as session:
        return await session.scalar(
            select(User).where(User.username == cfg.bootstrap_admin_username))


def make_worker(env, chat=None):
    from app.jobs.worker import Worker

    return Worker(env.db, env.cfg, env.clock, chat=chat or env.chat)


@pytest_asyncio.fixture
async def exam_env(db, settings, clock):
    """云开启的独立应用：管理员与学员各用独立 Cookie 会话；16 题已发布题库。"""
    from app.auth.service import bootstrap_admin
    from app.main import create_app

    cfg = settings.model_copy(update={
        "cloud_enabled": True, "cloud_daily_call_limit": 50,
        "cloud_daily_token_limit": 10000000,
    })
    app = create_app(cfg, db, clock=clock)
    fake = FakeChat()
    app.state.chat = fake
    await bootstrap_admin(db, cfg)

    async with LifespanManager(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://test") as admin, \
                httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                  base_url="http://test") as learner:
            await admin.post("/api/v1/auth/login", json={
                "username": cfg.bootstrap_admin_username,
                "password": cfg.bootstrap_admin_password.get_secret_value(),
            })
            admin.headers["X-CSRF-Token"] = admin.cookies["training_csrf"]

            await learner.post("/api/v1/auth/register", json={
                "username": "exam-learner", "password": "learner-pass-123",
                "display_name": "考核学员"})
            await learner.post("/api/v1/auth/login", json={
                "username": "exam-learner", "password": "learner-pass-123"})
            learner.headers["X-CSRF-Token"] = learner.cookies["training_csrf"]
            me = (await learner.get("/api/v1/auth/me")).json()

            admin_user = await _admin_user(db, cfg)
            bank = await seed_published_bank(db, admin_user, count=16, name="考核题库16")
            questions = await bank_questions(db, bank["id"])

            await learner.post("/api/v1/learning/start")
            for q in questions:
                await answer(learner, dict(learner.headers), str(q.id), "A")

            registered_at = datetime.fromisoformat(me["registered_at"])
            clock.set(registered_at + timedelta(days=8))

            yield SimpleNamespace(
                admin=admin, learner=learner, app=app, chat=fake, db=db, cfg=cfg,
                clock=clock, learner_id=me["id"], bank=bank, questions=questions,
                registered_at=registered_at,
            )


async def apply_exam(env, key=None):
    return await env.learner.post("/api/v1/exam-applications",
                                  json={"idempotency_key": key or f"app-{uuid4().hex[:8]}"})


async def approve(env, application_id, key=None):
    return await env.admin.post(f"/api/v1/admin/exam-applications/{application_id}/approve",
                                json={"idempotency_key": key or f"appr-{uuid4().hex[:8]}"})


async def evidence_of(env):
    """取生成任务快照中的 evidence（用于构造 FakeChat 合法输出）。"""
    from app.jobs.models import AIJob

    async with env.db.session() as session:
        job = await session.scalar(
            select(AIJob).where(AIJob.kind == "generate_exam_questions")
            .order_by(AIJob.created_at.desc()).limit(1))
        return job.input_snapshot["evidence"]


# --- 申请 -------------------------------------------------------------------

async def test_apply_requires_eligibility(exam_env):
    env = exam_env
    eligibility = (await env.learner.get("/api/v1/exams/eligibility")).json()
    assert eligibility["can_apply"] is True
    response = await apply_exam(env, key="app-ok")
    assert response.status_code == 201, response.text
    application = response.json()
    assert application["status"] == "pending"
    assert application["round"] == 1

    # 同键幂等
    again = await apply_exam(env, key="app-ok")
    assert again.json()["id"] == application["id"]

    # 已有活跃申请：新键也拒绝
    duplicate = await apply_exam(env, key="app-other")
    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == "active_application"


async def test_ineligible_learner_cannot_apply(client, learner_headers, db):
    response = await client.post("/api/v1/exam-applications", headers=learner_headers,
                                 json={"idempotency_key": "app-x"})
    assert response.status_code == 409
    assert "registration_wait" in response.json()["reasons"]


async def test_learner_cannot_approve(exam_env):
    env = exam_env
    application = (await apply_exam(env)).json()
    response = await env.learner.post(
        f"/api/v1/admin/exam-applications/{application['id']}/approve",
        json={"idempotency_key": "hack"})
    assert response.status_code == 403


async def test_admin_reject_with_reason(exam_env):
    env = exam_env
    application = (await apply_exam(env)).json()
    reject = await env.admin.post(
        f"/api/v1/admin/exam-applications/{application['id']}/reject",
        json={"reason": "资料版本待更新，请下周再申请"})
    assert reject.status_code == 200
    assert reject.json()["status"] == "rejected"
    # 被拒后可重新申请（拒绝不触发24h）
    again = await apply_exam(env, key="app-after-reject")
    assert again.status_code == 201


# --- 组卷 -------------------------------------------------------------------

async def test_approve_prepares_20_question_paper(exam_env):
    env = exam_env
    application = (await apply_exam(env)).json()
    response = await approve(env, application["id"], key="gen-ok")
    assert response.status_code == 200, response.text
    paper = response.json()["paper"]
    assert paper["status"] == "preparing"

    evidence = await evidence_of(env)
    env.chat.payloads = [subjective_payload(4, evidence)]
    await make_worker(env).run_once()

    detail = (await env.admin.get(f"/api/v1/admin/exams/{paper['id']}")).json()
    assert detail["paper"]["status"] == "draft"
    objective = [q for q in detail["questions"] if q["type"] == "single_choice"]
    subjective = [q for q in detail["questions"] if q["type"] == "subjective"]
    assert len(objective) == 16
    assert len(subjective) == 4
    # 客观题不重复
    assert len({q["stem"] for q in objective}) == 16
    # 主观题必须有场景、要点、评分说明与真实引用
    evidence_ids = {e["item_id"] for e in evidence}
    for q in subjective:
        assert q["stem"] and q["grading_rubric"] and q["reference_points"]
        assert q["source_refs"]
        assert all(ref["item_id"] in evidence_ids for ref in q["source_refs"])
    # 管理员 DTO 可见答案与评分要点
    assert objective[0]["correct_option"] == "A"
    assert objective[0]["explanation"]


async def test_ai_short_output_blocks_paper(exam_env):
    env = exam_env
    application = (await apply_exam(env)).json()
    paper = (await approve(env, application["id"], key="gen-short")).json()["paper"]
    evidence = await evidence_of(env)
    env.chat.payloads = [subjective_payload(3, evidence)]  # 只给3题
    await make_worker(env).run_once()

    detail = (await env.admin.get(f"/api/v1/admin/exams/{paper['id']}")).json()
    assert detail["paper"]["status"] == "preparing"  # 失败保留明确状态
    assert detail["job"]["state"] == "failed"
    # 不能偷偷用原题凑数发卷
    publish = await env.admin.post(f"/api/v1/admin/exams/{paper['id']}/publish")
    assert publish.status_code == 409

    # 显式重新生成（新请求、新幂等键）后成功
    env.chat.payloads = [subjective_payload(4, evidence)]
    regen = await env.admin.post(f"/api/v1/admin/exams/{paper['id']}/regenerate",
                                 json={"idempotency_key": "gen-retry"})
    assert regen.status_code == 200
    await make_worker(env).run_once()
    detail2 = (await env.admin.get(f"/api/v1/admin/exams/{paper['id']}")).json()
    assert detail2["paper"]["status"] == "draft"
    assert len([q for q in detail2["questions"] if q["type"] == "subjective"]) == 4


async def test_insufficient_bank_blocks_approve(db, settings, clock):
    """绑定题库不足16道有效原题时不能假装组卷。"""
    from app.auth.service import bootstrap_admin
    from app.main import create_app

    cfg = settings.model_copy(update={"cloud_enabled": True, "cloud_daily_call_limit": 50,
                                      "cloud_daily_token_limit": 10000000})
    app = create_app(cfg, db, clock=clock)
    app.state.chat = FakeChat()
    await bootstrap_admin(db, cfg)
    async with LifespanManager(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://test") as admin, \
                httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                  base_url="http://test") as learner:
            await admin.post("/api/v1/auth/login", json={
                "username": cfg.bootstrap_admin_username,
                "password": cfg.bootstrap_admin_password.get_secret_value()})
            admin.headers["X-CSRF-Token"] = admin.cookies["training_csrf"]
            await learner.post("/api/v1/auth/register", json={
                "username": "short-learner", "password": "learner-pass-123",
                "display_name": "短题库学员"})
            await learner.post("/api/v1/auth/login", json={
                "username": "short-learner", "password": "learner-pass-123"})
            learner.headers["X-CSRF-Token"] = learner.cookies["training_csrf"]
            me = (await learner.get("/api/v1/auth/me")).json()

            admin_user = await _admin_user(db, cfg)
            bank = await seed_published_bank(db, admin_user, count=10, name="只有10题")
            questions = await bank_questions(db, bank["id"])
            await learner.post("/api/v1/learning/start")
            for q in questions:
                await answer(learner, dict(learner.headers), str(q.id), "A")
            registered_at = datetime.fromisoformat(me["registered_at"])
            clock.set(registered_at + timedelta(days=8))

            application = await learner.post("/api/v1/exam-applications",
                                             json={"idempotency_key": "short-1"})
            assert application.status_code == 201
            response = await admin.post(
                f"/api/v1/admin/exam-applications/{application.json()['id']}/approve",
                json={"idempotency_key": "short-gen"})
            assert response.status_code == 409
            assert response.json()["code"] == "insufficient_bank"


# --- 发卷、DTO 隔离与快照冻结 -----------------------------------------------

async def test_publish_freezes_snapshot_and_dtos(exam_env):
    env = exam_env
    application = (await apply_exam(env)).json()
    paper = (await approve(env, application["id"], key="gen-pub")).json()["paper"]
    evidence = await evidence_of(env)
    env.chat.payloads = [subjective_payload(4, evidence)]
    await make_worker(env).run_once()

    # 管理员可编辑 AI 草稿题（CAS 版本校验）
    detail = (await env.admin.get(f"/api/v1/admin/exams/{paper['id']}")).json()
    generated = [q for q in detail["questions"] if q["origin"] == "generated"][0]
    patched = await env.admin.patch(
        f"/api/v1/admin/exams/{paper['id']}/questions/{generated['id']}",
        json={"expected_version": detail["paper"]["paper_version"],
              "grading_rubric": "修订后的评分说明：引用4分、差异分析3分、待确认3分"})
    assert patched.status_code == 200, patched.text
    conflict = await env.admin.patch(
        f"/api/v1/admin/exams/{paper['id']}/questions/{generated['id']}",
        json={"expected_version": detail["paper"]["paper_version"], "grading_rubric": "再改"})
    assert conflict.status_code == 409

    # 发卷前学员拿不到试卷
    early = await env.learner.get(f"/api/v1/exams/{paper['id']}")
    assert early.status_code == 409

    publish = await env.admin.post(f"/api/v1/admin/exams/{paper['id']}/publish")
    assert publish.status_code == 200
    assert publish.json()["status"] == "ready"

    # 学员 DTO：绝不带答案/解析/评分要点（不是 CSS 隐藏，是字段不存在）
    learner_view = await env.learner.get(f"/api/v1/exams/{paper['id']}")
    assert learner_view.status_code == 200
    raw = learner_view.text
    for forbidden in ("correct_option", "explanation", "grading_rubric", "reference_points",
                      "reference_answer"):
        assert forbidden not in raw, f"学员试卷泄漏字段 {forbidden}"
    body = learner_view.json()
    assert len(body["questions"]) == 20

    # 刷新/重新进入返回同一卷
    again = await env.learner.get(f"/api/v1/exams/{paper['id']}")
    assert again.json()["paper"]["id"] == body["paper"]["id"]

    # 发卷后修改知识资料，不影响试卷快照
    from app.knowledge.models import KnowledgeItem  # noqa: F401
    from app.knowledge.service import KnowledgeService
    service = KnowledgeService(env.db, env.cfg, env.clock)
    item_id = evidence[0]["item_id"]
    await service.patch_item(SimpleNamespace(user_id=uuid4(), role="admin", is_admin=True),
                             UUID(item_id),
                             {"answer": "发卷后被改动的答案", "expected_version": 1})
    detail_after = (await env.admin.get(f"/api/v1/admin/exams/{paper['id']}")).json()
    frozen_refs = [ref for q in detail_after["questions"] for ref in q["source_refs"]]
    assert all(ref["answer"] != "发卷后被改动的答案" for ref in frozen_refs)


async def test_other_learner_paper_hidden(exam_env):
    env = exam_env
    application = (await apply_exam(env)).json()
    paper = (await approve(env, application["id"])).json()["paper"]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=env.app),
                                 base_url="http://test") as nosy:
        await nosy.post("/api/v1/auth/register", json={
            "username": "nosy-learner", "password": "learner-pass-123",
            "display_name": "好奇学员"})
        await nosy.post("/api/v1/auth/login", json={
            "username": "nosy-learner", "password": "learner-pass-123"})
        nosy.headers["X-CSRF-Token"] = nosy.cookies["training_csrf"]
        response = await nosy.get(f"/api/v1/exams/{paper['id']}")
        assert response.status_code == 404
        admin_response = await nosy.get(f"/api/v1/admin/exams/{paper['id']}")
        assert admin_response.status_code == 403

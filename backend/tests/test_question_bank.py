"""T03：原始题库草稿、校验、发布冻结与权限的真实行为测试。"""
from uuid import uuid4

import pytest

from app.core.security import hash_password


async def seed_items(db, count=3, prefix="资料"):
    from app.knowledge.models import KnowledgeItem

    async with db.session() as session:
        items = []
        for i in range(1, count + 1):
            item = KnowledgeItem(
                file_hash="bankseed", row_number=i, source_label="训练样例",
                source_locator=f"bankseed#r{i}",
                question=f"{prefix}问题{i}", answer=f"{prefix}答案{i}", category="售后",
                status="active", version=1, embedding_status="keyword",
            )
            session.add(item)
            items.append(item)
        await session.flush()
        return [{"id": str(i.id), "locator": i.source_locator,
                 "question": i.question, "answer": i.answer, "version": i.version} for i in items]


def valid_question(evidence: list[dict], stem="下列哪项符合退货政策？") -> dict:
    return {
        "stem": stem,
        "options": {"A": "七天内可退", "B": "任意时间可退", "C": "不可退货", "D": "仅换不修"},
        "correct_option": "A",
        "explanation": "根据公司售后案例，非质量问题七天内可退货。",
        "source_refs": [{"item_id": evidence[0]["id"]}],
        "category": "售后",
        "difficulty": "medium",
    }


async def create_bank(client, headers, name="服饰导购题库 v1") -> dict:
    response = await client.post("/api/v1/admin/banks/drafts", headers=headers, json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


# --- 权限 -------------------------------------------------------------------

async def test_learner_cannot_manage_banks(client, learner_headers):
    assert (await client.post("/api/v1/admin/banks/drafts", headers=learner_headers,
                              json={"name": "x"})).status_code == 403


async def test_anonymous_banks_401(client):
    assert (await client.get("/api/v1/banks")).status_code == 401


# --- 手工建题与校验 ---------------------------------------------------------

async def test_manual_question_lifecycle(client, admin_headers, db):
    evidence = await seed_items(db)
    bank = await create_bank(client, admin_headers)
    created = await client.post(f"/api/v1/admin/banks/{bank['id']}/questions",
                                headers=admin_headers, json=valid_question(evidence))
    assert created.status_code == 201, created.text
    question = created.json()
    assert question["status"] == "draft"
    assert question["version"] == 1
    # 编辑草稿需要 expected_version
    patched = await client.patch(f"/api/v1/admin/questions/{question['id']}", headers=admin_headers,
                                 json={"explanation": "更新解析", "expected_version": 1})
    assert patched.status_code == 200
    assert patched.json()["version"] == 2
    conflict = await client.patch(f"/api/v1/admin/questions/{question['id']}", headers=admin_headers,
                                  json={"explanation": "再改", "expected_version": 1})
    assert conflict.status_code == 409


@pytest.mark.parametrize("mutation,expected", [
    ({"options": {"A": "1", "B": "2", "C": "3"}}, 422),                       # 少于4个选项
    ({"options": {"A": "同", "B": "同", "C": "x", "D": "y"}}, 422),            # 选项重复
    ({"correct_option": "E"}, 422),                                            # 答案越界
    ({"explanation": ""}, 422),                                                # 缺解析
    ({"source_refs": []}, 422),                                                # 缺引用
    ({"source_refs": [{"item_id": "00000000-0000-0000-0000-000000000000"}]}, 422),  # 引用不存在
])
async def test_invalid_question_rejected(client, admin_headers, db, mutation, expected):
    evidence = await seed_items(db)
    bank = await create_bank(client, admin_headers, name=f"bank-{uuid4().hex[:6]}")
    body = {**valid_question(evidence), **mutation}
    response = await client.post(f"/api/v1/admin/banks/{bank['id']}/questions",
                                 headers=admin_headers, json=body)
    assert response.status_code == expected


async def test_other_admin_cannot_edit_foreign_draft(client, admin_headers, db):
    from app.auth.models import User

    evidence = await seed_items(db)
    bank = await create_bank(client, admin_headers)
    created = await client.post(f"/api/v1/admin/banks/{bank['id']}/questions",
                                headers=admin_headers, json=valid_question(evidence))
    question_id = created.json()["id"]

    # 第二位管理员
    async with db.session() as session:
        other = User(username="admin2", password_hash=hash_password("second-admin-pass"),
                     role="admin", display_name="二号管理员")
        session.add(other)
    login = await client.post("/api/v1/auth/login",
                              json={"username": "admin2", "password": "second-admin-pass"})
    assert login.status_code == 200
    other_headers = {"X-CSRF-Token": client.cookies["training_csrf"]}
    response = await client.patch(f"/api/v1/admin/questions/{question_id}", headers=other_headers,
                                  json={"explanation": "别人来改", "expected_version": 1})
    assert response.status_code in (403, 409)
    assert response.json()["code"] in ("not_owner", "admin_required")


# --- 发布与冻结 -------------------------------------------------------------

async def test_publish_empty_bank_rejected(client, admin_headers):
    bank = await create_bank(client, admin_headers, name=f"empty-{uuid4().hex[:6]}")
    response = await client.post(f"/api/v1/admin/banks/{bank['id']}/publish", headers=admin_headers)
    assert response.status_code == 409


async def test_publish_freezes_bank_and_idempotent(client, admin_headers, db):
    evidence = await seed_items(db)
    bank = await create_bank(client, admin_headers, name=f"pub-{uuid4().hex[:6]}")
    created = await client.post(f"/api/v1/admin/banks/{bank['id']}/questions",
                                headers=admin_headers, json=valid_question(evidence))
    question_id = created.json()["id"]

    published = await client.post(f"/api/v1/admin/banks/{bank['id']}/publish", headers=admin_headers)
    assert published.status_code == 200
    assert published.json()["status"] == "published"
    # 重复发布幂等
    again = await client.post(f"/api/v1/admin/banks/{bank['id']}/publish", headers=admin_headers)
    assert again.status_code == 200
    assert again.json()["status"] == "published"
    # 发布后不可原地修改题目
    frozen = await client.patch(f"/api/v1/admin/questions/{question_id}", headers=admin_headers,
                                json={"stem": "改题", "expected_version": 1})
    assert frozen.status_code == 409
    # 发布后不可加题
    added = await client.post(f"/api/v1/admin/banks/{bank['id']}/questions",
                              headers=admin_headers, json=valid_question(evidence, stem="新题"))
    assert added.status_code == 409


async def test_bank_numbers_increment_and_learner_browse(client, admin_headers, db):
    from tests.conftest import register_and_login

    evidence = await seed_items(db)
    b1 = await create_bank(client, admin_headers, name=f"b1-{uuid4().hex[:6]}")
    await client.post(f"/api/v1/admin/banks/{b1['id']}/questions",
                      headers=admin_headers, json=valid_question(evidence))
    await client.post(f"/api/v1/admin/banks/{b1['id']}/publish", headers=admin_headers)
    b2 = await create_bank(client, admin_headers, name=f"b2-{uuid4().hex[:6]}")
    assert b2["number"] == b1["number"] + 1

    # 切换到学员身份（重新登录后 Cookie 被替换）
    await register_and_login(client, "bank-reader")
    learner_headers = {"X-CSRF-Token": client.cookies["training_csrf"]}

    # 学员自由浏览已发布题库（含答案与解析）；草稿不可见
    banks = (await client.get("/api/v1/banks", headers=learner_headers)).json()
    ids = [b["id"] for b in banks["items"]]
    assert b1["id"] in ids
    assert b2["id"] not in ids
    questions = (await client.get(f"/api/v1/banks/{b1['id']}/questions",
                                  headers=learner_headers)).json()
    assert questions["total"] == 1
    q = questions["items"][0]
    assert q["correct_option"] == "A"
    assert q["explanation"]
    # 学员看不到草稿库
    draft = await client.get(f"/api/v1/banks/{b2['id']}/questions", headers=learner_headers)
    assert draft.status_code == 404

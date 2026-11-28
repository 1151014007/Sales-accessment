"""T03：AI 任务持久化、幂等、预算、未知结果与人工结算的真实行为测试。"""
import json
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio
from asgi_lifespan import LifespanManager
from sqlalchemy import select

from tests.fake_chat import FakeChat
from tests.test_question_bank import create_bank, seed_items

from app.providers.chat import ProviderError


def questions_payload(count: int, evidence: list[dict]) -> str:
    questions = []
    for i in range(count):
        ev = evidence[i % len(evidence)]
        questions.append({
            "stem": f"变式题{i + 1}：关于{ev['question']}，下列哪项正确？",
            "options": {"A": "正确做法", "B": "错误做法一", "C": "错误做法二", "D": "错误做法三"},
            "correct_option": "A",
            "explanation": f"依据案例 {ev['locator']}：{ev['answer']}",
            "difficulty": "medium",
            "category": "售后",
            "source_refs": [{"item_id": ev["id"]}],
        })
    return json.dumps({"questions": questions}, ensure_ascii=False)


@pytest_asyncio.fixture
async def cloud(db, settings, clock):
    """云开启、限额充足的独立应用 + 已登录管理员客户端 + 离线 FakeChat。"""
    from app.auth.service import bootstrap_admin
    from app.main import create_app

    cfg = settings.model_copy(update={
        "cloud_enabled": True, "cloud_daily_call_limit": 10, "cloud_daily_token_limit": 1000000,
    })
    app = create_app(cfg, db, clock=clock)
    fake = FakeChat()
    app.state.chat = fake
    await bootstrap_admin(db, cfg)
    async with LifespanManager(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://test") as client:
            await client.post("/api/v1/auth/login", json={
                "username": cfg.bootstrap_admin_username,
                "password": cfg.bootstrap_admin_password.get_secret_value(),
            })
            client.headers["X-CSRF-Token"] = client.cookies["training_csrf"]
            yield SimpleNamespace(client=client, app=app, chat=fake, db=db, cfg=cfg, clock=clock)


def make_worker(cloud, chat=None, cfg=None):
    from app.jobs.worker import Worker

    return Worker(cloud.db, cfg or cloud.cfg, cloud.clock, chat=chat or cloud.chat)


async def enqueue_generate(cloud, bank_id, item_ids, count=3, key=None):
    return await cloud.client.post(f"/api/v1/admin/banks/{bank_id}/generate", json={
        "knowledge_item_ids": item_ids, "count": count,
        "idempotency_key": key or f"gen-{uuid4().hex[:8]}",
    })


async def bank_draft_questions(db, bank_id):
    from app.questions.models import BankMember, QuestionRevision

    async with db.session() as session:
        rows = await session.execute(
            select(QuestionRevision).join(BankMember, BankMember.question_revision_id == QuestionRevision.id)
            .where(BankMember.bank_id == bank_id))
        return list(rows.scalars())


# --- 云开关与预算 -----------------------------------------------------------

async def test_cloud_disabled_blocks_generate(client, admin_headers, db):
    evidence = await seed_items(db)
    bank = await create_bank(client, admin_headers, name=f"off-{uuid4().hex[:6]}")
    response = await client.post(f"/api/v1/admin/banks/{bank['id']}/generate", headers=admin_headers,
                                 json={"knowledge_item_ids": [e["id"] for e in evidence],
                                       "count": 3, "idempotency_key": "gen-off"})
    assert response.status_code == 409
    assert response.json()["code"] == "cloud_disabled"


async def test_budget_zero_blocks_even_when_cloud_on(db, settings, clock):
    from app.jobs.service import JobService

    cfg = settings.model_copy(update={"cloud_enabled": True, "cloud_daily_call_limit": 0})
    service = JobService(db, cfg, clock)
    with pytest.raises(Exception) as info:
        await service.enqueue_detached(uuid4(), "generate_questions", {"x": 1},
                                       f"key-{uuid4().hex[:6]}")
    assert getattr(info.value, "code", "") == "budget_exceeded"


async def test_daily_call_limit_enforced(cloud):
    evidence = await seed_items(cloud.db)
    bank = await create_bank(cloud.client, {"X-CSRF-Token": cloud.client.cookies["training_csrf"]},
                             name=f"lim-{uuid4().hex[:6]}")
    cloud.cfg.cloud_daily_call_limit = 1
    first = await enqueue_generate(cloud, bank["id"], [e["id"] for e in evidence], key="lim-1")
    assert first.status_code == 200
    await make_worker(cloud).run_once()
    second = await enqueue_generate(cloud, bank["id"], [e["id"] for e in evidence], count=2, key="lim-2")
    assert second.status_code == 409
    assert second.json()["code"] == "budget_exceeded"
    cloud.cfg.cloud_daily_call_limit = 10


# --- 幂等 -------------------------------------------------------------------

async def test_same_key_same_input_single_job(cloud):
    evidence = await seed_items(cloud.db)
    bank = await create_bank(cloud.client, {"X-CSRF-Token": cloud.client.cookies["training_csrf"]},
                             name=f"idem-{uuid4().hex[:6]}")
    ids = [e["id"] for e in evidence]
    r1 = await enqueue_generate(cloud, bank["id"], ids, key="same-key")
    r2 = await enqueue_generate(cloud, bank["id"], ids, key="same-key")
    assert r1.status_code == 200 and r2.status_code == 200
    assert r1.json()["id"] == r2.json()["id"]
    assert cloud.chat.calls == 0  # 入队不直接调用模型


async def test_same_key_different_input_conflict(cloud):
    evidence = await seed_items(cloud.db)
    bank = await create_bank(cloud.client, {"X-CSRF-Token": cloud.client.cookies["training_csrf"]},
                             name=f"conf-{uuid4().hex[:6]}")
    ids = [e["id"] for e in evidence]
    r1 = await enqueue_generate(cloud, bank["id"], ids, count=3, key="conflict-key")
    assert r1.status_code == 200
    r2 = await enqueue_generate(cloud, bank["id"], ids[:1], count=1, key="conflict-key")
    assert r2.status_code == 409
    assert r2.json()["code"] == "idempotency_conflict"


async def test_same_input_dedupe_across_keys(cloud):
    evidence = await seed_items(cloud.db)
    bank = await create_bank(cloud.client, {"X-CSRF-Token": cloud.client.cookies["training_csrf"]},
                             name=f"dedupe-{uuid4().hex[:6]}")
    ids = [e["id"] for e in evidence]
    cloud.chat.payloads = [questions_payload(3, evidence)]
    r1 = await enqueue_generate(cloud, bank["id"], ids, key="key-a")
    await make_worker(cloud).run_once()
    assert r1.json()["state"] == "queued"
    r2 = await enqueue_generate(cloud, bank["id"], ids, key="key-b")
    assert r2.json()["id"] == r1.json()["id"]  # 相同输入命中已成功检查点，不新派发
    assert cloud.chat.calls == 1


# --- worker 成功路径 --------------------------------------------------------

async def test_worker_creates_valid_drafts(cloud):
    evidence = await seed_items(cloud.db)
    bank = await create_bank(cloud.client, {"X-CSRF-Token": cloud.client.cookies["training_csrf"]},
                             name=f"ok-{uuid4().hex[:6]}")
    cloud.chat.payloads = [questions_payload(3, evidence)]
    response = await enqueue_generate(cloud, bank["id"], [e["id"] for e in evidence], count=3, key="ok-1")
    job_id = response.json()["id"]
    processed = await make_worker(cloud).run_once()
    assert str(processed) == job_id
    state = await cloud.client.get(f"/api/v1/jobs/{job_id}")
    assert state.json()["state"] == "succeeded"
    drafts = await bank_draft_questions(cloud.db, bank["id"])
    assert len(drafts) == 3
    assert all(d.status == "draft" and d.explanation and d.source_refs for d in drafts)
    # 引用必须来自本轮真实证据
    valid_ids = {e["id"] for e in evidence}
    for d in drafts:
        assert all(ref["item_id"] in valid_ids for ref in d.source_refs)
    assert cloud.chat.calls == 1


async def test_generated_invalid_questions_not_saved(cloud):
    evidence = await seed_items(cloud.db)
    bank = await create_bank(cloud.client, {"X-CSRF-Token": cloud.client.cookies["training_csrf"]},
                             name=f"bad-{uuid4().hex[:6]}")
    payload = json.dumps({"questions": [
        {"stem": "选项重复", "options": {"A": "x", "B": "x", "C": "y", "D": "z"},
         "correct_option": "A", "explanation": "e", "source_refs": [{"item_id": evidence[0]["id"]}]},
        {"stem": "引用不存在", "options": {"A": "x", "B": "y", "C": "z", "D": "w"},
         "correct_option": "B", "explanation": "e",
         "source_refs": [{"item_id": "00000000-0000-0000-0000-000000000000"}]},
    ]}, ensure_ascii=False)
    cloud.chat.payloads = [payload]
    await enqueue_generate(cloud, bank["id"], [e["id"] for e in evidence], count=2, key="bad-1")
    await make_worker(cloud).run_once()
    drafts = await bank_draft_questions(cloud.db, bank["id"])
    assert drafts == []  # 模型结果不是权威答案：无效题不入库


# --- 未知结果与故障 ---------------------------------------------------------

async def test_timeout_marks_needs_check_and_never_reposts(cloud):
    evidence = await seed_items(cloud.db)
    bank = await create_bank(cloud.client, {"X-CSRF-Token": cloud.client.cookies["training_csrf"]},
                             name=f"unk-{uuid4().hex[:6]}")
    cloud.chat.fail = ProviderError("provider_result_unknown", "结果未知", uncertain=True)
    response = await enqueue_generate(cloud, bank["id"], [e["id"] for e in evidence], key="unk-1")
    job_id = response.json()["id"]
    await make_worker(cloud).run_once()
    state = (await cloud.client.get(f"/api/v1/jobs/{job_id}")).json()
    assert state["state"] == "needs_check"
    # 重启 worker：不自动重发
    processed = await make_worker(cloud).run_once()
    assert processed is None
    assert cloud.chat.calls == 1
    # 重复点击（同键重入队）返回同一 needs_check 任务，不新派发
    again = await enqueue_generate(cloud, bank["id"], [e["id"] for e in evidence], key="unk-1")
    assert again.json()["id"] == job_id
    assert again.json()["state"] == "needs_check"
    assert cloud.chat.calls == 1


async def test_expired_lease_with_dispatched_call_becomes_needs_check(cloud):
    evidence = await seed_items(cloud.db)
    bank = await create_bank(cloud.client, {"X-CSRF-Token": cloud.client.cookies["training_csrf"]},
                             name=f"lease-{uuid4().hex[:6]}")
    hanging = ProviderError("provider_result_unknown", "挂起", uncertain=True)
    cloud.chat.fail = hanging
    response = await enqueue_generate(cloud, bank["id"], [e["id"] for e in evidence], key="lease-1")
    job_id = response.json()["id"]
    await make_worker(cloud).run_once()
    # 模拟进程退出：needs_check 已经成立；再模拟一个 running+过期租约的旧任务
    from datetime import timedelta

    from app.jobs.models import AICall, AIJob

    async with cloud.db.session() as session:
        job = await session.get(AIJob, UUID(job_id))
        job.state = "running"
        job.lease_until = cloud.clock.now() - timedelta(seconds=10)
        call = await session.scalar(select(AICall).where(AICall.job_id == job.id))
        call.state = "dispatched"
    processed = await make_worker(cloud).run_once()
    assert processed is None  # 过期租约只回收，不当作新任务重跑
    state = (await cloud.client.get(f"/api/v1/jobs/{job_id}")).json()
    assert state["state"] == "needs_check"
    assert cloud.chat.calls == 1


async def test_config_drift_blocks_fresh_dispatch(cloud):
    evidence = await seed_items(cloud.db)
    bank = await create_bank(cloud.client, {"X-CSRF-Token": cloud.client.cookies["training_csrf"]},
                             name=f"drift-{uuid4().hex[:6]}")
    response = await enqueue_generate(cloud, bank["id"], [e["id"] for e in evidence], key="drift-1")
    job_id = response.json()["id"]
    drifted = cloud.cfg.model_copy(update={"answer_model": "another-model"})
    fresh_chat = FakeChat()
    await make_worker(cloud, chat=fresh_chat, cfg=drifted).run_once()
    state = (await cloud.client.get(f"/api/v1/jobs/{job_id}")).json()
    assert state["state"] == "failed"
    assert state["error_code"] == "config_changed"
    assert fresh_chat.calls == 0


async def test_invalid_output_saves_response_and_reprocess_reuses_it(cloud):
    evidence = await seed_items(cloud.db)
    bank = await create_bank(cloud.client, {"X-CSRF-Token": cloud.client.cookies["training_csrf"]},
                             name=f"parse-{uuid4().hex[:6]}")
    cloud.chat.payloads = ["这不是JSON"]
    headers = {"X-CSRF-Token": cloud.client.cookies["training_csrf"]}
    response = await enqueue_generate(cloud, bank["id"], [e["id"] for e in evidence], key="parse-1")
    job_id = response.json()["id"]
    await make_worker(cloud).run_once()
    state = (await cloud.client.get(f"/api/v1/jobs/{job_id}")).json()
    assert state["state"] == "failed"
    assert state["error_code"] == "invalid_output"
    # 管理员重处理：复用已持久响应，本地再解析，不新增模型调用
    reprocess = await cloud.client.post(f"/api/v1/admin/jobs/{job_id}/reprocess", headers=headers)
    assert reprocess.status_code == 200
    await make_worker(cloud).run_once()
    assert cloud.chat.calls == 1
    state2 = (await cloud.client.get(f"/api/v1/jobs/{job_id}")).json()
    assert state2["state"] == "failed"  # 响应本身无效，仍是失败，但没有再付费


# --- 人工结算 ---------------------------------------------------------------

async def test_admin_reconcile_unknown_call(cloud):
    evidence = await seed_items(cloud.db)
    bank = await create_bank(cloud.client, {"X-CSRF-Token": cloud.client.cookies["training_csrf"]},
                             name=f"rec-{uuid4().hex[:6]}")
    cloud.chat.fail = ProviderError("provider_result_unknown", "未知", uncertain=True)
    headers = {"X-CSRF-Token": cloud.client.cookies["training_csrf"]}
    response = await enqueue_generate(cloud, bank["id"], [e["id"] for e in evidence], key="rec-1")
    job_id = response.json()["id"]
    await make_worker(cloud).run_once()
    calls = (await cloud.client.get(f"/api/v1/admin/jobs/{job_id}/calls", headers=headers)).json()
    call = next(c for c in calls["items"] if c["state"] == "unknown")
    # 依据太短被拒
    short = await cloud.client.post(f"/api/v1/admin/jobs/{job_id}/reconcile", headers=headers,
                                    json={"call_id": call["id"], "decision": "not_charged", "note": "太短"})
    assert short.status_code == 422
    ok = await cloud.client.post(f"/api/v1/admin/jobs/{job_id}/reconcile", headers=headers,
                                 json={"call_id": call["id"], "decision": "not_charged",
                                       "note": "已核对供应商账单，该请求未产生扣费记录"})
    assert ok.status_code == 200
    assert ok.status_code == 200
    # 幂等：重复结算返回同一结果
    again = await cloud.client.post(f"/api/v1/admin/jobs/{job_id}/reconcile", headers=headers,
                                    json={"call_id": call["id"], "decision": "charged_no_result",
                                          "note": "改判尝试，不应生效，不应生效"})
    assert again.status_code in (200, 409)
    calls2 = (await cloud.client.get(f"/api/v1/admin/jobs/{job_id}/calls", headers=headers)).json()
    settled = next(c for c in calls2["items"] if c["id"] == call["id"])
    assert settled["state"] == "reconciled_free"
    state = (await cloud.client.get(f"/api/v1/jobs/{job_id}")).json()
    assert state["state"] == "failed"


async def test_learner_cannot_see_others_job(cloud):
    evidence = await seed_items(cloud.db)
    bank = await create_bank(cloud.client, {"X-CSRF-Token": cloud.client.cookies["training_csrf"]},
                             name=f"own-{uuid4().hex[:6]}")
    response = await enqueue_generate(cloud, bank["id"], [e["id"] for e in evidence], key="own-1")
    job_id = response.json()["id"]
    username = f"learner-{uuid4().hex[:6]}"
    await cloud.client.post("/api/v1/auth/register",
                            json={"username": username, "password": "learner-pass-123",
                                  "display_name": "学员"})
    login = await cloud.client.post("/api/v1/auth/login",
                                    json={"username": username, "password": "learner-pass-123"})
    assert login.status_code == 200
    cloud.client.headers["X-CSRF-Token"] = cloud.client.cookies["training_csrf"]
    state = await cloud.client.get(f"/api/v1/jobs/{job_id}")
    assert state.status_code == 404

"""Codex 首轮验收 R01-R09 的产品内回归（相对路径，CI 可运行）。

全部使用离线替身 Provider 与 *_test 库随机 schema；不触发真实付费 HTTP。
业务断言与交接目录 review/test_codex_acceptance.py 等价或更强。
"""
import asyncio
import importlib.util
import json
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.core.config import ROOT

from tests.fake_chat import FakeChat
from tests.helpers import FakeEmbedder
from tests.test_ai_jobs import cloud, make_worker  # noqa: F401  (fixture/helper 复用)
from tests.test_exam_papers import (approve, apply_exam, evidence_of, exam_env,  # noqa: F401
                                    subjective_payload)
from tests.test_question_bank import create_bank, seed_items
from tests.test_sales_chat import (chat_env, new_session, seed_chat_knowledge,  # noqa: F401
                                   send_message)


# --- R01：worker 真实入口 ---------------------------------------------------

def test_compose_worker_entrypoint_exists():
    compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
    import re as _re

    module = _re.search(r'command: \["python", "-m", "([^"]+)"\]', compose).group(1)
    assert importlib.util.find_spec(module) is not None, (
        f"Docker worker module does not exist: {module}")
    # 入口必须支持 --drain（容器化离线集成检查使用）
    source = (ROOT / "backend" / "app" / "jobs" / "worker.py").read_text(encoding="utf-8")
    assert "--drain" in source


# --- R03：业务与任务同事务 --------------------------------------------------

async def test_chat_job_not_visible_before_commit_and_no_orphan_on_rollback(chat_env):
    env = chat_env
    from app.auth.models import User
    from app.jobs.models import AIJob
    from app.jobs.service import JobService

    async with env.db.session() as session:
        user = await session.scalar(select(User).where(User.username == "chat-alice"))
        owner = user.id
    jobs = JobService(env.db, env.cfg, env.clock)

    # 回滚：同事务入队的任务不得留下孤儿
    with pytest.raises(RuntimeError):
        async with env.db.session() as session:
            await jobs.enqueue(session, owner, "chat_reply",
                                          {"query": "x"}, f"orphan-{uuid4().hex[:6]}")
            raise RuntimeError("outer business failure")
    async with env.db.session() as session:
        assert await session.scalar(select(func.count()).select_from(AIJob)) == 0

    # 未提交前：另一连接（worker 视角）看不到任务
    seen: list = []

    async with env.db.session() as session:
        await jobs.enqueue(session, owner, "chat_reply",
                                      {"query": "y"}, f"vis-{uuid4().hex[:6]}")
        async with env.db.session() as other:
            seen_count = await other.scalar(select(func.count()).select_from(AIJob))
            seen.append(seen_count)
    assert seen == [0]
    async with env.db.session() as session:
        assert await session.scalar(select(func.count()).select_from(AIJob)) == 1


async def test_chat_job_is_not_consumed_before_message_commit(chat_env, monkeypatch):
    from app.chat.models import ChatMessage
    from app.jobs.service import JobService
    from app.jobs.worker import Worker

    env = chat_env
    env.chat.payloads = [json.dumps({
        "mode": "internal_case", "answer": "请按资料核实后处理。",
        "citation_ids": [env.items[0]["id"]],
    }, ensure_ascii=False)]
    worker = Worker(env.db, env.cfg, env.clock,
                    chat=env.chat, embedder=env.embedder, search=env.search)
    original = JobService.enqueue

    async def enqueue_then_poll(self, session, *args, **kwargs):
        job = await original(self, session, *args, **kwargs)
        # 消息事务尚未提交：worker 此刻消费不到任何任务
        assert await worker.run_once() is None
        return job

    monkeypatch.setattr(JobService, "enqueue", enqueue_then_poll)
    session_id = await new_session(env)
    sent = await send_message(env, session_id, "退货怎么申请", key="review-race")
    assert sent.status_code == 201, sent.text
    await worker.run_once()
    async with env.db.session() as session:
        row = await session.get(ChatMessage, UUID(sent.json()["assistant_message_id"]))
        assert row.status == "done", (
            f"Worker consumed the job before messages committed; assistant status={row.status}")


async def test_exam_job_is_not_consumed_before_paper_commit(exam_env, monkeypatch):
    from app.exams.models import ExamPaper
    from app.jobs.service import JobService
    from app.jobs.worker import Worker

    env = exam_env
    worker = Worker(env.db, env.cfg, env.clock, chat=env.chat)
    original = JobService.enqueue

    async def enqueue_then_poll(self, session, *args, **kwargs):
        job = await original(self, session, *args, **kwargs)
        # 外层事务尚未提交：worker 此刻必须看不到任务
        assert await worker.run_once() is None
        return job

    monkeypatch.setattr(JobService, "enqueue", enqueue_then_poll)
    applied = await apply_exam(env, key="review-exam-race-application")
    assert applied.status_code == 201
    approved = await approve(env, applied.json()["id"], key="review-exam-race-job")
    assert approved.status_code == 200, approved.text
    env.chat.payloads = [subjective_payload(4, await evidence_of(env))]
    await worker.run_once()
    async with env.db.session() as session:
        paper = await session.get(ExamPaper, UUID(approved.json()["paper"]["id"]))
        assert paper.status == "draft", f"paper status={paper.status}"


# --- R04：派发前原子预算核查 ------------------------------------------------

async def test_call_limit_cannot_be_bypassed_by_prequeued_jobs(cloud):
    items = await seed_items(cloud.db)
    bank = await create_bank(cloud.client, {"X-CSRF-Token": cloud.client.cookies["training_csrf"]},
                             name=f"rev-{uuid4().hex[:6]}")
    cloud.cfg.cloud_daily_call_limit = 1
    one = await cloud.client.post(f"/api/v1/admin/banks/{bank['id']}/generate", json={
        "knowledge_item_ids": [x["id"] for x in items], "count": 1,
        "idempotency_key": "review-limit-1"})
    assert one.status_code == 200
    two = await cloud.client.post(f"/api/v1/admin/banks/{bank['id']}/generate", json={
        "knowledge_item_ids": [x["id"] for x in items], "count": 2,
        "idempotency_key": "review-limit-2"})
    # 入队闸门或派发闸门至少一处生效：实际外发不得超过 1 次
    worker = make_worker(cloud)
    await worker.run_once()
    await worker.run_once()
    assert cloud.chat.calls <= 1, (
        f"Daily call limit is 1, but dispatched {cloud.chat.calls} offline provider calls")
    if two.status_code == 200:
        from app.jobs.models import AIJob

        async with cloud.db.session() as session:
            states = list(await session.scalars(select(AIJob.state).order_by(AIJob.created_at)))
        assert "failed" in states  # 第二个任务在派发闸门被拒
    cloud.cfg.cloud_daily_call_limit = 50


async def test_cloud_switch_off_blocks_dispatch(cloud):
    items = await seed_items(cloud.db)
    bank = await create_bank(cloud.client, {"X-CSRF-Token": cloud.client.cookies["training_csrf"]},
                             name=f"sw-{uuid4().hex[:6]}")
    response = await cloud.client.post(f"/api/v1/admin/banks/{bank['id']}/generate", json={
        "knowledge_item_ids": [x["id"] for x in items], "count": 1,
        "idempotency_key": f"sw-{uuid4().hex[:6]}"})
    assert response.status_code == 200
    cloud.cfg.cloud_enabled = False  # 入队后关闭云开关
    fresh = FakeChat()
    await make_worker(cloud, chat=fresh).run_once()
    assert fresh.calls == 0
    from app.jobs.models import AIJob

    async with cloud.db.session() as session:
        job = await session.scalar(select(AIJob).order_by(AIJob.created_at.desc()))
        assert job.state == "failed" and job.error_code == "cloud_disabled"
    cloud.cfg.cloud_enabled = True


async def test_budget_resets_next_day(cloud):
    items = await seed_items(cloud.db)
    bank = await create_bank(cloud.client, {"X-CSRF-Token": cloud.client.cookies["training_csrf"]},
                             name=f"day-{uuid4().hex[:6]}")
    cloud.cfg.cloud_daily_call_limit = 1
    ids = [x["id"] for x in items]
    r1 = await cloud.client.post(f"/api/v1/admin/banks/{bank['id']}/generate", json={
        "knowledge_item_ids": ids, "count": 1, "idempotency_key": f"day1-{uuid4().hex[:6]}"})
    assert r1.status_code == 200
    cloud.chat.payloads = ["{\"questions\": []}"]
    await make_worker(cloud).run_once()
    r2 = await cloud.client.post(f"/api/v1/admin/banks/{bank['id']}/generate", json={
        "knowledge_item_ids": ids, "count": 1, "idempotency_key": f"day1b-{uuid4().hex[:6]}"})
    assert r2.status_code == 409  # 当日限额已用
    cloud.clock.advance(days=1)
    r3 = await cloud.client.post(f"/api/v1/admin/banks/{bank['id']}/generate", json={
        "knowledge_item_ids": ids, "count": 1, "idempotency_key": f"day2-{uuid4().hex[:6]}"})
    assert r3.status_code == 200  # 跨日重置
    cloud.clock.advance(days=-1)
    cloud.cfg.cloud_daily_call_limit = 50


# --- R05：导入索引链路与模型隔离 --------------------------------------------

async def test_new_import_reaches_vector_indexing(cloud):
    from pydantic import SecretStr

    from app.jobs.worker import Worker
    from app.knowledge.models import KnowledgeItem

    embedder = FakeEmbedder()
    cloud.cfg.text_embedding_api_key = SecretStr("offline-test-embedding-key")
    cloud.app.state.embedder = embedder
    preview = await cloud.client.post("/api/v1/admin/imports/preview", files={
        "file": ("review.csv", "question,answer\n退货流程,先核实订单再申请售后\n".encode(), "text/csv")
    })
    assert preview.status_code == 200
    committed = await cloud.client.post(
        f"/api/v1/admin/imports/{preview.json()['id']}/commit")
    assert committed.status_code == 200
    worker = Worker(cloud.db, cloud.cfg, cloud.clock, chat=cloud.chat, embedder=embedder)
    for _ in range(3):
        if await worker.run_once() is None:
            break
    async with cloud.db.session() as session:
        rows = list(await session.scalars(select(KnowledgeItem)))
        assert len(rows) == 1
        assert rows[0].embedding is not None, (
            f"Imported knowledge has no embedding; status={rows[0].embedding_status}")
        assert rows[0].embedding_status == "done"
        assert rows[0].embedding_model == embedder.model


async def test_reindex_endpoint_rebuilds_keyword_and_failed(cloud):
    from pydantic import SecretStr

    from app.jobs.worker import Worker
    from app.knowledge.models import KnowledgeItem

    headers = {"X-CSRF-Token": cloud.client.cookies["training_csrf"]}
    preview = await cloud.client.post("/api/v1/admin/imports/preview", headers=headers, files={
        "file": ("reindex.csv", "question,answer\n会员日折扣,全场九折\n".encode(), "text/csv")})
    committed = await cloud.client.post(
        f"/api/v1/admin/imports/{preview.json()['id']}/commit", headers=headers)
    assert committed.status_code == 200
    async with cloud.db.session() as session:
        item = await session.scalar(select(KnowledgeItem))
        assert item.embedding_status == "keyword"  # 云开但无 embedder：降级等待重建

    embedder = FakeEmbedder()
    cloud.cfg.text_embedding_api_key = SecretStr("offline-test-embedding-key")
    cloud.app.state.embedder = embedder
    reindex = await cloud.client.post("/api/v1/admin/knowledge/reindex", headers=headers,
                                      json={"include_keyword": True})
    assert reindex.status_code == 200, reindex.text
    assert reindex.json()["queued"] == 1
    worker = Worker(cloud.db, cloud.cfg, cloud.clock, chat=cloud.chat, embedder=embedder)
    await worker.run_once()
    async with cloud.db.session() as session:
        item = await session.scalar(select(KnowledgeItem))
        assert item.embedding_status == "done" and item.embedding is not None


async def test_retriever_does_not_mix_embedding_models(chat_env):
    env = chat_env
    from app.knowledge.retriever import Retriever

    base = FakeEmbedder()
    qvec = (await base.embed(["退货怎么申请"]))[0]
    retriever = Retriever(env.db, env.cfg, embedder=None)
    # 用不匹配的模型名：不得命中离线替身向量（防止混用语义空间）
    wrong = await retriever.search_with_mode("退货怎么申请", limit=3, qvec=qvec,
                                             model="real-bge-m3")
    assert wrong.mode == "keyword"
    right = await retriever.search_with_mode("退货怎么申请", limit=3, qvec=qvec,
                                             model=base.model)
    assert right.mode == "vector"


# --- R07：搜索脱敏 ----------------------------------------------------------

async def test_search_query_does_not_export_customer_phone(chat_env):
    from app.jobs.worker import Worker

    env = chat_env
    env.cfg.web_search_enabled = True
    env.chat.payloads = [json.dumps({
        "mode": "no_case", "answer": "当前知识库中未检索到可直接适用的案例",
        "citation_ids": [], "search_query": "",
    }, ensure_ascii=False), json.dumps({"answer": "请向主管确认处理方式。"})]
    session_id = await new_session(env)
    sent = await send_message(env, session_id, "客户测试先生电话13800138000，遇到跨境退货怎么处理？")
    assert sent.status_code == 201
    await Worker(env.db, env.cfg, env.clock,
                 chat=env.chat, embedder=env.embedder, search=env.search).run_once()
    assert env.search.calls == 1
    assert "13800138000" not in env.search.last_query, (
        "External search receives the original customer phone number")
    env.cfg.web_search_enabled = False


@pytest.mark.parametrize("raw,forbidden", [
    ("邮箱 zhang.san@example.com 的顾客问退货", "zhang.san@example.com"),
    ("订单号 DD202611280001234 能改地址吗", "DD202611280001234"),
    ("联系人：李四 手机 13912345678", "13912345678"),
])
def test_sanitize_strips_pii(raw, forbidden):
    from app.chat.sanitize import build_search_query, strip_pii

    assert forbidden not in strip_pii(raw)
    cleaned, ok = build_search_query(raw, "")
    if ok:
        assert forbidden not in cleaned


def test_sanitize_blocks_when_only_pii():
    from app.chat.sanitize import build_search_query

    cleaned, ok = build_search_query("13800138000", "13800138000")
    assert ok is False and cleaned == ""


async def test_search_blocked_when_query_unsafe(chat_env):
    from app.jobs.worker import Worker

    env = chat_env
    env.cfg.web_search_enabled = True
    env.chat.payloads = [json.dumps({
        "mode": "no_case", "answer": "当前知识库中未检索到可直接适用的案例",
        "citation_ids": [], "search_query": "",
    }, ensure_ascii=False)]
    session_id = await new_session(env)
    sent = await send_message(env, session_id, "13800138000")
    assert sent.status_code == 201
    await Worker(env.db, env.cfg, env.clock,
                 chat=env.chat, embedder=env.embedder, search=env.search).run_once()
    assert env.search.calls == 0  # 无安全查询：绝不外发
    from app.chat.models import ChatMessage

    async with env.db.session() as session:
        row = await session.scalar(
            select(ChatMessage).where(ChatMessage.role == "assistant")
            .order_by(ChatMessage.created_at.desc()))
        assert row.web_status == "blocked"
    env.cfg.web_search_enabled = False


# --- R08：子调用 unknown 分类 -----------------------------------------------

async def test_advice_timeout_remains_an_unknown_paid_call(chat_env):
    from app.jobs.models import AICall
    from app.jobs.worker import Worker
    from app.providers.chat import ProviderError

    env = chat_env
    env.cfg.web_search_enabled = True

    class TimeoutOnSecondCall:
        calls = 0

        async def complete(self, messages, request_key):
            self.calls += 1
            if self.calls == 2:
                raise ProviderError("provider_result_unknown", "timed out", uncertain=True)
            return {"choices": [{"message": {"content": json.dumps({
                "mode": "no_case", "answer": "当前知识库中未检索到可直接适用的案例",
                "citation_ids": [], "search_query": "跨境退货处理建议",
            }, ensure_ascii=False)}}], "usage": {"total_tokens": 120}}

    provider = TimeoutOnSecondCall()
    session_id = await new_session(env)
    sent = await send_message(env, session_id, "新的跨境退货情况如何核实")
    assert sent.status_code == 201
    await Worker(env.db, env.cfg, env.clock,
                 chat=provider, embedder=env.embedder, search=env.search).run_once()
    assert provider.calls == 2
    async with env.db.session() as session:
        states = list(await session.scalars(
            select(AICall.state).where(AICall.job_id == UUID(sent.json()["job_id"]),
                                       AICall.category == "text")
            .order_by(AICall.created_at)))
    assert states == ["succeeded", "unknown"], (
        f"Uncertain advice response must be unknown, actual states={states}")
    env.cfg.web_search_enabled = False


async def test_embedding_interrupt_keeps_unknown_and_reply_continues(chat_env):
    from app.jobs.models import AICall
    from app.jobs.worker import Worker

    env = chat_env

    class InterruptingEmbedder:
        model = "interrupt-embed"
        dimension = 1024
        calls = 0

        async def embed(self, texts):
            self.calls += 1
            raise asyncio.CancelledError()

    embedder = InterruptingEmbedder()
    env.chat.payloads = [json.dumps({
        "mode": "internal_case", "answer": "按资料处理。",
        "citation_ids": [env.items[0]["id"]]}, ensure_ascii=False)]
    session_id = await new_session(env)
    sent = await send_message(env, session_id, "退货流程是什么")
    assert sent.status_code == 201
    await Worker(env.db, env.cfg, env.clock,
                 chat=env.chat, embedder=embedder, search=env.search).run_once()
    async with env.db.session() as session:
        states = list(await session.scalars(
            select(AICall.state).where(AICall.job_id == UUID(sent.json()["job_id"]),
                                       AICall.category == "embedding")))
    assert states == ["unknown"]
    from app.chat.models import ChatMessage

    async with env.db.session() as session:
        row = await session.get(ChatMessage, UUID(sent.json()["assistant_message_id"]))
        assert row.status == "done"  # 降级关键词检索后回复仍完成
        assert row.retrieval_mode == "keyword"


async def test_search_timeout_keeps_unknown_ledger(chat_env):
    from app.jobs.models import AICall
    from app.jobs.worker import Worker
    from app.providers.web_search import WebSearchError

    env = chat_env
    env.cfg.web_search_enabled = True
    env.search.fail = WebSearchError("search_result_unknown", "timeout", uncertain=True)
    env.chat.payloads = [
        json.dumps({"mode": "no_case", "answer": "当前知识库中未检索到可直接适用的案例",
                    "citation_ids": [], "search_query": "跨境退货 惯例"}, ensure_ascii=False),
        json.dumps({"answer": "当前知识库中未检索到可直接适用的案例。外部线索见标题。"},
                   ensure_ascii=False),
    ]
    session_id = await new_session(env)
    sent = await send_message(env, session_id, "跨境退货关税惯例")
    assert sent.status_code == 201
    await Worker(env.db, env.cfg, env.clock,
                 chat=env.chat, embedder=env.embedder, search=env.search).run_once()
    async with env.db.session() as session:
        states = list(await session.scalars(
            select(AICall.state).where(AICall.job_id == UUID(sent.json()["job_id"]),
                                       AICall.category == "search")))
    assert states == ["unknown"]
    env.search.fail = None
    env.cfg.web_search_enabled = False


# --- R09：smoke 派发前落盘 --------------------------------------------------

async def test_smoke_records_dispatch_before_process_interruption(settings, tmp_path, monkeypatch):
    from pydantic import SecretStr

    import app.providers.embeddings as embeddings
    import scripts.smoke_cloud as smoke

    ledger_file = tmp_path / "review-cloud-ledger.json"
    cfg = settings.model_copy(update={
        "dashscope_api_key": SecretStr("offline-placeholder"),
        "text_embedding_api_key": SecretStr("offline-placeholder"),
    })
    monkeypatch.setattr(smoke, "LEDGER_FILE", ledger_file)
    monkeypatch.setattr(smoke, "LOCK_FILE", tmp_path / "review.lock")
    monkeypatch.setattr(smoke, "get_settings", lambda: cfg)

    class InterruptedEmbedder:
        def __init__(self, cfg):
            self.http = self

        async def aclose(self):
            pass

        async def embed(self, texts):
            raise asyncio.CancelledError()

    monkeypatch.setattr(embeddings, "SiliconFlowEmbedder", InterruptedEmbedder)
    with pytest.raises(asyncio.CancelledError):
        await smoke.run_smoke(False)
    ledger = json.loads(ledger_file.read_text(encoding="utf-8")) if ledger_file.exists() else {}
    assert ledger.get("embedding", {}).get("sent") == 1, (
        "Dispatched smoke call is absent from persistent ledger after interruption")
    dispatched = [e for e in ledger.get("entries", []) if e["state"] in ("dispatched", "unknown")]
    assert dispatched, "中断后的派发条目必须保留为未决/未知，供人工核对"


async def test_smoke_only_search_does_not_consume_text_budget(settings, tmp_path, monkeypatch):
    from pydantic import SecretStr

    import scripts.smoke_cloud as smoke

    ledger_file = tmp_path / "only-search-ledger.json"
    cfg = settings.model_copy(update={
        "dashscope_api_key": SecretStr("offline-placeholder"),
        "text_embedding_api_key": SecretStr("offline-placeholder"),
        "web_search_enabled": False,
    })
    monkeypatch.setattr(smoke, "LEDGER_FILE", ledger_file)
    monkeypatch.setattr(smoke, "LOCK_FILE", tmp_path / "only.lock")
    monkeypatch.setattr(smoke, "get_settings", lambda: cfg)
    with pytest.raises(SystemExit):
        await smoke.run_smoke(False, only_search=True)
    ledger = json.loads(ledger_file.read_text(encoding="utf-8"))
    assert ledger["text"]["sent"] == 0 and ledger["embedding"]["sent"] == 0
    assert ledger["search"]["sent"] == 0  # 未配置 Key：不发送，仅记录 not_configured


# --- R05 round2: index write-back and retrieval must match content version ---

async def test_embedding_cannot_overwrite_a_newer_knowledge_version(cloud):
    """An in-flight v1 embedding must not overwrite a v2 row edited mid-request."""
    from app.jobs.service import JobService
    from app.jobs.worker import Worker
    from app.knowledge.models import KnowledgeItem

    items = await seed_chat_knowledge(cloud.db)
    item_id = UUID(items[0]["id"])
    async with cloud.db.session() as session:
        item = await session.get(KnowledgeItem, item_id)
        item.embedding = [0.0, 1.0] + [0.0] * 1022
        item.embedding_model = "offline-version-probe"
        item.embedding_status = "queued"

    class EditWhileEmbedding:
        model = "offline-version-probe"

        async def embed(self, texts):
            async with cloud.db.session() as session:
                row = await session.get(KnowledgeItem, item_id)
                row.answer = "admin edited content while embedding in flight"
                row.version = 2
                row.embedding_status = "pending"
            return [[1.0] + [0.0] * 1023]

    me = (await cloud.client.get("/api/v1/auth/me")).json()
    jobs = JobService(cloud.db, cloud.cfg, cloud.clock)
    async with cloud.db.session() as session:
        await jobs.enqueue(session, UUID(me["id"]), "embed_knowledge", {
            "item_ids": [str(item_id)], "versions": {str(item_id): 1},
        }, f"round2-version-race-{uuid4().hex[:6]}")
    await Worker(cloud.db, cloud.cfg, cloud.clock,
                 chat=cloud.chat, embedder=EditWhileEmbedding()).run_once()
    async with cloud.db.session() as session:
        row = await session.get(KnowledgeItem, item_id)
        assert row.version == 2
        assert row.embedding_status != "done", (
            "An embedding of version 1 marked the already-edited version 2 as done")
        assert row.embedding[0] != 1.0, "A stale vector overwrote the current knowledge row"


async def test_changed_knowledge_is_not_retrieved_using_the_previous_vector(cloud):
    """Edited-but-not-reindexed content must not be recalled by its stale vector."""
    from app.contracts import Actor
    from app.knowledge.models import KnowledgeItem
    from app.knowledge.retriever import Retriever
    from app.knowledge.service import KnowledgeService

    items = await seed_chat_knowledge(cloud.db)
    item_id = UUID(items[0]["id"])
    vector = [1.0] + [0.0] * 1023
    async with cloud.db.session() as session:
        row = await session.get(KnowledgeItem, item_id)
        row.embedding = vector
        row.embedding_model = "offline-version-probe"
        row.embedding_status = "done"
        row.embedding_version = row.version
    me = (await cloud.client.get("/api/v1/auth/me")).json()
    admin = Actor(UUID(me["id"]), "admin")
    service = KnowledgeService(cloud.db, cloud.cfg, cloud.clock, embedder=object())
    await service.patch_item(admin, item_id, {
        "expected_version": 1, "question": "new stored-value member rules",
        "answer": "admin replaced the topic entirely", "category": "",
    })
    outcome = await Retriever(cloud.db, cloud.cfg).search_with_mode(
        "old return question", qvec=vector, model="offline-version-probe")
    assert all(e.id != str(item_id) for e in outcome.evidence), (
        "The old vector returns the new, unindexed content as a semantic match")


async def test_reindex_after_edit_restores_vector_match(cloud):
    """After reindex the new version vector participates again (degrade is recoverable)."""
    from app.contracts import Actor
    from app.knowledge.models import KnowledgeItem
    from app.knowledge.retriever import Retriever
    from app.knowledge.service import KnowledgeService
    from app.jobs.worker import Worker

    items = await seed_chat_knowledge(cloud.db)
    item_id = UUID(items[0]["id"])
    embedder = FakeEmbedder()
    me = (await cloud.client.get("/api/v1/auth/me")).json()
    admin = Actor(UUID(me["id"]), "admin")
    service = KnowledgeService(cloud.db, cloud.cfg, cloud.clock, embedder=embedder)
    await service.patch_item(admin, item_id, {
        "expected_version": 1, "answer": "edited return policy: nine days"})
    async with cloud.db.session() as session:
        row = await session.get(KnowledgeItem, item_id)
        assert row.embedding_status == "pending"
    old_vec = (await embedder.embed(["edited return policy: nine days"]))[0]
    before = await Retriever(cloud.db, cloud.cfg, embedder=embedder).search_with_mode(
        "edited return policy", qvec=old_vec, model=embedder.model)
    assert all(e.id != str(item_id) for e in before.evidence if before.mode == "vector"), (
        "stale vector must not hit edited content before reindex")
    headers = {"X-CSRF-Token": cloud.client.cookies["training_csrf"]}
    cloud.app.state.embedder = embedder  # reindex endpoint uses app state embedder
    reindex = await cloud.client.post("/api/v1/admin/knowledge/reindex", headers=headers,
                                      json={"item_ids": [str(item_id)]})
    assert reindex.status_code == 200
    await Worker(cloud.db, cloud.cfg, cloud.clock, chat=cloud.chat, embedder=embedder).run_once()
    after = await Retriever(cloud.db, cloud.cfg, embedder=embedder).search_with_mode(
        "edited return policy", qvec=old_vec, model=embedder.model)
    assert after.mode == "vector"
    assert any(e.id == str(item_id) for e in after.evidence)
    async with cloud.db.session() as session:
        row = await session.get(KnowledgeItem, item_id)
        assert row.embedding_version == row.version and row.embedding_status == "done"

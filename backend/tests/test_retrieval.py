"""T02：可追溯 RAG 检索的真实行为测试（真实 PostgreSQL + pgvector，离线向量替身）。"""
import math

import pytest

from tests.helpers import FakeEmbedder, deterministic_vector


@pytest.fixture
async def seeded(app, db, admin_headers, client):
    """导入三条不同主题资料并用替身向量完成索引。"""
    from app.knowledge.service import KnowledgeService
    from app.knowledge.models import KnowledgeItem

    embedder = FakeEmbedder()
    app.state.embedder = embedder
    rows = [
        ("退货怎么申请", "订单页点击申请售后，选择退货退款，七天内寄回", "售后"),
        ("会员有什么折扣", "会员日全场九折，可与店铺券叠加", "会员"),
        ("发什么快递", "默认发中通快递，偏远地区发邮政", "物流"),
    ]
    service = KnowledgeService(db, app.state.settings, app.state.clock, embedder=embedder)
    async with db.session() as session:
        items = []
        for i, (q, a, cat) in enumerate(rows, start=1):
            item = KnowledgeItem(file_hash="seedhash", row_number=i, source_label="训练样例",
                                 question=q, answer=a, category=cat, source_locator=f"seedhash#r{i}",
                                 status="active", version=1)
            session.add(item)
            items.append(item)
        await session.flush()
        await service.embed_items(session, items)
    return embedder


async def test_vector_search_hits_relevant_item(app, seeded):
    from app.knowledge.retriever import Retriever

    retriever = Retriever(app.state.db, app.state.settings, embedder=seeded)
    evidence = await retriever.search("我想退货，要怎么申请", limit=5)
    assert evidence, "语义检索应命中资料"
    assert evidence[0].text.startswith("订单页点击申请售后") or "退货" in evidence[0].text
    assert all(e.source_locator and e.id for e in evidence)


async def test_query_variation_hits_different_item(app, seeded):
    from app.knowledge.retriever import Retriever

    retriever = Retriever(app.state.db, app.state.settings, embedder=seeded)
    results = await retriever.search("会员日打几折", limit=3)
    assert results
    assert "九折" in results[0].text


async def test_search_mode_reported(app, seeded):
    from app.knowledge.retriever import Retriever

    retriever = Retriever(app.state.db, app.state.settings, embedder=seeded)
    outcome = await retriever.search_with_mode("退货流程", limit=3)
    assert outcome.mode == "vector"
    assert outcome.evidence


async def test_keyword_fallback_without_embedder(app, db, seeded):
    from app.knowledge.retriever import Retriever

    retriever = Retriever(app.state.db, app.state.settings, embedder=None)
    outcome = await retriever.search_with_mode("退货 申请", limit=5)
    assert outcome.mode == "keyword"
    assert any("退货" in e.text or "售后" in e.text for e in outcome.evidence)


async def test_disabled_items_not_retrieved(app, db, seeded):
    from app.knowledge.models import KnowledgeItem
    from app.knowledge.retriever import Retriever
    from sqlalchemy import update

    async with db.session() as session:
        await session.execute(update(KnowledgeItem).where(KnowledgeItem.category == "售后")
                              .values(status="disabled"))
    retriever = Retriever(app.state.db, app.state.settings, embedder=seeded)
    results = await retriever.search("退货怎么申请", limit=5)
    assert all("申请售后" not in e.text for e in results)


# --- 向量校验 ---------------------------------------------------------------

def test_validate_embedding_rejects_bad_dimension():
    from app.providers.embeddings import validate_embedding

    with pytest.raises(ValueError):
        validate_embedding([0.1] * 1023, 1024)


def test_validate_embedding_rejects_nan_inf_zero():
    from app.providers.embeddings import validate_embedding

    nan_vec = [0.0] * 1024
    nan_vec[5] = float("nan")
    with pytest.raises(ValueError):
        validate_embedding(nan_vec, 1024)
    inf_vec = [0.0] * 1024
    inf_vec[7] = float("inf")
    with pytest.raises(ValueError):
        validate_embedding(inf_vec, 1024)
    with pytest.raises(ValueError):
        validate_embedding([0.0] * 1024, 1024)


def test_validate_embedding_accepts_unit_vector():
    from app.providers.embeddings import validate_embedding

    vec = deterministic_vector("正常文本")
    assert len(vec) == 1024
    validate_embedding(vec, 1024)
    assert abs(math.sqrt(sum(v * v for v in vec)) - 1.0) < 1e-6


# --- 索引失败保护 -----------------------------------------------------------

async def test_embed_failure_keeps_existing_index(app, db, seeded):
    """嵌入失败不清空已有向量；embedding_status 标记失败。"""
    from app.knowledge.models import KnowledgeItem
    from app.knowledge.service import KnowledgeService
    from sqlalchemy import select

    service = KnowledgeService(db, app.state.settings, app.state.clock)
    failing = FakeEmbedder(fail_on={"会员"})
    async with db.session() as session:
        items = list(await session.scalars(select(KnowledgeItem)))
        before = {i.id: list(i.embedding) if i.embedding is not None else None for i in items}
        await service.embed_items(session, items, embedder=failing)
    async with db.session() as session:
        after = list(await session.scalars(select(KnowledgeItem)))
    for row in after:
        if before[row.id] is not None:
            assert row.embedding is not None, "失败不能清空旧向量"
    failed = [r for r in after if r.embedding_status == "failed"]
    assert failed, "失败应有明确状态"

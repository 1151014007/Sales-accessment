"""RAG 检索：优先 pgvector 语义召回，未配置/失败时明确降级为关键词。"""
from sqlalchemy import or_, select

from app.contracts import Evidence, SearchOutcome
from app.core.db import Database
from app.knowledge.models import KnowledgeItem
from app.providers.embeddings import validate_embedding


def to_evidence(row: KnowledgeItem, score: float | None = None) -> Evidence:
    return Evidence(
        id=str(row.id),
        text=f"{row.question}\n{row.answer}",
        source_label=row.source_label,
        source_locator=row.source_locator,
        version=row.version,
        question=row.question,
        answer=row.answer,
        category=row.category,
        score=score,
    )


class Retriever:
    def __init__(self, db: Database, cfg, embedder=None):
        self.db, self.cfg = db, cfg
        self.embedder = embedder

    async def search(self, query: str, limit: int = 5,
                     qvec: list[float] | None = None, model: str | None = None) -> list[Evidence]:
        return (await self.search_with_mode(query, limit, qvec=qvec, model=model)).evidence

    async def search_with_mode(self, query: str, limit: int = 5,
                               qvec: list[float] | None = None,
                               model: str | None = None) -> SearchOutcome:
        """model 用于隔离不同向量模型的索引：离线替身向量与真实 BGE 向量不混用。"""
        query = (query or "").strip()
        if not query:
            return SearchOutcome(mode="keyword", evidence=[])
        limit = max(1, min(limit, 20))
        if model is None and self.embedder is not None:
            model = getattr(self.embedder, "model", None)
        if qvec is None:
            qvec = await self._query_vector(query)
        if qvec is not None and model:
            async with self.db.session() as session:
                distance = KnowledgeItem.embedding.cosine_distance(qvec)
                result = await session.execute(
                    select(KnowledgeItem, distance.label("dist"))
                    .where(KnowledgeItem.status == "active",
                           KnowledgeItem.embedding.isnot(None),
                           KnowledgeItem.embedding_model == model,
                           # 只信任与当前内容版本一致的索引；旧向量不得命中新内容
                           KnowledgeItem.embedding_version == KnowledgeItem.version)
                    .order_by(distance)
                    .limit(limit)
                )
                rows = result.all()
                if rows:
                    evidence = [to_evidence(row, score=1.0 - float(dist)) for row, dist in rows]
                    return SearchOutcome(mode="vector", evidence=evidence)
        return SearchOutcome(mode="keyword", evidence=await self._keyword(query, limit))

    async def _query_vector(self, query: str) -> list[float] | None:
        if self.embedder is None:
            return None
        try:
            vec = (await self.embedder.embed([query]))[0]
            validate_embedding(vec, self.cfg.text_embedding_dimension)
            return vec
        except Exception:
            # 向量失败不阻断问答；如实降级为关键词并记录实际模式
            return None

    async def _keyword(self, query: str, limit: int) -> list[Evidence]:
        tokens = [t for t in query.replace("，", " ").replace("？", " ").split() if t]
        if not tokens:
            tokens = [query]
        async with self.db.session() as session:
            conditions = []
            for token in tokens[:8]:
                like = f"%{token}%"
                conditions.append(KnowledgeItem.question.ilike(like))
                conditions.append(KnowledgeItem.answer.ilike(like))
                conditions.append(KnowledgeItem.category.ilike(like))
            rows = list(await session.scalars(
                select(KnowledgeItem)
                .where(KnowledgeItem.status == "active", or_(*conditions))
                .limit(limit * 4)
            ))

            def matches(row: KnowledgeItem) -> int:
                text = f"{row.question}\n{row.answer}\n{row.category}"
                return sum(1 for token in tokens if token in text)

            rows.sort(key=matches, reverse=True)
            return [to_evidence(row, score=float(matches(row))) for row in rows[:limit]]

"""资料管理服务：预览、幂等提交、维护与向量索引。"""
from pathlib import Path
from uuid import UUID

from sqlalchemy import func, select

from app.contracts import Actor, DomainError, require_admin
from app.core.clock import Clock
from app.core.db import Database
from app.jobs.service import JobService
from app.knowledge.importer import file_hash, parse_upload
from app.knowledge.models import ImportBatch, KnowledgeItem
from app.providers.embeddings import validate_embedding


def public_item(row: KnowledgeItem) -> dict:
    return {
        "id": str(row.id),
        "file_hash": row.file_hash,
        "row_number": row.row_number,
        "source_label": row.source_label,
        "source_locator": row.source_locator,
        "source_ref": row.source_ref,
        "question": row.question,
        "answer": row.answer,
        "category": row.category,
        "intent": row.intent,
        "tags": row.tags or [],
        "confidence": row.confidence,
        "content_type": row.content_type,
        "status": row.status,
        "version": row.version,
        "embedding_status": row.embedding_status,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def public_batch(row: ImportBatch) -> dict:
    return {
        "id": str(row.id),
        "file_name": row.file_name,
        "file_hash": row.file_hash,
        "file_size": row.file_size,
        "content_kind": row.content_kind,
        "source_label": row.source_label,
        "status": row.status,
        "total_rows": row.total_rows,
        "valid_rows": row.valid_rows,
        "invalid_rows": row.invalid_rows or [],
        "sample": row.sample or [],
        "item_count": row.item_count,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "committed_at": row.committed_at.isoformat() if row.committed_at else None,
    }


class KnowledgeService:
    def __init__(self, db: Database, cfg, clock: Clock, embedder=None):
        self.db, self.cfg, self.clock = db, cfg, clock
        self.embedder = embedder

    # --- 预览 ---------------------------------------------------------------

    async def preview(self, actor: Actor, filename: str, data: bytes) -> dict:
        require_admin(actor)
        if len(data) > self.cfg.import_max_bytes:
            raise DomainError(413, "file_too_large",
                              f"文件超过 {self.cfg.import_max_bytes // (1024 * 1024)}MiB 限制")
        if not data.strip():
            raise DomainError(422, "empty_file", "文件内容为空")
        digest = file_hash(data)
        async with self.db.session() as session:
            existing = await session.scalar(select(ImportBatch).where(ImportBatch.file_hash == digest))
            if existing is not None:
                return public_batch(existing)
            kind, rows = parse_upload(filename, data)
            valid = [r for r in rows if r.get("valid")]
            invalid = [{"row": r["row"], "reason": r.get("reason", "格式错误")}
                       for r in rows if not r.get("valid")]
            # 原始文件保存在本产品私有 .local，不进 Git
            store_dir: Path = Path(self.cfg.local_root) / "imports"
            store_dir.mkdir(parents=True, exist_ok=True)
            stored = store_dir / f"{digest}.{kind}"
            stored.write_bytes(data)
            batch = ImportBatch(
                file_name=filename or f"import.{kind}",
                file_hash=digest,
                file_size=len(data),
                content_kind=kind,
                source_label=filename or "未命名导入",
                status="preview",
                total_rows=len(rows),
                valid_rows=len(valid),
                invalid_rows=invalid,
                sample=[{k: r[k] for k in ("row", "question", "answer", "category", "intent",
                                           "tags", "source_ref", "confidence", "content_type")}
                        for r in valid[:5]],
                stored_path=str(stored),
                created_by=actor.user_id,
            )
            session.add(batch)
            await session.flush()
            return public_batch(batch)

    # --- 提交 ---------------------------------------------------------------

    async def commit(self, actor: Actor, batch_id: UUID) -> dict:
        require_admin(actor)
        async with self.db.session() as session:
            batch = await session.scalar(
                select(ImportBatch).where(ImportBatch.id == batch_id).with_for_update()
            )
            if batch is None:
                raise DomainError(404, "batch_not_found", "导入批次不存在")
            if batch.status == "committed":
                return {**public_batch(batch), "items": []}
            if batch.valid_rows <= 0:
                raise DomainError(409, "nothing_to_import", "没有有效行可以入库")
            stored = Path(batch.stored_path)
            if not stored.exists():
                raise DomainError(409, "file_missing", "原始文件缺失，请重新上传预览")
            _, rows = parse_upload(batch.file_name, stored.read_bytes())
            existing_rows = set(
                await session.scalars(select(KnowledgeItem.row_number)
                                      .where(KnowledgeItem.file_hash == batch.file_hash))
            )
            # 索引策略先定：云+向量可用 → 入队 embed_knowledge（queued）；
            # 向量可用但云关闭 → pending（等待开启后 reindex）；未配置 → keyword 降级
            if self.embedder is not None and self.cfg.cloud_enabled:
                initial_status = "queued"
            elif self.embedder is None:
                initial_status = "keyword"
            else:
                initial_status = "pending"
            created = []
            for row in rows:
                if not row.get("valid") or row["row"] in existing_rows:
                    continue
                item = KnowledgeItem(
                    batch_id=batch.id,
                    file_hash=batch.file_hash,
                    row_number=row["row"],
                    source_label=batch.source_label,
                    source_locator=f"{batch.file_hash}#r{row['row']}",
                    source_ref=row.get("source_ref", ""),
                    question=row["question"],
                    answer=row["answer"],
                    category=row.get("category", ""),
                    intent=row.get("intent", ""),
                    tags=row.get("tags", []),
                    confidence=row.get("confidence"),
                    content_type=row.get("content_type", ""),
                    status="active",
                    version=1,
                    embedding_status=initial_status,
                )
                session.add(item)
                created.append(item)
            await session.flush()
            batch.status = "committed"
            batch.committed_at = self.clock.now()
            batch.item_count = await session.scalar(
                select(func.count()).select_from(KnowledgeItem)
                .where(KnowledgeItem.file_hash == batch.file_hash)
            )
            if initial_status == "queued":
                jobs = JobService(self.db, self.cfg, self.clock)
                await jobs.enqueue(
                    session, actor.user_id, "embed_knowledge",
                    {"item_ids": [str(i.id) for i in created],
                     "versions": {str(i.id): i.version for i in created}},
                    f"embed-{batch.file_hash[:16]}",
                )
            return {**public_batch(batch), "items": [public_item(i) for i in created]}

    # --- 向量索引 -----------------------------------------------------------

    async def embed_items(self, session, items: list[KnowledgeItem], embedder=None) -> int:
        """为资料建立 1024 维向量；失败保留旧向量并标记状态，不清空索引。"""
        embedder = embedder if embedder is not None else self.embedder
        if not items:
            return 0
        if embedder is None:
            for item in items:
                if item.embedding_status == "pending":
                    item.embedding_status = "keyword"
            return 0
        texts = [f"{item.question}\n{item.answer}" for item in items]
        try:
            vectors = await embedder.embed(texts)
        except Exception:
            for item in items:
                item.embedding_status = "failed"
            return 0
        done = 0
        for item, vec in zip(items, vectors):
            try:
                validate_embedding(vec, self.cfg.text_embedding_dimension)
            except ValueError:
                item.embedding_status = "failed"
                continue
            item.embedding = vec
            item.embedding_model = getattr(embedder, "model", "")
            item.embedding_status = "done"
            # 索引与内容版本绑定：检索只信任匹配当前版本的向量
            item.embedding_version = item.version
            done += 1
        return done

    async def index_pending(self) -> dict:
        """为所有 pending 资料建索引；由 worker 任务调用，账本在任务层记录。"""
        async with self.db.session() as session:
            items = list(await session.scalars(
                select(KnowledgeItem).where(KnowledgeItem.embedding_status == "pending").limit(64)
            ))
            done = await self.embed_items(session, items)
            return {"indexed": done, "pending": len(items) - done}

    async def reindex(self, actor: Actor, item_ids: list[UUID] | None = None,
                      include_keyword: bool = False) -> dict:
        """管理员可操作的向量重建入口：按资料 ID+版本派发，排队状态可见。"""
        require_admin(actor)
        if self.embedder is None:
            raise DomainError(409, "embedding_unconfigured", "向量模型未配置，无法建立语义索引")
        if not self.cfg.cloud_enabled:
            raise DomainError(409, "cloud_disabled", "云调用未启用，索引任务不能入队")
        async with self.db.session() as session:
            stmt = select(KnowledgeItem)
            if item_ids:
                stmt = stmt.where(KnowledgeItem.id.in_(item_ids))
            else:
                statuses = ["pending", "failed", "queued"]
                if include_keyword:
                    statuses.append("keyword")
                stmt = stmt.where(KnowledgeItem.status == "active",
                                  KnowledgeItem.embedding_status.in_(statuses))
            items = list(await session.scalars(stmt.limit(500)))
            if not items:
                return {"queued": 0, "job": None}
            for item in items:
                item.embedding_status = "queued"
            jobs = JobService(self.db, self.cfg, self.clock)
            job = await jobs.enqueue(
                session, actor.user_id, "embed_knowledge",
                {"item_ids": [str(i.id) for i in items],
                 "versions": {str(i.id): i.version for i in items}},
                f"reindex-{self.clock.now().timestamp()}",
            )
            await session.flush()
            from app.jobs.service import public_job

            return {"queued": len(items), "job": public_job(job)}

    # --- 查询与维护 ---------------------------------------------------------

    async def list_batches(self, actor: Actor) -> dict:
        require_admin(actor)
        async with self.db.session() as session:
            rows = list(await session.scalars(
                select(ImportBatch).order_by(ImportBatch.created_at.desc()).limit(100)))
            return {"items": [public_batch(r) for r in rows]}

    async def list_items(self, actor: Actor, page: int = 1, page_size: int = 20,
                         status: str | None = None, keyword: str | None = None) -> dict:
        require_admin(actor)
        page = max(1, page)
        page_size = min(100, max(1, page_size))
        async with self.db.session() as session:
            stmt = select(KnowledgeItem)
            if status in {"active", "disabled"}:
                stmt = stmt.where(KnowledgeItem.status == status)
            if keyword:
                like = f"%{keyword.strip()}%"
                stmt = stmt.where(KnowledgeItem.question.ilike(like)
                                  | KnowledgeItem.answer.ilike(like)
                                  | KnowledgeItem.category.ilike(like))
            total = await session.scalar(select(func.count()).select_from(stmt.subquery()))
            rows = list(await session.scalars(
                stmt.order_by(KnowledgeItem.created_at.desc())
                .offset((page - 1) * page_size).limit(page_size)))
            return {"items": [public_item(r) for r in rows], "total": total,
                    "page": page, "page_size": page_size}

    async def patch_item(self, actor: Actor, item_id: UUID, patch: dict) -> dict:
        require_admin(actor)
        expected = patch.get("expected_version")
        if not isinstance(expected, int):
            raise DomainError(422, "version_required", "需要 expected_version 乐观锁")
        async with self.db.session() as session:
            row = await session.scalar(
                select(KnowledgeItem).where(KnowledgeItem.id == item_id).with_for_update())
            if row is None:
                raise DomainError(404, "item_not_found", "资料不存在")
            if row.version != expected:
                raise DomainError(409, "version_conflict", "资料已被更新，请刷新后重试")
            if "status" in patch:
                if patch["status"] not in {"active", "disabled"}:
                    raise DomainError(422, "invalid_status", "状态只能是 active 或 disabled")
                row.status = patch["status"]
            content_changed = False
            for field in ("question", "answer", "category", "intent", "content_type", "source_label"):
                if field in patch and isinstance(patch[field], str):
                    setattr(row, field, patch[field].strip())
                    content_changed = True
            if "tags" in patch and isinstance(patch["tags"], list):
                row.tags = [str(t)[:40] for t in patch["tags"]][:20]
                content_changed = True
            if content_changed:
                # 内容变更后旧向量视为待重建；保留旧向量以便降级检索
                row.embedding_status = "pending" if self.embedder is not None else "keyword"
            row.version += 1
            await session.flush()
            await session.refresh(row)
            return public_item(row)

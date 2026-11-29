"""单并发轻量 SQL worker：领取任务→处理→落账；不引入 Redis/Celery。"""
import asyncio
import logging
from uuid import UUID, uuid4

from sqlalchemy import select

from app.contracts import DomainError
from app.jobs.handlers import HANDLERS
from app.jobs.models import AIJob
from app.jobs.service import JobService
from app.providers.chat import AliyunChat, ProviderError

log = logging.getLogger("training.worker")


def default_chat(cfg):
    if cfg.chat_configured and cfg.cloud_enabled:
        return AliyunChat(cfg)
    return None


def default_embedder(cfg):
    if cfg.embedding_configured and cfg.cloud_enabled:
        from app.providers.embeddings import SiliconFlowEmbedder

        return SiliconFlowEmbedder(cfg)
    return None


def default_search(cfg):
    if cfg.web_search_enabled and cfg.web_search_configured and cfg.cloud_enabled:
        from app.providers.web_search import create_search

        return create_search(cfg)
    return None


class WorkerContext:
    def __init__(self, db, cfg, clock, chat=None, embedder=None, search=None):
        self.db, self.cfg, self.clock = db, cfg, clock
        self.chat = chat if chat is not None else default_chat(cfg)
        self.embedder = embedder if embedder is not None else default_embedder(cfg)
        self.search = search if search is not None else default_search(cfg)
        self.service = JobService(db, cfg, clock)

    @staticmethod
    def chat_document(response):
        return AliyunChat.document(response)

    def retriever(self):
        from app.knowledge.retriever import Retriever

        # 查询向量在 handler 中经账本派发，检索器不再自行调用 embedder
        return Retriever(self.db, self.cfg, embedder=None)


class Worker:
    def __init__(self, db, cfg, clock, chat=None, embedder=None, search=None):
        self.ctx = WorkerContext(db, cfg, clock, chat=chat, embedder=embedder, search=search)
        self.worker_id = f"worker-{uuid4().hex[:8]}"

    async def run_once(self) -> UUID | None:
        lease = await self.ctx.service.claim(self.worker_id)
        if lease is None:
            return None
        async with self.ctx.db.session() as session:
            job = await session.scalar(select(AIJob).where(AIJob.id == lease.job_id))
            kind = job.kind
            job_id = job.id
        handler = HANDLERS.get(kind)
        if handler is None:
            await self.ctx.service.finish(lease, "failed", error_code="unknown_kind",
                                          error_message=f"未注册的任务类型 {kind}")
            return job_id
        try:
            await handler(self.ctx, lease, await self._reload(lease))
        except DomainError as error:
            # 派发前守护（如配置漂移）：确定性失败，不派发、不重发
            await self._safe_fail(lease, error.code, error.message, uncertain=False)
        except ProviderError as error:
            await self._safe_fail(lease, error.code, str(error), error.uncertain)
        except Exception as error:  # 处理崩溃不重复付费：状态回到可核对
            log.exception("job handler crashed")
            await self._safe_fail(lease, "handler_error", str(error)[:200], uncertain=False)
        return job_id

    async def _reload(self, lease) -> AIJob:
        async with self.ctx.db.session() as session:
            job = await session.scalar(select(AIJob).where(AIJob.id == lease.job_id))
            # 复制出脱离会话的快照供 handler 读取（handler 内部自行开事务写库）
            snapshot = AIJob()
            for field in ("id", "owner_id", "kind", "idempotency_key", "input_hash",
                          "input_snapshot", "provider_config_hash", "state", "result",
                          "error_code", "error_message", "response", "worker_id", "fence"):
                setattr(snapshot, field, getattr(job, field))
            return snapshot

    async def _safe_fail(self, lease, code: str, message: str, uncertain: bool):
        try:
            if uncertain:
                await self.ctx.service.record_failure(lease, None, "needs_check", code, message)
            else:
                await self.ctx.service.finish(lease, "failed", error_code=code,
                                              error_message=message)
        except Exception:
            log.exception("failed to record job failure (lease likely lost)")

    async def run_forever(self, poll_seconds: float = 1.0):
        log.info("worker %s started", self.worker_id)
        while True:
            try:
                processed = await self.run_once()
            except Exception:
                log.exception("worker loop error")
                processed = None
            if processed is None:
                await asyncio.sleep(poll_seconds)


async def main(argv: list[str] | None = None):
    """真实 worker 入口：`python -m app.jobs.worker [--drain]`。

    --drain：处理完当前队列后退出（用于容器化离线集成检查/排障）。
    """
    import sys

    args = argv if argv is not None else sys.argv[1:]
    from app.core.clock import Clock
    from app.core.config import get_settings
    from app.core.db import Database

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = get_settings()
    cfg.validate_runtime()
    db = Database(cfg.database_url)
    worker = Worker(db, cfg, Clock())
    try:
        if "--drain" in args:
            processed = 0
            while True:
                job_id = await worker.run_once()
                if job_id is None:
                    break
                processed += 1
                log.info("drained job %s", job_id)
            log.info("drain finished: %s jobs", processed)
        else:
            await worker.run_forever()
    finally:
        await db.close()


if __name__ == "__main__":
    asyncio.run(main())

"""Docker worker 离线集成探针：入队/断言两步，配合 verify_worker_docker.ps1 使用。

enqueue：向探针库写入一个 generate_questions 任务（云开关仅进程级打开，
          容器 worker 侧模型 Key 置空 => 真实入口消费但绝不外发）。
assert ：断言任务被真实 worker 消费为 failed(chat_unavailable)，且 ai_calls 为 0。
"""
import asyncio
import sys
from uuid import UUID

from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.db import Database
from app.jobs.models import AICall, AIJob
from app.jobs.service import JobService

PROBE_INPUT = {"bank_id": "00000000-0000-0000-0000-000000000000",
               "count": 1, "evidence": [], "bank_stems": []}


async def enqueue():
    from app.auth.models import User
    from app.core.clock import Clock

    cfg = get_settings()
    if not cfg.cloud_enabled:
        raise SystemExit("probe enqueue 需要进程级 CLOUD_ENABLED=true（仅打开入队闸门，不外发）")
    db = Database(cfg.database_url)
    try:
        async with db.session() as session:
            user = await session.scalar(select(User).limit(1))
            if user is None:
                raise SystemExit("探针库没有用户，先执行迁移/种子")
            jobs = JobService(db, cfg, Clock())
            job = await jobs.enqueue_detached(user.id, "generate_questions", PROBE_INPUT,
                                              "worker-probe-1")
        print(job.id)
    finally:
        await db.close()


async def assert_consumed(job_id: str):
    cfg = get_settings()
    db = Database(cfg.database_url)
    try:
        async with db.session() as session:
            job = await session.get(AIJob, UUID(job_id))
            if job is None:
                raise SystemExit("探针任务不存在")
            calls = await session.scalar(
                select(func.count()).select_from(AICall).where(AICall.job_id == job.id))
        print(f"state={job.state} error_code={job.error_code} ai_calls={calls}")
        if job.state != "failed" or job.error_code != "chat_unavailable":
            raise SystemExit("worker 未按预期消费探针任务（真实入口未生效？）")
        if calls != 0:
            raise SystemExit("探针任务产生了调用账本记录，违反零外发预期")
        print("PROBE OK: 真实 Docker worker 入口消费任务且零外发")
    finally:
        await db.close()


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "enqueue"
    if mode == "enqueue":
        asyncio.run(enqueue())
    else:
        asyncio.run(assert_consumed(sys.argv[2]))

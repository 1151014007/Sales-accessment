"""重置演示库中的过程性数据，使端到端验收可重复运行。

只删除学习/考核/会话/任务等过程数据并回拨演示学员注册时间；
保留用户、资料、题库与发布状态。仅用于本地演示库（E2E 前置）。
"""
import asyncio
from datetime import timedelta

from sqlalchemy import select, text

from app.core.clock import Clock
from app.core.config import get_settings
from app.core.db import Database

# 固定白名单，按外键依赖顺序删除
TABLES_IN_ORDER = [
    "exam_decisions", "human_grades", "objective_results", "exam_answers",
    "exam_questions", "exam_papers", "exam_applications",
    "practice_attempts", "question_progress", "learning_enrollments",
    "chat_messages", "chat_sessions",
    "ai_calls", "ai_jobs", "audit_events",
]


async def reset(database_url: str | None = None, learner: str = "demo-learner"):
    from app.auth.models import User

    cfg = get_settings()
    db = Database(database_url or cfg.database_url)
    try:
        async with db.session() as session:
            for table in TABLES_IN_ORDER:
                await session.execute(text(f"DELETE FROM training.{table}"))
            row = await session.scalar(select(User).where(User.username == learner))
            if row is not None:
                row.registered_at = Clock().now() - timedelta(days=9)
        print(f"演示数据已重置；{learner} 注册时间回拨为 9 天前（测试夹具）。")
    finally:
        await db.close()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="重置演示库过程数据（保留资料/题库/用户）")
    parser.add_argument("--database-url", default=None)
    parser.add_argument("--learner", default="demo-learner")
    args = parser.parse_args()
    asyncio.run(reset(args.database_url, args.learner))

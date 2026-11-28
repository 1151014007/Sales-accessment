"""初始化：运行迁移并创建管理员账号；重复执行不换密码、不重复建号。"""
import asyncio
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]


def run_migrations():
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND, capture_output=True, text=True,
    )
    if result.returncode != 0:
        print(result.stdout)
        print(result.stderr, file=sys.stderr)
        raise SystemExit("alembic upgrade head 失败")
    print("数据库迁移已到 head。")


async def create_admin():
    from app.auth.service import bootstrap_admin
    from app.core.config import get_settings
    from app.core.db import Database

    cfg = get_settings()
    cfg.validate_runtime()
    db = Database(cfg.database_url)
    try:
        result = await bootstrap_admin(db, cfg)
        if result["created"]:
            print(f"管理员 {result['username']} 已创建；密码在 .env 的 BOOTSTRAP_ADMIN_PASSWORD。")
        else:
            print(f"管理员 {result['username']} 已存在；保持原密码不变。")
    finally:
        await db.close()


if __name__ == "__main__":
    run_migrations()
    asyncio.run(create_admin())

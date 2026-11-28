"""发布前校验：密钥扫描（Git 候选/前端产物）、配置齐备、忽略规则。

只做只读检查与报告；--offline 跳过数据库连通检查（CI 用）。
任何真实密钥值都不打印，只报告出现位置与字段名。
"""
import argparse
import subprocess
import sys

from dotenv import dotenv_values

from app.core.config import ROOT

SECRET_FIELDS = ["DASHSCOPE_API_KEY", "TEXT_EMBEDDING_API_KEY", "TAVILY_API_KEY",
                 "SESSION_SECRET", "POSTGRES_PASSWORD", "BOOTSTRAP_ADMIN_PASSWORD"]


def git_tracked_files() -> list[str]:
    import shutil

    git_exe = shutil.which("git") or r"E:\Git\cmd\git.exe"
    result = subprocess.run([git_exe, "ls-files"], cwd=ROOT, capture_output=True, text=True)
    if result.returncode != 0:
        raise SystemExit("无法列出 Git 跟踪文件")
    return [line for line in result.stdout.splitlines() if line.strip()]


def scan() -> int:
    env = dotenv_values(ROOT / ".env")
    secrets = {field: env.get(field, "") for field in SECRET_FIELDS}
    secrets = {k: v for k, v in secrets.items() if v and len(v) >= 8}
    if not secrets:
        print("警告：.env 中没有可扫描的秘密字段（可能尚未配置）")
    problems = 0

    # 1) .env / .local 不得被 Git 跟踪
    tracked = git_tracked_files()
    for forbidden in (".env",):
        if forbidden in tracked:
            print(f"[FAIL] {forbidden} 被 Git 跟踪")
            problems += 1
    for path in tracked:
        if path.startswith(".local/") or "/.local/" in path:
            print(f"[FAIL] 私有目录文件被 Git 跟踪: {path}")
            problems += 1

    # 2) Git 候选内容不含真实密钥
    for path in tracked:
        full = ROOT / path
        if not full.is_file() or full.stat().st_size > 5 * 1024 * 1024:
            continue
        try:
            content = full.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for field, value in secrets.items():
            if value in content:
                print(f"[FAIL] Git 候选文件包含真实 {field}: {path}")
                problems += 1

    # 3) 前端构建产物不含密钥
    dist = ROOT / "frontend" / "dist"
    if dist.exists():
        for file in dist.rglob("*"):
            if not file.is_file():
                continue
            content = file.read_text(encoding="utf-8", errors="ignore")
            for field, value in secrets.items():
                if value in content:
                    print(f"[FAIL] 前端产物包含真实 {field}: {file}")
                    problems += 1
    else:
        print("[INFO] frontend/dist 不存在，跳过产物扫描（构建后再跑一次）")

    # 4) 模板秘密字段必须为空
    example = dotenv_values(ROOT / ".env.example")
    for field in SECRET_FIELDS:
        if example.get(field):
            print(f"[FAIL] .env.example 的 {field} 必须为空")
            problems += 1

    if problems == 0:
        print("[OK] 密钥扫描通过：Git 候选、模板与前端产物均不含真实密钥")
    return problems


def check_runtime() -> int:
    problems = 0
    from app.core.config import get_settings

    try:
        cfg = get_settings()
        cfg.validate_runtime()
        print("[OK] 运行配置校验通过（DATABASE_URL/SESSION_SECRET）")
    except Exception as error:
        print(f"[FAIL] 配置校验失败: {error}")
        problems += 1
    return problems


def check_db() -> int:
    import asyncio

    from app.core.config import get_settings
    from app.core.db import Database

    async def ready() -> bool:
        cfg = get_settings()
        db = Database(cfg.database_url)
        try:
            return await db.ready()
        finally:
            await db.close()

    if asyncio.run(ready()):
        print("[OK] 数据库连通")
        return 0
    print("[FAIL] 数据库不可达")
    return 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="发布前只读校验")
    parser.add_argument("--offline", action="store_true", help="跳过数据库连通检查")
    args = parser.parse_args()
    total = scan() + check_runtime()
    if not args.offline:
        total += check_db()
    sys.exit(1 if total else 0)

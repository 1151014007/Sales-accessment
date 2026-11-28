"""备份与恢复：pg_dump 业务库 → .local/backups；恢复到全新 *_test 库并校验计数。

只操作本项目容器与数据库；绝不覆盖业务库或触碰其他项目资源。
用法：
  uv run python -m scripts.backup backup
  uv run python -m scripts.backup restore            # 恢复到 sales_training_restore_test
"""
import argparse
from datetime import datetime
import subprocess
import sys
from pathlib import Path

from app.core.config import ROOT

CONTAINER = "ecommerce-sales-training-db-1"
BACKUP_DIR = ROOT / ".local" / "backups"
SOURCE_DB = "sales_training"
RESTORE_DB = "sales_training_restore_test"
TABLES = ["training.users", "training.knowledge_items", "training.bank_versions",
          "training.question_revisions", "training.exam_applications", "training.chat_messages"]


def docker_exec(args: list[str], capture=True) -> str:
    result = subprocess.run(["docker", "exec", CONTAINER, *args],
                            capture_output=capture, text=True)
    if result.returncode != 0:
        print(result.stderr, file=sys.stderr)
        raise SystemExit(f"docker exec 失败: {' '.join(args[:3])}…")
    return result.stdout


def backup() -> Path:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = BACKUP_DIR / f"training-{stamp}.dump"
    # 通过容器内 pg_dump 导出自定义格式；口令不出现在命令行（容器内信任连接）
    dump = subprocess.run(
        ["docker", "exec", CONTAINER, "pg_dump", "-U", "training", "-d", SOURCE_DB, "-Fc"],
        capture_output=True)
    if dump.returncode != 0:
        print(dump.stderr.decode(errors="replace"), file=sys.stderr)
        raise SystemExit("pg_dump 失败")
    target.write_bytes(dump.stdout)
    print(f"备份完成：{target}（{target.stat().st_size} 字节）")
    return target


def restore(dump_file: Path | None = None):
    if dump_file is None:
        dumps = sorted(BACKUP_DIR.glob("training-*.dump"))
        if not dumps:
            raise SystemExit("没有可用备份；先运行 backup")
        dump_file = dumps[-1]
    print(f"使用备份：{dump_file}")
    # 全新 _test 目标库；存在即重建，绝不写回业务库
    docker_exec(["psql", "-U", "training", "-d", "postgres", "-c",
                 f'DROP DATABASE IF EXISTS {RESTORE_DB} WITH (FORCE);'])
    docker_exec(["psql", "-U", "training", "-d", "postgres", "-c",
                 f"CREATE DATABASE {RESTORE_DB} OWNER training;"])
    copy = subprocess.run(["docker", "cp", str(dump_file), f"{CONTAINER}:/tmp/restore.dump"],
                          capture_output=True, text=True)
    if copy.returncode != 0:
        raise SystemExit("docker cp 失败")
    docker_exec(["pg_restore", "-U", "training", "-d", RESTORE_DB, "--no-owner",
                 "/tmp/restore.dump"])
    docker_exec(["rm", "-f", "/tmp/restore.dump"])
    print(f"已恢复到独立库 {RESTORE_DB}，校验计数：")
    for table in TABLES:
        out = docker_exec(["psql", "-U", "training", "-d", RESTORE_DB, "-t", "-A", "-c",
                           f"SELECT count(*) FROM {table}"])
        src = docker_exec(["psql", "-U", "training", "-d", SOURCE_DB, "-t", "-A", "-c",
                           f"SELECT count(*) FROM {table}"])
        mark = "OK" if out.strip() == src.strip() else "MISMATCH"
        print(f"  {table}: restored={out.strip()} source={src.strip()} [{mark}]")
        if mark != "OK":
            raise SystemExit("恢复校验失败")
    print("恢复校验通过；业务库未被修改。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="备份/恢复本项目数据库")
    parser.add_argument("action", choices=["backup", "restore"])
    parser.add_argument("--file", type=Path, default=None)
    args = parser.parse_args()
    if args.action == "backup":
        backup()
    else:
        restore(args.file)

"""首次安全创建本应用私有 .env；已有文件保持原字节。

模型连接字段按交接文档白名单从素材中心/直播切片 .env 只读复制，
仅填充目标文件中为空的字段；不打印任何真实值，只报告字段是否齐备。
"""
import argparse
import os
from pathlib import Path
import secrets

from dotenv import dotenv_values

from app.core.config import ROOT

# 交接文档《中文ENV配置与复用位置》中的白名单字段（仅模型连接，不含数据库/会话/端口）。
MODEL_WHITELIST = [
    "DASHSCOPE_API_KEY", "DASHSCOPE_BASE_URL", "ANSWER_MODEL",
    "TEXT_EMBEDDING_PROVIDER", "TEXT_EMBEDDING_API_KEY", "TEXT_EMBEDDING_BASE_URL",
    "TEXT_EMBEDDING_MODEL", "TEXT_EMBEDDING_DIMENSION",
]

# 只读来源，按优先顺序；不存在则跳过。绝不修改这些文件。
DEFAULT_SOURCES = [
    Path("E:/Desktop/dw/github-ready/multimodal-asset-platform/.env"),
    Path("E:/Desktop/dw/github-ready/ecommerce-livestream-clipper/.env"),
    Path("E:/Desktop/dw/github-ready/ecommerce-content-platform/.env"),
]

SECRET_FIELDS = {"POSTGRES_PASSWORD", "SESSION_SECRET", "BOOTSTRAP_ADMIN_PASSWORD",
                 "DASHSCOPE_API_KEY", "TEXT_EMBEDDING_API_KEY", "TAVILY_API_KEY"}


def _generated_values() -> dict:
    password = secrets.token_hex(24)
    base = f"postgresql+asyncpg://training:{password}@127.0.0.1:15437"
    return {
        "POSTGRES_PASSWORD": password,
        "DATABASE_URL": f"{base}/sales_training",
        "TEST_DATABASE_URL": f"{base}/sales_training_test",
        "SESSION_SECRET": secrets.token_urlsafe(48),
        "BOOTSTRAP_ADMIN_PASSWORD": secrets.token_urlsafe(24),
    }


def configure(path: Path | None = None, template: Path | None = None) -> bool:
    """创建 .env；已存在时不做任何修改并返回 False。"""
    path = path or ROOT / ".env"
    template = template or ROOT / ".env.example"
    if path.exists():
        return False
    generated = _generated_values()
    known = dotenv_values(template)
    assert set(generated) <= set(known), "模板缺少必需字段"
    lines = []
    for line in template.read_text(encoding="utf-8").splitlines():
        key = line.split("=", 1)[0] if "=" in line and not line.startswith("#") else None
        lines.append(f"{key}={generated[key]}" if key in generated else line)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return False
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    return True


def copy_model_fields(path: Path | None = None, sources: list[Path] | None = None) -> list[str]:
    """把白名单模型字段从只读来源填入目标 .env 的空字段；返回被填充的字段名。"""
    path = path or ROOT / ".env"
    if not path.exists():
        return []
    current = dotenv_values(path)
    filled: list[str] = []
    for field in MODEL_WHITELIST:
        if current.get(field):
            continue  # 已有非空配置不覆盖
        for source in sources or DEFAULT_SOURCES:
            if not source.exists():
                continue
            value = dotenv_values(source).get(field, "")
            if value:
                _set_field(path, field, value)
                filled.append(field)
                break
    return filled


def _set_field(path: Path, field: str, value: str):
    lines = path.read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(lines):
        if line.startswith(f"{field}="):
            lines[i] = f"{field}={value}"
            break
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def report(path: Path | None = None):
    """只输出字段是否齐备，不输出值。"""
    path = path or ROOT / ".env"
    if not path.exists():
        print(".env 不存在；先运行 configure_local.py")
        return
    values = dotenv_values(path)
    required = ["DATABASE_URL", "TEST_DATABASE_URL", "SESSION_SECRET", "POSTGRES_PASSWORD",
                "BOOTSTRAP_ADMIN_PASSWORD"]
    print("== 本地生成字段 ==")
    for field in required:
        print(f"  {field}: {'已设置' if values.get(field) else '缺失'}")
    print("== 模型连接白名单 ==")
    for field in MODEL_WHITELIST:
        present = bool(values.get(field))
        label = "已设置" if present else "缺失"
        if field in SECRET_FIELDS and present:
            label = f"已设置(len={len(values[field])})"
        print(f"  {field}: {label}")
    print("== 联网搜索与云开关 ==")
    provider = values.get("WEB_SEARCH_PROVIDER", "aliyun")
    key_field = "DASHSCOPE_API_KEY" if provider == "aliyun" else "TAVILY_API_KEY"
    print(f"  联网搜索: {provider}，{key_field} {'已设置' if values.get(key_field) else '缺失'}")
    print(f"  WEB_SEARCH_ENABLED: {values.get('WEB_SEARCH_ENABLED', 'false')}")
    print(f"  CLOUD_ENABLED: {values.get('CLOUD_ENABLED', 'false')}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="创建/检查本项目私有 .env")
    parser.add_argument("--check", action="store_true", help="只读检查模式：不创建、不复制，仅报告字段齐备状态")
    parser.add_argument("--env", type=Path, default=None, help="目标 .env 路径（默认仓库根目录）")
    args = parser.parse_args()
    target = args.env or ROOT / ".env"
    if args.check:
        report(target)
    else:
        created = configure(target)
        filled = [] if args.check else copy_model_fields(target)
        print("已创建私有 .env（数据库/会话/管理员密码为独立生成）。" if created else "已有 .env 保持原字节。")
        if filled:
            print("本次从只读来源填充的白名单字段: " + ", ".join(filled))
        report(target)

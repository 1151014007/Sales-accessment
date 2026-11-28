"""导入文件解析：标准 CSV（BOM/引号/多行）与结构化 JSON。

来源为数据中台导出：question,answer,category,intent,tags,source,confidence,content_type
最小必需 question、answer；其他字段兼容缺省。必须用标准 CSV 解析器，不按行 split。
"""
import csv
import hashlib
import io
import json

from app.contracts import DomainError

REQUIRED = ("question", "answer")
OPTIONAL = ("category", "intent", "tags", "source", "confidence", "content_type")


def file_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_tags(raw: str) -> list[str]:
    if not raw:
        return []
    return [t.strip() for t in raw.replace("；", ";").replace("，", ",").replace(";", ",").split(",") if t.strip()]


def parse_confidence(raw) -> float | None:
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if 0 <= value <= 1 else None


def _normalize_row(raw: dict, row_number: int) -> dict:
    question = (raw.get("question") or "").strip()
    answer = (raw.get("answer") or "").strip()
    problems = []
    if not question:
        problems.append("缺少 question")
    if not answer:
        problems.append("缺少 answer")
    return {
        "row": row_number,
        "valid": not problems,
        "reason": "；".join(problems),
        "question": question,
        "answer": answer,
        "category": (raw.get("category") or "").strip()[:80],
        "intent": (raw.get("intent") or "").strip()[:80],
        "tags": parse_tags(raw.get("tags") or ""),
        "source_ref": (raw.get("source") or "").strip()[:160],
        "confidence": parse_confidence(raw.get("confidence")),
        "content_type": (raw.get("content_type") or "").strip()[:40],
    }


def parse_csv(data: bytes) -> list[dict]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise DomainError(422, "bad_encoding", "文件不是有效的 UTF-8 编码") from None
    reader = csv.DictReader(io.StringIO(text))
    fields = [(f or "").strip().lstrip("\ufeff") for f in (reader.fieldnames or [])]
    if not all(col in fields for col in REQUIRED):
        raise DomainError(422, "bad_header", "CSV 表头至少需要 question 与 answer 列")
    rows = []
    for i, raw in enumerate(reader, start=1):
        if raw is None:
            continue
        cleaned = {(k or "").strip(): (v or "") for k, v in raw.items() if k}
        rows.append(_normalize_row(cleaned, i))
    return rows


def parse_json(data: bytes) -> list[dict]:
    try:
        payload = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise DomainError(422, "bad_json", "JSON 解析失败") from None
    if isinstance(payload, dict):
        payload = payload.get("items")
    if not isinstance(payload, list):
        raise DomainError(422, "bad_json", "JSON 需要是条目数组或 {items: [...]}")
    rows = []
    for i, raw in enumerate(payload, start=1):
        if not isinstance(raw, dict):
            rows.append({"row": i, "valid": False, "reason": "条目不是对象"})
            continue
        rows.append(_normalize_row({k: str(v) if v is not None else "" for k, v in raw.items()}, i))
    return rows


def parse_upload(filename: str, data: bytes) -> tuple[str, list[dict]]:
    lower = (filename or "").lower()
    if lower.endswith(".json"):
        return "json", parse_json(data)
    if lower.endswith(".csv"):
        return "csv", parse_csv(data)
    # 无扩展名时按内容猜测
    stripped = data.lstrip(b"\xef\xbb\xbf").lstrip()
    if stripped.startswith(b"{") or stripped.startswith(b"["):
        return "json", parse_json(data)
    return "csv", parse_csv(data)

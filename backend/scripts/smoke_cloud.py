"""真实云小样 smoke：显式执行、派发前落盘账本、文件互斥、限额封顶、未知不自动重发。

限额（内部预算，非供应商硬扣费封顶）来自 .env：
  CLOUD_SMOKE_TEXT_MAX_CALLS=4 / CLOUD_SMOKE_EMBEDDING_MAX_CALLS=2 / CLOUD_SMOKE_SEARCH_MAX_CALLS=1
账本 .local/cloud-ledger.json 跨重启与重复执行累计；超限直接拒绝执行。

关键顺序：reserve(sent+1, state=dispatched) 先持久化 → 外发 → resolve(succeeded/failed/unknown)。
进程在派发后中断：账本保留 sent 计数与 dispatched 条目（视为未知），重跑不会恢复额度、
不会重复外发同一条目。并发执行由锁文件串行化，重复执行不重置账本。

用法：
  uv run python -m scripts.smoke_cloud               # 1 次向量 + 1 次文本
  uv run python -m scripts.smoke_cloud --search      # 上述 + 1 次搜索（默认复用阿里云 Key）
  uv run python -m scripts.smoke_cloud --only-search # 只补搜索，不重跑文本/向量
"""
import asyncio
from datetime import datetime, timezone
import json
import os
import time
from uuid import uuid4

from app.core.config import ROOT, get_settings

LEDGER_FILE = ROOT / ".local" / "cloud-ledger.json"
LOCK_FILE = ROOT / ".local" / "cloud-ledger.lock"


class LedgerLock:
    """跨进程互斥：O_EXCL 锁文件 + 超时重试。"""

    def __init__(self, timeout: float = 30.0):
        self.timeout = timeout
        self.fd = None

    def __enter__(self):
        LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                self.fd = os.open(LOCK_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(self.fd, str(os.getpid()).encode())
                return self
            except FileExistsError:
                if time.monotonic() > deadline:
                    raise SystemExit("另一个 smoke 进程持有账本锁，稍后重试") from None
                time.sleep(0.2)

    def __exit__(self, *args):
        if self.fd is not None:
            os.close(self.fd)
        try:
            os.unlink(LOCK_FILE)
        except OSError:
            pass


def load_ledger() -> dict:
    base = {"text": {"sent": 0, "succeeded": 0, "failed": 0, "unknown": 0},
            "embedding": {"sent": 0, "succeeded": 0, "failed": 0, "unknown": 0},
            "search": {"sent": 0, "succeeded": 0, "failed": 0, "unknown": 0},
            "entries": [], "runs": []}
    if LEDGER_FILE.exists():
        stored = json.loads(LEDGER_FILE.read_text(encoding="utf-8"))
        for key in ("text", "embedding", "search"):
            if isinstance(stored.get(key), dict):
                base[key].update(stored[key])
        if isinstance(stored.get("entries"), list):
            base["entries"] = stored["entries"]
        if isinstance(stored.get("runs"), list):
            base["runs"] = stored["runs"]
    return base


def save_ledger(ledger: dict):
    LEDGER_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = LEDGER_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, LEDGER_FILE)


def guard_budget(ledger: dict, cfg, category: str, count: int = 1):
    limits = {"text": cfg.cloud_smoke_text_max_calls,
              "embedding": cfg.cloud_smoke_embedding_max_calls,
              "search": cfg.cloud_smoke_search_max_calls}
    if ledger[category]["sent"] + count > limits[category]:
        raise SystemExit(f"预算拒绝：{category} 已发送 {ledger[category]['sent']}，"
                         f"上限 {limits[category]}（跨运行累计，含未决 dispatched）。不自动重发。")


def reserve(ledger: dict, category: str, extra: dict | None = None) -> str:
    """外发前原子持久化派发记录；返回条目 ID。"""
    entry_id = uuid4().hex
    ledger[category]["sent"] += 1
    ledger["entries"].append({
        "id": entry_id, "kind": category, "state": "dispatched",
        "sent_at": datetime.now(timezone.utc).isoformat(),
        **(extra or {}),
    })
    save_ledger(ledger)
    return entry_id


def resolve(ledger: dict, category: str, entry_id: str, state: str, extra: dict | None = None):
    ledger[category][state] = ledger[category].get(state, 0) + 1
    for entry in ledger["entries"]:
        if entry["id"] == entry_id:
            entry["state"] = state
            entry["resolved_at"] = datetime.now(timezone.utc).isoformat()
            if extra:
                entry.update(extra)
    save_ledger(ledger)


async def _step_embedding(cfg, ledger, run):
    from app.providers.embeddings import SiliconFlowEmbedder, validate_embedding

    guard_budget(ledger, cfg, "embedding")
    entry_id = reserve(ledger, "embedding")
    step = {"kind": "embedding", "entry_id": entry_id,
            "sent_at": datetime.now(timezone.utc).isoformat()}
    embedder = SiliconFlowEmbedder(cfg)
    try:
        vectors = await embedder.embed(["顾客询问七天无理由退货如何申请"])
        validate_embedding(vectors[0], cfg.text_embedding_dimension)
        resolve(ledger, "embedding", entry_id, "succeeded")
        step.update(state="succeeded", dimension=len(vectors[0]),
                    finite=True, model=cfg.text_embedding_model)
    except asyncio.CancelledError:
        resolve(ledger, "embedding", entry_id, "unknown", {"note": "进程中断，结果未知"})
        raise
    except Exception as error:
        resolve(ledger, "embedding", entry_id, "failed", {"error": str(error)[:200]})
        step.update(state="failed", error=str(error)[:200])
    finally:
        await embedder.http.aclose()
    run["steps"].append(step)
    save_ledger(ledger)


async def _step_text(cfg, ledger, run):
    from app.providers.chat import AliyunChat

    guard_budget(ledger, cfg, "text")
    entry_id = reserve(ledger, "text")
    step = {"kind": "text", "entry_id": entry_id,
            "sent_at": datetime.now(timezone.utc).isoformat()}
    chat = AliyunChat(cfg)
    try:
        response = await chat.complete([
            {"role": "system", "content": "你是电商培训平台的自检程序，只输出 JSON。"},
            {"role": "user", "content": '请输出 {"ok": true}'},
        ], request_key=f"smoke-{entry_id}")
        doc = chat.document(response)
        resolve(ledger, "text", entry_id, "succeeded", {"usage": response.get("usage", {})})
        step.update(state="succeeded", model=cfg.answer_model,
                    usage=response.get("usage", {}), returned_keys=sorted(doc.keys())[:5])
    except asyncio.CancelledError:
        resolve(ledger, "text", entry_id, "unknown", {"note": "进程中断，结果未知"})
        raise
    except Exception as error:
        uncertain = getattr(error, "uncertain", False)
        state = "unknown" if uncertain else "failed"
        resolve(ledger, "text", entry_id, state, {"error": str(error)[:200]})
        step.update(state=state, error=str(error)[:200],
                    note="未知结果不自动重发；请核对供应商账单后人工处理" if uncertain else "")
    finally:
        await chat.http.aclose()
    run["steps"].append(step)
    save_ledger(ledger)


async def _step_search(cfg, ledger, run):
    if not cfg.web_search_configured:
        run["steps"].append({"kind": "search", "state": "not_configured",
                             "note": "当前搜索供应商 Key 缺失或 WEB_SEARCH_ENABLED=false；未发送请求"})
        save_ledger(ledger)
        return
    from app.providers.web_search import create_search

    guard_budget(ledger, cfg, "search")
    metadata = {"provider": cfg.web_search_provider,
                "model": cfg.web_search_model if cfg.web_search_provider == "aliyun" else None}
    entry_id = reserve(ledger, "search", metadata)
    step = {"kind": "search", "entry_id": entry_id,
            **metadata,
            "sent_at": datetime.now(timezone.utc).isoformat()}
    response_file = f"search-response-{entry_id}.json"

    def save_response(payload):
        path = LEDGER_FILE.parent / response_file
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)

    search = create_search(cfg, response_sink=save_response)
    try:
        results = await search.search("服饰电商 七天无理由退货 行业惯例", max_results=3)
        usage = getattr(results, "usage", {})
        resolve(ledger, "search", entry_id, "succeeded",
                {"results": [{"title": r.title, "url": r.url} for r in results],
                 "usage": usage, "response_file": response_file if cfg.web_search_provider == "aliyun" else None})
        step.update(state="succeeded", usage=usage,
                    results=[{"title": r.title, "url": r.url} for r in results])
    except asyncio.CancelledError:
        resolve(ledger, "search", entry_id, "unknown", {"note": "进程中断，结果未知"})
        raise
    except Exception as error:
        uncertain = getattr(error, "uncertain", False)
        state = "unknown" if uncertain else "failed"
        resolve(ledger, "search", entry_id, state, {"error": str(error)[:200],
                "usage": getattr(error, "usage", {}),
                "response_file": response_file if (LEDGER_FILE.parent / response_file).exists() else None})
        step.update(state=state, error=str(error)[:200])
    finally:
        await search.http.aclose()
    run["steps"].append(step)
    save_ledger(ledger)


async def run_smoke(with_search: bool, only_search: bool = False):
    cfg = get_settings()
    with LedgerLock():
        ledger = load_ledger()
        run = {"started_at": datetime.now(timezone.utc).isoformat(),
               "mode": "only-search" if only_search else ("with-search" if with_search else "default"),
               "steps": []}

        if not only_search:
            if not cfg.embedding_configured:
                raise SystemExit("TEXT_EMBEDDING_API_KEY 未配置；拒绝执行真实 smoke。")
            if not cfg.chat_configured:
                raise SystemExit("DASHSCOPE_API_KEY 未配置；拒绝执行真实 smoke。")
            await _step_embedding(cfg, ledger, run)
            await _step_text(cfg, ledger, run)
        if with_search or only_search:
            await _step_search(cfg, ledger, run)

        run["finished_at"] = datetime.now(timezone.utc).isoformat()
        ledger["runs"].append(run)
        save_ledger(ledger)

    print(json.dumps(run, ensure_ascii=False, indent=2))
    totals = {k: v for k, v in ledger.items() if k in ("text", "embedding", "search")}
    print("累计账本：", json.dumps(totals, ensure_ascii=False))
    dispatched = [e for e in ledger.get("entries", []) if e["state"] == "dispatched"]
    if dispatched:
        print("存在未决 dispatched 条目（进程中断/未知）：",
              json.dumps([e["id"] for e in dispatched]))
    failed_or_unknown = any(s.get("state") in {"failed", "unknown"} for s in run["steps"])
    raise SystemExit(1 if failed_or_unknown else 0)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="真实云小样（显式执行、派发前落盘账本）")
    parser.add_argument("--search", action="store_true",
                        help="在默认步骤后追加一次真实搜索（默认复用阿里云 Key）")
    parser.add_argument("--only-search", action="store_true",
                        help="只补搜索步骤，不重跑文本/向量（补 Key 后使用，避免重复消费）")
    args = parser.parse_args()
    asyncio.run(run_smoke(args.search, args.only_search))

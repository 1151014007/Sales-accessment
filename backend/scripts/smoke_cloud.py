"""真实云小样 smoke：显式执行、持久账本、限额封顶、未知不自动重发。

限额（内部预算，非供应商硬扣费封顶）来自 .env：
  CLOUD_SMOKE_TEXT_MAX_CALLS=4 / CLOUD_SMOKE_EMBEDDING_MAX_CALLS=2 / CLOUD_SMOKE_SEARCH_MAX_CALLS=1
账本 .local/cloud-ledger.json 跨重启与重复执行累计；超限直接拒绝执行。
用法：uv run python -m scripts.smoke_cloud          # 1 次向量 + 1 次文本
      uv run python -m scripts.smoke_cloud --search # 追加 1 次搜索（需要 TAVILY_API_KEY）
"""
import asyncio
from datetime import datetime, timezone
import json

from app.core.config import ROOT, get_settings

LEDGER_FILE = ROOT / ".local" / "cloud-ledger.json"


def load_ledger() -> dict:
    if LEDGER_FILE.exists():
        return json.loads(LEDGER_FILE.read_text(encoding="utf-8"))
    return {"text": {"sent": 0, "succeeded": 0, "failed": 0, "unknown": 0},
            "embedding": {"sent": 0, "succeeded": 0, "failed": 0, "unknown": 0},
            "search": {"sent": 0, "succeeded": 0, "failed": 0, "unknown": 0},
            "runs": []}


def save_ledger(ledger: dict):
    LEDGER_FILE.parent.mkdir(parents=True, exist_ok=True)
    LEDGER_FILE.write_text(json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8")


def guard_budget(ledger: dict, cfg, category: str, count: int = 1):
    limits = {"text": cfg.cloud_smoke_text_max_calls,
              "embedding": cfg.cloud_smoke_embedding_max_calls,
              "search": cfg.cloud_smoke_search_max_calls}
    if ledger[category]["sent"] + count > limits[category]:
        raise SystemExit(f"预算拒绝：{category} 已发送 {ledger[category]['sent']}，"
                         f"上限 {limits[category]}（跨运行累计）。不自动重发。")


async def run_smoke(with_search: bool):
    cfg = get_settings()
    ledger = load_ledger()
    run = {"started_at": datetime.now(timezone.utc).isoformat(), "steps": []}

    if not cfg.embedding_configured:
        raise SystemExit("TEXT_EMBEDDING_API_KEY 未配置；拒绝执行真实 smoke。")
    if not cfg.chat_configured:
        raise SystemExit("DASHSCOPE_API_KEY 未配置；拒绝执行真实 smoke。")

    # --- 1) 真实向量调用（硅基流动 BAAI/bge-m3, 1024 维） ---
    from app.providers.embeddings import SiliconFlowEmbedder, validate_embedding

    guard_budget(ledger, cfg, "embedding")
    ledger["embedding"]["sent"] += 1
    step = {"kind": "embedding", "sent_at": datetime.now(timezone.utc).isoformat()}
    embedder = SiliconFlowEmbedder(cfg)
    try:
        vectors = await embedder.embed(["顾客询问七天无理由退货如何申请"])
        validate_embedding(vectors[0], cfg.text_embedding_dimension)
        ledger["embedding"]["succeeded"] += 1
        step.update(state="succeeded", dimension=len(vectors[0]),
                    finite=True, model=cfg.text_embedding_model)
    except Exception as error:  # 网络/超时=未知；不自动重试
        uncertain = "timeout" in str(error).lower() or "connect" in str(error).lower()
        key = "unknown" if uncertain else "failed"
        ledger["embedding"][key] += 1
        step.update(state=key, error=str(error)[:200])
    finally:
        await embedder.http.aclose()
    run["steps"].append(step)
    save_ledger(ledger)

    # --- 2) 真实文本调用（Token Plan qwen 聊天） ---
    from app.providers.chat import AliyunChat

    guard_budget(ledger, cfg, "text")
    ledger["text"]["sent"] += 1
    step = {"kind": "text", "sent_at": datetime.now(timezone.utc).isoformat()}
    chat = AliyunChat(cfg)
    try:
        response = await chat.complete([
            {"role": "system", "content": "你是电商培训平台的自检程序，只输出 JSON。"},
            {"role": "user", "content": '请输出 {"ok": true}'},
        ], request_key=f"smoke-{datetime.now(timezone.utc).timestamp()}")
        doc = chat.document(response)
        ledger["text"]["succeeded"] += 1
        usage = response.get("usage", {})
        step.update(state="succeeded", model=cfg.answer_model, usage=usage,
                    returned_keys=sorted(doc.keys())[:5])
    except Exception as error:
        uncertain = getattr(error, "uncertain", False)
        key = "unknown" if uncertain else "failed"
        ledger["text"][key] += 1
        step.update(state=key, error=str(error)[:200],
                    note="未知结果不自动重发；请核对供应商账单后人工处理" if uncertain else "")
    finally:
        await chat.http.aclose()
    run["steps"].append(step)
    save_ledger(ledger)

    # --- 3) 真实搜索调用（可选；需要 TAVILY_API_KEY） ---
    if with_search:
        if not cfg.web_search_configured:
            run["steps"].append({"kind": "search", "state": "not_configured",
                                 "note": "TAVILY_API_KEY 缺失或 WEB_SEARCH_ENABLED=false；联网真实联调待补"})
        else:
            from app.providers.web_search import TavilySearch

            guard_budget(ledger, cfg, "search")
            ledger["search"]["sent"] += 1
            step = {"kind": "search", "sent_at": datetime.now(timezone.utc).isoformat()}
            search = TavilySearch(cfg)
            try:
                results = await search.search("服饰电商 七天无理由退货 行业惯例", max_results=3)
                ledger["search"]["succeeded"] += 1
                step.update(state="succeeded", results=[{"title": r.title, "url": r.url} for r in results])
            except Exception as error:
                uncertain = getattr(error, "uncertain", False)
                key = "unknown" if uncertain else "failed"
                ledger["search"][key] += 1
                step.update(state=key, error=str(error)[:200])
            finally:
                await search.http.aclose()
            run["steps"].append(step)
    else:
        run["steps"].append({"kind": "search", "state": "skipped",
                             "note": "未指定 --search；搜索 Key 缺失时联网真实联调待补"})
    save_ledger(ledger)

    run["finished_at"] = datetime.now(timezone.utc).isoformat()
    ledger["runs"].append(run)
    save_ledger(ledger)

    print(json.dumps(run, ensure_ascii=False, indent=2))
    totals = {k: {kk: vv for kk, vv in v.items()} for k, v in ledger.items() if k != "runs"}
    print("累计账本：", json.dumps(totals, ensure_ascii=False))
    failed_or_unknown = any(s.get("state") in {"failed", "unknown"} for s in run["steps"])
    raise SystemExit(1 if failed_or_unknown else 0)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="真实云小样（显式执行、账本落盘）")
    parser.add_argument("--search", action="store_true", help="追加一次真实 Tavily 搜索（需 Key）")
    args = parser.parse_args()
    asyncio.run(run_smoke(args.search))

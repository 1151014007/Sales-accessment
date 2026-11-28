"""E2E 专用 worker：真实任务管线 + 离线确定性 Provider 替身。

仅用于本地浏览器端到端验证与截图（云默认关闭时的可复现流程）；
生产 worker 是 app/worker.py，按 .env 配置使用真实模型。
本脚本不包含任何绕过业务规则的逻辑：所有校验、状态机与账本走真实代码路径。
"""
import asyncio
import json
import re
from datetime import datetime, timezone

from app.core.clock import Clock
from app.core.config import get_settings
from app.core.db import Database
from app.jobs.worker import Worker

UUID_RE = re.compile(r"item_id: ([0-9a-fA-F-]{36})")


class ScriptedChat:
    """按任务提示词内容返回确定性结构化 JSON（离线，不联网）。"""

    provider = "scripted-offline"
    model = "scripted-offline"

    async def complete(self, messages, request_key):
        prompt = messages[-1]["content"]
        system = messages[0]["content"]
        item_ids = UUID_RE.findall(prompt)
        if "主观变式题" in system or "主观场景题" in prompt:
            count_match = re.search(r"生成 (\d+) 道主观场景题", prompt)
            count = int(count_match.group(1)) if count_match else 4
            questions = []
            for i in range(count):
                ref = item_ids[i % len(item_ids)] if item_ids else None
                if ref is None:
                    break
                questions.append({
                    "scenario": f"场景{i + 1}：顾客购买服饰后提出与所给案例条件不同的售后诉求"
                                f"（例如超出七天但存在质量问题），请说明处理思路与需要确认的事项。",
                    "reference_points": [
                        "先核实订单时间与商品状态（是否影响二次销售）",
                        "引用公司案例区分质量问题与非质量问题的运费责任",
                        "无法确定口径时明确列出需主管确认的事项，不私自承诺",
                    ],
                    "grading_rubric": "满分10分：正确引用内部案例并区分条件4分；"
                                      "处理步骤完整3分；列出待主管确认事项3分。凭空承诺折扣或退换扣至0分。",
                    "category": "售后",
                    "source_refs": [{"item_id": ref}],
                })
            content = json.dumps({"questions": questions}, ensure_ascii=False)
        elif "单项选择题" in system:
            count_match = re.search(r"生成 (\d+) 道单选培训题", prompt)
            count = int(count_match.group(1)) if count_match else 3
            questions = []
            for i in range(count):
                ref = item_ids[i % len(item_ids)] if item_ids else None
                if ref is None:
                    break
                questions.append({
                    "stem": f"变式题{i + 1}：根据所给资料，下列关于售后处理的说法哪项正确？",
                    "options": {"A": "按公司案例流程核实后处理", "B": "直接答应顾客所有要求",
                                "C": "一律拒绝顾客诉求", "D": "让顾客自行联系快递"},
                    "correct_option": "A",
                    "explanation": "依据所给案例：应先核实条件再按公司流程处理，不私自承诺。",
                    "difficulty": "medium",
                    "category": "售后",
                    "source_refs": [{"item_id": ref}],
                })
            content = json.dumps({"questions": questions}, ensure_ascii=False)
        else:
            # 销售问答：有内部资料且问题在业务范围内 → internal_case；
            # 明显超出资料范围（如航天）或无检索结果 → no_case（固定话术）
            question_match = re.search(r"【本轮问题】(.+)", prompt)
            question_text = question_match.group(1) if question_match else ""
            out_of_scope = any(word in question_text for word in ("航天", "太空", "邮轮"))
            if "本轮没有检索到任何内部资料" in prompt or out_of_scope:
                content = json.dumps({
                    "mode": "no_case",
                    "answer": "当前知识库中未检索到可直接适用的案例。建议整理具体场景后向负责人核实公司口径。",
                    "citation_ids": [],
                    "search_query": "服饰电商 售后 惯例",
                }, ensure_ascii=False)
            else:
                ref = item_ids[0] if item_ids else None
                content = json.dumps({
                    "mode": "internal_case",
                    "answer": "参考内部案例：先在订单页核实状态，按售后流程引导顾客提交申请；"
                              "如属质量问题由商家承担运费。涉及额外补偿需主管确认，不私自承诺。",
                    "citation_ids": [ref] if ref else [],
                }, ensure_ascii=False)
        return {"choices": [{"message": {"content": content}}],
                "usage": {"total_tokens": 0, "note": "offline-scripted"}}


class ScriptedEmbedder:
    """确定性字符 n-gram 向量（与测试替身同算法），离线可复现。"""

    provider = "scripted-offline"
    model = "scripted-offline-embed"
    dimension = 1024

    async def embed(self, texts):
        import hashlib
        import math

        vectors = []
        for text in texts:
            vec = [0.0] * 1024
            cleaned = "".join(ch for ch in text if not ch.isspace())
            for width in (1, 2):
                for i in range(len(cleaned) - width + 1):
                    gram = cleaned[i:i + width]
                    h = int(hashlib.sha256(gram.encode()).hexdigest()[:8], 16)
                    vec[h % 1024] += 1.0 / width
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            vectors.append([v / norm for v in vec])
        return vectors


async def drain(database_url: str | None = None, max_jobs: int = 50) -> int:
    cfg = get_settings()
    db = Database(database_url or cfg.database_url)
    worker = Worker(db, cfg, Clock(), chat=ScriptedChat(), embedder=ScriptedEmbedder())
    processed = 0
    try:
        while processed < max_jobs:
            job_id = await worker.run_once()
            if job_id is None:
                break
            processed += 1
            print(f"[{datetime.now(timezone.utc).isoformat()}] processed job {job_id}")
    finally:
        await db.close()
    return processed


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="E2E 离线 worker：处理完当前队列即退出")
    parser.add_argument("--database-url", default=None)
    parser.add_argument("--watch", action="store_true", help="持续轮询（E2E 期间后台运行）")
    args = parser.parse_args()
    if args.watch:
        async def watch_loop():
            cfg = get_settings()
            db = Database(args.database_url or cfg.database_url)
            worker = Worker(db, cfg, Clock(), chat=ScriptedChat(), embedder=ScriptedEmbedder())
            try:
                await worker.run_forever(poll_seconds=0.5)
            finally:
                await db.close()
        asyncio.run(watch_loop())
    else:
        count = asyncio.run(drain(args.database_url))
        print(f"e2e worker drained {count} jobs")

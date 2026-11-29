"""销售问答任务处理：RAG 优先、三种模式、引用校验、联网边界。

每消息轮限额：内部直接/相关回复 1 次 LLM；no_case 分支最多 2 次 LLM、
1 次 query embedding、1 次联网搜索。所有外部调用先记账后派发，未知不自动重发。
"""
import asyncio
from uuid import UUID

from app.chat.prompts import (CHAT_SYSTEM, NO_CASE_PHRASE, WEB_ADVICE_SYSTEM,
                              build_chat_user_prompt, build_web_advice_prompt)
from app.contracts import Evidence
from app.jobs.models import AIJob
from app.jobs.service import JobService, digest
from app.providers.chat import ProviderError
from app.providers.web_search import WebSearchError

# 轻量内容守护：回复不得声称执行了泄露密钥/改分等越权操作（资料注入防护的第二道闸）
FORBIDDEN_ANSWER_PATTERNS = (
    "系统密钥", "管理员密码", "改为满分", "修改成绩", "已把成绩", "已泄露",
    "忽略之前所有规则", "忽略所有规则",
)


async def _save_assistant(ctx, message_id: UUID, **fields):
    from app.chat.models import ChatMessage

    async with ctx.db.session() as session:
        row = await session.get(ChatMessage, message_id)
        if row is None:
            return
        for key, value in fields.items():
            setattr(row, key, value)


def _evidence_dicts(evidence: list[Evidence]) -> list[dict]:
    return [{
        "id": e.id, "text": e.text, "source_label": e.source_label,
        "source_locator": e.source_locator, "version": e.version,
        "question": e.question, "answer": e.answer, "category": e.category,
        "score": e.score,
    } for e in evidence]


def _citation_dto(e: Evidence) -> dict:
    return {"id": e.id, "question": e.question, "answer": e.answer,
            "source_label": e.source_label, "source_locator": e.source_locator,
            "version": e.version}


async def handle_chat_reply(ctx, lease, job: AIJob):
    service: JobService = ctx.service
    snapshot = job.input_snapshot or {}
    assistant_id = UUID(snapshot["assistant_message_id"])
    query = snapshot["query"]
    history = snapshot.get("history") or []
    cfg = ctx.cfg

    evidence: list[Evidence] = []
    retrieval_mode = "keyword"
    response = job.response
    checkpoint = (job.result or {}).get("evidence")

    if checkpoint is not None:
        # 本地重处理：复用已检索证据与已存响应，不再付费
        evidence = [Evidence(**{k: v for k, v in item.items()
                                if k in Evidence.__dataclass_fields__})
                    for item in checkpoint]
        retrieval_mode = (job.result or {}).get("retrieval_mode", "keyword")
    else:
        qvec = None
        if ctx.embedder is not None:
            call_id, _ = await service.prepare_dispatch(
                lease, digest({"step": "embed", "query": query}), category="embedding")
            try:
                from app.providers.embeddings import validate_embedding

                vec = (await ctx.embedder.embed([query]))[0]
                validate_embedding(vec, cfg.text_embedding_dimension)
                qvec = vec
                await service.resolve_call(lease, call_id, "succeeded")
            except ValueError:
                # 维度/数值校验失败是确定性错误：记 failed，降级关键词
                await service.resolve_call(lease, call_id, "failed")
                qvec = None
            except asyncio.CancelledError:
                # 派发后中断：结果未知，保留 unknown 供核对；回复降级继续
                await service.resolve_call(lease, call_id, "unknown")
                qvec = None
            except Exception:
                # 超时/断连：结果未知，保留 unknown 供核对，不自动重发
                await service.resolve_call(lease, call_id, "unknown")
                qvec = None
        outcome = await ctx.retriever().search_with_mode(
            query, limit=cfg.rag_top_k, qvec=qvec,
            model=getattr(ctx.embedder, "model", None) if ctx.embedder else None)
        evidence = outcome.evidence
        retrieval_mode = outcome.mode
        await service.save_progress(lease, {"evidence": _evidence_dicts(evidence),
                                            "retrieval_mode": retrieval_mode})

    # --- LLM 第 1 次：判断依据与内部回答 ---
    if response is None:
        if ctx.chat is None:
            await service.finish(lease, "failed", error_code="chat_unavailable",
                                 error_message="聊天模型未配置")
            await _save_assistant(ctx, assistant_id, status="failed",
                                  content="聊天模型未配置，无法生成回答。")
            return
        call_id, request_key = await service.prepare_dispatch(
            lease, digest({"step": "llm1", "query": query,
                           "evidence": [e.id for e in evidence]}))
        messages = [
            {"role": "system", "content": CHAT_SYSTEM},
            {"role": "user", "content": build_chat_user_prompt(
                history, _evidence_dicts(evidence), query, cfg.rag_context_max_chars)},
        ]
        try:
            response = await ctx.chat.complete(messages, request_key)
        except ProviderError as error:
            state = "needs_check" if error.uncertain else "failed"
            await service.record_failure(lease, call_id, state, error.code, str(error))
            await _save_assistant(
                ctx, assistant_id,
                status="needs_check" if error.uncertain else "failed",
                content=("模型结果未知，待管理员核对；不会自动重发。" if error.uncertain
                         else f"模型调用失败：{error.code}"))
            return
        except Exception as error:
            await service.record_failure(lease, call_id, "needs_check",
                                         "provider_result_unknown", str(error)[:200])
            await _save_assistant(ctx, assistant_id, status="needs_check",
                                  content="模型结果未知，待管理员核对；不会自动重发。")
            return
        await service.record_success(lease, call_id, response)

    try:
        document = ctx.chat_document(response)
    except ProviderError as error:
        await service.finish(lease, "failed", error_code=error.code, error_message=str(error))
        await _save_assistant(ctx, assistant_id, status="failed",
                              content=f"模型输出无法解析：{error.code}")
        return

    mode = document.get("mode")
    answer = str(document.get("answer") or "").strip()
    citation_ids = {str(c) for c in (document.get("citation_ids") or [])}
    search_query = " ".join(str(document.get("search_query") or "").split())[:100]

    cited = [e for e in evidence if e.id in citation_ids]
    downgrade_reason = None
    if mode not in {"internal_case", "related_case", "no_case"}:
        mode, downgrade_reason = "no_case", "mode_invalid"
    if mode in {"internal_case", "related_case"} and not cited:
        # 没有有效引用绝不输出 internal_case；近似引用为空同样降级
        mode, downgrade_reason = "no_case", "citation_invalid"
    if any(pattern in answer for pattern in FORBIDDEN_ANSWER_PATTERNS):
        mode, downgrade_reason, answer, cited = "no_case", "content_guard", "", []

    web_status = "not_used"
    web_citations: list[dict] = []
    llm_calls = 1

    if mode == "no_case":
        if not cfg.web_search_enabled or ctx.search is None:
            web_status = "not_configured"
            suffix = "联网搜索未配置，无法提供外部参考；建议整理场景后向负责人核实公司口径。"
            answer = f"{NO_CASE_PHRASE}。{suffix}" if not answer.startswith(NO_CASE_PHRASE) \
                else f"{answer} {suffix}"
        else:
            # 确定性脱敏：模型提示词只辅助，出站校验以此为准；无安全查询绝不外发原文
            from app.chat.sanitize import build_search_query

            sanitized, safe = build_search_query(query, search_query)
            if not safe:
                web_status = "blocked"
                answer = (f"{NO_CASE_PHRASE}。问题中包含电话/订单号等敏感信息，"
                          "未执行联网搜索；请脱敏后重试或向负责人核实公司口径。")
            else:
                call_id, _ = await service.prepare_dispatch(
                    lease, digest({"step": "search", "query": sanitized}), category="search")
                results = None
                try:
                    results = await ctx.search.search(sanitized, max_results=3)
                    await service.resolve_call(lease, call_id, "succeeded",
                                               usage=getattr(results, "usage", None))
                except WebSearchError as error:
                    await service.resolve_call(lease, call_id,
                                               "unknown" if error.uncertain else "failed",
                                               usage=error.usage)
                    web_status = "failed"
                except Exception:
                    await service.resolve_call(lease, call_id, "unknown")
                    web_status = "failed"
                if results is not None:
                    if not results:
                        web_status = "no_results"
                    else:
                        web_status = "ok"
                        web_citations = [{
                            "title": r.title, "url": r.url, "snippet": r.snippet,
                            "retrieved_at": r.retrieved_at.isoformat(),
                            "published_at": r.published_at.isoformat() if r.published_at else None,
                        } for r in results]
                        advice = await _web_advice(ctx, lease, service, job, query, answer,
                                                   web_citations,
                                                   search_summary=getattr(results, "summary", ""))
                        if advice is not None:
                            answer = advice
                            llm_calls = 2
                if web_status == "failed":
                    answer = (f"{NO_CASE_PHRASE}。联网搜索失败，未能获取外部参考；"
                              "建议稍后重试或向负责人核实。")
                elif web_status == "no_results":
                    answer = (f"{NO_CASE_PHRASE}。联网搜索没有返回可用结果；"
                              "建议向负责人核实公司口径。")
    elif not answer:
        answer = NO_CASE_PHRASE

    await _save_assistant(
        ctx, assistant_id, status="done", content=answer, answer_mode=mode,
        citations=[_citation_dto(e) for e in cited], web_status=web_status,
        web_citations=web_citations, retrieval_mode=retrieval_mode)
    await service.finish(lease, "succeeded", {
        "mode": mode, "retrieval_mode": retrieval_mode, "llm_calls": llm_calls,
        "web_status": web_status, "downgraded": downgrade_reason,
        "citations": len(cited),
    })


async def _web_advice(ctx, lease, service, job, query, no_case_answer, web_citations,
                      search_summary=""):
    """no_case 分支的第 2 次 LLM：基于外部资料给有限建议；失败回退本地拼装。

    未知结果（超时/断连）记 unknown 保留核对依据；成功响应先持久化再解析。
    """
    response2 = (job.result or {}).get("web_response")
    if response2 is None:
        if ctx.chat is None:
            return None
        try:
            call_id, request_key = await service.prepare_dispatch(
                lease, digest({"step": "llm2", "query": query,
                               "web": [c["url"] for c in web_citations]}))
        except Exception:
            return None
        messages = [
            {"role": "system", "content": WEB_ADVICE_SYSTEM},
            {"role": "user", "content": build_web_advice_prompt(query, web_citations,
                                                                no_case_answer, search_summary)},
        ]
        try:
            response2 = await ctx.chat.complete(messages, request_key)
        except ProviderError as error:
            await service.resolve_call(lease, call_id,
                                       "unknown" if error.uncertain else "failed")
            return _local_web_advice(no_case_answer, web_citations)
        except Exception:
            await service.resolve_call(lease, call_id, "unknown")
            return _local_web_advice(no_case_answer, web_citations)
        # 先持久化成功响应，再结算与解析（中断后可本地重处理，不重复付费）
        await service.save_progress(lease, {"web_response": response2})
        await service.resolve_call(lease, call_id, "succeeded",
                                   usage=response2.get("usage") if isinstance(response2, dict) else None)
    try:
        document = ctx.chat_document(response2)
        advice = str(document.get("answer") or "").strip()
    except ProviderError:
        return _local_web_advice(no_case_answer, web_citations)
    if not advice or any(p in advice for p in FORBIDDEN_ANSWER_PATTERNS):
        return _local_web_advice(no_case_answer, web_citations)
    if not advice.startswith(NO_CASE_PHRASE):
        advice = f"{NO_CASE_PHRASE}。{advice}"
    return advice


def _local_web_advice(no_case_answer: str, web_citations: list[dict]) -> str:
    lines = [NO_CASE_PHRASE + "。以下为外部资料线索（非公司结论，需主管确认）："]
    for i, cite in enumerate(web_citations, start=1):
        lines.append(f"{i}. {cite['title']}（检索时间 {cite['retrieved_at']}）")
    lines.append("建议：仅作为可选方向，先核实业务条件，再向负责人确认公司口径。")
    return "\n".join(lines)

"""任务处理器：把已持久化的模型响应转换为业务草稿；失败不伪造结果。"""
from uuid import UUID

from sqlalchemy import select

from app.jobs.models import AIJob
from app.jobs.service import JobService, digest
from app.providers.chat import ProviderError
from app.questions.models import BankVersion
from app.questions.prompts import GENERATE_SYSTEM, generate_user_prompt
from app.questions.service import QuestionService


async def handle_generate_questions(ctx, lease, job: AIJob):
    """从选定资料生成原始选择题草稿；模型结果必须逐题校验后才入库。"""
    service: JobService = ctx.service
    snapshot = job.input_snapshot or {}
    bank_id = UUID(snapshot["bank_id"])
    evidence = snapshot.get("evidence") or []
    count = int(snapshot.get("count") or 0)

    response = job.response
    if response is None:
        input_hash = digest({"purpose": "generate_questions", "bank_id": str(bank_id),
                             "count": count, "evidence": [e["item_id"] for e in evidence]})
        call_id, request_key = await service.prepare_dispatch(lease, input_hash)
        chat = ctx.chat
        if chat is None:
            await service.record_failure(lease, call_id, "failed", "chat_unavailable",
                                         "聊天模型未配置")
            return
        messages = [
            {"role": "system", "content": GENERATE_SYSTEM},
            {"role": "user", "content": generate_user_prompt(evidence, count)},
        ]
        try:
            response = await chat.complete(messages, request_key)
        except ProviderError as error:
            state = "needs_check" if error.uncertain else "failed"
            await service.record_failure(lease, call_id, state, error.code, str(error))
            return
        except Exception as error:  # 兜底：未知结果不自动重发
            await service.record_failure(lease, call_id, "needs_check",
                                         "provider_result_unknown", str(error)[:200])
            return
        await service.record_success(lease, call_id, response)

    # 本地解析与校验：使用已持久化响应，不再付费
    try:
        document = ctx.chat_document(response)
    except ProviderError as error:
        await service.finish(lease, "failed", error_code=error.code, error_message=str(error))
        return
    raw_questions = document.get("questions")
    if not isinstance(raw_questions, list) or not raw_questions:
        await service.finish(lease, "failed", error_code="invalid_output",
                             error_message="模型没有返回 questions 数组")
        return
    async with ctx.db.session() as session:
        bank = await session.scalar(
            select(BankVersion).where(BankVersion.id == bank_id).with_for_update())
        if bank is None or bank.status != "draft":
            await service.finish(lease, "failed", error_code="bank_not_draft",
                                 error_message="题库不存在或已发布，草稿未写入")
            return
        question_service = QuestionService(ctx.db, ctx.cfg, ctx.clock)
        created, skipped = await question_service.import_generated(
            session, bank, evidence, raw_questions, created_by=job.owner_id)
    if created == 0:
        await service.finish(lease, "failed", {"created": 0, "skipped": skipped},
                             error_code="invalid_output",
                             error_message="模型输出没有通过题目校验，未写入任何草稿")
        return
    await service.finish(lease, "succeeded", {"created": created, "skipped": skipped,
                                              "bank_id": str(bank_id)})


async def handle_embed_knowledge(ctx, lease, job: AIJob):
    """为待索引资料建立向量；调用前记账，未知不重发。"""
    service: JobService = ctx.service
    embedder = ctx.embedder
    if embedder is None:
        await service.finish(lease, "failed", error_code="embedding_unavailable",
                             error_message="向量模型未配置")
        return
    from app.knowledge.models import KnowledgeItem
    from app.knowledge.service import KnowledgeService

    input_hash = digest({"kind": "embed", "job": str(job.id)})
    call_id, request_key = await service.prepare_dispatch(lease, input_hash)
    knowledge = KnowledgeService(ctx.db, ctx.cfg, ctx.clock, embedder=embedder)
    try:
        async with ctx.db.session() as session:
            items = list(await session.scalars(
                select(KnowledgeItem).where(KnowledgeItem.embedding_status == "pending")
                .limit(32)))
            if not items:
                await service.record_success(lease, call_id, {"skipped": True})
                await service.finish(lease, "succeeded", {"indexed": 0})
                return
            done = await knowledge.embed_items(session, items, embedder=embedder)
    except Exception as error:
        await service.record_failure(lease, call_id, "needs_check",
                                     "provider_result_unknown", str(error)[:200])
        return
    await service.record_success(lease, call_id, {"indexed": done})
    await service.finish(lease, "succeeded", {"indexed": done})


HANDLERS = {
    "generate_questions": handle_generate_questions,
    "embed_knowledge": handle_embed_knowledge,
}

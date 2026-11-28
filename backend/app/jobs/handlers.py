"""任务处理器：把已持久化的模型响应转换为业务草稿；失败不伪造结果。"""
from uuid import UUID

from sqlalchemy import func, select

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
        chat = ctx.chat
        if chat is None:
            # 未配置模型：不预留调用账本，直接确定性失败
            await service.finish(lease, "failed", error_code="chat_unavailable",
                                 error_message="聊天模型未配置")
            return
        input_hash = digest({"purpose": "generate_questions", "bank_id": str(bank_id),
                             "count": count, "evidence": [e["item_id"] for e in evidence]})
        call_id, request_key = await service.prepare_dispatch(lease, input_hash)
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


async def handle_generate_exam_questions(ctx, lease, job: AIJob):
    """生成最终考核的 AI 变式主观题；数量必须恰好为 count，缺题即失败，不凑卷。"""
    service: JobService = ctx.service
    snapshot = job.input_snapshot or {}
    paper_id = UUID(snapshot["paper_id"])
    evidence = snapshot.get("evidence") or []
    count = int(snapshot.get("count") or 0)
    bank_stems = snapshot.get("bank_stems") or []

    response = job.response
    if response is None:
        chat = ctx.chat
        if chat is None:
            await service.finish(lease, "failed", error_code="chat_unavailable",
                                 error_message="聊天模型未配置")
            return
        input_hash = digest({"purpose": "generate_exam_questions", "paper_id": str(paper_id),
                             "count": count, "evidence": [e["item_id"] for e in evidence]})
        call_id, request_key = await service.prepare_dispatch(lease, input_hash)
        from app.questions.prompts import EXAM_VARIANT_SYSTEM, exam_variant_prompt

        messages = [
            {"role": "system", "content": EXAM_VARIANT_SYSTEM},
            {"role": "user", "content": exam_variant_prompt(
                evidence, count,
                [{"stem": stem} for stem in bank_stems])},
        ]
        try:
            response = await chat.complete(messages, request_key)
        except ProviderError as error:
            state = "needs_check" if error.uncertain else "failed"
            await service.record_failure(lease, call_id, state, error.code, str(error))
            return
        except Exception as error:
            await service.record_failure(lease, call_id, "needs_check",
                                         "provider_result_unknown", str(error)[:200])
            return
        await service.record_success(lease, call_id, response)

    try:
        document = ctx.chat_document(response)
    except ProviderError as error:
        await service.finish(lease, "failed", error_code=error.code, error_message=str(error))
        return
    raw_questions = document.get("questions")
    if not isinstance(raw_questions, list):
        await service.finish(lease, "failed", error_code="invalid_output",
                             error_message="模型没有返回 questions 数组")
        return
    if len(raw_questions) != count:
        # AI 只给 3 题就是失败：不能偷偷用原题替换或凑数
        await service.finish(lease, "failed", {"returned": len(raw_questions)},
                             error_code="count_mismatch",
                             error_message=f"要求 {count} 道变式题，模型返回 {len(raw_questions)} 道")
        return
    evidence_ids = {e["item_id"] for e in evidence}
    locator_by_id = {e["item_id"]: e for e in evidence}
    validated = []
    for raw in raw_questions:
        if not isinstance(raw, dict):
            continue
        refs = raw.get("source_refs") or []
        ref_ids = [str(r.get("item_id")) for r in refs if isinstance(r, dict)]
        scenario = str(raw.get("scenario") or "").strip()
        rubric = str(raw.get("grading_rubric") or "").strip()
        points = [str(p).strip() for p in (raw.get("reference_points") or []) if str(p).strip()]
        if (not scenario or not rubric or not points
                or not ref_ids or not set(ref_ids) <= evidence_ids):
            continue
        validated.append({
            "stem": scenario,
            "grading_rubric": rubric,
            "reference_points": points[:10],
            "source_refs": [{
                "item_id": ref_id,
                "source_locator": locator_by_id[ref_id].get("source_locator", ""),
                "question": locator_by_id[ref_id].get("question", ""),
                "answer": locator_by_id[ref_id].get("answer", ""),
                "version": locator_by_id[ref_id].get("version", 1),
            } for ref_id in ref_ids[:8]],
            "category": str(raw.get("category") or "").strip()[:80],
        })
    if len(validated) != count:
        await service.finish(lease, "failed",
                             {"returned": len(raw_questions), "valid": len(validated)},
                             error_code="invalid_output",
                             error_message=f"通过校验的变式题不足 {count} 道（{len(validated)}），试卷保持未就绪")
        return

    from app.exams.models import ExamPaper, ExamQuestion

    async with ctx.db.session() as session:
        paper = await session.scalar(
            select(ExamPaper).where(ExamPaper.id == paper_id).with_for_update())
        if paper is None or paper.status not in {"preparing", "draft"}:
            await service.finish(lease, "failed", error_code="paper_not_preparing",
                                 error_message="试卷状态不允许写入生成题目")
            return
        # 覆盖旧生成题（重生成场景）
        stale = list(await session.scalars(
            select(ExamQuestion).where(ExamQuestion.paper_id == paper.id,
                                       ExamQuestion.origin == "generated")))
        for row in stale:
            await session.delete(row)
        await session.flush()
        base_position = await session.scalar(
            select(func.max(ExamQuestion.position))
            .where(ExamQuestion.paper_id == paper.id, ExamQuestion.origin == "bank")) or 0
        for offset, item in enumerate(validated, start=1):
            session.add(ExamQuestion(
                paper_id=paper.id, position=base_position + offset, origin="generated",
                question_revision_id=None, type="subjective", stem=item["stem"],
                options=None, correct_option=None, explanation="",
                source_refs=item["source_refs"], reference_points=item["reference_points"],
                grading_rubric=item["grading_rubric"], category=item["category"],
                difficulty="medium",
            ))
        paper.status = "draft"
        paper.paper_version += 1
    await service.finish(lease, "succeeded", {"created": len(validated),
                                             "paper_id": str(paper_id)})


async def handle_embed_knowledge(ctx, lease, job: AIJob):
    """按任务快照（资料 ID+版本）分批建向量；每批一次账本调用，成功批即检查点。"""
    service: JobService = ctx.service
    embedder = ctx.embedder
    if embedder is None:
        await service.finish(lease, "failed", error_code="embedding_unavailable",
                             error_message="向量模型未配置")
        return
    from app.knowledge.models import KnowledgeItem

    snapshot = job.input_snapshot or {}
    item_ids = snapshot.get("item_ids")
    versions = snapshot.get("versions") or {}
    async with ctx.db.session() as session:
        if item_ids:
            items = list(await session.scalars(
                select(KnowledgeItem).where(KnowledgeItem.id.in_([UUID(i) for i in item_ids]))))
        else:  # 旧任务兼容：无快照时取待索引队列
            items = list(await session.scalars(
                select(KnowledgeItem)
                .where(KnowledgeItem.embedding_status.in_(["pending", "queued"])).limit(32)))
        # 版本不一致的资料跳过（引用与索引版本必须一致），留待重新派发
        targets = [i for i in items
                   if not versions or versions.get(str(i.id), i.version) == i.version]
    if not targets:
        await service.finish(lease, "succeeded", {"indexed": 0, "skipped_version": len(items)})
        return

    indexed = 0
    failed_ids: list[str] = []
    skipped_stale = 0
    unknown = False
    versions = {str(i.id): i.version for i in targets}
    for start in range(0, len(targets), 16):
        chunk = targets[start:start + 16]
        texts = [f"{item.question}\n{item.answer}" for item in chunk]
        call_id, _ = await service.prepare_dispatch(
            lease, digest({"step": "embed-batch", "job": str(job.id),
                           "items": [str(i.id) for i in chunk]}),
            category="embedding")
        try:
            vectors = await embedder.embed(texts)
        except ValueError:
            await service.resolve_call(lease, call_id, "failed")
            applied, stale = await _mark_embedding(ctx, chunk, versions, "failed")
            failed_ids.extend(str(i.id) for i in chunk[:applied])
            skipped_stale += stale
            continue
        except Exception:  # 超时/断连：未知结果，保留可核对
            await service.resolve_call(lease, call_id, "unknown")
            unknown = True
            applied, stale = await _mark_embedding(ctx, chunk, versions, "failed")
            failed_ids.extend(str(i.id) for i in chunk[:applied])
            skipped_stale += stale
            continue
        await service.resolve_call(lease, call_id, "succeeded")
        done, chunk_failed, stale = await _store_embeddings(ctx, chunk, vectors, embedder,
                                                            versions)
        indexed += done
        failed_ids.extend(chunk_failed)
        skipped_stale += stale
    result = {"indexed": indexed, "failed": len(failed_ids), "total": len(targets),
              "skipped_stale": skipped_stale}
    if unknown:
        await service.finish(lease, "needs_check", result,
                             error_code="provider_result_unknown",
                             error_message="部分向量批次结果未知，等待人工核对；不自动重发")
    elif failed_ids:
        await service.finish(lease, "failed", result, error_code="embedding_partial_failed",
                             error_message=f"{len(failed_ids)} 条资料索引失败，可 reindex 重试")
    else:
        await service.finish(lease, "succeeded", result)


async def _mark_embedding(ctx, items, versions: dict, status: str) -> tuple[int, int]:
    """条件标记：仅作用于快照版本且仍 queued 的行；新版本不被旧请求覆盖。"""
    from sqlalchemy import update

    from app.knowledge.models import KnowledgeItem

    applied = stale = 0
    async with ctx.db.session() as session:
        for item in items:
            expected = versions.get(str(item.id), item.version)
            result = await session.execute(
                update(KnowledgeItem)
                .where(KnowledgeItem.id == item.id,
                       KnowledgeItem.version == expected,
                       KnowledgeItem.embedding_status == "queued")
                .values(embedding_status=status))
            if result.rowcount:
                applied += 1
            else:
                stale += 1
    return applied, stale


async def _store_embeddings(ctx, items, vectors, embedder, versions: dict):
    """条件写回向量：事务内比较内容版本与 queued 状态。

    版本已变化（外发期间被编辑）时不写入向量、不改状态，计入 skipped_stale；
    成功写回同时记录 embedding_version，使检索只信任匹配当前内容的索引。
    返回 (done, failed_ids, skipped_stale)。
    """
    from sqlalchemy import update

    from app.knowledge.models import KnowledgeItem
    from app.providers.embeddings import validate_embedding

    done = 0
    failed: list[str] = []
    stale = 0
    async with ctx.db.session() as session:
        for item, vec in zip(items, vectors):
            expected = versions.get(str(item.id), item.version)
            base = (update(KnowledgeItem)
                    .where(KnowledgeItem.id == item.id,
                           KnowledgeItem.version == expected,
                           KnowledgeItem.embedding_status == "queued"))
            try:
                validate_embedding(vec, ctx.cfg.text_embedding_dimension)
            except ValueError:
                result = await session.execute(base.values(embedding_status="failed"))
                if result.rowcount:
                    failed.append(str(item.id))
                else:
                    stale += 1
                continue
            result = await session.execute(
                base.values(embedding=vec,
                            embedding_model=getattr(embedder, "model", ""),
                            embedding_status="done",
                            embedding_version=expected))
            if result.rowcount:
                done += 1
            else:
                stale += 1
    return done, failed, stale


HANDLERS = {
    "generate_questions": handle_generate_questions,
    "generate_exam_questions": handle_generate_exam_questions,
    "embed_knowledge": handle_embed_knowledge,
}


def register_chat_handler():
    """chat_reply 处理器在 chat 包中实现；worker 启动时注册，避免循环导入。"""
    from app.chat.handler import handle_chat_reply

    HANDLERS["chat_reply"] = handle_chat_reply


register_chat_handler()

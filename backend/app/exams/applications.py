"""考核申请与试卷准备：资格事务校验、16原题快照、4变式题生成任务。"""
import random
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.contracts import Actor, DomainError, require_admin
from app.core.clock import Clock
from app.core.db import Database
from app.exams.eligibility import EligibilityService
from app.exams.models import ExamApplication, ExamPaper, ExamQuestion
from app.jobs.models import AIJob
from app.jobs.service import JobService, public_job
from app.knowledge.models import KnowledgeItem
from app.questions.models import BankMember, BankVersion, QuestionRevision


def public_application(row: ExamApplication, paper: ExamPaper | None = None) -> dict:
    data = {
        "id": str(row.id),
        "round": row.round,
        "status": row.status,
        "bank_version_id": str(row.bank_version_id),
        "pending_at": row.pending_at.isoformat() if row.pending_at else None,
        "approved_at": row.approved_at.isoformat() if row.approved_at else None,
        "rejection_reason": row.rejection_reason,
    }
    if paper is not None:
        data["paper"] = {"id": str(paper.id), "status": paper.status}
    return data


def public_paper_admin(row: ExamPaper) -> dict:
    return {
        "id": str(row.id),
        "application_id": str(row.application_id),
        "status": row.status,
        "paper_version": row.paper_version,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "ready_at": row.ready_at.isoformat() if row.ready_at else None,
        "submitted_at": row.submitted_at.isoformat() if row.submitted_at else None,
        "finalized_at": row.finalized_at.isoformat() if row.finalized_at else None,
    }


class ApplicationService:
    def __init__(self, db: Database, cfg, clock: Clock):
        self.db, self.cfg, self.clock = db, cfg, clock

    # --- 学员申请 -----------------------------------------------------------

    async def apply(self, actor: Actor, idempotency_key: str) -> dict:
        if not idempotency_key or len(idempotency_key) > 160:
            raise DomainError(422, "idempotency_required", "需要有效的幂等键")
        eligibility = await EligibilityService(self.db, self.cfg, self.clock).evaluate(
            actor.user_id, self.clock.now())
        async with self.db.session() as session:
            existing = await session.scalar(
                select(ExamApplication).where(ExamApplication.user_id == actor.user_id,
                                              ExamApplication.idempotency_key == idempotency_key))
            if existing is not None:
                return {**public_application(existing), "idempotent": True}
            if not eligibility.can_apply:
                # 资格由服务端事务计算；直接 HTTP 也无法绕过
                code = ("active_application" if "active_application" in eligibility.reasons
                        else "not_eligible")
                raise DomainError(
                    409, code,
                    "；".join(eligibility.reasons) or "当前不满足申请条件",
                    details={
                        "reasons": eligibility.reasons,
                        "registered_hours": eligibility.registered_hours,
                        "completed": eligibility.completed,
                        "required": eligibility.required,
                        "next_apply_at": (eligibility.next_apply_at.isoformat()
                                          if eligibility.next_apply_at else None),
                    },
                )
            total = await session.scalar(
                select(func.count()).select_from(ExamApplication)
                .where(ExamApplication.user_id == actor.user_id))
            application = ExamApplication(
                user_id=actor.user_id,
                round=(total or 0) + 1,
                bank_version_id=UUID(eligibility.enrolled_bank["id"]),
                status="pending",
                idempotency_key=idempotency_key,
                pending_at=self.clock.now(),
            )
            session.add(application)
            try:
                await session.flush()
            except IntegrityError:
                raise DomainError(409, "active_application",
                                  "已有处理中的考核申请") from None
            return {**public_application(application), "idempotent": False,
                    "reasons": eligibility.reasons}

    async def list_own(self, actor: Actor) -> dict:
        async with self.db.session() as session:
            rows = list(await session.scalars(
                select(ExamApplication).where(ExamApplication.user_id == actor.user_id)
                .order_by(ExamApplication.pending_at.desc())))
            items = []
            for row in rows:
                paper = await session.scalar(
                    select(ExamPaper).where(ExamPaper.application_id == row.id))
                items.append(public_application(row, paper))
            return {"items": items}

    # --- 管理员审批 ---------------------------------------------------------

    async def admin_list(self, actor: Actor, status: str | None = None) -> dict:
        require_admin(actor)
        async with self.db.session() as session:
            stmt = select(ExamApplication)
            if status:
                stmt = stmt.where(ExamApplication.status == status)
            rows = list(await session.scalars(stmt.order_by(ExamApplication.pending_at.desc())
                                              .limit(200)))
            items = []
            for row in rows:
                paper = await session.scalar(
                    select(ExamPaper).where(ExamPaper.application_id == row.id))
                from app.auth.models import User
                user = await session.get(User, row.user_id)
                items.append({**public_application(row, paper),
                              "username": user.username if user else ""})
            return {"items": items}

    async def reject(self, actor: Actor, application_id: UUID, reason: str) -> dict:
        require_admin(actor)
        reason = (reason or "").strip()
        if len(reason) < 2:
            raise DomainError(422, "reason_required", "拒绝必须说明理由")
        async with self.db.session() as session:
            application = await session.scalar(
                select(ExamApplication).where(ExamApplication.id == application_id)
                .with_for_update())
            if application is None:
                raise DomainError(404, "application_not_found", "申请不存在")
            if application.status != "pending":
                raise DomainError(409, "invalid_state", "只有待处理申请可以拒绝")
            application.status = "rejected"
            application.rejection_reason = reason
            application.rejected_at = self.clock.now()
            await session.flush()
            return public_application(application)

    async def approve(self, actor: Actor, application_id: UUID,
                      idempotency_key: str) -> dict:
        """批准并准备试卷：16 道原题快照 + 入队 4 道变式题生成任务。"""
        require_admin(actor)
        async with self.db.session() as session:
            application = await session.scalar(
                select(ExamApplication).where(ExamApplication.id == application_id)
                .with_for_update())
            if application is None:
                raise DomainError(404, "application_not_found", "申请不存在")
            if application.status == "approved":
                paper = await session.scalar(
                    select(ExamPaper).where(ExamPaper.application_id == application.id))
                job = None
                if paper is not None and paper.generation_job_id:
                    job = await session.get(AIJob, paper.generation_job_id)
                return {"application": public_application(application, paper),
                        "paper": public_paper_admin(paper) if paper else None,
                        "job": public_job(job) if job else None, "idempotent": True}
            if application.status != "pending":
                raise DomainError(409, "invalid_state", "只有待处理申请可以批准")

            bank = await session.get(BankVersion, application.bank_version_id)
            members = list(await session.scalars(
                select(QuestionRevision)
                .join(BankMember, BankMember.question_revision_id == QuestionRevision.id)
                .where(BankMember.bank_id == application.bank_version_id,
                       QuestionRevision.status == "published")))
            required = self.cfg.exam_original_count
            if bank is None or len(members) < required:
                raise DomainError(409, "insufficient_bank",
                                  f"已发布原题不足 {required} 道，不能按比例组卷")

            selected = random.sample(members, required) if len(members) > required else members
            paper = ExamPaper(
                application_id=application.id, user_id=application.user_id,
                bank_version_id=application.bank_version_id, status="preparing",
                paper_version=1,
            )
            session.add(paper)
            await session.flush()
            for position, question in enumerate(selected, start=1):
                session.add(ExamQuestion(
                    paper_id=paper.id, position=position, origin="bank",
                    question_revision_id=question.id, type="single_choice",
                    stem=question.stem, options=dict(question.options),
                    correct_option=question.correct_option, explanation=question.explanation,
                    source_refs=list(question.source_refs or []),
                    category=question.category, difficulty=question.difficulty,
                ))
            application.status = "approved"
            application.approved_at = self.clock.now()

            # 证据来自所选题目的真实来源引用；不足时用启用资料补齐
            evidence = await self._collect_evidence(session, selected)
            jobs = JobService(self.db, self.cfg, self.clock)
            # 与试卷/申请同一事务入队，避免 worker 抢先消费未提交业务
            job = await jobs.enqueue(
                session, actor.user_id, "generate_exam_questions",
                {"paper_id": str(paper.id), "application_id": str(application.id),
                 "count": self.cfg.exam_generated_count, "evidence": evidence,
                 "bank_stems": [q.stem for q in selected]},
                idempotency_key,
            )
            paper.generation_job_id = job.id
            await session.flush()
            return {"application": public_application(application, paper),
                    "paper": public_paper_admin(paper), "job": public_job(job),
                    "idempotent": False}

    async def _collect_evidence(self, session, selected) -> list[dict]:
        item_ids: list[UUID] = []
        seen = set()
        for question in selected:
            for ref in question.source_refs or []:
                try:
                    parsed = UUID(str(ref.get("item_id")))
                except (ValueError, TypeError, AttributeError):
                    continue
                if parsed not in seen:
                    seen.add(parsed)
                    item_ids.append(parsed)
        if len(item_ids) < 4:
            extras = list(await session.scalars(
                select(KnowledgeItem.id).where(KnowledgeItem.status == "active",
                                               KnowledgeItem.id.notin_(item_ids))
                .limit(12 - len(item_ids))))
            item_ids.extend(extras)
        items = list(await session.scalars(
            select(KnowledgeItem).where(KnowledgeItem.id.in_(item_ids[:12]))))
        return [{
            "item_id": str(item.id),
            "source_locator": item.source_locator,
            "question": item.question,
            "answer": item.answer,
            "version": item.version,
        } for item in items]

    # --- 试卷管理 -----------------------------------------------------------

    async def _owned_paper(self, session, actor: Actor, paper_id: UUID,
                           admin: bool = False) -> ExamPaper:
        paper = await session.get(ExamPaper, paper_id)
        if paper is None:
            raise DomainError(404, "paper_not_found", "试卷不存在")
        if admin:
            require_admin(actor)
        elif paper.user_id != actor.user_id:
            raise DomainError(404, "paper_not_found", "试卷不存在")
        return paper

    async def admin_paper(self, actor: Actor, paper_id: UUID) -> dict:
        require_admin(actor)
        async with self.db.session() as session:
            paper = await self._owned_paper(session, actor, paper_id, admin=True)
            questions = list(await session.scalars(
                select(ExamQuestion).where(ExamQuestion.paper_id == paper.id)
                .order_by(ExamQuestion.position)))
            job = None
            if paper.generation_job_id:
                job = await session.get(AIJob, paper.generation_job_id)
            from app.exams.grading import GradingService
            from app.exams.models import ExamAnswer

            grading = GradingService(self.db, self.cfg, self.clock)
            extra = await grading.admin_dto(session, paper)
            answers = [{"question_id": str(row.exam_question_id), "answer": row.answer,
                        "text_answer": row.text_answer}
                       for row in await session.scalars(
                           select(ExamAnswer).where(ExamAnswer.paper_id == paper.id))]
            return {
                "paper": public_paper_admin(paper),
                "questions": [admin_question(q) for q in questions],
                "job": public_job(job) if job else None,
                "answers": answers,
                **extra,
            }

    async def learner_paper(self, actor: Actor, paper_id: UUID) -> dict:
        async with self.db.session() as session:
            paper = await self._owned_paper(session, actor, paper_id)
            if paper.status in {"preparing", "draft"}:
                raise DomainError(409, "paper_not_ready", "试卷尚未发布")
            questions = list(await session.scalars(
                select(ExamQuestion).where(ExamQuestion.paper_id == paper.id)
                .order_by(ExamQuestion.position)))
            from app.exams.models import (ExamAnswer, ExamDecision, HumanGrade,
                                          ObjectiveResult)

            answers = {row.exam_question_id: row for row in await session.scalars(
                select(ExamAnswer).where(ExamAnswer.paper_id == paper.id))}
            grades = {row.exam_question_id: row for row in await session.scalars(
                select(HumanGrade).where(HumanGrade.paper_id == paper.id))}
            objective = await session.scalar(
                select(ObjectiveResult).where(ObjectiveResult.paper_id == paper.id))
            decision = await session.scalar(
                select(ExamDecision).where(ExamDecision.paper_id == paper.id))
            finalized = paper.status == "finalized"

            question_dtos = []
            for q in questions:
                dto: dict = {
                    "id": str(q.id), "position": q.position, "type": q.type,
                    "stem": q.stem, "category": q.category,
                    "saved_answer": answers[q.id].answer if q.id in answers else None,
                    "saved_text": answers[q.id].text_answer if q.id in answers else None,
                }
                if q.type == "single_choice":
                    dto["options"] = q.options
                    if finalized:
                        # 最终裁决后才公开正确答案与解析
                        dto["correct_option"] = q.correct_option
                        dto["explanation"] = q.explanation
                        dto["is_correct"] = bool(
                            q.id in answers and answers[q.id].answer == q.correct_option)
                elif finalized:
                    dto["reference_points"] = q.reference_points or []
                    dto["grading_rubric"] = q.grading_rubric
                    if q.id in grades:
                        dto["grade"] = {"score": format(grades[q.id].score, ".1f"),
                                        "feedback": grades[q.id].feedback}
                question_dtos.append(dto)

            body = {
                "paper": {
                    "id": str(paper.id), "status": paper.status,
                    "paper_version": paper.paper_version,
                    "ready_at": paper.ready_at.isoformat() if paper.ready_at else None,
                    "submitted_at": paper.submitted_at.isoformat() if paper.submitted_at else None,
                },
                "questions": question_dtos,
                "answers": [{"question_id": str(qid),
                             "answer": row.answer, "text_answer": row.text_answer}
                            for qid, row in answers.items()],
            }
            if objective is not None:
                body["objective"] = {
                    "correct_count": objective.correct_count,
                    "total_count": objective.total_count,
                    "score": format(objective.score, ".2f"),
                    "max_score": format(objective.max_score, ".2f"),
                }
                body["graded_count"] = len(grades)
                body["subjective_total"] = len([q for q in questions if q.type == "subjective"])
            if decision is not None:
                body["decision"] = {
                    "verdict": decision.verdict, "reason": decision.reason,
                    "total_score": format(decision.total_score, ".2f"),
                    "decided_at": decision.decided_at.isoformat(),
                }
            return body

    async def regenerate(self, actor: Actor, paper_id: UUID, idempotency_key: str) -> dict:
        require_admin(actor)
        async with self.db.session() as session:
            paper = await session.scalar(
                select(ExamPaper).where(ExamPaper.id == paper_id).with_for_update())
            if paper is None:
                raise DomainError(404, "paper_not_found", "试卷不存在")
            if paper.status not in {"preparing", "draft"}:
                raise DomainError(409, "invalid_state", "试卷已进入作答或已完成阶段")
            if paper.generation_job_id:
                old_job = await session.get(AIJob, paper.generation_job_id)
                if old_job is not None and old_job.state in {"queued", "running"}:
                    raise DomainError(409, "job_active", "生成任务进行中，请稍候")
            bank_questions = list(await session.scalars(
                select(ExamQuestion).where(ExamQuestion.paper_id == paper.id,
                                           ExamQuestion.origin == "bank")))
            generated = list(await session.scalars(
                select(ExamQuestion).where(ExamQuestion.paper_id == paper.id,
                                           ExamQuestion.origin == "generated")))
            for row in generated:
                await session.delete(row)
            await session.flush()
            evidence = await self._evidence_from_snapshots(session, bank_questions)
            jobs = JobService(self.db, self.cfg, self.clock)
            job = await jobs.enqueue(
                session, actor.user_id, "generate_exam_questions",
                {"paper_id": str(paper.id), "application_id": str(paper.application_id),
                 "count": self.cfg.exam_generated_count, "evidence": evidence,
                 "bank_stems": [q.stem for q in bank_questions]},
                idempotency_key,
            )
            paper.generation_job_id = job.id
            paper.status = "preparing"
            await session.flush()
            return {"paper": public_paper_admin(paper), "job": public_job(job)}

    async def _evidence_from_snapshots(self, session, bank_questions) -> list[dict]:
        item_ids: list[UUID] = []
        seen = set()
        for question in bank_questions:
            for ref in question.source_refs or []:
                try:
                    parsed = UUID(str(ref.get("item_id")))
                except (ValueError, TypeError, AttributeError):
                    continue
                if parsed not in seen:
                    seen.add(parsed)
                    item_ids.append(parsed)
        items = list(await session.scalars(
            select(KnowledgeItem).where(KnowledgeItem.id.in_(item_ids[:12]))))
        return [{
            "item_id": str(item.id), "source_locator": item.source_locator,
            "question": item.question, "answer": item.answer, "version": item.version,
        } for item in items]

    async def patch_question(self, actor: Actor, paper_id: UUID, question_id: UUID,
                             patch: dict) -> dict:
        """管理员核对/修订 AI 变式题；expected_version 走试卷级 CAS。"""
        require_admin(actor)
        expected = patch.get("expected_version")
        if not isinstance(expected, int):
            raise DomainError(422, "version_required", "需要 expected_version 乐观锁")
        async with self.db.session() as session:
            paper = await session.scalar(
                select(ExamPaper).where(ExamPaper.id == paper_id).with_for_update())
            if paper is None:
                raise DomainError(404, "paper_not_found", "试卷不存在")
            if paper.status not in {"preparing", "draft"}:
                raise DomainError(409, "paper_frozen", "发卷后题目快照不可修改")
            if paper.paper_version != expected:
                raise DomainError(409, "version_conflict", "试卷已更新，请刷新后重试")
            question = await session.scalar(
                select(ExamQuestion).where(ExamQuestion.id == question_id,
                                           ExamQuestion.paper_id == paper.id))
            if question is None:
                raise DomainError(404, "question_not_found", "题目不存在")
            if question.origin != "generated":
                raise DomainError(409, "bank_question_frozen",
                                  "原题来自已发布题库快照，不能在卷内修改")
            if "stem" in patch and str(patch["stem"]).strip():
                question.stem = str(patch["stem"]).strip()
            if "grading_rubric" in patch and str(patch["grading_rubric"]).strip():
                question.grading_rubric = str(patch["grading_rubric"]).strip()
            if "reference_points" in patch and isinstance(patch["reference_points"], list):
                points = [str(p).strip() for p in patch["reference_points"] if str(p).strip()]
                if not points:
                    raise DomainError(422, "invalid_points", "参考要点不能为空")
                question.reference_points = points
            if "category" in patch:
                question.category = str(patch["category"]).strip()[:80]
            paper.paper_version += 1
            await session.flush()
            return {"question": admin_question(question),
                    "paper_version": paper.paper_version}

    async def publish(self, actor: Actor, paper_id: UUID) -> dict:
        """管理员核对 AI 题后发卷；缺题或无效一律拒绝，不偷偷凑卷。"""
        require_admin(actor)
        async with self.db.session() as session:
            paper = await session.scalar(
                select(ExamPaper).where(ExamPaper.id == paper_id).with_for_update())
            if paper is None:
                raise DomainError(404, "paper_not_found", "试卷不存在")
            if paper.status == "ready":
                return public_paper_admin(paper)
            if paper.status != "draft":
                raise DomainError(409, "paper_not_draft",
                                  "只有生成完成并核对过的草稿试卷可以发布")
            questions = list(await session.scalars(
                select(ExamQuestion).where(ExamQuestion.paper_id == paper.id)))
            objective = [q for q in questions if q.type == "single_choice"]
            subjective = [q for q in questions if q.type == "subjective"]
            if len(objective) != self.cfg.exam_original_count:
                raise DomainError(409, "paper_incomplete",
                                  f"客观原题必须恰好 {self.cfg.exam_original_count} 道")
            if len(subjective) != self.cfg.exam_generated_count:
                raise DomainError(409, "paper_incomplete",
                                  f"AI 变式主观题必须恰好 {self.cfg.exam_generated_count} 道；"
                                  "生成失败不得用原题凑数")
            for q in subjective:
                if not q.stem or not q.grading_rubric or not q.reference_points \
                        or not q.source_refs:
                    raise DomainError(409, "paper_invalid",
                                      "存在缺少场景/要点/评分说明/来源的主观题，请先修订")
            paper.status = "ready"
            paper.ready_at = self.clock.now()
            paper.paper_version += 1
            await session.flush()
            return public_paper_admin(paper)


def admin_question(q: ExamQuestion) -> dict:
    data = {
        "id": str(q.id),
        "position": q.position,
        "origin": q.origin,
        "type": q.type,
        "stem": q.stem,
        "category": q.category,
        "difficulty": q.difficulty,
        "source_refs": q.source_refs or [],
    }
    if q.type == "single_choice":
        data["options"] = q.options
        data["correct_option"] = q.correct_option
        data["explanation"] = q.explanation
        data["question_revision_id"] = str(q.question_revision_id) if q.question_revision_id else None
    else:
        data["reference_points"] = q.reference_points or []
        data["grading_rubric"] = q.grading_rubric
    return data

"""学习服务：绑定题库、逐题判分反馈、完成计数、错题本。

完成数按绑定题库中的不同题目计；答错也计完成；重复练习不重复累计。
"""
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import func, select

from app.contracts import Actor, DomainError
from app.core.clock import Clock
from app.core.db import Database
from app.learning.models import LearningEnrollment, PracticeAttempt, QuestionProgress
from app.questions.models import BankMember, BankVersion, QuestionRevision

VALID_OPTIONS = {"A", "B", "C", "D"}


@dataclass(frozen=True)
class PracticeFeedback:
    question_id: UUID
    selected_option: str
    is_correct: bool
    correct_option: str
    explanation: str
    attempt_count: int
    progress: dict


class PracticeService:
    def __init__(self, db: Database, cfg, clock: Clock):
        self.db, self.cfg, self.clock = db, cfg, clock

    # --- 绑定 ---------------------------------------------------------------

    async def start(self, actor: Actor) -> dict:
        async with self.db.session() as session:
            existing = await session.scalar(
                select(LearningEnrollment).where(LearningEnrollment.user_id == actor.user_id))
            if existing is not None:
                bank = await session.get(BankVersion, existing.bank_version_id)
                return {"enrollment_id": str(existing.id), "bank": public_bank(bank),
                        "started_at": existing.started_at.isoformat()}
            bank = await session.scalar(
                select(BankVersion).where(BankVersion.status == "published")
                .order_by(BankVersion.published_at.desc()).limit(1))
            if bank is None:
                raise DomainError(409, "no_bank", "还没有已发布的题库，无法开始学习")
            enrollment = LearningEnrollment(user_id=actor.user_id, bank_version_id=bank.id,
                                            started_at=self.clock.now())
            session.add(enrollment)
            await session.flush()
            return {"enrollment_id": str(enrollment.id), "bank": public_bank(bank),
                    "started_at": enrollment.started_at.isoformat()}

    async def _ensure_enrollment(self, session, user_id: UUID) -> LearningEnrollment | None:
        enrollment = await session.scalar(
            select(LearningEnrollment).where(LearningEnrollment.user_id == user_id))
        if enrollment is not None:
            return enrollment
        bank = await session.scalar(
            select(BankVersion).where(BankVersion.status == "published")
            .order_by(BankVersion.published_at.desc()).limit(1))
        if bank is None:
            return None
        enrollment = LearningEnrollment(user_id=user_id, bank_version_id=bank.id,
                                        started_at=self.clock.now())
        session.add(enrollment)
        await session.flush()
        return enrollment

    # --- 作答 ---------------------------------------------------------------

    async def answer(self, actor: Actor, question_revision_id: UUID, option: str,
                     idempotency_key: str) -> PracticeFeedback:
        option = (option or "").strip()
        if option not in VALID_OPTIONS:
            raise DomainError(422, "invalid_option", "答案必须是 A/B/C/D 之一")
        if not idempotency_key or len(idempotency_key) > 160:
            raise DomainError(422, "idempotency_required", "需要有效的幂等键")
        async with self.db.session() as session:
            # 幂等：同键重放直接返回首次结果
            existing_attempt = await session.scalar(
                select(PracticeAttempt).where(
                    PracticeAttempt.user_id == actor.user_id,
                    PracticeAttempt.idempotency_key == idempotency_key))
            if existing_attempt is not None:
                if existing_attempt.question_revision_id != question_revision_id \
                        or existing_attempt.selected_option != option:
                    raise DomainError(409, "idempotency_conflict", "相同幂等键对应的作答不同")
                question = await session.get(QuestionRevision, question_revision_id)
                if question is None:
                    raise DomainError(404, "question_not_found", "题目不存在")
                progress_row = await session.scalar(
                    select(QuestionProgress).where(
                        QuestionProgress.user_id == actor.user_id,
                        QuestionProgress.question_revision_id == question_revision_id))
                return self._feedback(session, actor, question, option,
                                      existing_attempt.is_correct,
                                      progress_row.attempt_count if progress_row else 1,
                                      await self._progress_summary(session, actor.user_id))

            question = await session.scalar(
                select(QuestionRevision).where(QuestionRevision.id == question_revision_id))
            if question is None or question.status != "published":
                # 只有已发布题库中的题目可以练习
                raise DomainError(404, "question_not_found", "题目不存在")

            await self._ensure_enrollment(session, actor.user_id)
            is_correct = option == question.correct_option
            attempt = PracticeAttempt(
                user_id=actor.user_id, question_revision_id=question.id,
                selected_option=option, is_correct=is_correct,
                idempotency_key=idempotency_key, answered_at=self.clock.now())
            session.add(attempt)

            progress_row = await session.scalar(
                select(QuestionProgress).where(
                    QuestionProgress.user_id == actor.user_id,
                    QuestionProgress.question_revision_id == question.id).with_for_update())
            if progress_row is None:
                progress_row = QuestionProgress(
                    user_id=actor.user_id, question_revision_id=question.id,
                    selected_option=option, is_correct=is_correct, attempt_count=1,
                    first_answered_at=self.clock.now(), answered_at=self.clock.now())
                session.add(progress_row)
                attempt_count = 1
            else:
                progress_row.selected_option = option
                progress_row.is_correct = is_correct
                progress_row.attempt_count += 1
                progress_row.answered_at = self.clock.now()
                attempt_count = progress_row.attempt_count
            await session.flush()
            summary = await self._progress_summary(session, actor.user_id)
            return self._feedback(session, actor, question, option, is_correct,
                                  attempt_count, summary)

    def _feedback(self, session, actor, question, option, is_correct, attempt_count,
                  summary) -> PracticeFeedback:
        return PracticeFeedback(
            question_id=question.id, selected_option=option, is_correct=is_correct,
            correct_option=question.correct_option, explanation=question.explanation,
            attempt_count=attempt_count, progress=summary)

    # --- 进度 ---------------------------------------------------------------

    async def _progress_summary(self, session, user_id: UUID) -> dict:
        enrollment = await session.scalar(
            select(LearningEnrollment).where(LearningEnrollment.user_id == user_id))
        if enrollment is None:
            return {"completed_count": 0, "required_count": 0, "bank": None}
        bank = await session.get(BankVersion, enrollment.bank_version_id)
        completed = await session.scalar(
            select(func.count()).select_from(QuestionProgress)
            .join(BankMember, BankMember.question_revision_id == QuestionProgress.question_revision_id)
            .where(QuestionProgress.user_id == user_id,
                   BankMember.bank_id == enrollment.bank_version_id))
        return {"completed_count": completed or 0,
                "required_count": bank.question_count if bank else 0,
                "bank": public_bank(bank) if bank else None}

    async def progress(self, actor: Actor) -> dict:
        async with self.db.session() as session:
            enrollment = await session.scalar(
                select(LearningEnrollment).where(LearningEnrollment.user_id == actor.user_id))
            summary = await self._progress_summary(session, actor.user_id)
            questions: list[dict] = []
            if enrollment is not None:
                rows = await session.execute(
                    select(QuestionRevision, QuestionProgress)
                    .join(BankMember, BankMember.question_revision_id == QuestionRevision.id)
                    .outerjoin(QuestionProgress,
                               (QuestionProgress.question_revision_id == QuestionRevision.id)
                               & (QuestionProgress.user_id == actor.user_id))
                    .where(BankMember.bank_id == enrollment.bank_version_id)
                    .order_by(BankMember.position))
                for question, progress_row in rows.all():
                    questions.append({
                        "question_id": str(question.id),
                        "stem": question.stem,
                        "options": question.options,
                        "category": question.category,
                        "difficulty": question.difficulty,
                        "answered": progress_row is not None,
                        "selected_option": progress_row.selected_option if progress_row else None,
                        "is_correct": progress_row.is_correct if progress_row else None,
                        "attempt_count": progress_row.attempt_count if progress_row else 0,
                    })
            return {**summary,
                    "enrollment_id": str(enrollment.id) if enrollment else None,
                    "questions": questions}

    async def wrong_questions(self, actor: Actor, page: int = 1, page_size: int = 20) -> dict:
        page = max(1, page)
        page_size = min(100, max(1, page_size))
        async with self.db.session() as session:
            stmt = (select(QuestionProgress, QuestionRevision)
                    .join(QuestionRevision,
                          QuestionRevision.id == QuestionProgress.question_revision_id)
                    .where(QuestionProgress.user_id == actor.user_id,
                           QuestionProgress.is_correct.is_(False)))
            total = await session.scalar(select(func.count()).select_from(stmt.subquery()))
            rows = await session.execute(
                stmt.order_by(QuestionProgress.answered_at.desc())
                .offset((page - 1) * page_size).limit(page_size))
            items = []
            for progress_row, question in rows.all():
                items.append({
                    "question_id": str(question.id),
                    "stem": question.stem,
                    "options": question.options,
                    "category": question.category,
                    "selected_option": progress_row.selected_option,
                    "correct_option": question.correct_option,
                    "explanation": question.explanation,
                    "attempt_count": progress_row.attempt_count,
                    "answered_at": progress_row.answered_at.isoformat(),
                })
            return {"items": items, "total": total or 0, "page": page, "page_size": page_size}


def public_bank(bank: BankVersion | None) -> dict | None:
    if bank is None:
        return None
    return {"id": str(bank.id), "number": bank.number, "name": bank.name,
            "status": bank.status, "question_count": bank.question_count}

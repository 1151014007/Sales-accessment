"""作答与交卷：草稿 CAS 自动保存、原子锁卷、客观判分、提交幂等。"""
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select

from app.contracts import Actor, DomainError
from app.core.clock import Clock
from app.core.db import Database
from app.exams.models import ExamAnswer, ExamPaper, ExamQuestion, ObjectiveResult

VALID_OPTIONS = {"A", "B", "C", "D"}
TEXT_ANSWER_MAX = 8000


class AnswerService:
    def __init__(self, db: Database, cfg, clock: Clock):
        self.db, self.cfg, self.clock = db, cfg, clock

    async def _owned_paper(self, session, actor: Actor, paper_id: UUID,
                           lock: bool = False) -> ExamPaper:
        stmt = select(ExamPaper).where(ExamPaper.id == paper_id)
        if lock:
            stmt = stmt.with_for_update()
        paper = await session.scalar(stmt)
        if paper is None or paper.user_id != actor.user_id:
            raise DomainError(404, "paper_not_found", "试卷不存在")
        return paper

    async def save(self, actor: Actor, paper_id: UUID, expected_version: int,
                   answers: list[dict]) -> dict:
        async with self.db.session() as session:
            paper = await self._owned_paper(session, actor, paper_id, lock=True)
            if paper.status not in {"ready", "answering"}:
                raise DomainError(409, "paper_locked", "试卷已交卷或已结束，不能再修改答案")
            if paper.paper_version != expected_version:
                raise DomainError(409, "version_conflict", "答案版本已更新，请刷新后重试")
            questions = {q.id: q for q in await session.scalars(
                select(ExamQuestion).where(ExamQuestion.paper_id == paper.id))}
            existing = {row.exam_question_id: row for row in await session.scalars(
                select(ExamAnswer).where(ExamAnswer.paper_id == paper.id))}
            for entry in answers:
                try:
                    question_id = UUID(str(entry.get("question_id")))
                except (ValueError, TypeError):
                    raise DomainError(422, "invalid_answer", "题目引用不正确") from None
                question = questions.get(question_id)
                if question is None:
                    raise DomainError(422, "invalid_answer", "题目不属于本试卷")
                option = entry.get("answer")
                text = entry.get("text_answer")
                if question.type == "single_choice":
                    if option is not None and str(option) not in VALID_OPTIONS:
                        raise DomainError(422, "invalid_answer", "客观题答案必须是 A/B/C/D 或留空")
                    value = str(option) if option is not None else None
                    row = existing.get(question_id)
                    if row is None:
                        session.add(ExamAnswer(paper_id=paper.id, exam_question_id=question_id,
                                               answer=value))
                    else:
                        row.answer = value
                else:
                    if text is not None and len(str(text)) > TEXT_ANSWER_MAX:
                        raise DomainError(422, "invalid_answer", "主观题作答过长")
                    row = existing.get(question_id)
                    if row is None:
                        session.add(ExamAnswer(paper_id=paper.id, exam_question_id=question_id,
                                               text_answer=str(text) if text is not None else None))
                    else:
                        row.text_answer = str(text) if text is not None else None
            if paper.status == "ready":
                paper.status = "answering"
            paper.paper_version += 1
            await session.flush()
            return {"paper_version": paper.paper_version, "saved": len(answers)}

    async def submit(self, actor: Actor, paper_id: UUID, idempotency_key: str,
                     confirm_unanswered: bool) -> dict:
        if not idempotency_key or len(idempotency_key) > 160:
            raise DomainError(422, "idempotency_required", "需要有效的幂等键")
        async with self.db.session() as session:
            paper = await self._owned_paper(session, actor, paper_id, lock=True)
            if paper.status in {"submitted", "finalized"}:
                # 幂等：重复交卷返回同一份分数
                return await self._summary(session, paper)
            if paper.status not in {"ready", "answering"}:
                raise DomainError(409, "invalid_state", "试卷当前状态不能交卷")
            questions = list(await session.scalars(
                select(ExamQuestion).where(ExamQuestion.paper_id == paper.id)
                .order_by(ExamQuestion.position)))
            answers = {row.exam_question_id: row for row in await session.scalars(
                select(ExamAnswer).where(ExamAnswer.paper_id == paper.id))}

            unanswered = []
            for q in questions:
                row = answers.get(q.id)
                if q.type == "single_choice":
                    if row is None or not row.answer:
                        unanswered.append(str(q.id))
                else:
                    if row is None or not (row.text_answer or "").strip():
                        unanswered.append(str(q.id))
            if unanswered and not confirm_unanswered:
                raise DomainError(409, "unanswered_questions",
                                  f"还有 {len(unanswered)} 题未作答，确认后交卷",
                                  details={"unanswered_count": len(unanswered),
                                           "unanswered": unanswered})

            objective_questions = [q for q in questions if q.type == "single_choice"]
            correct = 0
            for q in objective_questions:
                row = answers.get(q.id)
                if row is not None and row.answer and row.answer == q.correct_option:
                    correct += 1
            from app.exams.grading import compute_objective_score

            score = compute_objective_score(correct, len(objective_questions),
                                            self.cfg.exam_objective_max_score)
            result = ObjectiveResult(
                paper_id=paper.id, correct_count=correct,
                total_count=len(objective_questions),
                max_score=Decimal(self.cfg.exam_objective_max_score),
                score=score, idempotency_key=idempotency_key,
                submitted_at=self.clock.now())
            session.add(result)
            paper.status = "submitted"
            paper.submitted_at = self.clock.now()
            paper.paper_version += 1
            await session.flush()
            return await self._summary(session, paper)

    async def _summary(self, session, paper: ExamPaper) -> dict:
        result = await session.scalar(
            select(ObjectiveResult).where(ObjectiveResult.paper_id == paper.id))
        return {
            "status": paper.status,
            "paper_version": paper.paper_version,
            "objective": None if result is None else {
                "correct_count": result.correct_count,
                "total_count": result.total_count,
                "score": format(result.score, ".2f"),
                "max_score": format(result.max_score, ".2f"),
            },
        }

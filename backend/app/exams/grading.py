"""人工评分与最终裁决：只有管理员动作能产生通过/未通过结论。"""
from decimal import Decimal, InvalidOperation
from uuid import UUID

from sqlalchemy import select

from app.contracts import Actor, DomainError, require_admin
from app.core.clock import Clock
from app.core.db import Database
from app.exams.models import (ExamApplication, ExamDecision, ExamPaper,
                              ExamQuestion, HumanGrade, ObjectiveResult)
from app.jobs.models import AuditEvent


def compute_objective_score(correct_count: int, total: int = 16,
                            max_score: int = 60) -> Decimal:
    """客观分 = 答对数/客观题总数 × 客观满分，Decimal 保留2位。"""
    if total <= 0:
        return Decimal("0.00")
    score = Decimal(correct_count) / Decimal(total) * Decimal(max_score)
    return score.quantize(Decimal("0.01"))


# 兼容文档中的函数名
def objective_score(correct_count: int, total: int = 16, max_score: int = 60) -> Decimal:
    return compute_objective_score(correct_count, total, max_score)


class GradingService:
    def __init__(self, db: Database, cfg, clock: Clock):
        self.db, self.cfg, self.clock = db, cfg, clock

    async def _paper(self, session, actor: Actor, paper_id: UUID, lock: bool = True):
        require_admin(actor)
        stmt = select(ExamPaper).where(ExamPaper.id == paper_id)
        if lock:
            stmt = stmt.with_for_update()
        paper = await session.scalar(stmt)
        if paper is None:
            raise DomainError(404, "paper_not_found", "试卷不存在")
        return paper

    async def put_grades(self, actor: Actor, paper_id: UUID, grades: list[dict]) -> dict:
        """主观题逐题 0-10 分 + 评语；重复题号/越界/非主观题一律拒绝。"""
        if not grades:
            raise DomainError(422, "grades_required", "至少提交一条评分")
        seen: set[str] = set()
        for entry in grades:
            qid = str(entry.get("question_id") or "")
            if not qid or qid in seen:
                raise DomainError(422, "duplicate_question", "评分条目存在重复或缺失题号")
            seen.add(qid)
            try:
                score = Decimal(str(entry.get("score")))
            except (InvalidOperation, TypeError, ValueError):
                raise DomainError(422, "invalid_score", "分数必须是数字") from None
            if score < 0 or score > 10:
                raise DomainError(422, "invalid_score", "主观题分数必须在 0-10 之间")
            feedback = str(entry.get("feedback") or "").strip()
            if not feedback:
                raise DomainError(422, "feedback_required", "每道主观题必须填写评语")
            if not isinstance(entry.get("expected_version"), int):
                raise DomainError(422, "version_required", "需要 expected_version 乐观锁")
        async with self.db.session() as session:
            paper = await self._paper(session, actor, paper_id)
            if paper.status != "submitted":
                raise DomainError(409, "invalid_state", "只有已交卷的试卷可以评分")
            subjective = {q.id: q for q in await session.scalars(
                select(ExamQuestion).where(ExamQuestion.paper_id == paper.id,
                                           ExamQuestion.type == "subjective"))}
            existing = {row.exam_question_id: row for row in await session.scalars(
                select(HumanGrade).where(HumanGrade.paper_id == paper.id))}
            for entry in grades:
                raw_id = entry["question_id"]
                question_id = raw_id if isinstance(raw_id, UUID) else UUID(str(raw_id))
                if question_id not in subjective:
                    raise DomainError(422, "not_subjective", "只能对主观题人工评分")
                expected = entry["expected_version"]
                row = existing.get(question_id)
                if row is None:
                    if expected != 0:
                        raise DomainError(409, "version_conflict", "该题已有评分，版本不匹配")
                    session.add(HumanGrade(
                        paper_id=paper.id, exam_question_id=question_id,
                        score=Decimal(str(entry["score"])),
                        feedback=str(entry["feedback"]).strip(),
                        grader_id=actor.user_id, version=1,
                        graded_at=self.clock.now()))
                else:
                    if row.version != expected:
                        raise DomainError(409, "version_conflict", "评分已被更新，请刷新后重试")
                    row.score = Decimal(str(entry["score"]))
                    row.feedback = str(entry["feedback"]).strip()
                    row.grader_id = actor.user_id
                    row.version += 1
                    row.graded_at = self.clock.now()
            await session.flush()
            return {"grades": await self._grades_dto(session, paper.id)}

    async def _grades_dto(self, session, paper_id: UUID) -> list[dict]:
        rows = list(await session.scalars(
            select(HumanGrade).where(HumanGrade.paper_id == paper_id)))
        return [{"question_id": str(r.exam_question_id), "score": format(r.score, ".1f"),
                 "feedback": r.feedback, "version": r.version,
                 "graded_at": r.graded_at.isoformat() if r.graded_at else None}
                for r in rows]

    async def decide(self, actor: Actor, paper_id: UUID, verdict: str, reason: str,
                     expected_version: int) -> dict:
        """最终裁决：全部主观分完成后显式 passed/failed；不可悄悄覆盖。"""
        if verdict not in {"passed", "failed"}:
            raise DomainError(422, "invalid_verdict", "裁决只能是 passed 或 failed")
        reason = (reason or "").strip()
        if len(reason) < 2:
            raise DomainError(422, "reason_required", "裁决必须填写原因")
        if not isinstance(expected_version, int):
            raise DomainError(422, "version_required", "需要 expected_version 乐观锁")
        async with self.db.session() as session:
            paper = await self._paper(session, actor, paper_id)
            existing_decision = await session.scalar(
                select(ExamDecision).where(ExamDecision.paper_id == paper.id))
            if existing_decision is not None:
                raise DomainError(409, "already_decided", "该试卷已作出最终裁决，不能改判")
            if paper.status != "submitted":
                raise DomainError(409, "invalid_state", "只有已交卷的试卷可以裁决")
            if paper.paper_version != expected_version:
                raise DomainError(409, "version_conflict", "试卷已更新，请刷新后重试")
            grades = list(await session.scalars(
                select(HumanGrade).where(HumanGrade.paper_id == paper.id)))
            subjective_total = len(list(await session.scalars(
                select(ExamQuestion.id).where(ExamQuestion.paper_id == paper.id,
                                              ExamQuestion.type == "subjective"))))
            if len(grades) < subjective_total or subjective_total == 0:
                raise DomainError(409, "grading_incomplete",
                                  "必须完成全部主观题人工评分后才能裁决")
            objective = await session.scalar(
                select(ObjectiveResult).where(ObjectiveResult.paper_id == paper.id))
            objective_score_value = objective.score if objective else Decimal("0.00")
            total = (objective_score_value
                     + sum((g.score for g in grades), Decimal("0"))).quantize(Decimal("0.01"))
            now = self.clock.now()
            decision = ExamDecision(
                paper_id=paper.id, user_id=paper.user_id, verdict=verdict,
                reason=reason, total_score=total, decided_by=actor.user_id, decided_at=now)
            session.add(decision)
            paper.status = "finalized"
            paper.finalized_at = now
            paper.paper_version += 1
            application = await session.scalar(
                select(ExamApplication).where(ExamApplication.id == paper.application_id)
                .with_for_update())
            if application is not None:
                # 裁决同时结束活跃申请，释放唯一约束；failed 的24h从此刻计时
                application.status = "completed"
                application.decided_at = now
            session.add(AuditEvent(actor_id=actor.user_id, action="exam_decision",
                                   entity_type="exam_paper", entity_id=paper.id,
                                   data={"verdict": verdict, "reason": reason,
                                         "total_score": format(total, ".2f")}))
            await session.flush()
            return {"verdict": verdict, "reason": reason,
                    "total_score": format(total, ".2f"),
                    "decided_at": now.isoformat(),
                    "paper_version": paper.paper_version}

    async def admin_dto(self, session, paper: ExamPaper) -> dict:
        objective = await session.scalar(
            select(ObjectiveResult).where(ObjectiveResult.paper_id == paper.id))
        decision = await session.scalar(
            select(ExamDecision).where(ExamDecision.paper_id == paper.id))
        return {
            "objective": None if objective is None else {
                "correct_count": objective.correct_count,
                "total_count": objective.total_count,
                "score": format(objective.score, ".2f"),
                "max_score": format(objective.max_score, ".2f"),
            },
            "grades": await self._grades_dto(session, paper.id),
            "decision": None if decision is None else {
                "verdict": decision.verdict, "reason": decision.reason,
                "total_score": format(decision.total_score, ".2f"),
                "decided_at": decision.decided_at.isoformat(),
            },
        }

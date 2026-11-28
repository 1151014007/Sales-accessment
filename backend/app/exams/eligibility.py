"""首考/补考资格：全部由服务端事务计算，客户端时间与数量一律不信任。"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select

from app.core.clock import Clock
from app.core.db import Database
from app.learning.models import LearningEnrollment, QuestionProgress
from app.questions.models import BankMember, BankVersion


@dataclass
class Eligibility:
    can_apply: bool
    reasons: list[str] = field(default_factory=list)
    registered_hours: float = 0.0
    completed: int = 0
    required: int = 0
    next_apply_at: datetime | None = None
    enrolled_bank: dict | None = None
    first_exam_wait_hours: int = 168
    retake_wait_hours: int = 24
    active_application: dict | None = None
    last_failed_decision_at: datetime | None = None


class EligibilityService:
    def __init__(self, db: Database, cfg, clock: Clock):
        self.db, self.cfg, self.clock = db, cfg, clock

    async def evaluate(self, user_id: UUID, now: datetime) -> Eligibility:
        from app.auth.models import User

        result = Eligibility(can_apply=False,
                             first_exam_wait_hours=self.cfg.first_exam_wait_hours,
                             retake_wait_hours=self.cfg.retake_wait_hours)
        async with self.db.session() as session:
            user = await session.get(User, user_id)
            if user is None:
                result.reasons.append("user_not_found")
                return result
            registered_hours = (now - user.registered_at).total_seconds() / 3600.0
            result.registered_hours = round(registered_hours, 2)
            blockers: list[datetime] = []

            if registered_hours < self.cfg.first_exam_wait_hours:
                result.reasons.append("registration_wait")
                blockers.append(user.registered_at
                                  + timedelta(hours=self.cfg.first_exam_wait_hours))

            enrollment = await session.scalar(
                select(LearningEnrollment).where(LearningEnrollment.user_id == user_id))
            if enrollment is None:
                bank = await session.scalar(
                    select(BankVersion).where(BankVersion.status == "published")
                    .order_by(BankVersion.published_at.desc()).limit(1))
                if bank is None:
                    result.reasons.append("no_bank")
                    return self._finalize(result, blockers)
                result.reasons.append("not_started")
                result.required = bank.question_count
                return self._finalize(result, blockers)

            bank = await session.get(BankVersion, enrollment.bank_version_id)
            if bank is None:
                result.reasons.append("no_bank")
                return self._finalize(result, blockers)
            result.enrolled_bank = {"id": str(bank.id), "number": bank.number,
                                    "name": bank.name, "status": bank.status}
            result.required = bank.question_count
            completed = await session.scalar(
                select(func.count()).select_from(QuestionProgress)
                .join(BankMember,
                      BankMember.question_revision_id == QuestionProgress.question_revision_id)
                .where(QuestionProgress.user_id == user_id,
                       BankMember.bank_id == enrollment.bank_version_id))
            result.completed = completed or 0
            # 无可用题库不能以 0/0 视为刷完
            if result.required == 0 or result.completed < result.required:
                result.reasons.append("learning_incomplete")

            # 考核进行中（申请/试卷未最终裁决）与 failed 补考等待在 exams 模型就绪后接入
            result = await self._apply_exam_state(session, user_id, now, result, blockers)
            return self._finalize(result, blockers)

    async def _apply_exam_state(self, session, user_id: UUID, now: datetime,
                                result: Eligibility, blockers: list[datetime]) -> Eligibility:
        """T05/T06 接入：活跃申请阻断 + failed 裁决 24h 补考等待。"""
        from app.exams.models import ExamApplication, ExamDecision

        active = await session.scalar(
            select(ExamApplication).where(
                ExamApplication.user_id == user_id,
                ExamApplication.status.in_(("pending", "approved")))
            .order_by(ExamApplication.pending_at.desc()).limit(1))
        if active is not None:
            result.reasons.append("active_application")
            result.active_application = {"id": str(active.id), "status": active.status,
                                         "round": active.round}
        last_failed = await session.scalar(
            select(func.max(ExamDecision.decided_at)).where(
                ExamDecision.user_id == user_id, ExamDecision.verdict == "failed"))
        if last_failed is not None:
            result.last_failed_decision_at = last_failed
            retry_at = last_failed + timedelta(hours=self.cfg.retake_wait_hours)
            if now < retry_at:
                result.reasons.append("retake_wait")
                blockers.append(retry_at)
        passed = await session.scalar(
            select(func.count()).select_from(ExamDecision).where(
                ExamDecision.user_id == user_id, ExamDecision.verdict == "passed"))
        if passed:
            # 首版不默认允许已通过者重复申请最终认证
            result.reasons.append("already_passed")
        return result

    def _finalize(self, result: Eligibility, blockers: list[datetime]) -> Eligibility:
        result.can_apply = not result.reasons
        if blockers:
            result.next_apply_at = max(blockers)
        return result

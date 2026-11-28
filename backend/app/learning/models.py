from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (Boolean, DateTime, ForeignKey, Integer, String,
                        UniqueConstraint, func)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class LearningEnrollment(Base):
    """首次学习绑定一个已发布题库版本；资格范围冻结在该版本。"""

    __tablename__ = "learning_enrollments"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("training.users.id"), unique=True, nullable=False)
    bank_version_id: Mapped[UUID] = mapped_column(
        ForeignKey("training.bank_versions.id"), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class QuestionProgress(Base):
    """按不同题目计完成数；保留最后一次作答状态供错题本筛选。"""

    __tablename__ = "question_progress"
    __table_args__ = (UniqueConstraint("user_id", "question_revision_id", name="uq_progress_user_question"),)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("training.users.id"), nullable=False, index=True)
    question_revision_id: Mapped[UUID] = mapped_column(
        ForeignKey("training.question_revisions.id", ondelete="CASCADE"), nullable=False)
    selected_option: Mapped[str] = mapped_column(String(1), nullable=False)
    is_correct: Mapped[bool] = mapped_column(Boolean, nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, default=1)
    first_answered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    answered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PracticeAttempt(Base):
    """逐次作答历史；幂等键防重复提交。"""

    __tablename__ = "practice_attempts"
    __table_args__ = (UniqueConstraint("user_id", "idempotency_key", name="uq_attempt_idempotency"),)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("training.users.id"), nullable=False, index=True)
    question_revision_id: Mapped[UUID] = mapped_column(
        ForeignKey("training.question_revisions.id", ondelete="CASCADE"), nullable=False)
    selected_option: Mapped[str] = mapped_column(String(1), nullable=False)
    is_correct: Mapped[bool] = mapped_column(Boolean, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    answered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

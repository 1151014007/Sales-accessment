from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import (JSON, DateTime, ForeignKey, Index, Integer, Numeric,
                        String, Text, UniqueConstraint, func, text)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class ExamApplication(Base):
    """最终考核申请；同一学员同时最多一个处理中（pending/approved）。"""

    __tablename__ = "exam_applications"
    __table_args__ = (
        UniqueConstraint("user_id", "idempotency_key", name="uq_application_idempotency"),
        Index("uq_active_application", "user_id", unique=True,
              postgresql_where=text("status IN ('pending', 'approved')")),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("training.users.id"), nullable=False, index=True)
    round: Mapped[int] = mapped_column(Integer, default=1)
    bank_version_id: Mapped[UUID] = mapped_column(
        ForeignKey("training.bank_versions.id"), nullable=False)
    # pending -> approved / rejected / withdrawn；最终裁决后 -> completed
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    pending_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejection_reason: Mapped[str] = mapped_column(Text, default="")
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ExamPaper(Base):
    __tablename__ = "exam_papers"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    application_id: Mapped[UUID] = mapped_column(
        ForeignKey("training.exam_applications.id"), unique=True, nullable=False)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("training.users.id"), nullable=False, index=True)
    bank_version_id: Mapped[UUID] = mapped_column(
        ForeignKey("training.bank_versions.id"), nullable=False)
    # preparing -> draft -> ready -> answering -> submitted -> finalized
    status: Mapped[str] = mapped_column(String(16), default="preparing", index=True)
    paper_version: Mapped[int] = mapped_column(Integer, default=1)  # 草稿答案 CAS
    generation_job_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("training.ai_jobs.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finalized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ExamQuestion(Base):
    """试卷题目快照；发卷后资料/题库更新不影响本卷。"""

    __tablename__ = "exam_questions"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    paper_id: Mapped[UUID] = mapped_column(
        ForeignKey("training.exam_papers.id", ondelete="CASCADE"), nullable=False, index=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    origin: Mapped[str] = mapped_column(String(16), nullable=False)  # bank / generated
    question_revision_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("training.question_revisions.id"), nullable=True)
    type: Mapped[str] = mapped_column(String(20), nullable=False)  # single_choice / subjective
    stem: Mapped[str] = mapped_column(Text, nullable=False)
    options: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    correct_option: Mapped[str | None] = mapped_column(String(1), nullable=True)
    explanation: Mapped[str] = mapped_column(Text, default="")
    source_refs: Mapped[list] = mapped_column(JSON, default=list)
    reference_points: Mapped[list] = mapped_column(JSON, default=list)  # 主观题参考要点
    grading_rubric: Mapped[str] = mapped_column(Text, default="")       # 主观题评分说明
    category: Mapped[str] = mapped_column(String(80), default="")
    difficulty: Mapped[str] = mapped_column(String(16), default="medium")


class ExamAnswer(Base):
    __tablename__ = "exam_answers"
    __table_args__ = (UniqueConstraint("paper_id", "exam_question_id", name="uq_exam_answer"),)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    paper_id: Mapped[UUID] = mapped_column(
        ForeignKey("training.exam_papers.id", ondelete="CASCADE"), nullable=False, index=True)
    exam_question_id: Mapped[UUID] = mapped_column(
        ForeignKey("training.exam_questions.id", ondelete="CASCADE"), nullable=False)
    answer: Mapped[str | None] = mapped_column(String(1), nullable=True)       # 客观题选项
    text_answer: Mapped[str | None] = mapped_column(Text, nullable=True)       # 主观题作答
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())


class ObjectiveResult(Base):
    __tablename__ = "objective_results"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    paper_id: Mapped[UUID] = mapped_column(
        ForeignKey("training.exam_papers.id", ondelete="CASCADE"), unique=True, nullable=False)
    correct_count: Mapped[int] = mapped_column(Integer, nullable=False)
    total_count: Mapped[int] = mapped_column(Integer, nullable=False)
    max_score: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False)
    score: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HumanGrade(Base):
    __tablename__ = "human_grades"
    __table_args__ = (UniqueConstraint("paper_id", "exam_question_id", name="uq_human_grade"),)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    paper_id: Mapped[UUID] = mapped_column(
        ForeignKey("training.exam_papers.id", ondelete="CASCADE"), nullable=False, index=True)
    exam_question_id: Mapped[UUID] = mapped_column(
        ForeignKey("training.exam_questions.id", ondelete="CASCADE"), nullable=False)
    score: Mapped[Decimal] = mapped_column(Numeric(4, 1), nullable=False)  # 0..10
    feedback: Mapped[str] = mapped_column(Text, default="")
    grader_id: Mapped[UUID] = mapped_column(ForeignKey("training.users.id"), nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1)
    graded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ExamDecision(Base):
    """最终裁决只能由管理员显式作出；不可悄悄覆盖。"""

    __tablename__ = "exam_decisions"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    paper_id: Mapped[UUID] = mapped_column(
        ForeignKey("training.exam_papers.id", ondelete="CASCADE"), unique=True, nullable=False)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("training.users.id"), nullable=False, index=True)
    verdict: Mapped[str] = mapped_column(String(8), nullable=False)  # passed / failed
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    total_score: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False)
    decided_by: Mapped[UUID] = mapped_column(ForeignKey("training.users.id"), nullable=False)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 index=True)

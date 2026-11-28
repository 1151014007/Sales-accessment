from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base

TERMINAL_STATES = {"succeeded", "failed", "needs_check", "cancelled"}


class AIJob(Base):
    __tablename__ = "ai_jobs"
    __table_args__ = (UniqueConstraint("owner_id", "kind", "idempotency_key", name="uq_job_idempotency"),)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("training.users.id"), nullable=False)
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    input_snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    # 派发时配置必须与入队时一致，否则拒绝（防止按旧授权发新请求）
    provider_config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    state: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    error_code: Mapped[str | None] = mapped_column(String(60), nullable=True)
    error_message: Mapped[str] = mapped_column(String(500), default="")
    # 成功响应先持久化再解析；解析失败可本地重处理，不再付费
    response: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    worker_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    fence: Mapped[int] = mapped_column(Integer, default=0)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())


class AICall(Base):
    """真实外部调用账本：未发/成功/失败/未知分别记录，人工结算后不可改判。"""

    __tablename__ = "ai_calls"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    job_id: Mapped[UUID] = mapped_column(ForeignKey("training.ai_jobs.id", ondelete="CASCADE"),
                                         nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(16), nullable=False)  # text/embedding/search
    request_key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    # dispatched/succeeded/failed/unknown/reconciled_free/reconciled_charged
    state: Mapped[str] = mapped_column(String(24), default="dispatched")
    provider_usage: Mapped[dict] = mapped_column(JSON, default=dict)
    held_tokens: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 index=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    actor_id: Mapped[UUID | None] = mapped_column(ForeignKey("training.users.id"), nullable=True)
    action: Mapped[str] = mapped_column(String(60), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    entity_id: Mapped[UUID | None] = mapped_column(nullable=True)
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

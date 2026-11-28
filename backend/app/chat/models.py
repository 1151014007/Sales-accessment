from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (JSON, Boolean, DateTime, ForeignKey, String, Text,
                        UniqueConstraint, func)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class ChatSession(Base):
    __tablename__ = "chat_sessions"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("training.users.id"), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ChatMessage(Base):
    __tablename__ = "chat_messages"
    __table_args__ = (UniqueConstraint("session_id", "client_message_id",
                                       name="uq_chat_client_message"),)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(
        ForeignKey("training.chat_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("training.users.id"), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(12), nullable=False)  # user / assistant
    content: Mapped[str] = mapped_column(Text, default="")
    client_message_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # pending/done/failed/needs_check
    status: Mapped[str] = mapped_column(String(16), default="pending")
    # internal_case / related_case / no_case
    answer_mode: Mapped[str | None] = mapped_column(String(16), nullable=True)
    citations: Mapped[list] = mapped_column(JSON, default=list)
    # not_used / not_configured / disabled / failed / no_results / ok
    web_status: Mapped[str] = mapped_column(String(20), default="")
    web_citations: Mapped[list] = mapped_column(JSON, default=list)
    retrieval_mode: Mapped[str] = mapped_column(String(16), default="")  # vector / keyword
    job_id: Mapped[UUID | None] = mapped_column(nullable=True)
    gap_flagged: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

"""chat: private sales assistant sessions and messages

Revision ID: 0006_chat
Revises: 0005_exams
Create Date: 2026-11-28
"""
from alembic import op
import sqlalchemy as sa

revision = "0006_chat"
down_revision = "0005_exams"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "chat_sessions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("training.users.id"), nullable=False),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.Column("last_message_at", sa.DateTime(timezone=True), nullable=True),
        schema="training",
    )
    op.create_index("ix_training_chat_sessions_user_id", "chat_sessions", ["user_id"],
                    schema="training")
    op.create_table(
        "chat_messages",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("session_id", sa.Uuid(),
                  sa.ForeignKey("training.chat_sessions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("training.users.id"), nullable=False),
        sa.Column("role", sa.String(12), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("client_message_id", sa.String(120), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("answer_mode", sa.String(16), nullable=True),
        sa.Column("citations", sa.JSON(), nullable=False),
        sa.Column("web_status", sa.String(20), nullable=False),
        sa.Column("web_citations", sa.JSON(), nullable=False),
        sa.Column("retrieval_mode", sa.String(16), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=True),
        sa.Column("gap_flagged", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.UniqueConstraint("session_id", "client_message_id", name="uq_chat_client_message"),
        schema="training",
    )
    op.create_index("ix_training_chat_messages_session_id", "chat_messages", ["session_id"],
                    schema="training")
    op.create_index("ix_training_chat_messages_user_id", "chat_messages", ["user_id"],
                    schema="training")


def downgrade() -> None:
    op.drop_index("ix_training_chat_messages_user_id", table_name="chat_messages", schema="training")
    op.drop_index("ix_training_chat_messages_session_id", table_name="chat_messages", schema="training")
    op.drop_table("chat_messages", schema="training")
    op.drop_index("ix_training_chat_sessions_user_id", table_name="chat_sessions", schema="training")
    op.drop_table("chat_sessions", schema="training")

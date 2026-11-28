"""questions and jobs: banks, revisions, AI jobs ledger, audit

Revision ID: 0003_questions_jobs
Revises: 0002_knowledge
Create Date: 2026-11-28
"""
from alembic import op
import sqlalchemy as sa

revision = "0003_questions_jobs"
down_revision = "0002_knowledge"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "question_revisions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("type", sa.String(20), nullable=False),
        sa.Column("stem", sa.Text(), nullable=False),
        sa.Column("options", sa.JSON(), nullable=False),
        sa.Column("correct_option", sa.String(1), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("source_refs", sa.JSON(), nullable=False),
        sa.Column("category", sa.String(80), nullable=False),
        sa.Column("difficulty", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("training.users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        schema="training",
    )
    op.create_table(
        "bank_versions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("number", sa.Integer(), nullable=False, unique=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("question_count", sa.Integer(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False),
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("training.users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        schema="training",
    )
    op.create_index("ix_training_bank_versions_status", "bank_versions", ["status"], schema="training")
    op.create_table(
        "bank_members",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("bank_id", sa.Uuid(),
                  sa.ForeignKey("training.bank_versions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("question_revision_id", sa.Uuid(),
                  sa.ForeignKey("training.question_revisions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.UniqueConstraint("bank_id", "question_revision_id", name="uq_bank_member"),
        schema="training",
    )
    op.create_index("ix_training_bank_members_bank_id", "bank_members", ["bank_id"], schema="training")
    op.create_table(
        "ai_jobs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("training.users.id"), nullable=False),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("idempotency_key", sa.String(160), nullable=False),
        sa.Column("input_hash", sa.String(64), nullable=False),
        sa.Column("input_snapshot", sa.JSON(), nullable=False),
        sa.Column("provider_config_hash", sa.String(64), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("result", sa.JSON(), nullable=False),
        sa.Column("error_code", sa.String(60), nullable=True),
        sa.Column("error_message", sa.String(500), nullable=False),
        sa.Column("response", sa.JSON(), nullable=True),
        sa.Column("worker_id", sa.String(80), nullable=True),
        sa.Column("fence", sa.Integer(), nullable=False),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("owner_id", "kind", "idempotency_key", name="uq_job_idempotency"),
        schema="training",
    )
    op.create_index("ix_training_ai_jobs_state", "ai_jobs", ["state"], schema="training")
    op.create_index("ix_training_ai_jobs_input_hash", "ai_jobs", ["input_hash"], schema="training")
    op.create_table(
        "ai_calls",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("job_id", sa.Uuid(),
                  sa.ForeignKey("training.ai_jobs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("category", sa.String(16), nullable=False),
        sa.Column("request_key", sa.String(64), nullable=False, unique=True),
        sa.Column("state", sa.String(24), nullable=False),
        sa.Column("provider_usage", sa.JSON(), nullable=False),
        sa.Column("held_tokens", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        schema="training",
    )
    op.create_index("ix_training_ai_calls_job_id", "ai_calls", ["job_id"], schema="training")
    op.create_index("ix_training_ai_calls_created_at", "ai_calls", ["created_at"], schema="training")
    op.create_table(
        "audit_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("actor_id", sa.Uuid(), sa.ForeignKey("training.users.id"), nullable=True),
        sa.Column("action", sa.String(60), nullable=False),
        sa.Column("entity_type", sa.String(40), nullable=False),
        sa.Column("entity_id", sa.Uuid(), nullable=True),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        schema="training",
    )


def downgrade() -> None:
    op.drop_table("audit_events", schema="training")
    op.drop_index("ix_training_ai_calls_created_at", table_name="ai_calls", schema="training")
    op.drop_index("ix_training_ai_calls_job_id", table_name="ai_calls", schema="training")
    op.drop_table("ai_calls", schema="training")
    op.drop_index("ix_training_ai_jobs_input_hash", table_name="ai_jobs", schema="training")
    op.drop_index("ix_training_ai_jobs_state", table_name="ai_jobs", schema="training")
    op.drop_table("ai_jobs", schema="training")
    op.drop_index("ix_training_bank_members_bank_id", table_name="bank_members", schema="training")
    op.drop_table("bank_members", schema="training")
    op.drop_index("ix_training_bank_versions_status", table_name="bank_versions", schema="training")
    op.drop_table("bank_versions", schema="training")
    op.drop_table("question_revisions", schema="training")

"""learning: enrollments, progress, attempts

Revision ID: 0004_learning
Revises: 0003_questions_jobs
Create Date: 2026-11-28
"""
from alembic import op
import sqlalchemy as sa

revision = "0004_learning"
down_revision = "0003_questions_jobs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "learning_enrollments",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("training.users.id"),
                  nullable=False, unique=True),
        sa.Column("bank_version_id", sa.Uuid(), sa.ForeignKey("training.bank_versions.id"),
                  nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        schema="training",
    )
    op.create_table(
        "question_progress",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("training.users.id"), nullable=False),
        sa.Column("question_revision_id", sa.Uuid(),
                  sa.ForeignKey("training.question_revisions.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("selected_option", sa.String(1), nullable=False),
        sa.Column("is_correct", sa.Boolean(), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("first_answered_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.UniqueConstraint("user_id", "question_revision_id", name="uq_progress_user_question"),
        schema="training",
    )
    op.create_index("ix_training_question_progress_user_id", "question_progress", ["user_id"],
                    schema="training")
    op.create_table(
        "practice_attempts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("training.users.id"), nullable=False),
        sa.Column("question_revision_id", sa.Uuid(),
                  sa.ForeignKey("training.question_revisions.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("selected_option", sa.String(1), nullable=False),
        sa.Column("is_correct", sa.Boolean(), nullable=False),
        sa.Column("idempotency_key", sa.String(160), nullable=False),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.UniqueConstraint("user_id", "idempotency_key", name="uq_attempt_idempotency"),
        schema="training",
    )
    op.create_index("ix_training_practice_attempts_user_id", "practice_attempts", ["user_id"],
                    schema="training")


def downgrade() -> None:
    op.drop_index("ix_training_practice_attempts_user_id", table_name="practice_attempts",
                  schema="training")
    op.drop_table("practice_attempts", schema="training")
    op.drop_index("ix_training_question_progress_user_id", table_name="question_progress",
                  schema="training")
    op.drop_table("question_progress", schema="training")
    op.drop_table("learning_enrollments", schema="training")

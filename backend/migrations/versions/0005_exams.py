"""exams: applications, papers, snapshots, answers, grading, decisions

Revision ID: 0005_exams
Revises: 0004_learning
Create Date: 2026-11-28
"""
from alembic import op
import sqlalchemy as sa

revision = "0005_exams"
down_revision = "0004_learning"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "exam_applications",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("training.users.id"), nullable=False),
        sa.Column("round", sa.Integer(), nullable=False),
        sa.Column("bank_version_id", sa.Uuid(), sa.ForeignKey("training.bank_versions.id"),
                  nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("idempotency_key", sa.String(160), nullable=False),
        sa.Column("pending_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rejected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rejection_reason", sa.Text(), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("user_id", "idempotency_key", name="uq_application_idempotency"),
        schema="training",
    )
    op.create_index("ix_training_exam_applications_user_id", "exam_applications", ["user_id"],
                    schema="training")
    op.create_index("ix_training_exam_applications_status", "exam_applications", ["status"],
                    schema="training")
    op.create_index("uq_active_application", "exam_applications", ["user_id"], unique=True,
                    postgresql_where=sa.text("status IN ('pending', 'approved')"),
                    schema="training")
    op.create_table(
        "exam_papers",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("application_id", sa.Uuid(), sa.ForeignKey("training.exam_applications.id"),
                  nullable=False, unique=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("training.users.id"), nullable=False),
        sa.Column("bank_version_id", sa.Uuid(), sa.ForeignKey("training.bank_versions.id"),
                  nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("paper_version", sa.Integer(), nullable=False),
        sa.Column("generation_job_id", sa.Uuid(), sa.ForeignKey("training.ai_jobs.id"),
                  nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.Column("ready_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finalized_at", sa.DateTime(timezone=True), nullable=True),
        schema="training",
    )
    op.create_index("ix_training_exam_papers_user_id", "exam_papers", ["user_id"],
                    schema="training")
    op.create_index("ix_training_exam_papers_status", "exam_papers", ["status"],
                    schema="training")
    op.create_table(
        "exam_questions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("paper_id", sa.Uuid(),
                  sa.ForeignKey("training.exam_papers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("origin", sa.String(16), nullable=False),
        sa.Column("question_revision_id", sa.Uuid(),
                  sa.ForeignKey("training.question_revisions.id"), nullable=True),
        sa.Column("type", sa.String(20), nullable=False),
        sa.Column("stem", sa.Text(), nullable=False),
        sa.Column("options", sa.JSON(), nullable=True),
        sa.Column("correct_option", sa.String(1), nullable=True),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("source_refs", sa.JSON(), nullable=False),
        sa.Column("reference_points", sa.JSON(), nullable=False),
        sa.Column("grading_rubric", sa.Text(), nullable=False),
        sa.Column("category", sa.String(80), nullable=False),
        sa.Column("difficulty", sa.String(16), nullable=False),
        schema="training",
    )
    op.create_index("ix_training_exam_questions_paper_id", "exam_questions", ["paper_id"],
                    schema="training")
    op.create_table(
        "exam_answers",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("paper_id", sa.Uuid(),
                  sa.ForeignKey("training.exam_papers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("exam_question_id", sa.Uuid(),
                  sa.ForeignKey("training.exam_questions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("answer", sa.String(1), nullable=True),
        sa.Column("text_answer", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.UniqueConstraint("paper_id", "exam_question_id", name="uq_exam_answer"),
        schema="training",
    )
    op.create_index("ix_training_exam_answers_paper_id", "exam_answers", ["paper_id"],
                    schema="training")
    op.create_table(
        "objective_results",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("paper_id", sa.Uuid(),
                  sa.ForeignKey("training.exam_papers.id", ondelete="CASCADE"),
                  nullable=False, unique=True),
        sa.Column("correct_count", sa.Integer(), nullable=False),
        sa.Column("total_count", sa.Integer(), nullable=False),
        sa.Column("max_score", sa.Numeric(6, 2), nullable=False),
        sa.Column("score", sa.Numeric(6, 2), nullable=False),
        sa.Column("idempotency_key", sa.String(160), nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        schema="training",
    )
    op.create_table(
        "human_grades",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("paper_id", sa.Uuid(),
                  sa.ForeignKey("training.exam_papers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("exam_question_id", sa.Uuid(),
                  sa.ForeignKey("training.exam_questions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("score", sa.Numeric(4, 1), nullable=False),
        sa.Column("feedback", sa.Text(), nullable=False),
        sa.Column("grader_id", sa.Uuid(), sa.ForeignKey("training.users.id"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("graded_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.UniqueConstraint("paper_id", "exam_question_id", name="uq_human_grade"),
        schema="training",
    )
    op.create_index("ix_training_human_grades_paper_id", "human_grades", ["paper_id"],
                    schema="training")
    op.create_table(
        "exam_decisions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("paper_id", sa.Uuid(),
                  sa.ForeignKey("training.exam_papers.id", ondelete="CASCADE"),
                  nullable=False, unique=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("training.users.id"), nullable=False),
        sa.Column("verdict", sa.String(8), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("total_score", sa.Numeric(6, 2), nullable=False),
        sa.Column("decided_by", sa.Uuid(), sa.ForeignKey("training.users.id"), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        schema="training",
    )
    op.create_index("ix_training_exam_decisions_user_id", "exam_decisions", ["user_id"],
                    schema="training")
    op.create_index("ix_training_exam_decisions_decided_at", "exam_decisions", ["decided_at"],
                    schema="training")


def downgrade() -> None:
    op.drop_index("ix_training_exam_decisions_decided_at", table_name="exam_decisions", schema="training")
    op.drop_index("ix_training_exam_decisions_user_id", table_name="exam_decisions", schema="training")
    op.drop_table("exam_decisions", schema="training")
    op.drop_index("ix_training_human_grades_paper_id", table_name="human_grades", schema="training")
    op.drop_table("human_grades", schema="training")
    op.drop_table("objective_results", schema="training")
    op.drop_index("ix_training_exam_answers_paper_id", table_name="exam_answers", schema="training")
    op.drop_table("exam_answers", schema="training")
    op.drop_index("ix_training_exam_questions_paper_id", table_name="exam_questions", schema="training")
    op.drop_table("exam_questions", schema="training")
    op.drop_index("ix_training_exam_papers_status", table_name="exam_papers", schema="training")
    op.drop_index("ix_training_exam_papers_user_id", table_name="exam_papers", schema="training")
    op.drop_table("exam_papers", schema="training")
    op.drop_index("uq_active_application", table_name="exam_applications", schema="training")
    op.drop_index("ix_training_exam_applications_status", table_name="exam_applications", schema="training")
    op.drop_index("ix_training_exam_applications_user_id", table_name="exam_applications", schema="training")
    op.drop_table("exam_applications", schema="training")

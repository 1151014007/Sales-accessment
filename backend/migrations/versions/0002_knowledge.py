"""knowledge: import batches and RAG items

Revision ID: 0002_knowledge
Revises: 0001_identity
Create Date: 2026-11-28
"""
from alembic import op
import sqlalchemy as sa
from pgvector.sqlalchemy import Vector

revision = "0002_knowledge"
down_revision = "0001_identity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "import_batches",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("file_name", sa.String(255), nullable=False),
        sa.Column("file_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("file_size", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("content_kind", sa.String(8), nullable=False, server_default="csv"),
        sa.Column("source_label", sa.String(255), nullable=False, server_default=""),
        sa.Column("status", sa.String(16), nullable=False, server_default="preview"),
        sa.Column("total_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("valid_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("invalid_rows", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("sample", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("stored_path", sa.String(400), nullable=False, server_default=""),
        sa.Column("item_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("training.users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("committed_at", sa.DateTime(timezone=True), nullable=True),
        schema="training",
    )
    op.create_table(
        "knowledge_items",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("batch_id", sa.Uuid(), sa.ForeignKey("training.import_batches.id"), nullable=True),
        sa.Column("file_hash", sa.String(64), nullable=False),
        sa.Column("row_number", sa.Integer(), nullable=False),
        sa.Column("source_label", sa.String(255), nullable=False, server_default=""),
        sa.Column("source_locator", sa.String(160), nullable=False, server_default=""),
        sa.Column("source_ref", sa.String(160), nullable=False, server_default=""),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("answer", sa.Text(), nullable=False),
        sa.Column("category", sa.String(80), nullable=False, server_default=""),
        sa.Column("intent", sa.String(80), nullable=False, server_default=""),
        sa.Column("tags", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("content_type", sa.String(40), nullable=False, server_default=""),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("embedding", Vector(1024), nullable=True),
        sa.Column("embedding_model", sa.String(80), nullable=False, server_default=""),
        sa.Column("embedding_status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("file_hash", "row_number", name="uq_knowledge_file_row"),
        schema="training",
    )
    op.create_index("ix_training_knowledge_items_file_hash", "knowledge_items", ["file_hash"], schema="training")
    op.create_index("ix_training_knowledge_items_status", "knowledge_items", ["status"], schema="training")


def downgrade() -> None:
    op.drop_index("ix_training_knowledge_items_status", table_name="knowledge_items", schema="training")
    op.drop_index("ix_training_knowledge_items_file_hash", table_name="knowledge_items", schema="training")
    op.drop_table("knowledge_items", schema="training")
    op.drop_table("import_batches", schema="training")

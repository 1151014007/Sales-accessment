"""knowledge: embedding_version guards index/content consistency

Revision ID: 0007_embedding_version
Revises: 0006_chat
Create Date: 2026-11-29
"""
from alembic import op
import sqlalchemy as sa

revision = "0007_embedding_version"
down_revision = "0006_chat"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "knowledge_items",
        sa.Column("embedding_version", sa.Integer(), nullable=False, server_default="0"),
        schema="training",
    )
    # 既有 done 向量在写入时即对应当时内容版本；回填使其继续可用（检查点保留）
    op.execute("UPDATE training.knowledge_items SET embedding_version = version "
               "WHERE embedding_status = 'done'")
    op.create_index("ix_training_knowledge_items_embedding_status", "knowledge_items",
                    ["embedding_status"], schema="training")


def downgrade() -> None:
    op.drop_index("ix_training_knowledge_items_embedding_status",
                  table_name="knowledge_items", schema="training")
    op.drop_column("knowledge_items", "embedding_version", schema="training")

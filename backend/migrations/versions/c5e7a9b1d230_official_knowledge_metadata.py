"""official knowledge metadata

Revision ID: c5e7a9b1d230
Revises: 6b2d4c9e8a10
Create Date: 2026-10-16 23:55:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c5e7a9b1d230"
down_revision: str | Sequence[str] | None = "6b2d4c9e8a10"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "documents",
        sa.Column(
            "source_layer",
            sa.String(length=30),
            nullable=False,
            server_default="legacy",
        ),
    )
    op.add_column(
        "documents",
        sa.Column("source_record_id", sa.String(length=80), nullable=True),
    )
    op.add_column(
        "documents",
        sa.Column(
            "content_sha256",
            sa.String(length=64),
            nullable=False,
            server_default="",
        ),
    )
    op.add_column(
        "documents",
        sa.Column("knowledge_type", sa.String(length=40), nullable=True),
    )
    op.add_column(
        "documents",
        sa.Column(
            "product_ids",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'[]'::json"),
        ),
    )
    op.add_column(
        "documents",
        sa.Column("source_published_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "documents",
        sa.Column("source_fetched_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute(
        """
        UPDATE documents
        SET source_layer = CASE
            WHEN kind = 'competition_qa' THEN 'competition'
            WHEN kind = 'official_article' THEN 'official'
            ELSE 'legacy'
        END,
        source_record_id = CASE
            WHEN kind = 'competition_qa' THEN id
            ELSE source_record_id
        END
        """
    )
    op.create_index(
        op.f("ix_documents_source_layer"),
        "documents",
        ["source_layer"],
        unique=False,
    )
    op.create_index(
        op.f("ix_documents_source_record_id"),
        "documents",
        ["source_record_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_documents_content_sha256"),
        "documents",
        ["content_sha256"],
        unique=False,
    )
    op.create_index(
        op.f("ix_documents_knowledge_type"),
        "documents",
        ["knowledge_type"],
        unique=False,
    )
    for column in ("source_layer", "content_sha256", "product_ids"):
        op.alter_column("documents", column, server_default=None)


def downgrade() -> None:
    op.drop_index(op.f("ix_documents_knowledge_type"), table_name="documents")
    op.drop_index(op.f("ix_documents_content_sha256"), table_name="documents")
    op.drop_index(op.f("ix_documents_source_record_id"), table_name="documents")
    op.drop_index(op.f("ix_documents_source_layer"), table_name="documents")
    op.drop_column("documents", "source_fetched_at")
    op.drop_column("documents", "source_published_at")
    op.drop_column("documents", "product_ids")
    op.drop_column("documents", "knowledge_type")
    op.drop_column("documents", "content_sha256")
    op.drop_column("documents", "source_record_id")
    op.drop_column("documents", "source_layer")

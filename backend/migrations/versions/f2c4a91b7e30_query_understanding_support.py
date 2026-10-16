"""query understanding support

Revision ID: f2c4a91b7e30
Revises: e84c1b7d2f60
Create Date: 2026-10-16 17:10:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f2c4a91b7e30"
down_revision: str | Sequence[str] | None = "e84c1b7d2f60"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "query_examples",
        sa.Column("id", sa.String(length=100), nullable=False),
        sa.Column("source_knowledge_id", sa.String(length=100), nullable=False),
        sa.Column("query_text", sa.Text(), nullable=False),
        sa.Column("domain", sa.String(length=40), nullable=False),
        sa.Column("route_hint", sa.String(length=20), nullable=False),
        sa.Column("hint_method", sa.String(length=40), nullable=False),
        sa.Column("hint_version", sa.String(length=80), nullable=False),
        sa.Column("visibility", sa.String(length=30), nullable=False),
        sa.Column("source_sha256", sa.String(length=64), nullable=False),
        sa.Column("dataset_sha256", sa.String(length=64), nullable=False),
        sa.Column("query_index_version", sa.String(length=100), nullable=False),
        sa.Column("usage_scope", sa.String(length=40), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("source_row", sa.Integer(), nullable=False),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "route_hint IN ('usage', 'troubleshoot', 'other')",
            name="ck_query_examples_route_hint",
        ),
        sa.CheckConstraint(
            "visibility = 'public'",
            name="ck_query_examples_public",
        ),
        sa.CheckConstraint(
            "usage_scope = 'understanding_support'",
            name="ck_query_examples_usage_scope",
        ),
        sa.ForeignKeyConstraint(["source_knowledge_id"], ["documents.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source_knowledge_id"),
    )
    op.create_index(
        "ix_query_examples_dataset_active_route",
        "query_examples",
        ["dataset_sha256", "active", "route_hint"],
        unique=False,
    )
    op.create_table(
        "query_example_products",
        sa.Column("query_example_id", sa.String(length=100), nullable=False),
        sa.Column("product_number", sa.String(length=80), nullable=False),
        sa.ForeignKeyConstraint(
            ["query_example_id"],
            ["query_examples.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("query_example_id", "product_number"),
    )
    op.create_index(
        op.f("ix_query_example_products_product_number"),
        "query_example_products",
        ["product_number"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_query_example_products_product_number"),
        table_name="query_example_products",
    )
    op.drop_table("query_example_products")
    op.drop_index(
        "ix_query_examples_dataset_active_route",
        table_name="query_examples",
    )
    op.drop_table("query_examples")

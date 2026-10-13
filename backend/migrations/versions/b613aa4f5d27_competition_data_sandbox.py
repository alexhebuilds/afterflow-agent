"""competition data sandbox

Revision ID: b613aa4f5d27
Revises: 86ba45ba5f37
Create Date: 2026-10-11 11:30:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b613aa4f5d27"
down_revision: str | Sequence[str] | None = "86ba45ba5f37"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "documents",
        sa.Column(
            "product_numbers",
            sa.JSON(),
            server_default=sa.text("'[]'::json"),
            nullable=False,
        ),
    )
    op.add_column(
        "documents",
        sa.Column("visibility", sa.String(length=30), server_default="public", nullable=False),
    )
    op.add_column("documents", sa.Column("source_row", sa.Integer(), nullable=True))
    op.add_column(
        "documents",
        sa.Column("dataset_sha256", sa.String(length=64), server_default="", nullable=False),
    )

    op.create_table(
        "authorized_dealers",
        sa.Column("id", sa.String(length=100), nullable=False),
        sa.Column("country", sa.String(length=20), nullable=False),
        sa.Column("canonical_name", sa.Text(), nullable=False),
        sa.Column("casefold_name", sa.Text(), nullable=False),
        sa.Column("normalized_name", sa.Text(), nullable=False),
        sa.Column("aliases", sa.JSON(), nullable=False),
        sa.Column("source_rows", sa.JSON(), nullable=False),
        sa.Column("match_policy", sa.String(length=80), nullable=False),
        sa.Column("dataset_sha256", sa.String(length=64), nullable=False),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "country",
            "casefold_name",
            name="uq_authorized_dealers_country_casefold",
        ),
    )
    op.create_index(
        op.f("ix_authorized_dealers_country"),
        "authorized_dealers",
        ["country"],
        unique=False,
    )
    op.create_index(
        op.f("ix_authorized_dealers_dataset_sha256"),
        "authorized_dealers",
        ["dataset_sha256"],
        unique=False,
    )

    op.create_table(
        "sandbox_orders",
        sa.Column("order_ref", sa.String(length=64), nullable=False),
        sa.Column("shipping_address", sa.Text(), nullable=True),
        sa.Column("source_rows", sa.JSON(), nullable=False),
        sa.Column("data_classification", sa.String(length=50), nullable=False),
        sa.Column("dataset_sha256", sa.String(length=64), nullable=False),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("order_ref"),
    )
    op.create_index(
        op.f("ix_sandbox_orders_dataset_sha256"),
        "sandbox_orders",
        ["dataset_sha256"],
        unique=False,
    )

    op.create_table(
        "sandbox_order_lines",
        sa.Column("id", sa.String(length=100), nullable=False),
        sa.Column("order_ref", sa.String(length=64), nullable=False),
        sa.Column("source_row", sa.Integer(), nullable=False),
        sa.Column("source_number", sa.String(length=40), nullable=True),
        sa.Column("sku", sa.String(length=80), nullable=True),
        sa.Column("product_description", sa.Text(), nullable=True),
        sa.Column("quantity", sa.String(length=40), nullable=True),
        sa.Column("purchase_date", sa.Text(), nullable=True),
        sa.Column("warranty_end_date", sa.Text(), nullable=True),
        sa.Column("order_status", sa.Text(), nullable=True),
        sa.Column("carrier", sa.Text(), nullable=True),
        sa.Column("tracking_number", sa.Text(), nullable=True),
        sa.Column("tracking_status", sa.Text(), nullable=True),
        sa.Column("shipped_at", sa.Text(), nullable=True),
        sa.Column("amount", sa.String(length=80), nullable=True),
        sa.ForeignKeyConstraint(["order_ref"], ["sandbox_orders.order_ref"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_sandbox_order_lines_order_ref"),
        "sandbox_order_lines",
        ["order_ref"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_sandbox_order_lines_order_ref"), table_name="sandbox_order_lines")
    op.drop_table("sandbox_order_lines")
    op.drop_index(op.f("ix_sandbox_orders_dataset_sha256"), table_name="sandbox_orders")
    op.drop_table("sandbox_orders")
    op.drop_index(
        op.f("ix_authorized_dealers_dataset_sha256"),
        table_name="authorized_dealers",
    )
    op.drop_index(op.f("ix_authorized_dealers_country"), table_name="authorized_dealers")
    op.drop_table("authorized_dealers")
    op.drop_column("documents", "dataset_sha256")
    op.drop_column("documents", "source_row")
    op.drop_column("documents", "visibility")
    op.drop_column("documents", "product_numbers")

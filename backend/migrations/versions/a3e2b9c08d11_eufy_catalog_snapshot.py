"""eufy catalog snapshot

Revision ID: a3e2b9c08d11
Revises: 76f7fad35983
Create Date: 2026-10-13 18:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a3e2b9c08d11"
down_revision: str | Sequence[str] | None = "76f7fad35983"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "eufy_catalog_categories",
        sa.Column("category_id", sa.String(length=80), nullable=False),
        sa.Column("category_name", sa.String(length=80), nullable=False),
        sa.Column("parent_category", sa.String(length=80), nullable=True),
        sa.Column(
            "category_path",
            sa.JSON(),
            server_default=sa.text("'[]'::json"),
            nullable=False,
        ),
        sa.Column("image_url", sa.Text(), nullable=True),
        sa.Column(
            "direct_product_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "subcategory_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("dataset_sha256", sa.String(length=64), nullable=False),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("category_id"),
    )
    op.create_index(
        op.f("ix_eufy_catalog_categories_parent_category"),
        "eufy_catalog_categories",
        ["parent_category"],
        unique=False,
    )
    op.create_index(
        op.f("ix_eufy_catalog_categories_dataset_sha256"),
        "eufy_catalog_categories",
        ["dataset_sha256"],
        unique=False,
    )

    op.create_table(
        "eufy_catalog_products",
        sa.Column("product_id", sa.String(length=36), nullable=False),
        sa.Column("product_name", sa.String(length=160), nullable=False),
        sa.Column("model_number", sa.String(length=40), nullable=True),
        sa.Column(
            "brand",
            sa.String(length=40),
            server_default=sa.text("'Eufy'"),
            nullable=False,
        ),
        sa.Column("first_category", sa.String(length=80), nullable=False),
        sa.Column("second_category", sa.String(length=80), nullable=True),
        sa.Column(
            "category_path",
            sa.JSON(),
            server_default=sa.text("'[]'::json"),
            nullable=False,
        ),
        sa.Column("source_product_url", sa.Text(), nullable=False),
        sa.Column("detail_page_url", sa.Text(), nullable=False),
        sa.Column(
            "image_urls",
            sa.JSON(),
            server_default=sa.text("'[]'::json"),
            nullable=False,
        ),
        sa.Column("spec_parameters", sa.JSON(), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("sn_instructions", sa.Text(), nullable=True),
        sa.Column("box_contents", sa.JSON(), nullable=True),
        sa.Column(
            "field_status",
            sa.JSON(),
            server_default=sa.text("'{}'::json"),
            nullable=False,
        ),
        sa.Column(
            "support_resource_summary",
            sa.JSON(),
            server_default=sa.text("'{}'::json"),
            nullable=False,
        ),
        sa.Column("dataset_sha256", sa.String(length=64), nullable=False),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("product_id"),
        sa.UniqueConstraint(
            "product_id",
            "dataset_sha256",
            name="uq_eufy_product_dataset",
        ),
    )
    op.create_index(
        op.f("ix_eufy_catalog_products_model_number"),
        "eufy_catalog_products",
        ["model_number"],
        unique=False,
    )
    op.create_index(
        op.f("ix_eufy_catalog_products_first_category"),
        "eufy_catalog_products",
        ["first_category"],
        unique=False,
    )
    op.create_index(
        op.f("ix_eufy_catalog_products_dataset_sha256"),
        "eufy_catalog_products",
        ["dataset_sha256"],
        unique=False,
    )

    op.create_table(
        "eufy_catalog_resources",
        sa.Column("resource_id", sa.String(length=80), nullable=False),
        sa.Column("resource_type", sa.String(length=20), nullable=False),
        sa.Column("article_id", sa.String(length=40), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("url_name", sa.Text(), nullable=True),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column("view_count", sa.Integer(), nullable=True),
        sa.Column("like_count", sa.Integer(), nullable=True),
        sa.Column("last_published_at", sa.Text(), nullable=True),
        sa.Column(
            "data_categories",
            sa.JSON(),
            server_default=sa.text("'[]'::json"),
            nullable=False,
        ),
        sa.Column("knowledge_type", sa.String(length=40), nullable=True),
        sa.Column(
            "knowledge_type_provenance",
            sa.String(length=40),
            nullable=True,
        ),
        sa.Column("knowledge_type_evidence", sa.Text(), nullable=True),
        sa.Column("manual_language", sa.String(length=40), nullable=True),
        sa.Column(
            "product_ids",
            sa.JSON(),
            server_default=sa.text("'[]'::json"),
            nullable=False,
        ),
        sa.Column(
            "binary_status",
            sa.String(length=30),
            server_default=sa.text("'remote_reference'"),
            nullable=False,
        ),
        sa.Column("binary_sha256", sa.String(length=64), nullable=True),
        sa.Column("binary_bytes", sa.Integer(), nullable=True),
        sa.Column("binary_path", sa.Text(), nullable=True),
        sa.Column("dataset_sha256", sa.String(length=64), nullable=False),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("resource_id"),
        sa.UniqueConstraint(
            "resource_id",
            "dataset_sha256",
            name="uq_eufy_resource_dataset",
        ),
    )
    op.create_index(
        op.f("ix_eufy_catalog_resources_resource_type"),
        "eufy_catalog_resources",
        ["resource_type"],
        unique=False,
    )
    op.create_index(
        op.f("ix_eufy_catalog_resources_knowledge_type"),
        "eufy_catalog_resources",
        ["knowledge_type"],
        unique=False,
    )
    op.create_index(
        op.f("ix_eufy_catalog_resources_dataset_sha256"),
        "eufy_catalog_resources",
        ["dataset_sha256"],
        unique=False,
    )

    op.create_table(
        "eufy_catalog_product_resources",
        sa.Column("product_id", sa.String(length=36), nullable=False),
        sa.Column("resource_id", sa.String(length=80), nullable=False),
        sa.Column("resource_type", sa.String(length=20), nullable=False),
        sa.Column("dataset_sha256", sa.String(length=64), nullable=False),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["eufy_catalog_products.product_id"],
        ),
        sa.ForeignKeyConstraint(
            ["resource_id"],
            ["eufy_catalog_resources.resource_id"],
        ),
        sa.PrimaryKeyConstraint("product_id", "resource_id"),
        sa.UniqueConstraint(
            "product_id",
            "resource_id",
            name="uq_eufy_product_resource",
        ),
    )
    op.create_index(
        op.f("ix_eufy_catalog_product_resources_resource_type"),
        "eufy_catalog_product_resources",
        ["resource_type"],
        unique=False,
    )
    op.create_index(
        op.f("ix_eufy_catalog_product_resources_dataset_sha256"),
        "eufy_catalog_product_resources",
        ["dataset_sha256"],
        unique=False,
    )

    op.create_table(
        "eufy_catalog_article_bodies",
        sa.Column("resource_id", sa.String(length=80), nullable=False),
        sa.Column("article_id", sa.String(length=40), nullable=True),
        sa.Column("content_html", sa.Text(), nullable=False),
        sa.Column("content_text", sa.Text(), nullable=True),
        sa.Column("source_sha256", sa.String(length=64), nullable=False),
        sa.Column("source_bytes", sa.Integer(), nullable=False),
        sa.Column("fetched_at_utc", sa.String(length=40), nullable=False),
        sa.Column("next_build_id", sa.String(length=40), nullable=True),
        sa.Column(
            "body_status",
            sa.String(length=20),
            server_default=sa.text("'ok'"),
            nullable=False,
        ),
        sa.Column("dataset_sha256", sa.String(length=64), nullable=False),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["resource_id"],
            ["eufy_catalog_resources.resource_id"],
        ),
        sa.PrimaryKeyConstraint("resource_id"),
        sa.UniqueConstraint(
            "resource_id",
            "dataset_sha256",
            name="uq_eufy_body_dataset",
        ),
    )
    op.create_index(
        op.f("ix_eufy_catalog_article_bodies_dataset_sha256"),
        "eufy_catalog_article_bodies",
        ["dataset_sha256"],
        unique=False,
    )

    op.create_table(
        "eufy_catalog_product_images",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("product_id", sa.String(length=36), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column("resolved_url", sa.Text(), nullable=True),
        sa.Column("relative_path", sa.Text(), nullable=True),
        sa.Column("media_type", sa.String(length=60), nullable=True),
        sa.Column("bytes", sa.Integer(), nullable=True),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column(
            "status",
            sa.String(length=20),
            server_default=sa.text("'ok'"),
            nullable=False,
        ),
        sa.Column("dataset_sha256", sa.String(length=64), nullable=False),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["eufy_catalog_products.product_id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "product_id",
            "position",
            "dataset_sha256",
            name="uq_eufy_image_dataset",
        ),
    )
    op.create_index(
        op.f("ix_eufy_catalog_product_images_product_id"),
        "eufy_catalog_product_images",
        ["product_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_eufy_catalog_product_images_dataset_sha256"),
        "eufy_catalog_product_images",
        ["dataset_sha256"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_eufy_catalog_product_images_dataset_sha256"),
        table_name="eufy_catalog_product_images",
    )
    op.drop_index(
        op.f("ix_eufy_catalog_product_images_product_id"),
        table_name="eufy_catalog_product_images",
    )
    op.drop_table("eufy_catalog_product_images")
    op.drop_index(
        op.f("ix_eufy_catalog_article_bodies_dataset_sha256"),
        table_name="eufy_catalog_article_bodies",
    )
    op.drop_table("eufy_catalog_article_bodies")
    op.drop_index(
        op.f("ix_eufy_catalog_product_resources_dataset_sha256"),
        table_name="eufy_catalog_product_resources",
    )
    op.drop_index(
        op.f("ix_eufy_catalog_product_resources_resource_type"),
        table_name="eufy_catalog_product_resources",
    )
    op.drop_table("eufy_catalog_product_resources")
    op.drop_index(
        op.f("ix_eufy_catalog_resources_dataset_sha256"),
        table_name="eufy_catalog_resources",
    )
    op.drop_index(
        op.f("ix_eufy_catalog_resources_knowledge_type"),
        table_name="eufy_catalog_resources",
    )
    op.drop_index(
        op.f("ix_eufy_catalog_resources_resource_type"),
        table_name="eufy_catalog_resources",
    )
    op.drop_table("eufy_catalog_resources")
    op.drop_index(
        op.f("ix_eufy_catalog_products_dataset_sha256"),
        table_name="eufy_catalog_products",
    )
    op.drop_index(
        op.f("ix_eufy_catalog_products_first_category"),
        table_name="eufy_catalog_products",
    )
    op.drop_index(
        op.f("ix_eufy_catalog_products_model_number"),
        table_name="eufy_catalog_products",
    )
    op.drop_table("eufy_catalog_products")
    op.drop_index(
        op.f("ix_eufy_catalog_categories_dataset_sha256"),
        table_name="eufy_catalog_categories",
    )
    op.drop_index(
        op.f("ix_eufy_catalog_categories_parent_category"),
        table_name="eufy_catalog_categories",
    )
    op.drop_table("eufy_catalog_categories")

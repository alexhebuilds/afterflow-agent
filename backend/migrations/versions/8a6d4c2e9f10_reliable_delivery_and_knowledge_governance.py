"""reliable delivery and knowledge governance

Revision ID: 8a6d4c2e9f10
Revises: 5f3a8d2c1b70
Create Date: 2026-10-17 10:10:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "8a6d4c2e9f10"
down_revision: str | Sequence[str] | None = "5f3a8d2c1b70"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "case_operations", sa.Column("version", sa.Integer(), nullable=False, server_default="1")
    )
    op.add_column("case_operations", sa.Column("idempotency_key", sa.String(160)))
    op.add_column("case_operations", sa.Column("external_ref", sa.String(120)))
    op.add_column(
        "case_operations",
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column("case_operations", sa.Column("next_reconcile_at", sa.DateTime(timezone=True)))
    op.add_column("case_operations", sa.Column("last_error", sa.String(100)))
    op.add_column(
        "case_operations",
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
    )
    op.create_unique_constraint(
        "uq_case_operations_idempotency_key",
        "case_operations",
        ["idempotency_key"],
    )
    op.create_index(
        "ix_case_operations_external_ref",
        "case_operations",
        ["external_ref"],
    )
    op.create_index(
        "ix_case_operations_next_reconcile_at",
        "case_operations",
        ["next_reconcile_at"],
    )
    op.create_check_constraint(
        "ck_case_operation_status",
        "case_operations",
        "status IN ('recorded', 'pending', 'processing', 'accepted', 'in_progress', "
        "'completed', 'rejected', 'unknown', 'failed', 'cancelled')",
    )

    op.create_table(
        "outbox_events",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("session_id", sa.String(36), nullable=False),
        sa.Column("case_id", sa.String(36)),
        sa.Column("operation_id", sa.String(36)),
        sa.Column("event_type", sa.String(60), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("dedupe_key", sa.String(160), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("last_error", sa.String(100)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'processing', 'delivered', 'unknown', 'failed', 'cancelled')",
            name="ck_outbox_event_status",
        ),
        sa.ForeignKeyConstraint(["case_id"], ["service_cases.id"]),
        sa.ForeignKeyConstraint(["operation_id"], ["case_operations.id"]),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dedupe_key"),
    )
    op.create_index("ix_outbox_events_session_id", "outbox_events", ["session_id"])
    op.create_index("ix_outbox_events_case_id", "outbox_events", ["case_id"])
    op.create_index("ix_outbox_events_operation_id", "outbox_events", ["operation_id"])
    op.create_index(
        "ix_outbox_events_dispatch",
        "outbox_events",
        ["status", "next_attempt_at"],
    )

    op.create_table(
        "inbox_receipts",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("provider", sa.String(60), nullable=False),
        sa.Column("event_id", sa.String(120), nullable=False),
        sa.Column("body_sha256", sa.String(64), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("signature_valid", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("error", sa.String(100)),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "status IN ('received', 'processed', 'ignored', 'rejected')",
            name="ck_inbox_receipt_status",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "provider",
            "event_id",
            name="uq_inbox_receipt_provider_event",
        ),
    )

    for name, column in (
        ("source_session_id", sa.Column("source_session_id", sa.String(36))),
        ("source_work_item_id", sa.Column("source_work_item_id", sa.String(36))),
        ("resolution_code", sa.Column("resolution_code", sa.String(60))),
        (
            "permission_class",
            sa.Column(
                "permission_class",
                sa.String(30),
                nullable=False,
                server_default="internal_candidate",
            ),
        ),
        (
            "rights",
            sa.Column("rights", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        ),
        (
            "redaction",
            sa.Column(
                "redaction", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")
            ),
        ),
        (
            "evaluation",
            sa.Column(
                "evaluation", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")
            ),
        ),
        ("created_by", sa.Column("created_by", sa.String(36))),
        ("submitted_by", sa.Column("submitted_by", sa.String(36))),
        ("reviewed_by", sa.Column("reviewed_by", sa.String(36))),
        ("evaluated_by", sa.Column("evaluated_by", sa.String(36))),
        ("published_by", sa.Column("published_by", sa.String(36))),
        ("submitted_at", sa.Column("submitted_at", sa.DateTime(timezone=True))),
        ("reviewed_at", sa.Column("reviewed_at", sa.DateTime(timezone=True))),
        ("evaluated_at", sa.Column("evaluated_at", sa.DateTime(timezone=True))),
        ("published_at", sa.Column("published_at", sa.DateTime(timezone=True))),
        ("publication_version", sa.Column("publication_version", sa.Integer())),
    ):
        del name
        op.add_column("knowledge", column)
    op.create_foreign_key(
        "fk_knowledge_source_session_id",
        "knowledge",
        "sessions",
        ["source_session_id"],
        ["id"],
    )
    op.create_foreign_key(
        "fk_knowledge_source_work_item_id",
        "knowledge",
        "staff_work_items",
        ["source_work_item_id"],
        ["id"],
    )
    for column in ("created_by", "submitted_by", "reviewed_by", "evaluated_by", "published_by"):
        op.create_foreign_key(
            f"fk_knowledge_{column}",
            "knowledge",
            "users",
            [column],
            ["id"],
        )
    op.create_index("ix_knowledge_source_session_id", "knowledge", ["source_session_id"])
    op.create_index("ix_knowledge_source_work_item_id", "knowledge", ["source_work_item_id"])
    op.create_check_constraint(
        "ck_knowledge_state",
        "knowledge",
        "state IN ('draft', 'submitted', 'review', 'checked', 'published', "
        "'rejected', 'rolled_back')",
    )

    op.create_table(
        "knowledge_publications",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("manifest_sha256", sa.String(64), nullable=False),
        sa.Column("knowledge_ids", sa.JSON(), nullable=False),
        sa.Column("document_ids", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("created_by", sa.String(36), nullable=False),
        sa.Column("rolled_back_by", sa.String(36)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("rolled_back_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "status IN ('active', 'rolled_back')",
            name="ck_knowledge_publication_status",
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["rolled_back_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("manifest_sha256"),
        sa.UniqueConstraint("version"),
    )


def downgrade() -> None:
    op.drop_table("knowledge_publications")
    op.drop_constraint("ck_knowledge_state", "knowledge", type_="check")
    op.drop_index("ix_knowledge_source_work_item_id", table_name="knowledge")
    op.drop_index("ix_knowledge_source_session_id", table_name="knowledge")
    for name in (
        "fk_knowledge_published_by",
        "fk_knowledge_evaluated_by",
        "fk_knowledge_reviewed_by",
        "fk_knowledge_submitted_by",
        "fk_knowledge_created_by",
        "fk_knowledge_source_work_item_id",
        "fk_knowledge_source_session_id",
    ):
        op.drop_constraint(name, "knowledge", type_="foreignkey")
    for column in (
        "publication_version",
        "published_at",
        "evaluated_at",
        "reviewed_at",
        "submitted_at",
        "published_by",
        "evaluated_by",
        "reviewed_by",
        "submitted_by",
        "created_by",
        "evaluation",
        "redaction",
        "rights",
        "permission_class",
        "resolution_code",
        "source_work_item_id",
        "source_session_id",
    ):
        op.drop_column("knowledge", column)
    op.drop_table("inbox_receipts")
    op.drop_table("outbox_events")
    op.drop_constraint("ck_case_operation_status", "case_operations", type_="check")
    op.drop_index("ix_case_operations_next_reconcile_at", table_name="case_operations")
    op.drop_index("ix_case_operations_external_ref", table_name="case_operations")
    op.drop_constraint(
        "uq_case_operations_idempotency_key",
        "case_operations",
        type_="unique",
    )
    for column in (
        "updated_at",
        "last_error",
        "next_reconcile_at",
        "attempt_count",
        "external_ref",
        "idempotency_key",
        "version",
    ):
        op.drop_column("case_operations", column)

"""human work SLA and internal drafts

Revision ID: 5f3a8d2c1b70
Revises: c5e7a9b1d230
Create Date: 2026-10-17 08:20:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5f3a8d2c1b70"
down_revision: str | Sequence[str] | None = "c5e7a9b1d230"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "handoff_packages",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("reason_code", sa.String(length=60), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("facts_confirmed", sa.JSON(), nullable=False),
        sa.Column("facts_inferred", sa.JSON(), nullable=False),
        sa.Column("facts_missing", sa.JSON(), nullable=False),
        sa.Column("facts_conflicting", sa.JSON(), nullable=False),
        sa.Column("attachment_refs", sa.JSON(), nullable=False),
        sa.Column("completed_steps", sa.JSON(), nullable=False),
        sa.Column("diagnostic_hypotheses", sa.JSON(), nullable=False),
        sa.Column("pending_tasks", sa.JSON(), nullable=False),
        sa.Column("business_states", sa.JSON(), nullable=False),
        sa.Column("failed_delegations", sa.JSON(), nullable=False),
        sa.Column("recommended_next_actions", sa.JSON(), nullable=False),
        sa.Column("evidence_version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("priority >= 0", name="ck_handoff_package_priority_nonnegative"),
        sa.CheckConstraint("version > 0", name="ck_handoff_package_version_positive"),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "session_id",
            "version",
            name="uq_handoff_package_session_version",
        ),
    )
    op.create_index(
        op.f("ix_handoff_packages_session_id"),
        "handoff_packages",
        ["session_id"],
        unique=False,
    )
    op.create_table(
        "staff_work_items",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("queue_id", sa.String(length=60), nullable=False),
        sa.Column("owner_id", sa.String(length=36), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_response_due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolution_due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("first_responded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("escalation_level", sa.Integer(), nullable=False),
        sa.Column("handoff_package_id", sa.String(length=36), nullable=False),
        sa.Column("resolution_code", sa.String(length=60), nullable=True),
        sa.Column("resolution_summary", sa.Text(), nullable=False),
        sa.Column("resolution_evidence_refs", sa.JSON(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "escalation_level >= 0",
            name="ck_staff_work_item_escalation_nonnegative",
        ),
        sa.CheckConstraint(
            "priority >= 0",
            name="ck_staff_work_item_priority_nonnegative",
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'active', 'resolved', 'cancelled')",
            name="ck_staff_work_item_status",
        ),
        sa.CheckConstraint("version > 0", name="ck_staff_work_item_version_positive"),
        sa.ForeignKeyConstraint(["handoff_package_id"], ["handoff_packages.id"]),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_staff_work_items_session_id"),
        "staff_work_items",
        ["session_id"],
        unique=False,
    )
    op.create_index(
        "uq_staff_work_items_active_session",
        "staff_work_items",
        ["session_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'active')"),
    )
    op.create_index(
        "ix_staff_work_items_first_response_due",
        "staff_work_items",
        ["status", "first_response_due_at"],
        unique=False,
    )
    op.create_index(
        "ix_staff_work_items_lease_due",
        "staff_work_items",
        ["status", "lease_until"],
        unique=False,
    )
    op.create_index(
        "ix_staff_work_items_queue_status_priority",
        "staff_work_items",
        ["queue_id", "status", "priority"],
        unique=False,
    )
    op.create_index(
        "ix_staff_work_items_resolution_due",
        "staff_work_items",
        ["status", "resolution_due_at"],
        unique=False,
    )
    op.create_table(
        "internal_drafts",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("work_item_id", sa.String(length=36), nullable=False),
        sa.Column("handoff_package_id", sa.String(length=36), nullable=False),
        sa.Column("evidence_version", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("created_by", sa.String(length=60), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('draft', 'sent', 'superseded')",
            name="ck_internal_draft_status",
        ),
        sa.CheckConstraint("version > 0", name="ck_internal_draft_version_positive"),
        sa.ForeignKeyConstraint(["handoff_package_id"], ["handoff_packages.id"]),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.id"]),
        sa.ForeignKeyConstraint(["work_item_id"], ["staff_work_items.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_internal_drafts_session_id"),
        "internal_drafts",
        ["session_id"],
        unique=False,
    )
    op.create_index(
        "ix_internal_drafts_work_item_status",
        "internal_drafts",
        ["work_item_id", "status"],
        unique=False,
    )
    op.execute(
        sa.text(
            """
            INSERT INTO handoff_packages (
                id, session_id, version, reason_code, reason, priority,
                facts_confirmed, facts_inferred, facts_missing, facts_conflicting,
                attachment_refs, completed_steps, diagnostic_hypotheses,
                pending_tasks, business_states, failed_delegations,
                recommended_next_actions, evidence_version, created_at
            )
            SELECT
                'legacy-' || substr(md5(s.id), 1, 29),
                s.id,
                1,
                'legacy_handoff',
                COALESCE(
                    NULLIF(s.agent_state::jsonb ->> 'handoff_reason', ''),
                    '升级前已存在的人工交接'
                ),
                COALESCE(
                    NULLIF(
                        s.agent_state::jsonb
                            #>> '{active_handoff_package,priority}',
                        ''
                    )::integer,
                    20
                ),
                COALESCE(
                    s.agent_state::jsonb
                        #> '{active_handoff_package,facts,confirmed}',
                    '[]'::jsonb
                ),
                COALESCE(
                    s.agent_state::jsonb
                        #> '{active_handoff_package,facts,inferred}',
                    '[]'::jsonb
                ),
                COALESCE(
                    s.agent_state::jsonb
                        #> '{active_handoff_package,facts,missing}',
                    '[]'::jsonb
                ),
                COALESCE(
                    s.agent_state::jsonb
                        #> '{active_handoff_package,facts,conflict}',
                    '[]'::jsonb
                ),
                COALESCE(
                    s.agent_state::jsonb
                        #> '{active_handoff_package,attachment_refs}',
                    '[]'::jsonb
                ),
                '[]'::jsonb,
                COALESCE(
                    s.agent_state::jsonb -> 'diagnostic_hypotheses',
                    '[]'::jsonb
                ),
                COALESCE(
                    s.agent_state::jsonb
                        #> '{active_handoff_package,pending_tasks}',
                    '[]'::jsonb
                ),
                COALESCE(
                    s.agent_state::jsonb
                        #> '{active_handoff_package,business_states}',
                    '[]'::jsonb
                ),
                '[]'::jsonb,
                '[]'::jsonb,
                s.evidence_version,
                s.updated_at
            FROM sessions AS s
            WHERE s.handoff IS TRUE AND s.status <> 'closed'
            """
        )
    )
    op.execute(
        sa.text(
            """
            INSERT INTO staff_work_items (
                id, session_id, queue_id, owner_id, status, priority,
                lease_until, first_response_due_at, resolution_due_at,
                first_responded_at, escalation_level, handoff_package_id,
                resolution_code, resolution_summary, resolution_evidence_refs,
                version, created_at, updated_at
            )
            SELECT
                'work-' || substr(md5(s.id), 1, 31),
                s.id,
                'support',
                CASE
                    WHEN s.assignee IS NOT NULL
                         AND s.lease_until > CURRENT_TIMESTAMP
                    THEN s.assignee
                    ELSE NULL
                END,
                CASE
                    WHEN s.assignee IS NOT NULL
                         AND s.lease_until > CURRENT_TIMESTAMP
                    THEN 'active'
                    ELSE 'queued'
                END,
                p.priority,
                CASE
                    WHEN s.lease_until > CURRENT_TIMESTAMP THEN s.lease_until
                    ELSE NULL
                END,
                COALESCE(
                    NULLIF(
                        s.agent_state::jsonb
                            #>> '{handoff_sla,first_response_due_at}',
                        ''
                    )::timestamptz,
                    s.updated_at + interval '15 minutes'
                ),
                COALESCE(
                    NULLIF(
                        s.agent_state::jsonb
                            #>> '{handoff_sla,resolution_due_at}',
                        ''
                    )::timestamptz,
                    s.updated_at + interval '4 hours'
                ),
                NULLIF(
                    s.agent_state::jsonb
                        #>> '{handoff_sla,first_responded_at}',
                    ''
                )::timestamptz,
                COALESCE(
                    NULLIF(
                        s.agent_state::jsonb
                            #>> '{handoff_sla,escalation_level}',
                        ''
                    )::integer,
                    0
                ),
                p.id,
                NULL,
                '',
                '[]'::jsonb,
                1,
                s.updated_at,
                s.updated_at
            FROM sessions AS s
            JOIN handoff_packages AS p ON p.session_id = s.id
            WHERE s.handoff IS TRUE AND s.status <> 'closed'
            """
        )
    )


def downgrade() -> None:
    op.drop_index("ix_internal_drafts_work_item_status", table_name="internal_drafts")
    op.drop_index(op.f("ix_internal_drafts_session_id"), table_name="internal_drafts")
    op.drop_table("internal_drafts")
    op.drop_index("ix_staff_work_items_resolution_due", table_name="staff_work_items")
    op.drop_index("ix_staff_work_items_queue_status_priority", table_name="staff_work_items")
    op.drop_index("ix_staff_work_items_lease_due", table_name="staff_work_items")
    op.drop_index("ix_staff_work_items_first_response_due", table_name="staff_work_items")
    op.drop_index("uq_staff_work_items_active_session", table_name="staff_work_items")
    op.drop_index(op.f("ix_staff_work_items_session_id"), table_name="staff_work_items")
    op.drop_table("staff_work_items")
    op.drop_index(op.f("ix_handoff_packages_session_id"), table_name="handoff_packages")
    op.drop_table("handoff_packages")

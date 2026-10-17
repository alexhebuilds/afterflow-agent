"""merge M0-M4 migration heads

Revision ID: b7e4c9a1d260
Revises: 41d6f8a2c930, 4d8f2c7a91e0, 8a6d4c2e9f10, e31b4c7d9a20
Create Date: 2026-10-17 11:30:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "b7e4c9a1d260"
down_revision: str | Sequence[str] | None = (
    "41d6f8a2c930",
    "4d8f2c7a91e0",
    "8a6d4c2e9f10",
    "e31b4c7d9a20",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INTEGRATED_STATUSES = (
    "'recorded', 'pending', 'processing', 'accepted', 'in_progress', "
    "'completed', 'rejected', 'cancelled', 'running', 'succeeded', 'failed', "
    "'unknown', 'compensating', 'compensated', 'manual_review'"
)


def upgrade() -> None:
    op.drop_constraint(
        "ck_sessions_automation_outcome",
        "sessions",
        type_="check",
    )
    op.create_check_constraint(
        "ck_sessions_automation_outcome",
        "sessions",
        "automation_outcome IS NULL OR automation_outcome IN "
        "('resolved', 'case_submitted', 'seller_referred', 'escalated', "
        "'externally_verified', 'externally_rejected', 'externally_accepted')",
    )
    op.drop_constraint(
        "ck_sessions_handoff_status",
        "sessions",
        type_="check",
    )
    op.create_check_constraint(
        "ck_sessions_handoff_status",
        "sessions",
        "handoff_status IN "
        "('none', 'requested', 'queued', 'accepted', 'released', 'cancelled', 'completed')",
    )
    op.drop_constraint(
        "ck_service_cases_status",
        "service_cases",
        type_="check",
    )
    op.create_check_constraint(
        "ck_service_cases_status",
        "service_cases",
        "status IN ('draft', 'awaiting_approval', 'awaiting_user_confirmation', "
        "'recorded', 'human_reviewing', 'submitting', 'accepted', 'in_progress', "
        "'completed', 'rejected', 'cancelled', 'manual_review', 'unknown')",
    )
    op.execute(
        "ALTER TABLE case_operations "
        "DROP CONSTRAINT IF EXISTS ck_case_operation_status"
    )
    op.execute(
        "ALTER TABLE case_operations "
        "DROP CONSTRAINT IF EXISTS ck_case_operations_status"
    )
    op.create_check_constraint(
        "ck_case_operations_status",
        "case_operations",
        f"status IN ({_INTEGRATED_STATUSES})",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_service_cases_status",
        "service_cases",
        type_="check",
    )
    op.create_check_constraint(
        "ck_service_cases_status",
        "service_cases",
        "status IN ('draft', 'awaiting_approval', 'awaiting_user_confirmation', "
        "'recorded', 'human_reviewing', 'submitting', 'accepted', 'in_progress', "
        "'completed', 'rejected', 'cancelled', 'manual_review')",
    )
    op.drop_constraint(
        "ck_sessions_handoff_status",
        "sessions",
        type_="check",
    )
    op.create_check_constraint(
        "ck_sessions_handoff_status",
        "sessions",
        "handoff_status IN "
        "('none', 'requested', 'queued', 'accepted', 'released', 'cancelled')",
    )
    op.drop_constraint(
        "ck_sessions_automation_outcome",
        "sessions",
        type_="check",
    )
    op.create_check_constraint(
        "ck_sessions_automation_outcome",
        "sessions",
        "automation_outcome IS NULL OR automation_outcome IN "
        "('resolved', 'case_submitted', 'seller_referred', 'escalated')",
    )
    op.drop_constraint(
        "ck_case_operations_status",
        "case_operations",
        type_="check",
    )
    op.create_check_constraint(
        "ck_case_operations_status",
        "case_operations",
        "status IN ('pending', 'running', 'succeeded', 'failed', 'unknown', "
        "'compensating', 'compensated', 'manual_review')",
    )
    op.create_check_constraint(
        "ck_case_operation_status",
        "case_operations",
        "status IN ('recorded', 'pending', 'processing', 'accepted', 'in_progress', "
        "'completed', 'rejected', 'unknown', 'failed', 'cancelled')",
    )

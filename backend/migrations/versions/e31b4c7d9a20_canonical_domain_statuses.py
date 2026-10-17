"""canonical domain statuses

Revision ID: e31b4c7d9a20
Revises: c5e7a9b1d230
Create Date: 2026-10-17 04:30:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "e31b4c7d9a20"
down_revision: str | Sequence[str] | None = "c5e7a9b1d230"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE service_tasks
        SET state = jsonb_set(
                COALESCE(state::jsonb, '{}'::jsonb),
                '{phase}',
                to_jsonb(status::text),
                true
            )::json,
            status = CASE status
                WHEN 'awaiting_confirmation' THEN 'pending'
                WHEN 'waiting_external' THEN 'in_progress'
                ELSE status
            END
        WHERE status IN ('awaiting_confirmation', 'waiting_external')
        """
    )
    op.execute(
        """
        UPDATE sessions
        SET automation_outcome = CASE
            WHEN automation_outcome IN (
                'sandbox_accepted',
                'sandbox_in_progress',
                'sandbox_fulfilled',
                'sandbox_rejected',
                'externally_accepted',
                'externally_verified'
            ) THEN 'case_submitted'
            ELSE automation_outcome
        END,
        handoff_status = CASE
            WHEN handoff_status = 'completed' THEN 'released'
            ELSE handoff_status
        END
        """
    )
    op.execute(
        """
        UPDATE case_operations
        SET status = CASE status
            WHEN 'in_progress' THEN 'running'
            WHEN 'recorded' THEN 'succeeded'
            WHEN 'accepted' THEN 'succeeded'
            WHEN 'completed' THEN 'succeeded'
            WHEN 'rejected' THEN 'succeeded'
            WHEN 'cancelled' THEN 'succeeded'
            ELSE status
        END
        """
    )

    op.create_check_constraint(
        "ck_sessions_status",
        "sessions",
        "status IN ('open', 'waiting_user', 'waiting_human', "
        "'waiting_external', 'in_progress', 'closed')",
    )
    op.create_check_constraint(
        "ck_sessions_automation_outcome",
        "sessions",
        "automation_outcome IS NULL OR automation_outcome IN "
        "('resolved', 'case_submitted', 'seller_referred', 'escalated')",
    )
    op.create_check_constraint(
        "ck_sessions_handoff_status",
        "sessions",
        "handoff_status IN "
        "('none', 'requested', 'queued', 'accepted', 'released', 'cancelled')",
    )
    op.create_check_constraint(
        "ck_sessions_conversation_status",
        "sessions",
        "conversation_status IN "
        "('open', 'waiting_user', 'waiting_human', 'waiting_external', 'closed')",
    )
    op.create_check_constraint(
        "ck_service_tasks_status",
        "service_tasks",
        "status IN ('pending', 'blocked', 'in_progress', "
        "'completed', 'rejected', 'cancelled')",
    )
    op.create_check_constraint(
        "ck_case_proposals_approval_status",
        "case_proposals",
        "approval_status IN ('not_required', 'pending', 'approved', 'rejected', 'expired')",
    )
    op.create_check_constraint(
        "ck_service_cases_status",
        "service_cases",
        "status IN ('draft', 'awaiting_approval', 'awaiting_user_confirmation', "
        "'recorded', 'human_reviewing', 'submitting', 'accepted', 'in_progress', "
        "'completed', 'rejected', 'cancelled', 'manual_review')",
    )
    op.create_check_constraint(
        "ck_case_operations_status",
        "case_operations",
        "status IN ('pending', 'running', 'succeeded', 'failed', 'unknown', "
        "'compensating', 'compensated', 'manual_review')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_case_operations_status",
        "case_operations",
        type_="check",
    )
    op.drop_constraint("ck_service_cases_status", "service_cases", type_="check")
    op.drop_constraint(
        "ck_case_proposals_approval_status",
        "case_proposals",
        type_="check",
    )
    op.drop_constraint("ck_service_tasks_status", "service_tasks", type_="check")
    op.drop_constraint(
        "ck_sessions_conversation_status",
        "sessions",
        type_="check",
    )
    op.drop_constraint("ck_sessions_handoff_status", "sessions", type_="check")
    op.drop_constraint(
        "ck_sessions_automation_outcome",
        "sessions",
        type_="check",
    )
    op.drop_constraint("ck_sessions_status", "sessions", type_="check")
    op.execute(
        """
        UPDATE service_tasks
        SET status = CASE state->>'phase'
            WHEN 'awaiting_confirmation' THEN 'awaiting_confirmation'
            WHEN 'waiting_external' THEN 'waiting_external'
            ELSE status
        END
        WHERE (status = 'pending' AND state->>'phase' = 'awaiting_confirmation')
           OR (status = 'in_progress' AND state->>'phase' = 'waiting_external')
        """
    )

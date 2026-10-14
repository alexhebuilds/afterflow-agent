"""agent reliability governance and audit

Revision ID: 9c2b7a1d4e60
Revises: 76f7fad35983
Create Date: 2026-10-13 16:20:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "9c2b7a1d4e60"
down_revision: str | Sequence[str] | None = "76f7fad35983"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "service_evidence",
        sa.Column("confidence_bps", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "service_evidence",
        sa.Column(
            "confidence_method",
            sa.String(length=40),
            nullable=False,
            server_default="unscored",
        ),
    )
    op.add_column(
        "agent_run_attempts",
        sa.Column(
            "recovery",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'{}'::json"),
        ),
    )
    op.add_column(
        "agent_run_attempts",
        sa.Column("error_code", sa.String(length=80), nullable=True),
    )
    op.add_column(
        "published_sops",
        sa.Column(
            "countries",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'[]'::json"),
        ),
    )
    op.add_column(
        "published_sops",
        sa.Column(
            "channels",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'[]'::json"),
        ),
    )
    op.add_column(
        "published_sops",
        sa.Column(
            "effective_from",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.add_column(
        "published_sops",
        sa.Column("effective_to", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "published_sops",
        sa.Column("reviewed_by", sa.String(length=36), nullable=True),
    )
    op.add_column(
        "published_sops",
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_published_sops_reviewed_by_users",
        "published_sops",
        "users",
        ["reviewed_by"],
        ["id"],
    )
    op.execute("UPDATE published_sops SET published_at = effective_from WHERE state = 'published'")

    op.create_table(
        "rule_packages",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("version", sa.String(length=40), nullable=False),
        sa.Column("products", sa.JSON(), nullable=False),
        sa.Column("countries", sa.JSON(), nullable=False),
        sa.Column("channels", sa.JSON(), nullable=False),
        sa.Column("rules", sa.JSON(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("state", sa.String(length=20), nullable=False),
        sa.Column("effective_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("effective_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.String(length=36), nullable=False),
        sa.Column("reviewed_by", sa.String(length=36), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["reviewed_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name", "version", name="uq_rule_package_name_version"),
    )
    op.create_table(
        "agent_node_executions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("attempt_id", sa.String(length=36), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("node", sa.String(length=80), nullable=False),
        sa.Column("stage", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("state_ref", sa.JSON(), nullable=False),
        sa.Column("state_sha256", sa.String(length=64), nullable=False),
        sa.Column("error_code", sa.String(length=80), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["attempt_id"], ["agent_run_attempts.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "attempt_id",
            "sequence",
            name="uq_node_execution_sequence",
        ),
    )
    op.create_index(
        op.f("ix_agent_node_executions_attempt_id"),
        "agent_node_executions",
        ["attempt_id"],
        unique=False,
    )
    op.create_table(
        "tool_runs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("attempt_id", sa.String(length=36), nullable=True),
        sa.Column("delegation_id", sa.String(length=36), nullable=True),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("case_id", sa.String(length=36), nullable=True),
        sa.Column("tool_id", sa.String(length=80), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("input_hash", sa.String(length=64), nullable=False),
        sa.Column("input_summary", sa.JSON(), nullable=False),
        sa.Column("output_hash", sa.String(length=64), nullable=False),
        sa.Column("output_payload", sa.JSON(), nullable=False),
        sa.Column("error_code", sa.String(length=80), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["attempt_id"], ["agent_run_attempts.id"]),
        sa.ForeignKeyConstraint(["delegation_id"], ["agent_delegations.id"]),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key"),
    )
    for column in ("attempt_id", "delegation_id", "session_id", "case_id", "tool_id"):
        op.create_index(
            op.f(f"ix_tool_runs_{column}"),
            "tool_runs",
            [column],
            unique=False,
        )
    op.create_table(
        "gate_decisions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("task_id", sa.String(length=36), nullable=True),
        sa.Column("risk", sa.String(length=30), nullable=False),
        sa.Column("score_bps", sa.Integer(), nullable=False),
        sa.Column("threshold_bps", sa.Integer(), nullable=False),
        sa.Column("decision", sa.String(length=30), nullable=False),
        sa.Column("reason_codes", sa.JSON(), nullable=False),
        sa.Column("evidence_refs", sa.JSON(), nullable=False),
        sa.Column("calibration_version", sa.String(length=60), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.id"]),
        sa.ForeignKeyConstraint(["task_id"], ["service_tasks.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_gate_decisions_session_id"),
        "gate_decisions",
        ["session_id"],
        unique=False,
    )
    op.create_table(
        "rule_runs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("task_id", sa.String(length=36), nullable=False),
        sa.Column("rule_package_id", sa.String(length=36), nullable=True),
        sa.Column("policy_version", sa.String(length=80), nullable=False),
        sa.Column("input_hash", sa.String(length=64), nullable=False),
        sa.Column("output", sa.JSON(), nullable=False),
        sa.Column("output_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.id"]),
        sa.ForeignKeyConstraint(["task_id"], ["service_tasks.id"]),
        sa.ForeignKeyConstraint(["rule_package_id"], ["rule_packages.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_rule_runs_session_id"),
        "rule_runs",
        ["session_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_rule_runs_task_id"),
        "rule_runs",
        ["task_id"],
        unique=False,
    )
    op.create_table(
        "decision_events",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("run_id", sa.String(length=36), nullable=True),
        sa.Column("attempt_id", sa.String(length=36), nullable=True),
        sa.Column("delegation_id", sa.String(length=36), nullable=True),
        sa.Column("event_type", sa.String(length=60), nullable=False),
        sa.Column("actor", sa.String(length=60), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("payload_sha256", sa.String(length=64), nullable=False),
        sa.Column("previous_hash", sa.String(length=64), nullable=False),
        sa.Column("event_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("event_hash"),
    )
    for column in ("session_id", "run_id", "attempt_id", "event_type"):
        op.create_index(
            op.f(f"ix_decision_events_{column}"),
            "decision_events",
            [column],
            unique=False,
        )

    for table, columns in {
        "service_evidence": ["confidence_bps", "confidence_method"],
        "agent_run_attempts": ["recovery"],
        "published_sops": ["countries", "channels", "effective_from"],
    }.items():
        for column in columns:
            op.alter_column(table, column, server_default=None)


def downgrade() -> None:
    for column in ("event_type", "attempt_id", "run_id", "session_id"):
        op.drop_index(op.f(f"ix_decision_events_{column}"), table_name="decision_events")
    op.drop_table("decision_events")
    op.drop_index(op.f("ix_rule_runs_task_id"), table_name="rule_runs")
    op.drop_index(op.f("ix_rule_runs_session_id"), table_name="rule_runs")
    op.drop_table("rule_runs")
    op.drop_index(op.f("ix_gate_decisions_session_id"), table_name="gate_decisions")
    op.drop_table("gate_decisions")
    for column in ("tool_id", "case_id", "session_id", "delegation_id", "attempt_id"):
        op.drop_index(op.f(f"ix_tool_runs_{column}"), table_name="tool_runs")
    op.drop_table("tool_runs")
    op.drop_index(
        op.f("ix_agent_node_executions_attempt_id"),
        table_name="agent_node_executions",
    )
    op.drop_table("agent_node_executions")
    op.drop_table("rule_packages")
    op.drop_constraint(
        "fk_published_sops_reviewed_by_users",
        "published_sops",
        type_="foreignkey",
    )
    for column in (
        "published_at",
        "reviewed_by",
        "effective_to",
        "effective_from",
        "channels",
        "countries",
    ):
        op.drop_column("published_sops", column)
    op.drop_column("agent_run_attempts", "error_code")
    op.drop_column("agent_run_attempts", "recovery")
    op.drop_column("service_evidence", "confidence_method")
    op.drop_column("service_evidence", "confidence_bps")

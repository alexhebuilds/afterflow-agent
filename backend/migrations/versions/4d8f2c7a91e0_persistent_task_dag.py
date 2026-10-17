"""persistent task DAG

Revision ID: 4d8f2c7a91e0
Revises: c5e7a9b1d230
Create Date: 2026-10-17 08:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "4d8f2c7a91e0"
down_revision: str | Sequence[str] | None = "c5e7a9b1d230"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("service_tasks", sa.Column("request_item_id", sa.String(64)))
    op.add_column(
        "service_tasks",
        sa.Column(
            "identity_status",
            sa.String(30),
            nullable=False,
            server_default="legacy_unresolved",
        ),
    )
    op.add_column("service_tasks", sa.Column("product_id", sa.String(160)))
    op.add_column("service_tasks", sa.Column("order_ref", sa.String(120)))
    op.add_column("service_tasks", sa.Column("order_line_id", sa.String(120)))
    op.add_column("service_tasks", sa.Column("source_message_id", sa.String(36)))
    op.add_column(
        "service_tasks",
        sa.Column("plan_version", sa.Integer(), nullable=False, server_default="1"),
    )
    op.add_column("service_tasks", sa.Column("mutex_group", sa.String(80)))
    op.add_column("service_tasks", sa.Column("outcome_code", sa.String(80)))
    op.add_column(
        "service_tasks",
        sa.Column("evidence_version", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "service_tasks",
        sa.Column("invalidated_at", sa.DateTime(timezone=True)),
    )
    op.add_column("service_tasks", sa.Column("invalidated_reason", sa.String(120)))
    op.create_foreign_key(
        "fk_service_tasks_source_message_id",
        "service_tasks",
        "messages",
        ["source_message_id"],
        ["id"],
    )

    # Only copy identities that already exist in durable state. For duplicate
    # legacy rows, keep every row readable but leave identity unresolved.
    op.execute(
        """
        WITH ranked AS (
            SELECT id,
                   session_id,
                   left(state ->> 'request_item_id', 64) AS request_item_id,
                   count(*) OVER (
                       PARTITION BY session_id, state ->> 'request_item_id'
                   ) AS duplicate_count
            FROM service_tasks
            WHERE origin = 'agent'
              AND nullif(state ->> 'request_item_id', '') IS NOT NULL
        )
        UPDATE service_tasks AS task
        SET request_item_id = ranked.request_item_id,
            identity_status = 'resolved',
            mutex_group = nullif(task.state ->> 'mutex_group', '')
        FROM ranked
        WHERE task.id = ranked.id
          AND ranked.duplicate_count = 1
        """
    )
    op.create_unique_constraint(
        "uq_service_task_request_item",
        "service_tasks",
        ["session_id", "request_item_id"],
    )
    op.create_index(
        "ix_service_tasks_session_status_plan",
        "service_tasks",
        ["session_id", "status", "plan_version"],
    )

    op.create_table(
        "task_dependencies",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("session_id", sa.String(36), nullable=False),
        sa.Column("task_id", sa.String(36), nullable=False),
        sa.Column("depends_on_task_id", sa.String(36), nullable=False),
        sa.Column(
            "dependency_type",
            sa.String(30),
            nullable=False,
            server_default="hard",
        ),
        sa.Column(
            "required_outcomes",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("""'["completed"]'::json"""),
        ),
        sa.Column("created_plan_version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "task_id <> depends_on_task_id",
            name="ck_task_dependency_not_self",
        ),
        sa.ForeignKeyConstraint(
            ["depends_on_task_id"],
            ["service_tasks.id"],
            name="fk_task_dependencies_predecessor",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["sessions.id"],
            name="fk_task_dependencies_session",
        ),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["service_tasks.id"],
            name="fk_task_dependencies_task",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "task_id",
            "depends_on_task_id",
            name="uq_task_dependency_edge",
        ),
    )
    op.create_index(
        "ix_task_dependencies_session_task",
        "task_dependencies",
        ["session_id", "task_id"],
    )
    op.create_index(
        "ix_task_dependencies_session_predecessor",
        "task_dependencies",
        ["session_id", "depends_on_task_id"],
    )

    for column in ("identity_status", "plan_version", "evidence_version"):
        op.alter_column("service_tasks", column, server_default=None)
    for column in ("dependency_type", "required_outcomes"):
        op.alter_column("task_dependencies", column, server_default=None)


def downgrade() -> None:
    op.drop_index(
        "ix_task_dependencies_session_predecessor",
        table_name="task_dependencies",
    )
    op.drop_index(
        "ix_task_dependencies_session_task",
        table_name="task_dependencies",
    )
    op.drop_table("task_dependencies")
    op.drop_index(
        "ix_service_tasks_session_status_plan",
        table_name="service_tasks",
    )
    op.drop_constraint(
        "uq_service_task_request_item",
        "service_tasks",
        type_="unique",
    )
    op.drop_constraint(
        "fk_service_tasks_source_message_id",
        "service_tasks",
        type_="foreignkey",
    )
    for column in (
        "invalidated_reason",
        "invalidated_at",
        "evidence_version",
        "outcome_code",
        "mutex_group",
        "plan_version",
        "source_message_id",
        "order_line_id",
        "order_ref",
        "product_id",
        "identity_status",
        "request_item_id",
    ):
        op.drop_column("service_tasks", column)

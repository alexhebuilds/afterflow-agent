"""immutable decision audit records

Revision ID: a11d8f63c902
Revises: 9c2b7a1d4e60
Create Date: 2026-10-13 16:55:00

"""

from collections.abc import Sequence

from alembic import op

revision: str = "a11d8f63c902"
down_revision: str | Sequence[str] | None = "9c2b7a1d4e60"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION prevent_decision_audit_mutation()
        RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'decision audit records are append-only';
        END;
        $$ LANGUAGE plpgsql
        """
    )
    for table in ("decision_events", "gate_decisions", "rule_runs"):
        op.execute(
            f"""
            CREATE TRIGGER trg_{table}_append_only
            BEFORE UPDATE OR DELETE ON {table}
            FOR EACH ROW EXECUTE FUNCTION prevent_decision_audit_mutation()
            """
        )


def downgrade() -> None:
    for table in ("rule_runs", "gate_decisions", "decision_events"):
        op.execute(f"DROP TRIGGER trg_{table}_append_only ON {table}")
    op.execute("DROP FUNCTION prevent_decision_audit_mutation()")

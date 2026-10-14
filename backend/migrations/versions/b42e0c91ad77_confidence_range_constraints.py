"""confidence range constraints

Revision ID: b42e0c91ad77
Revises: a11d8f63c902
Create Date: 2026-10-13 17:10:00

"""

from collections.abc import Sequence

from alembic import op

revision: str = "b42e0c91ad77"
down_revision: str | Sequence[str] | None = "a11d8f63c902"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_check_constraint(
        "ck_service_evidence_confidence_bps",
        "service_evidence",
        "confidence_bps >= 0 AND confidence_bps <= 10000",
    )
    op.create_check_constraint(
        "ck_gate_decisions_score_bps",
        "gate_decisions",
        "score_bps >= 0 AND score_bps <= 10000",
    )
    op.create_check_constraint(
        "ck_gate_decisions_threshold_bps",
        "gate_decisions",
        "threshold_bps >= 0 AND threshold_bps <= 10000",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_gate_decisions_threshold_bps",
        "gate_decisions",
        type_="check",
    )
    op.drop_constraint(
        "ck_gate_decisions_score_bps",
        "gate_decisions",
        type_="check",
    )
    op.drop_constraint(
        "ck_service_evidence_confidence_bps",
        "service_evidence",
        type_="check",
    )

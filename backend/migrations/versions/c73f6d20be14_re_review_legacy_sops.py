"""re-review legacy sops

Revision ID: c73f6d20be14
Revises: b42e0c91ad77
Create Date: 2026-10-13 17:20:00

"""

from collections.abc import Sequence

from alembic import op

revision: str = "c73f6d20be14"
down_revision: str | Sequence[str] | None = "b42e0c91ad77"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE published_sops
        SET state = 'draft', published_at = NULL
        WHERE state = 'published' AND reviewed_by IS NULL
        """
    )


def downgrade() -> None:
    # Safety downgrade is intentionally data-preserving: legacy rows remain drafts.
    pass

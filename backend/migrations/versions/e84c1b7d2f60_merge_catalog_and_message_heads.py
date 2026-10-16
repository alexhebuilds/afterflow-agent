"""merge catalog snapshot and message attachment heads

Revision ID: e84c1b7d2f60
Revises: a3e2b9c08d11, d91a7c3e5f20
Create Date: 2026-10-16 13:40:00

"""

from collections.abc import Sequence

revision: str = "e84c1b7d2f60"
down_revision: str | Sequence[str] | None = (
    "a3e2b9c08d11",
    "d91a7c3e5f20",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass

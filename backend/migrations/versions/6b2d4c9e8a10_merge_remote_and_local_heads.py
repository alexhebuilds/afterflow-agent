"""Merge remote vector/care migrations with local query/voice migrations.

Revision ID: 6b2d4c9e8a10
Revises: 7e1c9a4d2b60, a7f3c2d84e91
Create Date: 2026-10-16
"""

from collections.abc import Sequence

revision: str = "6b2d4c9e8a10"
down_revision: str | Sequence[str] | None = ("7e1c9a4d2b60", "a7f3c2d84e91")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass

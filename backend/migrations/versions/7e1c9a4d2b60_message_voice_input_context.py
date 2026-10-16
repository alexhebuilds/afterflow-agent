"""message voice input context

Revision ID: 7e1c9a4d2b60
Revises: f2c4a91b7e30
Create Date: 2026-10-16 20:20:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "7e1c9a4d2b60"
down_revision: str | Sequence[str] | None = "f2c4a91b7e30"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "messages",
        sa.Column("input_context", sa.JSON(), nullable=False, server_default=sa.text("'{}'::json")),
    )
    op.alter_column("messages", "input_context", server_default=None)


def downgrade() -> None:
    op.drop_column("messages", "input_context")

"""bind attachments to messages

Revision ID: d91a7c3e5f20
Revises: c73f6d20be14
Create Date: 2026-10-15 16:10:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d91a7c3e5f20"
down_revision: str | Sequence[str] | None = "c73f6d20be14"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "messages",
        sa.Column(
            "attachment_refs",
            sa.JSON(),
            server_default=sa.text("'[]'::json"),
            nullable=False,
        ),
    )
    op.alter_column("messages", "attachment_refs", server_default=None)


def downgrade() -> None:
    op.drop_column("messages", "attachment_refs")

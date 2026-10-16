"""customer_preference_store

Revision ID: a7f3c2d84e91
Revises: 20c4f01752bb
Create Date: 2026-10-16 23:40:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'a7f3c2d84e91'
down_revision: str | Sequence[str] | None = '20c4f01752bb'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'customer_preferences',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('owner', sa.String(length=36), nullable=False),
        sa.Column('key', sa.String(length=30), nullable=False),
        sa.Column('value', sa.JSON(), nullable=False),
        sa.Column('source_ref', sa.String(length=36), nullable=True),
        sa.Column('consent_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('last_access_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('revoked', sa.Boolean(), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('owner', 'key', name='uq_customer_preference_owner_key'),
    )
    op.create_index(
        op.f('ix_customer_preferences_owner'), 'customer_preferences', ['owner'], unique=False
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(
        op.f('ix_customer_preferences_owner'), table_name='customer_preferences'
    )
    op.drop_table('customer_preferences')

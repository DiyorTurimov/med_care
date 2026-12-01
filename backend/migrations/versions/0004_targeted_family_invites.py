"""Bind family invitations to an optional Telegram user ID."""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("family_invites", sa.Column("telegram_id", sa.BigInteger(), nullable=True))


def downgrade() -> None:
    op.drop_column("family_invites", "telegram_id")

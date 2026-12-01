"""Add personal notification options and bounded private images."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "users",
        sa.Column(
            "notification_rules",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    for table in ("patients", "medications"):
        op.add_column(table, sa.Column("photo", sa.LargeBinary()))
    op.add_column(
        "schedules", sa.Column("repeat_count", sa.Integer(), nullable=False, server_default="1")
    )
    op.drop_constraint("ck_outbox_kind", "outbox", type_="check")
    op.create_check_constraint(
        "ck_outbox_kind", "outbox", "kind IN ('initial', 'repeat', 'repeat2', 'repeat3', 'family')"
    )


def downgrade():
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM outbox WHERE kind IN ('repeat2', 'repeat3')) THEN RAISE EXCEPTION 'Additional delivery records must be preserved'; END IF; END $$"
    )
    op.drop_constraint("ck_outbox_kind", "outbox", type_="check")
    op.create_check_constraint(
        "ck_outbox_kind", "outbox", "kind IN ('initial', 'repeat', 'family')"
    )
    op.drop_column("schedules", "repeat_count")
    for table in ("medications", "patients"):
        op.drop_column(table, "photo")
    op.drop_column("users", "notification_rules")

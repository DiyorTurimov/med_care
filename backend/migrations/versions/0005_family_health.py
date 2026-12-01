"""Add family roles, delivery rules and shared intake history."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("chat_id", sa.BigInteger()))
    op.execute(
        "UPDATE users SET chat_id = telegram_id WHERE EXISTS (SELECT 1 FROM outbox WHERE recipient_id = users.id AND status = 'sent')"
    )
    op.add_column("users", sa.Column("telegram_name", sa.String(120)))
    op.add_column("users", sa.Column("username", sa.String(64)))
    op.add_column(
        "users",
        sa.Column("timezone", sa.String(80), nullable=False, server_default="Asia/Tashkent"),
    )
    op.add_column(
        "users", sa.Column("theme", sa.String(10), nullable=False, server_default="system")
    )
    op.add_column("patients", sa.Column("avatar", sa.String(12)))
    op.add_column("patients", sa.Column("archived_at", sa.DateTime(timezone=True)))
    for table in ("family_invites", "family_grants"):
        op.add_column(
            table, sa.Column("role", sa.String(10), nullable=False, server_default="MEMBER")
        )
    op.add_column("family_grants", sa.Column("connected_at", sa.DateTime(timezone=True)))
    op.add_column(
        "family_grants",
        sa.Column(
            "rules", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
    )
    for name, size in (("dosage", 60), ("unit", 40), ("food", 120), ("comment", 300)):
        op.add_column("medications", sa.Column(name, sa.String(size)))
    op.add_column(
        "medications", sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true())
    )
    op.add_column("medications", sa.Column("archived_at", sa.DateTime(timezone=True)))
    op.add_column("schedules", sa.Column("starts_on", sa.Date()))
    op.add_column("schedules", sa.Column("ends_on", sa.Date()))
    op.add_column(
        "schedules", sa.Column("repeat_minutes", sa.Integer(), nullable=False, server_default="30")
    )
    op.add_column(
        "dose_events", sa.Column("status", sa.String(16), nullable=False, server_default="PENDING")
    )
    op.add_column("dose_events", sa.Column("confirmed_by", sa.Uuid(), sa.ForeignKey("users.id")))
    op.add_column("dose_events", sa.Column("actual_at", sa.DateTime(timezone=True)))
    op.add_column("dose_events", sa.Column("medication_name", sa.String(120)))
    op.add_column("dose_events", sa.Column("notification_details", sa.String(600)))
    op.add_column("dose_events", sa.Column("comment", sa.String(300)))
    op.execute("UPDATE dose_events SET status = 'TAKEN' WHERE taken_at IS NOT NULL")
    op.execute(
        "UPDATE dose_events SET status = 'NEEDS_REVIEW' WHERE taken_at IS NULL AND due_at < now() - interval '2 hours'"
    )
    for column in ("chat_id", "message_id"):
        op.add_column("outbox", sa.Column(column, sa.BigInteger()))
    op.add_column(
        "outbox",
        sa.Column("message_dirty", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade():
    for table, columns in {
        "outbox": ("message_dirty", "message_id", "chat_id"),
        "dose_events": (
            "comment",
            "notification_details",
            "medication_name",
            "actual_at",
            "confirmed_by",
            "status",
        ),
        "schedules": ("repeat_minutes", "ends_on", "starts_on"),
        "medications": ("archived_at", "active", "comment", "food", "unit", "dosage"),
        "family_grants": ("rules", "connected_at", "role"),
        "family_invites": ("role",),
        "patients": ("archived_at", "avatar"),
        "users": ("theme", "timezone", "username", "telegram_name", "chat_id"),
    }.items():
        for column in columns:
            op.drop_column(table, column)

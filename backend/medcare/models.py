from datetime import date, datetime, time
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    LargeBinary,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    telegram_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    private_notices: Mapped[bool] = mapped_column(default=True, server_default=text("true"))
    locale: Mapped[str] = mapped_column(String(8), default="ru")
    senior_mode: Mapped[bool] = mapped_column(default=False)
    chat_id: Mapped[int | None] = mapped_column(BigInteger)
    telegram_name: Mapped[str | None] = mapped_column(String(120))
    username: Mapped[str | None] = mapped_column(String(64))
    timezone: Mapped[str] = mapped_column(String(80), server_default="Asia/Tashkent")
    theme: Mapped[str] = mapped_column(String(10), server_default="system")
    notification_rules: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))


class Session(Base):
    __tablename__ = "sessions"

    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class TelegramProof(Base):
    __tablename__ = "telegram_proofs"

    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class BrowserProof(Base):
    __tablename__ = "browser_proofs"

    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class Patient(Base):
    __tablename__ = "patients"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    avatar: Mapped[str | None] = mapped_column(String(12))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    photo: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    sharing_allowed: Mapped[bool] = mapped_column(server_default=text("true"))


class FamilyInvite(Base):
    __tablename__ = "family_invites"

    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    patient_id: Mapped[UUID] = mapped_column(ForeignKey("patients.id"), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    notify: Mapped[bool] = mapped_column()
    telegram_id: Mapped[int | None] = mapped_column(BigInteger)
    role: Mapped[str] = mapped_column(String(10), server_default="MEMBER")


class FamilyGrant(Base):
    __tablename__ = "family_grants"

    patient_id: Mapped[UUID] = mapped_column(ForeignKey("patients.id"), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True, index=True)
    notify: Mapped[bool] = mapped_column()
    display_name: Mapped[str | None] = mapped_column(String(100))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    role: Mapped[str] = mapped_column(String(10), server_default="MEMBER")
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rules: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))


class ReminderRecipient(Base):
    __tablename__ = "reminder_recipients"

    patient_id: Mapped[UUID] = mapped_column(ForeignKey("patients.id"), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)


class Medication(Base):
    __tablename__ = "medications"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    patient_id: Mapped[UUID] = mapped_column(ForeignKey("patients.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    stock: Mapped[int | None] = mapped_column()
    dosage: Mapped[str | None] = mapped_column(String(60))
    unit: Mapped[str | None] = mapped_column(String(40))
    food: Mapped[str | None] = mapped_column(String(120))
    comment: Mapped[str | None] = mapped_column(String(300))
    recipient_days: Mapped[dict[str, int]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb")
    )
    active: Mapped[bool] = mapped_column(server_default=text("true"))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    photo: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    __table_args__ = (CheckConstraint("stock >= 0", name="ck_medications_stock"),)


class Prescription(Base):
    __tablename__ = "prescriptions"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    medication_id: Mapped[UUID] = mapped_column(ForeignKey("medications.id"), index=True)
    directions: Mapped[str] = mapped_column(String(300))


class Schedule(Base):
    __tablename__ = "schedules"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    prescription_id: Mapped[UUID] = mapped_column(ForeignKey("prescriptions.id"), index=True)
    local_time: Mapped[time] = mapped_column()
    timezone: Mapped[str] = mapped_column(String(80))
    days: Mapped[int] = mapped_column()
    next_due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    history_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    history_through: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    repeat: Mapped[bool] = mapped_column()
    starts_on: Mapped[date | None]
    ends_on: Mapped[date | None]
    repeat_minutes: Mapped[int] = mapped_column(server_default="30")
    repeat_count: Mapped[int] = mapped_column(server_default="1")
    active: Mapped[bool] = mapped_column(default=True, server_default=text("true"))
    __table_args__ = (
        CheckConstraint("days BETWEEN 1 AND 127", name="ck_schedules_days"),
        Index("ix_schedules_due_active", "next_due_at", postgresql_where=text("active")),
        Index(
            "ix_schedules_history_from",
            "history_from",
            postgresql_where=text("history_from IS NOT NULL"),
        ),
    )


class DoseEvent(Base):
    __tablename__ = "dose_events"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    schedule_id: Mapped[UUID] = mapped_column(ForeignKey("schedules.id"))
    patient_id: Mapped[UUID] = mapped_column(ForeignKey("patients.id"))
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    taken_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), server_default="PENDING")
    confirmed_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    actual_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    medication_name: Mapped[str | None] = mapped_column(String(120))
    notification_details: Mapped[str | None] = mapped_column(String(600))
    comment: Mapped[str | None] = mapped_column(String(300))
    __table_args__ = (
        UniqueConstraint("schedule_id", "due_at"),
        Index("ix_dose_events_patient_due", "patient_id", "due_at", "id"),
    )


class Outbox(Base):
    __tablename__ = "outbox"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    event_id: Mapped[UUID] = mapped_column(ForeignKey("dose_events.id"))
    recipient_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    kind: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(12), default="pending")
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(default=0)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    chat_id: Mapped[int | None] = mapped_column(BigInteger)
    message_id: Mapped[int | None] = mapped_column(BigInteger)
    message_dirty: Mapped[bool] = mapped_column(server_default=text("false"))
    __table_args__ = (
        UniqueConstraint("event_id", "recipient_id", "kind"),
        CheckConstraint(
            "kind IN ('initial', 'repeat', 'repeat2', 'repeat3', 'family')", name="ck_outbox_kind"
        ),
        CheckConstraint(
            "status IN ('pending', 'sending', 'sent', 'failed', 'uncertain', 'cancelled', 'expired')",
            name="ck_outbox_status",
        ),
        Index("ix_outbox_pending_due", "available_at", postgresql_where=text("status = 'pending'")),
        Index("ix_outbox_sending", "claimed_at", postgresql_where=text("status = 'sending'")),
    )


class DeliveryPause(Base):
    __tablename__ = "delivery_pauses"

    name: Mapped[str] = mapped_column(String(20), primary_key=True)
    until: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DiaryEntry(Base):
    __tablename__ = "diary_entries"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    patient_id: Mapped[UUID] = mapped_column(ForeignKey("patients.id"))
    note: Mapped[str] = mapped_column(String(2000))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (Index("ix_diary_patient_created", "patient_id", "created_at", "id"),)


class MedicalDocument(Base):
    __tablename__ = "medical_documents"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    patient_id: Mapped[UUID] = mapped_column(ForeignKey("patients.id"), index=True)
    name: Mapped[str] = mapped_column(String(150))
    content_type: Mapped[str] = mapped_column(String(32))
    size: Mapped[int] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DocumentChunk(Base):
    __tablename__ = "document_chunks"

    document_id: Mapped[UUID] = mapped_column(
        ForeignKey("medical_documents.id", ondelete="CASCADE"), primary_key=True
    )
    part: Mapped[int] = mapped_column(primary_key=True)
    payload: Mapped[bytes] = mapped_column(LargeBinary)


class Audit(Base):
    __tablename__ = "audit"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    actor_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"), index=True)
    resource_id: Mapped[UUID] = mapped_column()
    action: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

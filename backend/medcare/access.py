from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from medcare.models import Audit, DoseEvent, FamilyGrant, Outbox, Patient, User


def patient_access(user_id: UUID, roles: tuple[str, ...] | None = None):
    family = select(FamilyGrant.patient_id).where(
        FamilyGrant.user_id == user_id, FamilyGrant.revoked_at.is_(None)
    )
    if roles is not None:
        family = family.where(FamilyGrant.role.in_(roles))
    patient = (
        Patient.id.in_(family.where(FamilyGrant.role == "PATIENT")) if roles is None else False
    )
    return Patient.archived_at.is_(None) & or_(
        Patient.owner_id == user_id, patient, Patient.sharing_allowed & Patient.id.in_(family)
    )


def patient_management(user_id: UUID):
    return patient_access(user_id, ("ADMIN",))


async def get_or_register_user(db: AsyncSession, telegram_id: int) -> User:
    stmt = insert(User).values(telegram_id=telegram_id).on_conflict_do_nothing()
    await db.execute(stmt)
    return (await db.scalars(select(User).where(User.telegram_id == telegram_id))).one()


async def register_private_chat(
    db: AsyncSession, telegram_id: int, chat_id: int, name: str, username: str | None
) -> User:
    user = await get_or_register_user(db, telegram_id)
    user.chat_id = chat_id
    user.telegram_name = name[:120]
    user.username = username
    return user


def audit(db: AsyncSession, actor_id: UUID, resource_id: UUID, action: str) -> None:
    db.add(Audit(actor_id=actor_id, resource_id=resource_id, action=action))


async def confirm_dose(
    db: AsyncSession,
    event_id: UUID,
    user_id: UUID,
    *,
    status: str = "TAKEN",
    actual_at: datetime | None = None,
    comment: str | None = None,
    correct: bool = False,
) -> DoseEvent | None:
    event = await db.scalar(
        select(DoseEvent)
        .join(Patient, Patient.id == DoseEvent.patient_id)
        .where(
            DoseEvent.id == event_id,
            patient_management(user_id) if correct else patient_access(user_id),
        )
        .with_for_update(of=DoseEvent)
    )
    now = datetime.now(UTC)
    if event is None or event.due_at > now:
        return None
    if event.taken_at is not None and event.status == "PENDING":
        event.status = "TAKEN"
    if event.status in {"PENDING", "NEEDS_REVIEW"} or correct:
        event.status = status
        event.taken_at = now if status == "TAKEN" else None
        event.actual_at = actual_at if status == "TAKEN" else None
        event.confirmed_by = user_id
        event.comment = comment
        await db.execute(
            update(Outbox)
            .where(Outbox.event_id == event.id, Outbox.status == "pending")
            .values(status="cancelled")
        )
        await db.execute(
            update(Outbox)
            .where(Outbox.event_id == event.id, Outbox.message_id.is_not(None))
            .values(message_dirty=True)
        )
        audit(db, user_id, event.id, "dose.corrected" if correct else f"dose.{status.lower()}")
    return event

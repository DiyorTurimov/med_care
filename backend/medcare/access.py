from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from medcare.models import Audit, DoseEvent, FamilyGrant, Outbox, Patient, User


def patient_access(user_id: UUID):
    family = select(FamilyGrant.patient_id).where(
        FamilyGrant.user_id == user_id, FamilyGrant.revoked_at.is_(None)
    )
    return or_(Patient.owner_id == user_id, Patient.id.in_(family))


async def get_or_register_user(db: AsyncSession, telegram_id: int) -> User:
    stmt = insert(User).values(telegram_id=telegram_id).on_conflict_do_nothing()
    await db.execute(stmt)
    return (await db.scalars(select(User).where(User.telegram_id == telegram_id))).one()


def audit(db: AsyncSession, actor_id: UUID, resource_id: UUID, action: str) -> None:
    db.add(Audit(actor_id=actor_id, resource_id=resource_id, action=action))


async def confirm_dose(db: AsyncSession, event_id: UUID, user_id: UUID) -> DoseEvent | None:
    event = await db.scalar(
        select(DoseEvent)
        .join(Patient, Patient.id == DoseEvent.patient_id)
        .where(DoseEvent.id == event_id, Patient.owner_id == user_id)
        .with_for_update(of=DoseEvent)
    )
    now = datetime.now(UTC)
    if event is None or event.due_at > now:
        return None
    if event.taken_at is None:
        event.taken_at = now
        await db.execute(
            update(Outbox)
            .where(Outbox.event_id == event.id, Outbox.status == "pending")
            .values(status="cancelled")
        )
        audit(db, user_id, event.id, "dose.confirmed")
    return event

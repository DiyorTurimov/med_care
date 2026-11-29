import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from time import monotonic
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from medcare.models import (
    BrowserProof,
    DeliveryPause,
    DoseEvent,
    FamilyGrant,
    FamilyInvite,
    Medication,
    Outbox,
    Patient,
    Prescription,
    Schedule,
    Session,
    TelegramProof,
    User,
)
from medcare.time_rules import next_occurrence

LOG = logging.getLogger("medcare.scheduler")
VALID_FOR = timedelta(hours=2)
REPEAT_AFTER = timedelta(minutes=30)
FAMILY_AFTER = timedelta(minutes=60)
CLAIM_TIMEOUT = timedelta(minutes=2)
MAX_ATTEMPTS = 5


@dataclass(frozen=True)
class Delivery:
    id: UUID
    event_id: UUID
    chat_id: int
    kind: str
    locale: str
    medication: str | None
    due_at: datetime
    available_at: datetime
    attempts: int


@dataclass(frozen=True)
class DeliveryResult:
    state: str
    retry_after: int = 0


def scheduled_profiles():
    return (
        select(Schedule, Patient.id, Patient.owner_id)
        .join(Prescription, Prescription.id == Schedule.prescription_id)
        .join(Medication, Medication.id == Prescription.medication_id)
        .join(Patient, Patient.id == Medication.patient_id)
    )


async def materialize(db: AsyncSession, now: datetime) -> int:
    due = (
        await db.execute(
            scheduled_profiles()
            .where(Schedule.active, Schedule.next_due_at <= now)
            .order_by(Schedule.next_due_at)
            .limit(32)
            .with_for_update(of=Schedule, skip_locked=True)
        )
    ).all()
    for schedule, patient_id, owner_id in due:
        scheduled_at = schedule.next_due_at
        fresh = scheduled_at + VALID_FOR > now
        # Preserve an unconfirmed history marker and fast-forward across a prolonged outage.
        resume_after = scheduled_at if fresh else now - VALID_FOR
        schedule.next_due_at = next_occurrence(
            resume_after, schedule.local_time, schedule.timezone, schedule.days
        )
        if not fresh:
            history_from = next_occurrence(
                scheduled_at, schedule.local_time, schedule.timezone, schedule.days
            )
            if history_from <= resume_after:
                schedule.history_from = min(schedule.history_from or history_from, history_from)
                schedule.history_through = resume_after
        event_id = await db.scalar(
            insert(DoseEvent)
            .values(schedule_id=schedule.id, patient_id=patient_id, due_at=scheduled_at)
            .on_conflict_do_nothing(index_elements=[DoseEvent.schedule_id, DoseEvent.due_at])
            .returning(DoseEvent.id)
        )
        if event_id is None or not fresh:
            continue
        base = {"event_id": event_id, "expires_at": scheduled_at + VALID_FOR}
        rows = [Outbox(**base, recipient_id=owner_id, kind="initial", available_at=scheduled_at)]
        if schedule.repeat:
            rows.append(
                Outbox(
                    **base,
                    recipient_id=owner_id,
                    kind="repeat",
                    available_at=max(scheduled_at + REPEAT_AFTER, now + REPEAT_AFTER),
                )
            )
        family = await db.scalars(
            select(FamilyGrant.user_id).where(
                FamilyGrant.patient_id == patient_id,
                FamilyGrant.revoked_at.is_(None),
                FamilyGrant.notify,
            )
        )
        rows.extend(
            Outbox(
                **base,
                recipient_id=member,
                kind="family",
                available_at=max(scheduled_at + FAMILY_AFTER, now + FAMILY_AFTER),
            )
            for member in family
        )
        db.add_all(rows)
    return len(due)


async def recover_history(db: AsyncSession) -> None:
    schedules = (
        await db.execute(
            scheduled_profiles()
            .where(Schedule.history_from.is_not(None))
            .order_by(Schedule.history_from)
            .limit(8)
            .with_for_update(of=Schedule, skip_locked=True)
        )
    ).all()
    rows = []
    for schedule, patient_id, _ in schedules:
        due_at = schedule.history_from
        boundary = schedule.history_through
        for _ in range(4):
            if due_at > boundary:
                break
            rows.append({"schedule_id": schedule.id, "patient_id": patient_id, "due_at": due_at})
            due_at = next_occurrence(due_at, schedule.local_time, schedule.timezone, schedule.days)
        schedule.history_from = due_at if due_at <= boundary else None
        if schedule.history_from is None:
            schedule.history_through = None
    if rows:
        await db.execute(
            insert(DoseEvent)
            .values(rows)
            .on_conflict_do_nothing(index_elements=[DoseEvent.schedule_id, DoseEvent.due_at])
        )


async def recover_claims(db: AsyncSession, now: datetime) -> None:
    # Telegram has no idempotency key for sendMessage. A crashed in-flight send is ambiguous.
    await db.execute(
        update(Outbox)
        .where(Outbox.status == "sending", Outbox.claimed_at <= now - CLAIM_TIMEOUT)
        .values(status="uncertain")
    )
    expired = (
        select(Outbox.id)
        .where(Outbox.status == "pending", Outbox.available_at <= now, Outbox.expires_at <= now)
        .order_by(Outbox.available_at)
        .limit(64)
        .with_for_update(skip_locked=True)
    )
    await db.execute(update(Outbox).where(Outbox.id.in_(expired)).values(status="expired"))


async def claim(db: AsyncSession, now: datetime) -> Delivery | None:
    pause = await db.get(DeliveryPause, "telegram")
    if pause is not None and pause.until > now:
        return None
    rows = (
        await db.execute(
            select(Outbox, DoseEvent, Schedule, User, Medication)
            .join(DoseEvent, DoseEvent.id == Outbox.event_id)
            .join(Schedule, Schedule.id == DoseEvent.schedule_id)
            .join(Prescription, Prescription.id == Schedule.prescription_id)
            .join(Medication, Medication.id == Prescription.medication_id)
            .join(User, User.id == Outbox.recipient_id)
            .where(Outbox.status == "pending", Outbox.available_at <= now, Outbox.expires_at > now)
            .order_by(Outbox.available_at)
            .limit(1)
            .with_for_update(of=Outbox, skip_locked=True)
        )
    ).first()
    if rows is None:
        return None
    item, event, schedule, recipient, medication = rows
    if event.taken_at is not None or not schedule.active:
        item.status = "cancelled"
        return None
    if item.kind == "family":
        grant = await db.get(FamilyGrant, (event.patient_id, recipient.id))
        if grant is None or grant.revoked_at is not None or not grant.notify:
            item.status = "cancelled"
            return None
    if item.kind == "repeat":
        initial = await db.scalar(
            select(Outbox.status).where(Outbox.event_id == event.id, Outbox.kind == "initial")
        )
        if initial in {"failed", "expired", "cancelled"}:
            item.status = "cancelled"
            return None
        if initial in {"pending", "sending"}:
            item.available_at = now + timedelta(seconds=30)
            return None
    item.status = "sending"
    item.claimed_at = now
    item.attempts += 1
    disclose = item.kind != "family" and not recipient.private_notices
    return Delivery(
        item.id,
        event.id,
        recipient.telegram_id,
        item.kind,
        recipient.locale,
        medication.name if disclose else None,
        event.due_at,
        item.available_at,
        item.attempts,
    )


async def finish(
    db: AsyncSession, delivery: Delivery, result: DeliveryResult, now: datetime
) -> None:
    item = await db.scalar(
        select(Outbox).where(Outbox.id == delivery.id, Outbox.status == "sending").with_for_update()
    )
    if item is None:
        return
    if result.state == "retry":
        retry_at = now + timedelta(
            seconds=max(result.retry_after, min(15 * 2 ** (item.attempts - 1), 120))
        )
        item.status = (
            "pending" if item.attempts < MAX_ATTEMPTS and retry_at < item.expires_at else "failed"
        )
        item.available_at = retry_at
        if result.retry_after:
            pause = insert(DeliveryPause).values(
                name="telegram", until=now + timedelta(seconds=result.retry_after)
            )
            await db.execute(
                pause.on_conflict_do_update(
                    index_elements=[DeliveryPause.name], set_={"until": pause.excluded.until}
                )
            )
        return
    item.status = result.state
    if result.state == "sent":
        item.sent_at = now
        if item.kind == "initial":
            await db.execute(
                update(Outbox)
                .where(
                    Outbox.event_id == item.event_id,
                    Outbox.kind == "repeat",
                    Outbox.status == "pending",
                    Outbox.available_at < now + REPEAT_AFTER,
                )
                .values(available_at=now + REPEAT_AFTER)
            )
        LOG.info(
            "telegram_delivery queue_delay_seconds=%.1f schedule_age_seconds=%.1f kind=%s",
            (now - delivery.available_at).total_seconds(),
            (now - delivery.due_at).total_seconds(),
            delivery.kind,
        )
    else:
        LOG.warning("telegram_delivery outcome=%s kind=%s", result.state, delivery.kind)


async def scheduler_loop(
    sessions: async_sessionmaker,
    send: Callable[[Delivery], Awaitable[DeliveryResult]],
    heartbeat: Callable[[float], None],
) -> None:
    cleanup_at = 0.0
    while True:
        now = datetime.now(UTC)
        async with sessions.begin() as db:
            await materialize(db, now)
            await recover_claims(db, now)
            if monotonic() >= cleanup_at:
                for model in (TelegramProof, BrowserProof, Session, FamilyInvite):
                    expired = select(model.digest).where(model.expires_at <= now).limit(500)
                    await db.execute(delete(model).where(model.digest.in_(expired)))
                cleanup_at = monotonic() + 3600
        deadline = monotonic() + 4
        for _ in range(8):
            if monotonic() >= deadline:
                break
            async with sessions.begin() as db:
                delivery = await claim(db, datetime.now(UTC))
            if delivery is None:
                break
            result = await send(delivery)
            async with sessions.begin() as db:
                await finish(db, delivery, result, datetime.now(UTC))
        heartbeat(monotonic())
        async with sessions.begin() as db:
            await recover_history(db)
        await asyncio.sleep(5)

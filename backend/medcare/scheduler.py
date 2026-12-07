import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from time import monotonic
from uuid import UUID
from zoneinfo import ZoneInfo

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
    ReminderRecipient,
    Schedule,
    Session,
    TelegramProof,
    User,
)
from medcare.notification_rules import NotificationRules
from medcare.time_rules import next_occurrence

LOG = logging.getLogger("medcare.scheduler")
VALID_FOR = timedelta(hours=2)
INITIAL_WINDOW = timedelta(minutes=15)
CLAIM_TIMEOUT = timedelta(minutes=2)
MAX_ATTEMPTS = 5
REPEAT_KINDS = ("repeat", "repeat2", "repeat3")


def recipient_allows_day(medication: Medication, recipient_id: UUID, weekday: int) -> bool:
    return bool(medication.recipient_days.get(str(recipient_id), 127) & (1 << weekday))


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
    patient: str | None = None
    details: str | None = None
    local_clock: str | None = None
    reminder_only: bool = False


@dataclass(frozen=True)
class DeliveryResult:
    state: str
    retry_after: int = 0
    message_id: int | None = None


def scheduled_profiles():
    return (
        select(Schedule, Patient.id, Patient.owner_id, Medication, Patient.sharing_allowed)
        .join(Prescription, Prescription.id == Schedule.prescription_id)
        .join(Medication, Medication.id == Prescription.medication_id)
        .join(Patient, Patient.id == Medication.patient_id)
    )


async def materialize(db: AsyncSession, now: datetime) -> int:
    due = (
        await db.execute(
            scheduled_profiles()
            .where(
                Schedule.active,
                Medication.active,
                Patient.archived_at.is_(None),
                Schedule.next_due_at <= now,
            )
            .order_by(Schedule.next_due_at)
            .limit(32)
            .with_for_update(of=Schedule, skip_locked=True)
        )
    ).all()
    for schedule, patient_id, owner_id, medication, sharing_allowed in due:
        scheduled_at = schedule.next_due_at
        day = scheduled_at.astimezone(ZoneInfo(schedule.timezone)).date()
        if schedule.ends_on and day > schedule.ends_on:
            schedule.active = False
            continue
        fresh = scheduled_at + INITIAL_WINDOW > now
        # Preserve an unconfirmed history marker and fast-forward across a prolonged outage.
        resume_after = scheduled_at if fresh else now - INITIAL_WINDOW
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
            .values(
                schedule_id=schedule.id,
                patient_id=patient_id,
                due_at=scheduled_at,
                status="PENDING" if fresh else "NEEDS_REVIEW",
                medication_name=medication.name,
                notification_details="\n".join(
                    filter(
                        None,
                        (
                            " ".join(filter(None, (medication.dosage, medication.unit))),
                            medication.food,
                            medication.comment,
                        ),
                    )
                ),
            )
            .on_conflict_do_nothing(index_elements=[DoseEvent.schedule_id, DoseEvent.due_at])
            .returning(DoseEvent.id)
        )
        if event_id is None or not fresh:
            continue
        base = {"event_id": event_id, "expires_at": scheduled_at + VALID_FOR}
        recipients = []
        owner = await db.get(User, owner_id)
        if (
            owner
            and owner.chat_id
            and NotificationRules.model_validate(owner.notification_rules).allows(scheduled_at)
        ):
            recipients.append((owner_id, "initial"))
        family = await db.scalars(
            select(FamilyGrant)
            .join(User, User.id == FamilyGrant.user_id)
            .where(
                FamilyGrant.patient_id == patient_id,
                FamilyGrant.revoked_at.is_(None),
                FamilyGrant.notify,
                User.chat_id.is_not(None),
            )
        )
        connected = set(
            await db.scalars(
                select(ReminderRecipient.user_id)
                .join(User, User.id == ReminderRecipient.user_id)
                .where(ReminderRecipient.patient_id == patient_id, User.chat_id.is_not(None))
            )
        )
        recipients.extend(
            (grant.user_id, "family")
            for grant in family
            if (sharing_allowed or grant.role == "PATIENT")
            and NotificationRules.model_validate(grant.rules).allows(scheduled_at)
            and (
                grant.user_id not in connected
                or recipient_allows_day(medication, grant.user_id, day.weekday())
            )
        )
        if sharing_allowed:
            existing = {recipient_id for recipient_id, _ in recipients}
            recipients.extend(
                (member, "family")
                for member in connected - existing
                if recipient_allows_day(medication, member, day.weekday())
            )
        rows = []
        for member, kind in recipients:
            rows.append(
                Outbox(
                    event_id=event_id,
                    expires_at=scheduled_at + INITIAL_WINDOW,
                    recipient_id=member,
                    kind=kind,
                    available_at=scheduled_at,
                )
            )
            if schedule.repeat:
                for index, repeat in enumerate(REPEAT_KINDS[: schedule.repeat_count], 1):
                    available = max(scheduled_at, now) + timedelta(
                        minutes=schedule.repeat_minutes * index
                    )
                    if available < base["expires_at"]:
                        rows.append(
                            Outbox(**base, recipient_id=member, kind=repeat, available_at=available)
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
    for schedule, patient_id, _, medication, _sharing_allowed in schedules:
        due_at = schedule.history_from
        boundary = schedule.history_through
        for _ in range(4):
            if due_at > boundary:
                break
            if (
                not schedule.ends_on
                or due_at.astimezone(ZoneInfo(schedule.timezone)).date() <= schedule.ends_on
            ):
                rows.append(
                    {
                        "schedule_id": schedule.id,
                        "patient_id": patient_id,
                        "due_at": due_at,
                        "status": "NEEDS_REVIEW",
                        "medication_name": medication.name,
                    }
                )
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
        .where(Outbox.status == "pending", Outbox.expires_at <= now)
        .order_by(Outbox.available_at)
        .limit(64)
        .with_for_update(skip_locked=True)
    )
    await db.execute(update(Outbox).where(Outbox.id.in_(expired)).values(status="expired"))
    old = (
        select(DoseEvent.id)
        .where(
            DoseEvent.status == "PENDING",
            DoseEvent.taken_at.is_(None),
            DoseEvent.due_at <= now - VALID_FOR,
        )
        .limit(64)
        .with_for_update(skip_locked=True)
    )
    await db.execute(update(DoseEvent).where(DoseEvent.id.in_(old)).values(status="NEEDS_REVIEW"))


async def claim(db: AsyncSession, now: datetime) -> Delivery | None:
    pause = await db.get(DeliveryPause, "telegram")
    if pause is not None and pause.until > now:
        return None
    rows = (
        await db.execute(
            select(Outbox, DoseEvent, Schedule, User, Medication, Patient)
            .join(DoseEvent, DoseEvent.id == Outbox.event_id)
            .join(Schedule, Schedule.id == DoseEvent.schedule_id)
            .join(Prescription, Prescription.id == Schedule.prescription_id)
            .join(Medication, Medication.id == Prescription.medication_id)
            .join(User, User.id == Outbox.recipient_id)
            .join(Patient, Patient.id == DoseEvent.patient_id)
            .where(Outbox.status == "pending", Outbox.available_at <= now, Outbox.expires_at > now)
            .order_by(Outbox.available_at, Outbox.kind, Outbox.id)
            .limit(1)
            .with_for_update(of=Outbox, skip_locked=True)
        )
    ).first()
    if rows is None:
        return None
    item, event, schedule, recipient, medication, patient = rows
    if (
        event.status != "PENDING"
        or event.taken_at is not None
        or recipient.chat_id is None
        or not schedule.active
        or not medication.active
        or patient.archived_at is not None
    ):
        item.status = "cancelled"
        return None
    reminder_only = False
    if recipient.id != patient.owner_id:
        direct = await db.get(ReminderRecipient, (event.patient_id, recipient.id))
        if direct is not None and not all(
            recipient_allows_day(
                medication, recipient.id, instant.astimezone(ZoneInfo(schedule.timezone)).weekday()
            )
            for instant in (event.due_at, now)
        ):
            item.status = "cancelled"
            return None
        grant = await db.get(FamilyGrant, (event.patient_id, recipient.id))
        if (
            grant is None
            or grant.revoked_at is not None
            or not grant.notify
            or (not patient.sharing_allowed and grant.role != "PATIENT")
            or not NotificationRules.model_validate(grant.rules).allows(now)
        ):
            if not patient.sharing_allowed or direct is None:
                item.status = "cancelled"
                return None
            reminder_only = True
    if not NotificationRules.model_validate(recipient.notification_rules).allows(now):
        item.status = "cancelled"
        return None
    if item.kind in REPEAT_KINDS:
        index = REPEAT_KINDS.index(item.kind)
        predecessors = (REPEAT_KINDS[index - 1],) if index else ("initial", "family")
        initial = await db.scalar(
            select(Outbox.status).where(
                Outbox.event_id == event.id,
                Outbox.recipient_id == recipient.id,
                Outbox.kind.in_(predecessors),
            )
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
    return Delivery(
        item.id,
        event.id,
        recipient.chat_id,
        item.kind,
        recipient.locale,
        event.medication_name or medication.name,
        event.due_at,
        item.available_at,
        item.attempts,
        patient.name,
        event.notification_details,
        event.due_at.astimezone(ZoneInfo(schedule.timezone)).strftime("%H:%M"),
        reminder_only=reminder_only,
    )


async def finish(
    db: AsyncSession, delivery: Delivery, result: DeliveryResult, now: datetime
) -> None:
    event_status = await db.scalar(
        select(DoseEvent.status).where(DoseEvent.id == delivery.event_id).with_for_update()
    )
    item = await db.scalar(
        select(Outbox).where(Outbox.id == delivery.id, Outbox.status == "sending").with_for_update()
    )
    if item is None:
        return
    if result.state == "retry":
        if event_status != "PENDING":
            item.status = "cancelled"
            return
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
        item.chat_id = delivery.chat_id
        item.message_id = result.message_id
        item.message_dirty = event_status != "PENDING" and result.message_id is not None
        if item.kind in {"initial", "family"}:
            minutes = await db.scalar(
                select(Schedule.repeat_minutes)
                .join(DoseEvent, DoseEvent.schedule_id == Schedule.id)
                .where(DoseEvent.id == item.event_id)
            )
            for index, repeat in enumerate(REPEAT_KINDS, 1):
                available = now + timedelta(minutes=minutes * index)
                await db.execute(
                    update(Outbox)
                    .where(
                        Outbox.event_id == item.event_id,
                        Outbox.recipient_id == item.recipient_id,
                        Outbox.kind == repeat,
                        Outbox.status == "pending",
                        Outbox.available_at < available,
                    )
                    .values(available_at=available)
                )
        LOG.info(
            "telegram_delivery queue_delay_seconds=%.1f schedule_age_seconds=%.1f kind=%s",
            (now - delivery.available_at).total_seconds(),
            (now - delivery.due_at).total_seconds(),
            delivery.kind,
        )
    else:
        LOG.warning("telegram_delivery outcome=%s kind=%s", result.state, delivery.kind)


async def snooze(db, event, recipient_id):
    event = await db.scalar(
        select(DoseEvent)
        .where(DoseEvent.id == event.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    now = datetime.now(UTC)
    available = now + timedelta(minutes=15)
    expires = event.due_at + VALID_FOR
    if event.status != "PENDING" or available >= expires or event.due_at > now:
        return False
    result = await db.scalar(
        insert(Outbox)
        .values(
            event_id=event.id,
            recipient_id=recipient_id,
            kind="repeat",
            available_at=available,
            expires_at=expires,
        )
        .on_conflict_do_update(
            index_elements=[Outbox.event_id, Outbox.recipient_id, Outbox.kind],
            set_={"available_at": available},
            where=Outbox.status == "pending",
        )
        .returning(Outbox.id)
    )
    return result is not None


async def refresh_messages(sessions, edit):
    async with sessions() as db:
        pause = await db.get(DeliveryPause, "telegram")
        if pause is not None and pause.until > datetime.now(UTC):
            return
        rows = (
            await db.execute(
                select(
                    Outbox.id,
                    Outbox.chat_id,
                    Outbox.message_id,
                    DoseEvent.status,
                    DoseEvent.medication_name,
                    DoseEvent.actual_at,
                    DoseEvent.confirmed_by,
                    User.telegram_name,
                    Patient.name,
                    DoseEvent.due_at,
                )
                .join(DoseEvent, DoseEvent.id == Outbox.event_id)
                .join(Patient, Patient.id == DoseEvent.patient_id)
                .outerjoin(User, User.id == DoseEvent.confirmed_by)
                .where(
                    Outbox.message_dirty,
                    Patient.archived_at.is_(None),
                    (Patient.owner_id == Outbox.recipient_id)
                    | (
                        select(FamilyGrant.user_id)
                        .where(
                            FamilyGrant.patient_id == Patient.id,
                            FamilyGrant.user_id == Outbox.recipient_id,
                            FamilyGrant.revoked_at.is_(None),
                            Patient.sharing_allowed | (FamilyGrant.role == "PATIENT"),
                        )
                        .exists()
                    ),
                )
                .order_by(Outbox.id)
                .limit(4)
            )
        ).all()
    results = await asyncio.gather(
        *(
            edit(
                row.chat_id,
                row.message_id,
                row.status,
                row.medication_name,
                row.actual_at,
                row.telegram_name,
                row.name,
                row.due_at,
            )
            for row in rows
        )
    )
    for row, result in zip(rows, results, strict=True):
        if result:
            async with sessions.begin() as db:
                current = select(DoseEvent.id).where(
                    DoseEvent.status == row.status,
                    DoseEvent.actual_at.is_not_distinct_from(row.actual_at),
                    DoseEvent.confirmed_by.is_not_distinct_from(row.confirmed_by),
                )
                await db.execute(
                    update(Outbox)
                    .where(Outbox.id == row.id, Outbox.event_id.in_(current))
                    .values(message_dirty=False)
                )


async def scheduler_loop(
    sessions: async_sessionmaker,
    send: Callable[[Delivery], Awaitable[DeliveryResult]],
    heartbeat: Callable[[float], None],
    edit=None,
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
        for _ in range(2):
            batch = []
            async with sessions.begin() as db:
                for _ in range(4):
                    delivery = await claim(db, datetime.now(UTC))
                    if delivery is not None:
                        batch.append(delivery)
                    await db.flush()
            for delivery, result in zip(
                batch, await asyncio.gather(*(send(item) for item in batch)), strict=True
            ):
                async with sessions.begin() as db:
                    await finish(db, delivery, result, datetime.now(UTC))
        if edit is not None:
            await refresh_messages(sessions, edit)
        heartbeat(monotonic())
        async with sessions.begin() as db:
            await recover_history(db)
        await asyncio.sleep(5)

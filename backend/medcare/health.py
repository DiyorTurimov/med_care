from datetime import UTC, datetime, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import AwareDatetime
from sqlalchemy import select, update

from medcare.access import audit, patient_access, patient_management
from medcare.api import CurrentUser, Database
from medcare.care import doses, managed_patient, owned_patient, required, visible_patient
from medcare.models import (
    DoseEvent,
    FamilyGrant,
    Medication,
    Outbox,
    Patient,
    Prescription,
    ReminderRecipient,
    Schedule,
)
from medcare.notification_rules import NotificationRules, RulePreview
from medcare.schemas import CourseInput, MemberInput, PatientInput, SharingInput
from medcare.time_rules import next_occurrence

health = APIRouter(tags=["family health"])


@health.get("/telegram")
async def telegram_settings(request: Request, _user: CurrentUser):
    return {"username": request.app.state.settings.bot_username}


@health.get("/me/notifications")
async def personal_notifications(user: CurrentUser) -> NotificationRules:
    return NotificationRules.model_validate(user.notification_rules)


@health.put("/me/notifications", status_code=204)
async def save_personal_notifications(data: NotificationRules, user: CurrentUser, db: Database):
    user.notification_rules = data.model_dump(mode="json")
    audit(db, user.id, user.id, "notifications.updated")


@health.get("/me/notifications/preview")
async def preview_personal_notifications(user: CurrentUser, at: AwareDatetime):
    return {"allowed": NotificationRules.model_validate(user.notification_rules).allows(at)}


@health.post("/me/notifications/preview")
async def preview_personal_draft(data: RulePreview, _user: CurrentUser):
    return {"allowed": data.rules.allows(data.at)}


@health.put("/patients/{patient_id}", status_code=204)
async def edit_patient(patient_id: UUID, data: PatientInput, user: CurrentUser, db: Database):
    patient = await managed_patient(db, patient_id, user)
    patient.name = data.name
    patient.avatar = data.avatar
    audit(db, user.id, patient.id, "patient.updated")


@health.delete("/patients/{patient_id}", status_code=204)
async def archive_patient(patient_id: UUID, user: CurrentUser, db: Database):
    patient = await owned_patient(db, patient_id, user)
    patient.archived_at = datetime.now(UTC)
    audit(db, user.id, patient.id, "patient.archived")


@health.put("/patients/{patient_id}/sharing", status_code=204)
async def patient_sharing(patient_id: UUID, data: SharingInput, user: CurrentUser, db: Database):
    patient = required(
        await db.scalar(
            select(Patient)
            .join(FamilyGrant)
            .where(
                Patient.id == patient_id,
                Patient.archived_at.is_(None),
                FamilyGrant.user_id == user.id,
                FamilyGrant.role == "PATIENT",
                FamilyGrant.revoked_at.is_(None),
            )
            .with_for_update(of=Patient)
        )
    )
    patient.sharing_allowed = data.allowed
    if not data.allowed:
        others = select(FamilyGrant.user_id).where(
            FamilyGrant.patient_id == patient_id, FamilyGrant.role != "PATIENT"
        )
        events = select(DoseEvent.id).where(DoseEvent.patient_id == patient_id)
        await db.execute(
            update(Outbox)
            .where(
                Outbox.recipient_id.in_(others),
                Outbox.event_id.in_(events),
                Outbox.status == "pending",
            )
            .values(status="cancelled", message_dirty=False)
        )
    audit(
        db,
        user.id,
        patient.id,
        "patient.sharing_allowed" if data.allowed else "patient.sharing_paused",
    )


@health.delete("/patients/{patient_id}/membership", status_code=204)
async def leave_patient(patient_id: UUID, user: CurrentUser, db: Database):
    grant = required(await db.get(FamilyGrant, (patient_id, user.id), with_for_update=True))
    grant.revoked_at = datetime.now(UTC)
    grant.notify = False
    events = select(DoseEvent.id).where(DoseEvent.patient_id == patient_id)
    await db.execute(
        update(Outbox)
        .where(
            Outbox.recipient_id == user.id, Outbox.event_id.in_(events), Outbox.status == "pending"
        )
        .values(status="cancelled", message_dirty=False)
    )
    audit(db, user.id, patient_id, "family.left")


async def editable_member(db: Database, patient_id: UUID, member: UUID, user: CurrentUser):
    patient = await managed_patient(db, patient_id, user)
    grant = required(await db.get(FamilyGrant, (patient_id, member), with_for_update=True))
    if grant.revoked_at is not None:
        raise HTTPException(404, "Resource unavailable")
    if grant.role == "ADMIN" and patient.owner_id != user.id:
        raise HTTPException(403, "Only owner can manage admins")
    return patient, grant


@health.put("/patients/{patient_id}/family/{member}", status_code=204)
async def edit_member(
    patient_id: UUID, member: UUID, data: MemberInput, user: CurrentUser, db: Database
):
    patient, grant = await editable_member(db, patient_id, member, user)
    if data.role == "ADMIN" and patient.owner_id != user.id:
        raise HTTPException(403, "Only owner can grant admin access")
    grant.role = data.role
    grant.rules = data.rules.model_dump(mode="json")
    grant.notify = data.rules.mode != "DISABLED"
    audit(db, user.id, member, "family.updated")


@health.get("/patients/{patient_id}/family/{member}/preview")
async def preview_member(
    patient_id: UUID, member: UUID, at: AwareDatetime, user: CurrentUser, db: Database
):
    _, grant = await editable_member(db, patient_id, member, user)
    return {"allowed": grant.notify and NotificationRules.model_validate(grant.rules).allows(at)}


@health.post("/patients/{patient_id}/family/{member}/preview")
async def preview_member_draft(
    patient_id: UUID, member: UUID, data: RulePreview, user: CurrentUser, db: Database
):
    await editable_member(db, patient_id, member, user)
    return {"allowed": data.rules.allows(data.at)}


def active_schedules(medication_id: UUID):
    return (
        select(Schedule)
        .join(Prescription)
        .where(Prescription.medication_id == medication_id, Schedule.active)
    )


def course_values(medication: Medication):
    return {
        key: getattr(medication, key)
        for key in ("id", "name", "dosage", "unit", "food", "comment", "active", "archived_at")
    }


@health.get("/patients/{patient_id}/courses")
async def courses(patient_id: UUID, user: CurrentUser, db: Database):
    await visible_patient(db, patient_id, user)
    can_manage = await db.scalar(
        select(Patient.id).where(Patient.id == patient_id, patient_management(user.id))
    )
    rows = (
        await db.execute(
            select(Medication, Medication.photo.is_not(None))
            .join(Patient)
            .where(Patient.id == patient_id, patient_access(user.id))
            .order_by(Medication.name, Medication.id)
            .limit(100)
        )
    ).all()
    schedules = (
        await db.execute(
            select(Prescription.medication_id, Schedule)
            .select_from(Schedule)
            .join(Prescription)
            .where(Prescription.medication_id.in_([row.id for row, _ in rows]), Schedule.active)
            .order_by(Schedule.local_time)
        )
    ).all()
    grouped = {}
    for medication_id, schedule in schedules:
        grouped.setdefault(medication_id, []).append(schedule)
    return [
        {
            **course_values(row),
            "slots": grouped.get(row.id, []),
            "has_photo": photo,
            **({"recipient_days": row.recipient_days} if can_manage else {}),
        }
        for row, photo in rows
    ]


@health.put("/medications/{medication_id}/course")
async def edit_course(medication_id: UUID, data: CourseInput, user: CurrentUser, db: Database):
    return await save_course(data, user, db, medication_id=medication_id)


@health.post("/patients/{patient_id}/courses", status_code=201)
async def create_course(patient_id: UUID, data: CourseInput, user: CurrentUser, db: Database):
    return await save_course(data, user, db, patient_id=patient_id)


async def save_course(
    data: CourseInput,
    user: CurrentUser,
    db: Database,
    patient_id: UUID | None = None,
    medication_id: UUID | None = None,
):
    mask = sum(1 << day for day in set(data.days))
    keep_schedule = False
    if medication_id is not None:
        medication = required(
            await db.scalar(
                select(Medication)
                .join(Patient)
                .where(
                    Medication.id == medication_id,
                    Medication.archived_at.is_(None),
                    patient_management(user.id),
                )
                .with_for_update(of=Medication)
            )
        )
        old = active_schedules(medication.id)
        versions = (await db.scalars(old.with_for_update(of=Schedule))).all()
        keep_schedule = sorted(slot.local_time for slot in versions) == sorted(data.times) and all(
            slot.days == mask
            and slot.timezone == data.timezone
            and slot.starts_on == data.starts_on
            and slot.ends_on == data.ends_on
            and slot.repeat == (data.repeat_minutes is not None)
            and slot.repeat_minutes == (data.repeat_minutes or 30)
            and slot.repeat_count == data.repeat_count
            for slot in versions
        )
        await db.execute(
            update(DoseEvent)
            .where(
                DoseEvent.schedule_id.in_(
                    select(Schedule.id)
                    .join(Prescription)
                    .where(Prescription.medication_id == medication.id)
                ),
                DoseEvent.medication_name.is_(None),
            )
            .values(medication_name=medication.name)
        )
        if not keep_schedule:
            for slot in versions:
                slot.active = False
    else:
        patient = await managed_patient(db, patient_id, user)
        medication = Medication(patient_id=patient.id, name=data.name)
        db.add(medication)
    for key in ("name", "dosage", "unit", "food", "comment", "active"):
        setattr(medication, key, getattr(data, key))
    if data.recipient_days is not None:
        recipients = set(
            await db.scalars(
                select(ReminderRecipient.user_id).where(
                    ReminderRecipient.patient_id == medication.patient_id
                )
            )
        )
        if data.recipient_days.keys() - recipients:
            raise HTTPException(422, "Recipient belongs to a different profile")
        medication.recipient_days = {
            str(member): days for member, days in data.recipient_days.items()
        }
    await db.flush()
    audit(db, user.id, medication.id, "medication.course_saved")
    if keep_schedule:
        return course_values(medication)
    prescription = Prescription(
        medication_id=medication.id, directions=data.food or "Family Health"
    )
    db.add(prescription)
    await db.flush()
    now = datetime.now(UTC)
    earliest = now
    if data.starts_on:
        earliest = max(
            now,
            datetime.combine(data.starts_on, time.min, ZoneInfo(data.timezone))
            - timedelta(microseconds=1),
        )
    for clock in sorted(data.times):
        db.add(
            Schedule(
                prescription_id=prescription.id,
                local_time=clock,
                timezone=data.timezone,
                days=mask,
                starts_on=data.starts_on,
                ends_on=data.ends_on,
                repeat=data.repeat_minutes is not None,
                repeat_minutes=data.repeat_minutes or 30,
                repeat_count=data.repeat_count,
                next_due_at=next_occurrence(earliest, clock, data.timezone, mask),
            )
        )
    return course_values(medication)


IMAGE_LIMIT = 256 * 1024


def image_type(data: bytes):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    raise HTTPException(415, "Expected a PNG or JPEG image")


async def image_body(request: Request) -> bytes:
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > IMAGE_LIMIT:
            raise HTTPException(413, "Image too large")
        data.extend(chunk)
    image_type(data)
    return bytes(data)


async def visible_photo(db, user, resource_id, medication=False):
    query = (
        select(Medication.photo).join(Patient).where(Medication.id == resource_id)
        if medication
        else select(Patient.photo).where(Patient.id == resource_id)
    )
    data = required(await db.scalar(query.where(patient_access(user.id))))
    return Response(data, media_type=image_type(data))


@health.get("/patients/{patient_id}/photo")
async def patient_photo(patient_id: UUID, user: CurrentUser, db: Database):
    return await visible_photo(db, user, patient_id)


@health.get("/medications/{medication_id}/photo")
async def medication_photo(medication_id: UUID, user: CurrentUser, db: Database):
    return await visible_photo(db, user, medication_id, medication=True)


@health.put("/patients/{patient_id}/photo", status_code=204)
async def update_patient_photo(patient_id: UUID, request: Request, user: CurrentUser, db: Database):
    patient = await managed_patient(db, patient_id, user)
    patient.photo = await image_body(request)
    audit(db, user.id, patient.id, "patient.photo_updated")


@health.put("/medications/{medication_id}/photo", status_code=204)
async def update_medication_photo(
    medication_id: UUID, request: Request, user: CurrentUser, db: Database
):
    medication = required(
        await db.scalar(
            select(Medication)
            .join(Patient)
            .where(
                Medication.id == medication_id,
                Medication.archived_at.is_(None),
                patient_management(user.id),
            )
        )
    )
    medication.photo = await image_body(request)
    audit(db, user.id, medication.id, "medication.photo_updated")


@health.delete("/medications/{medication_id}/course", status_code=204)
async def archive_course(medication_id: UUID, user: CurrentUser, db: Database):
    medication = required(
        await db.scalar(
            select(Medication)
            .join(Patient)
            .where(Medication.id == medication_id, patient_management(user.id))
            .with_for_update(of=Medication)
        )
    )
    medication.archived_at = datetime.now(UTC)
    medication.active = False
    audit(db, user.id, medication.id, "medication.archived")


@health.get("/patients/{patient_id}/today")
async def today(patient_id: UUID, user: CurrentUser, db: Database):
    patient = await visible_patient(db, patient_id, user)
    now = datetime.now(UTC)
    zone = ZoneInfo(user.timezone)
    day = now.astimezone(zone).date()
    start = datetime.combine(day, time.min, zone)
    end = start + timedelta(days=1)
    recorded = await doses(patient_id, user, db, limit=100, start=start, end=end)
    upcoming = (
        await db.execute(
            select(Schedule, Medication.name)
            .select_from(Schedule)
            .join(Prescription)
            .join(Medication)
            .where(
                Medication.patient_id == patient_id,
                Medication.active,
                Schedule.active,
                Schedule.next_due_at >= now,
                Schedule.next_due_at < end,
            )
            .order_by(Schedule.next_due_at)
            .limit(100)
        )
    ).all()
    future = []
    for slot, name in upcoming:
        occurrence = slot.next_due_at.astimezone(ZoneInfo(slot.timezone)).date()
        if (slot.ends_on and occurrence > slot.ends_on) or (
            slot.starts_on and occurrence < slot.starts_on
        ):
            continue
        future.append(
            {
                "id": slot.id,
                "medication_name": name,
                "due_at": slot.next_due_at,
                "status": "SCHEDULED",
            }
        )
    invited = (
        await db.scalars(
            select(FamilyGrant.user_id).where(
                FamilyGrant.patient_id == patient.id, FamilyGrant.revoked_at.is_(None)
            )
        )
    ).all()
    return {
        "date": day,
        "members": len(invited) + 1,
        "entries": sorted(
            [*(row.model_dump() for row in recorded), *future], key=lambda row: row["due_at"]
        ),
    }

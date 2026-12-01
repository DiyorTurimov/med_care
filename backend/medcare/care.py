import csv
from datetime import UTC, datetime, time, timedelta
from io import StringIO
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response
from sqlalchemy import Date, cast, delete, func, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert

from medcare.access import audit, confirm_dose, patient_access
from medcare.api import CurrentUser, Database
from medcare.models import (
    DiaryEntry,
    DoseEvent,
    FamilyGrant,
    FamilyInvite,
    Medication,
    Outbox,
    Patient,
    Prescription,
    Schedule,
)
from medcare.schemas import (
    AcceptInput,
    DailyScheduleInput,
    DiaryInput,
    DiaryView,
    DoseHistoryView,
    DoseView,
    InviteInput,
    MedicationInput,
    MedicationView,
    PageSize,
    PatientInput,
    PatientView,
    Preferences,
    PrescriptionInput,
    PrescriptionView,
    ReminderView,
    ScheduleInput,
    ScheduleView,
    StockInput,
)
from medcare.security import digest, opaque_token
from medcare.time_rules import next_occurrence

care = APIRouter(tags=["family care"])


def required(value):
    if value is None:
        raise HTTPException(404, "Resource unavailable")
    return value


async def owned_patient(db: Database, patient_id: UUID, user: CurrentUser) -> Patient:
    return required(
        await db.scalar(
            select(Patient).where(Patient.id == patient_id, Patient.owner_id == user.id)
        )
    )


async def visible_patient(db: Database, patient_id: UUID, user: CurrentUser) -> Patient:
    return required(
        await db.scalar(select(Patient).where(Patient.id == patient_id, patient_access(user.id)))
    )


@care.get("/me")
async def me(user: CurrentUser) -> Preferences:
    return Preferences(
        locale=user.locale, private_notices=user.private_notices, senior_mode=user.senior_mode
    )


@care.put("/me")
async def preferences(data: Preferences, user: CurrentUser, db: Database) -> Preferences:
    user.locale = data.locale
    user.private_notices = data.private_notices
    user.senior_mode = data.senior_mode
    audit(db, user.id, user.id, "preferences.updated")
    return data


@care.post("/patients", status_code=201)
async def add_patient(data: PatientInput, user: CurrentUser, db: Database) -> PatientView:
    patient = Patient(owner_id=user.id, name=data.name)
    db.add(patient)
    await db.flush()
    audit(db, user.id, patient.id, "patient.created")
    return PatientView(id=patient.id, name=patient.name, can_manage=True)


@care.get("/patients")
async def patients(
    user: CurrentUser, db: Database, limit: PageSize = 30, after: UUID | None = None
) -> list[PatientView]:
    query = select(Patient).where(patient_access(user.id)).order_by(Patient.id).limit(limit)
    if after:
        query = query.where(Patient.id > after)
    return [
        PatientView(id=row.id, name=row.name, can_manage=row.owner_id == user.id)
        for row in await db.scalars(query)
    ]


@care.post("/patients/{patient_id}/invites", status_code=201)
async def new_invite(
    patient_id: UUID, data: InviteInput, user: CurrentUser, db: Database
) -> dict[str, str]:
    patient = await owned_patient(db, patient_id, user)
    code = opaque_token()
    db.add(
        FamilyInvite(
            digest=digest(code),
            patient_id=patient.id,
            expires_at=datetime.now(UTC) + timedelta(hours=12),
            notify=data.notify,
            telegram_id=data.telegram_id,
        )
    )
    audit(db, user.id, patient.id, "family.invited")
    return {"code": code}


@care.post("/family/accept")
async def accept_invite(data: AcceptInput, user: CurrentUser, db: Database) -> PatientView:
    hashed = digest(data.code)
    patient = required(
        await db.scalar(
            select(Patient)
            .join(FamilyInvite, FamilyInvite.patient_id == Patient.id)
            .where(
                FamilyInvite.digest == hashed,
                FamilyInvite.expires_at > datetime.now(UTC),
                (
                    FamilyInvite.telegram_id.is_(None)
                    | (FamilyInvite.telegram_id == user.telegram_id)
                ),
                Patient.owner_id != user.id,
            )
            .with_for_update(of=Patient)
        )
    )
    invite = required(
        (
            await db.execute(
                delete(FamilyInvite)
                .where(FamilyInvite.digest == hashed, FamilyInvite.expires_at > datetime.now(UTC))
                .returning(FamilyInvite.notify)
            )
        ).one_or_none()
    )
    active_grants = await db.scalar(
        select(func.count())
        .select_from(FamilyGrant)
        .where(FamilyGrant.patient_id == patient.id, FamilyGrant.revoked_at.is_(None))
    )
    if active_grants >= 10:
        raise HTTPException(409, "Family access limit reached")
    await db.execute(
        insert(FamilyGrant)
        .values(
            patient_id=patient.id, user_id=user.id, notify=invite.notify, display_name=data.name
        )
        .on_conflict_do_update(
            index_elements=[FamilyGrant.patient_id, FamilyGrant.user_id],
            set_={"revoked_at": None, "notify": invite.notify, "display_name": data.name},
        )
    )
    audit(db, user.id, patient.id, "family.accepted")
    return PatientView(id=patient.id, name=patient.name, can_manage=False)


@care.get("/patients/{patient_id}/family")
async def family(patient_id: UUID, user: CurrentUser, db: Database) -> list[dict]:
    await owned_patient(db, patient_id, user)
    grants = await db.scalars(
        select(FamilyGrant).where(
            FamilyGrant.patient_id == patient_id, FamilyGrant.revoked_at.is_(None)
        )
    )
    return [
        {"user_id": grant.user_id, "notify": grant.notify, "display_name": grant.display_name}
        for grant in grants
    ]


@care.delete("/patients/{patient_id}/family/{member_id}", status_code=204)
async def revoke(patient_id: UUID, member_id: UUID, user: CurrentUser, db: Database) -> None:
    required(
        await db.scalar(
            select(Patient)
            .where(Patient.id == patient_id, Patient.owner_id == user.id)
            .with_for_update()
        )
    )
    changed = await db.scalar(
        update(FamilyGrant)
        .where(
            FamilyGrant.patient_id == patient_id,
            FamilyGrant.user_id == member_id,
            FamilyGrant.revoked_at.is_(None),
        )
        .values(revoked_at=datetime.now(UTC), notify=False)
        .returning(FamilyGrant.user_id)
    )
    if changed:
        await db.execute(
            update(Outbox)
            .where(
                Outbox.recipient_id == member_id,
                Outbox.kind == "family",
                Outbox.status == "pending",
                Outbox.event_id.in_(select(DoseEvent.id).where(DoseEvent.patient_id == patient_id)),
            )
            .values(status="cancelled")
        )
        audit(db, user.id, patient_id, "family.revoked")


@care.post("/patients/{patient_id}/medications", status_code=201)
async def new_medication(
    patient_id: UUID, data: MedicationInput, user: CurrentUser, db: Database
) -> MedicationView:
    await owned_patient(db, patient_id, user)
    row = Medication(patient_id=patient_id, **data.model_dump())
    db.add(row)
    await db.flush()
    audit(db, user.id, row.id, "medication.created")
    return MedicationView.model_validate(row)


@care.get("/patients/{patient_id}/medications")
async def medications(
    patient_id: UUID,
    user: CurrentUser,
    db: Database,
    limit: PageSize = 30,
    after: UUID | None = None,
) -> list[MedicationView]:
    await visible_patient(db, patient_id, user)
    query = (
        select(Medication)
        .where(Medication.patient_id == patient_id)
        .order_by(Medication.id)
        .limit(limit)
    )
    if after:
        query = query.where(Medication.id > after)
    return [MedicationView.model_validate(row) for row in await db.scalars(query)]


async def owned_medication(db: Database, medication_id: UUID, user: CurrentUser) -> Medication:
    return required(
        await db.scalar(
            select(Medication)
            .join(Patient, Patient.id == Medication.patient_id)
            .where(Medication.id == medication_id, Patient.owner_id == user.id)
        )
    )


@care.put("/medications/{medication_id}/stock")
async def set_stock(
    medication_id: UUID, data: StockInput, user: CurrentUser, db: Database
) -> MedicationView:
    row = await owned_medication(db, medication_id, user)
    row.stock = data.stock
    audit(db, user.id, row.id, "inventory.updated")
    return MedicationView.model_validate(row)


@care.post("/medications/{medication_id}/prescriptions", status_code=201)
async def new_prescription(
    medication_id: UUID, data: PrescriptionInput, user: CurrentUser, db: Database
) -> PrescriptionView:
    await owned_medication(db, medication_id, user)
    row = Prescription(medication_id=medication_id, directions=data.directions)
    db.add(row)
    await db.flush()
    audit(db, user.id, row.id, "prescription.recorded")
    return PrescriptionView.model_validate(row)


@care.get("/medications/{medication_id}/prescriptions")
async def prescriptions(
    medication_id: UUID,
    user: CurrentUser,
    db: Database,
    limit: PageSize = 30,
    after: UUID | None = None,
) -> list[PrescriptionView]:
    await owned_medication(db, medication_id, user)
    query = (
        select(Prescription)
        .where(Prescription.medication_id == medication_id)
        .order_by(Prescription.id)
        .limit(limit)
    )
    if after:
        query = query.where(Prescription.id > after)
    return [PrescriptionView.model_validate(row) for row in await db.scalars(query)]


def prescription_owner(user_id: UUID):
    return (
        select(Prescription.id)
        .join(Medication, Medication.id == Prescription.medication_id)
        .join(Patient, Patient.id == Medication.patient_id)
        .where(Patient.owner_id == user_id)
    )


@care.post("/prescriptions/{prescription_id}/schedules", status_code=201)
async def new_schedule(
    prescription_id: UUID, data: ScheduleInput, user: CurrentUser, db: Database
) -> ScheduleView:
    required(
        await db.scalar(
            prescription_owner(user.id)
            .where(Prescription.id == prescription_id)
            .with_for_update(of=Prescription)
        )
    )
    days = sum(1 << day for day in set(data.days))
    duplicate = await db.scalar(
        select(Schedule.id)
        .where(
            Schedule.prescription_id == prescription_id,
            Schedule.active,
            Schedule.local_time == data.local_time,
            Schedule.timezone == data.timezone,
            Schedule.days.bitwise_and(days) != 0,
        )
        .limit(1)
    )
    if duplicate is not None:
        raise HTTPException(409, "Schedule already covers one or more of those days")
    row = Schedule(
        prescription_id=prescription_id,
        local_time=data.local_time,
        timezone=data.timezone,
        days=days,
        repeat=data.repeat,
        next_due_at=next_occurrence(datetime.now(UTC), data.local_time, data.timezone, days),
    )
    db.add(row)
    await db.flush()
    audit(db, user.id, row.id, "schedule.created")
    return ScheduleView.model_validate(row)


async def add_daily_schedule(
    db: Database,
    user: CurrentUser,
    patient_id: UUID,
    medication: MedicationInput,
    slots: list[ScheduleInput],
) -> list[ScheduleView]:
    # Serialize daily schedule submissions for a profile so repeated requests reuse the medication.
    required(
        await db.scalar(
            select(Patient.id)
            .where(Patient.id == patient_id, Patient.owner_id == user.id)
            .with_for_update()
        )
    )
    matches = list(
        await db.scalars(
            select(Medication.id)
            .where(Medication.patient_id == patient_id, Medication.name == medication.name)
            .limit(2)
        )
    )
    if len(matches) > 1:
        raise HTTPException(409, "Multiple medications with that name")
    medication_id = (
        matches[0] if matches else (await new_medication(patient_id, medication, user, db)).id
    )
    prescription_id = await db.scalar(
        select(Prescription.id)
        .where(Prescription.medication_id == medication_id)
        .order_by(Prescription.id)
        .limit(1)
    )
    if prescription_id is None:
        prescription_id = (
            await new_prescription(
                medication_id, PrescriptionInput(directions="Расписание MedCare"), user, db
            )
        ).id
    duplicate = await db.scalar(
        select(Schedule.id)
        .join(Prescription)
        .where(
            Prescription.medication_id == medication_id,
            Schedule.active,
            Schedule.timezone == slots[0].timezone,
            Schedule.local_time.in_([slot.local_time for slot in slots]),
        )
        .limit(1)
    )
    if duplicate is not None:
        raise HTTPException(409, "One or more times already scheduled")
    return [await new_schedule(prescription_id, slot, user, db) for slot in slots]


@care.post("/patients/{patient_id}/reminders", status_code=201)
async def add_reminders(
    patient_id: UUID, data: DailyScheduleInput, user: CurrentUser, db: Database
) -> list[ScheduleView]:
    slots = [
        ScheduleInput(local_time=clock, timezone=data.timezone, days=list(range(7)), repeat=False)
        for clock in data.times
    ]
    return await add_daily_schedule(db, user, patient_id, MedicationInput(name=data.name), slots)


@care.get("/patients/{patient_id}/reminders")
async def reminders(
    patient_id: UUID,
    user: CurrentUser,
    db: Database,
    limit: PageSize = 30,
    after: UUID | None = None,
) -> list[ReminderView]:
    await visible_patient(db, patient_id, user)
    profile_schedules = (
        select(Schedule, Medication.name)
        .select_from(Schedule)
        .join(Prescription, Prescription.id == Schedule.prescription_id)
        .join(Medication, Medication.id == Prescription.medication_id)
        .join(Patient, Patient.id == Medication.patient_id)
        .where(Patient.id == patient_id, patient_access(user.id))
    )
    order = (Medication.name, Schedule.local_time, Schedule.id)
    query = profile_schedules.where(Schedule.active).order_by(*order).limit(limit)
    if after is not None:
        anchor, name = required(
            (await db.execute(profile_schedules.where(Schedule.id == after))).one_or_none()
        )
        query = query.where(tuple_(*order) > (name, anchor.local_time, after))
    return [
        ReminderView(medication_name=name, **ScheduleView.model_validate(schedule).model_dump())
        for schedule, name in await db.execute(query)
    ]


@care.get("/prescriptions/{prescription_id}/schedules")
async def schedules(
    prescription_id: UUID,
    user: CurrentUser,
    db: Database,
    limit: PageSize = 30,
    after: UUID | None = None,
) -> list[ScheduleView]:
    required(await db.scalar(prescription_owner(user.id).where(Prescription.id == prescription_id)))
    query = (
        select(Schedule)
        .where(Schedule.prescription_id == prescription_id)
        .order_by(Schedule.id)
        .limit(limit)
    )
    if after:
        query = query.where(Schedule.id > after)
    return [ScheduleView.model_validate(row) for row in await db.scalars(query)]


@care.delete("/schedules/{schedule_id}", status_code=204)
async def deactivate_schedule(schedule_id: UUID, user: CurrentUser, db: Database) -> None:
    changed = await db.scalar(
        update(Schedule)
        .where(
            Schedule.id == schedule_id,
            Schedule.active,
            Schedule.prescription_id.in_(prescription_owner(user.id)),
        )
        .values(active=False)
        .returning(Schedule.id)
    )
    if changed:
        audit(db, user.id, schedule_id, "schedule.deactivated")


@care.get("/patients/{patient_id}/doses")
async def doses(
    patient_id: UUID,
    user: CurrentUser,
    db: Database,
    limit: PageSize = 30,
    before: UUID | None = None,
) -> list[DoseHistoryView]:
    await visible_patient(db, patient_id, user)
    entries = (
        select(
            DoseEvent.id,
            DoseEvent.schedule_id,
            DoseEvent.due_at,
            DoseEvent.taken_at,
            Medication.id.label("medication_id"),
            Medication.name.label("medication_name"),
        )
        .select_from(DoseEvent)
        .join(Schedule, Schedule.id == DoseEvent.schedule_id)
        .join(Prescription, Prescription.id == Schedule.prescription_id)
        .join(Medication, Medication.id == Prescription.medication_id)
        .join(Patient, Patient.id == DoseEvent.patient_id)
        .where(DoseEvent.patient_id == patient_id, patient_access(user.id))
        .order_by(DoseEvent.due_at.desc(), DoseEvent.id.desc())
        .limit(limit)
    )
    if before:
        anchor = await db.execute(entries.where(DoseEvent.id == before))
        row = required(anchor.one_or_none())
        entries = entries.where(tuple_(DoseEvent.due_at, DoseEvent.id) < (row.due_at, row.id))
    return [DoseHistoryView.model_validate(row) for row in (await db.execute(entries)).mappings()]


@care.post("/doses/{event_id}/confirm")
async def take(event_id: UUID, user: CurrentUser, db: Database) -> DoseView:
    return DoseView.model_validate(required(await confirm_dose(db, event_id, user.id)))


@care.post("/patients/{patient_id}/diary", status_code=201)
async def add_diary(
    patient_id: UUID, data: DiaryInput, user: CurrentUser, db: Database
) -> DiaryView:
    await owned_patient(db, patient_id, user)
    row = DiaryEntry(patient_id=patient_id, note=data.note)
    db.add(row)
    await db.flush()
    audit(db, user.id, row.id, "diary.created")
    return DiaryView.model_validate(row)


@care.get("/patients/{patient_id}/diary")
async def diary(
    patient_id: UUID,
    user: CurrentUser,
    db: Database,
    limit: PageSize = 30,
    before: UUID | None = None,
) -> list[DiaryView]:
    # Family invitations cover medication follow-up. Diary access requires separate consent.
    await owned_patient(db, patient_id, user)
    query = (
        select(DiaryEntry)
        .where(DiaryEntry.patient_id == patient_id)
        .order_by(DiaryEntry.created_at.desc(), DiaryEntry.id.desc())
        .limit(limit)
    )
    if before:
        anchor = required(await db.scalar(query.where(DiaryEntry.id == before)))
        query = query.where(
            tuple_(DiaryEntry.created_at, DiaryEntry.id) < (anchor.created_at, anchor.id)
        )
    return [DiaryView.model_validate(row) for row in await db.scalars(query)]


@care.get("/patients/{patient_id}/analytics")
async def analytics(patient_id: UUID, user: CurrentUser, db: Database) -> dict[str, int]:
    await visible_patient(db, patient_id, user)
    now = datetime.now(UTC)
    recorded, confirmed = (
        await db.execute(
            select(func.count(), func.count(DoseEvent.taken_at)).where(
                DoseEvent.patient_id == patient_id,
                DoseEvent.due_at >= now - timedelta(days=30),
                DoseEvent.due_at <= now,
            )
        )
    ).one()
    return {"recorded": recorded, "confirmed": confirmed, "unconfirmed": recorded - confirmed}


@care.get("/patients/{patient_id}/reports/doses.csv")
async def dose_report(
    patient_id: UUID, user: CurrentUser, db: Database, days: Annotated[int, Query(ge=1, le=90)] = 30
) -> Response:
    await owned_patient(db, patient_id, user)
    now = datetime.now(UTC)
    day = cast(func.timezone("UTC", DoseEvent.due_at), Date)
    start = datetime.combine(now.date() - timedelta(days=days - 1), time.min, UTC)
    counts = await db.execute(
        select(day, func.count(), func.count(DoseEvent.taken_at))
        .where(
            DoseEvent.patient_id == patient_id,
            DoseEvent.due_at >= start,
            DoseEvent.due_at <= now,
        )
        .group_by(day)
        .order_by(day)
    )
    csv_file = StringIO(newline="")
    writer = csv.writer(csv_file)
    writer.writerow(("day_utc", "recorded", "confirmed", "unconfirmed"))
    writer.writerows((date, total, taken, total - taken) for date, total, taken in counts)
    audit(db, user.id, patient_id, "report.exported")
    return Response(
        csv_file.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="medcare-dose-report.csv"'},
    )

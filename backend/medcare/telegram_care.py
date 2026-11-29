from base64 import urlsafe_b64decode, urlsafe_b64encode
from datetime import time
from uuid import UUID
from zoneinfo import ZoneInfo

from aiogram import F, Router
from aiogram.filters import Command, CommandObject, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select, tuple_

from medcare import care
from medcare.access import get_or_register_user, patient_access
from medcare.models import DoseEvent, FamilyGrant, Medication, Patient, Prescription, Schedule
from medcare.schemas import (
    AcceptInput,
    InviteInput,
    MedicationInput,
    PatientInput,
    PrescriptionInput,
    ScheduleInput,
)

TIMEZONE = "Asia/Tashkent"


def button(label, action, resource=None):
    data = f"care:{action}"
    if resource is not None:
        data += f":{resource}"
    return InlineKeyboardButton(text=label, callback_data=data)


async def reply(message, body, rows=(), *, share=False):
    markup = InlineKeyboardMarkup(inline_keyboard=list(rows)) if rows else None
    await message.answer(body, reply_markup=markup, protect_content=not share)


def menu():
    return [
        [button("Напоминания", "reminders"), button("История приёмов", "history")],
        [button("Добавить расписание", "schedule")],
        [button("Близкие", "family"), button("Создать профиль", "profile")],
    ]


def schedule_input(raw):
    parts = [part.strip() for part in raw.split("|")]
    if len(parts) not in (2, 3):
        raise ValueError("Expected a medication name and one or more times")
    medication = MedicationInput(name=parts[0])
    clocks = parts[1].split()
    if not 1 <= len(clocks) <= 3:
        raise ValueError("Expected one to three distinct times")
    slots = [
        ScheduleInput(
            local_time=time(int(clock[:2]), int(clock[3:])),
            timezone=parts[2] if len(parts) == 3 else TIMEZONE,
            days=list(range(7)),
            repeat=False,
        )
        for clock in clocks
        if len(clock) == 5
        and clock[2] == ":"
        and clock.isascii()
        and clock[:2].isdigit()
        and clock[3:].isdigit()
    ]
    if len(slots) != len(clocks) or len({slot.local_time for slot in slots}) != len(clocks):
        raise ValueError("Expected distinct times in HH:MM format")
    return medication, slots


async def add_daily_schedule(db, user, patient_id, medication, slots):
    # Serialize chat submissions for a profile so repeated requests reuse the medication.
    care.required(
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
        matches[0] if matches else (await care.new_medication(patient_id, medication, user, db)).id
    )
    prescription_id = await db.scalar(
        select(Prescription.id)
        .where(Prescription.medication_id == medication_id)
        .order_by(Prescription.id)
        .limit(1)
    )
    if prescription_id is None:
        prescription_id = (
            await care.new_prescription(
                medication_id, PrescriptionInput(directions="Напоминание из Telegram"), user, db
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
    for slot in slots:
        await care.new_schedule(prescription_id, slot, user, db)


async def reminder_page(db, user, patient_id, cursor):
    patient = await care.visible_patient(db, patient_id, user)
    profile_schedules = (
        select(Schedule, Medication.name)
        .select_from(Schedule)
        .join(Prescription, Prescription.id == Schedule.prescription_id)
        .join(Medication, Medication.id == Prescription.medication_id)
        .where(Medication.patient_id == patient_id)
    )
    order = (Medication.name, Schedule.local_time, Schedule.id)
    query = profile_schedules.where(Schedule.active).order_by(*order).limit(11)
    if cursor:
        anchor, name = care.required(
            (await db.execute(profile_schedules.where(Schedule.id == cursor))).one_or_none()
        )
        query = query.where(tuple_(*order) > (name, anchor.local_time, cursor))
    entries = (await db.execute(query)).all()
    lines = []
    rows = []
    for index, (schedule, name) in enumerate(entries[:10], 1):
        days = ", ".join(
            day
            for bit, day in enumerate(("пн", "вт", "ср", "чт", "пт", "сб", "вс"))
            if schedule.days & (1 << bit)
        )
        clock = f"{schedule.local_time:%H:%M}"
        lines.append(f"{index}. {name} · {clock} ({schedule.timezone}) · {days}")
        if patient.owner_id == user.id:
            rows.append([button(f"Отключить №{index} ({clock})", "stop", schedule.id)])
    if len(entries) > 10:
        rows.append([page_button("Далее", "reminders", patient_id, entries[9][0].id)])
    return "\n".join(
        [f"Напоминания · {patient.name}", *(lines or ["Активных напоминаний нет."])]
    ), rows


def page_button(label, action, patient_id, cursor):
    # Two UUIDs fit Telegram's 64-byte callback limit as URL-safe base64.
    token = urlsafe_b64encode(patient_id.bytes + cursor.bytes).decode().rstrip("=")
    return button(label, action, token)


def callback_ids(value):
    if len(value) == 43:
        raw = urlsafe_b64decode(value + "=")
        return UUID(bytes=raw[:16]), UUID(bytes=raw[16:])
    return UUID(value), None


async def history_page(db, user, patient_id, cursor):
    patient = await care.visible_patient(db, patient_id, user)
    entries = await care.doses(patient_id, user, db, limit=11, before=cursor)
    zone = ZoneInfo(TIMEZONE)
    lines = []
    rows = []
    for index, entry in enumerate(entries[:10], 1):
        clock = entry.due_at.astimezone(zone)
        status = (
            f"принято {entry.taken_at.astimezone(zone):%d.%m %H:%M}"
            if entry.taken_at
            else "без подтверждения"
        )
        lines.append(f"{index}. {clock:%d.%m %H:%M} · {entry.medication_name} · {status}")
        if entry.taken_at is None and patient.owner_id == user.id:
            rows.append(
                [
                    InlineKeyboardButton(
                        text=f"Подтвердить №{index}", callback_data=f"take:{entry.id}"
                    )
                ]
            )
    if len(entries) > 10:
        rows.append([page_button("Далее", "history", patient_id, entries[9].id)])
    return "\n".join(
        [f"История приёмов · {patient.name} ({TIMEZONE})", *(lines or ["Записей пока нет."])]
    ), rows


async def family_page(db, user, patient_id):
    patient = await care.owned_patient(db, patient_id, user)
    members = await care.family(patient_id, user, db)
    rows = []
    lines = []
    for index, member in enumerate(members, 1):
        name = member["display_name"] or f"Получатель {index}"
        status = "получает уведомления" if member["notify"] else "доступ к профилю"
        lines.append(f"{index}. {name} · {status}")
        rows.append(
            [page_button(f"Отключить доступ №{index}", "revoke", patient_id, member["user_id"])]
        )
    rows.append([button("Создать приглашение", "invite", patient_id)])
    return "\n".join(
        [f"Близкие · {patient.name}", *(lines or ["Близкие пока не подключены."])]
    ), rows


def build_care_router(sessions, open_web):
    router = Router()
    router.message.filter(F.chat.type == "private", F.from_user)
    router.callback_query.filter(F.message.chat.type == "private")

    @router.message(Command("start", "help", "cancel"))
    async def start(message: Message, state: FSMContext) -> None:
        await state.clear()
        async with sessions.begin() as db:
            user = await get_or_register_user(db, message.from_user.id)
        await reply(
            message,
            "В «Напоминаниях» видно расписание, а в «Истории приёмов» можно проверить "
            "и подтвердить приём. Чтобы настроить график, выберите «Добавить расписание». "
            "Подключить получателей можно в разделе «Близкие».\n\n"
            "/signin — код входа в браузере.",
            [*menu(), [open_web(user.locale)]],
        )

    @router.message(Command("join"))
    async def join(message: Message, command: CommandObject, state: FSMContext) -> None:
        try:
            code, _, name = (command.args or "").partition(" ")
            data = AcceptInput(code=code, name=name.strip() or None)
            async with sessions.begin() as db:
                user = await get_or_register_user(db, message.from_user.id)
                profile = await care.accept_invite(data, user, db)
        except (HTTPException, ValidationError):
            await reply(message, "Приглашение недоступно или введено неверно.")
            return
        await state.clear()
        await reply(message, f"Подключён профиль «{profile.name}».", menu())

    @router.callback_query(F.data.startswith("care:"))
    async def action(callback: CallbackQuery, state: FSMContext) -> None:
        await callback.answer()
        await state.clear()
        message = callback.message
        _, action, *args = callback.data.split(":")
        share = False
        rows = []
        try:
            async with sessions.begin() as db:
                user = await get_or_register_user(db, callback.from_user.id)
                if action == "profile":
                    body = "Введите имя профиля. Для отмены используйте /cancel."
                    await state.set_state("care_profile")
                elif action in {"reminders", "history", "schedule", "family"} and not args:
                    access = (
                        Patient.owner_id == user.id
                        if action in {"schedule", "family"}
                        else patient_access(user.id)
                    )
                    profiles = list(
                        await db.scalars(select(Patient).where(access).order_by(Patient.name))
                    )
                    body = "Выберите профиль." if profiles else "Сначала создайте профиль."
                    rows = [[button(profile.name, action, profile.id)] for profile in profiles] or [
                        [button("Создать профиль", "profile")]
                    ]
                elif args:
                    resource, cursor = callback_ids(args[0])
                    if action == "reminders":
                        body, rows = await reminder_page(db, user, resource, cursor)
                    elif action == "history":
                        body, rows = await history_page(db, user, resource, cursor)
                    elif action == "schedule":
                        patient = await care.owned_patient(db, resource, user)
                        body = (
                            f"График для «{patient.name}». Введите название и 1–3 времени "
                            "через пробел.\n\nПример: Лекарство | 08:00 14:00 20:00\n"
                            f"Часовой пояс по умолчанию — {TIMEZONE}. Другой можно дописать "
                            "через |, например Europe/Moscow. Для отмены используйте /cancel."
                        )
                        await state.set_data({"patient_id": str(resource)})
                        await state.set_state("care_schedule")
                    elif action == "family":
                        body, rows = await family_page(db, user, resource)
                    elif action == "invite":
                        invite = await care.new_invite(resource, InviteInput(notify=True), user, db)
                        body = (
                            "Перешлите это сообщение одному близкому. Приглашение одноразовое "
                            "и действует 12 часов. Для каждого близкого создайте отдельное.\n\n"
                            "Чтобы принять доступ к расписанию и получать напоминания, "
                            "отправьте боту команду ниже. В конце можно дописать своё имя.\n\n"
                            f"/join {invite['code']}"
                        )
                        share = True
                    elif action == "revoke" and cursor:
                        await care.revoke(resource, cursor, user, db)
                        body, rows = await family_page(db, user, resource)
                    elif action == "stop":
                        await care.deactivate_schedule(resource, user, db)
                        body = "Напоминание отключено или уже недоступно."
                    elif action == "who":
                        patient_name = await db.scalar(
                            select(Patient.name)
                            .join(DoseEvent, DoseEvent.patient_id == Patient.id)
                            .join(FamilyGrant, FamilyGrant.patient_id == Patient.id)
                            .where(
                                DoseEvent.id == resource,
                                FamilyGrant.user_id == user.id,
                                FamilyGrant.revoked_at.is_(None),
                                FamilyGrant.notify,
                            )
                        )
                        body = f"Профиль «{care.required(patient_name)}»."
                    else:
                        return
                else:
                    return
        except (HTTPException, ValueError):
            body, rows = "Запись недоступна.", []
        for offset in range(0, max(len(rows), 1), 90):
            await reply(message, body, rows[offset : offset + 90], share=share)

    @router.message(StateFilter("care_profile", "care_schedule"), F.text, ~F.text.startswith("/"))
    async def save(message: Message, state: FSMContext) -> None:
        mode = await state.get_state()
        try:
            async with sessions.begin() as db:
                user = await get_or_register_user(db, message.from_user.id)
                if mode == "care_profile":
                    profile = await care.add_patient(PatientInput(name=message.text), user, db)
                    body = f"Профиль «{profile.name}» создан."
                else:
                    medication, slots = schedule_input(message.text)
                    patient_id = UUID((await state.get_data())["patient_id"])
                    await add_daily_schedule(db, user, patient_id, medication, slots)
                    times = ", ".join(f"{slot.local_time:%H:%M}" for slot in slots)
                    body = f"{medication.name} · ежедневно в {times} ({slots[0].timezone})."
        except (ValueError, ValidationError):
            hint = (
                "Введите имя длиной от 1 до 100 символов."
                if mode == "care_profile"
                else "Введите по образцу: Лекарство | 08:00 20:00."
            )
            await reply(message, hint)
            return
        except HTTPException as exc:
            body = (
                "Время уже есть в графике или в профиле несколько лекарств с таким названием. "
                "Проверьте «Напоминания»."
                if exc.status_code == 409
                else "Профиль недоступен."
            )
        await state.clear()
        await reply(message, body, menu())

    return router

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
from sqlalchemy import select

from medcare import care
from medcare.access import get_or_register_user, patient_access, register_private_chat
from medcare.health import today
from medcare.models import DoseEvent, FamilyGrant, Patient
from medcare.schemas import (
    AcceptInput,
    InviteInput,
    MedicationInput,
    PatientInput,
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


async def reminder_page(db, user, patient_id, cursor):
    patient = await care.visible_patient(db, patient_id, user)
    entries = await care.reminders(patient_id, user, db, limit=11, after=cursor)
    lines = []
    rows = []
    for index, schedule in enumerate(entries[:10], 1):
        days = ", ".join(
            day
            for bit, day in enumerate(("пн", "вт", "ср", "чт", "пт", "сб", "вс"))
            if schedule.days & (1 << bit)
        )
        clock = f"{schedule.local_time:%H:%M}"
        lines.append(
            f"{index}. {schedule.medication_name} · {clock} ({schedule.timezone}) · {days}"
        )
        if patient.owner_id == user.id:
            rows.append([button(f"Отключить №{index} ({clock})", "stop", schedule.id)])
    if len(entries) > 10:
        rows.append([page_button("Далее", "reminders", patient_id, entries[9].id)])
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
        if member["role"] != "OWNER":
            rows.append(
                [page_button(f"Отключить доступ №{index}", "revoke", patient_id, member["user_id"])]
            )
    rows.append([button("Создать приглашение", "invite", patient_id)])
    rows.append([button("Пригласить по Telegram ID", "invite_id", patient_id)])
    return "\n".join(
        [f"Близкие · {patient.name}", *(lines or ["Близкие пока не подключены."])]
    ), rows


def build_care_router(sessions, open_web):
    router = Router()
    router.message.filter(F.chat.type == "private", F.from_user)
    router.callback_query.filter(F.message.chat.type == "private")

    @router.message(Command("start", "help", "cancel"))
    async def start(message: Message, state: FSMContext, command: CommandObject) -> None:
        await state.clear()
        async with sessions.begin() as db:
            user = await register_private_chat(
                db,
                message.from_user.id,
                message.chat.id,
                message.from_user.full_name,
                message.from_user.username,
            )
        if command.args and command.args.startswith("join_"):
            await join_code(message, command.args[5:], state)
            return
        await reply(
            message,
            "В «Напоминаниях» видно расписание, а в «Истории приёмов» можно проверить "
            "и подтвердить приём. Чтобы настроить график, выберите «Добавить расписание». "
            "Подключить получателей можно в разделе «Близкие».\n\n"
            "/id — ваш Telegram ID. /signin — код входа в браузере.",
            [
                [open_web(user.locale)],
                [button("Сегодняшнее расписание", "today")],
                [button("Мои уведомления", "my_notices"), button("Помощь", "help")],
                *menu(),
            ],
        )

    async def join_code(message: Message, raw: str, state: FSMContext) -> None:
        try:
            code, _, name = raw.partition(" ")
            data = AcceptInput(code=code, name=name.strip() or None)
            async with sessions.begin() as db:
                user = await register_private_chat(
                    db,
                    message.from_user.id,
                    message.chat.id,
                    message.from_user.full_name,
                    message.from_user.username,
                )
                profile = await care.accept_invite(data, user, db)
        except (HTTPException, ValidationError):
            await reply(message, "Приглашение недоступно или введено неверно.")
            return
        await state.clear()
        await reply(message, f"Подключён профиль «{profile.name}».", menu())

    @router.message(Command("join"))
    async def join(message: Message, command: CommandObject, state: FSMContext) -> None:
        await join_code(message, command.args or "", state)

    @router.message(Command("id"))
    async def show_id(message: Message) -> None:
        async with sessions.begin() as db:
            await register_private_chat(
                db,
                message.from_user.id,
                message.chat.id,
                message.from_user.full_name,
                message.from_user.username,
            )
        await reply(message, f"Ваш Telegram ID: {message.from_user.id}")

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
                elif action == "help":
                    body = "Управляйте курсами и семейным доступом в Family Health. /id показывает Telegram ID, /signin выдаёт код входа в браузере."
                    rows = [[open_web(user.locale)]]
                elif action == "my_notices":
                    body = "Настройте личный режим, график или паузу в настройках Family Health."
                    rows = [[open_web(user.locale)]]
                elif action in {"reminders", "history", "schedule", "family", "today"} and not args:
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
                    elif action == "today":
                        result = await today(resource, user, db)
                        zone = ZoneInfo(user.timezone)
                        lines = [
                            f"{item['due_at'].astimezone(zone):%H:%M} · {item['medication_name']}"
                            for item in result["entries"][:15]
                        ]
                        body = "\n".join(
                            ["Сегодняшнее расписание", *(lines or ["На сегодня записей нет."])]
                        )
                        rows = [[open_web(user.locale)]]
                    elif action == "history":
                        body, rows = await history_page(db, user, resource, cursor)
                    elif action == "schedule":
                        patient = await care.owned_patient(db, resource, user)
                        body = (
                            f"Введите название лекарства для профиля «{patient.name}». "
                            "Для отмены используйте /cancel."
                        )
                        await state.set_data({"patient_id": str(resource)})
                        await state.set_state("care_schedule")
                    elif action == "family":
                        body, rows = await family_page(db, user, resource)
                    elif action == "invite_id":
                        await care.owned_patient(db, resource, user)
                        await state.set_data({"patient_id": str(resource)})
                        await state.set_state("care_invite_id")
                        body = (
                            "Введите Telegram ID близкого. Он может узнать его командой /id у бота."
                        )
                    elif action == "invite":
                        invite = await care.new_invite(resource, InviteInput(notify=True), user, db)
                        body = (
                            "Перешлите это сообщение одному близкому. Приглашение одноразовое "
                            "и действует 12 часов. Для каждого близкого создайте отдельное.\n\n"
                            "Чтобы принять доступ к расписанию и получать напоминания с названиями лекарств, "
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

    @router.message(
        StateFilter("care_profile", "care_schedule", "care_times", "care_invite_id"),
        F.text,
        ~F.text.startswith("/"),
    )
    async def save(message: Message, state: FSMContext) -> None:
        mode = await state.get_state()
        share = False
        try:
            if mode == "care_schedule" and "|" not in message.text:
                medication = MedicationInput(name=message.text)
                await state.update_data(medication=medication.name)
                await state.set_state("care_times")
                await reply(
                    message,
                    f"Во сколько напоминать о «{medication.name}»? Введите от 1 до 3 "
                    "времён через пробел, например 08:00 14:00 20:00.\n"
                    f"По умолчанию — {TIMEZONE}. Другой пояс можно добавить через |.",
                )
                return
            async with sessions.begin() as db:
                user = await get_or_register_user(db, message.from_user.id)
                if mode == "care_profile":
                    profile = await care.add_patient(PatientInput(name=message.text), user, db)
                    body = f"Профиль «{profile.name}» создан."
                elif mode == "care_invite_id":
                    patient_id = UUID((await state.get_data())["patient_id"])
                    invite = await care.new_invite(
                        patient_id,
                        InviteInput(notify=True, telegram_id=int(message.text.strip())),
                        user,
                        db,
                    )
                    body = (
                        "Перешлите близкому приглашение. Код привязан к его Telegram ID "
                        "и действует 12 часов. Команда подтверждает доступ и получение "
                        "напоминаний с названиями лекарств.\n\n"
                        f"/join {invite['code']}"
                    )
                    share = True
                else:
                    data = await state.get_data()
                    raw = (
                        f"{data['medication']} | {message.text}"
                        if mode == "care_times"
                        else message.text
                    )
                    medication, slots = schedule_input(raw)
                    patient_id = UUID(data["patient_id"])
                    await care.add_daily_schedule(db, user, patient_id, medication, slots)
                    times = ", ".join(f"{slot.local_time:%H:%M}" for slot in slots)
                    body = f"{medication.name} · ежедневно в {times} ({slots[0].timezone})."
        except (ValueError, ValidationError):
            hint = {
                "care_profile": "Введите имя длиной от 1 до 100 символов.",
                "care_schedule": "Введите название лекарства или строку вида Лекарство | 08:00 20:00.",
                "care_times": "Введите от 1 до 3 разных времён, например 08:00 20:00.",
                "care_invite_id": "Введите числовой Telegram ID, который близкий получил командой /id.",
            }[mode]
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
        await reply(message, body, () if share else menu(), share=share)

    return router

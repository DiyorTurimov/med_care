import asyncio
import logging
from datetime import UTC, datetime, timedelta
from time import monotonic
from uuid import UUID

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.exceptions import (
    ClientDecodeError,
    TelegramAPIError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)
from aiogram.filters import Command
from aiogram.methods import GetUpdates
from aiogram.types import (
    CallbackQuery,
    ErrorEvent,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from medcare.access import confirm_dose, get_or_register_user
from medcare.models import BrowserProof, User
from medcare.scheduler import VALID_FOR, Delivery, DeliveryResult, scheduler_loop
from medcare.security import digest, opaque_token

LOG = logging.getLogger("medcare.telegram")
LOCK_ID = 64460265013653781

STRINGS = {
    "ru": {
        "initial": "У вас запланированное напоминание. Проверьте расписание MedCare.",
        "repeat": "Запись о приёме пока не подтверждена. Проверьте расписание MedCare.",
        "family": "В общем профиле есть запись без подтверждения. Проверьте статус в MedCare.",
        "details": "Запись из вашего расписания",
        "confirm": "Подтвердить приём",
        "confirmed": "Приём подтверждён.",
        "unavailable": "Запись недоступна.",
        "open": "Открыть MedCare",
        "help": "Откройте MedCare для расписания и истории. /signin выдаёт код входа через браузер.",
        "browser": "Одноразовый код входа в MedCare. Действует 5 минут. Никому не передавайте.",
    },
    "uz-Latn": {
        "initial": "Rejalashtirilgan eslatma bor. MedCare jadvalini tekshiring.",
        "repeat": "Qabul yozuvi hali tasdiqlanmagan. MedCare jadvalini tekshiring.",
        "family": "Umumiy profilda tasdiqlanmagan yozuv bor. MedCare xizmatida holatni tekshiring.",
        "details": "Jadvalingizdagi yozuv",
        "confirm": "Qabulni tasdiqlash",
        "confirmed": "Qabul tasdiqlandi.",
        "unavailable": "Yozuv mavjud emas.",
        "open": "MedCare’ni ochish",
        "help": "Jadval va tarix uchun MedCare’ni oching. /signin brauzerga kirish kodini beradi.",
        "browser": "MedCare uchun bir martalik kirish kodi. 5 daqiqa amal qiladi. Ulashmang.",
    },
    "uz-Cyrl": {
        "initial": "Режалаштирилган эслатма бор. MedCare жадвалини текширинг.",
        "repeat": "Қабул ёзуви ҳали тасдиқланмаган. MedCare жадвалини текширинг.",
        "family": "Умумий профилда тасдиқланмаган ёзув бор. MedCare хизматида ҳолатни текширинг.",
        "details": "Жадвалингиздаги ёзув",
        "confirm": "Қабулни тасдиқлаш",
        "confirmed": "Қабул тасдиқланди.",
        "unavailable": "Ёзув мавжуд эмас.",
        "open": "MedCare’ни очиш",
        "help": "Жадвал ва тарих учун MedCare’ни очинг. /signin браузерга кириш кодини беради.",
        "browser": "MedCare учун бир марталик кириш коди. 5 дақиқа амал қилади. Улашманг.",
    },
}


def strings(locale: str):
    return STRINGS.get(locale, STRINGS["ru"])


def open_button(labels, web_origin: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=labels["open"], web_app=WebAppInfo(url=web_origin))


def delivery_message(delivery: Delivery, web_origin: str) -> tuple[str, InlineKeyboardMarkup]:
    labels = strings(delivery.locale)
    message = labels[delivery.kind]
    if delivery.medication:
        message += f"\n\n{labels['details']}\n{delivery.medication}"
    buttons = [[open_button(labels, web_origin)]]
    if delivery.kind != "family":
        buttons.insert(
            0,
            [
                InlineKeyboardButton(
                    text=labels["confirm"], callback_data=f"take:{delivery.event_id}"
                )
            ],
        )
    return message, InlineKeyboardMarkup(inline_keyboard=buttons)


async def send_delivery(bot: Bot, delivery: Delivery, web_origin: str) -> DeliveryResult:
    remaining = (delivery.due_at + VALID_FOR - datetime.now(UTC)).total_seconds()
    if remaining <= 0:
        return DeliveryResult("expired")
    message, markup = delivery_message(delivery, web_origin)
    try:
        async with asyncio.timeout(min(8, remaining)):
            await bot.send_message(
                delivery.chat_id, message, reply_markup=markup, protect_content=True
            )
    except TelegramRetryAfter as exc:
        return DeliveryResult("retry", max(exc.retry_after, 1))
    except TelegramNetworkError as exc:
        # Connect and DNS failures happen before transmission. Other failures may be post-send.
        if exc.message.startswith(("ClientConnectorError:", "ClientConnectorDNSError:")):
            return DeliveryResult("retry")
        return DeliveryResult("uncertain")
    except (TimeoutError, TelegramServerError, ClientDecodeError):
        return DeliveryResult("uncertain")
    except TelegramAPIError:
        return DeliveryResult("failed")
    return DeliveryResult("sent")


def build_dispatcher(sessions: async_sessionmaker, web_origin: str) -> Dispatcher:
    router = Router()
    router.message.filter(F.chat.type == "private")

    @router.message(Command("start", "help"))
    async def start(message: Message) -> None:
        if message.from_user is None:
            return
        async with sessions.begin() as db:
            user = await get_or_register_user(db, message.from_user.id)
        labels = strings(user.locale)
        await message.answer(
            labels["help"],
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[open_button(labels, web_origin)]]),
        )

    @router.message(Command("signin"))
    async def browser_code(message: Message) -> None:
        if message.from_user is None:
            return
        code = opaque_token()
        async with sessions.begin() as db:
            user = await get_or_register_user(db, message.from_user.id)
            # Serialize replacing the previous code when another login code is requested.
            await db.scalar(select(User.id).where(User.id == user.id).with_for_update())
            await db.execute(delete(BrowserProof).where(BrowserProof.user_id == user.id))
            db.add(
                BrowserProof(
                    digest=digest(code),
                    user_id=user.id,
                    expires_at=datetime.now(UTC) + timedelta(minutes=5),
                )
            )
        await message.answer(f"{strings(user.locale)['browser']}\n\n{code}", protect_content=True)

    @router.callback_query(F.data.startswith("take:"))
    async def take(callback: CallbackQuery) -> None:
        try:
            event_id = UUID(callback.data.removeprefix("take:"))
        except ValueError:
            await callback.answer(strings("ru")["unavailable"])
            return
        async with sessions.begin() as db:
            user = await db.scalar(select(User).where(User.telegram_id == callback.from_user.id))
            event = await confirm_dose(db, event_id, user.id) if user is not None else None
        labels = strings(user.locale if user is not None else "ru")
        await callback.answer(labels["confirmed" if event is not None else "unavailable"])

    @router.errors()
    async def handle_error(event: ErrorEvent) -> bool:
        LOG.warning("telegram_update_failed error_class=%s", type(event.exception).__name__)
        return True

    dispatcher = Dispatcher()
    dispatcher.include_router(router)
    return dispatcher


async def supervise_worker(
    engine: AsyncEngine, sessions: async_sessionmaker, token: str, web_origin: str, state
) -> None:
    # Aiogram errors can contain raw Telegram requests. Emit only application-level diagnostics.
    for name in ("aiogram.dispatcher", "aiogram.event"):
        logging.getLogger(name).disabled = True
    async with Bot(token, session=AiohttpSession(timeout=10)) as bot:
        dispatcher = build_dispatcher(sessions, web_origin)

        @bot.session.middleware()
        async def observe_polling(make_request, bot, method):
            result = await make_request(bot, method)
            if isinstance(method, GetUpdates):
                state.polling_heartbeat = monotonic()
            return result

        async def poll() -> None:
            await dispatcher.start_polling(
                bot,
                handle_signals=False,
                handle_as_tasks=False,
                close_bot_session=False,
            )
            raise RuntimeError("Telegram polling exited")

        while True:
            try:
                async with engine.connect() as conn:
                    await conn.execution_options(isolation_level="AUTOCOMMIT")
                    owned = await conn.scalar(
                        text("SELECT pg_try_advisory_lock(:id)"), {"id": LOCK_ID}
                    )
                    if owned:
                        try:
                            async with asyncio.TaskGroup() as tasks:
                                tasks.create_task(poll())
                                tasks.create_task(
                                    scheduler_loop(
                                        sessions,
                                        lambda delivery: send_delivery(bot, delivery, web_origin),
                                        lambda instant: setattr(
                                            state, "scheduler_heartbeat", instant
                                        ),
                                    )
                                )
                                while True:
                                    state.worker_lease = monotonic()
                                    await asyncio.sleep(10)
                                    await conn.execute(text("SELECT 1"))
                        finally:
                            state.worker_lease = 0.0
                            state.scheduler_heartbeat = 0.0
                            state.polling_heartbeat = 0.0
                            # Advisory locks survive pool check-in, so this connection is closed.
                            await conn.invalidate()
            except Exception as exc:  # noqa: BLE001 - restart the isolated worker after failure
                LOG.warning("telegram_worker_restart error_class=%s", type(exc).__name__)
            await asyncio.sleep(5)

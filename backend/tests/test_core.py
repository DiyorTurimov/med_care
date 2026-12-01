import hashlib
import hmac
import json
from datetime import UTC, datetime, time, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import urlencode
from uuid import uuid4

import pytest
from aiogram.exceptions import TelegramForbiddenError, TelegramNetworkError, TelegramRetryAfter
from aiogram.methods import SendMessage

from medcare.notification_rules import NotificationRules
from medcare.scheduler import Delivery
from medcare.security import verify_init_data
from medcare.telegram import delivery_message, send_delivery
from medcare.time_rules import next_occurrence

BOT_TOKEN = "123456789:synthetic_token_never_used_in_telegram"


def test_notification_windows_and_exceptions():
    rules = NotificationRules.model_validate(
        {
            "mode": "SCHEDULED",
            "week": {"0": [{"start": "09:00", "end": "12:00"}, {"start": "14:00", "end": "18:00"}]},
            "overrides": {"2026-12-01": [{"start": "10:00", "end": "17:00"}], "2026-12-07": []},
            "vacation_start": "2026-12-14",
            "vacation_end": "2026-12-15",
            "pause_until": "2026-11-30T03:30:00Z",
        }
    )
    for instant, expected in (
        ("2026-11-30T04:00:00Z", True),
        ("2026-11-30T03:59:00Z", False),
        ("2026-11-30T07:00:00Z", False),
        ("2026-11-30T09:00:00Z", True),
        ("2026-11-30T13:00:00Z", False),
        ("2026-12-01T05:00:00Z", True),
        ("2026-12-01T12:00:00Z", False),
        ("2026-12-06T09:00:00Z", False),
        ("2026-12-07T05:00:00Z", False),
        ("2026-12-14T05:00:00Z", False),
    ):
        assert rules.allows(datetime.fromisoformat(instant)) is expected
    assert not rules.model_copy(update={"mode": "DISABLED"}).allows(
        datetime.fromisoformat("2026-11-30T04:00:00Z")
    )


def init_data(telegram_id: int, issued_at: datetime, nonce: str = "fixture") -> str:
    fields = {
        "auth_date": str(int(issued_at.timestamp())),
        "query_id": nonce,
        "user": json.dumps({"id": telegram_id, "first_name": "Synthetic"}),
    }
    canonical = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
    key = hmac.digest(b"WebAppData", BOT_TOKEN.encode(), "sha256")
    fields["hash"] = hmac.new(key, canonical.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


def test_telegram_signature_rejects_tampering_duplicates_and_stale_proofs():
    now = datetime.now(UTC)
    proof = init_data(1234, now)
    assert verify_init_data(proof, BOT_TOKEN, now).telegram_id == 1234
    for invalid in (proof.replace("1234", "9876"), proof + "&auth_date=1"):
        with pytest.raises(ValueError):
            verify_init_data(invalid, BOT_TOKEN, now)
    with pytest.raises(ValueError):
        verify_init_data(init_data(1234, now - timedelta(minutes=6)), BOT_TOKEN, now)


def test_recurrence_weekdays_and_dst():
    every_day = 127
    assert next_occurrence(
        datetime(2026, 3, 29, 0, tzinfo=UTC), time(2, 30), "Europe/Berlin", every_day
    ) == datetime(2026, 3, 29, 1, 30, tzinfo=UTC)
    assert next_occurrence(
        datetime(2026, 10, 25, 0, 45, tzinfo=UTC), time(2, 30), "Europe/Berlin", every_day
    ) == datetime(2026, 10, 26, 1, 30, tzinfo=UTC)
    assert next_occurrence(
        datetime(2026, 11, 28, 12, tzinfo=UTC), time(9), "Asia/Tashkent", 1
    ) == datetime(2026, 11, 30, 4, tzinfo=UTC)


@pytest.mark.parametrize("locale", ["ru", "uz-Latn", "uz-Cyrl"])
def test_private_message_has_no_medical_details(locale):
    now = datetime.now(UTC)
    delivery = Delivery(uuid4(), uuid4(), 1, "initial", locale, None, now, now, 1)
    message, markup = delivery_message(delivery, "https://medcare.test")
    assert str(delivery.event_id) not in message
    assert markup.inline_keyboard[0][0].callback_data == f"take:{delivery.event_id}"


@pytest.mark.parametrize(
    ("failure", "expected", "delay"),
    (
        (lambda method: TelegramForbiddenError(method=method, message="blocked"), "failed", 0),
        (
            lambda method: TelegramRetryAfter(method=method, message="rate", retry_after=12),
            "retry",
            12,
        ),
        (
            lambda method: TelegramNetworkError(
                method=method, message="ClientConnectorError: failed"
            ),
            "retry",
            0,
        ),
        (
            lambda method: TelegramNetworkError(method=method, message="read interrupted"),
            "uncertain",
            0,
        ),
        (lambda _method: TimeoutError(), "uncertain", 0),
    ),
)
async def test_telegram_failures_are_classified(failure, expected, delay):
    now = datetime.now(UTC)
    delivery = Delivery(uuid4(), uuid4(), 1, "initial", "ru", "Synthetic fixture", now, now, 1)
    bot = SimpleNamespace(
        send_message=AsyncMock(side_effect=failure(SendMessage(chat_id=1, text="Fixture")))
    )
    result = await send_delivery(bot, delivery, "https://medcare.test")
    assert (result.state, result.retry_after) == (expected, delay)

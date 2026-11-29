import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qsl

PROOF_TTL = timedelta(minutes=5)
SESSION_TTL = timedelta(hours=12)
COOKIE_NAME = "medcare_session"


@dataclass(frozen=True)
class TelegramIdentity:
    telegram_id: int
    proof: str
    expires_at: datetime


def digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def opaque_token() -> str:
    return secrets.token_urlsafe(32)


def verify_init_data(raw: str, token: str, now: datetime) -> TelegramIdentity:
    try:
        if not 1 <= len(raw) <= 8192:
            raise ValueError
        pairs = parse_qsl(raw, strict_parsing=True, max_num_fields=30, errors="strict")
        data = dict(pairs)
        if len(pairs) != len(data):
            raise ValueError
        received = data.pop("hash")
        check = "\n".join(f"{key}={value}" for key, value in sorted(data.items()))
        secret = hmac.digest(b"WebAppData", token.encode(), "sha256")
        expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(received, expected):
            raise ValueError
        issued = datetime.fromtimestamp(int(data["auth_date"]), UTC)
        if issued <= now - PROOF_TTL or issued > now + timedelta(seconds=30):
            raise ValueError
        uid = json.loads(data["user"])["id"]
        if type(uid) is not int or not 0 < uid < 2**52:
            raise ValueError
    except (KeyError, ValueError, OverflowError, TypeError, OSError) as exc:
        raise ValueError("Invalid Telegram authorization") from exc
    return TelegramIdentity(uid, expected, issued + PROOF_TTL)

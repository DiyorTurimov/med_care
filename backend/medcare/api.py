from collections import OrderedDict
from datetime import UTC, datetime
from time import monotonic
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from pydantic import BaseModel, StringConstraints
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from medcare.access import audit, get_or_register_user
from medcare.models import BrowserProof, Session, TelegramProof, User
from medcare.security import COOKIE_NAME, SESSION_TTL, digest, opaque_token, verify_init_data

auth = APIRouter(prefix="/auth", tags=["authentication"])


class LoginRateLimit:
    def __init__(self) -> None:
        self.clients: OrderedDict[str, tuple[float, int]] = OrderedDict()

    def allow(self, client: str) -> bool:
        minute = monotonic() // 60
        previous, count = self.clients.get(client, (minute, 0))
        count = count if previous == minute else 0
        if client not in self.clients and len(self.clients) >= 2048:
            oldest, (oldest_minute, _) = next(iter(self.clients.items()))
            if oldest_minute == minute:
                return False
            self.clients.pop(oldest)
        if count >= 15:
            return False
        self.clients[client] = (minute, count + 1)
        self.clients.move_to_end(client)
        return True


async def transaction(request: Request):
    async with request.app.state.sessions.begin() as db:
        yield db


Database = Annotated[AsyncSession, Depends(transaction, scope="function")]


async def signed_in(
    db: Database, token: Annotated[str | None, Cookie(alias=COOKIE_NAME)] = None
) -> User:
    if token is None or len(token) != 43:
        raise HTTPException(401, "Sign in required")
    user = await db.scalar(
        select(User)
        .join(Session, Session.user_id == User.id)
        .where(Session.digest == digest(token), Session.expires_at > datetime.now(UTC))
    )
    if user is None:
        raise HTTPException(401, "Sign in required")
    return user


CurrentUser = Annotated[User, Depends(signed_in)]


class TelegramLogin(BaseModel):
    init_data: Annotated[str, StringConstraints(min_length=1, max_length=8192)]


class BrowserLogin(BaseModel):
    code: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9_-]{43}$")]


def check_login_limit(request: Request) -> None:
    client = request.client.host if request.client else "unknown"
    if not request.app.state.login_limit.allow(client):
        raise HTTPException(429, "Try again later", headers={"Retry-After": "60"})


async def start_session(
    db: AsyncSession, request: Request, response: Response, user: User, previous_token: str | None
) -> None:
    if previous_token is not None and len(previous_token) == 43:
        await db.execute(delete(Session).where(Session.digest == digest(previous_token)))
    token = opaque_token()
    db.add(
        Session(digest=digest(token), user_id=user.id, expires_at=datetime.now(UTC) + SESSION_TTL)
    )
    audit(db, user.id, user.id, "session.created")
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=int(SESSION_TTL.total_seconds()),
        secure=request.app.state.settings.cookie_secure,
        httponly=True,
        samesite="lax",
        path="/api",
    )


@auth.post("/telegram", status_code=204)
async def telegram_login(
    data: TelegramLogin,
    request: Request,
    response: Response,
    db: Database,
    previous_token: Annotated[str | None, Cookie(alias=COOKIE_NAME)] = None,
) -> None:
    check_login_limit(request)
    settings = request.app.state.settings
    if settings.bot_token is None:
        raise HTTPException(503, "Telegram sign-in unavailable")
    try:
        identity = verify_init_data(
            data.init_data, settings.bot_token.get_secret_value(), datetime.now(UTC)
        )
    except ValueError as exc:
        raise HTTPException(401, str(exc)) from exc
    claimed = await db.scalar(
        insert(TelegramProof)
        .values(digest=identity.proof, expires_at=identity.expires_at)
        .on_conflict_do_nothing()
        .returning(TelegramProof.digest)
    )
    if claimed is None:
        raise HTTPException(401, "Telegram authorization already used")
    user = await get_or_register_user(db, identity.telegram_id)
    await start_session(db, request, response, user, previous_token)


@auth.post("/development", status_code=204, include_in_schema=False)
async def development_login(request: Request, response: Response, db: Database) -> None:
    if not request.app.state.settings.dev_login:
        raise HTTPException(404, "Resource unavailable")
    check_login_limit(request)
    user = await get_or_register_user(db, 903000001)
    await start_session(db, request, response, user, None)


@auth.post("/browser", status_code=204)
async def browser_login(
    data: BrowserLogin,
    request: Request,
    response: Response,
    db: Database,
    previous_token: Annotated[str | None, Cookie(alias=COOKIE_NAME)] = None,
) -> None:
    check_login_limit(request)
    user_id = await db.scalar(
        delete(BrowserProof)
        .where(
            BrowserProof.digest == digest(data.code), BrowserProof.expires_at > datetime.now(UTC)
        )
        .returning(BrowserProof.user_id)
    )
    user = await db.get(User, user_id) if user_id is not None else None
    if user is None:
        raise HTTPException(401, "Invalid or expired authorization code")
    await start_session(db, request, response, user, previous_token)


@auth.post("/logout", status_code=204)
async def logout(
    request: Request,
    response: Response,
    db: Database,
    token: Annotated[str | None, Cookie(alias=COOKIE_NAME)] = None,
) -> None:
    if token is not None and len(token) == 43:
        await db.execute(delete(Session).where(Session.digest == digest(token)))
    response.delete_cookie(
        COOKIE_NAME,
        path="/api",
        secure=request.app.state.settings.cookie_secure,
        httponly=True,
        samesite="lax",
    )

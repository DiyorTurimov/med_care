import asyncio
import os
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text, update
from sqlalchemy.engine import make_url
from test_core import BOT_TOKEN, init_data

from medcare.config import Settings
from medcare.database import build_database
from medcare.main import create_app
from medcare.models import Base, BrowserProof, DoseEvent, Outbox, Schedule, User
from medcare.scheduler import DeliveryResult, claim, finish, materialize, recover_claims
from medcare.security import digest, opaque_token

ORIGIN = "https://medcare.test"


@pytest.fixture
async def database():
    url = os.getenv("MEDCARE_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set MEDCARE_TEST_DATABASE_URL to a migrated disposable PostgreSQL database")
    if make_url(url).database != "medcare_test":
        pytest.fail("Integration tests require a disposable database named medcare_test")
    settings = Settings(
        database_url=url,
        web_origin=ORIGIN,
        bot_token=BOT_TOKEN,
        run_worker=False,
        environment="development",
    )
    engine, sessions = build_database(settings)
    tables = ", ".join(Base.metadata.tables)
    async with engine.begin() as connection:
        await connection.execute(text(f"TRUNCATE {tables} RESTART IDENTITY"))
    try:
        yield settings, sessions
    finally:
        await engine.dispose()


def client(app):
    return AsyncClient(
        transport=ASGITransport(app=app), base_url=ORIGIN, headers={"Origin": ORIGIN}
    )


async def request_json(client, method, path, status, **kwargs):
    result = await client.request(method, "/api" + path, **kwargs)
    assert result.status_code == status, result.text
    return result.json() if result.content else None


async def signin(client, account):
    proof = init_data(account, datetime.now(UTC))
    response = await client.post("/api/auth/telegram", json={"init_data": proof})
    assert response.status_code == 204, response.text
    assert all(
        flag in response.headers["set-cookie"] for flag in ("Secure", "HttpOnly", "SameSite=lax")
    )
    return proof


async def make_schedule(owner, patient_name="Synthetic profile"):
    patient = await request_json(owner, "POST", "/patients", 201, json={"name": patient_name})
    medication = await request_json(
        owner,
        "POST",
        f"/patients/{patient['id']}/medications",
        201,
        json={"name": "Synthetic entry", "stock": 10},
    )
    prescription = await request_json(
        owner,
        "POST",
        f"/medications/{medication['id']}/prescriptions",
        201,
        json={"directions": "Synthetic directions"},
    )
    data = {"local_time": "10:00", "timezone": "Asia/Tashkent", "days": list(range(7))}
    path = f"/prescriptions/{prescription['id']}/schedules"
    schedule = await request_json(owner, "POST", path, 201, json=data)
    return patient["id"], medication["id"], schedule["id"], path, data


async def test_family_access_confirmation_and_browser_sessions(database):
    settings, sessions = database
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        client(app) as owner,
        client(app) as member,
        client(app) as stranger,
    ):
        proof = await signin(owner, 1001)
        await signin(member, 1002)
        await signin(stranger, 1003)
        await request_json(stranger, "POST", "/auth/telegram", 401, json={"init_data": proof})
        patient, medication, schedule, _, _ = await make_schedule(owner)
        await request_json(stranger, "GET", f"/patients/{patient}/doses", 404)
        await request_json(
            stranger, "PUT", f"/medications/{medication}/stock", 404, json={"stock": 5}
        )
        blocked = await owner.post(
            "/api/patients", json={"name": "CSRF"}, headers={"Origin": "https://invalid.test"}
        )
        assert blocked.status_code == 403
        await request_json(owner, "PUT", f"/medications/{medication}/stock", 200, json={"stock": 2})
        await request_json(
            owner, "POST", f"/patients/{patient}/diary", 201, json={"note": "Synthetic note"}
        )
        invite = await request_json(
            owner, "POST", f"/patients/{patient}/invites", 201, json={"notify": True}
        )
        await request_json(member, "POST", "/family/accept", 200, json=invite)
        await request_json(stranger, "POST", "/family/accept", 404, json=invite)
        await request_json(member, "GET", f"/patients/{patient}/diary", 404)

        now = datetime.now(UTC)
        async with sessions.begin() as db:
            await db.execute(
                update(Schedule).where(Schedule.id == UUID(schedule)).values(next_due_at=now)
            )
            assert await materialize(db, now) == 1
        events = await request_json(member, "GET", f"/patients/{patient}/doses", 200)
        dose = events[0]["id"]
        assert events[0]["medication_name"] == "Synthetic entry"
        assert (
            await request_json(member, "GET", f"/patients/{patient}/doses?before={dose}", 200) == []
        )
        await request_json(member, "POST", f"/doses/{dose}/confirm", 404)
        first, second = await asyncio.gather(
            *[request_json(owner, "POST", f"/doses/{dose}/confirm", 200) for _ in range(2)]
        )
        assert first["taken_at"] == second["taken_at"]
        async with sessions.begin() as db:
            outbox = (await db.execute(select(Outbox.kind, Outbox.status))).all()
            assert set(outbox) == {
                ("initial", "cancelled"),
                ("repeat", "cancelled"),
                ("family", "cancelled"),
            }
            user_id = await db.scalar(select(User.id).where(User.telegram_id == 1002))
            code = opaque_token()
            db.add(
                BrowserProof(
                    digest=digest(code), user_id=user_id, expires_at=now + timedelta(minutes=5)
                )
            )
        await request_json(owner, "DELETE", f"/patients/{patient}/family/{user_id}", 204)
        await request_json(member, "GET", f"/patients/{patient}/doses", 404)
        await request_json(member, "POST", "/auth/logout", 204)
        await request_json(member, "GET", "/me", 401)
        await request_json(member, "POST", "/auth/browser", 204, json={"code": code})
        await request_json(member, "GET", "/me", 200)
        await request_json(stranger, "POST", "/auth/browser", 401, json={"code": code})
        summary = await request_json(owner, "GET", f"/patients/{patient}/analytics", 200)
        assert summary == {"recorded": 1, "confirmed": 1, "unconfirmed": 0}
        report = await owner.get(f"/api/patients/{patient}/reports/doses.csv")
        assert report.status_code == 200
        assert report.headers["cache-control"] == "no-store"
        assert report.text.strip().endswith(",1,1,0")


async def test_scheduler_batch_restart_and_rate_limit(database):
    settings, sessions = database
    app = create_app(settings)
    async with app.router.lifespan_context(app), client(app) as owner:
        await signin(owner, 2001)
        _, _, first, endpoint, data = await make_schedule(owner, "Synthetic profile A")
        _, _, second, _, _ = await make_schedule(owner, "Synthetic profile B")
        await request_json(owner, "POST", endpoint, 409, json=data)
        others = [
            await request_json(
                owner, "POST", endpoint, 201, json=data | {"local_time": f"10:{i:02}"}
            )
            for i in range(1, 39)
        ]
        ids = [UUID(second), UUID(first), *(UUID(row["id"]) for row in others)]

    now = datetime.now(UTC)
    async with sessions.begin() as db:
        await db.execute(
            update(Schedule)
            .where(Schedule.id.in_(ids))
            .values(next_due_at=now - timedelta(seconds=10))
        )
        stale_id = uuid4()
        existing = await db.get(Schedule, UUID(first))
        db.add(
            Schedule(
                id=stale_id,
                prescription_id=existing.prescription_id,
                local_time=existing.local_time,
                timezone=existing.timezone,
                days=existing.days,
                repeat=True,
                next_due_at=now - timedelta(days=10),
            )
        )

    async def scheduler_tick():
        async with sessions.begin() as db:
            return await materialize(db, now)

    assert sum(await asyncio.gather(scheduler_tick(), scheduler_tick())) in {41, 42}
    async with sessions.begin() as db:
        # A subsequent loop after a process restart cannot duplicate an occurrence.
        await materialize(db, now)
        event_for_stale = select(DoseEvent.id).where(
            DoseEvent.schedule_id == stale_id, DoseEvent.due_at <= now - timedelta(days=9)
        )
        assert await db.scalar(select(func.count()).select_from(event_for_stale.subquery())) == 1
        assert (
            await db.scalar(
                select(func.count()).select_from(Outbox).where(Outbox.event_id.in_(event_for_stale))
            )
            == 0
        )
        assert (
            await db.scalar(
                select(func.count())
                .select_from(Outbox)
                .where(
                    Outbox.event_id.in_(select(DoseEvent.id).where(DoseEvent.schedule_id.in_(ids)))
                )
            )
            == 80
        )
        delivery = await claim(db, now)
        assert delivery.medication is None

    async with sessions.begin() as db:
        await finish(db, delivery, DeliveryResult("retry", retry_after=45), now)
        assert (await db.get(Outbox, delivery.id)).status == "pending"
    async with sessions.begin() as db:
        assert await claim(db, now + timedelta(seconds=30)) is None
        restarted = await claim(db, now + timedelta(seconds=46))
        assert restarted is not None
    async with sessions.begin() as db:
        await recover_claims(db, now + timedelta(minutes=3))
        assert (await db.get(Outbox, restarted.id)).status == "uncertain"
        assert (await db.get(Outbox, restarted.id)).attempts == restarted.attempts
    async with sessions.begin() as db:
        await recover_claims(db, now + timedelta(hours=3))
        assert await claim(db, now + timedelta(hours=3)) is None
        assert (await db.get(Outbox, delivery.id)).status == "expired"


async def test_fastapi_lifespan_runs_polling_and_delivery(database, monkeypatch):
    from aiogram.client.session.base import BaseSession
    from aiogram.methods import GetMe, GetUpdates, SendMessage
    from aiogram.types import User as TelegramUser

    from medcare import telegram

    settings, sessions = database
    app = create_app(settings)
    async with app.router.lifespan_context(app), client(app) as owner:
        await signin(owner, 3001)
        _, _, schedule, _, _ = await make_schedule(owner)

    async with sessions.begin() as db:
        await db.execute(
            update(Schedule)
            .where(Schedule.id == UUID(schedule))
            .values(next_due_at=datetime.now(UTC))
        )

    delivered = []

    class SyntheticTransport(BaseSession):
        async def make_request(self, bot, method, timeout=None):
            if isinstance(method, GetMe):
                return TelegramUser(id=123456789, is_bot=True, first_name="Fixture")
            if isinstance(method, GetUpdates):
                await asyncio.sleep(0.02)
                return []
            if isinstance(method, SendMessage):
                delivered.append(method)
                return True
            raise AssertionError(type(method).__name__)

        async def close(self):
            pass

        async def stream_content(self, *args, **kwargs):
            raise AssertionError("Unexpected download")
            yield b""

    monkeypatch.setattr(telegram, "AiohttpSession", SyntheticTransport)
    worker_app = create_app(settings.model_copy(update={"run_worker": True}))
    async with worker_app.router.lifespan_context(worker_app), client(worker_app) as health:
        async with asyncio.timeout(8):
            while (await health.get("/health/ready")).status_code != 200:
                await asyncio.sleep(0.05)
        assert len(delivered) == 1
        assert delivered[0].chat_id == 3001
        assert "Synthetic entry" not in delivered[0].text
        async with sessions.begin() as db:
            assert await db.scalar(select(Outbox.status).where(Outbox.kind == "initial")) == "sent"

    started_again = create_app(settings.model_copy(update={"run_worker": True}))
    async with (
        started_again.router.lifespan_context(started_again),
        client(started_again) as health,
    ):
        async with asyncio.timeout(8):
            while (await health.get("/health/ready")).status_code != 200:
                await asyncio.sleep(0.05)
        assert len(delivered) == 1


async def test_private_document_roundtrip_and_access(database):
    settings, _ = database
    app = create_app(settings)
    async with app.router.lifespan_context(app), client(app) as owner, client(app) as member:
        await signin(owner, 3401)
        await signin(member, 3402)
        patient = await request_json(
            owner, "POST", "/patients", 201, json={"name": "Synthetic documents"}
        )
        assert patient["can_manage"]
        patient_id = patient["id"]
        path = f"/api/documents?patient_id={patient_id}"
        headers = {"Content-Type": "application/pdf", "X-Document-Name": "Test%20file.pdf"}
        blob = b"%PDF-1.7\n" + bytes(range(256)) * 720
        invalid = await owner.post(path, headers=headers, content=b"<?xml not a PDF")
        assert invalid.status_code == 415

        async def fragments():
            # The signature spans fragments, and the payload crosses several database chunks.
            for offset in range(0, len(blob), 13_001):
                if offset == 0:
                    yield blob[:3]
                    yield blob[3:13_001]
                else:
                    yield blob[offset : offset + 13_001]

        uploaded = await owner.post(path, headers=headers, content=fragments())
        assert uploaded.status_code == 201, uploaded.text
        document = uploaded.json()
        assert document["name"] == "Test file.pdf"
        assert document["size"] == len(blob)
        invite = await request_json(
            owner, "POST", f"/patients/{patient_id}/invites", 201, json={"notify": False}
        )
        invite["name"] = "Synthetic member"
        profile = await request_json(member, "POST", "/family/accept", 200, json=invite)
        assert not profile["can_manage"]
        await request_json(member, "GET", f"/patients/{patient_id}/documents", 404)
        document_path = f"/api/documents/{document['id']}"
        assert (await member.get(document_path)).status_code == 404
        assert (await member.delete(document_path)).status_code == 404
        result = await owner.get(document_path)
        assert result.content == blob
        assert result.headers["content-disposition"].startswith("attachment;")
        assert result.headers["cache-control"] == "no-store"
        family = await request_json(owner, "GET", f"/patients/{patient_id}/family", 200)
        assert family[0]["display_name"] == "Synthetic member"
        assert (await owner.delete(document_path)).status_code == 204
        assert not await request_json(owner, "GET", f"/patients/{patient_id}/documents", 200)


async def test_external_assistant_requires_consent_and_never_returns_arbitrary_text(
    database, monkeypatch
):
    import importlib

    from pydantic import SecretStr

    assistant_module = importlib.import_module("medcare.assistant")
    settings, sessions = database
    app = create_app(settings.model_copy(update={"ai_api_key": SecretStr("synthetic")}))
    submitted = []

    async def rank(_key, _model, user_context, _options):
        submitted.append(user_context)
        return [2, 0, 3]

    monkeypatch.setattr(assistant_module, "rank_questions", rank)
    async with app.router.lifespan_context(app), client(app) as user:
        await signin(user, 4401)
        payload = {"topic": "monitoring", "context": "Synthetic context"}
        local = await request_json(user, "POST", "/assistant/questions", 200, json=payload)
        await request_json(
            user, "POST", "/assistant/questions", 422, json=payload | {"external": True}
        )
        assert submitted == []
        result = await request_json(
            user,
            "POST",
            "/assistant/questions",
            200,
            json=payload | {"external": True, "consent": True},
        )
        assert submitted == ["Synthetic context"]
        assert result["questions"] == [local["questions"][index] for index in (2, 0, 3)]
    from medcare.models import Audit

    async with sessions() as db:
        record = await db.scalar(select(Audit).where(Audit.action == "assistant.external_consent"))
        assert record is not None


async def test_long_outage_reconstructs_history_without_notices(database):
    from medcare.scheduler import recover_history

    settings, sessions = database
    app = create_app(settings)
    async with app.router.lifespan_context(app), client(app) as owner:
        await signin(owner, 5401)
        _, _, schedule_id, _, _ = await make_schedule(owner)
    schedule_id = UUID(schedule_id)
    now = datetime(2026, 11, 28, 16, tzinfo=UTC)
    first = datetime(2026, 11, 18, 5, tzinfo=UTC)
    async with sessions.begin() as db:
        await db.execute(
            update(Schedule).where(Schedule.id == schedule_id).values(next_due_at=first)
        )
        assert await materialize(db, now) == 1
    for expected in (5, 9, 11, 11):
        async with sessions.begin() as db:
            await recover_history(db)
            entries = (
                await db.scalars(
                    select(DoseEvent)
                    .where(DoseEvent.schedule_id == schedule_id)
                    .order_by(DoseEvent.due_at)
                )
            ).all()
            assert [item.due_at for item in entries] == [
                first + timedelta(days=days) for days in range(expected)
            ]
            assert all(item.taken_at is None for item in entries)
            assert await db.scalar(select(func.count()).select_from(Outbox)) == 0
    async with sessions.begin() as db:
        assert not (await db.get(Schedule, schedule_id)).history_from

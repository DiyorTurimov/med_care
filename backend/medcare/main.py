import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from time import monotonic

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from medcare.api import LoginRateLimit, auth
from medcare.assistant import assistant
from medcare.care import care
from medcare.config import Settings
from medcare.database import build_database
from medcare.documents import FILE_LIMIT, UPLOAD_PATH, documents
from medcare.health import IMAGE_LIMIT, health
from medcare.models import Schedule

LOG = logging.getLogger("medcare")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    settings.validate_runtime()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        engine, sessions = build_database(settings)
        app.state.sessions = sessions
        app.state.scheduler_heartbeat = 0.0
        app.state.worker_lease = 0.0
        app.state.polling_heartbeat = 0.0
        task = None
        try:
            async with engine.connect() as conn:
                await conn.execute(select(Schedule.id).limit(0))
            if settings.run_worker and settings.bot_token:
                from medcare.telegram import supervise_worker

                task = asyncio.create_task(
                    supervise_worker(
                        engine,
                        sessions,
                        settings.bot_token.get_secret_value(),
                        settings.web_origin,
                        app.state,
                    )
                )
            yield
        finally:
            try:
                if task is not None:
                    task.cancel()
                    with suppress(asyncio.CancelledError):
                        await task
            finally:
                await engine.dispose()

    docs = settings.environment == "development"
    app = FastAPI(
        title="MedCare Family",
        lifespan=lifespan,
        docs_url="/docs" if docs else None,
        redoc_url=None,
        openapi_url="/openapi.json" if docs else None,
    )
    app.state.settings = settings
    app.state.login_limit = LoginRateLimit()
    app.state.upload_slot = asyncio.Lock()
    app.state.assistant_slot = asyncio.Lock()
    if not docs:
        from urllib.parse import urlsplit

        app.add_middleware(
            TrustedHostMiddleware,
            allowed_hosts=[urlsplit(settings.web_origin).hostname, "localhost", "127.0.0.1"],
        )

    @app.middleware("http")
    async def security_controls(request: Request, call_next):
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            if request.headers.get("origin") != settings.web_origin:
                return JSONResponse({"detail": "Origin rejected"}, status_code=403)
            length = request.headers.get("content-length", "")
            uploading = request.method == "POST" and request.url.path == UPLOAD_PATH
            maximum = FILE_LIMIT if uploading else 16_384
            if (
                request.method == "PUT"
                and request.url.path.startswith(("/api/patients/", "/api/medications/"))
                and request.url.path.endswith("/photo")
            ):
                maximum = IMAGE_LIMIT
            if length.isdigit() and int(length) > maximum:
                return JSONResponse({"detail": "Payload too large"}, status_code=413)
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_input(_request: Request, _exc: RequestValidationError):
        return JSONResponse({"detail": "Invalid request fields"}, status_code=422)

    @app.exception_handler(SQLAlchemyError)
    async def unavailable_database(_request: Request, exc: SQLAlchemyError):
        LOG.warning("database_request_failed error_class=%s", type(exc).__name__)
        return JSONResponse({"detail": "Service temporarily unavailable"}, status_code=503)

    @app.get("/health/live", include_in_schema=False)
    async def live():
        return {"status": "ok"}

    @app.get("/health/ready", include_in_schema=False)
    async def ready(request: Request):
        async with request.app.state.sessions() as db:
            await db.execute(text("SELECT 1"))
        if settings.run_worker and settings.bot_token:
            now = monotonic()
            if (
                not all(
                    (
                        app.state.scheduler_heartbeat,
                        app.state.worker_lease,
                        app.state.polling_heartbeat,
                    )
                )
                or now - app.state.scheduler_heartbeat > 35
                or now - app.state.worker_lease > 20
                or now - app.state.polling_heartbeat > 60
            ):
                return JSONResponse({"status": "worker unavailable"}, status_code=503)
        return {"status": "ok"}

    app.include_router(auth, prefix="/api")
    app.include_router(care, prefix="/api")
    app.include_router(health, prefix="/api")
    app.include_router(documents, prefix="/api")
    app.include_router(assistant, prefix="/api")
    return app

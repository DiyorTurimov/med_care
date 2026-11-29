import asyncio
import os

from alembic import context
from sqlalchemy import pool
from sqlalchemy.ext.asyncio import create_async_engine

from medcare.config import postgres_url
from medcare.models import Base


def migrate(connection):
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()


async def online():
    configured = os.environ["MEDCARE_DATABASE_URL"]
    url = postgres_url(configured)
    test_database = url.database == "medcare_test" and configured == os.getenv(
        "MEDCARE_TEST_DATABASE_URL"
    )
    if url.database != "medcare_db" and not test_database:
        raise RuntimeError("Migrations require medcare_db or an explicitly configured medcare_test")
    engine = create_async_engine(url, poolclass=pool.NullPool, hide_parameters=True)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(migrate)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    context.configure(dialect_name="postgresql", target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    asyncio.run(online())

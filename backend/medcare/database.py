from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from medcare.config import Settings


def build_database(settings: Settings) -> tuple[AsyncEngine, async_sessionmaker]:
    engine = create_async_engine(
        settings.database_url.get_secret_value(),
        pool_size=3,
        max_overflow=0,
        pool_timeout=8,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={"command_timeout": 8},
    )
    return engine, async_sessionmaker(engine, expire_on_commit=False)

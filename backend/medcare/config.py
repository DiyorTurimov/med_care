from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


def postgres_url(value: str):
    try:
        url = make_url(value)
    except (ArgumentError, ValueError):
        raise ValueError("Invalid PostgreSQL URL") from None
    if url.drivername != "postgresql+asyncpg":
        raise ValueError("MedCare requires PostgreSQL through asyncpg")
    return url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="MEDCARE_", hide_input_in_errors=True)

    database_url: SecretStr
    web_origin: str
    bot_token: SecretStr | None = None
    bot_username: str | None = Field(default=None, pattern=r"^[A-Za-z][A-Za-z0-9_]{4,31}$")
    ai_api_key: SecretStr | None = None
    ai_model: str = "gpt-4.1-mini"
    run_worker: bool = True
    dev_login: bool = False
    cookie_secure: bool = True
    environment: Literal["production", "development"] = "production"

    @field_validator("web_origin")
    @classmethod
    def validate_origin(cls, value: str) -> str:
        origin = urlsplit(value)
        if (
            origin.scheme not in {"http", "https"}
            or not origin.hostname
            or origin.username is not None
            or origin.password is not None
            or origin.path
            or origin.query
            or origin.fragment
        ):
            raise ValueError("Expected an HTTP(S) origin without a path")
        return value

    def validate_runtime(self) -> None:
        url = postgres_url(self.database_url.get_secret_value())
        if self.dev_login and (
            self.environment != "development"
            or self.run_worker
            or urlsplit(self.web_origin).hostname not in {"localhost", "127.0.0.1", "::1"}
            or url.host not in {"localhost", "127.0.0.1", "::1"}
        ):
            raise ValueError("Dev sign-in requires local development with Telegram worker disabled")
        if self.environment == "production" and (
            url.database != "medcare_db" or url.username != "medcare_user"
        ):
            raise ValueError("Production requires the medcare_user role and medcare_db database")
        if self.environment == "production" and (
            not self.cookie_secure or not self.web_origin.startswith("https://")
        ):
            raise ValueError("Production requires HTTPS and Secure cookies")
        if self.environment == "production" and self.bot_token is None:
            raise ValueError("Production requires a separate Telegram bot token")

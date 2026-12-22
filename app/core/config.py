"""Application configuration loaded from environment variables and `.env`."""

from __future__ import annotations

import logging
from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_SKILL_ID = "amzn1.ask.skill.00000000-0000-0000-0000-000000000000"
_INSECURE_PASSWORDS = {
    "",
    "change-me",
    "change_me",
    "changeme",
    "password",
    "admin",
    "CHANGE_ME_strong_password",
}
_INSECURE_API_KEYS = {
    "",
    "change-me",
    "change_me",
    "dev-api-key",
    "CHANGE_ME_long_random_api_key",
}


class Settings(BaseSettings):
    """Runtime configuration.

    All values can be supplied as environment variables using the upper-case
    field names (for example ``MANAGEMENT_PASSWORD``). A local ``.env`` file is
    read automatically when present.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "Piano Practice Assistant"
    environment: Literal["development", "test", "production"] = "development"
    database_url: str = "sqlite:///./data/piano.db"
    log_level: str = "INFO"

    alexa_skill_id: str = DEFAULT_SKILL_ID
    alexa_verify_signature: bool = True
    alexa_timestamp_tolerance_seconds: int = Field(default=150, ge=1, le=3600)

    management_username: str = "admin"
    management_password: str = "change-me"
    api_key: str = "dev-api-key"

    telegram_bot_token: str = ""
    telegram_allowed_chat_ids: str = ""
    telegram_poll_timeout: int = Field(default=25, ge=1, le=60)

    allowed_hosts: str = "*"
    enable_docs: bool | None = None

    @field_validator("log_level")
    @classmethod
    def _normalise_log_level(cls, value: str) -> str:
        level = value.upper().strip()
        allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        if level not in allowed:
            raise ValueError(f"LOG_LEVEL must be one of {sorted(allowed)}")
        return level

    @field_validator("database_url")
    @classmethod
    def _require_database_url(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("DATABASE_URL must not be empty")
        return value.strip()

    @property
    def docs_enabled(self) -> bool:
        if self.enable_docs is not None:
            return self.enable_docs
        return self.environment != "production"

    @property
    def alexa_skill_ids(self) -> tuple[str, ...]:
        """Skill/application IDs accepted by the /alexa endpoint.

        One ID is usual; several comma-separated IDs are allowed so a
        development skill and a published skill can share a deployment.
        """

        return tuple(part.strip() for part in self.alexa_skill_id.split(",") if part.strip())

    @property
    def telegram_allowed_chat_id_set(self) -> frozenset[int]:
        """Return the valid numeric chat IDs from the comma-separated setting."""

        chat_ids: set[int] = set()
        for part in self.telegram_allowed_chat_ids.split(","):
            part = part.strip()
            if not part:
                continue
            try:
                chat_ids.add(int(part))
            except ValueError:
                # Ignore malformed entries; the bot refuses to start if no valid
                # ID remains.
                continue
        return frozenset(chat_ids)

    def production_problems(self) -> list[str]:
        """Return configuration problems that must be fixed in production."""

        problems: list[str] = []
        if self.management_password.strip() in _INSECURE_PASSWORDS:
            problems.append("MANAGEMENT_PASSWORD must be changed from its default value")
        elif len(self.management_password) < 12:
            problems.append("MANAGEMENT_PASSWORD must be at least 12 characters long")

        if self.api_key.strip() in _INSECURE_API_KEYS:
            problems.append("API_KEY must be changed from its default value")
        elif len(self.api_key) < 16:
            problems.append("API_KEY must be at least 16 characters long")

        if not self.alexa_verify_signature:
            problems.append("ALEXA_VERIFY_SIGNATURE must be true in production")

        skill_ids = self.alexa_skill_ids
        if not skill_ids:
            problems.append("ALEXA_SKILL_ID must list at least one skill ID")
        elif any(not skill_id.startswith("amzn1.ask.skill.") for skill_id in skill_ids):
            problems.append("ALEXA_SKILL_ID does not look like an Alexa skill ID")

        hosts = [host.strip() for host in self.allowed_hosts.split(",") if host.strip()]
        if not hosts:
            problems.append("ALLOWED_HOSTS must list your public hostname in production")
        elif any("*" in host for host in hosts):
            problems.append("ALLOWED_HOSTS must not contain a wildcard in production")

        return problems

    def warn_about_insecure_defaults(self, logger: logging.Logger) -> None:
        if self.environment == "production":
            return
        if self.management_password.strip() in _INSECURE_PASSWORDS:
            logger.warning(
                "MANAGEMENT_PASSWORD is still a development default. "
                "Change it before exposing the app publicly."
            )
        if self.api_key.strip() in _INSECURE_API_KEYS:
            logger.warning(
                "API_KEY is still a development default. Change it before exposing the app publicly."
            )
        if not self.alexa_verify_signature:
            logger.warning(
                "Alexa request signature verification is DISABLED. "
                "Only use this for local testing, never in production."
            )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()

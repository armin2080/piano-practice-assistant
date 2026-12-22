"""Shared test fixtures."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.database import Database
from app.main import create_app
from app.services.history import HistoryService
from app.services.recommendations import RecommendationService
from app.services.repertoire import RepertoireService
from app.services.statistics import StatisticsService

TEST_SKILL_ID = "amzn1.ask.skill.00000000-0000-0000-0000-000000000000"
TEST_PASSWORD = "test-password-123"
TEST_API_KEY = "test-api-key-123456"


class FakeClock:
    def __init__(self, current: datetime | None = None) -> None:
        self.current = current or datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.current

    def advance(self, *, seconds: int = 60) -> None:
        self.current += timedelta(seconds=seconds)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def database(tmp_path: Path) -> Database:
    database = Database(f"sqlite:///{tmp_path / 'test.db'}")
    database.create_all()
    yield database
    database.dispose()


@pytest.fixture
def session(database: Database):
    session = database.session()
    yield session
    session.close()


@pytest.fixture
def repertoire(session, clock: FakeClock) -> RepertoireService:
    return RepertoireService(session, now_fn=clock)


@pytest.fixture
def recommendations(session, clock: FakeClock) -> RecommendationService:
    return RecommendationService(session, now_fn=clock)


@pytest.fixture
def history(session) -> HistoryService:
    return HistoryService(session)


@pytest.fixture
def statistics(session, clock: FakeClock) -> StatisticsService:
    return StatisticsService(session, now_fn=clock)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        environment="test",
        database_url=f"sqlite:///{tmp_path / 'app.db'}",
        log_level="WARNING",
        alexa_skill_id=TEST_SKILL_ID,
        alexa_verify_signature=False,
        management_username="admin",
        management_password=TEST_PASSWORD,
        api_key=TEST_API_KEY,
        allowed_hosts="*",
    )


@pytest.fixture
def app(settings: Settings):
    return create_app(settings)


@pytest.fixture
def client(app):
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def api_headers() -> dict[str, str]:
    return {"X-API-Key": TEST_API_KEY}


@pytest.fixture
def basic_auth() -> tuple[str, str]:
    return ("admin", TEST_PASSWORD)


def add_song(client: TestClient, headers: dict[str, str], title: str, composer: str | None = None):
    response = client.post(
        "/api/v1/songs",
        headers=headers,
        json={"title": title, "composer": composer},
    )
    assert response.status_code == 201, response.text
    return response.json()

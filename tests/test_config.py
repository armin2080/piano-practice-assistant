"""Configuration and production safety tests."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from tests.conftest import TEST_API_KEY, TEST_SKILL_ID


def _production_settings(tmp_path, **overrides) -> Settings:
    values = {
        "_env_file": None,
        "environment": "production",
        "database_url": f"sqlite:///{tmp_path / 'prod.db'}",
        "log_level": "WARNING",
        "alexa_skill_id": TEST_SKILL_ID,
        "alexa_verify_signature": True,
        "management_username": "admin",
        "management_password": "a-strong-production-password",
        "api_key": TEST_API_KEY,
        "allowed_hosts": "piano.example.com",
    }
    values.update(overrides)
    return Settings(**values)


def test_secure_production_settings_have_no_problems(tmp_path):
    settings = _production_settings(tmp_path)
    assert settings.production_problems() == []
    assert settings.docs_enabled is False


def test_insecure_production_settings_report_every_problem(tmp_path):
    settings = _production_settings(
        tmp_path,
        management_password="change-me",
        api_key="dev-api-key",
        alexa_verify_signature=False,
        alexa_skill_id="not-a-skill",
        allowed_hosts="*",
    )
    problems = settings.production_problems()
    assert len(problems) == 5
    assert any("MANAGEMENT_PASSWORD" in problem for problem in problems)
    assert any("API_KEY" in problem for problem in problems)
    assert any("ALEXA_VERIFY_SIGNATURE" in problem for problem in problems)
    assert any("ALEXA_SKILL_ID" in problem for problem in problems)
    assert any("ALLOWED_HOSTS" in problem for problem in problems)


def test_production_allowed_hosts_rejects_wildcards_and_empty_values(tmp_path):
    for value in ("*, piano.example.com", "*.example.com"):
        wildcard = _production_settings(tmp_path, allowed_hosts=value)
        assert any("wildcard" in problem.lower() for problem in wildcard.production_problems())

    empty = _production_settings(tmp_path, allowed_hosts="   ")
    assert any("ALLOWED_HOSTS" in problem for problem in empty.production_problems())


def test_create_app_refuses_insecure_production_configuration(tmp_path):
    settings = _production_settings(
        tmp_path,
        management_password="change-me",
    )
    with pytest.raises(RuntimeError, match="Unsafe production configuration"):
        create_app(settings)


def test_production_allowed_hosts_is_enforced(tmp_path):
    settings = _production_settings(tmp_path)
    app = create_app(settings)
    with TestClient(app) as client:
        assert client.get("/health").status_code == 400
        response = client.get("/health", headers={"host": "piano.example.com"})
        assert response.status_code == 200
        # Container health checks connect through loopback.
        assert client.get("/health", headers={"host": "127.0.0.1"}).status_code == 200
        assert client.get("/health", headers={"host": "localhost"}).status_code == 200

"""Smoke test for the management CLI."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _run(args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "app.cli", *args],
        cwd=ROOT,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


def test_cli_add_list_recommend_and_record(tmp_path):
    env = {
        **os.environ,
        "ENVIRONMENT": "test",
        "DATABASE_URL": f"sqlite:///{tmp_path / 'cli.db'}",
        "MANAGEMENT_PASSWORD": "test-password-123",
        "API_KEY": "test-api-key-123456",
        "LOG_LEVEL": "WARNING",
    }

    added = _run(["add", "Clair de Lune", "--composer", "Debussy"], env)
    assert added.returncode == 0, added.stderr
    assert "Clair de Lune" in added.stdout

    listed = _run(["list"], env)
    assert listed.returncode == 0
    assert "Clair de Lune by Debussy" in listed.stdout

    suggested = _run(["next"], env)
    assert suggested.returncode == 0
    assert "Clair de Lune by Debussy" in suggested.stdout

    played = _run(["played"], env)
    assert played.returncode == 0
    assert "Recorded" in played.stdout

    history = _run(["history"], env)
    assert history.returncode == 0
    assert "Clair de Lune" in history.stdout

    stats = _run(["stats"], env)
    assert stats.returncode == 0
    assert "1 total" in stats.stdout

#!/usr/bin/env python3
"""Create a consistent backup of the SQLite database.

Local usage:
    python scripts/backup_db.py
    python scripts/backup_db.py --destination backups/my-backup.db

Inside Docker:
    docker compose exec piano python scripts/backup_db.py
    docker compose cp piano:/app/backups/. ./backups/
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.engine import make_url

from app.core.config import get_settings


def _sqlite_path() -> Path:
    url = make_url(get_settings().database_url)
    if not url.drivername.startswith("sqlite"):
        raise SystemExit("This backup script only supports SQLite databases.")
    if not url.database or url.database == ":memory:":
        raise SystemExit("The configured database is in-memory and cannot be backed up.")
    path = Path(url.database)
    if not path.is_absolute():
        path = Path.cwd() / path
    return path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Back up the Piano Practice Assistant SQLite database."
    )
    parser.add_argument("--destination", type=Path, help="Destination .db file")
    parser.add_argument(
        "--keep",
        type=int,
        default=10,
        help="Keep this many timestamped backups in the destination directory (0 keeps all)",
    )
    args = parser.parse_args()

    source_path = _sqlite_path()
    if not source_path.exists():
        print(f"Database not found: {source_path}", file=sys.stderr)
        return 1

    if args.destination:
        destination = args.destination
    else:
        backup_dir = Path.cwd() / "backups"
        timestamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
        destination = backup_dir / f"piano-{timestamp}.db"

    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        print(f"Refusing to overwrite existing file: {destination}", file=sys.stderr)
        return 1

    with sqlite3.connect(source_path) as source:
        try:
            source.execute("PRAGMA wal_checkpoint(FULL)")
        except sqlite3.DatabaseError:
            pass
        with sqlite3.connect(destination) as target:
            source.backup(target)

    with sqlite3.connect(destination) as check:
        result = check.execute("PRAGMA integrity_check").fetchone()
        if not result or result[0] != "ok":
            print(f"Backup integrity check failed: {result}", file=sys.stderr)
            return 1

    print(f"Backup written to {destination} ({destination.stat().st_size} bytes)")

    if args.keep > 0 and not args.destination:
        backups = sorted(destination.parent.glob("piano-*.db"), key=lambda p: p.stat().st_mtime)
        for old in backups[: max(0, len(backups) - args.keep)]:
            old.unlink(missing_ok=True)
            print(f"Removed old backup {old}")

    # Restrict permissions where the platform supports it.
    try:
        destination.chmod(0o600)
    except OSError:
        pass

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Add a few well-known pieces to an empty repertoire for testing.

Run with:  python scripts/seed_demo.py
"""

from __future__ import annotations

import sys

from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError

from app.core.config import get_settings
from app.core.database import Database
from app.models import Song
from app.services.repertoire import RepertoireService

DEMO_SONGS = [
    ("Clair de Lune", "Claude Debussy", "Aim for a quiet, even touch."),
    ("Moonlight Sonata (Piano Sonata No. 14)", "Ludwig van Beethoven", None),
    ("Gymnopédie No. 1", "Erik Satie", "Keep the left hand very soft."),
    ("Nocturne in E-flat major, Op. 9 No. 2", "Frédéric Chopin", None),
    ("The Entertainer", "Scott Joplin", None),
]


def main() -> int:
    settings = get_settings()
    database = Database(settings.database_url)
    database.create_all()
    added = 0
    try:
        with database.session_scope() as session:
            service = RepertoireService(session)
            for title, composer, notes in DEMO_SONGS:
                existing = session.scalar(
                    select(Song).where(func.lower(Song.title) == title.lower())
                )
                if existing is not None:
                    continue
                service.create_song(title=title, composer=composer, notes=notes)
                added += 1
            print(f"Added {added} demo piece(s); skipped {len(DEMO_SONGS) - added} existing.")
    except OperationalError as exc:
        print(f"Could not open the database: {exc}", file=sys.stderr)
        return 1
    finally:
        database.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

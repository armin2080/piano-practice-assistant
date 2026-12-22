from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Song


class SongRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add(self, song: Song) -> Song:
        self.session.add(song)
        self.session.flush()
        return song

    def get(self, song_id: int) -> Song | None:
        return self.session.get(Song, song_id)

    def list(self, *, status: str = "all") -> list[Song]:
        statement = select(Song)
        if status == "active":
            statement = statement.where(Song.is_archived.is_(False))
        elif status == "archived":
            statement = statement.where(Song.is_archived.is_(True))
        statement = statement.order_by(func.lower(Song.title), Song.id)
        return list(self.session.scalars(statement))

    def list_active(self) -> list[Song]:
        statement = (
            select(Song)
            .where(Song.is_archived.is_(False))
            .order_by(func.lower(Song.title), Song.id)
        )
        return list(self.session.scalars(statement))

    def count(self, *, status: str = "all") -> int:
        statement = select(func.count()).select_from(Song)
        if status == "active":
            statement = statement.where(Song.is_archived.is_(False))
        elif status == "archived":
            statement = statement.where(Song.is_archived.is_(True))
        return int(self.session.scalar(statement) or 0)

    def top_played(self, limit: int = 5) -> list[Song]:
        statement = (
            select(Song)
            .where(Song.total_plays > 0)
            .order_by(Song.total_plays.desc(), Song.last_played_at.desc(), Song.id)
            .limit(limit)
        )
        return list(self.session.scalars(statement))

    def delete(self, song: Song) -> None:
        self.session.delete(song)
        self.session.flush()

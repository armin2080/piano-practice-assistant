from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import PlayHistory


class HistoryRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add(
        self,
        *,
        song_id: int,
        played_at: datetime,
        cycle_id: int | None,
        cycle_number: int | None,
    ) -> PlayHistory:
        record = PlayHistory(
            song_id=song_id,
            played_at=played_at,
            cycle_id=cycle_id,
            cycle_number=cycle_number,
        )
        self.session.add(record)
        self.session.flush()
        return record

    def list(
        self, *, song_id: int | None = None, offset: int = 0, limit: int = 100
    ) -> list[PlayHistory]:
        statement = select(PlayHistory)
        if song_id is not None:
            statement = statement.where(PlayHistory.song_id == song_id)
        statement = (
            statement.order_by(PlayHistory.played_at.desc(), PlayHistory.id.desc())
            .offset(offset)
            .limit(limit)
        )
        return list(self.session.scalars(statement))

    def count(self, *, song_id: int | None = None) -> int:
        statement = select(func.count()).select_from(PlayHistory)
        if song_id is not None:
            statement = statement.where(PlayHistory.song_id == song_id)
        return int(self.session.scalar(statement) or 0)

    def total_plays(self) -> int:
        return int(self.session.scalar(select(func.count()).select_from(PlayHistory)) or 0)

    def plays_since(self, since: datetime) -> int:
        return int(
            self.session.scalar(
                select(func.count()).select_from(PlayHistory).where(PlayHistory.played_at >= since)
            )
            or 0
        )

    def last_played_at(self) -> datetime | None:
        return self.session.scalar(select(func.max(PlayHistory.played_at)))

    def last_for_song(self, song_id: int) -> PlayHistory | None:
        return self.session.scalar(
            select(PlayHistory)
            .where(PlayHistory.song_id == song_id)
            .order_by(PlayHistory.played_at.desc(), PlayHistory.id.desc())
            .limit(1)
        )

    def recent(self, limit: int = 5) -> list[PlayHistory]:
        return list(
            self.session.scalars(
                select(PlayHistory)
                .order_by(PlayHistory.played_at.desc(), PlayHistory.id.desc())
                .limit(limit)
            )
        )

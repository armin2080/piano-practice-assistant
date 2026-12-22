from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel

from app.models import PlayHistory


class PlayHistoryOut(BaseModel):
    id: int
    song_id: int
    song_title: str
    composer: str | None
    played_at: datetime
    cycle_id: int | None
    cycle_number: int | None

    @classmethod
    def from_record(cls, record: PlayHistory) -> PlayHistoryOut:
        return cls(
            id=record.id,
            song_id=record.song_id,
            song_title=record.song.title if record.song is not None else "(deleted song)",
            composer=record.song.composer if record.song is not None else None,
            played_at=record.played_at,
            cycle_id=record.cycle_id,
            cycle_number=record.cycle_number,
        )


class HistoryPage(BaseModel):
    items: list[PlayHistoryOut]
    total: int
    offset: int
    limit: int

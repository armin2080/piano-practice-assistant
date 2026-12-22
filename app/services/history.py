"""Read-only play-history access."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.models import PlayHistory
from app.repositories import HistoryRepository


class HistoryService:
    def __init__(self, session: Session) -> None:
        self.history = HistoryRepository(session)

    def list(
        self, *, song_id: int | None = None, offset: int = 0, limit: int = 100
    ) -> list[PlayHistory]:
        return self.history.list(song_id=song_id, offset=offset, limit=limit)

    def count(self, *, song_id: int | None = None) -> int:
        return self.history.count(song_id=song_id)

"""Basic repertoire statistics for the API and management UI."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.core.database import utcnow
from app.models import Song
from app.repositories import HistoryRepository, RotationRepository, SongRepository, StateRepository


@dataclass(slots=True)
class CycleStatistics:
    number: int
    started_at: datetime
    total: int
    completed: int
    pending: int


@dataclass(slots=True)
class Statistics:
    total_songs: int
    active_songs: int
    archived_songs: int
    total_plays: int
    plays_last_7_days: int
    current_cycle: CycleStatistics | None
    current_recommendation: Song | None
    most_played: list[Song] = field(default_factory=list)
    last_played_at: datetime | None = None


class StatisticsService:
    def __init__(self, session: Session, *, now_fn: Any = utcnow) -> None:
        self.session = session
        self.now = now_fn
        self.songs = SongRepository(session)
        self.rotations = RotationRepository(session)
        self.history = HistoryRepository(session)
        self.state = StateRepository(session)

    def get(self) -> Statistics:
        now = self.now()
        cycle = self.rotations.get_open_cycle()
        cycle_stats: CycleStatistics | None = None
        if cycle is not None:
            total, completed, pending = self.rotations.counts(cycle.id)
            cycle_stats = CycleStatistics(
                number=cycle.number,
                started_at=cycle.started_at,
                total=total,
                completed=completed,
                pending=pending,
            )

        current_song: Song | None = None
        state = self.state.get()
        if state is not None and state.current_recommendation_song_id is not None:
            candidate = self.songs.get(state.current_recommendation_song_id)
            if candidate is not None and not candidate.is_archived:
                current_song = candidate

        return Statistics(
            total_songs=self.songs.count(),
            active_songs=self.songs.count(status="active"),
            archived_songs=self.songs.count(status="archived"),
            total_plays=self.history.total_plays(),
            plays_last_7_days=self.history.plays_since(now - timedelta(days=7)),
            current_cycle=cycle_stats,
            current_recommendation=current_song,
            most_played=self.songs.top_played(limit=5),
            last_played_at=self.history.last_played_at(),
        )

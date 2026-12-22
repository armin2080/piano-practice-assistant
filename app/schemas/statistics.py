from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel

from app.schemas.songs import SongOut
from app.services.statistics import Statistics


class CycleStatisticsOut(BaseModel):
    number: int
    started_at: datetime
    total: int
    completed: int
    pending: int


class StatisticsOut(BaseModel):
    total_songs: int
    active_songs: int
    archived_songs: int
    total_plays: int
    plays_last_7_days: int
    current_cycle: CycleStatisticsOut | None
    current_recommendation: SongOut | None
    most_played: list[SongOut]
    last_played_at: datetime | None

    @classmethod
    def from_stats(cls, stats: Statistics) -> StatisticsOut:
        return cls(
            total_songs=stats.total_songs,
            active_songs=stats.active_songs,
            archived_songs=stats.archived_songs,
            total_plays=stats.total_plays,
            plays_last_7_days=stats.plays_last_7_days,
            current_cycle=(
                CycleStatisticsOut(
                    number=stats.current_cycle.number,
                    started_at=stats.current_cycle.started_at,
                    total=stats.current_cycle.total,
                    completed=stats.current_cycle.completed,
                    pending=stats.current_cycle.pending,
                )
                if stats.current_cycle is not None
                else None
            ),
            current_recommendation=(
                SongOut.model_validate(stats.current_recommendation)
                if stats.current_recommendation is not None
                else None
            ),
            most_played=[SongOut.model_validate(song) for song in stats.most_played],
            last_played_at=stats.last_played_at,
        )

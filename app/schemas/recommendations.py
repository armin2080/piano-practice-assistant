from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel

from app.schemas.songs import SongOut
from app.services.recommendations import (
    CompleteResult,
    RecommendationResult,
    SkipResult,
)


class RecommendationOut(BaseModel):
    song: SongOut | None
    cycle_number: int | None
    cycle_started_at: datetime | None
    reason: str
    started_new_cycle: bool
    cycle_completed: bool
    all_skipped_reset: bool
    already_current: bool
    recommended_at: datetime | None
    total_in_cycle: int
    completed_in_cycle: int
    pending_in_cycle: int
    remaining_after_current: int

    @classmethod
    def from_result(cls, result: RecommendationResult | None) -> RecommendationOut | None:
        if result is None:
            return None
        return cls(
            song=SongOut.model_validate(result.song) if result.song is not None else None,
            cycle_number=result.cycle.number if result.cycle is not None else None,
            cycle_started_at=result.cycle.started_at if result.cycle is not None else None,
            reason=result.reason,
            started_new_cycle=result.started_new_cycle,
            cycle_completed=result.cycle_completed,
            all_skipped_reset=result.all_skipped_reset,
            already_current=result.already_current,
            recommended_at=result.recommended_at,
            total_in_cycle=result.total_in_cycle,
            completed_in_cycle=result.completed_in_cycle,
            pending_in_cycle=result.pending_in_cycle,
            remaining_after_current=result.remaining_after_current,
        )


class CompleteOut(BaseModel):
    recorded: bool
    reason: str
    played_song: SongOut | None
    played_at: datetime | None
    cycle_id: int | None
    cycle_number: int | None
    next: RecommendationOut | None

    @classmethod
    def from_result(cls, result: CompleteResult) -> CompleteOut:
        return cls(
            recorded=result.recorded,
            reason=result.reason,
            played_song=(
                SongOut.model_validate(result.played_song)
                if result.played_song is not None
                else None
            ),
            played_at=result.played_at,
            cycle_id=result.cycle_id,
            cycle_number=result.cycle_number,
            next=RecommendationOut.from_result(result.next),
        )


class SkipOut(BaseModel):
    had_current: bool
    skipped_song: SongOut | None
    same_song: bool
    recommendation: RecommendationOut | None

    @classmethod
    def from_result(cls, result: SkipResult) -> SkipOut:
        return cls(
            had_current=result.had_current,
            skipped_song=(
                SongOut.model_validate(result.skipped_song)
                if result.skipped_song is not None
                else None
            ),
            same_song=result.same_song,
            recommendation=RecommendationOut.from_result(result.recommendation),
        )

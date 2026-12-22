"""Deterministic balanced-repertoire rotation engine.

The algorithm is intentionally simple. Every active song belongs to exactly one
open rotation cycle and has a pending or played entry. Recommendations always
pick the pending song whose last play is oldest (never-played songs first), and
a song is only marked played when the caller explicitly confirms it.

See ``docs/rotation.md`` for the full behavioural specification and edge cases.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.core.database import utcnow
from app.models import AppState, CycleEntry, RotationCycle, Song
from app.repositories import HistoryRepository, RotationRepository, SongRepository, StateRepository

# Result reason codes. These are stable, machine-readable identifiers used by
# the HTTP API and Alexa speech layer.
REASON_RECOMMENDED = "recommended"
REASON_NEW_CYCLE = "new_cycle"
REASON_CURRENT = "current"
REASON_ALL_SKIPPED_RESET = "all_skipped_reset"
REASON_NO_ACTIVE_SONGS = "no_active_songs"
REASON_NO_PENDING_SONGS = "no_pending_songs"

COMPLETE_RECORDED = "recorded"
COMPLETE_NO_CURRENT = "no_current_recommendation"
COMPLETE_SONG_UNAVAILABLE = "song_unavailable"
COMPLETE_STALE = "stale_recommendation"
COMPLETE_ALREADY_PLAYED = "already_played"


@dataclass(slots=True)
class RecommendationResult:
    song: Song | None
    cycle: RotationCycle | None
    reason: str
    started_new_cycle: bool = False
    cycle_completed: bool = False
    all_skipped_reset: bool = False
    already_current: bool = False
    recommended_at: datetime | None = None
    total_in_cycle: int = 0
    completed_in_cycle: int = 0
    pending_in_cycle: int = 0

    @property
    def remaining_after_current(self) -> int:
        return max(self.pending_in_cycle - 1, 0)


@dataclass(slots=True)
class CompleteResult:
    recorded: bool
    reason: str
    played_song: Song | None = None
    played_at: datetime | None = None
    cycle_id: int | None = None
    cycle_number: int | None = None
    next: RecommendationResult | None = None


@dataclass(slots=True)
class SkipResult:
    had_current: bool
    skipped_song: Song | None
    recommendation: RecommendationResult | None
    same_song: bool = False
    stale: bool = False


@dataclass(slots=True)
class _CurrentContext:
    state: AppState
    song: Song
    cycle: RotationCycle
    entry: CycleEntry


class RecommendationService:
    def __init__(self, session: Session, *, now_fn: Any = utcnow) -> None:
        self.session = session
        self.now = now_fn
        self.songs = SongRepository(session)
        self.rotations = RotationRepository(session)
        self.state = StateRepository(session)
        self.history = HistoryRepository(session)

    # -- public API --------------------------------------------------------
    def get_or_recommend(self) -> RecommendationResult:
        """Return the active recommendation, or choose one if none exists.

        Asking for a recommendation again never changes or records the current
        piece. Use :meth:`skip_current` to deliberately move on.
        """

        state = self.state.get_or_create()
        context, _reason = self._current_context(state)
        if context is not None:
            total, completed, pending = self.rotations.counts(context.cycle.id)
            return RecommendationResult(
                song=context.song,
                cycle=context.cycle,
                reason=REASON_CURRENT,
                already_current=True,
                recommended_at=state.current_recommendation_at,
                total_in_cycle=total,
                completed_in_cycle=completed,
                pending_in_cycle=pending,
            )

        if state.current_recommendation_song_id is not None:
            self.state.clear_current(state)

        result = self._recommend()
        self.session.commit()
        return result

    def skip_current(self, *, expected_song_id: int | None = None) -> SkipResult:
        state = self.state.get_or_create()
        context, _reason = self._current_context(state)

        if context is None:
            self.state.clear_current(state)
            recommendation = self._recommend()
            self.session.commit()
            return SkipResult(
                had_current=False,
                skipped_song=None,
                recommendation=recommendation,
            )

        if expected_song_id is not None and context.song.id != expected_song_id:
            # A page or client is acting on a recommendation that has already
            # advanced. Leave the current recommendation untouched.
            return SkipResult(
                had_current=False,
                skipped_song=None,
                recommendation=self.get_or_recommend(),
                stale=True,
            )

        skipped_song = context.song
        self.state.add_skipped(state, skipped_song.id)
        self.state.clear_current(state)

        recommendation = self._recommend()
        self.session.commit()
        return SkipResult(
            had_current=True,
            skipped_song=skipped_song,
            recommendation=recommendation,
            same_song=(
                recommendation.song is not None and recommendation.song.id == skipped_song.id
            ),
        )

    def complete_current(self, *, expected_song_id: int | None = None) -> CompleteResult:
        """Record the current recommendation as played, then pick the next one.

        Confirmation is the only path that writes play history. If there is no
        valid current recommendation, nothing is recorded. When
        ``expected_song_id`` is supplied, a stale confirmation for a piece that
        has already been replaced is rejected instead of recording the new one.
        """

        state = self.state.get_or_create()
        context, reason = self._current_context(state)

        if context is None:
            self.state.clear_current(state)
            self.state.clear_skipped(state)
            self.session.commit()
            return CompleteResult(recorded=False, reason=reason)

        if expected_song_id is not None and context.song.id != expected_song_id:
            return CompleteResult(recorded=False, reason=COMPLETE_STALE)

        now = self.now()
        context.entry.played_at = now
        context.song.total_plays = (context.song.total_plays or 0) + 1
        context.song.last_played_at = now
        context.song.updated_at = now
        self.history.add(
            song_id=context.song.id,
            played_at=now,
            cycle_id=context.cycle.id,
            cycle_number=context.cycle.number,
        )
        self.state.clear_current(state)
        self.state.clear_skipped(state)
        self.session.flush()

        next_recommendation = self._recommend(now=now)
        self.session.commit()

        return CompleteResult(
            recorded=True,
            reason=COMPLETE_RECORDED,
            played_song=context.song,
            played_at=now,
            cycle_id=context.cycle.id,
            cycle_number=context.cycle.number,
            next=next_recommendation,
        )

    # -- internals ---------------------------------------------------------
    def _current_context(self, state: AppState) -> tuple[_CurrentContext | None, str]:
        song_id = state.current_recommendation_song_id
        cycle_id = state.current_recommendation_cycle_id
        if song_id is None:
            return None, COMPLETE_NO_CURRENT
        if cycle_id is None:
            return None, COMPLETE_STALE

        song = self.songs.get(song_id)
        if song is None:
            return None, COMPLETE_NO_CURRENT
        if song.is_archived:
            return None, COMPLETE_SONG_UNAVAILABLE

        cycle = self.rotations.get_by_id(cycle_id)
        if cycle is None or cycle.completed_at is not None:
            return None, COMPLETE_STALE

        entry = self.rotations.get_entry(cycle.id, song.id)
        if entry is None:
            return None, COMPLETE_STALE
        if entry.played_at is not None:
            return None, COMPLETE_ALREADY_PLAYED

        return _CurrentContext(state=state, song=song, cycle=cycle, entry=entry), "ok"

    def _recommend(self, *, now: datetime | None = None) -> RecommendationResult:
        recommended_at = now or self.now()
        cycle, active, started_new, cycle_completed = self._ensure_cycle(recommended_at)
        state = self.state.get_or_create()

        if cycle is None or not active:
            self.state.clear_current(state)
            self.state.clear_skipped(state)
            return RecommendationResult(
                song=None,
                cycle=None,
                reason=REASON_NO_ACTIVE_SONGS,
                cycle_completed=cycle_completed,
            )

        entries = self.rotations.entries(cycle.id)
        pending_ids = {entry.song_id for entry in entries if entry.played_at is None}
        candidates = [song for song in active if song.id in pending_ids]

        if not candidates:
            # Defensive: a cycle with no pending entries should normally have
            # been completed and replaced above.
            self.state.clear_current(state)
            return RecommendationResult(
                song=None,
                cycle=cycle,
                reason=REASON_NO_PENDING_SONGS,
                cycle_completed=cycle_completed,
            )

        skipped = self.state.skipped_ids(state)
        relevant_skipped = skipped & pending_ids
        if relevant_skipped != skipped:
            self.state.set_skipped(state, relevant_skipped)

        unskipped = [song for song in candidates if song.id not in relevant_skipped]
        all_skipped_reset = False

        if not unskipped:
            # The user has skipped every remaining candidate in this sequence.
            # Start a fresh skip sequence rather than reaching a dead end.
            self.state.clear_skipped(state)
            unskipped = candidates
            all_skipped_reset = True

        selected = min(unskipped, key=self._rotation_sort_key)
        self.state.set_current(
            state,
            song_id=selected.id,
            cycle_id=cycle.id,
            recommended_at=recommended_at,
        )

        total, completed, pending = self.rotations.counts(cycle.id)
        if started_new:
            reason = REASON_NEW_CYCLE
        elif all_skipped_reset:
            reason = REASON_ALL_SKIPPED_RESET
        else:
            reason = REASON_RECOMMENDED

        return RecommendationResult(
            song=selected,
            cycle=cycle,
            reason=reason,
            started_new_cycle=started_new,
            cycle_completed=cycle_completed,
            all_skipped_reset=all_skipped_reset,
            recommended_at=recommended_at,
            total_in_cycle=total,
            completed_in_cycle=completed,
            pending_in_cycle=pending,
        )

    @staticmethod
    def _rotation_sort_key(song: Song) -> tuple[bool, datetime, int]:
        # Never-played songs first, then the least recently played song.
        earliest = datetime.min.replace(tzinfo=UTC)
        return (
            song.last_played_at is not None,
            song.last_played_at or earliest,
            song.id,
        )

    def _ensure_cycle(self, now: datetime) -> tuple[RotationCycle | None, list[Song], bool, bool]:
        """Synchronise the open cycle with the current active repertoire.

        Returns ``(cycle, active_songs, started_new_cycle, cycle_completed)``.
        """

        active = self.songs.list_active()
        active_ids = {song.id for song in active}
        cycle = self.rotations.get_open_cycle()
        started_new = False
        cycle_completed = False
        state = self.state.get_or_create()

        if cycle is not None:
            existing_ids = self.rotations.entry_song_ids(cycle.id)
            for song in active:
                if song.id not in existing_ids:
                    self.rotations.add_entry(cycle, song.id, now)

            # Archiving removes pending entries immediately, but this also
            # repairs state if the database was edited by hand.
            self.rotations.delete_pending_entries_not_in(cycle.id, active_ids)

            entries = self.rotations.entries(cycle.id)
            if not entries or all(entry.played_at is not None for entry in entries):
                self.rotations.close(cycle, now)
                cycle = None
                cycle_completed = True

        if cycle is None and active:
            cycle = self.rotations.create_cycle(
                number=self.rotations.next_number(),
                started_at=now,
                song_ids=[song.id for song in active],
            )
            started_new = True
            # A new rotation starts a new recommendation and skip sequence.
            self.state.clear_current(state)
            self.state.clear_skipped(state)

        return cycle, active, started_new, cycle_completed

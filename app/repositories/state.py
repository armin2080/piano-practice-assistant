from __future__ import annotations

import json
from datetime import datetime

from sqlalchemy.orm import Session

from app.models import AppState

STATE_ID = 1


class StateRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self) -> AppState | None:
        return self.session.get(AppState, STATE_ID)

    def get_or_create(self) -> AppState:
        state = self.get()
        if state is None:
            state = AppState(id=STATE_ID, skipped_song_ids_json="[]")
            self.session.add(state)
            self.session.flush()
        return state

    def skipped_ids(self, state: AppState) -> set[int]:
        try:
            values = json.loads(state.skipped_song_ids_json or "[]")
        except (TypeError, ValueError):
            return set()
        result: set[int] = set()
        if isinstance(values, list):
            for value in values:
                if isinstance(value, int) and not isinstance(value, bool):
                    result.add(value)
                elif isinstance(value, str) and value.isdigit():
                    result.add(int(value))
        return result

    def set_skipped(self, state: AppState, song_ids: set[int]) -> None:
        state.skipped_song_ids_json = json.dumps(sorted(song_ids))
        self.session.flush()

    def add_skipped(self, state: AppState, song_id: int) -> None:
        ids = self.skipped_ids(state)
        ids.add(song_id)
        self.set_skipped(state, ids)

    def clear_skipped(self, state: AppState) -> None:
        if state.skipped_song_ids_json != "[]":
            state.skipped_song_ids_json = "[]"
            self.session.flush()

    def set_current(
        self,
        state: AppState,
        *,
        song_id: int,
        cycle_id: int,
        recommended_at: datetime,
    ) -> None:
        state.current_recommendation_song_id = song_id
        state.current_recommendation_cycle_id = cycle_id
        state.current_recommendation_at = recommended_at
        self.session.flush()

    def clear_current(self, state: AppState) -> None:
        if (
            state.current_recommendation_song_id is not None
            or state.current_recommendation_cycle_id is not None
        ):
            state.current_recommendation_song_id = None
            state.current_recommendation_cycle_id = None
            state.current_recommendation_at = None
            self.session.flush()

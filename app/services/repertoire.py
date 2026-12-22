"""Repertoire management: adding, editing, archiving, restoring, deleting."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from app.core.database import utcnow
from app.models import Song
from app.repositories import RotationRepository, SongRepository, StateRepository

_MAX_TITLE_LENGTH = 500
_MAX_COMPOSER_LENGTH = 500
_MAX_NOTES_LENGTH = 20_000


class SongNotFoundError(Exception):
    pass


class SongValidationError(Exception):
    pass


class _UnsetType:
    __slots__ = ()


UNSET = _UnsetType()


@dataclass(slots=True)
class SongCycleStatus:
    """Where a piece stands in the open rotation cycle.

    ``cycle_number`` is ``None`` when no cycle has been started yet. A song can
    be absent from the open cycle (``in_cycle`` false) when it was added before
    the cycle existed or was archived out of it.
    """

    cycle_number: int | None
    in_cycle: bool
    played_at: datetime | None

    @property
    def is_pending(self) -> bool:
        return self.in_cycle and self.played_at is None


def _clean_title(value: str | None) -> str:
    if value is None:
        raise SongValidationError("A song title is required.")
    cleaned = " ".join(value.split()).strip()
    if not cleaned:
        raise SongValidationError("A song title is required.")
    if len(cleaned) > _MAX_TITLE_LENGTH:
        raise SongValidationError(f"The title must be at most {_MAX_TITLE_LENGTH} characters.")
    return cleaned


def _clean_optional(value: str | None, *, max_length: int, field_name: str) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > max_length:
        raise SongValidationError(f"{field_name} must be at most {max_length} characters.")
    return cleaned


class RepertoireService:
    """Repertoire operations that keep rotation state consistent."""

    def __init__(self, session: Session, *, now_fn: Any = utcnow) -> None:
        self.session = session
        self.now = now_fn
        self.songs = SongRepository(session)
        self.rotations = RotationRepository(session)
        self.state = StateRepository(session)

    # -- queries -----------------------------------------------------------
    def get_song(self, song_id: int) -> Song:
        song = self.songs.get(song_id)
        if song is None:
            raise SongNotFoundError(f"Song {song_id} was not found.")
        return song

    def list_songs(self, *, status: str = "all") -> list[Song]:
        if status not in {"all", "active", "archived"}:
            raise SongValidationError("status must be one of: all, active, archived")
        return self.songs.list(status=status)

    def cycle_status(self, song_id: int) -> SongCycleStatus:
        """Report whether a piece is played or pending in the open cycle."""

        cycle = self.rotations.get_open_cycle()
        if cycle is None:
            return SongCycleStatus(cycle_number=None, in_cycle=False, played_at=None)
        entry = self.rotations.get_entry(cycle.id, song_id)
        if entry is None:
            return SongCycleStatus(cycle_number=cycle.number, in_cycle=False, played_at=None)
        return SongCycleStatus(
            cycle_number=cycle.number,
            in_cycle=True,
            played_at=entry.played_at,
        )

    # -- commands ----------------------------------------------------------
    def create_song(
        self,
        *,
        title: str,
        composer: str | None = None,
        notes: str | None = None,
    ) -> Song:
        song = Song(
            title=_clean_title(title),
            composer=_clean_optional(
                composer, max_length=_MAX_COMPOSER_LENGTH, field_name="Composer"
            ),
            notes=_clean_optional(notes, max_length=_MAX_NOTES_LENGTH, field_name="Notes"),
            added_at=self.now(),
        )
        self.songs.add(song)

        # Newly added songs join the current cycle as pending pieces. If no
        # cycle is open yet, the first recommendation will create one.
        cycle = self.rotations.get_open_cycle()
        if cycle is not None:
            if self.rotations.get_entry(cycle.id, song.id) is None:
                self.rotations.add_entry(cycle, song.id, self.now())

        self.session.commit()
        return song

    def update_song(
        self,
        song_id: int,
        *,
        title: str | None | _UnsetType = UNSET,
        composer: str | None | _UnsetType = UNSET,
        notes: str | None | _UnsetType = UNSET,
    ) -> Song:
        song = self.get_song(song_id)
        if not isinstance(title, _UnsetType):
            song.title = _clean_title(title)
        if not isinstance(composer, _UnsetType):
            song.composer = _clean_optional(
                composer, max_length=_MAX_COMPOSER_LENGTH, field_name="Composer"
            )
        if not isinstance(notes, _UnsetType):
            song.notes = _clean_optional(notes, max_length=_MAX_NOTES_LENGTH, field_name="Notes")
        song.updated_at = self.now()
        self.session.commit()
        return song

    def archive_song(self, song_id: int) -> Song:
        song = self.get_song(song_id)
        if not song.is_archived:
            song.is_archived = True
            song.archived_at = self.now()

            cycle = self.rotations.get_open_cycle()
            if cycle is not None:
                # A pending piece must not block the rotation forever.
                self.rotations.delete_pending_entry(cycle.id, song.id)

            state = self.state.get()
            if state is not None:
                if state.current_recommendation_song_id == song.id:
                    self.state.clear_current(state)
                skipped = self.state.skipped_ids(state)
                if song.id in skipped:
                    skipped.discard(song.id)
                    self.state.set_skipped(state, skipped)
            self.session.commit()
        return song

    def restore_song(self, song_id: int) -> Song:
        song = self.get_song(song_id)
        if song.is_archived:
            song.is_archived = False
            song.archived_at = None

            cycle = self.rotations.get_open_cycle()
            if cycle is not None and self.rotations.get_entry(cycle.id, song.id) is None:
                # If the song was already played in this cycle, its completed
                # entry is kept and it returns in the next cycle instead.
                self.rotations.add_entry(cycle, song.id, self.now())
            self.session.commit()
        return song

    def delete_song(self, song_id: int) -> None:
        song = self.get_song(song_id)
        state = self.state.get()
        if state is not None:
            if state.current_recommendation_song_id == song.id:
                self.state.clear_current(state)
            skipped = self.state.skipped_ids(state)
            if song.id in skipped:
                skipped.discard(song.id)
                self.state.set_skipped(state, skipped)
        self.songs.delete(song)
        self.session.commit()

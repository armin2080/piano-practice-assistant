from __future__ import annotations

from datetime import datetime

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models import CycleEntry, RotationCycle


class RotationRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get_by_id(self, cycle_id: int) -> RotationCycle | None:
        return self.session.get(RotationCycle, cycle_id)

    def get_by_number(self, number: int) -> RotationCycle | None:
        return self.session.scalar(select(RotationCycle).where(RotationCycle.number == number))

    def get_open_cycle(self) -> RotationCycle | None:
        return self.session.scalar(
            select(RotationCycle)
            .where(RotationCycle.completed_at.is_(None))
            .order_by(RotationCycle.number.desc())
            .limit(1)
        )

    def next_number(self) -> int:
        highest = self.session.scalar(select(func.max(RotationCycle.number)))
        return int(highest or 0) + 1

    def create_cycle(
        self, *, number: int, started_at: datetime, song_ids: list[int]
    ) -> RotationCycle:
        cycle = RotationCycle(number=number, started_at=started_at)
        self.session.add(cycle)
        self.session.flush()
        for song_id in song_ids:
            self.session.add(
                CycleEntry(
                    cycle_id=cycle.id,
                    song_id=song_id,
                    created_at=started_at,
                )
            )
        self.session.flush()
        return cycle

    def add_entry(self, cycle: RotationCycle, song_id: int, created_at: datetime) -> CycleEntry:
        entry = CycleEntry(cycle_id=cycle.id, song_id=song_id, created_at=created_at)
        self.session.add(entry)
        self.session.flush()
        return entry

    def get_entry(self, cycle_id: int, song_id: int) -> CycleEntry | None:
        return self.session.scalar(
            select(CycleEntry).where(CycleEntry.cycle_id == cycle_id, CycleEntry.song_id == song_id)
        )

    def entries(self, cycle_id: int) -> list[CycleEntry]:
        return list(
            self.session.scalars(
                select(CycleEntry).where(CycleEntry.cycle_id == cycle_id).order_by(CycleEntry.id)
            )
        )

    def entry_song_ids(self, cycle_id: int) -> set[int]:
        return set(
            self.session.scalars(select(CycleEntry.song_id).where(CycleEntry.cycle_id == cycle_id))
        )

    def delete_pending_entries_not_in(self, cycle_id: int, active_song_ids: set[int]) -> None:
        statement = delete(CycleEntry).where(
            CycleEntry.cycle_id == cycle_id, CycleEntry.played_at.is_(None)
        )
        if active_song_ids:
            statement = statement.where(CycleEntry.song_id.not_in(active_song_ids))
        self.session.execute(statement)
        self.session.flush()

    def delete_pending_entry(self, cycle_id: int, song_id: int) -> None:
        self.session.execute(
            delete(CycleEntry).where(
                CycleEntry.cycle_id == cycle_id,
                CycleEntry.song_id == song_id,
                CycleEntry.played_at.is_(None),
            )
        )
        self.session.flush()

    def close(self, cycle: RotationCycle, completed_at: datetime) -> None:
        if cycle.completed_at is None:
            cycle.completed_at = completed_at
            self.session.flush()

    def counts(self, cycle_id: int) -> tuple[int, int, int]:
        """Return (total, completed, pending) for a cycle."""

        entries = self.entries(cycle_id)
        completed = sum(1 for entry in entries if entry.played_at is not None)
        return len(entries), completed, len(entries) - completed

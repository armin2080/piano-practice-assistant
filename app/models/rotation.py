from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, Integer, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, UTCDateTime

if TYPE_CHECKING:
    from app.models.song import Song


class RotationCycle(Base):
    """One pass through the active repertoire."""

    __tablename__ = "rotation_cycles"

    id: Mapped[int] = mapped_column(Integer(), primary_key=True, autoincrement=True)
    number: Mapped[int] = mapped_column(Integer(), nullable=False, unique=True, index=True)
    started_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)

    entries: Mapped[list[CycleEntry]] = relationship(
        back_populates="cycle",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="CycleEntry.id",
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<RotationCycle number={self.number} completed={self.completed_at is not None}>"


class CycleEntry(Base):
    """A song's status within a specific rotation cycle."""

    __tablename__ = "cycle_entries"
    __table_args__ = (UniqueConstraint("cycle_id", "song_id", name="uq_cycle_entries_cycle_song"),)

    id: Mapped[int] = mapped_column(Integer(), primary_key=True, autoincrement=True)
    cycle_id: Mapped[int] = mapped_column(
        ForeignKey("rotation_cycles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    song_id: Mapped[int] = mapped_column(
        ForeignKey("songs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    played_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)

    cycle: Mapped[RotationCycle] = relationship(back_populates="entries")
    song: Mapped[Song] = relationship(back_populates="cycle_entries", lazy="joined")

    @property
    def is_played(self) -> bool:
        return self.played_at is not None

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"<CycleEntry cycle={self.cycle_id} song={self.song_id} "
            f"played={self.played_at is not None}>"
        )

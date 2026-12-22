from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, Index, Integer
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, UTCDateTime

if TYPE_CHECKING:
    from app.models.rotation import RotationCycle
    from app.models.song import Song


class PlayHistory(Base):
    """An explicit confirmation that a song was played."""

    __tablename__ = "play_history"
    __table_args__ = (Index("ix_play_history_played_at", "played_at"),)

    id: Mapped[int] = mapped_column(Integer(), primary_key=True, autoincrement=True)
    song_id: Mapped[int] = mapped_column(
        ForeignKey("songs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    played_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    cycle_id: Mapped[int | None] = mapped_column(
        ForeignKey("rotation_cycles.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # Denormalised snapshot so the cycle identifier remains readable even if a
    # cycle row is ever removed during a manual database repair.
    cycle_number: Mapped[int | None] = mapped_column(Integer(), nullable=True)

    song: Mapped[Song] = relationship(back_populates="history", lazy="joined")
    cycle: Mapped[RotationCycle | None] = relationship(lazy="joined")

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<PlayHistory id={self.id} song_id={self.song_id} at={self.played_at}>"

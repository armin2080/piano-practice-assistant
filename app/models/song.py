from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, UTCDateTime, utcnow

if TYPE_CHECKING:
    from app.models.play import PlayHistory
    from app.models.rotation import CycleEntry


class Song(Base):
    """A piece of music in the personal repertoire."""

    __tablename__ = "songs"
    __table_args__ = (Index("ix_songs_archived_last_played", "is_archived", "last_played_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    composer: Mapped[str | None] = mapped_column(String(500), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    added_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, onupdate=utcnow, nullable=False
    )

    is_archived: Mapped[bool] = mapped_column(Boolean(), default=False, nullable=False, index=True)
    archived_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)

    total_plays: Mapped[int] = mapped_column(Integer(), default=0, nullable=False)
    last_played_at: Mapped[datetime | None] = mapped_column(
        UTCDateTime(), nullable=True, index=True
    )

    history: Mapped[list[PlayHistory]] = relationship(
        back_populates="song",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    cycle_entries: Mapped[list[CycleEntry]] = relationship(
        back_populates="song",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<Song id={self.id} title={self.title!r} archived={self.is_archived}>"

    @property
    def display_name(self) -> str:
        if self.composer:
            return f"{self.title} by {self.composer}"
        return self.title

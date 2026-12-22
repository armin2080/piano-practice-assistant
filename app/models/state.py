from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Integer, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, UTCDateTime, utcnow


class AppState(Base):
    """A single persisted row holding the current recommendation state.

    Keeping this server-side (instead of only in Alexa session attributes)
    means the conversation survives session endings and application restarts.
    """

    __tablename__ = "app_state"
    __table_args__ = (CheckConstraint("id = 1", name="ck_app_state_singleton"),)

    id: Mapped[int] = mapped_column(Integer(), primary_key=True, default=1)
    current_recommendation_song_id: Mapped[int | None] = mapped_column(
        ForeignKey("songs.id", ondelete="SET NULL"), nullable=True
    )
    current_recommendation_cycle_id: Mapped[int | None] = mapped_column(
        ForeignKey("rotation_cycles.id", ondelete="SET NULL"), nullable=True
    )
    current_recommendation_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    # JSON-encoded list of song IDs skipped during the current recommendation
    # sequence. A JSON text column keeps the MVP portable on SQLite.
    skipped_song_ids_json: Mapped[str] = mapped_column(Text(), nullable=False, default="[]")
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, onupdate=utcnow, nullable=False
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"<AppState current={self.current_recommendation_song_id} "
            f"skipped={self.skipped_song_ids_json}>"
        )

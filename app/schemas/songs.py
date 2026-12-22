from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class SongCreate(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    composer: str | None = Field(default=None, max_length=500)
    notes: str | None = Field(default=None, max_length=20_000)


class SongUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=500)
    composer: str | None = Field(default=None, max_length=500)
    notes: str | None = Field(default=None, max_length=20_000)


class SongOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    composer: str | None
    notes: str | None
    added_at: datetime
    updated_at: datetime
    is_archived: bool
    archived_at: datetime | None
    total_plays: int
    last_played_at: datetime | None

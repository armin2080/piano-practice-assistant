"""Per-request context passed from FastAPI into the Alexa SDK dispatcher."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.database import utcnow


@dataclass(slots=True)
class AlexaRequestContext:
    session: Session
    settings: Settings
    now_fn: Any = utcnow

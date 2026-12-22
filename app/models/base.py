"""Shared model base and time helpers."""

from app.core.database import Base, UTCDateTime, utcnow

__all__ = ["Base", "UTCDateTime", "utcnow"]

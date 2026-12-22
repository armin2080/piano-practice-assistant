"""Shared FastAPI dependencies."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.services.history import HistoryService
from app.services.recommendations import RecommendationService
from app.services.repertoire import RepertoireService
from app.services.statistics import StatisticsService


def get_db_session(request: Request) -> Iterator[Session]:
    session: Session = request.app.state.db.session()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


DbSession = Annotated[Session, Depends(get_db_session)]


def get_repertoire_service(session: DbSession) -> RepertoireService:
    return RepertoireService(session)


def get_recommendation_service(session: DbSession) -> RecommendationService:
    return RecommendationService(session)


def get_history_service(session: DbSession) -> HistoryService:
    return HistoryService(session)


def get_statistics_service(session: DbSession) -> StatisticsService:
    return StatisticsService(session)

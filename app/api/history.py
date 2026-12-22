from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_history_service, get_statistics_service
from app.core.security import require_api_key
from app.schemas import HistoryPage, PlayHistoryOut, StatisticsOut
from app.services.history import HistoryService
from app.services.statistics import StatisticsService

router = APIRouter(
    prefix="/api/v1",
    tags=["history"],
    dependencies=[Depends(require_api_key)],
)


@router.get("/history", response_model=HistoryPage)
def list_history(
    service: Annotated[HistoryService, Depends(get_history_service)],
    song_id: int | None = Query(default=None, ge=1),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
) -> HistoryPage:
    records = service.list(song_id=song_id, offset=offset, limit=limit)
    return HistoryPage(
        items=[PlayHistoryOut.from_record(record) for record in records],
        total=service.count(song_id=song_id),
        offset=offset,
        limit=limit,
    )


@router.get("/statistics", response_model=StatisticsOut)
def get_statistics(
    service: Annotated[StatisticsService, Depends(get_statistics_service)],
) -> StatisticsOut:
    return StatisticsOut.from_stats(service.get())

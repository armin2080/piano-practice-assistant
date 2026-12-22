from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.deps import get_recommendation_service
from app.core.security import require_api_key
from app.schemas import CompleteOut, RecommendationOut, SkipOut
from app.services.recommendations import (
    COMPLETE_RECORDED,
    COMPLETE_STALE,
    RecommendationService,
)

router = APIRouter(
    prefix="/api/v1/recommendations",
    tags=["recommendations"],
    dependencies=[Depends(require_api_key)],
)


@router.get("/next", response_model=RecommendationOut)
def next_recommendation(
    service: Annotated[RecommendationService, Depends(get_recommendation_service)],
) -> RecommendationOut:
    result = service.get_or_recommend()
    return RecommendationOut.from_result(result)


@router.post("/complete", response_model=CompleteOut)
def complete_recommendation(
    service: Annotated[RecommendationService, Depends(get_recommendation_service)],
    expected_song_id: Annotated[
        int,
        Query(ge=1, description="The song ID returned by the current recommendation"),
    ],
) -> CompleteOut:
    result = service.complete_current(expected_song_id=expected_song_id)
    if result.reason == COMPLETE_STALE:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The current recommendation has already changed. Request it again.",
        )
    if not result.recorded:
        detail = {
            "no_current_recommendation": "There is no current recommendation to record.",
            "song_unavailable": "The recommended song is no longer available.",
            "already_played": "That song has already been recorded for this rotation.",
        }.get(result.reason, "The play could not be recorded.")
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)
    assert result.reason == COMPLETE_RECORDED
    return CompleteOut.from_result(result)


@router.post("/skip", response_model=SkipOut)
def skip_recommendation(
    service: Annotated[RecommendationService, Depends(get_recommendation_service)],
    expected_song_id: Annotated[
        int,
        Query(ge=1, description="The song ID returned by the current recommendation"),
    ],
) -> SkipOut:
    result = service.skip_current(expected_song_id=expected_song_id)
    if result.stale:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The current recommendation has already changed. Request it again.",
        )
    return SkipOut.from_result(result)

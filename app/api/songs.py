from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.exc import SQLAlchemyError

from app.api.deps import get_repertoire_service
from app.core.security import require_api_key
from app.schemas import SongCreate, SongOut, SongUpdate
from app.services.repertoire import RepertoireService, SongNotFoundError, SongValidationError

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/songs",
    tags=["songs"],
    dependencies=[Depends(require_api_key)],
)

StatusFilter = Annotated[str, Query(pattern="^(all|active|archived)$")]


@router.get("", response_model=list[SongOut])
def list_songs(
    service: Annotated[RepertoireService, Depends(get_repertoire_service)],
    status: StatusFilter = "all",
) -> list[SongOut]:
    return [SongOut.model_validate(song) for song in service.list_songs(status=status)]


@router.post("", response_model=SongOut, status_code=status.HTTP_201_CREATED)
def create_song(
    payload: SongCreate,
    service: Annotated[RepertoireService, Depends(get_repertoire_service)],
) -> SongOut:
    try:
        song = service.create_song(
            title=payload.title,
            composer=payload.composer,
            notes=payload.notes,
        )
    except SongValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return SongOut.model_validate(song)


@router.get("/{song_id}", response_model=SongOut)
def get_song(
    song_id: int,
    service: Annotated[RepertoireService, Depends(get_repertoire_service)],
) -> SongOut:
    try:
        return SongOut.model_validate(service.get_song(song_id))
    except SongNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.patch("/{song_id}", response_model=SongOut)
def update_song(
    song_id: int,
    payload: SongUpdate,
    service: Annotated[RepertoireService, Depends(get_repertoire_service)],
) -> SongOut:
    updates = payload.model_dump(exclude_unset=True)
    try:
        song = service.update_song(song_id, **updates)
    except SongNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SongValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return SongOut.model_validate(song)


@router.delete("/{song_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_song(
    song_id: int,
    service: Annotated[RepertoireService, Depends(get_repertoire_service)],
) -> Response:
    try:
        service.delete_song(song_id)
    except SongNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SQLAlchemyError as exc:  # pragma: no cover - defensive
        logger.exception("Failed to delete song %s", song_id)
        raise HTTPException(status_code=409, detail="The song could not be deleted") from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{song_id}/archive", response_model=SongOut)
def archive_song(
    song_id: int,
    service: Annotated[RepertoireService, Depends(get_repertoire_service)],
) -> SongOut:
    try:
        return SongOut.model_validate(service.archive_song(song_id))
    except SongNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{song_id}/restore", response_model=SongOut)
def restore_song(
    song_id: int,
    service: Annotated[RepertoireService, Depends(get_repertoire_service)],
) -> SongOut:
    try:
        return SongOut.model_validate(service.restore_song(song_id))
    except SongNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

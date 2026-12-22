"""Authenticated server-rendered management interface."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated
from urllib.parse import quote_plus

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from app.api.deps import (
    get_history_service,
    get_recommendation_service,
    get_repertoire_service,
    get_statistics_service,
)
from app.core.csrf import csrf_token_dependency, generate_csrf_token, set_csrf_cookie, verify_csrf
from app.core.security import require_web_auth
from app.services.history import HistoryService
from app.services.recommendations import COMPLETE_STALE, RecommendationService
from app.services.repertoire import RepertoireService, SongNotFoundError, SongValidationError
from app.services.statistics import StatisticsService

templates = Jinja2Templates(directory=str(Path(__file__).resolve().parent.parent / "templates"))

router = APIRouter(
    prefix="/manage",
    include_in_schema=False,
    dependencies=[Depends(require_web_auth)],
)


def _redirect(path: str, message: str | None = None) -> RedirectResponse:
    if message:
        separator = "&" if "?" in path else "?"
        path = f"{path}{separator}message={quote_plus(message)}"
    return RedirectResponse(url=path, status_code=303)


def _song_or_404(service: RepertoireService, song_id: int):
    try:
        return service.get_song(song_id)
    except SongNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("", response_class=HTMLResponse)
def dashboard(
    request: Request,
    csrf_token: Annotated[str, Depends(csrf_token_dependency)],
    repertoire: Annotated[RepertoireService, Depends(get_repertoire_service)],
    statistics: Annotated[StatisticsService, Depends(get_statistics_service)],
) -> HTMLResponse:
    stats = statistics.get()
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "active_nav": "repertoire",
            "csrf_token": csrf_token,
            "stats": stats,
            "active_songs": repertoire.list_songs(status="active"),
            "archived_songs": repertoire.list_songs(status="archived"),
            "message": request.query_params.get("message"),
        },
    )


@router.post("/recommendations/next")
def next_recommendation(
    request: Request,
    service: Annotated[RecommendationService, Depends(get_recommendation_service)],
    csrf_token: Annotated[str, Form()] = "",
) -> RedirectResponse:
    verify_csrf(request, csrf_token)
    result = service.get_or_recommend()
    if result.song is None:
        return _redirect("/manage", "There are no active pieces to suggest.")
    if result.already_current:
        return _redirect("/manage", f"Current suggestion: {result.song.display_name}.")
    if result.cycle_completed:
        return _redirect(
            "/manage",
            f"That completed the rotation and started a new cycle. "
            f"Suggested: {result.song.display_name}.",
        )
    return _redirect("/manage", f"Suggested: {result.song.display_name}.")


@router.post("/recommendations/complete")
def complete_recommendation(
    request: Request,
    service: Annotated[RecommendationService, Depends(get_recommendation_service)],
    csrf_token: Annotated[str, Form()] = "",
    expected_song_id: Annotated[int | None, Form()] = None,
) -> RedirectResponse:
    verify_csrf(request, csrf_token)
    if expected_song_id is None:
        raise HTTPException(status_code=400, detail="A recommendation ID is required.")
    result = service.complete_current(expected_song_id=expected_song_id)
    if result.reason == COMPLETE_STALE:
        return _redirect("/manage", "That recommendation already changed. Nothing was recorded.")
    if not result.recorded or result.played_song is None:
        return _redirect("/manage", "There was no current recommendation to record.")

    message = f"Recorded {result.played_song.display_name}."
    if result.next is not None and result.next.song is not None:
        if result.next.cycle_completed:
            message += " That completed the rotation, so a new cycle started."
        message += f" Next: {result.next.song.display_name}."
    else:
        message += " No active pieces remain."
    return _redirect("/manage", message)


@router.post("/recommendations/skip")
def skip_recommendation(
    request: Request,
    service: Annotated[RecommendationService, Depends(get_recommendation_service)],
    csrf_token: Annotated[str, Form()] = "",
    expected_song_id: Annotated[int | None, Form()] = None,
) -> RedirectResponse:
    verify_csrf(request, csrf_token)
    if expected_song_id is None:
        raise HTTPException(status_code=400, detail="A recommendation ID is required.")
    result = service.skip_current(expected_song_id=expected_song_id)
    if result.stale:
        return _redirect("/manage", "That recommendation already changed. Nothing was skipped.")
    if result.recommendation is None or result.recommendation.song is None:
        return _redirect("/manage", "There are no active pieces to suggest.")

    song = result.recommendation.song
    prefix = "Skipped. " if result.had_current else ""
    return _redirect("/manage", f"{prefix}Next: {song.display_name}.")


@router.get("/songs/new", response_class=HTMLResponse)
def new_song_form(
    request: Request,
    csrf_token: Annotated[str, Depends(csrf_token_dependency)],
) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "song_form.html",
        {
            "active_nav": "add",
            "csrf_token": csrf_token,
            "mode": "new",
            "song": None,
            "form": {"title": "", "composer": "", "notes": ""},
            "error": None,
        },
    )


@router.post("/songs", response_class=HTMLResponse)
def create_song(
    request: Request,
    repertoire: Annotated[RepertoireService, Depends(get_repertoire_service)],
    title: Annotated[str, Form()] = "",
    composer: Annotated[str, Form()] = "",
    notes: Annotated[str, Form()] = "",
    csrf_token: Annotated[str, Form()] = "",
) -> HTMLResponse:
    verify_csrf(request, csrf_token)
    form = {"title": title, "composer": composer, "notes": notes}
    try:
        song = repertoire.create_song(title=title, composer=composer, notes=notes)
    except SongValidationError as exc:
        token = generate_csrf_token(request.app.state.settings)
        response = templates.TemplateResponse(
            request,
            "song_form.html",
            {
                "active_nav": "add",
                "csrf_token": token,
                "mode": "new",
                "song": None,
                "form": form,
                "error": str(exc),
            },
            status_code=422,
        )
        set_csrf_cookie(response, token, request.app.state.settings)
        return response
    return _redirect(f"/manage/songs/{song.id}", "Piece added.")


@router.get("/songs/{song_id}", response_class=HTMLResponse)
def song_detail(
    request: Request,
    song_id: int,
    csrf_token: Annotated[str, Depends(csrf_token_dependency)],
    repertoire: Annotated[RepertoireService, Depends(get_repertoire_service)],
    history: Annotated[HistoryService, Depends(get_history_service)],
    statistics: Annotated[StatisticsService, Depends(get_statistics_service)],
) -> HTMLResponse:
    song = _song_or_404(repertoire, song_id)
    stats = statistics.get()
    return templates.TemplateResponse(
        request,
        "song_detail.html",
        {
            "active_nav": "repertoire",
            "csrf_token": csrf_token,
            "song": song,
            "history": history.list(song_id=song.id, limit=200),
            "is_current": stats.current_recommendation is not None
            and stats.current_recommendation.id == song.id,
            "message": request.query_params.get("message"),
        },
    )


@router.get("/songs/{song_id}/edit", response_class=HTMLResponse)
def edit_song_form(
    request: Request,
    song_id: int,
    csrf_token: Annotated[str, Depends(csrf_token_dependency)],
    repertoire: Annotated[RepertoireService, Depends(get_repertoire_service)],
) -> HTMLResponse:
    song = _song_or_404(repertoire, song_id)
    return templates.TemplateResponse(
        request,
        "song_form.html",
        {
            "active_nav": "repertoire",
            "csrf_token": csrf_token,
            "mode": "edit",
            "song": song,
            "form": {
                "title": song.title,
                "composer": song.composer or "",
                "notes": song.notes or "",
            },
            "error": None,
        },
    )


@router.post("/songs/{song_id}", response_class=HTMLResponse)
def update_song(
    request: Request,
    song_id: int,
    repertoire: Annotated[RepertoireService, Depends(get_repertoire_service)],
    title: Annotated[str, Form()] = "",
    composer: Annotated[str, Form()] = "",
    notes: Annotated[str, Form()] = "",
    csrf_token: Annotated[str, Form()] = "",
) -> HTMLResponse:
    verify_csrf(request, csrf_token)
    song = _song_or_404(repertoire, song_id)
    form = {"title": title, "composer": composer, "notes": notes}
    try:
        repertoire.update_song(song.id, title=title, composer=composer, notes=notes)
    except SongValidationError as exc:
        token = generate_csrf_token(request.app.state.settings)
        response = templates.TemplateResponse(
            request,
            "song_form.html",
            {
                "active_nav": "repertoire",
                "csrf_token": token,
                "mode": "edit",
                "song": song,
                "form": form,
                "error": str(exc),
            },
            status_code=422,
        )
        set_csrf_cookie(response, token, request.app.state.settings)
        return response
    return _redirect(f"/manage/songs/{song.id}", "Changes saved.")


@router.post("/songs/{song_id}/archive")
def archive_song(
    request: Request,
    song_id: int,
    repertoire: Annotated[RepertoireService, Depends(get_repertoire_service)],
    csrf_token: Annotated[str, Form()] = "",
) -> RedirectResponse:
    verify_csrf(request, csrf_token)
    try:
        repertoire.archive_song(song_id)
    except SongNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return _redirect("/manage", "Piece archived.")


@router.post("/songs/{song_id}/restore")
def restore_song(
    request: Request,
    song_id: int,
    repertoire: Annotated[RepertoireService, Depends(get_repertoire_service)],
    csrf_token: Annotated[str, Form()] = "",
) -> RedirectResponse:
    verify_csrf(request, csrf_token)
    try:
        repertoire.restore_song(song_id)
    except SongNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return _redirect("/manage", "Piece restored.")


@router.get("/songs/{song_id}/delete", response_class=HTMLResponse)
def delete_song_form(
    request: Request,
    song_id: int,
    csrf_token: Annotated[str, Depends(csrf_token_dependency)],
    repertoire: Annotated[RepertoireService, Depends(get_repertoire_service)],
) -> HTMLResponse:
    song = _song_or_404(repertoire, song_id)
    return templates.TemplateResponse(
        request,
        "confirm_delete.html",
        {
            "active_nav": "repertoire",
            "csrf_token": csrf_token,
            "song": song,
        },
    )


@router.post("/songs/{song_id}/delete")
def delete_song(
    request: Request,
    song_id: int,
    repertoire: Annotated[RepertoireService, Depends(get_repertoire_service)],
    csrf_token: Annotated[str, Form()] = "",
) -> RedirectResponse:
    verify_csrf(request, csrf_token)
    try:
        repertoire.delete_song(song_id)
    except SongNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return _redirect("/manage", "Piece deleted.")

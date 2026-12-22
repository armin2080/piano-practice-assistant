"""Request authentication helpers for the management UI and API."""

from __future__ import annotations

import secrets
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from app.core.config import Settings

_basic = HTTPBasic(auto_error=False)


def settings_from_request(request: Request) -> Settings:
    return request.app.state.settings


def _credentials_match(username: str, password: str, settings: Settings) -> bool:
    # Compare bytes so non-ASCII credentials are handled without raising.
    username_ok = secrets.compare_digest(
        username.encode("utf-8"), settings.management_username.encode("utf-8")
    )
    password_ok = secrets.compare_digest(
        password.encode("utf-8"), settings.management_password.encode("utf-8")
    )
    return username_ok and password_ok


def require_web_auth(
    request: Request,
    credentials: Annotated[HTTPBasicCredentials | None, Depends(_basic)],
) -> str:
    """Require HTTP Basic authentication for the browser management UI."""

    settings: Settings = request.app.state.settings
    if credentials is not None and _credentials_match(
        credentials.username, credentials.password, settings
    ):
        return credentials.username
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required",
        headers={"WWW-Authenticate": 'Basic realm="Piano Practice Assistant", charset="UTF-8"'},
    )


def _extract_api_key(request: Request) -> str | None:
    header_key = request.headers.get("x-api-key")
    if header_key:
        return header_key
    authorization = request.headers.get("authorization", "")
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() == "bearer" and value:
        return value
    return None


def require_api_key(request: Request) -> None:
    """Require a management API key via ``X-API-Key`` or a Bearer token."""

    settings: Settings = request.app.state.settings
    supplied = _extract_api_key(request)
    if supplied and secrets.compare_digest(
        supplied.encode("utf-8"), settings.api_key.encode("utf-8")
    ):
        return
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="A valid API key is required",
        headers={"WWW-Authenticate": "Bearer"},
    )

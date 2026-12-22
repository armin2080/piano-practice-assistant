"""CSRF protection for HTML forms in the management interface.

The UI uses HTTP Basic authentication. Browsers automatically attach Basic
credentials to cross-site form submissions, so an explicit double-submit CSRF
token is used for every state-changing form.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time

from fastapi import HTTPException, Request, Response, status

from app.core.config import Settings

CSRF_COOKIE_NAME = "ppa_csrf"
CSRF_FIELD_NAME = "csrf_token"
_MAX_AGE_SECONDS = 8 * 60 * 60
_CLOCK_SKEW_SECONDS = 60


def _secret(settings: Settings) -> bytes:
    # Derive a form-signing secret from the management password. Changing the
    # password invalidates outstanding form tokens, which is desirable.
    return hashlib.sha256(
        f"piano-practice-assistant:{settings.management_password}".encode()
    ).digest()


def _sign(secret: bytes, payload: str) -> str:
    return hmac.new(secret, payload.encode("utf-8"), hashlib.sha256).hexdigest()


def generate_csrf_token(settings: Settings, *, now: int | None = None) -> str:
    timestamp = int(time.time() if now is None else now)
    nonce = secrets.token_urlsafe(16)
    payload = f"{timestamp}.{nonce}"
    return f"{payload}.{_sign(_secret(settings), payload)}"


def is_valid_csrf_token(token: str, settings: Settings, *, now: int | None = None) -> bool:
    try:
        timestamp_text, nonce, signature = token.split(".")
        timestamp = int(timestamp_text)
    except (AttributeError, TypeError, ValueError):
        return False
    if not nonce or len(nonce) > 128:
        return False
    expected = _sign(_secret(settings), f"{timestamp_text}.{nonce}")
    if not hmac.compare_digest(signature, expected):
        return False
    current = int(time.time() if now is None else now)
    age = current - timestamp
    return -_CLOCK_SKEW_SECONDS <= age <= _MAX_AGE_SECONDS


def set_csrf_cookie(response: Response, token: str, settings: Settings) -> None:
    response.set_cookie(
        CSRF_COOKIE_NAME,
        token,
        max_age=_MAX_AGE_SECONDS,
        httponly=True,
        samesite="lax",
        secure=settings.environment == "production",
        path="/",
    )


def csrf_token_dependency(request: Request) -> str:
    """Return the token prepared by the CSRF middleware for this request."""

    token = getattr(request.state, "csrf_token", None)
    if token:
        return str(token)
    settings: Settings = request.app.state.settings
    return generate_csrf_token(settings)


def verify_csrf(request: Request, submitted_token: str) -> None:
    settings: Settings = request.app.state.settings
    cookie_token = request.cookies.get(CSRF_COOKIE_NAME, "")
    if (
        not submitted_token
        or not cookie_token
        or not hmac.compare_digest(submitted_token, cookie_token)
        or not is_valid_csrf_token(submitted_token, settings)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="The form expired or was invalid. Please reload the page and try again.",
        )

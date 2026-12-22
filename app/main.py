"""Application factory and ASGI entry point."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app import __version__
from app.alexa.handlers import build_skill
from app.alexa.verification import AlexaRequestVerifier
from app.api import alexa, health, history, recommendations, songs, web
from app.api.web import templates as web_templates
from app.core.config import Settings, get_settings
from app.core.csrf import (
    CSRF_COOKIE_NAME,
    generate_csrf_token,
    is_valid_csrf_token,
    set_csrf_cookie,
)
from app.core.database import Database, utcnow
from app.core.logging import configure_logging

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    if settings.environment == "production":
        problems = settings.production_problems()
        if problems:
            for problem in problems:
                logger.critical("Production configuration problem: %s", problem)
            raise RuntimeError("Unsafe production configuration: " + "; ".join(problems))
    else:
        settings.warn_about_insecure_defaults(logger)

    database = Database(settings.database_url)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        database.create_all()
        logger.info(
            "%s %s starting (environment=%s, database=%s)",
            settings.app_name,
            __version__,
            settings.environment,
            settings.database_url,
        )
        try:
            yield
        finally:
            logger.info("Shutting down")
            database.dispose()

    docs_enabled = settings.docs_enabled
    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        description="Personal piano repertoire rotation assistant and Alexa skill backend.",
        lifespan=lifespan,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )

    app.state.settings = settings
    app.state.db = database
    app.state.clock = utcnow
    app.state.alexa_skill = build_skill(settings)
    app.state.alexa_verifier = AlexaRequestVerifier(settings, now_fn=utcnow)

    if settings.allowed_hosts.strip() != "*":
        allowed = [
            host.strip().lower() for host in settings.allowed_hosts.split(",") if host.strip()
        ]
        # Health checks and local operators connect over loopback. These hosts
        # are never reachable through the public tunnel, so accepting them does
        # not widen the public attack surface.
        for loopback_host in ("127.0.0.1", "localhost"):
            if loopback_host not in allowed:
                allowed.append(loopback_host)
        if allowed:
            app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed)

    @app.middleware("http")
    async def request_middleware(request: Request, call_next):
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex
        started = time.perf_counter()

        csrf_cookie: str | None = None
        if request.method in {"GET", "HEAD"} and request.url.path.startswith("/manage"):
            token = request.cookies.get(CSRF_COOKIE_NAME)
            if not token or not is_valid_csrf_token(token, settings):
                token = generate_csrf_token(settings)
                csrf_cookie = token
            request.state.csrf_token = token

        try:
            response = await call_next(request)
        except Exception:
            duration_ms = (time.perf_counter() - started) * 1000
            logger.exception(
                "%s %s -> unhandled error %.1fms request_id=%s",
                request.method,
                request.url.path,
                duration_ms,
                request_id,
            )
            raise

        duration_ms = (time.perf_counter() - started) * 1000
        if request.url.path not in {"/health"}:
            logger.info(
                "%s %s -> %d %.1fms request_id=%s",
                request.method,
                request.url.path,
                response.status_code,
                duration_ms,
                request_id,
            )

        if csrf_cookie is not None:
            set_csrf_cookie(response, csrf_cookie, settings)
        response.headers["X-Request-ID"] = request_id
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Permissions-Policy", "geolocation=(), microphone=(), camera=()"
        )
        if request.url.path.startswith("/manage"):
            response.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'self'; style-src 'self'; img-src 'self' data:; "
                "form-action 'self'; frame-ancestors 'none'; base-uri 'self'",
            )
        if settings.environment == "production":
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        return response

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(request: Request, exc: StarletteHTTPException):
        if request.url.path.startswith("/manage") and exc.status_code in {403, 404}:
            return web_templates.TemplateResponse(
                request,
                "error.html",
                {
                    "active_nav": "repertoire",
                    "status": exc.status_code,
                    "detail": exc.detail,
                },
                status_code=exc.status_code,
            )
        headers = getattr(exc, "headers", None)
        return JSONResponse(
            {"detail": exc.detail},
            status_code=exc.status_code,
            headers=headers,
        )

    app.include_router(health.router)
    app.include_router(songs.router)
    app.include_router(recommendations.router)
    app.include_router(history.router)
    app.include_router(alexa.router)
    app.include_router(web.router)

    static_dir = Path(__file__).resolve().parent / "static"
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    @app.get("/", include_in_schema=False)
    def root() -> RedirectResponse:
        return RedirectResponse(url="/manage", status_code=307)

    return app


app = create_app()

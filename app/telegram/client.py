"""Minimal Telegram Bot API client built on the project's httpx dependency."""

from __future__ import annotations

from typing import Any

import httpx

DEFAULT_BASE_URL = "https://api.telegram.org"


class TelegramError(Exception):
    """Base class for Telegram failures."""


class TelegramNetworkError(TelegramError):
    """A transport-level failure.

    The message intentionally never includes the request URL, because Bot API
    URLs contain the bot token.
    """


class TelegramAPIError(TelegramError):
    """The Bot API returned an error response."""

    def __init__(
        self,
        method: str,
        status_code: int,
        description: str,
        *,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(f"{method} failed ({status_code}): {description}")
        self.method = method
        self.status_code = status_code
        self.description = description
        self.retry_after = retry_after


class TelegramClient:
    """Synchronous Bot API client.

    The bot uses long polling, so no inbound port or webhook is required.
    """

    def __init__(
        self,
        token: str,
        *,
        base_url: str = DEFAULT_BASE_URL,
        poll_timeout: int = 25,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        token = token.strip()
        if not token:
            raise ValueError("A Telegram bot token is required.")
        self._token = token
        self._base_url = base_url.rstrip("/")
        self._poll_timeout = poll_timeout
        # The read timeout must outlast a long poll, otherwise every empty poll
        # would surface as a network error.
        timeout = httpx.Timeout(
            connect=10.0,
            read=float(poll_timeout + 15),
            write=10.0,
            pool=10.0,
        )
        self._client = httpx.Client(timeout=timeout, transport=transport)

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> TelegramClient:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def _call(self, method: str, payload: dict[str, Any] | None = None) -> Any:
        url = f"{self._base_url}/bot{self._token}/{method}"
        try:
            response = self._client.post(url, json=payload or {})
        except httpx.HTTPError as exc:
            # Never include the URL (and therefore the token) in the error.
            raise TelegramNetworkError(f"{method} request failed: {type(exc).__name__}") from None

        try:
            data = response.json()
        except ValueError:
            raise TelegramAPIError(method, response.status_code, "invalid JSON response") from None

        if response.status_code >= 400 or not data.get("ok"):
            parameters = data.get("parameters") or {}
            retry_after = parameters.get("retry_after")
            raise TelegramAPIError(
                method,
                response.status_code,
                str(data.get("description") or "unknown error"),
                retry_after=retry_after if isinstance(retry_after, int) else None,
            )

        return data.get("result")

    def get_me(self) -> dict[str, Any]:
        result = self._call("getMe")
        return result if isinstance(result, dict) else {}

    def get_updates(
        self,
        *,
        offset: int | None = None,
        timeout: int | None = None,
        allowed_updates: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {"timeout": self._poll_timeout if timeout is None else timeout}
        if offset is not None:
            payload["offset"] = offset
        if allowed_updates is not None:
            payload["allowed_updates"] = allowed_updates
        result = self._call("getUpdates", payload)
        return result if isinstance(result, list) else []

    def send_message(
        self,
        chat_id: int,
        text: str,
        *,
        reply_markup: dict[str, Any] | None = None,
        disable_notification: bool = False,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "disable_web_page_preview": True,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        if disable_notification:
            payload["disable_notification"] = True
        result = self._call("sendMessage", payload)
        return result if isinstance(result, dict) else {}

    def edit_message_text(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        *,
        reply_markup: dict[str, Any] | None = None,
    ) -> None:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text,
            "disable_web_page_preview": True,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        self._call("editMessageText", payload)

    def answer_callback_query(
        self,
        callback_query_id: str,
        *,
        text: str | None = None,
        show_alert: bool = False,
    ) -> None:
        payload: dict[str, Any] = {"callback_query_id": callback_query_id}
        if text:
            payload["text"] = text
        if show_alert:
            payload["show_alert"] = True
        self._call("answerCallbackQuery", payload)

"""Long-polling runner for the Telegram bot."""

from __future__ import annotations

import logging
import signal
import threading
import time
from typing import Any

from app.core.config import Settings, get_settings
from app.core.database import Database
from app.core.logging import configure_logging
from app.telegram.bot import TelegramBot
from app.telegram.client import TelegramAPIError, TelegramClient, TelegramNetworkError

logger = logging.getLogger(__name__)


def _wait(stop_event: threading.Event | None, seconds: float) -> None:
    if stop_event is not None:
        stop_event.wait(seconds)
    else:
        time.sleep(seconds)


def run_bot(
    settings: Settings,
    *,
    client: Any = None,
    stop_event: threading.Event | None = None,
    once: bool = False,
) -> int:
    """Run the bot until stopped.

    ``once`` processes a single getUpdates batch and exits, which is useful for
    diagnostics and tests.
    """

    configure_logging(settings.log_level)

    token = settings.telegram_bot_token.strip()
    if not token:
        logger.error(
            "TELEGRAM_BOT_TOKEN is not set. Create a bot with @BotFather and add the token to .env."
        )
        return 2

    allowed = settings.telegram_allowed_chat_id_set
    if not allowed:
        logger.error(
            "TELEGRAM_ALLOWED_CHAT_IDS is empty. Send /start to your bot, run "
            "`piano telegram-id`, and add the ID to .env."
        )
        return 2

    database = Database(settings.database_url)
    database.create_all()
    owns_client = client is None
    if client is None:
        client = TelegramClient(token, poll_timeout=settings.telegram_poll_timeout)

    bot = TelegramBot(settings=settings, database=database, client=client)
    logger.info(
        "Telegram bot started (poll timeout %ss, %d allowed chat(s))",
        settings.telegram_poll_timeout,
        len(allowed),
    )

    offset: int | None = None
    try:
        while stop_event is None or not stop_event.is_set():
            try:
                updates = client.get_updates(
                    offset=offset,
                    timeout=settings.telegram_poll_timeout,
                    allowed_updates=["message", "callback_query"],
                )
            except TelegramAPIError as exc:
                if exc.status_code == 409:
                    logger.warning("Another bot instance is polling; retrying in 5 seconds")
                    _wait(stop_event, 5)
                    continue
                if exc.retry_after:
                    logger.warning("Telegram rate limit; retrying in %s seconds", exc.retry_after)
                    _wait(stop_event, float(exc.retry_after))
                    continue
                logger.error("Telegram getUpdates failed: %s", exc)
                _wait(stop_event, 5)
                continue
            except TelegramNetworkError as exc:
                logger.warning("Telegram network error: %s", exc)
                _wait(stop_event, 5)
                continue
            except Exception:
                logger.exception("Unexpected Telegram polling error")
                _wait(stop_event, 5)
                continue

            for update in updates:
                update_id = update.get("update_id")
                if isinstance(update_id, int):
                    offset = update_id + 1
                bot.handle_update(update)
                if stop_event is not None and stop_event.is_set():
                    break

            if once:
                return 0
    finally:
        if owns_client:
            client.close()
        database.dispose()

    return 0


def main() -> int:
    stop_event = threading.Event()

    def _stop(signum: int, frame: Any) -> None:
        logger.info("Received signal %s; stopping", signum)
        stop_event.set()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    return run_bot(get_settings(), stop_event=stop_event)

"""Helpers for discovering the chat IDs that may use the bot."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(slots=True)
class DiscoveredChat:
    chat_id: int
    label: str
    last_text: str | None = None


def _chat_label(chat: dict[str, Any]) -> str:
    title = chat.get("title")
    if title:
        return str(title)

    name = " ".join(
        part for part in (chat.get("first_name"), chat.get("last_name")) if part
    ).strip()
    username = chat.get("username")
    if name and username:
        return f"{name} (@{username})"
    if username:
        return f"@{username}"
    if name:
        return name
    return f"chat {chat.get('id')}"


def discover_chats(client: Any, *, limit: int = 100) -> list[DiscoveredChat]:
    """Return chats with pending updates, for allowlist setup.

    The call deliberately uses no offset, so the updates remain pending and the
    bot will still receive them on its first poll.
    """

    updates = client.get_updates(
        offset=None,
        timeout=0,
        allowed_updates=["message"],
    )
    seen: dict[int, DiscoveredChat] = {}
    for update in updates:
        message = update.get("message") or update.get("edited_message") or {}
        chat = message.get("chat") or {}
        chat_id = chat.get("id")
        if not isinstance(chat_id, int):
            continue
        existing = seen.get(chat_id)
        if existing is None:
            seen[chat_id] = DiscoveredChat(
                chat_id=chat_id,
                label=_chat_label(chat),
                last_text=message.get("text"),
            )
        else:
            # Keep the first (usually most informative) label but show the
            # most recent message text.
            existing.last_text = message.get("text")
        if len(seen) >= limit:
            break
    return list(seen.values())

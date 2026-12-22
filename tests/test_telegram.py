"""Tests for the Telegram bot integration."""

from __future__ import annotations

import json
import threading

import httpx
import pytest

from app.core.config import Settings
from app.services.history import HistoryService
from app.services.repertoire import RepertoireService
from app.telegram.bot import TelegramBot, _fit, parse_command
from app.telegram.client import (
    TelegramAPIError,
    TelegramClient,
    TelegramNetworkError,
)
from app.telegram.runner import run_bot
from app.telegram.setup import _chat_label, discover_chats


class FakeTelegramClient:
    def __init__(self, updates: list[dict] | None = None) -> None:
        self._updates = list(updates or [])
        self.messages: list[dict] = []
        self.edits: list[dict] = []
        self.callback_answers: list[dict] = []
        self.get_updates_calls: list[dict] = []
        self.closed = False

    def send_message(self, chat_id, text, *, reply_markup=None, disable_notification=False):
        self.messages.append({"chat_id": chat_id, "text": text, "reply_markup": reply_markup})
        return {"message_id": len(self.messages)}

    def edit_message_text(self, chat_id, message_id, text, *, reply_markup=None):
        self.edits.append(
            {
                "chat_id": chat_id,
                "message_id": message_id,
                "text": text,
                "reply_markup": reply_markup,
            }
        )

    def answer_callback_query(self, callback_query_id, *, text=None, show_alert=False):
        self.callback_answers.append({"id": callback_query_id, "text": text})

    def get_updates(self, *, offset=None, timeout=None, allowed_updates=None):
        self.get_updates_calls.append(
            {"offset": offset, "timeout": timeout, "allowed_updates": allowed_updates}
        )
        updates = self._updates
        self._updates = []
        return updates

    def close(self) -> None:
        self.closed = True


def message(text: str, *, chat_id: int = 42, update_id: int = 1) -> dict:
    return {
        "update_id": update_id,
        "message": {
            "message_id": 10,
            "date": 0,
            "chat": {"id": chat_id, "type": "private"},
            "from": {"id": chat_id},
            "text": text,
        },
    }


def callback(data: str, *, chat_id: int = 42, update_id: int = 2) -> dict:
    return {
        "update_id": update_id,
        "callback_query": {
            "id": "callback-1",
            "from": {"id": chat_id},
            "message": {
                "message_id": 10,
                "chat": {"id": chat_id, "type": "private"},
            },
            "data": data,
        },
    }


@pytest.fixture
def telegram_settings(settings: Settings, database) -> Settings:
    return settings.model_copy(
        update={
            "database_url": database.database_url,
            "telegram_bot_token": "123456:test-token",
            "telegram_allowed_chat_ids": "42",
        }
    )


@pytest.fixture
def bot(telegram_settings, database, clock):
    client = FakeTelegramClient()
    return TelegramBot(
        settings=telegram_settings,
        database=database,
        client=client,
        now_fn=clock,
    ), client


def last_text(client: FakeTelegramClient) -> str:
    assert client.messages, "expected the bot to send a message"
    return client.messages[-1]["text"]


def test_parse_command_variants():
    assert parse_command("/next") == ("next", "")
    assert parse_command("/NEXT ") == ("next", "")
    assert parse_command("/add@PianoBot Clair de Lune | Debussy") == (
        "add",
        "Clair de Lune | Debussy",
    )
    assert parse_command("/help extra words") == ("help", "extra words")
    assert parse_command("hello") == (None, "")
    assert parse_command("") == (None, "")


def test_unauthorized_chat_is_rejected(bot, database):
    bot, client = bot
    bot.handle_update(message("/next", chat_id=99))

    text = last_text(client)
    assert "private" in text
    assert "99" in text

    bot.handle_update(callback("played:1", chat_id=99))
    assert client.callback_answers[-1]["text"] == "Not authorized."

    with database.session_scope() as session:
        assert HistoryService(session).count() == 0
        assert RepertoireService(session).list_songs() == []


def test_start_help_and_whoami(bot):
    bot, client = bot

    bot.handle_update(message("/start"))
    assert "piano practice assistant" in last_text(client).lower()
    assert "/next" in last_text(client)

    bot.handle_update(message("/help"))
    assert "/add" in last_text(client)
    assert "/archive" in last_text(client)

    bot.handle_update(message("/whoami"))
    assert "42" in last_text(client)


def test_plain_text_and_unknown_commands(bot):
    bot, client = bot

    bot.handle_update(message("hello there"))
    assert "didn't catch that" in last_text(client)

    bot.handle_update(message("/bogus"))
    assert "Unknown command /bogus" in last_text(client)


def test_add_list_and_next(bot, database):
    bot, client = bot

    bot.handle_update(message("/add Clair de Lune | Claude Debussy"))
    assert "Added Clair de Lune by Claude Debussy" in last_text(client)
    assert "ID 1" in last_text(client)

    bot.handle_update(message("/list"))
    assert "Active pieces (1)" in last_text(client)
    assert "[1] Clair de Lune — Claude Debussy" in last_text(client)

    bot.handle_update(message("/next"))
    text = last_text(client)
    assert "Next up: Clair de Lune by Claude Debussy" in text
    assert "Cycle 1: 0/1 played, 1 pending." in text

    bot.handle_update(message("/next"))
    assert "This is still your current piece." in last_text(client)

    with database.session_scope() as session:
        songs = RepertoireService(session).list_songs()
        assert [(song.id, song.title, song.composer) for song in songs] == [
            (1, "Clair de Lune", "Claude Debussy")
        ]


def test_add_without_composer_and_validation(bot):
    bot, client = bot

    bot.handle_update(message("/add Moonlight Sonata"))
    assert "Added Moonlight Sonata (ID 1)" in last_text(client)
    assert "by" not in last_text(client)

    bot.handle_update(message("/add"))
    assert "Usage: /add Title | Composer" in last_text(client)

    bot.handle_update(message("/add    |   "))
    assert "Couldn't add that piece" in last_text(client)


def test_played_requires_confirmation_then_records(bot, database):
    bot, client = bot
    bot.handle_update(message("/add A"))
    bot.handle_update(message("/add B"))
    bot.handle_update(message("/next"))

    bot.handle_update(message("/played"))
    prompt = client.messages[-1]
    assert "Did you play A?" in prompt["text"]
    assert prompt["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "played:1"

    with database.session_scope() as session:
        assert HistoryService(session).count() == 0

    bot.handle_update(callback("played:1"))
    assert client.callback_answers[-1]["text"] == "Recorded."
    assert "Recorded: A." in client.edits[-1]["text"]
    assert "Next up: B" in client.edits[-1]["text"]
    assert client.edits[-1]["reply_markup"] == {"inline_keyboard": []}

    with database.session_scope() as session:
        history = HistoryService(session).list()
        assert [record.song.title for record in history] == ["A"]
        assert RepertoireService(session).get_song(1).total_plays == 1


def test_played_cancel_records_nothing(bot, database):
    bot, client = bot
    bot.handle_update(message("/add A"))
    bot.handle_update(message("/next"))
    bot.handle_update(message("/played"))

    bot.handle_update(callback("cancel"))
    assert client.callback_answers[-1]["text"] == "Cancelled."
    assert "Cancelled" in client.edits[-1]["text"]

    with database.session_scope() as session:
        assert HistoryService(session).count() == 0


def test_stale_play_button_is_rejected(bot, database):
    bot, client = bot
    for title in ("A", "B", "C"):
        bot.handle_update(message(f"/add {title}"))
    bot.handle_update(message("/next"))
    bot.handle_update(message("/skip"))

    # The old confirmation button for A is now stale: B is current.
    bot.handle_update(callback("played:1"))
    assert client.callback_answers[-1]["text"] == "Not recorded."
    assert "no longer current" in client.edits[-1]["text"]

    with database.session_scope() as session:
        assert HistoryService(session).count() == 0

    bot.handle_update(message("/played"))
    assert "Did you play B?" in last_text(client)
    bot.handle_update(callback("played:2"))
    assert "Recorded: B." in client.edits[-1]["text"]


def test_skip_does_not_record_and_advances(bot, database):
    bot, client = bot
    bot.handle_update(message("/add A"))
    bot.handle_update(message("/add B"))
    bot.handle_update(message("/next"))

    bot.handle_update(message("/skip"))
    text = last_text(client)
    assert "Skipped A." in text
    assert "Next up: B" in text

    with database.session_scope() as session:
        assert HistoryService(session).count() == 0


def test_skip_single_pending_piece_comes_back(bot):
    bot, client = bot
    bot.handle_update(message("/add A"))
    bot.handle_update(message("/next"))
    bot.handle_update(message("/skip"))

    text = last_text(client)
    assert "Skipped A." in text
    assert "only pending piece" in text
    assert "Next up: A" in text


def test_list_filters_archive_and_restore(bot, database):
    bot, client = bot
    bot.handle_update(message("/add A"))
    bot.handle_update(message("/add B"))

    bot.handle_update(message("/archive 2"))
    assert "Archived B" in last_text(client)

    bot.handle_update(message("/list active"))
    assert "[1] A" in last_text(client)
    assert "B" not in last_text(client)

    bot.handle_update(message("/list archived"))
    assert "[2] B" in last_text(client)

    bot.handle_update(message("/list all"))
    assert "[1] A" in last_text(client)
    assert "[2] B" in last_text(client)

    bot.handle_update(message("/list nonsense"))
    assert "Usage: /list" in last_text(client)

    bot.handle_update(message("/restore 2"))
    assert "Restored B" in last_text(client)

    with database.session_scope() as session:
        assert RepertoireService(session).get_song(2).is_archived is False


def test_list_shows_play_counts_and_last_played(bot, clock):
    bot, client = bot
    bot.handle_update(message("/add Für Elise | Beethoven"))
    bot.handle_update(message("/add Clair de Lune | Debussy"))
    bot.handle_update(message("/next"))
    bot.handle_update(message("/played"))
    bot.handle_update(callback("played:1"))

    bot.handle_update(message("/list"))
    text = last_text(client)
    assert "[1] Für Elise — Beethoven · 1 play, last 2026-01-01 12:00 UTC" in text
    assert "[2] Clair de Lune — Debussy · never played" in text
    assert "/show ID for details" in text


def test_list_all_counts_active_and_archived(bot):
    bot, client = bot
    bot.handle_update(message("/add A"))
    bot.handle_update(message("/add B"))
    bot.handle_update(message("/archive 2"))

    bot.handle_update(message("/list all"))
    text = last_text(client)
    assert "All pieces (2): 1 active, 1 archived" in text
    assert "[2] B · never played · archived" in text


def test_show_reports_details_cycle_status_and_buttons(bot, clock):
    bot, client = bot
    bot.handle_update(message("/add Clair de Lune | Claude Debussy"))
    bot.handle_update(message("/add Arabesque | Claude Debussy"))
    bot.handle_update(message("/next"))

    bot.handle_update(message("/show 1"))
    reply = client.messages[-1]
    text = reply["text"]
    assert "[1] Clair de Lune" in text
    assert "Composer: Claude Debussy" in text
    assert "Status: active" in text
    assert "Plays: never played" in text
    assert "This cycle 1: pending" in text
    buttons = reply["reply_markup"]["inline_keyboard"][0]
    assert buttons[0]["callback_data"] == "archive:1"
    assert buttons[1]["callback_data"] == "delete:1"

    clock.advance(seconds=600)
    bot.handle_update(message("/played"))
    bot.handle_update(callback("played:1", update_id=3))

    bot.handle_update(message("/show 1"))
    text = last_text(client)
    assert "Plays: 1 play, last 2026-01-01 12:10 UTC" in text
    assert "This cycle 1: played (2026-01-01 12:10 UTC)" in text
    assert "Recent plays:" in text


def test_show_keeps_notes_and_reports_archived(bot):
    bot, client = bot
    bot.handle_update(message("/add A | B"))
    bot.handle_update(message("/add C"))
    bot.handle_update(message("/next"))
    bot.handle_update(message("/edit 1 notes slow practice"))
    bot.handle_update(message("/archive 1"))

    bot.handle_update(message("/show 1"))
    reply = client.messages[-1]
    assert "Notes: slow practice" in reply["text"]
    assert "Status: archived" in reply["text"]
    assert "This cycle 1: not in this rotation" in reply["text"]
    assert reply["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "restore:1"


def test_show_usage_and_unknown_song(bot):
    bot, client = bot
    bot.handle_update(message("/show"))
    assert "Usage: /show ID" in last_text(client)

    bot.handle_update(message("/show 99"))
    assert "couldn't find a piece with ID 99" in last_text(client)


def test_edit_updates_and_clears_fields(bot, database):
    bot, client = bot
    bot.handle_update(message("/add Old Title | Someone"))

    bot.handle_update(message("/edit 1 title Clair de Lune"))
    assert "Updated [1] Clair de Lune" in last_text(client)

    bot.handle_update(message("/edit 1 composer Claude Debussy"))
    assert "Composer: Claude Debussy" in last_text(client)

    bot.handle_update(message("/edit 1 notes practice bars 12-20"))
    assert "Notes: practice bars 12-20" in last_text(client)

    bot.handle_update(message("/edit 1 composer -"))
    assert "Composer: —" in last_text(client)

    with database.session_scope() as session:
        song = RepertoireService(session).get_song(1)
        assert song.title == "Clair de Lune"
        assert song.composer is None
        assert song.notes == "practice bars 12-20"


def test_edit_usage_and_validation(bot):
    bot, client = bot
    bot.handle_update(message("/add A"))

    bot.handle_update(message("/edit"))
    assert "Usage: /edit ID" in last_text(client)

    bot.handle_update(message("/edit 1"))
    assert "Editing [1] A" in last_text(client)

    bot.handle_update(message("/edit nope title X"))
    assert "Usage: /edit ID" in last_text(client)

    bot.handle_update(message("/edit 99 title X"))
    assert "couldn't find a piece with ID 99" in last_text(client)

    bot.handle_update(message("/edit 1 colour blue"))
    assert "Unknown field 'colour'" in last_text(client)

    bot.handle_update(message("/edit 1 title -"))
    assert "title can't be empty" in last_text(client)

    bot.handle_update(message("/edit 1 title " + "x" * 501))
    assert "Couldn't update that piece" in last_text(client)


def test_show_buttons_archive_and_restore(bot, database):
    bot, client = bot
    bot.handle_update(message("/add A"))

    bot.handle_update(callback("archive:1"))
    assert "Archived A" in client.edits[-1]["text"]
    with database.session_scope() as session:
        assert RepertoireService(session).get_song(1).is_archived is True

    bot.handle_update(message("/show 1"))
    buttons = client.messages[-1]["reply_markup"]["inline_keyboard"][0]
    assert buttons[0]["callback_data"] == "restore:1"

    bot.handle_update(callback("restore:1", update_id=3))
    assert "Restored A" in client.edits[-1]["text"]
    with database.session_scope() as session:
        assert RepertoireService(session).get_song(1).is_archived is False


def test_toggle_callback_with_missing_song(bot):
    bot, client = bot
    bot.handle_update(callback("archive:7"))
    assert client.callback_answers[-1]["text"] == "Not found."
    assert "couldn't find a piece with ID 7" in client.edits[-1]["text"]


def test_archive_and_restore_errors(bot):
    bot, client = bot

    bot.handle_update(message("/archive"))
    assert "Usage: /archive ID" in last_text(client)

    bot.handle_update(message("/archive 999"))
    assert "couldn't find a piece with ID 999" in last_text(client)

    bot.handle_update(message("/restore nope"))
    assert "Usage: /restore ID" in last_text(client)


def test_delete_requires_confirmation(bot, database):
    bot, client = bot
    bot.handle_update(message("/add A"))

    bot.handle_update(message("/delete 1"))
    prompt = client.messages[-1]
    assert "Permanently delete A" in prompt["text"]
    assert prompt["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "delete:1"

    with database.session_scope() as session:
        assert RepertoireService(session).get_song(1) is not None

    bot.handle_update(callback("delete:1"))
    assert client.callback_answers[-1]["text"] == "Deleted."
    assert "Deleted A" in client.edits[-1]["text"]

    with database.session_scope() as session:
        assert RepertoireService(session).list_songs() == []

    bot.handle_update(callback("delete:1"))
    assert client.callback_answers[-1]["text"] == "Not found."
    assert "couldn't find a piece with ID 1" in client.edits[-1]["text"]


def test_delete_usage_and_invalid_callback(bot):
    bot, client = bot

    bot.handle_update(message("/delete"))
    assert "Usage: /delete ID" in last_text(client)

    bot.handle_update(callback("played:abc"))
    assert client.callback_answers[-1]["text"] == "Invalid action."
    assert "confirmation is invalid" in client.edits[-1]["text"]

    bot.handle_update(callback("unknown"))
    assert client.callback_answers[-1]["text"] == "This action is no longer supported."


def test_history_and_stats(bot):
    bot, client = bot
    bot.handle_update(message("/add A"))
    bot.handle_update(message("/add B"))
    bot.handle_update(message("/next"))
    bot.handle_update(message("/played"))
    bot.handle_update(callback("played:1"))

    bot.handle_update(message("/stats"))
    text = last_text(client)
    assert "Repertoire: 2 active, 0 archived" in text
    assert "Cycle 1: 1/2 played, 1 pending" in text
    assert "Current: B" in text

    bot.handle_update(message("/history"))
    assert "Recent plays (1):" in last_text(client)
    assert "A" in last_text(client)

    bot.handle_update(message("/history nope"))
    assert "Usage: /history [1-50]" in last_text(client)

    bot.handle_update(message("/played"))
    bot.handle_update(callback("played:2"))
    assert "That completed the rotation cycle." in client.edits[-1]["text"]
    assert "Cycle 2:" in client.edits[-1]["text"]


def test_empty_repertoire_messages(bot):
    bot, client = bot

    bot.handle_update(message("/next"))
    assert "Your repertoire is empty" in last_text(client)
    assert "/add Clair de Lune | Claude Debussy" in last_text(client)

    bot.handle_update(message("/played"))
    assert "Your repertoire is empty" in last_text(client)

    bot.handle_update(message("/skip"))
    assert "nothing to skip" in last_text(client)

    bot.handle_update(message("/list all"))
    assert "No pieces yet" in last_text(client)

    bot.handle_update(message("/stats"))
    assert "Cycle: not started" in last_text(client)


def test_unexpected_handler_failure_sends_generic_message(bot, monkeypatch):
    bot, client = bot

    def boom(chat_id, args):
        raise RuntimeError("boom")

    monkeypatch.setitem(bot._handlers, "next", boom)
    bot.handle_update(message("/next"))

    assert last_text(client) == "Something went wrong. Please try again."


def test_fit_truncates_long_messages():
    text = "x" * 5000
    fitted = _fit(text)
    assert len(fitted) <= 4000
    assert fitted.endswith("…")


def test_runner_refuses_missing_configuration(settings, database):
    client = FakeTelegramClient()
    assert run_bot(settings, client=client, once=True) == 2

    token_only = settings.model_copy(
        update={"telegram_bot_token": "123456:test-token", "telegram_allowed_chat_ids": ""}
    )
    assert run_bot(token_only, client=client, once=True) == 2


def test_runner_processes_one_batch(telegram_settings, database):
    client = FakeTelegramClient([message("/add Runner Test")])
    assert run_bot(telegram_settings, client=client, once=True) == 0
    assert "Added Runner Test" in last_text(client)
    assert client.get_updates_calls[0]["allowed_updates"] == [
        "message",
        "callback_query",
    ]

    with database.session_scope() as session:
        assert [song.title for song in RepertoireService(session).list_songs()] == ["Runner Test"]


def test_chat_label_fallbacks():
    assert _chat_label({"id": 1, "username": "solo"}) == "@solo"
    assert _chat_label({"id": 2, "first_name": "Solo"}) == "Solo"
    assert _chat_label({"id": 3}) == "chat 3"


def test_callback_without_chat_is_answered(bot):
    bot, client = bot
    bot.handle_update({"update_id": 1, "callback_query": {"id": "callback-x", "data": "played:1"}})
    assert client.callback_answers[-1] == {
        "id": "callback-x",
        "text": "This action is unavailable.",
    }


class FailingTelegramClient:
    def __init__(self, exc: Exception, stop_event: threading.Event) -> None:
        self.exc = exc
        self.stop_event = stop_event
        self.calls = 0

    def get_updates(self, **_kwargs):
        self.calls += 1
        self.stop_event.set()
        raise self.exc

    def close(self) -> None:
        pass


@pytest.mark.parametrize(
    "exc",
    [
        TelegramAPIError("getUpdates", 409, "Conflict"),
        TelegramAPIError("getUpdates", 429, "Too Many Requests", retry_after=1),
        TelegramAPIError("getUpdates", 500, "Server Error"),
        TelegramNetworkError("getUpdates request failed: ConnectError"),
        RuntimeError("unexpected"),
    ],
)
def test_runner_retries_errors_and_stops(telegram_settings, database, exc):
    stop_event = threading.Event()
    client = FailingTelegramClient(exc, stop_event)

    assert run_bot(telegram_settings, client=client, stop_event=stop_event) == 0
    assert client.calls == 1


def test_client_method_payloads():
    payloads: list[tuple[str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payloads.append((request.url.path.rsplit("/", 1)[-1], json.loads(request.content)))
        return httpx.Response(200, json={"ok": True, "result": {}})

    client = _mock_client(handler)
    try:
        client.send_message(42, "hello", reply_markup={"inline_keyboard": []})
        client.edit_message_text(42, 10, "edited", reply_markup={"inline_keyboard": []})
        client.answer_callback_query("cb", text="ok")
        client.get_updates(offset=5, timeout=0, allowed_updates=["message"])
    finally:
        client.close()

    assert [method for method, _ in payloads] == [
        "sendMessage",
        "editMessageText",
        "answerCallbackQuery",
        "getUpdates",
    ]
    assert payloads[0][1]["chat_id"] == 42
    assert payloads[0][1]["disable_web_page_preview"] is True
    assert payloads[1][1]["message_id"] == 10
    assert payloads[2][1]["callback_query_id"] == "cb"
    assert payloads[3][1] == {
        "timeout": 0,
        "offset": 5,
        "allowed_updates": ["message"],
    }


def test_discover_chats_labels_and_deduplicates():
    updates = [
        {
            "update_id": 1,
            "message": {
                "chat": {
                    "id": 42,
                    "type": "private",
                    "first_name": "Armin",
                    "last_name": "Z",
                    "username": "armin",
                },
                "text": "/start",
            },
        },
        {
            "update_id": 2,
            "message": {
                "chat": {"id": -100123, "type": "group", "title": "Piano House"},
                "text": "hello",
            },
        },
        {
            "update_id": 3,
            "message": {
                "chat": {"id": 42, "type": "private", "first_name": "Armin"},
                "text": "/next",
            },
        },
        {"update_id": 4, "message": {"chat": {"id": "nope"}}},
    ]
    client = FakeTelegramClient(updates)

    chats = discover_chats(client)

    assert [(chat.chat_id, chat.label) for chat in chats] == [
        (42, "Armin Z (@armin)"),
        (-100123, "Piano House"),
    ]
    assert chats[0].last_text == "/next"
    assert client.get_updates_calls[0]["offset"] is None
    assert client.get_updates_calls[0]["timeout"] == 0


def _mock_client(handler):
    return TelegramClient(
        "123456:SUPER-SECRET-TOKEN",
        transport=httpx.MockTransport(handler),
    )


def test_client_success_and_payload():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["method"] = request.method
        return httpx.Response(200, json={"ok": True, "result": {"id": 1}})

    client = _mock_client(handler)
    try:
        assert client.get_me() == {"id": 1}
    finally:
        client.close()
    assert "/getMe" in seen["url"]
    assert seen["method"] == "POST"


def test_client_api_error_does_not_leak_token():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            json={"ok": False, "description": "Unauthorized"},
        )

    client = _mock_client(handler)
    try:
        with pytest.raises(TelegramAPIError) as excinfo:
            client.send_message(42, "hello")
    finally:
        client.close()

    assert excinfo.value.status_code == 401
    assert "SUPER-SECRET-TOKEN" not in str(excinfo.value)


def test_client_rate_limit_retry_after():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            json={
                "ok": False,
                "description": "Too Many Requests",
                "parameters": {"retry_after": 7},
            },
        )

    client = _mock_client(handler)
    try:
        with pytest.raises(TelegramAPIError) as excinfo:
            client.get_updates(timeout=0)
    finally:
        client.close()

    assert excinfo.value.retry_after == 7


def test_client_network_error_does_not_leak_token():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom", request=request)

    client = _mock_client(handler)
    try:
        with pytest.raises(TelegramNetworkError) as excinfo:
            client.get_me()
    finally:
        client.close()

    assert "SUPER-SECRET-TOKEN" not in str(excinfo.value)
    assert "ConnectError" in str(excinfo.value)


def test_client_invalid_json_is_an_api_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="not json")

    client = _mock_client(handler)
    try:
        with pytest.raises(TelegramAPIError) as excinfo:
            client.get_me()
    finally:
        client.close()

    assert "invalid JSON" in str(excinfo.value)

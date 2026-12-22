"""Telegram command handling for the piano practice assistant.

The bot is intentionally a thin layer over the same services used by the HTTP
API and the Alexa skill. It does not keep its own rotation state.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

from app.core.config import Settings
from app.core.database import Database, utcnow
from app.services.history import HistoryService
from app.services.recommendations import (
    COMPLETE_ALREADY_PLAYED,
    COMPLETE_NO_CURRENT,
    COMPLETE_SONG_UNAVAILABLE,
    COMPLETE_STALE,
    REASON_ALL_SKIPPED_RESET,
    REASON_NEW_CYCLE,
    REASON_NO_ACTIVE_SONGS,
    CompleteResult,
    RecommendationResult,
    RecommendationService,
)
from app.services.repertoire import RepertoireService, SongNotFoundError, SongValidationError
from app.services.statistics import StatisticsService
from app.telegram.client import TelegramAPIError

logger = logging.getLogger(__name__)

TELEGRAM_MESSAGE_LIMIT = 4000
_COMMAND_RE = re.compile(
    r"^/([A-Za-z0-9_]+)(?:@[A-Za-z0-9_]+)?(?:\s+(.*))?$",
    re.DOTALL,
)

_HELP_TEXT = """Piano Practice Assistant

Commands:
/next - get today's piece
/played - record the current piece (asks for confirmation)
/skip - skip this piece without recording a play
/add Title | Composer - add a piece (composer optional)
/list [active|archived|all] - pieces with play counts and last played
/show ID - full details for one piece
/edit ID field value - change title, composer or notes
/archive ID - stop recommending a piece, keeping its history
/restore ID - bring an archived piece back
/delete ID - permanently delete a piece (asks for confirmation)
/history [1-50] - recent plays
/stats - repertoire and rotation progress
/whoami - show your chat ID

The rotation plays every active piece once per cycle, oldest-played first."""


def parse_command(text: str) -> tuple[str | None, str]:
    """Split a Telegram message into a command and its arguments."""

    match = _COMMAND_RE.match(text.strip())
    if match is None:
        return None, ""
    return match.group(1).lower(), (match.group(2) or "").strip()


def _describe(song: Any) -> str:
    if getattr(song, "composer", None):
        return f"{song.title} by {song.composer}"
    return song.title


_STAMP_WITH_TIME = "%Y-%m-%d %H:%M UTC"
_STAMP_DATE_ONLY = "%Y-%m-%d"
_CLEAR_VALUES = {"", "-", "—", "–"}

_EDIT_USAGE = (
    "Usage: /edit ID field value\n"
    "Fields: title, composer, notes\n"
    "Examples:\n"
    "  /edit 3 title Clair de Lune\n"
    "  /edit 3 composer Claude Debussy\n"
    "  /edit 3 notes practice bars 12-20\n"
    "  /edit 3 composer -   (clears the composer)"
)


def _stamp(value: Any, *, with_time: bool = True) -> str:
    pattern = _STAMP_WITH_TIME if with_time else _STAMP_DATE_ONLY
    return value.strftime(pattern)


def _plays_label(song: Any) -> str:
    """Summarise how often and how recently a piece was played."""

    plays = int(getattr(song, "total_plays", 0) or 0)
    if plays == 0:
        return "never played"
    label = f"{plays} play" + ("" if plays == 1 else "s")
    last_played = getattr(song, "last_played_at", None)
    if last_played is not None:
        label += f", last {_stamp(last_played)}"
    return label


def _cycle_label(status: Any) -> str:
    if status.cycle_number is None:
        return "This cycle: not started yet"
    if not status.in_cycle:
        return f"This cycle {status.cycle_number}: not in this rotation"
    if status.played_at is not None:
        return f"This cycle {status.cycle_number}: played ({_stamp(status.played_at)})"
    return f"This cycle {status.cycle_number}: pending"


def _fit(text: str, limit: int = TELEGRAM_MESSAGE_LIMIT) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 4].rstrip() + "\n…"


@dataclass(slots=True)
class BotReply:
    text: str
    reply_markup: dict[str, Any] | None = None


class TelegramBot:
    def __init__(
        self,
        *,
        settings: Settings,
        database: Database,
        client: Any,
        now_fn: Any = utcnow,
    ) -> None:
        self.settings = settings
        self.database = database
        self.client = client
        self.now = now_fn
        self.allowed_chat_ids = settings.telegram_allowed_chat_id_set
        self._handlers = {
            "start": self._cmd_start,
            "help": self._cmd_help,
            "next": self._cmd_next,
            "played": self._cmd_played,
            "skip": self._cmd_skip,
            "add": self._cmd_add,
            "list": self._cmd_list,
            "show": self._cmd_show,
            "info": self._cmd_show,
            "edit": self._cmd_edit,
            "archive": self._cmd_archive,
            "restore": self._cmd_restore,
            "delete": self._cmd_delete,
            "history": self._cmd_history,
            "stats": self._cmd_stats,
            "whoami": self._cmd_whoami,
        }

    # -- update entry points ------------------------------------------------
    def handle_update(self, update: dict[str, Any]) -> None:
        try:
            if "message" in update:
                self._handle_message(update["message"])
            elif "callback_query" in update:
                self._handle_callback(update["callback_query"])
        except Exception:
            logger.exception("Failed to handle Telegram update %s", update.get("update_id"))
            chat_id = self._update_chat_id(update)
            if chat_id is not None and chat_id in self.allowed_chat_ids:
                try:
                    self.client.send_message(chat_id, "Something went wrong. Please try again.")
                except Exception:
                    logger.exception("Failed to send Telegram error reply")

    @staticmethod
    def _update_chat_id(update: dict[str, Any]) -> int | None:
        message = update.get("message") or update.get("callback_query", {}).get("message") or {}
        chat = message.get("chat") or {}
        chat_id = chat.get("id")
        return chat_id if isinstance(chat_id, int) else None

    def _handle_message(self, message: dict[str, Any]) -> None:
        chat = message.get("chat") or {}
        chat_id = chat.get("id")
        if not isinstance(chat_id, int):
            return

        text = (message.get("text") or "").strip()
        if chat_id not in self.allowed_chat_ids:
            self._reply_unauthorized(chat_id, chat)
            return

        command, args = parse_command(text)
        if command is None:
            self.client.send_message(
                chat_id, "I didn't catch that. Use /help to see what I can do."
            )
            return

        handler = self._handlers.get(command)
        if handler is None:
            self.client.send_message(chat_id, f"Unknown command /{command}. Use /help.")
            return

        logger.info("Telegram command /%s from chat %s", command, chat_id)
        reply = handler(chat_id, args)
        self.client.send_message(
            chat_id,
            _fit(reply.text),
            reply_markup=reply.reply_markup,
        )

    def _reply_unauthorized(self, chat_id: int, chat: dict[str, Any]) -> None:
        name = chat.get("username") or chat.get("first_name") or "there"
        self.client.send_message(
            chat_id,
            f"Sorry {name}, this bot is private.\n\n"
            f"Your chat ID is {chat_id}. Ask the owner to add it to "
            "TELEGRAM_ALLOWED_CHAT_IDS.",
        )

    def _handle_callback(self, callback: dict[str, Any]) -> None:
        callback_id = callback.get("id")
        message = callback.get("message") or {}
        chat = message.get("chat") or {}
        chat_id = chat.get("id")
        message_id = message.get("message_id")
        data = callback.get("data") or ""

        if not isinstance(callback_id, str):
            return
        if not isinstance(chat_id, int):
            self.client.answer_callback_query(callback_id, text="This action is unavailable.")
            return
        if chat_id not in self.allowed_chat_ids:
            self.client.answer_callback_query(callback_id, text="Not authorized.")
            return

        action, _, value = data.partition(":")
        if action == "cancel":
            self.client.answer_callback_query(callback_id, text="Cancelled.")
            self._replace_message(chat_id, message_id, "Cancelled. Nothing was recorded.")
        elif action == "played":
            self._confirm_played(callback_id, chat_id, message_id, value)
        elif action == "delete":
            self._confirm_delete(callback_id, chat_id, message_id, value)
        elif action in {"archive", "restore"}:
            self._confirm_toggle(callback_id, chat_id, message_id, value, action=action)
        else:
            self.client.answer_callback_query(
                callback_id, text="This action is no longer supported."
            )

    def _confirm_played(
        self,
        callback_id: str,
        chat_id: int,
        message_id: int | None,
        value: str,
    ) -> None:
        song_id = self._parse_id(value)
        if song_id is None:
            self.client.answer_callback_query(callback_id, text="Invalid action.")
            self._replace_message(
                chat_id, message_id, "That confirmation is invalid. Use /played again."
            )
            return

        with self.database.session_scope() as session:
            result = RecommendationService(session, now_fn=self.now).complete_current(
                expected_song_id=song_id
            )
            text = self._complete_text(result)

        self.client.answer_callback_query(
            callback_id, text="Recorded." if result.recorded else "Not recorded."
        )
        self._replace_message(chat_id, message_id, text)

    def _confirm_delete(
        self,
        callback_id: str,
        chat_id: int,
        message_id: int | None,
        value: str,
    ) -> None:
        song_id = self._parse_id(value)
        if song_id is None:
            self.client.answer_callback_query(callback_id, text="Invalid action.")
            self._replace_message(
                chat_id, message_id, "That confirmation is invalid. Use /delete ID again."
            )
            return

        with self.database.session_scope() as session:
            repertoire = RepertoireService(session, now_fn=self.now)
            try:
                song = repertoire.get_song(song_id)
                title = _describe(song)
                repertoire.delete_song(song_id)
            except SongNotFoundError:
                text = f"I couldn't find a piece with ID {song_id}. It may already be deleted."
                deleted = False
            else:
                text = f"Deleted {title} and its play history."
                deleted = True

        self.client.answer_callback_query(callback_id, text="Deleted." if deleted else "Not found.")
        self._replace_message(chat_id, message_id, text)

    def _confirm_toggle(
        self,
        callback_id: str,
        chat_id: int,
        message_id: int | None,
        value: str,
        *,
        action: str,
    ) -> None:
        song_id = self._parse_id(value)
        if song_id is None:
            self.client.answer_callback_query(callback_id, text="Invalid action.")
            self._replace_message(
                chat_id, message_id, "That action is invalid. Use /list and try again."
            )
            return

        with self.database.session_scope() as session:
            repertoire = RepertoireService(session, now_fn=self.now)
            try:
                if action == "archive":
                    song = repertoire.archive_song(song_id)
                else:
                    song = repertoire.restore_song(song_id)
            except SongNotFoundError:
                text = f"I couldn't find a piece with ID {song_id}. It may be deleted."
                changed = False
            else:
                if action == "archive":
                    text = (
                        f"Archived {_describe(song)}. Play history is kept; "
                        f"/restore {song.id} brings it back."
                    )
                else:
                    text = f"Restored {_describe(song)}. It can be recommended again."
                changed = True

        if not changed:
            answer = "Not found."
        elif action == "archive":
            answer = "Archived."
        else:
            answer = "Restored."
        self.client.answer_callback_query(callback_id, text=answer)
        self._replace_message(chat_id, message_id, text)

    def _replace_message(self, chat_id: int, message_id: int | None, text: str) -> None:
        text = _fit(text)
        if not isinstance(message_id, int):
            self.client.send_message(chat_id, text)
            return
        try:
            self.client.edit_message_text(
                chat_id,
                message_id,
                text,
                reply_markup={"inline_keyboard": []},
            )
        except TelegramAPIError:
            # The message may be too old to edit; send a fresh reply instead.
            self.client.send_message(chat_id, text)

    # -- commands -----------------------------------------------------------
    def _cmd_start(self, chat_id: int, args: str) -> BotReply:
        return BotReply(
            "Hi! I'm your piano practice assistant.\n\n"
            "I keep a balanced rotation of your repertoire so every piece gets "
            "practiced before anything repeats.\n\n"
            "Quick start:\n"
            "/next - get today's piece\n"
            "/played - record it after you practice\n"
            "/skip - skip it for now\n"
            "/add Title | Composer - add a piece\n"
            "/help - all commands"
        )

    def _cmd_help(self, chat_id: int, args: str) -> BotReply:
        return BotReply(_HELP_TEXT)

    def _cmd_next(self, chat_id: int, args: str) -> BotReply:
        with self.database.session_scope() as session:
            result = RecommendationService(session, now_fn=self.now).get_or_recommend()
            text = self._recommendation_text(result)
        return BotReply(text)

    def _cmd_played(self, chat_id: int, args: str) -> BotReply:
        with self.database.session_scope() as session:
            result = RecommendationService(session, now_fn=self.now).get_or_recommend()
            if result.song is None:
                return BotReply(self._recommendation_text(result))
            song = result.song
            text = f"Did you play {_describe(song)}?\n\nI only record a play after you confirm."
            keyboard = {
                "inline_keyboard": [
                    [
                        {
                            "text": "Yes, I played it",
                            "callback_data": f"played:{song.id}",
                        },
                        {"text": "Cancel", "callback_data": "cancel"},
                    ]
                ]
            }
        return BotReply(text, keyboard)

    def _cmd_skip(self, chat_id: int, args: str) -> BotReply:
        with self.database.session_scope() as session:
            result = RecommendationService(session, now_fn=self.now).skip_current()

            if not result.had_current:
                if result.recommendation and result.recommendation.song:
                    return BotReply(
                        self._recommendation_text(
                            result.recommendation,
                            intro="There was no current suggestion, so here's one:",
                        )
                    )
                return BotReply("There's nothing to skip right now.")

            skipped = _describe(result.skipped_song)
            if result.recommendation and result.recommendation.song:
                text = self._recommendation_text(result.recommendation, intro=f"Skipped {skipped}.")
                if result.same_song:
                    text += "\n\nThat's the only pending piece, so it comes back up."
                return BotReply(text)

        return BotReply(f"Skipped {skipped}. There are no active pieces left.")

    def _cmd_add(self, chat_id: int, args: str) -> BotReply:
        args = args.strip()
        if not args:
            return BotReply(
                "Usage: /add Title | Composer\n"
                "Example: /add Clair de Lune | Claude Debussy\n\n"
                "The composer is optional."
            )

        title, separator, composer = args.partition("|")
        try:
            with self.database.session_scope() as session:
                song = RepertoireService(session, now_fn=self.now).create_song(
                    title=title.strip(),
                    composer=composer.strip() if separator and composer.strip() else None,
                )
                text = f"Added {_describe(song)} (ID {song.id}). It will join the current rotation."
        except SongValidationError as exc:
            return BotReply(f"Couldn't add that piece: {exc}")
        return BotReply(text)

    def _cmd_list(self, chat_id: int, args: str) -> BotReply:
        status = args.strip().lower() or "active"
        if status not in {"active", "archived", "all"}:
            return BotReply(
                "Usage: /list [active|archived|all]\n"
                "Use /list all to see active and archived pieces together."
            )

        with self.database.session_scope() as session:
            songs = RepertoireService(session, now_fn=self.now).list_songs(status=status)
            if not songs:
                if status == "all":
                    return BotReply("No pieces yet. Add one with /add Title | Composer.")
                return BotReply(f"No {status} pieces.")
            if status == "all":
                active = sum(1 for song in songs if not song.is_archived)
                lines = [
                    f"All pieces ({len(songs)}): {active} active, {len(songs) - active} archived"
                ]
            else:
                lines = [f"{status.title()} pieces ({len(songs)}):"]
            for song in songs:
                line = f"[{song.id}] {song.title}"
                if song.composer:
                    line += f" — {song.composer}"
                line += f" · {_plays_label(song)}"
                if song.is_archived:
                    line += " · archived"
                lines.append(line)
            lines.append("")
            lines.append("/show ID for details · /edit ID field value · /delete ID to remove")
        return BotReply("\n".join(lines))

    def _cmd_show(self, chat_id: int, args: str) -> BotReply:
        song_id = self._parse_id(args)
        if song_id is None:
            return BotReply("Usage: /show ID\nUse /list to see the IDs.")

        with self.database.session_scope() as session:
            repertoire = RepertoireService(session, now_fn=self.now)
            try:
                song = repertoire.get_song(song_id)
            except SongNotFoundError:
                return BotReply(f"I couldn't find a piece with ID {song_id}.")

            cycle = repertoire.cycle_status(song_id)
            recent = HistoryService(session).list(song_id=song_id, limit=5)

            lines = [f"[{song.id}] {song.title}"]
            lines.append(f"Composer: {song.composer or '—'}")
            if song.notes:
                lines.append(f"Notes: {song.notes}")
            lines.append(f"Status: {'archived' if song.is_archived else 'active'}")
            lines.append(f"Added: {_stamp(song.added_at, with_time=False)}")
            lines.append(f"Plays: {_plays_label(song)}")
            lines.append(_cycle_label(cycle))
            if recent:
                lines.append("")
                lines.append("Recent plays:")
                for record in recent:
                    lines.append(f"  {_stamp(record.played_at)}")

            toggle = (
                {"text": "Restore", "callback_data": f"restore:{song.id}"}
                if song.is_archived
                else {"text": "Archive", "callback_data": f"archive:{song.id}"}
            )
            keyboard = {
                "inline_keyboard": [
                    [toggle, {"text": "Delete", "callback_data": f"delete:{song.id}"}]
                ]
            }
        return BotReply("\n".join(lines), keyboard)

    def _cmd_edit(self, chat_id: int, args: str) -> BotReply:
        parts = args.strip().split(None, 2)
        if not parts:
            return BotReply(_EDIT_USAGE)
        song_id = self._parse_id(parts[0])
        if song_id is None:
            return BotReply(_EDIT_USAGE)

        with self.database.session_scope() as session:
            repertoire = RepertoireService(session, now_fn=self.now)
            try:
                song = repertoire.get_song(song_id)
            except SongNotFoundError:
                return BotReply(f"I couldn't find a piece with ID {song_id}.")

            if len(parts) == 1:
                return BotReply(
                    f"Editing [{song.id}] {song.title}\n"
                    f"Composer: {song.composer or '—'}\n"
                    f"Notes: {song.notes or '—'}\n\n" + _EDIT_USAGE
                )

            field = parts[1].lower()
            value = parts[2].strip() if len(parts) > 2 else ""
            if field in {"name", "title"}:
                field = "title"
            elif field in {"composer", "notes"}:
                pass
            else:
                return BotReply(f"Unknown field '{parts[1]}'.\n\n" + _EDIT_USAGE)

            if field == "title":
                if value in _CLEAR_VALUES:
                    return BotReply("A title can't be empty.\n\n" + _EDIT_USAGE)
                changes: dict[str, str | None] = {"title": value}
            else:
                changes = {field: None if value in _CLEAR_VALUES else value}

            try:
                updated = repertoire.update_song(song_id, **changes)
            except SongValidationError as exc:
                return BotReply(f"Couldn't update that piece: {exc}")

            text = (
                f"Updated [{updated.id}] {updated.title}\n"
                f"Composer: {updated.composer or '—'}\n"
                f"Notes: {updated.notes or '—'}"
            )
        return BotReply(text)

    def _cmd_archive(self, chat_id: int, args: str) -> BotReply:
        song_id = self._parse_id(args)
        if song_id is None:
            return BotReply("Usage: /archive ID\nUse /list to see the IDs.")
        try:
            with self.database.session_scope() as session:
                song = RepertoireService(session, now_fn=self.now).archive_song(song_id)
                text = (
                    f"Archived {_describe(song)}. It won't be recommended until you "
                    "/restore it; play history is kept."
                )
        except SongNotFoundError:
            return BotReply(f"I couldn't find a piece with ID {song_id}.")
        return BotReply(text)

    def _cmd_restore(self, chat_id: int, args: str) -> BotReply:
        song_id = self._parse_id(args)
        if song_id is None:
            return BotReply("Usage: /restore ID\nUse /list archived to see the IDs.")
        try:
            with self.database.session_scope() as session:
                song = RepertoireService(session, now_fn=self.now).restore_song(song_id)
                text = f"Restored {_describe(song)}. It can be recommended again."
        except SongNotFoundError:
            return BotReply(f"I couldn't find a piece with ID {song_id}.")
        return BotReply(text)

    def _cmd_delete(self, chat_id: int, args: str) -> BotReply:
        song_id = self._parse_id(args)
        if song_id is None:
            return BotReply(
                "Usage: /delete ID\nUse /list to see the IDs. Consider /archive instead."
            )
        try:
            with self.database.session_scope() as session:
                song = RepertoireService(session).get_song(song_id)
                text = (
                    f"Permanently delete {_describe(song)} (ID {song.id}) and its "
                    "play history?\n\nThis cannot be undone. Consider /archive instead."
                )
                keyboard = {
                    "inline_keyboard": [
                        [
                            {
                                "text": "Delete permanently",
                                "callback_data": f"delete:{song.id}",
                            },
                            {"text": "Cancel", "callback_data": "cancel"},
                        ]
                    ]
                }
        except SongNotFoundError:
            return BotReply(f"I couldn't find a piece with ID {song_id}.")
        return BotReply(text, keyboard)

    def _cmd_history(self, chat_id: int, args: str) -> BotReply:
        limit = 10
        if args.strip():
            try:
                limit = max(1, min(50, int(args.split()[0])))
            except ValueError:
                return BotReply("Usage: /history [1-50]")

        with self.database.session_scope() as session:
            records = HistoryService(session).list(limit=limit)
            if not records:
                return BotReply("No plays recorded yet. Use /next and /played.")
            lines = [f"Recent plays ({len(records)}):"]
            for record in records:
                title = record.song.title if record.song is not None else "(deleted piece)"
                composer = (
                    f" — {record.song.composer}"
                    if record.song is not None and record.song.composer
                    else ""
                )
                lines.append(
                    f"{record.played_at.strftime('%Y-%m-%d %H:%M UTC')} — {title}{composer}"
                )
        return BotReply("\n".join(lines))

    def _cmd_stats(self, chat_id: int, args: str) -> BotReply:
        with self.database.session_scope() as session:
            stats = StatisticsService(session, now_fn=self.now).get()
            lines = [
                f"Repertoire: {stats.active_songs} active, {stats.archived_songs} archived",
                f"Plays: {stats.total_plays} total, {stats.plays_last_7_days} in the last 7 days",
            ]
            if stats.current_cycle is not None:
                cycle = stats.current_cycle
                lines.append(
                    f"Cycle {cycle.number}: {cycle.completed}/{cycle.total} played, "
                    f"{cycle.pending} pending"
                )
            else:
                lines.append("Cycle: not started")
            if stats.current_recommendation is not None:
                lines.append(f"Current: {_describe(stats.current_recommendation)}")
        return BotReply("\n".join(lines))

    def _cmd_whoami(self, chat_id: int, args: str) -> BotReply:
        return BotReply(f"Your chat ID is {chat_id}.\nIt is on the allowed list.")

    # -- formatting helpers -------------------------------------------------
    def _recommendation_text(
        self,
        result: RecommendationResult | None,
        *,
        intro: str | None = None,
    ) -> str:
        lines: list[str] = []
        if intro:
            lines.append(intro)

        if result is None or result.song is None:
            if result is not None and result.reason == REASON_NO_ACTIVE_SONGS:
                lines.append(
                    "Your repertoire is empty.\n\n"
                    "Add your first piece with:\n/add Clair de Lune | Claude Debussy"
                )
            else:
                lines.append("I couldn't find a pending piece right now.")
            return "\n\n".join(lines)

        lines.append(f"Next up: {_describe(result.song)}")
        if result.cycle is not None:
            lines.append(
                f"Cycle {result.cycle.number}: "
                f"{result.completed_in_cycle}/{result.total_in_cycle} played, "
                f"{result.pending_in_cycle} pending."
            )
        if result.reason == REASON_NEW_CYCLE:
            lines.append("A new rotation cycle has started.")
        elif result.reason == REASON_ALL_SKIPPED_RESET:
            lines.append("You had skipped every pending piece, so I reset the skip list.")
        elif result.already_current:
            lines.append("This is still your current piece.")
        return "\n".join(lines)

    def _complete_text(self, result: CompleteResult) -> str:
        if not result.recorded:
            messages = {
                COMPLETE_STALE: (
                    "That suggestion is no longer current. Ask /next for the latest piece."
                ),
                COMPLETE_NO_CURRENT: "There's no current suggestion. Ask /next.",
                COMPLETE_SONG_UNAVAILABLE: "That piece is no longer active. Ask /next.",
                COMPLETE_ALREADY_PLAYED: "That piece was already recorded in this cycle.",
            }
            return messages.get(result.reason, "Nothing was recorded.")

        lines = [f"Recorded: {_describe(result.played_song)}."]
        next_result = result.next
        if next_result is not None:
            if next_result.cycle_completed:
                lines.append("That completed the rotation cycle.")
            if next_result.song is not None:
                lines.append(f"Next up: {_describe(next_result.song)}")
                if next_result.cycle is not None:
                    lines.append(
                        f"Cycle {next_result.cycle.number}: "
                        f"{next_result.completed_in_cycle}/"
                        f"{next_result.total_in_cycle} played."
                    )
            else:
                lines.append("There are no active pieces left. Add one with /add Title | Composer.")
        return "\n".join(lines)

    @staticmethod
    def _parse_id(value: str) -> int | None:
        try:
            song_id = int(value.strip().split()[0])
        except (AttributeError, ValueError, IndexError):
            return None
        return song_id if song_id > 0 else None

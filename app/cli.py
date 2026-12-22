"""Command-line management interface.

Usage examples:
    piano list
    piano add "Clair de Lune" --composer "Claude Debussy"
    piano next
    piano played
    piano skip
    piano history --limit 20
    piano stats
    piano bot
    piano telegram-id
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from app.core.config import get_settings
from app.core.database import Database
from app.services.history import HistoryService
from app.services.recommendations import RecommendationService
from app.services.repertoire import RepertoireService, SongNotFoundError, SongValidationError
from app.services.statistics import StatisticsService


def _format_song(song) -> str:
    status = "archived" if song.is_archived else "active"
    return (
        f"[{song.id}] {song.title}"
        f"{' by ' + song.composer if song.composer else ''} "
        f"({status}, plays: {song.total_plays})"
    )


def _describe(song) -> str:
    return f"{song.title} by {song.composer}" if song.composer else song.title


def _open_database() -> Database:
    database = Database(get_settings().database_url)
    database.create_all()
    return database


def cmd_list(args: argparse.Namespace) -> int:
    database = _open_database()
    try:
        with database.session_scope() as session:
            status = "archived" if args.archived else "all"
            songs = RepertoireService(session).list_songs(status=status)
            if not songs:
                print("No songs found.")
                return 0
            for song in songs:
                print(_format_song(song))
    finally:
        database.dispose()
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    database = _open_database()
    try:
        with database.session_scope() as session:
            song = RepertoireService(session).get_song(args.song_id)
            stats = StatisticsService(session).get()
            print(_format_song(song))
            print(f"Added: {song.added_at.isoformat()}")
            print(
                f"Last played: {song.last_played_at.isoformat() if song.last_played_at else 'Never'}"
            )
            if stats.current_recommendation and stats.current_recommendation.id == song.id:
                print("Current recommendation: yes")
            if song.notes:
                print("\nNotes:")
                print(song.notes)
            history = HistoryService(session).list(song_id=song.id, limit=20)
            print(f"\nRecent history ({len(history)}):")
            for record in history:
                print(f"  {record.played_at.isoformat()}  cycle={record.cycle_number}")
    finally:
        database.dispose()
    return 0


def cmd_add(args: argparse.Namespace) -> int:
    database = _open_database()
    try:
        with database.session_scope() as session:
            song = RepertoireService(session).create_song(
                title=args.title, composer=args.composer, notes=args.notes
            )
            print(f"Added {_format_song(song)}")
    finally:
        database.dispose()
    return 0


def cmd_edit(args: argparse.Namespace) -> int:
    updates: dict[str, str] = {}
    if hasattr(args, "title"):
        updates["title"] = args.title
    if getattr(args, "clear_composer", False):
        updates["composer"] = ""
    elif hasattr(args, "composer"):
        updates["composer"] = args.composer
    if getattr(args, "clear_notes", False):
        updates["notes"] = ""
    elif hasattr(args, "notes"):
        updates["notes"] = args.notes
    if not updates:
        print(
            "Nothing to update. Use --title, --composer, --notes, --clear-composer or --clear-notes."
        )
        return 2

    database = _open_database()
    try:
        with database.session_scope() as session:
            song = RepertoireService(session).update_song(args.song_id, **updates)
            print(f"Updated {_format_song(song)}")
    finally:
        database.dispose()
    return 0


def cmd_archive(args: argparse.Namespace) -> int:
    database = _open_database()
    try:
        with database.session_scope() as session:
            song = RepertoireService(session).archive_song(args.song_id)
            print(f"Archived {_format_song(song)}")
    finally:
        database.dispose()
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    database = _open_database()
    try:
        with database.session_scope() as session:
            song = RepertoireService(session).restore_song(args.song_id)
            print(f"Restored {_format_song(song)}")
    finally:
        database.dispose()
    return 0


def cmd_delete(args: argparse.Namespace) -> int:
    if not args.yes:
        print("Refusing to delete without --yes. Consider archiving instead.", file=sys.stderr)
        return 2
    database = _open_database()
    try:
        with database.session_scope() as session:
            song = RepertoireService(session).get_song(args.song_id)
            print(f"Deleting {_format_song(song)} and its play history.")
            RepertoireService(session).delete_song(args.song_id)
    finally:
        database.dispose()
    return 0


def cmd_next(args: argparse.Namespace) -> int:
    database = _open_database()
    try:
        with database.session_scope() as session:
            result = RecommendationService(session).get_or_recommend()
            if result.song is None:
                print("No active songs. Add a song first.")
                return 1
            print(f"Suggested: {_describe(result.song)}")
            print(
                f"Cycle {result.cycle.number if result.cycle else '?'}: "
                f"{result.completed_in_cycle}/{result.total_in_cycle} complete"
            )
    finally:
        database.dispose()
    return 0


def cmd_played(args: argparse.Namespace) -> int:
    database = _open_database()
    try:
        with database.session_scope() as session:
            service = RecommendationService(session)
            result = service.complete_current()
            if not result.recorded:
                print(f"Nothing recorded: {result.reason}.")
                current = service.get_or_recommend()
                if current.song is not None:
                    print(f"Current suggestion: {_describe(current.song)}")
                return 1
            print(f"Recorded: {_describe(result.played_song)}")
            if result.next and result.next.song:
                print(f"Next: {_describe(result.next.song)}")
            else:
                print("No active pieces remain.")
    finally:
        database.dispose()
    return 0


def cmd_skip(args: argparse.Namespace) -> int:
    database = _open_database()
    try:
        with database.session_scope() as session:
            result = RecommendationService(session).skip_current()
            if result.recommendation and result.recommendation.song:
                print(f"Next: {_describe(result.recommendation.song)}")
            else:
                print("No active songs to recommend.")
                return 1
    finally:
        database.dispose()
    return 0


def cmd_history(args: argparse.Namespace) -> int:
    database = _open_database()
    try:
        with database.session_scope() as session:
            records = HistoryService(session).list(song_id=args.song_id, limit=args.limit)
            if not records:
                print("No play history.")
                return 0
            for record in records:
                title = record.song.title if record.song else "(deleted)"
                composer = (
                    f" by {record.song.composer}" if record.song and record.song.composer else ""
                )
                print(
                    f"{record.played_at.isoformat()}  {title}{composer}  "
                    f"cycle={record.cycle_number}"
                )
    finally:
        database.dispose()
    return 0


def cmd_stats(args: argparse.Namespace) -> int:
    database = _open_database()
    try:
        with database.session_scope() as session:
            stats = StatisticsService(session).get()
            print(
                f"Songs: {stats.total_songs} total, {stats.active_songs} active, {stats.archived_songs} archived"
            )
            print(f"Plays: {stats.total_plays} total, {stats.plays_last_7_days} in the last 7 days")
            if stats.current_cycle:
                cycle = stats.current_cycle
                print(
                    f"Cycle {cycle.number}: {cycle.completed}/{cycle.total} complete, {cycle.pending} pending"
                )
            else:
                print("Cycle: not started")
            if stats.current_recommendation:
                print(f"Current recommendation: {_describe(stats.current_recommendation)}")
            if stats.most_played:
                print("Most played:")
                for song in stats.most_played:
                    print(f"  {_format_song(song)}")
    finally:
        database.dispose()
    return 0


def cmd_bot(args: argparse.Namespace) -> int:
    from app.telegram.runner import run_bot

    return run_bot(get_settings(), once=args.once)


def cmd_telegram_id(args: argparse.Namespace) -> int:
    from app.telegram.client import TelegramClient, TelegramError
    from app.telegram.setup import discover_chats

    settings = get_settings()
    token = settings.telegram_bot_token.strip()
    if not token:
        print(
            "TELEGRAM_BOT_TOKEN is not set. Create a bot with @BotFather and add "
            "the token to .env.",
            file=sys.stderr,
        )
        return 2

    client = TelegramClient(token, poll_timeout=0)
    try:
        me = client.get_me()
        username = me.get("username")
        label = f"@{username}" if username else "your bot"
        print(f"Bot: {label}")
        chats = discover_chats(client)
        if not chats:
            print(
                f"No pending messages. Open {label} in Telegram, send /start, then run this again."
            )
            return 0
        print("Chats with pending messages:")
        for chat in chats:
            print(f"  {chat.chat_id}  {chat.label}")
        print("\nAdd the ID to TELEGRAM_ALLOWED_CHAT_IDS in .env, then restart piano-telegram.")
    except TelegramError as exc:
        print(f"Telegram error: {exc}", file=sys.stderr)
        return 1
    finally:
        client.close()
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    uvicorn.run("app.main:app", host=args.host, port=args.port, reload=args.reload)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="piano",
        description="Manage the Piano Practice Assistant repertoire and rotation.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    list_parser = subparsers.add_parser("list", help="List songs")
    list_parser.add_argument("--archived", action="store_true", help="Only archived songs")
    list_parser.set_defaults(func=cmd_list)

    show_parser = subparsers.add_parser("show", help="Show a song and its history")
    show_parser.add_argument("song_id", type=int)
    show_parser.set_defaults(func=cmd_show)

    add_parser = subparsers.add_parser("add", help="Add a song")
    add_parser.add_argument("title")
    add_parser.add_argument("--composer")
    add_parser.add_argument("--notes")
    add_parser.set_defaults(func=cmd_add)

    edit_parser = subparsers.add_parser("edit", help="Edit a song")
    edit_parser.add_argument("song_id", type=int)
    edit_parser.add_argument("--title", default=argparse.SUPPRESS)
    edit_parser.add_argument("--composer", default=argparse.SUPPRESS)
    edit_parser.add_argument("--notes", default=argparse.SUPPRESS)
    edit_parser.add_argument("--clear-composer", action="store_true")
    edit_parser.add_argument("--clear-notes", action="store_true")
    edit_parser.set_defaults(func=cmd_edit)

    archive_parser = subparsers.add_parser("archive", help="Archive a song")
    archive_parser.add_argument("song_id", type=int)
    archive_parser.set_defaults(func=cmd_archive)

    restore_parser = subparsers.add_parser("restore", help="Restore an archived song")
    restore_parser.add_argument("song_id", type=int)
    restore_parser.set_defaults(func=cmd_restore)

    delete_parser = subparsers.add_parser("delete", help="Permanently delete a song")
    delete_parser.add_argument("song_id", type=int)
    delete_parser.add_argument("--yes", action="store_true", help="Confirm permanent deletion")
    delete_parser.set_defaults(func=cmd_delete)

    next_parser = subparsers.add_parser("next", help="Show the current/next recommendation")
    next_parser.set_defaults(func=cmd_next)

    played_parser = subparsers.add_parser(
        "played", help="Confirm the current recommendation was played"
    )
    played_parser.set_defaults(func=cmd_played)

    skip_parser = subparsers.add_parser("skip", help="Skip the current recommendation")
    skip_parser.set_defaults(func=cmd_skip)

    history_parser = subparsers.add_parser("history", help="Show play history")
    history_parser.add_argument("--song-id", type=int)
    history_parser.add_argument("--limit", type=int, default=50)
    history_parser.set_defaults(func=cmd_history)

    stats_parser = subparsers.add_parser("stats", help="Show repertoire statistics")
    stats_parser.set_defaults(func=cmd_stats)

    serve_parser = subparsers.add_parser("serve", help="Run the local development server")
    serve_parser.add_argument("--host", default="127.0.0.1")
    serve_parser.add_argument("--port", type=int, default=8000)
    serve_parser.add_argument("--reload", action="store_true")
    serve_parser.set_defaults(func=cmd_serve)

    bot_parser = subparsers.add_parser("bot", help="Run the Telegram bot (long polling)")
    bot_parser.add_argument("--once", action="store_true", help="Process one update batch and exit")
    bot_parser.set_defaults(func=cmd_bot)

    telegram_id_parser = subparsers.add_parser(
        "telegram-id", help="Show pending Telegram chats for allowlist setup"
    )
    telegram_id_parser.set_defaults(func=cmd_telegram_id)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except SongNotFoundError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except SongValidationError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())

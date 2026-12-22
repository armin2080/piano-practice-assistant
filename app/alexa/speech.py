"""Natural-language speech helpers for the Alexa skill."""

from __future__ import annotations

from app.models import Song


def describe_song(song: Song) -> str:
    if song.composer:
        return f"{song.title} by {song.composer}"
    return song.title


EMPTY_REPERTOIRE = (
    "Your repertoire is empty. Add a piece using the management page, then ask me again."
)

REPROMPT = "Say 'I played it' when you're done, or 'skip this song' for another piece."

HELP_TEXT = (
    "You can ask what to practise, say 'I played it' after you finish, "
    "or say 'skip this song' for another piece. What would you like to do?"
)

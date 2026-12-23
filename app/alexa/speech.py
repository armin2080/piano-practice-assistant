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

REPROMPT = "Say done when you've played it, skip for another piece, or stop to quit."

HELP_TEXT = (
    "I'll name a piece from your repertoire. Say done or okay once you've played "
    "it and I'll record the play and end the session. Say skip for a different "
    "piece, or say forget it to quit."
)

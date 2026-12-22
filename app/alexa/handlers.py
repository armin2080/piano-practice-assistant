"""Alexa intent handlers.

All recommendation decisions are delegated to the database-backed service
layer. Handlers only turn those decisions into natural speech.
"""

from __future__ import annotations

import logging
from typing import Any

from ask_sdk_core.dispatch_components import AbstractExceptionHandler, AbstractRequestHandler
from ask_sdk_core.handler_input import HandlerInput
from ask_sdk_core.utils import is_intent_name, is_request_type
from ask_sdk_model import Response
from ask_sdk_model.ui import PlainTextOutputSpeech, Reprompt

from app.alexa.context import AlexaRequestContext
from app.alexa.speech import (
    EMPTY_REPERTOIRE,
    HELP_TEXT,
    REPROMPT,
    describe_song,
)
from app.services.recommendations import RecommendationService

logger = logging.getLogger(__name__)


def _context(handler_input: HandlerInput) -> AlexaRequestContext:
    context = handler_input.context
    if not isinstance(context, AlexaRequestContext):
        raise RuntimeError("Alexa handler invoked without an application context")
    return context


def _recommendations(handler_input: HandlerInput) -> RecommendationService:
    context = _context(handler_input)
    return RecommendationService(context.session, now_fn=context.now_fn)


def _respond(
    handler_input: HandlerInput,
    text: str,
    *,
    reprompt: str | None = REPROMPT,
    end_session: bool = False,
) -> Response:
    builder = handler_input.response_builder
    builder.response.output_speech = PlainTextOutputSpeech(text=text)
    if reprompt:
        builder.response.reprompt = Reprompt(output_speech=PlainTextOutputSpeech(text=reprompt))
    builder.set_should_end_session(end_session)
    return builder.response


def _empty_repertoire(handler_input: HandlerInput) -> Response:
    return _respond(handler_input, EMPTY_REPERTOIRE, reprompt=None, end_session=True)


class LaunchRequestHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_request_type("LaunchRequest")(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        result = _recommendations(handler_input).get_or_recommend()
        if result.song is None:
            return _empty_repertoire(handler_input)

        description = describe_song(result.song)
        if result.already_current:
            speech = f"Welcome back. Your piece is {description}."
        else:
            prefix = ""
            if result.cycle_completed:
                prefix = "That completes your last rotation, so I've started a new one. "
            speech = (
                f"{prefix}Today's piece is {description}. "
                "Say okay when you've played it, or skip for another."
            )
        return _respond(handler_input, speech)


class GetRecommendationIntentHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_intent_name("GetRecommendationIntent")(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        result = _recommendations(handler_input).get_or_recommend()
        if result.song is None:
            return _empty_repertoire(handler_input)

        description = describe_song(result.song)
        if result.cycle_completed:
            speech = (
                "That completes your current rotation. Starting a new cycle. "
                f"Your piece is {description}."
            )
        elif result.already_current:
            speech = f"Your piece is still {description}."
        elif result.all_skipped_reset:
            speech = (
                "You've skipped all the remaining pieces in this rotation. "
                f"Let's try {description}."
            )
        else:
            speech = f"Your piece is {description}."
        return _respond(handler_input, speech)


class CompleteSongIntentHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_intent_name("CompleteSongIntent")(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        service = _recommendations(handler_input)
        result = service.complete_current()

        if result.recorded and result.played_song is not None:
            played = describe_song(result.played_song)
            next_result = result.next
            if next_result is not None and next_result.song is not None:
                next_description = describe_song(next_result.song)
                if next_result.cycle_completed:
                    speech = (
                        f"I've recorded {played}. That completes the rotation, so I've "
                        f"started a new one. Next up is {next_description}. "
                        "Say okay when you've played it, or skip for another."
                    )
                else:
                    speech = (
                        f"I've recorded {played}. Next up is {next_description}. "
                        "Say okay when you've played it, or skip for another."
                    )
                return _respond(handler_input, speech)
            speech = f"I've recorded {played}. That was the last piece in your repertoire."
            return _respond(handler_input, speech, reprompt=None, end_session=True)

        # Nothing was recorded. Explain briefly and offer a fresh suggestion.
        next_result = service.get_or_recommend()
        if result.reason == "already_played":
            lead = "That piece was already recorded for this rotation."
        elif result.reason == "song_unavailable":
            lead = "The piece I recommended is no longer active."
        elif result.reason == "stale_recommendation":
            lead = "I lost track of the current recommendation."
        else:
            lead = "I don't have a current recommendation to record."

        if next_result.song is not None:
            speech = f"{lead} Your piece is {describe_song(next_result.song)}."
            return _respond(handler_input, speech)
        speech = f"{lead} {EMPTY_REPERTOIRE}"
        return _respond(handler_input, speech, reprompt=None, end_session=True)


class SkipSongIntentHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_intent_name("SkipSongIntent")(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        result = _recommendations(handler_input).skip_current()
        recommendation = result.recommendation
        if recommendation is None or recommendation.song is None:
            return _empty_repertoire(handler_input)

        description = describe_song(recommendation.song)
        skipped = (
            describe_song(result.skipped_song)
            if result.had_current and result.skipped_song is not None
            else None
        )
        if not result.had_current:
            speech = f"I hadn't suggested anything yet. Your piece is {description}."
        elif result.same_song and recommendation.all_skipped_reset:
            if recommendation.pending_in_cycle <= 1:
                speech = f"{description} is the only active piece available, so let's stay with it."
            else:
                speech = (
                    "You've skipped all the remaining pieces in this rotation. "
                    f"Let's try {description} again."
                )
        elif result.same_song:
            speech = f"{description} is the only active piece available, so let's stay with it."
        elif recommendation.all_skipped_reset:
            speech = (
                "You've skipped all the remaining pieces in this rotation. "
                f"Let's try {description} again."
            )
        else:
            lead = f"Skipped {skipped}." if skipped else "Skipped."
            speech = f"{lead} Next up is {description}. Say okay when you've played it."
        return _respond(handler_input, speech)


class HelpIntentHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_intent_name("AMAZON.HelpIntent")(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        return _respond(handler_input, HELP_TEXT)


class StopIntentHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return (
            is_intent_name("AMAZON.StopIntent")(handler_input)
            or is_intent_name("AMAZON.CancelIntent")(handler_input)
            or is_intent_name("AMAZON.NavigateHomeIntent")(handler_input)
        )

    def handle(self, handler_input: HandlerInput) -> Response:
        return _respond(
            handler_input,
            "Goodbye. Happy practising.",
            reprompt=None,
            end_session=True,
        )


class FallbackIntentHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_intent_name("AMAZON.FallbackIntent")(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        speech = f"Sorry, I didn't catch that. {HELP_TEXT}"
        return _respond(handler_input, speech)


class SessionEndedRequestHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_request_type("SessionEndedRequest")(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        # Recommendation state lives in the database, so ending a session
        # requires no cleanup or extra persistence.
        return handler_input.response_builder.set_should_end_session(True).response


class PianoExceptionHandler(AbstractExceptionHandler):
    def can_handle(self, handler_input: HandlerInput, exception: Exception) -> bool:
        return True

    def handle(self, handler_input: HandlerInput, exception: Exception) -> Response:
        logger.error("Unhandled Alexa exception: %s", exception, exc_info=True)
        return _respond(
            handler_input,
            "Sorry, I had trouble with that request. Please try again in a moment.",
            reprompt=None,
            end_session=True,
        )


def all_request_handlers() -> list[AbstractRequestHandler]:
    return [
        LaunchRequestHandler(),
        GetRecommendationIntentHandler(),
        CompleteSongIntentHandler(),
        SkipSongIntentHandler(),
        HelpIntentHandler(),
        StopIntentHandler(),
        FallbackIntentHandler(),
        SessionEndedRequestHandler(),
    ]


def build_skill(settings: Any) -> Any:
    from ask_sdk_core.skill_builder import SkillBuilder

    builder = SkillBuilder()
    skill_ids = getattr(settings, "alexa_skill_ids", None) or (settings.alexa_skill_id,)
    # The SDK takes a single ID and raises AskSdkException for anything else. With
    # several allowed IDs that single-value check would reject valid skills, so we
    # leave it unset and rely on is_valid_skill_id, which compares the request
    # against the whole allowlist.
    builder.skill_id = skill_ids[0] if len(skill_ids) == 1 else None
    for handler in all_request_handlers():
        builder.add_request_handler(handler)
    builder.add_exception_handler(PianoExceptionHandler())
    return builder.create()

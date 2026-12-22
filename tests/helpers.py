"""Alexa request-envelope builders used by tests."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from tests.conftest import TEST_SKILL_ID


def alexa_event(
    request_type: str = "IntentRequest",
    intent_name: str | None = None,
    *,
    session_new: bool = True,
    skill_id: str = TEST_SKILL_ID,
    timestamp: datetime | None = None,
    request_id: str = "amzn1.echo-api.request.test",
) -> dict[str, Any]:
    moment = timestamp or datetime.now(UTC)
    request: dict[str, Any] = {
        "type": request_type,
        "requestId": request_id,
        "timestamp": moment.isoformat().replace("+00:00", "Z"),
        "locale": "en-GB",
    }
    if intent_name is not None:
        request["intent"] = {
            "name": intent_name,
            "confirmationStatus": "NONE",
        }
    return {
        "version": "1.0",
        "session": {
            "new": session_new,
            "sessionId": "amzn1.echo-api.session.test",
            "application": {"applicationId": skill_id},
            "attributes": {},
            "user": {"userId": "amzn1.ask.account.test"},
        },
        "context": {
            "System": {
                "application": {"applicationId": skill_id},
                "user": {"userId": "amzn1.ask.account.test"},
                "device": {
                    "deviceId": "amzn1.ask.device.test",
                    "supportedInterfaces": {},
                },
                "apiEndpoint": "https://api.amazonalexa.com",
                "apiAccessToken": "test-token",
            }
        },
        "request": request,
    }


def speech_text(response_json: dict[str, Any]) -> str:
    response = response_json.get("response") or {}
    speech = response.get("outputSpeech") or {}
    return speech.get("text") or speech.get("ssml") or ""


def reprompt_text(response_json: dict[str, Any]) -> str:
    response = response_json.get("response") or {}
    reprompt = response.get("reprompt") or {}
    speech = reprompt.get("outputSpeech") or {}
    return speech.get("text") or speech.get("ssml") or ""

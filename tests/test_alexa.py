"""Alexa webhook and conversational behavior tests."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from tests.conftest import TEST_SKILL_ID
from tests.helpers import alexa_event, reprompt_text, speech_text


def _post(client, intent: str, *, session_new: bool = True):
    return client.post(
        "/alexa",
        json=alexa_event("IntentRequest", intent, session_new=session_new),
    )


def test_launch_with_empty_repertoire(client):
    response = client.post("/alexa", json=alexa_event("LaunchRequest"))
    assert response.status_code == 200
    payload = response.json()
    assert "repertoire is empty" in speech_text(payload).lower()
    assert payload["response"]["shouldEndSession"] is True


def test_launch_recommends_with_composer(client, api_headers):
    client.post(
        "/api/v1/songs",
        headers=api_headers,
        json={"title": "Clair de Lune", "composer": "Debussy"},
    )
    response = client.post("/alexa", json=alexa_event("LaunchRequest"))
    payload = response.json()
    assert response.status_code == 200
    assert "Clair de Lune by Debussy" in speech_text(payload)
    assert reprompt_text(payload)
    assert payload["response"]["shouldEndSession"] is False
    assert payload["response"]["outputSpeech"]["type"] == "PlainText"


def test_get_recommendation_and_complete_song(client, api_headers):
    client.post(
        "/api/v1/songs",
        headers=api_headers,
        json={"title": "Clair de Lune", "composer": "Debussy"},
    )
    client.post(
        "/api/v1/songs",
        headers=api_headers,
        json={"title": "Moonlight Sonata", "composer": "Beethoven"},
    )

    launch = client.post("/alexa", json=alexa_event("LaunchRequest"))
    assert "Clair de Lune" in speech_text(launch.json())

    recommendation = _post(client, "GetRecommendationIntent")
    assert "your piece is still" in speech_text(recommendation.json()).lower()

    completed = _post(client, "CompleteSongIntent")
    payload = completed.json()
    assert "I've recorded Clair de Lune by Debussy" in speech_text(payload)
    assert "Moonlight Sonata by Beethoven" in speech_text(payload)
    assert payload["response"]["shouldEndSession"] is False

    history = client.get("/api/v1/history", headers=api_headers).json()
    assert history["total"] == 1
    assert history["items"][0]["song_title"] == "Clair de Lune"


def test_skip_song(client, api_headers):
    for title in ("A", "B", "C"):
        client.post("/api/v1/songs", headers=api_headers, json={"title": title})

    assert "A" in speech_text(client.post("/alexa", json=alexa_event("LaunchRequest")).json())
    skipped = _post(client, "SkipSongIntent", session_new=False)
    payload = skipped.json()
    assert "Skipped A" in speech_text(payload)
    assert "B" in speech_text(payload)
    assert client.get("/api/v1/history", headers=api_headers).json()["total"] == 0


def test_skip_single_active_song_explains(client, api_headers):
    client.post("/api/v1/songs", headers=api_headers, json={"title": "Only"})
    client.post("/alexa", json=alexa_event("LaunchRequest"))

    payload = _post(client, "SkipSongIntent", session_new=False).json()
    assert "only active piece" in speech_text(payload).lower()
    assert client.get("/api/v1/history", headers=api_headers).json()["total"] == 0


def test_complete_without_current_recommendation(client, api_headers):
    client.post(
        "/api/v1/songs",
        headers=api_headers,
        json={"title": "A", "composer": "Composer"},
    )
    payload = _post(client, "CompleteSongIntent").json()
    assert "don't have a current recommendation" in speech_text(payload).lower()
    assert "A by Composer" in speech_text(payload)
    assert client.get("/api/v1/history", headers=api_headers).json()["total"] == 0


def test_help_fallback_stop_cancel_and_navigate_home(client, api_headers):
    client.post("/api/v1/songs", headers=api_headers, json={"title": "A"})
    client.post("/alexa", json=alexa_event("LaunchRequest"))

    help_payload = _post(client, "AMAZON.HelpIntent", session_new=False).json()
    assert "say okay" in speech_text(help_payload).lower()
    assert help_payload["response"]["shouldEndSession"] is False

    fallback = _post(client, "AMAZON.FallbackIntent", session_new=False).json()
    assert "didn't catch that" in speech_text(fallback).lower()
    assert fallback["response"]["shouldEndSession"] is False

    for intent in ("AMAZON.StopIntent", "AMAZON.CancelIntent", "AMAZON.NavigateHomeIntent"):
        payload = _post(client, intent, session_new=False).json()
        assert "goodbye" in speech_text(payload).lower()
        assert payload["response"]["shouldEndSession"] is True


def test_session_ended_request_returns_empty_response(client):
    response = client.post("/alexa", json=alexa_event("SessionEndedRequest"))
    assert response.status_code == 200
    payload = response.json()
    assert payload["response"]["shouldEndSession"] is True
    assert "outputSpeech" not in payload["response"]


def test_state_survives_new_alexa_sessions(client, api_headers):
    client.post("/api/v1/songs", headers=api_headers, json={"title": "A"})
    client.post("/api/v1/songs", headers=api_headers, json={"title": "B"})

    first = client.post("/alexa", json=alexa_event("LaunchRequest", session_new=True))
    assert "A" in speech_text(first.json())

    # A new Alexa session must still complete the existing recommendation.
    completed = client.post(
        "/alexa",
        json=alexa_event("IntentRequest", "CompleteSongIntent", session_new=True),
    ).json()
    assert "I've recorded A" in speech_text(completed)
    assert "B" in speech_text(completed)

    # State is independent of Alexa's short-lived session.
    history = client.get("/api/v1/history", headers=api_headers).json()
    assert history["total"] == 1


def test_wrong_skill_id_is_rejected(client):
    event = alexa_event("LaunchRequest", skill_id="amzn1.ask.skill.someone-else")
    response = client.post("/alexa", json=event)
    assert response.status_code == 401


def test_malformed_requests_are_rejected(client):
    assert (
        client.post(
            "/alexa", content=b"not json", headers={"content-type": "application/json"}
        ).status_code
        == 400
    )
    assert client.post("/alexa", json={"version": "1.0"}).status_code == 401


def test_signature_verification_rejects_missing_headers(tmp_path):
    settings = Settings(
        _env_file=None,
        environment="test",
        database_url=f"sqlite:///{tmp_path / 'verify.db'}",
        log_level="WARNING",
        alexa_skill_id=TEST_SKILL_ID,
        alexa_verify_signature=True,
        management_password="test-password-123",
        api_key="test-api-key-123456",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        response = client.post("/alexa", json=alexa_event("LaunchRequest"))
    assert response.status_code == 401


def test_unknown_intent_gets_graceful_error(client):
    # The skill model routes unknown speech to FallbackIntent, but a manually
    # injected unknown intent should still fail gracefully rather than crash.
    response = _post(client, "UnknownCustomIntent")
    assert response.status_code == 200
    assert "trouble" in speech_text(response.json()).lower()


MODEL_PATH = Path(__file__).resolve().parents[1] / "deploy" / "alexa-interaction-model.json"


def _model_samples() -> dict[str, list[str]]:
    model = json.loads(MODEL_PATH.read_text())
    language_model = model["interactionModel"]["languageModel"]
    return {
        intent["name"]: [
            sample["text"] if isinstance(sample, dict) else sample
            for sample in intent.get("samples", [])
        ]
        for intent in language_model["intents"]
    }


def test_interaction_model_declares_the_required_intents():
    language_model = json.loads(MODEL_PATH.read_text())["interactionModel"]["languageModel"]
    assert language_model["invocationName"] == "piano practice"

    samples = _model_samples()
    custom = {name for name in samples if not name.startswith("AMAZON.")}
    assert custom == {
        "GetRecommendationIntent",
        "CompleteSongIntent",
        "SkipSongIntent",
    }
    for name in samples:
        if name.startswith("AMAZON."):
            assert samples[name] == [], f"{name} must not declare samples"


def test_interaction_model_accepts_one_word_affirmations_and_skips():
    samples = _model_samples()
    for phrase in ("okay", "ok", "done", "yes", "finished", "I played it"):
        assert phrase in samples["CompleteSongIntent"]
    for phrase in ("skip", "skip this song", "not this one"):
        assert phrase in samples["SkipSongIntent"]


def test_interaction_model_has_no_utterance_conflicts():
    samples = _model_samples()
    seen: dict[str, str] = {}
    for name, phrases in samples.items():
        for phrase in phrases:
            key = phrase.casefold()
            assert key not in seen, f"'{phrase}' is in both {seen[key]} and {name}"
            seen[key] = name

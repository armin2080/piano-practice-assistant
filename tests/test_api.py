"""HTTP API tests, including authentication boundaries."""

from __future__ import annotations

from tests.conftest import TEST_API_KEY


def test_health_is_public(client):
    response = client.get("/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["database"] == "ok"


def test_management_api_requires_api_key(client):
    assert client.get("/api/v1/songs").status_code == 401
    assert client.get("/api/v1/songs", headers={"X-API-Key": "wrong"}).status_code == 401
    assert client.get("/api/v1/songs", headers={"Authorization": "Bearer wrong"}).status_code == 401


def test_bearer_token_authenticates_management_api(client):
    response = client.get(
        "/api/v1/songs",
        headers={"Authorization": f"Bearer {TEST_API_KEY}"},
    )
    assert response.status_code == 200


def test_song_crud(client, api_headers):
    created = client.post(
        "/api/v1/songs",
        headers=api_headers,
        json={"title": "Clair de Lune", "composer": "Claude Debussy", "notes": "Softly"},
    )
    assert created.status_code == 201
    song = created.json()
    song_id = song["id"]
    assert song["title"] == "Clair de Lune"
    assert song["total_plays"] == 0

    fetched = client.get(f"/api/v1/songs/{song_id}", headers=api_headers)
    assert fetched.status_code == 200
    assert fetched.json()["composer"] == "Claude Debussy"

    patched = client.patch(
        f"/api/v1/songs/{song_id}",
        headers=api_headers,
        json={"composer": None, "title": "Clair de Lune (arranged)"},
    )
    assert patched.status_code == 200
    assert patched.json()["composer"] is None
    assert patched.json()["title"] == "Clair de Lune (arranged)"

    archived = client.post(f"/api/v1/songs/{song_id}/archive", headers=api_headers)
    assert archived.status_code == 200
    assert archived.json()["is_archived"] is True
    assert client.get("/api/v1/songs?status=active", headers=api_headers).json() == []
    assert len(client.get("/api/v1/songs?status=archived", headers=api_headers).json()) == 1

    restored = client.post(f"/api/v1/songs/{song_id}/restore", headers=api_headers)
    assert restored.status_code == 200
    assert restored.json()["is_archived"] is False

    deleted = client.delete(f"/api/v1/songs/{song_id}", headers=api_headers)
    assert deleted.status_code == 204
    assert client.get(f"/api/v1/songs/{song_id}", headers=api_headers).status_code == 404


def test_blank_title_validation(client, api_headers):
    response = client.post("/api/v1/songs", headers=api_headers, json={"title": "   "})
    assert response.status_code == 422


def test_recommendation_complete_and_skip_flow(client, api_headers):
    for title in ("A", "B", "C"):
        response = client.post("/api/v1/songs", headers=api_headers, json={"title": title})
        assert response.status_code == 201

    first = client.get("/api/v1/recommendations/next", headers=api_headers).json()
    assert first["song"]["title"] == "A"
    assert first["cycle_number"] == 1
    assert first["already_current"] is False
    song_a_id = first["song"]["id"]

    # Asking again repeats the same piece and records nothing.
    again = client.get("/api/v1/recommendations/next", headers=api_headers).json()
    assert again["song"]["title"] == "A"
    assert again["already_current"] is True

    completed = client.post(
        "/api/v1/recommendations/complete",
        headers=api_headers,
        params={"expected_song_id": song_a_id},
    )
    assert completed.status_code == 200
    payload = completed.json()
    assert payload["recorded"] is True
    assert payload["played_song"]["title"] == "A"
    assert payload["next"]["song"]["title"] == "B"

    # A retry carrying A must not record the newly current piece B.
    retried = client.post(
        "/api/v1/recommendations/complete",
        headers=api_headers,
        params={"expected_song_id": song_a_id},
    )
    assert retried.status_code == 409
    assert "already changed" in retried.json()["detail"]

    song_b_id = payload["next"]["song"]["id"]
    skipped = client.post(
        "/api/v1/recommendations/skip",
        headers=api_headers,
        params={"expected_song_id": song_b_id},
    )
    assert skipped.status_code == 200
    assert skipped.json()["skipped_song"]["title"] == "B"
    assert skipped.json()["recommendation"]["song"]["title"] == "C"

    # A retry carrying B must not skip the newly current piece C.
    retried = client.post(
        "/api/v1/recommendations/skip",
        headers=api_headers,
        params={"expected_song_id": song_b_id},
    )
    assert retried.status_code == 409
    assert "already changed" in retried.json()["detail"]

    history = client.get("/api/v1/history", headers=api_headers).json()
    assert history["total"] == 1
    assert history["items"][0]["song_title"] == "A"
    assert history["items"][0]["cycle_number"] == 1

    stats = client.get("/api/v1/statistics", headers=api_headers).json()
    assert stats["total_plays"] == 1
    assert stats["active_songs"] == 3
    assert stats["current_recommendation"]["title"] == "C"


def test_complete_without_current_recommendation_returns_conflict(client, api_headers):
    song = client.post("/api/v1/songs", headers=api_headers, json={"title": "A"}).json()
    response = client.post(
        "/api/v1/recommendations/complete",
        headers=api_headers,
        params={"expected_song_id": song["id"]},
    )
    assert response.status_code == 409
    assert "no current recommendation" in response.json()["detail"].lower()

    history = client.get("/api/v1/history", headers=api_headers).json()
    assert history["total"] == 0


def test_recommendation_actions_require_expected_song_id(client, api_headers):
    client.post("/api/v1/songs", headers=api_headers, json={"title": "A"})
    client.get("/api/v1/recommendations/next", headers=api_headers)
    assert client.post("/api/v1/recommendations/complete", headers=api_headers).status_code == 422
    assert client.post("/api/v1/recommendations/skip", headers=api_headers).status_code == 422


def test_empty_repertoire_recommendation(client, api_headers):
    response = client.get("/api/v1/recommendations/next", headers=api_headers)
    assert response.status_code == 200
    payload = response.json()
    assert payload["song"] is None
    assert payload["reason"] == "no_active_songs"

    skipped = client.post(
        "/api/v1/recommendations/skip",
        headers=api_headers,
        params={"expected_song_id": 1},
    )
    assert skipped.status_code == 200
    assert skipped.json()["recommendation"]["song"] is None


def test_pagination_validation(client, api_headers):
    assert client.get("/api/v1/history?limit=0", headers=api_headers).status_code == 422
    assert client.get("/api/v1/songs?status=invalid", headers=api_headers).status_code == 422

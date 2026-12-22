"""Management web interface tests."""

from __future__ import annotations

import re


def _extract_csrf(html: str) -> str:
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match, "CSRF token not found in form"
    return match.group(1)


def test_web_requires_basic_auth(client):
    response = client.get("/manage", follow_redirects=False)
    assert response.status_code == 401
    assert "WWW-Authenticate" in response.headers


def test_web_dashboard_with_auth(client, basic_auth):
    response = client.get("/manage", auth=basic_auth)
    assert response.status_code == 200
    assert "Your repertoire" in response.text
    assert "ppa_csrf" in response.cookies
    csp = response.headers["Content-Security-Policy"]
    assert "default-src 'self'" in csp
    assert "unsafe-inline" not in csp
    # The strict CSP must not be undermined by inline styles in templates.
    assert 'style="' not in response.text
    assert client.get("/static/style.css").status_code == 200


def test_web_get_suggestion(client, basic_auth, api_headers):
    created = client.post(
        "/api/v1/songs", headers=api_headers, json={"title": "A", "composer": "Anon"}
    )
    assert created.status_code == 201

    dashboard = client.get("/manage", auth=basic_auth)
    assert "Get a suggestion" in dashboard.text
    token = _extract_csrf(dashboard.text)
    response = client.post(
        "/manage/recommendations/next",
        auth=basic_auth,
        data={"csrf_token": token},
        follow_redirects=False,
    )
    assert response.status_code == 303
    dashboard = client.get(response.headers["location"], auth=basic_auth)
    assert "Suggested: A by Anon." in dashboard.text
    assert "Mark played" in dashboard.text

    token = _extract_csrf(dashboard.text)
    repeated = client.post(
        "/manage/recommendations/next",
        auth=basic_auth,
        data={"csrf_token": token},
        follow_redirects=False,
    )
    assert repeated.status_code == 303
    dashboard = client.get(repeated.headers["location"], auth=basic_auth)
    assert "Current suggestion: A by Anon." in dashboard.text
    assert client.get("/api/v1/history", headers=api_headers).json()["total"] == 0


def test_web_create_edit_archive_restore_delete(client, basic_auth):
    form_page = client.get("/manage/songs/new", auth=basic_auth)
    token = _extract_csrf(form_page.text)

    created = client.post(
        "/manage/songs",
        auth=basic_auth,
        data={
            "title": "Clair de Lune",
            "composer": "Claude Debussy",
            "notes": "Softly",
            "csrf_token": token,
        },
        follow_redirects=False,
    )
    assert created.status_code == 303
    assert "/manage/songs/" in created.headers["location"]

    detail_url = created.headers["location"].split("?")[0]
    detail = client.get(detail_url, auth=basic_auth)
    assert detail.status_code == 200
    assert "Clair de Lune" in detail.text
    assert "Claude Debussy" in detail.text
    song_id = int(detail_url.rstrip("/").split("/")[-1])
    token = _extract_csrf(detail.text)

    edited = client.post(
        f"/manage/songs/{song_id}",
        auth=basic_auth,
        data={
            "title": "Clair de Lune (edited)",
            "composer": "",
            "notes": "",
            "csrf_token": token,
        },
        follow_redirects=False,
    )
    assert edited.status_code == 303
    assert "Clair de Lune (edited)" in client.get(detail_url, auth=basic_auth).text

    dashboard = client.get("/manage", auth=basic_auth)
    token = _extract_csrf(dashboard.text)
    archived = client.post(
        f"/manage/songs/{song_id}/archive",
        auth=basic_auth,
        data={"csrf_token": token},
        follow_redirects=False,
    )
    assert archived.status_code == 303
    dashboard = client.get("/manage", auth=basic_auth)
    assert "Archived pieces" in dashboard.text

    token = _extract_csrf(dashboard.text)
    restored = client.post(
        f"/manage/songs/{song_id}/restore",
        auth=basic_auth,
        data={"csrf_token": token},
        follow_redirects=False,
    )
    assert restored.status_code == 303

    detail = client.get(detail_url, auth=basic_auth)
    token = _extract_csrf(detail.text)
    delete_page = client.get(f"/manage/songs/{song_id}/delete", auth=basic_auth)
    assert delete_page.status_code == 200
    token = _extract_csrf(delete_page.text)
    deleted = client.post(
        f"/manage/songs/{song_id}/delete",
        auth=basic_auth,
        data={"csrf_token": token},
        follow_redirects=False,
    )
    assert deleted.status_code == 303
    assert client.get(detail_url, auth=basic_auth).status_code == 404


def test_web_rejects_missing_or_invalid_csrf(client, basic_auth):
    assert (
        client.post(
            "/manage/songs",
            auth=basic_auth,
            data={"title": "No token"},
            follow_redirects=False,
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/manage/songs",
            auth=basic_auth,
            data={"title": "Bad token", "csrf_token": "not-a-token"},
            follow_redirects=False,
        ).status_code
        == 403
    )


def test_web_mark_played_and_skip(client, basic_auth, api_headers):
    for title in ("A", "B", "C"):
        response = client.post("/api/v1/songs", headers=api_headers, json={"title": title})
        assert response.status_code == 201
    current = client.get("/api/v1/recommendations/next", headers=api_headers).json()
    assert current["song"]["title"] == "A"
    played_song_id = current["song"]["id"]

    dashboard = client.get("/manage", auth=basic_auth)
    assert "Mark played" in dashboard.text
    token = _extract_csrf(dashboard.text)
    completed = client.post(
        "/manage/recommendations/complete",
        auth=basic_auth,
        data={"csrf_token": token, "expected_song_id": played_song_id},
        follow_redirects=False,
    )
    assert completed.status_code == 303
    assert "Recorded+A" in completed.headers["location"]

    history = client.get("/api/v1/history", headers=api_headers).json()
    assert history["total"] == 1
    dashboard = client.get(completed.headers["location"], auth=basic_auth)
    assert "Recorded A." in dashboard.text
    assert "Next: B." in dashboard.text

    # Re-submitting the old form must not record the newly current piece.
    stale = client.post(
        "/manage/recommendations/complete",
        auth=basic_auth,
        data={"csrf_token": token, "expected_song_id": played_song_id},
        follow_redirects=False,
    )
    assert stale.status_code == 303
    assert "already+changed" in stale.headers["location"]
    assert client.get("/api/v1/history", headers=api_headers).json()["total"] == 1

    current = client.get("/api/v1/recommendations/next", headers=api_headers).json()
    assert current["song"]["title"] == "B"
    skipped_song_id = current["song"]["id"]
    token = _extract_csrf(dashboard.text)
    skipped = client.post(
        "/manage/recommendations/skip",
        auth=basic_auth,
        data={"csrf_token": token, "expected_song_id": skipped_song_id},
        follow_redirects=False,
    )
    assert skipped.status_code == 303
    assert client.get("/api/v1/history", headers=api_headers).json()["total"] == 1
    dashboard = client.get(skipped.headers["location"], auth=basic_auth)
    assert "Skipped. Next: C." in dashboard.text

    # A stale skip must not consume the next recommendation.
    stale = client.post(
        "/manage/recommendations/skip",
        auth=basic_auth,
        data={"csrf_token": token, "expected_song_id": skipped_song_id},
        follow_redirects=False,
    )
    assert stale.status_code == 303
    assert "already+changed" in stale.headers["location"]
    current = client.get("/api/v1/recommendations/next", headers=api_headers).json()
    assert current["song"]["title"] == "C"


def test_web_actions_require_csrf(client, basic_auth):
    assert (
        client.post(
            "/manage/recommendations/next", auth=basic_auth, follow_redirects=False
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/manage/recommendations/complete", auth=basic_auth, follow_redirects=False
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/manage/recommendations/skip", auth=basic_auth, follow_redirects=False
        ).status_code
        == 403
    )


def test_web_shows_history(client, basic_auth, api_headers):
    created = client.post(
        "/api/v1/songs",
        headers=api_headers,
        json={"title": "Moonlight Sonata", "composer": "Beethoven"},
    ).json()
    song_id = created["id"]

    current = client.get("/api/v1/recommendations/next", headers=api_headers).json()
    client.post(
        "/api/v1/recommendations/complete",
        headers=api_headers,
        params={"expected_song_id": current["song"]["id"]},
    )

    detail = client.get(f"/manage/songs/{song_id}", auth=basic_auth)
    assert detail.status_code == 200
    assert "Play history" in detail.text
    assert "1 record" in detail.text


def test_web_invalid_title_rerenders_with_error(client, basic_auth):
    form_page = client.get("/manage/songs/new", auth=basic_auth)
    token = _extract_csrf(form_page.text)
    response = client.post(
        "/manage/songs",
        auth=basic_auth,
        data={"title": "   ", "csrf_token": token},
    )
    assert response.status_code == 422
    assert "title" in response.text.lower()

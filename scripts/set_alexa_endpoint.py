#!/usr/bin/env python3
"""Set a custom skill's HTTPS endpoint through the Alexa Skill Management API.

This exists because the Alexa developer console can get stuck and refuse to
save an endpoint with:

    SkillManifestError: $.manifest.apis.custom has missing required property: "endpoint"

The Skill Management API writes the same manifest without the broken console
form, so the skill keeps its ID and its interaction model.

Setup (once):

  1. Create a Login with Amazon security profile at
     https://developer.amazon.com/loginwithamazon/console/site/lwa/overview.html
     Web Settings -> Allowed Return URLs -> add:
         https://s3.amazonaws.com/ask-cli/response_parser.html
     Copy the Client ID and Client Secret.

  2. Open the consent URL printed by:

        python scripts/set_alexa_endpoint.py authorize-url --client-id <id>

     Sign in with the developer account, approve, and copy the ``code`` value
     shown on the page.

  3. Store the credentials and refresh token:

        python scripts/set_alexa_endpoint.py authorize \
            --client-id <id> --client-secret <secret> --code <code>

     This writes .secrets/alexa-smapi.json (mode 0600, git-ignored).

Usage:

    python scripts/set_alexa_endpoint.py show
    python scripts/set_alexa_endpoint.py set --uri https://example.com/alexa
    python scripts/set_alexa_endpoint.py set --uri https://example.com/alexa \
        --certificate Trusted --skill-id amzn1.ask.skill.xxxx
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.parse
from pathlib import Path
from typing import Any

import httpx

TOKEN_URL = "https://api.amazon.com/auth/o2/token"
SMAPI = "https://api.amazonalexa.com/v1"
AUTHORIZE_URL = "https://www.amazon.com/ap/oa"
RETURN_URL = "https://s3.amazonaws.com/ask-cli/response_parser.html"
SCOPE = "alexa::ask:skills:readwrite"
CERTIFICATES = ("Trusted", "Wildcard", "SelfSigned")
DEFAULT_SKILL_ID = "amzn1.ask.skill.00000000-0000-0000-0000-000000000000"
CREDENTIALS = Path(".secrets/alexa-smapi.json")


def die(message: str, code: int = 1) -> None:
    print(f"error: {message}", file=sys.stderr)
    raise SystemExit(code)


def load_credentials(path: Path) -> dict[str, str]:
    if not path.exists():
        die(
            f"{path} not found. Run the 'authorize' step first; "
            "see the docstring at the top of this script."
        )
    data = json.loads(path.read_text())
    for key in ("client_id", "client_secret", "refresh_token"):
        if not data.get(key):
            die(f"{path} is missing {key!r}")
    return data


def access_token(creds: dict[str, str]) -> str:
    response = httpx.post(
        TOKEN_URL,
        data={
            "grant_type": "refresh_token",
            "refresh_token": creds["refresh_token"],
            "client_id": creds["client_id"],
            "client_secret": creds["client_secret"],
        },
        timeout=30,
    )
    if response.status_code != 200:
        die(f"token exchange failed ({response.status_code}): {_error_text(response)}")
    return response.json()["access_token"]


def _error_text(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text[:300]
    parts = [
        str(body.get(key))
        for key in ("message", "code", "error_description", "error")
        if body.get(key)
    ]
    if body.get("violations"):
        parts.append(json.dumps(body["violations"])[:400])
    return " | ".join(parts) or response.text[:300]


class ManifestClient:
    def __init__(self, token: str, skill_id: str, stage: str = "development") -> None:
        self._client = httpx.Client(
            base_url=SMAPI,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            timeout=30,
        )
        self.skill_id = skill_id
        self.stage = stage

    def close(self) -> None:
        self._client.close()

    def _url(self) -> str:
        # SMAPI uses the singular "manifest" here; "manifests" returns a 404
        # HTML page that looks like a missing skill.
        return f"/skills/{self.skill_id}/stages/{self.stage}/manifest"

    def fetch(self) -> tuple[dict[str, Any], str]:
        response = self._client.get(self._url())
        if response.status_code == 404:
            die(
                f"skill {self.skill_id} not found for stage {self.stage!r}. "
                "Check the skill ID and that the account owns it."
            )
        if response.status_code != 200:
            die(f"reading the manifest failed ({response.status_code}): {_error_text(response)}")
        etag = response.headers.get("ETag", "")
        body = response.json()
        manifest = body.get("manifest", body)
        return manifest, etag

    def update(self, manifest: dict[str, Any], etag: str) -> dict[str, Any]:
        # SMAPI expects the manifest wrapped in a "manifest" object. A bare
        # manifest is retried as a fallback in case the schema changes.
        for payload in ({"manifest": manifest}, manifest):
            headers = {"If-Match": etag} if etag else {}
            response = self._client.put(self._url(), json=payload, headers=headers)
            if response.status_code in (200, 202, 204):
                body = response.json() if response.content else {}
                return body.get("manifest", body)
            if response.status_code not in (400, 422):
                break
        die(f"updating the manifest failed ({response.status_code}): {_error_text(response)}")
        return {}


def describe(manifest: dict[str, Any]) -> str:
    custom = (manifest.get("apis") or {}).get("custom") or {}
    endpoint = custom.get("endpoint") or {}
    uri = endpoint.get("uri")
    cert = endpoint.get("sslCertificateType")
    locales = sorted((custom.get("locales") or {}).keys())
    endpoint_text = f"endpoint = {uri} (certificate: {cert})" if uri else "endpoint is missing"
    locale_text = f"locales = {locales}" if locales else "locales = NONE (dispatch will fail)"
    return f"apis.custom: {endpoint_text}; {locale_text}"


def cmd_authorize_url(args: argparse.Namespace) -> int:
    query = urllib.parse.urlencode(
        {
            "client_id": args.client_id,
            "scope": SCOPE,
            "response_type": "code",
            "redirect_uri": args.return_url,
        }
    )
    print(f"{AUTHORIZE_URL}?{query}")
    print()
    print("Open that URL, approve access, then copy the 'code' value from the page.")
    return 0


def cmd_authorize(args: argparse.Namespace) -> int:
    response = httpx.post(
        TOKEN_URL,
        data={
            "grant_type": "authorization_code",
            "code": args.code,
            "client_id": args.client_id,
            "client_secret": args.client_secret,
            "redirect_uri": args.return_url,
        },
        timeout=30,
    )
    if response.status_code != 200:
        die(f"code exchange failed ({response.status_code}): {_error_text(response)}")
    refresh = response.json().get("refresh_token")
    if not refresh:
        die("the token response did not include a refresh_token")

    path = Path(args.path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        json.dump(
            {
                "client_id": args.client_id,
                "client_secret": args.client_secret,
                "refresh_token": refresh,
            },
            handle,
            indent=2,
        )
    print(f"stored credentials in {path} (mode 0600)")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    creds = load_credentials(Path(args.path))
    client = ManifestClient(access_token(creds), args.skill_id, args.stage)
    try:
        manifest, _ = client.fetch()
    finally:
        client.close()
    print(describe(manifest))
    print()
    print(json.dumps(manifest, indent=2))
    return 0


def cmd_set(args: argparse.Namespace) -> int:
    parsed = urllib.parse.urlparse(args.uri)
    if parsed.scheme != "https" or not parsed.netloc:
        die("--uri must be an absolute https:// URL")
    creds = load_credentials(Path(args.path))
    client = ManifestClient(access_token(creds), args.skill_id, args.stage)
    try:
        manifest, etag = client.fetch()
        print("before:", describe(manifest))
        custom = manifest.setdefault("apis", {}).setdefault("custom", {})
        custom["endpoint"] = {"uri": args.uri, "sslCertificateType": args.certificate}
        custom.setdefault("interfaces", [])
        # A custom skill with an empty locale map has no locale to dispatch to,
        # so Alexa answers "I am unable to reach the requested skill" without
        # ever opening a connection.
        custom.setdefault("locales", {}).setdefault(args.locale, {})
        manifest["apis"]["custom"] = custom
        client.update(manifest, etag)
        # A 202 from SMAPI means "accepted, still applying", so poll until the
        # manifest actually reflects the write instead of trusting one read.
        fresh = manifest
        for _ in range(12):
            time.sleep(1.5)
            fresh, _ = client.fetch()
            fresh_custom = fresh.get("apis", {}).get("custom", {}) or {}
            if (fresh_custom.get("endpoint") or {}).get("uri") == args.uri and args.locale in (
                fresh_custom.get("locales") or {}
            ):
                break
    finally:
        client.close()
    print("after: ", describe(fresh))
    custom = fresh.get("apis", {}).get("custom", {}) or {}
    endpoint = custom.get("endpoint", {})
    if endpoint.get("uri") != args.uri:
        die("the manifest did not keep the endpoint; check the console for a pending change")
    if args.locale not in (custom.get("locales") or {}):
        die(f"the manifest did not keep the {args.locale} locale; dispatch will still fail")
    print("done. Rebuild the model only if the console reports it as stale.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--path", default=str(CREDENTIALS), help="credential file")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("authorize-url", help="print the Login with Amazon consent URL")
    p.add_argument("--client-id", required=True)
    p.add_argument("--return-url", default=RETURN_URL)
    p.set_defaults(func=cmd_authorize_url)

    p = sub.add_parser("authorize", help="exchange an authorization code for a refresh token")
    p.add_argument("--client-id", required=True)
    p.add_argument("--client-secret", required=True)
    p.add_argument("--code", required=True)
    p.add_argument("--return-url", default=RETURN_URL)
    p.set_defaults(func=cmd_authorize)

    p = sub.add_parser("show", help="print the current manifest")
    p.add_argument("--skill-id", default=DEFAULT_SKILL_ID)
    p.add_argument("--stage", default="development")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("set", help="set the custom skill HTTPS endpoint")
    p.add_argument("--uri", required=True)
    p.add_argument("--certificate", default="Trusted", choices=CERTIFICATES)
    p.add_argument("--locale", default="en-US", help="locale to declare in apis.custom.locales")
    p.add_argument("--skill-id", default=DEFAULT_SKILL_ID)
    p.add_argument("--stage", default="development")
    p.set_defaults(func=cmd_set)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())

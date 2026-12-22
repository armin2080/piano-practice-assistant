# Alexa Custom Skill setup

This guide connects the app to an Echo device or the Alexa simulator. The skill
ID for this project is:

```
amzn1.ask.skill.00000000-0000-0000-0000-000000000000
```

It is **not** a secret, but it must match exactly. Keep
`ALEXA_SKILL_ID` in `.env` set to this value, or the endpoint will reject
requests with HTTP `401`.

> **Deployment first.** Alexa requires a public HTTPS endpoint with a trusted
> certificate. Complete [deployment.md](deployment.md) and confirm
> `https://<your-hostname>/health` works before creating the skill.

## 0. Publish the endpoint

The app itself only listens on `127.0.0.1:8001`. Alexa cannot reach loopback, so
a public HTTPS hostname must point at it. On this server the existing
Cloudflare Tunnel does that: it makes outbound connections only, so no router
port or nginx is involved.

In **Cloudflare Zero Trust → Networks → Tunnels**, open the running tunnel and
add a public hostname:

| Field | Value |
| --- | --- |
| Subdomain | `piano` |
| Domain | `example.com` |
| Path | *(empty)* |
| Service | `HTTP` |
| URL | `127.0.0.1:8001` |

Saving this creates the proxied DNS record automatically. `piano.example.com`
is a first-level name, so the zone's Universal SSL wildcard certificate covers
it.

The result must satisfy all of the following:

- `ALLOWED_HOSTS` in `.env` lists the public hostname (this repository uses
  `piano.example.com`), then restart `piano.service`.
- `/health` returns `200` over public HTTPS.
- `POST /alexa` returns `401` (unsigned requests are rejected by design).
- Cloudflare does **not** challenge `/alexa`. If Bot Fight Mode or a WAF rule
  returns `403`/`503` to Amazon, add a custom rule that skips bot protection for
  requests where the URI path equals `/alexa`, or move the hostname behind a
  bypass rule. Alexa cannot solve a JavaScript challenge or a CAPTCHA.

Verify from a shell:

```bash
scripts/verify_public_endpoint.sh piano.example.com
```

It checks the TLS chain, the expiry, `/health`, the `401` boundaries, and the
response time. It exits non-zero until the endpoint is ready.

## 1. Create the skill

1. Open the [Alexa Developer Console](https://developer.amazon.com/alexa/console/ask).
2. Choose **Create Skill**.
3. Enter a name, for example **Piano Practice**.
4. Choose **Custom** as the model, then **Provision your own**.
5. Choose **Start from scratch**.
6. Select **English (UK)** (or your preferred locale) and create the skill.

## 2. Set the endpoint

In **Build → Endpoint**:

- **Service Endpoint Type:** HTTPS
- **Default Region:** `https://<your-hostname>/alexa`
  (for example `https://piano.example.com/alexa`)
- **SSL certificate type:** choose **“My development endpoint is a sub-domain of
  a domain that has a valid wildcard certificate”** — Cloudflare's Universal SSL
  certificate is `*.example.com`. If the console instead offers a "trusted
  certificate authority" option, that also works. Do not choose a self-signed
  development certificate.
- Leave account linking disabled.
- Save the endpoint.

The app accepts `POST /alexa` only. Other methods return `405`.

### If the console refuses to save the endpoint

Some console sessions reject a correct endpoint with:

```
SkillManifestError: $.manifest.apis.custom has missing required property: "endpoint"
```

That is a console form-state bug: the request carries an `apis.custom` object with
no endpoint inside it, so the URL itself is irrelevant. Try a hard refresh and
the *trusted certificate authority* option first. If it persists, write the same
manifest through the Skill Management API, which keeps the skill ID and model:

```bash
# 1. Create a Login with Amazon security profile, add the return URL
#    https://s3.amazonaws.com/ask-cli/response_parser.html, and copy its
#    Client ID / Client Secret.
.venv/bin/python scripts/set_alexa_endpoint.py authorize-url \
  --client-id <client-id>
# 2. Open the printed URL, approve, copy the "code" value.
.venv/bin/python scripts/set_alexa_endpoint.py authorize \
  --client-id <client-id> --client-secret <client-secret> --code <code>

# 3. Write the endpoint and confirm it stuck.
.venv/bin/python scripts/set_alexa_endpoint.py show
.venv/bin/python scripts/set_alexa_endpoint.py set \
  --uri https://piano.example.com/alexa --certificate Trusted
```

Credentials land in `.secrets/alexa-smapi.json` (mode `0600`, git-ignored). The
script prints the endpoint before and after and fails if the API did not keep
the change. Use `--certificate Wildcard` instead of `Trusted` only if the
console also demands the wildcard type.

## 3. Add the interaction model

In **Build → JSON Editor**, replace the contents with the model below (keep the
locale you chose if it is not `en-GB`), then **Save Model** and **Build Model**.

The identical model is stored as
[`deploy/alexa-interaction-model.json`](../deploy/alexa-interaction-model.json)
so you can copy it from the repository instead of the guide.

```json
{
  "interactionModel": {
    "languageModel": {
      "invocationName": "piano practice",
      "intents": [
        {
          "name": "AMAZON.CancelIntent",
          "samples": []
        },
        {
          "name": "AMAZON.HelpIntent",
          "samples": []
        },
        {
          "name": "AMAZON.StopIntent",
          "samples": []
        },
        {
          "name": "AMAZON.NavigateHomeIntent",
          "samples": []
        },
        {
          "name": "AMAZON.FallbackIntent",
          "samples": []
        },
        {
          "name": "GetRecommendationIntent",
          "slots": [],
          "samples": [
            "what should I practice",
            "what should I practise",
            "what should I play",
            "what should I practice next",
            "what piece should I practice",
            "what piece should I play",
            "give me a recommendation",
            "recommend a piece",
            "what is next",
            "what's next"
          ]
        },
        {
          "name": "CompleteSongIntent",
          "slots": [],
          "samples": [
            "I played it",
            "I've played it",
            "I finished it",
            "I practiced it",
            "I practised it",
            "done",
            "finished",
            "mark it as played",
            "record that I played it",
            "record it"
          ]
        },
        {
          "name": "SkipSongIntent",
          "slots": [],
          "samples": [
            "skip",
            "skip this song",
            "skip this piece",
            "skip it",
            "next song",
            "next piece",
            "give me another one",
            "not this one"
          ]
        }
      ],
      "types": []
    }
  }
}
```

Notes:

- The three custom intent names must be exactly `GetRecommendationIntent`,
  `CompleteSongIntent`, and `SkipSongIntent`.
- The built-in intents provide Help, Cancel, Stop, Navigate Home, and Fallback
  behavior.
- If Alexa reports an utterance conflict, remove the overlapping sample from
  `GetRecommendationIntent` (usually `what's next` versus `next song`).

## 4. Enable and test

1. In the **Test** tab, set the skill testing stage to **Development**.
2. Make sure the device/account used for testing is the same account that owns
   the skill.
3. Type or say:

   ```
   open piano practice
   ```

   Expected with a populated repertoire:

   > Welcome back. Today I'd suggest playing Clair de Lune by Claude Debussy.

4. Continue the conversation:

   | You say | Expected behavior |
   | --- | --- |
   | “what should I practice” | Repeats the current piece without recording it |
   | “I played it” | Records the play and suggests the next piece |
   | “skip this song” | Moves to another pending piece; records nothing |
   | “help” | Explains the available commands |
   | “stop” / “cancel” / “go home” | Ends the session |

5. Confirm the play appears in `/manage` and in `GET /api/v1/history`.

### Empty repertoire

With no active pieces:

> Your repertoire is empty. Add a piece using the management page, then ask me again.

### One active piece

Skipping the only active piece keeps it as the suggestion and explains that it
is the only one available. Confirming it completes the cycle and starts a new
one containing the same piece.

## 5. How request verification works

`POST /alexa` is public, but every request must pass
`app/alexa/verification.py` before a handler runs:

- `SignatureCertChainUrl` must be HTTPS on `s3.amazonaws.com`, port 443 (or
  omitted), under `/echo.api/`.
- The certificate chain must lead to a trusted CA root and the leaf certificate
  must be valid for `echo-api.amazon.com`.
- `Signature-256` must verify the **raw request body** with the certificate's
  public key (RSA PKCS#1 v1.5 / SHA-256, or ECDSA where applicable).
- The request `timestamp` must be within
  `ALEXA_TIMESTAMP_TOLERANCE_SECONDS` (default 150 seconds) of server time.
- The `session.application.applicationId` and
  `context.System.application.applicationId` must equal `ALEXA_SKILL_ID`.

Failures return `401` and are logged without exposing secrets. Malformed JSON
returns `400`. Handler failures return `500`; Alexa then speaks a generic error.

Certificates are fetched over HTTPS, cached in memory for one hour, and the
trust store comes from `certifi`. Outbound HTTPS must be allowed from the
container.

> `ALEXA_VERIFY_SIGNATURE=true` is required in production. Disabling it is only
> for local request-format testing; the app warns loudly and production startup
> refuses to run with it disabled.

## 6. Troubleshooting

| Symptom | Likely cause |
| --- | --- |
| Skill says “There was a problem with the requested skill's response” | Endpoint unreachable, TLS error, `500`, or timeout. Check `journalctl -u piano.service -n 50` and `/health`. |
| Endpoint returns `401` | Missing/invalid Alexa headers, stale timestamp, untrusted cert chain, or wrong `ALEXA_SKILL_ID`. |
| Endpoint returns `400` | Malformed JSON or an unexpected envelope shape. |
| Alexa says the repertoire is empty | No active pieces. Add one at `/manage` and retry. |
| Wrong skill receives requests | The console skill ID differs from `ALEXA_SKILL_ID`. |
| `403 Invalid host header` | `ALLOWED_HOSTS` does not include the public hostname. |
| `403`/`503` with an HTML body instead of our JSON | Cloudflare challenged the request (Bot Fight Mode, WAF, or Under Attack Mode). Bypass `/alexa`; Alexa cannot solve a challenge. |
| Cloudflare shows the request but the app logs nothing | The tunnel route points at the wrong port or the app is stopped. |
| Works in the simulator but not on a device | The device is signed into a different Amazon account, or the skill is not enabled in development for that account. |
| Certificate verification fails only on the server | The server cannot reach `s3.amazonaws.com`, or its clock is badly skewed. |

After changing the endpoint or model, rebuild the model and retest. Skill
changes can take a short time to propagate.

## 7. Before claiming device support

Do not state that a physical Echo Dot works until:

1. the app is deployed at a public HTTPS URL,
2. the skill endpoint and interaction model are configured,
3. the skill is enabled for the device's Amazon account, and
4. a real utterance on that device has produced a recommendation and a recorded
   play visible in the management UI.

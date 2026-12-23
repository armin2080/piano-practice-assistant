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
6. Select **English (US)** — or exactly the locale your test device reports in the
   request `locale` field. A mismatch between the skill locale and the device
   locale makes the skill unreachable in the simulator.

## 2. Set the endpoint

In **Build → Endpoint**:

- **Service Endpoint Type:** HTTPS
- **Default Region:** `https://<your-hostname>/alexa`
  (for example `https://piano.example.com/alexa`)
- **SSL certificate type:** choose **“My development endpoint is a sub-domain of
  a domain that has a valid wildcard certificate”**. Cloudflare's Universal SSL
  certificate is `*.example.com`, so this is the correct choice for any
  Cloudflare-fronted hostname. Do not choose a self-signed development
  certificate.

  **Do not choose “trusted certificate authority” here.** It looks correct — the
  chain is genuine and every other client validates it — but Alexa then answers
  *“I am unable to reach the requested skill”* and **never opens a connection to
  the endpoint**. There is nothing in the access log, nothing in `journalctl`,
  no TLS attempt to observe. The failure returns in well under 100 ms. If you
  see that symptom, check this setting before anything else; the endpoint URL is
  almost certainly fine.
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
# 1. Create a Login with Amazon security profile at
#    https://developer.amazon.com/loginwithamazon/console/site/lwa/overview.html
#    In Web Settings add a return URL you can read, e.g. your own page.
#    NOTE: the ask-cli default,
#    https://s3.amazonaws.com/ask-cli/response_parser.html, now returns
#    "AccessDenied" (403) — it no longer works. Use any https URL whose query
#    string you can inspect; a webhook endpoint is convenient because the
#    authorization code arrives as a GET parameter.
.venv/bin/python scripts/set_alexa_endpoint.py authorize-url \
  --client-id <client-id> --return-url https://example.com/callback
# 2. Open the printed URL, approve, and copy the "code" query parameter.
.venv/bin/python scripts/set_alexa_endpoint.py authorize \
  --client-id <client-id> --client-secret <client-secret> \
  --code <code> --return-url https://example.com/callback

# 3. Write the endpoint and confirm it stuck.
.venv/bin/python scripts/set_alexa_endpoint.py show
.venv/bin/python scripts/set_alexa_endpoint.py set \
  --uri https://piano.example.com/alexa --certificate Wildcard --locale en-US
```

Credentials land in `.secrets/alexa-smapi.json` (mode `0600`, git-ignored).

Notes on the script:

- SMAPI exposes the manifest at `.../manifest` (**singular**). A plural
  `manifests` returns an HTML 404 that reads like a missing skill.
- A successful write answers `202 Accepted`; the change is applied a moment
  later, so the script polls until the manifest reflects it.
- `set` also repairs `apis.custom.locales`. It must contain the locale the
  device reports (e.g. `{"en-US": {}}`), otherwise Alexa cannot dispatch
  requests to it.
- Pass `--skill-id` when the account owns more than one skill.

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
          "samples": [
            "forget it",
            "forget about it",
            "stop practising",
            "stop practicing",
            "end the session",
            "that's all for now"
          ]
        },
        {
          "name": "GetRecommendationIntent",
          "slots": [],
          "samples": [
            "what should I practise",
            "what should I practice",
            "recommend a song",
            "what should I play",
            "give me something to play",
            "what is next",
            "choose a song for me",
            "suggest something to practise",
            "suggest something to practice",
            "what should I practice next",
            "what piece should I practice",
            "what piece should I play",
            "give me a recommendation",
            "recommend a piece",
            "what's next"
          ]
        },
        {
          "name": "CompleteSongIntent",
          "slots": [],
          "samples": [
            "I played it",
            "I finished the song",
            "I have played this song",
            "mark it as played",
            "I'm done",
            "I finished practising",
            "I finished practicing",
            "I've practised this",
            "I've practiced this",
            "done with this song",
            "I've played it",
            "I finished it",
            "I practiced it",
            "I practised it",
            "done",
            "finished",
            "record that I played it",
            "record it",
            "okay",
            "ok",
            "yes",
            "yeah",
            "yep",
            "sure",
            "alright",
            "got it",
            "I did",
            "did it"
          ]
        },
        {
          "name": "SkipSongIntent",
          "slots": [],
          "samples": [
            "skip this song",
            "give me another song",
            "something else",
            "I don't want to play this",
            "next song",
            "choose another song",
            "recommend something else",
            "skip it",
            "skip",
            "skip this piece",
            "next piece",
            "give me another one",
            "not this one"
          ]
        },
        {
          "name": "AMAZON.NavigateHomeIntent",
          "samples": []
        },
        {
          "name": "AMAZON.FallbackIntent",
          "samples": []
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
- `AMAZON.StopIntent` is extended with `forget it`, `forget about it`,
  `stop practising`, `end the session`, and `that's all for now`, so a
  conversation that is waiting for an answer can be abandoned. Delete those
  samples only if the console reports a conflict with another built-in.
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

   > Today's piece is Clair de Lune by Claude Debussy. Say done when you've
   > played it, or skip for another.

4. Continue the conversation:

   | You say | Expected behavior |
   | --- | --- |
   | “done” / “okay” / “I played it” | Records the play, confirms it, and ends the session |
   | “skip this song” | Moves to another pending piece, records nothing, and stays open |
   | “what should I practice” | Repeats the current piece without recording it |
   | “stop” / “cancel” / “forget it” | Ends the session without recording anything |
   | “help” | Explains the available commands |

   Two words do the work. “done” records the piece and closes the conversation;
   open the skill again to get the next one. “skip” leaves the play unrecorded
   and offers another piece in the same conversation, as many times as you
   like. Anything else the model does not know falls back to a prompt that
   repeats the three choices, and “stop” always works.

   Nothing is written until one of those words arrives, so an abandoned session
   changes nothing.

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
| “I am unable to reach the requested skill”, **and no `POST /alexa` in `journalctl`** | The request never left Amazon. In order of likelihood: (1) endpoint certificate type is **trusted CA** while the edge serves a **wildcard** certificate — set it to wildcard; (2) `apis.custom.locales` does not contain the device locale; (3) the endpoint was never actually saved. Do not chase DNS, TLS, Cloudflare or the app: a request that never arrives cannot be caused by any of them. |
| “There was a problem with the requested skill's response” | The endpoint **was** reached and the answer was unusable — usually our `500` or a malformed response envelope. This is progress, not a connectivity problem. |
| `500` with `AskSdkException: Skill ID Verification failed!!` | `ALEXA_SKILL_ID` lists more than one skill; the ASK SDK enforces a single ID and rejects the others. Only set the SDK's `skill_id` when exactly one ID is configured. |
| Endpoint returns `401` | Missing/invalid Alexa headers, stale timestamp, untrusted cert chain, or wrong `ALEXA_SKILL_ID`. |
| Endpoint returns `400` | Malformed JSON or an unexpected envelope shape. |
| Alexa says the repertoire is empty | No active pieces. Add one at `/manage` and retry. |
| Wrong skill receives requests | The console skill ID differs from `ALEXA_SKILL_ID`. |
| `403 Invalid host header` | `ALLOWED_HOSTS` does not include the public hostname. |
| `403`/`503` with an HTML body instead of our JSON | Cloudflare challenged the request (Bot Fight Mode, WAF, or Under Attack Mode). Bypass `/alexa`; Alexa cannot solve a challenge. `error code: 1010` in a `text/plain` body is Browser Integrity Check, which only matches known-bot user agents — it is worth fixing, but it is not the cause of a skill that has never once reached the endpoint. |
| Cloudflare shows the request but the app logs nothing | The tunnel route points at the wrong port or the app is stopped. |
| Works in the simulator but not on a device | The device is signed into a different Amazon account, or the skill is not enabled in development for that account. |
| “okay” replies *“Sorry, I didn't understand”* | The deployed model has no `okay`/`ok`/`yes` sample. Add them and run **Build Model**; `journalctl -u piano` shows which intent arrived (the endpoint logs `intent=`). |
| “done” moves to the next piece instead of recording | The deployed model routes `done` to `SkipSongIntent`, i.e. the console model is not the one in this repository. Compare the JSON Editor with `deploy/alexa-interaction-model.json` and rebuild. |
| A change was made but behaviour is unchanged | You edited a different skill tab (two skills can share a name), or saved without **Build Model**. |
| Certificate verification fails only on the server | The server cannot reach `s3.amazonaws.com`, or its clock is badly skewed. |

After changing the endpoint, allow a short propagation delay and retest. Rebuild
the model only after changing the interaction model.

## 7. Before claiming device support

Do not state that a physical Echo Dot works until:

1. the app is deployed at a public HTTPS URL,
2. the skill endpoint and interaction model are configured,
3. the skill is enabled for the device's Amazon account, and
4. a real utterance on that device has produced a recommendation and a recorded
   play visible in the management UI.

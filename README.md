# Piano Practice Assistant

A small, self-hosted practice companion for a personal piano repertoire. It keeps
a fair rotation through every active piece, remembers what you have played, and
exposes the same state through a private Telegram bot, a CLI, a JSON API, an
authenticated web page, and an Alexa Custom Skill.

The recommendation engine is deterministic and independent of FastAPI and
Alexa. All state lives in SQLite, so the current recommendation, the rotation
cycle, and play history survive restarts and Alexa session endings.

## Features

- **Balanced rotation** — every active piece is recommended once per cycle.
  Never-played pieces come first, then the least recently played piece.
- **Explicit confirmation** — only `CompleteSongIntent` (or the equivalent
  Telegram, web, CLI, or API action) records a play. Telegram asks for a button
  press before recording. Repeating a recommendation or skipping never inflates
  the history.
- **Private Telegram bot** — the daily interface: `/next`, `/played`, `/skip`,
  `/add`, `/list`, `/archive`, `/history`, and `/stats`, restricted to an
  allowlist of chat IDs. It uses outbound long polling and needs no public
  endpoint.
- **Persistent multi-turn Alexa conversation** — the skill verifies Alexa
  request signatures, certificate chains, timestamps, and the application ID.
- **Authenticated management UI** — add, edit, archive, restore, and delete
  pieces, request the next suggestion, and record or skip the current
  recommendation at `/manage` behind HTTP Basic authentication and CSRF
  protection.
- **Protected JSON API** — `X-API-Key` or Bearer token for automation.
- **No router ports required** — the Telegram bot uses outbound long polling.
  Docker Compose plus an outbound Cloudflare Tunnel covers the optional
  Alexa/web endpoint.
- **Tested** — rotation edge cases, SQLite persistence across restarts, Alexa
  intent behavior, request verification, API authentication, web auth, CSRF,
  and Telegram authorization/command behavior.

## Quick start (local)

Requirements: Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
# 1. Install dependencies into this project's .venv
uv sync --all-groups

# 2. Create configuration and change the secrets
cp .env.example .env
#    MANAGEMENT_PASSWORD=...   (at least 12 characters)
#    API_KEY=...               (at least 16 characters)

# 3. Create a Telegram bot with @BotFather and set its token in .env
#    TELEGRAM_BOT_TOKEN=...

# 4. Open the bot in Telegram and send /start (it need not be running yet),
#    then discover your chat ID:
uv run piano telegram-id
#    Copy the numeric ID into .env as TELEGRAM_ALLOWED_CHAT_IDS.

# 5. Start the bot:
uv run piano bot
```

The bot is private: commands from chat IDs not on the allowlist are rejected.
Full setup, commands, and troubleshooting are in
[docs/telegram.md](docs/telegram.md).

The optional management web server:

```bash
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Open <http://127.0.0.1:8000/manage> and sign in with the credentials from
`.env`. The database is created automatically at `data/piano.db`.

Useful endpoints:

| URL | Purpose | Authentication |
| --- | --- | --- |
| `/manage` | Management web UI | HTTP Basic |
| `/health` | Liveness and database check | Public |
| `/api/v1/...` | Management JSON API | `X-API-Key` or Bearer |
| `/alexa` | Alexa Custom Skill webhook | Public, Alexa signature verified |
| `/docs` | OpenAPI UI (outside production) | Public by default |

> The default development password (`change-me`) and API key (`dev-api-key`)
> are intentionally insecure. The app logs warnings, and **refuses to start in
> production** with these values.

## Configuration

Configuration is read from `.env` and environment variables. See `.env.example`
for the full, commented list.

| Variable | Default | Notes |
| --- | --- | --- |
| `ENVIRONMENT` | `development` | `development`, `test`, or `production` |
| `DATABASE_URL` | `sqlite:///./data/piano.db` | Compose overrides this to `/app/data/piano.db` |
| `ALEXA_SKILL_ID` | your skill ID | Must match the Alexa Developer Console |
| `ALEXA_VERIFY_SIGNATURE` | `true` | Must be `true` in production |
| `ALEXA_TIMESTAMP_TOLERANCE_SECONDS` | `150` | Accepted request clock skew |
| `MANAGEMENT_USERNAME` | `admin` | Web UI username |
| `MANAGEMENT_PASSWORD` | `change-me` | Web UI password; 12+ chars in production |
| `API_KEY` | `dev-api-key` | API key; 16+ chars in production |
| `TELEGRAM_BOT_TOKEN` | empty | BotFather token; secret |
| `TELEGRAM_ALLOWED_CHAT_IDS` | empty | Comma-separated numeric chat IDs allowed to use the bot |
| `TELEGRAM_POLL_TIMEOUT` | `25` | Long-poll timeout in seconds (1–60) |
| `ALLOWED_HOSTS` | `*` | Comma-separated public hostnames; required in production |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` |
| `ENABLE_DOCS` | unset | Defaults to enabled outside production |
| `CLOUDFLARE_TUNNEL_TOKEN` | empty | Only for the optional Compose tunnel profile |

Production startup validates these settings and fails fast on insecure or
incomplete configuration.

## How the rotation works

Each active piece belongs to the open rotation **cycle** exactly once.

1. The first recommendation creates cycle 1 with every active piece pending.
2. Pending pieces are ordered by:
   1. never played first,
   2. oldest `last_played_at` next,
   3. song ID as a stable tie-breaker.
3. Asking for a recommendation again returns the same current piece and records
   nothing.
4. Confirming a play marks the cycle entry played, writes play history, and
   recommends the next pending piece.
5. When every entry has been played, the cycle closes and a new cycle starts
   with all currently active pieces.
6. Skipping excludes the current piece from the rest of the sequence but never
   records a play. If every remaining piece has been skipped, the skip set
   resets rather than dead-ending.
7. Archiving removes a piece from future recommendations while preserving its
   play history. Restoring it adds it back to the open cycle as pending.

The full specification, including new-song, archive, and single-song edge
cases, is in [docs/rotation.md](docs/rotation.md).

## Management API

All `/api/v1` routes require either `X-API-Key: <API_KEY>` or
`Authorization: Bearer <API_KEY>`.

| Method and path | Purpose |
| --- | --- |
| `GET /api/v1/songs?status=all\|active\|archived` | List pieces |
| `POST /api/v1/songs` | Add a piece |
| `GET /api/v1/songs/{id}` | Fetch one piece |
| `PATCH /api/v1/songs/{id}` | Update title, composer, or notes |
| `DELETE /api/v1/songs/{id}` | Permanently delete a piece and its history |
| `POST /api/v1/songs/{id}/archive` | Archive a piece |
| `POST /api/v1/songs/{id}/restore` | Restore an archived piece |
| `GET /api/v1/recommendations/next` | Get or repeat the current recommendation |
| `POST /api/v1/recommendations/complete?expected_song_id={id}` | Confirm the current piece was played |
| `POST /api/v1/recommendations/skip?expected_song_id={id}` | Skip the current piece |
| `GET /api/v1/history?song_id=&offset=&limit=` | Paginated play history |
| `GET /api/v1/statistics` | Repertoire and cycle statistics |

Example:

```bash
curl -H "X-API-Key: $API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"title": "Clair de Lune", "composer": "Claude Debussy"}' \
  http://127.0.0.1:8000/api/v1/songs

curl -H "X-API-Key: $API_KEY" \
  http://127.0.0.1:8000/api/v1/recommendations/next
```

Both state-changing recommendation endpoints require the `expected_song_id`
from the current recommendation. If the rotation has already advanced, the
request returns `409` instead of recording or skipping the wrong piece. A
missing or invalid ID returns `422`. This also makes retries safe.

```bash
# Use the song id returned by GET /api/v1/recommendations/next.
curl -X POST -H "X-API-Key: $API_KEY" \
  "http://127.0.0.1:8000/api/v1/recommendations/complete?expected_song_id=12"
```

## Command line

The `piano` command is a thin convenience wrapper over the same service layer:

```bash
uv run piano list
uv run piano add "Clair de Lune" --composer "Claude Debussy"
uv run piano show 1
uv run piano edit 1 --notes "Pedal carefully"
uv run piano archive 1
uv run piano restore 1
uv run piano delete 1 --yes
uv run piano next
uv run piano played
uv run piano skip
uv run piano history --limit 20
uv run piano stats
```

## Telegram bot

The bot is the primary day-to-day interface and shares the exact same SQLite
state as the API and Alexa skill.

| Command | Purpose |
| --- | --- |
| `/next` | Get the current or next piece |
| `/played` | Confirm and record the current piece |
| `/skip` | Skip without recording a play |
| `/add Title \| Composer` | Add a piece |
| `/list [active\|archived\|all]` | List pieces with play counts and last played |
| `/show ID` | Details for one piece, with Archive/Delete buttons |
| `/edit ID field value` | Change a title, composer, or notes |
| `/archive ID`, `/restore ID` | Change rotation membership |
| `/delete ID` | Permanently delete after confirmation |
| `/history [n]`, `/stats` | Review progress |
| `/help`, `/whoami` | Help and chat ID |

`/played` sends an inline **Yes, I played it** button; only that confirmation
writes play history. A stale button from an older recommendation is rejected.
The bot refuses to start without `TELEGRAM_BOT_TOKEN` and at least one
`TELEGRAM_ALLOWED_CHAT_IDS` value.

Setup and troubleshooting: [docs/telegram.md](docs/telegram.md).

## Alexa setup

1. Deploy the app to an HTTPS hostname (see
   [docs/deployment.md](docs/deployment.md)).
2. Create a **Custom** skill in the Alexa Developer Console, provision your own
   backend, and set the default endpoint to
   `https://<your-hostname>/alexa`.
3. Paste the interaction model from
   [docs/alexa-setup.md](docs/alexa-setup.md), build it, and enable the skill in
   development mode.
4. Confirm `ALEXA_SKILL_ID` exactly matches the skill ID shown in the console.

The skill supports `GetRecommendationIntent`, `CompleteSongIntent`,
`SkipSongIntent`, plus Help, Cancel, Stop, Navigate Home, Fallback, launch, and
session-ended requests. Sample utterances and console steps are in
[docs/alexa-setup.md](docs/alexa-setup.md).

Example conversation:

> **You:** Alexa, open piano practice\
> **Alexa:** Welcome back. Today I'd suggest playing Clair de Lune by Claude Debussy.\
> **You:** I played it\
> **Alexa:** Nice! I've recorded Clair de Lune by Claude Debussy. Your next piece is Moonlight Sonata by Ludwig van Beethoven.

## Deployment

On this server, use the native systemd installer. It runs from `.venv`, installs
`piano.service` (FastAPI on `127.0.0.1:8001`) and, when configured,
`piano-telegram.service` (outbound long polling). No Docker or nginx is needed.

```bash
cp .env.example .env
# Set ENVIRONMENT=production, strong secrets, ALLOWED_HOSTS, and Telegram values.
sudo deploy/install-native.sh
```

The Telegram bot needs no inbound port. For Alexa, route the existing Cloudflare
Tunnel hostname to `http://127.0.0.1:8001`; see
[deploy/README.md](deploy/README.md) and
[docs/deployment.md](docs/deployment.md).

Docker remains an alternative:

```bash
cp .env.example .env
# Set ENVIRONMENT=production, strong secrets, ALLOWED_HOSTS, and the tunnel token.

docker compose up -d --build
docker compose ps
curl http://127.0.0.1:8000/health

# Optional: run the Telegram bot against the same database volume.
docker compose --profile telegram up -d
```

The `piano` service binds only to `127.0.0.1`; no router ports are opened. To run
Cloudflare Tunnel alongside it:

```bash
docker compose --profile tunnel up -d
```

Route the public hostname to `http://piano:8000` in the Cloudflare Zero Trust
dashboard. Full instructions, backups, restores, and a security checklist are in
[docs/deployment.md](docs/deployment.md).

> The native systemd deployment was verified locally on this server. The Docker
> image and Compose stack have **not** been built here because Docker was
> unavailable; validate them on a Docker-capable host before relying on them.

## Development

```bash
make test        # or: uv run pytest
make lint        # ruff check app tests scripts
make format      # ruff format app tests scripts
make seed        # add demo pieces to an empty repertoire
make bot         # run the Telegram bot
make telegram-id # discover chat IDs for the allowlist
```

The test suite covers:

- rotation order, cycle rollover, skips, new songs, archive/restore/delete,
- state and history persistence across a simulated restart,
- API authentication boundaries and CRUD/recommendation behavior,
- management UI authentication, CSRF rejection, forms, and play/skip actions,
- Alexa launch, recommendation, completion, skip, help, fallback, stop, empty
  and invalid states, skill-ID rejection, and signature/timestamp/certificate
  verification,
- Telegram authorization, command parsing, add/list/next, explicit play
  confirmation, stale buttons, skip, archive/restore/delete, history, stats,
  runner validation, and token redaction,
- the CLI end to end.

## Project layout

```
app/
  alexa/          request verification, context, intent handlers, speech
  api/            FastAPI routers (songs, recommendations, history, web, health)
  core/           settings, database, security, CSRF, logging
  models/         SQLAlchemy models (songs, cycles, entries, history, state)
  repositories/   database access helpers
  schemas/        Pydantic request/response models
  services/       rotation engine, repertoire, history, statistics
  static/         CSS
  templates/      Jinja2 management UI
  telegram/       bot commands, long-polling client, runner, setup helper
  cli.py          command-line interface
  main.py         application factory
deploy/           native systemd units and installer
docs/             rotation, Telegram, Alexa, and deployment documentation
scripts/          demo seed and SQLite backup helpers
tests/            pytest suite
```

## Security notes

- The management UI uses HTTP Basic authentication. Always serve it over HTTPS.
- The JSON API uses a static API key; treat it as a secret and rotate it if
  exposed.
- The Telegram bot token is a secret. Keep it in `.env` and keep
  `TELEGRAM_ALLOWED_CHAT_IDS` restricted. The bot refuses to start if either is
  missing, so it cannot run as an open bot by accident.
- `/alexa` is intentionally public so Alexa can reach it. Requests are rejected
  unless the signature, certificate chain, timestamp, and skill ID are valid.
- Do not put Cloudflare Access in front of `/alexa`; Alexa cannot complete an
  interactive login. Access may be added to `/manage` if desired.
- API docs are disabled in production by default.
- This is a single-household app with one shared repertoire and one shared
  rotation state. It is not multi-tenant.

## License

MIT. See [LICENSE](LICENSE).

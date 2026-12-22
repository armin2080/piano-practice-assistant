# Native deployment (systemd)

This is the deployment used on the personal Linux server. It runs directly from
the project `.venv`; no Docker or nginx is involved.

```
Telegram  <── outbound long polling ──  piano-telegram.service
                                             │
                                             ▼
Alexa / optional browser  ──►  Cloudflare Tunnel  ──►  127.0.0.1:8001
                                                          │
                                                   piano.service
                                                          │
                                             data/piano.db (SQLite + WAL)
```

- `piano.service` runs FastAPI with one uvicorn worker on loopback only.
- `piano-telegram.service` runs the Telegram bot with outbound long polling.
- Cloudflare Tunnel is optional for the bot. When Alexa is configured, route the
  public hostname to `http://127.0.0.1:8001`; no router port is opened.
- The web UI remains available locally at `http://127.0.0.1:8001/manage` with
  HTTP Basic auth, but Telegram is the primary interface.

## Prerequisites

- The project virtualenv exists: `.venv/bin/python`, `.venv/bin/uvicorn`.
- `.env` exists and contains production secrets:

  ```bash
  cp .env.example .env
  # edit .env
  chmod 600 .env
  ```

- `ENVIRONMENT=production`, a strong `MANAGEMENT_PASSWORD`, a strong `API_KEY`,
  `ALEXA_VERIFY_SIGNATURE=true`, and a real `ALLOWED_HOSTS` value.

Generate secrets without committing them:

```bash
openssl rand -hex 32   # MANAGEMENT_PASSWORD
openssl rand -hex 32   # API_KEY
```

## Install

```bash
sudo deploy/install-native.sh
```

Optional overrides:

```bash
RUN_USER=pi APP_PORT=8001 sudo -E deploy/install-native.sh
```

The script renders and installs both unit files, enables the FastAPI service,
waits for `/health`, and enables the Telegram bot only when both
`TELEGRAM_BOT_TOKEN` and `TELEGRAM_ALLOWED_CHAT_IDS` are set.

## Telegram setup

See [../docs/telegram.md](../docs/telegram.md) for the full walkthrough. Short
version:

1. Create a bot with [@BotFather](https://t.me/BotFather) and put the token in
   `.env`.
2. Send `/start` to the bot.
3. Run `.venv/bin/piano telegram-id` and put the reported chat ID in
   `TELEGRAM_ALLOWED_CHAT_IDS`.
4. Run `sudo systemctl enable --now piano-telegram.service`.

## Service management

```bash
systemctl status piano.service piano-telegram.service
journalctl -u piano.service -f
journalctl -u piano-telegram.service -f
sudo systemctl restart piano.service
sudo systemctl restart piano-telegram.service
```

Health check:

```bash
curl -fsS http://127.0.0.1:8001/health
```

## Cloudflare Tunnel (only when exposing Alexa or the web UI)

The server already runs a token-managed `cloudflared` tunnel. Add a public
hostname in the Cloudflare Zero Trust dashboard:

- Public hostname: `piano.example.com` (or your chosen name)
- Service: `HTTP`
- URL: `127.0.0.1:8001`

Then set the same hostname in `.env`:

```dotenv
ALLOWED_HOSTS=piano.example.com
```

Restart `piano.service`. Verify from outside:

```bash
curl -fsS https://piano.example.com/health
```

Do not put Cloudflare Access or a bot challenge in front of `/alexa`; Alexa
cannot complete an interactive login. The endpoint already verifies Alexa
signatures, certificates, timestamps, and the skill ID.

## Backups

The native database lives at `data/piano.db`. Use the SQLite-aware helper:

```bash
.venv/bin/python scripts/backup_db.py
```

It checkpoints WAL, verifies integrity, and retains the newest backups in
`backups/`. Do not copy only the `.db` file while the service is running.

## Docker alternative

`docker-compose.yml` and the Dockerfile are still supported. They are documented
in [../docs/deployment.md](../docs/deployment.md). Docker is not required for the
Telegram bot.

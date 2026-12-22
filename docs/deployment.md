# Deployment runbook

Two layouts are supported:

- **Native systemd (used on this server, recommended)** — the project `.venv`,
  `piano.service`, and `piano-telegram.service`. No Docker or nginx. The
  Telegram bot uses outbound long polling; Cloudflare Tunnel is optional and
  only needed for Alexa or the web UI.
- **Docker Compose (alternative)** — sections 1–9 below.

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

## Native systemd (this server)

### 1. Configure

```bash
cd /srv/piano-practice-assistant
cp .env.example .env
```

Set at least:

```dotenv
ENVIRONMENT=production
DATABASE_URL=sqlite:////srv/piano-practice-assistant/data/piano.db
ALEXA_SKILL_ID=amzn1.ask.skill.00000000-0000-0000-0000-000000000000
ALEXA_VERIFY_SIGNATURE=true

MANAGEMENT_USERNAME=admin
MANAGEMENT_PASSWORD=<strong random password, 12+ characters>
API_KEY=<random API key, 16+ characters>

ALLOWED_HOSTS=piano.example.com
LOG_LEVEL=INFO

TELEGRAM_BOT_TOKEN=<token from @BotFather>
TELEGRAM_ALLOWED_CHAT_IDS=<your numeric chat ID>
```

Generate the secrets with `openssl rand -hex 32`. The file is gitignored; keep
it mode `0600`.

Telegram onboarding is documented in [telegram.md](telegram.md). In short:
create the bot, send it `/start`, run `.venv/bin/piano telegram-id`, and put the
reported ID in `TELEGRAM_ALLOWED_CHAT_IDS`.

### 2. Install and start

```bash
sudo deploy/install-native.sh
```

The installer:

- renders `/etc/systemd/system/piano.service` and
  `/etc/systemd/system/piano-telegram.service`,
- hardens both units (read-only system, private `/tmp`, no privilege escalation,
  write access only to `data/` and `backups/`),
- enables `piano.service`, which listens only on `127.0.0.1:8001`,
- waits for `/health`, and
- enables the Telegram bot only when both Telegram settings are present.

Verify:

```bash
curl -fsS http://127.0.0.1:8001/health
systemctl status piano.service piano-telegram.service
journalctl -u piano.service -n 30 --no-pager
journalctl -u piano-telegram.service -n 30 --no-pager
```

Expected security boundaries:

```bash
# Unauthenticated management web UI -> 401
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8001/manage

# Unauthenticated API -> 401
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8001/api/v1/songs

# Unsigned Alexa request -> 401
curl -s -o /dev/null -w '%{http_code}\n' -X POST http://127.0.0.1:8001/alexa
```

### 3. Cloudflare Tunnel (only for Alexa or the web UI)

The server already runs a token-managed `cloudflared` tunnel. Add a public
hostname in **Zero Trust → Networks → Tunnels → Public Hostname**:

- Hostname: `piano.example.com`
- Service: `HTTP`
- URL: `127.0.0.1:8001`

No router port is opened. Set the same hostname in `ALLOWED_HOSTS` and restart
`piano.service`:

```bash
sudo systemctl restart piano.service
curl -fsS https://piano.example.com/health
```

Do not put Cloudflare Access or a bot challenge in front of `/alexa`.

### 4. Backups and upgrades (native)

```bash
.venv/bin/python scripts/backup_db.py
```

The helper checkpoints WAL, verifies integrity, and retains the newest backups
in `backups/`. Restore only while the service is stopped:

```bash
sudo systemctl stop piano.service piano-telegram.service
cp backups/piano-YYYYMMDD-HHMMSS.db data/piano.db
rm -f data/piano.db-wal data/piano.db-shm
sudo systemctl start piano.service piano-telegram.service
```

Upgrade:

```bash
git pull --ff-only
uv sync --all-groups
sudo systemctl restart piano.service piano-telegram.service
```

> nginx is intentionally not used here. The app is loopback-only, and
> Cloudflare Tunnel can target uvicorn directly. If a local reverse proxy is
> added later, keep the app bound to `127.0.0.1` and proxy to port 8001.

## Docker Compose (alternative)

The rest of this runbook covers the Docker layout.

> Docker was not available in the environment where this repository was
> prepared, so the image and Compose stack have not been built here. Run
> `docker compose config` and a staging deploy before depending on them.

## 1. Prerequisites

- A Linux host with Docker Engine 24+ and the Compose plugin.
- A domain managed by Cloudflare.
- Outbound HTTPS and Cloudflare Tunnel connectivity. No inbound port forwarding.
- Accurate system time (NTP enabled). Alexa timestamp verification rejects
  requests skewed by more than 150 seconds.

## 2. Get the code and configure secrets

```bash
git clone <your-repository-url> piano-practice-assistant
cd piano-practice-assistant
cp .env.example .env
```

Edit `.env`:

```dotenv
ENVIRONMENT=production
ALEXA_SKILL_ID=amzn1.ask.skill.00000000-0000-0000-0000-000000000000
ALEXA_VERIFY_SIGNATURE=true

MANAGEMENT_USERNAME=admin
MANAGEMENT_PASSWORD=<strong random password, 12+ characters>
API_KEY=<random API key, 16+ characters>

ALLOWED_HOSTS=piano.example.com
LOG_LEVEL=INFO

CLOUDFLARE_TUNNEL_TOKEN=<token from the Cloudflare dashboard>
```

Generate values without committing them:

```bash
openssl rand -base64 32     # management password
openssl rand -hex 32        # API key
```

`DATABASE_URL` is overridden by `docker-compose.yml` to
`sqlite:////app/data/piano.db`, so the database always lives in the persistent
volume. Do not put a real `.env` in git.

Production startup refuses to run when:

- the management password is still a default or shorter than 12 characters,
- the API key is still a default or shorter than 16 characters,
- Alexa signature verification is disabled,
- the skill ID does not start with `amzn1.ask.skill.`,
- `ALLOWED_HOSTS` is still `*`.

This is deliberate fail-fast behavior.

## 3. Validate and start

```bash
docker compose config >/dev/null
docker compose build
docker compose up -d
docker compose ps
docker compose logs -f piano
```

Expected:

- `piano` becomes `healthy`.
- `GET http://127.0.0.1:8000/health` returns
  `{"status":"ok","database":"ok","version":"0.1.0"}`.
- The web UI is reachable locally at `http://127.0.0.1:8000/manage` with Basic
  auth.
- The management API works locally with `X-API-Key`.

To run the Telegram bot in long polling against the same database volume:

```bash
docker compose --profile telegram up -d
docker compose logs -f telegram
```

The bot service has no published port. It requires `TELEGRAM_BOT_TOKEN` and
`TELEGRAM_ALLOWED_CHAT_IDS` in `.env`; see [telegram.md](telegram.md). Combine
profiles when both the bot and tunnel are needed:

```bash
docker compose --profile telegram --profile tunnel up -d
```

The Compose service:

- binds only `127.0.0.1:${APP_PORT:-8000}:8000`,
- runs a non-root user,
- uses `restart: unless-stopped`,
- has a container and application health check,
- caps JSON log files at 3 × 10 MB,
- disables privilege escalation.

## 4. Cloudflare Tunnel

### Option A — tunnel container in Compose (recommended)

1. In the Cloudflare dashboard, open **Zero Trust → Networks → Tunnels**.
2. Choose **Create a tunnel → Cloudflared**, name it (for example
   `piano-practice`), and save.
3. Copy the tunnel token into `.env` as `CLOUDFLARE_TUNNEL_TOKEN`.
4. Add a **Public Hostname**:
   - Subdomain: `piano`
   - Domain: `example.com`
   - Path: empty
   - Service type: `HTTP`
   - URL: `piano:8000`
     (`piano` is the Compose service name; cloudflared joins the same network.)
5. Set `ALLOWED_HOSTS=piano.example.com` in `.env`.
6. Start the tunnel profile:

   ```bash
   docker compose --profile tunnel up -d
   docker compose ps
   docker compose logs -f cloudflared
   ```

7. Verify from outside the host:

   ```bash
   curl -fsS https://piano.example.com/health
   ```

Cloudflare creates the proxied DNS record for the public hostname
automatically. Only outbound connections are used; keep inbound ports closed.

Do not let Cloudflare security features challenge `POST /alexa`. Bot Fight
Mode, a managed challenge, or Access on that path will break the skill. WAF
rules may allow the Alexa service while still challenging browser traffic to
`/manage`.

### Option B — cloudflared installed on the host

Use the same tunnel, but route the public hostname to
`http://127.0.0.1:8000` and run only the `piano` service:

```bash
docker compose up -d
sudo cloudflared service install <token>
```

Check `systemctl status cloudflared`.

### Protect the management UI (optional)

Cloudflare Access can be added to `piano.example.com/manage*` for an extra login
layer. Do **not** apply Access to `/alexa`: Alexa cannot complete an interactive
login, and the endpoint already performs Alexa request verification. HTTP Basic
auth remains active even with Access.

## 5. Connect Alexa

1. Open the Alexa Developer Console and follow
   [alexa-setup.md](alexa-setup.md).
2. Set the skill endpoint to `https://piano.example.com/alexa`.
3. Rebuild the interaction model and enable the skill in development.
4. Test in the simulator, then on the Echo device signed into the same Amazon
   account.
5. Confirm that a completed play appears in `/manage` and in
   `GET /api/v1/history`.

A physical Echo Dot has not been verified as part of this repository. Treat
device support as confirmed only after the deployed endpoint has passed the
steps above.

## 6. Data, backups, and restore

The named volumes are:

- `piano_data` → `/app/data` (SQLite database, WAL, and SHM files)
- `piano_backups` → `/app/backups` (backup output)

### Create a backup

The helper uses SQLite's online backup API, checkpoints WAL, verifies integrity,
and retains the newest 10 timestamped backups:

```bash
docker compose exec piano python scripts/backup_db.py
docker compose cp piano:/app/backups/. ./backups/
```

Copy the extracted files off the host (object storage, restic, rclone, etc.).
Do not back up a live database by copying the `.db`, `-wal`, and `-shm` files
individually.

Example nightly cron entry:

```cron
0 3 * * * cd /opt/piano-practice-assistant && docker compose exec -T piano python scripts/backup_db.py >> backups/backup.log 2>&1
```

### Restore a backup

Stop the app, replace the database inside the volume, remove stale WAL files,
then start it again:

```bash
docker compose stop piano

# Run as root only for this one-off restore. Backups are mode 0600 on the host,
# while the app runs as UID 10001, so the helper would otherwise be unable to
# read the file. The final chown hands the database back to the app user.
docker compose run --rm --user root \
  -v "$PWD/backups:/restore:ro" \
  --entrypoint sh piano -c \
  'cp /restore/piano-20260101-030000.db /app/data/piano.db && \
   rm -f /app/data/piano.db-wal /app/data/piano.db-shm && \
   chown 10001:10001 /app/data/piano.db'

docker compose start piano
docker compose ps
curl -fsS http://127.0.0.1:8000/health
```

Always restore into a stopped app so no WAL write is lost or replayed.

For a local (non-Docker) install, stop the server and copy the backup over
`data/piano.db`, removing `data/piano.db-wal` and `data/piano.db-shm` first.

### Reset the repertoire

There is intentionally no “reset everything” endpoint. To start over:

```bash
docker compose stop piano
docker compose run --rm --entrypoint sh piano -c \
  'rm -f /app/data/piano.db /app/data/piano.db-wal /app/data/piano.db-shm'
docker compose start piano
```

The database and schema are recreated on startup.

## 7. Upgrades

```bash
# Back up first.
docker compose exec piano python scripts/backup_db.py
docker compose cp piano:/app/backups/. ./backups/

git pull --ff-only
docker compose build --pull
docker compose up -d
docker compose ps
docker compose logs --tail=100 piano
```

This version creates tables with SQLAlchemy `create_all` and has no migration
framework. A future schema change that is not additive may require a manual
migration or restoring the pre-upgrade backup.

## 8. Operations and troubleshooting

| Symptom | Checks |
| --- | --- |
| Container exits at startup | `docker compose logs piano`; production configuration validation usually explains the reason. |
| Container is unhealthy | `curl http://127.0.0.1:8000/health`; check volume permissions and disk space. |
| Cloudflare returns 502 | Tunnel not connected, wrong service URL, or `piano` not healthy. Check `cloudflared` and `piano` logs. |
| `403 Invalid host header` | `ALLOWED_HOSTS` does not include the public hostname. Restart after editing `.env`. |
| Alexa endpoint 401 | Certificate/timestamp/skill-ID verification failed; check logs and server clock. |
| Management login loops | Credentials in `.env` changed but the container was not restarted. |
| Permission denied writing SQLite | Volume ownership changed; the container runs as UID 10001. Recreate the volume or fix ownership. |
| Slow or locked database | Keep exactly one worker. Never scale the `piano` service to multiple replicas. |
| `database is locked` | Long-running external process on the same SQLite file; stop it; check disk health. |

Useful commands:

```bash
docker compose ps
docker compose logs -f piano
docker compose exec piano python -c "import sqlite3; print(sqlite3.sqlite_version)"
docker compose exec piano python -m app.cli stats
docker volume inspect piano-practice-assistant_piano_data
```

## 9. Production checklist

- [ ] `ENVIRONMENT=production`
- [ ] Strong, unique `MANAGEMENT_PASSWORD` (12+ chars) and `API_KEY` (16+ chars)
- [ ] `ALEXA_VERIFY_SIGNATURE=true`
- [ ] Exact `ALEXA_SKILL_ID`
- [ ] `ALLOWED_HOSTS` set to the public hostname (required for `piano.service`)
- [ ] HTTPS enforced by Cloudflare (“Always Use HTTPS”) when a public hostname is used
- [ ] Only loopback listeners; router ports closed
- [ ] Cloudflare Tunnel healthy and DNS proxied (only needed for Alexa/web)
- [ ] `/health` returns 200 through the public hostname
- [ ] Management UI and API reject unauthenticated requests
- [ ] `/alexa` returns 401 for unsigned requests
- [ ] `TELEGRAM_BOT_TOKEN` and `TELEGRAM_ALLOWED_CHAT_IDS` configured
- [ ] `piano-telegram.service` healthy; unknown chats are rejected
- [ ] `/played` confirmation records exactly one play
- [ ] Backup job scheduled and a test restore completed
- [ ] NTP/clock synchronization enabled
- [ ] Alexa simulator and physical device tested before claiming device support

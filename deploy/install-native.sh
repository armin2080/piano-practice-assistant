#!/usr/bin/env bash
#
# Install the Piano Practice Assistant as native systemd services.
#
# Usage:
#   sudo deploy/install-native.sh
#
# Optional environment overrides:
#   RUN_USER=pi APP_PORT=8001 sudo -E deploy/install-native.sh
#
# This script does not install nginx or Docker. The Telegram bot uses outbound
# long polling, and the FastAPI process only listens on loopback. Cloudflare
# Tunnel can target the loopback port directly when Alexa is configured.

set -euo pipefail

if [[ ${EUID} -ne 0 ]]; then
  echo "Run this script with sudo." >&2
  exit 1
fi

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN_USER="${RUN_USER:-${SUDO_USER:-$(stat -c '%U' "$PROJECT_DIR")}}"
APP_PORT="${APP_PORT:-8001}"
PYTHON="$PROJECT_DIR/.venv/bin/python"
UVICORN="$PROJECT_DIR/.venv/bin/uvicorn"
ENV_FILE="$PROJECT_DIR/.env"

if [[ ! -f "$ENV_FILE" ]]; then
  echo "Missing $ENV_FILE. Copy .env.example to .env and set the secrets first." >&2
  exit 1
fi
if [[ ! -x "$PYTHON" || ! -x "$UVICORN" ]]; then
  echo "Missing the project virtualenv. Run: uv sync" >&2
  exit 1
fi

chmod 600 "$ENV_FILE"
install -d -m 0750 "$PROJECT_DIR/data" "$PROJECT_DIR/backups"
chown -R "$RUN_USER:$RUN_USER" "$PROJECT_DIR/data" "$PROJECT_DIR/backups"

render_unit() {
  local template="$1"
  local target="$2"
  sed \
    -e "s|@PROJECT_DIR@|$PROJECT_DIR|g" \
    -e "s|@RUN_USER@|$RUN_USER|g" \
    -e "s|@APP_PORT@|$APP_PORT|g" \
    "$template" >"$target"
  chmod 0644 "$target"
}

render_unit "$PROJECT_DIR/deploy/piano.service.template" /etc/systemd/system/piano.service
render_unit \
  "$PROJECT_DIR/deploy/piano-telegram.service.template" \
  /etc/systemd/system/piano-telegram.service

systemctl daemon-reload
systemctl enable piano.service
systemctl restart piano.service

health_url="http://127.0.0.1:${APP_PORT}/health"
for _ in $(seq 1 40); do
  if curl -fsS "$health_url" >/dev/null 2>&1; then
    break
  fi
  sleep 0.5
done

if ! curl -fsS "$health_url" >/dev/null 2>&1; then
  echo "The app did not become healthy. Recent logs:" >&2
  journalctl -u piano.service -n 40 --no-pager >&2 || true
  exit 1
fi

# The bot is optional until both a token and an allowlist are configured.
token="$(sed -n 's/^TELEGRAM_BOT_TOKEN=//p' "$ENV_FILE" | tail -1)"
chat_ids="$(sed -n 's/^TELEGRAM_ALLOWED_CHAT_IDS=//p' "$ENV_FILE" | tail -1)"
if [[ -n "$token" && -n "$chat_ids" ]]; then
  systemctl enable piano-telegram.service
  systemctl restart piano-telegram.service
  echo "Telegram bot enabled."
else
  systemctl disable --now piano-telegram.service >/dev/null 2>&1 || true
  echo "Telegram bot not started yet."
  echo "  1. Create a bot with @BotFather and put its token in .env as TELEGRAM_BOT_TOKEN."
  echo "  2. Send /start to the bot."
  echo "  3. Run: $PROJECT_DIR/.venv/bin/piano telegram-id"
  echo "  4. Put the chat ID in .env as TELEGRAM_ALLOWED_CHAT_IDS."
  echo "  5. Run: sudo systemctl enable --now piano-telegram.service"
fi

echo
systemctl --no-pager --full status piano.service | sed -n '1,12p' || true
echo
echo "Health: $health_url"
echo "Local web UI: http://127.0.0.1:${APP_PORT}/manage (Basic auth from .env)"
echo "Cloudflare ingress target for /alexa (optional): http://127.0.0.1:${APP_PORT}"
echo "The Telegram bot uses outbound long polling and needs no inbound port."

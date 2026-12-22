# Telegram bot

The Telegram bot is the day-to-day interface for the assistant. It uses the
same SQLite database and the same rotation engine as the HTTP API and the Alexa
skill, so a piece marked played from Telegram immediately affects every other
interface.

The bot uses **outbound long polling**. It does not need a public hostname, an
inbound port, a webhook, nginx, or Docker. Only the Alexa/API process needs a
public HTTPS endpoint, and that can be added later through the existing
Cloudflare Tunnel.

## 1. Create the bot

1. Open Telegram and start a chat with [@BotFather](https://t.me/BotFather).
2. Send `/newbot`, choose a name and a username, and copy the token.
3. Put the token in `.env`:

   ```dotenv
   TELEGRAM_BOT_TOKEN=123456789:AA...
   ```

   Never commit `.env`; it is already ignored by git.

## 2. Discover your chat ID

The bot is private. It only answers chat IDs on the allowlist, so the allowlist
must be filled before the long-running service starts.

Send `/start` (or any message) to your new bot, then run:

```bash
.venv/bin/piano telegram-id
```

Example output:

```
Bot: @my_piano_bot
Chats with pending messages:
  123456789  Armin (@armin)

Add the ID to TELEGRAM_ALLOWED_CHAT_IDS in .env, then restart piano-telegram.
```

Add the numeric ID to `.env`:

```dotenv
TELEGRAM_ALLOWED_CHAT_IDS=123456789
```

Multiple people or groups can be allowed with a comma-separated list. Group IDs
are negative numbers and work the same way.

The helper does not confirm or consume pending updates, so the first real poll
still receives the `/start` message.

## 3. Start the service

On this server, use the native installer:

```bash
sudo deploy/install-native.sh
```

If the app is already installed and only the bot configuration changed:

```bash
sudo systemctl enable --now piano-telegram.service
sudo systemctl status piano-telegram.service
```

For development, run it in the foreground:

```bash
.venv/bin/piano bot
```

## Commands

| Command | What it does |
| --- | --- |
| `/start` | Short introduction and quick start |
| `/help` | Full command list |
| `/next` | Show the current piece or choose the next one |
| `/played` | Ask for confirmation, then record the current piece as played |
| `/skip` | Skip the current piece without recording a play |
| `/add Title \| Composer` | Add a piece; the composer is optional |
| `/list [active\|archived\|all]` | List pieces with play counts and when each was last played |
| `/show ID` | Full details for one piece, with Archive/Restore and Delete buttons |
| `/edit ID field value` | Change a piece's title, composer, or notes |
| `/archive ID` | Stop recommending a piece but keep its history |
| `/restore ID` | Return an archived piece to the rotation |
| `/delete ID` | Permanently delete a piece after a confirmation |
| `/history [1-50]` | Show recent plays in UTC |
| `/stats` | Repertoire, cycle, and current-piece summary |
| `/whoami` | Show your chat ID |

Examples:

```text
/add Clair de Lune | Claude Debussy
/add Moonlight Sonata
/archive 4
/restore 4
```

## Browsing the repertoire

`/list` shows one compact line per piece with its play count and last play:

```text
Active pieces (4):
[1] Für Elise — Ludwig van Beethoven · 1 play, last 2026-12-22 15:01 UTC
[2] Prelude in C Major, BWV 846 · never played
[3] Clair de Lune — Claude Debussy · never played · archived

/show ID for details · /edit ID field value · /delete ID to remove
```

`/show ID` expands one piece and adds action buttons:

```text
[1] Für Elise
Composer: Ludwig van Beethoven
Notes: Pedal changes at bar 9
Status: active
Added: 2026-12-22
Plays: 1 play, last 2026-12-22 15:01 UTC
This cycle 1: played (2026-12-22 15:01 UTC)

Recent plays:
  2026-12-22 15:01 UTC
```

The buttons are **Archive** (or **Restore** for an archived piece) and
**Delete**. Delete still asks for a second confirmation.

## Editing a piece

`/edit ID field value` changes one field at a time. Fields are `title`,
`composer`, and `notes`; the value runs to the end of the message, so it may
contain spaces.

```text
/edit 3 title Clair de Lune (Suite bergamasque)
/edit 3 composer Claude Debussy
/edit 3 notes slow practice, bars 12-20
/edit 3 composer -        # '-' clears an optional field
```

`/edit ID` on its own shows the current values and the usage line. A title
cannot be cleared. Play counts and last-played times are derived from the play
history, so they are not editable: they only change by recording a play.

## Play confirmation

`/played` does not record anything immediately. It replies with the current
piece and two inline buttons:

- **Yes, I played it** records the play and shows the next piece.
- **Cancel** leaves the rotation unchanged.

This makes an explicit confirmation the only path that writes play history. The
confirmation button carries the song ID that was current when it was created. If
the rotation has moved on (for example, because Alexa or another Telegram user
acted first), pressing the old button is rejected as stale instead of recording
the wrong piece.

## Behaviour shared with the other interfaces

- Every active piece is recommended once per cycle.
- A skipped piece is not a play and is excluded until the next cycle or until
  every pending piece has been skipped.
- Archiving removes the piece from the current rotation but preserves its play
  history.
- A new piece joins the current cycle as pending.
- Completing the last pending piece starts a new cycle automatically.
- All timestamps are stored and displayed in UTC.

The rotation rules are described in [rotation.md](rotation.md).

## Security

- The bot token is a secret. It lives only in `.env` (mode `0600`).
- `TELEGRAM_ALLOWED_CHAT_IDS` is a hard allowlist. Unknown chats receive only
  their own chat ID and a private-bot notice; they cannot run commands.
- The bot refuses to start if the token or the allowlist is missing. It fails
  closed rather than running as an open bot.
- Bot API URLs contain the token, so client errors are sanitized before logging.
- The bot has no inbound listener. If the process is stopped, Telegram queues
  updates and delivers them after it restarts.
- Only one process may long-poll a bot token at a time. A second instance gets a
  `409 Conflict` and backs off.

## Troubleshooting

**`TELEGRAM_BOT_TOKEN is not set`** — add the token to `.env` and restart the
service.

**`TELEGRAM_ALLOWED_CHAT_IDS is empty`** — message the bot, run
`.venv/bin/piano telegram-id`, and add the ID.

**No chats found** — send `/start` to the bot first, then run the helper again.
Make sure you are messaging the bot whose token is in `.env`.

**`409 Conflict` in the journal** — another process is polling the same token.
Stop the duplicate (`systemctl status piano-telegram`, a foreground `piano bot`,
or another host) and keep one instance.

**The bot replies "this bot is private"** — the chat ID in that reply is the one
to add to `TELEGRAM_ALLOWED_CHAT_IDS`, then restart the service.

**Nothing happens after a restart** — check `journalctl -u piano-telegram -n 50`
and confirm the token/allowlist in `.env`. Environment changes require a
service restart.

<p align="center"><img src="https://raw.githubusercontent.com/lumantir/claude-plugin/main/lumantir/.claude-plugin/icon.png" width="96" alt="Lumantir"></p>

<h1 align="center">L U M A N T I R</h1>
<p align="center"><b>The whole world, live, in your chat.</b><br>We compute the future.</p>

<p align="center">
<a href="https://lumantir.com/en/agente/"><b>Get your key</b></a> ·
<a href="https://lumantir.com">lumantir.com</a> ·
<a href="#deploy-in-one-command">Deploy</a> ·
<a href="#commands">Commands</a> ·
<a href="#alerts">Alerts</a>
</p>

---

Ready-made bots for **Discord**, **Slack** and **Telegram**. Ask about the world with five slash commands, and get alerts in a channel when something serious happens where you care about.

```text
/world

L U M A N T I R
The world now

■■■□□ 🟡 Risk 3/5 elevated

Risk 3 of 5: elevated. Shipping slows near two straits. Slightly more war in 3 months (58%).

Levels
• Food (world): 7/10 high
• Sea traffic (Red Sea): 6/10 above normal
• Power (Europe): 3/10 normal

What to watch
• Red Sea crossings
• Oil above its 3-month range

The Oracle says
• Will oil close the month above 80? — 59% no (due 2026-12-31)

updated 2026-12-05 09:00 UTC · lumantir.com
```

```text
Alert in #world-watch

L U M A N T I R
🟠 Port closed by storm
Orange level · Coastal city, AA
2026-12-05 07:40 UTC · lumantir.com
```

*(Example output. Your numbers are live.)* On Discord every answer is a rich embed in the brand orange (alerts take the color of their level), and on Slack it is a Block Kit card.

## Commands

| Command | What you get |
|---|---|
| `/world` | The world right now: risk from 1 to 5, what to watch and the Oracle's next calls. |
| `/watch <region>` | A region in one message: tension, conflict, sky, sea and the last 24 hours. Try `hormuz`, `black sea`, `taiwan`, `red sea`, `baltic`, `europe`. |
| `/worry <topic>` | Should you worry? Dated forecasts, market arrows and the conflict outlook for a topic. |
| `/whatif <shock>` | What if a strait, a port or a canal closes? |
| `/briefing` | Today in 5 short answers: risk, hottest conflicts, markets, what to watch, the track record. |

Some sections (sky, sea, tension) come with the Agents plan. On other plans they show a 🔒 line and the rest of the answer still works.

## Deploy in one command

1. Get your key (`lum_...`) at **[lumantir.com/en/agente](https://lumantir.com/en/agente/)**.
2. Copy `.env.example` to `.env` and fill in the key plus the token of your platform ([below](#platform-setup)).
3. Start it:

```bash
docker compose --profile telegram up -d     # or: discord, slack
```

That is it. `make telegram` (or `make discord`, `make slack`) does the same.

Without Compose, a single container works too:

```bash
docker run -d --env-file .env -e BOT=telegram -v lumantir-data:/data ghcr.io/lumantir/lumantir-bots
```

> The `ghcr.io/lumantir/lumantir-bots` image is published from this repository soon. Until then, Compose builds it locally from the `Dockerfile` (or run `docker build -t ghcr.io/lumantir/lumantir-bots .`).

Without Docker (Python 3.10+):

```bash
pip install -r requirements.txt
export $(grep -v '^#' .env | xargs)     # or set the variables another way
BOT=telegram python -m lumantir_bots
```

## Platform setup

**Telegram.** Talk to [@BotFather](https://t.me/BotFather), send `/newbot` and put the token in `TELEGRAM_TOKEN`. For alerts, add the bot to a group or channel and set `TELEGRAM_ALERT_CHAT_ID` to its id (for channels, `@channelname` also works). The bot uses long polling, so no public URL is needed.

**Discord.** In the [Developer Portal](https://discord.com/developers/applications), create an application, add a Bot and copy its token to `DISCORD_TOKEN`. Invite it with the `bot` and `applications.commands` scopes and the *Send Messages* and *Embed Links* permissions. For alerts, set `DISCORD_ALERT_CHANNEL_ID` (right-click the channel → *Copy Channel ID*, with Developer Mode on). Slash commands can take a few minutes to show up the first time.

**Slack.** Create an app [from a manifest](https://api.slack.com/apps?new_app=1) and paste `slack-manifest.yml`. Then create an app-level token with the `connections:write` scope (`SLACK_APP_TOKEN`, `xapp-...`), install the app and copy the bot token (`SLACK_BOT_TOKEN`, `xoxb-...`). It runs in Socket Mode, so no public URL is needed. For alerts, set `SLACK_ALERT_CHANNEL` to a channel id or name.

## Alerts

When the alert channel of your platform is set, the bot checks the latest events every `ALERT_EVERY_MINUTES` and posts the new ones at or above `ALERT_MIN_LEVEL`.

| Variable | Default | Meaning |
|---|---|---|
| `ALERT_REGION` | (whole world) | `americas`, `europe`, `africa`, `middle east`, `asia`, `oceania`, `ocean`, or a place such as `hormuz` |
| `ALERT_COUNTRY` | | A country name or ISO code, used when no region is set |
| `ALERT_MIN_LEVEL` | `orange` | `green`, `yellow`, `orange` or `red` |
| `ALERT_EVERY_MINUTES` | `60` | Minimum `15`. 60 leaves room for commands on the entry plan |
| `STATE_PATH` | `/data/<bot>-state.json` | Where the bot remembers what it already posted |

The first check after a start only learns what is already there, so a restart never floods the channel. Posted events are remembered in a small JSON file (kept in the `lumantir-data` volume) for 3 days.

## Requests per day

Every check and every command is one or a few requests to Lumantir, and they count against your plan's daily requests (the entry plan has 50 a day and 5 a minute). Answers are cached for 5 minutes, so the same command asked twice costs nothing extra.

| What | Requests |
|---|---|
| Alerts every 30 min | 48 a day |
| Alerts every 60 min (default) | 24 a day |
| Alerts every 120 min | 12 a day |
| `/world` | 1 |
| `/worry` | 3 |
| `/whatif` | 2 to 3 |
| `/briefing` | 4 |
| `/watch` | 2 to 5 |

On the entry plan, if you also want room for commands, set `ALERT_EVERY_MINUTES=60` or more. When the day's requests run out, the bot says so politely and alerts resume after midnight UTC.

## How it works

`lumantir_bots/core.py` holds everything the three bots share: the commands, the result cache, the alert watcher and the formatting for each platform (embeds, Block Kit and HTML within each platform's length limits). `discord_bot.py`, `slack_bot.py` and `telegram_bot.py` only wire it to their chat library. `lumantir_bots/client.py` is a copy of the [lumantir](https://github.com/lumantir/lumantir-py) Python client.

Every call goes to `https://lumantir.com/mcp` over HTTPS with your key. Nothing else is collected.

## Development

```bash
pip install -r requirements-dev.txt
python -m pytest
```

The tests run against a local fake server; no key and no chat account needed. They cover the client, the formatting for each platform (structure, colors, length limits), the alert watcher and the command routing.

## License

MIT for this code. The answers belong to Lumantir and follow the [terms of use](https://lumantir.com/en/agente/#termos): personal or internal use, no resale, no model training.

---

<p align="center">
<a href="https://lumantir.com">lumantir.com</a> · <a href="https://x.com/Lumantir">X</a> · <a href="https://www.instagram.com/lumantirtech">Instagram</a> · <a href="https://www.youtube.com/@lumantir">YouTube</a>
</p>

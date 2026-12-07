"""Everything the three bots share, with no chat library imported here:

* `Commands` runs /world, /watch, /worry, /whatif and /briefing with a short result cache.
* `card_from` turns an answer into a neutral `Card`, which `discord_embed`, `slack_message` and `telegram_html` then
  render within each platform's length limits.
* `AlertWatcher` polls the latest events, remembers what it has already posted and returns only the new ones.

Only whitelisted fields of each answer are ever rendered.
"""
from __future__ import annotations

import html
import json
import logging
import math
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Mapping

from .client import (KEY_URL, AuthError, DataUnavailable, Lumantir, LumantirError, PlanError, RateLimitError, Report, World,
                     resolve_region)

log = logging.getLogger("lumantir_bots")

# ---------------------------------------------------------------------------------------------------------------- brand
BRAND = "L U M A N T I R"
TAGLINE = "We compute the future."
SITE_URL = "https://lumantir.com"
LOGO_URL = "https://raw.githubusercontent.com/lumantir/claude-plugin/main/lumantir/.claude-plugin/icon.png"
FOOTER = "lumantir.com · We compute the future."

BACKGROUND = 0x0F0E0D
INK = 0xFAFAF9
ORANGE = 0xF0A019   # the brand accent
GREEN = 0x3DD68C    # live
RED = 0xD8343A      # alert

RISK_COLORS = {1: 0x3DD68C, 2: 0xA3D977, 3: 0xF0A019, 4: 0xF0761A, 5: 0xD8343A}
RISK_DOTS = {1: "🟢", 2: "🟢", 3: "🟡", 4: "🟠", 5: "🔴"}

# Event levels, as the server sends them, from lowest to highest.
LEVELS = ("verde", "amarelo", "laranja", "vermelho")
LEVEL_NAMES = {"verde": "green", "amarelo": "yellow", "laranja": "orange", "vermelho": "red"}
LEVEL_COLORS = {"verde": GREEN, "amarelo": 0xF0A019, "laranja": 0xF0761A, "vermelho": RED}
LEVEL_DOTS = {"verde": "🟢", "amarelo": "🟡", "laranja": "🟠", "vermelho": "🔴"}

EVENT_REGIONS = ("americas", "europe", "africa", "middle_east", "asia", "oceania", "ocean")
# The Portuguese region ids the events tool used before (an old ALERT_REGION=oriente_medio keeps working).
OLD_EVENT_REGIONS = {"europa": "europe", "oriente_medio": "middle_east", "oceano": "ocean"}

# Platform limits.
DISCORD_TITLE, DISCORD_DESC, DISCORD_FIELD_NAME, DISCORD_FIELD_VALUE, DISCORD_FIELDS, DISCORD_TOTAL = 256, 4096, 256, 1024, 25, 6000
SLACK_HEADER, SLACK_SECTION, SLACK_FALLBACK, SLACK_BLOCKS = 150, 3000, 3000, 50
TELEGRAM_MAX = 4096

LOCKED_TEXT = "🔒 Comes with the Agents plan."


def hex_color(c: int) -> str:
    return f"#{c:06X}"


def clip(text: str, limit: int) -> str:
    """Cut text to `limit` characters, ending with an ellipsis when cut."""
    text = str(text or "")
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip().rstrip("\\") + "…"


def normalize_level(value) -> str | None:
    """'orange', 'Laranja', 'red'... -> the server's level name ('laranja'). Unknown -> None."""
    v = str(value or "").strip().lower()
    if v in LEVELS:
        return v
    for pt, en in LEVEL_NAMES.items():
        if v == en:
            return pt
    return None


def level_rank(value) -> int:
    lv = normalize_level(value)
    return LEVELS.index(lv) if lv else -1


def risk_bar(level: int | None, of: int = 5) -> str:
    if level is None:
        return "□" * of
    n = max(0, min(int(level), of))
    return "■" * n + "□" * (of - n)


def chance_side(pct) -> str:
    """Always the likely side: 41 -> '59% no', 62 -> '62% yes'."""
    if pct is None:
        return "—"
    p = float(pct)
    p = int(p) if p == int(p) else round(p, 1)
    return f"{p}% yes" if p >= 50 else f"{round(100 - p, 1) if isinstance(p, float) else 100 - p}% no"


# ---------------------------------------------------------------------------------------------------------------- settings
@dataclass
class Settings:
    api_key: str = ""
    base_url: str | None = None
    alert_region: str | None = None
    alert_country: str | None = None
    alert_min_level: str = "laranja"
    alert_every_minutes: int = 60
    state_path: str = "lumantir-state.json"
    cache_seconds: int = 300

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        env = os.environ if env is None else env

        def get(name):
            v = str(env.get(name) or "").strip()
            return v or None

        try:
            every = int(get("ALERT_EVERY_MINUTES") or 60)
        except ValueError:
            every = 60
        return cls(api_key=get("LUMANTIR_API_KEY") or "", base_url=get("LUMANTIR_URL"),
                   alert_region=get("ALERT_REGION"), alert_country=get("ALERT_COUNTRY"),
                   alert_min_level=normalize_level(get("ALERT_MIN_LEVEL") or "orange") or "laranja",
                   alert_every_minutes=max(15, every), state_path=get("STATE_PATH") or "lumantir-state.json")

    def client(self, **kw) -> Lumantir:
        return Lumantir(self.api_key, base_url=self.base_url, language="en", **kw)


def requests_per_day(every_minutes: int) -> int:
    return math.ceil(24 * 60 / max(1, every_minutes))


# ---------------------------------------------------------------------------------------------------------------- commands
class CommandError(Exception):
    """A command used the wrong way. The message is ready to show."""


COMMANDS = {
    "world": ("", "The world right now: risk from 1 to 5, what to watch and the next calls."),
    "watch": ("region", "A region in one message: tension, conflict, sky, sea and the last 24 hours."),
    "worry": ("topic", "Should you worry? Forecasts, market arrows and the conflict outlook for a topic."),
    "whatif": ("shock", "What if a strait, a port or a canal closes?"),
    "briefing": ("", "Today in 5 short answers."),
}
EXAMPLES = {"watch": "/watch hormuz", "worry": "/worry oil", "whatif": "/whatif Hormuz closes for 14 days"}
MAX_ARG = 100


def help_text() -> str:
    lines = [f"/{name}{' <' + arg + '>' if arg else ''} — {desc}" for name, (arg, desc) in COMMANDS.items()]
    return "\n".join(lines)


def parse_command(text: str) -> tuple[str, str]:
    """'/watch@LumantirBot  black sea' -> ('watch', 'black sea')."""
    text = str(text or "").strip()
    m = re.match(r"^/?([A-Za-z_]+)(?:@\S+)?\s*(.*)$", text, re.S)
    if not m:
        return "", ""
    return m.group(1).lower(), re.sub(r"\s+", " ", m.group(2)).strip()


class TTLCache:
    def __init__(self, ttl: float = 300, clock: Callable[[], float] = time.monotonic, max_items: int = 128):
        self.ttl, self.clock, self.max_items = ttl, clock, max_items
        self._items: dict = {}

    def get(self, key):
        hit = self._items.get(key)
        if hit and self.clock() - hit[0] < self.ttl:
            return hit[1]
        self._items.pop(key, None)
        return None

    def set(self, key, value) -> None:
        if len(self._items) >= self.max_items:
            self._items.pop(next(iter(self._items)))
        self._items[key] = (self.clock(), value)


class Commands:
    """Routes a command to the client and caches the answer for a few minutes (it saves daily requests)."""

    def __init__(self, client: Lumantir, cache_seconds: float = 300, clock: Callable[[], float] = time.monotonic):
        self.client = client
        self.cache = TTLCache(cache_seconds, clock)

    def run(self, name: str, arg: str = "") -> World | Report:
        name = str(name or "").strip().lstrip("/").lower()
        arg = re.sub(r"\s+", " ", str(arg or "")).strip()[:MAX_ARG]
        if name not in COMMANDS:
            raise CommandError("Unknown command. Try:\n" + help_text())
        needs = COMMANDS[name][0]
        if needs and not arg:
            raise CommandError(f"Tell me the {needs}. For example: {EXAMPLES[name]}")
        key = (name, arg.lower())
        hit = self.cache.get(key)
        if hit is not None:
            return hit
        c = self.client
        result = {"world": lambda: c.now(), "watch": lambda: c.watch(arg), "worry": lambda: c.worry(arg),
                  "whatif": lambda: c.whatif(arg), "briefing": lambda: c.briefing()}[name]()
        self.cache.set(key, result)
        return result

    def run_text(self, text: str) -> World | Report:
        name, arg = parse_command(text)
        return self.run(name, arg)


def error_text(exc: BaseException) -> str:
    """A short, friendly sentence for any failure."""
    if isinstance(exc, (CommandError, AuthError, PlanError, RateLimitError, DataUnavailable)):
        return str(exc)
    if isinstance(exc, LumantirError):
        log.warning("lumantir: %s", exc)
        return "Lumantir could not answer right now. Try again in a minute."
    log.exception("unexpected error", exc_info=exc)
    return "Something went wrong on our side. Try again in a minute."


# ---------------------------------------------------------------------------------------------------------------- cards
@dataclass
class Block:
    title: str
    text: str = ""
    points: list[str] = field(default_factory=list)
    locked: bool = False


@dataclass
class Card:
    """A platform-neutral answer: what every renderer works from."""
    title: str
    headline: str
    color: int = ORANGE
    risk: int | None = None
    risk_of: int = 5
    risk_name: str = ""
    blocks: list[Block] = field(default_factory=list)
    updated_at: str | None = None


def _forecast_line(question: str, pct, due) -> str:
    return f"{question} — {chance_side(pct)} (due {due or '?'})"


_ISO = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})")


def tidy(text: str) -> str:
    """Timestamps inside a sentence read as '2026-12-05 07:40 UTC'."""
    return _ISO.sub(lambda m: pretty_time(m.group(0)), str(text or ""))


def card_from(result: World | Report) -> Card:
    card = _card_from(result)
    card.headline = tidy(card.headline)
    for b in card.blocks:
        b.text, b.points = tidy(b.text), [tidy(p) for p in b.points]
    return card


def _card_from(result: World | Report) -> Card:
    if isinstance(result, World):
        blocks = []
        if result.levels:
            blocks.append(Block("Levels", points=[f"{x.name} ({x.where}): {_num(x.level)}/10 {x.label}".strip()
                                                   for x in result.levels if x.name][:5]))
        if result.watch:
            blocks.append(Block("What to watch", points=list(result.watch)))
        if result.forecasts:
            blocks.append(Block("The Oracle says", points=[_forecast_line(f.question, f.chance_pct, f.due) for f in result.forecasts[:3]]))
        lvl = result.risk_level if isinstance(result.risk_level, int) else None
        return Card("The world now", result.answer, RISK_COLORS.get(lvl, ORANGE), lvl, result.risk_of or 5, result.risk_name,
                    blocks, result.updated_at)
    titles = {"watch": f"Watching {result.subject}", "worry": f"Should you worry about {result.subject}?",
              "whatif": f"What if: {result.subject}", "briefing": f"Briefing · {result.subject}"}
    blocks = []
    for s in result.sections:
        if s.locked:
            blocks.append(Block(s.title, LOCKED_TEXT, locked=True))
            continue
        text = "" if s.text == result.headline else s.text
        if text or s.points:
            blocks.append(Block(s.title, text, list(s.points)))
    return Card(titles.get(result.kind, result.subject), result.headline, ORANGE, blocks=blocks, updated_at=result.updated_at)


def _num(v) -> str:
    if isinstance(v, float) and v == int(v):
        return str(int(v))
    return "?" if v is None else str(v)


def pretty_time(value: str | None) -> str:
    """'2026-12-05T07:40:00+00:00' -> '2026-12-05 07:40 UTC'. Anything else is returned as it came."""
    if not value:
        return ""
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    except ValueError:
        return str(value)


def _timestamp(value: str | None, now: datetime | None = None) -> str:
    if value:
        try:
            return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(timezone.utc).isoformat()
        except ValueError:
            pass
    return (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()


# ---------------------------------------------------------------------------------------------------------------- Discord
_DISCORD_MD = re.compile(r"([\\*_~`|>])")


def discord_escape(text: str) -> str:
    return _DISCORD_MD.sub(r"\\\1", str(text or ""))


def _discord_frame(title: str, description: str, color: int, timestamp: str) -> dict:
    return {"title": clip(title, DISCORD_TITLE), "url": SITE_URL, "description": clip(description, DISCORD_DESC), "color": color,
            "author": {"name": BRAND, "icon_url": LOGO_URL, "url": SITE_URL},
            "footer": {"text": FOOTER, "icon_url": LOGO_URL}, "timestamp": timestamp, "fields": []}


def discord_size(embed: dict) -> int:
    n = len(embed.get("title", "")) + len(embed.get("description", "")) + len(embed["author"]["name"]) + len(embed["footer"]["text"])
    return n + sum(len(f["name"]) + len(f["value"]) for f in embed.get("fields", []))


def discord_embed(card: Card, now: datetime | None = None) -> dict:
    """A dict for `discord.Embed.from_dict`, within Discord's limits."""
    desc = discord_escape(card.headline)
    if card.risk is not None:
        desc = f"{risk_bar(card.risk, card.risk_of)}  {RISK_DOTS.get(card.risk, '')} **Risk {card.risk}/{card.risk_of} {discord_escape(card.risk_name)}**\n\n{desc}"
    e = _discord_frame(card.title, desc, card.color, _timestamp(card.updated_at, now))
    for b in card.blocks[:DISCORD_FIELDS]:
        lines = ([discord_escape(b.text)] if b.text else []) + [f"• {discord_escape(p)}" for p in b.points]
        e["fields"].append({"name": clip(b.title, DISCORD_FIELD_NAME), "value": clip("\n".join(lines) or "—", DISCORD_FIELD_VALUE),
                            "inline": False})
    while e["fields"] and discord_size(e) > DISCORD_TOTAL:
        e["fields"].pop()
    if discord_size(e) > DISCORD_TOTAL:
        e["description"] = clip(e["description"], DISCORD_TOTAL - discord_size({**e, "description": ""}))
    return e


def discord_alert(ev: "Event", now: datetime | None = None) -> dict:
    lv = ev.level or ""
    where = ", ".join(x for x in (ev.place, ev.country) if x)
    desc = f"{LEVEL_DOTS.get(lv, '⚪')} **{ev.level_name.capitalize()} level**" + (f" · {discord_escape(where)}" if where else "")
    return _discord_frame(ev.title, desc, LEVEL_COLORS.get(lv, ORANGE), _timestamp(ev.when, now))


def discord_error(text: str) -> dict:
    e = _discord_frame("Lumantir", discord_escape(text), RED, _timestamp(None))
    return e


# ---------------------------------------------------------------------------------------------------------------- Slack
def slack_escape(text: str) -> str:
    return str(text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _slack_brand() -> dict:
    return {"type": "context", "elements": [{"type": "image", "image_url": LOGO_URL, "alt_text": "Lumantir"},
                                            {"type": "mrkdwn", "text": f"*{BRAND}*"}]}


def _slack_footer(updated_at: str | None) -> dict:
    tail = f"updated {pretty_time(updated_at)} · " if updated_at else ""
    return {"type": "context", "elements": [{"type": "mrkdwn", "text": slack_escape(f"{tail}{FOOTER}")}]}


def _slack_section(text: str) -> dict:
    return {"type": "section", "text": {"type": "mrkdwn", "text": clip(text, SLACK_SECTION)}}


def slack_message(card: Card) -> dict:
    """Keyword arguments for `chat_postMessage` / `respond`: text (fallback), blocks and a colored attachment."""
    top = slack_escape(card.headline)
    if card.risk is not None:
        top = f"{risk_bar(card.risk, card.risk_of)}  *Risk {card.risk}/{card.risk_of} {slack_escape(card.risk_name)}*\n{top}"
    inner = [_slack_section(top)]
    for b in card.blocks:
        lines = [f"*{slack_escape(b.title)}*"] + ([slack_escape(b.text)] if b.text else []) + [f"• {slack_escape(p)}" for p in b.points]
        inner.append(_slack_section("\n".join(lines)))
    inner = inner[: SLACK_BLOCKS - 1] + [_slack_footer(card.updated_at)]
    return {"text": clip(slack_escape(f"{card.title}: {card.headline}"), SLACK_FALLBACK),
            "blocks": [_slack_brand(), {"type": "header", "text": {"type": "plain_text", "text": clip(card.title, SLACK_HEADER), "emoji": True}}],
            "attachments": [{"color": hex_color(card.color), "blocks": inner}]}


def slack_alert(ev: "Event") -> dict:
    lv = ev.level or ""
    where = ", ".join(x for x in (ev.place, ev.country) if x)
    body = f"{LEVEL_DOTS.get(lv, '⚪')} *{ev.level_name.capitalize()} level*" + (f" · {slack_escape(where)}" if where else "")
    return {"text": clip(slack_escape(f"{ev.level_name.capitalize()} alert: {ev.title}"), SLACK_FALLBACK),
            "blocks": [_slack_brand(), {"type": "header", "text": {"type": "plain_text", "text": clip(ev.title, SLACK_HEADER), "emoji": True}}],
            "attachments": [{"color": hex_color(LEVEL_COLORS.get(lv, ORANGE)), "blocks": [_slack_section(body), _slack_footer(ev.when)]}]}


def slack_error(text: str) -> dict:
    return {"text": clip(slack_escape(text), SLACK_FALLBACK), "blocks": [_slack_brand(), _slack_section(slack_escape(text))]}


# ---------------------------------------------------------------------------------------------------------------- Telegram
def tg(text: str, limit: int = 1000) -> str:
    """Clip first, then escape, so an HTML entity is never cut in half."""
    return html.escape(clip(text, limit), quote=False)


def _join_within(lines: list[str], limit: int) -> str:
    out, size = [], 0
    for line in lines:
        add = len(line) + (1 if out else 0)
        if size + add > limit - 2:
            out.append("…")
            break
        out.append(line)
        size += add
    return "\n".join(out)


def telegram_html(card: Card) -> str:
    """HTML for `parse_mode="HTML"`, at most 4096 characters."""
    lines = [f"<b>{BRAND}</b>", f"<b>{tg(card.title, 200)}</b>", ""]
    if card.risk is not None:
        lines += [f"{risk_bar(card.risk, card.risk_of)} {RISK_DOTS.get(card.risk, '')} <b>Risk {card.risk}/{card.risk_of} {tg(card.risk_name, 40)}</b>", ""]
    lines += [tg(card.headline, 1500)]
    for b in card.blocks:
        lines += ["", f"<b>{tg(b.title, 120)}</b>"]
        if b.text:
            lines.append(tg(b.text, 1000))
        lines += [f"• {tg(p, 400)}" for p in b.points]
    tail = f"updated {pretty_time(card.updated_at)} · " if card.updated_at else ""
    footer = f'<i>{tg(tail)}<a href="{SITE_URL}">lumantir.com</a></i>'
    body = _join_within(lines, TELEGRAM_MAX - len(footer) - 2)
    return f"{body}\n\n{footer}"


def telegram_alert(ev: "Event") -> str:
    lv = ev.level or ""
    where = ", ".join(x for x in (ev.place, ev.country) if x)
    lines = [f"<b>{BRAND}</b>", f"{LEVEL_DOTS.get(lv, '⚪')} <b>{tg(ev.title, 300)}</b>",
             f"{ev.level_name.capitalize()} level" + (f" · {tg(where, 200)}" if where else ""),
             f'<i>{tg(pretty_time(ev.when))} · <a href="{SITE_URL}">lumantir.com</a></i>']
    return "\n".join(lines)


def telegram_error(text: str) -> str:
    return f"<b>{BRAND}</b>\n{tg(text, 1000)}"


# ---------------------------------------------------------------------------------------------------------------- events and alerts
@dataclass(frozen=True)
class Event:
    title: str
    when: str
    place: str = ""
    country: str = ""
    level: str | None = None   # server level name: verde, amarelo, laranja, vermelho

    @property
    def key(self) -> str:
        return f"{self.when}|{self.title}"

    @property
    def level_name(self) -> str:
        return LEVEL_NAMES.get(self.level or "", "unrated")

    def to_dict(self) -> dict:
        return {"title": self.title, "when": self.when, "place": self.place, "country": self.country, "level": self.level_name}


def parse_events(data: dict) -> list[Event]:
    """Only the fields we show: title, when, place, country, level."""
    out = []
    for e in (data or {}).get("eventos") or []:
        if not isinstance(e, dict) or not str(e.get("titulo") or "").strip():
            continue
        out.append(Event(title=str(e["titulo"]).strip(), when=str(e.get("quando") or ""), place=str(e.get("lugar") or "").strip(),
                         country=str(e.get("pais") or "").strip(), level=normalize_level(e.get("nivel"))))
    return out


def event_filter(region: str | None, country: str | None) -> dict:
    """ALERT_REGION / ALERT_COUNTRY -> arguments for the events tool."""
    if region:
        r = region.strip().lower().replace(" ", "_")
        r = OLD_EVENT_REGIONS.get(r, r)
        if r in EVENT_REGIONS:
            return {"region": r}
        ev = resolve_region(region).get("events")
        if ev:
            return {"region": ev}
        return {"country": region.strip()}
    if country:
        return {"country": country.strip()}
    return {}


class AlertWatcher:
    """Polls the latest events and returns only the ones not posted before, at or above the minimum level.

    The first poll only learns what is already there (so a restart never floods the channel). Seen events are kept
    in a small JSON file and forgotten after `keep_hours`.
    """

    def __init__(self, client: Lumantir, state_path: str | os.PathLike, *, region: str | None = None, country: str | None = None,
                 min_level: str = "laranja", every_minutes: int = 60, keep_hours: int = 72, hours: int = 24, limit: int = 20,
                 clock: Callable[[], float] = time.time):
        self.client = client
        self.path = Path(state_path)
        self.filter = event_filter(region, country)
        self.min_level = normalize_level(min_level) or "laranja"
        self.every_minutes = max(15, int(every_minutes or 60))
        self.keep_seconds = keep_hours * 3600
        self.hours, self.limit, self.clock = hours, max(1, min(int(limit), 20)), clock
        self.state = self._load()

    @classmethod
    def from_settings(cls, client: Lumantir, s: Settings, **kw) -> "AlertWatcher":
        return cls(client, s.state_path, region=s.alert_region, country=s.alert_country, min_level=s.alert_min_level,
                   every_minutes=s.alert_every_minutes, **kw)

    @property
    def interval_seconds(self) -> int:
        return self.every_minutes * 60

    def query(self) -> dict:
        return {"hours": self.hours, "limit": self.limit, "level": LEVEL_NAMES[self.min_level], **self.filter}

    # -------------------------------------------------------------- state
    def _load(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(d, dict) and isinstance(d.get("seen"), dict):
                return {"primed": bool(d.get("primed")), "seen": {str(k): float(v) for k, v in d["seen"].items()}}
        except (OSError, ValueError, TypeError):
            pass
        return {"primed": False, "seen": {}}

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp.write_text(json.dumps({"version": 1, **self.state}, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError as e:
            log.warning("could not save alert state to %s: %s", self.path, e)

    # -------------------------------------------------------------- poll
    def poll(self) -> list[Event]:
        """One request. Returns the new events, oldest first. Failures are logged and return []."""
        try:
            data = self.client.call("events", **self.query())
        except LumantirError as e:
            log.warning("alerts: %s", e)
            return []
        floor = LEVELS.index(self.min_level)
        events = [e for e in parse_events(data) if level_rank(e.level) >= floor]
        now = self.clock()
        seen = self.state["seen"]
        new = [e for e in events if e.key not in seen]
        for e in events:
            seen.setdefault(e.key, now)
        for k in [k for k, t in seen.items() if now - t > self.keep_seconds]:
            del seen[k]
        first = not self.state["primed"]
        self.state["primed"] = True
        self._save()
        if first:
            return []
        return sorted(new, key=lambda e: e.when)

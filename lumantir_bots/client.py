"""Vendored from lumantir-py (MIT). The Lumantir client: one HTTPS POST per call to the Lumantir MCP endpoint, authenticated with your `lum_...` key."""
from __future__ import annotations

import itertools
import json
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from . import __version__

SKIP_SECONDS = 6 * 3600
DEFAULT_URL = "https://lumantir.com/mcp"
KEY_URL = "https://lumantir.com/en/agente/"
PROTOCOL_VERSION = "2025-06-18"


# ---------------------------------------------------------------------------------------------------------------- errors
class LumantirError(Exception):
    """Anything that kept Lumantir from answering."""


class AuthError(LumantirError):
    """Missing, invalid or revoked key."""


class PlanError(LumantirError):
    """The tool is not part of your plan."""


class RateLimitError(LumantirError):
    """Too many requests for now. `retry_after` is in seconds, when known."""

    def __init__(self, message: str, retry_after: int | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class ToolUnavailable(LumantirError):
    """The server does not offer this tool (yet)."""


class DataUnavailable(LumantirError):
    """This piece of data is not available right now."""


MSG_NO_KEY = f"No Lumantir key. Get yours at {KEY_URL} and set LUMANTIR_API_KEY."
MSG_BAD_KEY = f"This Lumantir key is invalid or revoked. Get a new one at {KEY_URL}"
MSG_UNAVAILABLE = "This Lumantir data is not available right now. Try again in a few minutes."
MSG_PLAN = "This part needs the Agents plan. See the plans at " + KEY_URL
MSG_RATE = "Lumantir asks you to slow down a little. Try again in a minute."
WHATIF_NOTE = "These are the Oracle's closest forecasts. The full what-if simulation runs on lumantir.com."
MSG_DAY = "This key has used today's requests. The limit resets at midnight UTC. More room: " + KEY_URL


def _classify(text: str, retry_after: int | None) -> LumantirError:
    t = text.lower()
    if "paid plan" in t or "planos pagos" in t:
        return PlanError(MSG_PLAN)
    if "today's" in t or "de hoje" in t:
        return RateLimitError(MSG_DAY, retry_after)
    if "too many" in t or "muitos pedidos" in t or "slowed" in t or "ritmo reduzido" in t:
        return RateLimitError(MSG_RATE, retry_after)
    if "unknown tool" in t or "not found" in t:
        return ToolUnavailable(text)
    return LumantirError(text)


# ---------------------------------------------------------------------------------------------------------------- results
@dataclass
class Section:
    """One block of an answer: a title, the ready-made sentence and a few short points."""
    key: str
    title: str
    text: str = ""
    points: list[str] = field(default_factory=list)
    locked: bool = False  # True when the plan does not include it

    def to_dict(self) -> dict:
        return {"key": self.key, "title": self.title, "text": self.text, "points": self.points, "locked": self.locked}


@dataclass
class Report:
    """What `watch`, `worry`, `whatif` and `briefing` return."""
    kind: str
    subject: str
    headline: str
    sections: list[Section] = field(default_factory=list)
    updated_at: str | None = None

    def to_dict(self) -> dict:
        return {"kind": self.kind, "subject": self.subject, "headline": self.headline, "updated_at": self.updated_at,
                "sections": [s.to_dict() for s in self.sections]}


@dataclass
class Forecast:
    question: str
    due: str | None = None
    chance_pct: float | None = None
    area: str | None = None

    def to_dict(self) -> dict:
        return {"question": self.question, "due": self.due, "chance_pct": self.chance_pct, "area": self.area}


# English names for the levels of life (the server sends short ids). Unknown ids are never shown raw.
LEVEL_NAMES = {"guerra": "War", "calor": "Heat", "co2": "CO2", "dengue": "Dengue", "violencia": "Violence", "terremotos": "Earthquakes",
               "medo": "Fear", "hackers": "Cyberattacks", "inflacao": "Inflation", "dolar": "Dollar", "alimentos": "Food",
               "food": "Food", "sea": "Sea traffic", "power": "Power"}
PLACE_NAMES = {"mundo": "world", "br": "Brazil", "brasil": "Brazil"}


@dataclass
class Level:
    id: str
    level: float | None
    label: str
    where: str

    @property
    def name(self) -> str:
        return LEVEL_NAMES.get(self.id.lower(), "")

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "level": self.level, "label": self.label, "where": self.where}


@dataclass
class World:
    """What `now()` returns: the state of the world right now."""
    answer: str
    risk_level: int | None
    risk_name: str
    risk_of: int
    updated_at: str | None
    why: list[str] = field(default_factory=list)
    title: str = ""
    summary: str = ""
    watch: list[str] = field(default_factory=list)
    forecasts: list[Forecast] = field(default_factory=list)
    levels: list[Level] = field(default_factory=list)
    war_arrow: str | None = None
    war_chance_pct: float | None = None

    def to_dict(self) -> dict:
        return {"answer": self.answer, "risk": {"level": self.risk_level, "name": self.risk_name, "of": self.risk_of},
                "updated_at": self.updated_at, "why": self.why, "title": self.title, "summary": self.summary,
                "watch": self.watch, "forecasts": [f.to_dict() for f in self.forecasts],
                "levels": [x.to_dict() for x in self.levels], "war_3_months": {"arrow": self.war_arrow, "chance_pct": self.war_chance_pct}}


# ---------------------------------------------------------------------------------------------------------------- regions
# Friendly names accepted by `watch`. Each maps to the names the tools understand.
REGIONS: dict[str, dict[str, str]] = {
    "hormuz": {"area": "ormuz", "tension": "golfo_persico", "events": "oriente_medio"},
    "strait of hormuz": {"area": "ormuz", "tension": "golfo_persico", "events": "oriente_medio"},
    "persian gulf": {"area": "golfo_persico", "tension": "golfo_persico", "events": "oriente_medio"},
    "gulf": {"area": "golfo_persico", "tension": "golfo_persico", "events": "oriente_medio"},
    "red sea": {"area": "mar_vermelho", "events": "oriente_medio"},
    "bab el mandeb": {"area": "bab_el_mandeb", "events": "oriente_medio"},
    "bab-el-mandeb": {"area": "bab_el_mandeb", "events": "oriente_medio"},
    "suez": {"area": "suez", "events": "oriente_medio"},
    "black sea": {"area": "mar_negro", "tension": "mar_negro", "events": "europa"},
    "bosphorus": {"area": "bosforo", "tension": "mar_negro", "events": "europa"},
    "baltic": {"area": "baltico_leste", "tension": "baltico", "events": "europa"},
    "baltic sea": {"area": "baltico_leste", "tension": "baltico", "events": "europa"},
    "taiwan": {"area": "Taiwan", "tension": "taiwan", "country": "Taiwan", "events": "asia"},
    "taiwan strait": {"area": "Taiwan", "tension": "taiwan", "country": "Taiwan", "events": "asia"},
    "malacca": {"area": "malaca", "events": "asia"},
    "panama": {"area": "panama", "country": "Panama", "events": "americas"},
    "panama canal": {"area": "panama", "events": "americas"},
    "middle east": {"events": "oriente_medio"},
    "europe": {"events": "europa"},
    "africa": {"events": "africa"},
    "asia": {"events": "asia"},
    "oceania": {"events": "oceania"},
    "americas": {"events": "americas"},
    "ocean": {"events": "oceano"},
}


def resolve_region(region: str) -> dict[str, str]:
    """A region name in plain words -> the names each tool understands. Unknown names are tried as a country/area."""
    key = re.sub(r"\s+", " ", region.strip().lower())
    if key in REGIONS:
        return dict(REGIONS[key])
    return {"area": region.strip(), "tension": region.strip(), "country": region.strip()}


def _points(items, limit: int = 4) -> list[str]:
    return [str(x).strip() for x in (items or []) if str(x or "").strip()][:limit]


# ---------------------------------------------------------------------------------------------------------------- client
class Lumantir:
    """Talk to Lumantir with your key.

        from lumantir import Lumantir
        lm = Lumantir()            # reads LUMANTIR_API_KEY
        print(lm.now().answer)
    """

    def __init__(self, api_key: str | None = None, *, base_url: str | None = None, timeout: float = 30.0,
                 language: str = "en", transport: httpx.BaseTransport | None = None):
        self.api_key = (api_key or os.environ.get("LUMANTIR_API_KEY") or "").strip()
        self.base_url = (base_url or os.environ.get("LUMANTIR_URL") or DEFAULT_URL).rstrip("/")
        self.language = "pt" if language == "pt" else "en"
        self._ids = itertools.count(1)
        self._skip: dict[str, float] = {}  # tools refused by the plan or missing on the server, and when
        self._http = httpx.Client(timeout=timeout, transport=transport,
                                  headers={"User-Agent": f"lumantir-bots/{__version__}"})

    def close(self) -> None:
        self._http.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ------------------------------------------------------------------ low level
    def call(self, tool: str, **arguments: Any) -> dict:
        """Call one Lumantir tool and return its JSON answer (raw field names, as the server sends them)."""
        if not self.api_key:
            raise AuthError(MSG_NO_KEY)
        args = {k: v for k, v in arguments.items() if v is not None}
        args.setdefault("lingua", self.language)
        body = {"jsonrpc": "2.0", "id": next(self._ids), "method": "tools/call", "params": {"name": tool, "arguments": args}}
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": PROTOCOL_VERSION,
                   "Accept-Language": self.language}
        try:
            r = self._http.post(self.base_url, json=body, headers=headers)
        except httpx.HTTPError as e:
            raise LumantirError(f"Could not reach Lumantir: {e}") from e
        retry = _int(r.headers.get("retry-after"))
        if r.status_code == 401:
            raise AuthError(MSG_BAD_KEY)
        if r.status_code == 429:
            raise RateLimitError(MSG_RATE, retry)
        if r.status_code >= 400:
            raise LumantirError(f"Lumantir answered HTTP {r.status_code}.")
        msg = _parse_body(r)
        if msg.get("error"):
            err = msg["error"]
            text = str(err.get("message") or err)
            if err.get("code") in (-32601, -32602) and tool.lower() in text.lower():
                raise ToolUnavailable(text)
            raise _classify(text, retry)
        res = msg.get("result") or {}
        text = "".join(c.get("text", "") for c in res.get("content") or [] if c.get("type") == "text")
        if res.get("isError"):
            raise _classify(text, retry)
        data = res.get("structuredContent")
        if not isinstance(data, dict) or not data:
            try:
                data = json.loads(text)
            except ValueError:
                data = {"resposta": text}
        if not isinstance(data, dict):
            data = {"resposta": str(data)}
        if data.get("erro") and not data.get("resposta"):
            raise DataUnavailable(MSG_UNAVAILABLE)
        return data

    def _try(self, tool: str, **arguments) -> tuple[dict | None, bool]:
        """(answer, locked). Plan refusals become locked sections instead of failing the whole report."""
        if self._skipped(tool):
            return None, True
        try:
            return self.call(tool, **arguments), False
        except PlanError:
            self._skip[tool] = time.monotonic()
            return None, True
        except DataUnavailable:
            return None, False

    def _soft(self, tool: str, **arguments) -> dict:
        """One part of a report: missing data or a plan refusal leaves that part out instead of failing the report."""
        return self._try(tool, **arguments)[0] or {}

    def _skipped(self, tool: str) -> bool:
        """A tool the plan refused (or the server lacks) is not asked again for a few hours: it saves your requests."""
        t = self._skip.get(tool)
        return t is not None and time.monotonic() - t < SKIP_SECONDS

    # ------------------------------------------------------------------ the five commands
    def now(self) -> World:
        """The state of the world right now: risk from 1 to 5, the day's brief and what to watch."""
        d = self.call("estado_do_mundo")
        risk = d.get("risco") or {}
        brief = d.get("resumo_do_dia") or {}
        war = d.get("guerra_no_mundo_3_meses") or {}
        levels = (d.get("niveis_da_vida") or {}).get("itens") or []
        return World(
            answer=d.get("resposta", ""), risk_level=risk.get("nivel"), risk_name=str(risk.get("nome") or ""),
            risk_of=int(risk.get("de") or 5), updated_at=d.get("atualizado_em"), why=_points(d.get("porque"), 5),
            title=str(brief.get("titulo") or ""), summary=str(brief.get("texto") or ""), watch=_points(brief.get("o_que_observar"), 3),
            forecasts=[Forecast(question=p.get("pergunta", ""), due=p.get("vence_em"), chance_pct=p.get("chance_pct"), area=p.get("area"))
                       for p in brief.get("previsoes") or []],
            levels=[Level(id=str(x.get("id") or ""), level=x.get("nivel"), label=str(x.get("rotulo") or ""), where=PLACE_NAMES.get(str(x.get("onde") or "").lower(), str(x.get("onde") or "")))
                    for x in levels],
            war_arrow=war.get("seta"), war_chance_pct=war.get("chance_pct"))

    def watch(self, region: str) -> Report:
        """What to watch in a region right now: tension, conflict, sky, sea and the last 24 hours."""
        r = resolve_region(region)
        sections: list[Section] = []
        if r.get("tension"):
            d, locked = self._try("tensao", regiao=r["tension"])
            if locked:
                sections.append(Section("tension", "Tension", MSG_PLAN, locked=True))
            elif d and d.get("regiao"):
                x = d["regiao"]
                sections.append(Section("tension", "Tension", d.get("resposta", ""), _points([d.get("como_ler")], 1) if x.get("nivel") != "calmo" else []))
        if r.get("country"):
            d = self._soft("guerras", pais=r["country"])
            if d.get("pais"):
                ev = (d.get("eventos_24h") or {}).get("principais") or []
                sections.append(Section("conflict", "Conflict", d.get("resposta", ""),
                                        _points([f"{e.get('lugar')} · {e.get('quando')}" for e in ev if e.get("lugar")], 3)))
        if r.get("area"):
            for tool, key, title in (("ceu", "sky", "Sky"), ("navios", "sea", "Sea")):
                d, locked = self._try(tool, area=r["area"], limite=5)
                if locked:
                    sections.append(Section(key, title, MSG_PLAN, locked=True))
                elif d and d.get("area"):
                    sections.append(Section(key, title, d.get("resposta", "")))
        ev_args = {"regiao": r["events"]} if r.get("events") else {"pais": r.get("country")}
        if ev_args.get("regiao") or ev_args.get("pais"):
            d = self._soft("eventos", horas=24, limite=5, **ev_args)
            if d.get("resposta"):
                sections.append(Section("events", "Last 24 hours", d.get("resposta", ""),
                                    _points([f"{e.get('titulo')} · {e.get('quando')}" for e in d.get("eventos") or [] if e.get("titulo")], 5)))
        open_ = [s for s in sections if not s.locked and s.text]
        headline = open_[0].text if open_ else f"Nothing found for “{region}”. Try a strait, a sea, a country or a world region."
        return Report("watch", region, headline, sections)

    def worry(self, topic: str) -> Report:
        """Should I worry about this? The Oracle's dated forecasts, market arrows and conflict outlook on a topic."""
        sections: list[Section] = []
        d = self._soft("previsoes", busca=topic, limite=5)
        fc = d.get("previsoes") or []
        if fc:
            sections.append(Section("forecasts", "The Oracle's forecasts", d.get("resposta", ""),
                                    [_forecast_line(p) for p in fc[:4]]))
        m = self._soft("mercados", busca=topic, limite=3)
        if m.get("itens"):
            sections.append(Section("markets", "Markets", m.get("resposta", ""), [_market_line(i) for i in m["itens"][:3]]))
        g = self._soft("guerras", pais=topic)
        if g.get("pais"):
            sections.append(Section("conflict", "Conflict", g.get("resposta", "")))
        if sections:
            headline = sections[0].text
        else:
            headline = f"Nothing on the Oracle's radar for “{topic}” right now. Try a country, a market or a shorter word."
        return Report("worry", topic, headline, sections)

    def whatif(self, shock: str, days: int | None = None) -> Report:
        """What if…? Simulates a shock (a strait, port or canal closing) and who feels it, when the plan includes it.
        Otherwise, the Oracle's forecasts closest to the shock."""
        try:
            if self._skipped("e_se"):
                raise ToolUnavailable("e_se")
            d = self.call("e_se", choque=shock, dias=days)
            pts = _points(d.get("porque"), 6)
            return Report("whatif", shock, d.get("resposta", ""), [Section("simulation", "Simulation", d.get("resposta", ""), pts)],
                          d.get("atualizado_em"))
        except (ToolUnavailable, PlanError):
            self._skip.setdefault("e_se", time.monotonic())
        sections: list[Section] = []
        for word in _keywords(shock)[:2]:
            d = self._soft("previsoes", busca=word, limite=4)
            if d.get("previsoes"):
                sections.append(Section("forecasts", f"Forecasts about “{word}”", d.get("resposta", ""),
                                        [_forecast_line(p) for p in d["previsoes"][:4]]))
                break
        headline = sections[0].text if sections else f"No forecast close to “{shock}” yet."
        sections.append(Section("note", "Simulation", WHATIF_NOTE))
        return Report("whatif", shock, headline, sections)

    def briefing(self) -> Report:
        """Today's briefing in 5 short answers: risk, hottest conflicts, markets, what to watch, the track record."""
        w = self.call("estado_do_mundo")
        g = self._soft("guerras")
        m = self._soft("mercados", grupo="principais", limite=3)
        p = self._soft("placar")
        brief = w.get("resumo_do_dia") or {}
        risk = w.get("risco") or {}
        hot = [q for q in g.get("pontos_quentes") or []][:3]
        sections = [
            Section("risk", f"Risk {risk.get('nivel', '?')}/{risk.get('de', 5)}", w.get("resposta", ""), _points(w.get("porque"), 3)),
            Section("conflicts", "Hottest conflicts", g.get("resposta", ""),
                    [f"{q.get('nome')}: {_arrow(q.get('seta_3m'))} in 3 months ({q.get('chance_3m_pct')}%)" for q in hot]),
            Section("markets", "Markets, 1 month", m.get("resposta", ""), [_market_line(i) for i in (m.get("itens") or [])[:3]]),
            Section("watch", "What to watch", "", _points(brief.get("o_que_observar"), 3)),
            Section("track", "Track record", p.get("resposta", "")),
        ]
        return Report("briefing", str(brief.get("data") or "today"), str(brief.get("titulo") or w.get("resposta", "")), sections,
                      w.get("atualizado_em"))


# ---------------------------------------------------------------------------------------------------------------- helpers
def _int(v) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _parse_body(r: httpx.Response) -> dict:
    ctype = r.headers.get("content-type", "")
    if "text/event-stream" in ctype:
        last = {}
        for line in r.text.splitlines():
            if line.startswith("data:"):
                try:
                    last = json.loads(line[5:].strip())
                except ValueError:
                    continue
        return last
    try:
        msg = r.json()
    except ValueError as e:
        raise LumantirError("Lumantir sent an answer that is not JSON.") from e
    if not isinstance(msg, dict):
        raise LumantirError("Unexpected answer from Lumantir.")
    if "erro" in msg and "result" not in msg:
        raise LumantirError(str(msg["erro"]))
    return msg


ARROWS = {"sobe": "up", "desce": "down", "igual": "flat", "lado": "sideways", "mais": "more war", "menos": "less war"}


def _arrow(s) -> str:
    return ARROWS.get(str(s or "").lower(), str(s or "—"))


def _forecast_line(p: dict) -> str:
    c = p.get("chance_oraculo_pct")
    if c is None and p.get("valor_oraculo") is not None:
        tail = f"{p['valor_oraculo']}"
    elif c is not None:
        tail = f"{c}% yes" if c >= 50 else f"{100 - c}% no"
    else:
        tail = "—"
    return f"{p.get('pergunta', '')} → {tail}, due {p.get('vence_em', '?')}"


def _market_line(i: dict) -> str:
    s = (i.get("setas") or {}).get("1m") or {}
    c = s.get("chance_subir_pct")
    side = "—" if c is None else (f"{c}% up" if c >= 50 else f"{100 - c}% not up")
    return f"{i.get('nome', '')}: {_arrow(s.get('seta'))} ({side})"


STOP = {"what", "if", "the", "a", "an", "of", "for", "to", "in", "on", "and", "or", "closes", "closed", "close", "closing",
        "days", "day", "weeks", "week", "months", "month", "is", "are", "be", "gets", "goes", "down", "shut", "shuts", "blocked"}


def _keywords(text: str) -> list[str]:
    words = [w for w in re.findall(r"[\w'-]+", text.lower()) if w not in STOP and not w.isdigit() and len(w) >= 3]
    return sorted(dict.fromkeys(words), key=len, reverse=True)


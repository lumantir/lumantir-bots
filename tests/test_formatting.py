import json
import re

import pytest

from lumantir_bots import core
from lumantir_bots.client import Report, Section
from lumantir_bots.core import (BRAND, DISCORD_TOTAL, FOOTER, LOGO_URL, ORANGE, RISK_COLORS, SLACK_HEADER, SLACK_SECTION,
                                TELEGRAM_MAX, Event, card_from, discord_alert, discord_embed, discord_size, slack_alert,
                                slack_message, telegram_alert, telegram_html)

BANNED = re.compile(r"SHOULD NEVER|fonte|licenca|\bfree\b|\bAI\b", re.I)


def huge_report(n_sections=40, size=5000) -> Report:
    sec = [Section(f"s{i}", f"Section {i} " + "T" * 300, "word & <tag> " * (size // 12), [f"point {j} " + "p" * 600 for j in range(8)])
           for i in range(n_sections)]
    return Report("watch", "x" * 400, "H" * 9000, sec)


@pytest.fixture
def results(lm):
    return [lm.now(), lm.watch("hormuz"), lm.worry("oil"), lm.whatif("Hormuz strait closes"), lm.briefing()]


def all_text(obj) -> str:
    return obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False)


def test_never_renders_source_fields(results):
    for r in results:
        card = card_from(r)
        for out in (discord_embed(card), slack_message(card), telegram_html(card)):
            assert not BANNED.search(all_text(out)), all_text(out)


# ------------------------------------------------------------------ Discord
def test_discord_world_embed(lm):
    e = discord_embed(card_from(lm.now()))
    assert e["color"] == RISK_COLORS[3]
    assert e["author"] == {"name": BRAND, "icon_url": LOGO_URL, "url": "https://lumantir.com"}
    assert e["footer"]["text"] == FOOTER == "lumantir.com · We compute the future."
    assert e["timestamp"].startswith("2026-12-05T09:00:00")
    assert "■■■□□" in e["description"] and "Risk 3/5 elevated" in e["description"]
    assert [f["name"] for f in e["fields"]] == ["Levels", "What to watch", "The Oracle says"]
    assert "59% no" in e["fields"][2]["value"]


def test_discord_report_brand_color_and_locked(lm):
    e = discord_embed(card_from(lm.watch("hormuz")))
    assert e["color"] == ORANGE == 0xF0A019
    assert e["title"] == "Watching hormuz"
    assert sum("Agents plan" in f["value"] for f in e["fields"]) == 3


def test_discord_limits():
    e = discord_embed(card_from(huge_report()))
    assert len(e["title"]) <= 256 and len(e["description"]) <= 4096
    assert len(e["fields"]) <= 25
    assert all(len(f["name"]) <= 256 and len(f["value"]) <= 1024 for f in e["fields"])
    assert discord_size(e) <= DISCORD_TOTAL


def test_discord_escapes_markdown():
    e = discord_embed(card_from(Report("worry", "a", "*bold* _x_ `code`", [])))
    assert "\\*bold\\*" in e["description"] and "\\`code\\`" in e["description"]


def test_discord_alert_colors():
    colors = {lv: discord_alert(Event("T", "2026-12-05T07:40:00+00:00", "P", "AA", lv))["color"]
              for lv in ("amarelo", "laranja", "vermelho")}
    assert colors == {"amarelo": 0xF0A019, "laranja": 0xF0761A, "vermelho": 0xD8343A}
    a = discord_alert(Event("Port closed", "2026-12-05T07:40:00+00:00", "Coastal city", "AA", "laranja"))
    assert "Orange level" in a["description"] and "Coastal city, AA" in a["description"]
    assert a["timestamp"].startswith("2026-12-05T07:40:00")


# ------------------------------------------------------------------ Slack
def test_slack_structure(lm):
    m = slack_message(card_from(lm.now()))
    assert m["blocks"][0]["type"] == "context"
    assert m["blocks"][0]["elements"][0] == {"type": "image", "image_url": LOGO_URL, "alt_text": "Lumantir"}
    assert m["blocks"][0]["elements"][1]["text"] == f"*{BRAND}*"
    assert m["blocks"][1]["type"] == "header" and m["blocks"][1]["text"]["text"] == "The world now"
    att = m["attachments"][0]
    assert att["color"] == "#F0A019"
    assert att["blocks"][0]["type"] == "section" and "Risk 3/5" in att["blocks"][0]["text"]["text"]
    assert att["blocks"][-1]["type"] == "context"
    assert m["text"]


def test_slack_limits_and_escaping():
    m = slack_message(card_from(huge_report()))
    assert len(m["blocks"][1]["text"]["text"]) <= SLACK_HEADER
    blocks = m["attachments"][0]["blocks"]
    assert len(blocks) + len(m["blocks"]) <= 50 + 2
    assert len(blocks) <= 50
    for b in blocks:
        if b["type"] == "section":
            assert len(b["text"]["text"]) <= SLACK_SECTION
    assert "&lt;tag&gt;" in json.dumps(m) and "<tag>" not in json.dumps(m)
    assert len(m["text"]) <= 3000


def test_slack_alert_color():
    m = slack_alert(Event("Outage", "2026-12-05T06:10:00+00:00", "Inland", "BB", "vermelho"))
    assert m["attachments"][0]["color"] == "#D8343A"
    assert "Red level" in m["attachments"][0]["blocks"][0]["text"]["text"]


# ------------------------------------------------------------------ Telegram
def test_telegram_world(lm):
    t = telegram_html(card_from(lm.now()))
    assert t.startswith(f"<b>{BRAND}</b>")
    assert "■■■□□ 🟡 <b>Risk 3/5 elevated</b>" in t
    assert '<a href="https://lumantir.com">lumantir.com</a>' in t


def test_telegram_limit_and_html_safe():
    t = telegram_html(card_from(huge_report()))
    assert len(t) <= TELEGRAM_MAX
    assert "<tag>" not in t and "&lt;tag&gt;" in t
    # every entity is complete
    assert not re.search(r"&(?!amp;|lt;|gt;)", t)
    assert t.count("<b>") == t.count("</b>")


def test_telegram_alert():
    t = telegram_alert(Event("A & B", "2026-12-05T07:40:00+00:00", "Coastal city", "AA", "laranja"))
    assert "🟠 <b>A &amp; B</b>" in t and "Orange level · Coastal city, AA" in t


# ------------------------------------------------------------------ helpers
def test_chance_side_is_the_likely_side():
    assert core.chance_side(41) == "59% no"
    assert core.chance_side(62) == "62% yes"
    assert core.chance_side(None) == "—"


def test_risk_bar():
    assert core.risk_bar(3) == "■■■□□" and core.risk_bar(None) == "□□□□□" and core.risk_bar(9) == "■■■■■"


def test_levels():
    assert core.normalize_level("Orange") == "laranja" and core.normalize_level("vermelho") == "vermelho"
    assert core.normalize_level("purple") is None
    assert core.level_rank("red") > core.level_rank("yellow") > core.level_rank("green") > core.level_rank(None)


def test_slack_fallback_text_is_escaped():
    m = slack_message(card_from(Report("watch", "<!channel>", "<@U123> hi", [])))
    # mrkdwn parts and the fallback text are escaped; the header is plain_text, which Slack never parses
    assert "<!channel>" not in m["text"] and "<@U123>" not in json.dumps(m["attachments"])
    assert m["blocks"][1]["text"]["type"] == "plain_text"
    assert "&lt;!channel&gt;" in m["text"]


def test_timestamps_read_well(lm):
    t = telegram_html(card_from(lm.watch("hormuz")))
    assert "2026-12-05 07:40 UTC" in t and "T07:40:00" not in t
    assert core.pretty_time("2026-12-05T09:00:00Z") == "2026-12-05 09:00 UTC"
    assert core.pretty_time("yesterday") == "yesterday"

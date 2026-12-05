import sys

import pytest

from lumantir_bots import __main__ as launcher
from lumantir_bots.client import Report, World
from lumantir_bots.core import CommandError, Commands, error_text, help_text, parse_command


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


def test_parse_command():
    assert parse_command("/watch@LumantirBot   black   sea") == ("watch", "black sea")
    assert parse_command("world") == ("world", "")
    assert parse_command("/WHATIF Hormuz closes") == ("whatif", "Hormuz closes")
    assert parse_command("") == ("", "")


def test_routing(lm, server):
    c = Commands(lm)
    assert isinstance(c.run("world"), World)
    for name, arg in (("watch", "hormuz"), ("worry", "oil"), ("whatif", "Hormuz strait closes"), ("briefing", "")):
        r = c.run(name, arg)
        assert isinstance(r, Report) and r.kind == name
    assert isinstance(c.run_text("/world"), World)


def test_missing_argument_and_unknown(lm, server):
    c = Commands(lm)
    with pytest.raises(CommandError, match="region"):
        c.run("watch", "  ")
    with pytest.raises(CommandError, match="Unknown command"):
        c.run("dance")
    assert server.calls == []


def test_cache_saves_requests(lm, server):
    clock = Clock()
    c = Commands(lm, cache_seconds=300, clock=clock)
    c.run("world")
    c.run("/world")
    c.run("worry", "OIL")
    c.run("worry", "oil")
    assert server.tools().count("estado_do_mundo") == 1
    assert server.tools().count("previsoes") == 1
    clock.t = 301
    c.run("world")
    assert server.tools().count("estado_do_mundo") == 2


def test_errors_are_friendly(lm, server):
    c = Commands(lm)
    server.fail = "day"
    with pytest.raises(Exception) as e:
        c.run("world")
    assert "midnight UTC" in error_text(e.value)
    server.fail = None
    with pytest.raises(Exception) as e:
        c.run("watch")
    assert "/watch hormuz" in error_text(e.value)
    assert "on our side" in error_text(ValueError("boom"))


def test_help_lists_every_command():
    h = help_text()
    for name in ("/world", "/watch <region>", "/worry <topic>", "/whatif <shock>", "/briefing"):
        assert name in h


def test_launcher_selects_bot(monkeypatch):
    assert launcher.entrypoint("telegram") == "telegram_bot"
    assert launcher.entrypoint(" Discord ") == "discord_bot"
    assert launcher.entrypoint("slack") == "slack_bot"
    with pytest.raises(SystemExit):
        launcher.entrypoint("irc")
    with pytest.raises(SystemExit):
        launcher.entrypoint(None)


def test_core_imports_no_chat_library():
    for lib in ("discord", "slack_bolt", "telegram"):
        assert lib not in sys.modules


def test_unclassified_server_text_is_never_forwarded():
    from lumantir_bots.client import LumantirError, ToolUnavailable
    for exc in (LumantirError("erro interno: tabela x"), ToolUnavailable("Unknown tool: e_se")):
        assert error_text(exc) == "Lumantir could not answer right now. Try again in a minute."

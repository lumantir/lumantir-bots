import json

from lumantir_bots.core import AlertWatcher, Settings, event_filter, parse_events


def event(when, title, level="laranja"):
    return {"quando": when, "titulo": title, "lugar": "Somewhere", "pais": "AA", "nivel": level, "fonte": "SHOULD NEVER BE SHOWN"}


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def make(lm, tmp_path, **kw):
    return AlertWatcher(lm, tmp_path / "state.json", **kw)


def test_first_poll_primes_without_posting(lm, server, tmp_path):
    w = make(lm, tmp_path)
    assert w.poll() == []
    state = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
    assert state["primed"] is True and len(state["seen"]) == 2  # orange + red; yellow is below the floor


def test_new_vs_seen(lm, server, tmp_path):
    w = make(lm, tmp_path)
    w.poll()
    assert w.poll() == []
    server.events.insert(0, event("2026-12-05T08:30:00+00:00", "Bridge closed", "vermelho"))
    new = w.poll()
    assert [e.title for e in new] == ["Bridge closed"]
    assert new[0].level_name == "red"
    assert w.poll() == []


def test_level_filter_and_query(lm, server, tmp_path):
    w = make(lm, tmp_path, min_level="red", region="europe")
    w.poll()
    server.events.insert(0, event("2026-12-05T08:31:00+00:00", "Orange thing", "laranja"))
    server.events.insert(0, event("2026-12-05T08:32:00+00:00", "Red thing", "vermelho"))
    assert [e.title for e in w.poll()] == ["Red thing"]
    args = server.args("events")[-1]
    assert args["level"] == "red" and args["region"] == "europe" and args["hours"] == 24 and args["language"] == "en"
    assert not {"nivel", "regiao", "horas", "limite", "lingua"} & set(args)


def test_level_filter_client_side_even_if_server_ignores_it(lm, server, tmp_path, monkeypatch):
    import fake_server
    w = make(lm, tmp_path, min_level="orange")
    w.poll()
    monkeypatch.setattr(fake_server, "LEVELS_EN", [])  # the server stops filtering by level
    server.events.insert(0, {"quando": "2026-12-05T08:40:00+00:00", "titulo": "Unrated", "nivel": None})
    server.events.insert(0, event("2026-12-05T08:41:00+00:00", "Yellow", "amarelo"))
    assert w.poll() == []


def test_state_persists_across_restarts(lm, server, tmp_path):
    make(lm, tmp_path).poll()
    server.events.insert(0, event("2026-12-05T08:50:00+00:00", "After restart"))
    w2 = make(lm, tmp_path)
    assert [e.title for e in w2.poll()] == ["After restart"]


def test_corrupt_state_starts_over_quietly(lm, server, tmp_path):
    (tmp_path / "state.json").write_text("{not json", encoding="utf-8")
    assert make(lm, tmp_path).poll() == []


def test_old_entries_expire(lm, server, tmp_path):
    clock = Clock()
    w = make(lm, tmp_path, keep_hours=1, clock=clock)
    w.poll()
    server.events.clear()
    clock.t += 7200
    w.poll()
    assert w.state["seen"] == {}


def test_failures_do_not_crash_or_change_state(lm, server, tmp_path):
    w = make(lm, tmp_path)
    w.poll()
    before = (tmp_path / "state.json").read_text(encoding="utf-8")
    server.fail = "day"
    assert w.poll() == []
    server.fail = "429"
    assert w.poll() == []
    assert (tmp_path / "state.json").read_text(encoding="utf-8") == before


def test_interval_minimum():
    assert AlertWatcher(None, "x.json", every_minutes=5).every_minutes == 15
    assert AlertWatcher(None, "x.json", every_minutes=0).every_minutes == 60
    assert AlertWatcher(None, "x.json", every_minutes=60).interval_seconds == 3600


def test_parse_events_whitelists():
    evs = parse_events({"eventos": [event("t", "A"), {"titulo": ""}, "junk"]})
    assert len(evs) == 1
    assert evs[0].to_dict() == {"title": "A", "when": "t", "place": "Somewhere", "country": "AA", "level": "orange"}


def test_event_filter():
    assert event_filter("Middle East", None) == {"region": "middle_east"}
    assert event_filter("middle_east", None) == {"region": "middle_east"}
    assert event_filter("oriente_medio", None) == {"region": "middle_east"}  # the old id still works
    assert event_filter("hormuz", None) == {"region": "middle_east"}
    assert event_filter(None, "Brazil") == {"country": "Brazil"}
    assert event_filter(None, None) == {}


def test_settings_from_env():
    s = Settings.from_env({"LUMANTIR_API_KEY": " lum_x ", "ALERT_MIN_LEVEL": "red", "ALERT_EVERY_MINUTES": "5",
                           "ALERT_COUNTRY": "Chile"})
    assert s.api_key == "lum_x" and s.alert_min_level == "vermelho" and s.alert_every_minutes == 15
    assert s.alert_country == "Chile" and s.alert_region is None
    d = Settings.from_env({})
    assert d.alert_min_level == "laranja" and d.alert_every_minutes == 60

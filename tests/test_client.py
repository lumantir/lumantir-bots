import pytest
from fake_server import KEY, FakeServer

from lumantir_bots.client import AuthError, Lumantir, PlanError, RateLimitError


def test_wire_format(lm, server):
    lm.now()
    call = server.calls[0]
    assert call["body"]["method"] == "tools/call"
    assert call["body"]["params"]["name"] == "estado_do_mundo"
    assert call["body"]["params"]["arguments"]["lingua"] == "en"
    assert call["headers"]["Authorization"] == f"Bearer {KEY}"
    assert server.tools() == ["estado_do_mundo"]  # no initialize


def test_now(lm):
    w = lm.now()
    assert w.risk_level == 3 and w.risk_name == "elevated"
    assert "SHOULD NEVER" not in str(w.to_dict())


def test_sse_answer():
    s = FakeServer(sse=True)
    try:
        with Lumantir(KEY, base_url=s.url) as c:
            assert c.now().risk_level == 3
    finally:
        s.close()


def test_bad_key(server):
    with Lumantir("lum_wrong", base_url=server.url) as c, pytest.raises(AuthError):
        c.now()


def test_no_key(server, monkeypatch):
    monkeypatch.delenv("LUMANTIR_API_KEY", raising=False)
    with Lumantir("", base_url=server.url) as c, pytest.raises(AuthError):
        c.now()
    assert server.calls == []


def test_plan_refusal_degrades(lm):
    r = lm.watch("hormuz")
    locked = {s.key for s in r.sections if s.locked}
    assert locked == {"tension", "sky", "sea"}
    assert any(s.key == "events" for s in r.sections)
    with pytest.raises(PlanError):
        lm.call("tensao", regiao="golfo_persico")


def test_rate_limits(server, lm):
    server.fail = "day"
    with pytest.raises(RateLimitError):
        lm.now()
    server.fail = "429"
    with pytest.raises(RateLimitError) as e:
        lm.now()
    assert e.value.retry_after == 30


def test_whatif_falls_back(lm):
    r = lm.whatif("Hormuz strait closes for 14 days")
    assert r.sections[-1].key == "note"
    assert r.sections[0].key == "forecasts"

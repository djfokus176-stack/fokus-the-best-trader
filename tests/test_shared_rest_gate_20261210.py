"""Regression: every Capital REST path shares one cooldown per process/account.

No network: every session is replaced by an in-memory fake. Credentials are
unique per test so the process-wide registry cannot leak between tests.
"""
import time
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from trader import capital_demo_broker as demo
from trader.market import CapitalReadOnly, FeedError, shared_rest_gate


def _creds():
    token = uuid.uuid4().hex
    return f"key-{token}", f"id-{token}", "pw"


def _client(environment="DEMO", creds=None):
    key, ident, pw = creds or _creds()
    c = CapitalReadOnly(key, ident, pw, environment=environment)
    # Pretend the session is already authenticated so headers() never logs in.
    c.cst, c.token, c.session_started = "CST_FAKE", "TOKEN_FAKE", time.time()
    return c


def test_two_instances_same_account_share_one_gate():
    key, ident, pw = _creds()
    a = CapitalReadOnly(key, ident, pw, environment="DEMO")
    b = CapitalReadOnly(key, ident, pw, environment="DEMO")
    assert a._rest_gate is b._rest_gate


def test_different_account_or_environment_gets_separate_gate():
    key, ident, pw = _creds()
    demo_gate = CapitalReadOnly(key, ident, pw, environment="DEMO")._rest_gate
    other_account = CapitalReadOnly(key, ident + "x", pw, environment="DEMO")._rest_gate
    live_env = CapitalReadOnly(key, ident, pw, environment="LIVE")._rest_gate
    assert demo_gate is not other_account
    assert demo_gate is not live_env


def test_gate_registry_stores_hash_not_secret():
    key, ident, _ = _creds()
    shared_rest_gate("DEMO", key, ident)
    from trader import market
    flat = repr(list(market._SHARED_REST_GATES.keys()))
    assert key not in flat and ident not in flat


def test_429_seen_by_one_session_blocks_another_session_immediately():
    creds = _creds()
    a, b = _client(creds=creds), _client(creds=creds)
    assert a._rest_gate is b._rest_gate
    a.session.get = lambda *x, **k: SimpleNamespace(
        status_code=429, headers={"Retry-After": "120"})
    calls = []
    b.session.get = lambda *x, **k: calls.append(1) or SimpleNamespace(status_code=200)
    # Session A receives the 429 (returned to its caller, gate recorded it).
    assert a._rest_call("get", "u").status_code == 429
    # Session B, a different object, is blocked before any socket opens.
    with pytest.raises(FeedError, match="LOCAL_COOLDOWN"):
        b._rest_call("get", "u")
    with pytest.raises(FeedError, match="LOCAL_COOLDOWN"):
        a._rest_call("get", "u")
    assert calls == []  # no request left the process while cooling down


def test_broker_read_respects_cooldown_without_network():
    c = _client()
    c._rest_gate.until = time.monotonic() + 300  # active cooldown
    sent = []
    c.session.get = lambda *x, **k: sent.append(x) or SimpleNamespace(status_code=200)
    with pytest.raises(demo.DemoExecutionError, match="LOCAL_COOLDOWN"):
        demo._read(c, "positions")
    assert sent == []


def test_broker_submit_under_cooldown_is_proven_non_submission():
    c = _client()
    c._rest_gate.until = time.monotonic() + 300
    posted = []
    c.session.post = lambda *x, **k: posted.append(x) or SimpleNamespace(status_code=200)
    with pytest.raises(demo.DemoExecutionError, match="SUBMIT_LOCAL_COOLDOWN_NO_ORDER"):
        demo._submit(c, {"epic": "US500"})
    assert posted == []


def test_broker_read_still_works_for_test_doubles_without_gate():
    class Rsp:
        def raise_for_status(self):
            return None

        def json(self):
            return {"positions": []}

    class Session:
        def get(self, url, **kwargs):
            return Rsp()

    client = SimpleNamespace(environment="DEMO", base_url=demo.DEMO_BASE,
                             headers=lambda: {}, session=Session())
    assert demo._positions(client) == []

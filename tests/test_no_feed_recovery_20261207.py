from types import SimpleNamespace
import pytest
from trader.market import FeedError
from trader import mtf
from trader.worker_trade_audit import _safe_feed_issue

def snap(tf,good=True):
    return SimpleNamespace(good=good,reason="OK" if good else "DANE_WADLIWE",
        epic="US500",source="Capital.com DEMO REST",resolution=tf,confirmed_utc=None,frame=[0]*300)

@pytest.mark.parametrize("reason",["Brak poprawnych świec z API Capital.com; odrzucono 350","Duplikaty timestampów OHLC"])
def test_parse_exception_can_use_independently_verified_range(monkeypatch,reason):
    class Client:
        def candles(self,epic,tf,**kw):
            if tf=="MINUTE":raise FeedError(reason)
            return snap(tf)
    recovered=snap("MINUTE")
    calls=[]
    def recover(*a,**kw):
        calls.append(1)
        return recovered
    monkeypatch.setattr(mtf,"recover_closed_m1",recover)
    snapshots,errors=mtf.fetch_all_timeframes(Client(),"US500")
    assert snapshots["MINUTE"] is recovered and not errors and len(calls)==1

@pytest.mark.parametrize("reason",["HTTP 429","HTTP 401","HTTP 403","Pobieranie świec: błąd połączenia (Timeout)"])
@pytest.mark.parametrize("first_bad",[True,False])
def test_transport_errors_never_trigger_extra_recovery(monkeypatch,reason,first_bad):
    class Client:
        def candles(self,epic,tf,*,count,max_spread):
            if tf=="MINUTE":
                if first_bad and count==350:return snap(tf,False)
                raise FeedError(reason)
            return snap(tf)
    def forbidden(*a,**kw):
        raise AssertionError("Unexpected additional request")
    monkeypatch.setattr(mtf,"recover_closed_m1",forbidden)
    snapshots,errors=mtf.fetch_all_timeframes(Client(),"US500",count=350)
    if first_bad:assert not snapshots["MINUTE"].good
    else:assert "MINUTE" in errors and "MINUTE" not in snapshots

def test_watchdog_identifies_rate_limit_and_parse_failure_without_raw_text():
    assert _safe_feed_issue({"last_scan_summary":"WAIT / NO_FEED / BROKER_STATUS=TRADEABLE / MINUTE: HTTP 429"})=="NO_M1_HTTP_429"
    assert _safe_feed_issue({"last_scan_summary":"WAIT / NO_FEED / BROKER_STATUS=TRADEABLE / MINUTE: Brak poprawnych świec z API Capital.com; odrzucono 350"})=="NO_M1_ALL_BARS_REJECTED"

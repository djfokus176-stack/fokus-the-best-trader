from datetime import datetime,timezone
import pandas as pd
from trader.strategy_lab_paper import entry_from_quote,advance_unavailable_lab
from trader.signal_view import signal_view
from trader.worker_trade_audit import _safe_feed_issue

NOW=pd.Timestamp("2026-12-07T18:51:00Z")
def initial():
    q={"utc":(NOW-pd.Timedelta(minutes=2)).isoformat(),"bid":100.,"ask":100.4,"mid":100.2,"spread":.4}
    sig={"id":"open-test","sid":"S01","side":"LONG","tf":"MINUTE_5","atr":2.}
    pos=entry_from_quote(sig,q,.1,0.,0.)
    return {"schema":1,"lanes":{"S01":{"active":pos,"closed":[]},"S05":{"pending":{"id":"pending-test","side":"SHORT"},"closed":[]}},
            "quote_status":"FRESH_OBSERVED","config":{"enabled":True},"log":[],"voice":[]}
def record():
    t=(NOW-pd.Timedelta(seconds=1)).isoformat()
    return {"epic":"US500","source":"Capital.com DEMO REST","fresh":True,"delay_seconds":0.,
            "broker_status":"TRADEABLE","bid":105.,"ask":105.4,"spread":.4,
            "broker_update_utc":t,"received_utc":t}

def test_fault_can_close_existing_lab_only_at_observed_quote_and_cancels_pending():
    old=initial()
    out=advance_unavailable_lab(old,record(),"WAIT / DATA_STALE / BROKER_STATUS=TRADEABLE",
                                now=NOW,market_tradeable=True)
    assert out["status"]=="SCAN_UNAVAILABLE"
    assert out["lanes"]["S01"]["closed"][0]["status"]=="CLOSED_TP"
    assert out["lanes"]["S05"]["pending"] is None
    assert out["capacity"]["admission"] is False
    assert out["config"]==old["config"]
    assert old["lanes"]["S01"]["active"]
    assert len(out["voice"])==1
    again=advance_unavailable_lab(out,record(),"WAIT / DATA_STALE",now=NOW,market_tradeable=True)
    assert len(again["lanes"]["S01"]["closed"])==1 and len(again["voice"])==1

def test_missing_or_unconfirmed_quote_preserves_open_and_resets_fresh_status():
    for q,market in [(None,True),(record(),False),({**record(),"received_utc":"2026-12-07T17:00:00Z"},True)]:
        out=advance_unavailable_lab(initial(),q,"WAIT / DATA_STALE",now=NOW,market_tradeable=market)
        assert out["lanes"]["S01"]["active"]
        assert not out["lanes"]["S01"]["closed"]
        assert out["quote_status"]=="STALE_OR_MISSING"
        assert out["lanes"]["S05"]["pending"] is None

def test_fresh_checkpoint_with_corrupt_data_explains_fault_not_direction():
    p={"meta":{"last_scan_utc":NOW.isoformat(),"last_scan_summary":
               "WAIT / DATA_STALE / BROKER_STATUS=TRADEABLE / DANE_WADLIWE: odrzucono 1 rekordów; Close: bid > ask=1"}}
    out=signal_view(p,True,now=NOW.isoformat())
    assert out["reason"]=="CORRUPT_OHLC / DATA_STALE" and out["action"]=="WAIT"
    assert _safe_feed_issue(p["meta"])=="CORRUPT_OHLC"

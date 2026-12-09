from types import SimpleNamespace
import pandas as pd
import pytest
from trader.cloud_ws_prices import CloudWSQuotePump,ws_write_interval,StreamingPrices
from trader.live_chart_speed import quote_timing,archive_due,refresh_signal_cache
from trader.stable_terminal import build_live_chart

NOW=pd.Timestamp("2026-12-09T15:00:20Z")
def event(at,bid=100.):
    return {"status":"OK","destination":"quote","payload":{"epic":"US500","bid":bid,"ofr":bid+.4,"timestamp":int(at.timestamp()*1000)}}

def test_publication_bounds_and_no_duplicate_cache_writes():
    clock=[0.]
    writes=[]
    remote=SimpleNamespace(upsert_live_quote=lambda row:writes.append(row))
    pump=CloudWSQuotePump(SimpleNamespace(environment="DEMO"),remote,clock=lambda:clock[0],write_seconds=1)
    pump.feed(event(NOW),now=NOW)
    assert pump.flush(now=NOW)
    clock[0]=1.
    assert not pump.flush(now=NOW+pd.Timedelta(seconds=1))
    pump.feed(event(NOW+pd.Timedelta(seconds=1),101.),now=NOW+pd.Timedelta(seconds=1))
    assert pump.flush(now=NOW+pd.Timedelta(seconds=1))
    assert len(writes)==2
    assert ws_write_interval("0.1")==2 and ws_write_interval("nan")==2 and ws_write_interval("1")==1

def test_signal_revision_probe_never_downloads_unchanged_ledger_and_fails_closed():
    class Remote:
        version=1
        full=0
        fail=False
        def fetch_version(self):
            if self.fail:raise RuntimeError()
            return self.version
        def fetch(self):
            self.full+=1
            return self.version,{"meta":{"version":self.version}}
    r=Remote()
    state=refresh_signal_cache({},0,r)
    assert r.full==1
    state=refresh_signal_cache(state,3,r)
    assert r.full==1
    r.version=2
    state=refresh_signal_cache(state,6,r)
    assert r.full==2 and state["version"]==2
    r.fail=True
    state=refresh_signal_cache(state,9,r)
    assert state["payload"]=={} and state["signal_error"]=="RuntimeError"

def test_archive_rechecks_after_expected_close_but_not_every_tick():
    frame=pd.DataFrame(index=pd.date_range(end=NOW.floor("min")-pd.Timedelta(minutes=1),periods=3,freq="min"))
    assert archive_due({"frame":frame,"attempt":0},5,1,NOW)
    assert not archive_due({"frame":frame,"attempt":0},1,1,NOW)
    frame.index=frame.index+pd.Timedelta(minutes=1)
    assert not archive_due({"frame":frame,"attempt":0},5,1,NOW)

def test_bid_ask_lines_use_actual_quote_without_converting_mid_archive():
    stream=StreamingPrices()
    stream.accept(event(NOW),now=NOW)
    record=stream.build_record(now=NOW)
    ix=pd.date_range(end=NOW.floor("min"),periods=60,freq="min")
    f=pd.DataFrame({"Open":100.,"High":101.,"Low":99.,"Close":100.},index=ix)
    for basis,expected in (("BID",100.),("ASK",100.4),("MID",100.2)):
        fig,info=build_live_chart(f,{},record,"MINUTE",now=NOW,price_line=basis)
        assert info["quote"]==pytest.approx(expected)
        assert list(fig.data[0].close)==list(f.Close)
    assert quote_timing(record,NOW+pd.Timedelta(seconds=2))["vendor_age_seconds"]==2
    assert quote_timing({},NOW)["vendor_age_seconds"] is None

from types import SimpleNamespace
import pandas as pd
from trader.quant_engine_lab import opening_range, signal, advance_engine, LANES

def test_opening_range_requires_all_closed_bars():
    ix=pd.date_range("2026-12-02 09:31",periods=20,freq="min",tz="America/New_York").tz_convert("UTC")
    frame=pd.DataFrame({"Open":100.,"High":101.,"Low":99.,"Close":100.},index=ix)
    assert opening_range(frame,15)==[101.,99.,100.,100.]
    assert opening_range(frame.drop(ix[4]),15) is None
    assert opening_range(frame.iloc[:14],15) is None

def test_gate_and_duplicate_scan():
    ix=pd.date_range("2026-12-02 09:31",periods=90,freq="min",tz="America/New_York").tz_convert("UTC")
    frame=pd.DataFrame({"Open":100.,"High":101.,"Low":99.,"Close":100.},index=ix)
    views=[SimpleNamespace(timeframe=tf,ready=True,trend="UP") for tf in ("MINUTE","MINUTE_5","MINUTE_15","HOUR")]
    kw=dict(spread=.6,source="Capital.com DEMO REST",epic="US500")
    votes=[{"Strategia":"EMA TREND","Setup OHLC":"LONG","Po filtrze MTF":"WAIT"}]
    state=advance_engine({},frame,votes,views,("MACRO_BLACKOUT",),**kw)
    assert set(state["lanes"])==set(LANES)
    assert all(v.get("active") is None for v in state["lanes"].values())
    assert state["signal_log_total"]==1
    again=advance_engine(state,frame,votes,views,("MACRO_BLACKOUT",),**kw)
    assert again["scan_counts"]==state["scan_counts"]
    assert again["signal_log"]==state["signal_log"]
    assert signal("FAST TREND 5",frame,[],.6)[0] is None

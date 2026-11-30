from types import SimpleNamespace
import pandas as pd
from trader.quant_battle import (LANES, selected_votes, advance_battle,
                                 smart_blockers, battle_metrics, ny_retest)

def views(ready=True):
    return [SimpleNamespace(timeframe=tf,ready=ready,trend="UP")
            for tf in ("MINUTE","MINUTE_5","MINUTE_15","HOUR")]

def votes():
    return [{"Strategia":name,"Setup OHLC":"LONG","Po filtrze MTF":"WAIT"}
            for name in ("EMA TREND","EMA PULLBACK")]

def test_battle_direction_and_readiness():
    assert selected_votes("DOUBLE CONFIRMATION",votes(),views(),None)==votes()
    assert selected_votes("MTF SOFT",votes(),views(),None)==votes()
    assert selected_votes("MTF FAST",votes(),views(),None)==votes()
    assert selected_votes("MTF ORIGINAL",votes(),views(),None)==[]
    assert selected_votes("DOUBLE CONFIRMATION",votes()[:1],views(),None)==[]
    assert selected_votes("DOUBLE CONFIRMATION",votes(),views(False),None)==[]
    opposite=votes()+[{"Strategia":"LIQUIDITY SWEEP","Setup OHLC":"SHORT"}]
    assert selected_votes("MTF FAST",opposite,views(),None)==[]

def test_battle_global_gates_and_state_are_separate(monkeypatch):
    import trader.quant_battle as q
    calls=[]
    def fake(state,frame,vs,blockers,**kw):
        calls.append((state,vs,blockers))
        return {"closed":[],"last_reason":"WAIT"}
    monkeypatch.setattr(q,"advance_raw_paper",fake)
    frame=pd.DataFrame(index=pd.date_range("2026-11-30",periods=90,freq="min",tz="UTC"))
    state=advance_battle({},frame,votes(),views(),("INCOMPLETE_MTF",),
                         spread=.5,source="Capital.com DEMO REST",epic="US500")
    assert set(state["lanes"])==set(LANES)
    assert all("INCOMPLETE_MTF" in c[2] for c in calls)
    assert len({id(v) for v in state["lanes"].values()})==len(LANES)

def test_risk_and_metrics_only_closed():
    state={"closed":[{"status":"CLOSED_SL","closed_utc":"2026-11-30T10:00:00Z",
                      "pnl_pts":-8,"spread":.5},
                     {"status":"CLOSED_SL","closed_utc":"2026-11-30T10:10:00Z",
                      "pnl_pts":-8,"spread":.5},
                     {"status":"INVALIDATED","closed_utc":"2026-11-30T10:11:00Z",
                      "pnl_pts":100}]}
    assert smart_blockers(state,"2026-11-30T11:00:00Z")==("BATTLE_SAFE15_DRAWDOWN",)
    assert not smart_blockers(state,"2026-12-01T10:00:00Z")
    m=battle_metrics(state)
    assert m["n"]==2 and m["net"]==-16 and m["dd"]==16
    assert m["stress_2"]==-9 and m["status"]=="INSUFFICIENT_DATA"

def test_ny_opening_range_retest_and_missing_bar():
    ix=pd.date_range("2026-11-30 09:31",periods=17,freq="min",tz="America/New_York")
    frame=pd.DataFrame({"Open":100.,"High":101.,"Low":99.,"Close":100.},index=ix)
    frame.iloc[-2]=[100,103,100,102]
    frame.iloc[-1]=[102,103,101,102]
    assert ny_retest(frame,"LONG")
    assert not ny_retest(frame,"SHORT")
    assert not ny_retest(frame.drop(ix[3]),"LONG")

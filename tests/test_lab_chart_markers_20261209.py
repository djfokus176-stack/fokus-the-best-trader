import pandas as pd
from trader.stable_terminal import build_live_chart
from trader.lab_chart_markers import lab_markers

def fixture():
    at=pd.Timestamp("2026-12-09T19:00:00Z")
    f=pd.DataFrame({"Open":100.,"High":105.,"Low":95.,"Close":100.},
        index=pd.date_range(at,periods=60,freq="min"))
    row={"sid":"S01","id":"one","side":"SHORT","status":"CLOSED_TP",
         "opened_utc":(at+pd.Timedelta(minutes=2,seconds=15)).isoformat(),
         "closed_utc":(at+pd.Timedelta(minutes=5,seconds=30)).isoformat(),
         "entry_mid":102.,"entry_exec":101.8,"exit_mid":100.,"exit_exec":100.2,"pnl_pts":1.6}
    return f,{"strategy_lab_v1":{"lanes":{"S01":{"closed":[row,row]}}}}

def test_real_lab_markers_with_no_live_quote_and_no_auto():
    f,p=fixture()
    fig,info=build_live_chart(f,p,None,"MINUTE",now=f.index[-1],show_auto=False)
    assert info["quote"] is None and not info["partial"]
    assert info["lab_entries_visible"]==1 and info["lab_exits_visible"]==1
    traces={t.name:t for t in fig.data}
    assert list(traces["LAB SHORT • wejście"].y)==[102.]
    assert list(traces["LAB • zysk"].y)==[100.]
    assert traces["LAB SHORT • wejście"].x[0]==pd.Timestamp("2026-12-09 20:02:15").to_pydatetime()

def test_filters_and_pending_never_appear():
    f,p=fixture()
    lane=p["strategy_lab_v1"]["lanes"]["S01"]
    lane["pending"]={**lane["closed"][0],"id":"pending","status":"PENDING"}
    assert len(lab_markers(p,f.index[0],f.index[-1]))==2
    assert not lab_markers(p,f.index[0],f.index[-1],"S02")
    assert not lab_markers(p,f.index[10],f.index[-1])
    _,info=build_live_chart(f,p,None,"MINUTE",now=f.index[-1],show_lab=False)
    assert info["lab_entries_visible"]==0

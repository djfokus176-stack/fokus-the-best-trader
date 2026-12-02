from types import SimpleNamespace
import pandas as pd
from trader.stable_terminal import build_live_chart
from trader.cloud_ws_prices import StreamingPrices

def frame():
    ix=pd.date_range("2026-12-02T20:00:00Z",periods=60,freq="min")
    return pd.DataFrame({"Open":100.,"High":101.,"Low":99.,"Close":100.},index=ix)

def test_live_chart_uses_verified_partial_and_advances():
    f=frame()
    at=pd.Timestamp("2026-12-02T20:59:30Z")
    stream=StreamingPrices()
    assert stream.accept({"status":"OK","destination":"quote","payload":{
        "epic":"US500","bid":100.1,"ofr":100.5,"timestamp":int(at.timestamp()*1000)}},now=at)=="quote"
    record=stream.build_record(now=at)
    fig,info=build_live_chart(f,{},record,"MINUTE",now=at)
    assert info["partial"] and abs(info["quote"]-100.3)<1e-8
    assert len(f)==60
    assert fig.data[-1].x[0]==pd.Timestamp("2026-12-02 22:00:00").to_pydatetime()
    assert fig.data[0].x[-1]==pd.Timestamp("2026-12-02 21:59:00").to_pydatetime()
    stale,info2=build_live_chart(f,{},record,"MINUTE",now=at+pd.Timedelta(seconds=45))
    assert not info2["partial"] and info2["quote"] is None
    assert len(stale.data)==4

def test_chart_marker_and_candles_share_polish_time(monkeypatch):
    import trader.stable_terminal as mod
    f=frame()
    monkeypatch.setattr(mod,"chart_positions",lambda *a:[])
    monkeypatch.setattr(mod,"worker_signal_radar",lambda *a,**kw:{})
    monkeypatch.setattr(mod,"current_setup_marker",lambda *a:None)
    def mark(fig,*a,**kw):
        fig.add_scatter(x=[f.index[5]],y=[100.],name="PAPER: test")
    monkeypatch.setattr(mod,"annotate_paper_history",mark)
    fig,info=build_live_chart(f,{"test":True},None,"MINUTE",now=f.index[-1])
    assert fig.data[-1].x[0]==fig.data[0].x[5]
    assert info["missing"]==0

def test_gaps_preserved_not_synthetic():
    f=frame().drop(frame().index[20])
    fig,info=build_live_chart(f,{},None,"MINUTE",now=f.index[-1])
    assert info["missing"]==1
    assert len(fig.data[0].x)==59

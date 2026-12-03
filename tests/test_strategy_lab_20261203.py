"""Synthetic acceptance fixtures, NOT historical market performance."""
import json
from types import SimpleNamespace
import pandas as pd
import pytest
from trader.strategy_lab_rules import (OHLC_IDS,EXTERNAL_IDS,TF,NY,features,
    evaluate,pivots,session_bounds,previous_session,exact_range,session_book,wilder)
from trader.strategy_lab_registry import BY_ID
from trader.strategy_lab_paper import (advance_lab,entry_from_quote,settle_position,
    scorecard,observed_quote,metrics)

def scenario(sid):
    n=int(sid[1:])
    tf=TF[sid]; freq="5min" if tf=="MINUTE_5" else "min"
    hour="15:30" if n in (39,40) else "10:15"
    ix=pd.date_range(end=pd.Timestamp("2026-12-03 "+hour,tz=NY),periods=260,freq=freq).tz_convert("UTC")
    d=pd.DataFrame({"Open":100.,"High":101.,"Low":99.,"Close":100.,
        "ATR":2.,"B":.2,"E9":100.,"E21":99.,"E50":98.,"UP":True,"DOWN":False,
        "HH5":101.,"LL5":99.,"HH10":102.,"LL10":98.,"HH20":103.,"LL20":97.,
        "ADX":15.,"DIp":30.,"DIm":10.,"ST":-1,"RSI":50.,
        "BW":4.,"BBU":102.,"BBL":98.,"SMA":100.,"Sigma":1.,"Z":0.,"MACD":0.},index=ix)
    def row(i,**kw):
        for k,v in kw.items():d.loc[d.index[i],k]=v
        a=d.iloc[i]
        d.loc[d.index[i],"High"]=max(a.High,a.Open,a.Close)
        d.loc[d.index[i],"Low"]=min(a.Low,a.Open,a.Close)
    day=ix[-1].tz_convert(NY).date();daily={}
    prev=previous_session(day)
    for _ in range(16):
        daily[prev.isoformat()]={"open":100.,"high":106.,"low":94.,"close":103.}
        prev=previous_session(prev)
    # S16 specifically needs a previous high of 102.
    if n==16:daily[previous_session(day).isoformat()].update(high=102.,close=100.)
    ctx={"day":day.isoformat(),"daily":daily,"today":{
        "5":{"open":94.,"high":102.,"low":94.,"close":101.},
        "15":{"open":94.,"high":102.,"low":94.,"close":101.},
        "30":{"open":94.,"high":104.,"low":94.,"close":104.},"1500":101.}}
    mtf={"MINUTE_5":d.copy(),"MINUTE_15":d.copy()}
    if n in (1,10):row(-1,Close=103.)
    elif n==2:row(-1,Open=99.9,Close=101.,Low=99.8)
    elif n==3:row(-1,Open=99.5,Close=100.,Low=98.9)
    elif n==4:row(-2,E50=97.9);row(-1,Open=99.,Close=100.,Low=98.1)
    elif n==5:row(-2,E9=98.)
    elif n==6:row(-2,UP=False);row(-1,Close=101.)
    elif n==7:row(-1,ST=1)
    elif n==8:row(-2,ADX=24.);row(-1,ADX=26.,Close=103.)
    elif n==9:
        row(-25,Low=96.);row(-20,High=104.);row(-15,Low=97.);row(-10,High=106.);row(-1,Close=107.)
    elif n==11:row(-1,Open=101.,Close=104.)
    elif n in (12,13,16):row(-1,Close=103.)
    elif n==14:row(-1,Close=105.)
    elif n==15:row(-2,Close=104.);row(-1,Open=103.2,Close=104.,Low=103.1)
    elif n==18:row(-1,Close=104.)
    elif n==19:row(-2,BW=1.);row(-1,BW=5.,Close=103.)
    elif n==20:row(-1,Open=100.,Close=104.,High=104.2)
    elif n==21:row(-1,Open=97.5,Close=98.,Low=96.)
    elif n==22:row(-12,Low=98.);row(-2,Low=96.,Close=99.5);row(-1,Close=102.)
    elif n==23:row(-22,Low=96.);row(-12,Low=96.1);row(-17,High=104.);row(-1,Close=105.)
    elif n in (25,26):
        row(-22,Low=96.,RSI=35.,MACD=-2.);row(-10,Low=95.5,RSI=42.,MACD=-1.);row(-1,Close=102.)
    elif n==27:
        row(-2,Open=100.,Close=100.1,High=100.15,Low=97.5,LL20=97.5)
        row(-1,Close=101.)
    elif n==28:row(-2,Open=101.,Close=99.5);row(-1,Open=99.,Close=102.,Low=96.9)
    elif n==29:row(-7,Close=103.);row(-2,Close=96.);row(-1,Close=102.)
    elif n in (30,38):row(-1,Close=102.)
    elif n==34:row(-1,Open=98.,Close=99.,Low=97.)
    elif n==35:row(-2,RSI=29.);row(-1,RSI=31.)
    elif n==36:row(-1,Open=97.5,Close=98.,Low=97.1)
    elif n==37:row(-2,Z=-2.5);row(-1,Z=-1.5)
    elif n in (39,40):row(-1,Close=103.)
    else:raise AssertionError(sid)
    return d,ctx,mtf

def mirror(d):
    m=d.copy()
    for k in ("Open","Close","E9","E21","E50","SMA"):m[k]=200-d[k]
    for hi,lo in (("High","Low"),("HH5","LL5"),("HH10","LL10"),("HH20","LL20"),("BBU","BBL")):
        m[hi]=200-d[lo];m[lo]=200-d[hi]
    m["UP"]=d.DOWN;m["DOWN"]=d.UP
    m["DIp"]=d.DIm;m["DIm"]=d.DIp
    m["RSI"]=100-d.RSI;m["ST"]=-d.ST;m["Z"]=-d.Z;m["MACD"]=-d.MACD
    return m

def mirror_book(c):
    def bar(x):
        return {"high":200-x["low"],"low":200-x["high"],"open":200-x["open"],"close":200-x["close"]}
    return {**c,"daily":{k:bar(v) for k,v in c["daily"].items()},
        "today":{k:bar(v) if isinstance(v,dict) else 200-v for k,v in c["today"].items()}}

@pytest.mark.parametrize("sid",[x for x in OHLC_IDS if x not in ("S17","S24")])
def test_each_available_long_condition(sid):
    d,c,mtf=scenario(sid)
    assert evaluate(sid,d,context=c,mtf=mtf)[0]=="LONG"

@pytest.mark.parametrize("sid",[x for x in OHLC_IDS if x not in ("S16","S23")])
def test_each_available_short_condition(sid):
    base={"S17":"S16","S24":"S23"}.get(sid,sid)
    d,c,mtf=scenario(base)
    assert evaluate(sid,mirror(d),context=mirror_book(c),mtf={k:mirror(v) for k,v in mtf.items()})[0]=="SHORT"

@pytest.mark.parametrize("sid",list(OHLC_IDS))
def test_every_rule_requires_warmup_and_no_false_flat_signal(sid):
    at=pd.Timestamp("2026-12-03T16:00:00Z")
    ix=pd.date_range(end=at,periods=260,freq="min",tz="UTC")
    flat=features(pd.DataFrame({"Open":100.,"High":101.,"Low":99.,"Close":100.},index=ix),.1)
    assert evaluate(sid,flat.iloc[:249])[0]=="DATA_MISSING"
    assert evaluate(sid,flat)[0] in ("WAIT","DATA_MISSING")

@pytest.mark.parametrize("sid",list(EXTERNAL_IDS))
def test_missing_external_data_does_not_create_signal(sid):
    assert evaluate(sid,None)[0]=="DATA_MISSING"

def test_registry_and_wilder_and_confirmed_pivot():
    assert len(BY_ID)==50 and len(OHLC_IDS)==37 and len(EXTERNAL_IDS)==13
    x=wilder(pd.Series([1.,2.,3.,5.]),3)
    assert pd.isna(x.iloc[1]) and x.iloc[2]==2. and x.iloc[3]==3.
    d=pd.DataFrame({"High":[1,1,5,1,1],"Low":[.5,.5,.5,.5,.5]})
    assert pivots(d.iloc[:4],"high")==[] and pivots(d,"high")==[2]

def test_rth_exact_bars_early_close_and_gap():
    day=pd.Timestamp("2026-12-24").date()
    a,b=session_bounds(day)
    assert (b-a).total_seconds()==210*60
    assert session_bounds(pd.Timestamp("2026-12-25").date()) is None
    ix=pd.date_range(a+pd.Timedelta(minutes=1),periods=210,freq="min")
    f=pd.DataFrame({"Open":100.,"High":101.,"Low":99.,"Close":100.},index=ix)
    assert exact_range(f,a,b)["close"]==100
    assert exact_range(f.drop(ix[3]),a,b) is None
    book=session_book({},f,b)
    assert day.isoformat() in book["daily"]

def quote(now,bid=100.,spread=.4):
    vendor=now-pd.Timedelta(seconds=2)
    return {"epic":"US500","source":"Capital.com DEMO REST","fresh":True,
       "delay_seconds":0.,"broker_status":"STREAMING_ACTIVE","bid":bid,"ask":bid+spread,
       "spread":spread,"broker_update_utc":vendor.isoformat(),"received_utc":vendor.isoformat(),
       "samples":[{"transport":"CAPITAL_WS_V1"}]}

def snapshots(now):
    out={}
    for tf,step in (("MINUTE",1),("MINUTE_5",5),("MINUTE_15",15)):
        end=now.floor(str(step)+"min")
        ix=pd.date_range(end=end,periods=300,freq=str(step)+"min")
        d=pd.DataFrame({"Open":100.,"High":101.,"Low":99.,"Close":100.},index=ix)
        out[tf]=SimpleNamespace(frame=d,confirmed_utc=end,good=True,source="Capital.com DEMO REST",epic="US500",resolution=tf)
    return out

def test_independent_portfolios_restart_duplicates_and_observed_costs(monkeypatch):
    import trader.strategy_lab_paper as lab
    monkeypatch.setattr(lab,"evaluate",lambda sid,*a,**kw:("LONG","CONDITIONS_MET_LONG",None) if sid in ("S01","S05") else ("WAIT","CONDITION_FALSE",None))
    now=pd.Timestamp("2026-12-03T15:00:05Z")
    first=advance_lab({},snapshots(now),quote(now),(),now=now)
    assert first["lanes"]["S01"]["pending"] and first["lanes"]["S05"]["pending"]
    dupe=advance_lab(json.loads(json.dumps(first)),snapshots(now),quote(now),(),now=now)
    assert dupe["lanes"]["S01"]["pending"]["id"]==first["lanes"]["S01"]["pending"]["id"]
    now+=pd.Timedelta(minutes=1)
    opened=advance_lab(dupe,snapshots(now),quote(now),(),now=now)
    assert all(opened["lanes"][s]["active"]["status"]=="OPEN" for s in ("S01","S05"))
    assert len(opened["voice"])==2
    now+=pd.Timedelta(minutes=1)
    closed=advance_lab(json.loads(json.dumps(opened)),snapshots(now),quote(now,bid=105.),("MACRO_BLACKOUT",),now=now)
    for sid in ("S01","S05"):
        row=closed["lanes"][sid]["closed"][0]
        assert row["status"]=="CLOSED_TP"
        assert row["pnl_pts"]==pytest.approx(row["exit_exec"]-row["entry_exec"])
        assert row["gross_mid_pts"]-row["cost_pts"]==pytest.approx(row["pnl_pts"])
        assert closed["lanes"][sid]["active"] is None
    assert len(closed["voice"])==4
    assert sum(x["n"] for x in scorecard(closed,now))==2

def test_stale_spread_gate_disabling_and_short_math(monkeypatch):
    import trader.strategy_lab_paper as lab
    monkeypatch.setattr(lab,"evaluate",lambda sid,*a,**kw:("LONG","CONDITIONS_MET_LONG",None) if sid=="S01" else ("WAIT","CONDITION_FALSE",None))
    now=pd.Timestamp("2026-12-03T15:00:05Z")
    assert observed_quote(quote(now-pd.Timedelta(seconds=20)),now) is None
    stale=advance_lab({},snapshots(now),None,(),now=now)
    assert stale["lanes"]["S01"]["reason"]=="STALE_FEED"
    high=advance_lab({},snapshots(now),quote(now,spread=.8),(),now=now)
    assert high["lanes"]["S01"]["reason"]=="SPREAD_HIGH"
    gate=advance_lab({},snapshots(now),quote(now),("MACRO_BLACKOUT",),now=now)
    assert gate["lanes"]["S01"]["reason"]=="GATE_MACRO_BLACKOUT"
    disabled=advance_lab({},snapshots(now),quote(now),(),now=now,disabled=("S01",))
    assert disabled["lanes"]["S01"]["reason"]=="DISABLED"
    q={"utc":now.isoformat(),"bid":7399.,"ask":7399.2,"mid":7399.1,"spread":.2}
    sig={"id":"test","sid":"S01","side":"SHORT","tf":"MINUTE_5","atr":10.}
    p=entry_from_quote(sig,q,.1,0.,0.)
    assert p["entry_exec"]==7399 and p["target"]==7384 and p["stop"]==7409
    q2={"utc":(now+pd.Timedelta(minutes=1)).isoformat(),"bid":7383.8,"ask":7384.,"mid":7383.9,"spread":.2}
    _,row=settle_position(p,q2)
    assert row["pnl_pts"]==15 and row["status"]=="CLOSED_TP"
    assert metrics([row])["pf"] is None

def test_no_admission_when_capacity_reserved(monkeypatch):
    import trader.strategy_lab_paper as lab
    monkeypatch.setattr(lab,"evaluate",lambda *a,**kw:("LONG","CONDITIONS_MET_LONG",None))
    now=pd.Timestamp("2026-12-03T15:00:05Z")
    state=advance_lab({},snapshots(now),quote(now),(),now=now,admit=False)
    assert state["lanes"]["S01"]["reason"]=="ARCHIVE_CAPACITY_STOP"
    assert not any(v.get("pending") for v in state["lanes"].values())

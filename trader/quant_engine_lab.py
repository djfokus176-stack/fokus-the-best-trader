"""Prospective independent US500 CFD OHLC research. No broker orders.
Fixed hypotheses, not a transfer of futures returns or trained probabilities.
No volume is fabricated. All four MTF data checks and global blockers remain
mandatory. Existing AUTO rules and ledgers are not changed.
"""
from collections import Counter
from math import isfinite
from zoneinfo import ZoneInfo
import pandas as pd
from .strategy import indicators
from .raw_m1_forward_paper import advance_raw_paper, SLIPPAGE
from .momentum_paper_test import _valid_frame
from .quant_battle import battle_metrics, smart_blockers

NY=ZoneInfo("America/New_York")
LANES=("FAST TREND 5","FAST TREND 10","FAST TREND 15","ORB 5","ORB 15","ORB 30","POWER HOUR","FALSE BREAKOUT")
SIGNAL_CAP=240
SCHEMA=1

def regime(frame):
    d=indicators(frame)
    a=d.iloc[-1]
    atr=float(a.ATR)
    baseline=float(d.ATR.iloc[-61:-1].median())
    if not all(isfinite(x) and x>0 for x in (atr,baseline)):
        return "UNKNOWN"
    if atr>2.5*baseline:
        return "CHAOS"
    delta=float(a.Close-d.Close.iloc[-21])
    distance=float(d.Close.iloc[-21:].diff().abs().sum())
    efficiency=abs(delta)/distance if distance>0 else 0
    if efficiency>=.35 and a.EMA9>a.EMA21>a.EMA50:
        return "TREND_UP"
    if efficiency>=.35 and a.EMA9<a.EMA21<a.EMA50:
        return "TREND_DOWN"
    return "RANGE" if efficiency<.25 else "TRANSITION"

def opening_range(frame, minutes):
    idx=frame.index.tz_convert(NY)
    now=idx[-1]
    begin=now.normalize()+pd.Timedelta(hours=9,minutes=30)
    if now.weekday()>=5 or now<begin+pd.Timedelta(minutes=minutes):
        return None
    expected=pd.date_range(begin+pd.Timedelta(minutes=1),periods=minutes,freq="min")
    bars=frame.loc[frame.index.isin(expected)]
    if not bars.index.equals(expected.tz_convert(frame.index.tz)):
        return None
    for bar in bars.itertuples():
        if not (all(isfinite(float(x)) for x in (bar.Open,bar.High,bar.Low,bar.Close))
                and 0<bar.Low<=min(bar.Open,bar.Close)<=max(bar.Open,bar.Close)<=bar.High):
            return None
    return [float(bars.High.max()),float(bars.Low.min()),float(bars.Close.iloc[-1]),float(bars.Open.iloc[0])]

def signal(lane,frame,views,spread,openings=None):
    if not _valid_frame(frame) or len(frame)<85:
        return None,"INVALID_M1"
    if (frame.index[-85:].to_series().diff().iloc[1:]!=pd.Timedelta(minutes=1)).any():
        return None,"M1_HISTORY_GAP"
    if lane not in LANES:
        raise ValueError("Unknown lane")
    ready={v.timeframe:v for v in views or []}
    if not all(tf in ready and ready[tf].ready for tf in ("MINUTE","MINUTE_5","MINUTE_15","HOUR")):
        return None,"INCOMPLETE_MTF"
    if not isfinite(spread) or not 0<=spread<=1.2:
        return None,"SPREAD"
    d=indicators(frame); a,b=d.iloc[-1],d.iloc[-2]
    atr=float(a.ATR); mid=float(a.Close)
    rg=regime(frame)
    if rg in ("UNKNOWN","CHAOS") or not isfinite(atr) or atr<=0:
        return None,"REGIME_"+rg
    side=None; hold=20
    now=frame.index[-1].tz_convert(NY)
    minute=now.hour*60+now.minute
    m5=ready["MINUTE_5"].trend
    if lane.startswith("FAST TREND"):
        hold=int(lane.split()[-1])
        if rg=="TREND_UP" and m5=="UP" and b.Low<=b.EMA9+.15*atr and a.Close>b.High and a.Close>a.Open:
            side="LONG"
        elif rg=="TREND_DOWN" and m5=="DOWN" and b.High>=b.EMA9-.15*atr and a.Close<b.Low and a.Close<a.Open:
            side="SHORT"
    elif lane.startswith("ORB"):
        n=int(lane.split()[-1])
        opening=(openings or {}).get(str(n)) or opening_range(frame,n)
        if opening and 570+n<minute<=690:
            hi,lo,_,_=opening
            if rg=="TREND_UP" and m5=="UP" and b.Close<=hi<a.Close:
                side="LONG"
            elif rg=="TREND_DOWN" and m5=="DOWN" and b.Close>=lo>a.Close:
                side="SHORT"
        hold=15
    elif lane=="POWER HOUR":
        # Same-day opening range saved from earlier verified scans, never
        # infer a missing opening return from the current quote.
        opening=(openings or {}).get("30") or opening_range(frame,30)
        if opening and 930<minute<=945:
            _,_,end,op=opening
            if end>op and rg=="TREND_UP" and m5=="UP" and a.Close>b.High:
                side="LONG"
            elif end<op and rg=="TREND_DOWN" and m5=="DOWN" and a.Close<b.Low:
                side="SHORT"
        hold=15
    elif lane=="FALSE BREAKOUT" and rg=="RANGE":
        hi=float(d.High.iloc[-22:-2].max()); lo=float(d.Low.iloc[-22:-2].min())
        if b.Low<lo and a.Close>lo and a.Close>a.Open and m5!="DOWN":
            side="LONG"
        elif b.High>hi and a.Close<hi and a.Close<a.Open and m5!="UP":
            side="SHORT"
        hold=10
    if side is None:
        return None,"NO_SETUP_"+rg
    want="UP" if side=="LONG" else "DOWN"
    cost=spread+2*SLIPPAGE
    risk=max(1.5*atr,2*cost)
    target_dist=2*risk
    rr=(target_dist-cost)/(risk+cost)
    if risk>3.5*atr or rr<1.10:
        return None,"COST_RISK"
    score=50+15*int(m5==want)+10*int(ready["MINUTE_15"].trend==want)+10*int(spread<=.8)+15*int(rr>=1.35)
    if score<75:
        return None,"SCORE_BELOW_75"
    sign=1 if side=="LONG" else -1
    stop=mid-sign*risk; target=mid+sign*target_dist
    return {"side":side,"strategy":lane,"methods":[lane],"after_mtf":[],
            "entry_signal":round(mid,4),"stop":round(stop,4),"target":round(target,4),
            "atr":round(atr,4),"spread":round(spread,4),"rr_net_est":round(rr,3),
            "score":score,"regime":rg,"max_hold_bars":hold},"SETUP_"+side

def advance_engine(state,frame,votes,views,blockers,*,spread,source,epic,enabled=True):
    old=state if isinstance(state,dict) and state.get("schema")==SCHEMA else {}
    if not enabled:
        return {**old,"schema":SCHEMA,"status":"DISABLED"}
    out={**old,"schema":SCHEMA,"status":"FORWARD_PAPER_ONLY","lanes":{}}
    if source!="Capital.com DEMO REST" or epic!="US500" or not _valid_frame(frame,allow_gaps=True):
        return {**old,"schema":SCHEMA,"status":"INVALID_M1"}
    stamp=frame.index[-1].isoformat()
    day=frame.index[-1].tz_convert(NY).date().isoformat()
    openings=dict(old.get("openings") or {}) if old.get("opening_day")==day else {}
    for n in (5,15,30):
        current=opening_range(frame,n)
        if current is not None:
            openings[str(n)]=current
    out.update(opening_day=day,openings=openings)
    raw=[v for v in votes or [] if isinstance(v,dict) and v.get("Setup OHLC") in ("LONG","SHORT")]
    conflict=len({v["Setup OHLC"] for v in raw})>1
    gates=tuple(blockers or ())+(("RAW_CONFLICT",) if conflict else ())
    for lane in LANES:
        previous=(old.get("lanes") or {}).get(lane) or {}
        try:
            def candidate_factory(f,_votes,c):
                return signal(lane,f,views,c,openings)
            saved=advance_raw_paper(previous,frame,[],gates+smart_blockers(previous,frame.index[-1]),
                       spread=spread,source=source,epic=epic,candidate_factory=candidate_factory)
            saved["invalidated_rows"]=(saved.get("invalidated_rows") or [])[-8:]
            out["lanes"][lane]=saved
        except (ValueError,TypeError,KeyError,OverflowError,IndexError,RuntimeError,ArithmeticError,AttributeError) as exc:
            out["lanes"][lane]={**previous,"last_reason":"ERROR_"+type(exc).__name__}
    if stamp!=old.get("last_candle_utc"):
        tally=Counter(old.get("scan_counts") or {})
        tally["observed"]+=1
        tally["blocked" if gates else "unblocked"]+=1
        tally["raw_direction" if raw else "no_raw_direction"]+=1
        out["scan_counts"]=dict(tally)
        rows=list(old.get("signal_log") or [])
        if raw or any(v.get("last_setup_utc")==stamp for v in out["lanes"].values()):
            rows.append({"utc":stamp,"raw":[{"method":v.get("Strategia"),"side":v["Setup OHLC"],"after_mtf":v.get("Po filtrze MTF")} for v in raw],
                         "gates":list(gates),"lanes":{k:v.get("last_reason") for k,v in out["lanes"].items()}})
            out["signal_log_total"]=int(old.get("signal_log_total",0))+1
        out["signal_log"]=rows[-SIGNAL_CAP:]
        out["last_candle_utc"]=stamp
    return out

def engine_summary(state):
    if not isinstance(state,dict):
        return []
    output=[]
    for lane in LANES:
        s=(state.get("lanes") or {}).get(lane) or {}
        m=battle_metrics(s)
        rows=m.pop("rows")
        measured=[x for x in rows if x.get("mae_lb_pts") is not None and x.get("mfe_lb_pts") is not None]
        output.append({"lane":lane,"started":s.get("started",0),"opened":s.get("opened",0),
                       "closed_total":s.get("closed_total",0),"retained":m["n"],"net":m["net"],"ev":m["ev"],
                       "pf":m["pf"],"dd":m["dd"],"stress2":m["stress_2"],"sessions":m["sessions"],
                       "long":sum(x.get("side")=="LONG" for x in rows),"short":sum(x.get("side")=="SHORT" for x in rows),
                       "mae_mfe_n":len(measured),"last_reason":s.get("last_reason","NOT_STARTED"),
                       "last_candle":s.get("last_candle_utc"),"status":m["status"]})
    return output

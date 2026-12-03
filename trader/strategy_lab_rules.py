"""FOKU$ specification 2026-12-03, independently versioned hypotheses.
All functions consume CLOSED US500 CFD bars only. No broker orders.
Session context is computed from full, verified RTH bars, not an index proxy.
"""
from __future__ import annotations
from math import isfinite
from datetime import date,timedelta
from zoneinfo import ZoneInfo
import pandas as pd
import numpy as np
from .strategy_lab_registry import BY_ID

VERSION="1.0-sampled"
NY=ZoneInfo("America/New_York")
OHLC_IDS=tuple(f"S{i:02}" for i in list(range(1,31))+list(range(34,41)))
EXTERNAL_IDS=tuple(k for k in BY_ID if k not in OHLC_IDS)
SESSION_IDS={"S12","S13","S14","S16","S17","S30","S38","S39","S40"}
M5_IDS={"S01","S04","S06","S07","S08","S09","S18","S19","S23","S24","S25","S26","S28","S34","S35","S37"}
TF={k:("MINUTE_5" if k in M5_IDS else "MINUTE") for k in OHLC_IDS}
# NYSE cash-session calendar, not the CFD trading calendar. Source:
# https://www.nyse.com/trade/hours-calendars (checked 2026-12-03).
HOLIDAYS=set("2026-01-01 2026-01-19 2026-02-16 2026-04-03 2026-05-25 2026-06-19 2026-07-03 2026-09-07 2026-11-26 2026-12-25 2027-01-01 2027-01-18 2027-02-15 2027-03-26 2027-05-31 2027-06-18 2027-07-05 2027-09-06 2027-11-25 2027-12-24".split())
EARLY={"2026-11-27","2026-12-24","2027-11-26"}
STEP={"MINUTE":1,"MINUTE_5":5,"MINUTE_15":15}

def session_bounds(day):
    if day.year not in (2026,2027):
        return None
    if day.weekday()>=5 or day.isoformat() in HOLIDAYS:
        return None
    start=pd.Timestamp(day,tz=NY)+pd.Timedelta(hours=9,minutes=30)
    close=pd.Timestamp(day,tz=NY)+pd.Timedelta(hours=13 if day.isoformat() in EARLY else 16)
    return start.tz_convert("UTC"),close.tz_convert("UTC")

def previous_session(day):
    for i in range(1,10):
        d=day-timedelta(days=i)
        if session_bounds(d) is not None:
            return d
    return None

def valid_ohlc(frame):
    if not isinstance(frame,pd.DataFrame) or not isinstance(frame.index,pd.DatetimeIndex) or frame.index.tz is None or frame.index.has_duplicates or not frame.index.is_monotonic_increasing:
        return False
    if not {"Open","High","Low","Close"}.issubset(frame.columns) or not len(frame):
        return False
    a=frame[["Open","High","Low","Close"]].to_numpy(dtype=float)
    return bool(np.isfinite(a).all() and (a>0).all() and
                (a[:,2]<=np.minimum(a[:,0],a[:,3])).all() and
                (a[:,1]>=np.maximum(a[:,0],a[:,3])).all())

def wilder(series,n):
    """SMA seed followed by Wilder's recursive average; no lookahead."""
    values=np.asarray(series,dtype=float); out=np.full(len(values),np.nan)
    run=[]; prior=None
    for i,x in enumerate(values):
        if not isfinite(x):
            run=[];prior=None;continue
        if prior is None:
            run.append(x)
            if len(run)<n:continue
            prior=float(np.mean(run))
        else:
            prior=(prior*(n-1)+x)/n
        out[i]=prior
    return pd.Series(out,index=series.index)

def features(frame,tick):
    d=frame[["Open","High","Low","Close"]].astype(float).copy()
    O,H,L,C=d.Open,d.High,d.Low,d.Close
    tr=pd.concat([H-L,(H-C.shift()).abs(),(L-C.shift()).abs()],axis=1).max(axis=1)
    d["ATR"]=wilder(tr,14);d["B"]=np.maximum(tick,.1*d.ATR.shift())
    for n in (9,21,50):
        d["E"+str(n)]=C.ewm(span=n,adjust=False).mean()
    d["UP"]=(d.E9>d.E21)&(d.E21>d.E50)&(d.E50>d.E50.shift(3))
    d["DOWN"]=(d.E9<d.E21)&(d.E21<d.E50)&(d.E50<d.E50.shift(3))
    for n in (5,10,20):
        d["HH"+str(n)]=H.shift().rolling(n).max()
        d["LL"+str(n)]=L.shift().rolling(n).min()
    gain=wilder(C.diff().clip(lower=0),14);loss=wilder(-C.diff().clip(upper=0),14)
    d["RSI"]=100-100/(1+gain/loss.replace(0,np.nan))
    d.loc[(loss==0)&(gain>0),"RSI"]=100
    d.loc[(loss==0)&(gain==0),"RSI"]=50
    up=H.diff();down=-L.diff()
    plus=pd.Series(np.where((up>down)&(up>0),up,0.),index=d.index)
    minus=pd.Series(np.where((down>up)&(down>0),down,0.),index=d.index)
    d["DIp"]=100*wilder(plus,14)/d.ATR.replace(0,np.nan)
    d["DIm"]=100*wilder(minus,14)/d.ATR.replace(0,np.nan)
    dx=100*(d.DIp-d.DIm).abs()/(d.DIp+d.DIm).replace(0,np.nan)
    dx=dx.mask((d.DIp+d.DIm)==0,0.)
    d["ADX"]=wilder(dx,14)
    d["SMA"]=C.rolling(20).mean();d["Sigma"]=C.rolling(20).std(ddof=0)
    d["BBU"]=d.SMA+2*d.Sigma;d["BBL"]=d.SMA-2*d.Sigma
    d["BW"]=d.BBU-d.BBL;d["Z"]=(C-d.SMA)/d.Sigma.replace(0,np.nan)
    macd=C.ewm(span=12,adjust=False).mean()-C.ewm(span=26,adjust=False).mean()
    d["MACD"]=macd-macd.ewm(span=9,adjust=False).mean()
    # Supertrend 10,3: final bands use preceding close and band; seed DOWN.
    atr10=wilder(tr,10); upper=(H+L)/2+3*atr10; lower=(H+L)/2-3*atr10
    state=np.zeros(len(d),dtype=int);u=l=None;direction=-1
    for i in range(len(d)):
        if not isfinite(upper.iloc[i]):continue
        bu,bl=float(upper.iloc[i]),float(lower.iloc[i])
        if u is None:
            u,l=bu,bl
        else:
            pc=float(C.iloc[i-1])
            u=bu if bu<u or pc>u else u
            l=bl if bl>l or pc<l else l
            if direction<0 and C.iloc[i]>u:direction=1
            elif direction>0 and C.iloc[i]<l:direction=-1
        state[i]=direction
    d["ST"]=state
    return d

def pivots(d,side):
    a=d.High.to_numpy() if side=="high" else d.Low.to_numpy()
    cmp=(lambda x,y:x>y) if side=="high" else (lambda x,y:x<y)
    return [i for i in range(2,len(a)-2) if all(cmp(a[i],a[j]) for j in (i-2,i-1,i+1,i+2))]

def _result(long,short,event=None):
    if long and short:return "WAIT","CONFLICT",None
    if long:return "LONG","CONDITIONS_MET_LONG",event
    if short:return "SHORT","CONDITIONS_MET_SHORT",event
    return "WAIT","CONDITION_FALSE",None

def _missing(reason):
    return "DATA_MISSING",reason,None

def cross_up(a,b,c,d):
    return a<=b and c>d

def cross_down(a,b,c,d):
    return a>=b and c<d

def exact_range(frame,start,end):
    """Full one-minute close-labelled interval; never interpolate."""
    expected=pd.date_range(start+pd.Timedelta(minutes=1),end,freq="min")
    bars=frame.loc[(frame.index>start)&(frame.index<=end)]
    if not len(expected) or not bars.index.equals(expected.tz_convert(bars.index.tz)):
        return None
    if not valid_ohlc(bars):return None
    return {"high":float(bars.High.max()),"low":float(bars.Low.min()),
            "open":float(bars.Open.iloc[0]),"close":float(bars.Close.iloc[-1])}

def session_book(old,frame,at,history=None):
    """Persist only proven complete daily aggregates / opening windows."""
    day=at.tz_convert(NY).date(); key=day.isoformat()
    prev=old if isinstance(old,dict) else {}
    today=dict(prev.get("today") or {}) if prev.get("day")==key else {}
    daily=dict(prev.get("daily") or {})
    bounds=session_bounds(day)
    if bounds:
        start,end=bounds
        for n in (5,15,30):
            stop=start+pd.Timedelta(minutes=n)
            if at>=stop:
                for bars in (frame,history):
                    if not valid_ohlc(bars):continue
                    row=exact_range(bars,start,stop)
                    if row:today[str(n)]=row
        # Only full-length cash sessions qualify for S39/40.
        t=start+pd.Timedelta(minutes=330)
        if (end-start).total_seconds()==390*60 and at>=t:
            for bars in (frame,history):
                if valid_ohlc(bars) and t in bars.index:
                    today["1500"]=float(bars.loc[t,"Close"])
    for bars in (frame,history):
        if not valid_ohlc(bars):continue
        for d in set(bars.index.tz_convert(NY).date):
            b=session_bounds(d)
            if b and b[1]<=at:
                row=exact_range(bars,*b)
                if row:daily[d.isoformat()]=row
    daily={k:daily[k] for k in sorted(daily)[-40:]}
    return {"day":key,"today":today,"daily":daily}

def session_inputs(book,at):
    day=at.tz_convert(NY).date(); prior=previous_session(day)
    daily=book.get("daily",{}); previous=daily.get(prior.isoformat()) if prior else None
    # ATR D1 requires 15 successive complete prior RTH days, not arbitrary 14 rows.
    keys=[]; d=prior
    for _ in range(40):
        if d is None or d.isoformat() not in daily:break
        keys.append(d.isoformat());d=previous_session(d)
    atr=None
    if len(keys)>=15:
        rows=[daily[k] for k in reversed(keys)]
        trs=[max(b["high"]-b["low"],abs(b["high"]-a["close"]),abs(b["low"]-a["close"]))
             for a,b in zip(rows,rows[1:])]
        atr=float(wilder(pd.Series(trs),14).iloc[-1])
    return previous,atr

def evaluate(sid,d,*,context=None,mtf=None):
    """Return action, reason_code, event key. d is a prepared closed prefix."""
    if sid in EXTERNAL_IDS:return _missing("REQUIRED_EXTERNAL_DATA")
    if sid not in OHLC_IDS:raise ValueError("Unknown ID")
    if d is None or len(d)<250:return _missing("WARMUP_250")
    a,p=d.iloc[-1],d.iloc[-2]; b=float(a.B)
    if not isfinite(b) or not isfinite(a.ATR) or a.ATR<=0:return _missing("INVALID_ATR")
    C,O,H,L=a.Close,a.Open,a.High,a.Low
    P=p.Close; up=bool(a.UP);down=bool(a.DOWN)
    long=short=False;event=None
    n=int(sid[1:])
    if n==1:
        long=up and C>a.HH10 and P<=p.HH10;short=down and C<a.LL10 and P>=p.LL10
    elif n in (2,3,4):
        e=a.E9 if n==2 else a.E21 if n==3 else a.E50
        u=up if n!=4 else a.E50>p.E50 and a.E21>a.E50
        v=down if n!=4 else a.E50<p.E50 and a.E21<a.E50
        long=u and L<=e+b and C>e and C>O and (n!=2 or P>p.E21)
        short=v and H>=e-b and C<e and C<O and (n!=2 or P<p.E21)
    elif n==5:
        long=cross_up(p.E9,p.E21,a.E9,a.E21) and C>a.E50
        short=cross_down(p.E9,p.E21,a.E9,a.E21) and C<a.E50
    elif n==6:
        long=up and not p.UP and C>a.E9;short=down and not p.DOWN and C<a.E9
    elif n==7:
        long=a.ST==1 and p.ST==-1 and C>a.E50;short=a.ST==-1 and p.ST==1 and C<a.E50
    elif n==8:
        long=a.ADX>25 and a.ADX>p.ADX and a.DIp>a.DIm and C>a.HH10
        short=a.ADX>25 and a.ADX>p.ADX and a.DIm>a.DIp and C<a.LL10
    elif n==9:
        ph,pl=pivots(d,"high"),pivots(d,"low")
        if min(len(ph),len(pl))<2:return "WAIT","PIVOTS_INSUFFICIENT",None
        h0,h1=d.High.iloc[ph[-2]],d.High.iloc[ph[-1]];l0,l1=d.Low.iloc[pl[-2]],d.Low.iloc[pl[-1]]
        long=h1>h0 and l1>l0 and C>h1+b;short=h1<h0 and l1<l0 and C<l1-b
    elif n==10:
        if not mtf or not all(k in mtf for k in ("MINUTE_5","MINUTE_15")):return _missing("M5_M15_REQUIRED")
        m,k=mtf["MINUTE_5"].iloc[-1],mtf["MINUTE_15"].iloc[-1]
        long=m.UP and k.UP and C>a.HH10 and P<=p.HH10;short=m.DOWN and k.DOWN and C<a.LL10 and P>=p.LL10
    elif n==11:
        tight=a.HH20-a.LL20<=4*a.ATR and abs(C-O)>=.6*a.ATR
        long=tight and C>a.HH20+b;short=tight and C<a.LL20-b
    elif n in (12,13,14,16,17,30,38,39,40):
        at=d.index[-1]; bounds=session_bounds(at.tz_convert(NY).date())
        if at.tz_convert(NY).year not in (2026,2027):return _missing("RTH_CALENDAR")
        if not bounds or not bounds[0]<at<bounds[1]:return "WAIT","OUTSIDE_RTH",None
        minute=int((at-bounds[0]).total_seconds()/60)
        if n in (12,13,14):
            k={12:5,13:15,14:30}[n];end=120 if n==14 else 90
            if not k<minute<end:return "WAIT","ORB_WINDOW",None
            opening=(context or {}).get("today",{}).get(str(k))
            if not opening:return _missing("FULL_OPENING_RANGE")
            long=P<=opening["high"]+b<C;short=P>=opening["low"]-b>C
        else:
            prev,atr=session_inputs(context or {},at)
            if not prev:return _missing("PREVIOUS_FULL_RTH")
            if n==16:long=P<=prev["high"]+b<C
            elif n==17:short=P>=prev["low"]-b>C
            elif n in (30,38):
                if not atr or not isfinite(atr):return _missing("D1_ATR14_15_SESSIONS")
                opening=(context or {}).get("today",{}).get("5")
                if not opening:return _missing("OPENING_PRICE")
                gap=opening["open"]-prev["close"]
                window=(10<minute<90) if n==30 else minute>5
                long=window and gap<=-.5*atr and C>a.HH5 and (n==30 or C<prev["close"])
                short=window and gap>=.5*atr and C<a.LL5 and (n==30 or C>prev["close"])
            else:
                if minute!=360 or (bounds[1]-bounds[0]).total_seconds()!=390*60:return "WAIT","NOT_1530_ET",None
                today=(context or {}).get("today",{}); opening=today.get("30");mid=today.get("1500")
                if not opening or (n==40 and mid is None):return _missing("MORNING_OR_1500_CLOSE")
                morning=opening["close"]-prev["close"]
                long=morning>0 and (n==39 or C>mid);short=morning<0 and (n==39 or C<mid)
                event="RTH:"+at.tz_convert(NY).date().isoformat()
    elif n==15:
        # Scan at most ten preceding bars. Freeze the breakout level and buffer.
        for i in range(len(d)-2,max(19,len(d)-12),-1):
            q=d.iloc[i];buf=float(q.B)
            if not isfinite(buf):continue
            for sign,level in ((1,q.HH20),(-1,q.LL20)):
                if not isfinite(level):continue
                if sign*(q.Close-level)<=buf:continue
                prior=d.iloc[i-1]
                prior_level=prior.HH20 if sign==1 else prior.LL20
                if sign*(prior.Close-prior_level)>prior.B:continue
                after=d.iloc[i+1:-1]
                if sign==1 and (after.Close<level-2*buf).any():continue
                if sign==-1 and (after.Close>level+2*buf).any():continue
                if sign==1 and level-buf<=L<=level+buf and C>level+buf and C>O:
                    return "LONG","CONDITIONS_MET_LONG","BREAK:"+d.index[i].isoformat()+":L"
                if sign==-1 and level-buf<=H<=level+buf and C<level-buf and C<O:
                    return "SHORT","CONDITIONS_MET_SHORT","BREAK:"+d.index[i].isoformat()+":S"
    elif n==18:
        long=C>a.HH20+b and P<=p.HH20+p.B;short=C<a.LL20-b and P>=p.LL20-p.B
    elif n==19:
        squeeze=p.BW<=d.BW.iloc[-102:-2].quantile(.2) and a.BW>p.BW
        long=squeeze and C>a.BBU;short=squeeze and C<a.BBL
    elif n==20:
        long=C-O>=1.2*p.ATR and C>=H-.2*(H-L) and C>a.HH10
        short=O-C>=1.2*p.ATR and C<=L+.2*(H-L) and C<a.LL10
    elif n==21:
        long=L<a.LL20-b and C>a.LL20+b and C>O;short=H>a.HH20+b and C<a.HH20-b and C<O
    elif n==22:
        ph,pl=pivots(d.iloc[:-1],"high"),pivots(d.iloc[:-1],"low")
        if not ph and not pl:return "WAIT","PIVOTS_INSUFFICIENT",None
        if pl:
            lo=d.Low.iloc[pl[-1]]
            long=p.Low<lo-p.B and P>lo+p.B and C>p.High
        if ph:
            hi=d.High.iloc[ph[-1]]
            short=p.High>hi+p.B and P<hi-p.B and C<p.Low
    elif n in (23,24,25,26):
        for sign,kind in ((1,"low"),(-1,"high")):
            if n==23 and sign==-1 or n==24 and sign==1:continue
            pp=pivots(d,kind)
            if len(pp)<2:continue
            i,j=pp[-2:];x=d.iloc[i];y=d.iloc[j];ok=False
            if n in (23,24):
                if not 5<=j-i<=30:continue
                ok=(abs(y.Low-x.Low)<=.3*a.ATR and C>d.High.iloc[i+1:j].max()+b) if sign==1 else (abs(y.High-x.High)<=.3*a.ATR and C<d.Low.iloc[i+1:j].min()-b)
            elif len(d)-1-(j+2)<=10:
                delta=5 if n==25 else 0
                ix="RSI" if n==25 else "MACD"
                if sign==1:ok=y.Low<x.Low and (y[ix]-x[ix]>=delta if n==25 else y[ix]>x[ix]) and C>y.High
                else:ok=y.High>x.High and (x[ix]-y[ix]>=delta if n==25 else y[ix]<x[ix]) and C<y.Low
            if ok:
                return ("LONG" if sign==1 else "SHORT"),"CONDITIONS_MET","PIVOT:"+d.index[j].isoformat()+":"+str(sign)
    elif n==27:
        body=abs(p.Close-p.Open);width=p.High-p.Low
        if body>0 and width>0:
            long=p.Low<=p.LL20+p.B and min(p.Open,p.Close)-p.Low>=2*body and P>=p.High-width/3 and C>p.High
            short=p.High>=p.HH20-p.B and p.High-max(p.Open,p.Close)>=2*body and P<=p.Low+width/3 and C<p.Low
    elif n==28:
        long=P<p.Open and C>O and O<=P and C>=p.Open and L<=a.LL20+b
        short=P>p.Open and C<O and O>=P and C<=p.Open and H>=a.HH20-b
    elif n==29:
        move=P-d.Close.iloc[-7]
        long=move<=-3*p.ATR and C>p.High and C>O;short=move>=3*p.ATR and C<p.Low and C<O
    elif n==34:
        long=a.ADX<20 and L<a.BBL and C>a.BBL and C>O
        short=a.ADX<20 and H>a.BBU and C<a.BBU and C<O
    elif n==35:
        long=a.ADX<20 and cross_up(p.RSI,30,a.RSI,30);short=a.ADX<20 and cross_down(p.RSI,70,a.RSI,70)
    elif n==36:
        tight=a.ADX<20 and 2*a.ATR<=a.HH20-a.LL20<=5*a.ATR
        long=tight and L<=a.LL20+b and C>a.LL20+b and C>O
        short=tight and H>=a.HH20-b and C<a.HH20-b and C<O
    elif n==37:
        long=a.ADX<20 and a.Sigma>0 and cross_up(p.Z,-2,a.Z,-2)
        short=a.ADX<20 and a.Sigma>0 and cross_down(p.Z,2,a.Z,2)
    return _result(long,short,event)

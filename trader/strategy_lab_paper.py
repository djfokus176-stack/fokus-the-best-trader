"""Independent S01-S50 PAPER portfolios using actually OBSERVED BID/ASK.
Not tick-by-tick execution: the worker reads the existing quote cache once
per successful M1 scan. Entries/exits use the next fresh observed snapshot;
unobserved intraminute touches are never represented as fills. No orders.
"""
from __future__ import annotations
from datetime import datetime,timezone
from math import isfinite,ceil,floor
from hashlib import sha256
from zoneinfo import ZoneInfo
import pandas as pd
from .strategy_lab_registry import BY_ID
from .strategy_lab_rules import (OHLC_IDS,EXTERNAL_IDS,VERSION,TF,STEP,NY,
    valid_ohlc,features,evaluate,session_book,session_bounds,SESSION_IDS)

SOURCE="Capital.com DEMO REST"
SCHEMA=1
# Durable checkpoint is capped at 2.5 MB. Stop admitting new positions
# rather than silently deleting an actual position or its economic history.
MAX_TRADES=200
MAX_LOG=240
MAX_VOICE=24
PL=ZoneInfo("Europe/Warsaw")
EXPLICIT_EVENTS={"S01","S05","S06","S07","S10","S12","S13","S14","S16","S17","S18","S22","S27","S35","S37","S39","S40"}

def _stamp(value):
    try:
        t=pd.Timestamp(value)
        if pd.isna(t) or t.tzinfo is None:return None
        return t.tz_convert("UTC")
    except (ValueError,TypeError,OverflowError):return None

def observed_quote(record,at,max_age=12):
    """Strict provenance/time/price checks; cached status alone is not freshness."""
    if not isinstance(record,dict) or record.get("epic")!="US500" or record.get("source")!=SOURCE:
        return None
    if record.get("fresh") is not True or record.get("delay_seconds")!=0:
        return None
    received=_stamp(record.get("received_utc"));vendor=_stamp(record.get("broker_update_utc"))
    if received is None or vendor is None or not 0<=(at-received).total_seconds()<=max_age or not 0<=(at-vendor).total_seconds()<=max_age:
        return None
    status=record.get("broker_status")
    if status=="STREAMING_ACTIVE":
        raw=record.get("samples")
        if not isinstance(raw,list) or not raw or not isinstance(raw[-1],dict) or raw[-1].get("transport")!="CAPITAL_WS_V1":return None
    elif status!="TRADEABLE":return None
    try:
        bid,ask,spread=[float(record[k]) for k in ("bid","ask","spread")]
    except (KeyError,ValueError,TypeError,OverflowError):return None
    if not all(isfinite(x) for x in (bid,ask,spread)) or not 0<bid<=ask or spread<0 or abs(ask-bid-spread)>.001:
        return None
    return {"utc":vendor.isoformat(),"bid":bid,"ask":ask,"mid":(bid+ask)/2,"spread":spread}

def _round_grid(x,tick,up):
    return round((ceil(x/tick-1e-9) if up else floor(x/tick+1e-9))*tick,8)

def entry_from_quote(signal,q,tick,slip,commission):
    """Relative stop/target calculated from modeled executable entry, not close."""
    side=signal["side"];long=side=="LONG"
    risk=_round_grid(float(signal["atr"]),tick,True)
    if not isfinite(risk) or risk<=0 or q["spread"]>.25*risk:
        return None
    entry=_round_grid(q["ask"]+slip if long else q["bid"]-slip,tick,long)
    stop=_round_grid(entry-risk if long else entry+risk,tick,not long)
    target=_round_grid(entry+1.5*risk if long else entry-1.5*risk,tick,long)
    if not (stop<entry<target if long else target<entry<stop):return None
    at=_stamp(q["utc"]); bounds=session_bounds(at.tz_convert(NY).date())
    end=at+pd.Timedelta(minutes=20*STEP[signal["tf"]])
    if signal["sid"] in SESSION_IDS:
        if not bounds or not bounds[0]<=at<bounds[1]:
            return None
        minute=(at-bounds[0]).total_seconds()/60
        if signal["sid"] in ("S12","S13","S30") and minute>=90:return None
        if signal["sid"]=="S14" and minute>=120:return None
    if bounds and bounds[0]<=at<bounds[1]:
        end=bounds[1] if signal["sid"] in ("S39","S40") else min(end,bounds[1])
    return {**signal,"status":"OPEN","opened_utc":q["utc"],"entry_bid":q["bid"],
        "entry_ask":q["ask"],"entry_mid":q["mid"],"entry_exec":entry,
        "stop":stop,"target":target,"risk_pts":abs(entry-stop),
        "time_stop_utc":end.isoformat(),"tick_model":tick,"slippage_model":slip,
        "commission_model":commission,"last_quote_utc":q["utc"],
        "mae_observed":0.,"mfe_observed":0.}

def settle_position(p,q):
    """Actual observed quote, adverse model slippage; never double count spread."""
    if _stamp(q["utc"])<=_stamp(p["last_quote_utc"]):return dict(p),None
    long=p["side"]=="LONG";sign=1 if long else -1
    current=q["bid"] if long else q["ask"]
    move=sign*(q["mid"]-p["entry_mid"])
    row={**p,"last_quote_utc":q["utc"],
         "mae_observed":round(max(p["mae_observed"],-move),5),
         "mfe_observed":round(max(p["mfe_observed"],move),5)}
    if (current<=p["stop"] if long else current>=p["stop"]):status="CLOSED_SL"
    elif (current>=p["target"] if long else current<=p["target"]):status="CLOSED_TP"
    elif _stamp(q["utc"])>=_stamp(p["time_stop_utc"]):status="CLOSED_TIMEOUT"
    else:return row,None
    exit_exec=_round_grid(current-sign*p["slippage_model"],p["tick_model"],not long)
    gross_mid=sign*(q["mid"]-p["entry_mid"])
    net=sign*(exit_exec-p["entry_exec"])-p["commission_model"]
    row.update(status=status,closed_utc=q["utc"],exit_bid=q["bid"],exit_ask=q["ask"],
        exit_exec=exit_exec,exit_mid=q["mid"],gross_mid_pts=round(gross_mid,5),
        cost_pts=round(gross_mid-net,5),pnl_pts=round(net,5))
    return None,row

def _fresh_frames(snapshots,at,tick):
    out={};why={}
    main=snapshots.get("MINUTE")
    anchor=_stamp(getattr(main,"confirmed_utc",None))
    if anchor is None:return out,{"MINUTE":"NO_CONFIRMED_M1"}
    for tf,step in STEP.items():
        s=snapshots.get(tf);f=getattr(s,"frame",None)
        if not getattr(s,"good",False) or getattr(s,"source",None)!=SOURCE or getattr(s,"epic",None)!="US500" or getattr(s,"resolution",None)!=tf:
            why[tf]="UNVERIFIED_"+tf;continue
        if not valid_ohlc(f):
            why[tf]="INVALID_OHLC";continue
        f=f.loc[f.index<=anchor]
        if len(f)<250:
            why[tf]="WARMUP_250";continue
        f=f.iloc[-350:]
        if not 0<=(anchor-f.index[-1]).total_seconds()<60*step or not 0<=(at-f.index[-1]).total_seconds()<=60*(3*step+1):
            why[tf]="STALE_OR_UNALIGNED";continue
        # The last 250 bars must be consecutive; older history cannot bridge
        # a missing candle. Rewarm after a session gap if not independently verified.
        breaks=(f.index.to_series().diff()!=pd.Timedelta(minutes=step))
        last_break=np_last_true(breaks)
        f=f.iloc[last_break:]
        if len(f)<250:
            why[tf]="WARMUP_AFTER_GAP";continue
        out[tf]=features(f,tick)
    return out,why

def np_last_true(series):
    return max(i for i,v in enumerate(series.to_list()) if v)

def _log(data,lane,sid,reason,at,bar=None,side=None,event=None):
    counts=dict(lane.get("counts") or {})
    counts[reason]=int(counts.get(reason,0))+1
    old=lane.get("reason")
    lane.update(counts=counts,reason=reason,last_analysis=at.isoformat())
    if bar is not None:lane["bar"]=bar
    if old!=reason or side in ("LONG","SHORT"):
        item={"sid":sid,"utc":at.isoformat(),"bar":bar,"reason":reason,"side":side,"event":event}
        data["log_total"]=int(data.get("log_total",0))+1
        data["log"]=(data["log"]+[item])[-MAX_LOG:]

def _voice(data,p,kind):
    text=("Otwieram pozycję " if kind=="OPEN" else "Zamykam pozycję ")+p["side"]+" PAPER. Strategia "+BY_ID[p["sid"]]["name"]+"."
    if kind!="OPEN":
        status={"CLOSED_TP":" Take Profit.","CLOSED_SL":" Stop Loss.","CLOSED_TIMEOUT":" Limit czasu."}[p["status"]]
        text+=status+" Wynik "+format(p["pnl_pts"],"+.2f")+" punktu."
    data["voice"]=(data["voice"]+[{"id":p["id"]+":"+kind,"text":text,"utc":p.get("closed_utc",p.get("opened_utc"))}])[-MAX_VOICE:]

def _daily_loss(lane,at):
    day=at.tz_convert(PL).date()
    pnl=[p["pnl_pts"] for p in lane.get("closed",[]) if _stamp(p.get("closed_utc")) is not None and _stamp(p["closed_utc"]).tz_convert(PL).date()==day]
    run=peak=dd=0.
    for value in pnl:
        run+=value;peak=max(peak,run);dd=max(dd,peak-run)
    return dd

def lab_capacity(state):
    """Count all retained positions including reserved slots, without eviction."""
    lanes=(state or {}).get("lanes") or {}
    reserved=sum(len(v.get("closed") or [])+int(bool(v.get("active")))+int(bool(v.get("pending")))
                 for v in lanes.values())
    cap=(state or {}).get("capacity") or {}
    return {"reserved":reserved,"max":MAX_TRADES,
            "remaining":max(0,MAX_TRADES-reserved),
            "admission":bool(cap.get("admission",False)) and reserved<MAX_TRADES}


def _observe_busy_bar(lane,sid,frames,book):
    """Consume current condition/event while busy; never open a second slot.

    Missing or skipped data cannot be interpreted as a fresh condition edge.
    """
    d=frames.get(TF[sid])
    if d is None:
        lane["condition"]="DATA_MISSING"
        return
    bar=d.index[-1].isoformat()
    if lane.get("bar")==bar:return
    action,_,event=evaluate(sid,d,context=book,mtf=frames)
    lane.update(bar=bar,condition=action)
    if event is not None and action in ("LONG","SHORT"):
        consumed=dict(lane.get("last_event") or {})
        consumed[action]=event
        lane["last_event"]=consumed


def advance_lab(state,snapshots,record,blockers,*,now=None,history=None,
                enabled=True,disabled=(),tick=.1,slip=.25,commission=0.,admit=True):
    at=_stamp(now if now is not None else datetime.now(timezone.utc))
    if at is None:raise ValueError("Invalid clock")
    if not all(isfinite(x) and x>=0 for x in (tick,slip,commission)) or tick<=0:raise ValueError("Invalid execution model")
    old=state if isinstance(state,dict) and state.get("schema")==SCHEMA else {}
    data={**old,"schema":SCHEMA,"version":VERSION,"lanes":{},
          "log":list(old.get("log") or []),"voice":list(old.get("voice") or []),
          "heartbeat":at.isoformat(),"status":"FORWARD_OBSERVED_QUOTES_PAPER" if enabled else "DISABLED"}
    data.pop("scan_status",None)
    # Every strategy has an independent slot and actual closed ledger.
    # An unrelated H1/AUTO drawdown does not veto an M1-only strategy.
    gates=tuple(x for x in (blockers or ()) if x not in ("INCOMPLETE_MTF","PAPER_DAILY_DRAWDOWN_LIMIT"))
    market_ok=not any(x in gates for x in ("MARKET_NOT_TRADEABLE","MARKET_CLOSED"))
    q=observed_quote(record,at) if market_ok else None
    frames,missing=_fresh_frames(snapshots,at,tick)
    m1=getattr(snapshots.get("MINUTE"),"frame",None)
    if getattr(snapshots.get("MINUTE"),"good",False) and valid_ohlc(m1) and m1.index[-1]<=at:
        data["session_book"]=session_book(old.get("session_book"),m1,m1.index[-1],history)
    book=data.get("session_book") or {}
    previous=old.get("lanes") or {}
    reserved=lab_capacity(old)["reserved"]
    for sid in BY_ID:
        prior=previous.get(sid) or {}
        lane={**prior,"closed":list(prior.get("closed") or [])}
        data["lanes"][sid]=lane
        if sid in EXTERNAL_IDS:
            lane["reason"]="DATA_MISSING_EXTERNAL"
            continue
        active=lane.get("active"); pending=lane.get("pending")
        if active:
            _observe_busy_bar(lane,sid,frames,book)
            if q:
                updated,closed=settle_position(active,q)
                lane["active"]=updated
                if closed:
                    lane["closed"].append(closed);_voice(data,closed,"CLOSE")
                    _log(data,lane,sid,closed["status"],at,side=closed["side"],event=closed["id"])
                else:_log(data,lane,sid,"ALREADY_OPEN",at)
            else:_log(data,lane,sid,"OPEN_WAIT_FRESH_QUOTE",at)
            # Do not evaluate a second entry while active or on close scan.
            continue
        on=enabled and sid not in disabled
        if pending:
            _observe_busy_bar(lane,sid,frames,book)
            age=(at-_stamp(pending["detected_utc"])).total_seconds()
            if not on or age>180 or gates:
                lane["pending"]=None
                _log(data,lane,sid,"PENDING_CANCELLED_"+("DISABLED" if not on else "EXPIRED" if age>180 else str(gates[0])),at,side=pending["side"],event=pending["id"])
                reserved-=1
                continue
            if q and _stamp(q["utc"])>_stamp(pending["detected_utc"]):
                # Require the strategy's own TF to still be verified.
                if pending["tf"] not in frames or (sid=="S10" and not all(k in frames for k in ("MINUTE_5","MINUTE_15"))):
                    _log(data,lane,sid,"PENDING_WAIT_VERIFIED_TF",at);continue
                if _daily_loss(lane,at)>=20:
                    lane["pending"]=None;reserved-=1
                    _log(data,lane,sid,"RISK_LIMIT",at);continue
                p=entry_from_quote(pending,q,pending["tick_model"],pending["slippage_model"],pending["commission_model"])
                if p is None:
                    _log(data,lane,sid,"PENDING_SPREAD_OR_SESSION",at);continue
                lane["pending"]=None;lane["active"]=p
                _voice(data,p,"OPEN");_log(data,lane,sid,"OPEN_"+p["side"],at,side=p["side"],event=p["id"])
            else:_log(data,lane,sid,"PENDING_WAIT_NEXT_QUOTE",at)
            continue
        if not on:
            _observe_busy_bar(lane,sid,frames,book)
            lane["reason"]="DISABLED"
            continue
        tf=TF[sid];d=frames.get(tf)
        if d is None:
            lane["condition"]="DATA_MISSING"
            _log(data,lane,sid,missing.get(tf,"DATA_MISSING"),at);continue
        bar=d.index[-1].isoformat()
        if lane.get("bar")==bar:continue
        action,reason,event=evaluate(sid,d,context=book,mtf=frames)
        last=d.iloc[-1]
        lane["last_features"]={k:round(float(last[k]),5) for k in ("Open","High","Low","Close","ATR","B","E9","E21","E50","ADX","RSI","HH10","LL10","HH20","LL20") if isfinite(float(last[k]))}
        lane["last_features"].update(UP=bool(last.UP),DOWN=bool(last.DOWN))
        prior_action=lane.get("condition")
        previous_bar=_stamp(lane.get("bar"))
        if previous_bar is not None and previous_bar!=d.index[-2]:
            # A gap in observation is not a known false-to-true edge.
            prior_action="DATA_MISSING"
        if prior_action is None and sid not in EXPLICIT_EVENTS and event is None and len(d)>250:
            prior_action=evaluate(sid,d.iloc[:-1],context=book,mtf=frames)[0]
        lane["condition"]=action
        if action not in ("LONG","SHORT"):
            _log(data,lane,sid,reason,at,bar);continue
        if event is not None:
            consumed=dict(lane.get("last_event") or {})
            if consumed.get(action)==event:
                _log(data,lane,sid,"DUPLICATE_EVENT",at,bar,action,event);continue
            consumed[action]=event;lane["last_event"]=consumed
        elif sid not in EXPLICIT_EVENTS and prior_action in (None,action,"DATA_MISSING"):
            _log(data,lane,sid,"NO_NEW_CONDITION_EDGE",at,bar,action);continue
        signal_id=sha256((sid+"|"+VERSION+"|US500|"+tf+"|"+bar+"|"+action).encode()).hexdigest()[:32]
        lane["last_signal"]=bar
        if gates:
            _log(data,lane,sid,"GATE_"+str(gates[0]),at,bar,action,signal_id);continue
        if q is None:
            _log(data,lane,sid,"STALE_FEED",at,bar,action,signal_id);continue
        if _daily_loss(lane,at)>=20:
            _log(data,lane,sid,"RISK_LIMIT",at,bar,action,signal_id);continue
        if not admit or reserved>=MAX_TRADES:
            _log(data,lane,sid,"ARCHIVE_CAPACITY_STOP",at,bar,action,signal_id);continue
        atr=float(d.ATR.iloc[-1])
        if q["spread"]>.25*_round_grid(atr,tick,True):
            _log(data,lane,sid,"SPREAD_HIGH",at,bar,action,signal_id);continue
        lane["pending"]={"id":signal_id,"sid":sid,"version":VERSION,"tf":tf,"side":action,
            "signal_bar":bar,"detected_utc":at.isoformat(),"reason":reason,"event":event,
            "atr":atr,"signal_close":float(d.Close.iloc[-1]),"tick_model":tick,
            "slippage_model":slip,"commission_model":commission}
        reserved+=1
        _log(data,lane,sid,"PENDING_"+action,at,bar,action,signal_id)
    data["capacity"]={"reserved":reserved,"max":MAX_TRADES,"remaining":max(0,MAX_TRADES-reserved),
                      "admission":bool(admit and enabled and reserved<MAX_TRADES),
                      "checkpoint_space_ok":bool(admit)}
    data["quote_status"]="FRESH_OBSERVED" if q else "STALE_OR_MISSING"
    data["config"]={"disabled":sorted(disabled),"tick_model":tick,"slippage_model":slip,"commission_model":commission,"enabled":bool(enabled)}
    return data

def advance_unavailable_lab(state,record,scan_status,*,now=None,market_tradeable=False):
    """Maintain existing observed-quote positions when OHLC scanning fails.

    No rule evaluation, no new entries. Cancel pending candidates immediately;
    do not retain a stale 'FRESH_OBSERVED' label across a failed scan.
    Open positions can settle only on a fresh independently observed quote
    while the broker's current scan explicitly reports TRADEABLE.
    """
    at=_stamp(now if now is not None else datetime.now(timezone.utc))
    if at is None:raise ValueError("Invalid clock")
    old=state if isinstance(state,dict) else {}
    if old.get("schema")!=SCHEMA:
        return {**old,"status":"SCAN_UNAVAILABLE","scan_status":str(scan_status)[:160],
                "heartbeat":at.isoformat(),"quote_status":"NOT_CHECKED"}
    q=observed_quote(record,at) if market_tradeable else None
    data={**old,"lanes":{},"log":list(old.get("log") or []),"voice":list(old.get("voice") or []),
          "status":"SCAN_UNAVAILABLE","scan_status":str(scan_status)[:160],
          "heartbeat":at.isoformat(),"quote_status":"FRESH_OBSERVED" if q else "STALE_OR_MISSING"}
    for sid,prior in (old.get("lanes") or {}).items():
        lane={**prior,"closed":list(prior.get("closed") or []),"condition":"DATA_MISSING"}
        data["lanes"][sid]=lane
        pending=lane.get("pending")
        if pending:
            lane["pending"]=None
            _log(data,lane,sid,"PENDING_CANCELLED_SCAN_UNAVAILABLE",at,
                 side=pending["side"],event=pending["id"])
        active=lane.get("active")
        if active:
            if q:
                updated,closed=settle_position(active,q)
                lane["active"]=updated
                if closed:
                    lane["closed"].append(closed)
                    _voice(data,closed,"CLOSE")
                    _log(data,lane,sid,closed["status"],at,side=closed["side"],event=closed["id"])
                else:_log(data,lane,sid,"OPEN_MANAGED_SCAN_UNAVAILABLE",at)
            else:_log(data,lane,sid,"OPEN_WAIT_FRESH_QUOTE",at)
        elif not pending:
            lane["reason"]="DATA_MISSING_EXTERNAL" if sid in EXTERNAL_IDS else "SCAN_UNAVAILABLE"
    reserved=lab_capacity(data)["reserved"]
    data["capacity"]={**(old.get("capacity") or {}),"reserved":reserved,"max":MAX_TRADES,
                      "remaining":max(0,MAX_TRADES-reserved),"admission":False}
    return data


def metrics(rows):
    vals=[float(p["pnl_pts"]) for p in rows]; n=len(vals)
    wins=[v for v in vals if v>0];losses=[v for v in vals if v<0]
    run=peak=dd=0.
    for v in vals:
        run+=v;peak=max(peak,run);dd=max(dd,peak-run)
    days=len({_stamp(p["closed_utc"]).tz_convert(PL).date() for p in rows})
    return {"n":n,"wins":len(wins),"losses":len(losses),"flat":n-len(wins)-len(losses),
      "net":round(run,5),"gross_mid":round(sum(p["gross_mid_pts"] for p in rows),5),
      "cost":round(sum(p["cost_pts"] for p in rows),5),
      "win_pct":round(100*len(wins)/n,2) if n else None,
      "ev":round(run/n,5) if n else None,"pf":round(sum(wins)/-sum(losses),4) if losses else None,
      "avg_win":round(sum(wins)/len(wins),5) if wins else None,
      "avg_loss":round(sum(losses)/len(losses),5) if losses else None,
      "dd":round(dd,5),"days":days,"long":sum(p["side"]=="LONG" for p in rows),
      "short":sum(p["side"]=="SHORT" for p in rows),"validation":"UNVERIFIED_NO_OOS"}

def scorecard(state,now=None):
    at=_stamp(now if now is not None else datetime.now(timezone.utc));today=at.tz_convert(PL).date()
    lanes=(state or {}).get("lanes") or {}
    output=[]
    for sid,spec in BY_ID.items():
        lane=lanes.get(sid) or {}; rows=lane.get("closed") or [];m=metrics(rows)
        rec={"ID":sid,"strategy":spec["name"],"TF":TF.get(sid,spec["data"]),
             "reason":lane.get("reason","DATA_MISSING_EXTERNAL" if sid in EXTERNAL_IDS else "NOT_STARTED"),
             "active":bool(lane.get("active")),"pending":bool(lane.get("pending")),**m}
        for label,n in (("today",1),("7d",7),("30d",30)):
            filtered=[p for p in rows if 0<=(today-_stamp(p["closed_utc"]).tz_convert(PL).date()).days<n]
            rec[label+"_net"]=metrics(filtered)["net"]
        rec["classification"]="DATA_MISSING" if sid in EXTERNAL_IDS else "UNVERIFIED_SMALL_SAMPLE" if m["n"]<100 or m["days"]<20 else "UNVERIFIED_NO_OOS"
        rec["last_analysis"]=lane.get("last_analysis")
        rec["last_signal"]=lane.get("last_signal")
        output.append(rec)
    return output

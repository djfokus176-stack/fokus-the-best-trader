"""Owner-only stable terminal voice. Uses committed PAPER records, no API."""
from datetime import datetime, timezone
from hashlib import sha256
from math import isfinite
from .cloud_paper_audio import cloud_paper_audio_events, _utc
from .paper_method_labels import method_attribution
from .strategy_lab_registry import BY_ID

CLOSE={"CLOSED_TP":"PAPER_CLOSE_TP","CLOSED_SL":"PAPER_CLOSE_SL","CLOSED_TIMEOUT":"PAPER_TIMEOUT"}
REASON={"PAPER_CLOSE_TP":"Take Profit","PAPER_CLOSE_SL":"Stop Loss","PAPER_TIMEOUT":"limit czasu"}
MAX_AGE=180

def _number(v):
    try:
        n=float(v)
        return n if isfinite(n) and not isinstance(v,bool) else None
    except (ValueError,TypeError,OverflowError):return None

def _message(lane,side,kind,method,pnl=None):
    direction="long" if side=="LONG" else "short"
    text=("Symulacja "+lane+". Otwarcie pozycji "+direction if kind=="PAPER_OPEN"
          else "Symulacja "+lane+". Zamknięcie pozycji "+direction+". "+REASON[kind])
    text+=". Strategia "+method+"."
    if pnl is not None and kind!="PAPER_OPEN":
        result="Zysk" if pnl>0 else "Strata" if pnl<0 else "Wynik"
        text+=" "+result+" "+format(abs(pnl),".2f").replace(".",",")+" punktu."
    return text

def verified_voice_events(payload,now=None):
    at=now or datetime.now(timezone.utc)
    if at.tzinfo is None:raise ValueError("timezone required")
    if not isinstance(payload,dict):return []
    tables=payload.get("tables") or {}
    positions={p["trade_id"]:p for p in (tables.get("paper_positions_v3") or [])
               if isinstance(p,dict) and isinstance(p.get("trade_id"),str)}
    result={}
    def append(uid,lane,side,kind,method,t,pnl=None):
        if t is None or not 0<=(at-t).total_seconds()<=MAX_AGE:return
        if kind!="PAPER_OPEN" and pnl is None:return
        result[uid]={"event_id":uid,"lane":lane,"side":side,"kind":kind,
                     "created_utc":t.isoformat(),"text":_message(lane,side,kind,method,pnl)}
    for ev in cloud_paper_audio_events(payload,now=at.isoformat()):
        if ev["kind"] not in ("PAPER_OPEN",*REASON):continue
        pos=positions[ev["trade_id"]]
        attr=method_attribution(pos)
        if not attr["label"].startswith("AUTO → "):continue
        append(ev["event_id"],"AUTO",ev["side"],ev["kind"],attr["method"],
               _utc(ev["created_utc"]),_number(pos.get("pnl_pts")))
    lanes=(payload.get("strategy_lab_v1") or {}).get("lanes") or {}
    for sid,lane in lanes.items():
        if sid not in BY_ID or not isinstance(lane,dict):continue
        rows=list(lane.get("closed") or [])
        if lane.get("active"):rows.append(lane["active"])
        for p in rows:
            if not isinstance(p,dict) or p.get("sid")!=sid or p.get("side") not in ("LONG","SHORT"):continue
            if p.get("status") not in ("OPEN",*CLOSE):continue
            uid=p.get("id")
            if not isinstance(uid,str) or not uid:continue
            opened=_utc(p.get("opened_utc"));closed=_utc(p.get("closed_utc"))
            if opened is None or _number(p.get("entry_exec")) is None:continue
            if p["status"] in CLOSE and (closed is None or closed<opened or _number(p.get("exit_exec")) is None):continue
            for kind,t in [("PAPER_OPEN",opened)]+([(CLOSE[p["status"]],closed)] if p["status"] in CLOSE else []):
                digest=sha256(("LAB:"+sid+":"+uid+":"+kind).encode()).hexdigest()
                append(digest,"LAB",p["side"],kind,BY_ID[sid]["name"],t,_number(p.get("pnl_pts")))
    return sorted(result.values(),key=lambda x:(x["created_utc"],x["kind"]!="PAPER_OPEN",x["event_id"]))

def advance_voice(events,state,*,enabled,now=None,include_lab=False):
    """Baseline on activation, queue only newly committed events, no replay."""
    at=now or datetime.now(timezone.utc)
    old=state or {}
    if not enabled:return {},None
    rows=[e for e in events if include_lab or e["lane"]=="AUTO"]
    if not old.get("armed") or old.get("include_lab")!=include_lab:
        return {"armed":True,"include_lab":include_lab,"seen":[e["event_id"] for e in rows],
                "queue":[],"since":at.isoformat()},None
    seen=set(old.get("seen") or [])
    since=_utc(old["since"])
    pending=list(old.get("queue") or [])
    for e in rows:
        t=_utc(e["created_utc"])
        if e["event_id"] not in seen and t is not None and t>=since:pending.append(e)
        seen.add(e["event_id"])
    pending=[e for e in pending if 0<=(at-_utc(e["created_utc"])).total_seconds()<=MAX_AGE]
    pending=sorted(pending,key=lambda e:(e["created_utc"],e["kind"]!="PAPER_OPEN",e["event_id"]))[-24:]
    # Retain IDs still present or queued; after age cutoff they cannot replay.
    live_ids={e["event_id"] for e in rows}|{e["event_id"] for e in pending}
    out={**old,"seen":sorted(seen&live_ids),"queue":pending[1:]}
    return out,pending[0] if pending else None

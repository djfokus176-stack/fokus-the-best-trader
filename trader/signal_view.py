"""Read-only presentation of the current committed AUTO decision.
Never promote a raw/watch signal, pending order or historical OPEN to a new entry.
"""
import re
from .cloud_signal_radar import worker_signal_radar
from .auto_sim_journal import auto_sim_journal, _utc
from .worker_scan_health import classify_scan_status
from datetime import datetime, timezone

def signal_view(payload, quote_fresh, *, now=None):
    out={"action":"WAIT","reason":"BRAK AKTUALNEGO SKANU","observation":"BRAK",
         "method":"BRAK","active":None,"pending":None,"scan_utc":None}
    journal=auto_sim_journal(payload,limit=1)
    if journal["known"]:
        out["active"]=journal["active"]
        out["pending"]=journal["pending"]
    radar=worker_signal_radar(payload,now=now)
    if not radar["current"]:
        out["reason"]=radar["reason"]
        meta=(payload.get("meta") or {}) if isinstance(payload,dict) else {}
        at=_utc(str(now)) if now is not None else datetime.now(timezone.utc)
        scan=_utc(meta.get("last_scan_utc"))
        if at is not None and scan is not None and 0<=(at-scan).total_seconds()<=180:
            out["scan_utc"]=scan.isoformat()
            summary=str(meta.get("last_scan_summary") or "")
            state,code,_=classify_scan_status(summary)
            if state=="FAULT":
                out["reason"]=code
                if code=="DATA_STALE" and "DANE_WADLIWE" in summary:
                    out["reason"]="CORRUPT_OHLC / DATA_STALE"
            elif state=="MARKET_CLOSED":
                out["reason"]="RYNEK ZAMKNIĘTY"
        return out
    out["scan_utc"]=radar["scan_utc"]
    meta=payload["meta"]
    summary=str(meta.get("last_scan_summary") or "")
    decision=re.search(r" / (LONG|SHORT|WAIT) / ",summary)
    gates=re.search(r" / GATES=([A-Z0-9_,]+)(?: / |$)",summary)
    queue=re.search(r" / QUEUE=(YES|NO)(?: / |$)",summary)
    method=re.search(r" / CANDIDATE_METHOD=([^/]{1,100})",summary)
    if method:out["method"]=method.group(1).strip()
    if not radar["conflict"]:
        if radar["raw_long"] and not radar["raw_short"]:out["observation"]="LONG"
        elif radar["raw_short"] and not radar["raw_long"]:out["observation"]="SHORT"
        elif radar["watch"]["side"] in ("LONG","SHORT"):out["observation"]=radar["watch"]["side"]
    if not quote_fresh:
        out["reason"]="BRAK ŚWIEŻEJ CENY"
    elif not gates or gates.group(1)!="OK":
        out["reason"]=gates.group(1) if gates else "NIEZNANE BRAMKI"
    elif radar["conflict"]:
        out["reason"]="KONFLIKT LONG / SHORT"
    elif out["active"]:
        out["reason"]="POZYCJA SYMULOWANA JUŻ OTWARTA — NIE NOWE WEJŚCIE"
    elif (decision and decision.group(1) in ("LONG","SHORT") and
          decision.group(1)==payload["last_vote_audit"].get("decision") and
          queue and queue.group(1)=="YES" and
          radar["mtf_long" if decision.group(1)=="LONG" else "mtf_short"]>0 and
          out["pending"] and out["pending"]["Kierunek"]==decision.group(1) and
          _utc(journal.get("pending_setup_utc"))==_utc(radar["candle_utc"])):
        out["action"]=decision.group(1)
        out["reason"]="ZATWIERDZONY SETUP BADAWCZY — OCZEKUJE NA REALIZACJĘ PAPER"
    else:
        out["reason"]="BRAK ZATWIERDZONEGO NOWEGO WEJŚCIA"
    return out

"""Read-only presentation of the current committed AUTO decision.
Never promote a raw/watch signal, pending order or historical OPEN to a new entry.
"""
import re
from .cloud_signal_radar import worker_signal_radar
from .auto_sim_journal import auto_sim_journal

def signal_view(payload, quote_fresh, *, now=None):
    out={"action":"WAIT","reason":"BRAK AKTUALNEGO SKANU","observation":"BRAK",
         "method":"BRAK","active":None,"pending":None,"scan_utc":None}
    radar=worker_signal_radar(payload,now=now)
    if not radar["current"]:
        out["reason"]=radar["reason"]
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
    journal=auto_sim_journal(payload,limit=1)
    if journal["known"]:
        out["active"]=journal["active"]
        out["pending"]=journal["pending"]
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
          out["pending"] and out["pending"]["Kierunek"]==decision.group(1)):
        out["action"]=decision.group(1)
        out["reason"]="ZATWIERDZONY SETUP BADAWCZY — OCZEKUJE NA REALIZACJĘ PAPER"
    else:
        out["reason"]="BRAK ZATWIERDZONEGO NOWEGO WEJŚCIA"
    return out

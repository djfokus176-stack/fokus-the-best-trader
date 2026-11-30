"""PAPER-only post-publication confirmation; never predicts economic surprises.

Retain the existing BLS blackout and the worker's other gates. The rule is
a predefined hypothesis: during minutes 20–60 after a scheduled major BLS
release, require two agreeing approved MTF votes and confirmed M1 follow-through.
A calendar lists scheduled times, not proof the actual release occurred.
"""
from datetime import datetime, timezone, timedelta
from math import isfinite
import pandas as pd
from .news_radar import EVENT_TERMS

def post_release_gate(events, frame, votes, *, spread, now=None):
    instant = now if now is not None else datetime.now(timezone.utc)
    if instant.tzinfo is None:
        raise ValueError("UTC timestamp required")
    recent=[]
    for event in events:
        if not any(term in event["wydarzenie"].lower() for term in EVENT_TERMS):
            continue
        stamp=event["data_utc"]
        if isinstance(stamp,str):
            stamp=datetime.fromisoformat(stamp)
        if stamp.tzinfo is None:
            raise ValueError("Macro timestamp missing timezone")
        age=(instant-stamp).total_seconds()
        if 20*60 < age <= 60*60:
            recent.append(stamp)
    if not recent:
        return None
    release=max(recent)
    # No vote count can excuse invalid/stale data, or opposite raw votes.
    raw=[v for v in (votes or []) if v.get("Setup OHLC") in ("LONG","SHORT")]
    sides={v["Setup OHLC"] for v in raw}
    if len(sides)!=1:
        return "MACRO_POST_CONFIRMATION_WAIT"
    side=next(iter(sides))
    approved={v.get("Strategia") for v in raw if v.get("Po filtrze MTF")==side and v.get("Strategia")}
    if len(approved)<2:
        return "MACRO_POST_CONFIRMATION_WAIT"
    cost=float(spread)
    if not isfinite(cost) or not 0<=cost<=1.0:
        return "MACRO_POST_CONFIRMATION_WAIT"
    if not isinstance(frame,pd.DataFrame) or len(frame)<3 or not isinstance(frame.index,pd.DatetimeIndex) or frame.index.tz is None or not frame.index.is_monotonic_increasing or frame.index.has_duplicates:
        return "MACRO_POST_CONFIRMATION_WAIT"
    tail=frame.iloc[-3:]
    if (tail.index[0]<=release+timedelta(minutes=20)
            or not 0<=(instant-tail.index[-1]).total_seconds()<=180
            or any(tail.index[i]-tail.index[i-1]!=pd.Timedelta(minutes=1) for i in (1,2))):
        return "MACRO_POST_CONFIRMATION_WAIT"
    if not {"Open","High","Low","Close"}.issubset(tail.columns):
        return "MACRO_POST_CONFIRMATION_WAIT"
    rows=[tuple(float(x) for x in row) for row in tail[["Open","High","Low","Close"]].itertuples(index=False,name=None)]
    if not all(all(isfinite(x) for x in row) and 0<row[2]<=min(row[0],row[3])<=max(row[0],row[3])<=row[1] for row in rows):
        return "MACRO_POST_CONFIRMATION_WAIT"
    a,b,c=[row[3] for row in rows]
    if not (a<b<c if side=="LONG" else a>b>c):
        return "MACRO_POST_CONFIRMATION_WAIT"
    return None

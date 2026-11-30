"""Independent prospective M1 PAPER experiments. No orders or AUTO changes.

All variants use the existing RAW simulation fill/exit model and retain its
limits. All global gates (including incomplete MTF) remain mandatory for new
entries. Only the direction filter is varied, never data quality.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from math import isfinite
from zoneinfo import ZoneInfo
import pandas as pd

from .raw_m1_forward_paper import advance_raw_paper, SUPPORTED, SLIPPAGE

WARSAW = ZoneInfo("Europe/Warsaw")
ET = ZoneInfo("America/New_York")
LANES = ("MTF ORIGINAL", "DOUBLE CONFIRMATION", "MTF SOFT", "MTF FAST",
         "MTF DOUBLE", "SMART PROTECTION", "NEW YORK BREAKOUT")
DONE = {"CLOSED_TP", "CLOSED_SL", "CLOSED_TIMEOUT"}
SCHEMA = 1


def _side_votes(votes):
    raw = [v for v in (votes or []) if isinstance(v, dict)
           and v.get("Strategia") in SUPPORTED
           and v.get("Setup OHLC") in ("LONG", "SHORT")]
    sides = {v["Setup OHLC"] for v in raw}
    return raw if len(sides) == 1 else []


def _double(raw):
    names = {v["Strategia"] for v in raw}
    return "EMA TREND" in names and bool(
        names & {"BREAKOUT RETEST", "EMA PULLBACK"})


def ny_retest(frame, side):
    """First 15 cash-session minutes, then a confirmed break and retest.

    Index is verified M1 CLOSE time. No holiday/calendar assumption is used
    to authorize entries: the worker's existing broker/macro gates apply.
    """
    if frame is None or len(frame) < 17 or frame.index.tz is None:
        return False
    local = frame.index.tz_convert(ET)
    now = local[-1]
    if now.weekday() >= 5 or not (9*60+46 <= now.hour*60+now.minute <= 11*60+30):
        return False
    opening = (local.date == now.date()) & (local.hour == 9) & (
        local.minute >= 31) & (local.minute <= 45)
    bars = frame.loc[opening]
    if len(bars) != 15 or list(local[opening].minute) != list(range(31,46)):
        return False
    high, low = float(bars.High.max()), float(bars.Low.min())
    width = high-low
    if not all(isfinite(x) for x in (high, low, width)) or width <= 0:
        return False
    if local[-2].date() != now.date() or local[-1]-local[-2] != pd.Timedelta(minutes=1):
        return False
    if local[-2].hour*60+local[-2].minute <= 9*60+45:
        return False
    prev, cur = frame.iloc[-2], frame.iloc[-1]
    tolerance = .1*width
    if side == "LONG":
        return bool(prev.Close > high and high-tolerance <= cur.Low <= high+tolerance
                    and cur.Close > high)
    return bool(prev.Close < low and low-tolerance <= cur.High <= low+tolerance
                and cur.Close < low)


def selected_votes(lane, votes, views, frame):
    """Never relax data readiness or an opposite raw signal."""
    ready = {v.timeframe:v for v in (views or [])}
    if not all(tf in ready and ready[tf].ready for tf in
               ("MINUTE","MINUTE_5","MINUTE_15","HOUR")):
        return []
    raw = _side_votes(votes)
    if not raw:
        return []
    side = raw[0]["Setup OHLC"]
    direction = "UP" if side == "LONG" else "DOWN"
    strict = [v for v in raw if v.get("Po filtrze MTF") == side]
    if lane == "MTF ORIGINAL":
        return strict
    if lane == "DOUBLE CONFIRMATION":
        return raw if _double(raw) else []
    if lane in ("MTF SOFT", "MTF DOUBLE", "SMART PROTECTION"):
        okay = (ready["MINUTE_5"].trend == direction and
                ready["MINUTE_15"].trend == direction)
        if lane != "MTF SOFT":
            okay = okay and _double(raw)
        return raw if okay else []
    if lane == "MTF FAST":
        return raw if ready["MINUTE_5"].trend == direction else []
    if lane == "NEW YORK BREAKOUT":
        return [v for v in raw if v["Strategia"] == "BREAKOUT RETEST"] if ny_retest(frame, side) else []
    raise ValueError("Unknown battle lane")


def _stamp(value):
    try:
        t = pd.Timestamp(value)
        return t.tz_convert("UTC") if t.tzinfo is not None and not pd.isna(t) else None
    except (ValueError,TypeError,OverflowError,AttributeError):
        return None


def _closed(state):
    out = []
    for row in state.get("closed", []) if isinstance(state,dict) else []:
        if not isinstance(row,dict) or row.get("status") not in DONE:
            continue
        t = _stamp(row.get("closed_utc"))
        try:
            pnl = float(row["pnl_pts"])
        except (ValueError,TypeError,KeyError,OverflowError):
            continue
        if t is not None and isfinite(pnl):
            out.append((t,pnl,row))
    return sorted(out, key=lambda x:x[0])


def smart_blockers(state, stamp):
    """15 point daily drawdown latch and 30 min pause after two losses."""
    t = _stamp(stamp)
    if t is None:
        return ("BATTLE_INVALID_TIME",)
    day = t.tz_convert(WARSAW).date()
    rows = [(when,pnl) for when,pnl,_ in _closed(state)
            if when <= t and when.tz_convert(WARSAW).date() == day]
    running = peak = dd = 0.
    for _,pnl in rows:
        running += pnl
        peak = max(peak,running)
        dd = max(dd,peak-running)
    if dd >= 15:
        return ("BATTLE_SAFE15_DRAWDOWN",)
    if len(rows)>=2 and rows[-2][1]<0 and rows[-1][1]<0 and (
            t-rows[-1][0]).total_seconds()<1800:
        return ("BATTLE_COOLDOWN_30M",)
    return ()


def advance_battle(state, frame, votes, views, blockers, *, spread,
                   source, epic, enabled=True):
    """Separate state per experiment; starts only on newly seen live scans."""
    prior = state if isinstance(state,dict) and state.get("schema")==SCHEMA else {}
    old = prior.get("lanes") or {}
    if not enabled:
        return {**prior,"schema":SCHEMA,"status":"DISABLED","lanes":old}
    out = {"schema":SCHEMA,"status":"FORWARD_PAPER_ONLY","lanes":{}}
    for lane in LANES:
        previous = old.get(lane) or {}
        try:
            eligible = selected_votes(lane,votes,views,frame)
            gates = tuple(blockers or ())
            if lane == "SMART PROTECTION" and len(frame):
                gates += smart_blockers(previous,frame.index[-1])
                # Same RAW model, stricter spread budget relative to ATR.
                if eligible and "Spread" in frame and float(spread)>1.0:
                    gates += ("BATTLE_COST_GUARD_SPREAD_GT_1",)
            result = advance_raw_paper(previous,frame,eligible,gates,
                        spread=spread,source=source,epic=epic,enabled=True)
            # Bound optional diagnostic payload; economic rows retain the
            # original RAW cap of 120 per lane; no count is fabricated.
            result["invalidated_rows"] = (result.get("invalidated_rows") or [])[-8:]
            out["lanes"][lane] = result
        except (ValueError,TypeError,KeyError,OverflowError,IndexError,
                RuntimeError,ArithmeticError,AttributeError) as exc:
            out["lanes"][lane] = {**previous,"last_reason":"ERROR_"+type(exc).__name__}
    return out


def battle_metrics(state, start=None, end=None):
    rows = [(t,p,row) for t,p,row in _closed(state)
            if (start is None or t.tz_convert(WARSAW).date()>=start)
            and (end is None or t.tz_convert(WARSAW).date()<=end)]
    pnls = [p for _,p,_ in rows]
    n=len(pnls)
    gain=sum(p for p in pnls if p>0)
    loss=-sum(p for p in pnls if p<0)
    run=peak=dd=0.
    for p in pnls:
        run+=p
        peak=max(peak,run)
        dd=max(dd,peak-run)
    costs=[]
    for _,_,row in rows:
        try:
            cost=float(row["spread"])+2*SLIPPAGE
            if not isfinite(cost) or cost<0:
                raise ValueError
            costs.append(cost)
        except (ValueError,TypeError,KeyError,OverflowError):
            costs=[]
            break
    sessions=len({t.tz_convert(ET).date() for t,_,_ in rows})
    return {"n":n,"sessions":sessions,"net":round(run,3) if n else None,
            "ev":round(run/n,4) if n else None,
            "pf":round(gain/loss,3) if loss else None,
            "win_pct":round(100*sum(p>0 for p in pnls)/n,2) if n else None,
            "dd":round(dd,3) if n else None,
            "stress_1_5":round((run-.5*sum(costs))/n,4) if n and len(costs)==n else None,
            "stress_2":round((run-sum(costs))/n,4) if n and len(costs)==n else None,
            "status":"RESEARCH_ONLY" if n>=100 and sessions>=20 else "INSUFFICIENT_DATA",
            "rows":[row for _,_,row in rows]}


def risk_replay(positions):
    """Descriptive skip-only replay of already recorded AUTO closes.

    Not a new forward strategy: ignores alternative entries and keeps original
    exit prices. For non-overlapping trades the next entry sees prior closes.
    """
    from .quant_master_paper import verified_auto_closed
    trades,_=verified_auto_closed(positions)
    trades=sorted(trades,key=lambda r:(r["opened"],r["id"]))
    if any(b["opened"]<a["closed"] for a,b in zip(trades,trades[1:])):
        return []
    results=[]
    for limit in (10,15,20,25):
        daily=defaultdict(lambda:[0.,0.,0.])
        kept=[]
        for t in trades:
            entry_day=t["opened"].astimezone(WARSAW).date()
            if daily[entry_day][2]>=limit:
                continue
            kept.append(t)
            day=t["closed"].astimezone(WARSAW).date()
            d=daily[day]
            d[0]+=t["pnl"];d[1]=max(d[1],d[0]);d[2]=max(d[2],d[1]-d[0])
        results.append({"Limit DD pkt":limit,"Zachowane":len(kept),
                        "Pominięte":len(trades)-len(kept),
                        "Netto pkt":round(sum(t["pnl"] for t in kept),3),
                        "Tryb":"REPLAY — nie forward"})
    return results

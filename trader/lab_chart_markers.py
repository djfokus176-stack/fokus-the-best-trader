"""Read-only LAB markers at actual stored timestamps and MID prices."""
from math import isfinite
import pandas as pd
from .strategy_lab_registry import BY_ID

CLOSED={"CLOSED_TP","CLOSED_SL","CLOSED_TIMEOUT"}

def lab_markers(payload,begin,end,selected="ALL"):
    lanes=((payload or {}).get("strategy_lab_v1") or {}).get("lanes") or {}
    points=[];seen=set()
    if not isinstance(lanes,dict):return points
    for sid,lane in lanes.items():
        if sid not in BY_ID or not isinstance(lane,dict) or (selected!="ALL" and sid!=selected):continue
        rows=list(lane.get("closed") or [])
        if lane.get("active"):rows.append(lane["active"])
        for row in rows:
            if not isinstance(row,dict) or row.get("sid")!=sid or row.get("side") not in ("LONG","SHORT"):continue
            if row.get("status") not in CLOSED|{"OPEN"}:continue
            tid=row.get("id")
            if not isinstance(tid,str) or not tid or tid in seen:continue
            seen.add(tid)
            for phase in ("OPEN","CLOSE"):
                if phase=="CLOSE" and row["status"] not in CLOSED:continue
                prefix="entry" if phase=="OPEN" else "exit"
                try:
                    at=pd.Timestamp(row["opened_utc" if phase=="OPEN" else "closed_utc"])
                    mid=float(row[prefix+"_mid"])
                    executed=float(row[prefix+"_exec"])
                    pnl=float(row["pnl_pts"]) if phase=="CLOSE" else None
                    if at.tzinfo is None or pd.isna(at) or not begin<=at<=end:continue
                    if not all(isfinite(x) and x>0 for x in (mid,executed)) or (pnl is not None and not isfinite(pnl)):continue
                except (KeyError,ValueError,TypeError,OverflowError):continue
                points.append({"sid":sid,"strategy":BY_ID[sid]["name"],"id":tid,"at":at,"mid":mid,
                    "exec":executed,"phase":phase,"side":row["side"],"pnl":pnl,"status":row["status"]})
    return sorted(points,key=lambda x:(x["at"],x["id"],x["phase"]))

def add_lab_markers(fig,points):
    groups=(
        ("LAB LONG • wejście",lambda p:p["phase"]=="OPEN" and p["side"]=="LONG","triangle-up","#20c997"),
        ("LAB SHORT • wejście",lambda p:p["phase"]=="OPEN" and p["side"]=="SHORT","triangle-down","#ff6666"),
        ("LAB • zysk",lambda p:p["phase"]=="CLOSE" and p["pnl"]>0,"circle","#35d49a"),
        ("LAB • strata",lambda p:p["phase"]=="CLOSE" and p["pnl"]<0,"x","#ff6b6b"),
        ("LAB • zero",lambda p:p["phase"]=="CLOSE" and p["pnl"]==0,"circle-open","#b6c1d3"))
    for name,predicate,symbol,color in groups:
        rows=[p for p in points if predicate(p)]
        if not rows:continue
        fig.add_scatter(x=[p["at"] for p in rows],y=[p["mid"] for p in rows],
            name=name,mode="markers",marker={"symbol":symbol,"color":color,"size":11,"line":{"width":1,"color":"#101828"}},
            customdata=[[p["sid"],p["strategy"],p["side"],p["exec"],p["status"],"—" if p["pnl"] is None else f'{p["pnl"]:+.2f}',p["id"]] for p in rows],
            hovertemplate="%{customdata[0]} %{customdata[1]}<br>%{customdata[2]} • %{customdata[4]}<br>MID %{y:.2f} | wykonanie PAPER %{customdata[3]:.2f}<br>Netto %{customdata[5]} pkt<br>ID %{customdata[6]}<extra></extra>")

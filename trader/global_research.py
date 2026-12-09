"""GLOBAL AI PRO MAX 90: read-only research on retained AUTO and LAB closes.
No fabricated forecasts, orders, capital, live probabilities or paid API.
A rolling probability study is retrospective walk-forward, not logged live.
"""
from collections import defaultdict
from datetime import datetime,timezone
from math import isfinite,sqrt
from zoneinfo import ZoneInfo
from .paper_method_labels import method_attribution
from .auto_strategy import AUTO_MODE
from .strategies_pro import ALL_STRATEGIES
from .strategy_lab_registry import BY_ID
from .strategy_lab_rules import TF,EXTERNAL_IDS
from .auto_sim_journal import SOURCE

PROGRAM="FOKU$ THE BEST TRADER"
RESEARCH_VERSION="global-ai-pro-max-90.1"
PL=ZoneInfo("Europe/Warsaw")
CLOSED={"CLOSED_SL","CLOSED_TP","CLOSED_TIMEOUT"}
THRESHOLDS=tuple(range(50,100,5))

def stamp(x):
    try:
        if not isinstance(x,str):return None
        t=datetime.fromisoformat(x.replace("Z","+00:00"))
        return t.astimezone(timezone.utc) if t.tzinfo else None
    except (ValueError,TypeError,OverflowError):return None

def number(x):
    if isinstance(x,bool):return None
    try:
        v=float(x)
        return v if isfinite(v) else None
    except (ValueError,TypeError,OverflowError):return None

def canonical_closed(payload):
    """Preserve stored net P&L. Separate execution models and raw IDs.
    Unknown fields stay null. Do not silently drop corrupt or conflicting IDs.
    """
    diag={"AUTO":{"examined":0,"closed":0,"invalid":0,"duplicates":0,"other":0},
          "LAB":{"examined":0,"closed":0,"invalid":0,"duplicates":0,"other":0}}
    candidates=[]
    auto=(payload.get("tables") or {}).get("paper_positions_v3")
    lab=(payload.get("strategy_lab_v1") or {}).get("lanes")
    availability={"AUTO":isinstance(auto,list),"LAB":isinstance(lab,dict)}
    for p in (auto if isinstance(auto,list) else []):
        candidates.append(("AUTO",None,p))
    for sid,v in (lab.items() if isinstance(lab,dict) else []):
        if isinstance(v,dict) and isinstance(v.get("closed",[]),list):
            candidates.extend(("LAB",sid,p) for p in v.get("closed",[]))
        else:diag["LAB"]["invalid"]+=1
    rows={}; conflicted=set()
    for lane,sid,p in candidates:
        d=diag[lane];d["examined"]+=1
        if not isinstance(p,dict):d["invalid"]+=1;continue
        if lane=="AUTO" and method_attribution(p)["mode"]!=AUTO_MODE:
            d["other"]+=1;continue
        if p.get("status") not in CLOSED:
            d["other" if lane=="AUTO" else "invalid"]+=1;continue
        if lane=="AUTO":
            if p.get("epic")!="US500" or p.get("source")!=SOURCE:
                d["invalid"]+=1;continue
            ident=p.get("trade_id");sid=p.get("strategy");name=sid
            version=p.get("model_version");tf=p.get("timeframe")
            signal=stamp(p.get("setup_utc")); entry=number(p.get("entry_executable"));exit=number(p.get("exit_executable"))
        else:
            if sid not in BY_ID or p.get("sid")!=sid:
                d["invalid"]+=1;continue
            ident=p.get("id");name=BY_ID[sid]["name"]
            version=p.get("version");tf=p.get("tf")
            signal=stamp(p.get("signal_bar")); entry=number(p.get("entry_exec"));exit=number(p.get("exit_exec"))
        opened=stamp(p.get("opened_utc"));closed=stamp(p.get("closed_utc"))
        net=number(p.get("pnl_pts"));em=number(p.get("entry_mid"));xm=number(p.get("exit_mid"))
        side=p.get("side")
        if (not isinstance(ident,str) or not ident or not isinstance(sid,str) or
            not isinstance(tf,str) or side not in ("LONG","SHORT") or
            opened is None or closed is None or opened>closed or (signal is not None and signal>opened) or
            net is None or em is None or xm is None or min(em,xm)<=0):
            d["invalid"]+=1;continue
        gross=(xm-em)*(1 if side=="LONG" else -1)
        cost=gross-net
        # The net value is already after the saved simulated execution model.
        # Mid gross minus net is a model-implied cost, NOT a broker invoice.
        checks=[]
        if lane=="LAB":
            for key,expected in (("gross_mid_pts",gross),("cost_pts",cost)):
                val=number(p.get(key))
                if val is None or abs(val-expected)>.03:checks.append(key+"_MISMATCH")
        if cost<-.03:checks.append("NEGATIVE_IMPLIED_COST")
        if signal is None:checks.append("UNKNOWN_SIGNAL_TIME")
        row={"schema":"fokus.global.closed.v1","program":PROGRAM,"export_version":RESEARCH_VERSION,
             "lane":lane,"trade_id":ident,"strategy_id":sid,"strategy":name,
             "strategy_version":version if isinstance(version,str) and version else None,
             "instrument":"US500","timeframe":tf,"source":SOURCE,"paper":True,
             "signal_utc":signal.isoformat() if signal else None,"opened_utc":opened.isoformat(),
             "closed_utc":closed.isoformat(),"direction":side,"status":p["status"],
             "entry_mid":em,"exit_mid":xm,"entry_exec":entry,"exit_exec":exit,
             "stop_loss":number(p.get("stop_mid" if lane=="AUTO" else "stop")),
             "take_profit":number(p.get("target_mid" if lane=="AUTO" else "target")),
             "gross_mid_pts":round(gross,8),"net_pts":net,"model_implied_cost_pts":round(cost,8),
             "probability_ai":None,"market_regime":None,"integrity":";".join(checks) if checks else "OK",
             "execution_basis":"CLOSE_ONLY_SIMULATION" if lane=="AUTO" else "OBSERVED_QUOTE_SIMULATION"}
        key=(lane,ident)
        if key in rows or key in conflicted:
            d["duplicates"]+=1
            if key in rows and rows[key]!=row:
                conflicted.add(key);rows.pop(key);d["invalid"]+=2
            continue
        rows[key]=row
    output=sorted(rows.values(),key=lambda x:(x["closed_utc"],x["lane"],x["trade_id"]))
    for row in output:diag[row["lane"]]["closed"]+=1
    return output,{"availability":availability,"counts":diag,
                   "scope":"RETAINED_AUTO_AND_LAB_ONLY","conflicting_ids":len(conflicted),
                   "flagged_integrity":sum(x["integrity"]!="OK" for x in output)}

def wilson(wins,n):
    if not n:return None
    p=wins/n;z=1.959963984540054;den=1+z*z/n
    center=(p+z*z/(2*n))/den
    delta=z*sqrt(p*(1-p)/n+z*z/(4*n*n))/den
    return [round(100*max(0,center-delta),2),round(100*min(1,center+delta),2)]

def metrics(rows):
    ordered=sorted(rows,key=lambda x:(x["closed_utc"],x["trade_id"]))
    vals=[r["net_pts"] for r in ordered];n=len(vals)
    wins=[v for v in vals if v>0];losses=[v for v in vals if v<0]
    run=peak=dd=0.;ws=ls=maxw=maxl=0
    for v in vals:
        run+=v;peak=max(peak,run);dd=max(dd,peak-run)
        ws=ws+1 if v>0 else 0;ls=ls+1 if v<0 else 0
        maxw=max(maxw,ws);maxl=max(maxl,ls)
    return {"n":n,"wins":len(wins),"losses":len(losses),"flat":n-len(wins)-len(losses),
            "win_pct":round(100*len(wins)/n,2) if n else None,"win_ci95_wilson_pct":wilson(len(wins),n),
            "net_pts":round(run,5),"gross_mid_pts":round(sum(r["gross_mid_pts"] for r in ordered),5),
            "model_implied_cost_pts":round(sum(r["model_implied_cost_pts"] for r in ordered),5),
            "ev_pts":round(run/n,5) if n else None,
            "pf":round(sum(wins)/-sum(losses),4) if losses else None,
            "avg_win_pts":round(sum(wins)/len(wins),5) if wins else None,
            "avg_loss_pts":round(sum(losses)/len(losses),5) if losses else None,
            "max_dd_pts":round(dd,5),"win_streak":maxw,"loss_streak":maxl,
            "days":len({stamp(r["closed_utc"]).astimezone(PL).date() for r in ordered}),
            "roi":None,"sharpe":None,"sortino":None,
            "validation":"DESCRIPTIVE_ONLY_NO_INDEPENDENT_OOS"}

def group_key(r):
    return (r["lane"],r["instrument"],r["strategy_id"],r["strategy_version"] or "UNKNOWN",r["timeframe"])

def ranking(rows):
    groups=defaultdict(list)
    for r in rows:groups[group_key(r)].append(r)
    for sid in BY_ID:
        if not any(k[0]=="LAB" and k[2]==sid for k in groups):
            groups[("LAB","US500",sid,"UNKNOWN",TF.get(sid,"DATA_MISSING"))]=[]
    for name in ALL_STRATEGIES:
        if not any(k[0]=="AUTO" and k[2]==name for k in groups):
            groups[("AUTO","US500",name,"UNKNOWN","UNKNOWN")]=[]
    return [{"lane":k[0],"instrument":k[1],"strategy_id":k[2],"strategy_version":k[3],"timeframe":k[4],
             "name":BY_ID[k[2]]["name"] if k[0]=="LAB" else k[2],
             "coverage":"DATA_MISSING_EXTERNAL" if k[0]=="LAB" and k[2] in EXTERNAL_IDS else "RETAINED_SAMPLE",
             **metrics(v)} for k,v in sorted(groups.items())]

def walkforward_sniper(rows,min_train=30,min_days=10):
    """Exploratory rolling empirical baseline, never a live AI probability.
    Each test signal sees ONLY earlier closes, same strategy/version/TF.
    Exclude unknown signal time/version or flagged integrity. No parameter tuning.
    """
    groups=defaultdict(list)
    for r in rows:
        if r["strategy_version"] and r["integrity"]=="OK" and stamp(r["signal_utc"]) is not None:
            groups[group_key(r)].append(r)
    forecasts=[]
    for group in groups.values():
        for r in sorted(group,key=lambda x:(x["signal_utc"],x["trade_id"])):
            signal=stamp(r["signal_utc"])
            prior=[p for p in group if p["trade_id"]!=r["trade_id"] and stamp(p["closed_utc"])<signal]
            prior=sorted(prior,key=lambda p:(p["closed_utc"],p["trade_id"]))[-200:]
            if len(prior)<min_train or len({stamp(p["closed_utc"]).astimezone(PL).date() for p in prior})<min_days:continue
            probability=(sum(p["net_pts"]>0 for p in prior)+1)/(len(prior)+2)
            forecasts.append({**r,"research_probability":probability,"train_n":len(prior)})
    result=[]
    # Never mix separate lanes or instruments into a claimed single wallet.
    for lane in ("AUTO","LAB"):
        sample=[r for r in forecasts if r["lane"]==lane]
        for threshold in THRESHOLDS:
            selected=[r for r in sample if r["research_probability"]>=threshold/100]
            report=metrics(selected)
            result.append({"lane":lane,"threshold_pct":threshold,"scored_candidates":len(sample),
                "mean_predicted_pct":round(100*sum(r["research_probability"] for r in selected)/len(selected),2) if selected else None,
                "brier":round(sum((r["research_probability"]-int(r["net_pts"]>0))**2 for r in selected)/len(selected),6) if selected else None,
                **report,"validation":"RETROSPECTIVE_WALK_FORWARD_EXPLORATORY" if selected else "INSUFFICIENT_DATA",
                "live_trade_permission":"NO_TRADE"})
    return result

def day_report(rows,now=None):
    today=(now or datetime.now(timezone.utc)).astimezone(PL).date()
    result=[]
    for lane in ("AUTO","LAB"):
        own=[r for r in rows if r["lane"]==lane]
        for period in ("today","week","month","all"):
            chosen=[]
            for row in own:
                d=stamp(row["closed_utc"]).astimezone(PL).date()
                if d>today:continue
                if period=="today" and d!=today:continue
                if period=="week" and (today-d).days>today.weekday():continue
                if period=="month" and (d.year,d.month)!=(today.year,today.month):continue
                chosen.append(row)
            result.append({"lane":lane,"period":period,**metrics(chosen)})
    return result

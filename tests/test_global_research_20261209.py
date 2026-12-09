from datetime import datetime,timezone,timedelta
from trader.global_research import canonical_closed,ranking,walkforward_sniper,metrics
from trader.global_news import advance_news

def trade(i=1,pnl=2.):
    return {"sid":"S01","id":str(i),"version":"1.0-sampled","tf":"MINUTE_5",
      "side":"LONG","status":"CLOSED_TP" if pnl>0 else "CLOSED_SL",
      "signal_bar":"2026-12-09T14:00:00+00:00","opened_utc":"2026-12-09T14:01:00+00:00",
      "closed_utc":"2026-12-09T14:02:00+00:00","entry_mid":100.,"exit_mid":100.+pnl+1,
      "entry_exec":100.5,"exit_exec":100.5+pnl,"pnl_pts":pnl,
      "gross_mid_pts":pnl+1,"cost_pts":1.}

def test_net_is_never_charged_twice_and_all_registry_rows_remain():
    p={"strategy_lab_v1":{"lanes":{"S01":{"closed":[trade(),trade(2,-3.)]}}}}
    rows,d=canonical_closed(p)
    assert d["counts"]["LAB"]["closed"]==2
    assert metrics(rows)["net_pts"]==-1
    assert len([r for r in ranking(rows) if r["lane"]=="LAB"])==50
    assert all(r["probability_ai"] is None for r in rows)
    assert all(r["n"]==0 for r in walkforward_sniper(rows))

def test_conflicting_duplicates_reported_not_double_counted():
    p={"strategy_lab_v1":{"lanes":{"S01":{"closed":[trade(),trade(),trade(1,-2.),trade(2)]}}}}
    rows,d=canonical_closed(p)
    assert len(rows)==1 and rows[0]["trade_id"]=="2"
    assert d["conflicting_ids"]==1 and d["counts"]["LAB"]["duplicates"]==2

def test_walkforward_never_uses_unclosed_or_same_signal_trade():
    p={"strategy_lab_v1":{"lanes":{"S01":{"closed":[trade(i) for i in range(40)]}}}}
    rows,_=canonical_closed(p)
    assert all(r["n"]==0 for r in walkforward_sniper(rows,min_train=1,min_days=1))
    first=rows[0];second={**rows[1],"signal_utc":"2026-12-09T14:03:00+00:00","opened_utc":"2026-12-09T14:04:00+00:00","closed_utc":"2026-12-09T14:05:00+00:00"}
    res=walkforward_sniper([first,second],min_train=1,min_days=1)
    fifty=next(r for r in res if r["lane"]=="LAB" and r["threshold_pct"]==50)
    assert fifty["n"]==1 and fifty["scored_candidates"]==1 and fifty["live_trade_permission"]=="NO_TRADE"

def test_news_schedule_dedup_and_no_direction_invented():
    now=datetime(2026,12,9,13,25,tzinfo=timezone.utc)
    feed={"status":"OK","last_fetch_utc":now.isoformat(),"headlines":[
      {"źródło":"BLS","data_utc":now.isoformat(),"tytuł":"Consumer Price Index","url":"https://www.bls.gov/news.release/cpi.htm"}]}
    state=advance_news({},feed,now=now)
    assert state["reports"][0]["slot_pl"]=="2026-12-09T14:25"
    assert state["headlines"][0]["topic"]=="INFLATION"
    assert state["headlines"][0]["direction"]=="UNKNOWN"
    assert len(advance_news(state,feed,now=now+timedelta(minutes=1))["reports"])==1
    stale=advance_news(state,feed,now=now+timedelta(hours=1))
    assert not stale["headlines"] and len(stale["reports"])==2
    assert stale["reports"][-1]["slot_pl"]=="2026-12-09T15:25"
    assert stale["reports"][-1]["status"]=="NO_VERIFIED_HEADLINES"
    assert stale["status"]=="NO_VERIFIED_HEADLINES"

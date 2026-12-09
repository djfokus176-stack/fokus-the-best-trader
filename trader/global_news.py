"""Free deterministic classification of existing official RSS.
No network call, LLM, trade direction or inference of priced-in news.
Only live worker observations create scheduled reports; never backdate.
"""
from datetime import datetime,timezone
from zoneinfo import ZoneInfo
from .news_context import verified_recent_headlines

PL=ZoneInfo("Europe/Warsaw")
SLOTS=("07:00","09:00","12:00","14:25","15:25","16:00","18:00","21:00","22:00")

def _stamp(value):
    try:
        t=datetime.fromisoformat(str(value))
        return t.astimezone(timezone.utc) if t.tzinfo else None
    except (ValueError,TypeError,OverflowError):return None

def classify(row):
    title=row["title"].lower()
    categories=(
        ("MONETARY_POLICY",("fomc","monetary policy","federal funds","interest rate","policy rate","rate decision")),
        ("INFLATION",("consumer price","producer price","inflation","cpi","ppi","pce price")),
        ("LABOR",("employment situation","unemployment","payroll","job openings","jolts")),
        ("GROWTH",("gross domestic product","gdp","personal income","personal consumption")),
    )
    topic=next((k for k,terms in categories if any(t in title for t in terms)),"OTHER")
    return {**row,"source_class":"OFFICIAL_ALLOWLIST_RSS","topic":topic,
        "potential_relevance":["US500","USD","US_RATES"] if topic!="OTHER" else [],
        "importance":"POTENTIALLY_HIGH" if topic!="OTHER" else "UNCLASSIFIED",
        "direction":"UNKNOWN","impact_horizon":None,"priced_in":None,
        "method":"TITLE_KEYWORDS_NOT_ARTICLE_OR_SURPRISE_ANALYSIS"}

def advance_news(previous,feed,*,now=None):
    at=now or datetime.now(timezone.utc)
    if at.tzinfo is None:raise ValueError("timezone required")
    old=previous if isinstance(previous,dict) else {}
    read=_stamp(feed.get("last_fetch_utc"))
    fresh=read is not None and 0<=(at-read).total_seconds()<=1800 and feed.get("status") in ("OK","PARTIAL")
    headlines=[classify(x) for x in verified_recent_headlines(feed.get("headlines"),now=at,limit=20)
               if _stamp(x["published_utc"]) is not None and _stamp(x["published_utc"])<=at] if fresh else []
    # Keep one immutable record per observed scheduled slot. No historical
    # claims when worker missed a slot; late reports clearly show real time.
    history=list(old.get("reports") or [])
    local=at.astimezone(PL)
    key=local.date().isoformat()
    for slot in SLOTS:
        h,m=map(int,slot.split(":"))
        due=local.replace(hour=h,minute=m,second=0,microsecond=0)
        if not 0<=(local-due).total_seconds()<900:continue
        ident=key+"T"+slot
        if any(x.get("slot_pl")==ident for x in history):continue
        counts={}
        for item in headlines:counts[item["topic"]]=counts.get(item["topic"],0)+1
        history.append({"slot_pl":ident,"observed_utc":at.astimezone(timezone.utc).isoformat(),
                        "news_read_utc":read.isoformat() if read else None,
                        "status":"FRESH_HEADLINES" if headlines else "NO_VERIFIED_HEADLINES",
                        "topics":counts,"count":len(headlines),
                        "links":[x["url"] for x in headlines[:5]]})
    return {"version":1,"asof_utc":at.astimezone(timezone.utc).isoformat(),
            "news_read_utc":read.isoformat() if read else None,
            "status":"FRESH_HEADLINES" if headlines else "NO_VERIFIED_HEADLINES",
            "source_status":feed.get("status","UNAVAILABLE"),"headlines":headlines,
            "reports":history[-63:],"reports_total":int(old.get("reports_total",len(old.get("reports") or [])))+max(0,len(history)-len(old.get("reports") or [])),
            "coverage":"FED_BLS_BEA_HEADLINES_ONLY","direction":"UNKNOWN"}

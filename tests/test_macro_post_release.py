from datetime import datetime, timezone, timedelta
import pandas as pd
from trader.macro_post_release import post_release_gate
from trader.news_radar import macro_blackout
from trader.worker_scan_health import classify_scan_status

UTC=timezone.utc
RELEASE=datetime(2026,12,1,15,tzinfo=UTC)
EVENTS=[{"wydarzenie":"Job Openings and Labor Turnover Survey","data_utc":RELEASE}]
NOW=RELEASE+timedelta(minutes=24)
VOTES=[{"Strategia":name,"Setup OHLC":"LONG","Po filtrze MTF":"LONG"} for name in ("EMA TREND","EMA PULLBACK")]

def frame():
    index=pd.date_range(NOW-timedelta(minutes=2),periods=3,freq="min")
    return pd.DataFrame({"Open":[100,101,102],"High":[102,103,104],
                         "Low":[99,100,101],"Close":[101,102,103]},index=index)

def test_confirmed_post_release_signal_and_original_blackout():
    assert macro_blackout(EVENTS,now=RELEASE+timedelta(minutes=20))[0]
    assert post_release_gate(EVENTS,frame(),VOTES,spread=.6,now=NOW) is None
    assert post_release_gate(EVENTS,frame(),[],spread=.6,now=NOW)=="MACRO_POST_CONFIRMATION_WAIT"
    assert post_release_gate(EVENTS,frame(),VOTES[:1],spread=.6,now=NOW)=="MACRO_POST_CONFIRMATION_WAIT"
    assert post_release_gate(EVENTS,frame(),VOTES,spread=1.5,now=NOW)=="MACRO_POST_CONFIRMATION_WAIT"
    assert post_release_gate(EVENTS,frame(),VOTES,spread=.6,now=NOW+timedelta(minutes=5))=="MACRO_POST_CONFIRMATION_WAIT"
    assert post_release_gate(EVENTS,frame(),[],spread=.6,now=RELEASE+timedelta(minutes=61)) is None

def test_post_release_opposite_or_unconfirmed_candle_rejected():
    extra={"Strategia":"BREAKOUT RETEST","Setup OHLC":"SHORT","Po filtrze MTF":"WAIT"}
    assert post_release_gate(EVENTS,frame(),VOTES+[extra],spread=.6,now=NOW)=="MACRO_POST_CONFIRMATION_WAIT"
    bad=frame()
    bad.iloc[-1,bad.columns.get_loc("Close")]=100
    assert post_release_gate(EVENTS,bad,VOTES,spread=.6,now=NOW)=="MACRO_POST_CONFIRMATION_WAIT"
    assert classify_scan_status("x / GATES=MACRO_POST_CONFIRMATION_WAIT / x")==("PAUSED_MACRO","MACRO_POST_CONFIRMATION_WAIT",False)

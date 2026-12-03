from trader.signal_view import signal_view
CANDLE="2026-11-17T14:10:00+00:00"
SCAN="2026-11-17T14:11:16+00:00"
NOW="2026-11-17T14:11:22+00:00"
METHODS=("DRUGA FALA","EMA TREND","LIQUIDITY SWEEP",
         "BREAKOUT RETEST","EMA PULLBACK","VOLATILITY BREAKOUT")


def fixture():
    rows=[
        {"strategy":method,"raw":"WAIT","after_mtf":"WAIT",
         "reason":"Brak pełnego układu"} for method in METHODS
    ]
    stages=[
        {"strategy":method,"stage":0,"side":"BRAK",
         "criteria":[{"name":"Trend", "ok":False},
                     {"name":"Potwierdzenie", "ok":False},
                     {"name":"Setup + MTF + bramki", "ok":False}]}
        for method in METHODS
    ]
    return {
        "meta":{
            "source":"Capital.com DEMO REST", "epic":"US500",
            "strategy":"AUTO — 6 STRATEGII",
            "last_scan_utc":SCAN,
            "last_scan_summary":CANDLE+" / WAIT / CANDIDATE_METHOD=WAIT — "+
                                "BRAK ZATWIERDZONEJ METODY / QUEUE=NO / "+
                                "GATES=OK",
        },
        "last_vote_audit":{
            "candle_utc":CANDLE,"epic":"US500",
            "source":"Capital.com DEMO REST",
            "mode":"AUTO — 6 STRATEGII","decision":"WAIT",
            "rows":rows,"progress":stages,
            "watch":{"side":"WAIT","score":2,
                     "reason":"Za mało przewagi na M1"},
        }
    }




def test_watch_not_trade_and_gates_remain():
    p=fixture()
    p["last_vote_audit"]["watch"]["side"]="LONG"
    assert signal_view(p,True,now=NOW)["action"]=="WAIT"
    assert signal_view(p,True,now=NOW)["observation"]=="LONG"
    p["meta"]["last_scan_summary"]=p["meta"]["last_scan_summary"].replace("GATES=OK","GATES=INCOMPLETE_MTF")
    assert signal_view(p,True,now=NOW)["reason"]=="INCOMPLETE_MTF"

def test_no_stale_or_unfilled_order_as_entry():
    p=fixture()
    p["meta"]["last_scan_summary"]=CANDLE+" / LONG / CANDIDATE_METHOD=EMA TREND / QUEUE=YES / GATES=OK"
    p["last_vote_audit"]["decision"]="LONG"
    p["last_vote_audit"]["rows"][0].update(raw="LONG",after_mtf="LONG")
    assert signal_view(p,True,now=NOW)["action"]=="WAIT"
    assert signal_view(p,False,now=NOW)["reason"]=="BRAK ŚWIEŻEJ CENY"
    assert signal_view(p,True,now="2026-11-17T15:00:00Z")["observation"]=="BRAK"
    p["tables"]={"paper_positions_v3":[{"trade_id":"test","epic":"US500","source":"Capital.com DEMO REST","side":"LONG","strategy":"EMA TREND","setup_reason":"AUTO PAPER (eksperyment 1 sygnału): zatwierdzone: EMA TREND.","setup_utc":CANDLE,"status":"PENDING","stop_mid":99,"target_mid":103}]}
    assert signal_view(p,True,now=NOW)["action"]=="LONG"
    p["last_vote_audit"]["rows"][1]["raw"]="SHORT"
    assert signal_view(p,True,now=NOW)["action"]=="WAIT"

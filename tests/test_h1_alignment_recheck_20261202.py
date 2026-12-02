from types import SimpleNamespace
import pandas as pd
from trader.mtf import fetch_all_timeframes

def test_one_verified_h1_refresh_only_on_alignment_gap():
    anchor=pd.Timestamp("2026-12-02T15:05:00Z")
    old=pd.Timestamp("2026-12-02T14:00:00Z")
    latest=pd.Timestamp("2026-12-02T15:00:00Z")
    def snap(tf,stamp,good=True):
        return SimpleNamespace(good=good,reason="OK",source="Capital.com DEMO REST",
            epic="US500",resolution=tf,confirmed_utc=stamp,
            frame=pd.DataFrame(index=pd.date_range(end=stamp,periods=90,freq="h")))
    class Client:
        def __init__(self,good):
            self.calls=[]; self.good=good
        def candles(self,epic,tf,count,max_spread):
            self.calls.append(tf)
            if tf=="HOUR":
                return snap(tf,old) if self.calls.count(tf)==1 else snap(tf,latest,self.good)
            return snap(tf,anchor)
    for good in (True,False):
        client=Client(good)
        result,_=fetch_all_timeframes(client,"US500",count=350)
        assert client.calls.count("HOUR")==2
        assert result["HOUR"].confirmed_utc==(latest if good else old)

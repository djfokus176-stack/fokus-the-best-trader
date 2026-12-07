from types import SimpleNamespace
import pandas as pd
import pytest
from trader.mtf import recover_closed_m1

NOW=pd.Timestamp("2026-12-07T17:36:20Z")
class Broker:
    environment="DEMO"
    def historical_closed_candles(self,epic,tf,start,end,max_count):
        ix=pd.date_range(start+pd.Timedelta(minutes=1),end+pd.Timedelta(minutes=1),freq="min")
        return pd.DataFrame({"Open":100.,"High":101.,"Low":99.,"Close":100.,"Spread":.4},index=ix)
    def market_quote(self,epic):
        return SimpleNamespace(epic=epic,environment="DEMO",fresh=True,status="TRADEABLE",delay_seconds=0,
            update_utc=NOW-pd.Timedelta(seconds=1),received_utc=NOW,bid=99.8,ask=100.2,spread=.4)
def test_independent_range_requires_exact_complete_closed_history():
    b=Broker()
    s=recover_closed_m1(b,"US500",2,now=NOW)
    assert s.good and len(s.frame)==300
    assert s.confirmed_utc==pd.Timestamp("2026-12-07T17:36:00Z")
    assert s.quote_spread==.4
@pytest.mark.parametrize("kind",["gap","bad_geometry","future","quarantine","bad_spread","stale_quote","wrong_market"])
def test_invalid_recovery_fails_closed(kind):
    b=Broker()
    f=b.historical_closed_candles("US500","MINUTE",NOW.floor("min")-pd.Timedelta(minutes=300),NOW.floor("min")-pd.Timedelta(minutes=1),300)
    q=b.market_quote("US500")
    if kind=="gap":f=f.drop(f.index[40])
    if kind=="bad_geometry":f.loc[f.index[40],"High"]=98
    if kind=="future":f.index=f.index+pd.Timedelta(minutes=1)
    if kind=="quarantine":f.attrs["quarantined_candles"]=[{"issue":"bad"}]
    if kind=="bad_spread":q.spread=3
    if kind=="stale_quote":q.update_utc=NOW-pd.Timedelta(minutes=1)
    if kind=="wrong_market":q.status="CLOSED"
    b.historical_closed_candles=lambda *a,**kw:f
    b.market_quote=lambda *a:q
    assert recover_closed_m1(b,"US500",2,now=NOW) is None

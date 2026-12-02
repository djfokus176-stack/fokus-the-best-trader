from types import SimpleNamespace
import pandas as pd
from trader.excursions import excursion_step
from trader.paper_lifecycle import ensure_tables,queue_paper,progress_paper,recent_positions
from trader.strategy import Decision
from trader.storage import connect

def test_exit_bar_extremes_are_not_future_excursions():
    bar=SimpleNamespace(Open=100,High=130,Low=98,Close=125)
    assert excursion_step("LONG",100,1,2,bar,98)==(2,2)
    assert excursion_step("SHORT",100,1,2,bar,102)==(2,2)
    assert excursion_step("LONG",100,None,None,bar)==(None,None)
    assert excursion_step("LONG",100,1,2,bar)==(2,30)

def test_persistent_auto_excursions(tmp_path):
    db=connect(tmp_path/"exc.sqlite")
    ensure_tables(db)
    t=pd.Timestamp("2026-12-02T15:00:00Z")
    src="Capital.com DEMO REST"
    tid=queue_paper(db,"US500",src,"MINUTE",Decision("LONG","EMA TREND","test",100,98,105,2),t,.6)
    assert tid
    frame=pd.DataFrame([[100,102,99,101],[101,120,98,115]],
                       index=pd.date_range(t+pd.Timedelta(minutes=1),periods=2,freq="min"),
                       columns=["Open","High","Low","Close"])
    progress_paper(db,frame,"US500",src,"MINUTE")
    row=recent_positions(db)[0]
    assert row["status"]=="CLOSED_SL"
    assert row["mae_lb_pts"]==2
    assert row["mfe_lb_pts"]==2

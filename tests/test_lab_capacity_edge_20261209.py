from types import SimpleNamespace
import pandas as pd
from trader import strategy_lab_paper as lab

def test_full_capacity_is_not_admission_and_preserves_every_row():
    rows=[{"id":str(i)} for i in range(200)]
    state={"lanes":{"S01":{"closed":rows}},"capacity":{"admission":True}}
    assert lab.lab_capacity(state)=={"reserved":200,"max":200,"remaining":0,"admission":False}
    assert len(state["lanes"]["S01"]["closed"])==200

def test_busy_bar_records_condition_and_event_without_creating_entry(monkeypatch):
    ix=pd.date_range("2026-12-09T15:00:00Z",periods=3,freq="min")
    d=pd.DataFrame({"Close":[100.,101.,102.]},index=ix)
    sid="S02"
    monkeypatch.setattr(lab,"evaluate",lambda *a,**kw:("LONG","test","session-event"))
    lane={"condition":"WAIT","bar":ix[0].isoformat(),"active":{"id":"existing"}}
    lab._observe_busy_bar(lane,sid,{lab.TF[sid]:d},{})
    assert lane["condition"]=="LONG" and lane["bar"]==ix[-1].isoformat()
    assert lane["last_event"]["LONG"]=="session-event"
    assert lane["active"]=={"id":"existing"} and "pending" not in lane
    lab._observe_busy_bar(lane,sid,{}, {})
    assert lane["condition"]=="DATA_MISSING"

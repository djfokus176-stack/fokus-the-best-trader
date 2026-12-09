from types import SimpleNamespace
import pytest
from trader.market import CapitalReadOnly,FeedError,RestCooldown
from trader.cloud_quote_pump import BorrowedDemoQuoteClient

def test_retry_after_and_shared_guard_prevent_network_calls():
    now=[100.]
    parent=CapitalReadOnly("fake","fake","fake")
    parent._rest_gate=RestCooldown(clock=lambda:now[0])
    child=BorrowedDemoQuoteClient(parent)
    calls=[]
    parent.session.get=lambda *a,**kw:(calls.append("parent") or SimpleNamespace(status_code=429,headers={"Retry-After":"120"}))
    child.session.get=lambda *a,**kw:(calls.append("child") or SimpleNamespace(status_code=200))
    parent._rest_call("get","fake")
    with pytest.raises(FeedError,match="HTTP 429 LOCAL_COOLDOWN"):
        child._rest_call("get","fake")
    with pytest.raises(FeedError,match="HTTP 429 LOCAL_COOLDOWN"):
        parent._rest_call("get","fake")
    assert calls==["parent"]
    now[0]+=120
    assert child._rest_call("get","fake").status_code==200
    assert calls==["parent","child"]

def test_repeated_throttling_backs_off_without_retry():
    now=[0.]
    gate=RestCooldown(clock=lambda:now[0])
    gate.record(SimpleNamespace(status_code=429,headers={}))
    now[0]=90.
    gate.check()
    gate.record(SimpleNamespace(status_code=429,headers={}))
    now[0]=269.
    with pytest.raises(FeedError,match="429"):gate.check()
    now[0]=270.
    gate.check()

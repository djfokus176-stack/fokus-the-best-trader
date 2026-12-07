"""BLS HTTP 403 stays a blocking macro-data failure."""
import requests
import pytest
from datetime import datetime,timezone
from trader.news_radar import BLS_ICS,fetch_bls_schedule


def test_bls_calendar_request_identifies_client_and_only_uses_official_url():
    seen=[]
    sample=("BEGIN:VCALENDAR\nBEGIN:VEVENT\nSUMMARY:Consumer Price Index\n"
            "DTSTART;TZID=America/New_York:20261210T083000\n"
            "END:VEVENT\nBEGIN:VEVENT\nSUMMARY:Employment Situation\nDTSTART;TZID=America/New_York:20261204T083000\nEND:VEVENT\nEND:VCALENDAR").encode()
    class Response:
        content=sample
        def raise_for_status(self): pass
    def fetch(url,**kwargs):
        seen.append((url,kwargs))
        return Response()
    events=fetch_bls_schedule(get=fetch,now=datetime(2026,11,25,14,0,tzinfo=timezone.utc))
    assert seen[0][0]==BLS_ICS
    assert "github.com/djfokus176-stack/fokus-the-best-trader" in seen[0][1]["headers"]["User-Agent"]
    assert "text/calendar" in seen[0][1]["headers"]["Accept"]
    assert events and any(e["wydarzenie"]=="Consumer Price Index" for e in events)


def test_bls_403_is_not_reinterpreted_as_empty_safe_calendar():
    response=requests.Response()
    response.status_code=403
    response.url=BLS_ICS
    class Rejected:
        content=b"ACCESS DENIED"
        def raise_for_status(self):
            raise requests.HTTPError("403 Forbidden",response=response)
    checked=fetch_bls_schedule(get=lambda *a,**kw:Rejected(),
        now=datetime(2026,12,7,18,0,tzinfo=timezone.utc))
    assert checked.source=="BLS_VERIFIED_MANUAL_NOT_LIVE"
    assert len(checked)>10
    with pytest.raises(ValueError,match="BLS_MANUAL_VERIFICATION_EXPIRED"):
        fetch_bls_schedule(get=lambda *a,**kw:Rejected(),
            now=datetime(2026,12,14,17,37,12,tzinfo=timezone.utc))

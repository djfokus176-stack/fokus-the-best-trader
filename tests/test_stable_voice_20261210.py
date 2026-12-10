from datetime import datetime,timezone,timedelta
from trader.stable_voice import verified_voice_events,advance_voice
from trader.browser_voice_player import voice_player_html
from trader.paper_sounds import alert_audio

AT=datetime(2026,12,10,14,0,tzinfo=timezone.utc)
def test_lab_voice_only_real_positions_and_no_history_replay():
    row={"sid":"S01","id":"one","side":"LONG","status":"CLOSED_SL",
         "opened_utc":(AT+timedelta(seconds=5)).isoformat(),
         "closed_utc":(AT+timedelta(seconds=10)).isoformat(),
         "entry_exec":100.,"exit_exec":98.,"pnl_pts":-2.}
    p={"strategy_lab_v1":{"lanes":{"S01":{"closed":[row,row],"pending":{**row,"id":"pending"}}}}}
    events=verified_voice_events(p,AT+timedelta(seconds=11))
    assert len(events)==2 and "Strata 2,00" in events[1]["text"]
    assert verified_voice_events(p,AT)==[]
    state,event=advance_voice([],None,enabled=True,now=AT,include_lab=True)
    assert event is None
    state,event=advance_voice(events,state,enabled=True,now=AT+timedelta(seconds=11),include_lab=True)
    assert event["kind"]=="PAPER_OPEN"
    state,event=advance_voice(events,state,enabled=True,now=AT+timedelta(seconds=20),include_lab=True)
    assert event["kind"]=="PAPER_CLOSE_SL"
    state,event=advance_voice(events,state,enabled=True,now=AT+timedelta(seconds=21),include_lab=True)
    assert event is None
    _,event=advance_voice(events,None,enabled=True,now=AT+timedelta(seconds=21),include_lab=True)
    assert event is None
    _,event=advance_voice(events,state,enabled=True,now=AT+timedelta(seconds=21),include_lab=False)
    assert event is None

def test_voice_with_speech_escapes_markup_and_has_mp3_fallback():
    data,mime,used=alert_audio("PAPER_OPEN","LONG",voice_enabled=True)
    assert used=="VOICE"
    html=voice_player_html(data,mime,kind="PAPER_OPEN",side="LONG",speech_text="Zysk 2,00 </script>")
    assert "SpeechSynthesisUtterance" in html and "playClip" in html
    assert "Zysk 2,00 </script>" not in html
    assert "data:audio/mpeg;base64," in html

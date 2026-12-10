"""Small owner-only CLOUD view. No API trading, database writes or strategy changes.

The entrypoint authenticates BEFORE calling this module. Price, checkpoint
and candles use separate read-only requests; failure in one panel does not
erase the others. Never render stale data as a current setup.
"""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from math import isfinite
from time import monotonic
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from .remote_checkpoint import RemoteCheckpoint
from .cloud_signal_radar import worker_signal_radar, current_setup_marker
from .cloud_scalp_5s_ui import assess_quote_snapshot
from .auto_sim_journal import auto_sim_journal, auto_history_range
from .paper_display import annotate_paper_history
from .paper_method_labels import method_attribution
from .cloud_ws_prices import assess_streaming_candle
from .signal_view import signal_view
from .live_chart_speed import quote_timing,archive_due,refresh_signal_cache
from .lab_chart_markers import lab_markers,add_lab_markers
from .strategy_lab_registry import BY_ID

PL=ZoneInfo("Europe/Warsaw")
SOURCE="Capital.com DEMO REST"


def verified_bars(frame):
    if (not isinstance(frame,pd.DataFrame) or frame.empty
            or not isinstance(frame.index,pd.DatetimeIndex)
            or frame.index.tz is None or frame.index.has_duplicates
            or not frame.index.is_monotonic_increasing):
        raise ValueError("Invalid archive")
    data=frame[["Open","High","Low","Close"]].astype(float)
    if not all(all(isfinite(v) for v in row) and
               0<row[2]<=min(row[0],row[3])<=max(row[0],row[3])<=row[1]
               for row in data.itertuples(index=False,name=None)):
        raise ValueError("Invalid OHLC")
    return data


def chart_positions(payload, begin, end):
    raw=(payload.get("tables") or {}).get("paper_positions_v3") or []
    rows=[]
    for row in raw:
        if not isinstance(row,dict) or row.get("source")!=SOURCE or row.get("epic")!="US500":
            continue
        if row.get("status") not in ("OPEN","CLOSED_TP","CLOSED_SL","CLOSED_TIMEOUT"):
            continue
        if not method_attribution(row)["label"].startswith("AUTO → "):
            continue
        for key in ("opened_utc","closed_utc"):
            try:
                stamp=pd.Timestamp(row.get(key))
                if stamp.tzinfo is not None and begin<=stamp<=end:
                    rows.append(row)
                    break
            except (TypeError,ValueError,OverflowError):
                continue
    return rows


def _report_error(label, exc):
    st.warning(label+" — "+type(exc).__name__+". Nie pokazuję danych jako aktualnych.")


def _price_panel(url,key,refresh_seconds=2):
    try:
        record=RemoteCheckpoint(url,key,timeout=5).fetch_live_quote("US500")
        q=assess_quote_snapshot(record)
        if q["fresh"]:
            a,b,c=st.columns(3)
            a.metric("US500 MID",f'{q["mid"]:.2f}')
            b.metric("BID / ASK",f'{q["bid"]:.2f} / {q["ask"]:.2f}')
            c.metric("Spread",f'{q["spread"]:.2f} pkt')
            st.caption("Świeży odczyt brokera przez worker; cel odświeżania panelu: "+str(refresh_seconds)+" s.")
            timing=quote_timing(record)
            def fmt(v):
                return f"{v:.2f} s" if v is not None else "BRAK"
            st.caption("Wiek ceny brokera: "+fmt(timing["vendor_age_seconds"])+
                       " | wiek od odbioru przez worker: "+fmt(timing["received_age_seconds"])+
                       " | broker → worker (zegary): "+fmt(timing["vendor_to_worker_seconds"]))
        else:
            st.warning("Brak aktualnej ceny — "+str(q.get("broker_status","UNKNOWN"))+
                       " | wiek zapisu: "+str(q.get("age_seconds"))+" s | timestamp brokera: "+str(q.get("broker_update_utc")))
            st.caption("Ostatni zapis MID (nie bieżąca cena): "+format(q["mid"],".2f"))
        return record
    except Exception as exc:
        _report_error("Cena niedostępna",exc)
        return None



TF_CHOICES={"MINUTE":"M1","MINUTE_5":"M5","MINUTE_15":"M15","HOUR":"H1"}
TF_MINUTES={"MINUTE":1,"MINUTE_5":5,"MINUTE_15":15,"HOUR":60}


def build_live_chart(frame, payload, record, tf, *, now=None, follow=True, price_line="MID",show_auto=True,show_lab=True,lab_sid="ALL"):
    """Chart-only. All traces use one timezone; partial bars never enter history."""
    if price_line not in ("MID","BID","ASK"):raise ValueError("Invalid price line")
    frame=verified_bars(frame)
    at=pd.Timestamp.now(tz="UTC") if now is None else pd.Timestamp(now)
    if at.tzinfo is None:
        raise ValueError("Chart clock must be timezone aware")
    at=at.tz_convert("UTC")
    step=pd.Timedelta(minutes=TF_MINUTES[tf])
    if frame.index[-1]>at:
        raise ValueError("Future closed candle")
    last=frame.index[-1]
    preview=assess_streaming_candle(record,TF_CHOICES[tf],now=at,last_closed_utc=last)
    # A missing closed bar is not filled by a current partial observation.
    bar=preview.get("bar") if preview.get("visible") else None
    right=max(last,pd.Timestamp(bar["at"])) if bar else last
    left=frame.index[0]
    # Plotly date axes do not reliably preserve mixed offset-aware inputs.
    # Convert ALL series, ledger markers and bounds to a common wall clock.
    # Use UTC across an offset change to avoid duplicated autumn-hour labels.
    zone=PL if left.tz_convert(PL).utcoffset()==right.tz_convert(PL).utcoffset() else ZoneInfo("UTC")
    def wall(t):
        v=pd.Timestamp(t)
        if v.tzinfo is None:
            raise ValueError("Naive source timestamp")
        return v.tz_convert(zone).tz_localize(None).to_pydatetime()
    fig=go.Figure(go.Candlestick(x=list(frame.index),
        open=frame.Open,high=frame.High,low=frame.Low,close=frame.Close,
        name="Zamknięte OHLC (MID)",increasing_line_color="#26a77b",decreasing_line_color="#ef5350"))
    segment=(frame.index.to_series().diff()!=step).cumsum()
    for period,color in ((9,"#f5ba40"),(21,"#45bdf0"),(50,"#ae8bff")):
        ema=frame.Close.groupby(segment).transform(lambda x:x.ewm(span=period,adjust=False,min_periods=period).mean())
        ema=ema.mask(frame.index.to_series().diff()!=step)
        fig.add_scatter(x=list(frame.index),y=ema,connectgaps=False,
                        mode="lines",name="EMA "+str(period),line={"color":color,"width":1.2})
    positions=[]
    lab_points=[]
    if payload:
        if show_auto:
            positions=chart_positions(payload,left,right)
            annotate_paper_history(fig,positions,"US500",SOURCE,None,show_labels=True)
        if show_lab:
            # Show only persisted events in displayed time range, even if
            # live feed has failed. Never manufacture a position or candle.
            lab_points=lab_markers(payload,left,right,lab_sid)
            add_lab_markers(fig,lab_points)
        if show_auto and tf=="MINUTE":
            marker=current_setup_marker(worker_signal_radar(payload,now=at),frame,(left,last))
            if marker:
                fig.add_scatter(x=[marker["at"]],y=[marker["price"]],mode="markers",
                                name=marker["label"],marker={"symbol":"diamond-open","size":15,"color":"#f5ba40"})
    # Remove ledger events outside the displayed interval by using matching
    # per-event arrays, preserving the original ledger and hover details.
    for trace in fig.data:
        if trace.type=="scatter" and str(trace.name).startswith("PAPER:"):
            keep=[i for i,t in enumerate(trace.x) if left<=pd.Timestamp(t)<=right]
            for field in ("x","y","text","customdata"):
                values=getattr(trace,field,None)
                if values is not None and not isinstance(values,str):
                    setattr(trace,field,[values[i] for i in keep])
    if bar:
        fig.add_trace(go.Candlestick(x=[bar["at"]],open=[bar["open"]],high=[bar["high"]],
            low=[bar["low"]],close=[bar["close"]],
            name="Bieżąca — "+("BID brokera" if preview["basis"]=="BID" else "MID obserwowany"),
            increasing_line_color="#e1b34d",decreasing_line_color="#e1b34d",opacity=.85))
    quote=None
    try:
        if record:
            q=assess_quote_snapshot(record,now=at)
            if q["fresh"]:
                quote=q[price_line.lower()]
    except (ValueError,TypeError,KeyError,OverflowError):
        pass
    if quote is not None:
        fig.add_hline(y=quote,line_dash="dot",line_color="#f5ba40",
                      annotation_text=price_line+" "+format(quote,".2f"))
    for trace in fig.data:
        if trace.x is not None:
            trace.x=[wall(t) for t in trace.x]
    lo=float(frame.Low.min()); hi=float(frame.High.max())
    if bar:
        lo=min(lo,float(bar["low"])); hi=max(hi,float(bar["high"]))
    # Include the quote only if it is close to the visible candle range.
    # Large disconnected prices must not flatten historical candles.
    pad=max(1.,(hi-lo)*.08)
    if quote is not None and lo-2*pad<=quote<=hi+2*pad:
        lo=min(lo,quote);hi=max(hi,quote)
    fig.update_layout(template="plotly_dark",height=580,xaxis_rangeslider_visible=False,
        margin={"l":8,"r":32,"t":48,"b":8},hovermode="closest",
        legend={"orientation":"h","y":1.02,"x":0,"font":{"size":10}},
        uirevision="live-follow" if follow else "manual-"+tf,
        xaxis={"title":"Czas "+("PL" if zone==PL else "UTC"),
               **({"range":[wall(left-step/2),wall(right+step)]} if follow else {"autorange":True})},
        yaxis={"side":"right",**({"range":[lo-pad,hi+pad]} if follow else {"autorange":True})})
    return fig,{"partial":bool(bar),"preview_reason":preview["reason"],
                "quote":quote,"last":last,"auto_positions_visible":len(positions),
                "lab_entries_visible":sum(p["phase"]=="OPEN" for p in lab_points),
                "lab_exits_visible":sum(p["phase"]=="CLOSE" for p in lab_points),
                "missing":int(sum(max(0,int(x/step)-1) for x in frame.index.to_series().diff().dropna()))}


def _render_signal(payload,record):
    fresh=False
    try:
        fresh=bool(record and assess_quote_snapshot(record)["fresh"])
    except (ValueError,TypeError,KeyError,OverflowError):
        pass
    view=signal_view(payload,fresh)
    st.markdown("### US500 — bieżący sygnał analityczny")
    if view["action"]=="LONG":
        st.success("LONG — SETUP BADAWCZY")
    elif view["action"]=="SHORT":
        st.error("SHORT — SETUP BADAWCZY")
    else:
        st.warning("WAIT — BRAK NOWEGO WEJŚCIA")
    st.caption(view["reason"]+" | "+view["method"])
    st.caption("Obserwowany kierunek: "+view["observation"]+" (nie sygnał wejścia)")
    if view["scan_utc"]:
        st.caption("Skan UTC: "+view["scan_utc"])
    row=view["active"] or (view["pending"] if view["action"]!="WAIT" else None)
    if row:
        st.caption(("Ostatni zapis pozycji symulowanej — nie nowe wejście" if view["active"] else "Plan symulacji — oczekuje na realizację")+" | "+row["Kierunek"]+" | "+row["Strategia"])
        a,b,c=st.columns(3)
        def fmt(key):
            v=row.get(key)
            return format(v,".2f") if v is not None else "—"
        a.metric("Zapisane wejście MID",fmt("Wejście (pkt)"))
        b.metric("SL",fmt("SL (pkt)"))
        c.metric("TP",fmt("TP (pkt)"))
    # Lab trades are not AUTO markers. Show the committed separate portfolio
    # totals here, so lack of an AUTO marker never means no Lab trades.
    lab=payload.get("strategy_lab_v1") if isinstance(payload,dict) else None
    if isinstance(lab,dict) and isinstance(lab.get("lanes"),dict):
        lanes=[v for v in lab["lanes"].values() if isinstance(v,dict)]
        closed=sum(len(v["closed"]) for v in lanes if isinstance(v.get("closed"),list))
        active=sum(bool(v.get("active")) for v in lanes)
        pending=sum(bool(v.get("pending")) for v in lanes)
        st.caption("STRATEGY LAB (oddzielnie od AUTO) — zapisane: "+
                   str(closed)+" zamknięć | "+str(active)+" otwartych | "+str(pending)+" oczekujących")
        st.caption("Stan LAB: "+str(lab.get("status","UNKNOWN"))+
                   " | ostatni zapis UTC: "+str(lab.get("heartbeat","BRAK")))
    st.caption("Wyłącznie analiza i symulacja. Brak potwierdzonej rentowności; nie jest to polecenie transakcji.")


def _live_chart_body(url,key,tf,count,follow,price_line,refresh_seconds,marker_mode="AUTO + LAB",lab_sid="ALL"):
    # Fast quote read is separate from infrequent archive + full ledger reads.
    # No broker calls or writes from the authenticated browser.
    record=_price_panel(url,key,refresh_seconds)
    cache_key="stable_chart_cache_"+tf+"_"+str(count)
    cached=st.session_state.get(cache_key,{})
    clock=monotonic()
    remote=RemoteCheckpoint(url,key,timeout=5)
    cached=refresh_signal_cache(cached,clock,remote)
    if archive_due(cached,clock,TF_MINUTES[tf],pd.Timestamp.now(tz="UTC")):
        cached={**cached,"attempt":clock,"error":None}
        try:
            frame=verified_bars(remote.fetch_candles("US500",tf,limit=count))
            if "frame" in cached and frame.index[-1]<cached["frame"].index[-1]:
                raise ValueError("Archive regressed")
            cached["frame"]=frame
        except Exception as exc:
            cached["error"]=type(exc).__name__
    st.session_state[cache_key]=cached
    if cached.get("signal_error"):
        st.warning("Brak bieżącego zapisu sygnału — "+cached["signal_error"])
    try:
        _render_signal(cached.get("payload",{}),record)
    except Exception as exc:
        _report_error("Sygnał niedostępny",exc)
    if cached.get("error"):
        st.warning("Odczyt OHLC nieudany — "+cached["error"]+"; ostatnia zweryfikowana historia, nie nowe świece.")
    if "frame" not in cached:
        st.info("Brak zweryfikowanych świec dla "+TF_CHOICES[tf])
        return
    try:
        fig,info=build_live_chart(cached["frame"],cached.get("payload",{}),record,tf,follow=follow,price_line=price_line,
            show_auto=marker_mode in ("AUTO + LAB","AUTO"),show_lab=marker_mode in ("AUTO + LAB","LAB"),lab_sid=lab_sid)
        if info["quote"] is None:
            st.warning("WYKRES HISTORYCZNY — brak świeżego kwotowania LIVE. Nie dopisuję sztucznych świec.")
        st.plotly_chart(fig,width="stretch",key="stable_live_chart_"+tf+"_"+str(count)+"_"+str(follow)+"_"+price_line+"_"+marker_mode+"_"+lab_sid)
        if marker_mode!="BRAK":
            st.caption("W widocznym zakresie: AUTO "+str(info["auto_positions_visible"])+" pozycji | LAB "+str(info["lab_entries_visible"])+" wejść / "+str(info["lab_exits_visible"])+" wyjść. Tylko zapisane zdarzenia; ceny znaczników MID, wykonanie w dymku.")
            if not any(info[k] for k in ("auto_positions_visible","lab_entries_visible","lab_exits_visible")):
                st.info("Brak zapisanych transakcji w widocznym zakresie. Wybierz więcej świec lub wyższy interwał.")
        age=(pd.Timestamp.now(tz="UTC")-info["last"]).total_seconds()/60
        st.caption("Ostatnia zamknięta: "+info["last"].tz_convert(PL).strftime("%d.%m %H:%M")+" PL | "+f"{age:.1f} min temu. Brakujące przedziały: {info['missing']}.")
        st.caption("Bieżąca świeca: "+("widoczna, niezamknięta; nie używana w strategiach" if info["partial"] else "niedostępna — "+info["preview_reason"])+" | cel panelu "+str(refresh_seconds)+" s; kontrola zapisu sygnału co ~3 s; archiwum 5–30 s.")
        st.caption("Linia "+price_line+" to aktualne kwotowanie. Historia MID nie jest przeliczana na fikcyjny BID/ASK.")
    except Exception as exc:
        _report_error("Wykres niedostępny",exc)


@st.fragment(run_every="1s")
def _live_chart_ultra(url,key,tf,count,follow,price_line,marker_mode="AUTO + LAB",lab_sid="ALL"):
    _live_chart_body(url,key,tf,count,follow,price_line,1,marker_mode,lab_sid)


@st.fragment(run_every="2s")
def _live_chart_fast(url,key,tf,count,follow,price_line,marker_mode="AUTO + LAB",lab_sid="ALL"):
    _live_chart_body(url,key,tf,count,follow,price_line,2,marker_mode,lab_sid)


@st.fragment(run_every="5s")
def _live_chart_panel(url,key,tf,count,follow,price_line="MID",marker_mode="AUTO + LAB",lab_sid="ALL"):
    _live_chart_body(url,key,tf,count,follow,price_line,5,marker_mode,lab_sid)


@st.fragment(run_every="30s")
def _dashboard(url,key,tf,count):
    remote=None
    payload={}
    radar={}
    try:
        remote=RemoteCheckpoint(url,key,timeout=8)
        version,payload=remote.fetch()
        radar=worker_signal_radar(payload)
        meta=payload.get("meta") or {}
        quality=meta.get("scan_quality") or {}
        audit=payload.get("last_vote_audit") or {}
        if radar["current"]:
            action=audit.get("decision","WAIT")
            if action not in ("LONG","SHORT","WAIT"):
                action="WAIT"
            st.subheader("Decyzja workera: "+action)
            st.caption("Głosy RAW: LONG "+str(radar["raw_long"])+" / SHORT "+str(radar["raw_short"])+
                       " | MTF: LONG "+str(radar["mtf_long"])+" / SHORT "+str(radar["mtf_short"]))
            if audit.get("blockers"):
                st.warning("Blokada: "+", ".join(str(x) for x in audit["blockers"]))
            if radar["conflict"]:
                st.warning("Konflikt LONG/SHORT — brak zatwierdzonego wejścia.")
        else:
            st.warning("Brak aktualnego potwierdzonego sygnału: "+radar["reason"])
        st.caption("Checkpoint "+str(version)+" | ostatni skan UTC: "+
                   str(meta.get("last_scan_utc","BRAK"))+" | stan: "+
                   str(quality.get("code","UNKNOWN")))
        st.caption("Sygnał analizy to nie otwarcie pozycji.")
    except Exception as exc:
        payload={}
        _report_error("Checkpoint niedostępny",exc)
    if payload:
        try:
            journal=auto_sim_journal(payload,limit=20)
            if not journal["known"]:
                st.warning("Brak zweryfikowanego rejestru AUTO.")
                return
            today=datetime.now(PL).date()
            a=auto_history_range(payload,start=today,end=today)
            b=auto_history_range(payload,start=today-timedelta(days=today.weekday()),end=today)
            c1,c2,c3=st.columns(3)
            c1.metric("AUTO dzisiaj",f'{a["net_pts"]:+.2f} pkt',f'{len(a["rows"])} zamknięć')
            c2.metric("AUTO tydzień",f'{b["net_pts"]:+.2f} pkt',f'{len(b["rows"])} zamknięć')
            c3.metric("Otwarte teraz",int(journal["active"] is not None))
            if journal["active"]:
                st.write(journal["active"])
            with st.expander("Historia symulacji — ostatnie zamknięte AUTO",expanded=False):
                if journal["rows"]:
                    st.dataframe(pd.DataFrame(journal["rows"]),hide_index=True,width="stretch")
            with st.expander("Pełne archiwum — eksport",expanded=False):
                all_rows=auto_history_range(payload)["rows"]
                st.caption("Zamknięte AUTO w całym zachowanym rejestrze: "+str(len(all_rows))+" | netto "+f'{sum(x["Wynik (pkt)"] for x in all_rows):+.2f} pkt')
                if all_rows:
                    st.download_button("Pobierz całe AUTO CSV",
                        pd.DataFrame(all_rows).to_csv(index=False).encode("utf-8-sig"),
                        file_name="FOKUS_AUTO_PELNA_HISTORIA.csv",mime="text/csv",
                        key="stable_csv")
                st.caption("Pełny zachowany rejestr AUTO; nie obejmuje RAW ani innych testów.")
        except Exception as exc:
            _report_error("Historia niedostępna",exc)
        with st.expander("QUANT ENGINE / QUANT BATTLE — wyniki badawcze",expanded=False):
            try:
                from .quant_engine_lab import engine_summary
                from .quant_battle import battle_metrics
                state=payload.get("quant_engine_lab") or {}
                st.caption("Nowy silnik: "+str(state.get("status","NOT_STARTED"))+" | ostatnia M1: "+str(state.get("last_candle_utc","BRAK")))
                st.caption("Worker fingerprint: "+str((payload.get("meta") or {}).get("worker_source_fingerprint","UNKNOWN")))
                if state:
                    st.dataframe(pd.DataFrame(engine_summary(state)),hide_index=True,width="stretch")
                    rows=state.get("signal_log") or []
                    if rows:
                        st.download_button("Pobierz zachowane sygnały i blokady CSV",pd.DataFrame(rows).to_csv(index=False).encode("utf-8-sig"),file_name="FOKUS_ENGINE_SIGNAL_LOG.csv",mime="text/csv",key="engine_signal_csv")
                    lane=st.selectbox("Eksport wariantu ENGINE",list((state.get("lanes") or {}).keys()),key="engine_lane")
                    trades=((state.get("lanes") or {}).get(lane) or {}).get("closed") or []
                    if trades:
                        st.download_button("Pobierz zamknięcia wariantu",pd.DataFrame(trades).to_csv(index=False).encode("utf-8-sig"),file_name="FOKUS_ENGINE_"+lane.replace(" ","_")+".csv",mime="text/csv",key="engine_trade_csv")
                    st.caption("Log: "+str(len(rows))+" z "+str(state.get("signal_log_total",0))+" zdarzeń; maks. 240 zapisów. MAE/MFE to dolne granice ruchu MID.")
                battle=payload.get("quant_battle") or {}
                if battle.get("lanes"):
                    summary=[]
                    for name,v in battle["lanes"].items():
                        metrics=battle_metrics(v); metrics.pop("rows",None)
                        summary.append({"lane":name,**metrics,"reason":v.get("last_reason")})
                    st.dataframe(pd.DataFrame(summary),hide_index=True,width="stretch")
                st.caption("Oddzielne symulacje PAPER, nie potwierdzona rentowność. Maks. 120 zachowanych zamknięć na wariant.")
            except Exception as exc:
                _report_error("Raport badawczy niedostępny",exc)
        try:
            from .strategy_lab_ui import render_strategy_lab
            render_strategy_lab(payload,remote)
        except Exception as exc:
            _report_error("Strategy Lab niedostępny",exc)
        try:
            from .global_research_ui import render_global_research
            render_global_research(payload)
        except Exception as exc:
            _report_error("Global research niedostępny",exc)


def _voice_test():
    from .paper_sounds import alert_audio
    from .browser_voice_player import render_voice_player
    kind=st.selectbox("Test nagrania",["LONG","SHORT","ZAMKNIĘCIE"],key="stable_voice_test")
    sound_kind="PAPER_CLOSE_TP" if kind=="ZAMKNIĘCIE" else "PAPER_OPEN"
    side="SHORT" if kind=="SHORT" else "LONG"
    audio,mime,used=alert_audio(sound_kind,side,voice_enabled=True)
    render_voice_player(audio,mime,kind=sound_kind,side=side)
    st.audio(audio,format=mime,autoplay=False)
    st.caption("TEST nagrania — nie jest transakcją. Chrome może blokować automatyczne odtwarzanie.")


@st.fragment(run_every="8s")
def _stable_voice_listener(cache_key,enabled,include_lab):
    from .stable_voice import verified_voice_events,advance_voice
    from .paper_sounds import alert_audio
    from .browser_voice_player import render_voice_player
    if not enabled:
        st.session_state.pop("stable_voice_state",None)
        st.session_state.pop("stable_voice_last",None)
        return
    cache=st.session_state.get(cache_key,{})
    payload=cache.get("payload")
    if not payload or cache.get("signal_error"):
        st.warning("Lektor: brak potwierdzonego odczytu rejestru.")
        return
    events=verified_voice_events(payload)
    state,event=advance_voice(events,st.session_state.get("stable_voice_state"),enabled=True,include_lab=include_lab)
    st.session_state["stable_voice_state"]=state
    if event:st.session_state["stable_voice_last"]=event
    last=st.session_state.get("stable_voice_last")
    st.caption("Lektor aktywny: "+("AUTO + LAB" if include_lab else "AUTO")+" • tylko nowe zapisane zdarzenia • nasłuch ~8 s")
    if last:
        audio,mime,used=alert_audio(last["kind"],last["side"],voice_enabled=True)
        st.write(last["text"])
        render_voice_player(audio,mime,kind=last["kind"],side=last["side"],
            event_id=event["event_id"] if event else None,autostart=event is not None,
            speech_text=last["text"])
        st.caption("Głos systemowy PL podaje wynik; jeśli niedostępny, odtwarzany jest lokalny klip MP3. Automatyczne odtwarzanie zależy od przeglądarki.")


def render_stable_terminal(secret):
    st.title("FOKU$ THE BEST TRADER — GLOBAL AI PRO MAX 90")
    st.caption("Lekki terminal chmurowy • PAPER • tylko odczyt. Pełny panel w menu bocznym.")
    url,key=secret("FOKUS_SUPABASE_URL"),secret("FOKUS_SUPABASE_SECRET_KEY")
    if not url or not key:
        st.error("Brakuje konfiguracji odczytu Supabase. Nie uruchamiam lokalnego skanera ani brokera.")
        return
    opts={"M1":"MINUTE","M5":"MINUTE_5","M15":"MINUTE_15","H1":"HOUR"}
    a,b=st.columns(2)
    choice=a.selectbox("Interwał wykresu",list(opts),key="stable_tf")
    count=b.select_slider("Liczba świec",options=[65,90,180,300],value=180,key="stable_count")
    follow=st.checkbox("Śledź najnowszą cenę (automatyczna oś)",value=True,key="stable_follow_live")
    speed=st.selectbox("ULTRA FAST — tempo panelu",["FAST 2 s","ULTRA 1 s","ECO 5 s"],key="stable_live_speed")
    price_line=st.radio("Linia ceny LIVE",["MID","BID","ASK"],horizontal=True,key="stable_price_line")
    st.caption("ULTRA to częstszy odczyt z bazy, nie szybsza analiza strategii ani gwarancja nowych ticków. ECO ogranicza obciążenie.")
    panel={"FAST 2 s":_live_chart_fast,"ULTRA 1 s":_live_chart_ultra,"ECO 5 s":_live_chart_panel}[speed]
    marker_mode=st.radio("Transakcje na wykresie",["AUTO + LAB","AUTO","LAB","BRAK"],horizontal=True,key="stable_markers")
    lab_sid=st.selectbox("Strategia LAB na wykresie",["ALL",*BY_ID],format_func=lambda x:"Wszystkie" if x=="ALL" else x+" — "+BY_ID[x]["name"],key="stable_lab_markers") if marker_mode in ("AUTO + LAB","LAB") else "ALL"
    st.subheader("🔊 Lektor PAPER")
    voice=st.checkbox("Włącz lektora LONG / SHORT / zamknięcie",value=False,key="stable_voice_enabled")
    include_lab=st.checkbox("Czytaj także transakcje LAB",value=False,key="stable_voice_include_lab",disabled=not voice)
    with st.expander("TEST LEKTORA — odtwórz głos",expanded=False):
        _voice_test()
    panel(url,key,opts[choice],count,follow,price_line,marker_mode,lab_sid)
    _stable_voice_listener("stable_chart_cache_"+opts[choice]+"_"+str(count),voice,include_lab)
    _dashboard(url,key,opts[choice],count)
    st.caption("Worker działa niezależnie od przeglądarki. Tryb STABILNY nie zmienia jego strategii, limitów ani zapisów.")

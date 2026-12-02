"""Small owner-only CLOUD view. No API trading, database writes or strategy changes.

The entrypoint authenticates BEFORE calling this module. Price, checkpoint
and candles use separate read-only requests; failure in one panel does not
erase the others. Never render stale data as a current setup.
"""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from math import isfinite
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from .remote_checkpoint import RemoteCheckpoint
from .cloud_signal_radar import worker_signal_radar, current_setup_marker
from .cloud_scalp_5s_ui import assess_quote_snapshot
from .auto_sim_journal import auto_sim_journal, auto_history_range
from .paper_display import annotate_paper_history
from .paper_method_labels import method_attribution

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


@st.fragment(run_every="5s")
def _price_panel(url,key):
    try:
        record=RemoteCheckpoint(url,key,timeout=5).fetch_live_quote("US500")
        q=assess_quote_snapshot(record)
        if q["fresh"]:
            a,b,c=st.columns(3)
            a.metric("US500 MID",f'{q["mid"]:.2f}')
            b.metric("BID / ASK",f'{q["bid"]:.2f} / {q["ask"]:.2f}')
            c.metric("Spread",f'{q["spread"]:.2f} pkt')
            st.caption("Świeży odczyt brokera przez worker; odświeżanie co 5 sekund.")
        else:
            st.warning("Brak aktualnej ceny — "+str(q.get("broker_status","UNKNOWN"))+
                       " | wiek zapisu: "+str(q.get("age_seconds"))+" s | timestamp brokera: "+str(q.get("broker_update_utc")))
            st.caption("Ostatni zapis MID (nie bieżąca cena): "+format(q["mid"],".2f"))
    except Exception as exc:
        _report_error("Cena niedostępna",exc)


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
    try:
        if remote is None:
            remote=RemoteCheckpoint(url,key,timeout=8)
        frame=verified_bars(remote.fetch_candles("US500",tf,limit=count))
        fig=go.Figure(go.Candlestick(x=frame.index.tz_convert(PL),
            open=frame.Open,high=frame.High,low=frame.Low,close=frame.Close,
            name="Zamknięte OHLC"))
        step=pd.Timedelta(minutes={"MINUTE":1,"MINUTE_5":5,"MINUTE_15":15,"HOUR":60}[tf])
        segment=(frame.index.to_series().diff()!=step).cumsum()
        for period,color in ((9,"#f5ba40"),(21,"#45bdf0"),(50,"#ae8bff")):
            ema=frame.Close.groupby(segment).transform(lambda x:x.ewm(span=period,adjust=False,min_periods=period).mean())
            ema=ema.mask(frame.index.to_series().diff()!=step)
            fig.add_scatter(x=frame.index.tz_convert(PL),y=ema,connectgaps=False,
                            mode="lines",name="EMA "+str(period),line={"color":color,"width":1.2})
        viewport=(frame.index[0],frame.index[-1])
        if payload:
            try:
                positions=chart_positions(payload,*viewport)
                annotate_paper_history(fig,positions,"US500",SOURCE,None,show_labels=True)
                if tf=="MINUTE":
                    marker=current_setup_marker(radar,frame,viewport)
                    if marker:
                        fig.add_scatter(x=[pd.Timestamp(marker["at"]).tz_convert(PL)],
                            y=[marker["price"]],mode="markers",name=marker["label"],
                            marker={"symbol":"diamond-open","size":15,"color":"#f5ba40"})
            except Exception as exc:
                _report_error("Znaczniki transakcji niedostępne",exc)
        fig.update_layout(template="plotly_dark",height=580,xaxis_rangeslider_visible=False,
                          margin={"l":5,"r":5,"t":20,"b":5},
                          uirevision="stable_"+tf+"_"+str(count),
                          xaxis={"range":[t.tz_convert(PL) for t in viewport]})
        st.plotly_chart(fig,width="stretch",key="stable_cloud_chart")
        last=frame.index[-1]
        age=(pd.Timestamp.now(tz="UTC")-last).total_seconds()/60
        st.caption("Ostatnia zamknięta świeca: "+last.tz_convert(PL).strftime("%d.%m %H:%M")+" PL | "+f"{age:.1f} min temu. Luki nie są uzupełniane sztucznie.")
    except Exception as exc:
        _report_error("Wykres zamkniętych świec niedostępny",exc)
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
            if journal["rows"]:
                st.markdown("#### Ostatnie zamknięte AUTO")
                st.dataframe(pd.DataFrame(journal["rows"]),hide_index=True,width="stretch")
            with st.expander("Pełne archiwum — eksport",expanded=False):
                all_rows=auto_history_range(payload)["rows"]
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


def render_stable_terminal(secret):
    st.title("FOKU$ THE BEST TRADER — STABILNY")
    st.caption("Lekki terminal chmurowy • PAPER • tylko odczyt. Pełny panel w menu bocznym.")
    url,key=secret("FOKUS_SUPABASE_URL"),secret("FOKUS_SUPABASE_SECRET_KEY")
    if not url or not key:
        st.error("Brakuje konfiguracji odczytu Supabase. Nie uruchamiam lokalnego skanera ani brokera.")
        return
    opts={"M1":"MINUTE","M5":"MINUTE_5","M15":"MINUTE_15","H1":"HOUR"}
    a,b=st.columns(2)
    choice=a.selectbox("Interwał wykresu",list(opts),key="stable_tf")
    count=b.select_slider("Liczba świec",options=[65,90,180,300],value=180,key="stable_count")
    _price_panel(url,key)
    _dashboard(url,key,opts[choice],count)
    st.caption("Worker działa niezależnie od przeglądarki. Tryb STABILNY nie zmienia jego strategii, limitów ani zapisów.")

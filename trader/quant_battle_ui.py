"""Read-only owner view of independently saved QUANT BATTLE experiments."""
from datetime import datetime
import pandas as pd
import streamlit as st
from .quant_battle import LANES, WARSAW, battle_metrics, risk_replay
from .auto_sim_journal import auto_history_bounds


def render_quant_battle(payload):
    with st.expander("🧪 FOKU$ QUANT BATTLE 3.0 — niezależne testy PAPER",expanded=False):
        state=payload.get("quant_battle") or {}
        st.caption("AUTO v3 bez zmian. Warianty zaczynają od nowego skanu, "
                   "nie odtworzonego z historii. Wspólny model RAW: następna M1, "
                   "SL/TP, max 20 M1, spread + poślizg; pełna jakość MTF nadal obowiązuje. "
                   "MTF ORIGINAL to kontrola w modelu RAW, nie wynik obecnego AUTO.")
        st.caption("SMART: dzienny DD 15 pkt, 30 min po dwóch stratach, "
                   "spread <= 1 pkt; dodatkowo obowiązują standardowe limity RAW. "
                   "NY: pierwsze 15 minut ET, wybicie/retest i istniejący sygnał BREAKOUT RETEST.")
        if not state:
            st.info("Brak zapisu QUANT BATTLE z workera. Nie ma jeszcze wyników forward.")
        else:
            st.caption("Status workera: "+str(state.get("status","UNKNOWN")))
            labels={"week":"Aktualny tydzień","previous_week":"Poprzedni tydzień",
                    "today":"Dzisiaj","month":"Aktualny miesiąc","all":"Cała zachowana historia"}
            period=st.selectbox("Okres QUANT BATTLE",list(labels),
                      format_func=labels.get,key="quant_battle_period_v1")
            start,end=auto_history_bounds(period,datetime.now(WARSAW).date())
            summary=[]
            lanes=state.get("lanes") or {}
            for lane in LANES:
                saved=lanes.get(lane) or {}
                m=battle_metrics(saved,start,end)
                summary.append({"Wariant":lane,"Zamknięte":m["n"],"Dni ET":m["sessions"],
                    "Netto pkt":m["net"],"EV netto":m["ev"],"PF":m["pf"],
                    "Trafność %":m["win_pct"],"Max DD":m["dd"],
                    "EV koszt 1,5x":m["stress_1_5"],"EV koszt 2x":m["stress_2"],
                    "Ocena":m["status"],"CLOSED łącznie":saved.get("closed_total"),
                    "Ostatni skan":saved.get("last_candle_utc"),
                    "Ostatni stan":saved.get("last_reason","BRAK")})
            st.dataframe(pd.DataFrame(summary),hide_index=True,width="stretch")
            lane=st.selectbox("Eksport wariantu",LANES,key="quant_battle_lane_v1")
            m=battle_metrics(lanes.get(lane) or {},start,end)
            if m["rows"]:
                st.download_button("Pobierz CSV wybranego wariantu",
                    data=pd.DataFrame(m["rows"]).to_csv(index=False).encode("utf-8-sig"),
                    file_name="FOKUS_BATTLE_"+lane.replace(" ","_")+"_"+period+".csv",
                    mime="text/csv",key="quant_battle_csv_v1")
            st.caption("Maks. 120 ostatnich rozliczeń na wariant; wcześniejsze "
                       "sumy nie są domyślane. Min. 100 zamknięć i 20 sesji ET "
                       "to dopiero wstępna próba, nie dowód rentowności.")
        st.markdown("**SAFE 10 / 15 / 20 / 25 — replay zapisanych AUTO**")
        positions=(payload.get("tables") or {}).get("paper_positions_v3") or []
        risk=risk_replay(positions)
        if risk and any(row["Zachowane"] for row in risk):
            st.dataframe(pd.DataFrame(risk),hide_index=True,width="stretch")
            st.caption("Symulacja pomijania istniejących transakcji po dziennym DD. "
                       "Nie uwzględnia alternatywnych okazji ani zmian wyjść; nie jest forward.")
        else:
            st.info("Brak odpowiedniego niepokrywającego się archiwum AUTO do replay.")
        st.caption("FALA 30 SHORT, ELASTIC VWAP, MAE/MFE i nowe reguły wyjść: "
                   "nieaktywne w tym etapie; bez wiarygodnych danych nie tworzę wyników.")

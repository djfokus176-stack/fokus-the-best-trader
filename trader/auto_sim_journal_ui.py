"""Simple owner view of the automatic virtual trading ledger.

No broker API calls and no writes; the worker remains the sole author of
real OHLC-driven simulated OPEN/CLOSE transitions.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd
import streamlit as st

from .auto_sim_journal import (auto_sim_journal, _utc, WARSAW,
                               auto_history_range, auto_history_bounds)


def render_auto_sim_journal(payload):
    st.markdown("#### 🤖 BOT HANDLUJE AUTOMATYCZNIE — NA NIBY")
    st.caption(
        "Bot sam wybiera LONG lub SHORT, symuluje wejście, pilnuje SL/TP "
        "i zamyka pozycję albo po upływie limitu czasu. "
        "Wszystko zapisuje w archiwum. Bez wpłat, kwot i zleceń brokera. "
        "To własny dziennik symulacji, a nie konto ani zlecenie brokera."
    )
    data=auto_sim_journal(payload)
    if not data["known"]:
        st.warning("Brak potwierdzonego dziennika automatycznych pozycji "
                   "w checkpointcie. Nie pokazuję fikcyjnych wejść.")
        return
    meta=payload.get("meta") or {}
    if "auto_virtual_daily_brake_enabled" in meta:
        if meta["auto_virtual_daily_brake_enabled"]:
            st.warning("W symulacji AUTO jest włączony dodatkowy limit "
                       "dziennego obsunięcia. Może wstrzymywać nowe wejścia.")
        else:
            st.caption("✅ Dzienny hamulec strat w symulacji AUTO: WYŁĄCZONY. "
                       "Nie zatrzyma nowych wirtualnych wejść po serii strat. "
                       "Sprawdzenie świeżości danych, MTF i pozostałe "
                       "warunki wejścia nadal obowiązują.")
    else:
        st.caption("Status dziennego hamulca strat nie został jeszcze "
                   "potwierdzony w nowym checkpointcie workera.")
    last=_utc(meta.get("last_scan_utc"))
    age=(datetime.now(timezone.utc)-last).total_seconds() if last else None
    if age is None or age<0 or age>600:
        st.warning("Ostatni skan workera nie jest świeży. "
                   "Poniżej widać zapisane archiwum, nie dowód bieżącej pracy bota.")
    a,b,c,d=st.columns(4)
    a.metric("Bot otworzył",data["opened"])
    b.metric("Bot zamknął",data["closed"])
    c.metric("Otwarte teraz",int(data["active"] is not None))
    d.metric("Bilans netto",f'{data["net_pts"]:+.2f} pkt')
    active=data["active"]
    if active is not None:
        st.success(
            f'🟢 OTWARTA {active["Kierunek"]} | '
            f'Strategia: {active["Strategia"]} | '
            f'Potwierdzone wejście: {active["Otwarcie (Polska)"]} | '
            f'Cena wejścia {active["Wejście (pkt)"]} | '
            f'SL {active["SL (pkt)"]} | TP {active["TP (pkt)"]}.'
        )
    else:
        st.info("⚪ Bot obecnie NIE MA OTWARTEJ pozycji. "
                "Czeka na zatwierdzony układ. WAIT nie jest awarią.")
    pending=data["pending"]
    if pending is not None:
        st.caption(f'⏳ Przygotowany {pending["Kierunek"]} '
                   f'({pending["Strategia"]}) — jeszcze NIE OTWARTY. '
                   "Otworzy się w symulacji dopiero po spełnieniu zasad "
                   "następnej zamkniętej świecy.")
    latest=data["latest_closed"]
    if latest is not None:
        outcome=latest["Status"].replace("ZAMKNIĘTA • ","")
        st.markdown(
            f'**Ostatnie zamknięcie:** {latest["Kierunek"]} — {outcome}, '
            f'{latest["Zamknięcie (Polska)"]} | '
            f'wynik **{latest["Wynik (pkt)"]:+.2f} pkt**.'
        )
    st.markdown("##### 📒 ARCHIWUM — CO BOT OTWORZYŁ I KIEDY ZAMKNĄŁ")
    st.caption("UWAGA: eksport ikonką tabeli obejmuje tylko ostatnie 20 zamknięć. Pełny CSV pobierz przyciskiem HISTORY MASTER poniżej.")
    displayed=([active] if active else []) + ([pending] if pending else []) + data["rows"]
    if displayed:
        fields=("Kierunek","Strategia","Status","Otwarcie (Polska)",
                "Zamknięcie (Polska)","Wejście (pkt)","Wyjście (pkt)",
                "SL (pkt)","TP (pkt)","Wynik (pkt)","ID")
        st.dataframe(pd.DataFrame(displayed,columns=fields),
                     hide_index=True,width="stretch")
    else:
        st.caption("Brak potwierdzonych automatycznych wejść. "
                   "Nie dodaję do archiwum samych prognoz LONG/SHORT.")
    with st.expander("📥 HISTORY MASTER — pełna historia AUTO i eksport CSV",
                     expanded=True):
        today = datetime.now(WARSAW).date()
        labels = {"week": "Aktualny tydzień", "previous_week": "Poprzedni tydzień",
                  "today": "Dzisiaj", "yesterday": "Wczoraj",
                  "month": "Aktualny miesiąc", "last30": "Ostatnie 30 dni",
                  "all": "Cała zachowana historia", "custom": "Dowolny zakres"}
        period = st.selectbox("Zakres zamknięć (Polska)", list(labels),
                              format_func=labels.get, key="fokus_auto_history_period_v2")
        if period == "custom":
            bounds = st.date_input("Od — do", value=auto_history_bounds("week", today),
                                   max_value=today, key="fokus_auto_history_dates_v2")
        else:
            bounds = auto_history_bounds(period, today)
        if isinstance(bounds, (tuple, list)) and len(bounds) == 2:
            start, end = bounds
            if (start is not None and end is not None and start > end):
                st.warning("Data początkowa nie może być późniejsza od końcowej.")
            else:
                history = auto_history_range(payload, start=start, end=end)
                st.caption(f'Zamknięcia w zakresie: {len(history["rows"])} / '
                           f'{history["all_closed"]} w zachowanym dzienniku AUTO. '
                           f'Netto: {history["net_pts"]:+.2f} pkt. '
                           "Brak limitu 20/100. Nie obejmuje OPEN/PENDING ani RAW. "
                           "Zakres oznacza zachowane dane, nie gwarancję pełnego pokrycia rynku.")
                if history["incomplete"]:
                    st.warning("Część wpisów dziennika jest niekompletna lub zduplikowana.")
                if history["rows"]:
                    export = pd.DataFrame(history["rows"])
                    if st.checkbox("Pokaż pełną tabelę (opcjonalnie)",
                                   value=False, key="fokus_auto_full_table_v3"):
                        st.dataframe(export, hide_index=True, width="stretch")
                    suffix = "ALL" if start is None else f"{start.isoformat()}_{end.isoformat()}"
                    st.download_button("Pobierz pełny CSV AUTO — wybrany zakres",
                                       data=export.to_csv(index=False).encode("utf-8-sig"),
                                       file_name=f"FOKUS_AUTO_{suffix}.csv",
                                       mime="text/csv", key="fokus_auto_history_csv_v2")
                else:
                    st.info("Brak zachowanych zamknięć AUTO w tym zakresie.")
        else:
            st.info("Wybierz obie daty zakresu.")
    if data["invalidated"] or data["incomplete"]:
        st.caption("Nierozliczane jako wynik: "
                   f'{data["invalidated"]} unieważnionych setupów; '
                   f'{data["incomplete"]} wierszy z brakującymi danymi.')
    st.caption(
        "Otwarcie jest modelowane na podstawie kolejnej zamkniętej świecy; "
        "bot rozpoznaje je po jej zamknięciu, nie w czasie rzeczywistym. "
        "Wyniki w punktach uwzględniają modelowane koszty i nie są "
        "wynikami zleceń brokera ani dowodem przyszłej skuteczności."
    )

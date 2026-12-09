"""Owner-only audit; no order calls or checkpoint writes."""
import json
from datetime import datetime,timezone
import pandas as pd
import streamlit as st
from .global_research import canonical_closed,ranking,day_report,walkforward_sniper,stamp

def render_global_research(payload):
    with st.expander("GLOBAL AI PRO MAX 90 — audyt, ranking i SNIPER",expanded=False):
        if not st.checkbox("Oblicz pełny raport AUTO + LAB",key="global_report_enabled"):
            st.caption("Raport z zachowanych danych, bez nowych zapytań API. Nie obejmuje innych rejestrów (RAW/QUANT).")
        else:
            rows,diag=canonical_closed(payload)
            st.json(diag,expanded=False)
            st.caption("Wynik netto już uwzględnia modelowane koszty. Nie sumujemy punktów różnych instrumentów. LAB to niezależne symulacje, nie wspólny kapitał.")
            st.dataframe(pd.DataFrame(day_report(rows)),hide_index=True,width="stretch")
            st.dataframe(pd.DataFrame(ranking(rows)),hide_index=True,width="stretch")
            if rows:
                st.download_button("GLOBAL — wszystkie zachowane AUTO + LAB CSV",pd.DataFrame(rows).to_csv(index=False).encode("utf-8-sig"),"FOKUS_GLOBAL_AUTO_LAB.csv","text/csv",key="global_csv")
                st.download_button("GLOBAL — JSON z audytem",json.dumps({"rows":rows,"audit":diag},ensure_ascii=False,allow_nan=False).encode("utf-8"),"FOKUS_GLOBAL_AUTO_LAB.json","application/json",key="global_json")
            if st.checkbox("SNIPER — badanie progów 50–95% (walk-forward)",key="global_sniper"):
                st.dataframe(pd.DataFrame(walkforward_sniper(rows)),hide_index=True,width="stretch")
                st.caption("Retrospektywna próba krocząca, minimum 30 wcześniejszych zamknięć i 10 dni dla tej samej wersji strategii. Nie jest to prognoza live ani niezależna walidacja; nie promuje strategii. Wilson CI opisowy, obserwacje mogą być zależne.")
        news=payload.get("global_news_v1") or {}
        st.markdown("#### NEWS INTELLIGENCE — oficjalne nagłówki")
        st.caption("Stan: "+str(news.get("status","NOT_STARTED"))+" | ostatnie pobranie UTC: "+str(news.get("news_read_utc","BRAK")))
        read=stamp(news.get("news_read_utc")); now=datetime.now(timezone.utc)
        fresh=read is not None and 0<=(now-read).total_seconds()<=1800 and news.get("status")=="FRESH_HEADLINES"
        if fresh and news.get("headlines"):st.dataframe(pd.DataFrame(news["headlines"]),hide_index=True,width="stretch")
        else:st.info("Brak aktualnych zweryfikowanych nagłówków lub zapis przekroczył 30 minut.")
        if news.get("reports"):st.dataframe(pd.DataFrame(news["reports"]),hide_index=True,width="stretch")
        st.caption("Klasyfikacja regułowa nagłówków, nie analiza pełnych artykułów ani przewidywanie kierunku. Raporty tylko z faktycznie wykonanych skanów, maksymalnie 63 zachowane.")

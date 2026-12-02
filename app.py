"""FOKU$ THE BEST TRADER — owner-only PAPER market research terminal."""
from __future__ import annotations
import hashlib
import json
import sqlite3
import os
import time
from datetime import datetime, timezone, timedelta
from dataclasses import replace as dataclass_replace
import streamlit as st
from trader.access import access_configured, password_matches
from trader.owner_auth import auth_mode, owner_email_configured, google_identity_matches, google_oidc_ready

st.set_page_config(page_title='FOKU$ THE BEST TRADER',page_icon='📈',layout='wide')

# Security gate BEFORE any market scan, API test or paid OpenAI request.
# Community Cloud Sharing can be public even if the user is the only editor.
def _owner_password():
    if os.getenv('APP_ACCESS_PASSWORD'):
        return os.environ['APP_ACCESS_PASSWORD']
    try:
        return str(st.secrets.get('APP_ACCESS_PASSWORD',''))
    except (FileNotFoundError,KeyError):
        return ''

# Two owner-only modes:
# - google: Streamlit-native OIDC; browser remembers identity for ~30 days.
# - password: existing session-only password flow as safe fallback.
def _early_secret(name: str, default: str = '') -> str:
    if os.getenv(name) is not None:
        return os.environ[name].strip()
    try:
        return str(st.secrets.get(name, default)).strip()
    except (FileNotFoundError, KeyError):
        return default

try:
    _mode = auth_mode(_early_secret('APP_AUTH_MODE', 'password'))
except ValueError:
    st.error('Nieprawidłowy APP_AUTH_MODE. Dostęp zablokowany; wybierz password albo google w Secrets.')
    st.stop()

_owner_authorized = False
if _mode == 'google':
    _required_email = _early_secret('OWNER_EMAIL').lower()
    if not owner_email_configured(_required_email):
        st.error('Tryb Google zablokowany: podaj OWNER_EMAIL w Streamlit Secrets.')
        st.stop()
    try:
        _auth_settings = st.secrets.get('auth', {})
    except (FileNotFoundError,KeyError):
        _auth_settings = {}
    if not google_oidc_ready(_auth_settings):
        st.error('Google OIDC wymaga kompletu danych [auth] w Streamlit Secrets. Bez nich dostęp jest zablokowany.')
        st.stop()
    try:
        _is_google_logged_in = bool(st.user.is_logged_in)
    except (AttributeError, RuntimeError):
        st.error('Google OIDC niedostępne. Skonfiguruj sekcję [auth] w Streamlit Secrets.')
        st.stop()
    if _is_google_logged_in:
        _owner_authorized = google_identity_matches(st.user, _required_email)
        if not _owner_authorized:
            st.error('To konto Google nie jest zweryfikowanym właścicielem tej aplikacji.')
            if st.button('Wyloguj nieautoryzowane konto'):
                st.logout()
            st.stop()
    else:
        st.title('🔐 FOKU$ THE BEST TRADER')
        st.info('Zaloguj się raz przez Google. Streamlit może zapamiętać sesję w tej przeglądarce do 30 dni.')
        if st.button('🔓 Wejdź przez Google', type='primary'):
            st.login()
        st.stop()
else:
    _owner_secret = _owner_password()
    _owner_digest = hashlib.sha256(_owner_secret.encode('utf-8')).hexdigest()
    _owner_authorized = bool(
        access_configured(_owner_secret) and
        st.session_state.get('_owner_access_digest') == _owner_digest
    )
    if not _owner_authorized:
        st.title('🔐 FOKU$ THE BEST TRADER — dostęp właściciela')
        if not access_configured(_owner_secret):
            st.error('Brak APP_ACCESS_PASSWORD. Ustaw własne hasło w Streamlit Secrets.')
        else:
            st.caption('Tryb hasła: działa w sesji przeglądarki. Aby logować się rzadziej, skonfiguruj bezpieczniejszy tryb Google w Secrets.')
            with st.form('owner_access_form'):
                candidate = st.text_input('Hasło właściciela',type='password')
                submitted = st.form_submit_button('🔓 Otwórz terminal')
            if submitted:
                if password_matches(candidate,_owner_secret):
                    st.session_state['_owner_access_digest'] = _owner_digest
                    st.session_state.pop('_owner_bad_attempts',None)
                    st.rerun()
                else:
                    fails = int(st.session_state.get('_owner_bad_attempts',0))+1
                    st.session_state['_owner_bad_attempts'] = fails
                    st.error('Niepoprawne hasło.' if fails < 5 else 'Niepoprawne hasło (wiele prób).')
        st.stop()

# CLOUD recovery: authorize first, then render the small read-only terminal.
# Do not import the large advanced dashboard until explicitly requested.
_cloud_ready=bool(_early_secret("FOKUS_SUPABASE_URL") and _early_secret("FOKUS_SUPABASE_SECRET_KEY"))
_cloud_setting=_early_secret("FOKUS_REMOTE_VIEW_ENABLED","auto").lower()
_force_lite=st.query_params.get("view")=="lite"
if _force_lite or (_cloud_ready and _cloud_setting in ("auto","true","1","yes","on")):
    _terminal_mode=st.sidebar.radio("Widok programu",("STABILNY — wykres i sygnały","PEŁNY — zaawansowane badania"),
                                      key="fokus_stable_view_20261202")
    if _terminal_mode=="STABILNY — wykres i sygnały":
        from trader.stable_terminal import render_stable_terminal
        render_stable_terminal(_early_secret)
        st.stop()

# Existing full dashboard (no changes to its trading/research rules).
import pandas as pd
import plotly.graph_objects as go
from trader.market import CapitalReadOnly, FeedError, evaluate_snapshot, PERIOD
from trader.strategy import indicators, backtest, Decision
from trader.strategies_pro import decide_any, ALL_STRATEGIES
from trader.strategies_pro import research_decide_any as research_guard_decide_any
from trader.ema50_wave import STRATEGY_NAME as WAVE_NAME
from trader.range_rejection import NAME as RANGE_NAME
from trader.auto_strategy import AUTO_MODE, evaluate_auto, vote_summary
from trader.strategy_progress import progress_for_votes
from trader.entry_frequency_audit import summarize_entry_frequency
from trader.obstacle_ab import obstacle_ab_frequencies
from trader.strategy_selector import market_context, PRIORITY, select_approved
from trader.signal_audit import audit_recent_closed_bars
from trader.legacy_v71_shadow import (evaluate_v71_shadow, LEGACY_V71_LABEL,
                                     SENSITIVITIES as LEGACY_V71_SENSITIVITIES)
from trader.mtf import TIMEFRAMES, LABELS, evaluate_timeframes, filter_mtf_decision, timeframe_refresh_needed
from trader.early_watch import evaluate_early_watch
# Cloud sometimes serves an older early_watch.py while app.py is on a newer
# revision. The annotation is visualization-only: do not crash the complete
# S&P 500 terminal when that optional symbol has not deployed yet.
from trader import early_watch as _early_watch_module

def annotate_watch_markers(fig, frame, *, last_bars=35, limit=8):
    render = getattr(_early_watch_module, "annotate_watch_markers", None)
    if not callable(render):
        return []  # Optional decoration unavailable; PAPER remains untouched.
    return render(fig, frame, last_bars=last_bars, limit=limit)

from trader.research import chronological_report, rolling_oos, replay, stats
from trader.mtf_replay import compare_mtf_on_m1_csv
from trader.cloud_research_export import research_csv_from_closed_m1
from trader.capital_history_backfill import backfill_before_archive
from trader.news_radar import fetch_headlines, fetch_bls_schedule, macro_blackout
from trader.storage import connect, archive, recent, recent_scan_decisions, audit_prior_paper_signals, paper_report, legacy_outcomes_count, archive_candles, load_candles
from trader.assistant import numeric_context, answer_ai
from trader.csv_data import read_ohlc_csv
from trader.runtime import current_feed_status, scan_delay_seconds
from trader.live_chart import quote_sample
from trader.live_chart_fragment import render_independent_live_chart
from trader.auto_news import refresh_news_state,calendar_is_current
from trader.news_context import official_news_context
from trader.paper_health import readiness_report, worker_age_seconds, worker_calendar_health
from trader.scan_monitor import scan_event, append_scan_log
from trader.chat_ui import append_message, renderable_history, preview_context
from trader.paper_lifecycle import (
    ensure_tables as ensure_paper_v3, queue_paper, progress_paper,
    active_position, recent_positions, recent_events)
from trader.paper_display import annotate_open_paper,annotate_paper_history
from trader.paper_sounds import new_paper_events,wav_notice,SOUND_EVENTS,alert_audio
from trader.browser_voice_player import render_voice_player
from trader.paper_reporting import daily_weekly,performance_by_policy
from trader.paper_audit import paper_labeled_export_table, paper_strategy_audit
from trader.paper_method_labels import (RESEARCH_DISPLAY_ORDER, display_choice,
    decision_attribution, method_attribution)
from trader.fokus_3f import NAME as THREEF_NAME
from trader.fokus_3f_ui import render_fokus_3f_research
from trader.paper_daily_risk import paper_daily_risk, DEFAULT_DAILY_STOP_PTS
from trader.paper_learning import strategy_scorecard
from trader.quant_master_ui import render_quant_master_research
from trader.forecast_audit import forecast_metrics
from trader.remote_checkpoint import RemoteCheckpoint,remote_view_db,RemoteError,dump_state
from trader.browser_paper_scan import run_browser_paper_scan
from trader.telegram_alerts import dispatch_alerts, record_stale_event
from trader.auth import (capital_credentials, active_credential, test_capital_login,
    test_openai_model, test_telegram_token, drop_capital_session_overrides,
    capital_credential_sources, capital_client_matches)
from trader.market_dna import analyze_market
from trader.research_setups import RESEARCH_STRATEGIES, evaluate_research
from trader.research_comparison import compare_research_methods
from trader.exit_grid import compare_same_entries
from trader.wave_ui import render_wave_reversal_research
from trader.wave_intelligence2_ui import render_wave_intelligence2
from trader.wave_fiveyear_ui import render_wave_fiveyear_report
from trader.wave_forward_ui import render_wave_forward_comparison
from trader.wave_ae_forward_ui import render_wave_ae_forward_status
from trader.research_readiness_ui import render_research_readiness
from trader.cloud_wave_ae_ui import render_cloud_wave_ae_replay
from trader.cloud_gap_ui import render_cloud_gap_audit
from trader.cloud_paper_terminal import render_cloud_terminal
from trader.periodic_archive_ui import render_periodic_archive_ui
from trader.cloud_scalp_5s_ui import render_cloud_scalp_5s
from trader.cloud_mode_safety import local_scan_permitted
from trader.feed_audit import inspect_labels,compare_clock_observations

# Drop pre-deploy market client/snapshot objects; their candle clock may be
# OPEN-labelled instead of the new internal CLOSE-labelled convention.
_CLOCK_SCHEMA='capital-open-to-close-2026-11-v1'
if st.session_state.get('_capital_clock_schema')!=_CLOCK_SCHEMA:
    for k in ('_capital_client','market_snap','mtf_snapshots','_mtf_due',
              'mtf_errors','initial_scan_attempted','source_override',
              'ai_context','_last_raw_time_audit','_scan_last_result'):
        st.session_state.pop(k,None)
    st.session_state['_capital_clock_schema']=_CLOCK_SCHEMA

st.markdown('''<style>
.stApp {background: #0c1020; color: #e7edf9;}
[data-testid="stMetric"] {background: #171f35; padding: 16px; border: 1px solid #2f3c5c; border-radius: 10px;}
.fokus {font-size: 2.4rem; font-weight: 850; color: #88d9ff; letter-spacing: .7px; text-shadow: 0 0 20px #09608077;}
div[data-testid="stVerticalBlock"] > div[data-testid="stVerticalBlockBorderWrapper"] {border-color:#273857;}
div[data-testid="stTabs"] button {font-weight:650; padding:13px 17px; border-radius:10px 10px 0 0;}
div[data-testid="stButton"] button[kind="primary"] {background:#1558aa;border:1px solid #56bcff;color:white;font-weight:750;border-radius:11px;}
section[data-testid="stSidebar"] {background:#0b162b;}
[data-testid="stMetricValue"] {color:#9fe3ff;}
div[data-testid="stAlert"] {border-radius:11px;}
.tag {background:#21304b;color:#c8defd;padding:5px 12px;border-radius:20px;font-weight:bold;}
</style>''',unsafe_allow_html=True)
st.markdown('<div class="fokus">⚡ FOKU$ THE BEST TRADER</div>',unsafe_allow_html=True)
st.markdown('<span class="tag">v0.3 MASTER RESEARCH</span> &nbsp; <span class="tag">PAPER / READ-ONLY</span> &nbsp; <span class="tag">BRAK AUTO TRADE</span>',unsafe_allow_html=True)
st.caption('Nowy program napisany od zera. Analiza świec, nie wizja AI i nie gwarancja zysku. Bez połączeń ze starym repozytorium.')


def secret(name,default=''):
    if os.getenv(name):return os.getenv(name).strip()
    try: return str(st.secrets.get(name,default)).strip()
    except (FileNotFoundError,KeyError):return default


def remote_paper_view_enabled():
    # Owner requested connected cloud PAPER monitoring. Remain read-only,
    # enable automatically only if BOTH private Streamlit server Secrets exist.
    # Explicit false in Secrets always wins.
    setting=secret('FOKUS_REMOTE_VIEW_ENABLED','auto').lower()
    if setting in ('false','0','no','off'):
        return False
    keys_ready=bool(secret('FOKUS_SUPABASE_URL') and secret('FOKUS_SUPABASE_SECRET_KEY'))
    return keys_ready and setting in ('auto','true','1','yes','on')


def paper_view_db():
    if remote_paper_view_enabled():
        # Uses only Streamlit SERVER Secrets, after owner login.
        # Remote database is read-only for the dashboard; worker is
        # the one authoritative writer. Never fallback to local silently.
        cached=st.session_state.get('_paper_remote_read_cache')
        now=time.monotonic()
        if cached is not None and now-cached["received"]<15:
            version,payload=cached["version"],cached["payload"]
        else:
            remote=RemoteCheckpoint(secret('FOKUS_SUPABASE_URL'),
                                    secret('FOKUS_SUPABASE_SECRET_KEY'))
            version,payload=remote.fetch()
            st.session_state['_paper_remote_read_cache']={
                "received":now,"version":version,"payload":payload}
        db=sqlite3.connect(':memory:')
        from trader.remote_checkpoint import restore_state
        restore_state(db,payload)
        st.session_state['_paper_remote_version']=version
        st.session_state['_paper_remote_meta']=payload.get('meta') or {}
        st.session_state['_paper_remote_auto_ai']=payload.get('auto_ai') or {}
        st.session_state['_paper_remote_candidates']=payload.get('candidate_feed') or []
        st.session_state['_paper_remote_vote_audit']=payload.get('last_vote_audit') or {}
        st.session_state['_paper_remote_news']=payload.get('news_radar') or {}
        st.session_state['_paper_remote_macro_watch']=payload.get('macro_watch') or {}
        st.session_state['_paper_remote_forecasts']=payload.get('forecast_research') or {}
        st.session_state['_paper_remote_learning']=payload.get('learning_report') or {}
        st.session_state['_paper_remote_shadow_report']=payload.get('shadow_learning_report') or {}
        st.session_state['_paper_remote_mtf_veto_report']=payload.get('mtf_veto_forward_report') or {}
        st.session_state['_paper_remote_wave_state']=payload.get('wave_shadow') or {}
        st.session_state['_paper_remote_wave_ae_state']=payload.get('wave_ae_forward') or {}
        st.session_state['_paper_remote_wave_ae_report']=payload.get('wave_ae_forward_report') or {}
        st.session_state['_paper_remote_wave_report']=payload.get('wave_shadow_report') or {}
        st.session_state['_paper_remote_candle_backfill']=payload.get('candle_backfill') or {}
        # Owner-side read-only audit from SAME signed remote checkpoint.
        st.session_state['_paper_remote_periodic_audit']={
            'periodic_audit_archive':payload.get('periodic_audit_archive'),
            'periodic_audit_report':payload.get('periodic_audit_report')}

        return db
    return connect()


def manual_ai_request(question, payload, effort=None):
    # Per-browser session cost limiter, NOT a global API expenditure cap.
    if len(str(question).strip()) > 800:
        return '⚠️ Pytanie przekracza limit 800 znaków. Skróć je. Zapytanie NIE zostało wysłane.'
    selected_effort=effort or st.session_state.get('ai_effort_choice','medium')
    if selected_effort not in ('medium','high'):
        return 'Niepoprawny wysiłek AI (dozwolone medium/high). Zapytanie NIE zostało wysłane.'
    try:
        limit=min(40,max(1,int(secret('OPENAI_MAX_CALLS_PER_SESSION','12'))))
    except ValueError:
        limit=12
    count=int(st.session_state.get('_paid_ai_requests',0))
    if count>=limit:
        return f'LIMIT: wykorzystano {count}/{limit} ręcznych zapytań AI w tej sesji. Żadne kolejne zapytanie nie zostało wysłane.'
    st.session_state['_paid_ai_requests']=count+1
    return answer_ai(openai_api_key,secret('OPENAI_MODEL','gpt-5.4'),question,
                     payload,effort=selected_effort)

with st.sidebar:
    st.header('⚙️ NOWE USTAWIENIA')
    if st.button('🔒 WYLOGUJ Z TERMINALU',width="stretch"):
        for key in ('_owner_access_digest','_api_session_overrides',
                    '_capital_client','_capital_test','market_snap',
                    'ai_context','source_override','initial_scan_attempted'):
            st.session_state.pop(key,None)
        if _mode == 'google':
            st.logout()
        else:
            st.rerun()
    instrument=st.text_input('Instrument / EPIC Capital.com',value=secret('CAPITAL_EPIC','US500'))
    allow_live = secret('CAPITAL_ALLOW_LIVE','false').lower() in ('true','1','yes','on')
    available_environments = ['DEMO','LIVE'] if allow_live else ['DEMO']
    preferred_env = secret('CAPITAL_ENV','DEMO').upper().strip()
    if preferred_env not in available_environments:
        preferred_env = 'DEMO'
    capital_env = st.radio('Środowisko API Capital.com', available_environments,
        index=available_environments.index(preferred_env),
        help='LIVE wyłącznie za zgodą właściciela poprzez CAPITAL_ALLOW_LIVE w Secrets; TYLKO odczyt.',
        horizontal=True)
    if not allow_live:
        st.caption('🔒 LIVE wyłączone. Odblokowanie: CAPITAL_ALLOW_LIVE = true w Secrets.')
    if st.session_state.get('_prev_capital_env', capital_env) != capital_env:
        for k in ('_capital_client','market_snap','ai_context','source_override',
                  'initial_scan_attempted','last_feed_error','epic_matches','_capital_test'):
            st.session_state.pop(k, None)
    st.session_state['_prev_capital_env'] = capital_env
    tf=st.selectbox('Interwał',['MINUTE','MINUTE_5','MINUTE_15','HOUR'],format_func=lambda x:{'MINUTE':'M1','MINUTE_5':'M5','MINUTE_15':'M15','HOUR':'H1'}[x])
    strategy=st.selectbox('Tryb analizy / strategia', RESEARCH_DISPLAY_ORDER,
        format_func=display_choice, index=0,
        help='AUTO PAPER: już jedna zaakceptowana strategia może wystarczyć po MTF. Konflikt LONG/SHORT = WAIT, podobnie jak brak świec, kalendarza, zbyt duży spread czy inne blokady. Wyłącznie symulacja.')
    st.caption('Kolejność 1–9 jest priorytetem BADAWCZYM w menu, nie dowodem '
               'skuteczności ani zmianą sposobu wyboru AUTO. Nowe metody z '
               'historii pięcioletniej są badane osobno.')
    if strategy==AUTO_MODE:
        st.caption('🧪 AUTO PAPER: 6 strategii, już 1 po MTF może wystarczyć. Konflikt LONG/SHORT = WAIT. Wszystkie blokady danych, ryzyka, zegara i kalendarza pozostają. Brak realnych zleceń.')
    elif strategy==THREEF_NAME:
        st.caption('🌊 3F = FALA / FILTR / FINAŁ. WYŁĄCZNIE BADANIE M15. '
                   'Nie należy do AUTO, nie tworzy PAPER i nie otwiera '
                   'zleceń. Raport historyczny i SHADOW w zakładce RAPORTY.')
    elif strategy==WAVE_NAME:
        st.caption('🔬 EMA50 WAVE: wariant porównawczy zasad starego bota, '
                   'bez kopiowania jego archiwum ani fałszywych wejść. '
                   'PAPER OPEN rysuje tylko niezależny worker, po przejściu '
                   'wszystkich blokad i ustawieniu trybu w GitHub Actions.')
    st.toggle('🧭 Potwierdzenie M1/M5/M15/H1 (veto)',value=True,key='mtf_enabled',
        help='Bot nie pokaże nowego LONG/SHORT gdy nie ma 4 zgodnych i świeżych odczytów.')
    st.toggle('👀 Wczesne LONG/SHORT na wykresie — OBSERWUJ (bez transakcji)',
              value=True,key='early_watch_enabled',
              help='Wskazania na zamkniętych M1. Puste kółka, nie strzałki PAPER. Nie otwierają transakcji ani nie omijają filtra MTF, BLS i workera.')
    st.caption('Każda strategia jest HIPOTEZĄ PAPER, nie potwierdzonym systemem zarobkowym.')
    max_spread=st.slider('Maksymalny spread (pkt)',.2,5.0,2.0,.1)
    # With the dedicated Northflank worker, Streamlit is a READ-ONLY
    # monitor by default. Its own Capital credentials are separate and
    # are NOT required to display Supabase data.
    cloud_read_only_mode=remote_paper_view_enabled()
    if cloud_read_only_mode:
        # The owner dashboard must NEVER reuse a browser-local broker scan
        # or failed HTTP 401, including after a previous local-mode session.
        # Supabase/CLOUD state is stored in independent keys and untouched.
        for key in ('last_feed_error','_scan_last_result',
                    '_capital_test','market_snap','source_override',
                    'initial_scan_attempted','_scan_log',
                    '_scan_attempt_count','last_scan_utc','_capital_client',
                    '_scheduled_scan','_live_quote','_live_quote_error'):
            st.session_state.pop(key,None)
        st.session_state['_cloud_read_only_initialized']=True
        st.session_state['auto_scan_active']=False
    st.toggle('🔄 AUTO-SKAN — tylko gdy aplikacja otwarta',
        value=(False if cloud_read_only_mode else
               _early_secret('AUTO_SCAN_DEFAULT','true').lower() in ('true','1','yes')),
        disabled=cloud_read_only_mode,key='auto_scan_active',
        help='Automatyczne lokalne skanowanie jest wyłączone gdy Supabase '
             'i Northflank obsługują PAPER w chmurze. Nie wymaga wpisywania '
             'Capital.com w przeglądarce.')
    if cloud_read_only_mode:
        st.caption('☁️ TRYB CLOUD: Northflank skanuje osobno. '
                   'AUTO-SKAN w przeglądarce jest wyłączony, by nie '
                   'tworzyć zbędnego HTTP 401 i dodatkowych sesji brokera.')
    st.selectbox(
        ('⚡ Odświeżanie LOKALNE (nie dotyczy CLOUD)'
         if cloud_read_only_mode else
         '⚡ Odświeżanie bieżącej ceny na wykresie'),
        options=(5,15,30,60,120,300),index=0,
        format_func=lambda secs: f'co {secs} sekund' if secs < 60
            else f'co {secs // 60} min',
        key='auto_scan_period',disabled=cloud_read_only_mode,
        help='Tylko lokalny, przeglądarkowy odczyt Capital /prices. '
             'W trybie CLOUD to Northflank pobiera notowania '
             'niezależnie od tego pola, a Streamlit odświeża '
             'odczyt z Supabase automatycznie co około 5 sekund.')
    st.toggle('📰 AUTO RADAR NEWS/MACRO (RSS co 15 min, BLS co 60 min)',
       value=_early_secret('FOKUS_AUTO_NEWS_ENABLED','true').lower() in ('true','1','yes','on'),
       key='auto_news_active',
       help='Oficjalne źródła FED/BLS/BEA. Nie wywołuje płatnego GPT. '
            'W aktywnej sesji Streamlit, niezależnie od osobnego workera.')
    if cloud_read_only_mode:
        st.caption('☁️ CLOUD: aktualny BID/ASK pochodzi WYŁĄCZNIE z '
                   'osobnego workera Northflank; Streamlit odpytuje '
                   'Supabase co około 5 s. Świece M15 aktualizują się '
                   'dopiero po zamknięciu interwału. Przełącznik lokalny '
                   'powyżej jest celowo wyłączony.')
    else:
        st.caption('⚡ Lokalna cena co '+
                   str(st.session_state['auto_scan_period'])+
                   ' s • skan świec M1 nie częściej niż co 60 s. '
                   'Nie jest to działanie serwera 24/7.')
    if st.session_state['auto_scan_period'] < 60:
        st.caption('⚠️ REST nie gwarantuje zmiany ceny co 5 s. Wykres pokazuje '
                   'bieżącą świecę /prices, ale nie wykorzystuje jej do sygnałów. '
                   'Licznik udanych odczytów pod wykresem pozwala odróżnić '
                   'brak aktualizacji od nieruchomej ceny brokera.')
    st.toggle('🔔 MÓW: OTWARCIE LONG / OTWARCIE SHORT / ZAMKNIĘCIE',
        value=False,key='paper_audio_enabled',
        help='Wymaga otwartej karty i interakcji z przeglądarką. Dźwięk dotyczy tylko nowych '
             'zdarzeń potwierdzonych w archiwum PAPER; przeglądarka może go zablokować. '
             'Nie oznacza rzeczywistych transakcji.')
    st.radio('🎙️ Rodzaj komunikatów',('Głos ElevenLabs (nagrania MP3)','Tony'),
        horizontal=True,key='paper_audio_mode',
        help='Własne krótkie pliki MP3 z assets/voices w repozytorium. '
             'Bez dodatkowych zapytań do ElevenLabs; brakujący klip zastępuje ton.')
    sound_preview={
        'Otwarcie LONG':('PAPER_OPEN','LONG'),
        'Otwarcie SHORT':('PAPER_OPEN','SHORT'),
        'Zamknij — głos ogólny':('PAPER_CLOSE_TP',None),
        'Stop loss / Zamknij':('PAPER_CLOSE_SL',None),
        'Zamknięcie po czasie':('PAPER_TIMEOUT',None),
        'Przesunięcie SL':('PAPER_TRAIL_SL',None),
        'Wydłużenie TP':('PAPER_EXTEND_TP',None),
    }
    test_choice=st.selectbox('🎧 Sprawdź nagranie',tuple(sound_preview),key='paper_sound_preview')
    # Browser autoplay is often blocked even after Streamlit widget clicks:
    # use an embedded, direct click on the audio element for the preview.
    # The preview is always accessible, even without a new PAPER trade.
    sound_kind,sound_side=sound_preview[test_choice]
    audio,mime,used=alert_audio(sound_kind,sound_side,
        voice_enabled=st.session_state.get('paper_audio_mode')=='Głos ElevenLabs (nagrania MP3)')
    st.caption('🎧 TEST GŁOSU — kliknij ▶ ODTWÓRZ GŁOS w ramce poniżej. '
               'Tryb: '+('nagranie MP3' if used=='VOICE' else 'ton zastępczy')+
               '. To tylko test głośnika, bez transakcji PAPER.')
    render_voice_player(audio,mime,kind=sound_kind,side=sound_side)
    st.caption('Alerty automatyczne wymagają WŁĄCZONEGO przełącznika MÓW '
               'oraz NOWEGO potwierdzonego PAPER_OPEN lub PAPER_CLOSE. '
               'Gdy bot czeka WAIT, nie wymyślam głosu LONG/SHORT.')
    st.caption('AUTO-SKAN nie wykonuje zleceń. Płatne AI jest ręczne w CZAT AI; osobny worker może opcjonalnie uruchamiać limitowane komentarze GPT po włączeniu w GitHub.')
    st.markdown('---')
    # Northflank keeps broker credentials on the worker. The owner CLOUD
    # dashboard never needs an extra browser-side Capital login.
    if cloud_read_only_mode:
        st.success('☁️ POŁĄCZENIE CLOUD — klucze Capital.com są zapisane '
                   'oddzielnie na workerze Northflank. Nie wpisuj loginu, '
                   'hasła ani API ponownie w Streamlit.')
        st.caption('Dane i wyniki oglądasz przez Supabase w TERMINALU, '
                   'RAPORTACH i archiwum CLOUD. Dodatkowe logowanie '
                   'z przeglądarki byłoby drugą, zbędną sesją.')
    else:
        with st.expander('🔑 KLUCZE API — TESTY / ZMIANY', expanded=False):
            st.caption('Puste pola korzystają z Secrets. Dane wpisane tymczasowo w sesji MAJĄ PIERWSZEŃSTWO przed Secrets. Samo istnienie kluczy NIE potwierdza poprawnego logowania.')
            with st.form('fokus_credentials_login', clear_on_submit=True):
                entered_key=st.text_input('Capital.com: API Key',type='password')
                entered_login=st.text_input('Capital.com: Login / e-mail')
                entered_password=st.text_input('Capital.com: Hasło API (nie hasło strony)',type='password')
                entered_openai=st.text_input('OpenAI: API Key',type='password')
                entered_telegram=st.text_input('Telegram: Bot Token',type='password')
                entered_chat_id=st.text_input('Telegram: Chat ID (opcjonalny)')
                save_session=st.form_submit_button('🔐 ZAPISZ W SESJI',width="stretch")
                check_capital=st.form_submit_button('🧪 ZAPISZ I TESTUJ CAPITAL.COM',width="stretch")
            if save_session or check_capital:
                mapping={'CAPITAL_API_KEY':entered_key,'CAPITAL_IDENTIFIER':entered_login,
                         'CAPITAL_PASSWORD':entered_password,'OPENAI_API_KEY':entered_openai,
                         'TELEGRAM_BOT_TOKEN':entered_telegram,'TELEGRAM_CHAT_ID':entered_chat_id}
                changes={k:v.strip() for k,v in mapping.items() if v and v.strip()}
                overrides=dict(st.session_state.get('_api_session_overrides',{}))
                overrides.update(changes)
                st.session_state['_api_session_overrides']=overrides
                for k in ('_capital_client','market_snap','ai_context','source_override',
                          'initial_scan_attempted','last_feed_error','epic_matches'):
                    st.session_state.pop(k,None)
                if save_session:
                    st.session_state.pop('_capital_test', None)
                    st.success('Zapisano tymczasowo w tej sesji — NIE na dysku ani w GitHubie.')
            overrides=st.session_state.get('_api_session_overrides',{})
            cap_api_key,cap_identifier,cap_password=capital_credentials(secret,overrides)
            openai_api_key=active_credential('OPENAI_API_KEY',secret,overrides)
            telegram_token=active_credential('TELEGRAM_BOT_TOKEN',secret,overrides)
            has_cap=bool(cap_api_key and cap_identifier and cap_password)
            st.caption('Capital.com: '+('pola wypełnione (NIE POTWIERDZA logowania)' if has_cap else 'brak wymaganych pól')
                +' | OpenAI: '+('jest klucz' if openai_api_key else 'brak klucza')
                +' | Telegram: '+('jest token' if telegram_token else 'brak tokenu'))
            if check_capital:
                try:
                    client=test_capital_login(cap_api_key,cap_identifier,cap_password,capital_env)
                    st.session_state['_capital_client']=client
                    st.session_state['_capital_test']={'env':capital_env,'ok':True,
                        'message':f'✅ Capital.com {capital_env}: logowanie HTTP 200, otrzymano CST i X-SECURITY-TOKEN.'}
                except (FeedError,RuntimeError) as ex:
                    st.session_state['_capital_test']={'env':capital_env,'ok':False,
                        'message':'❌ '+str(ex)}
                except Exception as ex:
                    st.session_state['_capital_test']={'env':capital_env,'ok':False,
                        'message':'❌ Test Capital.com: '+type(ex).__name__}
            if st.session_state.get('_capital_test',{}).get('env')==capital_env:
                result=st.session_state['_capital_test']
                if result['ok']:
                    st.success(result['message'])
                else:
                    st.error(result['message'])
            if st.button('🧪 TEST OPENAI — DOSTĘP DO MODELU (bez generowania)',width="stretch"):
                ok,msg=test_openai_model(openai_api_key,secret('OPENAI_MODEL','gpt-5.4'))
                (st.success if ok else st.error)(msg)
            if st.button('🧪 TEST TELEGRAM — TOKEN (bez wysyłania)',width="stretch"):
                ok,msg=test_telegram_token(telegram_token)
                (st.success if ok else st.error)(msg)
            if st.button('🗑️ USUŃ TYMCZASOWE DANE SESJI',width="stretch"):
                for key in ('_api_session_overrides','_capital_client','_capital_test',
                            'market_snap','ai_context','source_override',
                            'initial_scan_attempted','last_feed_error','epic_matches'):
                    st.session_state.pop(key,None)
                st.rerun()
            st.info('Na stałe: Streamlit Cloud → My apps → Settings → Secrets. Ta aplikacja nie ma uprawnień do zmiany Secrets.')
            st.caption('Formularz dostępny dopiero po autoryzacji właściciela. Zalecane ograniczenie dostępu również w ustawieniach Sharing Streamlit Cloud.')
        # This bypasses stale temporary overrides and authenticates from Secrets
        # without asking the owner to type or reveal any credentials.
        if st.button('🧪 TESTUJ ZAPISANE SECRETS (BEZ WPISYWANIA)',
                     width="stretch",disabled=cloud_read_only_mode,
                     help='W CLOUD tylko Northflank loguje się do Capital.com. '
                          'Test w przeglądarce może tworzyć drugą sesję.'):
            existing=st.session_state.get('_api_session_overrides',{})
            st.session_state['_api_session_overrides']=drop_capital_session_overrides(existing)
            for key in ('_capital_client','_capital_test','market_snap','ai_context',
                        'source_override','initial_scan_attempted','last_feed_error','epic_matches'):
                st.session_state.pop(key,None)
            saved_api,saved_login,saved_password=capital_credentials(secret,{})
            try:
                client=test_capital_login(saved_api,saved_login,saved_password,capital_env)
                st.session_state['_capital_client']=client
                st.session_state['_capital_test']={'env':capital_env,'ok':True,
                    'message':'✅ HTTP 200: Capital.com zaakceptował zapisane Secrets. Nie wpisuj danych ponownie.'}
            except (FeedError,RuntimeError) as ex:
                st.session_state['_capital_test']={'env':capital_env,'ok':False,
                    'message':'❌ Sekrety obecne, ale uwierzytelnienie nieudane: '+str(ex)[:220]}
            except Exception as ex:
                st.session_state['_capital_test']={'env':capital_env,'ok':False,
                    'message':'❌ Test Secrets: '+type(ex).__name__}
    overrides=st.session_state.get('_api_session_overrides',{})
    cap_api_key,cap_identifier,cap_password=capital_credentials(secret,overrides)
    openai_api_key=active_credential('OPENAI_API_KEY',secret,overrides)
    has_cap=bool(cap_api_key and cap_identifier and cap_password)
    sources=capital_credential_sources(secret,overrides)
    if not cloud_read_only_mode:
        st.caption('Źródło danych Capital.com (bez wartości): '+
            ' | '.join(name.replace('CAPITAL_','')+'='+where for name,where in sources.items()))
        if (st.session_state.get('_capital_client') is not None and
                not capital_client_matches(st.session_state.get('_capital_client'),
                                           cap_api_key,cap_identifier,cap_password,capital_env)):
            # Reboot or changed Secrets/temporary overrides must not reuse a stale API session.
            for key in ('_capital_client','market_snap','ai_context','source_override',
                        'initial_scan_attempted','last_feed_error','epic_matches'):
                st.session_state.pop(key,None)
        if has_cap:
            tested=st.session_state.get('_capital_test',{})
            if tested.get('env')==capital_env and tested.get('ok'):
                st.success('✅ Capital.com: logowanie POTWIERDZONE (HTTP 200).')
            elif tested.get('env')==capital_env and tested.get('ok') is False:
                st.error(tested.get('message','❌ Capital.com: błąd logowania.'))
            else:
                st.info('🔐 Dane Capital.com są dostępne, ale jeszcze NIEPOTWIERDZONE. '
                        'Kliknij „TESTUJ ZAPISANE SECRETS”, bez wpisywania hasła.')
            if st.button(f'🔎 SPRAWDŹ EPIC NA KONCIE {capital_env}',width="stretch"):
                try:
                    if not capital_client_matches(st.session_state.get('_capital_client'),
                            cap_api_key,cap_identifier,cap_password,capital_env):
                        st.session_state['_capital_client']=CapitalReadOnly(
                            cap_api_key,cap_identifier,cap_password,environment=capital_env)
                    st.session_state['epic_matches']=st.session_state['_capital_client'].search_markets(instrument)
                    if not st.session_state['epic_matches']:
                        st.warning('Nie znaleziono tego symbolu. Spróbuj hasła S&P lub SP500.')
                except FeedError as ex:
                    st.error(str(ex))
            if st.session_state.get('epic_matches'):
                st.caption('Wyniki z Capital.com — wpisz poprawny EPIC w polu wyżej.')
                st.dataframe(st.session_state['epic_matches'],hide_index=True,width="stretch")
        else:
            st.warning('⚠️ Brak API Capital.com. Możesz analizować własny CSV.')
    else:
        st.caption('🔒 Logowanie Capital.com w panelu wyłączone; '
                   'worker Northflank ma oddzielne trwałe zmienne środowiskowe.')
    st.caption(f"🧠 AI: {st.session_state.get('_paid_ai_requests',0)} ręcznych zapytań w sesji. Opcjonalne automatyczne analizy workera są rozliczane i limitowane osobno.")
    st.info('Streamlit Cloud nie gwarantuje skanera działającego 24/7. Do tego potrzebny osobny worker na stale działającym hoście.')

market_tab,chat_tab,dna_tab,mtf_tab,strategies_tab,lab_tab,news_tab,reports_tab,archive_tab,settings_tab=st.tabs([
    '📊 TERMINAL','🤖 CZAT AI','🧬 MARKET DNA','🧭 M1–H1','🎯 STRATEGIE',
    '🧪 LABORATORIUM','📰 NEWS / MAKRO','📈 RAPORTY',
    '📚 ARCHIWUM','⚙️ STATUS / API'])

@st.fragment(run_every="5s")
def auto_scan_heartbeat():
    """A page-open-only timer: fast quotes, slow CLOSED-candle strategy scans."""
    if not st.session_state.get('auto_scan_active',False):
        return
    interval=scan_delay_seconds(st.session_state.get('auto_scan_period',5))
    tick=time.monotonic()
    previous=st.session_state.get('_last_auto_pulse')
    if previous is None:
        st.session_state['_last_auto_pulse']=tick
        st.session_state.setdefault('_last_full_ohlc_pulse',tick)
        return
    # Fragment wakes at 5s intervals; never overlap a paid manual GPT call.
    if tick-previous >= interval-1:
        if st.session_state.get('_ai_busy',False):
            return
        st.session_state['_last_auto_pulse']=tick
        # Only a new CLOSED minute justifies a full app rerun. The live chart
        # has its OWN 5-second fragment, avoiding large all-tab rerenders.
        last_full=st.session_state.get('_last_full_ohlc_pulse',tick)
        if tick-last_full >= max(60,interval)-1:
            st.session_state['_last_full_ohlc_pulse']=tick
            st.session_state['_scheduled_scan']=True
            st.rerun(scope='app')

auto_scan_heartbeat()

# Independent, bounded source refresh even if the NEWS tab is not selected.
# Never contact all five feeds on every 5-second candle redraw.
if st.session_state.get('auto_news_active',False) and has_cap:
    refresh_news_state(st.session_state,
        fetch_news=lambda:fetch_headlines(timeout=2),
        fetch_calendar=lambda:fetch_bls_schedule(timeout=4))

def read_csv(file):
    return read_ohlc_csv(file)

with market_tab:
    if remote_paper_view_enabled():
        with st.expander('☁️ PAPER W CHMURZE — URUCHOM SKAN BEZ GITHUB I CRON',expanded=True):
            st.caption('Twój wykres działa niezależnie. Tu uruchamiasz RZECZYWISTY '
                       'skan silnika PAPER DEMO, zapisujący checkpoint do Supabase. '
                       'Bez brokerowych zleceń. Brak kalendarza BLS nadal blokuje nowe pozycje.')
            def owner_cloud_scan():
                if not has_cap or capital_env!='DEMO':
                    raise ValueError('Brak danych Capital.com DEMO — nie uruchamiam PAPER.')
                outcome=run_browser_paper_scan(
                    cloud_url=secret('FOKUS_SUPABASE_URL'),
                    cloud_key=secret('FOKUS_SUPABASE_SECRET_KEY'),
                    api_key=cap_api_key,identifier=cap_identifier,password=cap_password,
                    environment=capital_env,epic=instrument,
                    clock_secret=secret('FOKUS_CANDLE_TIME_CONFIRMED',''),
                    max_spread=max_spread)
                st.session_state.pop('_paper_remote_read_cache',None)
                st.session_state['_last_browser_worker_result']=outcome
                return outcome
            # A competing browser writer can collide with the one
            # authoritative 24/7 Northflank worker. Explicit opt-in
            # is required for owners who intentionally switch workers.
            allow_browser_paper=secret('FOKUS_ALLOW_BROWSER_PAPER_SCAN','false').lower() in (
                'true','1','yes','on')
            if not allow_browser_paper:
                st.session_state['_owner_browser_paper_auto']=False
                st.info('☁️ Działa osobny worker Northflank. '
                        'Skan PAPER w przeglądarce jest domyślnie '
                        'WYŁĄCZONY, aby uniknąć dwóch procesów '
                        'zapisujących ten sam checkpoint Supabase. '
                        'Nie wpisuj tutaj ponownie loginu Capital.com.')
            manual=st.button('▶ URUCHOM SKAN PAPER TERAZ (DEMO)',key='owner_one_cloud_scan',
                             width="stretch",disabled=(
                                 not allow_browser_paper or not has_cap
                                 or capital_env!='DEMO'))
            if manual:
                try:
                    with st.spinner('Pobieram M1/M5/M15/H1, sprawdzam BLS i zapisuję Supabase...'):
                        owner_cloud_scan()
                except (RemoteError,FeedError,ValueError,RuntimeError,OSError,TypeError) as exc:
                    st.session_state['_last_browser_worker_error']=type(exc).__name__+': '+str(exc)[:150]
            st.toggle('🔄 AUTO PAPER CO OK. MINUTĘ — tylko przy otwartej karcie',
                      key='_owner_browser_paper_auto',value=False,
                      disabled=(not allow_browser_paper or not has_cap or capital_env!='DEMO'),
                      help='Nie działa po zamknięciu karty, uśpieniu PC ani wstrzymaniu Streamlit Cloud. '
                           'Przed włączeniem wyłącz inny worker zapisujący to samo Supabase.')
            @st.fragment(run_every="65s")
            def owner_cloud_auto_pulse():
                if not st.session_state.get('_owner_browser_paper_auto',False):
                    return
                tick=time.monotonic()
                if tick-st.session_state.get('_owner_browser_paper_last',0)<58:
                    return
                st.session_state['_owner_browser_paper_last']=tick
                try:
                    result=owner_cloud_scan()
                    # A real BLS block must not be hidden by a fresh checkpoint.
                    if 'MACRO_CALENDAR_UNAVAILABLE' in result['result']:
                        st.session_state['_owner_browser_paper_auto']=False
                        st.warning('AUTO wstrzymane: oficjalny kalendarz BLS niedostępny. '
                                   'Nie odblokowuję bramki.')
                    elif result['saved']:
                        st.caption('☁️ AUTO PAPER: zapisano skan w Supabase. '
                                   'Decyzje pozostają tylko na zamkniętych świecach.')
                except (RemoteError,FeedError,ValueError,RuntimeError,OSError,TypeError) as exc:
                    st.session_state['_owner_browser_paper_auto']=False
                    st.session_state['_last_browser_worker_error']=type(exc).__name__
                    st.error('AUTO PAPER zatrzymane: '+type(exc).__name__+
                             '. Sprawdź dane DEMO, Supabase i kalendarz.')
            owner_cloud_auto_pulse()
            cloud_error=st.session_state.get('_last_browser_worker_error')
            if cloud_error:
                st.error('Ostatni skan PANELU: '+str(cloud_error)[:180])
            last=st.session_state.get('_last_browser_worker_result')
            if last:
                if last.get('saved'):
                    st.success('✅ Skan PAPER zapisany w Supabase — to NIE oznacza sygnału LONG.')
                else:
                    st.info('Niedawny skan innego workera już istnieje — nie uruchomiłem drugiego.')
                summary=str(last.get('result',''))
                st.code(summary[:950],language=None)
                if not last.get('clock_verified'):
                    st.warning('Potwierdzenie czasu świec nie jest dostępne. '
                               'PAPER zbiera dane, ale nowe wejścia są zablokowane.')
                if last.get('saved') and not last.get('entry_gates_open'):
                    st.warning('Skan przeszedł, lecz bramki mogą nadal blokować '
                               'nowe pozycje. Szczegóły w GATES powyżej.')
            st.caption('⚠️ Ten tryb działa tylko w otwartej sesji przeglądarki. '
                       'Nie zastępuje całodobowego hostingu. Dwa niezależne '
                       'workery nie powinny pracować jednocześnie.')
    col1,col2=st.columns([1,2])
    with col1:
        csv=st.file_uploader('Opcjonalnie własne dane OHLC CSV (wyłącznie do nauki / replay)',type=['csv'])
        cloud_owner_display=remote_paper_view_enabled()
        load=st.button('🔄 SKANUJ ŚWIECE (TYLKO LOKALNIE)',type='primary',
                       width="stretch",disabled=cloud_owner_display,
                       help='W CLOUD skaner Northflank pracuje sam. '
                            'Ręczny lokalny skan powodował HTTP 401.')
        if cloud_owner_display:
            st.caption('☁️ CLOUD: Northflank skanuje osobno, a Streamlit '
                       'czyta Supabase. Lokalny skan i logowanie Capital.com '
                       'są zablokowane, żeby nie tworzyć HTTP 401.')
        else:
            st.caption('LOKALNIE: odczyt BID/OFFER w wybranym interwale '
                       'i skan M1 nie częściej niż co 60 s. '
                       'To nie jest worker działający 24/7.')
        if st.session_state.get('auto_scan_active'):
            st.success(f"🟢 LIVE CENA: co {st.session_state.get('auto_scan_period',5)} s • "
                       "świece/strategie: co najmniej 60 s • tylko otwarta strona")
            st.caption('🧠 Ostatnia analiza zamkniętych świec (UTC): '+
                str(st.session_state.get('last_scan_utc','JESZCZE BRAK'))+
                ' | 📰 RSS: '+str(st.session_state.get('_news_read_utc','JESZCZE BRAK'))+
                ' | BLS: '+('AKTUALNY' if calendar_is_current(st.session_state)
                           else 'NIEPOTWIERDZONY'))
        else:
            st.info('⚪ TRYB RĘCZNY — nowe świece wymagają ponownego skanowania.')
    with col2:
        if remote_paper_view_enabled():
            st.info('☁️ Terminal CLOUD działa niezależnie od tego panelu '
                    'sterowania. Wykres pełnej szerokości znajduje się PONIŻEJ. '
                    'Lokalne logowanie Capital.com jest wyłączone.')
        else:
            st.markdown('#### 🎯 FOKU$ MARKET TERMINAL')
            st.caption('Świece MID • EMA9/21/50 • SL/TP PAPER • potwierdzenie '
                       '4 interwałów • analiza bez zleceń')
            st.info('Dane wykresu i silnika są wspólne. GPT czyta dane '
                    'liczbowe, a nie obraz wykresu.')
    # The older layout drew the complete CLOUD chart INSIDE col2 (2/3 of
    # available content width). With sidebar, table and y-axis it became
    # unreadable. Render it outside both columns: FULL page width. This
    # is UI only, not an additional broker login or second PAPER worker.
    if remote_paper_view_enabled():
        render_cloud_scalp_5s(secret)
        render_cloud_terminal(secret,tf)
    auto_scan = bool(not remote_paper_view_enabled() and has_cap and csv is None and not st.session_state.get('initial_scan_attempted') and st.session_state.get('market_snap') is None)
    if auto_scan:
        st.session_state['initial_scan_attempted'] = True
        st.info(f'🔄 Pierwsza próba pobrania świec z Capital.com {capital_env}...')
    scheduled_scan = bool(st.session_state.pop('_scheduled_scan',False)
        and st.session_state.get('auto_scan_active',False) and has_cap and csv is None)
    actual_scan_this_rerun=local_scan_permitted(
        cloud_mode=remote_paper_view_enabled(),manual=load,
        initial=auto_scan,scheduled=scheduled_scan)
    # Quote snapshots and provisional OHLC now refresh in a dedicated
    # lightweight fragment. No full-app rerun is requested every 5 seconds.
    if actual_scan_this_rerun:
        scan_trigger='MANUAL' if load else ('STARTUP' if auto_scan else 'AUTO')
        scan_requested=datetime.now(timezone.utc)
        previous_snap=st.session_state.get('market_snap')
        if previous_snap is not None and (
            previous_snap.epic != instrument or previous_snap.resolution != tf
            or previous_snap.source not in (
                'Capital.com '+capital_env+' REST',
                'CSV NAUKA (NIE LIVE)' if csv is not None else 'Capital.com '+capital_env+' REST')
        ):
            previous_snap=None
        st.session_state['last_scan_utc']=scan_requested.isoformat()
        st.session_state['_last_full_ohlc_pulse']=time.monotonic()
        st.session_state['_scan_attempt_count']=int(st.session_state.get('_scan_attempt_count',0))+1
        try:
            st.session_state.pop('last_feed_error', None)
            if csv is not None:
                raw=read_csv(csv)
                st.session_state['market_snap']=evaluate_snapshot(raw,instrument,tf,max_spread=max_spread,source='CSV NAUKA (NIE LIVE)')
                st.session_state['source_override']='CSV NAUKA (NIE LIVE)'
            elif has_cap:
                if not capital_client_matches(st.session_state.get('_capital_client'),
                        cap_api_key,cap_identifier,cap_password,capital_env):
                    st.session_state['_capital_client']=CapitalReadOnly(
                        cap_api_key,cap_identifier,cap_password,environment=capital_env)
                st.session_state['market_snap']=st.session_state['_capital_client'].candles(
                    instrument,tf,count=350,max_spread=max_spread)
                st.session_state['_capital_test']={'env':capital_env,'ok':True,
                    'message':'✅ Capital.com: uwierzytelnienie potwierdzone przez /prices.'}
                st.session_state['source_override']=f'Capital.com {capital_env} REST'
                if st.session_state.get('mtf_enabled',False):
                    import time as _clock
                    client=st.session_state['_capital_client']
                    cache_key=(instrument,capital_env)
                    if st.session_state.get('_mtf_cache_key')!=cache_key:
                        st.session_state['mtf_snapshots']={}
                        st.session_state['_mtf_due']={}
                        st.session_state['mtf_errors']={}
                    st.session_state['_mtf_cache_key']=cache_key
                    snapshots=dict(st.session_state.get('mtf_snapshots',{}))
                    due=dict(st.session_state.get('_mtf_due',{}))
                    errors=dict(st.session_state.get('mtf_errors',{}))
                    stamp=_clock.monotonic()
                    for horizon in TIMEFRAMES:
                        if horizon==tf:
                            snapshots[horizon]=st.session_state['market_snap']
                            due[horizon]=stamp
                            errors.pop(horizon,None)
                            continue
                        seconds=PERIOD[horizon]
                        if timeframe_refresh_needed(
                                snapshots.get(horizon),horizon,
                                elapsed=stamp-due[horizon] if horizon in due else float('inf'),
                                anchor_closed=st.session_state['market_snap'].confirmed_utc):
                            # Remember both successes AND failed API attempts.
                            # Missing TF must remain a hard WAIT, not a retry storm.
                            due[horizon]=stamp
                            try:
                                obtained_htf=client.candles(instrument,horizon,
                                    count=350,max_spread=max_spread)
                                if not obtained_htf.good:
                                    snapshots.pop(horizon,None)
                                    errors[horizon]=str(obtained_htf.reason)[:180]
                                else:
                                    snapshots[horizon]=obtained_htf
                                    errors.pop(horizon,None)
                            except (FeedError,ValueError) as ex:
                                snapshots.pop(horizon,None)
                                errors[horizon]=str(ex)[:180]
                    st.session_state['mtf_snapshots']=snapshots
                    st.session_state['_mtf_due']=due
                    st.session_state['mtf_errors']=errors
            else:
                st.error('Brak Capital.com API lub CSV. NIE generuję sztucznych cen.')
            obtained=st.session_state.get('market_snap')
            market_status='UNKNOWN'
            if obtained is not None and has_cap and csv is None:
                try:
                    quote=st.session_state['_capital_client'].market_quote(instrument)
                    market_status=quote.status
                    st.session_state['_live_quote']=quote
                    st.session_state['_live_quote_error']=None
                    st.session_state['_live_samples']=quote_sample(
                        st.session_state.get('_live_samples'),quote,tf)
                except (FeedError,ValueError) as ex:
                    market_status='UNKNOWN (status API niedostępny)'
                    st.session_state['_live_quote']=None
                    st.session_state['_live_quote_error']=str(ex)[:160]
            st.session_state['_market_status']=market_status
            # Save each CLOSED Capital series without mixing EPIC, source or TF.
            try:
                history_db=connect()
                candidates=(st.session_state.get('mtf_snapshots',{})
                    if st.session_state.get('mtf_enabled',False) and csv is None
                    else {tf:st.session_state.get('market_snap')})
                saved=0
                for saved_tf,saved_snap in candidates.items():
                    if (saved_snap is not None and saved_snap.good
                            and saved_snap.epic==instrument):
                        saved+=archive_candles(history_db,saved_snap.frame,
                            instrument,saved_snap.source,saved_tf)
                st.session_state['_last_candles_saved']=saved
                st.session_state.pop('_history_write_error',None)
            except (OSError,sqlite3.Error,ValueError) as ex:
                st.session_state['_history_write_error']=type(ex).__name__
            record=scan_event(scan_trigger,previous_snap,obtained,
                              market_status=market_status,requested_utc=scan_requested)
            st.session_state['_scan_log']=append_scan_log(st.session_state.get('_scan_log'),record)
            st.session_state['_scan_last_result']=record
        except (FeedError,ValueError) as ex:
            record=scan_event(scan_trigger,previous_snap,None,
                error=f'{type(ex).__name__}: {str(ex)}',requested_utc=scan_requested)
            st.session_state['_scan_log']=append_scan_log(st.session_state.get('_scan_log'),record)
            st.session_state['_scan_last_result']=record
            if previous_snap is not None:
                st.session_state['market_snap']=dataclass_replace(previous_snap,
                    good=False,reason='POPRZEDNI ODCZYT / NIEAKTUALNE: '+str(ex)[:160])
                st.warning('Pokazuję ostatni wykres, ale dane NIE są aktualne. '
                           'Nowe sygnały i wejścia PAPER są zablokowane.')
            else:
                st.session_state.pop('market_snap', None)
            st.session_state.pop('ai_context', None)
            st.session_state['last_feed_error'] = str(ex)
            if 'HTTP 401' in str(ex):
                st.session_state['_capital_test']={'env':capital_env,'ok':False,
                    'message':'❌ HTTP 401: Capital.com odrzucił autoryzację. To NIE jest zamknięty rynek (CLOSED). Użyj testu Secrets.'}
            st.error('❌ Nie udało się pobrać poprawnych świec: '+str(ex))
        except Exception as ex:
            record=scan_event(scan_trigger,previous_snap,None,
                error=f'Błąd aplikacji: {type(ex).__name__}',requested_utc=scan_requested)
            st.session_state['_scan_log']=append_scan_log(st.session_state.get('_scan_log'),record)
            st.session_state['_scan_last_result']=record
            if previous_snap is not None:
                st.session_state['market_snap']=dataclass_replace(previous_snap,
                    good=False,reason='POPRZEDNI ODCZYT / BŁĄD APLIKACJI')
                st.warning('Pozostawiono ostatni wykres — dane NIE są aktualne, '
                           'nowe sygnały są zablokowane.')
            else:
                st.session_state.pop('market_snap', None)
            st.session_state.pop('ai_context', None)
            st.session_state['last_feed_error'] = f'Błąd aplikacji: {type(ex).__name__}'
            st.error('❌ Błąd pobierania danych: '+type(ex).__name__)
    elif st.session_state.get('last_feed_error'):
        st.error('❌ Ostatnia próba skanowania: '+st.session_state['last_feed_error'])
    snap=st.session_state.get('market_snap')
    src=st.session_state.get('source_override','BRAK')
    if st.session_state.get('last_scan_utc'):
        st.caption("Ostatnia próba odczytu (UTC): "+st.session_state['last_scan_utc'])
    last_record=st.session_state.get('_scan_last_result')
    if last_record:
        if last_record['api_result'] in ('OK','PARTIAL_DATA'):
            status_description='NOWA ŚWIECA' if last_record['new_candle'] else 'BRAK NOWEJ ŚWIECY'
            if last_record['bar_result']=='STALE_OR_BLOCKED':
                status_description='DANE NIEAKTUALNE / BLOKADA SYGNAŁÓW'
            elif last_record['bar_result']=='DATA_QUARANTINED':
                status_description='ODRZUCONO WADLIWĄ ŚWIECĘ / WAIT'
            st.info(f"🛰️ SKAN #{st.session_state.get('_scan_attempt_count',0)} | "
                f"wyzwalacz: {last_record['trigger']} | "
                f"dane: {'CZĘŚCIOWO WADLIWE' if last_record['api_result']=='PARTIAL_DATA' else 'OK'} | "
                f"wynik: {status_description} | rynek: {last_record['market_status']}")
            if last_record['market_status']=='CLOSED':
                st.warning('Capital.com zgłasza CLOSED: prawdopodobnie przerwa lub zamknięty instrument. Skaner może działać poprawnie, ale nie ma nowych zamkniętych świec. Pozostaje WAIT.')
            elif last_record['bar_result']=='STALE_OR_BLOCKED':
                st.warning('Odczyt nie spełnia wymagań świeżości. Bez sygnału LONG/SHORT.')
            elif last_record['bar_result']=='DATA_QUARANTINED':
                st.warning('API odpowiedziało, ale zawierało wadliwe rekordy BID/ASK lub OHLC. '
                           'Wykres z poprawnych świec pozostaje widoczny; nowe sygnały zablokowane.')
        else:
            st.error('🛰️ SKAN: nieudany odczyt lub błędne dane; '
                     'to nie musi być problem komunikacji. Sprawdź dziennik prób.')
    if actual_scan_this_rerun and last_record and (
            last_record.get('bar_result')=='STALE_OR_BLOCKED'
            or last_record.get('api_result')=='ERROR'):
        # DATA_STALE is a THROTTLED system notification, not a trade signal.
        if capital_env=='DEMO' and secret('PAPER_TELEGRAM_ALERTS_ENABLED','false').lower() in ('true','1','yes'):
            try:
                system_db=connect()
                record_stale_event(system_db,'Capital.com DEMO REST',
                    instrument,tf,last_record.get('error') or last_record.get('bar_result','DATA_STALE'))
                dispatch_alerts(system_db,active_credential('TELEGRAM_BOT_TOKEN',secret,overrides),
                    active_credential('TELEGRAM_CHAT_ID',secret,overrides),enabled=True)
            except (OSError,sqlite3.Error,ValueError,TypeError):
                st.warning('DATA_STALE: nie udało się zapisać/obsłużyć alertu Telegram.')
    with st.expander('🛠️ DIAGNOSTYKA AUTO-SKAN — HISTORIA PRÓB'):
        st.caption('To historia TYLKO tej sesji przeglądarki. Każdy wpis oznacza faktyczną próbę, nie automatyczną deklarację. Nie zapisuję haseł ani kluczy.')
        st.metric('Próby pobrania w tej sesji',st.session_state.get('_scan_attempt_count',0))
        if st.session_state.get('_scan_log'):
            st.dataframe(pd.DataFrame(st.session_state['_scan_log'][::-1]),hide_index=True,
                width="stretch")
        else:
            st.info('Brak prób skanowania w tej sesji.')
    if snap is not None:
        if snap.epic!=instrument or snap.resolution!=tf:
            st.warning('Zmieniono instrument lub interwał: wykonaj NOWY SKAN przed decyzją.')
        if not snap.good:
            st.error('🔴 BLOKADA DANYCH — NIE MA NOWEGO WEJŚCIA PAPER. '
                     'Capital.com nie dostarczył pełnego, zweryfikowanego '
                     'zestawu zamkniętych świec.')
            st.warning('⚠️ WYKRES ARCHIWALNY / WAIT: '+str(snap.reason)[:550]+
                       ' Nie używaj tych danych do nowej decyzji.')
            if snap.frame is not None and len(snap.frame)>=2:
                # Untrusted historic bars are visual context ONLY.
                # A live quote preview may still be valid even when 240
                # historic bid/ask candles failed quarantine. Never run
                # strategy, PAPER, cached arrow or trend from this branch.
                st.caption('📉 DIAGNOSTYKA WYKRESU: historia OHLC CZĘŚCIOWO '
                           'WADLIWA. Poniższa świeca LIVE może się aktualizować, '
                           'ale NIE JEST zatwierdzonym wejściem PAPER.')
                history_fig=go.Figure()
                history_fig.add_trace(go.Candlestick(x=snap.frame.index,
                    open=snap.frame.Open,high=snap.frame.High,
                    low=snap.frame.Low,close=snap.frame.Close,
                    name='ODRZUCONE DANE • tylko podgląd poprawnych rekordów'))
                history_fig.update_layout(
                    height=500,xaxis_rangeslider_visible=False,
                    template='plotly_dark',paper_bgcolor='#111a2d',
                    plot_bgcolor='#111a2d')
                if '_capital_client' not in st.session_state and has_cap and csv is None:
                    st.session_state['_capital_client']=CapitalReadOnly(
                        cap_api_key,cap_identifier,cap_password,
                        environment=capital_env)
                render_independent_live_chart(history_fig,snap.frame,
                    instrument,tf,capital_env,src,
                    st.session_state.get('auto_scan_active',False)
                    and has_cap and csv is None,
                    st.session_state.get('auto_scan_period',5),
                    visible_bars=min(30,len(snap.frame)),auto_zoom=True)
            with st.expander('🧪 SZCZEGÓŁY BŁĘDU DANYCH I WORKERA',expanded=True):
                st.write('Instrument:',snap.epic,'| Interwał:',snap.resolution,
                         '| Źródło:',snap.source)
                st.write('Powód odmowy danych:',snap.reason)
                st.caption('Podgląd pięciosekundowy MID może się ruszać, '
                           'nawet gdy zamknięte OHLC są wadliwe. To nie jest '
                           'dowód, że można bezpiecznie otwierać PAPER.')
                st.caption('Potwierdzenie zegara świec workera jest osobne '
                           'od udanej sesji Capital.com.')
                meta=st.session_state.get('_paper_remote_meta') or {}
                repair=st.session_state.get('_paper_remote_candle_backfill') or {}
                if meta.get('candle_backfill_enabled'):
                    st.caption(
                        '🧩 BACKFILL ARCHIWUM (tryb ograniczony): '
                        +str(repair.get('status','BRAK WYNIKU'))
                        +' | TF: '+str(repair.get('timeframe','BRAK'))
                        +' | wysłane rekordy (nie potwierdza INSERT): '
                        +str(repair.get('submitted_rows',0))
                        +' | ostatnia próba UTC: '
                        +str(repair.get('last_attempt_utc','BRAK')))
                else:
                    st.caption('🧩 BACKFILL ARCHIWUM: WYŁĄCZONY — '
                               'wymaga świadomej aktywacji na workerze, '
                               'nie wpływa na AUTO/PAPER.')

                if remote_paper_view_enabled():
                    if meta:
                        st.write('Ostatni skan zdalnego workera:',
                                 meta.get('last_scan_utc','BRAK'))
                        st.write('Raport:',meta.get('last_scan_summary','BRAK'))
                        st.write('Strategia workera:',meta.get('strategy','BRAK'))
                    else:
                        st.error('Brak odczytanego checkpointu workera w tej '
                                 'sesji. Nie twierdzę, że worker działa.')
                else:
                    st.info('Remote PAPER View wyłączone. GitHub Worker działa '
                            'osobno od wykresu i sesji Streamlit.')
        else:
            st.select_slider('🔎 Powiększenie wykresu — liczba ostatnich świec',
                options=[20,30,45,60,90,120,180,240,350],value=30,
                key='chart_window_size')
            st.toggle('📐 Automatycznie dopasuj skalę ceny do widocznych świec',
                value=True,key='chart_price_autoscale')
            c1,c2,c3,c4=st.columns(4)
            c1.metric('ŹRÓDŁO',src)
            c2.metric('OSTATNIA ZAMKNIĘTA',snap.confirmed_utc.strftime('%H:%M:%S UTC') if snap.confirmed_utc else 'BRAK')
            current_ready,current_reason,current_age=current_feed_status(snap,src)
            c3.metric('WIEK DANYCH (teraz)',f'{current_age:.0f} s' if current_age is not None else 'BRAK')
            signal_banner=st.empty()
            c4.metric('SPREAD zamkniętej świecy',f'{snap.spread:.2f} pkt')
            st.caption('⚡ Bieżąca cena, BID/ASK i diagnostyka odczytów '
                       'aktualizują się POD WYKRESEM co wybrane 5–300 s, '
                       'bez przerywania czatu i analizy.')
            if snap.quote_spread is not None:
                st.caption(f'Spread najnowszej świecy (może być niezamknięta): {snap.quote_spread:.2f} pkt. Do logiki strategii używany jest spread świecy zamkniętej.')
            df=indicators(snap.frame) if len(snap.frame)>=14 else snap.frame
            fig=go.Figure()
            fig.add_trace(go.Candlestick(x=df.index,yaxis='y',open=df.Open,high=df.High,low=df.Low,close=df.Close,name='Świece (MID)'))
            for col,color in [('EMA9','#e8c44f'),('EMA21','#6aa8ff'),('EMA50','#da77f2')]:
                if col in df:fig.add_trace(go.Scatter(x=df.index,y=df[col],name=col,line={'color':color,'width':1.4}))
            dna = analyze_market(snap.frame) if len(snap.frame)>=70 else None
            if dna is not None:
                if dna.swing_high is not None:
                    fig.add_hline(y=dna.swing_high,line_color='#b68eff',line_dash='dot',
                        opacity=.55,annotation_text='Potwierdzony swing HIGH')
                if dna.swing_low is not None:
                    fig.add_hline(y=dna.swing_low,line_color='#7fbf98',line_dash='dot',
                        opacity=.55,annotation_text='Potwierdzony swing LOW')
            # LIVE /prices OHLC is rendered separately by the independent
            # five-second fragment. Base chart contains only CLOSED bars.
            fig.update_layout(height=570,xaxis_rangeslider_visible=False,template='plotly_dark',
                              paper_bgcolor='#111a2d',plot_bgcolor='#111a2d',legend_orientation='h',
                              margin={'l':15,'r':15,'t':30,'b':10})
            st.caption('⬆️ Zielona strzałka = bot otworzył PAPER LONG; '
                       '⬇️ czerwona = PAPER SHORT; 🟩 kwadrat = bot zamknął PAPER. '
                       'NIE pokazuję strzałek historycznych formacji. '
                       'Bez zatwierdzonej pozycji PAPER nie ma strzałki.')
            st.caption('Wykres ze świec MID, nie cena wykonalna BID/ASK. Najnowsza świeca API została wykluczona z oceny strategii.')
            if current_ready:
                st.success('✅ FEED AKTUALNY: '+current_reason)
            else:
                st.warning('🟡 WAIT / DANE: '+current_reason)
            market_status=st.session_state.get('_market_status','UNKNOWN')
            status_ready=(src.startswith('Capital.com ') and market_status=='TRADEABLE')
            if current_ready and not status_ready:
                st.warning(f'🟡 WAIT / STATUS BROKERA: {market_status}. Bez potwierdzenia TRADEABLE brak nowych sygnałów.')
            ready=current_ready and status_ready
            if st.session_state.get('early_watch_enabled',True) and tf=='MINUTE' and ready:
                # WATCH is a separate read-only heuristic, never a trade arrow.
                bias=evaluate_early_watch(snap.frame)
                watch_points=annotate_watch_markers(fig,snap.frame,last_bars=35,limit=8)
                if bias.side in ('LONG','SHORT'):
                    st.info('👀 **OBSERWUJ '+bias.side+'** — '+bias.reason+
                            ' Wynik heurystyki: '+str(bias.score)+
                            '/6. To NIE jest wejście PAPER. '
                            'Nie uwzględnia pełnego MTF, BLS ani RR.')
                else:
                    st.caption('👀 Wczesny kierunek: '+bias.reason)
                st.caption('◯ Kółko turkusowe = obserwacja LONG, pomarańczowe = SHORT. '
                           'Tylko potwierdzone ZAMKNIĘTE świece. Kółka to nie '
                           'strzałki wejścia; PAPER pozostaje oddzielną symulacją.')
            remote_health=st.session_state.get('_paper_remote_meta') or {}
            remote_is_on=remote_paper_view_enabled()
            worker_calendar=(worker_calendar_health(remote_health)
                if remote_is_on else None)
            local_calendar_ok=calendar_is_current(st.session_state)
            tf_views,_=evaluate_timeframes(st.session_state.get('mtf_snapshots',{}),
                                          asof=snap.confirmed_utc)
            health=readiness_report(
                clock_verified=(remote_health.get('clock_confirmed_open',False)
                    if remote_is_on else
                    secret('FOKUS_CANDLE_TIME_CONFIRMED','').strip().lower()=='open'),
                data_ready=current_ready,
                market_status=market_status,
                mtf_ready=all(v.ready for v in tf_views),
                calendar_current=(worker_calendar['ok'] if remote_is_on
                                  else local_calendar_ok),
                calendar_scope='worker' if remote_is_on else 'local',
                calendar_reason=(worker_calendar['reason']
                                 if worker_calendar else None),
                remote_view=remote_is_on,
                worker_age=worker_age_seconds(remote_health),
                last_worker_summary=remote_health.get('last_scan_summary',''),
                ui_strategy=strategy,
                worker_strategy=remote_health.get('strategy',''))
            with st.expander('🩺 DLACZEGO BOT NIE OTWIERA PAPER? — PEŁNA LISTA BLOKAD',
                             expanded=True):
                if health['ready_to_consider_setup']:
                    st.success('✅ Brak wykrytych blokad technicznych. '
                        'To nie oznacza, że na ostatniej świecy był setup.')
                else:
                    st.error('🔴 Wykryto '+str(len(health['blockers']))+
                        ' blokad lub błędów technicznych. Żadnych wymuszonych wejść.')
                    for obstacle in health['blockers'][:10]:
                        st.write('• '+obstacle)
                st.dataframe(pd.DataFrame(health['checks']),
                    hide_index=True,width="stretch")
                if remote_is_on:
                    worker_summary=str(remote_health.get('last_scan_summary') or '')
                    if ' / NO_FEED / ' in worker_summary:
                        st.error('🔍 PRZYCZYNA: ostatni skan workera NIE pobrał świec M1 '
                                 '(NO_FEED), dlatego nie doszedł do kontroli BLS. '
                                 'To nie oznacza, że BLS jest błędny.')
                        st.code(worker_summary[:350],language=None)
                        if 'HTTP 429' in worker_summary:
                            st.warning('HTTP 429: limit zapytań Capital.com. '
                                       'Wyłącz inne równoległe skanery i sprawdź ponownie '
                                       'po ustaniu limitu. Nie zmieniaj zegara ani bramek.')
                        elif 'HTTP 401' in worker_summary or 'HTTP 403' in worker_summary:
                            st.warning('HTTP 401/403: osobna sesja workera nie zalogowała '
                                       'się prawidłowo do Capital.com DEMO. '
                                       'Sprawdź źródło zapisanych Secrets i status '
                                       'logowania w panelu.')
                        elif 'HTTP 404' in worker_summary:
                            st.warning('HTTP 404: sprawdź EPIC instrumentu używany '
                                       'przez workera. Nie zmieniaj go na ślepo.')
                        else:
                            st.info('Pełny komunikat z workera jest wyżej. '
                                    'Bez konkretnego błędu M1 nie da się wskazać '
                                    'przyczyny połączenia z brokerem.')
                    elif ' / DATA_STALE / ' in worker_summary:
                        st.warning('Ostatni worker miał nieaktualne dane świec. '
                                   'Nie doszedł do kontroli BLS.')
                    elif ' / MARKET_CLOSED / ' in worker_summary:
                        st.info('Ostatni worker widział zamknięty rynek. '
                                'Nie oceniał wówczas kalendarza BLS.')
                st.caption('ℹ️ Zegar/worker: ostatni zapis Supabase; '
                           'MTF/rynek: bieżąca sesja Streamlit. '
                           'Kalendarz: w trybie REMOTE z ostatniego zapisu workera, '
                           'w trybie LOCAL z tej przeglądarki. '
                           'To DWA niezależne systemy, nie jeden test.')
                if remote_is_on and worker_calendar:
                    if worker_calendar['source'] in ('BLS_VERIFIED_SNAPSHOT_NOT_LIVE','BLS_VERIFIED_MANUAL_NOT_LIVE'):
                        st.warning('🗓️ Ostatni worker PAPER: kalendarz ze zweryfikowanej '
                            'kopii, NIE LIVE. Wygasa UTC: '+
                            str(worker_calendar.get('expires') or 'BRAK')+
                            '. Po wygaśnięciu nowe PAPER nie przejdzie tej bramki.')
                        try:
                            expire=datetime.fromisoformat(str(worker_calendar.get('expires') or ''))
                            if expire.tzinfo is not None and timedelta(0) < expire-datetime.now(timezone.utc) <= timedelta(hours=48):
                                st.error('🕒 KALENDARZ BLS: mniej niż 48 godzin do wygaśnięcia. Zweryfikuj oficjalny harmonogram i odśwież kopię przed terminem.')
                        except ValueError:
                            st.error('Nieprawidłowa data ważności BLS. Nie używaj tej kopii.')
                    elif worker_calendar['source']=='BLS_OFFICIAL_LIVE':
                        st.info('🗓️ Ostatni worker PAPER: oficjalny kalendarz BLS, '
                                'pobrany podczas ostatniego skanu.')
                    if not local_calendar_ok:
                        st.info('ℹ️ Ta przeglądarka nie ma aktualnego kalendarza BLS. '
                            'Nie blokuje to osobnego workera PAPER, który sam '
                            'sprawdza źródło przed każdym skanem. '
                            'Lokalna analiza nadal ma WAIT bez kalendarza.')
                if not all(v.ready for v in tf_views):
                    st.markdown('#### 🧭 Dlaczego MTF jest niekompletne?')
                    mtf_errors=st.session_state.get('mtf_errors',{})
                    mtf_rows=[]
                    for v in tf_views:
                        label=LABELS.get(v.timeframe,v.timeframe)
                        error=mtf_errors.get(v.timeframe)
                        mtf_rows.append({
                            'Interwał':label,
                            'Status':'✅ OK' if v.ready else '🔴 BRAK',
                            'Trend':v.trend,
                            'Ostatnia zamknięta UTC':str(v.candle_utc or 'BRAK'),
                            'Przyczyna':str(error or v.reason),
                        })
                    st.dataframe(pd.DataFrame(mtf_rows),
                        hide_index=True,width="stretch")
                    st.caption('Brak danych na stronie nie oznacza automatycznie, '
                        'że ostatni zdalny skan workera miał błąd MTF.')
                    if st.button('🔄 POBIERZ PONOWNIE BRAKUJĄCE MTF (TYLKO DANE)',
                                 key='retry_missing_mtf',
                                 disabled=not has_cap or not st.session_state.get('mtf_enabled',False)):
                        last_retry=st.session_state.get('_manual_mtf_retry_monotonic',0)
                        retry_time=time.monotonic()
                        if retry_time-last_retry<30:
                            st.info('Próba MTF jest limitowana do jednej co 30 s (ochrona API).')
                        elif st.session_state.get('_capital_client') is None:
                            st.error('Brak sesji Capital.com — najpierw SKANUJ ŚWIECE.')
                        else:
                            st.session_state['_manual_mtf_retry_monotonic']=retry_time
                            client=st.session_state['_capital_client']
                            snapshots=dict(st.session_state.get('mtf_snapshots',{}))
                            errors=dict(st.session_state.get('mtf_errors',{}))
                            due=dict(st.session_state.get('_mtf_due',{}))
                            for missing in (v for v in tf_views if not v.ready):
                                horizon=missing.timeframe
                                try:
                                    snapshots[horizon]=(snap if horizon==tf else
                                        client.candles(instrument,horizon,count=350,
                                                       max_spread=max_spread))
                                    errors.pop(horizon,None)
                                    due[horizon]=retry_time
                                except (FeedError,ValueError,TypeError) as exc:
                                    snapshots.pop(horizon,None)
                                    errors[horizon]=str(exc)[:200]
                            st.session_state['mtf_snapshots']=snapshots
                            st.session_state['mtf_errors']=errors
                            st.session_state['_mtf_due']=due
                            st.rerun()
                    st.caption('Odnawianie danych nie obchodzi MTF. Brak interwału nadal daje WAIT.')
                if health.get('historical_worker_flags'):
                    st.info('📜 Ostatni zarejestrowany skan workera (HISTORYCZNY): '+
                        ', '.join(health['historical_worker_flags'])+
                        '. Nie doliczam go drugi raz do bieżących blokad.')
                if health['worker_strategy_note']:
                    st.warning(health['worker_strategy_note'])
                st.caption(health['note'])
                if remote_is_on and not remote_health:
                    st.caption('Brak odczytanego checkpointu PAPER w tej sesji. '
                               'Upewnij się, że FOKUS_REMOTE_VIEW_ENABLED=true i '
                               'Supabase jest skonfigurowane.')
            if src.startswith('CSV'):
                st.warning('CSV: wyłącznie symulacja edukacyjna. Nie ma sygnału do egzekucji live.')
            if snap.frame is not None and len(snap.frame)>=70:
                if strategy==AUTO_MODE:
                    decision,auto_audit=evaluate_auto(
                        snap.frame,snap.spread,st.session_state.get('mtf_snapshots',{}),
                        asof=snap.confirmed_utc,use_mtf=True)
                    st.caption('🧪 AUTO analizuje 6 strategii. Eksperyment PAPER: już jeden zatwierdzony sygnał może wystarczyć, ale konflikt LONG/SHORT = WAIT i wszystkie bramki muszą przejść. To nie miara skuteczności.')
                    counts=vote_summary(auto_audit)
                    st.info(f"🗳️ GŁOSY (po MTF / surowe): **{counts['label']}** | "
                            f"LONG {counts['long']} | SHORT {counts['short']} | "
                            f"Odrzucone przez MTF {counts['vetoed']} | "
                            f"Konflikt kierunków: {'TAK' if counts['conflict'] else 'NIE'}")
                    st.caption('Licznik 1/2 oznacza: jeden sygnał przeszedł MTF z dwóch wykrytych przed MTF. To NIE skuteczność ani prawdopodobieństwo.')
                    local_blackout,_=macro_blackout(
                        st.session_state.get('_macro_calendar',[]))
                    local_blockers=([] if (ready and
                        st.session_state.get('mtf_enabled',False) and
                        calendar_is_current(st.session_state) and
                        not local_blackout and
                        secret('FOKUS_CANDLE_TIME_CONFIRMED','').lower()=='open')
                        else ['Lokalne dane/MTF/BLS/zegar niepotwierdzone'])
                    progress=progress_for_votes(snap.frame,auto_audit,local_blockers)
                    st.markdown('#### 🔎 PRZESŁANKI 0/3 → 3/3 — KTÓRA STRATEGIA?')
                    st.caption('1/3 kontekst, 2/3 następny warunek, 3/3 pełny setup '
                        '+ MTF + bramki. To NIE procent skuteczności ani zlecenie. '
                        'Wynik LOCAL; decyzję workera sprawdzaj osobno w RAPORTY.')
                    if progress:
                        rows=[{'Strategia':p['strategy'],
                               'Przesłanki':p['progress'],
                               'Kierunek':p['side'],
                               'Warunek 1':p['criteria'][0]['name']+
                                   (' ✅' if p['criteria'][0]['ok'] else ' ❌'),
                               'Warunek 2':p['criteria'][1]['name']+
                                   (' ✅' if p['criteria'][1]['ok'] else ' ❌'),
                               'Warunek 3':('✅ Setup + MTF + bramki'
                                   if p['criteria'][2]['ok'] else '❌ Niepotwierdzone'),
                               'Dlaczego czeka':p['reason']} for p in progress]
                        st.dataframe(pd.DataFrame(rows),hide_index=True,
                                     width="stretch")
                        top=max(progress,key=lambda p:p['stage'])
                        if top['stage']>0:
                            st.info('👀 Najbliższy układ: **'+top['strategy']+' '
                                +top['progress']+'** | '+top['side']+
                                '. Obserwacja, NIE wejście PAPER.')
                        else:
                            st.info('Brak nawet przesłanki 1/3 na ostatniej M1.')
                    st.markdown('#### 🧪 DWA NOWE UKŁADY — 0/3–3/3 (BADANIE, NIE AUTO)')
                    research_bars=[]
                    for name in RESEARCH_STRATEGIES:
                        candidate,stage=evaluate_research(snap.frame,name,spread=snap.spread)
                        research_bars.append({
                            'Hipoteza':name,'Przesłanki':str(stage['stage'])+'/3',
                            'Kierunek':stage['side'],
                            'Potwierdzenie formacji':'TAK (TYLKO BADANIE)'
                                 if candidate.action in ('LONG','SHORT') else 'NIE',
                            'Dlaczego':candidate.reason})
                    st.dataframe(pd.DataFrame(research_bars),hide_index=True,
                                 width="stretch")
                    st.caption('Nawet 3/3 nie upoważnia do otwarcia PAPER: '
                               'te hipotezy NIE są głosami sześciu AUTO. '
                               'NY OPEN TRAP dotyczy godzin otwarcia Nowego Jorku.')
                    with st.sidebar:
                        st.markdown('### 🗳️ GŁOSOWANIE AUTO — M1')
                        st.metric('Po MTF / przed MTF',counts['label'])
                        st.caption(f"LONG {counts['long']} | SHORT {counts['short']} | "
                                   f"MTF veto: {counts['vetoed']}. "
                                   'Tylko zamknięta świeca; brak zleceń LIVE.')
                    raw_candidates=[r for r in auto_audit if r.get('Setup OHLC') in ('LONG','SHORT')]
                    if raw_candidates:
                        st.markdown('#### 🔎 RADAR KANDYDATÓW (PRZED WERYFIKACJĄ MTF)')
                        st.caption('To wykryte układy 6 strategii, NIE otwarte pozycje. '
                                   'Po filtrach MTF mogą być odrzucone; nie liczę ich do skuteczności.')
                        st.dataframe(pd.DataFrame(raw_candidates),hide_index=True,width="stretch")
                    else:
                        st.info('🔎 Radar sześciu strategii: brak surowego LONG/SHORT '
                                'na tej zamkniętej świecy — nie generuję fikcyjnego typu.')
                    with st.expander('📊 AUTO — WSZYSTKIE 6 STRATEGII I BLOKADY'):
                        st.dataframe(pd.DataFrame(auto_audit),hide_index=True,width="stretch")
                    shadow=decide_any(snap.frame,WAVE_NAME,spread=snap.spread)
                    mtf_shadow,_=filter_mtf_decision(
                        shadow,st.session_state.get('mtf_snapshots',{}),
                        asof=snap.confirmed_utc)
                    st.markdown('#### 🔬 EMA50 WAVE — PORÓWNANIE ZE STARYM BOTEM')
                    st.caption('Siódmy, niezależny podgląd porównawczy; '
                               'nie liczy się do sześciu strategii AUTO, '
                               'nie tworzy zlecenia i nie rysuje strzałki.')
                    st.info(f'Surowy: {shadow.action} | Po MTF: {mtf_shadow.action} '
                            f'| Powód: {mtf_shadow.reason}')
                    range_study=decide_any(snap.frame,RANGE_NAME,spread=snap.spread)
                    st.markdown('#### 🔬 RANGE REJECTION — NOWA METODA BADAWCZA')
                    st.info('SHADOW (nie wchodzi do AUTO): '+range_study.action+
                        ' | '+range_study.reason+
                        ' Żadne z tych wskazań nie tworzy pozycji PAPER.')
                else:
                    if strategy==THREEF_NAME:
                        # Research-only selector. Never pass a candidate
                        # LONG/SHORT from 3F into PAPER queue_paper.
                        decision=Decision(
                            'WAIT',THREEF_NAME,
                            'FOKU$ 3F jest tylko w RESEARCH / SHADOW M15. '
                            'Odczytaj jego niezależne LONG/SHORT i wyniki '
                            'w RAPORTY. ZERO nowych pozycji PAPER.')
                    else:
                        decision=decide_any(snap.frame,strategy,spread=snap.spread)
                    if ready and st.session_state.get('mtf_enabled',False):
                        decision,_mtf_rows=filter_mtf_decision(
                            decision,st.session_state.get('mtf_snapshots',{}),
                            asof=snap.confirmed_utc)
                if ready:
                    if not calendar_is_current(st.session_state):
                        decision=dataclass_replace(decision,action='WAIT',entry=None,
                           stop=None,target=None,rr=None,
                           reason='Brak aktualnego kalendarza BLS. WAIT do weryfikacji źródła.')
                    else:
                        blackout,note=macro_blackout(st.session_state.get('_macro_calendar',[]))
                        if blackout:
                            decision=dataclass_replace(decision,action='WAIT',entry=None,
                                stop=None,target=None,rr=None,reason=note)
                if not ready: decision.action='WAIT';decision.reason='Brak zweryfikowanego, świeżego feedu LIVE/DEMO — tylko analiza historyczna'
                selected_label=decision_attribution(strategy,decision)
                banner=f"{decision.action} | {selected_label} | {decision.reason}"
                if decision.action=='LONG':
                    signal_banner.success('🟢 BIEŻĄCA OCENA PAPER: '+banner)
                elif decision.action=='SHORT':
                    signal_banner.error('🔴 BIEŻĄCA OCENA PAPER: '+banner)
                else:
                    signal_banner.warning('🟡 BIEŻĄCA OCENA: '+banner)
                st.markdown(f'### {"🟢" if decision.action=="LONG" else "🔴" if decision.action=="SHORT" else "🟡"} {decision.action} — {selected_label}')
                if decision.action in ('LONG','SHORT'):
                    st.caption('To KANDYDAT z analizy świec, a nie potwierdzony PAPER OPEN. '
                               'Nazwa metody pochodzi z bieżącej zatwierdzonej decyzji.')
                st.write(f'**Powód:** {decision.reason} | **Trend:** {decision.bias} | **ATR:** {decision.atr:.2f}' if decision.atr is not None else f'**Powód:** {decision.reason} | **Trend:** {decision.bias} | **ATR:** BRAK')
                if dna is not None:
                    st.info(f'🧬 MARKET DNA (kontekst badawczy): {dna.structure} / {dna.regime} / {dna.event}. To NIE zmienia aktualnej decyzji strategii.')
                if decision.action!='WAIT':
                    m1,m2,m3,m4=st.columns(4)
                    m1.metric('Wejście (orientacyjne)',f'{decision.entry:.2f}')
                    m2.metric('Stop (symulacja)',f'{decision.stop:.2f}')
                    m3.metric('Cel (symulacja)',f'{decision.target:.2f}')
                    m4.metric('RR szac. netto',f'{decision.rr:.2f}')
                    st.caption('To kandydat SETUP. Linie zarezerwowane są dla pozycji, która naprawdę przeszła w OPEN w silniku PAPER v3.')
                current_paper=None
                try:
                    db_v3=paper_view_db()
                    ensure_paper_v3(db_v3)
                    if remote_paper_view_enabled():
                        st.caption('☁️ PAPER REMOTE VIEW: pozycje z trwałego checkpointu workera. '
                                   'Ten terminal nie zapisuje nowych pozycji PAPER.')
                        meta=st.session_state.get('_paper_remote_meta') or {}
                        stamp=meta.get('last_scan_utc')
                        try:
                            worker_age=(datetime.now(timezone.utc)-
                                datetime.fromisoformat(stamp)).total_seconds() if stamp else None
                        except (ValueError,TypeError):
                            worker_age=None
                        if worker_age is None:
                            st.error('🔴 WORKER GH: brak potwierdzonego skanu w bazie.')
                        elif worker_age>15*60:
                            st.error(f'🔴 WORKER GH NIEAKTUALNY — ostatni skan {worker_age/60:.0f} min temu. '
                                     'Samo odświeżanie wykresu NIE otworzy pozycji PAPER!')
                        else:
                            st.success(f'🟢 WORKER GH: zapis {worker_age/60:.1f} min temu.')
                        st.caption('🤖 Strategia workera: '+
                            str(meta.get('strategy','BRAK DANYCH / starszy checkpoint')))
                        if meta.get('last_scan_summary'):
                            st.caption('Ostatni wynik workera (bez sekretów): '+
                                str(meta['last_scan_summary'])[:350])
                    if (not remote_paper_view_enabled() and actual_scan_this_rerun
                            and snap.good and src=='Capital.com DEMO REST'):
                        # Process all available broker TFs so switching M1/M5/H1
                        # cannot silently strand an older OPEN position.
                        available={tf:snap}
                        if st.session_state.get('mtf_enabled',False):
                            available.update({k:v for k,v in
                                st.session_state.get('mtf_snapshots',{}).items()
                                if v is not None and v.epic==instrument and
                                v.source==src and v.good})
                        changes=[]
                        for scan_tf,scan_snap in available.items():
                            changes.extend(progress_paper(db_v3,scan_snap.frame,
                                instrument,src,scan_tf,max_holding=20))
                        candle_clock_confirmed=secret(
                            'FOKUS_CANDLE_TIME_CONFIRMED','').strip().lower()=='open'
                        if ready and decision.action in ('LONG','SHORT') and not candle_clock_confirmed:
                            st.warning('🕒 PAPER: nowy setup zablokowany. Czas świecy API wygląda na OPEN, ale wymaga potwierdzenia. Nie ustawiaj close.')
                        if ready and decision.action in ('LONG','SHORT') and candle_clock_confirmed:
                            paper_id=queue_paper(db_v3,instrument,src,tf,decision,
                                snap.confirmed_utc,snap.spread,slippage=.25,
                                market_status=market_status)
                            if paper_id:
                                st.caption(f'🧪 Nowy PENDING PAPER v3: {paper_id[:10]} — wejście dopiero na OPEN kolejnej zamkniętej świecy.')
                        if changes:
                            st.caption('PAPER v3: '+', '.join(changes))
                        if secret('PAPER_TELEGRAM_ALERTS_ENABLED','false').lower() in ('true','1','yes'):
                            token=active_credential('TELEGRAM_BOT_TOKEN',secret,overrides)
                            chat_id=active_credential('TELEGRAM_CHAT_ID',secret,overrides)
                            alert_result=dispatch_alerts(db_v3,token,chat_id,enabled=True)
                            if alert_result.get('failed'):
                                st.warning(f"Telegram: {alert_result['failed']} alertów miało błąd dostarczenia i nie będzie automatycznie ponawianych.")
                    paper_rows=[x for x in recent_positions(db_v3,limit=80)
                                if x.get('epic')==instrument and x.get('source')==src]
                    paper_ids={x['trade_id'] for x in paper_rows}
                    paper_events=[e for e in recent_events(db_v3,limit=150)
                                  if e.get('trade_id') in paper_ids]
                    if paper_rows and src=="Capital.com DEMO REST":
                        # Only the Northflank worker knows its environment.
                        # Compare using its last persisted (nonsecret) limit,
                        # not an invented setting from the local browser.
                        remote_meta=st.session_state.get('_paper_remote_meta') or {}
                        if remote_paper_view_enabled():
                            daily_limit=remote_meta.get('paper_daily_stop_pts')
                        else:
                            daily_limit=secret(
                                'FOKUS_PAPER_DAILY_STOP_PTS',
                                str(DEFAULT_DAILY_STOP_PTS))
                        if daily_limit is not None:
                            try:
                                daily=paper_daily_risk(db_v3,epic=instrument,
                                    source=src,asof=datetime.now(timezone.utc),
                                    max_drawdown_pts=daily_limit)
                                if daily.blocked:
                                    st.warning(
                                        '🛑 NOWE PAPER WSTRZYMANE PRZEZ HAMULEC STRAT '
                                        f"({daily.day}, Warszawa). Maks. dzienne "
                                        f"obsunięcie: {daily.max_drawdown_pts:.2f} pkt "
                                        f"/ limit: {daily.limit_pts:.2f} pkt. "
                                        'Wcześniej otwarte PAPER są nadal rozliczane. '
                                        'Ostateczny status workera jest w RAPORTY.')
                                elif daily.limit_pts>0:
                                    st.caption(
                                        '🛡️ Limit dziennego obsunięcia PAPER '
                                        f"({daily.day}, Warszawa): "
                                        f"{daily.max_drawdown_pts:.2f}/"
                                        f"{daily.limit_pts:.2f} pkt; "
                                        f"zamkniętych dzisiaj: {daily.closed_count}. "
                                        'To podgląd danych, nie potwierdzenie '
                                        'aktywnej wersji workera.')
                                else:
                                    st.caption(
                                        '⚠️ Hamulec strat PAPER: próg 0 pkt '
                                        '— wyłączony w aktualnej konfiguracji.')
                            except (ValueError,TypeError,OverflowError):
                                st.warning(
                                    '🛑 Nieprawidłowa konfiguracja progu '
                                    'PAPER w checkpointcie / aplikacji.')
                        elif remote_paper_view_enabled():
                            st.caption('Limit PAPER workera: BRAK DANYCH W '
                                       'CHECKPOINCIE — nie potwierdzam jego '
                                       'aktywacji na Northflank.')
                    if paper_rows:
                        with st.expander('📋 DZIENNIK WEJŚĆ I WYJŚĆ PAPER — GODZINA / PUNKTY'):
                            # The old compact table silently dropped strategy
                            # and trade_id: both are essential for attribution.
                            journal=paper_labeled_export_table(paper_rows)
                            focus=['trade_id','tryb_sygnalu','wybrana_metoda',
                           'opis_sygnalu','strategy','setup_utc',
                                   'entry_assumed_utc','opened_utc','closed_utc',
                                   'side','status','entry_mid','stop_mid',
                                   'target_mid','exit_mid','pnl_pts',
                                   'close_reason','exit_policy']
                            st.dataframe(journal[focus].head(80),hide_index=True,
                                         width="stretch")
                            st.caption('entry_assumed_utc to hipotetyczna chwila '
                                       'wejścia; opened_utc to zamknięcie pierwszej '
                                       'świecy, po którym odtworzono cenę. '
                                       'Nie są to realne zlecenia brokera.')
                            st.download_button(
                                '⬇️ POBIERZ PEŁNY DZIENNIK PAPER CSV '
                                '(ZE STRATEGIĄ I ID)',
                                data=journal.to_csv(index=False).encode('utf-8-sig'),
                                mime='text/csv',
                                file_name='FOKUS_PAPER_STRATEGIE_ID_WYNIKI.csv',
                                key='paper_terminal_full_journal',
                                width="stretch")
                            audit,totals=paper_strategy_audit(paper_rows)
                            if not audit.empty:
                                st.markdown('**📉 ROZLICZENIA WEDŁUG STRATEGII '
                                            'I KIERUNKU — PAPER**')
                                st.dataframe(audit,hide_index=True,
                                             width="stretch")
                                st.caption(
                                    f"Zamknięte: {totals['n']}; "
                                    f"zyskowne: {totals['profitable']}; "
                                    f"SL: {totals['sl']}; "
                                    f"TP: {totals['tp']}; "
                                    f"TIMEOUT: {totals['timeout']}; "
                                    f"suma: {totals['sum_pts']:+.2f} pkt. "
                                    "Próby <30 to wyłącznie sygnał diagnostyczny, "
                                    "nie ranking skuteczności.")
                    active_audio=bool(st.session_state.get('paper_audio_enabled',False))
                    # Establish a baseline, NOT a playback of old ledger events.
                    # '__EMPTY__' makes a first future OPEN audible when archive
                    # was empty at initial page load.
                    if '_last_paper_audio_event' not in st.session_state:
                        st.session_state['_last_paper_audio_event']=(
                            paper_events[0].get('event_id') if paper_events else '__EMPTY__')
                    prev_audio=st.session_state['_last_paper_audio_event']
                    latest_audio,new_audio=new_paper_events(paper_events,prev_audio)
                    st.session_state['_last_paper_audio_event']=latest_audio
                    queued_audio=list(st.session_state.get('_paper_audio_pending',[]))
                    if active_audio:
                        queued_audio.extend(new_audio)
                    else:
                        queued_audio=[]
                    # Events in one scan may be OPEN and CLOSE together: play
                    # one alert per UI refresh, oldest first, never overlap.
                    audio_event=queued_audio.pop(0) if active_audio and queued_audio else None
                    st.session_state['_paper_audio_pending']=queued_audio[-30:]
                    if audio_event:
                        kind=audio_event['kind']
                        st.info('🔔 '+SOUND_EVENTS[kind]+
                                ' — zdarzenie PAPER, nie zlecenie rzeczywiste.')
                        side=next((row.get('side') for row in paper_rows
                            if row.get('trade_id')==audio_event.get('trade_id')),None)
                        audio,mime,used=alert_audio(kind,side,
                            voice_enabled=st.session_state.get('paper_audio_mode')==
                                           'Głos ElevenLabs (nagrania MP3)')
                        if used=='TONE' and st.session_state.get('paper_audio_mode')==\
                                'Głos ElevenLabs (nagrania MP3)':
                            st.caption('🔉 Nie znaleziono przypisanego MP3 — odtwarzam ton.')
                        st.audio(audio,format=mime,autoplay=True)
                    current_paper=active_position(db_v3,instrument,src,tf)
                except (OSError, sqlite3.Error,ValueError,RemoteError) as ex:
                    st.error('❌ Silnik PAPER/REMOTE: '+type(ex).__name__+'; brak zdalnego odczytu, nie wyświetlam starej pozycji jako aktualnej.')
                if current_paper:
                    st.markdown('### 🧪 AKTYWNA SYMULACJA PAPER v3')
                    st.caption('Zarządzanie wyjściem: '+('ADAPTIVE — eksperymentalny trailing SL/runner TP'
                         if current_paper.get('exit_policy')=='adaptive' else 'FIXED SL/TP')+
                        '. Zmiany stopa obowiązują od następnej świecy, nie wstecz.')
                    st.info(
                        f"Status: **{current_paper['status']}** | {current_paper['side']} "
                        f"| {method_attribution(current_paper)['label']} "
                        f"| ID: {current_paper['trade_id'][:10]} "
                        f"| SL MID {current_paper['stop_mid']:.2f} | TP MID {current_paper['target_mid']:.2f}. "
                        +('Wejście dopiero po następnej ZAMKNIĘTEJ świecy — nie było jeszcze wykonania.'
                          if current_paper['status']=='PENDING'
                          else (f"MID z następnej świecy (historyczny): {current_paper['entry_mid']:.2f} | "
                                f"modelowany fill BID/ASK + poślizg: {current_paper['entry_executable']:.2f}. "
                                f"Założony czas OPEN: {current_paper.get('entry_assumed_utc') or 'BRAK / STARY ZAPIS'}; "
                                f"wykryte przez skaner: {current_paper.get('entry_detected_utc') or 'BRAK / STARY ZAPIS'}. "
                                "Nie było rzeczywistego wykonania zlecenia.")))
                else:
                    st.caption('🧪 Brak aktywnej pozycji PAPER. Nie rysuję historycznych LONG/SHORT jako wejść.')
                if current_paper and current_paper['timeframe']!=tf:
                    st.warning(f"Pozycja PAPER v3 działa na {current_paper['timeframe']}, nie na aktualnym {tf}. Linie poziomów są ukryte, żeby nie mieszać interwałów. Włącz MTF i AUTO-SKAN, aby odświeżać również pierwotny interwał.")
                annotate_open_paper(fig,current_paper if current_paper and current_paper['timeframe']==tf else None)
                annotate_paper_history(fig,locals().get('paper_rows',[]),
                    instrument,src,tf)
                # No BUY/SELL-looking historical scan markers. Trade chart is
                # restricted to verified PAPER OPEN/CLOSED ledger events.
                render_independent_live_chart(fig,snap.frame,instrument,tf,capital_env,
                    src,st.session_state.get('auto_scan_active',False) and has_cap and csv is None,
                    st.session_state.get('auto_scan_period',5),
                    visible_bars=st.session_state.get('chart_window_size',30),
                    auto_zoom=st.session_state.get('chart_price_autoscale',True))
                news_ctx=official_news_context(st.session_state)
                with st.expander('📰 NEWS / MAKRO OBOK WYKRESU — ŹRÓDŁA I CZAS',expanded=False):
                    st.caption('Ostatni udany RSS UTC: '+
                        news_ctx['last_success_utc']+' | Status: '+
                        news_ctx['status']+' | Kalendarz BLS: '+
                        ('OK' if calendar_is_current(st.session_state) else 'BRAK POTWIERDZENIA'))
                    if news_ctx['headlines']:
                        st.dataframe(pd.DataFrame(news_ctx['headlines'][:6]),
                            hide_index=True,width="stretch")
                    else:
                        st.warning('Brak świeżych nagłówków w ostatnich 30 min. '
                                   'Nie twierdzę, że nie ma informacji makro.')
                    if st.session_state.get('_news_feed_errors'):
                        st.caption('Nieudane źródła: '+
                            ', '.join(st.session_state['_news_feed_errors'].keys()))
                st.caption('🤖 Strategie i PAPER używają tylko ZAMKNIĘTYCH świec. '
                           'Bieżący podgląd MID aktualizuje się z REST według wybranych '
                           '5–300 s, ale nie daje sygnału ani nie wysyła zlecenia.')
                if ready:
                    payload=numeric_context(snap.frame,decision,instrument,tf,snap.spread)
                    st.session_state['ai_context']=payload
                    st.session_state['_last_ai_context']=dict(payload)
                    key=hashlib.sha256(f'{src}|{instrument}|{tf}|{strategy}|{snap.confirmed_utc.isoformat()}|{decision.action}'.encode()).hexdigest()
                    try:
                        db=connect()
                        new=archive(db,key,snap.confirmed_utc.isoformat(),instrument,src,tf,decision,spread=snap.spread)
                        reviewed=audit_prior_paper_signals(db,snap.frame,instrument,src,tf,snap.spread)
                        if new:
                            st.caption('Zapisano kandydata PAPER LONG/SHORT.' if decision.action in ('LONG','SHORT') else 'Zapisano WAIT w oddzielnym dzienniku skanów (nie w transakcjach).')
                        if reviewed:st.caption(f'Audyt zakończył {len(reviewed)} wcześniejszych symulacji PAPER.')
                    except (OSError, sqlite3.Error) as ex:
                        st.error('Nie zapisano archiwum PAPER: '+type(ex).__name__)
                else:
                    # Do not use stale data for a new trade signal, but keep the
                    # last numerical snapshot available for labeled historical AI.
                    if st.session_state.get('ai_context'):
                        st.session_state['_last_ai_context']=dict(st.session_state['ai_context'])
                    st.session_state.pop('ai_context',None)
                st.info('🤖 Rozmowa z AI jest teraz w osobnej zakładce **CZAT AI**. Odpowiedzi pozostają widoczne po kolejnym automatycznym skanie.')
            else:
                render_independent_live_chart(fig,snap.frame,instrument,tf,capital_env,
                    src,st.session_state.get('auto_scan_active',False) and has_cap and csv is None,
                    st.session_state.get('auto_scan_period',5),
                    visible_bars=st.session_state.get('chart_window_size',30),
                    auto_zoom=st.session_state.get('chart_price_autoscale',True))
                st.warning('Wykres dostępny, ale jest mniej niż 70 zamkniętych świec — brak sygnału.')
    else:
        if remote_paper_view_enabled():
            st.info('☁️ TRYB CLOUD: ten STARY wykres lokalny jest celowo '
                    'nieaktywny — przeglądarka nie loguje się ponownie '
                    'do Capital.com. To NIE oznacza braku świec z Northflank. '
                    'Aktualny CLOUD M15 i osobny podgląd BID/ASK ~5S '
                    'znajdują się POWYŻEJ. Lokalnych sygnałów nie generuję.')
        else:
            st.warning('Nie ma danych. Włącz odczyt Capital.com lub '
                       'dodaj własny CSV edukacyjny. '
                       'Nie pokazuję fikcyjnych sygnałów.')


with chat_tab:
    st.subheader('🤖 FOKU$ AI — ROZMOWA O WYKRESIE')
    st.caption('Model OpenAI analizuje ostatnie ZAMKNIĘTE świece i ich wskaźniki. Odpowiedzi zapamiętywane są w tej sesji i nie znikają przy AUTO-SKANIE.')
    chat_payload=st.session_state.get('ai_context') or st.session_state.get('_last_ai_context')
    if chat_payload:
        context_info=preview_context(chat_payload)
        st.info(f"Źródło do rozmowy: {context_info['instrument']} | "
                f"świeca: {context_info['candle']} | "
                f"decyzja: {context_info['decision']} | "
                f"liczba przekazanych świec: {context_info['n_candles']}.")
        if not st.session_state.get('ai_context'):
            st.warning('To OSTATNI ZAPISANY KONTEKST, a nie bieżąca analiza LIVE. AI powinno traktować go jako historię.')
    else:
        st.warning('Brak zebranych danych OHLC. Możesz pytać ogólnie, lecz AI nie powinno wtedy udawać analizy wykresu.')
    if not openai_api_key:
        st.error('Brak OPENAI_API_KEY w Secrets — nie mogę uruchomić modelu.')
    ai_effort=st.radio('🧠 Tryb analizy GPT-5.4',options=['medium','high'],
        index=0,horizontal=True,key='ai_effort_choice',
        help='medium = zwykle szybciej i mniej tokenów; high = głębsze rozumowanie, zwykle dłużej i drożej.')
    st.caption('Domyślnie medium. Wyższy wysiłek kosztuje więcej tokenów. Rzeczywista cena zależy od aktualnej taryfy API; pokazujemy liczbę zużytych tokenów, a nie wymyśloną kwotę.')
    if st.button('🗑️ Wyczyść tę rozmowę',key='clear_fokus_ai_history'):
        st.session_state['_ai_messages']=[]
        st.rerun()
    for turn in renderable_history(st.session_state.get('_ai_messages')):
        with st.chat_message(turn['role']):
            st.markdown(turn['content'])
            st.caption('Kontekst świecy: '+turn.get('market_candle_utc','BRAK')+
                       ' · zapis: '+turn.get('time_utc','BRAK'))
    with st.form('fokus_ai_chat_form',clear_on_submit=True):
        user_query=st.text_area('Napisz pytanie do bota:',
            placeholder='Dlaczego WAIT? Jak wygląda trend, EMA, SL/TP? Jakie są ryzyka?',
            height=95,max_chars=800)
        sent=st.form_submit_button('🧠 WYŚLIJ PYTANIE DO GPT-5.4',
            type='primary',width="stretch")
    if sent:
        question=user_query.strip()
        if not question:
            st.warning('Najpierw wpisz pytanie.')
        elif not openai_api_key:
            st.error('Najpierw skonfiguruj OpenAI API w Streamlit Secrets.')
        else:
            with st.spinner('🧠 GPT analizuje liczby — odpowiedź zostanie zapisana w historii...'):
                st.session_state['_ai_busy']=True
                try:
                    context=dict(chat_payload or {
                        'instrument':instrument,
                        'resolution':tf,
                        'last_closed_utc':'BRAK — brak danych',
                        'last_12_closed_candles':[],
                        'note':'Brak danych live. Nie wolno wnioskować o bieżącym kierunku.'
                    })
                    # Manual AI gets only bounded, timestamped official RSS.
                    # This is never a paid call during the 5-second refresh.
                    context['news_untrusted_external']=official_news_context(st.session_state)
                    result=manual_ai_request(question,context)
                finally:
                    st.session_state['_ai_busy']=False
            candle_id=(chat_payload or {}).get('last_closed_utc','BRAK')
            st.session_state['_ai_messages']=append_message(
                st.session_state.get('_ai_messages'),"user",question,candle_id)
            st.session_state['_ai_messages']=append_message(
                st.session_state['_ai_messages'],"assistant",result,candle_id)
            with st.chat_message('assistant'):
                st.markdown(result)
                st.caption('Odpowiedź została zachowana w historii sesji.')
    st.caption('Zapytania OpenAI tylko po kliknięciu; dane o zużytych tokenach pojawiają się przy odpowiedzi, jeśli API je zwróci. Historia nie jest trwała — zwykły rerun zachowuje sesję, ale odświeżenie strony, nowe logowanie lub restart serwera mogą ją wyczyścić.')


with dna_tab:
    st.subheader('🧬 FOKU$ MARKET DNA — analiza struktury rynku')
    st.caption('Moduł wykorzystuje WYŁĄCZNIE OHLC ze świec zamkniętych. Nie analizuje arkusza zleceń, nie oblicza prawdopodobieństwa trafienia i nie zmienia strategii.')
    if snap is not None:
        context_is_current,context_note,_=current_feed_status(snap,src)
        if context_is_current:
            st.success('🟢 MARKET DNA: aktualny zbiór świec (nie prognoza).')
        else:
            st.warning('🟡 MARKET DNA — ANALIZA HISTORYCZNA, NIE LIVE: '+context_note)
    if snap is None:
        st.info('Zeskanuj świece Capital.com w pierwszej zakładce.')
    elif snap.epic != instrument or snap.resolution != tf:
        st.warning('Zmień z powrotem instrument i interwał lub wykonaj nowy skan.')
    elif len(snap.frame) < 70:
        st.warning('Wymagane minimum 70 zamkniętych świec.')
    else:
        try:
            context=analyze_market(snap.frame)
            st.caption('Analiza ostatniej ZAMKNIĘTEJ świecy: '+
                snap.frame.index[-1].strftime('%Y-%m-%d %H:%M UTC'))
            a,b,c=st.columns(3)
            a.metric('Struktura',context.structure)
            b.metric('Reżim rynku',context.regime)
            c.metric('Zdarzenie',context.event)
            m1,m2,m3,m4=st.columns(4)
            m1.metric('Potwierdzony swing HIGH',f'{context.swing_high:.2f}' if context.swing_high is not None else 'BRAK')
            m2.metric('Potwierdzony swing LOW',f'{context.swing_low:.2f}' if context.swing_low is not None else 'BRAK')
            m3.metric('Efektywność ruchu (0–1)',f'{context.efficiency:.2f}')
            m4.metric('ATR / mediana ATR',f'{context.volatility_ratio:.2f}')
            st.info(context.explanation)
            st.warning('SWEEP/BOS to zdarzenia cenowe do dalszej weryfikacji, a nie rekomendacja wejścia. Testy OOS i koszty transakcyjne dopiero przed nami.')
        except ValueError as ex:
            st.error(str(ex))

with lab_tab:
    st.subheader('🧪 TEST HISTORYCZNY — WERSJA EKSPERYMENTALNA')
    st.write('Porównaj dwie strategie na świecach z bieżącego źródła. Wynik NIE jest walk-forward / OOS i nie oznacza przewagi.')
    if snap is None or len(snap.frame)<85:
        st.warning('Potrzeba co najmniej 85 świec historycznych. Wczytaj dane.')
    else:
        slippage=st.slider('Poślizg na jedną stronę (pkt)',0.0,3.0,.25,.05)
        if st.button('▶️ PRZELICZ OBIE STRATEGIE'):
            for name in ['DRUGA FALA','EMA TREND']:
                trades=backtest(snap.frame,name,snap.spread,slippage)
                st.markdown('#### '+name)
                if trades.empty:st.info('Brak sygnałów w tej próbce.');continue
                finished=trades[trades.status.isin(['WIN','LOSS'])]
                st.metric('Wykonane symulacje z rozstrzygnięciem',len(finished))
                if not finished.empty:
                    cc1,cc2,cc3=st.columns(3)
                    cc1.metric('Win rate (mała próba!)',f'{(finished.status=="WIN").mean()*100:.1f}%')
                    cc2.metric('Suma punktów po kosztach',f'{finished.pnl_pts.sum():.2f}')
                    cc3.metric('Średnia pkt / trade',f'{finished.pnl_pts.mean():.2f}')
                st.dataframe(trades,width="stretch",hide_index=True)
            st.caption('Konserwatywnie: gdy SL i TP naruszone w jednej świecy, SL wygrywa; wejście po następnej świecy, z kosztem spreadu i poślizgu.')
    st.markdown('#### Nauka bota — kontrola jakości')
    try:
        db_for_report=connect()
        report=paper_report(db_for_report)
        legacy_count=legacy_outcomes_count(db_for_report)
    except (OSError, sqlite3.Error) as ex:
        st.warning('Baza PAPER niedostępna: '+type(ex).__name__)
        report=[]
    if report:
        resolved=pd.DataFrame(report)
        active=resolved[resolved.status.isin(['WIN','LOSS','TIMEOUT'])]
        st.metric('Rozliczone forward PAPER (hipotetyczne)',len(active))
        if not active.empty:
            st.metric('Łączne pkt forward PAPER, po kosztach',f'{active.pnl_pts.sum():.2f}')
        st.dataframe(resolved,width="stretch",hide_index=True)
    else:st.info('Brak NOWYCH rozliczeń forward PAPER v2. Audyt ruszy przy kolejnych świecach.')
    if 'legacy_count' in locals() and legacy_count:
        st.warning(f'Stare rozliczenia PAPER (wersja 1): {legacy_count} — zachowane, ale WYŁĄCZONE z nowych statystyk. Nie przeliczam ich bez oryginalnych danych.')
    st.write('v0.3 zapisuje decyzje PAPER i rozlicza późniejsze zamknięte świece. Raporty holdout/rolling są w zakładce RAPORTY. **Nie ma automatycznego dostrajania parametrów** — mała próbka grozi przeuczeniem.')

with archive_tab:
    st.subheader('📚 OSOBNE ARCHIWUM — TYLKO TEN PROGRAM')
    try:
        hist=recent(connect(),200)
    except (OSError, sqlite3.Error) as ex:
        st.warning('Nie udało się odczytać archiwum PAPER: '+type(ex).__name__)
        hist=[]
    if hist:st.dataframe(pd.DataFrame(hist),width="stretch",hide_index=True)
    else:st.info('Brak kandydatów LONG/SHORT PAPER.')
    with st.expander('🟡 Odrzucone sygnały / WAIT — osobny dziennik'):
        try:
            waits=recent_scan_decisions(connect(),100)
            if waits:st.dataframe(pd.DataFrame(waits),width="stretch",hide_index=True)
            else:st.info('Brak decyzji WAIT w odrębnym dzienniku.')
        except (OSError,sqlite3.Error) as ex:
            st.warning('Nie udało się odczytać dziennika WAIT: '+type(ex).__name__)
    st.caption('Zapis lokalny: data/fokus_paper.sqlite3. Streamlit Cloud może usuwać lokalne pliki po restarcie: do trwałej pracy 24/7 potrzebna zewnętrzna baza.')

with settings_tab:
    st.subheader('🔐 INTEGRACJE I PRAWDZIWY STAN')
    st.table(pd.DataFrame([
      (f'Capital.com {capital_env} REST / OHLC','Klucze dostępne' if has_cap else 'Brak kluczy',f'Status instrumentu: {st.session_state.get("_market_status","UNKNOWN")}'),
      ('OpenAI GPT','Klucz dostępny' if openai_api_key else 'Brak klucza','Czat: ręcznie. Worker GitHub: osobny opt-in i limity płatnych komentarzy; bez zleceń'),
      ('Telegram','Klucze dostępne' if secret('TELEGRAM_BOT_TOKEN') and secret('TELEGRAM_CHAT_ID') else 'Nieskonfigurowany','Lokalny PAPER: opt-in, remote worker: brak wysyłki do czasu trwałego outboxu'),
      ('Niezależny worker','Kod v4 przygotowany','GitHub Actions co ~5 min po włączeniu; brak gwarantowanego hosta 24/7'),
      ('Uczenie strategii','CZĘŚCIOWO','Replay, holdout i rolling — BEZ samodzielnej zmiany progów i bez ML'),
      ('Wiadomości i kalendarz makro','CZĘŚCIOWO','FED/BLS/BEA RSS + kalendarz BLS, brak pełnego harmonogramu FOMC'),
      ('Trading DEMO/REAL','BLOKADA','Żadnych zleceń brokerskich, tylko odczyt i PAPER'),
      ('MTF M1/M5/M15/H1','AKTYWNY' if st.session_state.get('mtf_snapshots') else 'CZEKA','4 osobne serie, brak potwierdzenia = WAIT'),
      ('Historia świec','REMOTE OPTIONAL' if remote_paper_view_enabled() else 'LOKALNA','Dedykowany Supabase po konfiguracji; lokalny SQLite inaczej może zniknąć'),
      ('PAPER remote','TRYB PODGLĄDU' if remote_paper_view_enabled() else 'WYŁĄCZONY','PAPER v4 remote jest TYLKO czytnikiem w tym panelu; zapisuje wyłącznie worker'),
    ],columns=['Element','Stan','Wyjaśnienie']))
    st.caption('Klucze podawaj w Secrets aplikacji, nigdy w publicznym GitHubie. API tutaj nie są trwale zapisywane w bazie.')
    with st.expander('☁️ PAPER v4 — SPRAWDŹ POŁĄCZENIE Z OSOBNĄ BAZĄ SUPABASE'):
        st.caption('Tylko odczyt konfiguracji i zdalnej wersji. Ta kontrola NIE zapisuje danych i NIE składa zleceń Capital.com.')
        has_cloud_url=bool(secret('FOKUS_SUPABASE_URL'))
        has_cloud_secret=bool(secret('FOKUS_SUPABASE_SECRET_KEY'))
        st.table(pd.DataFrame([
            ('URL osobnego Supabase','JEST' if has_cloud_url else 'BRAK'),
            ('Klucz backendowy Supabase','JEST' if has_cloud_secret else 'BRAK'),
            ('Podgląd CLOUD','WŁĄCZONY' if remote_paper_view_enabled() else 'WYŁĄCZONY'),
        ],columns=['Element','Status']))
        st.info('Aby korzystać z PAPER cloud, trzeba utworzyć osobny projekt Supabase, zastosować plik SQL i ustawić te same sekrety w GitHub Actions oraz Streamlit Secrets. Zobacz dokumentacja/PAPER_V4_SETUP.md.')
        if st.button('📡 TEST ODCZYTU CHECKPOINTU SUPABASE',key='cloud_v4_test_read'):
            if not (has_cloud_url and has_cloud_secret):
                st.warning('Brakuje URL lub serwerowego sekretu Supabase w Streamlit Secrets.')
            else:
                try:
                    conn=RemoteCheckpoint(secret('FOKUS_SUPABASE_URL'),
                                         secret('FOKUS_SUPABASE_SECRET_KEY'))
                    version,payload=conn.fetch()
                    st.success(f'✅ Połączenie READ-ONLY OK. Wersja remote: {version}.')
                    meta=payload.get('meta') or {}
                    if meta.get('last_scan_utc'):
                        st.caption('Ostatni zapis workera UTC: '+meta['last_scan_utc'])
                    else:
                        st.warning('Baza odpowiada, ale brak zapisu potwierdzonego skanu workera.')
                except (RemoteError,ValueError,TypeError) as ex:
                    st.error('❌ Połączenie z Supabase niepotwierdzone: '+type(ex).__name__)
    with st.expander('🕒 AUDYT SNAPSHOTTIMEUTC — kiedy naprawdę zaczyna się świeca?'):
        st.warning('Konwencja OPEN/CLOSE z API Capital.com nadal NIE jest zweryfikowana. Diagnostyka pokazuje hipotezę opartą na czasach — nie certyfikuje prawdziwego wykonania.')
        if st.button('📡 PORÓWNAJ SUROWE OZNACZENIA CZASU (DEMO, GET ONLY)',key='raw_time_audit'):
            st.session_state.pop('_last_raw_time_audit',None)
            if capital_env!='DEMO' or not has_cap:
                st.error('Wybierz Capital.com DEMO i upewnij się, że klucze API są dostępne. Diagnostyka nie odczytuje LIVE.')
            else:
                try:
                    # A new client avoids AttributeError caused by an old client
                    # instance retained in Streamlit session_state after redeploy.
                    fresh_demo=CapitalReadOnly(cap_api_key,cap_identifier,cap_password,environment='DEMO')
                    raw=fresh_demo.raw_candle_time_diagnostic(instrument,'MINUTE')
                    result=inspect_labels(raw,'MINUTE')
                    prior=st.session_state.get('_last_raw_time_audit')
                    st.session_state['_clock_pair_verdict']=(
                        compare_clock_observations(prior,result) if prior else None)
                    st.session_state['_last_raw_time_audit']=result
                except (FeedError,ValueError,TypeError,AttributeError) as ex:
                    st.error('Diagnostyka API DEMO nie zakończyła się poprawnie: '+type(ex).__name__+
                             '. Szczegóły możesz sprawdzić w logach Streamlit; nie publikuj kluczy.')
        if st.session_state.get('_last_raw_time_audit'):
            st.json(st.session_state['_last_raw_time_audit'])
            pair=st.session_state.get('_clock_pair_verdict')
            if pair:
                st.info('🕒 Porównanie dwóch odczytów: '+pair.get('status','BRAK'))
                st.json(pair)
            else:
                st.caption('Pierwszy odczyt zarejestrowany. Kliknij ponownie po pojawieniu się kolejnej świecy M1, żeby porównać oba oznaczenia.')
            if secret('FOKUS_CANDLE_TIME_CONFIRMED','').lower()!='open':
                st.warning('NOWE WEJŚCIA PAPER: ZABLOKOWANE do niezależnego potwierdzenia, że API oznacza czas OTWARCIA. Nie używaj ustawienia close.')
            st.caption('Porównaj wynik z czasem świec w terminalu Capital.com. Surowe oznaczenia pozostają bez przesunięcia; OHLC w strategiach przeliczane są na czas zamknięcia.')



with mtf_tab:
    st.subheader('🧭 M1 + M5 + M15 + H1 — JEDEN OBRAZ RYNKU')
    st.caption('4 osobne serie z Capital.com. Brak danych, inne źródło lub brak świeżości = WAIT. MTF nie tworzy nowego sygnału, tylko może odrzucić już wykryty.')
    snapshots=st.session_state.get('mtf_snapshots',{})
    if not st.session_state.get('mtf_enabled',False):
        st.warning('Włącz MTF w lewym panelu, aby 4 interwały uczestniczyły w ocenie.')
    if not snapshots:
        st.info('Brak zestawu MTF. Wykonaj SKANUJ ŚWIECE przy włączonym MTF.')
    else:
        rows,consensus=evaluate_timeframes(snapshots)
        table=[]
        for row in rows:
            table.append({'Interwał':LABELS[row.timeframe],
                'Trend EMA':row.trend,'Cena':row.close,'ATR':row.atr,'RSI':row.rsi,
                'Status':'AKTUALNY' if row.ready else 'BRAK/WAIT',
                'Zamknięta świeca UTC':str(row.candle_utc) if row.candle_utc else 'BRAK',
                'Wyjaśnienie':row.reason})
        st.dataframe(pd.DataFrame(table),hide_index=True,width="stretch")
        if consensus in ('UP','DOWN'):
            st.success(f'KONTEKST MTF: {consensus} (hipoteza, bez gwarancji kierunku)')
        else:
            st.warning('KONTEKST MTF: WAIT / NEUTRAL — nie ma pełnej zgodności czterech interwałów.')
        errors=st.session_state.get('mtf_errors',{})
        if errors:
            with st.expander('Błędy pobrania poszczególnych interwałów'):
                st.json({LABELS.get(k,k):v for k,v in errors.items()})
        cols=st.columns(2)
        for i,horizon in enumerate(TIMEFRAMES):
            sn=snapshots.get(horizon)
            if sn is not None and len(sn.frame)>10:
                with cols[i%2]:
                    st.caption(f'{LABELS[horizon]} • {sn.source} • {len(sn.frame)} zamkniętych świec')
                    st.line_chart(sn.frame.Close.tail(100),height=190)


with strategies_tab:
    st.subheader('🎯 SZÓSTKA STRATEGII PAPER — NIEZALEŻNE OCENY')
    st.caption('Każdy algorytm analizuje te same zamknięte świece. LONG/SHORT to jedynie setup badawczy. Reguły nie są skalibrowane na historyczny zysk.')
    if snap is None or len(snap.frame)<85:
        st.info('Pobierz co najmniej 85 zamkniętych świec, aby ocenić strategie.')
    else:
        all_rows=[]
        for name in ALL_STRATEGIES:
            d=decide_any(snap.frame,name,spread=snap.spread)
            filtered,_=filter_mtf_decision(
                d,st.session_state.get('mtf_snapshots',{}),
                asof=snap.confirmed_utc) if st.session_state.get('mtf_enabled') else (d,[])
            if not current_feed_status(snap,src)[0]:
                filtered_action='WAIT / STALE'
            elif st.session_state.get('_market_status','UNKNOWN')!='TRADEABLE':
                filtered_action='WAIT / RYNEK'
            elif src.startswith('CSV'):
                filtered_action='WAIT / CSV'
            else:
                filtered_action=filtered.action
            all_rows.append({'Strategia':name,'Setup (OHLC)':d.action,
                'Po filtrze MTF / feed':filtered_action,
                'Wejście MID':d.entry,'SL MID':d.stop,'TP MID':d.target,
                'RR':d.rr,'Powód':d.reason if filtered_action==d.action else filtered.reason})
        st.dataframe(pd.DataFrame(all_rows),hide_index=True,width="stretch")
        st.info('Jednoczesne różne sygnały NIE oznaczają, że należy je sumować. Każda strategia wymaga oddzielnego, rozliczonego testu.')

        with st.expander('🧪 7. I 8. HIPOTEZA — NY OPEN TRAP + EMA PULLBACK / RETEST (TYLKO BADANIA)',expanded=True):
            st.caption('NOWE METODY NIE NALEŻĄ DO AUTO 6. Zero automatycznych '
                       'pozycji, alertów wejścia ani zmian reguł Northflank. '
                       'Wynik 1/3–3/3 to liczba spełnionych warunków, NIE prawdopodobieństwo.')
            if tf!='MINUTE':
                st.info('Nowe hipotezy badawcze analizujemy wyłącznie na M1.')
            else:
                experiment=[]
                for name in RESEARCH_STRATEGIES:
                    d,progress=evaluate_research(snap.frame,name,spread=snap.spread)
                    experiment.append({
                        'Hipoteza':name,'Etap':f"{progress['stage']}/3",
                        'Kierunek obserwacji':progress['side'],
                        'Warunek 1':bool(progress['checks'][0]),
                        'Warunek 2':bool(progress['checks'][1]),
                        'Warunek 3':bool(progress['checks'][2]),
                        'Gotowy układ (badanie)':d.action if d.action!='WAIT' else 'NIE',
                        'RR':d.rr,'Powód':d.reason})
                st.dataframe(pd.DataFrame(experiment),hide_index=True,width="stretch")
                st.caption('NY OPEN TRAP: kompletne świece 09:31–09:45 ET, wcześniejszy '
                           'fałszywy breakout i zamknięcie z powrotem w zakresie. '
                           'PULLBACK + RETEST: trend EMA, historyczny potwierdzony swing '
                           'oraz świeca zamykająca potwierdzenie. Godziny NY uwzględniają DST; '
                           'brak osobnej weryfikacji dni świątecznych giełdy.')
                st.markdown('**Czy zwykłe ekstremum czy potwierdzony swing blokuje TP?**')
                guard_rows=[]
                for name in ('EMA TREND','EMA PULLBACK'):
                    # Research experiment bypasses any patched LIVE mock and
                    # never updates the AUTO votes or worker decisions.
                    old=research_guard_decide_any(snap.frame,name,spread=snap.spread)
                    swing=research_guard_decide_any(snap.frame,name,spread=snap.spread,
                                                    obstacle_mode='confirmed_swings')
                    guard_rows.extend([
                        {'Strategia':name,'Wariant':'OBECNY (bez zmian)',
                         'Surowy kierunek':old.action,'Powód':old.reason},
                        {'Strategia':name,'Wariant':'POTWIERDZONE SWINGI (badanie)',
                         'Surowy kierunek':swing.action,'Powód':swing.reason}])
                st.dataframe(pd.DataFrame(guard_rows),hide_index=True,width="stretch")
                st.warning('Więcej sygnałów po zmianie poziomów nie oznacza lepszego wyniku. '
                           'Żadnego z tych wariantów NIE wdrażamy do AUTO bez wyników '
                           'z zamkniętych pozycji i kosztów.')

        st.markdown('#### 🧭 AUTO — SAM DOBIERAM METODĘ DO WARUNKÓW RYNKU')
        regime,event,regime_status=market_context(snap.frame)
        st.caption('Warunki rynku: **'+regime+'** | Zdarzenie: '+event+
                   '. Oceniane wyłącznie zamknięte świece. '
                   'To regułowe dopasowanie, NIE model ML ani wyliczone prawdopodobieństwo.')
        preferred=sorted(ALL_STRATEGIES,
                         key=lambda n:(-PRIORITY.get(regime,{}).get(n,0),n))
        st.caption('Metody preferowane do dalszej obserwacji: '+
                   ', '.join(preferred[:3])+
                   '. Preferencja nie jest jeszcze sygnałem.')
        valid_browser=(st.session_state.get('mtf_enabled',False)
                       and current_feed_status(snap,src)[0]
                       and st.session_state.get('_market_status')=='TRADEABLE'
                       and src=='Capital.com DEMO REST')
        if not valid_browser:
            st.warning('Dobór do wykonania PAPER niepotwierdzony w tej sesji: '
                       'wymagane MTF, świeże dane DEMO i TRADEABLE. '
                       'Nie interpretuj wierszy jako otwartych pozycji.')
        else:
            chosen,eligible_audit=evaluate_auto(
                snap.frame,snap.spread,st.session_state.get('mtf_snapshots',{}),
                asof=snap.confirmed_utc,use_mtf=True)
            if chosen.action in ('LONG','SHORT'):
                st.success('🧭 WYBRANA METODA PAPER (warunkowy setup): '+
                           chosen.strategy+' | '+chosen.action+
                           '. Ostateczne utworzenie pozycji zależy od '
                           'osobnego workera oraz bramek BLS/zegara/ryzyka.')
                st.caption('Uzasadnienie wyboru: '+chosen.reason)
            else:
                st.info('🧭 WYBÓR: BRAK ZATWIERDZONEJ METODY — WAIT. '+
                        'Rynek ma rozpoznany kontekst, ale żadna metoda nie '
                        'musi dawać sygnału. '+chosen.reason)
            if eligible_audit:
                from trader.strategy_selector import _rating
                candidates=[r for r in eligible_audit
                            if r['Po filtrze MTF'] in ('LONG','SHORT')]
                if candidates:
                    st.dataframe(pd.DataFrame([
                        {'Metoda':r['Strategia'],
                         'Sygnał':r['Po filtrze MTF'],
                         'Dopasowanie 0–6 (NIE %)':(
                             _rating(r['Strategia'],regime,event)
                             if regime_status=='READY' else None),
                         'RR':r['RR'],
                         'Wybór': 'WYBRANA' if chosen.strategy==r['Strategia'] else ''}
                        for r in candidates]),
                        hide_index=True,width="stretch")
        st.caption('Automatyczny wybór nie otwiera LONG/SHORT bez poprawnego '
                   'setupu. Ranking historycznych wyników pozostaje badawczy: '
                   'bez porównywalnych zakończonych transakcji nie nazywam '
                   'żadnej metody najlepszą.')


        with st.expander('🔍 DLACZEGO BRAK LONG/SHORT? — AUDYT OSTATNICH ŚWIEC M1',
                         expanded=False):
            st.caption('Prześwietlenie historycznych ZAMKNIĘTYCH M1: każda z 6 strategii '
                       'oceniana na każdej świecy z ówcześnie dostępnymi danymi. '
                       'GŁOSY 0/0 = brak układu po filtrach ryzyka PRZED MTF, '
                       'nie dowód, że MTF nie działa. To nie są faktyczne pozycje.')
            if tf != 'MINUTE':
                st.warning('Wybierz M1, aby porównywać tę samą częstotliwość scalpingu.')
            elif len(snap.frame) < 85:
                st.warning('Brakuje minimum 85 świec do odtworzenia historycznych sygnałów.')
            else:
                # Selecting historical candle allows a direct review of 20:50 UTC
                # after more live bars arrive, without future candles in decisions.
                choices=list(reversed(snap.frame.index[84:]))
                selected_end=st.selectbox(
                    'Świeca końcowa audytu (czas ZAMKNIĘCIA UTC)',
                    choices,index=0,format_func=lambda x:x.strftime('%Y-%m-%d %H:%M UTC'),
                    key='signal_audit_end_m1')
                audit_count=st.select_slider(
                    'Liczba świec do prześwietlenia',
                    options=[5,10,12,20,30,40],value=20,
                    key='signal_audit_window')
                legacy_diag_mode=st.selectbox('Stary bot v7.1 — czułość porównania SHADOW',
                    LEGACY_V71_SENSITIVITIES,index=0,
                    key='signal_audit_old_sensitivity')
                run_audit=st.button('🔎 SPRAWDŹ KAŻDĄ ŚWIECĘ I POWODY WAIT',
                                    key='run_causal_signal_audit')
                cache=st.session_state.get('_causal_signal_audit')
                if run_audit:
                    try:
                        upto=snap.frame.loc[:selected_end]
                        audit_timeline,audit_detail,audit_summary=audit_recent_closed_bars(
                            upto,st.session_state.get('mtf_snapshots',{}),
                            lookback=audit_count,
                            legacy_sensitivity=legacy_diag_mode,
                            expected_epic=snap.epic,expected_source=snap.source)
                        cache={'end':selected_end,'count':audit_count,
                               'legacy_mode':legacy_diag_mode,
                               'timeline':audit_timeline,'details':audit_detail,
                               'summary':audit_summary,
                               'source':str(snap.source)}
                        st.session_state['_causal_signal_audit']=cache
                    except (ValueError,TypeError,KeyError) as exc:
                        st.error('Nie mogę uczciwie odtworzyć tych świec: '+str(exc))
                        st.session_state.pop('_causal_signal_audit',None)
                        cache=None
                if cache is not None:
                    if (cache.get('end')!=selected_end or
                        cache.get('count')!=audit_count or
                        cache.get('legacy_mode')!=legacy_diag_mode or
                        cache.get('source')!=str(snap.source)):
                        st.info('Zmieniono koniec audytu lub zakres — kliknij ponownie SPRAWDŹ.')
                    else:
                        summary=cache['summary']
                        st.info(f"Świece przeanalizowane: {summary['analysed_bars']} | "
                                f"potwierdzone MTF: {summary['fully_ready_mtf']} | "
                                f"hipotezy LONG: {summary['historical_long_candidates']} | "
                                f"hipotezy SHORT: {summary['historical_short_candidates']} | "
                                f"stary LEGACY SHADOW: LONG {summary['legacy_shadow_long']}, "
                                f"SHORT {summary['legacy_shadow_short']}.")
                        st.caption('Stary v7.1 jest tylko historycznym SHADOW i nie wchodzi do AUTO. '
                                   'Jeśli jego sygnał pojawił się wcześniej niż sygnał FOKU$, '
                                   'nie oznacza to, że stara metoda jest zyskowna. '
                                   'To REKONSTRUKCJA sygnałów z aktualnej historii, '
                                   'nie rzeczywiste otwarcia: nie odtwarza starego '
                                   'kalendarza makro, działania workera ani '
                                   'cen wykonania. Nie sumuj hipotetycznych '
                                   'sygnałów jako zysku.')
                        timeline=cache['timeline']
                        st.dataframe(timeline.iloc[::-1],width="stretch",
                                     hide_index=True)
                        details=cache['details']
                        if not details.empty:
                            st.markdown('**Co zatrzymywało poszczególne strategie?**')
                            st.dataframe(details.groupby(['Strategia','Etap']).size()
                                         .rename('Liczba świec').reset_index()
                                         .sort_values(['Strategia','Liczba świec'],
                                                      ascending=[True,False]),
                                         width="stretch",hide_index=True)
                            detail_candle=st.selectbox(
                                'Pełne 6 powodów dla konkretnej świecy',
                                list(reversed(details['Świeca UTC'].unique().tolist())),
                                key='signal_audit_detail_candle')
                            st.dataframe(details[details['Świeca UTC']==detail_candle],
                                         width="stretch",hide_index=True)
                            st.download_button('⬇️ POBIERZ DOKŁADNE POWODY WAIT (CSV)',
                                data=details.to_csv(index=False).encode('utf-8-sig'),
                                file_name='FOKUS_audyt_6_strategii_M1.csv',
                                mime='text/csv',key='download_signal_audit_csv')
                            st.caption('Jeśli wiersz pokazuje OPÓR / WSPARCIE, '
                                       'to formacja mogła istnieć, ale strategia '
                                       'odrzuciła ryzyko jeszcze PRZED MTF.')


        st.markdown('#### 🔬 METODA ZE STAREGO SYSTEMU v7.1 — LEGACY SHADOW')
        st.caption('SP500 SIGNAL AI PRO v7.1 (sp500-kolega-gemini): '
                   'odtworzone WARUNKI WEJŚCIA M1 (formacja + EMA + RSI + zamknięte M5). '
                   'Nie jest częścią AUTO 6, nie otwiera PAPER ani zleceń DEMO. '
                   'Nie odtwarza starszych pozycji ani jego zamknięć.')
        if tf != 'MINUTE':
            st.info('Do porównania metody v7.1 wybierz M1 w menu bocznym.')
        else:
            old_sensitivity = st.selectbox(
                'Wariant historycznej metody v7.1',
                LEGACY_V71_SENSITIVITIES, index=0,
                key='legacy_v71_shadow_sensitivity')
            m5_old = st.session_state.get('mtf_snapshots',{}).get('MINUTE_5')
            m5_verified = (m5_old is not None and m5_old.good
                           and m5_old.epic == snap.epic
                           and m5_old.source == snap.source
                           and m5_old.resolution == 'MINUTE_5'
                           and current_feed_status(m5_old, m5_old.source)[0])
            old = evaluate_v71_shadow(
                snap.frame, m5_old.frame if m5_verified else None,
                snap.spread, sensitivity=old_sensitivity)
            from trader.strategy import Decision as _ShadowDecision
            filtered_old, _ = filter_mtf_decision(
                _ShadowDecision(old.action, LEGACY_V71_LABEL, old.reason),
                st.session_state.get('mtf_snapshots',{}),
                asof=snap.confirmed_utc)
            fresh = (current_feed_status(snap,src)[0]
                     and st.session_state.get('_market_status')=='TRADEABLE'
                     and not src.startswith('CSV'))
            after = filtered_old.action if fresh else 'WAIT / DANE NIEPOTWIERDZONE'
            st.dataframe(pd.DataFrame([{
                'Pochodzenie':'SP500 SIGNAL AI PRO v7.1 (stary bot)',
                'Zamknięta M1 (SHADOW)':old.action,
                'Po MTF nowego FOKUS':after,
                'Formacja v7.1':old.pattern,
                'M5':old.m5_bias,
                'RSI v7.1':round(old.rsi,1) if old.rsi is not None else None,
                'Powód':filtered_old.reason if filtered_old.action!=old.action else old.reason
            }]), hide_index=True, width="stretch")
            if old.action in ('LONG','SHORT'):
                st.warning('To KANDYDAT starej metody, nie zlecenie '
                           'i nie otwarta pozycja. AUTO pozostaje bez zmian.')
            else:
                st.caption('Stary algorytm również nie potwierdza teraz wejścia. '
                           'Historyczna strzałka nie jest bieżącym zleceniem.')
            st.caption('M5 potwierdzone: '+('TAK' if m5_verified else 'NIE')+
                       '. Procentu trafności nie podaję bez rozliczonych '
                       'transakcji po kosztach.')
        with st.expander('📖 CO MUSI SIĘ STAĆ? — WARUNKI SZEŚCIU STRATEGII'):
            st.dataframe(pd.DataFrame([
                {'Strategia':'DRUGA FALA','Warunki':'Impuls min. 1,5 ATR, korekta przy EMA9, wybicie poprzednich ekstremów'},
                {'Strategia':'EMA TREND','Warunki':'EMA9/21/50 we właściwym kierunku, cena nad/pod EMA9, RSI LONG 47–70 / SHORT 30–53'},
                {'Strategia':'LIQUIDITY SWEEP','Warunki':'Fałszywe wybicie lokalnego ekstremum o 0,05 ATR i powrót świecy do zakresu'},
                {'Strategia':'BREAKOUT RETEST','Warunki':'Wybicie dawnego poziomu, powrót i zamknięcie po właściwej stronie'},
                {'Strategia':'EMA PULLBACK','Warunki':'Trend EMA, korekta do EMA21, następnie świeca potwierdzająca'},
                {'Strategia':'VOLATILITY BREAKOUT','Warunki':'Wcześniejsza kompresja zakresu i silne wybicie z konsolidacji'},
                {'Strategia':'RANGE REJECTION (SHADOW)','Warunki':'Odrzucenie granicy konsolidacji, RSI i miejsce do jej środka; tylko badanie'}
            ]),hide_index=True,width="stretch")
            st.caption('Każdy kandydat przechodzi koszty, RR, przeszkody oraz '
                       'MTF. AUTO PAPER może dopuścić jeden zatwierdzony sygnał po MTF, przy braku konfliktu. '
                       'To nie jest potwierdzona przewaga statystyczna.')


with news_tab:
    st.subheader('📰 RADAR MAKRO — OFICJALNE ŹRÓDŁA FED / BLS / BEA')
    st.caption('Oficjalne RSS FED/BLS/BEA automatycznie co 15 minut; '
               'kalendarz BLS co godzinę, gdy aplikacja otwarta. '
               'GPT nie jest odpalany automatycznie przez ten przełącznik.')
    if st.button('🌐 ODŚWIEŻ WIADOMOŚCI I KALENDARZ TERAZ',type='primary',
                 key='fetch_official_news'):
        refresh_news_state(st.session_state,force=True,
            fetch_news=lambda:fetch_headlines(timeout=2),
            fetch_calendar=lambda:fetch_bls_schedule(timeout=4))
    st.caption('Stan automatycznego radaru: '+str(st.session_state.get('_news_status','NIE URUCHOMIONO'))+
               ' | RSS UTC: '+str(st.session_state.get('_news_read_utc','BRAK'))+
               ' | kalendarz UTC: '+str(st.session_state.get('_calendar_success_utc','BRAK'))+
               ' | BLS: '+('OK' if calendar_is_current(st.session_state) else 'NIEDOSTĘPNY'))
    if st.session_state.get('_news_read_utc'):
        st.caption('Ostatni udany/podjęty skan źródeł (UTC): '+st.session_state['_news_read_utc'])
    if st.session_state.get('_calendar_source') in ('BLS_VERIFIED_SNAPSHOT_NOT_LIVE','BLS_VERIFIED_MANUAL_NOT_LIVE'):
        st.warning('⚠️ KALENDARZ BLS — ZWERYFIKOWANA KOPIA, NIE LIVE. '+
                   'Wygasa UTC: '+str(st.session_state.get('_calendar_expires_utc'))+
                   '. Po wygaśnięciu nowe PAPER będzie zablokowane, '
                   'jeśli BLS nadal nie odpowie.')
        try:
            end=datetime.fromisoformat(str(st.session_state.get('_calendar_expires_utc') or ''))
            if end.tzinfo is not None and timedelta(0) < end-datetime.now(timezone.utc) <= timedelta(hours=48):
                st.error('🕒 KALENDARZ BLS: kończy się ważność zweryfikowanej kopii w ciągu 48 godzin. Odśwież z oficjalnego źródła.')
        except ValueError:
            st.error('Niepoprawna data wygaśnięcia BLS.')
    events=st.session_state.get('_macro_calendar',[])
    is_blocked,notice=macro_blackout(events)
    (st.error if is_blocked else st.info)(notice)
    if st.session_state.get('_calendar_error'):
        st.warning('Kalendarz BLS niedostępny: '+st.session_state['_calendar_error']+'. Nie potwierdzamy braku ważnych publikacji.')
    if events:
        upcoming=[{'Data UTC':e['data_utc'].isoformat(),'Wydarzenie':e['wydarzenie']}
            for e in events if e['data_utc']>=datetime.now(timezone.utc)-pd.Timedelta(hours=2)]
        st.markdown('#### Kalendarz BLS — najbliższe wydarzenia')
        st.dataframe(pd.DataFrame(upcoming[:20]),width="stretch",hide_index=True)
    news=st.session_state.get('_headlines',[])
    if news:
        st.markdown('#### Najnowsze nagłówki')
        st.dataframe(pd.DataFrame(news[:45]),width="stretch",hide_index=True,
            column_config={'url':st.column_config.LinkColumn('Oficjalny link')})
    else:
        st.info('Nie pobrano oficjalnych wiadomości. Sprawdź AUTO RADAR '
                'i błędy źródeł; nie pokazuję fikcyjnych nagłówków.')
    if st.session_state.get('_news_feed_errors'):
        with st.expander('Niedostępne źródła RSS (uczciwy status)'):
            st.json(st.session_state['_news_feed_errors'])
    with st.expander('🤖 GPT-5.4 HIGH — wyjaśnij dane + oficjalne nagłówki (płatne, ręcznie)'):
        st.caption('Nagłówki to niezweryfikowane przez GPT dane z zewnętrznych stron; mogą zawierać błędy. AI nie zna niepodanych wyników publikacji.')
        q=st.text_area('Pytanie badawcze',value='Jakie ryzyka makro i warunki WAIT wynikają z DOSTARCZONYCH wiadomości i świec?',key='macro_ai_question')
        if st.button('🧠 ANALIZUJ NEWS + WYKRES — OPENAI',key='macro_ai_button'):
            if not openai_api_key:st.error('Brak klucza OpenAI API w Secrets.')
            else:
                context=dict(st.session_state.get('ai_context') or {})
                context['news_untrusted_external']=[{'title':x['tytuł'],'published_utc':x['data_utc'],
                    'source':x['źródło'],'url':x['url']} for x in news[:12]]
                context['calendar_BLS']=[{'event':x['wydarzenie'],'datetime_utc':x['data_utc'].isoformat()} for x in events[:12]]
                context['not_live_when_missing']=not bool(st.session_state.get('ai_context'))
                st.session_state['_ai_busy']=True
                with st.spinner('🧠 OpenAI analizuje dostarczone wiadomości i świece...'):
                    try:
                        reply=manual_ai_request(q,context)
                    finally:
                        st.session_state['_ai_busy']=False
                st.session_state['_ai_messages']=append_message(
                    st.session_state.get('_ai_messages'),"user",q,
                    context.get('last_closed_utc'))
                st.session_state['_ai_messages']=append_message(
                    st.session_state['_ai_messages'],"assistant",reply,
                    context.get('last_closed_utc'))
                st.write(reply)
                st.caption('Pełna historia tej rozmowy pozostaje w zakładce 🤖 CZAT AI.')


with reports_tab:
    render_cloud_gap_audit(remote_paper_view_enabled,secret)
    render_wave_fiveyear_report()
    render_cloud_wave_ae_replay(remote_paper_view_enabled,secret)
    render_fokus_3f_research(remote_paper_view_enabled,secret)
    render_wave_reversal_research()
    render_wave_intelligence2()
    st.subheader('📈 FOKU$ LAB — PORÓWNAJ 6 STRATEGII PO KOSZTACH')
    st.caption('Rejestr badań PAPER. Chronologiczny holdout 70/30 + kroczące przedziały. Żaden wynik nie jest obietnicą zysku.')
    with st.expander('🧪 PAPER v3 — POZYCJE DEMO, ZDARZENIA I RAPORT DZIENNY/TYGODNIOWY',expanded=True):
        st.info('To wyłącznie symulowane pozycje PAPER v3 z Capital.com DEMO. PENDING nie jest wejściem; OPEN to wejście odtworzone z OPEN następnej ZAMKNIĘTEJ świecy. Starsze v2 i CSV są oddzielne. Brak prawdziwych zleceń.')
        try:
            paper_db=paper_view_db()
            ensure_paper_v3(paper_db)
            if remote_paper_view_enabled():
                render_periodic_archive_ui(
                    st.session_state.get('_paper_remote_periodic_audit') or {},
                    widget_scope="reports")

            if remote_paper_view_enabled():
                st.success(f"☁️ REMOTE PAPER: checkpoint worker version {st.session_state.get('_paper_remote_version','BRAK')}. Statystyki pochodzą z bazy workera, nie z lokalnego SQLite.")
                meta=st.session_state.get('_paper_remote_meta') or {}
                latest=meta.get('last_scan_utc')
                if latest:
                    st.caption(f"Ostatnie zakończone uruchomienie workera UTC: {latest}. Źródło {meta.get('source','BRAK')}; TF {meta.get('timeframe','BRAK')}.")
                    try:
                        lag=(pd.Timestamp.now(tz='UTC')-pd.Timestamp(latest)).total_seconds()/60
                        if lag>15:
                            st.warning(f"⚠️ Ostatni checkpoint workera ma {lag:.0f} minut. Nie zakładam, że skaner teraz działa.")
                    except (ValueError,TypeError):
                        st.warning("Nieznany format czasu ostatniego skanu workera.")
                else:
                    st.warning("Brak potwierdzonego skanu workera w chmurze. Cloud jest skonfigurowany, ale skaner mógł jeszcze nigdy nie wystartować.")
                render_research_readiness(
                    meta,
                    st.session_state.get('_paper_remote_wave_state') or {},
                    st.session_state.get('_paper_remote_candle_backfill') or {})
                render_wave_ae_forward_status(
                    st.session_state.get('_paper_remote_wave_ae_state') or {},
                    st.session_state.get('_paper_remote_wave_ae_report') or {},
                    meta)
                with st.expander('🌊 WAVE SHADOW — ZAPIS PO KAŻDEJ M15 (BEZ HANDLU)',expanded=False):
                    state=st.session_state.get('_paper_remote_wave_state') or {}
                    report=st.session_state.get('_paper_remote_wave_report') or {}
                    wstatus=meta.get('wave_shadow_status','BRAK WERSJI')
                    st.caption('Status workera: '+str(wstatus)+
                               ' | Ostatnia zamknięta M15 UTC: '+
                               str(state.get('last_closed_utc','BRAK')))
                    if not state:
                        st.info('Brak WAVE SHADOW w checkpointcie. '
                                'Scalony kod GitHub nie oznacza jeszcze '
                                'wdrożenia nowego workera na Northflank.')
                    else:
                        st.info('Zdarzenia w ograniczonym archiwum: **'+
                            str(len(state.get('events',[])))+
                            '**; zebrane na nowych świecach FORWARD: **'+
                            str(report.get('forward_events',0))+
                            '**; rozliczone warunki ruchu: **'+
                            str(report.get('resolved_conditions',0))+'**.')
                        if 'invalidated_conditions' in report:
                            st.caption(
                                'Audyt warunków (nie są to niezależne transakcje): '
                                f"ROZLICZONE {report.get('resolved_conditions',0)} | "
                                f"UNIEWAŻNIONE {report.get('invalidated_conditions',0)} | "
                                f"OCZEKUJĄCE {report.get('pending_conditions',0)}."
                            )
                            invalid_reasons=report.get('invalidated_by_reason') or {}
                            if invalid_reasons:
                                st.caption('Przyczyny unieważnienia: '+
                                           ', '.join(f'{k}: {v}' for k,v in
                                                     sorted(invalid_reasons.items())))
                            cohorts=report.get('by_origin_side') or {}
                            if cohorts:
                                cohort_rows=[{'Grupa':key,
                                              'Formacje':val.get('events',0),
                                              'Rozliczone':val.get('resolved_conditions',0),
                                              'Unieważnione':val.get('invalidated_conditions',0),
                                              'Oczekujące':val.get('pending_conditions',0)}
                                             for key,val in sorted(cohorts.items())]
                                st.dataframe(pd.DataFrame(cohort_rows),
                                             width="stretch",hide_index=True)
                        st.warning('To badanie, NIE niezależnie skalibrowane '
                                   'prawdopodobieństwo ani nowe decyzje AUTO. '
                                   'Początkowy BACKFILL pozostaje odróżniony '
                                   'od przyszłych zdarzeń FORWARD.')
                        render_wave_forward_comparison(state)
                        observations=state.get('events') or []
                        if observations:
                            audit_rows=[{
                                'Sygnał UTC':e.get('signal_utc'),
                                'Origin':e.get('origin'),
                                'Wersja':e.get('strategy_version'),
                                'Side':e.get('side'),
                                'Fale':e.get('wave_count'),
                                'Formacja':e.get('pattern'),
                                'Potwierdzenie':e.get('confirmation'),
                                'Rozliczone warunki':sum(
                                    v.get('status')=='CLOSED' for v in
                                    (e.get('outcomes') or {}).values()),
                                'Unieważnione warunki':sum(
                                    str(v.get('status','')).startswith('INVALIDATED_')
                                    for v in (e.get('outcomes') or {}).values()),
                                'Oczekujące warunki':9-sum(
                                    v.get('status')=='CLOSED' or
                                    str(v.get('status','')).startswith('INVALIDATED_')
                                    for v in (e.get('outcomes') or {}).values()),
                                'Id':e.get('event_id'),
                            } for e in observations]
                            st.dataframe(pd.DataFrame(audit_rows[-80:]),
                                         width="stretch",hide_index=True)
                            st.download_button('⬇️ WAVE SHADOW — ARCHIWUM CSV',
                                data=pd.DataFrame(audit_rows).to_csv(
                                    index=False).encode('utf-8-sig'),
                                mime='text/csv',
                                file_name='FOKUS_WAVE_SHADOW_ARCHIWUM.csv',
                                key='wave_shadow_archive_export')
                        groups=report.get('groups') or {}
                        if groups:
                            group_rows=[{'Konfiguracja':key,**val}
                                        for key,val in groups.items()]
                            st.dataframe(pd.DataFrame(group_rows),
                                         width="stretch",hide_index=True)
                candidates=st.session_state.get('_paper_remote_candidates') or []
                worker_news=st.session_state.get('_paper_remote_news') or {}
                with st.expander('📰 NEWS RADAR WORKERA (BEZ PRZEGLĄDARKI)'):
                    st.caption('Oficjalne RSS FED/BLS/BEA zbierane przez GitHub workera '
                               'co około 15 minut, jeśli worker rzeczywiście się uruchamia. '
                               'To nie jest osobna płatna analiza GPT.')
                    st.write('Status:',worker_news.get('status','NIEURUCHOMIONY'),
                             '| Ostatni odczyt UTC:',
                             worker_news.get('last_fetch_utc','BRAK'))
                    if worker_news.get('headlines'):
                        st.dataframe(pd.DataFrame(worker_news['headlines'][:15]),
                            hide_index=True,width="stretch")
                    if worker_news.get('errors'):
                        st.json(worker_news['errors'])
                with st.expander('📅 OFICJALNY KALENDARZ FED + BEA (WATCH, NIE PEŁNA OCHRONA)',expanded=True):
                    macro=st.session_state.get('_paper_remote_macro_watch') or {}
                    st.caption('Odczyt UTC: '+str(macro.get('asof_utc','BRAK'))+
                               ' | Zakres: '+str(macro.get('coverage','BRAK')))
                    st.warning('Brak pozycji na liście NIE oznacza braku wydarzeń. '
                               'BLS, Census, Treasury, ISM i niespodziewane komunikaty '
                               'nie są tutaj kompletnie monitorowane. '
                               'Obecna bramka PAPER pozostaje zależna od osobnego BLS.')
                    if macro.get('sources'):
                        st.json(macro['sources'])
                    if macro.get('events'):
                        st.dataframe(pd.DataFrame(macro['events'][:30]),
                                     hide_index=True,width="stretch")
                    else:
                        st.info('Brak zweryfikowanych dat FED/BEA — źródło może być niedostępne.')
                    if macro.get('errors'):
                        st.error('Niepełny odczyt urzędowy: '+str(macro['errors']))
                with st.expander('🎯 6 STRATEGII — GŁOSY PRZED I PO MTF (OSTATNI SKAN)',expanded=True):
                    audit=st.session_state.get('_paper_remote_vote_audit') or {}
                    stamp=audit.get('candle_utc')
                    st.caption('Świeca UTC: '+str(stamp or 'BRAK')+
                               ' | Decyzja workera: '+str(audit.get('decision','BRAK')))
                    if audit.get('rows'):
                        wrows=[{'Setup OHLC':x.get('raw','WAIT'),
                                'Po filtrze MTF':x.get('after_mtf','WAIT'),
                                'Strategia':x.get('strategy','')} for x in audit['rows']]
                        wc=vote_summary(wrows)
                        st.info(f"🗳️ Ostatni zapis WORKERA: **{wc['label']}** "
                                f"po MTF / przed MTF | LONG {wc['long']} | SHORT {wc['short']} | "
                                f"MTF veto {wc['vetoed']} | "
                                f"konflikt: {'TAK' if wc['conflict'] else 'NIE'}")
                        st.dataframe(pd.DataFrame(audit['rows']).rename(columns={
                            'strategy':'Strategia','raw':'Sygnał OHLC',
                            'after_mtf':'Po filtrze MTF','reason':'Powód'}),
                            hide_index=True,width="stretch")
                        stage_rows=audit.get('progress') or []
                        if stage_rows:
                            st.markdown('**Przesłanki workera: strategia + 0/3–3/3**')
                            st.dataframe(pd.DataFrame([{
                                'Strategia':p.get('strategy',''),
                                'Etap':p.get('progress','0/3'),
                                'Kierunek':p.get('side','BRAK'),
                                'Kontekst':p.get('criteria',[{},{}])[0].get('ok'),
                                'Warunek 2':p.get('criteria',[{},{}])[1].get('ok'),
                                'Zatwierdzone':p.get('criteria',[{},{},{}])[2].get('ok'),
                                'Powód':p.get('reason','')} for p in stage_rows]),
                                hide_index=True,width="stretch")
                        if audit.get('mtf'):
                            st.dataframe(pd.DataFrame(audit['mtf']).rename(columns={
                                'timeframe':'Interwał','trend':'Trend',
                                'ready':'Gotowy','reason':'Wyjaśnienie',
                                'candle_utc':'Świeca UTC'}),
                                hide_index=True,width="stretch")
                        watch=audit.get('watch') or {}
                        if watch.get('side') in ('LONG','SHORT'):
                            st.info('👀 Ostatni WORKER: **OBSERWUJ '+
                                    str(watch['side'])+'** ('+
                                    str(watch.get('score',0))+'/6) — '+
                                    str(watch.get('reason',''))+
                                    ' To tylko kierunek obserwacyjny, NIE transakcja PAPER.')
                        elif watch.get('side')=='WAIT':
                            st.caption('👀 Ostatni WORKER: OBSERWUJ WAIT — '+
                                       str(watch.get('reason','Brak kierunku.')))
                        st.caption('To ostatnia ZAPISANA diagnoza, nie stan live. '
                                   'Przy braku świeżego skanu wynik może być przestarzały.')
                    else:
                        st.warning('Historyczny checkpoint nie zawiera sześciu głosów. '
                                   'Nowy zapis powstanie dopiero po świeżym skanie workera.')
                with st.expander('🧠 SAMOUCZENIE — NIEZALEŻNE WYNIKI 6 STRATEGII (SHADOW)',expanded=True):
                    learned=st.session_state.get('_paper_remote_shadow_report') or {}
                    st.caption('Każda strategia ma osobną chronologiczną symulację '
                               'z zamkniętych M1, z kosztami spreadu i poślizgu. '
                               'To nie jest brokerowy wynik ani pewny zysk. '
                               'AUTO może zastosować ranking wyników tylko wtedy, '
                               'gdy WSZYSTKIE zatwierdzone metody mają >=100 '
                               'zakończonych prób i dodatnią dolną granicę 95% R '
                               'w ostatnich 30% próby. Inaczej wybiera MARKET DNA + RR.')
                    if learned.get('strategies'):
                        st.dataframe(pd.DataFrame(learned['strategies']).rename(columns={
                            'strategy':'Strategia','closed':'Prób zakończonych',
                            'train':'Wcześniejsze 70%','holdout':'Ostatnie 30%',
                            'win_rate_pct':'Trafność % (SHADOW)',
                            'mean_r_holdout':'Średni R ostatnie',
                            'lower95_r_holdout':'Dolny 95% R',
                            'eligible':'Może być użyta',
                            'invalidated':'Unieważnione'}),
                            hide_index=True,width="stretch")
                        if learned.get('leader'):
                            st.info('Lider badania SHADOW: '+str(learned['leader'])+
                                ' — wynik eksperymentalny, nie obietnica zysku.')
                        else:
                            st.warning('Niewystarczająca liczba wiarygodnych '
                                       'prób do uczenia wyboru. AUTO nadal '
                                       'wybiera według reżimu rynku i RR.')
                    else:
                        st.info('Nowe próby SHADOW zaczną się zapisywać po '
                                'kolejnych skanach Northflank w trybie AUTO.')
                with st.expander('📊 AUDYT LOGIKI — JAK CZĘSTO BOT WYKRYWA SETUP LONG / SHORT?',expanded=True):
                    frequency=summarize_entry_frequency(candidates)
                    n=frequency['scans']
                    st.caption('Prawdziwe odczyty workera z OSTATNICH maksymalnie 120 '
                               'unikalnych, zakończonych świec M1. '
                               'To nie są transakcje, prawdopodobieństwo '
                               'wygranej ani backtest OOS.')
                    if n:
                        a,b,c,d=st.columns(4)
                        a.metric('Zapisane skany M1',n)
                        b.metric('Jakikolwiek setup (RAW)',
                                 f"{frequency['raw_scans']}/{n}")
                        c.metric('Przynajmniej 1 po MTF',
                                 f"{frequency['approved_scans']}/{n}")
                        d.metric('Kandydat bez globalnej blokady',
                                 f"{frequency['unblocked_decision_scans']}/{n}")
                        st.caption('Okres UTC: '+str(frequency['first_utc'])+
                                   ' — '+str(frequency['last_utc'])+
                                   '. Skany z błędami pobierania mogą nie '
                                   'znaleźć się w archiwum, więc te liczby '
                                   'NIE są częstością na wszystkich minutach rynku.')
                        st.caption('W całym oknie: bez surowego LONG/SHORT '+str(
                                   frequency['raw_wait_scans'])+
                                   ' skanów; veto MTF dla co najmniej jednego '
                                   'sygnału w '+str(frequency['vetoed_signal_scans'])+
                                   ' skanach; konflikt surowych LONG/SHORT w '+str(
                                   frequency['conflict_scans'])+
                                   ' skanach; kandydat końcowy z blokadą globalną: '+
                                   str(frequency['gated_decision_scans'])+
                                   '. Kandydat bez blokady nie oznacza PAPER OPEN.')
                        st.dataframe(pd.DataFrame(frequency['by_strategy']),
                                     hide_index=True,width="stretch")
                        if frequency['global_gate_reasons']:
                            st.caption('Najczęstsze blokady GLOBALNE (liczba skanów): '+
                                       ', '.join(f"{k}: {v}" for k,v in
                                       frequency['global_gate_reasons'][:6]))
                        if frequency['waiting_reasons']:
                            st.caption('Najczęstsze przyczyny WAIT strategii '
                                       '(liczone osobno dla każdej metody): '+
                                       '; '.join(f"{k} — {v}" for k,v in
                                       frequency['waiting_reasons'][:6]))
                        st.caption('Pełne przyczyny WAIT zapisane w '+
                                   str(frequency['audit_complete_scans'])+
                                   '/'+str(n)+' skanach, etapy 2/3 i 3/3 '+
                                   'w '+str(frequency['stage_complete_scans'])+
                                   '/'+str(n)+'. Wcześniejsze wpisy nie mają '
                                   'tak szczegółowej diagnostyki. '
                                   'LIQUIDITY SWEEP jest strategią odwrócenia, '
                                   'a obecny MTF wymaga zgodnego trendu; '
                                   'nie poluzowuję go automatycznie.')
                    else:
                        st.warning('Brak poprawnego archiwum skanów. Nie podam '
                                   'zmyślonych częstotliwości. Sprawdź '
                                   'checkpoint workera w STATUS/API.')
                with st.expander('🧪 MTF — CZY ODRZUCONE WEJŚCIA BYŁY LEPSZE? (FORWARD SHADOW)',expanded=True):
                    study=st.session_state.get('_paper_remote_mtf_veto_report') or {}
                    if not study or study.get('status')!='FORWARD_ONLY_OBSERVATIONAL_NOT_TRADEABLE':
                        st.info('Brak nowego rozliczenia SHADOW. Pierwsze wyniki '
                                'pojawią się dopiero po nowych, zweryfikowanych '
                                'sygnałach i kolejnych 20 zamkniętych M1.')
                    else:
                        st.caption('Nie odtwarzam brakujących wejść ze starego CSV. '
                                   'Każdy NOWY surowy setup LONG/SHORT z rzeczywistym '
                                   'SL/TP trafia do kohorty MTF PASSED lub VETOED '
                                   'na podstawie decyzji znanej już przy sygnale. '
                                   'Następna zamknięta M1 ujawnia hipotetyczną '
                                   'cenę OPEN; wyjście jest liczone po spreadzie '
                                   'i poślizgu 0,25 pkt na stronę. '
                                   'To NIE są transakcje ani dowód zyskowności.')
                        a,b,c,d=st.columns(4)
                        a.metric('Nowe surowe setupy',study.get('started',0))
                        b.metric('Rozliczone SHADOW',study.get('closed',0))
                        c.metric('Jeszcze aktywne',study.get('active',0))
                        d.metric('Unieważnione',study.get('invalidated',0))
                        st.caption('Luki w nowych M1: '+str(study.get('gaps',0))+
                                   ' | Sygnały pominięte z powodu globalnych '
                                   'blokad: '+str(study.get('skipped_blocked',0))+
                                   ' | Zajęte sloty strategii: '+
                                   str(study.get('skipped_busy',0))+
                                   ' | Ostatnia świeca UTC: '+
                                   str(study.get('last_candle_utc') or 'BRAK'))
                        table=pd.DataFrame(study.get('groups') or [])
                        if not table.empty:
                            st.dataframe(table.rename(columns={
                                'strategy':'Strategia','mtf':'Filtr MTF',
                                'closed':'Zamknięte','wins':'P&L dodatni',
                                'win_rate_pct':'Trafność %',
                                'sum_pts':'Suma pkt','mean_pts':'Średnio pkt',
                                'mean_r':'Średnio R'}).drop(
                                    columns=['research_only'],errors='ignore'),
                                width="stretch",hide_index=True)
                        st.warning('UWAGA: kohorty PASSED i VETOED nie są '
                                   'losowo dobrane; różnice mogą wynikać z '
                                   'warunków rynku, nie tylko działania MTF. '
                                   'Minimum 100 rozliczeń na kohortę to dopiero '
                                   'próg eksploracyjny, nie potwierdzenie przewagi. '
                                   'Wyniki nie zmieniają PAPER ani progu 3/3.')
                with st.expander('🔬 PORÓWNANIE POZIOMÓW — EMA LEGACY vs SWING (SHADOW)',expanded=True):
                    ab=obstacle_ab_frequencies(candidates)
                    n=ab['audited_scans']
                    if not n:
                        st.info('Brak zapisanych porównań. Po wdrożeniu '
                                'worker zbierze je na nowych, zamkniętych M1. '
                                'Nie odtwarzam wcześniejszych sygnałów '
                                'z niepełnego eksportu transakcji.')
                    else:
                        st.caption('Ostatnie '+str(n)+' sprawdzonych skanów M1 '
                                   '(maksymalnie 120). Dla EMA TREND i '
                                   'EMA PULLBACK liczę, ile razy obecny '
                                   'filtr odrzucił setup przez bliski poziom, '
                                   'a wariant z potwierdzonymi swingami '
                                   'wskazałby hipotetyczny LONG/SHORT. '
                                   'To NIE jest historia transakcji.')
                        st.dataframe(pd.DataFrame(ab['rows']).rename(columns={
                            'strategy':'Strategia','scans':'Skanów z danymi',
                            'legacy_room_veto':'Odrzucił stary poziom',
                            'swing_unlocked_raw':'SWING odblokował surowy',
                            'swing_after_mtf':'SWING przeszedł MTF',
                            'swing_with_all_gates':'SWING bez globalnych blokad'}),
                            hide_index=True,width="stretch")
                        st.warning('Wszystkie te sygnały są tylko BADANIEM. '
                                   'Sygnał, który przeszedł MTF i globalne '
                                   'bramki, NIE jest jeszcze dowodem '
                                   'przewagi, zysku ani OPEN PAPER. '
                                   'Najpierw rozliczamy wariant SWING na '
                                   'nowych świecach i po kosztach.')
                with st.expander('🔎 ARCHIWUM RADARU — SUROWE SYGNAŁY I POWODY BLOKAD',expanded=True):
                    st.caption('Nie są to pozycje PAPER ani zweryfikowane typy. Zapis z workera '
                               'na kolejnych zamkniętych świecach, również gdy decyzją jest WAIT.')
                    if candidates:
                        rows=[]
                        for item in reversed(candidates[-30:]):
                            votes=item.get('raw_candidates') or []
                            rows.append({
                                'Świeca UTC':item.get('candle_utc'),
                                'Decyzja':item.get('decision'),
                                'Kandydaci surowi':', '.join(
                                    v.get('direction','')+' '+v.get('strategy','') for v in votes) or 'BRAK',
                                'Blokady':', '.join(item.get('blockers') or []) or 'BRAK',
                            })
                        st.dataframe(pd.DataFrame(rows),hide_index=True,width="stretch")
                    else:
                        st.info('Brak zapisanej historii kandydatów — worker uzupełni ją przy następnym poprawnym skanie.')
                auto_ai=st.session_state.get('_paper_remote_auto_ai') or {}
                cloud_meta=st.session_state.get('_paper_remote_meta') or {}
                with st.expander('⚙️ AKTYWACJA AUTO GPT / FED / BEA (STATUS WORKERA)',expanded=True):
                    if cloud_meta.get('auto_gpt_enabled'):
                        if cloud_meta.get('auto_gpt_configured'):
                            st.success('AUTO GPT: AKTYWOWANY i klucz GitHub dostępny. '
                                       'Odpowiedzi powstaną dopiero przy odpowiednich zamkniętych świecach.')
                        else:
                            st.error('AUTO GPT: WŁĄCZONY, ale brak OPENAI_API_KEY w GitHub Actions Secrets.')
                    else:
                        st.warning('AUTO GPT: WYŁĄCZONY w ostatnim checkpointcie workera. '
                                   'Sprawdź GitHub Variables / uruchomienie najnowszej wersji.')
                    st.caption('Ostatni status GPT: '+str(cloud_meta.get('auto_gpt_last_status','BRAK'))+
                               ' | FED: '+str(cloud_meta.get('macro_fed_status','UNKNOWN'))+
                               ' | BEA: '+str(cloud_meta.get('macro_bea_status','UNKNOWN')))
                    st.caption('Limity automatycznego GPT to LICZBA wywołań, nie limit kwotowy. '
                               'Brak nowych cen lub zamknięty rynek oznacza brak nowych analiz.')
                if auto_ai:
                    with st.expander('🤖 AUTOMATYCZNY GPT — OSTATNIA ANALIZA WORKERA (PAPER)'):
                        st.caption(f"Status: {auto_ai.get('status','BRAK')} | Model: {auto_ai.get('model','BRAK')} | Dzisiaj: {auto_ai.get('daily_calls',0)} wywołań | Miesiąc: {auto_ai.get('monthly_calls',0)} wywołań")
                        st.caption(f"Ostatnia analiza UTC: {auto_ai.get('last_report_utc','BRAK')} | Świeca: {auto_ai.get('last_report_candle','BRAK')} | Sygnał: {auto_ai.get('last_action','BRAK')}")
                        st.markdown(auto_ai.get('last_report') or 'Brak zapisanego komentarza GPT. Sprawdź opt-in, klucz workera i limity wywołań.')
                        st.caption('AI komentuje dane DEMO; nie widzi screenshotu, nie składa zleceń i nie omija blokad. Limity wywołań nie są limitem kwotowym faktury.')
                else:
                    st.caption('🤖 Automatyczny GPT: brak zapisanych analiz. Domyślnie wyłączony; wymaga osobnego klucza i opt-in w GitHub Actions.')
            else:
                st.caption('Lokalna historia PAPER v3; w Streamlit Cloud może zniknąć podczas redeploy.')
            all_positions=[p for p in recent_positions(paper_db,200)
                if p['source']=='Capital.com DEMO REST' and p['epic']==instrument]
            # Self-updating SHADOW learning: derived only from CLOSED v3 records.
            # Never retune production thresholds from this small biased sample.
            with st.expander('🧠 UCZENIE NA BŁĘDACH — WYNIKI STRATEGII (SHADOW)',expanded=True):
                ranking=strategy_scorecard(paper_db,epic=instrument)
                st.caption('Każda transakcja policzona raz po zamknięciu. Train/holdout 70/30, '
                           'oddzielnie FIXED/ADAPTIVE. To nie dowód przewagi ani automatyczna zmiana decyzji.')
                if ranking['strategies']:
                    rows=[]
                    for row in ranking['strategies']:
                        rows.append({
                            'Strategia':row['strategy'],'Wyjście':row['exit_policy'],
                            'Zamknięte':row['total'],
                            'Train suma pkt':row['train']['sum_pts'],
                            'Holdout n':row['holdout']['n'],
                            'Holdout suma pkt':row['holdout']['sum_pts'],
                            'Holdout średnio pkt':row['holdout']['mean_pts'],
                            'Dolna granica trafień 95%':row['holdout']['win_rate_lower95_pct'],
                            'Ocena':row['shadow_priority']})
                    st.dataframe(pd.DataFrame(rows),hide_index=True,width="stretch")
                    if ranking['closed_positions']<100:
                        st.warning('Wciąż mała próba. Do wstępnej selekcji potrzebujemy '
                                   'co najmniej 100 zamkniętych PAPER na strategię/politykę.')
                else:
                    st.info('Brak zakończonych PAPER v3 — bot nie ma z czego się uczyć.')
            # PDF Quant Master (26.11.2026): independent, READ-ONLY
            # report from existing closed AUTO v3 ledger. It never alters
            # broker orders, signals, worker gates, original chart or PAPER.
            render_quant_master_research(paper_db, epic=instrument)
            if remote_paper_view_enabled():
                with st.expander('🔮 PROGNOZA CENY NASTĘPNEJ ŚWIECY — KONTROLA BŁĘDÓW (SHADOW)',expanded=True):
                    forecasts=st.session_state.get('_paper_remote_forecasts') or {}
                    metrics=forecast_metrics(forecasts)
                    st.write('Status:',metrics['status'], '| Ocenione:',metrics['observations'],
                             '| Model:',metrics['model'])
                    st.caption('MAE '+str(metrics['mae'])+
                               ' pkt vs naiwny brak zmiany: '+str(metrics['baseline_mae'])+
                               ' pkt; kierunek trafiony '+str(metrics['direction_accuracy_pct'])+
                               '%. Brak gwarantowanej pewności i brak wpływu na PAPER.')
                    pending=forecasts.get('pending')
                    if pending:
                        st.info('Prognoza SHADOW utworzona na zamkniętej świecy '+
                            str(pending.get('at_utc'))+'; cena następnego zamknięcia: '+
                            str(pending.get('predicted'))+' (tylko badanie).')
                    if not metrics['observations']:
                        st.warning('Brak rozliczonych kolejnych świec; to NIE jest '
                                   'potwierdzona prognoza.')
            days,weeks,summary=daily_weekly(paper_db,epic=instrument)
            x1,x2,x3,x4=st.columns(4)
            x1.metric('Zamknięte PAPER v3',summary['liczba'])
            x2.metric('Skuteczność P&L > 0',
                f"{summary['win_rate_pct']:.1f}%" if summary['win_rate_pct'] is not None else 'BRAK')
            x3.metric('Suma po kosztach',f"{summary['suma_pkt']:+.2f} pkt")
            x4.metric('Max obsunięcie',f"{summary['max_drawdown_pkt']:.2f} pkt")
            if summary['liczba']:
                st.caption(
                    f"Średni wynik: {summary['expectancy_pkt']:+.3f} pkt | "
                    f"średnie R: {summary['avg_R']:+.3f} | "
                    f"Profit factor: {summary['profit_factor'] if summary['profit_factor'] is not None else 'BRAK MIARODAJNEJ STRATY'}")
            if summary['liczba']<30:
                st.warning('Mała próba (<30 zamkniętych PAPER v3) — NIE ma dowodu rentowności.')
            policy_stats=performance_by_policy(paper_db,epic=instrument)
            if policy_stats:
                st.markdown('**📊 WYNIKI WEDŁUG POLITYKI WYJŚCIA — FIXED / ADAPTIVE**')
                st.dataframe(pd.DataFrame(policy_stats),hide_index=True,width="stretch")
                st.caption('To odrębne zbiory transakcji; bez testu na identycznych '
                           'sygnałach nie porównuj ich jako dowodu przewagi ADAPTIVE.')
            st.download_button('💾 POBIERZ PEŁNY BACKUP PAPER v3 (JSON, bez sekretów)',
                data=json.dumps(dump_state(paper_db),ensure_ascii=False,
                    indent=2).encode('utf-8'),
                file_name='FOKUS_PAPER_V3_BACKUP.json',
                mime='application/json',key='paper_full_json_backup',
                help='Obejmuje pełne pozycje i zdarzenia z aktualnego źródła: remote albo lokalne. To kopia wrażliwej historii inwestycyjnej — przechowuj prywatnie.')
            if all_positions:
                st.markdown('**Pozycje PENDING / OPEN / CLOSED / INVALIDATED**')
                st.dataframe(pd.DataFrame(all_positions),hide_index=True,width="stretch")
                st.download_button('⬇️ Zapis pozycji PAPER v3 CSV',
                    data=pd.DataFrame(all_positions).to_csv(index=False).encode('utf-8-sig'),
                    file_name='FOKUS_PAPER_V3_POZYCJE.csv',mime='text/csv',key='paper_v3_export')
            else:
                st.caption('Brak pozycji v3 dla tego instrumentu. Po skanie dopiero pełny setup generuje PENDING.')
            rejected=([] if remote_paper_view_enabled() else
                [r for r in recent_scan_decisions(paper_db,200)
                 if r['source']=='Capital.com DEMO REST' and
                    r['epic']==instrument and r['action']=='WAIT'])
            if remote_paper_view_enabled():
                st.caption('Dziennik WAIT z archiwum v2 jest lokalny i nie jest częścią zdalnego checkpointu v3.')
            if rejected:
                with st.expander('⛔ Odrzucone setupy / WAIT — powody i godziny'):
                    st.dataframe(pd.DataFrame(rejected),hide_index=True,
                        width="stretch")
            all_events=[e for e in recent_events(paper_db,200)
                if any(p['trade_id']==e['trade_id'] for p in all_positions)]
            if all_events:
                with st.expander('📑 Dziennik zdarzeń OPEN / SL / TP / TIMEOUT / INVALIDATED'):
                    st.dataframe(pd.DataFrame(all_events),hide_index=True,width="stretch")
            left,right=st.columns(2)
            with left:
                st.markdown('**Raport dzienny (czas Polska)**')
                if not days.empty:st.dataframe(days,hide_index=True,width="stretch")
                else:st.caption('Brak zakończonych transakcji.')
            with right:
                st.markdown('**Raport tygodniowy (czas Polska)**')
                if not weeks.empty:st.dataframe(weeks,hide_index=True,width="stretch")
                else:st.caption('Brak zakończonych transakcji.')
        except (OSError,sqlite3.Error,ValueError,TypeError,RemoteError) as ex:
            st.error('Nie można wyświetlić raportu PAPER v3 / cloud: '+type(ex).__name__)
        alerts_enabled=secret('PAPER_TELEGRAM_ALERTS_ENABLED','false').lower() in ('true','1','yes')
        st.caption('📣 Alerty Telegram: '+('WŁĄCZONE w Secrets' if alerts_enabled else
            'WYŁĄCZONE (domyślnie). Włącz przez PAPER_TELEGRAM_ALERTS_ENABLED=true oraz ustaw token i chat ID w Secrets.'))
        st.caption('Telegram: jedna próba wysłania na event_id. Jeśli żądanie się nie powiedzie, alert może zostać utracony i NIE będzie ponawiany, aby nie tworzyć duplikatów.')

    with st.expander('🧪 CSV M1 — PORÓWNAJ 6 STRATEGII BEZ MTF I Z MTF (OFFLINE)',expanded=True):
        st.info('Reprodukowalny test OFFLINE: w CSV kolumna Time oznacza UTC CZAS ZAMKNIĘCIA świecy M1, nie czas otwarcia. M5/M15/H1 są agregowane z pełnych bloków M1 (nie z odrębnego feedu brokera).')
        if remote_paper_view_enabled():
            st.markdown('**☁️ POBIERZ WŁASNĄ HISTORIĘ M1 Z WORKERA SUPABASE**')
            st.caption('Tylko odczyt zamkniętych świec z Capital.com DEMO, '
                       'które worker już archiwizował. Nie uruchamia skanera, '
                       'nie tworzy pozycji, nie eksportuje haseł ani kluczy.')
            if st.button('📥 ODCZYTAJ DO 5000 M1 Z SUPABASE',
                         key='owner_export_mtf_m1',width="stretch"):
                try:
                    cloud=RemoteCheckpoint(secret('FOKUS_SUPABASE_URL'),
                        secret('FOKUS_SUPABASE_SECRET_KEY'))
                    candles=cloud.fetch_candles(instrument,'MINUTE',limit=5000)
                    if candles.empty:
                        st.session_state.pop('_cloud_m1_research_export',None)
                        st.warning('Brak archiwalnych M1 w Supabase dla tego EPIC. '
                                   'Worker musi zebrać świece.')
                    else:
                        export=research_csv_from_closed_m1(candles)
                        export['epic']=instrument
                        st.session_state['_cloud_m1_research_export']=export
                except (RemoteError,ValueError,TypeError,KeyError) as exc:
                    st.session_state.pop('_cloud_m1_research_export',None)
                    # All RemoteError messages are hand-authored, redacted.
                    st.error('Nie udało się pobrać świec M1: '
                             +type(exc).__name__
                             +((': '+str(exc)) if isinstance(exc,RemoteError)
                               else ' — dane nie spełniają walidacji czasu/OHLC'))
            export=st.session_state.get('_cloud_m1_research_export')
            if export and export.get('epic')==instrument:
                st.info(f"Zapisano do eksportu **{export['count']}** zamkniętych M1: "
                        f"{export['first']} → {export['last']}. "
                        f"Kompletnych H1: **{export['full_h1']}**; "
                        f"przerw ponad minutę: **{export['gaps']}**.")
                if not export['preflight_mtf'] and has_cap and capital_env=='DEMO':
                    st.caption('Alternatywa bez oczekiwania: przeczytaj wcześniejsze '
                               'świece z historycznego endpointu Capital.com DEMO '
                               '(maks. 6 przedziałów; 1000 w API na zapytanie). '
                               'Ręczny odczyt do badań, nie drugi worker.')
                    if st.button('📚 UZUPEŁNIJ STARSZE M1 Z CAPITAL.COM DEMO (TYLKO ODCZYT)',
                                 key='owner_backfill_research_m1',width="stretch"):
                        try:
                            cloud=RemoteCheckpoint(secret('FOKUS_SUPABASE_URL'),
                                secret('FOKUS_SUPABASE_SECRET_KEY'))
                            base=cloud.fetch_candles(instrument,'MINUTE',limit=5000)
                            research_client=CapitalReadOnly(cap_api_key,cap_identifier,
                                cap_password,environment='DEMO')
                            filled=backfill_before_archive(research_client,base,epic=instrument)
                            updated=research_csv_from_closed_m1(filled['frame'])
                            updated['epic']=instrument
                            updated['backfill']=filled
                            st.session_state['_cloud_m1_research_export']=updated
                            export=updated
                            st.success(f"Uzupełniono: {filled['additional']} starszych "
                                       f"M1 w {filled['requests']} zapytaniach DEMO. "
                                       f"Razem {updated['count']} M1 / "
                                       f"{updated['full_h1']} pełnych H1. "
                                       "To wyłącznie lokalny eksport badawczy.")
                            if not filled['overlap_verified']:
                                st.warning('Nie potwierdzono pokrywającej się świecy '
                                           'archiwum/API; to NIE potwierdza zegara '
                                           'do wejść PAPER.')
                        except (FeedError,RemoteError,ValueError,TypeError) as exc:
                            # Never show URL, credentials, HTTP response body
                            # or arbitrary exception text. FeedError messages
                            # are authored and must not include raw requests.
                            st.error('Odczyt starszych świec nie powiódł się: '
                                     +type(exc).__name__+
                                     (' — '+str(exc)[:140]
                                      if isinstance(exc,(FeedError,RemoteError))
                                      else ' — niespójne dane historyczne'))
                if export.get('backfill'):
                    st.caption('Źródło CSV: Supabase + historyczne /prices DEMO '
                               '(ręczny odczyt). Bez zapisu do bazy PAPER.')
                st.download_button('⬇️ POBIERZ CSV M1 UTC CLOSE (TYLKO OHLC + SPREAD)',
                    data=export['csv'],mime='text/csv',
                    file_name='FOKUS_SUPABASE_M1_DEMO_CLOSED.csv',
                    key='owner_download_mtf_m1',width="stretch")
                if export['preflight_mtf']:
                    st.success('Spełnione wstępne warunki długości/70 H1. '
                               'Pobierz CSV i załaduj poniżej do pełnego testu.')
                else:
                    st.warning('Na razie brak >=4600 M1 lub >=70 pełnych H1. '
                               'Wciąż możesz pobrać CSV, lecz test MTF '
                               'potrzebuje dłuższej historii.')
        else:
            st.caption('Aby pobrać M1 prosto z bazy workera, podłącz '
                       'serwerowe FOKUS_SUPABASE_URL i '
                       'FOKUS_SUPABASE_SECRET_KEY w Streamlit Secrets. '
                       'Nie wpisuj kluczy w ten formularz.')
        offline_csv=st.file_uploader('📁 Wybierz historyczny CSV M1 (Time, Open, High, Low, Close, opcjonalnie Spread)',
            type=['csv'],key='offline_mtf_csv',help='Potrzeba 4600–6500 kolejnych minut, w tym >=70 pełnych godzin H1. Długie przerwy mogą wykluczyć raport.')
        c_a,c_b=st.columns(2)
        with c_a:
            offline_spread=st.number_input('Stały spread w teście / zapasowy dla CSV (pkt)',
                min_value=0.0,max_value=10.0,value=0.6,step=0.1,key='offline_mtf_spread')
        with c_b:
            offline_slip=st.number_input('Poślizg na stronę (pkt)',
                min_value=0.0,max_value=5.0,value=0.25,step=0.05,key='offline_mtf_slip')
        offline_spread_mode=st.radio('Model spreadu w teście OFFLINE',
            ['STAŁY','HISTORYCZNY (kolumna Spread w CSV)'],
            key='offline_mtf_spread_mode',horizontal=True)
        offline_spread_choice=('historical' if offline_spread_mode.startswith('HISTORYCZNY')
                               else 'fixed')
        st.caption('⚠️ Stały spread to założenie wpisane powyżej. HISTORYCZNY wymaga kolumny '
                   'Spread z prawdziwymi obserwacjami na zamknięciach świec M1. '
                   'Model używa spreadu ostatniej ZNANEJ świecy przy hipotetycznym wejściu '
                   'i wyjściu na SL/TP, a przy TIMEOUT — spreadu świecy zamknięcia. '
                   'To nadal przybliżenie, nie dane tickowe, rzeczywisty fill ani zysk.')
        if st.button('🔬 TEST OFFLINE: BEZ MTF vs Z MTF — 6 STRATEGII',
                     key='offline_mtf_start',type='primary',width="stretch"):
            if offline_csv is None:
                st.warning('Wybierz CSV M1 z danymi historycznymi.')
            else:
                with st.spinner('Rekonstrukcja 4 interwałów z M1, chronologiczny test PAPER i koszty...'):
                    try:
                        file_bytes=offline_csv.getvalue()
                        file_hash=hashlib.sha256(file_bytes).hexdigest()
                        import io as _io
                        if (offline_spread_choice=='historical' and
                                'Spread' not in pd.read_csv(_io.BytesIO(file_bytes),nrows=0).columns):
                            raise ValueError('Tryb HISTORYCZNY wymaga prawdziwej kolumny Spread w CSV; '
                                             'nie wolno zastępować jej stałą 0,60 pkt.')
                        offline=read_ohlc_csv(_io.BytesIO(file_bytes),default_spread=offline_spread)
                        table,trade_table,counts=compare_mtf_on_m1_csv(
                            offline,spread=offline_spread,slippage=offline_slip,
                            holding=20,split=.70,spread_mode=offline_spread_choice)
                        st.session_state['_csv_mtf_result']={
                            'table':table,'trades':trade_table,'counts':counts,
                            'sha256':file_hash,'size':len(offline),
                            'costs':(offline_spread,offline_slip,offline_spread_choice)}
                    except (ValueError,TypeError,KeyError,OverflowError) as ex:
                        st.session_state.pop('_csv_mtf_result',None)
                        st.error('Nie wykonano raportu CSV MTF: '+str(ex))
        csv_result=st.session_state.get('_csv_mtf_result')
        if csv_result:
            current_file_sha=(hashlib.sha256(offline_csv.getvalue()).hexdigest()
                              if offline_csv is not None else None)
            if (current_file_sha!=csv_result['sha256'] or
                csv_result['costs']!=(offline_spread,offline_slip,offline_spread_choice)):
                st.warning('⚠️ Plik CSV albo parametry kosztów zostały zmienione. Poprzedni raport ukryto — kliknij TEST OFFLINE ponownie, aby nie mieszać wyników różnych prób.')
                csv_result=None
        if csv_result:
            st.success(f"Raport offline: {csv_result['size']} świec M1; hash pliku SHA256: {csv_result['sha256'][:18]}…; agregaty pełne: {csv_result['counts']}.")
            st.caption('Podział 70/30 liczony PO rozgrzaniu 70 pełnych godzin H1. Reguły strategii identyczne; wariant Z MTF może odrzucać sygnały, ale nie otwiera ich sam. Każdy wariant ma własną, niepokrywającą się historię pozycji PAPER.')
            comp=csv_result['table']
            mtf_diag=comp[comp['wariant']=='Z MTF']
            if not mtf_diag.empty:
                n_candidates=int(mtf_diag['kandydaci_mtf'].fillna(0).sum())
                n_accepted=int(mtf_diag['zaakceptowane_mtf'].fillna(0).sum())
                n_h1=int(mtf_diag['mtf_przeciwny_H1'].fillna(0).sum())
                n_mixed=int(mtf_diag['mtf_brak_zgodnosci'].fillna(0).sum())
                n_stale=int(mtf_diag['mtf_brak_danych'].fillna(0).sum())
                n_other=int(mtf_diag['mtf_inny_kierunek'].fillna(0).sum())
                st.markdown('#### 🔎 DLACZEGO MTF ODRZUCA SETUPY?')
                st.info(f'Zbadane kandydatury MTF: **{n_candidates}**, '
                        f'zatwierdzone: **{n_accepted}**. '
                        f'Przeciwny H1: **{n_h1}**; '
                        f'brak zgodności M5/M15/H1: **{n_mixed}**; '
                        f'brak aktualnych/pełnych MTF: **{n_stale}**; '
                        f'inny kierunek MTF: **{n_other}**. '
                        'Jedna utrzymująca się formacja może być liczona '
                        'w wielu kolejnych minutach, więc kandydatury '
                        'nie są niezależnymi transakcjami.')
                if n_candidates and not n_accepted:
                    st.warning('Żaden historyczny kandydat nie przeszedł '
                               'aktualnej, restrykcyjnej bramki MTF. '
                               'To NIE jest dowód, że sama strategia nie działa. '
                               'Przy bardzo krótkim okresie po 70 H1 '
                               'nie wyłączaj zabezpieczenia bez większej próby.')
            st.dataframe(comp,width="stretch",hide_index=True)
            st.download_button('⬇️ CSV: PORÓWNANIE 6 STRATEGII',
                data=comp.to_csv(index=False).encode('utf-8-sig'),
                mime='text/csv',file_name='FOKUS_CSV_MTF_POROWNANIE.csv',
                key='offline_mtf_export')
            trades=csv_result['trades']
            if not trades.empty:
                st.download_button('⬇️ CSV: ROZLICZENIA POSZCZEGÓLNYCH POZYCJI PAPER',
                    data=trades.to_csv(index=False).encode('utf-8-sig'),
                    mime='text/csv',file_name='FOKUS_CSV_MTF_TRADE_LOG.csv',
                    key='offline_mtf_trades_export')
            later=comp[comp['okres']=='PÓŹNIEJSZE / 30%']
            if len(later) and (later.n<30).any():
                st.warning('Część wyników późniejszego holdout ma mniej niż 30 zakończonych transakcji. NIE wyciągaj wniosku o skuteczności MTF na tak małej próbie.')
            st.warning('Wyniki OFFLINE nie obejmują rzeczywistych ticków, poślizgu dynamicznego, brokerowych blackoutów makro, prowizji i historycznej zmienności spreadu. Nie testują połączenia Capital.com LIVE.')
    with st.expander('🏆 RANKING BADAWCZY — 6 AUTO + NOWE STRATEGIE + SWING HIGH/LOW (TYLKO CSV)',expanded=False):
        st.caption('Korzysta z CSV M1 wgranego wyżej LUB z historii M1 '
                   'odczytanej już w tej sesji z Supabase. Nie trzeba drugi raz '
                   'pobierać tego samego pliku. Porównuje 6 strategii AUTO, '
                   '2 warianty blokad swing, NY OPEN TRAP, EMA PULLBACK + RETEST '
                   'oraz EMA50 WAVE i RANGE REJECTION. '
                   'Nie uruchamia skanera, nie zmienia AUTO ani nie tworzy PAPER.')
        cached_export=st.session_state.get('_cloud_m1_research_export') or {}
        research_bytes=(offline_csv.getvalue() if offline_csv is not None else
                        cached_export.get('csv') if cached_export.get('epic')==instrument
                        else None)
        if research_bytes:
            st.caption('Źródło: '+('wgrany CSV' if offline_csv is not None
                       else 'eksport Supabase z tej sesji')+
                       f' | {len(research_bytes)} bajtów')
        research_mtf=st.checkbox('Zastosuj historyczny MTF (70 pełnych H1 wymagane)',
                                 value=False,key='research_compare_mtf')
        if st.button('🏆 PRZELICZ RANKING I ROZLICZENIA (BADANIE)',
                     key='run_research_compare',width="stretch"):
            if not research_bytes:
                st.warning('Wczytaj CSV M1 albo pobierz zamknięte M1 z Supabase '
                           'przyciskiem w sekcji powyżej.')
            else:
                try:
                    import io as _research_io
                    data=research_bytes
                    if (offline_spread_choice=='historical' and
                            'Spread' not in pd.read_csv(_research_io.BytesIO(data),nrows=0).columns):
                        raise ValueError('Tryb historyczny wymaga rzeczywistej kolumny Spread.')
                    history=read_ohlc_csv(_research_io.BytesIO(data),
                                          default_spread=offline_spread)
                    with st.spinner('Chronologiczne porównanie bez przyszłych świec; '
                                    '12 przypadków, 2 okresy. Bez zleceń...'):
                        ranked,details,meta=compare_research_methods(
                            history,spread=offline_spread,slippage=offline_slip,
                            spread_mode=offline_spread_choice,mtf=research_mtf)
                    st.session_state['_research_comparison']={
                        'sha256':hashlib.sha256(data).hexdigest(),
                        'params':(offline_spread,offline_slip,
                                  offline_spread_choice,research_mtf),
                        'ranked':ranked,'details':details,'meta':meta}
                except (ValueError,TypeError,KeyError,OverflowError) as exc:
                    st.session_state.pop('_research_comparison',None)
                    st.error('Badanie nieukończone: '+str(exc)[:220])
        research_result=st.session_state.get('_research_comparison')
        if research_result:
            same_csv=(bool(research_bytes) and
                      hashlib.sha256(research_bytes).hexdigest()==research_result['sha256'])
            same_params=research_result['params']==(
                offline_spread,offline_slip,offline_spread_choice,research_mtf)
            if not (same_csv and same_params):
                st.warning('Zmieniono CSV lub parametry — kliknij PRZELICZ ponownie.')
            else:
                ranking=research_result['ranked']
                later=ranking[ranking.okres=='POZNIEJSZE 30%']
                st.subheader('Późniejszy okres 30% — ranking TYLKO warunkowy')
                st.dataframe(later.sort_values(['kwalifikuje_ranking','sum_pts'],
                    ascending=[False,False]),width="stretch",hide_index=True)
                leader=research_result['meta']['leader']
                if leader:
                    st.success('Lider według predefiniowanego kryterium: '+str(leader)+
                               '. To nadal badanie historyczne, nie dowód realnej przewagi.')
                else:
                    st.warning('BRAK WIARYGODNEGO LIDERA: potrzebne >=30 rozliczeń '
                               'na metodę w późniejszym okresie oraz dodatnia dolna '
                               'granica wyniku. Nie wybieraj metody po samym plusie.')
                st.caption('MTF: '+('TAK — kompletne M5/M15/H1' if research_mtf else
                           'NIE — tylko wstępna skuteczność formacji PRZED bramkami workera')+
                           '. Próby zależne od ceny i zmiennego spreadu; historyczny '
                           'feed nie odtwarza dokładnych ticków ani kalendarza makro.')
                with st.expander('Pełny raport 70/30 oraz rozliczenia badań'):
                    st.dataframe(ranking,hide_index=True,width="stretch")
                    st.download_button('⬇️ RANKING BADAWCZY CSV',
                        data=ranking.to_csv(index=False).encode('utf-8-sig'),
                        file_name='FOKUS_RANKING_NY_EMA_SWING.csv',
                        mime='text/csv',key='research_rank_export')
                    detail=research_result['details']
                    if not detail.empty:
                        st.download_button('⬇️ KAŻDE ROZLICZENIE BADAWCZE CSV',
                            data=detail.to_csv(index=False).encode('utf-8-sig'),
                            file_name='FOKUS_RANKING_POZYCJE.csv',
                            mime='text/csv',key='research_trades_export')
    with st.expander('⚖️ KONTROLOWANY TEST WYJŚCIA: 1R / 1,5R / 2R × 10 / 20 / 30 M1 (TYLKO BADANIE)',expanded=False):
        st.caption('Dziewięć wariantów na IDENTYCZNYCH sygnałach, wejściu '
                   'na następnym OPEN, stop lossie i okresach 70/30. '
                   'W każdym wariancie rezerwuję 30 minut na pozycję, '
                   'by dłuższe/krótsze wyjście NIE zmieniało listy wejść. '
                   'To porównanie samej strategii OHLC M1, PRZED MTF, '
                   'wiadomościami, bramkami workera i rzeczywistymi fillami.')
        exit_strategy=st.selectbox('Zamrożona strategia bazowa do testu',
            list(ALL_STRATEGIES),index=list(ALL_STRATEGIES).index('EMA TREND'),
            key='exit_grid_strategy')
        exit_source=(offline_csv.getvalue() if offline_csv is not None else
            (st.session_state.get('_cloud_m1_research_export') or {}).get('csv')
            if (st.session_state.get('_cloud_m1_research_export') or {}).get('epic')==instrument
            else None)
        if exit_source:
            st.caption('Dane: '+('CSV wybrany w panelu' if offline_csv is not None
                      else 'historia odczytana z Supabase w tej sesji')+
                      f' | {len(exit_source)} bajtów')
        else:
            st.info('Najpierw wgraj CSV M1 powyżej albo pobierz historię M1 '
                    'z Supabase. Test nie otwiera nowych pozycji PAPER.')
        if st.button('⚖️ TESTUJ 9 WYJŚĆ NA TYCH SAMYCH WEJŚCIACH',
                     key='exit_grid_run',width="stretch"):
            if not exit_source:
                st.warning('Brak danych CSV M1. Nie wymyślam wyników.')
            else:
                try:
                    import io as _exit_io
                    if (offline_spread_choice=='historical' and
                        'Spread' not in pd.read_csv(
                            _exit_io.BytesIO(exit_source),nrows=0).columns):
                        raise ValueError('Historyczny spread wymaga kolumny Spread.')
                    exit_frame=read_ohlc_csv(_exit_io.BytesIO(exit_source),
                                              default_spread=offline_spread)
                    with st.spinner('Causal replay: te same wejścia, '
                                    '9 różnych wyjść, koszty i podział 70/30...'):
                        exit_table,exit_details,exit_meta=compare_same_entries(
                            exit_frame,strategy=exit_strategy,
                            spread=offline_spread,slippage=offline_slip,
                            spread_mode=offline_spread_choice)
                    st.session_state['_fokus_exit_grid']={
                        'sha256':hashlib.sha256(exit_source).hexdigest(),
                        'params':(exit_strategy,offline_spread,offline_slip,
                                  offline_spread_choice),
                        'table':exit_table,'details':exit_details,
                        'meta':exit_meta}
                except (ValueError,KeyError,TypeError,OverflowError) as exc:
                    st.session_state.pop('_fokus_exit_grid',None)
                    st.error('Nie wykonano testu 9 wyjść: '+str(exc)[:220])
        exit_cached=st.session_state.get('_fokus_exit_grid')
        if exit_cached:
            matching=bool(exit_source) and (
                hashlib.sha256(exit_source).hexdigest()==exit_cached['sha256']
                and exit_cached['params']==(
                    exit_strategy,offline_spread,offline_slip,
                    offline_spread_choice))
            if not matching:
                st.warning('Zmieniono CSV, strategię lub koszty. '
                           'Stary ranking ukryty — uruchom test ponownie.')
            else:
                st.caption('Czas odcięcia wcześniejszych danych: '+
                    exit_cached['meta']['split_after_utc']+
                    '. Dane zamknięć z treningu nigdy nie przekraczają '
                    'granicy późniejszego okresu. M1 to nie M15 Dukascopy.')
                st.markdown('**📊 Porównanie TP/SL/TIMEOUT po kosztach**')
                st.dataframe(exit_cached['table'],hide_index=True,
                             width="stretch")
                holdout=exit_cached['table'][
                    exit_cached['table'].okres=='POZNIEJSZE 30%']
                if holdout.empty or holdout.proby.max()<30:
                    st.warning('Niewystarczająca próba w późniejszych 30%. '
                               'Nie wybieram zwycięskiego TP ani czasu.')
                else:
                    st.warning('To porównanie dziewięciu hipotez na tym samym '
                               'późniejszym okresie. Wynik dodatni NIE jest '
                               'dowodem przewagi — potrzebny kolejny, '
                               'nieużywany do wyboru test forward SHADOW.')
                counts=exit_cached['meta']['counts']
                st.caption('Liczby kandydatów i pominiętych luk: '+str(counts))
                st.download_button('⬇️ CSV: PORÓWNANIE 9 WYJŚĆ',
                    data=exit_cached['table'].to_csv(index=False).encode('utf-8-sig'),
                    mime='text/csv',file_name='FOKUS_EXIT_GRID_9_RANKING.csv',
                    key='exit_grid_summary_download')
                history=exit_cached['details']
                if not history.empty:
                    st.download_button('⬇️ CSV: WSZYSTKIE WEJŚCIA I WYJŚCIA',
                        data=history.to_csv(index=False).encode('utf-8-sig'),
                        mime='text/csv',file_name='FOKUS_EXIT_GRID_9_TRADES.csv',
                        key='exit_grid_trades_download')
                    with st.expander('Rozdziel LONG/SHORT, sesję i rok'):
                        grouped=(history.groupby(
                            ['okres','rr_tp','limit_m1','strona','sesja_et','rok'],
                            dropna=False)
                            .agg(liczba=('pnl_pts','size'),
                                 suma_pkt=('pnl_pts','sum'),
                                 srednio_pkt=('pnl_pts','mean'),
                                 koszty_pkt=('koszty_pkt','sum'))
                            .reset_index())
                        st.dataframe(grouped,hide_index=True,
                                     width="stretch")
                st.caption('Kolumna Spread M1 jest obserwowana na zamknięciu '
                           'świecy, NIE daje ticków BID/ASK ani realnych '
                           'warunków wykonania. Warianty nie odtwarzają '
                           'ograniczeń makro i MTF; brak zgody na handel LIVE.')
    st.markdown('### 📉 Podstawowy replay bieżącej serii')
    if snap is None or len(snap.frame)<125:
        st.warning('Do raportu potrzeba >=125 zamkniętych świec. Najlepiej kilkadziesiąt tysięcy świec z wiarygodnego archiwum, a nie tylko 350 z REST.')
    else:
        if remote_paper_view_enabled() and src=='Capital.com DEMO REST':
            key=f'{instrument}|{tf}|{src}'
            if st.button('☁️ POBIERZ DO 5000 ZAMKNIĘTYCH ŚWIEC Z TRWAŁEJ BAZY',
                         key='cloud_ohlc_fetch'):
                try:
                    remote=RemoteCheckpoint(secret('FOKUS_SUPABASE_URL'),
                                            secret('FOKUS_SUPABASE_SECRET_KEY'))
                    cloud_df=remote.fetch_candles(instrument,tf,source=src,limit=5000)
                    st.session_state['_cloud_ohlc']={'key':key,'frame':cloud_df}
                    st.success(f'Wczytano {len(cloud_df)} zamkniętych świec z Supabase.')
                except (RemoteError,ValueError,TypeError) as ex:
                    st.session_state.pop('_cloud_ohlc',None)
                    st.error('Nie udało się wczytać świec Cloud: '+type(ex).__name__)
            cloud_cached=st.session_state.get('_cloud_ohlc') or {}
            saved_candles=(cloud_cached.get('frame')
                if cloud_cached.get('key')==key else None)
            if saved_candles is None:
                saved_candles=pd.DataFrame()
            st.caption(f'Cloud OHLC: {len(saved_candles)} załadowanych świec; bez pobrania nadal testujemy tylko bieżący odczyt brokera.')
        elif remote_paper_view_enabled():
            saved_candles=pd.DataFrame()
            st.caption('Cloud history udostępniona tylko dla Capital DEMO. Nie mieszam z LIVE lub CSV.')
        else:
            try:
                saved_candles=load_candles(connect(),instrument,src,tf)
            except (OSError,sqlite3.Error,ValueError):
                saved_candles=pd.DataFrame()
            st.caption(f'Lokalnie zapisane OHLC dla {instrument}/{tf}: {len(saved_candles)} świec (niegwarantowana trwałość).')
        research_frame=saved_candles if len(saved_candles)>len(snap.frame) else snap.frame
        st.caption(f'Wersja raportu: {len(research_frame)} potwierdzonych świec. To test PAPER, nie zysk realny.')
        x,y=st.columns(2)
        with x:
            research_spread=st.number_input('Spread w teście (pkt)',value=float(snap.spread),min_value=0.,max_value=10.,step=.1,key='research_spread')
        with y:
            research_slip=st.number_input('Poślizg na stronę (pkt)',value=.25,min_value=0.,max_value=5.,step=.05,key='research_slip')
        st.caption(f'Badany zbiór: {len(research_frame)} świec {tf}. CSV nie jest ceną wykonalną. Limit przyczynowego replay: maksimum 1 pozycja na raz.')
        st.warning('⚠️ Ten eksperyment testuje SAME FORMACJE OHLC każdej strategii. '
                   'Nie odtwarza pełnego workera: MTF M1/M5/M15/H1, kalendarza '
                   'BLS, statusu brokera, kontroli freshness i jednego '
                   'wspólnego portfela AUTO. Sygnał w replay NIE oznacza '
                   'zatwierdzonego sygnału PAPER na Northflank.')
        if research_spread+1e-6<float(snap.spread):
            st.warning(f'Spread testowy {research_spread:.2f} pkt jest NIŻSZY '
                       f'niż spread ostatniej zamkniętej świecy '
                       f'{snap.spread:.2f} pkt. Wyniki mogą zawyżać przewagę; '
                       'przelicz również na realistycznych kosztach.')
        if len(research_frame)<4600:
            st.caption('Pełne badanie historycznego MTF H1 wymaga >=4600 '
                       'ciągłych świec M1 z poprawnymi godzinami UTC; '
                       'obecna próbka nie wystarcza do porównania z/bez MTF.')
        if st.button('🔬 PRZELICZ WSZYSTKIE 6 STRATEGII / HOLDOUT',type='primary',key='research_run'):
            with st.spinner('Liczenie formacji i symulacji z uwzględnieniem kosztów...'):
                try:
                    result=chronological_report(research_frame,ALL_STRATEGIES,
                        spread=research_spread,slippage=research_slip,holding=20)
                    st.session_state['_latest_research']={'table':result,
                        'signature':f'{src}|{instrument}|{tf}|{len(research_frame)}|{research_frame.index[-1]}'}
                except (ValueError,KeyError) as ex:
                    st.error('Błąd walidacji danych: '+str(ex))
        current_sig=f'{src}|{instrument}|{tf}|{len(research_frame)}|{research_frame.index[-1]}'
        research=st.session_state.get('_latest_research')
        if research and research['signature']==current_sig:
            table=research['table']
            st.caption('Kolumna „TP trafione” liczy tylko osiągnięty take-profit. '
                       'Pozycja zamknięta z dodatnim P&L po 20 minutach '
                       '(TIMEOUT) może mieć 0 trafionych TP — to NIE '
                       'błąd matematyczny. „Zyskowne P&L” liczy wszystkie '
                       'dodatnio rozliczone pozycje, niezależnie od przyczyny wyjścia.')
            visible=table.rename(columns={
                'wins':'TP trafione','win_rate_pct':'TP trafione %',
                'profitable_trades':'Zyskowne P&L',
                'pnl_win_rate_pct':'Zyskowne P&L %',
                'timeouts':'TIMEOUT','positive_timeouts':'Dodatni TIMEOUT'})
            st.dataframe(visible,width="stretch",hide_index=True)
            st.download_button('⬇️ EKSPORT RAPORTU CSV',data=table.to_csv(index=False).encode('utf-8-sig'),
                file_name='FOKUS_RESEARCH_HOLDOUT.csv',mime='text/csv')
            if int(table.n.sum())<30:
                st.warning('Łącznie mniej niż 30 rozstrzygniętych transakcji w raportowanych sekcjach. To ZA MAŁO, by mówić o przewadze.')
            if st.button('🔁 KROCZĄCE OKNA OOS — WYBRANA STRATEGIA',key='rolling_run'):
                folds=rolling_oos(research_frame,('DRUGA FALA' if strategy==AUTO_MODE else strategy),spread=research_spread,slippage=research_slip)
                st.dataframe(folds,hide_index=True,width="stretch")
        else:
            st.info('Kliknij PRZELICZ. Wyniki nie są generowane automatycznie na każdej świecy.')
    st.markdown('#### 📁 LOKALNY ARCHIWUM PAPER v2 — odrębne od Northflank')
    st.warning('Ten starszy raport pochodzi WYŁĄCZNIE z lokalnej bazy SQLite '
               'aplikacji Streamlit: nie ze zdalnej bazy Supabase workera, '
               'nie z PAPER v3 i nie z niezależnego SHADOW sześciu strategii. '
               'Wszystkie punkty są HIPOTETYCZNE. Nie sumuj wyników tych '
               'systemów ani nie traktuj ich jako zysku na rachunku.')
    try:
        historical=paper_report(connect())
        if historical:
            resolved=pd.DataFrame(historical)
            resolved=resolved[resolved.status.isin(['WIN','LOSS','TIMEOUT'])]
            if not resolved.empty:
                st.metric('Dawne rozliczenia PAPER v2 (lokalne)',len(resolved))
                st.metric('Hipotetyczny wynik v2 po modelowanych kosztach (pkt)',f'{resolved.pnl_pts.sum():+.2f}')
                grp=resolved.groupby(['strategy','timeframe'],as_index=False).agg(
                    liczba=('pnl_pts','size'),suma_pkt=('pnl_pts','sum'),
                    srednia_pkt=('pnl_pts','mean'))
                st.dataframe(grp,hide_index=True,width="stretch")
            else:
                st.info('Jeszcze brak pełnych wyników v2 do statystyki.')
        else:
            st.info('Brak lokalnych historycznych rozliczeń PAPER v2.')
    except (OSError,sqlite3.Error) as ex:
        st.warning('Archiwum niedostępne: '+type(ex).__name__)
    if st.session_state.get('_history_write_error'):
        st.warning('Błąd zapisu lokalnego archiwum świec: '+st.session_state['_history_write_error'])
    st.warning('Ważne: lokalny SQLite w Streamlit Cloud nie jest trwałą bazą. Po ponownym wdrożeniu może zostać wyczyszczony. Do autentycznego gromadzenia historii latami potrzebna jest baza zewnętrzna.')

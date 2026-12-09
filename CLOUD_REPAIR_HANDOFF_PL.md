# FOKU$ THE BEST TRADER — przekazanie do naprawy LIVE, 09.12.2026
Punkt wyjścia: main 2c4cd9fe0ae14350d4581a47a10047a8282d3bdc (#146). Istniejąca aplikacja Streamlit + Northflank worker + Supabase. Nie tworzyć nowej aplikacji, nie zmieniać głównej bazy ani konta brokera. PAPER ONLY, zero nowych płatnych usług, zero prawdziwych transakcji.

## Fakty
Zrzut użytkownika 09.12.2026 20:37:09 UTC (21:37 PL): WAIT, NO_FEED, SCAN_UNAVAILABLE; na wykresie wyłącznie historia świec, 193 zamknięcia LAB, brak otwartych. Watchdog 20:55:57 UTC (21:55:57 PL), run 48403213162: checkpoint 42201, age 47.6s, last_scan 20:55:09 UTC, 54 kolejnych fault, NO_FEED, FEED_ISSUE=NO_M1_HTTP_429, MARKET_DATA_VALIDATED=false, PAPER_ENTRIES_AUTHORIZED=false, worker fingerprint 3559c9e810c9. AUTO 180 closed (95 LONG, 85 SHORT; 14 TP, 56 SL, 110 timeout), ostatnia transakcja 12:07–12:15 UTC (13:07–13:15 PL), LAB 193 closed / 0 active / 0 pending, 7/200 wolnych miejsc, RAW 120 retained / 124 total. Nie wolno przedstawiać tych liczb jako aktualnych po tym czasie.
Testy PR #146: 1161 passed, 1 warning w Python 3.12; wszystkie 5 grup CI green, merge na main. Testy nie potwierdzają działającej produkcji.
CSV użytkownika 20 ostatnich AUTO: -32.62 pkt / 7 wygranych / 13 przegranych, 9 grudnia 11 zamknięć -28.54 pkt / 3 wygrane. Brak duplikatów skróconego ID w pliku. To nie jest pełna baza. Osobna paczka diagnostyczna zawiera obraz i CSV; nie publikować ich ponownie.

## Diagnoza do weryfikacji
1. P0: HTTP 429 na REST M1. Sprawdź zredagowane endpointy, statusy, Retry-After, liczbę wywołań per endpoint i sesję, wszystkie instancje i inne aplikacje na tym samym koncie. Nie zakładaj, że sama zmiana kodu wyeliminowała limit. Jeden writer PAPER, jeden strumień US500. Zweryfikuj commit/fingerprint naprawdę uruchomiony na Northflank, nie tylko main. Sprawdź czy RestCooldown w market.py (#144) obejmuje wszystkie ścieżki i działa po odnowieniu sesji; przeanalizuj zbędne wywołania w MTF/archiwizacji/recovery i równoległych programach. Nie obchodź limitów, nie zwiększaj REST polling.
2. P0: WebSocket niezależnie od REST. Zweryfikuj rzeczywiste handshake, subscribe ACK dla quote i OHLC, vendor timestamp, received UTC, zapis do fokus_live_quotes, odczyt UI, liczniki świeżości, status i reconnect. Brak quote nie może być zastąpiony starym wykresem z etykietą LIVE. Zdiagnozuj czy sesja REST/429 blokuje tokeny potrzebne do WS, bez drugiego loginu w pumpie. Nie wypisuj CST/API keys/service_role. Oddziel status ceny od statusu skanera.
3. P1: wykres w stable_terminal.py. Zmienione #145 FAST 2s/ULTRA 1s/ECO 5s, WS cache domyślnie 2s (env 1–5); przy kłopotach zasobów powrót do 5s. Checkpoint version probe ~3s, payload tylko po zmianie; closed archive 5–30s. Sprawdź endpoint fetch_version, łączny transfer Supabase, renderowanie, brak utraty markerów podczas błędu odczytu. Zmierz czasy: vendor, odbiór worker, commit cache, odczyt UI, render. Rozróżnij latencję transportu od czasu strategii. Nie obiecuj dokładności XTB. Historia MID, natywne bieżące BID lub obserwowany MID; ASK/BID linia rzeczywistego quote. Nie rekonstruuj fikcyjnej historii.
4. P1: znaczniki #146 lab_chart_markers.py. Pokaż prawdziwe zapisane wejścia i wyjścia AUTO/LAB w ich UTC i cenach MID, tooltip z execution model i netto; tryb ALL/AUTO/LAB/pojedyncza strategia. Przejrzyj zbyt wąski zakres i zamrożony koniec osi, nie przesuwaj markerów na inne świece. Brak transakcji w widocznym zakresie nie dowodzi braku transakcji w bazie. Sprawdź widoczność także podczas awarii. Nie rysuj PENDING jako wejścia.
5. P0 archiwum: 193/200, pozostaje 7. Osobny trwały ledger LAB potrzebny; nie podnoś limitu bez sprawdzenia checkpoint 2.5 MB. Przed migracją prawdziwy backup właściwej bazy i odczyt kontrolny; idempotentne pełne ID, transakcyjność, integralność, rollback, zestawienie liczników przed/po, bez usuwania danych. Nie modyfikuj nieaktywnego, niepowiązanego projektu Supabase. Brak dostępu = jawny blocker.
6. Zasady: wszystkie obecne strategie, dane i aplikacje zachować, bez zmiany SL/TP/filtrów w celu wymuszenia transakcji; brak rzeczywistych zamówień. Nie wdrażaj niesprawdzonych modeli ani nie twórz procentów. Sprawdź opcjonalne istniejące billable AI; nie włączaj ani nie generuj dodatkowych kosztów.

## Kod i testy
app.py, trader/stable_terminal.py, cloud_ws_prices.py, cloud_quote_pump.py, cloud_scalp_5s_ui.py, live_chart_speed.py, remote_checkpoint.py, market.py, mtf.py, worker.py, worker_service.py, worker_scan_health.py, worker_trade_audit.py, worker_watchdog.py, signal_view.py, lab_chart_markers.py, strategy_lab_paper.py, global_research.py, paper_lifecycle.py. Dockerfile.paper-worker, requirements-worker.txt, requirements.txt, .github/workflows/, sql/. Testy: test_capital_ws_streaming.py, test_ultra_fast_chart_20261209.py, test_stable_live_chart_20261202.py, test_lab_chart_markers_20261209.py, test_capital_rest_cooldown_20261209.py, test_no_feed_recovery_20261207.py, test_closed_range_recovery_20261207.py, test_worker_watchdog.py, test_strategy_lab_20261203.py, test_lab_capacity_edge_20261209.py. Zachowaj wszystkie pozostałe testy.

## Odbiór
- Zachowaj backup kodu i danych; sprawdź wersję wdrożoną na froncie i workerze, identyfikator buildu i brak dwóch writerów.
- Offline: pytest, import lean worker, test startu Streamlit i przeglądarkowy; fixtures deterministyczne, brak fake jako LIVE.
- Produkcja w aktywnej sesji: udokumentuj co najmniej 15 kolejnych minut prawdziwych kwotowań, wiek i p50/p95 latencji, aktualizowanie bieżącej świecy, zamykanie M1 i świeży archive, brak 429 i 4/4 poprawnych TF, brak duplikacji. Jeżeli rynek nieaktyw­ny lub dostęp do hostingu niedostępny, oznacz jako niepotwierdzone.
- Udokumentuj realne zapisane wejście i wyjście PAPER tylko gdy naturalnie wystąpi poprawny setup; NO TRADE jest poprawne bez setupu. Pokaż istniejące markery historyczne i ich zgodność z ledgerem. Sprawdź stan po restarcie i bilans przed/po. Nie wymuszaj transakcji. 
- Raport: przyczyna, zmienione pliki, testy, odczyty przed/po, faktycznie wdrożona wersja, blokery. Nie kończ na samym „testy zielone”.

## Linki
- Terminal https://fokus-the-best-trader.streamlit.app/?view=lite
- Watchdog https://github.com/djfokus176-stack/fokus-the-best-trader/actions/runs/48403213162
- CI https://github.com/djfokus176-stack/fokus-the-best-trader/actions/runs/48400441680
- #144 https://github.com/djfokus176-stack/fokus-the-best-trader/pull/144
- #145 https://github.com/djfokus176-stack/fokus-the-best-trader/pull/145
- #146 https://github.com/djfokus176-stack/fokus-the-best-trader/pull/146

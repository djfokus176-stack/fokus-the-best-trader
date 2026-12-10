"""Capital.com READ-ONLY market data. Never sends trading instructions."""
from __future__ import annotations
from dataclasses import dataclass
from threading import RLock
from datetime import datetime, timezone
import time
import requests
import pandas as pd

PERIOD = {'MINUTE': 60, 'MINUTE_5': 300, 'MINUTE_15': 900, 'HOUR': 3600}
API_BASE = {
    'DEMO': 'https://demo-api-capital.backend-capital.com',
    'LIVE': 'https://api-capital.backend-capital.com',
}

class FeedError(RuntimeError):
    pass


@dataclass(frozen=True)
class MarketQuote:
    """Read-only Capital.com snapshot. Never a closed candle or broker fill."""
    epic: str
    environment: str
    bid: float
    ask: float
    mid: float
    spread: float
    status: str
    update_utc: datetime | None
    received_utc: datetime
    delay_seconds: float
    fresh: bool


def parse_market_quote(payload: dict, epic: str, environment: str,
                       now: datetime | None = None) -> MarketQuote:
    """Validate one live-market quote independently of OHLC strategy data."""
    import math
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("Timestamp cytatu bez strefy")
    if not isinstance(payload,dict):
        raise FeedError("Zły format odpowiedzi /markets")
    snap=payload.get("snapshot") or {}
    instrument=payload.get("instrument") or {}
    if not isinstance(snap,dict) or not isinstance(instrument,dict):
        raise FeedError("Błędny JSON snapshot /markets")
    try:
        bid=float(snap["bid"])
        ask=float(snap["offer"])
    except (KeyError,ValueError,TypeError) as ex:
        raise FeedError("Brak poprawnych BID/OFFER w /markets") from ex
    if not all(math.isfinite(x) for x in (bid,ask)) or bid<=0 or ask<bid:
        raise FeedError("Wadliwy bieżący BID/OFFER (bid > ask lub NaN)")
    status=str(snap.get("marketStatus") or instrument.get("marketStatus")
               or "UNKNOWN").upper()
    update_utc=None
    timestamp=snap.get("updateTimeUTC")
    if timestamp:
        try:
            stamp=pd.Timestamp(timestamp)
            if not pd.isna(stamp):
                update_utc=(stamp.tz_localize("UTC") if stamp.tzinfo is None
                            else stamp.tz_convert("UTC")).to_pydatetime()
        except (ValueError,TypeError,OverflowError):
            update_utc=None
    try:
        delay_seconds=float(snap.get("delayTime") or 0)
    except (ValueError,TypeError):
        delay_seconds=-1
    # No vendor timestamp or delayed quote is NEVER shown as fresh LIVE.
    age=(now-update_utc).total_seconds() if update_utc is not None else None
    fresh=(status=="TRADEABLE" and delay_seconds==0 and age is not None
           and -10<=age<=30)
    return MarketQuote(str(epic),str(environment).upper(),bid,ask,
                       (bid+ask)/2,ask-bid,status,update_utc,now,
                       delay_seconds,fresh)



def http_error_message(exc, stage, epic=''):
    status = getattr(getattr(exc, 'response', None), 'status_code', None)
    if not status:
        return f'{stage}: błąd połączenia ({type(exc).__name__}). Sprawdź sieć i serwer API.'
    if status in (401, 403):
        return f'{stage}: HTTP {status} — sprawdź środowisko DEMO/LIVE, login i hasło API. Sam klucz może działać w innej aplikacji.'
    if status == 404:
        return f'{stage}: HTTP 404 — nie znaleziono instrumentu {epic}. Zweryfikuj EPIC przez wyszukiwarkę rynków Capital.com.'
    if status == 429:
        return f'{stage}: HTTP 429 — przekroczony limit zapytań Capital.com. Ogranicz częstotliwość.'
    return f'{stage}: HTTP {status}. Odczyt danych nie powiódł się.'

@dataclass
class Snapshot:
    frame: pd.DataFrame
    source: str
    epic: str
    resolution: str
    spread: float
    confirmed_utc: datetime | None
    age_seconds: float | None
    good: bool
    reason: str
    quote_spread: float | None = None  # latest forming bar: for tradeability only

def parse_prices(payload: dict, *, quarantine_bad: bool = False) -> pd.DataFrame:
    """Parse Capital quotes; optional quarantine NEVER authorizes trading.

    A crossed bid/ask quote can occur in a broker response. In chart mode,
    skip the malformed BAR (not a price field), remember its UTC label and
    return only structurally valid bars. A snapshot containing any quarantined
    bar is marked NOT GOOD by evaluate_snapshot and cannot create signals.
    Diagnostic raw-label reads stay strict by default.
    """
    rows = []
    quarantined = []
    prices = payload.get('prices', [])
    if not isinstance(prices, list):
        raise FeedError('Nieprawidłowa lista świec Capital.com')
    for item in prices:
        label = str(item.get('snapshotTimeUTC', 'BRAK'))[:36] if isinstance(item, dict) else 'BRAK'
        try:
            t = pd.to_datetime(item['snapshotTimeUTC'], utc=True)
            if pd.isna(t):
                raise ValueError('Brak timestamp UTC')
            row = {'time': t}
            for field, val in [('Open', 'openPrice'), ('High', 'highPrice'),
                               ('Low', 'lowPrice'), ('Close', 'closePrice')]:
                b, a = float(item[val]['bid']), float(item[val]['ask'])
                import math
                if not (math.isfinite(b) and math.isfinite(a) and b>0 and a>0):
                    raise ValueError(f'{field}: NaN/Infinity/ujemna cena BID/ASK')
                if b > a:
                    raise ValueError(f'{field}: bid > ask')
                row[field] = (b + a) / 2
                if field == 'Close':
                    row['Bid'] = b
                    row['Ask'] = a
                    row['Spread'] = a - b
            if (row['High'] < max(row['Open'], row['Close'], row['Low']) or
                row['Low'] > min(row['Open'], row['Close'], row['High'])):
                raise ValueError('Niespójne OHLC')
            rows.append(row)
        except (KeyError, TypeError, ValueError, OverflowError) as ex:
            if not quarantine_bad:
                raise FeedError(f'Nieprawidłowy rekord danych Capital: {ex}') from ex
            quarantined.append({'candle_utc': label, 'issue': str(ex)[:60]})
    if not rows:
        raise FeedError(f'Brak poprawnych świec z API Capital.com; odrzucono {len(quarantined)}')
    df = pd.DataFrame(rows).set_index('time').sort_index()
    if df.index.has_duplicates:
        # Duplicate UTC labels cannot be reconciled safely by choosing one.
        raise FeedError('Duplikaty timestampów OHLC')
    df.attrs['quarantined_candles'] = tuple(quarantined)
    return df


def capital_prices_as_close_times(raw: pd.DataFrame, resolution: str) -> pd.DataFrame:
    """Translate presumed Capital OPEN labels to our internal CLOSE-time format.

    On 2026-11-05 at 20:24:17 UTC, the DEMO M1 latest label was 20:24:00.
    This suggests OPEN labels, but the broker clock convention still requires
    final confirmation. New PAPER positions are blocked until owner confirms.
    Apply exactly once to original API prices, never to a CSV or Snapshot.
    """
    if resolution not in PERIOD:
        raise FeedError("Nieznany interwal danych Capital")
    if raw is None or raw.empty or raw.index.tz is None:
        raise FeedError("Niepoprawne czasy UTC danych Capital")
    if raw.attrs.get("capital_clock_basis")=="close_shifted":
        raise FeedError("Nie wolno dwukrotnie przesuwac oznaczen swiec")
    seconds=PERIOD[resolution]
    if any(int(ts.value//1_000_000_000)%seconds for ts in raw.index):
        raise FeedError("Nieprawidlowe wyrownanie czasu swiec API do UTC")
    result=raw.copy()
    result.index=raw.index+pd.Timedelta(seconds=seconds)
    result.index.name="time"
    result.attrs["capital_clock_basis"]="close_shifted"
    # Parse_prices keeps vendor OPEN labels for rejected bars. The valid
    # OHLC index has just moved to CLOSE labels, therefore normalize the
    # quarantined timestamps too before any clean-tail comparison. Preserve
    # original OPEN timestamps only for independent diagnostics.
    quarantine=[]
    for issue in raw.attrs.get("quarantined_candles",()):
        item=dict(issue)
        opened=pd.to_datetime(item.get("candle_utc"),utc=True,errors="coerce")
        if not pd.isna(opened):
            item["raw_open_utc"]=item.get("candle_utc")
            item["candle_utc"]=(opened+pd.Timedelta(seconds=seconds)).isoformat()
        quarantine.append(item)
    result.attrs["quarantined_candles"]=tuple(quarantine)
    return result



def _is_verified_h1_weekend_gap(earlier, later) -> bool:
    """Recognize a market weekend ONLY, never interpolate missing candles.

    Hours are UTC broker H1 labels. A Friday -> Sunday/Monday 24..78h
    interruption is compatible with market closure. Any other >4h
    interruption remains INVALID, including unexplained weekday holes.
    """
    if earlier.tzinfo is None or later.tzinfo is None:
        return False
    delta=(later-earlier).total_seconds()
    return (earlier.weekday()==4 and later.weekday() in (6,0)
            and 24*3600 <= delta <= 78*3600)


def _unexpected_recent_gap(index, resolution: str) -> bool:
    """Reject anomalous H1 gaps but don't misclassify the weekend close."""
    step=PERIOD[resolution]
    tail=index[-20:]
    if len(tail)<2 or not tail.is_monotonic_increasing or tail.has_duplicates:
        return True
    for before,after in zip(tail[:-1],tail[1:]):
        seconds=(after-before).total_seconds()
        if seconds<=0:
            return True
        if seconds>step*4:
            if resolution!="HOUR" or not _is_verified_h1_weekend_gap(before,after):
                return True
    return False


def evaluate_snapshot(raw: pd.DataFrame, epic: str, resolution: str,
                      now: datetime | None = None, max_spread: float = 2.0,
                      source: str = 'Capital.com DEMO REST') -> Snapshot:
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError('now musi mieć strefę czasową')
    if resolution not in PERIOD:
        raise ValueError('Nieznany interwał')
    quarantined=raw.attrs.get('quarantined_candles',())
    if raw.empty or len(raw) < 70:
        reason='Za mało poprawnych świec (wymagane minimum 70)'
        if quarantined:
            reason+=f'; odrzucono wadliwych rekordów: {len(quarantined)}'
        return Snapshot(raw.iloc[0:0], source, epic, resolution, 0, None, None, False,
                        reason)
    # The newest candle could still be forming; use the preceding closed candle.
    confirmed = raw.iloc[:-1].copy()
    confirmed_time = confirmed.index[-1].to_pydatetime()
    age = (now - confirmed_time).total_seconds()
    step = PERIOD[resolution]
    spread = float(confirmed.iloc[-1]['Spread'])  # strategy's CLOSED signal candle
    quote_spread = float(raw.iloc[-1]['Spread'])  # newest/forming bar, never model history
    # Historical corruption may safely be quarantined ONLY if it is
    # strictly older than a sufficiently long, recent and uninterrupted
    # tail of independently valid bars. We never alter prices or bridge a
    # missing bar by interpolation. A corrupt latest/forming bar is fatal.
    warning=""
    if quarantined:
        from collections import Counter
        counts=Counter(x["issue"] for x in quarantined)
        categories=", ".join(f"{k}={v}" for k,v in counts.most_common(4))
        failure=(f'DANE_WADLIWE: odrzucono {len(quarantined)} rekordów; '
                 f'{categories}. Bieżące PAPER pozostaje zablokowane.')
        timestamps=pd.to_datetime([q["candle_utc"] for q in quarantined],
                                  utc=True,errors="coerce")
        if timestamps.isna().any():
            return Snapshot(confirmed,source,epic,resolution,spread,
                            confirmed_time,age,False,failure+
                            ' Brak czasu wadliwej świecy.',quote_spread)
        if timestamps.max()>=raw.index[-1]:
            return Snapshot(confirmed,source,epic,resolution,spread,
                            confirmed_time,age,False,failure+
                            ' Wadliwa najnowsza świeca.',quote_spread)
        # A clean segment must include the forming candle plus >=70 CLOSED.
        # Historical rejected bars are NEVER reintroduced. Walk backward
        # through a clean tail; an independently recognized Friday ->
        # Sunday/Monday H1 closure is permitted, matching the same weekend
        # convention already used by _unexpected_recent_gap. Other holes
        # stay fatal. We do not insert or interpolate any candles.
        maximum_gap=step*(3 if resolution=="HOUR" else 1)
        last=raw.index[-1]
        first_pos=len(raw)-1
        for idx in range(len(raw)-2,-1,-1):
            earlier=raw.index[idx]
            delta=(last-earlier).total_seconds()
            scheduled_h1_weekend=(resolution=="HOUR" and
                _is_verified_h1_weekend_gap(earlier,last))
            # Even if a 2h H1 gap is structurally tolerable, it cannot
            # bridge a known quarantined broker candle. Start the verified
            # clean tail AFTER that corrupt record instead.
            corrupt_between=any(earlier<t<=last for t in timestamps)
            if (delta<=0 or corrupt_between or
                    (delta>maximum_gap and not scheduled_h1_weekend)):
                break
            first_pos=idx
            last=earlier
        clean=raw.iloc[first_pos:]
        # Any skipped bad record at or after start of tail means an
        # untrusted gap, even if adjacent valid timestamps look continuous.
        if len(clean)<71 or (timestamps>=clean.index[0]).any():
            return Snapshot(confirmed,source,epic,resolution,spread,
                            confirmed_time,age,False,failure+
                            f' Ostatnia poprawna seria: {max(0,len(clean)-1)}'
                            ' zamkniętych świec (minimum 70).',quote_spread)
        confirmed=clean.iloc[:-1].copy()
        confirmed_time=confirmed.index[-1].to_pydatetime()
        age=(now-confirmed_time).total_seconds()
        spread=float(confirmed.iloc[-1]["Spread"])
        quote_spread=float(clean.iloc[-1]["Spread"])
        warning=(f' POMINIĘTO_STARE_BŁĘDY={len(quarantined)}; '
                 f'ostatnia poprawna seria: {len(confirmed)} zamkniętych świec.')
    if raw.index[-1] <= confirmed.index[-1]:
        reason = 'Brak świecy następującej po świecy sygnałowej'
    elif age < -step:
        reason = 'Świece z przyszłości / błędna strefa czasu'
    elif age > step * 3 + 60:
        reason = f'Dane przestarzałe ({age:.0f} s)'
    elif spread > max_spread:
        reason = f'Spread zamkniętej świecy: {spread:.2f} > {max_spread:.2f}'
    elif quote_spread > max_spread:
        reason = f'Bieżący spread: {quote_spread:.2f} > {max_spread:.2f}'
    elif confirmed[['Open','High','Low','Close']].tail(25).isna().any().any():
        reason = 'Puste OHLC'
    elif _unexpected_recent_gap(confirmed.index, resolution):
        reason = 'Wykryto duże luki w świecach (poza rozpoznaną przerwą weekendową H1)'
    else:
        reason = 'OK: poprzednia świeca ma nowszego następcę (nie potwierdza ticków ani jakości feedu)'
    if reason.startswith('OK:') and warning:
        reason+=warning
    return Snapshot(confirmed, source, epic, resolution,
                    spread, confirmed_time, age, reason.startswith('OK:'), reason, quote_spread)

class RestCooldown:
    """Shared process-local Capital REST cooldown. No retries or sleeping.

    Respect HTTP Retry-After, back off on repeated 429, leave WebSocket
    streaming untouched. This cannot coordinate other independent apps.
    """
    def __init__(self,clock=time.monotonic):
        self.clock=clock
        self.lock=RLock()
        self.until=0.
        self.last_limit=None
        self.streak=0

    def check(self):
        with self.lock:
            left=self.until-self.clock()
            if left>0:
                raise FeedError("Capital.com HTTP 429 LOCAL_COOLDOWN")

    def record(self,response):
        if getattr(response,"status_code",None)!=429:return
        from email.utils import parsedate_to_datetime
        import math
        header=(getattr(response,"headers",None) or {}).get("Retry-After")
        delay=0.
        if header is not None:
            try:delay=float(header)
            except (ValueError,TypeError):
                try:
                    t=parsedate_to_datetime(str(header))
                    if t.tzinfo is not None:delay=(t-datetime.now(timezone.utc)).total_seconds()
                except (ValueError,TypeError,OverflowError):pass
        if not math.isfinite(delay) or delay<0:delay=0.
        with self.lock:
            now=self.clock()
            self.streak=1 if self.last_limit is None or now-self.last_limit>900 else min(5,self.streak+1)
            self.last_limit=now
            cooldown=max(delay,min(600.,90.*2**(self.streak-1)))
            self.until=max(self.until,now+cooldown)


_SHARED_REST_GATES: dict = {}
_SHARED_REST_GATES_LOCK = RLock()


def shared_rest_gate(environment, api_key, identifier):
    """ONE RestCooldown per process per Capital account and environment.

    Streamlit creates a CapitalReadOnly per browser session and the chart
    fragment polls every 5 s. Private gates let N sessions each burn their
    own quota and each keep retrying during a 429 storm. Keying by a hash of
    the credentials (never stored in clear) makes all instances in one
    process obey the same cooldown. Separate worker processes still need an
    external coordinator; this only covers in-process sharing.
    """
    import hashlib
    key = (str(environment).upper().strip(),
           hashlib.sha256(f"{identifier}\0{api_key}".encode("utf-8")).hexdigest())
    with _SHARED_REST_GATES_LOCK:
        gate = _SHARED_REST_GATES.get(key)
        if gate is None:
            gate = _SHARED_REST_GATES[key] = RestCooldown()
        return gate


class CapitalReadOnly:
    def __init__(self, api_key: str, identifier: str, password: str, environment: str = 'DEMO'):
        if not (api_key and identifier and password):
            raise FeedError('Brak kluczy CAPITAL_API_KEY / CAPITAL_IDENTIFIER / CAPITAL_PASSWORD')
        self.environment = str(environment).upper().strip()
        if self.environment not in API_BASE:
            raise FeedError('Nieznane środowisko API: wybierz DEMO albo LIVE.')
        self.base_url = API_BASE[self.environment]
        self.api_key, self.identifier, self.password = api_key.strip(), identifier.strip(), password
        self.session = requests.Session()
        self.cst = self.token = None
        self.session_started = 0
        self._auth_lock = RLock()
        self._rest_gate = shared_rest_gate(self.environment, self.api_key, self.identifier)

    def _rest_call(self,method,*args,**kwargs):
        gate=getattr(self,"_rest_gate",None)
        if gate is None:
            gate=self._rest_gate=RestCooldown()
        gate.check()
        response=getattr(self.session,method)(*args,**kwargs)
        gate.record(response)
        return response

    def headers(self):
        # Protect CST/token replacement from the concurrent READ-ONLY quote
        # observer. The main scanner owns session authentication/renewal.
        with self._auth_lock:
            if not self.cst or time.time() - self.session_started >= 480:
                # POST /session is authentication only, NEVER an order.
                try:
                    r = self._rest_call('post',f'{self.base_url}/api/v1/session',
                        headers={'X-CAP-API-KEY':self.api_key,
                                 'Content-Type':'application/json'},
                        json={'identifier':self.identifier, 'password':self.password,
                              'encryptedPassword':False}, timeout=10)
                    r.raise_for_status()
                    new_cst=r.headers.get('CST')
                    new_token=r.headers.get('X-SECURITY-TOKEN')
                    if not new_cst or not new_token:
                        raise FeedError('Brak tokenów sesji')
                    # Publish both credentials together under the lock.
                    self.cst = new_cst
                    self.token = new_token
                    self.session_started = time.time()
                except requests.RequestException as ex:
                    raise FeedError(http_error_message(
                        ex, f'Logowanie Capital.com {self.environment}')) from ex
            return {'X-CAP-API-KEY': self.api_key, 'CST': self.cst,
                    'X-SECURITY-TOKEN': self.token}

    def borrowed_headers(self):
        """Atomic token snapshot for a separate read-only HTTP client.

        Capital REST tokens expire after ten minutes of *inactivity*, NOT
        595 seconds from their initial creation. The 5s observer itself
        keeps an active authenticated session alive. Do not reject tokens
        just because the scanner's login timestamp is old, and do not
        initiate a second login from the observer.
        """
        with self._auth_lock:
            if not self.cst or not self.token or not self.api_key:
                raise FeedError('PAPER_BROKER_SESSION_NOT_READY')
            return {'X-CAP-API-KEY':self.api_key,
                    'CST':self.cst,'X-SECURITY-TOKEN':self.token}

    def candles(self, epic='US500', resolution='MINUTE', count=300, max_spread=2.0):
        if resolution not in PERIOD:
            raise FeedError('Nieobsługiwany interwał')
        if not epic.replace('_','').isalnum():
            raise FeedError('Niepoprawny EPIC')
        try:
            r = self._rest_call('get',f'{self.base_url}/api/v1/prices/{epic}',
                params={'resolution':resolution, 'max':min(int(count), 1000)},
                headers=self.headers(), timeout=12)
            r.raise_for_status()
            # API label is presumed OPEN; trading engine expects CLOSE-time.
            # The newest possibly forming candle is still excluded downstream.
            raw=capital_prices_as_close_times(
                parse_prices(r.json(),quarantine_bad=True),resolution)
            return evaluate_snapshot(raw, epic, resolution, max_spread=max_spread,
                                     source=f'Capital.com {self.environment} REST')
        except requests.RequestException as ex:
            raise FeedError(http_error_message(ex,'Pobieranie świec',epic=epic)) from ex
        except ValueError as ex:
            raise FeedError(f'Niepoprawny JSON API: {ex}') from ex

    def historical_closed_candles(self, epic, resolution, from_open_utc,
                                  to_open_utc, *, max_count=1000):
        """Read historical DEMO bars from explicit Capital OPEN-time window.

        Raw vendor timestamps are mapped to CLOSE exactly once. No trailing
        forming bar is eligible and no historical data is fabricated.
        This method does not execute broker orders or modify live snapshots.
        """
        if self.environment != "DEMO":
            raise FeedError("Backfill history is restricted to DEMO.")
        if resolution not in PERIOD or not epic.replace("_", "").isalnum():
            raise FeedError("Niepoprawny EPIC lub interwal historii.")
        start = pd.Timestamp(from_open_utc)
        end = pd.Timestamp(to_open_utc)
        if start.tzinfo is None or end.tzinfo is None:
            raise FeedError("Backfill wymaga UTC-aware dat.")
        start, end = start.tz_convert("UTC"), end.tz_convert("UTC")
        seconds = PERIOD[resolution]
        if (start > end or int(start.value // 1_000_000_000) % seconds
                or int(end.value // 1_000_000_000) % seconds):
            raise FeedError("Niepoprawny lub niewyrownany zakres swiec.")
        count = int(max_count)
        if not 1 <= count <= 1000 or (end-start) > pd.Timedelta(seconds=1000*seconds):
            raise FeedError("Przekroczony limit pojedynczego zakresu historii.")
        try:
            rsp = self._rest_call('get',
                f"{self.base_url}/api/v1/prices/{epic}",
                params={"resolution": resolution, "max": count,
                        "from": start.strftime("%Y-%m-%dT%H:%M:%S"),
                        "to": end.strftime("%Y-%m-%dT%H:%M:%S")},
                headers=self.headers(), timeout=12)
            rsp.raise_for_status()
            payload = rsp.json()
        except requests.RequestException as exc:
            raise FeedError(http_error_message(
                exc, "Historia Capital DEMO", epic=epic)) from exc
        except ValueError as exc:
            raise FeedError("Niepoprawny JSON historii Capital.") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("prices"), list):
            raise FeedError("Brak listy historycznych swiec Capital.")
        if not payload["prices"]:
            return pd.DataFrame(columns=("Open","High","Low","Close","Spread"),
                                index=pd.DatetimeIndex([],tz="UTC",name="time"))
        raw = parse_prices(payload, quarantine_bad=False)
        if (raw.index[0] < start or raw.index[-1] > end):
            raise FeedError("Broker zwrocil swiece spoza wymaganego zakresu.")
        shifted = capital_prices_as_close_times(raw, resolution)
        # Historical read must never contain a live/forming bar.
        now = pd.Timestamp.now(tz="UTC")
        if shifted.index[-1] >= now:
            raise FeedError("Niedomknieta swieca w odpowiedzi historycznej.")
        return shifted

    def raw_candle_payload(self, epic='US500', resolution='MINUTE', count=8):
        """Read-only raw Capital JSON for clock diagnostics. NO validation.

        Returns the unmodified payload dict. Used by candle_clock_check to
        report BID/ASK/MID OHLC and crossed records instead of hiding them.
        Never sets FOKUS_CANDLE_TIME_CONFIRMED, never creates positions.
        """
        if resolution not in PERIOD or not epic.replace('_','').isalnum():
            raise FeedError('Niepoprawny EPIC lub interwał diagnostyki')
        try:
            r=self._rest_call('get',f'{self.base_url}/api/v1/prices/{epic}',
                params={'resolution':resolution,'max':min(20,max(4,int(count)))},
                headers=self.headers(), timeout=12)
            r.raise_for_status()
            payload=r.json()
        except requests.RequestException as exc:
            raise FeedError(http_error_message(
                exc,'Odczyt surowych danych zegara',epic)) from exc
        except ValueError as exc:
            raise FeedError('Niepoprawna odpowiedź JSON zegara Capital') from exc
        if not isinstance(payload,dict) or not isinstance(payload.get('prices'),list):
            raise FeedError('API nie zwróciło listy świec do diagnostyki czasu')
        return payload

    def raw_candle_clock_labels(self, epic='US500', resolution='MINUTE', count=8):
        """Read-only raw Capital labels, WITHOUT validating BID/ASK.

        Diagnostic only: corrupt OHLC must not prevent verifying whether the
        vendor stamps the OPEN or CLOSE of a minute. Nothing here sets
        FOKUS_CANDLE_TIME_CONFIRMED, creates positions or saves credentials.
        Compare TWO consecutive *finished* bars with the DEMO terminal.
        """
        if resolution not in PERIOD or not epic.replace('_','').isalnum():
            raise FeedError('Niepoprawny EPIC lub interwał diagnostyki')
        try:
            r=self._rest_call('get',f'{self.base_url}/api/v1/prices/{epic}',
                params={'resolution':resolution,'max':min(20,max(4,int(count)))},
                headers=self.headers(), timeout=12)
            r.raise_for_status()
            payload=r.json()
        except requests.RequestException as exc:
            raise FeedError(http_error_message(
                exc,'Odczyt surowych etykiet czasu',epic)) from exc
        except ValueError as exc:
            raise FeedError('Niepoprawna odpowiedź JSON zegara Capital') from exc
        items=payload.get('prices') if isinstance(payload,dict) else None
        if not isinstance(items,list) or not items:
            raise FeedError('API nie zwróciło świec do diagnostyki czasu')
        labels=[]
        for item in items:
            if not isinstance(item,dict) or not item.get('snapshotTimeUTC'):
                raise FeedError('Brak snapshotTimeUTC w danych zegara')
            stamp=pd.to_datetime(item['snapshotTimeUTC'],utc=True,errors='coerce')
            if pd.isna(stamp):
                raise FeedError('Niepoprawna etykieta snapshotTimeUTC')
            labels.append(stamp)
        labels.sort()
        if len(labels)!=len(set(labels)):
            raise FeedError('Powielone etykiety UTC w próbie zegara')
        if any(int(t.value//1_000_000_000)%PERIOD[resolution] for t in labels):
            raise FeedError('Etykiety UTC niezgodne z interwałem')
        return tuple(t.to_pydatetime() for t in labels)

    def raw_candle_time_diagnostic(self, epic='US500', resolution='MINUTE', count=8):
        """Owner-triggered read-only diagnostic: INCLUDE latest possibly forming bar.

        Does not send orders, does not store authentication headers and
        does not modify candle closed/open assumptions in the trading engine.
        """
        if resolution not in PERIOD or not epic.replace('_','').isalnum():
            raise FeedError('Niepoprawny interwał/instrument diagnostyki')
        try:
            r=self._rest_call('get',f'{self.base_url}/api/v1/prices/{epic}',
                params={'resolution':resolution,'max':min(20,max(4,int(count)))},
                headers=self.headers(),timeout=12)
            r.raise_for_status()
            return parse_prices(r.json())
        except requests.RequestException as ex:
            raise FeedError(http_error_message(ex,'Diagnostyka timestampów',epic)) from ex

    def forming_candle(self, epic='US500', resolution='MINUTE', *,
                       now=None):
        """Optional UI-only INCOMPLETE OHLC from Capital /prices, max=2.

        Same endpoint as older SP500 v7, but NO historical arrows, no PAPER
        signals, no stored strategy candles. A current OPEN-labelled last bar
        must be fresh: an old bar is NEVER portrayed as a live moving candle.
        """
        if resolution not in PERIOD or not epic.replace('_','').isalnum():
            raise FeedError('Niepoprawny EPIC lub interwał świecy w trakcie')
        try:
            r=self._rest_call('get',f'{self.base_url}/api/v1/prices/{epic}',
                params={'resolution':resolution,'max':2},
                headers=self.headers(),timeout=8)
            r.raise_for_status()
            payload=r.json()
            items=payload.get("prices") if isinstance(payload,dict) else None
            if not isinstance(items,list) or not items:
                raise FeedError("Brak świec API do podglądu LIVE")
            # The previous bar may be corrupt while the latest is valid.
            # Never let a bad PREVIOUS bar suppress the actual live preview.
            # But if the latest is bad, do not use an older bar as LIVE.
            latest=max(items,key=lambda it:pd.Timestamp(it["snapshotTimeUTC"]))
            raw=parse_prices({"prices":[latest]})
        except requests.RequestException as exc:
            raise FeedError(http_error_message(exc,'Świeca bieżąca',epic)) from exc
        if raw.empty:
            raise FeedError('Brak świecy bieżącej w /prices')
        now=now or datetime.now(timezone.utc)
        if now.tzinfo is None:
            raise ValueError('Wymagany UTC datetime z tzinfo')
        open_time=raw.index[-1]
        delta=(pd.Timestamp(now)-open_time).total_seconds()
        if not (-5<=delta<=PERIOD[resolution]+5):
            raise FeedError(f'Bieżąca świeca /prices jest nieaktualna: {delta:.0f}s')
        row=raw.iloc[-1]
        close_time=open_time+pd.Timedelta(seconds=PERIOD[resolution])
        return {
            "time":close_time,
            "Open":float(row["Open"]),"High":float(row["High"]),
            "Low":float(row["Low"]),"Close":float(row["Close"]),
            "bid":float(row["Bid"]),"ask":float(row["Ask"]),
            "spread":float(row["Spread"]),
            "epic":epic,"environment":self.environment,
            "timeframe":resolution,"last_tick":open_time,
            "source":"Capital.com /prices • bieżąca OHLC",
            "samples":0,
        }

    def market_quote(self, epic: str = 'US500') -> MarketQuote:
        """Read-only UTC-timestamped quote from documented markets list API.

        Capital's SINGLE market details /markets/{epic} example has only
        snapshot.updateTime (not guaranteed UTC). The old 5S collector
        required snapshot.updateTimeUTC, so it silently labelled good
        current BID/ASK as stale. GET /markets?epics=US500 documents an
        unambiguous updateTimeUTC on the exact market row.

        Never interpret updateTime without a timezone as UTC. If UTC is
        missing from the list row, parse_market_quote returns fresh=False
        and the UI will NOT present it as current.
        """
        if not epic.replace('_','').isalnum():
            raise FeedError('Niepoprawny EPIC')
        try:
            r=self._rest_call('get',f'{self.base_url}/api/v1/markets',
                params={'epics':epic},headers=self.headers(),timeout=8)
            r.raise_for_status()
            data=r.json()
            markets=data.get('markets') if isinstance(data,dict) else None
            if not isinstance(markets,list):
                raise FeedError('Bieżąca cena: brak listy markets API')
            matches=[v for v in markets
                     if isinstance(v,dict) and v.get('epic')==epic]
            if len(matches)!=1:
                raise FeedError('Bieżąca cena: brak jednoznacznego rynku EPIC')
            # Normalize only the documented exact market row, not results
            # for other products. Keep timestamp validation unchanged.
            return parse_market_quote(
                {'instrument':{'epic':epic},'snapshot':matches[0]},
                epic,self.environment)
        except requests.RequestException as ex:
            raise FeedError(http_error_message(ex,'Bieżąca cena',epic)) from ex
        except (ValueError,TypeError,AttributeError) as ex:
            raise FeedError('Błędny JSON bieżącej ceny Capital.com') from ex

    def market_state(self, epic: str = 'US500') -> str:
        """Read-only instrument status; do not infer trading hours from the clock."""
        if not epic.replace('_','').isalnum():
            raise FeedError('Niepoprawny EPIC')
        try:
            r = self._rest_call('get',f'{self.base_url}/api/v1/markets/{epic}',
                headers=self.headers(),timeout=12)
            r.raise_for_status()
            payload = r.json()
            snapshot = payload.get('snapshot') or {}
            instrument = payload.get('instrument') or {}
            raw = snapshot.get('marketStatus') or instrument.get('marketStatus')
            if raw is None:
                return 'UNKNOWN'
            return str(raw).upper()
        except requests.RequestException as ex:
            raise FeedError(http_error_message(ex,'Status instrumentu',epic=epic)) from ex
        except (ValueError,TypeError,AttributeError) as ex:
            raise FeedError('Błędny JSON statusu rynku Capital.com') from ex

    def search_markets(self, term='US500'):
        """Find the actual EPIC in the selected account (READ-ONLY GET)."""
        try:
            r = self._rest_call('get',f'{self.base_url}/api/v1/markets',
                params={'searchTerm':str(term).strip()[:60]},headers=self.headers(),timeout=12)
            r.raise_for_status()
            markets = r.json().get('markets',[])
            return [{'EPIC':m.get('epic',''), 'Nazwa':m.get('instrumentName',''),
                     'Status':m.get('marketStatus','')} for m in markets[:30]]
        except requests.RequestException as ex:
            raise FeedError(http_error_message(ex,'Wyszukiwanie instrumentów')) from ex
        except ValueError as ex:
            raise FeedError('Nieprawidłowa odpowiedź JSON wyszukiwarki instrumentów') from ex

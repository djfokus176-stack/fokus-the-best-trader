"""Read-only fast terminal cache policy. Does not authorize trades."""
import pandas as pd

SIGNAL_POLL_SECONDS=3
OHLC_RETRY_SECONDS=5
OHLC_NORMAL_SECONDS=30

def quote_timing(record,now=None):
    """Observed timestamp ages, not measured exchange-to-screen latency."""
    result={"vendor_age_seconds":None,"received_age_seconds":None,"vendor_to_worker_seconds":None}
    if not isinstance(record,dict):return result
    at=pd.Timestamp.now(tz="UTC") if now is None else pd.Timestamp(now)
    if pd.isna(at) or at.tzinfo is None:return result
    def parsed(k):
        try:
            t=pd.Timestamp(record.get(k))
            return t if not pd.isna(t) and t.tzinfo is not None else None
        except (ValueError,TypeError,OverflowError):return None
    vendor,received=parsed("broker_update_utc"),parsed("received_utc")
    if vendor is not None:result["vendor_age_seconds"]=round((at-vendor).total_seconds(),3)
    if received is not None:result["received_age_seconds"]=round((at-received).total_seconds(),3)
    if vendor is not None and received is not None:
        result["vendor_to_worker_seconds"]=round((received-vendor).total_seconds(),3)
    return result

def archive_due(cached,clock,tf_minutes,now):
    if "frame" not in cached:return clock-cached.get("attempt",-1e9)>=OHLC_RETRY_SECONDS
    last=cached["frame"].index[-1]
    expected=pd.Timestamp(now).floor(f"{tf_minutes}min")
    # Give the confirmed-bar worker time to archive. No partial data added.
    behind=last<expected and (pd.Timestamp(now)-expected).total_seconds()>=8
    return clock-cached.get("attempt",-1e9)>=(OHLC_RETRY_SECONDS if behind else OHLC_NORMAL_SECONDS)

def refresh_signal_cache(cached,clock,remote):
    """Probe only revision each 3 s; fetch whole payload on change.
    A failed read clears the current signal; it cannot reauthorize an old one.
    """
    if clock-cached.get("signal_attempt",-1e9)<SIGNAL_POLL_SECONDS:return cached
    out={**cached,"signal_attempt":clock,"signal_error":None}
    try:
        revision=remote.fetch_version()
        if revision!=out.get("version") or not out.get("payload"):
            actual,payload=remote.fetch()
            if actual<revision:raise ValueError("Checkpoint revision regressed")
            out.update(version=actual,payload=payload)
    except Exception as exc:
        out.update(payload={},signal_error=type(exc).__name__)
    return out

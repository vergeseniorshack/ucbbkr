# free signals: https://194-242-56-10.sslip.io/m/gh
"""Chart timeframes built from the two intervals the providers serve (1h, 1d).

4H and 1W are aggregated here rather than fetched: Coinbase has no 4-hour granularity, and one
aggregation rule for both asset classes keeps the chart consistent. Buckets follow TradingView:
crypto 4H on UTC 00/04/08…, US 4H as the first four session hours and the remainder, weekly
bars from the first session of the week. Signals never run on these bars; they are a view.
"""
import datetime as dt
from zoneinfo import ZoneInfo

from us_sessions import HOLIDAYS, bounds

NY = ZoneInfo('America/New_York')
UTC = dt.timezone.utc
# tf -> provider interval it is built from
TIMEFRAMES = {'1h': '1h', '4h': '1h', '1d': '1d', '1w': '1d'}


def _bucket(t, tf, crypto):
    if crypto:
        if tf == '4h':
            return t // 14400
        d = dt.datetime.fromtimestamp(t, UTC).date()
        return d - dt.timedelta(days=d.weekday())
    d = dt.datetime.fromtimestamp(t, NY).date()
    return d - dt.timedelta(days=d.weekday()) if tf == '1w' else d


def resample(bars, tf, crypto):
    """Aggregate completed provider bars into tf bars.

    Returns (completed, forming). The last bucket is `forming` while more provider bars still
    belong to it; callers may draw it but must not feed it to indicators (no repainting).
    """
    if TIMEFRAMES.get(tf) == tf or not bars:
        return list(bars), None
    groups, last = [], None
    for b in bars:
        key = _bucket(b['time'], tf, crypto)
        # US 4H: each session day splits into its first four hours and the remainder.
        if key != last or (tf == '4h' and not crypto and len(groups[-1]) == 4):
            groups.append([])
            last = key
        groups[-1].append(b)
    out = [{'time': g[0]['time'], 'open': g[0]['open'], 'high': max(x['high'] for x in g),
            'low': min(x['low'] for x in g), 'close': g[-1]['close'], 'volume': sum(x['volume'] for x in g)}
           for g in groups]
    if _forming(groups[-1], tf, crypto):
        return out[:-1], out[-1]
    return out, None


def _session_left(day):
    """A weekday that may still hold a US session (years without a published calendar count as open)."""
    return day.weekday() < 5 and (day.year not in HOLIDAYS or bounds(day) is not None)


def _forming(group, tf, crypto):
    t = group[-1]['time']
    if crypto:
        if tf == '4h':
            return t < t // 14400 * 14400 + 3 * 3600
        return dt.datetime.fromtimestamp(t, UTC).weekday() < 6
    d = dt.datetime.fromtimestamp(t, NY).date()
    if tf == '4h':
        hours = bounds(d)
        close = hours[1] if hours else dt.datetime.combine(d, dt.time(16), NY)
        return len(group) < 4 and t + 3600 < close.timestamp()
    return any(_session_left(d + dt.timedelta(days=k)) for k in range(1, 5 - d.weekday()))

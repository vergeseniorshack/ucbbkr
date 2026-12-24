# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Market environment for paper-account leverage (a sizing option, not an entry signal).

Price part of "Market Action Pulse" plus the VIX term structure from "VIX Mood Ring"
(ChartsLector/TV-Indicators; formulas re-implemented). McClellan breadth is left out: no free
daily advance / decline source. Every reading uses completed daily closes only.

- weekly trend (RSP, equal-weight S&P 500): week close > SMA10w and > SMA20w and SMA10w > SMA20w;
  the current week's close is the day's close, earlier weeks use their last session.
- daily trend (RSP): close > EMA10, close > EMA20 and EMA10 > EMA20.
- term structure: VIX / VIX3M < 1 (contango); at or above 1 the curve is flat or inverted (fear).

State on a close: tailwind = all three hold; neutral = weekly trend and contango;
headwind = otherwise. Gross exposure cap for the next open: tailwind = the account's maximum,
neutral = 1x, headwind = 0.5x (no borrowing at or below 1x).
"""
import datetime as dt

import market
from indicators import ema, sma
from us_sessions import NY, bounds

SYMBOLS = ('RSP', '^VIX', '^VIX3M')
LABELS = {'tailwind': '顺风', 'neutral': '中性', 'headwind': '逆风'}
NEUTRAL, HEADWIND = 1.0, 0.5
SETTLE = 45 * 60


def day_of(t):
    return dt.datetime.fromtimestamp(t, NY).date().isoformat()


def multiplier(state, maximum):
    return {'tailwind': maximum, 'neutral': min(NEUTRAL, maximum), 'headwind': min(HEADWIND, maximum)}[state]


def states(bars):
    """{date: reading} for every RSP close with a complete reading; bars maps symbol -> daily bars."""
    rsp = bars['RSP']
    vix = {day_of(b['time']): b['close'] for b in bars['^VIX']}
    vix3m = {day_of(b['time']): b['close'] for b in bars['^VIX3M']}
    c = [b['close'] for b in rsp]
    e10, e20 = ema(c, 10), ema(c, 20)
    weeks, out = [], {}
    for i, b in enumerate(rsp):
        d = dt.datetime.fromtimestamp(b['time'], NY).date()
        if i and dt.datetime.fromtimestamp(rsp[i - 1]['time'], NY).date().isocalendar()[:2] != d.isocalendar()[:2]:
            weeks.append(c[i - 1])
        series = weeks[-19:] + [c[i]]
        day = d.isoformat()
        if len(series) < 20 or e20[i] is None or day not in vix or day not in vix3m or not vix3m[day]:
            continue
        w10, w20 = sma(series, 10)[-1], sma(series, 20)[-1]
        weekly = c[i] > w10 and c[i] > w20 and w10 > w20
        daily = c[i] > e10[i] and c[i] > e20[i] and e10[i] > e20[i]
        ratio = vix[day] / vix3m[day]
        state = 'tailwind' if weekly and daily and ratio < 1 else 'neutral' if weekly and ratio < 1 else 'headwind'
        out[day] = dict(state=state, label=LABELS[state], weekly=weekly, daily=daily, ratio=ratio,
                        rsp=c[i], w10=w10, w20=w20, vix=vix[day], vix3m=vix3m[day])
    return out


def load(target, long=False):
    """Daily bars for the environment, fetched after `target` settled; (bars, problems)."""
    ready = None if long else (bounds(target)[1] + dt.timedelta(seconds=SETTLE)).timestamp()
    out, problems = {}, {}
    for symbol in SYMBOLS:
        key = f'regime:{symbol}:1d' + (':long' if long else '')
        try:
            value, _, error = market.cached(key, 20 * 3600, lambda s=symbol: market.yahoo(s, '1d', long=long), ready)
        except ValueError as exc:
            problems[symbol] = str(exc)
            continue
        if error:
            problems[symbol] = error
        out[symbol] = value['bars']
    return out, problems


def vix_closes(bars=None):
    """{session date: VIX close} from loaded environment bars, else from the cache only (never fetches)."""
    series = (bars or {}).get('^VIX')
    if series:
        return {day_of(b['time']): b['close'] for b in series}
    out = {}
    for key in ('regime:^VIX:1d:long', 'regime:^VIX:1d'):
        cached = market.peek(key)
        out.update({day_of(b['time']): b['close'] for b in (cached or {}).get('bars', [])})
    return out

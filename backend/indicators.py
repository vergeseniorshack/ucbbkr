# This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
# If a copy of the MPL was not distributed with this file, You can obtain one at http://mozilla.org/MPL/2.0/.
"""Classic chart studies, ported from piecioshka/tradingview-pine-scripts (MPL-2.0) with Pine semantics.

Every series is causal (value i uses bars 0..i only) and None during warm-up, so the same
function can drive a chart overlay and a backtest signal. src/indicators.ts mirrors this file
for the chart; tests/test_indicators.py checks that the two agree bar for bar.
"""
import math


def sma(values, n):
    out, run, count = [None] * len(values), 0.0, 0
    for i, v in enumerate(values):
        if v is None:
            run, count = 0.0, 0
            continue
        run += v
        count += 1
        if count > n:
            run -= values[i - n]
            count = n
        if count == n:
            out[i] = run / n
    return out


def stdev(values, n):
    """Population standard deviation (Pine ta.stdev default)."""
    mean = sma(values, n)
    out = [None] * len(values)
    for i in range(n - 1, len(values)):
        if mean[i] is not None:
            out[i] = math.sqrt(max(0.0, sum((x - mean[i]) ** 2 for x in values[i - n + 1:i + 1]) / n))
    return out


def _smooth(values, n, alpha):
    """Pine-style recursive average seeded with the SMA of its first n defined values."""
    out, seed, value = [None] * len(values), [], None
    for i, v in enumerate(values):
        if v is None:
            continue
        if value is None:
            seed.append(v)
            if len(seed) == n:
                value = sum(seed) / n
                out[i] = value
            continue
        value = alpha * v + (1 - alpha) * value
        out[i] = value
    return out


def ema(values, n):
    return _smooth(values, n, 2 / (n + 1))


def rma(values, n):
    return _smooth(values, n, 1 / n)


def rsi(closes, n=14):
    up = [None] + [max(b - a, 0.0) for a, b in zip(closes, closes[1:])]
    down = [None] + [max(a - b, 0.0) for a, b in zip(closes, closes[1:])]
    u, d = rma(up, n), rma(down, n)
    out = [None] * len(closes)
    for i in range(len(closes)):
        if u[i] is None:
            continue
        out[i] = 100.0 if d[i] == 0 else 0.0 if u[i] == 0 else 100 - 100 / (1 + u[i] / d[i])
    return out


def macd(closes, fast=12, slow=26, signal=9):
    f, s = ema(closes, fast), ema(closes, slow)
    line = [a - b if a is not None and b is not None else None for a, b in zip(f, s)]
    sig = ema(line, signal)
    hist = [a - b if a is not None and b is not None else None for a, b in zip(line, sig)]
    return {'macd': line, 'signal': sig, 'hist': hist}


def bollinger(closes, n=20, k=2.0):
    mid, sd = sma(closes, n), stdev(closes, n)
    return {'mid': mid,
            'upper': [m + k * s if m is not None else None for m, s in zip(mid, sd)],
            'lower': [m - k * s if m is not None else None for m, s in zip(mid, sd)]}


def stochastic(bars, n=14, k_smooth=3, d_len=3):
    raw = [None] * len(bars)
    for i in range(n - 1, len(bars)):
        hi = max(b['high'] for b in bars[i - n + 1:i + 1])
        lo = min(b['low'] for b in bars[i - n + 1:i + 1])
        raw[i] = 100 * (bars[i]['close'] - lo) / (hi - lo) if hi > lo else 50.0
    k = sma(raw, k_smooth)
    return {'k': k, 'd': sma(k, d_len)}


GMMA_SHORT = (3, 5, 8, 10, 12, 15)
GMMA_LONG = (30, 35, 40, 45, 50, 60)


def gmma(closes):
    return {'short': [ema(closes, n) for n in GMMA_SHORT], 'long': [ema(closes, n) for n in GMMA_LONG]}


def atr(bars, n=14):
    """Pine ta.atr: Wilder average of true range; the first bar's range is high - low."""
    tr = [bars[0]['high'] - bars[0]['low']] if bars else []
    tr += [max(b['high'] - b['low'], abs(b['high'] - a['close']), abs(b['low'] - a['close'])) for a, b in zip(bars, bars[1:])]
    return rma(tr, n)


# Candle Stage Analysis (ChartsLector/TV-Indicators, after @TradeDudeNYC); the formulas are re-implemented,
# no code copied. 1 basing, 2 advancing, 3 fading, 4 declining; letters grade the state within a stage.
STAGE_NAMES = {'1A': '筑底', '1B': '均值回归', '2A': '多头趋势', '2B': '突破确认', '2C': '多头过度延伸',
               '2D': '多头衰竭', '3A': '多头转弱', '3B': '转弱确认', '4A': '空头趋势', '4B': '破位确认',
               '4C': '空头过度延伸', 'NA': '未定义'}


def stage(bars, lookback=20, extended=7.0, exhausted=11.0):
    """Stage label per bar plus the ATR-percent extension from SMA50.

    extension = ((close - SMA50) / SMA50) / (ATR14 / close): how many daily ranges price sits above
    the 50-bar mean. Priority follows the source: 2D, 2C, 4C, 3A, 3B, 2A/2B, 4A/4B, 1A, 1B, NA.
    """
    c = [b['close'] for b in bars]
    e10, e20, s50, rng = ema(c, 10), ema(c, 20), sma(c, 50), atr(bars)
    labels, ext = [None] * len(bars), [None] * len(bars)
    for i in range(max(lookback, 1), len(bars)):
        if None in (e10[i], e20[i], s50[i], rng[i]) or rng[i] <= 0:
            continue
        x = ((c[i] - s50[i]) / s50[i]) / (rng[i] / c[i])
        ext[i] = x
        up = c[i] >= e10[i] >= e20[i] >= s50[i]
        down = c[i] < e20[i] and e10[i] < e20[i] < s50[i]
        spread = max(e10[i], e20[i], s50[i]) - min(e10[i], e20[i], s50[i])
        basing = abs(c[i] - s50[i]) < rng[i] and spread < 1.5 * rng[i]
        below = e10[i] < e20[i] < c[i] < s50[i]
        ext_bear = down and x < -extended
        rising = e10[i - 1] is not None and e10[i] >= e10[i - 1]
        breakout = c[i] >= max(b['high'] for b in bars[i - lookback:i])
        breakdown = c[i] < min(b['low'] for b in bars[i - lookback:i])
        if up and x >= exhausted:
            s = '2D'
        elif up and x >= extended:
            s = '2C'
        elif ext_bear:
            s = '4C'
        elif c[i] >= s50[i] and e10[i] >= e20[i] and (c[i] < e10[i] or not rising):
            s = '3A'
        elif c[i] >= s50[i] and e10[i] < e20[i]:
            s = '3B'
        elif up:
            s = '2B' if breakout else '2A'
        elif down:
            s = '4B' if breakdown else '4A'
        elif basing or below:
            s = '1A'
        elif c[i] > e20[i] and e10[i] >= e20[i]:
            s = '1B'
        else:
            s = 'NA'
        labels[i] = s
    return {'stage': labels, 'extension': ext}


def density(bars, extreme=10, spread_len=3, density_len=30, spread_factor=1.4, density_factor=2.0, close_pct=0):
    """Accumulation (+1) / distribution (-1) density: heavy volume, small range, at a fresh extreme.

    Averages end at the previous bar so the signal bar does not raise its own threshold.
    """
    spread = [b['high'] - b['low'] for b in bars]
    dens = [b['volume'] / max(s, 0.01 if b['close'] >= 1 else 0.0001) for b, s in zip(bars, spread)]
    avg_spread, avg_dens = sma(spread, spread_len), sma(dens, density_len)
    out = [0] * len(bars)
    for i in range(max(extreme, spread_len, density_len), len(bars)):
        b = bars[i]
        if b['volume'] <= 0 or dens[i] < density_factor * avg_dens[i - 1] or spread[i] > spread_factor * avg_spread[i - 1]:
            continue
        from_low = (b['close'] - b['low']) / spread[i] * 100 if spread[i] > 0 else 100
        from_high = (b['high'] - b['close']) / spread[i] * 100 if spread[i] > 0 else 100
        if b['low'] <= min(x['low'] for x in bars[i - extreme:i]) and from_low >= close_pct:
            out[i] = 1
        elif b['high'] >= max(x['high'] for x in bars[i - extreme:i]) and from_high >= close_pct:
            out[i] = -1
    return out


def divergences(bars, osc, left=5, right=5, lo=5, hi=60):
    """Regular RSI divergences, flagged on the bar that confirms the pivot (right bars later).

    Bull: oscillator pivot low higher than the previous one while price made a lower low.
    Bear: oscillator pivot high lower than the previous one while price made a higher high.
    """
    out = [0] * len(bars)
    last = {'low': None, 'high': None}
    for i in range(left + right, len(bars)):
        p = i - right
        window = osc[p - left:i + 1]
        if any(v is None for v in window):
            continue
        others = window[:left] + window[left + 1:]
        for kind in ('low', 'high'):
            pivot = all(osc[p] < v for v in others) if kind == 'low' else all(osc[p] > v for v in others)
            if not pivot:
                continue
            prev = last[kind]
            if prev is not None and lo <= i - prev - 1 <= hi:
                q = prev - right
                if kind == 'low' and osc[p] > osc[q] and bars[p]['low'] < bars[q]['low']:
                    out[i] = 1
                if kind == 'high' and osc[p] < osc[q] and bars[p]['high'] > bars[q]['high']:
                    out[i] = -1
            last[kind] = i
    return out


def last_time_at(bars, price, skip=1):
    """Index of the nearest earlier bar whose range covered `price` (Pine: Last Time at Price)."""
    for i in range(len(bars) - 1 - skip, -1, -1):
        if bars[i]['low'] <= price <= bars[i]['high']:
            return i
    return None

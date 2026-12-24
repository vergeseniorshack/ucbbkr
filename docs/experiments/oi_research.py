# free signals: https://194-242-56-10.sslip.io/m/gh
"""Research-only: does perpetual-futures open interest (OI) add anything to the app's crypto rules?

OI comes from Binance's public USD-M "metrics" archive (oi_fetch.py downloads it; 5-minute
stamps, 2021-12 onwards). Prices are the app's own cached Coinbase spot bars, so every rule
trades exactly what the app would trade; OI is only extra information read at each bar.

Causality: a bar's OI is the snapshot taken 10 minutes before that bar closes (HH:50 of its
last hour), and the engine fills at the next bar's open. OI is measured in coins, not dollars,
so a price rise alone does not count as "OI rising".

Part 1 reads forward returns by price/OI quadrant on non-overlapping windows (no engine, no
costs). Part 2 runs fixed rules through the basket engine (common split, 10+5 bps, same
checks). Thresholds were chosen before looking: N = 5 daily bars / 24 hourly bars, extremes =
the trailing-year 10% / 20% tails. Reads local files and the cache only; never fetches.

    python3 docs/experiments/oi_fetch.py          # once
    python3 docs/experiments/oi_research.py
"""
import bisect
import datetime as dt
import json
import math
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import trader_ideas as T  # noqa: E402  (pools, engine hooks, alpha/beta row)
import market  # noqa: E402
import strategy as S  # noqa: E402

ROOT = Path(__file__).resolve().parents[2] / 'data' / 'binance-metrics'
PAIRS = {'BTC-USD': 'BTCUSDT', 'ETH-USD': 'ETHUSDT', 'SOL-USD': 'SOLUSDT'}
START = int(dt.datetime(2021, 12, 1, tzinfo=dt.timezone.utc).timestamp())
STEP = {'1d': 86400, '1h': 3600}
# Look-back for "how much did OI change" and for the trailing percentile window.
SPEC = {'1d': dict(n=5, look=365), '1h': dict(n=24, look=24 * 60)}
META, FEATS = {}, {}
utc = lambda t: dt.datetime.fromtimestamp(t, dt.timezone.utc)


def load(interval):
    histories = {}
    for sym, pair in PAIRS.items():
        snap = {r[0]: r for r in json.loads((ROOT / f'{pair}-1h.json').read_text())}
        cached = market.peek(f'bars:{sym}:{interval}:long')
        bars = [b for b in cached['bars'] if b['time'] >= START]
        meta = [snap.get(b['time'] + STEP[interval] - 600) for b in bars]
        first = next(i for i, m in enumerate(meta) if m)
        histories[sym] = bars[first:]
        META[id(histories[sym])] = (interval, meta[first:])
    return histories


def trailing_pct(values, look):
    """Share of the previous `look` defined values strictly below today's (None until half full)."""
    out, window, ordered = [None] * len(values), [], []
    for i, v in enumerate(values):
        if v is None:
            continue
        if len(ordered) >= look // 2:
            out[i] = bisect.bisect_left(ordered, v) / len(ordered)
        window.append(v)
        bisect.insort(ordered, v)
        if len(window) > look:
            ordered.pop(bisect.bisect_left(ordered, window.pop(0)))
    return out


def feats(bars):
    if id(bars) in FEATS:
        return FEATS[id(bars)]
    interval, meta = META[id(bars)]
    n, look = SPEC[interval]['n'], SPEC[interval]['look']
    oi = [m[1] if m and m[1] else None for m in meta]
    # Top-trader long/short position ratio; the archive writes 0 where it has none (most of 2022).
    top = [m[4] if m and m[4] else None for m in meta]
    c = [b['close'] for b in bars]
    doi = [oi[i] / oi[i - n] - 1 if i >= n and oi[i] and oi[i - n] else None for i in range(len(bars))]
    dp = [c[i] / c[i - n] - 1 if i >= n else None for i in range(len(bars))]
    f = dict(n=n, doi=doi, dp=dp, pct=trailing_pct(doi, look), top_pct=trailing_pct(top, look),
             atr=S.features(bars, 'medium')['atr'])
    FEATS[id(bars)] = f
    return f


# ---- Part 1: forward returns by quadrant --------------------------------------------------------
def forward_table(H):
    buckets = {}

    def add(key, x):
        buckets.setdefault(key, []).append(x)
    for bars in H.values():
        f = feats(bars)
        n = f['n']
        for i in range(n, len(bars) - n, n):  # non-overlapping windows
            if f['doi'][i] is None:
                continue
            fwd = 100 * (bars[i + n]['close'] / bars[i]['close'] - 1)
            add('全部', fwd)
            add(('价↑' if f['dp'][i] > 0 else '价↓') + (' OI↑' if f['doi'][i] > 0 else ' OI↓'), fwd)
            if f['pct'][i] is not None:
                if f['pct'][i] <= .2:
                    add('OI 变化落在近一年最低 20%', fwd)
                if f['pct'][i] >= .8:
                    add('OI 变化落在近一年最高 20%', fwd)
                if f['pct'][i] <= .1 and f['dp'][i] < 0:
                    add('去杠杆：价↓ 且 OI 变化最低 10%', fwd)
            if f['top_pct'][i] is not None and f['top_pct'][i] <= .1:
                add('大户多空比近一年最低 10%', fwd)
    base = statistics.mean(buckets['全部'])
    order = ['全部', '价↑ OI↑', '价↑ OI↓', '价↓ OI↑', '价↓ OI↓', 'OI 变化落在近一年最低 20%', 'OI 变化落在近一年最高 20%',
             '去杠杆：价↓ 且 OI 变化最低 10%', '大户多空比近一年最低 10%']
    print(f"{'condition':<26} {'n':>5} {'mean%':>7} {'median%':>8} {'up%':>6} {'t':>6} {'vs all':>7}")
    for k in order:
        xs = buckets.get(k, [])
        if len(xs) < 5:
            print(f'{k:<26} {len(xs):>5}  too few')
            continue
        m, sd = statistics.mean(xs), statistics.stdev(xs)
        t = m / (sd / math.sqrt(len(xs))) if sd else 0
        print(f"{k:<26} {len(xs):>5} {m:+7.2f} {statistics.median(xs):+8.2f} {100 * sum(x > 0 for x in xs) / len(xs):5.1f}% "
              f"{t:+6.2f} {m - base:+7.2f}")


# ---- Part 2: rules through the engine -----------------------------------------------------------
def base(rule, cond=None):
    """An app rule's own signals, with an optional OI condition required on the entry bar."""
    def build(bars):
        sig, _ = S.signals(bars, 'medium', rule)
        if not cond:
            return sig
        f = feats(bars)
        return [dict(x, enter=x['enter'] and bool(cond(f, i))) for i, x in enumerate(sig)]
    return build


def standalone(cond):
    def build(bars):
        f = feats(bars)
        return [dict(enter=bool(i > 0 and cond(f, i)), exit=False, atr=f['atr'][i]) for i in range(len(bars))]
    return build


oi_up = lambda f, i: f['doi'][i] is not None and f['doi'][i] > 0
oi_down = lambda f, i: f['doi'][i] is not None and f['doi'][i] < 0
not_crowded = lambda f, i: f['pct'][i] is not None and f['pct'][i] < .8
flush = lambda f, i: f['pct'][i] is not None and f['pct'][i] <= .1 and f['dp'][i] < 0
shorts_crowded = lambda f, i: f['top_pct'][i] is not None and f['top_pct'][i] <= .1


def filters(rule, name):
    return [(rule, name + ' (基线)', base(rule)), (rule + '+up', name + ' + OI 上升', base(rule, oi_up)),
            (rule + '+down', name + ' + OI 下降', base(rule, oi_down)),
            (rule + '+calm', name + ' + OI 未过热', base(rule, not_crowded))]


def section(H, interval, horizon):
    span = f"{utc(min(b[0]['time'] for b in H.values())):%Y-%m-%d} .. {utc(max(b[-1]['time'] for b in H.values())):%Y-%m-%d}"
    n = SPEC[interval]['n']
    print(f'\n===== {interval} · BTC/ETH/SOL · {span} · OI window {n} bars · Binance perp OI, Coinbase spot prices =====')
    print(f'-- Part 1: next {n}-bar return by condition at the bar close (non-overlapping, no costs) --')
    forward_table(H)
    print(T.HEAD)
    no_target = dict(horizon, reward=50)
    T.show('Part 2a. 现有规则 + OI 入场过滤 (no target · exit on rule / stop / time)',
           T.run(H, filters('trend', '双均线') + filters('macd_zero', 'MACD 零轴下金叉'), **no_target))
    T.show(f"Part 2b. 纯 OI 规则 ({horizon['reward']}R target · {horizon['atr']} ATR stop · {horizon['hold']} bars)",
           T.run(H, [('flush', '去杠杆反弹：价↓+OI 骤降', standalone(flush)),
                     ('crowd', '大户偏空时做多', standalone(shorts_crowded))], **horizon))


if __name__ == '__main__':
    t0 = time.time()
    medium = {k: S.HORIZONS['medium'][k] for k in ('fast', 'slow', 'hold', 'atr', 'reward')}
    short = {k: S.HORIZONS['short'][k] for k in ('fast', 'slow', 'hold', 'atr', 'reward')}
    section(load('1d'), '1d', medium)
    section(load('1h'), '1h', short)
    print(f'elapsed {time.time() - t0:.0f}s', flush=True)

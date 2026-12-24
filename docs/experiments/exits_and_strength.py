# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Research-only, round 2 of walk-forward selection: ideas borrowed from shashankvemuri/Finance.

A. ATR trailing stop (Chandelier). The exit ablation planned in REVIEW 六 (fixed R / trailing
   stop / signal exit only) never tested the trailing stop. The engine's research option
   `trail_atr` raises the stop to (highest high since entry - k x ATR) after each completed bar;
   the raised level applies from the next bar, a gap below it fills at the open, it never lowers.
B. Strength filters on the dual-EMA runner (US pools only):
   - IBD-style weighted relative strength: 0.4/0.2/0.2/0.2 of the 3/6/9/12-month returns,
     stock versus SPY with the same weights (the current filter is a plain 3-month return);
   - Minervini trend template: close > SMA50 > SMA150 > SMA200, SMA200 above its value 21 bars
     earlier, close >= 1.3 x the 252-bar low and >= 0.75 x the 252-bar high, and the 252-bar
     return in the pool's top 30% that day (percentile rank >= 70).

Declared before running (not tuned afterwards): k = 3 ATR (the classic Chandelier multiple, the
rule's own Wilder-14 ATR); hold cap 40 bars (the medium default) or 120; the "trail only"
variants drop the rule's signal exit. All round-1 candidates stay in the set, so the policies
choose among 15 (US) / 12 (crypto) candidates with the same folds, costs and policies.

Caveats carried over: today's constituents (survivorship), trades treated as independent in the
interval, and positions open at a test year's end are closed at that year's last close, which
cuts long holds more often (it biases against the 120-bar variants, not for them).

    python3 docs/experiments/exits_and_strength.py stock etf crypto
"""
import bisect
import sys
import time
from collections import deque
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import walk_forward_select as W  # noqa: E402  (folds, policies, report)
import trader_ideas as T  # noqa: E402
import strategy as S  # noqa: E402

TRAIL = 3
LONG_HOLD = 120
RANK = {}  # id(bars) -> per-bar 252-bar return percentile within the pool (None before 252 bars)
SPY_INDEX = {T.day(b['time']): j for j, b in enumerate(T.SPY)}


def rolling(values, n, pick):
    """Trailing n-value min or max (pick = min / max) including the current value."""
    out, q = [None] * len(values), deque()
    better = (lambda a, b: a <= b) if pick is min else (lambda a, b: a >= b)
    for i, v in enumerate(values):
        while q and better(v, values[q[-1]]):
            q.pop()
        q.append(i)
        if q[0] <= i - n:
            q.popleft()
        if i >= n - 1:
            out[i] = values[q[0]]
    return out


def gated(rule, gate=None, signal_exit=True):
    def build(bars):
        sig, _ = S.signals(bars, 'medium', rule)
        ok = gate(bars) if gate else None
        return [dict(enter=x['enter'] and (ok is None or ok[i]), exit=x['exit'] and signal_exit, atr=x['atr'])
                for i, x in enumerate(sig)]
    return build


def weighted(c, i):
    return sum(w * (c[i] / c[i - n] - 1) for w, n in ((.4, 63), (.2, 126), (.2, 189), (.2, 252)))


def ibd_ok(bars):
    c = [b['close'] for b in bars]
    out = []
    for i, b in enumerate(bars):
        j = SPY_INDEX.get(T.day(b['time']))
        out.append(i >= 252 and j is not None and j >= 252 and weighted(c, i) > weighted(T.spy_close, j))
    return out


def template_ok(bars):
    c = [b['close'] for b in bars]
    m50, m150, m200 = T.sma(c, 50), T.sma(c, 150), T.sma(c, 200)
    lo, hi = rolling([b['low'] for b in bars], 252, min), rolling([b['high'] for b in bars], 252, max)
    rank = RANK[id(bars)]
    return [i >= 252 and None not in (m200[i - 21], rank[i]) and c[i] > m50[i] > m150[i] > m200[i]
            and m200[i] > m200[i - 21] and c[i] >= 1.3 * lo[i] and c[i] >= .75 * hi[i] and rank[i] >= .70
            for i in range(len(bars))]


def prepare(H):
    """Percentile of each symbol's 252-bar return among the pool's symbols on the same date."""
    by_day = {}
    for bars in H.values():
        for i in range(252, len(bars)):
            by_day.setdefault(T.day(bars[i]['time']), []).append(bars[i]['close'] / bars[i - 252]['close'] - 1)
    for v in by_day.values():
        v.sort()
    for bars in H.values():
        out = [None] * len(bars)
        for i in range(252, len(bars)):
            v = by_day[T.day(bars[i]['time'])]
            if len(v) >= 5:
                out[i] = bisect.bisect_right(v, bars[i]['close'] / bars[i - 252]['close'] - 1) / len(v)
        RANK[id(bars)] = out


NEW = [
    ('trend_trail', '双均线 · 3ATR 追踪止损', T.make('trend'), True, False, dict(trail=TRAIL)),
    ('trend_trail120', '双均线 · 追踪止损 · 上限 120 根', T.make('trend'), True, False,
     dict(trail=TRAIL, hold=LONG_HOLD)),
    ('trend_trail_only', '双均线 · 只用追踪止损离场 · 120', gated('trend', signal_exit=False), True, False,
     dict(trail=TRAIL, hold=LONG_HOLD)),
    ('breakout_trail', '突破 · 3ATR 追踪止损', T.make('breakout'), True, False, dict(trail=TRAIL)),
    ('breakout_trail120', '突破 · 追踪止损 · 上限 120 根', T.make('breakout'), True, False,
     dict(trail=TRAIL, hold=LONG_HOLD)),
    ('breakout_trail_only', '突破 · 只用追踪止损离场 · 120', gated('breakout', signal_exit=False), True, False,
     dict(trail=TRAIL, hold=LONG_HOLD)),
    ('trend_ibd', '双均线 · 不设止盈 + 加权相对强度', gated('trend', ibd_ok), True, True),
    ('trend_template', '双均线 · 不设止盈 + 趋势模板', gated('trend', template_ok), True, True),
]
CANDIDATES = W.CANDIDATES + NEW

if __name__ == '__main__':
    t0 = time.time()
    for pool in sys.argv[1:] or ('stock', 'etf', 'crypto'):
        W.evaluate(pool, CANDIDATES, prepare=prepare, detail=True)
        print(f'elapsed {time.time() - t0:.0f}s', flush=True)

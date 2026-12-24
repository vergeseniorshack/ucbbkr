"""Research-only: ChartsLector/TV-Indicators ideas on the cached 10-year daily pools (REVIEW 十六).

1. ATR extension from SMA50 (ATR Matrix / Candle Stage): atrx = ((close-SMA50)/SMA50) / (ATR14/close).
   Candle Stage calls 7-11x "2C extended", >=11x "2D exhausted" (both need close>=EMA10>=EMA20>=SMA50).
2. Candle Stage classes (EMA10/20, SMA50, Wilder ATR14, 20-bar breakout).
Thresholds are the indicator's own defaults, fixed before running.
Uses the app's own backend/indicators.stage. Reads cache only.

    python3 docs/experiments/stage_filters.py stock etf
"""
import statistics
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import walk_forward_select as W  # noqa: E402
import trader_ideas as T  # noqa: E402
import strategy as S  # noqa: E402
import indicators as ind  # noqa: E402

FEAT = {}


def feats(bars):
    k = id(bars)
    if k not in FEAT:
        FEAT[k] = {'atrx': (st := ind.stage(bars))['extension'], 'stage': st['stage']}
    return FEAT[k]


def variant(rule, enter_if=None, exhaust=False):
    def build(bars):
        sig, _ = S.signals(bars, 'medium', rule)
        f = feats(bars)
        out = []
        for i, x in enumerate(sig):
            enter = x['enter'] and (enter_if is None or enter_if(f, i))
            ex = x['exit'] or (exhaust and f['stage'][i] == '2D')
            out.append(dict(enter=enter, exit=ex, atr=x['atr']))
        return out
    return build


not_ext = lambda f, i: f['atrx'][i] is not None and f['atrx'][i] < 7
stage2 = lambda f, i: f['stage'][i] in ('2A', '2B')


def with_gmma(build):
    """Also require the whole GMMA short group above the whole long group (REVIEW 十二, D)."""
    def wrapped(bars):
        g = ind.gmma([b['close'] for b in bars])
        ok = [None not in (s := [x[i] for x in g['short']]) + (l := [x[i] for x in g['long']]) and min(s) > max(l)
              for i in range(len(bars))]
        return [dict(x, enter=x['enter'] and ok[i]) for i, x in enumerate(build(bars))]
    return wrapped

CANDS = [
    ('trend_runner', '双均线 · 不设止盈（现默认）', T.make('trend'), True, False),
    ('trend_noext', '  + 入场时未延伸 (<7×)', variant('trend', not_ext), True, False),
    ('trend_stage2', '  + 只在 2A/2B 阶段入场', variant('trend', stage2), True, False),
    ('trend_stage2_gmma', '  + 2A/2B 且 GMMA 多头排列', with_gmma(variant('trend', stage2)), True, False),
    ('trend_exh', '  + 衰竭 (2D ≥11×) 离场', variant('trend', exhaust=True), True, False),
    ('breakout_runner', '突破 · 不设止盈', T.make('breakout'), True, False),
    ('breakout_noext', '  + 入场时未延伸 (<7×)', variant('breakout', not_ext), True, False),
    ('breakout_exh', '  + 衰竭 (2D ≥11×) 离场', variant('breakout', exhaust=True), True, False),
    ('macd_zero', 'MACD 零轴下金叉', T.make('macd_zero'), True, False),
]


def bucket_x(x):
    if x is None:
        return 'n/a'
    for lim, name in ((0, '<0'), (2, '0-2'), (4, '2-4'), (7, '4-7'), (11, '7-11')):
        if x < lim:
            return name
    return '>=11'


def describe(pool):
    H = T.load_pool(pool)
    print(f'\n##### {pool}: entry-bar extension / stage for runners, test years 2020+ (10+5 bps) #####')
    for cid, rule in (('trend_runner', 'trend'), ('breakout_runner', 'breakout')):
        byx, bys, touched = defaultdict(list), defaultdict(list), []
        for bars in H.values():
            f = feats(bars)
            idx = {b['time']: i for i, b in enumerate(bars)}
            i0 = W.year_index(bars, W.FIRST_TEST_YEAR)
            for t in W.run(bars, T.make(rule)(bars), True, i0, None, W.P):
                if t.get('r') is None:
                    continue
                j = idx[t['entry_time']] - 1
                byx[bucket_x(f['atrx'][j])].append(t['r'])
                bys[f['stage'][j]].append(t['r'])
                k = idx.get(t['exit_time'], len(bars) - 1)
                touched.append((any(f['stage'][m] == '2D' for m in range(j + 1, k + 1)), t['r']))
        print(f'-- {cid}: avg R by atrx at signal bar')
        for name in ('<0', '0-2', '2-4', '4-7', '7-11', '>=11', 'n/a'):
            if byx[name]:
                print(f'   atrx {name:>5}: n={len(byx[name]):>4}  avgR {statistics.mean(byx[name]):+.2f}  '
                      f'win {100 * sum(r > 0 for r in byx[name]) / len(byx[name]):.0f}%')
        print(f'-- {cid}: avg R by stage at signal bar')
        for name, rs in sorted(bys.items(), key=lambda kv: str(kv[0])):
            print(f'   {str(name):>4}: n={len(rs):>4}  avgR {statistics.mean(rs):+.2f}')
        hit = [r for h, r in touched if h]
        miss = [r for h, r in touched if not h]
        print(f'-- {cid}: trades that reached 2D (>=11x) while held: {len(hit)}/{len(touched)} '
              f'avgR {statistics.mean(hit) if hit else 0:+.2f} vs others {statistics.mean(miss):+.2f}')

    # unconditional: forward 20-bar close-to-close return by bucket, all bars since 2017
    fwd_x, fwd_s = defaultdict(list), defaultdict(list)
    for bars in H.values():
        f = feats(bars)
        i0 = W.year_index(bars, 2017)
        for i in range(max(i0, 60), len(bars) - 20):
            r = bars[i + 20]['close'] / bars[i]['close'] - 1
            fwd_x[bucket_x(f['atrx'][i])].append(r)
            fwd_s[f['stage'][i]].append(r)
    allr = [r for v in fwd_x.values() for r in v]
    print(f'-- all bars since 2017: next-20-bar return, unconditional {100 * statistics.mean(allr):+.2f}% '
          f'(n={len(allr)})')
    for name in ('<0', '0-2', '2-4', '4-7', '7-11', '>=11'):
        v = fwd_x[name]
        if v:
            print(f'   atrx {name:>5}: n={len(v):>6}  fwd20 {100 * statistics.mean(v):+.2f}%  '
                  f'median {100 * statistics.median(v):+.2f}%  P(>0) {100 * sum(x > 0 for x in v) / len(v):.0f}%')
    for name, v in sorted(fwd_s.items(), key=lambda kv: str(kv[0])):
        print(f'   stage {str(name):>4}: n={len(v):>6}  fwd20 {100 * statistics.mean(v):+.2f}%  '
              f'P(>0) {100 * sum(x > 0 for x in v) / len(v):.0f}%')


if __name__ == '__main__':
    for pool in sys.argv[1:] or ('stock', 'etf'):
        describe(pool)
        FEAT.clear()  # describe()'s bars were freed; id() values can be reused by the next load
        W.evaluate(pool, CANDS, prepare=lambda H: FEAT.clear(), detail=True)

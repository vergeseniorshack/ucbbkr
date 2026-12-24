# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Research-only: what does *choosing* a rule earn out of sample?

Every earlier review compared about 20 fixed variants on one shared holdout and then pointed at
the best one, so that number is optimistic by construction. Here the choice itself is tested:
each calendar year from 2020 is a test fold; a selection policy sees only the years before it
(expanding window), picks one candidate, and that pick is then traded in the test year, starting
flat. Concatenating the test years gives the out-of-sample result of the selection procedure.

Declared up front (not tuned after looking):
  - candidates: the app's rules plus the two variants the reviews kept as candidates;
  - policy A picks the highest pooled training average R; policy B picks the highest lower
    bound of its 95% interval (penalizes thin samples); both need >= 30 training trades and
    break ties in candidate order;
  - costs 10+5 bps per side, stress at 2x, 1% risk per trade, 25% position cap (app defaults).

The per-trade intervals treat trades as independent; trades across one market are correlated,
so true uncertainty is wider. Reads cached 10-year daily bars only; never fetches.

    python3 docs/experiments/walk_forward_select.py stock etf crypto
"""
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import trader_ideas as T  # noqa: E402  (pools, rule builders with filters)
import strategy as S  # noqa: E402

P = dict(T.P)
HEAVY = dict(P, fee_bps=2 * P['fee_bps'], slippage_bps=2 * P['slippage_bps'])
MIN_TRAIN_TRADES = 30
FIRST_TEST_YEAR = 2020

# (id, name, signal builder, no fixed target, US only[, exit options: trail=k ATR, hold=bars])
CANDIDATES = [
    ('trend', '双均线 · 2.5R', T.make('trend'), False, False),
    ('trend_runner', '双均线 · 不设止盈（现默认）', T.make('trend'), True, False),
    ('trend_rs', '双均线 · 不设止盈 + 相对强度', T.make('trend', rs=True), True, True),
    ('breakout', '20 周期突破 · 2.5R', T.make('breakout'), False, False),
    ('breakout_runner', '突破 · 不设止盈', T.make('breakout'), True, False),
    ('macd_zero', 'MACD 零轴下金叉', T.make('macd_zero'), True, False),
    ('chan', '分型回踩', T.make('chan'), False, False),
]


def rs_of(trades):
    return [t['r'] for t in trades if t.get('r') is not None]


def stats(rs):
    if not rs:
        return dict(n=0, avg=None, lo=None, hi=None, win=None)
    ci = S.mean_interval(rs)
    return dict(n=len(rs), avg=statistics.mean(rs), lo=ci[0] if ci else None, hi=ci[1] if ci else None,
                win=100 * sum(r > 0 for r in rs) / len(rs))


def year_index(bars, year):
    """First bar on or after Jan 1 of `year` (New York date for US, which is also fine for crypto)."""
    for i, b in enumerate(bars):
        if T.day(b['time']).year >= year:
            return i
    return len(bars)


def opts_of(c):
    return c[5] if len(c) > 5 else {}


def run(bars, sig, no_target, a, b, params, opts=None):
    # reward_for() only reads the take_profit flag: 'trend_runner' has none, 'trend' has 2.5R.
    opts = opts or {}
    with T.horizon(**({'hold': opts['hold']} if 'hold' in opts else {})):
        try:
            return S.backtest(bars, 'medium', 'trend_runner' if no_target else 'trend', start_index=a, end_index=b,
                              sig=sig, trail_atr=opts.get('trail'), **params)['trades']
        except ValueError:  # window too short after warm-up (late listings)
            return []


def evaluate(pool, candidates=CANDIDATES, prepare=None, detail=False):
    H = T.load_pool(pool)
    if prepare:  # cross-sectional inputs (pool ranks) for the builders
        prepare(H)
    us = pool != 'crypto'
    cands = [c for c in candidates if us or not c[4]]
    last_year = max(T.day(b[-1]['time']).year for b in H.values())
    years = list(range(FIRST_TEST_YEAR, last_year + 1))
    sigs = {(c[0], s): c[2](bars) for c in cands for s, bars in H.items()}
    span = f"{min(T.day(b[0]['time']) for b in H.values())} .. {max(T.day(b[-1]['time']) for b in H.values())}"
    print(f'\n===== {pool} pool · {len(H)} symbols · daily medium · 10+5 bps · test years {years[0]}–{years[-1]} · data {span} =====')

    folds, oos, oos2 = [], {c[0]: [] for c in cands}, {c[0]: [] for c in cands}
    fold_r = {c[0]: [] for c in cands}
    oos_trades = {c[0]: [] for c in cands}
    for y in years:
        train, test, stress = {}, {}, {}
        for c in cands:
            cid, no_target, opts = c[0], c[3], opts_of(c)
            tr, te, st = [], [], []
            for s, bars in H.items():
                i0, i1 = year_index(bars, y), year_index(bars, y + 1)
                if i1 - i0 < 10:
                    continue
                sig = sigs[(cid, s)]
                tr += run(bars, sig, no_target, None, i0, P, opts)
                te += run(bars, sig, no_target, i0, i1, P, opts)
                st += run(bars, sig, no_target, i0, i1, HEAVY, opts)
            train[cid], test[cid], stress[cid] = stats(rs_of(tr)), rs_of(te), rs_of(st)
            oos[cid] += test[cid]
            oos_trades[cid] += te
            oos2[cid] += stress[cid]
            fold_r[cid].append(statistics.mean(test[cid]) if test[cid] else None)
        eligible = [c[0] for c in cands if train[c[0]]['n'] >= MIN_TRAIN_TRADES]
        pick_a = max(eligible, key=lambda c: train[c]['avg'], default=None)
        pick_b = max(eligible, key=lambda c: train[c]['lo'], default=None)
        folds.append(dict(year=y, a=pick_a, b=pick_b, train=train, test=test, stress=stress))

    names = {c[0]: c[1] for c in cands}
    print(f"{'test year':<10} {'policy A: best training avg R':<34} {'train R':>8} {'test n':>7} {'test R':>8} | "
          f"{'policy B: best training lower bound':<34} {'train lo':>8} {'test n':>7} {'test R':>8}")
    for f in folds:
        cells = []
        for key, metric in (('a', 'avg'), ('b', 'lo')):
            c = f[key]
            t = f['test'][c] if c else []
            cells.append(f"{names.get(c, '—'):<34} {f['train'][c][metric] if c else 0:+8.2f} {len(t):>7} "
                         f"{(statistics.mean(t) if t else 0):+8.2f}")
        print(f"{f['year']:<10} {cells[0]} | {cells[1]}")

    def line(name, rs, rs2, per_fold):
        st, st2 = stats(rs), stats(rs2)
        pos = sum(1 for x in per_fold if x is not None and x > 0)
        traded = sum(1 for x in per_fold if x is not None)
        f = lambda v: '   —' if v is None else f'{v:+.2f}'
        return (f"{name:<34} {st['n']:>6} {st['win'] or 0:5.1f}% {f(st['avg']):>6}R  [{f(st['lo'])}, {f(st['hi'])}]  "
                f"2x {f(st2['avg']):>6}R  {pos}/{traded} 年为正")

    print(f"\n{'out-of-sample, test years concatenated':<34} {'n':>6} {'win':>6} {'avgR':>7}  {'95% interval':<16}  {'2x cost':>9}  folds")
    for key, label in (('a', '选择策略 A · 训练平均 R 最高'), ('b', '选择策略 B · 训练区间下界最高')):
        rs = [r for f in folds if f[key] for r in f['test'][f[key]]]
        rs2 = [r for f in folds if f[key] for r in f['stress'][f[key]]]
        per = [statistics.mean(f['test'][f[key]]) if f[key] and f['test'][f[key]] else None for f in folds]
        print(line(label, rs, rs2, per))
    print('-- 固定候选（事后才知道哪个最好）--')
    for cid, name, *_ in cands:
        print(line(name, oos[cid], oos2[cid], fold_r[cid]))
    if detail:
        print(f"\n-- 测试年离场方式（固定候选）--\n{'candidate':<34} {'n':>6} {'avg bars':>9}  "
              f"{'止损':>6} {'追踪':>6} {'跳空':>6} {'信号':>6} {'时间':>6} {'年末':>6} {'止盈':>6}")
        for c in cands:
            ts, hold = oos_trades[c[0]], opts_of(c).get('hold', S.HORIZONS['medium']['hold'])
            kind = lambda t: ('time' if t['bars'] >= hold + 1 else 'signal') if t['reason'] == 'signal_or_time' else t['reason']
            mix = [100 * sum(kind(t) == k for t in ts) / len(ts) if ts else 0 for k in
                   ('stop_loss', 'trailing_stop', 'gap_stop', 'signal', 'time', 'end_of_test', 'take_profit')]
            avg_bars = statistics.mean(t['bars'] for t in ts) if ts else 0
            print(f"{c[1]:<34} {len(ts):>6} {avg_bars:>9.1f}  " + ' '.join(f'{x:>5.0f}%' for x in mix))
    best = max(cands, key=lambda c: statistics.mean(oos[c[0]]) if oos[c[0]] else -9)[0]
    for key, label in (('a', 'A'), ('b', 'B')):
        rs = [r for f in folds if f[key] for r in f['test'][f[key]]]
        if rs and oos[best]:
            print(f'选择偏差 · 事后最佳「{names[best]}」{statistics.mean(oos[best]):+.2f}R − 策略 {label} '
                  f'{statistics.mean(rs):+.2f}R = {statistics.mean(oos[best]) - statistics.mean(rs):+.2f}R')


if __name__ == '__main__':
    t0 = time.time()
    for pool in sys.argv[1:] or ('stock', 'etf', 'crypto'):
        evaluate(pool)
        print(f'elapsed {time.time() - t0:.0f}s', flush=True)

"""Research-only: is the trend-correction fib of Galo2705/ote-master a tradable rule?

Source: https://github.com/Galo2705/ote-master, ote_master.pine v4 (MIT, Copyright (c) 2026
Yehonatan Galo). Of its six modules only A carries a full trade plan; B-F are drawings
(projection zones, liquidity lines, previous-period levels, Asia deviations, sessions).

Module A, re-implemented causally:
- pivots: ta.pivothigh / pivotlow(8, 8), known 8 bars after the extreme;
- a new pivot low starts a bull leg (origin = pivot low, leg end = highest high of the last 9 bars,
  extended by new highs while waiting); a new pivot high starts a bear leg; a newer pivot replaces
  a waiting leg, never an open trade. Crypto mode also needs the pivot to sweep the previous one
  (pivot low < prior pivot low, pivot high > prior pivot high);
- armed once the leg spans >= 2 ATR(14); a resting limit at the 0.705 retracement (level and ATR as
  of the previous close) fills when the bar trades through it (at the open on a gap);
- stop at the origin (fib 1.0), target at fib 0.25: reward / risk = 0.455 / 0.295 = 1.54, so a
  random walk wins 39.3 %; waiting legs die on a close beyond the origin; no time exit.
Daily / hourly bars do not show intrabar order. Conservative: stop before target on the same bar,
and no target on the fill bar (the high may have come before the fill). 'optimistic' counts
fill-bar target touches as wins (stop still first) to bound that choice.

Placebo: every trade gets 20 random entries (same symbol, open of a random bar, same direction,
same % stop and % target distance, same cost model). trade R - placebo R isolates the timing.

Declared before running. A variant is worth building as an app strategy only if, on the market it
was made for (crypto mode: crypto 1h and 4h; indices mode: SPY 1h and the daily stock pool):
  - mean R after costs > 0 with t >= 2 in BOTH halves, and
  - it beats its placebo by >= 0.05 R with paired t >= 2.
Calibrated on a random walk before touching real data: the conservative fill-bar rule costs about
0.1 R against the placebo by construction, the optimistic one about 0.02 R. So the bar is scored on
the optimistic bound (generous to the strategy); a miss there is a clear no, a pass there but not
on the conservative bound means intrabar data would be needed to decide.
Variants: 指数模式 (no sweep), 加密模式 (sweep), 加密模式 + 高周期同向 (prior close on the right side
of EMA(20 higher-timeframe bars)). Entry levels other than 0.705 are a sensitivity table only.
Costs: US 10 bps fee per side + 5 bps slippage on market fills (repo default); crypto 5 + 5.
Added after the first run, sensitivity only (not part of the verdict): the same mode at low costs
(crypto 2 + 2 bps, US 1 + 1 bps), because 1h legs are so short that costs are ~0.25 R a trade.
Cache only; never fetches.

    python3 docs/experiments/ote_master.py
"""
import datetime as dt
import math
import random
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT / 'docs/experiments')]
import market  # noqa: E402

SWING, MIN_ATR, ATR_N, PLACEBOS = 8, 2.0, 14, 20
COSTS = {'us': (10e-4, 5e-4), 'crypto': (5e-4, 5e-4)}


def peek(key):
    v = market.peek(key)
    return v['bars'] if v and v.get('bars') else None


def aggregate(bars, seconds):
    out = []
    for b in bars:
        k = b['time'] // seconds
        if out and out[-1]['k'] == k:
            o = out[-1]
            o['high'], o['low'], o['close'] = max(o['high'], b['high']), min(o['low'], b['low']), b['close']
        else:
            out.append(dict(k=k, time=b['time'], open=b['open'], high=b['high'], low=b['low'], close=b['close']))
    return out


def atr(bars, n=ATR_N):
    """Pine ta.atr: RMA of true range, seeded with the simple mean of the first n."""
    out, a, tr = [None] * len(bars), None, []
    for i, b in enumerate(bars):
        t = b['high'] - b['low'] if i == 0 else max(b['high'], bars[i - 1]['close']) - min(b['low'], bars[i - 1]['close'])
        if a is None:
            tr.append(t)
            if len(tr) == n:
                a = sum(tr) / n
        else:
            a = (a * (n - 1) + t) / n
        out[i] = a
    return out


def ema(values, n):
    out, k, e = [], 2 / (n + 1), None
    for v in values:
        e = v if e is None else e + k * (v - e)
        out.append(e)
    return out


def trades(bars, sweep=False, htf=None, entry=.705, target=.25, warm=0, fine=None):
    """Module A as an order simulation. Returns one dict per filled setup.

    fine[i]: the finer candles inside bars[i] (e.g. 5-minute); fills and exits then follow their
    order, and only a single fine candle stays ambiguous.
    """
    n, a = len(bars), atr(bars)
    H, L, C = [b['high'] for b in bars], [b['low'] for b in bars], [b['close'] for b in bars]
    trend = ema(C, htf) if htf else None
    last_ph = prev_ph = last_pl = prev_pl = None
    leg, pos, out = None, None, []  # leg: dir, origin, end, start

    def fib(r):
        return leg['end'] - r * (leg['end'] - leg['origin'])

    def close_trade(i, price, how):
        nonlocal pos
        pos.update(exit_i=i, exit=price, how=how)
        out.append(pos)
        pos = None

    for i in range(n):
        b = bars[i]
        # -- intrabar: resting orders placed from the state at the previous close, walked over the
        #    finer candles of this bar when given (fine[i]), else over the bar itself
        armed = leg and i > 0 and a[i - 1] and abs(leg['end'] - leg['origin']) >= MIN_ATR * a[i - 1] and i >= warm \
            and (not trend or leg['dir'] * (C[i - 1] - trend[i - 1]) > 0)
        for s in (fine[i] if fine else (b,)):
            if pos:
                d, stop, tp = pos['dir'], pos['stop'], pos['tp']
                if d * (s['open'] - stop) <= 0:
                    close_trade(i, s['open'], 'gap_stop')
                elif d * (stop - (s['low'] if d > 0 else s['high'])) >= 0:
                    close_trade(i, stop, 'stop')
                elif d * (s['open'] - tp) >= 0:
                    close_trade(i, s['open'], 'gap_target')
                elif d * ((s['high'] if d > 0 else s['low']) - tp) >= 0:
                    close_trade(i, tp, 'target')
                if not pos:
                    break
            elif armed and leg:
                d, lvl = leg['dir'], fib(entry)
                if d * ((s['low'] if d > 0 else s['high']) - lvl) <= 0:
                    fill = min(s['open'], lvl) if d > 0 else max(s['open'], lvl)
                    pos = dict(dir=d, i=i, entry=fill, stop=leg['origin'], tp=fib(target), gap_fill=fill != lvl)
                    leg = None
                    if d * (fill - pos['stop']) <= 0:
                        close_trade(i, fill, 'gap_stop')
                    elif d * (pos['stop'] - (s['low'] if d > 0 else s['high'])) >= 0:
                        close_trade(i, pos['stop'], 'stop')
                    else:
                        pos['fill_bar_target'] = d * ((s['high'] if d > 0 else s['low']) - pos['tp']) >= 0
                    if not pos:
                        break
        # -- at the close: extend / invalidate the waiting leg, then confirm pivots
        if leg:
            d = leg['dir']
            leg['end'] = max(leg['end'], b['high']) if d > 0 else min(leg['end'], b['low'])
            if d * (b['close'] - leg['origin']) < 0:
                leg = None
        if i >= 2 * SWING:
            p = i - SWING
            if H[p] > max(H[p - SWING:p]) and H[p] >= max(H[p + 1:i + 1]):
                ph, swept = H[p], last_ph is not None and H[p] > last_ph
                prev_ph, last_ph = last_ph, ph
                is_ph = (not sweep or swept)
            else:
                is_ph = None
            if L[p] < min(L[p - SWING:p]) and L[p] <= min(L[p + 1:i + 1]):
                pl, swept = L[p], last_pl is not None and L[p] < last_pl
                prev_pl, last_pl = last_pl, pl
                if not pos and (not sweep or swept):
                    leg = dict(dir=1, origin=pl, end=max(H[p:i + 1]), start=p)
            if is_ph and not pos:
                leg = dict(dir=-1, origin=last_ph, end=min(L[p:i + 1]), start=p)
    if pos:
        close_trade(n - 1, bars[-1]['close'], 'end')
    return out


def r_of(t, fee, slip, optimistic=False):
    d, e, x = t['dir'], t['entry'], t['exit']
    if optimistic and t.get('fill_bar_target'):
        x, how = t['tp'], 'target'
    else:
        how = t['how']
    market_fill = how in ('stop', 'gap_stop', 'end') or t.get('gap_fill')
    risk = d * (e - t['stop'])
    if risk <= 0:
        risk = abs(e) * 1e-3
    cost = fee * (e + x) + (slip * x if market_fill else 0)
    return (d * (x - e) - cost) / risk, d * (x - e) / risk


def placebo(bars, t, fee, slip, rng, k=PLACEBOS, path=None):
    """Same bracket in %, entered at the open of random bars of the same symbol.

    path: (flat fine candles, offset of each bar's first fine candle) to walk instead of the bars.
    """
    n, d = len(bars), t['dir']
    ds, dtg = abs(t['entry'] - t['stop']) / t['entry'], abs(t['tp'] - t['entry']) / t['entry']
    if d * (t['entry'] - t['stop']) <= 0 or ds < 1e-9:
        return None  # filled through the stop on a gap: no bracket to copy, scored as its own placebo
    flat, offset = path if path else (bars, range(n))
    rs = []
    for _ in range(k):
        j = rng.randrange(SWING * 3, n - 1)
        start = offset[j]
        e = flat[start]['open']
        stop, tp = e * (1 - d * ds), e * (1 + d * dtg)
        x, mkt = flat[-1]['close'], True
        for idx in range(start, len(flat)):
            b = flat[idx]
            if d * (stop - (b['low'] if d > 0 else b['high'])) >= 0:
                x = b['open'] if d * (b['open'] - stop) <= 0 and idx > start else stop
                break
            if d * ((b['high'] if d > 0 else b['low']) - tp) >= 0:
                x, mkt = (b['open'] if d * (b['open'] - tp) >= 0 and idx > start else tp), False
                break
        rs.append((d * (x - e) - fee * (e + x) - (slip * x if mkt else 0)) / (e * ds))
    return statistics.fmean(rs)


def tstat(xs):
    if len(xs) < 3:
        return float('nan')
    sd = statistics.stdev(xs)
    return statistics.fmean(xs) / (sd / math.sqrt(len(xs))) if sd else float('nan')


def fmt(xs):
    if len(xs) < 3:
        return f"{'n<3':>26}"
    return f'{statistics.fmean(xs):+6.3f}R t{tstat(xs):+5.1f} n{len(xs):>5}'


def evaluate(series, market_kind, split, costs=None, fine=None, **kw):
    """series: {symbol: bars}; fine: {symbol: per-bar finer candles}. Returns per-trade records."""
    fee, slip = costs or COSTS[market_kind]
    rows = []
    for sym, bars in series.items():
        rng = random.Random(sum(map(ord, sym)) + 17)
        groups = fine[sym] if fine else None
        path = None
        if groups:
            flat, offset = [], []
            for g in groups:
                offset.append(len(flat))
                flat.extend(g)
            path = (flat, offset)
        for t in trades(bars, fine=groups, **kw):
            net, gross = r_of(t, fee, slip)
            opt, _ = r_of(t, fee, slip, optimistic=True)
            pb = placebo(bars, t, fee, slip, rng, path=path)
            pb = net if pb is None else pb
            rows.append(dict(sym=sym, half=0 if bars[t['i']]['time'] < split else 1, dir=t['dir'], net=net, gross=gross, opt=opt,
                             pb=pb, win=t['how'] in ('target', 'gap_target'), how=t['how'], held=t['exit_i'] - t['i']))
    return rows


def report(name, rows, show_dirs=True):
    if not rows:
        print(f'  {name:<26} 无交易')
        return None
    def passes(key):
        h = [[r[key] for r in rows if r['half'] == k] for k in (0, 1)]
        diff = [r[key] - r['pb'] for r in rows]
        return all(len(x) >= 3 and statistics.fmean(x) > 0 and tstat(x) >= 2 for x in h) and \
            statistics.fmean(diff) >= .05 and tstat(diff) >= 2
    h = [[r['opt'] for r in rows if r['half'] == k] for k in (0, 1)]
    diff = [r['opt'] - r['pb'] for r in rows]
    cdiff = statistics.fmean(r['net'] - r['pb'] for r in rows)
    win = statistics.fmean(r['win'] for r in rows)
    ok = passes('opt')
    tag = ('✓ 两种口径都过' if passes('net') else '△ 仅乐观口径过') if ok else '✗'
    print(f"  {name:<26} 胜率 {100 * win:4.1f}%  毛 {statistics.fmean(r['gross'] for r in rows):+.3f}R  "
          f"净(保守) {statistics.fmean(r['net'] for r in rows):+.3f}R  净(乐观) 前半 {fmt(h[0])} | 后半 {fmt(h[1])}  "
          f"安慰剂 {statistics.fmean(r['pb'] for r in rows):+.3f}R  减安慰剂 保守 {cdiff:+.3f} / 乐观 {statistics.fmean(diff):+.3f}R t{tstat(diff):+4.1f}  "
          f"持仓中位 {statistics.median(r['held'] for r in rows):.0f} 根  {tag}")
    if show_dirs:
        for d, lab in ((1, '多'), (-1, '空')):
            sub = [r for r in rows if r['dir'] == d]
            if sub:
                print(f"      {lab}  n {len(sub):>5}  胜率 {100 * statistics.fmean(r['win'] for r in sub):4.1f}%  "
                      f"净(保守/乐观) {statistics.fmean(r['net'] for r in sub):+.3f}/{statistics.fmean(r['opt'] for r in sub):+.3f}R  "
                      f"乐观减安慰剂 {statistics.fmean(r['opt'] - r['pb'] for r in sub):+.3f}R t{tstat([r['opt'] - r['pb'] for r in sub]):+4.1f}")
    return ok


def utc(s):
    return dt.datetime.fromisoformat(s).replace(tzinfo=dt.timezone.utc).timestamp()


def datasets():
    import trader_ideas as T
    crypto1h = {s: peek(f'bars:{s}:1h:long') for s in ('BTC-USD', 'ETH-USD', 'SOL-USD')}
    crypto4h = {s: aggregate(b, 4 * 3600) for s, b in crypto1h.items()}
    cryptod = {s: peek(f'bars:{s}:1d:long') for s in ('BTC-USD', 'ETH-USD', 'SOL-USD')}
    r, walk, p = random.Random(3), [], 100.0
    for i in range(40000):  # 20-step intrabar path, 1 % daily vol, no drift
        path = [p]
        for _ in range(20):
            p *= math.exp(r.gauss(0, .01 / math.sqrt(20)))
            path.append(p)
        walk.append(dict(time=i * 86400, open=path[0], high=max(path), low=min(path), close=p))
    return [
        ('随机游走对照（无优势，应≈安慰剂）', {'RW': walk}, 'crypto', 20000 * 86400, 5, None),
        # name, series, cost model, half split, bars per higher-timeframe bar, intended mode
        ('加密 1h · BTC/ETH/SOL · 1 年', crypto1h, 'crypto', utc('2026-05-26'), 24, 'crypto'),
        ('加密 4h · BTC/ETH/SOL · 1 年', crypto4h, 'crypto', utc('2026-05-26'), 6, 'crypto'),
        ('SPY 1h · 2 年', {'SPY': peek('bars:SPY:1h:long')}, 'us', utc('2025-11-27'), 7, 'indices'),
        ('美股 60 只 · 日线 · 10 年', T.load_pool('stock'), 'us', utc('2022-01-01'), 5, 'indices'),
        ('ETF 15 只 · 日线 · 10 年', T.load_pool('etf'), 'us', utc('2022-01-01'), 5, None),
        ('加密 日线 · BTC/ETH/SOL', cryptod, 'crypto', utc('2022-01-01'), 5, None),
    ]


def main():
    verdict = []
    sens = {}
    for name, series, kind, split, k, intended in datasets():
        nbars = sum(len(b) for b in series.values())
        print(f'\n===== {name} · {len(series)} 个标的 · {nbars} 根 · 成本 {kind} =====')
        warm = 20 * k
        for vname, kw, mode in (('指数模式（不要求扫流动性）', dict(sweep=False), 'indices'),
                                ('加密模式（起点须扫前高/前低）', dict(sweep=True), 'crypto'),
                                ('加密模式 + 高周期同向', dict(sweep=True, htf=20 * k), 'crypto')):
            ok = report(vname, evaluate(series, kind, split, warm=warm, **kw))
            if intended == mode:
                verdict.append((name, vname, ok))
        low = (2e-4, 2e-4) if kind == 'crypto' else (1e-4, 1e-4)
        rows = evaluate(series, kind, split, costs=low, warm=warm, sweep=intended != 'indices')
        report(f"事后·低成本 {low[0] * 1e4:.0f}+{low[1] * 1e4:.0f} bps", rows, show_dirs=False)
        for lvl in (.5, .618, .705, .786):
            rows = evaluate(series, kind, split, warm=warm, sweep=intended != 'indices', entry=lvl)
            sens.setdefault(name, []).append((lvl, rows))
    print('\n===== 敏感性：入场回撤位（止损起点、止盈 0.25 不变；按各数据集原本模式）· 乐观净R / 减安慰剂 =====')
    for name, rs in sens.items():
        cells = '  '.join(f"{lvl:.3f}: {statistics.fmean(r['opt'] for r in rows):+.3f}/{statistics.fmean(r['opt'] - r['pb'] for r in rows):+.3f} (n{len(rows)})"
                          if rows else f'{lvl:.3f}: —' for lvl, rows in rs)
        print(f'  {name:<26} {cells}')
    print('\n===== 判定（只看作者本意的市场 / 模式）=====')
    for name, vname, ok in verdict:
        print(f"  {name:<26} {vname:<22} {'✓ 过线' if ok else '✗ 未过线'}")


if __name__ == '__main__':
    main()

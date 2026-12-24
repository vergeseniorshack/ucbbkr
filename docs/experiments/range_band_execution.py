# free signals: https://194-242-56-10.sslip.io/m/gh
"""Research-only: Can the open-anchored range band improve how Vernier fills its next-open orders?

Decisions are unchanged (strategy.backtest trades on the 60-stock pool, medium horizon); only the
fill is replaced. At the open a limit is placed at a band level known at that moment (the range
model sees prior bars + today's open). Buy: fills at the limit if the day's low reaches it, else
at the close (market-on-close fallback, so no trade is lost). Sell: mirrored with the high.
Daily bars decide a single resting limit without path ambiguity. Score = price vs the open, in bps,
positive = better for the trader. Slippage / fees are identical in both legs, so left out.

Declared before running: a tactic is worth building only if it improves fills by >= 5 bps on
average with t >= 2 in BOTH halves (2017-2021, 2022-2026), on the actual strategy orders.
Also reported: the same tactic on every stock-day (no signal) as a control.

    python3 docs/experiments/range_band_execution.py
"""
import math
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import range_band_accuracy as R  # noqa: E402
import regime  # noqa: E402
import strategy  # noqa: E402

RULES = ('trend_runner', 'trend_aligned', 'macd_zero')


def tactics(side, band, bar):
    """{name: price improvement in bps} for one order."""
    o, lo, hi, c = bar['open'], bar['low'], bar['high'], bar['close']
    out = {}
    if side == 'buy':
        out['收盘买（对照）'] = 1e4 * (o - c) / o
        for name, lim in (('限价 = 低点带上沿（浅）', band['lo'][2]), ('限价 = 低点中位（深）', band['lo'][1])):
            lim = min(lim, o)
            out[name] = 1e4 * (o - (lim if lo <= lim else c)) / o
    else:
        out['收盘卖（对照）'] = 1e4 * (c - o) / o
        for name, lim in (('限价 = 高点带下沿（浅）', band['hi'][0]), ('限价 = 高点中位（深）', band['hi'][1])):
            lim = max(lim, o)
            out[name] = 1e4 * ((lim if hi >= lim else c) - o) / o
    return out


def stats(xs):
    if len(xs) < 3:
        return 'n<3'
    m, sd = statistics.fmean(xs), statistics.stdev(xs)
    return f'{m:+6.1f} bps (t {m / (sd / math.sqrt(len(xs))):+5.1f}, n {len(xs)})'


def main():
    pool = R.T.load_pool('stock')
    events = {}  # (set, side) -> list of (date, {tactic: bps})
    gap_r = {}
    for sym, bars in pool.items():
        band = {r['date']: r for r in R.run(R.prepare(bars))}
        day = [regime.day_of(b['time']) for b in bars]
        idx = {b['time']: i for i, b in enumerate(bars)}
        for i, b in enumerate(bars):
            if day[i] in band:
                for side in ('buy', 'sell'):
                    events.setdefault(('每个股票日（对照）', side), []).append((day[i], tactics(side, band[day[i]], b)))
        for rule in RULES:
            for t in strategy.backtest(bars, 'medium', rule)['trades']:
                i = idx[t['entry_time']]
                if day[i] in band:
                    events.setdefault((rule, 'buy'), []).append((day[i], tactics('buy', band[day[i]], bars[i])))
                    g = math.log(bars[i]['open'] / bars[i - 1]['close']) / band[day[i]]['sd']
                    if t['r'] is not None:
                        gap_r.setdefault(rule, []).append((g, t['r'], day[i]))
                j = idx[t['exit_time']]
                if t['reason'] == 'signal_or_time' and day[j] in band:
                    events.setdefault((rule, 'sell'), []).append((day[j], tactics('sell', band[day[j]], bars[j])))
    for (name, side), rows in events.items():
        print(f'\n== {name} · {"买入" if side == "buy" else "卖出"}')
        for tac in rows[0][1]:
            halves = [[v[tac] for d, v in rows if lo <= d[:4] <= hi] for lo, hi in (('2017', '2021'), ('2022', '2026'))]
            print(f'  {tac:<22} 17–21 {stats(halves[0])}   22–26 {stats(halves[1])}')
    print('\n== 跳空过大的入场（开盘跳空 ≥ 1 个日波动标准差）是否更差 · 平均 R')
    for rule, rows in gap_r.items():
        big = [r for g, r, _ in rows if g >= 1]
        rest = [r for g, r, _ in rows if g < 1]
        print(f'  {rule:<14} 大跳空 {statistics.fmean(big):+.2f}R (n {len(big)})   其余 {statistics.fmean(rest):+.2f}R (n {len(rest)})')


if __name__ == '__main__':
    main()

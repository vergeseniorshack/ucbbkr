"""Research-only: does the C2 liquidity sweep of cantolab/open-source-fractal carry direction?

Source: https://github.com/cantolab/open-source-fractal, openSourceFractal.pine (MIT, (c) 2026
cantolab). Its higher-timeframe trigger, on completed candles:
  bull C2: low < previous candle's low and close > previous candle's low (sweep and reclaim);
  bear C2: high > previous candle's high and close < previous candle's high.
The setup then lives through the next two candles (C3, C4) and dies if price trades beyond the C2
extreme. This only scores the trigger, before the lower-timeframe CISD confirmation.

Measured from the C2 close, in units of the trailing 20-candle stdev of log returns (so symbols and
timeframes pool): next candle (C3) and next two candles (C3 + C4), against every candle and against
a failed sweep (broke the previous low, closed below it). Direction-signed: bear setups count the
fall as positive. Halves split by date. Quick check, no costs, no trade rules.

    python3 docs/experiments/fractal_c2.py
"""
import math
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ote_intrabar as I  # noqa: E402
import ote_master as O  # noqa: E402


def events(bars, split):
    c = [b['close'] for b in bars]
    lr = [0.0] + [math.log(c[i] / c[i - 1]) for i in range(1, len(c))]
    out = []
    for t in range(21, len(bars) - 2):
        sd = statistics.stdev(lr[t - 19:t + 1])
        if not sd:
            continue
        p, b = bars[t - 1], bars[t]
        f1, f2 = math.log(c[t + 1] / c[t]) / sd, math.log(c[t + 2] / c[t]) / sd
        half = 0 if b['time'] < split else 1
        out.append(('全部 K 线 (多向)', half, f1, f2))
        if b['low'] < p['low']:
            out.append(('多 C2：扫前低后收回' if b['close'] > p['low'] else '对照：破前低收在下方', half, f1, f2))
        if b['high'] > p['high']:
            out.append(('空 C2：扫前高后收回' if b['close'] < p['high'] else '对照：破前高收在上方', half, -f1, -f2))
    return out


def show(name, series, split):
    rows = [e for bars in series.values() for e in events(bars, split)]
    print(f'\n== {name}')
    for kind in ('全部 K 线 (多向)', '多 C2：扫前低后收回', '对照：破前低收在下方', '空 C2：扫前高后收回', '对照：破前高收在上方'):
        sub = [r for r in rows if r[0] == kind]
        cells = []
        for h in (0, 1):
            x = [r[2] for r in sub if r[1] == h]
            cells.append(f'{statistics.fmean(x):+.3f}σ t{O.tstat(x):+4.1f}' if len(x) > 2 else '—')
        two = [r[3] for r in sub]
        print(f'  {kind:<16} n {len(sub):>6}  下一根 前半 {cells[0]} | 后半 {cells[1]}   两根 {statistics.fmean(two):+.3f}σ t{O.tstat(two):+4.1f}')


def main():
    import trader_ideas as T
    five = {s: I.load(s) for s in I.SYMS}
    for name, sec in (('加密 1H K 线（对应 5m–1H）', 3600), ('加密 4H K 线（对应 15m–4H）', 4 * 3600), ('加密 日线（对应 1H–1D）', 86400)):
        show(name + ' · Coinbase 3 年', {s: I.group(c, sec)[0] for s, c in five.items()}, O.utc('2025-06-01'))
    show('美股 60 只 · 日线 · 10 年', T.load_pool('stock'), O.utc('2022-01-01'))
    show('ETF 15 只 · 日线 · 10 年', T.load_pool('etf'), O.utc('2022-01-01'))


if __name__ == '__main__':
    main()

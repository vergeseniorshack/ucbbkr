# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Research-only: settle the crypto 1h question of ote_master.py with 5-minute paths.

ote_master.py found one thing that looked like timing skill: on BTC / ETH / SOL 1h (Yahoo cache,
2025-11 .. 2026-11) the 0.705 entries beat random entries by +0.21 R if a target touched on the fill
bar counts, but only +0.04 R if it does not. Hourly bars cannot tell which came first.

Here the strategy still decides on 1h (and 4h) closes, but fills and exits walk the Coinbase
5-minute candles inside each bar (docs/experiments/ote_fetch.py, 2023-12-01 .. 2026-11-30), and so
does the placebo. 15-minute candles (built from the 5-minute ones) show how the answer converges.
Only a single 5-minute candle can stay ambiguous; both bounds are printed.

Segments: 新样本 = 2023-12-01 .. 2025-11-19 (never looked at), 原样本年 = 2025-11-20 .. 2026-11-30.

Declared before running:
- Q1, is the 1h timing edge real: crypto mode 1h, 5-minute path, conservative bound, trade R minus
  placebo R >= +0.05 with t >= 2 in BOTH segments.
- Q2, is it an app strategy: the ote_master bar on the same 5-minute numbers: net R after 5 + 5 bps
  > 0 with t >= 2 in both segments, and >= +0.05 R over the placebo with t >= 2.
Other modes / 4h / 15-minute are context, not the verdict.

    python3 docs/experiments/ote_intrabar.py
"""
import datetime as dt
import gzip
import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ote_master as O  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
SYMS = ('BTC-USD', 'ETH-USD', 'SOL-USD')
SPLIT = O.utc('2025-11-20')


def load(sym):
    with gzip.open(ROOT / 'data' / 'coinbase-5m' / f'{sym}.json.gz', 'rt') as f:
        return [dict(time=r[0], open=r[1], high=r[2], low=r[3], close=r[4]) for r in json.load(f)]


def group(candles, seconds):
    """Bars of `seconds` and, for each, the candles inside it in order."""
    bars, inside = [], []
    for c in candles:
        k = c['time'] // seconds
        if bars and bars[-1]['k'] == k:
            b = bars[-1]
            b['high'], b['low'], b['close'] = max(b['high'], c['high']), min(b['low'], c['low']), c['close']
            inside[-1].append(c)
        else:
            bars.append(dict(k=k, time=k * seconds, open=c['open'], high=c['high'], low=c['low'], close=c['close']))
            inside.append([c])
    return bars, inside


def summarize(name, rows):
    if not rows:
        print(f'  {name:<16} 无交易')
        return {}
    seg = [[r for r in rows if r['half'] == k] for k in (0, 1)]
    mean = lambda xs: statistics.fmean(xs) if xs else float('nan')
    cell = lambda rs, f: f'{mean([f(r) for r in rs]):+.3f}R t{O.tstat([f(r) for r in rs]):+4.1f}'
    ambiguous = sum(1 for r in rows if r['amb']) / len(rows)
    print(f"  {name:<16} n {len(rows):>4} ({len(seg[0])}/{len(seg[1])})  胜率 {100 * mean([r['win'] for r in rows]):4.1f}%  "
          f"毛 {mean([r['gross'] for r in rows]):+.3f}R  净 保守/乐观 {mean([r['net'] for r in rows]):+.3f}/{mean([r['opt'] for r in rows]):+.3f}R  "
          f"安慰剂 {mean([r['pb'] for r in rows]):+.3f}R  成交根仍含糊 {100 * ambiguous:4.1f}%")
    print(f"  {'':<16} 减安慰剂(保守) 新样本 {cell(seg[0], lambda r: r['net'] - r['pb'])} | 原样本年 {cell(seg[1], lambda r: r['net'] - r['pb'])}"
          f"   净(保守) 新样本 {cell(seg[0], lambda r: r['net'])} | 原样本年 {cell(seg[1], lambda r: r['net'])}"
          f"   减安慰剂(乐观) 全部 {cell(rows, lambda r: r['opt'] - r['pb'])}")
    ok = lambda rs, f, floor: len(rs) >= 3 and mean([f(r) for r in rs]) >= floor and O.tstat([f(r) for r in rs]) >= 2
    return dict(q1=all(ok(s, lambda r: r['net'] - r['pb'], .05) for s in seg),
                q2=all(ok(s, lambda r: r['net'], 1e-12) for s in seg) and ok(rows, lambda r: r['net'] - r['pb'], .05))


def main():
    candles = {s: load(s) for s in SYMS}
    for s, c in candles.items():
        span = (c[-1]['time'] - c[0]['time']) // 300 + 1
        print(f'{s}: {len(c)} 根 5 分钟线，覆盖 {100 * len(c) / span:.1f}%，'
              f'{dt.datetime.fromtimestamp(c[0]["time"], dt.timezone.utc):%Y-%m-%d} .. {dt.datetime.fromtimestamp(c[-1]["time"], dt.timezone.utc):%Y-%m-%d}')
    verdict = {}
    for tf, seconds, k in (('1h', 3600, 24), ('4h', 4 * 3600, 6)):
        series, five, fifteen = {}, {}, {}
        for s, c in candles.items():
            series[s], five[s] = group(c, seconds)
            fifteen[s] = [group(g, 900)[0] for g in five[s]]
        for mode, kw in (('加密模式', dict(sweep=True)), ('指数模式', dict(sweep=False)),
                         ('加密模式+高周期', dict(sweep=True, htf=20 * k))):
            print(f'\n===== {tf} · {mode} · BTC/ETH/SOL · 5+5 bps =====')
            for res, fine in ((f'只看 {tf} K 线', None), ('沿 15 分钟路径', fifteen), ('沿 5 分钟路径', five)):
                rows = O.evaluate(series, 'crypto', SPLIT, fine=fine, warm=20 * k, **kw)
                for r in rows:
                    r['amb'] = r['opt'] != r['net']
                out = summarize(res, rows)
                if tf == '1h' and mode == '加密模式' and fine is five:
                    verdict = out
    print('\n===== 判定（1h · 加密模式 · 5 分钟路径 · 保守口径）=====')
    print(f"  Q1 1h 择时优势是否真实：{'✓ 是' if verdict.get('q1') else '✗ 否'}")
    print(f"  Q2 能否做成 app 策略：{'✓ 能' if verdict.get('q2') else '✗ 不能'}")


if __name__ == '__main__':
    main()

"""Research-only: quick check of the testable signals in joveteo/trading-view-scripts.

Source: https://github.com/joveteo/trading-view-scripts (MPL-2.0, (c) iLanat8). Ported rules:
  VixFix (larry-williams-vixfix): buy_n fires when high < lowest(close[1], n), i.e. the whole bar
    trades below the lowest prior close of n days; sell_n when low > highest(close[1], n).
    n = 22 / 66 / 132. Note: this is the repo's variant, not Williams' (highest close - low) / highest close.
  Weinstein stage (weinstein-stage-analysis): on weekly bars, 30-week SMA, 5 % band.
    2 = body above MA + band and MA rising; 4 = body below MA - band and MA falling;
    3 = after a 2 until the next 4; 1 = after a 4 until the next 2.
    The Pine uses request.security(lookahead_on) on the running week, so historical daily bars see the
    week's final stage. Here a week's stage applies only from the next week's first day.
  Supertrend (custom-supertrend): ATR 10, x3, hl2, flips on close.

Every event decides at a daily close and is measured from the next open to the close h days later
(h = 5, 20), against every bar of the same pool over the same span. t is clustered by date (events on
one date averaged first), because these signals fire on many symbols on the same day. No costs here;
a round trip at the app default costs about 0.3 %.

    python3 docs/experiments/joveteo_quick.py
"""
import math
import statistics
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ote_intrabar as I  # noqa: E402
import ote_master as O  # noqa: E402

H = (5, 20)


def vixfix(bars):
    c = [b['close'] for b in bars]
    out = []
    for t in range(len(bars)):
        buy = sell = 0
        for n in (22, 66, 132):
            if t >= n:
                w = c[t - n:t]
                buy += bars[t]['high'] < min(w)
                sell += bars[t]['low'] > max(w)
        out.append((buy, sell))
    return out


def weekly_stage(bars):
    """Stage known at the close of each week, applied to the daily bars of the following week."""
    weeks, idx = [], []
    for i, b in enumerate(bars):
        k = (b['time'] // 86400 + 3) // 7          # Monday-based week number
        if weeks and weeks[-1]['k'] == k:
            w = weeks[-1]
            w['high'], w['low'], w['close'] = max(w['high'], b['high']), min(w['low'], b['low']), b['close']
        else:
            weeks.append(dict(k=k, open=b['open'], high=b['high'], low=b['low'], close=b['close']))
        idx.append(len(weeks) - 1)
    closes = [w['close'] for w in weeks]
    stage, trend, ma_prev = [0] * len(weeks), '', None
    for j in range(len(weeks)):
        ma = statistics.fmean(closes[j - 29:j + 1]) if j >= 29 else None
        s = stage[j - 1] if j else 0
        if ma is not None and ma_prev is not None:
            band, lo, hi = ma * .05, min(weeks[j]['open'], weeks[j]['close']), max(weeks[j]['open'], weeks[j]['close'])
            if lo > ma + band and ma > ma_prev:
                trend, s = 'up', 2
            elif hi < ma - band and ma < ma_prev:
                trend, s = 'down', 4
            elif trend == 'up':
                s = 3
            elif trend == 'down':
                s = 1
        stage[j], ma_prev = s, ma
    return [stage[idx[i] - 1] if idx[i] else 0 for i in range(len(bars))]


def supertrend(bars, n=10, mult=3.0):
    tr = [bars[0]['high'] - bars[0]['low']] + [max(b['high'] - b['low'], abs(b['high'] - p['close']), abs(b['low'] - p['close']))
                                              for p, b in zip(bars, bars[1:])]
    atr, a = [], None
    for i, x in enumerate(tr):
        a = (statistics.fmean(tr[:n]) if i == n - 1 else None) if a is None else (a * (n - 1) + x) / n
        atr.append(a)
    d, fu, fl, out = 1, None, None, []
    for i, b in enumerate(bars):
        if atr[i] is None:
            out.append(None)
            continue
        src, pc = (b['high'] + b['low']) / 2, bars[i - 1]['close']
        up, lo = src + mult * atr[i], src - mult * atr[i]
        fl = lo if fl is None or lo > fl or pc < fl else fl
        fu = up if fu is None or up < fu or pc > fu else fu
        if out and out[-1] is not None:
            d = (-1 if b['close'] <= fl else 1) if d == 1 else (1 if b['close'] >= fu else -1)
        out.append(d)
    return out


def events(bars, split):
    vf, st, sp = vixfix(bars), weekly_stage(bars), supertrend(bars)
    rows = []
    for t in range(140, len(bars) - max(H) - 1):
        o = bars[t + 1]['open']
        if not o:
            continue
        fwd = [100 * math.log(bars[t + h]['close'] / o) for h in H]
        day, half = bars[t]['time'] // 86400, int(bars[t]['time'] >= split)
        tags = ['全部 K 线', f'Weinstein 阶段 {st[t]}']
        buy, sell = vf[t]
        if buy and not vf[t - 1][0]:
            tags.append('VixFix 买点 (首日, ≥1 条)')
        if buy == 3:
            tags.append('VixFix 买点 (3 条齐)')
        if sell and not vf[t - 1][1]:
            tags.append('VixFix 卖点 (首日, ≥1 条)')
        if st[t] == 2 and st[t - 1] != 2:
            tags.append('进入阶段 2')
        if sp[t] == 1 and sp[t - 1] == -1:
            tags.append('Supertrend 翻多')
            if st[t] == 2:
                tags.append('Supertrend 翻多 + 阶段 2')
        if sp[t] == -1 and sp[t - 1] == 1:
            tags.append('Supertrend 翻空')
        rows += [(tag, half, day, *fwd) for tag in tags]
    return rows


def clustered(rows, k):
    by = defaultdict(list)
    for r in rows:
        by[r[2]].append(r[k])
    return [statistics.fmean(v) for v in by.values()]


def show(name, series, split):
    rows = [r for bars in series.values() for r in events(bars, split)]
    base = {(h, k): statistics.fmean([r[3 + k] for r in rows if r[0] == '全部 K 线' and r[1] == h]) for h in (0, 1) for k in (0, 1)}
    print(f'\n== {name}   基准（全部 K 线平均）前半 5日 {base[0, 0]:+.2f}% 20日 {base[0, 1]:+.2f}% | 后半 5日 {base[1, 0]:+.2f}% 20日 {base[1, 1]:+.2f}%')
    tags = sorted({r[0] for r in rows} - {'全部 K 线'}, key=lambda s: (not s.startswith('V'), not s.startswith('W'), s))
    for tag in tags:
        sub = [r for r in rows if r[0] == tag]
        cells = []
        for h in (0, 1):
            part = [r for r in sub if r[1] == h]
            if len({r[2] for r in part}) < 5:
                cells.append(f'{"—":<30}')
                continue
            pair = []
            for k in (0, 1):
                x = [v - base[h, k] for v in clustered(part, 3 + k)]
                pair.append(f'{statistics.fmean(x):+6.2f}% t{O.tstat(x):+5.1f}')
            cells.append('  '.join(pair))
        print(f'  {tag:<22} n {len(sub):>6} ({len({r[2] for r in sub}):>4} 天)  超额 5日/20日  前半 {cells[0]} | 后半 {cells[1]}')


def main():
    import trader_ideas as T
    show('美股 60 只 · 日线', T.load_pool('stock'), O.utc('2022-01-01'))
    show('ETF 15 只 · 日线', T.load_pool('etf'), O.utc('2022-01-01'))
    show('加密 BTC/ETH/SOL · 日线 · Coinbase 3 年', {s: I.group(I.load(s), 86400)[0] for s in I.SYMS}, O.utc('2025-06-01'))


if __name__ == '__main__':
    main()

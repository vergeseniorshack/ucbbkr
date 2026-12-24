# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Research-only: Intraday update of the daily range band on Vernier's cached 5-minute bars (~60 sessions, 61 symbols).

At 10:30 / 12:00 / 14:00 ET the running high H and price P are known. Final high = max(H, P + M),
M = running max of the rest of the session. Reflection principle: P(M > m) = 2(1 - Phi(m / s)),
s = remaining RTH volatility = sqrt(per-symbol RTH variance (mean of the prior 20 sessions'
5-minute realized variance) x share of the day's variance still ahead (time-of-day curve
estimated on the first 20 sessions only)). Scored on the sessions after those 20 only.
Same for the low, mirrored.
The 5-minute cache rolls (~60 sessions), so a rerun scores a later window than the .out file.

    python3 docs/experiments/range_band_nowcast.py
"""
import datetime as dt, json, math, sqlite3, statistics, sys
from contextlib import closing
from pathlib import Path
from statistics import NormalDist
sys.path.insert(0, str(Path(__file__).resolve().parent))
import range_band_accuracy as R
import market
from us_sessions import NY

N = NormalDist()
CUTS = {'10:30': 60, '12:00': 150, '14:00': 270}  # minutes after 09:30


def sessions(symbol):
    with closing(sqlite3.connect(str(R.ROOT / 'data/research.sqlite'))) as c:
        row = c.execute('select payload from cache where key=?', (f'flow:us:5m:{symbol}',)).fetchone()
    days = {}
    for b in market.unpack(row[0])['bars']:
        t = dt.datetime.fromtimestamp(b['time'], NY)
        m = t.hour * 60 + t.minute - 570
        if 0 <= m < 390:
            days.setdefault(t.date().isoformat(), []).append((m, b))
    return {d: v for d, v in sorted(days.items()) if len(v) >= 75}  # complete sessions only


def main():
    pool = R.T.load_pool('stock')
    symbols = {**pool, 'SPY': R.T.SPY}
    data = {s: sessions(s) for s in symbols}
    alldays = sorted({d for v in data.values() for d in v})
    fitdays = set(alldays[:20])
    # time-of-day variance curve from the first 20 sessions, all symbols
    slot = [0.0] * 78
    for v in data.values():
        for d, bars in v.items():
            if d in fitdays:
                for (m0, a), (m1, b) in zip(bars, bars[1:]):
                    slot[m1 // 5] += math.log(b['close'] / a['close']) ** 2
                slot[0] += math.log(bars[0][1]['close'] / bars[0][1]['open']) ** 2
    tot = sum(slot)
    left = {c: sum(slot[m // 5:]) / tot for c, m in CUTS.items()}
    print('剩余方差占比（前 20 个交易日估计）', {c: f'{100 * v:.0f}%' for c, v in left.items()})
    daily = {}
    for s, bars in symbols.items():
        for r in R.run(R.prepare(bars)):
            daily[(s, r['date'])] = r
    res = {c: dict(eH=[], eL=[], cH=[], cL=[], nH=[], nL=[], dH=[], dL=[]) for c in CUTS}
    sessions_used = 0
    for s, v in data.items():
        days = sorted(v)
        rv = {d: sum(math.log(b['close'] / a['close']) ** 2 for (_, a), (_, b) in zip(v[d], v[d][1:])) for d in days}
        for i, d in enumerate(days):
            if d in fitdays or i < 20 or (s, d) not in daily:
                continue
            sessions_used += 1
            sig_day = math.sqrt(statistics.fmean(rv[x] for x in days[i - 20:i]))
            bars = v[d]
            o = bars[0][1]['open']
            fh, fl = max(b['high'] for _, b in bars), min(b['low'] for _, b in bars)
            dr = daily[(s, d)]
            scale = o / dr['o']  # daily-bar open vs 5-minute open
            for c, m in CUTS.items():
                seen = [b for mm, b in bars if mm < m]
                H, L, P = max(b['high'] for b in seen), min(b['low'] for b in seen), seen[-1]['close']
                sd = sig_day * math.sqrt(left[c]) * P

                def up(qq):  # q-quantile of the final high
                    return max(H, P + sd * N.inv_cdf(1 - (1 - qq) / 2)) if qq > 0 else H

                def dn(qq):  # q-quantile of the final low (q small = deep)
                    return min(L, P - sd * N.inv_cdf(1 - qq / 2))
                h10, h50, h90 = (max(H, P + sd * N.inv_cdf(.5 + .5 * x)) if x > 0 else H for x in (.1, .5, .9))
                l10, l50, l90 = (min(L, P - sd * N.inv_cdf(.5 + .5 * x)) if x > 0 else L for x in (.9, .5, .1))
                r_ = res[c]
                r_['eH'].append(abs(h50 - fh) / o); r_['eL'].append(abs(l50 - fl) / o)
                r_['cH'].append(h10 - 1e-9 <= fh <= h90 + 1e-9); r_['cL'].append(l10 - 1e-9 <= fl <= l90 + 1e-9)
                r_['nH'].append(abs(H - fh) / o); r_['nL'].append(abs(L - fl) / o)
                r_['dH'].append(abs(dr['hi'][1] * scale - fh) / o); r_['dL'].append(abs(dr['lo'][1] * scale - fl) / o)
    print(f'评估样本：{sessions_used} 个「股票×交易日」，{len(alldays) - 20} 个交易日（{alldays[20]} → {alldays[-1]}）')
    med = statistics.median
    for c, r in res.items():
        print(f"{c}  日线模型中位误差 高 {100 * med(r['dH']):.2f}% 低 {100 * med(r['dL']):.2f}%  →  "
              f"盘中更新 高 {100 * med(r['eH']):.2f}% 低 {100 * med(r['eL']):.2f}%  "
              f"平均误差 高：只用已到高点 {100 * statistics.fmean(r['nH']):.2f}%  "
              f"日线 {100 * statistics.fmean(r['dH']):.2f}% → 盘中 {100 * statistics.fmean(r['eH']):.2f}%  低：已到 {100 * statistics.fmean(r['nL']):.2f}% 日线 {100 * statistics.fmean(r['dL']):.2f}% → 盘中 {100 * statistics.fmean(r['eL']):.2f}%  "
              f"80% 带覆盖 高 {100 * statistics.fmean(r['cH']):.0f}% 低 {100 * statistics.fmean(r['cL']):.0f}%")


if __name__ == '__main__':
    main()

# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Research-only: can the NQ-EQ range model (william05c/NQ-EQ-indicator, MIT) be made more accurate on Vernier data?

Walk-forward exactly as the original: expanding OLS refit every 21 bars, bands from the last 500
out-of-sample residuals, first 360 bars training only. Every new input is known at the forecast
time (the session open): the overnight gap open/prev_close and the VIX close of the prior session.

Declared before running (repo's own acceptance bar): a change counts only if it cuts mean abs
error by >= 2% in BOTH halves (2017-2021, 2022-2026) and keeps 80% coverage within 78-84%.
Coverage is also checked by ex-ante bucket (gap size, VIX level), not by realized range.
The app's backend/range_band.py keeps the original model plus the pre-open variant with VIX buckets.

    python3 docs/experiments/range_band_accuracy.py
"""
import bisect
import collections
import math
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT / 'docs/experiments')]
import regime  # noqa: E402
import trader_ideas as T  # noqa: E402

EPS, MIN_RESID, REFIT, WIN, WARM = 1e-4, 60, 21, 500, 360
ENV, problems = regime.load(None, long=True)
assert not problems, problems
VIX = {regime.day_of(b['time']): b['close'] for b in ENV['^VIX']}


def solve(A, b):
    k = len(b)
    M = [row[:] + [b[i]] for i, row in enumerate(A)]
    for i in range(k):
        M[i][i] += 1e-8
    for i in range(k):
        p = max(range(i, k), key=lambda r: abs(M[r][i]))
        M[i], M[p] = M[p], M[i]
        d = M[i][i]
        M[i] = [x / d for x in M[i]]
        for r in range(k):
            if r != i:
                f = M[r][i]
                M[r] = [x - f * y for x, y in zip(M[r], M[i])]
    return [M[i][k] for i in range(k)]


class Pool:
    """Rolling residual buffer with O(window) quantiles."""
    def __init__(self, win=WIN):
        self.win, self.fifo, self.sorted = win, collections.deque(), []

    def add(self, x):
        self.fifo.append(x)
        bisect.insort(self.sorted, x)
        if len(self.fifo) > self.win:
            self.sorted.pop(bisect.bisect_left(self.sorted, self.fifo.popleft()))

    def q(self, p):
        s = self.sorted
        return s[min(len(s) - 1, max(0, round(p * (len(s) - 1))))]

    def __len__(self):
        return len(self.fifo)


def gap_bucket(g):
    a = abs(g)
    return 0 if a < .005 else 1 if a < .02 else 2


def prepare(bars):
    rows = []
    vix_last = None
    for b in bars:
        d = regime.day_of(b['time'])
        rows.append(dict(date=d, open=b['open'], high=b['high'], low=b['low'], close=b['close'], vix_prev=vix_last))
        vix_last = VIX.get(d, vix_last)
    n = len(rows)
    rr = [(r['high'] - r['low']) / r['close'] for r in rows]
    lr = [0.0] + [math.log(rows[i]['close'] / rows[i - 1]['close']) for i in range(1, n)]
    for t, r in enumerate(rows):
        def trail(w):
            s = rr[max(0, t - w):t]
            return sum(s) / len(s) if s else 0
        v = statistics.stdev(lr[t - 20:t]) if t > 60 else .01
        r['base'] = [1, math.log(trail(5) + EPS), math.log(trail(20) + EPS), math.log(trail(60) + EPS), math.log(v + EPS)]
        r['gap'] = math.log(r['open'] / rows[t - 1]['close']) if t else 0.0
        r['sd'] = max(v, 1e-3)
        r['prev'] = rows[t - 1]['close'] if t else r['open']
    return rows


def features(r, extra):
    x = list(r['base'])
    if 'gap' in extra:
        z = r['gap'] / r['sd']
        x += [min(abs(z), 4.0), max(-4.0, min(4.0, z))]
    if 'vix' in extra:
        x += [math.log(r['vix_prev'] or 20)]
    return x


def run(rows, extra=(), band='pool', anchor='open'):
    """Yields one scored record per out-of-sample session."""
    k = len(features(rows[0], extra))
    XX = [[0.0] * k for _ in range(k)]
    XU, XD = [0.0] * k, [0.0] * k
    added, last, wU, wD = 60, -1, None, None
    pools = {}
    out = []
    for t in range(61, len(rows)):
        if last < 0 or t - last >= REFIT:
            while added < t:
                r = rows[added]
                x = features(r, extra)
                o = r['open']
                yu, yd = math.log(max(EPS, (r['high'] - o) / o)), math.log(max(EPS, (o - r['low']) / o))
                for i in range(k):
                    XU[i] += x[i] * yu
                    XD[i] += x[i] * yd
                    for j in range(k):
                        XX[i][j] += x[i] * x[j]
                added += 1
            wU, wD, last = solve(XX, XU), solve(XX, XD), t
        r = rows[t]
        x = features(r, extra)
        mU = sum(a * b for a, b in zip(x, wU))
        mD = sum(a * b for a, b in zip(x, wD))
        vx = r['vix_prev'] or 20
        key = gap_bucket(r['gap']) if band == 'gapband' else (1 if vx < 15 else 2 if vx < 22 else 3) if band == 'vixband' else 0
        gu, gd = pools.setdefault((0, 'u'), Pool()), pools.setdefault((0, 'd'), Pool())
        bu, bd = pools.setdefault((key, 'u') if key else 'none_u', Pool()), pools.setdefault((key, 'd') if key else 'none_d', Pool())
        pu, pd = (bu, bd) if key and len(bu) >= MIN_RESID else (gu, gd)
        if anchor == 'open':
            o = r['open']
            resu = math.log(max(EPS, (r['high'] - o) / o)) - mU
            resd = math.log(max(EPS, (o - r['low']) / o)) - mD
        else:  # pre-open plan: anchor at the prior close, signed log residual, no clamp
            o = r['prev']
            resu = math.log(r['high'] / (o * (1 + math.exp(mU))))
            resd = math.log(r['low'] / (o * (1 - min(.95, math.exp(mD)))))
        if t >= WARM and len(gu) >= MIN_RESID:
            if anchor == 'open':
                hi = [o * (1 + math.exp(mU + pu.q(p))) for p in (.1, .5, .9)]
                lo = [o * (1 - math.exp(mD + pd.q(p))) for p in (.9, .5, .1)]
            else:
                hi = [o * (1 + math.exp(mU)) * math.exp(pu.q(p)) for p in (.1, .5, .9)]
                lo = [o * (1 - min(.95, math.exp(mD))) * math.exp(pd.q(p)) for p in (.1, .5, .9)]
            out.append(dict(date=r['date'], eH=abs(hi[1] - r['high']) / o, eL=abs(lo[1] - r['low']) / o,
                            cH=hi[0] <= r['high'] <= hi[2], cL=lo[0] <= r['low'] <= lo[2],
                            gb=gap_bucket(r['gap']), vix=r['vix_prev'] or 20, hi=hi, lo=lo, o=o, sd=r['sd']))
        gu.add(resu)
        gd.add(resd)
        if key:
            bu.add(resu)
            bd.add(resd)
    return out


def avg(xs):
    xs = list(xs)
    return statistics.fmean(xs) if xs else float('nan')


def summary(recs):
    halves = {'17–21': [r for r in recs if '2017' <= r['date'][:4] <= '2021'],
              '22–26': [r for r in recs if r['date'][:4] >= '2022']}
    s = {}
    for h, rs in halves.items():
        s[h] = dict(mae=(statistics.fmean(r['eH'] for r in rs), statistics.fmean(r['eL'] for r in rs)))
    s['med'] = (statistics.median(r['eH'] for r in recs), statistics.median(r['eL'] for r in recs))
    s['cov'] = (statistics.fmean(r['cH'] for r in recs), statistics.fmean(r['cL'] for r in recs))
    s['gap'] = [avg((r['cH'] + r['cL']) / 2 for r in recs if r['gb'] == g) for g in (0, 1, 2)]
    s['gapn'] = [sum(r['gb'] == g for r in recs) for g in (0, 1, 2)]
    s['vix'] = [avg((r['cH'] + r['cL']) / 2 for r in recs if lo <= r['vix'] < hi)
                for lo, hi in ((0, 15), (15, 22), (22, 999))]
    return s


VARIANTS = [
    ('原版（5 个特征）', (), 'pool', 'open'),
    ('+ 隔夜跳空', ('gap',), 'pool', 'open'),
    ('+ VIX', ('vix',), 'pool', 'open'),
    ('+ 跳空 + VIX', ('gap', 'vix'), 'pool', 'open'),
    ('+ 跳空 + VIX + 按跳空分桶的带宽', ('gap', 'vix'), 'gapband', 'open'),
    ('收盘后预测 · 原版钳位法', (), 'clamp', 'close'),
    ('收盘后预测 · 带符号残差', (), 'pool', 'close'),
    ('收盘后预测 · 带符号残差 + VIX', ('vix',), 'pool', 'close'),
    ('收盘后预测 · 带符号残差 + 按VIX分档带宽', (), 'vixband', 'close'),
]


def report(title, series):
    print(f'\n== {title}')
    base = None
    for name, extra, band, anchor in VARIANTS:
        if band == 'clamp':
            continue  # reported in the earlier check; signed residual replaces it
        recs = [x for rows in series for x in run(rows, extra, band, anchor)]
        s = summary(recs)
        if anchor == 'open' and base is None:
            base = s
        ref = base if anchor == 'open' else s if name.endswith('带符号残差') else ref_close
        if name.endswith('带符号残差'):
            ref_close = s
        imp = '  '.join(f"{h} {100 * (1 - s[h]['mae'][0] / ref[h]['mae'][0]):+.1f}%/{100 * (1 - s[h]['mae'][1] / ref[h]['mae'][1]):+.1f}%"
                        for h in ('17–21', '22–26'))
        print(f"{name:<30} 中位误差 {100 * s['med'][0]:.3f}%/{100 * s['med'][1]:.3f}%  误差改善(高/低) {imp}  "
              f"覆盖 {100 * s['cov'][0]:.1f}%/{100 * s['cov'][1]:.1f}%  "
              f"按跳空 小/中/大 {'/'.join(f'{100 * v:.0f}' for v in s['gap'])}%  "
              f"按VIX 低/中/高 {'/'.join(f'{100 * v:.0f}' for v in s['vix'])}%")
    print(f"   跳空分桶样本：|gap|<0.5% / 0.5–2% / >2% = {'/'.join(map(str, s['gapn']))}")


if __name__ == '__main__':
    spy = prepare(T.SPY)
    stocks = [prepare(b) for b in T.load_pool('stock').values()]
    report('SPY', [spy])
    report('美股 60 只合并', stocks)

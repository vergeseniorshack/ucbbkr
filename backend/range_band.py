# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Daily high / low range band: where a session's extremes are likely to sit (display only).

Never an entry, exit, sizing or fill rule: limit fills at the band and a gap filter were tested on
the app rules (docs/experiments/range_band_execution.py) and none cleared the declared bar.

Model from william05c/NQ-EQ-indicator (MIT License, Copyright (c) 2026 William), web/model.js,
re-implemented: two log-linear OLS regressions predict the upside excursion (high - open) / open
and the downside excursion (open - low) / open from the mean (high - low) / close of the prior
5 / 20 / 60 sessions and the 20-session stdev of log close returns. Expanding-window refit every
21 sessions; the 10 / 50 / 90 % levels come from the last 500 out-of-sample log residuals, so an
80 % band is an empirical claim that the chart scores on itself.

Vernier additions (docs/experiments/range_band_accuracy.py):
- `next`: the session after the last completed close, anchored at that close (signed log residual
  of high / low vs the close, no clamp), so the band exists before the open;
- its width uses residuals of sessions in the same VIX bucket (prior close < 15, 15-22, >= 22) when
  that bucket holds >= 60 of them; on the 60-stock pool ex-ante coverage by VIX level moved from
  85 / 80 / 68 % to 77 / 79 / 81 %.
"""
import bisect
import collections
import math
import statistics

EPS, REFIT, WINDOW, MIN_RESID, MIN_FIT, WARM = 1e-4, 21, 500, 60, 120, 60
QUANTILES = (.1, .5, .9)
VIX_EDGES = (15.0, 22.0)
VIX_LABELS = ('VIX < 15', 'VIX 15–22', 'VIX ≥ 22')
COVERAGE_SPAN = 250
DEEPEST = .95  # a downside excursion factor never takes the low to or below zero


class _Pool:
    """Rolling residual window with sorted access."""

    def __init__(self):
        self.fifo, self.sorted = collections.deque(), []

    def add(self, x):
        self.fifo.append(x)
        bisect.insort(self.sorted, x)
        if len(self.fifo) > WINDOW:
            self.sorted.pop(bisect.bisect_left(self.sorted, self.fifo.popleft()))

    def q(self, p):
        s = self.sorted
        return s[min(len(s) - 1, max(0, round(p * (len(s) - 1))))]

    def __len__(self):
        return len(self.fifo)


def vix_bucket(value):
    if value is None:
        return None
    return 0 if value < VIX_EDGES[0] else 1 if value < VIX_EDGES[1] else 2


def _features(bars):
    """Row t uses bars before t only; row len(bars) describes the session after the last bar."""
    n = len(bars)
    rr = [(b['high'] - b['low']) / b['close'] for b in bars]
    lr = [0.0] + [math.log(bars[i]['close'] / bars[i - 1]['close']) for i in range(1, n)]
    rows = [None] * (n + 1)
    for t in range(WARM + 1, n + 1):
        mean = lambda w: sum(rr[t - w:t]) / w
        rows[t] = [1.0, math.log(mean(5) + EPS), math.log(mean(20) + EPS), math.log(mean(60) + EPS),
                   math.log(statistics.stdev(lr[t - 20:t]) + EPS)]
    return rows


def _solve(A, b):
    k = len(b)
    M = [row[:] + [b[i]] for i, row in enumerate(A)]
    for i in range(k):
        M[i][i] += 1e-8
    for i in range(k):
        p = max(range(i, k), key=lambda r: abs(M[r][i]))
        M[i], M[p] = M[p], M[i]
        d = M[i][i] or 1e-12
        M[i] = [x / d for x in M[i]]
        for r in range(k):
            if r != i and M[r][i]:
                f = M[r][i]
                M[r] = [x - f * y for x, y in zip(M[r], M[i])]
    return [M[i][k] for i in range(k)]


def _round(values):
    return [round(v, 6) for v in values]


def bands(bars, forming=None, vix=None, day=None):
    """Walk-forward bands for completed daily bars.

    vix maps session date -> VIX close and `day` maps a bar to its session date; without them the
    next-session width uses every residual. Returns series (open-anchored band of each completed
    bar once the model is warm), today (open-anchored band of `forming`), next (close-anchored band
    of the session after the last bar), coverage of the series' last COVERAGE_SPAN bands and
    by_index[t] = the close-anchored band of bar t (t = len(bars) is `next`).
    """
    n = len(bars)
    empty = dict(series=[], today=None, next=None, coverage=None, close_coverage=None, by_index=[None] * (n + 1))
    if n <= WARM + MIN_FIT or any(min(b['open'], b['high'], b['low'], b['close']) <= 0 for b in bars):
        return empty
    X = _features(bars)
    XX, XU, XD = [[0.0] * 5 for _ in range(5)], [0.0] * 5, [0.0] * 5
    added, fitted, wU, wD = WARM + 1, None, None, None
    open_u, open_d = _Pool(), _Pool()
    close_u, close_d = {None: _Pool()}, {None: _Pool()}
    series, by_index, today = [], [None] * (n + 1), None
    close_hits = collections.deque(maxlen=COVERAGE_SPAN)

    def excursions(b, base):
        return (math.log(max(EPS, (b['high'] - base) / base)), math.log(max(EPS, (base - b['low']) / base)))

    def open_band(o, mu, md):
        hi = [o * (1 + math.exp(mu + open_u.q(p))) for p in QUANTILES]
        lo = [o * (1 - min(DEEPEST, math.exp(md + open_d.q(p)))) for p in reversed(QUANTILES)]
        return hi, lo

    for t in range(WARM + 1, n + 1):
        if t - (WARM + 1) >= MIN_FIT and (fitted is None or t - fitted >= REFIT):
            while added < t:
                x, (yu, yd) = X[added], excursions(bars[added], bars[added]['open'])
                for i in range(5):
                    XU[i] += x[i] * yu
                    XD[i] += x[i] * yd
                    for j in range(5):
                        XX[i][j] += x[i] * x[j]
                added += 1
            wU, wD, fitted = _solve(XX, XU), _solve(XX, XD), t
        if wU is None:
            continue
        x = X[t]
        mu, md = sum(a * b for a, b in zip(x, wU)), sum(a * b for a, b in zip(x, wD))
        prev = bars[t - 1]['close']
        up_factor, down_factor = 1 + math.exp(mu), 1 - min(DEEPEST, math.exp(md))
        bucket = vix_bucket(vix.get(day(bars[t - 1]))) if vix and day else None
        if len(close_u[None]) >= MIN_RESID:
            key = bucket if bucket is not None and len(close_u.get(bucket, ())) >= MIN_RESID else None
            by_index[t] = dict(hi=_round([prev * up_factor * math.exp(close_u[key].q(p)) for p in QUANTILES]),
                               lo=_round([prev * down_factor * math.exp(close_d[key].q(p)) for p in QUANTILES]),
                               anchor=prev, vix=VIX_LABELS[key] if key is not None else None)
        if t == n:
            if forming and len(open_u) >= MIN_RESID and forming.get('open', 0) > 0:
                hi, lo = open_band(forming['open'], mu, md)
                today = dict(time=forming['time'], hi=_round(hi), lo=_round(lo), anchor=forming['open'])
            break
        b = bars[t]
        prediction = by_index[t]
        if prediction:
            hi, lo = prediction['hi'], prediction['lo']
            close_hits.append((hi[0] <= b['high'] <= hi[2], lo[0] <= b['low'] <= lo[2]))
        if len(open_u) >= MIN_RESID:
            hi, lo = open_band(b['open'], mu, md)
            series.append(dict(time=b['time'], hi=_round(hi), lo=_round(lo),
                               hit_high=hi[0] <= b['high'] <= hi[2], hit_low=lo[0] <= b['low'] <= lo[2]))
        yu, yd = excursions(b, b['open'])
        open_u.add(yu - mu)
        open_d.add(yd - md)
        for key in {None, bucket}:
            close_u.setdefault(key, _Pool()).add(math.log(b['high'] / (prev * up_factor)))
            close_d.setdefault(key, _Pool()).add(math.log(b['low'] / (prev * down_factor)))
    recent = series[-COVERAGE_SPAN:]
    coverage = dict(high=sum(r['hit_high'] for r in recent) / len(recent), low=sum(r['hit_low'] for r in recent) / len(recent),
                    count=len(recent)) if recent else None
    close_coverage = dict(high=sum(hi for hi, _ in close_hits) / len(close_hits), low=sum(lo for _, lo in close_hits) / len(close_hits),
                          count=len(close_hits)) if close_hits else None
    return dict(series=series, today=today, next=None if today else by_index[n], coverage=coverage,
                close_coverage=close_coverage, by_index=by_index)


def chart(bars, forming=None, vix=None, day=None):
    """The /api/history payload: by_index stays server side."""
    out = bands(bars, forming, vix, day)
    out.pop('by_index')
    return out

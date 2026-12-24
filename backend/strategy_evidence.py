# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Uncertainty on net daily strategy returns, without external dependencies."""
import datetime as dt
import math
import random
import statistics
from itertools import accumulate

NORMAL = statistics.NormalDist()
EULER_GAMMA = 0.5772156649015329
MIN_DAYS = 40


def daily_returns(curve, capital):
    """Use one marked close per UTC date, including flat days and trading costs."""
    closes = {}
    for point in curve:
        day = dt.datetime.fromtimestamp(point['time'], dt.timezone.utc).date().isoformat()
        closes[day] = point['value']
    days = sorted(closes)
    values = [capital, *(closes[d] for d in days)]
    if any(not math.isfinite(v) or v <= 0 for v in values):
        return days, []
    return days, [b / a - 1 for a, b in zip(values, values[1:])]


def block_interval(values):
    """Circular moving-block bootstrap, with contiguous session returns inside a block."""
    n = len(values)
    block = max(5, round(n ** (1 / 3)))
    if n < MIN_DAYS or n < 8 * block:
        return None, block
    prefix = list(accumulate([*values, *values[:block - 1]], initial=0.0))
    sums = [prefix[i + block] - prefix[i] for i in range(n)]
    count, remainder = divmod(n, block)
    rng = random.Random(8617)
    estimates = []
    for _ in range(1000):
        total = math.fsum(rng.choices(sums, k=count))
        if remainder:
            i = rng.randrange(n)
            total += prefix[i + remainder] - prefix[i]
        estimates.append(total / n)
    estimates.sort()
    return [estimates[25] * 1e4, estimates[974] * 1e4], block


def analyze(values, trades, periods):
    n = len(values)
    row = dict(days=n, trades=trades, periods=periods)
    if n < MIN_DAYS or trades < 10:
        return dict(row, state='insufficient')
    mu, sd = statistics.mean(values), statistics.stdev(values)
    if sd <= 1e-12:
        return dict(row, state='constant')
    sr = mu / sd
    # Central moments of the period returns, with raw kurtosis (Gaussian = 3).
    z = [(r - mu) / (sd * math.sqrt((n - 1) / n)) for r in values]
    skew, kurt = statistics.mean(x ** 3 for x in z), statistics.mean(x ** 4 for x in z)
    sr_variance = 1 - skew * sr + (kurt - 1) * sr ** 2 / 4
    interval, block = block_interval(values)
    return dict(row, state='ready', period_sharpe=sr, sharpe=sr * math.sqrt(periods),
                sharpe_variance=sr_variance, mean_bps=mu * 1e4, mean_bps_interval=interval,
                block=block)


def deflated(row, comparable):
    """Bailey–López de Prado DSR as a sensitivity to the number of comparable trials."""
    sigmas = [x for x in comparable if x is not None]
    n = len(comparable)
    if len(sigmas) < 2 or row.get('state') != 'ready' or row['sharpe_variance'] <= 0:
        return None
    sd = statistics.stdev(sigmas)
    if sd <= 1e-12:
        return None
    benchmark = sd * ((1 - EULER_GAMMA) * NORMAL.inv_cdf(1 - 1 / n)
                      + EULER_GAMMA * NORMAL.inv_cdf(1 - 1 / (n * math.e)))
    score = (row['period_sharpe'] - benchmark) * math.sqrt((row['days'] - 1) / row['sharpe_variance'])
    return dict(probability=NORMAL.cdf(score), benchmark=benchmark * math.sqrt(row['periods']),
                trials=n, measured=len(sigmas))

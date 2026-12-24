# free signals: https://194-242-56-10.sslip.io/m/gh
"""Replay a frozen 20-session stock ranking comparison using local Yahoo and SEC data."""

import argparse
from collections import Counter
from dataclasses import dataclass
import gzip
import json
from pathlib import Path
from statistics import mean, median

import selection_weights as fixed

from factors import _splits
import fundamentals
import market
import research_ledger
from scorecards import daily_rows
import selection


KEY = 'rolling-selection-20d'
TITLE = '美股选股 · 20 日滚动对照'
COSTS = (15, 30)
TRAIN_MIN = 12
TRAIN_MAX = 24
RIDGE_PENALTY = .01
FEATURES = tuple(selection.METRICS)
MODELS = ('universe_equal', 'factor_strength', *(f'model_{name}' for name in selection.MODELS), 'ridge')


@dataclass(frozen=True)
class Cohort:
    signal: str
    sessions: tuple
    factors: dict
    orders: dict


@dataclass(frozen=True)
class Window:
    cohort: Cohort
    paths: dict

    @property
    def exit(self):
        return self.cohort.sessions[-1]


def build_cohorts(histories, reports):
    if not histories.get('SPY'):
        raise ValueError('需要本地 SPY 长历史日线缓存')
    dates = sorted(daily_rows(histories['SPY']['bars'], False))
    bars = {symbol: daily_rows(histories[symbol]['bars'], False) for symbol in selection.STOCKS
            if histories.get(symbol) and reports.get(symbol)}
    split_events = {symbol: [(selection.session(t), ratio) for t, ratio in _splits(histories[symbol])]
                    for symbol in bars}
    start = next((i for i, day in enumerate(dates) if day >= fixed.FIRST), len(dates))
    exclusions = Counter()
    skipped = []
    cohorts = []
    for i in range(start, len(dates) - fixed.HOLD, fixed.HOLD):
        signal = dates[i]
        sessions = tuple(dates[i + 1:i + fixed.HOLD + 1])
        if sessions[-1] > fixed.LAST:
            break
        if i < selection.LOOKBACK - 1:
            skipped.append(dict(signal=signal, reason='lookback'))
            continue
        rows = []
        for symbol, prices in bars.items():
            try:
                rows.append(fixed.ranking_row(symbol, prices, split_events[symbol], reports[symbol]['facts'],
                                              dates[i - selection.LOOKBACK + 1:i + 1]))
            except ValueError as exc:
                exclusions[str(exc)] += 1
        orders = fixed.cohort(rows)
        if not orders:
            skipped.append(dict(signal=signal, reason='incomplete_factors'))
            continue
        eligible = orders['universe_equal']
        exclusions['因子不全'] += len(rows) - len(eligible)
        factors = {row['symbol']: tuple(row['factors'][key]['score'] / 100 for key in FEATURES)
                   for row in rows if row['symbol'] in eligible}
        cohorts.append(Cohort(signal, sessions, factors, {key: orders[key] for key in MODELS if key != 'ridge'}))
    return cohorts, bars, skipped, dict(exclusions)


def observe(cohort, bars):
    paths = {}
    missing = []
    for symbol in cohort.factors:
        daily = [bars[symbol].get(day) for day in cohort.sessions]
        if any(not bar or bar['volume'] <= 0 or bar['close'] <= 0 for bar in daily) or daily[0]['open'] <= 0:
            missing.append(symbol)
            continue
        paths[symbol] = tuple(bar['close'] / daily[0]['open'] for bar in daily)
    return (None if missing else Window(cohort, paths)), missing


def fit(history):
    """Ridge on daily cross-sectional deviations, with equal weight per decision date."""
    size = len(FEATURES)
    matrix = [[RIDGE_PENALTY if i == j else 0.0 for j in range(size)] for i in range(size)]
    target = [0.0] * size
    cost = (1 - COSTS[0] / 10000) / (1 + COSTS[0] / 10000)
    for window in history:
        factors = window.cohort.factors
        center = [mean(column) for column in zip(*factors.values())]
        returns = {symbol: path[-1] * cost - 1 for symbol, path in window.paths.items()}
        average = mean(returns.values())
        weight = 1 / (len(history) * len(factors))
        for symbol, values in factors.items():
            centered = [value - avg for value, avg in zip(values, center)]
            for i, value in enumerate(centered):
                target[i] += weight * value * (returns[symbol] - average)
                for j, other in enumerate(centered):
                    matrix[i][j] += weight * value * other

    # Positive ridge penalty makes the covariance matrix positive definite.
    for i in range(size):
        for j in range(i + 1, size):
            multiplier = matrix[j][i] / matrix[i][i]
            for k in range(i + 1, size):
                matrix[j][k] -= multiplier * matrix[i][k]
            target[j] -= multiplier * target[i]
    coefficients = [0.0] * size
    for i in reversed(range(size)):
        tail = sum(matrix[i][j] * coefficients[j] for j in range(i + 1, size))
        coefficients[i] = (target[i] - tail) / matrix[i][i]
    return coefficients


def training_before(history, signal):
    return [window for window in history if window.exit < signal][-TRAIN_MAX:]


def rank(cohort, train):
    coefficients = fit(train)
    scores = {symbol: sum(value * weight for value, weight in zip(values, coefficients))
              for symbol, values in cohort.factors.items()}
    ranked = sorted(scores, key=lambda symbol: (-scores[symbol], symbol))
    return dict(cohort.orders, ridge=ranked[:len(cohort.orders['factor_strength'])]), dict(zip(FEATURES, coefficients))


def rolling(cohorts, bars, skipped):
    history = []
    comparisons = []
    for cohort in cohorts:
        train = training_before(history, cohort.signal)
        ready = len(train) >= TRAIN_MIN
        if ready:
            orders, coefficients = rank(cohort, train)
        window, missing = observe(cohort, bars)
        if missing:
            skipped.append(dict(signal=cohort.signal, reason='incomplete_outcomes', symbols=missing))
            continue
        history.append(window)
        if not ready:
            skipped.append(dict(signal=cohort.signal, reason='training', train_windows=len(train)))
            continue
        paths = {model: [mean(values) for values in zip(*(window.paths[symbol] for symbol in orders[model]))]
                 for model in MODELS}
        comparisons.append(dict(signal=cohort.signal, entry=cohort.sessions[0], exit=window.exit,
                                train_first=train[0].cohort.signal, train_through=train[-1].exit,
                                train_windows=len(train), coefficients=coefficients,
                                orders=orders, paths=paths))
    return comparisons


def performance(windows, model, bps):
    cost = bps / 10000
    capital = peak = 1.0
    drawdown = 0.0
    net_returns = []
    turnover = []
    for window in windows:
        path = window['paths'][model]
        gross = path[-1]
        funded = capital / (1 + cost)
        for ratio in [*path[:-1], gross * (1 - cost)]:
            equity = funded * ratio
            peak = max(peak, equity)
            drawdown = max(drawdown, 1 - equity / peak)
        capital = equity
        net_returns.append(gross * (1 - cost) / (1 + cost) - 1)
        turnover.append(100 * (1 + gross) / (1 + cost))
    return dict(cumulative_pct=100 * (capital - 1), drawdown_pct=100 * drawdown,
                turnover_pct=mean(turnover), win_pct=100 * mean(r > 0 for r in net_returns)), net_returns


def summarize(comparisons):
    rows = []
    periods = dict(full=comparisons, earlier=[w for w in comparisons if w['signal'] < fixed.SPLIT],
                   later=[w for w in comparisons if w['signal'] >= fixed.SPLIT])
    for period, windows in periods.items():
        if not windows:
            continue
        for bps in COSTS:
            metrics = {model: performance(windows, model, bps) for model in MODELS}
            for model, (stats, returns) in metrics.items():
                equal = [a - b for a, b in zip(returns, metrics['universe_equal'][1])]
                strength = [a - b for a, b in zip(returns, metrics['factor_strength'][1])]
                rows.append(dict(period=period, model=model, bps=bps, windows=len(windows),
                                 median_eligible=median(len(w['orders']['universe_equal']) for w in windows),
                                 excess_bps=1e4 * mean(equal), versus_strength_bps=1e4 * mean(strength),
                                 strength_interval=fixed.relative_interval(strength) if model != 'factor_strength' else None,
                                 beats_strength=sum(value > 0 for value in strength) if model != 'factor_strength' else None,
                                 **stats))
    return rows


def evaluate(histories, reports):
    cohorts, bars, skipped, exclusions = build_cohorts(histories, reports)
    comparisons = rolling(cohorts, bars, skipped)
    if not comparisons:
        raise ValueError('训练或评估样本不足。需要固定池长日线与历史 SEC 财报缓存。')
    return dict(rows=summarize(comparisons), windows=comparisons, skipped=sorted(skipped, key=lambda w: w['signal']),
                exclusions=exclusions, symbols=len(bars), pool_size=len(selection.STOCKS),
                earliest=comparisons[0]['signal'], latest=comparisons[-1]['exit'])


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--snapshot', type=Path, help='Read an existing .json.gz input snapshot, or save one if absent.')
    cli.add_argument('--record', action='store_true', help='Archive this run in the local dashboard.')
    args = cli.parse_args()
    snapshot = args.snapshot
    load_snapshot = snapshot is not None and snapshot.exists()
    if load_snapshot:
        with gzip.open(snapshot, 'rt', encoding='utf-8') as source:
            histories, reports = json.load(source)
    else:
        histories, reports = fixed.inputs()
    report = evaluate(histories, reports)
    if snapshot is not None and not load_snapshot:
        with gzip.open(snapshot, 'xt', encoding='utf-8') as target:
            json.dump([histories, reports], target, allow_nan=False, separators=(',', ':'))
    if args.record:
        hashes = dict(yahoo_daily=research_ledger.digest(histories), sec_company_facts=research_ledger.digest(reports))
        method = research_ledger.digest([research_ledger.file_digest(path) for path in
                                         [__file__, fixed.__file__, fundamentals.__file__, selection.__file__]])
        params = dict(first=fixed.FIRST, split=fixed.SPLIT, last=fixed.LAST, hold_sessions=fixed.HOLD,
                      cutoff='label_exit_session < test_signal_session', train_min=TRAIN_MIN, train_max=TRAIN_MAX,
                      ridge_penalty=RIDGE_PENALTY, models=selection.MODELS, fees_bps=COSTS,
                      min_eligible=fixed.MIN_COUNT, pool=selection.POOL_VERSION)
        market.init()
        report['id'] = research_ledger.record(KEY, TITLE, method, hashes, params, report)
    print(json.dumps(report, allow_nan=False))


if __name__ == '__main__':
    main()

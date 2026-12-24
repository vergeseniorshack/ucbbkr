# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Replay LabSpeculation's bullish MACD histogram rule, with separate entry and exit controls.

Run: python3 -B docs/experiments/labspec_macd.py --crypto-4h data/coinbase-labspec-4h.json
The optional input maps BTC-USD and ETH-USD to sorted Coinbase Advanced Trade candles
from 2022-05-01 through 2026-11-27 UTC. Daily bars are read from a read-only SQLite cache.
The replay never opens a live or paper account. Periods, filters and costs are fixed below.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import random
import sqlite3
import statistics
import sys
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
import market
import paper
import research_ledger
from divergence import divergence_events
from scorecards import daily_rows
from strategy import signals, validate_bars

CAPITAL = 10_000
RISK_PCT, POSITION_PCT, PORTFOLIO_RISK_PCT = 0.5, 25, 2
COST = {'us': (10, 5), 'crypto': (5, 5)}  # fee and slippage in bps, each side
COINS = dict.fromkeys(('BTC-USD', 'ETH-USD'), 'crypto')
DAILY = ('2020-01-02', '2023-01-03', '2026-11-27')
FOUR_HOUR = ('2022-07-01', '2024-10-01', '2026-11-27')
UTC = dt.timezone.utc


@dataclass(frozen=True)
class Variant:
    name: str
    confirm: int | str
    target: float | None = None
    filter: str = ''
    use_first_stop: bool = False


VARIANTS = (
    Variant('baseline', 'cross'),
    Variant('one_runner', 1), Variant('two_runner', 2),
    Variant('one_runner_rvol', 1, filter='rvol'), Variant('one_runner_effort', 1, filter='effort'),
    Variant('two_runner_rvol', 2, filter='rvol'), Variant('two_runner_effort', 2, filter='effort'),
    Variant('one_1.1R', 1, 1.1), Variant('two_1.1R', 2, 1.1),
    Variant('two_1.1R_same_stop', 2, 1.1, use_first_stop=True),
    Variant('two_1.1R_rvol', 2, 1.1, 'rvol'),
    Variant('two_1.1R_effort', 2, 1.1, 'effort'),
    Variant('two_1.1R_20pct', 2, 1.1, 'depth'),
    Variant('two_1.1R_triple', 2, 1.1, 'triple'),
)


def utc_day(stamp):
    return dt.datetime.fromtimestamp(stamp, UTC).date().isoformat()


def daily_data():
    uri = (ROOT / 'data/research.sqlite').as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True)) as db:
        for symbol in sorted(set(paper.POOLS['stock']) | set(paper.POOLS['etf']) | set(COINS)):
            key = f'bars:{symbol}:1d:long'
            payload, = db.execute('SELECT payload FROM cache WHERE key=?', (key,)).fetchone()
            candles = market.unpack(payload)['bars']
            validate_bars(candles)
            yield symbol, list(daily_rows(candles, symbol in COINS).items())


def four_hour_data(path):
    data = json.loads(path.read_text())
    assert data.keys() == COINS.keys()
    for symbol, candles in data.items():
        validate_bars(candles)
        assert all(bar['time'] % 14400 == 0 for bar in candles)
        lookup = {bar['time']: bar for bar in candles}
        # Coinbase returned no four-hour candles for either product at this timestamp.
        # A zero-volume bar retains elapsed time, with no signals or fills during the gap.
        missing = set(range(candles[0]['time'], candles[-1]['time'] + 14400, 14400)) - lookup.keys()
        known_gap = int(dt.datetime(2025, 10, 25, 16, tzinfo=UTC).timestamp())
        assert missing <= {known_gap}, (symbol, missing)
        for i in sorted(missing):
            close = lookup[i - 14400]['close']
            lookup[i] = dict(time=i, open=close, high=close, low=close, close=close, volume=0)
        yield symbol, [(i, lookup[i]) for i in sorted(lookup)]


def prepared(rows):
    keys, bars = zip(*rows)
    native, lines = signals(bars, 'medium', 'macd_zero')
    hist = lines['macd']['hist']
    first = divergence_events(bars, hist, bullish=True)
    atr = lines['atr']
    events = {'cross': {}, 1: {}, 2: {}}
    for i, flag in enumerate(native):
        if flag['enter'] and bars[i]['volume'] > 0:
            events['cross'][keys[i]] = (None, None, set())
    for i in first[2]:
        if i < 60:
            continue
        # Locate the completed prior wave and current trough using only bars through i.
        start = i - 1
        while hist[start - 1] is not None and hist[start - 1] < 0:
            start -= 1
        prior = start - 1
        while hist[prior] is not None and hist[prior] >= 0:
            prior -= 1
        end = prior
        while hist[prior - 1] is not None and hist[prior - 1] < 0:
            prior -= 1
        trough = min(range(start, i), key=hist.__getitem__)
        old = min(hist[prior:end + 1])
        flags = set()
        if i in first[3]:
            flags.add('triple')
        if hist[trough] / old <= 0.8:
            flags.add('depth')
        if trough >= 20:
            average = statistics.mean(b['volume'] for b in bars[trough - 20:trough])
            if average > 0 and bars[trough]['volume'] >= 1.5 * average:
                flags.add('rvol')
                if bars[trough - 1]['close'] - bars[trough]['close'] <= 0.5 * atr[trough]:
                    flags.add('effort')
        stop = bars[i]['low'] - atr[i]
        if bars[i]['volume'] > 0:
            events[1][keys[i]] = (stop, stop, flags)
            j = i + 1
            if j < len(hist) and hist[i] < hist[j] < 0 and bars[j]['volume'] > 0:
                events[2][keys[j]] = (bars[j]['low'] - atr[j], stop, flags)
    return dict(rows), dict(zip(keys, native)), events


def replay(series, groups, keys, variant, fee_bps, slip_bps, pause):
    fee, slip = fee_bps / 10000, slip_bps / 10000
    exit_factor = (1 - fee) * (1 - slip)
    entry_factor = (1 + fee) * (1 + slip)
    params = dict(position_cap=POSITION_PCT, **paper.RISK_DEFAULTS)
    params['portfolio_risk_cap'] = PORTFOLIO_RISK_PCT
    positions, trades, curve = {}, [], []
    cash = CAPITAL
    admitted, ambiguous = 0, 0

    def sell(symbol, raw, reason):
        nonlocal cash
        pos = positions.pop(symbol)
        proceeds = pos['qty'] * raw * exit_factor
        cash += proceeds
        pnl = proceeds - pos['cost']
        trades.append(dict(symbol=symbol, open_key=pos['open_key'], exit_key=key, pnl=pnl,
                           r=pnl / pos['risk'], reason=reason))

    for index, (prev, key) in enumerate(zip(keys, keys[1:]), 1):
        bars = {s: row[key] for s, (row, _, _) in series.items()}
        exited = set()
        for symbol, pos in list(positions.items()):
            bar = bars[symbol]
            if not bar['volume']:
                continue
            if bar['open'] <= pos['stop']:
                sell(symbol, bar['open'], 'gap_stop')
            elif pos['target'] is not None and bar['open'] >= pos['target']:
                sell(symbol, pos['target'], 'target')
            elif variant.target is None and (series[symbol][1][prev]['exit'] or index - pos['index'] >= pause):
                sell(symbol, bar['open'], 'runner')
            else:
                continue
            exited.add(symbol)
        opens = {s: bars[s]['open'] if bars[s]['volume'] else pos['last_close'] for s, pos in positions.items()}
        equity_open = cash + math.fsum(positions[s]['qty'] * p for s, p in opens.items())
        candidates = []
        for symbol, (_, flags, events) in series.items():
            event = events[variant.confirm].get(prev)
            bar = bars[symbol]
            if event is None or not bar['volume'] or symbol in positions or symbol in exited:
                continue
            stop, first_stop, tags = event
            if variant.filter and variant.filter not in tags:
                continue
            if variant.use_first_stop:
                stop = first_stop
            raw = bar['open']
            price = raw * (1 + slip)
            if stop is None:
                stop = price - max(2.2 * flags[prev]['atr'], 0.015 * price)
            stop = max(1e-6, stop)
            if raw <= stop:
                continue
            per_risk = raw * entry_factor - stop * exit_factor
            rate = raw * entry_factor / per_risk
            candidates.append(dict(symbol=symbol, group=groups[symbol], price=price, raw=raw, stop=stop,
                                   per_risk=per_risk, cost_per_risk=rate,
                                   max_risk=equity_open * min(RISK_PCT, POSITION_PCT / rate) / 100))
        risks = paper.entry_sizes(candidates, positions, opens, equity_open, cash, 1, params, exit_factor)
        for order in candidates:
            symbol, price, stop = order['symbol'], order['price'], order['stop']
            risk = risks[symbol]
            qty = risk / order['per_risk']
            if qty * price < paper.MIN_FILL:
                continue
            cost = qty * order['raw'] * entry_factor
            cash -= cost
            target = price + variant.target * (price - stop) if variant.target else None
            positions[symbol] = dict(qty=qty, cost=cost, risk=risk, entry=price, stop=stop, target=target,
                                     group=order['group'], index=index, open_key=key, last_close=bars[symbol]['close'])
            admitted += 1
        for symbol, pos in list(positions.items()):
            bar = bars[symbol]
            if not bar['volume']:
                continue
            stop, target = pos['stop'], pos['target']
            if bar['low'] <= stop:
                ambiguous += target is not None and bar['high'] >= target
                sell(symbol, stop, 'stop')
            elif target is not None and bar['high'] >= target:
                sell(symbol, target, 'target')
            else:
                pos['last_close'] = bar['close']
        net_mark = math.fsum(p['qty'] * p['last_close'] * exit_factor for p in positions.values())
        assert cash >= -1e-6
        curve.append(dict(equity=cash + net_mark))
    assert cash >= -1e-6 and admitted == len(trades) + len(positions)
    reconciliation = CAPITAL + math.fsum(t['pnl'] for t in trades) + net_mark - math.fsum(p['cost'] for p in positions.values())
    assert math.isclose(curve[-1]['equity'], reconciliation, abs_tol=1e-6)
    return paper.equity_metrics(curve, CAPITAL), trades, len(positions), ambiguous


def mean_interval(trades, day_of):
    """Resample calendar quarters, keeping trades from all symbols on the same dates together."""
    blocks = defaultdict(list)
    for trade in trades:
        day = dt.date.fromisoformat(day_of(trade['open_key']))
        blocks[(day.year, (day.month - 1) // 3)].append(trade['r'])
    if len(blocks) < 8:
        return None
    grouped = [(math.fsum(rs), len(rs)) for rs in blocks.values()]
    rng = random.Random(1701)
    replicates = []
    for _ in range(3000):
        sample = rng.choices(grouped, k=len(grouped))
        replicates.append(math.fsum(x[0] for x in sample) / sum(x[1] for x in sample))
    replicates.sort()
    return replicates[75], replicates[2924]


def run_pool(series, groups, calendar, name, bounds, market_kind):
    from_day = utc_day if name.endswith('4h') else str
    first, split, last = bounds
    spans = dict(full=[k for k in calendar if first <= from_day(k) <= last],
                 early=[k for k in calendar if first <= from_day(k) < split],
                 late=[k for k in calendar if split <= from_day(k) <= last])
    relevant = {s: series[s] for s in groups}
    assert all(all(k in row for k in spans['full']) for row, _, _ in relevant.values())
    passes = [(0, 'full'), (1, 'full'), (1, 'early'), (1, 'late'), (2, 'full')]
    if market_kind == 'crypto':
        passes.append(('high65bps', 'full'))
    for cost, span in passes:
        keys = spans[span]
        fee, slip = (60, 5) if cost == 'high65bps' else [bps * cost for bps in COST[market_kind]]
        print(f'{name} {span} {fee}+{slip} bps {from_day(keys[0])}–{from_day(keys[-1])} {len(keys)} candles', file=sys.stderr)
        for variant in VARIANTS:
            metrics, trades, open_count, ambiguous = replay(relevant, groups, keys, variant, fee, slip, 40)
            rs = [t['r'] for t in trades]
            closed = len(rs)
            by_symbol = {s: [t['r'] for t in trades if t['symbol'] == s] for s in groups} if market_kind == 'crypto' else {}
            yield dict(pool=name, span=span, cost=cost, variant=variant.name,
                       first=from_day(keys[0]), last=from_day(keys[-1]), bars=len(keys),
                       closed=closed, opened=open_count, ambiguous=ambiguous,
                       win=100 * sum(r > 0 for r in rs) / closed if closed else None,
                       avg_r=statistics.mean(rs) if closed else None,
                       ci=mean_interval(trades, from_day) if span == 'full' and cost == 1 else None,
                       by_symbol={s: [len(x), statistics.mean(x) if x else None] for s, x in by_symbol.items()},
                       **metrics)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--crypto-4h', type=Path)
    parser.add_argument('--record',action='store_true')
    args = parser.parse_args()
    raw_daily = dict(daily_data())
    daily = {s: prepared(rows) for s, rows in raw_daily.items()}
    results = []
    for name, pool in paper.POOLS.items():
        results.extend(run_pool(daily, pool, daily['SPY'][0], name, DAILY, 'us'))
    results.extend(run_pool(daily, COINS, daily['BTC-USD'][0], 'crypto1d', DAILY, 'crypto'))
    btc = {'BTC-USD': 'crypto'}
    results.extend(run_pool(daily, btc, daily['BTC-USD'][0], 'btc1d', FOUR_HOUR, 'crypto'))
    if args.crypto_4h:
        intraday = {s: prepared(rows) for s, rows in four_hour_data(args.crypto_4h)}
        results.extend(run_pool(intraday, COINS, intraday['BTC-USD'][0], 'crypto4h', FOUR_HOUR, 'crypto'))
        results.extend(run_pool(intraday, btc, intraday['BTC-USD'][0], 'btc4h', FOUR_HOUR, 'crypto'))
    if args.record:
        inputs=dict(daily=research_ledger.digest(raw_daily))
        if args.crypto_4h:
            inputs['coinbase_4h']=research_ledger.file_digest(args.crypto_4h)
        research_ledger.record('labspec-macd','MACD 底背离 · 确认、退出和量价对照',research_ledger.file_digest(__file__),
                               inputs,dict(daily=DAILY,four_hour=FOUR_HOUR,cost=COST,variants=[v.name for v in VARIANTS]),
                               dict(rows=results))
    print(json.dumps(results, allow_nan=False))


if __name__ == '__main__':
    main()

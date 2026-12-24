# free signals: https://194-242-56-10.sslip.io/m/gh
"""Compare confirmed MACD histogram divergences using the shared-cash paper engine.

Run from quant-dashboard: python3 docs/experiments/macd_divergences.py
Reads the existing daily cache. It creates no paper accounts and submits no orders.
"""
import datetime as dt
import json
import math
import sqlite3
import statistics
import sys
from collections import defaultdict
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
import market
import paper
from indicators import macd
from scorecards import daily_rows
from strategy import HORIZONS

PERIODS = [('2020–22', '2020-01-02', '2022-12-30'), ('2023–26', '2023-01-03', '2026-11-27')]
from divergence import divergence_events, WINDOW, SHAPES
CAPITAL = 10000


def signal_dates(bars, by_day):
    histogram = macd([b['close'] for b in bars])['hist']
    bottoms = divergence_events(bars, histogram, bullish=True)
    tops = divergence_events(bars, histogram, bullish=False)
    recent, breaks = {n: set() for n in SHAPES}, {n: {} for n in SHAPES}
    for count in SHAPES:
        last, watch = -WINDOW, None
        for i, (day, bar) in enumerate(zip(by_day, bars)):
            if i in bottoms[count]:
                last = i
            if i - last < WINDOW:
                recent[count].add(day)
            if i in tops[count] and tops[count][i] is not None:
                watch = (i, tops[count][i])
            if watch:
                confirmed, level = watch
                if i - confirmed >= WINDOW:
                    watch = None
                elif bar['close'] < level:
                    breaks[count][day] = by_day[confirmed]
                    watch = None
    return recent, breaks


def halve_positions(account, book, day, plan, ready):
    """Execute the half sale before new allocations, after priority full-exit checks."""
    p = account['params']
    fee, slip = p['fee_bps'] / 10000, p['slippage_bps'] / 10000
    usual_exits = {x['symbol'] for x in plan['exits']}
    for symbol, confirmation in ready.items():
        pos = account['positions'].get(symbol)
        if not pos or pos.get('reduced') or symbol in usual_exits or pos['entry_date'] > confirmation:
            continue
        bar = book.bar(symbol, day)
        if not bar or bar['volume'] <= 0 or bar['open'] <= pos['stop']:
            continue
        if pos['target'] is not None and bar['open'] >= pos['target']:
            continue
        if pos['held'] + 1 >= HORIZONS[paper.HORIZON]['hold']:
            continue
        # Cached OHLC uses one fixed price basis throughout this replay.
        if book.bar(symbol, pos['entry_date'])['open'] != pos['entry_open']:
            raise ValueError(f'{symbol}: entry price basis changed during replay')
        fill = max(1e-6, bar['open'] * (1 - slip))
        for key in ('qty', 'cost', 'risk'):
            pos[key] /= 2
        commission = pos['qty'] * fill * fee
        proceeds = pos['qty'] * fill - commission
        account['cash'] += proceeds
        account['totals']['fees'] += commission
        pnl = proceeds - pos['cost']
        account['trades'].append(dict(symbol=symbol, entry_date=pos['entry_date'], date=day, side='reduce',
                                      price=fill, pnl=pnl, r=pnl / pos['risk'], fee=commission))
        pos['reduced'] = True


def replay(pool, rule, histories, reference, days, signals, bottom=0, top=0, cost=1):
    p, _ = paper.setup(dict(paper.RISK_DEFAULTS, pool=pool, strategy=rule, capital=CAPITAL, risk_pct=.5,
                            fee_bps=10 * cost, slippage_bps=5 * cost))
    acc = dict(params=p, cash=CAPITAL, positions={}, trades=[], log=[], equity=[], status='active',
               totals=dict(fees=0.0, interest=0.0), benchmark=dict(base=reference[days[0]]['close']))
    book = paper.Book(acc, histories)
    book.spy = reference
    book.show_range = False
    acc['equity'].append(dict(date=days[0], equity=CAPITAL, gross=0))
    for prev, day in zip(days, days[1:]):
        plan = book.plan(prev)
        if bottom:
            plan['entries'] = [order for order in plan['entries'] if prev in signals[order['symbol']][0][bottom]]
        if top:
            ready = {s: signals[s][1][top][prev] for s in acc['positions'] if prev in signals[s][1][top]}
            halve_positions(acc, book, day, plan, ready)
        paper.step(acc, book, day, prev, plan)
    return acc


def trade_key(trade):
    return trade['symbol'], trade['entry_date']


def report(account, base=None):
    legs = defaultdict(list)
    for trade in account['trades']:
        if trade['side'] != 'buy':
            legs[trade_key(trade)].append(trade)
    closed = [rows for rows in legs.values() if rows[-1]['side'] == 'sell']
    pnl = [sum(r['pnl'] for r in rows) for rows in closed]
    # Every half-sale partitions the original fee-inclusive entry cost and stop risk in half.
    rs = [statistics.mean(r['r'] for r in rows) for rows in closed if all(r['r'] is not None for r in rows)]
    curve = account['equity']
    stats = paper.equity_metrics(curve, CAPITAL)
    partial_and_full_pnl = sum(r['pnl'] for rows in legs.values() for r in rows)
    unsettled_cost = sum(p['cost'] for p in account['positions'].values())
    final_mark = paper.mark_value(account) - account['cash']
    assert math.isclose(stats['equity'], CAPITAL + partial_and_full_pnl + final_mark - unsettled_cost, abs_tol=1e-6)
    years = (dt.date.fromisoformat(curve[-1]['date']) - dt.date.fromisoformat(curve[0]['date'])).days / 365.25
    result = dict(closed=len(closed), win_pct=100 * sum(x > 0 for x in pnl) / len(pnl) if pnl else None,
                  avg_r=statistics.mean(rs) if rs else None, cagr=100 * ((stats['equity'] / CAPITAL) ** (1 / years) - 1),
                  drawdown=stats['max_drawdown_pct'], exposure=100 * statistics.mean(p['gross']/p['equity'] for p in curve),
                  entry_days=len({rows[0]['entry_date'] for rows in closed}),
                  symbols=len({rows[0]['symbol'] for rows in closed}))
    if base is not None:
        nominal = {trade_key(x): x for x in base['trades'] if x['side'] == 'sell'}
        marked = {(s, p['entry_date']): p for s, p in base['positions'].items()}
        net_exit = 1 - base['params']['slippage_bps'] / 10000
        reductions = [x for x in account['trades'] if x['side'] == 'reduce']
        price_pairs = []
        for trade in reductions:
            k = trade_key(trade)
            if k in nominal and nominal[k]['date'] > trade['date']:
                price_pairs.append((trade['price'], nominal[k]['price'], nominal[k]['pnl'] > 0))
            elif k in marked:
                pos = marked[k]
                price_pairs.append((trade['price'], pos['last_close'] * net_exit, False))
        result.update(reduced=len(reductions), matched=len(price_pairs),
                      favorable=sum(x > y for x, y, _ in price_pairs),
                      adverse=sum(x < y for x, y, _ in price_pairs),
                      adverse_winners=sum(x < y and win for x, y, win in price_pairs))
    return result


def baseline_entry_quality(account, signals, days):
    """Measure the flag inside actual unfiltered fills, holding their sizing and exits fixed."""
    previous = dict(zip(days[1:], days))
    closed = [t for t in account['trades'] if t['side'] == 'sell']
    output = {}
    for n in SHAPES:
        groups = dict(flagged=[], other=[])
        for trade in closed:
            had_divergence = previous[trade['entry_date']] in signals[trade['symbol']][0][n]
            groups['flagged' if had_divergence else 'other'].append(trade)
        output[n] = {key: (len(rows), statistics.mean(t['r'] for t in rows) if rows else None)
                     for key, rows in groups.items()}
    return output


def main():
    symbols = sorted(set().union(*paper.POOLS.values(), {'SPY'}))
    uri = (ROOT / 'data/research.sqlite').as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True)) as db:
        histories = {s: market.unpack(db.execute('SELECT payload FROM cache WHERE key=?',
                                             (f'bars:{s}:1d:long',)).fetchone()[0])['bars'] for s in symbols}
    by_day = {s: daily_rows(bars, False) for s, bars in histories.items()}
    reference = by_day['SPY']
    for period, first, last in PERIODS:
        days = [d for d in reference if first <= d <= last]
        assert (days[0], days[-1]) == (first, last)
        assert all(all(d in table and table[d]['volume'] > 0 for d in days) for table in by_day.values())
    signals = {s: signal_dates(bars, list(by_day[s])) for s, bars in histories.items()}
    for pool, exits_rule in [('stock', 'trend_aligned'), ('etf', 'macd_zero')]:
        for period, first, last in PERIODS:
            days = [d for d in reference if first <= d <= last]
            for cost in (1, 2):
                def run(rule, **variant):
                    return replay(pool, rule, histories, reference, days, signals, cost=cost, **variant)
                entry_base = run('macd_zero')
                exit_base = entry_base if exits_rule == 'macd_zero' else run(exits_rule)
                print(pool, period, cost, 'entry_base', report(entry_base))
                if cost == 1:
                    print(pool, period, cost, 'matched_entries', baseline_entry_quality(entry_base, signals, days))
                for n in SHAPES:
                    print(pool, period, cost, f'bottom_{n}', report(run('macd_zero', bottom=n)))
                print(pool, period, cost, 'exit_base', report(exit_base))
                for n in SHAPES:
                    print(pool, period, cost, f'top_{n}', report(run(exits_rule, top=n), exit_base))


if __name__ == '__main__':
    main()

# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Read-only portfolio covariance and same-direction stress from previously closed sessions."""
import itertools
import math
import statistics
from contextlib import closing

import market
from scorecards import daily_rows

LOOKBACK = 90
MIN_RETURNS = 30
ADD_WEIGHT = .05


def covariance(columns):
    """Ledoit–Wolf shrinkage toward a scaled identity, using the population covariance."""
    n, p = len(columns[0]), len(columns)
    means = [statistics.mean(c) for c in columns]
    x = [[v - mu for v in c] for c,mu in zip(columns,means)]
    sample = [[math.fsum(a*b for a,b in zip(u,v))/n for v in x] for u in x]
    target = math.fsum(sample[i][i] for i in range(p))/p
    distance = math.fsum((sample[i][j] - (target if i==j else 0))**2 for i in range(p) for j in range(p))
    squared_norms = [math.fsum(v*v for v in row) for row in zip(*x)]
    noise = (math.fsum(v*v for v in squared_norms)/n - math.fsum(v*v for row in sample for v in row))/n
    shrink = min(1.0,max(0.0,noise/distance)) if distance else 1.0
    matrix = [[(1-shrink)*sample[i][j] + (shrink*target if i==j else 0) for j in range(p)] for i in range(p)]
    return sample, matrix, shrink


def aligned(tables, symbols, sessions):
    pairs = list(zip(sessions,sessions[1:]))
    rows = []
    for prev,day in pairs:
        marks = [(tables.get(s,{}).get(prev), tables.get(s,{}).get(day)) for s in symbols]
        if any(a is None or b is None or a['volume']<=0 or b['volume']<=0 or a['close']<=0 or b['close']<=0
               for a,b in marks):
            continue
        rows.append([b['close']/a['close']-1 for a,b in marks])
    return rows


def quadratic(weights, matrix):
    loads = [math.fsum(a*b for a,b in zip(row,weights)) for row in matrix]
    contributions = [a*b for a,b in zip(weights,loads)]
    return max(0.0,math.fsum(contributions)), contributions


def candidate_changes(tables, dates, weights, candidates, asof):
    changes = []
    for symbol in dict.fromkeys(candidates):
        cohort = list(dict.fromkeys([*weights,symbol]))
        together = aligned(tables,cohort,dates)
        if not tables.get(symbol,{}).get(asof,{}).get('volume',0) or len(together)<MIN_RETURNS:
            changes.append(dict(symbol=symbol, days=len(together), delta_daily_pct=None))
            continue
        _, sigma, _ = covariance(list(zip(*together)))
        base = [weights.get(s,0) for s in cohort]
        extra = [v + (ADD_WEIGHT if s==symbol else 0) for s,v in zip(cohort,base)]
        before = math.sqrt(quadratic(base,sigma)[0])
        after = math.sqrt(quadratic(extra,sigma)[0])
        changes.append(dict(symbol=symbol, days=len(together), delta_daily_pct=100*(after-before),
                            before_pct=100*before, after_pct=100*after))
    return changes


def report(tables, sessions, weights, candidates, asof):
    """Weights are gross market values relative to equity. A candidate adds a fixed 5 percentage points."""
    dates = [d for d in sessions if d <= asof][-(LOOKBACK+1):]
    meta = dict(asof=asof, lookback=LOOKBACK, min_returns=MIN_RETURNS, add_pct=100*ADD_WEIGHT)
    if not weights:
        return dict(meta, state='cash', candidates=candidate_changes(tables,dates,weights,candidates,asof))
    symbols = list(weights)
    missing = [s for s in symbols if not tables.get(s,{}).get(asof,{}).get('volume',0)]
    rows = aligned(tables,symbols,dates)
    if missing or len(rows)<MIN_RETURNS:
        return dict(meta, state='insufficient', days=len(rows), missing=missing)
    w = list(weights.values())
    sample, matrix, shrink = covariance(list(zip(*rows)))
    variance, components = quadratic(w,matrix)
    realized = sorted(math.fsum(a*b for a,b in zip(w,r)) for r in rows)
    tail = realized[:max(1,math.ceil(len(realized)*.05))]
    pairs = []
    for i,j in itertools.combinations(range(len(w)),2):
        denominator = math.sqrt(sample[i][i]*sample[j][j])
        if denominator:
            pairs.append(dict(a=symbols[i], b=symbols[j], r=max(-1,min(1,sample[i][j]/denominator))))
    positions = [dict(symbol=s, weight_pct=100*v, contribution_pct=100*c/variance if variance else None)
                 for s,v,c in zip(symbols,w,components)]
    return dict(meta, state='ready', days=len(rows), daily_pct=100*math.sqrt(variance), shrink=shrink,
                simultaneous_loss_pct=100*math.fsum(v*math.sqrt(sample[i][i]) for i,v in enumerate(w)),
                historical_tail_pct=100*statistics.mean(tail), positions=positions,
                pairs=sorted(pairs,key=lambda pair:-pair['r'])[:5],
                candidates=candidate_changes(tables,dates,weights,candidates,asof))


def paper_report(acc, equity, benchmark):
    """Use the cache only, with the public account's last processed date as the cutoff."""
    asof = acc['last_processed']
    weights = {s:p['qty']*p['last_close']/equity for s,p in acc['positions'].items() if p['qty']>0} if equity>0 else {}
    candidates = [p['symbol'] for p in (acc.get('pending') or {}).get('entries',[])[:8]]
    if not weights and not candidates:
        return report({},[],weights,[],asof)
    tickers = list(dict.fromkeys([benchmark,*weights,*candidates]))
    tables = {s:{} for s in tickers}
    keys = {f'bars:{s}:1d{suffix}':s for suffix in (':long','') for s in tickers}
    placeholders = ','.join('?' for _ in keys)
    with closing(market.db()) as db:
        rows = dict(db.execute(f'SELECT key,payload FROM cache WHERE key IN ({placeholders})',tuple(keys)))
    for key,s in keys.items():
        if key in rows:
            short = daily_rows(market.unpack(rows[key])['bars'],False)
            tables[s].update(short)
    return report(tables,sorted(tables[benchmark]),weights,candidates,asof)


def replay_report(item, bars):
    """Reconstruct marked holdings just before the replay's artificial end-of-test exits."""
    if not bars or item['benchmark'] not in bars:
        return
    tables = {s:daily_rows(b,item['crypto']) for s,b in bars.items()}
    days = sorted(tables[item['benchmark']])
    asof = item['end']
    for result in item['results'].values():
        held = {}
        for trade in result['trades']:
            symbol = trade['symbol']
            if trade['side']=='buy':
                held[symbol] = trade['qty']
            elif trade['reason']!='end':
                held.pop(symbol,None)
        equity = result['equity'][-1]['value']
        weights = {s:qty*tables[s][asof]['close']/equity for s,qty in held.items()} if equity>0 else {}
        result['risk_exposure'] = report(tables,days,weights,item['groups'],asof)

"""Fixed-cohort comparison of selection weights. Run with --record after reviewing the scope.

Predefined design: 20 US sessions per non-overlapping period, earliest 2022-01, a separate
segment beginning in 2025, equal-weight cohort and factor baselines, four single factors
and the three live score models. All candidates are ranked on the same complete-factor
universe and buy the top quarter next open, sell at the twentieth close. 15 bp each side,
30 bp cost sensitivity. Fixed current 60-name pool, price returns without dividends.
"""
import argparse
import collections
from contextlib import closing
from datetime import date
import json
import math
from pathlib import Path
import random
import sqlite3
import statistics
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'backend'))
import fundamentals
from factors import _splits
import market
import research_ledger
import selection
from scorecards import daily_rows

FIRST,SPLIT,LAST='2022-01-03','2025-01-02','2026-11-27'
HOLD=20
MIN_COUNT=12
MODELS=('universe_equal','factors_equal',*(f'factor_{key}' for key in selection.METRICS),
        *(f'model_{key}' for key in selection.MODELS))


def inputs():
    uri=(ROOT/'data/research.sqlite').as_uri()+'?mode=ro'
    with closing(sqlite3.connect(uri,uri=True)) as db:
        db.execute('BEGIN')
        def read(key):
            item=db.execute('SELECT payload FROM cache WHERE key=?',(key,)).fetchone()
            return market.unpack(item[0]) if item else None
        names=list(selection.STOCKS)
        histories={s:read(f'bars:{s}:1d:long') for s in ['SPY',*names]}
        reports={s:read(f'sec:company-facts:v1:{selection.CIKS[s]}') for s in names}
    return histories,reports


def ranking_row(symbol,bars,splits,facts,lookback):
    day=lookback[-1]
    current=bars.get(day)
    if not current or any(not bars.get(d,{}).get('volume') for d in lookback):
        raise ValueError('价格历史不齐')
    price=current['close']*math.prod(ratio for at,ratio in splits if at>day)
    liquidity=statistics.median(bars[d]['volume']*bars[d]['close'] for d in lookback[-20:])
    if price<selection.MIN_PRICE or liquidity<selection.MIN_DOLLARS:
        raise ValueError('流动性门槛')
    r=fundamentals.measure(facts,price,date.fromisoformat(day),[date.fromisoformat(d) for d,_ in splits])
    assert all(d<day for d in r['filed'].values() if d)
    r.update(symbol=symbol,sector=selection.STOCKS[symbol],relative_strength=100*(current['close']/bars[lookback[-21]]['close']-1))
    return r


def cohort(rows):
    eligible=[r for r in selection.score_rows(rows) if all(r['factors'].get(k) for k in selection.METRICS)]
    n=len(eligible)
    if n<MIN_COUNT:
        return {}
    count=n//4
    orders={'universe_equal':[r['symbol'] for r in eligible]}
    for model in MODELS[1:]:
        def score(r):
            factors=r['factors']
            if model=='factors_equal':
                return statistics.mean(x['score'] for x in factors.values())
            kind,key=model.split('_',1)
            return factors[key]['score'] if kind=='factor' else r['scores'][key]
        orders[model]=[r['symbol'] for r in sorted(eligible,key=lambda r:(-score(r),r['symbol']))[:count]]
    return orders


def evaluate(histories,reports):
    dates=sorted(daily_rows(histories['SPY']['bars'],False))
    bars={s:daily_rows(p['bars'],False) for s,p in histories.items() if p and s in selection.STOCKS and reports[s]}
    split_dates={s:[(selection.session(t),ratio) for t,ratio in _splits(histories[s])] for s in bars}
    indices=[i for i,d in enumerate(dates) if i>=64 and FIRST<=d and i+HOLD<len(dates) and dates[i+HOLD]<=LAST]
    opportunities=[]
    skips=collections.Counter()
    exclusions=collections.Counter()
    for i in indices[::HOLD]:
        day, entry, leave=dates[i], dates[i+1], dates[i+HOLD]
        rows=[]
        for s,table in bars.items():
            try:
                rows.append(ranking_row(s,table,split_dates[s],reports[s]['facts'],dates[i-64:i+1]))
            except ValueError as exc:
                exclusions[str(exc)]+=1
        orders=cohort(rows)
        if not orders:
            skips['incomplete_factors']+=1
            continue
        universe=orders['universe_equal']
        if any(not bars[s].get(entry,{}).get('volume') or not bars[s].get(leave,{}).get('volume') for s in universe):
            skips['incomplete_outcomes']+=1
            continue
        gross={s:bars[s][leave]['close']/bars[s][entry]['open'] for s in universe}
        opportunities.append(dict(signal=day,entry=entry,exit=leave,eligible=len(universe),
                               holdout=day>=SPLIT,gross={key:statistics.mean(gross[s] for s in selected)
                                                        for key,selected in orders.items()}))
    return opportunities,dict(skips),dict(exclusions),list(bars)


def relative_interval(values):
    if len(values)<12:
        return None
    rng=random.Random(11230)
    n=len(values)
    pairs=[values[i]+values[(i+1)%n] for i in range(n)]
    estimates=sorted((sum(rng.choices(pairs,k=n//2))+(rng.choice(values) if n%2 else 0))*1e4/n
                     for _ in range(2000))
    return [estimates[50],estimates[1949]]


def summarize(opportunities):
    output=[]
    for label,windows in [('full',opportunities),('earlier',[w for w in opportunities if not w['holdout']]),
                          ('later',[w for w in opportunities if w['holdout']])]:
        if not windows:
            continue
        for bps in (15,30):
            cost=(1-bps/10000)/(1+bps/10000)
            for key in MODELS:
                rs=[w['gross'][key]*cost for w in windows]
                versus=[r-w['gross']['universe_equal']*cost for r,w in zip(rs,windows)]
                vs_factors=[r-w['gross']['factors_equal']*cost for r,w in zip(rs,windows)]
                output.append(dict(period=label,model=key,windows=len(rs),bps=bps,
                                   first=windows[0]['signal'],last=windows[-1]['exit'],
                                   median_eligible=statistics.median(w['eligible'] for w in windows),
                                   cumulative_pct=100*(math.prod(rs)-1),
                                   excess_bps=1e4*statistics.mean(versus),excess_interval=relative_interval(versus),
                                   versus_equal_factors_bps=1e4*statistics.mean(vs_factors)))
    return output


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--record',action='store_true')
    args=cli.parse_args()
    histories,reports=inputs()
    opportunities,skipped,exclusions,symbols=evaluate(histories,reports)
    if not opportunities:
        raise ValueError('没有可用的同口径研究样本')
    result=dict(rows=summarize(opportunities),skipped=skipped,exclusions=exclusions,symbols=len(symbols),
                earliest=opportunities[0]['signal'],latest=opportunities[-1]['exit'])
    if args.record:
        hashes={k:research_ledger.digest(v) for k,v in [('yahoo_daily',histories),('sec_company_facts',reports)]}
        method=research_ledger.digest([research_ledger.file_digest(__file__),research_ledger.file_digest(selection.__file__),
                                      research_ledger.file_digest(fundamentals.__file__)])
        research_ledger.record('selection-weights','基本面选股 · 三套权重与基准对照',method,hashes,
                               dict(first=FIRST,split=SPLIT,last=LAST,hold_sessions=HOLD,models=selection.MODELS,
                                    fee_bps=[15,30],min_eligible=MIN_COUNT),result)
    print(json.dumps(result,allow_nan=False))


if __name__=='__main__':
    main()

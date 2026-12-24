# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Frozen BTC 15m opening-range strategy. Run with --record to archive the result.

On US session days, 07:30 and 08:30 Chicago time each start a separate one-hour window.
Use the first confirmed 15m breakout of the prior hour plus 5 bp, entered at the next open.
Stop at the broken boundary, cap target at 25 bp, time exit after 45 minutes. Five-minute
bars use stop before target. Cash and hypothetical shorts are reported separately.
The two historical years were studied for prices before this run; neither is prospective.
"""
import argparse
import datetime as dt
import json
import statistics
from pathlib import Path

import crypto_15m_sessions as sessions
import execution_costs
import research_ledger
from strategy_evidence import block_interval

CAPITAL = 10000
RISK = .005
CAP = .25
COSTS = (0, 5, 10, 20, 65)  # all-in per-side basis points
EARLY = dt.date(2024,12,1)
SPLIT = dt.date(2025,12,1)
END = dt.date(2026,11,30)
WINDOWS = {'07:30':7, '08:30':8}


def trade_at(anchor, five, fifteen):
    observed = sessions.evaluate(anchor, five, fifteen)
    if observed is None:
        return None
    direction = observed.direction
    if not direction:
        return dict(direction=0)
    entry_time = anchor + (observed.delay+15)*60
    entry = five[entry_time][0]
    box = [fifteen[anchor-900*i] for i in range(1,5)]
    stop = max(b[1] for b in box) if direction==1 else min(b[2] for b in box)
    trade = dict(direction=direction, entry=entry, stop=stop)
    if direction*(entry-stop)<=0:
        return dict(trade, reason='entry_through_stop')
    target = entry*(1+direction*.0025)
    path = [five[entry_time+i*300] for i in range(9)]
    for opening,high,low,_,_ in path:
        if direction*(opening-stop)<=0:
            return dict(trade, exit=opening, reason='gap_stop')
        if direction*(opening-target)>=0:
            return dict(trade, exit=target, reason='gap_target')
        if direction*((low if direction==1 else high)-stop)<=0:
            return dict(trade, exit=stop, reason='stop')
        if direction*((high if direction==1 else low)-target)>=0:
            return dict(trade, exit=target, reason='target')
    return dict(trade, exit=path[-1][3], reason='time')


def score(opportunities, direction, entry_bps, exit_bps):
    a,b = entry_bps/10000,exit_bps/10000
    equity = peak = CAPITAL
    returns, trades = [], []
    signals = rejected = 0
    dd = 0.0
    for day,event in opportunities:
        realized = 0.0
        if event['direction']==direction:
            signals+=1
            if 'exit' not in event:
                rejected+=1
            else:
                entry,stop,exit_ = (event[x] for x in ('entry','stop','exit'))
                intended_risk = abs(entry-stop)+a*entry+b*stop
                qty = min(equity*RISK/intended_risk, equity*CAP/(entry*(1+a)))
                per_unit = direction*(exit_-entry)-a*entry-b*exit_
                trades.append(dict(day=day, net_bps=per_unit/entry*1e4, r=per_unit/intended_risk,
                                   reason=event['reason']))
                realized = qty*per_unit
        returns.append(realized/equity)
        equity+=realized
        peak=max(peak,equity)
        dd=max(dd,1-equity/peak)
    interval,_ = block_interval(returns)
    return dict(sessions=len(opportunities),signals=signals,rejected=rejected,closed=len(trades),
                win_pct=100*sum(r['r']>0 for r in trades)/len(trades) if trades else None,
                net_bps=statistics.mean(t['net_bps'] for t in trades) if trades else None,
                avg_r=statistics.mean(t['r'] for t in trades) if trades else None,
                net_pct=100*(equity/CAPITAL-1),drawdown_pct=100*dd,daily_bps_interval=interval)


def matched_days(five, dates):
    fifteen=sessions.quarter_hours(five)
    output={w:[] for w in WINDOWS}
    for day in dates:
        events = {w:trade_at(sessions.stamp(day,h,30,sessions.CT),five,fifteen) for w,h in WINDOWS.items()}
        if any(e is None for e in events.values()):
            continue
        for w,e in events.items():
            output[w].append((day.isoformat(),e))
    return output


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--record',action='store_true')
    args=cli.parse_args()
    path=sessions.ROOT/'data/coinbase-5m/BTC-USD.json.gz'
    five=sessions.load(path,300)
    us_days=sessions.us_session_dates()
    periods={'full':(EARLY,END),'earlier':(EARLY,SPLIT),'later':(SPLIT,END)}
    calendar=sorted(d.isoformat() for d in us_days if EARLY<=d<END)
    observed=execution_costs.history('BTC-USD',1000,10)
    adjusted={(r['window'],r['side']):r for r in observed['rows'] if r['complete']>=30 and r['dates']>=5}
    rows=[]
    for period,(first,last) in periods.items():
        dates=[d for d in sessions.dates(first,last) if d in us_days]
        cohorts=matched_days(five,dates)
        for window, opportunities in cohorts.items():
            for direction in (1,-1):
                side='long' if direction==1 else 'hypothetical_short'
                costs=[(str(k),k,k) for k in COSTS]
                buy,sell=(adjusted.get((window,s)) for s in ('buy','sell'))
                if buy and sell:
                    x,y=(buy,sell) if direction==1 else (sell,buy)
                    for field in ('total_bps','p90_bps'):
                        costs.append(('quote_'+field,max(0,x[field]),max(0,y[field])))
                for scenario,a,b in costs:
                    rows.append(dict(period=period,window=window,side=side,cost=scenario,entry_bps=a,exit_bps=b,
                                     scheduled=len(dates),**score(opportunities,direction,a,b)))
    quote_ready=any(all((w,s) in adjusted for s in ('buy','sell')) for w in WINDOWS)
    result=dict(rows=rows,first=EARLY.isoformat(),last=(END-dt.timedelta(days=1)).isoformat(),
                quote_ready=quote_ready,quote_samples=observed['rows'])
    if args.record:
        inputs=dict(coinbase_5m=research_ledger.file_digest(path),nyse_sessions=research_ledger.digest(calendar))
        if quote_ready:
            inputs['cost_observations']=research_ledger.digest(observed)
        method=research_ledger.digest([research_ledger.file_digest(__file__),research_ledger.file_digest(sessions.__file__)])
        research_ledger.record('btc-open-replay','BTC 15 分钟开盘突破 · 扣费回放',method,
                               inputs,dict(windows=list(WINDOWS),target_bps=25,buffer_bps=5,timeout_minutes=45,
                                           cost_bps=COSTS,risk=RISK,cap=CAP),result)
    print(json.dumps(result,allow_nan=False))


if __name__=='__main__':
    main()

# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Causal daily score replay for fixed stock and ETF cohorts."""
import gzip
import hashlib
import json
import statistics
import threading
import time
import uuid
from contextlib import closing

import market
import portfolio
import scorecards
from control_pool import POOLS, VERSION as POOL_VERSION
from strategy import executable, HORIZONS, RANKING_STRATEGIES as STRATEGIES, VERSION as RULE_VERSION, score_factors, signals

LOCK = threading.Lock()
JOB = None
HORIZON = 'medium'
PORTFOLIO_PARAMS = dict(
    capital=10000, fee_bps=10, slippage_bps=5, risk_pct=.5, position_cap=25,
    group_cap=50, top_k=5, rebalance=5, replacements=1, min_score=50,
)


def aggregate(rows):
    """Keep date counts separate from the count of overlapping score observations."""
    interval_end = ''
    independent = 0
    for row in rows:
        if row['entry'] > interval_end:
            independent += 1
            interval_end=row['exit']
    def mean(field):
        values=[r[field] for r in rows if r[field] is not None]
        return statistics.mean(values) if values else None
    return dict(dates=len(rows), observations=sum(r['n'] for r in rows),
                rank_dates=sum(r['rank_ic'] is not None for r in rows),
                non_overlapping=independent, rank_ic=mean('rank_ic'),
                spread=mean('spread'), excess=mean('excess'))


def indices_by_date(bars, strategy):
    daily=scorecards.daily_rows(bars,False)
    sig,features=signals(list(daily.values()),HORIZON,strategy)
    items=list(daily.values())
    answers={}
    for index,day in enumerate(daily):
        factors=score_factors(items,features,sig,HORIZON,index)
        if factors and executable(daily[day]):
            answers[day]=sum(factor['points'] for factor in factors)
    return answers


def ranking_results(groups, reference, histories):
    dates=sorted(reference)
    # Measure the split on post-warm-up scoring dates. Use a common split for both pools and all rules.
    start=HORIZONS[HORIZON]['slow']+5
    usable=len(dates)-start-1
    if usable<80:
        raise ValueError('基准日线预热后至少需要 80 个交易日')
    cutoff=dates[start+int(usable*.7)]
    date_bars={s:scorecards.daily_rows(h,False) for s,h in histories.items()}
    data={}
    for group,members in groups.items():
        data[group]={}
        for strategy in (s['id'] for s in STRATEGIES):
            scored={s:indices_by_date(histories[s],strategy) for s in members if s in histories}
            summaries=[]
            for width in scorecards.WINDOWS:
                observations=[]
                for index in range(start,len(dates)-width):
                    day=dates[index]
                    entry,exit=dates[index+1],dates[index+width]
                    if not executable(reference[entry]) or not executable(reference[exit]):
                        continue
                    picked=[dict(symbol=s,score=d[day]) for s,d in scored.items() if day in d]
                    if len(picked)<scorecards.MIN_COUNT or len(picked)<len(members)*scorecards.MIN_COVERAGE:
                        continue
                    returns={}
                    for row in picked:
                        s=row['symbol']
                        bars=date_bars[s]
                        if all(executable(bars.get(d)) for d in dates[index+1:index+width+1]):
                            returns[s]=100*(bars[exit]['close']/bars[entry]['open']-1)
                    if len(returns)<max(scorecards.MIN_COUNT,len(members)*scorecards.MIN_COVERAGE):
                        continue
                    result=scorecards.metrics(picked,dict(entry=entry,exit=exit,returns=returns,
                                  benchmark=100*(reference[exit]['close']/reference[entry]['open']-1)))
                    observations.append(dict(result,day=day))
                # Purge development labels overlapping the common untouched validation block.
                dev=[r for r in observations if r['day']<cutoff and r['exit']<cutoff]
                val=[r for r in observations if r['day']>=cutoff]
                summaries.append(dict(window=width,development=aggregate(dev),holdout=aggregate(val),
                                      purged=len(observations)-len(dev)-len(val)))
            data[group][strategy]=summaries
    return cutoff,data


def validation_portfolios(groups, histories, reference, cutoff):
    result={}
    for group,members in groups.items():
        result[group]={}
        for spec in STRATEGIES:
            strategy=spec['id']
            bars={s:histories[s] for s in members if s in histories}
            params=dict(PORTFOLIO_PARAMS,horizon=HORIZON,strategy=strategy,start=cutoff,end='')
            try:
                if len(bars)<len(members)*scorecards.MIN_COVERAGE:
                    raise ValueError('固定池历史覆盖不足 80%')
                tables,days,previous=portfolio.prepare(bars,reference,False,params)
                result[group][strategy]=dict(
                    sessions=len(days),start=days[0],end=days[-1],
                    topk=portfolio.simulate(tables,days,previous,members,params,False)['metrics'],
                    low_turnover=portfolio.simulate(tables,days,previous,members,params,True)['metrics'],
                )
            except ValueError as exc:
                result[group][strategy]={'error':str(exc)}
    return result


def status():
    with LOCK:
        return dict(JOB) if JOB else None


def launch():
    global JOB
    with LOCK:
        if JOB and JOB['state']=='running':
            raise ValueError('历史回放正在运行')
        JOB=dict(id=uuid.uuid4().hex[:12],state='running',done=0,total=sum(map(len,POOLS.values())),
                 current=None,error=None)
        receipt=dict(JOB)
    threading.Thread(target=run,args=(receipt['id'],),daemon=True).start()
    return receipt


def run(ident):
    try:
        ref=market.history('SPY','1d')
        bars={'SPY':ref['bars']}
        metadata={'SPY':{k:ref.get(k) for k in ('source','fetched_at','error','adjustment')}}
        issues={}
        limited=False
        for symbol in (s for pool in POOLS.values() for s in pool):
            with LOCK:
                JOB['current']=symbol
            if symbol not in bars:
                try:
                    h=market.history(symbol,'1d')
                    if h.get('error'):
                        issues[symbol]=h['error']
                        limited='HTTP 429' in h['error']
                    # A cached history can still support the older, aligned portion of the replay.
                    bars[symbol]=h['bars']
                    metadata[symbol]={k:h.get(k) for k in ('source','fetched_at','error','adjustment')}
                except (ValueError,OSError) as exc:
                    issues[symbol]=str(exc)
                    limited='HTTP 429' in str(exc)
            with LOCK:
                JOB['done']+=1
            if limited:
                raise ValueError('行情源限流，已保留取得的历史；稍后重跑继续使用缓存')
        with LOCK:
            JOB['current']='计算三套规则'
        reference=scorecards.daily_rows(bars['SPY'],False)
        cutoff,results=ranking_results(POOLS,reference,bars)
        summary=dict(id=ident,created=time.time(),version='replay-v1',pool_version=POOL_VERSION,
                     rule_version=RULE_VERSION,first=min(reference),last=max(reference),cutoff=cutoff,
                     groups=POOLS,coverage={g:sum(s in bars for s in pool) for g,pool in POOLS.items()},
                     issues=issues,results=results,portfolio_params=PORTFOLIO_PARAMS,
                     portfolios=validation_portfolios(POOLS,bars,bars['SPY'],cutoff))
        data=json.dumps(dict(bars=bars,metadata=metadata),sort_keys=True,allow_nan=False).encode()
        summary['snapshot_hash']=hashlib.sha256(data).hexdigest()
        with closing(market.db()) as db, db:
            db.execute('INSERT INTO replay_runs VALUES(?,?,?,?)',
                       (ident,summary['created'],json.dumps(summary,allow_nan=False),gzip.compress(data)))
        with LOCK:
            JOB.update(state='complete',current=None,result_id=ident)
    except Exception as exc:
        with LOCK:
            JOB.update(state='error',current=None,error=str(exc))


def get_report(ident=None):
    with closing(market.db()) as db:
        if ident:
            row=db.execute('SELECT payload FROM replay_runs WHERE id=?',(ident,)).fetchone()
        else:
            row=db.execute('SELECT payload FROM replay_runs ORDER BY created DESC LIMIT 1').fetchone()
        reports=db.execute('SELECT id,created FROM replay_runs ORDER BY created DESC LIMIT 20').fetchall()
    return dict(report=json.loads(row[0]) if row else None,job=status(),
                runs=[dict(id=key,created=timestamp) for key,timestamp in reports])

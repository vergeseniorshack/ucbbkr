# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Immutable scan snapshots and forward scoring using completed daily bars."""
import datetime as dt
import json
import math
import threading
import time
from contextlib import closing
from statistics import mean

import market
from market_context import NY, session
from strategy import VERSION, executable

WINDOWS = (5, 10, 20)
NET_COST_FACTOR = (1-.0005)*(1-.001) / ((1+.0005)*(1+.001))
MIN_COUNT = 10
MIN_COVERAGE = .8
_eval_lock = threading.Lock()
_evaluation = None

def daily_rows(bars, crypto):
    if crypto:
        return {dt.datetime.fromtimestamp(b['time'], dt.timezone.utc).date().isoformat(): b for b in bars}
    return {session(b['time']): b for b in bars}

def benchmark(group):
    return 'BTC-USD' if group == 'crypto' else 'SPY'

def read_reference(group):
    try:
        history = market.history(benchmark(group), '1d')
    except ValueError as exc:
        return {}, str(exc)
    if history['stale'] or history.get('quality')=='待核验':
        return {}, history['error'] or '基准日线过期'
    return daily_rows(history['bars'], group=='crypto'), None

def save_scan(job, rows, reference, reference_error, directory):
    """Store scores as published. A daily row must align with the reference session."""
    horizon, strategy = job['horizon'], job['strategy']
    crypto = job['group']=='crypto'
    capture_time = time.time()
    is_daily = job['interval']=='1d'
    last_date = max(reference, default=None)
    expected_dates = sorted(reference)[-21:]
    coverage = dict(ready=0, pending=0, stale=0, error=0, insufficient=0, gap=0, unaligned=0)
    entries = []
    blocked = market.conflicts(last_date) if last_date and is_daily and not crypto else set()
    for symbol in job['scope_symbols']:
        row = rows.get(symbol,{})
        if symbol in blocked:
            row = dict(row,error='双源价格冲突，暂时隔离',quality='双源冲突')
        p = row.get('plans',{}).get(horizon,{}).get(strategy)
        gaps = []
        if row.get('error'):
            state = 'error'
        elif not p:
            state = 'pending'
        elif p['score'] is None:
            state = 'insufficient'
        elif market.stale_bar(row['bar_end'],job['interval'],crypto,row['fetched_at'],now=capture_time):
            state = 'stale'
        elif is_daily and last_date and max(row.get('daily_closes',{}),default=None)!=last_date:
            state = 'unaligned'
        else:
            closes = row.get('daily_closes',{})
            if is_daily and last_date and closes:
                gaps = [d for d in expected_dates if d>=min(closes) and d not in closes]
            state = 'gap' if gaps else 'ready'
        coverage[state] += 1
        timing = {key:row.get(key) for key in ('asof','bar_end','fetched_at','source','quality')}
        entries.append(dict(symbol=symbol, state=state, gaps=gaps, **timing,
                            score=p['score'] if state=='ready' else None, error=row.get('error'),
                            eligible=p.get('eligible') if state=='ready' else None,
                            macd_bottom=row.get('macd_bottom') if state=='ready' else None))
    total = len(entries)
    ready = coverage['ready']
    blockers = []
    if ready < MIN_COUNT or ready < total*MIN_COVERAGE:
        blockers.append('覆盖不足（需至少 10 个有效标的且覆盖 80%）')
    if directory.get('fallback') or directory.get('error'):
        blockers.append('证券目录更新异常')
    if job['state']!='complete':
        blockers.append('扫描未完成')
    if not is_daily:
        blockers.append('小时级榜单已归档，前瞻评估使用日线榜单')
    elif not last_date:
        blockers.append(reference_error or '基准日线不可用')
    elif directory.get('scheduled_session') and last_date!=directory['scheduled_session']:
        blockers.append('基准收盘日期未对齐')
    elif market.stale_bar(market.bar_end(reference[last_date]['time'],'1d',crypto),'1d',crypto,capture_time):
        blockers.append('保存时基准交易日已过期')
    item = {k:job[k] for k in ('id','group','horizon','strategy','interval','state','scope','started')}
    item.update(created=capture_time, version=VERSION, reference=benchmark(job['group']), date=last_date,
                total=total, ready=ready, coverage=coverage, blockers=blockers,
                directory=directory, entries=entries)
    with closing(market.db()) as db, db:
        db.execute('INSERT INTO scorecards VALUES(?,?,?)',
                   (job['id'],capture_time,json.dumps(item,allow_nan=False)))
    return job['id']

def list_cards():
    with closing(market.db()) as db:
        rows = db.execute('SELECT payload FROM scorecards ORDER BY created DESC LIMIT 120')
        return [{k:v for k,v in json.loads(row[0]).items() if k!='entries'} for row in rows]

def get_card(ident):
    with closing(market.db()) as db:
        row = db.execute('SELECT payload FROM scorecards WHERE id=?',(ident,)).fetchone()
    if not row:
        raise ValueError('榜单记录不存在')
    return json.loads(row[0])

def rank(values):
    ordered = sorted(range(len(values)),key=values.__getitem__)
    output = [0.0]*len(values)
    index = 0
    while index<len(ordered):
        end=index+1
        while end<len(ordered) and values[ordered[index]]==values[ordered[end]]:
            end+=1
        for position in ordered[index:end]:
            output[position]=(index+end-1)/2
        index=end
    return output

def rank_ic(scores, returns):
    x,y=rank(scores),rank(returns)
    center=(len(x)-1)/2
    xx=sum((a-center)**2 for a in x)
    yy=sum((b-center)**2 for b in y)
    if not xx or not yy:
        return None
    return sum((a-center)*(b-center) for a,b in zip(x,y))/math.sqrt(xx*yy)

def outcome_windows(card, reference):
    crypto=card['group']=='crypto'
    timezone=dt.timezone.utc if crypto else NY
    dates=sorted(reference)
    if card['date'] not in reference:
        return {}
    # Start at a regular-session open strictly after this snapshot was published.
    for i,day in enumerate(dates):
        stamp=dt.datetime.fromisoformat(day).replace(tzinfo=timezone)
        if not crypto:
            stamp=stamp.replace(hour=9,minute=30)
        if day>card['date'] and stamp.timestamp()>card['created']:
            return {n:(day,dates[i+n-1]) for n in WINDOWS if i+n<=len(dates)}
    return {}

def saved_outcomes(ident):
    with closing(market.db()) as db:
        return {row[0]:json.loads(row[1]) for row in
                db.execute('SELECT horizon,payload FROM scorecard_outcomes WHERE id=?',(ident,))}

def metrics(scored, outcome):
    values=[(row['score'],outcome['returns'][row['symbol']]) for row in scored
            if row['symbol'] in outcome['returns']]
    count=len(values)
    result=dict(n=count,entry=outcome['entry'],exit=outcome['exit'],benchmark=outcome['benchmark'],
                rank_ic=None,top=None,bottom=None,spread=None,excess=None)
    if count<MIN_COUNT or count<len(scored)*MIN_COVERAGE:
        result['status']='收益样本不足'
        return result
    scores, returns = zip(*values)
    result['rank_ic']=rank_ic(scores,returns)
    ordering=sorted(scores)
    count_q=max(1,count//4)
    low,high=ordering[count_q-1],ordering[-count_q]
    if low>=high:
        result['status']='分数并列，无法区分高低组'
        return result
    lower=[r for score,r in values if score<=low]
    upper=[r for score,r in values if score>=high]
    top=sum(upper)/len(upper)
    bottom=sum(lower)/len(lower)
    result.update(status='已评估',top=top,bottom=bottom,spread=top-bottom,excess=top-outcome['benchmark'],
                  top_n=len(upper),bottom_n=len(lower))
    return result

def cohort_comparison(group, strategy):
    """First frozen fixed-pool snapshot per signal date. Pair cohorts within the same entry day."""
    if group not in ('stock', 'etf'):
        raise ValueError('仅比较固定股票和 ETF 池')
    samples = {(n,kind):{} for n in WINDOWS for kind in ('score','ordinary','triple')}
    with closing(market.db()) as db:
        rows = db.execute("SELECT id,payload FROM scorecards WHERE json_extract(payload,'$.scope')='fixed' "
                          "AND json_extract(payload,'$.group')=? AND json_extract(payload,'$.strategy')=? "
                          "ORDER BY created,id", (group,strategy))
        seen = set()
        for ident, raw in rows:
            card = json.loads(raw)
            if card['blockers'] or card['date'] in seen:
                continue
            seen.add(card['date'])
            ranked = [r for r in card['entries'] if r['state']=='ready']
            if len(ranked)<MIN_COUNT:
                continue
            scores = sorted(r['score'] for r in ranked)
            q = max(1,len(scores)//4)
            low, high = scores[q-1], scores[-q]
            cohorts = {}
            if low<high:
                cohorts['score'] = ([r for r in ranked if r['score']>=high], [r for r in ranked if r['score']<=low])
            signals = [r for r in ranked if r.get('eligible') and r.get('macd_bottom') is not None]
            controls = [r for r in signals if not any(r['macd_bottom'].values())]
            for key, count in (('ordinary','2'),('triple','3')):
                tagged = [r for r in signals if r['macd_bottom'][count] and (count=='3' or not r['macd_bottom']['3'])]
                cohorts[key] = tagged, controls
            for n, payload in db.execute('SELECT horizon,payload FROM scorecard_outcomes WHERE id=?',(ident,)):
                out = json.loads(payload)
                # A snapshot collected late can share an execution date with a later signal date.
                for kind, pair in cohorts.items():
                    by_day = samples[n,kind]
                    if not all(pair) or out['entry'] in by_day:
                        continue
                    legs = []
                    for cohort in pair:
                        net = [100*((1+out['returns'][r['symbol']]/100)*NET_COST_FACTOR-1)
                               for r in cohort if r['symbol'] in out['returns']]
                        if len(net)<MIN_COVERAGE*len(cohort):
                            break
                        legs.append((mean(net), len(net)))
                    if len(legs)==2:
                        by_day[out['entry']] = legs
    return [dict(horizon=n, kind=kind, dates=len(days),
                 n=sum(v[0][1] for v in days.values()), control_n=sum(v[1][1] for v in days.values()),
                 net=mean(v[0][0] for v in days.values()) if days else None,
                 control=mean(v[1][0] for v in days.values()) if days else None)
            for (n,kind),days in samples.items()]


def detail(ident):
    card=get_card(ident)
    outcomes=saved_outcomes(ident)
    scored=[row for row in card['entries'] if row['state']=='ready']
    card['results']=[dict(horizon=n,**metrics(scored,outcomes[n])) if n in outcomes else
                     dict(horizon=n,n=0,status='等待收益' if not card['blockers'] else '未达到评估门槛')
                     for n in WINDOWS]
    with _eval_lock:
        card['evaluation'] = dict(_evaluation) if _evaluation and _evaluation['id']==ident else None
    return card

def is_evaluating():
    with _eval_lock:
        return bool(_evaluation and _evaluation['state']=='running')


def launch_evaluation(ident):
    global _evaluation
    card=get_card(ident)
    if card['blockers']:
        raise ValueError('该榜单未达到评估门槛')
    with _eval_lock:
        if _evaluation and _evaluation['state']=='running':
            raise ValueError('已有成绩单正在评估')
        _evaluation=dict(id=ident,state='running',done=0,total=card['ready'],message='')
        info=dict(_evaluation)
    threading.Thread(target=run_evaluation,args=(card,),daemon=True).start()
    return info

def run_evaluation(card):
    state,message='complete','可用收益已保存'
    try:
        reference,error=read_reference(card['group'])
        if error:
            state,message='error',error
            return
        existing=saved_outcomes(card['id'])
        if card['date'] not in reference:
            state,message='error','基准历史已不覆盖榜单日期，无法按原窗口评估'
            return
        windows=outcome_windows(card,reference)
        if not windows:
            state,message='waiting','榜单发布后尚未积累 5 个完整交易日'
            return
        outcomes={}
        reference_dates=sorted(reference)
        for n,(entry,exit) in windows.items():
            days=[day for day in reference_dates if entry<=day<=exit]
            if not all(executable(reference[d]) for d in days):
                continue
            old=existing.get(n)
            if old and (old['entry'],old['exit'],old.get('sessions',days))!=(entry,exit,days):
                state,message='error','基准交易日窗口已修订，保留原评估'
                continue
            outcomes[n]=old or dict(entry=entry,exit=exit,sessions=days,
                                   benchmark=100*(reference[exit]['close']/reference[entry]['open']-1),
                                   returns={}, first_evaluated_at=time.time())
        for row in card['entries']:
            if row['state']!='ready':
                continue
            symbol=row['symbol']
            if any(symbol not in result['returns'] for result in outcomes.values()):
                try:
                    history=market.history(symbol,'1d')
                    if history.get('error') and 'HTTP 429' in history['error']:
                        state,message='rate_limited','行情源限流，可稍后继续'
                        break
                    bars=daily_rows(history['bars'],card['group']=='crypto')
                    for result in outcomes.values():
                        begin,finish=result['entry'],result['exit']
                        if symbol not in result['returns'] and all(executable(bars.get(day)) for day in result.get('sessions',(begin,finish))):
                            result['returns'][symbol]=100*(bars[finish]['close']/bars[begin]['open']-1)
                except ValueError as exc:
                    if 'HTTP 429' in str(exc):
                        state,message='rate_limited','行情源限流，可稍后继续'
                        break
            with _eval_lock:
                _evaluation['done']+=1
        with closing(market.db()) as db, db:
            db.executemany('INSERT OR REPLACE INTO scorecard_outcomes VALUES(?,?,?)',
                           [(card['id'],n,json.dumps(result,allow_nan=False)) for n,result in outcomes.items()])
    except Exception as exc:
        state,message='error',str(exc)
    finally:
        with _eval_lock:
            _evaluation.update(state=state,message=message)

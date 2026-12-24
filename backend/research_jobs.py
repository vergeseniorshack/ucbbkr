# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Run one close-of-session research queue while Vernier is awake."""
import datetime as dt
import json
import time
from contextlib import closing

import market
import paper
import replay
import scorecards
import screening
import selection
from strategy import RANKING_STRATEGIES
from control_pool import POOLS, VERSION as POOL_VERSION
from us_sessions import CALENDAR_SOURCE, NY, due_session

SCOPES = (('fixed-stock','stock',False), ('fixed-etf','etf',False), ('hot','stock',True))
ROTATION = (('rotation-stock','stock',False), ('rotation-etf','etf',False))
CRYPTO = (('crypto30','crypto',False),)
ROTATION_SIZE = {'stock': 60, 'etf': 30}
RETRY_SECONDS = 600
MAX_ATTEMPTS = 3


def read_tasks(day):
    if not day:
        return {}
    with closing(market.db()) as db:
        return {scope:json.loads(raw) for scope,raw in db.execute(
            'SELECT scope,payload FROM research_tasks WHERE day=?',(day,)
        )}


def write_task(day, scope, task):
    with closing(market.db()) as db, db:
        db.execute('INSERT OR REPLACE INTO research_tasks VALUES(?,?,?,?)',
                   (day,scope,time.time(),json.dumps(task)))


def recent_cycle():
    with closing(market.db()) as db:
        row=db.execute("SELECT max(day) FROM research_tasks WHERE scope IN ('fixed-stock','fixed-etf','hot')").fetchone()
    return row[0] if row else None


def price_failures(task):
    return {s:why for s,why in (task.get('failed') or {}).items() if why!='insufficient'}


def samples_only(task):
    return bool(task.get('failed')) and not price_failures(task) and task.get('state')!='queued'


def exhausted(task):
    return task.get('state')=='retry' and not samples_only(task) and task.get('attempts',0)>=MAX_ATTEMPTS

def recoverable(day, task, symbols):
    """One extra pass per newly verified reading, even after the normal retry budget."""
    used = task.get('verified', {})
    return {s:q['verified_at'] for s,q in market.verified_quotes(day,symbols).items()
            if q['verified_at']>used.get(s,0)}

def quality_report(day):
    """One row per US closing date. Pool totals count overlapping scan slots, not unique tickers."""
    if not day:
        return dict(history=[],conflicts=[],volume=[],waiting=[])
    with closing(market.db()) as db:
        rows = db.execute("""SELECT day,scope,payload FROM research_tasks WHERE day IN
            (SELECT DISTINCT day FROM research_tasks WHERE day<=? AND scope IN ('fixed-stock','fixed-etf','hot',
            'rotation-stock','rotation-etf') ORDER BY day DESC LIMIT 14)
            AND scope IN ('fixed-stock','fixed-etf','hot','rotation-stock','rotation-etf') ORDER BY day""",(day,)).fetchall()
        waiting = [dict(id=i,**json.loads(raw)) for i,raw in db.execute(
            "SELECT id,json_extract(payload,'$.settlement') FROM paper_accounts "
            "WHERE json_extract(payload,'$.status')='active' AND json_extract(payload,'$.settlement') IS NOT NULL")]
    states = market.quote_states(rows[0][0] if rows else day,day)
    history = {}
    for date,scope,payload in rows:
        task = json.loads(payload)
        item = history.setdefault(date,dict(day=date,total=0,ready=0,short=0,batches=0,refreshed=0))
        if task.get('ready') is None or not task.get('total'):
            continue
        item['total'] += task['total']
        item['ready'] += task['ready']
        item['short'] += sum(r=='insufficient' for r in (task.get('failed') or {}).values())
        item['batches'] += 1
        item['refreshed'] += len(set(task.get('auto_refreshed',task.get('verified',{})))-set(task.get('failed') or {}))
    for date,item in history.items():
        item['gap'] = max(0,item['total']-item['ready']-item['short'])
        item['conflicts'] = sum(d==date and bool(q['conflict']) for (d,_),q in states.items())
    return dict(history=list(history.values()),waiting=waiting,
                conflicts=sorted(s for (d,s),q in states.items() if d==day and q['conflict']),
                volume=sorted(s for (d,s),q in states.items() if d==day and q['volume_alert']))


def status():
    day=due_session(dt.datetime.now(NY)) or recent_cycle()
    rows=read_tasks(day)
    crypto_day = utc_day()
    tasks = {scope:rows.get(scope) for scope,_,_ in SCOPES + ROTATION}
    tasks['crypto30'] = read_tasks(crypto_day).get('crypto30')
    batches = {}
    for scope,task in tasks.items():
        task = task or {}
        if samples_only(task):
            task.update(state='limited',message='历史样本不足，等待更多交易日')
        task['short_count'] = sum(r=='insufficient' for r in (task.get('failed') or {}).values())
        task['exhausted'] = exhausted(task)
        ready,total = task.get('ready'),task.get('total')
        batches[scope] = dict(task,expected_date=crypto_day if scope=='crypto30' else day,
                              source='Coinbase Exchange' if scope=='crypto30' else 'Yahoo Finance / Nasdaq',
                              missing_count=max(0,total-ready-task['short_count']) if ready is not None and total is not None else None,
                              next_retry=task['started']+RETRY_SECONDS if task.get('state')=='retry'
                              and task.get('attempts',0)<MAX_ATTEMPTS and task.get('started') else None)
    return dict(day=day, crypto_day=crypto_day, tasks=tasks, quality=quality_report(day),
                batches=batches,scan=screening.job_status(), control_version=POOL_VERSION,
                pools=POOLS, calendar=CALENDAR_SOURCE, supported_through=2028)


def finish_queued(day, scope, task):
    """Recover completed archives even if Vernier restarted after the scan."""
    try:
        card=scorecards.get_card(task['id'])
    except ValueError:
        card=None
    if card:
        try:
            cards = [card] + [scorecards.get_card(task['id']+'-'+r['id']) for r in RANKING_STRATEGIES if r['id'] != card['strategy']]
            failed = {r['symbol']:r.get('error') or r['state'] for c in cards for r in c['entries'] if r['state']!='ready'}
            blockers = list(dict.fromkeys(reason for c in cards for reason in c['blockers']))
            task.update(ready=card['total']-len(failed),total=card['total'],failed=failed,
                        state='retry' if failed or blockers else 'complete',
                        message=' · '.join(blockers) or ('部分标的待补数' if failed else '各规则已归档'))
        except ValueError:
            task.update(state='retry',message='归档未完整完成')
    else:
        task.update(state='retry',message='上一次扫描尚未归档')
    write_task(day,scope,task)
    return task


def utc_day(now=None):
    now = now or dt.datetime.now(dt.timezone.utc)
    return (now.astimezone(dt.timezone.utc).date()-dt.timedelta(days=1)).isoformat()


def rotation_symbols(group, scope, day):
    catalog = screening.directory('us')
    if catalog.get('error') or catalog.get('fallback'):
        raise ValueError('全市场目录不可用，等待重试')
    symbols = sorted(x['symbol'] for x in catalog['items'] if x['asset']==group and
                     not x.get('review') and x['symbol'] not in POOLS[group])
    with closing(market.db()) as db:
        row = db.execute('SELECT payload FROM research_tasks WHERE scope=? AND day<? ORDER BY day DESC LIMIT 1',
                         (scope,day)).fetchone()
    previous = (json.loads(row[0]).get('symbols') or []) if row else []
    cursor = previous[-1] if previous else ''
    return ([s for s in symbols if s>cursor]+[s for s in symbols if s<=cursor])[:ROTATION_SIZE[group]]


def priority_symbols():
    with closing(market.db()) as db:
        names = {s for s, in db.execute('SELECT DISTINCT symbol FROM candidate_lists')}
        for raw, in db.execute('SELECT payload FROM paper_accounts'):
            acc = json.loads(raw)
            if acc['status']=='active':
                names.update(acc['positions'])
                names.update(order['symbol'] for order in (acc.get('pending') or {}).get('entries',()))
    return names


def collect(day, tasks, scopes=SCOPES):
    for scope, group, hot in scopes:
        task=tasks.get(scope,{})
        if task.get('state')=='queued':
            task=finish_queued(day,scope,task)
        if task.get('state')=='complete' or samples_only(task):
            continue
        failed = price_failures(task)
        recovered = recoverable(day,task,failed) if failed and group!='crypto' else {}
        if recovered and task.get('deferred')==recovered and time.time()-task.get('started',0)<RETRY_SECONDS:
            continue
        if not recovered and (exhausted(task) or time.time()-task.get('started',0)<RETRY_SECONDS):
            continue
        attempt=dict(task,attempts=task.get('attempts',0)+1,started=time.time(),state='queued')
        try:
            options = {}
            if scope.startswith('rotation-'):
                symbols = task.get('symbols') or rotation_symbols(group,scope,day)
                attempt['symbols'] = symbols
                options.update(batch=scope,symbols=symbols)
            elif scope=='crypto30':
                options['batch'] = scope
            if scope!='crypto30':
                options['priority'] = priority_symbols()
            if failed and not hot and scope!='crypto30':
                options['retry_symbols'] = set(recovered or failed)
            job=screening.launch(group,'medium',hot=hot,daily=day,**options)
            attempt['total'] = len(attempt.get('symbols') or []) or task.get('total') or job['total']
            attempt['id']=job['id']
            attempt.pop('deferred',None)
            if recovered:
                attempt['verified'] = {**task.get('verified',{}), **recovered}
                attempt['auto_refreshed'] = sorted(set(task.get('auto_refreshed',task.get('verified',{}))) | set(recovered))
        except ValueError as exc:
            if '已有扫描' in str(exc):
                return 'busy'
            attempt.update(state='retry',message=str(exc))
            if recovered:
                # A failed launch did not consume the readings. Bound retries for this event.
                attempt['deferred'] = recovered
        write_task(day,scope,attempt)
        return 'started'
    return 'done'


def pending_evaluations(reference, tasks, day):
    with closing(market.db()) as db:
        rows=db.execute('SELECT payload FROM scorecards WHERE created>=? ORDER BY created',
                        (time.time()-95*86400,)).fetchall()
        filled={(ident,window):len(json.loads(raw)['returns']) for ident,window,raw in
                db.execute('SELECT o.id,o.horizon,o.payload FROM scorecard_outcomes o '
                           'JOIN scorecards s ON o.id=s.id WHERE s.created>=?',(time.time()-95*86400,))}
    for raw, in rows:
        card=json.loads(raw)
        if card['blockers'] or card['scope'].startswith('rotation-') or card['group']=='crypto' or 'eval:'+card['id'] in tasks:
            continue
        windows=scorecards.outcome_windows(card,reference)
        if any(filled.get((card['id'],n),0)<card['ready'] for n in windows):
            try:
                scorecards.launch_evaluation(card['id'])
            except ValueError:
                return
            write_task(day,'eval:'+card['id'],dict(state='attempted',started=time.time()))
            return


def refresh_selection(now):
    # A daytime restart may still produce the latest ranking. Entry-window checks keep it historical.
    day=paper.latest_settled(now).isoformat()
    state=selection.status()
    if state['expected']!=day or (state['job'] or {}).get('state')=='running':
        return
    attempt=read_tasks(day).get('candidate-queue',{})
    snapshot=state.get('snapshot') or {}
    if snapshot.get('date')==day:
        failed={r['symbol'] for r in snapshot['rows']
                if r.get('price_error') or '日线过期' in (r.get('error') or '')}
        if failed:
            recovered=recoverable(day,attempt,failed)
            if recovered:
                selection.launch(repair=sorted(recovered))
                attempt.update(started=time.time(),verified={**attempt.get('verified',{}),**recovered})
                write_task(day,'candidate-queue',attempt)
        return
    if attempt.get('attempts',0)<MAX_ATTEMPTS and time.time()-attempt.get('started',0)>=RETRY_SECONDS:
        selection.launch()
        write_task(day,'candidate-queue',dict(attempts=attempt.get('attempts',0)+1,started=time.time()))


def tick():
    now=dt.datetime.now(NY)
    refresh_selection(now)
    day=due_session(now)
    scan=screening.job_status()
    replay_job=replay.status()
    if (scan and scan['state'] in ('running','stopping')) or (replay_job and replay_job['state']=='running'):
        return
    if scorecards.is_evaluating():
        return
    if day:
        tasks=read_tasks(day)
        if collect(day,tasks)!='done':
            return
    crypto_day=utc_day()
    if collect(crypto_day, read_tasks(crypto_day), CRYPTO)!='done':
        return
    if day:
        if collect(day,tasks,ROTATION)!='done':
            return
        reference,_=scorecards.read_reference('stock')
        if max(reference,default=None)==day:
            pending_evaluations(reference,tasks,day)


def run_paper(stop):
    while not stop.is_set():
        market.PAPER_WAKE.wait(15)
        market.PAPER_WAKE.clear()
        if stop.is_set():
            return
        try:
            paper.run_due()
        except Exception as exc:
            print('模拟盘收盘任务：'+str(exc),flush=True)


def run(stop):
    while not stop.is_set():
        market.SCAN_WAKE.wait(10)
        market.SCAN_WAKE.clear()
        if stop.is_set():
            return
        try:
            tick()
        except Exception as exc:
            print('收盘研究任务：'+str(exc),flush=True)

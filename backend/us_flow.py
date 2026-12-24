# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Regular-session breadth and a same-clock relative-volume benchmark."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from datetime import datetime, timedelta
import json
from statistics import median
import threading
import time

import market
from control_pool import STOCKS
from us_sessions import NY,bounds

KEY='us-breadth-v1'
SOURCE='Yahoo Finance · 公开 5 分钟 OHLCV'
SLOT=300
WINDOW=20
LOCK=threading.Lock()
JOB=None


def fetch(symbol):
    data,_,error=market.cached('flow:us:5m:'+symbol,300,
                               lambda: market.public_us_history(symbol,'5m'))
    if error:
        raise ValueError(error)
    return data['bars']


def session_slots(bars):
    sessions=defaultdict(dict)
    for bar in bars:
        day=datetime.fromtimestamp(bar['time'],NY).date()
        span=bounds(day)
        if span:
            elapsed=int(bar['time']-span[0].timestamp())
            if 0<=elapsed<(span[1]-span[0]).total_seconds() and elapsed%SLOT==0:
                sessions[day][elapsed//SLOT]=bar
    return sessions


def at_clock(sessions,day,last_slot):
    active=sessions.get(day,{})
    slots=range(last_slot+1)
    prior=sorted((d for d in sessions if d<day),reverse=True)
    if not prior or any(slot not in active for slot in slots):
        raise ValueError('同一时刻的已完成 5 分钟行情未对齐')
    prev=prior[0]
    expected=next((day-timedelta(days=n) for n in range(1,8) if bounds(day-timedelta(days=n))),None)
    last_expected=int((bounds(prev)[1]-bounds(prev)[0]).total_seconds())//SLOT-1
    if prev!=expected or last_expected not in sessions[prev]:
        raise ValueError('上一个常规交易时段的结束价缺失')
    now=active[last_slot]['close']
    change=100*(now/sessions[prev][last_expected]['close']-1)
    baseline=[]
    for previous in prior:
        values=sessions[previous]
        if len(values)==78 and all(slot in values for slot in range(78)):
            baseline.append(sum(values[i]['volume'] for i in slots))
        if len(baseline)==WINDOW:
            break
    current=[active[i] for i in slots]
    actual=sum(b['volume'] for b in current)
    usual=median(baseline) if len(baseline)==WINDOW else None
    rvol=actual/usual if usual and usual>0 else None
    change_15=100*(now/active[last_slot-3]['close']-1) if last_slot>=3 else None
    return dict(price=now,change=change,rvol=rvol,baseline=len(baseline),change_15=change_15)


def build(progress):
    sessions=session_slots(fetch('SPY'))
    if not sessions:
        raise ValueError('SPY 缺少常规时段 5 分钟 K 线')
    day=max(sessions)
    last_slot=max(sessions[day])
    ref=at_clock(sessions,day,last_slot)
    asof=int(bounds(day)[0].timestamp()+(last_slot+1)*SLOT)

    def inspect(item):
        symbol,sector=item
        try:
            return dict(symbol=symbol,sector=sector,**at_clock(session_slots(fetch(symbol)),day,last_slot))
        except (ValueError,OSError) as exc:
            return dict(symbol=symbol,sector=sector,error=str(exc))

    with ThreadPoolExecutor(max_workers=4) as pool:
        tasks={pool.submit(inspect,item):item[0] for item in STOCKS.items()}
        rows=[]
        for future in as_completed(tasks):
            rows.append(future.result())
            progress(tasks[future])
    members=defaultdict(list)
    for row in rows:
        members[row['sector']].append(row)
    sectors=[]
    for sector,group in members.items():
        changes=[r['change'] for r in group if 'change' in r]
        sectors.append(dict(name=sector,ready=len(changes),total=len(group),
                            up=sum(v>0 for v in changes),down=sum(v<0 for v in changes),
                            flat=sum(v==0 for v in changes),change=median(changes) if changes else None))
    by_sector={item['name']:item for item in sectors}
    for row in rows:
        if 'change' not in row:
            continue
        move=row['change']
        short=row['change_15']
        sector=by_sector[row['sector']]
        row['relative']=move-ref['change']
        row['checks']={
            'volume':None if row['rvol'] is None else row['rvol']>=1,
            'near':None if short is None else move*short>0,
            'spy':move*ref['change']>0,
            'sector':None if sector['ready']<3 else move*sector['change']>0,
        }
    return dict(date=day.isoformat(),asof=asof,rows=sorted(rows,key=lambda x:x['symbol']),
                sectors=sorted(sectors,key=lambda x:(x['change'] is None,-(x['change'] or 0))),
                benchmark=ref,source=SOURCE)


def run():
    def progress(symbol):
        with LOCK:
            JOB.update(done=JOB['done']+1,current=symbol)
    try:
        result=build(progress)
        payload=json.dumps(result,ensure_ascii=False,allow_nan=False)
        with closing(market.db()) as db,db:
            db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',(KEY,payload))
            db.executemany('INSERT OR IGNORE INTO flow_archive VALUES(?,?,?,?)',
                           ((KEY,row['symbol'],result['asof'],json.dumps(row,allow_nan=False))
                            for row in result['rows'] if 'change' in row))
        with LOCK:
            JOB.update(state='complete',current=None)
    except Exception as exc:
        with LOCK:
            JOB.update(state='error',error=str(exc),current=None)


def launch():
    global JOB
    with LOCK:
        if JOB and JOB['state']=='running':
            return dict(JOB)
        JOB=dict(state='running',total=len(STOCKS),done=0,current=None,error=None)
        receipt=dict(JOB)
    threading.Thread(target=run,daemon=True).start()
    return receipt


def status():
    with closing(market.db()) as db:
        saved=db.execute('SELECT payload FROM settings WHERE key=?',(KEY,)).fetchone()
    with LOCK:
        job=dict(JOB) if JOB else None
    snapshot=json.loads(saved[0]) if saved else None
    now=datetime.now(NY)
    span=bounds(now.date())
    opened=bool(span and span[0]<=now<span[1])
    fresh=bool(opened and snapshot and now.timestamp()-snapshot['asof']<=15*60)
    return dict(snapshot=snapshot,job=job,opened=opened,fresh=fresh)

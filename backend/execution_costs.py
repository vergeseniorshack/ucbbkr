# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Coinbase Level 2 quote estimates, sampled five minutes apart in the two US windows."""
from contextlib import closing
import datetime as dt
import json
import math
import statistics
import time
from zoneinfo import ZoneInfo

import market
from us_sessions import bounds

SOURCE = 'coinbase-execution-v1'
CHICAGO = ZoneInfo('America/Chicago')
NOTIONALS = (100,1000,10000)
WINDOWS = ('07:30','08:30')
LOOKBACK_DAYS = 30
SAMPLE_MS = 300_000
SIDES = ('buy','sell')
START_KEY = 'coinbase-execution-start'


def activate(now=None):
    with closing(market.db()) as db, db:
        db.execute('INSERT OR IGNORE INTO settings VALUES(?,?)',(START_KEY,json.dumps(int(time.time() if now is None else now))))


def scheduled(first, now):
    """Only count expired five-minute observation slots on exchange trading days."""
    begin = (first+299)//300*300
    counts = dict.fromkeys(WINDOWS,0)
    for stamp in range(begin,now-15,300):
        label = window_at(stamp*1000)
        if label:
            counts[label]+=1
    return counts


def window_at(stamp):
    local = dt.datetime.fromtimestamp(stamp/1000,CHICAGO)
    minute = local.hour*60+local.minute
    if not 450<=minute<570 or not bounds(local.date()):
        return None
    return WINDOWS[minute>=510]


def order_book(item, observed):
    book = item.get('book')
    if not book or not 0<=observed-book['at']<=5000:
        return None
    bids,asks = book['bids'],book['asks']
    if not bids or not asks or bids[0][0]>=asks[0][0]:
        return None
    for levels, sign in ((bids,-1),(asks,1)):
        if any(not math.isfinite(p) or not math.isfinite(q) or min(p,q)<=0 for p,q in levels):
            return None
        if any(sign*(b[0]-a[0])<=0 for a,b in zip(levels,levels[1:])):
            return None
    return bids,asks


def estimate(decision_mid, book, dollars):
    """Price drift, half-spread and depth costs, all in bps of decision notional."""
    bids,asks = book
    mid=(bids[0][0]+asks[0][0])/2
    all_sides={}
    for side, levels, sign in (('buy',asks,1),('sell',bids,-1)):
        quantity = remaining = dollars/decision_mid
        cash=0.0
        for price, available in levels:
            fill = min(remaining,available)
            remaining -= fill
            cash += fill*price
            if remaining<=1e-12*quantity:
                break
        complete = remaining<=1e-12*quantity
        vwap = cash/(quantity-remaining) if complete else None
        best=levels[0][0]
        all_sides[side]=dict(coverage=min(1.0,1-remaining/quantity),
            drift_bps=sign*(mid-decision_mid)/decision_mid*1e4,
            spread_bps=sign*(best-mid)/decision_mid*1e4,
            depth_bps=sign*(vwap-best)/decision_mid*1e4 if complete else None,
            price_bps=sign*(vwap-decision_mid)/decision_mid*1e4 if complete else None,
            fee_scale=vwap/decision_mid if complete else None)
    return all_sides


class Sampler:
    def __init__(self):
        self.pending={}
        self.slot=None
        self.connection=None

    def observe(self, data):
        now=data['at']
        slot=now//SAMPLE_MS*SAMPLE_MS
        key=slot if now-slot<=15_000 and data['status']=='live' else None
        connection=data.get('connected_at')
        if key!=self.slot or connection!=self.connection:
            self.pending.clear()
            self.slot,self.connection=key,connection
        if key is None:
            return []
        window=window_at(slot)
        if window is None:
            return []
        result=[]
        for symbol,item in data['products'].items():
            book=order_book(item,now)
            if book is None:
                continue
            if symbol not in self.pending:
                if now-slot<=7_000:
                    self.pending[symbol]=(now,(book[0][0][0]+book[1][0][0])/2,item['book']['at'])
                continue
            prior=self.pending[symbol]
            if prior is None or not 2_000 <= now-prior[0] <= 8_000 or item['book']['at']<=prior[2]:
                continue
            self.pending[symbol]=None
            result.append((symbol,slot//1000,dict(window=window,decision_at=prior[0],arrival_at=now,
                    sizes={str(n):estimate(prior[1],book,n) for n in NOTIONALS})))
        return result


def percentile(values, q):
    ordered=sorted(values)
    if not ordered:
        return None
    i=(len(ordered)-1)*q
    low,high=math.floor(i),math.ceil(i)
    return ordered[low]+(ordered[high]-ordered[low])*(i-low)


def with_fee(row, fee):
    row=dict(row)
    scale=row.pop('fee_scale')
    row['fee_bps']=scale*fee if scale is not None else None
    row['total_bps']=row['price_bps']+row['fee_bps'] if scale is not None else None
    return row


def history(symbol,size,fee,now=None):
    if size not in NOTIONALS or not math.isfinite(fee) or not 0<=fee<=200:
        raise ValueError('盘口成本参数无效')
    now=int(time.time() if now is None else now)
    first=now-LOOKBACK_DAYS*86400
    with closing(market.db()) as db:
        data=[json.loads(payload) for payload, in db.execute(
            'SELECT payload FROM flow_archive WHERE source=? AND symbol=? AND stamp BETWEEN ? AND ? ORDER BY stamp',
            (SOURCE,symbol,first,now))]
        start=db.execute('SELECT payload FROM settings WHERE key=?',(START_KEY,)).fetchone()
    expected=scheduled(max(first,int(json.loads(start[0]))),now) if start else dict.fromkeys(WINDOWS,None)
    output=[]
    fields=('drift_bps','spread_bps','depth_bps','fee_bps','total_bps')
    for window in WINDOWS:
        entries=[r for r in data if r['window']==window]
        dates={dt.datetime.fromtimestamp(r['decision_at']/1000,CHICAGO).date() for r in entries}
        for side in SIDES:
            estimates=[with_fee(r['sizes'][str(size)][side],fee) for r in entries]
            valid=[r for r in estimates if r['total_bps'] is not None]
            components={key:statistics.median([r[key] for r in valid]) if valid else None for key in fields}
            times=[r['arrival_at']-r['decision_at'] for r in entries]
            output.append(dict(window=window, side=side, expected=expected[window], samples=len(entries), dates=len(dates), complete=len(valid),
                               p90_bps=percentile([r['total_bps'] for r in valid],.90),
                               delay_ms=statistics.median(times) if times else None, **components))
    latest=data[-1] if data else None
    if latest:
        latest=dict(window=latest['window'],decision_at=latest['decision_at'],arrival_at=latest['arrival_at'],
                    quotes={s:with_fee(latest['sizes'][str(size)][s],fee) for s in SIDES})
    return dict(symbol=symbol,size=size,fee_bps=fee,lookback_days=LOOKBACK_DAYS, rows=output,latest=latest)

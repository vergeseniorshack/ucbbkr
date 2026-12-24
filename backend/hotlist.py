# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Discover liquid US movers with three lightweight public market lists."""
import json
import math
import time
from contextlib import closing

import market
from market_context import session

SCREENER = 'https://query1.finance.yahoo.com/v1/finance/screener/predefined/saved'
FEEDS = ('day_gainers','day_losers','most_actives')
MIN_PRICE = 5
MIN_DOLLARS = 20_000_000
MIN_MOVE = 3
BUCKET_SIZE = 10

def fetch_lists():
    quotes=[]
    errors=[]
    for ident in FEEDS:
        try:
            payload=market.get_json(f'{SCREENER}?scrIds={ident}&count=100')
            rows=payload['finance']['result'][0]['quotes']
            if not isinstance(rows,list):
                raise ValueError('榜单格式异常')
            quotes.extend(rows)
        except (ValueError, KeyError, IndexError, TypeError, OSError) as exc:
            detail=f'HTTP {exc.code}' if hasattr(exc,'code') else type(exc).__name__
            errors.append(ident+': '+detail)
            if getattr(exc,'code',None)==429:
                break
    if not quotes:
        raise ValueError('、'.join(errors) or '公开榜单暂无数据')
    return dict(quotes=quotes, errors=errors)

def candidates(quotes, catalog, now):
    names={x['symbol'].replace('.','-'):x['symbol'] for x in catalog['items'] if x['asset']=='stock'}
    by_date={}
    for quote in quotes:
        if not isinstance(quote,dict):
            continue
        symbol=names.get(quote.get('symbol'))
        if not symbol or quote.get('currency')!='USD' or quote.get('quoteType')!='EQUITY':
            continue
        try:
            price=float(quote['regularMarketPrice'])
            volume=float(quote['regularMarketVolume'])
            change=float(quote['regularMarketChangePercent'])
            stamp=float(quote['regularMarketTime'])
            average=float(quote.get('averageDailyVolume3Month') or 0)
        except (KeyError,ValueError,TypeError):
            continue
        if not all(map(math.isfinite,(price,volume,change,stamp,average))) or not 0<stamp<=now+60:
            continue
        if volume<=0 or price<MIN_PRICE or price*volume<MIN_DOLLARS:
            continue
        by_symbol=by_date.setdefault(session(stamp),{})
        if symbol in by_symbol and by_symbol[symbol]['quote_at']>=stamp:
            continue
        by_symbol[symbol]=dict(symbol=symbol,quote_at=stamp,change=change,volume=volume,
                               dollar_volume=price*volume,rvol=volume/average if average>0 else None)
    return by_date

def short_list(rows):
    liquidity = lambda row: (-row['dollar_volume'],row['symbol'])
    buckets=[
        ('gain',sorted((r for r in rows if r['change']>=MIN_MOVE),
                       key=lambda r:(-r['change'],*liquidity(r)))),
        ('loss',sorted((r for r in rows if r['change']<=-MIN_MOVE),
                       key=lambda r:(r['change'],*liquidity(r)))),
        ('volume',sorted((r for r in rows if (r['rvol'] or 0)>=1.5),
                         key=lambda r:(-r['rvol'],*liquidity(r)))),
    ]
    seen=set()
    ordered=[]
    iterators=[(label,iter(values)) for label,values in buckets]
    for _ in range(BUCKET_SIZE):
        for label,iterator in iterators:
            row=next((r for r in iterator if r['symbol'] not in seen),None)
            if row:
                seen.add(row['symbol'])
                ordered.append(dict(row,bucket=label))
    for row in sorted(rows,key=liquidity):
        if len(ordered)>=BUCKET_SIZE*len(buckets):
            break
        if row['symbol'] not in seen:
            ordered.append(dict(row,bucket='active'))
    return {r['symbol']:dict(r,priority=i+1) for i,r in enumerate(ordered)}

def read_saved(key):
    with closing(market.db()) as db:
        row=db.execute('SELECT payload FROM cache WHERE key=?',(key,)).fetchone()
    return market.unpack(row[0]) if row else None

def lookup(catalog):
    latest=None
    try:
        reference=market.history('SPY','1d')
        if not reference['stale']:
            latest=session(reference['last_bar_at'])
    except ValueError:
        pass
    now=time.time()
    key='hot:closed:v1:'+str(latest)
    saved=read_saved(key) if latest else None
    try:
        source,at,problem=market.cached('hot:feed:v1',300,fetch_lists)
    except ValueError as exc:
        source,at,problem=dict(quotes=[],errors=[]),None,str(exc)
    rows=candidates(source['quotes'],catalog,now)
    dating=max(rows,default=None)
    aligned=short_list(list(rows.get(latest,{}).values()))
    errors=source['errors']+([problem] if problem else [])
    result=dict(source='Yahoo Finance 公开榜单',date=latest,basis='unavailable',
                items={},errors=errors,fetched_at=at)
    if latest and dating==latest and aligned and (
        not saved or (not errors and at>saved['fetched_at'] and len(aligned)>=len(saved['items']))
    ):
        result.update(basis='closed',items=aligned)
        with closing(market.db()) as db, db:
            db.execute('INSERT OR REPLACE INTO cache VALUES(?,?,?)',(key,at,market.pack(result)))
        return result
    if saved and (dating is None or dating<=latest or len(saved['items'])>=BUCKET_SIZE):
        return saved
    # During market hours the provider may only expose the developing session.
    if latest and dating and dating>latest and dating==session(now) and at and now-at<=1800:
        return dict(result,date=dating,basis='provisional',items=short_list(list(rows[dating].values())))
    return saved or result

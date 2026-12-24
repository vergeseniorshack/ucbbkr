# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Sector-relative fundamentals ranking and a separate long swing entry gate."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from datetime import date, datetime, timedelta
import json
from statistics import median
import threading
import time

import fundamentals
import market
import workspace
from control_pool import STOCKS, VERSION as POOL_VERSION
from market_context import relative_strength, daily_closes, session
from strategy import HORIZONS, ema, features, shallow_shape
from us_sessions import NY, bounds

VERSION = 'equity-selection-v1'
MIN_DOLLARS = 20_000_000
MIN_PRICE = 5
MIN_PEERS = 3
LOOKBACK = 65
MODELS = {
    'value': dict(label='估值优先', weights=dict(value=65, quality=25, growth=0, strength=10)),
    'growth': dict(label='质量成长', weights=dict(value=15, quality=25, growth=45, strength=15)),
    'swing': dict(label='波段综合', weights=dict(value=25, quality=25, growth=15, strength=35)),
}
METRICS = {'value': 'pe', 'quality': 'roe', 'growth': 'growth', 'strength': 'relative_strength'}
# Fixed-pool CIKs confirmed against SEC submissions or the issuer's 10-K cover.
CIKS = {
    'AAPL':320193,'MSFT':789019,'NVDA':1045810,'AMD':2488,'ORCL':1341439,'AVGO':1730168,
    'GOOGL':1652044,'META':1326801,'NFLX':1065280,'DIS':1744489,'TMUS':1283699,'VZ':732712,
    'JPM':19617,'BAC':70858,'GS':886982,'MS':895421,'V':1403161,'MA':1141391,
    'UNH':731766,'JNJ':200406,'LLY':59478,'ABBV':1551152,'MRK':310158,'PFE':78003,
    'CAT':18230,'DE':315189,'GE':40545,'HON':773840,'UPS':1090727,'RTX':101829,
    'AMZN':1018724,'TSLA':1318605,'HD':354950,'LOW':60667,'MCD':63908,'NKE':320187,
    'WMT':104169,'COST':909832,'PG':80424,'KO':21344,'PEP':77476,
    'XOM':34088,'CVX':93410,'COP':1163165,'SLB':87347,'OXY':797468,
    'NEE':753308,'DUK':1326160,'SO':92122,'AEP':4904,'EXC':1109357,
    'LIN':1707925,'APD':2969,'FCX':831259,'NUE':73309,'NEM':1164727,
    'PLD':1045609,'AMT':1053507,'EQIX':1101239,'O':726728,
}
KEY = 'equity-selection-latest'
_lock = threading.Lock()
_job = None
_snapshot = None


def recent_session(now):
    for offset in range(8):
        day = now.date()-timedelta(days=offset)
        span = bounds(day)
        if span and now >= span[1]:
            return day.isoformat()
    return None


def following_open(day):
    for offset in range(1,8):
        span = bounds(day+timedelta(days=offset))
        if span:
            return span[0].timestamp()
    return None


def trade_setup(bars, market_prev, market_last):
    closes = [bar['close'] for bar in bars]
    tech = features(bars,'medium')
    i = len(bars)-1
    fast, slow = tech['fast'], tech['slow']
    ema9 = ema(closes,9)
    trend = closes[i]>slow[i] and fast[i]>slow[i]
    prior_high = bars[i-1]['high']
    confirmation = market_prev and trend and closes[i]>prior_high and shallow_shape(bars,closes,ema9,fast,i-1)
    if confirmation:
        state, trigger = 'confirmed', prior_high
    elif market_last and trend and shallow_shape(bars,closes,ema9,fast,i):
        state, trigger = 'watch', bars[i]['high']
    else:
        state, trigger = ('market_wait' if not market_last else 'wait'), None
    limits = HORIZONS['medium']
    price = closes[i]
    atr = tech['atr'][i]
    distance = max(limits['atr']*atr,price*.015)
    return dict(state=state, trigger=trigger, entry=price if confirmation else None,
                stop=max(.000001,price-distance) if confirmation else None,
                target=price+limits['reward']*distance if confirmation else None,
                atr=atr, atr_multiplier=limits['atr'], reward=limits['reward'], floor=.015)


def inspect(symbol, benchmark, price_day):
    row = dict(symbol=symbol, asset='stock', sector=STOCKS[symbol], cik=CIKS[symbol], name=symbol)
    row['price_error'] = True
    try:
        h = market.history(symbol,'1d',not_before=benchmark['closed_at'])
        bars = h['bars']
        if (h.get('error') or h.get('quality')=='待核验' or h['currency']!='USD' or len(bars)<LOOKBACK
                or [session(b['time']) for b in bars[-LOOKBACK:]]!=benchmark['dates']
                or any(b['volume']<=0 for b in bars[-LOOKBACK:])):
            raise ValueError('日线过期、币种不符或最近 65 个交易日未对齐')
        row.update(price_error=False, quality=h.get('quality','价量有效'), source=h.get('source'))
        price = bars[-1]['close']
        volume = median(b['volume']*b['close'] for b in bars[-20:])
        row.update(price=price, dollar_volume=volume, price_at=h['bar_end_at'])
        if price<MIN_PRICE or volume<MIN_DOLLARS:
            raise ValueError('未通过价格和成交额门槛')
        row['relative_strength'] = relative_strength(daily_closes(bars),benchmark['closes'])
        row['setup'] = trade_setup(bars,benchmark['previous_up'],benchmark['current_up'])
        company, fetched, error = fundamentals.company(CIKS[symbol])
        if error:
            raise ValueError('SEC 财报刷新失败 · '+error)
        row.update(name=company.get('name') or symbol, sec_fetched=fetched)
        events = (h.get('events') or {}).get('splits') or {}
        splits = [date.fromisoformat(session(event['date']))
                  for event in events.values() if isinstance(event.get('date'),(int,float))]
        row.update(fundamentals.measure(company['facts'],price,price_day,splits))
    except (ValueError, OSError) as exc:
        row['error'] = str(exc)
    return row


def percentiles(rows, field, peers, high_is_better):
    values = sorted((row[field],row['symbol']) for row in rows if row.get(field) is not None)
    if len(values)<peers:
        return {}
    groups = defaultdict(list)
    for index,(value,symbol) in enumerate(values):
        groups[value].append((index,symbol))
    result = {}
    for tied in groups.values():
        fraction = (tied[0][0]+tied[-1][0])/(2*(len(values)-1))
        rating = 100*(fraction if high_is_better else 1-fraction)
        result.update({symbol:dict(score=rating, peers=len(values)) for _,symbol in tied})
    return result


def score_rows(rows):
    by_sector = defaultdict(list)
    usable = [row for row in rows if not row.get('error') and row.get('pe') is not None]
    for row in usable:
        by_sector[row['sector']].append(row)
    strength = percentiles(usable, 'relative_strength', MIN_PEERS, True)
    sector_scores = {sector: {key:percentiles(items, field, MIN_PEERS, key!='value')
                              for key,field in METRICS.items() if key!='strength'}
                     for sector,items in by_sector.items()}
    for row in rows:
        s = row['symbol']
        row['factors'] = {}
        row['scores'] = {}
        if row.get('error') or row.get('pe') is None:
            continue
        factors = row['factors'] = {key: values.get(s) for key,values in sector_scores[row['sector']].items()}
        factors['strength'] = strength.get(s)
        for name,form in MODELS.items():
            weights = {key:weight for key,weight in form['weights'].items() if weight}
            row['scores'][name] = (sum(factors[key]['score']*weight for key,weight in weights.items())/100
                                   if all(factors.get(key) for key in weights) else None)
    return rows


def build(expected, progress=lambda symbol: None, repair=None):
    price_day = date.fromisoformat(expected)
    closed_at = bounds(price_day)[1].timestamp()
    spy = market.history('SPY','1d',not_before=closed_at)
    bars = spy['bars']
    if spy.get('error') or spy.get('quality')=='待核验' or len(bars)<LOOKBACK or session(bars[-1]['time'])!=expected:
        raise ValueError('SPY 最新完整日线未到齐，稍后再刷新')
    closes = [b['close'] for b in bars]
    ema50 = ema(closes,50)
    bench = dict(dates=[session(b['time']) for b in bars[-LOOKBACK:]],closes=daily_closes(bars),closed_at=closed_at,
                 previous_up=closes[-2]>ema50[-2], current_up=closes[-1]>ema50[-1])
    previous = {}
    if repair:
        with _lock:
            saved = _get_saved()
        if not saved or saved['date'] != expected:
            raise ValueError('选股日期已变化，取消补数')
        previous = {r['symbol']:dict(r) for r in saved['rows']}
    with ThreadPoolExecutor(max_workers=4) as pool:
        tasks = {pool.submit(inspect,symbol,bench,price_day):symbol for symbol in (repair or STOCKS)}
        checked = [r for s,r in previous.items() if s not in repair] if repair else []
        for future in as_completed(tasks):
            row = future.result()
            if repair and row.get('price_error'):
                row = previous[tasks[future]]
            checked.append(row)
            progress(tasks[future])
    return dict(version=VERSION, pool_version=POOL_VERSION, date=expected, checked_at=time.time(),
                next_open=following_open(price_day), market_previous_up=bench['previous_up'],
                market_current_up=bench['current_up'], rows=score_rows(sorted(checked,key=lambda row:row['symbol'])))


def _get_saved():
    global _snapshot
    if _snapshot is None:
        with closing(market.db()) as db:
            saved = db.execute('SELECT payload FROM settings WHERE key=?',(KEY,)).fetchone()
        if saved:
            _snapshot = json.loads(saved[0])
    return _snapshot


def status():
    now = datetime.now(NY)
    expected = recent_session(now)
    with _lock:
        snapshot = _get_saved()
        job = dict(_job) if _job else None
    if snapshot:
        blocked = market.conflicts(snapshot['date'])
        if blocked:
            rows = [dict(r,price_error=True,quality='双源冲突',error='双源价格冲突，暂时隔离',setup=None)
                    if r['symbol'] in blocked or 'SPY' in blocked else dict(r) for r in snapshot['rows']]
            snapshot = dict(snapshot,rows=score_rows(rows))
    latest = bool(snapshot and snapshot['date']==expected)
    open_window = bool(latest and snapshot['next_open'] and now.timestamp()<snapshot['next_open'])
    return dict(snapshot=snapshot, job=job, models=MODELS, expected=expected, latest=latest,
                entry_window=open_window, total=len(STOCKS))


def run(expected, repair=None):
    global _snapshot

    def progress(symbol):
        with _lock:
            _job['done'] += 1
            _job['current'] = symbol

    try:
        result = build(expected, progress, repair)
        if all(row.get('error') for row in result['rows']):
            raise ValueError('本轮无有效财务数据 · '+result['rows'][0]['error'])
        payload = json.dumps(result, allow_nan=False)
        with closing(market.db()) as db, db:
            # Keep the original (including pre-upgrade rows) and every recalculation immutable.
            db.execute("INSERT OR IGNORE INTO selection_snapshots SELECT json_extract(payload,'$.date'),"
                       "json_extract(payload,'$.checked_at'),payload FROM settings WHERE key=?", (KEY,))
            db.execute('INSERT INTO selection_snapshots VALUES(?,?,?)',(expected,result['checked_at'],payload))
            db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',(KEY,payload))
            workspace.archive(db,result)
        with _lock:
            _snapshot = result
            _job.update(state='complete',current=None)
    except Exception as exc:
        with _lock:
            _job.update(state='error',current=None,error=str(exc))


def launch(repair=None):
    global _job
    expected = recent_session(datetime.now(NY))
    if not expected:
        raise ValueError('当前日期没有可用的 NYSE 日历')
    with _lock:
        if _job and _job['state']=='running':
            return dict(_job)
        _job = dict(state='running',done=0,total=len(repair or STOCKS),current=None,error=None)
        copy = dict(_job)
    threading.Thread(target=run,args=(expected,repair),daemon=True).start()
    return copy

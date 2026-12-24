"""Public closing data and session-aligned US price comparisons."""
import concurrent.futures
import csv
import datetime as dt
import io
import math
import time
import urllib.request
from zoneinfo import ZoneInfo

import market
from strategy import ema

NY = ZoneInfo('America/New_York')
CBOE = 'https://cdn.cboe.com/api/global/us_indices/daily_prices/'
WINDOW = 20

def session(timestamp):
    return dt.datetime.fromtimestamp(timestamp, NY).date().isoformat()

def daily_closes(bars):
    return {session(bar['time']): bar['close'] for bar in bars[-(WINDOW + 6):]}

def read_benchmark():
    try:
        history = market.history('SPY', '1d')
    except ValueError as exc:
        return dict(source='Yahoo Finance', error=str(exc), stale=True, closes={})
    bars = history['bars']
    stamp = session(bars[-1]['time'])
    averages = ema([bar['close'] for bar in bars], 50) if len(bars) >= 50 else []
    return dict(
        source=history['source'], date=stamp, stale=history['stale'], error=history['error'],
        closes=daily_closes(bars), close=bars[-1]['close'], ema50=averages[-1] if averages else None,
        change=100 * (bars[-1]['close']/bars[-2]['close']-1), fetched_at=history['fetched_at'],
    )

def relative_strength(closes, benchmark):
    benchmark_dates = sorted(benchmark)
    if not closes or len(benchmark_dates) <= WINDOW:
        return None
    start = benchmark_dates[-1-WINDOW]
    end = benchmark_dates[-1]
    if start not in closes or max(closes) != end:
        return None
    return 100 * (closes[end]/closes[start] - benchmark[end]/benchmark[start])

def fetch_index(index):
    with urllib.request.urlopen(CBOE + index + '_History.csv', timeout=9) as response:
        content = response.read(2_000_000).decode('utf-8-sig')
    rows = {}
    today = dt.datetime.now(NY).date()
    for row in csv.DictReader(io.StringIO(content)):
        date = dt.datetime.strptime(row['DATE'], '%m/%d/%Y').date()
        value = float(row['CLOSE'])
        if math.isfinite(value) and value > 0 and (date < today or (
                date == today and dt.datetime.now(NY).hour >= 17)):
            rows[date.isoformat()] = value
    if not rows:
        raise ValueError('波动率指数缺少已完成日线')
    date = max(rows)
    return dict(date=date, close=rows[date])

def read_index(index):
    try:
        row, at, error = market.cached('cboe:daily:'+index, 1800, lambda: fetch_index(index))
    except ValueError as exc:
        return dict(error=str(exc), stale=True)
    close_time = dt.datetime.fromisoformat(row['date']).replace(hour=16,minute=15,tzinfo=NY).timestamp()
    return dict(row, fetched_at=at, error=error, stale=market.stale_bar(close_time,'1d',False,at,error))

def context():
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        spy = pool.submit(read_benchmark)
        vix = pool.submit(read_index, 'VIX')
        vix3m = pool.submit(read_index, 'VIX3M')
        spy, vix, vix3m = spy.result(), vix.result(), vix3m.result()
    ratio = None
    if not vix['stale'] and not vix3m['stale'] and vix.get('date') == vix3m.get('date'):
        ratio = vix['close']/vix3m['close']
    above_trend = None if spy['stale'] or spy['ema50'] is None else spy['close'] >= spy['ema50']
    if above_trend is None or ratio is None or spy.get('date') != vix.get('date'):
        posture = 'unavailable'
    elif ratio >= 1 and not above_trend:
        posture = 'caution'
    elif ratio >= 1 or not above_trend:
        posture = 'mixed'
    else:
        posture = 'normal'
    spy.pop('closes')
    return dict(spy=spy, vix=vix, vix3m=vix3m, ratio=ratio, posture=posture, above_trend=above_trend)

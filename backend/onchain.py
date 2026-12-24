# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Public, daily DeFi context. Independent of opportunity scores and backtests."""
import concurrent.futures
import math
import time
import urllib.parse

from market import cached, get_json

CHAINS = ('Ethereum', 'Solana', 'Base', 'Arbitrum', 'Bitcoin')
DAY = 86400

def clean_points(rows, convert):
    points = {}
    today = int(time.time()) // DAY * DAY
    for row in rows:
        try:
            timestamp, value = convert(row)
            timestamp, value = int(timestamp), float(value)
            if 0 < timestamp < today and math.isfinite(value) and value >= 0:
                points[timestamp//DAY*DAY] = value
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    if len(points) < 8:
        raise ValueError('有效完整日数据不足')
    return [{'time': t, 'value': points[t]} for t in sorted(points)[-220:]]

def load_metric(chain, metric, url, convert):
    spec = dict(id=metric, source='DeFiLlama', url=url)
    try:
        rows, at, error = cached('chain:v2:'+chain+':'+metric, 3600,
                                 lambda: clean_points(get_json(url),convert))
    except ValueError as exc:
        return dict(spec, points=[], value=None, change_7d=None, stale=True, error=str(exc))
    latest = rows[-1]
    prior = next((x['value'] for x in reversed(rows) if x['time']==latest['time']-7*DAY), None)
    return dict(spec, points=rows, value=latest['value'], asof=latest['time'],
                fetched_at=at, change_7d=100*(latest['value']/prior-1) if prior else None,
                stale=bool(error) or time.time()-latest['time']>3*DAY, error=error)

def pressure(metrics):
    if any(m['stale'] for m in metrics):
        return None
    asof = min(m['asof'] for m in metrics)
    scores = []
    for series in metrics:
        daily = {p['time']:p['value'] for p in series['points']}
        def change(t):
            base = daily.get(t-7*DAY)
            return daily[t]/base-1 if base and t in daily else None
        current = change(asof)
        past = [change(asof-i*DAY) for i in range(1,91)]
        baseline = [value for value in past if value is not None]
        if current is None or len(baseline)<60:
            return None
        scores.append(100*sum(x>current for x in baseline)/len(baseline))
    return dict(score=round(sum(scores)/len(scores)), asof=asof,
                version='DeFi 7d / 90d · v1')

def context(chain):
    if chain not in CHAINS:
        raise ValueError('该网络尚未接入链上环境面板')
    slug = urllib.parse.quote(chain)
    tasks = [
        ('tvl','https://api.llama.fi/v2/historicalChainTvl/'+slug,lambda row: (row['date'],row['tvl'])),
        ('stable','https://stablecoins.llama.fi/stablecoincharts/'+slug,
         lambda row: (row['date'],row['totalCirculatingUSD']['peggedUSD'])),
    ]
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        metrics = list(pool.map(lambda args:load_metric(chain,*args),tasks))
    return dict(chain=chain, metrics=metrics, pressure=pressure(metrics))

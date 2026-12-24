# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Coinbase spot 15-minute direction agreement and BTC intraday breakout follow-through.

Run: python3 -B docs/experiments/crypto_15m_sessions.py [--sessions-only]
Reads three local Coinbase 5-minute archives and data/coinbase-doge-15m.json.gz.
Prints JSON. The exchange dates for the US comparison come from cached SPY sessions.
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import itertools
import json
import math
import random
import sqlite3
import statistics
import sys
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
from market import unpack

UTC = dt.timezone.utc
CT, NY, BERLIN = map(ZoneInfo, ('America/Chicago', 'America/New_York', 'Europe/Berlin'))
SETS = ('BTC', 'ETH', 'SOL', 'DOGE')
D = dt.date.fromisoformat
PRIOR, START, SPLIT, END = map(D, ('2023-12-01', '2024-12-01', '2025-12-01', '2026-11-30'))
RECENT = D('2026-06-01')
SPANS = dict(full=(START, END), year1=(START, SPLIT), year2=(SPLIT, END), recent=(RECENT, END), prior=(PRIOR, START))
XETRA_OFF = {2023:'1225 1226', 2024:'0101 0329 0401 0501 1224 1225 1226 1231',
             2025:'0101 0418 0421 0501 1224 1225 1226 1231', 2026:'0101 0403 0406 0501 1224 1225 1231'}
US_EARLY = set(map(D, ('2023-11-24','2024-07-03','2024-11-29','2024-12-24','2025-07-03',
                      '2025-11-28','2025-12-24','2026-11-27')))
NODES = ('xetra', 'us_data_time', 'us_open', 'us_10', 'us_noon', 'us_close', 'utc_roll')


def stamp(day, hour=0, minute=0, zone=UTC):
    return int(dt.datetime.combine(day, dt.time(hour, minute), zone).timestamp())


def dates(start, end):
    return (start + dt.timedelta(days=i) for i in range((end - start).days))


def signed(n):
    return (n > 0) - (n < 0)


def load(path, interval):
    with gzip.open(path, 'rt') as f:
        rows = json.load(f)
    prior = 0
    for t,o,h,l,c,v in rows:
        assert t > prior and t % interval == 0, (path, prior, t)
        assert all(map(math.isfinite, (o,h,l,c,v))) and 0 < l <= min(o,c) <= max(o,c) <= h and v >= 0, (path, t)
        prior = t
    assert rows[0][0] <= stamp(START) and rows[-1][0] == stamp(END) - interval, path
    return {r[0]: tuple(r[1:]) for r in rows}


def quarter_hours(bars):
    """A valid candle requires all three distinct five-minute buckets and positive aggregate volume."""
    result = {}
    for t,a in bars.items():
        if t % 900 or t + 300 not in bars or t + 600 not in bars:
            continue
        b,c = bars[t + 300], bars[t + 600]
        volume = a[4] + b[4] + c[4]
        if volume > 0:
            result[t] = a[0], max(a[1],b[1],c[1]), min(a[2],b[2],c[2]), c[3], volume
    return result


def proportion(num, den):
    return num / den if den else None


def correlation(x,y):
    mean_x,mean_y = statistics.mean(x),statistics.mean(y)
    dx,dy = [i-mean_x for i in x],[j-mean_y for j in y]
    return math.fsum(i*j for i,j in zip(dx,dy)) / math.sqrt(math.fsum(i*i for i in dx)*math.fsum(j*j for j in dy))


def agreement(prices, lo, hi):
    returns = {s:{t:math.log(bar[3] / bar[0]) for t,bar in data.items() if lo <= t < hi and bar[4]>0}
               for s,data in prices.items()}
    common = sorted(set.intersection(*(set(q) for q in returns.values())))
    all_active = [t for t in common if all(returns[s][t] for s in SETS)]
    rows = []
    for a,b in itertools.combinations(SETS,2):
        x,y = [[returns[s][t] for t in all_active] for s in (a,b)]
        n = len(x)
        upl = sum(q > 0 for q in x)
        upr = sum(q > 0 for q in y)
        up = sum(i>0 and j>0 for i,j in zip(x,y))
        down = sum(i<0 and j<0 for i,j in zip(x,y))
        lead = [(returns[a][t],returns[b][t+900]) for t in all_active
                if all(returns[s].get(t+900) for s in SETS)]
        p,q = upl/n, upr/n
        strong = [(i,j) for i,j in zip(x,y) if abs(math.expm1(i)) >= .005]
        rows.append(dict(a=a,b=b,n=n,match=(up+down)/n,if_up=up/upl,if_down=down/(n-upl),
                         independent=p*q + (1-p)*(1-q),pearson=correlation(x,y),
                         strong_n=len(strong), strong_match=proportion(sum(i*j>0 for i,j in strong),len(strong)),
                         next_match=proportion(sum(i*j>0 for i,j in lead),len(lead)), next_n=len(lead)))
    signs = [[signed(returns[s][t]) for s in SETS] for t in all_active]
    matching = [sum(a==b for b in rest) for a,*rest in signs]
    strong_matching = [m for t,m in zip(all_active,matching) if abs(math.expm1(returns['BTC'][t])) >= .005]
    return dict(expected=(hi-lo)//900,valid={s:len(p) for s,p in returns.items()}, common=len(common),
                flat={s:sum(not returns[s][t] for t in common) for s in SETS}, n=len(signs), pairs=rows,
                all_four=proportion(matching.count(3),len(matching)), all_four_n=matching.count(3),
                at_least_three=proportion(sum(m>=2 for m in matching),len(matching)),
                strong_all_four=proportion(strong_matching.count(3),len(strong_matching)), strong_n=len(strong_matching))


@dataclass(frozen=True)
class Window:
    er: float
    abs_bp: float
    direction: int = 0
    retrace: bool = False
    advance: float = 0.0
    box: float = 0.0
    end: float = 0.0
    delay: int = -1

    @property
    def clean(self):
        return self.direction != 0 and not self.retrace and self.advance >= 25

    @property
    def scaled_clean(self):
        return self.direction != 0 and not self.retrace and self.advance >= self.box / 2


def evaluate(t, five, fifteen, buffer=5):
    # Fixed one-hour pre-window box. Only a completed 15m close can signal.
    q = [fifteen.get(t + 900*i) for i in range(-4,4)]
    path = [five.get(t + 300*i) for i in range(21)]
    if None in q or any(bar is None or bar[4] <= 0 for bar in path):
        return None
    prices = [path[0][0], *(p[3] for p in path[:12])]
    change = math.log(prices[-1] / prices[0])
    traveled = math.fsum(abs(math.log(b/a)) for a,b in zip(prices,prices[1:]))
    er = abs(change)/traveled if traveled else 0.0
    abs_bp = abs(math.expm1(change)) * 10000
    high, low = max(p[1] for p in q[:4]), min(p[2] for p in q[:4])
    for i,bar in enumerate(q[4:]):
        close = bar[3]
        direction = 1 if close > high * (1 + buffer/10000) else -1 if close < low * (1 - buffer/10000) else 0
        if not direction:
            continue
        index = 3 * (i + 1)
        walk = path[index:index+9]
        assert len(walk)==9
        entry = walk[0][0]
        boundary = high if direction==1 else low
        back = any(direction * (p[3] - boundary) <= 0 for p in walk)
        peak = max(p[1] for p in walk) if direction==1 else min(p[2] for p in walk)
        return Window(er,abs_bp,direction,back,direction*(peak/entry-1)*10000, (high-low)/entry*10000,
                      direction*(walk[-1][3]/entry-1)*10000, i*15)
    return Window(er,abs_bp)


def stats(windows):
    w = list(windows)
    breaks = [x for x in w if x.direction]
    up = [x for x in breaks if x.direction==1]
    dn = [x for x in breaks if x.direction==-1]
    med = lambda rows: statistics.median(rows) if rows else None
    return dict(n=len(w), breaks=len(breaks), clean=sum(x.clean for x in breaks), up_n=len(up), down_n=len(dn),
                up_rate=proportion(sum(x.clean for x in up),len(up)), down_rate=proportion(sum(x.clean for x in dn),len(dn)),
                er=med([x.er for x in w]), abs_bp=med([x.abs_bp for x in w]),
                clean_rate=proportion(sum(x.clean for x in breaks),len(breaks)),
                scaled_rate=proportion(sum(x.scaled_clean for x in breaks),len(breaks)),
                retrace=proportion(sum(x.retrace for x in breaks),len(breaks)),
                clean_per_window=proportion(sum(x.clean for x in breaks),len(w)),
                end_bp=med([x.end for x in breaks]))


def delta_ci(days, selected, baseline):
    """Week-block bootstrap of the clean-rate difference. Baseline is on the same dates."""
    weekly = defaultdict(lambda: [0,0,0,0])
    for day in days:
        w = selected[day]
        iso_year, iso_week, _ = day.isocalendar()
        bucket = weekly[(iso_year,iso_week)]
        bucket[0] += w.clean
        bucket[1] += bool(w.direction)
        bucket[2] += sum(b.clean for b in baseline[day])
        bucket[3] += sum(bool(b.direction) for b in baseline[day])
    weeks = list(weekly.values())
    rng = random.Random(2431)
    values = []
    for _ in range(2000):
        sample = rng.choices(weeks,k=len(weeks))
        a,n,b,m = map(sum,zip(*sample))
        if n and m:
            values.append(a/n-b/m)
    values.sort()
    return (values[int(len(values)*.025)],values[int(len(values)*.975)]) if values else None


def us_session_dates():
    uri = (ROOT / 'data/research.sqlite').as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri,uri=True)) as conn:
        payload, = conn.execute("SELECT payload FROM cache WHERE key='bars:SPY:1d:long'").fetchone()
    return {dt.datetime.fromtimestamp(b['time'],NY).date() for b in unpack(payload)['bars'] if b['volume']>0}


def landmarks(day, us_days):
    if day.weekday()>=5:
        return {}
    result = {'utc_roll':stamp(day)}
    if day.strftime('%m%d') not in XETRA_OFF[day.year].split():
        result['xetra'] = stamp(day,9,zone=BERLIN)
    if day in us_days:
        result.update(us_data_time=stamp(day,8,30,NY),us_open=stamp(day,9,30,NY),
                      us_10=stamp(day,10,0,NY),us_noon=stamp(day,12,0,NY))
        if day not in US_EARLY:
            result['us_close'] = stamp(day,16,0,NY)
    return result


def sessions(five, fifteen, buffer=5):
    us_days = us_session_dates()
    weekdays = [day for day in dates(PRIOR,END) if day.weekday()<5]
    nodes = {name:{} for name in NODES}
    base = {minute:{} for minute in (0,30)}
    hourly = [{} for _ in range(24)]
    def clean_boundary(t):
        return t>=stamp(PRIOR)+3600 and t+6300<=stamp(END)
    events = {}
    for day in weekdays:
        events[day] = landmarks(day,us_days)
        for minute in base:
            # Keep one observation per CT hour. Ambiguous DST hours occur on Sundays.
            anchors = [stamp(day,h,minute,CT) for h in range(24)]
            values = [evaluate(t,five,fifteen,buffer) if clean_boundary(t) else None for t in anchors]
            base[minute][day] = dict((t,w) for t,w in zip(anchors,values) if w is not None)
            if minute==0:
                for by_hour,w in zip(hourly,values):
                    if w is not None:
                        by_hour[day] = w
        for name,t in events[day].items():
            w = evaluate(t,five,fifteen,buffer) if clean_boundary(t) else None
            if w is not None:
                nodes[name][day] = w
    output = {}
    for span,(start,end) in SPANS.items():
        within = lambda m: [d for d in m if start<=d<end]
        core = {'base':stats(x for d in within(base[0]) for x in base[0][d].values()),'nodes':{},'hours':[]}
        for name,by_day in nodes.items():
            ds = within(by_day)
            minute = 30 if name in ('us_open','us_data_time') else 0
            match = {d:[w for t,w in base[minute][d].items() if t!=events[d][name]] for d in ds}
            node = stats(by_day[d] for d in ds)
            control = stats(w for d in ds for w in match[d])
            core['nodes'][name] = dict(**node, base_clean_rate=control['clean_rate'], base_er=control['er'],
                                       delta_ci=delta_ci(ds,by_day,match) if span in ('full','year2') else None,
                                       delays=[(m,sum(by_day[d].delay==m for d in ds),
                                                sum(by_day[d].delay==m and by_day[d].clean for d in ds))
                                               for m in (0,15,30,45)])
        for h,by_day in enumerate(hourly):
            ds = within(by_day)
            core['hours'].append(dict(hour=h, **stats(by_day[d] for d in ds)))
        output[span] = core
    return output


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--sessions-only',action='store_true')
    cli.add_argument('--record',action='store_true')
    args = cli.parse_args()
    folder = ROOT / 'data/coinbase-5m'
    btc = load(folder / 'BTC-USD.json.gz',300)
    btc_bar = quarter_hours(btc)
    result = {'sessions':sessions(btc,btc_bar), 'buffers':{b:sessions(btc,btc_bar,b) for b in (0,10)}}
    if not args.sessions_only:
        prices = dict(BTC=btc_bar, **{s:quarter_hours(load(folder / f'{s}-USD.json.gz',300)) for s in ('ETH','SOL')})
        prices['DOGE'] = load(ROOT / 'data/coinbase-doge-15m.json.gz',900)
        result['agreement'] = {span:agreement(prices,stamp(start),stamp(end)) for span,(start,end) in SPANS.items() if span!='prior'}
    if args.record:
        import research_ledger
        inputs={'BTC-USD':research_ledger.file_digest(folder/'BTC-USD.json.gz'),
                'nyse_sessions':research_ledger.digest(sorted(d.isoformat() for d in us_session_dates() if PRIOR<=d<END))}
        if not args.sessions_only:
            for s in ('ETH','SOL'):
                inputs[s+'-USD']=research_ledger.file_digest(folder/f'{s}-USD.json.gz')
            inputs['DOGE-USD']=research_ledger.file_digest(ROOT/'data/coinbase-doge-15m.json.gz')
        report=dict(sessions={key:dict(base=row['base'],nodes=row['nodes']) for key,row in result['sessions'].items()},
                    agreement=result.get('agreement'))
        research_ledger.record('crypto-15m-sessions','四币 15 分钟同向率与 BTC 时段',research_ledger.file_digest(__file__),
                               inputs,dict(sessions_only=args.sessions_only,buffer_bps=[0,5,10],
                                           spans={k:[d.isoformat() for d in v] for k,v in SPANS.items()}),report)
    print(json.dumps(result,allow_nan=False))


if __name__ == '__main__':
    main()

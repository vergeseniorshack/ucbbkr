# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Research-only: download Binance USD-M futures "metrics" archives (open interest every 5 minutes).

Source: https://data.binance.vision/data/futures/um/daily/metrics/<SYM>/<SYM>-metrics-<date>.zip,
one file per UTC day from 2021-12-01, published about a day late. The live futures API refuses
US locations (HTTP 451); the public archive does not, and this script only reads that archive.
Each zip is checked against its published SHA-256 and parsed as CSV (no code is executed).

Writes data/binance-metrics/<SYM>/*.zip (raw) and data/binance-metrics/<SYM>-1h.json: one
snapshot per hour taken at HH:50, so it is known before that hour's bar closes even if Binance
stamps a 5-minute period by its start. Row: [unix, oi_coin, oi_usd, top_ls_count, top_ls_sum,
ls_count, taker_ls_vol].

    python3 docs/experiments/oi_fetch.py BTCUSDT ETHUSDT SOLUSDT
"""
import concurrent.futures as cf
import csv
import datetime as dt
import hashlib
import io
import json
import sys
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / 'data' / 'binance-metrics'
BASE = 'https://data.binance.vision/data/futures/um/daily/metrics'
FIRST = dt.date(2021, 12, 1)
UA = {'User-Agent': 'Mozilla/5.0 (research script)'}


def get(url):
    for attempt in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            time.sleep(1 + attempt * 2)
        except OSError:
            time.sleep(1 + attempt * 2)
    raise OSError('failed: ' + url)


def fetch_day(sym, day):
    name = f'{sym}-metrics-{day:%Y-%m-%d}.zip'
    path = ROOT / sym / name
    if path.exists():
        return 'kept'
    body = get(f'{BASE}/{sym}/{name}')
    if body is None:
        return 'missing'
    digest = (get(f'{BASE}/{sym}/{name}.CHECKSUM') or b'').split()[:1]
    if not digest or hashlib.sha256(body).hexdigest() != digest[0].decode():
        return 'bad-checksum'
    path.write_bytes(body)
    return 'new'


def rows(path):
    with zipfile.ZipFile(path) as z:
        for name in z.namelist():
            yield from csv.DictReader(io.TextIOWrapper(z.open(name), encoding='utf-8'))


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def build_hourly(sym):
    out = {}
    for path in sorted((ROOT / sym).glob('*.zip')):
        for r in rows(path):
            t = dt.datetime.strptime(r['create_time'], '%Y-%m-%d %H:%M:%S').replace(tzinfo=dt.timezone.utc)
            if t.minute != 50 or num(r['sum_open_interest']) is None:
                continue
            out[int(t.timestamp())] = [int(t.timestamp()), num(r['sum_open_interest']), num(r['sum_open_interest_value']),
                                       num(r['count_toptrader_long_short_ratio']), num(r['sum_toptrader_long_short_ratio']),
                                       num(r['count_long_short_ratio']), num(r['sum_taker_long_short_vol_ratio'])]
    series = [out[k] for k in sorted(out)]
    (ROOT / f'{sym}-1h.json').write_text(json.dumps(series))
    return series


if __name__ == '__main__':
    last = dt.datetime.now(dt.timezone.utc).date() - dt.timedelta(days=1)
    days = [FIRST + dt.timedelta(days=k) for k in range((last - FIRST).days + 1)]
    for sym in sys.argv[1:] or ('BTCUSDT', 'ETHUSDT', 'SOLUSDT'):
        (ROOT / sym).mkdir(parents=True, exist_ok=True)
        t0, tally = time.time(), {}
        with cf.ThreadPoolExecutor(8) as pool:
            for day, status in zip(days, pool.map(lambda d: fetch_day(sym, d), days)):
                tally[status] = tally.get(status, 0) + 1
                if status in ('missing', 'bad-checksum'):
                    print(f'  {sym} {day} {status}', flush=True)
        series = build_hourly(sym)
        size = sum(p.stat().st_size for p in (ROOT / sym).glob('*.zip')) / 1e6
        print(f'{sym}: {tally} · {size:.1f} MB · {len(series)} hourly rows '
              f'{dt.datetime.fromtimestamp(series[0][0], dt.timezone.utc):%Y-%m-%d} .. '
              f'{dt.datetime.fromtimestamp(series[-1][0], dt.timezone.utc):%Y-%m-%d %H:%M} · {time.time() - t0:.0f}s', flush=True)

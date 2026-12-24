# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Download ~10 years of daily bars for the liquid US stocks, for the factor lab's long sample.

    python3 backend/backfill.py --dry-run   # only report how many symbols are missing
    python3 backend/backfill.py             # download them (about 1.2 s each; safe while the server runs)
    python3 backend/backfill.py --early     # 2009-06 to 2016-11 for those already listed then ('bars:SYMBOL:1d:old')

Same source, same cache rows ('bars:SYMBOL:1d:long') and same pace as the rest of the platform. Symbols that
already have a long history are skipped, so an interrupted run continues where it stopped. HTTP 429 ends the
run at once: wait and start it again later, never retry in a loop.
"""
import argparse
import datetime as dt
import sys
import time
import urllib.parse
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import market  # noqa: E402
import universe as listing  # noqa: E402

MIN_PRICE = 5.0
MIN_DOLLAR_VOLUME = 5e6     # 20-day average, same filter as the factor lab
PACE = 1.2
MAX_ERRORS_IN_ROW = 10


def liquid(bars):
    tail = bars[-20:]
    return (len(tail) == 20 and tail[-1]['close'] >= MIN_PRICE
            and sum(b['close'] * b['volume'] for b in tail) >= 20 * MIN_DOLLAR_VOLUME)


def plan(db):
    """(symbols without a long history, symbols whose long history no longer lines up, all liquid symbols)."""
    directory = market.peek('directory:v2:us') or {}
    stocks = {x['symbol'] for x in directory.get('items', [])
              if x.get('asset') == 'stock' and not listing.excluded(x.get('name'))}
    missing, broken, total = [], [], 0
    keep = market.LONG_KEEP['us']['1d']
    for key, payload in db.execute("SELECT key, payload FROM cache WHERE key LIKE 'bars:%:1d'"):
        symbol = key.split(':')[1]
        if symbol not in stocks:
            continue
        recent = market.unpack(payload)['bars']
        if not liquid(recent):
            continue
        total += 1
        row = db.execute('SELECT payload FROM cache WHERE key=?', (key + ':long',)).fetchone()
        if not row:
            missing.append(symbol)
        elif market.extend(market.unpack(row[0])['bars'], recent, keep) is None:
            broken.append(symbol)           # a later split re-adjusted the vendor's history
    return sorted(missing), sorted(broken), total


EARLY = (dt.date(2009, 6, 1), dt.date(2016, 11, 28))      # ends where the ten-year sample begins


def early_bars(symbol):
    """Split-adjusted daily bars for the early years; single inconsistent bars are dropped, more than 1% is an error."""
    stamp = lambda d: int(dt.datetime(d.year, d.month, d.day, tzinfo=dt.timezone.utc).timestamp())
    query = urllib.parse.urlencode(dict(period1=stamp(EARLY[0]), period2=stamp(EARLY[1]), interval='1d',
                                        events='div,splits', includePrePost='false'))
    data = market.get_json('https://query1.finance.yahoo.com/v8/finance/chart/' + urllib.parse.quote(symbol.replace('.', '-')) + '?' + query)
    if not data.get('chart', {}).get('result'):
        raise ValueError('Yahoo 无有效结果')
    result = data['chart']['result'][0]
    if result['meta'].get('dataGranularity') != '1d':
        raise ValueError('返回的不是日线')
    quote, bars, seen = result['indicators']['quote'][0], [], 0
    for i, t in enumerate(result.get('timestamp') or []):
        row = [quote[k][i] for k in ('open', 'high', 'low', 'close', 'volume')]
        if any(x is None for x in row):
            continue
        seen += 1
        o, h, l, c, v = row
        if min(o, l, c, h) > 0 and l <= min(o, c) * 1.0001 and h >= max(o, c) * .9999 and v >= 0:
            bars.append(dict(time=t, open=o, high=h, low=l, close=c, volume=v))
    if not bars or len(bars) < .99 * seen:
        raise ValueError(f'{seen - len(bars)}/{seen} 根日线不一致')
    return dict(bars=bars, events=result.get('events') or {}, source='Yahoo Finance')


def run_early(limit=None, pause=time.sleep):
    with closing(market.db()) as db:
        keys = [k for k, in db.execute("SELECT key FROM cache WHERE key LIKE 'bars:%:1d:long'")]
        queue = []
        for key in keys:
            symbol = key.split(':')[1]
            if symbol.endswith('-USD') or db.execute('SELECT 1 FROM cache WHERE key=?', (f'bars:{symbol}:1d:old',)).fetchone():
                continue
            first = market.unpack(db.execute('SELECT payload FROM cache WHERE key=?', (key,)).fetchone()[0])['bars'][0]['time']
            if dt.date.fromtimestamp(first) <= EARLY[1] + dt.timedelta(days=14):
                queue.append(symbol)
    queue = sorted(queue, key=lambda s: (s != 'SPY', s))[:limit]
    print(f'需下载 {len(queue)} 只', flush=True)
    done, failed, in_row, started = 0, [], 0, time.time()
    for symbol in queue:
        began = time.monotonic()
        try:
            value = early_bars(symbol)
            with closing(market.db()) as db, db:
                db.execute('INSERT OR REPLACE INTO cache VALUES(?,?,?)', (f'bars:{symbol}:1d:old', time.time(), market.pack(value)))
            done, in_row = done + 1, 0
        except (ValueError, KeyError, OSError) as exc:
            failed.append(symbol)
            in_row += 1
            print(f'{symbol}: {getattr(exc, "code", exc)}', flush=True)
            if getattr(exc, 'code', None) == 429 or in_row >= MAX_ERRORS_IN_ROW:
                print('限流或连续失败，已停止；稍后再运行会接着下载。', flush=True)
                break
        if (done + len(failed)) % 100 == 0:
            print(f'{done + len(failed)}/{len(queue)} · {time.time() - started:.0f} 秒', flush=True)
        pause(max(0, PACE - (time.monotonic() - began)))
    print(f'完成：成功 {done}，失败 {len(failed)}', flush=True)


def run(limit=None, pause=time.sleep):
    with closing(market.db()) as db:
        missing, broken, total = plan(db)
    queue = [(s, None) for s in missing] + [(s, 1) for s in broken]
    queue = queue[:limit]
    print(f'流动性达标 {total} 只；缺长历史 {len(missing)} 只，需重新对齐 {len(broken)} 只；本次下载 {len(queue)} 只', flush=True)
    done, failed, in_row, started = 0, [], 0, time.time()
    for symbol, ttl in queue:
        began = time.monotonic()
        try:
            result = market.history(symbol, '1d', long=True, ttl=ttl)
            error = result.get('error')
        except (ValueError, KeyError, OSError) as exc:
            error = str(exc)
        if error:
            failed.append(symbol)
            in_row += 1
            print(f'{symbol}: {error}', flush=True)
            if 'HTTP 429' in error:
                print('Yahoo 限流，已停止。过一段时间再运行会接着下载。', flush=True)
                break
            if in_row >= MAX_ERRORS_IN_ROW:
                print(f'连续 {in_row} 次失败，已停止。', flush=True)
                break
        else:
            done += 1
            in_row = 0
        if (done + len(failed)) % 100 == 0:
            print(f'{done + len(failed)}/{len(queue)} · {time.time() - started:.0f} 秒', flush=True)
        pause(max(0, PACE - (time.monotonic() - began)))
    print(f'完成：成功 {done}，失败 {len(failed)}，剩余 {len(queue) - done - len(failed)}', flush=True)
    return done, failed


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description='下载美股长历史日线')
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--early', action='store_true')
    ap.add_argument('--limit', type=int)
    a = ap.parse_args()
    if a.early:
        run_early(a.limit)
    elif a.dry_run:
        with closing(market.db()) as conn:
            gone, off, liquid_total = plan(conn)
        print(f'流动性达标 {liquid_total} 只；缺长历史 {len(gone)} 只，需重新对齐 {len(off)} 只')
    else:
        run(a.limit)

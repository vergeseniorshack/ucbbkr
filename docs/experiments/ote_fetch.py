# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Research-only: download Coinbase Exchange 5-minute candles for the OTE intrabar check.

Source: https://api.exchange.coinbase.com/products/<SYM>/candles?granularity=300 (public, the
same exchange the app's crypto 1h / 1d bars come from), 300 candles a request, paced by
market.get_json. 15-minute bars are built from these exactly, so they are not downloaded.

Writes data/coinbase-5m/<SYM>.json.gz: [[unix_start, open, high, low, close, volume], ...] sorted.
Resumable: windows already holding >= 95 % of their candles are skipped on a rerun.

    python3 docs/experiments/ote_fetch.py BTC-USD ETH-USD SOL-USD
"""
import datetime as dt
import gzip
import json
import sys
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
import market  # noqa: E402

OUT = ROOT / 'data' / 'coinbase-5m'
STEP, PAGE = 300, 300
START = int(dt.datetime(2023, 12, 1, tzinfo=dt.timezone.utc).timestamp())
END = int(dt.datetime(2026, 11, 30, tzinfo=dt.timezone.utc).timestamp())


def iso(t):
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).isoformat()


def save(path, rows):
    tmp = path.with_suffix('.tmp')
    with gzip.open(tmp, 'wt') as f:
        json.dump([rows[t] for t in sorted(rows)], f, separators=(',', ':'))
    tmp.replace(path)


def fetch(sym):
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f'{sym}.json.gz'
    rows = {}
    if path.exists():
        with gzip.open(path, 'rt') as f:
            rows = {r[0]: r for r in json.load(f)}
    windows = list(range(END, START, -PAGE * STEP))
    done = 0
    for k, finish in enumerate(windows):
        start = max(START, finish - PAGE * STEP)
        have = sum(1 for t in range(start, finish, STEP) if t in rows)
        if have >= .95 * (finish - start) / STEP:
            continue
        q = urllib.parse.urlencode({'granularity': STEP, 'start': iso(start), 'end': iso(finish - STEP)})
        page = market.get_json(f'https://api.exchange.coinbase.com/products/{sym}/candles?{q}')
        if not isinstance(page, list):
            raise ValueError(f'{sym}: unexpected response {str(page)[:200]}')
        for t, low, high, op, cl, vol in page:
            if start <= t < finish:
                rows[int(t)] = [int(t), float(op), float(high), float(low), float(cl), float(vol)]
        done += 1
        if done % 50 == 0:
            save(path, rows)
            print(f'{sym}: {k + 1}/{len(windows)} windows, {len(rows)} candles, at {iso(start)[:10]}', flush=True)
    save(path, rows)
    expected = (END - START) // STEP
    print(f'{sym}: done, {len(rows)} candles ({100 * len(rows) / expected:.1f}% of {expected}), '
          f'{iso(min(rows))[:16]} .. {iso(max(rows))[:16]}', flush=True)


if __name__ == '__main__':
    for s in sys.argv[1:] or ('BTC-USD', 'ETH-USD', 'SOL-USD'):
        fetch(s)

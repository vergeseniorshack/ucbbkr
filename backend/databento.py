"""Databento probe: find out, before buying anything, whether US equity trades come with an aggressor side.

The footprint chart is exact only where every trade says who hit whom (Coinbase's tape does). Databento
documents its trades `side` field as the aggressor (B buy, A sell, N none), but per dataset it is not
always filled: on Nasdaq TotalView-ITCH the non-cross and cross trade records are normalised with side N,
and the consolidated EQUS datasets say nothing either way. This tool answers that with the account's own
key, in steps that cost nothing until the last one:

    python3 backend/databento.py datasets                       # free: datasets the key can see
    python3 backend/databento.py schemas EQUS.MINI              # free
    python3 backend/databento.py range EQUS.MINI                # free: first / last available date
    python3 backend/databento.py cost EQUS.MINI NVDA 2026-11-24T15:00 2026-11-24T15:05   # free: price in USD
    python3 backend/databento.py sample EQUS.MINI NVDA 2026-11-24T15:00 2026-11-24T15:05 --yes
        # paid (from the $125 new-account credit): refuses above --max-cost (default $0.50), saves the CSV
        # under data/databento/ and prints the share of trades and volume with a B / A / N side

The key is read from data/databento-key.txt (git-ignored) or DATABENTO_API_KEY. It is never printed.
Times are UTC (ISO 8601). Nothing here is wired into the app yet.
"""
import argparse
import base64
import csv
import io
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KEY_FILE = ROOT / 'data' / 'databento-key.txt'
OUT = ROOT / 'data' / 'databento'
BASE = 'https://hist.databento.com/v0/'
US_PREFIXES = ('EQUS', 'XNAS', 'XNYS', 'DBEQ', 'ARCX', 'XASE', 'XBOS', 'XPSX', 'XCHI', 'XCIS', 'BATS', 'BATY',
               'EDGA', 'EDGX', 'IEXG', 'MEMX', 'EPRL', 'OCEA')


def key():
    value = os.environ.get('DATABENTO_API_KEY') or (KEY_FILE.read_text().strip() if KEY_FILE.exists() else '')
    if not value.startswith('db-'):
        raise SystemExit('没有找到 Databento API key：把它写进 data/databento-key.txt（一行，以 db- 开头），不要提交到 git，也不要发给别人')
    return value


def call(method, params, post=False, raw=False):
    auth = 'Basic ' + base64.b64encode((key() + ':').encode()).decode()
    data = urllib.parse.urlencode(params).encode()
    url = BASE + method + ('' if post else '?' + data.decode())
    req = urllib.request.Request(url, data=data if post else None, headers={'Authorization': auth})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            body = r.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors='replace')[:300]
        raise SystemExit(f'Databento 返回 HTTP {exc.code}：{detail}') from None
    return body if raw else json.loads(body)


def side_mix(text):
    """Share of trades and of volume by aggressor side in a trades CSV (Databento column names)."""
    rows = list(csv.DictReader(io.StringIO(text)))
    count, volume = {'B': 0, 'A': 0, 'N': 0}, {'B': 0.0, 'A': 0.0, 'N': 0.0}
    for r in rows:
        side = r.get('side', 'N') if r.get('side') in count else 'N'
        count[side] += 1
        volume[side] += float(r.get('size') or 0)
    n, v = len(rows), sum(volume.values())
    return dict(trades=n, volume=v, count={k: c / n if n else 0 for k, c in count.items()},
                share={k: x / v if v else 0 for k, x in volume.items()})


def main(argv=None):
    ap = argparse.ArgumentParser(description='Databento 探测：先看免费元数据，再决定买不买')
    ap.add_argument('command', choices=('datasets', 'schemas', 'range', 'cost', 'sample'))
    ap.add_argument('dataset', nargs='?')
    ap.add_argument('symbol', nargs='?')
    ap.add_argument('start', nargs='?')
    ap.add_argument('end', nargs='?')
    ap.add_argument('--schema', default='trades')
    ap.add_argument('--max-cost', type=float, default=.5)
    ap.add_argument('--yes', action='store_true', help='确实要买这段数据（会从额度或账单里扣费）')
    a = ap.parse_args(argv)
    if a.command == 'datasets':
        names = call('metadata.list_datasets', {})
        print('\n'.join(n for n in names if n.startswith(US_PREFIXES)) or '（没有美股数据集）')
        return
    if not a.dataset:
        raise SystemExit('需要数据集代码，例如 EQUS.MINI')
    if a.command == 'schemas':
        print('\n'.join(call('metadata.list_schemas', {'dataset': a.dataset})))
        return
    if a.command == 'range':
        print(json.dumps(call('metadata.get_dataset_range', {'dataset': a.dataset}), ensure_ascii=False, indent=1))
        return
    if not (a.symbol and a.start and a.end):
        raise SystemExit('需要 标的 起 止（UTC，例如 2026-11-24T15:00 2026-11-24T15:05）')
    query = {'dataset': a.dataset, 'symbols': a.symbol, 'schema': a.schema, 'start': a.start, 'end': a.end,
             'stype_in': 'raw_symbol'}
    cost = float(call('metadata.get_cost', query))
    print(f'估价 ${cost:.4f}（{a.dataset} {a.symbol} {a.schema} {a.start} → {a.end}）')
    if a.command == 'cost':
        return
    if cost > a.max_cost:
        raise SystemExit(f'估价高于上限 ${a.max_cost:.2f}，没有下载；缩短时间段或提高 --max-cost')
    if not a.yes:
        raise SystemExit('没有下载：确认要买这段数据时加 --yes')
    text = call('timeseries.get_range', dict(query, encoding='csv', pretty_px='true', pretty_ts='true',
                                              map_symbols='true', compression='none'), post=True, raw=True).decode()
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"{a.dataset}_{a.symbol}_{a.schema}_{a.start}_{a.end}.csv".replace(':', '')
    path.write_text(text)
    mix = side_mix(text)
    print(f"已保存 {path.relative_to(ROOT)}：{mix['trades']} 笔，{mix['volume']:,.0f} 股")
    for side, label in (('B', '主动买'), ('A', '主动卖'), ('N', '无方向')):
        print(f"  {label}  笔数 {mix['count'][side]:6.1%}  成交量 {mix['share'][side]:6.1%}")
    print('无方向的比例越低，这个数据集越适合做精确足迹；还要和全市场成交量对比，看它覆盖了多少。')


if __name__ == '__main__':
    main(sys.argv[1:])

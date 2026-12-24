# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Public US listing directory and Coinbase USD crypto membership."""
import csv
import datetime as dt
import re
import threading
import time
import urllib.parse
import urllib.request
from collections import Counter
from zoneinfo import ZoneInfo

NASDAQ = 'https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqtraded.txt'
COINBASE = 'https://api.exchange.coinbase.com'
COINGECKO = 'https://api.coingecko.com/api/v3/coins/markets'
SYMBOL = re.compile(r'[A-Z0-9][A-Z0-9.\-]{0,19}\Z')
ETF_RISK = re.compile(r'\b(?:Ultra\w*|inverse|bear|[2-9]x|[123]00%|geared|short (?!term|duration|maturity|treasury|bond))\b', re.I)
# Not common equity: warrants, rights ("Acme Corp - Right"), units, preferreds and the exchange-listed debt
# ("5.10% Subordinated Notes due 2049", "First Mortgage Bonds", STRATS / CorTS trusts). Yahoo usually has no
# chart for them, so they only cost a request and show up as read errors. ADR names that mention "the right
# to receive" stay in: a single "right" counts only at the end of the name.
EXCLUDED = re.compile(r'\b(?:warrants?|rights|units?|preferred|preference|debentures?|(?:senior|subordinated) notes?'
                      r'|notes? due|mortgage bonds?|nextshares|corts|trust securities|strats)\b|\bright\s*$', re.I)
_lock = threading.Lock()
_memory = {}
_members = {}
_refresh_after = {}

def excluded(name):
    return bool(EXCLUDED.search(name or ''))


def parse_directory(raw):
    lines = raw.splitlines()
    trailer = lines[-1].split('|')[0].strip()
    stamp = dt.datetime.strptime(trailer, 'File Creation Time: %m%d%Y%H:%M')
    asof = stamp.replace(tzinfo=ZoneInfo('America/New_York')).timestamp()
    assets = {}
    for row in csv.DictReader(lines[:-1], delimiter='|'):
        symbol = row['Symbol']
        name = row['Security Name']
        if not SYMBOL.fullmatch(symbol) or row['Test Issue'] != 'N':
            continue
        etf = row['ETF'] == 'Y'
        if not etf and (excluded(name) or row.get('NextShares') == 'Y'):
            continue
        # Yahoo uses a hyphen for US share classes, e.g. BRK.B -> BRK-B.
        assets[symbol] = dict(
            symbol=symbol, name=name, asset='etf' if etf else 'stock',
            venue=row['Listing Exchange'], review=bool(etf and ETF_RISK.search(name)),
        )
    if not assets:
        raise ValueError('证券目录为空')
    return dict(items=list(assets.values()), asof=asof, source='Nasdaq Trader')

def fetch_us():
    with urllib.request.urlopen(NASDAQ, timeout=12) as response:
        result = parse_directory(response.read(5_000_000).decode('utf-8-sig'))
    if len(result['items']) < 1000:
        raise ValueError('证券目录未完整返回')
    return result

def fetch_crypto():
    from market import get_json
    pairs = {
        p['base_currency']: p['id']
        for p in get_json(COINBASE + '/products')
        if p.get('quote_currency') == 'USD' and p.get('status') == 'online'
        and not any(p.get(flag) for flag in ('trading_disabled', 'cancel_only', 'post_only', 'limit_only', 'auction_mode'))
    }
    def markets(**params):
        return get_json(COINGECKO + '?' + urllib.parse.urlencode(
            dict(vs_currency='usd', order='market_cap_desc', per_page=250, page=1, **params)))

    excluded = set()
    for category in ('stablecoins', 'wrapped-tokens'):
        excluded.update(x['id'] for x in markets(category=category))
    ranked = markets()
    counts = Counter(x['symbol'].upper() for x in ranked if x['id'] not in excluded)
    items = []
    for coin in sorted(ranked, key=lambda record: record.get('market_cap') or 0, reverse=True):
        code = coin['symbol'].upper()
        symbol = pairs.get(code, '')
        if not SYMBOL.fullmatch(symbol) or coin['id'] in excluded or counts[code] != 1:
            continue
        if not coin.get('market_cap') or not coin.get('market_cap_rank'):
            continue
        items.append(dict(symbol=symbol, name=coin['name'], asset='crypto',
                          market_cap=coin['market_cap'], rank=coin['market_cap_rank']))
        if len(items) == 30:
            break
    if len(items) != 30:
        raise ValueError('可核对的现货市值名单不足 30 个')
    return dict(items=items, asof=time.time(), source='Coinbase Exchange + CoinGecko')

def directory(kind):
    from market import cached, UNIVERSE
    if kind not in ('us', 'crypto'):
        raise ValueError('未知目录')
    ttl = 3600 if kind == 'us' else 12 * 3600
    key = 'directory:v2:' + kind
    with _lock:
        now = time.time()
        if kind in _memory and now < _refresh_after[kind]:
            return _memory[kind]
        try:
            value, fetched, error = cached(key, ttl, fetch_us if kind == 'us' else fetch_crypto)
        except ValueError as exc:
            value = dict(items=[], asof=None, source='内置关注池')
            fetched, error = None, str(exc)
        # Filter again on read: a directory cached under an older rule must not wait for its refresh.
        items = {x['symbol']: x for x in value['items'] if x.get('asset') != 'stock' or not excluded(x.get('name'))}
        for seed in UNIVERSE:
            if (seed['asset'] == 'crypto') == (kind == 'crypto'):
                items.setdefault(seed['symbol'], seed)
        value = dict(value, items=list(items.values()), fetched_at=fetched, error=error,
                     fallback=fetched is None, listed=len(value['items']))
        _members[kind] = items
        _memory[kind] = value
        _refresh_after[kind] = now + (90 if error else ttl - max(0, now - fetched))
        return value

def find(symbol):
    from market import UNIVERSE
    if not isinstance(symbol, str) or not SYMBOL.fullmatch(symbol):
        return None
    for item in UNIVERSE:
        if item['symbol'] == symbol:
            return item
    kind = 'crypto' if symbol.endswith('-USD') else 'us'
    items = _members.get(kind)
    if items is None:
        directory(kind)
        items = _members[kind]
    return items.get(symbol)

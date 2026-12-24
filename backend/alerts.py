# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Reference-price alerts, checked by the server so they work with every page closed and on every device.

An alert holds a symbol's reference stop and optional target from the overview plan. The server checks
each watching alert every CHECK seconds against market.ticker (Coinbase for crypto, the delayed Yahoo
quote for US symbols) and marks it hit when a fresh quote is at or past a level. A hit is written once,
shown on every device that opens the app, and announced as a macOS notification on the Mac running the
server. Nothing here places or changes orders.
"""
import json
import subprocess
import sys
import threading
import time
import uuid
from contextlib import closing

import market

CHECK = 20                     # seconds between passes
FRESH = {'crypto': 90, 'us': 300}  # oldest quote that may trigger; the US quote is delayed and cached 2 min
KEEP = 200                     # alerts kept, newest first
STATUS = {'watching': '等待触发', 'stop': '触及止损', 'target': '触及止盈'}
STATE = dict(last_run=None, error=None)
_lock = threading.Lock()


def init():
    with closing(market.db()) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS price_alerts(id TEXT PRIMARY KEY, created REAL, payload TEXT)')


def _rows():
    with closing(market.db()) as db:
        return [json.loads(r[0]) for r in db.execute('SELECT payload FROM price_alerts ORDER BY created DESC')]


def _save(alert):
    with closing(market.db()) as db, db:
        db.execute('INSERT OR REPLACE INTO price_alerts VALUES(?,?,?)', (alert['id'], alert['created'], json.dumps(alert)))


def _number(value, label, positive=True):
    try:
        x = float(value)
    except (TypeError, ValueError):
        raise ValueError(label + '须为数字') from None
    if x != x or x in (float('inf'), float('-inf')) or (positive and x <= 0):
        raise ValueError(label + '须为正数')
    return x


def listing():
    return dict(alerts=_rows(), status=STATUS, check_seconds=CHECK, fresh_seconds=FRESH,
                last_run=STATE['last_run'], error=STATE['error'])


def create(body, now=None):
    """One watching alert per symbol: a new one replaces the symbol's watching alert."""
    symbol = str(body.get('symbol') or '')
    item = market.find(symbol)
    if not item:
        raise ValueError('未知标的')
    stop = _number(body.get('stop'), '参考止损')
    target = None if body.get('target') in (None, '') else _number(body.get('target'), '参考止盈')
    if target is not None and target <= stop:
        raise ValueError('参考止盈须高于参考止损')
    created = float(body.get('created') or now or time.time())
    alert = dict(id=str(body.get('id') or uuid.uuid4().hex[:12])[:40], symbol=symbol, asset=item['asset'],
                 stop=stop, target=target, horizon=str(body.get('horizon') or '')[:20], created=created,
                 status='watching', hit_price=None, hit_time=None, last_price=None, last_quote_at=None)
    with _lock:
        rows = _rows()
        with closing(market.db()) as db, db:
            for old in rows:
                if old['symbol'] == symbol and old['status'] == 'watching':
                    db.execute('DELETE FROM price_alerts WHERE id=?', (old['id'],))
            db.execute('INSERT OR REPLACE INTO price_alerts VALUES(?,?,?)', (alert['id'], created, json.dumps(alert)))
            db.execute('DELETE FROM price_alerts WHERE id NOT IN (SELECT id FROM price_alerts ORDER BY created DESC LIMIT ?)',
                       (KEEP,))
    return listing()


def import_local(items):
    """Alerts kept in a browser's storage before 2026-12-02; hits keep their status, duplicates are skipped."""
    if not isinstance(items, list) or len(items) > KEEP:
        raise ValueError('导入格式无效')
    known = {a['id'] for a in _rows()}
    added = 0
    for x in items:
        if not isinstance(x, dict) or str(x.get('id')) in known:
            continue
        try:
            if x.get('status') == 'watching':
                create(x)
            else:
                alert = dict(id=str(x['id'])[:40], symbol=str(x['symbol']), asset=(market.find(x['symbol']) or {}).get('asset'),
                             stop=_number(x['stop'], '参考止损'), target=None if x.get('target') is None else float(x['target']),
                             horizon=str(x.get('horizon') or '')[:20], created=float(x.get('created') or time.time()),
                             status=x['status'] if x['status'] in STATUS else 'watching',
                             hit_price=x.get('hit_price'), hit_time=x.get('hit_time'), last_price=None, last_quote_at=None)
                _save(alert)
            added += 1
        except (KeyError, TypeError, ValueError):
            continue
    return dict(listing(), imported=added)


def delete(ident):
    with _lock, closing(market.db()) as db, db:
        db.execute('DELETE FROM price_alerts WHERE id=?', (str(ident),))
    return listing()


def crossed(alert, price):
    if price <= alert['stop']:
        return 'stop'
    if alert['target'] is not None and price >= alert['target']:
        return 'target'
    return None


def check(now=None, quote=None, announce=None):
    """One pass over the watching alerts; returns the alerts that were hit in this pass."""
    now = now or time.time()
    quote = quote or market.ticker
    announce = announce or notify
    hits = []
    with _lock:
        for alert in _rows():
            if alert['status'] != 'watching':
                continue
            try:
                q = quote(alert['symbol'])
            except ValueError:
                continue
            price, at = q.get('price'), q.get('time')
            fresh = FRESH['crypto' if alert.get('asset') == 'crypto' else 'us']
            if q.get('stale') or not isinstance(price, (int, float)) or not isinstance(at, (int, float)) \
                    or price <= 0 or now - at > fresh:
                continue
            alert.update(last_price=price, last_quote_at=at)
            side = crossed(alert, price)
            if side:
                alert.update(status=side, hit_price=price, hit_time=now)
                hits.append(alert)
            _save(alert)
    for alert in hits:
        label = '止损' if alert['status'] == 'stop' else '止盈'
        level = alert['stop'] if alert['status'] == 'stop' else alert['target']
        announce(f"{alert['symbol']} 现价 {alert['hit_price']:,.2f}，触及参考{label} {level:,.2f}。请人工复核，不会自动下单。")
    return hits


def notify(message, title='Vernier 价格提醒'):
    """macOS notification on the Mac running the server; best effort, text passed as arguments."""
    if sys.platform != 'darwin':
        return
    try:
        subprocess.run(['/usr/bin/osascript', '-e', 'on run argv', '-e',
                        'display notification (item 1 of argv) with title (item 2 of argv) sound name "Glass"',
                        '-e', 'end run', message, title], timeout=5, capture_output=True)
    except (OSError, subprocess.SubprocessError):
        pass


def run(stop):
    while not stop.is_set():
        try:
            check()
            STATE.update(last_run=time.time(), error=None)
        except Exception as exc:  # keep checking after a bad pass; show the reason on the page
            STATE.update(last_run=time.time(), error=f'{type(exc).__name__}: {exc}'[:200])
        stop.wait(CHECK)


init()

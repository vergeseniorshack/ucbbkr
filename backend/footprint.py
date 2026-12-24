# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Volume footprint: volume at price for each chart candle, split into aggressive buys and sells.

How exact a candle is depends on what public data can prove, and every candle says which applies:

trades  Coinbase public matches carry the taker side. The default-list crypto pairs are recorded from the
        websocket (trade_stream.mjs) and backfilled from REST into minute cells in data/footprint.sqlite.
        A candle is exact only when the stored trade ids provably have no hole across it: one
        id-contiguous run from the last trade before the candle to a trade after its end (or to a
        heartbeat-confirmed id published after its end). Price levels and sides are then exact.
bars    Everything else is rebuilt from the finest public sub-candles that still exist: Coinbase
        1m / 5m / 15m / 1h, Yahoo 1m (last 30 days), 5m (60 days), 60m (2 years). Each sub-candle's volume is
        spread evenly over its high-low range, and its side follows the sub-candle's direction (close vs open,
        then vs the previous close, else split). Volume at price is approximate; buy / sell is an estimate.
        US equities have no free trade-by-trade feed with a side, so they are always in this class.
"""
import datetime as dt
import json
import math
import sqlite3
import subprocess
import threading
import time
from collections import OrderedDict, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import market
from us_sessions import NY, bounds

DB = market.DATA / 'footprint.sqlite'
RECORDED = tuple(x['symbol'] for x in market.UNIVERSE if x['asset'] == 'crypto')
BACKFILL_HOURS = {'BTC-USD': 12, 'ETH-USD': 48, 'SOL-USD': 48}
DEFAULT_BACKFILL_HOURS = 72
KEEP_DAYS = 120
MAX_CANDLES = 160
FLUSH = 5            # seconds between recorder writes
NEIGHBOUR = 2 * 86400  # how far to look for the last trade before / first trade after a candle
TICK_BPS = 2e-4      # stored price grid for recorded trades, about 2 bps of the first price seen

# Sub-candle sources: name -> (seconds, request span, how far back the provider still serves it)
COINBASE_SUB = {'1h': 60, '4h': 300, '1d': 900, '1w': 3600}
YAHOO_SUB = {'1m': (60, 7 * 86400, 29 * 86400), '5m': (300, 30 * 86400, 59 * 86400),
             '60m': (3600, 180 * 86400, 729 * 86400)}
YAHOO_ORDER = {'1h': ('1m', '5m'), '4h': ('1m', '5m'), '1d': ('1m', '5m', '60m'), '1w': ('1m', '5m', '60m')}
SOURCE_LABEL = {60: '1m', 300: '5m', 900: '15m', 3600: '1h'}

LOCK = threading.Lock()
_cache = OrderedDict()   # completed candle results


def db():
    c = sqlite3.connect(str(DB), timeout=20)
    c.execute('PRAGMA journal_mode=WAL')
    c.execute('PRAGMA busy_timeout=20000')
    return c


def init():
    with closing(db()) as c, c:
        c.execute('CREATE TABLE IF NOT EXISTS trade_minutes(symbol TEXT, minute INTEGER, segs TEXT, cells TEXT, '
                  'count INTEGER, PRIMARY KEY(symbol, minute))')
        c.execute('CREATE TABLE IF NOT EXISTS ticks(symbol TEXT PRIMARY KEY, tick REAL)')


# ---- numbers -----------------------------------------------------------------------------------
def _clean(x):
    return float(f'{x:.12g}')


def nice_down(x):
    e = 10 ** math.floor(math.log10(x))
    m = x / e
    return _clean((5 if m >= 5 else 2 if m >= 2 else 1) * e)


def nice_up(x):
    e = 10 ** math.floor(math.log10(x))
    m = x / e
    return _clean((1 if m <= 1 + 1e-9 else 2 if m <= 2 + 1e-9 else 5 if m <= 5 + 1e-9 else 10) * e)


def level(price, step):
    return math.floor(price / step + 1e-9)


def merge_segs(segs):
    out = []
    for a, b in sorted(segs):
        if out and a <= out[-1][1] + 1:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def _inside(segs, i):
    return any(a <= i <= b for a, b in segs)


# ---- trade store -------------------------------------------------------------------------------
def tick_of(symbol, c=None):
    own = c is None
    c = c or db()
    try:
        row = c.execute('SELECT tick FROM ticks WHERE symbol=?', (symbol,)).fetchone()
        return row[0] if row else None
    finally:
        if own:
            c.close()


def ingest(symbol, trades):
    """Store trades (id, time_s, price, size, 'b' | 's'); ids already stored are ignored. Returns how many were new."""
    trades = list(trades)
    if not trades:
        return 0
    by_minute = defaultdict(list)
    for t in trades:
        by_minute[int(t[1] // 60 * 60)].append(t)
    added = 0
    with LOCK, closing(db()) as c, c:
        tick = tick_of(symbol, c)
        if tick is None:
            tick = nice_down(trades[0][2] * TICK_BPS)
            c.execute('INSERT INTO ticks VALUES(?,?)', (symbol, tick))
        for minute, rows in by_minute.items():
            old = c.execute('SELECT segs, cells, count FROM trade_minutes WHERE symbol=? AND minute=?',
                            (symbol, minute)).fetchone()
            segs, cells, count = (json.loads(old[0]), json.loads(old[1]), old[2]) if old else ([], {}, 0)
            fresh = []
            for tid, _, price, size, side in sorted(rows):
                if (fresh and tid == fresh[-1]) or _inside(segs, tid):
                    continue
                fresh.append(tid)
                cell = cells.setdefault(str(level(price, tick)), [0.0, 0.0])
                cell[0 if side == 'b' else 1] += size
            if not fresh:
                continue
            segs = merge_segs(segs + [[i, i] for i in fresh])
            cells = {k: [round(v[0], 10), round(v[1], 10)] for k, v in cells.items()}
            c.execute('INSERT OR REPLACE INTO trade_minutes VALUES(?,?,?,?,?)',
                      (symbol, minute, json.dumps(segs), json.dumps(cells, separators=(',', ':')), count + len(fresh)))
            added += len(fresh)
    return added


def proven(prev, window, after, verified=None):
    """True when stored ids run without a hole from the last trade before a window to proof past its end.

    prev / window / after: id segments of the last minute row before, the rows inside and the first row
    after the window. verified: a heartbeat id published after the window ended (every trade up to it exists).
    Trade ids grow with time, so a single contiguous run covering both ends holds every trade in between.
    """
    if not prev:
        return False
    start = max(b for _, b in prev)
    run = next((s for s in merge_segs(prev + window + (after or [])) if s[0] <= start <= s[1]), None)
    ends = ([min(a for a, _ in after)] if after else []) + ([verified] if verified is not None else [])
    return bool(run) and any(run[0] <= e <= run[1] and e >= start for e in ends)


def exact_cells(symbol, t0, t1, c, verified=None):
    """{tick level: [buy, sell]} and trade count for [t0, t1) when provably complete, else None."""
    rows = c.execute('SELECT segs, cells, count FROM trade_minutes WHERE symbol=? AND minute>=? AND minute<? '
                     'ORDER BY minute', (symbol, t0, t1)).fetchall()
    before = c.execute('SELECT segs FROM trade_minutes WHERE symbol=? AND minute<? AND minute>=? '
                       'ORDER BY minute DESC LIMIT 1', (symbol, t0, t0 - NEIGHBOUR)).fetchone()
    after = c.execute('SELECT segs FROM trade_minutes WHERE symbol=? AND minute>=? AND minute<? '
                      'ORDER BY minute LIMIT 1', (symbol, t1, t1 + NEIGHBOUR)).fetchone()
    window = [s for r in rows for s in json.loads(r[0])]
    ok = proven(json.loads(before[0]) if before else None, window, json.loads(after[0]) if after else None,
                verified[0] if verified and verified[1] >= t1 else None)
    if not ok:
        return None
    cells = defaultdict(lambda: [0.0, 0.0])
    for _, raw, _ in rows:
        for k, (buy, sell) in json.loads(raw).items():
            cell = cells[int(k)]
            cell[0] += buy
            cell[1] += sell
    return cells, sum(r[2] for r in rows)


def chain_start(symbol, since):
    """(first id, minute) of the stored run that holds the newest trade; None when nothing is stored."""
    with closing(db()) as c:
        rows = c.execute('SELECT minute, segs FROM trade_minutes WHERE symbol=? AND minute>=? ORDER BY minute',
                         (symbol, since)).fetchall()
    pieces = sorted((a, b, minute) for minute, raw in rows for a, b in json.loads(raw))
    if not pieces:
        return None
    runs = []
    for a, b, minute in pieces:
        if runs and a <= runs[-1][1] + 1:
            runs[-1][1] = max(runs[-1][1], b)
        else:
            runs.append([a, b, minute])
    return runs[-1][0], runs[-1][2]


def prune(now=None):
    cutoff = (now or time.time()) - KEEP_DAYS * 86400
    with LOCK, closing(db()) as c, c:
        c.execute('DELETE FROM trade_minutes WHERE minute<?', (cutoff,))


# ---- recorder ----------------------------------------------------------------------------------
def _iso(value):
    return dt.datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp()


class Recorder:
    """Keeps trade_stream.mjs running for RECORDED and writes its trades every FLUSH seconds."""

    def __init__(self, symbols=RECORDED):
        self.symbols = tuple(symbols)
        self.stop = threading.Event()
        self.state = 'idle'
        self.started = None
        self.heartbeat = {}      # symbol -> (last trade id, time) published by Coinbase
        self.pending = defaultdict(list)
        self.error = None
        self.threads = []
        self.process = None

    def status(self, symbol):
        beat = self.heartbeat.get(symbol)
        return dict(state=self.state, started=self.started, recorded=symbol in self.symbols,
                    heartbeat=beat[1] if beat else None, error=self.error)

    def verified(self, symbol):
        """Latest heartbeat (id, time). It proves an end only once the stored run reaches that id."""
        return self.heartbeat.get(symbol)

    def close(self):
        self.stop.set()
        process = self.process
        if process and process.poll() is None:
            process.terminate()

    def start(self):
        if self.threads or not self.symbols:
            return
        init()
        self.threads = [threading.Thread(target=self._run, daemon=True, name='vernier-footprint-stream'),
                        threading.Thread(target=self._backfill_loop, daemon=True, name='vernier-footprint-backfill')]
        for t in self.threads:
            t.start()

    def _flush(self):
        for symbol in list(self.pending):
            batch, self.pending[symbol] = self.pending[symbol], []
            try:
                ingest(symbol, batch)
            except sqlite3.Error as exc:
                self.error = '写入失败：' + str(exc)

    def _run(self):
        script = Path(__file__).with_name('trade_stream.mjs')
        while not self.stop.is_set():
            try:
                with subprocess.Popen(['node', str(script), *self.symbols], stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, text=True) as process:
                    self.process = process
                    self.started = self.started or time.time()
                    last = time.time()
                    for line in process.stdout:
                        if self.stop.is_set():
                            break
                        try:
                            row = json.loads(line)
                        except ValueError:
                            continue
                        kind = row[0]
                        if kind == 't':
                            _, symbol, tid, ms, price, size, side = row
                            self.pending[symbol].append((tid, ms / 1000, price, size, side))
                        elif kind == 'h':
                            _, symbol, tid, ms = row
                            self.heartbeat[symbol] = (tid, ms / 1000)
                        elif kind == 's':
                            self.state = row[1]
                        if time.time() - last >= FLUSH:
                            self._flush()
                            last = time.time()
                    self._flush()
                    if process.poll() is None:
                        process.terminate()
            except OSError as exc:
                self.state, self.error = 'error', str(exc)
            if not self.stop.wait(10):
                self.state = 'restarting'

    def _backfill_loop(self):
        if self.stop.wait(20):
            return
        while not self.stop.is_set():
            for symbol in sorted(self.symbols, key=lambda s: BACKFILL_HOURS.get(s, DEFAULT_BACKFILL_HOURS) * -1):
                try:
                    backfill(symbol, BACKFILL_HOURS.get(symbol, DEFAULT_BACKFILL_HOURS), self.stop)
                except (ValueError, OSError, KeyError, sqlite3.Error) as exc:
                    self.error = f'{symbol} 补抓失败：{exc}'
            try:
                prune()
            except sqlite3.Error:
                pass
            if self.stop.wait(1800):
                return


def backfill(symbol, hours, stop, budget=2500, fetch=None):
    """Walk Coinbase REST trades backwards from the newest stored run until it reaches `hours` ago."""
    fetch = fetch or (lambda cursor: market.get_json(
        f'https://api.exchange.coinbase.com/products/{symbol}/trades?limit=1000&after={cursor}'))
    horizon = time.time() - hours * 3600
    cursor = None
    for _ in range(budget):
        if stop.is_set():
            return
        if cursor is None:
            head = chain_start(symbol, horizon - 3600)
            if head is None or head[1] <= horizon:
                return
            cursor = head[0]
        page = fetch(cursor)
        if not page:
            return
        trades = [(int(r['trade_id']), _iso(r['time']), float(r['price']), float(r['size']),
                   'b' if r['side'] == 'sell' else 's') for r in page]
        added = ingest(symbol, trades)
        oldest = min(trades)
        if oldest[1] <= horizon:
            return
        # Touching stored ids means this run now joins an older one: continue from that run's start.
        cursor = None if added < len(trades) else oldest[0]
        stop.wait(.25)


RECORDER = Recorder()


# ---- sub-candles -------------------------------------------------------------------------------
def coinbase_block(symbol, seconds, start, now):
    end = start + 300 * seconds

    def fetch():
        q = f'granularity={seconds}&start={dt.datetime.fromtimestamp(start, dt.timezone.utc).isoformat()}' \
            f'&end={dt.datetime.fromtimestamp(end - seconds, dt.timezone.utc).isoformat()}'
        rows = market.get_json(f'https://api.exchange.coinbase.com/products/{symbol}/candles?{q}')
        if not isinstance(rows, list):
            raise ValueError('Coinbase 数据异常')
        return sorted([dict(time=int(t), open=float(o), high=float(h), low=float(l), close=float(c), volume=float(v))
                       for t, l, h, o, c, v in rows if start <= t < end and t + seconds <= now],
                      key=lambda b: b['time'])
    done = end + 120 < now
    value, _, _ = market.cached(f'fp:cb:{symbol}:{seconds}:{start}', 30 * 86400 if done else 60, fetch)
    return value


def yahoo_block(symbol, name, start, now):
    seconds, span, keep = YAHOO_SUB[name]
    end = start + span
    lo, hi = max(start, int(now - keep)), min(end, int(now))
    if lo >= hi:
        return []

    def fetch():
        url = (f'https://query1.finance.yahoo.com/v8/finance/chart/{symbol.replace(".", "-")}'
               f'?interval={name}&period1={lo}&period2={hi}&includePrePost=false')
        data = market.get_json(url)
        result = (data.get('chart') or {}).get('result')
        if not result:
            raise ValueError('Yahoo 无有效结果')
        q = result[0]['indicators']['quote'][0]
        out = []
        for i, t in enumerate(result[0].get('timestamp') or []):
            if t + seconds > now:
                continue
            try:
                bar = {k: float(q[k][i]) for k in ('open', 'high', 'low', 'close', 'volume')}
            except (TypeError, IndexError, KeyError):
                continue
            if bar['high'] >= bar['low'] > 0:
                out.append(dict(bar, time=int(t)))
        return out
    done = end + 3600 < now
    value, _, _ = market.cached(f'fp:yh:{symbol}:{name}:{start}', 30 * 86400 if done else 120, fetch)
    return value


def bucket(t, tf, crypto):
    """The chart candle a time belongs to, matching timeframes.resample and the providers' own bars."""
    if crypto:
        if tf == '1w':
            d = dt.datetime.fromtimestamp(t, dt.timezone.utc).date()
            return d - dt.timedelta(days=d.weekday())
        return t // {'1h': 3600, '4h': 14400, '1d': 86400}[tf]
    d = dt.datetime.fromtimestamp(t, NY).date()
    if tf == '1d':
        return d
    if tf == '1w':
        return d - dt.timedelta(days=d.weekday())
    hours = bounds(d)
    opening = hours[0].timestamp() if hours else dt.datetime.combine(d, dt.time(9, 30), NY).timestamp()
    k = int((t - opening) // 3600)
    return (d, k) if tf == '1h' else (d, 0 if k < 4 else 1)


def candle_span(candle, tf, crypto, following):
    """[start, end) of a chart candle in seconds."""
    t = candle['time']
    if crypto:
        if tf == '1w':
            return t, t + 7 * 86400
        return t, t + {'1h': 3600, '4h': 14400, '1d': 86400}[tf]
    d = dt.datetime.fromtimestamp(t, NY).date()
    hours = bounds(d)
    close = hours[1].timestamp() if hours else t + 6.5 * 3600
    if tf == '1h':
        return t, min(t + 3600, close)
    if tf == '4h':
        return t, close if t >= (hours[0].timestamp() if hours else t) + 4 * 3600 - 1 else min(t + 4 * 3600, close)
    if tf == '1d':
        return t, close
    return t, following if following else close + 4 * 86400


def sub_candles(symbol, tf, crypto, t0, t1, now):
    """(name, seconds, bars) of the finest provider bars covering [t0, t1), or (None, None, [])."""
    if crypto:
        seconds = COINBASE_SUB[tf]
        block = 300 * seconds
        bars = []
        for start in range(int(t0 // block * block), int(t1), block):
            bars += coinbase_block(symbol, seconds, start, now)
        return SOURCE_LABEL[seconds], seconds, [b for b in bars if t0 <= b['time'] < t1]
    for name in YAHOO_ORDER[tf]:
        seconds, span, keep = YAHOO_SUB[name]
        if t0 < now - keep:
            continue
        bars = []
        for start in range(int(t0 // span * span), int(t1), span):
            bars += yahoo_block(symbol, name, start, now)
        return {'60m': '1h'}.get(name, name), seconds, [b for b in bars if t0 <= b['time'] < t1]
    return None, None, []


def calibrate(subs, refs, crypto):
    """Scale US sub-candles so each session hour sums to that hour's 60m volume.

    Yahoo's 1m (and sometimes 5m) volumes can be several times the hourly bar for the same hour, while
    60m and daily bars agree. The minute bars keep their price paths; minutes above 4x the hour's median
    are clipped first so one bad print cannot own the hour. Returns (bars, hours, hours adjusted > 20%).
    """
    if crypto or not refs:
        return subs, 0, 0
    hours = defaultdict(list)
    for b in subs:
        hours[bucket(b['time'], '1h', False)].append(b)
    out, adjusted = [], 0
    for key, group in hours.items():
        ref = refs.get(key)
        if not ref or len(group) < 2:
            out += group
            continue
        vols = sorted(b['volume'] for b in group)
        cap = 4 * vols[len(vols) // 2] if len(group) >= 5 and vols[len(vols) // 2] > 0 else None
        clipped = [min(b['volume'], cap) if cap else b['volume'] for b in group]
        raw, total = sum(b['volume'] for b in group), sum(clipped)
        if raw and not .8 <= raw / ref <= 1.25:
            adjusted += 1
        scale = ref / total if total else 0
        out += [dict(b, volume=v * scale) for b, v in zip(group, clipped)]
    return sorted(out, key=lambda b: b['time']), len(hours), adjusted


def spread(levels, bar, step, previous_close):
    """Add one sub-candle's volume evenly over its range; side by its direction."""
    volume = bar['volume']
    if volume <= 0:
        return
    if bar['close'] > bar['open']:
        f = 1.0
    elif bar['close'] < bar['open']:
        f = 0.0
    elif previous_close is not None and bar['close'] != previous_close:
        f = 1.0 if bar['close'] > previous_close else 0.0
    else:
        f = .5
    low, high = bar['low'], bar['high']
    a, b = level(low, step), level(high, step)
    if b == a or high <= low:
        weights = {a: 1.0}
    else:
        span = high - low
        weights = {}
        for k in range(a, b + 1):
            part = (min(high, (k + 1) * step) - max(low, k * step)) / span
            if part > 0:
                weights[k] = part
    for k, w in weights.items():
        cell = levels[k]
        cell[0] += volume * w * f
        cell[1] += volume * w * (1 - f)


def prefetch(symbol, tf, crypto, spans, now, workers=4):
    """Warm the sub-candle cache for many candles at once; the per-candle pass then reads the cache."""
    jobs = set()
    for t0, t1 in spans:
        t1 = min(t1, now)
        if crypto:
            seconds = COINBASE_SUB[tf]
            block = 300 * seconds
            jobs.update((coinbase_block, symbol, seconds, s) for s in range(int(t0 // block * block), int(t1), block))
            continue
        for name in YAHOO_ORDER[tf]:
            seconds, span, keep = YAHOO_SUB[name]
            if t0 >= now - keep:
                jobs.update((yahoo_block, symbol, name, s) for s in range(int(t0 // span * span), int(t1), span))
                break
    if len(jobs) < 2:
        return

    def run(job):
        try:
            job[0](*job[1:], now)
        except (ValueError, OSError):
            pass       # the per-candle pass asks again and reports the error on that candle
    with ThreadPoolExecutor(workers) as pool:
        list(pool.map(run, sorted(jobs, key=lambda j: j[3])))


# ---- assembly ----------------------------------------------------------------------------------
def choose_step(candles, rows, tick=None):
    ranges = sorted(c['high'] - c['low'] for c in candles if c['high'] > c['low'])
    middle = ranges[len(ranges) // 2] if ranges else (candles[-1]['close'] * .01 if candles else 1)
    step = nice_up(max(middle / max(4, min(rows, 60)), 1e-8))
    if tick:
        step = _clean(max(1, round(step / tick)) * tick)
    return step


def _pack(cells, step, extra):
    levels = sorted((k, v) for k, v in cells.items() if v[0] > 0 or v[1] > 0)
    buy = sum(v[0] for _, v in levels)
    sell = sum(v[1] for _, v in levels)
    poc = max(levels, key=lambda kv: kv[1][0] + kv[1][1])[0] if levels else None
    return dict(extra, levels=[[_clean(k * step), round(v[0], 8), round(v[1], 8)] for k, v in levels],
                buy=round(buy, 8), sell=round(sell, 8), poc=None if poc is None else _clean(poc * step))


def build(symbol, tf, candles, crypto, rows=16, step=None, forming=None, now=None, recorder=RECORDER):
    """Footprints for chart candles (dicts with time / open / high / low / close / volume), oldest first."""
    now = now or time.time()
    candles = sorted(candles, key=lambda b: b['time'])[-MAX_CANDLES:]
    recorded = crypto and symbol in recorder.symbols
    tick = tick_of(symbol) if recorded else None
    if step is not None and not (math.isfinite(float(step)) and float(step) > 0):
        raise ValueError('价格步长无效')
    step = float(step) if step else choose_step(candles, max(4, min(int(rows), 60)), tick)
    if not crypto:
        step = max(step, .01)
    if tick:
        step = _clean(max(1, round(step / tick)) * tick)
    out = []
    refs = None
    # Candles the recorder may prove exactly are left out; they rarely need sub-candles.
    todo = [candle_span(c, tf, crypto, candles[i + 1]['time'] if i + 1 < len(candles) else None)
            for i, c in enumerate(candles) if (symbol, tf, c['time'], step) not in _cache]
    prefetch(symbol, tf, crypto, [s for s in todo if not recorded or s[1] < now - 4 * 86400], now)
    conn = db() if recorded else None
    try:
        for i, candle in enumerate(candles):
            following = candles[i + 1]['time'] if i + 1 < len(candles) else None
            t0, t1 = candle_span(candle, tf, crypto, following)
            live = forming is not None and candle['time'] == forming.get('time')
            extra = dict(time=candle['time'], open=candle['open'], high=candle['high'], low=candle['low'],
                         close=candle['close'], bar_volume=candle.get('volume'), forming=live)
            key = (symbol, tf, candle['time'], step)
            if not live and key in _cache:
                out.append(_cache[key])
                continue
            result = None
            if recorded and tick:
                # A forming candle is read up to the last whole minute; that minute's row or a later
                # heartbeat proves its end.
                end = min(t1, now // 60 * 60) if live else t1
                found = exact_cells(symbol, t0, end, conn, recorder.verified(symbol)) if end > t0 else None
                if found:
                    cells, count = found
                    m = max(1, round(step / tick))
                    merged = defaultdict(lambda: [0.0, 0.0])
                    for k, (buy, sell) in cells.items():
                        cell = merged[k // m]
                        cell[0] += buy
                        cell[1] += sell
                    result = _pack(merged, step, dict(extra, source='trades', exact=True, trades=count))
            if result is None:
                try:
                    name, seconds, subs = sub_candles(symbol, tf, crypto, t0, min(t1, now), now)
                except ValueError as exc:
                    name, seconds, subs = None, None, []
                    extra['error'] = str(exc)
                hours = adjusted = 0
                if subs and not crypto and seconds < 3600:
                    if refs is None:
                        try:
                            hourly = market.history(symbol, '1h')['bars']
                        except ValueError:
                            hourly = []
                        refs = {bucket(b['time'], '1h', False): b['volume'] for b in hourly}
                    subs, hours, adjusted = calibrate(subs, refs, crypto)
                if subs:
                    levels = defaultdict(lambda: [0.0, 0.0])
                    previous = None
                    for b in subs:
                        if bucket(b['time'], tf, crypto) != bucket(candle['time'], tf, crypto):
                            continue
                        spread(levels, b, step, previous)
                        previous = b['close']
                    result = _pack(levels, step, dict(extra, source=name, exact=False, subs=len(subs),
                                                      hours=hours, adjusted=adjusted))
                else:
                    result = dict(extra, source=None, exact=False, levels=[], buy=0, sell=0, poc=None)
            complete = not live and result['source'] is not None and t1 + 300 < now
            if complete and (result['exact'] or not recorded):
                _cache[key] = result
                while len(_cache) > 4000:
                    _cache.popitem(last=False)
            out.append(result)
    finally:
        if conn:
            conn.close()
    unit = symbol.split('-')[0] if crypto else '股'
    return dict(symbol=symbol, tf=tf, step=step, tick=tick, unit=unit, candles=out,
                recorder=recorder.status(symbol) if crypto else None)


init()

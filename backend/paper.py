# free signals: https://194-242-56-10.sslip.io/m/gh
"""Forward-only paper accounts (模拟盘): one fixed pool, one app rule, shared cash.

An account trades only sessions that open after it was created. Each settled close produces the
orders for the next open, and fills follow strategy.backtest: entries and signal / time exits at
the next open, a gap through the stop fills at that open, a bar touching both stop and target
counts the stop, fees and slippage on every fill. Leverage above 1x lets gross exposure exceed
equity; the borrowed cash accrues interest per calendar day. Fractional shares; no broker.
With leverage_mode 'regime' the gross cap follows the market environment read at each close
(backend/regime.py): tailwind = the account's leverage, neutral = 1x, headwind = 0.5x. The cap
limits new entries only; open positions keep their own stops and exits.
"""
import datetime as dt
import json
import hashlib
import math
import threading
import time
import uuid
from collections import defaultdict
from contextlib import closing

import market
from divergence import bottom_tags, divergence_events
import range_band
import regime
import risk_exposure
from control_pool import POOLS
from scorecards import daily_rows
from strategy import HORIZONS, STRATEGIES, executable, reward_for, risk_extras, score_factors, signals
from us_sessions import NY, bounds

VERSION = 'paper-2'
HORIZON = 'medium'
SETTLE = 45 * 60   # same delay the close-of-session research queue waits for final daily bars
RETRY = 600        # seconds between automatic attempts while data is not ready
REPLAN_MARGIN = 120  # a plan with missing symbols may be rebuilt until this many seconds before the open
BENCHMARK = 'SPY'
MIN_FILL = 10.0    # dollars; a smaller remaining capacity is logged as skipped, not filled
LOG_KEEP = 250
FIELDS = {
    'capital': (5000, 100, 1e7), 'risk_pct': (1, .1, 3), 'position_cap': (25, 5, 100),
    'leverage': (1, 1, 3), 'margin_rate': (6, 0, 20), 'fee_bps': (10, 0, 200), 'slippage_bps': (5, 0, 200),
    'portfolio_risk_cap': (0, 0, 15), 'sector_cap': (0, 0, 100),
}
RISK_DEFAULTS = dict(allocation='equal_risk', portfolio_risk_cap=2, sector_cap=25)
ALLOCATIONS = {'equal_risk': '同日等风险', 'ranked': '机会分顺序'}
# How an open position counts against the portfolio stop-risk cap. 'mark': price now to the stop, so a
# winner with a fixed stop takes more of the budget the further it runs. 'cost': only the part of the
# stop distance below the entry price, so open profit above cost is not counted as capital at risk.
RISK_BASES = {'mark': '现价到止损', 'cost': '成本价到止损'}
COMPARISONS = {
    'etf-macd': ('ETF · MACD 对照', 'etf', 'macd_zero', 'trend_runner'),
    'stock-aligned': ('美股 · 趋势对齐对照', 'stock', 'trend_aligned', 'trend_runner'),
    'etf-macd-bottom': ('ETF · 一根底背离确认对照', 'etf', 'macd_bottom_runner', 'macd_zero'),
}
POOL_LABELS = {'stock': '美股 60 只', 'etf': 'ETF 15 只'}
MODES = {'fixed': '固定倍数', 'regime': '按市场环境'}
NAMES = {s['id']: s['name'] for s in STRATEGIES}
NAMES['macd_bottom_runner'] = 'MACD 底背离 · 一根确认 · 死叉退出'
# Which limit set an entry's size (also the reason a zero-size entry was skipped).
LIMITS = {'risk_pct': '单笔风险', 'position_cap': '单仓上限', 'portfolio_risk': '组合止损风险上限',
          'sector': '行业上限', 'gross': '总敞口上限', 'cash': '现金'}
# Fixed reason codes for entries that were planned but not bought; capacity skips use a LIMITS code.
# 'plan_incomplete' is kept for logs written before 2026-12-02, when one missing symbol stopped the whole day.
SKIPS = {'no_bar': '当日无可用成交行情', 'min_fill': '分配金额低于 $10 最小成交额',
         'plan_late': '计划未在开盘前冻结', 'plan_incomplete': '计划行情不齐', 'peer_late': '对照组没有按时冻结计划',
         'open_below_stop': '开盘已到达或跌破计划止损',
         'pair_missing': '对照组收盘时缺这只的行情，两侧都不按规则交易'}
LOCK = threading.Lock()        # one advance at a time; also guards stop / delete against a running advance
GUARD = threading.Lock()
RUNNING = set()


def init():
    with closing(market.db()) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS paper_accounts(id TEXT PRIMARY KEY, created REAL, payload TEXT)')
        db.execute('CREATE TABLE IF NOT EXISTS paper_removed(id TEXT PRIMARY KEY, removed REAL, payload TEXT)')


# ---- calendar --------------------------------------------------------------------------------
def _days(day, step):
    for k in range(1, 12):
        other = day + dt.timedelta(days=step * k)
        if bounds(other):
            return other
    raise ValueError('交易日历只覆盖 2026–2028 年')


def opened_session(now):
    """Latest session whose open is at or before `now`; its close may still be ahead."""
    today = now.astimezone(NY).date()
    for k in range(12):
        day = today - dt.timedelta(days=k)
        window = bounds(day)
        if window and window[0] <= now:
            return day
    raise ValueError('交易日历只覆盖 2026–2028 年')


def settled(day, now):
    window = bounds(day)
    return bool(window) and now >= window[1] + dt.timedelta(seconds=SETTLE)


def latest_settled(now):
    day = opened_session(now)
    return day if settled(day, now) else _days(day, -1)


def next_session(day):
    return _days(day, 1)


def sessions_between(first, last):
    """Sessions d with first < d <= last."""
    out, day = [], first
    while day < last:
        day = next_session(day)
        if day <= last:
            out.append(day)
    return out


# ---- storage ---------------------------------------------------------------------------------
def save(acc):
    with closing(market.db()) as db, db:
        db.execute('INSERT OR REPLACE INTO paper_accounts VALUES(?,?,?)',
                   account_row(acc))


def account_row(acc):
    return acc['id'], acc['created'], json.dumps(acc, allow_nan=False)


def load(ident):
    with closing(market.db()) as db:
        row = db.execute('SELECT payload FROM paper_accounts WHERE id=?', (str(ident),)).fetchone()
    if not row:
        raise ValueError('模拟盘不存在')
    return json.loads(row[0])


def all_accounts():
    with closing(market.db()) as db:
        return [json.loads(r[0]) for r in db.execute('SELECT payload FROM paper_accounts ORDER BY created DESC')]


# ---- accounts --------------------------------------------------------------------------------
def setup(body):
    pool = body.get('pool', 'stock')
    strategy = body.get('strategy', 'trend')
    if pool not in POOLS:
        raise ValueError('未知标的池')
    if strategy not in NAMES:
        raise ValueError('未知策略')
    params = {}
    for key, (default, low, high) in FIELDS.items():
        value = float(body.get(key, default))
        if not math.isfinite(value) or not low <= value <= high:
            raise ValueError('参数超出范围：' + key)
        params[key] = value
    mode = body.get('leverage_mode', 'fixed')
    if mode not in MODES:
        raise ValueError('未知杠杆方式')
    if mode == 'regime' and params['leverage'] <= regime.NEUTRAL:
        raise ValueError('按市场环境调杠杆时，顺风倍数需大于 1 倍')
    allocation = body.get('allocation', 'ranked')
    if allocation not in ALLOCATIONS:
        raise ValueError('未知同日信号分配方式')
    basis = body.get('risk_basis', 'mark')
    if basis not in RISK_BASES:
        raise ValueError('未知组合风险计法')
    name = str(body.get('name') or '').strip()
    if len(name) > 40:
        raise ValueError('名称最多 40 个字')
    lev = f"{params['leverage']:g} 倍" if mode == 'fixed' else f"按环境 {regime.HEADWIND:g}–{params['leverage']:g} 倍"
    default = f"{NAMES[strategy]} · {POOL_LABELS.get(pool, pool)} · {lev}"
    return dict(params, pool=pool, strategy=strategy, horizon=HORIZON, leverage_mode=mode,
                allocation=allocation, risk_basis=basis, forward_only=body.get('forward_only') is True), name or default


def new_account(body, now):
    params, name = setup({**RISK_DEFAULTS, **body})
    anchor = opened_session(now).isoformat()
    return dict(id=uuid.uuid4().hex[:12], created=time.time(), version=VERSION, name=name, params=params,
               anchor=anchor, last_processed=anchor, status='active',
               cash=params['capital'], positions={}, pending=None, benchmark=None,
               equity=[], trades=[], log=[], totals=dict(fees=0.0, interest=0.0),
               message=None, last_attempt=None, updated=None)


def create(body, now=None, start=True):
    now = now or dt.datetime.now(NY)
    acc = new_account(body, now)
    save(acc)
    if start:
        launch(acc['id'])
    return public(acc, now)


def start_comparisons(now=None, start=True):
    """Atomically create each missing forward pair. Retrying preserves existing accounts."""
    now = now or dt.datetime.now(NY)
    created = []
    with closing(market.db()) as db, db:
        db.execute('BEGIN IMMEDIATE')
        for key, (name, pool, candidate, baseline) in COMPARISONS.items():
            roles = {'candidate': candidate, 'baseline': baseline}
            ids = {role: f'{key}-{role}' for role in roles}
            if db.execute('SELECT 1 FROM paper_accounts WHERE id IN (?,?)', tuple(ids.values())).fetchone():
                continue
            for role, strategy in roles.items():
                # Match the fixed ETF historical experiment: 10 bp fee + 5 bp slippage per side.
                acc = new_account(dict(name=f'{name} · {NAMES[strategy]}', pool=pool, strategy=strategy,
                                       capital=10000, risk_pct=.5, forward_only=True), now)
                acc.update(id=ids[role], comparison=key, role=role,
                           peer_id=ids['baseline' if role == 'candidate' else 'candidate'])
                created.append(acc)
        db.executemany('INSERT INTO paper_accounts VALUES(?,?,?)', map(account_row, created))
    if start:
        for acc in created:
            launch(acc['id'])
    return list_accounts()


def launch(ident):
    with GUARD:
        if ident in RUNNING:
            return False
        RUNNING.add(ident)

    def work():
        try:
            advance(ident)
        except Exception as exc:  # keep the account readable; surface the reason on the page
            print('模拟盘更新失败：' + str(exc), flush=True)
            try:
                with LOCK:
                    acc = load(ident)
                    acc['message'] = '更新失败：' + str(exc)
                    save(acc)
            except ValueError:
                pass
        finally:
            with GUARD:
                RUNNING.discard(ident)
    threading.Thread(target=work, daemon=True).start()
    return True


def refresh(ident):
    acc = load(ident)
    if acc['status'] != 'active':
        raise ValueError('模拟盘已停止')
    launch(ident)
    return public(load(ident))


def _locked(ident, change):
    if not LOCK.acquire(timeout=3):
        raise ValueError('模拟盘正在更新，请稍后再试')
    try:
        return change(ident)
    finally:
        LOCK.release()


def stop(ident):
    def change(i):
        acc = load(i)
        acc['status'] = 'stopped'
        acc['message'] = '已停止：不再处理新的交易日，持仓保留为最后一次收盘的估值'
        save(acc)
        return public(acc)
    return _locked(ident, change)


def delete(ident):
    def change(i):
        acc = load(i)
        s = summary(acc)
        with closing(market.db()) as db, db:
            if s['sessions']:       # one line stays: deleting the losers would make the survivors look good
                line = dict(name=acc['name'], anchor=acc['anchor'], through=acc['last_processed'], sessions=s['sessions'],
                            return_pct=s['return_pct'], benchmark_return_pct=s['benchmark_return_pct'], closed=s['closed'])
                db.execute('INSERT OR REPLACE INTO paper_removed VALUES(?,?,?)', (i, time.time(), json.dumps(line)))
            db.execute('DELETE FROM paper_accounts WHERE id=?', (i,))
        return {'deleted': i}
    return _locked(ident, change)


def new_readings(acc, target):
    """Return the unconsumed verification timestamps relevant to one frozen book."""
    waiting = acc.get('settlement') or {}
    plan = acc.get('pending') or {}
    missing = waiting.get('missing') or plan.get('missing') or []
    start = min(waiting.get('gaps') or [waiting.get('day') or plan.get('asof')])
    if not start or not missing:
        return {}
    seen = acc.get('quote_updates', {})
    return {day+'|'+s:row['checked'] for (day,s),row in market.quote_states(start,target,missing).items()
            if row['quote'] and row['checked']>seen.get(day+'|'+s,0)}


def run_due(now=None):
    """Advance every active account that is behind; called by the close-of-session queue."""
    now = now or dt.datetime.now(NY)
    target = latest_settled(now).isoformat()
    for acc in all_accounts():
        behind = acc['last_processed'] < target or not acc.get('pending') or replan_due(acc, now)
        if acc['status'] == 'active' and behind and (
                time.time() - (acc.get('last_attempt') or 0) >= RETRY or new_readings(acc,target)):
            with GUARD:
                if acc['id'] in RUNNING:
                    continue
                RUNNING.add(acc['id'])
            try:
                advance(acc['id'], now)
            except Exception as exc:
                print('模拟盘更新失败：' + str(exc), flush=True)
            finally:
                with GUARD:
                    RUNNING.discard(acc['id'])


# ---- data ------------------------------------------------------------------------------------
def load_histories(pool, target, fresh=(), priority=()):
    """Recent daily bars fetched after `target` settled; the evening scans usually leave them cached.

    `fresh`: symbols a retry should fetch again when their cached copy is older than RETRY seconds.
    Any symbol whose copy is stale is asked again under the same RETRY limit.
    """
    ready = (bounds(target)[1] + dt.timedelta(seconds=SETTLE)).timestamp()
    bars, problems = {}, {}
    for symbol in dict.fromkeys([BENCHMARK, *priority, *POOLS[pool]]):
        try:
            h = market.history(symbol, '1d', not_before=ready, ttl=RETRY if symbol in fresh else 20 * 3600)
            if h['stale'] and symbol not in fresh:
                # A copy fetched after the close can still lack that session (the vendor row was not
                # final yet); ask again, at most once per RETRY, instead of trusting it for 20 hours.
                h = market.history(symbol, '1d', not_before=ready, ttl=RETRY)
        except ValueError as exc:
            problems[symbol] = str(exc)
            continue
        if h.get('currency','USD')!='USD':
            problems[symbol] = '行情币种不符'
            continue
        if h['stale']:
            problems[symbol] = h['error'] or '行情过期'
            continue
        bars[symbol] = h['bars']
    return bars, problems


# ---- engine ----------------------------------------------------------------------------------
def paper_signals(series, rule):
    if rule != 'macd_bottom_runner':
        return signals(series, HORIZON, rule)
    flags, features = signals(series, HORIZON, 'macd_zero')
    bottoms = divergence_events(series, features['macd']['hist'], bullish=True)[2]
    for i, (flag, bar) in enumerate(zip(flags, series)):
        flag['enter'] = i >= HORIZONS[HORIZON]['slow'] and i in bottoms and bar['volume'] > 0
        if flag['enter']:
            flag['stop'] = max(1e-6, bar['low'] - flag['atr'])
    return flags, features


def paper_reward(rule):
    return None if rule == 'macd_bottom_runner' else reward_for(rule, HORIZON)


def entry_stop(order, price):
    if order.get('stop') is not None:
        return order['stop']
    return max(1e-6, price - max(order['atr'] * HORIZONS[HORIZON]['atr'], price * .015))


class Book:
    """Signals and bars of one advance, indexed by session date."""

    def __init__(self, acc, bars):
        self.acc, self.p = acc, acc['params']
        self.groups = POOLS[self.p['pool']]
        self.tables = {}
        for symbol in self.groups:
            if symbol not in bars:
                continue
            series = bars[symbol]
            sig, features = paper_signals(series, self.p['strategy'])
            index = {d: i for i, d in enumerate(daily_rows(series, False))}
            self.tables[symbol] = dict(bars=series, sig=sig, features=features, index=index)
        self.warm = HORIZONS[HORIZON]['slow']  # same as strategy.backtest; scores read 0 until slow + 5
        self.env = None  # {date: regime reading} for leverage_mode 'regime'
        self.vix = None  # {date: VIX close} for the display-only range band
        self.show_range = True  # research replays switch the display band off for speed
        self._ranges = {}

    def leverage(self, day):
        """Gross cap for the open after `day` and the environment reading behind it."""
        if self.p.get('leverage_mode', 'fixed') != 'regime':
            return self.p['leverage'], None
        reading = (self.env or {}).get(day)
        if not reading:  # missing environment data never adds borrowing
            return min(regime.NEUTRAL, self.p['leverage']), dict(state='unknown', label='环境数据缺失')
        return regime.multiplier(reading['state'], self.p['leverage']), reading

    def bar(self, symbol, day):
        t = self.tables.get(symbol)
        i = t and t['index'].get(day)
        return None if i is None else t['bars'][i]

    def observe(self, symbol, day):
        """The rule's reading at a settled close, or None when the bar is missing or still warming up."""
        t = self.tables.get(symbol)
        i = t and t['index'].get(day)
        if i is None or i < self.warm or not executable(t['bars'][i]):
            return None
        x = t['sig'][i]
        score = sum(f['points'] for f in score_factors(t['bars'], t['features'], t['sig'], HORIZON, i))
        return dict(enter=bool(x['enter']), exit=bool(x['exit']), atr=x['atr'], score=score,
                    close=t['bars'][i]['close'], **({'stop':x['stop']} if 'stop' in x else {}))

    def range_for(self, symbol, day):
        """Display-only high / low band for the session after `day` (range_band.py); None while warming up."""
        t = self.tables.get(symbol)
        i = t and t['index'].get(day)
        if not self.show_range or i is None:
            return None
        if symbol not in self._ranges:
            # The cached 10-year span warms the model up; the band of a session still uses only prior bars.
            series = market.with_long_history(symbol, '1d', t['bars'])
            out = range_band.bands(series, vix=self.vix, day=lambda b: regime.day_of(b['time']))['by_index']
            self._ranges[symbol] = {b['time']: out[k + 1] for k, b in enumerate(series)}
        band = self._ranges[symbol].get(t['bars'][i]['time'])
        return band and dict(hi=band['hi'], lo=band['lo'], vix=band['vix'])

    def plan(self, day):
        """Orders for the open after `day`, frozen when that close is processed."""
        positions, hold = self.acc['positions'], HORIZONS[HORIZON]['hold']
        entries, exits, missing, raw = [], [], [], []
        for symbol, group in self.groups.items():
            seen = self.observe(symbol, day)
            if not seen:
                missing.append(symbol)
                continue
            if seen['enter'] and not seen['exit']:
                raw.append(symbol)
            if symbol in positions:
                if seen['exit']:
                    exits.append(dict(symbol=symbol, reason='signal'))
            elif seen['enter'] and not seen['exit']:
                entries.append(dict(symbol=symbol, group=group, score=seen['score'], atr=seen['atr'], close=seen['close']))
                if seen.get('stop') is not None:
                    entries[-1]['stop'] = seen['stop']
        for symbol, pos in positions.items():
            if pos['held'] + 1 >= hold and all(x['symbol'] != symbol for x in exits):
                exits.append(dict(symbol=symbol, reason='time'))
        entries.sort(key=lambda x: (-x['score'], x['symbol']))
        if self.acc.get('id'):
            for order in entries:
                table = self.tables[order['symbol']]
                end = table['index'][day] + 1
                order['macd_bottom'] = bottom_tags(table['bars'][:end])
        created = time.time()
        for order in entries + exits:
            symbol = order['symbol']
            order['range'] = self.range_for(symbol, day)
            bar = self.bar(symbol, day)
            order['confirmed_at'] = created
            if bar:
                # Fingerprint just the signal candle, independent of download time.
                prices = [bar[k] for k in ('time','open','high','low','close','volume')]
                order['bar_version'] = hashlib.sha256(json.dumps(prices).encode()).hexdigest()[:16]
                order['source'] = bar.get('recovered_from','Yahoo')
        leverage, env = self.leverage(day)
        return dict(asof=day, created=created, entries=entries, exits=exits, missing=missing,
                    raw_signals=sorted(raw), leverage=leverage, env=env)


def merge_plan(old, fresh):
    """Only admit previously missing symbols. Never rerank using revised scores for frozen names."""
    if old['asof'] != fresh['asof']:
        return old
    following = next_session(dt.date.fromisoformat(old['asof']))
    cutoff = bounds(following)[0].timestamp() - REPLAN_MARGIN
    filled = set(old['missing']) - set(fresh['missing'])
    if not filled or fresh['created'] >= cutoff:
        return old
    prior = old.get('replanned', {})
    plan = dict(old, created=fresh['created'], missing=sorted(set(old['missing'])-filled))
    for key in ('entries','exits'):
        rows = {o['symbol']:o for o in old[key]}
        for order in fresh[key]:
            if order['symbol'] in filled:
                rows.setdefault(order['symbol'],order)
        plan[key] = list(rows.values())
    plan['entries'].sort(key=lambda o:(-o['score'],o['symbol']))
    if old.get('raw_signals') is not None:
        plan['raw_signals'] = sorted(set(old['raw_signals']) | (filled & set(fresh['raw_signals'])))
    plan['replanned'] = dict(at=fresh['created'], first_created=prior.get('first_created',old['created']),
                             filled=sorted(filled | set(prior.get('filled',[]))),
                             history=prior.get('history',[]) + [dict(at=fresh['created'],symbols=sorted(filled))])
    return plan


def divergence_group(record):
    tags = record.get('macd_bottom')
    if tags is None:
        return None
    return 'triple' if tags['3'] else 'ordinary' if tags['2'] else 'none'


def new_excursion():
    return dict(mae_pct=0., mfe_pct=0., missing_sessions=0, partial_exit=False)


def record_excursion(stats, entry, low, high):
    stats['mae_pct'] = max(stats['mae_pct'], 100 * (1 - low / entry))
    stats['mfe_pct'] = max(stats['mfe_pct'], 100 * (high / entry - 1))


def prior_excursion(pos, through, get_bar):
    """Reconstruct a legacy open position up to its last already-booked session."""
    day = dt.date.fromisoformat(pos['entry_date'])
    end = dt.date.fromisoformat(through)
    stats = new_excursion()
    base = get_bar(day.isoformat())
    if not executable(base):
        # Without the entry-day price we cannot align the price basis of earlier marks.
        stats['missing_sessions'] = 1 + len(sessions_between(day, end))
        return stats
    ratio = base['open'] / pos['entry_open']
    entry = pos['entry'] * ratio if abs(ratio - 1) > .02 else pos['entry']
    for held_day in [day, *sessions_between(day, end)]:
        bar = get_bar(held_day.isoformat())
        if executable(bar):
            record_excursion(stats, entry, bar['low'], bar['high'])
        else:
            stats['missing_sessions'] += 1
    return stats


def mark_value(acc):
    slip, fee = acc['params']['slippage_bps'] / 1e4, acc['params']['fee_bps'] / 1e4
    return acc['cash'] + sum(p['qty'] * p['last_close'] * (1 - slip) * (1 - fee) for p in acc['positions'].values())


def stop_risk(position, mark, exit_factor, basis='mark'):
    level = min(mark, position['entry']) if basis == 'cost' else mark
    return position['qty'] * max(0.0, level - position['stop']) * exit_factor


def equal_risk(candidates, risk_budget, cash_budget, sector_budgets, binds=None, budget_code='cash'):
    """Raise every active candidate's dollar risk together until a constraint binds.

    `binds`, when given, receives the LIMITS code that stopped each candidate; `budget_code` names the
    cash budget's source ('cash' or 'gross').
    """
    allocated = {c['symbol']: 0.0 for c in candidates}
    binds = {} if binds is None else binds
    room = dict(sector_budgets)
    active = candidates[:]
    eps = 1e-8
    while active and min(risk_budget, cash_budget) > eps:
        rates = defaultdict(list)
        for c in active:
            rates[c['group']].append(c['cost_per_risk'])
        by_sector = {g: math.fsum(xs) for g, xs in rates.items()}
        total_rate = math.fsum(by_sector.values())
        delta = min(risk_budget / len(active), cash_budget / total_rate,
                    *(c['max_risk'] - allocated[c['symbol']] for c in active),
                    *(room[g] / rate for g, rate in by_sector.items()))
        for c in active:
            allocated[c['symbol']] += delta
        risk_budget = max(0.0, risk_budget - delta * len(active))
        cash_budget = max(0.0, cash_budget - delta * total_rate)
        for group, rate in by_sector.items():
            room[group] = max(0.0, room[group] - delta * rate)
        still = []
        for c in active:
            if room[c['group']] <= eps:
                binds[c['symbol']] = 'sector'
            elif c['max_risk'] - allocated[c['symbol']] <= eps:
                binds[c['symbol']] = c.get('cap', 'risk_pct')
            else:
                still.append(c)
        active = still
    for c in active:
        binds[c['symbol']] = 'portfolio_risk' if risk_budget <= eps else budget_code
    return allocated


def entry_sizes(candidates, positions, opens, equity, cash, lev, params, exit_factor, binds=None):
    """Dollar risk per candidate at the open; `binds` receives the LIMITS code that set each size."""
    binds = {} if binds is None else binds
    gross = math.fsum(p['qty'] * opens[s] for s, p in positions.items())
    gross_room = lev * equity - gross
    risk_cap, sector_cap = params.get('portfolio_risk_cap', 0), params.get('sector_cap', 0)
    basis = params.get('risk_basis', 'mark')
    held_risk = math.fsum(stop_risk(pos, opens[s], exit_factor, basis) for s, pos in positions.items())
    risk_room = max(0.0, equity * risk_cap / 100 - held_risk) if risk_cap else math.inf
    sector_value = defaultdict(float)
    for symbol, pos in positions.items():
        sector_value[pos['group']] += pos['qty'] * opens[symbol]
    sector_rooms = {c['group']: max(0.0, equity * sector_cap / 100 - sector_value[c['group']])
                    if sector_cap else math.inf for c in candidates}
    cash_room = cash if lev <= 1 else math.inf
    if params.get('allocation') == 'equal_risk':
        risks = equal_risk(candidates, risk_room, max(0.0, min(cash_room, gross_room)), sector_rooms, binds,
                           'cash' if cash_room <= gross_room else 'gross')
    else:
        risks = {}
        for c in candidates:
            group, rate = c['group'], c['cost_per_risk']
            bounds_ = [(c['max_risk'], c.get('cap', 'risk_pct')), (risk_room, 'portfolio_risk'),
                       (cash_room / rate, 'cash'), (gross_room / rate, 'gross'), (sector_rooms[group] / rate, 'sector')]
            risk, binds[c['symbol']] = min(bounds_, key=lambda pair: pair[0])
            risk = max(0.0, risk)
            risks[c['symbol']] = risk
            qty = risk / c['per_risk']
            if qty * c['price'] >= MIN_FILL:
                risk_room -= risk
                cash_room -= risk * rate
                gross_room -= qty * c['open']
                sector_rooms[group] -= risk * rate
    return risks


def plan_before_open(day, plan):
    hours = bounds(dt.date.fromisoformat(day))
    at = plan.get('created')
    return at < hours[0].timestamp() if hours and at else None


def plan_ready(day, plan):
    """A plan counts when it was frozen before the open; symbols it lacks are left out on both sides."""
    return plan_before_open(day, plan) is True


def replan_due(acc, now):
    """True while the frozen plan lacks symbols and the session it trades has not opened yet."""
    pending = acc.get('pending')
    if acc.get('status') != 'active' or not pending or not pending.get('missing') \
            or pending.get('asof') != acc.get('last_processed'):
        return False
    try:
        window = bounds(next_session(dt.date.fromisoformat(pending['asof'])))
    except ValueError:
        return False
    return bool(window) and now.timestamp() < window[0].timestamp() - REPLAN_MARGIN


def step(acc, book, day, prev, pending, peer_ready=True, peer_missing=()):
    p = acc['params']
    fee, slip = p['fee_bps'] / 1e4, p['slippage_bps'] / 1e4
    limits = HORIZONS[HORIZON]
    reward = paper_reward(p['strategy'])
    lev = pending.get('leverage', p['leverage'])  # frozen at the previous close with the plan
    positions, totals = acc['positions'], acc['totals']
    plan_at = pending.get('created')
    before_open = plan_before_open(day, pending)
    ready = before_open is True
    signals_allowed = not p.get('forward_only') or (ready and peer_ready)
    # A matched pair trades the same symbols: whatever either side lacked at the close is left out of both.
    excluded = set(peer_missing) - set(pending.get('missing') or ()) if signals_allowed else set()
    log = dict(date=day, processed_at=time.time(), plan_created_at=plan_at, plan_before_open=before_open,
               buys=[], sells=[], skipped=[], notes=[])
    if pending.get('replanned'):
        names = '、'.join(pending['replanned']['filled'])
        left = f"，仍缺 {len(pending['missing'])} 只" if pending.get('missing') else ''
        log['notes'].append(f'收盘时缺行情的 {names} 在开盘前补齐，已合并至原计划{left}')
    if pending.get('env'):
        log['notes'].append(f"市场环境 {pending['env']['label']}：新开仓总敞口上限 {lev:g} 倍")
    if not signals_allowed:
        code = 'plan_late' if before_open is not True else 'peer_late'
        log['notes'].append(SKIPS[code] + '，跳过规则买卖；已有止损、止盈和持有期限继续检查')
        log['skipped'].extend(dict(symbol=x['symbol'], code=code, why=SKIPS[code]) for x in pending['entries'])
    if excluded:
        log['notes'].append(f"对照组收盘时缺 {'、'.join(sorted(excluded))} 的行情，这些标的今天两侧都不按规则买卖")
    exited = set()
    missing_holdings = []
    opening_cash = acc['cash']
    opening_interest = totals['interest']
    first_trade = len(acc.get('trades', ()))

    # Borrowed cash accrues interest for the calendar days since the previous close.
    gap = (dt.date.fromisoformat(day) - dt.date.fromisoformat(prev)).days
    if acc['cash'] < -.005 and p['margin_rate']:  # ignore float dust when 1x spends cash to the cent
        interest = -acc['cash'] * p['margin_rate'] / 100 * gap / 365
        acc['cash'] -= interest
        totals['interest'] += interest

    def sell(symbol, raw, reason, open_price, intraday=False):
        pos = positions.pop(symbol)
        fill = max(1e-6, raw * (1 - slip))
        stats = pos['excursion']
        record_excursion(stats, pos['entry'], min(open_price, fill), max(open_price, fill))
        stats['partial_exit'] = intraday
        proceeds = pos['qty'] * fill * (1 - fee)
        pnl = proceeds - pos['cost']
        acc['cash'] += proceeds
        totals['fees'] += pos['qty'] * fill * fee
        exited.add(symbol)
        acc['trades'].append(dict(date=day, side='sell', symbol=symbol, group=pos['group'], reason=reason, price=fill,
                                  qty=pos['qty'], fee=pos['qty'] * fill * fee, pnl=pnl,
                                  r=pnl / pos['risk'] if pos['risk'] > 0 else None, entry_date=pos['entry_date'],
                                  entry=pos['entry'], held=pos['held'], score=pos.get('score'), macd_bottom=pos.get('macd_bottom'),
                                  excursion=stats))
        log['sells'].append(symbol)

    # A price basis change (split re-adjustment) rescales the position instead of booking a fake loss.
    for symbol, pos in positions.items():
        if 'excursion' not in pos:
            pos['excursion'] = prior_excursion(pos, prev, lambda d: book.bar(symbol, d))
        bar = book.bar(symbol, pos['entry_date'])
        if bar and abs(bar['open'] / pos['entry_open'] - 1) > .02:
            ratio = bar['open'] / pos['entry_open']
            for key in ('entry', 'entry_open', 'stop', 'initial_stop', 'last_close'):
                pos[key] *= ratio
            if pos['target'] is not None:
                pos['target'] *= ratio
            pos['qty'] /= ratio
            log['notes'].append(f'{symbol} 历史价格基准变化 ×{ratio:.4f}（拆股或复权），已按比例调整持仓')

    for pos in positions.values():
        pos['held'] += 1
    signal_exits = {x['symbol'] for x in pending['exits']
                    if x['reason'] == 'signal' and x['symbol'] not in excluded} if signals_allowed else set()

    # 1. At the open: gap stop, gap above target, rule exit, holding limit.
    for symbol, pos in list(positions.items()):
        bar = book.bar(symbol, day)
        if not executable(bar):
            missing_holdings.append(symbol)
            pos['excursion']['missing_sessions'] += 1
            log['notes'].append(f'{symbol} 缺少 {day} 日线，沿用上一收盘估值，未检查止损')
            continue
        if bar['open'] <= pos['stop']:
            sell(symbol, bar['open'], 'gap_stop', bar['open'])
        elif pos['target'] is not None and bar['open'] >= pos['target']:
            sell(symbol, pos['target'], 'take_profit', bar['open'])
        elif symbol in signal_exits:
            sell(symbol, bar['open'], 'signal', bar['open'])
        elif pos['held'] >= limits['hold']:
            sell(symbol, bar['open'], 'time', bar['open'])

    # 2. Use opening prices only to size the orders from the frozen portfolio plan.
    opens = {}
    for symbol, pos in positions.items():
        bar = book.bar(symbol, day)
        opens[symbol] = bar['open'] if executable(bar) else pos['last_close']
    gross = sum(pos['qty'] * opens[s] for s, pos in positions.items())
    equity_open = acc['cash'] + gross
    candidates = []
    for order in pending['entries'] if signals_allowed else []:
        symbol = order['symbol']
        if symbol in positions or symbol in exited:
            continue
        if symbol in excluded:
            log['skipped'].append(dict(symbol=symbol, code='pair_missing', why=SKIPS['pair_missing']))
            continue
        bar = book.bar(symbol, day)
        if not executable(bar):
            log['skipped'].append(dict(symbol=symbol, code='no_bar', why=SKIPS['no_bar']))
            continue
        price = bar['open'] * (1 + slip)
        stop = entry_stop(order, price)
        if order.get('stop') is not None and bar['open'] <= stop:
            log['skipped'].append(dict(symbol=symbol, code='open_below_stop', why=SKIPS['open_below_stop']))
            continue
        distance = price - stop
        per_risk = price * (1 + fee) - min(stop, bar['open']) * (1 - slip) * (1 - fee)
        cost_per_risk = price * (1 + fee) / per_risk
        candidates.append(dict(order, open=bar['open'], close=bar['close'], price=price, stop=stop, distance=distance,
                               per_risk=per_risk, cost_per_risk=cost_per_risk,
                               cap='risk_pct' if p['risk_pct'] <= p['position_cap'] / cost_per_risk else 'position_cap',
                               max_risk=max(0.0, equity_open * min(p['risk_pct'], p['position_cap'] / cost_per_risk) / 100)))
    binds = {}
    risks = entry_sizes(candidates, positions, opens, equity_open, acc['cash'], lev, p, (1 - slip) * (1 - fee), binds)
    for order in candidates:
        symbol, price, stop = order['symbol'], order['price'], order['stop']
        qty = risks[symbol] / order['per_risk']
        limit = binds.get(symbol, 'risk_pct')
        if qty * price < MIN_FILL:
            code = 'min_fill' if qty else limit
            log['skipped'].append(dict(symbol=symbol, code=code, why=SKIPS['min_fill'] if qty else LIMITS[limit] + '已满'))
            continue
        cost = qty * price * (1 + fee)
        acc['cash'] -= cost
        totals['fees'] += qty * price * fee
        positions[symbol] = dict(symbol=symbol, group=order['group'], qty=qty, entry=price, entry_open=order['open'],
                                 entry_date=day, stop=stop, initial_stop=stop,
                                 target=price + reward * order['distance'] if reward else None, cost=cost, risk=risks[symbol],
                                 held=0, score=order['score'], macd_bottom=order.get('macd_bottom'), last_close=order['close'],
                                 excursion=new_excursion())
        acc['trades'].append(dict(date=day, side='buy', symbol=symbol, group=order['group'], reason='signal',
                                  price=price, qty=qty, fee=qty * price * fee, pnl=None, r=None, score=order['score'],
                                  macd_bottom=order.get('macd_bottom'), limit=limit))
        log['buys'].append(symbol)

    # 3. Inside the bar: stop first, then target (no optimistic intraday path).
    for symbol, pos in list(positions.items()):
        bar = book.bar(symbol, day)
        if not executable(bar):
            continue
        if bar['open'] <= pos['stop']:
            sell(symbol, bar['open'], 'gap_stop', bar['open'])
        elif bar['low'] <= pos['stop']:
            sell(symbol, pos['stop'], 'stop_loss', bar['open'], intraday=True)
        elif pos['target'] is not None and bar['high'] >= pos['target']:
            sell(symbol, pos['target'], 'take_profit', bar['open'], intraday=True)
        else:
            pos['last_close'] = bar['close']
            record_excursion(pos['excursion'], pos['entry'], bar['low'], bar['high'])

    value = mark_value(acc)
    spy = book.spy.get(day)
    expected_cash = opening_cash - (totals['interest'] - opening_interest)
    for trade in acc.get('trades', ())[first_trade:]:
        sign = 1 if trade['side'] == 'sell' else -1
        expected_cash += sign * trade['qty'] * trade['price'] - trade['fee']
    cash_ok = abs(acc['cash'] - expected_cash) < .005
    missing_entries = [row['symbol'] for row in log['skipped'] if row.get('code') == 'no_bar']
    missing_plan = sorted(set(pending.get('missing') or ()) | set(peer_missing))
    execution_ok = ready and peer_ready and cash_ok and not (missing_holdings or missing_entries)
    audit = dict(holdings_complete=not missing_holdings, missing_holdings=missing_holdings,
                 missing_entries=missing_entries, missing_plan=missing_plan, cash_ok=cash_ok,
                 execution_ok=execution_ok, complete=execution_ok and not missing_plan)
    log['audit'] = audit
    if pending.get('replanned'):
        log['replanned'] = pending['replanned']
    log['confirmed_orders'] = [{k:o.get(k) for k in ('symbol','confirmed_at','bar_version','source')}
                               for o in pending['entries']+pending['exits']]
    acc['equity'].append(dict(date=day, equity=value, cash=acc['cash'], plan_ready=ready, audit=audit,
                              raw_signals=sorted(set(pending['raw_signals'])-excluded)
                              if signals_allowed and 'raw_signals' in pending else None,
                              entry_signals=sum(x['symbol'] not in excluded for x in pending['entries']) if signals_allowed else 0,
                              plan_missing=sorted(pending.get('missing') or ()),
                              paired_session=bool(p.get('forward_only') and signals_allowed),
                              gross=sum(x['qty'] * x['last_close'] for x in positions.values()),
                              positions=len(positions), leverage=lev,
                              benchmark=p['capital'] * spy['close'] / acc['benchmark']['base'] if spy else None))
    if p.get('forward_only'):
        floating = defaultdict(float)
        gaps = set()
        for symbol, pos in positions.items():
            group = divergence_group(pos)
            if group is not None:
                floating[group] += pos['qty'] * pos['last_close'] * (1-slip) * (1-fee) - pos['cost']
                if symbol in missing_holdings:
                    gaps.add(group)
        acc['equity'][-1]['tag_marks'] = dict(floating=floating, gaps=sorted(gaps))
    acc['log'] = (acc['log'] + [log])[-LOG_KEEP:]
    if value <= 0:
        acc['status'] = 'stopped'
        acc['message'] = '账户权益归零，已停止'


def peer_calendar(acc):
    """(ready, missing) of the peer's plan for each session: frozen before the open, and the symbols it lacked."""
    if not acc.get('peer_id'):
        return lambda _day, _prev: (True, set())
    try:
        peer = load(acc['peer_id'])
    except ValueError:
        return lambda _day, _prev: (False, set())
    processed = {p['date']: (p.get('plan_ready', False), set(p.get('plan_missing') or ())) for p in peer['equity'][1:]}
    pending = peer.get('pending')

    def ready(day, prev):
        if day in processed:
            return processed[day]
        if peer['status'] == 'active' and pending and pending['asof'] == prev and plan_ready(day, pending):
            return True, set(pending.get('missing') or ())
        return False, set()

    return ready


def advance(ident, now=None, loader=None):
    """Process every settled session since the last one, then freeze the plan for the next open.

    The global LOCK is held only while reading and writing accounts. Downloading the pool's bars can
    take a minute, so it runs between two locked sections; if the account was stopped, deleted or
    advanced by another run in the meantime, the second section leaves it as it is.
    """
    now = now or dt.datetime.now(NY)
    with LOCK:
        acc = load(ident)
        if acc['status'] != 'active':
            return public(acc, now)
        anchor = dt.date.fromisoformat(acc['anchor'])
        target = latest_settled(now)
        if target < anchor:
            acc['message'] = f'等待 {anchor} 收盘数据稳定后（收盘后约 45 分钟）生成第一批开盘计划'
            acc['last_attempt'] = time.time()
            save(acc)
            return public(acc, now)
        replan = acc['last_processed'] >= target.isoformat() and replan_due(acc, now)
        if acc['last_processed'] >= target.isoformat() and acc.get('pending') and not replan:
            return public(acc, now)
        acc['last_attempt'] = time.time()
        save(acc)
        basis = _basis(acc)
        pool = acc['params']['pool']
        extra = dict(fresh=frozenset(acc['pending']['missing'])) if replan else {}
    try:
        updates = new_readings(acc,target.isoformat())
        settlement = acc.get('settlement') or {}
        waiting = settlement.get('affected') or settlement.get('missing', [])
        if loader is None:
            extra['priority'] = tuple(dict.fromkeys([*acc['positions'], *waiting]))
            extra['fresh'] = frozenset(waiting) | extra.get('fresh', frozenset())
        bars, problems = (loader or load_histories)(pool, target, **extra)
        if waiting:
            first = settlement['day']
            days = [first] + [d.isoformat() for d in sessions_between(dt.date.fromisoformat(first),target)]
            verified = market.quote_states(first,target.isoformat(),waiting)
            bars = dict(bars)
            for symbol in waiting:
                quotes = {d:q['quote'] for (d,s),q in verified.items() if s==symbol and q['quote']}
                history = bars.get(symbol)
                if not history and loader is None:
                    cache = market.peek('bars:' + symbol + ':1d') or {}
                    if cache.get('currency')=='USD':
                        history = cache.get('bars')
                if not history:
                    continue
                restored = market.restore_sessions(history,days,quotes)
                if restored is not history:
                    bars[symbol] = restored
                    problems.pop(symbol,None)
        error = None
    except ValueError as exc:
        bars, problems, error = None, {}, str(exc)
    env_bars, env_problems = regime.load(target) if bars else ({}, {})
    with LOCK:
        acc = load(ident)
        if acc['status'] != 'active' or _basis(acc) != basis:
            return public(acc, now)  # stopped or advanced while the bars were downloading
        acc['quote_updates'] = {**{k:v for k,v in acc.get('quote_updates',{}).items()
                                  if k.split('|')[0]>=acc['last_processed']}, **updates}
        if error:
            acc['message'] = error
            save(acc)
            return public(acc, now)
        return _apply(acc, now, target, replan, bars, problems, env_bars, env_problems)


def _basis(acc):
    """What a run started from; a different value afterwards means someone else changed the account."""
    pending = acc.get('pending') or {}
    return acc['last_processed'], pending.get('asof'), pending.get('created'), acc.get('settlement')


def _apply(acc, now, target, replan, bars, problems, env_bars, env_problems):
    book = Book(acc, bars)
    book.spy = daily_rows(bars.get(BENCHMARK, []), False)
    # The environment also feeds the VIX buckets of the display band; only regime mode reports problems.
    book.vix = regime.vix_closes(env_bars)
    if acc['params'].get('leverage_mode') == 'regime':
        try:
            book.env = regime.states(env_bars) if len(env_bars) == len(regime.SYMBOLS) else {}
        except (KeyError, ValueError, ZeroDivisionError):
            book.env = {}
        problems.update({'环境 ' + k: v for k, v in env_problems.items()})
    if acc['benchmark'] is None:
        if not executable(book.spy.get(acc['anchor'])):
            acc['message'] = f"基准 SPY 缺少 {acc['anchor']} 日线，稍后重试"
            save(acc)
            return public(acc, now)
        acc['benchmark'] = dict(symbol=BENCHMARK, base=book.spy[acc['anchor']]['close'])
        capital = acc['params']['capital']
        acc['equity'].append(dict(date=acc['anchor'], equity=capital, cash=capital, gross=0, positions=0,
                                  benchmark=capital))
    prev = acc['last_processed']
    peer_ready = peer_calendar(acc)
    disputed = defaultdict(set)
    for (date,symbol),state in market.quote_states(prev,target.isoformat()).items():
        if state['conflict']:
            disputed[date].add(symbol)
    for day in sessions_between(dt.date.fromisoformat(prev), target):
        day = day.isoformat()
        pending = acc['pending'] if acc['pending'] and acc['pending']['asof'] == prev else book.plan(prev)
        waiting = acc.get('settlement')
        if waiting:
            if waiting['day'] != day:
                raise ValueError('待结算日期与账本不一致')
            ready, lacking = waiting['peer_ready'], set(waiting['peer_missing'])
        else:
            ready, lacking = peer_ready(day, prev)
        # All-or-nothing BEFORE step mutates shares, interest, cash or holding days.
        required = set(acc['positions'])
        if not acc['params'].get('forward_only') or (plan_ready(day, pending) and ready):
            required.update(o['symbol'] for o in pending['entries'] if o['symbol'] not in lacking)
        missing = {s for s in required if not executable(book.bar(s, day))}
        if not executable(book.spy.get(day)):
            missing.add(BENCHMARK)
        conflict = (required | {BENCHMARK}) & disputed[day]
        conflict.update(required & disputed[prev])
        missing.update(conflict)
        if missing:
            acc['pending'] = pending
            if not waiting:
                waiting = dict(day=day, since=time.time(), peer_ready=ready, peer_missing=sorted(lacking),
                               attempts=0, affected=[])
            waiting.update(missing=sorted(missing), conflicts=sorted(conflict), attempts=waiting['attempts']+1,
                           affected=sorted(set(waiting['affected']) | missing))
            gaps = {}
            for d in [day] + [s.isoformat() for s in sessions_between(dt.date.fromisoformat(day),target)]:
                need = sorted(s for s in missing if not executable(
                    book.spy.get(d) if s==BENCHMARK else book.bar(s,d)) or s in disputed[d])
                if need:
                    gaps[d] = need
            if required & disputed[prev]:
                gaps[prev] = sorted(required & disputed[prev])
            waiting['gaps'] = gaps
            acc['settlement'] = waiting
            acc['message'] = f"{day} 待结算 · {'、'.join(sorted(missing))} 缺有效价量，保留原计划自动重试"
            if conflict:
                acc['message'] += ' · 双源价格冲突 ' + '、'.join(sorted(conflict))
            break
        step(acc, book, day, prev, pending, peer_ready=ready, peer_missing=lacking)
        if waiting:
            acc['log'][-1]['settlement'] = acc.pop('settlement')
            acc['log'][-1]['notes'].append(f"补齐 {'、'.join(waiting['affected'])} 后按原计划结算")
        sources = {s: b['recovered_from'] for s in required | {BENCHMARK}
                   for b in [book.spy[day] if s == BENCHMARK else book.bar(s, day)] if b.get('recovered_from')}
        if sources:
            acc['log'][-1]['audit']['recovered'] = sources
            acc['log'][-1]['notes'].append('核验补数 ' + '、'.join(f'{s} ({v})' for s,v in sorted(sources.items())))
        acc['last_processed'] = prev = day
        acc['pending'] = None
        if acc['status'] != 'active':
            break
    else:
        acc['message'] = None
    if acc['status'] == 'active' and (not acc['pending'] or acc['pending']['asof'] != acc['last_processed']):
        acc['pending'] = book.plan(acc['last_processed'])
    elif replan and not acc.get('settlement'):
        acc['pending'] = merge_plan(acc['pending'],book.plan(acc['last_processed']))
    if problems:
        names = '、'.join(sorted(problems)[:6])
        acc['message'] = (acc['message'] + '；' if acc['message'] else '') + f'{len(problems)} 个标的行情不可用：{names}'
    acc['updated'] = time.time()
    save(acc)
    return public(acc, now)


# ---- views -----------------------------------------------------------------------------------
def equity_metrics(curve, capital):
    value = curve[-1]['equity'] if curve else capital
    peak, drawdown = capital, 0.0
    for point in curve:
        peak = max(peak, point['equity'])
        drawdown = max(drawdown, 1 - point['equity'] / peak)
    return dict(equity=value, return_pct=100 * (value / capital - 1), max_drawdown_pct=100 * drawdown)


def summary(acc):
    p = acc['params']
    capital = p['capital']
    curve = acc['equity']
    metrics = equity_metrics(curve, capital)
    value = metrics['equity']
    closed = [t for t in acc['trades'] if t['side'] == 'sell']
    rs = [t['r'] for t in closed if t['r'] is not None]
    slip, fee = p['slippage_bps'] / 1e4, p['fee_bps'] / 1e4
    open_pnl = sum(x['qty'] * x['last_close'] * (1 - slip) * (1 - fee) - x['cost'] for x in acc['positions'].values())
    bench = curve[-1].get('benchmark') if curve else None
    gross = curve[-1]['gross'] if curve else 0
    by_sector = defaultdict(float)
    risk_at_close = 0.0
    for pos in acc['positions'].values():
        by_sector[pos['group']] += pos['qty'] * pos['last_close']
        risk_at_close += stop_risk(pos, pos['last_close'], (1 - slip) * (1 - fee), p.get('risk_basis', 'mark'))
    sectors = [dict(group=g, value=x, pct=100 * x / value if value > 0 else None)
               for g, x in sorted(by_sector.items(), key=lambda pair: (-pair[1], pair[0]))]
    extras = risk_extras([(dt.date.fromisoformat(x['date']), x['equity']) for x in curve], capital,
                         [(dt.date.fromisoformat(t['entry_date']), t['pnl']) for t in closed])
    return dict(**metrics, **extras, reasons=reason_counts(acc), stop_risk=risk_at_close, stop_risk_pct=100 * risk_at_close / value if value > 0 else None,
                sectors=sectors,
                benchmark_return_pct=100 * (bench / capital - 1) if bench else None,
                closed=len(closed),
                win_rate=100 * sum(t['pnl'] > 0 for t in closed) / len(closed) if closed else None,
                avg_r=sum(rs) / len(rs) if rs else None, realized=sum(t['pnl'] for t in closed), open_pnl=open_pnl,
                fees=acc['totals']['fees'], interest=acc['totals']['interest'],
                exposure_pct=100 * gross / value if value > 0 else None, cash=acc['cash'],
                positions=len(acc['positions']), sessions=max(0, len(curve) - 1))


def reason_counts(acc):
    """How often each limit set a buy's size, and why planned entries were skipped (kept log days only)."""
    def rows(codes, labels):
        counts = defaultdict(int)
        for code in codes:
            counts[code] += 1
        return [dict(code=c, label=labels.get(c, c), count=n) for c, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]
    days = {log['date'] for log in acc['log']}
    limits = [t['limit'] for t in acc['trades'] if t['side'] == 'buy' and t.get('limit') and t['date'] in days]
    skips = [x['code'] for log in acc['log'] for x in log['skipped'] if x.get('code')]
    return dict(limits=rows(limits, LIMITS), skips=rows(skips, {**LIMITS, **SKIPS}), days=len(days),
                since=min(days) if days else None)


def tag_results(acc):
    """Actual dollar drawdown contribution on the paired 1x account, marked each close."""
    trades = defaultdict(list)
    for t in acc['trades']:
        group = divergence_group(t)
        if group:
            trades[group].append(t)
    results = []
    for group in ('none', 'ordinary', 'triple'):
        closed = [t for t in trades[group] if t['side']=='sell']
        opened = [t for t in trades[group] if t['side']=='buy']
        realized = defaultdict(float)
        for t in closed:
            realized[t['date']] += t['pnl']
        balance = peak = drawdown = 0.0
        complete = True
        for point in acc['equity']:
            marks = point.get('tag_marks')
            if marks is None:
                continue
            balance += realized[point['date']]
            pnl = balance + marks['floating'].get(group, 0)
            peak = max(peak, pnl)
            drawdown = max(drawdown, peak-pnl)
            complete = complete and group not in marks['gaps']
        results.append(dict(group=group, opened=len(opened), dates=len({t['date'] for t in opened}),
                            closed=len(closed), avg_pnl=sum(t['pnl'] for t in closed)/len(closed) if closed else None,
                            drawdown=drawdown if opened and complete else None, missing_marks=not complete))
    return results


def public(acc, now=None):
    now = now or dt.datetime.now(NY)
    out = {k: v for k, v in acc.items() if k != 'log'}
    out['log'] = list(reversed(acc['log'][-60:]))
    if any('excursion' not in p for p in acc['positions'].values()):
        out['positions'] = dict(acc['positions'])
        for symbol, pos in acc['positions'].items():
            if 'excursion' not in pos:
                cached = market.peek('bars:' + symbol + ':1d') or {}
                bars = daily_rows(cached.get('bars', []), False)
                out['positions'][symbol] = dict(pos, excursion=prior_excursion(pos, acc['last_processed'], bars.get))
    out['summary'] = summary(acc)
    out['risk_exposure'] = risk_exposure.paper_report(acc,out['summary']['equity'],BENCHMARK)
    if acc['params'].get('forward_only'):
        out['tag_results'] = tag_results(acc)
    out['pool_label'] = POOL_LABELS.get(acc['params']['pool'], acc['params']['pool'])
    out['strategy_name'] = NAMES.get(acc['params']['strategy'], acc['params']['strategy'])
    out['mode_label'] = MODES[acc['params'].get('leverage_mode', 'fixed')]
    out['limit_labels'] = LIMITS
    out['updating'] = acc['id'] in RUNNING
    try:
        target = latest_settled(now)
        last = dt.date.fromisoformat(acc['last_processed'])
        out['behind'] = len(sessions_between(last, target)) if target > last else 0
        following = next_session(last)
        out['next_open'] = dict(date=following.isoformat(), at=bounds(following)[0].timestamp())
    except ValueError:
        out['behind'], out['next_open'] = None, None
    return out


def disagreement(members, curves, dates):
    """Compare raw decisions separately from fills. Never infer legacy signals from a missing buy."""
    if len(members)!=2 or len(dates)<2:
        return None
    verified = {d for d in dates[1:] if all(c[d].get('paired_session') and
                (c[d].get('audit') or {}).get('complete') for c in curves.values())}
    signals = {d for d in verified if all(c[d].get('raw_signals') is not None for c in curves.values())}
    raw, buys, exits = {}, {}, {}
    for role,acc in members.items():
        raw[role] = {(d,s) for d in signals for s in curves[role][d]['raw_signals']}
        buys[role] = {(t['date'],t['symbol']) for t in acc['trades']
                      if t['side']=='buy' and t['date'] in verified}
        exits[role] = {(t['entry_date'],t['symbol']):t for t in acc['trades']
                       if t['side']=='sell' and t['date']<=dates[-1] and t.get('entry_date')}
    a,b = 'candidate','baseline'
    divergence = raw[a]^raw[b]
    different_buys = buys[a]^buys[b]
    rows = []
    for key in sorted(divergence | different_buys, reverse=True):
        day,symbol = key
        role = (a if key in raw[a] else b) if key in divergence else (a if key in buys[a] else b)
        bought = key in buys[role]
        sale = exits[role].get(key)
        eligible = sale and sale['date'] in verified and all(
            d in verified for d in dates if day<=d<=sale['date'])
        rows.append(dict(date=day,symbol=symbol,role=role,signal=key in divergence,
                         known=day in signals,bought=bought,exit=sale['date'] if sale else None,
                         pnl=sale['pnl'] if eligible else None))
    def outcome(role):
        selected = [r for r in rows if r['signal'] and r['role']==role]
        pnls = [r['pnl'] for r in selected if r['pnl'] is not None]
        return dict(signals=len(selected),filled=sum(r['bought'] for r in selected),closed=len(pnls),
                    gains=sum(max(0,x) for x in pnls),losses=sum(max(0,-x) for x in pnls),net=sum(pnls))
    return dict(verified_days=len(verified),signal_days=len(signals),different_days=len({d for d,s in divergence}),
                shared=len(raw[a]&raw[b]),different_buys=len(different_buys),
                candidate=outcome(a),baseline=outcome(b),rows=rows)


def comparison_results(accounts):
    by_track = defaultdict(dict)
    for acc in accounts:
        if acc.get('comparison') in COMPARISONS:
            by_track[acc['comparison']][acc['role']] = acc
    results = []
    for key, (name, pool, strategy, baseline) in COMPARISONS.items():
        members = by_track[key]
        curves = {role: {p['date']: p for p in a['equity']} for role, a in members.items()}
        dates = sorted(set.intersection(*(set(c) for c in curves.values()))) if len(curves) == 2 else []
        dates = dates if len({a['anchor'] for a in members.values()}) == 1 else []
        matched = sum(all(c[d].get('paired_session') for c in curves.values()) for d in dates[1:])
        audited = [d for d in dates[1:] if all(c[d].get('audit') for c in curves.values())]
        verified = sum(all(c[d]['audit']['complete'] and c[d].get('paired_session') for c in curves.values()) for d in audited)
        holdings_days = sum(all(c[d]['audit']['holdings_complete'] for c in curves.values()) for d in audited)
        execution_days = sum(all(c[d]['audit']['execution_ok'] for c in curves.values()) for d in audited)
        next_ready = None
        asofs = {a['last_processed'] for a in members.values()}
        if len(members) == 2 and len(asofs) == 1:
            asof = next(iter(asofs))
            try:
                following = next_session(dt.date.fromisoformat(asof)).isoformat()
                if all(a['status'] == 'active' and not a.get('settlement') and a.get('pending') and a['pending']['asof'] == asof
                       and plan_ready(following, a['pending']) for a in members.values()):
                    next_ready = following
            except ValueError:
                pass  # Outside the published calendar there is no verified upcoming session.
        snapshots = {}
        for role, account in members.items():
            metrics = equity_metrics([curves[role][d] for d in dates], account['params']['capital']) if matched else None
            closed = sum(t['side'] == 'sell' and t['date'] <= dates[-1] for t in account['trades']) if matched else None
            signals_count = sum(curves[role][d].get('entry_signals',0) for d in dates[1:]) if dates and all(
                'entry_signals' in curves[role][d] for d in dates[1:]) else None
            snapshots[role] = dict(id=account['id'], strategy=account['params']['strategy'], status=account['status'],
                                   metrics=metrics, closed=closed, entry_signals=signals_count, last_processed=account['last_processed'])
        results.append(dict(id=key, name=name, pool=pool, candidate=strategy, baseline=baseline,
                            disagreement=disagreement(members,curves,dates),
                            members=snapshots, from_date=dates[0] if dates else None, through=dates[-1] if dates else None,
                            verified_days=verified, holdings_days=holdings_days, execution_days=execution_days,
                            unaudited_days=len(dates[1:])-len(audited), matched_days=matched, skipped_days=max(0, len(dates) - 1 - matched), next_ready=next_ready))
    return results


def removed_accounts():
    with closing(market.db()) as db:
        return [json.loads(x) for x, in db.execute('SELECT payload FROM paper_removed ORDER BY removed DESC')]


def list_accounts():
    accounts = all_accounts()
    rows = []
    for acc in accounts:
        p = acc['params']
        strategy = NAMES.get(p['strategy'], p['strategy'])
        pair = COMPARISONS.get(acc.get('comparison'))
        # The list shows what tells accounts apart first: the role in a pair, then the rule.
        rows.append(dict(id=acc['id'], name=acc['name'], created=acc['created'], status=acc['status'],
                         strategy_name=strategy, pool_label=POOL_LABELS.get(p['pool'], p['pool']),
                         role=acc.get('role'), comparison_label=pair[0] if pair else None,
                         custom_name=None if pair or acc['name'].startswith(strategy) else acc['name'],
                         anchor=acc['anchor'], last_processed=acc['last_processed'], params=p,
                         summary=summary(acc), updating=acc['id'] in RUNNING))
    return dict(accounts=rows, removed=removed_accounts(), comparisons=comparison_results(accounts), limit_labels=LIMITS, skip_labels=SKIPS,
                defaults={**{k: v[0] for k, v in FIELDS.items()}, **RISK_DEFAULTS}, allocations=ALLOCATIONS,
                risk_bases=RISK_BASES,
                limits={k: [v[1], v[2]] for k, v in FIELDS.items()}, pools=POOL_LABELS,
                strategies=[dict(id=s['id'], name=s['name']) for s in STRATEGIES], modes=MODES,
                regime=dict(neutral=regime.NEUTRAL, headwind=regime.HEADWIND), version=VERSION)


init()

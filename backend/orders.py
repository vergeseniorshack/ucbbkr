# free signals: https://194-242-56-10.sslip.io/m/gh
"""Broker-agnostic order safety layer (下单安全层). No network, no keys, no real broker.

The app still sends no orders. This is the gate a future broker link (Webull, sandbox first) has to pass,
built from NautilusTrader's execution design and day-trader-skill's risk gate (docs/REVIEW_2026-11.md,
sections 24-26):

1. Tickets. Every order gets a deterministic client order id from (account, session, symbol, side), so a
   retry can never become a second order at the broker, and a fingerprint of the fields that matter.
2. Pre-trade check. PASS or BLOCK with fixed reason codes, run in order as if each passed ticket filled.
   Limits only gate entries; an exit is blocked only by a malformed ticket or by selling more than is
   held, never by a limit.
3. Confirmation. One ticket per question. The reply is stored word for word and counts only when it is an
   explicit yes for that ticket: no "yes to all", no other symbol. The PASS it confirms is bound to the
   ticket's fingerprint and session; an edited ticket or another day needs a new check.
4. Submission has three outcomes: accepted, rejected, unknown (timeout, dropped connection, crash while
   sending). An unknown order is never re-sent; it is resolved by asking the broker for its client id.
5. Reconciliation before trading: local positions against the broker's. A failed position query is not
   "flat"; any mismatch halts.

Only brokers that declare `sandbox = True` are accepted; there is no live path.
"""
import datetime as dt
import hashlib
import json
import math
import re
import time
from contextlib import closing

import market

MIN_ORDER = 10.0   # dollars, as paper.MIN_FILL
TOLERANCE = 1.02   # a ticket may exceed a sizing limit by 2% (price moved between plan and check)
SIDES = ('buy', 'sell')
TYPES = ('market', 'limit')
TIFS = ('day', 'gtc')
BLOCKS = {
    'format': '订单格式不对', 'session': '不是本交易日的订单', 'short': '卖出数量超过持仓',
    'not_in_pool': '不在账户的标的池里', 'stop_missing': '开仓没有止损', 'stop_side': '止损不在入场价下方',
    'max_loss': '止损亏损超过单笔风险', 'position_cap': '超过单仓上限', 'gross': '超过总敞口上限',
    'cash': '现金不足', 'portfolio_risk': '超过组合止损风险上限', 'sector': '超过行业上限',
    'duplicate': '重复订单', 'min_order': '低于最小下单金额',
}
STATES = {
    'checked': '已通过风控，等你确认', 'blocked': '风控拦截', 'confirmed': '你已确认，待发送',
    'submitting': '正在发送', 'accepted': '券商已接受', 'rejected': '券商拒绝或未收到',
    'unknown': '结果未知：先向券商查询，不重发', 'filled': '已成交', 'cancelled': '已撤销',
}
YES = re.compile(r'^\s*(yes|y|确认|是|同意|下单)\s*([a-z][a-z.\-]{0,9})?\s*[。.!！]?\s*$', re.I)
ALL = re.compile(r'\ball\b|全部|所有|都|批量', re.I)


def init():
    with closing(market.db()) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS order_ledger(client_id TEXT PRIMARY KEY, account TEXT, session TEXT, '
                   'created REAL, payload TEXT)')


# ---- tickets ---------------------------------------------------------------------------------
def client_id(account, session, symbol, side):
    raw = f'{account}|{session}|{symbol}|{side}'
    return 'vn' + hashlib.sha256(raw.encode()).hexdigest()[:22]


def fingerprint(ticket):
    keys = ('account', 'session', 'symbol', 'side', 'qty', 'order_type', 'tif', 'limit_price', 'stop', 'target')
    body = {k: round(ticket[k], 6) if isinstance(ticket.get(k), float) else ticket.get(k) for k in keys}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def ticket(account, session, symbol, side, qty, ref_price, kind, stop=None, target=None, order_type='market',
           tif='day', limit_price=None, group=None, note=''):
    """One order proposal. `ref_price` is the price risk is measured from (the last close for a plan)."""
    t = dict(account=account, session=session, symbol=symbol, side=side, qty=qty, ref_price=ref_price, kind=kind,
             stop=stop, target=target, order_type=order_type, tif=tif, limit_price=limit_price, group=group, note=note)
    t['client_id'] = client_id(account, session, symbol, side)
    t['fingerprint'] = fingerprint(t)
    return t


# ---- pre-trade check -------------------------------------------------------------------------
def _finite(x):
    return isinstance(x, (int, float)) and math.isfinite(x)


def check(tickets, state, limits, session, submitted=()):
    """PASS / BLOCK for each ticket, in order, as if every passed ticket filled.

    state: equity, cash, positions {symbol: dict(qty, mark, stop, group)}.
    limits: risk_pct, position_cap, leverage, portfolio_risk_cap, sector_cap (0 = none), pool (symbols).
    session: the session these orders are for; submitted: (symbol, side) already sent that session.
    """
    equity, cash = state['equity'], state['cash']
    held = {s: dict(p) for s, p in state['positions'].items()}
    seen = set(submitted)
    out = []
    for t in tickets:
        blocks, warnings = [], []

        def block(code, detail=''):
            blocks.append(dict(code=code, label=BLOCKS[code], detail=detail))

        def warn(code, detail=''):
            warnings.append(dict(code=code, label=BLOCKS[code], detail=detail))

        entry = t['side'] == 'buy'
        qty, ref = t.get('qty'), t.get('ref_price')
        if (t.get('symbol') is None or t['side'] not in SIDES or not _finite(qty) or qty <= 0 or not _finite(ref)
                or ref <= 0 or t.get('order_type') not in TYPES or t.get('tif') not in TIFS
                or (t['order_type'] == 'limit' and not _finite(t.get('limit_price')))):
            block('format', '数量、价格、方向、类型或有效期缺失或无效')
            out.append(_verdict(t, blocks, warnings))
            continue
        price = t['limit_price'] if t['order_type'] == 'limit' else ref
        value = qty * price
        if t['session'] != session:
            (block if entry else warn)('session', f"订单日期 {t['session']}，本交易日 {session}")
        key = (t['symbol'], t['side'])
        if key in seen:
            (block if entry else warn)('duplicate', '同一标的同方向本交易日已有订单')
        if not entry:
            have = held.get(t['symbol'], {}).get('qty', 0.0)
            if qty > have * (1 + 1e-9) + 1e-9:
                block('short', f'持有 {have:g}，要卖 {qty:g}')
        else:
            gross = sum(p['qty'] * p['mark'] for p in held.values())
            # 'cost' (paper.RISK_BASES): open profit above the entry price does not count as capital at risk.
            basis = limits.get('risk_basis', 'mark')
            stop_risk = sum(p['qty'] * max(0.0, (min(p['mark'], p.get('entry') or p['mark']) if basis == 'cost'
                                                 else p['mark']) - p['stop'])
                            for p in held.values() if p.get('stop') is not None)
            if t['symbol'] not in limits.get('pool', (t['symbol'],)):
                block('not_in_pool')
            stop = t.get('stop')
            if not _finite(stop):
                block('stop_missing')
            elif stop >= price:
                block('stop_side', f'止损 {stop:.2f}，入场 {price:.2f}')
            else:
                loss, budget = qty * (price - stop), equity * limits['risk_pct'] / 100
                if loss > budget * TOLERANCE:
                    block('max_loss', f'止损亏损约 ${loss:,.2f}，单笔上限 ${budget:,.2f}')
                cap = limits.get('portfolio_risk_cap') or 0
                if cap and stop_risk + loss > equity * cap / 100 * TOLERANCE:
                    block('portfolio_risk', f'加上这笔约 ${stop_risk + loss:,.2f}，上限 ${equity * cap / 100:,.2f}')
            size = value + held.get(t['symbol'], {}).get('qty', 0.0) * price
            if size > equity * limits['position_cap'] / 100 * TOLERANCE:
                block('position_cap', f'约 ${size:,.2f}，上限 ${equity * limits["position_cap"] / 100:,.2f}')
            if gross + value > equity * limits['leverage'] * TOLERANCE:
                block('gross', f'加上这笔约 ${gross + value:,.2f}，上限 ${equity * limits["leverage"]:,.2f}')
            if limits['leverage'] <= 1 and value > cash * TOLERANCE:
                block('cash', f'需要 ${value:,.2f}，现金 ${cash:,.2f}')
            sector = limits.get('sector_cap') or 0
            if sector and t.get('group'):
                used = sum(p['qty'] * p['mark'] for p in held.values() if p.get('group') == t['group'])
                if used + value > equity * sector / 100 * TOLERANCE:
                    block('sector', f"{t['group']} 约 ${used + value:,.2f}，上限 ${equity * sector / 100:,.2f}")
            if value < MIN_ORDER:
                block('min_order', f'${value:,.2f}')
        v = _verdict(t, blocks, warnings)
        out.append(v)
        if v['verdict'] == 'PASS':
            seen.add(key)
            if entry:
                p = held.setdefault(t['symbol'], dict(qty=0.0, mark=price, stop=t.get('stop'), group=t.get('group')))
                p['qty'] += qty
                cash -= value
            else:
                held.setdefault(t['symbol'], dict(qty=0.0, mark=price, stop=None, group=t.get('group')))['qty'] -= qty
                cash += value
    return out


def _verdict(t, blocks, warnings):
    return dict(client_id=t['client_id'], fingerprint=t['fingerprint'], session=t['session'], symbol=t['symbol'],
                side=t['side'], verdict='BLOCK' if blocks else 'PASS', blocks=blocks, warnings=warnings, at=time.time())


# ---- ledger: check -> confirm -> submit -> resolve ----------------------------------------------
def _load(cid):
    with closing(market.db()) as db:
        row = db.execute('SELECT payload FROM order_ledger WHERE client_id=?', (cid,)).fetchone()
    return json.loads(row[0]) if row else None


def _save(rec):
    with closing(market.db()) as db, db:
        db.execute('INSERT OR REPLACE INTO order_ledger VALUES(?,?,?,?,?)',
                   (rec['ticket']['client_id'], rec['ticket']['account'], rec['ticket']['session'], rec['created'],
                    json.dumps(rec, allow_nan=False)))


def _event(rec, state, detail='', **extra):
    rec['state'] = state
    rec['history'].append(dict(at=time.time(), state=state, detail=detail, **extra))
    _save(rec)
    return rec


def record(t, verdict):
    """Store a checked ticket. A ticket already sent (or in doubt) keeps its record and is not re-armed."""
    rec = _load(t['client_id'])
    if rec and rec['state'] in ('submitting', 'accepted', 'unknown', 'filled'):
        raise ValueError(f"{t['symbol']} 这一单已发送或结果未知，不能重新进入确认流程")
    rec = rec or dict(created=time.time(), history=[])
    rec.update(ticket=t, verdict=verdict, reply=None)
    return _event(rec, 'checked' if verdict['verdict'] == 'PASS' else 'blocked',
                  '；'.join(b['label'] for b in verdict['blocks']))


def confirm(cid, reply, session):
    """Record the user's reply word for word; only an explicit yes for this ticket arms it."""
    rec = _load(cid)
    if not rec:
        raise ValueError('没有这张订单')
    t = rec['ticket']
    if rec['state'] != 'checked':
        raise ValueError(f"当前状态「{STATES[rec['state']]}」，不能确认")
    if rec['verdict']['fingerprint'] != fingerprint(t) or t['session'] != session:
        return _event(rec, 'blocked', '订单已改动或不是本交易日，需要重新风控')
    text = str(reply)
    m = YES.match(text)
    named = m and m.group(2)
    if not m or ALL.search(text) or (named and named.upper() != t['symbol'].upper()):
        rec['history'].append(dict(at=time.time(), state='checked', detail='回复不是对这一单的明确确认', reply=text))
        _save(rec)
        return rec
    rec['reply'] = text
    return _event(rec, 'confirmed', '', reply=text)


def submit(cid, broker, session):
    """Send one confirmed ticket. Timeouts and transport errors make it 'unknown', never a retry."""
    if getattr(broker, 'sandbox', False) is not True:
        raise ValueError('只接受沙盒券商；实盘没有开放')
    rec = _load(cid)
    if not rec:
        raise ValueError('没有这张订单')
    t = rec['ticket']
    if rec['state'] != 'confirmed':
        raise ValueError(f"当前状态「{STATES[rec['state']]}」，不能发送")
    if rec['verdict']['fingerprint'] != fingerprint(t) or t['session'] != session:
        return _event(rec, 'blocked', '订单已改动或不是本交易日，需要重新风控和确认')
    _event(rec, 'submitting')  # persisted first: a crash from here on reads as unknown, not as unsent
    try:
        res = broker.submit({k: t[k] for k in ('client_id', 'symbol', 'side', 'qty', 'order_type', 'tif', 'limit_price')})
    except Exception as exc:  # noqa: BLE001 - any transport failure leaves the outcome in doubt
        return _event(rec, 'unknown', f'{type(exc).__name__}: {exc}')
    if res.get('status') == 'accepted':
        return _event(rec, 'accepted', res.get('detail', ''), broker_id=res.get('broker_id'))
    if res.get('status') == 'rejected':
        return _event(rec, 'rejected', res.get('detail', ''))
    return _event(rec, 'unknown', '券商回复无法识别')


def resolve(cid, broker):
    """Ask the broker about an order in doubt. Only a definite answer changes its state."""
    rec = _load(cid)
    if not rec:
        raise ValueError('没有这张订单')
    if rec['state'] not in ('unknown', 'submitting', 'accepted'):
        return rec
    try:
        res = broker.query(cid)
    except Exception as exc:  # noqa: BLE001
        rec['history'].append(dict(at=time.time(), state=rec['state'], detail=f'查询失败：{exc}'))
        _save(rec)
        return rec
    status = (res or {}).get('status')
    if status == 'not_found':
        return _event(rec, 'rejected', '券商确认没有收到这一单；需重新风控和确认后才能再发')
    if status in ('accepted', 'filled', 'rejected', 'cancelled'):
        return _event(rec, status, res.get('detail', ''), filled_qty=res.get('filled_qty'), avg_price=res.get('avg_price'))
    rec['history'].append(dict(at=time.time(), state=rec['state'], detail='券商回复不明确，保持原状态'))
    _save(rec)
    return rec


def ledger(account, session=None):
    with closing(market.db()) as db:
        rows = db.execute('SELECT payload FROM order_ledger WHERE account=? AND (? IS NULL OR session=?) ORDER BY created',
                          (account, session, session)).fetchall()
    return [json.loads(r[0]) for r in rows]


def submitted(account, session):
    """(symbol, side) already sent or in doubt for that session: the duplicate check's memory."""
    return {(r['ticket']['symbol'], r['ticket']['side']) for r in ledger(account, session)
            if r['state'] in ('submitting', 'accepted', 'unknown', 'filled')}


# ---- reconciliation --------------------------------------------------------------------------
def reconcile(local, broker, tolerance=1e-6):
    """Compare local positions {symbol: qty} with the broker's. A failed query halts; so does any gap."""
    try:
        remote = broker.positions()
    except Exception as exc:  # noqa: BLE001
        return dict(ok=False, halt=f'持仓查询失败（{exc}）：不能当作空仓，暂停下单', mismatches=[])
    if remote is None:
        return dict(ok=False, halt='券商没有返回持仓：不能当作空仓，暂停下单', mismatches=[])
    gaps = []
    for symbol in sorted(set(local) | set(remote)):
        a, b = local.get(symbol, 0.0), remote.get(symbol, 0.0)
        if abs(a - b) > tolerance * max(1.0, abs(a), abs(b)):
            gaps.append(dict(symbol=symbol, local=a, broker=b))
    return dict(ok=not gaps, halt=f'{len(gaps)} 个持仓与券商对不上，暂停下单' if gaps else None, mismatches=gaps)


# ---- dry run from a paper account ------------------------------------------------------------
def paper_preview(acc):
    """The tickets a paper account's frozen plan would become at the next open, sized at the last close,
    and the pre-trade check of each. Nothing is recorded or sent; at the open the paper engine re-sizes
    at the real opening prices."""
    import paper  # late: paper does not depend on this module
    plan = acc.get('pending')
    if not plan:
        return dict(session=None, rows=[], skipped=[])
    session = paper.next_session(dt.date.fromisoformat(plan['asof'])).isoformat()
    p = acc['params']
    fee, slip = p['fee_bps'] / 1e4, p['slippage_bps'] / 1e4
    reward = paper.paper_reward(p['strategy'])
    lev = plan.get('leverage', p['leverage'])
    positions = acc['positions']
    tickets, kinds = [], {}
    leaving = {x['symbol'] for x in plan['exits'] if x['symbol'] in positions}
    for x in plan['exits']:
        pos = positions.get(x['symbol'])
        if pos:
            tickets.append(ticket(acc['id'], session, x['symbol'], 'sell', pos['qty'], pos['last_close'], 'exit',
                                  group=pos['group'], note='持有期满' if x['reason'] == 'time' else '离场信号'))
    staying = {s: q for s, q in positions.items() if s not in leaving}
    opens = {s: q['last_close'] for s, q in staying.items()}
    cash = acc['cash'] + sum(positions[s]['qty'] * positions[s]['last_close'] * (1 - slip) * (1 - fee) for s in leaving)
    equity = cash + sum(q['qty'] * opens[s] for s, q in staying.items())
    candidates = []
    for order in plan['entries']:
        if order['symbol'] in positions or not order.get('close'):
            continue
        price = order['close'] * (1 + slip)
        stop = paper.entry_stop(order, price)
        distance = price - stop
        per_risk = price * (1 + fee) - min(stop, order['close']) * (1 - slip) * (1 - fee)
        rate = price * (1 + fee) / per_risk
        candidates.append(dict(order, open=order['close'], price=price, stop=stop, distance=distance, per_risk=per_risk,
                               cost_per_risk=rate, cap='risk_pct' if p['risk_pct'] <= p['position_cap'] / rate else 'position_cap',
                               max_risk=max(0.0, equity * min(p['risk_pct'], p['position_cap'] / rate) / 100)))
    binds = {}
    risks = paper.entry_sizes(candidates, staying, opens, equity, cash, lev, p, (1 - slip) * (1 - fee), binds)
    skipped = []
    for c in candidates:
        qty = risks[c['symbol']] / c['per_risk']
        code = binds.get(c['symbol'], 'risk_pct')
        if qty * c['price'] < paper.MIN_FILL:
            skipped.append(dict(symbol=c['symbol'], code='min_fill' if qty else code,
                                why=paper.SKIPS['min_fill'] if qty else paper.LIMITS[code] + '已满'))
            continue
        tickets.append(ticket(acc['id'], session, c['symbol'], 'buy', qty, c['price'], 'entry', stop=c['stop'],
                              target=c['price'] + reward * c['distance'] if reward else None, group=c['group']))
        kinds[c['symbol']] = code
    state = dict(equity=equity, cash=acc['cash'],
                 positions={s: dict(qty=q['qty'], mark=q['last_close'], stop=q['stop'], group=q['group'], entry=q['entry'])
                            for s, q in positions.items()})
    limits = dict(risk_pct=p['risk_pct'], position_cap=p['position_cap'], leverage=lev,
                  portfolio_risk_cap=p.get('portfolio_risk_cap') or 0, sector_cap=p.get('sector_cap') or 0,
                  risk_basis=p.get('risk_basis', 'mark'),
                  pool=tuple(paper.POOLS[p['pool']]))
    verdicts = check(tickets, state, limits, session, submitted(acc['id'], session))
    rows = [dict(t, verdict=v['verdict'], blocks=v['blocks'], warnings=v['warnings'],
                 limit=kinds.get(t['symbol']) if t['side'] == 'buy' else None,
                 limit_label=paper.LIMITS.get(kinds.get(t['symbol'])) if t['side'] == 'buy' else None,
                 max_loss=t['qty'] * (t['ref_price'] - t['stop']) if t.get('stop') is not None else None)
            for t, v in zip(tickets, verdicts)]
    return dict(session=session, asof=plan['asof'], rows=rows, skipped=skipped,
                note='按最近收盘价估算的预演：不记录、不发送。开盘时模拟盘按真实开盘价重新定股数。')


# ---- sandbox broker (tests and dry runs only) ---------------------------------------------------
class SandboxBroker:
    """In-memory stand-in with a broker's habits: it rejects a reused client id and can be told to fail."""
    sandbox = True

    def __init__(self, positions=None):
        self.orders, self.held = {}, dict(positions or {})
        self.fail_next = None   # 'timeout' (raises after accepting), 'drop' (raises before), 'reject'
        self.query_fails = False

    def submit(self, order):
        cid = order['client_id']
        if self.fail_next == 'drop':
            self.fail_next = None
            raise ConnectionError('连接中断')
        if cid in self.orders:
            return dict(status='rejected', detail='client order id 已存在')
        if self.fail_next == 'reject':
            self.fail_next = None
            return dict(status='rejected', detail='沙盒拒绝')
        self.orders[cid] = dict(order, status='accepted', broker_id='sb-' + cid[-6:])
        if self.fail_next == 'timeout':
            self.fail_next = None
            raise TimeoutError('等待回复超时')
        return dict(status='accepted', broker_id=self.orders[cid]['broker_id'])

    def query(self, cid):
        if self.query_fails:
            raise ConnectionError('查询失败')
        o = self.orders.get(cid)
        return dict(status=o['status']) if o else dict(status='not_found')

    def positions(self):
        return dict(self.held)


init()

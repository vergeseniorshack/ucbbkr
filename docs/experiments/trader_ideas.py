"""Research-only: turn ideas from the Trader-Archives into fixed, causal rules and test them
with the app's own basket engine (common split, pooled trades, same costs, same checks).
Reads cached 10-year daily bars only; never fetches, never modifies the app.

Run from the project root after the long histories are cached (run a basket backtest once):
    python3 docs/experiments/trader_ideas.py stock etf
"""
import datetime as dt
import math
import statistics
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
import basket
import market
import strategy as S

NY = ZoneInfo('America/New_York')
P = dict(capital=10000, fee_bps=10, slippage_bps=5, risk_pct=1, max_position_pct=25)
day = lambda t: dt.datetime.fromtimestamp(t, NY).date()
ORIGINAL_BACKTEST = basket.backtest


def bars_of(sym):
    v = market.peek(f'bars:{sym}:1d:long')
    return v['bars'] if v and len(v.get('bars', [])) > 300 else None


def load_pool(kind):
    _, syms = basket.resolve({'basket': kind})
    return {s: b for s in syms if (b := bars_of(s))}


def sma(values, n):
    out, run = [None] * len(values), 0.0
    for i, v in enumerate(values):
        run += v
        if i >= n:
            run -= values[i - n]
        if i >= n - 1:
            out[i] = run / n
    return out


SPY = bars_of('SPY')
spy_close = [b['close'] for b in SPY]
spy_ema50 = S.ema(spy_close, 50)
SPY_BY_DAY = {}
for i, b in enumerate(SPY):
    hi = max(spy_close[max(0, i - 251):i + 1])
    SPY_BY_DAY[day(b['time'])] = dict(close=b['close'], ema50=spy_ema50[i], back63=spy_close[i - 63] if i >= 63 else None,
                                     dd=b['close'] / hi - 1)

SYMOF = {}      # id(bars) -> symbol
LEADER = {}     # symbol -> list[bool]: 126-bar return in the pool's top 30% on that date


def build_leaders(pool, look=126, top=0.30):
    by_day = {}
    for s, bars in pool.items():
        SYMOF[id(bars)] = s
        for i in range(look, len(bars)):
            by_day.setdefault(day(bars[i]['time']), []).append(bars[i]['close'] / bars[i - look]['close'] - 1)
    cut = {d: sorted(v)[int(len(v) * (1 - top))] for d, v in by_day.items() if len(v) >= 5}
    for s, bars in pool.items():
        LEADER[s] = [i >= look and day(bars[i]['time']) in cut and
                     bars[i]['close'] / bars[i - look]['close'] - 1 >= cut[day(bars[i]['time'])] for i in range(len(bars))]


# ---- filters -------------------------------------------------------------------------------
def htf_ok(bars):
    """顺大逆小: a 30-week (150-day) average that price is above and that is rising over 4 weeks."""
    c = [b['close'] for b in bars]
    m = sma(c, 150)
    return [m[i] is not None and i >= 170 and m[i - 20] is not None and c[i] > m[i] and m[i] > m[i - 20] for i in range(len(bars))]


def rs_ok(bars, i):
    row = SPY_BY_DAY.get(day(bars[i]['time']))
    if i < 63 or not row or row['back63'] is None:
        return False
    return bars[i]['close'] / bars[i - 63]['close'] > row['close'] / row['back63']


def make(rule, htf=False, leader=False, rs=False, climax=False, entry=None):
    def build(bars):
        sig, f = S.signals(bars, 'medium', rule)
        h = htf_ok(bars) if htf else None
        lead = LEADER.get(SYMOF.get(id(bars))) if leader else None
        vol = [b.get('volume') or 0 for b in bars]
        vavg = sma(vol, 50)
        e = entry(bars, f) if entry else None
        out = []
        for i, x in enumerate(sig):
            enter = (e[i] if e else x['enter'])
            enter = enter and (not htf or h[i]) and (not leader or (lead and lead[i])) and (not rs or rs_ok(bars, i))
            exit_ = x['exit']
            if climax and vavg[i] and f['atr'][i]:
                # 人声鼎沸: far above the slow average on a volume burst.
                exit_ = exit_ or ((bars[i]['close'] - f['slow'][i]) / f['atr'][i] > 4 and vol[i] > 2.5 * vavg[i])
            out.append(dict(enter=enter, exit=exit_, atr=x['atr']))
        return out
    return build


def high52(bars, f):
    """Leave the long base: close above every high of the prior 252 bars, in the slow trend."""
    return [i >= 252 and bars[i]['close'] > f['slow'][i] and bars[i]['close'] > max(b['high'] for b in bars[i - 252:i])
            for i in range(len(bars))]


def squeeze20(bars, f):
    """百天主升浪 proxy: 20-bar breakout when ATR% sits in the lowest 30% of its past year."""
    pct = [f['atr'][i] / bars[i]['close'] if f['atr'][i] else None for i in range(len(bars))]
    out = []
    for i in range(len(bars)):
        ok = i >= 272 and pct[i] is not None and bars[i]['close'] > f['slow'][i] and bars[i]['close'] > max(b['high'] for b in bars[i - 20:i])
        if ok:
            hist = sorted(p for p in pct[i - 252:i] if p is not None)
            ok = pct[i] <= hist[int(len(hist) * 0.3)]
        out.append(ok)
    return out


def dip(spy=None, dry=False):
    """美股 60% 规律: buy a long-term uptrend after a 20–35% fall from its 1-year high, on a turn day.
    Exit when price is back within 3% of that high. spy='calm' requires SPY within 10% of its high,
    spy='panic' requires SPY at least 10% below. dry=True adds 无人问津 (volume drying up)."""
    def build(bars):
        c = [b['close'] for b in bars]
        m200 = sma(c, 200)
        vol = [b.get('volume') or 0 for b in bars]
        v20, v120 = sma(vol, 20), sma(vol, 120)
        atr = S.features(bars, 'medium')['atr']
        out = []
        for i, b in enumerate(bars):
            enter = exit_ = False
            if i >= 320 and m200[i] and m200[i - 120]:
                hi = max(c[i - 251:i + 1])
                dd = c[i] / hi - 1
                enter = -0.35 <= dd <= -0.20 and m200[i] > m200[i - 120] and c[i] > bars[i - 1]['high']
                row = SPY_BY_DAY.get(day(b['time']))
                if spy == 'calm':
                    enter = enter and row is not None and row['dd'] > -0.10
                if spy == 'panic':
                    enter = enter and row is not None and row['dd'] <= -0.10
                if dry:
                    enter = enter and v120[i] and v20[i] < 0.8 * v120[i]
                exit_ = c[i] >= 0.97 * hi
            out.append(dict(enter=enter, exit=exit_, atr=atr[i]))
        return out
    return build


# ---- engine hooks --------------------------------------------------------------------------
def stale_backtest(stale_bars, stale_r):
    """保质期: a copy of the app's backtest that also exits at the next open when, after
    `stale_bars` bars, the close has not reached entry + stale_r × initial risk distance."""
    def bt(bars, horizon='medium', strategy='trend', capital=10000, fee_bps=10, slippage_bps=5, risk_pct=1,
           max_position_pct=25, start_index=None, end_index=None, sig=None):
        p = S.HORIZONS[horizon]
        reward = S.reward_for(strategy, horizon)
        start = max(p['slow'] + 1, start_index or 0)
        end = min(len(bars), end_index or len(bars))
        fee, slip = fee_bps / 10000, slippage_bps / 10000
        cash, position, trades, curve, exposure = capital, None, [], [], 0

        def close(price, i, reason):
            nonlocal cash, position
            fill = price * (1 - slip)
            proceeds = position['qty'] * fill * (1 - fee)
            cash += proceeds
            pnl = proceeds - position['cost']
            trades.append({'entry_time': position['time'], 'exit_time': bars[i]['time'], 'entry': position['entry'], 'exit': fill,
                           'qty': position['qty'], 'pnl': pnl, 'return_pct': 100 * pnl / position['cost'],
                           'r': pnl / position['risk'] if position['risk'] > 0 else None, 'reason': reason, 'bars': i - position['index'] + 1})
            position = None
        for i in range(start, end):
            b = bars[i]
            exited = False
            if position:
                held = i - position['index']
                if b['open'] <= position['stop']:
                    close(b['open'], i, 'gap_stop'); exited = True
                elif b['open'] >= position['target']:
                    close(position['target'], i, 'take_profit'); exited = True
                elif sig[i - 1]['exit'] or held >= p['hold']:
                    close(b['open'], i, 'signal_or_time'); exited = True
                elif held == stale_bars and bars[i - 1]['close'] < position['entry'] + stale_r * position['distance']:
                    close(b['open'], i, 'stale'); exited = True
            if not position and not exited and sig[i - 1]['enter'] and not sig[i - 1]['exit']:
                entry = b['open'] * (1 + slip)
                distance = max(sig[i - 1]['atr'] * p['atr'], entry * .015)
                stop = max(.000001, entry - distance)
                per_risk = entry * (1 + fee) - stop * (1 - slip) * (1 - fee)
                qty = min(cash * risk_pct / 100 / per_risk, cash * max_position_pct / 100 / (entry * (1 + fee)))
                cost = qty * entry * (1 + fee)
                cash -= cost
                position = {'entry': entry, 'qty': qty, 'cost': cost, 'risk': qty * per_risk, 'stop': stop, 'distance': distance,
                            'target': entry + reward * distance if reward else math.inf, 'time': b['time'], 'index': i}
            if position:
                exposure += 1
                if b['low'] <= position['stop']:
                    close(position['stop'], i, 'stop_loss')
                elif b['high'] >= position['target']:
                    close(position['target'], i, 'take_profit')
            if i == end - 1 and position:
                close(b['close'], i, 'end_of_test')
            curve.append({'time': b['time'], 'value': cash + (position['qty'] * b['close'] * (1 - slip) * (1 - fee) if position else 0)})
        bentry = bars[start]['open'] * (1 + slip)
        bqty = capital / (bentry * (1 + fee))
        benchmark = [{'time': b['time'], 'value': bqty * b['close'] * (1 - slip) * (1 - fee)} for b in bars[start:end]]
        metrics = S.summarize(trades, curve, benchmark, capital, 100 * exposure / (end - start))
        return {'strategy': strategy, 'horizon': horizon, 'start': bars[start]['time'], 'end': bars[end - 1]['time'], 'bars': end - start,
                'metrics': metrics, 'equity': curve, 'benchmark': benchmark, 'trades': trades, 'status': S.sample_status(len(trades))}
    return bt


@contextmanager
def horizon(**changes):
    saved = dict(S.HORIZONS['medium'])
    S.HORIZONS['medium'].update(changes)
    try:
        yield
    finally:
        S.HORIZONS['medium'].clear()
        S.HORIZONS['medium'].update(saved)


def run(histories, variants, bt=None, **changes):
    makers = {vid: fn for vid, _, fn in variants}
    cache = {}

    def signals(bars, _h, vid):
        key = (id(bars), vid)
        if key not in cache:
            cache[key] = makers[vid](bars)
        return cache[key], None
    basket.signals = signals
    basket.STRATEGIES = [dict(id=vid, name=name) for vid, name, _ in variants]
    basket.backtest = bt or ORIGINAL_BACKTEST
    try:
        with horizon(**changes):
            return basket.evaluate(histories, 'medium', P)
    finally:
        basket.backtest = ORIGINAL_BACKTEST


def alpha_beta(res):
    """Daily regression of the pooled strategy curve on the pooled buy-and-hold curve."""
    a = {p['time']: p['value'] for p in res['full']['equity']}
    b = {p['time']: p['value'] for p in res['full']['benchmark']}
    t = sorted(set(a) & set(b))
    ra = [a[y] / a[x] - 1 for x, y in zip(t, t[1:])]
    rb = [b[y] / b[x] - 1 for x, y in zip(t, t[1:])]
    ma, mb = statistics.mean(ra), statistics.mean(rb)
    var = sum((y - mb) ** 2 for y in rb)
    beta = sum((x - ma) * (y - mb) for x, y in zip(ra, rb)) / var
    years = (t[-1] - t[0]) / S.YEAR
    per_year = len(ra) / years
    alpha = (ma - beta * mb) * per_year * 100
    resid = [x - beta * y for x, y in zip(ra, rb)]
    sd = statistics.stdev(resid) * math.sqrt(per_year) * 100
    return beta, alpha, alpha / sd if sd else None


def row(r):
    f, t, st, c = r['full']['metrics'], r['test'], r['stress'], r['checks']
    fmt = lambda v, d=2: '   —' if v is None else f'{v:+.{d}f}'
    beta, alpha, ir = alpha_beta(r)
    return (f"{r['name']:<28} {f['trades']:>5} {f['win_rate'] or 0:5.1f}% {fmt(f['avg_r']):>6}R PF {f['profit_factor'] or 0:4.2f} | "
            f"{t['trades']:>4} {t['win_rate'] or 0:5.1f}% {fmt(t['avg_r']):>6}R 2x {fmt(st['avg_r'], 3):>7}R | "
            f"β {beta:4.2f} α {alpha:+5.2f}%/y IR {fmt(ir):>5} exp {f['exposure_pct']:4.1f}% | {c['passed']}/{c['total']} {c['label']}")


HEAD = (f"{'variant':<28} {'n':>5} {'win':>6} {'avgR':>7} {'PF':>7} | {'hold':>4} {'win':>6} {'avgR':>7} {'2x':>10} | "
        f"beta / alpha vs equal-weight buy&hold | checks")


def show(title, res):
    print(f'-- {title} --', flush=True)
    for r in res['results']:
        print(row(r), flush=True)


if __name__ == '__main__':
    t0 = time.time()
    for pool in sys.argv[1:] or ('stock', 'etf'):
        H = load_pool(pool)
        build_leaders(H)
        print(f'\n===== {pool} pool · {len(H)} symbols · daily medium · 10+5 bps · cache only =====')
        print(HEAD)
        A = []
        for rid, name in (('trend', '双均线'), ('breakout', '突破')):
            A += [(rid, name, make(rid)), (rid + '+htf', name + ' +顺大逆小', make(rid, htf=True)),
                  (rid + '+lead', name + ' +只做龙头', make(rid, leader=True)),
                  (rid + '+rs', name + ' +强于大盘', make(rid, rs=True)),
                  (rid + '+htf+lead', name + ' +顺大+龙头', make(rid, htf=True, leader=True))]
        A += [('high52', '一年新高突破', make('breakout', entry=high52)), ('squeeze', '收敛后突破', make('breakout', entry=squeeze20))]
        show('A. 2.5R target · entry filters from the archive', run(H, A))
        B = [('run', '双均线·不设止盈', make('trend')), ('run+htf', '不设止盈 +顺大逆小', make('trend', htf=True)),
             ('run+lead', '不设止盈 +只做龙头', make('trend', leader=True)),
             ('run+climax', '不设止盈 +人声鼎沸离场', make('trend', climax=True)),
             ('run+lead+climax', '不设止盈 +龙头 +鼎沸离场', make('trend', leader=True, climax=True)),
             ('brk-run+lead', '突破·不设止盈 +龙头', make('breakout', leader=True)),
             ('high52-run', '一年新高·不设止盈', make('breakout', entry=high52))]
        resB = run(H, B, reward=50)
        show('B. no fixed target (exit on stop / slow MA / 40 bars)', resB)
        C = [('trend', '双均线 · 保质期 10 根/0.5R', make('trend')), ('run', '不设止盈 · 保质期 10 根/0.5R', make('trend'))]
        resC1 = run(H, C[:1], bt=stale_backtest(10, 0.5))
        resC2 = run(H, C[1:], bt=stale_backtest(10, 0.5), reward=50)
        resC3 = run(H, [('run20', '不设止盈 · 保质期 20 根/1R', make('trend'))], bt=stale_backtest(20, 1.0), reward=50)
        show('C. 保质期 (time-expiry exit for trades that have not moved)', {'results': resC1['results'] + resC2['results'] + resC3['results']})
        D = [('dip', '回撤 20–35% 买入', dip()), ('dip-calm', '回撤买入 · 大盘健康', dip('calm')),
             ('dip-panic', '回撤买入 · 大盘回撤≥10%', dip('panic')), ('dip-dry', '回撤买入 · 无人问津', dip(dry=True))]
        show('D. 美股 60% 规律 (4 ATR stop, exit near prior high, 120-bar cap)', run(H, D, atr=4.0, reward=50, hold=120))
        # E. 卖出区慢慢卖: half the position at the 2.5R target, half without target = average of the two sleeves.
        resT = run(H, [('trend', '双均线', make('trend'))])
        tr, rn = resT['results'][0]['full'], resB['results'][0]['full']
        a = {p['time']: p['value'] for p in tr['equity']}
        b = {p['time']: p['value'] for p in rn['equity']}
        times = sorted(set(a) & set(b))
        total = len(resT['symbols']) * P['capital']
        print('-- E. 卖出区慢慢卖 · scale out half at 2.5R, let half run (pooled full sample) --')
        for name, curve in (('2.5R target', [{'time': t, 'value': a[t]} for t in times]),
                            ('no target', [{'time': t, 'value': b[t]} for t in times]),
                            ('half + half', [{'time': t, 'value': (a[t] + b[t]) / 2} for t in times])):
            st = S.curve_stats(curve, total)
            print(f"{name:<12} return {100 * (curve[-1]['value'] / total - 1):+7.2f}%  maxDD {st['drawdown_pct']:5.2f}%  "
                  f"sharpe {st['sharpe'] or 0:5.2f}  calmar {st['calmar'] or 0:5.2f}")
        print(f'elapsed {time.time() - t0:.0f}s', flush=True)

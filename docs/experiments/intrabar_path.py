# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Research-only: how much the intrabar path assumption matters (idea from NautilusTrader bar execution).

When one bar touches both the protective stop and the take-profit, OHLC alone cannot say which came first.
The app's engine assumes the stop (conservative). NautilusTrader's bar execution walks Open-High-Low-Close by
default (for a long position: the target first) and offers an adaptive path that visits the extreme nearer
the open first. This replays the app rules that keep a fixed target (trend, breakout, chan) on the pools'
10-year daily bars under three path assumptions. Where 1h bars exist (about the last 2 years for US, 1 year
for crypto) it also resolves each ambiguous daily bar from the hourly path and scores the three heuristics.

Fixed before running: costs as the app's backtest (10 bps fee, 5 bps slippage), medium and long horizons,
today's pool constituents (survivorship), trades pooled across symbols and treated as independent.

    python3 docs/experiments/intrabar_path.py
"""
import datetime as dt
import math
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
import basket  # noqa: E402
import market  # noqa: E402
import strategy as S  # noqa: E402
from us_sessions import NY  # noqa: E402

P = dict(capital=10000, fee_bps=10, slippage_bps=5, risk_pct=1, max_position_pct=25)
RULES = ['trend', 'breakout', 'chan']
HORIZONS = ['medium', 'long']
PATHS = ['stop_first', 'ohlc', 'adaptive']


def daily(sym):
    v = market.peek(f'bars:{sym}:1d:long')
    return v['bars'] if v and len(v.get('bars', [])) > 300 else None


def hourly(sym, crypto):
    """1h bars grouped by the daily candle's date (NY date for US, UTC date for crypto)."""
    try:
        bars = market.history(sym, '1h', long=True, ttl=30 * 86400)['bars']
    except ValueError:
        return {}
    out = defaultdict(list)
    for b in bars:
        out[date_of(b['time'], crypto)].append(b)
    return out


def date_of(t, crypto):
    return dt.datetime.fromtimestamp(t, dt.timezone.utc if crypto else NY).date()


def choose(path, b, stop, target, hours, crypto):
    """'stop' or 'target' for a bar that touched both; hourly returns None when it cannot tell."""
    if path == 'stop_first':
        return 'stop'
    if path == 'ohlc':
        return 'target'                      # Open -> High -> Low -> Close: a long meets its target first
    if path == 'adaptive':
        return 'target' if b['high'] - b['open'] <= b['open'] - b['low'] else 'stop'
    for h in hours.get(date_of(b['time'], crypto), []):
        lo, hi = h['low'] <= stop, h['high'] >= target
        if lo and hi:
            return None                      # both inside one hour as well
        if lo:
            return 'stop'
        if hi:
            return 'target'
    return None


def run(bars, horizon, rule, path, hours=None, crypto=False, log=None):
    """The app's backtest loop (strategy.backtest) with the same-bar choice made by `path`."""
    sig, _ = S.signals(bars, horizon, rule)
    p = S.HORIZONS[horizon]
    reward = S.reward_for(rule, horizon)
    start = p['slow'] + 1
    fee, slip = P['fee_bps'] / 1e4, P['slippage_bps'] / 1e4
    cash, position, trades = P['capital'], None, []

    def close(price, i, reason):
        nonlocal cash, position
        fill = max(1e-6, price * (1 - slip))
        proceeds = position['qty'] * fill * (1 - fee)
        pnl = proceeds - position['cost']
        cash += proceeds
        trades.append(dict(time=position['time'], r=pnl / position['risk'] if position['risk'] > 0 else None, reason=reason))
        position = None

    for i in range(start, len(bars)):
        b = bars[i]
        exited = False
        if position:
            if b['open'] <= position['stop']:
                close(b['open'], i, 'gap_stop'); exited = True
            elif b['open'] >= position['target']:
                close(position['target'], i, 'take_profit'); exited = True
            elif sig[i - 1]['exit'] or i - position['index'] >= p['hold']:
                close(b['open'], i, 'signal_or_time'); exited = True
        if not position and not exited and sig[i - 1]['enter'] and not sig[i - 1]['exit']:
            entry = b['open'] * (1 + slip)
            distance = max(sig[i - 1]['atr'] * p['atr'], entry * .015)
            stop = max(1e-6, entry - distance)
            per_risk = entry * (1 + fee) - min(stop, b['open']) * (1 - slip) * (1 - fee)
            qty = min(cash * P['risk_pct'] / 100 / per_risk, cash * P['max_position_pct'] / 100 / (entry * (1 + fee)))
            cost = qty * entry * (1 + fee)
            cash -= cost
            position = dict(entry=entry, qty=qty, cost=cost, risk=qty * per_risk, stop=stop, time=b['time'], index=i,
                            target=entry + reward * distance if reward else math.inf)
        if position:
            if b['open'] <= position['stop']:
                close(b['open'], i, 'gap_stop')
            else:
                lo, hi = b['low'] <= position['stop'], b['high'] >= position['target']
                if lo and hi:
                    first = choose(path, b, position['stop'], position['target'], hours or {}, crypto)
                    if log is not None:
                        log.append(dict(time=b['time'], first=first, bar=b, stop=position['stop'], target=position['target']))
                    hi = first == 'target'
                    lo = not hi
                if lo:
                    close(position['stop'], i, 'stop_loss')
                elif hi:
                    close(position['target'], i, 'take_profit')
        if i == len(bars) - 1 and position:
            close(b['close'], i, 'end_of_test')
    return trades


def mean(xs):
    return statistics.fmean(xs) if xs else float('nan')


def check_equivalence(pool):
    """stop_first must reproduce the app's own backtest trade for trade."""
    for sym, bars in list(pool.items())[:4]:
        for rule in RULES:
            ref = S.backtest(bars, 'medium', rule, **P)['trades']
            got = run(bars, 'medium', rule, 'stop_first')
            assert len(ref) == len(got), (sym, rule, len(ref), len(got))
            assert all(abs((a['r'] or 0) - (b['r'] or 0)) < 1e-9 for a, b in zip(ref, got)), (sym, rule)


def main():
    t0 = time.time()
    for kind in ['etf', 'stock', 'crypto']:
        _, syms = basket.resolve({'basket': kind})
        crypto = kind == 'crypto'
        pool = {s: b for s in syms if (b := daily(s))}
        if not pool:
            continue
        check_equivalence(pool)
        hours = {s: hourly(s, crypto) for s in pool}
        first_hour = {s: min((hs[0]['time'] for hs in h.values()), default=None) for s, h in hours.items()}
        print(f'\n=== {kind} · {len(pool)} 只（1h 覆盖 {sum(1 for h in hours.values() if h)} 只）')
        print('规则/周期          交易   同根双触  占交易   平均R: 止损优先  OHLC默认  自适应 | 1h窗口: 双触 可判 止损先 | 判对率: 止损优先 OHLC 自适应 | 1h窗口平均R: 止损优先 1h真值')
        for horizon in HORIZONS:
            for rule in RULES:
                rs = {path: [] for path in PATHS}
                amb = 0
                n = 0
                for sym, bars in pool.items():
                    for path in PATHS:
                        log = [] if path == 'stop_first' else None
                        trades = run(bars, horizon, rule, path, log=log)
                        rs[path] += [t['r'] for t in trades if t['r'] is not None]
                        if path == 'stop_first':
                            amb += len(log)
                            n += len(trades)
                # Hourly truth on the window that has 1h bars: replay with the hourly choice and score heuristics.
                events, win_true, win_stop = [], [], []
                for sym, bars in pool.items():
                    since = first_hour[sym]
                    if since is None:
                        continue
                    log = []
                    truth = run(bars, horizon, rule, 'hourly', hours[sym], crypto, log)
                    base = run(bars, horizon, rule, 'stop_first')
                    win_true += [t['r'] for t in truth if t['r'] is not None and t['time'] >= since]
                    win_stop += [t['r'] for t in base if t['r'] is not None and t['time'] >= since]
                    events += [e for e in log if e['time'] >= since]
                known = [e for e in events if e['first']]
                score = {path: sum(choose(path, e['bar'], e['stop'], e['target'], {}, crypto) == e['first'] for e in known)
                         for path in PATHS}
                share = lambda k: f'{100 * k / len(known):5.0f}%' if known else '    —'
                stop_share = sum(e['first'] == 'stop' for e in known)
                print(f'{rule:9s} {horizon:6s} {n:6d} {amb:8d} {100 * amb / max(n, 1):6.2f}%   '
                      f'{mean(rs["stop_first"]):+8.3f} {mean(rs["ohlc"]):+8.3f} {mean(rs["adaptive"]):+8.3f} | '
                      f'{len(events):5d} {len(known):4d} {share(stop_share)} | '
                      f'{share(score["stop_first"])} {share(score["ohlc"])} {share(score["adaptive"])} | '
                      f'{mean(win_stop):+7.3f} {mean(win_true):+7.3f}')
    short_horizon()
    tight_check()
    print(f'\n用时 {time.time() - t0:.0f}s')


def short_horizon():
    """Short-horizon rules on the cached 1h bars: how often one hourly bar touches both levels."""
    print('\n=== 短期参数 · 1 小时 K 线（止损优先口径下的同根双触）')
    for kind in ['etf', 'stock', 'crypto']:
        _, syms = basket.resolve({'basket': kind})
        n = amb = 0
        for s in syms:
            v = market.peek(f'bars:{s}:1h:long')
            if not v or len(v['bars']) < 300:
                continue
            for rule in RULES:
                log = []
                n += len(run(v['bars'], 'short', rule, 'stop_first', log=log))
                amb += len(log)
        print(f'{kind:7s} 交易 {n:6d}  同根双触 {amb:3d}  {100 * amb / max(n, 1):.2f}%')


def tight_check():
    """Detection check: with a deliberately tight stop (0.3 ATR, floor 1.5%) and target (0.5 R) the paths must differ."""
    reward, medium = S.reward_for, S.HORIZONS['medium']
    S.reward_for = lambda rule, horizon: .5
    S.HORIZONS['medium'] = dict(medium, atr=.3)
    try:
        bars = daily('NVDA')
        log = []
        run(bars, 'medium', 'trend', 'stop_first', log=log)
        r = {p: mean([t['r'] for t in run(bars, 'medium', 'trend', p) if t['r'] is not None]) for p in PATHS}
        print(f'\n=== 检测核对 · NVDA 双均线，止损 0.3 ATR、止盈 0.5 R：同根双触 {len(log)} 次；平均 R '
              + '  '.join(f'{p} {v:+.3f}' for p, v in r.items()))
    finally:
        S.reward_for, S.HORIZONS['medium'] = reward, medium


if __name__ == '__main__':
    main()

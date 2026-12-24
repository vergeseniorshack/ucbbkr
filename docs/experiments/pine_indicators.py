# free signals: https://194-242-56-10.sslip.io/m/gh
"""Research-only: do the classic studies from piecioshka/tradingview-pine-scripts work as rules?

Each indicator's own textbook signal becomes a fixed, causal entry/exit, then runs through the
app's basket engine (common split, pooled trades, 10+5 bps, same health checks) on the cached
10-year daily pools. Indicator math is backend/indicators.py, the same code the chart mirrors.
Reads the cache only; never fetches, never modifies the app.

    python3 docs/experiments/pine_indicators.py stock etf
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import trader_ideas as T  # noqa: E402  (shares the harness: pools, engine hooks, alpha/beta row)
import indicators as ind  # noqa: E402
import strategy as S  # noqa: E402


def cross_up(a, b, i):
    return None not in (a[i], a[i - 1], b[i], b[i - 1]) and a[i] > b[i] and a[i - 1] <= b[i - 1]


def cross_down(a, b, i):
    return cross_up(b, a, i)


_STUDIES = {}


def studies(bars):
    hit = _STUDIES.get(id(bars))
    if hit and hit[0] is bars:  # several variants share one symbol's studies
        return hit[1]
    c = [b['close'] for b in bars]
    r = ind.rsi(c)
    out = dict(c=c, rsi=r, bb=ind.bollinger(c), macd=ind.macd(c), st=ind.stochastic(bars), g=ind.gmma(c),
               dens=ind.density(bars), div=ind.divergences(bars, r), sma50=ind.sma(c, 50), sma200=ind.sma(c, 200),
               atr=S.features(bars, 'medium')['atr'])
    out['roc'] = [None] * 9 + [100 * (c[i] / c[i - 9] - 1) for i in range(9, len(c))]
    _STUDIES[id(bars)] = (bars, out)
    return out


def rule(enter, exit_, trend=False):
    """enter/exit: (bars, s, i) -> bool. trend=True also requires close above the 200-day SMA."""
    def build(bars):
        s = studies(bars)
        out = []
        for i in range(len(bars)):
            ok = i > 0
            e = ok and enter(bars, s, i) and (not trend or (s['sma200'][i] is not None and s['c'][i] > s['sma200'][i]))
            out.append(dict(enter=bool(e), exit=bool(ok and exit_(bars, s, i)), atr=s['atr'][i]))
        return out
    return build


def runner(filter_=None):
    """The app's default dual-MA entry (no fixed target) with an optional indicator filter at entry."""
    def build(bars):
        sig, _ = S.signals(bars, 'medium', 'trend')
        if not filter_:
            return sig
        s = studies(bars)
        return [dict(x, enter=x['enter'] and bool(filter_(bars, s, i))) for i, x in enumerate(sig)]
    return build


# ---- indicator signals, as the Pine scripts define them ----------------------------------------
never = lambda b, s, i: False
bb_enter = lambda b, s, i: cross_down(s['c'], s['bb']['lower'], i)               # close crosses under lower band
bb_exit = lambda b, s, i: s['bb']['mid'][i] is not None and s['c'][i] >= s['bb']['mid'][i]
rsi_enter = lambda b, s, i: s['rsi'][i] is not None and s['rsi'][i - 1] is not None and s['rsi'][i] < 30 <= s['rsi'][i - 1]
rsi_exit = lambda b, s, i: s['rsi'][i] is not None and s['rsi'][i] > 50
st_enter = lambda b, s, i: cross_up(s['st']['k'], s['st']['d'], i) and s['st']['k'][i - 1] < 20
st_exit = lambda b, s, i: cross_down(s['st']['k'], s['st']['d'], i) and s['st']['k'][i - 1] > 80
div_enter = lambda b, s, i: s['div'][i] == 1
div_exit = lambda b, s, i: s['rsi'][i] is not None and s['rsi'][i] > 70
acc_enter = lambda b, s, i: s['dens'][i] == 1
acc_exit = lambda b, s, i: s['dens'][i] == -1
macd_enter = lambda b, s, i: cross_up(s['macd']['macd'], s['macd']['signal'], i)
macd_low = lambda b, s, i: macd_enter(b, s, i) and s['macd']['macd'][i] < 0
macd_exit = lambda b, s, i: cross_down(s['macd']['macd'], s['macd']['signal'], i)
golden_enter = lambda b, s, i: cross_up(s['sma50'], s['sma200'], i)
golden_exit = lambda b, s, i: cross_down(s['sma50'], s['sma200'], i)
roc_enter = lambda b, s, i: s['roc'][i] is not None and s['roc'][i - 1] is not None and s['roc'][i] > 0 >= s['roc'][i - 1]
roc_exit = lambda b, s, i: s['roc'][i] is not None and s['roc'][i] < 0


def gmma_split(s, i):
    lo = min(x[i] for x in s['g']['short'] if x[i] is not None) if all(x[i] is not None for x in s['g']['short'] + s['g']['long']) else None
    return None if lo is None else (lo, max(x[i] for x in s['g']['long']), max(x[i] for x in s['g']['short']), min(x[i] for x in s['g']['long']))


def gmma_enter(b, s, i):
    """Guppy: the whole short group lifts clear of a long group that is itself rising."""
    now, before = gmma_split(s, i), gmma_split(s, i - 1)
    if not now or not before or i < 5 or s['g']['long'][-1][i - 5] is None:
        return False
    rising = all(x[i] > x[i - 5] for x in s['g']['long'])
    return now[0] > now[1] and not before[0] > before[1] and rising


def gmma_exit(b, s, i):
    now = gmma_split(s, i)
    return bool(now) and now[2] < now[3]  # short group fully below the long group


def bandwidth_low(s, i, look=252, q=0.2):
    if i < look + 20 or s['bb']['mid'][i] is None:
        return False
    bw = [(s['bb']['upper'][k] - s['bb']['lower'][k]) / s['bb']['mid'][k] for k in range(i - look, i) if s['bb']['mid'][k]]
    return sorted(bw)[int(len(bw) * q)] >= (s['bb']['upper'][i - 1] - s['bb']['lower'][i - 1]) / s['bb']['mid'][i - 1]


squeeze_enter = lambda b, s, i: cross_up(s['c'], s['bb']['upper'], i) and bandwidth_low(s, i)
below_mid = lambda b, s, i: s['bb']['mid'][i] is not None and s['c'][i] < s['bb']['mid'][i]  # breakout fails back under the mean

# Filters applied at the runner's entry bar.
not_overbought = lambda b, s, i: s['rsi'][i] is not None and s['rsi'][i] < 70
macd_positive = lambda b, s, i: s['macd']['hist'][i] is not None and s['macd']['hist'][i] > 0
no_distribution = lambda b, s, i: -1 not in s['dens'][max(0, i - 9):i + 1]
inside_band = lambda b, s, i: s['bb']['upper'][i] is not None and s['c'][i] < s['bb']['upper'][i]
gmma_aligned = lambda b, s, i: (lambda g: bool(g) and g[0] > g[1])(gmma_split(s, i))


if __name__ == '__main__':
    t0 = time.time()
    for pool in sys.argv[1:] or ('stock', 'etf'):
        H = T.load_pool(pool)
        print(f'\n===== {pool} pool · {len(H)} symbols · daily · 10+5 bps · cache only · indicators from piecioshka/tradingview-pine-scripts =====')
        print(T.HEAD)
        A = [('bb', '布林下轨回归 → 中轨离场', rule(bb_enter, bb_exit)), ('bb+200', '布林下轨回归 +200 日线上', rule(bb_enter, bb_exit, True)),
             ('rsi', 'RSI 跌破 30 → 回 50 离场', rule(rsi_enter, rsi_exit)), ('rsi+200', 'RSI 超卖 +200 日线上', rule(rsi_enter, rsi_exit, True)),
             ('stoch', 'KD 超卖金叉 → 超买死叉', rule(st_enter, st_exit)), ('stoch+200', 'KD 超卖金叉 +200 日线上', rule(st_enter, st_exit, True))]
        T.show('A. 均值回归 (no target · exit on signal / 2.2 ATR stop / 40 bars)', T.run(H, A, reward=50))
        B = [('div', 'RSI 底背离', rule(div_enter, div_exit)), ('div+200', 'RSI 底背离 +200 日线上', rule(div_enter, div_exit, True)),
             ('acc', '吸筹密度 (VD)', rule(acc_enter, acc_exit)), ('acc+200', '吸筹密度 +200 日线上', rule(acc_enter, acc_exit, True))]
        T.show('B. 反转标记 (2.5R target · 2.2 ATR stop · 40 bars)', T.run(H, B))
        C = [('runner', '双均线 · 不设止盈 (现默认)', runner()),
             ('macd', 'MACD 金叉 → 死叉', rule(macd_enter, macd_exit)), ('macd<0', 'MACD 零轴下金叉', rule(macd_low, macd_exit)),
             ('macd+200', 'MACD 金叉 +200 日线上', rule(macd_enter, macd_exit, True)),
             ('gmma', 'GMMA 短组脱离上升长组', rule(gmma_enter, gmma_exit)), ('roc', 'ROC 9 上穿 0', rule(roc_enter, roc_exit)),
             ('squeeze', '布林收口后上破上轨', rule(squeeze_enter, below_mid))]
        T.show('C. 趋势 / 动量 (no target · exit on signal / slow stop / 40 bars)', T.run(H, C, reward=50))
        T.show('C2. 金叉死叉 SMA 50/200 (no target · 3 ATR stop · 250 bars)',
               T.run(H, [('golden', '金叉 → 死叉', rule(golden_enter, golden_exit))], reward=50, atr=3.0, hold=250))
        D = [('runner', '双均线 · 不设止盈 (基线)', runner()), ('r+rsi', '+ 入场时 RSI < 70', runner(not_overbought)),
             ('r+macd', '+ MACD 柱为正', runner(macd_positive)), ('r+nodist', '+ 近 10 根无派发密度', runner(no_distribution)),
             ('r+band', '+ 收盘在布林上轨内', runner(inside_band)), ('r+gmma', '+ GMMA 多头排列', runner(gmma_aligned))]
        T.show('D. 指标作现默认规则的入场过滤', T.run(H, D, reward=50))
        print(f'elapsed {time.time() - t0:.0f}s', flush=True)

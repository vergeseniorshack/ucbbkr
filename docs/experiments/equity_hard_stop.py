# free signals: https://194-242-56-10.sslip.io/m/gh
"""Research-only: an account-level drawdown stop, borrowed from passivbot's Equity Hard Stop Loss (HSL).

passivbot (enarjord/passivbot) measures the account's drawdown from its equity peak, smooths it with an EMA,
and acts when score = min(raw drawdown, EMA of the drawdown) exceeds a RED threshold: it closes the
positions, waits a cooldown once flat, then starts a new episode with the peak reset to current equity.
The min() means a one-day dip that recovers does not trigger. This replays the paper-account engine itself
(paper.Book / paper.step, as in regime_leverage.py: next-open fills, gap stops, stop before target, fees,
slippage, margin interest) over the 60-stock pool's 10-year daily bars from 2018-01-02.

Variants, declared before running (not tuned afterwards):
  flatten  RED at a close -> every position sold at the next open, no entries; after 10 flat sessions the
           peak resets to current equity and trading resumes.
  freeze   RED -> no new entries while RED; open positions keep their own stops / targets / exits. Once
           flat and still RED for 10 sessions, the peak resets.
RED thresholds 10% and 15%; EMA span 5 sessions; 1x and 2x gross caps; trend_runner and trend_aligned.
Sensitivity: flatten at 10% with a 20-session cooldown.

Caveats: today's constituents (survivorship); one path; 2018-2026 holds three sharp drawdowns (2018 Q4,
2020, 2022), so a stop rule gets only a handful of real tests.

    python3 docs/experiments/equity_hard_stop.py
"""
import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import regime_leverage as R  # noqa: E402  (pool bars, SPY, report, start date)
import paper  # noqa: E402
from scorecards import daily_rows  # noqa: E402

SPAN = 5
COOLDOWN = 10


def replay(strategy, leverage, red=None, action='flatten', cooldown=COOLDOWN):
    params, _ = paper.setup(dict(strategy=strategy, leverage=leverage, capital=R.CAPITAL))
    acc = dict(params=params, cash=R.CAPITAL, positions={}, trades=[], log=[], equity=[], status='active',
               totals=dict(fees=0.0, interest=0.0))
    book = paper.Book(acc, {**R.H, 'SPY': R.SPY})
    book.spy = daily_rows(R.SPY, False)
    book.show_range = False
    days = [d for d in book.spy if d >= R.START]
    acc['benchmark'] = dict(base=book.spy[days[0]]['close'])
    acc['equity'].append(dict(date=days[0], equity=R.CAPITAL, cash=R.CAPITAL, gross=0))
    peak, ema, red_now, flat, cooling, episodes, idle = R.CAPITAL, None, False, 0, False, [], 0
    for prev, day in zip(days, days[1:]):
        plan = book.plan(prev)
        eq = acc['equity'][-1]['equity']
        if red is not None:
            if cooling:                                   # flatten: wait flat, then a fresh episode
                plan['entries'] = []
                idle += 1
                flat = flat + 1 if not acc['positions'] else 0
                if flat >= cooldown:
                    cooling, peak, ema, flat = False, eq, None, 0
            else:
                peak = max(peak, eq)
                raw = 1 - eq / peak
                ema = raw if ema is None else ema + 2 / (SPAN + 1) * (raw - ema)
                was, red_now = red_now, min(raw, ema) > red
                if red_now and not was:
                    episodes.append(prev)
                if red_now and action == 'flatten':
                    plan['entries'] = []
                    plan['exits'] = [dict(symbol=s, reason='signal') for s in acc['positions']]
                    cooling, red_now, flat = True, False, 0
                elif red_now:                             # freeze
                    plan['entries'] = []
                    idle += 1
                    flat = flat + 1 if not acc['positions'] else 0
                    if flat >= cooldown:
                        peak, ema, red_now, flat = eq, None, False, 0
                else:
                    flat = 0
        paper.step(acc, book, day, prev, plan)
    acc['episodes'], acc['idle'] = episodes, idle
    return acc


def underwater(curve):
    """Longest span in calendar days from an equity peak until a later close exceeds it (open tail included)."""
    worst, peak, since = 0, -1.0, None
    for p in curve:
        if p['equity'] > peak:
            if since:
                worst = max(worst, (dt.date.fromisoformat(p['date']) - since).days)
            peak, since = p['equity'], dt.date.fromisoformat(p['date'])
    return max(worst, (dt.date.fromisoformat(curve[-1]['date']) - since).days)


def line(name, acc, base_days):
    R.report(name, acc)
    extra = f"最长水下 {underwater(acc['equity'])} 天"
    if name.strip() != '不设':
        extra += f" · 触发 {len(acc['episodes'])} 次：{' '.join(acc['episodes']) or '—'} · 停新仓 {acc['idle']} 天 / {base_days} 天"
    print(f"{'':<36}{extra}")


if __name__ == '__main__':
    R.spy_line()
    days = len([d for d in daily_rows(R.SPY, False) if d >= R.START]) - 1
    for strategy in ('trend_runner', 'trend_aligned'):
        for lev in (1, 2):
            print(f'\n== {strategy} · 美股 60 只 · $5,000 · 风险 1% · 单仓 25% · 总敞口 {lev} 倍 · 10+5 bps · 融资 6%')
            line('不设', replay(strategy, lev), days)
            for red in (.10, .15):
                line(f'回撤 {red:.0%} 平仓 · 冷却 {COOLDOWN} 天', replay(strategy, lev, red, 'flatten'), days)
                line(f'回撤 {red:.0%} 只停新仓', replay(strategy, lev, red, 'freeze'), days)
            line('  敏感性 · 回撤 10% 平仓 · 冷却 20 天', replay(strategy, lev, .10, 'flatten', 20), days)

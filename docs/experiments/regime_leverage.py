"""Research-only: does the market environment (backend/regime.py) make leverage safer?

Replays the paper-account engine itself (paper.Book / paper.step: next-open fills, gap stops,
stop before target, fees, slippage, margin interest per calendar day, mark-to-market equity) over
the cached 10-year daily bars of the 60-stock pool, from 2018-01-02 so the weekly environment has
20 weeks of history. Every variant uses the same rule, pool, costs and $5,000 start; only the gross
exposure cap differs. Declared before running: tailwind / neutral / headwind = max / 1x / 0.5x
(the cap limits new entries; open positions keep their own exits), max = 2x, 6% margin rate.
Sensitivity rows split the environment into its weekly-trend and VIX-term parts.

Caveats: today's constituents (survivorship); RSP / VIX data from Yahoo; one path, not a
distribution; 2018-2026 contains three sharp drawdowns (2018 Q4, 2020, 2022), still few.

    python3 docs/experiments/regime_leverage.py
"""
import datetime as dt
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
import paper  # noqa: E402
import regime  # noqa: E402
import trader_ideas as T  # noqa: E402  (cached 10-year pool bars)
from scorecards import daily_rows  # noqa: E402

START = '2018-01-02'
CAPITAL = 5000.0
H = T.load_pool('stock')
SPY = T.SPY
ENV_BARS, problems = regime.load(None, long=True)
assert not problems, problems
ENV = regime.states(ENV_BARS)


def weekly_only(r):
    return 'tailwind' if r['weekly'] else 'headwind'


def term_only(r):
    return 'tailwind' if r['ratio'] < 1 else 'headwind'


def replay(strategy, leverage, mode='fixed', recode=None, scale=None):
    """One account over history; recode maps a reading to another state; scale overrides levels."""
    params, _ = paper.setup(dict(strategy=strategy, leverage=leverage, leverage_mode=mode, capital=CAPITAL))
    acc = dict(params=params, cash=CAPITAL, positions={}, trades=[], log=[], equity=[], status='active',
               totals=dict(fees=0.0, interest=0.0))
    book = paper.Book(acc, {**H, 'SPY': SPY})
    book.spy = daily_rows(SPY, False)
    book.show_range = False  # display-only band, not used by fills
    env = {d: dict(r, state=recode(r) if recode else r['state']) for d, r in ENV.items()}
    book.env = env
    if scale:
        book.leverage = lambda day: (scale[env[day]['state']], env[day]) if day in env else (1.0, None)
    days = [d for d in book.spy if d >= START]
    acc['benchmark'] = dict(base=book.spy[days[0]]['close'])
    acc['equity'].append(dict(date=days[0], equity=CAPITAL, cash=CAPITAL, gross=0))
    for prev, day in zip(days, days[1:]):
        paper.step(acc, book, day, prev, book.plan(prev))
    return acc


def report(name, acc):
    curve = acc['equity']
    years = (dt.date.fromisoformat(curve[-1]['date']) - dt.date.fromisoformat(curve[0]['date'])).days / 365.25
    peak, dd, worst = CAPITAL, 0.0, None
    by_year = {}
    for p in curve:
        peak = max(peak, p['equity'])
        dd = max(dd, 1 - p['equity'] / peak)
        by_year.setdefault(p['date'][:4], [p['equity'], p['equity']])[1] = p['equity']
    rets = {y: v[1] / v[0] - 1 for y, v in by_year.items()}
    prev = CAPITAL
    for y in sorted(by_year):  # year return from the previous year-end
        rets[y] = by_year[y][1] / prev - 1
        prev = by_year[y][1]
    worst = min(rets.items(), key=lambda kv: kv[1])
    cagr = (curve[-1]['equity'] / CAPITAL) ** (1 / years) - 1
    lev = [p['gross'] / p['equity'] for p in curve[1:] if p['equity'] > 0]
    sells = [t for t in acc['trades'] if t['side'] == 'sell']
    print(f"{name:<34} 年化 {100 * cagr:+6.1f}%  最大回撤 {100 * dd:5.1f}%  年化/回撤 {cagr / dd if dd else 0:5.2f}  "
          f"最差年 {worst[0]} {100 * worst[1]:+6.1f}%  平均敞口 {statistics.mean(lev):4.2f}x  最高 {max(lev):4.2f}x  "
          f"利息 ${acc['totals']['interest']:,.0f}  平仓 {len(sells)}")
    return rets


def spy_line():
    rows = [(d, r['close']) for d, r in daily_rows(SPY, False).items() if d >= START]
    years = (dt.date.fromisoformat(rows[-1][0]) - dt.date.fromisoformat(rows[0][0])).days / 365.25
    peak, dd = 0, 0
    for _, c in rows:
        peak = max(peak, c)
        dd = max(dd, 1 - c / peak)
    cagr = (rows[-1][1] / rows[0][1]) ** (1 / years) - 1
    print(f"{'SPY 买入持有（价格，不含分红）':<34} 年化 {100 * cagr:+6.1f}%  最大回撤 {100 * dd:5.1f}%  年化/回撤 {cagr / dd:5.2f}")


if __name__ == '__main__':
    days = [d for d in ENV if d >= START]
    share = {k: 100 * sum(ENV[d]['state'] == k for d in days) / len(days) for k in regime.LABELS}
    print(f'environment {days[0]} .. {days[-1]} · ' + ' · '.join(f'{regime.LABELS[k]} {v:.0f}%' for k, v in share.items()))
    spy_line()
    for strategy in ('trend_runner', 'trend_aligned'):
        print(f'\n== {strategy} · 美股 60 只 · $5,000 · 风险 1% · 单仓 25% · 10+5 bps · 融资 6%')
        years = {}
        years['1x'] = report('固定 1 倍', replay(strategy, 1))
        years['2x'] = report('固定 2 倍', replay(strategy, 2))
        years['env'] = report('按环境 0.5 / 1 / 2 倍', replay(strategy, 2, 'regime'))
        report('按环境 0.5 / 1 / 1 倍（只降不加）', replay(strategy, 2, 'regime', scale=dict(tailwind=1, neutral=1, headwind=.5)))
        report('  敏感性 · 只看周线趋势 0.5 / 2', replay(strategy, 2, 'regime', recode=weekly_only))
        report('  敏感性 · 只看 VIX 期限 0.5 / 2', replay(strategy, 2, 'regime', recode=term_only))
        print('   逐年收益  ' + '  '.join(f"{y} {100 * years['1x'][y]:+.0f}/{100 * years['2x'][y]:+.0f}/{100 * years['env'][y]:+.0f}%"
                                         for y in sorted(years['1x'])) + '   (1 倍 / 2 倍 / 按环境)')

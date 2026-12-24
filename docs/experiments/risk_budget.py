"""Research-only: is the new-account risk budget mis-set, and which change (if any) should become the default?

Section 27 found the default pair (1% risk per trade, 2% portfolio stop-risk cap) leaves room for about two
full-risk positions, so 57-61% of entries are sized by the cap and average exposure is 0.23-0.27x. The cap also
counts open profit: risk is measured from today's price to a fixed stop, so a winner takes more of the budget
the further it runs.

Replays the paper-account engine itself on cached daily bars from 2018-01-02, $5,000, 1x, same-day equal risk,
25% sector cap, default costs. Declared before running:

  variants   A default        1% risk · 2% cap · risk from price now
             B half risk      0.5% risk · 2% cap · risk from price now
             C cost basis     1% risk · 2% cap · risk from the entry price (open profit not counted)
             D wider cap      1% risk · 4% cap · risk from price now
             E no cap         1% risk · no portfolio cap (reference only, never adopted)
  cases      stock pool (60): trend_runner, trend_aligned · ETF pool (15): trend_runner, macd_zero
  windows    development 2018-01-02 .. 2022-12-30 · holdout 2023-01-03 .. latest (metrics on the same
             continuous path, each window measured from its own first close)
  rule       a variant replaces A only if its annual return / max drawdown is >= A's in every case in both
             windows. If several pass, the highest median holdout ratio wins; ties go to the smaller change
             (B, then C, then D). If none passes, A stays.

    python3 docs/experiments/risk_budget.py
"""
import datetime as dt
import statistics
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import regime_leverage as R  # noqa: E402  (stock pool bars, SPY, start date)
import trader_ideas as T  # noqa: E402
import paper  # noqa: E402
from scorecards import daily_rows  # noqa: E402

SPLIT = '2023-01-01'
POOLS = {'stock': R.H, 'etf': T.load_pool('etf')}
CASES = [('stock', 'trend_runner'), ('stock', 'trend_aligned'), ('etf', 'trend_runner'), ('etf', 'macd_zero')]
BASE = dict(allocation='equal_risk', sector_cap=25, leverage=1, capital=R.CAPITAL)
VARIANTS = {
    'A 默认': dict(risk_pct=1, portfolio_risk_cap=2, risk_basis='mark'),
    'B 单笔 0.5%': dict(risk_pct=.5, portfolio_risk_cap=2, risk_basis='mark'),
    'C 成本价计': dict(risk_pct=1, portfolio_risk_cap=2, risk_basis='cost'),
    'D 上限 4%': dict(risk_pct=1, portfolio_risk_cap=4, risk_basis='mark'),
    'E 无组合上限': dict(risk_pct=1, portfolio_risk_cap=0, risk_basis='mark'),
}


def replay(pool, strategy, variant):
    params, _ = paper.setup(dict(BASE, **variant, pool=pool, strategy=strategy))
    acc = dict(params=params, cash=R.CAPITAL, positions={}, trades=[], log=[], equity=[], status='active',
               totals=dict(fees=0.0, interest=0.0))
    with_spy = {**POOLS[pool], 'SPY': R.SPY}
    book = paper.Book(acc, with_spy)
    book.spy = daily_rows(R.SPY, False)
    book.show_range = False
    days = [d for d in book.spy if d >= R.START]
    acc['benchmark'] = dict(base=book.spy[days[0]]['close'])
    acc['equity'].append(dict(date=days[0], equity=R.CAPITAL, cash=R.CAPITAL, gross=0))
    for prev, day in zip(days, days[1:]):
        paper.step(acc, book, day, prev, book.plan(prev))
    return acc


def window(acc, first, last=None):
    curve = [p for p in acc['equity'] if p['date'] >= first and (last is None or p['date'] < last)]
    start = curve[0]['equity']
    years = (dt.date.fromisoformat(curve[-1]['date']) - dt.date.fromisoformat(curve[0]['date'])).days / 365.25
    peak, dd = start, 0.0
    for p in curve:
        peak = max(peak, p['equity'])
        dd = max(dd, 1 - p['equity'] / peak)
    cagr = (curve[-1]['equity'] / start) ** (1 / years) - 1
    exposure = statistics.mean(p['gross'] / p['equity'] for p in curve[1:] if p['equity'] > 0)
    return dict(cagr=cagr, dd=dd, ratio=cagr / dd if dd else 0.0, exposure=exposure)


def fmt(w):
    return f"年化 {100 * w['cagr']:+5.1f}% 回撤 {100 * w['dd']:4.1f}% 比值 {w['ratio']:5.2f} 敞口 {w['exposure']:.2f}x"


if __name__ == '__main__':
    R.spy_line()
    results = {}
    for pool, strategy in CASES:
        print(f'\n== {pool} · {strategy} · $5,000 · 1 倍 · 同日等风险 · 行业 25%')
        print(f"{'':<14}{'开发期 2018–2022':<44}{'留出期 2023–':<44}开仓 / 由组合上限定股数")
        for name, variant in VARIANTS.items():
            acc = replay(pool, strategy, variant)
            dev, hold = window(acc, R.START, SPLIT), window(acc, SPLIT)
            results[(pool, strategy, name)] = (dev, hold)
            buys = [t for t in acc['trades'] if t['side'] == 'buy']
            capped = sum(t.get('limit') == 'portfolio_risk' for t in buys)
            print(f"{name:<12}  {fmt(dev):<44}{fmt(hold):<44}{len(buys)} / {capped / len(buys):.0%}" if buys
                  else f'{name:<12}  没有开仓')
    print('\n== 判定（预先声明：两个时段、四个组合都不低于 A 的年化/回撤才采用）')
    passed = []
    for name in list(VARIANTS)[1:4]:
        worse = [(p, s, label) for p, s in CASES for label, k in (('开发期', 0), ('留出期', 1))
                 if results[(p, s, name)][k]['ratio'] < results[(p, s, 'A 默认')][k]['ratio']]
        median = statistics.median(results[(p, s, name)][1]['ratio'] for p, s in CASES)
        print(f"{name:<12} {'通过' if not worse else '未通过'} · 留出期比值中位数 {median:.2f}"
              + ('' if not worse else ' · 低于 A：' + '、'.join(f'{p}/{s} {label}' for p, s, label in worse)))
        if not worse:
            passed.append((median, -list(VARIANTS).index(name), name))
    print('结论：' + (f'采用 {max(passed)[2]}' if passed else '没有变体通过，默认不变'))

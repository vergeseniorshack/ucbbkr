"""Research-only: borrow room from empty slots, after passivbot's wallet-exposure allowance.

passivbot caps each position at the total exposure limit divided by the number of slots (WEL = TWEL / n),
and lets one position run above that even share by a set fraction while slots are empty, with the total
unchanged. Our analogue: the single-position cap (25%) is the even share of a 1x book (4 slots, 8 at 2x).
While fewer positions are open than there are slots, a new entry's cap rises to 25% x (1 + allowance);
the gross cap, the per-trade risk and every other limit stay as they are. It can only matter when the
position cap is what sets a size (low-volatility names whose stop is close), so the run also counts which
limit set each entry (paper.LIMITS codes).

Replays the paper-account engine itself (as regime_leverage.py / equity_hard_stop.py) on the 60-stock pool,
$5,000, from 2018-01-02. Declared before running: allowances 0 / 20% / 50%; two bases (the defaults a new
paper account gets: same-day equal risk, 2% portfolio stop-risk cap, 25% sector cap; and the plain ranked
fill with neither cap, as in the earlier experiments); trend_runner and trend_aligned; 1x and 2x.

    python3 docs/experiments/slot_borrow.py
"""
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import regime_leverage as R  # noqa: E402  (pool bars, SPY, report, start date)
import paper  # noqa: E402
from scorecards import daily_rows  # noqa: E402

ORIGINAL = paper.entry_sizes
ALLOWANCE = 0.0


def borrowing(candidates, positions, opens, equity, cash, lev, params, exit_factor, binds=None):
    slots = int(lev / (params['position_cap'] / 100) + 1e-9)
    if ALLOWANCE and len(positions) < slots:
        cap = params['position_cap'] * (1 + ALLOWANCE)
        for c in candidates:
            c['max_risk'] = max(0.0, equity * min(params['risk_pct'], cap / c['cost_per_risk']) / 100)
            c['cap'] = 'risk_pct' if params['risk_pct'] <= cap / c['cost_per_risk'] else 'position_cap'
    return ORIGINAL(candidates, positions, opens, equity, cash, lev, params, exit_factor, binds)


paper.entry_sizes = borrowing


def replay(strategy, leverage, base):
    params, _ = paper.setup(dict(base, strategy=strategy, leverage=leverage, capital=R.CAPITAL))
    acc = dict(params=params, cash=R.CAPITAL, positions={}, trades=[], log=[], equity=[], status='active',
               totals=dict(fees=0.0, interest=0.0))
    book = paper.Book(acc, {**R.H, 'SPY': R.SPY})
    book.spy = daily_rows(R.SPY, False)
    book.show_range = False
    days = [d for d in book.spy if d >= R.START]
    acc['benchmark'] = dict(base=book.spy[days[0]]['close'])
    acc['equity'].append(dict(date=days[0], equity=R.CAPITAL, cash=R.CAPITAL, gross=0))
    skips = Counter()
    for prev, day in zip(days, days[1:]):
        paper.step(acc, book, day, prev, book.plan(prev))
        skips.update(x['code'] for x in acc['log'][-1]['skipped'])
    acc['skips'] = skips
    return acc


def line(name, acc):
    R.report(name, acc)
    buys = [t for t in acc['trades'] if t['side'] == 'buy']
    limits = Counter(t['limit'] for t in buys)
    shares = ' '.join(f"{paper.LIMITS[k]} {v / len(buys):.0%}" for k, v in limits.most_common())
    labels = {**paper.LIMITS, **paper.SKIPS}
    skips = ' '.join(f"{labels[k]} {v}" for k, v in acc['skips'].most_common(4))
    print(f"{'':<36}开仓 {len(buys)} 笔，股数由：{shares} · 没买：{skips or '—'}")


if __name__ == '__main__':
    R.spy_line()
    bases = {'开户默认（等风险 · 组合风险 2% · 行业 25%）': paper.RISK_DEFAULTS,
             '无组合上限（机会分顺序）': dict(allocation='ranked', portfolio_risk_cap=0, sector_cap=0)}
    for base_name, base in bases.items():
        for strategy in ('trend_runner', 'trend_aligned'):
            for lev in (1, 2):
                print(f'\n== {strategy} · {base_name} · 美股 60 只 · $5,000 · 风险 1% · 单仓 25% · 总敞口 {lev} 倍')
                for allowance in (0, .2, .5):
                    ALLOWANCE = allowance
                    name = '不借' if not allowance else f'空槽时单仓上限 +{allowance:.0%}'
                    line(name, replay(strategy, lev, base))

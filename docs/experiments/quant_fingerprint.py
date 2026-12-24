"""Which factors lost money while quant funds were losing money? Those are the bets they share.

    python3 docs/experiments/quant_fingerprint.py

Each factor is held the way Kwan, Liu and Liu (2026), table A9, find quant funds positioned: long the best fifth, short the
worst fifth, equal weight, rebalanced daily, no costs. The stress windows come from MSCI and UBS, not from this data.
A window's return is compared with every other window of the same length in 2025 to April 2026.
Descriptive only: nothing is scored as a try, and returns from May 2026 on (the holdout) are never read.
"""
import sys
from math import isfinite
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
import factors as F  # noqa: E402

START, END = '2025-01-02', '2026-04-30'
WINDOWS = {'2025 夏': ('2025-06-02', '2025-07-25'), '2026-01': ('2026-01-02', '2026-01-16')}
# theme, net position of quant funds in the paper (best fifth minus worst fifth), name, formula
BETS = [
    ('低风险', .307, '低波动', '-ts_std(ret, 60)'),
    ('低风险', .307, '低 Beta', '-ts_beta(ret, mkt, 120)'),
    ('盈利', .296, '现金流 / 资产', 'cash_flow / assets'),
    ('质量', .292, '毛利 / 资产', 'gross_profit / assets'),
    ('质量', .292, '净利 / 资产', 'net_income / assets'),
    ('动量', .247, '12-1 月动量', 'delay(close, 21) / delay(close, 252) - 1'),
    ('盈利增长', .203, '净利增长 / 资产', '(net_income - delay(net_income, 252)) / assets'),
    ('价值', .136, '净利 / 市值', 'net_income / mcap'),
    ('短期反转', .086, '1 月反转', '-pct_change(close, 20)'),
    ('投资', .073, '少扩张资产', '-(assets / delay(assets, 252) - 1)'),
    ('应计', .014, '低应计', '(cash_flow - net_income) / assets'),
    ('小规模', -.119, '小规模', '-log(ts_mean(dollar_volume, 60))'),
]


def spread(panel, values):
    """{date: long-short return of the day, from scores at the previous close}"""
    out = {}
    for t in range(1, panel.T):
        if not START <= panel.dates[t] <= END:
            continue
        rows = [(values[s][t - 1], panel.close[s][t] / panel.close[s][t - 1] - 1) for s in panel.eligible[t - 1]
                if isfinite(values[s][t - 1]) and panel.close[s][t - 1] > 0 and panel.close[s][t] > 0]
        if len(rows) < 200:
            continue
        rows.sort()
        k = len(rows) // 5
        mean = lambda part: sum(min(r, 1) for _, r in part) / k       # one takeover must not decide a day
        out[panel.dates[t]] = mean(rows[-k:]) - mean(rows[:k])
    return out


if __name__ == '__main__':
    panel = F.build_panel('us10')
    context = F.Context(panel)
    results, series = [], []
    for theme, load, name, expr in BETS:
        daily = spread(panel, context.run(F.parse(expr)))
        days = sorted(daily)
        series.append(daily)
        row = [theme, load, name]
        for first, last in WINDOWS.values():
            n = sum(first <= d <= last for d in days)
            total = sum(daily[d] for d in days if first <= d <= last)
            others = [sum(daily[d] for d in days[i:i + n]) for i in range(len(days) - n + 1)]
            row += [100 * total, 100 * sum(x < total for x in others) / len(others)]
        results.append(row)
    print('主题       论文仓位  因子              ' + '  '.join(f'{w}: 收益%  比多少同长窗口好' for w in WINDOWS))
    for theme, load, name, *rest in results:
        print(f'{theme}\t{load:+.3f}\t{name}\t' + '\t'.join(f'{a:+6.1f}  {b:3.0f}%' for a, b in zip(rest[::2], rest[1::2])))
    ranks = F.average_ranks([r[1] for r in results])
    shared = sorted(set.intersection(*(set(d) for d in series)))
    for w, (first, last) in WINDOWS.items():
        match = lambda days: F.correlation(ranks, F.average_ranks([sum(d[x] for x in days) for d in series]))
        inside = [x for x in shared if first <= x <= last]
        others = [match(shared[i:i + len(inside)]) for i in range(len(shared) - len(inside) + 1)]
        print(f'{w}: 论文仓位与窗口收益的秩相关 {match(inside):.2f}；同样长的 {len(others)} 个窗口里，'
              f'{sum(x <= match(inside) for x in others) / len(others):.0%} 一样低或更低，中位数 {sorted(others)[len(others) // 2]:.2f}')

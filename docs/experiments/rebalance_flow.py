# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Do 60/40 funds' forced rebalancing trades still move the next day's stock-minus-bond return?

    python3 docs/experiments/rebalance_flow.py selftest     synthetic prices with and without the effect
    python3 docs/experiments/rebalance_flow.py              local SPY / TLT, rule fixed in docs/REVIEW_2026-11.md section 35

Signals follow Harvey, Mazzoleni and Melone (NBER 33554), appendix B and section 4. Reads the local cache only.
"""
import random
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
import factors as F  # noqa: E402
import market  # noqa: E402

TARGET, BANDS = .6, [k / 1000 for k in range(26)]
BOND = .45                  # TLT moves about 1 / .45 times as much as the 10-year note
COST = 2 / 1e4              # per unit traded, each leg
SEEN = '2023-03-17'         # last day of the authors' sample


def drift(w, stock, bond):
    return w * (1 + stock) / (w * (1 + stock) + (1 - w) * (1 + bond))


def weights(days, stock, bond):
    """Position held over the day after each close: + = long stocks, short bonds."""
    n = len(days)
    last = [i + 1 < n and days[i][:7] != days[i + 1][:7] for i in range(n)]
    left = [99] * n                         # sessions to the month's last one, known from the exchange calendar
    for i in range(n - 1, -1, -1):
        left[i] = 0 if last[i] else left[i + 1] + 1 if i + 1 < n else 99
    band, month, calendar, out = [TARGET] * len(BANDS), TARGET, [], []
    for i in range(n):
        band = [TARGET if abs(w - TARGET) >= d else drift(w, stock[i], bond[i]) for w, d in zip(band, BANDS)]
        month = TARGET if i and last[i - 1] else drift(month, stock[i], bond[i])
        calendar.append(month - TARGET)
        threshold = statistics.mean(band) - TARGET
        sign = lambda x: (x > 0) - (x < 0)
        flow = -sign(calendar[i]) if left[i] < 5 else sign(calendar[i - 4]) if i >= 4 and last[i - 1] else 0
        out.append((-threshold / .015 + flow) / 2)
    return out


def results(days, stock, bond, cost=COST):
    """[(day, net return, gross return)]: the position set at one close earns the next day's return."""
    w = weights(days, stock, bond)
    rows = []
    for i in range(1, len(days)):
        gross = w[i - 1] * (stock[i] - bond[i])
        traded = abs(w[i - 1] - (w[i - 2] if i > 1 else 0))
        rows.append((days[i], gross - traded * cost * (1 + BOND), gross))
    return rows


def describe(name, rows):
    net, gross = [r[1] for r in rows], [r[2] for r in rows]
    size = len(net) // 5
    blocks = [sum(net[k * size:(k + 1) * size]) for k in range(5)]
    rest = (sum(net[:5 * size]) - max(blocks)) / (4 * size)
    sharpe = lambda x: statistics.mean(x) / statistics.stdev(x) * 252 ** .5
    print(f'{name:22} {len(net):5} days  before cost: t {F.newey_west_t(gross, 5):5.2f} Sharpe {sharpe(gross):5.2f}   '
          f'after cost: {statistics.mean(net) * 25200:+5.1f}%/yr t {F.newey_west_t(net, 5):5.2f} Sharpe {sharpe(net):5.2f}  '
          f'without best fifth {rest * 25200:+5.1f}%/yr')


def load():
    with market.db() as db:
        series = {}
        for symbol in ('SPY', 'TLT'):
            close, paid = {}, {}
            for kind in ('1d:old', '1d:long', '1d'):
                value = F._cached(db, f'bars:{symbol}:{kind}')
                close.update({F._session(b['time']): b['close'] for b in value['bars']})
                for x in ((value.get('events') or {}).get('dividends') or {}).values():
                    paid[F._session(x['date'])] = x['amount']
            series[symbol] = close, paid
    days = sorted(series['SPY'][0].keys() & series['TLT'][0].keys())
    total = lambda s: [0.0] + [(series[s][0][b] + series[s][1].get(b, 0)) / series[s][0][a] - 1 for a, b in zip(days, days[1:])]
    return days, total('SPY'), [BOND * x for x in total('TLT')]


def selftest():
    days = load()[0][:3450]
    for effect in (0, .002):
        found = []
        for seed in range(40):
            rng = random.Random(seed)
            stock = [rng.gauss(.0004, .011) for _ in days]
            bond = [rng.gauss(.0001, .004) for _ in days]
            if effect:                      # push each day's stock return along the position the signals ask for
                for _ in range(3):          # the push feeds back into the signals, so settle it
                    w = weights(days, stock, bond)
                    rng = random.Random(seed)
                    base = [rng.gauss(.0004, .011) for _ in days]
                    stock = [base[0]] + [base[i] + effect * w[i - 1] / .35 for i in range(1, len(days))]
            found.append(F.newey_west_t([r[2] for r in results(days, stock, bond)], 5))
        print(f'planted {effect * 1e4:.0f} bps: mean t {statistics.mean(found):.2f}, sd {statistics.stdev(found):.2f}')


if __name__ == '__main__':
    if sys.argv[1:] == ['selftest']:
        selftest()
    else:
        days, stock, bond = load()
        rows = results(days, stock, bond)
        print(days[0], 'to', days[-1])
        describe('seen by the authors', [r for r in rows if r[0] <= SEEN])
        describe('new', [r for r in rows if r[0] > SEEN])

# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Research-only: the opening-range breakout and the "Time Machine" from Jakeschincariol/day-trader-skill.

The skill pack's day trade: a 15-minute opening range (the 9:30, 9:35 and 9:40 five-minute bars), entry on
the first completed bar that CLOSES above the range high (no entries after 15:30 ET), stop at the range
midpoint (rounded down to the cent), target 1R or 2R, flat by 15:55 ET. Its Time Machine then replays the
rest of the session from the stock's own recent 5-minute bars (each bar drawn at random from the same time
of day, +-2 bars, in the previous full sessions, scaled to the current price; stop checked before target)
and prints the odds plus a verdict: of the replays that hit a side, is the target share more than 5 / 15
points above or below break-even 1 / (1 + R)? It also re-runs the same rule on those past sessions.

Questions, declared before running:
  1. Does this ORB have an edge on our pool over the last ~60 sessions, gross and after costs, and versus a
     placebo (same symbol and day, random entry bar between 9:50 and 15:30, same stop distance in percent,
     same R target, same flat-by time; 20 per trade)?
  2. Does the Time Machine's verdict predict the realised outcome? Pool = up to 59 full sessions BEFORE the
     trade's day (walk-forward, at least 20), 1,000 replays per trade (the skill uses 10,000).
  3. Does the rule's own history on that stock (the same pool) predict the realised outcome?

Fill: we enter at the NEXT bar's open, as our engines do, not at the trigger bar's close. Stop first when a
bar touches both; a bar opening through the stop fills at its open. Costs: 5 bps a side (commission-free
liquid names) and our default 10 + 5 bps a side.

    python3 docs/experiments/orb_timemachine.py fetch   # Yahoo 5m, 60 days -> data/yahoo-5m/<SYM>.json.gz
    python3 docs/experiments/orb_timemachine.py
"""
import datetime as dt
import gzip
import json
import math
import random
import statistics
import sys
import time
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
import basket  # noqa: E402
import market  # noqa: E402

NY = ZoneInfo('America/New_York')
OUT = ROOT / 'data' / 'yahoo-5m'
BARS = 78                       # 9:30 .. 15:55 starts
OR_BARS = 3                     # 15-minute range
LAST_SIGNAL = 71                # the 15:25 bar closes at 15:30
FLAT = 77                       # exit at the 15:55 bar's open
WINDOW = 2
REPLAYS = 1000
MIN_POOL, MAX_POOL = 20, 59
PLACEBOS = 20
COSTS = (5, 15)                 # bps a side


def symbols():
    out = {}
    for kind in ('stock', 'etf'):
        _, syms = basket.resolve({'basket': kind})
        for s in syms:
            out.setdefault(s, kind)
    for item in market.UNIVERSE:
        if item['asset'] in ('stock', 'etf'):
            out.setdefault(item['symbol'], item['asset'])
    return out


def fetch():
    OUT.mkdir(parents=True, exist_ok=True)
    for sym in symbols():
        try:
            bars = market.yahoo(sym.replace('.', '-'), '5m')['bars']
        except Exception as exc:  # noqa: BLE001 - one bad symbol must not stop the rest
            print(f'{sym:6} failed: {exc}')
            continue
        rows = [[b['time'], b['open'], b['high'], b['low'], b['close'], b['volume']] for b in bars]
        with gzip.open(OUT / f'{sym}.json.gz', 'wt') as f:
            json.dump(rows, f)
        print(f'{sym:6} {len(rows)} bars')


def sessions(sym):
    """Full regular sessions only: all 78 five-minute bars, 9:30-15:55 New York time."""
    path = OUT / f'{sym}.json.gz'
    if not path.exists():
        return []
    with gzip.open(path, 'rt') as f:
        rows = json.load(f)
    days = {}
    for t, o, h, l, c, v in rows:
        x = dt.datetime.fromtimestamp(t, NY)
        k = (x.hour * 60 + x.minute - 570)
        if k < 0 or k % 5 or k >= 390:
            continue
        days.setdefault(x.date().isoformat(), {})[k // 5] = (o, h, l, c)
    return [(d, [b[i] for i in range(BARS)]) for d, b in sorted(days.items()) if len(b) == BARS]


def orb(bars):
    """(entry bar, entry, stop, risk) or None."""
    hi = max(b[1] for b in bars[:OR_BARS])
    lo = min(b[2] for b in bars[:OR_BARS])
    for i in range(OR_BARS, LAST_SIGNAL + 1):
        if bars[i][3] > hi:
            entry = bars[i + 1][0]
            stop = math.floor((hi + lo) / 2 * 100) / 100
            risk = entry - stop
            if risk <= 0 or risk < entry * .0005:
                return None
            return i + 1, entry, stop, risk
    return None


def walk(bars, k, entry, stop, risk):
    """Realised outcome from bar k's open: dict of R for 1R and 2R and which side came first."""
    out = {}
    for r in (1, 2):
        target = round(entry + r * risk, 2)
        res = None
        for j in range(k, FLAT):
            o, h, l, c = bars[j]
            if j > k and o <= stop:
                res = ('stop', (o - entry) / risk)
            elif l <= stop:
                res = ('stop', (stop - entry) / risk)
            elif h >= target:
                res = ('target', (max(o, target) - entry) / risk if j > k else (target - entry) / risk)
            if res:
                break
        out[r] = res or ('neither', (bars[FLAT][0] - entry) / risk)
    return out


def ratios(pool):
    """Per bar index: the bars of the pool within +-WINDOW of that time of day, as ratios to the bar before."""
    rel = []
    for _, bars in pool:
        rows = []
        for i in range(1, BARS):
            pc = bars[i - 1][3]
            rows.append((i, bars[i][1] / pc, bars[i][2] / pc, bars[i][3] / pc, bars[i][0] / pc))
        rel.append(rows)
    by = {i: [] for i in range(BARS)}
    for rows in rel:
        for i, h, l, c, o in rows:
            for j in range(max(1, i - WINDOW), min(BARS - 1, i + WINDOW) + 1):
                by[j].append((o, h, l, c))
    return by


def replay(by, k, entry, stop, risk, rng):
    """The Time Machine: REPLAYS simulated rest-of-sessions from bar k. Counts for 1R and 2R."""
    t1, t2 = entry + risk, entry + 2 * risk
    cnt = {1: [0, 0, 0, 0.0], 2: [0, 0, 0, 0.0]}  # target, stop, neither, sum R
    pick = rng.choice
    for _ in range(REPLAYS):
        p = entry
        done1 = done2 = False
        for j in range(k, FLAT):
            o, h, l, c = pick(by[j])
            hi, lo = p * h, p * l
            if lo <= stop:
                if not done1:
                    cnt[1][1] += 1; cnt[1][3] -= 1; done1 = True
                if not done2:
                    cnt[2][1] += 1; cnt[2][3] -= 1; done2 = True
                break
            if not done1 and hi >= t1:
                cnt[1][0] += 1; cnt[1][3] += 1; done1 = True
            if hi >= t2:
                cnt[2][0] += 1; cnt[2][3] += 2; done2 = True
                if not done1:
                    cnt[1][0] += 1; cnt[1][3] += 1; done1 = True
                break
            p = p * c
        else:
            for r, done in ((1, done1), (2, done2)):
                if not done:
                    cnt[r][2] += 1; cnt[r][3] += (p - entry) / risk
    return {r: dict(target=v[0] / REPLAYS, stop=v[1] / REPLAYS, neither=v[2] / REPLAYS, avg=v[3] / REPLAYS)
            for r, v in cnt.items()}


def verdict(mc, r):
    decided = mc['target'] + mc['stop']
    if not decided:
        return 'flip'
    diff = (mc['target'] / decided - 1 / (1 + r)) * 100
    if abs(diff) < 5:
        return 'flip'
    side = 'target' if diff > 0 else 'stop'
    return ('strong_' if abs(diff) >= 15 else 'lean_') + side


def placebo(bars, risk_pct, rng):
    out = {1: [], 2: []}
    for _ in range(PLACEBOS):
        k = rng.randint(OR_BARS + 1, LAST_SIGNAL + 1)
        entry = bars[k][0]
        risk = entry * risk_pct
        stop = entry - risk
        res = walk(bars, k, entry, stop, risk)
        for r in (1, 2):
            out[r].append(res[r][1])
    return {r: statistics.fmean(v) for r, v in out.items()}


def clustered(rows, key):
    """Mean and day-clustered standard error."""
    by = {}
    for t in rows:
        by.setdefault(t['date'], []).append(key(t))
    days = [statistics.fmean(v) for v in by.values()]
    mean = statistics.fmean(key(t) for t in rows)
    se = statistics.stdev(days) / math.sqrt(len(days)) if len(days) > 2 else float('nan')
    return mean, se


def run():
    t0 = time.time()
    trades = []
    syms = symbols()
    for sym, kind in syms.items():
        ss = sessions(sym)
        if len(ss) < MIN_POOL + 5:
            print(f'{sym}: only {len(ss)} full sessions, skipped')
            continue
        for n, (date, bars) in enumerate(ss):
            sig = orb(bars)
            if not sig:
                continue
            k, entry, stop, risk = sig
            res = walk(bars, k, entry, stop, risk)
            rng = random.Random(f'{sym}{date}')
            t = dict(sym=sym, kind=kind, date=date, risk_pct=risk / entry, entry=entry, k=k,
                     out={r: res[r][0] for r in (1, 2)}, R={r: res[r][1] for r in (1, 2)},
                     plc=placebo(bars, risk / entry, rng))
            if n >= MIN_POOL:
                pool = ss[max(0, n - MAX_POOL):n]
                t['mc'] = replay(ratios(pool), k, entry, stop, risk, random.Random(19 + n))
                hist = [walk(b, *s) for _, b in pool if (s := orb(b))]
                t['hist'] = {r: statistics.fmean(h[r][1] for h in hist) for r in (1, 2)} if hist else None
                t['hist_n'] = len(hist)
            trades.append(t)
        print(f'{sym:6} {kind:5} sessions {len(ss)}  {time.time() - t0:5.0f}s', file=sys.stderr)
    return trades, syms


def report(trades, syms):
    days = sorted({t['date'] for t in trades})
    print(f'池子 {len(syms)} 只（{sum(1 for k in syms.values() if k == "stock")} 股票 · '
          f'{sum(1 for k in syms.values() if k == "etf")} ETF），完整交易日 {days[0]} 至 {days[-1]}，共 {len(days)} 天')
    print(f'风险（止损距离）中位数 {statistics.median(t["risk_pct"] for t in trades) * 100:.2f}% 价格')

    print('\n=== 1. ORB 本身（次根开盘入场，区间中点止损，15:55 平仓）')
    print('类别  目标  交易   止盈先  止损先  都没到 | 毛R     5bps净R  15bps净R | 安慰剂R  差      日聚类SE')
    for kind in ('stock', 'etf', 'all'):
        rows = [t for t in trades if kind == 'all' or t['kind'] == kind]
        for r in (1, 2):
            n = len(rows)
            share = {o: sum(1 for t in rows if t['out'][r] == o) / n * 100 for o in ('target', 'stop', 'neither')}
            g = statistics.fmean(t['R'][r] for t in rows)
            net = [statistics.fmean(t['R'][r] - 2 * c / 1e4 / t['risk_pct'] for t in rows) for c in COSTS]
            p = statistics.fmean(t['plc'][r] for t in rows)
            d, se = clustered(rows, lambda t: t['R'][r] - t['plc'][r])
            print(f'{kind:5} {r}R  {n:6}  {share["target"]:5.1f}%  {share["stop"]:5.1f}%  {share["neither"]:5.1f}% | '
                  f'{g:+.3f}  {net[0]:+.3f}   {net[1]:+.3f}   | {p:+.3f}   {d:+.3f}  {se:.3f}')
    small = [t for t in trades if t['risk_pct'] < .005]
    print(f'止损距离不到价格 0.5% 的交易占 {len(small) / len(trades) * 100:.0f}%：15 bps 一边的成本对它们至少是 0.6R')

    mc_rows = [t for t in trades if 'mc' in t]
    print(f'\n=== 2. Time Machine 的判断能不能预测结果（前 {MIN_POOL}–{MAX_POOL} 个完整交易日作样本池，'
          f'每笔 {REPLAYS} 次重放；{len(mc_rows)} 笔）')
    order = ('strong_stop', 'lean_stop', 'flip', 'lean_target', 'strong_target')
    names = dict(strong_stop='明显偏止损', lean_stop='偏止损', flip='接近抛硬币', lean_target='偏止盈',
                 strong_target='明显偏止盈')
    for r in (1, 2):
        print(f'\n{r}R  判断         笔数   预测止盈先  实际止盈先 | 预测都没到 实际都没到 | 预测平均R 实际平均R')
        for v in order:
            rows = [t for t in mc_rows if verdict(t['mc'][r], r) == v]
            if not rows:
                continue
            f = lambda key: statistics.fmean(t['mc'][r][key] for t in rows) * 100
            real = lambda o: sum(1 for t in rows if t['out'][r] == o) / len(rows) * 100
            print(f'    {names[v]:<10} {len(rows):6}   {f("target"):6.1f}%    {real("target"):6.1f}%  | '
                  f'{f("neither"):6.1f}%   {real("neither"):6.1f}%  | {statistics.fmean(t["mc"][r]["avg"] for t in rows):+.3f}   '
                  f'{statistics.fmean(t["R"][r] for t in rows):+.3f}')
        xs = [t['mc'][r]['avg'] for t in mc_rows]
        ys = [t['R'][r] for t in mc_rows]
        nx = [t['mc'][r]['neither'] for t in mc_rows]
        ny = [1.0 if t['out'][r] == 'neither' else 0.0 for t in mc_rows]
        print(f'    相关系数：预测平均R 与实际R {pearson(xs, ys):+.3f}；预测「都没到」与实际 {pearson(nx, ny):+.3f}')
        for lo, hi in ((0, .3), (.3, .45), (.45, .6), (.6, 1.01)):
            rows = [t for t in mc_rows if lo <= t['mc'][r]['neither'] < hi]
            if rows:
                print(f'    预测都没到 {lo * 100:3.0f}–{min(hi, 1) * 100:3.0f}%：{len(rows):5} 笔，实际都没到 '
                      f'{sum(1 for t in rows if t["out"][r] == "neither") / len(rows) * 100:5.1f}%')

    print('\n=== 3. 同一标的过去的成绩（同一样本池上的同一规则）能不能预测下一笔')
    for r in (1, 2):
        rows = [t for t in mc_rows if t.get('hist') is not None]
        hs = sorted(t['hist'][r] for t in rows)
        cut = [hs[len(hs) // 3], hs[2 * len(hs) // 3]]
        print(f'{r}R  历史平均R 与实际R 相关 {pearson([t["hist"][r] for t in rows], [t["R"][r] for t in rows]):+.3f}'
              f'（历史中位 {statistics.median(t["hist_n"] for t in rows):.0f} 笔）')
        for name, f in (('历史最差三分之一', lambda x: x < cut[0]), ('中间', lambda x: cut[0] <= x < cut[1]),
                        ('历史最好三分之一', lambda x: x >= cut[1])):
            sel = [t for t in rows if f(t['hist'][r])]
            m, se = clustered(sel, lambda t: t['R'][r])
            print(f'    {name:<10} {len(sel):5} 笔  历史 {statistics.fmean(t["hist"][r] for t in sel):+.3f}  '
                  f'实际 {m:+.3f} ± {se:.3f}')


def pearson(xs, ys):
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    sx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    sy = math.sqrt(sum((y - my) ** 2 for y in ys))
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (sx * sy) if sx and sy else float('nan')


def sanity():
    """The skill's own example: TSLA 2026-10-19, range 354.47-362.18, the 10:10 bar closes at 364.18."""
    for date, bars in sessions('TSLA'):
        if date == '2026-10-19':
            hi = max(b[1] for b in bars[:OR_BARS]); lo = min(b[2] for b in bars[:OR_BARS])
            i = next(i for i in range(OR_BARS, LAST_SIGNAL + 1) if bars[i][3] > hi)
            print(f'核对 TSLA 2026-10-19：区间 {lo:.2f}–{hi:.2f}，触发 K 线 #{i} 收盘 {bars[i][3]:.2f}，'
                  f'次根开盘 {bars[i + 1][0]:.2f}')
            return
    print('核对：TSLA 2026-10-19 不在数据里')


if __name__ == '__main__':
    if sys.argv[1:] == ['fetch']:
        fetch()
    else:
        t0 = time.time()
        sanity()
        trades, syms = run()
        report(trades, syms)
        print(f'\n用时 {time.time() - t0:.0f}s')

"""Research-only: the full C2 + CISD Fractal Model of cantolab/open-source-fractal as a trade rule.

Source: https://github.com/cantolab/open-source-fractal, openSourceFractal.pine (MIT, (c) 2026
cantolab). The indicator draws setups; it has no orders. The rule below follows its logic and
adds only the order handling a backtest needs.

Setup (higher timeframe, completed candles; bull shown, bear mirrored):
- C2: low < previous candle's low and close > previous candle's low.
- CISD level: during C2, each lower-timeframe bar that makes the period's new low below the prior
  period's low re-anchors the level to the open of the bearish run that delivered price there
  (indicator lines 709-728, ported). The level is frozen when C2 closes.
- Confirmation: a lower-timeframe close above the level, during C2 after the level bar or during
  C3 / C4. The setup dies once price trades below the C2 low; it ends with C4.
Orders:
- Enter at the open of the lower-timeframe bar after the confirming close (at C3's open when C2
  already confirmed it). One position per symbol; one entry per setup.
- Stop at the C2 low (where the indicator kills the setup). Target: the -2 standard-deviation
  projection (indicator default -1,-2,-3, wick method): level + 2 x (level - C2 low).
- Time exit at the close of C4, where the indicator finishes the setup.
- Fills and exits walk the 5-minute path (SPY: its 1h bars); same candle = stop first.
Costs: crypto 5 bps a side + 5 bps slippage on market fills (entry, stop, time exit); target is a
limit. Placebo: 20 random entries per trade, same symbol, direction, % stop, % target and maximum
holding time, same costs.

Declared before running. Main rule = above, no bias filter, on Coinbase BTC / ETH / SOL 2023-12 ..
2026-11, fractals 5m-1H, 15m-4H, 1H-1D. A fractal passes only if net R > 0 with t >= 2 in both
halves (split 2025-06-01) and it beats its placebo by >= 0.05 R with t >= 2.
Sensitivity only (not the verdict): -1 projection target; candle-range target (C1 high, as in
CRT); the main rule with a daily bias (long only when the prior day closed above its 20-day EMA,
100-day for 1H-1D; short mirrored), since "you need a bias" is the usual reply; SPY 1H-1D on the
cached 2 years of 1h bars at 2 + 2 bps (the model is mostly taught on index futures, which the
cache does not have).

    python3 docs/experiments/fractal_model.py
"""
import datetime as dt
import math
import random
import statistics
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ote_intrabar as I  # noqa: E402
import ote_master as O  # noqa: E402

NY = ZoneInfo('America/New_York')
PLACEBOS = 20


def ltf_bars(path, seconds, htf_key):
    """Lower-timeframe bars from the finest candles, each knowing its path slice and HTF period."""
    out = []
    for idx, c in enumerate(path):
        k = c['time'] // seconds
        if out and out[-1]['k'] == k:
            b = out[-1]
            b['high'], b['low'], b['close'], b['p1'] = max(b['high'], c['high']), min(b['low'], c['low']), c['close'], idx + 1
        else:
            out.append(dict(k=k, time=c['time'], open=c['open'], high=c['high'], low=c['low'], close=c['close'], p0=idx, p1=idx + 1))
    period, last = -1, None
    for b in out:
        h = htf_key(b['time'])
        if h != last:
            period, last = period + 1, h
        b['period'] = period
    return out


def cisd_level(bars, i, d):
    """Indicator lines 709-728 (bull) / 730-749 (bear) for bar i; returns (level, index) or None."""
    up = lambda j: bars[j]['close'] > bars[j]['open']
    dw = lambda j: bars[j]['close'] < bars[j]['open']
    eq = lambda j: bars[j]['close'] == bars[j]['open']
    against, with_ = (dw, up) if d > 0 else (up, dw)  # the delivering run is bearish for a bull setup
    b = bars[i]
    if i >= 1 and (against(i) or eq(i)) and (with_(i - 1) or eq(i - 1)) and not (eq(i) and eq(i - 1)):
        return b['open'], i
    for k in range(2, 11):
        if i - k < 0:
            break
        if (bars[i - k]['low'] < b['low']) if d > 0 else (bars[i - k]['high'] > b['high']):
            break
        if (with_(i - k) or eq(i - k)) and against(i - k + 1):
            first = k - 1
            level, idx = bars[i - first]['open'], i - first
            for j in range(first, -1, -1):
                o = bars[i - j]['open']
                if against(i - j) and ((o > level) if d > 0 else (o < level)):
                    level, idx = o, i - j
            if (level < b['open']) if d > 0 else (level > b['open']):
                level = (b['high'] if up(i) else b['open']) if d > 0 else (b['low'] if dw(i) else b['open'])
                idx = i
            return level, idx
    return None


def daily_bias(path, ema_n, day_key):
    """day -> sign of (previous completed day's close - its EMA)."""
    closes, days = {}, []
    for c in path:
        d = day_key(c['time'])
        if d not in closes:
            days.append(d)
        closes[d] = c['close']
    e, out, prev = None, {}, None
    k = 2 / (ema_n + 1)
    for d in days:
        out[d] = prev
        x = closes[d]
        e = x if e is None else e + k * (x - e)
        prev = (1 if x > e else -1 if x < e else 0)
    return out


def simulate(path, ltf, target='dev2', bias=None, day_key=None):
    n = len(ltf)
    period_end = {}
    for b in ltf:
        period_end[b['period']] = b['p1']
    trades, setups = [], {1: None, -1: None}
    level = {1: None, -1: None}          # (price, index) of the current CISD anchor
    reclaimed = {1: False, -1: False}    # a close beyond the anchor since it formed
    candles, cand = [], None
    l0 = h0 = l1 = h1 = None
    busy_until = -1                       # path index until which a position is open

    def enter(s, i):
        nonlocal busy_until
        d, b = s['dir'], ltf[i]
        e, stop = path[b['p0']]['open'], s['extreme']
        span = abs(s['level'] - stop)
        tp = {'dev2': s['level'] + d * 2 * span, 'dev1': s['level'] + d * span, 'crt': s['c1_far']}[target]
        if d * (e - stop) <= 0 or d * (tp - e) <= 0:
            return
        end = period_end.get(s['period'] + 1, len(path))
        x, how = path[end - 1]['close'], 'time'
        for p in range(b['p0'], end):
            c = path[p]
            if d * (stop - (c['low'] if d > 0 else c['high'])) >= 0:
                x, how = (c['open'] if d * (c['open'] - stop) <= 0 and p > b['p0'] else stop), 'stop'
                break
            if d * ((c['high'] if d > 0 else c['low']) - tp) >= 0:
                x, how = (c['open'] if d * (c['open'] - tp) >= 0 and p > b['p0'] else tp), 'target'
                break
        busy_until = p if how != 'time' else end - 1
        trades.append(dict(dir=d, time=b['time'], entry=e, stop=stop, tp=tp, exit=x, how=how, p0=b['p0'], hold=end - b['p0']))

    for i, b in enumerate(ltf):
        new_period = cand is None or b['period'] != cand['period']
        if new_period:
            if cand:
                candles.append(cand)
            # C2 on the candle that just closed, using CISD state as of the previous bar
            if len(candles) >= 2:
                C, P = candles[-1], candles[-2]
                for d in (1, -1):
                    if (C['l'] < P['l'] and C['c'] > P['l']) if d > 0 else (C['h'] > P['h'] and C['c'] < P['h']):
                        lv = level[d]
                        setups[d] = dict(dir=d, extreme=C['l'] if d > 0 else C['h'], level=lv[0], period=b['period'],
                                         confirmed=reclaimed[d], c1_far=P['h'] if d > 0 else P['l'], dead=False) if lv else None
            for d in (1, -1):  # setups end with C4
                if setups[d] and b['period'] > setups[d]['period'] + 1:
                    setups[d] = None
            l1, h1 = (cand['l'], cand['h']) if cand else (None, None)
            cand = dict(period=b['period'], o=b['open'], h=b['high'], l=b['low'], c=b['close'])
            l0, h0 = b['low'], b['high']
        # entries at this bar's open: confirmation known at the previous close
        for d in (1, -1):
            s = setups[d]
            if not s or s['dead'] or b['p0'] <= busy_until:
                continue
            if bias is not None and bias.get(day_key(b['time'])) != d:
                continue
            prev = ltf[i - 1]
            if s['confirmed'] or (prev['period'] >= s['period'] and d * (prev['close'] - s['level']) > 0):
                setups[d] = None
                enter(s, i)
        # this bar trades: kill setups whose C2 extreme is taken out
        for d in (1, -1):
            s = setups[d]
            if s and ((b['low'] < s['extreme']) if d > 0 else (b['high'] > s['extreme'])):
                setups[d] = None
        # update the forming candle and the CISD anchors with this bar
        if not new_period:
            cand['h'], cand['l'], cand['c'] = max(cand['h'], b['high']), min(cand['l'], b['low']), b['close']
            l0, h0 = min(l0, b['low']), max(h0, b['high'])
        for d in (1, -1):
            if l1 is not None and ((b['low'] == l0 and b['low'] < l1) if d > 0 else (b['high'] == h0 and b['high'] > h1)):
                got = cisd_level(ltf, i, d)
                if got:
                    if not level[d] or got[1] != level[d][1]:
                        reclaimed[d] = False
                    level[d] = got
            if level[d] and i > level[d][1] and d * (b['close'] - level[d][0]) > 0:
                reclaimed[d] = True
    return trades


def score(t, fee, slip):
    d, e, x = t['dir'], t['entry'], t['exit']
    cost = fee * (e + x) + slip * e + (slip * x if t['how'] != 'target' else 0)
    return (d * (x - e) - cost) / abs(e - t['stop']), d * (x - e) / abs(e - t['stop'])


def placebo(path, t, fee, slip, rng):
    d = t['dir']
    ds, dtg = abs(t['entry'] - t['stop']) / t['entry'], abs(t['tp'] - t['entry']) / t['entry']
    rs = []
    for _ in range(PLACEBOS):
        j = rng.randrange(0, len(path) - t['hold'])
        e = path[j]['open']
        stop, tp = e * (1 - d * ds), e * (1 + d * dtg)
        x, mkt = path[j + t['hold'] - 1]['close'], True
        for p in range(j, j + t['hold']):
            c = path[p]
            if d * (stop - (c['low'] if d > 0 else c['high'])) >= 0:
                x = c['open'] if d * (c['open'] - stop) <= 0 and p > j else stop
                break
            if d * ((c['high'] if d > 0 else c['low']) - tp) >= 0:
                x, mkt = (c['open'] if d * (c['open'] - tp) >= 0 and p > j else tp), False
                break
        rs.append((d * (x - e) - fee * (e + x) - slip * e - (slip * x if mkt else 0)) / (e * ds))
    return statistics.fmean(rs)


def evaluate(paths, ltf_sec, htf_key, split, costs, day_key, **kw):
    fee, slip = costs
    rows = []
    for sym, path in paths.items():
        ltf = ltf_bars(path, ltf_sec, htf_key)
        rng = random.Random(sum(map(ord, sym)) + 29)
        for t in simulate(path, ltf, day_key=day_key, **kw.get('per_symbol', {}).get(sym, {}), **{k: v for k, v in kw.items() if k != 'per_symbol'}):
            net, gross = score(t, fee, slip)
            rows.append(dict(dir=t['dir'], half=0 if t['time'] < split else 1, net=net, gross=gross, pb=placebo(path, t, fee, slip, rng),
                             win=t['how'] == 'target', how=t['how'], rr=abs(t['tp'] - t['entry']) / abs(t['entry'] - t['stop'])))
    return rows


def report(name, rows):
    if len(rows) < 3:
        print(f'  {name:<22} 交易不足（{len(rows)}）')
        return False
    mean = statistics.fmean
    seg = [[r for r in rows if r['half'] == k] for k in (0, 1)]
    diff = [r['net'] - r['pb'] for r in rows]
    cell = lambda xs: f'{mean(xs):+.3f}R t{O.tstat(xs):+4.1f} n{len(xs)}' if len(xs) > 2 else '—'
    ok = all(len(s) > 2 and mean([r['net'] for r in s]) > 0 and O.tstat([r['net'] for r in s]) >= 2 for s in seg) \
        and mean(diff) >= .05 and O.tstat(diff) >= 2
    hows = {h: sum(r['how'] == h for r in rows) / len(rows) for h in ('target', 'stop', 'time')}
    print(f"  {name:<22} n {len(rows):>4}  止盈/止损/到时 {100 * hows['target']:.0f}/{100 * hows['stop']:.0f}/{100 * hows['time']:.0f}%  "
          f"计划盈亏比中位 {statistics.median(r['rr'] for r in rows):.2f}  毛 {mean([r['gross'] for r in rows]):+.3f}R  "
          f"净 前半 {cell([r['net'] for r in seg[0]])} | 后半 {cell([r['net'] for r in seg[1]])}  "
          f"安慰剂 {mean([r['pb'] for r in rows]):+.3f}R  减安慰剂 {mean(diff):+.3f}R t{O.tstat(diff):+4.1f}  {'✓ 过线' if ok else '✗'}")
    for d, lab in ((1, '多'), (-1, '空')):
        sub = [r for r in rows if r['dir'] == d]
        if len(sub) > 2:
            print(f"      {lab} n {len(sub):>4}  净 {mean([r['net'] for r in sub]):+.3f}R  减安慰剂 {mean([r['net'] - r['pb'] for r in sub]):+.3f}R "
                  f"t{O.tstat([r['net'] - r['pb'] for r in sub]):+4.1f}")
    return ok


def main():
    crypto = {s: I.load(s) for s in I.SYMS}
    utc_day = lambda t: t // 86400
    ny_day = lambda t: dt.datetime.fromtimestamp(t, NY).date()
    split = O.utc('2025-06-01')
    verdict = []
    for name, ltf_sec, htf_sec, ema_n in (('5m–1H', 300, 3600, 20), ('15m–4H', 900, 4 * 3600, 20), ('1H–1D', 3600, 86400, 100)):
        print(f'\n===== 加密 {name} · BTC/ETH/SOL · Coinbase 2023-12..2026-11 · 5+5 bps =====')
        key = lambda t, s=htf_sec: t // s
        common = dict(paths=crypto, ltf_sec=ltf_sec, htf_key=key, split=split, costs=(5e-4, 5e-4), day_key=utc_day)
        verdict.append((name, report('主规则 · −2 投影止盈', evaluate(**common))))
        report('事后 · −1 投影止盈', evaluate(target='dev1', **common))
        report('事后 · C1 对侧极值止盈', evaluate(target='crt', **common))
        bias = {s: dict(bias=daily_bias(p, ema_n, utc_day)) for s, p in crypto.items()}
        report(f'事后 · 主规则+日线偏向', evaluate(per_symbol=bias, **common))
    spy = O.peek('bars:SPY:1h:long')
    print('\n===== SPY 1H–1D · 2 年 1h（出场按 1h，同根止损优先）· 2+2 bps · 仅参考 =====')
    common = dict(paths={'SPY': spy}, ltf_sec=3600, htf_key=ny_day, split=O.utc('2025-11-27'), costs=(2e-4, 2e-4), day_key=ny_day)
    report('主规则 · −2 投影止盈', evaluate(**common))
    report('−1 投影止盈', evaluate(target='dev1', **common))
    report('C1 对侧极值止盈', evaluate(target='crt', **common))
    report('主规则+日线偏向', evaluate(per_symbol={'SPY': dict(bias=daily_bias(spy, 100, ny_day))}, **common))
    print('\n===== 判定（主规则，加密）=====')
    for name, ok in verdict:
        print(f"  {name:<8} {'✓ 过线' if ok else '✗ 未过线'}")


if __name__ == '__main__':
    main()

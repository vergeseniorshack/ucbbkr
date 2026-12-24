"""Equal-weight basket backtests: the same fixed rules on many symbols, pooled for statistical power.

Each symbol gets its own independent sleeve of capital (no shared cash), and every symbol uses
one common calendar split, so holdout trades from different symbols come from the same period.
Shared-cash portfolio construction lives in portfolio.py; this module only answers
"does the rule hold up across many instruments?".
"""
import bisect
import gzip
import hashlib
import json
import statistics
import threading
import time
import uuid

import market
import records
from control_pool import ETFS, STOCKS
from strategy import (BACKTEST_VERSION, COST_STEPS, HORIZONS, STRATEGIES, VERSION, backtest, cost_settings, cost_sweep,
                      health_checks, sample_status, signals, summarize, executable, validate_bars)
from universe import SYMBOL, directory

MAX_SYMBOLS = 40
MIN_SYMBOLS = 3
# Reuse cached bars this long; daily bars only change once per session.
MAX_AGE = {'1d': 20 * 3600, '1h': 2 * 3600}
LOCK = threading.Lock()
JOB = None


def presets():
    watch = [x['symbol'] for x in market.UNIVERSE if x['asset'] != 'crypto']
    return [
        dict(id='watch', label='关注池 · 美股 / ETF', symbols=watch),
        dict(id='etf', label='固定 ETF 池', symbols=list(ETFS)),
        dict(id='stock', label='固定股票池', symbols=list(STOCKS)),
        dict(id='crypto', label='Crypto · 市值前 10', symbols=None),
        dict(id='custom', label='自定义', symbols=None),
    ]


def crypto_top(count=10):
    try:
        items = [x for x in directory('crypto')['items'] if x.get('rank')]
        ranked = [x['symbol'] for x in sorted(items, key=lambda x: x['rank'])][:count]
    except ValueError:
        ranked = []
    seeds = [x['symbol'] for x in market.UNIVERSE if x['asset'] == 'crypto']
    return ranked if len(ranked) >= MIN_SYMBOLS else seeds


def resolve(spec):
    """Return (label, symbols) for a request body; raises ValueError on invalid input."""
    kind = spec.get('basket', 'etf')
    known = {p['id']: p for p in presets()}
    if kind not in known:
        raise ValueError('未知篮子')
    if kind == 'custom':
        raw = spec.get('symbols') or []
        if isinstance(raw, str):
            raw = raw.replace('，', ',').replace('\n', ',').replace(' ', ',').split(',')
        symbols = list(dict.fromkeys(str(s).strip().upper() for s in raw if str(s).strip()))
        bad = [s for s in symbols if not SYMBOL.fullmatch(s)]
        if bad:
            raise ValueError('代码格式无效：' + '、'.join(bad[:5]))
        if not MIN_SYMBOLS <= len(symbols) <= MAX_SYMBOLS:
            raise ValueError(f'自定义篮子需要 {MIN_SYMBOLS}–{MAX_SYMBOLS} 个标的')
        label = '自定义 · ' + ' '.join(symbols[:4]) + (' …' if len(symbols) > 4 else '')
    elif kind == 'crypto':
        symbols, label = crypto_top(), known[kind]['label']
    else:
        symbols, label = known[kind]['symbols'], known[kind]['label']
    crypto = {s.endswith('-USD') for s in symbols}
    if len(crypto) > 1:
        raise ValueError('篮子内不能混合 Crypto 与美股：两者交易日历不同')
    return label, symbols


def load(symbol, interval):
    """Long research history (~10y daily), refreshed incrementally; reuses caches younger than MAX_AGE."""
    h = market.history(symbol, interval, long=True, ttl=MAX_AGE[interval])
    return h, h['fetched_at'], h['error']


def combine(curves, capital):
    """Sum independent sleeves on the union timeline; a sleeve holds its last value between points."""
    times = sorted({p['time'] for c in curves for p in c})
    pos = [0] * len(curves)
    last = [capital] * len(curves)
    out = []
    for t in times:
        for k, c in enumerate(curves):
            while pos[k] < len(c) and c[pos[k]]['time'] <= t:
                last[k] = c[pos[k]]['value']
                pos[k] += 1
        out.append({'time': t, 'value': sum(last)})
    return out


def pool(runs, capital, curves=False):
    trades = sorted((t for r in runs for t in r['trades']), key=lambda t: (t['exit_time'], t.get('symbol', '')))
    equity = combine([r['equity'] for r in runs], capital)
    bench = combine([r['benchmark'] for r in runs], capital)
    exposure = statistics.mean(r['metrics']['exposure_pct'] for r in runs)
    metrics = summarize(trades, equity, bench, capital * len(runs), exposure)
    if not curves:
        return metrics
    return dict(metrics=metrics, equity=equity, benchmark=bench, trades=trades, status=sample_status(len(trades)))


def align(histories, warmup):
    """Pick a common evaluation window; drop symbols whose history would shrink it."""
    tolerance = 5 * 86400
    warm = {s: b[warmup]['time'] for s, b in histories.items() if len(b) > warmup + 40}
    excluded = {s: '历史不足以预热均线' for s in histories if s not in warm}
    if len(warm) < MIN_SYMBOLS:
        raise ValueError('有足够历史的标的少于 3 个')
    first = statistics.median(warm.values())
    last = statistics.median(histories[s][-1]['time'] for s in warm)
    keep = {}
    for s in warm:
        if warm[s] > first + tolerance:
            excluded[s] = '上市或数据起点较晚，与篮子窗口不对齐'
        elif histories[s][-1]['time'] < last - tolerance:
            excluded[s] = '最近数据缺失或过期'
        else:
            keep[s] = histories[s]
    if len(keep) < MIN_SYMBOLS:
        raise ValueError('对齐后的标的少于 3 个')
    t0 = max(warm[s] for s in keep)
    t1 = min(b[-1]['time'] for b in keep.values())
    return keep, excluded, t0, t1


def index_at(times, stamp):
    return bisect.bisect_left(times, stamp)


def evaluate(histories, horizon, params, issues=None, capture_trials=False):
    """Run all strategies over the basket. histories: {symbol: bars}."""
    keep, excluded, t0, t1 = align(histories, HORIZONS[horizon]['slow'] + 1)
    excluded.update(issues or {})
    split_t = t0 + .7 * (t1 - t0)
    edges_t = [t0 + (t1 - t0) * k / 3 for k in range(4)]
    heavy = cost_settings(params, 2)
    # Extra holdout runs for the cost sweep; 1x is the holdout itself and 2x the stress run.
    sweep = [k for k in COST_STEPS if k not in (1, 2)]
    capital = params['capital']
    windows, eligible = {}, {}
    for s, bars in keep.items():
        try:
            validate_bars(bars)
        except ValueError as exc:
            excluded[s] = str(exc)
            continue
        times = [b['time'] for b in bars]
        first, last, split = index_at(times, t0), bisect.bisect_right(times, t1), index_at(times, split_t)
        window = bars[max(0,first-1):last]
        try:
            market.check_sessions(window,HORIZONS[horizon]['interval'],s.endswith('-USD'))
        except ValueError as exc:
            excluded[s] = str(exc)
            continue
        if any(not executable(b) for b in window):
            excluded[s] = '成交量为零或行情待核验'
            continue
        edges = [index_at(times, t) for t in edges_t[:3]] + [last]
        if min(split-first, last-split, *(b-a for a,b in zip(edges,edges[1:]))) < 10:
            excluded[s] = '共同时间窗口内某段不足 10 根 K 线'
            continue
        windows[s] = dict(i0=first, i1=last, split=split, edges=edges)
        eligible[s] = bars
    if len(eligible) < MIN_SYMBOLS:
        raise ValueError('共同时间窗口内可完成回测的标的少于 3 个')
    results = []
    for spec in STRATEGIES:
        runs = {k: [] for k in ('full', 'train', 'test', 'stress', 'f0', 'f1', 'f2', *(f'c{k}' for k in sweep))}
        rows = []
        for s, bars in eligible.items():
            w = windows[s]
            sig, _ = signals(bars, horizon, spec['id'])

            def go(a, b, settings=params):
                return backtest(bars, horizon, spec['id'], start_index=a, end_index=b, sig=sig, **settings)
            one = dict(full=go(w['i0'], w['i1']), train=go(w['i0'], w['split']), test=go(w['split'], w['i1']),
                       stress=go(w['split'], w['i1'], heavy),
                       **{f'f{k}': go(w['edges'][k], w['edges'][k + 1]) for k in range(3)},
                       **{f'c{k}': go(w['split'], w['i1'], cost_settings(params, k)) for k in sweep})
            for key, run in one.items():
                for t in run['trades']:
                    t['symbol'] = s
                runs[key].append(run)
            test = one['test']['metrics']
            rows.append(dict(symbol=s, test_return_pct=test['return_pct'], test_trades=test['trades'],
                             test_pnl=sum(t['pnl'] for t in one['test']['trades']), test_avg_r=test['avg_r'],
                             full_return_pct=one['full']['metrics']['return_pct'], full_trades=one['full']['metrics']['trades']))
        full = pool(runs['full'], capital, curves=True)
        test_run = pool(runs['test'], capital, curves=capture_trials)
        test = test_run['metrics'] if capture_trials else test_run
        stress = pool(runs['stress'], capital)
        folds = [pool(runs[f'f{k}'], capital) for k in range(3)]
        costs = cost_sweep({1: test, 2: stress, **{k: pool(runs[f'c{k}'], capital) for k in sweep}}, params)
        rows.sort(key=lambda r: r['test_pnl'], reverse=True)
        results.append(dict(id=spec['id'], name=spec['name'], full=full, train=pool(runs['train'], capital),
                            test=test, stress=stress, folds=folds, costs=costs, symbols=rows,
                            checks=health_checks(test, stress, folds, full['metrics'], extra=basket_checks(rows),
                                                 sample_rule='≥30 笔通过 · 跨标的交易相关，有效样本少于笔数', costs=costs)))
        if capture_trials:
            from strategy_evidence import daily_returns
            results[-1]['trial_curve'] = daily_returns(test_run['equity'],capital * len(eligible))
    split_time = min(bars[windows[s]['split']]['time'] for s, bars in eligible.items())
    return dict(results=results, symbols=list(eligible), excluded=excluded, start=t0, end=t1, split_time=split_time,
                coverage=dict(used=len(eligible), requested=len(set(histories) | set(issues or {}))),
                ranking_note='等权独立子账户的固定规则汇总，不是已验证胜率排名；反复查看留出结果仍会造成选择偏差。')


def basket_checks(rows):
    traded = [r for r in rows if r['test_trades']]
    positive = sum(r['test_pnl'] > 0 for r in traded)
    share = positive / len(traded) if traded else 0
    total = sum(r['test_pnl'] for r in rows)
    best = rows[0] if rows else None
    rest = total - (best['test_pnl'] if best else 0)
    return [
        dict(id='breadth', label='标的广度', status='pass' if traded and share >= .5 else 'warn',
             detail=f'{positive} / {len(traded)} 个标的留出期盈利', rule='至少一半有成交的标的留出期盈利'),
        dict(id='leave_best_out', label='剔除最佳标的', status='fail' if total <= 0 else 'pass' if rest > 0 else 'warn',
             detail=('无成交' if not best else f'合计 {total:+.0f} USD' if total <= 0 else f'剔除 {best["symbol"]} 后 {rest:+.0f} USD'),
             rule='去掉留出期最赚钱的一个标的后，合计仍需盈利'),
    ]


def status():
    with LOCK:
        return dict(JOB) if JOB else None


def launch(spec):
    global JOB
    label, symbols = resolve(spec)
    horizon = spec.get('horizon', 'medium')
    if horizon not in HORIZONS:
        raise ValueError('未知周期')
    params = {k: float(spec.get(k, d)) for k, d in
              [('capital', 10000), ('fee_bps', 10), ('slippage_bps', 5), ('risk_pct', 1), ('max_position_pct', 25)]}
    # Validate the parameter ranges before starting a long fetch.
    if not (100 <= params['capital'] <= 1e9 and 0 <= params['fee_bps'] <= 200 and 0 <= params['slippage_bps'] <= 200
            and 0 < params['risk_pct'] <= 5 and 0 < params['max_position_pct'] <= 100):
        raise ValueError('回测参数超出范围')
    with LOCK:
        if JOB and JOB['state'] == 'running':
            raise ValueError('篮子回测正在运行')
        JOB = dict(id=uuid.uuid4().hex[:12], state='running', done=0, total=len(symbols), current=None,
                   error=None, result_id=None, label=label)
        receipt = dict(JOB)
    threading.Thread(target=run, args=(receipt['id'], label, symbols, horizon, params, spec.get('basket')), daemon=True).start()
    return receipt


def run(ident, label, symbols, horizon, params, kind):
    try:
        interval = HORIZONS[horizon]['interval']
        histories, issues, sources = {}, {}, set()
        for s in symbols:
            with LOCK:
                JOB['current'] = s
            try:
                value, fetched, error = load(s, interval)
                histories[s] = value['bars']
                sources.add(value.get('source', ''))
                if error:
                    issues[s] = error
                    if 'HTTP 429' in error:
                        raise ValueError('行情源限流；已取得的数据已缓存，稍后重试会复用')
            except ValueError as exc:
                if '限流' in str(exc) or 'HTTP 429' in str(exc):
                    raise ValueError('行情源限流；已取得的数据已缓存，稍后重试会复用') from exc
                issues[s] = str(exc)
            with LOCK:
                JOB['done'] += 1
        with LOCK:
            JOB['current'] = '计算三套规则'
        failed = {s: m for s, m in issues.items() if s not in histories}
        # The same basket on the same data gives the same result: open the saved record instead of storing a copy.
        sig = records.signature(kind='basket', basket=kind, symbols=sorted(histories), failed=sorted(failed),
                                horizon=horizon, params=params, version=VERSION, engine=BACKTEST_VERSION, ledger=records.TRIAL_VERSION,
                                snapshot=hashlib.sha256(json.dumps(histories, sort_keys=True).encode()).hexdigest())
        found = records.existing('runs', sig)
        if found:
            with LOCK:
                JOB.update(state='complete', current=None, result_id=found, reused=True)
            return
        result = evaluate(histories, horizon, params, failed, capture_trials=True)
        snapshot = json.dumps({s: histories[s] for s in result['symbols']}, sort_keys=True, allow_nan=False).encode()
        result.update(id=ident, kind='basket', basket=kind, symbol=label, horizon=horizon, params=params, signature=sig,
                      created=time.time(), version=VERSION, engine=BACKTEST_VERSION,
                      snapshot_hash=hashlib.sha256(snapshot).hexdigest(), issues=issues,
                      source=dict(source=' · '.join(sorted(sources)) + f' · {len(result["symbols"])} 个标的', stale=bool(issues)))
        saved = records.save_strategy_run(result, gzip.compress(snapshot))
        with LOCK:
            JOB.update(state='complete', current=None, result_id=saved, reused=saved != ident)
    except Exception as exc:  # report every failure to the polling UI
        with LOCK:
            JOB.update(state='error', current=None, error=str(exc) or type(exc).__name__)

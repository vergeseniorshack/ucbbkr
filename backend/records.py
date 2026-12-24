# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Saved experiment records: one record per distinct input, lists that tell records apart, deletion on request."""
import hashlib
import json
import sqlite3
from contextlib import closing

import market
import strategy_evidence

TABLES = ('runs', 'portfolio_runs')
SLOTS = 8   # strategies summarised per strategy-lab record
TRIAL_VERSION = 1


def signature(**parts):
    """Same inputs and the same data snapshot give the same signature; a new rule version gives a new one."""
    return hashlib.sha256(json.dumps(parts, sort_keys=True, allow_nan=False).encode()).hexdigest()[:24]


def existing(table, sig):
    if table not in TABLES:
        raise ValueError('未知记录表')
    with closing(market.db()) as db:
        row = db.execute(f"SELECT id FROM {table} WHERE json_extract(payload,'$.signature')=? "
                         'ORDER BY created DESC LIMIT 1', (sig,)).fetchone()
    return row[0] if row else None


def save_strategy_run(result, snapshot=None):
    """Save the replay and every candidate in one write transaction, including failed screens."""
    symbols = sorted(result.get('symbols') or [result['symbol']])
    scope = signature(kind=result.get('kind', 'single'), symbols=symbols)
    periods = 365 if all(s.endswith('-USD') for s in symbols) else 252
    rows = []
    for rule in result['results']:
        days, returns = rule.pop('trial_curve')
        family = signature(scope=scope, snapshot=result['snapshot_hash'], days=days, engine=result['engine'])
        variant = signature(engine=result['engine'], horizon=result['horizon'], rule=rule['id'], params=result['params'])
        evidence = strategy_evidence.analyze(returns, rule['test']['trades'], periods)
        evidence.update(family=family, variant=variant)
        rule['trial'] = evidence
        payload = dict(rule=rule['name'], strategy=rule['id'], horizon=result['horizon'], params=result['params'],
                       start=days[0] if days else None, end=days[-1] if days else None,
                       test_status=(rule.get('checks') or {}).get('status'),
                       period_sharpe=evidence.get('period_sharpe'))
        rows.append((scope, family, variant, result['id'], result['created'], json.dumps(payload, allow_nan=False)))
    result['trial_scope'] = scope
    with closing(market.db()) as db, db:
        # Two HTTP requests can finish the same replay concurrently. Keep one record.
        db.execute('BEGIN IMMEDIATE')
        found = db.execute("SELECT id FROM runs WHERE json_extract(payload,'$.signature')=? LIMIT 1",
                           (result['signature'],)).fetchone()
        if found:
            return found[0]
        db.execute('INSERT INTO runs VALUES(?,?,?)', (result['id'], result['created'], json.dumps(result, allow_nan=False)))
        if snapshot is not None:
            db.execute('CREATE TABLE IF NOT EXISTS basket_snapshots(id TEXT PRIMARY KEY, data BLOB)')
            db.execute('INSERT INTO basket_snapshots VALUES(?,?)', (result['id'], snapshot))
        db.executemany('INSERT OR IGNORE INTO strategy_trials VALUES(?,?,?,?,?,?)', rows)
    return result['id']


def strategy_trials(result):
    """Refresh selection diagnostics as comparable variants accumulate; old runs remain readable."""
    scope = result.get('trial_scope')
    if not scope:
        return result
    by_family = {}
    with closing(market.db()) as db:
        scope_count = db.execute('SELECT COUNT(DISTINCT variant) FROM strategy_trials WHERE scope=?', (scope,)).fetchone()[0]
        for rule in result['results']:
            trial = rule['trial']
            family = trial['family']
            if family not in by_family:
                rows = db.execute('SELECT created,payload FROM strategy_trials WHERE family=? ORDER BY created DESC,variant',
                                  (family,)).fetchall()
                by_family[family] = [dict(json.loads(payload), created=created) for created,payload in rows]
            peers = by_family[family]
            trial.update(scope_count=scope_count, comparable=len(peers),
                         dsr=strategy_evidence.deflated(trial, [p['period_sharpe'] for p in peers]))
    result['trial_ledger'] = {k: rows[:30] for k,rows in by_family.items()}
    return result


def delete(table, ident):
    if table not in TABLES:
        raise ValueError('未知记录表')
    with closing(market.db()) as db, db:
        removed = db.execute(f'DELETE FROM {table} WHERE id=?', (ident,)).rowcount
        if table == 'runs':
            try:
                db.execute('DELETE FROM basket_snapshots WHERE id=?', (ident,))
            except sqlite3.OperationalError:   # no basket has been saved yet
                pass
    if not removed:
        raise ValueError('记录不存在')
    return dict(ok=True, id=ident)


def _extract(table, paths, limit):
    """Read a few fields of each record in one pass; payloads also hold trades and price snapshots."""
    with closing(market.db()) as db:
        rows = db.execute(f"SELECT id, created, json_extract(payload, {', '.join('?' * len(paths))}) FROM {table} "
                          'ORDER BY created DESC LIMIT ?', (*paths, limit)).fetchall()
    return [(ident, created, json.loads(values)) for ident, created, values in rows]


def strategy_runs(limit=60):
    head = ['$.symbol', '$.horizon', '$.params', '$.kind', '$.requested_dates', '$.start', '$.end',
            '$.coverage', '$.results[0].full.start', '$.results[0].full.end']
    tail = [f'$.results[{i}].{field}' for i in range(SLOTS) for field in ('name', 'checks.status', 'test.trades')]
    out = []
    for ident, created, values in _extract('runs', head + tail, limit):
        symbol, horizon, params, kind, dates, start, end, coverage, first, last = values[:len(head)]
        strategies = [dict(name=values[k], status=values[k + 1], trades=values[k + 2])
                      for k in range(len(head), len(values), 3) if values[k]]
        out.append(dict(id=ident, created=created, symbol=symbol, horizon=horizon, params=params or {},
                        kind=kind or 'single', dates=dates or {}, start=start or first, end=end or last,
                        coverage=coverage, strategies=strategies))
    return out


def portfolio_runs(limit=60):
    paths = ['$.groups', '$.params', '$.start', '$.end', '$.sessions', '$.benchmark', '$.version',
             '$.results.topk.metrics', '$.results.limited.metrics',
             '$.benchmark_curve[0].value', '$.benchmark_curve[#-1].value']
    out = []
    for ident, created, values in _extract('portfolio_runs', paths, limit):
        groups, params, start, end, sessions, benchmark, version, topk, limited, first, last = values
        capital = (params or {}).get('capital') or first  # legacy normalized curves without a capital field
        out.append(dict(id=ident, created=created, groups=groups or {}, params=params or {}, start=start, end=end,
                        sessions=sessions, benchmark=benchmark, version=version,
                        topk=_brief(topk, sessions, benchmark), limited=_brief(limited, sessions, benchmark),
                        benchmark_return_pct=100 * (last / capital - 1) if capital and last else None))
    return out


def _brief(metrics, sessions, benchmark):
    out = {k: (metrics or {}).get(k) for k in ('return_pct', 'cagr_pct', 'drawdown_pct', 'exposure_pct')}
    years = (sessions or 0) / (365 if benchmark == 'BTC-USD' else 252)
    if out['cagr_pct'] is None and out['return_pct'] is not None and years >= .5 and out['return_pct'] > -100:
        # Records saved before portfolio-1.3 have no yearly rate; same formula as portfolio.annualized.
        out['cagr_pct'] = 100 * ((1 + out['return_pct'] / 100) ** (1 / years) - 1)
    return out

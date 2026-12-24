"""Local candidate lists, immutable close alerts, and SEC document links."""
from contextlib import closing
import datetime as dt
import json
import time
from urllib.parse import quote

import fundamentals
import market
from control_pool import STOCKS
from universe import find
from us_sessions import NY


def listed(symbol):
    """Fixed-pool stocks get the fundamental snapshot; other US stocks and ETFs from the radar get its daily plan."""
    if symbol in STOCKS:
        return True
    info = find(symbol)
    return bool(info) and info['asset'] in ('stock','etf') and not info.get('review')


def save(body):
    symbol = str(body.get('symbol','')).strip().upper()
    name = str(body.get('list','')).strip()
    action = body.get('action','add')
    if not 1<=len(name)<=32 or action not in ('add','remove') or (action=='add' and not listed(symbol)):
        raise ValueError('请输入美股或 ETF 代码、列表名称与有效操作')
    from selection import status as selection_status
    latest = selection_status() if action=='add' else None
    with closing(market.db()) as db, db:
        if action=='add':
            db.execute('INSERT OR IGNORE INTO candidate_lists VALUES(?,?,?)',(name,symbol,time.time()))
            if latest['latest']:
                archive(db,latest['snapshot'])
        else:
            db.execute('DELETE FROM candidate_lists WHERE name=? AND symbol=?',(name,symbol))
    return dict(ok=True)


def has_candidates():
    with closing(market.db()) as db:
        return db.execute('SELECT 1 FROM candidate_lists LIMIT 1').fetchone() is not None


def archive(db, snapshot):
    tracked = {s for s, in db.execute('SELECT DISTINCT symbol FROM candidate_lists')}
    day = snapshot['date']
    for row in snapshot['rows']:
        symbol = row['symbol']
        if symbol not in tracked:
            continue
        plan = row.get('setup') or {}
        score = row['scores'].get('swing')
        state = plan.get('state') if score is not None else 'incomplete'
        record = dict(symbol=symbol,date=day,state=state,score=score,plan=plan,
                      version=snapshot['version'],source='SEC EDGAR / '+(row.get('source') or 'Yahoo 日线'),
                      asof=row.get('price_at'),error=row.get('error'))
        payload = json.dumps(record,ensure_ascii=False,allow_nan=False)
        db.execute('INSERT OR REPLACE INTO candidate_observations VALUES(?,?,?)',(symbol,day,payload))
        if state=='confirmed' and (snapshot.get('next_open') or 0)>time.time():
            db.execute('INSERT OR IGNORE INTO candidate_alerts(symbol,day,created,payload) VALUES(?,?,?,?)',
                       (symbol,day,time.time(),payload))


def status():
    with closing(market.db()) as db:
        lists = [dict(name=name,symbol=symbol) for name,symbol in db.execute(
            'SELECT name,symbol FROM candidate_lists ORDER BY name,added,symbol')]
        observations = {s:json.loads(raw) for s,raw in db.execute(
            'SELECT o.symbol,o.payload FROM candidate_observations o WHERE o.day='
            '(SELECT MAX(t.day) FROM candidate_observations t WHERE t.symbol=o.symbol)')}
        alerts = [dict(json.loads(raw),created=created) for created,raw in db.execute(
            'SELECT created,payload FROM candidate_alerts ORDER BY day DESC,symbol LIMIT 75')]
        for symbol in {row['symbol'] for row in lists} - set(STOCKS):
            found = db.execute("SELECT payload FROM scan_results WHERE symbol=? AND interval='1d'",(symbol,)).fetchone()
            observations[symbol] = radar_observation(symbol, market.unpack(found[0]) if found else None)
    return dict(lists=lists,observations=observations,alerts=alerts)


def radar_observation(symbol, scan):
    """The radar's latest daily read under the medium two-EMA rule; no close alerts outside the fixed pool."""
    plan = ((scan or {}).get('plans') or {}).get('medium',{}).get('trend')
    if not plan:
        return dict(symbol=symbol,source='radar',state='radar_missing',score=None,plan={},date=None)
    day = dt.datetime.fromtimestamp(scan['bar_end']-1,NY).date().isoformat() if scan.get('bar_end') else None
    # A failed refresh keeps the last good read; show it, marked stale, rather than nothing.
    state = 'radar_stale' if scan.get('stale') or scan.get('error') else 'radar_ready' if plan.get('eligible') else 'radar_wait'
    return dict(symbol=symbol,source='radar',state=state,score=plan.get('score'),date=day,
                plan=dict(trigger=plan.get('entry'),stop=plan.get('stop')))


def filings(cik):
    from selection import CIKS
    if cik not in CIKS.values():
        raise ValueError('仅支持固定池申报主体')

    def fetch():
        recent = fundamentals.get_sec_json(f'https://data.sec.gov/submissions/CIK{cik:010d}.json')['filings']['recent']
        result = {}
        for form,day,accession,document in zip(recent['form'],recent['filingDate'],
                                                recent['accessionNumber'],recent['primaryDocument']):
            if form in ('10-K','10-Q','8-K') and form not in result and document:
                root = f'https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace("-","")}/'
                result[form] = dict(form=form, date=day, url=root+quote(document,safe=''))
        return list(result.values())

    value,_,error = market.cached(f'sec:filings:{cik}',12*3600,fetch)
    return dict(items=value,error=error)

# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Start the public Coinbase stream and archive closed summaries, with separate perp OI."""
from contextlib import closing
import json
from pathlib import Path
import subprocess
import threading
import time

import execution_costs
import market

SPOT='coinbase-spot-flow-v1'
PERP='kraken-perp-oi-v1'
CONTRACTS={'BTC-USD':'PF_XBTUSD','ETH-USD':'PF_ETHUSD','SOL-USD':'PF_SOLUSD'}
LOCK=threading.Lock()
WORKER=None
STOP=threading.Event()
SNAPSHOT=None
DERIVATIVES={}
STATE='idle'


def archive(source,rows):
    if not rows:
        return
    with closing(market.db()) as db,db:
        db.executemany('INSERT OR IGNORE INTO flow_archive VALUES(?,?,?,?)',
                       ((source,symbol,stamp,json.dumps(data,allow_nan=False)) for symbol,stamp,data in rows))


def reference(symbol,stamp):
    needle=stamp-900
    with closing(market.db()) as db:
        row=db.execute('SELECT stamp,payload FROM flow_archive WHERE source=? AND symbol=? '
                       'AND stamp BETWEEN ? AND ? ORDER BY stamp DESC LIMIT 1',
                       (PERP,symbol,needle-120,needle)).fetchone()
    return json.loads(row[1]) if row else None


def refresh_derivatives():
    global DERIVATIVES
    try:
        data=market.get_json('https://futures.kraken.com/derivatives/api/v3/tickers')
        stamp=int(market.parse_feed_time(data['serverTime']))
        if abs(time.time()-stamp)>120:
            raise ValueError('持仓量报价时钟已过期')
        indexed={t['symbol'].upper():t for t in data['tickers'] if not t.get('suspended')}
        rows={}
        samples=[]
        for symbol,contract in CONTRACTS.items():
            ticker=indexed.get(contract)
            if not ticker or not ticker.get('openInterest') or not ticker.get('markPrice'):
                continue
            row=dict(symbol=contract,at=stamp,price=float(ticker['markPrice']),oi=float(ticker['openInterest']),
                     funding=ticker.get('relativeFundingRate'))
            prior=reference(symbol,stamp)
            samples.append((symbol,stamp,row.copy()))
            if prior and prior['oi']>0 and prior['price']>0:
                row.update(oi_change=100*(row['oi']/prior['oi']-1),price_change=100*(row['price']/prior['price']-1))
            rows[symbol]=row
        archive(PERP,samples)
        with LOCK:
            DERIVATIVES=dict(items=rows,at=stamp,error=None)
    except (ValueError,KeyError,TypeError,OSError) as exc:
        with LOCK:
            DERIVATIVES=dict(DERIVATIVES,error=str(exc))


def derivative_loop():
    while not STOP.is_set():
        refresh_derivatives()
        STOP.wait(60)


def capture():
    global SNAPSHOT,STATE
    script=Path(__file__).with_name('spot_stream.mjs')
    archived={}
    costs=execution_costs.Sampler()
    try:
        with subprocess.Popen(['node',str(script)],stdout=subprocess.PIPE,text=True) as process:
            try:
                execution_costs.activate()
                for line in process.stdout:
                    if STOP.is_set():
                        break
                    data=json.loads(line)
                    rows=[(symbol,row['stamp']//1000,dict(row, observed_at=data['at']//1000))
                          for symbol,item in data['products'].items() for row in item['minutes'][-2:]
                          if row['stamp']//1000>archived.get(symbol,0)]
                    archive(SPOT,rows)
                    archive(execution_costs.SOURCE,costs.observe(data))
                    for symbol,stamp,_ in rows:
                        archived[symbol]=stamp
                    with LOCK:
                        SNAPSHOT=data
                        STATE=data['status']
            finally:
                if process.poll() is None:
                    process.terminate()
    except (OSError,ValueError) as exc:
        with LOCK:
            STATE='error · '+str(exc)
    else:
        with LOCK:
            STATE='stopped'


def derivative_running():
    return any(t.name=='vernier-perp-oi' for t in threading.enumerate())


def start(derivatives=True):
    global WORKER,STATE
    with LOCK:
        if STOP.is_set():
            raise ValueError('后台正在退出')
        if not WORKER or not WORKER.is_alive():
            STATE='connecting'
            WORKER=threading.Thread(target=capture,daemon=True)
            WORKER.start()
        if derivatives and not derivative_running():
            threading.Thread(target=derivative_loop,daemon=True,name='vernier-perp-oi').start()
        return dict(state=STATE)


def status():
    with LOCK:
        now=time.time()
        healthy=bool(SNAPSHOT and now*1000-SNAPSHOT['at']<15_000 and STATE=='live')
        perp=dict(DERIVATIVES,stale=not DERIVATIVES.get('at') or now-DERIVATIVES['at']>150,collecting=derivative_running())
        return dict(state=STATE,healthy=healthy,spot=SNAPSHOT,perp=perp)

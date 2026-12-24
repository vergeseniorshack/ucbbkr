# free signals: https://194-242-56-10.sslip.io/m/gh
"""Audit close-of-session feed gaps and retain source observations for targeted recovery."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, datetime, timedelta
import json
import math
import re
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import market
import paper
from us_sessions import NY, bounds, due_session

FIELDS = ("open", "high", "low", "close", "volume")
SOURCES = ("Yahoo", "Nasdaq")
RETRY_SECONDS = 300
POLL_SECONDS = 60
BATCH_SIZE = 8


def init():
    with closing(market.db()) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS quote_audit_cases (
            day TEXT, symbol TEXT, kind TEXT, noticed REAL, deadline REAL, reason TEXT, booked REAL,
            PRIMARY KEY(day,symbol))""")
        # market.init creates quote_audit_readings for consumers even without the background worker.


def discover(day, deadline, now):
    with closing(market.db()) as db, db:
        tasks = {k: json.loads(v) for k, v in db.execute(
            "SELECT scope,payload FROM research_tasks WHERE day=? AND scope IN ('fixed-stock','fixed-etf','rotation-stock','rotation-etf','hot')", (day,)
        )}
        accounts = [json.loads(raw) for raw, in db.execute(
            "SELECT payload FROM paper_accounts WHERE json_extract(payload,'$.status')='active'"
        )]
        for kind in ("stock", "etf"):
            scopes = ["fixed-" + kind, "rotation-" + kind] + (["hot"] if kind == "stock" else [])
            missing = {s: why for scope in scopes for s, why in
                       (tasks.get(scope, {}).get("failed") or {}).items() if why != "insufficient"}
            if kind == "stock":
                saved = db.execute("SELECT payload FROM settings WHERE key='equity-selection-latest'").fetchone()
                snapshot = json.loads(saved[0]) if saved else {}
                if snapshot.get("date") == day:
                    for row in snapshot["rows"]:
                        if row.get("price_error") or "日线过期" in (row.get("error") or ""):
                            missing.setdefault(row["symbol"], "选股日线缺失")
            times = []
            for account in accounts:
                if account["params"]["pool"] != kind:
                    continue
                waiting = account.get("settlement") or {}
                if waiting.get("day") == day:
                    for symbol in waiting["missing"]:
                        missing.setdefault(symbol, "模拟盘待结算")
                pending = account.get("pending") or {}
                if pending.get("asof") == day:
                    for symbol in pending.get("missing") or []:
                        missing.setdefault(symbol, "模拟盘计划缺日线")
                for log in account.get("log", []):
                    if log["date"] != day:
                        continue
                    times.append(log["processed_at"])
                    audit = log.get("audit") or {}
                    for symbol in audit.get("missing_holdings") or []:
                        missing.setdefault(symbol, "持仓止损缺日线")
                    for symbol in audit.get("missing_entries") or []:
                        missing.setdefault(symbol, "计划入场缺日线")
            booked = min(times, default=None)
            db.executemany("INSERT OR IGNORE INTO quote_audit_cases VALUES (?,?,?,?,?,?,?)", [
                (day, s, "etf" if s == "SPY" else kind, now, deadline, why, booked) for s, why in missing.items()
                if re.fullmatch(r"[A-Z0-9][A-Z0-9.\-]{0,15}", s)
            ])
            if booked is not None:
                db.execute("UPDATE quote_audit_cases SET booked=? WHERE day=? AND kind=? AND booked IS NULL",
                           (booked, day, kind))


def yahoo_bar(day, symbol):
    data = market.yahoo_chart(symbol.replace(".", "-"), "1d")
    quote = data["indicators"]["quote"][0]
    for i, stamp in reversed(list(enumerate(data.get("timestamp", [])))):
        if datetime.fromtimestamp(stamp, NY).date().isoformat() == day:
            return {f: quote[f][i] for f in FIELDS}
    return None


def nasdaq_bar(day, symbol, kind):
    prev = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
    params = urlencode(dict(assetclass="etf" if kind == "etf" else "stocks", fromdate=prev, todate=day, limit=8))
    request = Request(f"https://api.nasdaq.com/api/quote/{symbol}/historical?{params}", headers={
        "User-Agent": "Mozilla/5.0", "Accept": "application/json", "Referer": "https://www.nasdaq.com/",
    })
    with urlopen(request, timeout=8) as response:
        data = json.load(response)
    if (data.get("status") or {}).get("rCode") != 200:
        raise ValueError("Nasdaq 历史报价不可用")
    expected = date.fromisoformat(day).strftime("%m/%d/%Y")
    for row in ((data.get("data") or {}).get("tradesTable") or {}).get("rows") or []:
        if row["date"] == expected:
            return {f: float(row[f].replace("$", "").replace(",", "")) for f in FIELDS}
    return None


def probe(task):
    day, symbol, kind, source = task
    bar = None
    try:
        bar = yahoo_bar(day, symbol) if source == "Yahoo" else nasdaq_bar(day, symbol, kind)
        if bar is None:
            quality = "缺日线"
        elif any(not isinstance(bar[f], (int, float)) or not math.isfinite(bar[f]) for f in FIELDS):
            quality = "价量缺项"
            bar = None
        elif (bar["low"] <= 0 or bar["volume"] <= 0 or bar["low"] > min(bar["open"], bar["close"])
              or bar["high"] < max(bar["open"], bar["close"])):
            quality = "价量异常"
        else:
            quality = "ok"
    except HTTPError as exc:
        quality = f"HTTP {exc.code}"
    except (OSError, ValueError, TypeError, KeyError, IndexError):
        quality = "读取失败"
    return day, symbol, source, time.time(), quality, json.dumps(bar, allow_nan=False)


def check(now):
    with closing(market.db()) as db:
        queue = db.execute("""
            WITH sources(source) AS (VALUES ('Yahoo'), ('Nasdaq'))
            SELECT c.day,c.symbol,c.kind,s.source
            FROM quote_audit_cases c CROSS JOIN sources s
            LEFT JOIN quote_audit_readings r
            ON r.day=c.day AND r.symbol=c.symbol AND r.source=s.source
            WHERE c.deadline>?
            GROUP BY c.day,c.symbol,s.source
            HAVING coalesce(max(r.quality='ok'),0)=0 AND coalesce(max(r.checked),0)<=?
            ORDER BY coalesce(max(r.checked),0),c.day,c.symbol,s.source LIMIT ?
        """, (now, now - RETRY_SECONDS, BATCH_SIZE)).fetchall()
        # Once both sources answered but disagree, revisit both until prices converge.
        active = db.execute("SELECT c.day,c.symbol,c.kind FROM quote_audit_cases c "
                            "JOIN quote_audit_readings r USING(day,symbol) WHERE c.deadline>? "
                            "GROUP BY c.day,c.symbol HAVING count(DISTINCT CASE WHEN r.quality='ok' "
                            "THEN r.source END)=2 AND max(r.checked)<=? ORDER BY max(r.checked)",
                            (now,now-RETRY_SECONDS)).fetchall()
    if active:
        days = {d:market.conflicts(d) for d in {item[0] for item in active}}
        retry = [(d,s,k,src) for d,s,k in active if s in days[d] for src in SOURCES]
        queue = (retry + queue)[:BATCH_SIZE]
    if not queue:
        return
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(probe, queue))
    with closing(market.db()) as db, db:
        db.executemany("INSERT OR IGNORE INTO quote_audit_readings VALUES (?,?,?,?,?,?)", results)
    if any(row[4]=='ok' for row in results):
        market.SCAN_WAKE.set()
        market.PAPER_WAKE.set()


def status():
    rows = []
    with closing(market.db()) as db:
        for day, symbol, kind, noticed, deadline, reason, booked in db.execute(
            "SELECT * FROM quote_audit_cases ORDER BY day DESC,noticed DESC,symbol LIMIT 40"
        ):
            readings = db.execute(
                "SELECT source,checked,quality,payload FROM quote_audit_readings WHERE day=? AND symbol=? ORDER BY checked",
                (day, symbol),
            ).fetchall()
            sources = {}
            for source in SOURCES:
                own = [r for r in readings if r[0] == source]
                first = next((r for r in own if r[2] == "ok"), None)
                sources[source] = dict(first_valid=first[1] if first else None,
                                       first_bar=json.loads(first[3]) if first else None,
                                       quality=own[-1][2] if own else "等待查询")
            y, n = (sources[s]["first_bar"] for s in SOURCES)
            delta = {f: 100 * (n[f] / y[f] - 1) for f in FIELDS} if y and n else None
            rows.append(dict(day=day, symbol=symbol, kind=kind, noticed=noticed, deadline=deadline,
                             booked=booked, reason=reason, sources=sources, difference_pct=delta))
    if rows:
        states = market.quote_states(min(r['day'] for r in rows),max(r['day'] for r in rows))
        for row in rows:
            state = states.get((row['day'],row['symbol'])) or {}
            row.update(conflict=state.get('conflict',[]), volume_alert=state.get('volume_alert',False),
                       latest_difference_pct=state.get('difference_pct'), checked=state.get('checked'))
    return dict(cases=rows,price_limit_pct=market.PRICE_LIMIT*100,price_floor=market.PRICE_FLOOR,
                volume_limit_pct=market.VOLUME_LIMIT*100)


def tick():
    now = datetime.now(NY)
    day = due_session(now)
    if day:
        deadline = bounds(paper.next_session(date.fromisoformat(day)))[0].timestamp()
        discover(day, deadline, now.timestamp())
    # Settlement can remain pending past the following open. Keep only those cases alive.
    with closing(market.db()) as db, db:
        for raw, in db.execute("SELECT payload FROM paper_accounts WHERE json_extract(payload,'$.settlement') IS NOT NULL "
                               "AND json_extract(payload,'$.status')='active'"):
            account = json.loads(raw)
            waiting = account["settlement"]
            for session, symbols in (waiting.get('gaps') or {waiting['day']:waiting['missing']}).items():
                for symbol in symbols:
                    kind = "etf" if symbol == "SPY" else account["params"]["pool"]
                    db.execute("INSERT INTO quote_audit_cases VALUES(?,?,?,?,?,?,NULL) ON CONFLICT(day,symbol) "
                               "DO UPDATE SET deadline=max(deadline,excluded.deadline)",
                               (session,symbol,kind,waiting["since"],now.timestamp()+600,"模拟盘待结算"))
    check(time.time())


def run(stop):
    while not stop.is_set():
        try:
            tick()
        except Exception as exc:
            print('日线第二源核验：' + str(exc), flush=True)
        stop.wait(POLL_SECONDS)

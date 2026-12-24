# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Immutable, reproducible research runs outside the interactive replay engine."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import time

import market


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def file_digest(path):
    with Path(path).open('rb') as f:
        value = hashlib.sha256()
        for block in iter(lambda:f.read(1024*1024),b''):
            value.update(block)
    return value.hexdigest()


def record(key, title, method, inputs, params, result):
    """Same method, inputs and settings reuse the first result. Changes make a new provenance record."""
    if not inputs:
        raise ValueError('研究必须记录数据指纹')
    ident = digest([key,method,inputs,params])[:24]
    payload = dict(id=ident,key=key,title=title,method=method,inputs=inputs,params=params,report=result)
    with closing(market.db()) as db, db:
        db.execute('INSERT OR IGNORE INTO research_experiments VALUES(?,?,?,?)',
                   (ident,key,time.time(),json.dumps(payload,allow_nan=False)))
    return ident


def listing():
    with closing(market.db()) as db:
        rows = db.execute("SELECT id, kind, created, json_extract(payload,'$.title') FROM research_experiments "
                          "WHERE json_extract(payload,'$.invalidated') IS NULL "
                          'ORDER BY created DESC LIMIT 40').fetchall()
    return [dict(id=i,key=k,created=t,title=s) for i,k,t,s in rows]


def get(ident=None, key=None):
    with closing(market.db()) as db:
        if ident:
            row = db.execute('SELECT created,payload FROM research_experiments WHERE id=?',(ident,)).fetchone()
        else:
            row = db.execute("SELECT created,payload FROM research_experiments WHERE kind=? "
                             "AND json_extract(payload,'$.invalidated') IS NULL ORDER BY created DESC LIMIT 1",
                             (key,)).fetchone()
    return dict(json.loads(row[1]),created=row[0]) if row else None

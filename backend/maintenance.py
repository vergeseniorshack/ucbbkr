# free signals: https://194-242-56-10.sslip.io/m/gh
"""Database upkeep. Run only while the server is stopped (VACUUM needs the database to itself).

    python3 backend/maintenance.py compact            # compress cache rows still stored as text, then VACUUM
    python3 backend/maintenance.py compact --dry-run  # only report what would change

Cache rows written before 2026-12-02 are plain JSON; new code writes zlib-compressed rows (market.pack) and
reads both, so this only speeds up the shrink that refreshes would bring anyway. It also drops cached daily
bars of symbols that are no longer in the listed US directory (delisted or excluded) and older than 30 days.
"""
import argparse
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import market  # noqa: E402

GONE_AFTER = 30 * 86400


def compact(path, dry_run=False):
    before = path.stat().st_size
    directory = market.peek('directory:v2:us') or {}
    import universe
    listed = {x['symbol'] for x in directory.get('items', []) if x.get('asset') != 'stock' or not universe.excluded(x.get('name'))}
    listed |= {x['symbol'] for x in market.UNIVERSE}
    packed = dropped = 0
    now = time.time()
    with closing(sqlite3.connect(str(path), timeout=30)) as db:
        rows = db.execute('SELECT key, fetched, payload FROM cache').fetchall()
        for key, fetched, payload in rows:
            parts = key.split(':')
            if listed and parts[0] == 'bars' and not parts[1].endswith('-USD') and parts[1] not in listed \
                    and now - fetched > GONE_AFTER:
                dropped += 1
                if not dry_run:
                    db.execute('DELETE FROM cache WHERE key=?', (key,))
                continue
            if isinstance(payload, str):
                packed += 1
                if not dry_run:
                    db.execute('UPDATE cache SET payload=? WHERE key=?', (market.pack(market.unpack(payload)), key))
        if not dry_run:
            db.commit()
            db.execute('VACUUM')
    after = path.stat().st_size
    print(f'{path.name}: 压缩 {packed} 行，删除 {dropped} 行已不在目录中的旧日线；'
          + (f'{before / 1e6:.0f} MB → {after / 1e6:.0f} MB' if not dry_run else '（试运行，未改动）'))


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description='Vernier 数据库维护（先停服务）')
    ap.add_argument('command', choices=('compact',))
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--db', type=Path, default=market.DB)
    a = ap.parse_args()
    compact(a.db, a.dry_run)

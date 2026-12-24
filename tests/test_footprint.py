# free signals: https://194-242-56-10.sslip.io/m/gh
import datetime as dt
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
import footprint as fp
from us_sessions import NY


def at(day, hour, minute=0):
    return dt.datetime.combine(dt.date.fromisoformat(day), dt.time(hour, minute), NY).timestamp()


class FakeRecorder:
    def __init__(self, symbols, beat=None):
        self.symbols, self.beat = symbols, beat

    def verified(self, _symbol):
        return self.beat

    def status(self, _symbol):
        return {}


class FootprintTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = patch.object(fp, 'DB', Path(self.tmp.name) / 'fp.sqlite')
        self.db.start()
        fp.init()
        fp._cache.clear()

    def tearDown(self):
        self.db.stop()
        self.tmp.cleanup()

    def test_proof_needs_one_run_across_both_ends(self):
        self.assertTrue(fp.proven([[1, 10]], [[11, 20]], [[21, 22]]))
        self.assertFalse(fp.proven([[1, 10]], [[11, 18]], [[21, 22]]))        # 19-20 missing
        self.assertFalse(fp.proven(None, [[11, 20]], [[21, 22]]))             # nothing before
        self.assertFalse(fp.proven([[1, 10]], [[11, 20]], None))              # nothing after
        self.assertTrue(fp.proven([[1, 10]], [[11, 20]], None, verified=20))  # heartbeat after the end
        self.assertTrue(fp.proven([[1, 10]], [], [[11, 11]]))                 # a quiet window
        self.assertFalse(fp.proven([[1, 10]], [], [[12, 12]]))

    def test_ingest_dedupes_and_proves_a_candle(self):
        t0 = 1_800_000_000 // 3600 * 3600
        trades = [(i, t0 - 30 + i, 100 + i * .001, 1.0, 'b' if i % 3 else 's') for i in range(1, 400)]
        self.assertEqual(fp.ingest('X-USD', trades[:200]), 200)
        self.assertEqual(fp.ingest('X-USD', trades[150:]), 199)           # overlap ignored
        self.assertEqual(fp.ingest('X-USD', trades), 0)
        with fp.db() as c:
            cells, count = fp.exact_cells('X-USD', t0, t0 + 300, c)
        inside = [t for t in trades if t0 <= t[1] < t0 + 300]
        self.assertEqual(count, len(inside))
        self.assertAlmostEqual(sum(b for b, _ in cells.values()), sum(1 for t in inside if t[4] == 'b'))
        self.assertAlmostEqual(sum(s for _, s in cells.values()), sum(1 for t in inside if t[4] == 's'))
        # Drop one trade inside the window: the candle can no longer be proven.
        with fp.db() as c:
            c.execute('DELETE FROM trade_minutes')
        fp.ingest('X-USD', [t for t in trades if t[0] != 100])
        with fp.db() as c:
            self.assertIsNone(fp.exact_cells('X-USD', t0, t0 + 300, c))

    def test_backfill_walks_back_and_joins_older_runs(self):
        now = 1_800_000_000
        every = {i: (i, now - (10_000 - i) * 2, 50.0, 1.0, 'b') for i in range(1, 10_001)}
        fp.ingest('Y-USD', [every[i] for i in range(9_900, 10_001)])     # live recorder
        fp.ingest('Y-USD', [every[i] for i in range(8_000, 8_500)])      # an older stored run
        asked = []

        def fetch(cursor):
            asked.append(cursor)
            ids = range(max(1, cursor - 300), cursor)
            return [dict(trade_id=i, time=dt.datetime.fromtimestamp(every[i][1], dt.timezone.utc).isoformat(),
                         price='50', size='1', side='sell') for i in reversed(ids)]
        with patch.object(fp.time, 'time', return_value=now):
            fp.backfill('Y-USD', 4, threading.Event(), fetch=fetch)
        horizon = now - 4 * 3600
        with fp.db() as c:
            stored = sum(r[0] for r in c.execute('SELECT count FROM trade_minutes'))
        self.assertEqual(asked[0], 9_900)
        self.assertIn(8_000, asked)          # jumped over the older run instead of refetching it
        self.assertNotIn(8_200, asked)
        oldest = min(i for i, (_, t, *_x) in every.items() if t > horizon)
        self.assertGreaterEqual(stored, 10_000 - oldest)

    def test_spread_keeps_volume_and_follows_direction(self):
        levels = fp.defaultdict(lambda: [0.0, 0.0])
        fp.spread(levels, dict(open=10, high=11, low=9.5, close=10.8, volume=300), .5, None)
        self.assertAlmostEqual(sum(b for b, _ in levels.values()), 300)
        self.assertEqual(sorted(levels), [19, 20, 21])
        self.assertAlmostEqual(levels[19][0], 100)
        fp.spread(levels, dict(open=10, high=10, low=10, close=10, volume=50), .5, 10.2)  # flat, below prior
        self.assertAlmostEqual(levels[20][1], 50)

    def test_calibrate_scales_hours_to_the_hourly_bar_and_clips_spikes(self):
        start = at('2026-12-01', 9, 30)
        subs = [dict(time=int(start + 60 * k), open=1, high=1, low=1, close=1, volume=10.0) for k in range(60)]
        subs[5]['volume'] = 10_000.0
        out, hours, adjusted = fp.calibrate(subs, {fp.bucket(start, '1h', False): 1200.0}, False)
        self.assertEqual((hours, adjusted), (1, 1))
        self.assertAlmostEqual(sum(b['volume'] for b in out), 1200.0)
        self.assertAlmostEqual(out[5]['volume'], out[0]['volume'] * 4)

    def test_buckets_match_chart_candles(self):
        self.assertEqual(fp.bucket(at('2026-12-01', 13, 29), '4h', False), (dt.date(2026, 12, 1), 0))
        self.assertEqual(fp.bucket(at('2026-12-01', 13, 30), '4h', False), (dt.date(2026, 12, 1), 1))
        self.assertEqual(fp.bucket(at('2026-12-01', 10, 31), '1h', False), (dt.date(2026, 12, 1), 1))
        monday = dt.datetime(2026, 11, 30, tzinfo=dt.timezone.utc).timestamp()
        self.assertEqual(fp.bucket(monday + 6 * 86400 + 3600, '1w', True), dt.date(2026, 11, 30))

    def test_build_prefers_proven_trades_and_aligns_step_to_the_tick(self):
        t0 = 1_800_000_000 // 3600 * 3600
        trades = [(i, t0 - 120 + i, 100 + (i % 50) * .01, 2.0, 'b' if i % 2 else 's') for i in range(1, 3_900)]
        fp.ingest('Z-USD', trades)
        candle = dict(time=t0, open=100, high=100.5, low=100, close=100.2, volume=1)
        with patch.object(fp, 'sub_candles', side_effect=AssertionError('should not need sub-candles')):
            got = fp.build('Z-USD', '1h', [candle], True, now=t0 + 7200, recorder=FakeRecorder(('Z-USD',)))
        c = got['candles'][0]
        self.assertTrue(c['exact'])
        self.assertEqual(c['source'], 'trades')
        inside = [t for t in trades if t0 <= t[1] < t0 + 3600]
        self.assertAlmostEqual(c['buy'] + c['sell'], 2.0 * len(inside))
        self.assertAlmostEqual(got['step'] / got['tick'], round(got['step'] / got['tick']))
        with self.assertRaises(ValueError):
            fp.build('Z-USD', '1h', [candle], True, step='-1', recorder=FakeRecorder(('Z-USD',)))


if __name__ == '__main__':
    unittest.main()

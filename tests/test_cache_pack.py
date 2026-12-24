# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
from pathlib import Path
import json
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
import market


class CachePackTests(unittest.TestCase):
    def test_new_rows_are_compressed_and_old_text_rows_still_read(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(market, 'DB', Path(tmp) / 'c.sqlite'):
            market.init()
            bars = [dict(time=i, open=1.0, high=2.0, low=.5, close=1.5, volume=10.0) for i in range(500)]
            value, _, error = market.cached('k:new', 60, lambda: dict(bars=bars))
            self.assertEqual((value['bars'][-1]['time'], error), (499, None))
            with market.db() as c:
                raw = c.execute("SELECT payload FROM cache WHERE key='k:new'").fetchone()[0]
                c.execute('INSERT INTO cache VALUES(?,?,?)', ('k:old', time.time(), json.dumps(dict(bars=bars))))
            self.assertTrue(bytes(raw).startswith(market.PACKED))
            self.assertLess(len(raw), len(json.dumps(dict(bars=bars))) / 4)
            self.assertEqual(market.peek('k:new'), market.peek('k:old'))
            self.assertEqual(market.cached('k:old', 60, lambda: 1 / 0)[0]['bars'], bars)


if __name__ == '__main__':
    unittest.main()

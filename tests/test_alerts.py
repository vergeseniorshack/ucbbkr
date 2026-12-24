from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
import market
import alerts

NOW = 1_800_000_000.0


class AlertTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = patch.object(market, 'DB', Path(self.tmp.name) / 'alerts.sqlite')
        self.db.start()
        market.init()
        alerts.init()
        self.said = []

    def tearDown(self):
        self.db.stop()
        self.tmp.cleanup()

    def run_check(self, quotes, now=NOW):
        return alerts.check(now, quote=lambda s: quotes[s], announce=self.said.append)

    def test_one_watching_alert_per_symbol_and_levels_are_checked(self):
        alerts.create(dict(symbol='BTC-USD', stop=50000, target=70000))
        alerts.create(dict(symbol='BTC-USD', stop=52000, target=70000))
        rows = alerts.listing()['alerts']
        self.assertEqual([(a['symbol'], a['stop']) for a in rows], [('BTC-USD', 52000)])
        for bad in (dict(symbol='NOPE', stop=1), dict(symbol='SPY', stop=0), dict(symbol='SPY', stop=10, target=9)):
            with self.assertRaises(ValueError):
                alerts.create(bad)

    def test_a_fresh_quote_past_a_level_hits_once_and_stale_quotes_never_do(self):
        alerts.create(dict(symbol='BTC-USD', stop=50000, target=70000))
        alerts.create(dict(symbol='SPY', stop=600, target=None))
        stale = {'BTC-USD': dict(price=49000, time=NOW - 200, stale=False), 'SPY': dict(price=590, time=NOW, stale=True)}
        self.assertEqual(self.run_check(stale), [])
        fresh = {'BTC-USD': dict(price=71000, time=NOW - 10, stale=False), 'SPY': dict(price=610, time=NOW - 250, stale=False)}
        hits = self.run_check(fresh)
        self.assertEqual([(a['symbol'], a['status'], a['hit_price']) for a in hits], [('BTC-USD', 'target', 71000)])
        self.assertEqual(len(self.said), 1)
        self.assertIn('不会自动下单', self.said[0])
        self.assertEqual(self.run_check({**fresh, 'BTC-USD': dict(price=10, time=NOW, stale=False)}), [])
        spy = next(a for a in alerts.listing()['alerts'] if a['symbol'] == 'SPY')
        self.assertEqual((spy['status'], spy['last_price']), ('watching', 610))

    def test_browser_alerts_import_once_and_delete(self):
        local = [dict(id='1', symbol='ETH-USD', stop=2000, target=3000, status='watching', created=NOW - 50),
                 dict(id='2', symbol='SPY', stop=600, target=None, status='stop', hit_price=599, hit_time=NOW - 9,
                      created=NOW - 100),
                 dict(id='3', symbol='NOPE', stop=1, status='watching')]
        self.assertEqual(alerts.import_local(local)['imported'], 2)
        self.assertEqual(alerts.import_local(local)['imported'], 0)
        rows = {a['id']: a for a in alerts.listing()['alerts']}
        self.assertEqual(rows['2']['status'], 'stop')
        self.assertEqual(alerts.delete('2')['alerts'][0]['symbol'], 'ETH-USD')


if __name__ == '__main__':
    unittest.main()

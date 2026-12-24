# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
import datetime as dt
import sys
import tempfile
import time
import types
import unittest
from array import array
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
import company_facts as C
import market


def days(start, n):
    out, d = [], dt.date.fromisoformat(start)
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += dt.timedelta(days=1)
    return out


class CompanyFactsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = patch.object(market, 'DB', Path(self.tmp.name) / 'c.sqlite')
        self.db.start()
        market.init()

    def tearDown(self):
        self.db.stop()
        self.tmp.cleanup()

    def put(self, item, rows, names=None):
        with market.db() as c:
            c.execute('INSERT OR REPLACE INTO cache VALUES(?,?,?)',
                      (C.key(item), time.time(), market.pack(dict(rows=rows, names=names or {}))))

    def panel(self):
        dates = days('2019-01-01', 700)
        close = array('d', (10.0 for _ in dates))
        return types.SimpleNamespace(dates=dates, T=len(dates), symbols=['ABC', 'XYZ'],
                                     close=[close, close], raw_close=[close, close],
                                     traded=[array('d', (2000.0 for _ in dates))] * 2)

    def test_names_match_exactly_after_normalising(self):
        self.assertEqual(C.normal('Apple Inc. - Common Stock'), C.normal('APPLE INC'))
        self.assertEqual(C.normal('BANK OF AMERICA CORP /DE/'), C.normal('Bank of America Corporation Common Stock'))
        self.assertEqual(C.normal('JP Morgan Chase & Co. Common Stock'), C.normal('JPMORGAN CHASE & CO'))
        self.assertEqual(C.normal("Lowe's Companies, Inc. (The) Common Stock"), C.normal('LOWE\u2019S COMPANIES, INC.'))
        self.assertNotEqual(C.normal('Ford Motor Company'), C.normal('Ford Holdings Inc'))

    def test_figures_appear_only_after_the_lag_and_expire(self):
        with market.db() as c:
            c.execute('INSERT INTO cache VALUES(?,?,?)', ('directory:v2:us', time.time(), market.pack(dict(items=[
                dict(symbol='ABC', name='Abc Inc. Common Stock', asset='stock'), dict(symbol='XYZ', name='Xyz Corp', asset='stock'),
                dict(symbol='XYZB', name='Xyz Company', asset='stock')]))))
        self.put(('us-gaap', 'Assets', 'USD', 'CY2025Q4I'), [], {'1': 'ABC INC', '2': 'XYZ CORP', '3': 'XYZ INC'})
        self.put(('us-gaap', 'Assets', 'USD', 'CY2018Q4I'), [[1, '2018-12-31', 100.0]])
        self.put(('us-gaap', 'Assets', 'USD', 'CY2019Q4I'), [[1, '2019-12-31', 120.0]])
        with patch.object(C, 'CIKS', {}):
            self.assertEqual(C.mapping(), {'ABC': 1})   # two filers and two symbols are called XYZ, so neither is used
        panel = self.panel()
        abc, xyz = C.arrays(panel, 'assets')
        at = lambda day: abc[next(i for i, d in enumerate(panel.dates) if d >= day)]
        self.assertNotEqual(at('2019-04-29'), at('2019-04-29'))         # NaN: 2018 figures are not usable yet
        self.assertEqual(at('2019-05-01'), 100)
        self.assertEqual(at('2020-04-28'), 100)                         # 2019 figures arrive on 2020-04-29
        self.assertEqual(at('2020-04-30'), 120)
        self.assertNotEqual(at('2021-07-05'), at('2021-07-05'))         # dropped once older than 550 days
        self.assertNotEqual(xyz[300], xyz[300])

    def test_market_cap_counts_later_splits_once(self):
        with market.db() as c:
            c.execute('INSERT INTO cache VALUES(?,?,?)', ('directory:v2:us', time.time(), market.pack(dict(items=[
                dict(symbol='ABC', name='Abc Inc', asset='stock')]))))
        self.put(('us-gaap', 'Assets', 'USD', 'CY2025Q4I'), [], {'1': 'ABC INC'})
        self.put(('dei', 'EntityCommonStockSharesOutstanding', 'shares', 'CY2019Q1I'), [[1, '2019-02-15', 1000.0]])
        panel = self.panel()
        panel.symbols = ['ABC']
        split = 200                                     # 4:1 split on this session; the adjusted price is 10 throughout
        panel.raw_close = [array('d', (40.0 if i < split else 10.0 for i in range(panel.T)))]
        mcap, = C.arrays(panel, 'mcap')
        self.assertAlmostEqual(mcap[split - 1], 1000 * 40)
        self.assertAlmostEqual(mcap[split + 5], 4000 * 10)
        panel.traded = [array('d', (2e6 for _ in panel.dates))]         # trades $100k a day: a $40k company is a unit error
        self.assertNotEqual(C.arrays(panel, 'mcap')[0][split], C.arrays(panel, 'mcap')[0][split])


if __name__ == '__main__':
    unittest.main()

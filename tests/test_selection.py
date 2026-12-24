# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
import datetime as dt
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))

import fundamentals
import selection
from us_sessions import NY


def fact(start,end,value,filed,form='10-Q'):
    row = dict(end=end,val=value,filed=filed,form=form)
    if start:
        row['start'] = start
    return row


class SelectionTests(unittest.TestCase):
    def test_ttm_bridge_uses_only_known_filings_and_matching_equity(self):
        data = dict(eps=[
            fact('2023-01-01','2023-12-31',4,'2024-02-01','10-K'),
            fact('2024-01-01','2024-12-31',5,'2025-02-03','10-K'),
            fact('2023-01-01','2023-03-31',.8,'2023-05-01'),
            fact('2024-01-01','2024-03-31',1,'2024-05-01'),
            fact('2025-01-01','2025-03-31',2,'2025-05-01'),
            fact('2025-01-01','2025-03-31',99,'2025-05-07','10-Q/A'),
        ], income=[
            fact('2024-01-01','2024-12-31',100,'2025-02-03','10-K'),
            fact('2024-01-01','2024-03-31',25,'2024-05-01'),
            fact('2025-01-01','2025-03-31',50,'2025-05-01'),
        ], equity=[
            fact(None,'2024-03-31',900,'2024-05-01'),
            fact(None,'2025-03-31',1100,'2025-05-01'),
        ])
        asof = dt.date(2025,5,7)
        row = fundamentals.measure(data,120,asof,[])
        self.assertEqual(row['eps'],6)
        self.assertEqual(row['pe'],20)
        self.assertEqual(row['roe'],12.5)
        self.assertAlmostEqual(row['growth'],(6/4.2-1)*100)
        self.assertEqual(row['filed']['eps'],'2025-05-01')
        with self.assertRaisesRegex(ValueError,'拆股'):
            fundamentals.measure(data,120,asof,[dt.date(2025,5,2)])
        with self.assertRaisesRegex(ValueError,'拆股'):
            fundamentals.measure(data,120,asof,[dt.date(2025,2,15)])

    def test_scores_respect_sector_direction_and_missing_factors(self):
        rows = [dict(symbol=s,sector='科技',pe=pe,roe=10,growth=g,relative_strength=1)
                for s,pe,g in [('A',10,None),('B',20,5),('C',25,10),('D',40,10)]]
        rows.append(dict(symbol='E',sector='医疗',pe=1,roe=100,growth=50,relative_strength=2))
        rows.append(dict(symbol='F',sector='科技',pe=None,roe=-5,growth=None,relative_strength=0))
        a,b,c,d,e,f = selection.score_rows(rows)
        self.assertEqual(a['factors']['value']['score'],100)
        self.assertEqual(d['factors']['value']['score'],0)
        self.assertEqual(c['factors']['growth']['score'],75)
        self.assertEqual(b['factors']['quality']['score'],50)
        self.assertIsNone(a['scores']['swing'])
        self.assertIsNotNone(a['scores']['value'])
        self.assertIsNone(e['scores']['value'])
        self.assertEqual(f['scores'],{})

    def test_only_confirmed_setup_has_trade_prices(self):
        bars = [dict(time=i,open=p,high=p+.3,low=p-.3,close=p,volume=100)
                for i,p in enumerate(100+i*.28 for i in range(81))]
        bars[79].update(close=121,low=119.8)
        bars[80].update(close=123.5,high=123.8)
        allowed = selection.trade_setup(bars,True,True)
        blocked = selection.trade_setup(bars,False,False)
        pending = selection.trade_setup(bars[:-1],True,True)
        self.assertEqual(allowed['state'],'confirmed')
        self.assertAlmostEqual(allowed['trigger'],bars[79]['high'])
        self.assertAlmostEqual(allowed['target']-allowed['entry'],2.5*(allowed['entry']-allowed['stop']))
        self.assertIsNone(blocked['entry'])
        self.assertEqual(pending['state'],'watch')
        self.assertIsNone(pending['stop'])

    def test_latest_session_and_next_open_handle_holiday(self):
        self.assertEqual(selection.recent_session(dt.datetime(2026,11,26,18,tzinfo=NY)),'2026-11-25')
        second = selection.following_open(dt.date(2026,11,25))
        self.assertEqual(dt.datetime.fromtimestamp(second,NY),dt.datetime(2026,11,27,9,30,tzinfo=NY))


if __name__=='__main__':
    unittest.main()

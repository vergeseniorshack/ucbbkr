from contextlib import closing
from datetime import date,timedelta
from pathlib import Path
import sys
import tempfile
import time
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))

import market
import us_flow
import workspace


class FlowTests(unittest.TestCase):
    def test_relative_volume_uses_matching_slots_only(self):
        day=date(2026,11,30)
        sessions={day:{0:dict(close=110,volume=300),1:dict(close=110,volume=100)}}
        for n in range(1,38):
            d=day-timedelta(days=n)
            span=us_flow.bounds(d)
            if span:
                slots=int((span[1]-span[0]).total_seconds())//300
                sessions[d]={i:dict(close=100,volume=100 if i<2 else 150_000) for i in range(slots)}
        row=us_flow.at_clock(sessions,day,1)
        self.assertEqual(row['baseline'],20)
        self.assertEqual(row['rvol'],2)
        self.assertAlmostEqual(row['change'],10)
        del sessions[day][0]
        with self.assertRaisesRegex(ValueError,'未对齐'):
            us_flow.at_clock(sessions,day,1)

    def test_market_timestamp_accepts_two_digit_fraction(self):
        t=market.parse_feed_time('2026-11-27T00:02:36.87Z')
        self.assertAlmostEqual(t%1,.87,places=5)

    def test_confirmed_close_is_archived_once_per_symbol_and_date(self):
        original=market.DB
        try:
            with tempfile.TemporaryDirectory() as tmp:
                market.DB=Path(tmp)/'test.sqlite'
                market.init()
                with closing(market.db()) as db,db:
                    db.executemany('INSERT INTO candidate_lists VALUES(?,?,?)',[(x,'AAPL',time.time()) for x in ('观察','科技')])
                    row=dict(symbol='AAPL',scores={'swing':72},setup=dict(state='confirmed',entry=120,stop=115))
                    snapshot=dict(date='2026-11-25',version='test',rows=[row],next_open=time.time()+120)
                    workspace.archive(db,snapshot)
                    row['setup']['stop']=113
                    workspace.archive(db,snapshot)
                    self.assertEqual(db.execute('SELECT count(*) FROM candidate_alerts').fetchone()[0],1)
                result=workspace.status()
                self.assertEqual(result['alerts'][0]['plan']['stop'],115)
                self.assertEqual(result['observations']['AAPL']['plan']['stop'],113)
        finally:
            market.DB=original


if __name__=='__main__':
    unittest.main()

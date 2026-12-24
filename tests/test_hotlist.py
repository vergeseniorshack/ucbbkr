# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
import datetime as dt
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
import hotlist


class HotlistTests(unittest.TestCase):
    def test_candidates_keep_session_boundaries_and_reject_illiquid_rows(self):
        date=dt.datetime(2026,11,20,21,tzinfo=dt.timezone.utc).timestamp()
        catalog={'items':[{'symbol':s,'asset':a} for s,a in
                          [('BRK.B','stock'),('LOW','stock'),('THIN','stock'),('ETF','etf')]]}
        row=dict(currency='USD',quoteType='EQUITY',regularMarketPrice=50,regularMarketVolume=1_000_000,
                 regularMarketChangePercent=4,regularMarketTime=date,averageDailyVolume3Month=800_000)
        quotes=[dict(row,symbol='BRK-B'),dict(row,symbol='BRK-B',regularMarketTime=date+86400*3),
                dict(row,symbol='LOW',regularMarketPrice=2),dict(row,symbol='THIN',regularMarketVolume=1000),
                dict(row,symbol='ETF'),dict(row,symbol='UNKNOWN')]
        dates=hotlist.candidates(quotes,catalog,date+86400*4)
        self.assertEqual(set(dates),{'2026-11-20','2026-11-23'})
        self.assertEqual(list(dates['2026-11-20']),['BRK.B'])
        self.assertEqual(dates['2026-11-20']['BRK.B']['rvol'],1.25)

    def test_round_robin_is_unique_bounded_and_includes_both_tails(self):
        quotes=[dict(symbol=f'S{x:02}',change=15-x if x<20 else -x,
                     rvol=20-x/3,dollar_volume=30_000_000+x)
                for x in range(50)]
        ranked=list(hotlist.short_list(quotes).values())
        self.assertEqual(len(ranked),30)
        self.assertEqual(len({x['symbol'] for x in ranked}),30)
        self.assertEqual([x['bucket'] for x in ranked[:3]],['gain','loss','volume'])
        self.assertEqual([x['priority'] for x in ranked],list(range(1,31)))

    def test_developing_session_cannot_replace_previous_close(self):
        friday = dt.datetime(2026,11,20,21,tzinfo=dt.timezone.utc).timestamp()
        monday = dt.datetime(2026,11,23,17,tzinfo=dt.timezone.utc).timestamp()
        persisted=dict(date='2026-11-20',basis='closed',items={f'S{i}':{} for i in range(30)},
                       fetched_at=friday+100)
        rows={'2026-11-20': {'OLD': {}}, '2026-11-23': {'NOW': {}}}
        with patch.object(hotlist.market,'history',return_value={'stale':False,'last_bar_at':friday}), \
             patch.object(hotlist,'read_saved',return_value=persisted), \
             patch.object(hotlist.market,'cached',return_value=({'quotes':[],'errors':[]},monday,None)), \
             patch.object(hotlist,'candidates',return_value=rows), \
             patch.object(hotlist,'short_list',return_value={'OLD':{}}):
            self.assertEqual(hotlist.lookup({}),persisted)

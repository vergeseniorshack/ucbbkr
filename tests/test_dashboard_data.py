# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
import datetime as dt
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
import market
import market_context
import onchain
import screening
import universe


class DashboardDataTests(unittest.TestCase):
    def test_directory_excludes_test_and_warrant_and_marks_geared_etf(self):
        directory = universe.parse_directory(
            'Nasdaq Traded|Symbol|Security Name|Listing Exchange|ETF|Test Issue\n'
            'Y|VOO|Vanguard S&P 500 ETF|P|Y|N\n'
            'Y|UPRO|ProShares UltraPro S&P500|P|Y|N\n'
            'Y|BRK.B|Berkshire Hathaway Common Stock|N|N|N\n'
            'Y|TEST|Test stock|Q|N|Y\n'
            'Y|ABCW|Example Warrants|Q|N|N\n'
            'Y|ABCR|Example Acquisition Corp - Right|Q|N|N\n'
            'Y|ABCN|Example Inc. 5.10% Subordinated Notes due 2049|N|N|N\n'
            'Y|ABCB|Example Power, LLC First Mortgage Bonds, 5.50% Series due April 1, 2066|N|N|N\n'
            'Y|ABCT|Synthetic Fixed-Income Securities, Inc. STRATS Trust|N|N|N\n'
            'Y|AMX|America Movil American Depositary Shares (each representing the right to receive 20 shares)|N|N|N\n'
            'Y|BHV|BlackRock Virginia Municipal Bond Trust|A|N|N\n'
            'File Creation Time: 1120202621:33|||||\n'
        )
        by_symbol = {x['symbol']: x for x in directory['items']}
        self.assertEqual(set(by_symbol), {'VOO', 'UPRO', 'BRK.B', 'AMX', 'BHV'})
        self.assertTrue(by_symbol['UPRO']['review'])
        self.assertFalse(by_symbol['VOO']['review'])

    def test_scanner_sorts_scores_and_never_ranks_stale_or_pending(self):
        now = dt.datetime(2026,11,22,22,tzinfo=dt.timezone.utc).timestamp()
        fresh_end = dt.datetime(2026,11,20,21,tzinfo=dt.timezone.utc).timestamp()
        scores = {
            symbol: dict(price=12, bar_end=fresh_end, fetched_at=fetched, error=None,
                         plans={'medium': {'chan': {'score': score, 'entry': 12, 'fast': 10, 'slow': 11, 'eligible': score > 0}}})
            for symbol, score, fetched in [('A', 80, now-10), ('B', 0, now-10), ('C', 100, now-200000)]
        }
        directory = dict(items=[dict(symbol=s,name=s,asset='stock') for s in 'ABCD'])
        with patch.object(screening, 'directory', return_value=directory), \
             patch.object(screening, 'result_cache', return_value=scores), \
             patch.object(market.time, 'time', return_value=now):
            descending = screening.listing('stock','medium','chan')
            ascending = screening.listing('stock','medium','chan',desc=False)
            setups = screening.listing('stock','medium','chan',focus='setups')
        self.assertEqual([x['symbol'] for x in setups['items']], ['A'])
        self.assertEqual(setups['covered_total'], 4)
        self.assertEqual([x['symbol'] for x in descending['items']], list('ABCD'))
        self.assertEqual([x['symbol'] for x in ascending['items']], list('BACD'))
        self.assertEqual([x['score'] for x in ascending['items']], [0, 80, None, None])
        self.assertEqual(descending['coverage'], dict(ready=2,stale=1,pending=1,error=0,insufficient=0))

    def test_price_change_filters_stale_both_directions_and_restores_page(self):
        now = dt.datetime(2026,12,2,17,tzinfo=dt.timezone.utc).timestamp()
        end = screening.completed_bar_end('1d',False,now)
        previous = screening.completed_bar_end('1d',False,end-1)
        rows = {}
        for symbol,change,bar_end,prev in [('A',-3,end,previous),('B',4,end,previous),
                                            ('OLD',100,previous,previous-86400),('GAP',-99,end,previous-86400)]:
            rows[symbol] = dict(price=100,change=change,bar_end=bar_end,previous_end=prev,fetched_at=now,
                                plans={'medium':{'chan':dict(score=1,eligible=False,entry=2,fast=2,slow=2)}})
        catalog=dict(items=[dict(symbol=s,name=s,asset='stock') for s in rows])
        with patch.object(screening,'directory',return_value=catalog), patch.object(screening,'result_cache',return_value=rows), patch.object(market.time,'time',return_value=now):
            def read(**kwargs):
                return screening.listing('stock','medium','chan',sort='change',**kwargs)
            self.assertEqual([r['symbol'] for r in read()['items']],['B','A'])
            self.assertEqual([r['symbol'] for r in read(desc=False)['items']],['A','B'])
            self.assertEqual({r['symbol'] for r in read(history=True)['items']},{'GAP','OLD'})
            restored=read(size=1,locate='A',navigation=True)
            self.assertEqual(restored['page'],2)
            self.assertEqual([r['symbol'] for r in restored['navigation']],['B','A'])

    def test_completed_bar_on_half_day_and_crypto_weekend(self):
        at=lambda d,h,m: dt.datetime.fromisoformat(d).replace(hour=h,minute=m,tzinfo=market.NY).timestamp()
        self.assertEqual(screening.completed_bar_end('1h',False,at('2026-11-27',13,0)),at('2026-11-27',13,0))
        self.assertEqual(screening.completed_bar_end('1h',False,at('2026-11-27',12,59)),at('2026-11-27',12,30))
        self.assertEqual(screening.completed_bar_end('1d',False,at('2026-11-30',10,0)),at('2026-11-27',13,0))
        utc=dt.datetime(2026,11,29,12,tzinfo=dt.timezone.utc)
        self.assertEqual(screening.completed_bar_end('1d',True,utc.timestamp()),utc.replace(hour=0).timestamp())

    def test_relative_strength_uses_identical_session_endpoints(self):
        all_dates = [(dt.date(2026,1,1) + dt.timedelta(days=x)).isoformat() for x in range(26)]
        benchmark = dict(zip(all_dates, [100]*25+[103]))
        stock = dict(zip(all_dates, [200]*25+[220]))
        self.assertAlmostEqual(market_context.relative_strength(stock, benchmark), 7)
        self.assertIsNone(market_context.relative_strength({k:v for k,v in stock.items() if k!=all_dates[-1]}, benchmark))
        self.assertIsNone(market_context.relative_strength({k:v for k,v in stock.items() if k!=all_dates[5]}, benchmark))

    def test_pressure_requires_matching_day_and_fresh_series(self):
        points = [dict(time=i*86400,value=1000+i**2) for i in range(1,110)]
        other = points[:-2]
        a = dict(points=points,asof=points[-1]['time'],stale=False)
        b = dict(points=other,asof=other[-1]['time'],stale=False)
        self.assertEqual(onchain.pressure([a,b])['asof'],other[-1]['time'])
        self.assertIsNone(onchain.pressure([a, dict(b,stale=True)]))
        self.assertIsNone(onchain.pressure([a, dict(b,points=other[-10:])]))


if __name__ == '__main__':
    unittest.main()

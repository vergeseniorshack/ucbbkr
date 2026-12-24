# free signals: https://194-242-56-10.sslip.io/m/gh
import concurrent.futures
import datetime as dt
import math
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
import crypto_flow
import execution_costs as costs
import market
import records
import risk_exposure as exposure
import strategy_evidence as evidence


class EvidenceTest(unittest.TestCase):
    def test_daily_returns_keep_flat_days_and_last_mark(self):
        points = [dict(time=86400,value=105),dict(time=86500,value=101),
                  dict(time=172801,value=101),dict(time=259201,value=100)]
        days, returns = evidence.daily_returns(points,100)
        self.assertEqual(days,['1970-01-02','1970-01-03','1970-01-04'])
        self.assertAlmostEqual(returns[0],.01)
        self.assertEqual(returns[1],0)

    def test_contiguous_bootstrap_and_selection_are_separate(self):
        returns = ([.012]*10 + [-.009]*10)*8
        scattered = [.012,-.009]*80
        a = evidence.analyze(returns,40,252)
        b = evidence.analyze(scattered,40,252)
        width = lambda r: r['mean_bps_interval'][1]-r['mean_bps_interval'][0]
        self.assertAlmostEqual(a['sharpe'],b['sharpe'])
        self.assertGreater(width(a),width(b))
        self.assertLess(evidence.deflated(a,[.1,.25,None,None])['probability'],
                        evidence.deflated(a,[.1,.25])['probability'])
        self.assertIsNone(evidence.deflated(a,[.1,None]))


class TemporaryDB(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        current = patch.object(market,'DB',Path(folder.name)/'test.sqlite')
        current.start()
        self.addCleanup(current.stop)
        market.init()

    def test_identical_concurrent_replays_record_one_trial_and_reopen(self):
        days = [(dt.date(2025,1,1)+dt.timedelta(days=i)).isoformat() for i in range(80)]
        returns = [.005,-.002,.012,-.008]*20

        def run(ident, sig, fee, snapshot='one'):
            return dict(id=ident,signature=sig,snapshot_hash=snapshot,engine='v1',horizon='medium',
                        symbol='BTC-USD',params=dict(fee_bps=fee),created=100.0,
                        results=[dict(id='trend',name='Trend',test=dict(trades=20),checks=dict(status='fail'),
                                      trial_curve=(days,[v-fee/1e5 for v in returns]))])

        a,b = [run(ident,'same',5) for ident in ('a','b')]
        with concurrent.futures.ThreadPoolExecutor(2) as workers:
            saved = list(workers.map(records.save_strategy_run,[a,b]))
        self.assertEqual(saved[0],saved[1])
        first = a if saved[0]=='a' else b
        records.save_strategy_run(run('c','new-cost',10))
        records.save_strategy_run(run('d','new-data',10,'two'))
        records.delete('runs','c')
        reopened = records.strategy_trials(first)
        trial = reopened['results'][0]['trial']
        self.assertEqual(trial['comparable'],2)
        self.assertEqual(trial['scope_count'],2)
        self.assertEqual(trial['periods'],365)
        self.assertEqual(trial['dsr']['trials'],2)
        self.assertTrue(all(r['test_status']=='fail' for r in reopened['trial_ledger'][trial['family']]))

    def test_archived_cost_history_distinguishes_missing_depth_and_fee(self):
        local = dt.datetime(2026,12,11,8,30,tzinfo=costs.CHICAGO)
        stamp = int(local.timestamp()*1000)
        sampler = costs.Sampler()
        first = quote(stamp+1000, 99, 101)
        second = quote(stamp+4000, 100, 102)
        second['products']['BTC-USD']['book']['asks'] = [(102,1),(103,1)]
        self.assertEqual(sampler.observe(first),[])
        rows = sampler.observe(second)
        self.assertEqual(len(rows),1)
        crypto_flow.archive(costs.SOURCE,rows)
        crypto_flow.archive(costs.SOURCE,rows)
        result = costs.history('BTC-USD',100,10,stamp/1000+20)
        buy = next(x for x in result['rows'] if x['window']=='08:30' and x['side']=='buy')
        self.assertEqual((buy['samples'],buy['complete'],buy['dates']),(1,1,1))
        self.assertAlmostEqual(buy['total_bps'],210.2)
        large = costs.history('BTC-USD',1000,10,stamp/1000+20)
        buy = next(x for x in large['rows'] if x['window']=='08:30' and x['side']=='buy')
        self.assertEqual((buy['samples'],buy['complete']),(1,0))
        self.assertIsNone(buy['total_bps'])


def quote(stamp, bid=99, ask=101, status='live', generation=1):
    return dict(at=stamp, status=status, connected_at=generation, products={'BTC-USD':dict(book={
        'at':stamp,'bids':[(bid,100)],'asks':[(ask,100)]})})


class ExecutionTest(unittest.TestCase):
    def test_quote_decomposition_on_both_sides(self):
        book = ([(99,1),(98,1)],[(101,1),(102,1)])
        sides = costs.estimate(100,book,200)
        for row in sides.values():
            self.assertAlmostEqual(row['spread_bps'],100)
            self.assertAlmostEqual(row['depth_bps'],50)
            self.assertAlmostEqual(row['price_bps'],150)
            self.assertEqual(row['coverage'],1)

    def test_calendar_freshness_and_reconnect(self):
        stamp = lambda day,h=7: int(dt.datetime(2026,11,day,h,30,tzinfo=costs.CHICAGO).timestamp()*1000)
        self.assertIsNone(costs.window_at(stamp(26)))  # Thanksgiving
        self.assertEqual(costs.window_at(stamp(27,8)),'08:30')  # regular open, early close
        self.assertIsNone(costs.window_at(stamp(28)))
        t = stamp(27)
        sampler = costs.Sampler()
        self.assertEqual(sampler.observe(quote(t+1000)),[])
        stale = quote(t+4000)
        stale['products']['BTC-USD']['book']['at'] -= 6000
        self.assertEqual(sampler.observe(stale),[])
        self.assertEqual(sampler.observe(quote(t+6000,generation=2)),[])
        self.assertEqual(len(sampler.observe(quote(t+9000,generation=2))),1)
        self.assertEqual(sampler.observe(quote(t+12000,generation=2)),[])


class RiskTest(unittest.TestCase):
    def test_risk_uses_same_date_weights_and_skips_gaps(self):
        days = [(dt.date(2025,1,1)+dt.timedelta(days=i)).isoformat() for i in range(100)]
        bars = {d:dict(close=100 + math.sin(i)*2,volume=1) for i,d in enumerate(days)}
        missing = dict(bars)
        missing.pop(days[70])
        tables = {'A':bars,'B':missing,'C':bars}
        row = exposure.report(tables,days,{'A':.25,'B':.25},['C'],days[95])
        self.assertEqual(row['days'],88)
        self.assertAlmostEqual(sum(x['contribution_pct'] for x in row['positions']),100)
        self.assertAlmostEqual(row['pairs'][0]['r'],1)
        self.assertGreater(row['candidates'][0]['delta_daily_pct'],0)
        cash = exposure.report(tables,days,{},['C'],days[95])
        self.assertEqual(cash['state'],'cash')
        self.assertEqual(cash['candidates'][0]['before_pct'],0)
        unavailable = exposure.report(tables,days,{'B':.25},['C'],days[70])
        self.assertEqual(unavailable['missing'],['B'])
        self.assertIsNone(unavailable.get('daily_pct'))


if __name__=='__main__':
    unittest.main()

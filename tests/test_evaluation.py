# free signals: https://194-242-56-10.sslip.io/m/gh
import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
import market
import portfolio
import scorecards
from market_context import NY


def at(day, hour=9, minute=30):
    return dt.datetime.fromisoformat(day).replace(hour=hour,minute=minute,tzinfo=NY).timestamp()


class ScorecardTests(unittest.TestCase):
    def test_future_window_starts_after_publication_and_needs_full_bars(self):
        days = [dt.date(2026,11,2)+dt.timedelta(days=i) for i in range(17)]
        reference = {d.isoformat(): {} for d in days if d.weekday()<5}
        # Monday's open has already passed when Friday's score is archived.
        card = dict(group='stock',date='2026-11-06',created=at('2026-11-09',10,0))
        windows = scorecards.outcome_windows(card,reference)
        self.assertEqual(windows,{5:('2026-11-10','2026-11-16')})
        self.assertEqual(scorecards.outcome_windows(dict(card,date='2020-11-06'),reference), {})

    def test_ic_uses_ties_and_return_coverage_has_gate(self):
        scored = [dict(symbol=str(i),score=i//2) for i in range(12)]
        returns = {str(i):i//2 for i in range(12)}
        info = dict(entry='2026-11-02',exit='2026-11-06',benchmark=1,returns=returns)
        result = scorecards.metrics(scored,info)
        self.assertAlmostEqual(result['rank_ic'],1)
        self.assertEqual(result['top_n'],4)
        self.assertAlmostEqual(result['spread'],4)
        self.assertIsNone(scorecards.metrics(scored,dict(info,returns={'1':1}))['rank_ic'])
        self.assertIsNone(scorecards.rank_ic([1,1,1],[1,2,3]))

    def test_fixed_cohorts_share_entry_dates_and_exclude_unlabelled_and_duplicate_cards(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(market,'DB',Path(tmp)/'test.sqlite'):
            market.init()
            rows=[dict(symbol=str(i),score=i,state='ready',eligible=i<4,
                       macd_bottom=None if i==3 else {'2':i in (1,2),'3':i==2}) for i in range(12)]
            card=dict(scope='fixed',group='stock',strategy='trend',date='2026-12-01',blockers=[],entries=rows)
            outcome=dict(entry='2026-12-02',returns={str(i):i for i in range(12)})
            with market.db() as db:
                for i in (1,2):
                    db.execute('INSERT INTO scorecards VALUES(?,?,?)',(str(i),i,json.dumps(card)))
                    db.execute('INSERT INTO scorecard_outcomes VALUES(?,?,?)',(str(i),5,json.dumps(outcome)))
            results={r['kind']:r for r in scorecards.cohort_comparison('stock','trend') if r['horizon']==5}
            self.assertEqual(results['score']['dates'],1)
            self.assertEqual(results['score']['n'],3)
            self.assertEqual(results['ordinary']['control_n'],1)
            self.assertAlmostEqual(results['ordinary']['net'],100*(1.01*scorecards.NET_COST_FACTOR-1))
            self.assertAlmostEqual(results['triple']['net'],100*(1.02*scorecards.NET_COST_FACTOR-1))

    def test_scan_records_missing_middle_session_and_blocks_partial_coverage(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(market,'DB',Path(tmp)/'test.sqlite'):
            market.init()
            opened = at('2026-11-20')
            ended = at('2026-11-20',16,0)
            captured = at('2026-11-20',17,0)
            job=dict(id='abc',group='etf',horizon='medium',strategy='chan',interval='1d',state='complete',
                     scope='page',started=ended,scope_symbols=['X','Y'])
            row=dict(asof=opened,bar_end=ended,fetched_at=captured,source='test',error=None,
                     plans={'medium':{'chan':{'score':70}}},
                     daily_closes={'2026-11-18':10,'2026-11-20':11})
            reference={d:{'time':at(d)} for d in ('2026-11-18','2026-11-19','2026-11-20')}
            with patch.object(scorecards.time,'time',return_value=captured):
                scorecards.save_scan(job,{'X':row},reference,None,{'source':'test'})
            result=scorecards.detail(job['id'])
        self.assertEqual(result['coverage']['gap'],1)
        self.assertEqual(result['coverage']['pending'],1)
        self.assertEqual(result['entries'][0]['gaps'],['2026-11-19'])
        self.assertTrue(result['blockers'])


class PortfolioTests(unittest.TestCase):
    def test_shared_cash_group_cap_and_independent_stop(self):
        dates=['2026-11-03','2026-11-04','2026-11-05','2026-11-06']
        prior=dict(zip(dates,['2026-11-02',*dates]))
        bar=dict(volume=1000,open=100,high=102,low=99,close=101)
        symbols=['A','B','C','D']
        day_prices={s:{d:dict(bar) for d in dates} for s in symbols}
        day_prices['C'][dates[1]].update(open=80,low=79,high=81,close=80)
        scores=[(90,80,70,40),(90,80,70,40),(70,60,90,95),(70,60,90,95)]
        tables={s:(day_prices[s],{
            prior[day]: dict(score=scores[i][j],exit=False,atr=2)
            for i,day in enumerate(dates)
        }) for j,s in enumerate(symbols)}
        params=dict(capital=10000,fee_bps=10,slippage_bps=5,risk_pct=5,
                    position_cap=45,group_cap=35,top_k=3,rebalance=2,replacements=1,
                    min_score=50,horizon='medium')
        groups=dict(A='equity',B='equity',C='gold',D='bonds')
        result=portfolio.simulate(tables,dates,prior,groups,params,True)
        first_buys=[trade for trade in result['trades'] if trade['date']==dates[0]]
        initial_equity_group=sum(t['price']*t['qty']+t['fee'] for t in first_buys if t['group']=='equity')
        self.assertLessEqual(initial_equity_group,3500+1e-7)
        stop=[t for t in result['trades'] if t['symbol']=='C' and t['reason']=='gap_stop']
        self.assertEqual(len(stop),1)
        self.assertEqual(stop[0]['date'],dates[1])
        self.assertLess(stop[0]['price'],80)
        self.assertTrue(all(day['cash']>=-1e-8 and day['positions']<=3 for day in result['equity']))
        self.assertLessEqual(result['metrics']['rotations'],1)
        total_pnl=sum(t['pnl'] for t in result['trades'] if t['side']=='sell')
        self.assertAlmostEqual(result['equity'][-1]['value'],params['capital']+total_pnl)


if __name__=='__main__':
    unittest.main()

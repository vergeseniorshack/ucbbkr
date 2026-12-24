from datetime import datetime as DT
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'backend'),str(ROOT/'docs/experiments')]
import btc_open_replay
import execution_costs
import paper
import selection
import selection_weights


class FollowupTest(unittest.TestCase):
    def test_first_confirmed_bottom_has_fixed_stop_and_no_target(self):
        histogram=[None]*60+[-3,-4,-3,0,-1,-2,-1]
        closes=[100]*len(histogram)
        low=[99]*60+[98,97,98,99,97,95,96]
        bars=[dict(close=c,low=l,high=c+1,volume=1) for c,l in zip(closes,low)]
        template=[dict(enter=False,exit=False,atr=2) for _ in bars]
        with patch.object(paper,'signals',return_value=(template,{'macd':{'hist':histogram}})):
            flags,_=paper.paper_signals(bars,'macd_bottom_runner')
        self.assertTrue(flags[66]['enter'])
        self.assertEqual(sum(row['enter'] for row in flags),1)
        self.assertEqual(flags[66]['stop'],94)
        self.assertEqual(paper.entry_stop(dict(stop=flags[66]['stop'],atr=2),91),94)
        self.assertIsNone(paper.paper_reward('macd_bottom_runner'))

    def test_five_minute_execution_prioritizes_open_then_intrabar_stop(self):
        anchor=3600
        first=anchor+900
        bounds={anchor-i*900:(100,100,98,99,1) for i in range(1,5)}
        five={first+i*300:(100.1,100.2,100.05,100.1,1) for i in range(9)}
        # First five-minute candle touches both intrabar. A later target gap is known at the open.
        five[first]=(100.1,100.4,99.9,100.2,1)
        from types import SimpleNamespace
        with patch.object(btc_open_replay.sessions,'evaluate',return_value=SimpleNamespace(direction=1,delay=0)):
            self.assertEqual(btc_open_replay.trade_at(anchor,five,bounds)['reason'],'stop')
            five[first]=(100.1,100.2,100.05,100.1,1)
            five[first+300]=(100.6,100.6,99.9,100.1,1)
            trade=btc_open_replay.trade_at(anchor,five,bounds)
            self.assertEqual(trade['reason'],'gap_target')
            self.assertAlmostEqual(trade['exit'],100.1*1.0025)
        costed=btc_open_replay.score([('2026-12-11',trade)],1,10,10)
        self.assertAlmostEqual(costed['net_bps'],25-10-10*1.0025)

    def test_frozen_selection_controls_are_distinct(self):
        self.assertEqual(len(set(selection_weights.MODELS)),9)
        rows=[]
        for i in range(12):
            factors={key:{'score':100-i if key=='value' else i} for key in selection.METRICS}
            rows.append(dict(symbol=str(i),factors=factors,scores={key:i for key in selection.MODELS}))
        with patch.object(selection,'score_rows',return_value=rows):
            cohorts=selection_weights.cohort(rows)
        self.assertEqual(cohorts['factor_value'],['0','1','2'])
        self.assertEqual(cohorts['model_value'],['11','10','9'])

    def test_scheduled_quote_slots_exclude_weekends_and_wait_for_completion(self):
        def ts(day,hour,minute=0):
            return int(DT(2026,12,day,hour,minute,tzinfo=execution_costs.CHICAGO).timestamp())
        self.assertEqual(execution_costs.scheduled(ts(11,7,30),ts(11,7,30)+14),{'07:30':0,'08:30':0})
        self.assertEqual(execution_costs.scheduled(ts(11,7,30),ts(11,7,30)+16),{'07:30':1,'08:30':0})
        self.assertEqual(execution_costs.scheduled(ts(11,7,30),ts(14,7,30)),{'07:30':12,'08:30':12})


if __name__=='__main__':
    unittest.main()

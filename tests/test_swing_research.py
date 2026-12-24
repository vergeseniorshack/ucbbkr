# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))

import portfolio
import strategy
import swing_research as research
from test_strategy import bars


class SwingResearchTests(unittest.TestCase):
    def test_entry_observations_use_no_future_bars(self):
        history = bars(240)
        ref = [(0.0,0.0,True)]*len(history)
        sector = [True]*len(history)
        whole = list(research.observations(history,ref,sector))
        for length in (80,121,210):
            self.assertEqual(whole[:length],list(research.observations(history[:length],ref,sector)))
        self.assertTrue(any(row and row[3]['breakout'] for row in whole))

    def test_setup_nine_emits_once_and_equal_close_resets(self):
        closes = [100-i for i in range(16)]
        self.assertEqual([i for i,(down,_) in enumerate(research.setup_nines(closes)) if down],[12])
        self.assertEqual([i for i,(_,up) in enumerate(research.setup_nines(closes[::-1])) if up],[12])
        closes[8] = closes[4]
        self.assertFalse(any(down for down,_ in research.setup_nines(closes)))

    def test_higher_bottom_waits_for_confirmation_and_invalidates_on_new_low(self):
        history = [dict(time=i,open=p+.5,close=p+.5,low=p,high=p+1,volume=100)
                   for i,p in enumerate([8,7,6,8,12,9,10,9.5,8.9])]
        self.assertEqual(list(research.confirmed_higher_bottoms(history,strategy.features(history,'medium'))),
                         [False]*6+[True,True,False])

    def test_combination_is_nested_and_respects_market_filter(self):
        history = [dict(time=i,open=p,high=p+.3,low=p-.3,close=p,volume=100)
                   for i,p in enumerate(100+i*.28 for i in range(90))]
        history[79].update(close=121,low=119.8)
        history[80].update(close=123.5,high=123.8)
        bullish = [(0.0,0.0,True)]*len(history)
        bearish = [(0.0,0.0,False)]*len(history)
        sector = [None]*len(history)
        up = [row[3] for row in research.observations(history,bullish,sector) if row]
        down = [row[3] for row in research.observations(history,bearish,sector) if row]
        self.assertTrue(any(row['confirmed_pullback'] for row in up))
        for open_market,closed_market in zip(up,down):
            self.assertEqual(open_market['confirmed_pullback'],open_market['relative_pullback'])
            self.assertEqual(open_market['confirmed_pullback'],open_market['closer_target'])
            self.assertFalse(closed_market['confirmed_pullback'])
            self.assertFalse(closed_market['dual_entry'])
            self.assertEqual(open_market['pullback'],closed_market['pullback'])

    def test_closer_target_changes_exit_but_not_entry(self):
        dates = ['d0','d1','d2']
        previous = dict(zip(dates[1:],dates))
        daily = {d:dict(volume=1000,open=100,high=104,low=99,close=100) for d in dates}
        tables = {'A':(daily,{d:dict(score=1,enter=d=='d0',exit=False,atr=1) for d in dates})}
        params = dict(research.PARAMS,fee_bps=0,slippage_bps=0)
        common_args = (tables,dates[1:],previous,{'A':'sector'})
        default = portfolio.simulate(*common_args,params,False)['trades']
        closer = portfolio.simulate(*common_args,dict(params,reward_risk=1.5),False)['trades']
        self.assertEqual(default[0],closer[0])
        self.assertEqual(default[-1]['reason'],'end')
        self.assertEqual(closer[-1]['reason'],'take_profit')

    def test_reclaim_requires_separated_touches(self):
        history = [{'low':98,'close':103}]*12
        self.assertIsNone(research.reclaim_level([(4,100),(7,100.2)],11,history,.5))
        self.assertIsNone(research.reclaim_level([(2,101),(7,100.2)],11,history,.5))
        self.assertEqual(research.reclaim_level([(2,100),(7,100.2)],11,history,.5),100.2)

    def test_signal_replay_keeps_positions_and_skips_gap_through_stop(self):
        dates = ['d0','d1','d2','d3','d4']
        previous = dict(zip(dates[1:],dates))
        daily = {d:dict(volume=1000,open=100,high=101,low=99,close=100) for d in dates}
        tables = {
            'A': (daily,{d:dict(score=1,enter=d=='d0',exit=False,atr=2,stop=95) for d in dates}),
            'B': (daily,{d:dict(score=2,enter=d=='d1',exit=False,atr=2,stop=102) for d in dates}),
            'C': (daily,{d:dict(score=3,enter=False,exit=False,atr=2) for d in dates}),
        }
        result = portfolio.simulate(tables,dates[1:],previous,dict.fromkeys(tables,'sector'),research.PARAMS,False)
        self.assertEqual([(t['symbol'],t['date'],t['reason']) for t in result['trades']],
                         [('A','d1','signal'),('A','d4','end')])
        self.assertGreater(result['trades'][-1]['initial_risk'],0)
        self.assertLess(research.metrics(result)['expectancy_r'],0)
        self.assertLess(research.fixed_trades_stress(result['trades'],research.PARAMS),
                        result['metrics']['return_pct'])


if __name__=='__main__':
    unittest.main()

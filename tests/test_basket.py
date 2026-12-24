# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
import math
from pathlib import Path
import random
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
import basket
import strategy as s

PARAMS=dict(capital=10000,fee_bps=10,slippage_bps=5,risk_pct=1,max_position_pct=25)

def daily(seed,n=420,start=1_600_000_000):
 r=random.Random(seed);out=[];last=100
 for i in range(n):
  op=last;cl=max(20,op*(1+math.sin(i/(7+seed))*.012+r.uniform(-.015,.015)))
  out.append({'time':start+i*86400,'open':op,'high':max(op,cl)*1.01,'low':min(op,cl)*.99,'close':cl,'volume':1e6});last=cl
 return out

class BasketTests(unittest.TestCase):
 def test_combine_holds_last_value_between_points(self):
  a=[{'time':1,'value':110},{'time':3,'value':120}];b=[{'time':2,'value':90}]
  self.assertEqual(basket.combine([a,b],100),[{'time':1,'value':210},{'time':2,'value':200},{'time':3,'value':210}])
 def test_pooled_trades_and_capital_reconcile(self):
  histories={f'S{k}':daily(k) for k in range(4)}
  result=basket.evaluate(histories,'medium',PARAMS)
  for r in result['results']:
   full=r['full'];m=full['metrics']
   self.assertEqual(m['trades'],sum(row['full_trades'] for row in r['symbols']))
   self.assertEqual(len(full['trades']),m['trades'])
   # Independent equal sleeves: pooled final equity equals total capital plus all realized P&L.
   self.assertAlmostEqual(full['equity'][-1]['value'],4*10000+sum(t['pnl'] for t in full['trades']),places=6)
   judged={c['id'] for c in r['checks']['items'] if c['status']!='info'}
   self.assertEqual(judged,{'sample','expectancy','stress','stability','risk_adjusted','one_trade','breadth','leave_best_out'})
   self.assertEqual(r['checks']['total'],len(judged))  # the beta / alpha line is shown but never judged
   self.assertTrue(all('symbol' in t for t in full['trades']))
 def test_common_split_keeps_holdout_after_cut(self):
  histories={f'S{k}':daily(k) for k in range(3)}
  result=basket.evaluate(histories,'medium',PARAMS)
  cut=result['start']+.7*(result['end']-result['start'])
  for r in result['results']:
   self.assertTrue(math.isfinite(r['test']['return_pct']))
   self.assertEqual(r['test']['trades'],sum(row['test_trades'] for row in r['symbols']))
  self.assertGreaterEqual(result['split_time'],cut)
 def test_short_history_is_excluded_not_shrinking_window(self):
  histories={f'S{k}':daily(k) for k in range(3)}
  histories['NEW']=daily(9,n=200,start=1_600_000_000+220*86400)
  result=basket.evaluate(histories,'medium',PARAMS)
  self.assertIn('NEW',result['excluded']);self.assertNotIn('NEW',result['symbols'])
  self.assertEqual(result['coverage'],{'used':3,'requested':4})
 def test_sparse_holdout_is_excluded_from_all_rules_and_coverage(self):
  histories={f'S{k}':daily(k,n=211) for k in range(4)}
  histories['S3']=histories['S3'][:110]+histories['S3'][-1:]
  result=basket.evaluate(histories,'medium',PARAMS)
  self.assertEqual(result['coverage'],{'used':3,'requested':4})
  self.assertIn('S3',result['excluded'])
  for row in result['results']:
   self.assertEqual(set(result['symbols']),{x['symbol'] for x in row['symbols']})
 def test_too_few_symbols_rejected(self):
  with self.assertRaises(ValueError):basket.evaluate({'A':daily(1),'B':daily(2)},'medium',PARAMS)
 def test_resolve_custom_validation(self):
  label,symbols=basket.resolve({'basket':'custom','symbols':'spy, qqq，iwm spy'})
  self.assertEqual(symbols,['SPY','QQQ','IWM']);self.assertIn('自定义',label)
  for bad in ['SPY,QQQ','SPY,QQQ,BTC-USD','SPY,QQQ,../X']:
   with self.assertRaises(ValueError):basket.resolve({'basket':'custom','symbols':bad})
  with self.assertRaises(ValueError):basket.resolve({'basket':'nope'})
 def test_leave_best_out_flags_concentration(self):
  rows=[{'symbol':'A','test_pnl':500,'test_trades':5},{'symbol':'B','test_pnl':-200,'test_trades':5},{'symbol':'C','test_pnl':-100,'test_trades':5}]
  checks={c['id']:c for c in basket.basket_checks(rows)}
  self.assertEqual(checks['leave_best_out']['status'],'warn');self.assertEqual(checks['breadth']['status'],'warn')
  rows[1]['test_pnl']=300
  checks={c['id']:c for c in basket.basket_checks(rows)}
  self.assertEqual(checks['leave_best_out']['status'],'pass');self.assertEqual(checks['breadth']['status'],'pass')

if __name__=='__main__':unittest.main()

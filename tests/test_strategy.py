# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
import math
from pathlib import Path
import random
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
import strategy as s
import market

def bars(n=260):
 out=[];r=random.Random(17);last=100
 for i in range(n):
  op=last;cl=max(20,op+math.sin(i/9)*1.3+r.uniform(-.8,.8));out.append({'time':1700000000+i*3600,'open':op,'high':max(op,cl)+1,'low':min(op,cl)-1,'close':cl,'volume':10000});last=cl
 return out

def scripted(n,at=36):return ([{'enter':i==at,'exit':False,'atr':1} for i in range(n)],{})

class StrategyTests(unittest.TestCase):
 def test_prefix_causality_all_strategies(self):
  b=bars()
  for h in s.HORIZONS:
   for st in s.STRATEGIES:
    whole,_=s.signals(b,h,st['id'])
    for cut in (75,120,200):
     prefix,_=s.signals(b[:cut],h,st['id']);self.assertEqual(whole[:cut],prefix)
 def test_fractal_uses_right_bar_confirmation(self):
  b=[{'time':i,'open':x,'close':x,'high':x+1,'low':x-1,'volume':1} for i,x in enumerate([5,3,6,7])];f=s.features(b,'short')
  self.assertEqual(f['pivots'][0]['pivot_time'],1);self.assertEqual(f['pivots'][0]['time'],2)
 def test_next_open_not_signal_close(self):
  b=bars(60);b[37].update(open=111,high=112,low=110,close=111)
  with patch.object(s,'signals',return_value=scripted(len(b))):r=s.backtest(b,'short',fee_bps=0,slippage_bps=0)
  self.assertEqual(r['trades'][0]['entry_time'],b[37]['time']);self.assertEqual(r['trades'][0]['entry'],111)
 def test_same_bar_both_levels_stop_first(self):
  b=bars(60);b[37].update(open=100,high=110,low=90,close=100)
  with patch.object(s,'signals',return_value=scripted(len(b))):r=s.backtest(b,'short',fee_bps=0,slippage_bps=0)
  self.assertEqual(r['trades'][0]['reason'],'stop_loss');self.assertAlmostEqual(r['trades'][0]['exit'],98.2)
 def test_gap_stop_fills_open_not_stop(self):
  b=bars(60);b[37].update(open=100,high=100.5,low=99.5,close=100);b[38].update(open=80,high=81,low=79,close=80)
  with patch.object(s,'signals',return_value=scripted(len(b))):r=s.backtest(b,'short',fee_bps=0,slippage_bps=0)
  self.assertEqual(r['trades'][0]['reason'],'gap_stop');self.assertEqual(r['trades'][0]['exit'],80)
 def test_entry_stop_already_through_market_uses_raw_open(self):
  b=bars(60);b[37].update(open=100,high=100,low=100,close=100)
  sig,_=scripted(len(b));sig[36]['atr']=.10
  r=s.backtest(b,'short',fee_bps=0,slippage_bps=200,sig=sig)
  self.assertEqual((r['trades'][0]['entry'],r['trades'][0]['exit'],r['trades'][0]['reason']),(102,98,'gap_stop'))
  self.assertAlmostEqual(r['trades'][0]['r'],-1)
 def test_explicit_empty_training_window_does_not_use_future_bars(self):
  with self.assertRaises(ValueError):s.backtest(bars(200),'short',end_index=0)
 def test_compare_keeps_preceding_warmup_out_of_measured_window(self):
  b=bars(210);start=150
  result=s.compare(b,'long',start_index=start+1)
  self.assertEqual(result['split_time'],b[start+1+int((len(b)-start-1)*.7)]['time'])
  for r in result['results']:
   self.assertEqual((r['full']['start'],r['full']['bars']),(b[start+1]['time'],59))
   self.assertEqual(r['full']['benchmark'][0]['time'],b[start+1]['time'])
 def test_trailing_stop_ratchets_from_completed_bars(self):
  b=bars(60)
  b[37].update(open=100,high=101,low=99.5,close=100.5)
  # Bar 38 makes the new high and dips below its own new trail level (106-3=103) intrabar:
  # that level is only known at the close, so the exit must wait for bar 39.
  b[38].update(open=101,high=106,low=100.5,close=105)
  b[39].update(open=105,high=105.5,low=102.5,close=103)
  run=lambda **k:s.backtest(b,'short','trend_runner',fee_bps=0,slippage_bps=0,sig=scripted(len(b))[0],**k)
  t=run(trail_atr=3)['trades'][0]
  self.assertEqual((t['reason'],t['exit'],t['exit_time']),('trailing_stop',103,b[39]['time']))
  self.assertAlmostEqual(t['r'],3/1.8)
  self.assertEqual(run(trail_atr=None)['trades'],run()['trades'])
  self.assertNotEqual(run()['trades'][0]['reason'],'trailing_stop')
  b[39].update(open=101,high=101.5,low=100,close=101)
  t=run(trail_atr=3)['trades'][0]
  self.assertEqual((t['reason'],t['exit']),('gap_stop',101))
  with self.assertRaises(ValueError):run(trail_atr=0)
 def test_no_trade_same_confirmation_bar(self):
  b=bars(60)
  with patch.object(s,'signals',return_value=scripted(len(b),len(b)-1)):r=s.backtest(b,'short')
  self.assertEqual(r['metrics']['trades'],0);self.assertEqual(r['metrics']['return_pct'],0);self.assertIsNone(r['metrics']['win_rate'])
 def test_costs_and_capital_reconcile(self):
  r=s.backtest(bars(200),'short','breakout',fee_bps=35,slippage_bps=17);self.assertTrue(r['trades'])
  self.assertAlmostEqual(r['equity'][-1]['value'],10000+sum(x['pnl'] for x in r['trades']),places=7)
  for t in r['trades']:self.assertAlmostEqual(t['pnl'],t['qty']*(t['exit']*(1-.0035)-t['entry']*(1+.0035)),places=7)
 def test_position_cap_includes_entry_fee(self):
  b=bars(60);b[37].update(open=100,high=110,low=90,close=100)
  with patch.object(s,'signals',return_value=scripted(len(b))):r=s.backtest(b,'short',max_position_pct=10,fee_bps=25,slippage_bps=5)
  t=r['trades'][0];self.assertLessEqual(t['entry']*t['qty']*1.0025,1000.000001)
 def test_invalid_bars_rejected(self):
  for kind in ('nan','time','ohlc','negative'):
   b=bars(60)
   if kind=='nan':b[20]['close']=float('nan')
   elif kind=='time':b[20]['time']=b[19]['time']
   elif kind=='ohlc':b[20]['low']=b[20]['high']+1
   else:b[20]['volume']=-1
   with self.assertRaises(ValueError):s.backtest(b,'short')
 def test_invalid_params_rejected(self):
  for p in [{'capital':-1},{'fee_bps':float('nan')},{'risk_pct':10},{'max_position_pct':150},{'slippage_bps':-1}]:
   with self.assertRaises(ValueError):s.backtest(bars(),'short',**p)
 def test_holdout_and_folds(self):
  result=s.compare(bars(),'short')
  for r in result['results']:self.assertEqual(len(r['folds']),3);self.assertTrue(math.isfinite(r['test']['return_pct']))
  self.assertTrue(all(r['full']['start']<result['split_time']<r['full']['end'] for r in result['results']))
 def test_deterministic_replay(self):self.assertEqual(s.compare(bars(),'short'),s.compare(bars(),'short'))
 def test_insufficient_history(self):
  with self.assertRaises(ValueError):s.compare(bars(60),'long')
 def test_random_ohlc_never_negative_equity(self):
  for st in s.STRATEGIES:self.assertTrue(all(x['value']>=0 for x in s.backtest(bars(1000),'short',st['id'])['equity']))
 def test_skip_entry_when_exit_confirms_same_bar(self):
  b=bars(60);sig=[{'enter':i==36,'exit':i==36,'atr':1} for i in range(len(b))]
  with patch.object(s,'signals',return_value=(sig,{})):r=s.backtest(b,'short')
  self.assertEqual(r['metrics']['trades'],0)
 def test_r_multiple_matches_initial_risk(self):
  b=bars(60);b[37].update(open=100,high=110,low=90,close=100)
  with patch.object(s,'signals',return_value=scripted(len(b))):r=s.backtest(b,'short',fee_bps=0,slippage_bps=0)
  t=r['trades'][0];self.assertAlmostEqual(t['r'],-1,places=7);self.assertAlmostEqual(r['metrics']['avg_r'],-1,places=7)
  self.assertEqual(r['metrics']['max_consecutive_losses'],1)
 def test_curve_stats_annualize_by_calendar_time(self):
  curve=[{'time':0,'value':100},{'time':s.YEAR/2,'value':150},{'time':s.YEAR,'value':200}]
  m=s.curve_stats(curve,100);self.assertAlmostEqual(m['cagr_pct'],100);self.assertEqual(m['drawdown_pct'],0)
  short=s.curve_stats([{'time':0,'value':100},{'time':86400,'value':101},{'time':172800,'value':102}],100)
  self.assertIsNone(short['cagr_pct'])
 def test_compare_reports_stress_and_checks(self):
  result=s.compare(bars(),'short')
  self.assertEqual(result['engine'],s.BACKTEST_VERSION)
  for r in result['results']:
   self.assertIn(r['checks']['status'],('pass','warn','fail'))
   ids={c['id'] for c in r['checks']['items'] if c['status']!='info'}
   self.assertEqual(ids,{'sample','expectancy','stress','stability','risk_adjusted','one_trade'})
   self.assertLessEqual({c['id'] for c in r['checks']['items'] if c['status']=='info'},{'alpha','cost'})
   self.assertEqual([x['multiple'] for x in r['costs']['steps']],list(s.COST_STEPS))
   self.assertEqual(r['costs']['steps'][2]['avg_r'],r['stress']['avg_r'])
   self.assertTrue(math.isfinite(r['stress']['return_pct']))
   if r['test']['trades']<10:self.assertEqual(r['checks']['status'],'fail')
 def test_stress_check_requires_r_margin(self):
  base={'trades':40,'expectancy':5.0,'avg_r':.2,'avg_r_without_best':.1,'return_pct':1.0}
  folds=[{'trades':10,'return_pct':.5}]*3
  full={'return_pct':2.0,'max_drawdown_pct':1.0,'benchmark_return_pct':1.0,'benchmark_max_drawdown_pct':5.0}
  def verdict(r,ret=.5,n=40):
   c=s.health_checks(base,{'trades':n,'return_pct':ret,'avg_r':r},folds,full)
   return {i['id']:i['status'] for i in c['items']}['stress'],c['status']
  self.assertEqual(verdict(s.STRESS_MIN_R),('pass','pass'))
  self.assertEqual(verdict(.012),('warn','warn'))
  self.assertEqual(verdict(-.01),('fail','fail'))
  self.assertEqual(verdict(.2,ret=-.1),('fail','fail'))
  self.assertEqual(verdict(None,n=0),('fail','fail'))
 def test_runner_variant_shares_signals_but_has_no_target(self):
  b=bars()
  self.assertEqual(s.signals(b,'short','trend_runner'),s.signals(b,'short','trend'))
  self.assertIsNone(s.plan(b,'short','trend_runner')['target']);self.assertIsNone(s.plan(b,'short','trend_runner')['reward_risk'])
  self.assertIsNotNone(s.plan(b,'short','trend')['target'])
  self.assertNotIn('trend_runner',{x['id'] for x in s.RANKING_STRATEGIES});self.assertEqual(s.RULES['trend_runner'],'trend')
 def test_aligned_variant_keeps_only_stage_2a_2b_entries(self):
  import indicators
  b=bars(900)
  base,_=s.signals(b,'medium','trend');aligned,_=s.signals(b,'medium','trend_aligned')
  stages=indicators.stage(b)['stage']
  want=[x['enter'] and stages[i] in ('2A','2B') for i,x in enumerate(base)]
  self.assertEqual([x['enter'] for x in aligned],want)
  self.assertTrue(any(want));self.assertLess(sum(want),sum(x['enter'] for x in base))
  self.assertEqual([x['exit'] for x in aligned],[x['exit'] for x in base])
  self.assertIsNone(s.plan(b,'medium','trend_aligned')['target'])
  self.assertNotIn('trend_aligned',{x['id'] for x in s.RANKING_STRATEGIES})
 def test_runner_holds_through_fixed_target(self):
  b=bars(60)
  for k in range(37,60):b[k].update(open=100+3*(k-37),high=101+3*(k-37),low=99.5+3*(k-37),close=100.5+3*(k-37))
  with patch.object(s,'signals',return_value=scripted(len(b))):
   fixed=s.backtest(b,'short','trend',fee_bps=0,slippage_bps=0)['trades'][0]
   runner=s.backtest(b,'short','trend_runner',fee_bps=0,slippage_bps=0)['trades'][0]
  self.assertEqual(fixed['reason'],'take_profit');self.assertNotEqual(runner['reason'],'take_profit')
  self.assertGreater(runner['pnl'],fixed['pnl'])
 def test_wilson_interval_and_small_sample(self):
  r=s.backtest(bars(),'short','breakout');w=r['metrics']['win_interval'];self.assertTrue(0<=w[0]<=w[1]<=100);self.assertIn('样本不足',r['status'])

class AdapterTests(unittest.TestCase):
 def setUp(self):self.temp=tempfile.TemporaryDirectory();self.original=market.DB;market.DB=Path(self.temp.name)/'test.sqlite';market.init()
 def tearDown(self):market.DB=self.original;self.temp.cleanup()
 def test_cache_persists_without_refetch(self):
  v,_,_=market.cached('a',100,lambda:{'price':1});v2,_,_=market.cached('a',100,lambda:1/0);self.assertEqual(v,v2)
 def test_failed_refresh_returns_flagged_cache(self):
  market.cached('a',1,lambda:{'price':1});v,_,err=market.cached('a',-1,lambda:1/0);self.assertEqual(v['price'],1);self.assertTrue(err)
 def test_no_cache_failure_not_synthetic_data(self):
  with self.assertRaises(ValueError):market.cached('a',100,lambda:1/0)
 def test_symbol_validation(self):
  with self.assertRaises(ValueError):market.history('../../secret','1d')
 def test_unfinished_crypto_bar_end(self):self.assertEqual(market.bar_end(100,'1h',True),3700)
 def test_coinbase_nanoseconds(self):
  x={'price':'100','bid':'99','ask':'101','time':'2026-11-20T22:44:19.140091625Z'}
  v=market.parse_ticker(x);self.assertEqual(v['price'],100);self.assertAlmostEqual(v['time']%1,.140091,places=5)
 def test_ticker_rejects_crossed_or_nonfinite(self):
  for bid,ask in [('102','101'),('NaN','101')]:
   with self.assertRaises(ValueError):market.parse_ticker({'price':'100','bid':bid,'ask':ask,'time':'2026-11-20T22:44:19Z'})
 def test_ticker_requires_timezone(self):
  with self.assertRaises(ValueError):market.parse_ticker({'price':'100','bid':'99','ask':'101','time':'2026-11-20T22:44:19'})
 def test_stock_end_dst(self):
  import datetime as dt
  t=dt.datetime(2026,11,20,14,30,tzinfo=dt.timezone.utc).timestamp();self.assertEqual(market.bar_end(t,'1d',False),dt.datetime(2026,11,20,21,tzinfo=dt.timezone.utc).timestamp())
class MacdZeroTests(unittest.TestCase):
 def series(self):
  closes=[100-0.4*i for i in range(120)]+[52+0.5*i for i in range(60)]+[82-0.6*i for i in range(60)]
  return [{'time':1600000000+86400*i,'open':c,'high':c*1.01,'low':c*0.99,'close':c,'volume':1000} for i,c in enumerate(closes)]
 def test_enters_only_on_crosses_below_zero_and_exits_on_death_cross(self):
  b=self.series();sig,f=s.signals(b,'medium','macd_zero');m=f['macd']
  enters=[i for i,x in enumerate(sig) if x['enter']];exits=[i for i,x in enumerate(sig) if x['exit']]
  self.assertTrue(enters and exits)
  for i in enters:self.assertTrue(m['macd'][i]<0 and m['macd'][i]>m['signal'][i] and m['macd'][i-1]<=m['signal'][i-1])
  for i in exits:self.assertTrue(m['macd'][i]<m['signal'][i] and m['macd'][i-1]>=m['signal'][i-1])
 def test_rule_has_no_fixed_target_and_ranks_on_its_own(self):
  self.assertIsNone(s.reward_for('macd_zero','medium'))
  self.assertIn('macd_zero',{x['id'] for x in s.RANKING_STRATEGIES})
  self.assertIsNone(s.plan(self.series(),'medium','macd_zero')['target'])
  self.assertIn('MACD 死叉',s.plan(self.series(),'medium','macd_zero')['exit_label'])
 def test_score_reads_momentum_turn_not_trend(self):
  b=self.series();sig,f=s.signals(b,'medium','macd_zero');i=next(k for k,x in enumerate(sig) if x['enter'])
  labels=[x['label'] for x in s.score_factors(b,f,sig,'medium',i)]
  self.assertEqual(labels,['MACD 位于零轴下方','MACD 高于信号线','MACD 柱较前一根增强','入场条件确认'])
  self.assertEqual(sum(x['points'] for x in s.score_factors(b,f,sig,'medium',i) if x['label']=='入场条件确认'),30)

class RelativeStatsTests(unittest.TestCase):
 def curve(self,values,step=86400):return [{'time':1600000000+step*i,'value':v} for i,v in enumerate(values)]
 def test_half_exposure_has_half_beta_and_no_alpha(self):
  r=random.Random(3);bench=[10000.0]
  for _ in range(400):bench.append(bench[-1]*(1+r.gauss(0,.01)))
  half=[10000.0]
  for a,b in zip(bench,bench[1:]):half.append(half[-1]*(1+.5*(b/a-1)))
  st=s.relative_stats(self.curve(half[1:]),self.curve(bench[1:]),10000)
  self.assertAlmostEqual(st['beta'],.5,places=6);self.assertAlmostEqual(st['alpha_pct'],0,places=6);self.assertAlmostEqual(st['benchmark_correlation'],1,places=6)
 def test_steady_drift_over_market_is_alpha(self):
  r=random.Random(4);bench=[10000.0];strat=[10000.0]
  for _ in range(400):
   x=r.gauss(0,.01);bench.append(bench[-1]*(1+x));strat.append(strat[-1]*(1+.3*x+.0004+r.gauss(0,.002)))
  st=s.relative_stats(self.curve(strat[1:]),self.curve(bench[1:]),10000)
  self.assertGreater(st['alpha_pct'],5);self.assertGreater(st['information_ratio'],1);self.assertAlmostEqual(st['beta'],.3,delta=.05)
 def test_short_span_is_not_annualized(self):
  st=s.relative_stats(self.curve([10000+i for i in range(60)]),self.curve([10000+2*i for i in range(60)]),10000)
  self.assertIsNone(st['information_ratio'])
 def test_alpha_line_never_changes_the_verdict(self):
  b=[dict(x,time=1600000000+86400*i) for i,x in enumerate(bars(700))];res=s.compare(b,'medium')
  self.assertTrue(any(c['id']=='alpha' for row in res['results'] for c in row['checks']['items']))
  for row in res['results']:
   items=row['checks']['items'];judged=[c for c in items if c['status']!='info']
   self.assertEqual(row['checks']['total'],len(judged))
   self.assertTrue(all(c['id'] in ('alpha','cost') for c in items if c['status']=='info'))

class ConfidenceAndCostTests(unittest.TestCase):
 def test_mean_interval_matches_student_t(self):
  lo,hi=s.mean_interval([1.0,2.0,3.0,4.0])  # mean 2.5, sd 1.291, t(3) 3.182
  self.assertAlmostEqual((lo+hi)/2,2.5);self.assertAlmostEqual(hi-2.5,3.182*1.2909944/2,places=4)
  self.assertIsNone(s.mean_interval([1.0]))
  wide=s.mean_interval([-1.0,3.0]*5);narrow=s.mean_interval([-1.0,3.0]*50)
  self.assertGreater(wide[1]-wide[0],narrow[1]-narrow[0])
 def sweep(self,rs,fee=10,slip=5):
  return s.cost_sweep({k:{'avg_r':r,'return_pct':0,'trades':5} for k,r in zip(s.COST_STEPS,rs)},{'fee_bps':fee,'slippage_bps':slip})
 def test_break_even_interpolates_between_bracketing_steps(self):
  c=self.sweep([.6,.3,.0,-.3,-.6])  # 0, 15, 30, 45, 60 bps per side
  self.assertEqual((c['state'],c['current_bps']),('crossed',15));self.assertAlmostEqual(c['break_even_bps'],30)
  c=self.sweep([.5,.2,-.1,-.4,-.7]);self.assertAlmostEqual(c['break_even_bps'],15+15*.2/.3)
 def test_break_even_edge_states(self):
  self.assertEqual(self.sweep([.9,.8,.7,.6,.5])['state'],'above')
  self.assertEqual(self.sweep([-.1,-.2,-.3,-.4,-.5])['state'],'none')
  self.assertEqual(self.sweep([None]*5)['state'],'na')
  self.assertEqual(self.sweep([.5]*5,fee=0,slip=0)['state'],'na')
 def test_cost_line_is_info_and_reports_break_even(self):
  base={'trades':40,'expectancy':5.0,'avg_r':.2,'avg_r_interval':[-.1,.5],'return_pct':1.0}
  folds=[{'trades':10,'return_pct':.5}]*3
  full={'return_pct':2.0,'max_drawdown_pct':1.0,'benchmark_return_pct':1.0,'benchmark_max_drawdown_pct':5.0}
  with_cost=s.health_checks(base,base,folds,full,costs=self.sweep([.6,.3,.0,-.3,-.6]))
  without=s.health_checks(base,base,folds,full)
  cost=next(c for c in with_cost['items'] if c['id']=='cost')
  self.assertEqual(cost['status'],'info');self.assertIn('30 bps',cost['detail'])
  self.assertEqual((with_cost['status'],with_cost['passed'],with_cost['total']),(without['status'],without['passed'],without['total']))
  self.assertIn('95% 区间 -0.10 ~ +0.50 R',next(c for c in with_cost['items'] if c['id']=='expectancy')['detail'])
 def test_an_unproven_edge_or_a_single_lucky_trade_is_not_a_pass(self):
  folds=[{'trades':10,'return_pct':.5}]*3
  full={'return_pct':2.0,'max_drawdown_pct':1.0,'benchmark_return_pct':1.0,'benchmark_max_drawdown_pct':5.0}
  def states(**kw):
   test={'trades':40,'expectancy':5.0,'avg_r':.2,'avg_r_interval':[.05,.35],'avg_r_without_best':.1,'return_pct':1.0,**kw}
   out=s.health_checks(test,test,folds,full);by={c['id']:c['status'] for c in out['items']}
   return by['expectancy'],by['one_trade'],out['status']
  self.assertEqual(states(),('pass','pass','pass'))
  self.assertEqual(states(avg_r_interval=[-.1,.5]),('warn','pass','warn'))
  self.assertEqual(states(avg_r_without_best=-.02),('pass','warn','warn'))
  self.assertEqual(states(expectancy=-1),('fail','pass','fail'))
 def test_more_friction_lowers_holdout_r_in_a_real_run(self):
  b=[dict(x,time=1600000000+86400*i) for i,x in enumerate(bars(700))]
  for row in s.compare(b,'medium')['results']:
   rs=[x['avg_r'] for x in row['costs']['steps'] if x['avg_r'] is not None and x['trades']==row['costs']['steps'][0]['trades']]
   self.assertTrue(all(a>=b_ for a,b_ in zip(rs,rs[1:])),row['id'])

 def test_risk_extras_underwater_tail_and_trade_loss(self):
  import datetime as dt
  d=lambda k:dt.date(2026,1,1)+dt.timedelta(days=k)
  points=[(d(1),110),(d(2),100),(d(3),105),(d(4),111),(d(5),90),(d(6),95)]
  x=s.risk_extras(points,100,[(d(2),-5),(d(5),-10),(d(6),4)])
  self.assertEqual((x['underwater_days'],x['underwater_open']),(3,True))
  self.assertAlmostEqual(x['worst_day_pct'],100*(90/111-1))
  self.assertEqual((x['worst_days'],x['return_days']),(1,6))
  self.assertAlmostEqual(x['max_trade_loss_pct'],100*10/111)
  flat=s.risk_extras([(d(1),100),(d(2),100)],100)
  self.assertEqual((flat['underwater_days'],flat['max_trade_loss_pct']),(0,None))

 def test_backtest_reports_recovery_and_tail_metrics(self):
  m=s.backtest(bars(),'medium')['metrics']
  for key in ('underwater_days','worst_day_pct','max_trade_loss_pct','benchmark_underwater_days'):
   self.assertIn(key,m)
  self.assertGreaterEqual(m['underwater_days'],0)

if __name__=='__main__':unittest.main()

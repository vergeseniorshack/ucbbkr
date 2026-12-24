# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Causal, long-only research rules. No broker integration or order submission."""
import bisect
import datetime
import math
import hashlib
import json

from indicators import macd as macd_lines, stage as stage_lines

VERSION = 'vector-0.1.0'
# Backtest accounting/report version; rule signals (VERSION) are unchanged.
BACKTEST_VERSION = 'vector-bt-0.8'
# With doubled friction a rule must still earn this much per unit of initial risk to pass.
STRESS_MIN_R = 0.05
# Holdout cost sweep: multiples of the chosen fee and slippage (1x is the holdout, 2x the stress run).
COST_STEPS = (0, 1, 2, 3, 4)
YEAR = 365.25*86400
# Two-sided 97.5% Student t quantiles for df 1..30; larger df use z + (z^3 + z) / (4 df).
_T975 = (12.706,4.303,3.182,2.776,2.571,2.447,2.365,2.306,2.262,2.228,2.201,2.179,2.160,2.145,2.131,
         2.120,2.110,2.101,2.093,2.086,2.080,2.074,2.069,2.064,2.060,2.056,2.052,2.048,2.045,2.042)

def mean_interval(xs):
 """Approximate 95% interval of a mean, treating observations as independent (Student t)."""
 n=len(xs)
 if n<2:return None
 m=sum(xs)/n;sd=math.sqrt(sum((x-m)**2 for x in xs)/(n-1))
 t=_T975[n-2] if n-1<=30 else 1.96+2.37/(n-1)
 h=t*sd/math.sqrt(n)
 return [m-h,m+h]

def cost_settings(params,k):
 return {**params,'fee_bps':min(200,k*params.get('fee_bps',10)),'slippage_bps':min(200,k*params.get('slippage_bps',5))}

def cost_sweep(by_multiple,params):
 """Holdout metrics per cost multiple -> steps plus the per-side cost where average R crosses zero.

 The crossing is interpolated between the two measured steps that bracket it; sizing makes the
 relation only roughly linear, so it is an estimate, not a guarantee.
 """
 steps=[]
 for k in COST_STEPS:
  s=cost_settings(params,k);m=by_multiple[k]
  steps.append({'multiple':k,'cost_bps':s['fee_bps']+s['slippage_bps'],'avg_r':m.get('avg_r'),'return_pct':m.get('return_pct'),'trades':m.get('trades')})
 pts=[(x['cost_bps'],x['avg_r']) for x in steps if x['avg_r'] is not None]
 current=steps[1]['cost_bps']
 if len(pts)<2 or pts[-1][0]<=pts[0][0]:return {'steps':steps,'current_bps':current,'state':'na','break_even_bps':None}
 if pts[0][1]<=0:return {'steps':steps,'current_bps':current,'state':'none','break_even_bps':None}
 for (c0,r0),(c1,r1) in zip(pts,pts[1:]):
  if r1<=0:
   return {'steps':steps,'current_bps':current,'state':'crossed','break_even_bps':c0+(c1-c0)*r0/(r0-r1) if r0!=r1 else c0}
 return {'steps':steps,'current_bps':current,'state':'above','break_even_bps':None,'tested_bps':pts[-1][0]}
HORIZONS = {
 'short': {'label':'短期', 'interval':'1h', 'fast':12, 'slow':36, 'hold':30, 'atr':1.8, 'reward':2.0, 'description':'约 1–5 个交易日 · 小时收盘确认'},
 'medium': {'label':'中期', 'interval':'1d', 'fast':20, 'slow':60, 'hold':40, 'atr':2.2, 'reward':2.5, 'description':'约 2–8 周 · 日线收盘确认'},
 'long': {'label':'长期', 'interval':'1d', 'fast':50, 'slow':150, 'hold':120, 'atr':3.0, 'reward':3.0, 'description':'约 3–9 个月 · 日线趋势确认'},
}
STRATEGIES = [
 {'id':'trend','name':'双均线趋势','tag':'趋势跟随','description':'快 EMA 上穿慢 EMA 后，下一根开盘模拟买入；趋势反转或风控退出。'},
 {'id':'trend_runner','name':'双均线 · 不设止盈','tag':'趋势跟随','variant_of':'trend','take_profit':False,'description':'入场与双均线相同；不设固定止盈，只用 ATR 初始止损、跌破慢均线或最长持有期退出，让盈利单继续持有。10 年股票池复测中平均 R 高于固定目标版本，仍待前向验证。'},
 {'id':'trend_aligned','name':'双均线 · 趋势对齐','tag':'趋势跟随','variant_of':'trend','take_profit':False,'entry_filter':'stage2','description':'入场与「不设止盈」相同，但只在信号 K 线处于阶段 2A / 2B 时买入：收盘 ≥ EMA10 ≥ EMA20 ≥ SMA50、EMA10 向上，且离 50 日线不到 7 倍 ATR。10 年日线 2020–2026 逐年测试中股票池平均 R +0.17 → +0.23、ETF 池 +0.05 → +0.14，交易约少 40%，逐年并不稳定；只在日线验证过，候选变体，仍待前向观察。'},
 {'id':'breakout','name':'20 周期突破','tag':'动量突破','description':'收盘突破此前 20 根最高价，且处于慢均线上方；不使用当前 K 线作为突破阈值。'},
 {'id':'macd_zero','name':'MACD 零轴下金叉','tag':'动能转向','take_profit':False,'description':'MACD（12/26/9）在零轴下方上穿信号线，下一根开盘买入：下跌趋势里动能先转向。不设固定止盈，死叉、ATR 初始止损或最长持有期退出。历史日线复测在股票池与 ETF 池留出期均为正期望；仍待前向观察。'},
 {'id':'chan','name':'分型回踩 · 缠论简化','tag':'结构确认','description':'三根 K 线确认底分型；更高底点、趋势向上后入场。独立简化规则，不等同于原版笔 / 中枢 / 背驰 / B1–B3。10 年股票池与 ETF 池复测均为负期望，保留作对照基线。'},
]
# Variants share a base rule's signals and scores but manage exits differently; a variant with an
# entry_filter also drops base entries whose signal bar fails the filter.
RULES = {s['id']: s.get('variant_of', s['id']) for s in STRATEGIES}
ENTRY_FILTERS = {s['id']: s['entry_filter'] for s in STRATEGIES if s.get('entry_filter')}
# Rules with distinct scores; ranking reports (scorecards, replay) skip exit-only variants.
RANKING_STRATEGIES = [s for s in STRATEGIES if 'variant_of' not in s]

def reward_for(strategy,horizon):
 """Take-profit multiple of initial risk, or None when the rule has no fixed target."""
 spec=next((s for s in STRATEGIES if s['id']==strategy),{})
 return None if spec.get('take_profit') is False else HORIZONS[horizon]['reward']

class BarRangeError(ValueError):
 """A public OHLCV record cannot represent a valid candle."""


def executable(bar):
 """A displayed bar may be provisional. Never model a fill until its full range is known."""
 if not bar or bar.get('patched') or bar.get('conflict'):
  return False
 if any(not isinstance(bar.get(k),(float,int)) or not math.isfinite(bar[k]) or bar[k]<=0
        for k in ('open','high','low','close','volume')):
  return False
 return bar['low']<=min(bar['open'],bar['close']) and bar['high']>=max(bar['open'],bar['close'])

def validate_bars(bars):
 if len(bars) < 2: raise ValueError('行情样本不足')
 last=-1
 for b in bars:
  if any(not isinstance(b.get(k), (int,float)) or not math.isfinite(b[k]) for k in ['time','open','high','low','close','volume']): raise ValueError('行情包含无效数值')
  if b['time'] <= last: raise ValueError('K 线时间必须唯一且递增')
  if min(b['open'],b['close'],b['low']) <= 0 or b['volume']<0 or b['high'] < max(b['open'],b['close'],b['low']) or b['low'] > min(b['open'],b['close']):
   stamp=datetime.datetime.fromtimestamp(b['time'],datetime.timezone.utc).strftime('%Y-%m-%d %H:%M UTC')
   raise BarRangeError(f"OHLC 数据不一致 · {stamp} · 开 {b['open']:.8g}、高 {b['high']:.8g}、低 {b['low']:.8g}、收 {b['close']:.8g}、量 {b['volume']:.8g}")
  last=b['time']

def ema(values,period):
 out=[]; value=values[0]; alpha=2/(period+1)
 for x in values:
  value=alpha*x+(1-alpha)*value; out.append(value)
 return out

def features(bars,horizon):
 p=HORIZONS[horizon]; closes=[b['close'] for b in bars]
 fast=ema(closes,p['fast']);slow=ema(closes,p['slow'])
 tr=[max(b['high']-b['low'],abs(b['high']-closes[max(0,i-1)]),abs(b['low']-closes[max(0,i-1)])) for i,b in enumerate(bars)]
 atr=ema(tr,27) # Wilder-equivalent alpha 1/14.
 pivots=[];flags=[False]*len(bars);tops=[False]*len(bars); higher=[False]*len(bars)
 for i in range(2,len(bars)):
  a,b,c=bars[i-2:i+1]
  if b['low']<a['low'] and b['low']<c['low'] and b['high']<a['high'] and b['high']<c['high']:
   flags[i]=True; higher[i]=bool(pivots and b['low']>pivots[-1]['price'])
   pivots.append({'pivot_time':b['time'],'time':c['time'],'price':b['low'],'kind':'bottom'})
  if b['high']>a['high'] and b['high']>c['high'] and b['low']>a['low'] and b['low']>c['low']:
   tops[i]=True
 return {'fast':fast,'slow':slow,'atr':atr,'bottom':flags,'top':tops,'higher':higher,'pivots':pivots}

def shallow_shape(bars, closes, ema9, fast, index):
 b=bars[index]
 return (b['close']>=fast[index] and b['low']<=ema9[index]*1.01
         and b['close']<max(closes[index-3:index]))

def signals(bars,horizon,strategy):
 if strategy not in RULES: raise ValueError('未知策略')
 rule=RULES[strategy]
 f=features(bars,horizon);f['rule']=rule;warm=HORIZONS[horizon]['slow'];out=[]
 if rule=='macd_zero':f['macd']=macd_lines([b['close'] for b in bars])
 for i,b in enumerate(bars):
  enter=False;exit_=False
  if i>=warm:
   trend=b['close']>f['slow'][i] and f['fast'][i]>f['slow'][i]
   if rule=='macd_zero':
    line,sig=f['macd']['macd'],f['macd']['signal']
    ready=None not in (line[i],line[i-1],sig[i],sig[i-1])
    # Momentum turns while still below the zero line; plain crosses and crosses above zero tested negative.
    enter=ready and line[i]>sig[i] and line[i-1]<=sig[i-1] and line[i]<0
    exit_=ready and line[i]<sig[i] and line[i-1]>=sig[i-1]
   else:
    if rule=='chan':enter=f['bottom'][i] and f['higher'][i] and trend
    elif rule=='trend':enter=f['fast'][i]>f['slow'][i] and f['fast'][i-1]<=f['slow'][i-1]
    else:enter=trend and b['close']>max(x['high'] for x in bars[i-20:i])
    exit_=b['close']<f['slow'][i] or (rule=='chan' and f['top'][i])
  out.append({'enter':enter,'exit':exit_,'atr':f['atr'][i]})
 if ENTRY_FILTERS.get(strategy)=='stage2':
  # Trend aligned and not stretched: Candle Stage 2A / 2B on the signal bar (backend/indicators.stage).
  stages=stage_lines(bars)['stage'];f['stage']=stages
  for i,x in enumerate(out):
   x['enter']=x['enter'] and stages[i] in ('2A','2B')
 return out,f

def score_factors(bars, f, sig, horizon, i):
 if i+1 <= HORIZONS[horizon]['slow']+5:
  return []
 close=bars[i]['close']
 if f.get('rule')=='macd_zero':
  # Readiness of a momentum turn below zero, not trend strength (the rule buys weakness).
  m=f['macd'];line,sg,hist=m['macd'][i],m['signal'][i],m['hist']
  factors=[('MACD 位于零轴下方',25,line is not None and line<0),
           ('MACD 高于信号线',25,None not in (line,sg) and line>sg),
           ('MACD 柱较前一根增强',20,None not in (hist[i],hist[i-1]) and hist[i]>hist[i-1]),
           ('入场条件确认',30,sig[i]['enter'])]
  return [dict(label=label,points=weight if passed else 0,weight=weight,passed=bool(passed)) for label,weight,passed in factors]
 factors=[('收盘高于慢均线',25,close>f['slow'][i]),
          ('快均线高于慢均线',25,f['fast'][i]>f['slow'][i]),
          ('近五根收盘动量',20,close>bars[i-5]['close']),
          ('入场条件确认',30,sig[i]['enter'])]
 return [dict(label=label,points=weight if passed else 0,weight=weight,passed=passed)
         for label,weight,passed in factors]

def plan(bars,horizon,strategy='trend'):
 sig,f=signals(bars,horizon,strategy);p=HORIZONS[horizon];reward=reward_for(strategy,horizon);i=len(bars)-1;b=bars[i]
 enough=len(bars)>p['slow']+5
 distance=max(f['atr'][i]*p['atr'],b['close']*.015)
 eligible=enough and sig[i]['enter']
 breakdown=score_factors(bars,f,sig,horizon,i)
 score=sum(x['points'] for x in breakdown) if breakdown else None
 return {'action':'条件成立' if eligible else ('等待确认' if enough else '样本不足'),'eligible':eligible,'score':score,'breakdown':breakdown,'entry':b['close'],'stop':max(.000001,b['close']-distance),'target':b['close']+reward*distance if reward else None,'risk_pct':100*distance/b['close'],'reward_risk':reward,'reason':'收盘信号已确认，下一根开盘仍需检查价格与风险' if eligible else '当前无新入场信号，价格线仅为观察方案','asof':b['time'],'fast':f['fast'][i],'slow':f['slow'][i],'atr':f['atr'][i],'exit_label':'止损 · MACD 死叉 · 时间' if f['rule']=='macd_zero' else '止损 · 跌破慢均线 · 时间'}

def backtest(bars,horizon='medium',strategy='trend',capital=10000,fee_bps=10,slippage_bps=5,risk_pct=1,max_position_pct=25,start_index=None,end_index=None,sig=None,trail_atr=None):
 validate_bars(bars)
 params=[capital,fee_bps,slippage_bps,risk_pct,max_position_pct]
 if any(not isinstance(x,(int,float)) or not math.isfinite(x) for x in params):raise ValueError('参数须为有限数值')
 if not (100<=capital<=1e9 and 0<=fee_bps<=200 and 0<=slippage_bps<=200 and 0<risk_pct<=5 and 0<max_position_pct<=100): raise ValueError('回测参数超出范围')
 # Research option (no app rule uses it yet): None keeps the fixed initial stop.
 if trail_atr is not None and not (isinstance(trail_atr,(int,float)) and math.isfinite(trail_atr) and 0<trail_atr<=20):raise ValueError('追踪止损倍数超出范围')
 # Callers running many windows on one series may pass precomputed causal signals.
 if sig is None:sig,_=signals(bars,horizon,strategy)
 p=HORIZONS[horizon];reward=reward_for(strategy,horizon)
 start=max(p['slow']+1,start_index or 0);end=len(bars) if end_index is None else min(len(bars),end_index)
 if end-start<10:raise ValueError('预热后不足 10 根 K 线，请增加历史区间或缩短周期')
 for bar in bars[start-1:end]:
  if not executable(bar):
   stamp=datetime.datetime.fromtimestamp(bar['time'],datetime.timezone.utc).strftime('%Y-%m-%d %H:%M UTC')
   raise ValueError(f'{stamp} 成交量为零或行情待核验，无法可靠回测')
 fee=fee_bps/10000;slip=slippage_bps/10000;cash=capital;position=None;trades=[];curve=[];exposure=0
 def close(price,i,reason):
  nonlocal cash,position
  fill=max(.000001,price*(1-slip));proceeds=position['qty']*fill*(1-fee)
  pnl=proceeds-position['cost'];cash+=proceeds
  trades.append({'entry_time':position['time'],'exit_time':bars[i]['time'],'entry':position['entry'],'exit':fill,'qty':position['qty'],'pnl':pnl,'return_pct':100*pnl/position['cost'],'r':pnl/position['risk'] if position['risk']>0 else None,'reason':reason,'bars':i-position['index']+1})
  position=None
 for i in range(start,end):
  b=bars[i];exited=False
  if position:
   if b['open']<=position['stop']:close(b['open'],i,'gap_stop');exited=True
   elif b['open']>=position['target']:close(position['target'],i,'take_profit');exited=True
   elif sig[i-1]['exit'] or i-position['index']>=p['hold']:close(b['open'],i,'signal_or_time');exited=True
  # A bar that confirms both entry and exit is ambiguous; stay flat instead of buying into an exit.
  if not position and not exited and sig[i-1]['enter'] and not sig[i-1]['exit']:
   entry=b['open']*(1+slip);distance=max(sig[i-1]['atr']*p['atr'],entry*.015)
   stop=max(.000001,entry-distance)
   # Risk includes both commissions and estimated exit slippage, not gap guarantees.
   per_risk=entry*(1+fee)-min(stop,b['open'])*(1-slip)*(1-fee)
   qty=min(cash*risk_pct/100/per_risk,cash*max_position_pct/100/(entry*(1+fee)))
   cost=qty*entry*(1+fee);cash-=cost
   position={'entry':entry,'qty':qty,'cost':cost,'risk':qty*per_risk,'stop':stop,'initial_stop':stop,'peak':entry,'target':entry+reward*distance if reward else math.inf,'time':b['time'],'index':i}
  if position:
   exposure+=1
   # If both levels touch, use stop first; never infer an optimistic OHLC path.
   if b['open']<=position['stop']:close(b['open'],i,'gap_stop')
   elif b['low']<=position['stop']:close(position['stop'],i,'trailing_stop' if position['stop']>position['initial_stop'] else 'stop_loss')
   elif b['high']>=position['target']:close(position['target'],i,'take_profit')
   # Chandelier trail: highest high since entry minus k ATR, both known at this close, so the
   # raised level only applies from the next bar (gap below it fills at that open). Never lowers.
   if position and trail_atr and sig[i]['atr']:
    position['peak']=max(position['peak'],b['high'])
    position['stop']=max(position['stop'],position['peak']-trail_atr*sig[i]['atr'])
  if i==end-1 and position:close(b['close'],i,'end_of_test')
  equity=cash+(position['qty']*b['close']*(1-slip)*(1-fee) if position else 0)
  curve.append({'time':b['time'],'value':equity})
 bentry=bars[start]['open']*(1+slip);bqty=capital/(bentry*(1+fee))
 benchmark=[{'time':b['time'],'value':bqty*b['close']*(1-slip)*(1-fee)} for b in bars[start:end]]
 metrics=summarize(trades,curve,benchmark,capital,100*exposure/(end-start))
 return {'strategy':strategy,'horizon':horizon,'start':bars[start]['time'],'end':bars[end-1]['time'],'bars':end-start,'metrics':metrics,'equity':curve,'benchmark':benchmark,'trades':trades,'status':sample_status(len(trades))}

def sample_status(n):return '样本不足，不能判优' if n<30 else '候选结果，仍需跨市场验证'

def summarize(trades,curve,benchmark,capital,exposure_pct):
 """Trade and curve statistics shared by single-symbol and pooled basket results."""
 pnl=[t['pnl'] for t in trades];wins=[x for x in pnl if x>0];losses=[x for x in pnl if x<0]
 peak=capital;dd=0
 for row in curve:peak=max(peak,row['value']);dd=max(dd,(peak-row['value'])/peak)
 n=len(trades);w=len(wins)/n if n else 0
 # Wilson interval communicates small-sample uncertainty.
 z=1.96;den=1+z*z/n if n else 1;mid=(w+z*z/(2*n))/den if n else 0;rad=z*math.sqrt(w*(1-w)/n+z*z/(4*n*n))/den if n else 0
 rs=[t['r'] for t in trades if t.get('r') is not None]
 streak=worst=0
 for x in pnl:
  streak=streak+1 if x<0 else 0;worst=max(worst,streak)
 bench=curve_stats(benchmark,capital)
 final=curve[-1]['value'] if curve else capital
 rel=relative_stats(curve,benchmark,capital)
 return {'return_pct':100*(final/capital-1),'max_drawdown_pct':dd*100,'win_rate':100*w if n else None,'trades':n,'profit_factor':sum(wins)/abs(sum(losses)) if losses else None,'expectancy':sum(pnl)/n if n else None,'win_interval':[max(0,mid-rad)*100,min(1,mid+rad)*100] if n else None,'benchmark_return_pct':100*(benchmark[-1]['value']/capital-1) if benchmark else None,'exposure_pct':exposure_pct,
  **curve_stats(curve,capital),'avg_r':sum(rs)/len(rs) if rs else None,'avg_r_interval':mean_interval(rs),'avg_r_without_best':(sum(rs)-max(rs))/(len(rs)-1) if len(rs)>1 else None,'avg_bars':sum(t['bars'] for t in trades)/n if n else None,'max_consecutive_losses':worst,
  'benchmark_max_drawdown_pct':bench['drawdown_pct'],'benchmark_sharpe':bench['sharpe'],'benchmark_cagr_pct':bench['cagr_pct'],**rel,
  **curve_extras(curve,capital,trades),'benchmark_underwater_days':curve_extras(benchmark,capital)['underwater_days'] if benchmark else None}

def relative_stats(curve,benchmark,capital):
 """Per-bar regression on buy-and-hold. Alpha divided by residual volatility is the appraisal ratio.

 The legacy information_ratio key is retained for saved runs and existing callers.
 Spans under half a year are not annualized.
 """
 none={'beta':None,'alpha_pct':None,'information_ratio':None,'benchmark_correlation':None}
 b={x['time']:x['value'] for x in benchmark}
 pairs=[(capital,capital)]+[(x['value'],b[x['time']]) for x in curve if x['time'] in b]
 if len(pairs)<22 or not curve:return none
 years=(curve[-1]['time']-curve[0]['time'])/YEAR
 ra=[y[0]/x[0]-1 for x,y in zip(pairs,pairs[1:]) if x[0]>0 and x[1]>0]
 rb=[y[1]/x[1]-1 for x,y in zip(pairs,pairs[1:]) if x[0]>0 and x[1]>0]
 n=len(ra)
 if years<.5 or n<20:return none
 ma,mb=sum(ra)/n,sum(rb)/n
 vb=sum((y-mb)**2 for y in rb);va=sum((x-ma)**2 for x in ra)
 if vb<=1e-18:return none
 cov=sum((x-ma)*(y-mb) for x,y in zip(ra,rb))
 beta=cov/vb;per_year=n/years
 resid=[x-beta*y for x,y in zip(ra,rb)];mr=sum(resid)/n
 te=math.sqrt(sum((x-mr)**2 for x in resid)/(n-1)*per_year)
 alpha=(ma-beta*mb)*per_year
 return {'beta':beta,'alpha_pct':100*alpha,'information_ratio':alpha/te if te>1e-12 else None,
         'benchmark_correlation':cov/math.sqrt(va*vb) if va>1e-18 else None}

def curve_stats(curve,capital):
 """Time-annualized statistics from a mark-to-market curve.

 Annualization uses elapsed calendar time, so 24/7 crypto and session-only equities
 are treated consistently. Spans under half a year are not annualized.
 """
 if len(curve)<3:return {'cagr_pct':None,'sharpe':None,'calmar':None,'drawdown_pct':0.0}
 years=(curve[-1]['time']-curve[0]['time'])/YEAR
 values=[capital]+[x['value'] for x in curve]
 returns=[values[k]/values[k-1]-1 for k in range(1,len(values)) if values[k-1]>0]
 peak=capital;dd=0.0
 for v in values:peak=max(peak,v);dd=max(dd,(peak-v)/peak if peak>0 else 0)
 sharpe=None
 if years>0 and len(returns)>2:
  mean=sum(returns)/len(returns);var=sum((x-mean)**2 for x in returns)/(len(returns)-1)
  if var>1e-18:sharpe=mean/math.sqrt(var)*math.sqrt(len(returns)/years)
 cagr=None
 if years>=.5 and values[-1]>0:cagr=100*((values[-1]/capital)**(1/years)-1)
 calmar=cagr/(dd*100) if cagr is not None and dd>1e-9 else None
 return {'cagr_pct':cagr,'sharpe':sharpe,'calmar':calmar,'drawdown_pct':dd*100}

def utc_day(t):return datetime.datetime.fromtimestamp(t,datetime.timezone.utc).date()

def risk_extras(points,capital,trades=()):
 """Recovery and tail statistics on daily closes (borrowed from passivbot's metrics).

 points: (date, equity) in time order; the last value of a date is its close. trades: (entry date, pnl).
 underwater_days: longest calendar-day span from an equity peak until a later close is back at or above
 it, the unrecovered tail included. worst_day_pct: mean of the worst 1% of daily returns, at least one
 day. max_trade_loss_pct: largest single-trade loss as a share of equity at the close before its entry.
 """
 daily={}
 for d,v in points:daily[d]=v
 days=sorted(daily)
 out={'underwater_days':None,'underwater_open':False,'worst_day_pct':None,'worst_days':0,'return_days':0,
      'max_trade_loss_pct':None}
 if days:
  peak,peak_day,under,worst=capital,days[0],False,0
  for d in days:
   if daily[d]>=peak:
    if under:worst=max(worst,(d-peak_day).days);under=False
    peak,peak_day=daily[d],d
   else:under=True
  if under:worst=max(worst,(days[-1]-peak_day).days)
  values=[capital]+[daily[d] for d in days]
  rets=sorted(b/a-1 for a,b in zip(values,values[1:]) if a>0)
  k=max(1,math.ceil(len(rets)*.01)) if rets else 0
  out.update(underwater_days=worst,underwater_open=under,return_days=len(rets),worst_days=k,
             worst_day_pct=100*sum(rets[:k])/k if k else None)
 losses=[]
 for entry,pnl in trades:
  i=bisect.bisect_left(days,entry)-1
  base=daily[days[i]] if i>=0 else capital
  losses.append(100*max(0.0,-pnl)/base if base>0 else 0.0)
 if losses:out['max_trade_loss_pct']=max(losses)
 return out

def curve_extras(curve,capital,trades=()):
 return risk_extras([(utc_day(x['time']),x['value']) for x in curve],capital,
                    [(utc_day(t['entry_time']),t['pnl']) for t in trades])

def health_checks(test,stress,folds,full,extra=(),sample_rule='≥30 笔通过 · 10–29 笔证据不足 · <10 笔不可评估',costs=None):
 """Plain-language screening checklist. It never ranks strategies or claims an edge."""
 checks=[]
 def add(id_,label,status,detail,rule):checks.append({'id':id_,'label':label,'status':status,'detail':detail,'rule':rule})
 n=test['trades']
 add('sample','留出期样本量','pass' if n>=30 else 'warn' if n>=10 else 'fail',f'{n} 笔平仓',sample_rule)
 exp=test['expectancy']
 span=test.get('avg_r_interval')
 add('expectancy','留出期每笔净期望','fail' if exp is None or exp<=0 else 'warn' if span and span[0]<=0 else 'pass',
     '无成交' if exp is None else f'{exp:+.2f} USD / 笔'+(f' · {test["avg_r"]:+.2f} R' if test.get('avg_r') is not None else '')
     +(' · 95% 区间 {:+.2f} ~ {:+.2f} R'.format(*test['avg_r_interval']) if test.get('avg_r_interval') else ''),
     '扣除手续费与滑点后需为正。区间按交易相互独立近似；跨过 0 说明样本还不足以确认优势，记为证据不足')
 rest=test.get('avg_r_without_best')
 add('one_trade','去掉最赚的一笔','pass' if rest is not None and rest>0 else 'warn','成交不足两笔' if rest is None else f'其余交易平均 {rest:+.2f} R',
    '去掉留出期最赚的一笔后仍需为正；否则结果只靠一笔交易')
 sr=stress['return_pct'];sr_r=stress.get('avg_r')
 if not stress['trades'] or sr<=0 or sr_r is None or sr_r<=0:state='fail'
 else:state='pass' if sr_r>=STRESS_MIN_R else 'warn'
 add('stress','双倍成本压力',state,f'留出期 {sr:+.2f}%'+(f' · {sr_r:+.3f} R' if sr_r is not None else ''),
     f'手续费与滑点翻倍后重跑：平均 R ≥ {STRESS_MIN_R} 通过 · 0–{STRESS_MIN_R} 优势太薄 · ≤0 不通过')
 good=sum(1 for f in folds if f['trades'] and f['return_pct']>0)
 add('stability','三段时序一致性','pass' if good==3 else 'warn' if good==2 else 'fail',f'{good} / 3 段为正','三段全正通过 · 两段为正需观察')
 m=full
 ratio=m['return_pct']/max(m['max_drawdown_pct'],.01)
 bench=m['benchmark_return_pct']/max(m.get('benchmark_max_drawdown_pct') or .01,.01)
 add('risk_adjusted','收益 / 回撤 vs 买入持有','pass' if ratio>bench and m['return_pct']>0 else 'warn',f'{ratio:.2f} vs {bench:.2f}','仓位不同，比较单位回撤换来的收益')
 checks.extend(extra)
 ir,full_ir=test.get('information_ratio'),m.get('information_ratio')
 if ir is not None or full_ir is not None:
  f=lambda v:'—' if v is None else f'{v:+.2f}'
  add('alpha','扣除 beta 后的超额（仅供参考）','info',
      f'留出期比率 {f(ir)} · 全样本比率 {f(full_ir)} · β {m["beta"]:.2f} · α {m["alpha_pct"]:+.2f}%/年' if m.get('beta') is not None else f'留出期比率 {f(ir)}',
      '按每根 K 线收益回归到买入持有。评估比率为年化 α ÷ 年化残差波动；正值仍需检查统计不确定性')
 if costs:
  cur=costs['current_bps'];state=costs['state']
  detail={'crossed':f'约每边 {costs.get("break_even_bps") or 0:.0f} bps 时留出期平均 R 归零 · 当前 {cur:.0f} bps',
          'above':f'测到每边 {costs.get("tested_bps") or 0:.0f} bps 仍为正 · 当前 {cur:.0f} bps',
          'none':'不计成本时留出期平均 R 已不为正',
          'na':'留出期无成交或成本设为 0，无法估计'}[state]
  add('cost','成本承受力（仅供参考）','info',detail,
      '留出期按 0–4 倍手续费与滑点重跑，在相邻两档之间插值估计平均 R 归零的单边成本；实际成本越接近它，优势越薄。不计入判定')
 judged=[c for c in checks if c['status']!='info']
 fails=sum(c['status']=='fail' for c in judged);warns=sum(c['status']=='warn' for c in judged)
 verdict=('fail','未通过初筛','至少一项硬性条件不满足；不要据此交易。') if fails else (
  ('warn','证据不足','没有硬性失败，但样本或稳定性不够；继续观察或扩大样本。') if warns else
  ('pass','通过初筛','可以进入前向模拟；这仍不是盈利保证。'))
 return {'items':checks,'status':verdict[0],'label':verdict[1],'note':verdict[2],'passed':sum(c['status']=='pass' for c in judged),'total':len(judged)}

def compare(bars,horizon,start_index=None,capture_trials=False,**params):
 start=max(HORIZONS[horizon]['slow']+1,start_index or 0)
 split=start+int((len(bars)-start)*.7)
 if split-start<10 or len(bars)-split<15:raise ValueError('所选区间在预热后不足以进行 70/30 时序验证')
 results=[]
 for st in STRATEGIES:
  full=backtest(bars,horizon,st['id'],start_index=start,**params)
  train=backtest(bars,horizon,st['id'],start_index=start,end_index=split,**params)
  test=backtest(bars,horizon,st['id'],start_index=split,**params)
  # Independent fixed-rule time segments; no fitting or selection on holdout.
  edges=[start+(len(bars)-start)*k//3 for k in range(4)]
  folds=[backtest(bars,horizon,st['id'],start_index=edges[k],end_index=edges[k+1],**params)['metrics'] for k in range(3)]
  # Same fixed rules with doubled friction; checks whether the holdout edge survives costs.
  stress=backtest(bars,horizon,st['id'],start_index=split,**cost_settings(params,2))['metrics']
  by={1:test['metrics'],2:stress,**{k:backtest(bars,horizon,st['id'],start_index=split,**cost_settings(params,k))['metrics'] for k in COST_STEPS if k not in (1,2)}}
  costs=cost_sweep(by,params)
  results.append({'id':st['id'],'name':st['name'],'full':full,'train':train['metrics'],'test':test['metrics'],'stress':stress,'folds':folds,'costs':costs,
                  'checks':health_checks(test['metrics'],stress,folds,full['metrics'],costs=costs)})
  if capture_trials:
   from strategy_evidence import daily_returns
   results[-1]['trial_curve']=daily_returns(test['equity'],params.get('capital',10000))
 return {'version':VERSION,'engine':BACKTEST_VERSION,'snapshot_hash':hashlib.sha256(json.dumps(bars,sort_keys=True).encode()).hexdigest(),'split_time':bars[split]['time'],'results':results,'ranking_note':'固定策略的留出期对比，不是已验证胜率排名；反复查看留出结果也会造成选择偏差。'}

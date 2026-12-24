# free signals: https://194-242-56-10.sslip.io/m/gh
"""Daily portfolio replay with shared cash and a single deterministic ranking rule."""
import datetime as dt
import hashlib
import json
import math
import time
import uuid
from collections import defaultdict
from contextlib import closing

import market
import records
import risk_exposure
from control_pool import ETFS, STOCKS
from scorecards import daily_rows
from strategy import HORIZONS, STRATEGIES, executable, reward_for, score_factors, signals
from universe import find

VERSION = 'portfolio-1.4'

def setup(body):
    rows=body.get('universe',[])
    if not isinstance(rows,list) or not 3<=len(rows)<=20 or not all(isinstance(r,dict) for r in rows):
        raise ValueError('请输入 3 至 20 个不同标的')
    assets={}
    groups={}
    for row in rows:
        symbol=str(row.get('symbol','')).strip().upper()
        info=find(symbol)
        group=str(row.get('group','')).strip()
        if not info or symbol in assets or info.get('review') or not group or len(group)>32:
            raise ValueError('标的重复、未收录、结构需复核，或未填写风险组：'+symbol)
        assets[symbol]=info['asset']
        groups[symbol]=group
    crypto=all(x=='crypto' for x in assets.values())
    if not crypto and 'crypto' in assets.values():
        raise ValueError('组合须使用同一交易日历；请分开测试美股与加密资产')
    horizon=body.get('horizon','medium')
    strategy=body.get('strategy','trend')
    if horizon not in ('medium','long') or strategy not in {s['id'] for s in STRATEGIES}:
        raise ValueError('请选择中期或长期日线和有效策略')
    fields={
        'capital':(10000,100,1e9), 'fee_bps':(10,0,200), 'slippage_bps':(5,0,200),
        'risk_pct':(.5,.001,5), 'position_cap':(25,1,100), 'group_cap':(50,1,100),
        'top_k':(min(3,len(assets)),2,len(assets)), 'rebalance':(5,1,30),
        'replacements':(1,1,len(assets)), 'min_score':(50,0,100),
    }
    params={}
    for key,(default,low,high) in fields.items():
        value=float(body.get(key,default))
        if not math.isfinite(value) or not low<=value<=high:
            raise ValueError('参数超出范围：'+key)
        if key in ('top_k','rebalance','replacements'):
            if value!=int(value):
                raise ValueError('参数必须为整数：'+key)
            value=int(value)
        params[key]=value
    if params['replacements']>params['top_k']:
        raise ValueError('替换上限不能大于持仓数量')
    start,end=(str(body.get(key) or '') for key in ('start','end'))
    for date in (start,end):
        if date and dt.date.fromisoformat(date).isoformat()!=date:
            raise ValueError('日期须使用 YYYY-MM-DD')
    if start and end and start>end:
        raise ValueError('开始日期必须早于结束日期')
    return groups,crypto,dict(params,horizon=horizon,strategy=strategy,start=start,end=end)

def prepare(histories, reference, crypto, params):
    benchmark=daily_rows(reference,crypto)
    session_days=sorted(benchmark)
    if not session_days:
        raise ValueError('基准行情不足')
    tables={}
    start=params['start'] or session_days[0]
    end=params['end'] or session_days[-1]
    for symbol,bars in histories.items():
        warm=HORIZONS[params['horizon']]['slow']+5
        if len(bars)<=warm+1:
            raise ValueError(symbol+' 历史长度不足，无法预热')
        daily=daily_rows(bars,crypto)
        dates=list(daily)
        start=max(start,dates[warm+1])
        end=min(end,dates[-1])
        sig,features=signals(bars,params['horizon'],params['strategy'])
        tables[symbol]=(daily,{
            date:dict(signal,score=sum(x['points'] for x in score_factors(bars,features,sig,params['horizon'],i)))
            for i,(date,signal) in enumerate(zip(dates,sig)) if i>=warm
        })
    active=[d for d in session_days[1:] if start<=d<=end]
    if len(active)<25:
        raise ValueError('共同区间预热后至少需要 25 个交易日')
    previous=dict(zip(session_days[1:],session_days))
    market.check_sessions([benchmark[previous[active[0]]], *(benchmark[d] for d in active)],'1d',crypto)
    for day in active:
        if not executable(benchmark[day]):
            raise ValueError(f'基准 {day} 成交量为零或行情待核验')
    for symbol,(daily,observations) in tables.items():
        missing=[day for day in active if not executable(daily.get(day)) or
                 not executable(daily.get(previous[day])) or previous[day] not in observations]
        if missing:
            raise ValueError(f'{symbol} 缺少有效价量 {missing[0]} 等 {len(missing)} 个交易日，无法可靠模拟成交')
    return tables,active,previous

def simulate(tables, dates, previous, groups, params, low_turnover):
    capital=cash=params['capital']
    fee,slip=params['fee_bps']/1e4,params['slippage_bps']/1e4
    limits=HORIZONS[params['horizon']]
    # Explicit research overrides win; otherwise the rule decides (None = no fixed target).
    reward_risk=params['reward_risk'] if 'reward_risk' in params else reward_for(params.get('strategy'),params['horizon'])
    positions={}
    signal_entries=params.get('signal_entries',False)
    trades=[]
    equity=[]
    turnover=0.0
    peak=capital
    max_dd=0.0
    rotations=0
    max_group_exposure=0.0
    slip_cost=0.0
    exposure_sum=0.0
    for i,date in enumerate(dates):
        last_day=i==len(dates)-1
        bars={s:table[0].get(date) for s,table in tables.items()}
        for symbol,bar in bars.items():
            if not executable(bar):
                raise ValueError(f'{symbol} {date} 缺少有效价量，无法可靠模拟成交')
        observations={s:table[1][previous[date]] for s,table in tables.items()}
        exited=set()

        def sell(symbol,raw_price,reason):
            nonlocal cash,turnover,slip_cost
            p=positions.pop(symbol)
            price=raw_price*(1-slip)
            proceeds=p['qty']*price*(1-fee)
            cash+=proceeds
            turnover+=p['qty']*price
            slip_cost+=p['qty']*raw_price*slip
            exited.add(symbol)
            trades.append(dict(symbol=symbol,group=groups[symbol],date=date,side='sell',reason=reason,
                               price=price,qty=p['qty'],fee=p['qty']*price*fee,pnl=proceeds-p['cost'],
                               initial_risk=p['initial_risk'],held=i-p['index']))

        for symbol,p in list(positions.items()):
            opening=bars[symbol]['open']
            if opening<=p['stop']:
                sell(symbol,opening,'gap_stop')
            elif opening>=p['target']:
                sell(symbol,p['target'],'take_profit')
            elif observations[symbol]['exit'] or i-p['index']>=limits['hold']:
                sell(symbol,opening,'signal_or_time')

        if i%params['rebalance']==0 and not last_day:
            score={s:obs['score'] for s,obs in observations.items()}
            qualified=lambda s: observations[s]['enter'] if signal_entries else score[s]>=params['min_score']
            ranked=sorted((s for s in bars if s not in exited and qualified(s)),
                          key=lambda s:(-score[s],s))
            top=ranked[:params['top_k']]
            drop=[] if signal_entries else sorted(set(positions)-set(top),key=lambda s:(score[s],s))
            if low_turnover and not signal_entries:
                challengers=[s for s in top if s not in positions]
                vacants=params['top_k']-len(positions)
                # Fill vacancies before displacing incumbents; a tie alone never forces a sale.
                eligible=challengers[max(0,vacants):][:params['replacements']]
                drop=[held for held,new in zip(drop,eligible)
                      if score[new]>score[held] or score[held]<params['min_score']]
            for symbol in drop:
                sell(symbol,bars[symbol]['open'],'rebalance')
                rotations+=1
            opening_equity=cash+sum(p['qty']*bars[s]['open'] for s,p in positions.items())
            exposure=defaultdict(float)
            for s,p in positions.items():
                exposure[groups[s]]+=p['qty']*bars[s]['open']
            for symbol in ranked:
                if len(positions)>=params['top_k']:
                    break
                if symbol in positions:
                    continue
                opening=bars[symbol]['open']
                price=opening*(1+slip)
                obs=observations[symbol]
                distance=max(obs['atr']*limits['atr'],price*.015)
                stop=max(.000001,price-distance)
                if signal_entries and obs.get('stop') is not None:
                    if not 0<obs['stop']<opening:
                        continue
                    stop=obs['stop']
                    distance=price-stop
                risk=price*(1+fee)-min(stop,opening)*(1-slip)*(1-fee)
                group=groups[symbol]
                budget=min(cash,opening_equity/max(params['top_k'],1),
                           opening_equity*params['position_cap']/100,
                           opening_equity*params['group_cap']/100-exposure[group])
                if budget<=1e-8:
                    continue
                qty=min(budget/(price*(1+fee)),opening_equity*params['risk_pct']/100/risk)
                cost=qty*price*(1+fee)
                cash-=cost
                turnover+=qty*price
                slip_cost+=qty*opening*slip
                exposure[group]+=cost
                positions[symbol]=dict(qty=qty,cost=cost,stop=stop,target=price+distance*reward_risk if reward_risk else math.inf,
                                       index=i,initial_risk=qty*risk)
                trades.append(dict(symbol=symbol,group=group,date=date,side='buy',
                                   reason='signal' if signal_entries else 'rank',price=price,
                                   qty=qty,fee=qty*price*fee,pnl=None))
        for symbol,p in list(positions.items()):
            bar=bars[symbol]
            if bar['open']<=p['stop']:
                sell(symbol,bar['open'],'gap_stop')
            elif bar['low']<=p['stop']:
                sell(symbol,p['stop'],'stop_loss')
            elif bar['high']>=p['target']:
                sell(symbol,p['target'],'take_profit')
            elif last_day:
                sell(symbol,bar['close'],'end')
        mark=cash+sum(p['qty']*bars[s]['close']*(1-slip)*(1-fee) for s,p in positions.items())
        group_values=defaultdict(float)
        for symbol,p in positions.items():
            group_values[groups[symbol]]+=p['qty']*bars[symbol]['close']*(1-slip)*(1-fee)
        if mark>0 and group_values:
            max_group_exposure=max(max_group_exposure,max(group_values.values())/mark)
        peak=max(peak,mark)
        max_dd=max(max_dd,1-mark/peak)
        exposure_sum+=(mark-cash)/mark if mark>0 else 0
        equity.append(dict(time=date,value=mark,cash=cash,positions=len(positions)))
    return dict(equity=equity,trades=trades,metrics=dict(
        return_pct=100*(cash/capital-1),drawdown_pct=max_dd*100,
        max_group_exposure_pct=100*max_group_exposure,turnover_pct=100*turnover/(sum(p['value'] for p in equity)/len(equity)),
        rotations=rotations,buys=sum(t['side']=='buy' for t in trades),fees=sum(t['fee'] for t in trades),
        slippage=slip_cost,exposure_pct=100*exposure_sum/len(dates)))

def run(body):
    groups,crypto,params=setup(body)
    base='BTC-USD' if crypto else 'SPY'
    data={}
    for s in dict.fromkeys([base,*groups]):
        try:
            h=market.history(s,'1d',long=True)
        except ValueError as exc:
            raise ValueError(s+' · '+str(exc)) from exc
        if h['stale']:
            raise ValueError(s+' · 行情过期或读取异常，请稍后重试')
        data[s]=h
    bars={s:h['bars'] for s,h in data.items()}
    snapshot_hash=hashlib.sha256(json.dumps(bars,sort_keys=True).encode()).hexdigest()
    # The same inputs on the same data give the same result: open the saved record instead of storing a copy.
    sig=records.signature(kind='portfolio',groups=groups,params=params,version=VERSION,snapshot=snapshot_hash)
    found=records.existing('portfolio_runs',sig)
    if found:
        return dict(get_run(found),reused=True)
    tables,dates,previous=prepare({s:bars[s] for s in groups},bars[base],crypto,params)
    reference=daily_rows(bars[base],crypto)
    fee,slip=params['fee_bps']/1e4,params['slippage_bps']/1e4
    benchmark_curve=[dict(time=d,value=params['capital']*reference[d]['close']*(1-slip)*(1-fee)
                          /(reference[dates[0]]['open']*(1+slip)*(1+fee))) for d in dates]
    item=dict(id=uuid.uuid4().hex[:12],created=time.time(),version=VERSION,params=params,signature=sig,
              groups=groups,benchmark=base,benchmark_curve=benchmark_curve,start=dates[0],end=dates[-1],
              sessions=len(dates),crypto=crypto,sources={s:h['source'] for s,h in data.items()},
              snapshot_hash=snapshot_hash,
              results={
                  'topk':simulate(tables,dates,previous,groups,params,False),
                  'limited':simulate(tables,dates,previous,groups,params,True),
              })
    derive(item)
    risk_exposure.replay_report(item,bars)
    with closing(market.db()) as db, db:
        db.execute('INSERT INTO portfolio_runs VALUES(?,?,?)',
                   (item['id'],item['created'],json.dumps(dict(item,snapshot=bars),allow_nan=False)))
    return item

def warnings(groups, params):
    notes=[]
    if params['top_k']>=len(groups):
        notes.append(f"最多同时持仓 {params['top_k']} 只，不少于标的数 {len(groups)}：没有可以轮换的标的，两种调仓的结果会一样。")
    elif params['replacements']>=params['top_k']:
        notes.append('每期最多替换等于持仓数：低换手不再限制换仓，两种调仓的结果会很接近。')
    return notes

def annualized(return_pct, sessions, per_year):
    """Compound yearly rate; None when the span is under half a year or the account was wiped out."""
    years=sessions/per_year
    if years<.5 or return_pct is None or return_pct<=-100:
        return None
    return 100*((1+return_pct/100)**(1/years)-1)

def derive(item):
    """Figures a reader needs to judge a run; older records get them on read (holding days stay unknown)."""
    params=item['params']
    per_year=365 if item.get('crypto') or item.get('benchmark')=='BTC-USD' else 252
    capital=params['capital']
    for result in item['results'].values():
        m=result['metrics']
        equity=result['equity']
        if m.get('exposure_pct') is None and equity:
            m['exposure_pct']=100*sum((e['value']-e['cash'])/e['value'] for e in equity if e['value']>0)/len(equity)
        m['cagr_pct']=annualized(m['return_pct'],item['sessions'],per_year)
        m['profit']=capital*m['return_pct']/100
        m['cost_total']=m['fees']+(m.get('slippage') or 0)
        by={}
        for t in result['trades']:
            row=by.setdefault(t['symbol'],dict(symbol=t['symbol'],group=t['group'],buys=0,closed=0,wins=0,pnl=0.0,held=0,held_known=0))
            if t['side']=='buy':
                row['buys']+=1
            else:
                row['closed']+=1
                row['wins']+=t['pnl']>0
                row['pnl']+=t['pnl']
                if t.get('held') is not None:
                    row['held']+=t['held'];row['held_known']+=1
        result['symbols']=sorted(({**{k:v for k,v in r.items() if k not in ('held','held_known')},
                                   'avg_held':r['held']/r['held_known'] if r['held_known'] else None}
                                  for r in by.values()),key=lambda r:-r['pnl'])
    curve=[p for p in item.get('benchmark_curve') or [] if p.get('value')]
    item['benchmark_metrics']=None
    if curve:
        peak,drawdown=capital,0.0
        for point in curve:
            peak=max(peak,point['value']);drawdown=max(drawdown,1-point['value']/peak)
        ret=100*(curve[-1]['value']/capital-1)
        item['benchmark_metrics']=dict(return_pct=ret,cagr_pct=annualized(ret,item['sessions'],per_year),
                                       drawdown_pct=100*drawdown,exposure_pct=100.0)
    item['warnings']=warnings(item['groups'],params)
    return item

def group_for(symbol, info):
    """Default risk group: the fixed pools' sector, so a sector ETF and its stocks share one; else the symbol itself."""
    if info['asset']=='crypto':
        return 'Crypto'
    return STOCKS.get(symbol) or ETFS.get(symbol) or symbol

def suggest(text):
    out,missing=[],[]
    for symbol in dict.fromkeys(x for x in str(text).upper().replace('，',',').replace(' ',',').split(',') if x):
        info=find(symbol)
        if not info or info.get('review'):
            missing.append(symbol)
            continue
        out.append(dict(symbol=symbol,name=info.get('name',symbol),asset=info['asset'],group=group_for(symbol,info)))
    return dict(items=out,missing=missing)

def presets():
    import workspace
    universe=[x for x in market.UNIVERSE]
    sets=[dict(id='etf',label='固定 ETF 池',symbols=list(ETFS)),
          dict(id='watch',label='关注池 · 美股 / ETF',symbols=[x['symbol'] for x in universe if x['asset']!='crypto']),
          dict(id='crypto',label='关注池 · Crypto',symbols=[x['symbol'] for x in universe if x['asset']=='crypto'])]
    lists={}
    for entry in workspace.status()['lists']:
        lists.setdefault(entry['name'],[]).append(entry['symbol'])
    sets+=[dict(id='list:'+name,label='候选队列 · '+name,symbols=symbols) for name,symbols in lists.items()]
    out=[]
    for item in sets:
        rows=suggest(','.join(item['symbols'][:20]))['items']
        if len(rows)>=3:
            out.append(dict(id=item['id'],label=item['label'],rows=rows,total=len(item['symbols'])))
    return out

def get_run(ident):
    with closing(market.db()) as db:
        row=db.execute('SELECT payload FROM portfolio_runs WHERE id=?',(ident,)).fetchone()
    if not row:
        raise ValueError('组合记录不存在')
    result=json.loads(row[0])
    snapshot=result.pop('snapshot',None)
    result.setdefault('crypto', result['benchmark']=='BTC-USD')  # portfolio-1 snapshots predate the flag
    if any('risk_exposure' not in r for r in result['results'].values()):
        risk_exposure.replay_report(result,snapshot)
    return derive(result)

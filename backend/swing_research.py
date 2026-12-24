# free signals: https://194-242-56-10.sslip.io/m/gh
"""Fixed-rule stock and ETF experiments on an existing, archived daily snapshot."""
import gzip
import json
from collections import deque
from contextlib import closing
from statistics import mean

import market
import portfolio
from replay import PORTFOLIO_PARAMS
from scorecards import MIN_COVERAGE, MIN_COUNT, daily_rows
from strategy import HORIZONS, ema, features, shallow_shape, validate_bars

VERSION = 'swing-research-3'
WARMUP = 65
PARAMS = dict(PORTFOLIO_PARAMS, horizon='medium', rebalance=1, signal_entries=True)
CASES = {
    'breakout': ('20 日突破', '基准', None),
    'relative_breakout': ('突破＋相对强势', 'R03', 'breakout'),
    'tight_breakout': ('强势突破＋缩幅', 'R03／R01', 'relative_breakout'),
    'pullback': ('EMA9 浅回调', 'R07／R01', None),
    'sector_pullback': ('浅回调＋领涨板块', 'R07', 'pullback'),
    'reclaim': ('支撑跌破收复', 'R04／R13', None),
    'volume_reclaim': ('支撑收复＋放量', 'R13／Y01', 'reclaim'),
    'macd_triple': ('MACD 三段底背离', 'Y06', None),
    'obv_breakout': ('20 日突破＋OBV', 'Y12', 'breakout'),
    'structure_stop': ('20 日突破＋结构止损', 'R01', 'breakout'),
    'atr_tiers': ('20 日突破＋ATR 分档', 'Y16', 'breakout'),
}
COMBINATIONS = {
    'relative_pullback': ('浅回调＋相对强势', 'R07／R03', 'pullback'),
    'market_pullback': ('浅回调＋大盘趋势', 'R07／Vernier', 'pullback'),
    'confirmed_pullback': ('浅回调＋相对强势＋大盘趋势', 'R07／R03／Vernier', 'pullback'),
    'dual_entry': ('强势股回调或突破＋大盘趋势', 'R07／R03／Vernier', 'confirmed_pullback'),
    'closer_target': ('组合回调＋1.5R 止盈', '退出对照', 'confirmed_pullback'),
}
CONFLUENCE = {
    'setup_nine_pullback': ('浅回调＋低九', '九转 Setup', 'market_pullback'),
    'macd_recovery_pullback': ('浅回调＋MACD 动能回升', 'MACD 研究版', 'market_pullback'),
    'fractal_pullback': ('浅回调＋抬高底分型', '缠论简化', 'market_pullback'),
    'confluence_two': ('顺势浅回调＋三取二', '低九／MACD／分型', 'market_pullback'),
    'confluence_all': ('顺势浅回调＋三项共振', '低九／MACD／分型', 'market_pullback'),
    'confluence_reversal': ('三项共振反弹', '低九／MACD／分型', 'market_pullback'),
    'confluence_exit': ('三取二＋高九退出', '九转退出对照', 'confluence_two'),
}


def returns(bars, length):
    return {b['time']: b['close']/bars[i-length]['close']-1
            for i,b in enumerate(bars) if i>=length}


def macd_histogram(closes):
    macd = [fast-slow for fast,slow in zip(ema(closes,12),ema(closes,26))]
    return [value-signal for value,signal in zip(macd,ema(macd,9))]


def setup_nines(closes):
    """Emit only the ninth closed bar of each uninterrupted four-bar comparison."""
    down = up = 0
    for i,close in enumerate(closes):
        down = down+1 if i>=4 and close<closes[i-4] else 0
        up = up+1 if i>=4 and close>closes[i-4] else 0
        yield down==9,up==9


def confirmed_higher_bottoms(bars, feats):
    """Keep a confirmed higher bottom valid for five bars, unless its low fails."""
    pivot = None
    confirmed_at = -5
    for i,bar in enumerate(bars):
        if feats['bottom'][i]:
            pivot = bars[i-1]['low'] if feats['higher'][i] else None
            confirmed_at = i
        if pivot is not None and (bar['low']<pivot or i-confirmed_at>=5):
            pivot = None
        yield pivot is not None


def triple_divergence(bars, hist):
    """Record each negative histogram wave as it closes. Confirm on a rising bar."""
    previous = deque(maxlen=2)
    trough = price_low = None
    emitted = False
    for i,(bar,value) in enumerate(zip(bars,hist)):
        if value>=0:
            if trough is not None:
                previous.append((trough,price_low))
            trough = price_low = None
            emitted = False
            yield False
            continue
        rising = trough is not None and hist[i-1]==trough and value>trough
        trough = value if trough is None else min(trough,value)
        price_low = bar['low'] if price_low is None else min(price_low,bar['low'])
        confirmed = (rising and not emitted and len(previous)==2
                     and previous[0][0]<previous[1][0]<trough
                     and previous[0][1]>previous[1][1]>price_low)
        emitted = emitted or confirmed
        yield confirmed


def reclaim_level(pivots, i, bars, tolerance):
    # Both touches must already have been confirmed before the signal bar.
    for j,level in reversed(pivots):
        if level>bars[i-1]['close'] or not bars[i]['low']<level<bars[i]['close']:
            continue
        if any(j-k>=5 and abs(price-level)<=tolerance for k,price in pivots):
            return level
    return None


def observations(bars, ref_returns, sector_returns):
    closes = [b['close'] for b in bars]
    ema9 = ema(closes,9)
    feats = features(bars,'medium')
    histogram = macd_histogram(closes)
    widths = [(b['high']-b['low'])/b['close'] for b in bars]
    obv = [0]
    for i,b in enumerate(bars[1:],1):
        direction = (closes[i]>closes[i-1])-(closes[i]<closes[i-1])
        obv.append(obv[-1]+direction*b['volume'])
    obv_ema = ema(obv,30)
    pivots = deque()
    last_down_nine = -10
    rows = zip(bars,triple_divergence(bars,histogram),setup_nines(closes),confirmed_higher_bottoms(bars,feats))
    for i,(b,divergence,(down_nine,up_nine),higher_bottom) in enumerate(rows):
        if down_nine:
            last_down_nine = i
        atr = feats['atr'][i]
        while pivots and pivots[0][0]<i-60:
            pivots.popleft()
        if i>=WARMUP:
            prev = bars[i-1]
            ref20,ref60,market_up = ref_returns[i]
            rs = prev['close']/closes[i-21]-1-ref20
            strong = prev['close']/closes[i-61]-1>ref60
            trend = b['close']>feats['slow'][i] and feats['fast'][i]>feats['slow'][i]
            breakout = trend and b['close']>max(bar['high'] for bar in bars[i-20:i])
            relative = breakout and strong
            tight = (relative and mean(widths[i-10:i])<=.8*mean(widths[i-30:i-10])
                     and min(x['low'] for x in bars[i-10:i])>min(x['low'] for x in bars[i-20:i-10]))
            pullback = trend and shallow_shape(bars,closes,ema9,feats['fast'],i-1) and b['close']>prev['high']
            relative_pullback = pullback and strong
            confirmed_pullback = relative_pullback and market_up
            market_pullback = pullback and market_up
            recent_nine = i-last_down_nine<10
            recovery = histogram[i]>histogram[i-1]>histogram[i-2] and histogram[i-2]<0
            confirmation_count = sum((recent_nine,recovery,higher_bottom))
            two_of_three = market_pullback and confirmation_count>=2
            level = reclaim_level(pivots,i,bars,.5*atr) is not None
            volume = b['volume']>1.25*mean(x['volume'] for x in bars[i-20:i])
            entries = dict(breakout=breakout,relative_breakout=relative,tight_breakout=tight,
                           pullback=pullback,sector_pullback=pullback and sector_returns[i] is True,
                           reclaim=level,volume_reclaim=level and volume,macd_triple=divergence,
                           obv_breakout=breakout and obv[i]>obv_ema[i],structure_stop=breakout,
                           atr_tiers=breakout,relative_pullback=relative_pullback,
                           market_pullback=market_pullback,confirmed_pullback=confirmed_pullback,
                           dual_entry=market_up and (relative_pullback or relative),
                           closer_target=confirmed_pullback,
                           setup_nine_pullback=market_pullback and recent_nine,
                           macd_recovery_pullback=market_pullback and recovery,
                           fractal_pullback=market_pullback and higher_bottom,
                           confluence_two=two_of_three,
                           confluence_all=market_pullback and confirmation_count==3,
                           confluence_reversal=market_up and trend and b['close']>prev['high'] and confirmation_count==3,
                           confluence_exit=two_of_three)
            width = b['high']-b['low']
            multiple = 1 if width<atr else 2 if width<2*atr else 3
            yield rs,atr,b['close']<feats['slow'][i],entries,dict(
                structure_stop=min(b['low'],prev['low'])-.1*atr,
                atr_tiers=b['low']-multiple*atr,
            ),up_nine
        else:
            yield None
        if feats['bottom'][i]:
            pivots.append((i-1,bars[i-1]['low']))


def metrics(simulation):
    closed = [row for row in simulation['trades'] if row['side']=='sell']
    pnl = [row['pnl'] for row in closed]
    multiples = [row['pnl']/row['initial_risk'] for row in closed]
    wins = [x for x in pnl if x>0]
    losses = [x for x in pnl if x<0]
    return dict(simulation['metrics'],trades=len(closed),
                win_rate=100*len(wins)/len(closed) if closed else None,
                profit_factor=sum(wins)/-sum(losses) if losses else None,
                expectancy_r=mean(multiples) if closed else None,
                avg_win_r=mean(x for x in multiples if x>0) if wins else None,
                avg_loss_r=mean(x for x in multiples if x<0) if losses else None)


def fixed_trades_stress(trades, params):
    """Reprice the same fills at double cost without changing entries or size."""
    fee = params['fee_bps']/1e4
    slip = params['slippage_bps']/1e4
    buying = (1+2*slip)*(1+2*fee)/(1+slip)
    selling = (1-2*slip)*(1-2*fee)/(1-slip)
    pnl = sum(row['qty']*row['price']*(-buying if row['side']=='buy' else selling)
              for row in trades)
    return 100*pnl/params['capital']


def priority(item, comparison, periods):
    runs = [item[period] for period in periods]
    if any(r['trades']<30 for r in runs):
        return 'small_sample'
    if any(r['expectancy_r']<=0 or r['stress_return_pct']<=0 for r in runs):
        return 'unstable'
    if comparison and (comparison.get('error') or any(
        comparison[period]['expectancy_r'] is None
        or item[period]['expectancy_r']<=comparison[period]['expectancy_r']
        for period in periods
    )):
        return 'no_stable_gain'
    return 'forward'


def evaluate(report, snapshot):
    raw = snapshot['bars']
    reference = daily_rows(raw['SPY'],False)
    dates = sorted(reference)
    active = dates[WARMUP+1:]
    periods = {
        'development': [d for d in active if d<report['cutoff']],
        'historical_check': [d for d in active if d>=report['cutoff']],
    }
    if min(map(len,periods.values()))<25:
        raise ValueError('快照在预热后每段至少需要 25 个交易日')
    previous = dict(zip(dates[1:],dates))
    aligned = {}
    for symbol,bars in raw.items():
        try:
            validate_bars(bars)
        except ValueError:
            continue
        daily = daily_rows(bars,False)
        if len(daily)==len(bars) and all(d in daily and daily[d]['volume']>0 for d in dates):
            aligned[symbol] = daily
    if 'SPY' not in aligned:
        raise ValueError('SPY 基准缺失、停牌或有无效行情')
    ref_bars = [reference[d] for d in dates]
    spy20,spy60 = returns(ref_bars,20),returns(ref_bars,60)
    spy50 = ema([b['close'] for b in ref_bars],50)
    ref_returns = [None]+[(spy20.get(b['time']),spy60.get(b['time']),b['close']>average)
                          for b,average in zip(ref_bars[:-1],spy50)]
    sector_map = {sector:s for s,sector in report['groups']['etf'].items()
                  if s in aligned and sector!='美国宽基'}
    sector_by_date = {}
    for sector,symbol in sector_map.items():
        closes = [aligned[symbol][d]['close'] for d in dates]
        sector_by_date[sector] = [None]*21+[
            closes[i-1]/closes[i-21]-1>spy20[ref_bars[i-1]['time']] for i in range(21,len(dates))
        ]
    unknown_sector = [None]*len(dates)
    output = {}
    for group,members in report['groups'].items():
        eligible = {s:sector for s,sector in members.items() if s in aligned}
        if len(eligible)<max(MIN_COUNT,len(members)*MIN_COVERAGE):
            output[group] = dict(error='完整对齐的固定池覆盖不足',coverage=len(eligible),total=len(members))
            continue
        table = {}
        for s,sector in eligible.items():
            rows = observations([aligned[s][d] for d in dates],ref_returns,
                                sector_by_date.get(sector,unknown_sector))
            table[s] = {d:row for d,row in zip(dates,rows) if row is not None}
        sector_ready = all(sector in sector_map for sector in eligible.values())
        result = {}
        for key,(name,source,baseline) in (CASES | COMBINATIONS | CONFLUENCE).items():
            if key=='sector_pullback' and group!='stock':
                continue
            reward_risk = 1.5 if key=='closer_target' else HORIZONS[PARAMS['horizon']]['reward']
            params = dict(PARAMS,reward_risk=reward_risk)
            item = result[key] = dict(name=name,source=source,baseline=baseline,
                                     combination=key in COMBINATIONS or key in CONFLUENCE,
                                     confluence=key in CONFLUENCE,reward_risk=reward_risk)
            if key=='sector_pullback' and not sector_ready:
                item['error'] = '同日期板块 ETF 历史不完整'
                continue
            tables = {s:(aligned[s],{
                d:dict(score=rs,atr=atr,exit=exit_ or (key=='confluence_exit' and up_nine),
                       enter=entries[key],stop=stops.get(key))
                for d,(rs,atr,exit_,entries,stops,up_nine) in table[s].items()
            }) for s in eligible}
            for period,sessions in periods.items():
                simulation = portfolio.simulate(tables,sessions,previous,eligible,params,False)
                stress = portfolio.simulate(tables,sessions,previous,eligible,
                                            dict(params,fee_bps=20,slippage_bps=10),False)
                item[period] = dict(metrics(simulation),first=sessions[0],last=sessions[-1],
                                    signal_count=sum(tables[s][1][previous[d]]['enter']
                                                     for s in eligible for d in sessions[:-1]),
                                    stress_return_pct=stress['metrics']['return_pct'],
                                    stress_trades=stress['metrics']['buys'],
                                    fixed_stress_return_pct=fixed_trades_stress(simulation['trades'],params))
        for item in result.values():
            if not item.get('error'):
                item['priority'] = priority(item,result.get(item['baseline']),periods)
        output[group] = dict(coverage=len(eligible),total=len(members),
                             excluded=sorted(set(members)-set(eligible)),results=result)
    return dict(version=VERSION,snapshot_id=report['id'],snapshot_hash=report['snapshot_hash'],
                cutoff=report['cutoff'],params=PARAMS,groups=output)


def run(ident):
    with closing(market.db()) as db:
        row = db.execute('SELECT payload,snapshot FROM replay_runs WHERE id=?',(ident,)).fetchone()
    if row is None:
        raise ValueError('找不到这份固定池行情快照，请先运行固定池回放')
    return evaluate(json.loads(row[0]),json.loads(gzip.decompress(row[1])))

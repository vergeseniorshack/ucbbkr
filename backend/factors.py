# free signals: https://194-242-56-10.sslip.io/m/gh
"""Factor lab: cross-sectional factor research on cached daily bars. Research only, nothing trades.

A factor is one number per stock per day, known at that day's close. This module
  * builds a panel from bars already in the cache (no network): every listed US stock in the scan cache
    (about two years), the liquid ones with a long history (about ten years, see backfill.py) or the fixed
    60-stock pool (about ten years);
  * evaluates library factors and user-written expressions in a small grammar parsed with `ast` and
    walked node by node (nothing is passed to eval);
  * measures, per day, the Rank IC between the factor and the return from the next open to the open
    h sessions later, quintile returns, turnover, decay, a top-quintile long-only portfolio after costs,
    and the average rank correlation with the library;
  * keeps a ledger of every factor tried in each universe. The significance bar rises with the number
    tried (Bonferroni), and a fixed holdout block stays hidden until a factor passes on the development
    block; opening it is recorded and cannot be undone. Trials cannot be deleted.
"""
import ast
import json
import math
import operator
import statistics
import threading
import time
import uuid
from array import array
from collections import deque
from contextlib import closing
from itertools import repeat

import datetime as dt

import company_facts
import market
import universe as listing
from control_pool import STOCKS as POOL_STOCKS
from us_sessions import NY

VERSION = 'factor-lab-v1'
NAN = float('nan')
isfinite = math.isfinite
HORIZONS = (1, 5, 10, 20)
DEFAULT_HORIZON = 5
COST_BPS = 15             # per side, as in the paper comparisons
MIN_PRICE = 5.0
MIN_DOLLAR_VOLUME = 5e6   # 20-day average close x volume
LAGS = (0, 1, 2, 3, 5, 10, 20)
SAMPLE_EVERY = 5          # decay, stability and correlations use every 5th development date
MIN_PERIODS = 20          # non-overlapping development periods needed for a verdict
MONOTONIC = 0.9           # rank correlation of quintile number and quintile return
NEW_FACTOR_T = 3.0        # a new factor needs this t however few were tried (Harvey, Liu & Zhu 2016)
COST_MARGIN = 3           # the top quintile must still win at this multiple of the cost: published effects fade
BLOCKS = 5                # the result may not rest on the best fifth of the time
SAME_BET = 0.8            # |correlation| of two factors' daily ICs above which they are the same bet
MIN_REASON = 10           # characters
LIST_SIZE = 20
MAX_WINDOW = 252
MAX_TEXT = 300
MAX_NODES = 60
KEEP_PANEL = 900          # seconds a built panel stays in memory after the last job
UNIVERSES = {
    # A fixed first session: the scan cache keeps a rolling two years, which would shorten the development block daily.
    'us': dict(label='美股全市场', span='约 2 年日线', start='2024-11-29', cutoff='2026-05-01', min_names=100,
               note='扫描缓存里今天仍上市的普通股，按收盘价 ≥ $5、20 日平均成交额 ≥ $500 万筛选。'
                    '只含今天还上市的公司，有幸存者偏差；只覆盖约两年，一种市场环境。'),
    # Judged only up to the first session of the two-year sample, so the two samples never share a day.
    'us10': dict(label='美股长历史', span='约 10 年日线', cutoff='2023-01-01', end='2024-11-29', min_names=100,
                 note='今天流动性达标的约 2,700 只普通股，判定只用到 2024-11，和「美股全市场」的两年样本不重叠；'
                      '最新排名用最近的日线。名单按今天的流动性选，幸存者偏差比两年样本更重，收益数字偏乐观。'),
    # All of it is development: an independent check for factors found on the later samples.
    'old': dict(label='美股早年', span='2009–2016', cutoff='2016-11-28', min_names=100, historic=True,
                note='今天流动性达标、2016-11 前已上市的普通股，用来独立检验在「美股长历史」里发现的因子，两者没有一天重叠。'
                     '没有留出期，也没有最新排名。只含活到今天的公司，幸存者偏差最重；财报字段从 2011 年中开始有。'),
    'pool': dict(label='固定池 60 只', span='约 10 年日线', cutoff='2023-01-01', min_names=30,
                 note='跨 11 个行业的 60 只大盘股，与样本研究、模拟盘同一名单。截面窄，'
                      '每组 12 只，IC 噪声大；名单是今天选的，有幸存者偏差。'),
}
STATES = {'pass': '开发期通过', 'fail': '开发期未通过', 'insufficient': '样本不足',
          'confirmed': '留出期确认', 'rejected': '留出期未确认'}

LIBRARY = [
    dict(id='mom_12_1', name='12-1 月动量', expr='delay(close, 21) / delay(close, 252) - 1',
         note='过去一年涨幅，跳过最近一个月。Jegadeesh & Titman (1993)，预期为正。'),
    dict(id='mom_6_1', name='6-1 月动量', expr='delay(close, 21) / delay(close, 126) - 1',
         note='过去半年涨幅，跳过最近一个月，预期为正。'),
    dict(id='ret_20', name='1 月涨幅', expr='pct_change(close, 20)',
         note='最近 20 日涨幅。短周期常见反转，方向不定。'),
    dict(id='rev_5', name='5 日反转', expr='-pct_change(close, 5)',
         note='最近 5 日涨幅取负：跌得多的随后反弹。Lehmann (1990)，预期为正。'),
    dict(id='low_vol', name='低波动', expr='-ts_std(ret, 60)',
         note='60 日日收益波动率取负。Ang 等 (2006)，预期为正。'),
    dict(id='max_ret', name='彩票效应（取负）', expr='-ts_max(ret, 20)',
         note='20 日内最大单日涨幅取负。Bali 等 (2011)，预期为正。'),
    dict(id='high_52w', name='52 周高点距离', expr='close / ts_max(high, 252)',
         note='收盘价 ÷ 一年最高价，越接近高点越大。George & Hwang (2004)，预期为正。'),
    dict(id='ma50_dist', name='离 50 日线', expr='close / ts_mean(close, 50) - 1',
         note='趋势强度，方向不定。'),
    dict(id='ma_50_200', name='50 / 200 日线', expr='ts_mean(close, 50) / ts_mean(close, 200) - 1',
         note='中长期均线多头程度，方向不定。'),
    dict(id='vol_surge', name='量比 5 / 60', expr='ts_mean(volume, 5) / ts_mean(volume, 60)',
         note='近期放量程度，方向不定。'),
    dict(id='small_size', name='小规模（成交额代理）', expr='-log(ts_mean(dollar_volume, 60))',
         note='没有市值数据，用 60 日平均成交额代替规模并取负。Banz (1981)，近年较弱。'),
    dict(id='illiq', name='Amihud 非流动性', expr='ts_mean(abs(ret) / dollar_volume, 20)',
         note='每美元成交推动的价格变化。Amihud (2002)，预期为正。'),
    dict(id='overnight', name='隔夜跳空均值', expr='ts_mean(open / delay(close, 1) - 1, 20)',
         note='20 日平均隔夜收益。Lou, Polk & Skouras (2019) 发现隔夜收益会延续，方向不定。'),
    dict(id='pv_corr', name='价量相关（取负）', expr='-ts_corr(ret, volume, 20)',
         note='20 日收益与成交量的相关系数取负，101 Alphas 风格，方向不定。'),
]
SCORE_NAMES = {'trend': '双均线趋势', 'breakout': '20 周期突破', 'macd_zero': 'MACD 零轴下金叉', 'chan': '分型回踩'}
for _id, _name in SCORE_NAMES.items():
    LIBRARY.append(dict(id='score_' + _id, name='策略分数 · ' + _name, expr='score_' + _id, strategy=_id,
                        note='平台现有中期规则的逐日评分（0–100），扫描和样本研究用的同一个分数。'))
BY_ID = {x['id']: x for x in LIBRARY}

FIELDS = {
    'open': '开盘价', 'high': '最高价', 'low': '最低价', 'close': '收盘价', 'volume': '成交量（股）',
    'ret': '日收益：收盘 ÷ 前收盘 − 1', 'dollar_volume': '成交额：收盘价 × 成交量',
    'mkt': '大盘（SPY）日收益率，每只股票当天都一样',
    **company_facts.FIELDS,
}
# name: (kind, series arguments, smallest window)
FUNCTIONS = {
    'delay': ('ts', 1, 1), 'delta': ('ts', 1, 1), 'pct_change': ('ts', 1, 1), 'ts_sum': ('ts', 1, 1),
    'ts_mean': ('ts', 1, 1), 'ts_std': ('ts', 1, 2), 'ts_zscore': ('ts', 1, 2), 'ts_max': ('ts', 1, 1),
    'ts_min': ('ts', 1, 1), 'ts_corr': ('ts', 2, 3), 'ts_beta': ('ts', 2, 3),
    'rank': ('cs', 1, 0), 'zscore': ('cs', 1, 0),
    'abs': ('el', 1, 0), 'log': ('el', 1, 0), 'sign': ('el', 1, 0), 'sqrt': ('el', 1, 0),
    'max': ('el', 2, 0), 'min': ('el', 2, 0),
}
GRAMMAR = dict(
    fields=[dict(name=k, text=v) for k, v in FIELDS.items()],
    functions=[
        dict(name='delay(x, n)', text='n 个交易日前的值'),
        dict(name='delta(x, n)', text='x − delay(x, n)'),
        dict(name='pct_change(x, n)', text='x ÷ delay(x, n) − 1'),
        dict(name='ts_mean / ts_sum / ts_std(x, n)', text='最近 n 日（含当日）的均值、合计、标准差'),
        dict(name='ts_max / ts_min(x, n)', text='最近 n 日最大、最小值'),
        dict(name='ts_zscore(x, n)', text='(x − ts_mean) ÷ ts_std'),
        dict(name='ts_corr(x, y, n)', text='最近 n 日 x 与 y 的相关系数'),
        dict(name='ts_beta(x, y, n)', text='最近 n 日 x 对 y 的回归斜率，例如 ts_beta(ret, mkt, 126)'),
        dict(name='rank(x) / zscore(x)', text='当天在全部合格股票里的分位（0–1）或标准分'),
        dict(name='abs, log, sign, sqrt, max(x, y), min(x, y)', text='逐个计算'),
    ],
    rules='+ − × ÷ 和括号；窗口 n 必须是 1–252 的整数；因子库的编号（如 mom_12_1、score_trend）可以直接当变量用。',
    examples=['rank(mom_6_1) - rank(ts_std(ret, 60))', '-ts_corr(rank(close), rank(volume), 10)',
              'close / ts_min(low, 20) - 1'],
)

LOCK = threading.Lock()
JOB = None
_PANELS = {}
_PANEL_LOCK = threading.Lock()


# ---------------------------------------------------------------- expressions

def parse(text):
    """Parse an expression into a small tuple tree; ValueError with a readable reason otherwise."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError('请输入因子表达式')
    text = text.strip()
    if len(text) > MAX_TEXT:
        raise ValueError(f'表达式最多 {MAX_TEXT} 个字符')
    try:
        tree = ast.parse(text, mode='eval')
    except SyntaxError:
        raise ValueError('表达式写法有误，请检查括号和逗号') from None
    count = [0]

    def walk(node, depth):
        count[0] += 1
        if count[0] > MAX_NODES or depth > 16:
            raise ValueError('表达式过于复杂')
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            if not isfinite(node.value):
                raise ValueError('常数必须是有限数字')
            return ('num', float(node.value))
        if isinstance(node, ast.Name):
            if node.id in FIELDS or node.id in BY_ID:
                return ('var', node.id)
            raise ValueError(f'不认识的变量：{node.id}')
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            inner = walk(node.operand, depth + 1)
            if isinstance(node.op, ast.UAdd):
                return inner
            return ('num', -inner[1]) if inner[0] == 'num' else ('neg', inner)
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
            op = {ast.Add: '+', ast.Sub: '-', ast.Mult: '*', ast.Div: '/'}[type(node.op)]
            return ('bin', op, walk(node.left, depth + 1), walk(node.right, depth + 1))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FUNCTIONS:
            name = node.func.id
            kind, series, smallest = FUNCTIONS[name]
            if node.keywords:
                raise ValueError(f'{name} 不接受命名参数')
            want = series + (1 if kind == 'ts' else 0)
            if len(node.args) != want:
                raise ValueError(f'{name} 需要 {want} 个参数')
            args = tuple(walk(a, depth + 1) for a in node.args[:series])
            if kind != 'ts':
                if any(a[0] == 'num' for a in args) and kind == 'cs':
                    raise ValueError(f'{name} 的参数不能是常数')
                return ('call', name, args, None)
            window = node.args[-1]
            if not (isinstance(window, ast.Constant) and type(window.value) in (int, float)
                    and float(window.value).is_integer()):
                raise ValueError(f'{name} 的窗口必须是整数')
            n = int(window.value)
            if not smallest <= n <= MAX_WINDOW:
                raise ValueError(f'{name} 的窗口须在 {smallest}–{MAX_WINDOW} 之间')
            if any(a[0] == 'num' for a in args):
                raise ValueError(f'{name} 的参数不能是常数')
            return ('call', name, args, n)
        if isinstance(node, ast.Call):
            label = node.func.id if isinstance(node.func, ast.Name) else '这种调用'
            raise ValueError(f'不支持的函数：{label}')
        raise ValueError('不支持的写法：只能用变量、数字、+ − × ÷、括号和列出的函数')

    node = walk(tree.body, 0)
    if not _uses_data(node):
        raise ValueError('因子不能是常数：至少要用到一个变量')
    return node


def _uses_data(node):
    if node[0] == 'var':
        return True
    if node[0] == 'num':
        return False
    if node[0] == 'neg':
        return _uses_data(node[1])
    if node[0] == 'bin':
        return _uses_data(node[2]) or _uses_data(node[3])
    return any(_uses_data(a) for a in node[2])


def canonical(node):
    kind = node[0]
    if kind == 'num':
        return repr(int(node[1]) if node[1].is_integer() else node[1])
    if kind == 'var':
        return node[1]
    if kind == 'neg':
        return '-' + canonical(node[1])
    if kind == 'bin':
        return f'({canonical(node[2])} {node[1]} {canonical(node[3])})'
    _, name, args, window = node
    inner = ', '.join(canonical(a) for a in args) + ('' if window is None else f', {window}')
    return f'{name}({inner})'


def lookback(node):
    """Sessions of history the expression needs before its first value."""
    kind = node[0]
    if kind == 'num':
        return 0
    if kind == 'var':
        name = node[1]
        if name in BY_ID:
            return 60 if 'strategy' in BY_ID[name] else lookback(parse(BY_ID[name]['expr']))
        return 1 if name in ('ret', 'mkt') else 0
    if kind == 'neg':
        return lookback(node[1])
    if kind == 'bin':
        return max(lookback(node[2]), lookback(node[3]))
    _, name, args, window = node
    return max(lookback(a) for a in args) + (window or 0)


# ---------------------------------------------------------------- panel

class Panel:
    """Aligned daily arrays, one per symbol, NaN where a symbol has no bar that session."""

    def __init__(self, universe, dates, times, symbols, fields, reference, stamp):
        self.universe, self.dates, self.times, self.symbols = universe, dates, times, symbols
        self.S, self.T = len(symbols), len(dates)
        self.open, self.high, self.low, self.close, self.volume = (fields[k] for k in ('open', 'high', 'low', 'close', 'volume'))
        self.reference = reference          # SPY open / close by date index
        self.stamp = stamp
        self.built = time.time()
        self.raw_close = fields.get('raw', self.close)      # as traded that day, before later splits
        self.cutoff = next((i for i, d in enumerate(dates) if d >= UNIVERSES[universe]['cutoff']), self.T)
        end = UNIVERSES[universe].get('end')                # returns from here on are never judged
        self.stop = next((i for i, d in enumerate(dates) if d >= end), self.T) if end else self.T
        self.min_names = UNIVERSES[universe]['min_names']
        self.derived = {}
        self.sampled = {}
        self._eligibility()

    def _eligibility(self):
        dollar = [array('d', map(operator.mul, c, v)) for c, v in zip(self.close, self.volume)]
        self.derived['dollar_volume'] = dollar
        average = self.traded = [rolling_sum(x, 20) for x in dollar]     # 20-day dollar volume
        S, T = self.S, self.T
        self.members = []           # tradable that day: price and liquidity filters
        self.eligible = []          # members with a next open to enter at
        for t in range(T):
            members = array('i', (s for s in range(S) if self.raw_close[s][t] >= MIN_PRICE
                                    and average[s][t] >= 20 * MIN_DOLLAR_VOLUME))
            self.members.append(members)
            nxt = t + 1
            self.eligible.append(array('i', (s for s in members if nxt < T and self.open[s][nxt] > 0))
                                 if nxt < T else array('i'))
        self.fwd = {}
        for h in HORIZONS:
            pad = array('d', repeat(NAN, min(T, h + 1)))
            self.fwd[h] = [array('d', map(_move, o[1:T - h], o[1 + h:])) + pad for o in self.open]
        ref = self.reference
        self.ref_fwd = {h: [ref['open'][t + 1 + h] / ref['open'][t + 1] - 1
                            if t + 1 + h < T and ref['open'][t + 1] > 0 and ref['open'][t + 1 + h] > 0 else NAN
                            for t in range(T)] for h in HORIZONS}

    def info(self):
        names = [len(m) for m in self.members]
        return dict(first=self.dates[0], last=self.dates[-1], sessions=self.T, symbols=self.S,
                    cutoff=self.dates[self.cutoff] if self.cutoff < self.T else None,
                    names_median=int(statistics.median(names)) if names else 0, stamp=self.stamp)


def _session(stamp):
    return dt.datetime.fromtimestamp(stamp, NY).date().isoformat()


def _stamp(db, universe):
    count, newest = db.execute("SELECT count(*), max(fetched) FROM cache WHERE key LIKE 'bars:%:1d%'").fetchone()
    return f'{universe}:{count}:{int(newest or 0)}'


def _cached(db, key):
    row = db.execute('SELECT payload FROM cache WHERE key=?', (key,)).fetchone()
    return market.unpack(row[0]) if row else None


def _splits(value):
    """[(time, ratio)] from the vendor's split events."""
    out = []
    for x in ((value.get('events') or {}).get('splits') or {}).values():
        try:
            ratio = float(x['numerator']) / float(x['denominator'])
            if ratio > 0:
                out.append((float(x['date']), ratio))
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            continue
    return out


def _long_bars(db, symbol):
    """(bars, splits): the long history brought up to date with the scan's recent bars when both line up."""
    long = _cached(db, 'bars:%s:1d:long' % symbol)
    recent = _cached(db, 'bars:%s:1d' % symbol)
    if not long:
        return (recent['bars'], _splits(recent)) if recent else None
    bars = long['bars']
    if recent and recent['bars'][-1]['time'] > bars[-1]['time']:
        try:
            merged = market.extend(bars, recent['bars'], market.LONG_KEEP['us']['1d'])
        except ValueError:
            merged = None
        if merged:
            return merged, _splits(dict(events=market.merge_events(long.get('events'), recent.get('events'))))
    return bars, _splits(long)      # a split since the download: usable alone, backfill.py fetches it again


def _early_bars(db, symbol):
    """(bars, splits) for 2009-2016; prices are adjusted for every split since, so later splits are needed too."""
    old = _cached(db, 'bars:%s:1d:old' % symbol)
    if not old:
        return None
    later = _cached(db, 'bars:%s:1d:long' % symbol) or {}
    return old['bars'], _splits(dict(events=market.merge_events(old.get('events'), later.get('events'))))


def _sources(db, universe):
    """(symbol, bars, splits) one symbol at a time, so only one symbol's bar dicts are in memory."""
    if universe == 'pool':
        symbols = POOL_STOCKS
    else:
        directory = market.peek('directory:v2:us') or {}
        stocks = {x['symbol'] for x in directory.get('items', [])
                  if x.get('asset') == 'stock' and not listing.excluded(x.get('name'))}
        pattern = {'us': 'bars:%:1d', 'us10': 'bars:%:1d:long', 'old': 'bars:%:1d:old'}[universe]
        keys = db.execute('SELECT key FROM cache WHERE key LIKE ?', (pattern,)).fetchall()
        symbols = [s for s in (k.split(':')[1] for k, in keys) if s in stocks]
    for symbol in symbols:
        try:
            found = (_early_bars if universe == 'old' else _long_bars)(db, symbol)
        except (ValueError, KeyError, TypeError):
            continue
        if found:
            yield (symbol, *found)


FIELD_NAMES = ('open', 'high', 'low', 'close', 'volume')


def build_panel(universe, now=None, db=None):
    """Panel from the cache only. Sessions follow SPY; the last unfinished session is left out."""
    now = now or time.time()
    own = db is None
    db = db or market.db()
    try:
        stamp = _stamp(db, universe)
        reference = (_early_bars if universe == 'old' else _long_bars)(db, 'SPY')
        if not reference:
            raise ValueError('缓存里没有 SPY 日线，先打开一次市场总览或运行扫描')
        start = UNIVERSES[universe].get('start', '')
        done = [b for b in reference[0] if market.bar_end(b['time'], '1d', False) <= now and _session(b['time']) >= start]
        dates = [_session(b['time']) for b in done]
        times = [b['time'] for b in done]
        index = {d: i for i, d in enumerate(dates)}
        position = {}               # bar time -> date index; most symbols share the same times
        T = len(dates)
        counts = [0] * T
        collected = []
        for symbol, bars, splits in _sources(db, universe):
            arrays = [array('d', repeat(NAN, T)) for _ in FIELD_NAMES]
            raw = array('d', repeat(NAN, T)) if splits else None
            seen = 0
            for b in bars:
                when = b['time']
                if when not in position:
                    position[when] = index.get(_session(when))
                i = position[when]
                if i is None:
                    continue
                try:
                    values = [float(b[k]) for k in FIELD_NAMES]
                except (KeyError, TypeError, ValueError):
                    continue
                o, h, l, c, v = values
                if not (o > 0 and h > 0 and l > 0 and c > 0 and v > 0 and h >= l):
                    continue
                for a, x in zip(arrays, values):
                    a[i] = x
                if splits:
                    raw[i] = c * math.prod(ratio for at, ratio in splits if at > when)
                counts[i] += 1
                seen += 1
            if seen >= 2:
                collected.append((symbol, arrays, raw))
            del bars
    finally:
        if own:
            db.close()
    # The scan refreshes symbols on different days; end where at least half the panel has a bar.
    peak = max(counts) if counts else 0
    end = max((i for i, n in enumerate(counts) if n >= peak / 2), default=-1) + 1
    if end < 120:
        raise ValueError('缓存里的日线太少，至少要 120 个交易日；先在机会雷达运行一次全组扫描')
    dates, times = dates[:end], times[:end]
    ref_by_date = {_session(b['time']): b for b in done}
    reference = dict(open=[float(ref_by_date[d]['open']) for d in dates],
                     close=[float(ref_by_date[d]['close']) for d in dates])
    # Leave out symbols that never pass the price and liquidity filters; they never enter a cross-section.
    symbols, fields = [], {k: [] for k in FIELD_NAMES + ('raw',)}
    collected.sort(key=lambda x: x[0], reverse=True)
    while collected:                # consumed one by one: the untrimmed copy is freed right away
        symbol, arrays, raw = collected.pop()
        arrays = [a[:end] for a in arrays]
        c, v = arrays[3], arrays[4]
        raw = raw[:end] if raw else c
        average = rolling_sum(array('d', map(operator.mul, c, v)), 20)
        if any(x >= MIN_PRICE and a >= 20 * MIN_DOLLAR_VOLUME for x, a in zip(raw, average)):
            symbols.append(symbol)
            fields['raw'].append(raw)
            for k, a in zip(FIELD_NAMES, arrays):
                fields[k].append(a)
    return Panel(universe, dates, times, symbols, fields, reference, stamp)


def get_panel(universe, progress=lambda text: None):
    with closing(market.db()) as db:
        stamp = _stamp(db, universe)
        with _PANEL_LOCK:
            cached = _PANELS.get(universe)
            if cached and cached.stamp == stamp and time.time() - cached.built < 6 * 3600:
                cached.built = time.time()
                return cached
        progress('读取缓存日线')
        panel = build_panel(universe, db=db)
    with _PANEL_LOCK:
        _PANELS[universe] = panel
    return panel


def _forget(universe, built):
    with _PANEL_LOCK:
        panel = _PANELS.get(universe)
        if panel and panel.built <= built:
            del _PANELS[universe]


# ---------------------------------------------------------------- series operations

def _move(entry, exit_):
    return exit_ / entry - 1 if entry > 0 and exit_ > 0 else NAN


def _div(x, y):
    if not y:
        return NAN
    r = x / y
    return r if -1e300 < r < 1e300 else NAN


def _log(x):
    return math.log(x) if x > 0 else NAN


def _sqrt(x):
    return math.sqrt(x) if x >= 0 else NAN


def _sign(x):
    return 1.0 if x > 0 else -1.0 if x < 0 else 0.0 if x == 0 else NAN


def _max(x, y):
    return NAN if x != x or y != y else (x if x >= y else y)


def _min(x, y):
    return NAN if x != x or y != y else (x if x <= y else y)


BINARY = {'+': operator.add, '-': operator.sub, '*': operator.mul, '/': _div}
UNARY = {'abs': abs, 'log': _log, 'sqrt': _sqrt, 'sign': _sign}


def _zip(fn, a, b):
    if isinstance(a, float) and isinstance(b, float):
        return fn(a, b)
    if isinstance(a, float):
        return [array('d', map(fn, repeat(a, len(y)), y)) for y in b]
    if isinstance(b, float):
        return [array('d', map(fn, x, repeat(b, len(x)))) for x in a]
    return [array('d', map(fn, x, y)) for x, y in zip(a, b)]


def delay(a, n):
    if n >= len(a):
        return array('d', repeat(NAN, len(a)))
    return array('d', repeat(NAN, n)) + a[:len(a) - n]


def rolling_sum(a, n):
    """Sum of the last n values; NaN while the window holds a missing value."""
    out = array('d', repeat(NAN, len(a)))
    total, bad = 0.0, 0
    for i, v in enumerate(a):
        if isfinite(v):
            total += v
        else:
            bad += 1
        if i >= n:
            w = a[i - n]
            if isfinite(w):
                total -= w
            else:
                bad -= 1
        if i >= n - 1 and not bad:
            out[i] = total
    return out


def rolling_std(a, n):
    out = array('d', repeat(NAN, len(a)))
    total = squares = 0.0
    bad = 0
    for i, v in enumerate(a):
        if isfinite(v):
            total += v
            squares += v * v
        else:
            bad += 1
        if i >= n:
            w = a[i - n]
            if isfinite(w):
                total -= w
                squares -= w * w
            else:
                bad -= 1
        if i >= n - 1 and not bad:
            var = (squares - total * total / n) / (n - 1)
            out[i] = math.sqrt(var) if var > 0 else 0.0
    return out


def rolling_extreme(a, n, largest=True):
    out = array('d', repeat(NAN, len(a)))
    window = deque()
    last_bad = -1
    for i, v in enumerate(a):
        if not isfinite(v):
            last_bad = i
            window.clear()
            continue
        if largest:
            while window and a[window[-1]] <= v:
                window.pop()
        else:
            while window and a[window[-1]] >= v:
                window.pop()
        window.append(i)
        if window[0] <= i - n:
            window.popleft()
        if i - last_bad >= n:
            out[i] = a[window[0]]
    return out


def rolling_corr(x, y, n, slope=False):
    """Correlation over n sessions; with slope=True the regression slope of x on y."""
    out = array('d', repeat(NAN, len(x)))
    sx = sy = sxx = syy = sxy = 0.0
    bad = 0
    for i in range(len(x)):
        u, v = x[i], y[i]
        if isfinite(u) and isfinite(v):
            sx += u; sy += v; sxx += u * u; syy += v * v; sxy += u * v
        else:
            bad += 1
        if i >= n:
            p, q = x[i - n], y[i - n]
            if isfinite(p) and isfinite(q):
                sx -= p; sy -= q; sxx -= p * p; syy -= q * q; sxy -= p * q
            else:
                bad -= 1
        if i >= n - 1 and not bad:
            vx, vy = n * sxx - sx * sx, n * syy - sy * sy
            if vx > 1e-12 * (abs(n * sxx) + 1) and vy > 1e-12 * (abs(n * syy) + 1):
                cov = n * sxy - sx * sy
                out[i] = cov / vy if slope else max(-1.0, min(1.0, cov / math.sqrt(vx * vy)))
    return out


def average_ranks(values):
    """Ranks 0..n-1, ties share their average rank."""
    n = len(values)
    order = sorted(range(n), key=values.__getitem__)
    out = [0.0] * n
    i = 0
    while i < n:
        j = i + 1
        v = values[order[i]]
        while j < n and values[order[j]] == v:
            j += 1
        r = (i + j - 1) / 2
        for k in range(i, j):
            out[order[k]] = r
        i = j
    return out


def correlation(x, y):
    n = len(x)
    if n < 3:
        return None
    mx, my = sum(x) / n, sum(y) / n
    sxy = sxx = syy = 0.0
    for a, b in zip(x, y):
        a -= mx
        b -= my
        sxy += a * b
        sxx += a * a
        syy += b * b
    if sxx <= 0 or syy <= 0:
        return None
    return sxy / math.sqrt(sxx * syy)


def newey_west_t(values, lags):
    """t of the mean with a Newey-West standard error: overlapping h-day windows make daily ICs correlated."""
    n = len(values)
    if n < 3:
        return None
    mean = sum(values) / n
    d = [v - mean for v in values]
    var = sum(x * x for x in d) / n
    for k in range(1, min(lags, n - 1) + 1):
        var += 2 * (1 - k / (lags + 1)) * sum(d[i] * d[i - k] for i in range(k, n)) / n
    if var <= 0:
        return None
    return mean / math.sqrt(var / n)


def ic_t(ics, horizon):
    """Lags of twice the window: at one window, random but slow-moving scores came out 16-28% too significant
    (docs/experiments/factor_placebo.py)."""
    return newey_west_t(ics, max(2 * horizon, 5))


def rank_ic(x, y):
    return correlation(average_ranks(x), average_ranks(y))


class Context:
    """Evaluates parsed expressions on a panel; named variables are computed once per context."""

    def __init__(self, panel, progress=lambda text: None):
        self.panel = panel
        self.cache = {}
        self.progress = progress

    def var(self, name):
        p = self.panel
        if name in ('open', 'high', 'low', 'close', 'volume'):
            return getattr(p, name)
        if name == 'ret':
            if 'ret' not in p.derived:
                p.derived['ret'] = [array('d', (r - 1 for r in map(_div, c, delay(c, 1)))) for c in p.close]
            return p.derived['ret']
        if name == 'dollar_volume':
            return p.derived['dollar_volume']
        if name == 'mkt':           # one shared array: the market return is the same for every stock
            if 'mkt' not in p.derived:
                c = array('d', p.reference['close'])
                p.derived['mkt'] = [array('d', (r - 1 for r in map(_div, c, delay(c, 1))))] * p.S
            return p.derived['mkt']
        if name in company_facts.FIELDS:
            if name not in p.derived:
                self.progress('读取财报数据')
                p.derived[name] = company_facts.arrays(p, name)
            return p.derived[name]
        if name in self.cache:
            return self.cache[name]
        spec = BY_ID[name]
        if 'strategy' in spec:
            key = 'score:' + spec['strategy']
            if key not in p.derived:
                self.progress('计算' + spec['name'])
                p.derived[key] = strategy_scores(p, spec['strategy'])
            value = p.derived[key]
        else:
            value = self.run(parse(spec['expr']))
        self.cache[name] = value
        return value

    def run(self, node):
        kind = node[0]
        if kind == 'num':
            return node[1]
        if kind == 'var':
            return self.var(node[1])
        if kind == 'neg':
            value = self.run(node[1])
            return -value if isinstance(value, float) else [array('d', map(operator.neg, x)) for x in value]
        if kind == 'bin':
            return _zip(BINARY[node[1]], self.run(node[2]), self.run(node[3]))
        _, name, args, n = node
        values = [self.run(a) for a in args]
        x = values[0]
        if name in UNARY:
            fn = UNARY[name]
            return fn(x) if isinstance(x, float) else [array('d', map(fn, a)) for a in x]
        if name in ('max', 'min'):
            return _zip(_max if name == 'max' else _min, x, values[1])
        if name == 'delay':
            return [delay(a, n) for a in x]
        if name == 'delta':
            return [array('d', map(operator.sub, a, delay(a, n))) for a in x]
        if name == 'pct_change':
            return [array('d', (r - 1 for r in map(_div, a, delay(a, n)))) for a in x]
        if name == 'ts_sum':
            return [rolling_sum(a, n) for a in x]
        if name == 'ts_mean':
            return [array('d', (v / n for v in rolling_sum(a, n))) for a in x]
        if name == 'ts_std':
            return [rolling_std(a, n) for a in x]
        if name == 'ts_zscore':
            out = []
            for a in x:
                mean = rolling_sum(a, n)
                std = rolling_std(a, n)
                out.append(array('d', (_div(v - m / n, s) for v, m, s in zip(a, mean, std))))
            return out
        if name in ('ts_max', 'ts_min'):
            return [rolling_extreme(a, n, name == 'ts_max') for a in x]
        if name == 'ts_corr':
            return [rolling_corr(a, b, n) for a, b in zip(x, values[1])]
        if name == 'ts_beta':
            return [rolling_corr(a, b, n, slope=True) for a, b in zip(x, values[1])]
        if name in ('rank', 'zscore'):
            return cross_section(self.panel, x, name)
        raise ValueError('不支持的函数：' + name)


def cross_section(panel, series, how):
    """rank: average-rank percentile among the day's tradable stocks; zscore: (x − mean) ÷ std."""
    out = [array('d', repeat(NAN, panel.T)) for _ in range(panel.S)]
    for t in range(panel.T):
        pairs = [(s, series[s][t]) for s in panel.members[t]]
        pairs = [(s, v) for s, v in pairs if isfinite(v)]
        n = len(pairs)
        if n < 2:
            continue
        values = [v for _, v in pairs]
        if how == 'rank':
            ranks = average_ranks(values)
            for (s, _), r in zip(pairs, ranks):
                out[s][t] = r / (n - 1)
        else:
            mean = sum(values) / n
            std = math.sqrt(sum((v - mean) ** 2 for v in values) / n)
            if std > 0:
                for s, v in pairs:
                    out[s][t] = (v - mean) / std
    return out


def strategy_scores(panel, strategy):
    """The platform's medium-horizon rule score per session, from the same bars the panel holds."""
    import replay  # the scoring helpers live with the replay; imported late to keep this module light
    out = []
    position = {d: i for i, d in enumerate(panel.dates)}
    for s in range(panel.S):
        a = array('d', repeat(NAN, panel.T))
        bars = [dict(time=panel.times[t], open=panel.open[s][t], high=panel.high[s][t], low=panel.low[s][t],
                     close=panel.close[s][t], volume=panel.volume[s][t])
                for t in range(panel.T) if panel.close[s][t] > 0]
        if len(bars) > 80:
            for day, score in replay.indices_by_date(bars, strategy).items():
                i = position.get(day)
                if i is not None and isfinite(score):
                    a[i] = float(score)
        out.append(a)
    return out


# ---------------------------------------------------------------- evaluation

def _clean(x, digits=6):
    if x is None or not isinstance(x, (int, float)) or not isfinite(x):
        return None
    return round(x, digits)


def _drawdown(curve):
    peak, worst = 1.0, 0.0
    for v in curve:
        peak = max(peak, v)
        worst = min(worst, v / peak - 1)
    return -worst


def _annual(curve, periods, per_year):
    if not periods or not curve or curve[-1] <= 0:
        return None
    return curve[-1] ** (per_year / periods) - 1


def analyse(panel, f, horizon, progress=lambda text: None):
    """Daily cross-sections of factor f against forward returns, split into development and holdout."""
    T, cutoff, least = panel.T, panel.cutoff, panel.min_names
    base = [[s for s in panel.eligible[t] if isfinite(f[s][t])] for t in range(T)]
    daily = {}
    for h in HORIZONS:
        progress(f'{h} 日收益的截面')
        fw = panel.fwd[h]
        rows = {}
        for t in range(panel.stop - 1 - h):
            xs, ys, ss = [], [], []
            for s in base[t]:
                r = fw[s][t]
                if r == r:
                    xs.append(f[s][t])
                    ys.append(r)
                    ss.append(s)
            n = len(xs)
            if n < least:
                continue
            rx = average_ranks(xs)
            ic = correlation(rx, average_ranks(ys))
            if ic is None:
                continue
            row = dict(ic=ic, n=n)
            if h == horizon:
                sums, counts, top, bottom = [0.0] * 5, [0] * 5, [], []
                for r, y, s in zip(rx, ys, ss):
                    g = min(4, int(r * 5 / n))
                    sums[g] += y
                    counts[g] += 1
                    if g == 4:
                        top.append(s)
                    elif g == 0:
                        bottom.append(s)
                if all(counts):
                    row.update(groups=[a / c for a, c in zip(sums, counts)], ew=sum(ys) / n,
                               top=top, bottom=bottom)
            rows[t] = row
        daily[h] = rows

    def block(h, holdout):
        rows = daily[h]
        if holdout:
            return [t for t in sorted(rows) if t >= cutoff]
        return [t for t in sorted(rows) if t + 1 + h < cutoff]

    def summary(holdout):
        dates = block(horizon, holdout)
        rows = daily[horizon]
        if not dates:
            return None
        ics = [rows[t]['ic'] for t in dates]
        mean = statistics.mean(ics)
        sd = statistics.stdev(ics) if len(ics) > 1 else None
        independent = len(dates) // horizon
        t_stat = ic_t(ics, horizon)
        grouped = [t for t in dates if 'groups' in rows[t]]
        quintiles = [statistics.mean(rows[t]['groups'][g] - rows[t]['ew'] for t in grouped) for g in range(5)] if grouped else None
        mono = correlation(list(range(5)), average_ranks(quintiles)) if quintiles else None
        # Non-overlapping rebalances: hold the top quintile from the next open for `horizon` sessions.
        top_curve, ew_curve, spy_curve, ls, turnover, points = [1.0], [1.0], [1.0], [], [], []
        previous = None
        t = grouped[0] if grouped else None
        last = grouped[-1] if grouped else -1
        while t is not None and t <= last:
            row = rows.get(t)
            if row and 'groups' in row:
                members = set(row['top'])
                fw = panel.fwd[horizon]
                gross = statistics.mean(fw[s][t] for s in members)
                changed = 1.0 if previous is None else 1 - len(members & previous) / len(members)
                if previous is not None:
                    turnover.append(changed)
                cost = (changed if previous is None else 2 * changed) * COST_BPS / 1e4
                top_curve.append(top_curve[-1] * (1 + gross - cost))
                ew_curve.append(ew_curve[-1] * (1 + row['ew']))
                spy = panel.ref_fwd[horizon][t]
                spy_curve.append(spy_curve[-1] * (1 + (spy if isfinite(spy) else 0.0)))
                ls.append(row['groups'][4] - row['groups'][0])
                points.append(dict(date=panel.dates[t], top=_clean(top_curve[-1]), ew=_clean(ew_curve[-1]),
                                   spy=_clean(spy_curve[-1])))
                previous = members
                t += horizon
            else:
                t += 1
        periods = len(points)
        per_year = 252 / horizon
        names = [rows[t]['n'] for t in dates]
        return dict(
            first=panel.dates[dates[0]], last=panel.dates[dates[-1]], dates=len(dates), independent=independent,
            names=int(statistics.median(names)), ic_mean=_clean(mean), ic_std=_clean(sd),
            icir=_clean(mean / sd) if sd else None, t=_clean(t_stat, 3),
            positive=_clean(sum(1 for x in ics if x > 0) / len(ics), 4),
            quintiles=[_clean(q * 1e4, 2) for q in quintiles] if quintiles else None, monotonic=_clean(mono, 3),
            periods=periods, top_annual=_clean(_annual(top_curve, periods, per_year)),
            ew_annual=_clean(_annual(ew_curve, periods, per_year)), spy_annual=_clean(_annual(spy_curve, periods, per_year)),
            top_drawdown=_clean(_drawdown(top_curve)), ew_drawdown=_clean(_drawdown(ew_curve)),
            long_short=_clean(statistics.mean(ls) * 1e4, 2) if ls else None,
            turnover=_clean(statistics.mean(turnover), 4) if turnover else None, equity=points)

    def by_horizon(holdout):
        out = {}
        for h in HORIZONS:
            dates = block(h, holdout)
            if not dates:
                continue
            ics = [daily[h][t]['ic'] for t in dates]
            out[str(h)] = dict(ic_mean=_clean(statistics.mean(ics)), t=_clean(ic_t(ics, h), 3),
                               independent=len(dates) // h)
        return out

    progress('衰减与稳定性')
    sampled = [t for t in range(0, T) if t % SAMPLE_EVERY == 0]
    dev_sampled = [t for t in sampled if t + 2 + LAGS[-1] < cutoff and len(base[t]) >= least]
    # Decay uses every development date: sampling every 5th date makes lags 0, 5, 10 and 20 land on
    # the same weekdays and share their target days.
    sums, counts_ = [0.0] * len(LAGS), [0] * len(LAGS)
    fw1 = panel.fwd[1]
    for t in range(T):
        if t + 2 + LAGS[-1] >= cutoff or len(base[t]) < least:
            continue
        members = base[t]
        ranks = average_ranks([f[s][t] for s in members])
        for j, k in enumerate(LAGS):
            xs, ys = [], []
            for s, r in zip(members, ranks):
                y = fw1[s][t + k]
                if y == y:
                    xs.append(r)
                    ys.append(y)
            if len(xs) >= least:
                ic = correlation(xs, average_ranks(ys))
                if ic is not None:
                    sums[j] += ic
                    counts_[j] += 1
    decay = [dict(lag=k, ic=_clean(sums[j] / counts_[j]) if counts_[j] else None) for j, k in enumerate(LAGS)]
    stability = []
    for t in dev_sampled:
        if t < horizon:
            continue
        xs, ys = [], []
        for s in base[t]:
            v = f[s][t - horizon]
            if isfinite(v):
                xs.append(f[s][t])
                ys.append(v)
        if len(xs) >= least:
            r = rank_ic(xs, ys)
            if r is not None:
                stability.append(r)
    series = [dict(date=panel.dates[t], ic=_clean(daily[horizon][t]['ic'], 5), holdout=t >= cutoff)
              for t in sorted(daily[horizon])]
    last = T - 1
    latest = [(f[s][last], s) for s in panel.members[last] if isfinite(f[s][last])]
    latest.sort(reverse=True)
    pick = lambda items: [dict(symbol=panel.symbols[s], value=_clean(v, 6), close=_clean(panel.close[s][last], 2))
                          for v, s in items]
    return dict(
        horizon=horizon, development=summary(False), holdout=summary(True),
        horizons=dict(development=by_horizon(False), holdout=by_horizon(True)),
        decay=decay, stability=_clean(statistics.mean(stability), 4) if stability else None, ic_series=series,
        latest=dict(date=panel.dates[last], names=len(latest), top=pick(latest[:LIST_SIZE]),
                    bottom=pick(latest[::-1][:LIST_SIZE])) if latest else None)


def sampled_ranks(panel, f):
    """Percentile ranks on every 5th development date, kept to compare factors with each other."""
    out = {}
    for t in range(0, panel.cutoff, SAMPLE_EVERY):
        pairs = [(s, f[s][t]) for s in panel.eligible[t] if isfinite(f[s][t])]
        if len(pairs) < panel.min_names:
            continue
        ranks = average_ranks([v for _, v in pairs])
        a = array('f', repeat(NAN, panel.S))
        for (s, _), r in zip(pairs, ranks):
            a[s] = r / (len(pairs) - 1)
        out[t] = a
    return out


def mean_correlation(a, b):
    values = []
    for t, x in a.items():
        y = b.get(t)
        if y is None:
            continue
        xs, ys = [], []
        for u, v in zip(x, y):
            if u == u and v == v:
                xs.append(u)
                ys.append(v)
        if len(xs) >= 30:
            r = correlation(xs, ys)
            if r is not None:
                values.append(r)
    return statistics.mean(values) if values else None


# ---------------------------------------------------------------- ledger and verdicts

def init():
    with closing(market.db()) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS factor_trials(id TEXT PRIMARY KEY, universe TEXT, key TEXT, '
                   'created REAL, payload TEXT, UNIQUE(universe, key))')


def _read(payload):
    """A recorded try, with its t restated by the current formula so old and new tries face the same bar."""
    trial = json.loads(payload)
    result, horizon = trial.get('result') or {}, trial['horizon']
    for name in ('development', 'holdout'):
        part = result.get(name)
        if part and part.get('first'):
            ics = [p['ic'] for p in result['ic_series'] if p['ic'] is not None and part['first'] <= p['date'] <= part['last']]
            part['t'] = _clean(ic_t(ics, horizon), 3)
            result['horizons'][name][str(horizon)]['t'] = part['t']
    return trial


def _rows(universe):
    with closing(market.db()) as db:
        return [_read(r[0]) for r in db.execute(
            'SELECT payload FROM factor_trials WHERE universe=? ORDER BY created', (universe,))]


def threshold(count):
    """Two-sided 5% bar after a Bonferroni correction for `count` tries."""
    count = max(1, count)
    return statistics.NormalDist().inv_cdf(1 - 0.05 / (2 * count))


def evidence_bar(count, historic=False):
    """t needed to pass. A re-test of named factors on untouched years only pays for its own tries."""
    return threshold(count) if historic else max(NEW_FACTOR_T, threshold(count))


def robustness(dev, horizon):
    """Yearly lead of the top quintile over equal weight (log): at COST_MARGIN times the cost, and without its best block."""
    points = dev.get('equity') or []
    if len(points) < 2 * BLOCKS or dev.get('turnover') is None or any(not (p['top'] > 0 and p['ew'] > 0) for p in points):
        return None, None
    levels = [0.0] + [math.log(p['top'] / p['ew']) for p in points]
    per_year, n = 252 / horizon, len(points)
    dear = levels[-1] / n - (COST_MARGIN - 1) * 2 * dev['turnover'] * COST_BPS / 1e4
    edges = [n * k // BLOCKS for k in range(BLOCKS + 1)]
    k = max(range(BLOCKS), key=lambda k: levels[edges[k + 1]] - levels[edges[k]])
    rest = levels[-1] - (levels[edges[k + 1]] - levels[edges[k]])
    return dear * per_year, rest / (n - (edges[k + 1] - edges[k])) * per_year


def counts(universe):
    rows = _rows(universe)
    return len(rows), sum(1 for r in rows if r.get('holdout_opened'))


def judge(trial, tried, opened, historic=False):
    dev = (trial.get('result') or {}).get('development')
    bar = evidence_bar(tried, historic)
    if not dev or dev.get('independent', 0) < MIN_PERIODS or dev.get('t') is None:
        n = dev.get('independent', 0) if dev else 0
        return dict(state='insufficient', bar=_clean(bar, 3), checks=[
            dict(label=f'开发期不重叠样本 ≥ {MIN_PERIODS} 期', ok=False, detail=f'只有 {n} 期')])
    dear, rest = robustness(dev, trial['horizon'])
    signed = lambda x: '—' if x is None else f'{x * 100:+.1f}% / 年'
    # 80% power: a true IC this large would clear the bar four times out of five.
    visible = f"；这份样本能稳定测出的 IC 约 ≥ {(bar + .84) * abs(dev['ic_mean'] / dev['t']):.3f}" if dev['t'] and dev['ic_mean'] else ''
    checks = [
        dict(label='方向为正：IC 均值 > 0', ok=(dev['ic_mean'] or 0) > 0,
             detail=f"IC {dev['ic_mean']:+.4f}" + ('；为负时取负号再试，会计入一次尝试' if (dev['ic_mean'] or 0) <= 0 else '')),
        dict(label=f'显著：t ≥ {bar:.2f}（已试 {tried} 个）', ok=dev['t'] >= bar,
             detail=f"t = {dev['t']:.2f}（Newey-West）{visible}"),
        dict(label=f'五组单调：秩相关 ≥ {MONOTONIC}', ok=(dev['monotonic'] or -1) >= MONOTONIC,
             detail=f"{dev['monotonic']:.2f}" if dev['monotonic'] is not None else '—'),
        dict(label=f'扣成本后 Top 组跑赢等权（单边 {COST_BPS} bps）',
             ok=dev['top_annual'] is not None and dev['ew_annual'] is not None and dev['top_annual'] > dev['ew_annual'],
             detail=f"{(dev['top_annual'] or 0) * 100:+.1f}% 对 {(dev['ew_annual'] or 0) * 100:+.1f}%"),
        dict(label=f'留有余地：成本按 {COST_MARGIN} 倍算，Top 组仍跑赢等权', ok=dear is not None and dear > 0, detail=f'领先 {signed(dear)}'),
        dict(label='不靠一段行情：去掉最好的五分之一时间，Top 组仍跑赢等权', ok=rest is not None and rest > 0, detail=f'其余时间领先 {signed(rest)}'),
    ]
    state = 'pass' if all(c['ok'] for c in checks) else 'fail'
    out = dict(state=state, bar=_clean(bar, 3), checks=checks)
    hold = (trial.get('result') or {}).get('holdout')
    if state == 'pass' and trial.get('holdout_opened') and hold:
        bar_h = threshold(opened)
        hold_checks = [
            dict(label=f'方向不变且显著：t ≥ {bar_h:.2f}（已打开 {opened} 次）',
                 ok=(hold['ic_mean'] or 0) > 0 and hold['t'] is not None and hold['t'] >= bar_h,
                 detail=f"IC {(hold['ic_mean'] or 0):+.4f} · t = {hold['t'] if hold['t'] is not None else '—'}"),
            dict(label='扣成本后 Top 组跑赢等权',
                 ok=hold['top_annual'] is not None and hold['ew_annual'] is not None and hold['top_annual'] > hold['ew_annual'],
                 detail=f"{(hold['top_annual'] or 0) * 100:+.1f}% 对 {(hold['ew_annual'] or 0) * 100:+.1f}%"),
        ]
        out.update(holdout_state='confirmed' if all(c['ok'] for c in hold_checks) else 'rejected',
                   holdout_bar=_clean(bar_h, 3), holdout_checks=hold_checks)
    return out


def _brief(trial, tried, opened, historic=False):
    verdict = judge(trial, tried, opened, historic)
    dev = (trial.get('result') or {}).get('development') or {}
    return dict(id=trial['id'], name=trial['name'], expr=trial['expr'], text=trial.get('text') or trial['expr'],
                horizon=trial['horizon'], failed=[c['label'] for c in verdict['checks'] if not c['ok']], bar=verdict.get('bar'),
                builtin=trial.get('builtin'), created=trial['created'], updated=trial['updated'],
                runs=trial.get('runs', 1), state=verdict['state'], holdout_state=verdict.get('holdout_state'),
                holdout_opened=trial.get('holdout_opened'),
                ic_mean=dev.get('ic_mean'), t=dev.get('t'), icir=dev.get('icir'), monotonic=dev.get('monotonic'),
                top_annual=dev.get('top_annual'), ew_annual=dev.get('ew_annual'), turnover=dev.get('turnover'),
                independent=dev.get('independent'))


def _save(universe, key, trial):
    with closing(market.db()) as db, db:
        row = db.execute('SELECT id, payload FROM factor_trials WHERE universe=? AND key=?', (universe, key)).fetchone()
        if row:
            old = json.loads(row[1])
            trial.update(id=row[0], created=old['created'], holdout_opened=old.get('holdout_opened'),
                         runs=old.get('runs', 1) + 1, why=old.get('why') or trial.get('why'))     # the first reason stands
            db.execute('UPDATE factor_trials SET payload=? WHERE id=?', (json.dumps(trial, allow_nan=False), row[0]))
        else:
            trial.update(id=uuid.uuid4().hex[:12], created=trial['updated'], holdout_opened=None, runs=1)
            db.execute('INSERT INTO factor_trials VALUES(?,?,?,?,?)',
                       (trial['id'], universe, key, trial['created'], json.dumps(trial, allow_nan=False)))
    return trial['id']


def _load(ident):
    with closing(market.db()) as db:
        row = db.execute('SELECT universe, payload FROM factor_trials WHERE id=?', (str(ident),)).fetchone()
    if not row:
        raise ValueError('没有这条因子记录')
    return row[0], _read(row[1])


def overview(universe):
    if universe not in UNIVERSES:
        raise ValueError('未知因子样本')
    rows = _rows(universe)
    tried = len(rows)
    historic = bool(UNIVERSES[universe].get('historic'))
    opened = sum(1 for r in rows if r.get('holdout_opened'))
    built = {r['builtin']: r for r in rows if r.get('builtin') and r['horizon'] == DEFAULT_HORIZON}
    library = []
    for spec in LIBRARY:
        row = built.get(spec['id'])
        item = dict(id=spec['id'], name=spec['name'], expr=spec['expr'], note=spec['note'])
        if row:
            item.update(trial=_brief(row, tried, opened, historic))
        library.append(item)
    custom = sorted((r for r in rows if not r.get('builtin') or r['horizon'] != DEFAULT_HORIZON),
                    key=lambda r: r['updated'], reverse=True)
    data = max((r.get('data') for r in rows if r.get('data')), key=lambda d: d.get('last') or '', default=None)
    return dict(version=VERSION, universe=universe,
                universes={k: dict(label=v['label'], span=v['span'], cutoff=v['cutoff'], end=v.get('end'), note=v['note'],
                                  historic=bool(v.get('historic')))
                           for k, v in UNIVERSES.items()},
                horizons=HORIZONS, default_horizon=DEFAULT_HORIZON, cost_bps=COST_BPS, min_periods=MIN_PERIODS,
                tried=tried, opened=opened, bar=_clean(evidence_bar(tried, historic), 3),
                holdout_bar=_clean(threshold(max(1, opened)), 3), library=library,
                trials=[_brief(r, tried, opened, historic) for r in custom[:60]], data=data, job=status(), grammar=GRAMMAR,
                states=STATES)


def score_checks():
    """How the platform's own strategy scores fared as factors, for pages that rank by them."""
    from strategy import RULES
    found = {}
    for universe in ('us10', 'us', 'pool'):
        rows = _rows(universe)
        tried, opened = len(rows), sum(1 for r in rows if r.get('holdout_opened'))
        for row in rows:
            builtin = row.get('builtin') or ''
            if builtin.startswith('score_') and row['horizon'] == DEFAULT_HORIZON:
                brief = _brief(row, tried, opened, bool(UNIVERSES[universe].get('historic')))
                found.setdefault(builtin[len('score_'):], []).append(dict(
                    universe=universe, label=UNIVERSES[universe]['label'], span=UNIVERSES[universe]['span'],
                    horizon=row['horizon'], ic_mean=brief['ic_mean'], t=brief['t'], state=brief['state'],
                    bar=brief['bar'], updated=row['updated']))
    return dict(rule_horizon='medium', states=STATES,
                strategies={sid: found.get(base, []) for sid, base in RULES.items()})


def same_bets(universe, trial):
    """Earlier tries that win and lose on the same days: a new formula for an old bet, whatever its name."""
    series = lambda row: {p['date']: p['ic'] for p in row['result']['ic_series'] if not p['holdout'] and p['ic'] is not None}
    own, out = series(trial), []
    rows = _rows(universe)
    tried, opened = len(rows), sum(1 for r in rows if r.get('holdout_opened'))
    for row in rows:
        if row['id'] == trial['id'] or row['horizon'] != trial['horizon'] or row['created'] > trial['created']:
            continue
        other = series(row)
        days = own.keys() & other.keys()
        if len(days) < 60:
            continue
        r = correlation([own[d] for d in days], [other[d] for d in days])
        if r is not None and abs(r) >= SAME_BET:
            out.append(dict(id=row['id'], name=row['name'], corr=_clean(r, 2),
                            state=judge(row, tried, opened, bool(UNIVERSES[universe].get('historic')))['state']))
    return sorted(out, key=lambda x: -abs(x['corr']))[:3]


def trial_view(ident):
    universe, trial = _load(ident)
    tried, opened = counts(universe)
    historic = bool(UNIVERSES[universe].get('historic'))        # a past sample: no holdout, no ranking for today
    verdict = judge(trial, tried, opened, historic)
    out = dict(trial, verdict=verdict, universe=universe, historic=historic, same_bets=same_bets(universe, trial))
    result = dict(trial['result'])
    if not trial.get('holdout_opened'):
        result['holdout'] = None
        result['horizons'] = dict(result['horizons'], holdout=None)
        result['ic_series'] = [p for p in result['ic_series'] if not p['holdout']]
    if verdict['state'] != 'pass' or historic:
        result['latest'] = None
    out['result'] = result
    out['can_open'] = verdict['state'] == 'pass' and not trial.get('holdout_opened') and bool(trial['result'].get('holdout'))
    return out


def open_holdout(ident):
    universe, trial = _load(ident)
    if trial.get('holdout_opened'):
        return trial_view(ident)
    tried, opened = counts(universe)
    if judge(trial, tried, opened, bool(UNIVERSES[universe].get('historic')))['state'] != 'pass':
        raise ValueError('开发期没有通过，留出期保持锁定')
    if not trial['result'].get('holdout'):
        raise ValueError('留出期还没有数据')
    trial['holdout_opened'] = time.time()
    with closing(market.db()) as db, db:
        db.execute('UPDATE factor_trials SET payload=? WHERE id=?', (json.dumps(trial, allow_nan=False), trial['id']))
    return trial_view(ident)


# ---------------------------------------------------------------- jobs

def status():
    with LOCK:
        return dict(JOB) if JOB else None


def _update(**fields):
    with LOCK:
        JOB.update(fields)


def launch_evaluate(body):
    universe = body.get('universe')
    if universe not in UNIVERSES:
        raise ValueError('未知因子样本')
    text = str(body.get('expr') or '')
    node = parse(text)
    try:
        horizon = int(body.get('horizon') or DEFAULT_HORIZON)
    except (TypeError, ValueError):
        raise ValueError('判定周期无效') from None
    if horizon not in HORIZONS:
        raise ValueError('判定周期只能是 1、5、10、20 日')
    name = str(body.get('name') or '').strip()[:40]
    builtin = node[1] if node[0] == 'var' and node[1] in BY_ID else None
    if builtin:  # a bare library factor shares the library's ledger row
        spec = BY_ID[builtin]
        return _start(dict(kind='evaluate', universe=universe, key=builtin, expr=spec['expr'], text=spec['expr'],
                           horizon=horizon, name=spec['name'], builtin=builtin, note=spec['note']))
    expr = canonical(node)
    why = str(body.get('why') or '').strip()[:400]
    if len(why) < MIN_REASON and not any(r['expr'] == expr and r['horizon'] == horizon for r in _rows(universe)):
        raise ValueError(f'先写下理由（至少 {MIN_REASON} 个字）：谁在持续付这笔钱、为什么停不下来。看到结果后再想的理由不算')
    return _start(dict(kind='evaluate', universe=universe, key=expr, expr=expr, text=text.strip(), horizon=horizon,
                       name=name or expr, builtin=None, why=why or None))


def launch_library(body):
    universe = body.get('universe')
    if universe not in UNIVERSES:
        raise ValueError('未知因子样本')
    return _start(dict(kind='library', universe=universe))


def _start(spec):
    global JOB
    with LOCK:
        if JOB and JOB['state'] == 'running':
            raise ValueError('已有因子任务在运行，请等它结束')
        JOB = dict(id=uuid.uuid4().hex[:12], kind=spec['kind'], universe=spec['universe'], state='running',
                   done=0, total=len(LIBRARY) + 1 if spec['kind'] == 'library' else 3, current='准备', error=None,
                   result_id=None, started=time.time(), name=spec.get('name'))
        receipt = dict(JOB)
    threading.Thread(target=_run, args=(spec,), daemon=True, name='vernier-factors').start()
    return receipt


def _trial(panel, spec, result, lb):
    return dict(version=VERSION, name=spec['name'], expr=spec['expr'], text=spec.get('text') or spec['expr'],
                horizon=spec['horizon'], builtin=spec.get('builtin'), note=spec.get('note'), why=spec.get('why'), lookback=lb,
                updated=time.time(), data=panel.info(), cost_bps=COST_BPS, result=result)


def _correlations(panel, ranks, own):
    out = []
    for spec in LIBRARY:
        other = panel.sampled.get(spec['id'])
        if spec['id'] == own or other is None:
            continue
        r = mean_correlation(ranks, other)
        if r is not None:
            out.append(dict(id=spec['id'], name=spec['name'], corr=_clean(r, 3)))
    out.sort(key=lambda x: -abs(x['corr']))
    return out


def _run(spec):
    universe = spec['universe']
    panel = None
    try:
        progress = lambda text: _update(current=text)
        panel = get_panel(universe, progress)
        if spec['kind'] == 'library':
            ids = []
            for i, item in enumerate(LIBRARY):
                _update(current=item['name'], done=i)
                context = Context(panel, progress)
                node = ('var', item['id'])
                f = context.run(node)
                panel.sampled[item['id']] = sampled_ranks(panel, f)
                result = analyse(panel, f, DEFAULT_HORIZON)
                trial = _trial(panel, dict(item, expr=item['expr'], horizon=DEFAULT_HORIZON, builtin=item['id']),
                               result, lookback(node))
                ids.append((_save(universe, item['id'] + '|' + str(DEFAULT_HORIZON), trial), item['id']))
                del f, context
            _update(current='因子之间的相关性', done=len(LIBRARY))
            for ident, own in ids:
                _, trial = _load(ident)
                trial['correlations'] = _correlations(panel, panel.sampled[own], own)
                with closing(market.db()) as db, db:
                    db.execute('UPDATE factor_trials SET payload=? WHERE id=?', (json.dumps(trial, allow_nan=False), ident))
            _update(state='complete', current=None, done=len(LIBRARY) + 1)
        else:
            node = ('var', spec['builtin']) if spec.get('builtin') else parse(spec['text'])     # the stored form adds brackets and may exceed MAX_TEXT
            _update(current='计算因子值', done=0)
            f = Context(panel, progress).run(node)
            if isinstance(f, float):
                raise ValueError('因子不能是常数')
            _update(current='截面检验', done=1)
            result = analyse(panel, f, spec['horizon'], progress)
            _update(current='与因子库比较', done=2)
            ranks = sampled_ranks(panel, f)
            for item in LIBRARY:
                if item['id'] not in panel.sampled and 'strategy' not in item:
                    context = Context(panel)
                    panel.sampled[item['id']] = sampled_ranks(panel, context.run(parse(item['expr'])))
            trial = _trial(panel, spec, result, lookback(node))
            trial['correlations'] = _correlations(panel, ranks, spec.get('builtin'))
            ident = _save(universe, spec['key'] + '|' + str(spec['horizon']), trial)
            _update(state='complete', current=None, done=3, result_id=ident)
    except Exception as exc:  # report any failure on the page; the ledger keeps what was saved
        _update(state='error', current=None, error=f'{type(exc).__name__}: {exc}'[:300] if not isinstance(exc, ValueError) else str(exc))
    finally:
        if panel is not None:
            timer = threading.Timer(KEEP_PANEL, _forget, args=(universe, panel.built + 1))
            timer.daemon = True
            timer.start()


init()

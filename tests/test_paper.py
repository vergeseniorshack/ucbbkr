# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
import datetime as dt
import json
import math
from pathlib import Path
import random
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
import market
import paper
import strategy as s
from us_sessions import NY, bounds

DAYS = [d for d in (dt.date(2026, 1, 2) + dt.timedelta(days=k) for k in range(363)) if bounds(d)]


def at(day, hour, minute=0):
    return dt.datetime.combine(dt.date.fromisoformat(day), dt.time(hour, minute), NY)


def series(seed=5, scale=1.0):
    r, last, out = random.Random(seed), 100.0, []
    for i, day in enumerate(DAYS):
        op = last
        cl = max(5, op + math.sin(i / 8) * 1.6 + .1 + r.uniform(-1.5, 1.5))
        hi, lo = max(op, cl) + r.uniform(.2, 1.5), max(.5, min(op, cl) - r.uniform(.2, 1.5))
        out.append(dict(time=int(bounds(day)[0].timestamp()), open=op * scale, high=hi * scale, low=lo * scale,
                        close=cl * scale, volume=1e6))
        last = max(5, cl + r.uniform(-.8, .8))
    return out


def upto(bars, day):
    return [b for b in bars if dt.datetime.fromtimestamp(b['time'], NY).date().isoformat() <= day]


class PaperTests(unittest.TestCase):
    def test_open_plan_timestamp_distinguishes_forward_and_reconstructed_days(self):
        params, _ = paper.setup({})
        acc = dict(params=params, cash=params['capital'], positions={}, totals={'interest': 0},
                   equity=[], log=[], status='active')
        book = SimpleNamespace(spy={})
        for stamp in (at('2026-11-27', 14), at('2026-11-30', 10), None):
            plan = dict(created=stamp.timestamp() if stamp else None, entries=[], exits=[])
            paper.step(acc, book, '2026-11-30', '2026-11-27', plan)
        self.assertEqual([row['audit']['complete'] for row in acc['log']], [True, False, False])
        self.assertEqual([row['plan_before_open'] for row in acc['log']], [True, False, None])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = patch.object(market, 'DB', Path(self.tmp.name) / 'paper.sqlite')
        self.db.start()
        # Every advance reads the environment (VIX buckets of the display band); never the network here.
        self.env = patch.object(paper.regime, 'load', return_value=({}, {}))
        self.env.start()
        market.init()
        paper.init()

    def tearDown(self):
        self.env.stop()
        self.db.stop()
        self.tmp.cleanup()

    def account(self, pool, body, created, data):
        with patch.object(paper, 'POOLS', pool):
            acc = paper.create({'allocation': 'ranked', 'portfolio_risk_cap': 0, 'sector_cap': 0,
                                **body, 'pool': 'stock'}, now=created, start=False)
        return acc['id']

    def advance(self, ident, pool, now, data):
        loader = lambda _pool, target, fresh=(): ({k: upto(v, target.isoformat()) for k, v in data.items()}, {})
        with patch.object(paper, 'POOLS', pool):
            return paper.advance(ident, now, loader)

    def test_excursion_excludes_unknown_exit_day_prices_and_tracks_data_gaps(self):
        def candle(op, high, low, close):
            return dict(open=op,high=high,low=low,close=close,volume=100)
        bars={
            '2026-12-02':candle(100,110,96,105),
            '2026-12-04':candle(103,300,10,98),
        }
        book=SimpleNamespace(spy={}, bar=lambda symbol, day:bars.get(day))
        params, _ = paper.setup(dict(strategy='trend_runner',fee_bps=0,slippage_bps=0))
        pos=dict(symbol='AAA',group='测试',qty=1,entry=100.,entry_open=100.,entry_date='2026-12-02',
                 stop=90.,initial_stop=90.,target=None,cost=100.,risk=10.,held=0,last_close=105.)
        acc=dict(params=params, cash=4900., positions={'AAA':pos}, totals={'fees':0.,'interest':0.},
                 trades=[],equity=[],log=[],status='active')
        pending=dict(created=None,entries=[],exits=[])
        paper.step(acc,book,'2026-12-03','2026-12-02',pending)
        self.assertEqual(pos['excursion']['missing_sessions'],1)
        self.assertAlmostEqual(pos['excursion']['mae_pct'],4)
        self.assertAlmostEqual(pos['excursion']['mfe_pct'],10)
        paper.step(acc,book,'2026-12-04','2026-12-03',pending)
        trade=acc['trades'][0]
        self.assertEqual(trade['reason'],'stop_loss')
        self.assertTrue(trade['excursion']['partial_exit'])
        self.assertAlmostEqual(trade['excursion']['mae_pct'],10)
        self.assertAlmostEqual(trade['excursion']['mfe_pct'],10)
        self.assertEqual(trade['excursion']['missing_sessions'],1)

    def test_at_open_exit_ignores_the_rest_of_the_session(self):
        start='2026-12-03'
        day='2026-12-04'
        pos=dict(symbol='AAA',group='测试',qty=1,entry=100.,entry_open=100.,entry_date=start,
                 stop=90.,initial_stop=90.,target=None,cost=100.,risk=10.,held=0,last_close=105.,
                 excursion=paper.new_excursion())
        params, _ = paper.setup(dict(strategy='trend_runner',fee_bps=0,slippage_bps=0))
        acc=dict(params=params,cash=4900.,positions={'AAA':pos},totals={'fees':0.,'interest':0.},
                 trades=[],equity=[],log=[],status='active')
        candle=dict(open=104,high=200,low=20,close=99,volume=100)
        book=SimpleNamespace(spy={},bar=lambda symbol, stamp:candle if stamp==day else None)
        paper.step(acc,book,day,start,dict(entries=[],exits=[dict(symbol='AAA',reason='signal')]))
        trade,=acc['trades']
        self.assertEqual(trade['reason'],'signal')
        self.assertFalse(trade['excursion']['partial_exit'])
        self.assertEqual(trade['excursion']['mae_pct'],0)
        self.assertAlmostEqual(trade['excursion']['mfe_pct'],4)

    def test_calendar_anchor_and_settle(self):
        self.assertEqual(paper.opened_session(at('2026-11-29', 12)).isoformat(), '2026-11-27')
        self.assertEqual(paper.opened_session(at('2026-11-30', 8)).isoformat(), '2026-11-27')
        self.assertEqual(paper.opened_session(at('2026-11-30', 11)).isoformat(), '2026-11-30')
        self.assertEqual(paper.latest_settled(at('2026-11-30', 11)).isoformat(), '2026-11-27')
        self.assertEqual(paper.latest_settled(at('2026-11-30', 16, 50)).isoformat(), '2026-11-30')
        self.assertEqual([d.isoformat() for d in paper.sessions_between(dt.date(2026, 11, 25), dt.date(2026, 11, 30))],
                         ['2026-11-27', '2026-11-30'])

    def test_matches_backtest_fills_for_one_symbol(self):
        bars = series()
        pool = {'stock': {'AAA': '测试'}}
        data = {'SPY': series(9), 'AAA': bars}
        for rule in ('trend', 'trend_runner', 'breakout'):
            ident = self.account(pool, dict(strategy=rule), at('2026-04-01', 18), data)
            acc = self.advance(ident, pool, at('2026-12-30', 18), data)
            index = {dt.datetime.fromtimestamp(b['time'], NY).date().isoformat(): i for i, b in enumerate(bars)}
            ref = s.backtest(upto(bars, '2026-12-30'), 'medium', rule, capital=5000, start_index=index['2026-04-02'])
            day = lambda t: dt.datetime.fromtimestamp(t, NY).date().isoformat()
            want = [(day(t['entry_time']), day(t['exit_time']), round(t['entry'], 6), round(t['exit'], 6), round(t['pnl'], 6))
                    for t in ref['trades'] if t['reason'] != 'end_of_test']
            got = [(t['entry_date'], t['date'], round(t['entry'], 6), round(t['price'], 6), round(t['pnl'], 6))
                   for t in acc['trades'] if t['side'] == 'sell']
            self.assertGreaterEqual(len(want), 3, rule)
            self.assertEqual(got, want, rule)
            self.assertTrue(all(t['date'] > '2026-04-01' for t in acc['trades']))
            self.assertEqual(acc['pending']['asof'], '2026-12-30')
            self.assertEqual(acc['equity'][0], dict(date='2026-04-01', equity=5000, cash=5000, gross=0, positions=0,
                                                    benchmark=5000))

    def test_orders_wait_for_a_settled_close_and_stay_forward(self):
        pool = {'stock': {'AAA': '测试'}}
        data = {'SPY': series(9), 'AAA': series()}
        ident = self.account(pool, {}, at('2026-04-01', 11), data)
        acc = self.advance(ident, pool, at('2026-04-01', 11), data)
        self.assertIsNone(acc['pending'])
        self.assertIn('等待', acc['message'])
        acc = self.advance(ident, pool, at('2026-04-01', 17), data)
        self.assertEqual((acc['pending']['asof'], acc['last_processed'], acc['trades']), ('2026-04-01', '2026-04-01', []))
        acc = self.advance(ident, pool, at('2026-04-06', 18), data)
        self.assertEqual(acc['last_processed'], '2026-04-06')
        self.assertEqual([p['date'] for p in acc['equity']], ['2026-04-01', '2026-04-02', '2026-04-06'])  # Apr 3 is Good Friday

    def test_plan_carries_the_display_range_band(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from test_range_band import walk
        with patch.object(paper, 'POOLS', {'stock': {'AAA': '测试'}}):
            params, _ = paper.setup(dict(strategy='trend_runner'))
            book = paper.Book(dict(params=params, positions={}), {'AAA': walk(600)})
        days = list(book.tables['AAA']['index'])
        self.assertIsNone(book.range_for('AAA', days[100]))  # still warming up
        band = book.range_for('AAA', days[-1])
        self.assertEqual(set(band), {'hi', 'lo', 'vix'})
        self.assertTrue(band['lo'][0] < band['lo'][1] < band['lo'][2] and band['hi'][0] < band['hi'][1] < band['hi'][2])
        self.assertLess(band['lo'][1], band['hi'][1])  # pre-open quantiles of two variables may overlap at the edges
        for k in range(len(days) - 60, len(days)):
            plan = book.plan(days[k])
            self.assertTrue(all('range' in o for o in plan['entries'] + plan['exits']))
        book.show_range = False
        self.assertIsNone(book.range_for('AAA', days[-1]))

    def test_leverage_caps_gross_and_charges_interest(self):
        base = series(3)
        data = {'SPY': series(9), **{k: [dict(b, open=b['open'] * m, high=b['high'] * m, low=b['low'] * m, close=b['close'] * m)
                                         for b in base] for k, m in (('AAA', 1), ('BBB', 2), ('CCC', 3), ('DDD', 4))}}
        pool = {'stock': dict.fromkeys(('AAA', 'BBB', 'CCC', 'DDD'), '测试')}
        for lev in (1, 2):
            ident = self.account(pool, dict(strategy='trend_runner', risk_pct=3, position_cap=100, leverage=lev),
                                 at('2026-03-02', 18), data)
            acc = self.advance(ident, pool, at('2026-12-30', 18), data)
            ratio = max(p['gross'] / p['equity'] for p in acc['equity'])
            self.assertTrue(any(t['side'] == 'buy' for t in acc['trades']))
            if lev == 1:
                self.assertGreaterEqual(min(p['cash'] for p in acc['equity']), -1e-6)
                self.assertEqual(acc['totals']['interest'], 0)
            else:
                self.assertGreater(ratio, 1.05)
                self.assertGreater(acc['totals']['interest'], 0)
            # Opening exposure never exceeds the cap; closes may drift with prices.
            self.assertLess(ratio, lev * 1.25)

    def test_regime_mode_follows_the_environment(self):
        base = series(3)
        data = {'SPY': series(9), **{k: [dict(b, open=b['open'] * m, high=b['high'] * m, low=b['low'] * m, close=b['close'] * m)
                                         for b in base] for k, m in (('AAA', 1), ('BBB', 2), ('CCC', 3), ('DDD', 4))}}
        pool = {'stock': dict.fromkeys(('AAA', 'BBB', 'CCC', 'DDD'), '测试')}
        body = dict(strategy='trend_runner', risk_pct=3, position_cap=100)
        with self.assertRaises(ValueError):
            paper.setup(dict(leverage_mode='regime', leverage=1))
        rising = [dict(b, open=100 * 1.002 ** i, high=100 * 1.002 ** i, low=100 * 1.002 ** i, close=100 * 1.002 ** i)
                  for i, b in enumerate(series())]
        flat = lambda v: [dict(b, open=v, high=v, low=v, close=v, volume=0) for b in rising]

        def run(env_bars, **extra):
            ident = self.account(pool, dict(body, **extra), at('2026-03-02', 18), data)
            with patch.object(paper.regime, 'load', return_value=(env_bars, {})):
                return self.advance(ident, pool, at('2026-12-30', 18), data)

        calm = {'RSP': rising, '^VIX': flat(15), '^VIX3M': flat(18)}
        fear = {'RSP': rising, '^VIX': flat(20), '^VIX3M': flat(18)}
        start = min(paper.regime.states(calm))  # first complete reading (20 weeks of RSP)
        tail = run(calm, leverage=2, leverage_mode='regime')
        before = {p['leverage'] for p in tail['equity'][1:] if p['date'] <= start}
        after = {p['leverage'] for p in tail['equity'][1:] if p['date'] > start}
        self.assertEqual((before, after), ({1}, {2}))  # no reading yet -> 1x; calm uptrend -> 2x
        self.assertEqual((tail['pending']['leverage'], tail['pending']['env']['state']), (2, 'tailwind'))
        self.assertTrue(any(p['gross'] / p['equity'] > 1.05 for p in tail['equity'] if p['date'] > start))
        # Inverted VIX curve: headwind, half exposure for new entries and never borrowing.
        afraid = run(fear, leverage=2, leverage_mode='regime')
        self.assertEqual({p['leverage'] for p in afraid['equity'][1:] if p['date'] > start}, {.5})
        self.assertGreaterEqual(min(p['cash'] for p in afraid['equity']), -1e-6)
        self.assertEqual(afraid['totals']['interest'], 0)
        # Positions opened during the 1x warm-up keep their own exits; once they are gone, gross stays <= 0.5x.
        late = [p for p in afraid['equity'] if p['date'] > '2026-10-01']
        self.assertLess(max(p['gross'] / p['equity'] for p in late), .5 * 1.25)
        # Environment data unavailable: 1x, no borrowing, and the plan says so.
        blind = run({}, leverage=2, leverage_mode='regime')
        self.assertEqual(blind['pending']['env']['state'], 'unknown')
        self.assertEqual({p['leverage'] for p in blind['equity'][1:]}, {1})
        self.assertGreaterEqual(min(p['cash'] for p in blind['equity']), -1e-6)

    def test_split_readjustment_rescales_position(self):
        pool = {'stock': {'AAA': '测试'}}
        bars = series()
        data = {'SPY': series(9), 'AAA': bars}
        ident = self.account(pool, dict(strategy='trend_runner'), at('2026-04-01', 18), data)
        day = None
        for d in DAYS[DAYS.index(dt.date(2026, 4, 2)):]:
            acc = self.advance(ident, pool, at(d.isoformat(), 18), data)
            if acc['positions']:
                day = d
                break
        self.assertIsNotNone(day)
        before = acc['summary']['equity']
        qty = acc['positions']['AAA']['qty']
        split = {'SPY': data['SPY'], 'AAA': [dict(b, open=b['open'] / 4, high=b['high'] / 4, low=b['low'] / 4,
                                                  close=b['close'] / 4) for b in bars]}
        following = DAYS[DAYS.index(day) + 1].isoformat()
        acc = self.advance(ident, pool, at(following, 18), split)
        if acc['positions']:
            self.assertAlmostEqual(acc['positions']['AAA']['qty'], qty * 4)
        self.assertTrue(any('价格基准变化' in n for n in acc['log'][0]['notes']))
        self.assertLess(abs(acc['summary']['equity'] / before - 1), .2)

    def test_validation_stop_and_delete(self):
        with self.assertRaises(ValueError):
            paper.setup(dict(leverage=4))
        with self.assertRaises(ValueError):
            paper.setup(dict(pool='crypto'))
        params, name = paper.setup({})
        self.assertEqual((params['capital'], params['leverage'], params['risk_pct']), (5000, 1, 1))
        self.assertIn('1 倍', name)
        ident = paper.create({}, now=at('2026-04-01', 18), start=False)['id']
        self.assertEqual(paper.stop(ident)['status'], 'stopped')
        with self.assertRaises(ValueError):
            paper.refresh(ident)
        self.assertEqual(paper.advance(ident, at('2026-05-01', 18))['last_processed'], '2026-04-01')
        self.assertEqual(paper.list_accounts()['accounts'][0]['id'], ident)
        paper.delete(ident)
        with self.assertRaises(ValueError):
            paper.load(ident)
        self.assertEqual(paper.list_accounts()['removed'], [])         # it never traded a session
        ident = paper.create({}, now=at('2026-04-01', 18), start=False)['id']
        acc = paper.load(ident)
        acc['equity'] = [dict(date='2026-04-01', equity=5000, cash=5000, gross=0),
                         dict(date='2026-04-02', equity=4500, cash=4500, gross=0)]
        paper.save(acc)
        paper.delete(ident)
        kept = paper.list_accounts()['removed']
        self.assertEqual([(x['sessions'], round(x['return_pct'], 6)) for x in kept], [(1, -10)])

    def test_equal_risk_redistributes_after_sector_cap_without_using_symbol_order(self):
        def candidate(symbol, group, rate):
            return dict(symbol=symbol, group=group, cost_per_risk=rate, max_risk=50)

        entries = [candidate('A', 'tech', 50), candidate('B', 'tech', 25), candidate('C', 'health', 50)]
        room = {'tech': 1200, 'health': 2000}
        for order in (entries, entries[::-1]):
            self.assertEqual(paper.equal_risk(order, 60, 4000, room), {'A': 16, 'B': 16, 'C': 28})

    def test_open_risk_budget_counts_existing_positions_and_sector_exposure(self):
        entries = [dict(symbol=s, group=g, cost_per_risk=50, max_risk=50) for s, g in [('A', 'tech'), ('B', 'health')]]
        positions = {'HELD': dict(qty=15, stop=95, group='tech')}
        limits = dict(allocation='equal_risk', portfolio_risk_cap=1, sector_cap=20)
        self.assertEqual(paper.entry_sizes(entries, positions, {'HELD': 100}, 10000, 8500, 1, limits, 1),
                         {'A': 10, 'B': 15})
        self.assertEqual(paper.entry_sizes(entries, positions, {'HELD': 100}, 10000, 8500, 1,
                                          dict(limits, portfolio_risk_cap=.5), 1), {'A': 0, 'B': 0})

    def test_comparison_creation_is_idempotent_and_late_peer_blocks_both_sides(self):
        pools = {'stock': {'AAA': '测试'}, 'etf': {'AAA': '测试'}}
        data = {'SPY': series(9), 'AAA': series()}
        first = at('2026-11-27', 16)
        with patch.object(paper, 'POOLS', pools), patch.object(paper.Book, 'observe', return_value={
            'enter': True, 'exit': False, 'atr': 1, 'score': 100, 'close': 100,
        }):
            created = paper.start_comparisons(first, start=False)
            ids = {a['id'] for a in created['accounts']}
            self.assertEqual(len(ids), 6)
            self.assertEqual(paper.load('etf-macd-bottom-candidate')['params']['strategy'], 'macd_bottom_runner')
            self.assertEqual(paper.load('etf-macd-bottom-baseline')['params']['strategy'], 'macd_zero')
            self.assertEqual({a['id'] for a in paper.start_comparisons(first, start=False)['accounts']}, ids)
            self.assertTrue(all(a['params']['forward_only'] and a['params']['portfolio_risk_cap'] == 2
                                and a['params']['allocation'] == 'equal_risk' for a in created['accounts']))
            pair = ['etf-macd-' + role for role in ('candidate', 'baseline')]
            def advance(ident, when):
                with patch.object(paper.time, 'time', return_value=when.timestamp()):
                    return self.advance(ident, pools, when, data)
            advance(pair[0], first)
            for ident in pair:
                got = advance(ident, at('2026-11-30', 18))
                self.assertFalse(got['equity'][-1]['paired_session'])
                self.assertFalse(got['trades'])
            waiting = paper.list_accounts()['comparisons'][0]
            self.assertEqual((waiting['matched_days'], waiting['next_ready']), (0, '2026-12-01'))
            for ident in pair:
                got = advance(ident, at('2026-12-01', 18))
                self.assertTrue(got['equity'][-1]['paired_session'])
                self.assertEqual(got['trades'][0]['date'], '2026-12-01')
            trial = paper.list_accounts()['comparisons'][0]
            self.assertEqual((trial['matched_days'], trial['skipped_days'], trial['through']), (1, 1, '2026-12-01'))
            self.assertIsNotNone(trial['members']['candidate']['metrics'])

    def test_stop_while_bars_download_wins_and_the_run_leaves_the_account_alone(self):
        pool = {'stock': {'AAA': '测试'}}
        data = {'SPY': series(9), 'AAA': series()}
        ident = self.account(pool, {}, at('2026-04-01', 17), data)

        def loader(_pool, target):
            paper.stop(ident)  # another request while the download runs; the lock must be free
            return {k: upto(v, target.isoformat()) for k, v in data.items()}, {}
        with patch.object(paper, 'POOLS', pool):
            acc = paper.advance(ident, at('2026-04-06', 18), loader)
        self.assertEqual((acc['status'], acc['last_processed'], acc['equity']), ('stopped', '2026-04-01', []))

    def test_pair_leaves_out_only_the_symbols_either_side_lacked(self):
        pools = {'stock': {'AAA': '测试', 'BBB': '测试'}, 'etf': {'AAA': '测试', 'BBB': '测试'}}
        full = {'SPY': series(9), 'AAA': series(), 'BBB': series(7)}
        late = dict(full, BBB=[b for b in full['BBB']
                               if dt.datetime.fromtimestamp(b['time'], NY).date().isoformat() != '2026-11-30'])

        def observe(book, symbol, day):
            bar = book.bar(symbol, day)
            return bar and dict(enter=day == '2026-11-30', exit=False, atr=1, score=100, close=bar['close'])
        first = at('2026-11-27', 16)
        with patch.object(paper, 'POOLS', pools), patch.object(paper.Book, 'observe', observe):
            paper.start_comparisons(first, start=False)
            pair = ['etf-macd-candidate', 'etf-macd-baseline']

            def advance(ident, when, data):
                with patch.object(paper.time, 'time', return_value=when.timestamp()):
                    return self.advance(ident, pools, when, data)
            for ident in pair:
                advance(ident, first, full)
            advance(pair[0], at('2026-11-30', 18), full)
            advance(pair[1], at('2026-11-30', 18), late)       # the baseline's close lacks BBB
            got = {ident: advance(ident, at('2026-12-01', 18), full) for ident in pair}
        for ident, acc in got.items():
            day = acc['log'][0]  # newest first
            self.assertTrue(acc['equity'][-1]['paired_session'], ident)
            self.assertIn('AAA', day['buys'], ident)
            self.assertNotIn('BBB', day['buys'], ident)
        self.assertEqual([x['code'] for x in got[pair[0]]['log'][0]['skipped'] if x['symbol'] == 'BBB'], ['pair_missing'])
        self.assertEqual(got[pair[1]]['equity'][-1]['plan_missing'], ['BBB'])

    def test_tag_drawdown_includes_open_pnl_and_ignores_legacy_trades(self):
        tag={'2':True,'3':False}
        acc=dict(trades=[dict(side='buy',date='a',macd_bottom=tag),dict(side='sell',date='c',pnl=-5,macd_bottom=tag),
                         dict(side='buy',date='a')],equity=[dict(date=day,tag_marks=dict(floating=mark,gaps=[]))
                         for day,mark in [('a',{'ordinary':4}),('b',{'ordinary':-8}),('c',{})]])
        row=paper.tag_results(acc)[1]
        self.assertEqual((row['opened'],row['dates'],row['avg_pnl'],row['drawdown']), (1,1,-5,12))
        acc['equity'][1]['tag_marks']['gaps']=['ordinary']
        self.assertIsNone(paper.tag_results(acc)[1]['drawdown'])

    def test_execution_audit_missing_holding_and_idempotent_close(self):
        pools = {'stock': {'AAA':'测试'}}
        full = {'SPY':series(9),'AAA':series()}
        def observe(book,symbol,day):
            b=book.bar(symbol,day)
            return b and dict(enter=day=='2026-11-27',exit=False,atr=2,score=88,close=b['close'])
        for bar in full['AAA']:
            bar.update(open=100,high=101,low=99,close=100)
        upto(full['AAA'],'2026-12-01')[-1]['low']=1
        first=at('2026-11-27',18)
        ident=self.account(pools,{},first,full)
        with patch.object(paper.Book,'observe',observe):
            for day in ('2026-11-27','2026-11-30','2026-12-01'):
                now=at(day,18)
                market_data=full if day!='2026-12-01' else {'SPY':full['SPY']}
                with patch.object(paper.time,'time',return_value=now.timestamp()):
                    acc=self.advance(ident,pools,now,market_data)
                    again=self.advance(ident,pools,now,market_data)
                    self.assertEqual((acc['cash'],acc['trades'],acc['equity']),(again['cash'],again['trades'],again['equity']))
            self.assertTrue(acc['equity'][-1]['audit']['complete'])
            self.assertEqual(acc['last_processed'],'2026-11-30')
            self.assertEqual(acc['settlement']['missing'],['AAA'])
            self.assertEqual(again['settlement']['attempts'],2)
            self.assertEqual(again['pending'],acc['pending'])
            self.assertEqual(len(acc['positions']),1)
            later=at('2026-12-01',20)
            with patch.object(paper.time,'time',return_value=later.timestamp()):
                fixed=self.advance(ident,pools,later,full)
                repeat=self.advance(ident,pools,later,full)
            self.assertNotIn('settlement',fixed)
            self.assertFalse(fixed['positions'])
            self.assertEqual(fixed['trades'][-1]['reason'],'stop_loss')
            self.assertEqual(fixed['log'][0]['plan_created_at'],acc['pending']['created'])
            self.assertTrue(fixed['log'][0]['audit']['complete'])
            self.assertEqual(fixed['log'][0]['settlement']['affected'],['AAA'])
            self.assertEqual(fixed['trades'],repeat['trades'])
            self.assertEqual(fixed['equity'],repeat['equity'])

    def test_provisional_entry_and_missing_benchmark_keep_frozen_plan(self):
        pools = {'stock': {'AAA':'测试'}}
        full = {'SPY':series(9),'AAA':series()}
        first = at('2026-11-27',18)
        ident = self.account(pools,{},first,full)

        def observe(book,symbol,day):
            b=book.bar(symbol,day)
            return b and dict(enter=day=='2026-11-27',exit=False,atr=2,score=88,close=b['close'])

        with patch.object(paper.Book,'observe',observe), patch.object(paper.time,'time',return_value=first.timestamp()):
            initial = self.advance(ident,pools,first,full)
            now = at('2026-11-30',18)
            data = {'AAA':upto(full['AAA'],'2026-11-30')}
            data['AAA'][-1] = dict(data['AAA'][-1],patched='close')
            waiting = self.advance(ident,pools,now,data)
            self.assertEqual(waiting['settlement']['missing'],['AAA','SPY'])
            self.assertEqual(waiting['pending'],initial['pending'])
            self.assertEqual(waiting['equity'],initial['equity'])
            self.assertEqual(waiting['cash'],initial['cash'])
            data['SPY'] = full['SPY']
            data['AAA'][-1] = dict(upto(full['AAA'],'2026-11-30')[-1],volume=0)
            self.assertEqual(self.advance(ident,pools,now,data)['settlement']['missing'],['AAA'])
            data['AAA'][-1] = dict(upto(full['AAA'],'2026-11-30')[-1],recovered_from='Nasdaq')
            settled = self.advance(ident,pools,now,data)
            self.assertEqual(settled['log'][0]['audit']['recovered'],{'AAA':'Nasdaq'})
            self.assertEqual(settled['log'][0]['buys'],['AAA'])
            self.assertEqual(settled['last_processed'],'2026-11-30')

    def test_plan_with_missing_bars_is_rebuilt_before_the_open(self):
        pool = {'stock': {'AAA': '测试', 'BBB': '测试'}}
        full = {'SPY': series(9), 'AAA': series(), 'BBB': series(7)}
        late = dict(full, BBB=[b for b in full['BBB']
                               if dt.datetime.fromtimestamp(b['time'], NY).date().isoformat() != '2026-11-30'])
        ident = self.account(pool, dict(forward_only=True), at('2026-11-27', 17), full)
        asked = []

        def advance(when, data):
            def loader(_pool, target, fresh=()):
                asked.append(set(fresh))
                return {k: upto(v, target.isoformat()) for k, v in data.items()}, {}
            with patch.object(paper, 'POOLS', pool), patch.object(paper.time, 'time', return_value=when.timestamp()):
                return paper.advance(ident, when, loader)

        advance(at('2026-11-27', 17), full)
        acc = advance(at('2026-11-30', 18), late)
        self.assertEqual(acc['pending']['missing'], ['BBB'])
        frozen = acc['pending']['created']
        self.assertTrue(paper.replan_due(paper.load(ident), at('2026-12-01', 3)))
        self.assertFalse(paper.replan_due(paper.load(ident), at('2026-12-01', 9, 29)))
        acc = advance(at('2026-12-01', 3), late)            # still missing: the frozen plan stays
        self.assertEqual((acc['pending']['created'], asked[-1]), (frozen, {'BBB'}))
        acc = advance(at('2026-12-01', 4), full)
        self.assertEqual(acc['pending']['missing'], [])
        self.assertEqual(acc['pending']['replanned']['filled'], ['BBB'])
        self.assertEqual(acc['pending']['replanned']['first_created'], frozen)
        self.assertFalse(paper.replan_due(paper.load(ident), at('2026-12-01', 5)))
        calls = len(asked)
        advance(at('2026-12-01', 5), full)                 # nothing left to fill: no reload
        self.assertEqual(len(asked), calls)
        acc = advance(at('2026-12-01', 18), full)
        self.assertTrue(acc['equity'][-1]['plan_ready'])
        self.assertTrue(any('BBB' in note and '开盘前补齐' in note for note in acc['log'][0]['notes']))

    def test_incremental_plan_retains_signal_version_and_original_non_signals(self):
        pools={'stock':dict.fromkeys(['AAA','BBB','CCC','DDD'],'tech')}
        full={s:series(i+1) for i,s in enumerate(['SPY',*pools['stock']])}
        first=at('2026-11-27',18)
        ident=self.account(pools,{},first,full)
        def advance(when,names):
            def observe(book,symbol,day):
                b=book.bar(symbol,day)
                return b and dict(enter=symbol!='DDD' or when!=first,exit=False,score=70,atr=2,close=b['close'])
            with patch.object(paper.Book,'observe',observe),patch.object(paper.time,'time',return_value=when.timestamp()):
                return self.advance(ident,pools,when,{s:full[s] for s in ['SPY',*names]})['pending']
        old=advance(first,['AAA','DDD'])
        partial=advance(at('2026-11-27',19),['BBB','DDD'])
        latest=advance(at('2026-11-27',20),['CCC','DDD'])
        self.assertEqual(partial['missing'],['CCC'])
        self.assertEqual(latest['missing'],[])
        self.assertEqual(latest['raw_signals'],['AAA','BBB','CCC'])
        self.assertEqual([o['symbol'] for o in latest['entries']],latest['raw_signals'])
        self.assertEqual(old['entries'][0],latest['entries'][0])
        self.assertTrue(old['entries'][0]['bar_version'])
        self.assertEqual(len(latest['replanned']['history']),2)
        late=dict(latest,created=at('2026-11-30',9,29).timestamp())
        self.assertIs(paper.merge_plan(old,late),old)

    def test_two_missing_sessions_settle_in_order_and_stop_only_once(self):
        pools={'stock':{'AAA':'tech'}}
        full={'SPY':series(9),'AAA':series()}
        for candle in full['AAA']:
            candle.update(open=100,high=101,low=99,close=100)
        start=at('2026-11-27',18)
        ident=self.account(pools,{},start,full)
        def observe(book,symbol,day):
            b=book.bar(symbol,day)
            return b and dict(enter=day=='2026-11-27',exit=False,score=80,atr=2,close=b['close'])
        missing=['2026-12-01','2026-12-02']
        thin=dict(full,AAA=[b for b in full['AAA'] if dt.datetime.fromtimestamp(b['time'],NY).date().isoformat() not in missing])
        def advance(when, data):
            with patch.object(paper.time,'time',return_value=when.timestamp()):
                return self.advance(ident,pools,when,data)
        with patch.object(paper.Book,'observe',observe):
            advance(start,full)
            before=advance(at('2026-11-30',18),full)
            now=at('2026-12-03',18)
            initial=advance(now,thin)
            self.assertEqual(initial['equity'],before['equity'])
            self.assertEqual(initial['settlement']['gaps'],dict.fromkeys(missing,['AAA']))
            for i,day in enumerate(missing):
                with market.db() as db:
                    db.execute('INSERT INTO quote_audit_readings VALUES(?,?,?,?,?,?)',(day,'AAA','Nasdaq',
                        now.timestamp()-60,'ok',json.dumps(dict(open=100,high=101,low=85 if i else 99,close=100,volume=900))))
                if not i:
                    self.assertEqual(advance(now,thin)['last_processed'],'2026-11-30')
            fixed=advance(now,thin)
            self.assertEqual([p['date'] for p in fixed['equity'][-3:]],missing+['2026-12-03'])
            sells=[t for t in fixed['trades'] if t['side']=='sell']
            self.assertEqual([(s['date'],s['reason']) for s in sells],[('2026-12-02','stop_loss')])
            self.assertEqual(fixed['equity'],advance(now,thin)['equity'])
            self.assertNotIn('settlement',fixed)

    def test_verified_conflict_prevents_fill_even_with_cached_prices(self):
        pools={'stock':{'AAA':'tech'}}
        full={'SPY':series(9),'AAA':series()}
        first=at('2026-11-27',18)
        ident=self.account(pools,{},first,full)
        def observe(book,symbol,day):
            b=book.bar(symbol,day)
            return b and dict(enter=day=='2026-11-27',exit=False,score=80,atr=2,close=b['close'])
        with patch.object(paper.Book,'observe',observe):
            with patch.object(paper.time,'time',return_value=first.timestamp()):
                original=self.advance(ident,pools,first,full)
            now=at('2026-11-30',18)
            with patch.object(paper.time,'time',return_value=now.timestamp()):
                def quote(source,high,age):
                    with market.db() as db:
                        db.execute('INSERT INTO quote_audit_readings VALUES(?,?,?,?,?,?)',(
                            '2026-11-30','AAA',source,now.timestamp()-age,'ok',
                            json.dumps(dict(open=100,high=high,low=99,close=100,volume=1000))))
                quote('Yahoo',101,100)
                quote('Nasdaq',104,100)
                held=self.advance(ident,pools,now,full)
                self.assertEqual(held['settlement']['conflicts'],['AAA'])
                self.assertEqual(held['equity'],original['equity'])
                self.assertFalse(held['trades'])
                quote('Nasdaq',101,20)
                self.assertTrue(paper.new_readings(held,'2026-11-30'))
                fixed=self.advance(ident,pools,now,full)
                self.assertNotIn('settlement',fixed)
                self.assertEqual(fixed['log'][0]['buys'],['AAA'])
                self.assertEqual(fixed['equity'][-1]['raw_signals'],['AAA'])

    def test_stale_copy_is_asked_again_within_the_retry_limit(self):
        calls = []

        def history(symbol, _interval, not_before=None, ttl=None):
            calls.append((symbol, ttl))
            stale = symbol == 'SPY' and ttl != paper.RETRY
            return dict(stale=stale, error=None, bars=[] if stale else [dict(time=1)])
        with patch.object(paper, 'POOLS', {'stock': {'AAA': '测试', 'BBB': '测试'}}), \
                patch.object(paper.market, 'history', side_effect=history):
            bars, problems = paper.load_histories('stock', dt.date(2026, 12, 1), fresh={'BBB'})
        self.assertEqual(calls, [('SPY', 20 * 3600), ('SPY', paper.RETRY), ('AAA', 20 * 3600), ('BBB', paper.RETRY)])
        self.assertEqual((sorted(bars), problems), (['AAA', 'BBB', 'SPY'], {}))

    def test_missed_pair_plan_still_executes_standing_stop(self):
        params, _ = paper.setup(dict(forward_only=True))
        position = dict(symbol='HELD', group='测试', qty=1, entry=100, entry_open=100, stop=95, initial_stop=95,
                        target=None, last_close=100, cost=100, risk=5, held=1, entry_date='2026-11-27')
        acc = dict(params=params, cash=params['capital']-100, positions={'HELD': position}, trades=[],
                   totals={'fees': 0, 'interest': 0}, equity=[], log=[], status='active')
        entry = dict(symbol='OTHER', group='测试', score=100, atr=1)
        plan = dict(created=at('2026-11-27', 16).timestamp(), entries=[entry], exits=[])
        book = SimpleNamespace(spy={}, bar=lambda _symbol, day: None if day!='2026-11-30'
                               else dict(open=90, high=91, low=89, close=90, volume=1000))
        paper.step(acc, book, '2026-11-30', '2026-11-27', plan, peer_ready=False)
        self.assertFalse(acc['positions'])
        self.assertEqual([(x['symbol'], x['reason']) for x in acc['trades']], [('HELD', 'gap_stop')])


    def test_sizing_reports_the_limit_that_set_each_entry(self):
        def candidate(symbol, group, rate, cap='risk_pct'):
            return dict(symbol=symbol, group=group, cost_per_risk=rate, max_risk=50, cap=cap, per_risk=1, price=1, open=1)

        entries = [candidate('A', 'tech', 50), candidate('B', 'tech', 25), candidate('C', 'health', 50)]
        binds = {}
        paper.equal_risk(entries, 60, 4000, {'tech': 1200, 'health': 2000}, binds)
        self.assertEqual(binds, {'A': 'sector', 'B': 'sector', 'C': 'portfolio_risk'})
        binds = {}
        paper.equal_risk(entries, 1000, 4000, {'tech': 1e9, 'health': 1e9}, binds, 'gross')
        self.assertEqual(binds, {'A': 'gross', 'B': 'gross', 'C': 'gross'})
        binds = {}
        paper.equal_risk(entries, 1000, 1e6, {'tech': 1e9, 'health': 1e9}, binds)
        self.assertEqual(binds, {'A': 'risk_pct', 'B': 'risk_pct', 'C': 'risk_pct'})
        binds = {}
        sized = paper.entry_sizes([candidate('A', 'tech', 50, 'position_cap'), candidate('B', 'tech', 50)], {}, {},
                                  10000, 3000, 1, dict(allocation='ranked'), 1, binds)
        self.assertEqual((sized, binds), ({'A': 50, 'B': 10}, {'A': 'position_cap', 'B': 'cash'}))

    def test_reason_counts_cover_kept_log_days(self):
        acc = dict(log=[dict(date='2026-11-30', skipped=[dict(symbol='X', code='cash', why='现金已满'),
                                                         dict(symbol='Y', why='旧记录没有原因码')])],
                   trades=[dict(date='2026-11-30', side='buy', limit='risk_pct'), dict(date='2026-11-02', side='buy', limit='cash'),
                           dict(date='2026-11-30', side='sell')])
        out = paper.reason_counts(acc)
        self.assertEqual(out['limits'], [dict(code='risk_pct', label='单笔风险', count=1)])
        self.assertEqual(out['skips'], [dict(code='cash', label='现金', count=1)])
        self.assertEqual((out['days'], out['since']), (1, '2026-11-30'))


if __name__ == '__main__':
    unittest.main()

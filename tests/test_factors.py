# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
from pathlib import Path
import datetime as dt
import math
import random
import sys
import tempfile
import time
import unittest
from array import array
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
import market
import factors as F
from us_sessions import NY

NAN = float('nan')


def weekdays(start, count):
    day, out = dt.date.fromisoformat(start), []
    while len(out) < count:
        if day.weekday() < 5:
            out.append(day.isoformat())
        day += dt.timedelta(days=1)
    return out


def synthetic(symbols=40, sessions=700, start='2021-01-04', strength=0.01, seed=7):
    """Opens move by strength x z (known at the previous close) plus noise; z is the planted factor."""
    rng = random.Random(seed)
    dates = weekdays(start, sessions)
    times = [dt.datetime.combine(dt.date.fromisoformat(d), dt.time(9, 30), NY).timestamp() for d in dates]
    fields = {k: [] for k in ('open', 'high', 'low', 'close', 'volume')}
    planted = []
    for _ in range(symbols):
        z = array('d', (rng.gauss(0, 1) for _ in dates))
        opens = array('d', [50.0])
        for t in range(1, sessions):
            drift = strength * z[t - 2] if t >= 2 else 0.0
            opens.append(opens[-1] * (1 + drift + rng.gauss(0, 0.01)))
        closes = array('d', (o * (1 + rng.gauss(0, 0.002)) for o in opens))
        fields['open'].append(opens)
        fields['close'].append(closes)
        fields['high'].append(array('d', (max(o, c) * 1.003 for o, c in zip(opens, closes))))
        fields['low'].append(array('d', (min(o, c) * 0.997 for o, c in zip(opens, closes))))
        fields['volume'].append(array('d', (1e6 for _ in dates)))
        planted.append(z)
    reference = dict(open=[400.0 * (1.0003 ** t) for t in range(sessions)], close=[400.0 * (1.0003 ** t) for t in range(sessions)])
    panel = F.Panel('pool', dates, times, ['S%02d' % i for i in range(symbols)], fields, reference, 'test')
    return panel, planted


class ParserTests(unittest.TestCase):
    def test_accepts_the_grammar_and_prints_one_canonical_form(self):
        node = F.parse('rank(mom_6_1)-rank( ts_std(ret,60) )')
        self.assertEqual(F.canonical(node), '(rank(mom_6_1) - rank(ts_std(ret, 60)))')
        self.assertEqual(F.canonical(F.parse('-pct_change(close, 5)')), '-pct_change(close, 5)')
        self.assertEqual(F.lookback(F.parse('ts_mean(delay(close, 21), 10)')), 31)
        for text in F.GRAMMAR['examples'] + [x['expr'] for x in F.LIBRARY]:
            F.parse(text)

    def test_rejects_anything_outside_the_grammar(self):
        bad = ["__import__('os').system('ls')", 'close.real', '(lambda: 1)()', 'open[0]', 'close > open', "'close'",
               'foo + 1', 'ts_mean(close, 0)', 'ts_mean(close, 253)', 'ts_mean(close, 2.5)', 'ts_mean(close, n=5)',
               'ts_mean(close)', 'rank(close, 5)', '1 + 2', 'close ** 2', 'eval("1")', 'x' * 400, 'ts_std(close, 1)',
               'rank(3)', 'ts_mean(5, 3)', '', 'close if open else high']
        for text in bad:
            with self.assertRaises(ValueError, msg=text):
                F.parse(text)


class OperationTests(unittest.TestCase):
    def setUp(self):
        rng = random.Random(3)
        self.a = array('d', (NAN if rng.random() < .08 else rng.gauss(0, 1) for _ in range(300)))
        self.b = array('d', (NAN if rng.random() < .05 else rng.gauss(0, 1) for _ in range(300)))

    def windows(self, n):
        for i in range(len(self.a)):
            if i >= n - 1:
                yield i, self.a[i - n + 1:i + 1], self.b[i - n + 1:i + 1]

    def test_rolling_functions_match_a_direct_computation(self):
        n = 7
        s, sd, hi, lo, cr = (F.rolling_sum(self.a, n), F.rolling_std(self.a, n), F.rolling_extreme(self.a, n, True),
                             F.rolling_extreme(self.a, n, False), F.rolling_corr(self.a, self.b, n))
        for i, w, v in self.windows(n):
            if any(math.isnan(x) for x in w):
                for out in (s, sd, hi, lo):
                    self.assertTrue(math.isnan(out[i]))
                continue
            self.assertAlmostEqual(s[i], sum(w), places=9)
            mean = sum(w) / n
            self.assertAlmostEqual(sd[i], math.sqrt(sum((x - mean) ** 2 for x in w) / (n - 1)), places=9)
            self.assertEqual(hi[i], max(w))
            self.assertEqual(lo[i], min(w))
            if not any(math.isnan(x) for x in v):
                self.assertAlmostEqual(cr[i], F.correlation(list(w), list(v)), places=9)
        for i in range(n - 1):
            self.assertTrue(math.isnan(s[i]))

    def test_market_return_and_beta(self):
        panel, _ = synthetic(symbols=3, sessions=200)
        rng = random.Random(3)
        panel.reference['close'] = [400.0]
        for _ in range(panel.T - 1):
            panel.reference['close'].append(panel.reference['close'][-1] * (1 + rng.gauss(0, .01)))
        context = F.Context(panel)
        mkt = context.var('mkt')[0]
        self.assertAlmostEqual(mkt[5], panel.reference['close'][5] / panel.reference['close'][4] - 1)
        n, t = 60, 150
        beta = context.run(F.parse('ts_beta(ret, mkt, 60)'))[1][t]
        x, y = context.var('ret')[1][t - n + 1:t + 1], mkt[t - n + 1:t + 1]
        mx, my = sum(x) / n, sum(y) / n
        self.assertAlmostEqual(beta, sum((a - mx) * (b - my) for a, b in zip(x, y)) / sum((b - my) ** 2 for b in y), places=8)
        own = context.run(F.parse('ts_beta(3 * mkt, mkt, 60)'))[0][t]
        self.assertAlmostEqual(own, 3, places=6)

    def test_ranks_share_ties_and_ic_is_scale_free(self):
        self.assertEqual(F.average_ranks([3, 1, 3, 2]), [2.5, 0, 2.5, 1])
        self.assertAlmostEqual(F.rank_ic([1, 2, 3, 4], [10, 20, 30, 400]), 1.0)
        self.assertAlmostEqual(F.rank_ic([1, 2, 3, 4], [4, 3, 2, 1]), -1.0)

    def test_newey_west_widens_the_error_for_overlapping_windows(self):
        rng = random.Random(1)
        noise = [rng.gauss(0, 1) for _ in range(400)]
        overlapping = [sum(noise[i:i + 10]) / 10 + .05 for i in range(390)]   # 10-day windows share 9 days
        plain = F.newey_west_t(overlapping, 0)
        adjusted = F.newey_west_t(overlapping, 10)
        self.assertGreater(plain, adjusted * 2)
        weekly = [sum(noise[i:i + 5]) + .5 for i in range(396)]
        self.assertLess(F.ic_t(weekly, 5), .97 * F.newey_west_t(weekly, 5))     # one window of lags still flatters it
        self.assertEqual(F.threshold(1) > 1.95, True)
        self.assertGreater(F.threshold(50), F.threshold(10))


class PanelTests(unittest.TestCase):
    def test_forward_returns_start_at_the_next_open(self):
        panel, _ = synthetic(symbols=5, sessions=200)
        o = panel.open[2]
        for h in F.HORIZONS:
            self.assertAlmostEqual(panel.fwd[h][2][10], o[11 + h] / o[11] - 1)
            self.assertTrue(math.isnan(panel.fwd[h][2][panel.T - 1 - h]))
        self.assertEqual(len(panel.eligible[panel.T - 1]), 0)   # no next open to enter at

    def test_factor_values_never_change_when_later_bars_change(self):
        panel, _ = synthetic(symbols=35, sessions=220)
        expr = F.parse('rank(ts_mean(close, 5) / delay(close, 3)) + zscore(-ts_corr(ret, volume, 10)) + high_52w')
        before = F.Context(panel).run(expr)
        cut = 150
        fields = {k: [array('d', a) for a in getattr(panel, k)] for k in ('open', 'high', 'low', 'close', 'volume')}
        rng = random.Random(9)
        for k in fields:
            for a in fields[k]:
                for t in range(cut + 1, panel.T):
                    a[t] *= 1 + rng.uniform(-.3, .3)
        changed = F.Panel('pool', panel.dates, panel.times, panel.symbols, fields, panel.reference, 'x')
        after = F.Context(changed).run(expr)
        for s in range(panel.S):
            for t in range(cut + 1):
                x, y = before[s][t], after[s][t]
                self.assertTrue((math.isnan(x) and math.isnan(y)) or x == y)

    def test_a_planted_factor_is_found_and_noise_is_not(self):
        panel, planted = synthetic()
        good = F.analyse(panel, planted, 1)
        dev = good['development']
        self.assertGreater(dev['ic_mean'], .3)
        self.assertGreater(dev['t'], 5)
        self.assertEqual(dev['monotonic'], 1.0)
        self.assertGreater(dev['top_annual'], dev['ew_annual'])
        self.assertGreater(good['holdout']['ic_mean'], .3)
        self.assertTrue(all(p['date'] < '2023-01-01' for p in dev['equity']))
        rng = random.Random(5)
        noise = [array('d', (rng.gauss(0, 1) for _ in range(panel.T))) for _ in range(panel.S)]
        bad = F.analyse(panel, noise, 5)['development']
        self.assertLess(abs(bad['ic_mean']), .03)
        self.assertLess(abs(bad['t']), 3)

    def test_panel_reads_the_cache_and_leaves_out_the_unfinished_session_and_illiquid_names(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(market, 'DB', Path(tmp) / 'f.sqlite'):
            market.init()
            dates = weekdays('2026-03-02', 150)
            def bars(price, volume):
                return dict(bars=[dict(time=dt.datetime.combine(dt.date.fromisoformat(d), dt.time(9, 30), NY).timestamp(),
                                       open=price, high=price * 1.01, low=price * .99, close=price, volume=volume) for d in dates])
            with market.db() as c:
                for key, value in (('bars:SPY:1d:long', bars(600, 5e7)), ('bars:AAPL:1d:long', bars(200, 4e7)),
                                   ('bars:MSFT:1d', bars(400, 2e7)), ('bars:KO:1d:long', bars(60, 1e4))):
                    c.execute('INSERT INTO cache VALUES(?,?,?)', (key, time.time(), market.pack(value)))
            last = dt.datetime.combine(dt.date.fromisoformat(dates[-1]), dt.time(12), NY).timestamp()
            panel = F.build_panel('pool', now=last)
            self.assertEqual(panel.dates[-1], dates[-2])
            self.assertEqual(panel.symbols, ['AAPL', 'MSFT'])   # KO trades $600k a day: never in a cross-section

    def test_long_sample_uses_traded_prices_and_recent_bars(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(market, 'DB', Path(tmp) / 'f.sqlite'):
            market.init()
            dates = weekdays('2024-03-04', 260)
            def bars(price, rows, splits=None):
                events = dict(splits={'x': dict(date=splits[0], numerator=splits[1], denominator=splits[2])}) if splits else {}
                return dict(events=events, bars=[
                    dict(time=dt.datetime.combine(dt.date.fromisoformat(d), dt.time(9, 30), NY).timestamp(),
                         open=price, high=price * 1.01, low=price * .99, close=price, volume=5e7) for d in rows])
            at = lambda i: dt.datetime.combine(dt.date.fromisoformat(dates[i]), dt.time(9, 30), NY).timestamp()
            names = ('FWD', 'REV', 'OLD')
            with market.db() as c:
                rows = {'bars:SPY:1d:long': bars(600, dates), 'bars:OLD:1d:long': bars(50, dates[:200]), 'bars:OLD:1d': bars(50, dates[150:]),
                        'bars:FWD:1d:long': bars(2, dates, (at(100), 10, 1)),     # $20 before a 10:1 split, $2 after
                        'bars:REV:1d:long': bars(20, dates, (at(100), 1, 10)),    # $2 before a 1:10 reverse split, $20 after
                        'directory:v2:us': dict(items=[dict(symbol=s, name=s + ' Inc', asset='stock') for s in names])}
                for key, value in rows.items():
                    c.execute('INSERT INTO cache VALUES(?,?,?)', (key, time.time(), market.pack(value)))
            panel = F.build_panel('us10', now=at(259) + 86400)
            member = lambda t: {panel.symbols[s] for s in panel.members[t]}
            self.assertEqual(member(99), {'FWD', 'OLD'})
            self.assertEqual(member(100), {'REV', 'OLD'})
            self.assertEqual(member(259), {'REV', 'OLD'})       # OLD's last 60 sessions come from the recent row
            self.assertEqual(panel.dates[panel.stop], '2024-11-29')

    def test_early_sample_has_no_holdout_and_knows_later_splits(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(market, 'DB', Path(tmp) / 'f.sqlite'):
            market.init()
            dates = weekdays('2015-01-05', 250)
            when = lambda d: dt.datetime.combine(dt.date.fromisoformat(d), dt.time(9, 30), NY).timestamp()
            bars = lambda price: [dict(time=when(d), open=price, high=price * 1.01, low=price * .99, close=price, volume=5e7) for d in dates]
            later = dict(splits={'x': dict(date=when('2020-08-31'), numerator=4, denominator=1)})
            rows = {'bars:SPY:1d:old': dict(bars=bars(200)), 'bars:ABC:1d:old': dict(bars=bars(2)),
                    'bars:ABC:1d:long': dict(bars=bars(2)[-1:], events=later),          # $8 as traded before the 2020 split
                    'bars:LOW:1d:old': dict(bars=bars(2)),
                    'directory:v2:us': dict(items=[dict(symbol=s, name=s + ' Inc', asset='stock') for s in ('ABC', 'LOW')])}
            with market.db() as c:
                for key, value in rows.items():
                    c.execute('INSERT INTO cache VALUES(?,?,?)', (key, time.time(), market.pack(value)))
            panel = F.build_panel('old')
            self.assertEqual(panel.symbols, ['ABC'])
            self.assertEqual((panel.cutoff, panel.stop), (panel.T, panel.T))

    def test_returns_past_the_end_of_a_sample_are_never_judged(self):
        panel, planted = synthetic()
        panel.stop = panel.cutoff + 50
        result = F.analyse(panel, planted, 5)
        self.assertEqual(result['holdout']['dates'], 50 - 6)
        self.assertLess(max(p['date'] for p in result['ic_series']), panel.dates[panel.stop])
        self.assertEqual(result['latest']['date'], panel.dates[-1])


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = patch.object(market, 'DB', Path(self.tmp.name) / 'ledger.sqlite')
        self.db.start()
        market.init()
        F.init()
        self.panel, self.planted = synthetic()

    def tearDown(self):
        self.db.stop()
        self.tmp.cleanup()

    def save(self, key, f, horizon=1):
        result = F.analyse(self.panel, f, horizon)
        spec = dict(name=key, expr=key, text=key, horizon=horizon)
        return F._save('pool', key + '|' + str(horizon), F._trial(self.panel, spec, result, 0))

    def test_holdout_stays_locked_until_the_development_block_passes(self):
        rng = random.Random(2)
        noise = [array('d', (rng.gauss(0, 1) for _ in range(self.panel.T))) for _ in range(self.panel.S)]
        weak = self.save('noise', noise)
        strong = self.save('planted', self.planted)
        view = F.trial_view(weak)
        self.assertIsNone(view['result']['holdout'])
        self.assertTrue(all(not p['holdout'] for p in view['result']['ic_series']))
        self.assertIsNone(view['result']['latest'])
        self.assertFalse(view['can_open'])
        with self.assertRaises(ValueError):
            F.open_holdout(weak)
        view = F.trial_view(strong)
        self.assertEqual(view['verdict']['state'], 'pass')
        self.assertIsNone(view['result']['holdout'])
        self.assertIsNotNone(view['result']['latest'])
        self.assertTrue(view['can_open'])
        opened = F.open_holdout(strong)
        self.assertIsNotNone(opened['result']['holdout'])
        self.assertEqual(opened['verdict']['holdout_state'], 'confirmed')
        again = self.save('planted', self.planted)   # a re-run keeps the row, its id and the opened holdout
        self.assertEqual(again, strong)
        self.assertEqual(F.trial_view(strong)['runs'], 2)
        self.assertIsNotNone(F.trial_view(strong)['result']['holdout'])
        overview = F.overview('pool')
        self.assertEqual((overview['tried'], overview['opened']), (2, 1))
        self.assertEqual(overview['bar'], F.NEW_FACTOR_T)

    def test_the_bar_rises_with_every_try(self):
        rng = random.Random(4)
        first = self.save('planted', self.planted)
        bar_one = F.trial_view(first)['verdict']['bar']
        for i in range(20):
            self.save('noise%d' % i, [array('d', (rng.gauss(0, 1) for _ in range(self.panel.T))) for _ in range(self.panel.S)])
        self.assertEqual(bar_one, 3.0)                  # a first try never gets the plain 1.96
        self.assertGreater(F.trial_view(first)['verdict']['bar'], bar_one)
        self.assertLess(F.evidence_bar(2, historic=True), 3)        # a re-test of named factors pays for its own tries

    def test_a_lead_must_survive_triple_costs_and_the_loss_of_its_best_stretch(self):
        def dev(excess, turnover=.02):
            top = ew = 1.0
            points = []
            for x in excess:
                top, ew = top * (1 + x), ew * 1.001
                points.append(dict(top=top, ew=ew))
            return dict(equity=points, turnover=turnover)
        steady = F.robustness(dev([.003] * 100), 5)
        self.assertTrue(steady[0] > 0 and steady[1] > 0)
        one_burst = F.robustness(dev([.0008] * 80 + [.02] * 20), 5)
        self.assertTrue(one_burst[0] > 0 > one_burst[1])            # all of it comes from the last fifth
        thin = F.robustness(dev([.0025] * 100, turnover=.8), 5)     # ahead after normal costs, not after triple
        self.assertTrue(thin[0] < 0 < thin[1])
        self.assertEqual(F.robustness(dev([.003] * 5), 5), (None, None))

    def test_an_old_bet_under_a_new_name_is_recognised(self):
        rng = random.Random(8)
        noise = [array('d', (rng.gauss(0, 1) for _ in range(self.panel.T))) for _ in range(self.panel.S)]
        first = self.save('noise', noise)
        flipped = self.save('flipped', [array('d', (-x for x in row)) for row in noise])
        other = self.save('other', [array('d', (rng.gauss(0, 1) for _ in range(self.panel.T))) for _ in range(self.panel.S)])
        self.assertEqual([(x['id'], x['corr'], x['state']) for x in F.trial_view(flipped)['same_bets']], [(first, -1.0, 'fail')])
        self.assertEqual(F.trial_view(first)['same_bets'], [])      # only earlier tries count
        self.assertEqual(F.trial_view(other)['same_bets'], [])

    def test_a_job_saves_one_row_per_expression_and_horizon(self):
        with patch.object(F, 'get_panel', return_value=self.panel), patch.object(F, 'KEEP_PANEL', 0):
            with self.assertRaisesRegex(ValueError, '先写下理由'):
                F.launch_evaluate(dict(universe='pool', expr='-rank(ret)', horizon=5, why='会涨'))
            reason = '急跌时的被动卖盘要付流动性的价钱'
            long = '+'.join(['.111*rank(dollar_volume)'] * 10)      # longer than the limit once brackets are added
            for body in (dict(universe='pool', expr='-rank(ret)', horizon=5, why=reason),
                         dict(universe='pool', expr=long, horizon=5, why=reason),
                         dict(universe='pool', expr='-rank( ret )', horizon=5, why='看到结果之后改写的另一个理由'),
                         dict(universe='pool', expr='rev_5', horizon=5)):
                F.launch_evaluate(body)
                for _ in range(300):
                    if F.status()['state'] != 'running':
                        break
                    time.sleep(.05)
                self.assertEqual(F.status()['state'], 'complete', F.status()['error'])
            with self.assertRaises(ValueError):
                F.launch_evaluate(dict(universe='pool', expr='rev_5', horizon=3))
        rows = F._rows('pool')
        self.assertEqual(len(rows), 3)   # the same expression in other spacing is the same try
        self.assertEqual([r['why'] for r in rows if not r.get('builtin')], [reason] * 2)
        builtin = [r for r in rows if r.get('builtin')]
        self.assertEqual([r['builtin'] for r in builtin], ['rev_5'])
        self.assertEqual(F.overview('pool')['library'][3]['trial']['id'], builtin[0]['id'])


if __name__ == '__main__':
    unittest.main()

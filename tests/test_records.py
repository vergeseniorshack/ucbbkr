"""Saved-record dedupe and deletion, portfolio figures a reader needs, radar rows in the queue, tied radar scores."""
from pathlib import Path
import datetime as dt
import json
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
import market
import records
import portfolio
import screening
import workspace
import factors


class RecordsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = patch.object(market, 'DB', Path(self.tmp.name) / 'r.sqlite')
        self.db.start()
        market.init()

    def tearDown(self):
        self.db.stop()
        self.tmp.cleanup()

    def put(self, table, ident, created, payload):
        with market.db() as c:
            c.execute(f'INSERT INTO {table} VALUES(?,?,?)', (ident, created, json.dumps(payload)))

    def test_signature_ignores_key_order_and_changes_with_version(self):
        a = records.signature(kind='single', params={'a': 1, 'b': 2}, version='1')
        b = records.signature(version='1', params={'b': 2, 'a': 1}, kind='single')
        self.assertEqual(a, b)
        self.assertEqual(len(a), 24)
        self.assertNotEqual(a, records.signature(kind='single', params={'a': 1, 'b': 2}, version='2'))

    def test_existing_finds_latest_record_with_the_same_signature(self):
        self.put('runs', 'old', 1, dict(signature='s1'))
        self.put('runs', 'new', 2, dict(signature='s1'))
        self.put('runs', 'other', 3, dict(signature='s2'))
        self.assertEqual(records.existing('runs', 's1'), 'new')
        self.assertIsNone(records.existing('runs', 'nope'))
        with self.assertRaises(ValueError):
            records.existing('cache', 's1')

    def test_delete_removes_one_record_and_reports_missing(self):
        self.put('runs', 'a', 1, {})
        self.put('runs', 'b', 2, {})
        self.assertEqual(records.delete('runs', 'a'), dict(ok=True, id='a'))
        self.assertEqual([r['id'] for r in records.strategy_runs()], ['b'])
        with self.assertRaises(ValueError):
            records.delete('runs', 'a')
        with self.assertRaises(ValueError):
            records.delete('cache', 'b')

    def test_strategy_list_summarises_each_rule_without_loading_trades(self):
        self.put('runs', 'x', 5, dict(
            symbol='SPY', horizon='long', params={'fee_bps': 10}, requested_dates={'start': '2024-01-01'},
            results=[dict(name='双均线', full=dict(start='2017-01-03', end='2026-12-03'),
                          checks=dict(status='fail'), test=dict(trades=1)),
                     dict(name='突破', checks=dict(status='warn'), test=dict(trades=12))]))
        row, = records.strategy_runs()
        self.assertEqual(row['kind'], 'single')
        self.assertEqual(row['dates'], {'start': '2024-01-01'})
        self.assertEqual((row['start'], row['end']), ('2017-01-03', '2026-12-03'))
        self.assertEqual(row['strategies'], [dict(name='双均线', status='fail', trades=1),
                                             dict(name='突破', status='warn', trades=12)])

    def test_portfolio_list_carries_headline_figures_and_benchmark_return(self):
        metrics = dict(return_pct=10.0, cagr_pct=1.0, drawdown_pct=5.0, exposure_pct=33.0, fees=4.0)
        self.put('portfolio_runs', 'p', 1, dict(
            groups={'SPY': 'a'}, params={'top_k': 2, 'capital':100}, start='2020-01-02', end='2021-01-04', sessions=253,
            benchmark='SPY', version='portfolio-1.3', results=dict(topk=dict(metrics=metrics), limited=dict(metrics=metrics)),
            benchmark_curve=[dict(value=95.0), dict(value=150.0), dict(value=120.0)]))
        row, = records.portfolio_runs()
        self.assertEqual(row['topk'], dict(return_pct=10.0, cagr_pct=1.0, drawdown_pct=5.0, exposure_pct=33.0))
        self.assertAlmostEqual(row['benchmark_return_pct'], 20.0)

    def test_legacy_portfolio_without_market_flag_has_identical_list_and_detail(self):
        original = dict(benchmark='SPY',groups={'SPY':'index'},version='portfolio-1',
                        params=dict(capital=10000,top_k=1,replacements=1),sessions=252,end='2026-12-01',
                        benchmark_curve=[dict(value=9500),dict(value=11000)],
                        snapshot={'SPY':[dict(time=1796135400,close=100,volume=1)]},
                        results=dict(topk=dict(metrics=dict(return_pct=0,fees=0,drawdown_pct=0),
                                               trades=[],equity=[dict(value=10000,cash=10000)])))
        self.put('portfolio_runs','old',1,original)
        detail=portfolio.get_run('old')
        self.assertFalse(detail['crypto'])
        self.assertAlmostEqual(detail['benchmark_metrics']['drawdown_pct'],5)
        self.assertAlmostEqual(detail['benchmark_metrics']['return_pct'],10)
        self.assertEqual(records.portfolio_runs()[0]['benchmark_return_pct'],detail['benchmark_metrics']['return_pct'])
        with market.db() as db:
            self.assertEqual(json.loads(db.execute('SELECT payload FROM portfolio_runs').fetchone()[0]),original)

    def test_portfolio_list_fills_the_yearly_rate_for_older_records(self):
        old = dict(return_pct=21.0, drawdown_pct=5.0)
        self.put('portfolio_runs', 'p', 1, dict(groups={}, params={}, sessions=504, benchmark='SPY',
                                                results=dict(topk=dict(metrics=old), limited=dict(metrics=old))))
        row, = records.portfolio_runs()
        self.assertAlmostEqual(row['topk']['cagr_pct'], 10.0)
        self.assertIsNone(row['topk']['exposure_pct'])


class PortfolioFiguresTest(unittest.TestCase):
    def test_annualized_needs_half_a_year_and_a_surviving_account(self):
        self.assertAlmostEqual(portfolio.annualized(100.0, 252, 252), 100.0)
        self.assertAlmostEqual(portfolio.annualized(21.0, 504, 252), 10.0)
        self.assertIsNone(portfolio.annualized(50.0, 100, 252))
        self.assertIsNone(portfolio.annualized(-100.0, 504, 252))

    def test_warnings_flag_settings_that_make_both_variants_alike(self):
        groups = {s: s for s in ('A', 'B', 'C')}
        self.assertIn('不少于标的数 3', portfolio.warnings(groups, dict(top_k=3, replacements=1))[0])
        self.assertIn('低换手', portfolio.warnings(groups, dict(top_k=2, replacements=2))[0])
        self.assertEqual(portfolio.warnings(groups, dict(top_k=2, replacements=1)), [])

    def item(self, curve):
        trades = [dict(symbol='A', group='g', side='buy', pnl=0),
                  dict(symbol='A', group='g', side='sell', pnl=-30.0, held=4),
                  dict(symbol='B', group='h', side='buy', pnl=0),
                  dict(symbol='B', group='h', side='sell', pnl=80.0, held=10),
                  dict(symbol='B', group='h', side='sell', pnl=20.0)]
        equity = [dict(value=100.0, cash=100.0), dict(value=100.0, cash=50.0)]
        metrics = dict(return_pct=5.0, fees=6.0, slippage=4.0)
        return dict(params=dict(capital=10000, top_k=1, replacements=1), sessions=504, groups={'A': 'g', 'B': 'h'},
                    benchmark='SPY', benchmark_curve=curve,
                    results=dict(topk=dict(metrics=dict(metrics), equity=equity, trades=trades)))

    def test_derive_adds_exposure_cost_contributions_and_benchmark(self):
        item = portfolio.derive(self.item([dict(value=9500.0), dict(value=8000.0), dict(value=12100.0)]))
        m = item['results']['topk']['metrics']
        self.assertAlmostEqual(m['exposure_pct'], 25.0)
        self.assertAlmostEqual(m['profit'], 500.0)
        self.assertAlmostEqual(m['cost_total'], 10.0)
        self.assertIsNotNone(m['cagr_pct'])
        b, a = item['results']['topk']['symbols']
        self.assertEqual((b['symbol'], b['closed'], b['wins'], b['pnl'], b['avg_held']), ('B', 2, 2, 100.0, 10.0))
        self.assertEqual((a['symbol'], a['buys'], a['pnl'], a['avg_held']), ('A', 1, -30.0, 4.0))
        bench = item['benchmark_metrics']
        self.assertAlmostEqual(bench['return_pct'], 21.0)
        self.assertAlmostEqual(bench['drawdown_pct'], 20.0)
        self.assertAlmostEqual(bench['cagr_pct'], 10.0)
        self.assertIn('低换手', item['warnings'][0])   # top_k 1 with 1 replacement per rebalance

    def test_derive_tolerates_a_missing_benchmark_curve(self):
        self.assertIsNone(portfolio.derive(self.item([]))['benchmark_metrics'])

    def test_default_groups_follow_the_fixed_pools(self):
        self.assertEqual(portfolio.group_for('BTC-USD', dict(asset='crypto')), 'Crypto')
        self.assertEqual(portfolio.group_for('AAPL', dict(asset='stock')), portfolio.STOCKS['AAPL'])
        self.assertEqual(portfolio.group_for('SPY', dict(asset='etf')), portfolio.ETFS['SPY'])
        self.assertEqual(portfolio.group_for('ZZZZ', dict(asset='stock')), 'ZZZZ')


class RadarQueueTest(unittest.TestCase):
    def test_radar_rows_report_the_medium_trend_plan(self):
        end = dt.datetime(2026, 12, 3, 21, tzinfo=dt.timezone.utc).timestamp()
        plan = lambda eligible: {'medium': {'trend': dict(score=70, entry=10.5, stop=9.8, eligible=eligible)}}
        ready = workspace.radar_observation('DE', dict(plans=plan(True), bar_end=end))
        self.assertEqual((ready['state'], ready['score'], ready['date']), ('radar_ready', 70, '2026-12-03'))
        self.assertEqual(ready['plan'], dict(trigger=10.5, stop=9.8))
        self.assertEqual(workspace.radar_observation('DE', dict(plans=plan(False), bar_end=end))['state'], 'radar_wait')
        self.assertEqual(workspace.radar_observation('DE', dict(plans=plan(True), bar_end=end, stale=True))['state'], 'radar_stale')
        self.assertEqual(workspace.radar_observation('DE', None)['state'], 'radar_missing')
        self.assertEqual(workspace.radar_observation('DE', dict(plans=plan(True), bar_end=end, error='x'))['state'], 'radar_stale')
        self.assertEqual(workspace.radar_observation('DE', dict(plans={}, error='x'))['state'], 'radar_missing')


class ScoreTiesTest(unittest.TestCase):
    def test_listing_reports_how_many_symbols_share_each_score(self):
        now = dt.datetime(2026, 11, 22, 22, tzinfo=dt.timezone.utc).timestamp()
        end = dt.datetime(2026, 11, 20, 21, tzinfo=dt.timezone.utc).timestamp()
        scores = {s: dict(price=12, bar_end=end, fetched_at=now - 10, error=None,
                          plans={'medium': {'chan': {'score': v, 'entry': 12, 'fast': 10, 'slow': 11, 'eligible': True}}})
                  for s, v in [('A', 70), ('B', 70), ('C', 45), ('D', 70)]}
        directory = dict(items=[dict(symbol=s, name=s, asset='stock') for s in 'ABCDE'])
        with patch.object(screening, 'directory', return_value=directory), \
             patch.object(screening, 'result_cache', return_value=scores), \
             patch.object(market.time, 'time', return_value=now):
            out = screening.listing('stock', 'medium', 'chan')
        self.assertEqual(out['score_levels'], [(70, 3), (45, 1)])
        self.assertEqual([x['symbol'] for x in out['items'][:3]], ['A', 'B', 'D'])


class ScoreChecksTest(unittest.TestCase):
    def test_every_ranking_rule_maps_to_its_base_score(self):
        with patch.object(factors, '_rows', return_value=[]):
            out = factors.score_checks()
        self.assertEqual(out['rule_horizon'], 'medium')
        self.assertEqual(set(out['strategies']), {'trend', 'trend_runner', 'trend_aligned', 'breakout', 'macd_zero', 'chan'})
        self.assertTrue(all(v == [] for v in out['strategies'].values()))


if __name__ == '__main__':
    unittest.main()

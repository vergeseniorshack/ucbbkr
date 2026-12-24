# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
import math
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'docs' / 'experiments'))
import rolling_selection as study


class RollingSelectionTest(unittest.TestCase):
    def setUp(self):
        self.cohort = study.Cohort('2026-01-02', ('2026-01-05', '2026-01-06'),
                                   {'A': (0, 0, 0, 0), 'B': (1, 0, 0, 0)},
                                   {'factor_strength': ['A'], 'universe_equal': ['A', 'B']})

    def test_purge_uses_realization_date_including_same_day(self):
        window = study.Window(self.cohort, {})
        self.assertEqual(study.training_before([window], '2026-01-05'), [])
        self.assertEqual(study.training_before([window], '2026-01-06'), [])
        self.assertEqual(study.training_before([window], '2026-01-07'), [window])

    def test_fit_has_expected_coefficient_and_changes_rank(self):
        training = study.Window(self.cohort, {'A': (1, .9), 'B': (1, 1.1)})
        ranks, weights = study.rank(self.cohort, [training])
        cost = (1 - .0015) / (1 + .0015)
        self.assertAlmostEqual(weights['value'], .05 * cost / .26)
        self.assertEqual({key: weights[key] for key in ('quality', 'growth', 'strength')},
                         {'quality': 0, 'growth': 0, 'strength': 0})
        self.assertEqual(ranks['ridge'], ['B'])
        self.assertEqual(ranks['factor_strength'], ['A'])

    def test_missing_price_keeps_entire_candidate_set_out_of_paired_results(self):
        good = dict(open=10, close=10, volume=100)
        bars = {'A': dict.fromkeys(self.cohort.sessions, good), 'B': {self.cohort.sessions[0]: good}}
        result, missing = study.observe(self.cohort, bars)
        self.assertIsNone(result)
        self.assertEqual(missing, ['B'])
        self.assertEqual(list(self.cohort.factors), ['A', 'B'])

    def test_costs_and_midwindow_drawdown_are_counted(self):
        windows = [{'paths': {'example': [.9, 1.1]}}]
        results, returns = study.performance(windows, 'example', 15)
        expected = (1.1 * .9985 / 1.0015) - 1
        self.assertTrue(math.isclose(returns[0], expected))
        self.assertAlmostEqual(results['cumulative_pct'], 100 * expected)
        self.assertAlmostEqual(results['drawdown_pct'], 100 * (1 - .9 / 1.0015))
        self.assertAlmostEqual(results['turnover_pct'], 100 * 2.1 / 1.0015)


if __name__ == '__main__':
    unittest.main()

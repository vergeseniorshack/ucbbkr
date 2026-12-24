# free signals: https://194-242-56-10.sslip.io/m/gh
import math
from pathlib import Path
import random
import sys
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
import range_band as rb

DAY = 86400


def walk(n=900, seed=7):
    """Daily bars from a 78-step intraday random walk with an overnight gap and volatility regimes."""
    r, price, out = random.Random(seed), 100.0, []
    for i in range(n):
        vol = .012 if (i // 150) % 2 else .02
        op = price * math.exp(r.gauss(0, vol * .3))
        path, p = [op], op
        for _ in range(78):
            p *= math.exp(r.gauss(0, vol / math.sqrt(78)))
            path.append(p)
        out.append(dict(time=1_600_000_000 + i * DAY, open=op, high=max(path), low=min(path), close=p, volume=1e6))
        price = p
    return out


class RangeBandTests(unittest.TestCase):
    def setUp(self):
        self.bars = walk()
        self.out = rb.bands(self.bars)

    def test_calibrated_and_ordered(self):
        series = self.out['series']
        self.assertGreater(len(series), 500)
        for k in ('hit_high', 'hit_low'):
            self.assertAlmostEqual(sum(r[k] for r in series) / len(series), .8, delta=.05)
        for r, b in zip(series, (b for b in self.bars if b['time'] >= series[0]['time'])):
            self.assertEqual(r['time'], b['time'])
            self.assertTrue(r['lo'][0] <= r['lo'][1] <= r['lo'][2] <= b['open'] <= r['hi'][0] <= r['hi'][1] <= r['hi'][2])
        self.assertEqual(self.out['coverage']['count'], rb.COVERAGE_SPAN)

    def test_no_lookahead(self):
        cut = 700
        part = rb.bands(self.bars[:cut])
        self.assertEqual(part['series'], self.out['series'][:len(part['series'])])
        self.assertEqual(part['by_index'], self.out['by_index'][:cut + 1])
        self.assertEqual(part['next'], self.out['by_index'][cut])
        self.assertEqual(part['next']['anchor'], self.bars[cut - 1]['close'])

    def test_forming_session_uses_its_open(self):
        forming = dict(self.bars[-1], time=self.bars[-1]['time'] + DAY, open=self.bars[-1]['close'] * 1.01)
        out = rb.bands(self.bars, forming)
        self.assertIsNone(out['next'])
        self.assertEqual(out['today']['anchor'], forming['open'])
        self.assertTrue(out['today']['lo'][2] <= forming['open'] <= out['today']['hi'][0])
        # Same model as the close-anchored forecast for that session, only the anchor and residuals differ.
        self.assertIsNotNone(out['by_index'][len(self.bars)])

    def test_previous_close_coverage_matches_its_own_predictions(self):
        recent = [(b, x) for b, x in zip(self.bars, self.out['by_index']) if x][-rb.COVERAGE_SPAN:]
        self.assertEqual(self.out['close_coverage']['count'], len(recent))
        for field, levels in [('high', 'hi'), ('low', 'lo')]:
            self.assertEqual(self.out['close_coverage'][field],
                             sum(x[levels][0] <= b[field] <= x[levels][2] for b, x in recent) / len(recent))

    def test_vix_buckets_label_the_next_band(self):
        day = lambda b: str(b['time'])
        vix = {str(b['time']): 12 + 14 * ((i // 150) % 2) for i, b in enumerate(self.bars)}  # calm / fearful regimes
        out = rb.bands(self.bars, vix=vix, day=day)
        self.assertIn(out['next']['vix'], rb.VIX_LABELS)
        self.assertIsNone(self.out['next']['vix'])
        hits = [b['low'] >= x['lo'][0] and b['high'] <= x['hi'][2] for b, x in zip(self.bars, out['by_index']) if x]
        self.assertGreater(sum(hits) / len(hits), .6)

    def test_short_or_bad_history_is_empty(self):
        self.assertEqual(rb.bands(self.bars[:150])['series'], [])
        bad = [dict(b) for b in self.bars]
        bad[10]['low'] = 0
        self.assertIsNone(rb.bands(bad)['next'])


if __name__ == '__main__':
    unittest.main()

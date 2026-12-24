# free signals: https://194-242-56-10.sslip.io/m/gh
import json
import math
from pathlib import Path
import random
import shutil
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
import indicators as ind


def walk(n=420, seed=5):
    r, out, last = random.Random(seed), [], 100.0
    for i in range(n):
        op = last
        cl = max(5.0, op * (1 + math.sin(i / 23) * 0.004 + r.gauss(0, 0.015)))
        hi, lo = max(op, cl) * (1 + r.random() * 0.01), min(op, cl) * (1 - r.random() * 0.01)
        vol = 1e6 * (1 + r.random()) * (6 if i % 37 == 0 else 1)
        if i % 37 == 0:  # absorption: tiny bar on heavy volume
            hi, lo = max(op, cl) * 1.0005, min(op, cl) * 0.9995
        out.append({'time': 1700000000 + 86400 * i, 'open': op, 'high': hi, 'low': lo, 'close': cl, 'volume': vol})
        last = cl
    return out


def studies(bars):
    closes = [b['close'] for b in bars]
    r = ind.rsi(closes)
    return {'sma': ind.sma(closes, 20), 'ema': ind.ema(closes, 12), 'rsi': r, 'macd': ind.macd(closes),
            'bollinger': ind.bollinger(closes), 'stochastic': ind.stochastic(bars), 'gmma': ind.gmma(closes),
            'density': ind.density(bars), 'divergences': ind.divergences(bars, r),
            'atr': ind.atr(bars), 'stage': ind.stage(bars),
            'last_time_at': ind.last_time_at(bars, closes[-1])}


def assert_close(case, a, b, path='root'):
    if isinstance(a, dict):
        case.assertEqual(set(a), set(b), path)
        for k in a:
            assert_close(case, a[k], b[k], f'{path}.{k}')
    elif isinstance(a, list):
        case.assertEqual(len(a), len(b), path)
        for i, (x, y) in enumerate(zip(a, b)):
            assert_close(case, x, y, f'{path}[{i}]')
    elif a is None or b is None or isinstance(a, str):
        case.assertEqual(a, b, path)
    else:
        case.assertTrue(math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9), f'{path}: {a} != {b}')


class IndicatorTests(unittest.TestCase):
    def test_pine_seeding(self):
        x = [float(v) for v in range(1, 11)]
        self.assertEqual(ind.sma(x, 3)[:3], [None, None, 2.0])
        self.assertEqual(ind.ema(x, 3)[2], 2.0)  # seeded with the SMA, as ta.ema
        self.assertAlmostEqual(ind.ema(x, 3)[3], 0.5 * 4 + 0.5 * 2)
        self.assertEqual(ind.rsi(x, 3)[:4], [None, None, None, 100.0])

    def test_rsi_matches_wilder_reference(self):
        closes = [44.34, 44.09, 44.15, 43.61, 44.33, 44.83, 45.10, 45.42, 45.84, 46.08, 45.89, 46.03, 45.61, 46.28, 46.28]
        self.assertAlmostEqual(ind.rsi(closes, 14)[14], 70.46, places=1)  # Wilder's textbook example

    def test_bollinger_and_stochastic_bounds(self):
        b = ind.bollinger([5.0] * 30)
        self.assertEqual((b['upper'][-1], b['lower'][-1]), (5.0, 5.0))
        st = ind.stochastic(walk())
        self.assertTrue(all(0 <= v <= 100 for v in st['k'] if v is not None))

    def test_density_flags_absorption_at_new_low(self):
        bars = walk(60)
        for b in bars:
            b['volume'] = 1000.0
        i = 45
        low = min(b['low'] for b in bars[i - 10:i]) * 0.99
        bars[i].update(open=low * 1.002, close=low * 1.003, high=low * 1.004, low=low, volume=50000.0)
        self.assertEqual(ind.density(bars)[i], 1)

    def test_divergence_confirms_after_right_bars(self):
        osc = [50.0] * 40
        bars = [{'time': i, 'open': 10, 'high': 11, 'low': 10, 'close': 10, 'volume': 1} for i in range(40)]
        osc[10], bars[10]['low'] = 30.0, 9.0   # first pivot low
        osc[25], bars[25]['low'] = 35.0, 8.0   # higher oscillator low, lower price low
        flags = ind.divergences(bars, osc)
        self.assertEqual([i for i, v in enumerate(flags) if v], [30])

    def test_stage_reads_trend_and_extension(self):
        rise = [{'time': i, 'open': 100 + i, 'high': 101 + i, 'low': 99.5 + i, 'close': 100.8 + i, 'volume': 1} for i in range(80)]
        st = ind.stage(rise)
        self.assertEqual(st['stage'][48], None)  # SMA50 still warming up
        i = 79
        s50 = sum(b['close'] for b in rise[30:80]) / 50
        atr = ind.atr(rise)[i]
        self.assertAlmostEqual(st['extension'][i], ((rise[i]['close'] - s50) / s50) / (atr / rise[i]['close']))
        self.assertEqual(st['stage'][i], '2B' if st['extension'][i] < 7 else '2C' if st['extension'][i] < 11 else '2D')
        fall = [dict(b, open=300 - b['open'], high=300 - b['low'], low=300 - b['high'], close=300 - b['close']) for b in rise]
        self.assertIn(ind.stage(fall)['stage'][i], ('4A', '4B', '4C'))

    def test_every_study_is_causal(self):
        bars = walk()
        whole = studies(bars)
        for cut in (60, 150, 300):
            part = studies(bars[:cut])
            for key, value in part.items():
                if key == 'last_time_at':
                    continue
                if isinstance(value, dict):
                    for k, v in value.items():
                        assert_close(self, v, [s[:cut] for s in whole[key][k]] if isinstance(v[0], list) else whole[key][k][:cut])
                else:
                    assert_close(self, value, whole[key][:cut])

    @unittest.skipUnless(shutil.which('node'), 'node not installed')
    def test_chart_matches_backend(self):
        bars = walk()
        run = subprocess.run(['node', '--experimental-strip-types', '--no-warnings', str(ROOT / 'tests' / 'indicator_parity.mjs')],
                             input=json.dumps(bars), capture_output=True, text=True, timeout=60)
        if run.returncode and 'strip-types' in run.stderr:
            self.skipTest('node without TypeScript type stripping')
        self.assertEqual(run.returncode, 0, run.stderr)
        assert_close(self, studies(bars), json.loads(run.stdout))


if __name__ == '__main__':
    unittest.main()

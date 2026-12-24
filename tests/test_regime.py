# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
import datetime as dt
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
import regime
from us_sessions import NY

DAYS = [d for d in (dt.date(2026, 1, 2) + dt.timedelta(days=k) for k in range(300)) if d.weekday() < 5]


def series(closes):
    return [dict(time=int(dt.datetime.combine(d, dt.time(9, 30), NY).timestamp()), open=c, high=c, low=c, close=c, volume=0)
            for d, c in zip(DAYS, closes)]


def env(rsp, vix=15.0, vix3m=18.0):
    n = len(rsp)
    return regime.states({'RSP': series(rsp), '^VIX': series([vix] * n), '^VIX3M': series([vix3m] * n)})


class RegimeTests(unittest.TestCase):
    def test_needs_twenty_weeks(self):
        out = env([100 + i for i in range(len(DAYS))])
        first = dt.date.fromisoformat(min(out))
        done = {d.isocalendar()[:2] for d in DAYS if d.isocalendar()[:2] < first.isocalendar()[:2]}
        self.assertEqual(len(done), 19)  # 19 completed weeks plus the current one

    def test_states(self):
        up = [100 * 1.002 ** i for i in range(len(DAYS))]
        last = DAYS[len(up) - 1].isoformat()
        self.assertEqual(env(up)[last]['state'], 'tailwind')
        self.assertEqual(env(up, vix=20, vix3m=19)[last]['state'], 'headwind')  # inverted VIX curve
        # A short pullback breaks the daily trend first while the weekly trend still holds.
        dip = up[:-5] + [up[-6] * (1 - .003 * k) for k in range(1, 6)]
        reading = env(dip)[last]
        self.assertFalse(reading['daily'])
        self.assertTrue(reading['weekly'])
        self.assertEqual(reading['state'], 'neutral')
        down = [100 * .998 ** i for i in range(len(DAYS))]
        self.assertEqual(env(down)[last]['state'], 'headwind')

    def test_weekly_uses_completed_weeks_and_todays_close(self):
        up = [100 * 1.002 ** i for i in range(len(DAYS))]
        out = env(up)
        day = DAYS[len(up) - 1]
        weeks = {}
        for d, c in zip(DAYS, up):
            weeks[d.isocalendar()[:2]] = c  # last close of each week
        done = [c for k, c in weeks.items() if k < day.isocalendar()[:2]]
        series20 = done[-19:] + [up[-1]]
        self.assertAlmostEqual(out[day.isoformat()]['w20'], sum(series20) / 20)
        self.assertAlmostEqual(out[day.isoformat()]['w10'], sum(series20[-10:]) / 10)

    def test_multiplier(self):
        self.assertEqual([regime.multiplier(k, 2) for k in ('tailwind', 'neutral', 'headwind')], [2, 1, .5])
        self.assertEqual(regime.multiplier('tailwind', 3), 3)


if __name__ == '__main__':
    unittest.main()

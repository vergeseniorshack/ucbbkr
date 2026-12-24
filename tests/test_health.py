# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
import datetime as dt
import sys
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
import health
from us_sessions import NY

EVENING = dt.datetime(2026, 12, 3, 20, 0, tzinfo=NY)       # a Thursday, four hours after the close


class HealthTests(unittest.TestCase):
    def problems(self, processed='2026-12-03', tasks=None, now=EVENING, recorder=None):
        done = {k: dict(ready=59, total=60) for k in health.SCANS}
        accounts = [dict(status='active', last_processed=processed), dict(status='stopped', last_processed='2026-11-01')]
        with patch.object(health.paper, 'all_accounts', return_value=accounts), \
             patch.object(health.research_jobs, 'read_tasks', return_value=done if tasks is None else tasks), \
             patch.object(health.footprint, 'RECORDER', recorder or types.SimpleNamespace(threads=[], heartbeat={})):
            return health.problems(now)

    def test_quiet_when_the_evening_work_is_done_or_still_due(self):
        self.assertEqual(self.problems(), [])
        self.assertEqual(self.problems('2026-12-02', {}, EVENING.replace(hour=17)), [])      # still has time

    def test_rotation_and_exhausted_fixed_jobs_raise_warnings(self):
        tasks = {k:dict(ready=60,total=60) for k in health.SCANS}
        tasks['rotation-etf']=dict(ready=20,total=30)
        tasks['fixed-stock']=dict(ready=58,total=60,state='retry',attempts=3)
        self.assertEqual(len(self.problems(tasks=tasks)),2)
        self.assertIn('重试耗尽',self.problems(tasks=tasks)[0])

    def test_reports_accounts_scans_and_a_stream_that_stopped(self):
        self.assertIn('1 个模拟盘停在 2026-12-02', self.problems('2026-12-02')[0])
        self.assertEqual(len(self.problems(tasks={})), len(health.SCANS))
        self.assertEqual(len(self.problems(tasks={k: dict(ready=10, total=60) for k in health.SCANS})), len(health.SCANS))
        silent = types.SimpleNamespace(threads=[1], heartbeat={'BTC-USD': (1, time.time() - 3600)})
        with patch.object(health, 'BOOT', time.time() - 7200):
            self.assertIn('中断', self.problems(recorder=silent)[0])
            silent.heartbeat = {}                       # never connected at all
            self.assertIn('中断', self.problems(recorder=silent)[0])
            silent.heartbeat = {'BTC-USD': (1, time.time())}
            self.assertEqual(self.problems(recorder=silent), [])


if __name__ == '__main__':
    unittest.main()

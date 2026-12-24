# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
import datetime as dt
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
import market
import replay
import research_jobs
from us_sessions import NY, bounds, due_session


class ReplayTests(unittest.TestCase):
    def test_calendar_runs_after_half_day_and_does_not_backdate_after_next_open(self):
        self.assertIsNone(bounds(dt.date(2026,11,26)))
        self.assertEqual(bounds(dt.date(2026,11,27))[1].hour,13)
        self.assertIsNone(due_session(dt.datetime(2026,11,27,13,44,tzinfo=NY)))
        self.assertEqual(due_session(dt.datetime(2026,11,27,13,45,tzinfo=NY)),'2026-11-27')
        self.assertEqual(due_session(dt.datetime(2026,11,30,9,25,tzinfo=NY)),'2026-11-27')
        self.assertIsNone(due_session(dt.datetime(2026,11,30,9,30,tzinfo=NY)))

    def test_crypto_collection_without_us_session_and_selection_without_watchlist(self):
        weekend=dt.datetime(2026,11,29,1,tzinfo=dt.timezone.utc)
        self.assertEqual(research_jobs.utc_day(weekend),'2026-11-28')
        with patch.object(research_jobs,'refresh_selection'), patch.object(research_jobs,'due_session',return_value=None), patch.object(research_jobs.screening,'job_status',return_value=None), patch.object(replay,'status',return_value={}), patch.object(research_jobs.scorecards,'is_evaluating',return_value=False), patch.object(research_jobs,'read_tasks',return_value={}), patch.object(research_jobs,'collect',return_value='done') as collect:
            research_jobs.tick()
            self.assertEqual(collect.call_args.args[-1],research_jobs.CRYPTO)
        now=dt.datetime(2026,12,2,12,tzinfo=NY)
        with patch.object(research_jobs.selection,'status',return_value=dict(expected='2026-12-01',snapshot=None,job=None)), patch.object(research_jobs,'read_tasks',return_value={}), patch.object(research_jobs,'write_task'), patch.object(research_jobs.selection,'launch') as launch:
            research_jobs.refresh_selection(now)
            launch.assert_called_once()

    def test_report_keeps_observation_and_non_overlapping_window_counts_separate(self):
        rows=[dict(entry='2026-10-03',exit='2026-10-08',n=15,rank_ic=.2,spread=.3,excess=.4),
              dict(entry='2026-10-08',exit='2026-10-12',n=12,rank_ic=None,spread=None,excess=None),
              dict(entry='2026-10-09',exit='2026-10-13',n=14,rank_ic=.4,spread=.5,excess=.6)]
        result=replay.aggregate(rows)
        self.assertEqual((result['dates'],result['observations'],result['non_overlapping']), (3,41,2))
        self.assertEqual(result['rank_dates'],2)
        self.assertAlmostEqual(result['rank_ic'],.3)

    def test_rotation_resumes_saved_cursor_and_wraps(self):
        catalog=dict(items=[dict(symbol=s,asset='stock') for s in ['AAA','BBB','CCC','AAPL']])
        with tempfile.TemporaryDirectory() as tmp, patch.object(market,'DB',Path(tmp)/'test.sqlite'), patch.object(research_jobs.screening,'directory',return_value=catalog), patch.dict(research_jobs.ROTATION_SIZE,stock=2):
            market.init()
            first=research_jobs.rotation_symbols('stock','rotation-stock','2026-12-01')
            self.assertEqual(first,['AAA','BBB'])
            research_jobs.write_task('2026-12-01','rotation-stock',dict(symbols=first,state='complete'))
            self.assertEqual(research_jobs.rotation_symbols('stock','rotation-stock','2026-12-02'),['CCC','AAA'])

    def test_failed_daily_launch_leaves_a_persisted_retry_and_does_not_repeat_immediately(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(market,'DB',Path(tmp)/'test.sqlite'):
            market.init()
            research_jobs.paper.init()
            with patch.object(research_jobs.screening,'launch',side_effect=ValueError('榜单尚未发布')) as launch:
                day='2026-11-23'
                self.assertEqual(research_jobs.collect(day,{}),'started')
                tasks=research_jobs.read_tasks(day)
                self.assertEqual(tasks['fixed-stock']['state'],'retry')
                self.assertEqual(tasks['fixed-stock']['attempts'],1)
                self.assertEqual(research_jobs.collect(day,tasks),'started')
                self.assertEqual(launch.call_args.args[0],'etf')


if __name__=='__main__':
    unittest.main()

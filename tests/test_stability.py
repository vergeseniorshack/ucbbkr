"""Offline regressions for settlement, quote recovery and close-of-session publication."""
import datetime as dt
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
import market
import paper
import portfolio
import quote_audit
import research_jobs as jobs
import selection
import strategy
from us_sessions import NY, bounds

DAY = '2026-12-14'
NOW = dt.datetime(2026,12,14,20,tzinfo=NY)
QUOTE = dict(open=100,high=102,low=98,close=101,volume=900)


def bar(day, **changes):
    stamp = bounds(dt.date.fromisoformat(day))[0].timestamp()
    return dict(QUOTE,time=stamp,**changes)


class StabilityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for p in (patch.object(market,'DB',Path(tmp.name)/'research.sqlite'),
                  patch.object(market.time,'time',return_value=NOW.timestamp()),
                  patch.object(selection,'_snapshot',None),patch.object(selection,'_job',dict(done=0))):
            p.start()
            self.addCleanup(p.stop)
        market.init()
        paper.init()
        quote_audit.init()

    def reading(self, quote=QUOTE, day=DAY, symbol='DE', source='Nasdaq', age=30):
        with market.db() as db:
            db.execute('INSERT INTO quote_audit_readings VALUES(?,?,?,?,?,?)',
                       (day,symbol,source,NOW.timestamp()-age,'ok',json.dumps(quote)))

    def test_verified_quote_recovers_cached_day_without_rewriting_source(self):
        previous = [bar('2026-12-10'),bar('2026-12-11')]
        feed = dict(currency='USD',bars=previous,source='Yahoo')
        self.reading()
        with patch.object(market,'find',return_value={'asset':'stock'}), patch.object(
                market,'cached',return_value=(feed,NOW.timestamp()-86400,'OHLC 数据不一致')):
            result = market.history('DE','1d')
        self.assertFalse(result['stale'])
        self.assertIsNone(result['error'])
        self.assertEqual(result['bars'][-1]['recovered_from'],'Nasdaq')
        self.assertEqual(len(feed['bars']),2)
        patched = dict(feed,bars=previous+[bar(DAY,patched='close')])
        self.assertEqual(market.recover_daily('DE',patched,NOW.timestamp())['bars'][-1]['close'],101)
        original = dict(feed,bars=previous+[bar(DAY)])
        self.assertIs(market.recover_daily('DE',original,NOW.timestamp()),original)

    def test_quote_must_be_valid_and_date_matched(self):
        feed = dict(currency='USD',bars=[bar('2026-12-11')])
        self.reading(dict(QUOTE,volume=0))
        self.reading(day='2026-12-11')
        self.reading(age=-1)
        self.assertIs(market.recover_daily('DE',feed,NOW.timestamp()),feed)
        self.reading(dict(QUOTE,open=10,low=8),age=60)
        self.assertIs(market.recover_daily('DE',feed,NOW.timestamp()),feed)
        self.assertFalse(market.verified_quotes(DAY,{'SLB'}))

    def test_older_gap_requires_adjacent_sessions(self):
        original=[bar('2026-12-11'),bar('2026-12-15')]
        restored=market.restore_settlement(original,DAY,bar(DAY))
        self.assertEqual(restored[1],bar(DAY))
        self.assertEqual(len(original),2)
        self.assertIs(market.restore_settlement(restored,DAY,bar(DAY)),restored)
        wide=[bar('2026-12-10'),bar('2026-12-15')]
        self.assertIs(market.restore_settlement(wide,DAY,bar(DAY)),wide)

    def test_exhausted_scan_wakes_once_per_new_valid_quote(self):
        scope='rotation-stock'
        task=dict(state='retry',attempts=3,failed={'DE':'error','XYZ':'error'},symbols=['DE','XYZ'],started=1)
        scopes=((scope,'stock',False),)
        jobs.write_task(DAY,scope,task)
        quote_audit.discover(DAY,NOW.timestamp()+500,NOW.timestamp())
        self.assertEqual({c['symbol'] for c in quote_audit.status()['cases']},{'DE','XYZ'})
        with patch.object(jobs.screening,'launch',return_value=dict(id='new',total=1)) as launch:
            self.assertEqual(jobs.collect(DAY,{scope:task},scopes),'done')
            self.reading()
            self.assertEqual(jobs.collect(DAY,{scope:task},scopes),'started')
            self.assertEqual(launch.call_args.kwargs['retry_symbols'],{'DE'})
            again = dict(jobs.read_tasks(DAY)[scope],state='retry',started=1)
            self.assertEqual(jobs.collect(DAY,{scope:again},scopes),'done')
            launch.assert_called_once()

    def test_selection_repair_keeps_original_and_only_refreshes_missing_prices(self):
        original=dict(date=DAY,checked_at=1,rows=[dict(symbol='DE',error='日线过期'),
                                                dict(symbol='SLB',error='财报过期')])
        with market.db() as db:
            db.execute('INSERT INTO settings VALUES(?,?)',(selection.KEY,json.dumps(original)))
        self.reading()
        self.reading(symbol='SLB')
        with patch.object(selection,'status',return_value=dict(expected=DAY,snapshot=original,job=None)), \
             patch.object(selection,'launch') as launch:
            jobs.write_task(DAY,'candidate-queue',dict(started=NOW.timestamp()-5,attempts=1))
            jobs.refresh_selection(NOW)
            jobs.refresh_selection(NOW)
            launch.assert_called_once_with(repair=['DE'])
        repaired=dict(original,checked_at=2,rows=[dict(symbol='DE',scores={})])
        with patch.object(selection,'build',return_value=repaired):
            selection.run(DAY,repair=['DE'])
        with market.db() as db:
            snapshots=[json.loads(p) for p, in db.execute('SELECT payload FROM selection_snapshots ORDER BY checked')]
        self.assertEqual(snapshots,[original,repaired])
        self.assertEqual(selection._get_saved(),repaired)

    def test_two_day_gap_is_atomic_and_respects_price_scale(self):
        days = [DAY,'2026-12-15']
        original = [bar('2026-12-11'),bar('2026-12-16')]
        quotes = {day:bar(day) for day in days}
        self.assertIs(market.restore_sessions(original,days,{DAY:quotes[DAY]}),original)
        repaired = market.restore_sessions(original,days,quotes)
        self.assertEqual(repaired,original[:1]+list(quotes.values())+original[1:])
        self.assertIs(market.restore_sessions(repaired,days,quotes),repaired)
        bad = dict(quotes)
        bad[DAY] = bar(DAY,open=42,low=41)
        self.assertIs(market.restore_sessions(original,days,bad),original)

    def test_conflict_quarantines_valid_primary_cache_then_recovers(self):
        self.reading(source='Yahoo')
        self.reading(dict(QUOTE,high=104))
        feed = dict(currency='USD',source='Yahoo',bars=[bar('2026-12-11'),bar(DAY)])
        self.assertEqual(market.conflicts(DAY),{'DE'})
        self.assertFalse(market.verified_quotes(DAY,['DE']))
        with patch.object(market,'find',return_value={'asset':'stock'}), patch.object(
                market,'cached',return_value=(feed,NOW.timestamp(),None)):
            bad = market.history('DE','1d')
            self.assertTrue(bad['stale'])
            self.assertFalse(strategy.executable(bad['bars'][-1]))
            self.assertNotIn('conflict',feed['bars'][-1])
            self.reading(dict(QUOTE,volume=700),age=10)
            good = market.history('DE','1d')
            self.assertFalse(good['stale'])
            self.assertTrue(strategy.executable(good['bars'][-1]))
            state = market.quote_states(DAY)[DAY,'DE']
            self.assertTrue(state['volume_alert'])
            self.assertEqual(state['quote']['verified_at'],NOW.timestamp()-10)

    def test_only_volume_warning_and_cent_floor_do_not_block_entry(self):
        self.reading(source='Yahoo',quote=dict(QUOTE,low=0.30))
        self.reading(quote=dict(QUOTE,low=0.31,volume=1500))
        info=market.quote_states(DAY)[DAY,'DE']
        self.assertTrue(info['volume_alert'])
        self.assertFalse(info['conflict'])
        self.assertTrue(info['quote'])

    def test_conflict_is_rechecked_and_wakes_workers(self):
        self.reading(source='Yahoo',age=500)
        self.reading(dict(QUOTE,high=104),age=500)
        now = NOW.timestamp()
        with market.db() as db:
            db.execute('INSERT INTO quote_audit_cases VALUES(?,?,?,?,?,?,?)',(DAY,'DE','stock',now-600,now+600,'gap',None))
        for wake in (market.SCAN_WAKE,market.PAPER_WAKE):
            wake.clear()
            self.addCleanup(wake.clear)
        with patch.object(quote_audit,'yahoo_bar',return_value=QUOTE), patch.object(
                quote_audit,'nasdaq_bar',return_value=QUOTE):
            quote_audit.check(now)
        self.assertTrue(market.SCAN_WAKE.is_set() and market.PAPER_WAKE.is_set())
        self.assertFalse(market.conflicts(DAY))
        self.assertEqual(quote_audit.status()['cases'][0]['latest_difference_pct']['high'],0)

    def test_fresh_quote_bypasses_backoff_once(self):
        task=dict(state='retry',attempts=1,failed={'DE':'error','ABC':'insufficient'},total=3,ready=1,
                  started=NOW.timestamp()-10)
        scope='fixed-stock'
        jobs.write_task(DAY,scope,task)
        stats=jobs.quality_report(DAY)['history'][0]
        self.assertEqual((stats['short'],stats['gap'],stats['ready']),(1,1,1))
        self.assertTrue(jobs.samples_only(dict(task,failed={'ABC':'insufficient'})))
        self.reading()
        with patch.object(jobs.screening,'launch',return_value=dict(id='new',total=1)) as launch:
            self.assertEqual(jobs.collect(DAY,{scope:task},jobs.SCOPES[:1]),'started')
            self.assertEqual(launch.call_args.kwargs['retry_symbols'],{'DE'})
            done=dict(jobs.read_tasks(DAY)[scope],state='retry')
            self.assertEqual(jobs.collect(DAY,{scope:done},jobs.SCOPES[:1]),'done')
            launch.assert_called_once()

    def test_signal_differences_exclude_capacity_skips_and_legacy_days(self):
        dates=['anchor','old','today','next']
        def day(raw):
            return dict(paired_session=True,audit={'complete':True},raw_signals=raw)
        curves={role:{'old':day(None),'today':day(raw),'next':day([])} for role,raw in [
            ('candidate',['B','C']),('baseline',['A','B','D','E'])]}
        def trade(symbol,date='today',**other):
            return dict(symbol=symbol,date=date,side='sell' if other else 'buy',**other)
        accounts={'candidate':dict(trades=[trade('B'),trade('C')]),'baseline':dict(trades=[
            trade('OLD','old'),trade('A'),trade('D'),trade('A','next',entry_date='today',pnl=-25),
            trade('D','next',entry_date='today',pnl=10)])}
        result=paper.disagreement(accounts,curves,dates)
        self.assertEqual((result['verified_days'],result['signal_days'],result['different_days']),(3,2,1))
        self.assertEqual((result['shared'],result['different_buys']),(1,5))
        self.assertEqual(result['baseline'],dict(signals=3,filled=2,closed=2,gains=10,losses=25,net=-15))
        self.assertEqual(result['candidate']['closed'],0)
        curves['candidate']['next']['audit']['complete']=False
        self.assertEqual(paper.disagreement(accounts,curves,dates)['baseline']['closed'],0)

    def test_calendar_gaps_are_not_treated_as_adjacent_sessions(self):
        market.check_sessions([bar('2026-11-25'),bar('2026-11-27')],'1d',False)
        with self.assertRaisesRegex(ValueError,'2026-11-27'):
            market.check_sessions([bar('2026-11-25'),bar('2026-11-30')],'1d',False)
        with self.assertRaisesRegex(ValueError,'Crypto'):
            market.check_sessions([dict(time=0),dict(time=7200)],'1h',True)

    def test_backtests_reject_non_executable_bars(self):
        days = [dt.date(2026,1,1)+dt.timedelta(days=i) for i in range(220)]
        bars = [bar(d.isoformat()) for d in days if bounds(d)]
        params = dict(start='',end='',horizon='medium',strategy='trend')
        for issue in [dict(volume=0),dict(patched='close'),dict(high=99)]:
            bad = bars[:-1]+[dict(bars[-1],**issue)]
            with self.assertRaises(ValueError):
                strategy.backtest(bad)
            with self.assertRaises(ValueError):
                portfolio.prepare({'DE':bad},bars,False,params)
            with self.assertRaises(ValueError):
                portfolio.prepare({'DE':bars},bad,False,params)

import datetime as dt
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
import timeframes as tf

NY = ZoneInfo('America/New_York')


def bar(t, price):
    return {'time': int(t), 'open': price, 'high': price + 2, 'low': price - 1, 'close': price + 1, 'volume': 10}


def us_hours(day, count=7):
    start = dt.datetime.combine(day, dt.time(9, 30), NY).timestamp()
    return [bar(start + 3600 * k, 100 + k) for k in range(count)]


def us_days(days):
    return [bar(dt.datetime.combine(d, dt.time(9, 30), NY).timestamp(), 100 + k) for k, d in enumerate(days)]


class TimeframeTests(unittest.TestCase):
    def test_native_intervals_pass_through(self):
        bars = [bar(3600 * k, 10) for k in range(5)]
        self.assertEqual(tf.resample(bars, '1h', True), (bars, None))

    def test_ohlcv_aggregation(self):
        bars = [bar(3600 * k, 10 + k) for k in range(4)]
        done, forming = tf.resample(bars, '4h', True)
        self.assertIsNone(forming)
        self.assertEqual(done, [{'time': 0, 'open': 10, 'high': 15, 'low': 9, 'close': 14, 'volume': 40}])

    def test_crypto_4h_utc_buckets_and_forming_tail(self):
        start = int(dt.datetime(2026, 11, 2, 1, tzinfo=dt.timezone.utc).timestamp())  # starts mid-bucket
        done, forming = tf.resample([bar(start + 3600 * k, 10) for k in range(10)], '4h', True)
        self.assertEqual([d['volume'] for d in done], [30, 40])
        self.assertEqual(forming['volume'], 30)  # 08:00-10:00 of the 08-12 bucket

    def test_crypto_week_completes_on_sunday(self):
        monday = int(dt.datetime(2026, 11, 2, tzinfo=dt.timezone.utc).timestamp())
        done, forming = tf.resample([bar(monday + 86400 * k, 10) for k in range(14)], '1w', True)
        self.assertEqual((len(done), forming), (2, None))
        done, forming = tf.resample([bar(monday + 86400 * k, 10) for k in range(10)], '1w', True)
        self.assertEqual((len(done), forming['volume']), (1, 30))

    def test_us_4h_splits_session_into_four_and_rest(self):
        day = dt.date(2026, 11, 23)
        done, forming = tf.resample(us_hours(day), '4h', False)
        self.assertEqual(([d['volume'] for d in done], forming), ([40, 30], None))
        done, forming = tf.resample(us_hours(day, 5), '4h', False)
        self.assertEqual((len(done), forming['volume']), (1, 10))

    def test_us_4h_half_day_is_one_complete_bucket(self):
        done, forming = tf.resample(us_hours(dt.date(2026, 11, 27), 4), '4h', False)  # closes 13:00
        self.assertEqual((len(done), forming), (1, None))

    def test_us_week_respects_holidays(self):
        week = [dt.date(2026, 11, 16) + dt.timedelta(days=k) for k in range(5)]
        thanksgiving = [dt.date(2026, 11, 23), dt.date(2026, 11, 24), dt.date(2026, 11, 25)]
        done, forming = tf.resample(us_days(week + thanksgiving), '1w', False)
        self.assertEqual((len(done), forming['volume']), (1, 30))  # the half-day Friday still trades
        good_friday = [dt.date(2026, 3, 30), dt.date(2026, 3, 31), dt.date(2026, 4, 1), dt.date(2026, 4, 2)]
        done, forming = tf.resample(us_days(good_friday), '1w', False)
        self.assertEqual((len(done), forming), (1, None))


class ChartViewTests(unittest.TestCase):
    def test_us_weekly_reads_long_span_and_keeps_signal_plan_source(self):
        import server
        days = [dt.date(2026, 11, 2) + dt.timedelta(days=k) for k in range(17) if (dt.date(2026, 11, 2) + dt.timedelta(days=k)).weekday() < 5]
        long = {'bars': us_days(days), 'asset': 'stock', 'interval': '1d', 'stale': False}
        signal = {'bars': long['bars'][-5:], 'asset': 'stock', 'interval': '1d'}
        calls = []

        def history(symbol, interval, long=False, **_):
            calls.append((interval, long))
            return dict(long_span)
        long_span = long
        with patch.object(server.market, 'history', side_effect=history):
            view = server.chart_view('SPY', '1w', signal)
        self.assertEqual(calls, [('1d', True)])
        self.assertEqual((view['interval'], view['count'], view['forming']['volume']), ('1w', 2, 30))

    def test_crypto_4h_uses_recent_span_only(self):
        import server
        signal = {'bars': [bar(3600 * k, 10) for k in range(8)], 'asset': 'crypto', 'interval': '1h'}
        with patch.object(server.market, 'history', side_effect=AssertionError('no fetch expected')):
            view = server.chart_view('BTC-USD', '4h', signal)
        self.assertEqual((view['count'], view['forming']), (2, None))


if __name__ == '__main__':
    unittest.main()

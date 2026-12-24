import datetime as dt
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
import market

DAY=86400

def bars(start,n,price=100.0,step=DAY):
 return [{'time':start+i*step,'open':price+i,'high':price+i+1,'low':price+i-1,'close':price+i,'volume':1000.0} for i in range(n)]

class LongHistoryTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.original=market.DB
  market.DB=Path(self.temp.name)/'test.sqlite';market.init()
 def tearDown(self):market.DB=self.original;self.temp.cleanup()
 def seed(self,key,value,age):
  with market.db() as c:c.execute('INSERT OR REPLACE INTO cache VALUES(?,?,?)',(key,time.time()-age,json.dumps(value)))

 def test_invalid_vendor_range_reports_conflicting_prices_and_preserves_cached_bars(self):
  key='bars:DIA:1d'
  good=bars(1796049000,2)
  old={'bars':good}
  self.seed(key,old,age=6000)
  bad=[good[0],dict(good[1],time=1796221800,open=510.05,high=514.18,low=510.08,close=512.61)]
  def fetch():
   market.validate_bars(bad)
   return {'bars':bad}
  got,_,err=market.cached(key,600,fetch)
  self.assertEqual(got,old)
  self.assertIn('2026-12-02',err)
  self.assertIn('开 510.05',err)
  self.assertIn('低 510.08',err)

 def test_yahoo_requests_long_ranges_only_when_asked(self):
  urls=[]
  def fake(url):
   urls.append(url);raise ValueError('stop')
  with patch.object(market,'get_json',side_effect=fake):
   for args in [('SPY','1d'),('SPY','1d',True),('SPY','1h'),('SPY','1h',True)]:
    with self.assertRaises(ValueError):market.yahoo(*args)
  self.assertEqual([u.split('range=')[1].split('&')[0] for u in urls],['2y','10y','60d','730d'])

 def test_coinbase_long_paging_stops_before_listing(self):
  calls=[]
  def fake(url):
   calls.append(url)
   if len(calls)>2:return []
   end=int(time.time())//DAY*DAY-(len(calls)-1)*280*DAY
   return [[end-k*DAY-DAY,99,101,100,100,5] for k in range(280)]
  with patch.object(market,'get_json',side_effect=fake):
   value=market.coinbase('BTC-USD','1d',keep=3650*DAY)
  self.assertEqual(len(calls),3);self.assertEqual(len(value['bars']),560)

 def test_coinbase_incremental_requests_one_page(self):
  calls=[]
  def fake(url):
   calls.append(url);end=int(time.time())//DAY*DAY
   return [[end-k*DAY-DAY,99,101,100,100,5] for k in range(5)]
  with patch.object(market,'get_json',side_effect=fake):
   value=market.coinbase('BTC-USD','1d',since=int(time.time())-3*DAY)
  self.assertEqual(len(calls),1);self.assertEqual(len(value['bars']),5)

 def test_coinbase_reconnect_repairs_cache_holes_and_excludes_forming_candle(self):
  step=3600
  end=480000*step
  start=end-30*step
  prior=bars(start,29,step=step)
  def candle(i):
   b=bars(start,31,step=step)[i]
   return [b['time'],b['low'],b['high'],b['open'],b['close'],b['volume']]
  # Return a revised row, the interior gap, a missed close, and an in-progress row in reverse order.
  reply=[candle(i) for i in (30,29,27,26,25,24)]
  with patch.object(market.time,'time',return_value=end+10), patch.object(market,'get_json',return_value=reply) as get:
   self.seed('bars:BTC-USD:1h',{'bars':prior[:25]+prior[26:]},age=60)
   got=market.history('BTC-USD','1h',recover=True)
   again=market.history('BTC-USD','1h',recover=True)
  self.assertEqual(len(get.call_args_list),1)
  self.assertEqual(got['recent_closed'],{'interval':'1h','expected':24,'missing':0})
  self.assertEqual([b['time'] for b in got['bars']],list(range(start,end,step)))
  self.assertEqual(got['bars'],again['bars'])

 def test_coinbase_reconnect_does_not_make_up_missing_candles(self):
  step=3600
  end=480000*step
  start=end-7*step
  prior=bars(start,6,step=step)
  b=prior[-1]
  reply=[[b['time'],b['low'],b['high'],b['open'],b['close'],b['volume']]]
  with patch.object(market.time,'time',return_value=end+10), patch.object(market,'get_json',return_value=reply):
   self.seed('bars:BTC-USD:1h',{'bars':prior},age=60)
   got=market.history('BTC-USD','1h',recover=True)
  self.assertEqual(got['recent_closed'],{'interval':'1h','expected':7,'missing':1})
  self.assertEqual(got['last_bar_at'],end-2*step)

 def test_current_coinbase_open_is_separate_from_completed_bars(self):
  end=20_000*DAY
  now=end+1800
  data=[[end-i*DAY,99,101,100,100,5] for i in range(3)]
  with patch.object(market.time,'time',return_value=now), patch.object(market,'get_json',return_value=data):
   history=market.history('BTC-USD','1d')
  self.assertEqual(history['daily_open'],{'time':end,'open':100.0})
  self.assertEqual(history['last_bar_at'],end-DAY)

 def test_yahoo_daily_open_excludes_the_current_unfinished_bar(self):
  ends=[dt.datetime(2026,11,d,9,30,tzinfo=market.NY).timestamp() for d in (24,25,27)]
  now=dt.datetime(2026,11,27,11,tzinfo=market.NY).timestamp()
  quote={k:[100,100,110] for k in ('open','high','low','close','volume')}
  data={'chart':{'result':[{'timestamp':ends,'indicators':{'quote':[quote]},'meta':{}}]}}
  with patch.object(market.time,'time',return_value=now), patch.object(market,'get_json',return_value=data):
   history=market.history('SPY','1d')
  self.assertEqual(history['daily_open'],{'time':ends[-1],'open':110.0})
  self.assertEqual(history['last_bar_at'],ends[-2])

 def test_yahoo_fills_a_missing_close_from_the_session_price_only(self):
  starts=[dt.datetime(2026,11,d,9,30,tzinfo=market.NY).timestamp() for d in (27,30)]+[dt.datetime(2026,12,1,9,30,tzinfo=market.NY).timestamp()]
  quote={'open':[100,101,668.83],'high':[102,103,667.96],'low':[99,100,660.44],'close':[101,102,None],'volume':[10,11,2529598]}
  closing=dt.datetime(2026,12,1,16,0,3,tzinfo=market.NY).timestamp()
  now=dt.datetime(2026,12,1,19,tzinfo=market.NY).timestamp()
  def data(**meta):
   return {'chart':{'result':[{'timestamp':starts,'indicators':{'quote':[quote]},'meta':meta}]}}
  with patch.object(market.time,'time',return_value=now), patch.object(market,'get_json',return_value=data(regularMarketPrice=661.42,regularMarketTime=closing)):
   got=market.yahoo('MA','1d')['bars']
  self.assertEqual(len(got),3)
  self.assertEqual({k:got[-1][k] for k in ('open','high','low','close','volume','patched')},
                   {'open':668.83,'high':668.83,'low':660.44,'close':661.42,'volume':2529598.0,'patched':'close'})
  self.assertNotIn('patched',got[0])
  # A quote from before the close, or from another day, is not the session close: the row stays out.
  for at in (dt.datetime(2026,12,1,15,59,tzinfo=market.NY).timestamp(),dt.datetime(2026,12,2,9,0,tzinfo=market.NY).timestamp()):
   with patch.object(market.time,'time',return_value=now), patch.object(market,'get_json',return_value=data(regularMarketPrice=661.42,regularMarketTime=at)):
    self.assertEqual(len(market.yahoo('MA','1d')['bars']),2)
  with patch.object(market.time,'time',return_value=now), patch.object(market,'get_json',return_value=data()):
   self.assertEqual(len(market.yahoo('MA','1d')['bars']),2)
  # Other missing fields are never invented.
  quote['open'][2]=None
  with patch.object(market.time,'time',return_value=now), patch.object(market,'get_json',return_value=data(regularMarketPrice=661.42,regularMarketTime=closing)):
   self.assertEqual(len(market.yahoo('MA','1d')['bars']),2)

 def test_daily_freshness_uses_holiday_and_early_close(self):
  last=dt.datetime(2026,11,25,16,tzinfo=market.NY).timestamp()
  holiday=dt.datetime(2026,11,26,21,tzinfo=market.NY).timestamp()
  early=dt.datetime(2026,11,27,13,46,tzinfo=market.NY).timestamp()
  self.assertFalse(market.stale_bar(last,'1d',False,holiday,now=holiday))
  self.assertTrue(market.stale_bar(last,'1d',False,early,now=early))

 def test_extend_merges_trims_and_refuses_mismatch(self):
  old=bars(0,10);new=bars(8*DAY,5,price=108)
  merged=market.extend(old,new,keep=100*DAY)
  self.assertEqual(len(merged),13);self.assertEqual(merged[-1]['time'],12*DAY)
  self.assertEqual(len(market.extend(old,new,keep=5*DAY)),6)
  split=bars(8*DAY,5,price=54)  # history re-adjusted 2:1 since the old fetch
  self.assertIsNone(market.extend(old,split,keep=100*DAY))
  self.assertIsNone(market.extend(old,bars(20*DAY,3),keep=100*DAY))

 def test_long_history_refreshes_from_fresh_screener_cache_without_request(self):
  now=int(time.time())//DAY*DAY
  long_bars=bars(now-2000*DAY,1800)
  recent=[dict(b) for b in long_bars[-400:]]+bars(now-200*DAY,5,price=long_bars[-1]['close']+1)
  self.seed('bars:SPY:1d:long',{'bars':long_bars,'source':'Yahoo','events':{'dividends':{'1':{'amount':1}}}},age=30*DAY)
  self.seed('bars:SPY:1d',{'bars':recent,'source':'Yahoo','events':{'dividends':{'2':{'amount':1}}}},age=60)
  with patch.object(market,'public_us_history',side_effect=AssertionError('should not fetch')):
   h=market.history('SPY','1d',long=True)
  self.assertEqual(h['count'],1805);self.assertEqual(h['span'],'long')
  self.assertEqual(set(h['events']['dividends']),{'1','2'})

 def test_long_history_refetches_when_screener_cache_is_stale(self):
  now=int(time.time())//DAY*DAY
  self.seed('bars:SPY:1d:long',{'bars':bars(now-2000*DAY,1800),'source':'Yahoo'},age=30*DAY)
  self.seed('bars:SPY:1d',{'bars':bars(now-500*DAY,400),'source':'Yahoo'},age=5*DAY)
  full={'bars':bars(now-3000*DAY,2500),'source':'Yahoo','events':{}}
  with patch.object(market,'public_us_history',return_value=full) as fetch:
   h=market.history('SPY','1d',long=True)
  fetch.assert_called_once_with('SPY','1d',long=True);self.assertEqual(h['count'],2500)

 def test_standard_history_keeps_separate_cache(self):
  now=int(time.time())//DAY*DAY
  self.seed('bars:SPY:1d:long',{'bars':bars(now-2000*DAY,1800),'source':'Yahoo'},age=10)
  self.seed('bars:SPY:1d',{'bars':bars(now-500*DAY,400),'source':'Yahoo'},age=10)
  self.assertEqual(market.history('SPY','1d')['count'],400)
  self.assertEqual(market.history('SPY','1d',long=True)['count'],1800)

if __name__=='__main__':unittest.main()

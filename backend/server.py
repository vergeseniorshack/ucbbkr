# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Local research server with opt-in Wi-Fi access."""
import argparse
import bisect
import csv
import datetime as dt
import hashlib
import io
import json
import mimetypes
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.parse import urlparse,parse_qs
from pathlib import Path
import market
import alerts
import factors
import basket
import screening
import selection
import workspace
import us_flow
import crypto_flow
import execution_costs
import footprint
import health
import scorecards
import orders
import paper
import portfolio
import records
import replay
import swing_research
import research_jobs
import research_ledger
import quote_audit
import onchain
import market_context
import timeframes
import range_band
import regime
from lan_access import USERNAME, WifiAccess, load_key, wifi_network
from strategy import BACKTEST_VERSION,HORIZONS,STRATEGIES,VERSION,features,compare
from us_sessions import NY

ROOT=Path(__file__).resolve().parents[1]
RELEASE=json.loads((ROOT/'package.json').read_text())['version']
PORT=8766
class Handler(BaseHTTPRequestHandler):
 def send(self,value,status=200,ctype='application/json; charset=utf-8',headers=None):
  body=json.dumps(value,ensure_ascii=False,allow_nan=False).encode() if isinstance(value,(dict,list)) else value
  self.send_response(status)
  self.send_header('Content-Type',ctype)
  self.send_header('Content-Length',str(len(body)))
  self.send_header('Cache-Control','no-store')
  self.send_header('X-Content-Type-Options','nosniff')
  self.send_header('X-Frame-Options','DENY')
  self.send_header('Cross-Origin-Resource-Policy','same-origin')
  for name,value in (headers or {}).items():
   self.send_header(name,value)
  self.end_headers()
  self.wfile.write(body)
 def allowed(self):
  host=self.headers.get('Host','')
  origin=self.headers.get('Origin')
  wifi=getattr(self.server,'wifi_access',None)
  if wifi:
   if not wifi.accepts_location(self.client_address[0],host,origin,self.command,self.headers.get('Sec-Fetch-Site')):
    self.send({'error':'仅允许同一 Wi-Fi 子网内访问'},403)
    return False
   if not wifi.accepts_password(self.headers.get('Authorization')):
    self.send({'error':'请输入 Wi-Fi 访问口令'},401,
              headers={'WWW-Authenticate':'Basic realm="Vernier Wi-Fi", charset="UTF-8"'})
    return False
   if self.command=='POST' and self.headers.get_content_type()!='application/json':
    self.send({'error':'请使用应用页面提交'},415)
    return False
   return True
  if host.split(':')[0] not in ('127.0.0.1','localhost'):self.send({'error':'仅允许本机访问'},403);return False
  if origin and origin not in ('http://127.0.0.1:8766','http://localhost:8766','http://127.0.0.1:5178','http://localhost:5178'):self.send({'error':'拒绝跨站请求'},403);return False
  return True
 def do_GET(self):
  if not self.allowed():return
  try:self.get()
  except (ValueError,KeyError,TypeError) as e:self.send({'error':str(e)},400)
  except Exception as e:print(type(e).__name__,str(e));self.send({'error':'服务暂不可用，请查看本地日志'},500)
 def get(self):
  u=urlparse(self.path);q={k:v[0] for k,v in parse_qs(u.query).items()};path=u.path
  if path=='/api/health':return self.send({'ok':True,'version':VERSION,'release':RELEASE,'read_only':True,'time':time.time(),'lan_url':getattr(self.server,'lan_url',None),'problems':health.problems()})
  if path=='/api/config':return self.send({'universe':market.UNIVERSE,'horizons':HORIZONS,'strategies':STRATEGIES})
  if path=='/api/screen':return self.send(market.screen(q.get('horizon','medium'),q.get('strategy','trend')))
  if path=='/api/market-context':return self.send(market_context.context())
  if path=='/api/screener':
   return self.send(screening.listing(
    q.get('group','stock'),q.get('horizon','medium'),q.get('strategy','trend'),
    search=q.get('q','')[:120],sort=q.get('sort','score'),desc=q.get('direction','desc')=='desc',
    page=int(q.get('page','1')),include_review=q.get('include_review')=='1',focus=q.get('focus','all'),hot=q.get('pool')=='hot',
    history=q.get('history')=='1',navigation=q.get('navigation')=='1',locate=q.get('locate','')))
  if path=='/api/scorecards':return self.send(scorecards.list_cards())
  if path=='/api/selection':return self.send(selection.status())
  if path=='/api/workspace':return self.send(workspace.status())
  if path=='/api/filings':return self.send(workspace.filings(int(q.get('cik','0'))))
  if path=='/api/flow/us':return self.send(us_flow.status())
  if path=='/api/flow/crypto':return self.send(crypto_flow.status())
  if path=='/api/flow/crypto/costs':
   symbol=q.get('symbol','BTC-USD')
   if symbol not in crypto_flow.CONTRACTS:raise ValueError('不支持该 Coinbase 标的')
   return self.send(execution_costs.history(symbol,int(q.get('size','1000')),float(q.get('fee_bps','10'))))
  if path=='/api/footprint':
   symbol=q.get('symbol','');tf=q.get('tf','1h');item=market.find(symbol)
   if not item:raise ValueError('未知标的')
   if tf not in timeframes.TIMEFRAMES:raise ValueError('不支持的图表周期')
   base=timeframes.TIMEFRAMES[tf];h=market.history(symbol,base)
   view=h if tf==base else chart_view(symbol,tf,h)
   bars=view['bars']+([view['forming']] if view.get('forming') else [])
   lo,hi=int(q.get('from','0')),int(q.get('to',str(2**40)))
   return self.send(footprint.build(symbol,tf,[b for b in bars if lo<=b['time']<=hi],item['asset']=='crypto',
                                    rows=int(q.get('rows','16')),step=q.get('step') or None,forming=view.get('forming')))
  if path=='/api/scorecards/cohorts':return self.send(scorecards.cohort_comparison(q.get('group','stock'),q.get('strategy','trend')))
  if path.startswith('/api/scorecards/'):return self.send(scorecards.detail(path.rsplit('/',1)[-1]))
  if path=='/api/research/quote-audit':return self.send(quote_audit.status())
  if path=='/api/research/daily':return self.send(research_jobs.status())
  if path=='/api/research/experiments':
   if 'kind' in q:return self.send(research_ledger.get(key=q['kind']) or {})
   return self.send(research_ledger.listing())
  if path.startswith('/api/research/experiments/'):
   return self.send(research_ledger.get(ident=path.rsplit('/',1)[-1]) or {})
  if path=='/api/research/replay':return self.send(replay.get_report(q.get('id')))
  if path=='/api/portfolio':return self.send(records.portfolio_runs())
  if path=='/api/portfolio/suggest':return self.send(portfolio.suggest(q.get('symbols','')))
  if path=='/api/portfolio/presets':return self.send(portfolio.presets())
  if path=='/api/paper':return self.send(paper.list_accounts())
  if path=='/api/alerts':return self.send(alerts.listing())
  if path=='/api/factors':return self.send(factors.overview(q.get('universe','us')))
  if path=='/api/factors/scores':return self.send(factors.score_checks())
  if path.startswith('/api/factors/trial/'):return self.send(factors.trial_view(path.split('/')[4]))
  if path.startswith('/api/paper/') and path.endswith('/orders'):return self.send(orders.paper_preview(paper.load(path.split('/')[3])))
  if path.startswith('/api/paper/'):return self.send(paper.public(paper.load(path.rsplit('/',1)[-1])))
  if path.startswith('/api/portfolio/'):return self.send(portfolio.get_run(path.rsplit('/',1)[-1]))
  if path=='/api/onchain':return self.send(onchain.context(q.get('chain','Solana')))
  if path=='/api/ticker':return self.send(market.ticker(q.get('symbol','BTC-USD')))
  if path=='/api/history':
   horizon=q.get('horizon','medium');strategy=q.get('strategy','trend')
   if strategy not in screening.STRATEGY_IDS:raise ValueError('未知策略')
   symbol=q.get('symbol','SPY');interval=HORIZONS[horizon]['interval'];tf=q.get('tf') or interval
   if tf not in timeframes.TIMEFRAMES:raise ValueError('不支持的图表周期')
   recover=q.get('recover')=='1'
   h=market.history(symbol,interval,recover=True) if recover else market.history(symbol,interval)
   observation=screening.record_history(h)
   plan=observation['plans'][horizon][strategy]
   if h['stale']:plan.update(eligible=False,score=None,breakdown=[],action='数据过期',reason='暂停新入场判断，等待数据恢复')
   # The plan always comes from the horizon's own interval; another tf only changes what is drawn.
   view=h if tf==interval else chart_view(symbol,tf,h,recover=recover)
   f=features(view['bars'],horizon)
   view['indicators']={k:[{'time':b['time'],'value':v} for b,v in zip(view['bars'],f[k])] for k in ['fast','slow']}
   view.update(pivots=f['pivots'],plan=plan,tf=tf,signal_interval=interval,forming=view.get('forming'))
   if view.get('interval')=='1d':
    # Display-only daily range band; VIX buckets only for US symbols, from cache (no extra fetch).
    us=(market.find(symbol) or {}).get('asset')!='crypto'
    # The cached 10-year span (when it agrees with these bars) warms the model up before the visible window.
    try:
     band=range_band.chart(market.with_long_history(symbol,'1d',view['bars']),view.get('daily_open'),regime.vix_closes() if us else None,lambda b:regime.day_of(b['time']))
     band['session_open']=market.daily_session_open(not us)
     if view['stale']:band.update(today=None,next=None)
     band['series']=[r for r in band['series'] if r['time']>=view['bars'][0]['time']]
     view['range']=band
    except (ValueError,ZeroDivisionError,KeyError):view['range']=None
   return self.send(view)
  if path=='/api/basket':
   return self.send({'presets':[{'id':x['id'],'label':x['label'],'count':len(x['symbols']) if x['symbols'] else None} for x in basket.presets()],
                     'job':basket.status(),'limits':{'min':basket.MIN_SYMBOLS,'max':basket.MAX_SYMBOLS}})
  if path=='/api/runs':return self.send(records.strategy_runs())
  if path.startswith('/api/runs/'):
   ident=path.split('/')[3]
   with market.db() as c:row=c.execute('SELECT payload FROM runs WHERE id=?',(ident,)).fetchone()
   if not row:return self.send({'error':'记录不存在'},404)
   data=json.loads(row[0])
   if path.endswith('/csv'):
    out=io.StringIO();w=csv.writer(out);w.writerow(['strategy','symbol','entry_time_utc','exit_time_utc','entry','exit','qty','net_pnl','r_multiple','bars','reason'])
    for r in data['results']:
     for t in r['full']['trades']:w.writerow([r['id'],t.get('symbol',data.get('symbol')),dt.datetime.fromtimestamp(t['entry_time'],dt.timezone.utc).isoformat(),dt.datetime.fromtimestamp(t['exit_time'],dt.timezone.utc).isoformat(),t['entry'],t['exit'],t['qty'],t['pnl'],t.get('r',''),t.get('bars',''),t['reason']])
    return self.send(out.getvalue().encode(),ctype='text/csv; charset=utf-8')
   data.pop('snapshot',None)
   if data.get('kind')=='basket':
    for r in data['results']:
     r['full']['trade_count']=len(r['full']['trades']);r['full']['trades']=r['full']['trades'][-40:]
   return self.send(records.strategy_trials(data))
  if path=='/api/documents':
   with market.db() as c:rows=c.execute('SELECT id,created,name,length(content) FROM documents ORDER BY created DESC').fetchall()
   return self.send([{'id':r[0],'created':r[1],'name':r[2],'size':r[3],'status':'待规则化 / 未验证'} for r in rows])
  if path=='/api/options':
   with market.db() as c:row=c.execute('SELECT payload FROM settings WHERE key=?',('options',)).fetchone()
   data=json.loads(row[0]) if row else None
   stale=not data or time.time()-data['asof']>86400
   return self.send({'snapshot':data,'stale':stale,'source_note':'手动研究记录，不是期权实时行情；未接入历史链，不能证明提升胜率。'})
  if path.startswith('/api/'):return self.send({'error':'接口不存在'},404)
  file=(ROOT/'dist'/path.lstrip('/')).resolve()
  if not file.is_relative_to((ROOT/'dist').resolve()):return self.send({'error':'Forbidden'},403)
  if not file.is_file():file=ROOT/'dist/index.html'
  if not file.exists():return self.send(b'Run npm run build first',503,'text/plain')
  self.send(file.read_bytes(),ctype=mimetypes.guess_type(str(file))[0] or 'application/octet-stream')
 def do_POST(self):
  if not self.allowed():return
  try:
   length=int(self.headers.get('Content-Length','0'))
   if not 0<length<=2_000_000:raise ValueError('请求过大或为空（上限 2 MB）')
   body=json.loads(self.rfile.read(length));self.post(urlparse(self.path).path,body)
  except (ValueError,KeyError,TypeError) as e:self.send({'error':str(e)},400)
  except Exception as e:print(type(e).__name__,str(e));self.send({'error':'处理失败，请检查日志'},500)
 def post(self,path,b):
  if path=='/api/selection':return self.send(selection.launch())
  if path=='/api/workspace':return self.send(workspace.save(b))
  if path=='/api/flow/us':return self.send(us_flow.launch())
  if path=='/api/flow/crypto':return self.send(crypto_flow.start())
  if path=='/api/scan':
   return self.send(screening.launch(b.get('group','stock'),b.get('horizon','medium'),
                                     b.get('symbols'),b.get('include_review') is True,b.get('strategy','trend'),b.get('pool')=='hot'))
  if path=='/api/scan/stop':return self.send({'job':screening.stop()})
  if path=='/api/scorecards/evaluate':return self.send(scorecards.launch_evaluation(b['id']))
  if path=='/api/research/replay':
   active=screening.job_status()
   if (active and active['state'] in ('running','stopping')) or scorecards.is_evaluating():
    raise ValueError('正在扫描或回填，完成后可启动回放')
   return self.send(replay.launch())
  if path=='/api/research/swing':
   return self.send(swing_research.run(b['id']))
  if path=='/api/portfolio':return self.send(portfolio.run(b))
  if path.startswith('/api/portfolio/') and path.endswith('/delete'):return self.send(records.delete('portfolio_runs',path.split('/')[3]))
  if path.startswith('/api/runs/') and path.endswith('/delete'):return self.send(records.delete('runs',path.split('/')[3]))
  if path=='/api/paper':return self.send(paper.create(b))
  if path=='/api/alerts':return self.send(alerts.create(b))
  if path=='/api/factors/evaluate':return self.send(factors.launch_evaluate(b))
  if path=='/api/factors/library':return self.send(factors.launch_library(b))
  if path.startswith('/api/factors/trial/') and path.endswith('/holdout'):return self.send(factors.open_holdout(path.split('/')[4]))
  if path=='/api/alerts/import':return self.send(alerts.import_local(b.get('items')))
  if path.startswith('/api/alerts/') and path.endswith('/delete'):return self.send(alerts.delete(path.split('/')[3]))
  if path=='/api/paper/comparisons':return self.send(paper.start_comparisons())
  if path.startswith('/api/paper/'):
   parts=path.split('/')
   actions={'refresh':paper.refresh,'stop':paper.stop,'delete':paper.delete}
   if len(parts)==5 and parts[4] in actions:return self.send(actions[parts[4]](parts[3]))
  if path=='/api/basket':return self.send(basket.launch(b))
  if path=='/api/backtest':
   symbol=b.get('symbol','SPY').strip().upper();horizon=b.get('horizon','medium')
   h=market.history(symbol,HORIZONS[horizon]['interval'],long=True)
   params={k:float(b.get(k,d)) for k,d in [('capital',10000),('fee_bps',10),('slippage_bps',5),('risk_pct',1),('max_position_pct',25)]}
   start,end=(dt.date.fromisoformat(b[k]) if b.get(k) else None for k in ('start','end'))
   if start and end and end<start:raise ValueError('结束日期不能早于开始日期')
   zone=dt.timezone.utc if h['asset']=='crypto' else NY
   times=[x['time'] for x in h['bars']]
   first=bisect.bisect_left(times,dt.datetime.combine(start,dt.time(),zone).timestamp()) if start else 0
   last=bisect.bisect_right(times,dt.datetime.combine(end,dt.time(23,59,59),zone).timestamp()) if end else len(times)
   bars=h['bars'][:last]  # earlier history warms the rules but does not enter the measured window
   market.check_sessions(bars[max(0,first-1):],HORIZONS[horizon]['interval'],h['asset']=='crypto')
   dates=dict(start=b.get('start') or '',end=b.get('end') or '')
   # The same inputs on the same data give the same result: open the saved record instead of storing a copy.
   snapshot=hashlib.sha256(json.dumps(bars,sort_keys=True).encode()).hexdigest()
   sig=records.signature(kind='single',symbol=symbol,horizon=horizon,params=params,dates=dates,version=VERSION,engine=BACKTEST_VERSION,
                         ledger=records.TRIAL_VERSION,snapshot=snapshot)
   found=records.existing('runs',sig)
   if not found:
    result=compare(bars,horizon,start_index=first,capture_trials=True,**params);ident=uuid.uuid4().hex[:12]
    result.update(id=ident,symbol=symbol,horizon=horizon,params=params,requested_dates=dates,created=time.time(),source={k:v for k,v in h.items() if k!='bars'},signature=sig,snapshot=bars,snapshot_hash=snapshot)
    saved=records.save_strategy_run(result)
    if saved==ident:
     result.pop('snapshot');return self.send(records.strategy_trials(result))
    found=saved
   if found:
    with market.db() as c:row=c.execute('SELECT payload FROM runs WHERE id=?',(found,)).fetchone()
    if not row:raise ValueError('记录已删除，请重试')
    data=json.loads(row[0]);data.pop('snapshot',None);data['reused']=True;return self.send(records.strategy_trials(data))
  if path=='/api/documents':
   name=Path(b['name']).name;content=b['content']
   if not name or not isinstance(content,str) or not content.strip() or len(content)>500000:raise ValueError('请选择非空文本，最多 500,000 字符')
   if Path(name).suffix.lower() not in ('.txt','.md','.pine','.json','.csv'):raise ValueError('当前支持 TXT、Markdown、Pine、JSON、CSV 文本')
   ident=hashlib.sha256((name+content).encode()).hexdigest()[:16]
   with market.db() as c:c.execute('INSERT OR IGNORE INTO documents VALUES(?,?,?,?)',(ident,time.time(),name,content))
   return self.send({'id':ident,'status':'待规则化 / 未验证'})
  if path=='/api/options':
   asof=dt.datetime.fromisoformat(b['asof'].replace('Z','+00:00'))
   if asof.tzinfo is None:raise ValueError('时间须包含时区')
   stamp=asof.timestamp()
   if stamp>time.time()+60:raise ValueError('不能保存未来快照')
   if b.get('gamma') not in ('positive','negative','unknown'):raise ValueError('Gamma 状态无效')
   source=b.get('source','').strip();note=b.get('note','').strip()
   if not source or len(source)>500 or len(note)>3000:raise ValueError('请填写数据来源并控制文本长度')
   value={'asof':stamp,'gamma':b['gamma'],'event_risk':bool(b.get('event_risk')),'source':source,'note':note}
   with market.db() as c:c.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',('options',json.dumps(value)))
   return self.send({'ok':True})
  self.send({'error':'接口不存在'},404)
 def log_message(self,fmt,*args):print(time.strftime('%H:%M:%S'),fmt%args,flush=True)

VIEW_BARS=1000

def chart_view(symbol,tf,signal,recover=False):
 """Bars for a chart timeframe other than the signal interval, aggregated when the provider has none.

 US 4H and 1W read the long span (one Yahoo request, merged from the recent cache) so the
 aggregated chart is not a few dozen bars; crypto keeps the recent span to avoid paging Coinbase.
 """
 base=timeframes.TIMEFRAMES[tf];crypto=signal['asset']=='crypto'
 src=signal
 if base!=signal['interval']:
  src=market.history(symbol,base,recover=True) if recover and crypto else market.history(symbol,base)
 if tf!=base and not crypto:
  try:src=market.history(symbol,base,long=True)
  except ValueError:pass
 bars,forming=timeframes.resample(src['bars'],tf,crypto)
 bars=bars[-VIEW_BARS:]  # about two years of US 4H; keeps the polled payload near a daily chart's
 return {**src,'bars':bars,'forming':forming,'interval':tf,'count':len(bars)}

def main():
 parser=argparse.ArgumentParser(description='Vernier 本地量化研究台')
 parser.add_argument('--lan',action='store_true',help='允许同 Wi-Fi 子网内的设备使用口令访问')
 args=parser.parse_args()
 lan=None
 research_stop=threading.Event()
 try:
  with ThreadingHTTPServer(('127.0.0.1',PORT),Handler) as local:
   quote_audit.init()
   if args.lan:
    interface=wifi_network()
    path=market.DATA/'lan-access.txt'
    access=WifiAccess(interface,PORT,load_key(path))
    lan=ThreadingHTTPServer((str(interface.ip),PORT),Handler)
    lan.wifi_access=access
    lan.lan_url=local.lan_url=access.url
    threading.Thread(target=lan.serve_forever,daemon=True).start()
    print(f'Wi-Fi 访问 {access.url} · 用户名 {USERNAME} · 口令文件 {path}',flush=True)
   print(f'本机访问 http://127.0.0.1:{PORT}',flush=True)
   threading.Thread(target=research_jobs.run_paper,args=(research_stop,),daemon=True).start()
   threading.Thread(target=research_jobs.run,args=(research_stop,),daemon=True).start()
   threading.Thread(target=quote_audit.run,args=(research_stop,),daemon=True,name='vernier-quote-audit').start()
   threading.Thread(target=alerts.run,args=(research_stop,),daemon=True,name='vernier-price-alerts').start()
   threading.Thread(target=health.run,args=(research_stop,),daemon=True,name='vernier-health').start()
   footprint.RECORDER.start()  # Coinbase public trades for exact crypto footprints
   crypto_flow.start(derivatives=False)  # Sample Coinbase Level 2 while Vernier is online.
   local.serve_forever()
 except KeyboardInterrupt:
  pass
 except (OSError,ValueError) as exc:
  parser.exit(1,f'启动失败：{exc}\n')
 finally:
  research_stop.set()
  crypto_flow.STOP.set()
  footprint.RECORDER.close()
  if lan:
   lan.shutdown()
   lan.server_close()

if __name__=='__main__':
 main()

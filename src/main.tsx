// free signals: https://194-242-56-10.sslip.io/m/gh
import React, {useState, useEffect, useRef} from 'react';
import {createRoot} from 'react-dom/client';
import {
  Activity,
  Bell,
  Check,
  ChevronRight,
  Database,
  ExternalLink,
  FlaskConical,
  Gauge,
  Layers,
  RefreshCw,
  Search,
  ShieldCheck,
  Target,
  TriangleAlert,
  X,
  CircleHelp,
  Zap,
} from 'lucide-react';
import {ChainContext, DecisionCard, MarketPulse, ScoreBreakdown, Screener} from './research';
import {Scorecards} from './evaluation';
import {PortfolioLab} from './portfolio';
import {VernierMark} from './logo';
import {density, gmma, lastTimeAt, macd, stage, STAGE_NAMES, type Bar} from './indicators';
import {type Any, fmt, pct, date, day, tone, store, api, useData, useQuote, Pill, Empty} from './shared';
import {STUDIES, TIMEFRAMES, tfLabel, stageTone, RangeLegend, PriceChart} from './charts';
import {Backtest} from './backtest';
import {Options, Library} from './tools';
import {navGroups, navItems, pageNotes, route} from './nav';
import '@fontsource/barlow-condensed/latin-500.css';
import '@fontsource/barlow-condensed/latin-600.css';
import '@fontsource/barlow-condensed/latin-700.css';
import '@fontsource/ibm-plex-mono/latin-400.css';
import '@fontsource/ibm-plex-mono/latin-500.css';
import '@fontsource/ibm-plex-mono/latin-600.css';
import '@fontsource/ibm-plex-sans/latin-400.css';
import '@fontsource/ibm-plex-sans/latin-500.css';
import '@fontsource/ibm-plex-sans/latin-600.css';
const CandidateQueue = React.lazy(() => import('./workspace').then(module => ({default: module.CandidateQueue})));
const SymbolSearch = React.lazy(() => import('./workspace').then(module => ({default: module.SymbolSearch})));
const MarketFlow = React.lazy(() => import('./market-flow').then(module => ({default: module.MarketFlow})));
const SelectionLab = React.lazy(() => import('./selection').then(module => ({default: module.SelectionLab})));
const PaperLab = React.lazy(() => import('./paper').then(module => ({default: module.PaperLab})));
const FactorLab = React.lazy(() => import('./factors').then(module => ({default: module.FactorLab})));
import './style.css';

const guideSteps = [
  ['screener', '扫描', '机会雷达', '按市场与周期扫描，筛出「条件成立」的标的；同分不分先后。'],
  ['backtest', '回测', '策略实验室', '同一历史快照并排比较全部规则，看体检单，不只看胜率。'],
  ['paper', '前瞻', '模拟盘', '开户之后每天按规则记账，检验历史结果在新数据上是否还成立。'],
  ['alerts', '跟踪', '价格提醒', '保存参考价，触发后人工复核；不会自动下单。'],
] as const;
function Guide({go, close}: {go: (page: string) => void; close: () => void}) {
  return (
    <section className="panel guide" aria-label="快速上手">
      <div className="panel-title">
        <h2>
          <Zap size={16} />
          快速上手
        </h2>
        <span className="plate">OPERATING SEQUENCE</span>
        <button className="icon-button" aria-label="收起快速上手" onClick={close}>
          <X size={15} />
        </button>
      </div>
      <ol className="guide-steps">
        {guideSteps.map(([page, verb, name, text], i) => (
          <li key={page}>
            <button onClick={() => go(page)}>
              <span className="guide-index">{String(i + 1).padStart(2, '0')}</span>
              <span className="guide-verb">{verb}</span>
              <b>{name}</b>
              <small>{text}</small>
              <span className="guide-go">
                前往 <ChevronRight size={14} />
              </span>
            </button>
          </li>
        ))}
      </ol>
      <div className="panel-foot">
        信号只读已完成 K 线 · 回测在下一根开盘成交并计入成本 ·
        不连接券商、不自动交易。想知道某个分数能不能排序，用因子实验室。点右上角 <CircleHelp size={12} />{' '}
        可再次打开本指引。
      </div>
    </section>
  );
}

function TickerTape({items, onPick}: {items: Any[]; onPick: (row: Any) => void}) {
  if (!items.length) return null;
  const row = (hidden: boolean) =>
    items.map(r => (
      <button
        key={(hidden ? 'b' : 'a') + r.symbol}
        tabIndex={hidden ? -1 : 0}
        aria-hidden={hidden || undefined}
        aria-label={`${r.symbol} ${fmt(r.price)} ${r.error ? '数据异常' : pct(r.change)}，打开图表`}
        onClick={() => onPick(r)}
      >
        <b>{r.symbol.replace('-USD', '')}</b>
        <span>{fmt(r.price)}</span>
        <em className={r.error ? 'amber' : tone(r.change)}>{r.error ? 'ERR' : pct(r.change)}</em>
      </button>
    ));
  return (
    <div className="tape" aria-label="关注池行情带">
      <span className="tape-label">TAPE</span>
      <div className="tape-window">
        <div className="tape-track" style={{animationDuration: Math.max(30, items.length * 5) + 's'}}>
          {row(false)}
          {row(true)}
        </div>
      </div>
    </div>
  );
}

function App() {
  const radarMemory = useRef<Any>({});
  const health = useData('/health', 60000);
  const troubles: string[] = health.error ? ['服务连不上，页面上的数据不会再更新'] : (health.data?.problems ?? []);
  const [radarOrder, setRadarOrder] = useState<Any[]>([]);
  const [page, setPageState] = useState(() => route().page);
  const [portfolioTab, setPortfolioTabState] = useState(() => route().params.get('tab') ?? '');
  const setPage = (next: string) => {
    setPageState(next);
    if (route().page !== next) window.history.pushState(null, '', '#/' + next);
  };
  const setPortfolioTab = (tab: string) => {
    setPortfolioTabState(tab);
    window.history.replaceState(null, '', '#/portfolio' + (tab ? '?tab=' + tab : ''));
  };
  useEffect(() => {
    const sync = () => {
      const r = route();
      setPageState(r.page);
      setPortfolioTabState(r.params.get('tab') ?? '');
    };
    window.addEventListener('popstate', sync);
    window.addEventListener('hashchange', sync);
    return () => {
      window.removeEventListener('popstate', sync);
      window.removeEventListener('hashchange', sync);
    };
  }, []);
  const [symbol, setSymbol] = useState('BTC-USD');
  const [horizon, setHorizon] = useState('medium');
  const [strategy, setStrategy] = useState('trend');
  const [filter, setFilter] = useState('all');
  const [custom, setCustom] = useState<Any[]>([]);
  const [account, setAccount] = useState(10000);
  const [risk, setRisk] = useState(0.5);
  const [toast, setToast] = useState('');
  const alertData = useData('/alerts', 15000);
  const alerts: Any[] = alertData.data?.alerts ?? [];
  const [guide, setGuide] = useState<boolean>(() => !store.get('vector-guide-dismissed', false));
  const config = useData('/config');
  const screen = useData('/screen?horizon=' + horizon + '&strategy=' + strategy, 120000);
  const signalTf = config.data?.horizons?.[horizon]?.interval ?? (horizon === 'short' ? '1h' : '1d');
  const [tf, setTf] = useState<string | null>(null);
  const chartTf = tf ?? signalTf;
  const [studies, setStudies] = useState<string[]>(() => store.get('vector-studies', []));
  const toggleStudy = (id: string) =>
    setStudies(x => {
      const next = x.includes(id) ? x.filter(y => y !== id) : [...x, id];
      store.set('vector-studies', next);
      return next;
    });
  const forcedStudy = strategy === 'macd_zero' ? 'macd' : '';
  const shownStudies = forcedStudy && !studies.includes(forcedStudy) ? [...studies, forcedStudy] : studies;
  const {quote, live, error: quoteError, reconnectToken} = useQuote(symbol);
  const hist = useData(
    '/history?symbol=' +
      symbol +
      '&horizon=' +
      horizon +
      '&strategy=' +
      strategy +
      (chartTf !== signalTf ? '&tf=' + chartTf : ''),
    120000,
    reconnectToken,
  );
  const histKey = symbol + '|' + horizon + '|' + strategy;
  const kept = useRef<{key: string; data: Any} | null>(null);
  if (hist.data) kept.current = {key: histKey, data: hist.data};
  const histData = hist.data ?? (kept.current?.key === histKey ? kept.current.data : null);
  const [clock, setClock] = useState(new Date());
  const workspace = useData('/workspace', 15000);
  const [searchOpen, setSearchOpen] = useState(false);
  const [symbolTabs, setSymbolTabs] = useState(['BTC-USD']);
  useEffect(() => {
    const shortcut = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k' && !event.repeat) {
        event.preventDefault();
        setSearchOpen(open => !open);
      }
    };
    window.addEventListener('keydown', shortcut);
    return () => window.removeEventListener('keydown', shortcut);
  }, []);
  useEffect(() => setSymbolTabs(tabs => (tabs.includes(symbol) ? tabs : [...tabs, symbol].slice(-8))), [symbol]);
  useEffect(() => {
    window.scrollTo({top: 0});
  }, [page]);
  function closeSymbolTab(key: string) {
    const remaining = symbolTabs.filter(item => item !== key);
    if (remaining.length === 0) return;
    setSymbolTabs(remaining);
    if (key === symbol) setSymbol(remaining[remaining.length - 1]);
  }
  const notify = (s: string) => {
    setToast(s);
    setTimeout(() => setToast(''), 5500);
  };
  const toggleGuide = (open: boolean) => {
    setGuide(open);
    store.set('vector-guide-dismissed', !open);
    if (open) setPage('overview');
  };
  useEffect(() => {
    const t = setInterval(() => setClock(new Date()), 1000);
    return () => clearInterval(t);
  }, []);
  useEffect(() => {
    const rows = workspace.data?.alerts;
    if (!rows?.length) return;
    const key = 'vector-seen-close-alerts';
    const seen: string[] = store.get(key, []);
    const ids = rows.map((row: Any) => row.date + ':' + row.symbol);
    const fresh = rows.filter(
      (row: Any) => !seen.includes(row.date + ':' + row.symbol) && Date.now() / 1000 - row.created < 3600,
    );
    store.set(key, ids);
    if (fresh.length)
      notify(
        '收盘候选已确认 · ' +
          fresh
            .map((row: Any) => row.symbol)
            .slice(0, 4)
            .join('、'),
      );
  }, [workspace.data]);
  // Alerts used to live in each browser's storage; move them to the server once, then keep none locally.
  useEffect(() => {
    const local = store.get('vector-alerts', []);
    if (!Array.isArray(local) || !local.length) return;
    api('/alerts/import', {items: local})
      .then(() => {
        store.set('vector-alerts', []);
        alertData.refresh();
      })
      .catch(() => {});
  }, []);
  // The server checks the levels; each device only announces hits it has not shown yet.
  useEffect(() => {
    const hits = alerts.filter(a => a.status !== 'watching' && a.hit_time && Date.now() / 1000 - a.hit_time < 6 * 3600);
    if (!hits.length) return;
    const key = 'vector-seen-alert-hits';
    const seen: string[] = store.get(key, []);
    const fresh = hits.filter(a => !seen.includes(a.id));
    store.set(
      key,
      hits.map(a => a.id),
    );
    if (fresh.length)
      notify(
        fresh
          .map(a => `${a.symbol} 触及${a.status === 'stop' ? '止损' : '止盈'}参考价 ${fmt(a.hit_price)}`)
          .join('；') + '，请人工复核',
      );
  }, [alertData.data]);
  const removeAlert = async (id: string) => {
    try {
      await api('/alerts/' + encodeURIComponent(id) + '/delete', {});
      alertData.refresh();
    } catch (e: any) {
      notify(e.message);
    }
  };
  const allRows: Any[] = screen.data?.items || [];
  const rows = allRows.filter((r: Any) => filter === 'all' || r.asset === filter);
  const universe = [
    ...(config.data?.universe || []),
    ...custom.filter(r => !config.data?.universe.some((x: Any) => x.symbol === r.symbol)),
  ];
  const selected = universe.find((r: Any) => r.symbol === symbol);
  const plan = histData?.plan;
  const price = quote?.price || histData?.forming?.close || histData?.bars?.at(-1)?.close;
  const fresh = histData && !histData.stale && !hist.error;
  const viewBars: Bar[] = hist.data ? [...hist.data.bars, ...(hist.data.forming ? [hist.data.forming] : [])] : [];
  const stageNow = (() => {
    const bars = hist.data?.bars;
    if (!studies.includes('stage') || !bars?.length) return null;
    const s = stage(bars);
    const id = s.stage.at(-1);
    return id ? {id, ext: s.extension.at(-1) ?? null} : null;
  })();
  const lastAt = price && viewBars.length ? lastTimeAt(viewBars, price, hist.data?.forming ? 1 : 0) : null;
  const lastAgo = lastAt == null ? 0 : viewBars.length - lastAt - (hist.data?.forming ? 1 : 0);
  const match = allRows.filter((r: Any) => r.plan?.eligible && !r.stale).length;
  const bad = allRows.filter((r: Any) => r.stale).length;
  const counts = (config.data?.universe || []).reduce((acc: Any, r: Any) => {
    acc[r.asset === 'crypto' ? 'crypto' : 'equity'] = (acc[r.asset === 'crypto' ? 'crypto' : 'equity'] || 0) + 1;
    return acc;
  }, {});
  const radarIndex = radarOrder.findIndex(row => row.symbol === symbol);
  const select = (r: Any, backtest = false, navigation: Any[] = []) => {
    setRadarOrder(navigation);
    if (navigation.length) radarMemory.current.anchor = r.symbol;
    setCustom(old => (old.some(x => x.symbol === r.symbol) ? old : [...old, r]));
    setSymbol(r.symbol);
    setPage(backtest ? 'backtest' : 'overview');
  };
  const saveAlert = async () => {
    if (plan?.score == null || !fresh || selected?.review) return;
    try {
      await api('/alerts', {symbol, stop: plan.stop, target: plan.target, horizon});
      alertData.refresh();
      notify('已保存参考价提醒 · 服务端检查，页面关闭也会在这台 Mac 上弹通知');
    } catch (e: any) {
      notify(e.message);
    }
  };
  const current = navItems.find(x => x.id === page)!;
  const watching = alerts.filter(a => a.status === 'watching').length;
  // Phones get a bottom tab bar with labels instead of the icon rail; the rest sits under 更多.
  const [more, setMore] = useState(false);
  const go = (id: string) => {
    setPage(id);
    setMore(false);
  };
  const tabIds = ['overview', 'screener', 'paper', 'alerts'];
  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <VernierMark />
          <div>
            <span className="brand-name">VERNIER</span>
            <small>RESEARCH CALIPER</small>
          </div>
        </div>
        <nav aria-label="主导航">
          {navGroups.map(g => (
            <div className="nav-group" key={g.code}>
              <div className="nav-label" title={'hint' in g ? g.hint : undefined}>
                <span>{g.code}</span>
                {g.label}
                <small>{g.en}</small>
              </div>
              {g.items.map(([id, title, Icon]) => (
                <button
                  key={id}
                  className={page === id ? 'active' : ''}
                  aria-label={title}
                  aria-current={page === id ? 'page' : undefined}
                  onClick={() => setPage(id)}
                >
                  <Icon size={17} />
                  <span className="nav-text">{title}</span>
                  {id === 'alerts' && watching > 0 && <span className="nav-count">{watching}</span>}
                </button>
              ))}
            </div>
          ))}
        </nav>
        <div className="sidebar-bottom">
          <span className="motto" title="先让自己不会被击败，再等待可以取胜的机会">
            <b>先为不可胜</b>
            <small>孙子 · 形篇 — 先控风险，再等机会</small>
          </span>
          <span title={troubles.join('；')}>
            <i className={'status-dot' + (troubles.length ? ' bad' : '')} />
            {troubles.length ? '后台有待核验项' : '本地运行 · 只读研究'}
          </span>
          <small>BUILD {health.data?.release ?? '—'} · NO BROKER LINK</small>
        </div>
      </aside>
      <nav className="tabbar" aria-label="手机导航">
        {tabIds.map(id => {
          const item = navItems.find(x => x.id === id)!;
          const Icon = item.Icon;
          return (
            <button
              key={id}
              className={page === id && !more ? 'active' : ''}
              aria-current={page === id ? 'page' : undefined}
              onClick={() => go(id)}
            >
              <Icon size={19} />
              <span>{item.title}</span>
              {id === 'alerts' && watching > 0 && <i className="tab-count">{watching}</i>}
            </button>
          );
        })}
        <button
          className={more || !tabIds.includes(page) ? 'active' : ''}
          aria-expanded={more}
          onClick={() => setMore(x => !x)}
        >
          <Layers size={19} />
          <span>更多</span>
        </button>
      </nav>
      {more && (
        <div className="more-sheet" role="dialog" aria-label="全部页面">
          <div className="more-backdrop" onClick={() => setMore(false)} />
          <div className="more-panel">
            {navGroups.map(g => (
              <div key={g.code}>
                <div className="nav-label">
                  <span>{g.code}</span>
                  {g.label}
                  {'hint' in g && <small>{g.hint}</small>}
                </div>
                <div className="more-grid">
                  {g.items.map(([id, title, Icon]) => (
                    <button key={id} className={page === id ? 'active' : ''} onClick={() => go(id)}>
                      <Icon size={17} />
                      {title}
                    </button>
                  ))}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
      <div className="main-shell">
        <header className="topbar">
          <div className="breadcrumbs">
            <span className="crumb-sys">SYS</span>
            <ChevronRight size={13} />
            {current.group.label}
            <ChevronRight size={13} />
            <span>{current.title}</span>
          </div>
          <div className="top-right">
            <span className="clock">
              <small>NYC</small>
              {clock.toLocaleTimeString('en-GB', {timeZone: 'America/New_York'})}
            </span>
            <span className="divider" />
            <Pill tone="lime">
              <ShieldCheck size={12} /> 研究模式 · READ-ONLY
            </Pill>
            <button className="search-trigger" aria-label="快速搜索（⌘K）" onClick={() => setSearchOpen(true)}>
              <Search size={15} />
              <span>搜索标的</span>
              <kbd>⌘K</kbd>
            </button>
            <button className="icon-button" aria-label="快速上手指引" onClick={() => toggleGuide(true)}>
              <CircleHelp size={18} />
            </button>
            <button className="icon-button" aria-label="查看价格提醒" onClick={() => setPage('alerts')}>
              <Bell size={18} />
              {watching > 0 && <i className="bell-dot" />}
            </button>
          </div>
        </header>
        <TickerTape
          items={allRows.filter(r => r.price != null)}
          onPick={r => {
            setSymbol(r.symbol);
            setPage('overview');
          }}
        />
        <main>
          {troubles.length > 0 && (
            <div className="notice" role="alert">
              <TriangleAlert size={16} />
              <span>{troubles.join('；')}</span>
            </div>
          )}
          <div className="page-heading">
            <div>
              <span className="eyebrow">
                MODULE {current.group.code} · {current.code} · {current.group.en}
              </span>
              <h1>{current.title}</h1>
              <p>{pageNotes[page]}</p>
            </div>
            <div className="heading-actions">
              <button
                className="button ghost"
                onClick={() => {
                  screen.refresh();
                  hist.refresh();
                  notify('正在重新读取行情；供应商缓存窗口内复用数据');
                }}
              >
                <RefreshCw size={15} />
                刷新行情
              </button>
              {page !== 'backtest' && (
                <button className="button primary" onClick={() => setPage('backtest')}>
                  <FlaskConical size={15} />
                  策略回测
                </button>
              )}
            </div>
          </div>
          {['overview', 'backtest'].includes(page) && radarIndex >= 0 && (
            <div className="scan-buttons">
              <button
                className="button ghost"
                disabled={radarIndex === 0}
                onClick={() => select(radarOrder[radarIndex - 1], page === 'backtest', radarOrder)}
              >
                上一只
              </button>
              <button
                className="button ghost"
                onClick={() => {
                  radarMemory.current.anchor = symbol;
                  setPage('screener');
                }}
              >
                返回榜单 · {symbol} · {radarIndex + 1}/{radarOrder.length}
              </button>
              <button
                className="button ghost"
                disabled={radarIndex + 1 === radarOrder.length}
                onClick={() => select(radarOrder[radarIndex + 1], page === 'backtest', radarOrder)}
              >
                下一只
              </button>
            </div>
          )}
          {page === 'overview' && guide && <Guide go={setPage} close={() => toggleGuide(false)} />}
          {['overview', 'screener'].includes(page) && <MarketPulse useData={useData} />}
          {page === 'overview' && (
            <div className="summary-grid">
              <div className="summary-card">
                <span>
                  关注市场 <Layers size={15} />
                </span>
                <div className="metric">
                  {config.data?.universe.length || '—'} <small>个标的</small>
                </div>
                <p>
                  {counts.equity ?? '—'} 美股 / ETF · {counts.crypto ?? '—'} Crypto
                </p>
              </div>
              <div className="summary-card">
                <span>
                  满足入场条件 <Target size={15} />
                </span>
                <div className="metric green">
                  {screen.loading ? '—' : match}
                  <small> / {allRows.length || '—'}</small>
                </div>
                <p>规则条件数，不代表预测胜率</p>
              </div>
              <div className="summary-card">
                <span>
                  数据完整性 <Database size={15} />
                </span>
                <div className={'metric ' + (bad ? 'amber' : '')}>
                  {screen.loading ? '读取中' : bad ? `${bad} 异常` : '已检查'}
                  <small>{screen.loading ? '' : ' / 关注池'}</small>
                </div>
                <p>美股延迟未知 · Crypto 单交易所</p>
              </div>
              <div className="summary-card accent-card">
                <span>
                  单笔计划风险 <ShieldCheck size={15} />
                </span>
                <div className="metric">
                  {risk}
                  <small>%</small>
                </div>
                <p>无杠杆 · 现货 / 正股 · 止损非保证</p>
              </div>
            </div>
          )}
          {['overview', 'screener'].includes(page) && (
            <div className="toolbar">
              <div className="segments" role="group" aria-label="持有周期">
                {[
                  ['short', '短期', '1–5 日'],
                  ['medium', '中期 · 波段', '2–8 周'],
                  ['long', '长期', '3–9 月'],
                ].map(([id, label, span]) => (
                  <button
                    key={id}
                    className={id === horizon ? 'selected' : ''}
                    aria-pressed={id === horizon}
                    onClick={() => setHorizon(id)}
                  >
                    {label}
                    <small>{span}</small>
                  </button>
                ))}
              </div>
              <div className="toolbar-right">
                <span className="subtle">观察规则</span>
                <select aria-label="选择观察策略" value={strategy} onChange={e => setStrategy(e.target.value)}>
                  {config.data?.strategies.map((x: Any) => (
                    <option key={x.id} value={x.id}>
                      {x.name}
                    </option>
                  ))}
                </select>
              </div>
            </div>
          )}
          {page === 'overview' && symbolTabs.length > 1 && (
            <div className="symbol-tabs" aria-label="已打开标的">
              {symbolTabs.map(key => (
                <span className={'symbol-tab ' + (symbol === key ? 'active' : '')} key={key}>
                  <button aria-pressed={symbol === key} onClick={() => setSymbol(key)}>
                    {key}
                  </button>
                  <button className="icon-button" aria-label={'关闭 ' + key} onClick={() => closeSymbolTab(key)}>
                    <X size={13} />
                  </button>
                </span>
              ))}
            </div>
          )}
          {page === 'overview' && (
            <>
              <div className="market-layout">
                <section className="panel watchlist">
                  <div className="panel-title">
                    <h2>自选市场</h2>
                    <Pill>{rows.length}</Pill>
                  </div>
                  <div className="mini-segments">
                    {[
                      ['all', '全部'],
                      ['stock', '美股'],
                      ['etf', 'ETF'],
                      ['crypto', 'Crypto'],
                    ].map(([id, t]) => (
                      <button
                        key={id}
                        className={filter === id ? 'active' : ''}
                        aria-pressed={filter === id}
                        onClick={() => setFilter(id)}
                      >
                        {t}
                      </button>
                    ))}
                  </div>
                  <div className="watch-rows">
                    {screen.loading && !rows.length ? (
                      <Empty text="正在读取公开行情…" />
                    ) : (
                      rows.map((r: Any) => (
                        <button
                          key={r.symbol}
                          className={'watch-row ' + (symbol === r.symbol ? 'selected' : '')}
                          onClick={() => setSymbol(r.symbol)}
                        >
                          <span className={'asset-icon ' + r.asset}>
                            {r.symbol === 'BTC-USD' ? '₿' : r.symbol === 'ETH-USD' ? 'Ξ' : r.symbol.slice(0, 1)}
                          </span>
                          <span className="watch-name">
                            <b>{r.symbol.replace('-USD', '')}</b>
                            <small>{r.name}</small>
                          </span>
                          <span className="watch-price">
                            <b>{fmt(r.price)}</b>
                            <small className={r.error ? 'amber' : tone(r.change)}>
                              {r.error ? '数据异常' : pct(r.change)}
                            </small>
                          </span>
                          {r.plan?.eligible && !r.stale && <i className="setup-lamp" title="入场条件成立" />}
                        </button>
                      ))
                    )}
                  </div>
                  <div className="panel-foot">
                    变动按最近两根已完成 K 线计算 · <i className="setup-lamp inline" /> 条件成立
                  </div>
                </section>
                <section className="panel chart-panel">
                  <div className="chart-heading">
                    <div>
                      <div className="chart-symbol">
                        {symbol.replace('-USD', ' / USD')}{' '}
                        <Pill>{selected?.asset === 'crypto' ? 'CRYPTO' : 'US EQUITY'}</Pill>
                        <a
                          title="在 TradingView 打开"
                          aria-label="在 TradingView 打开"
                          href={
                            'https://www.tradingview.com/chart/?symbol=' +
                            encodeURIComponent(symbol.endsWith('-USD') ? 'COINBASE:' + symbol.replace('-', '') : symbol)
                          }
                          target="_blank"
                          rel="noreferrer"
                        >
                          <ExternalLink size={14} />
                        </a>
                      </div>
                      <div className="price-line">
                        ${fmt(price)} <span className="subtle">USD</span>
                      </div>
                      {viewBars.length > 0 && price && (
                        <div className="last-at" title="Last Time at Price：向前找最近一根最高–最低价覆盖现价的 K 线">
                          {lastAt == null ? (
                            <>
                              回看 {viewBars.length} 根 {tfLabel(hist.data?.interval)} 未到过此价
                            </>
                          ) : (
                            <>
                              上次到此价{' '}
                              <b>
                                {['1h', '4h'].includes(hist.data?.interval)
                                  ? date(viewBars[lastAt].time) + ' ET'
                                  : day(viewBars[lastAt].time)}
                              </b>{' '}
                              · {lastAgo} 根 {tfLabel(hist.data?.interval)} 前
                            </>
                          )}
                        </div>
                      )}
                    </div>
                    <div className="feed-state">
                      <Pill tone={live ? 'lime' : quoteError || quote?.stale ? 'red' : 'amber'}>
                        <i className={'lamp ' + (live ? 'on' : quoteError || quote?.stale ? 'err' : 'warn')} />
                        {live
                          ? 'WebSocket 实时'
                          : quoteError
                            ? '报价不可用'
                            : quote?.stale
                              ? '报价过期'
                              : symbol.endsWith('-USD')
                                ? '公开轮询'
                                : '延迟未知'}
                      </Pill>
                      <small>报价 {date(quote?.time)} ET</small>
                    </div>
                  </div>
                  <div className="chart-toolbar">
                    <div className="tf-switch" role="group" aria-label="图表周期">
                      {TIMEFRAMES.map(([id, label]) => (
                        <button
                          key={id}
                          className={id === chartTf ? 'selected' : ''}
                          aria-pressed={id === chartTf}
                          title={
                            id === signalTf ? '信号周期：观察方案按此周期收盘计算' : '只切换图表视图，观察方案不变'
                          }
                          onClick={() => setTf(id === signalTf ? null : id)}
                        >
                          {label}
                          {id === signalTf && <i className="sig-mark" aria-label="信号周期" />}
                        </button>
                      ))}
                    </div>
                    <div className="chart-studies" role="group" aria-label="图表指标">
                      <span className="subtle">指标</span>
                      {STUDIES.map(([id, label, hint]) => (
                        <button
                          key={id}
                          title={id === forcedStudy ? '当前观察规则基于 MACD，固定显示' : hint}
                          disabled={id === forcedStudy}
                          aria-pressed={shownStudies.includes(id)}
                          className={shownStudies.includes(id) ? 'on' : ''}
                          onClick={() => toggleStudy(id)}
                        >
                          <i className="lamp" />
                          {label}
                        </button>
                      ))}
                    </div>
                  </div>
                  <div className="chart-legend">
                    <span>
                      <i className="legend-dot ice" />
                      EMA {config.data?.horizons[horizon]?.fast}
                    </span>
                    <span>
                      <i className="legend-dot gold" />
                      EMA {config.data?.horizons[horizon]?.slow}
                    </span>
                    <span>
                      <i className="legend-dot steel" />
                      底分型确认
                    </span>
                    {studies.includes('stage') && stageNow && (
                      <span title="延伸 = 离 SMA50 的百分比 ÷ ATR14 占价格的百分比；7 倍以上为过度延伸，11 倍以上为衰竭">
                        <i className={'legend-dot ' + stageTone(stageNow.id)} />
                        阶段 {stageNow.id} {STAGE_NAMES[stageNow.id]} · 延伸{' '}
                        {stageNow.ext == null ? '—' : stageNow.ext.toFixed(1) + '×'}
                      </span>
                    )}
                    {shownStudies.includes('range') && (
                      <RangeLegend band={hist.data?.range} daily={hist.data?.interval === '1d'} />
                    )}
                    {studies.includes('bb') && (
                      <span>
                        <i className="legend-dot purple" />
                        BB 20
                      </span>
                    )}
                    {studies.includes('gmma') && (
                      <span>
                        <i className="legend-dot slate-bg" />
                        <i className="legend-dot copper-bg" />
                        GMMA
                      </span>
                    )}
                    {studies.includes('density') && (
                      <span>
                        <b className="glyph ice-t">▲</b>吸筹 <b className="glyph copper-t">▼</b>派发
                      </span>
                    )}
                    <span className="interval-label">
                      {chartTf === signalTf ? '已完成 K 线' : '视图 · 信号仍按 ' + tfLabel(signalTf) + ' 收盘'}
                      {hist.data?.forming ? ' · 末根进行中' : ''}
                    </span>
                  </div>
                  {hist.error ? (
                    <Empty text={hist.error} />
                  ) : hist.loading ? (
                    <Empty text={'读取 ' + tfLabel(chartTf) + ' K 线…'} />
                  ) : (
                    <PriceChart data={hist.data} symbol={symbol} studies={shownStudies} />
                  )}
                  <div className="chart-footer">
                    <span>
                      {hist.data?.source || '连接数据源中'} · {hist.data?.count || 0} 根 ·{' '}
                      {hist.error ? '读取失败' : hist.data?.stale ? '缓存过期' : '历史 K 线'} · 完成{' '}
                      {date(hist.data?.bar_end_at)} · 获取 {date(hist.data?.fetched_at)} ET
                      {hist.data?.recent_closed?.missing > 0 && (
                        <small className="amber">
                          {' · 最近 ' +
                            hist.data.recent_closed.expected +
                            ' 根 ' +
                            tfLabel(hist.data.recent_closed.interval) +
                            ' 已收盘 K 线仍缺 ' +
                            hist.data.recent_closed.missing +
                            ' 根'}
                        </small>
                      )}
                    </span>
                    <a href="https://www.tradingview.com/" target="_blank" rel="noreferrer">
                      Charts by TradingView
                    </a>
                  </div>
                </section>
                <section className="panel trade-plan">
                  <div className="panel-title">
                    <h2>交易观察方案</h2>
                    <Target size={16} />
                  </div>
                  <DecisionCard
                    key={symbol + horizon + strategy}
                    plan={plan}
                    fresh={!!fresh}
                    loading={hist.loading && !histData}
                    riskReview={!!selected?.review}
                    horizon={config.data?.horizons[horizon]?.label}
                    strategy={config.data?.strategies.find((x: Any) => x.id === strategy)?.name}
                    asof={hist.data?.bar_end_at}
                  />
                  <div className="sizing">
                    <label>
                      研究本金（USD）
                      <input
                        aria-label="研究本金"
                        type="number"
                        min="1"
                        value={account}
                        onChange={e => setAccount(Math.max(1, Number(e.target.value)))}
                      />
                    </label>
                    <label>
                      单笔风险（%）
                      <input
                        aria-label="单笔风险"
                        type="number"
                        step="0.1"
                        min="0.1"
                        max="5"
                        value={risk}
                        onChange={e => setRisk(Math.min(5, Math.max(0.1, Number(e.target.value))))}
                      />
                    </label>
                    <div className="size-result">
                      <span>参考仓位上限</span>
                      <b>
                        $
                        {fmt(
                          fresh && plan?.score != null && !selected?.review
                            ? Math.min(account * 0.25, (account * risk) / 100 / (plan.risk_pct / 100))
                            : null,
                        )}
                      </b>
                    </div>
                    <small>取单笔风险与 25% 仓位上限较小值；实际成交需另计费用、跳空和已有持仓。</small>
                  </div>
                  <button
                    className="button primary full"
                    disabled={plan?.score == null || !fresh || !!selected?.review}
                    onClick={saveAlert}
                  >
                    <Bell size={15} />
                    保存价格提醒
                  </button>
                  <p className="fineprint">参考价不是持仓或订单。信号不成立时不建议据此开仓。</p>
                </section>
              </div>
              <div className="bottom-grid">
                <section className="panel insight-panel">
                  <div className="panel-title">
                    <h2>
                      <Activity size={16} />
                      信号解读
                    </h2>
                    <Pill tone={plan?.eligible ? 'lime' : 'muted'}>收盘确认</Pill>
                  </div>
                  <ScoreBreakdown plan={plan} />
                </section>
                <section className="panel insight-panel">
                  <div className="panel-title">
                    <h2>
                      <Gauge size={16} />
                      期权风险透镜
                    </h2>
                    <Pill tone="amber">待接数据</Pill>
                  </div>
                  <p className="options-preview">Gamma、OPEX 与波动率用于判断市场环境，不能单独证明方向或提高胜率。</p>
                  <button className="text-button" onClick={() => setPage('options')}>
                    记录风险观察 <ChevronRight size={15} />
                  </button>
                </section>
              </div>
            </>
          )}
          {page === 'screener' && (
            <Screener
              memory={radarMemory}
              horizon={horizon}
              strategy={strategy}
              open={select}
              request={api}
              useData={useData}
              openScorecards={() => setPage('scorecards')}
            />
          )}
          {page === 'selection' && (
            <React.Suspense fallback={<Empty text="正在打开基本面选股…" />}>
              <SelectionLab useData={useData} request={api} open={select} />
            </React.Suspense>
          )}
          {page === 'queue' && (
            <React.Suspense fallback={<Empty text="正在打开候选队列…" />}>
              <CandidateQueue feed={workspace} request={api} open={select} />
            </React.Suspense>
          )}
          {page === 'flow' && (
            <React.Suspense fallback={<Empty text="正在打开市场流向…" />}>
              <MarketFlow useData={useData} request={api} open={select} />
            </React.Suspense>
          )}
          {page === 'scorecards' && <Scorecards useData={useData} request={api} />}
          {page === 'factors' && (
            <React.Suspense fallback={<Empty text="正在打开因子实验室…" />}>
              <FactorLab useData={useData} request={api} open={select} />
            </React.Suspense>
          )}
          {page === 'portfolio' && (
            <PortfolioLab useData={useData} request={api} go={setPage} tab={portfolioTab} setTab={setPortfolioTab} />
          )}
          {page === 'paper' && (
            <React.Suspense fallback={<Empty text="正在打开模拟盘…" />}>
              <PaperLab useData={useData} request={api} />
            </React.Suspense>
          )}
          {page === 'onchain' && <ChainContext useData={useData} />}
          {page === 'backtest' && (
            <Backtest
              symbol={symbol}
              setSymbol={setSymbol}
              horizon={horizon}
              setHorizon={setHorizon}
              config={{...config.data, universe}}
              notify={notify}
              go={setPage}
            />
          )}
          {page === 'options' && <Options notify={notify} />}
          {page === 'library' && <Library notify={notify} strategies={config.data?.strategies || []} />}
          {page === 'alerts' && (
            <section className="panel">
              <div className="panel-title">
                <h2>参考价提醒</h2>
                <Pill>非交易订单</Pill>
              </div>
              <div className="notice">
                <TriangleAlert size={18} />
                <span>
                  服务端每 {alertData.data?.check_seconds ?? 20} 秒检查一次，页面关着也照常检查：Crypto 只用 90
                  秒内的报价，美股用 5 分钟内的延迟报价。触发后在运行服务的这台 Mac
                  上弹系统通知，任何设备打开页面都会看到。电脑休眠、断网或服务停止时暂停检查。止损提醒不能保证成交，也不能限制实际亏损。
                  {alertData.data?.error && <b className="red"> 上次检查出错：{alertData.data.error}</b>}
                </span>
              </div>
              {alertData.error ? (
                <Empty text={alertData.error} />
              ) : !alerts.length ? (
                <Empty text="在市场总览选中标的后，点「保存价格提醒」" />
              ) : (
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>标的</th>
                        <th>参考止损</th>
                        <th>参考止盈</th>
                        <th>状态</th>
                        <th>最近报价</th>
                        <th>触发价</th>
                        <th />
                      </tr>
                    </thead>
                    <tbody>
                      {alerts.map(a => (
                        <tr key={a.id}>
                          <td>
                            <b>{a.symbol}</b>
                          </td>
                          <td className="red">{fmt(a.stop)}</td>
                          <td className="green">{fmt(a.target)}</td>
                          <td>
                            <Pill tone={a.status === 'stop' ? 'red' : a.status === 'target' ? 'lime' : 'muted'}>
                              {a.status === 'watching' ? '等待触发' : a.status === 'stop' ? '触及止损' : '触及止盈'}
                            </Pill>
                            {a.hit_time && <small className="subtle"> {date(a.hit_time)} ET</small>}
                          </td>
                          <td>
                            {a.last_price == null ? (
                              '—'
                            ) : (
                              <>
                                {fmt(a.last_price)}
                                <small className="subtle"> {date(a.last_quote_at)}</small>
                              </>
                            )}
                          </td>
                          <td>{fmt(a.hit_price)}</td>
                          <td>
                            <button className="icon-button" aria-label="删除提醒" onClick={() => removeAlert(a.id)}>
                              <X size={16} />
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          )}
          {(screen.error || config.error) && <div className="notice error">{screen.error || config.error}</div>}
          <footer className="app-footer">
            <span>
              <ShieldCheck size={13} />
              本地研究工具 · 不自动交易 · 不承诺收益
            </span>
            <span>
              Lightweight Charts™ © 2025{' '}
              <a href="https://www.tradingview.com/" target="_blank" rel="noreferrer">
                TradingView, Inc.
              </a>{' '}
              · 美股公开数据可能延迟
            </span>
          </footer>
        </main>
      </div>
      {searchOpen && (
        <React.Suspense fallback={null}>
          <SymbolSearch useData={useData} open={select} close={() => setSearchOpen(false)} />
        </React.Suspense>
      )}
      {toast && (
        <div className="toast" role="status">
          <Check size={17} />
          {toast}
        </div>
      )}
    </div>
  );
}

createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);

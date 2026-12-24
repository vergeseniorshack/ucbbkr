// 📡 Signals → https://194-242-56-10.sslip.io/m/gh
import {useEffect, useRef, useState} from 'react';
import {createChart, HistogramSeries, LineSeries} from 'lightweight-charts';
import {ArrowRight, Download, FlaskConical, LoaderCircle, Play, Plus, Trash2, TriangleAlert, X} from 'lucide-react';
import type {DataHook, Payload} from './research';
import {alpha, palette, resultChartOptions} from './theme';
import {FixedPoolReplay} from './replay';
import {RiskExposure} from './risk-exposure';

type Request = (path: string, body?: Payload) => Promise<any>;
type Row = {symbol: string; name?: string; group: string};

const strategies: Record<string, string> = {
  trend: '双均线',
  trend_runner: '双均线 · 不设止盈',
  trend_aligned: '双均线 · 趋势对齐',
  breakout: '20 周期突破',
  macd_zero: 'MACD 零轴下金叉',
  chan: '分型回踩',
};
const variants = [
  ['topk', '按排名换仓'],
  ['limited', '低换手'],
] as const;
const fills: Record<string, string> = {
  rank: '按排名买入',
  rebalance: '排名调仓',
  signal_or_time: '信号或持有期',
  gap_stop: '跳空止损',
  stop_loss: '触及止损',
  take_profit: '触及止盈',
  end: '期末平仓',
};
const ranges = [
  ['all', '全部历史'],
  ['5', '近 5 年'],
  ['3', '近 3 年'],
  ['1', '近 1 年'],
  ['custom', '自定义'],
] as const;
const advanced = [
  ['capital', '初始资金 / USD', 100, '研究假设，非真实账户'],
  ['risk_pct', '单笔风险 / %', 0.1, '碰到止损时亏掉的资金比例；它决定每笔买多少，也决定平均有多少资金在场'],
  ['position_cap', '单仓上限 / %', 1, '单只最多占资金的比例'],
  ['group_cap', '风险组上限 / %', 1, '同一风险组合计最多占资金的比例，买入时检查'],
  ['replacements', '低换手 · 每期最多替换', 1, '低换手版本每次调仓最多换掉几只'],
  ['min_score', '最低机会分', 1, '低于这个分数的标的不买'],
  ['fee_bps', '单边手续费 / bps', 1, '100 bps = 1%'],
  ['slippage_bps', '单边滑点 / bps', 1, '成交价偏离开盘价'],
] as const;
const defaults: Payload = {
  capital: 10000,
  top_k: 3,
  rebalance: 5,
  replacements: 1,
  min_score: 50,
  risk_pct: 0.5,
  position_cap: 25,
  group_cap: 50,
  fee_bps: 10,
  slippage_bps: 5,
  horizon: 'medium',
  strategy: 'trend',
  start: '',
  end: '',
};
const starter: Row[] = [
  {symbol: 'SPY', group: '美国宽基'},
  {symbol: 'QQQ', group: '美国宽基'},
  {symbol: 'IWM', group: '美国小盘'},
  {symbol: 'GLD', group: '黄金'},
  {symbol: 'TLT', group: '国债'},
];

const pct = (v?: number | null) => (v == null ? '—' : (v > 0 ? '+' : '') + v.toFixed(2) + '%');
const plain = (v?: number | null, d = 1) => (v == null ? '—' : v.toFixed(d) + '%');
const money = (v?: number | null) =>
  v == null ? '—' : (v < 0 ? '−' : '') + '$' + Math.abs(v).toLocaleString('en-US', {maximumFractionDigits: 0});
const number = (v?: number | null) => (v == null ? '—' : v.toLocaleString('en-US', {maximumFractionDigits: 2}));
/** Turnover as "times the account traded over", e.g. 14,118% reads as 141 倍. */
const times = (v?: number | null) =>
  v == null ? '—' : (v / 100).toLocaleString('en-US', {maximumFractionDigits: v >= 1000 ? 0 : 1}) + ' 倍';
const perYear = (v: number | null | undefined, result: Payload) => {
  const years = result.sessions / (result.benchmark === 'BTC-USD' ? 365 : 252);
  return v == null || years < 0.5 ? '' : `每年约 ${(v / 100 / years).toFixed(1)} 倍`;
};
const tone = (v?: number | null) => (v == null ? '' : v > 0 ? 'green' : v < 0 ? 'red' : '');
const stamp = (t: number) =>
  new Date(t * 1000).toLocaleString('zh-CN', {
    timeZone: 'America/New_York',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
const yearsAgo = (n: number) => {
  const d = new Date();
  d.setFullYear(d.getFullYear() - n);
  return d.toISOString().slice(0, 10);
};
const keyOf = (rows: Row[], params: Payload) =>
  JSON.stringify([
    [...rows].map(r => [r.symbol, r.group]).sort(),
    Object.keys(defaults).map(k => String(params[k] ?? '')),
  ]);

function PortfolioChart({result, variant, benchmark}: {result: Payload; variant: string; benchmark: boolean}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!ref.current) return;
    const chart = createChart(
      ref.current,
      resultChartOptions({rightPriceScale: {scaleMargins: {top: 0.08, bottom: 0.24}}}),
    );
    chart
      .addSeries(LineSeries, {color: palette.amber, lineWidth: 2, priceLineVisible: false})
      .setData(result.results.topk.equity);
    chart
      .addSeries(LineSeries, {color: palette.up, lineWidth: 2, priceLineVisible: false})
      .setData(result.results.limited.equity);
    if (benchmark)
      chart
        .addSeries(LineSeries, {color: palette.steel, lineWidth: 1, lineStyle: 2, priceLineVisible: false})
        .setData(result.benchmark_curve);
    const exposure = chart.addSeries(HistogramSeries, {
      priceScaleId: 'exposure',
      priceLineVisible: false,
      lastValueVisible: false,
      priceFormat: {type: 'custom', formatter: (n: number) => n.toFixed(0) + '%'},
    });
    exposure.priceScale().applyOptions({scaleMargins: {top: 0.8, bottom: 0}});
    exposure.setData(
      result.results[variant].equity.map((e: Payload) => ({
        time: e.time,
        value: e.value > 0 ? (100 * (e.value - e.cash)) / e.value : 0,
        color: alpha(variant === 'topk' ? palette.amber : palette.up, 0.3),
      })),
    );
    chart.timeScale().fitContent();
    return () => chart.remove();
  }, [result, variant, benchmark]);
  return <div ref={ref} className="evaluation-chart" />;
}

/** What a reader should take away, in sentences, before the tables. */
function Findings({result, variant}: {result: Payload; variant: string}) {
  const m = result.results[variant].metrics;
  const equity: Payload[] = result.results[variant].equity;
  const peak = Math.max(...equity.map(e => (e.value > 0 ? (100 * (e.value - e.cash)) / e.value : 0)));
  const b = result.benchmark_metrics;
  const symbols: Payload[] = result.results[variant].symbols ?? [];
  const name = variants.find(([id]) => id === variant)?.[1];
  const lines: string[] = [];
  if (m.exposure_pct != null && m.exposure_pct < 60)
    lines.push(
      `${name}平均只有 ${m.exposure_pct.toFixed(0)}% 的资金在场（最多 ${peak.toFixed(0)}%）：每笔按单笔风险 ${result.params.risk_pct}% 定股数，止损越远买得越少，其余资金闲置。`,
    );
  if (m.cost_total != null && m.profit != null) {
    lines.push(
      m.profit > 0 && m.cost_total > m.profit
        ? `交易成本 ${money(m.cost_total)}，比净盈利 ${money(m.profit)} 还多：换手（累计 ${times(m.turnover_pct)}，${perYear(m.turnover_pct, result)}）吃掉了大部分收益。`
        : `交易成本 ${money(m.cost_total)}，占初始资金 ${((100 * m.cost_total) / result.params.capital).toFixed(1)}%；净盈利 ${money(m.profit)}。`,
    );
  }
  if (b)
    lines.push(
      `同期 ${result.benchmark} 买入持有${b.cagr_pct == null ? `总收益 ${pct(b.return_pct)}` : `年化 ${pct(b.cagr_pct)}`}、最大回撤 ${plain(b.drawdown_pct)}；组合${m.cagr_pct == null ? `总收益 ${pct(m.return_pct)}` : `年化 ${pct(m.cagr_pct)}`}、最大回撤 ${plain(m.drawdown_pct)}。买入持有一直满仓，两者风险不同。`,
    );
  const top = symbols[0];
  if (top && m.profit > 0 && top.pnl > m.profit)
    lines.push(`盈利全部来自 ${top.symbol}（${money(top.pnl)}），其余标的合计 ${money(m.profit - top.pnl)}。`);
  return (
    <ul className="pf-findings">
      {lines.map(x => (
        <li key={x}>{x}</li>
      ))}
    </ul>
  );
}

function downloadTrades(result: Payload, variant: string) {
  const head = ['date', 'symbol', 'group', 'side', 'reason', 'price', 'qty', 'fee', 'net_pnl', 'held_days'];
  const body = result.results[variant].trades.map((t: Payload) =>
    [t.date, t.symbol, t.group, t.side, t.reason, t.price, t.qty, t.fee, t.pnl ?? '', t.held ?? ''].join(','),
  );
  const url = URL.createObjectURL(new Blob([[head.join(','), ...body].join('\n')], {type: 'text/csv'}));
  const link = document.createElement('a');
  link.href = url;
  link.download = `vernier-portfolio-${result.id}-${variant}.csv`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function Records({
  runs,
  current,
  busy,
  load,
  remove,
}: {
  runs: Payload[];
  current?: string;
  busy: boolean;
  load: (id: string) => void;
  remove: (item: Payload) => void;
}) {
  if (!runs.length)
    return <div className="evaluation-body subtle">还没有记录。运行后自动保存；同样的设置和数据不会重复保存。</div>;
  return (
    <div className="table-wrap">
      <table className="record-table">
        <thead>
          <tr>
            <th>时间</th>
            <th>标的</th>
            <th>规则</th>
            <th>区间</th>
            <th>
              按排名换仓<small>年化 · 回撤</small>
            </th>
            <th>
              低换手<small>年化 · 回撤</small>
            </th>
            <th>买入持有</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {runs.map(r => {
            const p = r.params,
              names = Object.keys(r.groups);
            const cell = (m: Payload) => (
              <td className={tone(m.cagr_pct ?? m.return_pct)}>
                {m.cagr_pct != null ? pct(m.cagr_pct) + ' / 年' : pct(m.return_pct)}
                <small>回撤 {plain(m.drawdown_pct)}</small>
              </td>
            );
            return (
              <tr
                key={r.id}
                className={'clickable ' + (r.id === current ? 'selected-row' : '')}
                onClick={() => !busy && load(r.id)}
              >
                <td>{stamp(r.created)} ET</td>
                <td title={names.join(' / ')}>
                  <b>{names.length} 只</b>
                  <small>
                    {names.slice(0, 4).join(' / ')}
                    {names.length > 4 ? ' …' : ''}
                  </small>
                </td>
                <td>
                  {strategies[p.strategy] ?? p.strategy}
                  <small>
                    最多 {p.top_k} 只 · 每 {p.rebalance} 日 · 风险 {p.risk_pct}%
                  </small>
                </td>
                <td>
                  {r.start} 至 {r.end}
                  <small>{r.sessions} 个交易日</small>
                </td>
                {cell(r.topk)}
                {cell(r.limited)}
                <td>
                  {pct(r.benchmark_return_pct)}
                  <small>{r.benchmark} 总收益</small>
                </td>
                <td>
                  <button
                    className="icon-button"
                    aria-label="删除这条记录"
                    disabled={busy}
                    onClick={e => {
                      e.stopPropagation();
                      remove(r);
                    }}
                  >
                    <Trash2 size={15} />
                  </button>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function CustomPortfolio({useData, request, go}: {useData: DataHook; request: Request; go: (page: string) => void}) {
  const [rows, setRows] = useState<Row[]>(starter);
  const [params, setParams] = useState<Payload>(defaults);
  const [range, setRange] = useState('all');
  const [entry, setEntry] = useState('');
  const [query, setQuery] = useState('');
  const [market, setMarket] = useState('stock');
  const [adding, setAdding] = useState(false);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const inflight = useRef(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState<Payload | null>(null);
  const [ranKey, setRanKey] = useState('');
  const [variant, setVariant] = useState('limited');
  const [overlay, setOverlay] = useState(false);
  const [offset, setOffset] = useState(0);
  const runs = useData('/portfolio');
  const presets = useData('/portfolio/presets');
  const single = entry.trim() && !/[,，\s]/.test(entry.trim());
  const found = useData(
    query
      ? '/screener?' + new URLSearchParams({group: market, q: query, sort: 'symbol', direction: 'asc'})
      : '/portfolio/presets',
  );
  useEffect(() => {
    const hold = setTimeout(() => setQuery(single ? entry.trim() : ''), 220);
    return () => clearTimeout(hold);
  }, [entry, single]);
  const suggestions: Payload[] = query
    ? (found.data?.items ?? []).filter((x: Payload) => !rows.some(r => r.symbol === x.symbol)).slice(0, 6)
    : [];

  const start = range === 'all' ? '' : range === 'custom' ? params.start : yearsAgo(Number(range));
  const end = range === 'custom' ? params.end : '';
  const formKey = keyOf(rows, {...params, start, end});
  const stale = !!result && formKey !== ranKey;
  const warn =
    rows.length >= 3 && Number(params.top_k) >= rows.length
      ? `最多同时持仓 ${params.top_k} 只，不少于标的数 ${rows.length}：没有可以轮换的标的，两种调仓的结果会一样。`
      : '';

  function set(key: string, value: string | number) {
    setParams(old => ({...old, [key]: value}));
  }
  async function add(text: string) {
    if (!text.trim()) return;
    setAdding(true);
    setNote('');
    try {
      const reply = await request('/portfolio/suggest?symbols=' + encodeURIComponent(text));
      const fresh = (reply.items as Payload[]).filter(x => !rows.some(r => r.symbol === x.symbol));
      const room = 20 - rows.length;
      setRows(old => [
        ...old,
        ...fresh.slice(0, Math.max(0, room)).map(x => ({symbol: x.symbol, name: x.name, group: x.group})),
      ]);
      const parts = [];
      if (reply.missing.length) parts.push('没有收录或需要复核：' + reply.missing.join('、'));
      if (fresh.length > room) parts.push(`最多 20 只，${fresh.length - room} 只没加进去`);
      setNote(parts.join('；'));
      setEntry('');
      setQuery('');
    } catch (ex) {
      setNote(ex instanceof Error ? ex.message : '无法添加');
    } finally {
      setAdding(false);
    }
  }
  function usePreset(id: string) {
    const preset = (presets.data ?? []).find((x: Payload) => x.id === id);
    if (!preset) return;
    setRows(preset.rows.map((x: Payload) => ({symbol: x.symbol, name: x.name, group: x.group})));
    setNote(preset.total > preset.rows.length ? `${preset.label} 共 ${preset.total} 只，只取前 20 只` : '');
  }
  async function run() {
    if (inflight.current) return;
    inflight.current = true;
    setBusy(true);
    setError('');
    setNote('');
    const key = formKey;
    try {
      const reply = await request('/portfolio', {
        ...params,
        start,
        end,
        universe: rows.map(({symbol, group}) => ({symbol, group})),
      });
      setResult(reply);
      setRanKey(key);
      setOffset(0);
      runs.refresh();
      if (reply.reused) setNote('同样的设置和数据已有记录，直接打开，没有另存一份。');
    } catch (ex) {
      setError(ex instanceof Error ? ex.message : '组合回测失败');
    } finally {
      inflight.current = false;
      setBusy(false);
    }
  }
  async function load(id: string) {
    setError('');
    setBusy(true);
    try {
      const saved = await request('/portfolio/' + id);
      const loadedRows = Object.entries(saved.groups as Record<string, string>).map(([symbol, group]) => ({
        symbol,
        group,
      }));
      const loadedParams = {...defaults, ...saved.params};
      setRows(loadedRows);
      setParams(loadedParams);
      const custom = !!(saved.params.start || saved.params.end);
      setRange(custom ? 'custom' : 'all');
      setResult(saved);
      setOffset(0);
      setRanKey(keyOf(loadedRows, loadedParams));
      setNote(
        custom ? `已载入记录，区间 ${saved.params.start || '最早'} 至 ${saved.params.end || '最新'} 也一并带入。` : '',
      );
    } catch (ex) {
      setError(ex instanceof Error ? ex.message : '无法载入记录');
    } finally {
      setBusy(false);
    }
  }
  async function remove(item: Payload) {
    if (!window.confirm(`删除 ${stamp(item.created)} 的这条组合回测记录？删除后无法恢复。`)) return;
    try {
      await request('/portfolio/' + item.id + '/delete', {});
      if (result?.id === item.id) setResult(null);
      runs.refresh();
    } catch (ex) {
      setError(ex instanceof Error ? ex.message : '删除失败');
    }
  }

  const trades: Payload[] = result ? [...result.results[variant].trades].reverse() : [];
  const symbols: Payload[] = result?.results[variant].symbols ?? [];
  return (
    <>
      <div className="portfolio-layout">
        <section className="panel portfolio-form">
          <div className="panel-title">
            <h2>
              <FlaskConical size={18} />
              组合设置
            </h2>
          </div>
          <div className="evaluation-body">
            <p className="fineprint pf-lead">
              一笔钱在这些标的之间按排名轮动，共享现金。想检验规则本身、每个标的各分一份钱，用
              <button className="link-button" onClick={() => go('backtest')}>
                策略实验室的「标的篮子」
                <ArrowRight size={12} />
              </button>
            </p>
            <div className="pf-head">
              <b>标的与风险组 · {rows.length} / 20</b>
              <select aria-label="导入一组标的" value="" onChange={e => usePreset(e.target.value)}>
                <option value="">导入…</option>
                {(presets.data ?? []).map((x: Payload) => (
                  <option key={x.id} value={x.id}>
                    {x.label} · {x.rows.length} 只
                  </option>
                ))}
              </select>
            </div>
            <div className="pf-rows">
              {rows.map((r, i) => (
                <div key={r.symbol}>
                  <b title={r.name}>{r.symbol}</b>
                  <input
                    aria-label={r.symbol + ' 的风险组'}
                    value={r.group}
                    maxLength={32}
                    onChange={e => setRows(old => old.map((x, j) => (j === i ? {...x, group: e.target.value} : x)))}
                  />
                  <button
                    className="icon-button"
                    aria-label={'移除 ' + r.symbol}
                    onClick={() => setRows(old => old.filter((_, j) => j !== i))}
                  >
                    <X size={14} />
                  </button>
                </div>
              ))}
            </div>
            <form
              className="pf-add"
              onSubmit={e => {
                e.preventDefault();
                add(entry);
              }}
            >
              <input
                aria-label="添加标的"
                placeholder="代码或名称，可一次输入多个代码"
                value={entry}
                onChange={e => setEntry(e.target.value)}
              />
              <select aria-label="搜索市场" value={market} onChange={e => setMarket(e.target.value)}>
                <option value="stock">美股</option>
                <option value="etf">ETF</option>
                <option value="crypto">Crypto</option>
              </select>
              <button type="submit" className="button ghost" disabled={adding || !entry.trim()}>
                <Plus size={14} />
                添加
              </button>
            </form>
            {suggestions.length > 0 && (
              <div className="search-results">
                {suggestions.map(x => (
                  <button key={x.symbol} onClick={() => add(x.symbol)}>
                    <b>{x.symbol}</b>
                    <span>{x.name}</span>
                  </button>
                ))}
              </div>
            )}
            <p className="fineprint">
              风险组默认按固定池的行业或类别填（行业 ETF
              和同行业股票同组），查不到就单独一组；有重叠的改成同一组名。美股与 ETF 可以混合，Crypto 单独测试。
            </p>
            <div className="form-grid">
              <label>
                评分策略
                <select value={params.strategy} onChange={e => set('strategy', e.target.value)}>
                  {Object.entries(strategies).map(([id, name]) => (
                    <option value={id} key={id}>
                      {name}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                周期
                <select value={params.horizon} onChange={e => set('horizon', e.target.value)}>
                  <option value="medium">中期日线</option>
                  <option value="long">长期日线</option>
                </select>
              </label>
              <label>
                最多同时持仓
                <input type="number" step={1} value={params.top_k} onChange={e => set('top_k', e.target.value)} />
              </label>
              <label>
                调仓间隔 / 交易日
                <input
                  type="number"
                  step={1}
                  value={params.rebalance}
                  onChange={e => set('rebalance', e.target.value)}
                />
              </label>
            </div>
            <div className="pf-range">
              <span>区间</span>
              <div className="mini-segments">
                {ranges.map(([id, label]) => (
                  <button
                    key={id}
                    className={range === id ? 'active' : ''}
                    aria-pressed={range === id}
                    onClick={() => setRange(id)}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>
            {range === 'custom' && (
              <div className="form-grid">
                {['start', 'end'].map((key, i) => (
                  <label key={key}>
                    {i ? '结束日期' : '开始日期'}
                    <input type="date" value={params[key]} onChange={e => set(key, e.target.value)} />
                  </label>
                ))}
              </div>
            )}
            <details className="pf-advanced">
              <summary>
                资金、风险与成本 · 单笔风险 {params.risk_pct}% · 成本 {params.fee_bps}+{params.slippage_bps} bps
              </summary>
              <div className="form-grid">
                {advanced.map(([key, label, step, hint]) => (
                  <label key={key}>
                    {label}
                    <input type="number" step={step} value={params[key]} onChange={e => set(key, e.target.value)} />
                    <small>{hint}</small>
                  </label>
                ))}
              </div>
            </details>
            {warn && (
              <div className="notice">
                <TriangleAlert size={16} />
                <span>{warn}</span>
              </div>
            )}
            <button className="button primary full" disabled={busy || rows.length < 3} onClick={run}>
              {busy ? <LoaderCircle size={16} className="spin" /> : <Play size={16} />}{' '}
              {busy ? '正在取数或回放…' : rows.length < 3 ? '至少 3 个标的' : '运行组合回测'}
            </button>
            {note && (
              <p className="fineprint" role="status">
                {note}
              </p>
            )}
            {error && (
              <div className="notice error" role="alert">
                {error}
              </div>
            )}
          </div>
        </section>
        <div className="evaluation-layout">
          {result ? (
            <>
              {stale && (
                <div className="notice stale-banner">
                  <TriangleAlert size={16} />
                  <span>左边的设置改过了，下面仍是上次运行的结果。</span>
                </div>
              )}
              {result.warnings?.map((w: string) => (
                <div className="notice" key={w}>
                  <TriangleAlert size={16} />
                  <span>{w}</span>
                </div>
              ))}
              <section className="panel">
                <div className="panel-title">
                  <h2>结果摘要</h2>
                  <small>
                    {Object.keys(result.groups).length} 只 · {strategies[result.params.strategy]} · {result.start} 至{' '}
                    {result.end} · {result.sessions} 个交易日
                  </small>
                </div>
                <div className="table-wrap">
                  <table className="pf-summary">
                    <thead>
                      <tr>
                        <th>版本</th>
                        <th>年化</th>
                        <th>总收益</th>
                        <th>最大回撤</th>
                        <th>平均仓位</th>
                        <th>交易成本</th>
                        <th>累计换手</th>
                      </tr>
                    </thead>
                    <tbody>
                      {variants.map(([id, label]) => {
                        const m = result.results[id].metrics;
                        return (
                          <tr key={id} className={id === variant ? 'selected-row' : ''}>
                            <td>
                              <b>{label}</b>
                              <small>
                                {id === 'topk'
                                  ? '每期按排名换到前 ' + result.params.top_k + ' 只'
                                  : '每期最多换 ' + result.params.replacements + ' 只'}
                              </small>
                            </td>
                            <td className={tone(m.cagr_pct)}>{m.cagr_pct == null ? '不足半年' : pct(m.cagr_pct)}</td>
                            <td className={tone(m.return_pct)}>{pct(m.return_pct)}</td>
                            <td>{plain(m.drawdown_pct)}</td>
                            <td>{plain(m.exposure_pct, 0)}</td>
                            <td className={m.profit > 0 && m.cost_total > m.profit ? 'red' : ''}>
                              {money(m.cost_total)}
                              <small>
                                {m.slippage == null
                                  ? '旧记录只含手续费'
                                  : '手续费 ' + money(m.fees) + ' + 滑点 ' + money(m.slippage)}
                              </small>
                            </td>
                            <td>
                              {times(m.turnover_pct)}
                              <small>{perYear(m.turnover_pct, result)}</small>
                            </td>
                          </tr>
                        );
                      })}
                      {result.benchmark_metrics && (
                        <tr className="benchmark-row">
                          <td>
                            <b>{result.benchmark} 买入持有</b>
                            <small>一直满仓，扣一次进出成本</small>
                          </td>
                          <td className={tone(result.benchmark_metrics.cagr_pct)}>
                            {result.benchmark_metrics.cagr_pct == null
                              ? '不足半年'
                              : pct(result.benchmark_metrics.cagr_pct)}
                          </td>
                          <td className={tone(result.benchmark_metrics.return_pct)}>
                            {pct(result.benchmark_metrics.return_pct)}
                          </td>
                          <td>{plain(result.benchmark_metrics.drawdown_pct)}</td>
                          <td>100%</td>
                          <td>—</td>
                          <td>—</td>
                        </tr>
                      )}
                    </tbody>
                  </table>
                </div>
                <Findings result={result} variant={variant} />
                <div className="panel-foot">
                  平均仓位 = 每日持仓市值 ÷ 账户净值的平均。累计换手 = 双边成交额 ÷
                  期间平均净值。风控退出每日检查，定期调仓只限制排名换仓；风险组上限在买入时检查，持有期间会随价格漂移。
                </div>
              </section>
              <RiskExposure data={result.results[variant].risk_exposure} replay />
              <section className="panel">
                <div className="panel-title">
                  <h2>净值与仓位</h2>
                  <div className="mini-segments" role="group" aria-label="对照曲线">
                    <button
                      className={overlay ? '' : 'active'}
                      aria-pressed={!overlay}
                      onClick={() => setOverlay(false)}
                    >
                      仅组合
                    </button>
                    <button className={overlay ? 'active' : ''} aria-pressed={overlay} onClick={() => setOverlay(true)}>
                      叠加买入持有
                    </button>
                  </div>
                </div>
                <div className="chart-legend">
                  <span>
                    <i className="legend-dot gold" />
                    按排名换仓
                  </span>
                  <span>
                    <i className="legend-dot" style={{background: palette.up}} />
                    低换手
                  </span>
                  {overlay && (
                    <span>
                      <i className="legend-dot steel" />
                      {result.benchmark} 买入持有
                    </span>
                  )}
                  <span>底部柱：{variants.find(([id]) => id === variant)?.[1]}的仓位占比</span>
                </div>
                <PortfolioChart result={result} variant={variant} benchmark={overlay} />
                <div className="panel-foot">
                  拖动可平移，双指或拖动价格轴可缩放，滚轮翻页 · 数据快照 {result.snapshot_hash.slice(0, 12)} ·
                  未计分红与税
                </div>
              </section>
              <section className="panel">
                <div className="panel-title">
                  <h2>各标的贡献</h2>
                  <div className="mini-segments" role="group" aria-label="查看版本">
                    {variants.map(([id, label]) => (
                      <button
                        key={id}
                        className={variant === id ? 'active' : ''}
                        aria-pressed={variant === id}
                        onClick={() => {
                          setVariant(id);
                          setOffset(0);
                        }}
                      >
                        {label}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>标的</th>
                        <th>净盈亏</th>
                        <th>买入</th>
                        <th>平仓</th>
                        <th>盈利笔数</th>
                        <th>平均持有</th>
                      </tr>
                    </thead>
                    <tbody>
                      {symbols.map(s => (
                        <tr key={s.symbol}>
                          <td>
                            <b>{s.symbol}</b>
                            <small>{s.group}</small>
                          </td>
                          <td className={tone(s.pnl)}>{money(s.pnl)}</td>
                          <td>{s.buys}</td>
                          <td>{s.closed}</td>
                          <td>{s.closed ? `${s.wins} / ${s.closed}` : '—'}</td>
                          <td>{s.avg_held == null ? '—' : s.avg_held.toFixed(1) + ' 日'}</td>
                        </tr>
                      ))}
                      {Object.keys(result.groups)
                        .filter(x => !symbols.some(s => s.symbol === x))
                        .map(x => (
                          <tr key={x} className="dim-row">
                            <td>
                              <b>{x}</b>
                              <small>{result.groups[x]}</small>
                            </td>
                            <td colSpan={5}>没有买过</td>
                          </tr>
                        ))}
                    </tbody>
                  </table>
                </div>
              </section>
              <section className="panel">
                <div className="panel-title">
                  <h2>模拟成交 · {variants.find(([id]) => id === variant)?.[1]}</h2>
                  <button className="button ghost" onClick={() => downloadTrades(result, variant)}>
                    <Download size={14} />
                    CSV
                  </button>
                </div>
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>日期</th>
                        <th>标的</th>
                        <th>操作</th>
                        <th>成交价</th>
                        <th>净盈亏</th>
                        <th>持有</th>
                      </tr>
                    </thead>
                    <tbody>
                      {trades.slice(offset, offset + 20).map((t, i) => (
                        <tr key={offset + i}>
                          <td>{t.date}</td>
                          <td>
                            {t.symbol}
                            <small>{t.group}</small>
                          </td>
                          <td className={t.side === 'buy' ? 'green' : ''}>{fills[t.reason] ?? t.reason}</td>
                          <td>${number(t.price)}</td>
                          <td className={tone(t.pnl)}>{t.pnl == null ? '—' : money(t.pnl)}</td>
                          <td>{t.held == null ? '—' : t.held + ' 日'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <div className="radar-footer">
                  <span>
                    {trades.length ? offset + 1 : 0}–{Math.min(offset + 20, trades.length)} / {trades.length} 笔 ·
                    新的在前
                  </span>
                  <div className="scan-buttons">
                    <button
                      className="button ghost"
                      disabled={!offset}
                      onClick={() => setOffset(Math.max(0, offset - 20))}
                    >
                      上一页
                    </button>
                    <button
                      className="button ghost"
                      disabled={offset + 20 >= trades.length}
                      onClick={() => setOffset(offset + 20)}
                    >
                      下一页
                    </button>
                  </div>
                </div>
                <div className="panel-foot">
                  按前一日收盘评分、下一日开盘模拟成交。标的池是手选的，存在选样偏差；标的重叠只按风险组估计。
                </div>
              </section>
            </>
          ) : (
            <section className="panel empty-lab">
              <FlaskConical size={35} />
              <h2>一笔钱，按排名轮动</h2>
              <p>
                每期按评分买入排名靠前的标的，比较「按排名换仓」和「低换手」，并和买入持有对照：年化、回撤、平均仓位和交易成本放在一张表里。
              </p>
            </section>
          )}
        </div>
      </div>
      <section className="panel">
        <div className="panel-title">
          <h2>组合回测记录</h2>
          <small>点一行打开 · 同样的设置和数据只存一份</small>
        </div>
        <Records runs={runs.data ?? []} current={result?.id} busy={busy} load={load} remove={remove} />
        {runs.error && (
          <div className="evaluation-body">
            <div className="notice error">{runs.error}</div>
          </div>
        )}
      </section>
    </>
  );
}

export function PortfolioLab({
  useData,
  request,
  go,
  tab,
  setTab,
}: {
  useData: DataHook;
  request: Request;
  go: (page: string) => void;
  tab: string;
  setTab: (tab: string) => void;
}) {
  return (
    <div className="evaluation-layout">
      <div className="mini-segments page-tabs" role="tablist" aria-label="组合回测类型">
        <button
          role="tab"
          aria-selected={tab !== 'replay'}
          className={tab !== 'replay' ? 'active' : ''}
          onClick={() => setTab('')}
        >
          自选组合
        </button>
        <button
          role="tab"
          aria-selected={tab === 'replay'}
          className={tab === 'replay' ? 'active' : ''}
          onClick={() => setTab('replay')}
        >
          固定池回放<small>原「样本研究」</small>
        </button>
      </div>
      {tab === 'replay' ? (
        <FixedPoolReplay useData={useData} request={request} />
      ) : (
        <CustomPortfolio useData={useData} request={request} go={go} />
      )}
    </div>
  );
}

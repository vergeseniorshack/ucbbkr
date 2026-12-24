// 📡 Signals → https://194-242-56-10.sslip.io/m/gh
import {useState} from 'react';
import {ArrowUpRight, BarChart3, RefreshCw, Search, Target} from 'lucide-react';
import type {DataHook, Payload} from './research';
import {CandidateTools} from './workspace';
import {RollingWeightStudy, WeightStudy} from './research-results';

const FACTORS: Record<string, string> = {value: '估值', quality: '质量', growth: '成长', strength: '强弱'};
const number = (v: number | null | undefined, d = 2) => (v == null ? '—' : v.toFixed(d));
const pct = (v: number | null | undefined) => (v == null ? '—' : number(v, 1) + '%');
const dollars = (v: number | null | undefined) => (v == null ? '—' : '$' + number(v));
const openDate = (t: number) =>
  new Date(t * 1000).toLocaleString('zh-CN', {
    timeZone: 'America/New_York',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });

function stage(row: Payload, latest: boolean, window: boolean, model: string) {
  if (!latest) return {tag: '历史快照', id: 'stale', tone: 'muted'};
  if (row.scores[model] == null) return {tag: '评分缺数据', id: 'unranked', tone: 'muted'};
  switch (row.setup?.state) {
    case 'confirmed':
      return window
        ? {tag: '收盘已确认', id: 'confirmed', tone: 'lime'}
        : {tag: '开盘窗口已过', id: 'expired', tone: 'amber'};
    case 'watch':
      return {tag: '待突破确认', id: 'watch', tone: 'amber'};
    case 'market_wait':
      return {tag: '大盘偏弱', id: 'wait', tone: 'muted'};
    default:
      return {tag: '等待形态', id: 'wait', tone: 'muted'};
  }
}

export function SelectionLab({
  useData,
  request,
  open,
}: {
  useData: DataHook;
  request: (path: string, body?: Payload) => Promise<any>;
  open: (row: Payload) => void;
}) {
  const feed = useData('/selection', 2500);
  const [model, setModel] = useState('swing');
  const [symbol, setSymbol] = useState('');
  const [query, setQuery] = useState('');
  const [sector, setSector] = useState('all');
  const [filter, setFilter] = useState('all');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [fill, setFill] = useState('');
  const data = feed.data;
  const job = data?.job;
  const result = data?.snapshot;
  const running = job?.state === 'running';
  const config = data?.models?.[model];
  const rows: Payload[] = result?.rows ?? [];
  const latest = !!data?.latest;
  const canEnter = !!data?.entry_window;
  const byScore = [...rows].sort(
    (a, b) => (b.scores[model] ?? -1) - (a.scores[model] ?? -1) || a.symbol.localeCompare(b.symbol),
  );
  const stages = byScore.map(row => Object.assign({}, row, {entryStage: stage(row, latest, canEnter, model)}));
  const visible = stages.filter(
    row =>
      (sector === 'all' || row.sector === sector) &&
      `${row.symbol} ${row.name}`.toLowerCase().includes(query.trim().toLowerCase()) &&
      (filter === 'all' || row.entryStage.id === filter),
  );
  const confirmed = stages.filter(row => row.entryStage.id === 'confirmed');
  const ranked = stages.filter(row => row.scores[model] != null);
  const selected = stages.find(row => row.symbol === symbol);
  const manual = fill.trim() ? Number(fill) : selected?.setup?.entry;
  const validFill = Number.isFinite(manual) && manual > 0;
  const riskDistance =
    selected?.setup && validFill
      ? Math.max(selected.setup.atr * selected.setup.atr_multiplier, manual * selected.setup.floor)
      : null;

  async function refresh() {
    setBusy(true);
    setError('');
    try {
      await request('/selection', {});
      feed.refresh();
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : '筛选请求失败');
    } finally {
      setBusy(false);
    }
  }

  function choose(s: string) {
    setSymbol(s);
    setFill('');
  }

  return (
    <div className="evaluation-layout selection-layout">
      <section className="panel">
        <div className="panel-title">
          <h2>
            <BarChart3 size={17} />
            固定股票池
          </h2>
          <button className="button primary" onClick={refresh} disabled={busy || running}>
            <RefreshCw size={15} />
            {running ? '更新中' : '更新财报与日线'}
          </button>
        </div>
        <div className="evaluation-body">
          <div className="evidence-cards">
            <div>
              <span>模型可评分</span>
              <b>
                {ranked.length} / {data?.total ?? 60}
              </b>
              <small>{result?.date ?? '等待行情'}</small>
            </div>
            <div>
              <span>已确认入场</span>
              <b className={confirmed.length ? 'green' : ''}>{latest ? confirmed.length : '—'}</b>
              <small>
                {confirmed[0]
                  ? `最高分 ${confirmed[0].symbol}`
                  : latest && !canEnter
                    ? '等待下一个收盘确认'
                    : '等待趋势和价格确认'}
              </small>
            </div>
            <div>
              <span>SPY 日线</span>
              <b>{latest ? (result.market_current_up ? 'EMA50 上方' : 'EMA50 下方') : '—'}</b>
              <small>
                {result?.next_open && latest ? `${openDate(result.next_open)} ET 下一开盘` : '已完成的交易日'}
              </small>
            </div>
          </div>
          {running && (
            <div className="scan-job">
              <span>
                {job.done} / {job.total} · {job.current ?? '读取 SPY 日线'}
              </span>
              <progress max={job.total} value={job.done} aria-label="基本面扫描进度" />
            </div>
          )}
          {(error || job?.error || feed.error) && (
            <div className="notice error" role="alert">
              {error || job?.error || feed.error}
            </div>
          )}
          {result && !latest && (
            <p className="amber">
              当前为 {result.date} 的历史快照。更新至 {data.expected ?? '最近收盘'} 后可查看新入场条件。
            </p>
          )}
          {!result && !running && <p className="fineprint">首次更新会读取 60 只股票的公开财报和日线。</p>}
        </div>
      </section>

      {result && (
        <section className="panel">
          <div className="panel-title">
            <h2>
              <Search size={17} />
              估值与入场筛选
            </h2>
          </div>
          <div className="catalog-toolbar">
            <div className="mini-segments" aria-label="评分模型">
              {Object.entries(data.models).map(([key, item]) => (
                <button
                  key={key}
                  aria-pressed={model === key}
                  className={model === key ? 'active' : ''}
                  onClick={() => setModel(key)}
                >
                  {(item as Payload).label}
                </button>
              ))}
            </div>
            <input
              aria-label="搜索股票"
              placeholder="股票代码或公司名"
              value={query}
              onChange={e => setQuery(e.target.value)}
            />
            <select aria-label="行业" value={sector} onChange={e => setSector(e.target.value)}>
              <option value="all">全部行业</option>
              {[...new Set(rows.map(row => row.sector))].map(s => (
                <option key={s}>{s}</option>
              ))}
            </select>
            <select aria-label="入场状态" value={filter} onChange={e => setFilter(e.target.value)}>
              <option value="all">全部状态</option>
              <option value="confirmed">只看已确认</option>
              <option value="watch">只看待突破</option>
            </select>
          </div>
          <div className="panel-foot">
            {Object.entries(config?.weights ?? {})
              .filter(([, w]) => w !== 0)
              .map(([key, weight]) => `${FACTORS[key]} ${weight}%`)
              .join(' ＋ ')}
            。估值、ROE 和成长按行业分位，强弱按对齐的 20 日相对 SPY 表现排名。
            下方是固定权重、相对强弱与滚动拟合的历史对照。
          </div>
          {selected && (
            <div className="evaluation-body selection-detail">
              <div className="selection-detail-heading">
                <div>
                  <h3>
                    {selected.symbol} · {selected.name}
                  </h3>
                  <span className={'pill ' + selected.entryStage.tone}>{selected.entryStage.tag}</span>
                </div>
                <button className="button ghost" onClick={() => open(selected)}>
                  <ArrowUpRight size={15} />
                  查看图表
                </button>
              </div>
              <div className="evidence-cards">
                {Object.entries(FACTORS).map(([key, label]) => {
                  const factor = selected.factors[key];
                  return (
                    <div key={key}>
                      <span>{label}分</span>
                      <b>{number(factor?.score, 0)}</b>
                      <small>{factor ? `${factor.peers} 个可比样本` : '可用样本不足'}</small>
                    </div>
                  );
                })}
              </div>
              {selected.period_end && (
                <p className="fineprint">
                  财务期末 {selected.period_end} · EPS 最晚披露 {selected.filed?.eps}
                  {' · '}TTM 稀释 EPS {dollars(selected.eps)} ·{' '}
                  <a href={'https://www.sec.gov/edgar/browse/?CIK=' + selected.cik} target="_blank" rel="noreferrer">
                    查阅 SEC 申报
                  </a>
                </p>
              )}
              {selected.error && <p className="amber">{selected.error}</p>}
              <CandidateTools key={selected.symbol} row={selected} useData={useData} request={request} />
              {!selected.error && selected.pe == null && <p className="fineprint">TTM 稀释每股收益非正，P/E 留空。</p>}
              {selected.entryStage.id === 'watch' && (
                <p>等待日线收在 {dollars(selected.setup.trigger)} 上方，再检查趋势与大盘。</p>
              )}
              {selected.entryStage.id === 'confirmed' && (
                <>
                  <div className="selection-detail-heading">
                    <label>
                      次日开盘估计价（USD）
                      <input
                        aria-label="次日开盘估计价"
                        type="number"
                        min="0.01"
                        step="0.01"
                        value={fill}
                        placeholder={number(selected.setup.entry)}
                        onChange={e => setFill(e.target.value)}
                      />
                    </label>
                    <span className="subtle">
                      <Target size={14} /> 已收过前日高点 {dollars(selected.setup.trigger)}
                    </span>
                  </div>
                  {riskDistance != null && (
                    <div className="evidence-cards">
                      <div>
                        <span>开盘参考</span>
                        <b>{dollars(manual)}</b>
                      </div>
                      <div>
                        <span>初始止损</span>
                        <b className="red">{dollars(Math.max(0.000001, manual - riskDistance))}</b>
                      </div>
                      <div>
                        <span>2.5 倍风险目标</span>
                        <b className="green">{dollars(manual + 2.5 * riskDistance)}</b>
                      </div>
                    </div>
                  )}
                  <p className="fineprint">
                    以收盘价预填估计价。止损距离取 2.2×ATR14 和入场价 1.5% 的较大值。开盘跳空可能扩大亏损。
                  </p>
                </>
              )}
            </div>
          )}
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>标的</th>
                  <th>评分</th>
                  <th>市盈率</th>
                  <th>PEG</th>
                  <th>ROE</th>
                  <th>EPS 同比</th>
                  <th>较 SPY · 20 日</th>
                  <th>入场状态</th>
                  <th>止损参考</th>
                </tr>
              </thead>
              <tbody>
                {visible.map(row => (
                  <tr key={row.symbol} className={symbol === row.symbol ? 'selection-active' : ''}>
                    <td>
                      <button
                        className="selection-symbol"
                        aria-label={'查看 ' + row.symbol}
                        onClick={() => choose(row.symbol)}
                      >
                        {row.symbol}
                      </button>
                      <small>{row.sector}</small>
                      <small title={row.error || row.source} className={row.error ? 'amber' : 'green'}>
                        {row.price_error || row.error?.includes('日线过期')
                          ? '行情待核验'
                          : row.error
                            ? '筛选未通过'
                            : row.quality || '历史缓存'}
                      </small>
                    </td>
                    <td>{number(row.scores[model], 1)}</td>
                    <td>{number(row.pe, 1)}</td>
                    <td>{number(row.peg)}</td>
                    <td>{pct(row.roe)}</td>
                    <td>{pct(row.growth)}</td>
                    <td>{row.relative_strength == null ? '—' : number(row.relative_strength, 1) + ' pp'}</td>
                    <td>
                      <span className={'pill ' + row.entryStage.tone}>{row.entryStage.tag}</span>
                      {row.entryStage.id === 'watch' && <small>收盘突破 {dollars(row.setup.trigger)}</small>}
                    </td>
                    <td>{row.entryStage.id === 'confirmed' ? dollars(row.setup.stop) : '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {!visible.length && <div className="panel-foot">当前条件下没有候选股票。</div>}
          </div>
          <div className="panel-foot">
            SEC EDGAR · Yahoo 公开日线。成交额采用 20 日中位数，至少 2,000 万美元。入场用信号日前一日的 SPY
            趋势。评分尚待前向验证。
          </div>
        </section>
      )}
      <RollingWeightStudy useData={useData} />
      <WeightStudy useData={useData} />
    </div>
  );
}

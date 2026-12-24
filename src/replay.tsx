// 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
import {useState} from 'react';
import {Activity, Clock, FlaskConical, Layers, Play} from 'lucide-react';
import type {DataHook, Payload} from './research';

const NAMES: Record<string, string> = {
  chan: '分型回踩',
  trend: '双均线',
  breakout: '20 周期突破',
  macd_zero: 'MACD 零轴下金叉',
};
const TASKS: Record<string, string> = {
  'fixed-stock': '固定股票池',
  'fixed-etf': '固定 ETF 池',
  hot: '热门池',
  crypto30: 'Crypto Top 30',
  'rotation-stock': '股票轮转',
  'rotation-etf': 'ETF 轮转',
};
const STATES: Record<string, string> = {limited: '样本不足', queued: '采集中', complete: '已归档', retry: '等待重试'};
const RESEARCH_STATUS: Record<string, string> = {
  forward: '考虑前向验证',
  small_sample: '样本偏少',
  unstable: '分段或成本检验未通过',
  no_stable_gain: '未见稳定增益',
};
const fmt = (x?: number, d = 2) => (x == null ? '—' : x.toFixed(d));
const date = (value: number) =>
  new Date(value * 1000).toLocaleString('zh-CN', {
    timeZone: 'America/New_York',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  });

function SwingResearch({
  snapshot,
  request,
}: {
  snapshot: string;
  request: (path: string, body?: Payload) => Promise<any>;
}) {
  const [result, setResult] = useState<Payload | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [group, setGroup] = useState('stock');
  const [period, setPeriod] = useState('historical_check');
  const [sort, setSort] = useState('source');
  const [cases, setCases] = useState('all');
  const pool = result?.groups?.[group];
  const strategies = (Object.entries(pool?.results ?? {}) as [string, Payload][]).filter(
    ([id, item]) =>
      cases === 'all' ||
      (cases === 'confluence' ? item.confluence || id === 'market_pullback' : item.combination && !item.confluence),
  );
  if (sort !== 'source') {
    const metric = (value: Payload) => value[period]?.[sort];
    strategies.sort((a, b) => (metric(b[1]) ?? -Infinity) - (metric(a[1]) ?? -Infinity));
  }

  async function run() {
    setBusy(true);
    setError('');
    try {
      setResult(await request('/research/swing', {id: snapshot}));
    } catch (ex) {
      setError(ex instanceof Error ? ex.message : '策略筛选失败');
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel">
      <div className="panel-title">
        <h2>
          <FlaskConical size={17} />
          策略资料筛选
        </h2>
        <button className="button primary" disabled={busy} onClick={run}>
          <Play size={15} />
          {busy ? '计算中' : '用此快照复测'}
        </button>
      </div>
      <div className="evaluation-body">
        <p className="subtle">
          比较两批资料里的日线波段规则。统一在信号后的开盘模拟，共享现金，分别评估股票和
          ETF。复用已保存行情，无需重新下载。
        </p>
        {error && (
          <p className="red" role="alert">
            {error}
          </p>
        )}
        {result && (
          <>
            <div className="catalog-toolbar">
              <div className="mini-segments" aria-label="资料筛选样本池">
                <button className={group === 'stock' ? 'active' : ''} onClick={() => setGroup('stock')}>
                  股票
                </button>
                <button className={group === 'etf' ? 'active' : ''} onClick={() => setGroup('etf')}>
                  ETF
                </button>
              </div>
              <select aria-label="资料筛选历史区间" value={period} onChange={e => setPeriod(e.target.value)}>
                <option value="development">历史前段</option>
                <option value="historical_check">历史后段</option>
              </select>
              <select aria-label="策略实验类型" value={cases} onChange={e => setCases(e.target.value)}>
                <option value="all">全部实验</option>
                <option value="combination">组合策略</option>
                <option value="confluence">九转共振</option>
              </select>
              <select aria-label="资料筛选排序" value={sort} onChange={e => setSort(e.target.value)}>
                <option value="source">按实验顺序</option>
                <option value="expectancy_r">按净期望排序</option>
                <option value="return_pct">按净收益排序</option>
                <option value="win_rate">按胜率排序</option>
                <option value="trades">按平仓数排序</option>
              </select>
            </div>
            <p className="fineprint">
              覆盖 {pool.coverage}/{pool.total} · {pool.results?.breakout?.[period].first} 至{' '}
              {pool.results?.breakout?.[period].last} · {result.version} · {result.snapshot_hash.slice(0, 12)}
            </p>
            {cases === 'confluence' && (
              <p className="fineprint">
                用低九看回调位置，用标准 MACD 12／26／9 看动能回升，用已确认的抬高底分型看结构。当前 MACD
                规则为研究版，缠论采用简化分型。
              </p>
            )}
            {!!pool.excluded?.length && <p className="fineprint">缺少对齐行情的标的 {pool.excluded.join(' · ')}</p>}
            {pool.error && (
              <p className="red" role="alert">
                {pool.error}
              </p>
            )}
          </>
        )}
      </div>
      {!!strategies.length && (
        <>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>实验与对照</th>
                  <th>平仓 / 信号</th>
                  <th>净收益</th>
                  <th>回撤</th>
                  <th>胜率</th>
                  <th>每笔净期望</th>
                  <th>成本翻倍净收益</th>
                  <th>历史筛选</th>
                </tr>
              </thead>
              <tbody>
                {strategies.map(([id, item]) => {
                  const data = item[period];
                  const baseline = pool.results[item.baseline];
                  const baselineR = baseline?.[period]?.expectancy_r;
                  const delta = data?.expectancy_r != null && baselineR != null ? data.expectancy_r - baselineR : null;
                  const baselineWin = baseline?.[period]?.win_rate;
                  const winDelta = data?.win_rate != null && baselineWin != null ? data.win_rate - baselineWin : null;
                  return (
                    <tr key={id}>
                      <td>
                        {item.name}
                        <small>
                          {item.source}
                          {baseline && ' · 对照 ' + baseline.name}
                          {item.combination && ' · ' + item.reward_risk + 'R 目标'}
                        </small>
                      </td>
                      {item.error ? (
                        <td colSpan={7}>{item.error}</td>
                      ) : (
                        <>
                          <td>
                            {data.trades} / {data.signal_count}
                          </td>
                          <td>{fmt(data.return_pct)}%</td>
                          <td>{fmt(data.drawdown_pct)}%</td>
                          <td>
                            {data.win_rate == null ? '—' : fmt(data.win_rate, 1) + '%'}
                            {item.combination && winDelta != null && (
                              <small>
                                较对照 {winDelta >= 0 ? '+' : ''}
                                {fmt(winDelta, 1)} pp
                              </small>
                            )}
                          </td>
                          <td>
                            {data.expectancy_r == null ? '—' : fmt(data.expectancy_r, 3) + ' R'}
                            {delta != null && (
                              <small>
                                较对照 {delta >= 0 ? '+' : ''}
                                {fmt(delta, 3)} R
                              </small>
                            )}
                            {item.combination && data.trades > 0 && (
                              <small>
                                均赢 / 均亏 {fmt(data.avg_win_r)} / {fmt(data.avg_loss_r)} R
                              </small>
                            )}
                          </td>
                          <td>
                            {fmt(data.stress_return_pct)}%
                            {data.fixed_stress_return_pct != null && (
                              <small>同一批成交 {fmt(data.fixed_stress_return_pct)}%</small>
                            )}
                          </td>
                          <td>{RESEARCH_STATUS[item.priority]}</td>
                        </>
                      )}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <div className="panel-foot">
            成本翻倍会重跑仓位和成交，另显示同一批成交只增加成本的结果。每段至少 30
            笔、两段净期望和重跑双倍成本后的净收益均为正，有对照的还须两段都提高净期望，才列为前向候选。历史后段已有基准结果，下一步需要新数据验证。
          </div>
        </>
      )}
    </section>
  );
}

function QualityPanel({data}: {data: Payload}) {
  const [selected, setSelected] = useState('');
  const history: Payload[] = data.history;
  const item = history.find(row => row.day === selected) ?? history.at(-1);
  const peak = Math.max(1, ...history.map(row => row.gap + row.short));
  const coverage = (r: Payload) => (r.total ? ((100 * r.ready) / r.total).toFixed(1) + '%' : '—');
  return (
    <section className="feed-quality" aria-label="数据质量">
      <header>
        <strong>
          <Activity size={15} /> 美股数据质量
        </strong>
        <span>最近 {history.length} 个采集日 · 点击柱条查看</span>
      </header>
      {item ? (
        <>
          <div className="feed-counts" aria-live="polite">
            <div>
              <span>{item.day} · 归档覆盖率</span>
              <b>{coverage(item)}</b>
              <small>
                {item.ready} / {item.total} · 已统计 {item.batches} / 5 池
              </small>
            </div>
            <div>
              <span>行情缺口</span>
              <b className={item.gap ? 'amber' : 'green'}>{item.gap}</b>
              <small>自动补齐 {item.refreshed} 项</small>
            </div>
            <div>
              <span>历史样本不足</span>
              <b>{item.short}</b>
              <small>等待新增交易日</small>
            </div>
            <div>
              <span>价格冲突</span>
              <b className={item.conflicts ? 'red' : 'green'}>{item.conflicts}</b>
              <small>按标的去重</small>
            </div>
          </div>
          <div className="feed-bars">
            {history.map(row => (
              <button
                type="button"
                key={row.day}
                aria-pressed={item.day === row.day}
                title={row.day + ' · 覆盖 ' + coverage(row) + ' · 缺口 ' + row.gap + ' · 样本不足 ' + row.short}
                aria-label={row.day + ' 缺口 ' + row.gap + ' 样本不足 ' + row.short}
                onClick={() => setSelected(row.day)}
              >
                <span>
                  <i style={{height: (100 * row.short) / peak + '%'}} />
                  <i style={{height: (100 * row.gap) / peak + '%'}} />
                </span>
                {row.day.slice(-2)}
              </button>
            ))}
          </div>
          <div className="feed-legend">
            <span>行情缺口</span>
            <span>样本不足</span>按各池记录数相加，同一标的可在多个池出现。
          </div>
        </>
      ) : (
        <p>首轮收盘归档后显示覆盖率。</p>
      )}
      <div className="feed-live">
        <strong>当前</strong> · 待结算账户 {data.waiting.length} · 价格隔离 {data.conflicts.length} · 量差提示{' '}
        {data.volume.length}
        {!!data.conflicts.length && <p className="red">暂停使用 {data.conflicts.join('、')}</p>}
        {!!data.volume.length && <p>量差超过 10% · {data.volume.join('、')}</p>}
        {data.waiting.map((w: Payload) => (
          <p className="amber" key={w.id}>
            {w.id} · {w.day} 起 · {w.missing.join('、')} · 等待 {Object.keys(w.gaps ?? {}).length || 1} 个交易日
          </p>
        ))}
      </div>
    </section>
  );
}

function QuoteAudit({useData}: {useData: DataHook}) {
  const audit = useData('/research/quote-audit', 15000);
  const cases: Payload[] = audit.data?.cases ?? [];
  const fields = ['open', 'high', 'low', 'close', 'volume'];
  const labels = ['开', '高', '低', '收', '量'];
  return (
    <details className="pool-members" open>
      <summary>第二源核验{audit.data && ' · ' + cases.length + ' 项'}</summary>
      <p className="fineprint">
        美股扫描、选股或模拟盘缺日线时，自动核验 Yahoo 和 Nasdaq。有效报价可触发补数，原始快照保留。时间为
        ET。价格差按最新有效报价计算。开、高、低、收任一项差异同时超过 0.5% 和 1 美分时隔离并复核。成交量相差超过 10%
        仅提示。
      </p>
      {audit.error && (
        <p className="red" role="alert">
          {audit.error}
        </p>
      )}
      {!audit.error && !cases.length && (
        <p className="fineprint">{audit.loading ? '读取核验记录…' : '暂无待核验记录'}</p>
      )}
      {!!cases.length && (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>交易日 / 标的</th>
                <th>发现 / 首次记账</th>
                <th>Yahoo 首次有效</th>
                <th>Nasdaq 首次有效</th>
                <th>最近价量差 · Nasdaq 相对 Yahoo</th>
              </tr>
            </thead>
            <tbody>
              {cases.map(item => (
                <tr key={item.day + ':' + item.symbol}>
                  <td>
                    {item.day} · <b>{item.symbol}</b>
                    <small>{item.reason === 'stale' ? '日线过期' : item.reason}</small>
                  </td>
                  <td>
                    发现 {date(item.noticed)}
                    <small>首次记账 {item.booked ? date(item.booked) : '待记录'}</small>
                  </td>
                  {['Yahoo', 'Nasdaq'].map(provider => {
                    const source = item.sources[provider];
                    const observed = source.first_valid;
                    return (
                      <td key={provider}>
                        {observed ? date(observed) : source.quality}
                        {observed && item.booked && (
                          <small>{observed < item.booked ? '在首次记账前观测到' : '在首次记账后观测到'}</small>
                        )}
                      </td>
                    );
                  })}
                  <td>
                    {item.conflict?.length > 0 && <strong className="red">价格冲突 · 已隔离 </strong>}
                    {item.volume_alert && <strong className="amber">量差提示 </strong>}
                    {item.latest_difference_pct
                      ? fields
                          .map(
                            (f, i) =>
                              labels[i] + ' ' + Number(item.latest_difference_pct[f].toFixed(3)).toFixed(3) + '%',
                          )
                          .join(' · ')
                      : '等待两源有效'}
                    <small>复核截止 {date(item.deadline)}</small>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </details>
  );
}

/** Nightly collection that archives each pool's ranking; the scorecards are built from it. */
export function DailyCollection({
  useData,
  request,
}: {
  useData: DataHook;
  request: (path: string, body?: Payload) => Promise<any>;
}) {
  const daily = useData('/research/daily', 5000);
  const scan = daily.data?.scan;
  const scanning = scan?.state === 'running' || scan?.state === 'stopping';

  const [retrying, setRetrying] = useState('');
  const [retryMessage, setRetryMessage] = useState('');
  async function retrySymbol(symbol: string) {
    setRetrying(symbol);
    setRetryMessage('');
    try {
      const h = await request('/history?' + new URLSearchParams({symbol, horizon: 'medium'}));
      setRetryMessage(symbol + ' · ' + (h.error ?? (h.stale ? '最新日线仍未到齐' : '已刷新雷达，原归档保留')));
    } catch (err) {
      setRetryMessage(err instanceof Error ? err.message : '重试失败');
    } finally {
      setRetrying('');
    }
  }
  return (
    <section className="panel">
      <div className="panel-title">
        <h2>
          <Clock size={17} />
          收盘采集
        </h2>
        <span className="subtle">{daily.data?.day ?? '等待收盘窗口'} · 下面的成绩单来自这里</span>
      </div>
      <div className="evaluation-body">
        {daily.data?.quality && <QualityPanel data={daily.data.quality} />}
        <div className="evidence-cards">
          {Object.entries(TASKS).map(([id, label]) => {
            const task = daily.data?.tasks?.[id];
            return (
              <div key={id}>
                <span>{label}</span>
                <b className={task?.state === 'complete' ? 'green' : task?.state === 'retry' ? 'amber' : ''}>
                  {task?.exhausted ? '本轮重试已用完' : (STATES[task?.state] ?? '等待')}
                  {task?.ready != null && ' · ' + task.ready + '/' + task.total}
                </b>
                {id === 'crypto30' && <small>{daily.data?.crypto_day} UTC 收盘日</small>}
                {task?.message && <small>{task.message}</small>}
                {task?.failed && Object.keys(task.failed).length > 0 && (
                  <details>
                    <summary>
                      {Object.keys(task.failed).length - task.short_count} 只待补数 · {task.short_count} 只样本不足
                    </summary>
                    {Object.entries(task.failed).map(([symbol, why]) => (
                      <div key={symbol}>
                        {symbol} · {why === 'insufficient' ? '等待更多交易日' : String(why)}{' '}
                        {why !== 'insufficient' && (
                          <button
                            className="button ghost"
                            disabled={!!retrying || scanning}
                            onClick={() => retrySymbol(symbol)}
                          >
                            重试
                          </button>
                        )}
                      </div>
                    ))}
                  </details>
                )}
              </div>
            );
          })}
        </div>
        {scanning && scan.daily && (
          <p>
            <Activity size={15} /> {scan.daily} · {scan.done}/{scan.total} · {scan.current ?? '准备中'}
          </p>
        )}
        <p className="fineprint">
          在服务运行时，按常规收盘后 45 分钟采集；半日市也按实际收盘时间。股票轮转每晚最多 60 只，ETF 最多 30 只。Crypto
          按 UTC 日切，周末也采集。下次开盘前可补采最近一日。每个池每晚给每个排名规则各存一份成绩单。
        </p>
        <QuoteAudit useData={useData} />
        {retryMessage && <p role="status">{retryMessage}</p>}
        {daily.error && <p className="red">{daily.error}</p>}
        {daily.data?.pools && (
          <details className="pool-members">
            <summary>
              <Layers size={14} />
              固定名单 · {daily.data.control_version}
            </summary>
            {Object.entries(daily.data.pools).map(([key, pool]) => (
              <p key={key}>
                <b>
                  {key === 'stock' ? '股票' : 'ETF'} · {Object.keys(pool as Payload).length} 只
                </b>
                <br />
                <span>{Object.keys(pool as Payload).join(' · ')}</span>
              </p>
            ))}
          </details>
        )}
      </div>
    </section>
  );
}

/** Fixed-pool replay: three ranking rules on the control pool, with the strategy-notes screen run on its snapshot. */
export function FixedPoolReplay({
  useData,
  request,
}: {
  useData: DataHook;
  request: (path: string, body?: Payload) => Promise<any>;
}) {
  const [ident, setIdent] = useState('');
  const [group, setGroup] = useState('stock');
  const [window, setWindow] = useState(10);
  const [period, setPeriod] = useState('holdout');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const daily = useData('/research/daily', 15000);
  const replay = useData('/research/replay' + (ident ? '?id=' + ident : ''), 3500);
  const report = replay.data?.report;
  const job = replay.data?.job;
  const active = job?.state === 'running';
  const scan = daily.data?.scan;
  const scanning = scan?.state === 'running' || scan?.state === 'stopping';
  const age = report?.created ? Math.floor((Date.now() / 1000 - report.created) / 86400) : null;
  async function start() {
    setBusy(true);
    setError('');
    try {
      await request('/research/replay', {});
      setIdent('');
      replay.refresh();
    } catch (ex) {
      setError(ex instanceof Error ? ex.message : '无法启动历史回放');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="evaluation-layout">
      <section className="panel">
        <div className="panel-title">
          <h2>
            <FlaskConical size={17} />
            固定池历史回放
          </h2>
          <button className="button primary" disabled={busy || active || scanning} onClick={start}>
            <Play size={15} />
            {active ? '回放进行中' : '运行三套规则'}
          </button>
        </div>
        <div className="evaluation-body">
          <p className="subtle">
            中期日线逐日打分，统一用次日开盘观察后续表现。最后 30%
            留出，前段跨界收益窗口剔除。使用当前固定名单，结论适用于此样本池。
          </p>
          {active && (
            <div className="scan-job">
              <span>
                {job.current ?? '取数准备'} · {job.done}/{job.total}
              </span>
              <progress max={job.total} value={job.done} aria-label="历史回放进度" />
            </div>
          )}
          {(error || job?.error || replay.error) && (
            <div className="notice error" role="alert">
              {error || job?.error || replay.error}
            </div>
          )}
          {!!replay.data?.runs.length && (
            <label>
              保存的回放
              <select aria-label="保存的回放" value={ident} onChange={e => setIdent(e.target.value)}>
                <option value="">最新结果</option>
                {replay.data.runs.map((run: Payload) => (
                  <option key={run.id} value={run.id}>
                    {date(run.created)} ET · {run.id}
                  </option>
                ))}
              </select>
            </label>
          )}
          {report && (
            <p className="fineprint">
              {report.first} 至 {report.last} · 留出起点 {report.cutoff} · 股票 {report.coverage.stock}/60 · ETF{' '}
              {report.coverage.etf}/15 · 快照 {report.snapshot_hash.slice(0, 12)}
            </p>
          )}
          {age != null && age >= 7 && !active && (
            <div className="notice">
              <span>
                这份回放是 {age} 天前跑的，数据只到 {report.last}。要看最新数据，点「运行三套规则」重跑。
              </span>
            </div>
          )}
          {report && Object.keys(report.issues).length > 0 && (
            <details>
              <summary>数据来源提示</summary>
              <ul>
                {Object.entries(report.issues).map(([symbol, message]) => (
                  <li key={symbol}>
                    {symbol} · {String(message)}
                  </li>
                ))}
              </ul>
            </details>
          )}
        </div>
      </section>
      {report && (
        <>
          <SwingResearch key={report.id} snapshot={report.id} request={request} />
          <section className="panel">
            <div className="panel-title">
              <h2>评分与未来表现</h2>
            </div>
            <div className="catalog-toolbar">
              <div className="mini-segments" aria-label="样本池">
                <button className={group === 'stock' ? 'active' : ''} onClick={() => setGroup('stock')}>
                  股票
                </button>
                <button className={group === 'etf' ? 'active' : ''} onClick={() => setGroup('etf')}>
                  ETF
                </button>
              </div>
              <div className="mini-segments" aria-label="收益窗口">
                {[5, 10, 20].map(n => (
                  <button key={n} className={window === n ? 'active' : ''} onClick={() => setWindow(n)}>
                    {n} 日
                  </button>
                ))}
              </div>
              <select aria-label="验证区间" value={period} onChange={e => setPeriod(e.target.value)}>
                <option value="holdout">留出期</option>
                <option value="development">开发期</option>
              </select>
            </div>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>策略</th>
                    <th>评分日期</th>
                    <th>标的观察条数</th>
                    <th>不重叠窗口</th>
                    <th>平均 Rank IC</th>
                    <th>高低组差</th>
                    <th>高分组较 SPY</th>
                  </tr>
                </thead>
                <tbody>
                  {Object.entries(NAMES)
                    .filter(([key]) => report.results[group][key])
                    .map(([key, label]) => {
                      const point = report.results[group][key].find((row: Payload) => row.window === window)[period];
                      return (
                        <tr key={key}>
                          <td>{label}</td>
                          <td>{point.dates}</td>
                          <td>{point.observations.toLocaleString('en-US')}</td>
                          <td>{point.non_overlapping}</td>
                          <td>
                            {fmt(point.rank_ic, 3)}
                            <small>{point.rank_dates} 个可计算日期</small>
                          </td>
                          <td>{point.spread == null ? '—' : fmt(point.spread) + ' pp'}</td>
                          <td>{point.excess == null ? '—' : fmt(point.excess) + ' pp'}</td>
                        </tr>
                      );
                    })}
                </tbody>
              </table>
            </div>
            <div className="panel-foot">
              同一天至少覆盖固定池 80%，且有 10
              个有效标的。高低组比较使用未扣成本的价格收益。收益窗口会重叠。分数能不能排序，以因子实验室的检验为准（样本更大，门槛随尝试次数提高）。
            </div>
          </section>
          <section className="panel">
            <div className="panel-title">
              <h2>留出期组合对照 · {group === 'stock' ? '股票' : 'ETF'}</h2>
            </div>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>策略</th>
                    <th>调仓规则</th>
                    <th>模拟买入</th>
                    <th>净收益</th>
                    <th>最大回撤</th>
                    <th>累计换手</th>
                  </tr>
                </thead>
                <tbody>
                  {Object.entries(NAMES)
                    .filter(([key]) => report.portfolios[group][key])
                    .flatMap(([key, label]) => {
                      const model = report.portfolios[group][key];
                      if (model.error)
                        return [
                          <tr key={key}>
                            <td>{label}</td>
                            <td colSpan={5}>{model.error}</td>
                          </tr>,
                        ];
                      return [
                        ['topk', '标准 Top-K'],
                        ['low_turnover', '低换手'],
                      ].map(([variant, name]) => {
                        const value = model[variant];
                        return (
                          <tr key={key + variant}>
                            <td>{label}</td>
                            <td>{name}</td>
                            <td>{value.buys}</td>
                            <td>{fmt(value.return_pct)}%</td>
                            <td>{fmt(value.drawdown_pct)}%</td>
                            <td>{fmt(value.turnover_pct)}%</td>
                          </tr>
                        );
                      });
                    })}
                </tbody>
              </table>
            </div>
            <div className="panel-foot">
              统一共享资金、最多持有 {report.portfolio_params.top_k} 只，每 {report.portfolio_params.rebalance}{' '}
              个交易日调仓。单边手续费 {report.portfolio_params.fee_bps} bps，单边滑点{' '}
              {report.portfolio_params.slippage_bps} bps。
            </div>
          </section>
        </>
      )}
    </div>
  );
}

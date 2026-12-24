// 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
import {useEffect, useRef, useState} from 'react';
import {AreaSeries, createChart, type UTCTimestamp} from 'lightweight-charts';
import {palette, resultChartOptions} from './theme';
import {
  Activity,
  ArrowDown,
  ArrowUp,
  ArrowUpRight,
  Bookmark,
  ChevronLeft,
  ChevronRight,
  Database,
  Flame,
  FlaskConical,
  LoaderCircle,
  ScanLine,
  Search,
  ShieldCheck,
  Square,
  Target,
  TrendingUp,
  TriangleAlert,
  Waves,
} from 'lucide-react';

export type Payload = Record<string, any>;
export type DataHook = (
  path: string,
  interval?: number,
) => {data: any; error: string; loading: boolean; refresh: () => void};
type Request = (path: string, body?: Payload) => Promise<any>;

const timeET = (stamp?: number) =>
  stamp
    ? new Intl.DateTimeFormat('zh-CN', {
        timeZone: 'America/New_York',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        hour12: false,
      }).format(stamp * 1000)
    : '—';
const usd = (value?: number) =>
  value == null
    ? '—'
    : new Intl.NumberFormat('en-US', {
        style: 'currency',
        currency: 'USD',
        notation: value >= 1e6 ? 'compact' : 'standard',
        maximumFractionDigits: 2,
      }).format(value);
const pct = (value?: number) => (value == null ? '—' : (value > 0 ? '+' : '') + value.toFixed(2) + '%');

const states: Record<string, string> = {
  ready: '已评分',
  pending: '未取行情',
  stale: '数据过期',
  error: '读取异常',
  insufficient: '样本不足',
};
const jobs: Record<string, string> = {
  running: '扫描中',
  stopping: '正在停止',
  stopped: '已停止',
  complete: '扫描完成',
  rate_limited: '行情源限流，已暂停',
  failed: '扫描中断',
};
const markets: Record<string, string> = {stock: '美股', etf: 'ETF', crypto: 'Crypto'};
const relative = (n?: number) => (n == null ? '—' : (n > 0 ? '+' : '') + n.toFixed(2) + ' pp');
const hotBuckets: Record<string, string> = {gain: '活跃大涨', loss: '活跃大跌', volume: '相对放量', active: '成交活跃'};
const columns = [
  ['symbol', '标的'],
  ['score', '机会分'],
  ['price', '收盘价'],
  ['change', 'K 线涨跌'],
  ['asof', 'K 线起点'],
];

export function Screener({
  horizon,
  strategy,
  open,
  request,
  useData,
  openScorecards,
  memory,
}: {
  horizon: string;
  strategy: string;
  memory: {current: Payload};
  open: (row: Payload, backtest?: boolean, navigation?: Payload[]) => void;
  request: Request;
  useData: DataHook;
  openScorecards: () => void;
}) {
  const saved = memory.current;
  const [group, setGroup] = useState<string>(saved.group ?? 'stock');
  const [hot, setHot] = useState<boolean>(saved.hot ?? false);
  const [input, setInput] = useState<string>(saved.query ?? '');
  const [query, setQuery] = useState<string>(saved.query ?? '');
  const [page, setPage] = useState<number>(saved.page ?? 1);
  const [sort, setSort] = useState<string>(saved.sort ?? 'score');
  const [focus, setFocus] = useState<string>(saved.focus ?? 'all');
  const [desc, setDesc] = useState<boolean>(saved.desc ?? true);
  const [review, setReview] = useState<boolean>(saved.review ?? false);
  const [history, setHistory] = useState<boolean>(saved.history ?? false);
  const [locate, setLocate] = useState<string>(saved.anchor ?? '');
  const returnTarget = useRef(locate);
  const table = useRef<HTMLTableElement>(null);
  useEffect(() => {
    Object.assign(memory.current, {group, hot, query, page, sort, focus, desc, review, history});
  }, [memory, group, hot, query, page, sort, focus, desc, review, history]);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState('');
  const [fetching, setFetching] = useState('');
  useEffect(() => {
    if (input.trim() === query) return;
    const timer = setTimeout(() => {
      setQuery(input.trim());
      setPage(1);
    }, 240);
    return () => clearTimeout(timer);
  }, [input, query]);
  const args = new URLSearchParams({
    group,
    horizon,
    strategy,
    focus,
    q: query,
    sort,
    direction: desc ? 'desc' : 'asc',
    page: String(page),
    history: history ? '1' : '0',
    locate,
    include_review: review ? '1' : '0',
    pool: hot ? 'hot' : 'all',
  });
  const {data, error, loading, refresh} = useData('/screener?' + args, 3500);
  const collection = useData('/research/daily', 20000);
  const scopes =
    group === 'crypto'
      ? [['crypto30', '主流币']]
      : group === 'etf'
        ? [
            ['fixed-etf', '固定 ETF'],
            ['rotation-etf', 'ETF 轮转'],
          ]
        : [
            ['fixed-stock', '固定美股'],
            ['hot', '热门'],
            ['rotation-stock', '美股轮转'],
          ];
  const scoreChecks = useData('/factors/scores');
  const [watched, setWatched] = useState('');
  const active = useRef(true);
  const requestId = useRef(0);
  useEffect(() => {
    active.current = true;
    return () => {
      active.current = false;
    };
  }, []);
  useEffect(() => {
    if (!returnTarget.current || !data) return;
    if (locate) {
      setPage(data.page);
      setLocate('');
      return;
    }
    const button = Array.from(table.current?.querySelectorAll<HTMLButtonElement>('[data-symbol]') ?? []).find(
      element => element.dataset.symbol === returnTarget.current,
    );
    if (button) {
      button.focus({preventScroll: true});
      button.scrollIntoView({block: 'center'});
    }
    returnTarget.current = '';
    memory.current.anchor = '';
  }, [locate, data, memory]);
  async function inspect(row: Payload, backtest = false) {
    const id = ++requestId.current;
    try {
      const snapshot = await request('/screener?' + args + '&navigation=1');
      if (!active.current || id !== requestId.current) return;
      memory.current.anchor = row.symbol;
      open(row, backtest, snapshot.navigation);
    } catch (err) {
      if (active.current) setProblem(err instanceof Error ? err.message : '无法读取榜单');
    }
  }
  const job = data?.job;
  const scanning = job && ['running', 'stopping'].includes(job.state);
  const items: Payload[] = data?.items ?? [];
  const updateSort = (id: string) => {
    setDesc(id === sort ? !desc : !['symbol', 'hot_priority'].includes(id));
    setSort(id);
    setPage(1);
    setHistory(false);
  };
  async function scan(scope: 'page' | 'group' | 'hot' | 'stop') {
    setBusy(true);
    setProblem('');
    try {
      const body: Payload = {group, horizon, strategy, include_review: review};
      if (scope === 'page') body.symbols = items.map(row => row.symbol);
      if (scope === 'hot' || (scope === 'page' && hot)) body.pool = 'hot';
      if (scope === 'hot') {
        body.symbols = items.map(row => row.symbol);
      }
      await request(scope === 'stop' ? '/scan/stop' : '/scan', body);
      refresh();
    } catch (err) {
      setProblem(err instanceof Error ? err.message : '无法启动扫描');
    } finally {
      setBusy(false);
    }
  }

  async function watch(row: Payload) {
    setProblem('');
    try {
      await request('/workspace', {action: 'add', symbol: row.symbol, list: '雷达观察'});
      setWatched(row.symbol + ' 已加入候选队列 · 雷达观察');
    } catch (err) {
      setProblem(row.symbol + ' · ' + (err instanceof Error ? err.message : '无法加入候选队列'));
    }
  }
  const levels: [number, number][] = data?.score_levels ?? [];
  const tied = levels.filter(([, n]) => n > 1);
  const checks: Payload[] = scoreChecks.data?.strategies?.[strategy] ?? [];

  async function fetchSymbol(symbol: string) {
    if (fetching || scanning || busy) return;
    setFetching(symbol);
    setProblem('');
    const params = new URLSearchParams({symbol, horizon, strategy});
    try {
      const history = await request('/history?' + params);
      if (history.error) setProblem(symbol + ' · ' + history.error);
      refresh();
    } catch (err) {
      setProblem(symbol + ' · ' + (err instanceof Error ? err.message : '行情请求失败'));
    } finally {
      setFetching('');
    }
  }

  return (
    <section className="panel radar">
      <div className="panel-title">
        <h2>
          <ScanLine size={18} /> 市场扫描
        </h2>
        <button className="button ghost" onClick={openScorecards}>
          查看成绩单
        </button>
      </div>
      <details className="evaluation-body">
        <summary>
          收盘采集 ·{' '}
          {scopes
            .map(([key, label]) => {
              const batch = collection.data?.batches?.[key];
              return `${label} ${batch?.ready == null ? '待核对' : `${batch.ready}/${batch.total}`}`;
            })
            .join(' · ')}
        </summary>
        {collection.error && (
          <p className="red" role="alert">
            {collection.error}
          </p>
        )}
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>批次</th>
                <th>收盘日</th>
                <th>行情源</th>
                <th>待补</th>
                <th>当前状态</th>
              </tr>
            </thead>
            <tbody>
              {scopes.map(([key, label]) => {
                const batch = collection.data?.batches?.[key];
                const failed = Object.entries(batch?.failed ?? {});
                return (
                  <tr key={key}>
                    <td>{label}</td>
                    <td>{batch?.expected_date ?? '—'}</td>
                    <td>{batch?.source ?? '—'}</td>
                    <td>
                      {batch?.missing_count ?? '—'}
                      {!!batch?.short_count && <small>另有 {batch.short_count} 只样本不足</small>}
                    </td>
                    <td>
                      {batch?.exhausted && <strong className="amber">重试耗尽 · </strong>}
                      {batch?.message ??
                        (batch?.state === 'complete' ? '已归档' : batch?.state === 'queued' ? '采集中' : '等待采集')}
                      {!!batch?.next_retry && <small>最早重试 {timeET(batch.next_retry)} ET</small>}
                      {!!failed.length && (
                        <small>
                          {failed
                            .slice(0, 3)
                            .map(([s, reason]) => `${s} ${String(reason)}`)
                            .join(' · ')}
                        </small>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <small>持仓、下一开盘候选和观察列表在各自扫描批次内优先获取。全部缺口在成绩单的收盘采集查看。</small>
      </details>
      <div className="catalog-toolbar">
        <div className="mini-segments" aria-label="标的分类">
          {Object.entries(markets).map(([id, label]) => (
            <button
              key={id}
              className={group === id ? 'active' : ''}
              aria-pressed={group === id}
              onClick={() => {
                setGroup(id);
                setHistory(false);
                setHot(false);
                setPage(1);
                setFocus('all');
                setSort(id === 'crypto' ? 'cap' : 'score');
                setDesc(true);
                setInput('');
                setQuery('');
                setProblem('');
              }}
            >
              {label}
            </button>
          ))}
        </div>
        {group === 'stock' && (
          <button
            className={'button ' + (hot ? 'primary' : 'ghost')}
            aria-pressed={hot}
            onClick={() => {
              setHot(!hot);
              setSort(hot ? 'score' : 'hot_priority');
              setDesc(hot);
              setPage(1);
              setInput('');
              setQuery('');
              setFocus('all');
              setProblem('');
            }}
          >
            <Flame size={16} />
            {hot ? '热门优先（已开启）' : '热门优先'}
          </button>
        )}
        <label className="search-box">
          <Search size={15} />
          <input
            aria-label="搜索证券目录"
            placeholder="搜索代码或名称"
            value={input}
            onChange={e => setInput(e.target.value)}
          />
        </label>
        <div className="scan-buttons">
          {hot ? (
            <button
              className="button primary"
              disabled={busy || !!fetching || scanning || !items.length}
              onClick={() => scan('hot')}
            >
              <ScanLine size={15} />
              扫描热门候选{items.length > 0 && ' ' + items.length + ' 只'}
            </button>
          ) : (
            <>
              <button
                className="button ghost"
                disabled={busy || !!fetching || scanning || !items.length}
                onClick={() => scan('page')}
              >
                <ScanLine size={15} />
                扫描本页
              </button>
              <button
                className="button primary"
                disabled={busy || !!fetching || scanning || !data?.group_total || data?.directory.fallback}
                onClick={() => scan('group')}
              >
                扫描全部{markets[group]}
              </button>
            </>
          )}
        </div>
      </div>
      {hot && (
        <div className="strength-strip hot-summary">
          <div>
            <Flame size={17} />
            <b>优先取数 · {data?.hot?.count ?? '—'} 只</b>
            <small>
              {data?.hot?.date ?? '—'} ·{' '}
              {data?.hot?.basis === 'closed'
                ? '常规时段已收盘'
                : data?.hot?.basis === 'provisional'
                  ? '盘中候选 · 尚未收盘'
                  : '等待可对齐榜单'}
            </small>
          </div>
          <small>
            Yahoo 涨幅榜、跌幅榜与活跃榜。股价 ≥ $5、估算成交额 ≥ $2,000 万，按大涨、大跌和放量交错排队。相对量为成交量
            / 近三个月日均量。
          </small>
          {data?.hot?.errors?.length > 0 && <p className="amber">部分榜单不可用，候选覆盖可能不足。</p>}
        </div>
      )}
      {group === 'etf' && (
        <label className="review-toggle">
          <input
            type="checkbox"
            checked={review}
            onChange={e => {
              setReview(e.target.checked);
              setPage(1);
            }}
          />
          显示疑似杠杆、反向 ETF {data?.excluded != null ? '（' + data.excluded + '）' : ''}
          <small>按名称标记，交易前核对基金资料</small>
        </label>
      )}
      <div className="radar-focus">
        <div className="mini-segments" aria-label="信号筛选">
          {[
            ['all', '全部'],
            ['setups', '条件成立'],
            ['risk', '风险观察'],
          ].map(([id, label]) => (
            <button
              key={id}
              className={focus === id ? 'active' : ''}
              aria-pressed={focus === id}
              onClick={() => {
                setFocus(id);
                setPage(1);
              }}
            >
              {label}
              {id !== 'all' && data?.watch_counts?.[id] != null && <small>{data.watch_counts[id]}</small>}
            </button>
          ))}
        </div>
        <details>
          <summary>筛选口径</summary>
          <p>
            条件成立取当前周期的收盘信号。风险观察仅显示收盘价和快均线都低于慢均线的标的，以及手动显示的疑似杠杆或反向
            ETF。
          </p>
        </details>
      </div>
      <div className="coverage-panel">
        <b>
          {data?.rank_end
            ? group === 'crypto'
              ? new Date((data.rank_end - (horizon === 'short' ? 0 : 1)) * 1000)
                  .toISOString()
                  .slice(0, horizon === 'short' ? 16 : 10) + ' UTC'
              : timeET(data.rank_end) + ' ET'
            : '等待收盘'}{' '}
          · {data?.coverage.ready ?? '—'} / {data?.covered_total ?? '—'} 只已评分
        </b>
        {['change', 'price'].includes(sort) && (
          <button
            className="button ghost"
            aria-pressed={history}
            onClick={() => {
              setHistory(!history);
              setPage(1);
            }}
          >
            {history ? '返回当期榜单' : '查看历史与缺数'} · {history ? data?.coverage.ready : data?.historical_count}
          </button>
        )}
        <div className="coverage-counters">
          <b>{data?.count?.toLocaleString('en-US') ?? '—'}</b> 匹配 /{' '}
          <b>{data?.group_total?.toLocaleString('en-US') ?? '—'}</b> 组内
          {Object.entries(states).map(([id, label]) => (
            <span key={id}>
              <i className={'coverage-key ' + id} />
              {label} <b>{data?.coverage[id] ?? '—'}</b>
            </span>
          ))}
          {data?.covered_total > 0 && (data.coverage.ready < 10 || data.coverage.ready < data.covered_total * 0.8) && (
            <strong className="amber">当前范围部分覆盖</strong>
          )}
        </div>
        {data?.covered_total > 0 && (
          <div className="coverage-track" aria-label="扫描结果覆盖率">
            {Object.keys(states).map(id => (
              <div
                key={id}
                className={id}
                style={{width: (100 * data.coverage[id]) / data.covered_total + '%'}}
                title={states[id] + ' ' + data.coverage[id]}
              />
            ))}
          </div>
        )}
        <small>
          {data?.directory.source ?? '读取目录'} · 目录时间 {timeET(data?.directory.asof)} ET
          {data?.directory.error && (
            <span className="amber">
              {' '}
              · {data.directory.fallback ? '目录暂不可用，显示内置关注池' : '目录刷新失败，使用缓存'}
            </span>
          )}
        </small>
        {data?.coverage.pending > 0 && (
          <p className="coverage-hint">取得行情后会显示收盘价、涨跌和评分。可逐只取行情，或扫描本页。</p>
        )}
        {data?.coverage.stale > data?.coverage.ready && (
          <p className="coverage-hint amber">
            {data.covered_total.toLocaleString('en-US')} 只里只有 {data.coverage.ready.toLocaleString('en-US')}{' '}
            只是最近收盘的评分；其中 {data.coverage.stale.toLocaleString('en-US')}{' '}
            只行情过期。收盘队列先更新固定池和热门股，再分批轮转市场。
          </p>
        )}
        {job && (
          <div className="scan-job">
            <Activity size={15} />
            <span>
              {markets[job.group]}
              {job.scope === 'hot' ? '热门批次' : ''} · {job.interval.toUpperCase()} · {jobs[job.state]} · {job.done}/
              {job.total} · {job.errors} 异常 {job.current && ' · ' + job.current}
            </span>
            {job.total > 0 && <progress max={job.total} value={job.done} aria-label="扫描进度" />}
            {job.archive_error && <small className="red">归档失败 · {job.archive_error}</small>}
            {job.scorecard_id && (
              <button className="button ghost" onClick={openScorecards}>
                打开成绩单
              </button>
            )}
            {scanning && (
              <button className="button ghost" disabled={busy || job.state === 'stopping'} onClick={() => scan('stop')}>
                <Square size={13} />
                停止
              </button>
            )}
          </div>
        )}
        {(problem || error) && (
          <div className="notice error" role="alert">
            {problem || error}
          </div>
        )}
        {watched && (
          <p className="coverage-hint" role="status">
            {watched}
          </p>
        )}
      </div>
      {sort === 'score' && levels.length > 0 && (
        <div className="score-honesty">
          <TriangleAlert size={15} />
          <div>
            <b>
              机会分只有 {levels.length} 档
              {tied.length
                ? `，${tied
                    .map(([v, n]) => `${v} 分 ${n} 只`)
                    .slice(0, 4)
                    .join('、')}`
                : ''}
              。
            </b>
            同分时按代码字母排列，排在前面不代表更好。
            {checks.length ? (
              <>
                {' '}
                因子实验室检验过中期规则的这个分数：
                {checks
                  .map(
                    c =>
                      `${c.label} IC ${c.ic_mean == null ? '—' : (c.ic_mean > 0 ? '+' : '') + c.ic_mean.toFixed(4)}、t ${c.t == null ? '—' : c.t.toFixed(2)}，${scoreChecks.data?.states?.[c.state] ?? c.state}（门槛 ${c.bar}）`,
                  )
                  .join('；')}
                。{horizon !== 'medium' && '当前是' + (horizon === 'short' ? '短期' : '长期') + '规则，没有单独检验。'}
              </>
            ) : (
              <> 这个分数还没在因子实验室检验过，不知道它能不能排序。</>
            )}
          </div>
        </div>
      )}
      {group !== 'crypto' && !hot && (
        <div className="strength-strip">
          <div>
            <TrendingUp size={17} />
            <b>相对强势 Top 5</b>
            <small>已评分 · 20 个交易日较 SPY · {data?.benchmark_date || '—'}</small>
          </div>
          {data?.leaders?.length > 0 ? (
            <div className="leader-list">
              {data.leaders.map((row: Payload) => (
                <button key={row.symbol} className="leader" onClick={() => inspect(row)}>
                  <b>{row.symbol}</b>
                  <span>{relative(row.relative_strength)}</span>
                </button>
              ))}
            </div>
          ) : (
            <small>扫描日线后，显示同日对齐且跑赢 SPY 的标的。</small>
          )}
        </div>
      )}
      <div className="table-wrap">
        <table ref={table} className="scan-table">
          <thead>
            <tr>
              {[
                columns[0],
                ...(hot
                  ? [
                      ['hot_priority', '优先级'],
                      ['hot_move', '榜单涨跌'],
                      ['hot_dollars', '估算成交额'],
                      ['hot_rvol', '相对量'],
                    ]
                  : []),
                ...columns.slice(1),
                ...(group === 'crypto' ? [['cap', '流通市值']] : [['relative_strength', '20 日较 SPY']]),
              ].map(([id, label]) => (
                <th key={id} aria-sort={sort === id ? (desc ? 'descending' : 'ascending') : 'none'}>
                  <button className="sort-button" onClick={() => updateSort(id)}>
                    {label}
                    {sort === id && (desc ? <ArrowDown size={13} /> : <ArrowUp size={13} />)}
                  </button>
                </th>
              ))}
              <th>状态与来源</th>
              <th>打开</th>
            </tr>
          </thead>
          <tbody>
            {items.map(row => (
              <tr key={row.symbol} className={['stale', 'error'].includes(row.state) ? 'dim-row' : undefined}>
                <td>
                  <button className="symbol-button" data-symbol={row.symbol} onClick={() => inspect(row)}>
                    {row.symbol}
                  </button>
                  <small title={row.name}>{row.name}</small>
                  <small className={row.state === 'ready' ? 'green' : 'amber'} title={row.error || row.source}>
                    {row.state === 'ready'
                      ? row.quality || '历史缓存'
                      : row.state === 'pending'
                        ? '待采集'
                        : row.state === 'stale'
                          ? '已过期'
                          : row.state === 'insufficient'
                            ? '样本不足'
                            : '待核验'}
                  </small>
                </td>
                {hot && (
                  <>
                    <td>
                      <b>{row.hot_priority}</b>
                      <small>{hotBuckets[row.hot_bucket]}</small>
                    </td>
                    <td className={row.hot_move > 0 ? 'green' : 'red'}>{pct(row.hot_move)}</td>
                    <td>{usd(row.hot_dollars)}</td>
                    <td>{row.hot_rvol == null ? '—' : row.hot_rvol.toFixed(1) + '×'}</td>
                  </>
                )}
                <td>
                  {row.score == null ? (
                    '—'
                  ) : (
                    <span className="rank-score">
                      <span className="score">
                        <span style={{width: row.score + '%'}} />
                      </span>
                      {row.score}
                    </span>
                  )}
                </td>
                <td>
                  {['pending', 'error', 'stale'].includes(row.state) ? (
                    <button
                      className="quote-fetch"
                      disabled={!!fetching || busy || scanning}
                      aria-label={'取行情 ' + row.symbol}
                      onClick={() => fetchSymbol(row.symbol)}
                    >
                      {row.price != null && usd(row.price) + ' · '}
                      {fetching === row.symbol ? (
                        <>
                          <LoaderCircle className="spin" size={13} />
                          读取中
                        </>
                      ) : row.state === 'pending' ? (
                        '取行情'
                      ) : (
                        '重试行情'
                      )}
                    </button>
                  ) : (
                    usd(row.price)
                  )}
                </td>
                <td>{pct(row.change)}</td>
                <td>{timeET(row.asof)}</td>
                {group === 'crypto' ? (
                  <td>{usd(row.market_cap)}</td>
                ) : (
                  <td className={(row.relative_strength ?? 0) > 0 ? 'green' : ''}>{relative(row.relative_strength)}</td>
                )}
                <td title={row.error || row.delay || ''}>
                  <span className={'row-state ' + row.state}>
                    {states[row.state]}
                    {sort === 'change' && row.state === 'ready' && !row.comparable ? ' · 前一根未对齐' : ''}
                  </span>
                  {row.review ? (
                    <span className="row-state stale"> · 结构需复核</span>
                  ) : row.watch === 'risk' ? (
                    <span className="row-state stale"> · 弱势</span>
                  ) : row.watch === 'setups' ? (
                    <span className="row-state ready"> · 条件成立</span>
                  ) : null}
                  {row.error && (
                    <details>
                      <summary>失败原因</summary>
                      <small>{row.error}</small>
                    </details>
                  )}
                  {row.fetched_at && (
                    <small>
                      {row.source} · 获取 {timeET(row.fetched_at)} ET
                    </small>
                  )}
                </td>
                <td>
                  <div className="row-actions">
                    <button className="icon-button" aria-label={'查看 ' + row.symbol} onClick={() => inspect(row)}>
                      <ArrowUpRight size={16} />
                    </button>
                    <button
                      className="icon-button"
                      aria-label={'回测 ' + row.symbol}
                      onClick={() => inspect(row, true)}
                    >
                      <FlaskConical size={16} />
                    </button>
                    {group !== 'crypto' && (
                      <button
                        className="icon-button"
                        aria-label={'加入候选队列 ' + row.symbol}
                        title="加入候选队列 · 雷达观察"
                        onClick={() => watch(row)}
                      >
                        <Bookmark size={16} />
                      </button>
                    )}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {!items.length && (
          <div className="empty">
            <Database size={22} />
            {loading
              ? '正在读取公开标的目录…'
              : error
                ? '目录读取失败'
                : hot && data?.hot?.basis === 'unavailable'
                  ? '免费榜单暂时没有可对齐的数据'
                  : '没有匹配标的'}
          </div>
        )}
      </div>
      <div className="radar-footer">
        <span>
          {group === 'crypto'
            ? 'Coinbase USD 现货 · 市值排名定期刷新'
            : '交易所目录 · Yahoo 公开历史 · 美股行情延迟未知'}{' '}
          · 缓慢扫全组，可停止后继续
        </span>
        <div className="pagination">
          <button
            className="icon-button"
            aria-label="上一页"
            disabled={!data || data.page <= 1}
            onClick={() => setPage(data.page - 1)}
          >
            <ChevronLeft size={18} />
          </button>
          <span>
            {data?.page ?? page} / {data?.pages ?? '—'}
          </span>
          <button
            className="icon-button"
            aria-label="下一页"
            disabled={!data || data.page >= data.pages}
            onClick={() => setPage(data.page + 1)}
          >
            <ChevronRight size={18} />
          </button>
        </div>
      </div>
    </section>
  );
}

const postureText: Record<string, [string, string]> = {
  normal: ['趋势支撑', 'SPY 在 50 日 EMA 上方，30 天隐含波动率低于 3 个月。'],
  mixed: ['留意风险', 'SPY 低于 50 日 EMA，或 30 天隐含波动率不低于 3 个月。'],
  caution: ['环境偏弱', 'SPY 低于 50 日 EMA，同时 30 天隐含波动率不低于 3 个月。'],
  unavailable: ['环境待确认', '等待同一交易日的有效收盘数据。'],
};
export function MarketPulse({useData}: {useData: DataHook}) {
  const {data, error, loading} = useData('/market-context', 120000);
  const posture = data?.posture ?? 'unavailable';
  const [title, explain] = postureText[posture] ?? postureText.unavailable;
  return (
    <details className={'panel market-pulse ' + posture}>
      <summary>
        <span className="pulse-verdict">
          <ShieldCheck size={18} />
          <span>美股环境</span>
          <b>{loading ? '读取中' : error ? '数据读取失败' : title}</b>
        </span>
        <span>
          SPY <b>{data?.spy?.stale ? '—' : pct(data?.spy?.change)}</b>
        </span>
        <span>
          VIX <b>{!data?.vix?.stale && data?.vix?.close != null ? data.vix.close.toFixed(2) : '—'}</b>
        </span>
        <span>
          VIX / VIX3M <b>{data?.ratio?.toFixed(2) ?? '—'}</b>
        </span>
        <span className="pulse-date">
          {data?.spy?.date ?? '—'} · 日线收盘 <ChevronRight size={14} />
        </span>
      </summary>
      <div className="pulse-detail">
        <p>{error || explain} 环境标签供人工判断。</p>
        <span>
          SPY {usd(data?.spy?.close)} · EMA 50 {usd(data?.spy?.ema50)} · {data?.spy?.date ?? '—'} · Yahoo Finance
          {data?.spy?.stale ? '（过期或缺失）' : ''}
        </span>
        <span>
          VIX / VIX3M · {data?.vix?.date ?? '—'} / {data?.vix3m?.date ?? '—'} ·{' '}
          <a href="https://www.cboe.com/tradable_products/vix/term_structure" target="_blank" rel="noreferrer">
            Cboe
          </a>
          {data?.ratio == null ? '（日期未对齐或数据不可用）' : ''}
        </span>
      </div>
    </details>
  );
}

export function DecisionCard({
  plan,
  fresh,
  loading,
  riskReview,
  horizon,
  strategy,
  asof,
}: {
  plan?: Payload;
  fresh: boolean;
  loading: boolean;
  riskReview: boolean;
  horizon?: string;
  strategy?: string;
  asof?: number;
}) {
  const ready = fresh && plan?.score != null;
  const triggered = ready && plan?.eligible && !riskReview;
  const weak = ready && plan?.entry < plan?.slow && plan?.fast < plan?.slow;
  const title = loading
    ? '读取收盘信号'
    : !fresh
      ? '等待有效数据'
      : riskReview
        ? '复核 ETF 结构'
        : !ready
          ? '样本不足'
          : triggered
            ? '入场条件成立'
            : weak
              ? '趋势偏弱，暂缓入场'
              : '等待入场确认';
  const note = triggered
    ? '下一根开盘复核价格；跳空后重新算仓位。'
    : weak
      ? '收盘价和快均线都低于慢均线。'
      : plan?.reason;
  return (
    <div className="decision-card">
      <div className={'decision-verdict ' + (triggered ? 'validated' : weak || riskReview ? 'cautious' : '')}>
        <span className="eyebrow">
          {horizon} · {strategy}
        </span>
        <div>
          {triggered ? <Target size={17} /> : weak || riskReview ? <TriangleAlert size={17} /> : <Activity size={17} />}
          <b>{title}</b>
        </div>
        <p>{riskReview ? '该 ETF 有杠杆或反向结构标记。' : ready ? note : ''}</p>
      </div>
      {ready && !riskReview && (
        <div className="decision-levels">
          <span className="level-caption">{triggered ? '进出场参考价' : '观察情景 · 等待确认'}</span>
          <div className="price-ladder">
            <div>
              <span>参考止损</span>
              <b className="red">{usd(plan?.stop)}</b>
            </div>
            <div>
              <span>收盘参考</span>
              <b>{usd(plan?.entry)}</b>
            </div>
            <div>
              <span>参考止盈</span>
              {plan?.target == null ? <b className="subtle">不设</b> : <b className="green">{usd(plan?.target)}</b>}
            </div>
          </div>
          {plan?.target != null && (
            <div className="level-track" aria-hidden="true">
              <i style={{left: (100 * (plan!.entry - plan!.stop)) / (plan!.target - plan!.stop) + '%'}} />
            </div>
          )}
          <div className="level-footer">
            <span>
              {plan?.reward_risk == null ? (
                <>
                  退出方式 <b>{plan?.exit_label ?? '止损 · 跌破慢均线 · 时间'}</b>
                </>
              ) : (
                <>
                  计划盈亏比 <b>1 : {plan?.reward_risk?.toFixed(1)}</b>
                </>
              )}
            </span>
            <small>{timeET(asof)} ET</small>
          </div>
        </div>
      )}
    </div>
  );
}

export function ScoreBreakdown({plan}: {plan?: Payload}) {
  const [factor, setFactor] = useState<number | null>(null);
  const factors: Payload[] = plan?.breakdown ?? [];
  const selected = factor === null ? null : factors[factor];
  return (
    <div className="factor-panel">
      <div className="factor-total">
        <b>{plan?.score ?? '—'}</b>
        <span>/ 100 · 规则匹配度</span>
      </div>
      <div className="factor-grid">
        {factors.map((item, i) => (
          <button
            key={item.label}
            aria-pressed={factor === i}
            className={item.passed ? 'passing' : ''}
            onClick={() => setFactor(factor === i ? null : i)}
          >
            <span>{item.label}</span>
            <b>
              {item.points}/{item.weight}
            </b>
          </button>
        ))}
      </div>
      <p>{selected ? selected.label + (selected.passed ? '已满足。' : '未满足。') : plan?.reason || '等待行情数据'}</p>
    </div>
  );
}

type Point = {time: number; value: number};
const METRICS: Record<string, {label: string; color: string; help: string}> = {
  tvl: {label: 'DeFi 锁仓价值', color: palette.ice, help: '以美元计价，变化同时受资产价格和锁仓规模影响。'},
  stable: {
    label: '美元稳定币流通市值',
    color: palette.amber,
    help: '统计该链上美元挂钩稳定币的流通价值，供给变化可能来自铸造、赎回或跨链净变化。',
  },
};
function ChainChart({points, color}: {points: Point[]; color: string}) {
  const ref = useRef<HTMLDivElement>(null);
  const [selection, setSelection] = useState<{series: Point[]; point: Point} | null>(null);
  useEffect(() => {
    if (!ref.current || !points.length) return;
    const chart = createChart(ref.current, resultChartOptions({localization: {priceFormatter: (n: number) => usd(n)}}));
    const series = chart.addSeries(AreaSeries, {
      lineColor: color,
      topColor: color + '48',
      bottomColor: color + '04',
      lineWidth: 2,
    });
    series.setData(points.map(x => ({...x, time: x.time as UTCTimestamp})));
    chart.subscribeCrosshairMove(event => {
      const data = event.seriesData.get(series);
      setSelection(
        typeof event.time === 'number' && data && 'value' in data
          ? {series: points, point: {time: event.time, value: data.value}}
          : null,
      );
    });
    chart.timeScale().fitContent();
    return () => chart.remove();
  }, [points, color]);
  const point = selection?.series === points ? selection.point : points.at(-1);
  return (
    <>
      <div className="chart-readout">
        {point ? new Date(point.time * 1000).toISOString().slice(0, 10) : '—'} UTC <b>{usd(point?.value)}</b>
      </div>
      <div ref={ref} className="chain-chart" />
    </>
  );
}

export function ChainContext({useData}: {useData: DataHook}) {
  const [chain, setChain] = useState('Solana');
  const [range, setRange] = useState(90);
  const {data, error, loading, refresh} = useData('/onchain?chain=' + chain, 300000);
  const pressure = data?.chain === chain ? data.pressure : null;
  const metrics: Payload[] = data?.chain === chain ? data.metrics : [];
  return (
    <div className="chain-context">
      <section className="panel">
        <div className="panel-title">
          <h2>
            <Waves size={18} />
            网络环境
          </h2>
          <button className="button ghost" onClick={refresh}>
            重读数据
          </button>
        </div>
        <div className="catalog-toolbar">
          <div className="mini-segments" aria-label="区块链网络">
            {['Solana', 'Ethereum', 'Base', 'Arbitrum', 'Bitcoin'].map(name => (
              <button
                key={name}
                aria-pressed={chain === name}
                className={chain === name ? 'active' : ''}
                onClick={() => setChain(name)}
              >
                {name}
              </button>
            ))}
          </div>
          <div className="mini-segments" aria-label="链上历史显示范围">
            {[30, 90, 180].map(n => (
              <button
                key={n}
                aria-pressed={range === n}
                className={range === n ? 'active' : ''}
                onClick={() => setRange(n)}
              >
                {n}D
              </button>
            ))}
          </div>
        </div>
        <div className="coverage-panel pressure">
          <div>
            <span>链上环境压力</span>
            <strong>
              {pressure?.score ?? '—'} <small>/ 100</small>
            </strong>
          </div>
          <div>
            <progress aria-label="链上环境压力" max={100} value={pressure?.score} hidden={!pressure} />
            <p>
              {pressure
                ? '用 TVL 与稳定币的 7 日变化，分别和此前 90 天比较。越少见的低变化，压力值越高。'
                : '需要同一时点的两组完整历史，缺失或过期时暂不评分。'}
            </p>
            <small>
              {pressure ? new Date(pressure.asof * 1000).toISOString().slice(0, 10) + ' UTC · ' : ''}链级研究指标 ·
              独立于标的机会分与回测
            </small>
          </div>
        </div>
      </section>
      {loading && <section className="panel empty">正在读取 {chain} 的公开日度数据…</section>}
      {error && (
        <div className="notice error" role="alert">
          {error}
        </div>
      )}
      <div className="chain-grid">
        {metrics.map(metric => {
          const {label, color, help} = METRICS[metric.id];
          const points: Point[] = metric.points;
          const end = points.at(-1)?.time ?? 0;
          const visible = points.filter(point => point.time > end - range * 86400);
          return (
            <section className="panel" key={chain + metric.id}>
              <div className="panel-title">
                <h2>{label}</h2>
                <span className={'row-state ' + (metric.stale ? 'stale' : 'ready')}>
                  {metric.stale ? '数据缺失／过期' : '日度'}
                </span>
              </div>
              <div className="chain-metric">
                <b>{usd(metric.value)}</b>
                <span>{pct(metric.change_7d)} · 7 日</span>
              </div>
              {points.length ? (
                <ChainChart points={visible} color={color} />
              ) : (
                <div className="empty">{metric.error || '该网络缺少此项数据'}</div>
              )}
              <div className="panel-foot">
                {help}
                <br />
                获取于 {timeET(metric.fetched_at)} ET ·{' '}
                <a href={metric.url} target="_blank" rel="noreferrer">
                  DeFiLlama 数据源
                </a>
                {metric.error && ' · ' + metric.error}
              </div>
            </section>
          );
        })}
      </div>
    </div>
  );
}

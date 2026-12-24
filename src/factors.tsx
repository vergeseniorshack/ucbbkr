// 📡 Signals → https://194-242-56-10.sslip.io/m/gh
import {useEffect, useRef, useState} from 'react';
import {createChart, HistogramSeries, LineSeries} from 'lightweight-charts';
import {LoaderCircle, Lock, LockOpen, Play, Sigma, TriangleAlert} from 'lucide-react';
import type {DataHook, Payload} from './research';
import {alpha, palette, resultChartOptions} from './theme';

type Request = (path: string, body?: Payload) => Promise<any>;
const num = (v?: number | null, d = 2) => (v == null || !Number.isFinite(v) ? '—' : v.toFixed(d));
const signed = (v?: number | null, d = 4) =>
  v == null || !Number.isFinite(v) ? '—' : (v > 0 ? '+' : '') + v.toFixed(d);
const pct = (v?: number | null, d = 1) =>
  v == null || !Number.isFinite(v) ? '—' : (v > 0 ? '+' : '') + (v * 100).toFixed(d) + '%';
const tone = (v?: number | null) => (v == null ? '' : v > 0 ? 'green' : v < 0 ? 'red' : '');
const when = (t?: number | null) =>
  t
    ? new Date(t * 1000).toLocaleString('zh-CN', {
        timeZone: 'America/New_York',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        hour12: false,
      }) + ' ET'
    : '—';
const STATE_TONE: Record<string, string> = {
  pass: 'lime',
  fail: 'red',
  insufficient: 'muted',
  confirmed: 'lime',
  rejected: 'red',
};
const store = {
  get(key: string, fallback: string) {
    try {
      return localStorage.getItem(key) ?? fallback;
    } catch {
      return fallback;
    }
  },
  set(key: string, value: string) {
    try {
      localStorage.setItem(key, value);
    } catch {
      /* storage unavailable */
    }
  },
};

function Verdict({
  state,
  holdout,
  states,
  failed,
}: {
  state?: string;
  holdout?: string | null;
  states: Record<string, string>;
  failed?: string[];
}) {
  if (!state) return <span className="subtle">未运行</span>;
  return (
    <span className="verdict-pills">
      <span className={'pill ' + STATE_TONE[state]}>{states[state]}</span>
      {holdout && <span className={'pill ' + STATE_TONE[holdout]}>{states[holdout]}</span>}
      {!!failed?.length && (
        <small className="verdict-reason" title={failed.join('\n')}>
          未过：{failed[0]}
          {failed.length > 1 ? ` 等 ${failed.length} 项` : ''}
        </small>
      )}
    </span>
  );
}

function IcChart({series}: {series: Payload[]}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!ref.current || series.length < 2) return;
    const chart = createChart(
      ref.current,
      resultChartOptions({
        leftPriceScale: {visible: true, borderColor: palette.border},
        rightPriceScale: {borderColor: palette.border},
      }),
    );
    const bars = chart.addSeries(HistogramSeries, {
      priceScaleId: 'left',
      priceLineVisible: false,
      lastValueVisible: false,
    });
    bars.setData(
      series.map(p => ({time: p.date, value: p.ic, color: alpha(p.ic >= 0 ? palette.up : palette.down, 0.35)})),
    );
    let total = 0;
    const cumulative = series.map(p => ({time: p.date, value: (total += p.ic), holdout: p.holdout}));
    const dev = chart.addSeries(LineSeries, {color: palette.amber, lineWidth: 2, priceLineVisible: false});
    dev.setData(cumulative.filter(p => !p.holdout).map(({time, value}) => ({time, value})));
    const held = cumulative.filter(p => p.holdout);
    if (held.length) {
      const lastDev = cumulative.filter(p => !p.holdout).slice(-1)[0];
      const line = chart.addSeries(LineSeries, {color: palette.ice, lineWidth: 2, priceLineVisible: false});
      line.setData([...(lastDev ? [lastDev] : []), ...held].map(({time, value}) => ({time, value})));
    }
    chart.timeScale().fitContent();
    return () => chart.remove();
  }, [series]);
  return <div className="fl-chart crt" ref={ref} />;
}

function EquityChart({points}: {points: Payload[]}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!ref.current || points.length < 2) return;
    const chart = createChart(ref.current, resultChartOptions());
    for (const [key, color, width] of [
      ['spy', palette.steel, 1],
      ['ew', palette.ice, 1],
      ['top', palette.amber, 2],
    ] as const) {
      const line = chart.addSeries(LineSeries, {
        color,
        lineWidth: width,
        priceLineVisible: false,
        lastValueVisible: true,
      });
      line.setData(points.filter(p => p[key] != null).map(p => ({time: p.date, value: p[key]})));
    }
    chart.timeScale().fitContent();
    return () => chart.remove();
  }, [points]);
  return <div className="fl-chart crt" ref={ref} />;
}

function Bars({rows, unit}: {rows: [string, number | null][]; unit: string}) {
  const peak = Math.max(1e-9, ...rows.map(([, v]) => Math.abs(v ?? 0)));
  return (
    <div className="fl-bars">
      {rows.map(([label, value]) => (
        <div key={label}>
          <span>{label}</span>
          <i>
            <em
              className={value != null && value < 0 ? 'neg' : 'pos'}
              style={{width: `${(Math.abs(value ?? 0) / peak) * 50}%`}}
            />
          </i>
          <b className={tone(value)}>
            {value == null ? '—' : signed(value, unit === 'bps' ? 1 : 4)}
            {unit === 'bps' ? ' bps' : ''}
          </b>
        </div>
      ))}
    </div>
  );
}

function Checks({items}: {items: Payload[]}) {
  return (
    <ol className="check-list">
      {items.map((c, i) => (
        <li key={i} className={c.ok ? 'pass' : 'fail'}>
          <i className="lamp" />
          <div className="check-name">
            <b>{c.label}</b>
          </div>
          <span className="check-detail">{c.detail}</span>
          <span className="check-state">{c.ok ? 'PASS' : 'FAIL'}</span>
        </li>
      ))}
    </ol>
  );
}

function BlockStats({s, horizon}: {s: Payload; horizon: number}) {
  const cards: [string, string, string, string][] = [
    [
      'IC 均值',
      signed(s.ic_mean),
      `IC 为正的日子 ${num(s.positive == null ? null : s.positive * 100, 0)}% · ${s.dates} 个日期`,
      tone(s.ic_mean),
    ],
    ['t 值', num(s.t), `Newey-West · 约 ${s.independent} 个不重叠 ${horizon} 日窗口`, ''],
    ['ICIR（逐日）', num(s.icir, 3), 'IC 均值 ÷ IC 标准差', ''],
    [
      'Top 组年化',
      pct(s.top_annual),
      `扣成本 · 等权 ${pct(s.ew_annual)} · SPY ${pct(s.spy_annual)}`,
      tone((s.top_annual ?? 0) - (s.ew_annual ?? 0)),
    ],
    [
      '多空价差',
      s.long_short == null ? '—' : signed(s.long_short, 1) + ' bps',
      `每 ${horizon} 日 · 第 5 组减第 1 组 · 未扣成本`,
      tone(s.long_short),
    ],
    [
      'Top 组换手',
      num(s.turnover == null ? null : s.turnover * 100, 0) + '%',
      `每次调仓换掉的比例 · 回撤 ${pct(s.top_drawdown)}`,
      '',
    ],
  ];
  return (
    <div className="fl-cards">
      {cards.map(([name, value, hint, cls]) => (
        <div key={name}>
          <span>{name}</span>
          <b className={cls}>{value}</b>
          <small>{hint}</small>
        </div>
      ))}
    </div>
  );
}

function TrialView({
  id,
  request,
  useData,
  states,
  open,
  running,
}: {
  id: string;
  request: Request;
  useData: DataHook;
  states: Record<string, string>;
  open: (row: Payload) => void;
  running: boolean;
}) {
  const view = useData('/factors/trial/' + id, running ? 5000 : 0);
  const [opened, setOpened] = useState<Payload | null>(null);
  const [block, setBlock] = useState<'development' | 'holdout'>('development');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    setOpened(null);
    setBlock('development');
    setError('');
  }, [id]);
  const trial = opened ?? view.data;
  if (view.error)
    return (
      <section className="panel">
        <div className="evaluation-body">
          <div className="notice error">{view.error}</div>
        </div>
      </section>
    );
  if (!trial)
    return (
      <section className="panel">
        <div className="evaluation-body subtle">读取因子结果…</div>
      </section>
    );
  const r = trial.result,
    v = trial.verdict,
    h = trial.horizon;
  const shown = block === 'holdout' && r.holdout ? r.holdout : r.development;
  async function unlock() {
    if (!window.confirm('留出期只能打开一次，打开后会记录在案，并提高之后打开的门槛。确定打开？')) return;
    setBusy(true);
    setError('');
    try {
      const value = await request('/factors/trial/' + id + '/holdout', {});
      setOpened(value);
      setBlock('holdout');
    } catch (ex) {
      setError(ex instanceof Error ? ex.message : '打开失败');
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <section className="panel">
        <div className="panel-title">
          <h2>
            <Sigma size={16} />
            {trial.name}
          </h2>
          <Verdict state={v.state} holdout={v.holdout_state} states={states} />
        </div>
        <div className="evaluation-body">
          <code className="fl-expr">{trial.text}</code>
          <p className="fineprint">
            {({us: '美股全市场', us10: '美股长历史', old: '美股早年', pool: '固定池 60 只'} as Payload)[trial.universe]}{' '}
            · 判定周期 {h} 日（次日开盘买入，{h} 个交易日后开盘卖出）· 数据 {trial.data.first} 至 {trial.data.last} ·
            每天约 {trial.data.names_median} 只 · 预热 {trial.lookback} 日 · 运行 {trial.runs} 次 · 最近{' '}
            {when(trial.updated)}
          </p>
          {trial.note && <p className="subtle">{trial.note}</p>}
          {trial.why && <p className="subtle">运行前写下的理由：{trial.why}</p>}
          {trial.same_bets?.length > 0 && (
            <div className="notice">
              <TriangleAlert size={16} />
              <span>
                和之前试过的因子基本是同一个赌注：
                {trial.same_bets
                  .map((x: Payload) => `${x.name}（每日 IC 相关 ${num(x.corr)}，${states[x.state] ?? x.state}）`)
                  .join('、')}
                。换写法或取负号重试，不算新想法。
              </span>
            </div>
          )}
          {error && (
            <div className="notice error" role="alert">
              {error}
            </div>
          )}
        </div>
        {!shown ? (
          <div className="evaluation-body">
            <div className="notice">
              <TriangleAlert size={16} />
              <span>开发期没有足够的有效日期。</span>
            </div>
          </div>
        ) : (
          <>
            <div className="catalog-toolbar">
              <div className="mini-segments" role="group" aria-label="样本区间">
                <button className={block === 'development' ? 'active' : ''} onClick={() => setBlock('development')}>
                  开发期{' '}
                  <small>
                    {r.development?.first}–{r.development?.last}
                  </small>
                </button>
                {!trial.historic && (
                  <button
                    className={block === 'holdout' ? 'active' : ''}
                    disabled={!r.holdout}
                    onClick={() => setBlock('holdout')}
                  >
                    {r.holdout ? <LockOpen size={13} /> : <Lock size={13} />} 留出期{' '}
                    {r.holdout && (
                      <small>
                        {r.holdout.first}–{r.holdout.last}
                      </small>
                    )}
                  </button>
                )}
              </div>
              <span className="subtle">
                {trial.historic
                  ? '历史检验样本，没有留出期'
                  : block === 'holdout'
                    ? '留出期结果'
                    : '只看开发期，留出期锁着'}
              </span>
            </div>
            <BlockStats s={shown} horizon={h} />
            <div className="fl-grid">
              <div>
                <h3>
                  累计 IC <small>每日 {h} 日 Rank IC 的累加；琥珀为开发期，蓝为留出期</small>
                </h3>
                <IcChart series={r.ic_series} />
              </div>
              <div>
                <h3>
                  Top 组净值{' '}
                  <small>
                    <i className="legend-dot gold" />
                    Top 组扣成本 <i className="legend-dot ice" />
                    等权全部 <i className="legend-dot steel" />
                    SPY
                  </small>
                </h3>
                <EquityChart points={shown.equity} />
              </div>
              <div>
                <h3>
                  五组收益{' '}
                  <small>
                    每 {h} 日，减去当天等权平均 · 单调 {num(shown.monotonic)}
                  </small>
                </h3>
                <Bars
                  unit="bps"
                  rows={(shown.quintiles ?? []).map((q: number, i: number) => [
                    `第 ${i + 1} 组${i === 0 ? ' 低' : i === 4 ? ' 高' : ''}`,
                    q,
                  ])}
                />
              </div>
              <div>
                <h3>
                  衰减 <small>因子与 k 天后那一天收益的 IC（开发期）· 前后排名相关 {num(r.stability, 2)}</small>
                </h3>
                <Bars unit="ic" rows={r.decay.map((d: Payload) => [`k = ${d.lag}`, d.ic])} />
              </div>
            </div>
          </>
        )}
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>收益窗口</th>
                <th>开发期 IC</th>
                <th>t</th>
                {r.horizons.holdout && (
                  <>
                    <th>留出期 IC</th>
                    <th>t</th>
                  </>
                )}
              </tr>
            </thead>
            <tbody>
              {['1', '5', '10', '20'].map(k => {
                const d = r.horizons.development[k],
                  o = r.horizons.holdout?.[k];
                return (
                  <tr key={k} className={Number(k) === h ? 'selected-row' : ''}>
                    <td>
                      {k} 日{Number(k) === h && ' · 判定用'}
                    </td>
                    <td className={tone(d?.ic_mean)}>{signed(d?.ic_mean)}</td>
                    <td>{num(d?.t)}</td>
                    {r.horizons.holdout && (
                      <>
                        <td className={tone(o?.ic_mean)}>{signed(o?.ic_mean)}</td>
                        <td>{num(o?.t)}</td>
                      </>
                    )}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <div className="panel-foot">只有判定周期算结论；其他窗口供参考，换判定周期要重新检验，会计入一次尝试。</div>
      </section>

      <section className="panel">
        <div className="panel-title">
          <h2>结论</h2>
          <span className="subtle">按当前尝试次数重新判定</span>
        </div>
        <Checks items={v.checks} />
        {v.holdout_checks && (
          <>
            <div className="evaluation-body">
              <b>留出期</b>
            </div>
            <Checks items={v.holdout_checks} />
          </>
        )}
        <div className="evaluation-body">
          {trial.can_open && !opened && (
            <button className="button primary" disabled={busy} onClick={unlock}>
              <LockOpen size={15} />
              {busy ? '打开中' : '打开留出期（只能一次）'}
            </button>
          )}
          {!trial.historic && !trial.can_open && !r.holdout && (
            <p className="subtle">
              <Lock size={13} /> {v.state === 'pass' ? '留出期还没有数据。' : '开发期通过后才能打开留出期。'}
            </p>
          )}
        </div>
        <div className="panel-foot">
          门槛随尝试次数提高：试得越多，偶然「显著」的越多。留出期打开后不能再锁上，之后改写表达式再看留出期，等于把它当成开发期用了。
        </div>
      </section>

      {!!trial.correlations?.length && (
        <section className="panel">
          <div className="panel-title">
            <h2>和因子库的相关性</h2>
            <span className="subtle">开发期每 5 天取一次的截面排名相关，取平均</span>
          </div>
          <div className="evaluation-body">
            <Bars unit="ic" rows={trial.correlations.slice(0, 8).map((c: Payload) => [c.name, c.corr])} />
          </div>
          <div className="panel-foot">和已有因子相关超过 0.7，基本是同一个东西换了写法。</div>
        </section>
      )}

      {r.latest && (
        <section className="panel">
          <div className="panel-title">
            <h2>最新排名 · {r.latest.date}</h2>
            <span className="subtle">{r.latest.names} 只合格股票</span>
          </div>
          <div className="fl-latest">
            {[
              ['top', '因子值最高 20 只'],
              ['bottom', '因子值最低 20 只'],
            ].map(([key, label]) => (
              <div key={key}>
                <h3>{label}</h3>
                <ol>
                  {r.latest[key].map((x: Payload) => (
                    <li key={x.symbol}>
                      <button
                        className="text-button"
                        onClick={() => open({symbol: x.symbol, name: x.symbol, asset: 'stock'})}
                      >
                        {x.symbol}
                      </button>
                      <span>{num(x.value, 4)}</span>
                      <small>${num(x.close)}</small>
                    </li>
                  ))}
                </ol>
              </div>
            ))}
          </div>
          <div className="panel-foot">
            只在开发期通过后显示。这是研究排名，不是买卖建议；数据截至缓存里最近一次扫描。
          </div>
        </section>
      )}
    </>
  );
}

export function FactorLab({
  useData,
  request,
  open,
}: {
  useData: DataHook;
  request: Request;
  open: (row: Payload) => void;
}) {
  const [universe, setUniverseState] = useState(() => store.get('vector-factor-universe', 'us'));
  const [selected, setSelected] = useState('');
  const detail = useRef<HTMLDivElement>(null);
  const jump = useRef(false);
  function pick(id: string) {
    if (id === selected) {
      detail.current?.scrollIntoView({block: 'start'});
      return;
    } // already open: just bring it into view
    jump.current = true;
    setSelected(id);
  }
  useEffect(() => {
    if (!jump.current || !selected) return;
    jump.current = false;
    requestAnimationFrame(() => detail.current?.scrollIntoView({block: 'start'}));
  }, [selected]);
  const [expr, setExpr] = useState('rank(mom_6_1) - rank(ts_std(ret, 60))');
  const [name, setName] = useState('');
  const [why, setWhy] = useState('');
  const [horizon, setHorizon] = useState(5);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [polling, setPolling] = useState(false);
  const data = useData('/factors?universe=' + universe, polling ? 2500 : 20000);
  const o = data.data;
  const job = o?.job;
  const running = job?.state === 'running';
  const seen = useRef<string | null>(null);
  useEffect(() => {
    setPolling(!!running);
  }, [running]);
  useEffect(() => {
    if (job?.state === 'complete' && job.result_id && seen.current !== job.id) {
      seen.current = job.id;
      setSelected(job.result_id);
    }
  }, [job?.state, job?.id, job?.result_id]);
  function setUniverse(value: string) {
    setUniverseState(value);
    store.set('vector-factor-universe', value);
    setSelected('');
  }
  async function start(path: string, body: Payload) {
    setBusy(true);
    setError('');
    try {
      await request(path, body);
      setPolling(true);
      data.refresh();
    } catch (ex) {
      setError(ex instanceof Error ? ex.message : '无法启动');
    } finally {
      setBusy(false);
    }
  }
  const states: Record<string, string> = o?.states ?? {};
  const meta = o?.universes?.[universe];
  return (
    <div className="evaluation-layout fl-lab">
      <section className="panel">
        <div className="panel-title">
          <h2>
            <Sigma size={17} />
            因子实验室
          </h2>
          <div className="mini-segments" role="group" aria-label="因子样本">
            {Object.entries(o?.universes ?? {us: {label: '美股全市场'}, pool: {label: '固定池 60 只'}}).map(
              ([id, u]: [string, any]) => (
                <button
                  key={id}
                  className={universe === id ? 'active' : ''}
                  aria-pressed={universe === id}
                  onClick={() => setUniverse(id)}
                >
                  {u.label}
                  <small>{u.span}</small>
                </button>
              ),
            )}
          </div>
        </div>
        <div className="evaluation-body">
          <p className="subtle">
            因子是每只股票每天收盘后的一个分数。这里看它能不能给第二天开盘后的收益排序：每天算一次 Rank
            IC，再看五组收益、换手、衰减和扣成本后的 Top 组。
          </p>
          {meta && (
            <p className="fineprint">
              {meta.note}{' '}
              {meta.historic ? (
                ''
              ) : (
                <>留出期{meta.end ? `为 ${meta.cutoff} 至 ${meta.end} 之前` : `从 ${meta.cutoff} 开始`}，固定不变。</>
              )}
            </p>
          )}
          {o?.data && (
            <p className="fineprint">
              最近一次计算：{o.data.first} 至 {o.data.last} · {o.data.sessions} 个交易日 · {o.data.symbols} 只曾经合格 ·
              每天中位 {o.data.names_median} 只
            </p>
          )}
          {o && (
            <div className="fl-ledger">
              <span>
                已试 <b>{o.tried}</b> 个
              </span>
              <span>
                当前显著门槛 <b>t ≥ {num(o.bar)}</b>
              </span>
              {!meta?.historic && (
                <span>
                  留出期已打开 <b>{o.opened}</b> 次
                </span>
              )}
              <span>
                成本 <b>单边 {o.cost_bps} bps</b>
              </span>
            </div>
          )}
          {running && (
            <div className="scan-job">
              <span>
                <LoaderCircle size={14} className="spin" /> {job.kind === 'library' ? '因子库' : job.name} ·{' '}
                {job.current ?? '准备'} · {job.done}/{job.total}
              </span>
              <progress max={job.total} value={job.done} aria-label="因子任务进度" />
            </div>
          )}
          {job?.state === 'error' && (
            <div className="notice error" role="alert">
              {job.error}
            </div>
          )}
          {(error || data.error) && (
            <div className="notice error" role="alert">
              {error || data.error}
            </div>
          )}
        </div>
      </section>

      <section className="panel">
        <div className="panel-title">
          <h2>因子库</h2>
          <button
            className="button primary"
            disabled={busy || running}
            onClick={() => start('/factors/library', {universe})}
          >
            <Play size={15} />
            {running && job.kind === 'library' ? '运行中' : '运行因子库'}
          </button>
        </div>
        <div className="table-wrap">
          <table className="fl-table">
            <thead>
              <tr>
                <th>因子</th>
                <th>IC 均值</th>
                <th>t</th>
                <th>ICIR</th>
                <th>五组单调</th>
                <th>Top 组 / 等权 年化</th>
                <th>换手</th>
                <th>开发期结论</th>
              </tr>
            </thead>
            <tbody>
              {(o?.library ?? []).map((x: Payload) => {
                const t = x.trial;
                return (
                  <tr
                    key={x.id}
                    className={(t ? 'clickable ' : '') + (t && selected === t.id ? 'selected-row' : '')}
                    onClick={() => t && pick(t.id)}
                  >
                    <td>
                      <b>{x.name}</b>
                      <small title={x.note}>
                        {x.id} · {x.expr}
                      </small>
                    </td>
                    {t ? (
                      <>
                        <td className={tone(t.ic_mean)}>{signed(t.ic_mean)}</td>
                        <td>{num(t.t)}</td>
                        <td>{num(t.icir, 3)}</td>
                        <td>{num(t.monotonic)}</td>
                        <td>
                          <span className={tone((t.top_annual ?? 0) - (t.ew_annual ?? 0))}>{pct(t.top_annual)}</span>
                          <small>等权 {pct(t.ew_annual)}</small>
                        </td>
                        <td>{t.turnover == null ? '—' : num(t.turnover * 100, 0) + '%'}</td>
                        <td>
                          <Verdict state={t.state} holdout={t.holdout_state} states={states} failed={t.failed} />
                        </td>
                      </>
                    ) : (
                      <td colSpan={7} className="subtle">
                        还没运行
                      </td>
                    )}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <div className="panel-foot">
          因子库固定按 {o?.default_horizon ?? 5} 日判定。Top 组跑赢等权不等于通过：还要 t
          过门槛、五组单调、成本加倍后仍领先。运行一次美股全市场约 3 分钟、美股长历史约 9
          分钟；结果存在本地，数据更新后重跑不算新的尝试。点一行，详情在下方展开。
        </div>
      </section>

      <section className="panel">
        <div className="panel-title">
          <h2>自定义因子</h2>
        </div>
        <div className="evaluation-body fl-form">
          <label>
            表达式
            <textarea
              aria-label="因子表达式"
              rows={2}
              spellCheck={false}
              value={expr}
              maxLength={300}
              onChange={e => setExpr(e.target.value)}
            />
          </label>
          <label>
            为什么应该有效（看结果前写，之后不能改）
            <textarea
              aria-label="因子理由"
              rows={2}
              value={why}
              maxLength={400}
              placeholder="谁在持续付这笔钱？为什么停不下来？"
              onChange={e => setWhy(e.target.value)}
            />
          </label>
          <div className="fl-form-row">
            <label>
              名称
              <input
                aria-label="因子名称"
                value={name}
                maxLength={40}
                placeholder="可留空"
                onChange={e => setName(e.target.value)}
              />
            </label>
            <label>
              判定周期
              <select aria-label="判定周期" value={horizon} onChange={e => setHorizon(Number(e.target.value))}>
                {(o?.horizons ?? [1, 5, 10, 20]).map((h: number) => (
                  <option key={h} value={h}>
                    {h} 日
                  </option>
                ))}
              </select>
            </label>
            <button
              className="button primary"
              disabled={busy || running || !expr.trim()}
              onClick={() => start('/factors/evaluate', {universe, expr, name, horizon, why})}
            >
              <Play size={15} />
              {running && job.kind === 'evaluate' ? '检验中' : '检验'}
            </button>
          </div>
          <p className="fineprint">判定周期要在看结果之前定好；同一个表达式换周期算一次新的尝试。记录不能删除。</p>
          {o?.grammar && (
            <details className="fl-help">
              <summary>可用的变量和函数</summary>
              <div>
                <b>变量</b>
                <ul>
                  {o.grammar.fields.map((f: Payload) => (
                    <li key={f.name}>
                      <code>{f.name}</code> {f.text}
                    </li>
                  ))}
                </ul>
              </div>
              <div>
                <b>函数</b>
                <ul>
                  {o.grammar.functions.map((f: Payload) => (
                    <li key={f.name}>
                      <code>{f.name}</code> {f.text}
                    </li>
                  ))}
                </ul>
              </div>
              <p className="fineprint">{o.grammar.rules}</p>
              <div className="fl-examples">
                {o.grammar.examples.map((x: string) => (
                  <button key={x} className="button ghost" onClick={() => setExpr(x)}>
                    {x}
                  </button>
                ))}
              </div>
            </details>
          )}
        </div>
        {!!o?.trials?.length && (
          <div className="table-wrap">
            <table className="fl-table">
              <thead>
                <tr>
                  <th>尝试</th>
                  <th>周期</th>
                  <th>IC 均值</th>
                  <th>t</th>
                  <th>结论</th>
                  <th>最近运行</th>
                </tr>
              </thead>
              <tbody>
                {o.trials.map((t: Payload) => (
                  <tr
                    key={t.id}
                    className={'clickable ' + (selected === t.id ? 'selected-row' : '')}
                    onClick={() => pick(t.id)}
                  >
                    <td>
                      <b>{t.name}</b>
                      {t.name !== (t.text ?? t.expr) && <small>{t.text ?? t.expr}</small>}
                    </td>
                    <td>{t.horizon} 日</td>
                    <td className={tone(t.ic_mean)}>{signed(t.ic_mean)}</td>
                    <td>{num(t.t)}</td>
                    <td>
                      <Verdict state={t.state} holdout={t.holdout_state} states={states} failed={t.failed} />
                    </td>
                    <td>{when(t.updated)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {selected && (
        <div ref={detail} className="evaluation-layout fl-detail">
          <TrialView
            key={selected}
            id={selected}
            request={request}
            useData={useData}
            states={states}
            open={open}
            running={!!running}
          />
        </div>
      )}
    </div>
  );
}

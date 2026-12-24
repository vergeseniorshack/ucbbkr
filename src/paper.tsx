// free signals: https://194-242-56-10.sslip.io/m/gh
import {useEffect, useRef, useState} from 'react';
import {createChart, LineSeries} from 'lightweight-charts';
import {LoaderCircle, Play, Plus, RefreshCw, Square, Trash2, TriangleAlert, Wallet, X} from 'lucide-react';
import type {DataHook, Payload} from './research';
import {palette, resultChartOptions} from './theme';
import {RiskExposure} from './risk-exposure';

type Request = (path: string, body?: Payload) => Promise<any>;
const money = (v?: number | null, d = 2) =>
  v == null || !Number.isFinite(v)
    ? '—'
    : (v < 0 ? '-$' : '$') + Math.abs(v).toLocaleString('en-US', {minimumFractionDigits: d, maximumFractionDigits: d});
const signedMoney = (v?: number | null) => (v == null ? '—' : (v > 0 ? '+' : '') + money(v));
const pct = (v?: number | null) => (v == null || !Number.isFinite(v) ? '—' : (v > 0 ? '+' : '') + v.toFixed(2) + '%');
const num = (v?: number | null, d = 2) =>
  v == null || !Number.isFinite(v) ? '—' : v.toLocaleString('en-US', {maximumFractionDigits: d});
const tone = (v?: number | null) => (v == null ? '' : v >= 0 ? 'green' : 'red');
const local = (t?: number | null) =>
  t
    ? new Date(t * 1000).toLocaleString('zh-CN', {
        timeZone: 'America/New_York',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        hour12: false,
      })
    : '—';
function Excursion({data}: {data?: Payload}) {
  if (!data) return <>—</>;
  const lowerBound = data.missing_sessions > 0 || data.partial_exit;
  return (
    <>
      {lowerBound ? '≥ ' : ''}
      {num(data.mae_pct, 2)}% / {lowerBound ? '≥ ' : ''}
      {num(data.mfe_pct, 2)}%{data.missing_sessions > 0 && <small>缺 {data.missing_sessions} 个交易日日线</small>}
      {data.partial_exit && <small>日内退出仅计已知价</small>}
    </>
  );
}

const reasons: Record<string, string> = {
  signal: '信号离场',
  time: '持有期满',
  gap_stop: '跳空止损',
  stop_loss: '触及止损',
  take_profit: '触及止盈',
};
const check = (v: boolean) => (v ? '✓' : '✗');
// Display-only band of the next session (backend/range_band.py): 80% ranges of the day's high and low.
const span = (r?: {hi: number[]; lo: number[]; vix?: string | null} | null) =>
  r ? (
    <span className="range-cell" title={r.vix ? '宽度按 ' + r.vix + ' 档的历史误差' : undefined}>
      <span>
        高 {num(r.hi[0])}–{num(r.hi[2])}
      </span>
      <span>
        低 {num(r.lo[0])}–{num(r.lo[2])}
      </span>
    </span>
  ) : (
    <span className="subtle">—</span>
  );
const levText = (p: Payload) => (p.leverage_mode === 'regime' ? `按环境 0.5–${p.leverage} 倍` : `${p.leverage} 倍`);
const FIELDS: [string, string, number][] = [
  ['capital', '初始资金 / USD', 100],
  ['risk_pct', '单笔风险 / %', 0.1],
  ['position_cap', '单仓上限 / %', 1],
  ['portfolio_risk_cap', '组合止损风险上限 / %', 0.1],
  ['sector_cap', '行业敞口上限 / %', 1],
  ['margin_rate', '融资年利率 / %', 0.5],
  ['fee_bps', '单边手续费 / bps', 1],
  ['slippage_bps', '单边滑点 / bps', 1],
];

function EquityChart({curve}: {curve: Payload[]}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!ref.current || curve.length < 2) return;
    const chart = createChart(ref.current, resultChartOptions());
    chart
      .addSeries(LineSeries, {color: palette.amber, lineWidth: 2, priceLineVisible: false})
      .setData(curve.map(p => ({time: p.date, value: p.equity})));
    chart
      .addSeries(LineSeries, {color: palette.steel, lineWidth: 2, lineStyle: 2, priceLineVisible: false})
      .setData(curve.filter(p => p.benchmark != null).map(p => ({time: p.date, value: p.benchmark})));
    chart.timeScale().fitContent();
    return () => chart.remove();
  }, [curve]);
  if (curve.length < 2)
    return <div className="evaluation-body fineprint">开户后第一个交易日收盘、数据稳定后开始记录净值。</div>;
  return <div ref={ref} className="evaluation-chart" />;
}

function CreateForm({
  config,
  request,
  created,
  close,
}: {
  config: Payload;
  request: Request;
  created: (id: string) => void;
  close?: () => void;
}) {
  const [form, setForm] = useState<Payload>({
    name: '',
    pool: 'stock',
    strategy: 'trend',
    leverage: 1,
    leverage_mode: 'fixed',
    ...config.defaults,
  });
  const regime = form.leverage_mode === 'regime';
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const set = (key: string, value: any) => setForm(f => ({...f, [key]: value}));
  async function submit() {
    setBusy(true);
    setError('');
    try {
      const body = {...form};
      for (const [key] of FIELDS) body[key] = Number(body[key]);
      body.leverage = Number(body.leverage);
      const acc = await request('/paper', body);
      created(acc.id);
    } catch (ex) {
      setError(ex instanceof Error ? ex.message : '开户失败');
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="panel portfolio-form">
      <div className="panel-title">
        <h2>
          <Wallet size={17} />
          新建模拟盘
        </h2>
        {close && (
          <button className="icon-button" aria-label="收起新建模拟盘" onClick={close}>
            <X size={15} />
          </button>
        )}
      </div>
      <div className="evaluation-body">
        <label>
          名称（可选）
          <input
            value={form.name}
            maxLength={40}
            placeholder="留空自动命名"
            onChange={e => set('name', e.target.value)}
          />
        </label>
        <div className="form-grid">
          <label>
            标的池
            <select value={form.pool} onChange={e => set('pool', e.target.value)}>
              {Object.entries(config.pools || {}).map(([id, name]) => (
                <option key={id} value={id}>
                  {String(name)}
                </option>
              ))}
            </select>
          </label>
          <label>
            规则
            <select value={form.strategy} onChange={e => set('strategy', e.target.value)}>
              {(config.strategies || []).map((s: Payload) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
          </label>
          <label>
            杠杆方式
            <select
              value={form.leverage_mode}
              onChange={e => {
                set('leverage_mode', e.target.value);
                if (e.target.value === 'regime' && Number(form.leverage) <= 1) set('leverage', 2);
              }}
            >
              <option value="fixed">固定倍数</option>
              <option value="regime">按市场环境</option>
            </select>
          </label>
          <label>
            {regime ? '顺风时的总敞口上限' : '杠杆（总敞口上限）'}
            <select value={form.leverage} onChange={e => set('leverage', e.target.value)}>
              {!regime && <option value={1}>1 倍 · 不借钱</option>}
              <option value={2}>2 倍</option>
              <option value={3}>3 倍</option>
            </select>
          </label>
          <label>
            同日信号分配
            <select value={form.allocation} onChange={e => set('allocation', e.target.value)}>
              {Object.entries(config.allocations || {}).map(([key, label]) => (
                <option key={key} value={key}>
                  {String(label)}
                </option>
              ))}
            </select>
          </label>
          <label>
            组合止损风险的计法
            <select value={form.risk_basis ?? 'mark'} onChange={e => set('risk_basis', e.target.value)}>
              {Object.entries(config.risk_bases || {mark: '现价到止损'}).map(([key, label]) => (
                <option key={key} value={key}>
                  {String(label)}
                </option>
              ))}
            </select>
            <small>成本价到止损：浮盈不占额度。回放没有证明它更好，见 REVIEW 第二十八节</small>
          </label>
          {FIELDS.map(([key, label, step]) => (
            <label key={key}>
              {label}
              <input
                type="number"
                step={step}
                min={config.limits?.[key]?.[0]}
                max={config.limits?.[key]?.[1]}
                value={form[key]}
                disabled={key === 'margin_rate' && !regime && Number(form.leverage) <= 1}
                onChange={e => set(key, e.target.value)}
              />
              {(key === 'portfolio_risk_cap' || key === 'sector_cap') && <small>占开盘权益，0 表示关闭</small>}
            </label>
          ))}
        </div>
        <label className="checkbox">
          <input type="checkbox" checked={!!form.forward_only} onChange={e => set('forward_only', e.target.checked)} />
          仅执行开盘前冻结的计划
        </label>
        <button className="button primary full" disabled={busy} onClick={submit}>
          {busy ? <LoaderCircle size={16} className="spin" /> : <Play size={16} />} {busy ? '正在开户…' : '开户'}
        </button>
        {error && (
          <div className="notice error" role="alert">
            {error}
          </div>
        )}
        {regime && (
          <p className="fineprint">
            按市场环境：每个收盘看 RSP（等权标普）周线与日线均线是否多头、VIX / VIX3M 是否低于
            1。三项都满足为顺风，用上面选的倍数；周线多头且 VIX 正常为中性，1 倍；其余为逆风，0.5
            倍且不借钱。只限制新开仓，已有持仓按各自止损和信号离场。2018–2026 年历史回放里，这种做法没有比固定 1
            倍更好，见 REVIEW 第十六节。
          </p>
        )}
        <p className="fineprint">
          只记录开户之后的交易日：每个收盘确认的信号，在下一个开盘按开盘价加滑点模拟成交；跳空低于止损按开盘价成交，同一根
          K 线先算止损。按零股计算。不连接券商、不下真实订单。
        </p>
      </div>
    </section>
  );
}

function AccountList({
  rows,
  removed,
  selected,
  pick,
}: {
  rows: Payload[];
  removed: Payload[];
  selected: string;
  pick: (id: string) => void;
}) {
  if (!rows.length && !removed.length) return null;
  return (
    <section className="panel">
      <div className="panel-title">
        <h2>我的模拟盘</h2>
        <small>{rows.length} 个</small>
      </div>
      <div className="paper-list">
        {rows.map(r => (
          <button
            key={r.id}
            className={r.id === selected ? 'active' : ''}
            aria-pressed={r.id === selected}
            onClick={() => pick(r.id)}
          >
            <span title={r.name}>
              <b>
                {r.role && <em className={'role-tag ' + r.role}>{r.role === 'candidate' ? '候选' : '基线'}</em>}
                {r.custom_name ?? r.strategy_name}
              </b>
              <small>
                {r.comparison_label ?? (r.custom_name ? r.strategy_name + ' · ' : '') + r.pool_label} ·{' '}
                {levText(r.params)}
                {r.params.risk_basis === 'cost' ? ' · 成本价计风险' : ''}
              </small>
              <small>
                {r.status === 'active' ? '运行中' : '已停止'} · 开户 {r.anchor}
              </small>
            </span>
            <span className={tone(r.summary.return_pct)}>
              {money(r.summary.equity)}
              <small>{pct(r.summary.return_pct)}</small>
            </span>
          </button>
        ))}
      </div>
      {removed.length > 0 && (
        <details className="panel-foot">
          <summary>已删除 {removed.length} 个（结果保留，避免只剩赚钱的）</summary>
          {removed.map((r, i) => (
            <div key={i}>
              {r.name} · {r.anchor} 至 {r.through} · {pct(r.return_pct)}（SPY {pct(r.benchmark_return_pct)}）
            </div>
          ))}
        </details>
      )}
    </section>
  );
}

function SignalComparison({comparisons}: {comparisons: Payload[]}) {
  const [choice, setChoice] = useState('');
  const active = comparisons.filter(c => c.disagreement);
  const comparison = active.find(c => c.id === choice) ?? active[0];
  if (!comparison) return null;
  const d = comparison.disagreement;
  const filter = comparison.id === 'stock-aligned';
  return (
    <section className="signal-check" aria-label="策略分歧与过滤效果">
      <header>
        <strong>策略分歧与过滤效果</strong>
        <select value={comparison.id} onChange={e => setChoice(e.target.value)} aria-label="选择对照实验">
          {active.map(c => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </select>
      </header>
      <div className="feed-counts">
        <div>
          <span>信号分歧日</span>
          <b>{d.signal_days ? d.different_days + ' / ' + d.signal_days : '—'}</b>
          <small>可核验成交 {d.verified_days} 日</small>
        </div>
        <div>
          <span>共同信号</span>
          <b>{d.signal_days ? d.shared : '—'}</b>
          <small>同日、同标的</small>
        </div>
        <div>
          <span>仅候选 / 仅基线</span>
          <b>{d.signal_days ? d.candidate.signals + ' / ' + d.baseline.signals : '—'}</b>
          <small>仓位分配前的信号</small>
        </div>
        <div>
          <span>单侧实际买入</span>
          <b>{d.verified_days ? d.different_buys : '—'}</b>
          <small>含仓位限制等影响</small>
        </div>
      </div>
      {!d.signal_days ? (
        <p>尚无双方同时记录原始信号的完整交易日。旧账本只能核对成交，无法判断信号是否被过滤。</p>
      ) : (
        <>
          {filter ? (
            <p>
              基线独有信号中，实际买入 {d.baseline.filled} 笔，已核验平仓 {d.baseline.closed} 笔。
              {d.baseline.closed > 0 ? (
                <>
                  <br />
                  过滤掉的亏损 <b className="green">{money(d.baseline.losses)}</b> · 错过的盈利{' '}
                  <b className="red">{money(d.baseline.gains)}</b> · 过滤净影响{' '}
                  <b className={tone(-d.baseline.net)}>{signedMoney(-d.baseline.net)}</b>
                </>
              ) : (
                '暂时无法计算过滤净影响。'
              )}
            </p>
          ) : (
            <p>
              两套独立规则的独有信号中，已平仓净盈亏 · 候选 {d.candidate.closed ? signedMoney(d.candidate.net) : '—'}（
              {d.candidate.closed} 笔） · 基线 {d.baseline.closed ? signedMoney(d.baseline.net) : '—'}（
              {d.baseline.closed} 笔）
            </p>
          )}
          <small>
            仅统计持有期全程核验的实际平仓，已扣手续费和滑点。未模拟资金再分配，不能据此推断组合收益或胜率。
          </small>
        </>
      )}
      {!!d.rows.length && (
        <details key={comparison.id} className="pool-members">
          <summary>逐笔查看信号和成交差异 · {d.rows.length} 项</summary>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>开盘日</th>
                  <th>标的</th>
                  <th>单侧</th>
                  <th>差异来源</th>
                  <th>成交状态</th>
                  <th>净盈亏</th>
                </tr>
              </thead>
              <tbody>
                {d.rows.map((r: Payload) => (
                  <tr key={r.date + r.symbol}>
                    <td>{r.date}</td>
                    <td>{r.symbol}</td>
                    <td>{r.role === 'candidate' ? '候选' : '基线'}</td>
                    <td>{r.signal ? '独有信号' : r.known ? '成交差异' : '旧账本仅对比成交'}</td>
                    <td>{!r.bought ? '未买入' : r.exit ? r.exit + ' 平仓' : '持仓中'}</td>
                    <td className={tone(r.pnl)}>{signedMoney(r.pnl)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}
    </section>
  );
}

function ForwardComparisons({
  data,
  request,
  pick,
  refresh,
}: {
  data: Payload;
  request: Request;
  pick: (id: string) => void;
  refresh: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const comparisons: Payload[] = data.comparisons ?? [];
  if (!comparisons.length) return null;
  const canStart = comparisons.some(c => !Object.keys(c.members).length);
  const strategy = (id: string) => data.strategies?.find((s: Payload) => s.id === id)?.name ?? id;
  async function start() {
    setBusy(true);
    setError('');
    try {
      await request('/paper/comparisons', {});
      refresh();
    } catch (ex) {
      setError(ex instanceof Error ? ex.message : '未能启动前向对照');
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="panel paper-comparisons">
      <div className="panel-title">
        <h2>前向对照</h2>
        {canStart && (
          <button className="button ghost" disabled={busy} onClick={start}>
            {busy ? '正在启动…' : '启动前向对照'}
          </button>
        )}
      </div>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th scope="col">实验</th>
              <th scope="col">候选</th>
              <th scope="col">基线</th>
              <th scope="col">共同样本</th>
            </tr>
          </thead>
          <tbody>
            {comparisons.map(c => {
              const member = (role: 'candidate' | 'baseline') => {
                const m = c.members[role];
                return m ? (
                  <>
                    <button className="text-button" onClick={() => pick(m.id)}>
                      {strategy(m.strategy)}
                    </button>
                    {m.metrics && (
                      <small>
                        净收益 {pct(m.metrics.return_pct)} · 回撤 {num(m.metrics.max_drawdown_pct)}% · {m.closed} 笔平仓
                        {m.entry_signals != null && ` · ${m.entry_signals} 个确认入场信号`}
                      </small>
                    )}
                    {m.status !== 'active' && <small>已停止</small>}
                  </>
                ) : (
                  <span className="subtle">{strategy(c[role])}</span>
                );
              };
              const count = Object.keys(c.members).length;
              const a = c.members.candidate,
                b = c.members.baseline;
              const same =
                count === 2 &&
                a?.metrics &&
                b?.metrics &&
                a.metrics.return_pct === b.metrics.return_pct &&
                a.metrics.max_drawdown_pct === b.metrics.max_drawdown_pct &&
                a.closed === b.closed;
              return (
                <tr key={c.id}>
                  <td>
                    <b>{c.name}</b>
                  </td>
                  <td>
                    <span className="paper-compare-label" aria-hidden="true">
                      候选
                    </span>
                    {member('candidate')}
                  </td>
                  <td>
                    <span className="paper-compare-label" aria-hidden="true">
                      基线
                    </span>
                    {member('baseline')}
                  </td>
                  <td>
                    {count === 0
                      ? '尚未启动'
                      : count < 2
                        ? '对照账户缺失'
                        : c.matched_days
                          ? `${c.matched_days} 个配对冻结日`
                          : c.next_ready
                            ? '等待首日收盘记账'
                            : '等待双方冻结计划'}
                    {count === 2 && (
                      <small>
                        完整核验 {c.verified_days ?? 0} / 10 日 · 持仓行情齐全 {c.holdings_days ?? 0} 日 ·
                        模拟成交可核验 {c.execution_days ?? 0} 日
                      </small>
                    )}
                    {c.unaudited_days > 0 && <small>旧账本未记录核验字段 {c.unaudited_days} 日</small>}
                    {c.next_ready && <small>{c.next_ready} 开盘 · 双方已冻结</small>}
                    {same && <small className="amber">两侧到目前为止结果完全相同，还看不出差别</small>}
                    {count === 2 && c.through && (
                      <small>
                        共同记账至 {c.through}
                        {c.skipped_days ? ` · 跳过规则买卖 ${c.skipped_days} 天` : ''}
                      </small>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {error && (
        <div className="notice error" role="alert">
          {error}
        </div>
      )}
      <SignalComparison comparisons={comparisons} />
      <div className="panel-foot">
        每侧 $10,000 · 固定 1 倍 · 单笔 0.5% · 组合止损风险 2% · 单行业
        25%。任一侧没在开盘前冻结计划，当天两侧跳过规则买卖；任一侧收盘时缺行情的标的，两侧当天都不按规则交易。已有持仓的止损、止盈和持有期限照常执行。
      </div>
    </section>
  );
}

function OrderPreview({feed, opened}: {feed: Payload; opened: boolean}) {
  const d = feed.data;
  if (!d)
    return feed.error ? (
      <section className="panel">
        <div className="evaluation-body fineprint">订单预演读取失败：{feed.error}</div>
      </section>
    ) : null;
  if (!d.session) return null;
  return (
    <section className="panel">
      <div className="panel-title">
        <h2>订单预演</h2>
        <small>
          {d.session} {opened ? '已开盘' : '开盘'} · 按 {d.asof} 收盘估算 · 不记录、不发送
        </small>
      </div>
      {opened && (
        <div className="evaluation-body fineprint amber">
          这一开盘已经过去：预演只用来核对，真实下单已经赶不上开盘价。
        </div>
      )}
      {d.rows.length ? (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>标的</th>
                <th>方向</th>
                <th>估算数量</th>
                <th>参考价</th>
                <th>止损</th>
                <th>止损时亏损</th>
                <th>股数由</th>
                <th>下单前风控</th>
              </tr>
            </thead>
            <tbody>
              {d.rows.map((r: Payload) => (
                <tr key={r.client_id}>
                  <td>
                    <b>{r.symbol}</b>
                    {r.group && <small>{r.group}</small>}
                  </td>
                  <td className={r.side === 'buy' ? 'green' : 'red'}>
                    {r.side === 'buy' ? '买入' : '卖出'}
                    {r.note && <small>{r.note}</small>}
                  </td>
                  <td>
                    {num(r.qty, 4)}
                    <small>整股 {Math.floor(r.qty + 1e-9)}</small>
                  </td>
                  <td>{money(r.ref_price)}</td>
                  <td>{r.stop == null ? '—' : money(r.stop)}</td>
                  <td>{r.max_loss == null ? '—' : money(r.max_loss)}</td>
                  <td>{r.limit_label ?? '—'}</td>
                  <td>
                    {r.verdict === 'PASS' ? (
                      <span className="green">通过</span>
                    ) : (
                      <span className="red">拦截：{r.blocks.map((b: Payload) => b.label).join('、')}</span>
                    )}
                    {[...r.blocks, ...r.warnings].map((b: Payload, i: number) =>
                      b.detail ? (
                        <small key={i} className={r.verdict === 'PASS' ? 'amber' : ''}>
                          {r.verdict === 'PASS' ? b.label + '：' : ''}
                          {b.detail}
                        </small>
                      ) : null,
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="evaluation-body fineprint">这一轮没有要下的单。</div>
      )}
      {d.skipped.length > 0 && (
        <div className="evaluation-body fineprint">
          没下单：{d.skipped.map((x: Payload) => `${x.symbol} ${x.why}`).join('；')}
        </div>
      )}
      <div className="panel-foot">
        {d.note}{' '}
        买入逐项检查单笔风险、单仓、总敞口、现金、组合止损风险、行业、重复和标的池；卖出只查格式和是否超过持仓，限额不拦平仓。将来接券商也走这一道：确认要逐单回复、未知结果不重发、开盘前先对账；目前只接受沙盒券商，实盘没有开放。
      </div>
    </section>
  );
}

function Constraints({reasons}: {reasons?: Payload}) {
  if (!reasons) return null;
  const chips = (rows: Payload[]) =>
    rows.map(r => (
      <span key={r.code} className="constraint-chip">
        {r.label} <b>{r.count}</b>
      </span>
    ));
  const bought = reasons.limits.reduce((n: number, r: Payload) => n + r.count, 0),
    skipped = reasons.skips.reduce((n: number, r: Payload) => n + r.count, 0);
  return (
    <section className="panel">
      <div className="panel-title">
        <h2>仓位约束</h2>
        <small>{reasons.days ? `最近 ${reasons.days} 个交易日 · 自 ${reasons.since}` : '还没有交易日'}</small>
      </div>
      <div className="evaluation-body constraint-rows">
        <div>
          <span>开仓 {bought} 笔，股数由谁决定</span>
          <div>{bought ? chips(reasons.limits) : <small>还没有带记录的开仓</small>}</div>
        </div>
        <div>
          <span>计划了但没买 {skipped} 次</span>
          <div>{skipped ? chips(reasons.skips) : <small>没有</small>}</div>
        </div>
      </div>
      <div className="panel-foot">
        原因码从 2026-12-02
        起记录，更早的开仓和跳过不计入。「单笔风险」表示按设定的单笔风险买满；其余表示被那个上限卡住，买得比风险预算少。
      </div>
    </section>
  );
}

function Account({
  id,
  useData,
  request,
  removed,
}: {
  id: string;
  useData: DataHook;
  request: Request;
  removed: () => void;
}) {
  const feed = useData('/paper/' + id, 10000);
  const orders = useData(`/paper/${id}/orders`, 30000);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const acc = feed.data;
  async function act(action: string) {
    if (action === 'delete' && !window.confirm('删除这个模拟盘的持仓和成交记录？删除后无法恢复，只保留一行最终收益。'))
      return;
    if (action === 'stop' && !window.confirm('停止后不再处理新的交易日，也不能重新开启。确定停止？')) return;
    setBusy(action);
    setError('');
    try {
      await request(`/paper/${id}/${action}`, {});
      if (action === 'delete') removed();
      else feed.refresh();
    } catch (ex) {
      setError(ex instanceof Error ? ex.message : '操作失败');
    } finally {
      setBusy('');
    }
  }
  if (!acc)
    return (
      <section className="panel">
        <div className="evaluation-body">{feed.error || '正在读取模拟盘…'}</div>
      </section>
    );
  const s = acc.summary,
    p = acc.params,
    pending = acc.pending;
  const slip = p.slippage_bps / 1e4,
    fee = p.fee_bps / 1e4;
  const positions = Object.values(acc.positions || {}) as Payload[];
  const cap = pending?.leverage ?? acc.equity?.at(-1)?.leverage ?? p.leverage;
  const env = pending?.env;
  // The order preview sizes the same plan against today's limits; show its verdict on the plan row so the two never disagree.
  const preview = orders.data && pending && orders.data.asof === pending.asof ? orders.data : null;
  const held = (symbol: string) => {
    if (!preview) return null;
    const skip = preview.skipped?.find((x: Payload) => x.symbol === symbol);
    if (skip) return skip.why as string;
    const row = preview.rows?.find((x: Payload) => x.symbol === symbol && x.side === 'buy' && x.verdict !== 'PASS');
    return row ? '下单前风控拦截：' + row.blocks.map((b: Payload) => b.label).join('、') : null;
  };
  const planBlocked = !!(
    p.forward_only &&
    pending &&
    (!acc.next_open || !pending.created || pending.created >= acc.next_open.at)
  );
  // Between that open and the close the plan is already being filled at the open price; it is settled ~45 min after the close.
  const opened = !!(pending && acc.next_open && Date.now() / 1000 >= acc.next_open.at);
  const excess = s.benchmark_return_pct == null ? null : s.return_pct - s.benchmark_return_pct;
  const equalRisk = p.allocation === 'equal_risk';
  const sectorScale = Math.max(p.sector_cap || 0, ...(s.sectors ?? []).map((row: Payload) => row.pct ?? 0), 1);
  const metrics: [string, string, string, string][] = [
    ['账户权益', money(s.equity), `初始 ${money(p.capital, 0)} · ${pct(s.return_pct)}`, tone(s.return_pct)],
    [
      '相对 SPY',
      excess == null ? '—' : `${excess > 0 ? '+' : ''}${excess.toFixed(2)} pp`,
      s.benchmark_return_pct == null ? 'SPY 数据未到' : `SPY 同期 ${pct(s.benchmark_return_pct)} · 买入持有，不计成本`,
      tone(excess),
    ],
    ['最大回撤', s.max_drawdown_pct == null ? '—' : s.max_drawdown_pct.toFixed(2) + '%', '按每日收盘估值', ''],
    [
      '最长水下',
      s.underwater_days == null ? '—' : `${s.underwater_days} 天`,
      `高点跌下到重新创新高${s.underwater_open ? ' · 目前尚未收复' : ''}`,
      s.underwater_open ? 'amber' : '',
    ],
    [
      '最差 1% 日',
      s.worst_day_pct == null ? '—' : s.worst_day_pct.toFixed(2) + '%',
      s.return_days ? `最差 ${s.worst_days} 天的平均日收益 · 共 ${s.return_days} 天` : '还没有交易日',
      '',
    ],
    [
      '单笔最大亏损',
      s.max_trade_loss_pct == null ? '—' : s.max_trade_loss_pct.toFixed(2) + '%',
      s.max_trade_loss_pct == null ? '还没有平仓' : '占入场前一日收盘的账户权益',
      '',
    ],
    [
      '已平仓',
      String(s.closed),
      s.closed
        ? `胜率 ${num(s.win_rate, 1)}% · 平均 ${s.avg_r == null ? '—' : (s.avg_r > 0 ? '+' : '') + s.avg_r.toFixed(2)} R`
        : '还没有平仓',
      '',
    ],
    [
      '持仓',
      String(s.positions),
      `总敞口 ${s.exposure_pct == null ? '—' : num(s.exposure_pct, 0) + '%'} · 上限 ${num(cap * 100, 0)}%`,
      '',
    ],
    [
      '组合止损风险',
      money(s.stop_risk),
      `${num(s.stop_risk_pct)}% · ${p.portfolio_risk_cap > 0 ? `新开仓上限 ${p.portfolio_risk_cap}%` : '无组合上限'}`,
      p.portfolio_risk_cap > 0 && s.stop_risk_pct > p.portfolio_risk_cap ? 'amber' : '',
    ],
    ['现金', money(s.cash), s.cash < 0 ? '负数为借入资金' : '未借入', s.cash < 0 ? 'amber' : ''],
    ['已实现 / 浮动', signedMoney(s.realized), `浮动 ${signedMoney(s.open_pnl)}`, tone(s.realized)],
    ['成本', money(s.fees + s.interest), `手续费 ${money(s.fees)} · 利息 ${money(s.interest)}`, ''],
  ];
  return (
    <div className="evaluation-layout">
      <section className="panel">
        <div className="panel-title">
          <h2>{acc.name}</h2>
          <span className={'pill ' + (acc.updating ? 'amber' : acc.status === 'active' ? 'lime' : 'muted')}>
            {acc.updating ? '更新中' : acc.status === 'active' ? '运行中' : '已停止'}
          </span>
        </div>
        <div className="evaluation-body paper-head">
          <div className="paper-meta">
            <span>
              规则 <b>{acc.strategy_name}</b>
            </span>
            <span>
              标的池 <b>{acc.pool_label}</b>
            </span>
            <span>
              杠杆 <b>{levText(p)}</b>
            </span>
            <span>
              单笔风险 <b>{p.risk_pct}%</b>
            </span>
            <span>
              分配 <b>{equalRisk ? '同日等风险' : '机会分顺序'}</b>
            </span>
            {p.portfolio_risk_cap > 0 && (
              <span>
                组合风险{' '}
                <b>
                  {p.portfolio_risk_cap}% · {p.risk_basis === 'cost' ? '成本价到止损' : '现价到止损'}
                </b>
              </span>
            )}
            {p.forward_only && (
              <span>
                <b>前向冻结</b>
              </span>
            )}
            <span>
              开户基准日 <b>{acc.anchor}</b>
            </span>
            <span>
              已处理到 <b>{acc.last_processed}</b>
            </span>
            <span>
              上次更新 <b>{local(acc.updated)}</b>
            </span>
          </div>
          {acc.settlement && (
            <small className="amber" role="status">
              {acc.settlement.day} 待结算 · 缺 {acc.settlement.missing.join('、')} · 已尝试 {acc.settlement.attempts}{' '}
              次，净值截至 {acc.last_processed}
            </small>
          )}
          {!!acc.log[0]?.audit?.missing_holdings?.length && (
            <p className="amber" role="status">
              {acc.log[0].date} 净值含沿用的收盘价 · 止损未核验 {acc.log[0].audit.missing_holdings.join('、')}
            </p>
          )}
          <div className="paper-actions">
            <button
              className="button ghost"
              disabled={!!busy || acc.updating || acc.status !== 'active'}
              onClick={() => act('refresh')}
            >
              {busy === 'refresh' || acc.updating ? (
                <LoaderCircle size={15} className="spin" />
              ) : (
                <RefreshCw size={15} />
              )}{' '}
              立即更新
            </button>
            <button className="button ghost" disabled={!!busy || acc.status !== 'active'} onClick={() => act('stop')}>
              <Square size={14} /> 停止
            </button>
            <button className="button ghost" disabled={!!busy} onClick={() => act('delete')}>
              <Trash2 size={14} /> 删除
            </button>
          </div>
        </div>
        {(acc.message || acc.behind > 0 || error) && (
          <div className="evaluation-body paper-notices">
            {error && (
              <div className="notice error" role="alert">
                {error}
              </div>
            )}
            {acc.message && (
              <div className="notice">
                <TriangleAlert size={16} />
                <span>{acc.message}</span>
              </div>
            )}
            {acc.behind > 0 && acc.status === 'active' && (
              <div className="notice">
                <TriangleAlert size={16} />
                <span>
                  还有 {acc.behind} 个已收盘的交易日没处理。每天收盘约 45
                  分钟后、服务开着时会自动处理；也可以点「立即更新」补上（补处理同样只用当时已收盘的数据）。
                </span>
              </div>
            )}
          </div>
        )}
      </section>

      <div className="metrics-row paper-metrics">
        {metrics.map(([name, value, hint, cls]) => (
          <div className="panel mini-metric" key={name}>
            <span>{name}</span>
            <b className={cls}>{value}</b>
            <small>{hint}</small>
          </div>
        ))}
      </div>

      <Constraints reasons={s.reasons} />

      {s.sectors?.length > 0 && (
        <section className="panel">
          <div className="panel-title">
            <h2>行业敞口</h2>
            <small>{p.sector_cap > 0 ? `新开仓上限 ${p.sector_cap}%` : '无行业上限'}</small>
          </div>
          <div className="evaluation-body paper-sector-bars">
            {s.sectors.map((row: Payload) => (
              <div key={row.group} className={p.sector_cap > 0 && row.pct > p.sector_cap ? 'amber' : ''}>
                <span>{row.group}</span>
                <progress
                  value={row.pct ?? 0}
                  max={sectorScale}
                  aria-label={`${row.group}占权益`}
                  title={money(row.value)}
                />
                <b>{row.pct == null ? '—' : `${num(row.pct, 1)}%`}</b>
              </div>
            ))}
          </div>
        </section>
      )}

      <section className="panel">
        <div className="panel-title">
          <h2>净值</h2>
          <small>{s.sessions} 个交易日</small>
        </div>
        <div className="evaluation-body chart-legend">
          <span style={{color: palette.amber}}>模拟盘权益</span>
          <span style={{color: palette.steel}}>SPY 买入持有（自开户基准日收盘）</span>
        </div>
        <EquityChart curve={acc.equity || []} />
      </section>

      <section className="panel">
        <div className="panel-title">
          <h2>{opened ? '今日开盘计划' : '下一开盘计划'}</h2>
          <small>
            {pending
              ? `${pending.asof} 收盘 · ${acc.next_open?.date ?? ''} ${opened ? '已开盘' : '开盘'}${planBlocked ? ' · 跳过规则买卖' : ''}`
              : '等待收盘数据'}
          </small>
        </div>
        {pending ? (
          <>
            {opened && (
              <div className="evaluation-body fineprint">
                今天已经开盘：模拟盘按今天的开盘价成交，收盘后约 45 分钟记账。下面是开盘前冻结的计划。
              </div>
            )}
            {planBlocked && (
              <div className="evaluation-body fineprint">
                本组计划没在开盘前冻结，这一天跳过规则买卖。已有持仓的止损、止盈和持有期限继续检查。
              </div>
            )}
            {p.leverage_mode === 'regime' && (
              <div className="evaluation-body paper-env">
                {env && env.state !== 'unknown' ? (
                  <>
                    <span
                      className={
                        'pill ' + (env.state === 'tailwind' ? 'lime' : env.state === 'neutral' ? 'amber' : 'red')
                      }
                    >
                      {env.label}
                    </span>
                    <span>
                      RSP 周线多头 <b>{check(env.weekly)}</b>
                    </span>
                    <span>
                      日线多头 <b>{check(env.daily)}</b>
                    </span>
                    <span>
                      VIX / VIX3M <b>{env.ratio.toFixed(4)}</b> {check(env.ratio < 1)}
                    </span>
                    <span>
                      新开仓总敞口上限 <b>{num(cap, 1)} 倍</b>
                    </span>
                  </>
                ) : (
                  <span>
                    {env?.label || '环境数据缺失'}：按 {num(cap, 1)} 倍处理，不额外借钱
                  </span>
                )}
              </div>
            )}
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>标的</th>
                    <th>操作</th>
                    <th>机会分</th>
                    <th>参考止损距离</th>
                    <th title="收盘后按最近收盘价起算的当日最高 / 最低价 80% 区间，10 次里约 8 次落在里面；只作参考，不改变成交方式">
                      下一交易日区间 · 80%
                    </th>
                    <th>说明</th>
                  </tr>
                </thead>
                <tbody>
                  {pending.exits.map((x: Payload) => (
                    <tr key={'x' + x.symbol}>
                      <td>
                        <b>{x.symbol}</b>
                        {x.confirmed_at && (
                          <small title={x.bar_version}>
                            首次确认 {local(x.confirmed_at)} ET · {x.source}
                          </small>
                        )}
                      </td>
                      <td className="red">卖出</td>
                      <td>—</td>
                      <td>—</td>
                      <td>{span(x.range)}</td>
                      <td>{x.reason === 'time' ? '持有期满（40 个交易日）' : '收盘触发离场信号'}，开盘卖出</td>
                    </tr>
                  ))}
                  {pending.entries.map((x: Payload, i: number) => {
                    const why = held(x.symbol);
                    return (
                      <tr key={'e' + x.symbol} className={why ? 'dim-row' : ''}>
                        <td>
                          <b>{x.symbol}</b>
                          <small>{x.group}</small>
                          {x.confirmed_at && (
                            <small title={x.bar_version}>
                              首次确认 {local(x.confirmed_at)} ET · {x.source}
                            </small>
                          )}
                        </td>
                        <td className={why ? 'amber' : 'green'}>{why ? '信号买入 · 预演不买' : '买入'}</td>
                        <td>{x.score}</td>
                        <td>
                          {x.close ? num((100 * Math.max(x.atr * 2.2, x.close * 0.015)) / x.close, 1) + '%' : '—'}
                        </td>
                        <td>{span(x.range)}</td>
                        <td>
                          {why ? (
                            <>订单预演：{why}。开盘时额度若有变化，仍以实际记账为准</>
                          ) : (
                            <>
                              {i === 0 ? (equalRisk ? '开盘按同日等风险分配；' : '按机会分先后成交；') : ''}
                              受可用资金与风险额度约束
                            </>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                  {!pending.exits.length && !pending.entries.length && (
                    <tr>
                      <td colSpan={6}>这个收盘没有新的买入或卖出信号。止损仍按持仓表里的价位检查。</td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
            {pending.missing?.length > 0 && (
              <div className="panel-foot">缺少行情、未参与这一轮：{pending.missing.join('、')}</div>
            )}
          </>
        ) : (
          <div className="evaluation-body fineprint">开户基准日收盘数据稳定后（收盘后约 45 分钟）生成第一批计划。</div>
        )}
      </section>

      <OrderPreview feed={orders} opened={opened} />

      <RiskExposure data={acc.risk_exposure} />

      <section className="panel">
        <div className="panel-title">
          <h2>持仓</h2>
          <small>{positions.length} 个 · 估值用最近收盘</small>
        </div>
        {positions.length ? (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>标的</th>
                  <th>买入日</th>
                  <th>已持有</th>
                  <th>数量</th>
                  <th>成本价</th>
                  <th>最近收盘</th>
                  <th>止损</th>
                  <th>止盈</th>
                  <th>浮动盈亏</th>
                  <th>占权益</th>
                  <th>MAE / MFE</th>
                </tr>
              </thead>
              <tbody>
                {positions.map(x => {
                  const value = x.qty * x.last_close * (1 - slip) * (1 - fee),
                    pnl = value - x.cost;
                  return (
                    <tr key={x.symbol}>
                      <td>
                        <b>{x.symbol}</b>
                        <small>{x.group}</small>
                      </td>
                      <td>{x.entry_date}</td>
                      <td>{x.held} 日</td>
                      <td>{num(x.qty, 4)}</td>
                      <td>{money(x.entry)}</td>
                      <td>{money(x.last_close)}</td>
                      <td>{money(x.stop)}</td>
                      <td>{x.target == null ? '不设' : money(x.target)}</td>
                      <td className={tone(pnl)}>
                        {signedMoney(pnl)}
                        <small>
                          {x.risk > 0 ? (pnl / x.risk > 0 ? '+' : '') + (pnl / x.risk).toFixed(2) + ' R' : ''}
                        </small>
                      </td>
                      <td>{s.equity > 0 ? num((100 * value) / s.equity, 1) + '%' : '—'}</td>
                      <td>
                        <Excursion data={x.excursion} />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="evaluation-body fineprint">空仓。</div>
        )}
      </section>

      <section className="panel">
        <div className="panel-title">
          <h2>成交记录</h2>
          <small>最近 30 笔 · 共 {acc.trades.length} 笔</small>
        </div>
        {acc.trades.length ? (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>日期</th>
                  <th>标的</th>
                  <th>操作</th>
                  <th>成交价</th>
                  <th>数量</th>
                  <th>净盈亏</th>
                  <th>R</th>
                  <th>MAE / MFE</th>
                </tr>
              </thead>
              <tbody>
                {[...acc.trades]
                  .slice(-30)
                  .reverse()
                  .map((t: Payload, i: number) => (
                    <tr key={i}>
                      <td>{t.date}</td>
                      <td>
                        <b>{t.symbol}</b>
                        <small>{t.group}</small>
                        {t.macd_bottom && (
                          <small>
                            {t.macd_bottom['3'] ? '三重底背离' : t.macd_bottom['2'] ? '普通底背离' : '无底背离'} ·
                            入场分 {t.score}
                          </small>
                        )}
                      </td>
                      <td className={t.side === 'buy' ? 'green' : ''}>
                        {t.side === 'buy' ? '开盘买入' : reasons[t.reason] || t.reason}
                        {t.side === 'buy' && t.limit && (
                          <small title="这笔的股数被哪个上限卡住">{acc.limit_labels?.[t.limit] ?? t.limit}定股数</small>
                        )}
                      </td>
                      <td>{money(t.price)}</td>
                      <td>{num(t.qty, 4)}</td>
                      <td className={tone(t.pnl)}>{t.pnl == null ? '—' : signedMoney(t.pnl)}</td>
                      <td>{t.r == null ? '—' : (t.r > 0 ? '+' : '') + t.r.toFixed(2)}</td>
                      <td>
                        <Excursion data={t.excursion} />
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="evaluation-body fineprint">还没有成交。</div>
        )}
        <div className="panel-foot">
          MAE / MFE 为相对买入成交价的最大不利 /
          有利波动。整日持仓使用日线高低价，离场日使用已知的开盘和成交价。日内触发离场或缺日线时显示已知下界。手续费单列于模拟盘盈亏。
        </div>
      </section>

      {acc.tag_results && (
        <section className="panel">
          <div className="panel-title">
            <h2>按入场底背离复盘</h2>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>标签</th>
                  <th>入场笔数 / 日期数</th>
                  <th>平仓笔数</th>
                  <th>平均净盈亏</th>
                  <th>组内最大回撤金额</th>
                </tr>
              </thead>
              <tbody>
                {acc.tag_results.map((r: Payload) => (
                  <tr key={r.group}>
                    <td>{r.group === 'none' ? '无底背离' : r.group === 'ordinary' ? '普通底背离' : '三重底背离'}</td>
                    <td>
                      {r.opened} / {r.dates}
                    </td>
                    <td>{r.closed}</td>
                    <td>{signedMoney(r.avg_pnl)}</td>
                    <td>{r.missing_marks ? '持仓缺线' : money(r.drawdown)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="panel-foot">
            使用该账户的实际模拟仓位、退出和双边成本。回撤按各组已实现与未实现盈亏逐日计算，金额受仓位和入场次数影响。只统计建仓时已有标签的交易。
          </div>
        </section>
      )}

      <section className="panel">
        <div className="panel-title">
          <h2>每日处理日志</h2>
          <small>最近 60 个交易日</small>
        </div>
        {acc.log.length ? (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>交易日</th>
                  <th>计划时点</th>
                  <th>收盘记账时间</th>
                  <th>买入</th>
                  <th>卖出</th>
                  <th>未成交 / 备注</th>
                </tr>
              </thead>
              <tbody>
                {acc.log.map((l: Payload) => (
                  <tr key={l.date}>
                    <td>
                      {l.date}
                      <small>{!l.audit ? '历史未核验' : l.audit.complete ? '完整核验' : '未完整核验'}</small>
                    </td>
                    <td title={l.plan_created_at ? local(l.plan_created_at) : undefined}>
                      {l.plan_before_open === true
                        ? '开盘前已冻结'
                        : l.plan_before_open === false
                          ? '事后补算'
                          : '未留时间记录'}
                    </td>
                    <td>{local(l.processed_at)}</td>
                    <td>{l.buys.join('、') || '—'}</td>
                    <td>{l.sells.join('、') || '—'}</td>
                    <td>
                      {[
                        ...l.skipped.map((x: Payload) => `${x.symbol} ${x.why}`),
                        ...l.notes,
                        ...(l.audit?.cash_ok === false ? ['现金对账差异'] : []),
                        ...(l.audit?.missing_plan?.length ? ['计划缺 ' + l.audit.missing_plan.join('、')] : []),
                      ].join('；') || '—'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="evaluation-body fineprint">还没有处理过交易日。</div>
        )}
        <div className="panel-foot">
          规则 {acc.strategy_name} · 中期日线 · 单笔风险 {p.risk_pct}% · 单仓上限 {p.position_cap}% · 总敞口上限{' '}
          {p.leverage_mode === 'regime' ? `按市场环境 50% / 100% / ${p.leverage * 100}%` : p.leverage * 100 + '%'}
          {p.leverage > 1 ? ` · 借入资金按年利率 ${p.margin_rate}% 按日计息` : ''} · 手续费 {p.fee_bps} bps + 滑点{' '}
          {p.slippage_bps} bps /
          边。止损风险为估计值，遇跳空时实际亏损可能更高。风险上限约束开盘新仓，收盘敞口可随价格变化。固定池取自当前成分。
        </div>
      </section>
    </div>
  );
}

export function PaperLab({useData, request}: {useData: DataHook; request: Request}) {
  const list = useData('/paper', 15000);
  const rows: Payload[] = list.data?.accounts || [];
  const [selected, setSelected] = useState<string>(() => {
    try {
      return localStorage.getItem('vector-paper') || '';
    } catch {
      return '';
    }
  });
  const pick = (id: string) => {
    setSelected(id);
    try {
      localStorage.setItem('vector-paper', id);
    } catch {
      /* private mode */
    }
  };
  const current = rows.find(r => r.id === selected)?.id || rows[0]?.id || '';
  const [creating, setCreating] = useState(false);
  const formOpen = creating || (list.data && !rows.length);
  return (
    <div className="evaluation-layout">
      {list.data && <ForwardComparisons data={list.data} request={request} pick={pick} refresh={list.refresh} />}
      <div className="portfolio-layout">
        <div className="evaluation-layout">
          {list.data && formOpen && (
            <CreateForm
              config={list.data}
              request={request}
              close={rows.length ? () => setCreating(false) : undefined}
              created={id => {
                pick(id);
                setCreating(false);
                list.refresh();
              }}
            />
          )}
          {list.data && !formOpen && (
            <button className="button ghost paper-new" onClick={() => setCreating(true)}>
              <Plus size={15} /> 新建模拟盘
            </button>
          )}
          <AccountList rows={rows} removed={list.data?.removed ?? []} selected={current} pick={pick} />
          {list.error && <div className="notice error">{list.error}</div>}
        </div>
        {current ? (
          <Account
            key={current}
            id={current}
            useData={useData}
            request={request}
            removed={() => {
              pick('');
              list.refresh();
            }}
          />
        ) : (
          <section className="panel empty-lab">
            <Wallet size={35} />
            <h2>开一个模拟盘</h2>
            <p>
              选一个固定标的池和一条规则，默认 <b>5,000 美元</b>
              。从开户之后的第一个交易日开始，每天收盘后按规则调仓、记账，不用真钱。跑上几个月，再和回测的结论对照。
            </p>
          </section>
        )}
      </div>
    </div>
  );
}

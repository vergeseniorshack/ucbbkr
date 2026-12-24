// 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
// Strategy lab (策略实验室): run form, inspection stamp and checks, cost sweep, results and records.
import React, {useState, useEffect, useRef} from 'react';
import {
  ArrowRight,
  ChevronRight,
  ClipboardCheck,
  Clock,
  Download,
  LoaderCircle,
  Play,
  ShieldCheck,
  SlidersHorizontal,
  Trash2,
  TriangleAlert,
} from 'lucide-react';
import {alpha} from './theme';
import {type Any, fmt, pct, date, day, tone, signed, breakEven, api, useData, Pill, Empty} from './shared';
import {EquityChart} from './charts';
import {route} from './nav';
import {ResearchArchive} from './research-results';

export const COSTS = [
  ['low', '低成本', 5, 2, '大盘 ETF / 主流币'],
  ['standard', '标准', 10, 5, '默认研究假设'],
  ['stress', '高摩擦', 25, 15, '小盘股 / 低流动性'],
] as const;
export const QUICK = [
  ['BTC-USD', 'medium', 'BTC · 中期'],
  ['SPY', 'medium', 'SPY · 中期'],
  ['@etf', 'medium', 'ETF 池 · 篮子'],
] as const;
export const REASONS: Record<string, string> = {
  gap_stop: '跳空止损',
  stop_loss: '止损',
  take_profit: '止盈',
  signal_or_time: '信号 / 时间退出',
  end_of_test: '期末平仓',
};
export const CHECK_STATE: Record<string, string> = {pass: 'PASS', warn: 'WARN', fail: 'FAIL', info: 'INFO'};
export function Stamp({checks, big = false}: {checks?: Any; big?: boolean}) {
  if (!checks) return <span className={'stamp muted' + (big ? ' big' : '')}>无体检数据</span>;
  return <span className={'stamp ' + checks.status + (big ? ' big' : '')}>{checks.label}</span>;
}
export function Inspection({checks, basket = false}: {checks?: Any; basket?: boolean}) {
  return (
    <section className="panel inspection">
      <div className="panel-title">
        <h2>
          <ClipboardCheck size={16} />
          体检单
        </h2>
        <span className="plate">INSPECTION · {checks ? `${checks.passed}/${checks.total} PASS` : 'N/A'}</span>
      </div>
      {!checks ? (
        <div className="inspection-head">
          <Stamp />
          <p>
            这条历史记录由旧版本生成，没有体检数据。用相同参数重新运行即可生成。若重新运行后仍不显示，请重启本地服务以加载新回测引擎。
          </p>
        </div>
      ) : (
        <>
          <div className="inspection-head">
            <Stamp checks={checks} big />
            <p>{checks.note}</p>
          </div>
          <ol className="check-list">
            {checks.items.map((c: Any) => (
              <li key={c.id} className={c.status}>
                <i className="lamp" />
                <div className="check-name">
                  <b>{c.label}</b>
                  <small>
                    {c.id === 'alpha' ? '评估比率为年化 α ÷ 年化残差波动；正值仍需检查统计不确定性。' : c.rule}
                  </small>
                </div>
                <span className="check-detail">
                  {c.id === 'alpha' ? c.detail.replaceAll(' IR ', ' 比率 ') : c.detail}
                </span>
                <span className="check-state">{CHECK_STATE[c.status]}</span>
              </li>
            ))}
          </ol>
        </>
      )}
      <div className="panel-foot">
        体检只做初筛：通过不代表能赚钱，未通过说明这组固定规则在本数据上证据不足。
        {basket
          ? '篮子汇总了多个标的的交易，但同一市场里的标的走势相关，实际有效样本少于笔数；广度与剔除最佳标的两项用来发现收益是否只靠少数标的。'
          : '单一标的的日线留出期通常只有个位数交易，切换到「标的篮子」可把同一规则放到多个标的上汇总检验。'}
      </div>
    </section>
  );
}

export function CostSweep({costs}: {costs: Any}) {
  const verdict =
    costs.state === 'crossed' ? (
      <>
        留出期平均 R 约在每边 <b>{fmt(costs.break_even_bps, 0)} bps</b> 时归零，是当前成本的{' '}
        {fmt(costs.break_even_bps / Math.max(costs.current_bps, 0.01), 1)} 倍。
      </>
    ) : costs.state === 'above' ? (
      <>
        测到每边 <b>{fmt(costs.tested_bps, 0)} bps</b> 平均 R 仍为正。
      </>
    ) : costs.state === 'none' ? (
      <>不计成本时留出期平均 R 已不为正，问题不在成本。</>
    ) : (
      <>留出期没有成交或成本设为 0，无法估计。</>
    );
  return (
    <section className="panel">
      <div className="panel-title">
        <h2>成本承受力</h2>
        <Pill>留出期 · 0–4 倍手续费与滑点</Pill>
      </div>
      <div className="fold-grid cost-grid">
        {costs.steps.map((x: Any) => (
          <div key={x.multiple} className={x.multiple === 1 ? 'current' : ''}>
            <span>
              每边 {fmt(x.cost_bps, 0)} bps{x.multiple === 1 ? ' · 当前' : ''}
            </span>
            <b className={tone(x.avg_r)}>{x.avg_r == null ? '—' : signed(x.avg_r) + ' R'}</b>
            <small>
              {x.trades} 笔 · 收益 {pct(x.return_pct)}
            </small>
          </div>
        ))}
      </div>
      <div className="panel-foot">{verdict} 每档都按该成本重跑仓位与成交；归零点在相邻两档之间线性插值，只是估计。</div>
    </section>
  );
}

export function SymbolBreakdown({
  rows,
  excluded,
  name,
}: {
  rows: Any[];
  excluded?: Record<string, string>;
  name: string;
}) {
  const traded = rows.filter(r => r.test_trades > 0);
  const up = traded.filter(r => r.test_pnl > 0).length;
  const missing = Object.entries(excluded ?? {});
  const [all, setAll] = useState(false);
  const limit = 8;
  const shown = all || rows.length <= limit * 2 ? rows : [...rows.slice(0, limit), null, ...rows.slice(-limit)];
  return (
    <section className="panel">
      <div className="panel-title">
        <h2>标的明细 · {name}</h2>
        <span className="plate">
          {up} UP / {traded.length - up} DOWN
        </span>
      </div>
      <div className="breadth-strip">
        <div className="breadth-bar">
          {traded.map(r => (
            <i key={r.symbol} className={r.test_pnl > 0 ? 'up' : 'down'} style={{flexGrow: 1}} title={r.symbol} />
          ))}
        </div>
        <small>
          留出期有成交的 {traded.length} 个标的中 {up} 个盈利 · 按留出期净盈亏排序
        </small>
      </div>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>标的</th>
              <th>留出净盈亏</th>
              <th>留出收益</th>
              <th>留出笔数</th>
              <th>留出平均 R</th>
              <th>全样本收益</th>
              <th>全样本笔数</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((r, i) =>
              !r ? (
                <tr key="gap" className="row-gap">
                  <td colSpan={7}>
                    <button className="text-button" onClick={() => setAll(true)}>
                      展开中间 {rows.length - limit * 2} 个标的 <ChevronRight size={14} />
                    </button>
                  </td>
                </tr>
              ) : (
                <tr key={r.symbol}>
                  <td>
                    <b>{r.symbol}</b>
                  </td>
                  <td className={tone(r.test_pnl)}>
                    {r.test_trades ? `${r.test_pnl >= 0 ? '+' : ''}${fmt(r.test_pnl)}` : '—'}
                  </td>
                  <td className={r.test_trades ? tone(r.test_return_pct) : ''}>{pct(r.test_return_pct)}</td>
                  <td>{r.test_trades}</td>
                  <td className={tone(r.test_avg_r)}>{r.test_avg_r == null ? '—' : fmt(r.test_avg_r)}</td>
                  <td className={tone(r.full_return_pct)}>{pct(r.full_return_pct)}</td>
                  <td>{r.full_trades}</td>
                </tr>
              ),
            )}
          </tbody>
        </table>
      </div>
      {all && rows.length > limit * 2 && (
        <div className="radar-footer">
          <span>显示全部 {rows.length} 个标的</span>
          <button className="button ghost" onClick={() => setAll(false)}>
            收起
          </button>
        </div>
      )}
      {missing.length > 0 && (
        <div className="panel-foot">未纳入：{missing.map(([s, why]) => `${s}（${why}）`).join('；')}</div>
      )}
    </section>
  );
}

// What the form would run, to tell whether the result on screen still matches it.
export const backtestKey = (mode: string, target: string, horizon: string, p: Any) =>
  JSON.stringify([
    mode,
    target,
    horizon,
    ...['capital', 'fee_bps', 'slippage_bps', 'risk_pct', 'max_position_pct'].map(k => Number(p[k])),
    mode === 'single' ? p.start || '' : '',
    mode === 'single' ? p.end || '' : '',
  ]);
export const VERDICTS: Record<string, string> = {pass: '通过', warn: '证据不足', fail: '未通过'};

function TrialEvidence({trial, entries = []}: {trial?: Any; entries?: Any[]}) {
  if (!trial) return null;
  return (
    <section className="panel">
      <div className="panel-title">
        <h2>策略试验台账</h2>
        <small>
          累计 {trial.scope_count} 种候选设置 · 本快照可比 {trial.comparable} 条
        </small>
      </div>
      <div className="evaluation-body">
        <div className="evidence-cards">
          <div>
            <span>留出期年化夏普</span>
            <b>{fmt(trial.sharpe)}</b>
            <small>
              {trial.days} 日 · {trial.trades} 笔平仓
            </small>
          </div>
          <div>
            <span>筛选校正 DSR</span>
            <b>{trial.dsr ? pct(100 * trial.dsr.probability) : '—'}</b>
            <small>
              {trial.dsr
                ? `${trial.dsr.trials} 条尝试 · ${trial.dsr.measured} 条估计分布 · 基准 ${fmt(trial.dsr.benchmark)}`
                : '可比较样本不足或波动为零'}
            </small>
          </div>
          <div>
            <span>日均净收益 · 95% 分块区间</span>
            <b>
              {trial.mean_bps_interval
                ? `${trial.mean_bps_interval.map((n: number) => signed(n, 2)).join(' 至 ')} bp`
                : '—'}
            </b>
            <small>
              {trial.mean_bps_interval ? `${trial.block} 日为一组，从同一资金曲线重抽样` : '至少需要 40 日和 10 笔平仓'}
            </small>
          </div>
        </div>
        <p className="fineprint">
          DSR 从同一行情快照、同一留出日期的候选估算，采用独立试验近似。相近规则和台账外的研究尝试会影响解释。
        </p>
        {!!entries.length && (
          <details>
            <summary>查看本快照最近 {entries.length} 条试验</summary>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>策略</th>
                    <th>周期</th>
                    <th>单边成本</th>
                    <th>风险 / 单仓</th>
                    <th>留出期</th>
                    <th>初筛</th>
                  </tr>
                </thead>
                <tbody>
                  {entries.map((row, index) => (
                    <tr key={`${row.strategy}-${row.created}-${index}`}>
                      <td>{row.rule}</td>
                      <td>{row.horizon}</td>
                      <td>
                        {row.params.fee_bps}+{row.params.slippage_bps} bp
                      </td>
                      <td>
                        {row.params.risk_pct}% / {row.params.max_position_pct}%
                      </td>
                      <td>
                        {row.start} – {row.end}
                      </td>
                      <td>{VERDICTS[row.test_status] ?? '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
        )}
      </div>
    </section>
  );
}

export function Backtest({symbol, setSymbol, horizon, setHorizon, config, notify, go}: Any) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState<any>(null);
  const [chosen, setChosen] = useState('trend');
  const [overlay, setOverlay] = useState(false);
  const [params, setParams] = useState<Any>({
    capital: 10000,
    fee_bps: 10,
    slippage_bps: 5,
    risk_pct: 1,
    max_position_pct: 25,
    start: '',
    end: '',
  });
  const history = useData('/runs');
  const [mode, setMode] = useState<'single' | 'basket'>('single');
  const [basketId, setBasketId] = useState('etf');
  const [customList, setCustomList] = useState('SPY, QQQ, IWM, DIA, XLK, XLF');
  const [polling, setPolling] = useState(false);
  const [launched, setLaunched] = useState('');
  const baskets = useData('/basket', polling ? 1500 : 0);
  const job = baskets.data?.job;
  const basketRun = result?.kind === 'basket';
  const inflight = useRef(false);
  const [ranKey, setRanKey] = useState('');
  const formKey = backtestKey(
    mode,
    mode === 'basket'
      ? basketId +
          (basketId === 'custom'
            ? ':' +
              customList
                .toUpperCase()
                .split(/[\s,，]+/)
                .filter(Boolean)
                .sort()
                .join(',')
            : '')
      : symbol,
    horizon,
    params,
  );
  const stale = !!result && !busy && ranKey !== formKey;
  const ranged = !!(params.start || params.end);
  const selected = result?.results.find((r: Any) => r.id === chosen) ?? result?.results[0];
  const costPreset = COSTS.find(([, , fee, slip]) => fee === params.fee_bps && slip === params.slippage_bps)?.[0];
  const run = async (target?: {symbol: string; horizon: string}) => {
    if (inflight.current) return;
    const s = target?.symbol ?? symbol,
      h = target?.horizon ?? horizon;
    if (target?.symbol.startsWith('@')) {
      const id = target.symbol.slice(1);
      setMode('basket');
      setBasketId(id);
      setHorizon(h);
      return runBasket(id, h);
    }
    if (target) {
      setMode('single');
      setSymbol(s);
      setHorizon(h);
    }
    inflight.current = true;
    setBusy(true);
    setError('');
    try {
      const r = await api('/backtest', {symbol: s, horizon: h, ...params});
      setResult(r);
      setRanKey(backtestKey('single', s, h, params));
      history.refresh();
      notify(r.reused ? '同样的设置和数据已有记录，直接打开，没有另存一份' : '回测完成，数据快照与结果已保存到本地');
    } catch (e: any) {
      setError(e.message);
    } finally {
      inflight.current = false;
      setBusy(false);
    }
  };
  const load = async (id: string) => {
    setError('');
    try {
      const r = await api('/runs/' + id);
      const p = {...params, ...r.params, start: '', end: '', ...r.requested_dates};
      setResult(r);
      setHorizon(r.horizon);
      setParams(p);
      if (r.kind === 'basket') {
        const b = r.basket || basketId;
        const list = b === 'custom' ? (r.symbols ?? []).join(', ') : customList;
        setMode('basket');
        setBasketId(b);
        if (b === 'custom') setCustomList(list);
        setRanKey(
          backtestKey(
            'basket',
            b +
              (b === 'custom'
                ? ':' +
                  list
                    .toUpperCase()
                    .split(/[\s,，]+/)
                    .filter(Boolean)
                    .sort()
                    .join(',')
                : ''),
            r.horizon,
            p,
          ),
        );
      } else {
        setMode('single');
        setSymbol(r.symbol);
        setRanKey(backtestKey('single', r.symbol, r.horizon, p));
        if (p.start || p.end)
          notify(`已载入记录：区间 ${p.start || '最早'} 至 ${p.end || '最新'} 也一并带入左边的表单`);
      }
    } catch (e: any) {
      setError(e.message);
    }
  };
  const remove = async (r: Any) => {
    if (!window.confirm(`删除 ${date(r.created)} 的「${r.symbol}」回测记录？删除后无法恢复。`)) return;
    try {
      await api('/runs/' + r.id + '/delete', {});
      if (result?.id === r.id) setResult(null);
      history.refresh();
    } catch (e: any) {
      setError(e.message);
    }
  };
  const runBasket = async (id = basketId, h = horizon) => {
    if (inflight.current || polling) return;
    inflight.current = true;
    setBusy(true);
    setError('');
    try {
      const {start, end, ...costs} = params;
      const receipt = await api('/basket', {
        basket: id,
        symbols: id === 'custom' ? customList : undefined,
        horizon: h,
        ...costs,
      });
      setLaunched(receipt.id);
      setPolling(true);
    } catch (e: any) {
      setError(e.message);
      setBusy(false);
    } finally {
      inflight.current = false;
    }
  };
  useEffect(() => {
    if (!job) return;
    if (job.state === 'running') {
      if (!polling) {
        setPolling(true);
        setLaunched(job.id);
        setBusy(true);
      }
      return;
    }
    if (polling && job.id === launched) {
      setPolling(false);
      setBusy(false);
      if (job.state === 'complete' && job.result_id) {
        load(job.result_id);
        history.refresh();
        notify(job.reused ? '同样的篮子和数据已有记录，直接打开，没有另存一份' : '篮子回测完成，结果已保存到本地');
      } else if (job.state === 'error') setError(job.error || '篮子回测失败');
    }
  }, [baskets.data]);
  useEffect(() => {
    const id = route().params.get('run');
    if (id && /^[0-9a-f]{6,32}$/.test(id)) load(id);
  }, []);
  useEffect(() => {
    if (result?.id && route().params.get('run') !== result.id)
      window.history.replaceState(null, '', '#/backtest?run=' + result.id);
  }, [result?.id]);
  const m = selected?.full.metrics ?? {};
  const metrics: [string, React.ReactNode, string, string?][] = selected
    ? [
        ['净收益', pct(m.return_pct), `买入持有 ${pct(m.benchmark_return_pct)}`, tone(m.return_pct)],
        [
          '年化收益',
          m.cagr_pct == null ? '—' : pct(m.cagr_pct),
          m.cagr_pct == null ? '区间不足半年不年化' : `买入持有 ${pct(m.benchmark_cagr_pct)}`,
          tone(m.cagr_pct),
        ],
        [
          '最大回撤',
          `${fmt(m.max_drawdown_pct)}%`,
          m.benchmark_max_drawdown_pct == null
            ? '峰值到谷底的最大跌幅'
            : `买入持有 ${fmt(m.benchmark_max_drawdown_pct)}%`,
          'red',
        ],
        [
          '年化 ÷ 回撤',
          fmt(m.calmar),
          m.calmar == null
            ? '区间不足半年不计算'
            : m.benchmark_cagr_pct == null || !m.benchmark_max_drawdown_pct
              ? '越高越好'
              : `买入持有 ${fmt(m.benchmark_cagr_pct / m.benchmark_max_drawdown_pct)}`,
        ],
        // Recovery and tail statistics (borrowed from passivbot); saved runs from before 0.7 lack them.
        [
          '最长水下',
          m.underwater_days == null ? '—' : `${m.underwater_days} 天`,
          m.underwater_days == null
            ? '旧结果未计算，重跑可得'
            : `高点跌下到重新创新高${m.underwater_open ? ' · 末段尚未收复' : ''}${m.benchmark_underwater_days == null ? '' : ` · 买入持有 ${m.benchmark_underwater_days} 天`}`,
        ],
        [
          '最差 1% 日',
          m.worst_day_pct == null ? '—' : `${fmt(m.worst_day_pct)}%`,
          m.worst_day_pct == null
            ? '旧结果未计算，重跑可得'
            : `最差 ${m.worst_days} 天的平均日收益 · 共 ${m.return_days} 天`,
          'red',
        ],
        [
          '单笔最大亏损',
          m.max_trade_loss_pct == null ? '—' : `${fmt(m.max_trade_loss_pct)}%`,
          m.max_trade_loss_pct == null ? '无成交或旧结果' : '占入场前一日收盘的账户权益',
        ],
        [
          '夏普比率',
          fmt(m.sharpe),
          m.sharpe == null ? '单位波动的收益' : `买入持有 ${fmt(m.benchmark_sharpe)} · >1 较好`,
        ],
        [
          '胜率',
          m.win_rate == null ? '—' : `${fmt(m.win_rate, 1)}%`,
          m.win_interval ? `95% 区间 ${m.win_interval.map((x: number) => fmt(x, 0)).join('–')}%` : '无成交',
        ],
        ['盈亏因子', fmt(m.profit_factor), '总盈利 ÷ 总亏损 · >1.5 较好'],
        [
          '平均 R',
          m.avg_r == null ? '—' : `${m.avg_r >= 0 ? '+' : ''}${fmt(m.avg_r)} R`,
          m.avg_r_interval
            ? `95% 区间 ${signed(m.avg_r_interval[0])} ~ ${signed(m.avg_r_interval[1])} R`
            : '每笔净盈亏 ÷ 初始风险',
          tone(m.avg_r),
        ],
        [
          '平仓笔数',
          m.trades ?? '—',
          m.avg_bars == null
            ? '少于 30 笔即样本不足'
            : `均持 ${fmt(m.avg_bars, 1)} 根 · 最长连亏 ${m.max_consecutive_losses}`,
        ],
        // Relative to buy-and-hold (equal-weight for baskets): how much of the result is just the market.
        ['Beta', fmt(m.beta), m.beta == null ? '区间不足半年不计算' : '跟随买入持有的部分 · 1 = 满仓同涨同跌'],
        [
          '年化 Alpha',
          m.alpha_pct == null ? '—' : pct(m.alpha_pct),
          '扣除 beta 后每年超额 · 按全部资金计',
          tone(m.alpha_pct),
        ],
        [
          '评估比率',
          m.information_ratio == null ? '—' : `${m.information_ratio >= 0 ? '+' : ''}${fmt(m.information_ratio)}`,
          '年化 Alpha ÷ 年化残差波动',
          tone(m.information_ratio),
        ],
        ['与买入持有相关', fmt(m.benchmark_correlation), '日收益相关系数 · 低相关更适合组合'],
      ]
    : [];
  const field = (key: string, label: string, hint: string, step = 'any') => (
    <label key={key}>
      {label}
      <input
        type="number"
        step={step}
        value={params[key]}
        onChange={e => setParams({...params, [key]: Number(e.target.value)})}
      />
      <small>{hint}</small>
    </label>
  );
  return (
    <>
      <div className="backtest-layout">
        <section className="panel test-config">
          <div className="panel-title">
            <h2>
              <SlidersHorizontal size={16} />
              回测设置
            </h2>
            <span className="plate">PROGRAM</span>
          </div>
          <div className="config-body">
            <div className="segments mode-switch" role="group" aria-label="回测范围">
              <button
                className={mode === 'single' ? 'selected' : ''}
                aria-pressed={mode === 'single'}
                onClick={() => setMode('single')}
              >
                单一标的
              </button>
              <button
                className={mode === 'basket' ? 'selected' : ''}
                aria-pressed={mode === 'basket'}
                onClick={() => setMode('basket')}
              >
                标的篮子
              </button>
            </div>
            <fieldset>
              <legend>
                <span>A</span>
                {mode === 'basket' ? '篮子与周期' : '标的与周期'}
              </legend>
              {mode === 'single' ? (
                <label>
                  研究标的
                  <select value={symbol} onChange={e => setSymbol(e.target.value)}>
                    {!config?.universe.some((x: Any) => x.symbol === symbol) && <option>{symbol}</option>}
                    {config?.universe.map((x: Any) => (
                      <option key={x.symbol} value={x.symbol}>
                        {x.symbol} · {x.name}
                      </option>
                    ))}
                  </select>
                </label>
              ) : (
                <>
                  <label>
                    标的篮子
                    <select value={basketId} onChange={e => setBasketId(e.target.value)}>
                      {(baskets.data?.presets ?? [{id: 'etf', label: '固定 ETF 池', count: 15}]).map((x: Any) => (
                        <option key={x.id} value={x.id}>
                          {x.label}
                          {x.count ? ` · ${x.count} 只` : ''}
                        </option>
                      ))}
                    </select>
                    <small>
                      每个标的一份独立等额资金，检验规则本身；所有标的用同一日期切分留出期，交易汇总后体检。想让一笔钱在标的之间轮动，用
                      <button className="link-button" onClick={() => go('portfolio')}>
                        组合回测
                        <ArrowRight size={11} />
                      </button>
                    </small>
                  </label>
                  {basketId === 'custom' && (
                    <label>
                      代码列表
                      <textarea
                        rows={3}
                        value={customList}
                        onChange={e => setCustomList(e.target.value)}
                        spellCheck={false}
                      />
                      <small>
                        逗号或空格分隔，{baskets.data?.limits?.min ?? 3}–{baskets.data?.limits?.max ?? 40} 个；Crypto
                        与美股不能混在同一篮子。
                      </small>
                    </label>
                  )}
                </>
              )}
              <label>
                持有周期
                <select value={horizon} onChange={e => setHorizon(e.target.value)}>
                  {Object.entries(config?.horizons || {}).map(([id, p]: [string, any]) => (
                    <option key={id} value={id}>
                      {p.label} · {p.interval} · EMA {p.fast}/{p.slow}
                    </option>
                  ))}
                </select>
                <small>{config?.horizons?.[horizon]?.description}</small>
              </label>
            </fieldset>
            <fieldset>
              <legend>
                <span>B</span>资金与风险
              </legend>
              <div className="form-grid">
                {field('capital', '初始资金 / USD', '研究假设，非真实账户')}
                {field('risk_pct', '单笔风险 / %', '止损触发时亏损占资金比例', '0.1')}
                {field('max_position_pct', '单仓上限 / %', '单笔最多投入资金比例', '1')}
              </div>
            </fieldset>
            <fieldset>
              <legend>
                <span>C</span>交易成本
              </legend>
              <div className="preset-bank" role="group" aria-label="成本预设">
                {COSTS.map(([id, label, fee, slip, hint]) => (
                  <button
                    key={id}
                    className={costPreset === id ? 'selected' : ''}
                    aria-pressed={costPreset === id}
                    title={hint}
                    onClick={() => setParams({...params, fee_bps: fee, slippage_bps: slip})}
                  >
                    <b>{label}</b>
                    <small>
                      {fee}+{slip} bps
                    </small>
                  </button>
                ))}
              </div>
              <div className="form-grid">
                {field('fee_bps', '单边手续费 / bps', '100 bps = 1%')}
                {field('slippage_bps', '单边滑点 / bps', '成交价偏离')}
              </div>
            </fieldset>
            {mode === 'single' && (
              <fieldset>
                <legend>
                  <span>D</span>区间（可选）
                </legend>
                <div className="form-grid two">
                  <label>
                    开始日期
                    <input
                      type="date"
                      value={params.start}
                      onChange={e => setParams({...params, start: e.target.value})}
                    />
                  </label>
                  <label>
                    结束日期
                    <input type="date" value={params.end} onChange={e => setParams({...params, end: e.target.value})} />
                  </label>
                </div>
                <small className="hint">
                  回测使用研究历史：日线约 10 年，美股小时线 730 天，Crypto 小时线 1
                  年。开始日期之前的行情用于指标预热；前置数据不足时，结果以实际起点为准。
                </small>
              </fieldset>
            )}
            {mode === 'single' && (
              <div className={'range-line' + (ranged ? ' amber' : '')}>
                区间：{ranged ? `${params.start || '最早'} 至 ${params.end || '最新'}` : '全部历史'}
                {ranged && (
                  <button className="link-button" onClick={() => setParams({...params, start: '', end: ''})}>
                    清除，用全部历史
                  </button>
                )}
              </div>
            )}
            <button
              className="button primary full run-button"
              disabled={busy}
              onClick={() => (mode === 'basket' ? runBasket() : run())}
            >
              {busy ? <LoaderCircle size={17} className="spin" /> : <Play size={16} />}{' '}
              {busy
                ? polling
                  ? '篮子回测进行中…'
                  : '正在运行全部策略…'
                : mode === 'basket'
                  ? '运行篮子回测'
                  : '运行策略对比'}
            </button>
            {polling && job?.state === 'running' && (
              <div className="scan-job job-meter">
                <span>
                  {job.label} · {job.done}/{job.total} · {job.current ?? '准备中'}
                </span>
                <progress max={Math.max(1, job.total)} value={job.done} aria-label="篮子取数进度" />
                <small>未缓存的标的按公开接口限速逐个读取，最长约 1 分钟；可离开本页，回来后继续显示。</small>
              </div>
            )}
            {error && <div className="notice error">{error}</div>}
            <div className="method-note">
              <ShieldCheck size={16} />
              <div>
                <b>统一验证口径</b>
                <p>
                  70% 前段 / 30% 留出期 · 3 段独立时序
                  <br />
                  信号确认后下一根开盘成交
                  <br />
                  成本、止损与跳空逐笔入账 · 双倍成本压力复测
                  <br />
                  留出期 0–4 倍成本扫描 · 平均 R 95% 区间
                </p>
              </div>
            </div>
          </div>
        </section>
        <div className="test-results">
          {!result ? (
            <section className="panel empty-lab">
              <span className="plate">STANDBY · 等待运行</span>
              <h2>好策略，要经得起检验。</h2>
              <p>
                同一历史快照同时比较 <b>双均线</b>（含不设止盈版本）、<b>20 周期突破</b>、<b>MACD 零轴下金叉</b> 与{' '}
                <b>分型回踩</b>，<br />
                输出收益、回撤、风险调整指标和一张体检单。单一标的样本太少时，用 <b>标的篮子</b>{' '}
                把同一规则放到多个标的上汇总。
              </p>
              <div className="quick-start">
                <span>一键示例</span>
                {QUICK.map(([s, h, label]) => (
                  <button
                    key={label}
                    className="button ghost"
                    disabled={busy}
                    onClick={() => run({symbol: s, horizon: h})}
                  >
                    <Play size={13} />
                    {label}
                  </button>
                ))}
              </div>
              <ol className="pipeline">
                {['真实历史快照', '固定规则 · 不调参', '下一根开盘成交', '留出期 + 成本压力', '体检单'].map((x, i) => (
                  <li key={x}>
                    <span>{String(i + 1).padStart(2, '0')}</span>
                    {x}
                  </li>
                ))}
              </ol>
            </section>
          ) : (
            <>
              {stale && (
                <div className="notice stale-banner">
                  <TriangleAlert size={16} />
                  <span>
                    左边的设置改过了，下面仍是上次运行的结果（{result.symbol} ·{' '}
                    {config?.horizons?.[result.horizon]?.label}）。
                  </span>
                </div>
              )}
              <div className="result-bar">
                <div>
                  <Pill tone="lime">已完成</Pill>
                  <b>
                    {result.symbol} · {config?.horizons?.[result.horizon]?.label}
                  </b>
                  {basketRun && (
                    <Pill tone="amber">
                      篮子 · {result.coverage?.used}/{result.coverage?.requested} 个标的
                    </Pill>
                  )}
                  <span className="subtle">
                    {day(result.start ?? result.results[0].full.start)} —{' '}
                    {day(result.end ?? result.results[0].full.end)}
                  </span>
                </div>
                <a
                  className="button ghost"
                  href={'/api/runs/' + result.id + '/csv'}
                  download={'vector-' + result.id + '.csv'}
                >
                  <Download size={15} />
                  成交明细 CSV
                </a>
              </div>
              <div className="strategy-tabs" role="tablist" aria-label="选择策略">
                {result.results.map((r: Any, i: number) => (
                  <button
                    key={r.id}
                    role="tab"
                    aria-selected={r.id === selected?.id}
                    className={'strategy-tab ' + (r.id === selected?.id ? 'active' : '')}
                    onClick={() => setChosen(r.id)}
                  >
                    <span className="plate">STRAT-{String(i + 1).padStart(2, '0')}</span>
                    <b>{r.name}</b>
                    <span className="tab-readouts">
                      <span>
                        留出收益<strong className={tone(r.test.return_pct)}>{pct(r.test.return_pct)}</strong>
                      </span>
                      <span>
                        留出笔数<strong>{r.test.trades}</strong>
                      </span>
                      <span>
                        体检<strong>{r.checks ? `${r.checks.passed}/${r.checks.total}` : '—'}</strong>
                      </span>
                    </span>
                    <Stamp checks={r.checks} />
                  </button>
                ))}
              </div>
              <Inspection checks={selected?.checks} basket={basketRun} />
              <TrialEvidence trial={selected?.trial} entries={result?.trial_ledger?.[selected?.trial?.family]} />
              {m.trades != null && m.trades < 30 && (
                <div className={'notice' + (m.trades < 10 ? ' small-sample' : '')}>
                  <TriangleAlert size={16} />
                  <span>
                    {m.trades < 10
                      ? `全样本只有 ${m.trades} 笔平仓：下面的胜率、夏普、Alpha 等比率在这么少的交易上没有统计意义，只作记录。`
                      : `全样本 ${m.trades} 笔平仓，比率的误差很大，看 95% 区间。`}
                    {basketRun ? '' : '单一标的样本太少时，换成「标的篮子」汇总多个标的。'}
                  </span>
                </div>
              )}
              <div className={'metrics-row' + (m.trades != null && m.trades < 10 ? ' faded' : '')}>
                {metrics.map(([name, value, hint, cls]) => (
                  <div className="panel mini-metric" key={name}>
                    <span>{name}</span>
                    <b className={cls || ''}>{value}</b>
                    <small>{hint}</small>
                  </div>
                ))}
              </div>
              <section className="panel">
                <div className="panel-title">
                  <h2>净值曲线 · {selected?.name}</h2>
                  <div className="mini-segments" role="group" aria-label="对照曲线">
                    <button
                      className={overlay ? '' : 'active'}
                      aria-pressed={!overlay}
                      onClick={() => setOverlay(false)}
                    >
                      仅策略
                    </button>
                    <button className={overlay ? 'active' : ''} aria-pressed={overlay} onClick={() => setOverlay(true)}>
                      叠加买入持有
                    </button>
                  </div>
                </div>
                <div className="chart-legend">
                  <span>
                    <i className="legend-dot gold" />
                    {basketRun ? '等权组合净值' : '策略净值'} · 全样本
                  </span>
                  {overlay && (
                    <span>
                      <i className="legend-dot steel" />
                      {basketRun ? '各标的满仓买入持有 · 等权' : '100% 买入持有（满仓，同一坐标）'}
                    </span>
                  )}
                  <span>
                    <i className="legend-dot red-bg" />
                    回撤
                  </span>
                  <span>
                    <i className="legend-dot ice" />
                    留出期起点
                  </span>
                </div>
                <EquityChart result={selected?.full} split={result.split_time} benchmark={overlay} />
                <div className="panel-foot">
                  {selected?.full.status} ·{' '}
                  {basketRun
                    ? `${result.symbols?.length} 个独立等额子账户合计，子账户之间不共享现金；每个子账户单仓最多 ${result.params?.max_position_pct ?? 25}% 资金`
                    : `策略单仓最多 ${result.params?.max_position_pct ?? 25}% 资金`}
                  ，买入持有为满仓，收益不能直接比较 · 未计现金分红、税与市场冲击
                </div>
              </section>
              <section className="panel">
                <div className="panel-title">
                  <h2>留出期表现</h2>
                  <Pill>后 30% · 参数未调优</Pill>
                </div>
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>策略</th>
                        <th>前段收益</th>
                        <th>留出收益</th>
                        <th>双倍成本</th>
                        <th>留出回撤</th>
                        <th>留出胜率</th>
                        <th>笔数</th>
                        <th>盈亏因子</th>
                        <th title="留出期年化 Alpha 除以年化残差波动">留出评估比率</th>
                        <th title="留出期平均 R 归零时的单边成本（手续费 + 滑点）">归零成本</th>
                      </tr>
                    </thead>
                    <tbody>
                      {result.results.map((r: Any) => (
                        <tr
                          key={r.id}
                          className={r.id === selected?.id ? 'row-selected' : ''}
                          onClick={() => setChosen(r.id)}
                        >
                          <td>{r.name}</td>
                          <td>{pct(r.train.return_pct)}</td>
                          <td className={tone(r.test.return_pct)}>{pct(r.test.return_pct)}</td>
                          <td className={tone(r.stress?.return_pct)}>{pct(r.stress?.return_pct)}</td>
                          <td>{fmt(r.test.max_drawdown_pct)}%</td>
                          <td>{r.test.win_rate == null ? '—' : fmt(r.test.win_rate, 1) + '%'}</td>
                          <td>
                            {r.test.trades}
                            {r.test.trades < 30 && <small className="amber">样本不足</small>}
                          </td>
                          <td>{fmt(r.test.profit_factor)}</td>
                          <td className={tone(r.test.information_ratio)}>
                            {r.test.information_ratio == null ? '—' : fmt(r.test.information_ratio)}
                          </td>
                          <td className={r.costs?.state === 'none' ? 'red' : ''}>{breakEven(r.costs)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <div className="panel-foot">{result.ranking_note}</div>
              </section>
              <section className="panel">
                <div className="panel-title">
                  <h2>跨时段稳定性</h2>
                  <Pill>固定规则 · 非调参 Walk-forward</Pill>
                </div>
                <div className="fold-grid">
                  {selected?.folds.map((f: Any, i: number) => (
                    <div key={i}>
                      <span>时段 {i + 1}</span>
                      <b className={tone(f.return_pct)}>{pct(f.return_pct)}</b>
                      <small>
                        {f.trades} 笔 · 回撤 {fmt(f.max_drawdown_pct)}%
                      </small>
                    </div>
                  ))}
                </div>
              </section>
              {selected?.costs && <CostSweep costs={selected.costs} />}
              {basketRun && selected?.symbols && (
                <SymbolBreakdown rows={selected.symbols} excluded={result.excluded} name={selected.name} />
              )}
              <section className="panel">
                <div className="panel-title">
                  <h2>最近模拟成交</h2>
                  <Pill>{selected?.full.trade_count ?? selected?.full.trades.length} 笔</Pill>
                </div>
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        {basketRun && <th>标的</th>}
                        <th>入场 / UTC</th>
                        <th>退出 / UTC</th>
                        <th>入场价</th>
                        <th>退出价</th>
                        <th>净盈亏</th>
                        <th>R</th>
                        <th>持有</th>
                        <th>退出原因</th>
                      </tr>
                    </thead>
                    <tbody>
                      {selected?.full.trades
                        .slice(-8)
                        .reverse()
                        .map((t: Any, i: number) => (
                          <tr key={i}>
                            {basketRun && (
                              <td>
                                <b>{t.symbol}</b>
                              </td>
                            )}
                            <td>{day(t.entry_time)}</td>
                            <td>{day(t.exit_time)}</td>
                            <td>{fmt(t.entry)}</td>
                            <td>{fmt(t.exit)}</td>
                            <td className={tone(t.pnl)}>{fmt(t.pnl)}</td>
                            <td className={tone(t.r)}>{t.r == null ? '—' : fmt(t.r)}</td>
                            <td>{t.bars ?? '—'} 根</td>
                            <td>{REASONS[t.reason as string] || t.reason}</td>
                          </tr>
                        ))}
                    </tbody>
                  </table>
                  {!selected?.full.trades.length && <Empty text="这一策略在区间内没有成交" />}
                </div>
              </section>
              <div className="fineprint">
                来源：{result.source.source} · 数据快照 {result.snapshot_hash.slice(0, 16)} · 规则 {result.version}
                {result.engine ? ' · 引擎 ' + result.engine : ''}
                {result.source.stale ? ' · 使用缓存历史，数据更新异常' : ''}
              </div>
            </>
          )}
        </div>
      </div>
      <ResearchArchive useData={useData} />
      <section className="panel run-history">
        <div className="panel-title">
          <h2>
            <Clock size={16} />
            本地实验记录
          </h2>
          <small>点一行打开 · 同样的设置和数据只存一份</small>
        </div>
        {history.data?.length ? (
          <div className="table-wrap">
            <table className="record-table">
              <thead>
                <tr>
                  <th>时间</th>
                  <th>标的</th>
                  <th>周期</th>
                  <th>区间</th>
                  <th>成本</th>
                  <th>体检</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {history.data.map((r: Any) => {
                  const counts = (r.strategies ?? []).reduce((a: Any, x: Any) => {
                    a[x.status] = (a[x.status] || 0) + 1;
                    return a;
                  }, {});
                  const asked = r.dates?.start || r.dates?.end;
                  return (
                    <tr
                      key={r.id}
                      className={'clickable ' + (r.id === result?.id ? 'selected-row' : '')}
                      onClick={() => load(r.id)}
                    >
                      <td>{date(r.created)} ET</td>
                      <td>
                        <b>{r.symbol}</b>
                        {r.kind === 'basket' && (
                          <small>篮子{r.coverage ? ` · ${r.coverage.used}/${r.coverage.requested} 个标的` : ''}</small>
                        )}
                      </td>
                      <td>{config?.horizons?.[r.horizon]?.label ?? r.horizon}</td>
                      <td className={asked ? 'amber' : ''}>
                        {typeof r.start === 'number' ? day(r.start) : (r.start ?? '—')} 至{' '}
                        {typeof r.end === 'number' ? day(r.end) : (r.end ?? '—')}
                        <small>{asked ? '手动指定区间' : '全部历史'}</small>
                      </td>
                      <td>
                        {r.params?.fee_bps}+{r.params?.slippage_bps} bps<small>单笔风险 {r.params?.risk_pct}%</small>
                      </td>
                      <td>
                        {Object.keys(VERDICTS).some(k => counts[k]) ? (
                          Object.entries(VERDICTS)
                            .filter(([k]) => counts[k])
                            .map(([k, label]) => (
                              <span key={k} className={'verdict-count ' + k}>
                                {label} {counts[k]}
                              </span>
                            ))
                        ) : (
                          <span className="subtle">旧记录，未体检</span>
                        )}
                        <small>
                          {r.strategies?.length
                            ? `${r.strategies.length} 套规则 · 留出期 ${Math.min(...r.strategies.map((x: Any) => x.trades ?? 0))}–${Math.max(...r.strategies.map((x: Any) => x.trades ?? 0))} 笔`
                            : ''}
                        </small>
                      </td>
                      <td>
                        <button
                          className="icon-button"
                          aria-label="删除这条记录"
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
        ) : (
          <Empty text="尚无回测记录，运行后自动保存" />
        )}
      </section>
    </>
  );
}

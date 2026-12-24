import {useState} from 'react';
import type {DataHook, Payload} from './research';
import {date, fmt, pct, signed} from './shared';

const periods = {full: '全段', earlier: '前段', later: '后段'};
const weights: Record<string, string> = {
  universe_equal: '合格池等权',
  factors_equal: '四因子等权',
  factor_value: '单项 · 估值',
  factor_quality: '单项 · 质量',
  factor_growth: '单项 · 成长',
  factor_strength: '单项 · 相对强弱',
  model_value: '加权 · 估值优先',
  model_growth: '加权 · 质量成长',
  model_swing: '加权 · 波段综合',
  ridge: '滚动拟合 · 岭回归',
};

export function ResearchArchive({useData}: {useData: DataHook}) {
  const runs = useData('/research/experiments');
  return (
    <section className="panel">
      <div className="panel-title">
        <h2>研究脚本归档</h2>
        <small>规则、行情指纹与结果</small>
      </div>
      <div className="evaluation-body">
        {runs.error && (
          <p className="red" role="alert">
            {runs.error}
          </p>
        )}
        {runs.data?.length ? (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>研究</th>
                  <th>归档时间 ET</th>
                  <th>明细</th>
                </tr>
              </thead>
              <tbody>
                {runs.data.map((item: Payload) => (
                  <tr key={item.id}>
                    <td>{item.title}</td>
                    <td>{date(item.created)}</td>
                    <td>
                      <a
                        className="link-button"
                        href={`/api/research/experiments/${item.id}`}
                        target="_blank"
                        rel="noreferrer"
                      >
                        查看规则和结果
                      </a>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="subtle">等待首个研究脚本归档。</p>
        )}
      </div>
    </section>
  );
}

function PeriodPicker({value, change}: {value: string; change: (value: string) => void}) {
  return (
    <label>
      历史区段{' '}
      <select value={value} onChange={e => change(e.target.value)}>
        {Object.entries(periods).map(([id, label]) => (
          <option key={id} value={id}>
            {label}
          </option>
        ))}
      </select>
    </label>
  );
}

export function WeightStudy({useData}: {useData: DataHook}) {
  const saved = useData('/research/experiments?kind=selection-weights');
  const [period, setPeriod] = useState('later');
  const [cost, setCost] = useState(15);
  const data = saved.data?.report;
  const rows: Payload[] = data?.rows.filter((r: Payload) => r.period === period && r.bps === cost) ?? [];
  return (
    <section className="panel">
      <div className="panel-title">
        <h2>基本面权重验证</h2>
        <small>{data ? `${data.earliest} 至 ${data.latest}` : '固定股票池'}</small>
      </div>
      <div className="evaluation-body">
        {saved.error && (
          <p className="red" role="alert">
            {saved.error}
          </p>
        )}
        {data ? (
          <>
            <div className="form-grid two">
              <PeriodPicker value={period} change={setPeriod} />
              <label>
                单边成本 / bp{' '}
                <select value={cost} onChange={e => setCost(Number(e.target.value))}>
                  <option>15</option>
                  <option>30</option>
                </select>
              </label>
            </div>
            <p className="fineprint">
              {rows[0]?.windows ?? 0} 个不重叠的 20 交易日区间 · 每期合格标的中位数 {rows[0]?.median_eligible ?? '—'}{' '}
              只。
            </p>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>模型</th>
                    <th>累计净收益</th>
                    <th>相对合格池 / 期</th>
                    <th>差值 95% 区间 / bp</th>
                    <th>相对四因子等权 / 期</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map(r => (
                    <tr key={r.model}>
                      <td>{weights[r.model] ?? r.model}</td>
                      <td>{pct(r.cumulative_pct)}</td>
                      <td>{signed(r.excess_bps)} bp</td>
                      <td>
                        {r.excess_interval ? r.excess_interval.map((v: number) => signed(v, 1)).join(' 至 ') : '—'}
                      </td>
                      <td>{signed(r.versus_equal_factors_bps)} bp</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="fineprint">
              用信号日之前已公开的 SEC
              申报。候选均从同一合格池选前四分之一，合格池基准持有全部合格标的。固定当前股票池，收益未计分红。
            </p>
          </>
        ) : (
          <p className="subtle">等待历史权重对照归档。</p>
        )}
      </div>
    </section>
  );
}

export function RollingWeightStudy({useData}: {useData: DataHook}) {
  const saved = useData('/research/experiments?kind=rolling-selection-20d');
  const [period, setPeriod] = useState('full');
  const [cost, setCost] = useState(15);
  const run = saved.data;
  const data = run?.report;
  const rows: Payload[] = data?.rows.filter((row: Payload) => row.period === period && row.bps === cost) ?? [];
  return (
    <section className="panel">
      <div className="panel-title">
        <h2>20 交易日选股滚动验证</h2>
        <small>{data ? `${data.earliest} 至 ${data.latest}` : '固定股票池'}</small>
      </div>
      <div className="evaluation-body">
        {saved.error && (
          <p className="red" role="alert">
            {saved.error}
          </p>
        )}
        {data ? (
          <>
            <div className="form-grid two">
              <PeriodPicker value={period} change={setPeriod} />
              <label>
                单边成本 / bp{' '}
                <select value={cost} onChange={e => setCost(Number(e.target.value))}>
                  {run.params.fees_bps.map((bps: number) => (
                    <option key={bps}>{bps}</option>
                  ))}
                </select>
              </label>
            </div>
            {rows.length ? (
              <>
                <p className="fineprint">
                  {rows[0].windows} 个配对区间 · 每期合格股票中位数 {rows[0].median_eligible} 只。
                </p>
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>排序方法</th>
                        <th>累计净收益</th>
                        <th>最大收盘回撤</th>
                        <th>相对合格池 / 期</th>
                        <th>相对强弱 / 期</th>
                        <th>相对强弱 95% 区间</th>
                        <th>双边换手 / 期</th>
                      </tr>
                    </thead>
                    <tbody>
                      {rows.map(row => (
                        <tr key={row.model}>
                          <td>{weights[row.model] ?? row.model}</td>
                          <td>{pct(row.cumulative_pct)}</td>
                          <td>{fmt(row.drawdown_pct)}%</td>
                          <td>{signed(row.excess_bps)} bp</td>
                          <td>{signed(row.versus_strength_bps)} bp</td>
                          <td>
                            {row.strength_interval
                              ? `${row.strength_interval.map((v: number) => signed(v, 1)).join(' 至 ')} bp`
                              : '—'}
                          </td>
                          <td>{fmt(row.turnover_pct, 1)}%</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            ) : (
              <p className="subtle">该区段没有样本外区间。</p>
            )}
            <p className="fineprint">
              前段与后段按 {run.params.split} 划分。信号收盘后下一开盘买入，第 20 个交易日收盘清仓。
              岭回归每期只用信号日前已经结算的样本。固定当前名单，收益未计分红。
            </p>
            <a className="link-button" href={`/api/research/experiments/${run.id}`} target="_blank" rel="noreferrer">
              查看各期名单、拟合权重和数据指纹
            </a>
          </>
        ) : (
          <p className="subtle">等待 20 交易日滚动对照归档。</p>
        )}
      </div>
    </section>
  );
}

export function BtcOpenStudy({useData}: {useData: DataHook}) {
  const saved = useData('/research/experiments?kind=btc-open-replay', 60000);
  const [period, setPeriod] = useState('later');
  const [scenario, setScenario] = useState('10');
  const data = saved.data?.report;
  const rows: Payload[] = data?.rows.filter((r: Payload) => r.period === period && r.cost === scenario) ?? [];
  const scenarios = [...new Set<string>((data?.rows ?? []).map((r: Payload) => r.cost))];
  return (
    <section className="panel">
      <div className="panel-title">
        <h2>BTC 15 分钟突破扣费回放</h2>
        <small>07:30 / 08:30 CT</small>
      </div>
      <div className="evaluation-body">
        {saved.error && (
          <p className="red" role="alert">
            {saved.error}
          </p>
        )}
        {data ? (
          <>
            <div className="form-grid two">
              <PeriodPicker value={period} change={setPeriod} />
              <label>
                单边交易成本{' '}
                <select value={scenario} onChange={e => setScenario(e.target.value)}>
                  {scenarios.map(id => (
                    <option key={id} value={id}>
                      {id === 'quote_total_bps'
                        ? '盘口成本中位数'
                        : id === 'quote_p90_bps'
                          ? '盘口成本 P90'
                          : `${id} bp`}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>时段</th>
                    <th>方向</th>
                    <th>平仓 / 信号</th>
                    <th>平均每笔净收益 / bp</th>
                    <th>累计净收益</th>
                    <th>最大回撤</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map(r => (
                    <tr key={`${r.window}-${r.side}`}>
                      <td>{r.window}</td>
                      <td>{r.side === 'long' ? '做多' : '假设做空'}</td>
                      <td>
                        {r.closed}/{r.signals}
                      </td>
                      <td>{signed(r.net_bps)}</td>
                      <td>{pct(r.net_pct)}</td>
                      <td>{fmt(r.drawdown_pct)}%</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="fineprint">
              {data.first} 至 {data.last} · 收盘确认后下一开盘进场，原箱体边缘止损，25 bp 止盈，最长 45
              分钟。假设做空未计借券或资金费。
            </p>
            {!data.quote_ready && <p className="fineprint">真实盘口样本不足，表中使用预设成本情景。</p>}
          </>
        ) : (
          <p className="subtle">等待历史回放归档。</p>
        )}
      </div>
    </section>
  );
}

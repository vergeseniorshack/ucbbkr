// 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
import {useState} from 'react';
import type {Payload} from './research';

const pct = (value?: number | null) => (value == null ? '—' : `${value.toFixed(2)}%`);

export function RiskExposure({data, replay = false}: {data?: Payload; replay?: boolean}) {
  const [symbol, setSymbol] = useState('');
  if (!data) return null;
  const candidates: Payload[] = data.candidates ?? [];
  const selected = candidates.find(row => row.symbol === symbol) ?? candidates[0];
  return (
    <section className="panel">
      <div className="panel-title">
        <h2>组合共同暴露</h2>
        <small>
          {data.asof} · {replay ? '回测末日统一平仓前' : '最近处理日收盘'}
        </small>
      </div>
      <div className="evaluation-body">
        {data.state === 'cash' ? (
          <p className="subtle">该截点没有持仓，组合波动为零。</p>
        ) : data.state !== 'ready' ? (
          <p className="subtle">
            共同日线 {data.days ?? 0} 日，至少需 {data.min_returns} 日。
            {!!data.missing?.length && `估值日缺行情：${data.missing.join('、')}。`}
          </p>
        ) : (
          <>
            <div className="evidence-cards">
              <div>
                <span>估计组合日波动</span>
                <b>{pct(data.daily_pct)}</b>
                <small>{data.days} 个对齐日收益 · 收缩协方差</small>
              </div>
              <div>
                <span>持仓同时下跌各自一倍日波动</span>
                <b>{pct(-data.simultaneous_loss_pct)}</b>
                <small>假设同跌下的净值变动</small>
              </div>
              <div>
                <span>历史最差 5% 日</span>
                <b>{pct(data.historical_tail_pct)}</b>
                <small>用当前权重重算这些日子的平均收益</small>
              </div>
            </div>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>持仓</th>
                    <th>净值权重</th>
                    <th>组合方差贡献</th>
                  </tr>
                </thead>
                <tbody>
                  {data.positions.map((row: Payload) => (
                    <tr key={row.symbol}>
                      <td>{row.symbol}</td>
                      <td>{pct(row.weight_pct)}</td>
                      <td>{pct(row.contribution_pct)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {!!data.pairs.length && (
              <p className="fineprint">
                相关性较高的持仓 ·{' '}
                {data.pairs.map((row: Payload) => `${row.a} / ${row.b} ${row.r.toFixed(2)}`).join(' · ')}
              </p>
            )}
            <p className="fineprint">
              最多使用最近 {data.lookback} 个日收益。这里的风险估计只供观察，实际仓位仍由现金、止损和现有限额约束。
            </p>
          </>
        )}
        {selected && (
          <label>
            假设增加 {data.add_pct} 个百分点的净值敞口
            <select value={selected.symbol} onChange={event => setSymbol(event.target.value)}>
              {candidates.map(row => (
                <option key={row.symbol}>{row.symbol}</option>
              ))}
            </select>
            <small aria-live="polite">
              {selected.delta_daily_pct == null
                ? '该标的共同样本或估值日行情不足。'
                : `估计日波动 ${pct(selected.before_pct)} → ${pct(selected.after_pct)}（${selected.delta_daily_pct >= 0 ? '+' : ''}${selected.delta_daily_pct.toFixed(2)} 个百分点，${selected.days} 日）`}
            </small>
          </label>
        )}
      </div>
    </section>
  );
}

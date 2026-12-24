// free signals: https://194-242-56-10.sslip.io/m/gh
// Utility pages: options risk notes (期权风险透镜) and the research library (研究资料库).
import {useState, useRef} from 'react';
import {BookOpen, ExternalLink, FileText, FlaskConical, ShieldCheck, TriangleAlert, Upload} from 'lucide-react';
import {type Any, fmt, date, day, tone, api, useData, Pill, Empty} from './shared';

// datetime-local values are wall-clock text; these read and write them as New York time.
export const nyParts = (t: number) =>
  Object.fromEntries(
    new Intl.DateTimeFormat('en-CA', {
      timeZone: 'America/New_York',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    })
      .formatToParts(new Date(t))
      .map(x => [x.type, x.value]),
  );
export const nyNow = () => {
  const p = nyParts(Date.now());
  return `${p.year}-${p.month}-${p.day}T${p.hour === '24' ? '00' : p.hour}:${p.minute}`;
};
export const nyToIso = (local: string) => {
  const wall = Date.parse(local + ':00Z');
  const offset = (t: number) => {
    const p = nyParts(t);
    return Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour % 24, +p.minute) - Math.floor(t / 60000) * 60000;
  };
  return new Date(wall - offset(wall - offset(wall))).toISOString();
};
export function Options({notify}: Any) {
  const data = useData('/options');
  const [gamma, setGamma] = useState('unknown');
  const [asof, setAsof] = useState(nyNow);
  const [source, setSource] = useState('');
  const [note, setNote] = useState('');
  const [event, setEvent] = useState(false);
  const [error, setError] = useState('');
  const save = async () => {
    setError('');
    try {
      await api('/options', {gamma, asof: nyToIso(asof), source, note, event_risk: event});
      data.refresh();
      notify('已保存观察记录，不会自动改变策略或仓位');
    } catch (e: any) {
      setError(e.message);
    }
  };
  return (
    <>
      <div className="notice">
        <TriangleAlert size={18} />
        <span>
          参考网页是 2026-11-18/19 基准的情景推演。这里保留风险研究框架；没有可靠实时期权链时，不推算或虚构当前
          GEX、Vanna、Charm。
        </span>
      </div>
      <div className="options-grid">
        {[
          ['Gamma 环境', '负 Gamma 可能放大价格波动，正 Gamma 也不是价格支撑保证。', 'GAMMA REGIME'],
          ['到期日与事件', 'OPEX、财报和宏观事件前，检查跳空、波动与流动性风险。', 'EVENT RISK'],
          ['隐含波动率结构', '观察期限结构、偏斜与现货价格；不同来源、模型口径不可直接混用。', 'VOLATILITY'],
        ].map(([name, desc, tag]) => (
          <section className="panel option-card" key={name}>
            <span className="eyebrow">{tag}</span>
            <h2>{name}</h2>
            <div className="no-data">
              — <Pill>实时数据未接入</Pill>
            </div>
            <p>{desc}</p>
          </section>
        ))}
      </div>
      <div className="two-columns">
        <section className="panel padded">
          <h2>手动记录 · 只作为研究背景</h2>
          <div className="form-grid two">
            <label>
              观察时间（纽约）
              <input type="datetime-local" value={asof} onChange={e => setAsof(e.target.value)} />
            </label>
            <label>
              Gamma 状态
              <select value={gamma} onChange={e => setGamma(e.target.value)}>
                <option value="unknown">无法确认</option>
                <option value="negative">负 Gamma</option>
                <option value="positive">正 Gamma</option>
              </select>
            </label>
          </div>
          <label>
            来源 / 链接
            <input placeholder="填写原始数据提供方与口径" value={source} onChange={e => setSource(e.target.value)} />
          </label>
          <label>
            观察笔记
            <textarea
              rows={4}
              value={note}
              onChange={e => setNote(e.target.value)}
              placeholder="事实、假设、可证伪条件；避免用持仓量直接推断做市商方向"
            />
          </label>
          <label className="checkbox">
            <input type="checkbox" checked={event} onChange={e => setEvent(e.target.checked)} />
            近期有财报 / OPEX / 宏观事件需复核
          </label>
          <button className="button primary" onClick={save}>
            保存研究记录
          </button>
          {error && <p className="red">{error}</p>}
        </section>
        <section className="panel padded">
          <div className="panel-title no-pad">
            <h2>当前记录</h2>
            <Pill tone="amber">{data.data?.stale ? '未记录 / 已超过 24h' : '手动录入'}</Pill>
          </div>
          {data.data?.snapshot ? (
            <>
              <h3>
                {data.data.snapshot.gamma === 'negative'
                  ? '负 Gamma'
                  : data.data.snapshot.gamma === 'positive'
                    ? '正 Gamma'
                    : '状态未知'}
              </h3>
              <p>{data.data.snapshot.note || '无补充笔记'}</p>
              <p className="subtle">
                来源：{data.data.snapshot.source}
                <br />
                时间：{date(data.data.snapshot.asof)} ET
                <br />
                事件提示：{data.data.snapshot.event_risk ? '需要复核' : '未标记'}
              </p>
            </>
          ) : (
            <Empty text="未录入，不代表低风险" />
          )}
          <div className="method-note">
            <ShieldCheck size={18} />
            <p>
              本版不提供期权订单、裸卖或短期合约建议。期权风险记录不参与回测收益计算；需要带时间戳的历史数据才能检验过滤效果。
            </p>
          </div>
          <a
            className="button ghost"
            href="https://sites.google.com/view/fupeng715/full-page-embed"
            target="_blank"
            rel="noreferrer"
          >
            <ExternalLink size={15} />
            查看参考网站
          </a>
        </section>
      </div>
    </>
  );
}
export function Library({notify, strategies}: Any) {
  const data = useData('/documents');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const input = useRef<HTMLInputElement>(null);
  const upload = async (files: FileList | null) => {
    if (!files) return;
    setBusy(true);
    setError('');
    try {
      for (const f of Array.from(files)) {
        if (f.size > 500000) throw new Error('单个文件最多 500 KB');
        await api('/documents', {name: f.name, content: await f.text()});
      }
      data.refresh();
      notify('已入库，状态为待规则化；不会直接执行上传代码');
    } catch (e: any) {
      setError(e.message);
    } finally {
      setBusy(false);
      if (input.current) input.current.value = '';
    }
  };
  return (
    <>
      <div className="strategy-cards">
        {strategies.map((s: Any, i: number) => (
          <section className="panel padded" key={s.id}>
            <span className="plate">
              STRAT-{String(i + 1).padStart(2, '0')} · {s.tag}
            </span>
            <h2>{s.name}</h2>
            <p>{s.description}</p>
            <div className="card-bottom">
              <Pill tone="amber">研究基线 · 未判优</Pill>
              <FlaskConical size={16} />
            </div>
          </section>
        ))}
      </div>
      <section className="panel">
        <div className="panel-title">
          <h2>
            <BookOpen size={16} />
            你的策略资料
          </h2>
          <Pill>本地保存</Pill>
        </div>
        <input
          ref={input}
          type="file"
          multiple
          accept=".txt,.md,.pine,.json,.csv"
          hidden
          onChange={e => upload(e.target.files)}
        />
        <button className="upload-zone" disabled={busy} onClick={() => input.current?.click()}>
          <Upload size={26} />
          <h3>{busy ? '正在保存…' : '导入你的策略文档'}</h3>
          <p>支持 TXT / Markdown / Pine / JSON / CSV · 单文件 500 KB</p>
          <small>仅保存原文，不执行代码。</small>
        </button>
        {error && <div className="notice error">{error}</div>}
        {data.data?.length > 0 && (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>文档</th>
                  <th>状态</th>
                  <th>导入时间</th>
                  <th>字符数</th>
                </tr>
              </thead>
              <tbody>
                {data.data.map((d: Any) => (
                  <tr key={d.id}>
                    <td>
                      <FileText size={14} /> {d.name}
                    </td>
                    <td>
                      <Pill tone="amber">{d.status}</Pill>
                    </td>
                    <td>{date(d.created)}</td>
                    <td>{fmt(d.size, 0)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <div className="panel-foot">
          评估流程：规则明确化 → 检查未来函数 / 重绘 → 统一成本回测 → 留出验证 → 前向模拟。文档入库不等于已接入策略。
        </div>
      </section>
      <div className="notice">
        <ShieldCheck size={18} />
        <span>
          择优标准：足够样本下的样本外收益、最大回撤、盈亏因子、成本敏感性和跨市场稳定性。高胜率不等于低风险，也不等于长期盈利。
        </span>
      </div>
    </>
  );
}

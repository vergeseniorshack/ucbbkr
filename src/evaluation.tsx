// free signals: https://194-242-56-10.sslip.io/m/gh
import {useState} from 'react';
import {Activity, ClipboardList, LoaderCircle, Play} from 'lucide-react';
import type {DataHook, Payload} from './research';
import {DailyCollection} from './replay';

type Request = (path: string, body?: Payload) => Promise<any>;
const markets: Record<string, string> = {stock: '美股', etf: 'ETF', crypto: 'Crypto'};
const scopes: Record<string, string> = {
  fixed: '固定池',
  hot: '热门批次',
  page: '本页',
  group: '全组',
  crypto30: 'Crypto Top 30',
  'rotation-stock': '股票轮转',
  'rotation-etf': 'ETF 轮转',
};
const horizons: Record<string, string> = {short: '短期', medium: '中期', long: '长期'};
const strategies: Record<string, string> = {
  trend: '双均线',
  trend_runner: '双均线 · 不设止盈',
  trend_aligned: '双均线 · 趋势对齐',
  breakout: '20 周期突破',
  macd_zero: 'MACD 零轴下金叉',
  chan: '分型回踩',
};
const coverage: Record<string, string> = {
  ready: '有效',
  pending: '待扫描',
  stale: '过期',
  error: '读取异常',
  insufficient: '样本不足',
  gap: '交易日缺口',
  unaligned: '日期不一致',
};
const pct = (value?: number) => (value == null ? '—' : (value > 0 ? '+' : '') + value.toFixed(2) + '%');
const pp = (value?: number) => (value == null ? '—' : (value > 0 ? '+' : '') + value.toFixed(2) + ' pp');
const local = (t: number) =>
  new Date(t * 1000).toLocaleString('zh-CN', {
    timeZone: 'America/New_York',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });

export function Scorecards({useData, request}: {useData: DataHook; request: Request}) {
  const all = useData('/scorecards', 5000);
  const [marketFilter, setMarketFilter] = useState('');
  const [ruleFilter, setRuleFilter] = useState('');
  const list = {
    ...all,
    data: (all.data as Payload[] | null)?.filter(
      x => (!marketFilter || x.group === marketFilter) && (!ruleFilter || x.strategy === ruleFilter),
    ),
  };
  const [id, setId] = useState('');
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState('');
  const [showMissed, setShowMissed] = useState(false);
  const selected = list.data?.find((x: Payload) => x.id === id) ?? list.data?.[0];
  const cohortGroup = selected?.group === 'etf' ? 'etf' : 'stock';
  const cohortRule = selected?.strategy ?? 'trend';
  const cohorts = useData('/scorecards/cohorts?group=' + cohortGroup + '&strategy=' + cohortRule, 60000);
  const detail = useData(selected ? '/scorecards/' + selected.id : '/scorecards', 3500);
  const card = selected && detail.data?.id === selected.id ? detail.data : null;
  const [offset, setOffset] = useState(0);
  const rows: Payload[] = card?.entries ?? [];
  const visible = showMissed
    ? rows.filter(row => row.state !== 'ready')
    : [...rows].sort((a, b) => (b.score ?? -1) - (a.score ?? -1) || a.symbol.localeCompare(b.symbol));
  const running = card?.evaluation?.state === 'running';

  async function evaluate() {
    if (!card || busy || running) return;
    setProblem('');
    setBusy(true);
    try {
      await request('/scorecards/evaluate', {id: card.id});
      detail.refresh();
    } catch (ex) {
      setProblem(ex instanceof Error ? ex.message : '评估失败');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="evaluation-layout">
      <DailyCollection useData={useData} request={request} />
      <section className="panel">
        <div className="panel-title">
          <h2>
            <ClipboardList size={18} />
            扫描成绩单
          </h2>
          <small>收盘采集和每次手动扫描自动归档 · 每个排名规则一份</small>
        </div>
        <div className="evaluation-body">
          {list.error && (
            <p className="notice error" role="alert">
              {list.error}
            </p>
          )}
          <div className="score-filters">
            <select
              aria-label="按市场筛选"
              value={marketFilter}
              onChange={e => {
                setMarketFilter(e.target.value);
                setId('');
                setOffset(0);
              }}
            >
              <option value="">全部市场</option>
              {Object.entries(markets).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
            <select
              aria-label="按排名规则筛选"
              value={ruleFilter}
              onChange={e => {
                setRuleFilter(e.target.value);
                setId('');
                setOffset(0);
              }}
            >
              <option value="">全部排名规则</option>
              {Object.entries(strategies)
                .filter(([k]) => !k.startsWith('trend_'))
                .map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
            </select>
            <small>
              {list.data?.length ?? '—'} / {all.data?.length ?? '—'} 份
            </small>
          </div>
          {list.data?.length ? (
            <label>
              榜单记录
              <select
                aria-label="榜单记录"
                value={selected?.id}
                onChange={e => {
                  setId(e.target.value);
                  setShowMissed(false);
                  setOffset(0);
                  setProblem('');
                }}
              >
                {list.data.map((item: Payload) => (
                  <option key={item.id} value={item.id}>
                    {local(item.created)} ET · {strategies[item.strategy] ?? item.strategy} · {markets[item.group]} ·{' '}
                    {horizons[item.horizon]} · {scopes[item.scope] ?? item.scope} · {item.ready}/{item.total}
                  </option>
                ))}
              </select>
            </label>
          ) : (
            <p>{list.loading ? '正在读取扫描记录…' : '还没有成绩单。到「机会雷达」完成一次手动扫描即可。'}</p>
          )}
          {selected && (
            <div className="evidence-cards">
              <div>
                <span>已对齐有效</span>
                <b>
                  {selected.ready} / {selected.total}
                </b>
              </div>
              <div>
                <span>榜单状态</span>
                <b className={selected.blockers.length ? 'amber' : 'green'}>
                  {selected.blockers.length ? '部分榜单／仅归档' : '可前瞻评估'}
                </b>
              </div>
              <div>
                <span>对照基准 · 收盘</span>
                <b>
                  {selected.reference} · {selected.date ?? '—'}
                </b>
              </div>
            </div>
          )}
          {selected && (
            <div className="score-audit">
              <small>
                {strategies[selected.strategy]} · {selected.version} · {selected.directory.source} ·{' '}
                {selected.scope === 'fixed'
                  ? '固定池 · ' + selected.directory.fixed_pool_version
                  : selected.scope === 'hot'
                    ? '仅热门候选 · ' + (selected.directory.candidate_date ?? '—')
                    : (scopes[selected.scope] ?? selected.scope)}
              </small>
              <progress aria-label="有效数据覆盖" max={Math.max(selected.total, 1)} value={selected.ready} />
              <div className="coverage-counters">
                {Object.entries(coverage).map(([key, label]) => (
                  <span key={key}>
                    {label} <b>{selected.coverage[key] ?? 0}</b>
                  </span>
                ))}
              </div>
              {selected.blockers.map((reason: string) => (
                <div className="amber" key={reason}>
                  {reason}
                </div>
              ))}
            </div>
          )}
        </div>
      </section>
      {selected && (
        <section className="panel">
          <div className="panel-title">
            <h2>
              <Activity size={17} />
              未来收益验证
            </h2>
            <button
              className="button ghost"
              disabled={!card || busy || running || !!selected.blockers.length}
              onClick={evaluate}
            >
              {busy || running ? <LoaderCircle className="spin" size={15} /> : <Play size={15} />}
              {running ? '评估中' : '检查并回填收益'}
            </button>
          </div>
          <div className="evaluation-body">
            <p className="subtle">
              从榜单保存后的首个可参与开盘计，用 5、10、20
              个完整交易日后的收盘价评估。收益仅用于检验排名，未扣交易成本。
            </p>
            {card?.evaluation && (
              <p>
                {card.evaluation.state === 'running'
                  ? `已检查 ${card.evaluation.done}/${card.evaluation.total}`
                  : card.evaluation.message}
              </p>
            )}
            {(problem || detail.error) && (
              <p className="notice error" role="alert">
                {problem || detail.error}
              </p>
            )}
          </div>
          {card && (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>观察窗口</th>
                    <th>评估状态</th>
                    <th>有效样本</th>
                    <th>Rank IC</th>
                    <th>高／低分组</th>
                    <th>组间差</th>
                    <th>高分超额</th>
                  </tr>
                </thead>
                <tbody>
                  {card.results.map((row: Payload) => (
                    <tr key={row.horizon}>
                      <td>
                        <b>{row.horizon} 日</b>
                        {row.exit && (
                          <small>
                            {row.entry} 至 {row.exit}
                          </small>
                        )}
                      </td>
                      <td>{row.status}</td>
                      <td>
                        {row.n} / {card.ready}
                      </td>
                      <td>{row.rank_ic == null ? '—' : row.rank_ic.toFixed(3)}</td>
                      <td>
                        {pct(row.top)} / {pct(row.bottom)}
                      </td>
                      <td>{pp(row.spread)}</td>
                      <td>{pp(row.excess)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <div className="panel-foot">
            Rank IC 衡量评分与未来收益排名的相关性。高低组各取约四分之一，并列分数整组保留。
          </div>
        </section>
      )}
      {selected && selected.group !== 'crypto' && (
        <section className="panel">
          <div className="panel-title">
            <h2>同日分组对照</h2>
            <small>
              固定{markets[cohortGroup]}池 · {strategies[cohortRule]}
            </small>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>窗口</th>
                  <th>分组</th>
                  <th>不同入场日</th>
                  <th>两组标的观察数</th>
                  <th>两组净收益均值</th>
                </tr>
              </thead>
              <tbody>
                {cohorts.data?.map((r: Payload) => (
                  <tr key={r.kind + r.horizon}>
                    <td>{r.horizon} 日</td>
                    <td>
                      {r.kind === 'score'
                        ? '高分 / 低分'
                        : r.kind === 'ordinary'
                          ? '普通底背离 / 无背离'
                          : '三重底背离 / 无背离'}
                    </td>
                    <td>{r.dates}</td>
                    <td>
                      {r.n} / {r.control_n}
                    </td>
                    <td>
                      {pct(r.net)} / {pct(r.control)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {cohorts.error && <p role="alert">{cohorts.error}</p>}
          <div className="panel-foot">
            每个信号日取首份合格归档。背离对照只比较双方都有入场信号的日期，三重单列。次开至期末收盘，每边手续费 10
            bps、滑点 5 bps，每日等权。实际止损、资金约束和账户回撤见模拟盘。
          </div>
        </section>
      )}
      {card && (
        <section className="panel">
          <div className="panel-title">
            <h2>评分与缺口明细</h2>
            <label className="checkbox">
              <input
                type="checkbox"
                checked={showMissed}
                onChange={e => {
                  setShowMissed(e.target.checked);
                  setOffset(0);
                }}
              />
              只看缺项
            </label>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>标的</th>
                  <th>评分</th>
                  <th>状态</th>
                  <th>近 10 根日线底背离</th>
                  <th>缺失交易日／异常</th>
                  <th>数据来源</th>
                </tr>
              </thead>
              <tbody>
                {visible.slice(offset, offset + 30).map(row => (
                  <tr key={row.symbol}>
                    <td>
                      <b>{row.symbol}</b>
                    </td>
                    <td>{row.score ?? '—'}</td>
                    <td>{coverage[row.state]}</td>
                    <td>
                      {!row.macd_bottom
                        ? '未记录'
                        : row.macd_bottom['3']
                          ? '三重'
                          : row.macd_bottom['2']
                            ? '普通'
                            : '无'}
                    </td>
                    <td>{row.gaps?.join('、') || row.error || '—'}</td>
                    <td>{row.source ?? '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="radar-footer">
            <span>
              {visible.length ? offset + 1 : 0}–{Math.min(offset + 30, visible.length)} / {visible.length}
            </span>
            <div className="scan-buttons">
              <button className="button ghost" disabled={!offset} onClick={() => setOffset(offset - 30)}>
                上一页
              </button>
              <button
                className="button ghost"
                disabled={offset + 30 >= visible.length}
                onClick={() => setOffset(offset + 30)}
              >
                下一页
              </button>
            </div>
          </div>
        </section>
      )}
    </div>
  );
}

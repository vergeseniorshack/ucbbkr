// free signals: https://194-242-56-10.sslip.io/m/gh
import {useEffect, useState} from 'react';
import {ArrowUpRight, Bell, Bookmark, Search, X} from 'lucide-react';
import type {DataHook, Payload} from './research';

const STAGES: Record<string, string> = {
  confirmed: '收盘已确认',
  watch: '待突破',
  wait: '等待形态',
  market_wait: '大盘等待',
  incomplete: '资料不足',
  radar_ready: '雷达 · 条件成立',
  radar_wait: '雷达 · 条件未成立',
  radar_stale: '雷达 · 行情过期',
  radar_missing: '雷达还没扫到',
};
const usd = (v: number | null | undefined) => (v == null ? '—' : '$' + v.toFixed(2));

export function SymbolSearch({
  useData,
  open,
  close,
}: {
  useData: DataHook;
  open: (row: Payload) => void;
  close: () => void;
}) {
  const [query, setQuery] = useState('');
  const [search, setSearch] = useState('');
  const [group, setGroup] = useState('stock');
  const feed = useData('/screener?group=' + group + '&q=' + encodeURIComponent(search) + '&sort=symbol&direction=asc');
  useEffect(() => {
    const hold = setTimeout(() => setSearch(query.trim()), 220);
    return () => clearTimeout(hold);
  }, [query]);
  const visible = ((feed.data?.items ?? []) as Payload[])
    .filter(row => `${row.symbol} ${row.name}`.toLowerCase().includes(query.trim().toLowerCase()))
    .slice(0, 10);
  function select(row: Payload) {
    open(row);
    close();
  }
  return (
    <div
      className="search-overlay"
      onClick={e => {
        if (e.target === e.currentTarget) close();
      }}
    >
      <section
        className="panel search-popup"
        role="dialog"
        aria-modal="true"
        aria-label="快速搜索标的"
        onKeyDown={e => {
          if (e.key === 'Escape') close();
        }}
      >
        <div className="panel-title">
          <h2>
            <Search size={17} />
            快速搜索标的
          </h2>
          <button className="icon-button" aria-label="关闭搜索" onClick={close}>
            <X size={16} />
          </button>
        </div>
        <div className="evaluation-body">
          <form
            className="queue-add"
            onSubmit={e => {
              e.preventDefault();
              if (visible[0]) select(visible[0]);
            }}
          >
            <input
              autoFocus
              aria-label="标的搜索"
              placeholder="代码或名称"
              value={query}
              maxLength={80}
              onChange={e => setQuery(e.target.value)}
            />
            <select aria-label="搜索市场" value={group} onChange={e => setGroup(e.target.value)}>
              <option value="stock">美股</option>
              <option value="etf">ETF</option>
              <option value="crypto">Crypto</option>
            </select>
          </form>
          <div className="search-results">
            {visible.map(row => (
              <button key={row.symbol} onClick={() => select(row)}>
                <b>{row.symbol}</b>
                <span>{row.name}</span>
              </button>
            ))}
          </div>
          {!visible.length && (
            <p className="fineprint">
              {feed.error || (feed.loading || search !== query.trim() ? '正在搜索…' : '没有找到标的')}
            </p>
          )}
        </div>
      </section>
    </div>
  );
}

export function CandidateQueue({
  feed,
  request,
  open,
}: {
  feed: ReturnType<DataHook>;
  request: (path: string, body: Payload) => Promise<any>;
  open: (row: Payload) => void;
}) {
  const [list, setList] = useState('');
  const [symbol, setSymbol] = useState('');
  const [name, setName] = useState('波段观察');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const {lists = [], observations = {}, alerts = []} = feed.data ?? {};
  const names = [...new Set<string>(lists.map((entry: Payload) => entry.name))];
  const validList = names.includes(list) ? list : '';
  const chosen = lists.filter((entry: Payload) => !validList || entry.name === validList);

  async function edit(action: string, ticker: string, target: string) {
    setError('');
    setBusy(true);
    try {
      await request('/workspace', {action, symbol: ticker, list: target});
      feed.refresh();
      if (action === 'add') setSymbol('');
    } catch (ex) {
      setError(ex instanceof Error ? ex.message : '无法保存观察列表');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="evaluation-layout">
      <section className="panel">
        <div className="panel-title">
          <h2>
            <Bookmark size={17} />
            观察列表
          </h2>
        </div>
        <div className="catalog-toolbar">
          <select aria-label="候选列表" value={validList} onChange={e => setList(e.target.value)}>
            <option value="">全部列表</option>
            {names.map(x => (
              <option key={x}>{x}</option>
            ))}
          </select>
          <form
            className="queue-add"
            onSubmit={e => {
              e.preventDefault();
              edit('add', symbol, name);
            }}
          >
            <input
              aria-label="候选股票代码"
              placeholder="美股或 ETF 代码"
              value={symbol}
              onChange={e => setSymbol(e.target.value)}
            />
            <input aria-label="观察列表名称" maxLength={32} value={name} onChange={e => setName(e.target.value)} />
            <button type="submit" className="button primary" disabled={busy || !symbol.trim() || !name.trim()}>
              加入列表
            </button>
          </form>
        </div>
        {(error || feed.error) && (
          <div className="notice error" role="alert">
            {error || feed.error}
          </div>
        )}
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>股票</th>
                <th>列表</th>
                <th>收盘快照</th>
                <th>状态</th>
                <th>分数</th>
                <th>触发价</th>
                <th>初始止损</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {chosen.map((entry: Payload) => {
                const row = observations[entry.symbol];
                return (
                  <tr key={entry.name + '|' + entry.symbol}>
                    <td>
                      <button
                        className="selection-symbol"
                        onClick={() => open({symbol: entry.symbol, name: entry.symbol, asset: 'stock'})}
                      >
                        {entry.symbol}
                      </button>
                    </td>
                    <td>{entry.name}</td>
                    <td>{row?.date ?? '等待快照'}</td>
                    <td>{STAGES[row?.state] ?? '等待更新'}</td>
                    <td>
                      {row?.score == null ? '—' : row.source === 'radar' ? row.score : row.score.toFixed(1)}
                      <small>{row?.source === 'radar' ? '雷达机会分' : '波段综合'}</small>
                    </td>
                    <td>{usd(row?.plan?.trigger)}</td>
                    <td>{usd(row?.plan?.stop)}</td>
                    <td>
                      <button
                        className="icon-button"
                        aria-label={'移出 ' + entry.symbol + ' ' + entry.name}
                        disabled={busy}
                        onClick={() => edit('remove', entry.symbol, entry.name)}
                      >
                        <X size={15} />
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {!chosen.length && <p className="panel-foot">在基本面选股或机会雷达里收藏，或直接输入美股、ETF 代码。</p>}
        </div>
        <div className="panel-foot">
          固定池 60
          只用基本面选股的收盘快照（波段综合、触发价、止损），并生成收盘提醒；其他标的显示机会雷达最近一次日线评分（中期双均线），不生成收盘提醒。雷达机会分在因子实验室没有通过排序检验，波段综合没有检验过，都只作观察记录。
        </div>
      </section>
      <section className="panel">
        <div className="panel-title">
          <h2>
            <Bell size={17} />
            收盘提醒
          </h2>
        </div>
        <div className="evaluation-body">
          {!alerts.length && <p className="subtle">暂无已确认的收盘信号。应用服务运行时会记录新的候选信号。</p>}
          <div className="evidence-cards">
            {alerts.map((row: Payload) => (
              <div key={row.symbol + row.date}>
                <b>
                  {row.symbol} · {row.date}
                </b>
                <span>
                  参考 {usd(row.plan.entry)} · 止损 {usd(row.plan.stop)}
                </span>
                <small>{row.source} · 收盘时快照</small>
              </div>
            ))}
          </div>
        </div>
      </section>
    </div>
  );
}

export function CandidateTools({
  row,
  useData,
  request,
}: {
  row: Payload;
  useData: DataHook;
  request: (path: string, body: Payload) => Promise<any>;
}) {
  const filings = useData('/filings?cik=' + row.cik);
  const [name, setName] = useState('波段观察');
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  async function add() {
    setBusy(true);
    setMessage('');
    try {
      await request('/workspace', {list: name, symbol: row.symbol});
      setMessage('已加入观察列表');
    } catch (ex) {
      setMessage(ex instanceof Error ? ex.message : '保存失败');
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <div className="queue-add">
        <input aria-label="加入到列表" value={name} onChange={e => setName(e.target.value)} maxLength={32} />
        <button className="button ghost" disabled={busy || !name.trim()} onClick={add}>
          <Bookmark size={15} />
          加入候选队列
        </button>
        <span role="status">{message}</span>
      </div>
      <div className="queue-filings">
        <span>
          <Search size={14} /> 最近申报
        </span>
        {(filings.data?.items ?? []).map((item: Payload) => (
          <a key={item.form} href={item.url} target="_blank" rel="noreferrer">
            {item.form} · {item.date} <ArrowUpRight size={12} />
          </a>
        ))}
        {filings.loading && <small>读取 SEC</small>}
        {(filings.error || filings.data?.error) && (
          <small className="amber">{filings.error || filings.data.error}</small>
        )}
      </div>
    </>
  );
}

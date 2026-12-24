// 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
import {useEffect, useRef, useState} from 'react';
import {createChart, LineSeries, HistogramSeries, type UTCTimestamp} from 'lightweight-charts';
import {Activity, Layers, Radio, RefreshCw} from 'lucide-react';
import type {DataHook, Payload} from './research';
import {alpha, easternTime, palette, resultChartOptions} from './theme';
import {BtcOpenStudy} from './research-results';

const number = (v: number | null | undefined, d = 2) =>
  v == null ? '—' : v.toLocaleString('en-US', {minimumFractionDigits: d, maximumFractionDigits: d});
const pct = (v: number | null | undefined) => (v == null ? '—' : (v > 0 ? '+' : '') + number(v) + '%');
const time = (stamp?: number) =>
  stamp
    ? new Date(stamp).toLocaleString('zh-CN', {
        timeZone: 'America/New_York',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
        hour12: false,
      })
    : '—';
const CHECKS: Record<string, string> = {volume: '同刻放量', near: '15 分钟同向', spy: 'SPY 同向', sector: '板块同向'};
const PRODUCTS = ['BTC-USD', 'ETH-USD', 'SOL-USD'];

function UsBoard({
  useData,
  request,
  open,
}: {
  useData: DataHook;
  request: (path: string, body: Payload) => Promise<any>;
  open: (row: Payload) => void;
}) {
  const feed = useData('/flow/us', 4000);
  const snapshot = feed.data?.snapshot;
  const job = feed.data?.job;
  const [sector, setSector] = useState('');
  const [sort, setSort] = useState('rvol');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const rows: Payload[] = snapshot?.rows ?? [];
  const valid = rows.filter(r => r.change != null);
  const totals = [
    valid.filter(r => r.change > 0).length,
    valid.filter(r => r.change === 0).length,
    valid.filter(r => r.change < 0).length,
  ];
  const visible = rows
    .filter(row => !sector || row.sector === sector)
    .sort((a, b) => (b[sort] ?? -Infinity) - (a[sort] ?? -Infinity) || a.symbol.localeCompare(b.symbol));
  async function refresh() {
    setError('');
    setBusy(true);
    try {
      await request('/flow/us', {});
      feed.refresh();
    } catch (ex) {
      setError(ex instanceof Error ? ex.message : '无法更新盘面');
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel">
      <div className="panel-title">
        <h2>
          <Layers size={17} />
          美股板块广度
        </h2>
        <button className="button primary" onClick={refresh} disabled={busy || job?.state === 'running'}>
          <RefreshCw size={15} />
          {job?.state === 'running' ? '读取中' : '更新 5 分钟盘面'}
        </button>
      </div>
      <div className="evaluation-body">
        {job?.state === 'running' && (
          <div className="scan-job">
            <span>
              {job.done}/{job.total} · {job.current ?? 'SPY'}
            </span>
            <progress max={job.total} value={job.done} />
          </div>
        )}
        {(error || job?.error || feed.error) && (
          <p className="red" role="alert">
            {error || job?.error || feed.error}
          </p>
        )}
        {snapshot ? (
          <>
            <div className="evidence-cards">
              <div>
                <span>涨／平／跌</span>
                <b>{totals.join(' / ')}</b>
                <div className="breadth-bar">
                  {totals.map((count, i) => (
                    <i key={i} className={['up', 'flat', 'down'][i]} style={{flexGrow: count}} />
                  ))}
                </div>
              </div>
              <div>
                <span>标的覆盖</span>
                <b>
                  {valid.length} / {rows.length}
                </b>
                <small>相对量可用 {valid.filter(r => r.rvol != null).length}</small>
              </div>
              <div>
                <span>SPY · 自上一常规盘结束</span>
                <b>{pct(snapshot.benchmark.change)}</b>
                <small>{time(snapshot.asof * 1000)} ET</small>
              </div>
            </div>
            <p className="fineprint">
              {snapshot.source} ·{' '}
              {feed.data?.fresh ? '盘中最近快照' : feed.data?.opened ? '盘中较早的快照' : '最近常规交易时段快照'} ·
              不保证实时
            </p>
            <div className="flow-sectors" aria-label="板块筛选">
              <button aria-pressed={!sector} onClick={() => setSector('')}>
                <b>全池</b>
                <small>{rows.length} 只</small>
              </button>
              {snapshot.sectors.map((item: Payload) => (
                <button key={item.name} aria-pressed={sector === item.name} onClick={() => setSector(item.name)}>
                  <b>{item.name}</b>
                  <strong className={item.change >= 0 ? 'green' : 'red'}>{pct(item.change)}</strong>
                  <small>
                    {item.up} 涨 / {item.down} 跌 · {item.ready}/{item.total}
                  </small>
                </button>
              ))}
            </div>
          </>
        ) : (
          <p className="subtle">更新后比较固定池 60 只股票的盘面。</p>
        )}
      </div>
      {snapshot && (
        <>
          <div className="catalog-toolbar">
            <label>
              排序{' '}
              <select aria-label="盘面排序" value={sort} onChange={e => setSort(e.target.value)}>
                <option value="rvol">同刻相对量</option>
                <option value="change">涨跌幅</option>
                <option value="relative">较 SPY</option>
              </select>
            </label>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>股票</th>
                  <th>板块</th>
                  <th>涨跌</th>
                  <th>同刻相对量</th>
                  <th>较 SPY</th>
                  <th>条件与覆盖</th>
                </tr>
              </thead>
              <tbody>
                {visible.map(row => {
                  const checks = Object.entries(row.checks ?? {}),
                    seen = checks.filter(([, v]) => v != null).length;
                  return (
                    <tr key={row.symbol}>
                      <td>
                        <button
                          className="selection-symbol"
                          onClick={() => open({...row, name: row.symbol, asset: 'stock'})}
                        >
                          {row.symbol}
                        </button>
                      </td>
                      <td>{row.sector}</td>
                      <td>{pct(row.change)}</td>
                      <td>
                        {row.rvol == null ? '—' : number(row.rvol) + '×'}
                        {row.baseline != null && <small>{row.baseline}/20 天</small>}
                      </td>
                      <td>{row.relative == null ? '—' : number(row.relative) + ' pp'}</td>
                      <td>
                        {row.error ? (
                          <small>{row.error}</small>
                        ) : (
                          <details>
                            <summary>
                              {checks.filter(([, v]) => v === true).length}/4 通过 · {4 - seen} 项缺失
                            </summary>
                            <div className="flow-checks">
                              {checks.map(([key, value]) => (
                                <span
                                  key={key}
                                  className={value === true ? 'green' : value === false ? 'red' : 'subtle'}
                                >
                                  {CHECKS[key]} {value === true ? '通过' : value === false ? '未通过' : '缺数据'}
                                </span>
                              ))}
                            </div>
                          </details>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
}

function DeltaChart({bars}: {bars: Payload[]}) {
  const host = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!host.current || !bars.length) return;
    const et = easternTime(true);
    const chart = createChart(
      host.current,
      resultChartOptions({
        timeScale: {timeVisible: true, secondsVisible: false, ...et.timeScale},
        localization: et.localization,
      }),
    );
    const total = chart.addSeries(LineSeries, {color: palette.ice, lineWidth: 2, title: 'CVD'});
    const delta = chart.addSeries(HistogramSeries, {priceScaleId: '', priceLineVisible: false});
    delta.priceScale().applyOptions({scaleMargins: {top: 0.73, bottom: 0}});
    total.setData(bars.map(row => ({time: (row.stamp / 1000) as UTCTimestamp, value: row.cvd})));
    delta.setData(
      bars.map(row => ({
        time: (row.stamp / 1000) as UTCTimestamp,
        value: row.delta,
        color: row.delta >= 0 ? alpha(palette.up, 0.55) : alpha(palette.down, 0.55),
      })),
    );
    chart.timeScale().fitContent();
    return () => chart.remove();
  }, [bars]);
  return <div ref={host} className="flow-chart" aria-label="累计主动成交差和每分钟 Delta" />;
}

function ExecutionCosts({useData, symbol}: {useData: DataHook; symbol: string}) {
  const [size, setSize] = useState(1000);
  const [fee, setFee] = useState(10);
  const feed = useData(`/flow/crypto/costs?symbol=${symbol}&size=${size}&fee_bps=${fee}`, 30000);
  const data = feed.data;
  const latest = data?.latest;
  return (
    <section className="panel">
      <div className="panel-title">
        <h2>Coinbase 盘口成本</h2>
        <small>
          {symbol} · 美国中部时间 · 最近 {data?.lookback_days ?? 30} 天
        </small>
      </div>
      <div className="evaluation-body">
        <div className="form-grid two">
          <label>
            单笔名义金额 / USD
            <select value={size} onChange={e => setSize(Number(e.target.value))}>
              {[100, 1000, 10000].map(n => (
                <option value={n} key={n}>
                  {n.toLocaleString('en-US')}
                </option>
              ))}
            </select>
          </label>
          <label>
            单边假设费率 / bp
            <select value={fee} onChange={e => setFee(Number(e.target.value))}>
              {[0, 5, 10, 15, 30, 60, 100].map(n => (
                <option key={n}>{n}</option>
              ))}
            </select>
          </label>
        </div>
        {feed.error && (
          <p className="red" role="alert">
            {feed.error}
          </p>
        )}
        {data && (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>时段起点 / 方向</th>
                  <th>有效 / 已采 / 应采</th>
                  <th>等待漂移</th>
                  <th>半价差</th>
                  <th>扫档</th>
                  <th>假设手续费</th>
                  <th>总成本</th>
                  <th>总成本 P90</th>
                </tr>
              </thead>
              <tbody>
                {data.rows.map((row: Payload) => (
                  <tr key={`${row.window}-${row.side}`}>
                    <td>
                      {row.window} · {row.side === 'buy' ? '买' : '卖'}
                    </td>
                    <td>
                      {row.complete}/{row.samples}/{row.expected ?? '—'} · {row.dates} 日
                    </td>
                    <td>{number(row.drift_bps)}</td>
                    <td>{number(row.spread_bps)}</td>
                    <td>{number(row.depth_bps)}</td>
                    <td>{number(row.fee_bps)}</td>
                    <td>{number(row.total_bps)}</td>
                    <td>{number(row.p90_bps)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {latest ? (
          <p className="fineprint">
            最近观测 {new Date(latest.arrival_at).toLocaleString('zh-CN', {timeZone: 'America/Chicago', hour12: false})}{' '}
            CT · 两次报价间隔 {((latest.arrival_at - latest.decision_at) / 1000).toFixed(1)} 秒。
          </p>
        ) : (
          <p className="fineprint">
            等待美股交易日的 07:30–09:30 CT 盘口观测。服务在线时每 5 分钟取样，旧 K 线无法补出历史价差。
          </p>
        )}
        <p className="fineprint">
          成本单位为 bp，各项为有效样本中位数。按后一次盘口自最优价逐档估算，前 12
          档不足的样本只计入采样数。结果为报价估算，手续费采用上方设定。
        </p>
      </div>
    </section>
  );
}

function CryptoBoard({useData, request}: {useData: DataHook; request: (path: string, body: Payload) => Promise<any>}) {
  const feed = useData('/flow/crypto', 3500);
  const [symbol, setSymbol] = useState('BTC-USD');
  const [error, setError] = useState('');
  const data = feed.data;
  const spot = data?.healthy ? data.spot?.products?.[symbol] : null;
  const current = spot?.active;
  const list: Payload[] = spot?.minutes ?? [];
  const book = spot?.book;
  const perp = data?.perp?.stale ? null : data?.perp?.items?.[symbol];
  const last = list.at(-1);
  const maxLevel = Math.max(1, ...(spot?.profile ?? []).map((v: number[]) => Math.abs(v[1])));
  async function start() {
    setError('');
    try {
      await request('/flow/crypto', {});
      feed.refresh();
    } catch (ex) {
      setError(ex instanceof Error ? ex.message : '启动失败');
    }
  }
  const board = (
    <section className="panel">
      <div className="panel-title">
        <h2>
          <Radio size={17} />
          Crypto 逐笔与盘口
        </h2>
        <button
          className="button primary"
          disabled={(data?.healthy && data?.perp?.collecting) || data?.state === 'connecting'}
          onClick={start}
        >
          <Activity size={15} />
          {data?.healthy ? (data?.perp?.collecting ? '正在采集' : '开启永续 OI') : '开始后台采集'}
        </button>
      </div>
      <div className="evaluation-body">
        <div className="mini-segments" aria-label="Crypto 标的">
          {PRODUCTS.map(id => (
            <button
              key={id}
              aria-pressed={symbol === id}
              className={symbol === id ? 'active' : ''}
              onClick={() => setSymbol(id)}
            >
              {id}
            </button>
          ))}
        </div>
        {(error || feed.error) && (
          <p className="red" role="alert">
            {error || feed.error}
          </p>
        )}
        <div className="evidence-cards">
          <div>
            <span>Coinbase 现货 · 主动成交差</span>
            <b>{number(current?.delta, 0)} USD</b>
            <small>当前分钟 · {time(spot?.at)} ET</small>
          </div>
          <div>
            <span>已完成分钟 CVD</span>
            <b>{number(last?.cvd, 0)} USD</b>
            <small>
              {list.length} 根 · Delta Z {number(spot?.deltaZ)} · 断点 {spot?.gaps ?? '—'}
            </small>
          </div>
          <div>
            <span>Kraken 永续 · OI</span>
            <b>{number(perp?.oi)}</b>
            <small>
              {perp?.symbol ?? '等待报价'} · {time(perp?.at ? perp.at * 1000 : undefined)} ET
            </small>
          </div>
          <div>
            <span>永续 15 分钟 · 价格 / OI</span>
            <b>
              {pct(perp?.price_change)} / {pct(perp?.oi_change)}
            </b>
            <small>
              {perp?.price_change == null
                ? '等待同源参考快照'
                : `价格${perp.price_change >= 0 ? '上升' : '下降'} · OI ${perp.oi_change >= 0 ? '增加' : '下降'}`}
            </small>
          </div>
        </div>
        {!spot && (
          <p className="subtle">
            {data?.state === 'idle' ? '开始采集后会保存连续、已完成的分钟数据。' : `现货连接 ${data?.state ?? '等待'}`}
          </p>
        )}
        {!!list.length && <DeltaChart bars={list} />}
        {spot?.divergence && (
          <p className="fineprint">
            {spot.divergence.kind === 'low' ? '底背离' : '顶背离'} · 拐点 {time(spot.divergence.at)} · 确认{' '}
            {time(spot.divergence.confirmedAt)} ET
          </p>
        )}
        <div className="flow-crypto-grid">
          <div>
            <h3>盘口挂单 · 买卖各前 12 档</h3>
            <p className="fineprint">Coinbase Level 2 · {time(book?.at)} ET</p>
            {book && (
              <div className="flow-book">
                {(['bids', 'asks'] as const).map(side => (
                  <div key={side}>
                    <b className={side === 'bids' ? 'green' : 'red'}>{side === 'bids' ? '买盘' : '卖盘'}</b>
                    {book[side].map(([p, v]: number[]) => (
                      <p key={p}>
                        <span>{number(p)}</span>
                        <span>{number(v, 4)}</span>
                      </p>
                    ))}
                  </div>
                ))}
              </div>
            )}
          </div>
          <div>
            <h3>波段成交 Delta 分布</h3>
            <p className="fineprint">
              {spot?.anchor ? `从已确认拐点 ${time(spot.anchor.at)} 起` : '从最近已完成分钟统计'} · 成交额最大的价位桶{' '}
              {number(spot?.profile?.[0]?.[0])}
            </p>
            {(spot?.profile ?? [])
              .slice(0, 12)
              .sort((a: number[], b: number[]) => b[0] - a[0])
              .map(([p, v]: number[]) => (
                <div className="flow-profile" key={p}>
                  <span>{number(p)}</span>
                  <i className={v >= 0 ? 'up' : 'down'} style={{width: (55 * Math.abs(v)) / maxLevel + '%'}} />
                  <small>{number(v, 0)}</small>
                </div>
              ))}
          </div>
        </div>
      </div>
      <div className="panel-foot">成交差、挂单和永续 OI 分开统计。缺失逐笔后重新累计，数据不会补造。</div>
    </section>
  );
  return (
    <>
      {board}
      <ExecutionCosts useData={useData} symbol={symbol} />
      {symbol === 'BTC-USD' && <BtcOpenStudy useData={useData} />}
    </>
  );
}

export function MarketFlow({
  useData,
  request,
  open,
}: {
  useData: DataHook;
  request: (path: string, body: Payload) => Promise<any>;
  open: (row: Payload) => void;
}) {
  const [market, setMarket] = useState('stock');
  return (
    <div className="evaluation-layout">
      <div className="mini-segments" aria-label="盘面市场">
        <button
          aria-pressed={market === 'stock'}
          className={market === 'stock' ? 'active' : ''}
          onClick={() => setMarket('stock')}
        >
          美股广度
        </button>
        <button
          aria-pressed={market === 'crypto'}
          className={market === 'crypto' ? 'active' : ''}
          onClick={() => setMarket('crypto')}
        >
          Crypto 订单流
        </button>
      </div>
      {market === 'stock' ? (
        <UsBoard useData={useData} request={request} open={open} />
      ) : (
        <CryptoBoard useData={useData} request={request} />
      )}
    </div>
  );
}

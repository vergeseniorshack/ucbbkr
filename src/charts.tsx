// 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
// Price chart with studies, range band and footprint; the equity chart for results.
import React, {useState, useEffect, useRef} from 'react';
import {
  createChart,
  CandlestickSeries,
  BarSeries,
  LineSeries,
  HistogramSeries,
  AreaSeries,
  createSeriesMarkers,
  type UTCTimestamp,
} from 'lightweight-charts';
import {alpha, chartOptions, easternTime, palette, resultChartOptions} from './theme';
import {attachFootprint, compact, type FpInfo} from './footprint';
import {bollinger, density, divergences, gmma, macd, rsi, stage, type Bar} from './indicators';
import {type Any, fmt, date, day} from './shared';

// Chart studies from piecioshka/tradingview-pine-scripts; computed in the browser on completed bars only.
export const STUDIES = [
  ['stage', '阶段', 'K 线按阶段着色：1 筑底 · 2 多头 · 3 转弱 · 4 空头；按当前图表周期计算'],
  ['range', '区间带', '仅日线 · 当天最高 / 最低价的 80% 概率区间，从当天开盘价起算；只作参考，不参与信号或成交'],
  ['bb', '布林带', '20 · 2σ 均值回归通道'],
  ['gmma', 'GMMA', '顾比 6 短 + 6 长 EMA'],
  ['density', '吸筹 / 派发', '放量小实体且创 10 根新低 / 新高'],
  [
    'footprint',
    '足迹',
    '成交量足迹 · 各价位的主动卖 × 主动买与右侧可见区间分布；Crypto 有逐笔记录的 K 线为精确值，其余按 1 分钟等更细 K 线估算。放大可看每格数字',
  ],
  ['rsi', 'RSI', '副图 · 14，含常规背离'],
  ['macd', 'MACD', '副图 · 12 / 26 / 9'],
] as const;
export const TIMEFRAMES = [
  ['1h', '1H'],
  ['4h', '4H'],
  ['1d', '1D'],
  ['1w', '1W'],
] as const;
export const tfLabel = (tf?: string) => TIMEFRAMES.find(([id]) => id === tf)?.[1] ?? '—';
// Candle Stage colors: basing amber, advancing green (stretched ice, exhausted violet), fading steel, declining red.
export const STAGE_COLORS: Record<string, string> = {
  '1A': palette.amber,
  '1B': palette.amber,
  '2A': palette.up,
  '2B': palette.up,
  '2C': palette.ice,
  '2D': palette.violet,
  '3A': palette.steel,
  '3B': palette.slate,
  '4A': palette.down,
  '4B': palette.down,
  '4C': palette.copper,
  NA: palette.text,
};
export const stageTone = (id?: string | null) =>
  id ? (({'1': 'gold', '2': 'lime-bg', '3': 'steel', '4': 'red-bg'} as Any)[id[0]] ?? 'steel') : 'steel';

export function RangeLegend({band, daily}: {band: Any; daily: boolean}) {
  if (!daily) return <span className="subtle">区间带仅日线</span>;
  if (!band?.series?.length) return <span className="subtle">区间带 · 历史不足</span>;
  const now = band.today ?? band.next;
  if (!now) return <span className="subtle">区间带 · 当前预测暂不可用</span>;
  const label = band.today ? '今日 · 开盘价' : band.session_open ? '今日 · 前收盘价' : '次日 · 前收盘价';
  const cov = band.today ? band.coverage : band.close_coverage;
  const tip =
    '最高价和最低价各自的 80% 区间。中位数 高 ' +
    fmt(now.hi[1]) +
    ' · 低 ' +
    fmt(now.lo[1]) +
    '。' +
    (band.session_open && !band.today ? '开盘价未到，暂用前收盘价。' : '') +
    (now.vix ? '区间宽度按 ' + now.vix + ' 档的历史误差。' : '') +
    (cov
      ? '同口径近 ' +
        cov.count +
        ' 日实际命中率，高 ' +
        Math.round(100 * cov.high) +
        '%，低 ' +
        Math.round(100 * cov.low) +
        '%。'
      : '') +
    '区间只用于观察。';
  return (
    <span className="range-legend" title={tip}>
      <i className="legend-dot copper-bg" />
      <i className="legend-dot ice" />
      {label}
      <span>
        高 {fmt(now.hi[0])}–{fmt(now.hi[2])}
      </span>
      <span>
        低 {fmt(now.lo[0])}–{fmt(now.lo[2])}
      </span>
      {cov && (
        <span className="subtle">
          命中 {Math.round(100 * cov.high)}% / {Math.round(100 * cov.low)}%
        </span>
      )}
    </span>
  );
}

export const FP_SOURCE: Any = {'1m': '1 分钟', '5m': '5 分钟', '15m': '15 分钟', '1h': '1 小时'};
export const FP_RECORDER: Any = {
  live: '逐笔记录在线',
  connecting: '记录器连接中',
  disconnected: '记录器断开 · 重连中',
  restarting: '记录器重启中',
  feed_error: '记录器数据源异常',
  error: '记录器异常',
  idle: '记录器未启动',
};
// Volume footprint status: how many candles in view are exact (recorded trades) vs estimated, and the hovered candle.
export function FootprintBadge({info, tf, crypto}: {info: FpInfo; tf: string; crypto: boolean}) {
  const digits = info.step > 0 ? Math.max(0, Math.min(8, Math.ceil(-Math.log10(info.step) - 1e-9))) : 2;
  const price = (p: number | null) =>
    p == null ? '—' : p.toLocaleString('en-US', {minimumFractionDigits: digits, maximumFractionDigits: digits});
  const h = info.hover;
  const delta = h ? h.buy - h.sell : 0;
  const cover = h?.bar_volume && !h.forming ? (h.buy + h.sell) / h.bar_volume : null;
  const how = !h
    ? ''
    : h.exact
      ? `逐笔精确 · ${(h.trades ?? 0).toLocaleString('en-US')} 笔`
      : h.source
        ? `${FP_SOURCE[h.source] ?? h.source} K 线 ×${h.subs} 估算${h.adjusted ? ' · 已按小时量校准' : ''}`
        : '无细分数据';
  const rec = info.recorder;
  return (
    <div className="fp-badge" role="status">
      <div>
        <b>足迹</b>
        {info.step > 0 && <span>步长 {price(info.step)}</span>}
        {info.exact > 0 && <span className="green">逐笔精确 {info.exact}</span>}
        {Object.entries(info.approx).map(([s, n]) => (
          <span key={s} className="amber">
            {FP_SOURCE[s] ?? s}估算 {n}
          </span>
        ))}
        {info.empty > 0 && <span className="subtle">无数据 {info.empty}</span>}
        {info.loading ? (
          <span className="subtle">载入中…</span>
        ) : info.pending > 0 ? (
          <span className="subtle">待载入 {info.pending}</span>
        ) : null}
        {crypto && rec?.recorded && (
          <span className={rec.state === 'live' ? 'green' : 'amber'} title={rec.error ?? ''}>
            {FP_RECORDER[rec.state] ?? rec.state}
          </span>
        )}
        {!crypto && (
          <span
            className="subtle"
            title="美股没有免费的带主动方向的逐笔成交；按分钟 K 线的涨跌方向和价格区间分配，并按每小时成交量校准"
          >
            美股为估算
          </span>
        )}
        {info.error && <span className="red">{info.error}</span>}
      </div>
      {h && (
        <div className="fp-hover">
          <span>{['1h', '4h'].includes(tf) ? date(h.time) + ' ET' : day(h.time)}</span>
          <span className={h.exact ? 'green' : 'amber'}>{how}</span>
          <span>买 {compact(h.buy)}</span>
          <span>卖 {compact(h.sell)}</span>
          <span className={delta >= 0 ? 'green' : 'red'}>
            Δ {delta > 0 ? '+' : ''}
            {compact(delta)}
          </span>
          <span>POC {price(h.poc)}</span>
          {cover != null && (
            <span
              className="subtle"
              title="足迹合计 ÷ 这根 K 线的成交量；美股日线差额主要是开盘 / 收盘集合竞价，分钟线里没有"
            >
              占 K 线量 {Math.round(100 * cover)}%
            </span>
          )}
          <span className="subtle">{info.unit}</span>
        </div>
      )}
    </div>
  );
}

export function PriceChart({data, symbol, studies}: {data: Any; symbol: string; studies: string[]}) {
  const ref = useRef<HTMLDivElement>(null);
  const subPanes = ['rsi', 'macd'].filter(x => studies.includes(x));
  const showFp = studies.includes('footprint');
  const [fp, setFp] = useState<FpInfo | null>(null);
  // The chart is rebuilt on every data refresh; keep the user's zoom for the same symbol and timeframe.
  const zoom = useRef<{key: string; from: number; to: number; len: number} | null>(null);
  useEffect(() => {
    if (!ref.current || !data?.bars?.length) return;
    const bars: Bar[] = data.bars;
    const closes = bars.map(b => b.close);
    const forming: Bar | null = data.forming || null;
    const intraday = data.interval === '1h' || data.interval === '4h';
    const et: Any = symbol.endsWith('-USD') && !intraday ? {} : easternTime(intraday);
    const chart = createChart(
      ref.current,
      chartOptions({
        rightPriceScale: {scaleMargins: {top: 0.12, bottom: 0.25}},
        timeScale: {timeVisible: intraday, ...et.timeScale},
        ...(et.localization ? {localization: et.localization} : {}),
        crosshair: {mode: 0},
      }),
    );
    // With the footprint on, thin OHLC bars leave each slot free for the volume-at-price drawing.
    const candles = showFp
      ? chart.addSeries(BarSeries, {upColor: palette.up, downColor: palette.down, thinBars: true})
      : chart.addSeries(CandlestickSeries, {
          upColor: palette.up,
          downColor: palette.down,
          borderVisible: false,
          wickUpColor: palette.up,
          wickDownColor: palette.down,
        });
    // The forming bucket of an aggregated timeframe is drawn hollow-dim and never feeds a study.
    const dim = (b: Bar) => {
      const c = alpha(b.close >= b.open ? palette.up : palette.down, 0.38);
      return {...b, color: c, wickColor: c};
    };
    const staged = studies.includes('stage') ? stage(bars).stage : null;
    // Stage colors: a falling bar of the same stage is drawn at reduced strength, as in the source study.
    const paint = (b: Bar, i: number) => {
      const id = staged?.[i];
      if (!id) return b;
      const c = alpha(STAGE_COLORS[id], b.close >= (bars[i - 1]?.close ?? b.open) ? 0.95 : 0.5);
      return {...b, color: c, wickColor: c, borderColor: c};
    };
    candles.setData([...bars.map(paint), ...(forming ? [dim(forming)] : [])] as any);
    const line = (values: (number | null)[], color: string, options: Any = {}, pane = 0) => {
      const series = chart.addSeries(
        LineSeries,
        {
          color,
          lineWidth: 1,
          priceLineVisible: false,
          lastValueVisible: false,
          crosshairMarkerVisible: false,
          ...options,
        },
        pane,
      );
      series.setData(values.flatMap((v, i) => (v == null ? [] : [{time: bars[i].time as UTCTimestamp, value: v}])));
      return series;
    };
    if (studies.includes('gmma')) {
      const g = gmma(closes);
      g.long.forEach(v => line(v, alpha(palette.copper, 0.5)));
      g.short.forEach(v => line(v, alpha(palette.slate, 0.6)));
    }
    // Range band: per-bar 80% bands of the day's high (copper) and low (ice), outer edge solid, inner dotted.
    const band = studies.includes('range') ? data.range : null;
    if (band?.series?.length) {
      const rows = [...band.series, ...(band.today ? [band.today] : [])];
      const edge = (pick: (r: Any) => number, color: string, style = 0) =>
        chart
          .addSeries(LineSeries, {
            color,
            lineWidth: 1,
            lineStyle: style,
            priceLineVisible: false,
            lastValueVisible: false,
            crosshairMarkerVisible: false,
          })
          .setData(rows.map((r: Any) => ({time: r.time as UTCTimestamp, value: pick(r)})));
      edge(r => r.hi[2], alpha(palette.copper, 0.75));
      edge(r => r.hi[0], alpha(palette.copper, 0.45), 1);
      edge(r => r.lo[0], alpha(palette.ice, 0.75));
      edge(r => r.lo[2], alpha(palette.ice, 0.45), 1);
    }
    if (studies.includes('bb')) {
      const b = bollinger(closes);
      line(b.upper, alpha(palette.violet, 0.8));
      line(b.lower, alpha(palette.violet, 0.8));
      line(b.mid, alpha(palette.violet, 0.45), {lineStyle: 2});
    }
    chart
      .addSeries(LineSeries, {color: palette.ice, lineWidth: 1, priceLineVisible: false, lastValueVisible: false})
      .setData(data.indicators.fast);
    chart
      .addSeries(LineSeries, {color: palette.amber, lineWidth: 1, priceLineVisible: false, lastValueVisible: false})
      .setData(data.indicators.slow);
    const vol = chart.addSeries(HistogramSeries, {
      priceFormat: {type: 'volume'},
      priceScaleId: 'vol',
      lastValueVisible: false,
      priceLineVisible: false,
    });
    vol.priceScale().applyOptions({scaleMargins: {top: 0.85, bottom: 0}});
    vol.setData(
      [...bars, ...(forming ? [forming] : [])].map((b: Any) => ({
        time: b.time,
        value: b.volume,
        color: alpha(b.close >= b.open ? palette.up : palette.down, b === forming ? 0.1 : 0.22),
      })),
    );
    const marks: Any[] = data.pivots.map((p: Any) => ({
      time: p.time,
      position: 'belowBar',
      color: palette.steel,
      shape: 'circle',
      size: 0.5,
      text: '',
    }));
    if (studies.includes('density'))
      density(bars).forEach((v, i) => {
        if (v)
          marks.push(
            v > 0
              ? {time: bars[i].time, position: 'belowBar', color: palette.ice, shape: 'arrowUp', size: 0.9, text: ''}
              : {
                  time: bars[i].time,
                  position: 'aboveBar',
                  color: palette.copper,
                  shape: 'arrowDown',
                  size: 0.9,
                  text: '',
                },
          );
      });
    createSeriesMarkers(candles, marks.sort((x, y) => x.time - y.time) as any);
    if (data.plan) {
      candles.createPriceLine({
        price: data.plan.stop,
        color: palette.down,
        lineWidth: 1,
        lineStyle: 2,
        axisLabelVisible: true,
        title: '参考止损',
      });
      if (data.plan.target != null)
        candles.createPriceLine({
          price: data.plan.target,
          color: palette.up,
          lineWidth: 1,
          lineStyle: 2,
          axisLabelVisible: true,
          title: '参考止盈',
        });
    }
    subPanes.forEach((study, k) => {
      const pane = k + 1;
      if (study === 'rsi') {
        const r = rsi(closes);
        const series = line(
          r,
          palette.textBright,
          {
            lastValueVisible: true,
            priceFormat: {type: 'custom', formatter: (n: number) => n.toFixed(1)},
            autoscaleInfoProvider: () => ({priceRange: {minValue: 0, maxValue: 100}}),
          },
          pane,
        );
        [
          [70, palette.down],
          [50, palette.steel],
          [30, palette.up],
        ].forEach(([level, color]) =>
          series.createPriceLine({
            price: level as number,
            color: alpha(color as string, 0.5),
            lineWidth: 1,
            lineStyle: 2,
            axisLabelVisible: false,
          }),
        );
        const div = divergences(bars, r).flatMap((v, i) =>
          v
            ? [
                v > 0
                  ? {time: bars[i].time, position: 'belowBar', color: palette.up, shape: 'arrowUp', size: 0.8, text: ''}
                  : {
                      time: bars[i].time,
                      position: 'aboveBar',
                      color: palette.down,
                      shape: 'arrowDown',
                      size: 0.8,
                      text: '',
                    },
              ]
            : [],
        );
        createSeriesMarkers(series, div as any);
      } else {
        const m = macd(closes);
        const hist = chart.addSeries(HistogramSeries, {priceLineVisible: false, lastValueVisible: false}, pane);
        hist.setData(
          m.hist.flatMap((v, i) => {
            if (v == null) return [];
            const prev = m.hist[i - 1] ?? v;
            const strong = v >= 0 ? v >= prev : v <= prev;
            return [
              {
                time: bars[i].time as UTCTimestamp,
                value: v,
                color: alpha(v >= 0 ? palette.up : palette.down, strong ? 0.55 : 0.25),
              },
            ];
          }),
        );
        line(m.macd, palette.ice, {}, pane);
        line(m.signal, palette.amber, {lineStyle: 2}, pane);
      }
    });
    // Sub-panes keep ~128 px whatever the breakpoint height of the price pane.
    chart.panes().forEach((pane, k) => pane.setStretchFactor(k ? 1 : 3.4));
    const view = symbol + '|' + (data.tf ?? data.interval),
      total = bars.length + (forming ? 1 : 0),
      kept = zoom.current?.key === view ? zoom.current : null;
    // Following the latest bar: new bars push the window right; looking at history: the same bars stay in view.
    const shift = kept && kept.to >= kept.len - 1 ? total - kept.len : 0;
    chart
      .timeScale()
      .setVisibleLogicalRange(
        kept
          ? {from: kept.from + shift, to: kept.to + shift}
          : {from: Math.max(0, bars.length - 115), to: bars.length + 5},
      );
    const remember = (r: Any | null) => {
      if (r) zoom.current = {key: view, from: r.from, to: r.to, len: total};
    };
    chart.timeScale().subscribeVisibleLogicalRangeChange(remember);
    const stopFp = showFp
      ? attachFootprint(
          chart,
          candles,
          [...bars, ...(forming ? [forming] : [])],
          symbol,
          data.tf ?? data.interval,
          forming?.time ?? null,
          setFp,
        )
      : null;
    return () => {
      stopFp?.();
      chart.remove();
    };
  }, [data, symbol, studies.join()]);
  return (
    <div className="price-chart crt" style={{'--sub': subPanes.length} as React.CSSProperties}>
      <div className="chart-canvas" ref={ref} />
      {showFp && fp && <FootprintBadge info={fp} tf={data?.tf ?? data?.interval} crypto={symbol.endsWith('-USD')} />}
    </div>
  );
}

export function EquityChart({result, split, benchmark}: {result: Any; split?: number; benchmark: boolean}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!ref.current || !result) return;
    const chart = createChart(
      ref.current,
      resultChartOptions({rightPriceScale: {scaleMargins: {top: 0.08, bottom: 0.26}}}),
    );
    const equity = chart.addSeries(AreaSeries, {
      lineColor: palette.amber,
      topColor: alpha(palette.amber, 0.22),
      bottomColor: alpha(palette.amber, 0),
      lineWidth: 2,
    });
    equity.setData(result.equity);
    if (benchmark)
      chart
        .addSeries(LineSeries, {
          color: palette.steel,
          lineWidth: 1,
          lineStyle: 2,
          priceLineVisible: false,
          lastValueVisible: false,
        })
        .setData(result.benchmark);
    let peak = -Infinity;
    const drawdown = result.equity.map((p: Any) => {
      peak = Math.max(peak, p.value);
      return {time: p.time, value: peak > 0 ? 100 * (p.value / peak - 1) : 0, color: alpha(palette.down, 0.32)};
    });
    const dd = chart.addSeries(HistogramSeries, {
      priceScaleId: 'dd',
      priceLineVisible: false,
      lastValueVisible: false,
      priceFormat: {type: 'custom', formatter: (n: number) => n.toFixed(1) + '%'},
    });
    dd.priceScale().applyOptions({scaleMargins: {top: 0.82, bottom: 0}});
    dd.setData(drawdown);
    if (split && result.equity.some((p: Any) => p.time === split))
      createSeriesMarkers(equity, [
        {time: split as UTCTimestamp, position: 'aboveBar', color: palette.ice, shape: 'arrowDown', text: '留出期 ▸'},
      ]);
    chart.timeScale().fitContent();
    return () => chart.remove();
  }, [result, split, benchmark]);
  return <div className="equity-chart crt" ref={ref} />;
}

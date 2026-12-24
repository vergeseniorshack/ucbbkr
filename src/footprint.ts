// Volume footprint overlay for the price chart: per-candle volume at price (aggressive sell x buy) and a
// visible-range volume profile. Data comes from /api/footprint; precision is reported per candle.
import type {
  IChartApi,
  IPrimitivePaneView,
  ISeriesApi,
  ISeriesPrimitive,
  MouseEventParams,
  PrimitivePaneViewZOrder,
  SeriesAttachedParameter,
  SeriesType,
  Time,
} from 'lightweight-charts';
import {alpha, mono, palette} from './theme';

export type FpCandle = {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  levels: [number, number, number][];
  buy: number;
  sell: number;
  poc: number | null;
  source: string | null;
  exact: boolean;
  forming?: boolean;
  bar_volume?: number | null;
  trades?: number;
  subs?: number;
  hours?: number;
  adjusted?: number;
  error?: string;
};
export type FpRecorder = {
  state: string;
  started: number | null;
  recorded: boolean;
  heartbeat: number | null;
  error: string | null;
};
export type FpData = {
  symbol: string;
  tf: string;
  step: number;
  tick: number | null;
  unit: string;
  candles: FpCandle[];
  recorder: FpRecorder | null;
};
/** What the chart badge shows: precision of the candles in view and the candle under the cursor. */
export type FpInfo = {
  step: number;
  unit: string;
  shown: number;
  exact: number;
  approx: Record<string, number>;
  empty: number;
  pending: number;
  loading: boolean;
  error: string;
  recorder: FpRecorder | null;
  hover: FpCandle | null;
};

export const compact = (n: number) => {
  const a = Math.abs(n);
  const s =
    a >= 1e9
      ? (a / 1e9).toFixed(1) + 'B'
      : a >= 1e6
        ? (a / 1e6).toFixed(a >= 1e7 ? 0 : 1) + 'M'
        : a >= 1e3
          ? (a / 1e3).toFixed(a >= 1e4 ? 0 : 1) + 'K'
          : a >= 100
            ? a.toFixed(0)
            : a >= 10
              ? a.toFixed(1)
              : a >= 1
                ? a.toFixed(2)
                : a > 0
                  ? a.toPrecision(2)
                  : '0';
  return (n < 0 ? '-' : '') + s;
};

/** Value area: levels around the point of control holding `share` of the volume. */
export function valueArea(rows: [number, number][], share = 0.7) {
  const sorted = [...rows].sort((a, b) => a[0] - b[0]);
  const total = sorted.reduce((s, r) => s + r[1], 0);
  if (!sorted.length || total <= 0)
    return {poc: null as number | null, lo: null as number | null, hi: null as number | null};
  let p = 0;
  sorted.forEach((r, i) => {
    if (r[1] > sorted[p][1]) p = i;
  });
  let lo = p,
    hi = p,
    got = sorted[p][1];
  while (got < total * share && (lo > 0 || hi < sorted.length - 1)) {
    const down = lo > 0 ? sorted[lo - 1][1] : -1,
      up = hi < sorted.length - 1 ? sorted[hi + 1][1] : -1;
    if (up >= down) {
      hi++;
      got += up;
    } else {
      lo--;
      got += down;
    }
  }
  return {poc: sorted[p][0], lo: sorted[lo][0], hi: sorted[hi][0]};
}

class View implements IPrimitivePaneView {
  constructor(
    private owner: Footprint,
    private z: PrimitivePaneViewZOrder,
  ) {}
  zOrder() {
    return this.z;
  }
  renderer() {
    return {draw: (target: any) => this.owner.draw(target, this.z)};
  }
}

type Row = {k: number; buy: number; sell: number};
const MULTIPLES = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000];
/** Smallest 1-2-5 multiple of the price step whose rows are at least `px` tall. */
const multiple = (rowH: number, px: number) => MULTIPLES.find(m => rowH * m >= px) ?? MULTIPLES[MULTIPLES.length - 1];
/** Levels merged into rows of m price steps; row k spans [k*m*step, (k+1)*m*step). Merging loses no volume. */
function rows(levels: [number, number, number][], step: number, m: number): Row[] {
  const by = new Map<number, Row>();
  for (const [p, buy, sell] of levels) {
    const k = Math.floor(Math.round(p / step) / m);
    const row = by.get(k) ?? {k, buy: 0, sell: 0};
    row.buy += buy;
    row.sell += sell;
    by.set(k, row);
  }
  return [...by.values()].sort((x, y) => x.k - y.k);
}
const pocOf = (rs: Row[]) => rs.reduce((best, r) => (r.buy + r.sell > best.buy + best.sell ? r : best), rs[0]);

/**
 * Drawing depends on zoom: wide slots get sell x buy cells with numbers (above the price bars), mid zoom a
 * small profile behind each price bar, and every zoom a profile of the visible candles on the right edge.
 * Rows merge into whole multiples of the server's price step when they would be too thin to read.
 */
export class Footprint implements ISeriesPrimitive<Time> {
  private chart: IChartApi | null = null;
  private series: ISeriesApi<SeriesType> | null = null;
  private update: () => void = () => {};
  private views = [new View(this, 'bottom'), new View(this, 'top')];
  candles = new Map<number, FpCandle>();
  step = 0;

  attached(p: SeriesAttachedParameter<Time>) {
    this.chart = p.chart as IChartApi;
    this.series = p.series as ISeriesApi<SeriesType>;
    this.update = p.requestUpdate;
  }
  detached() {
    this.chart = null;
    this.series = null;
  }
  paneViews() {
    return this.views;
  }

  set(step: number, candles: Iterable<FpCandle>) {
    if (step !== this.step) {
      this.candles.clear();
      this.step = step;
    }
    for (const c of candles) this.candles.set(c.time, c);
    this.update();
  }

  draw(target: any, z: PrimitivePaneViewZOrder) {
    const chart = this.chart,
      series = this.series,
      step = this.step;
    if (!chart || !series || !step || !this.candles.size) return;
    target.useMediaCoordinateSpace(({context: ctx, mediaSize}: any) => {
      const ts = chart.timeScale();
      const spacing = ts.options().barSpacing;
      const W = mediaSize.width;
      const y = (p: number) => series.priceToCoordinate(p);
      const shown: [FpCandle, number][] = [];
      for (const c of this.candles.values()) {
        const x = ts.timeToCoordinate(c.time as Time);
        if (x != null && x > -spacing && x < W + spacing && c.levels.length) shown.push([c, x]);
      }
      if (!shown.length) return;
      const ref = shown[shown.length - 1][0].close;
      const y0 = y(ref),
        y1 = y(ref + step);
      const rowH = y0 != null && y1 != null ? Math.abs(y0 - y1) : 0;
      if (!(rowH > 0)) return;
      const cells = spacing >= 54;
      if (z === 'top') {
        if (cells) {
          const m = multiple(rowH, spacing >= 64 ? 13 : 6);
          for (const [c, x] of shown) this.cells(ctx, c, x, spacing, rowH * m, step * m, y);
        }
        return;
      }
      if (!cells && spacing >= 9) {
        const m = multiple(rowH, 2.5);
        for (const [c, x] of shown) this.mini(ctx, c, x, spacing, step * m, rows(c.levels, step, m), y);
      }
      this.profile(
        ctx,
        shown.filter(([, x]) => x >= 0 && x <= W).map(([c]) => c),
        W,
        rowH,
        y,
      );
    });
  }

  private cells(
    ctx: CanvasRenderingContext2D,
    c: FpCandle,
    x: number,
    spacing: number,
    rowH: number,
    size: number,
    y: (p: number) => number | null,
  ) {
    const rs = rows(c.levels, this.step, Math.round(size / this.step));
    const w = spacing * 0.84,
      left = x - w / 2 + 3,
      mid = left + w / 2;
    const top = y((rs[rs.length - 1].k + 1) * size),
      bottom = y(rs[0].k * size);
    if (top == null || bottom == null) return;
    ctx.fillStyle = alpha(palette.panel, 0.96);
    ctx.fillRect(left - 7, top - 1, w + 8, bottom - top + 2);
    const peak = Math.max(...rs.map(r => Math.max(r.buy, r.sell)), 1e-12);
    const poc = pocOf(rs);
    const byK = new Map(rs.map(r => [r.k, r]));
    const numbers = rowH >= 11 && spacing >= 64;
    ctx.font = `${Math.max(8, Math.min(11, rowH - 2))}px ${mono}`;
    ctx.textBaseline = 'middle';
    for (const r of rs) {
      const a = y((r.k + 1) * size),
        b = y(r.k * size);
      if (a == null || b == null) continue;
      const h = Math.max(1, b - a - 1);
      ctx.fillStyle = alpha(palette.down, 0.08 + (0.55 * r.sell) / peak);
      ctx.fillRect(left, a, w / 2 - 0.5, h);
      ctx.fillStyle = alpha(palette.up, 0.08 + (0.55 * r.buy) / peak);
      ctx.fillRect(mid + 0.5, a, w / 2 - 0.5, h);
      if (r === poc) {
        ctx.strokeStyle = palette.amber;
        ctx.lineWidth = 1;
        ctx.strokeRect(left + 0.5, a + 0.5, w - 1, h - 1);
      }
      if (!numbers) continue;
      // Diagonal imbalance: buys at a row against sells one row lower, sells against buys one row higher.
      const buyHot = r.buy >= peak * 0.1 && r.buy >= 3 * (byK.get(r.k - 1)?.sell ?? 0);
      const sellHot = r.sell >= peak * 0.1 && r.sell >= 3 * (byK.get(r.k + 1)?.buy ?? 0);
      ctx.fillStyle = sellHot ? '#ff8a87' : palette.textBright;
      ctx.textAlign = 'right';
      ctx.fillText(compact(r.sell), mid - 3, a + h / 2);
      ctx.fillStyle = buyHot ? '#8ff0c6' : palette.textBright;
      ctx.textAlign = 'left';
      ctx.fillText(compact(r.buy), mid + 3, a + h / 2);
    }
    // Slim OHLC marker at the slot's left edge stands in for the covered price bar.
    const yo = y(c.open),
      yc = y(c.close),
      yh = y(c.high),
      yl = y(c.low);
    if (yo != null && yc != null && yh != null && yl != null) {
      ctx.fillStyle = c.close >= c.open ? palette.up : palette.down;
      ctx.fillRect(left - 4, yh, 1, Math.max(1, yl - yh));
      ctx.fillRect(left - 5.5, Math.min(yo, yc), 4, Math.max(1, Math.abs(yc - yo)));
    }
    if (!c.exact) {
      ctx.setLineDash([2, 3]);
      ctx.strokeStyle = alpha(palette.steel, 0.45);
      ctx.lineWidth = 1;
      ctx.strokeRect(left - 6.5, top - 0.5, w + 7, bottom - top + 1);
      ctx.setLineDash([]);
    }
    const delta = c.buy - c.sell;
    ctx.font = `10px ${mono}`;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'top';
    ctx.fillStyle = delta >= 0 ? palette.up : palette.down;
    ctx.fillText((c.exact ? 'Δ' : '≈Δ') + (delta > 0 ? '+' : '') + compact(delta), mid, bottom + 3);
  }

  private mini(
    ctx: CanvasRenderingContext2D,
    c: FpCandle,
    x: number,
    spacing: number,
    size: number,
    rs: Row[],
    y: (p: number) => number | null,
  ) {
    const w = spacing * 0.92,
      left = x - w / 2;
    const peak = Math.max(...rs.map(r => r.buy + r.sell), 1e-12);
    const strength = c.exact ? 0.5 : 0.32;
    for (const r of rs) {
      const a = y((r.k + 1) * size),
        b = y(r.k * size);
      if (a == null || b == null) continue;
      const h = Math.max(1, b - a - (b - a > 3 ? 1 : 0));
      const sw = (w * r.sell) / peak,
        bw = (w * r.buy) / peak;
      ctx.fillStyle = alpha(palette.down, strength);
      ctx.fillRect(left, a, sw, h);
      ctx.fillStyle = alpha(palette.up, strength);
      ctx.fillRect(left + sw, a, bw, h);
    }
    const poc = rs.length ? y((pocOf(rs).k + 0.5) * size) : null;
    if (poc != null) {
      ctx.fillStyle = palette.amber;
      ctx.fillRect(left, poc - 0.5, w, 1);
    }
  }

  private profile(
    ctx: CanvasRenderingContext2D,
    visible: FpCandle[],
    W: number,
    rowH: number,
    y: (p: number) => number | null,
  ) {
    const m = multiple(rowH, 3),
      size = this.step * m;
    const rs = rows(
      visible.flatMap(c => c.levels),
      this.step,
      m,
    );
    if (!rs.length) return;
    const peak = Math.max(...rs.map(r => r.buy + r.sell));
    const va = valueArea(rs.map(r => [r.k, r.buy + r.sell]));
    const width = Math.min(130, W * 0.17),
      right = W - 2;
    for (const r of rs) {
      const a = y((r.k + 1) * size),
        b = y(r.k * size);
      if (a == null || b == null) continue;
      const h = Math.max(1, b - a - (b - a > 3 ? 1 : 0));
      const inside = va.lo != null && va.hi != null && r.k >= va.lo && r.k <= va.hi;
      const bw = (width * r.buy) / peak,
        sw = (width * r.sell) / peak;
      ctx.fillStyle = alpha(palette.up, inside ? 0.42 : 0.18);
      ctx.fillRect(right - bw, a, bw, h);
      ctx.fillStyle = alpha(palette.down, inside ? 0.42 : 0.18);
      ctx.fillRect(right - bw - sw, a, sw, h);
    }
    ctx.font = `10px ${mono}`;
    ctx.textAlign = 'right';
    ctx.textBaseline = 'middle';
    const mark = (price: number | null, label: string, color: string, dash: number[]) => {
      if (price == null) return;
      const yy = y(price);
      if (yy == null) return;
      ctx.strokeStyle = color;
      ctx.lineWidth = 1;
      ctx.setLineDash(dash);
      ctx.beginPath();
      ctx.moveTo(right - width, yy);
      ctx.lineTo(right, yy);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = color;
      ctx.fillText(label, right - width - 4, yy);
    };
    mark(va.poc != null ? (va.poc + 0.5) * size : null, 'POC', palette.amber, []);
    mark(va.hi != null ? (va.hi + 1) * size : null, 'VAH', alpha(palette.steel, 0.8), [3, 3]);
    mark(va.lo != null ? va.lo * size : null, 'VAL', alpha(palette.steel, 0.8), [3, 3]);
  }
}

type Entry = {
  step: number;
  unit: string;
  candles: Map<number, FpCandle>;
  fetched: Map<number, number>;
  recorder: FpRecorder | null;
};
/** Per symbol / timeframe: the price step agreed with the server and every candle fetched so far. */
const CACHE = new Map<string, Entry>();
const CHUNK = 160; // server limit per request
const FORMING_EVERY = 20e3; // the forming candle is asked again after this many ms
const UPGRADE_EVERY = 120e3; // an estimated recent crypto candle may become exact once the recorder covers it
const UPGRADE_WINDOW = 4 * 86400e3;

/**
 * Attach a footprint to the chart's price series and keep the candles in view loaded. `bars` are the
 * chart's candles in order (the forming one last, if any). Returns a cleanup function.
 */
export function attachFootprint(
  chart: IChartApi,
  series: ISeriesApi<SeriesType>,
  bars: {time: number}[],
  symbol: string,
  tf: string,
  formingTime: number | null,
  onInfo: (info: FpInfo) => void,
) {
  const key = symbol + '|' + tf;
  const fp = new Footprint();
  series.attachPrimitive(fp);
  const seeded = CACHE.get(key);
  if (seeded) fp.set(seeded.step, seeded.candles.values());
  let alive = true,
    busy = false,
    again = false,
    timer: any = 0,
    error = '',
    hover: FpCandle | null = null;

  const inView = () => {
    const r = chart.timeScale().getVisibleLogicalRange();
    if (!r || !bars.length) return [] as number[];
    const a = Math.max(0, Math.floor(r.from)),
      b = Math.min(bars.length - 1, Math.ceil(r.to));
    return b < a ? [] : Array.from({length: b - a + 1}, (_, k) => a + k);
  };
  const due = (i: number, entry: Entry | undefined, now: number) => {
    const t = bars[i].time,
      at = entry?.fetched.get(t);
    if (at == null) return true;
    if (t === formingTime) return now - at > FORMING_EVERY;
    const c = entry!.candles.get(t);
    return !!(
      entry!.recorder?.recorded &&
      c &&
      !c.exact &&
      now - t * 1000 < UPGRADE_WINDOW &&
      now - at > UPGRADE_EVERY
    );
  };
  const report = () => {
    if (!alive) return;
    const entry = CACHE.get(key),
      idx = inView();
    const info: FpInfo = {
      step: entry?.step ?? 0,
      unit: entry?.unit ?? '',
      shown: idx.length,
      exact: 0,
      approx: {},
      empty: 0,
      pending: 0,
      loading: busy,
      error,
      recorder: entry?.recorder ?? null,
      hover,
    };
    for (const i of idx) {
      const c = entry?.candles.get(bars[i].time);
      if (!entry?.fetched.has(bars[i].time)) info.pending++;
      else if (!c || !c.levels.length) {
        if (c?.bar_volume !== 0) info.empty++;
      } // zero-volume bars have nothing to show
      else if (c.exact) info.exact++;
      else info.approx[c.source ?? '?'] = (info.approx[c.source ?? '?'] ?? 0) + 1;
    }
    onInfo(info);
  };
  const load = async () => {
    if (!alive) return;
    if (busy) {
      again = true;
      return;
    }
    const entry = CACHE.get(key),
      now = Date.now();
    const need = inView().filter(i => due(i, entry, now));
    if (!need.length) {
      report();
      return;
    }
    // Newest first: the chunk ends at the last candle that needs data and spans at most CHUNK candles.
    const hi = need[need.length - 1],
      lo = Math.max(need[0], hi - CHUNK + 1);
    busy = true;
    report();
    try {
      const query = new URLSearchParams({
        symbol,
        tf,
        from: String(bars[lo].time),
        to: String(bars[hi].time),
        rows: '16',
      });
      if (entry) query.set('step', String(entry.step));
      const r = await fetch('/api/footprint?' + query);
      const d: FpData & {error?: string} = await r.json();
      if (!r.ok) throw new Error(d.error || '足迹数据请求失败');
      let target = CACHE.get(key);
      if (!target || target.step !== d.step) {
        target = {step: d.step, unit: d.unit, candles: new Map(), fetched: new Map(), recorder: d.recorder};
        CACHE.set(key, target);
      }
      target.unit = d.unit;
      target.recorder = d.recorder;
      const stamp = Date.now();
      for (let i = lo; i <= hi; i++) target.fetched.set(bars[i].time, stamp);
      for (const c of d.candles) target.candles.set(c.time, c);
      error = '';
      if (alive) fp.set(target.step, d.candles);
      again = again || need.some(i => i < lo);
    } catch (e) {
      error = e instanceof Error ? e.message : '足迹数据请求失败';
      again = false;
    } finally {
      busy = false;
    }
    report();
    if (again && alive) {
      again = false;
      load();
    }
  };
  const soon = () => {
    clearTimeout(timer);
    timer = setTimeout(load, 250);
  };
  const move = (p: MouseEventParams<Time>) => {
    const c = p.time != null ? (CACHE.get(key)?.candles.get(p.time as number) ?? null) : null;
    if (c !== hover) {
      hover = c;
      report();
    }
  };
  chart.timeScale().subscribeVisibleLogicalRangeChange(soon);
  chart.subscribeCrosshairMove(move);
  const refresh = formingTime != null ? setInterval(load, FORMING_EVERY) : undefined;
  load();
  return () => {
    alive = false;
    clearTimeout(timer);
    if (refresh) clearInterval(refresh);
    chart.timeScale().unsubscribeVisibleLogicalRangeChange(soon);
    chart.unsubscribeCrosshairMove(move);
  };
}

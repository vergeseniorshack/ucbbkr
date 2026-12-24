// This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
// If a copy of the MPL was not distributed with this file, You can obtain one at http://mozilla.org/MPL/2.0/.
// Chart studies ported from piecioshka/tradingview-pine-scripts (MPL-2.0). Mirrors backend/indicators.py
// line for line so the chart shows exactly what research backtests; tests/test_indicators.py runs both.
// Every series is causal and null during warm-up.

export type Bar = {time: number; open: number; high: number; low: number; close: number; volume: number};
type Series = (number | null)[];

export function sma(values: Series, n: number): Series {
  const out: Series = values.map(() => null);
  let run = 0,
    count = 0;
  values.forEach((v, i) => {
    if (v == null) {
      run = 0;
      count = 0;
      return;
    }
    run += v;
    count += 1;
    if (count > n) {
      run -= values[i - n] as number;
      count = n;
    }
    if (count === n) out[i] = run / n;
  });
  return out;
}

export function stdev(values: Series, n: number): Series {
  const mean = sma(values, n);
  return values.map((_, i) => {
    const m = mean[i];
    if (m == null) return null;
    let sum = 0;
    for (let j = i - n + 1; j <= i; j++) sum += ((values[j] as number) - m) ** 2;
    return Math.sqrt(Math.max(0, sum / n));
  });
}

function smooth(values: Series, n: number, alpha: number): Series {
  const out: Series = values.map(() => null);
  const seed: number[] = [];
  let value: number | null = null;
  values.forEach((v, i) => {
    if (v == null) return;
    if (value == null) {
      seed.push(v);
      if (seed.length === n) {
        value = seed.reduce((a, b) => a + b, 0) / n;
        out[i] = value;
      }
      return;
    }
    value = alpha * v + (1 - alpha) * value;
    out[i] = value;
  });
  return out;
}

export const ema = (values: Series, n: number) => smooth(values, n, 2 / (n + 1));
export const rma = (values: Series, n: number) => smooth(values, n, 1 / n);

export function rsi(closes: number[], n = 14): Series {
  const up: Series = [null],
    down: Series = [null];
  for (let i = 1; i < closes.length; i++) {
    up.push(Math.max(closes[i] - closes[i - 1], 0));
    down.push(Math.max(closes[i - 1] - closes[i], 0));
  }
  const u = rma(up, n),
    d = rma(down, n);
  return closes.map((_, i) => {
    const a = u[i],
      b = d[i];
    if (a == null || b == null) return null;
    return b === 0 ? 100 : a === 0 ? 0 : 100 - 100 / (1 + a / b);
  });
}

const diff = (a: Series, b: Series): Series =>
  a.map((x, i) => (x != null && b[i] != null ? x - (b[i] as number) : null));

export function macd(closes: number[], fast = 12, slow = 26, signal = 9) {
  const line = diff(ema(closes, fast), ema(closes, slow));
  const sig = ema(line, signal);
  return {macd: line, signal: sig, hist: diff(line, sig)};
}

export function bollinger(closes: number[], n = 20, k = 2) {
  const mid = sma(closes, n),
    sd = stdev(closes, n);
  return {
    mid,
    upper: mid.map((m, i) => (m == null ? null : m + k * (sd[i] as number))),
    lower: mid.map((m, i) => (m == null ? null : m - k * (sd[i] as number))),
  };
}

export function stochastic(bars: Bar[], n = 14, kSmooth = 3, dLen = 3) {
  const raw: Series = bars.map(() => null);
  for (let i = n - 1; i < bars.length; i++) {
    let hi = -Infinity,
      lo = Infinity;
    for (let j = i - n + 1; j <= i; j++) {
      hi = Math.max(hi, bars[j].high);
      lo = Math.min(lo, bars[j].low);
    }
    raw[i] = hi > lo ? (100 * (bars[i].close - lo)) / (hi - lo) : 50;
  }
  const k = sma(raw, kSmooth);
  return {k, d: sma(k, dLen)};
}

export const GMMA_SHORT = [3, 5, 8, 10, 12, 15];
export const GMMA_LONG = [30, 35, 40, 45, 50, 60];

export function gmma(closes: number[]) {
  return {short: GMMA_SHORT.map(n => ema(closes, n)), long: GMMA_LONG.map(n => ema(closes, n))};
}

/** Pine ta.atr: Wilder average of true range; the first bar's range is high - low. */
export function atr(bars: Bar[], n = 14): Series {
  const tr: Series = bars.map((b, i) =>
    i === 0
      ? b.high - b.low
      : Math.max(b.high - b.low, Math.abs(b.high - bars[i - 1].close), Math.abs(b.low - bars[i - 1].close)),
  );
  return rma(tr, n);
}

// Candle Stage Analysis (ChartsLector/TV-Indicators, after @TradeDudeNYC), re-implemented; mirrors backend stage().
export const STAGE_NAMES: Record<string, string> = {
  '1A': '筑底',
  '1B': '均值回归',
  '2A': '多头趋势',
  '2B': '突破确认',
  '2C': '多头过度延伸',
  '2D': '多头衰竭',
  '3A': '多头转弱',
  '3B': '转弱确认',
  '4A': '空头趋势',
  '4B': '破位确认',
  '4C': '空头过度延伸',
  NA: '未定义',
};

/** Stage label per bar plus extension = ((close - SMA50) / SMA50) / (ATR14 / close). */
export function stage(bars: Bar[], lookback = 20, extended = 7, exhausted = 11) {
  const c = bars.map(b => b.close);
  const e10 = ema(c, 10),
    e20 = ema(c, 20),
    s50 = sma(c, 50),
    rng = atr(bars);
  const labels: (string | null)[] = bars.map(() => null);
  const ext: Series = bars.map(() => null);
  for (let i = Math.max(lookback, 1); i < bars.length; i++) {
    const a = e10[i],
      b = e20[i],
      m = s50[i],
      r = rng[i],
      x0 = c[i];
    if (a == null || b == null || m == null || r == null || r <= 0) continue;
    const x = (x0 - m) / m / (r / x0);
    ext[i] = x;
    const up = x0 >= a && a >= b && b >= m;
    const down = x0 < b && a < b && b < m;
    const spread = Math.max(a, b, m) - Math.min(a, b, m);
    const basing = Math.abs(x0 - m) < r && spread < 1.5 * r;
    const below = a < b && b < x0 && x0 < m;
    const extBear = down && x < -extended;
    const prev = e10[i - 1];
    const rising = prev != null && a >= prev;
    let hi = -Infinity,
      lo = Infinity;
    for (let j = i - lookback; j < i; j++) {
      hi = Math.max(hi, bars[j].high);
      lo = Math.min(lo, bars[j].low);
    }
    let s: string;
    if (up && x >= exhausted) s = '2D';
    else if (up && x >= extended) s = '2C';
    else if (extBear) s = '4C';
    else if (x0 >= m && a >= b && (x0 < a || !rising)) s = '3A';
    else if (x0 >= m && a < b) s = '3B';
    else if (up) s = x0 >= hi ? '2B' : '2A';
    else if (down) s = x0 < lo ? '4B' : '4A';
    else if (basing || below) s = '1A';
    else if (x0 > b && a >= b) s = '1B';
    else s = 'NA';
    labels[i] = s;
  }
  return {stage: labels, extension: ext};
}

/** +1 accumulation / -1 distribution density: heavy volume, small range, at a fresh extreme. */
export function density(
  bars: Bar[],
  extreme = 10,
  spreadLen = 3,
  densityLen = 30,
  spreadFactor = 1.4,
  densityFactor = 2,
  closePct = 0,
): number[] {
  const spread = bars.map(b => b.high - b.low);
  const dens = bars.map((b, i) => b.volume / Math.max(spread[i], b.close >= 1 ? 0.01 : 0.0001));
  const avgSpread = sma(spread, spreadLen),
    avgDens = sma(dens, densityLen);
  const out = bars.map(() => 0);
  for (let i = Math.max(extreme, spreadLen, densityLen); i < bars.length; i++) {
    const b = bars[i];
    if (
      b.volume <= 0 ||
      dens[i] < densityFactor * (avgDens[i - 1] as number) ||
      spread[i] > spreadFactor * (avgSpread[i - 1] as number)
    )
      continue;
    const fromLow = spread[i] > 0 ? ((b.close - b.low) / spread[i]) * 100 : 100;
    const fromHigh = spread[i] > 0 ? ((b.high - b.close) / spread[i]) * 100 : 100;
    let low = Infinity,
      high = -Infinity;
    for (let j = i - extreme; j < i; j++) {
      low = Math.min(low, bars[j].low);
      high = Math.max(high, bars[j].high);
    }
    if (b.low <= low && fromLow >= closePct) out[i] = 1;
    else if (b.high >= high && fromHigh >= closePct) out[i] = -1;
  }
  return out;
}

/** Regular divergences flagged on the bar that confirms the oscillator pivot (`right` bars later). */
export function divergences(bars: Bar[], osc: Series, left = 5, right = 5, lo = 5, hi = 60): number[] {
  const out = bars.map(() => 0);
  const last: Record<'low' | 'high', number | null> = {low: null, high: null};
  for (let i = left + right; i < bars.length; i++) {
    const p = i - right;
    const window = osc.slice(p - left, i + 1);
    if (window.some(v => v == null)) continue;
    const others = [...window.slice(0, left), ...window.slice(left + 1)] as number[];
    const v = osc[p] as number;
    for (const kind of ['low', 'high'] as const) {
      const pivot = kind === 'low' ? others.every(x => v < x) : others.every(x => v > x);
      if (!pivot) continue;
      const prev = last[kind];
      if (prev != null && lo <= i - prev - 1 && i - prev - 1 <= hi) {
        const q = prev - right,
          w = osc[q] as number;
        if (kind === 'low' && v > w && bars[p].low < bars[q].low) out[i] = 1;
        if (kind === 'high' && v < w && bars[p].high > bars[q].high) out[i] = -1;
      }
      last[kind] = i;
    }
  }
  return out;
}

/** Nearest earlier bar whose range covered `price` (Pine: Last Time at Price). */
export function lastTimeAt(bars: Bar[], price: number, skip = 1): number | null {
  for (let i = bars.length - 1 - skip; i >= 0; i--) if (bars[i].low <= price && price <= bars[i].high) return i;
  return null;
}

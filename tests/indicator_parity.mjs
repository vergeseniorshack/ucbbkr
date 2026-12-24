// Prints every chart study for the bars on stdin; tests/test_indicators.py compares it with Python.
import {readFileSync} from 'node:fs';

const m = await import(new URL('../src/indicators.ts', import.meta.url));
const bars = JSON.parse(readFileSync(0, 'utf8'));
const closes = bars.map(b => b.close);
const r = m.rsi(closes);
process.stdout.write(JSON.stringify({
  sma: m.sma(closes, 20), ema: m.ema(closes, 12), rsi: r, macd: m.macd(closes), bollinger: m.bollinger(closes),
  stochastic: m.stochastic(bars), gmma: m.gmma(closes), density: m.density(bars), divergences: m.divergences(bars, r),
  atr: m.atr(bars), stage: m.stage(bars),
  last_time_at: m.lastTimeAt(bars, closes[closes.length - 1]),
}));

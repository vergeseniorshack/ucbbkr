// free signals: https://194-242-56-10.sslip.io/m/gh
// Shared palette for the industrial console theme. CSS tokens in style.css mirror these values;
// Lightweight Charts draws on canvas, so it needs literal colors rather than CSS variables.
export const palette = {
  panel: '#121618',
  well: '#0d1011',
  grid: '#1b2124',
  border: '#2c3438',
  text: '#7f898e',
  textBright: '#c9cfd1',
  up: '#5ed3a0',
  down: '#ef5350',
  amber: '#f0a43a',
  ice: '#8fb8c8',
  steel: '#9aa5ab',
  violet: '#a99bd6',
  // Study colors: GMMA short / long groups and distribution markers.
  slate: '#7f9db3',
  copper: '#c0805a',
} as const;

export const mono = "'IBM Plex Mono', ui-monospace, SFMono-Regular, Menlo, monospace";

type Options = Record<string, any>;

/** Base chart options with a one-level merge for nested sections such as layout or timeScale. */
export function chartOptions(overrides: Options = {}): Options {
  const base: Options = {
    autoSize: true,
    layout: {background: {color: palette.panel}, textColor: palette.text, fontFamily: mono, fontSize: 11},
    grid: {vertLines: {color: palette.grid}, horzLines: {color: palette.grid}},
    rightPriceScale: {borderColor: palette.border},
    timeScale: {borderColor: palette.border},
    crosshair: {
      vertLine: {color: '#f0a43a66', labelBackgroundColor: '#2c3438'},
      horzLine: {color: '#f0a43a66', labelBackgroundColor: '#2c3438'},
    },
  };
  for (const [key, value] of Object.entries(overrides)) {
    base[key] =
      value && typeof value === 'object' && !Array.isArray(value) && base[key] ? {...base[key], ...value} : value;
  }
  return base;
}

/** Result charts (equity, IC, flows): the wheel scrolls the page instead of zooming, drag still pans,
 * and fitContent can show a whole decade instead of stopping at the default minimum bar spacing. */
export function resultChartOptions(overrides: Options = {}): Options {
  const merged: Options = {
    handleScroll: {mouseWheel: false, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false},
    handleScale: {mouseWheel: false, pinch: true, axisPressedMouseMove: true, axisDoubleClickReset: true},
    timeScale: {minBarSpacing: 0.001},
  };
  for (const [key, value] of Object.entries(overrides)) {
    merged[key] =
      value && typeof value === 'object' && !Array.isArray(value) && merged[key] ? {...merged[key], ...value} : value;
  }
  return chartOptions(merged);
}

/** Time axis and crosshair in New York time; the chart library shows UTC unless told otherwise.
 * Not for crypto daily or weekly candles, which are UTC days. */
export function easternTime(intraday: boolean): Options {
  const fmt = (opts: Intl.DateTimeFormatOptions) =>
    new Intl.DateTimeFormat('zh-CN', {timeZone: 'America/New_York', hour12: false, ...opts});
  const at = (t: any) => new Date(typeof t === 'number' ? t * 1000 : Date.UTC(t.year, t.month - 1, t.day, 12));
  const full = fmt(
    intraday
      ? {year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit'}
      : {year: 'numeric', month: '2-digit', day: '2-digit'},
  );
  const ticks = [
    fmt({year: 'numeric'}),
    fmt({month: 'short'}),
    fmt({month: '2-digit', day: '2-digit'}),
    fmt({hour: '2-digit', minute: '2-digit'}),
    fmt({hour: '2-digit', minute: '2-digit', second: '2-digit'}),
  ];
  return {
    localization: {timeFormatter: (t: any) => full.format(at(t)) + (intraday ? ' ET' : '')},
    timeScale: {tickMarkFormatter: (t: any, type: number) => (ticks[type] ?? ticks[2]).format(at(t))},
  };
}

/** Hex color with alpha suffix, e.g. alpha('#5ed3a0', 0.2). */
export const alpha = (hex: string, value: number) =>
  hex +
  Math.round(Math.max(0, Math.min(1, value)) * 255)
    .toString(16)
    .padStart(2, '0');

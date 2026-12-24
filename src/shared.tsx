// free signals: https://194-242-56-10.sslip.io/m/gh
// Shared helpers: number and time formatting, the API client, polling hooks, small badges.
import React, {useState, useEffect} from 'react';
import {Database} from 'lucide-react';

export type Any = Record<string, any>;
export const fmt = (n: any, d = 2) =>
  n == null || !Number.isFinite(Number(n))
    ? '—'
    : Number(n).toLocaleString('en-US', {minimumFractionDigits: d, maximumFractionDigits: d});
export const pct = (n: any) => (n == null || !Number.isFinite(Number(n)) ? '—' : `${n >= 0 ? '+' : ''}${fmt(n)}%`);
export const date = (t: number) =>
  t
    ? new Date(t * 1000).toLocaleString('zh-CN', {
        timeZone: 'America/New_York',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        hour12: false,
      })
    : '—';
export const day = (t: number) => new Date(t * 1000).toISOString().slice(0, 10);
export const tone = (n: any) => (n == null ? '' : n >= 0 ? 'green' : 'red');
export const signed = (n: any, d = 2) => (n == null ? '—' : `${n >= 0 ? '+' : ''}${fmt(n, d)}`);
// Holdout per-side cost at which average R reaches zero (cost sweep; old runs have none).
export const breakEven = (c: Any) =>
  !c
    ? '—'
    : c.state === 'crossed'
      ? `≈${fmt(c.break_even_bps, 0)} bps`
      : c.state === 'above'
        ? `>${fmt(c.tested_bps, 0)} bps`
        : c.state === 'none'
          ? '毛利 ≤ 0'
          : '—';
export const store = {
  get(key: string, fallback: any) {
    try {
      const v = localStorage.getItem(key);
      return v == null ? fallback : JSON.parse(v);
    } catch {
      return fallback;
    }
  },
  set(key: string, value: any) {
    try {
      localStorage.setItem(key, JSON.stringify(value));
    } catch {
      /* storage unavailable */
    }
  },
};
export async function api(path: string, body?: Any) {
  const r = await fetch('/api' + path, {
    ...(body ? {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)} : {}),
  });
  const data = await r.json();
  if (!r.ok) throw new Error(data.error || '请求失败');
  return data;
}
export function useData(path: string, interval = 0, refreshOnReconnect = 0) {
  const [state, setState] = useState<{path: string; data: any; error: string; loading: boolean}>({
    path,
    data: null,
    error: '',
    loading: true,
  });
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    let active = true;
    let busy = false;
    const fetchData = async (recover = false) => {
      if (busy) return;
      busy = true;
      try {
        const data = await api(recover ? path + (path.includes('?') ? '&' : '?') + 'recover=1' : path);
        if (active) setState({path, data, error: '', loading: false});
      } catch (e) {
        if (active)
          setState(previous => ({
            path,
            data: previous.path === path ? previous.data : null,
            error: e instanceof Error ? e.message : '请求失败',
            loading: false,
          }));
      } finally {
        busy = false;
      }
    };
    fetchData(refreshOnReconnect !== 0);
    const timer = interval ? setInterval(() => fetchData(), interval) : undefined;
    return () => {
      active = false;
      if (timer) clearInterval(timer);
    };
  }, [path, interval, revision, refreshOnReconnect]);
  const visible = state.path === path ? state : {data: null, error: '', loading: true};
  return {...visible, refresh: () => setRevision(value => value + 1)};
}
export function useQuote(symbol: string) {
  const {data, error} = useData('/ticker?symbol=' + symbol, 10000);
  const [tick, setTick] = useState<any>(null);
  const [connected, setConnected] = useState(false);
  const [now, setNow] = useState(Date.now());
  const [reconnect, setReconnect] = useState<{symbol: string; token: number} | null>(null);
  useEffect(() => {
    setTick(null);
    setConnected(false);
    setReconnect(null);
    if (!symbol.endsWith('-USD')) return;
    let ws: WebSocket;
    let retry: any;
    let stopped = false;
    let receivedBefore = false;
    let lastFrame = Date.now();
    const connect = () => {
      let ready = false;
      lastFrame = Date.now();
      ws = new WebSocket('wss://ws-feed.exchange.coinbase.com');
      ws.onopen = () => {
        ws.send(JSON.stringify({type: 'subscribe', product_ids: [symbol], channels: ['ticker', 'heartbeat']}));
      };
      ws.onmessage = e => {
        try {
          const d = JSON.parse(e.data);
          if (d.product_id !== symbol || (d.type !== 'ticker' && d.type !== 'heartbeat')) return;
          lastFrame = Date.now();
          if (!ready) {
            ready = true;
            if (receivedBefore) setReconnect({symbol, token: lastFrame});
            receivedBefore = true;
          }
          if (d.type === 'ticker') {
            const p = Number(d.price),
              t = Date.parse(d.time);
            if (Number.isFinite(p) && p > 0 && Number.isFinite(t)) {
              setTick({price: p, time: t / 1000, received: Date.now()});
              setConnected(true);
            }
          }
        } catch {}
      };
      ws.onerror = () => {
        setConnected(false);
        ws.close();
      };
      ws.onclose = () => {
        setConnected(false);
        if (!stopped) retry = setTimeout(connect, 5000);
      };
    };
    connect();
    const clock = setInterval(() => {
      const current = Date.now();
      setNow(current);
      if ((ws?.readyState === WebSocket.OPEN || ws?.readyState === WebSocket.CONNECTING) && current - lastFrame > 30000)
        ws.close();
    }, 5000);
    return () => {
      stopped = true;
      clearTimeout(retry);
      clearInterval(clock);
      ws?.close();
    };
  }, [symbol]);
  const live = connected && tick && now - tick.received < 30000 && now - tick.time * 1000 < 60000;
  return {quote: live ? tick : data, live, error, reconnectToken: reconnect?.symbol === symbol ? reconnect.token : 0};
}
export function Pill({children, tone = 'muted'}: {children: React.ReactNode; tone?: string}) {
  return <span className={'pill ' + tone}>{children}</span>;
}
export function Empty({text}: {text: string}) {
  return (
    <div className="empty">
      <Database size={22} />
      <span>{text}</span>
    </div>
  );
}

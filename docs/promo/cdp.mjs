// Minimal Chrome DevTools Protocol driver (Node 22, no dependencies): launch headless Chrome,
// open a page at a fixed size, run script in it, take screenshots.
import {spawn} from 'node:child_process';
import {mkdtempSync, rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';

const CHROME = process.env.CHROME ?? '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const sleep = ms => new Promise(r => setTimeout(r, ms));

export async function launch({port = Number(process.env.CDP_PORT ?? 9333)} = {}) {
  const profile = mkdtempSync(join(tmpdir(), 'vernier-promo-'));
  const proc = spawn(CHROME, ['--headless=new', `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`,
    '--no-first-run', '--no-default-browser-check', '--hide-scrollbars', '--force-color-profile=srgb',
    '--font-render-hinting=none', 'about:blank'], {stdio: 'ignore'});
  let version;
  for (let i = 0; i < 50 && !version; i++) {
    await sleep(200);
    version = await fetch(`http://127.0.0.1:${port}/json/version`).then(r => r.json()).catch(() => null);
  }
  if (!version) throw new Error('Chrome did not start');
  const ws = new WebSocket(version.webSocketDebuggerUrl);
  await new Promise((ok, fail) => {ws.onopen = ok; ws.onerror = fail;});
  let seq = 0;
  const pending = new Map();
  ws.onmessage = event => {
    const msg = JSON.parse(event.data);
    if (msg.id && pending.has(msg.id)) {
      const {ok, fail} = pending.get(msg.id);
      pending.delete(msg.id);
      msg.error ? fail(new Error(msg.error.message)) : ok(msg.result);
    }
  };
  const send = (method, params = {}, sessionId) => new Promise((ok, fail) => {
    const id = ++seq;
    pending.set(id, {ok, fail});
    ws.send(JSON.stringify({id, method, params, sessionId}));
  });
  return {
    async page({width, height, scale = 1}) {
      const {targetId} = await send('Target.createTarget', {url: 'about:blank'});
      const {sessionId} = await send('Target.attachToTarget', {targetId, flatten: true});
      const call = (method, params) => send(method, params, sessionId);
      await call('Page.enable');
      await call('Runtime.enable');
      await call('Emulation.setDeviceMetricsOverride', {width, height, deviceScaleFactor: scale, mobile: false});
      return {
        call,
        async goto(url, wait = 1500) {await call('Page.navigate', {url}); await sleep(wait);},
        async eval(expression) {
          const r = await call('Runtime.evaluate', {expression, awaitPromise: true, returnByValue: true});
          if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description ?? r.exceptionDetails.text);
          return r.result.value;
        },
        async shot({format = 'png', quality} = {}) {
          const r = await call('Page.captureScreenshot', {format, quality, fromSurface: true});
          return Buffer.from(r.data, 'base64');
        },
      };
    },
    async close() {
      ws.close();
      proc.kill('SIGTERM');
      await sleep(300);
      rmSync(profile, {recursive: true, force: true});
    },
  };
}

export {sleep};

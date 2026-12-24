// Screenshots of the running app for the poster and video, plus where the key parts sit on each one.
// Usage: node docs/promo/capture.mjs [base-url] [only-name]      (default base http://127.0.0.1:8766)
// Writes shots/<name>.jpg (1600 wide, 1000 tall unless the shot sets a height, at 2x) and shots/marks.js (rectangles in page pixels).
import {existsSync, readFileSync, writeFileSync} from 'node:fs';
import {launch, sleep} from './cdp.mjs';

const base = process.argv[2] ?? 'http://127.0.0.1:8766';
const only = process.argv[3];
const out = new URL('./shots/', import.meta.url).pathname;

const heading = text => `[...document.querySelectorAll('h2')].find(h=>h.innerText.includes('${text}'))`;
const byText = (selector, text) => `[...document.querySelectorAll('${selector}')].find(e=>e.innerText.includes('${text}'))`;
const wait = ms => `await new Promise(r=>setTimeout(r,${ms}));`;

// route, in-page steps (plain JS, may await), and the elements whose boxes the video highlights.
const shots = [
  {name: 'footprint', hash: '#/overview', wait: 14000,
    after: `${byText('button', '足迹')}?.click(); ${wait(6000)}`,
    marks: {chart: `document.querySelector('.tv-lightweight-charts')?.closest('section')`}},
  {name: 'radar', hash: '#/screener', wait: 6000,
    marks: {ties: `document.querySelector('.score-honesty')`}},
  {name: 'selection', hash: '#/selection', wait: 5000, height: 1500,
    after: `document.querySelector('.selection-symbol')?.click(); ${wait(1500)}`,
    marks: {spy: `${byText('.evidence-cards > div', 'SPY 日线')}`, entered: `${byText('.evidence-cards > div', '已确认入场')}`,
            weights: `document.querySelector('.selection-layout .panel-foot b.amber')`,
            scores: `document.querySelector('.selection-detail .evidence-cards')`, table: `document.querySelector('.selection-layout table')`}},
  {name: 'inspection', hash: '#/backtest?run=e7b336ee19a1', wait: 6000,
    after: `${heading('体检单')}?.scrollIntoView({block:'start'}); window.scrollBy(0,-120);`,
    marks: {stamp: `document.querySelector('.stamp.big')`, checks: `${heading('体检单')}?.closest('section')`}},
  {name: 'portfolio', hash: '#/portfolio', wait: 4000,
    after: `document.querySelector('.record-table tbody tr')?.click(); ${wait(2500)}
            ${heading('结果摘要')}?.scrollIntoView({block:'start'}); window.scrollBy(0,-150);`,
    marks: {summary: `document.querySelector('.pf-summary')`, findings: `document.querySelector('.pf-findings')`,
            cost: `document.querySelectorAll('.pf-findings li')[1]`}},
  {name: 'factors', hash: '#/factors', wait: 6000,
    marks: {tried: `${byText('p, div, small', '已试')}`, table: `${heading('因子库')}?.closest('section')`}},
  {name: 'factor-detail', hash: '#/factors', wait: 6000,
    after: `document.querySelector('tr.clickable')?.click(); ${wait(3500)}
            document.querySelector('.fl-detail')?.scrollIntoView({block:'start'}); window.scrollBy(0,-20);`,
    marks: {ic: `${byText('.fl-detail section, .fl-detail div', '累计 IC')}`}},
  {name: 'paper', hash: '#/paper', wait: 6000,
    marks: {compare: `document.querySelector('.paper-comparisons')`, same: `${byText('.paper-comparisons small', '完全相同')}`}},
];

// For `tried`, take the smallest element holding the text, not the whole panel.
const rectOf = expr => `(()=>{let e=${expr}; if(!e)return null;
  for(let c=[...e.children].find(c=>c.innerText?.includes('已试')); c; c=[...c.children].find(x=>x.innerText?.includes('已试'))) e=c;
  const r=e.getBoundingClientRect(); return [r.x,r.y,r.width,r.height].map(Math.round);})()`;

const marksFile = out + 'marks.js';
const marks = existsSync(marksFile) ? JSON.parse(readFileSync(marksFile, 'utf8').replace(/^window\.MARKS = |;\s*$/g, '')) : {};
const browser = await launch();
try {
  // A fresh profile would open the quick-start guide; the factor lab should show the universe with recorded tries.
  const first = await browser.page({width: 1600, height: 1000});
  await first.goto(base + '/', 800);
  await first.eval(`localStorage.setItem('vector-guide-dismissed','true'); localStorage.setItem('vector-factor-universe','us10')`);
  for (const s of shots.filter(s => !only || s.name === only)) {
    const page = await browser.page({width: 1600, height: s.height ?? 1000, scale: 2});
    await page.goto(base + '/' + s.hash, s.wait);
    if (s.after) await page.eval(`(async()=>{${s.after}})()`);
    await sleep(1200);
    marks[s.name] = {};
    for (const [key, expr] of Object.entries(s.marks ?? {})) marks[s.name][key] = await page.eval(rectOf(expr));
    writeFileSync(out + s.name + '.jpg', await page.shot({format: 'jpeg', quality: 88}));
    console.log('saved', s.name, JSON.stringify(marks[s.name]));
  }
} finally {
  await browser.close();
}
writeFileSync(marksFile, 'window.MARKS = ' + JSON.stringify(marks, null, 1) + ';\n');

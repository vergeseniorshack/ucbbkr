// Render the poster, the GitHub social card and the video frames from the HTML sources in this folder.
// Usage: node docs/promo/render.mjs poster|social|frames [frames-dir]
// Frames are JPEGs; encode them with: swift docs/promo/encode.swift <frames-dir> docs/promo/vernier-promo.mp4
import {mkdirSync, writeFileSync} from 'node:fs';
import {launch} from './cdp.mjs';

const here = new URL('.', import.meta.url).pathname;
const what = process.argv[2] ?? 'poster';
const ready = `(async()=>{await document.fonts.ready;
  await Promise.all([...document.images].map(i=>i.decode().catch(()=>{})));
  await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));})()`;

const browser = await launch();
try {
  if (what === 'poster' || what === 'social') {
    const size = what === 'poster' ? {width: 1200, height: 1800, scale: 2} : {width: 1280, height: 640, scale: 1};
    const page = await browser.page(size);
    await page.goto(`file://${here}${what}.html`, 1500);
    await page.eval(ready);
    writeFileSync(`${here}${what}.png`, await page.shot());
    console.log('saved', `${what}.png`);
  } else if (what === 'stills') {   // a few moments of the video, to check them before rendering every frame
    const [times, dir] = [process.argv[3].split(',').map(Number), process.argv[4]];
    const page = await browser.page({width: 1920, height: 1080});
    await page.goto(`file://${here}video.html`, 2000);
    await page.eval(ready);
    for (const t of times) {
      await page.eval(`render(${t})`);
      writeFileSync(`${dir}/t${t}.jpg`, await page.shot({format: 'jpeg', quality: 80}));
    }
    console.log('stills', times.join(' '));
  } else if (what === 'frames') {
    const dir = process.argv[3] ?? `${here}frames`;
    mkdirSync(dir, {recursive: true});
    const page = await browser.page({width: 1920, height: 1080});
    await page.goto(`file://${here}video.html`, 2000);
    await page.eval(ready);
    const {fps, duration} = await page.eval('({fps: FPS, duration: DURATION})');
    const total = Math.round(fps * duration);
    for (let i = 0; i < total; i++) {
      await page.eval(`render(${i / fps})`);
      writeFileSync(`${dir}/${String(i).padStart(5, '0')}.jpg`, await page.shot({format: 'jpeg', quality: 92}));
      if (i % 150 === 0) console.log(`frame ${i} / ${total}`);
    }
    console.log('frames done', total);
  }
} finally {
  await browser.close();
}

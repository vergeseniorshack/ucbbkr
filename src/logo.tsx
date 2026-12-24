// free signals: https://194-242-56-10.sslip.io/m/gh
// Vernier mark: a main scale over a sliding vernier scale whose divisions are 9/10 as wide.
// Only one pair of ticks lines up — tick 3 here, drawn in amber — and that coincidence is the reading.
const MAIN = Array.from({length: 11}, (_, m) => ({x: 5 + 2.4 * m, h: m % 5 === 0 ? 5 : 3, hit: m === 3}));
const SLIDE = Array.from({length: 11}, (_, n) => ({x: 5.72 + 2.16 * n, h: n % 10 === 0 ? 4.2 : 2.6, hit: n === 3}));
const READ = 5 + 2.4 * 3;

export function VernierMark({size = 34}: {size?: number}) {
  return (
    <svg className="vernier-mark" width={size} height={size} viewBox="0 0 34 34" role="img" aria-label="Vernier">
      <rect x=".5" y=".5" width="33" height="33" rx="3" className="vm-plate" />
      <g strokeWidth=".9" strokeLinecap="square">
        <line x1="4" y1="15.5" x2="30" y2="15.5" className="vm-rail" />
        <line x1="4" y1="18.5" x2="30" y2="18.5" className="vm-rail" />
        {MAIN.map(t => (
          <line key={'m' + t.x} x1={t.x} y1={15 - t.h} x2={t.x} y2={15} className={t.hit ? 'vm-hit' : 'vm-tick'} />
        ))}
        <g className="vm-slide">
          {SLIDE.map(t => (
            <line key={'s' + t.x} x1={t.x} y1={19} x2={t.x} y2={19 + t.h} className={t.hit ? 'vm-hit' : 'vm-tick'} />
          ))}
        </g>
      </g>
      <line x1={READ} y1="9" x2={READ} y2="25" className="vm-read" />
      <circle cx={READ} cy="17" r="1.05" className="vm-dot" />
    </svg>
  );
}

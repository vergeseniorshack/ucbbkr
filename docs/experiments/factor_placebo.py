"""Does the factor lab call worthless factors significant? Random scores go through its own IC and t code.

    python3 docs/experiments/factor_placebo.py [us10|us|old|pool] [draws]

Reads the local cache only and writes nothing: placebos are not tries and never enter the ledger.
A sound test gives t values with a standard deviation near 1 and about 5% beyond 1.96.

- noise   a new random score every day (like a fast signal)
- slow    a random score that drifts with a half-life of about 70 sessions (like momentum)
- static  one random score per stock for the whole sample (like a company characteristic)
- tilt    how much a stock moved like one randomly chosen stock in the first year: a random industry or style
          bet, held afterwards. Real factors carry such bets, so this is the hard test.
"""
import multiprocessing
import os
import random
import statistics
import sys
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
import factors as F  # noqa: E402

HORIZON, FIRST, WARMUP = 5, 20, 252      # most histories start a few sessions into the panel
DAYS, PANEL, VETERANS = {}, None, []      # VETERANS: traded through the whole warm-up year


def prepare(universe):
    global PANEL
    PANEL = F.build_panel(universe)
    fw, close = PANEL.fwd[HORIZON], PANEL.close
    VETERANS.extend(s for s in range(len(PANEL.symbols)) if all(close[s][t] > 0 for t in (FIRST, WARMUP // 2, WARMUP - 1)))
    for name, allowed in (('all', range(len(PANEL.symbols))), ('tilt', set(VETERANS))):
        DAYS[name] = []
        for t in range(WARMUP, min(PANEL.cutoff, PANEL.stop) - 1 - HORIZON):
            members = [s for s in PANEL.eligible[t] if fw[s][t] == fw[s][t] and s in allowed]
            if len(members) >= PANEL.min_names:
                DAYS[name].append((members, array('d', F.average_ranks([fw[s][t] for s in members]))))


def returns(s):
    c = PANEL.close[s]
    return [c[t] / c[t - 1] - 1 if c[t - 1] > 0 and c[t] > 0 else 0.0 for t in range(FIRST + 1, WARMUP)]


def scores(kind, rng):
    """Yield one list of per-stock scores per judged day."""
    S = len(PANEL.symbols)
    if kind == 'tilt':
        target = []
        while len(set(target)) < WARMUP / 2:         # skip a stock whose price hardly ever moved
            target = returns(rng.choice(VETERANS))
        x = [0.0] * S
        for s in VETERANS:
            x[s] = F.correlation(returns(s), target) or 0.0
    else:
        x = [rng.gauss(0, 1) for _ in range(S)]
    while True:
        yield x
        if kind == 'noise':
            x = [rng.gauss(0, 1) for _ in range(S)]
        elif kind == 'slow':
            x = [.99 * v + .141 * rng.gauss(0, 1) for v in x]


def one(job):
    kind, seed = job
    rng = random.Random(f'{kind}{seed}')
    ics = []
    for (members, ranks), x in zip(DAYS['tilt' if kind == 'tilt' else 'all'], scores(kind, rng)):
        ic = F.correlation(F.average_ranks([x[s] for s in members]), ranks)
        if ic is not None:
            ics.append(ic)
    return kind, F.ic_t(ics, HORIZON), statistics.mean(ics)


if __name__ == '__main__':
    universe = sys.argv[1] if len(sys.argv) > 1 else 'us10'
    draws = int(sys.argv[2]) if len(sys.argv) > 2 else 200
    prepare(universe)
    print(universe, len(DAYS['all']), 'days,', len(PANEL.symbols), 'stocks,', draws, 'draws per kind', flush=True)
    jobs = [(kind, i) for kind in ('noise', 'slow', 'static', 'tilt') for i in range(draws)]
    found = {}
    with multiprocessing.get_context('fork').Pool(max(1, (os.cpu_count() or 2) - 2)) as pool:
        for kind, t, ic in pool.imap_unordered(one, jobs, chunksize=4):
            found.setdefault(kind, []).append((t, ic))
    print('kind    sd(t)  |t|>1.96  |t|>2.24  |t|>3.0  max|t|  sd(IC)')
    for kind, rows in found.items():
        ts = [t for t, _ in rows]
        share = lambda bar: sum(abs(t) > bar for t in ts) / len(ts)
        print(f'{kind:7} {statistics.pstdev(ts):.2f}   {share(1.96):7.1%}  {share(2.24):7.1%}  {share(3):7.1%}  '
              f'{max(map(abs, ts)):5.2f}  {statistics.pstdev(ic for _, ic in rows):.4f}')

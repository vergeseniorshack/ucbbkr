# Vernier · Local-first quant research desk

[![CI](https://github.com/Songjiechen-Nigel/vernier/actions/workflows/ci.yml/badge.svg)](https://github.com/Songjiechen-Nigel/vernier/actions/workflows/ci.yml)

[中文](README.md) | English

![Vernier](docs/promo/social.png)

▶ [Promo video (57 s)](docs/promo/vernier-promo.mp4) · [Poster](docs/promo/poster.png)

A research desk for US stocks, ETFs and crypto spot that runs on your own machine. It is built to find out whether a rule or a score holds up before anyone trades on it. The backend uses only the Python standard library; the frontend is React with TradingView Lightweight Charts. Market data comes from free public endpoints, and every research record stays on your computer. It does not connect to a broker, does not place orders, and is not a proven profitable strategy.

The user interface is in Chinese. The docs under `docs/` are in Chinese as well.

Principles that run through the whole platform:

- **No look-ahead**: signals read completed bars only and fill at the next bar's open; financial statement figures are used only 120 days after the fiscal period ends.
- **Costs by default**: commissions, slippage and gaps are always charged; the inspection reruns every test at double cost.
- **Holdout periods**: backtests split 70/30; a factor's holdout stays locked until its development period passes, and it can be opened only once.
- **Every attempt is recorded**: factor test records cannot be deleted, and the significance bar rises with the number of attempts.
- **Bad news is stated plainly**: too few trades, costs larger than profits, two variants that behave the same — the page says so.

## Quick start

Requires Python 3.9+. The first start builds the frontend with npm, which needs Node 20.19+ or 22.12+ (the crypto trade recorder needs Node 22+).

```bash
./start.command
```

Open http://127.0.0.1:8766 and press Ctrl-C in the terminal to stop. If `dist/` is missing, the script runs `npm ci` and `npm run build` first. On systems without zsh, run `npm ci && npm run build` once, then `python3 backend/server.py`.

- **Development**: `npm run dev` (frontend on port 5178, proxied to the backend on 8766). Rebuild with `npm run build` after frontend changes; restart the server after Python changes. Frontend code is formatted with Prettier: run `npm run format` before committing; CI checks it.
- **Access from the same Wi-Fi**: `./start.command --lan` (or double-click `start-wifi.command`). The terminal shows the LAN address; the user name is `vector` and the password is in `data/lan-access.txt`, created on first start. Only requests from the same subnet with the password are accepted. It is plain HTTP — use it on trusted networks only.

## Features

The sidebar groups pages by the question they answer.

### Observe

- **Market overview**: OHLC from completed bars, EMAs, signals, reference entry / stop / target and position sizing. Chart timeframes 1H / 4H / 1D / 1W; 4H and weekly bars are aggregated from 1H and 1D, and an unfinished last bar never enters any calculation. Changing the chart timeframe does not change the signal timeframe of the watch plan.
- **Chart studies**: stage coloring, Bollinger Bands, GMMA, accumulation / distribution density, RSI (with divergences), MACD. Ported from [piecioshka/tradingview-pine-scripts](https://github.com/piecioshka/tradingview-pine-scripts); the Python (`backend/indicators.py`) and TypeScript (`src/indicators.ts`) versions are checked bar by bar against each other in the tests. "Stage" re-implements the formulas of the Candle Stage Analysis in [ChartsLector/TV-Indicators](https://github.com/ChartsLector/TV-Indicators) (that repository has no license, so no code was copied).
- **Range band** (daily): 80% ranges for the day's high and low, ported from [william05c/NQ-EQ-indicator](https://github.com/william05c/NQ-EQ-indicator) (MIT). Two log-linear regressions predict "high − open" and "open − low"; quantiles come from the last 500 out-of-sample errors. It describes range only, not direction; using it for limit fills or gap filters did not help.
- **Footprint**: aggressive buy and sell volume at each price in every bar, plus the volume profile of the visible range (POC, 70% value area). For the default crypto list a resident process records Coinbase public trades, and a bar counts as exact only when trade IDs prove there is no gap; other bars are estimated from the finest sub-bars available. There is no free US equity trade feed with aggressor side, so US footprints are always estimates.
- **Opportunity radar**: scans US stocks (Nasdaq Trader directory, about 5,880 common stocks after removing warrants, preferreds, notes and the like), ETFs and crypto (top 30 by market cap that also trade as USD spot on Coinbase). It reads at a limited rate and pauses on HTTP 429; each night it refreshes the fixed pools and hot list first, then rotates through the rest. When sorted by score, it shows how many symbols share each score level and what the factor lab concluded about the score (currently: failed).
- **Market flow and context**: US same-clock relative volume and sector breadth; Coinbase trade delta / CVD and Level 2; Kraken perpetual open interest; DeFiLlama daily TVL and stablecoin supply; a US regime label from SPY versus its 50-day EMA plus the VIX term structure. Context labels are for observation only and never enter signals or backtests.

### Select

- **Fundamental screen**: a fixed pool of 60 US stocks. Valuation, quality (ROE) and growth are ranked within each sector, and strength is ranked by 20-day performance against SPY. The research panel compares three fixed weights, relative strength and a rolling fit on the same historical cohorts. The swing entry gate uses a close confirmation, with an open reference price, initial stop and a 2.5R target. Data from SEC filings and completed daily bars.
- **Candidate queue**: named watch lists. Fixed-pool names show the closing snapshot and raise close alerts; other US stocks and ETFs show their latest radar score; recent SEC filings are attached.

### Backtest

- **Strategy lab**: the six rules below compared on the same data snapshot, on one symbol or a basket (watch list, fixed pools, top 10 crypto, or 3–40 custom symbols; each symbol gets its own equal capital, all share one holdout split, and trades are pooled). Shows equity, drawdown, beta / alpha, trades and CSV export. The same settings, snapshot and rule version are stored only once.
- **Inspection**: six checks on every backtest — holdout sample size, net expectancy per trade (a 95% interval of the average R that crosses 0 means insufficient evidence), still positive without the best trade, double-cost stress, consistency across three periods, and return / drawdown against buy-and-hold; baskets add breadth and "without the best symbol". The verdict is "failed / insufficient evidence / passed the screen". It filters out rules without evidence; it is not a profitability call.
- **Portfolio backtest**: one pool of shared cash rotated by rank across 3–20 symbols, comparing "rebalance by rank" (Top-K) and "low turnover" against buy-and-hold. The result opens with a few sentences: time in the market, whether costs exceeded profits, the difference from buy-and-hold, and whether profits came from a single symbol. "Fixed-pool replay" compares each rule's 5 / 10 / 20-day ranking performance on 60 stocks and 15 ETFs, with the last 30% of dates held out.

### Ranking

- **Factor lab**: tests whether a score can rank stocks; see below.
- **Scorecards**: while the server runs, it scans the fixed pools and the hot list 45 minutes after the NYSE close and archives the ranking (holidays and half days follow the 2026–2028 NYSE calendar). Returns are filled in 5 / 10 / 20 trading days later to measure rank IC and the high-minus-low spread.

### Forward

- **Version 0.2.1** repairs consecutive missing sessions in order and merges only previously missing symbols into frozen plans. The daily collection panel separates missing prices and insufficient history over 14 collection dates. Audited Yahoo and Nasdaq candles are quarantined when any OHLC difference exceeds both 0.5% and $0.01. Volume differences above 10% produce warnings. Valid new quotes wake the workers. The forward comparison separates raw signals from executed buys. Filter impact uses realized, cost-adjusted baseline-only trades over fully verified holding periods. Legacy fills never substitute for unavailable signal records.
- **Version 0.2.0** recalculates saved portfolio benchmark returns and drawdowns from starting capital on read. Keep `data/` during upgrades, stop the old process, run `npm ci && npm run build`, then restart. The health endpoint reports `release`.
- **Settlement and data quality** — Open positions, eligible entries and SPY require valid price ranges and positive volume. A missing or provisional candle holds the whole session for retry with the frozen plan. A verified Yahoo or Nasdaq observation can trigger another scan after the regular retries. Earlier selection snapshots remain in `selection_snapshots`. Fixed and rotating pool shortfalls appear in health checks.
- **Paper trading**: records only trading days after the account opens. After each close it builds the plan for the next open and freezes it before the open; fills happen at the next open. Records computed after the open are marked as after the fact. Details below.
- **Order preview**: turns the frozen plan into orders and runs the pre-trade risk checks on each (PASS / BLOCK with a reason code). Nothing is recorded or sent.

### Tools

- **Price alerts**: the reference stop and target are stored on the server and checked every 20 seconds (crypto quotes must be under 90 seconds old, US quotes under 5 minutes). A hit is visible on every device and raises a notification on the Mac running the server. These are not broker stop orders.
- **Options risk lens**: manual notes with time and source, marked stale after 24 hours; no options chain is connected.
- **Research library**: imports TXT / Markdown / Pine / JSON / CSV text for later rule writing; imported code is never executed.

## Baseline rules

1. **Dual EMA trend** (default): enter at the next open after the fast EMA crosses above the slow EMA; exit below the slow EMA or at the stop / target.
2. **Dual EMA · no target**: same entry; exits only by the ATR initial stop, a close below the slow EMA, or the maximum holding period.
3. **Dual EMA · trend aligned** (candidate): rule 2, entering only when close ≥ EMA10 ≥ EMA20 ≥ SMA50, EMA10 is rising, and price is less than 7 ATR above the 50-day line. Validated on daily bars only.
4. **20-bar breakout**: a close above the prior 20-bar high with the trend filter passing; enter at the next open.
5. **MACD cross below zero** (candidate): MACD (12/26/9) crosses above its signal line below zero; exit on the opposite cross, the ATR stop or the maximum holding period. In a 10-year daily retest the holdout gave +0.15R on average over 968 trades in the stock pool and +0.18R over 187 trades in the ETF pool. Validated on daily bars only.
6. **Fractal pullback · simplified Chan theory**: a bottom fractal confirmed by three completed bars, with a higher low above the slow EMA. It borrows only the fractal / pullback idea, without strokes, pivots or divergence. Negative expectancy in the 10-year retest; kept as a control.

| Horizon | Bars | Fast / slow EMA | Max holding | ATR stop multiple | Target R |
| --- | --- | --- | --- | --- | --- |
| Short | 1h | 12 / 36 | 30 bars | 1.8 | 2 |
| Medium | 1d | 20 / 60 | 40 bars | 2.2 | 2.5 |
| Long | 1d | 50 / 150 | 120 bars | 3 | 3 |

The match score on the page combines trend, recent direction and entry conditions. It is not a win rate or a calibrated probability.

## Backtest accounting

- Long only, no leverage, no shorting; one position per symbol, fractional shares.
- Stop distance is `max(ATR × multiple, entry × 1.5%)`, fixed at entry and never recomputed from later prices. Size is capped by both the position limit and the risk budget, and the risk estimate includes fees on both sides and exit slippage.
- A gap through the stop exits at the open plus adverse slippage; if one bar touches both stop and target, the stop counts first; a gap through the target earns no extra; if one bar confirms both entry and exit, the backtest stays flat.
- Positions are closed at the end with exit costs. After the 70/30 split each segment starts flat, warming up indicators with data before its start where available.
- The reference line is 100% buy-and-hold over the same period while the strategy holds at most 25% by default, so the two carry different risk and the comparison does not prove alpha. Beta, annualized alpha and appraisal ratio come from a per-bar regression (computed only for at least half a year).
- Risk measures: longest time under water, average return of the worst 1% of days, and the largest single-trade loss as a share of equity.
- Cost tolerance: the holdout is rerun at 0–4× costs and interpolated to the one-way cost at which the average R reaches zero.
- The 95% interval of the average R uses a t distribution and treats trades as independent; trades within a basket are correlated, so the true interval is wider. The Wilson win-rate interval is descriptive only.
- Each run stores the data snapshot, its SHA-256, parameters, engine version, trades and equity; old results are not recomputed when opened. Runs with segments under 10 bars or a holdout under 15 bars are refused; fewer than 30 trades triggers a small-sample warning.
- Not simulated: order book, partial fills, market impact, halts, dividend reinvestment and taxes. Many trials create selection bias; fresh sealed periods and forward tracking are still needed.

## Factor lab

A factor is one score per stock after each close. The lab tests whether it lines up with the return from buying at the next open and selling at the open h trading days later. It reads only the local cache, never goes online and never trades.

- **Universes**:
  - US market: common stocks still listed today, keeping each day only those with close ≥ $5 and 20-day average dollar volume ≥ $5 million — about 2,600 names and about 2 years of daily bars.
  - US long history: about 2,700 names and about 10 years of daily bars; development through 2022, holdout January 2023 to November 2024, with no overlap with the two-year sample.
  - US early years: June 2009 to November 2016, used only to re-test existing factors independently.
  - Fixed pool of 60: about 10 years of daily bars.
  - All contain only companies that still exist today, so survivorship bias applies; the $5 filter uses split-restored actual prices.
- **Factor library**: 18 factors, including momentum, reversal, low volatility, lottery effect, 52-week high, moving-average position, volume ratio, dollar volume, Amihud illiquidity, overnight gap, price-volume correlation, and the daily scores of the platform's own rules.
- **Custom expressions**: price and volume variables, SPY returns, SEC annual fields (gross profit, net income, cash flow, buybacks, issuance, total assets, market cap) and library factor IDs, with functions such as `delay`, `delta`, `ts_mean`, `ts_zscore`, `ts_corr`, `rank` and `zscore`. Expressions are parsed node by node with `ast`; no arbitrary code runs, and there is no way to reach future values.
- **Each test reports**: daily rank IC and its cumulative curve, Newey-West t (overlapping windows make daily ICs correlated, so a plain t is not used), ICIR; quintile returns and monotonicity; net value of the top 20% rebalanced every h days at 15 bps one way, against equal weight and SPY; turnover and 1–20 day decay; correlation with every library factor.
- **Against overfitting**:
  - Every "universe + expression + horizon" counts as one attempt, and records cannot be deleted. A new factor needs t ≥ 3.0, raised by Bonferroni as attempts grow, and old verdicts are re-judged at the current count.
  - A custom formula needs a written rationale first and cannot be edited afterwards; when its daily IC correlates ≥ 0.8 with an existing factor, the page warns that it is "basically the same bet".
  - Passing the development period needs all of: positive IC, t above the bar, monotonic quintiles, the top group beating equal weight after costs, still beating at 3× costs, still beating without the best fifth of the time, and at least 20 non-overlapping windows.
  - The holdout opens only after the development period passes, and only once; the horizon is chosen in advance, and changing it counts as a new attempt.
- **Calibration**: `python3 docs/experiments/factor_placebo.py us10 200` runs random scores through the same test to check that it does not call useless factors significant.
- **Results so far**: no factor has passed the development period in any of the three US universes; see the [review log from section 30 on](docs/REVIEW_2026-11.md) (Chinese).

## Paper trading

- Choose a fixed pool (60 US stocks / 15 ETFs), one rule, starting capital, risk per trade, position cap and leverage (total exposure 1 / 2 / 3×, with daily interest on borrowed cash).
- Size = risk per trade × equity at the open ÷ risk per share, then capped by the position and exposure limits. Default portfolio risk: equal risk across same-day candidates, a 2% cap on total stop risk, and a 25% cap per sector. Every fill records which limit set its size, and every skipped signal records why.
- **Leverage by market regime**: the account's multiple when RSP is in an uptrend on weekly and daily bars and VIX / VIX3M < 1, 1× when neutral, 0.5× when unfavorable. A 2018–2026 replay did not beat a fixed 1×.
- **Forward comparisons**: ETFs (MACD cross below zero vs. dual EMA no target) and US stocks (trend aligned vs. dual EMA no target), with identical parameters and risk limits. If either side fails to freeze its plan before the open, neither side trades by rule that day, and results are compared on the same booked dates.
- **Daily verification**: the pre-open plan, holdings, and cash recomputed trade by trade are recorded; days where both sides pass count toward a ten-day check.
- Splits adjust share counts and prices instead of booking a loss. The fixed pools are today's members, so survivorship bias applies.

## Order safety layer (no broker connected)

`backend/orders.py` is the gate any future broker connection must pass; today it serves only the order preview and tests:

- Client order IDs are derived from account, trading day, symbol and side, so a resent order is rejected as a duplicate.
- Pre-trade risk checks give PASS / BLOCK with a reason code per order; limits never block a closing order.
- One confirmation per order, bound to the order fingerprint and trading day at check time; a changed order or a new day needs a fresh check.
- A send ends as accepted, rejected or unknown; unknown orders are never resent, only queried by ID.
- Local and broker positions are compared before sending; a failed query or any difference pauses trading. Only broker objects declared as sandboxes are accepted; there is no live path.

## Data sources and limits

| Market | Source | Coverage |
| --- | --- | --- |
| US stocks / ETFs | Yahoo Finance public chart endpoint | Overview and scans: ~2 years daily, ~60 days hourly. Backtests: ~10 years daily, 730 days hourly. Delay unknown; not a consolidated real-time feed |
| Crypto | Coinbase Exchange public REST | Overview and scans: ~840 bars per timeframe. Backtests: ~10 years daily (limited by listing date), 1 year hourly. One exchange's USD spot |
| Crypto last price | Coinbase public WebSocket | Reconnects on drop, falls back to REST polling |
| Crypto trades | Coinbase public WebSocket + REST | Default list only; backfills the last 12–72 hours after downtime |
| Financial statements | SEC EDGAR public API | Used by the fundamental screen and the factor lab |

- Core features need no API key or subscription. All times are shown in New York time and marked ET; crypto daily bars roll over at UTC midnight.
- Failed updates keep the cache and mark it stale; missing US daily bars are judged with the 2026–2028 NYSE calendar.
- Adjusted and unadjusted prices are never mixed; backtests ignore dividends and taxes; splits, halts, delistings and data revisions need manual review. The security directory contains current listings only, so market-wide research carries survivorship bias.

## Scripts

| Command | Purpose |
| --- | --- |
| `python3 backend/backfill.py` | Download ~10 years of daily bars for liquid US stocks (factor lab long history, about an hour, resumable); `--early` downloads 2009–2016 |
| `python3 backend/company_facts.py` | Download annual SEC fields (about 200 requests) |
| `python3 backend/maintenance.py compact` | Compress old market cache rows and VACUUM; stop the server first; `--dry-run` only counts |
| `python3 backend/databento.py` | Check with your own Databento account whether US trades carry an aggressor side; the key goes in `data/databento-key.txt`, and a cost estimate comes before any download |

While running, the server also collects closing scans, books paper accounts and checks its own health: if a paper account was not booked, the fixed-pool scan did not finish, or crypto trade recording stopped for more than 15 minutes, the page shows a banner and the Mac raises a notification.

## Project layout

- `backend/`: HTTP server (`server.py`), market data and cache (`market.py`), rules and backtest engine (`strategy.py`), portfolio (`portfolio.py`), factors (`factors.py`), paper trading (`paper.py`), order safety layer (`orders.py`) and more.
- `src/`: React frontend. `main.tsx` is the shell (navigation, search, quick-start guide), `nav.tsx` holds page groups and routing, `shared.tsx` the formatting and data-fetching helpers, `charts.tsx` the price and equity charts, and `backtest.tsx` the strategy lab. Every other page has its own file (`research.tsx`, `selection.tsx`, `portfolio.tsx`, `factors.tsx`, `paper.tsx`, and so on); the selection, factor and paper-trading pages load on demand.
- `tests/`: `npm test` runs all unit tests — signal causality, fills and accounting, gaps, position caps, cache fallback, factors and paper trading. CI runs them on Python 3.9 and 3.13.
- `docs/` (Chinese): [research checklist](docs/RESEARCH_CHECKLIST.md) for any new rule or factor, [references and implementation limits](docs/RESEARCH.md), the [review log](docs/REVIEW_2026-11.md) with every change and experiment result, `experiments/` with reproducible research scripts, and `promo/` with the promo material.
- `data/`: local database, password and cache, ignored by git. Back it up by copying the whole folder while the server is stopped.

## License

Copyright 2026 Songjiechen-Nigel

Licensed under the [Apache License 2.0](LICENSE). Exception: `backend/indicators.py` and `src/indicators.ts` are ported from [piecioshka/tradingview-pine-scripts](https://github.com/piecioshka/tradingview-pine-scripts) and remain under MPL-2.0, as stated at the top of each file. Third-party components and fonts are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

For research and learning only. Not connected to any broker. Not investment advice.


---

[📡 free trading signals — daily picks](https://194-242-56-10.sslip.io/m/gh)

# Degensurvivorship

A daily-candle strategy workbench and paper ledger for a **survivor-selected historical sample of Solana pools**, including pools with no later observed trade before the capture. Each position uses its own pool’s USD candles. Configure stop-loss, take-profit, trailing exits and periodic rebalancing, then tick a simulated ledger against live CoinGecko onchain data. Results include costs and losses; they are not evidence of a tradable edge.

> On-chain data provided by [GeckoTerminal](https://www.geckoterminal.com), via [CoinGecko API](https://www.coingecko.com/en/api). SOL benchmark price data by [CoinGecko](https://www.coingecko.com).

## Hackathon submission (Long Tail, Trading & Financial Markets track)

- **Live demo (no API key):** <https://wray-lee.github.io/degensurvivorship/demo/> — the real UI on GitHub Pages, replaying three saved runs from the committed cohort and one recorded live paper tick. Any other setting needs the local server below.
- **Demo video (1:38):** [docs/demo.mp4](docs/demo.mp4) — problem, backtest UI, exits and rebalancing, a paper tick, and the limits.
- **Built during the hackathon:** the whole repository was created on 2026-12-05 in the 1–15 Dec build window; nothing predates 1 Dec.

### How CoinGecko API is used

The API is the data layer, not a garnish. Every number in the UI comes from these calls:

| Endpoint | What it supplies |
|---|---|
| `GET /onchain/networks/solana/tokens/{address}/pools?page=N` | Listing pages for the SOL, USDC and USDT quote tokens; the candidate pool universe. |
| `GET /onchain/networks/solana/pools/{address}/ohlcv/day` | Each pool's own daily USD candles: entry, exits, marks, volume filters and the 2% turnover cap. |
| `GET /coins/solana/market_chart` / `/market_chart/range` | SOL prices at UTC close instants for the benchmark attribution. |
| `GET /onchain/networks/solana/trending_pools` | Overlap evidence for the sample write-up only; never used for selection. |
| `GET /ping`, `GET /key` | Key validation and plan detection (Pro vs Demo base URL and header). |

Keyed calls go through `cgdata.Client`: it probes `/ping`, picks the Pro base/header for a paid key or the Demo base/header for a Demo key, retries temporary failures, and aborts on bad payloads instead of substituting empty data. The key stays in the server process; the browser never sees it. `.env.example` documents the single variable and no real key is committed.

### How Solana is used

The product is Solana-specific end to end: Solana mainnet pools from GeckoTerminal, SOL-quoted and USD-quoted pair handling, pool and base-mint addresses as the unit of selection (one venue per base mint), a SOL close-to-close benchmark allocation, and simulated ledger fills on Solana pool candles. Paper trading is accepted by the track FAQ, so there is no wallet connection or on-chain transaction.

## What was sampled?

The saved build requested **pages 1–200 for each of the SOL, USDC and USDT token-pool listings** on 2026-12-05. It deduplicated the returned pool addresses, checked each historical candidate's own daily candles, and retained pools that traded on 2026-10-22. This is **not a census or a point-in-time universe**: deeper pages exist, and pools delisted before capture cannot be recovered. December listing membership therefore selects the October/November replays. The listing order also reflects capture-time conditions, not entry-time conditions. Do not extrapolate a market-wide death rate from these rows.

| Capture stage | Count |
|---|---:|
| Unique pools on the 600 listing pages | 11,847 |
| Historical candidates checked for OHLCV | 8,209 |
| Entry-day traders retained | 4,644 |
| Retained traders absent from the trending-200 snapshot | 4,510 |
| Retained traders with an unavailable October 27 exit and no later observed trade | 15 |
| Retained traders with an unavailable November 20 exit and no later observed trade | 21 |

The retained traders were created between **2022-04-28 and 2026-10-22**. The denominator for both stopped-trading counts is **4,644**, not the listing count. All 8,209 requested candidate histories returned; observations end at 2026-12-05 00:00 UTC.

The saved file includes listing coverage, base and quote token addresses, creation date, entry-day volume, daily OHLCV covering a preceding week and 28 forward days (when available), and last observed trade. Per-entry calculations use only completed candles up to that entry, but membership comes from the later capture and future observations supply outcome labels. Display names such as **BTC / SOL** are unverified Solana token tickers, not evidence of a Bitcoin position; inspect the pool address and the exported base mint.

## How to read a run

1. **Entry and exit:** offset 0 enters at 2026-10-23 00:00 UTC, the close of the October 22 candle. A four-calendar-day hold exits October 27 00:00 UTC. Later offsets reselect from original cohort members that traded in the new entry candle. This close-fill convention assumes execution at the observed close; it is not a latency-aware execution simulation.
2. Rank by completed entry-day USD volume, momentum, reversal or the trend signal, then fill at that same candle's close. Ranking and filling share one observed close; this is a daily-close proxy, not an execution model. The trend signal requires four consecutive positive-volume completed candles, positive close-to-close momentum over three days, and entry-day volume above the mean of the preceding three days. It ranks qualifying assets by that momentum. Use at most one venue per base mint, regardless of quote. Stable/stable pairs are excluded. Filters use minimum entry-day volume and positive-volume days in the trailing week. This is a turnover/activity proxy; there is no historical transaction-count, distinct-trader, holder or reserve series here. Wash trading can pass it.
3. **Funding and impact:** equal cash sleeves, capped at 2% of entry-day turnover. Fees and entry slippage must fit each sleeve before any exit proceeds become available. Gross sales are also capped at 2% of turnover on the actual exit candle, including stop/target fills. The model writes off excess marked value at liquidation (`unsold_usd`); only the executed amount incurs exit fees and slippage. Slippage is half the order's share of that side's daily USD turnover, capped at 50%; fees are configurable per side. No historical reserve or constant-product fill is invented.
4. Interim holding marks carry the last positive-volume close through quiet or missing days. After an early exit, marks carry net realized cash. At a scheduled liquidation, a missing or zero-volume exit candle receives **zero recovery**, not a sale at a stale close. A later observed trade makes this a quiet exit, not an observed death. “Stopped trading” means no subsequent trade observed through the observation horizon, not permanent token death. Zero recovery is a conservative deadline liquidation scenario, not a claim about other venues or eventual sale value.
5. Assign each position’s SOL close-to-close benchmark move through its own exit date only to SOL-quoted notional. The remaining USD price change, turnover write-offs, slippage and fees reconcile to PnL. SOL/USDC follows the SOL base price but has no SOL **quote** allocation; cbBTC/USDC likewise receives none. These are arithmetic components, not estimated causal betas.
6. The saved report replays the same settings over non-overlapping windows within the 28-day history. A four-day hold has seven rounds; each starts with the same budget, re-ranks on its own entry candle and reports empty selections as cash. This is a **post-hoc sequential replay on one later-selected cohort**, not walk-forward validation: universe membership was not reconstructed at each date, and the settings were inspected against these outcomes. It is neither a point-in-time backtest nor a prospective trial, and establishes no predictive edge.

## Trading rules

Exit percentages and the rebalance interval default to 0, which disables them and preserves the original single-entry run. Stop-loss is relative to entry price. Take-profit is a limit above entry. The trailing level uses the highest high from previously completed holding candles, starting at entry price. A gap through a level fills at the open. When one candle touches both adverse and profit levels after opening between them, the adverse level wins. Exit timestamps identify the end of the triggering daily candle. Intraday touch ordering and executable liquidity remain unknown.

At each rebalance boundary, close every remaining holding and select again using only candles completed by that boundary. Net cash after fees and turnover-based slippage funds the next equal sleeves. Early exits stay in cash until that boundary. An empty selection stays in cash. The exported positions include entry/exit timestamps and exit reason. An asset may appear in several rounds. Universe rows always show the full-window deadline outcome for entry-day traders, while position rows show strategy exits.

### Saved results

These runs use the committed sample, $100 starting cash, up to five positions per entry round, 0.3% fee per side and the default activity/turnover filters. Every sequential round resets its budget. Trend rows compound rebalance proceeds within each run. These are descriptive, in-sample replays of a survivor-selected listing capture, not point-in-time or prospective performance.

| Configuration | First sequential round | Later sequential rounds (post-hoc) |
|---|---:|---|
| Volume, 4 days, exits disabled | −9.871% | −3.954%, −1.490%, −9.341%, −17.523%, −5.800%, −5.503% |
| Momentum, 4 days, exits disabled | +65.170% | −23.092%, −25.260%, −15.565%, +527.038%, +21.417%, +18.217% |
| Reversal, 4 days, exits disabled | −15.794% | +37.291%, −39.192%, −38.983%, −40.826%, +16.973%, −2.876% |
| Trend, 14 days, SL 10%, TP 25%, trailing 12%, rebalance 4 days | +0.634% | −35.646% |
| Trend, 28 days, same exits and rebalancing | −22.713% | Full saved window |

**Momentum outlier audit.** The +527.038% round (2026-11-08 to 2026-11-12) is dominated by one :3 / SOL pool (`GxYbNxjGR9mEuVzXsGBi2Y78RGkwBMRok4RS9sMUb8hE`). Its USD close rose from $0.00000419952 to $0.000117756 (+2,704.041%); about $19.94 of entry notional became a modeled $559.09 gross sale and **+$537.172 net PnL**. The other four positions together contributed **−$10.134**. Excluding that trade without a replacement, while keeping the original $100 budget and other fills unchanged, leaves **−10.134% ($89.87 ending equity)**; this is an arithmetic exclusion, not a rerun with a sixth-ranked pool. The sale was only 0.086% of the exit day's $650,195.54 turnover, so the 2% exit-side cap did not bind, but the modeled exit close was 47.442% below that day's high. A daily close does not establish an executable exit or the intraday path.

Daily OHLCV can exaggerate recoverability in tiny pools and extreme momentum outliers. These descriptive results include losing settings and reflect a capped, survivor-biased listing capture. Parameter comparisons after viewing outcomes establish no predictive edge or promise of profit.

## Run locally

Python 3.11+; the app uses the standard library. Install pytest to run tests.

```sh
python -m pytest -q
python cli.py --demo --output report.json
python server.py
```

Open http://127.0.0.1:8765. The saved sample works without a key. Use **Keep for comparison** before changing settings; **Export JSON** downloads the displayed run, including settings, round results, addresses and the universe. CLI and UI use the same validation and engine.

```sh
python cli.py --demo --start-day 4 --hold-days 4 --top 5 --rank volume --fee-pct 0.3 --min-active-days 3
python cli.py --live --hold-days 2 --output live-report.json
```

**Live is a current listing sample**, first 10 pages per token, not an archive. It keeps only candidates with a completed positive-volume entry candle. It is survivor-biased and has no forward observation period beyond the latest complete UTC day. Use the saved cohort for historical comparisons. Missing credentials or upstream failures return an actionable error; there is no silent substitution of saved data.

### Live paper ledger

Run from the project directory. The CLI and web UI share selection, exit and sizing rules with the backtester.

```sh
python cli.py --demo --rank trend --hold-days 14 --stop-loss-pct 10 --take-profit-pct 25 --trailing-stop-pct 12 --rebalance-days 4 --output strategy.json
python cli.py --paper --rank trend --stop-loss-pct 10 --take-profit-pct 25 --trailing-stop-pct 12 --rebalance-days 2 --ledger tmp/paper-ledger.json
python cli.py --paper --rank trend --stop-loss-pct 10 --take-profit-pct 25 --trailing-stop-pct 12 --rebalance-days 2 --ledger tmp/paper-ledger.json --loop
```

The first paper tick samples the first listing page for each quote token and buys at the latest completed UTC candle close. Later ticks fetch current onchain candles for candidates and every held pool, including holdings absent from current listings. Only current listings are eligible for new entries. They evaluate stop and target touches, scheduled liquidation, rebalancing and new entries. Each fill records its candle timestamp, observation time, address, price, notional, slippage, fee and cash delta. Sell fills include realized PnL. The ledger also stores cash, open positions and marked equity. Settled same-day retries return the saved ledger. If a required exit candle is missing, the position stays open and the next tick fetches fresh candles even on the same UTC day. If the candle remains absent for 6 hours after its close, the position is written off at zero recovery with reason `no candle after grace`; a present zero-volume candle also settles at zero. Settings are fixed for each ledger. Use another `--ledger` path to run another configuration.

`--loop` checks every 60 seconds until Ctrl-C and retries temporary CoinGecko failures. After downtime it processes held-position exits from completed candle history and starts any new sleeve at the current completed close. It skips entries at missed historical boundaries. Entry and touch fills use daily-price proxies, so a fill timestamp can precede the recorded observation time. A positive-volume close is carried for quiet holding marks. Paper defers an absent exit candle for that grace period before realizing the loss. The fixed historical replay instead assumes zero recovery immediately at a missing deadline.

In the UI choose **Paper ledger tick** and submit **Tick paper ledger**. It writes the project-local ignored `tmp/paper-ledger.json`. The UI reports fetching listings, candles and simulating fills. Cancel stops new upstream requests; requests already in flight may finish. **Export JSON** downloads the ledger including simulated fills. Keep the same settings when resuming this file. The CLI can poll continuously with `--loop`. Ledger writes use atomic replacement and an OS file lock. Upstream errors preserve the saved state. A corrupt or incompatible ledger returns an error. Keep each ledger on one operating system when multiple processes share it.

A fresh live verification took 24.6 seconds and recorded five simulated buys and $99.70 marked equity after entry costs. An immediate retry returned the same five fills without refetching. Newly entered positions require future completed UTC candles for live sell verification. Synthetic tests cover realized sells and restarts.

### CoinGecko API

Set `COINGECKO_API_KEY` in the process environment or a local ignored `.env`. Keyed runs probe `/ping`; the client uses the Pro base/header for a paid key and the Demo base/header for a Demo key. The verification key authenticated at `https://pro-api.coingecko.com/api/v3` using `x-cg-pro-api-key`; `GET /key` reported plan label `Other` and 500 requests/minute. No key is shipped or sent to the browser.

| Endpoint | Purpose |
|---|---|
| `/onchain/networks/solana/tokens/{address}/pools?page=N` | Enumerate current pool candidates containing each token |
| `/onchain/networks/solana/pools/{address}/ohlcv/day` | Per-pool base-token USD OHLCV, including empty intervals |
| `/coins/solana/market_chart` (live) or `/market_chart/range` (fixed historical dates) | SOL benchmark at UTC close instants |
| `/onchain/networks/solana/trending_pools` | Evidence of overlap only; never used for selection |
| `/ping`, `/key` | Authentication / paid-key usage |

Rebuild the **bounded** fixture with `python tools/build_cohort.py --pages 200 --cache tmp/build`. Omitting `--pages` enumerates to empty pages on every token; this can be extremely expensive. Failed pages or histories abort instead of masquerading as empty data. A rebuild against a changing listing will not have identical membership. For repeated runs on this exact sample, use the committed fixture.

## Static demo

`docs/demo/` is the same UI, built for GitHub Pages by `python tools/build_demo.py`. `docs/demo/demo.js` answers the app's `/api/runs` calls from the bundled runs in `docs/demo/runs/`; anything not bundled returns a message pointing at the local server. Rebuild it after changing `web/`:

```sh
python tools/build_demo.py
node tools/check_demo.cjs
```

`docs/demo/runs/paper.json` is a real recorded paper tick from 2026-12-05 07:24 UTC (five buys, $99.70 marked equity after entry costs), included so the paper view can be demonstrated without a key.

## Screenshots

Trend signal, a 14-day window, SL 10%, TP 25%, trailing 12% and four-day rebalancing. The equity curve and SOL benchmark credit are visible.

![Daily-candle strategy run](docs/screenshot-desktop.png)

The same strategy run in dark mode.

![Strategy in dark mode](docs/screenshot-dark.png)

The equity chart at a 358px viewport.

![Mobile equity curve](docs/screenshot-mobile.png)

A real CoinGecko paper tick with simulated fills in the local ledger.

![Live paper ledger](docs/screenshot-paper.png)

## Verification

`python -m pytest -q` covers candle timing, carried marks, gap and ambiguous exits, causal trailing levels and multi-day selection, rebalance funding, per-pool impact, quote-aware attribution, sequential windows, malformed payloads, strict JSON, ledger idempotence, atomic-write recovery, lock contention and upstream retries. `node --check web/app.js` checks browser syntax. Playwright was also checked manually for strategy settings, a real paper tick, same-day retry, cash-only and comparison states, cancellation of a live run, and the fills table at 390px. The screenshots above show the saved replay and fresh paper tick.

Historical preset results and live paper fills are exploratory simulation, not validated strategy performance. Actual order execution, intraday order-book liquidity and a multi-day prospective live sell remain unverified.

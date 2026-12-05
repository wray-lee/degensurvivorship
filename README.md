# Degensurvivorship

A survivorship-aware backtester for Solana DEX pools. It starts from every pool
that traded in one historical daily candle, prices every pool from its own
daily OHLCV, and keeps pools that stopped trading in the result instead of
deleting them.

> On-chain data provided by [GeckoTerminal](https://www.geckoterminal.com), via
> [CoinGecko API](https://www.coingecko.com/en/api).

Paper research only. It places no trades and makes no profit claim.

## What it does

- Ships a saved snapshot from **2026-10-22**: 1,634 Solana pools that traded
  that day, created between 2023 and 2026. The universe is every pool the
  listing exposes for SOL, USDC or USDT, not today's trending list. 1,512 of
  the 1,634 are not in the trending-200 list; 122 overlap.
- Entry is the close of the **2026-10-22** daily candle (2026-10-23 00:00 UTC).
  Exit is the close of the **2026-10-26** candle (2026-10-27 00:00 UTC) for a
  4-day hold. Every fill reads only candles that had already finished, so
  there is no intraday look-ahead.
- Keeps survivorship real: a pool that never trades again after the exit is
  kept and valued at its last observed close. The "Only pools launched that
  day" cohort holds **CDUF / USDT**, which traded on 2026-10-22 and never
  traded again. A zero-volume day that is followed by trading is reported as
  "no trades at exit", not as a death.
- Ranks by entry-day **volume**, **momentum** (entry candle vs the previous
  candle) or **reversal** (faded momentum).
- Sizes each buy at most 2% of the pool's entry-day traded volume and an equal
  share of cash. No historical reserve is invented; volume is the only causal
  liquidity number the API exposes for past days. Cash never goes negative.
- Attributes return to the SOL move over the same close-to-close window, each
  pool's own price move, volume slippage and taker fees. Components are
  computed directly and asserted to sum to the total.
- The result page shows an equity curve, per-position PnL, and the full
  universe with a filter box, so a pool outside the top picks can be inspected.

### Limits, stated plainly

- **The saved cohort is still a listing survivorship test.** GeckoTerminal
  removes pools from its listing. A pool that was delisted before 2026-12-05
  cannot be enumerated, so the saved universe is "every listed pool that traded
  on 2026-10-22". The README and the UI say so. Of the 2,961 pools enumerated,
  only 2 never traded again after 2026-10-27, so the bias the backtester
  corrects is real but small on this window.
- One rebalanced round. Liquidity is the entry-day volume; a pool whose volume
  collapses after entry is repriced by its own candles, not by reserve changes.
- Live mode is a present-day listing, so it is survivor-only by construction.
  It exists to show current numbers, not to test survivorship.
- Slippage is a volume-impact proxy (half the order's share of the day's
  volume, capped at 50% of the order). It is not a matched-order-book fill.

## Setup

Python 3.11+ (standard library only; pytest for tests). It runs from any
directory:

```bash
python -m pytest -q
python cli.py --demo --output report.json
python server.py
```

Open http://127.0.0.1:8765. "Saved cohort" runs offline from the committed
fixtures. "Live present-day listing" fetches the API keyed.

On Windows, use `python` (or the `py` launcher). `python3` is usually not on
PATH. `demo.sh` does the same three steps.

### API key

Put COINGECKO_API_KEY in a .env file in this folder or a parent folder (the
repo's parent workspace already has one). The client reads it in-process only.
Keys starting with `CG-` are paid Pro/Analyst keys: they are sent to
https://pro-api.coingecko.com/api/v3 with the x-cg-pro-api-key header. Any
other key is a Demo key on https://api.coingecko.com/api/v3 with
x-cg-demo-api-key. If a `CG-` shaped key is rejected by the paid base, the
client retries once on the public base.

The shipped key was checked at build time: `GET /key` returned a Pro plan with
a 500 req/min limit.

## How CoinGecko API is used

| Endpoint | Use |
| --- | --- |
| /onchain/networks/solana/tokens/{SOL,USDC,USDT}/pools?page=N | Cohort census: every listed pool for the three quote assets |
| /onchain/networks/solana/pools/{address}/ohlcv/day | Per-pool daily candles (include_empty_intervals=true) |
| /onchain/networks/solana/pools?page=N and /new_pools | Live universe sample |
| /onchain/networks/solana/trending_pools?page=N | Evidence only: overlap check at build |
| /coins/solana/market_chart | SOL close-to-close move for attribution |
| /key, /ping | Key tier and rate limit |

The saved snapshot in fixtures/cohort_t0.json was built by
`python tools/build_cohort.py` on 2026-12-05. Most pools carry 5 daily candles
(2026-10-22..26); each pool entry also keeps its last traded day. Fixtures are
generated, never hand-edited. `fixtures/trending_at_build.json` records the
trending-200 list captured at the same moment, so the overlap is reproducible.

## How Solana is used

All pool addresses, timestamps, volumes and OHLCV come from the Solana network
on the CoinGecko onchain API. Each fill is a constant-product-swap-sized order
against the entry-day pool volume. The backtest is paper-only: no wallet
connection or signing, which the bounty rules explicitly permit.

## Screenshots

Saved cohort, "Only pools launched that day" holding the dead pool
(Playwright, 2026-12-05):

![Result with equity curve, attribution and positions](docs/screenshot-desktop.png)

The saved cohort, 390px wide: the form, metrics and dashboard tables stack;
the universe table keeps its columns in a scrollable box.

![Mobile stacked layout](docs/screenshot-mobile.png)

Dark colour scheme, volume-ranked saved cohort.

![Dark mode](docs/screenshot-dark.png)

## Demo script

`demo.sh` runs the tests, the CLI report and the local web UI. No video is
bundled; record the terminal and browser while running it.

## Tests

```bash
python -m pytest -q
```

48 tests. The ones that guard the headline claims:

- the cohort is a census of the listing and most of it is **not** in today's
  trending list;
- a pool that is dead at exit is kept and marked, and a quiet day followed by
  trading is **not** called dead;
- entry and exit are the closes of the candles ending at t0 and t1, not the
  candles starting there;
- SOL attribution uses those closes (about -2.68 on the saved run, not -5.31);
- attribution components are direct and reconcile;
- cash never goes negative at a tiny budget and high fees;
- the live window drops the in-progress UTC day and is reproducible;
- every bad request (negative/zero/1e309 budget, top=0, hold beyond the
  cohort, live as a string, bad rank) is a 400 with a readable error, and a
  zero-match run is reported as a failure, never as success;
- the API payload parses as strict JSON (no NaN or Infinity).

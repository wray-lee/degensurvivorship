# Degensurvivorship

A survivorship-aware backtester for Solana DEX pools. It starts from a real
historical snapshot of the pool universe, prices every selected pool from its
own daily OHLCV, and keeps pools that stop trading in the PnL instead of
deleting them.

> On-chain data provided by [GeckoTerminal](https://www.geckoterminal.com), via [CoinGecko API](https://www.coingecko.com/en/api).

This is a paper-research tool. It does not place trades and makes no profit claim.

## What it does

- Ships a saved t0 snapshot from **2026-10-22 00:00 UTC**: 142 Solana pools that
  traded that day, created between 2023 and 2026, each with its own daily
  candles. The universe is not a single "new pools" batch.
- Selects the highest-volume eligible pools and buys each at its own t0 close,
  selling at its own t0 + hold-days close. There is no SOL-beta proxy applied to
  a pool's USD price.
- Keeps survivorship real: a pool with zero volume on the exit day, or candles
  that stop before it, is marked "dead at exit" and valued at its last observed
  close. In the shipped snapshot that is ZEC / USDC
  (8WFduUYU7i..., $52k reserve), which traded 2026-10-22 and had no trades on
  2026-10-26.
- Sizes each buy at most 2% of pool reserve and at most an equal share of cash
  (notional + slippage + fee). Cash can never go negative.
- Attributes return to the SOL move over the same calendar days, each pool's own
  price move, constant-product slippage, and taker fees. The components sum to
  the total.
- --hold-days is calendar days. The saved cohort carries 4 days of forward
  candles; live mode uses the last complete UTC day for any hold length.

### Limits, stated plainly

- One rebalanced round, not a full multi-period venue simulator.
- Liquidity is measured once at entry. A pool whose reserve dries up after entry
  is only repriced by its own candles, not by reserve changes.
- The saved cohort is a fixed historical snapshot. "Pools in universe" counts it
  as of t0; pools born after t0 are not in it.
- The demo mode needs no key. Live mode needs a CoinGecko key with onchain
  access.

## Setup

Python 3.11+ (standard library only; pytest for tests).

```bash
cd F:/Projects/eco/tmp/hack/coingecko-trading
python -m pytest -q
python cli.py --demo --output report.json
python server.py
```

Open http://127.0.0.1:8765. "Saved t0 cohort" runs offline from the committed
fixtures. "Live keyed cohort" fetches trending Solana pools, each pool's own
daily candles, and the SOL chart.

### API key

Put COINGECKO_API_KEY in a .env file (this folder or the parent workspace).
The client reads it in-process only. Keys starting with CG- are paid
Pro/Analyst keys: they are sent to https://pro-api.coingecko.com/api/v3 with
the x-cg-pro-api-key header. Any other key is treated as a Demo key on
https://api.coingecko.com/api/v3 with x-cg-demo-api-key. The public base
rejects a paid key with error 10010, so the two must not be mixed.
Client.ping() and Client.key_usage() (plan, rate limit, remaining calls) check
which tier a key belongs to. If a CG- shaped key is rejected by the paid base,
the client retries once on the public base as a Demo key.

## How CoinGecko API is used

| Endpoint | Use |
| --- | --- |
| /onchain/networks/solana/trending_pools?page=N | Live pool universe (10 pages of 20) |
| /onchain/networks/solana/pools/{address}/ohlcv/day | Per-pool daily candles (include_empty_intervals=true) |
| /coins/solana/market_chart | SOL move for market attribution |
| /key | Plan, rate limit, and remaining calls for a Pro key |

The saved snapshot in fixtures/cohort_t0.json and
fixtures/sol_market_chart.json was captured with these calls. Every screen
showing data carries the attribution line. See the
[CoinGecko attribution guide](https://brand.coingecko.com/resources/attribution-guide).

## How Solana is used

All pool addresses, reserves, volumes and OHLCV come from the Solana network on
the CoinGecko onchain API. Sizing reflects Solana DEX constant-product liquidity.
The backtest is paper-only: no wallet connection or signing, which the bounty
rules explicitly permit ("mainnet, devnet, and paper trading are all permitted").

## Screenshots

Saved cohort, one click on "Run backtest" (Playwright, 2026-12-05):

![Result panel with attribution and positions](docs/screenshot-desktop.png)

Narrow viewport (390px): the tables stack with their labels.

![Mobile stacked tables](docs/screenshot-mobile.png)

Dark colour scheme.

![Dark mode](docs/screenshot-dark.png)

## Demo script

demo.sh runs the tests, the CLI report, and the local web UI. No video is
bundled; record the terminal and browser while running it.

## Tests

```bash
python -m pytest -q
```

Seventeen tests cover slippage monotonicity, the historical cohort and its
observed exit death, per-pool pricing against the SOL move, calendar-day holds,
no-trade exits without an invented haircut, cash never going negative,
attribution conservation, malformed request payloads, Pro/Demo key routing, and
the demo API end to end.

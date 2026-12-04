# Degensurvivorship

A survivorship-bias-free backtester for Solana DEX pools. It keeps the entire pool universe captured at t0, including pools with zero reserve or zero volume, and reports where the return came from.

> On-chain data provided by [GeckoTerminal](https://www.geckoterminal.com), via [CoinGecko API](https://www.coingecko.com/en/api). Price proxy data by CoinGecko API.

This is a paper-research tool. It does not place trades and makes no profit claim.

## What it does

- Reads newly listed Solana pools from the CoinGecko onchain new-pools endpoint.
- Uses `reserve_in_usd` and `volume_usd.h24` as risk inputs instead of deleting dead pools.
- Prices pool entries from the pool own OHLCV when available, otherwise uses the SOL market chart as a documented proxy.
- Sizes each fill at most 2% of pool reserve and charges a constant-product slippage cost: `order^2 / (reserve - order)`.
- Attributes return to market beta, liquidity plus idiosyncratic move, slippage, and fees. The four components sum to total return.

### Limits, stated plainly

- The public demo permits the new-pools list without a key. Pool detail and OHLCV endpoints require a Demo key; without one, the app uses the saved 30-day SOL market chart proxy and flags dead-at-exit pools when a supplied candle has zero volume.
- The demo is one rebalanced round with a configurable hold window, not a full multi-period venue simulator.
- Liquidity is measured once at entry. Pools whose reserve dries up after entry are not repriced unless their own OHLCV is supplied.

Built from 1 Dec 2026 onwards as a separate project in `F:/Projects/eco/tmp/hack/coingecko-trading`. Earlier `backtest.py` and `engine.py` in the parent `eco` directory inspired the loop and risk-visible reporting; no unrelated code was copied.

## Setup

Python 3.11+ (standard library only; pytest for tests).

```bash
cd F:/Projects/eco/tmp/hack/coingecko-trading
python -m pytest -q
python cli.py --demo --output report.json
python server.py
```

Open http://127.0.0.1:8765. Choose "Saved snapshot" to avoid API rate limits, or "Live public endpoints" to fetch the current new-pools list and SOL market chart.

For keyed endpoints, copy `.env.example` to `.env` and set `COINGECKO_API_KEY`. The CLI also reads that variable via `cgdata.Client`. Never commit the key.

## How Coingecko API is used

| Endpoint | Use |
| --- | --- |
| `/onchain/networks/solana/new_pools` | Pool universe, reserve, 24h volume, creation time |
| `/onchain/networks/{network}/pools/{address}` | Current pool reserve and price when keyed (`Client.pool`) |
| `/onchain/networks/{network}/pools/{address}/ohlcv/day` | Per-pool candles when keyed (`Client.ohlcv`) |
| `/coins/solana/market_chart` | Public SOL price proxy for the demo run |

Snapshots are saved in `fixtures/`. Every screen showing data carries the attribution line. See the [CoinGecko attribution guide](https://brand.coingecko.com/resources/attribution-guide).

## How Solana is used

All pool addresses, reserves, volumes and OHLCV come from the Solana network on CoinGecko onchain API. The sizing model reflects Solana DEX constant-product liquidity. The backtest is paper-only: no wallet connection or signing, which the bounty rules explicitly permit ("mainnet, devnet, and paper trading are all permitted").

## Demo script

`demo.sh` runs the three-minute story: tests, CLI report, and the local web UI. No video is bundled; record the terminal and browser while running it.

## Tests

```bash
python -m pytest -q
```

Nine tests cover slippage monotonicity, dead-pool retention and exclusion, attribution conservation, malformed payloads, demo key headers, and budget-dependent returns.

## Screenshots

Screenshots are intentionally not committed here because the demo uses a local server. Run `python server.py`, open the UI, and capture the result panel with the data table.

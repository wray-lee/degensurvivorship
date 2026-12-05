# Long Tail submission — Trading & Financial Markets track

**Listing:** https://superteam.fun/earn/listing/long-tail-trading-and-financial-markets-with-coingecko-data
**Deadline:** 15 Dec 2026 (counter showed 10d at time of writing). **Submit yourself** with the listing's *Submit Now* button; it requires a logged-in Superteam account and a Turnstile check.

## What the listing asks for, and where it is

| Requirement | Status |
|---|---|
| Live app or demo link | https://blog.wray7.top/degensurvivorship/demo/ — the real UI, served by GitHub Pages, replaying three saved runs from the committed cohort and one recorded live paper tick. No API key, nothing deployed that consumes it. |
| Public GitHub repo | https://github.com/wray-lee/degensurvivorship (public, `main`) |
| Demo video, up to 3 min, on YouTube/Loom/X, viewable by link | 1:38, 1280x720 H.264, attached to release v1.0.0: https://github.com/wray-lee/degensurvivorship/releases/download/v1.0.0/demo.mp4 — **this is a direct file link, not one of the three named hosts.** If the form rejects it, upload `docs/demo.mp4` to YouTube (unlisted) or X and use that URL. |
| README with setup steps and `.env.example` | In the repo; `.env.example` contains only `COINGECKO_API_KEY=` |
| "How CoinGecko API is used" section | README → Hackathon submission → How CoinGecko API is used (endpoint table) |
| "How Solana is used" section | README → How Solana is used |
| Two to four screenshots or GIFs | README → Screenshots (four PNGs in `docs/`) |
| What was built from 1 Dec (pre-existing projects only) | Whole repo created 2026-12-05; stated in the README section |
| CoinGecko attribution wherever data is shown | UI header/footer and every result panel credit GeckoTerminal via CoinGecko API and CoinGecko SOL prices |
| Never commit API keys | Scanned the tree and full git history for the key value: no hits. `.env` and `tmp/` (local ledgers) are ignored. |

Tweets are not a formal deliverable; the listing only suggests "build in public" on X and tags `@coingecko_api` / `@superteam`.

## Paste-ready text

**Title:** Degensurvivorship — a Solana pool backtester that keeps the dead pools in

**One-liner:** A daily-candle backtester and paper ledger for Solana pools that prices every position from its own CoinGecko onchain candles and gives missing exit-day trades zero recovery, so survivor bias is visible instead of hidden.

**Description:**

Most Solana backtests are run on today's pool listings, so tokens that stopped trading quietly disappear and the results look better than they were. Degensurvivorship starts from a saved capture of 11,847 Solana pools (pages 1–200 for the SOL, USDC and USDT listings), keeps the 4,644 that traded on the entry day, and replays them with each pool's own daily USD candles from CoinGecko onchain.

What it does:
- Ranks by entry-day volume, momentum, reversal, or a 3-day momentum + rising-volume trend signal.
- Stop-loss, take-profit, trailing stop and periodic rebalancing, with gap-open fills and adverse-first touches on daily candles.
- Costs that reconcile: 0.3% fee per side, slippage from each order's share of that side's daily turnover, and gross exits capped at 2% of the exit candle's turnover. Everything unsold is written off and labelled.
- Missing exit-day trades get zero recovery, and stopped-trading pools stay in the table instead of being dropped.
- A live paper ledger ticks the same rules against current CoinGecko data, with an atomic, locked local file and idempotent same-day retries.

Honest results from the committed cohort: trend with 10% SL / 25% TP / 12% trailing and 4-day rebalancing returned +0.63% over 14 days against a −13.82% SOL move; the next sequential window was −35.65%; volume ranking over 4 days was −9.87%; a momentum round shows +527% that is one outlier pool which modelled at a close 47% below that day's high. All windows and the outlier audit are in the README. This is a survivor-selected retrospective replay, not a point-in-time backtest and not a claim of edge.

**How the CoinGecko API is used:**
- `/onchain/networks/solana/tokens/{address}/pools` — enumerate pool candidates per quote token.
- `/onchain/networks/solana/pools/{address}/ohlcv/day` — per-pool daily USD candles for entry, exits, marks, volume filters and the turnover cap.
- `/coins/solana/market_chart` and `/market_chart/range` — SOL prices at UTC close for benchmark attribution.
- `/onchain/networks/solana/trending_pools` — overlap evidence for the write-up only.
- `/ping` and `/key` — key validation and Pro/Demo routing. The key never reaches the browser.

**Links:**
- Repo: https://github.com/wray-lee/degensurvivorship
- Live demo: https://blog.wray7.top/degensurvivorship/demo/
- Video: https://github.com/wray-lee/degensurvivorship/releases/download/v1.0.0/demo.mp4
- Release: https://github.com/wray-lee/degensurvivorship/releases/tag/v1.0.0

## What you must do

1. Log in to Superteam Earn and open the listing, then **Submit Now**.
2. Paste the title, one-liner and description above; put the repo link in the GitHub field, the Pages URL in the live-app field, and the video URL in the video field (re-host on YouTube/X first if the form insists).
3. Solve the Turnstile check and press submit. Nothing else is outstanding.

"""CLI: python cli.py --demo | --live"""
from __future__ import annotations

import argparse
import json

from backtester import BacktestConfig, report, run
from cgdata import (Client, cohort_market_window, cohort_t0, fixture_candles,
                    live_window, load_fixture_pools, market_chart_fixture,
                    pools_with_candles)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Solana DEX survivorship-bias backtester")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--demo", action="store_true", help="use saved t0 cohort snapshots")
    mode.add_argument("--live", action="store_true", help="fetch keyed cohort and own OHLCV")
    ap.add_argument("--budget", type=float, default=100.0)
    ap.add_argument("--min-liquidity", type=float, default=1000.0)
    ap.add_argument("--min-volume", type=float, default=100.0)
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--hold-days", type=int, default=4)
    ap.add_argument("--output", default="report.json")
    a = ap.parse_args(argv)
    if a.hold_days < 1:
        ap.error("--hold-days must be at least 1")

    if a.demo:
        t0, max_hold = cohort_t0()
        if a.hold_days > max_hold:
            ap.error(f"saved cohort carries {max_hold} days after t0")
        pools = load_fixture_pools()
        candles = fixture_candles()
        market = cohort_market_window(market_chart_fixture(), a.hold_days, t0)
        source = f"Snapshot: CoinGecko API / GeckoTerminal, t0 {t0} UTC"
    else:
        client = Client()
        candidates = [p for p in client.trending_pools()
                      if p.reserve_usd >= a.min_liquidity and p.volume_24h_usd >= a.min_volume]
        market = live_window(client, a.hold_days)
        candles = pools_with_candles(client, candidates, market[0].ts, max(a.top, 30))
        pools = [p for p in candidates if p.address in candles]
        source = "Live: CoinGecko API / GeckoTerminal (" + client.header + ")"
    cfg = BacktestConfig(budget_usd=a.budget, min_liquidity_usd=a.min_liquidity,
                         min_volume_24h_usd=a.min_volume, top_n=a.top,
                         hold_days=a.hold_days)
    out = report(run(pools, market, candles, cfg=cfg))
    out["data_source"] = source
    out["attribution_notice"] = "On-chain data provided by GeckoTerminal, via CoinGecko API"
    with open(a.output, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2)
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

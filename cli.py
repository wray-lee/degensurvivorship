"""CLI: python cli.py --demo | --live | --input FILE"""
from __future__ import annotations

import argparse
import json

from backtester import BacktestConfig, report, run
from cgdata import Client, load_fixture_pools, market_chart_fixture


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Solana DEX survivorship-bias backtester")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--demo", action="store_true", help="use saved CoinGecko snapshots")
    mode.add_argument("--live", action="store_true", help="fetch live public new pools + SOL market chart")
    ap.add_argument("--budget", type=float, default=100.0)
    ap.add_argument("--min-liquidity", type=float, default=1000.0)
    ap.add_argument("--min-volume", type=float, default=100.0)
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--hold-days", type=int, default=1)
    ap.add_argument("--output", default="report.json")
    a = ap.parse_args(argv)

    if a.demo:
        pools = load_fixture_pools()
        market = market_chart_fixture()
    else:
        client = Client()
        pools = client.new_pools()
        market = client.market_chart()
    cfg = BacktestConfig(budget_usd=a.budget, min_liquidity_usd=a.min_liquidity,
                         min_volume_24h_usd=a.min_volume, top_n=a.top,
                         hold_days=a.hold_days)
    result = run(pools, market, cfg=cfg)
    out = report(result)
    out["data_source"] = ("Snapshot: CoinGecko API / GeckoTerminal, captured 2026-12-05 "
                          if a.demo else "Live: CoinGecko API / GeckoTerminal")
    out["attribution_notice"] = "On-chain data provided by GeckoTerminal, via CoinGecko API"
    with open(a.output, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2)
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

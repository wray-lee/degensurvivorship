"""CLI: python cli.py --demo | --live"""
from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone

from backtester import BacktestConfig, report, run
from cgdata import (DAY, Client, cohort_meta, cohort_t0, fixture_candles,
                    fixture_market, latest_complete_midnight, live_candidates,
                    load_fixture_pools, market_points, pools_with_candles)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Solana DEX survivorship-aware backtester")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--demo", action="store_true", help="use the saved historical cohort")
    mode.add_argument("--live", action="store_true", help="fetch a fresh venue census")
    ap.add_argument("--budget", type=float, default=100.0)
    ap.add_argument("--min-volume", type=float, default=100.0)
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--hold-days", type=int, default=4)
    ap.add_argument("--rank", choices=("volume", "momentum", "reversal"), default="volume")
    ap.add_argument("--cohort", choices=("all", "new"), default="all",
                    help="all pools that traded at t0, or only pools launched that day")
    ap.add_argument("--output", default="report.json")
    a = ap.parse_args(argv)
    if a.budget <= 0:
        ap.error("--budget must be positive")
    if a.min_volume < 0:
        ap.error("--min-volume cannot be negative")
    if a.top < 1:
        ap.error("--top must be at least 1")
    if a.hold_days < 1:
        ap.error("--hold-days must be at least 1")

    if a.demo:
        t0, max_hold = cohort_t0()
        if a.hold_days > max_hold:
            ap.error(f"the saved cohort carries {max_hold} days after t0")
        meta = cohort_meta()
        pools, candles = load_fixture_pools(), fixture_candles()
        if a.cohort == "new":
            pools = [p for p in pools if (p.created_at or "")[:10] == meta["snapshot_day"]]
            candles = {p.address: candles[p.address] for p in pools}
        market = fixture_market()[:a.hold_days + 1]
        source = f"Saved: CoinGecko onchain, snapshot day {meta['snapshot_day']}"
    else:
        now = time.time()
        exit_ts = latest_complete_midnight(now)
        t0 = exit_ts - a.hold_days * DAY
        client = Client()
        candidates = live_candidates(client)
        pools, candles = pools_with_candles(client, candidates, t0, exit_ts, now)
        if a.cohort == "new":
            day = datetime.fromtimestamp(t0 - DAY, timezone.utc).date().isoformat()
            pools = [p for p in pools if (p.created_at or "")[:10] == day]
            candles = {p.address: candles[p.address] for p in pools}
        market = market_points(client, t0, exit_ts)
        source = "Live: CoinGecko onchain (" + client.header + ")"

    if not pools:
        ap.error("no pools matched the chosen cohort")
    cfg = BacktestConfig(budget_usd=a.budget, min_volume_usd=a.min_volume,
                         top_n=a.top, hold_days=a.hold_days, rank=a.rank)
    out = report(run(pools, market, candles, cfg=cfg))
    out["data_source"] = source
    out["attribution_notice"] = "On-chain data provided by GeckoTerminal, via CoinGecko API"
    out["entry_utc"] = datetime.fromtimestamp(t0, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    out["exit_utc"] = datetime.fromtimestamp(market[-1].ts, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    with open(a.output, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2)
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

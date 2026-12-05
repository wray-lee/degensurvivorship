"""CLI for the same validated backtest entry point used by the web UI."""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from cgdata import CoinGeckoError
from server import run_backtest


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Solana DEX historical listing-sample backtester")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--demo", action="store_true", help="saved historical cohort")
    mode.add_argument("--paper", action="store_true", help="tick a persistent simulated daily-candle ledger")
    mode.add_argument("--live", action="store_true", help="current 10-page-per-token sample")
    ap.add_argument("--budget", type=float, default=100.0)
    ap.add_argument("--min-volume", type=float, default=100.0)
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--hold-days", type=int, default=4)
    ap.add_argument("--start-day", type=int, default=0)
    ap.add_argument("--fee-pct", type=float, default=0.3)
    ap.add_argument("--min-active-days", type=int, default=1)
    ap.add_argument("--rank", choices=("volume", "momentum", "reversal", "trend"), default="volume")
    ap.add_argument("--stop-loss-pct", type=float, default=0)
    ap.add_argument("--take-profit-pct", type=float, default=0)
    ap.add_argument("--trailing-stop-pct", type=float, default=0)
    ap.add_argument("--rebalance-days", type=int, default=0)
    ap.add_argument("--cohort", choices=("all", "new"), default="all")
    ap.add_argument("--ledger", default="tmp/paper-ledger.json")
    ap.add_argument("--loop", action="store_true", help="paper mode: tick every 60 seconds until Ctrl-C")
    ap.add_argument("--output", default="report.json")
    args = vars(ap.parse_args(argv))
    output = Path(args.pop("output"))
    args.pop("demo")
    paper = args.pop("paper")
    ledger, loop = Path(args.pop("ledger")), args.pop("loop")
    if loop and not paper:
        ap.error("--loop requires --paper")
    try:
        if paper:
            from paper import tick
            while True:
                try:
                    out = tick(ledger, args)
                except CoinGeckoError:
                    if not loop:
                        raise
                    print("CoinGecko unavailable. Retrying paper tick in 60 seconds.", file=sys.stderr, flush=True)
                    time.sleep(60)
                    continue
                print(json.dumps({"ledger": str(ledger), "last_ts": out["last_ts"],
                      "equity_usd": out["equity_usd"], "fills": len(out["fills"])}, allow_nan=False), flush=True)
                if not loop:
                    return 0
                time.sleep(60)

        out = run_backtest(args)
    except CoinGeckoError:
        ap.error("CoinGecko is unavailable. Check your key and quota, retry later, or choose --demo.")
    except KeyboardInterrupt:
        return 0
    except OSError:
        ap.error("Could not read or write the local output or ledger. Check its path and permissions.")
    except ValueError as e:
        ap.error(str(e))
    text = json.dumps(out, indent=2, allow_nan=False)
    pending = output.with_suffix(output.suffix + ".pending")
    pending.write_text(text, encoding="utf-8")
    pending.replace(output)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

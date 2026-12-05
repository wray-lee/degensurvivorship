"""Static UI + JSON API for the backtester. No framework dependencies."""
from __future__ import annotations

import json
import math
import time
from datetime import datetime, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from backtester import BacktestConfig, report, run
from cgdata import (DAY, Client, CoinGeckoError, cohort_meta, cohort_t0,
                    fixture_candles, fixture_market, latest_complete_midnight,
                    live_candidates, load_fixture_pools, market_points,
                    pools_with_candles)

ROOT = Path(__file__).parent
RANKS = ("volume", "momentum", "reversal")
COHORTS = ("all", "new")


def _number(body: dict, key: str, default, lo: float, hi: float) -> float:
    value = body.get(key, default)
    if isinstance(value, bool):
        raise ValueError(f"{key} must be a number")
    try:
        value = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{key} must be a number")
    if not math.isfinite(value):
        raise ValueError(f"{key} must be a finite number")
    if not lo <= value <= hi:
        raise ValueError(f"{key} must be between {lo:g} and {hi:g}")
    return value


def _integer(body: dict, key: str, default, lo: int, hi: int) -> int:
    value = _number(body, key, default, lo, hi)
    if value != int(value):
        raise ValueError(f"{key} must be an integer")
    return int(value)


def _iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _day(ts: int) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).date().isoformat()


def _filter_cohort(pools, candles, cohort: str, snapshot_day: str):
    if cohort == "new":
        pools = [p for p in pools if (p.created_at or "")[:10] == snapshot_day]
        candles = {p.address: candles[p.address] for p in pools}
    return pools, candles


def demo_run(body: dict) -> dict:
    t0, max_hold = cohort_t0()
    hold = _integer(body, "hold_days", max_hold, 1, max_hold)
    meta = cohort_meta()
    pools, candles = load_fixture_pools(), fixture_candles()
    pools, candles = _filter_cohort(pools, candles, body.get("cohort", "all"),
                                    meta["snapshot_day"])
    market = fixture_market()[:hold + 1]
    return {
        "pools": pools,
        "candles": candles,
        "market": market,
        "hold": hold,
        "mode": "saved historical cohort",
        "data_source": "Saved cohort: CoinGecko onchain snapshot, built " + meta["captured_at"][:10],
        "t0": t0,
        "universe_rule": meta["universe_rule"],
    }


def live_run(body: dict) -> dict:
    hold = _integer(body, "hold_days", 4, 1, 30)
    now = time.time()
    exit_ts = latest_complete_midnight(now)
    t0 = exit_ts - hold * DAY
    client = Client()
    candidates = live_candidates(client)
    pools, candles = pools_with_candles(client, candidates, t0, exit_ts, now)
    pools, candles = _filter_cohort(pools, candles, body.get("cohort", "all"), _day(t0 - DAY))
    market = market_points(client, t0, exit_ts)
    return {
        "pools": pools,
        "candles": candles,
        "market": market,
        "hold": hold,
        "mode": "live present-day listing (survivors only)",
        "data_source": "Live: CoinGecko onchain (" + client.header + ")",
        "t0": t0,
        "universe_rule": "Present-day venue listing with trades in the last completed day "
                         "before t0; a pool removed from the listing cannot appear here.",
    }


def run_backtest(body: dict) -> dict:
    if not isinstance(body, dict):
        raise ValueError("request body must be a JSON object")
    live = body.get("live", False)
    if not isinstance(live, bool):
        raise ValueError("live must be true or false")
    rank = body.get("rank", "volume")
    if rank not in RANKS:
        raise ValueError("rank must be one of: " + ", ".join(RANKS))
    cohort = body.get("cohort", "all")
    if cohort not in COHORTS:
        raise ValueError("cohort must be one of: " + ", ".join(COHORTS))
    if "hold_days" in body:
        _integer(body, "hold_days", 4, 1, 30 if live else 4)
    budget = _number(body, "budget", 100.0, 1.0, 1_000_000.0)
    min_volume = _number(body, "min_volume", 100.0, 0.0, 1e12)
    top = _integer(body, "top", 5, 1, 50)

    data = live_run(body) if live else demo_run(body)
    if not data["pools"]:
        raise ValueError("No pools matched: the chosen cohort has no pool with "
                         "trading in the entry day. Try 'All t0 traders'.")

    cfg = BacktestConfig(
        budget_usd=budget,
        min_volume_usd=min_volume,
        top_n=top,
        hold_days=data["hold"],
        rank=rank,
    )
    out = report(run(data["pools"], data["market"], data["candles"], cfg=cfg))
    if out["pools_selected"] == 0:
        raise ValueError(f"No pools matched your filters (min volume {min_volume:,.0f} USD). "
                         "Lower the minimum volume or choose another cohort.")
    entry_ts = data["t0"]
    exit_ts = data["market"][-1].ts
    out.update({
        "mode": data["mode"],
        "data_source": data["data_source"],
        "universe_rule": data["universe_rule"],
        "cohort": cohort,
        "rank": rank,
        "entry_utc": _iso(entry_ts),
        "exit_utc": _iso(exit_ts),
    })
    return out


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT / "web"), **kwargs)

    def do_POST(self):
        if self.path != "/api/backtest":
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            if length <= 0:
                raise ValueError("request body is empty")
            if length > 1_000_000:
                raise ValueError("request body is too large")
            body = json.loads(self.rfile.read(length))
            self._json(200, run_backtest(body))
        except (ValueError, CoinGeckoError) as e:
            self._json(400, {"error": str(e)})
        except Exception as e:
            self._json(500, {"error": "internal error: " + type(e).__name__})

    def _json(self, code: int, payload: dict):
        try:
            raw = json.dumps(payload, allow_nan=False).encode()
        except ValueError:
            code, raw = 500, b'{"error":"internal error: non-finite result"}'
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)


def main():
    ThreadingHTTPServer(("127.0.0.1", 8765), Handler).serve_forever()


if __name__ == "__main__":
    main()

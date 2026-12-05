"""Static UI + JSON API for the backtester. No framework dependencies."""
from __future__ import annotations

import json
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from backtester import BacktestConfig, report, run
from cgdata import (Client, CoinGeckoError, cohort_market_window, cohort_t0,
                    fixture_candles, live_window, load_fixture_pools,
                    market_chart_fixture, pools_with_candles)

ROOT = Path(__file__).parent


def demo_run(body: dict) -> dict:
    t0, max_hold = cohort_t0()
    hold = int(body.get("hold_days", max_hold))
    if not 1 <= hold <= max_hold:
        raise CoinGeckoError(f"hold_days must be 1 to {max_hold} for the saved cohort")
    pools, candles = load_fixture_pools(), fixture_candles()
    market = cohort_market_window(market_chart_fixture(), hold, t0)
    return {"pools": pools, "candles": candles, "market": market,
            "hold": hold, "mode": "saved t0 cohort"}


def live_run(body: dict) -> dict:
    hold = int(body.get("hold_days", 4))
    if not 1 <= hold <= 30:
        raise CoinGeckoError("hold_days must be 1 to 30")
    client = Client()
    candidates = client.trending_pools()
    market = live_window(client, hold)
    candles = pools_with_candles(client, candidates, market[0].ts,
                                 max(int(body.get("top", 5)), 30))
    pools = [p for p in candidates if p.address in candles]
    return {"pools": pools, "candles": candles, "market": market,
            "hold": hold, "mode": "live (" + client.header + ")"}


def run_backtest(body: dict) -> dict:
    data = live_run(body) if body.get("live") else demo_run(body)
    cfg = BacktestConfig(
        budget_usd=float(body.get("budget", 100)),
        min_liquidity_usd=float(body.get("min_liquidity", 1000)),
        min_volume_24h_usd=float(body.get("min_volume", 100)),
        top_n=int(body.get("top", 5)),
        hold_days=data["hold"],
    )
    out = report(run(data["pools"], data["market"], data["candles"], cfg=cfg))
    out["mode"] = data["mode"]
    return out


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT / "web"), **kwargs)

    def do_POST(self):
        if self.path != "/api/backtest":
            self.send_error(404)
            return
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            self._json(200, run_backtest(body))
        except Exception as e:
            self._json(400, {"error": str(e)})

    def _json(self, code: int, payload: dict):
        raw = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def main():
    ThreadingHTTPServer(("127.0.0.1", 8765), Handler).serve_forever()


if __name__ == "__main__":
    main()

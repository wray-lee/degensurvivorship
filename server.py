"""Static UI + JSON API for the backtester. No framework dependencies."""
from __future__ import annotations

import json
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from backtester import BacktestConfig, report, run
from cgdata import Client, load_fixture_pools, market_chart_fixture

ROOT = Path(__file__).parent


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT / "web"), **kwargs)

    def do_POST(self):
        if self.path != "/api/backtest":
            self.send_error(404)
            return
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            live = bool(body.get("live"))
            if live:
                client = Client()
                pools = client.new_pools()
                market = client.market_chart()
            else:
                pools = load_fixture_pools()
                market = market_chart_fixture()
            cfg = BacktestConfig(
                budget_usd=float(body.get("budget", 100)),
                min_liquidity_usd=float(body.get("min_liquidity", 1000)),
                min_volume_24h_usd=float(body.get("min_volume", 100)),
                top_n=int(body.get("top", 5)),
                hold_days=int(body.get("hold_days", 1)),
            )
            out = report(run(pools, market, cfg=cfg))
            out["mode"] = "live" if live else "demo snapshot"
            self._json(200, out)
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

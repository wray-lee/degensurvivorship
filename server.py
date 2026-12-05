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
RANKS = ("volume", "momentum", "reversal", "trend")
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
    offset = _integer(body, "start_day", 0, 0, max_hold - 1)
    hold = _integer(body, "hold_days", 4, 1, max_hold - offset)
    original_t0 = t0
    t0 += offset * DAY
    meta = cohort_meta()
    all_pools, all_candles, all_market = load_fixture_pools(), fixture_candles(), fixture_market()
    pools, candles = _filter_cohort(all_pools, all_candles, body.get("cohort", "all"),
                                    _day(original_t0 - DAY))
    market = all_market[offset:offset + hold + 1]
    return {
        "pools": pools,
        "candles": candles,
        "market": market,
        "hold": hold,
        "mode": "saved historical cohort",
        "history": (pools, candles, all_market),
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
    if not client.api_key:
        raise CoinGeckoError("Live sample needs COINGECKO_API_KEY in a local .env. Saved cohort works offline.")
    client.ping()
    candidates = live_candidates(client)
    # Pools created after the entry day cannot have an eligible entry candle.
    entry_day = _day(t0 - DAY)
    candidates = [p for p in candidates if not p.created_at or p.created_at[:10] <= entry_day]
    pools, candles = pools_with_candles(client, candidates, t0, exit_ts, now)
    pools, candles = _filter_cohort(pools, candles, body.get("cohort", "all"), _day(t0 - DAY))
    market = market_points(client, t0, exit_ts)
    return {
        "pools": pools,
        "candles": candles,
        "market": market,
        "hold": hold,
        "mode": "live listing sample (survivors only)",
        "data_source": "Live: CoinGecko onchain (" + client.header + ")",
        "t0": t0,
        "universe_rule": "Capped sample: first 10 listing pages for each of SOL, USDC and USDT, "
                         "with trades in the last completed day "
                         "before t0; a pool removed from the listing cannot appear here.",
    }


def config_from_body(body: dict, hold: int) -> BacktestConfig:
    rank = body.get("rank", "volume")
    if rank not in RANKS:
        raise ValueError("rank must be one of: " + ", ".join(RANKS))
    cohort = body.get("cohort", "all")
    if cohort not in COHORTS:
        raise ValueError("cohort must be one of: " + ", ".join(COHORTS))
    budget = _number(body, "budget", 100.0, 1.0, 1_000_000.0)
    min_volume = _number(body, "min_volume", 100.0, 0.0, 1e12)
    top = _integer(body, "top", 5, 1, 50)
    fee = _number(body, "fee_pct", 0.3, 0.0, 5.0) / 100
    active_days = _integer(body, "min_active_days", 1, 1, 7)

    exits = {key: _number(body, key, 0.0, 0.0, 100.0) / 100
             for key in ("stop_loss_pct", "take_profit_pct", "trailing_stop_pct")}
    rebalance = _integer(body, "rebalance_days", 0, 0, 30)
    return BacktestConfig(
        budget_usd=budget,
        min_volume_usd=min_volume,
        top_n=top,
        hold_days=hold,
        rank=rank,
        fee_rate=fee,
        min_active_days=active_days,
        stop_loss=exits["stop_loss_pct"], take_profit=exits["take_profit_pct"],
        trailing_stop=exits["trailing_stop_pct"], rebalance_days=rebalance,
    )


def run_backtest(body: dict) -> dict:
    if not isinstance(body, dict):
        raise ValueError("request body must be a JSON object")
    live = body.get("live", False)
    if not isinstance(live, bool):
        raise ValueError("live must be true or false")
    config_from_body(body, 1)  # Validate before making upstream requests.
    data = live_run(body) if live else demo_run(body)
    if not data["pools"]:
        raise ValueError("No pools matched: the chosen cohort has no pool with "
                         "trading in the entry day. Try 'All t0 traders'.")

    cfg = config_from_body(body, data["hold"])
    budget, min_volume, top = cfg.budget_usd, cfg.min_volume_usd, cfg.top_n
    rank, cohort = cfg.rank, body.get("cohort", "all")
    fee, active_days, rebalance = cfg.fee_rate, cfg.min_active_days, cfg.rebalance_days
    exits = {"stop_loss_pct": cfg.stop_loss, "take_profit_pct": cfg.take_profit,
             "trailing_stop_pct": cfg.trailing_stop}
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
        "settings": {"live": live, "rank": rank, "cohort": cohort, "top": top,
                     "budget": budget, "min_volume": min_volume, "hold_days": cfg.hold_days,
                     "start_day": int(body.get("start_day", 0)) if not live else None,
                     "fee_pct": fee * 100, "min_active_days": active_days,
                     "rebalance_days": rebalance, **{k: v * 100 for k, v in exits.items()}},
        "entry_utc": _iso(entry_ts),
        "exit_utc": _iso(exit_ts),
    })
    if not live:
        pools, candles, market = data["history"]
        rounds = []
        for offset in range(0, len(market) - cfg.hold_days, cfg.hold_days):
            window = market[offset:offset + cfg.hold_days + 1]
            try:
                result = run(pools, window, candles, cfg)
                rounds.append({"entry_utc": _iso(window[0].ts), "exit_utc": _iso(window[-1].ts),
                               "return_pct": round((result.equity_usd / budget - 1) * 100, 3),
                               "positions": len(result.positions)})
            except ValueError as e:
                if "No pools matched" not in str(e):
                    raise
                rounds.append({"entry_utc": _iso(window[0].ts), "exit_utc": _iso(window[-1].ts),
                               "return_pct": 0.0, "positions": 0})
        out["walk_forward"] = rounds
        out["validation_notice"] = ("Non-overlapping rounds, identical settings and reset budget. "
                                    "Later windows hold out prices for the original cohort. "
                                    "Settings were designed after this period; this is descriptive validation.")
    return out


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT / "web"), **kwargs)

    def do_POST(self):
        if self.path not in ("/api/backtest", "/api/paper"):
            self.send_error(404)
            return
        try:
            if self.headers.get_content_type() != "application/json":
                raise ValueError("Content-Type must be application/json")
            length = int(self.headers.get("Content-Length", 0))
            if length <= 0:
                raise ValueError("request body is empty")
            if length > 1_000_000:
                raise ValueError("request body is too large")
            body = json.loads(self.rfile.read(length))
            if self.path == "/api/paper":
                from paper import tick
                self._json(200, tick(ROOT / "tmp" / "paper-ledger.json", body))
            else:
                self._json(200, run_backtest(body))
        except CoinGeckoError as e:
            self._json(503, {"error": "CoinGecko data is unavailable. Check the key and quota, "
                                    "retry later, or choose Saved cohort. "
                                    + (str(e) if str(e).startswith("Live sample needs") else "")})
        except ValueError as e:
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

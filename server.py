"""Static UI + JSON API for the backtester. No framework dependencies."""
from __future__ import annotations

import argparse
import json
import math
import threading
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
        "replay_notice": "Retrospective replay: December listings select these earlier pools; "
                         "ranking and filling use the same close. This is not a point-in-time backtest.",
        "history": (pools, candles, all_market),
        "data_source": "Saved cohort: CoinGecko onchain snapshot, built " + meta["captured_at"][:10],
        "t0": t0,
        "universe_rule": meta["universe_rule"],
    }


def _noop(stage=None, detail=""):
    pass


def live_run(body: dict, progress=_noop) -> dict:
    hold = _integer(body, "hold_days", 4, 1, 30)
    now = time.time()
    exit_ts = latest_complete_midnight(now)
    t0 = exit_ts - hold * DAY
    client = Client()
    client.check_cancel = progress
    if not client.api_key:
        raise CoinGeckoError("Live sample needs COINGECKO_API_KEY in a local .env. Saved cohort works offline.")
    progress("checking CoinGecko API access")
    client.ping()
    progress("fetching current pool listings")
    candidates = live_candidates(client)
    # Pools created after the entry day cannot have an eligible entry candle.
    entry_day = _day(t0 - DAY)
    candidates = [p for p in candidates if not p.created_at or p.created_at[:10] <= entry_day]
    progress("fetching pool candles", str(len(candidates)) + " candidate pools")
    pools, candles = pools_with_candles(client, candidates, t0, exit_ts, now)
    progress("fetching SOL market prices")
    pools, candles = _filter_cohort(pools, candles, body.get("cohort", "all"), _day(t0 - DAY))
    market = market_points(client, t0, exit_ts)
    progress("preparing live result")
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


def run_backtest(body: dict, progress=_noop) -> dict:
    if not isinstance(body, dict):
        raise ValueError("request body must be a JSON object")
    live = body.get("live", False)
    if not isinstance(live, bool):
        raise ValueError("live must be true or false")
    config_from_body(body, 1)  # Validate before making upstream requests.
    progress("loading saved cohort" if not live else "connecting to CoinGecko")
    data = live_run(body, progress) if live else demo_run(body)
    cfg = config_from_body(body, data["hold"])
    budget, min_volume, top = cfg.budget_usd, cfg.min_volume_usd, cfg.top_n
    rank, cohort = cfg.rank, body.get("cohort", "all")
    fee, active_days, rebalance = cfg.fee_rate, cfg.min_active_days, cfg.rebalance_days
    exits = {"stop_loss_pct": cfg.stop_loss, "take_profit_pct": cfg.take_profit,
             "trailing_stop_pct": cfg.trailing_stop}
    progress("simulating entries and exits")
    result = run(data["pools"], data["market"], data["candles"], cfg=cfg)
    out = report(result)
    out["selection_notice"] = ("" if out["pools_selected"] else
        "Cash-only result: no position opened. The full budget stayed in cash.")
    entry_ts = data["t0"]
    exit_ts = data["market"][-1].ts
    out.update({
        "mode": data["mode"],
        "data_source": data["data_source"],
        "universe_rule": data["universe_rule"],
        "replay_notice": data.get("replay_notice", ""),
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
            progress("running sequential replay")
            window = market[offset:offset + cfg.hold_days + 1]
            result = run(pools, window, candles, cfg)
            rounds.append({"entry_utc": _iso(window[0].ts), "exit_utc": _iso(window[-1].ts),
                           "return_pct": round((result.equity_usd / budget - 1) * 100, 3),
                           "positions": len(result.positions)})
        out["walk_forward"] = rounds
        out["validation_notice"] = ("Non-overlapping rounds, identical settings and reset budget. "
                                    "The December listing selects these earlier windows. "
                                    "Ranking and filling use the same close. This retrospective replay is not evidence of an executable return.")
    return out


class RunCancelled(Exception):
    """Cooperative cancellation between upstream requests and stages."""


JOBS = {}
JOBS_LOCK = threading.Lock()
JOBS_STARTED = 0


class Job:
    def __init__(self, kind, payload):
        self.kind, self.payload = kind, payload
        self.stage, self.detail = "queued", ""
        self.cancel = threading.Event()
        self.id = 0
        self.started = time.monotonic()
        self.result = None
        self.error = None
        self.code = 200
        self.finished = None

    def progress(self, stage=None, detail=""):
        if self.cancel.is_set():
            raise RunCancelled()
        if stage is not None:
            self.stage, self.detail = stage, detail

    def snapshot(self):
        return {"id": self.id, "kind": self.kind, "state": "running",
                "cancel_requested": self.cancel.is_set(),
                "stage": self.stage, "detail": self.detail,
                "elapsed_s": round(time.monotonic() - self.started, 2)}

    def run(self):
        try:
            self.progress("validating settings")
            if self.kind == "backtest":
                result = run_backtest(self.payload, self.progress)
                self.progress()
                self.result = result
            else:
                self.result = paper_tick(ROOT / "tmp" / "paper-ledger.json", self.payload, checkpoint=self.progress)
        except RunCancelled:
            self.code, self.error = 499, "Canceled; no new ledger state was saved."
        except CoinGeckoError as e:
            self.code, self.error = 503, ("CoinGecko data is unavailable. Check the key and quota, "
                "retry later, or choose Saved cohort. "
                + (str(e) if str(e).startswith("Live sample needs") else ""))
        except ValueError as e:
            self.code, self.error = 400, str(e)
        except Exception as e:
            self.code, self.error = 500, "internal error: " + type(e).__name__
        self.finished = time.monotonic()


def paper_tick(path, body, checkpoint=None):
    from paper import tick
    return tick(path, body, checkpoint=checkpoint)


def _job_response(job):
    if job.error is not None:
        return job.code, {"error": job.error}
    return job.code, job.result


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT / "web"), **kwargs)

    def do_POST(self):
        if self.path.startswith("/api/runs/") and self.path.endswith("/cancel"):
            self._cancel_job(self.path.split("/")[3])
            return
        if self.path == "/api/runs":
            self._start_job()
            return
        if self.path not in ("/api/backtest", "/api/paper"):
            self.send_error(404)
            return
        try:
            body = self._read_json()
            if self.path == "/api/paper":
                self._json(200, paper_tick(ROOT / "tmp" / "paper-ledger.json", body))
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

    def do_GET(self):
        if self.path.startswith("/api/runs/"):
            self._get_job(self.path.rsplit("/", 1)[-1])
            return
        super().do_GET()

    def _read_json(self):
        if self.headers.get_content_type() != "application/json":
            raise ValueError("Content-Type must be application/json")
        length = int(self.headers.get("Content-Length", 0))
        if length <= 0:
            raise ValueError("request body is empty")
        if length > 1_000_000:
            raise ValueError("request body is too large")
        return json.loads(self.rfile.read(length))

    def _start_job(self):
        global JOBS_STARTED
        try:
            body = self._read_json()
            if not isinstance(body, dict):
                raise ValueError("request body must be a JSON object")
            kind = body.pop("async", False)
            if kind not in ("backtest", "paper"):
                raise ValueError("async must be 'backtest' or 'paper'")
            job = Job(kind, body)
            with JOBS_LOCK:
                if any(old.finished is None for old in JOBS.values()):
                    self._json(409, {"error": "Another run is active. Wait for it to finish or cancel it."})
                    return
                JOBS_STARTED += 1
                job.id = JOBS_STARTED
                # Only the latest UI run is retained; each full result can contain thousands of rows.
                JOBS.clear()
                JOBS[job.id] = job
            threading.Thread(target=job.run, daemon=True).start()
            self._json(202, {"id": job.id, "status_url": "/api/runs/" + str(job.id)})
        except ValueError as e:
            self._json(400, {"error": str(e)})

    def _get_job(self, job_id):
        try:
            job_id = int(job_id)
        except ValueError:
            self._json(400, {"error": "invalid run id"})
            return
        with JOBS_LOCK:
            job = JOBS.get(job_id)
            if job is None:
                self._json(404, {"error": "Run is no longer available. Start a new run."})
                return
            if job.error is not None:
                code, payload = _job_response(job)
            elif job.result is not None:
                code, payload = _job_response(job)
            else:
                code, payload = 202, job.snapshot()
        self._json(code, payload)

    def _cancel_job(self, job_id):
        try:
            job_id = int(job_id)
        except ValueError:
            self._json(400, {"error": "invalid run id"})
            return
        if self.headers.get_content_type() != "application/json":
            self._json(400, {"error": "Content-Type must be application/json"})
            return
        with JOBS_LOCK:
            job = JOBS.get(job_id)
            if job is None:
                self._json(404, {"error": "Run is no longer available. Start a new run."})
                return
            job.cancel.set()
        self._json(202, {"cancel_requested": True,
                         "notice": "Cancellation stops after the current upstream request finishes."})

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
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")
    ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()

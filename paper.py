"""Daily-candle paper execution with an atomic, restartable local JSON ledger."""
from __future__ import annotations

import json
import math
import os
import time
from dataclasses import asdict
from pathlib import Path

from backtester import buy_cost, exit_plan, select_pools, sell_value
from cgdata import (DAY, Client, CoinGeckoError, Pool, complete_candles,
                    latest_complete_midnight, live_candidates)

DATA_GRACE_HOURS = 6


def _read(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        if state["version"] != 1 or not isinstance(state["fills"], list):
            raise ValueError("unsupported ledger format")
        numbers = [state["cash_usd"], state["budget_usd"], state["equity_usd"]]
        deltas = []
        for fill in state["fills"]:
            if fill["side"] not in ("buy", "sell") or not isinstance(fill["ts"], int):
                raise ValueError("invalid ledger fill")
            delta = fill["cash_delta_usd"]
            if not math.isfinite(delta):
                raise ValueError("invalid ledger fill balance")
            deltas.append(delta)
        if abs(state["budget_usd"] + sum(deltas) - state["cash_usd"]) > 1e-6:
            raise ValueError("ledger cash does not reconcile")
        for p in state["positions"]:
            Pool(**p["pool"])
            numbers.extend([p["amount_usd"], p["entry_price"], p["entry_cost_usd"]])
            if p["entry_price"] <= 0 or p["amount_usd"] <= 0 or p["deadline"] <= p["entry_ts"]:
                raise ValueError("invalid ledger position")
        if any(not math.isfinite(v) or v < 0 for v in numbers):
            raise ValueError("invalid ledger balances")
        if not isinstance(state["last_ts"], int) or not isinstance(state["last_entry_ts"], int):
            raise ValueError("invalid ledger timestamps")
        if state["last_ts"] < 0 or state["last_entry_ts"] > state["last_ts"]:
            raise ValueError("invalid ledger time ordering")
        if not isinstance(state["settings"], dict):
            raise ValueError("invalid ledger settings")
        return state
    except (KeyError, TypeError, ValueError) as e:
        raise ValueError("Invalid paper ledger. Restore a backup or use a new ledger path.") from e


def tick(path: Path, body: dict, client=None, now: float | None = None, checkpoint=None) -> dict:
    from server import _integer, config_from_body

    if not isinstance(body, dict):
        raise ValueError("request body must be a JSON object")
    path = Path(path)
    cfg = config_from_body(body, _integer(body, "hold_days", 4, 1, 30))
    if body.get("cohort", "all") != "all":
        raise ValueError("Paper mode uses the current all-pool sample. Choose Original cohort traders.")
    settings = asdict(cfg)
    if checkpoint:
        checkpoint("loading paper ledger")
    path.parent.mkdir(parents=True, exist_ok=True)
    # Persistent lock inode avoids stale locks after a crash and rename races.
    with path.with_suffix(path.suffix + ".lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            raise ValueError("Paper ledger is in use. Retry after the other tick finishes.") from e
        state = _read(path)
        if state and state["settings"] != settings:
            raise ValueError("Paper settings differ from this ledger. Reuse its settings or choose a new ledger path.")
        realtime = now is None
        now = time.time() if realtime else now
        asof = latest_complete_midnight(now)
        if state and (asof < state["last_ts"] or (asof == state["last_ts"] and not state.get("data_delayed")
                      and all("mark_price_usd" in p for p in state["positions"]))):
            return state
        client = client or Client()
        client.check_cancel = checkpoint
        if not client.api_key:
            raise CoinGeckoError("Live sample needs COINGECKO_API_KEY in a local .env.")
        if checkpoint:
            checkpoint("checking CoinGecko API access")
        client.ping()
        if checkpoint:
            checkpoint("fetching current pool listings")
        candidates = live_candidates(client, pages=1)
        if state is None:
            state = {"version": 1, "settings": settings, "budget_usd": cfg.budget_usd,
                     "cash_usd": cfg.budget_usd, "equity_usd": cfg.budget_usd,
                     "last_ts": 0, "last_entry_ts": 0, "positions": [], "fills": [],
                     "data_delayed": False}
        pools = {p.address: p for p in candidates}
        for p in state["positions"]:
            pool = Pool(**p["pool"])
            pools[pool.address] = pool
        oldest = min((p["entry_ts"] for p in state["positions"]), default=asof)
        limit = max(30, (asof - oldest) // DAY + 8)
        if limit > 1000:
            raise ValueError("Paper ledger needs more than 1000 daily candles. Restore its history before resuming.")
        if checkpoint:
            checkpoint("fetching pool candles", str(len(pools)) + " pools")
        candles = {a: complete_candles(client.ohlcv(a, limit=limit, fresh=True), now) for a in pools}
        observed_at = time.time() if realtime else now
        if checkpoint:
            checkpoint("simulating paper fills")
        kept = []
        delayed = []
        for p in state["positions"]:
            rows = candles[p["pool"]["address"]]
            c, price, ts, reason = exit_plan(rows, p["entry_ts"], min(asof, p["deadline"]), p["entry_price"], cfg)
            if reason == "deadline" and c is None:
                if asof >= ts + DATA_GRACE_HOURS * 3600:
                    reason = "no candle after grace"
                    price = 0.0
                else:
                    kept.append(p)
                    delayed.append({"address": p["pool"]["address"], "candle_ts": ts - DAY})
                    continue
            if reason == "deadline" and asof < p["deadline"]:
                kept.append(p)
                continue
            if reason == "deadline" and cfg.rebalance_days and cfg.rebalance_days < cfg.hold_days:
                reason = "rebalance"
            value = p["amount_usd"] * price / p["entry_price"]
            gross, slip, fee, unsold = sell_value(value, c, cfg)
            net = gross - slip - fee
            state["cash_usd"] += net
            state["fills"].append({"side": "sell", "address": p["pool"]["address"],
                "ts": ts, "observed_at": observed_at, "price": price, "notional_usd": gross,
                "slippage_usd": slip, "fee_usd": fee, "cash_delta_usd": net,
                "pnl_usd": net - p["entry_cost_usd"], "reason": reason,
                "unsold_usd": unsold})
        state["positions"] = kept
        interval = min(cfg.hold_days, cfg.rebalance_days or cfg.hold_days) * DAY
        # Old holdings are fetched for exits, not promoted back into the current listing sample.
        if state["cash_usd"] > 0 and asof >= state["last_entry_ts"] + interval:
            _, selected = select_pools(candidates, candles, asof, cfg)
            sleeve = state["cash_usd"] / len(selected) if selected else 0
            for pool in selected:
                amount, slip, fee, cost = buy_cost(min(sleeve, state["cash_usd"]), pool.volume_usd, cfg)
                if amount <= 1e-9:
                    continue
                state["cash_usd"] -= cost
                state["positions"].append({"pool": asdict(pool), "entry_ts": asof,
                    "deadline": asof + interval, "entry_price": pool.price_usd,
                    "amount_usd": amount, "entry_cost_usd": cost})
                state["fills"].append({"side": "buy", "address": pool.address,
                    "ts": asof, "observed_at": observed_at, "price": pool.price_usd,
                    "notional_usd": amount, "slippage_usd": slip, "fee_usd": fee,
                    "cash_delta_usd": -cost, "reason": "selection"})
            if not selected:
                delayed.extend({"address": pool.address, "candle_ts": asof - DAY} for pool in candidates
                               if not any(c.ts == asof - DAY for c in candles[pool.address]))
            if not delayed:
                state["last_entry_ts"] = asof
        equity = state["cash_usd"]
        for p in state["positions"]:
            traded = [c for c in candles[p["pool"]["address"]] if c.volume > 0 and c.close > 0]
            last = max(traded, key=lambda c: c.ts) if traded else None
            mark = last.close if last else p["entry_price"]
            p.update(mark_price_usd=mark,
                     mark_ts=last.ts if last else p["entry_ts"] - DAY,
                     mark_observed_at=observed_at)
            equity += p["amount_usd"] * mark / p["entry_price"]
        state.update(last_ts=asof, equity_usd=equity, data_delayed=bool(delayed),
                     delayed_candles=delayed, mode="paper daily-candle simulation",
                     source="CoinGecko onchain current sample, first page per quote token",
                     notice=("Daily candle fill proxies observed on this tick. Exit gross is capped at "
                             f"{cfg.max_position_fraction:.2%} of exit-day turnover; the unsellable remainder "
                             "receives zero recovery. An absent deadline candle leaves the holding open for "
                             f"{DATA_GRACE_HOURS} hours after its close, then settles at zero; an explicit "
                             "zero-volume candle settles at zero. "
                             "Restart skips missed entries and evaluates held exits. No profit claim."))
        if checkpoint:
            checkpoint("saving paper ledger")
        pending = path.with_suffix(path.suffix + ".pending")
        try:
            pending.write_text(json.dumps(state, indent=2, allow_nan=False), encoding="utf-8")
            pending.replace(path)
        finally:
            pending.unlink(missing_ok=True)
        return state

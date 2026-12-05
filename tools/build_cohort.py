"""Build fixtures/cohort_t0.json from the CoinGecko onchain API.

Usage:
    python tools/build_cohort.py [--cache DIR] [--pages 50]

Construction, in order:
  1. Census every pool listed for the fixed quote assets SOL, USDC, USDT
     (up to --pages listing pages per token).  This is today's registry, not
     today's trending list; the residual listing bias is stated in the README.
  2. Keep every pool that actually traded in the 2026-10-22 daily candle.
  3. Pull each pool's own daily OHLCV.  Entry is the 2026-10-22 close, exit the
     2026-10-26 close.  Pools that never trade after the exit are kept and
     marked dead; their last observed close is their exit mark.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cgdata import Client, CoinGeckoError, DAY, QUOTE_TOKENS  # noqa: E402

SNAPSHOT_DAY = "2026-10-22"
HOLD_DAYS = 4
ENTRY_TS = int(datetime(2026, 10, 22, tzinfo=timezone.utc).timestamp())  # candle start
T0_TS = ENTRY_TS + DAY                                                   # close of 10-22
EXIT_CANDLE_TS = T0_TS + (HOLD_DAYS - 1) * DAY                           # candle 10-26
EXIT_TS = T0_TS + HOLD_DAYS * DAY                                        # close of 10-26
UNIVERSE_RULE = (
    "Every pool listed for SOL, USDC or USDT (50 listing pages per token) that "
    "traded in the 2026-10-22 daily candle. Inclusion uses only that day's "
    "volume; selection ranks those pools, and pools that never trade again stay "
    "in the universe at their last close."
)


def fetch_census(client: Client, pages: int, workers: int = 6) -> dict:
    jobs = [(token, page) for token in QUOTE_TOKENS.values() for page in range(1, pages + 1)]

    def fetch(job):
        token, page = job
        try:
            return client.token_pools(token, page)
        except CoinGeckoError:
            return []

    seen = {}
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for i, batch in enumerate(ex.map(fetch, jobs), 1):
            for pool in batch:
                a = pool.address
                seen[a] = {"name": pool.name, "address": a,
                           "created_at": pool.created_at, "dex": pool.dex}
            if i % 30 == 0:
                print(f"  census {i}/{len(jobs)} pages, {len(seen)} pools", flush=True)
    return seen


def fetch_history(client: Client, addresses: list[str], cache_path: Path,
                  workers: int = 4) -> dict:
    cache = {}
    if cache_path.exists():
        with cache_path.open(encoding="utf-8") as f:
            cache = json.load(f)
    todo = [a for a in addresses if a not in cache]
    print(f"  history: {len(cache)} cached, {len(todo)} to fetch", flush=True)

    def fetch(addr):
        for attempt in range(3):
            try:
                candles = client.ohlcv(addr, limit=90)
                return addr, [[c.ts, c.open, c.high, c.low, c.close, c.volume]
                              for c in candles]
            except CoinGeckoError:
                time.sleep(1 + attempt)
        return addr, None

    started = time.time()
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for i, (addr, rows) in enumerate(ex.map(fetch, todo), 1):
            if rows is not None:
                cache[addr] = rows
            if i % 200 == 0:
                with cache_path.open("w", encoding="utf-8") as f:
                    json.dump(cache, f)
                print(f"  history {i}/{len(todo)} ({time.time()-started:.0f}s)", flush=True)
    with cache_path.open("w", encoding="utf-8") as f:
        json.dump(cache, f)
    return cache


def build(census: dict, history: dict, sol_points: list, captured_at: str,
          trending: list[str]) -> dict:
    pools = {}
    for address, meta in census.items():
        rows = history.get(address) or []
        candles = {r[0]: r for r in rows}
        entry = candles.get(ENTRY_TS)
        if not entry or entry[5] <= 0:
            continue
        prev = candles.get(ENTRY_TS - DAY)
        nonzero = [r[0] for r in rows if r[5] > 0]
        last_trade = max(nonzero) if nonzero else None
        exit_c = candles.get(EXIT_CANDLE_TS)
        no_exit = exit_c is None or exit_c[5] <= 0
        dead = no_exit and (last_trade is None or last_trade < EXIT_TS)
        pools[address] = {
            "name": meta["name"],
            "address": address,
            "created_at": meta.get("created_at", ""),
            "dex": meta.get("dex", ""),
            "entry_price": entry[4],
            "entry_volume_usd": entry[5],
            "momentum": (entry[4] / prev[4] - 1) if prev and prev[4] > 0 else None,
            "last_trade_ts": last_trade,
            "dead_at_exit": dead,
            "candles": [rows[i] for i in range(len(rows))
                        if ENTRY_TS <= rows[i][0] <= EXIT_CANDLE_TS],
        }
    universe = list(pools.values())
    overlap = sum(1 for p in universe if p["address"] in set(trending))
    return {
        "t0_ts": T0_TS,
        "hold_days": HOLD_DAYS,
        "snapshot_day": SNAPSHOT_DAY,
        "entry_close_utc": datetime.fromtimestamp(T0_TS, timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "exit_close_utc": datetime.fromtimestamp(EXIT_TS, timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "captured_at": captured_at,
        "universe_rule": UNIVERSE_RULE,
        "source": "CoinGecko onchain API (GeckoTerminal), Solana network",
        "checks": {
            "pools": len(universe),
            "dead_at_exit": sum(1 for p in universe if p["dead_at_exit"]),
            "trending_snapshot_size": len(trending),
            "trending_overlap": overlap,
            "not_in_trending": len(universe) - overlap,
        },
        "sol": sol_points,
        "pools": pools,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", default="")
    ap.add_argument("--pages", type=int, default=50)
    ap.add_argument("--out", default=str(ROOT / "fixtures" / "cohort_t0.json"))
    a = ap.parse_args()
    cache_dir = Path(a.cache) if a.cache else ROOT / "tmp" / "build"
    cache_dir.mkdir(parents=True, exist_ok=True)
    captured_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    client = Client()
    print("census...")
    census = fetch_census(client, a.pages)
    print("trending snapshot...")
    trending = [p.address for p in client.trending_pools()]
    candidates = [addr for addr, m in census.items()
                  if (m.get("created_at") or "")[:10] <= "2026-10-23"]
    print(f"history for {len(candidates)} candidates...")
    history = fetch_history(client, candidates, cache_dir / "ohlcv_full.json")
    print("SOL market chart...")
    chart = client.market_chart(90)
    sol_points = []
    for d in range(HOLD_DAYS + 1):
        ts = T0_TS + d * DAY
        prior = [c for c in chart if c.ts <= ts]
        if not prior:
            raise SystemExit("SOL market chart does not cover the cohort window")
        sol_points.append([ts, prior[-1].close])
    data = build(census, history, sol_points, captured_at, trending)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as f:
        json.dump(data, f, separators=(",", ":"))
    with (out.parent / "trending_at_build.json").open("w", encoding="utf-8") as f:
        json.dump({"captured_at": captured_at, "addresses": sorted(trending)}, f)
    print(f"wrote {out} ({out.stat().st_size/1e6:.2f} MB)")
    print(json.dumps(data["checks"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

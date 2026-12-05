"""Build a labelled historical listing sample, or enumerate to exhaustion.

Default --pages 0 reads until empty pages. --pages N explicitly caps coverage.
Failed pages and pool histories abort the build. Output is replaced atomically.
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
from cgdata import Client, CoinGeckoError, DAY, listed_pools  # noqa: E402

SNAPSHOT_DAY = "2026-10-22"
HOLD_DAYS = 28
ENTRY_TS = int(datetime(2026, 10, 22, tzinfo=timezone.utc).timestamp())  # candle start
T0_TS = ENTRY_TS + DAY                                                   # close of 10-22
EXIT_CANDLE_TS = T0_TS + (HOLD_DAYS - 1) * DAY
EXIT_TS = T0_TS + HOLD_DAYS * DAY
OBSERVED_UNTIL = int(datetime(2026, 12, 5, tzinfo=timezone.utc).timestamp())
UNIVERSE_RULE = (
    "Historical traders found in the captured SOL/USDC/USDT listing sample. "
    "Coverage is recorded below; delisted pools are unavailable. Missing exit-day "
    "trades have zero recovery. Death labels use trades observed through 2026-12-05 00:00 UTC."
)


def pool_metadata(pool):
    return {"name": pool.name, "address": pool.address,
            "created_at": pool.created_at, "dex": pool.dex,
            "base_token": pool.base_token, "quote_token": pool.quote_token}


def fetch_history(client: Client, addresses: list[str], cache_path: Path,
                  workers: int = 6) -> dict:
    cache = {}
    if cache_path.exists():
        with cache_path.open(encoding="utf-8") as f:
            cache = json.load(f)
    def save():
        pending = cache_path.with_suffix(".pending.json")
        with pending.open("w", encoding="utf-8") as f:
            json.dump(cache, f, separators=(",", ":"), allow_nan=False)
        pending.replace(cache_path)

    todo = [a for a in addresses if a not in cache]
    print(f"  history: {len(cache)} cached, {len(todo)} to fetch", flush=True)

    def fetch(addr):
        for attempt in range(3):
            try:
                candles = client.ohlcv(addr, limit=120, before_timestamp=OBSERVED_UNTIL)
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
                save()
                print(f"  history {i}/{len(todo)} ({time.time()-started:.0f}s)", flush=True)
    save()
    missing = [a for a in addresses if a not in cache]
    if missing:
        raise CoinGeckoError(f"History failed for {len(missing)} pools; fixture was not replaced")
    return cache


def build(census: dict, history: dict, sol_points: list, captured_at: str,
          trending: list[str]) -> dict:
    pools = {}
    for address, meta in census.items():
        rows = [r for r in history.get(address, []) if r[0] + DAY <= OBSERVED_UNTIL]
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
            "base_token": meta.get("base_token", ""),
            "quote_token": meta.get("quote_token", ""),
            "entry_price": entry[4],
            "entry_volume_usd": entry[5],
            "momentum": (entry[4] / prev[4] - 1) if prev and prev[4] > 0 else None,
            "last_trade_ts": last_trade,
            "dead_at_exit": dead,
            "candles": [rows[i] for i in range(len(rows))
                        if ENTRY_TS - 7 * DAY <= rows[i][0] <= EXIT_CANDLE_TS],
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
    ap.add_argument("--pages", type=int, default=0, help="0 exhausts listing; N labels a capped sample")
    ap.add_argument("--out", default=str(ROOT / "fixtures" / "cohort_t0.json"))
    a = ap.parse_args()
    if a.pages < 0:
        ap.error("--pages must be nonnegative")
    cache_dir = Path(a.cache) if a.cache else ROOT / "tmp" / "build"
    cache_dir.mkdir(parents=True, exist_ok=True)
    captured_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    client = Client()
    print("census...")
    client.ping()
    listed, coverage = listed_pools(client, a.pages)
    census = {p.address: pool_metadata(p) for p in listed}
    print("trending snapshot...")
    trending = [p.address for p in client.trending_pools()]
    candidates = [addr for addr, m in census.items()
                  if (m.get("created_at") or "")[:10] <= "2026-10-23"]
    print(f"history for {len(candidates)} candidates...")
    history = fetch_history(client, candidates, cache_dir / "ohlcv_until_2026-12-05.json")
    print("SOL market chart...")
    chart = client.get("/coins/solana/market_chart/range",
                       {"vs_currency": "usd", "from": T0_TS - DAY, "to": EXIT_TS + DAY})["prices"]
    sol_points = []
    for d in range(HOLD_DAYS + 1):
        ts = T0_TS + d * DAY
        prior = [p for ms, p in chart if ms // 1000 <= ts]
        if not prior:
            raise SystemExit("SOL market chart does not cover the cohort window")
        sol_points.append([ts, prior[-1]])
    data = build(census, history, sol_points, captured_at, trending)
    data["observed_until_ts"] = OBSERVED_UNTIL
    data["listing_coverage"] = coverage
    data["listing_complete"] = all(v["exhausted"] for v in coverage.values())
    data["enumerated_pools"] = len(census)
    data["historical_candidates"] = len(candidates)
    data["universe_rule"] += (f" Read {a.pages} pages per quote token." if a.pages else " Listing exhausted.")
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    pending = out.with_suffix(".pending.json")
    with pending.open("w", encoding="utf-8") as f:
        json.dump(data, f, separators=(",", ":"), allow_nan=False)
    pending.replace(out)
    with (out.parent / "trending_at_build.json").open("w", encoding="utf-8") as f:
        json.dump({"captured_at": captured_at, "addresses": sorted(trending)}, f)
    print(f"wrote {out} ({out.stat().st_size/1e6:.2f} MB)")
    print(json.dumps(data["checks"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

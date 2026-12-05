"""CoinGecko onchain data access and honest fixture snapshots.

Attribution: On-chain data provided by GeckoTerminal (via CoinGecko API).
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

PUBLIC_BASE = "https://api.coingecko.com/api/v3"
PRO_BASE = "https://pro-api.coingecko.com/api/v3"
NETWORK = "solana"
ATTRIBUTION = "On-chain data provided by GeckoTerminal, via CoinGecko API"
FIXTURES = Path(__file__).parent / "fixtures"
DAY = 86400


class CoinGeckoError(RuntimeError):
    pass


@dataclass(frozen=True)
class Pool:
    address: str
    name: str
    created_at: str
    price_usd: float
    reserve_usd: float
    volume_24h_usd: float
    fdv_usd: float | None
    dex: str

    @property
    def dead(self) -> bool:
        return self.reserve_usd <= 0 or self.volume_24h_usd <= 0


@dataclass(frozen=True)
class Candle:
    ts: int
    open: float
    high: float
    low: float
    close: float
    volume: float


def _load_env_key() -> str | None:
    # The key lives in a local .env (never committed): the project's own, or
    # the parent workspace's. Read it in-process only; never log it.
    here = Path(__file__).resolve().parent
    for env in [here / ".env", *(p / ".env" for p in list(here.parents)[:4])]:
        if not env.exists():
            continue
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.startswith("COINGECKO_API_KEY="):
                return line.split("=", 1)[1].strip().strip('"\'') or None
    return None


class Client:
    """Demo key -> api.coingecko.com; Pro/Analyst key -> pro-api.coingecko.com."""

    def __init__(self, api_key: str | None = None, timeout: int = 25, retries: int = 2):
        self.api_key = api_key or os.environ.get("COINGECKO_API_KEY") or _load_env_key()
        # CG-Z... keys are issued on the paid Pro/Analyst tiers. The public
        # /ping response rejects them with error 10010, so never send one there.
        self.pro = bool(self.api_key and self.api_key.startswith("CG-"))
        self.base = PRO_BASE if self.pro else PUBLIC_BASE
        self.header = "x-cg-pro-api-key" if self.pro else "x-cg-demo-api-key"
        self.timeout = timeout
        self.retries = retries

    def get(self, path: str, params: dict | None = None) -> dict:
        try:
            return self._get(path, params)
        except CoinGeckoError as e:
            # A Demo-tier key is also "CG-..." shaped. If the paid base
            # rejects it, retry once on the public base instead of failing.
            if not self.pro or "HTTP 400" not in str(e) and "HTTP 401" not in str(e):
                raise
            self.pro, self.base, self.header = False, PUBLIC_BASE, "x-cg-demo-api-key"
            return self._get(path, params)

    def _get(self, path: str, params: dict | None = None) -> dict:
        url = self.base + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        headers = {"User-Agent": "degensurvivorship/1.0", "Accept": "application/json"}
        if self.api_key:
            headers[self.header] = self.api_key
        last = ""
        for attempt in range(self.retries + 1):
            try:
                req = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    return json.loads(r.read().decode())
            except urllib.error.HTTPError as e:
                last = f"HTTP {e.code}: {e.read(160).decode(errors='replace')}"
                if e.code not in (429, 500, 502, 503, 504):
                    break
            except (urllib.error.URLError, TimeoutError) as e:
                last = str(e)
            if attempt < self.retries:
                time.sleep(2 ** attempt)
        raise CoinGeckoError(f"GET {url} failed: {last}")

    def ping(self) -> dict:
        return self.get("/ping")

    def key_usage(self) -> dict:
        if not self.pro:
            raise CoinGeckoError("/key needs a Pro/Analyst key")
        return self.get("/key")

    def new_pools(self, page: int = 1) -> list[Pool]:
        return parse_pools(self.get(f"/onchain/networks/{NETWORK}/new_pools", {"page": page}))

    def trending_pools(self, pages: int = 10) -> list[Pool]:
        seen: dict[str, Pool] = {}
        for page in range(1, pages + 1):
            batch = parse_pools(self.get(f"/onchain/networks/{NETWORK}/trending_pools", {"page": page}))
            if not batch:
                break
            for pool in batch:
                seen[pool.address] = pool
        return list(seen.values())

    def pool(self, address: str) -> Pool:
        return parse_pool(self.get(f"/onchain/networks/{NETWORK}/pools/{address}")["data"])

    def ohlcv(self, address: str, limit: int = 500, timeframe: str = "day") -> list[Candle]:
        path = f"/onchain/networks/{NETWORK}/pools/{address}/ohlcv/{timeframe}"
        rows = self.get(path, {"aggregate": 1, "limit": limit, "currency": "usd",
                               "include_empty_intervals": "true"})["data"]["attributes"]["ohlcv_list"]
        return sorted((Candle(*row[:6]) for row in rows), key=lambda c: c.ts)

    def market_chart(self, days: int = 30) -> list[Candle]:
        data = self.get(f"/coins/{NETWORK}/market_chart", {"vs_currency": "usd", "days": days})
        return [Candle(ts // 1000, p, p, p, p, 0) for ts, p in data["prices"]]


def _num(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def parse_pool(obj: dict) -> Pool:
    a = obj["attributes"]
    rel = obj.get("relationships", {})
    dex = (rel.get("dex", {}).get("data", {}) or {}).get("id", "unknown")
    return Pool(
        address=a["address"], name=a.get("name", a["address"]),
        created_at=a.get("pool_created_at", ""),
        price_usd=_num(a.get("base_token_price_usd")),
        reserve_usd=_num(a.get("reserve_in_usd")),
        volume_24h_usd=_num((a.get("volume_usd") or {}).get("h24")),
        fdv_usd=_num(a.get("fdv_usd")) or None, dex=dex,
    )


def parse_pools(payload: dict) -> list[Pool]:
    return [parse_pool(p) for p in payload.get("data", []) if p.get("type") == "pool"]


def fixture(name: str) -> dict:
    with (FIXTURES / name).open(encoding="utf-8") as f:
        return json.load(f)


COHORT = "cohort_t0.json"


def _cohort() -> dict:
    return fixture(COHORT)


def cohort_t0() -> tuple[int, int]:
    """(t0 timestamp, hold_days) of the saved historical snapshot."""
    c = _cohort()
    return int(c["t0_ts"]), int(c["hold_days"])


def load_fixture_pools() -> list[Pool]:
    # A real 2026-10-22 t0 snapshot: pools created 2023-2026, 142 alive
    # entries, one of which has no trades by the 2026-10-26 exit day.
    return [parse_pool({"type": "pool", "attributes": a}) for a in _cohort()["pools"].values()]


def fixture_candles() -> dict[str, list[Candle]]:
    return {address: [Candle(*row[:6]) for row in rows]
            for address, rows in _cohort()["candles"].items()}


def market_chart_fixture() -> list[Candle]:
    data = fixture("sol_market_chart.json")
    return [Candle(ts // 1000, p, p, p, p, 0) for ts, p in data["prices"]]


def cohort_market_window(market: list[Candle], hold_days: int = 1,
                         t0: int | None = None) -> list[Candle]:
    """Calendar-day window [t0, t0 + hold_days] over hourly SOL prices."""
    if t0 is None:
        t0 = cohort_t0()[0]
    window = [c for c in market if t0 <= c.ts <= t0 + hold_days * DAY]
    if len(window) < 2:
        raise CoinGeckoError("SOL market chart does not cover the cohort window")
    return window


def pools_with_candles(client: "Client", pools: list[Pool], t0: int,
                       limit: int = 40) -> dict[str, list[Candle]]:
    """Own daily candles for the highest-volume pools that traded at t0."""
    out: dict[str, list[Candle]] = {}
    for pool in sorted(pools, key=lambda p: -p.volume_24h_usd)[:limit]:
        candles = client.ohlcv(pool.address)
        if candles and candles[0].ts <= t0 <= candles[-1].ts:
            out[pool.address] = candles
    return out


def live_window(client: "Client", hold_days: int) -> list[Candle]:
    """Historical live window: exit is the last complete UTC day."""
    market = client.market_chart(max(30, hold_days + 2))
    t0 = (market[-1].ts // DAY) * DAY - hold_days * DAY
    return cohort_market_window(market, hold_days, t0)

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

BASE = "https://api.coingecko.com/api/v3"
NETWORK = "solana"
ATTRIBUTION = "On-chain data provided by GeckoTerminal, via CoinGecko API"
FIXTURES = Path(__file__).parent / "fixtures"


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


class Client:
    """Keyless demo where possible; COINGECKO_API_KEY enables keyed endpoints."""

    def __init__(self, api_key: str | None = None, timeout: int = 25, retries: int = 2):
        self.api_key = api_key or os.environ.get("COINGECKO_API_KEY") or None
        self.timeout = timeout
        self.retries = retries

    def get(self, path: str, params: dict | None = None) -> dict:
        url = BASE + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        headers = {"User-Agent": "degensurvivorship/1.0", "Accept": "application/json"}
        if self.api_key:
            headers["x-cg-demo-api-key"] = self.api_key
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

    def new_pools(self, page: int = 1) -> list[Pool]:
        # shortcode: bare /new_pools is the only onchain list endpoint reachable
        # without a key on the public demo in Dec 2026; use a key for full history.
        return parse_pools(self.get(f"/onchain/networks/{NETWORK}/new_pools", {"page": page}))

    def pool(self, address: str) -> Pool:
        return parse_pool(self.get(f"/onchain/networks/{NETWORK}/pools/{address}")["data"])

    def ohlcv(self, address: str, limit: int = 180) -> list[Candle]:
        path = f"/onchain/networks/{NETWORK}/pools/{address}/ohlcv/day"
        data = self.get(path, {"aggregate": 1, "limit": limit, "currency": "usd",
                               "include_empty_intervals": "true"})["data"]["attributes"]["ohlcv_list"]
        return [Candle(*row[:6]) for row in data]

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


def load_fixture_pools() -> list[Pool]:
    pools = parse_pools(fixture("live_new_pools.json"))
    return sorted(pools, key=lambda p: (-p.volume_24h_usd, p.address))


def market_chart_fixture() -> list[Candle]:
    data = fixture("sol_market_chart.json")
    return [Candle(ts // 1000, p, p, p, p, 0) for ts, p in data["prices"]]


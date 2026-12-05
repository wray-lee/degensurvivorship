"""CoinGecko onchain access, live windows, and the saved historical cohort.

Attribution: On-chain data provided by GeckoTerminal (via CoinGecko API).

Timing convention: every daily candle is labelled by the UTC midnight that
*starts* it.  A fill at instant T therefore uses the candle whose ts is
T - 86400, i.e. the last candle that finished at T.  No fill ever reads a
candle that starts at or after the fill instant.
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.client import HTTPException
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from dataclasses import dataclass
from pathlib import Path

PUBLIC_BASE = "https://api.coingecko.com/api/v3"
PRO_BASE = "https://pro-api.coingecko.com/api/v3"
NETWORK = "solana"
DAY = 86400
ATTRIBUTION = "On-chain data provided by GeckoTerminal, via CoinGecko API"
FIXTURES = Path(__file__).parent / "fixtures"

# Daily OHLCV changes at most once a day (and the in-progress candle is dropped
# by the live window).  A short cache makes a second live run in the same
# minute reproducible and cheap.
_OHLCV_CACHE: dict = {}
_OHLCV_LOCK = threading.Lock()
_OHLCV_TTL = 120

# Pools whose two tokens are both stablecoins are not a trading strategy, they
# are a dollar carry; the backtester skips them (e.g. PYUSD / USDC).
STABLES = frozenset({
    "USDC", "USDT", "PYUSD", "USDS", "DAI", "USD1", "FDUSD", "TUSD", "USDE",
    "USDY", "EURC", "BUSD", "USDD", "GUSD", "FRAX", "USDG", "USDP",
})


class CoinGeckoError(RuntimeError):
    pass


@dataclass(frozen=True)
class Pool:
    address: str
    name: str
    created_at: str
    price_usd: float          # close of the entry candle (known at t0)
    volume_usd: float         # USD traded in the entry candle (known at t0)
    momentum: float | None = None       # entry candle close vs prior close
    last_trade_ts: int | None = None    # last daily candle with any trade
    dex: str = ""
    base_token: str = ""
    quote_token: str = ""
    observed_until: int | None = None   # exclusive end of completed-day observations

    def symbols(self) -> tuple[str, str]:
        parts = [p.strip().upper() for p in self.name.split("/")]
        parts += [""] * (2 - len(parts))
        return parts[0], parts[1]

    @property
    def stable_pair(self) -> bool:
        return all(s in STABLES for s in self.symbols())


@dataclass(frozen=True)
class Candle:
    ts: int
    open: float
    high: float
    low: float
    close: float
    volume: float


def _load_env_key() -> str | None:
    # The key lives in a local .env (never committed): this project's, or the
    # parent workspace's. Read it in-process only; never log it.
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
        # Probe /ping before a keyed live run; a prefix alone cannot verify a tier.
        self.pro = bool(self.api_key and self.api_key.startswith("CG-"))
        self.base = PRO_BASE if self.pro else PUBLIC_BASE
        self.header = "x-cg-pro-api-key" if self.pro else "x-cg-demo-api-key"
        self.timeout = timeout
        self.retries = retries
        self.check_cancel = None
        self._pace = threading.Lock()
        self._next_request = 0.0

    def get(self, path: str, params: dict | None = None) -> dict:
        try:
            return self._get(path, params)
        except CoinGeckoError as e:
            text = str(e)
            # A Demo-tier key is also "CG-" shaped. If the paid base rejects
            # it, retry once on the public base instead of failing.
            if path != "/ping" or not self.pro or ("HTTP 400" not in text and "HTTP 401" not in text):
                raise
            self.pro, self.base, self.header = False, PUBLIC_BASE, "x-cg-demo-api-key"
            return self._get(path, params)

    def _get(self, path: str, params: dict | None = None) -> dict:
        url = self.base + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        headers = {"User-Agent": "market-data-client/1.0", "Accept": "application/json"}
        if self.api_key:
            headers[self.header] = self.api_key
        last = ""
        for attempt in range(self.retries + 1):
            try:
                with self._pace:
                    time.sleep(max(0.0, self._next_request - time.monotonic()))
                    if self.check_cancel:
                        self.check_cancel()
                    self._next_request = time.monotonic() + (0.16 if self.pro else 2.1)
                req = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    return json.loads(r.read().decode())
            except (json.JSONDecodeError, UnicodeDecodeError) as e:
                raise CoinGeckoError("CoinGecko returned invalid JSON") from e
            except urllib.error.HTTPError as e:
                last = f"HTTP {e.code}"
                if e.code not in (429, 500, 502, 503, 504):
                    break
            except (urllib.error.URLError, TimeoutError, HTTPException) as e:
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

    def pools(self, page: int = 1) -> list[Pool]:
        return parse_pools(self.get(f"/onchain/networks/{NETWORK}/pools", {"page": page}))

    def new_pools(self, page: int = 1) -> list[Pool]:
        return parse_pools(self.get(f"/onchain/networks/{NETWORK}/new_pools", {"page": page}))

    def token_pools(self, token: str, page: int = 1) -> list[Pool]:
        return parse_pools(self.get(f"/onchain/networks/{NETWORK}/tokens/{token}/pools",
                                   {"page": page}))

    def trending_pools(self, pages: int = 10) -> list[Pool]:
        seen: dict[str, Pool] = {}
        for page in range(1, pages + 1):
            batch = parse_pools(self.get(f"/onchain/networks/{NETWORK}/trending_pools",
                                         {"page": page}))
            if not batch:
                break
            for pool in batch:
                seen[pool.address] = pool
        return list(seen.values())

    def pool(self, address: str) -> Pool:
        return parse_pool(self.get(f"/onchain/networks/{NETWORK}/pools/{address}")["data"])

    def ohlcv(self, address: str, limit: int = 500, timeframe: str = "day",
              before_timestamp: int | None = None, *, fresh: bool = False) -> list[Candle]:
        key = (address, limit, timeframe, before_timestamp)
        now = time.time()
        with _OHLCV_LOCK:
            hit = _OHLCV_CACHE.get(key)
            if not fresh and hit and hit[0] > now:
                return list(hit[1])
        path = f"/onchain/networks/{NETWORK}/pools/{address}/ohlcv/{timeframe}"
        params = {"aggregate": 1, "limit": limit, "currency": "usd",
                  "token": "base", "include_empty_intervals": "true"}
        if before_timestamp is not None:
            params["before_timestamp"] = before_timestamp
        try:
            rows = self.get(path, params)["data"]["attributes"]["ohlcv_list"]
            candles = sorted((Candle(*row[:6]) for row in rows), key=lambda c: c.ts)
            if any(not all(math.isfinite(v) and v >= 0 for v in
                           (c.ts, c.open, c.high, c.low, c.close, c.volume))
                   or c.low > min(c.open, c.close) or c.high < max(c.open, c.close)
                   or c.low > c.high for c in candles):
                raise ValueError("non-finite or negative candle")
        except (KeyError, TypeError, ValueError) as e:
            raise CoinGeckoError("CoinGecko returned malformed pool candles") from e
        with _OHLCV_LOCK:
            if len(_OHLCV_CACHE) >= 1024:
                _OHLCV_CACHE.clear()
            _OHLCV_CACHE[key] = (now + _OHLCV_TTL, candles)
        return list(candles)

    def market_chart(self, days: int = 30) -> list[Candle]:
        data = self.get("/coins/solana/market_chart", {"vs_currency": "usd", "days": days})
        return [Candle(ts // 1000, p, p, p, p, 0) for ts, p in data["prices"]]


def _num(v) -> float:
    try:
        value = float(v)
        return value if math.isfinite(value) else 0.0
    except (TypeError, ValueError):
        return 0.0


def parse_pool(obj: dict) -> Pool:
    a = obj["attributes"]
    rel = obj.get("relationships", {})
    dex = (rel.get("dex", {}).get("data", {}) or {}).get("id", "")
    return Pool(
        address=a["address"],
        name=a.get("name", a["address"]),
        created_at=a.get("pool_created_at", "") or "",
        price_usd=_num(a.get("base_token_price_usd")),
        volume_usd=_num((a.get("volume_usd") or {}).get("h24")),
        dex=dex,
        base_token=((rel.get("base_token", {}).get("data") or {}).get("id", "")).removeprefix("solana_"),
        quote_token=((rel.get("quote_token", {}).get("data") or {}).get("id", "")).removeprefix("solana_"),
    )


def parse_pools(payload: dict) -> list[Pool]:
    try:
        rows = payload["data"]
        if not isinstance(rows, list):
            raise ValueError("pool data must be a list")
        return [parse_pool(p) for p in rows if p.get("type") == "pool"]
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        raise CoinGeckoError("CoinGecko returned malformed pool listings") from e


# ---------------------------------------------------------------------------
# Saved historical cohort
# ---------------------------------------------------------------------------

COHORT = "cohort_t0.json"


def fixture(name: str) -> dict:
    with (FIXTURES / name).open(encoding="utf-8") as f:
        return json.load(f)


@lru_cache(maxsize=1)
def _cohort_at(mtime_ns: int) -> dict:
    return fixture(COHORT)


def _cohort() -> dict:
    return _cohort_at((FIXTURES / COHORT).stat().st_mtime_ns)


def cohort_meta() -> dict:
    c = _cohort()
    return {k: v for k, v in c.items() if k not in ("pools",)}


def cohort_t0() -> tuple[int, int]:
    """(entry instant, hold_days). Entry is the close of the snapshot day."""
    c = _cohort()
    return int(c["t0_ts"]), int(c["hold_days"])


def load_fixture_pools() -> list[Pool]:
    c = _cohort()
    return [Pool(
        address=a,
        name=r["name"],
        created_at=r.get("created_at", "") or "",
        price_usd=float(r["entry_price"]),
        volume_usd=float(r["entry_volume_usd"]),
        momentum=r.get("momentum"),
        last_trade_ts=r.get("last_trade_ts"),
        dex=r.get("dex", ""),
        base_token=r.get("base_token", ""),
        quote_token=r.get("quote_token", ""),
        observed_until=c.get("observed_until_ts"),
    ) for a, r in c["pools"].items()]


def fixture_candles() -> dict[str, list[Candle]]:
    c = _cohort()
    return {a: [Candle(*row) for row in r.get("candles", [])]
            for a, r in c["pools"].items()}


def fixture_market() -> list[Candle]:
    return [Candle(ts, p, p, p, p, 0) for ts, p in _cohort()["sol"]]


# ---------------------------------------------------------------------------
# Candle timing helpers
# ---------------------------------------------------------------------------

def candle_ending_at(candles: list[Candle], ts: int) -> Candle | None:
    """The last candle that finished at or before instant ts."""
    best = None
    for c in candles:
        if c.ts <= ts - DAY and (best is None or c.ts > best.ts):
            best = c
    return best


def candle_at_or_before(candles: list[Candle], ts: int) -> Candle | None:
    best = None
    for c in candles:
        if c.ts <= ts and (best is None or c.ts > best.ts):
            best = c
    return best


def complete_candles(candles: list[Candle], now: float) -> list[Candle]:
    """Drop the in-progress current-day candle: a daily candle is complete
    only once its whole interval has elapsed."""
    return [c for c in candles if c.ts + DAY <= now]


def latest_complete_midnight(now: float) -> int:
    """The latest UTC midnight whose candle has finished (today 00:00)."""
    return int(now // DAY) * DAY


def _price_at(points: list[Candle], ts: int) -> float:
    prior = [c for c in points if c.ts <= ts]
    if not prior:
        raise CoinGeckoError("SOL market chart does not cover the requested instant")
    return prior[-1].close


def market_points(client: Client, t0: int, t1: int) -> list[Candle]:
    """One SOL close per UTC midnight from t0 through t1."""
    days = max(30, (t1 - t0) // DAY + 2)
    chart = client.market_chart(days)
    return [Candle(t0 + d * DAY, p, p, p, p, 0)
            for d in range((t1 - t0) // DAY + 1)
            for p in [_price_at(chart, t0 + d * DAY)]]


# ---------------------------------------------------------------------------
# Live universe
# ---------------------------------------------------------------------------

QUOTE_TOKENS = {
    "SOL": "So11111111111111111111111111111111111111112",
    "USDC": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
    "USDT": "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",
}


def listed_pools(client: Client, pages: int = 0) -> tuple[list[Pool], dict]:
    """Enumerate until an empty page, or return explicitly capped coverage."""
    seen = {}
    coverage = {}
    for symbol, token in QUOTE_TOKENS.items():
        page = 1
        previous = None
        while not pages or page <= pages:
            batch = client.token_pools(token, page)
            addresses = frozenset(p.address for p in batch)
            if not batch:
                break
            if addresses == previous:
                raise CoinGeckoError("Listing pagination repeated a page; enumeration is incomplete")
            previous = addresses
            for pool in batch:
                seen[pool.address] = pool
            page += 1
        coverage[symbol] = {"pages_read": page if not batch else page - 1,
                            "exhausted": not batch}
    return list(seen.values()), coverage


def live_candidates(client: Client, pages: int = 10) -> list[Pool]:
    """A labelled 10-page-per-token current listing sample."""
    return listed_pools(client, pages)[0]


def pools_with_candles(client: Client, pools: list[Pool], t0: int, t1: int,
                       now: float, workers: int = 6) -> tuple[list[Pool], dict[str, list[Candle]]]:
    """Fetch each pool's own daily candles and keep only pools that actually
    traded in the last completed day before t0."""
    limit = max(30, int((now - t0) // DAY) + 3)

    def fetch(pool):
        return pool, client.ohlcv(pool.address, limit=limit)

    out_pools: list[Pool] = []
    out_candles: dict[str, list[Candle]] = {}
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for pool, raw in ex.map(fetch, pools):
            candles = complete_candles(raw, now)
            entry = candle_ending_at(candles, t0)
            if not entry or entry.ts != t0 - DAY or entry.close <= 0 or entry.volume <= 0:
                continue
            prev = candle_ending_at(candles, t0 - DAY)
            nz = [c.ts for c in candles if c.volume > 0]
            out_pools.append(Pool(
                address=pool.address,
                name=pool.name,
                created_at=pool.created_at,
                price_usd=entry.close,
                volume_usd=entry.volume,
                momentum=(entry.close / prev.close - 1) if prev and prev.close > 0 else None,
                last_trade_ts=max(nz) if nz else None,
                dex=pool.dex,
                base_token=pool.base_token,
                quote_token=pool.quote_token,
                observed_until=latest_complete_midnight(now),
            ))
            out_candles[pool.address] = candles
    return out_pools, out_candles

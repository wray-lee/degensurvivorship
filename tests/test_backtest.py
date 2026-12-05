import json
import math
import sys
import threading
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer

import pytest

from backtester import BacktestConfig, report, run, slippage_usd
from cgdata import (DAY, Candle, Client, Pool, cohort_meta, cohort_t0,
                    complete_candles, fixture, fixture_candles, fixture_market,
                    latest_complete_midnight, load_fixture_pools, parse_pools,
                    pools_with_candles)
from server import Handler, run_backtest


def utc(y, m, d, h=0):
    return int(datetime(y, m, d, h, tzinfo=timezone.utc).timestamp())


def mk_candle(ts, close, volume=1000.0):
    return Candle(ts, close, close, close, close, volume)


def mk_market(t0, prices):
    return [mk_candle(t0 + i * DAY, p) for i, p in enumerate(prices)]


def mk_pool(addr, name, price, volume, momentum=None, last=None):
    return Pool(addr, name, "2026-01-01T00:00:00Z", price, volume, momentum, last, "test")


# ---------------------------------------------------------------------------
# The saved cohort: construction, timing, deaths
# ---------------------------------------------------------------------------

def test_cohort_is_labelled_with_listing_coverage():
    meta = cohort_meta()
    trending = set(fixture("trending_at_build.json")["addresses"])
    pools = load_fixture_pools()
    overlap = sum(1 for p in pools if p.address in trending)
    assert len(pools) > 500
    assert 0 < len(trending) <= 200
    assert overlap / len(pools) < 0.5
    assert meta["checks"]["not_in_trending"] > 1000
    assert meta["listing_complete"] is False
    assert all(v["pages_read"] == 200 for v in meta["listing_coverage"].values())


def test_cohort_carries_observed_deaths_not_a_quiet_day():
    c = fixture("cohort_t0.json")
    t0, hold = cohort_t0()
    exit_ts = t0 + hold * DAY
    dead = [p for p in c["pools"].values() if p["dead_at_exit"]]
    assert dead, "the saved cohort must retain pools that stopped trading"
    for p in dead:
        assert p["last_trade_ts"] < exit_ts
        assert all(row[0] < exit_ts for row in p["candles"])
    # The old ZEC example: zero volume on the exit day but trading resumed
    # afterwards is a quiet day, not a death.
    quiet = [p for p in c["pools"].values()
             if p["last_trade_ts"] is not None and p["last_trade_ts"] >= exit_ts
             and any(row[0] == exit_ts - DAY and row[5] == 0 for row in p["candles"])]
    assert quiet
    assert all(not p["dead_at_exit"] for p in quiet)


def test_new_pool_cohort_holds_a_pool_that_died():
    meta = cohort_meta()
    t0, hold = cohort_t0()
    pools, candles = load_fixture_pools(), fixture_candles()
    market = fixture_market()
    new = [p for p in pools if (p.created_at or "")[:10] == meta["snapshot_day"]]
    assert len(new) >= 3
    result = run(new, market, {p.address: candles[p.address] for p in new},
                 BacktestConfig(hold_days=hold, top_n=50, min_volume_usd=0))
    assert result.dead_pools_held >= 1
    assert any(p.dead and p.no_trades_at_exit for p in result.positions)


def test_fixture_entry_attributes_are_the_entry_candle():
    c = fixture("cohort_t0.json")
    entry_ts = int(datetime.fromisoformat(c["snapshot_day"] + "T00:00:00+00:00").timestamp())
    assert entry_ts == c["t0_ts"] - DAY
    for p in c["pools"].values():
        entry = next((row for row in p["candles"] if row[0] == entry_ts), None)
        assert entry is not None
        assert p["entry_price"] == entry[4]
        assert p["entry_volume_usd"] == entry[5]
        assert entry[5] > 0


def test_fixture_has_no_present_day_snapshot_attributes():
    allowed = {"name", "address", "created_at", "dex", "entry_price",
               "entry_volume_usd", "momentum", "last_trade_ts", "dead_at_exit",
               "candles", "base_token", "quote_token"}
    for p in fixture("cohort_t0.json")["pools"].values():
        assert set(p) == allowed


def test_saved_market_window_is_calendar_days_and_close_to_close():
    t0, hold = cohort_t0()
    market = fixture_market()
    assert market[0].ts == t0
    assert market[-1].ts == t0 + hold * DAY
    assert (market[4].close / market[0].close - 1) == pytest.approx(-0.0269, abs=0.0005)


def test_saved_sol_attribution_uses_the_fill_closes():
    t0, hold = cohort_t0()
    result = run(load_fixture_pools(), fixture_market(), fixture_candles(),
                 BacktestConfig(hold_days=hold))
    invested = sum(p.amount_usd for p in result.positions if p.pool.symbols()[1] == "SOL")
    assert result.attribution["sol_market_usd"] == pytest.approx(
        invested * result.market_return, abs=1e-9)
    assert invested < sum(p.amount_usd for p in result.positions)


def test_universe_returns_vary_by_pool_and_use_own_candles():
    t0, hold = cohort_t0()
    result = run(load_fixture_pools(), fixture_market(), fixture_candles(),
                 BacktestConfig(hold_days=hold))
    returns = {round(u["return_pct"], 3) for u in result.universe}
    assert len(returns) > 100
    assert any(u["status"] == "died" for u in result.universe)
    assert any(u["status"] == "no trades at exit" for u in result.universe)


# ---------------------------------------------------------------------------
# Fill timing: no 24h look-ahead
# ---------------------------------------------------------------------------

def test_entry_is_the_close_of_the_candle_ending_at_t0():
    t0 = utc(2026, 3, 10)
    pool = mk_pool("p", "AAA / SOL", 100, 1e6)
    candles = {"p": [mk_candle(t0 - DAY, 100), mk_candle(t0, 500, 9000),
                     mk_candle(t0 + DAY, 120)]}
    result = run([pool], mk_market(t0, [100, 100, 100]), candles,
                 BacktestConfig(budget_usd=100, hold_days=2, top_n=1,
                                fee_rate=0, max_position_fraction=1))
    pos = result.positions[0]
    assert pos.entry_price == 100          # candle ending at t0, not the 500 print after it
    assert pos.exit_price == 120
    assert pos.pool_return == pytest.approx(0.2)


def test_exit_is_the_close_of_the_candle_ending_at_t1():
    t0 = utc(2026, 3, 10)
    pool = mk_pool("p", "AAA / SOL", 100, 1e6)
    candles = {"p": [mk_candle(t0 - DAY, 100), mk_candle(t0, 90),
                     mk_candle(t0 + DAY, 10)]}
    result = run([pool], mk_market(t0, [100, 100]), candles,
                 BacktestConfig(budget_usd=100, hold_days=1, top_n=1,
                                fee_rate=0, max_position_fraction=1))
    pos = result.positions[0]
    assert pos.exit_price == 90            # not the candle that starts at t1
    assert pos.pool_return == pytest.approx(-0.1)


def test_hold_days_are_calendar_days_not_candle_indexes():
    t0 = utc(2026, 3, 10)
    pool = mk_pool("p", "AAA / SOL", 100, 1e6)
    candles = {"p": [mk_candle(t0 - DAY, 100), mk_candle(t0 + 3 * DAY, 90)]}
    result = run([pool], mk_market(t0, [100, 100, 100, 100, 90]), candles,
                 BacktestConfig(hold_days=4, top_n=1, fee_rate=0))
    assert len(result.equity_curve) == 5
    assert result.equity_curve[-1]["ts"] - result.equity_curve[0]["ts"] == 4 * DAY


# ---------------------------------------------------------------------------
# Attribution is computed directly, not plugged
# ---------------------------------------------------------------------------

def test_attribution_is_direct_pool_and_market_components():
    t0 = utc(2026, 3, 10)
    pool = mk_pool("p", "AAA / SOL", 100, 1e12)
    candles = {"p": [mk_candle(t0 - DAY, 100, 1e12), mk_candle(t0, 120, 1e12)]}
    result = run([pool], mk_market(t0, [100, 105]), candles,
                 BacktestConfig(budget_usd=100, hold_days=1, top_n=1,
                                fee_rate=0, max_position_fraction=1))
    assert result.positions[0].amount_usd == pytest.approx(100)
    assert result.attribution["sol_market_usd"] == pytest.approx(5.0)
    assert result.attribution["pool_price_usd"] == pytest.approx(15.0)
    assert result.attribution["total_usd"] == pytest.approx(20.0)


def test_attribution_components_sum_to_total_on_fixture():
    t0, hold = cohort_t0()
    result = run(load_fixture_pools(), fixture_market(), fixture_candles(),
                 BacktestConfig(hold_days=hold, top_n=8))
    a = result.attribution
    assert sum(v for k, v in a.items() if k != "total_usd") == pytest.approx(a["total_usd"], abs=1e-6)
    assert a["sol_market_usd"] + a["pool_price_usd"] == pytest.approx(
        sum(p.amount_usd * p.pool_return for p in result.positions), abs=1e-6)


def test_cash_never_goes_negative_at_tiny_budget_and_high_fees():
    t0, hold = cohort_t0()
    result = run(load_fixture_pools(), fixture_market(), fixture_candles(),
                 BacktestConfig(budget_usd=1, top_n=50, fee_rate=0.05,
                                hold_days=hold, max_position_fraction=1))
    assert result.cash_usd >= 0
    assert all(p.amount_usd >= 0 for p in result.positions)
    assert result.equity_curve[-1]["equity_usd"] == pytest.approx(result.equity_usd)


# ---------------------------------------------------------------------------
# Sizing, ranking, filters, slippage
# ---------------------------------------------------------------------------

def test_position_cap_uses_entry_day_volume_not_a_future_reserve():
    t0 = utc(2026, 3, 10)
    pool = mk_pool("p", "AAA / SOL", 100, 1000)
    candles = {"p": [mk_candle(t0 - DAY, 100), mk_candle(t0, 100)]}
    result = run([pool], mk_market(t0, [100, 100]), candles,
                 BacktestConfig(budget_usd=10_000, hold_days=1, top_n=1,
                                fee_rate=0, max_position_fraction=0.02))
    assert 0 < result.positions[0].amount_usd <= 20.000001


def test_stable_stable_pairs_are_skipped():
    t0 = utc(2026, 3, 10)
    stable = mk_pool("s", "PYUSD / USDC", 1, 1e6)
    real = mk_pool("r", "SOL / USDC", 100, 1e6)
    candles = {p: [mk_candle(t0 - DAY, 100), mk_candle(t0, 100)] for p in ("s", "r")}
    result = run([stable, real], mk_market(t0, [100, 100]), candles,
                 BacktestConfig(hold_days=1, top_n=5))
    assert [p.pool.address for p in result.positions] == ["r"]


def test_rank_selects_volume_momentum_or_reversal():
    t0 = utc(2026, 3, 10)
    a = mk_pool("a", "A / SOL", 100, 1000, momentum=0.5)
    b = mk_pool("b", "B / SOL", 100, 2000, momentum=-0.5)
    c = mk_pool("c", "C / SOL", 100, 3000, momentum=None)
    candles = {p.address: ([mk_candle(t0 - 2 * DAY, 100 / (1 + p.momentum))] if p.momentum is not None else [])
               + [mk_candle(t0 - DAY, 100, p.volume_usd), mk_candle(t0, 100)] for p in (a, b, c)}
    market = mk_market(t0, [100, 100])
    picks = {}
    for rank in ("volume", "momentum", "reversal"):
        result = run([a, b, c], market, candles,
                     BacktestConfig(hold_days=1, top_n=1, rank=rank))
        picks[rank] = result.positions[0].pool.address
    assert picks == {"volume": "c", "momentum": "a", "reversal": "b"}


def test_slippage_grows_with_order_size_and_is_zero_without_liquidity():
    small = slippage_usd(10, 10_000)
    large = slippage_usd(100, 10_000)
    assert small > 0
    assert large > small * 10
    assert slippage_usd(10, 0) == 0


def test_no_pools_matching_the_filters_stays_in_cash():
    t0, hold = cohort_t0()
    result = run(load_fixture_pools(), fixture_market(), fixture_candles(),
                 BacktestConfig(hold_days=hold, min_volume_usd=1e15))
    assert not result.positions and result.equity_usd == result.budget_usd


# ---------------------------------------------------------------------------
# Live mode: last complete UTC day, reproducible inside a day
# ---------------------------------------------------------------------------

def test_live_exit_uses_the_last_complete_utc_day():
    now = utc(2026, 12, 5, 1)
    assert latest_complete_midnight(now) == utc(2026, 12, 5)
    candles = [mk_candle(utc(2026, 12, 4), 100), mk_candle(utc(2026, 12, 5), 1394.63)]
    assert [c.ts for c in complete_candles(candles, now)] == [utc(2026, 12, 4)]
    assert complete_candles(candles, now + 20) == complete_candles(candles, now)


class FakeOHLCV:
    def __init__(self, candles):
        self.candles = candles

    def ohlcv(self, address, limit=500, timeframe="day"):
        return list(self.candles)


def test_live_pools_drop_the_in_progress_candle_and_are_reproducible():
    now = utc(2026, 12, 5, 1)
    exit_ts = latest_complete_midnight(now)
    t0 = exit_ts - 4 * DAY
    rows = [mk_candle(t0 - 2 * DAY + i * DAY, 100 + i) for i in range(8)]  # 11-29..12-06
    pools = [mk_pool("p", "AAA / SOL", 0, 0)]
    pool_out, candle_out = pools_with_candles(FakeOHLCV(rows), pools, t0, exit_ts, now)
    assert len(pool_out) == 1
    assert max(c.ts for c in candle_out["p"]) == utc(2026, 12, 4)   # no 12-05 candle
    assert pool_out[0].price_usd == 101                              # entry candle 11-30
    assert pool_out[0].momentum == pytest.approx(101 / 100 - 1)
    again, _ = pools_with_candles(FakeOHLCV(rows), pools, t0, exit_ts, now + 20)
    assert again[0].price_usd == pool_out[0].price_usd
    assert again[0].last_trade_ts == pool_out[0].last_trade_ts


# ---------------------------------------------------------------------------
# HTTP API: validation, errors, no stale success
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def api_url():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}/api/backtest"
    server.shutdown()
    server.server_close()


def http_post(url, payload):
    data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


BAD_PAYLOADS = [
    ("negative budget", {"budget": -100}),
    ("zero budget", {"budget": 0}),
    ("huge raw budget", b'{"budget": 1e309}'),
    ("nan budget string", {"budget": "nan"}),
    ("text budget", {"budget": "abc"}),
    ("boolean budget", {"budget": True}),
    ("zero top", {"top": 0}),
    ("negative top", {"top": -5}),
    ("fractional top", {"top": 2.5}),
    ("hold beyond saved cohort", {"hold_days": 40}),
    ("negative volume", {"min_volume": -1}),
    ("live string", {"live": "false"}),
    ("live number", {"live": 1}),
    ("bad rank", {"rank": "bogus"}),
    ("bad cohort", {"cohort": "bogus"}),
    ("malformed json", b"{"),
    ("empty body", b""),
]


@pytest.mark.parametrize("label,payload", BAD_PAYLOADS, ids=[p[0] for p in BAD_PAYLOADS])
def test_http_rejects_bad_input_with_a_clear_error(api_url, label, payload):
    code, raw = http_post(api_url, payload)
    assert code == 400, (label, raw)
    body = json.loads(raw)
    assert body.get("error")
    assert "internal error" not in body["error"]


def test_http_zero_match_is_reported_as_cash(api_url):
    code, raw = http_post(api_url, {"min_volume": 1e12})
    assert code == 200
    out = json.loads(raw)
    assert out["positions"] == []
    assert out["final_equity_usd"] == out["budget_usd"] == 100
    assert out["return_pct"] == 0
    assert all(point["equity_usd"] == 100 for point in out["equity_curve"])
    assert "Cash-only" in out["selection_notice"]
    assert all(round_["return_pct"] == 0 and round_["positions"] == 0 for round_ in out["walk_forward"])


def test_http_valid_demo_run_is_strict_json_and_complete(api_url):
    code, raw = http_post(api_url, {"budget": 100, "top": 5, "hold_days": 4})
    assert code == 200
    # Strict parse: Python calls parse_constant only for NaN/Infinity tokens,
    # so a successful strict parse proves the payload is valid JSON.  A pool
    # name may legitimately contain the letters "NaN".
    out = json.loads(raw, parse_constant=lambda x: (_ for _ in ()).throw(ValueError(x)))
    assert math.isfinite(out["final_equity_usd"])
    assert out["pools_in_universe"] > 500
    assert out["pools_selected"] == 5
    assert out["dead_pools_in_universe"] >= 1
    assert len(out["universe"]) == out["pools_in_universe"]
    assert len(out["equity_curve"]) == 5
    assert out["sol_return_pct"] == pytest.approx(-2.69, abs=0.01)
    sol_amount = sum(p["amount_usd"] for p in out["positions"] if p["quote_token"] == "So11111111111111111111111111111111111111112")
    assert out["attribution_usd"]["sol_market_usd"] == pytest.approx(sol_amount * out["sol_return_pct"] / 100, abs=0.01)
    assert len(out["walk_forward"]) == 7
    assert all("pnl_usd" in p and "return_pct" in p for p in out["positions"])
    assert sum(v for k, v in out["attribution_usd"].items() if k != "total_usd") == pytest.approx(
        out["attribution_usd"]["total_usd"], abs=0.01)


def test_http_new_pool_cohort_shows_a_dead_holding(api_url):
    code, raw = http_post(api_url, {"cohort": "new", "top": 50, "min_volume": 0, "hold_days": 4})
    assert code == 200
    out = json.loads(raw)
    assert out["dead_pools_held"] >= 1
    assert any(p["status"] == "died" for p in out["positions"])


def test_progress_and_cancel_over_http(api_url, monkeypatch):
    import server

    entered, release = threading.Event(), threading.Event()

    def blocked_run(body, progress):
        assert body["live"] is True
        progress("fetching pool candles", "2 pools")
        entered.set()
        assert release.wait(5)
        progress("simulating entries and exits")
        pytest.fail("Canceled run continued")

    monkeypatch.setattr(server, "run_backtest", blocked_run)
    base = api_url.removesuffix("/api/backtest")
    code, raw = http_post(base + "/api/runs", {"async": "backtest", "live": True})
    assert code == 202
    status_url = base + json.loads(raw)["status_url"]
    job = server.JOBS[json.loads(raw)["id"]]
    try:
        assert entered.wait(5)
        with urllib.request.urlopen(status_url) as response:
            assert response.status == 202
            state = json.load(response)
            assert state["stage"] == "fetching pool candles" and state["detail"] == "2 pools"
        assert http_post(status_url + "/cancel", {})[0] == 202
    finally:
        release.set()
    for _ in range(100):
        if job.finished is not None:
            break
        threading.Event().wait(.01)
    with pytest.raises(urllib.error.HTTPError) as error:
        urllib.request.urlopen(status_url)
    assert error.value.code == 499
    assert "Canceled" in json.load(error.value)["error"]
    assert job.result is None


def test_server_honors_host_and_port(monkeypatch):
    import server
    seen = []
    class FakeServer:
        def __init__(self, address, handler):
            seen.append((address, handler))
        def serve_forever(self):
            pass
    monkeypatch.setattr(server, "ThreadingHTTPServer", FakeServer)
    monkeypatch.setattr(sys, "argv", ["server.py", "--host", "0.0.0.0", "--port", "9123"])
    server.main()
    assert seen == [(("0.0.0.0", 9123), server.Handler)]


def test_run_backtest_direct_validation():
    for payload in ({"budget": "abc"}, {"hold_days": -1}, {"live": "false"},
                    {"top": 0}, {"rank": "nope"}):
        with pytest.raises(ValueError):
            run_backtest(payload)


def test_report_uses_configured_budget():
    t0, hold = cohort_t0()
    result = run(load_fixture_pools(), fixture_market(), fixture_candles(),
                 BacktestConfig(budget_usd=250, top_n=3, hold_days=hold))
    assert report(result)["return_pct"] == pytest.approx(
        (result.equity_usd / 250 - 1) * 100, abs=0.001)


# ---------------------------------------------------------------------------
# API client and parsing
# ---------------------------------------------------------------------------

def test_parse_pools_handles_missing_numbers():
    payload = {"data": [{"type": "pool", "attributes": {
        "address": "abc", "name": "X / SOL", "reserve_in_usd": None,
        "volume_usd": {"h24": "12.5"}, "base_token_price_usd": "bad",
    }}]}
    pool = parse_pools(payload)[0]
    assert pool.price_usd == 0
    assert pool.volume_usd == 12.5


def test_client_sends_pro_key_header_to_pro_base(monkeypatch):
    seen = {}

    class FakeResponse:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return b'{"ok":true}'

    def fake_urlopen(req, timeout):
        seen["url"] = req.full_url
        seen.update(dict(req.header_items()))
        return FakeResponse()

    monkeypatch.setattr("cgdata.urllib.request.urlopen", fake_urlopen)
    c = Client(api_key="CG-Z-test")
    assert c.get("/ping") == {"ok": True}
    assert seen["url"].startswith("https://pro-api.coingecko.com/api/v3")
    assert any(k.lower() == "x-cg-pro-api-key" and v == "CG-Z-test" for k, v in seen.items())


def test_demo_key_falls_back_to_public_base(monkeypatch):
    calls = []

    class FakeResponse:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return b'{"ok":true}'

    def fake_urlopen(req, timeout):
        calls.append(req.full_url)
        if "pro-api" in req.full_url:
            raise urllib.error.HTTPError(req.full_url, 401, "bad key", {}, None)
        return FakeResponse()

    monkeypatch.setattr("cgdata.urllib.request.urlopen", fake_urlopen)
    c = Client(api_key="CG-DEMO-shape")
    assert c.get("/ping") == {"ok": True}
    assert calls[0].startswith("https://pro-api.coingecko.com")
    assert calls[-1].startswith("https://api.coingecko.com")
    assert c.header == "x-cg-demo-api-key"


def test_plain_demo_key_uses_public_base(monkeypatch):
    seen = {}

    class FakeResponse:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return b'{}'

    def fake_urlopen(req, timeout):
        seen["url"] = req.full_url
        return FakeResponse()

    monkeypatch.setattr("cgdata.urllib.request.urlopen", fake_urlopen)
    Client(api_key="DEMO-123").get("/ping")
    assert seen["url"].startswith("https://api.coingecko.com/api/v3")


def test_cohort_builder_keeps_entry_day_traders_and_observed_deaths():
    import importlib.util
    ROOT = __import__("pathlib").Path(__file__).resolve().parents[1]
    # Load the builder read-only and feed it synthetic candles: no network.
    spec = importlib.util.spec_from_file_location("build_cohort", ROOT / "tools" / "build_cohort.py")
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    t0 = build.T0_TS
    entry = build.ENTRY_TS
    exit_c = build.EXIT_CANDLE_TS
    alive = [[entry, 1, 1, 1, 2.0, 100], [exit_c, 1, 1, 1, 2.2, 50]]
    dead = [[entry - 2 * DAY, 1, 1, 1, 5.0, 10], [entry, 1, 1, 1, 5.0, 20]]
    quiet_dead_day = [[entry, 1, 1, 1, 3.0, 30], [exit_c, 1, 1, 1, 3.0, 0],
                      [exit_c + DAY, 1, 1, 1, 3.1, 5]]
    census = {a: {"name": n, "address": a, "created_at": "2024-01-01T00:00:00Z", "dex": "x"}
              for a, n in [("a", "AAA / SOL"), ("d", "DDD / SOL"), ("q", "QQQ / SOL")]}
    history = {"a": alive, "d": dead, "q": quiet_dead_day}
    sol = [[t0 + i * DAY, 100.0] for i in range(5)]
    out = build.build(census, history, sol, "2026-12-05T00:00:00Z", [])
    assert set(out["pools"]) == {"a", "d", "q"}
    assert out["pools"]["d"]["dead_at_exit"] is True
    assert out["pools"]["q"]["dead_at_exit"] is False   # trades again after the quiet exit
    assert out["pools"]["a"]["entry_price"] == 2.0
    assert out["checks"]["pools"] == 3


@pytest.mark.parametrize("quote,expected", [("USDC", 0), ("SOL", 5)])
def test_sol_allocation_only_applies_to_sol_quote(quote, expected):
    t0 = utc(2026, 3, 10)
    pool = mk_pool("p", "AAA / " + quote, 100, 1e12)
    rows = {"p": [mk_candle(t0 - DAY, 100, 1e12), mk_candle(t0, 120, 1e12)]}
    result = run([pool], mk_market(t0, [100, 105]), rows,
                 BacktestConfig(hold_days=1, fee_rate=0))
    assert result.attribution["sol_market_usd"] == pytest.approx(expected)
    assert result.attribution["pool_price_usd"] == pytest.approx(20 - expected)


def test_no_exit_trading_has_zero_recovery_even_if_it_resumes():
    t0 = utc(2026, 3, 10)
    for last in (t0 - DAY, t0 + 2 * DAY):
        pool = mk_pool("p", "AAA / SOL", 10, 10000, last=last)
        rows = {"p": [mk_candle(t0 - DAY, 10, 10000), mk_candle(t0, 10, 0)]}
        result = run([pool], mk_market(t0, [100, 100]), rows, BacktestConfig(hold_days=1))
        pos = result.positions[0]
        assert pos.proceeds_usd == pos.exit_price == 0
        assert pos.pool_return == -1
        assert pos.dead == (last < t0 + DAY)
        assert pos.pnl_usd == -pos.entry_cost_usd
        assert result.cash_usd >= 0


def test_simultaneous_entries_never_reuse_exit_proceeds():
    t0 = utc(2026, 3, 10)
    pools = [mk_pool(a, a + " / USDC", 1, 10000) for a in ("A", "B", "C")]
    rows = {p.address: [mk_candle(t0 - DAY, 1, 10000), mk_candle(t0, 1000, 10000)] for p in pools}
    result = run(pools, mk_market(t0, [100, 100]), rows,
                 BacktestConfig(hold_days=1, fee_rate=.05))
    assert sum(p.entry_cost_usd for p in result.positions) <= 100
    assert all(p.entry_cost_usd <= 100 / 3 for p in result.positions)
    assert all(p.proceeds_usd <= p.amount_usd * 1000 for p in result.positions)


def test_selection_deduplicates_base_asset_across_venues_and_quotes():
    from dataclasses import replace
    t0 = utc(2026, 3, 10)
    pools = [replace(mk_pool(a, n, 1, v), base_token=b) for a, n, v, b in
             [("a", "SOL / USDC", 3000, "sol"), ("b", "SOL / USDT", 2000, "sol"),
              ("c", "BTC / USDC", 1000, "token1"), ("d", "BTC / USDC", 500, "token2")]]
    rows = {p.address: [mk_candle(t0 - DAY, 1, p.volume_usd), mk_candle(t0, 1)] for p in pools}
    result = run(pools, mk_market(t0, [1, 1]), rows, BacktestConfig(hold_days=1))
    assert [p.pool.address for p in result.positions] == ["a", "c", "d"]


def test_exit_impact_uses_exit_volume():
    t0 = utc(2026, 3, 10)
    pool = mk_pool("p", "AAA / USDC", 1, 1e8)
    rows = {"p": [mk_candle(t0 - DAY, 1, 1e8), mk_candle(t0, 1, 1)]}
    result = run([pool], mk_market(t0, [1, 1]), rows, BacktestConfig(budget_usd=1e6, hold_days=1, fee_rate=.003))
    pos = result.positions[0]
    assert pos.amount_usd > 900_000
    assert pos.unsold_usd == pytest.approx(pos.amount_usd - .02)
    assert pos.proceeds_usd == pytest.approx(.02 - slippage_usd(.02, 1) - .02 * .003)
    assert result.equity_usd == pytest.approx(1e6 - pos.entry_cost_usd + pos.proceeds_usd)
    assert result.attribution['unsold_usd'] == -pos.unsold_usd


def test_listing_enumerates_past_50_and_propagates_errors():
    from cgdata import listed_pools, CoinGeckoError
    class Listing:
        def token_pools(self, token, page):
            return [mk_pool(str(page), "X / SOL", 1, 1)] if page <= 52 else []
    pools, coverage = listed_pools(Listing())
    assert len(pools) == 52
    assert all(v["exhausted"] and v["pages_read"] == 53 for v in coverage.values())
    class Broken:
        def token_pools(self, token, page):
            raise CoinGeckoError("HTTP 429")
    with pytest.raises(CoinGeckoError):
        listed_pools(Broken())


def test_malformed_ohlcv_payload_is_a_readable_failure(monkeypatch):
    from cgdata import CoinGeckoError
    client = Client(api_key="test")
    monkeypatch.setattr(client, "get", lambda *a: {"data": {"attributes": {"ohlcv_list": [[1, 2]]}}})
    with pytest.raises(CoinGeckoError, match="malformed"):
        client.ohlcv("malformed-test")


def test_http_upstream_errors_are_actionable_and_hide_raw_payload(api_url, monkeypatch):
    from cgdata import CoinGeckoError
    def broken(body, progress):
        raise CoinGeckoError("GET https://example.test/private failed HTTP 429")
    monkeypatch.setattr("server.live_run", broken)
    status, raw = http_post(api_url, {"live": True})
    assert status == 503
    assert "Saved cohort" in json.loads(raw)["error"]
    assert b"https://" not in raw


def test_active_day_guard_and_fee_validation():
    t0 = utc(2026, 3, 10)
    pool = mk_pool("p", "AAA / SOL", 1, 1000)
    rows = {"p": [mk_candle(t0 - DAY, 1), mk_candle(t0, 1)]}
    assert not run([pool], mk_market(t0, [1, 1]), rows, BacktestConfig(hold_days=1, min_active_days=3)).positions
    for payload in ({"fee_pct": 6}, {"fee_pct": "nan"}, {"min_active_days": 8}, {"start_day": 28}):
        with pytest.raises(ValueError):
            run_backtest(payload)


@pytest.mark.parametrize("payload", [{}, {"data": None}, {"data": [{"type": "pool"}]}, {"data": [None]}])
def test_malformed_listing_is_never_treated_as_an_empty_page(payload):
    from cgdata import CoinGeckoError
    with pytest.raises(CoinGeckoError, match="malformed"):
        parse_pools(payload)


def test_later_entry_round_rebuilds_volume_and_momentum_from_its_own_day():
    t0 = utc(2026, 3, 10)
    pool = mk_pool("p", "AAA / USDC", 1, 1000, momentum=100)
    rows = {"p": [mk_candle(t0 - DAY, 10, 500), mk_candle(t0, 20, 1000), mk_candle(t0 + DAY, 30, 1000)]}
    result = run([pool], mk_market(t0 + DAY, [1, 1]), rows, BacktestConfig(hold_days=1))
    assert result.positions[0].pool.volume_usd == 1000
    assert result.positions[0].pool.momentum == 1
    assert result.positions[0].entry_price == 20


def test_keyless_live_fails_before_network(monkeypatch, api_url):
    monkeypatch.delenv("COINGECKO_API_KEY", raising=False)
    monkeypatch.setattr("cgdata._load_env_key", lambda: None)
    monkeypatch.setattr("cgdata.Client.get", lambda *a, **kw: pytest.fail("keyless network call"))
    status, raw = http_post(api_url, {"live": True})
    assert status == 503
    assert "COINGECKO_API_KEY" in json.loads(raw)["error"]


def test_stale_entry_day_is_not_an_investable_pool():
    t0 = utc(2026, 3, 10)
    pool = mk_pool("p", "AAA / SOL", 1, 1000)
    rows = {"p": [mk_candle(t0 - 2 * DAY, 1), mk_candle(t0, 10)]}
    assert not run([pool], mk_market(t0, [1, 1]), rows, BacktestConfig(hold_days=1)).positions


def test_live_quiet_exit_is_not_called_dead_without_followup():
    from dataclasses import replace
    t0 = utc(2026, 3, 10)
    pool = replace(mk_pool("p", "AAA / SOL", 1, 1000, last=t0-DAY), observed_until=t0+DAY)
    result = run([pool], mk_market(t0, [1, 1]), {"p": [mk_candle(t0-DAY, 1)]}, BacktestConfig(hold_days=1))
    assert result.positions[0].no_trades_at_exit
    assert not result.positions[0].dead
    assert result.positions[0].proceeds_usd == 0

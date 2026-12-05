import json

import pytest

from backtester import BacktestConfig, report, run, slippage_usd
from cgdata import (Candle, Client, Pool, cohort_market_window, cohort_t0,
                    fixture_candles, live_window, load_fixture_pools,
                    market_chart_fixture, parse_pools)
from server import Handler, run_backtest


def test_saved_cohort_is_historical_and_carries_own_candles():
    pools, candles = load_fixture_pools(), fixture_candles()
    t0, hold = cohort_t0()
    assert len(pools) >= 100
    assert all(p.address in candles for p in pools)
    assert hold >= 4
    years = sorted(p.created_at[:4] for p in pools)
    assert years[0] != years[-1]


def test_an_exit_death_is_observed_in_the_saved_window():
    pools, candles = load_fixture_pools(), fixture_candles()
    t0, hold = cohort_t0()
    dead = [p for p in pools
            if any(c.ts == t0 + hold * 86400 and c.volume <= 0 for c in candles[p.address])]
    assert len(dead) >= 1


def test_slippage_grows_with_order_size_and_is_zero_for_empty_pool():
    small = slippage_usd(10, 10_000)
    large = slippage_usd(100, 10_000)
    assert small > 0
    assert large > small * 10
    assert slippage_usd(10, 0) == 0


def test_slippage_rejects_order_at_or_above_reserve():
    with pytest.raises(ValueError):
        slippage_usd(100, 100)


def test_pools_are_priced_by_their_own_candles():
    pools, candles = load_fixture_pools(), fixture_candles()
    t0, hold = cohort_t0()
    market = cohort_market_window(market_chart_fixture(), hold, t0)
    result = run(pools, market, candles, cfg=BacktestConfig(top_n=8, hold_days=hold))
    exits = [p.exit_price / p.entry_price - 1 for p in result.positions]
    assert len(set(round(x, 6) for x in exits)) > 1
    assert result.attribution["sol_market_usd"] != result.attribution["total_usd"]


def test_hold_days_are_calendar_days_not_candle_indexes():
    market = market_chart_fixture()
    t0, _ = cohort_t0()
    one = cohort_market_window(market, 1, t0)
    four = cohort_market_window(market, 4, t0)
    assert one[-1].ts - one[0].ts == 86400
    assert four[-1].ts - four[0].ts == 4 * 86400


def test_no_trade_candle_is_kept_without_invented_haircut():
    alive = Pool("a", "Alive / SOL", "2026-01-01T00:00:00Z", 1.0, 10_000, 500, None, "x")
    quiet = Pool("q", "Quiet / SOL", "2026-01-01T00:00:00Z", 1.0, 10_000, 400, None, "x")
    market = [Candle(0, 1, 1, 1, 1, 0), Candle(86400, 1, 1, 1, 1.1, 0)]
    candles = {"q": [Candle(0, 1, 1, 1, 2, 10), Candle(86400, 1, 1, 1, 2, 0)]}
    result = run([alive, quiet], market, candles,
                 cfg=BacktestConfig(top_n=5, min_liquidity_usd=0, min_volume_24h_usd=0))
    q = next(p for p in result.positions if p.pool.address == "q")
    assert q.dead_at_exit and q.exit_price == 2
    assert result.dead_pools_held == 1
    assert result.cash_usd >= 0


def test_dead_pools_are_counted_when_filter_excludes_them():
    dead = Pool("dead", "Dead / SOL", "2026-01-01T00:00:00Z", 1.0, 0, 0, None, "x")
    alive = Pool("alive", "Alive / SOL", "2026-01-01T00:00:00Z", 1.0, 10_000, 500, None, "x")
    market = [Candle(0, 1, 1, 1, 1, 0), Candle(86400, 1, 1, 1, 1.1, 0)]
    result = run([alive, dead], market)
    assert result.dead_pools_excluded == 1
    assert result.positions[0].pool.address == "alive"


def test_cash_never_goes_negative_under_tiny_budget_and_large_fees():
    pools, candles = load_fixture_pools(), fixture_candles()
    t0, hold = cohort_t0()
    result = run(pools, cohort_market_window(market_chart_fixture(), hold, t0), candles,
                 cfg=BacktestConfig(budget_usd=10, top_n=10, fee_rate=0.02, hold_days=hold))
    assert result.cash_usd >= 0
    assert all(p.amount_usd >= 0 for p in result.positions)


def test_attribution_components_equal_total():
    pools, candles = load_fixture_pools(), fixture_candles()
    t0, hold = cohort_t0()
    result = run(pools, cohort_market_window(market_chart_fixture(), hold, t0), candles,
                 cfg=BacktestConfig(hold_days=hold))
    a = result.attribution
    assert abs(sum(v for k, v in a.items() if k != "total_usd") - a["total_usd"]) < 1e-6


def test_report_uses_configured_budget():
    pools, candles = load_fixture_pools(), fixture_candles()
    t0, hold = cohort_t0()
    result = run(pools, cohort_market_window(market_chart_fixture(), hold, t0), candles,
                 cfg=BacktestConfig(budget_usd=250, top_n=3, hold_days=hold))
    assert abs(report(result)["return_pct"] - (result.equity_usd / 250 - 1) * 100) < 0.001


def test_parse_pools_handles_missing_numbers():
    payload = {"data": [{"type": "pool", "attributes": {
        "address": "abc", "name": "X / SOL", "reserve_in_usd": None,
        "volume_usd": {"h24": "12.5"}, "base_token_price_usd": "bad",
    }}]}
    pool = parse_pools(payload)[0]
    assert pool.price_usd == 0
    assert pool.reserve_usd == 0
    assert pool.volume_24h_usd == 12.5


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
    import urllib.error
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


def test_demo_key_and_keyless_paths_use_public_base(monkeypatch):
    seen = {}
    class FakeResponse:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return b'{}'
    def fake_urlopen(req, timeout):
        seen["url"] = req.full_url
        return FakeResponse()
    monkeypatch.setenv("COINGECKO_API_KEY", "")
    monkeypatch.setattr("cgdata.urllib.request.urlopen", fake_urlopen)
    Client(api_key="DEMO-123").get("/ping")
    assert seen["url"].startswith("https://api.coingecko.com/api/v3")


def test_api_rejects_malformed_payload():
    class FakeHandler(Handler):
        path = "/api/backtest"
        def __init__(self): pass
        def send_response(self, code): self.code = code
    for payload in [b"{", b'{"budget": "abc"}', b'{"hold_days": -1}']:
        h = FakeHandler()
        h.rfile = type("R", (), {"read": lambda self, n: payload})()
        h.headers = {"Content-Length": str(len(payload))}
        sent = {}
        h._json = lambda code, body: sent.update(code=code, body=body)
        h.do_POST()
        assert sent["code"] == 400
        assert "error" in sent["body"]


def test_demo_api_returns_a_finite_result():
    out = run_backtest({"budget": 100, "top": 5, "hold_days": 4})
    assert out["final_equity_usd"] > 0
    assert out["dead_pools_held"] >= 1
    assert out["mode"] == "saved t0 cohort"

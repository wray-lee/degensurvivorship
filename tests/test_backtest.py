import json
from pathlib import Path

import pytest

from backtester import BacktestConfig, report, run, slippage_usd
from cgdata import Client, Candle, Pool, load_fixture_pools, market_chart_fixture, parse_pools


def test_fixture_pools_include_dead_and_alive():
    pools = load_fixture_pools()
    assert len(pools) >= 10
    assert any(p.dead for p in pools)
    assert any(not p.dead for p in pools)


def test_slippage_grows_with_order_size_and_is_zero_for_empty_pool():
    small = slippage_usd(10, 10_000)
    large = slippage_usd(100, 10_000)
    assert small > 0
    assert large > small * 10
    assert slippage_usd(10, 0) == 0


def test_slippage_rejects_order_at_or_above_reserve():
    with pytest.raises(ValueError):
        slippage_usd(100, 100)


def test_dead_pool_is_kept_in_attribution_when_selected():
    alive = Pool("alive", "Alive / SOL", "2026-01-01T00:00:00Z", 1.0, 10_000, 500, None, "x")
    dead = Pool("dead", "Dead / SOL", "2026-01-01T00:00:00Z", 1.0, 100, 900, None, "x")
    market = [Candle(0, 1, 1, 1, 1, 0), Candle(86400, 1, 1, 1, 1.1, 0)]
    candles = {"dead": [Candle(0, 1, 1, 1, 1, 10), Candle(86400, 1, 1, 1, 1, 0)]}
    result = run([alive, dead], market, candles, cfg=BacktestConfig(top_n=5, min_liquidity_usd=0, min_volume_24h_usd=0))
    assert result.pools_in_universe == 2
    assert len(result.positions) == 2
    dead_pos = next(p for p in result.positions if p.pool.address == "dead")
    assert dead_pos.dead_at_exit
    assert result.dead_pools_held == 1
    assert dead_pos.exit_price is not None
    assert result.attribution["total_usd"] < 0


def test_dead_pools_are_counted_when_filter_excludes_them():
    dead = Pool("dead", "Dead / SOL", "2026-01-01T00:00:00Z", 1.0, 0, 0, None, "x")
    alive = Pool("alive", "Alive / SOL", "2026-01-01T00:00:00Z", 1.0, 10_000, 500, None, "x")
    market = [Candle(0, 1, 1, 1, 1, 0), Candle(86400, 1, 1, 1, 1.1, 0)]
    result = run([alive, dead], market)
    assert result.dead_pools_excluded == 1
    assert result.positions[0].pool.address == "alive"


def test_market_component_plus_other_components_equals_total():
    pools = load_fixture_pools()[:8]
    result = run(pools, market_chart_fixture(), cfg=BacktestConfig(top_n=5))
    a = result.attribution
    assert abs(sum(v for k, v in a.items() if k != "total_usd") - a["total_usd"]) < 1e-6


def test_parse_pools_handles_missing_numbers():
    payload = {"data": [{"type": "pool", "attributes": {
        "address": "abc", "name": "X / SOL", "reserve_in_usd": None,
        "volume_usd": {"h24": "12.5"}, "base_token_price_usd": "bad",
    }}]}
    pool = parse_pools(payload)[0]
    assert pool.price_usd == 0
    assert pool.reserve_usd == 0
    assert pool.volume_24h_usd == 12.5


def test_client_sends_demo_key_header(monkeypatch):
    seen = {}
    class FakeResponse:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return b'{"ok":true}'
    def fake_urlopen(req, timeout):
        seen.update(dict(req.header_items()))
        return FakeResponse()
    monkeypatch.setattr("cgdata.urllib.request.urlopen", fake_urlopen)
    c = Client(api_key="test-key")
    assert c.get("/ping") == {"ok": True}
    assert any(k.lower() == "x-cg-demo-api-key" and v == "test-key" for k, v in seen.items())


def test_return_pct_uses_configured_budget():
    pools = load_fixture_pools()[:6]
    market = market_chart_fixture()
    result = run(pools, market, cfg=BacktestConfig(budget_usd=250, top_n=3))
    assert abs(report(result)['return_pct'] - (result.equity_usd / 250 - 1) * 100) < 0.001

"""Regression checks for daily exits, reinvestment, and paper-ledger recovery."""
import json
from dataclasses import replace

import pytest

from backtester import BacktestConfig, exit_plan, report, run, select_pools
from cgdata import DAY, Candle, CoinGeckoError, Pool
from paper import tick
from server import run_backtest

T0 = 180000 * DAY


def candle(ts, close=100, volume=1e8, high=None, low=None, opening=None):
    return Candle(ts, close if opening is None else opening,
                  close if high is None else high, close if low is None else low, close, volume)


def market(days, start=T0):
    return [candle(start + i * DAY) for i in range(days + 1)]


def pool(address="p"):
    return Pool(address, address + " / USDC", "2020-01-01", 100, 1e8)


@pytest.mark.parametrize("quiet", [[], [candle(T0, 999, 0)]])
def test_quiet_interim_mark_carries_last_traded_close(quiet):
    rows = {"p": [candle(T0 - DAY), *quiet, candle(T0 + DAY, 120)]}
    result = run([pool()], market(2), rows, BacktestConfig(hold_days=2))
    assert result.equity_curve[1]["equity_usd"] == pytest.approx(result.equity_curve[0]["equity_usd"])
    assert result.positions[0].exit_price == 120
    missing = run([pool()], market(2), {"p": [candle(T0 - DAY)]}, BacktestConfig(hold_days=2))
    assert missing.positions[0].exit_price == 0
    assert missing.equity_curve[1]["equity_usd"] > missing.equity_curve[2]["equity_usd"]


@pytest.mark.parametrize("cfg,bar,expected,reason", [
    (BacktestConfig(stop_loss=.1), candle(T0, 95, high=105, low=80, opening=100), 90, "stop-loss"),
    (BacktestConfig(trailing_stop=1), candle(T0, 95, high=105, low=0, opening=100), 0, "trailing-stop"),
    (BacktestConfig(stop_loss=.1), candle(T0, 75, high=85, low=70, opening=80), 80, "stop-loss"),
    (BacktestConfig(take_profit=.2), candle(T0, 110, high=130, low=90, opening=100), 120, "take-profit"),
    (BacktestConfig(take_profit=.2), candle(T0, 125, high=140, low=120, opening=130), 130, "take-profit"),
    (BacktestConfig(stop_loss=.1, take_profit=.2), candle(T0, 100, high=130, low=80), 90, "stop-loss"),
])
def test_exit_touch_and_gap_rules(cfg, bar, expected, reason):
    _, price, ts, why = exit_plan([bar], T0, T0 + DAY, 100, cfg)
    assert (price, ts, why) == (pytest.approx(expected), T0 + DAY, reason)


def test_trailing_uses_previous_high_and_ignores_empty_and_entry_candles():
    rows = [candle(T0 - DAY, 100, high=999), candle(T0, 130, high=150, low=95, opening=100),
            candle(T0 + DAY, 1000, volume=0, high=1000, low=1),
            candle(T0 + 2 * DAY, 130, high=145, low=125, opening=140)]
    c, price, ts, reason = exit_plan(rows, T0, T0 + 3 * DAY, 100, BacktestConfig(trailing_stop=.1))
    assert price == pytest.approx(135)
    assert ts == T0 + 3 * DAY
    assert reason == "trailing-stop"


def test_realized_exit_cash_stays_flat_and_attribution_reconciles():
    rows = {"p": [candle(T0 - DAY), candle(T0, 80), candle(T0 + DAY, 500), candle(T0 + 2 * DAY, 1000)]}
    result = run([pool()], market(3), rows, BacktestConfig(hold_days=3, stop_loss=.1))
    p = result.positions[0]
    assert p.exit_ts == T0 + DAY
    assert len({round(c["equity_usd"], 8) for c in result.equity_curve[1:]}) == 1
    assert result.equity_usd - result.budget_usd == pytest.approx(result.attribution["total_usd"])
    assert report(result)["positions"][0]["exit_reason"] == "stop-loss"


def test_trend_requires_four_completed_traded_candles_and_rising_volume():
    rows = {"p": [candle(T0 - d * DAY, 140 - d * 10, volume=1000 if d == 1 else 100) for d in (4, 3, 2, 1)]}
    cfg = BacktestConfig(rank="trend")
    _, selected = select_pools([pool()], rows, T0, cfg)
    assert selected[0].momentum == pytest.approx(.3)
    rows["p"].append(candle(T0, 1, 1))
    assert select_pools([pool()], rows, T0, cfg)[1] == selected
    rows["p"][-2] = candle(T0 - DAY, 130, 50)
    assert not select_pools([pool()], rows, T0, cfg)[1]
    assert not select_pools([pool()], {"p": rows["p"][1:]}, T0, cfg)[1]


def test_rebalance_sells_before_refunding_and_reselects_each_window():
    rows = {"a": [candle(T0 - DAY, 100, 1e8), candle(T0, 110, 100), candle(T0 + DAY, 110)],
            "b": [candle(T0 - DAY, 100, 1e6), candle(T0, 100, 1e8), candle(T0 + DAY, 120)]}
    result = run([pool("a"), pool("b")], market(2), rows,
                 BacktestConfig(hold_days=2, rebalance_days=1, top_n=1))
    a, b = result.positions
    assert a.pool.address == "a" and a.exit_reason == "rebalance"
    assert b.pool.address == "b" and b.entry_ts == a.exit_ts
    assert b.entry_cost_usd <= 100 - a.entry_cost_usd + a.proceeds_usd
    assert result.equity_usd - 100 == pytest.approx(result.attribution["total_usd"])
    assert len(result.equity_curve) == 3
    assert next(u for u in result.universe if u["address"] == "b")["exit"] == 120


@pytest.mark.parametrize("body", [{"stop_loss_pct": -1}, {"take_profit_pct": "nan"},
                                    {"trailing_stop_pct": 101}, {"rebalance_days": 1.5}])
def test_strategy_http_boundary_validation(body):
    with pytest.raises(ValueError):
        run_backtest(body)


class FakeClient:
    api_key = "test-in-memory"

    def __init__(self, rows):
        self.rows = rows
        self.calls = 0

    def ping(self):
        self.calls += 1

    def token_pools(self, token, page):
        return [pool()]

    def ohlcv(self, address, limit, *, fresh):
        self.calls += 1
        return self.rows


def test_paper_retries_resume_realized_fill_and_hides_key(tmp_path):
    path = tmp_path / "ledger.json"
    client = FakeClient([candle(T0 - DAY)])
    cfg = {"hold_days": 4, "stop_loss_pct": 10}
    first = tick(path, cfg, client, T0 + 100)
    assert len(first["fills"]) == 1 and first["fills"][0]["side"] == "buy"
    calls = client.calls
    assert tick(path, cfg, client, T0 + 200) == first
    assert client.calls == calls
    client.rows.append(candle(T0, 80))
    second = tick(path, cfg, client, T0 + DAY + 100)
    assert len(second["fills"]) == 2 and second["fills"][-1]["side"] == "sell"
    assert second["fills"][-1]["reason"] == "stop-loss"
    assert second["cash_usd"] == second["equity_usd"]
    assert not second["positions"]
    assert "test-in-memory" not in path.read_text()
    tampered = json.loads(path.read_text())
    tampered["cash_usd"] += 1
    path.write_text(json.dumps(tampered))
    with pytest.raises(ValueError, match="Invalid paper ledger"):
        tick(path, cfg, client, T0 + 2 * DAY)
    path.write_text(json.dumps(second))
    with pytest.raises(ValueError, match="settings differ"):
        tick(path, {**cfg, "stop_loss_pct": 20}, client, T0 + 2 * DAY)
    assert json.loads(path.read_text()) == second


def test_paper_failed_fetch_and_corrupt_ledger_preserve_disk(tmp_path):
    path = tmp_path / "ledger.json"
    client = FakeClient([candle(T0 - DAY)])
    tick(path, {}, client, T0)
    saved = path.read_bytes()
    def broken(*args, **kwargs):
        raise CoinGeckoError("upstream unavailable")
    client.ohlcv = broken
    with pytest.raises(CoinGeckoError):
        tick(path, {}, client, T0 + DAY)
    assert path.read_bytes() == saved
    path.write_text('{"version": 9}')
    with pytest.raises(ValueError, match="Invalid paper ledger"):
        tick(path, {}, client, T0 + DAY)
    assert path.read_text() == '{"version": 9}'


def test_paper_atomic_write_failure_does_not_duplicate_fills(tmp_path, monkeypatch):
    from pathlib import Path
    path = tmp_path / "ledger.json"
    client = FakeClient([candle(T0 - DAY)])
    saved = tick(path, {}, client, T0)
    client.rows.append(candle(T0 + 3 * DAY, 120, volume=1e8))
    original = Path.replace
    def fail(self, target):
        raise OSError("disk error")
    monkeypatch.setattr(Path, "replace", fail)
    with pytest.raises(OSError):
        tick(path, {}, client, T0 + 4 * DAY)
    assert json.loads(path.read_text()) == saved
    monkeypatch.setattr(Path, "replace", original)
    resumed = tick(path, {}, client, T0 + 4 * DAY)
    assert sum(f["side"] == "sell" for f in resumed["fills"]) == 1


def test_client_rejects_inconsistent_ohlc_before_exit_simulation(monkeypatch):
    from cgdata import Client
    client = Client(api_key="test")
    monkeypatch.setattr(client, "get", lambda *args: {"data": {"attributes": {
        "ohlcv_list": [[T0, 100, 80, 90, 110, 1000]]}}})
    with pytest.raises(CoinGeckoError, match="malformed pool candles"):
        client.ohlcv("bad-ohlc-test")


def test_cli_paper_loop_retries_upstream_failure(monkeypatch, tmp_path):
    import cli
    calls = []
    def flaky(path, body):
        calls.append(path)
        if len(calls) == 1:
            raise CoinGeckoError("temporary outage")
        raise KeyboardInterrupt()
    monkeypatch.setattr("paper.tick", flaky)
    monkeypatch.setattr("cli.time.sleep", lambda seconds: None)
    assert cli.main(["--paper", "--loop", "--ledger", str(tmp_path / "ledger.json")]) == 0
    assert len(calls) == 2


def test_paper_nonblocking_lock_prevents_two_writers(tmp_path):
    import os
    if os.name == "nt":
        pytest.skip("fcntl-specific concurrent lock probe")
    import fcntl
    path = tmp_path / "ledger.json"
    with path.with_suffix(".json.lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(ValueError, match="in use"):
            tick(path, {}, FakeClient([]), T0)
    assert not path.exists()

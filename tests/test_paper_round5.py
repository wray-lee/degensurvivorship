"""Regressions for paper turnover caps, delayed candles, and candidate scope."""
import json

import pytest

from cgdata import DAY, Candle, Pool
from paper import DATA_GRACE_HOURS, tick
from server import config_from_body

T0 = 180000 * DAY
HOLD = DAY


def candle(ts, close=100, volume=1e8):
    return Candle(ts, close, close, close, close, volume)


def pool(address="old"):
    return Pool(address, address + " / USDC", "2020-01-01", 100, 1e8)


class FakeClient:
    api_key = "test-in-memory"

    def __init__(self, rows, candidates=None):
        self.rows = rows
        self.candidates = candidates if candidates is not None else [pool()]
        self.calls = []

    def ping(self):
        self.calls.append(("ping",))

    def token_pools(self, token, page):
        self.calls.append(("token_pools", token, page))
        return self.candidates

    def ohlcv(self, address, limit, *, fresh):
        assert fresh
        self.calls.append(("ohlcv", address, limit))
        return list(self.rows[address])


def seeded(path, client, body=None):
    body = body or {"hold_days": 1, "top": 1, "min_volume": 0}
    state = tick(path, body, client, T0)
    assert len(state["positions"]) == 1
    return state, body


def test_exit_gross_is_turnover_capped_and_remainder_has_zero_recovery(tmp_path):
    path = tmp_path / "ledger.json"
    client = FakeClient({"old": [candle(T0 - DAY)]})
    first, body = seeded(path, client)
    entry_cost = first["positions"][0]["entry_cost_usd"]
    client.candidates = []
    client.rows["old"].append(candle(T0, 110, volume=1))

    state = tick(path, body, client, T0 + HOLD + 100)
    sell = state["fills"][-1]
    cap = state["settings"]["max_position_fraction"] * 1
    assert sell["reason"] == "deadline"
    assert sell["notional_usd"] == pytest.approx(cap)
    assert sell["notional_usd"] <= cap
    assert sell["unsold_usd"] == pytest.approx(
        first["positions"][0]["amount_usd"] * 1.1 - cap)
    assert sell["cash_delta_usd"] == pytest.approx(
        sell["notional_usd"] - sell["slippage_usd"] - sell["fee_usd"])
    assert sell["pnl_usd"] == pytest.approx(sell["cash_delta_usd"] - entry_cost)
    assert state["cash_usd"] == pytest.approx(sell["cash_delta_usd"])
    assert state["equity_usd"] == state["cash_usd"]
    assert "unsellable remainder" in state["notice"]
    assert "zero recovery" in state["notice"]


def test_dead_pool_writes_off_after_grace_and_entries_resume(tmp_path, monkeypatch):
    path = tmp_path / "ledger.json"
    client = FakeClient({"a": [candle(T0 - DAY)], "b": [candle(T0 - DAY)]},
                        candidates=[pool("a"), pool("b")])
    body = {"hold_days": 1, "top": 2, "min_volume": 0}
    first = tick(path, body, client, T0)
    deadline = first["positions"][0]["deadline"]
    client.candidates = []
    client.rows["a"].append(candle(T0, 110))
    monkeypatch.setattr("paper.time.time", lambda: deadline + 1)

    delayed = tick(path, body, client, deadline + (DATA_GRACE_HOURS - 1) * 3600)
    assert delayed["data_delayed"] is True
    assert len(delayed["positions"]) == 1
    assert [fill["side"] for fill in delayed["fills"]] == ["buy", "buy", "sell"]
    calls = len(client.calls)
    retried = tick(path, body, client, deadline + 1)
    assert retried["fills"] == delayed["fills"]
    assert retried["positions"][0]["pool"] == delayed["positions"][0]["pool"]
    assert retried["data_delayed"] is True
    assert len(client.calls) > calls

    client.candidates = [pool("c"), pool("d")]
    client.rows.update(c=[candle(deadline, 100)], d=[candle(deadline, 100)])
    settled = tick(path, body, client, deadline + DAY)
    writeoff = next(f for f in settled["fills"] if f["reason"] == "no candle after grace")
    assert writeoff["address"] == "b"
    assert writeoff["ts"] == deadline
    assert writeoff["price"] == writeoff["notional_usd"] == 0
    assert writeoff["cash_delta_usd"] == 0
    assert writeoff["unsold_usd"] == 0
    assert writeoff["pnl_usd"] == pytest.approx(-first["positions"][1]["entry_cost_usd"])
    assert settled["data_delayed"] is False
    assert [p["pool"]["address"] for p in settled["positions"]] == ["c", "d"]
    assert [f["side"] for f in settled["fills"][-2:]] == ["buy", "buy"]
    assert settled["cash_usd"] == pytest.approx(0, abs=1e-9)
    assert not any(p["pool"]["address"] == "b" for p in settled["positions"])


def test_absent_deadline_candle_defers_and_same_day_retry_settles(tmp_path):
    path = tmp_path / "ledger.json"
    client = FakeClient({"old": [candle(T0 - DAY)]})
    first, body = seeded(path, client)
    deadline = first["positions"][0]["deadline"]
    early = tick(path, body, client, deadline + 5 * 60)

    assert early["data_delayed"] is True
    assert [p["pool"] for p in early["positions"]] == [p["pool"] for p in first["positions"]]
    assert len(early["fills"]) == 1
    assert early["cash_usd"] == first["cash_usd"]
    assert early["delayed_candles"][0]["address"] == "old"
    assert early["delayed_candles"][0]["candle_ts"] == T0
    assert json.loads(path.read_text()) == early

    client.candidates = []
    calls = len(client.calls)
    client.rows["old"].append(candle(T0, 110, volume=1))
    settled = tick(path, body, client, deadline + 22 * 3600)
    assert len(client.calls) > calls
    assert settled["data_delayed"] is False
    assert not settled["positions"]
    assert len(settled["fills"]) == 2
    assert settled["fills"][-1]["reason"] == "deadline"
    assert settled["fills"][-1]["ts"] == deadline
    assert settled["fills"][-1]["notional_usd"] == pytest.approx(
        settled["settings"]["max_position_fraction"])


def test_present_zero_volume_gets_zero_recovery(tmp_path):
    path = tmp_path / "ledger.json"
    client = FakeClient({"old": [candle(T0 - DAY)]})
    first, body = seeded(path, client)
    deadline = first["positions"][0]["deadline"]
    client.candidates = []
    client.rows["old"].append(candle(T0, 110, volume=0))

    state = tick(path, body, client, deadline + 60)
    sell = state["fills"][-1]
    assert state["data_delayed"] is False
    assert sell["cash_delta_usd"] == 0
    assert sell["notional_usd"] == 0
    assert sell["unsold_usd"] == 0
    assert sell["reason"] == "deadline"
    assert state["cash_usd"] == first["cash_usd"]
    assert not state["positions"]


def test_normal_same_day_retry_returns_saved_state_without_refetch(tmp_path, monkeypatch):
    path = tmp_path / "ledger.json"
    client = FakeClient({"old": [candle(T0 - DAY)]})
    first, body = seeded(path, client)
    calls = len(client.calls)
    monkeypatch.setattr(client, "ping", lambda: pytest.fail("refetched"))

    assert tick(path, body, client, T0 + 60) == first
    assert len(client.calls) == calls


def test_old_holding_absent_from_current_listing_is_not_reentered(tmp_path):
    path = tmp_path / "ledger.json"
    client = FakeClient({"old": [candle(T0 - DAY)]})
    first, body = seeded(path, client)
    client.candidates = []
    client.rows["old"].append(candle(T0, 110))

    state = tick(path, body, client, T0 + HOLD + 100)
    assert [fill["side"] for fill in state["fills"]] == ["buy", "sell"]
    assert state["fills"][-1]["address"] == "old"
    assert state["fills"][-1]["reason"] == "deadline"
    assert not state["positions"]


def test_real_client_can_bypass_cached_absence(monkeypatch):
    from cgdata import Client
    client = Client(api_key="test")
    rows = []
    monkeypatch.setattr(client, "get", lambda *args: {"data": {"attributes": {"ohlcv_list": rows}}})
    assert not client.ohlcv("delayed-test")
    rows.append([T0, 110, 110, 110, 110, 1000])
    assert client.ohlcv("delayed-test", fresh=True)[0].close == 110


def test_legacy_ledger_without_delay_flag_keeps_same_day_retry(tmp_path):
    path = tmp_path / "ledger.json"
    from dataclasses import asdict
    state = {
        "version": 1, "settings": asdict(config_from_body({"hold_days": 1}, 1)),
        "budget_usd": 100, "cash_usd": 100, "equity_usd": 100,
        "last_ts": T0, "last_entry_ts": T0, "positions": [], "fills": [],
    }
    path.write_text(json.dumps(state))
    assert tick(path, {"hold_days": 1}, now=T0 + 60) == state


def test_absent_candle_settles_after_grace_on_later_tick(tmp_path):
    path = tmp_path / "ledger.json"
    client = FakeClient({"old": [candle(T0 - DAY)]})
    first, body = seeded(path, client)
    pending = tick(path, body, client, T0 + DAY + 60)
    assert pending["data_delayed"] and len(pending["fills"]) == 1
    assert pending["positions"][0]["entry_cost_usd"] == first["positions"][0]["entry_cost_usd"]
    settled = tick(path, body, client, T0 + 3 * DAY + 60)
    assert settled["fills"][-1]["reason"] == "no candle after grace"
    assert settled["fills"][-1]["ts"] == T0 + DAY
    assert settled["fills"][-1]["pnl_usd"] < 0
    assert not settled["positions"]
    assert settled["delayed_candles"] == [{"address": "old", "candle_ts": T0 + 2 * DAY}]


def test_missing_entry_only_refetches_until_observed(tmp_path):
    path = tmp_path / "ledger.json"
    client = FakeClient({"old": []})
    pending = tick(path, {}, client, T0)
    assert pending["data_delayed"] and not pending["fills"]
    client.rows["old"].append(candle(T0 - DAY))
    settled = tick(path, {}, client, T0 + 60)
    assert not settled["data_delayed"] and len(settled["fills"]) == 1
    assert tick(path, {}, client, T0 + 120) == settled

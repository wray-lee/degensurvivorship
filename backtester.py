"""Daily per-pool paper backtest with simultaneous, cash-funded entries.

Missing exit-day trading and value above the exit turnover cap receive zero
recovery. These are liquidation assumptions, not claims about asset value.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace

from cgdata import Candle, Pool, QUOTE_TOKENS, candle_ending_at


@dataclass(frozen=True)
class BacktestConfig:
    budget_usd: float = 100.0
    min_volume_usd: float = 100.0
    max_position_fraction: float = 0.02   # of each side’s traded volume
    fee_rate: float = 0.003               # taker fee per side
    hold_days: int = 4
    top_n: int = 5
    rank: str = "volume"                  # volume | momentum | reversal | trend
    min_active_days: int = 1              # positive-volume days in preceding week
    stop_loss: float = 0.0
    take_profit: float = 0.0
    trailing_stop: float = 0.0
    rebalance_days: int = 0


@dataclass
class Position:
    pool: Pool
    entry_price: float
    exit_price: float
    amount_usd: float
    entry_cost_usd: float
    proceeds_usd: float
    pnl_usd: float
    pool_return: float
    slippage_usd: float
    fee_usd: float
    no_trades_at_exit: bool
    dead: bool
    entry_ts: int = 0
    exit_ts: int = 0
    exit_reason: str = "deadline"
    unsold_usd: float = 0.0


@dataclass
class Result:
    budget_usd: float
    cash_usd: float
    equity_usd: float
    market_return: float
    pools_in_universe: int
    dead_pools_in_universe: int
    positions: list[Position] = field(default_factory=list)
    attribution: dict[str, float] = field(default_factory=dict)
    equity_curve: list[dict] = field(default_factory=list)
    universe: list[dict] = field(default_factory=list)

    @property
    def dead_pools_held(self) -> int:
        return sum(1 for p in self.positions if p.dead)

    @property
    def no_trades_at_exit_held(self) -> int:
        return sum(1 for p in self.positions if p.no_trades_at_exit)


def slippage_usd(order_usd: float, liquidity_usd: float) -> float:
    """Half the order’s share of turnover on its own fill candle, capped at 50%."""
    if order_usd <= 0 or liquidity_usd <= 0:
        return 0.0
    return order_usd * min(0.5, 0.5 * order_usd / liquidity_usd)


def _rank_key(cfg: BacktestConfig):
    if cfg.rank in ("momentum", "trend"):
        return lambda p: (p.momentum is None, -(p.momentum or 0.0), -p.volume_usd)
    if cfg.rank == "reversal":
        return lambda p: (p.momentum is None, p.momentum or 0.0, -p.volume_usd)
    return lambda p: -p.volume_usd


def _exit_for(candles: list[Candle], t1: int) -> tuple[Candle | None, float]:
    """Return the exact exit-day candle and its realizable price proxy.
    A missing or zero-volume candle receives zero recovery."""
    exit_c = next((c for c in candles if c.ts == t1 - 86400), None)
    if exit_c and exit_c.close > 0 and exit_c.volume > 0:
        return exit_c, exit_c.close
    return exit_c, 0.0


def buy_cost(available: float, liquidity: float, cfg: BacktestConfig) -> tuple[float, float, float, float]:
    order = min(available / (1 + cfg.fee_rate), liquidity * cfg.max_position_fraction)
    for _ in range(8):
        cost = order + slippage_usd(order, liquidity) + order * cfg.fee_rate
        if cost <= available:
            break
        order *= max(0.0, (available - 1e-12) / cost)
    slip, fee = slippage_usd(order, liquidity), order * cfg.fee_rate
    cost = order + slip + fee
    if cost > available:
        raise AssertionError("order cost exceeded available cash")
    return order, slip, fee, cost


def sell_value(value: float, candle: Candle | None, cfg: BacktestConfig):
    """Liquidate only up to the turnover cap; write the remaining marked value off."""
    turnover = candle.volume if candle else 0.0
    gross = min(value, turnover * cfg.max_position_fraction)
    slip, fee = slippage_usd(gross, turnover), gross * cfg.fee_rate
    return gross, slip, fee, value - gross


def select_pools(pools: list[Pool], candles_by_pool: dict[str, list[Candle]],
                 t0: int, cfg: BacktestConfig) -> tuple[list[Pool], list[Pool]]:
    eligible = []
    entry_traders = []
    for pool in pools:
        candles = candles_by_pool.get(pool.address, [])
        entry = candle_ending_at(candles, t0)
        active_days = sum(c.volume > 0 for c in candles if t0 - 7 * 86400 <= c.ts < t0)
        if not entry or entry.ts != t0 - 86400 or entry.close <= 0 or entry.volume <= 0:
            continue
        previous = candle_ending_at(candles, t0 - 86400)
        momentum = entry.close / previous.close - 1 if previous and previous.close > 0 else None
        pool = replace(pool, price_usd=entry.close, volume_usd=entry.volume, momentum=momentum)
        entry_traders.append(pool)
        if cfg.rank == "trend":
            history = {c.ts: c for c in candles if t0 - 4 * 86400 <= c.ts < t0}
            window = [history.get(t0 - d * 86400) for d in (4, 3, 2, 1)]
            if any(c is None or c.close <= 0 or c.volume <= 0 for c in window):
                continue
            momentum = entry.close / window[0].close - 1
            if momentum <= 0 or entry.volume <= sum(c.volume for c in window[:-1]) / 3:
                continue
            pool = replace(pool, momentum=momentum)
        if (entry.volume >= cfg.min_volume_usd and active_days >= cfg.min_active_days
                and not pool.stable_pair):
            eligible.append(pool)
    selected = []
    assets = set()
    for pool in sorted(eligible, key=_rank_key(cfg)):
        asset = pool.base_token or pool.symbols()[0]
        if asset in assets:
            continue
        assets.add(asset)
        selected.append(pool)
        if len(selected) == cfg.top_n:
            break
    return entry_traders, selected


def exit_plan(candles: list[Candle], entry_ts: int, deadline: int,
              entry_price: float, cfg: BacktestConfig) -> tuple[Candle | None, float, int, str]:
    """Use prior-candle highs for trailing stops; adverse touch wins ambiguous bars."""
    peak = entry_price
    target = entry_price * (1 + cfg.take_profit) if cfg.take_profit else math.inf
    for c in sorted(candles, key=lambda c: c.ts):
        if c.ts < entry_ts or c.ts >= deadline or c.volume <= 0 or c.close <= 0:
            continue
        stop, reason = 0.0, "stop-loss"
        if cfg.stop_loss:
            stop = entry_price * (1 - cfg.stop_loss)
        if cfg.trailing_stop and (not cfg.stop_loss or peak * (1 - cfg.trailing_stop) > stop):
            stop, reason = peak * (1 - cfg.trailing_stop), "trailing-stop"
        has_stop = bool(cfg.stop_loss or cfg.trailing_stop)
        if has_stop and c.open <= stop:
            return c, c.open, c.ts + 86400, reason
        if c.open >= target:
            return c, c.open, c.ts + 86400, "take-profit"
        if has_stop and c.low <= stop:
            return c, stop, c.ts + 86400, reason
        if c.high >= target:
            return c, target, c.ts + 86400, "take-profit"
        peak = max(peak, c.high)
    c, price = _exit_for(candles, deadline)
    return c, price, deadline, "deadline"


def universe_rows(pools, candles_by_pool, t1):
    universe = []
    for pool in pools:
        candles = candles_by_pool.get(pool.address, [])
        entry_price = pool.price_usd
        exit_c, exit_price = _exit_for(candles, t1)
        no_trades_at_exit = exit_c is None or exit_c.volume <= 0
        dead = (no_trades_at_exit and pool.last_trade_ts is not None and pool.last_trade_ts < t1
                and (pool.observed_until is None or pool.observed_until > t1))
        universe.append({
            "pool": pool.name,
            "address": pool.address,
            "created_at": pool.created_at,
            "volume_usd": pool.volume_usd,
            "entry": entry_price,
            "exit": exit_price,
            "return_pct": (exit_price / entry_price - 1) * 100 if entry_price else 0.0,
            "status": "died" if dead else ("no trades at exit" if no_trades_at_exit else "traded"),
            "dead": dead,
        })

    return universe


def _rebalanced(pools, market, candles, cfg):
    cash = cfg.budget_usd
    positions, curve = [], []
    traders, _ = select_pools(pools, candles, market[0].ts, cfg)
    universe = universe_rows(traders, candles, market[-1].ts)
    attribution = {k: 0.0 for k in ("sol_market_usd", "pool_price_usd", "unsold_usd", "slippage_usd", "fees_usd", "total_usd")}
    for offset in range(0, cfg.hold_days, cfg.rebalance_days):
        window = market[offset:offset + cfg.rebalance_days + 1]
        if cash <= 1e-9:
            part = None
        else:
            part = run(pools, window, candles, replace(cfg, budget_usd=cash,
                       hold_days=len(window) - 1, rebalance_days=0))
        marks = [{"ts": c.ts, "equity_usd": cash} for c in window]
        if part:
            cash = part.equity_usd
            positions.extend(part.positions)
            for p in part.positions:
                if p.exit_reason == "deadline" and p.exit_ts < market[-1].ts:
                    p.exit_reason = "rebalance"
            marks = part.equity_curve
            for key in attribution:
                attribution[key] += part.attribution[key]
        if curve:
            curve.pop()  # The boundary includes the next round's entry costs.
        curve.extend(marks)
    return Result(cfg.budget_usd, cash, cash, market[-1].close / market[0].close - 1,
                  len(universe), sum(u["dead"] for u in universe), positions, attribution, curve, universe)


def run(pools: list[Pool], market: list[Candle],
        candles_by_pool: dict[str, list[Candle]] | None = None,
        cfg: BacktestConfig = BacktestConfig()) -> Result:
    """Cash-funded daily-candle simulation with optional exits and rebalancing."""
    for value in (cfg.budget_usd, cfg.min_volume_usd, cfg.max_position_fraction, cfg.fee_rate):
        if not math.isfinite(value) or value < 0:
            raise ValueError("budget, volume, position fraction and fee must be finite and nonnegative")
    if cfg.budget_usd <= 0 or not 0 <= cfg.fee_rate <= 0.05:
        raise ValueError("budget must be positive and fee must be between 0 and 5% per side")
    if not 0 < cfg.max_position_fraction <= 1 or cfg.top_n < 1:
        raise ValueError("position fraction must be in (0, 1] and top_n must be positive")
    if cfg.rank not in ("volume", "momentum", "reversal", "trend") or not 1 <= cfg.min_active_days <= 7:
        raise ValueError("invalid rank or minimum active days")
    for fraction in (cfg.stop_loss, cfg.take_profit, cfg.trailing_stop):
        if not math.isfinite(fraction) or not 0 <= fraction <= 1:
            raise ValueError("exit fractions must be finite and between 0 and 1")
    for days in (cfg.hold_days, cfg.top_n, cfg.min_active_days, cfg.rebalance_days):
        if isinstance(days, bool) or not isinstance(days, int):
            raise ValueError("day counts and top_n must be integers")
    if cfg.rebalance_days < 0:
        raise ValueError("rebalance_days must be nonnegative")
    if cfg.hold_days < 1:
        raise ValueError("hold_days must be at least 1")
    if len(market) != cfg.hold_days + 1:
        raise ValueError("market must carry one close per day from entry to exit")
    t0, t1 = market[0].ts, market[-1].ts
    if t1 - t0 != cfg.hold_days * 86400:
        raise ValueError("market window must be exactly hold_days calendar days")
    if any(c.ts != t0 + i * 86400 or not math.isfinite(c.close) or c.close <= 0
           for i, c in enumerate(market)):
        raise ValueError("market must have consecutive daily positive finite closes")
    market_return = market[-1].close / market[0].close - 1

    candles_by_pool = candles_by_pool or {}
    if cfg.rebalance_days:
        return _rebalanced(pools, market, candles_by_pool, cfg)
    pools, selected = select_pools(pools, candles_by_pool, t0, cfg)
    cash = cfg.budget_usd
    positions: list[Position] = []
    per_pool = cash / len(selected) if selected else 0.0
    for pool in selected:
        candles = candles_by_pool.get(pool.address, [])
        entry_price = pool.price_usd
        exit_c, exit_price, exit_ts, exit_reason = exit_plan(candles, t0, t1, entry_price, cfg)
        no_trades_at_exit = exit_c is None or exit_c.volume <= 0
        dead = (no_trades_at_exit and pool.last_trade_ts is not None and pool.last_trade_ts < t1
                and (pool.observed_until is None or pool.observed_until > t1))

        liquidity = pool.volume_usd
        available = min(cash, per_pool)
        order, entry_slip, entry_fee, entry_cost = buy_cost(available, liquidity, cfg)
        if order <= 1e-9:
            continue
        cash -= entry_cost

        sell_order, exit_slip, exit_fee, unsold = sell_value(order * (exit_price / entry_price), exit_c, cfg)
        proceeds = sell_order - exit_slip - exit_fee

        positions.append(Position(
            pool=pool,
            entry_price=entry_price,
            exit_price=exit_price,
            amount_usd=order,
            entry_cost_usd=entry_cost,
            proceeds_usd=proceeds,
            pnl_usd=proceeds - entry_cost,
            pool_return=exit_price / entry_price - 1,
            unsold_usd=unsold,
            slippage_usd=entry_slip + exit_slip,
            fee_usd=entry_fee + exit_fee,
            no_trades_at_exit=no_trades_at_exit,
            dead=dead,
            entry_ts=t0, exit_ts=exit_ts, exit_reason=exit_reason,
        ))

    cash_after_entry = cash
    cash += sum(p.proceeds_usd for p in positions)
    gross_pool = sum(p.amount_usd * p.pool_return for p in positions)
    sol_market = sum(p.amount_usd * (market[(p.exit_ts - t0) // 86400].close / market[0].close - 1) for p in positions
                     if p.pool.quote_token == QUOTE_TOKENS["SOL"]
                     or (not p.pool.quote_token and p.pool.symbols()[1] == "SOL"))
    pool_price = gross_pool - sol_market
    unsold = -sum(p.unsold_usd for p in positions)
    slippage = -sum(p.slippage_usd for p in positions)
    fees = -sum(p.fee_usd for p in positions)
    total = sum(p.pnl_usd for p in positions)
    if abs((gross_pool + unsold + slippage + fees) - total) > 1e-6:
        raise AssertionError("attribution does not reconcile")
    if abs((sol_market + pool_price) - gross_pool) > 1e-6:
        raise AssertionError("market and pool attribution do not reconcile")

    curve: list[dict] = []
    for d in range(cfg.hold_days + 1):
        ts = t0 + d * 86400
        if d == 0:
            equity = cfg.budget_usd - sum(p.entry_cost_usd - p.amount_usd for p in positions)
        elif d == cfg.hold_days:
            equity = cash
        else:
            equity = cash_after_entry
            for p in positions:
                if p.exit_ts <= ts:
                    equity += p.proceeds_usd
                    continue
                traded = [c for c in candles_by_pool.get(p.pool.address, [])
                          if c.ts < ts and c.volume > 0 and c.close > 0]
                last = max(traded, key=lambda c: c.ts) if traded else None
                price = last.close if last else p.entry_price
                equity += p.amount_usd * price / p.entry_price
        curve.append({"ts": ts, "equity_usd": equity})

    universe = universe_rows(pools, candles_by_pool, t1)

    return Result(
        budget_usd=cfg.budget_usd,
        cash_usd=cash,
        equity_usd=cash,
        market_return=market_return,
        pools_in_universe=len(pools),
        dead_pools_in_universe=sum(1 for u in universe if u["dead"]),
        positions=positions,
        attribution={
            "sol_market_usd": sol_market,
            "pool_price_usd": pool_price,
            "unsold_usd": unsold,
            "slippage_usd": slippage,
            "fees_usd": fees,
            "total_usd": total,
        },
        equity_curve=curve,
        universe=universe,
    )


def _sig(x: float, digits: int = 8):
    return float(f"{x:.{digits}g}") if x is not None else None


def report(result: Result) -> dict:
    return {
        "pools_in_universe": result.pools_in_universe,
        "pools_selected": len(result.positions),
        "dead_pools_in_universe": result.dead_pools_in_universe,
        "dead_pools_held": result.dead_pools_held,
        "no_trades_at_exit_held": result.no_trades_at_exit_held,
        "budget_usd": round(result.budget_usd, 2),
        "final_equity_usd": round(result.equity_usd, 2),
        "return_pct": round((result.equity_usd / result.budget_usd - 1) * 100, 3),
        "sol_return_pct": round(result.market_return * 100, 3),
        "attribution_usd": {k: round(v, 3) for k, v in result.attribution.items()},
        "equity_curve": [{"ts": c["ts"], "equity_usd": round(c["equity_usd"], 2)}
                         for c in result.equity_curve],
        "positions": [{
            "pool": p.pool.name,
            "entry_ts": p.entry_ts,
            "exit_ts": p.exit_ts,
            "exit_reason": p.exit_reason,
            "base_token": p.pool.base_token,
            "quote_token": p.pool.quote_token,
            "address": p.pool.address,
            "amount_usd": round(p.amount_usd, 2),
            "entry": _sig(p.entry_price),
            "exit": _sig(p.exit_price),
            "pnl_usd": round(p.pnl_usd, 3),
            "return_pct": round((p.pool_return - p.unsold_usd / p.amount_usd) * 100, 3),
            "unsold_usd": round(p.unsold_usd, 3),
            "proceeds_usd": round(p.proceeds_usd, 3),
            "slippage_usd": round(p.slippage_usd, 3),
            "fee_usd": round(p.fee_usd, 3),
            "status": "died" if p.dead else ("no trades at exit" if p.no_trades_at_exit else "traded"),
        } for p in result.positions],
        "universe": [{
            "pool": u["pool"],
            "address": u["address"],
            "volume_usd": round(u["volume_usd"], 2),
            "entry": _sig(u["entry"]),
            "exit": _sig(u["exit"]),
            "return_pct": round(u["return_pct"], 3),
            "status": u["status"],
        } for u in result.universe],
    }

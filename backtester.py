"""One-round, survivorship-aware Solana pool backtester.

Every fill is priced from the pool's own daily candles.  Entry is the close of
the last candle that finished at t0; exit is the close of the last candle that
finished at t0 + hold_days.  A pool that stops trading is kept and valued at
its last observed close, never deleted.

Position sizing never looks forward: the cap is 2% of the USD volume that the
pool actually traded in the entry candle.  There is no historical reserve
snapshot, so none is invented.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from cgdata import Candle, Pool, candle_ending_at


@dataclass(frozen=True)
class BacktestConfig:
    budget_usd: float = 100.0
    min_volume_usd: float = 100.0
    max_position_fraction: float = 0.02   # of entry-day traded volume
    fee_rate: float = 0.003               # taker fee per side
    hold_days: int = 4
    top_n: int = 5
    rank: str = "volume"                  # volume | momentum | reversal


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
    """Volume-based impact proxy: half the order's share of the entry day's
    traded volume, capped at 50% of the order.  No reserve history exists on
    this API, so the entry-day volume is the only causal liquidity number."""
    if order_usd <= 0 or liquidity_usd <= 0:
        return 0.0
    return order_usd * min(0.5, 0.5 * order_usd / liquidity_usd)


def _rank_key(cfg: BacktestConfig):
    if cfg.rank == "momentum":
        return lambda p: (p.momentum is None, -(p.momentum or 0.0), -p.volume_usd)
    if cfg.rank == "reversal":
        return lambda p: (p.momentum is None, p.momentum or 0.0, -p.volume_usd)
    return lambda p: -p.volume_usd


def _exit_for(candles: list[Candle], t1: int) -> tuple[Candle | None, float]:
    """(exit-day candle, mark price).  Only the candle covering the exit day
    counts as the exit candle; if it does not exist the pool stopped trading."""
    exit_c = next((c for c in candles if c.ts == t1 - 86400), None)
    if exit_c and exit_c.close > 0:
        return exit_c, exit_c.close
    last = candle_ending_at(candles, t1)
    if last and last.close > 0:
        return None, last.close
    return None, 0.0


def run(pools: list[Pool], market: list[Candle],
        candles_by_pool: dict[str, list[Candle]] | None = None,
        cfg: BacktestConfig = BacktestConfig()) -> Result:
    """Buy the ranked eligible pools at the t0 close, sell at the t1 close."""
    if cfg.hold_days < 1:
        raise ValueError("hold_days must be at least 1")
    if len(market) != cfg.hold_days + 1:
        raise ValueError("market must carry one close per day from entry to exit")
    t0, t1 = market[0].ts, market[-1].ts
    if t1 - t0 != cfg.hold_days * 86400:
        raise ValueError("market window must be exactly hold_days calendar days")
    if market[0].close <= 0:
        raise ValueError("market entry price must be positive")
    market_return = market[-1].close / market[0].close - 1

    candles_by_pool = candles_by_pool or {}
    eligible = [p for p in pools
                if p.volume_usd >= cfg.min_volume_usd and p.price_usd > 0
                and not p.stable_pair]
    selected = sorted(eligible, key=_rank_key(cfg))[:cfg.top_n]
    if not selected:
        raise ValueError("No pools matched your filters: lower the minimum volume, "
                         "or choose another cohort")

    cash = cfg.budget_usd
    positions: list[Position] = []
    per_pool = cfg.budget_usd / len(selected)
    for pool in selected:
        candles = candles_by_pool.get(pool.address, [])
        entry_c = candle_ending_at(candles, t0)
        if not entry_c or entry_c.close <= 0:
            continue
        entry_price = entry_c.close
        exit_c, mark = _exit_for(candles, t1)
        exit_price = mark if mark > 0 else entry_price
        no_trades_at_exit = exit_c is None or exit_c.volume <= 0
        dead = no_trades_at_exit and (pool.last_trade_ts is None or pool.last_trade_ts < t1)

        liquidity = pool.volume_usd
        cap = min(per_pool / (1 + cfg.fee_rate), liquidity * cfg.max_position_fraction)
        order = cap
        for _ in range(8):
            cost = order + slippage_usd(order, liquidity) + order * cfg.fee_rate
            if cost <= cash:
                break
            if cost <= 0:
                order = 0.0
                break
            order *= max(0.0, (cash - 1e-12) / cost)
        if order <= 1e-9:
            continue
        entry_slip = slippage_usd(order, liquidity)
        entry_fee = order * cfg.fee_rate
        entry_cost = order + entry_slip + entry_fee
        if entry_cost > cash + 1e-6:
            raise AssertionError("order cost exceeded available cash")
        cash -= entry_cost

        sell_order = order * (exit_price / entry_price)
        exit_slip = slippage_usd(sell_order, liquidity)
        exit_fee = sell_order * cfg.fee_rate
        proceeds = sell_order - exit_slip - exit_fee
        cash += proceeds
        if cash < -1e-6:
            raise AssertionError("cash went negative")

        positions.append(Position(
            pool=pool,
            entry_price=entry_price,
            exit_price=exit_price,
            amount_usd=order,
            entry_cost_usd=entry_cost,
            proceeds_usd=proceeds,
            pnl_usd=proceeds - entry_cost,
            pool_return=exit_price / entry_price - 1,
            slippage_usd=entry_slip + exit_slip,
            fee_usd=entry_fee + exit_fee,
            no_trades_at_exit=no_trades_at_exit,
            dead=dead,
        ))

    gross_pool = sum(p.amount_usd * p.pool_return for p in positions)
    sol_market = sum(p.amount_usd * market_return for p in positions)
    pool_price = sum(p.amount_usd * (p.pool_return - market_return) for p in positions)
    slippage = -sum(p.slippage_usd for p in positions)
    fees = -sum(p.fee_usd for p in positions)
    total = sum(p.pnl_usd for p in positions)
    if abs((gross_pool + slippage + fees) - total) > 1e-6:
        raise AssertionError("attribution does not reconcile")
    if abs((sol_market + pool_price) - gross_pool) > 1e-6:
        raise AssertionError("market and pool attribution do not reconcile")

    cash_after_entry = cfg.budget_usd - sum(p.entry_cost_usd for p in positions)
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
                mark = candle_ending_at(candles_by_pool.get(p.pool.address, []), ts)
                price = mark.close if mark and mark.close > 0 else p.entry_price
                equity += p.amount_usd * price / p.entry_price
        curve.append({"ts": ts, "equity_usd": equity})

    universe = []
    for pool in pools:
        candles = candles_by_pool.get(pool.address, [])
        entry_c = candle_ending_at(candles, t0)
        exit_c, mark = _exit_for(candles, t1)
        entry_price = entry_c.close if entry_c and entry_c.close > 0 else pool.price_usd
        exit_price = mark if mark > 0 else entry_price
        no_trades_at_exit = exit_c is None or exit_c.volume <= 0
        dead = no_trades_at_exit and (pool.last_trade_ts is None or pool.last_trade_ts < t1)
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
            "address": p.pool.address,
            "amount_usd": round(p.amount_usd, 2),
            "entry": _sig(p.entry_price),
            "exit": _sig(p.exit_price),
            "pnl_usd": round(p.pnl_usd, 3),
            "return_pct": round(p.pool_return * 100, 3),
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

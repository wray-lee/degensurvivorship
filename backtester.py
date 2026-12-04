"""Survivorship-bias-free Solana pool backtester.

The universe is the snapshot captured at t0. Pools with zero liquidity or
zero volume are kept at their last price; they are not quietly deleted.
Return attribution decomposes gross PnL into market, liquidity, slippage and fee.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from cgdata import Candle, Pool


@dataclass(frozen=True)
class BacktestConfig:
    budget_usd: float = 100.0
    min_liquidity_usd: float = 1000.0
    min_volume_24h_usd: float = 100.0
    max_position_fraction: float = 0.02   # of pool reserve: the liquidity budget
    fee_rate: float = 0.003               # Solana DEX taker fee, configurable
    hold_days: int = 1
    top_n: int = 5


@dataclass
class Position:
    pool: Pool
    entry_index: int
    entry_price: float
    reserve_usd: float
    amount_usd: float
    slippage_usd: float
    fee_usd: float
    exit_index: int | None = None
    exit_price: float | None = None
    exit_slippage_usd: float = 0.0
    exit_fee_usd: float = 0.0
    dead_at_exit: bool = False


@dataclass
class Result:
    budget_usd: float
    cash_usd: float
    equity_usd: float
    market_value_usd: float
    dead_pools_held: int
    pools_in_universe: int
    dead_pools_excluded: int
    positions: list[Position] = field(default_factory=list)
    attribution: dict[str, float] = field(default_factory=dict)


def slippage_usd(order_usd: float, reserve_usd: float, fee_rate: float = 0.0) -> float:
    """Constant-product approximation: x USD into 2*reserve liquidity.

    Exact close cost = order + order^2 / (reserve - order). Buy and sell cost
    both count. If order >= reserve the fill is partial or impossible, so the
    strategy sizing cap keeps it far from that boundary.
    """
    if order_usd <= 0 or reserve_usd <= 0:
        return 0.0
    if order_usd >= reserve_usd:
        raise ValueError("order must be smaller than pool reserve")
    return order_usd * order_usd / (reserve_usd - order_usd) + order_usd * fee_rate


def _candle_at(candles: list[Candle], ts: int, index: int) -> Candle | None:
    if not candles:
        return None
    if candles[0].ts <= ts <= candles[-1].ts:
        for c in candles:
            if c.ts >= ts:
                return c
        return candles[-1]
    return candles[min(index, len(candles) - 1)]


def run(pools: list[Pool], market: list[Candle],
        candles_by_pool: dict[str, list[Candle]] | None = None,
        cfg: BacktestConfig = BacktestConfig()) -> Result:
    """One round: buy the highest-volume eligible pools at t0, sell at t0+hold_days.

    Prices come from the pool's own OHLCV when present, otherwise the SOL market
    price is used as a documented proxy (base token in a SOL-quoted pool).
    Missing candles are forward-filled so dead pools do not vanish from PnL.
    """
    if not market:
        raise ValueError("market candles are required")
    candles_by_pool = candles_by_pool or {}
    t0 = market[0].ts
    t1 = market[min(cfg.hold_days, len(market) - 1)].ts
    p0 = market[0].close
    p1 = market[min(cfg.hold_days, len(market) - 1)].close
    market_return = p1 / p0 - 1 if p0 else 0.0

    eligible = [p for p in pools if p.reserve_usd >= cfg.min_liquidity_usd
                and p.volume_24h_usd >= cfg.min_volume_24h_usd and p.price_usd > 0]
    excluded = [p for p in pools if p not in eligible]
    selected = sorted(eligible, key=lambda p: -p.volume_24h_usd)[:cfg.top_n]
    per_pool = cfg.budget_usd / len(selected) if selected else 0.0
    positions: list[Position] = []
    cash = cfg.budget_usd

    for idx, pool in enumerate(selected):
        order = min(per_pool, pool.reserve_usd * cfg.max_position_fraction)
        if order <= 0:
            continue
        entry_slip = slippage_usd(order, pool.reserve_usd)
        entry_fee = order * cfg.fee_rate
        cash -= order + entry_slip + entry_fee
        c0 = _candle_at(candles_by_pool.get(pool.address, []), t0, 0)
        c1 = _candle_at(candles_by_pool.get(pool.address, []), t1, cfg.hold_days)
        entry_price = c0.close if c0 and c0.close > 0 else pool.price_usd
        exit_price = c1.close if c1 and c1.close > 0 else entry_price
        if not c1 or c1.volume <= 0:
            # Dead pool: keep it in the result. Haircut because the exit may
            # not clear at the last quote when no swaps are happening.
            exit_price *= 0.98
        exit_fee = exit_price * 0  # fee charged on USD proceeds below
        sell_order = order * (exit_price / entry_price)
        exit_slip = slippage_usd(sell_order, pool.reserve_usd)
        exit_fee = sell_order * cfg.fee_rate
        cash += sell_order - exit_slip - exit_fee
        positions.append(Position(
            pool=pool, entry_index=0, entry_price=entry_price,
            reserve_usd=pool.reserve_usd, amount_usd=order,
            slippage_usd=entry_slip + exit_slip,
            fee_usd=entry_fee + exit_fee,
            exit_index=cfg.hold_days, exit_price=exit_price,
            exit_slippage_usd=exit_slip, exit_fee_usd=exit_fee,
            dead_at_exit=bool(c1 and c1.volume <= 0),
        ))

    gross_market = sum(p.amount_usd * market_return for p in positions)
    realized_total = cash - cfg.budget_usd
    attributed_slippage = -sum(p.slippage_usd for p in positions)
    attributed_fee = -sum(p.fee_usd for p in positions)
    liquidity = realized_total - gross_market - attributed_slippage - attributed_fee
    return Result(
        budget_usd=cfg.budget_usd,
        cash_usd=cash,
        equity_usd=cash,
        market_value_usd=0.0,
        dead_pools_held=sum(p.dead_at_exit for p in positions),
        pools_in_universe=len(pools),
        dead_pools_excluded=sum(p.dead for p in excluded),
        positions=positions,
        attribution={
            "market_usd": gross_market,
            "liquidity_and_idiosyncratic_usd": liquidity,
            "slippage_usd": attributed_slippage,
            "fees_usd": attributed_fee,
            "total_usd": realized_total,
        },
    )


def report(result: Result) -> dict:
    return {
        "pools_in_universe": result.pools_in_universe,
        "dead_pools_held": result.dead_pools_held,
        "dead_pools_excluded": result.dead_pools_excluded,
        "final_equity_usd": round(result.equity_usd, 2),
        "return_pct": round((result.equity_usd / result.budget_usd - 1) * 100, 3),
        "attribution_usd": {k: round(v, 3) for k, v in result.attribution.items()},
        "positions": [
            {
                "pool": p.pool.name, "address": p.pool.address,
                "reserve_usd": round(p.reserve_usd, 2),
                "amount_usd": round(p.amount_usd, 2),
                "entry": round(p.entry_price, 8), "exit": round(p.exit_price or 0, 8),
                "dead_at_exit": p.dead_at_exit,
                "slippage_usd": round(p.slippage_usd, 3),
            }
            for p in result.positions
        ],
    }

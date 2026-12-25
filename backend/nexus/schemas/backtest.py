"""Zero-lookahead backtesting, optimization, Monte Carlo, and walk-forward schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from nexus.schemas.common import DataSourceType, NexusSchema, OrderSide, Timeframe, utc_now


class BacktestRequest(NexusSchema):
    strategy_id: str
    strategy_version: str = "1.0.0"
    symbol: str = "EURUSD"
    timeframe: Timeframe = Timeframe.M15
    start_time_utc: datetime | None = None
    end_time_utc: datetime | None = None
    initial_balance_usd: float = Field(default=15.0, gt=0.0)
    risk_per_trade_pct: float = Field(default=0.5, gt=0.0, le=100.0)
    spread_points: float = Field(default=10.0, ge=0.0)
    slippage_points: float = Field(default=2.0, ge=0.0)
    commission_per_lot_usd: float = Field(default=0.0, ge=0.0)
    dataset_source: DataSourceType = DataSourceType.SYNTHETIC_SEED_DATA
    dataset_path: str | None = None
    parameters: dict[str, Any] = Field(default_factory=dict)
    random_seed: int = 42


class BacktestTrade(NexusSchema):
    trade_id: str
    symbol: str
    side: OrderSide
    entry_time_utc: datetime
    exit_time_utc: datetime
    entry_price: float = Field(gt=0.0)
    exit_price: float = Field(gt=0.0)
    stop_loss: float = Field(gt=0.0)
    take_profit: float = Field(gt=0.0)
    volume: float = Field(gt=0.0)
    gross_pnl_usd: float
    costs_usd: float = Field(ge=0.0)
    net_pnl_usd: float
    r_multiple: float
    exit_reason: Literal["TP", "SL", "TIME", "END_OF_DATA", "MANUAL"]
    bars_held: int = Field(default=0, ge=0)
    metadata: dict[str, Any] = Field(default_factory=dict)


class BacktestMetrics(NexusSchema):
    total_trades: int = Field(default=0, ge=0)
    winning_trades: int = Field(default=0, ge=0)
    losing_trades: int = Field(default=0, ge=0)
    win_rate_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    net_profit_usd: float = 0.0
    net_return_pct: float = 0.0
    gross_profit_usd: float = 0.0
    gross_loss_usd: float = 0.0
    profit_factor: float | None = None
    expectancy_usd: float = 0.0
    expectancy_r: float = 0.0
    max_drawdown_usd: float = Field(default=0.0, ge=0.0)
    max_drawdown_pct: float = Field(default=0.0, ge=0.0)
    sharpe_ratio: float | None = None
    sortino_ratio: float | None = None
    calmar_ratio: float | None = None
    avg_win_usd: float = 0.0
    avg_loss_usd: float = 0.0
    avg_bars_held: float = 0.0
    total_costs_usd: float = 0.0
    ending_balance_usd: float = 15.0
    data_warning: str | None = None


class BacktestResult(NexusSchema):
    run_id: str
    strategy_id: str
    strategy_version: str
    symbol: str
    timeframe: Timeframe
    dataset_source: DataSourceType
    status: Literal["QUEUED", "RUNNING", "COMPLETED", "FAILED"]
    metrics: BacktestMetrics = Field(default_factory=BacktestMetrics)
    trades: list[BacktestTrade] = Field(default_factory=list)
    equity_curve: list[dict[str, float | str]] = Field(default_factory=list)
    parameters: dict[str, Any] = Field(default_factory=dict)
    zero_lookahead_verified: bool = True
    started_at: datetime = Field(default_factory=utc_now)
    completed_at: datetime | None = None
    error_message: str | None = None


class OptimizationRequest(NexusSchema):
    strategy_id: str
    symbol: str = "EURUSD"
    timeframe: Timeframe = Timeframe.M15
    param_grid: dict[str, list[int | float | str | bool]]
    objective: Literal["NET_PROFIT", "SHARPE", "PROFIT_FACTOR", "EXPECTANCY_R"] = "EXPECTANCY_R"
    max_combinations: int = Field(default=50, ge=1, le=500)
    initial_balance_usd: float = Field(default=15.0, gt=0.0)
    dataset_source: DataSourceType = DataSourceType.SYNTHETIC_SEED_DATA
    train_ratio: float = Field(default=0.7, gt=0.1, lt=0.95)


class MonteCarloResult(NexusSchema):
    run_id: str
    simulations: int = Field(ge=1)
    median_ending_balance: float
    p05_ending_balance: float
    p95_ending_balance: float
    median_max_drawdown_pct: float
    p95_max_drawdown_pct: float
    probability_of_loss_pct: float = Field(ge=0.0, le=100.0)
    probability_of_ruin_pct: float = Field(ge=0.0, le=100.0)
    distribution: list[dict[str, float]] = Field(default_factory=list)


class WalkForwardResult(NexusSchema):
    run_id: str
    strategy_id: str
    symbol: str
    timeframe: Timeframe
    windows: list[dict[str, Any]] = Field(default_factory=list)
    in_sample_avg_metric: float = 0.0
    out_of_sample_avg_metric: float = 0.0
    degradation_ratio: float | None = None
    passed_robustness: bool = False

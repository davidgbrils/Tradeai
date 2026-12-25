"""Trading, account, proposal, deterministic risk gate, execution, and journal schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from nexus.schemas.common import AccountMode, NexusSchema, OrderSide, Timeframe, utc_now


class AccountInfo(NexusSchema):
    account_id: str
    label: str
    broker: str = "LOCAL_SIM"
    server: str = ""
    login_masked: str = ""
    mode: AccountMode = AccountMode.BACKTEST
    currency: str = "USD"
    balance: float = Field(default=15.0, ge=0.0)
    equity: float = Field(default=15.0, ge=0.0)
    margin: float = Field(default=0.0, ge=0.0)
    free_margin: float = Field(default=15.0, ge=0.0)
    margin_level_pct: float | None = Field(default=None, ge=0.0)
    leverage: int = Field(default=100, ge=1)
    is_locked: bool = False
    is_active: bool = True
    is_cent_account: bool = False
    updated_at: datetime = Field(default_factory=utc_now)


class SignalEvidence(NexusSchema):
    source_agent: str
    timeframe: Timeframe | None = None
    signal_type: str
    summary: str
    confidence: float = Field(ge=0.0, le=1.0)
    data_ref: str | None = None
    metrics: dict[str, float | int | str | bool | None] = Field(default_factory=dict)


class TradeProposal(NexusSchema):
    """Canonical proposal emitted by FUSION and evaluated exclusively by AEGIS."""

    proposal_id: str
    strategy_id: str
    strategy_version: str
    symbol: str
    side: OrderSide
    entry_type: Literal["MARKET", "LIMIT", "STOP"] = "MARKET"
    proposed_entry: float = Field(gt=0.0)
    stop_loss: float = Field(gt=0.0)
    take_profit: float = Field(gt=0.0)
    planned_rr: float = Field(gt=0.0)
    estimated_costs: float = Field(default=0.0, ge=0.0)
    market_snapshot_id: str
    evidence: list[SignalEvidence] = Field(default_factory=list)
    invalidation_condition: str
    expiration_time: datetime
    risk_approval_status: Literal["PENDING", "APPROVED", "REJECTED", "EXPIRED"] = "PENDING"
    execution_mode: AccountMode = AccountMode.BACKTEST


class RiskProfile(NexusSchema):
    profile_id: str = "default"
    name: str = "Conservative Micro-Capital"
    risk_per_trade_pct: float = Field(default=0.5, gt=0.0, le=100.0)
    hard_limit_pct: float = Field(default=1.0, gt=0.0, le=100.0)
    daily_loss_halt_pct: float = Field(default=2.0, gt=0.0, le=100.0)
    weekly_loss_halt_pct: float = Field(default=5.0, gt=0.0, le=100.0)
    max_drawdown_halt_pct: float = Field(default=10.0, gt=0.0, le=100.0)
    max_simultaneous_positions: int = Field(default=1, ge=1)
    max_new_trades_per_day: int = Field(default=3, ge=1)
    max_spread_points: float = Field(default=30.0, ge=0.0)
    min_net_rr: float = Field(default=2.0, gt=0.0)
    max_slippage_points: float = Field(default=10.0, ge=0.0)
    news_blackout_enabled: bool = True
    require_stop_loss: bool = True
    require_take_profit: bool = True
    allowed_symbols: list[str] = Field(default_factory=lambda: ["EURUSD", "GBPUSD", "XAUUSD"])


class RiskCheckItem(NexusSchema):
    check_name: str
    passed: bool
    actual_value: str | float | int | bool | None = None
    threshold_value: str | float | int | bool | None = None
    reason: str


class RiskDecision(NexusSchema):
    decision_id: str
    proposal_id: str
    approved: bool
    account_mode: AccountMode
    approved_volume: float = Field(default=0.0, ge=0.0)
    estimated_risk_usd: float = Field(default=0.0, ge=0.0)
    estimated_risk_pct: float = Field(default=0.0, ge=0.0)
    net_rr: float | None = None
    effective_stop_loss: float | None = None
    effective_take_profit: float | None = None
    rejection_codes: list[str] = Field(default_factory=list)
    checks: list[RiskCheckItem] = Field(default_factory=list)
    decided_by: str = "AEGIS"
    decided_at: datetime = Field(default_factory=utc_now)


class OrderRequest(NexusSchema):
    order_request_id: str
    proposal_id: str
    risk_decision_id: str
    account_id: str
    account_mode: AccountMode
    symbol: str
    side: OrderSide
    order_type: Literal["MARKET", "LIMIT", "STOP"] = "MARKET"
    volume: float = Field(gt=0.0)
    price: float | None = Field(default=None, gt=0.0)
    stop_loss: float = Field(gt=0.0)
    take_profit: float = Field(gt=0.0)
    deviation_points: int = Field(default=10, ge=0)
    magic_number: int = 20261225
    comment: str = "NEXUS"
    idempotency_key: str


class OrderResult(NexusSchema):
    order_id: str
    order_request_id: str
    broker_ticket: str | None = None
    status: Literal["SUBMITTED", "FILLED", "PARTIAL", "REJECTED", "CANCELLED", "SIMULATED"]
    filled_price: float | None = Field(default=None, gt=0.0)
    filled_volume: float = Field(default=0.0, ge=0.0)
    slippage_points: float | None = None
    commission_usd: float = 0.0
    error_code: str | None = None
    error_message: str | None = None
    protection_verified: bool = False
    executed_at: datetime = Field(default_factory=utc_now)


class PositionInfo(NexusSchema):
    position_id: str
    account_id: str
    account_mode: AccountMode
    broker_ticket: str | None = None
    symbol: str
    side: OrderSide
    volume: float = Field(gt=0.0)
    entry_price: float = Field(gt=0.0)
    current_price: float = Field(gt=0.0)
    stop_loss: float | None = None
    take_profit: float | None = None
    unrealized_pnl: float = 0.0
    realized_pnl: float = 0.0
    swap: float = 0.0
    commission: float = 0.0
    protection_verified: bool = False
    status: Literal["OPEN", "CLOSING", "CLOSED"] = "OPEN"
    strategy_id: str | None = None
    opened_at: datetime = Field(default_factory=utc_now)
    closed_at: datetime | None = None


class DealInfo(NexusSchema):
    deal_id: str
    order_id: str
    position_id: str | None = None
    account_id: str
    account_mode: AccountMode
    broker_deal_ticket: str | None = None
    symbol: str
    side: OrderSide
    entry_type: Literal["IN", "OUT", "INOUT"] = "IN"
    volume: float = Field(gt=0.0)
    price: float = Field(gt=0.0)
    commission: float = 0.0
    swap: float = 0.0
    profit: float = 0.0
    executed_at: datetime = Field(default_factory=utc_now)


class JournalEntry(NexusSchema):
    entry_id: str
    position_id: str | None = None
    proposal_id: str | None = None
    strategy_id: str | None = None
    symbol: str
    account_mode: AccountMode
    side: OrderSide | None = None
    outcome: Literal["WIN", "LOSS", "BREAKEVEN", "REJECTED", "NO_TRADE", "OPEN"]
    pnl_usd: float = 0.0
    r_multiple: float | None = None
    summary: str
    lessons_learned: str = ""
    tags: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utc_now)

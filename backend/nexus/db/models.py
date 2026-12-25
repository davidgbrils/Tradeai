"""SQLAlchemy 2.0 Declarative models for all 33 NEXUS SQLite tables."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from nexus.schemas.common import utc_now


class Base(DeclarativeBase):
    """Shared declarative base for NEXUS relational schema."""


class AccountModel(Base):
    __tablename__ = "accounts"
    __table_args__ = (Index("ix_accounts_mode_active", "mode", "is_active"),)

    account_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    label: Mapped[str] = mapped_column(String(128), nullable=False)
    broker: Mapped[str] = mapped_column(String(128), default="LOCAL_SIM", nullable=False)
    server: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    login_masked: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    mode: Mapped[str] = mapped_column(String(32), default="BACKTEST", nullable=False)
    currency: Mapped[str] = mapped_column(String(16), default="USD", nullable=False)
    balance: Mapped[float] = mapped_column(Float, default=15.0, nullable=False)
    equity: Mapped[float] = mapped_column(Float, default=15.0, nullable=False)
    margin: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    free_margin: Mapped[float] = mapped_column(Float, default=15.0, nullable=False)
    margin_level_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    leverage: Mapped[int] = mapped_column(Integer, default=100, nullable=False)
    is_locked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_cent_account: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class SymbolModel(Base):
    __tablename__ = "symbols"
    __table_args__ = (Index("ix_symbols_asset_class", "asset_class"),)

    symbol: Mapped[str] = mapped_column(String(32), primary_key=True)
    description: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    asset_class: Mapped[str] = mapped_column(String(32), default="FOREX", nullable=False)
    base_currency: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    quote_currency: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    digits: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    point: Mapped[float] = mapped_column(Float, default=0.00001, nullable=False)
    pip_size: Mapped[float] = mapped_column(Float, default=0.0001, nullable=False)
    contract_size: Mapped[float] = mapped_column(Float, default=100000.0, nullable=False)
    tick_size: Mapped[float] = mapped_column(Float, default=0.00001, nullable=False)
    tick_value: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    volume_min: Mapped[float] = mapped_column(Float, default=0.01, nullable=False)
    volume_max: Mapped[float] = mapped_column(Float, default=100.0, nullable=False)
    volume_step: Mapped[float] = mapped_column(Float, default=0.01, nullable=False)
    stops_level_points: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    freeze_level_points: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    spread_typical_points: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    commission_per_lot_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    swap_long: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    swap_short: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    tradeable: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_cent_symbol: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class StrategyModel(Base):
    __tablename__ = "strategies"
    __table_args__ = (Index("ix_strategies_status", "status"),)

    strategy_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    category: Mapped[str] = mapped_column(String(64), default="QUANT", nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="EXPERIMENTAL", nullable=False)
    active_version: Mapped[str] = mapped_column(String(32), default="1.0.0", nullable=False)
    supported_symbols: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    supported_timeframes: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class StrategyVersionModel(Base):
    __tablename__ = "strategy_versions"
    __table_args__ = (
        UniqueConstraint("strategy_id", "version", name="uq_strategy_versions_strat_ver"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    strategy_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("strategies.strategy_id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    parameters: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    rules_summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    code_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    validation_metrics: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    is_baseline_validated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class WorkflowModel(Base):
    __tablename__ = "workflows"
    __table_args__ = (Index("ix_workflows_active", "is_active"),)

    workflow_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    active_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class WorkflowVersionModel(Base):
    __tablename__ = "workflow_versions"
    __table_args__ = (
        UniqueConstraint("workflow_id", "version", name="uq_workflow_versions_wf_ver"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workflow_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("workflows.workflow_id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    nodes_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    edges_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    validation_status: Mapped[str] = mapped_column(String(32), default="VALID", nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), default="system", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class AgentModel(Base):
    __tablename__ = "agents"
    __table_args__ = (
        Index("ix_agents_division_state", "division", "state"),
        Index("ix_agents_enabled", "enabled"),
    )

    agent_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    codename: Mapped[str] = mapped_column(String(64), nullable=False)
    role: Mapped[str] = mapped_column(String(128), nullable=False)
    division: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    runtime_kind: Mapped[str] = mapped_column(String(32), default="DETERMINISTIC", nullable=False)
    state: Mapped[str] = mapped_column(String(32), default="IDLE", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_critical: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    can_be_disabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    llm_role: Mapped[str | None] = mapped_column(String(64), nullable=True)
    model_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    tools_allowed: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    inputs_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    outputs_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    version: Mapped[str] = mapped_column(String(32), default="1.0.0", nullable=False)
    room_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    seat_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    avatar_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class AgentConfigurationModel(Base):
    __tablename__ = "agent_configurations"
    __table_args__ = (
        Index("ix_agent_configs_agent_active", "agent_id", "is_active"),
        UniqueConstraint("agent_id", "version", name="uq_agent_configs_agent_ver"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    agent_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("agents.agent_id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    llm_role: Mapped[str | None] = mapped_column(String(64), nullable=True)
    model_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    temperature: Mapped[float] = mapped_column(Float, default=0.1, nullable=False)
    max_tokens: Mapped[int] = mapped_column(Integer, default=1024, nullable=False)
    timeout_seconds: Mapped[float] = mapped_column(Float, default=60.0, nullable=False)
    system_prompt: Mapped[str] = mapped_column(Text, default="", nullable=False)
    parameters_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    reason: Mapped[str] = mapped_column(String(256), default="initial", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class AgentRunModel(Base):
    __tablename__ = "agent_runs"
    __table_args__ = (
        Index("ix_agent_runs_agent_started", "agent_id", "started_at"),
        Index("ix_agent_runs_task", "task_id"),
        Index("ix_agent_runs_workflow", "workflow_run_id"),
    )

    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    agent_id: Mapped[str] = mapped_column(String(64), nullable=False)
    task_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    workflow_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="STARTED", nullable=False)
    state_before: Mapped[str] = mapped_column(String(32), default="IDLE", nullable=False)
    state_after: Mapped[str] = mapped_column(String(32), default="COMPLETED", nullable=False)
    latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    model_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AgentMessageModel(Base):
    __tablename__ = "agent_messages"
    __table_args__ = (
        Index("ix_agent_messages_corr", "correlation_id"),
        Index("ix_agent_messages_sender_ts", "sender_agent_id", "timestamp_utc"),
    )

    message_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    workflow_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sender_agent_id: Mapped[str] = mapped_column(String(64), nullable=False)
    recipient_agent_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    channel: Mapped[str] = mapped_column(String(64), default="coordination", nullable=False)
    message_type: Mapped[str] = mapped_column(String(32), default="SUMMARY", nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    structured_payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    timestamp_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class TaskModel(Base):
    __tablename__ = "tasks"
    __table_args__ = (
        Index("ix_tasks_agent_status", "agent_id", "status"),
        Index("ix_tasks_workflow", "workflow_run_id"),
        Index("ix_tasks_created", "created_at"),
    )

    task_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    workflow_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    parent_task_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    agent_id: Mapped[str] = mapped_column(String(64), nullable=False)
    task_type: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="QUEUED", nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=50, nullable=False)
    input_payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    output_payload: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MarketSnapshotModel(Base):
    __tablename__ = "market_snapshots"
    __table_args__ = (
        Index("ix_market_snapshots_sym_tf_ts", "symbol", "timeframe", "timestamp_utc"),
    )

    snapshot_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(16), nullable=False)
    timestamp_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    bid: Mapped[float] = mapped_column(Float, nullable=False)
    ask: Mapped[float] = mapped_column(Float, nullable=False)
    mid: Mapped[float] = mapped_column(Float, nullable=False)
    spread_points: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    atr: Mapped[float | None] = mapped_column(Float, nullable=True)
    regime: Mapped[str] = mapped_column(String(64), default="UNKNOWN", nullable=False)
    volatility_state: Mapped[str] = mapped_column(String(32), default="NORMAL", nullable=False)
    source: Mapped[str] = mapped_column(String(32), default="SYNTHETIC_SEED_DATA", nullable=False)
    is_stale: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    features_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    overlays_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)


class SignalModel(Base):
    __tablename__ = "signals"
    __table_args__ = (
        Index("ix_signals_sym_tf_ts", "symbol", "timeframe", "created_at"),
        Index("ix_signals_strategy", "strategy_id"),
    )

    signal_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    strategy_id: Mapped[str] = mapped_column(String(64), nullable=False)
    agent_id: Mapped[str] = mapped_column(String(64), nullable=False)
    market_snapshot_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(16), nullable=False)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="CREATED", nullable=False)
    rationale: Mapped[str] = mapped_column(Text, default="", nullable=False)
    evidence_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class TradeProposalModel(Base):
    __tablename__ = "trade_proposals"
    __table_args__ = (
        Index("ix_trade_proposals_sym_status", "symbol", "risk_approval_status"),
        Index("ix_trade_proposals_mode_ts", "execution_mode", "created_at"),
    )

    proposal_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    strategy_id: Mapped[str] = mapped_column(String(64), nullable=False)
    strategy_version: Mapped[str] = mapped_column(String(32), nullable=False)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    entry_type: Mapped[str] = mapped_column(String(16), default="MARKET", nullable=False)
    proposed_entry: Mapped[float] = mapped_column(Float, nullable=False)
    stop_loss: Mapped[float] = mapped_column(Float, nullable=False)
    take_profit: Mapped[float] = mapped_column(Float, nullable=False)
    planned_rr: Mapped[float] = mapped_column(Float, nullable=False)
    estimated_costs: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    market_snapshot_id: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    invalidation_condition: Mapped[str] = mapped_column(Text, nullable=False)
    expiration_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    risk_approval_status: Mapped[str] = mapped_column(String(16), default="PENDING", nullable=False)
    execution_mode: Mapped[str] = mapped_column(String(16), default="BACKTEST", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class RiskDecisionModel(Base):
    __tablename__ = "risk_decisions"
    __table_args__ = (
        Index("ix_risk_decisions_proposal", "proposal_id"),
        Index("ix_risk_decisions_approved_ts", "approved", "decided_at"),
    )

    decision_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    proposal_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("trade_proposals.proposal_id", ondelete="CASCADE"), nullable=False
    )
    approved: Mapped[bool] = mapped_column(Boolean, nullable=False)
    account_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    approved_volume: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    estimated_risk_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    estimated_risk_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    net_rr: Mapped[float | None] = mapped_column(Float, nullable=True)
    effective_stop_loss: Mapped[float | None] = mapped_column(Float, nullable=True)
    effective_take_profit: Mapped[float | None] = mapped_column(Float, nullable=True)
    rejection_codes_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    checks_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    decided_by: Mapped[str] = mapped_column(String(64), default="AEGIS", nullable=False)
    decided_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class OrderModel(Base):
    __tablename__ = "orders"
    __table_args__ = (
        Index("ix_orders_account_status", "account_id", "status"),
        Index("ix_orders_symbol_ts", "symbol", "submitted_at"),
        UniqueConstraint("idempotency_key", name="uq_orders_idempotency_key"),
    )

    order_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    order_request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    proposal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    risk_decision_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    account_id: Mapped[str] = mapped_column(String(64), nullable=False)
    account_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    broker_ticket: Mapped[str | None] = mapped_column(String(64), nullable=True)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    order_type: Mapped[str] = mapped_column(String(16), default="MARKET", nullable=False)
    requested_volume: Mapped[float] = mapped_column(Float, nullable=False)
    filled_volume: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    requested_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    filled_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    stop_loss: Mapped[float | None] = mapped_column(Float, nullable=True)
    take_profit: Mapped[float | None] = mapped_column(Float, nullable=True)
    slippage_points: Mapped[float | None] = mapped_column(Float, nullable=True)
    commission_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="SUBMITTED", nullable=False)
    protection_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    magic_number: Mapped[int] = mapped_column(Integer, default=20261225, nullable=False)
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DealModel(Base):
    __tablename__ = "deals"
    __table_args__ = (
        Index("ix_deals_order", "order_id"),
        Index("ix_deals_account_ts", "account_id", "executed_at"),
    )

    deal_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    order_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("orders.order_id", ondelete="CASCADE"), nullable=False
    )
    position_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    account_id: Mapped[str] = mapped_column(String(64), nullable=False)
    account_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    broker_deal_ticket: Mapped[str | None] = mapped_column(String(64), nullable=True)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    entry_type: Mapped[str] = mapped_column(String(16), default="IN", nullable=False)
    volume: Mapped[float] = mapped_column(Float, nullable=False)
    price: Mapped[float] = mapped_column(Float, nullable=False)
    commission: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    swap: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    profit: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    executed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class PositionModel(Base):
    __tablename__ = "positions"
    __table_args__ = (
        Index("ix_positions_account_status", "account_id", "status"),
        Index("ix_positions_symbol_status", "symbol", "status"),
    )

    position_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str] = mapped_column(String(64), nullable=False)
    account_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    broker_ticket: Mapped[str | None] = mapped_column(String(64), nullable=True)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    volume: Mapped[float] = mapped_column(Float, nullable=False)
    entry_price: Mapped[float] = mapped_column(Float, nullable=False)
    current_price: Mapped[float] = mapped_column(Float, nullable=False)
    stop_loss: Mapped[float | None] = mapped_column(Float, nullable=True)
    take_profit: Mapped[float | None] = mapped_column(Float, nullable=True)
    unrealized_pnl: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    realized_pnl: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    swap: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    commission: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    protection_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="OPEN", nullable=False)
    strategy_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    opened_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class TradingJournalModel(Base):
    __tablename__ = "trading_journal"
    __table_args__ = (
        Index("ix_trading_journal_mode_ts", "account_mode", "created_at"),
        Index("ix_trading_journal_symbol", "symbol"),
    )

    entry_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    position_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    proposal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    strategy_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    account_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    side: Mapped[str | None] = mapped_column(String(8), nullable=True)
    outcome: Mapped[str] = mapped_column(String(16), default="OPEN", nullable=False)
    pnl_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    r_multiple: Mapped[float | None] = mapped_column(Float, nullable=True)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    lessons_learned: Mapped[str] = mapped_column(Text, default="", nullable=False)
    tags_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class EquitySnapshotModel(Base):
    __tablename__ = "equity_snapshots"
    __table_args__ = (Index("ix_equity_snapshots_acct_ts", "account_id", "timestamp_utc"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[str] = mapped_column(String(64), nullable=False)
    account_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    balance: Mapped[float] = mapped_column(Float, nullable=False)
    equity: Mapped[float] = mapped_column(Float, nullable=False)
    unrealized_pnl: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    drawdown_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    open_positions: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    timestamp_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class BacktestRunModel(Base):
    __tablename__ = "backtest_runs"
    __table_args__ = (
        Index("ix_backtest_runs_strat_ts", "strategy_id", "started_at"),
        Index("ix_backtest_runs_status", "status"),
    )

    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    strategy_id: Mapped[str] = mapped_column(String(64), nullable=False)
    strategy_version: Mapped[str] = mapped_column(String(32), default="1.0.0", nullable=False)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(16), nullable=False)
    dataset_source: Mapped[str] = mapped_column(
        String(32), default="SYNTHETIC_SEED_DATA", nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), default="QUEUED", nullable=False)
    parameters_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    metrics_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    equity_curve_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list, nullable=False
    )
    zero_lookahead_verified: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class BacktestTradeModel(Base):
    __tablename__ = "backtest_trades"
    __table_args__ = (Index("ix_backtest_trades_run", "run_id"),)

    trade_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("backtest_runs.run_id", ondelete="CASCADE"), nullable=False
    )
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    entry_time_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    exit_time_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    entry_price: Mapped[float] = mapped_column(Float, nullable=False)
    exit_price: Mapped[float] = mapped_column(Float, nullable=False)
    stop_loss: Mapped[float] = mapped_column(Float, nullable=False)
    take_profit: Mapped[float] = mapped_column(Float, nullable=False)
    volume: Mapped[float] = mapped_column(Float, nullable=False)
    gross_pnl_usd: Mapped[float] = mapped_column(Float, nullable=False)
    costs_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    net_pnl_usd: Mapped[float] = mapped_column(Float, nullable=False)
    r_multiple: Mapped[float] = mapped_column(Float, nullable=False)
    exit_reason: Mapped[str] = mapped_column(String(16), nullable=False)
    bars_held: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


class ModelVersionModel(Base):
    __tablename__ = "model_versions"
    __table_args__ = (
        Index("ix_model_versions_sym_status", "symbol", "status"),
        UniqueConstraint("model_name", "version", name="uq_model_versions_name_ver"),
    )

    model_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    model_name: Mapped[str] = mapped_column(String(128), nullable=False)
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    model_type: Mapped[str] = mapped_column(String(64), nullable=False)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="TRAINED", nullable=False)
    dataset_source: Mapped[str] = mapped_column(
        String(32), default="SYNTHETIC_SEED_DATA", nullable=False
    )
    artifact_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    feature_columns_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    train_metrics_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    validation_metrics_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False
    )
    hyperparameters_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    leakage_checked: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class EconomicEventModel(Base):
    __tablename__ = "economic_events"
    __table_args__ = (Index("ix_economic_events_ts_ccy", "timestamp_utc", "currency"),)

    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    timestamp_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    currency: Mapped[str] = mapped_column(String(16), nullable=False)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    impact: Mapped[str] = mapped_column(String(16), default="MEDIUM", nullable=False)
    forecast: Mapped[str | None] = mapped_column(String(64), nullable=True)
    previous: Mapped[str | None] = mapped_column(String(64), nullable=True)
    actual: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source: Mapped[str] = mapped_column(String(64), default="LOCAL_CALENDAR", nullable=False)
    blackout_minutes_before: Mapped[int] = mapped_column(Integer, default=15, nullable=False)
    blackout_minutes_after: Mapped[int] = mapped_column(Integer, default=15, nullable=False)


class LLMRequestModel(Base):
    __tablename__ = "llm_requests"
    __table_args__ = (
        Index("ix_llm_requests_created", "created_at"),
        Index("ix_llm_requests_model_status", "model_id", "status"),
        Index("ix_llm_requests_agent", "agent_id"),
    )

    request_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    agent_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    task_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    llm_role: Mapped[str] = mapped_column(String(32), default="default", nullable=False)
    model_id: Mapped[str] = mapped_column(String(128), nullable=False)
    base_url: Mapped[str] = mapped_column(String(256), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    estimated_cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    latency_ms: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class LLMUsageModel(Base):
    __tablename__ = "llm_usage"
    __table_args__ = (
        UniqueConstraint("usage_date", "model_id", "agent_id", name="uq_llm_usage_day_model_agent"),
        Index("ix_llm_usage_date", "usage_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    usage_date: Mapped[str] = mapped_column(String(16), nullable=False)
    model_id: Mapped[str] = mapped_column(String(128), nullable=False)
    agent_id: Mapped[str] = mapped_column(String(64), default="GLOBAL", nullable=False)
    request_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    estimated_cost_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class SystemEventModel(Base):
    __tablename__ = "system_events"
    __table_args__ = (
        Index("ix_system_events_seq", "sequence_number"),
        Index("ix_system_events_type_ts", "event_type", "timestamp_utc"),
        Index("ix_system_events_agent", "agent_id"),
        Index("ix_system_events_corr", "correlation_id"),
    )

    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    sequence_number: Mapped[int] = mapped_column(Integer, unique=True, nullable=False)
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    workflow_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    task_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    agent_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    parent_task_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    timestamp_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    account_mode: Mapped[str] = mapped_column(String(16), default="BACKTEST", nullable=False)
    symbol: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="OK", nullable=False)
    input_ref: Mapped[str | None] = mapped_column(String(256), nullable=True)
    output_ref: Mapped[str | None] = mapped_column(String(256), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    model_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    token_usage_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    schema_version: Mapped[str] = mapped_column(String(16), default="1.0", nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


class AuditLogModel(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_logs_ts", "created_at"),
        Index("ix_audit_logs_actor_action", "actor", "action"),
    )

    audit_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    actor: Mapped[str] = mapped_column(String(64), default="system", nullable=False)
    action: Mapped[str] = mapped_column(String(128), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    severity: Mapped[str] = mapped_column(String(16), default="INFO", nullable=False)
    outcome: Mapped[str] = mapped_column(String(32), default="OK", nullable=False)
    details_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class QAReportModel(Base):
    __tablename__ = "qa_reports"
    __table_args__ = (Index("ix_qa_reports_suite_ts", "suite_name", "created_at"),)

    report_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    suite_name: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="PASS", nullable=False)
    checks_total: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    checks_passed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    checks_failed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    findings_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class OfficeLayoutModel(Base):
    __tablename__ = "office_layouts"
    __table_args__ = (Index("ix_office_layouts_active", "is_active"),)

    layout_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    canvas_width: Mapped[int] = mapped_column(Integer, default=1920, nullable=False)
    canvas_height: Mapped[int] = mapped_column(Integer, default=1080, nullable=False)
    tile_size: Mapped[int] = mapped_column(Integer, default=32, nullable=False)
    theme: Mapped[str] = mapped_column(String(64), default="dark_executive", nullable=False)
    rooms_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    furniture_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    waypoints_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class CharacterConfigurationModel(Base):
    __tablename__ = "character_configurations"
    __table_args__ = (Index("ix_char_configs_room", "home_room_id"),)

    agent_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    codename: Mapped[str] = mapped_column(String(64), nullable=False)
    division: Mapped[str] = mapped_column(String(64), nullable=False)
    sprite_key: Mapped[str] = mapped_column(String(128), nullable=False)
    skin_tone: Mapped[str] = mapped_column(String(16), default="#d9b38c", nullable=False)
    outfit_color: Mapped[str] = mapped_column(String(16), default="#14b8a6", nullable=False)
    hair_color: Mapped[str] = mapped_column(String(16), default="#1f2937", nullable=False)
    accent_color: Mapped[str] = mapped_column(String(16), default="#3b82f6", nullable=False)
    idle_animation: Mapped[str] = mapped_column(String(64), default="idle_breathe", nullable=False)
    scale: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    home_room_id: Mapped[str] = mapped_column(String(64), nullable=False)
    home_seat_x: Mapped[float] = mapped_column(Float, nullable=False)
    home_seat_y: Mapped[float] = mapped_column(Float, nullable=False)
    facing: Mapped[str] = mapped_column(String(4), default="S", nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class AssetManifestModel(Base):
    __tablename__ = "asset_manifest"
    __table_args__ = (Index("ix_asset_manifest_category", "category"),)

    asset_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    file_path: Mapped[str] = mapped_column(String(512), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(64), default="image/png", nullable=False)
    width_px: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height_px: Mapped[int | None] = mapped_column(Integer, nullable=True)
    checksum_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class OfficeEventReplayModel(Base):
    __tablename__ = "office_event_replay"
    __table_args__ = (
        Index("ix_office_replay_seq", "sequence_number"),
        Index("ix_office_replay_agent_ts", "agent_id", "timestamp_utc"),
    )

    replay_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    event_id: Mapped[str] = mapped_column(String(64), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    agent_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    room_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    target_room_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    message: Mapped[str] = mapped_column(Text, default="", nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    timestamp_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

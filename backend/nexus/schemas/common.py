"""Common enums, base model, and utility types shared across NEXUS schemas."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import StrEnum

from pydantic import BaseModel, ConfigDict


def utc_now() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class NexusSchema(BaseModel):
    """Base Pydantic v2 model for NEXUS contracts."""

    model_config = ConfigDict(
        from_attributes=True,
        populate_by_name=True,
        extra="forbid",
    )


class AccountMode(StrEnum):
    BACKTEST = "BACKTEST"
    DEMO = "DEMO"
    CENT = "CENT"
    STANDARD = "STANDARD"


class Timeframe(StrEnum):
    M1 = "M1"
    M5 = "M5"
    M15 = "M15"
    M30 = "M30"
    H1 = "H1"
    H4 = "H4"
    D1 = "D1"
    W1 = "W1"


class OrderSide(StrEnum):
    BUY = "BUY"
    SELL = "SELL"


class SignalAction(StrEnum):
    BUY = "BUY"
    SELL = "SELL"
    HOLD = "HOLD"
    NO_TRADE = "NO_TRADE"


class StrategyStatus(StrEnum):
    BASELINE_VALIDATED = "BASELINE_VALIDATED"
    EXPERIMENTAL = "EXPERIMENTAL"
    DISABLED = "DISABLED"


class Division(StrEnum):
    COMMAND = "COMMAND"
    MARKET_INTELLIGENCE = "MARKET_INTELLIGENCE"
    STRATEGY_QUANT = "STRATEGY_QUANT"
    RISK_MANAGEMENT = "RISK_MANAGEMENT"
    EXECUTION_MONITORING = "EXECUTION_MONITORING"
    EVALUATION_QA = "EVALUATION_QA"


class AgentState(StrEnum):
    """All 19 canonical runtime states for NEXUS agents."""

    OFFLINE = "OFFLINE"
    IDLE = "IDLE"
    QUEUED = "QUEUED"
    ASSIGNED = "ASSIGNED"
    THINKING = "THINKING"
    FETCHING_DATA = "FETCHING_DATA"
    ANALYZING = "ANALYZING"
    WORKING = "WORKING"
    COMMUNICATING = "COMMUNICATING"
    WAITING = "WAITING"
    RISK_REVIEW = "RISK_REVIEW"
    EXECUTING = "EXECUTING"
    MONITORING = "MONITORING"
    BACKTESTING = "BACKTESTING"
    TRAINING = "TRAINING"
    COMPLETED = "COMPLETED"
    BLOCKED = "BLOCKED"
    ERROR = "ERROR"
    DEGRADED = "DEGRADED"


class DataSourceType(StrEnum):
    SYNTHETIC_SEED_DATA = "SYNTHETIC_SEED_DATA"
    BROKER_HISTORICAL = "BROKER_HISTORICAL"
    BROKER_LIVE = "BROKER_LIVE"
    CSV_IMPORT = "CSV_IMPORT"
    PARQUET_IMPORT = "PARQUET_IMPORT"

"""Market data, symbol specifications, sessions, economic calendar, and chart overlays."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from nexus.schemas.common import DataSourceType, NexusSchema, Timeframe, utc_now


class Candle(NexusSchema):
    symbol: str
    timeframe: Timeframe
    timestamp_utc: datetime
    open: float = Field(gt=0.0)
    high: float = Field(gt=0.0)
    low: float = Field(gt=0.0)
    close: float = Field(gt=0.0)
    volume: float = Field(default=0.0, ge=0.0)
    spread_points: float | None = Field(default=None, ge=0.0)
    source: DataSourceType = DataSourceType.SYNTHETIC_SEED_DATA


class Tick(NexusSchema):
    symbol: str
    timestamp_utc: datetime
    bid: float = Field(gt=0.0)
    ask: float = Field(gt=0.0)
    last: float | None = Field(default=None, gt=0.0)
    volume: float = Field(default=0.0, ge=0.0)
    source: DataSourceType = DataSourceType.BROKER_LIVE


class SymbolSpec(NexusSchema):
    symbol: str
    description: str = ""
    asset_class: str = "FOREX"
    base_currency: str = ""
    quote_currency: str = ""
    digits: int = Field(default=5, ge=0, le=10)
    point: float = Field(default=0.00001, gt=0.0)
    pip_size: float = Field(default=0.0001, gt=0.0)
    contract_size: float = Field(default=100000.0, gt=0.0)
    tick_size: float = Field(default=0.00001, gt=0.0)
    tick_value: float = Field(default=1.0, gt=0.0)
    volume_min: float = Field(default=0.01, gt=0.0)
    volume_max: float = Field(default=100.0, gt=0.0)
    volume_step: float = Field(default=0.01, gt=0.0)
    stops_level_points: int = Field(default=0, ge=0)
    freeze_level_points: int = Field(default=0, ge=0)
    spread_typical_points: float = Field(default=0.0, ge=0.0)
    commission_per_lot_usd: float = Field(default=0.0, ge=0.0)
    swap_long: float = 0.0
    swap_short: float = 0.0
    tradeable: bool = True
    is_cent_symbol: bool = False


class SessionInfo(NexusSchema):
    name: Literal["ASIA", "LONDON", "NEW_YORK", "LONDON_NY_OVERLAP", "OFF_HOURS"]
    is_active: bool
    open_utc: str
    close_utc: str
    minutes_to_next_change: int | None = Field(default=None, ge=0)
    liquidity_regime: Literal["LOW", "NORMAL", "HIGH"] = "NORMAL"


class ChartOverlay(NexusSchema):
    overlay_id: str
    symbol: str
    timeframe: Timeframe
    overlay_type: Literal[
        "ORDER_BLOCK",
        "FAIR_VALUE_GAP",
        "LIQUIDITY_SWEEP",
        "STRUCTURE_BOS",
        "STRUCTURE_CHOCH",
        "SUPPORT_RESISTANCE",
        "EMA",
        "TRADE_LEVEL",
        "ZONE",
    ]
    label: str
    start_time_utc: datetime
    end_time_utc: datetime | None = None
    price_high: float
    price_low: float | None = None
    direction: Literal["BULLISH", "BEARISH", "NEUTRAL"] = "NEUTRAL"
    color: str = "#14b8a6"
    metadata: dict[str, Any] = Field(default_factory=dict)


class EconomicEvent(NexusSchema):
    event_id: str
    timestamp_utc: datetime
    currency: str
    title: str
    impact: Literal["LOW", "MEDIUM", "HIGH"]
    forecast: str | None = None
    previous: str | None = None
    actual: str | None = None
    source: str = "LOCAL_CALENDAR"
    blackout_minutes_before: int = Field(default=15, ge=0)
    blackout_minutes_after: int = Field(default=15, ge=0)


class MarketSnapshot(NexusSchema):
    snapshot_id: str
    symbol: str
    timeframe: Timeframe
    timestamp_utc: datetime = Field(default_factory=utc_now)
    bid: float = Field(gt=0.0)
    ask: float = Field(gt=0.0)
    mid: float = Field(gt=0.0)
    spread_points: float = Field(ge=0.0)
    atr: float | None = Field(default=None, ge=0.0)
    regime: str = "UNKNOWN"
    volatility_state: Literal["LOW", "NORMAL", "HIGH", "EXTREME"] = "NORMAL"
    session: SessionInfo | None = None
    source: DataSourceType = DataSourceType.SYNTHETIC_SEED_DATA
    is_stale: bool = False
    features: dict[str, float | int | str | bool | None] = Field(default_factory=dict)
    overlays: list[ChartOverlay] = Field(default_factory=list)

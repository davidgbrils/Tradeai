"""Abstract broker adapter interface, capability metadata, and typed broker exceptions."""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import Field

from nexus.schemas.common import AccountMode, NexusSchema, OrderSide, Timeframe, utc_now
from nexus.schemas.market import Candle, SymbolSpec, Tick
from nexus.schemas.trading import AccountInfo, DealInfo, OrderRequest, OrderResult, PositionInfo


class BrokerError(Exception):
    """Base exception for all broker adapter failures."""

    def __init__(
        self,
        message: str,
        *,
        error_code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.error_code = error_code
        self.details = details or {}


class BrokerSafetyViolation(BrokerError):
    """Raised when an operation violates execution safety or ownership isolation rules."""


class AccountModeMismatchError(BrokerError):
    """Raised when the connected broker account trade mode does not match the active NEXUS mode."""


class MT5UnavailableError(BrokerError):
    """Raised when the Windows-only MetaTrader5 Python package or terminal is unavailable."""


class BrokerConnectionError(BrokerError):
    """Raised when the broker connection cannot be established or is lost."""


class OrderRejectedError(BrokerError):
    """Raised when a broker rejects an order request (when raising mode is enabled)."""


class AmbiguousExecutionError(BrokerError):
    """Raised when an order outcome is unknown and mandatory reconciliation is required."""

    def __init__(
        self,
        message: str,
        *,
        error_code: str | None = "AMBIGUOUS_EXECUTION",
        order_request_id: str | None = None,
        idempotency_key: str | None = None,
        broker_ticket: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        merged_details = dict(details or {})
        if order_request_id is not None:
            merged_details["order_request_id"] = order_request_id
        if idempotency_key is not None:
            merged_details["idempotency_key"] = idempotency_key
        if broker_ticket is not None:
            merged_details["broker_ticket"] = broker_ticket
        super().__init__(message, error_code=error_code, details=merged_details)
        self.order_request_id = order_request_id
        self.idempotency_key = idempotency_key
        self.broker_ticket = broker_ticket


class ModeLockedError(BrokerError):
    """Raised when attempting to access or switch into a locked live trading mode."""


class BrokerTradeMode(StrEnum):
    """Broker-reported account execution environment."""

    SIMULATED = "SIMULATED"
    DEMO = "DEMO"
    CONTEST = "CONTEST"
    REAL = "REAL"


@dataclass(frozen=True)
class BrokerCapabilities:
    """Static descriptor declaring what a broker adapter supports."""

    name: str
    is_simulated: bool
    supports_live_trading: bool = False
    supports_ticks: bool = True
    supports_pending_orders: bool = True
    supports_partial_fills: bool = False
    supports_hedging: bool = True
    supports_netting: bool = True
    supports_server_sl_tp: bool = True
    supports_margin_calc: bool = True
    supports_profit_calc: bool = True
    supports_order_check: bool = True
    supports_symbol_mapping: bool = True
    platform_requirement: str | None = None


@dataclass(frozen=True)
class ConnectionStatus:
    """Structured broker connectivity check result."""

    connected: bool
    message: str = ""
    latency_ms: float | None = None
    server: str = ""
    terminal_connected: bool = False
    trade_allowed: bool = False
    checked_at: datetime = field(default_factory=utc_now)

    def __bool__(self) -> bool:
        return self.connected


@dataclass(frozen=True)
class OrderCheckResult:
    """Pre-trade broker validation result (equivalent to MT5 order_check)."""

    valid: bool
    retcode: int = 0
    comment: str = ""
    margin: float = 0.0
    free_margin_after: float = 0.0
    margin_level_pct: float | None = None
    equity: float = 0.0
    errors: tuple[str, ...] = ()


class BrokerAccountInfo(AccountInfo):
    """AccountInfo extended with broker-reported trade mode and margin mode."""

    trade_mode: BrokerTradeMode = BrokerTradeMode.SIMULATED
    margin_mode: Literal["HEDGING", "NETTING"] = "HEDGING"
    stop_out_level_pct: float = Field(default=50.0, ge=0.0)
    company: str = ""

    def to_account_info(self) -> AccountInfo:
        """Convert to the strict canonical AccountInfo schema (without extra broker fields)."""
        return AccountInfo(
            account_id=self.account_id,
            label=self.label,
            broker=self.broker,
            server=self.server,
            login_masked=self.login_masked,
            mode=self.mode,
            currency=self.currency,
            balance=self.balance,
            equity=self.equity,
            margin=self.margin,
            free_margin=self.free_margin,
            margin_level_pct=self.margin_level_pct,
            leverage=self.leverage,
            is_locked=self.is_locked,
            is_active=self.is_active,
            is_cent_account=self.is_cent_account,
            updated_at=self.updated_at,
        )


class BrokerPositionInfo(PositionInfo):
    """PositionInfo extended with magic number and comment for ownership isolation."""

    magic_number: int = 0
    comment: str = ""

    def to_position_info(self) -> PositionInfo:
        """Convert to the strict canonical PositionInfo schema."""
        return PositionInfo(
            position_id=self.position_id,
            account_id=self.account_id,
            account_mode=self.account_mode,
            broker_ticket=self.broker_ticket,
            symbol=self.symbol,
            side=self.side,
            volume=self.volume,
            entry_price=self.entry_price,
            current_price=self.current_price,
            stop_loss=self.stop_loss,
            take_profit=self.take_profit,
            unrealized_pnl=self.unrealized_pnl,
            realized_pnl=self.realized_pnl,
            swap=self.swap,
            commission=self.commission,
            protection_verified=self.protection_verified,
            status=self.status,
            strategy_id=self.strategy_id,
            opened_at=self.opened_at,
            closed_at=self.closed_at,
        )


class BrokerDealInfo(DealInfo):
    """DealInfo extended with magic number and comment for reconciliation."""

    magic_number: int = 0
    comment: str = ""

    def to_deal_info(self) -> DealInfo:
        """Convert to the strict canonical DealInfo schema."""
        return DealInfo(
            deal_id=self.deal_id,
            order_id=self.order_id,
            position_id=self.position_id,
            account_id=self.account_id,
            account_mode=self.account_mode,
            broker_deal_ticket=self.broker_deal_ticket,
            symbol=self.symbol,
            side=self.side,
            entry_type=self.entry_type,
            volume=self.volume,
            price=self.price,
            commission=self.commission,
            swap=self.swap,
            profit=self.profit,
            executed_at=self.executed_at,
        )


class PendingOrderInfo(NexusSchema):
    """Working pending order (LIMIT or STOP) held at the broker."""

    order_id: str
    order_request_id: str = ""
    broker_ticket: str
    account_id: str
    account_mode: AccountMode
    symbol: str
    side: OrderSide
    order_type: Literal["LIMIT", "STOP"]
    volume: float = Field(gt=0.0)
    price: float = Field(gt=0.0)
    stop_loss: float | None = None
    take_profit: float | None = None
    magic_number: int = 0
    comment: str = ""
    status: Literal["PENDING", "FILLED", "CANCELLED", "EXPIRED", "REJECTED"] = "PENDING"
    created_at: datetime = Field(default_factory=utc_now)


class BrokerOrderResult(OrderResult):
    """OrderResult extended with numeric broker retcode and ambiguity diagnostics."""

    retcode: int = 0
    raw_comment: str = ""
    ambiguous_bar: bool = False

    def to_order_result(self) -> OrderResult:
        """Convert to the strict canonical OrderResult schema."""
        return OrderResult(
            order_id=self.order_id,
            order_request_id=self.order_request_id,
            broker_ticket=self.broker_ticket,
            status=self.status,
            filled_price=self.filled_price,
            filled_volume=self.filled_volume,
            slippage_points=self.slippage_points,
            commission_usd=self.commission_usd,
            error_code=self.error_code,
            error_message=self.error_message,
            protection_verified=self.protection_verified,
            executed_at=self.executed_at,
        )


class BrokerAdapter(ABC):
    """Unified broker contract covering all 19 Section 18 operations.

    Canonical methods are synchronous so both deterministic backtest loops and
    thread-serialized MT5 C-extension calls remain safe and straightforward.
    Async callers (FastAPI endpoints, LangGraph nodes) should use the ``a*``
    helpers which offload execution via ``asyncio.to_thread``.
    """

    @property
    @abstractmethod
    def capabilities(self) -> BrokerCapabilities:
        """Return static capability descriptor for this broker adapter."""

    @property
    def is_simulated(self) -> bool:
        """Return True only if this adapter is strictly simulated."""
        return self.capabilities.is_simulated

    # --- 19 Canonical Section 18 Operations (sync) ---

    @abstractmethod
    def initialize(self, **kwargs: Any) -> bool:
        """Connect and initialize the broker session."""

    @abstractmethod
    def check_connection(self) -> ConnectionStatus:
        """Verify live health of the broker connection."""

    @abstractmethod
    def get_account_info(self) -> BrokerAccountInfo:
        """Return current account balance, equity, margin, leverage, and trade mode."""

    @abstractmethod
    def list_symbols(self, group: str | None = None) -> list[str]:
        """List available canonical or broker symbols."""

    @abstractmethod
    def map_symbol(self, canonical_symbol: str) -> str:
        """Map a canonical NEXUS symbol (e.g. EURUSD) to the broker symbol name."""

    @abstractmethod
    def get_symbol_spec(self, symbol: str) -> SymbolSpec:
        """Return full contract and trading constraint specification for a symbol."""

    @abstractmethod
    def get_ohlcv(
        self,
        symbol: str,
        timeframe: Timeframe | str,
        start: datetime | None = None,
        end: datetime | None = None,
        count: int | None = None,
        closed_only: bool = True,
    ) -> list[Candle]:
        """Fetch historical OHLCV bars, optionally excluding forming candles."""

    @abstractmethod
    def get_ticks(
        self,
        symbol: str,
        start: datetime | None = None,
        end: datetime | None = None,
        count: int = 100,
    ) -> list[Tick]:
        """Fetch recent or ranged tick quotes for a symbol."""

    @abstractmethod
    def get_positions(
        self,
        symbol: str | None = None,
        own_magic_only: bool = False,
    ) -> list[BrokerPositionInfo]:
        """Return currently open positions, optionally filtered to own magic number."""

    @abstractmethod
    def get_orders(
        self,
        symbol: str | None = None,
        own_magic_only: bool = False,
    ) -> list[PendingOrderInfo]:
        """Return currently working pending orders, optionally filtered to own magic number."""

    @abstractmethod
    def get_deals(
        self,
        start: datetime | None = None,
        end: datetime | None = None,
        symbol: str | None = None,
        own_magic_only: bool = False,
    ) -> list[BrokerDealInfo]:
        """Return historical executed deals, optionally filtered to own magic number."""

    @abstractmethod
    def calc_margin(
        self,
        symbol: str,
        side: OrderSide,
        volume: float,
        price: float | None = None,
    ) -> float:
        """Calculate required initial margin in account currency."""

    @abstractmethod
    def calc_profit(
        self,
        symbol: str,
        side: OrderSide,
        volume: float,
        open_price: float,
        close_price: float,
    ) -> float:
        """Calculate gross profit/loss in account currency between open and close prices."""

    @abstractmethod
    def order_check(self, request: OrderRequest) -> OrderCheckResult:
        """Validate an order request against broker rules and available margin without sending."""

    @abstractmethod
    def order_send(self, request: OrderRequest) -> BrokerOrderResult:
        """Submit a market or pending order to the broker."""

    @abstractmethod
    def order_modify(
        self,
        ticket: str,
        stop_loss: float | None = None,
        take_profit: float | None = None,
        price: float | None = None,
    ) -> BrokerOrderResult:
        """Modify SL/TP of an open position or price/SL/TP of a pending order."""

    @abstractmethod
    def order_cancel(self, ticket: str) -> BrokerOrderResult:
        """Cancel an active pending order."""

    @abstractmethod
    def close_position(
        self,
        ticket: str,
        volume: float | None = None,
        deviation_points: int | None = None,
        comment: str = "NEXUS_CLOSE",
    ) -> BrokerOrderResult:
        """Close all or part of an open position."""

    @abstractmethod
    def recover_connection(
        self,
        max_attempts: int = 3,
        backoff_seconds: float = 1.0,
    ) -> bool:
        """Attempt bounded reconnection recovery after a disconnect."""

    # --- Async-safe wrappers for event-loop callers ---

    async def ainitialize(self, **kwargs: Any) -> bool:
        return await asyncio.to_thread(self.initialize, **kwargs)

    async def acheck_connection(self) -> ConnectionStatus:
        return await asyncio.to_thread(self.check_connection)

    async def aget_account_info(self) -> BrokerAccountInfo:
        return await asyncio.to_thread(self.get_account_info)

    async def alist_symbols(self, group: str | None = None) -> list[str]:
        return await asyncio.to_thread(self.list_symbols, group)

    async def aget_symbol_spec(self, symbol: str) -> SymbolSpec:
        return await asyncio.to_thread(self.get_symbol_spec, symbol)

    async def aget_ohlcv(
        self,
        symbol: str,
        timeframe: Timeframe | str,
        start: datetime | None = None,
        end: datetime | None = None,
        count: int | None = None,
        closed_only: bool = True,
    ) -> list[Candle]:
        return await asyncio.to_thread(
            self.get_ohlcv,
            symbol,
            timeframe,
            start,
            end,
            count,
            closed_only,
        )

    async def aget_ticks(
        self,
        symbol: str,
        start: datetime | None = None,
        end: datetime | None = None,
        count: int = 100,
    ) -> list[Tick]:
        return await asyncio.to_thread(self.get_ticks, symbol, start, end, count)

    async def aget_positions(
        self,
        symbol: str | None = None,
        own_magic_only: bool = False,
    ) -> list[BrokerPositionInfo]:
        return await asyncio.to_thread(self.get_positions, symbol, own_magic_only)

    async def aget_orders(
        self,
        symbol: str | None = None,
        own_magic_only: bool = False,
    ) -> list[PendingOrderInfo]:
        return await asyncio.to_thread(self.get_orders, symbol, own_magic_only)

    async def aget_deals(
        self,
        start: datetime | None = None,
        end: datetime | None = None,
        symbol: str | None = None,
        own_magic_only: bool = False,
    ) -> list[BrokerDealInfo]:
        return await asyncio.to_thread(self.get_deals, start, end, symbol, own_magic_only)

    async def acalc_margin(
        self,
        symbol: str,
        side: OrderSide,
        volume: float,
        price: float | None = None,
    ) -> float:
        return await asyncio.to_thread(self.calc_margin, symbol, side, volume, price)

    async def acalc_profit(
        self,
        symbol: str,
        side: OrderSide,
        volume: float,
        open_price: float,
        close_price: float,
    ) -> float:
        return await asyncio.to_thread(
            self.calc_profit,
            symbol,
            side,
            volume,
            open_price,
            close_price,
        )

    async def aorder_check(self, request: OrderRequest) -> OrderCheckResult:
        return await asyncio.to_thread(self.order_check, request)

    async def aorder_send(self, request: OrderRequest) -> BrokerOrderResult:
        return await asyncio.to_thread(self.order_send, request)

    async def aorder_modify(
        self,
        ticket: str,
        stop_loss: float | None = None,
        take_profit: float | None = None,
        price: float | None = None,
    ) -> BrokerOrderResult:
        return await asyncio.to_thread(self.order_modify, ticket, stop_loss, take_profit, price)

    async def aorder_cancel(self, ticket: str) -> BrokerOrderResult:
        return await asyncio.to_thread(self.order_cancel, ticket)

    async def aclose_position(
        self,
        ticket: str,
        volume: float | None = None,
        deviation_points: int | None = None,
        comment: str = "NEXUS_CLOSE",
    ) -> BrokerOrderResult:
        return await asyncio.to_thread(
            self.close_position,
            ticket,
            volume,
            deviation_points,
            comment,
        )

    async def arecover_connection(
        self,
        max_attempts: int = 3,
        backoff_seconds: float = 1.0,
    ) -> bool:
        return await asyncio.to_thread(self.recover_connection, max_attempts, backoff_seconds)

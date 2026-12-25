"""Position management, protection monitoring, break-even/trailing, and broker reconciliation.

Implements NEXUS agents:
- D02 RADAR: Active NEXUS-owned position tracking and floating PnL/R monitoring.
- D03 GUARD: Server-side SL/TP verification, break-even, trailing stop (no SL widening),
  time-based exit, and strategy exit hooks.
- D04 SYNC: Broker-to-internal reconciliation and restart state recovery.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal
from uuid import uuid4

from nexus.brokers.base import (
    BrokerAdapter,
    BrokerError,
    BrokerOrderResult,
    BrokerPositionInfo,
    PendingOrderInfo,
)
from nexus.core.event_bus import EventBus
from nexus.schemas.common import AccountMode, OrderSide, utc_now
from nexus.schemas.events import EventEnvelope, EventType
from nexus.schemas.market import SymbolSpec
from nexus.schemas.trading import PositionInfo

logger = logging.getLogger(__name__)


def _ensure_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


def _emit_event(
    event_bus: EventBus | None,
    sink: list[EventEnvelope] | None,
    event: EventEnvelope,
) -> EventEnvelope:
    """Record event locally and publish to EventBus if attached."""
    if sink is not None:
        sink.append(event)
    if event_bus is None:
        return event
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        try:
            return asyncio.run(event_bus.publish(event))
        except Exception as exc:  # pragma: no cover - defensive fallback
            logger.warning("Failed to publish event %s synchronously: %s", event.event_type, exc)
            return event
    else:
        loop.create_task(event_bus.publish(event))
        return event


def _get_attr_or_key(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


class PositionManagementError(Exception):
    """Raised on position ownership violations or forbidden SL widening attempts."""

    def __init__(
        self,
        message: str,
        *,
        error_code: str = "POSITION_MGMT_ERROR",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.error_code = error_code
        self.details = details or {}


@dataclass(frozen=True)
class BreakEvenRule:
    """Automatic break-even SL rule (strictly moves SL toward profit, never widens)."""

    enabled: bool = True
    trigger_rr: float = 1.0
    offset_points: float = 0.0


@dataclass(frozen=True)
class TrailingStopRule:
    """Trailing stop rule (strictly forbids widening SL away from current price)."""

    enabled: bool = False
    activation_rr: float = 1.5
    trail_distance_points: float | None = None
    trail_distance_price: float | None = None
    step_points: float = 1.0


@dataclass(frozen=True)
class TimeExitRule:
    """Time-based exit rule closing NEXUS-owned positions after max hold duration."""

    enabled: bool = False
    max_hold_minutes: float = 240.0


@dataclass
class TrackedPosition:
    """Runtime tracking state for a single NEXUS-owned broker position."""

    position_id: str
    broker_ticket: str
    account_id: str
    account_mode: AccountMode
    symbol: str
    side: OrderSide
    volume: float
    entry_price: float
    current_price: float
    initial_stop_loss: float | None
    stop_loss: float | None
    take_profit: float | None
    unrealized_pnl: float = 0.0
    realized_pnl: float = 0.0
    swap: float = 0.0
    commission: float = 0.0
    protection_verified: bool = False
    status: Literal["OPEN", "CLOSING", "CLOSED"] = "OPEN"
    magic_number: int = 20261225
    strategy_id: str | None = None
    strategy_version: str | None = None
    proposal_id: str | None = None
    client_order_id: str | None = None
    comment: str = ""
    opened_at: datetime = field(default_factory=utc_now)
    closed_at: datetime | None = None
    last_checked_at: datetime | None = None
    break_even_applied: bool = False
    trailing_stop_active: bool = False
    peak_favorable_price: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def current_r_multiple(self, price: float | None = None) -> float | None:
        """Compute current unrealized price move expressed in initial R units."""
        ref_sl = self.initial_stop_loss if self.initial_stop_loss is not None else self.stop_loss
        if ref_sl is None or ref_sl <= 0:
            return None
        risk_dist = abs(self.entry_price - ref_sl)
        if risk_dist <= 1e-12:
            return None
        mark = price if price is not None else self.current_price
        favorable_move = (mark - self.entry_price) if self.side == OrderSide.BUY else (self.entry_price - mark)
        return favorable_move / risk_dist

    def to_position_info(self) -> PositionInfo:
        """Convert to canonical PositionInfo schema."""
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


@dataclass(frozen=True)
class ManagementAction:
    """Action recorded by RADAR/GUARD during a position monitoring pass."""

    ticket: str
    symbol: str
    action: Literal[
        "NONE",
        "SL_UPDATED_BE",
        "SL_UPDATED_TRAILING",
        "PROTECTION_MISSING",
        "PROTECTION_REPAIRED",
        "PROTECTION_CLOSE_RECOVERY",
        "TIME_EXIT_CLOSED",
        "STRATEGY_EXIT_CLOSED",
        "CLOSED_EXTERNALLY",
        "ERROR",
    ]
    old_stop_loss: float | None = None
    new_stop_loss: float | None = None
    take_profit: float | None = None
    unrealized_pnl: float = 0.0
    details: str = ""
    timestamp_utc: datetime = field(default_factory=utc_now)


@dataclass(frozen=True)
class ReconciliationDrift:
    """Field-level divergence detected between internal tracking and broker state."""

    ticket: str
    symbol: str
    field: str
    internal_value: Any
    broker_value: Any


@dataclass(frozen=True)
class ReconciliationReport:
    """Full D04 SYNC reconciliation output comparing internal state to broker truth."""

    checked_at: datetime
    magic_number: int
    matched_tickets: list[str]
    missing_internal: list[BrokerPositionInfo]
    missing_broker: list[str]
    duplicate_positions: list[str]
    unprotected_positions: list[str]
    sl_tp_drift: list[ReconciliationDrift]
    pending_orders_matched: list[str]
    pending_orders_missing_internal: list[PendingOrderInfo]
    pending_orders_missing_broker: list[str]
    foreign_positions_ignored: int
    summary: str

    @property
    def is_clean(self) -> bool:
        return not (
            self.missing_internal
            or self.missing_broker
            or self.duplicate_positions
            or self.unprotected_positions
            or self.sl_tp_drift
            or self.pending_orders_missing_internal
            or self.pending_orders_missing_broker
        )


@dataclass(frozen=True)
class RecoveryReport:
    """Result of rebuilding runtime position tracking state from broker on restart."""

    recovered_at: datetime
    magic_number: int
    recovered_positions: list[TrackedPosition]
    unprotected_tickets: list[str]
    foreign_positions_ignored: int
    pending_orders_count: int
    notes: list[str]


StrategyExitHook = Callable[[TrackedPosition, BrokerPositionInfo, datetime], tuple[bool, str]]


def is_sl_non_widening(
    side: OrderSide,
    current_sl: float | None,
    proposed_sl: float,
    *,
    tolerance: float = 1e-12,
) -> bool:
    """Return True iff proposed_sl does NOT widen stop risk relative to current_sl.

    Adding an SL where none previously existed is always considered tightening (True).
    For BUY positions, moving SL higher (or equal) is non-widening.
    For SELL positions, moving SL lower (or equal) is non-widening.
    """
    if proposed_sl <= 0:
        return False
    if current_sl is None or current_sl <= 0:
        return True
    if side == OrderSide.BUY:
        return proposed_sl >= current_sl - tolerance
    return proposed_sl <= current_sl + tolerance


class PositionManagementEngine:
    """Manages active NEXUS-owned positions independently of entry gating."""

    def __init__(
        self,
        *,
        magic_number: int = 20261225,
        require_stop_loss: bool = True,
        require_take_profit: bool = True,
        break_even_rule: BreakEvenRule | None = None,
        trailing_stop_rule: TrailingStopRule | None = None,
        time_exit_rule: TimeExitRule | None = None,
        strategy_exit_hook: StrategyExitHook | None = None,
        event_bus: EventBus | None = None,
        clock: Callable[[], datetime] | None = None,
        drift_tolerance_points: float = 0.5,
    ) -> None:
        self._magic_number = int(magic_number)
        self._require_stop_loss = bool(require_stop_loss)
        self._require_take_profit = bool(require_take_profit)
        self._break_even_rule = break_even_rule or BreakEvenRule(enabled=False)
        self._trailing_stop_rule = trailing_stop_rule or TrailingStopRule(enabled=False)
        self._time_exit_rule = time_exit_rule or TimeExitRule(enabled=False)
        self._strategy_exit_hook = strategy_exit_hook
        self._event_bus = event_bus
        self._clock = clock or utc_now
        self._drift_tolerance_points = max(0.0, float(drift_tolerance_points))

        self._active_positions: dict[str, TrackedPosition] = {}
        self._closed_positions: dict[str, TrackedPosition] = {}
        self._emitted_events: list[EventEnvelope] = []
        self._last_actions: list[ManagementAction] = []

        # Control decoupling: pausing new entries MUST NEVER stop monitoring.
        self._entries_paused: bool = False
        self._entries_paused_reason: str = ""
        self._monitoring_active: bool = True

    @property
    def magic_number(self) -> int:
        return self._magic_number

    @property
    def entries_paused(self) -> bool:
        return self._entries_paused

    @property
    def entries_paused_reason(self) -> str:
        return self._entries_paused_reason

    @property
    def monitoring_active(self) -> bool:
        return self._monitoring_active

    @property
    def emitted_events(self) -> list[EventEnvelope]:
        return list(self._emitted_events)

    def set_entries_paused(self, paused: bool, reason: str = "") -> None:
        """Reflect entry-pause state while keeping active position monitoring ON."""
        self._entries_paused = bool(paused)
        self._entries_paused_reason = reason if paused else ""
        # Monitoring remains strictly enabled regardless of entry pause state.
        self._monitoring_active = True

    def register_position(
        self,
        position: BrokerPositionInfo | PositionInfo,
        *,
        magic_number: int | None = None,
        strategy_id: str | None = None,
        strategy_version: str | None = None,
        proposal_id: str | None = None,
        client_order_id: str | None = None,
        initial_stop_loss: float | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> TrackedPosition:
        """Register a NEXUS-owned position for active monitoring.

        Strictly rejects foreign-magic positions to enforce ownership isolation.
        """
        effective_magic = (
            int(magic_number)
            if magic_number is not None
            else int(getattr(position, "magic_number", -1))
        )
        ticket = str(position.broker_ticket or position.position_id)
        if effective_magic != self._magic_number:
            raise PositionManagementError(
                f"Refusing to track foreign-magic position {ticket} "
                f"(magic={effective_magic}, own={self._magic_number}).",
                error_code="FOREIGN_MAGIC_POSITION",
                details={"ticket": ticket, "magic_number": effective_magic, "own_magic": self._magic_number},
            )

        now = _ensure_utc(self._clock())
        tracked = TrackedPosition(
            position_id=position.position_id,
            broker_ticket=ticket,
            account_id=position.account_id,
            account_mode=position.account_mode,
            symbol=position.symbol,
            side=position.side,
            volume=float(position.volume),
            entry_price=float(position.entry_price),
            current_price=float(position.current_price),
            initial_stop_loss=(
                float(initial_stop_loss)
                if initial_stop_loss is not None
                else (float(position.stop_loss) if position.stop_loss is not None else None)
            ),
            stop_loss=float(position.stop_loss) if position.stop_loss is not None else None,
            take_profit=float(position.take_profit) if position.take_profit is not None else None,
            unrealized_pnl=float(position.unrealized_pnl),
            realized_pnl=float(position.realized_pnl),
            swap=float(position.swap),
            commission=float(position.commission),
            protection_verified=self.is_protection_valid(position),
            status="OPEN",
            magic_number=effective_magic,
            strategy_id=strategy_id or position.strategy_id,
            strategy_version=strategy_version,
            proposal_id=proposal_id,
            client_order_id=client_order_id,
            comment=str(getattr(position, "comment", "")),
            opened_at=_ensure_utc(position.opened_at),
            last_checked_at=now,
            peak_favorable_price=float(position.current_price),
            metadata=dict(metadata or {}),
        )
        self._active_positions[ticket] = tracked
        return tracked

    def get_position(self, ticket: str) -> TrackedPosition | None:
        return self._active_positions.get(ticket) or self._closed_positions.get(ticket)

    def list_active_positions(self) -> list[TrackedPosition]:
        return list(self._active_positions.values())

    def list_closed_positions(self) -> list[TrackedPosition]:
        return list(self._closed_positions.values())

    def mark_closed(
        self,
        ticket: str,
        *,
        exit_price: float | None = None,
        realized_pnl: float | None = None,
        reason: str = "",
        closed_at: datetime | None = None,
    ) -> TrackedPosition | None:
        """Transition a tracked position from active to closed."""
        tracked = self._active_positions.pop(ticket, None)
        if tracked is None:
            return None
        tracked.status = "CLOSED"
        tracked.closed_at = _ensure_utc(closed_at or self._clock())
        if exit_price is not None:
            tracked.current_price = float(exit_price)
        if realized_pnl is not None:
            tracked.realized_pnl = float(realized_pnl)
        tracked.unrealized_pnl = 0.0
        if reason:
            tracked.metadata["close_reason"] = reason
        self._closed_positions[ticket] = tracked
        return tracked

    def is_protection_valid(self, position: BrokerPositionInfo | PositionInfo | TrackedPosition) -> bool:
        """Return True iff required server-side SL and TP are present and positive."""
        sl = getattr(position, "stop_loss", None)
        tp = getattr(position, "take_profit", None)
        if self._require_stop_loss and (sl is None or float(sl) <= 0.0):
            return False
        if self._require_take_profit and (tp is None or float(tp) <= 0.0):
            return False
        return True

    def calculate_floating_pnl(
        self,
        broker: BrokerAdapter,
        position: TrackedPosition | BrokerPositionInfo,
        current_price: float | None = None,
    ) -> float:
        """Compute floating unrealized PnL in account currency using broker valuation."""
        mark = current_price
        if mark is None:
            ticks = broker.get_ticks(position.symbol, count=1)
            if ticks:
                mark = ticks[-1].bid if position.side == OrderSide.BUY else ticks[-1].ask
            else:
                mark = position.current_price
        return float(
            broker.calc_profit(
                position.symbol,
                position.side,
                position.volume,
                position.entry_price,
                float(mark),
            )
        )

    def _safe_mark_price(
        self,
        broker: BrokerAdapter,
        position: TrackedPosition | BrokerPositionInfo,
        explicit_price: float | None = None,
    ) -> float:
        if explicit_price is not None and explicit_price > 0:
            return float(explicit_price)
        try:
            ticks = broker.get_ticks(position.symbol, count=1)
            if ticks:
                return float(ticks[-1].bid if position.side == OrderSide.BUY else ticks[-1].ask)
        except BrokerError:
            pass
        return float(position.current_price)

    def _update_peak(self, tracked: TrackedPosition, mark_price: float) -> None:
        if tracked.peak_favorable_price is None:
            tracked.peak_favorable_price = mark_price
            return
        if tracked.side == OrderSide.BUY:
            tracked.peak_favorable_price = max(tracked.peak_favorable_price, mark_price)
        else:
            tracked.peak_favorable_price = min(tracked.peak_favorable_price, mark_price)

    def validate_and_modify_sl(
        self,
        broker: BrokerAdapter,
        ticket: str,
        new_stop_loss: float,
        *,
        take_profit: float | None = None,
        allow_widening: bool = False,
    ) -> BrokerOrderResult:
        """Modify a NEXUS-owned position's SL while strictly rejecting widening by default."""
        own_positions = [
            p for p in broker.get_positions(own_magic_only=False) if p.magic_number == self._magic_number
        ]
        broker_pos = next((p for p in own_positions if (p.broker_ticket or p.position_id) == ticket), None)
        if broker_pos is None:
            raise PositionManagementError(
                f"NEXUS-owned open position {ticket} not found on broker (foreign positions are forbidden).",
                error_code="OWN_POSITION_NOT_FOUND",
                details={"ticket": ticket},
            )

        if not allow_widening and not is_sl_non_widening(broker_pos.side, broker_pos.stop_loss, new_stop_loss):
            raise PositionManagementError(
                f"Refusing to widen SL for {broker_pos.side.value} {ticket}: "
                f"current={broker_pos.stop_loss}, proposed={new_stop_loss}.",
                error_code="SL_WIDENING_FORBIDDEN",
                details={
                    "ticket": ticket,
                    "side": broker_pos.side.value,
                    "current_sl": broker_pos.stop_loss,
                    "proposed_sl": new_stop_loss,
                },
            )

        target_tp = take_profit if take_profit is not None else broker_pos.take_profit
        result = broker.order_modify(ticket, stop_loss=new_stop_loss, take_profit=target_tp)
        if result.status in ("FILLED", "SUBMITTED"):
            refreshed = next(
                (
                    p
                    for p in broker.get_positions(symbol=broker_pos.symbol, own_magic_only=False)
                    if p.magic_number == self._magic_number and (p.broker_ticket or p.position_id) == ticket
                ),
                None,
            )
            if refreshed is not None and ticket in self._active_positions:
                tracked = self._active_positions[ticket]
                tracked.stop_loss = refreshed.stop_loss
                tracked.take_profit = refreshed.take_profit
                tracked.protection_verified = self.is_protection_valid(refreshed)
                tracked.last_checked_at = _ensure_utc(self._clock())
        return result

    def _is_within_stops_level(
        self,
        side: OrderSide,
        mark_price: float,
        candidate_sl: float,
        spec: SymbolSpec,
    ) -> bool:
        min_dist = spec.stops_level_points * spec.point
        tol = spec.point * 1e-3
        if side == OrderSide.BUY:
            return candidate_sl < mark_price and (mark_price - candidate_sl) + tol >= min_dist
        return candidate_sl > mark_price and (candidate_sl - mark_price) + tol >= min_dist

    def _is_strictly_better_sl(
        self,
        side: OrderSide,
        current_sl: float | None,
        candidate_sl: float,
        spec: SymbolSpec,
    ) -> bool:
        if current_sl is None or current_sl <= 0:
            return True
        eps = spec.point * 0.1
        if side == OrderSide.BUY:
            return candidate_sl > current_sl + eps
        return candidate_sl < current_sl - eps

    def apply_break_even(
        self,
        broker: BrokerAdapter,
        ticket: str,
        *,
        spec: SymbolSpec | None = None,
        current_price: float | None = None,
        rule: BreakEvenRule | None = None,
    ) -> ManagementAction:
        """Apply break-even SL move if triggered; strictly NEVER widens stop loss."""
        now = _ensure_utc(self._clock())
        cfg = rule if rule is not None else self._break_even_rule
        tracked = self._active_positions.get(ticket)
        if tracked is None:
            return ManagementAction(
                ticket=ticket,
                symbol="",
                action="NONE",
                details="Position not actively tracked.",
                timestamp_utc=now,
            )
        if not cfg.enabled:
            return ManagementAction(
                ticket=ticket,
                symbol=tracked.symbol,
                action="NONE",
                old_stop_loss=tracked.stop_loss,
                take_profit=tracked.take_profit,
                unrealized_pnl=tracked.unrealized_pnl,
                details="Break-even rule disabled.",
                timestamp_utc=now,
            )

        sym_spec = spec or broker.get_symbol_spec(tracked.symbol)
        mark = self._safe_mark_price(broker, tracked, current_price)
        tracked.current_price = mark
        tracked.unrealized_pnl = self.calculate_floating_pnl(broker, tracked, mark)
        self._update_peak(tracked, mark)

        r_now = tracked.current_r_multiple(mark)
        if r_now is None or r_now < cfg.trigger_rr:
            return ManagementAction(
                ticket=ticket,
                symbol=tracked.symbol,
                action="NONE",
                old_stop_loss=tracked.stop_loss,
                take_profit=tracked.take_profit,
                unrealized_pnl=tracked.unrealized_pnl,
                details=f"Break-even trigger not reached (current_r={r_now}, trigger={cfg.trigger_rr}).",
                timestamp_utc=now,
            )

        offset_price = max(0.0, cfg.offset_points) * sym_spec.point
        raw_be = (
            tracked.entry_price + offset_price
            if tracked.side == OrderSide.BUY
            else tracked.entry_price - offset_price
        )
        candidate_sl = round(raw_be, sym_spec.digits)

        # Hard invariant: break-even NEVER widens stop loss!
        if not is_sl_non_widening(tracked.side, tracked.stop_loss, candidate_sl):
            return ManagementAction(
                ticket=ticket,
                symbol=tracked.symbol,
                action="NONE",
                old_stop_loss=tracked.stop_loss,
                new_stop_loss=candidate_sl,
                take_profit=tracked.take_profit,
                unrealized_pnl=tracked.unrealized_pnl,
                details="Break-even skipped: candidate SL would widen existing stop.",
                timestamp_utc=now,
            )

        if not self._is_strictly_better_sl(tracked.side, tracked.stop_loss, candidate_sl, sym_spec):
            return ManagementAction(
                ticket=ticket,
                symbol=tracked.symbol,
                action="NONE",
                old_stop_loss=tracked.stop_loss,
                take_profit=tracked.take_profit,
                unrealized_pnl=tracked.unrealized_pnl,
                details="Break-even skipped: existing SL is already at or better than break-even.",
                timestamp_utc=now,
            )

        if not self._is_within_stops_level(tracked.side, mark, candidate_sl, sym_spec):
            return ManagementAction(
                ticket=ticket,
                symbol=tracked.symbol,
                action="NONE",
                old_stop_loss=tracked.stop_loss,
                new_stop_loss=candidate_sl,
                take_profit=tracked.take_profit,
                unrealized_pnl=tracked.unrealized_pnl,
                details="Break-even skipped: candidate SL violates broker stops_level.",
                timestamp_utc=now,
            )

        old_sl = tracked.stop_loss
        mod = self.validate_and_modify_sl(
            broker,
            ticket,
            candidate_sl,
            take_profit=tracked.take_profit,
            allow_widening=False,
        )
        if mod.status not in ("FILLED", "SUBMITTED"):
            return ManagementAction(
                ticket=ticket,
                symbol=tracked.symbol,
                action="ERROR",
                old_stop_loss=old_sl,
                new_stop_loss=candidate_sl,
                take_profit=tracked.take_profit,
                unrealized_pnl=tracked.unrealized_pnl,
                details=f"Break-even modify rejected: {mod.error_code} {mod.error_message}",
                timestamp_utc=now,
            )

        tracked.break_even_applied = True
        tracked.last_checked_at = now
        self._publish(
            EventType.POSITION_UPDATED,
            account_mode=tracked.account_mode,
            symbol=tracked.symbol,
            payload={
                "ticket": ticket,
                "reason": "BREAK_EVEN",
                "old_stop_loss": old_sl,
                "new_stop_loss": tracked.stop_loss,
                "take_profit": tracked.take_profit,
                "r_multiple": round(r_now, 4),
            },
        )
        return ManagementAction(
            ticket=ticket,
            symbol=tracked.symbol,
            action="SL_UPDATED_BE",
            old_stop_loss=old_sl,
            new_stop_loss=tracked.stop_loss,
            take_profit=tracked.take_profit,
            unrealized_pnl=tracked.unrealized_pnl,
            details=f"Moved SL to break-even at {tracked.stop_loss} (R={r_now:.2f}).",
            timestamp_utc=now,
        )

    def apply_trailing_stop(
        self,
        broker: BrokerAdapter,
        ticket: str,
        *,
        spec: SymbolSpec | None = None,
        current_price: float | None = None,
        rule: TrailingStopRule | None = None,
    ) -> ManagementAction:
        """Apply trailing stop if activated; strictly NEVER widens stop loss."""
        now = _ensure_utc(self._clock())
        cfg = rule if rule is not None else self._trailing_stop_rule
        tracked = self._active_positions.get(ticket)
        if tracked is None:
            return ManagementAction(
                ticket=ticket,
                symbol="",
                action="NONE",
                details="Position not actively tracked.",
                timestamp_utc=now,
            )
        if not cfg.enabled:
            return ManagementAction(
                ticket=ticket,
                symbol=tracked.symbol,
                action="NONE",
                old_stop_loss=tracked.stop_loss,
                take_profit=tracked.take_profit,
                unrealized_pnl=tracked.unrealized_pnl,
                details="Trailing stop rule disabled.",
                timestamp_utc=now,
            )

        sym_spec = spec or broker.get_symbol_spec(tracked.symbol)
        mark = self._safe_mark_price(broker, tracked, current_price)
        tracked.current_price = mark
        tracked.unrealized_pnl = self.calculate_floating_pnl(broker, tracked, mark)
        self._update_peak(tracked, mark)

        r_now = tracked.current_r_multiple(tracked.peak_favorable_price)
        if r_now is None or r_now < cfg.activation_rr:
            return ManagementAction(
                ticket=ticket,
                symbol=tracked.symbol,
                action="NONE",
                old_stop_loss=tracked.stop_loss,
                take_profit=tracked.take_profit,
                unrealized_pnl=tracked.unrealized_pnl,
                details=f"Trailing activation not reached (peak_r={r_now}, activation={cfg.activation_rr}).",
                timestamp_utc=now,
            )

        if cfg.trail_distance_price is not None and cfg.trail_distance_price > 0:
            trail_dist = float(cfg.trail_distance_price)
        elif cfg.trail_distance_points is not None and cfg.trail_distance_points > 0:
            trail_dist = float(cfg.trail_distance_points) * sym_spec.point
        elif tracked.initial_stop_loss is not None:
            trail_dist = abs(tracked.entry_price - tracked.initial_stop_loss)
        else:
            return ManagementAction(
                ticket=ticket,
                symbol=tracked.symbol,
                action="NONE",
                old_stop_loss=tracked.stop_loss,
                take_profit=tracked.take_profit,
                unrealized_pnl=tracked.unrealized_pnl,
                details="Trailing stop skipped: no trail distance configured.",
                timestamp_utc=now,
            )

        peak = tracked.peak_favorable_price if tracked.peak_favorable_price is not None else mark
        raw_trail = peak - trail_dist if tracked.side == OrderSide.BUY else peak + trail_dist
        candidate_sl = round(raw_trail, sym_spec.digits)

        # Hard invariant: trailing stop NEVER widens stop loss!
        if not is_sl_non_widening(tracked.side, tracked.stop_loss, candidate_sl):
            return ManagementAction(
                ticket=ticket,
                symbol=tracked.symbol,
                action="NONE",
                old_stop_loss=tracked.stop_loss,
                new_stop_loss=candidate_sl,
                take_profit=tracked.take_profit,
                unrealized_pnl=tracked.unrealized_pnl,
                details="Trailing stop skipped: candidate SL would widen existing stop.",
                timestamp_utc=now,
            )

        min_step = max(sym_spec.point, cfg.step_points * sym_spec.point)
        if tracked.stop_loss is not None and tracked.stop_loss > 0:
            improvement = (
                candidate_sl - tracked.stop_loss
                if tracked.side == OrderSide.BUY
                else tracked.stop_loss - candidate_sl
            )
            if improvement < min_step - sym_spec.point * 1e-3:
                return ManagementAction(
                    ticket=ticket,
                    symbol=tracked.symbol,
                    action="NONE",
                    old_stop_loss=tracked.stop_loss,
                    take_profit=tracked.take_profit,
                    unrealized_pnl=tracked.unrealized_pnl,
                    details=f"Trailing stop skipped: improvement below step_points ({cfg.step_points}).",
                    timestamp_utc=now,
                )

        if not self._is_within_stops_level(tracked.side, mark, candidate_sl, sym_spec):
            return ManagementAction(
                ticket=ticket,
                symbol=tracked.symbol,
                action="NONE",
                old_stop_loss=tracked.stop_loss,
                new_stop_loss=candidate_sl,
                take_profit=tracked.take_profit,
                unrealized_pnl=tracked.unrealized_pnl,
                details="Trailing stop skipped: candidate SL violates broker stops_level.",
                timestamp_utc=now,
            )

        old_sl = tracked.stop_loss
        mod = self.validate_and_modify_sl(
            broker,
            ticket,
            candidate_sl,
            take_profit=tracked.take_profit,
            allow_widening=False,
        )
        if mod.status not in ("FILLED", "SUBMITTED"):
            return ManagementAction(
                ticket=ticket,
                symbol=tracked.symbol,
                action="ERROR",
                old_stop_loss=old_sl,
                new_stop_loss=candidate_sl,
                take_profit=tracked.take_profit,
                unrealized_pnl=tracked.unrealized_pnl,
                details=f"Trailing stop modify rejected: {mod.error_code} {mod.error_message}",
                timestamp_utc=now,
            )

        tracked.trailing_stop_active = True
        tracked.last_checked_at = now
        self._publish(
            EventType.POSITION_UPDATED,
            account_mode=tracked.account_mode,
            symbol=tracked.symbol,
            payload={
                "ticket": ticket,
                "reason": "TRAILING_STOP",
                "old_stop_loss": old_sl,
                "new_stop_loss": tracked.stop_loss,
                "take_profit": tracked.take_profit,
                "peak_favorable_price": peak,
            },
        )
        return ManagementAction(
            ticket=ticket,
            symbol=tracked.symbol,
            action="SL_UPDATED_TRAILING",
            old_stop_loss=old_sl,
            new_stop_loss=tracked.stop_loss,
            take_profit=tracked.take_profit,
            unrealized_pnl=tracked.unrealized_pnl,
            details=f"Trailed SL to {tracked.stop_loss} from peak {peak}.",
            timestamp_utc=now,
        )

    def monitor_cycle(
        self,
        broker: BrokerAdapter,
        *,
        now_utc: datetime | None = None,
        break_even_rule: BreakEvenRule | None = None,
        trailing_stop_rule: TrailingStopRule | None = None,
        time_exit_rule: TimeExitRule | None = None,
        strategy_exit_hook: StrategyExitHook | None = None,
        attempt_repair_protection: bool = True,
        close_if_unprotected_unrepairable: bool = True,
    ) -> list[ManagementAction]:
        """Run one complete RADAR/GUARD monitoring pass over NEXUS-owned positions.

        Executes even when ``entries_paused`` is True. Foreign-magic / manual
        positions are strictly ignored and never mutated.
        """
        now = _ensure_utc(now_utc or self._clock())
        be_rule = break_even_rule if break_even_rule is not None else self._break_even_rule
        tr_rule = trailing_stop_rule if trailing_stop_rule is not None else self._trailing_stop_rule
        tm_rule = time_exit_rule if time_exit_rule is not None else self._time_exit_rule
        exit_hook = strategy_exit_hook if strategy_exit_hook is not None else self._strategy_exit_hook

        actions: list[ManagementAction] = []
        all_broker_positions = broker.get_positions(own_magic_only=False)
        own_map: dict[str, BrokerPositionInfo] = {
            str(p.broker_ticket or p.position_id): p
            for p in all_broker_positions
            if p.magic_number == self._magic_number
        }

        # 1. Detect own positions closed externally (SL/TP hit, broker stop-out, etc.).
        for ticket in list(self._active_positions.keys()):
            if ticket not in own_map:
                closed = self.mark_closed(ticket, reason="CLOSED_EXTERNALLY", closed_at=now)
                if closed is not None:
                    self._publish(
                        EventType.POSITION_CLOSED,
                        account_mode=closed.account_mode,
                        symbol=closed.symbol,
                        payload={"ticket": ticket, "reason": "CLOSED_EXTERNALLY"},
                    )
                    actions.append(
                        ManagementAction(
                            ticket=ticket,
                            symbol=closed.symbol,
                            action="CLOSED_EXTERNALLY",
                            old_stop_loss=closed.stop_loss,
                            take_profit=closed.take_profit,
                            details="Position no longer open on broker; marked closed.",
                            timestamp_utc=now,
                        )
                    )

        # 2. Monitor every open NEXUS-owned position.
        for ticket, broker_pos in own_map.items():
            tracked = self._active_positions.get(ticket)
            if tracked is None:
                # Adopt untracked own-magic position for visibility & protection checks.
                tracked = self.register_position(broker_pos)

            mark = self._safe_mark_price(broker, broker_pos)
            pnl = self.calculate_floating_pnl(broker, broker_pos, mark)
            tracked.current_price = mark
            tracked.unrealized_pnl = pnl
            tracked.swap = float(broker_pos.swap)
            tracked.commission = float(broker_pos.commission)
            tracked.volume = float(broker_pos.volume)
            tracked.stop_loss = float(broker_pos.stop_loss) if broker_pos.stop_loss is not None else None
            tracked.take_profit = float(broker_pos.take_profit) if broker_pos.take_profit is not None else None
            tracked.protection_verified = self.is_protection_valid(broker_pos)
            tracked.last_checked_at = now
            self._update_peak(tracked, mark)

            # 2a. Server-side protection check (D03 GUARD).
            if not tracked.protection_verified:
                self._publish(
                    EventType.PROTECTION_FAILED,
                    account_mode=tracked.account_mode,
                    symbol=tracked.symbol,
                    status="ERROR",
                    error_code="MISSING_SERVER_PROTECTION",
                    payload={
                        "ticket": ticket,
                        "stop_loss": tracked.stop_loss,
                        "take_profit": tracked.take_profit,
                    },
                )
                repaired = False
                if attempt_repair_protection and tracked.initial_stop_loss and tracked.take_profit:
                    try:
                        mod = broker.order_modify(
                            ticket,
                            stop_loss=tracked.stop_loss or tracked.initial_stop_loss,
                            take_profit=tracked.take_profit,
                        )
                        if mod.status in ("FILLED", "SUBMITTED"):
                            refreshed = next(
                                (
                                    p
                                    for p in broker.get_positions(symbol=tracked.symbol, own_magic_only=False)
                                    if p.magic_number == self._magic_number
                                    and str(p.broker_ticket or p.position_id) == ticket
                                ),
                                None,
                            )
                            if refreshed is not None and self.is_protection_valid(refreshed):
                                tracked.stop_loss = refreshed.stop_loss
                                tracked.take_profit = refreshed.take_profit
                                tracked.protection_verified = True
                                repaired = True
                    except BrokerError as exc:
                        logger.warning("Protection repair failed for %s: %s", ticket, exc)

                if repaired:
                    self._publish(
                        EventType.PROTECTION_VERIFIED,
                        account_mode=tracked.account_mode,
                        symbol=tracked.symbol,
                        payload={
                            "ticket": ticket,
                            "repaired": True,
                            "stop_loss": tracked.stop_loss,
                            "take_profit": tracked.take_profit,
                        },
                    )
                    actions.append(
                        ManagementAction(
                            ticket=ticket,
                            symbol=tracked.symbol,
                            action="PROTECTION_REPAIRED",
                            new_stop_loss=tracked.stop_loss,
                            take_profit=tracked.take_profit,
                            unrealized_pnl=pnl,
                            details="Missing server-side SL/TP repaired and verified.",
                            timestamp_utc=now,
                        )
                    )
                elif close_if_unprotected_unrepairable:
                    close_res = broker.close_position(ticket, comment="NEXUS_UNPROT_RECOVERY")
                    if close_res.status in ("FILLED", "PARTIAL"):
                        self.mark_closed(
                            ticket,
                            exit_price=close_res.filled_price,
                            reason="UNPROTECTED_RECOVERY_CLOSE",
                            closed_at=now,
                        )
                        self._publish(
                            EventType.POSITION_CLOSED,
                            account_mode=tracked.account_mode,
                            symbol=tracked.symbol,
                            status="ERROR",
                            error_code="UNPROTECTED_RECOVERY_CLOSE",
                            payload={"ticket": ticket, "close_price": close_res.filled_price},
                        )
                    actions.append(
                        ManagementAction(
                            ticket=ticket,
                            symbol=tracked.symbol,
                            action="PROTECTION_CLOSE_RECOVERY",
                            unrealized_pnl=pnl,
                            details=f"Unprotected position recovery close status={close_res.status}.",
                            timestamp_utc=now,
                        )
                    )
                    continue
                else:
                    actions.append(
                        ManagementAction(
                            ticket=ticket,
                            symbol=tracked.symbol,
                            action="PROTECTION_MISSING",
                            old_stop_loss=tracked.stop_loss,
                            take_profit=tracked.take_profit,
                            unrealized_pnl=pnl,
                            details="NEXUS position lacks required server-side SL/TP.",
                            timestamp_utc=now,
                        )
                    )

            # 2b. Time-based exit check.
            if tm_rule.enabled:
                held_minutes = (now - _ensure_utc(tracked.opened_at)).total_seconds() / 60.0
                if held_minutes >= tm_rule.max_hold_minutes:
                    close_res = broker.close_position(ticket, comment="NEXUS_TIME_EXIT")
                    if close_res.status == "FILLED":
                        self.mark_closed(
                            ticket,
                            exit_price=close_res.filled_price,
                            reason="TIME_EXIT",
                            closed_at=now,
                        )
                        self._publish(
                            EventType.POSITION_CLOSED,
                            account_mode=tracked.account_mode,
                            symbol=tracked.symbol,
                            payload={
                                "ticket": ticket,
                                "reason": "TIME_EXIT",
                                "held_minutes": round(held_minutes, 2),
                                "exit_price": close_res.filled_price,
                            },
                        )
                        actions.append(
                            ManagementAction(
                                ticket=ticket,
                                symbol=tracked.symbol,
                                action="TIME_EXIT_CLOSED",
                                unrealized_pnl=pnl,
                                details=f"Closed after {held_minutes:.1f}m (limit={tm_rule.max_hold_minutes:.1f}m).",
                                timestamp_utc=now,
                            )
                        )
                        continue

            # 2c. Strategy exit hook.
            if exit_hook is not None:
                should_exit, exit_reason = exit_hook(tracked, broker_pos, now)
                if should_exit:
                    close_res = broker.close_position(ticket, comment="NEXUS_STRAT_EXIT")
                    if close_res.status == "FILLED":
                        self.mark_closed(
                            ticket,
                            exit_price=close_res.filled_price,
                            reason=exit_reason or "STRATEGY_EXIT",
                            closed_at=now,
                        )
                        self._publish(
                            EventType.POSITION_CLOSED,
                            account_mode=tracked.account_mode,
                            symbol=tracked.symbol,
                            payload={
                                "ticket": ticket,
                                "reason": exit_reason or "STRATEGY_EXIT",
                                "exit_price": close_res.filled_price,
                            },
                        )
                        actions.append(
                            ManagementAction(
                                ticket=ticket,
                                symbol=tracked.symbol,
                                action="STRATEGY_EXIT_CLOSED",
                                unrealized_pnl=pnl,
                                details=exit_reason or "Closed by strategy exit hook.",
                                timestamp_utc=now,
                            )
                        )
                        continue

            # 2d. Break-even trigger.
            spec = broker.get_symbol_spec(tracked.symbol)
            did_action = False
            if be_rule.enabled:
                be_action = self.apply_break_even(
                    broker,
                    ticket,
                    spec=spec,
                    current_price=mark,
                    rule=be_rule,
                )
                if be_action.action != "NONE":
                    actions.append(be_action)
                    did_action = True

            # 2e. Trailing stop trigger.
            if tr_rule.enabled:
                tr_action = self.apply_trailing_stop(
                    broker,
                    ticket,
                    spec=spec,
                    current_price=mark,
                    rule=tr_rule,
                )
                if tr_action.action != "NONE":
                    actions.append(tr_action)
                    did_action = True

            if not did_action:
                actions.append(
                    ManagementAction(
                        ticket=ticket,
                        symbol=tracked.symbol,
                        action="NONE",
                        old_stop_loss=tracked.stop_loss,
                        take_profit=tracked.take_profit,
                        unrealized_pnl=pnl,
                        details="Monitored; no modification required.",
                        timestamp_utc=now,
                    )
                )

        self._last_actions = actions
        return actions

    def reconcile_with_broker(
        self,
        broker: BrokerAdapter,
        internal_orders: Sequence[Any] | None = None,
        internal_positions: Sequence[Any] | None = None,
    ) -> ReconciliationReport:
        """Reconcile internal orders/positions with broker truth (NEXUS magic only).

        Manual or foreign-magic positions/orders are strictly excluded from drift,
        missing, or protection alerts and counted in ``foreign_positions_ignored``.
        """
        now = _ensure_utc(self._clock())
        all_broker_positions = broker.get_positions(own_magic_only=False)
        own_broker_positions = [p for p in all_broker_positions if p.magic_number == self._magic_number]
        foreign_count = len(all_broker_positions) - len(own_broker_positions)

        all_broker_orders = broker.get_orders(own_magic_only=False)
        own_broker_orders = [o for o in all_broker_orders if o.magic_number == self._magic_number]

        # Build ticket maps and detect duplicate broker tickets or duplicate non-empty comments.
        duplicate_positions: list[str] = []
        broker_pos_map: dict[str, BrokerPositionInfo] = {}
        seen_comments: dict[str, str] = {}
        for pos in own_broker_positions:
            ticket = str(pos.broker_ticket or pos.position_id)
            if ticket in broker_pos_map:
                duplicate_positions.append(ticket)
            else:
                broker_pos_map[ticket] = pos
            clean_comment = (pos.comment or "").strip()
            if clean_comment.startswith("NX:"):
                if clean_comment in seen_comments:
                    duplicate_positions.append(ticket)
                else:
                    seen_comments[clean_comment] = ticket

        # Normalize internal open positions.
        source_internal = (
            list(internal_positions)
            if internal_positions is not None
            else list(self._active_positions.values())
        )
        internal_pos_map: dict[str, Any] = {}
        for ipos in source_internal:
            status = str(_get_attr_or_key(ipos, "status", "OPEN")).upper()
            if status == "CLOSED":
                continue
            imagic = _get_attr_or_key(ipos, "magic_number", self._magic_number)
            if imagic is not None and int(imagic) != self._magic_number:
                continue
            ticket = str(_get_attr_or_key(ipos, "broker_ticket") or _get_attr_or_key(ipos, "position_id") or "")
            if not ticket:
                continue
            if ticket in internal_pos_map:
                if ticket not in duplicate_positions:
                    duplicate_positions.append(ticket)
            else:
                internal_pos_map[ticket] = ipos

        matched_tickets: list[str] = []
        missing_internal: list[BrokerPositionInfo] = []
        missing_broker: list[str] = []
        unprotected_positions: list[str] = []
        sl_tp_drift: list[ReconciliationDrift] = []

        for ticket, bpos in broker_pos_map.items():
            if not self.is_protection_valid(bpos):
                unprotected_positions.append(ticket)
            if ticket not in internal_pos_map:
                missing_internal.append(bpos)
                continue
            matched_tickets.append(ticket)
            ipos = internal_pos_map[ticket]
            try:
                point = broker.get_symbol_spec(bpos.symbol).point
            except BrokerError:
                point = 1e-5
            tol = max(point * self._drift_tolerance_points, 1e-7)

            i_sl = _get_attr_or_key(ipos, "stop_loss", None)
            if (i_sl is None) != (bpos.stop_loss is None) or (
                i_sl is not None and bpos.stop_loss is not None and abs(float(i_sl) - float(bpos.stop_loss)) > tol
            ):
                sl_tp_drift.append(
                    ReconciliationDrift(
                        ticket=ticket,
                        symbol=bpos.symbol,
                        field="stop_loss",
                        internal_value=i_sl,
                        broker_value=bpos.stop_loss,
                    )
                )

            i_tp = _get_attr_or_key(ipos, "take_profit", None)
            if (i_tp is None) != (bpos.take_profit is None) or (
                i_tp is not None
                and bpos.take_profit is not None
                and abs(float(i_tp) - float(bpos.take_profit)) > tol
            ):
                sl_tp_drift.append(
                    ReconciliationDrift(
                        ticket=ticket,
                        symbol=bpos.symbol,
                        field="take_profit",
                        internal_value=i_tp,
                        broker_value=bpos.take_profit,
                    )
                )

            i_vol = _get_attr_or_key(ipos, "volume", None)
            if i_vol is not None and abs(float(i_vol) - float(bpos.volume)) > 1e-6:
                sl_tp_drift.append(
                    ReconciliationDrift(
                        ticket=ticket,
                        symbol=bpos.symbol,
                        field="volume",
                        internal_value=i_vol,
                        broker_value=bpos.volume,
                    )
                )

        for ticket in internal_pos_map:
            if ticket not in broker_pos_map:
                missing_broker.append(ticket)

        # Reconcile pending orders (NEXUS magic only).
        broker_order_map = {str(o.broker_ticket): o for o in own_broker_orders}
        internal_pending_map: dict[str, Any] = {}
        for iord in internal_orders or []:
            status = str(_get_attr_or_key(iord, "status", "")).upper()
            if status not in ("PENDING", "SUBMITTED"):
                continue
            imagic = _get_attr_or_key(iord, "magic_number", self._magic_number)
            if imagic is not None and int(imagic) != self._magic_number:
                continue
            ticket = str(_get_attr_or_key(iord, "broker_ticket") or "")
            if ticket:
                internal_pending_map[ticket] = iord

        pending_matched = [t for t in broker_order_map if t in internal_pending_map]
        pending_missing_internal = [o for t, o in broker_order_map.items() if t not in internal_pending_map]
        pending_missing_broker = [t for t in internal_pending_map if t not in broker_order_map]

        issues = (
            len(missing_internal)
            + len(missing_broker)
            + len(duplicate_positions)
            + len(unprotected_positions)
            + len(sl_tp_drift)
            + len(pending_missing_internal)
            + len(pending_missing_broker)
        )
        summary = (
            f"CLEAN: matched={len(matched_tickets)}, foreign_ignored={foreign_count}"
            if issues == 0
            else (
                f"DRIFT_DETECTED ({issues} issues): matched={len(matched_tickets)}, "
                f"missing_internal={len(missing_internal)}, missing_broker={len(missing_broker)}, "
                f"duplicates={len(duplicate_positions)}, unprotected={len(unprotected_positions)}, "
                f"sl_tp_drift={len(sl_tp_drift)}, foreign_ignored={foreign_count}"
            )
        )
        return ReconciliationReport(
            checked_at=now,
            magic_number=self._magic_number,
            matched_tickets=matched_tickets,
            missing_internal=missing_internal,
            missing_broker=missing_broker,
            duplicate_positions=duplicate_positions,
            unprotected_positions=unprotected_positions,
            sl_tp_drift=sl_tp_drift,
            pending_orders_matched=pending_matched,
            pending_orders_missing_internal=pending_missing_internal,
            pending_orders_missing_broker=pending_missing_broker,
            foreign_positions_ignored=foreign_count,
            summary=summary,
        )

    def recover_on_restart(self, broker: BrokerAdapter) -> RecoveryReport:
        """Rebuild runtime position tracking safely from broker state after restart."""
        now = _ensure_utc(self._clock())
        self._active_positions.clear()

        all_positions = broker.get_positions(own_magic_only=False)
        own_positions = [p for p in all_positions if p.magic_number == self._magic_number]
        foreign_count = len(all_positions) - len(own_positions)

        all_orders = broker.get_orders(own_magic_only=False)
        own_orders = [o for o in all_orders if o.magic_number == self._magic_number]

        recovered: list[TrackedPosition] = []
        unprotected: list[str] = []
        notes: list[str] = []

        for pos in own_positions:
            tracked = self.register_position(pos)
            recovered.append(tracked)
            if not tracked.protection_verified:
                unprotected.append(tracked.broker_ticket)
                notes.append(
                    f"Recovered position {tracked.broker_ticket} ({tracked.symbol}) is MISSING server-side SL/TP."
                )

        if foreign_count > 0:
            notes.append(f"Ignored {foreign_count} foreign-magic / manual broker position(s).")
        if own_orders:
            notes.append(f"Detected {len(own_orders)} working NEXUS-owned pending order(s).")

        acct_mode = recovered[0].account_mode if recovered else broker.get_account_info().mode
        if unprotected:
            self._publish(
                EventType.SYSTEM_DEGRADED,
                account_mode=acct_mode,
                status="DEGRADED",
                error_code="UNPROTECTED_POSITIONS_ON_RECOVERY",
                payload={"unprotected_tickets": unprotected, "recovered_count": len(recovered)},
            )
        else:
            self._publish(
                EventType.SYSTEM_RECOVERED,
                account_mode=acct_mode,
                status="OK",
                payload={
                    "recovered_count": len(recovered),
                    "foreign_positions_ignored": foreign_count,
                    "pending_orders_count": len(own_orders),
                },
            )

        return RecoveryReport(
            recovered_at=now,
            magic_number=self._magic_number,
            recovered_positions=recovered,
            unprotected_tickets=unprotected,
            foreign_positions_ignored=foreign_count,
            pending_orders_count=len(own_orders),
            notes=notes,
        )

    def _publish(
        self,
        event_type: EventType,
        *,
        account_mode: AccountMode = AccountMode.BACKTEST,
        symbol: str | None = None,
        status: str = "OK",
        error_code: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> EventEnvelope:
        envelope = EventEnvelope(
            event_id=str(uuid4()),
            agent_id="D02_RADAR" if event_type == EventType.POSITION_UPDATED else "D03_GUARD",
            event_type=event_type,
            timestamp_utc=_ensure_utc(self._clock()),
            account_mode=account_mode,
            symbol=symbol,
            status=status,
            error_code=error_code,
            payload=payload or {},
        )
        return _emit_event(self._event_bus, self._emitted_events, envelope)

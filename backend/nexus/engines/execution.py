"""Fail-closed execution engine (Agent D01 STRIKE).

Enforces deterministic RiskDecision approval, executes all 11 pre-flight safety
checks prior to ``broker.order_send``, handles ambiguous/timeout outcomes via
mandatory broker reconciliation (NEVER blind retry), repairs or safely closes
unprotected fills, enforces NEXUS magic-number ownership isolation, and exposes
separated Section 20 operational control states.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Any, Protocol, runtime_checkable
from uuid import uuid4

from nexus.brokers.base import (
    AmbiguousExecutionError,
    BrokerAdapter,
    BrokerError,
    BrokerOrderResult,
    BrokerPositionInfo,
    OrderCheckResult,
    PendingOrderInfo,
)
from nexus.brokers.mode_guard import CentBrokerConfig, ModeGuard, PromotionGateStatus
from nexus.core.event_bus import EventBus
from nexus.engines.journal import TradingJournalEngine
from nexus.engines.position_mgmt import PositionManagementEngine
from nexus.schemas.common import AccountMode, OrderSide, StrategyStatus, utc_now
from nexus.schemas.events import EventEnvelope, EventType
from nexus.schemas.market import SymbolSpec
from nexus.schemas.trading import OrderRequest, OrderResult, RiskDecision, TradeProposal

logger = logging.getLogger(__name__)

# MT5-compatible success/placed return codes (0 accepted for generic/mock adapters).
_SUCCESS_RETCODES = frozenset({0, 10008, 10009, 10010})
_LIVE_MODES = frozenset({AccountMode.DEMO, AccountMode.CENT, AccountMode.STANDARD})


def _ensure_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


def _is_volume_step_aligned(volume: float, spec: SymbolSpec) -> bool:
    try:
        d_vol = Decimal(str(volume))
        d_min = Decimal(str(spec.volume_min))
        d_max = Decimal(str(spec.volume_max))
        d_step = Decimal(str(spec.volume_step))
    except InvalidOperation:
        return False
    if d_vol < d_min or d_vol > d_max or d_step <= 0:
        return False
    remainder = (d_vol - d_min) % d_step
    return abs(remainder) <= Decimal("1e-9") or abs(remainder - d_step) <= Decimal("1e-9")


def _build_client_order_id(proposal_id: str, account_id: str) -> str:
    digest = hashlib.sha256(f"{proposal_id}:{account_id}".encode("utf-8")).hexdigest()[:16]
    return digest


def _build_broker_comment(client_order_id: str) -> str:
    # MT5 restricts order/position comments to 31 characters.
    return f"NX:{client_order_id}"[:31]


def _build_idempotency_key(proposal_id: str, account_id: str) -> str:
    return f"nexus:{proposal_id}:{account_id}"


def _emit_event(
    event_bus: EventBus | None,
    sink: list[EventEnvelope] | None,
    event: EventEnvelope,
) -> EventEnvelope:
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


@runtime_checkable
class RiskDecisionLike(Protocol):
    """Duck-typed protocol accepting canonical RiskDecision or compatible approval objects."""

    proposal_id: str
    approved: bool
    approved_volume: float


RiskTokenVerifier = Callable[[Any, TradeProposal], bool]


class ExecutionSafetyError(Exception):
    """Raised when an execution safety invariant or pre-flight gate fails."""

    def __init__(
        self,
        message: str,
        *,
        error_code: str = "EXECUTION_SAFETY_ERROR",
        failed_check: str | None = None,
        details: dict[str, Any] | None = None,
        preflight_checks: list[PreflightCheckItem] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.error_code = error_code
        self.failed_check = failed_check
        self.details = details or {}
        self.preflight_checks = list(preflight_checks or [])


class InvalidRiskApprovalError(ExecutionSafetyError):
    """Raised when RiskDecision is missing, unapproved, mismatched, or fails token verification."""


class DuplicateOrderError(ExecutionSafetyError):
    """Raised when a proposal or idempotency key is already in-flight, completed, or ambiguous."""


class ControlStateError(ExecutionSafetyError):
    """Raised when operational control flags block execution or lack required authorization."""


class ExecutionStatus(StrEnum):
    FILLED = "FILLED"
    PARTIAL = "PARTIAL"
    SUBMITTED = "SUBMITTED"
    REJECTED = "REJECTED"
    RECONCILED_FILLED = "RECONCILED_FILLED"
    RECONCILED_PENDING = "RECONCILED_PENDING"
    AMBIGUOUS_UNCONFIRMED = "AMBIGUOUS_UNCONFIRMED"
    CLOSED_UNPROTECTED_RECOVERY = "CLOSED_UNPROTECTED_RECOVERY"
    FAILED_PREFLIGHT = "FAILED_PREFLIGHT"


@dataclass(frozen=True)
class PreflightCheckItem:
    """Result of one of the 11 mandatory pre-flight checks before broker.order_send."""

    check_number: int
    check_name: str
    passed: bool
    reason: str
    actual_value: Any = None
    threshold_value: Any = None


@dataclass
class ExecutionControlState:
    """Separated Section 20 operational control flags."""

    entries_paused: bool = False
    entries_paused_reason: str = ""
    entries_paused_at: datetime | None = None
    service_stopped: bool = False
    service_stopped_reason: str = ""
    service_stopped_at: datetime | None = None
    stopped_strategies: dict[str, str] = field(default_factory=dict)
    emergency_stop_active: bool = False
    emergency_stop_reason: str = ""
    emergency_stop_at: datetime | None = None
    monitoring_active: bool = True

    def snapshot(self) -> dict[str, Any]:
        return {
            "entries_paused": self.entries_paused,
            "entries_paused_reason": self.entries_paused_reason,
            "entries_paused_at": self.entries_paused_at.isoformat() if self.entries_paused_at else None,
            "service_stopped": self.service_stopped,
            "service_stopped_reason": self.service_stopped_reason,
            "service_stopped_at": self.service_stopped_at.isoformat() if self.service_stopped_at else None,
            "stopped_strategies": dict(self.stopped_strategies),
            "emergency_stop_active": self.emergency_stop_active,
            "emergency_stop_reason": self.emergency_stop_reason,
            "emergency_stop_at": self.emergency_stop_at.isoformat() if self.emergency_stop_at else None,
            "monitoring_active": self.monitoring_active,
        }


@dataclass
class ExecutionReport:
    """Structured execution outcome including post-fill verification and risk telemetry."""

    status: ExecutionStatus
    proposal_id: str
    decision_id: str | None
    order_request_id: str | None
    client_order_id: str
    idempotency_key: str
    symbol: str
    side: OrderSide
    account_mode: AccountMode
    requested_volume: float = 0.0
    filled_volume: float = 0.0
    is_partial_fill: bool = False
    requested_price: float | None = None
    filled_price: float | None = None
    stop_loss: float | None = None
    take_profit: float | None = None
    broker_ticket: str | None = None
    order_result: OrderResult | None = None
    position: BrokerPositionInfo | None = None
    protection_verified: bool = False
    protection_repaired: bool = False
    recovery_closed: bool = False
    ambiguous_reconciled: bool = False
    actual_risk_usd: float | None = None
    actual_rr: float | None = None
    latency_ms: float = 0.0
    slippage_points: float | None = None
    commission_usd: float = 0.0
    preflight_checks: list[PreflightCheckItem] = field(default_factory=list)
    error_code: str | None = None
    error_message: str | None = None
    events_emitted: list[str] = field(default_factory=list)
    executed_at: datetime = field(default_factory=utc_now)


@dataclass(frozen=True)
class EmergencyCloseItem:
    ticket: str
    symbol: str
    volume: float
    closed: bool
    close_price: float | None = None
    error_code: str | None = None
    error_message: str | None = None


@dataclass(frozen=True)
class EmergencyCloseReport:
    authorized_by: str
    reason: str
    executed_at: datetime
    attempted_count: int
    closed_count: int
    failed_count: int
    foreign_positions_untouched: int
    cancelled_pending_count: int
    results: list[EmergencyCloseItem]
    all_closed: bool


@dataclass(frozen=True)
class _ExtractedDecision:
    decision_id: str | None
    proposal_id: str | None
    approved: Any
    approved_volume: float | None
    account_mode: AccountMode | None
    stop_loss: float | None
    take_profit: float | None
    symbol: str | None
    side: str | None
    approval_token: str | None
    estimated_risk_usd: float | None
    estimated_risk_pct: float | None
    net_rr: float | None


def _extract_decision(decision: Any) -> _ExtractedDecision:
    sl = getattr(decision, "effective_stop_loss", None)
    if sl is None:
        sl = getattr(decision, "stop_loss", None)
    tp = getattr(decision, "effective_take_profit", None)
    if tp is None:
        tp = getattr(decision, "take_profit", None)
    token = getattr(decision, "approval_token", None) or getattr(decision, "approval_signature", None)
    raw_mode = getattr(decision, "account_mode", None)
    mode = raw_mode if isinstance(raw_mode, AccountMode) else None
    raw_side = getattr(decision, "side", None)
    side_val = (
        (raw_side.value.upper() if hasattr(raw_side, "value") else str(raw_side).strip().upper())
        if raw_side is not None
        else None
    )
    raw_vol = getattr(decision, "approved_volume", None)
    vol = float(raw_vol) if raw_vol is not None else None
    return _ExtractedDecision(
        decision_id=getattr(decision, "decision_id", None),
        proposal_id=getattr(decision, "proposal_id", None),
        approved=getattr(decision, "approved", None),
        approved_volume=vol,
        account_mode=mode,
        stop_loss=float(sl) if sl is not None else None,
        take_profit=float(tp) if tp is not None else None,
        symbol=getattr(decision, "symbol", None),
        side=side_val,
        approval_token=str(token) if token is not None else None,
        estimated_risk_usd=getattr(decision, "estimated_risk_usd", None),
        estimated_risk_pct=getattr(decision, "estimated_risk_pct", None),
        net_rr=getattr(decision, "net_rr", None),
    )


class ExecutionEngine:
    """Fail-closed execution gateway executing only risk-approved proposals."""

    def __init__(
        self,
        *,
        mode_guard: ModeGuard | None = None,
        position_mgmt: PositionManagementEngine | None = None,
        journal_engine: TradingJournalEngine | None = None,
        event_bus: EventBus | None = None,
        magic_number: int = 20261225,
        expected_account_id: str | None = None,
        require_account_identity_pin: bool = False,
        max_market_data_age_seconds: float = 300.0,
        token_verifier: RiskTokenVerifier | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._mode_guard = mode_guard or ModeGuard(initial_mode=AccountMode.BACKTEST)
        self._magic_number = int(magic_number)
        self._position_mgmt = position_mgmt or PositionManagementEngine(
            magic_number=self._magic_number,
            event_bus=event_bus,
            clock=clock,
        )
        self._journal = journal_engine
        self._event_bus = event_bus
        self._expected_account_id = str(expected_account_id) if expected_account_id is not None else None
        self._require_account_identity_pin = bool(require_account_identity_pin)
        self._max_market_data_age_seconds = float(max_market_data_age_seconds)
        self._token_verifier = token_verifier
        self._clock = clock or utc_now

        self._control = ExecutionControlState()
        self._in_flight_keys: set[str] = set()
        self._completed_keys: set[str] = set()
        self._ambiguous_keys: set[str] = set()
        self._completed_proposal_ids: set[str] = set()
        self._ambiguous_proposal_ids: set[str] = set()
        self._executed_reports: dict[str, ExecutionReport] = {}
        self._emitted_events: list[EventEnvelope] = []

    @property
    def magic_number(self) -> int:
        return self._magic_number

    @property
    def control_state(self) -> ExecutionControlState:
        return self._control

    @property
    def position_mgmt(self) -> PositionManagementEngine:
        return self._position_mgmt

    @property
    def emitted_events(self) -> list[EventEnvelope]:
        return list(self._emitted_events)

    @property
    def ambiguous_proposal_ids(self) -> set[str]:
        with self._lock:
            return set(self._ambiguous_proposal_ids)

    # --- Section 20 Separate Control States ---

    def pause_new_entries(self, reason: str = "manual pause") -> ExecutionControlState:
        """Pause new trade entries while keeping RADAR/GUARD position monitoring active."""
        with self._lock:
            self._control.entries_paused = True
            self._control.entries_paused_reason = reason
            self._control.entries_paused_at = _ensure_utc(self._clock())
            self._control.monitoring_active = True
            self._position_mgmt.set_entries_paused(True, reason)
        self._publish(
            EventType.SYSTEM_DEGRADED,
            account_mode=self._mode_guard.current_mode,
            status="PAUSED",
            error_code="ENTRIES_PAUSED",
            payload={"reason": reason, "monitoring_active": True},
        )
        return self._control

    def resume_new_entries(self, *, authorized_by: str = "operator") -> ExecutionControlState:
        """Resume new trade entries (does NOT clear emergency_stop or service_stopped)."""
        if not authorized_by or not authorized_by.strip():
            raise ControlStateError(
                "resume_new_entries requires a non-empty authorized_by actor.",
                error_code="AUTHORIZATION_REQUIRED",
            )
        with self._lock:
            self._control.entries_paused = False
            self._control.entries_paused_reason = ""
            self._control.entries_paused_at = None
            self._position_mgmt.set_entries_paused(False)
        self._publish(
            EventType.SYSTEM_RECOVERED,
            account_mode=self._mode_guard.current_mode,
            status="OK",
            payload={"authorized_by": authorized_by, "action": "resume_new_entries"},
        )
        return self._control

    def stop_strategy(self, strategy_id: str, reason: str = "manual strategy stop") -> ExecutionControlState:
        """Block new entries for a single strategy without affecting others or open monitoring."""
        clean_id = strategy_id.strip()
        if not clean_id:
            raise ControlStateError("strategy_id cannot be empty.", error_code="INVALID_STRATEGY_ID")
        with self._lock:
            self._control.stopped_strategies[clean_id] = reason
        return self._control

    def resume_strategy(self, strategy_id: str) -> ExecutionControlState:
        with self._lock:
            self._control.stopped_strategies.pop(strategy_id.strip(), None)
        return self._control

    def stop_service(self, reason: str = "service shutdown") -> ExecutionControlState:
        """Stop execution service entry processing without blindly closing open positions."""
        with self._lock:
            now = _ensure_utc(self._clock())
            self._control.service_stopped = True
            self._control.service_stopped_reason = reason
            self._control.service_stopped_at = now
            self._control.entries_paused = True
            self._control.entries_paused_reason = f"service_stopped: {reason}"
            self._control.entries_paused_at = now
            self._position_mgmt.set_entries_paused(True, reason)
        self._publish(
            EventType.SYSTEM_DEGRADED,
            account_mode=self._mode_guard.current_mode,
            status="STOPPED",
            error_code="SERVICE_STOPPED",
            payload={"reason": reason},
        )
        return self._control

    def resume_service(self, *, authorized_by: str) -> ExecutionControlState:
        if not authorized_by or not authorized_by.strip():
            raise ControlStateError(
                "resume_service requires explicit non-empty authorized_by actor.",
                error_code="AUTHORIZATION_REQUIRED",
            )
        with self._lock:
            self._control.service_stopped = False
            self._control.service_stopped_reason = ""
            self._control.service_stopped_at = None
        self._publish(
            EventType.SYSTEM_RECOVERED,
            account_mode=self._mode_guard.current_mode,
            status="OK",
            payload={"authorized_by": authorized_by, "action": "resume_service"},
        )
        return self._control

    def reset_emergency_stop(self, *, authorized_by: str, reason: str) -> ExecutionControlState:
        """Explicitly clear emergency stop latch after operator review."""
        if not authorized_by.strip() or not reason.strip():
            raise ControlStateError(
                "reset_emergency_stop requires non-empty authorized_by and reason.",
                error_code="AUTHORIZATION_REQUIRED",
            )
        with self._lock:
            self._control.emergency_stop_active = False
            self._control.emergency_stop_reason = ""
            self._control.emergency_stop_at = None
        self._publish(
            EventType.SYSTEM_RECOVERED,
            account_mode=self._mode_guard.current_mode,
            status="OK",
            payload={"authorized_by": authorized_by, "reason": reason, "action": "reset_emergency_stop"},
        )
        return self._control

    def emergency_close(
        self,
        broker: BrokerAdapter,
        *,
        authorized_by: str,
        reason: str,
        cancel_pending_orders: bool = True,
    ) -> EmergencyCloseReport:
        """Close ONLY NEXUS-owned magic positions after explicit human authorization.

        Manual and foreign-magic positions are NEVER modified or closed.
        Every close result is verified via broker position readback.
        """
        if not authorized_by or not authorized_by.strip():
            raise ControlStateError(
                "emergency_close requires explicit non-empty authorized_by.",
                error_code="EMERGENCY_AUTH_REQUIRED",
            )
        if not reason or not reason.strip():
            raise ControlStateError(
                "emergency_close requires an explicit non-empty reason.",
                error_code="EMERGENCY_REASON_REQUIRED",
            )

        now = _ensure_utc(self._clock())
        with self._lock:
            self._control.emergency_stop_active = True
            self._control.emergency_stop_reason = reason
            self._control.emergency_stop_at = now
            self._control.entries_paused = True
            self._control.entries_paused_reason = f"emergency_close: {reason}"
            self._control.entries_paused_at = now
            self._position_mgmt.set_entries_paused(True, f"emergency_close: {reason}")

        all_positions = broker.get_positions(own_magic_only=False)
        own_positions = [p for p in all_positions if p.magic_number == self._magic_number]
        foreign_untouched = len(all_positions) - len(own_positions)

        cancelled_pending = 0
        if cancel_pending_orders:
            all_orders = broker.get_orders(own_magic_only=False)
            for pending in all_orders:
                if pending.magic_number != self._magic_number:
                    continue
                try:
                    c_res = broker.order_cancel(pending.broker_ticket)
                    if c_res.status == "CANCELLED":
                        cancelled_pending += 1
                except BrokerError as exc:
                    logger.warning("Failed to cancel own pending order %s: %s", pending.broker_ticket, exc)

        results: list[EmergencyCloseItem] = []
        for pos in own_positions:
            ticket = str(pos.broker_ticket or pos.position_id)
            try:
                res = broker.close_position(ticket, comment="NEXUS_EMERG_CLOSE")
                still_open = any(
                    p.magic_number == self._magic_number and str(p.broker_ticket or p.position_id) == ticket
                    for p in broker.get_positions(symbol=pos.symbol, own_magic_only=False)
                )
                verified_closed = (res.status == "FILLED") and not still_open
                if verified_closed:
                    self._position_mgmt.mark_closed(
                        ticket,
                        exit_price=res.filled_price,
                        reason=f"EMERGENCY_CLOSE: {reason}",
                        closed_at=now,
                    )
                    self._publish(
                        EventType.POSITION_CLOSED,
                        account_mode=pos.account_mode,
                        symbol=pos.symbol,
                        payload={
                            "ticket": ticket,
                            "authorized_by": authorized_by,
                            "reason": reason,
                            "close_price": res.filled_price,
                        },
                    )
                results.append(
                    EmergencyCloseItem(
                        ticket=ticket,
                        symbol=pos.symbol,
                        volume=pos.volume,
                        closed=verified_closed,
                        close_price=res.filled_price,
                        error_code=None if verified_closed else (res.error_code or "STILL_OPEN_AFTER_CLOSE"),
                        error_message=(
                            None
                            if verified_closed
                            else (res.error_message or "Position still visible on broker after close attempt.")
                        ),
                    )
                )
            except BrokerError as exc:
                results.append(
                    EmergencyCloseItem(
                        ticket=ticket,
                        symbol=pos.symbol,
                        volume=pos.volume,
                        closed=False,
                        error_code=exc.error_code or "CLOSE_EXCEPTION",
                        error_message=exc.message,
                    )
                )

        closed_count = sum(1 for r in results if r.closed)
        failed_count = len(results) - closed_count
        self._publish(
            EventType.SYSTEM_DEGRADED,
            account_mode=self._mode_guard.current_mode,
            status="EMERGENCY_STOP",
            error_code="EMERGENCY_CLOSE_EXECUTED",
            payload={
                "authorized_by": authorized_by,
                "reason": reason,
                "attempted": len(results),
                "closed": closed_count,
                "failed": failed_count,
                "foreign_untouched": foreign_untouched,
                "cancelled_pending": cancelled_pending,
            },
        )
        return EmergencyCloseReport(
            authorized_by=authorized_by,
            reason=reason,
            executed_at=now,
            attempted_count=len(results),
            closed_count=closed_count,
            failed_count=failed_count,
            foreign_positions_untouched=foreign_untouched,
            cancelled_pending_count=cancelled_pending,
            results=results,
            all_closed=(failed_count == 0),
        )

    # --- Main Execution Pipeline ---

    def execute_proposal(
        self,
        proposal: TradeProposal,
        decision: RiskDecision | RiskDecisionLike | None,
        *,
        broker: BrokerAdapter,
        expected_account_id: str | None = None,
        strategy_status: StrategyStatus | str = StrategyStatus.BASELINE_VALIDATED,
        market_data_timestamp: datetime | None = None,
        max_market_data_age_seconds: float | None = None,
        is_market_data_stale: bool = False,
        max_spread_points: float = 30.0,
        min_net_rr: float = 2.0,
        max_risk_pct: float = 1.0,
        require_stop_loss: bool = True,
        require_take_profit: bool = True,
        deviation_points: int = 10,
        broker_config: CentBrokerConfig | None = None,
        human_approved: bool = False,
        human_approval_token: str | None = None,
        account_verified: bool = False,
        promotion_gate: PromotionGateStatus | None = None,
        now_utc: datetime | None = None,
        raise_on_safety_error: bool = True,
    ) -> ExecutionReport:
        """Run all 11 pre-flight checks, submit via broker, and verify post-fill safety."""
        now = _ensure_utc(now_utc or self._clock())
        max_age = (
            float(max_market_data_age_seconds)
            if max_market_data_age_seconds is not None
            else self._max_market_data_age_seconds
        )
        checks: list[PreflightCheckItem] = []
        emitted_names: list[str] = []

        # Attempt broker metadata fetch cleanly (connection failures caught as pre-flight errors).
        account_info = None
        spec: SymbolSpec | None = None
        broker_fetch_error: str | None = None
        try:
            account_info = broker.get_account_info()
            spec = broker.get_symbol_spec(proposal.symbol)
        except BrokerError as exc:
            broker_fetch_error = f"{exc.error_code or 'BROKER_ERROR'}: {exc.message}"

        account_id = account_info.account_id if account_info is not None else "unknown"
        client_order_id = _build_client_order_id(proposal.proposal_id, account_id)
        idempotency_key = _build_idempotency_key(proposal.proposal_id, account_id)
        comment = _build_broker_comment(client_order_id)

        dec = _extract_decision(decision) if decision is not None else None
        effective_sl = dec.stop_loss if (dec is not None and dec.stop_loss is not None) else proposal.stop_loss
        effective_tp = dec.take_profit if (dec is not None and dec.take_profit is not None) else proposal.take_profit
        order_volume = dec.approved_volume if (dec is not None and dec.approved_volume is not None) else 0.0

        # --- Check 1: Account mode check (ModeGuard validation) ---
        c1_ok = False
        c1_reason = ""
        if broker_fetch_error or account_info is None:
            c1_reason = f"Unable to fetch account/spec for mode validation: {broker_fetch_error}"
        elif proposal.execution_mode != self._mode_guard.current_mode:
            c1_reason = (
                f"Proposal execution_mode {proposal.execution_mode.value} mismatches "
                f"active ModeGuard mode {self._mode_guard.current_mode.value}."
            )
        else:
            try:
                if self._mode_guard.current_mode == AccountMode.BACKTEST:
                    self._mode_guard.validate_backtest(broker)
                elif self._mode_guard.current_mode == AccountMode.DEMO:
                    self._mode_guard.validate_demo(account_info)
                elif self._mode_guard.current_mode == AccountMode.CENT:
                    self._mode_guard.validate_cent(
                        account_info=account_info,
                        symbol_spec=spec,
                        broker_config=broker_config,
                        human_approved=human_approved,
                        human_approval_token=human_approval_token,
                        promotion_gate=promotion_gate,
                    )
                elif self._mode_guard.current_mode == AccountMode.STANDARD:
                    self._mode_guard.validate_standard(
                        account_info=account_info,
                        human_approved=human_approved,
                        human_approval_token=human_approval_token,
                        account_verified=account_verified,
                        promotion_gate=promotion_gate,
                    )
                c1_ok = True
                c1_reason = f"ModeGuard validated {self._mode_guard.current_mode.value}."
            except BrokerError as exc:
                c1_reason = f"{exc.error_code or 'MODE_GUARD_ERROR'}: {exc.message}"
        checks.append(
            PreflightCheckItem(
                check_number=1,
                check_name="account_mode_check",
                passed=c1_ok,
                reason=c1_reason,
                actual_value=proposal.execution_mode.value,
                threshold_value=self._mode_guard.current_mode.value,
            )
        )

        # --- Check 2: Account identity match ---
        exp_id = expected_account_id if expected_account_id is not None else self._expected_account_id
        c2_ok = False
        c2_actual: str | None = None
        if account_info is None:
            c2_reason = "Account info unavailable."
        else:
            acct_login = getattr(account_info, "login", None)
            c2_actual = str(acct_login) if acct_login is not None else str(account_info.account_id)
            if exp_id is None:
                if self._require_account_identity_pin:
                    c2_reason = "Expected account identity pin is required but not configured."
                else:
                    c2_ok = True
                    c2_reason = "No expected_account_id pin configured."
            else:
                exp_str = str(exp_id)
                if exp_str == str(account_info.account_id) or (
                    acct_login is not None and exp_str == str(acct_login)
                ):
                    c2_ok = True
                    c2_reason = f"Account identity matched ({exp_str})."
                else:
                    c2_reason = (
                        f"Account identity mismatch: expected={exp_str}, "
                        f"account_id={account_info.account_id}, login={acct_login}."
                    )
        checks.append(
            PreflightCheckItem(
                check_number=2,
                check_name="account_identity_match",
                passed=c2_ok,
                reason=c2_reason,
                actual_value=c2_actual,
                threshold_value=str(exp_id) if exp_id is not None else None,
            )
        )

        # --- Check 3: Strategy status / version check ---
        try:
            strat_status_enum = (
                strategy_status
                if isinstance(strategy_status, StrategyStatus)
                else StrategyStatus(str(strategy_status).upper().strip())
            )
        except ValueError:
            strat_status_enum = None

        c3_ok = False
        if not proposal.strategy_version or not proposal.strategy_version.strip():
            c3_reason = "Proposal missing strategy_version."
        elif strat_status_enum is None:
            c3_reason = f"Unknown strategy_status: {strategy_status!r}."
        elif strat_status_enum == StrategyStatus.DISABLED:
            c3_reason = f"Strategy {proposal.strategy_id} is DISABLED."
        elif proposal.execution_mode in _LIVE_MODES and strat_status_enum == StrategyStatus.EXPERIMENTAL:
            c3_reason = (
                f"EXPERIMENTAL strategy {proposal.strategy_id} v{proposal.strategy_version} "
                f"is blocked in {proposal.execution_mode.value} mode."
            )
        else:
            c3_ok = True
            c3_reason = f"Strategy {proposal.strategy_id} v{proposal.strategy_version} ({strat_status_enum.value}) permitted."
        checks.append(
            PreflightCheckItem(
                check_number=3,
                check_name="strategy_status_check",
                passed=c3_ok,
                reason=c3_reason,
                actual_value=strat_status_enum.value if strat_status_enum else str(strategy_status),
                threshold_value=(
                    StrategyStatus.BASELINE_VALIDATED.value
                    if proposal.execution_mode in _LIVE_MODES
                    else "NON_DISABLED"
                ),
            )
        )

        # --- Check 4: Proposal expiration check ---
        exp_ts = _ensure_utc(proposal.expiration_time)
        c4_ok = now <= exp_ts
        c4_reason = (
            f"Proposal valid until {exp_ts.isoformat()}."
            if c4_ok
            else f"Proposal expired at {exp_ts.isoformat()} (now={now.isoformat()})."
        )
        checks.append(
            PreflightCheckItem(
                check_number=4,
                check_name="proposal_expiration_check",
                passed=c4_ok,
                reason=c4_reason,
                actual_value=now.isoformat(),
                threshold_value=exp_ts.isoformat(),
            )
        )

        # --- Check 5: Market data freshness check ---
        c5_ok = False
        c5_actual: Any = None
        if is_market_data_stale:
            c5_reason = "Market data explicitly flagged as stale."
            c5_actual = "STALE"
        else:
            conn = broker.check_connection()
            if not conn.connected:
                c5_reason = f"Broker disconnected: {conn.message}"
                c5_actual = "DISCONNECTED"
            elif market_data_timestamp is not None:
                md_ts = _ensure_utc(market_data_timestamp)
                age_sec = (now - md_ts).total_seconds()
                c5_actual = round(age_sec, 3)
                if age_sec < -5.0:
                    c5_reason = f"Market data timestamp is in the future (age={age_sec:.2f}s)."
                elif age_sec > max_age:
                    c5_reason = f"Market data stale (age={age_sec:.2f}s > max={max_age:.2f}s)."
                else:
                    c5_ok = True
                    c5_reason = f"Market data fresh (age={age_sec:.2f}s)."
            elif proposal.execution_mode in _LIVE_MODES or max_market_data_age_seconds is not None:
                try:
                    ticks = broker.get_ticks(proposal.symbol, count=1)
                except BrokerError as exc:
                    ticks = []
                    c5_reason = f"Unable to verify tick freshness: {exc.message}"
                else:
                    if not ticks:
                        c5_reason = f"No live tick available for {proposal.symbol}."
                    else:
                        tick_ts = _ensure_utc(ticks[-1].timestamp_utc)
                        age_sec = (now - tick_ts).total_seconds()
                        c5_actual = round(age_sec, 3)
                        if age_sec > max_age:
                            c5_reason = f"Latest tick stale (age={age_sec:.2f}s > max={max_age:.2f}s)."
                        else:
                            c5_ok = True
                            c5_reason = f"Latest tick fresh (age={age_sec:.2f}s)."
            else:
                c5_ok = True
                c5_reason = "Broker connected; simulated BACKTEST mode data accepted."
        checks.append(
            PreflightCheckItem(
                check_number=5,
                check_name="market_data_freshness_check",
                passed=c5_ok,
                reason=c5_reason,
                actual_value=c5_actual,
                threshold_value=max_age,
            )
        )

        # --- Check 6: Risk approval check ---
        c6_ok = False
        c6_err_code = "RISK_APPROVAL_INVALID"
        if decision is None or dec is None:
            c6_reason = "Missing RiskDecision; ExecutionEngine refuses unapproved execution."
            c6_err_code = "MISSING_RISK_DECISION"
        elif dec.approved is not True:
            c6_reason = "RiskDecision is not explicitly approved (approved is not True)."
            c6_err_code = "RISK_DECISION_NOT_APPROVED"
        elif dec.proposal_id != proposal.proposal_id:
            c6_reason = (
                f"RiskDecision proposal_id mismatch: decision={dec.proposal_id}, "
                f"proposal={proposal.proposal_id}."
            )
            c6_err_code = "RISK_PROPOSAL_ID_MISMATCH"
        elif dec.symbol is not None and dec.symbol.upper() != proposal.symbol.upper():
            c6_reason = (
                f"RiskDecision symbol mismatch: decision={dec.symbol}, proposal={proposal.symbol}."
            )
            c6_err_code = "RISK_SYMBOL_MISMATCH"
        elif dec.account_mode is not None and dec.account_mode != proposal.execution_mode:
            c6_reason = (
                f"RiskDecision mode mismatch: decision={dec.account_mode.value}, "
                f"proposal={proposal.execution_mode.value}."
            )
            c6_err_code = "RISK_MODE_MISMATCH"
        elif dec.approved_volume is None or dec.approved_volume <= 0.0:
            c6_reason = f"RiskDecision approved_volume must be > 0, got {dec.approved_volume}."
            c6_err_code = "RISK_INVALID_VOLUME"
        elif self._token_verifier is not None and not self._verify_token(decision, proposal):
            c6_reason = "RiskDecision HMAC/approval token verification failed."
            c6_err_code = "RISK_TOKEN_INVALID"
        elif dec.side is not None and dec.side != proposal.side.value.upper():
            c6_reason = (
                f"RiskDecision side mismatch: decision={dec.side}, proposal={proposal.side.value}."
            )
            c6_err_code = "RISK_SIDE_MISMATCH"
        else:
            c6_ok = True
            c6_reason = f"RiskDecision {dec.decision_id or 'protocol'} approved vol={dec.approved_volume}."
        checks.append(
            PreflightCheckItem(
                check_number=6,
                check_name="risk_approval_check",
                passed=c6_ok,
                reason=c6_reason,
                actual_value=dec.approved if dec else None,
                threshold_value=True,
            )
        )

        # --- Check 7: Live price, cost, lot, margin, SL, TP recomputation sanity check ---
        c7_ok = False
        c7_actual: dict[str, Any] = {}
        ref_entry = proposal.proposed_entry
        if spec is None or account_info is None:
            c7_reason = "Broker spec/account unavailable for live sanity check."
        elif order_volume <= 0:
            c7_reason = "Cannot run live sanity check without positive approved volume."
        elif effective_sl is None or effective_tp is None or effective_sl <= 0 or effective_tp <= 0:
            c7_reason = "Cannot run live sanity check without positive SL and TP."
        elif not _is_volume_step_aligned(order_volume, spec):
            c7_reason = (
                f"Approved volume {order_volume} violates spec bounds/step "
                f"[{spec.volume_min}, {spec.volume_max}] step={spec.volume_step}."
            )
        else:
            try:
                ticks = broker.get_ticks(proposal.symbol, count=1)
                if not ticks:
                    raise BrokerError(f"No quote ticks available for {proposal.symbol}.", error_code="NO_TICKS")
                tick = ticks[-1]
                spread_pts = (tick.ask - tick.bid) / spec.point
                ref_entry = (
                    (tick.ask if proposal.side == OrderSide.BUY else tick.bid)
                    if proposal.entry_type == "MARKET"
                    else proposal.proposed_entry
                )
                stop_ok = (
                    effective_sl < ref_entry < effective_tp
                    if proposal.side == OrderSide.BUY
                    else effective_tp < ref_entry < effective_sl
                )
                min_stop_dist = spec.stops_level_points * spec.point
                dist_ok = (
                    abs(ref_entry - effective_sl) + spec.point * 1e-3 >= min_stop_dist
                    and abs(effective_tp - ref_entry) + spec.point * 1e-3 >= min_stop_dist
                )
                req_margin = broker.calc_margin(proposal.symbol, proposal.side, order_volume, ref_entry)
                est_commission = round(spec.commission_per_lot_usd * order_volume, 6)
                sl_pnl = broker.calc_profit(proposal.symbol, proposal.side, order_volume, ref_entry, effective_sl)
                tp_pnl = broker.calc_profit(proposal.symbol, proposal.side, order_volume, ref_entry, effective_tp)
                live_risk_usd = abs(sl_pnl) + est_commission
                live_reward_usd = max(0.0, tp_pnl - est_commission)
                live_risk_pct = (live_risk_usd / account_info.equity * 100.0) if account_info.equity > 0 else 100.0
                live_net_rr = (live_reward_usd / live_risk_usd) if live_risk_usd > 0 else 0.0
                c7_actual = {
                    "ref_entry": ref_entry,
                    "spread_points": round(spread_pts, 2),
                    "required_margin": round(req_margin, 4),
                    "free_margin": round(account_info.free_margin, 4),
                    "live_risk_usd": round(live_risk_usd, 4),
                    "live_risk_pct": round(live_risk_pct, 4),
                    "live_net_rr": round(live_net_rr, 4),
                }
                if spread_pts > max_spread_points + 1e-9:
                    c7_reason = f"Live spread {spread_pts:.1f} pts exceeds max {max_spread_points:.1f} pts."
                elif not stop_ok:
                    c7_reason = f"SL/TP side consistency invalid vs live entry {ref_entry}."
                elif not dist_ok:
                    c7_reason = f"SL/TP distance below stops_level ({spec.stops_level_points} pts)."
                elif req_margin > account_info.free_margin + 1e-9:
                    c7_reason = (
                        f"Required margin ${req_margin:.2f} exceeds free margin ${account_info.free_margin:.2f}."
                    )
                elif live_risk_pct > max_risk_pct + 1e-6:
                    c7_reason = (
                        f"Live recomputed risk {live_risk_pct:.3f}% (${live_risk_usd:.4f}) "
                        f"exceeds max_risk_pct {max_risk_pct:.3f}%."
                    )
                elif live_net_rr < min_net_rr - 1e-6:
                    c7_reason = f"Live recomputed net RR {live_net_rr:.2f} below min {min_net_rr:.2f}."
                else:
                    c7_ok = True
                    c7_reason = (
                        f"Live sanity OK: entry={ref_entry}, margin=${req_margin:.2f}, "
                        f"risk={live_risk_pct:.3f}%, net_rr={live_net_rr:.2f}."
                    )
            except BrokerError as exc:
                c7_reason = f"Live sanity check broker error: {exc.message}"
        checks.append(
            PreflightCheckItem(
                check_number=7,
                check_name="live_sanity_check",
                passed=c7_ok,
                reason=c7_reason,
                actual_value=c7_actual,
                threshold_value={
                    "max_spread_points": max_spread_points,
                    "max_risk_pct": max_risk_pct,
                    "min_net_rr": min_net_rr,
                },
            )
        )

        # --- Check 8: Broker order_check(request) pass ---
        order_request: OrderRequest | None = None
        order_check_res: OrderCheckResult | None = None
        c8_ok = False
        if order_volume > 0 and effective_sl is not None and effective_sl > 0 and effective_tp is not None and effective_tp > 0:
            order_request = OrderRequest(
                order_request_id=f"REQ-{uuid4().hex[:12].upper()}",
                proposal_id=proposal.proposal_id,
                risk_decision_id=(dec.decision_id if (dec and dec.decision_id) else f"DEC-{proposal.proposal_id}"),
                account_id=account_id,
                account_mode=proposal.execution_mode,
                symbol=proposal.symbol,
                side=proposal.side,
                order_type=proposal.entry_type,
                volume=order_volume,
                price=(proposal.proposed_entry if proposal.entry_type in ("LIMIT", "STOP") else None),
                stop_loss=effective_sl,
                take_profit=effective_tp,
                deviation_points=deviation_points,
                magic_number=self._magic_number,
                comment=comment,
                idempotency_key=idempotency_key,
            )
            try:
                order_check_res = broker.order_check(order_request)
                c8_ok = bool(order_check_res.valid)
                c8_reason = (
                    f"Broker order_check OK (margin={order_check_res.margin:.2f})."
                    if c8_ok
                    else f"Broker order_check failed ({order_check_res.retcode}): {order_check_res.comment}"
                )
            except BrokerError as exc:
                c8_reason = f"Broker order_check exception: {exc.message}"
        else:
            c8_reason = "Skipped order_check due to invalid volume or missing positive SL/TP."
        checks.append(
            PreflightCheckItem(
                check_number=8,
                check_name="broker_order_check",
                passed=c8_ok,
                reason=c8_reason,
                actual_value=order_check_res.retcode if order_check_res else None,
                threshold_value=0,
            )
        )

        # --- Check 9: Duplicate order idempotency key check ---
        with self._lock:
            is_dup = (
                idempotency_key in self._in_flight_keys
                or idempotency_key in self._completed_keys
                or idempotency_key in self._ambiguous_keys
                or proposal.proposal_id in self._completed_proposal_ids
                or proposal.proposal_id in self._ambiguous_proposal_ids
            )
            c9_status = (
                "IN_FLIGHT"
                if idempotency_key in self._in_flight_keys
                else "AMBIGUOUS_LOCKED"
                if (idempotency_key in self._ambiguous_keys or proposal.proposal_id in self._ambiguous_proposal_ids)
                else "ALREADY_EXECUTED"
                if (idempotency_key in self._completed_keys or proposal.proposal_id in self._completed_proposal_ids)
                else "UNIQUE"
            )
        c9_ok = not is_dup
        c9_reason = (
            f"Idempotency key unique ({idempotency_key})."
            if c9_ok
            else f"Duplicate order blocked ({c9_status}): proposal_id={proposal.proposal_id}, key={idempotency_key}."
        )
        checks.append(
            PreflightCheckItem(
                check_number=9,
                check_name="duplicate_idempotency_check",
                passed=c9_ok,
                reason=c9_reason,
                actual_value=c9_status,
                threshold_value="UNIQUE",
            )
        )

        # --- Check 10: Emergency stop / pause_new_entries / service / strategy control flags ---
        with self._lock:
            if self._control.emergency_stop_active:
                c10_ok, c10_code, c10_reason = (
                    False,
                    "EMERGENCY_STOP_ACTIVE",
                    f"Emergency stop active: {self._control.emergency_stop_reason}",
                )
            elif self._control.service_stopped:
                c10_ok, c10_code, c10_reason = (
                    False,
                    "SERVICE_STOPPED",
                    f"Execution service stopped: {self._control.service_stopped_reason}",
                )
            elif self._control.entries_paused:
                c10_ok, c10_code, c10_reason = (
                    False,
                    "ENTRIES_PAUSED",
                    f"New entries paused: {self._control.entries_paused_reason}",
                )
            elif proposal.strategy_id in self._control.stopped_strategies:
                c10_ok, c10_code, c10_reason = (
                    False,
                    "STRATEGY_STOPPED",
                    f"Strategy {proposal.strategy_id} stopped: {self._control.stopped_strategies[proposal.strategy_id]}",
                )
            else:
                c10_ok, c10_code, c10_reason = True, "OK", "All execution control gates open."
        checks.append(
            PreflightCheckItem(
                check_number=10,
                check_name="control_state_check",
                passed=c10_ok,
                reason=c10_reason,
                actual_value=c10_code,
                threshold_value="OK",
            )
        )

        # --- Check 11: Protective SL/TP presence check ---
        sl_present = effective_sl is not None and effective_sl > 0.0
        tp_present = effective_tp is not None and effective_tp > 0.0
        c11_ok = (not require_stop_loss or sl_present) and (not require_take_profit or tp_present)
        c11_reason = (
            f"Protective levels verified (SL={effective_sl}, TP={effective_tp})."
            if c11_ok
            else f"Missing required protective levels: SL={effective_sl} (req={require_stop_loss}), TP={effective_tp} (req={require_take_profit})."
        )
        checks.append(
            PreflightCheckItem(
                check_number=11,
                check_name="protective_sl_tp_check",
                passed=c11_ok,
                reason=c11_reason,
                actual_value={"stop_loss": effective_sl, "take_profit": effective_tp},
                threshold_value={"require_sl": require_stop_loss, "require_tp": require_take_profit},
            )
        )

        # Fail-closed gate: ANY failed check halts execution BEFORE broker.order_send.
        failed = [c for c in checks if not c.passed]
        if failed or order_request is None:
            # Prioritize specific safety exceptions so callers get clear exception types.
            primary = failed[0]
            if any(c.check_number == 6 for c in failed):
                primary = next(c for c in failed if c.check_number == 6)
                err_code = c6_err_code
                exc_cls: type[ExecutionSafetyError] = InvalidRiskApprovalError
            elif any(c.check_number == 9 for c in failed):
                primary = next(c for c in failed if c.check_number == 9)
                err_code = "DUPLICATE_ORDER"
                exc_cls = DuplicateOrderError
            elif any(c.check_number == 10 for c in failed):
                primary = next(c for c in failed if c.check_number == 10)
                err_code = c10_code
                exc_cls = ControlStateError
            else:
                err_code = f"PREFLIGHT_{primary.check_name.upper()}"
                exc_cls = ExecutionSafetyError

            if self._journal is not None and primary.check_number == 6:
                self._journal.record_rejection(
                    proposal=proposal,
                    reason=primary.reason,
                    outcome="REJECTED",
                    risk_decision=decision,
                )

            if raise_on_safety_error:
                raise exc_cls(
                    f"Pre-flight check #{primary.check_number} ({primary.check_name}) failed: {primary.reason}",
                    error_code=err_code,
                    failed_check=primary.check_name,
                    details={"proposal_id": proposal.proposal_id, "failed_checks": [c.check_name for c in failed]},
                    preflight_checks=checks,
                )

            return ExecutionReport(
                status=ExecutionStatus.FAILED_PREFLIGHT,
                proposal_id=proposal.proposal_id,
                decision_id=dec.decision_id if dec else None,
                order_request_id=order_request.order_request_id if order_request else None,
                client_order_id=client_order_id,
                idempotency_key=idempotency_key,
                symbol=proposal.symbol,
                side=proposal.side,
                account_mode=proposal.execution_mode,
                requested_volume=order_volume,
                requested_price=ref_entry,
                stop_loss=effective_sl,
                take_profit=effective_tp,
                preflight_checks=checks,
                error_code=err_code,
                error_message=primary.reason,
                events_emitted=emitted_names,
                executed_at=now,
            )

        # Acquire in-flight idempotency lock atomically right before broker.order_send.
        with self._lock:
            if (
                idempotency_key in self._in_flight_keys
                or idempotency_key in self._completed_keys
                or idempotency_key in self._ambiguous_keys
                or proposal.proposal_id in self._completed_proposal_ids
                or proposal.proposal_id in self._ambiguous_proposal_ids
            ):
                msg = f"Concurrent duplicate order blocked for proposal_id={proposal.proposal_id}."
                if raise_on_safety_error:
                    raise DuplicateOrderError(msg, error_code="DUPLICATE_ORDER", failed_check="duplicate_idempotency_check", preflight_checks=checks)
                return ExecutionReport(
                    status=ExecutionStatus.FAILED_PREFLIGHT,
                    proposal_id=proposal.proposal_id,
                    decision_id=dec.decision_id if dec else None,
                    order_request_id=order_request.order_request_id,
                    client_order_id=client_order_id,
                    idempotency_key=idempotency_key,
                    symbol=proposal.symbol,
                    side=proposal.side,
                    account_mode=proposal.execution_mode,
                    preflight_checks=checks,
                    error_code="DUPLICATE_ORDER",
                    error_message=msg,
                    executed_at=now,
                )
            self._in_flight_keys.add(idempotency_key)

        self._publish(
            EventType.ORDER_SUBMITTED,
            account_mode=proposal.execution_mode,
            symbol=proposal.symbol,
            payload={
                "proposal_id": proposal.proposal_id,
                "order_request_id": order_request.order_request_id,
                "client_order_id": client_order_id,
                "idempotency_key": idempotency_key,
                "side": proposal.side.value,
                "volume": order_request.volume,
                "stop_loss": effective_sl,
                "take_profit": effective_tp,
            },
            sink_names=emitted_names,
        )

        # --- Submit Order (single shot; NEVER blind-retry on timeout/ambiguity) ---
        t0 = time.perf_counter()
        try:
            raw_result = broker.order_send(order_request)
        except (AmbiguousExecutionError, TimeoutError) as exc:
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 3)
            return self._handle_ambiguous_execution(
                broker=broker,
                proposal=proposal,
                decision=decision,
                dec=dec,
                request=order_request,
                client_order_id=client_order_id,
                idempotency_key=idempotency_key,
                spec=spec,
                ref_entry=ref_entry,
                latency_ms=latency_ms,
                exc=exc,
                require_stop_loss=require_stop_loss,
                require_take_profit=require_take_profit,
                checks=checks,
                emitted_names=emitted_names,
            )
        except BrokerError as exc:
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 3)
            with self._lock:
                self._in_flight_keys.discard(idempotency_key)
            self._publish(
                EventType.ORDER_REJECTED,
                account_mode=proposal.execution_mode,
                symbol=proposal.symbol,
                status="ERROR",
                error_code=exc.error_code or "BROKER_ERROR",
                latency_ms=latency_ms,
                payload={"proposal_id": proposal.proposal_id, "error": exc.message},
                sink_names=emitted_names,
            )
            return ExecutionReport(
                status=ExecutionStatus.REJECTED,
                proposal_id=proposal.proposal_id,
                decision_id=dec.decision_id if dec else None,
                order_request_id=order_request.order_request_id,
                client_order_id=client_order_id,
                idempotency_key=idempotency_key,
                symbol=proposal.symbol,
                side=proposal.side,
                account_mode=proposal.execution_mode,
                requested_volume=order_request.volume,
                requested_price=ref_entry,
                stop_loss=effective_sl,
                take_profit=effective_tp,
                latency_ms=latency_ms,
                preflight_checks=checks,
                error_code=exc.error_code or "BROKER_ERROR",
                error_message=exc.message,
                events_emitted=emitted_names,
                executed_at=_ensure_utc(self._clock()),
            )

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return self._process_order_result(
            broker=broker,
            proposal=proposal,
            decision=decision,
            dec=dec,
            request=order_request,
            raw_result=raw_result,
            client_order_id=client_order_id,
            idempotency_key=idempotency_key,
            spec=spec,
            ref_entry=ref_entry,
            latency_ms=latency_ms,
            require_stop_loss=require_stop_loss,
            require_take_profit=require_take_profit,
            checks=checks,
            emitted_names=emitted_names,
            ambiguous_reconciled=False,
        )

    def _verify_token(self, decision: Any, proposal: TradeProposal) -> bool:
        assert self._token_verifier is not None
        try:
            return bool(self._token_verifier(decision, proposal))
        except Exception as exc:
            logger.warning("Risk decision token verifier raised exception: %s", exc)
            return False

    def _process_order_result(
        self,
        *,
        broker: BrokerAdapter,
        proposal: TradeProposal,
        decision: Any,
        dec: _ExtractedDecision | None,
        request: OrderRequest,
        raw_result: BrokerOrderResult,
        client_order_id: str,
        idempotency_key: str,
        spec: SymbolSpec | None,
        ref_entry: float,
        latency_ms: float,
        require_stop_loss: bool,
        require_take_profit: bool,
        checks: list[PreflightCheckItem],
        emitted_names: list[str],
        ambiguous_reconciled: bool,
    ) -> ExecutionReport:
        now = _ensure_utc(self._clock())
        retcode = int(getattr(raw_result, "retcode", 0))
        canonical_order_result = (
            raw_result.to_order_result() if isinstance(raw_result, BrokerOrderResult) else raw_result
        )

        # Reject path (explicit status or non-success retcode).
        if raw_result.status in ("REJECTED", "CANCELLED") or retcode not in _SUCCESS_RETCODES:
            with self._lock:
                self._in_flight_keys.discard(idempotency_key)
            err_code = raw_result.error_code or f"RETCODE_{retcode}"
            err_msg = raw_result.error_message or getattr(raw_result, "raw_comment", "") or "Order rejected"
            self._publish(
                EventType.ORDER_REJECTED,
                account_mode=proposal.execution_mode,
                symbol=proposal.symbol,
                status="REJECTED",
                error_code=err_code,
                latency_ms=latency_ms,
                payload={
                    "proposal_id": proposal.proposal_id,
                    "retcode": retcode,
                    "error_message": err_msg,
                },
                sink_names=emitted_names,
            )
            return ExecutionReport(
                status=ExecutionStatus.REJECTED,
                proposal_id=proposal.proposal_id,
                decision_id=dec.decision_id if dec else None,
                order_request_id=request.order_request_id,
                client_order_id=client_order_id,
                idempotency_key=idempotency_key,
                symbol=proposal.symbol,
                side=proposal.side,
                account_mode=proposal.execution_mode,
                requested_volume=request.volume,
                requested_price=ref_entry,
                stop_loss=request.stop_loss,
                take_profit=request.take_profit,
                order_result=canonical_order_result,
                latency_ms=latency_ms,
                preflight_checks=checks,
                error_code=err_code,
                error_message=err_msg,
                events_emitted=emitted_names,
                executed_at=now,
            )

        # Pending order placement path.
        if raw_result.status == "SUBMITTED":
            with self._lock:
                self._in_flight_keys.discard(idempotency_key)
                self._completed_keys.add(idempotency_key)
                self._completed_proposal_ids.add(proposal.proposal_id)
            report = ExecutionReport(
                status=ExecutionStatus.RECONCILED_PENDING if ambiguous_reconciled else ExecutionStatus.SUBMITTED,
                proposal_id=proposal.proposal_id,
                decision_id=dec.decision_id if dec else None,
                order_request_id=request.order_request_id,
                client_order_id=client_order_id,
                idempotency_key=idempotency_key,
                symbol=proposal.symbol,
                side=proposal.side,
                account_mode=proposal.execution_mode,
                requested_volume=request.volume,
                requested_price=request.price or ref_entry,
                stop_loss=request.stop_loss,
                take_profit=request.take_profit,
                broker_ticket=raw_result.broker_ticket,
                order_result=canonical_order_result,
                protection_verified=bool(raw_result.protection_verified),
                ambiguous_reconciled=ambiguous_reconciled,
                latency_ms=latency_ms,
                preflight_checks=checks,
                events_emitted=emitted_names,
                executed_at=now,
            )
            with self._lock:
                self._executed_reports[proposal.proposal_id] = report
            return report

        # Filled / Partial fill verification path.
        is_partial = (raw_result.status == "PARTIAL") or (raw_result.filled_volume < request.volume - 1e-12)
        filled_price = raw_result.filled_price or ref_entry
        filled_volume = float(raw_result.filled_volume)
        ticket = raw_result.broker_ticket

        # Read back actual broker position to verify existence and true server-side SL/TP.
        broker_pos = self._find_own_position(broker, proposal.symbol, ticket=ticket, comment=request.comment)
        if broker_pos is not None and ticket is None:
            ticket = str(broker_pos.broker_ticket or broker_pos.position_id)

        slippage_pts = raw_result.slippage_points
        if slippage_pts is None and spec is not None and ref_entry > 0:
            slippage_pts = round(abs(filled_price - ref_entry) / spec.point, 2)

        actual_risk_usd, actual_rr = self._compute_actual_risk_and_rr(
            broker=broker,
            symbol=proposal.symbol,
            side=proposal.side,
            volume=filled_volume,
            fill_price=filled_price,
            stop_loss=(broker_pos.stop_loss if (broker_pos and broker_pos.stop_loss) else request.stop_loss),
            take_profit=(broker_pos.take_profit if (broker_pos and broker_pos.take_profit) else request.take_profit),
            commission_usd=raw_result.commission_usd,
            spec=spec,
        )

        self._publish(
            EventType.ORDER_FILLED,
            account_mode=proposal.execution_mode,
            symbol=proposal.symbol,
            latency_ms=latency_ms,
            payload={
                "proposal_id": proposal.proposal_id,
                "broker_ticket": ticket,
                "filled_price": filled_price,
                "filled_volume": filled_volume,
                "requested_volume": request.volume,
                "is_partial_fill": is_partial,
                "slippage_points": slippage_pts,
                "commission_usd": raw_result.commission_usd,
                "retcode": retcode,
                "ambiguous_reconciled": ambiguous_reconciled,
            },
            sink_names=emitted_names,
        )

        # Lock idempotency permanently once filled/reconciled.
        with self._lock:
            self._in_flight_keys.discard(idempotency_key)
            self._completed_keys.add(idempotency_key)
            self._completed_proposal_ids.add(proposal.proposal_id)

        # If broker position missing (e.g., phantom fill or closed immediately on tick), verify deals.
        if broker_pos is None:
            self._publish(
                EventType.PROTECTION_FAILED,
                account_mode=proposal.execution_mode,
                symbol=proposal.symbol,
                status="ERROR",
                error_code="POSITION_NOT_FOUND_AFTER_FILL",
                payload={"proposal_id": proposal.proposal_id, "broker_ticket": ticket},
                sink_names=emitted_names,
            )
            report = ExecutionReport(
                status=ExecutionStatus.RECONCILED_FILLED if ambiguous_reconciled else ExecutionStatus.AMBIGUOUS_UNCONFIRMED,
                proposal_id=proposal.proposal_id,
                decision_id=dec.decision_id if dec else None,
                order_request_id=request.order_request_id,
                client_order_id=client_order_id,
                idempotency_key=idempotency_key,
                symbol=proposal.symbol,
                side=proposal.side,
                account_mode=proposal.execution_mode,
                requested_volume=request.volume,
                filled_volume=filled_volume,
                is_partial_fill=is_partial,
                requested_price=ref_entry,
                filled_price=filled_price,
                stop_loss=request.stop_loss,
                take_profit=request.take_profit,
                broker_ticket=ticket,
                order_result=canonical_order_result,
                protection_verified=False,
                ambiguous_reconciled=ambiguous_reconciled,
                actual_risk_usd=actual_risk_usd,
                actual_rr=actual_rr,
                latency_ms=latency_ms,
                slippage_points=slippage_pts,
                commission_usd=raw_result.commission_usd,
                preflight_checks=checks,
                error_code="POSITION_NOT_FOUND_AFTER_FILL",
                error_message="Fill reported but open position was not found on broker readback.",
                events_emitted=emitted_names,
                executed_at=now,
            )
            with self._lock:
                self._executed_reports[proposal.proposal_id] = report
            return report

        self._publish(
            EventType.POSITION_OPENED,
            account_mode=proposal.execution_mode,
            symbol=proposal.symbol,
            payload={
                "proposal_id": proposal.proposal_id,
                "broker_ticket": ticket,
                "entry_price": broker_pos.entry_price,
                "volume": broker_pos.volume,
                "stop_loss": broker_pos.stop_loss,
                "take_profit": broker_pos.take_profit,
            },
            sink_names=emitted_names,
        )

        # CRITICAL SAFETY: Verify true server-side SL/TP directly on broker position readback.
        has_sl = broker_pos.stop_loss is not None and broker_pos.stop_loss > 0
        has_tp = broker_pos.take_profit is not None and broker_pos.take_profit > 0
        protection_ok = (not require_stop_loss or has_sl) and (not require_take_profit or has_tp)
        protection_repaired = False
        recovery_closed = False

        if not protection_ok and ticket is not None:
            self._publish(
                EventType.PROTECTION_FAILED,
                account_mode=proposal.execution_mode,
                symbol=proposal.symbol,
                status="CRITICAL",
                error_code="MISSING_SERVER_SL_TP",
                payload={
                    "proposal_id": proposal.proposal_id,
                    "broker_ticket": ticket,
                    "stop_loss": broker_pos.stop_loss,
                    "take_profit": broker_pos.take_profit,
                    "action": "ATTEMPTING_REPAIR",
                },
                sink_names=emitted_names,
            )
            # Step 1: Attempt immediate order_modify to attach missing SL/TP.
            try:
                mod_res = broker.order_modify(
                    ticket,
                    stop_loss=request.stop_loss,
                    take_profit=request.take_profit,
                )
                if mod_res.status in ("FILLED", "SUBMITTED"):
                    rechecked = self._find_own_position(broker, proposal.symbol, ticket=ticket, comment=request.comment)
                    if rechecked is not None:
                        sl_ok = (not require_stop_loss) or (rechecked.stop_loss is not None and rechecked.stop_loss > 0)
                        tp_ok = (not require_take_profit) or (rechecked.take_profit is not None and rechecked.take_profit > 0)
                        if sl_ok and tp_ok:
                            broker_pos = rechecked
                            protection_ok = True
                            protection_repaired = True
            except BrokerError as exc:
                logger.critical("order_modify protection repair failed for %s: %s", ticket, exc)

            # Step 2: If still unprotected -> execute safe close_position recovery!
            if not protection_ok:
                try:
                    close_res = broker.close_position(ticket, comment="NEXUS_UNPROT_RECOVERY")
                    recovery_closed = close_res.status == "FILLED"
                except BrokerError as exc:
                    logger.critical("Safe close recovery failed for %s: %s", ticket, exc)
                    recovery_closed = False

                self._publish(
                    EventType.PROTECTION_FAILED,
                    account_mode=proposal.execution_mode,
                    symbol=proposal.symbol,
                    status="CRITICAL",
                    error_code="UNPROTECTED_RECOVERY_CLOSED" if recovery_closed else "UNPROTECTED_RECOVERY_FAILED",
                    payload={
                        "proposal_id": proposal.proposal_id,
                        "broker_ticket": ticket,
                        "recovery_closed": recovery_closed,
                    },
                    sink_names=emitted_names,
                )
                if recovery_closed:
                    self._publish(
                        EventType.POSITION_CLOSED,
                        account_mode=proposal.execution_mode,
                        symbol=proposal.symbol,
                        status="CRITICAL",
                        error_code="UNPROTECTED_RECOVERY_CLOSE",
                        payload={"broker_ticket": ticket, "proposal_id": proposal.proposal_id},
                        sink_names=emitted_names,
                    )

                report = ExecutionReport(
                    status=ExecutionStatus.CLOSED_UNPROTECTED_RECOVERY,
                    proposal_id=proposal.proposal_id,
                    decision_id=dec.decision_id if dec else None,
                    order_request_id=request.order_request_id,
                    client_order_id=client_order_id,
                    idempotency_key=idempotency_key,
                    symbol=proposal.symbol,
                    side=proposal.side,
                    account_mode=proposal.execution_mode,
                    requested_volume=request.volume,
                    filled_volume=filled_volume,
                    is_partial_fill=is_partial,
                    requested_price=ref_entry,
                    filled_price=filled_price,
                    stop_loss=broker_pos.stop_loss,
                    take_profit=broker_pos.take_profit,
                    broker_ticket=ticket,
                    order_result=canonical_order_result.model_copy(update={"protection_verified": False}),
                    position=broker_pos,
                    protection_verified=False,
                    protection_repaired=False,
                    recovery_closed=recovery_closed,
                    ambiguous_reconciled=ambiguous_reconciled,
                    actual_risk_usd=actual_risk_usd,
                    actual_rr=actual_rr,
                    latency_ms=latency_ms,
                    slippage_points=slippage_pts,
                    commission_usd=raw_result.commission_usd,
                    preflight_checks=checks,
                    error_code="UNPROTECTED_RECOVERY_CLOSED" if recovery_closed else "UNPROTECTED_RECOVERY_FAILED",
                    error_message="Filled position lacked server-side SL/TP and order_modify repair failed.",
                    events_emitted=emitted_names,
                    executed_at=now,
                )
                with self._lock:
                    self._executed_reports[proposal.proposal_id] = report
                return report

        # Protection verified on broker! Emit protection.verified and register with RADAR.
        self._publish(
            EventType.PROTECTION_VERIFIED,
            account_mode=proposal.execution_mode,
            symbol=proposal.symbol,
            payload={
                "proposal_id": proposal.proposal_id,
                "broker_ticket": ticket,
                "stop_loss": broker_pos.stop_loss,
                "take_profit": broker_pos.take_profit,
                "repaired": protection_repaired,
            },
            sink_names=emitted_names,
        )

        self._position_mgmt.register_position(
            broker_pos,
            magic_number=self._magic_number,
            strategy_id=proposal.strategy_id,
            strategy_version=proposal.strategy_version,
            proposal_id=proposal.proposal_id,
            client_order_id=client_order_id,
            initial_stop_loss=broker_pos.stop_loss,
            metadata={"order_request_id": request.order_request_id, "repaired_sl_tp": protection_repaired},
        )

        if self._journal is not None:
            self._journal.record_trade_entry(
                proposal=proposal,
                risk_decision=decision,
                broker_ticket=ticket,
                position_id=broker_pos.position_id,
                filled_price=filled_price,
                filled_volume=filled_volume,
                stop_loss=broker_pos.stop_loss,
                take_profit=broker_pos.take_profit,
                execution_latency_ms=latency_ms,
                slippage_points=slippage_pts,
                commission_usd=raw_result.commission_usd,
                metadata={"is_partial_fill": is_partial, "protection_repaired": protection_repaired},
            )

        final_status = (
            ExecutionStatus.RECONCILED_FILLED
            if ambiguous_reconciled
            else (ExecutionStatus.PARTIAL if is_partial else ExecutionStatus.FILLED)
        )
        report = ExecutionReport(
            status=final_status,
            proposal_id=proposal.proposal_id,
            decision_id=dec.decision_id if dec else None,
            order_request_id=request.order_request_id,
            client_order_id=client_order_id,
            idempotency_key=idempotency_key,
            symbol=proposal.symbol,
            side=proposal.side,
            account_mode=proposal.execution_mode,
            requested_volume=request.volume,
            filled_volume=filled_volume,
            is_partial_fill=is_partial,
            requested_price=ref_entry,
            filled_price=filled_price,
            stop_loss=broker_pos.stop_loss,
            take_profit=broker_pos.take_profit,
            broker_ticket=ticket,
            order_result=canonical_order_result.model_copy(update={"protection_verified": True}),
            position=broker_pos,
            protection_verified=True,
            protection_repaired=protection_repaired,
            recovery_closed=False,
            ambiguous_reconciled=ambiguous_reconciled,
            actual_risk_usd=actual_risk_usd,
            actual_rr=actual_rr,
            latency_ms=latency_ms,
            slippage_points=slippage_pts,
            commission_usd=raw_result.commission_usd,
            preflight_checks=checks,
            events_emitted=emitted_names,
            executed_at=now,
        )
        with self._lock:
            self._executed_reports[proposal.proposal_id] = report
        return report

    def _handle_ambiguous_execution(
        self,
        *,
        broker: BrokerAdapter,
        proposal: TradeProposal,
        decision: Any,
        dec: _ExtractedDecision | None,
        request: OrderRequest,
        client_order_id: str,
        idempotency_key: str,
        spec: SymbolSpec | None,
        ref_entry: float,
        latency_ms: float,
        exc: Exception,
        require_stop_loss: bool,
        require_take_profit: bool,
        checks: list[PreflightCheckItem],
        emitted_names: list[str],
    ) -> ExecutionReport:
        """Reconcile broker truth after timeout/ambiguity WITHOUT ever retrying order_send."""
        hint_ticket = getattr(exc, "broker_ticket", None)
        logger.warning(
            "Ambiguous execution for proposal=%s client_order_id=%s hint_ticket=%s; reconciling without retry.",
            proposal.proposal_id,
            client_order_id,
            hint_ticket,
        )

        # 1. Check open NEXUS-owned positions by comment / magic / hint ticket.
        matched_pos = self._find_own_position(broker, proposal.symbol, ticket=hint_ticket, comment=request.comment)
        if matched_pos is not None:
            is_partial = matched_pos.volume < request.volume - 1e-12
            synthesized = BrokerOrderResult(
                order_id=f"RECON-{matched_pos.broker_ticket or matched_pos.position_id}",
                order_request_id=request.order_request_id,
                broker_ticket=matched_pos.broker_ticket or matched_pos.position_id,
                status="PARTIAL" if is_partial else "FILLED",
                filled_price=matched_pos.entry_price,
                filled_volume=matched_pos.volume,
                commission_usd=matched_pos.commission,
                protection_verified=matched_pos.protection_verified,
                retcode=10010 if is_partial else 10009,
                raw_comment="Reconciled after ambiguous execution",
                executed_at=matched_pos.opened_at,
            )
            return self._process_order_result(
                broker=broker,
                proposal=proposal,
                decision=decision,
                dec=dec,
                request=request,
                raw_result=synthesized,
                client_order_id=client_order_id,
                idempotency_key=idempotency_key,
                spec=spec,
                ref_entry=ref_entry,
                latency_ms=latency_ms,
                require_stop_loss=require_stop_loss,
                require_take_profit=require_take_profit,
                checks=checks,
                emitted_names=emitted_names,
                ambiguous_reconciled=True,
            )

        # 2. Check working pending orders.
        matched_order = self._find_own_pending_order(
            broker, proposal.symbol, ticket=hint_ticket, comment=request.comment
        )
        if matched_order is not None:
            with self._lock:
                self._in_flight_keys.discard(idempotency_key)
                self._completed_keys.add(idempotency_key)
                self._completed_proposal_ids.add(proposal.proposal_id)
            ord_res = OrderResult(
                order_id=matched_order.order_id,
                order_request_id=request.order_request_id,
                broker_ticket=matched_order.broker_ticket,
                status="SUBMITTED",
                filled_volume=0.0,
                protection_verified=(
                    matched_order.stop_loss is not None and matched_order.take_profit is not None
                ),
            )
            report = ExecutionReport(
                status=ExecutionStatus.RECONCILED_PENDING,
                proposal_id=proposal.proposal_id,
                decision_id=dec.decision_id if dec else None,
                order_request_id=request.order_request_id,
                client_order_id=client_order_id,
                idempotency_key=idempotency_key,
                symbol=proposal.symbol,
                side=proposal.side,
                account_mode=proposal.execution_mode,
                requested_volume=request.volume,
                requested_price=matched_order.price,
                stop_loss=matched_order.stop_loss,
                take_profit=matched_order.take_profit,
                broker_ticket=matched_order.broker_ticket,
                order_result=ord_res,
                protection_verified=ord_res.protection_verified,
                ambiguous_reconciled=True,
                latency_ms=latency_ms,
                preflight_checks=checks,
                events_emitted=emitted_names,
                executed_at=_ensure_utc(self._clock()),
            )
            with self._lock:
                self._executed_reports[proposal.proposal_id] = report
            return report

        # 3. Check historical deals (order may have filled and closed rapidly).
        try:
            deals = [
                d
                for d in broker.get_deals(symbol=proposal.symbol, own_magic_only=False)
                if d.magic_number == self._magic_number
                and (d.comment or "").strip() == request.comment.strip()
            ]
        except BrokerError:
            deals = []
        if deals:
            deal = deals[-1]
            with self._lock:
                self._in_flight_keys.discard(idempotency_key)
                self._completed_keys.add(idempotency_key)
                self._completed_proposal_ids.add(proposal.proposal_id)
            report = ExecutionReport(
                status=ExecutionStatus.RECONCILED_FILLED,
                proposal_id=proposal.proposal_id,
                decision_id=dec.decision_id if dec else None,
                order_request_id=request.order_request_id,
                client_order_id=client_order_id,
                idempotency_key=idempotency_key,
                symbol=proposal.symbol,
                side=proposal.side,
                account_mode=proposal.execution_mode,
                requested_volume=request.volume,
                filled_volume=deal.volume,
                is_partial_fill=(deal.volume < request.volume - 1e-12),
                requested_price=ref_entry,
                filled_price=deal.price,
                stop_loss=request.stop_loss,
                take_profit=request.take_profit,
                broker_ticket=deal.position_id,
                ambiguous_reconciled=True,
                latency_ms=latency_ms,
                commission_usd=deal.commission,
                preflight_checks=checks,
                events_emitted=emitted_names,
                executed_at=_ensure_utc(self._clock()),
            )
            with self._lock:
                self._executed_reports[proposal.proposal_id] = report
            return report

        # 4. Still unconfirmed -> lock permanently as AMBIGUOUS_UNCONFIRMED and halt duplicates!
        with self._lock:
            self._in_flight_keys.discard(idempotency_key)
            self._ambiguous_keys.add(idempotency_key)
            self._ambiguous_proposal_ids.add(proposal.proposal_id)

        self._publish(
            EventType.SYSTEM_DEGRADED,
            account_mode=proposal.execution_mode,
            symbol=proposal.symbol,
            status="DEGRADED",
            error_code="AMBIGUOUS_UNCONFIRMED",
            latency_ms=latency_ms,
            payload={
                "proposal_id": proposal.proposal_id,
                "client_order_id": client_order_id,
                "idempotency_key": idempotency_key,
                "reason": str(exc),
                "retry_blocked": True,
            },
            sink_names=emitted_names,
        )
        report = ExecutionReport(
            status=ExecutionStatus.AMBIGUOUS_UNCONFIRMED,
            proposal_id=proposal.proposal_id,
            decision_id=dec.decision_id if dec else None,
            order_request_id=request.order_request_id,
            client_order_id=client_order_id,
            idempotency_key=idempotency_key,
            symbol=proposal.symbol,
            side=proposal.side,
            account_mode=proposal.execution_mode,
            requested_volume=request.volume,
            requested_price=ref_entry,
            stop_loss=request.stop_loss,
            take_profit=request.take_profit,
            latency_ms=latency_ms,
            preflight_checks=checks,
            error_code="AMBIGUOUS_UNCONFIRMED",
            error_message=f"Execution outcome unconfirmed after ambiguity ({exc}); duplicates halted.",
            events_emitted=emitted_names,
            executed_at=_ensure_utc(self._clock()),
        )
        with self._lock:
            self._executed_reports[proposal.proposal_id] = report
        return report

    def _find_own_position(
        self,
        broker: BrokerAdapter,
        symbol: str,
        *,
        ticket: str | None = None,
        comment: str | None = None,
    ) -> BrokerPositionInfo | None:
        try:
            positions = broker.get_positions(symbol=symbol, own_magic_only=False)
        except BrokerError:
            return None
        own = [p for p in positions if p.magic_number == self._magic_number]
        if ticket is not None:
            for pos in own:
                if str(pos.broker_ticket or pos.position_id) == str(ticket):
                    return pos
        if comment:
            clean = comment.strip()
            for pos in own:
                if (pos.comment or "").strip() == clean:
                    return pos
        return None

    def _find_own_pending_order(
        self,
        broker: BrokerAdapter,
        symbol: str,
        *,
        ticket: str | None = None,
        comment: str | None = None,
    ) -> PendingOrderInfo | None:
        try:
            orders = broker.get_orders(symbol=symbol, own_magic_only=False)
        except BrokerError:
            return None
        own = [o for o in orders if o.magic_number == self._magic_number]
        if ticket is not None:
            for ord_info in own:
                if str(ord_info.broker_ticket) == str(ticket):
                    return ord_info
        if comment:
            clean = comment.strip()
            for ord_info in own:
                if (ord_info.comment or "").strip() == clean:
                    return ord_info
        return None

    def _compute_actual_risk_and_rr(
        self,
        *,
        broker: BrokerAdapter,
        symbol: str,
        side: OrderSide,
        volume: float,
        fill_price: float,
        stop_loss: float | None,
        take_profit: float | None,
        commission_usd: float,
        spec: SymbolSpec | None,
    ) -> tuple[float | None, float | None]:
        if volume <= 0 or fill_price <= 0 or stop_loss is None or stop_loss <= 0:
            return None, None
        est_rt_comm = (
            spec.commission_per_lot_usd * volume if (spec is not None and spec.commission_per_lot_usd > 0) else commission_usd * 2.0
        )
        try:
            sl_pnl = broker.calc_profit(symbol, side, volume, fill_price, stop_loss)
            actual_risk = abs(sl_pnl) + est_rt_comm
            actual_rr: float | None = None
            if take_profit is not None and take_profit > 0 and actual_risk > 0:
                tp_pnl = broker.calc_profit(symbol, side, volume, fill_price, take_profit)
                actual_rr = round(max(0.0, tp_pnl - est_rt_comm) / actual_risk, 4)
            return round(actual_risk, 4), actual_rr
        except BrokerError:
            return None, None

    def _publish(
        self,
        event_type: EventType,
        *,
        account_mode: AccountMode = AccountMode.BACKTEST,
        symbol: str | None = None,
        status: str = "OK",
        error_code: str | None = None,
        latency_ms: float | None = None,
        payload: dict[str, Any] | None = None,
        sink_names: list[str] | None = None,
    ) -> EventEnvelope:
        envelope = EventEnvelope(
            event_id=str(uuid4()),
            agent_id="D01_STRIKE",
            event_type=event_type,
            timestamp_utc=_ensure_utc(self._clock()),
            account_mode=account_mode,
            symbol=symbol,
            status=status,
            error_code=error_code,
            latency_ms=latency_ms,
            payload=payload or {},
        )
        if sink_names is not None:
            sink_names.append(event_type.value)
        return _emit_event(self._event_bus, self._emitted_events, envelope)

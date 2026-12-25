"""Deterministic independent Risk Manager — Agent C01 AEGIS.

AEGIS operates completely outside LLM reasoning and agent workflow control.
No LLM output, confidence score, or workflow override can bypass, weaken, or
re-enable a rejected proposal.

IMPORTANT — Loss Limit Semantics:
    Daily loss, weekly loss, and maximum drawdown limits enforced by this module
    are **halt policies** that block new entries once breached. They are **NOT**
    guarantees against realized losses exceeding those thresholds due to market
    gaps, weekend gaps, slippage, liquidity dry-ups, spread spikes, or broker
    stop-out execution beyond protective stop prices.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import secrets
import uuid
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field, model_validator

from nexus.engines.economic_calendar import EconomicCalendarEngine, NewsFilterResult
from nexus.engines.margin_cost import MarginCostCheckResult, MarginCostEngine
from nexus.engines.portfolio import PortfolioCheckResult, PortfolioEngine, normalize_symbol
from nexus.engines.position_sizing import PositionSizeResult, PositionSizingEngine
from nexus.engines.sl_tp import SLModificationResult, SLTPEngine, SLTPValidationResult
from nexus.schemas.common import AccountMode, NexusSchema, OrderSide, utc_now
from nexus.schemas.market import MarketSnapshot, SymbolSpec
from nexus.schemas.trading import (
    AccountInfo,
    PositionInfo,
    RiskCheckItem,
    RiskDecision,
    RiskProfile,
    TradeProposal,
)

if TYPE_CHECKING:
    from nexus.brokers.base import BrokerAdapter
    from nexus.brokers.mode_guard import ModeGuard

UTC = timezone.utc


def _ensure_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=UTC)
    return ts.astimezone(UTC)


def _canonical_number(value: float | int | Decimal | None) -> str | None:
    """Serialize numbers deterministically so equivalent floats produce identical signatures."""
    if value is None:
        return None
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return repr(value)
    if not dec.is_finite():
        return str(dec)
    if dec == Decimal("0"):
        return "0"
    rendered = format(dec, "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    return rendered or "0"


def _numbers_equal(a: float | None, b: float | None) -> bool:
    if a is None or b is None:
        return a is b
    return _canonical_number(a) == _canonical_number(b)


def create_default_risk_profile() -> RiskProfile:
    """Return canonical micro-capital ``RiskProfile`` safe for initial $10-$20 equity."""
    return RiskProfile(
        profile_id="default",
        name="Conservative Micro-Capital",
        risk_per_trade_pct=0.5,
        hard_limit_pct=1.0,
        daily_loss_halt_pct=2.0,
        weekly_loss_halt_pct=5.0,
        max_drawdown_halt_pct=10.0,
        max_simultaneous_positions=1,
        max_new_trades_per_day=3,
        max_spread_points=30.0,
        min_net_rr=2.0,
        max_slippage_points=10.0,
        news_blackout_enabled=True,
        require_stop_loss=True,
        require_take_profit=True,
        allowed_symbols=["EURUSD", "GBPUSD", "XAUUSD"],
    )


class RiskPolicy(RiskProfile):
    """Extended deterministic policy layered on top of canonical ``RiskProfile``.

    Preserves full compatibility with ``RiskProfile`` while adding strict anti-pattern
    controls (martingale, averaging down, grid averaging, SL widening) and runtime
    thresholds without mutating the shared schema definition.
    """

    martingale_enabled: bool = False
    averaging_down_enabled: bool = False
    grid_averaging_enabled: bool = False
    allow_sl_widening: bool = False

    min_free_margin_buffer_pct: float = Field(default=20.0, ge=0.0, le=100.0)
    max_open_risk_pct: float = Field(default=1.0, gt=0.0, le=100.0)
    max_correlated_positions: int = Field(default=1, ge=1)
    max_data_age_seconds: float = Field(default=300.0, gt=0.0)

    news_pre_minutes: int = Field(default=30, ge=0)
    news_post_minutes: int = Field(default=15, ge=0)
    news_min_impact: Literal["LOW", "MEDIUM", "HIGH"] = "HIGH"
    require_fresh_news_data: bool = True

    consecutive_loss_cooldown_threshold: int = Field(default=3, ge=1)
    consecutive_loss_cooldown_minutes: int = Field(default=60, ge=0)
    grid_spacing_points: float = Field(default=50.0, ge=0.0)

    require_symbol_in_allowlist: bool = True
    allow_cent_mode: bool = False
    allow_standard_mode: bool = False
    expected_slippage_points: float = Field(default=0.0, ge=0.0)
    default_expected_swap_days: float = Field(default=0.0, ge=0.0)

    @model_validator(mode="before")
    @classmethod
    def _sync_hard_risk_limit_alias(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        payload = dict(data)
        if "hard_risk_limit_pct" in payload:
            alias_val = payload.pop("hard_risk_limit_pct")
            if "hard_limit_pct" in payload and payload["hard_limit_pct"] != alias_val:
                raise ValueError(
                    "Conflicting hard_limit_pct and hard_risk_limit_pct supplied."
                )
            payload["hard_limit_pct"] = alias_val
        return payload

    @property
    def hard_risk_limit_pct(self) -> float:
        """Alias matching risk-policy terminology for ``hard_limit_pct``."""
        return self.hard_limit_pct

    @classmethod
    def from_profile(cls, profile: RiskProfile, **overrides: Any) -> RiskPolicy:
        """Upgrade a canonical ``RiskProfile`` into a ``RiskPolicy`` with safe defaults."""
        if isinstance(profile, cls) and not overrides:
            return profile
        base = profile.model_dump()
        base.update(overrides)
        return cls.model_validate(base)


class RiskAccountState(NexusSchema):
    """Runtime loss-tracking, cooldown, and trade-frequency counters for AEGIS."""

    daily_loss_pct: float = Field(default=0.0, ge=0.0)
    weekly_loss_pct: float = Field(default=0.0, ge=0.0)
    drawdown_pct: float = Field(default=0.0, ge=0.0)
    trades_today: int = Field(default=0, ge=0)
    consecutive_losses: int = Field(default=0, ge=0)
    last_loss_at_utc: datetime | None = None
    last_closed_trade_volume: float | None = Field(default=None, gt=0.0)
    last_closed_trade_pnl: float | None = None
    last_closed_symbol: str | None = None
    emergency_kill_switch: bool = False


class SignedRiskDecision(RiskDecision):
    """Canonical ``RiskDecision`` extended with tamper-evident HMAC approval binding."""

    symbol: str = ""
    side: OrderSide | None = None
    approval_signature: str = ""
    approval_token: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)

    @property
    def stop_loss(self) -> float | None:
        return self.effective_stop_loss

    @property
    def take_profit(self) -> float | None:
        return self.effective_take_profit

    def to_risk_decision(self) -> RiskDecision:
        """Convert to strict canonical ``RiskDecision`` schema (without extra fields)."""
        return RiskDecision(
            decision_id=self.decision_id,
            proposal_id=self.proposal_id,
            approved=self.approved,
            account_mode=self.account_mode,
            approved_volume=self.approved_volume,
            estimated_risk_usd=self.estimated_risk_usd,
            estimated_risk_pct=self.estimated_risk_pct,
            net_rr=self.net_rr,
            effective_stop_loss=self.effective_stop_loss,
            effective_take_profit=self.effective_take_profit,
            rejection_codes=list(self.rejection_codes),
            checks=[c.model_copy(deep=True) for c in self.checks],
            decided_by=self.decided_by,
            decided_at=self.decided_at,
        )


def _signing_payload_bytes(
    *,
    decision_id: str,
    proposal_id: str,
    approved: bool,
    account_mode: AccountMode | str,
    symbol: str,
    side: OrderSide | str | None,
    volume: float,
    sl: float | None,
    tp: float | None,
    decided_by: str,
    decided_at: datetime,
) -> bytes:
    mode_val = account_mode.value if isinstance(account_mode, AccountMode) else str(account_mode)
    side_val = side.value if isinstance(side, OrderSide) else (str(side).upper().strip() if side else "")
    payload = {
        "decision_id": decision_id,
        "proposal_id": proposal_id,
        "approved": bool(approved),
        "account_mode": mode_val.upper().strip(),
        "symbol": normalize_symbol(symbol),
        "side": side_val,
        "volume": _canonical_number(volume),
        "sl": _canonical_number(sl),
        "tp": _canonical_number(tp),
        "decided_by": decided_by,
        "decided_at": _ensure_utc(decided_at).isoformat(),
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _coerce_secret(secret: str | bytes) -> bytes:
    if isinstance(secret, bytes):
        key = secret
    elif isinstance(secret, str):
        key = secret.encode("utf-8")
    else:
        raise TypeError("signing secret must be str or bytes")
    if not key:
        raise ValueError("signing secret must not be empty")
    return key


def sign_decision(
    decision: RiskDecision,
    *,
    secret: str | bytes,
    symbol: str = "",
    side: OrderSide | str | None = None,
    volume: float | None = None,
    sl: float | None = None,
    tp: float | None = None,
) -> str:
    """Compute a tamper-evident HMAC-SHA256 approval signature binding decision fields."""
    key = _coerce_secret(secret)
    eff_symbol = symbol or getattr(decision, "symbol", "") or ""
    eff_side = side if side is not None else getattr(decision, "side", None)
    eff_volume = decision.approved_volume if volume is None else volume
    eff_sl = decision.effective_stop_loss if sl is None else sl
    eff_tp = decision.effective_take_profit if tp is None else tp

    raw = _signing_payload_bytes(
        decision_id=decision.decision_id,
        proposal_id=decision.proposal_id,
        approved=decision.approved,
        account_mode=decision.account_mode,
        symbol=eff_symbol,
        side=eff_side,
        volume=eff_volume,
        sl=eff_sl,
        tp=eff_tp,
        decided_by=decision.decided_by,
        decided_at=decision.decided_at,
    )
    return hmac.new(key, raw, hashlib.sha256).hexdigest()


def verify_decision_token(
    decision: RiskDecision,
    *,
    secret: str | bytes,
    token: str | None = None,
    proposal_id: str | None = None,
    volume: float | None = None,
    sl: float | None = None,
    tp: float | None = None,
    symbol: str | None = None,
    side: OrderSide | str | None = None,
    require_approved: bool = True,
) -> bool:
    """Verify HMAC-SHA256 authenticity and exact field binding of a ``RiskDecision``."""
    if require_approved and not decision.approved:
        return False

    try:
        key = _coerce_secret(secret)
    except (TypeError, ValueError):
        return False

    provided_token = token
    if not provided_token:
        meta = getattr(decision, "metadata", None) or {}
        provided_token = (
            getattr(decision, "approval_signature", "")
            or getattr(decision, "approval_token", "")
            or (meta.get("approval_signature", "") if isinstance(meta, dict) else "")
        )
    if not isinstance(provided_token, str) or not provided_token.strip():
        return False

    # Reject if caller-supplied expected order fields differ from the decision itself.
    if proposal_id is not None and proposal_id != decision.proposal_id:
        return False
    if volume is not None and not _numbers_equal(volume, decision.approved_volume):
        return False
    if sl is not None and not _numbers_equal(sl, decision.effective_stop_loss):
        return False
    if tp is not None and not _numbers_equal(tp, decision.effective_take_profit):
        return False

    dec_symbol = getattr(decision, "symbol", "") or ""
    if symbol is not None and dec_symbol and normalize_symbol(symbol) != normalize_symbol(dec_symbol):
        return False
    eff_symbol = symbol if symbol is not None else dec_symbol

    dec_side = getattr(decision, "side", None)
    if side is not None and dec_side is not None:
        s_in = side.value if isinstance(side, OrderSide) else str(side).upper().strip()
        s_dec = dec_side.value if isinstance(dec_side, OrderSide) else str(dec_side).upper().strip()
        if s_in != s_dec:
            return False
    eff_side = side if side is not None else dec_side

    eff_volume = decision.approved_volume if volume is None else volume
    eff_sl = decision.effective_stop_loss if sl is None else sl
    eff_tp = decision.effective_take_profit if tp is None else tp

    raw = _signing_payload_bytes(
        decision_id=decision.decision_id,
        proposal_id=decision.proposal_id,
        approved=decision.approved,
        account_mode=decision.account_mode,
        symbol=eff_symbol,
        side=eff_side,
        volume=eff_volume,
        sl=eff_sl,
        tp=eff_tp,
        decided_by=decision.decided_by,
        decided_at=decision.decided_at,
    )
    expected = hmac.new(key, raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, provided_token.strip())


class RiskEngine:
    """Agent C01 AEGIS — deterministic 18-check pre-trade risk gate."""

    def __init__(
        self,
        policy: RiskPolicy | RiskProfile | None = None,
        *,
        sizing_engine: PositionSizingEngine | None = None,
        sl_tp_engine: SLTPEngine | None = None,
        margin_cost_engine: MarginCostEngine | None = None,
        portfolio_engine: PortfolioEngine | None = None,
        economic_calendar: EconomicCalendarEngine | None = None,
        mode_guard: ModeGuard | None = None,
        signing_key: str | bytes | None = None,
    ) -> None:
        if policy is None:
            self.policy = RiskPolicy.from_profile(create_default_risk_profile())
        elif isinstance(policy, RiskPolicy):
            self.policy = policy
        else:
            self.policy = RiskPolicy.from_profile(policy)

        self.sizing_engine = sizing_engine or PositionSizingEngine()
        self.sl_tp_engine = sl_tp_engine or SLTPEngine()
        self.margin_cost_engine = margin_cost_engine or MarginCostEngine()
        self.portfolio_engine = portfolio_engine or PortfolioEngine()
        self.economic_calendar = economic_calendar
        self.mode_guard = mode_guard

        # Ephemeral CSPRNG key per instance unless caller injects a shared secret.
        self._signing_key: bytes = (
            _coerce_secret(signing_key) if signing_key is not None else secrets.token_bytes(32)
        )
        self._kill_switch_active: bool = False
        self._kill_switch_reason: str = ""
        self._kill_switch_triggered_by: str = ""

    @property
    def is_kill_switch_active(self) -> bool:
        return self._kill_switch_active

    def activate_kill_switch(self, reason: str, *, triggered_by: str = "SYSTEM") -> None:
        """Immediately halt all new risk approvals."""
        self._kill_switch_active = True
        self._kill_switch_reason = (reason or "Emergency halt activated").strip()
        self._kill_switch_triggered_by = (triggered_by or "SYSTEM").strip()

    def reset_kill_switch(self, *, authorized_by: str, confirmation_token: str) -> None:
        """Clear emergency kill switch only with explicit authorization and token."""
        if not authorized_by or not authorized_by.strip():
            raise ValueError("authorized_by is required to reset the emergency kill switch.")
        if not confirmation_token or not confirmation_token.strip():
            raise ValueError("confirmation_token is required to reset the emergency kill switch.")
        self._kill_switch_active = False
        self._kill_switch_reason = ""
        self._kill_switch_triggered_by = ""

    def sign_decision(
        self,
        decision: RiskDecision,
        *,
        symbol: str = "",
        side: OrderSide | str | None = None,
    ) -> str:
        """Sign a decision using this engine's private HMAC-SHA256 key."""
        return sign_decision(
            decision,
            secret=self._signing_key,
            symbol=symbol,
            side=side,
        )

    def verify_decision_token(
        self,
        decision: RiskDecision,
        *,
        token: str | None = None,
        proposal_id: str | None = None,
        volume: float | None = None,
        sl: float | None = None,
        tp: float | None = None,
        symbol: str | None = None,
        side: OrderSide | str | None = None,
        require_approved: bool = True,
    ) -> bool:
        """Verify that ``decision`` was signed by this RiskEngine and fields are untampered."""
        return verify_decision_token(
            decision,
            secret=self._signing_key,
            token=token,
            proposal_id=proposal_id,
            volume=volume,
            sl=sl,
            tp=tp,
            symbol=symbol,
            side=side,
            require_approved=require_approved,
        )

    def validate_sl_modification(
        self,
        side: OrderSide,
        old_sl: float | None,
        new_sl: float | None,
        *,
        current_price: float | None = None,
        spec: SymbolSpec | None = None,
        check_freeze_level: bool = False,
    ) -> SLModificationResult:
        """Validate SL modification under this engine's ``allow_sl_widening`` policy."""
        return self.sl_tp_engine.validate_sl_modification(
            side,
            old_sl,
            new_sl,
            allow_widening=self.policy.allow_sl_widening,
            current_price=current_price,
            spec=spec,
            check_freeze_level=check_freeze_level,
        )

    def evaluate_proposal(
        self,
        proposal: TradeProposal,
        account: AccountInfo,
        spec: SymbolSpec,
        snapshot: MarketSnapshot | None,
        *,
        open_positions: list[PositionInfo] | None = None,
        risk_state: RiskAccountState | None = None,
        news_result: NewsFilterResult | None = None,
        economic_calendar: EconomicCalendarEngine | None = None,
        broker: BrokerAdapter | None = None,
        mode_guard: ModeGuard | None = None,
        spec_map: dict[str, SymbolSpec] | None = None,
        now_utc: datetime | None = None,
        spread_points: float | None = None,
        slippage_points: float | None = None,
        commission_per_lot: float | None = None,
        holding_days: float | None = None,
        swap_allowance_usd: float | None = None,
        check_freeze_level: bool = False,
        emergency_kill_switch: bool = False,
        daily_loss_pct: float | None = None,
        weekly_loss_pct: float | None = None,
        drawdown_pct: float | None = None,
        trades_today: int | None = None,
        consecutive_losses: int | None = None,
        last_loss_at_utc: datetime | None = None,
        last_closed_trade_volume: float | None = None,
        last_closed_trade_pnl: float | None = None,
        last_closed_symbol: str | None = None,
        account_to_usd_rate: float | None = None,
    ) -> SignedRiskDecision:
        """Execute all 18 deterministic AEGIS checks and return a signed decision."""
        now = _ensure_utc(now_utc) if now_utc is not None else utc_now()
        policy = self.policy
        state = risk_state or RiskAccountState()
        guard = mode_guard if mode_guard is not None else self.mode_guard
        calendar = economic_calendar if economic_calendar is not None else self.economic_calendar
        positions = list(open_positions or [])
        active_positions = [p for p in positions if p.status == "OPEN"]

        eff_kill_switch = bool(self._kill_switch_active or state.emergency_kill_switch or emergency_kill_switch)
        eff_daily_loss = state.daily_loss_pct if daily_loss_pct is None else daily_loss_pct
        eff_weekly_loss = state.weekly_loss_pct if weekly_loss_pct is None else weekly_loss_pct
        eff_drawdown = state.drawdown_pct if drawdown_pct is None else drawdown_pct
        eff_trades_today = state.trades_today if trades_today is None else trades_today
        eff_consec_losses = state.consecutive_losses if consecutive_losses is None else consecutive_losses
        eff_last_loss_at = state.last_loss_at_utc if last_loss_at_utc is None else last_loss_at_utc
        eff_last_vol = state.last_closed_trade_volume if last_closed_trade_volume is None else last_closed_trade_volume
        eff_last_pnl = state.last_closed_trade_pnl if last_closed_trade_pnl is None else last_closed_trade_pnl
        eff_last_sym = state.last_closed_symbol if last_closed_symbol is None else last_closed_symbol

        eff_slippage = policy.expected_slippage_points if slippage_points is None else slippage_points
        eff_holding_days = policy.default_expected_swap_days if holding_days is None else holding_days
        eff_comm = spec.commission_per_lot_usd if commission_per_lot is None else commission_per_lot

        if snapshot is not None and spread_points is not None:
            eff_spread = max(snapshot.spread_points, spread_points)
        elif snapshot is not None:
            eff_spread = snapshot.spread_points
        elif spread_points is not None:
            eff_spread = spread_points
        else:
            eff_spread = spec.spread_typical_points

        checks: list[RiskCheckItem] = []
        rejection_codes: list[str] = []

        def record(
            check_name: str,
            passed: bool,
            actual: str | float | int | bool | None,
            threshold: str | float | int | bool | None,
            reason: str,
            codes: list[str] | None = None,
        ) -> None:
            checks.append(
                RiskCheckItem(
                    check_name=check_name,
                    passed=passed,
                    actual_value=actual,
                    threshold_value=threshold,
                    reason=reason,
                )
            )
            if not passed and codes:
                rejection_codes.extend(codes)

        # --- Check 1: Emergency kill switch inactive ---
        if eff_kill_switch:
            ks_reason = (
                f"Emergency kill switch active ({self._kill_switch_reason})"
                if self._kill_switch_active and self._kill_switch_reason
                else "Emergency kill switch active; all new entries blocked."
            )
            record("kill_switch_inactive", False, True, False, ks_reason, ["KILL_SWITCH_ACTIVE"])
        else:
            record("kill_switch_inactive", True, False, False, "Emergency kill switch inactive.")

        # --- Check 2: Account mode validation ---
        mode_codes: list[str] = []
        mode_reasons: list[str] = []
        if account.is_locked:
            mode_codes.append("ACCOUNT_LOCKED")
            mode_reasons.append(f"Account {account.account_id} is locked.")
        if account.mode != proposal.execution_mode:
            mode_codes.append("MODE_MISMATCH")
            mode_reasons.append(
                f"Proposal mode {proposal.execution_mode.value} != account mode {account.mode.value}."
            )
        if account.mode == AccountMode.CENT:
            unlocked = (not guard.is_cent_locked) if guard is not None else policy.allow_cent_mode
            if not unlocked:
                mode_codes.append("CENT_MODE_LOCKED")
                mode_reasons.append("CENT mode is locked; explicit ModeGuard/policy unlock required.")
        elif account.mode == AccountMode.STANDARD:
            unlocked = (not guard.is_standard_locked) if guard is not None else policy.allow_standard_mode
            if not unlocked:
                mode_codes.append("STANDARD_MODE_LOCKED")
                mode_reasons.append("STANDARD mode is locked; explicit ModeGuard/policy unlock required.")
        record(
            "account_mode_allowed",
            len(mode_codes) == 0,
            account.mode.value,
            "UNLOCKED_MATCHING_MODE",
            "; ".join(mode_reasons) if mode_reasons else f"Account mode {account.mode.value} permitted.",
            mode_codes,
        )

        # --- Check 3: Symbol trade permission enabled ---
        prop_sym_canon = normalize_symbol(proposal.symbol)
        spec_sym_canon = normalize_symbol(spec.symbol)
        allowlist_canon = {normalize_symbol(s) for s in policy.allowed_symbols}
        sym_codes: list[str] = []
        sym_reasons: list[str] = []
        if prop_sym_canon != spec_sym_canon:
            sym_codes.append("SYMBOL_SPEC_MISMATCH")
            sym_reasons.append(f"Proposal symbol {proposal.symbol} != spec symbol {spec.symbol}.")
        if not spec.tradeable:
            sym_codes.append("SYMBOL_NOT_TRADEABLE")
            sym_reasons.append(f"Broker symbol {spec.symbol} is disabled for trading.")
        if policy.require_symbol_in_allowlist and allowlist_canon and prop_sym_canon not in allowlist_canon:
            sym_codes.append("SYMBOL_NOT_ALLOWED")
            sym_reasons.append(
                f"Symbol {prop_sym_canon} is not in RiskProfile.allowed_symbols ({sorted(allowlist_canon)})."
            )
        record(
            "symbol_trade_permission",
            len(sym_codes) == 0,
            prop_sym_canon,
            ",".join(sorted(allowlist_canon)) if allowlist_canon else "ANY_TRADEABLE",
            "; ".join(sym_reasons) if sym_reasons else f"Symbol {prop_sym_canon} permitted and tradeable.",
            sym_codes,
        )

        # --- Check 4: Valid proposal fields & non-expired expiration_time ---
        prop_codes: list[str] = []
        prop_reasons: list[str] = []
        if not proposal.proposal_id.strip():
            prop_codes.append("INVALID_PROPOSAL_FIELDS")
            prop_reasons.append("proposal_id is empty.")
        if not proposal.strategy_id.strip():
            prop_codes.append("INVALID_PROPOSAL_FIELDS")
            prop_reasons.append("strategy_id is empty.")
        if not proposal.market_snapshot_id.strip():
            prop_codes.append("INVALID_PROPOSAL_FIELDS")
            prop_reasons.append("market_snapshot_id is empty.")
        if not proposal.invalidation_condition.strip():
            prop_codes.append("INVALID_PROPOSAL_FIELDS")
            prop_reasons.append("invalidation_condition is empty.")
        for fname, fval in (
            ("proposed_entry", proposal.proposed_entry),
            ("stop_loss", proposal.stop_loss),
            ("take_profit", proposal.take_profit),
            ("planned_rr", proposal.planned_rr),
        ):
            if not math.isfinite(fval) or fval <= 0.0:
                prop_codes.append("INVALID_PROPOSAL_FIELDS")
                prop_reasons.append(f"{fname} ({fval}) must be finite and > 0.")
        if not math.isfinite(proposal.estimated_costs) or proposal.estimated_costs < 0.0:
            prop_codes.append("INVALID_PROPOSAL_FIELDS")
            prop_reasons.append(f"estimated_costs ({proposal.estimated_costs}) must be finite and >= 0.")
        expiry_utc = _ensure_utc(proposal.expiration_time)
        if now > expiry_utc:
            prop_codes.append("PROPOSAL_EXPIRED")
            prop_reasons.append(
                f"Proposal expired at {expiry_utc.isoformat()} (evaluated at {now.isoformat()})."
            )
        record(
            "proposal_fields_and_expiry",
            len(prop_codes) == 0,
            expiry_utc.isoformat(),
            f">={now.isoformat()}",
            "; ".join(prop_reasons) if prop_reasons else "Proposal fields valid and not expired.",
            prop_codes,
        )

        # --- Check 5: Stale market data check ---
        stale_codes: list[str] = []
        stale_reason = ""
        snap_age_sec: float | None = None
        if snapshot is None:
            stale_codes.append("STALE_MARKET_DATA")
            stale_reason = "No market snapshot available to verify freshness."
        else:
            snap_ts = _ensure_utc(snapshot.timestamp_utc)
            snap_age_sec = round((now - snap_ts).total_seconds(), 3)
            if snapshot.is_stale:
                stale_codes.append("STALE_MARKET_DATA")
                stale_reason = f"Market snapshot {snapshot.snapshot_id} is flagged is_stale=True."
            elif snap_age_sec > policy.max_data_age_seconds:
                stale_codes.append("STALE_MARKET_DATA")
                stale_reason = (
                    f"Market snapshot age {snap_age_sec:.1f}s exceeds max_data_age_seconds "
                    f"{policy.max_data_age_seconds:.1f}s."
                )
            elif snap_age_sec < -60.0:
                stale_codes.append("STALE_MARKET_DATA")
                stale_reason = (
                    f"Market snapshot timestamp {snap_ts.isoformat()} is >60s in the future relative to {now.isoformat()}."
                )
            else:
                stale_reason = f"Market snapshot fresh (age {snap_age_sec:.1f}s)."
        record(
            "market_data_freshness",
            len(stale_codes) == 0,
            snap_age_sec,
            f"<={policy.max_data_age_seconds}s",
            stale_reason,
            stale_codes,
        )

        # --- Check 6: Missing market data check ---
        miss_codes: list[str] = []
        miss_reasons: list[str] = []
        if snapshot is None:
            miss_codes.append("MISSING_MARKET_DATA")
            miss_reasons.append("Market snapshot is None.")
        else:
            if normalize_symbol(snapshot.symbol) != prop_sym_canon:
                miss_codes.append("MISSING_MARKET_DATA")
                miss_reasons.append(f"Snapshot symbol {snapshot.symbol} != proposal symbol {proposal.symbol}.")
            if not (math.isfinite(snapshot.bid) and snapshot.bid > 0.0):
                miss_codes.append("MISSING_MARKET_DATA")
                miss_reasons.append(f"Invalid snapshot bid ({snapshot.bid}).")
            if not (math.isfinite(snapshot.ask) and snapshot.ask > 0.0):
                miss_codes.append("MISSING_MARKET_DATA")
                miss_reasons.append(f"Invalid snapshot ask ({snapshot.ask}).")
            if not (math.isfinite(snapshot.mid) and snapshot.mid > 0.0):
                miss_codes.append("MISSING_MARKET_DATA")
                miss_reasons.append(f"Invalid snapshot mid ({snapshot.mid}).")
            if math.isfinite(snapshot.bid) and math.isfinite(snapshot.ask) and snapshot.ask < snapshot.bid:
                miss_codes.append("MISSING_MARKET_DATA")
                miss_reasons.append(f"Crossed quote: ask ({snapshot.ask}) < bid ({snapshot.bid}).")
            if not (math.isfinite(snapshot.spread_points) and snapshot.spread_points >= 0.0):
                miss_codes.append("MISSING_MARKET_DATA")
                miss_reasons.append(f"Invalid snapshot spread_points ({snapshot.spread_points}).")
        record(
            "market_data_completeness",
            len(miss_codes) == 0,
            snapshot.snapshot_id if snapshot is not None else None,
            "VALID_SNAPSHOT",
            "; ".join(miss_reasons) if miss_reasons else "Market snapshot complete and valid.",
            miss_codes,
        )

        # --- Check 7: Spread filter (spike block) ---
        if not math.isfinite(eff_spread) or eff_spread < 0.0:
            record(
                "spread_filter",
                False,
                eff_spread,
                f"<={policy.max_spread_points}",
                f"Invalid spread value: {eff_spread}.",
                ["SPREAD_SPIKE_BLOCKED"],
            )
        elif eff_spread > policy.max_spread_points + 1e-9:
            record(
                "spread_filter",
                False,
                round(eff_spread, 4),
                f"<={policy.max_spread_points}",
                f"Spread spike blocked: {eff_spread:.2f} pts > ceiling {policy.max_spread_points:.2f} pts.",
                ["SPREAD_SPIKE_BLOCKED"],
            )
        else:
            record(
                "spread_filter",
                True,
                round(eff_spread, 4),
                f"<={policy.max_spread_points}",
                f"Spread {eff_spread:.2f} pts within ceiling {policy.max_spread_points:.2f} pts.",
            )

        # --- Check 8: News blackout & data freshness filter ---
        resolved_news: NewsFilterResult | None = news_result
        if not policy.news_blackout_enabled:
            record(
                "news_blackout_and_freshness",
                True,
                "DISABLED",
                "OPTIONAL",
                "News blackout filter disabled by policy.",
            )
        else:
            if resolved_news is None and calendar is not None:
                resolved_news = calendar.check_news_blackout(
                    proposal.symbol,
                    now,
                    pre_minutes=policy.news_pre_minutes,
                    post_minutes=policy.news_post_minutes,
                    min_impact=policy.news_min_impact,
                    require_fresh_data=policy.require_fresh_news_data,
                )
            if resolved_news is None:
                if policy.require_fresh_news_data:
                    record(
                        "news_blackout_and_freshness",
                        False,
                        "MISSING_CALENDAR",
                        "FRESH_CLEAR",
                        "News blackout enabled with require_fresh_news_data=True, "
                        "but no NewsFilterResult or EconomicCalendarEngine was provided.",
                        ["NEWS_DATA_MISSING"],
                    )
                else:
                    record(
                        "news_blackout_and_freshness",
                        True,
                        "UNAVAILABLE_ALLOWED",
                        "OPTIONAL",
                        "No calendar supplied and require_fresh_news_data=False.",
                    )
            else:
                news_codes: list[str] = []
                if policy.require_fresh_news_data and not resolved_news.data_fresh:
                    news_codes.append("NEWS_DATA_STALE")
                if not resolved_news.allowed:
                    if "STALE" in resolved_news.reason.upper() and "NEWS_DATA_STALE" not in news_codes:
                        news_codes.append("NEWS_DATA_STALE")
                    else:
                        news_codes.append("NEWS_BLACKOUT_ACTIVE")
                record(
                    "news_blackout_and_freshness",
                    len(news_codes) == 0,
                    resolved_news.allowed,
                    True,
                    resolved_news.reason,
                    list(dict.fromkeys(news_codes)),
                )

        # --- Sub-engine computations for Checks 9, 10, 11, 12, 14, 18 ---
        enforce_freeze = check_freeze_level or proposal.entry_type != "MARKET"
        cur_bid = snapshot.bid if snapshot is not None else None
        cur_ask = snapshot.ask if snapshot is not None else None

        sl_tp_result: SLTPValidationResult = self.sl_tp_engine.validate_sl_tp(
            side=proposal.side,
            entry_price=proposal.proposed_entry,
            stop_loss=proposal.stop_loss,
            take_profit=proposal.take_profit,
            spec=spec,
            min_net_rr=policy.min_net_rr,
            spread_points=max(0.0, eff_spread) if math.isfinite(eff_spread) else 0.0,
            commission_per_lot=eff_comm,
            slippage_points=eff_slippage,
            swap_allowance_usd=swap_allowance_usd,
            holding_days=eff_holding_days,
            volume=1.0,
            current_bid=cur_bid,
            current_ask=cur_ask,
            check_freeze_level=enforce_freeze,
            require_stop_loss=policy.require_stop_loss,
            require_take_profit=policy.require_take_profit,
            currency_denomination=account.currency,
            account_to_usd_rate=account_to_usd_rate,
        )

        # --- Check 9: Stop distance & freeze level validation ---
        stop_codes = [
            c
            for c in sl_tp_result.rejection_codes
            if c in {
                "INVALID_ENTRY_PRICE",
                "MISSING_STOP_LOSS",
                "MISSING_TAKE_PROFIT",
                "SIDE_INCONSISTENCY",
                "STOPS_LEVEL_VIOLATION",
                "FREEZE_LEVEL_VIOLATION",
            }
        ]
        stop_ok = len(stop_codes) == 0
        stop_reason = (
            "; ".join(r for r in sl_tp_result.reasons if "Net RR" not in r)
            if not stop_ok
            else (
                f"Stops valid: SL dist {sl_tp_result.sl_distance_points:.1f} pts, "
                f"TP dist {sl_tp_result.tp_distance_points:.1f} pts "
                f"(stops_level={spec.stops_level_points}, freeze_level={spec.freeze_level_points})."
            )
        )
        record(
            "stops_and_freeze_level",
            stop_ok,
            sl_tp_result.sl_distance_points,
            f">={spec.stops_level_points}pts",
            stop_reason,
            stop_codes,
        )

        # --- Check 10: Net Risk-to-Reward >= min_net_rr ---
        rr_ok = sl_tp_result.side_consistency_ok and sl_tp_result.net_rr + 1e-12 >= policy.min_net_rr
        rr_reason = (
            f"Net RR {sl_tp_result.net_rr:.3f} (gross {sl_tp_result.gross_rr:.3f} after "
            f"${sl_tp_result.total_cost_usd:.4f}/lot costs) "
            f"{'>=' if rr_ok else '<'} min_net_rr {policy.min_net_rr:.2f}."
        )
        record(
            "net_risk_reward",
            rr_ok,
            sl_tp_result.net_rr,
            f">={policy.min_net_rr}",
            rr_reason,
            [] if rr_ok else ["INSUFFICIENT_NET_RR"],
        )

        # --- Check 11: Position sizing & volume_min vs risk budget / hard limit ---
        swap_per_lot_for_sizing = (
            swap_allowance_usd
            if swap_allowance_usd is not None
            else float(sl_tp_result.details.get("swap_allowance_usd", 0.0))
        )
        sizing: PositionSizeResult = self.sizing_engine.calculate_size(
            equity=account.equity,
            spec=spec,
            entry_price=proposal.proposed_entry,
            stop_loss=proposal.stop_loss,
            risk_pct=policy.risk_per_trade_pct,
            currency_denomination=account.currency,
            side=proposal.side,
            spread_points=max(0.0, eff_spread) if math.isfinite(eff_spread) else 0.0,
            commission_per_lot=eff_comm,
            slippage_points=eff_slippage,
            swap_allowance_per_lot_usd=swap_per_lot_for_sizing,
            hard_limit_pct=policy.hard_limit_pct,
            broker=broker,
            free_margin=account.free_margin,
            account_to_usd_rate=account_to_usd_rate,
        )
        sizing_codes: list[str] = []
        sizing_ok = sizing.approved and sizing.volume > 0.0
        if not sizing_ok:
            if "VOLUME_MIN_EXCEEDS_RISK_BUDGET" in sizing.reason:
                sizing_codes.append("VOLUME_MIN_EXCEEDS_RISK")
            if sizing.risk_pct_actual > policy.hard_limit_pct + 1e-12:
                sizing_codes.append("HARD_RISK_LIMIT_EXCEEDED")
            if not sizing_codes:
                sizing_codes.append("POSITION_SIZING_REJECTED")
        elif sizing.risk_pct_actual > policy.hard_limit_pct + 1e-12:
            sizing_ok = False
            sizing_codes.append("HARD_RISK_LIMIT_EXCEEDED")
        elif sizing.volume < spec.volume_min - 1e-12 or sizing.volume > spec.volume_max + 1e-12:
            sizing_ok = False
            sizing_codes.append("VOLUME_OUT_OF_BOUNDS")

        record(
            "position_sizing_and_hard_limit",
            sizing_ok,
            sizing.volume if sizing_ok else sizing.risk_pct_actual,
            f"<={policy.hard_limit_pct}% (budget {policy.risk_per_trade_pct}%)",
            sizing.reason,
            sizing_codes,
        )

        # --- Check 12: Margin & free margin buffer validation ---
        diag_volume = sizing.volume if sizing_ok and sizing.volume > 0.0 else spec.volume_min
        margin_result: MarginCostCheckResult = self.margin_cost_engine.evaluate(
            spec=spec,
            side=proposal.side,
            volume=diag_volume,
            entry_price=proposal.proposed_entry,
            equity=account.equity,
            free_margin=account.free_margin,
            leverage=account.leverage,
            spread_points=max(0.0, eff_spread) if math.isfinite(eff_spread) else 0.0,
            max_spread_points=policy.max_spread_points,
            min_free_margin_buffer_pct=policy.min_free_margin_buffer_pct,
            commission_per_lot=eff_comm,
            slippage_points=eff_slippage,
            holding_days=eff_holding_days,
            swap_allowance_usd=swap_allowance_usd if swap_allowance_usd is not None else None,
            stop_loss=proposal.stop_loss,
            take_profit=proposal.take_profit,
            current_bid=cur_bid,
            current_ask=cur_ask,
            order_type=proposal.entry_type,
            check_freeze_level=enforce_freeze,
            currency_denomination=account.currency,
            account_to_usd_rate=account_to_usd_rate,
            broker=broker,
        )
        margin_codes = [
            c
            for c in margin_result.rejection_codes
            if c in {"INVALID_EQUITY", "INVALID_VOLUME", "INSUFFICIENT_FREE_MARGIN", "FREE_MARGIN_BUFFER_BREACH"}
        ]
        margin_ok = len(margin_codes) == 0
        margin_reason = (
            "; ".join(
                r
                for r in margin_result.reasons
                if "margin" in r.lower() or "equity" in r.lower() or "volume" in r.lower()
            )
            if not margin_ok
            else (
                f"Margin OK: required ${margin_result.required_margin_usd:.4f}, "
                f"free after ${margin_result.free_margin_after_usd:.4f} "
                f"({margin_result.free_margin_buffer_pct:.2f}% >= {policy.min_free_margin_buffer_pct:.2f}% buffer)"
                + (" [evaluated at volume_min diagnostic]" if not sizing_ok else ".")
            )
        )
        record(
            "margin_and_free_buffer",
            margin_ok,
            margin_result.free_margin_buffer_pct,
            f">={policy.min_free_margin_buffer_pct}%",
            margin_reason,
            margin_codes,
        )

        # --- Check 13: Maximum simultaneous positions limit ---
        open_count = len(active_positions)
        pos_limit_ok = open_count < policy.max_simultaneous_positions
        record(
            "max_simultaneous_positions",
            pos_limit_ok,
            open_count,
            f"<{policy.max_simultaneous_positions}",
            (
                f"Open positions ({open_count}) within limit (< {policy.max_simultaneous_positions})."
                if pos_limit_ok
                else f"Max simultaneous positions reached ({open_count} >= {policy.max_simultaneous_positions})."
            ),
            [] if pos_limit_ok else ["MAX_POSITIONS_REACHED"],
        )

        # --- Check 14: Maximum exposure & correlation check ---
        proposed_risk_for_portfolio = sizing.actual_risk_usd if sizing_ok else 0.0
        portfolio_result: PortfolioCheckResult = self.portfolio_engine.evaluate_portfolio(
            symbol=proposal.symbol,
            side=proposal.side,
            entry_price=proposal.proposed_entry,
            volume=diag_volume,
            proposed_risk_usd=proposed_risk_for_portfolio,
            equity=account.equity,
            open_positions=active_positions,
            spec=spec,
            spec_map=spec_map,
            max_open_risk_pct=policy.max_open_risk_pct,
            max_correlated_positions=policy.max_correlated_positions,
            martingale_enabled=policy.martingale_enabled,
            averaging_down_enabled=policy.averaging_down_enabled,
            grid_averaging_enabled=policy.grid_averaging_enabled,
            grid_spacing_points=policy.grid_spacing_points,
            last_closed_trade_volume=eff_last_vol,
            last_closed_trade_pnl=eff_last_pnl,
            last_closed_symbol=eff_last_sym,
            currency_denomination=account.currency,
            account_to_usd_rate=account_to_usd_rate,
        )
        exposure_codes = [
            c
            for c in portfolio_result.rejection_codes
            if c in {"UNPROTECTED_OPEN_POSITION", "OPEN_RISK_LIMIT_EXCEEDED", "CORRELATION_LIMIT_EXCEEDED"}
        ]
        exposure_ok = len(exposure_codes) == 0
        exposure_reason = (
            "; ".join(
                r
                for r in portfolio_result.reasons
                if any(k in r.lower() for k in ("unprotected", "aggregate open risk", "overlaps directionally"))
            )
            if not exposure_ok
            else (
                f"Exposure OK: projected open risk {portfolio_result.projected_total_risk_pct:.3f}% "
                f"<= {policy.max_open_risk_pct:.2f}%, correlated={len(portfolio_result.correlated_positions)}."
            )
        )
        record(
            "portfolio_exposure_and_correlation",
            exposure_ok,
            portfolio_result.projected_total_risk_pct,
            f"<={policy.max_open_risk_pct}%",
            exposure_reason,
            exposure_codes,
        )

        # --- Check 15: Daily loss halt (halt policy, not gap guarantee) ---
        daily_valid = math.isfinite(eff_daily_loss) and eff_daily_loss >= 0.0
        daily_ok = daily_valid and eff_daily_loss < policy.daily_loss_halt_pct
        record(
            "daily_loss_halt",
            daily_ok,
            eff_daily_loss,
            f"<{policy.daily_loss_halt_pct}%",
            (
                f"Daily loss {eff_daily_loss:.2f}% below halt threshold {policy.daily_loss_halt_pct:.2f}%."
                if daily_ok
                else f"DAILY_LOSS_HALT triggered: {eff_daily_loss:.2f}% >= {policy.daily_loss_halt_pct:.2f}% "
                f"(halt policy; not a guarantee against market gaps)."
            ),
            [] if daily_ok else ["DAILY_LOSS_HALT"],
        )

        # --- Check 16: Weekly loss halt (halt policy, not gap guarantee) ---
        weekly_valid = math.isfinite(eff_weekly_loss) and eff_weekly_loss >= 0.0
        weekly_ok = weekly_valid and eff_weekly_loss < policy.weekly_loss_halt_pct
        record(
            "weekly_loss_halt",
            weekly_ok,
            eff_weekly_loss,
            f"<{policy.weekly_loss_halt_pct}%",
            (
                f"Weekly loss {eff_weekly_loss:.2f}% below halt threshold {policy.weekly_loss_halt_pct:.2f}%."
                if weekly_ok
                else f"WEEKLY_LOSS_HALT triggered: {eff_weekly_loss:.2f}% >= {policy.weekly_loss_halt_pct:.2f}% "
                f"(halt policy; not a guarantee against market gaps)."
            ),
            [] if weekly_ok else ["WEEKLY_LOSS_HALT"],
        )

        # --- Check 17: Maximum drawdown halt (halt policy, not gap guarantee) ---
        dd_valid = math.isfinite(eff_drawdown) and eff_drawdown >= 0.0
        dd_ok = dd_valid and eff_drawdown < policy.max_drawdown_halt_pct
        record(
            "max_drawdown_halt",
            dd_ok,
            eff_drawdown,
            f"<{policy.max_drawdown_halt_pct}%",
            (
                f"Drawdown {eff_drawdown:.2f}% below halt threshold {policy.max_drawdown_halt_pct:.2f}%."
                if dd_ok
                else f"MAX_DRAWDOWN_HALT triggered: {eff_drawdown:.2f}% >= {policy.max_drawdown_halt_pct:.2f}% "
                f"(halt policy; not a guarantee against market gaps)."
            ),
            [] if dd_ok else ["MAX_DRAWDOWN_HALT"],
        )

        # --- Check 18: Trade frequency, consecutive-loss cooldown & anti-martingale/averaging/grid ---
        c18_codes: list[str] = []
        c18_reasons: list[str] = []
        if eff_trades_today >= policy.max_new_trades_per_day:
            c18_codes.append("MAX_TRADES_PER_DAY_REACHED")
            c18_reasons.append(
                f"Daily trade limit reached ({eff_trades_today} >= {policy.max_new_trades_per_day})."
            )

        if (
            eff_consec_losses >= policy.consecutive_loss_cooldown_threshold
            and policy.consecutive_loss_cooldown_minutes > 0
        ):
            if eff_last_loss_at is None:
                c18_codes.append("CONSECUTIVE_LOSS_COOLDOWN")
                c18_reasons.append(
                    f"Consecutive loss cooldown active ({eff_consec_losses} losses >= "
                    f"threshold {policy.consecutive_loss_cooldown_threshold}; last_loss_at_utc missing)."
                )
            else:
                elapsed_min = (now - _ensure_utc(eff_last_loss_at)).total_seconds() / 60.0
                if elapsed_min < policy.consecutive_loss_cooldown_minutes:
                    c18_codes.append("CONSECUTIVE_LOSS_COOLDOWN")
                    c18_reasons.append(
                        f"Consecutive loss cooldown active ({eff_consec_losses} losses; "
                        f"{elapsed_min:.1f}m < {policy.consecutive_loss_cooldown_minutes}m)."
                    )

        anti_codes = [
            c
            for c in portfolio_result.rejection_codes
            if c in {"MARTINGALE_FORBIDDEN", "AVERAGING_DOWN_FORBIDDEN", "GRID_AVERAGING_FORBIDDEN"}
        ]
        if anti_codes:
            c18_codes.extend(anti_codes)
            for reason in portfolio_result.reasons:
                if any(
                    k in reason.lower()
                    for k in ("prior losing trade", "increasing volume", "adding ", "clusters within", "stacking a")
                ):
                    c18_reasons.append(reason)

        record(
            "frequency_cooldown_and_anti_patterns",
            len(c18_codes) == 0,
            f"trades={eff_trades_today},consec_losses={eff_consec_losses},flags={portfolio_result.anti_pattern_flags}",
            f"trades<{policy.max_new_trades_per_day},no_forbidden_patterns",
            "; ".join(c18_reasons) if c18_reasons else "Trade frequency, cooldown, and anti-pattern checks passed.",
            list(dict.fromkeys(c18_codes)),
        )

        # Final deterministic verdict
        approved = all(item.passed for item in checks) and sizing.approved and sizing.volume > 0.0
        unique_rejections = list(dict.fromkeys(rejection_codes))
        decision_id = f"risk_{uuid.uuid4().hex[:16]}"

        metadata: dict[str, Any] = {
            "symbol": prop_sym_canon,
            "side": proposal.side.value,
            "entry_price": proposal.proposed_entry,
            "slippage_points_used": eff_slippage,
            "spread_points_used": round(eff_spread, 4) if math.isfinite(eff_spread) else None,
            "loss_limit_disclaimer": (
                "Daily/weekly/drawdown thresholds are halt policies, not guarantees against market gaps."
            ),
            "position_sizing": sizing.model_dump(mode="json"),
            "sl_tp": sl_tp_result.model_dump(mode="json"),
            "margin_cost": margin_result.model_dump(mode="json"),
            "portfolio": portfolio_result.model_dump(mode="json"),
            "checks_total": len(checks),
            "checks_passed": sum(1 for c in checks if c.passed),
        }

        decision = SignedRiskDecision(
            decision_id=decision_id,
            proposal_id=proposal.proposal_id,
            approved=approved,
            account_mode=account.mode,
            approved_volume=sizing.volume if approved else 0.0,
            estimated_risk_usd=sizing.actual_risk_usd if approved else 0.0,
            estimated_risk_pct=sizing.risk_pct_actual if approved else 0.0,
            net_rr=sl_tp_result.net_rr if sl_tp_result.side_consistency_ok else None,
            effective_stop_loss=proposal.stop_loss if approved else None,
            effective_take_profit=proposal.take_profit if approved else None,
            rejection_codes=[] if approved else unique_rejections,
            checks=checks,
            decided_by="AEGIS",
            decided_at=now,
            symbol=prop_sym_canon,
            side=proposal.side,
            metadata=metadata,
        )

        if approved:
            signature = self.sign_decision(
                decision,
                symbol=prop_sym_canon,
                side=proposal.side,
            )
            decision.approval_signature = signature
            decision.approval_token = signature
            decision.metadata["approval_signature"] = signature
            decision.metadata["signature_algorithm"] = "HMAC-SHA256"

        return decision

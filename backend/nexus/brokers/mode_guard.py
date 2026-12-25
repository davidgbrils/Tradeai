"""Strict 4-mode isolation guard protecting BACKTEST, DEMO, CENT, and STANDARD execution."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from nexus.brokers.base import (
    AccountModeMismatchError,
    BrokerAdapter,
    BrokerSafetyViolation,
    BrokerTradeMode,
    ModeLockedError,
)
from nexus.brokers.simulated import SimulatedBrokerAdapter
from nexus.config import NexusSettings, get_settings
from nexus.schemas.common import AccountMode
from nexus.schemas.market import SymbolSpec
from nexus.schemas.trading import AccountInfo, OrderRequest


@dataclass(frozen=True)
class PromotionGateStatus:
    """Result of quantitative promotion gates required before unlocking live modes."""

    passed: bool
    gate_id: str = ""
    min_demo_trades: int = 30
    actual_demo_trades: int = 0
    max_drawdown_ok: bool = False
    expectancy_ok: bool = False
    verified_by: str = ""
    reason: str = ""


@dataclass(frozen=True)
class CentBrokerConfig:
    """Explicit broker-verified contract profile for a live CENT account.

    Account labels or currency tickers (e.g. ``USC``) are NEVER accepted as
    sufficient proof of cent-scale risk sizing on their own.
    """

    broker_name: str
    cent_verified: bool = False
    expected_contract_size: float | None = None
    expected_base_currency: str | None = None
    expected_profit_currency: str | None = None
    max_volume_min: float = 0.01
    require_real_trade_mode: bool = True


@dataclass(frozen=True)
class CentSpecValidationResult:
    """Structured outcome of validating a cent-account contract specification."""

    valid: bool
    reasons: tuple[str, ...] = ()
    checked_fields: dict[str, Any] = field(default_factory=dict)


def _extract_trade_mode(account_info: AccountInfo | Any) -> str | None:
    raw = getattr(account_info, "trade_mode", None)
    if raw is None:
        return None
    value = raw.value if isinstance(raw, BrokerTradeMode) else str(raw)
    return value.upper().strip()


def validate_cent_account_spec(
    spec: SymbolSpec,
    account_info: AccountInfo | Any,
    broker_config: CentBrokerConfig | None = None,
) -> CentSpecValidationResult:
    """Validate that a symbol/account truly enforces cent-sized contract economics.

    Deliberately checks ``contract_size``, ``currency_base`` (``base_currency``),
    ``currency_profit`` (``quote_currency``), ``volume_min``, and explicit
    ``broker_config`` verification rather than trusting account name or currency
    strings alone.
    """
    reasons: list[str] = []
    asset_class = spec.asset_class.upper().strip()
    base_ccy = (getattr(spec, "base_currency", "") or getattr(spec, "currency_base", "")).upper().strip()
    profit_ccy = (getattr(spec, "quote_currency", "") or getattr(spec, "currency_profit", "")).upper().strip()
    trade_mode = _extract_trade_mode(account_info)

    checked = {
        "symbol": spec.symbol,
        "asset_class": asset_class,
        "contract_size": spec.contract_size,
        "currency_base": base_ccy,
        "currency_profit": profit_ccy,
        "volume_min": spec.volume_min,
        "trade_mode": trade_mode,
        "broker_config_present": broker_config is not None,
        "broker_cent_verified": broker_config.cent_verified if broker_config else False,
    }

    if broker_config is None or not broker_config.cent_verified:
        reasons.append(
            "Explicit verified CentBrokerConfig is required; account name or currency string alone is insufficient."
        )

    if not base_ccy or not profit_ccy:
        reasons.append("Symbol spec must declare non-empty base_currency and quote_currency.")

    # Verify contract_size is genuinely cent-scale rather than standard contract sizing.
    if broker_config is not None and broker_config.expected_contract_size is not None:
        if abs(spec.contract_size - broker_config.expected_contract_size) > 1e-6:
            reasons.append(
                f"contract_size ({spec.contract_size}) does not match expected cent contract_size "
                f"({broker_config.expected_contract_size})."
            )
    else:
        if asset_class == "FOREX" and spec.contract_size > 1_000.0:
            reasons.append(
                f"FOREX contract_size ({spec.contract_size}) exceeds cent-scale limit (<= 1000.0)."
            )
        elif asset_class == "METAL" and spec.contract_size > 10.0:
            reasons.append(
                f"METAL contract_size ({spec.contract_size}) exceeds cent-scale limit (<= 10.0)."
            )

    if broker_config is not None:
        if broker_config.expected_base_currency and base_ccy != broker_config.expected_base_currency.upper():
            reasons.append(
                f"currency_base ({base_ccy}) does not match broker config ({broker_config.expected_base_currency})."
            )
        if broker_config.expected_profit_currency and profit_ccy != broker_config.expected_profit_currency.upper():
            reasons.append(
                f"currency_profit ({profit_ccy}) does not match broker config ({broker_config.expected_profit_currency})."
            )
        if spec.volume_min > broker_config.max_volume_min + 1e-12:
            reasons.append(
                f"volume_min ({spec.volume_min}) exceeds configured cent max_volume_min ({broker_config.max_volume_min})."
            )
        if broker_config.require_real_trade_mode and trade_mode != BrokerTradeMode.REAL.value:
            reasons.append(
                f"Verified live cent broker requires REAL trade_mode, got {trade_mode or 'UNKNOWN'}."
            )
    else:
        if spec.volume_min > 0.01 + 1e-12:
            reasons.append(f"volume_min ({spec.volume_min}) exceeds safe cent default (<= 0.01).")

    if trade_mode == BrokerTradeMode.CONTEST.value:
        reasons.append("CONTEST accounts are prohibited for CENT mode.")

    return CentSpecValidationResult(valid=(len(reasons) == 0), reasons=tuple(reasons), checked_fields=checked)


class ModeGuard:
    """Enforces strict isolation across BACKTEST, DEMO, CENT, and STANDARD modes.

    ``CENT`` and ``STANDARD`` are locked by default. Mode transitions never occur
    automatically and require explicit human-driven calls to ``switch_mode()``.
    """

    def __init__(
        self,
        *,
        initial_mode: AccountMode = AccountMode.BACKTEST,
        settings: NexusSettings | None = None,
        allow_live_cent: bool | None = None,
        allow_live_standard: bool | None = None,
        min_standard_capital_usd: float = 500.0,
    ) -> None:
        cfg = settings or get_settings()
        self._current_mode: AccountMode = initial_mode
        self._allow_live_cent: bool = (
            cfg.ALLOW_LIVE_CENT if allow_live_cent is None else bool(allow_live_cent)
        )
        self._allow_live_standard: bool = (
            cfg.ALLOW_LIVE_STANDARD if allow_live_standard is None else bool(allow_live_standard)
        )
        self._min_standard_capital_usd = float(min_standard_capital_usd)

        # Safe default lock check when constructing directly in live modes.
        if initial_mode == AccountMode.CENT and not self._allow_live_cent:
            raise ModeLockedError(
                "CENT mode is locked by default. Set ALLOW_LIVE_CENT=true and complete all unlock gates.",
                error_code="CENT_LOCKED",
            )
        if initial_mode == AccountMode.STANDARD and not self._allow_live_standard:
            raise ModeLockedError(
                "STANDARD mode is locked by default. Set ALLOW_LIVE_STANDARD=true and complete all unlock gates.",
                error_code="STANDARD_LOCKED",
            )

    @property
    def current_mode(self) -> AccountMode:
        return self._current_mode

    @property
    def is_cent_locked(self) -> bool:
        return not self._allow_live_cent

    @property
    def is_standard_locked(self) -> bool:
        return not self._allow_live_standard

    def validate_backtest(self, broker: BrokerAdapter) -> None:
        """Ensure BACKTEST exclusively uses SimulatedBrokerAdapter."""
        if not isinstance(broker, SimulatedBrokerAdapter) or not broker.is_simulated or broker.capabilities.supports_live_trading:
            raise BrokerSafetyViolation(
                f"BACKTEST mode strictly permits SimulatedBrokerAdapter only; rejected {type(broker).__name__}.",
                error_code="BACKTEST_NON_SIMULATED_BROKER",
            )

    def validate_demo(self, account_info: AccountInfo | Any) -> None:
        """Ensure DEMO mode is strictly attached to a broker-reported DEMO account."""
        trade_mode = _extract_trade_mode(account_info)
        if trade_mode != BrokerTradeMode.DEMO.value:
            raise AccountModeMismatchError(
                f"DEMO mode requires account trade_mode=DEMO; rejected trade_mode={trade_mode or 'UNVERIFIED'}.",
                error_code="DEMO_TRADE_MODE_MISMATCH",
                details={"actual_trade_mode": trade_mode},
            )

    def validate_cent(
        self,
        *,
        account_info: AccountInfo | Any,
        symbol_spec: SymbolSpec | None,
        broker_config: CentBrokerConfig | None = None,
        human_approved: bool = False,
        human_approval_token: str | None = None,
        promotion_gate: PromotionGateStatus | None = None,
    ) -> CentSpecValidationResult:
        """Verify all locks, human approval, promotion gate, and contract specs for CENT mode."""
        if not self._allow_live_cent:
            raise ModeLockedError(
                "CENT mode is locked by default. Explicit unlock configuration is required.",
                error_code="CENT_LOCKED",
            )
        if not human_approved or not (human_approval_token and human_approval_token.strip()):
            raise ModeLockedError(
                "CENT mode requires explicit human approval flag and non-empty approval token.",
                error_code="CENT_HUMAN_APPROVAL_REQUIRED",
            )
        if promotion_gate is None or not promotion_gate.passed:
            reason = promotion_gate.reason if promotion_gate else "No promotion gate verification supplied."
            raise ModeLockedError(
                f"CENT mode promotion gate not passed: {reason}",
                error_code="CENT_PROMOTION_GATE_FAILED",
            )
        if symbol_spec is None:
            raise BrokerSafetyViolation(
                "CENT mode requires SymbolSpec for contract-spec verification.",
                error_code="CENT_SPEC_REQUIRED",
            )
        result = validate_cent_account_spec(symbol_spec, account_info, broker_config=broker_config)
        if not result.valid:
            raise BrokerSafetyViolation(
                f"CENT contract-spec validation failed: {'; '.join(result.reasons)}",
                error_code="CENT_SPEC_INVALID",
                details={"reasons": list(result.reasons), "checked_fields": result.checked_fields},
            )
        return result

    def validate_standard(
        self,
        *,
        account_info: AccountInfo | Any,
        human_approved: bool = False,
        human_approval_token: str | None = None,
        account_verified: bool = False,
        promotion_gate: PromotionGateStatus | None = None,
    ) -> None:
        """Verify locks, human approval, account verification, minimum capital, and gate for STANDARD mode."""
        if not self._allow_live_standard:
            raise ModeLockedError(
                "STANDARD mode is locked by default. Explicit unlock configuration is required.",
                error_code="STANDARD_LOCKED",
            )
        if not human_approved or not (human_approval_token and human_approval_token.strip()):
            raise ModeLockedError(
                "STANDARD mode requires explicit human approval flag and non-empty approval token.",
                error_code="STANDARD_HUMAN_APPROVAL_REQUIRED",
            )
        if not account_verified:
            raise ModeLockedError(
                "STANDARD mode requires verified account ownership and broker status.",
                error_code="STANDARD_ACCOUNT_UNVERIFIED",
            )
        trade_mode = _extract_trade_mode(account_info)
        if trade_mode != BrokerTradeMode.REAL.value:
            raise AccountModeMismatchError(
                f"STANDARD mode requires trade_mode=REAL; rejected trade_mode={trade_mode or 'UNVERIFIED'}.",
                error_code="STANDARD_TRADE_MODE_MISMATCH",
            )
        equity = float(getattr(account_info, "equity", 0.0))
        if equity < self._min_standard_capital_usd:
            raise BrokerSafetyViolation(
                f"STANDARD mode requires equity >= ${self._min_standard_capital_usd:.2f}; actual equity is ${equity:.2f}.",
                error_code="STANDARD_CAPITAL_INSUFFICIENT",
                details={"equity": equity, "minimum_capital_usd": self._min_standard_capital_usd},
            )
        if promotion_gate is None or not promotion_gate.passed:
            reason = promotion_gate.reason if promotion_gate else "No promotion gate verification supplied."
            raise ModeLockedError(
                f"STANDARD mode promotion gate not passed: {reason}",
                error_code="STANDARD_PROMOTION_GATE_FAILED",
            )

    def authorize_order(
        self,
        *,
        broker: BrokerAdapter,
        account_info: AccountInfo | Any,
        request: OrderRequest,
        symbol_spec: SymbolSpec | None = None,
        broker_config: CentBrokerConfig | None = None,
        human_approved: bool = False,
        human_approval_token: str | None = None,
        account_verified: bool = False,
        promotion_gate: PromotionGateStatus | None = None,
    ) -> None:
        """Authorize an order_send against active mode rules; never switches modes automatically."""
        if request.account_mode != self._current_mode:
            raise AccountModeMismatchError(
                f"Order request mode {request.account_mode.value} does not match active mode {self._current_mode.value}.",
                error_code="ORDER_MODE_MISMATCH",
            )

        if self._current_mode == AccountMode.BACKTEST:
            self.validate_backtest(broker)
        elif self._current_mode == AccountMode.DEMO:
            self.validate_demo(account_info)
        elif self._current_mode == AccountMode.CENT:
            self.validate_cent(
                account_info=account_info,
                symbol_spec=symbol_spec,
                broker_config=broker_config,
                human_approved=human_approved,
                human_approval_token=human_approval_token,
                promotion_gate=promotion_gate,
            )
        elif self._current_mode == AccountMode.STANDARD:
            self.validate_standard(
                account_info=account_info,
                human_approved=human_approved,
                human_approval_token=human_approval_token,
                account_verified=account_verified,
                promotion_gate=promotion_gate,
            )

    def switch_mode(
        self,
        target_mode: AccountMode,
        *,
        broker: BrokerAdapter,
        account_info: AccountInfo | Any,
        requested_by: str,
        human_approved: bool = False,
        human_approval_token: str | None = None,
        account_verified: bool = False,
        symbol_spec: SymbolSpec | None = None,
        broker_config: CentBrokerConfig | None = None,
        promotion_gate: PromotionGateStatus | None = None,
    ) -> AccountMode:
        """Explicitly switch active execution mode after full validation.

        Never called automatically. Keeps the previous mode unchanged if any check fails.
        """
        if not requested_by or not requested_by.strip():
            raise BrokerSafetyViolation(
                "switch_mode requires an explicit non-empty requested_by actor.",
                error_code="EXPLICIT_ACTOR_REQUIRED",
            )
        if target_mode == AccountMode.BACKTEST:
            self.validate_backtest(broker)
        elif target_mode == AccountMode.DEMO:
            self.validate_demo(account_info)
        elif target_mode == AccountMode.CENT:
            self.validate_cent(
                account_info=account_info,
                symbol_spec=symbol_spec,
                broker_config=broker_config,
                human_approved=human_approved,
                human_approval_token=human_approval_token,
                promotion_gate=promotion_gate,
            )
        elif target_mode == AccountMode.STANDARD:
            self.validate_standard(
                account_info=account_info,
                human_approved=human_approved,
                human_approval_token=human_approval_token,
                account_verified=account_verified,
                promotion_gate=promotion_gate,
            )
        self._current_mode = target_mode
        return self._current_mode

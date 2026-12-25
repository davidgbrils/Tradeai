"""Deterministic position sizing engine (Agent C02 SCALE).

Uses ``Decimal`` arithmetic to floor volumes strictly to ``spec.volume_step``
without floating-point overshoot. If ``spec.volume_min`` loss (including spread,
commission, and slippage) exceeds the risk budget, this engine returns
``approved=False, action="NO_TRADE", volume=0.0`` and never narrows stop-loss
distance artificially to fit a minimum lot size.
"""

from __future__ import annotations

import math
from decimal import Decimal, InvalidOperation, ROUND_FLOOR
from typing import TYPE_CHECKING, Any

from pydantic import Field

from nexus.schemas.common import NexusSchema, OrderSide
from nexus.schemas.market import SymbolSpec

if TYPE_CHECKING:
    from nexus.brokers.base import BrokerAdapter


_ZERO = Decimal("0")
_ONE = Decimal("1")
_HUNDRED = Decimal("100")


def _to_decimal(value: float | int | str | Decimal, *, name: str) -> Decimal:
    """Convert a numeric value to a finite ``Decimal`` without binary-float drift."""
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f"Invalid numeric value for {name}: {value!r}") from exc
    if not dec.is_finite():
        raise ValueError(f"Non-finite numeric value for {name}: {value!r}")
    return dec


def currency_to_usd_factor(
    currency_denomination: str,
    *,
    account_to_usd_rate: float | None = None,
) -> Decimal:
    """Return multiplier converting 1 unit of account currency into USD.

    Note: ``USC`` accounts denote equity in US cents (100 USC = 1 USD). This
    conversion only normalizes monetary reporting; broker contract economics
    always come strictly from ``SymbolSpec`` / ``broker.calc_profit``.
    """
    ccy = (currency_denomination or "USD").strip().upper()
    if ccy == "USD":
        return _ONE
    if ccy == "USC":
        return Decimal("0.01")
    if account_to_usd_rate is not None:
        rate = _to_decimal(account_to_usd_rate, name="account_to_usd_rate")
        if rate <= _ZERO:
            raise ValueError("account_to_usd_rate must be > 0")
        return rate
    return _ONE


def floor_volume_to_step(
    raw_volume: Decimal,
    volume_step: Decimal,
    volume_min: Decimal,
    volume_max: Decimal,
) -> Decimal:
    """Strictly floor ``raw_volume`` down to an exact multiple of ``volume_step``.

    Returns ``Decimal("0")`` if the floored result is below ``volume_min``.
    """
    if raw_volume <= _ZERO or volume_step <= _ZERO or volume_max <= _ZERO:
        return _ZERO
    capped = min(raw_volume, volume_max)
    steps = (capped / volume_step).to_integral_value(rounding=ROUND_FLOOR)
    floored = steps * volume_step
    if floored < volume_min:
        return _ZERO
    return floored


def value_per_price_unit_per_lot(
    spec: SymbolSpec,
    *,
    reference_price: Decimal,
    account_currency: str = "USD",
) -> Decimal:
    """Calculate value of a 1.0 price move for 1.0 lot in account currency.

    Matches ``SimulatedBrokerAdapter._calc_profit_internal`` conventions for
    quote-currency, base-currency, and cross-pair instruments.
    """
    acct_ccy = (account_currency or "USD").strip().upper()
    # Treat USC account currency quote comparisons against USD for standard specs.
    cmp_ccy = "USD" if acct_ccy == "USC" else acct_ccy
    base_ccy = spec.base_currency.strip().upper()
    quote_ccy = spec.quote_currency.strip().upper()
    contract_size = _to_decimal(spec.contract_size, name="contract_size")

    if quote_ccy and quote_ccy == cmp_ccy:
        per_unit = contract_size
    elif base_ccy and base_ccy == cmp_ccy and reference_price > _ZERO:
        per_unit = contract_size / reference_price
    else:
        tick_size = _to_decimal(spec.tick_size, name="tick_size")
        tick_value = _to_decimal(spec.tick_value, name="tick_value")
        if tick_size <= _ZERO or tick_value <= _ZERO:
            raise ValueError(f"Symbol {spec.symbol} has invalid tick_size/tick_value")
        per_unit = tick_value / tick_size

    if acct_ccy == "USC":
        return per_unit * _HUNDRED
    return per_unit


def estimate_point_value_per_lot_usd(
    spec: SymbolSpec,
    *,
    reference_price: float,
    currency_denomination: str = "USD",
    account_to_usd_rate: float | None = None,
) -> float:
    """Return USD value of a single ``spec.point`` move for 1.0 lot."""
    ref = _to_decimal(reference_price, name="reference_price")
    point = _to_decimal(spec.point, name="point")
    per_unit_acct = value_per_price_unit_per_lot(
        spec,
        reference_price=ref,
        account_currency=currency_denomination,
    )
    to_usd = currency_to_usd_factor(
        currency_denomination,
        account_to_usd_rate=account_to_usd_rate,
    )
    return float(per_unit_acct * point * to_usd)


class PositionSizeResult(NexusSchema):
    """Structured deterministic output from ``PositionSizingEngine``."""

    approved: bool
    action: str
    volume: float = Field(ge=0.0)
    actual_risk_usd: float = Field(ge=0.0)
    risk_budget_usd: float = Field(ge=0.0)
    estimated_cost_usd: float = Field(ge=0.0)
    risk_pct_actual: float = Field(ge=0.0)
    reason: str
    details: dict[str, Any] = Field(default_factory=dict)


class PositionSizingEngine:
    """Agent C02 SCALE — exact risk-based lot sizing with strict step flooring."""

    def _no_trade(
        self,
        reason: str,
        *,
        risk_budget_usd: float = 0.0,
        actual_risk_usd: float = 0.0,
        estimated_cost_usd: float = 0.0,
        risk_pct_actual: float = 0.0,
        details: dict[str, Any] | None = None,
    ) -> PositionSizeResult:
        return PositionSizeResult(
            approved=False,
            action="NO_TRADE",
            volume=0.0,
            actual_risk_usd=max(0.0, round(actual_risk_usd, 6)),
            risk_budget_usd=max(0.0, round(risk_budget_usd, 6)),
            estimated_cost_usd=max(0.0, round(estimated_cost_usd, 6)),
            risk_pct_actual=max(0.0, round(risk_pct_actual, 6)),
            reason=reason,
            details=details or {},
        )

    def _loss_per_lot_acct(
        self,
        spec: SymbolSpec,
        side: OrderSide,
        entry_dec: Decimal,
        sl_dec: Decimal,
        spread_pts: Decimal,
        slippage_pts: Decimal,
        commission_per_lot_usd: Decimal,
        swap_allowance_per_lot_usd: Decimal,
        *,
        currency_denomination: str,
        to_usd: Decimal,
        broker: BrokerAdapter | None = None,
    ) -> tuple[Decimal, Decimal, str]:
        """Return ``(gross_sl_loss_per_lot_acct, cost_per_lot_acct, calc_source)``."""
        point = _to_decimal(spec.point, name="point")
        acct_ccy = (currency_denomination or "USD").strip().upper()
        stop_distance = abs(entry_dec - sl_dec)
        unit_val_acct = value_per_price_unit_per_lot(
            spec,
            reference_price=sl_dec,
            account_currency=acct_ccy,
        )

        calc_source = "FORMULA"
        gross_loss_acct = stop_distance * unit_val_acct

        if broker is not None:
            try:
                raw_profit = broker.calc_profit(
                    spec.symbol,
                    side,
                    1.0,
                    float(entry_dec),
                    float(sl_dec),
                )
                if math.isfinite(raw_profit) and raw_profit < 0.0:
                    gross_loss_acct = abs(_to_decimal(raw_profit, name="broker_calc_profit"))
                    calc_source = "BROKER_CALC_PROFIT"
                    # Derive point value from broker if available and non-zero.
                    if stop_distance > _ZERO:
                        unit_val_acct = gross_loss_acct / stop_distance
            except Exception:
                # Fall back strictly to deterministic spec formula if broker calc fails.
                calc_source = "FORMULA_FALLBACK"

        spread_cost_acct = spread_pts * point * unit_val_acct
        slippage_cost_acct = slippage_pts * point * unit_val_acct
        commission_acct = commission_per_lot_usd / to_usd
        swap_acct = swap_allowance_per_lot_usd / to_usd
        total_cost_acct = spread_cost_acct + slippage_cost_acct + commission_acct + swap_acct
        return gross_loss_acct, total_cost_acct, calc_source

    def calculate_size(
        self,
        *,
        equity: float,
        spec: SymbolSpec,
        entry_price: float,
        stop_loss: float,
        risk_pct: float = 0.5,
        currency_denomination: str = "USD",
        side: OrderSide | None = None,
        spread_points: float | None = None,
        commission_per_lot: float | None = None,
        slippage_points: float = 0.0,
        swap_allowance_per_lot_usd: float = 0.0,
        hard_limit_pct: float | None = None,
        broker: BrokerAdapter | None = None,
        free_margin: float | None = None,
        account_to_usd_rate: float | None = None,
    ) -> PositionSizeResult:
        """Compute exact risk-based position size strictly floored to ``spec.volume_step``.

        Never narrows ``stop_loss`` to fit ``spec.volume_min``. When minimum lot
        risk (including spread, commission, slippage, and swap allowance) exceeds
        the risk budget or hard limit, returns ``NO_TRADE`` with full diagnostics.
        """
        try:
            equity_dec = _to_decimal(equity, name="equity")
            entry_dec = _to_decimal(entry_price, name="entry_price")
            sl_dec = _to_decimal(stop_loss, name="stop_loss")
            risk_pct_dec = _to_decimal(risk_pct, name="risk_pct")
            spread_dec = _to_decimal(
                spec.spread_typical_points if spread_points is None else spread_points,
                name="spread_points",
            )
            comm_dec = _to_decimal(
                spec.commission_per_lot_usd if commission_per_lot is None else commission_per_lot,
                name="commission_per_lot",
            )
            slip_dec = _to_decimal(slippage_points, name="slippage_points")
            swap_dec = _to_decimal(swap_allowance_per_lot_usd, name="swap_allowance_per_lot_usd")
            vol_min = _to_decimal(spec.volume_min, name="volume_min")
            vol_max = _to_decimal(spec.volume_max, name="volume_max")
            vol_step = _to_decimal(spec.volume_step, name="volume_step")
            point_dec = _to_decimal(spec.point, name="point")
            to_usd = currency_to_usd_factor(
                currency_denomination,
                account_to_usd_rate=account_to_usd_rate,
            )
            hard_dec = (
                _to_decimal(hard_limit_pct, name="hard_limit_pct")
                if hard_limit_pct is not None
                else None
            )
        except ValueError as exc:
            return self._no_trade(f"INVALID_SIZING_INPUT: {exc}")

        acct_ccy = (currency_denomination or "USD").strip().upper()
        known_ccy = acct_ccy in {"USD", "USC"} or account_to_usd_rate is not None

        if equity_dec <= _ZERO:
            return self._no_trade(
                f"INVALID_EQUITY: equity ({equity}) must be > 0.",
                details={"currency_denomination": acct_ccy},
            )
        if entry_dec <= _ZERO or sl_dec <= _ZERO:
            return self._no_trade("INVALID_PRICES: entry_price and stop_loss must be > 0.")
        if entry_dec == sl_dec:
            return self._no_trade("INVALID_STOP_LOSS: stop_loss cannot equal entry_price.")
        if risk_pct_dec <= _ZERO or risk_pct_dec > _HUNDRED:
            return self._no_trade(f"INVALID_RISK_PCT: risk_pct ({risk_pct}) must be in (0, 100].")
        if spread_dec < _ZERO or comm_dec < _ZERO or slip_dec < _ZERO or swap_dec < _ZERO:
            return self._no_trade("INVALID_COSTS: spread, commission, slippage, and swap allowance must be >= 0.")
        if vol_min <= _ZERO or vol_step <= _ZERO or vol_max < vol_min or point_dec <= _ZERO:
            return self._no_trade(f"INVALID_SYMBOL_SPEC: {spec.symbol} has invalid volume or point parameters.")

        inferred_side = OrderSide.BUY if sl_dec < entry_dec else OrderSide.SELL
        if side is not None and side != inferred_side:
            return self._no_trade(
                f"SIDE_SL_MISMATCH: {side.value} order with entry={entry_price} and stop_loss={stop_loss} "
                f"is inconsistent (SL must be {'below' if side == OrderSide.BUY else 'above'} entry).",
                details={"side": side.value, "entry_price": entry_price, "stop_loss": stop_loss},
            )
        resolved_side = side or inferred_side

        equity_usd = equity_dec * to_usd
        risk_budget_acct = equity_dec * (risk_pct_dec / _HUNDRED)
        risk_budget_usd = risk_budget_acct * to_usd

        if hard_dec is not None:
            if hard_dec <= _ZERO or hard_dec > _HUNDRED:
                return self._no_trade(
                    f"INVALID_HARD_LIMIT_PCT: hard_limit_pct ({hard_limit_pct}) must be in (0, 100].",
                    risk_budget_usd=float(risk_budget_usd),
                )
            if risk_pct_dec > hard_dec:
                return self._no_trade(
                    f"RISK_PCT_EXCEEDS_HARD_LIMIT: requested risk_pct {risk_pct_dec}% > hard_limit_pct {hard_dec}%.",
                    risk_budget_usd=float(risk_budget_usd),
                    details={
                        "requested_risk_pct": float(risk_pct_dec),
                        "hard_limit_pct": float(hard_dec),
                    },
                )

        hard_budget_acct = equity_dec * (hard_dec / _HUNDRED) if hard_dec is not None else risk_budget_acct
        effective_budget_acct = min(risk_budget_acct, hard_budget_acct)

        try:
            gross_loss_per_lot_acct, cost_per_lot_acct, calc_source = self._loss_per_lot_acct(
                spec,
                resolved_side,
                entry_dec,
                sl_dec,
                spread_dec,
                slip_dec,
                comm_dec,
                swap_dec,
                currency_denomination=acct_ccy,
                to_usd=to_usd,
                broker=broker,
            )
        except ValueError as exc:
            return self._no_trade(f"INVALID_SIZING_CALC: {exc}", risk_budget_usd=float(risk_budget_usd))

        total_loss_per_lot_acct = gross_loss_per_lot_acct + cost_per_lot_acct
        if total_loss_per_lot_acct <= _ZERO:
            return self._no_trade(
                "ZERO_UNIT_LOSS: computed loss per lot is <= 0; refusing to size position.",
                risk_budget_usd=float(risk_budget_usd),
            )

        min_lot_loss_acct = vol_min * total_loss_per_lot_acct
        min_lot_loss_usd = min_lot_loss_acct * to_usd
        min_lot_cost_usd = vol_min * cost_per_lot_acct * to_usd
        min_lot_risk_pct = (min_lot_loss_acct / equity_dec) * _HUNDRED

        stop_distance_points = abs(entry_dec - sl_dec) / point_dec
        base_details: dict[str, Any] = {
            "symbol": spec.symbol,
            "side": resolved_side.value,
            "currency_denomination": acct_ccy,
            "fx_conversion_assumed": not known_ccy,
            "calc_source": calc_source,
            "stop_distance_price": float(abs(entry_dec - sl_dec)),
            "stop_distance_points": float(stop_distance_points),
            "spread_points": float(spread_dec),
            "slippage_points": float(slip_dec),
            "commission_per_lot_usd": float(comm_dec),
            "swap_allowance_per_lot_usd": float(swap_dec),
            "gross_loss_per_lot_usd": float(gross_loss_per_lot_acct * to_usd),
            "cost_per_lot_usd": float(cost_per_lot_acct * to_usd),
            "total_loss_per_lot_usd": float(total_loss_per_lot_acct * to_usd),
            "volume_min": float(vol_min),
            "volume_max": float(vol_max),
            "volume_step": float(vol_step),
            "volume_min_risk_usd": round(float(min_lot_loss_usd), 6),
            "volume_min_risk_pct": round(float(min_lot_risk_pct), 6),
            "hard_limit_pct": float(hard_dec) if hard_dec is not None else None,
            "hard_limit_usd": round(float(hard_budget_acct * to_usd), 6),
            "sl_narrowed": False,
        }

        if min_lot_loss_acct > effective_budget_acct:
            limit_label = (
                f"hard limit {float(hard_budget_acct * to_usd):.4f} USD ({float(hard_dec):.2f}%)"
                if hard_dec is not None and min_lot_loss_acct > hard_budget_acct
                else f"risk budget {float(risk_budget_usd):.4f} USD ({float(risk_pct_dec):.2f}%)"
            )
            return self._no_trade(
                f"VOLUME_MIN_EXCEEDS_RISK_BUDGET: minimum lot {float(vol_min)} on {spec.symbol} "
                f"risks ${float(min_lot_loss_usd):.4f} ({float(min_lot_risk_pct):.2f}% of "
                f"${float(equity_usd):.2f} equity, incl. ${float(min_lot_cost_usd):.4f} costs), "
                f"exceeding {limit_label}. SL is never narrowed artificially.",
                risk_budget_usd=float(risk_budget_usd),
                actual_risk_usd=float(min_lot_loss_usd),
                estimated_cost_usd=float(min_lot_cost_usd),
                risk_pct_actual=float(min_lot_risk_pct),
                details=base_details,
            )

        raw_volume = effective_budget_acct / total_loss_per_lot_acct
        floored_volume = floor_volume_to_step(raw_volume, vol_step, vol_min, vol_max)
        base_details["raw_volume"] = float(raw_volume)

        # Guard against any edge discrepancy by stepping down until within budget.
        while floored_volume >= vol_min:
            actual_loss_acct = floored_volume * total_loss_per_lot_acct
            if actual_loss_acct <= effective_budget_acct:
                break
            floored_volume -= vol_step

        if floored_volume < vol_min:
            return self._no_trade(
                f"FLOORED_VOLUME_BELOW_MIN: computed volume {float(raw_volume):.6f} floors below "
                f"volume_min {float(vol_min)} on {spec.symbol}.",
                risk_budget_usd=float(risk_budget_usd),
                actual_risk_usd=float(min_lot_loss_usd),
                estimated_cost_usd=float(min_lot_cost_usd),
                risk_pct_actual=float(min_lot_risk_pct),
                details=base_details,
            )

        # Optional broker margin feasibility check when caller provides broker and free_margin.
        estimated_margin_acct: Decimal | None = None
        if broker is not None:
            try:
                raw_margin = broker.calc_margin(spec.symbol, resolved_side, float(floored_volume), float(entry_dec))
                if math.isfinite(raw_margin) and raw_margin >= 0.0:
                    estimated_margin_acct = _to_decimal(raw_margin, name="broker_calc_margin")
            except Exception:
                estimated_margin_acct = None

        if estimated_margin_acct is not None:
            base_details["estimated_margin_usd"] = round(float(estimated_margin_acct * to_usd), 6)
            if free_margin is not None:
                fm_dec = _to_decimal(free_margin, name="free_margin")
                if estimated_margin_acct > fm_dec:
                    return self._no_trade(
                        f"INSUFFICIENT_FREE_MARGIN_FOR_SIZE: volume {float(floored_volume)} requires "
                        f"${float(estimated_margin_acct * to_usd):.4f} margin > free margin "
                        f"${float(fm_dec * to_usd):.4f}.",
                        risk_budget_usd=float(risk_budget_usd),
                        actual_risk_usd=float(floored_volume * total_loss_per_lot_acct * to_usd),
                        estimated_cost_usd=float(floored_volume * cost_per_lot_acct * to_usd),
                        risk_pct_actual=float((floored_volume * total_loss_per_lot_acct / equity_dec) * _HUNDRED),
                        details=base_details,
                    )

        actual_risk_acct = floored_volume * total_loss_per_lot_acct
        actual_cost_acct = floored_volume * cost_per_lot_acct
        actual_risk_usd = actual_risk_acct * to_usd
        actual_cost_usd = actual_cost_acct * to_usd
        actual_risk_pct = (actual_risk_acct / equity_dec) * _HUNDRED

        # Normalize float cleanly according to volume_step precision.
        step_digits = max(0, -vol_step.normalize().as_tuple().exponent)
        volume_float = round(float(floored_volume), step_digits)
        base_details["volume_capped_to_max"] = raw_volume > vol_max

        return PositionSizeResult(
            approved=True,
            action="TRADE",
            volume=volume_float,
            actual_risk_usd=round(float(actual_risk_usd), 6),
            risk_budget_usd=round(float(risk_budget_usd), 6),
            estimated_cost_usd=round(float(actual_cost_usd), 6),
            risk_pct_actual=round(float(actual_risk_pct), 6),
            reason=(
                f"Approved {volume_float} lots on {spec.symbol}: risk ${float(actual_risk_usd):.4f} "
                f"({float(actual_risk_pct):.3f}%) <= budget ${float(risk_budget_usd):.4f} "
                f"(floored to step {float(vol_step)})."
            ),
            details=base_details,
        )

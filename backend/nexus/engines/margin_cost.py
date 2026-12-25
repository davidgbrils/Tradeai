"""Margin, free-margin buffer, spread ceiling, and trading cost engine (Agent C05 MARGIN)."""

from __future__ import annotations

import math
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field

from nexus.engines.position_sizing import currency_to_usd_factor, value_per_price_unit_per_lot
from nexus.engines.sl_tp import estimate_swap_allowance_usd
from nexus.schemas.common import NexusSchema, OrderSide
from nexus.schemas.market import SymbolSpec

if TYPE_CHECKING:
    from nexus.brokers.base import BrokerAdapter


_EPS = 1e-9


class CostBreakdown(NexusSchema):
    """Estimated round-trip transaction costs in USD."""

    spread_points: float = Field(ge=0.0)
    spread_cost_usd: float = Field(ge=0.0)
    commission_usd: float = Field(ge=0.0)
    slippage_points: float = Field(ge=0.0)
    slippage_cost_usd: float = Field(ge=0.0)
    swap_allowance_usd: float = Field(ge=0.0)
    total_cost_usd: float = Field(ge=0.0)
    cost_per_lot_usd: float = Field(ge=0.0)


class MarginCostCheckResult(NexusSchema):
    """Structured outcome from ``MarginCostEngine.evaluate``."""

    approved: bool
    required_margin_usd: float = Field(ge=0.0)
    free_margin_before_usd: float
    free_margin_after_usd: float
    free_margin_buffer_pct: float
    min_free_margin_buffer_pct: float
    spread_points: float
    max_spread_points: float
    stops_level_ok: bool
    freeze_level_ok: bool
    costs: CostBreakdown
    rejection_codes: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)
    details: dict[str, Any] = Field(default_factory=dict)


class MarginCostEngine:
    """Agent C05 MARGIN — margin buffer, spread, costs, and broker distance checks."""

    def estimate_required_margin_usd(
        self,
        *,
        spec: SymbolSpec,
        side: OrderSide,
        volume: float,
        entry_price: float,
        leverage: int,
        currency_denomination: str = "USD",
        account_to_usd_rate: float | None = None,
        broker: BrokerAdapter | None = None,
    ) -> tuple[float, str]:
        """Return ``(required_margin_usd, calc_source)`` using broker or formula."""
        to_usd = float(
            currency_to_usd_factor(currency_denomination, account_to_usd_rate=account_to_usd_rate)
        )
        if broker is not None:
            try:
                raw_margin = broker.calc_margin(spec.symbol, side, volume, entry_price)
                if math.isfinite(raw_margin) and raw_margin >= 0.0:
                    return round(raw_margin * to_usd, 6), "BROKER_CALC_MARGIN"
            except Exception:
                pass

        acct_ccy = (currency_denomination or "USD").strip().upper()
        cmp_ccy = "USD" if acct_ccy == "USC" else acct_ccy
        base_notional = volume * spec.contract_size
        if spec.base_currency.strip().upper() == cmp_ccy:
            notional_usd = base_notional
        elif spec.quote_currency.strip().upper() == cmp_ccy:
            notional_usd = base_notional * entry_price
        else:
            notional_usd = base_notional * entry_price
        eff_leverage = max(1, int(leverage))
        return round(notional_usd / eff_leverage, 6), "FORMULA"

    def estimate_costs(
        self,
        *,
        spec: SymbolSpec,
        side: OrderSide,
        volume: float,
        entry_price: float,
        spread_points: float | None = None,
        commission_per_lot: float | None = None,
        slippage_points: float = 0.0,
        holding_days: float = 0.0,
        swap_allowance_usd: float | None = None,
        currency_denomination: str = "USD",
        account_to_usd_rate: float | None = None,
    ) -> CostBreakdown:
        """Estimate round-trip spread, commission, slippage, and swap allowance in USD."""
        eff_spread = max(0.0, spec.spread_typical_points if spread_points is None else spread_points)
        eff_slip = max(0.0, slippage_points)
        eff_comm = max(0.0, spec.commission_per_lot_usd if commission_per_lot is None else commission_per_lot)
        eff_vol = max(0.0, volume)

        ref_dec = Decimal(str(max(entry_price, spec.point)))
        unit_val_acct = value_per_price_unit_per_lot(
            spec,
            reference_price=ref_dec,
            account_currency=currency_denomination,
        )
        to_usd = currency_to_usd_factor(currency_denomination, account_to_usd_rate=account_to_usd_rate)
        point_val_usd = float(unit_val_acct * Decimal(str(spec.point)) * to_usd)

        spread_cost = eff_spread * point_val_usd * eff_vol
        slippage_cost = eff_slip * point_val_usd * eff_vol
        commission = eff_comm * eff_vol
        if swap_allowance_usd is not None:
            swap_cost = max(0.0, swap_allowance_usd)
        else:
            swap_cost = estimate_swap_allowance_usd(
                spec,
                side,
                volume=eff_vol,
                holding_days=holding_days,
                reference_price=entry_price,
                currency_denomination=currency_denomination,
                account_to_usd_rate=account_to_usd_rate,
            )
        total = spread_cost + slippage_cost + commission + swap_cost
        per_lot = (total / eff_vol) if eff_vol > 0.0 else (
            (eff_spread + eff_slip) * point_val_usd + eff_comm
        )

        return CostBreakdown(
            spread_points=round(eff_spread, 4),
            spread_cost_usd=round(spread_cost, 6),
            commission_usd=round(commission, 6),
            slippage_points=round(eff_slip, 4),
            slippage_cost_usd=round(slippage_cost, 6),
            swap_allowance_usd=round(swap_cost, 6),
            total_cost_usd=round(total, 6),
            cost_per_lot_usd=round(per_lot, 6),
        )

    def evaluate(
        self,
        *,
        spec: SymbolSpec,
        side: OrderSide,
        volume: float,
        entry_price: float,
        equity: float,
        free_margin: float,
        leverage: int = 100,
        spread_points: float | None = None,
        max_spread_points: float = 30.0,
        min_free_margin_buffer_pct: float = 20.0,
        commission_per_lot: float | None = None,
        slippage_points: float = 0.0,
        holding_days: float = 0.0,
        swap_allowance_usd: float | None = None,
        stop_loss: float | None = None,
        take_profit: float | None = None,
        current_bid: float | None = None,
        current_ask: float | None = None,
        order_type: Literal["MARKET", "LIMIT", "STOP"] = "MARKET",
        check_freeze_level: bool = False,
        currency_denomination: str = "USD",
        account_to_usd_rate: float | None = None,
        broker: BrokerAdapter | None = None,
    ) -> MarginCostCheckResult:
        """Validate margin sufficiency, free-margin cushion, spread cap, and stop/freeze levels."""
        rejection_codes: list[str] = []
        reasons: list[str] = []

        to_usd = float(
            currency_to_usd_factor(currency_denomination, account_to_usd_rate=account_to_usd_rate)
        )
        equity_usd = equity * to_usd if math.isfinite(equity) else 0.0
        free_margin_before_usd = free_margin * to_usd if math.isfinite(free_margin) else 0.0
        eff_spread = spec.spread_typical_points if spread_points is None else spread_points

        costs = self.estimate_costs(
            spec=spec,
            side=side,
            volume=volume if math.isfinite(volume) and volume > 0 else 0.0,
            entry_price=entry_price if math.isfinite(entry_price) and entry_price > 0 else spec.point,
            spread_points=eff_spread if math.isfinite(eff_spread) and eff_spread >= 0 else 0.0,
            commission_per_lot=commission_per_lot,
            slippage_points=slippage_points,
            holding_days=holding_days,
            swap_allowance_usd=swap_allowance_usd,
            currency_denomination=currency_denomination,
            account_to_usd_rate=account_to_usd_rate,
        )

        if not math.isfinite(equity_usd) or equity_usd <= 0.0:
            rejection_codes.append("INVALID_EQUITY")
            reasons.append(f"equity ({equity}) must be finite and > 0.")

        if not math.isfinite(volume) or volume <= 0.0:
            rejection_codes.append("INVALID_VOLUME")
            reasons.append(f"volume ({volume}) must be finite and > 0.")
            required_margin_usd = 0.0
            margin_source = "NONE"
        elif not math.isfinite(entry_price) or entry_price <= 0.0:
            rejection_codes.append("INVALID_ENTRY_PRICE")
            reasons.append(f"entry_price ({entry_price}) must be finite and > 0.")
            required_margin_usd = 0.0
            margin_source = "NONE"
        else:
            required_margin_usd, margin_source = self.estimate_required_margin_usd(
                spec=spec,
                side=side,
                volume=volume,
                entry_price=entry_price,
                leverage=leverage,
                currency_denomination=currency_denomination,
                account_to_usd_rate=account_to_usd_rate,
                broker=broker,
            )

        free_margin_after_usd = free_margin_before_usd - required_margin_usd
        free_margin_buffer_pct = (
            (free_margin_after_usd / equity_usd) * 100.0 if equity_usd > 0.0 else 0.0
        )

        if free_margin_after_usd < -_EPS:
            rejection_codes.append("INSUFFICIENT_FREE_MARGIN")
            reasons.append(
                f"Required margin ${required_margin_usd:.4f} exceeds free margin "
                f"${free_margin_before_usd:.4f}."
            )
        elif equity_usd > 0.0 and free_margin_buffer_pct + _EPS < min_free_margin_buffer_pct:
            rejection_codes.append("FREE_MARGIN_BUFFER_BREACH")
            reasons.append(
                f"Post-trade free margin buffer {free_margin_buffer_pct:.2f}% "
                f"(${free_margin_after_usd:.4f}) is below minimum {min_free_margin_buffer_pct:.2f}%."
            )

        if not math.isfinite(eff_spread) or eff_spread < 0.0:
            rejection_codes.append("INVALID_SPREAD")
            reasons.append(f"spread_points ({eff_spread}) must be finite and >= 0.")
        elif eff_spread > max_spread_points + _EPS:
            rejection_codes.append("SPREAD_EXCEEDS_CEILING")
            reasons.append(
                f"Spread {eff_spread:.2f} pts exceeds maximum allowed {max_spread_points:.2f} pts."
            )

        # Stops level and freeze level validation.
        stops_level_ok = True
        freeze_level_ok = True
        point = spec.point
        if side == OrderSide.BUY and current_bid is not None and current_bid > 0.0:
            ref_price = current_bid
        elif side == OrderSide.SELL and current_ask is not None and current_ask > 0.0:
            ref_price = current_ask
        else:
            ref_price = entry_price

        min_stop_dist = spec.stops_level_points * point
        min_freeze_dist = spec.freeze_level_points * point

        if spec.stops_level_points > 0 and math.isfinite(ref_price) and ref_price > 0.0:
            if stop_loss is not None and stop_loss > 0.0:
                if abs(ref_price - stop_loss) + _EPS < min_stop_dist:
                    stops_level_ok = False
                    rejection_codes.append("STOPS_LEVEL_VIOLATION")
                    reasons.append(
                        f"Stop-loss {stop_loss} is within stops_level ({spec.stops_level_points} pts) "
                        f"of reference price {ref_price}."
                    )
            if take_profit is not None and take_profit > 0.0:
                if abs(ref_price - take_profit) + _EPS < min_stop_dist:
                    stops_level_ok = False
                    rejection_codes.append("STOPS_LEVEL_VIOLATION")
                    reasons.append(
                        f"Take-profit {take_profit} is within stops_level ({spec.stops_level_points} pts) "
                        f"of reference price {ref_price}."
                    )

        enforce_freeze = check_freeze_level or order_type != "MARKET"
        if enforce_freeze and spec.freeze_level_points > 0 and math.isfinite(ref_price) and ref_price > 0.0:
            if order_type != "MARKET" and abs(ref_price - entry_price) + _EPS < min_freeze_dist:
                freeze_level_ok = False
                rejection_codes.append("FREEZE_LEVEL_VIOLATION")
                reasons.append(
                    f"Pending {order_type} entry {entry_price} is within freeze_level "
                    f"({spec.freeze_level_points} pts) of market price {ref_price}."
                )
            for label, lvl in (("SL", stop_loss), ("TP", take_profit)):
                if lvl is not None and lvl > 0.0 and abs(ref_price - lvl) + _EPS < min_freeze_dist:
                    freeze_level_ok = False
                    rejection_codes.append("FREEZE_LEVEL_VIOLATION")
                    reasons.append(
                        f"{label} {lvl} is within freeze_level ({spec.freeze_level_points} pts) "
                        f"of market price {ref_price}."
                    )

        return MarginCostCheckResult(
            approved=(len(rejection_codes) == 0),
            required_margin_usd=round(required_margin_usd, 6),
            free_margin_before_usd=round(free_margin_before_usd, 6),
            free_margin_after_usd=round(free_margin_after_usd, 6),
            free_margin_buffer_pct=round(free_margin_buffer_pct, 4),
            min_free_margin_buffer_pct=min_free_margin_buffer_pct,
            spread_points=round(eff_spread if math.isfinite(eff_spread) else 0.0, 4),
            max_spread_points=max_spread_points,
            stops_level_ok=stops_level_ok,
            freeze_level_ok=freeze_level_ok,
            costs=costs,
            rejection_codes=list(dict.fromkeys(rejection_codes)),
            reasons=reasons,
            details={
                "margin_source": margin_source,
                "leverage": leverage,
                "currency_denomination": (currency_denomination or "USD").strip().upper(),
                "stops_level_points": spec.stops_level_points,
                "freeze_level_points": spec.freeze_level_points,
                "order_type": order_type,
                "reference_price": ref_price,
            },
        )

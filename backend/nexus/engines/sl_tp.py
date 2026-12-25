"""Stop-loss, take-profit, and net risk-to-reward engine (Agent C03 ANCHOR).

Enforces structural stop placement, broker ``stops_level`` / ``freeze_level``
distances, side consistency, net risk-to-reward after spread/commission/slippage/
swap allowance, and strict rejection of stop-loss widening when disabled.
"""

from __future__ import annotations

import math
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_FLOOR
from typing import Any

from pydantic import Field

from nexus.engines.position_sizing import currency_to_usd_factor, value_per_price_unit_per_lot
from nexus.schemas.common import NexusSchema, OrderSide
from nexus.schemas.market import SymbolSpec

_ZERO = Decimal("0")
_ONE = Decimal("1")
_EPS = Decimal("1e-9")


def _dec(value: float | int | str | Decimal, name: str) -> Decimal:
    try:
        out = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f"Invalid numeric value for {name}: {value!r}") from exc
    if not out.is_finite():
        raise ValueError(f"Non-finite numeric value for {name}: {value!r}")
    return out


def estimate_swap_allowance_usd(
    spec: SymbolSpec,
    side: OrderSide,
    *,
    volume: float = 1.0,
    holding_days: float = 0.0,
    reference_price: float = 1.0,
    currency_denomination: str = "USD",
    account_to_usd_rate: float | None = None,
) -> float:
    """Estimate conservative swap cost (debit >= 0; credits clamped to 0.0).

    Broker swap rates in ``SymbolSpec`` are expressed in points per lot per day
    (negative = debit paid by trader, positive = credit). Credits are never
    allowed to artificially inflate net RR.
    """
    if holding_days <= 0.0 or volume <= 0.0:
        return 0.0
    swap_points = spec.swap_long if side == OrderSide.BUY else spec.swap_short
    if swap_points >= 0.0:
        return 0.0
    point = _dec(spec.point, "point")
    ref = _dec(reference_price, "reference_price")
    vol = _dec(volume, "volume")
    days = _dec(holding_days, "holding_days")
    unit_val_acct = value_per_price_unit_per_lot(
        spec,
        reference_price=ref,
        account_currency=currency_denomination,
    )
    to_usd = currency_to_usd_factor(currency_denomination, account_to_usd_rate=account_to_usd_rate)
    cost_usd = abs(_dec(swap_points, "swap_points")) * point * unit_val_acct * vol * days * to_usd
    return round(float(cost_usd), 6)


class SLTPValidationResult(NexusSchema):
    """Result of validating entry, stop-loss, take-profit, and net RR."""

    valid: bool
    side: OrderSide
    entry_price: float
    stop_loss: float
    take_profit: float
    sl_distance_price: float = 0.0
    sl_distance_points: float = 0.0
    tp_distance_price: float = 0.0
    tp_distance_points: float = 0.0
    gross_rr: float = 0.0
    net_rr: float = 0.0
    min_net_rr: float = 2.0
    gross_risk_usd: float = 0.0
    gross_reward_usd: float = 0.0
    total_cost_usd: float = 0.0
    net_risk_usd: float = 0.0
    net_reward_usd: float = 0.0
    stops_level_ok: bool = True
    freeze_level_ok: bool = True
    side_consistency_ok: bool = True
    rejection_codes: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)
    details: dict[str, Any] = Field(default_factory=dict)


class SLModificationResult(NexusSchema):
    """Outcome of validating a stop-loss modification against anti-widening rules."""

    allowed: bool
    side: OrderSide
    old_sl: float | None = None
    new_sl: float | None = None
    is_widening: bool = False
    is_tightening: bool = False
    rejection_code: str | None = None
    reason: str


class SLTPEngine:
    """Agent C03 ANCHOR — structural SL/TP placement and net RR validation."""

    def calculate_structural_sl(
        self,
        *,
        side: OrderSide,
        invalidation_price: float,
        spec: SymbolSpec,
        buffer_points: float = 0.0,
        atr: float | None = None,
        atr_buffer_mult: float = 0.0,
    ) -> float:
        """Compute a structural invalidation SL rounded conservatively away from entry."""
        inv = _dec(invalidation_price, "invalidation_price")
        point = _dec(spec.point, "point")
        buf = _dec(max(0.0, buffer_points), "buffer_points") * point
        if atr is not None and atr_buffer_mult > 0.0:
            buf += _dec(atr, "atr") * _dec(atr_buffer_mult, "atr_buffer_mult")

        raw = (inv - buf) if side == OrderSide.BUY else (inv + buf)
        if raw <= _ZERO:
            raise ValueError(f"Computed structural SL ({raw}) must be > 0.")

        quantum = Decimal(1).scaleb(-spec.digits)
        rounding = ROUND_FLOOR if side == OrderSide.BUY else ROUND_CEILING
        rounded = raw.quantize(quantum, rounding=rounding)
        return float(rounded)

    def calculate_tp_for_net_rr(
        self,
        *,
        side: OrderSide,
        entry_price: float,
        stop_loss: float,
        target_net_rr: float,
        spec: SymbolSpec,
        spread_points: float | None = None,
        commission_per_lot: float | None = None,
        slippage_points: float = 0.0,
        swap_allowance_per_lot_usd: float = 0.0,
        currency_denomination: str = "USD",
        account_to_usd_rate: float | None = None,
    ) -> float:
        """Compute take-profit price achieving ``target_net_rr`` after trading costs.

        Uses ``net_rr = (gross_reward - cost) / (gross_risk + cost)``.
        """
        entry = _dec(entry_price, "entry_price")
        sl = _dec(stop_loss, "stop_loss")
        rr = _dec(target_net_rr, "target_net_rr")
        if rr <= _ZERO:
            raise ValueError("target_net_rr must be > 0")
        if (side == OrderSide.BUY and sl >= entry) or (side == OrderSide.SELL and sl <= entry):
            raise ValueError(f"Invalid SL {stop_loss} for {side.value} entry {entry_price}")

        spread = _dec(spec.spread_typical_points if spread_points is None else spread_points, "spread_points")
        slip = _dec(slippage_points, "slippage_points")
        comm_usd = _dec(
            spec.commission_per_lot_usd if commission_per_lot is None else commission_per_lot,
            "commission_per_lot",
        )
        swap_usd = _dec(swap_allowance_per_lot_usd, "swap_allowance_per_lot_usd")
        point = _dec(spec.point, "point")

        unit_val_acct = value_per_price_unit_per_lot(
            spec,
            reference_price=sl,
            account_currency=currency_denomination,
        )
        to_usd = currency_to_usd_factor(currency_denomination, account_to_usd_rate=account_to_usd_rate)
        unit_val_usd = unit_val_acct * to_usd

        gross_risk_usd = abs(entry - sl) * unit_val_usd
        cost_usd = (spread + slip) * point * unit_val_usd + comm_usd + swap_usd
        required_gross_reward_usd = rr * (gross_risk_usd + cost_usd) + cost_usd
        tp_distance = required_gross_reward_usd / unit_val_usd

        raw_tp = (entry + tp_distance) if side == OrderSide.BUY else (entry - tp_distance)
        if raw_tp <= _ZERO:
            raise ValueError(f"Computed TP ({raw_tp}) must be > 0.")

        quantum = Decimal(1).scaleb(-spec.digits)
        rounding = ROUND_CEILING if side == OrderSide.BUY else ROUND_FLOOR
        return float(raw_tp.quantize(quantum, rounding=rounding))

    def validate_sl_tp(
        self,
        *,
        side: OrderSide,
        entry_price: float,
        stop_loss: float,
        take_profit: float,
        spec: SymbolSpec,
        min_net_rr: float = 2.0,
        spread_points: float | None = None,
        commission_per_lot: float | None = None,
        slippage_points: float = 0.0,
        swap_allowance_usd: float | None = None,
        holding_days: float = 0.0,
        volume: float = 1.0,
        current_bid: float | None = None,
        current_ask: float | None = None,
        check_freeze_level: bool = False,
        require_stop_loss: bool = True,
        require_take_profit: bool = True,
        currency_denomination: str = "USD",
        account_to_usd_rate: float | None = None,
    ) -> SLTPValidationResult:
        """Validate SL/TP geometry, broker stop/freeze distances, and net RR after costs."""
        rejection_codes: list[str] = []
        reasons: list[str] = []

        if not (math.isfinite(entry_price) and entry_price > 0.0):
            rejection_codes.append("INVALID_ENTRY_PRICE")
            reasons.append(f"entry_price ({entry_price}) must be finite and > 0.")
        if require_stop_loss and not (math.isfinite(stop_loss) and stop_loss > 0.0):
            rejection_codes.append("MISSING_STOP_LOSS")
            reasons.append("Protective stop_loss is required and must be finite and > 0.")
        if require_take_profit and not (math.isfinite(take_profit) and take_profit > 0.0):
            rejection_codes.append("MISSING_TAKE_PROFIT")
            reasons.append("take_profit is required and must be finite and > 0.")

        if rejection_codes:
            return SLTPValidationResult(
                valid=False,
                side=side,
                entry_price=entry_price if math.isfinite(entry_price) else 0.0,
                stop_loss=stop_loss if math.isfinite(stop_loss) else 0.0,
                take_profit=take_profit if math.isfinite(take_profit) else 0.0,
                min_net_rr=min_net_rr,
                stops_level_ok=False,
                side_consistency_ok=False,
                rejection_codes=rejection_codes,
                reasons=reasons,
            )

        entry = _dec(entry_price, "entry_price")
        sl = _dec(stop_loss, "stop_loss")
        tp = _dec(take_profit, "take_profit")
        point = _dec(spec.point, "point")
        vol = _dec(max(volume, 0.0) if volume > 0 else 1.0, "volume")

        side_ok = True
        if side == OrderSide.BUY:
            if not (sl < entry < tp):
                side_ok = False
                rejection_codes.append("SIDE_INCONSISTENCY")
                reasons.append(
                    f"BUY requires stop_loss ({stop_loss}) < entry ({entry_price}) < take_profit ({take_profit})."
                )
        else:
            if not (tp < entry < sl):
                side_ok = False
                rejection_codes.append("SIDE_INCONSISTENCY")
                reasons.append(
                    f"SELL requires take_profit ({take_profit}) < entry ({entry_price}) < stop_loss ({stop_loss})."
                )

        # Reference price for broker stops_level / freeze_level check.
        if side == OrderSide.BUY and current_bid is not None and current_bid > 0.0:
            market_ref = _dec(current_bid, "current_bid")
        elif side == OrderSide.SELL and current_ask is not None and current_ask > 0.0:
            market_ref = _dec(current_ask, "current_ask")
        else:
            market_ref = entry

        min_stop_dist = Decimal(spec.stops_level_points) * point
        min_freeze_dist = Decimal(spec.freeze_level_points) * point

        sl_dist_entry = abs(entry - sl)
        tp_dist_entry = abs(tp - entry)
        sl_dist_ref = abs(market_ref - sl)
        tp_dist_ref = abs(market_ref - tp)

        stops_level_ok = True
        if spec.stops_level_points > 0:
            if sl_dist_entry + _EPS < min_stop_dist or sl_dist_ref + _EPS < min_stop_dist:
                stops_level_ok = False
                rejection_codes.append("STOPS_LEVEL_VIOLATION")
                reasons.append(
                    f"SL distance ({float(min(sl_dist_entry, sl_dist_ref) / point):.1f} pts) "
                    f"is below stops_level ({spec.stops_level_points} pts)."
                )
            if tp_dist_entry + _EPS < min_stop_dist or tp_dist_ref + _EPS < min_stop_dist:
                stops_level_ok = False
                rejection_codes.append("STOPS_LEVEL_VIOLATION")
                reasons.append(
                    f"TP distance ({float(min(tp_dist_entry, tp_dist_ref) / point):.1f} pts) "
                    f"is below stops_level ({spec.stops_level_points} pts)."
                )

        freeze_level_ok = True
        if check_freeze_level and spec.freeze_level_points > 0:
            if sl_dist_ref + _EPS < min_freeze_dist or tp_dist_ref + _EPS < min_freeze_dist:
                freeze_level_ok = False
                rejection_codes.append("FREEZE_LEVEL_VIOLATION")
                reasons.append(
                    f"SL/TP within broker freeze_level ({spec.freeze_level_points} pts) of market price "
                    f"{float(market_ref)}."
                )

        # Gross and net RR calculation (using consistent lot size ``vol``).
        spread_pts = _dec(
            spec.spread_typical_points if spread_points is None else max(0.0, spread_points),
            "spread_points",
        )
        slip_pts = _dec(max(0.0, slippage_points), "slippage_points")
        comm_per_lot = _dec(
            spec.commission_per_lot_usd if commission_per_lot is None else max(0.0, commission_per_lot),
            "commission_per_lot",
        )

        unit_val_acct = value_per_price_unit_per_lot(
            spec,
            reference_price=sl,
            account_currency=currency_denomination,
        )
        to_usd = currency_to_usd_factor(currency_denomination, account_to_usd_rate=account_to_usd_rate)
        unit_val_usd = unit_val_acct * to_usd

        gross_risk_usd = sl_dist_entry * unit_val_usd * vol
        gross_reward_usd = tp_dist_entry * unit_val_usd * vol

        spread_cost_usd = spread_pts * point * unit_val_usd * vol
        slippage_cost_usd = slip_pts * point * unit_val_usd * vol
        commission_usd = comm_per_lot * vol
        if swap_allowance_usd is not None:
            swap_cost_usd = _dec(max(0.0, swap_allowance_usd), "swap_allowance_usd")
        else:
            swap_cost_usd = _dec(
                estimate_swap_allowance_usd(
                    spec,
                    side,
                    volume=float(vol),
                    holding_days=holding_days,
                    reference_price=float(entry),
                    currency_denomination=currency_denomination,
                    account_to_usd_rate=account_to_usd_rate,
                ),
                "swap_cost_usd",
            )
        total_cost_usd = spread_cost_usd + slippage_cost_usd + commission_usd + swap_cost_usd

        gross_rr = float(gross_reward_usd / gross_risk_usd) if gross_risk_usd > _ZERO else 0.0
        net_risk_usd = gross_risk_usd + total_cost_usd
        net_reward_usd = gross_reward_usd - total_cost_usd
        if net_reward_usd <= _ZERO or net_risk_usd <= _ZERO or not side_ok:
            net_rr = 0.0
        else:
            net_rr = float(net_reward_usd / net_risk_usd)

        if net_rr + 1e-12 < min_net_rr:
            rejection_codes.append("INSUFFICIENT_NET_RR")
            reasons.append(
                f"Net RR {net_rr:.3f} (gross {gross_rr:.3f} after ${float(total_cost_usd):.4f} costs) "
                f"is below minimum {min_net_rr:.2f}."
            )

        return SLTPValidationResult(
            valid=(len(rejection_codes) == 0),
            side=side,
            entry_price=float(entry),
            stop_loss=float(sl),
            take_profit=float(tp),
            sl_distance_price=round(float(sl_dist_entry), max(spec.digits, 5)),
            sl_distance_points=round(float(sl_dist_entry / point), 2),
            tp_distance_price=round(float(tp_dist_entry), max(spec.digits, 5)),
            tp_distance_points=round(float(tp_dist_entry / point), 2),
            gross_rr=round(gross_rr, 4),
            net_rr=round(net_rr, 4),
            min_net_rr=min_net_rr,
            gross_risk_usd=round(float(gross_risk_usd), 6),
            gross_reward_usd=round(float(gross_reward_usd), 6),
            total_cost_usd=round(float(total_cost_usd), 6),
            net_risk_usd=round(float(net_risk_usd), 6),
            net_reward_usd=round(float(max(net_reward_usd, _ZERO)), 6),
            stops_level_ok=stops_level_ok,
            freeze_level_ok=freeze_level_ok,
            side_consistency_ok=side_ok,
            rejection_codes=list(dict.fromkeys(rejection_codes)),
            reasons=reasons,
            details={
                "volume_basis": float(vol),
                "spread_points": float(spread_pts),
                "spread_cost_usd": round(float(spread_cost_usd), 6),
                "slippage_points": float(slip_pts),
                "slippage_cost_usd": round(float(slippage_cost_usd), 6),
                "commission_usd": round(float(commission_usd), 6),
                "swap_allowance_usd": round(float(swap_cost_usd), 6),
                "stops_level_points": spec.stops_level_points,
                "freeze_level_points": spec.freeze_level_points,
                "market_ref_price": float(market_ref),
            },
        )

    def validate_sl_modification(
        self,
        side: OrderSide,
        old_sl: float | None,
        new_sl: float | None,
        allow_widening: bool = False,
        *,
        current_price: float | None = None,
        spec: SymbolSpec | None = None,
        check_freeze_level: bool = False,
    ) -> SLModificationResult:
        """Reject stop-loss removal and widening when ``allow_widening=False``."""
        if old_sl is not None and (new_sl is None or not math.isfinite(new_sl) or new_sl <= 0.0):
            return SLModificationResult(
                allowed=False,
                side=side,
                old_sl=old_sl,
                new_sl=new_sl,
                is_widening=True,
                is_tightening=False,
                rejection_code="SL_REMOVAL_FORBIDDEN",
                reason="Removing or invalidating an existing protective stop-loss is forbidden.",
            )

        if new_sl is None or not math.isfinite(new_sl) or new_sl <= 0.0:
            return SLModificationResult(
                allowed=False,
                side=side,
                old_sl=old_sl,
                new_sl=new_sl,
                rejection_code="INVALID_STOP_LOSS",
                reason=f"new_sl ({new_sl}) must be finite and > 0.",
            )

        if old_sl is None or not math.isfinite(old_sl) or old_sl <= 0.0:
            # Adding protection where none existed is always tightening.
            return SLModificationResult(
                allowed=True,
                side=side,
                old_sl=old_sl,
                new_sl=new_sl,
                is_widening=False,
                is_tightening=True,
                reason="Attaching protective stop-loss to previously unprotected position.",
            )

        old_d = _dec(old_sl, "old_sl")
        new_d = _dec(new_sl, "new_sl")

        if side == OrderSide.BUY:
            is_widening = new_d < old_d
            is_tightening = new_d > old_d
        else:
            is_widening = new_d > old_d
            is_tightening = new_d < old_d

        if is_widening and not allow_widening:
            return SLModificationResult(
                allowed=False,
                side=side,
                old_sl=old_sl,
                new_sl=new_sl,
                is_widening=True,
                is_tightening=False,
                rejection_code="SL_WIDENING_FORBIDDEN",
                reason=(
                    f"SL widening rejected for {side.value}: moving SL from {old_sl} to {new_sl} "
                    f"increases risk and allow_sl_widening=False."
                ),
            )

        if spec is not None and current_price is not None and math.isfinite(current_price) and current_price > 0.0:
            point = _dec(spec.point, "point")
            cur_d = _dec(current_price, "current_price")
            if spec.stops_level_points > 0:
                min_stop = Decimal(spec.stops_level_points) * point
                if abs(cur_d - new_d) + _EPS < min_stop:
                    return SLModificationResult(
                        allowed=False,
                        side=side,
                        old_sl=old_sl,
                        new_sl=new_sl,
                        is_widening=is_widening,
                        is_tightening=is_tightening,
                        rejection_code="STOPS_LEVEL_VIOLATION",
                        reason=(
                            f"New SL {new_sl} is closer than stops_level ({spec.stops_level_points} pts) "
                            f"to current price {current_price}."
                        ),
                    )
            if check_freeze_level and spec.freeze_level_points > 0:
                min_freeze = Decimal(spec.freeze_level_points) * point
                if abs(cur_d - old_d) + _EPS < min_freeze or abs(cur_d - new_d) + _EPS < min_freeze:
                    return SLModificationResult(
                        allowed=False,
                        side=side,
                        old_sl=old_sl,
                        new_sl=new_sl,
                        is_widening=is_widening,
                        is_tightening=is_tightening,
                        rejection_code="FREEZE_LEVEL_VIOLATION",
                        reason=(
                            f"SL modification blocked by freeze_level ({spec.freeze_level_points} pts) "
                            f"at current price {current_price}."
                        ),
                    )

        action_label = "widened (explicitly allowed)" if is_widening else ("tightened" if is_tightening else "unchanged")
        return SLModificationResult(
            allowed=True,
            side=side,
            old_sl=old_sl,
            new_sl=new_sl,
            is_widening=is_widening,
            is_tightening=is_tightening,
            reason=f"SL modification permitted ({action_label}): {old_sl} -> {new_sl}.",
        )

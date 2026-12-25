"""Portfolio exposure, correlation, and anti-pattern engine (Agent C04 BALANCE)."""

from __future__ import annotations

import re
from collections import defaultdict
from decimal import Decimal
from typing import Any

from pydantic import Field

from nexus.engines.position_sizing import currency_to_usd_factor, value_per_price_unit_per_lot
from nexus.schemas.common import NexusSchema, OrderSide
from nexus.schemas.market import SymbolSpec
from nexus.schemas.trading import PositionInfo

_KNOWN_CURRENCIES = {"USD", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "NZD", "XAU", "XAG"}
_ALNUM_RE = re.compile(r"[A-Za-z0-9]+")

CORRELATION_GROUPS: dict[str, frozenset[str]] = {
    "USD_SHORT_MAJORS": frozenset({"EURUSD", "GBPUSD", "AUDUSD", "NZDUSD"}),
    "USD_LONG_MAJORS": frozenset({"USDJPY", "USDCHF", "USDCAD"}),
    "PRECIOUS_METALS_USD": frozenset({"XAUUSD", "XAGUSD"}),
    "EUR_CROSSES": frozenset({"EURGBP", "EURJPY", "EURCHF", "EURAUD", "EURCAD", "EURNZD"}),
    "GBP_CROSSES": frozenset({"GBPJPY", "GBPCHF", "GBPAUD", "GBPCAD", "GBPNZD"}),
    "JPY_CROSSES": frozenset({"USDJPY", "EURJPY", "GBPJPY", "AUDJPY", "NZDJPY", "CADJPY", "CHFJPY"}),
    "US_EQUITY_INDICES": frozenset({"US30", "US500", "SPX500", "NAS100", "NDX100", "USTEC"}),
}

_INDEX_PREFIXES = ("US30", "US500", "SPX500", "NAS100", "NDX100", "USTEC", "GER40", "DE40", "UK100", "JP225")


def normalize_symbol(symbol: str) -> str:
    """Normalize a broker symbol (stripping suffixes like 'm', '.pro', 'c') to canonical form."""
    cleaned = "".join(_ALNUM_RE.findall((symbol or "").upper()))
    for prefix in _INDEX_PREFIXES:
        if cleaned.startswith(prefix):
            return prefix
    if len(cleaned) >= 6 and cleaned[:3] in _KNOWN_CURRENCIES and cleaned[3:6] in _KNOWN_CURRENCIES:
        return cleaned[:6]
    return cleaned


def symbol_currency_legs(symbol: str) -> tuple[str | None, str | None]:
    """Return ``(base_currency, quote_currency)`` for FX/metal pairs or ``(index, 'USD')``."""
    canonical = normalize_symbol(symbol)
    if canonical in {"US30", "US500", "SPX500", "NAS100", "NDX100", "USTEC"}:
        return canonical, "USD"
    if len(canonical) == 6:
        base, quote = canonical[:3], canonical[3:6]
        if base in _KNOWN_CURRENCIES and quote in _KNOWN_CURRENCIES:
            return base, quote
    return None, None


def get_correlation_groups(symbol: str) -> list[str]:
    """Return named correlation groups that contain ``symbol``."""
    canonical = normalize_symbol(symbol)
    return [name for name, members in CORRELATION_GROUPS.items() if canonical in members]


def currency_direction_map(symbol: str, side: OrderSide, volume: float) -> dict[str, float]:
    """Return signed currency leg exposures for a position (BUY EURUSD -> +EUR, -USD)."""
    base, quote = symbol_currency_legs(symbol)
    if base is None or quote is None:
        return {}
    sign = 1.0 if side == OrderSide.BUY else -1.0
    return {
        base: sign * volume,
        quote: -sign * volume,
    }


def _has_same_directional_exposure(
    sym_a: str,
    side_a: OrderSide,
    sym_b: str,
    side_b: OrderSide,
) -> tuple[bool, list[str]]:
    """Detect whether two positions share correlated directional risk."""
    canon_a = normalize_symbol(sym_a)
    canon_b = normalize_symbol(sym_b)
    reasons: list[str] = []

    if canon_a == canon_b and side_a == side_b:
        reasons.append(f"IDENTICAL:{canon_a}:{side_a.value}")
        return True, reasons

    legs_a = currency_direction_map(canon_a, side_a, 1.0)
    legs_b = currency_direction_map(canon_b, side_b, 1.0)
    shared_same_sign = [
        ccy for ccy in set(legs_a) & set(legs_b) if legs_a[ccy] * legs_b[ccy] > 0.0
    ]
    if shared_same_sign:
        for ccy in sorted(shared_same_sign):
            direction = "LONG" if legs_a[ccy] > 0.0 else "SHORT"
            reasons.append(f"SHARED_{direction}_{ccy}")

    groups_a = set(get_correlation_groups(canon_a))
    groups_b = set(get_correlation_groups(canon_b))
    shared_groups = groups_a & groups_b
    if shared_groups and side_a == side_b:
        for grp in sorted(shared_groups):
            reasons.append(f"GROUP:{grp}")

    return len(reasons) > 0, reasons


class PortfolioCheckResult(NexusSchema):
    """Structured outcome from ``PortfolioEngine.evaluate_portfolio``."""

    approved: bool
    open_positions_count: int = Field(ge=0)
    total_open_risk_usd: float = Field(ge=0.0)
    total_open_risk_pct: float = Field(ge=0.0)
    proposed_risk_usd: float = Field(ge=0.0)
    projected_total_risk_usd: float = Field(ge=0.0)
    projected_total_risk_pct: float = Field(ge=0.0)
    currency_exposures: dict[str, float] = Field(default_factory=dict)
    correlated_positions: list[str] = Field(default_factory=list)
    correlation_groups_hit: list[str] = Field(default_factory=list)
    anti_pattern_flags: list[str] = Field(default_factory=list)
    unprotected_positions: list[str] = Field(default_factory=list)
    rejection_codes: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)
    details: dict[str, Any] = Field(default_factory=dict)


class PortfolioEngine:
    """Agent C04 BALANCE — aggregate exposure, correlation, and anti-pattern checks."""

    def estimate_position_risk_usd(
        self,
        pos: PositionInfo,
        *,
        spec_map: dict[str, SymbolSpec] | None = None,
        currency_denomination: str = "USD",
        account_to_usd_rate: float | None = None,
    ) -> float | None:
        """Estimate open downside risk to SL in USD; returns ``None`` if SL is missing."""
        if pos.stop_loss is None or pos.stop_loss <= 0.0:
            return None
        dist = (
            (pos.entry_price - pos.stop_loss)
            if pos.side == OrderSide.BUY
            else (pos.stop_loss - pos.entry_price)
        )
        # If SL is already locked at break-even or in profit, downside risk to SL is 0.
        if dist <= 0.0:
            return 0.0

        canonical = normalize_symbol(pos.symbol)
        spec = None
        if spec_map:
            spec = spec_map.get(pos.symbol) or spec_map.get(canonical)
        if spec is not None:
            unit_val_acct = value_per_price_unit_per_lot(
                spec,
                reference_price=Decimal(str(pos.stop_loss)),
                account_currency=currency_denomination,
            )
            to_usd = currency_to_usd_factor(currency_denomination, account_to_usd_rate=account_to_usd_rate)
            return round(float(Decimal(str(dist)) * Decimal(str(pos.volume)) * unit_val_acct * to_usd), 6)

        # Conservative FX/metal fallback when no SymbolSpec map was supplied.
        base, quote = symbol_currency_legs(canonical)
        contract_size = 100.0 if base in {"XAU", "XAG"} else 100_000.0
        raw = dist * pos.volume * contract_size
        if quote == "USD":
            return round(raw, 6)
        if base == "USD" and pos.stop_loss > 0.0:
            return round(raw / pos.stop_loss, 6)
        return round(raw, 6)

    def detect_anti_patterns(
        self,
        *,
        symbol: str,
        side: OrderSide,
        entry_price: float,
        volume: float,
        open_positions: list[PositionInfo],
        spec: SymbolSpec | None = None,
        grid_spacing_points: float = 50.0,
        last_closed_trade_volume: float | None = None,
        last_closed_trade_pnl: float | None = None,
        last_closed_symbol: str | None = None,
    ) -> tuple[list[str], list[str]]:
        """Detect averaging-down, martingale, and grid-averaging patterns.

        Returns ``(flags, explanations)``.
        """
        flags: list[str] = []
        explanations: list[str] = []
        canon = normalize_symbol(symbol)
        same_side_open = [
            p
            for p in open_positions
            if p.status == "OPEN" and normalize_symbol(p.symbol) == canon and p.side == side
        ]

        # Post-loss martingale sizing check against immediately preceding closed trade.
        if (
            last_closed_trade_pnl is not None
            and last_closed_trade_pnl < 0.0
            and last_closed_trade_volume is not None
            and last_closed_trade_volume > 0.0
            and volume > last_closed_trade_volume * 1.05
        ):
            target_label = f" on {last_closed_symbol}" if last_closed_symbol else ""
            flags.append("MARTINGALE")
            explanations.append(
                f"Proposed volume {volume} exceeds prior losing trade volume "
                f"{last_closed_trade_volume}{target_label} (PnL ${last_closed_trade_pnl:.2f})."
            )

        point = spec.point if spec is not None and spec.point > 0.0 else (0.01 if canon in {"XAUUSD", "XAGUSD"} else (0.001 if "JPY" in canon else 0.00001))
        grid_dist_price = max(0.0, grid_spacing_points) * point

        for pos in same_side_open:
            is_adverse = (
                (side == OrderSide.BUY and entry_price < pos.entry_price)
                or (side == OrderSide.SELL and entry_price > pos.entry_price)
            )
            if is_adverse or pos.unrealized_pnl < 0.0:
                if "AVERAGING_DOWN" not in flags:
                    flags.append("AVERAGING_DOWN")
                    explanations.append(
                        f"Adding {side.value} {canon} @ {entry_price} against existing open "
                        f"position {pos.position_id} @ {pos.entry_price} (uPnL ${pos.unrealized_pnl:.2f})."
                    )
                if volume > pos.volume * 1.05 and "MARTINGALE" not in flags:
                    flags.append("MARTINGALE")
                    explanations.append(
                        f"Increasing volume ({volume} > {pos.volume}) on losing/adverse "
                        f"{canon} {side.value} position {pos.position_id}."
                    )

            if grid_dist_price > 0.0 and abs(entry_price - pos.entry_price) <= grid_dist_price + 1e-12:
                if "GRID_AVERAGING" not in flags:
                    flags.append("GRID_AVERAGING")
                    explanations.append(
                        f"Proposed {canon} {side.value} @ {entry_price} clusters within "
                        f"{grid_spacing_points} pts of open position {pos.position_id} @ {pos.entry_price}."
                    )

        if len(same_side_open) >= 2 and "GRID_AVERAGING" not in flags:
            flags.append("GRID_AVERAGING")
            explanations.append(
                f"Stacking a {len(same_side_open) + 1}th same-side position on {canon} {side.value} "
                f"resembles grid/layer averaging."
            )

        return list(dict.fromkeys(flags)), explanations

    def compute_currency_exposures(
        self,
        open_positions: list[PositionInfo],
        *,
        proposed_symbol: str | None = None,
        proposed_side: OrderSide | None = None,
        proposed_volume: float = 0.0,
    ) -> dict[str, float]:
        """Aggregate signed lot-equivalent currency leg exposure across open (+ proposed) trades."""
        exposures: dict[str, float] = defaultdict(float)
        for pos in open_positions:
            if pos.status != "OPEN":
                continue
            for ccy, amt in currency_direction_map(pos.symbol, pos.side, pos.volume).items():
                exposures[ccy] += amt
        if proposed_symbol and proposed_side and proposed_volume > 0.0:
            for ccy, amt in currency_direction_map(proposed_symbol, proposed_side, proposed_volume).items():
                exposures[ccy] += amt
        return {ccy: round(val, 6) for ccy, val in sorted(exposures.items()) if abs(val) > 1e-12}

    def evaluate_portfolio(
        self,
        *,
        symbol: str,
        side: OrderSide,
        entry_price: float,
        volume: float,
        proposed_risk_usd: float,
        equity: float,
        open_positions: list[PositionInfo],
        spec: SymbolSpec | None = None,
        spec_map: dict[str, SymbolSpec] | None = None,
        max_open_risk_pct: float = 1.0,
        max_correlated_positions: int = 1,
        martingale_enabled: bool = False,
        averaging_down_enabled: bool = False,
        grid_averaging_enabled: bool = False,
        grid_spacing_points: float = 50.0,
        last_closed_trade_volume: float | None = None,
        last_closed_trade_pnl: float | None = None,
        last_closed_symbol: str | None = None,
        currency_denomination: str = "USD",
        account_to_usd_rate: float | None = None,
    ) -> PortfolioCheckResult:
        """Evaluate aggregate open risk, currency correlations, and anti-pattern rules."""
        active_positions = [p for p in open_positions if p.status == "OPEN"]
        to_usd = float(currency_to_usd_factor(currency_denomination, account_to_usd_rate=account_to_usd_rate))
        equity_usd = equity * to_usd

        rejection_codes: list[str] = []
        reasons: list[str] = []
        unprotected: list[str] = []
        total_open_risk_usd = 0.0

        for pos in active_positions:
            risk = self.estimate_position_risk_usd(
                pos,
                spec_map=spec_map,
                currency_denomination=currency_denomination,
                account_to_usd_rate=account_to_usd_rate,
            )
            if risk is None:
                unprotected.append(pos.position_id)
            else:
                total_open_risk_usd += risk

        if unprotected:
            rejection_codes.append("UNPROTECTED_OPEN_POSITION")
            reasons.append(
                f"Existing open position(s) lack protective SL: {', '.join(unprotected)}."
            )

        proposed_risk = max(0.0, proposed_risk_usd)
        projected_total_risk_usd = total_open_risk_usd + proposed_risk
        total_open_risk_pct = (total_open_risk_usd / equity_usd) * 100.0 if equity_usd > 0.0 else 0.0
        projected_total_risk_pct = (projected_total_risk_usd / equity_usd) * 100.0 if equity_usd > 0.0 else 0.0

        if equity_usd > 0.0 and projected_total_risk_pct > max_open_risk_pct + 1e-9:
            rejection_codes.append("OPEN_RISK_LIMIT_EXCEEDED")
            reasons.append(
                f"Projected aggregate open risk {projected_total_risk_pct:.3f}% "
                f"(${projected_total_risk_usd:.4f}) exceeds cap {max_open_risk_pct:.2f}%."
            )

        correlated_positions: list[str] = []
        correlation_reasons: list[str] = []
        for pos in active_positions:
            is_corr, hit_reasons = _has_same_directional_exposure(pos.symbol, pos.side, symbol, side)
            if is_corr:
                correlated_positions.append(pos.position_id)
                correlation_reasons.extend(hit_reasons)

        if len(correlated_positions) >= max_correlated_positions:
            rejection_codes.append("CORRELATION_LIMIT_EXCEEDED")
            reasons.append(
                f"Adding {side.value} {normalize_symbol(symbol)} overlaps directionally with "
                f"{len(correlated_positions)} open correlated position(s) "
                f"({', '.join(correlated_positions)}; {'; '.join(sorted(set(correlation_reasons)))})."
            )

        anti_flags, anti_reasons = self.detect_anti_patterns(
            symbol=symbol,
            side=side,
            entry_price=entry_price,
            volume=volume,
            open_positions=active_positions,
            spec=spec,
            grid_spacing_points=grid_spacing_points,
            last_closed_trade_volume=last_closed_trade_volume,
            last_closed_trade_pnl=last_closed_trade_pnl,
            last_closed_symbol=last_closed_symbol,
        )

        blocking_anti_patterns: list[str] = []
        for flag, msg in zip(anti_flags, anti_reasons):
            if flag == "MARTINGALE" and not martingale_enabled:
                blocking_anti_patterns.append("MARTINGALE_FORBIDDEN")
                reasons.append(msg)
            elif flag == "AVERAGING_DOWN" and not averaging_down_enabled:
                blocking_anti_patterns.append("AVERAGING_DOWN_FORBIDDEN")
                reasons.append(msg)
            elif flag == "GRID_AVERAGING" and not grid_averaging_enabled:
                blocking_anti_patterns.append("GRID_AVERAGING_FORBIDDEN")
                reasons.append(msg)

        rejection_codes.extend(blocking_anti_patterns)

        exposures = self.compute_currency_exposures(
            active_positions,
            proposed_symbol=symbol,
            proposed_side=side,
            proposed_volume=volume,
        )

        return PortfolioCheckResult(
            approved=(len(rejection_codes) == 0),
            open_positions_count=len(active_positions),
            total_open_risk_usd=round(total_open_risk_usd, 6),
            total_open_risk_pct=round(total_open_risk_pct, 4),
            proposed_risk_usd=round(proposed_risk, 6),
            projected_total_risk_usd=round(projected_total_risk_usd, 6),
            projected_total_risk_pct=round(projected_total_risk_pct, 4),
            currency_exposures=exposures,
            correlated_positions=correlated_positions,
            correlation_groups_hit=sorted(set(correlation_reasons)),
            anti_pattern_flags=anti_flags,
            unprotected_positions=unprotected,
            rejection_codes=list(dict.fromkeys(rejection_codes)),
            reasons=reasons,
            details={
                "proposed_symbol_canonical": normalize_symbol(symbol),
                "proposed_groups": get_correlation_groups(symbol),
                "max_open_risk_pct": max_open_risk_pct,
                "max_correlated_positions": max_correlated_positions,
                "martingale_enabled": martingale_enabled,
                "averaging_down_enabled": averaging_down_enabled,
                "grid_averaging_enabled": grid_averaging_enabled,
            },
        )

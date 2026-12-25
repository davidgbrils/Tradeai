"""Experimental ICT / SMC strategy suite (ALL marked EXPERIMENTAL until validated)."""

from __future__ import annotations

import math
from datetime import timedelta
from typing import Any, ClassVar

import numpy as np
import pandas as pd

from nexus.schemas.common import OrderSide, StrategyStatus, Timeframe
from nexus.schemas.trading import TradeProposal
from nexus.strategies.base import (
    MTF_INTRADAY,
    BaseStrategy,
    StrategyContext,
    build_trade_proposal,
    calc_atr,
    default_evidence,
    ensure_utc,
    find_confirmed_fvgs,
    find_confirmed_swings,
    find_equal_levels,
    find_liquidity_sweeps,
    round_price,
)


def _completed_asian_range(
    df: pd.DataFrame,
    session_engine: Any,
    as_of_utc: Any,
) -> tuple[float, float, Any, Any] | None:
    """Return ``(asia_high, asia_low, asia_open, asia_close)`` strictly after Asian close."""
    cutoff = ensure_utc(as_of_utc)
    asia_open, asia_close = session_engine.get_session_boundaries(cutoff.date(), "ASIA")
    if asia_close > cutoff:
        # Asian session for current UTC date has not closed yet.
        return None
    open_ts = pd.to_datetime(df["timestamp_utc"], utc=True)
    close_ts = pd.to_datetime(df["close_time_utc"], utc=True)
    mask = (open_ts >= pd.Timestamp(asia_open)) & (close_ts <= pd.Timestamp(asia_close))
    asia_bars = df.loc[mask]
    if len(asia_bars) < 3:
        return None
    return float(asia_bars["high"].max()), float(asia_bars["low"].min()), asia_open, asia_close


class ICTSilverBulletStrategy(BaseStrategy):
    """NY AM / NY PM / London Silver Bullet window + MSS + FVG strategy."""

    strategy_id: ClassVar[str] = "ict_silver_bullet"
    display_name: ClassVar[str] = "ICT Silver Bullet"
    version: ClassVar[str] = "0.9.0"
    status: ClassVar[StrategyStatus] = StrategyStatus.EXPERIMENTAL
    default_mtf_preset: ClassVar[Any] = MTF_INTRADAY
    description: ClassVar[str] = (
        "Evaluates MSS + uninvalidated FVG setups strictly inside DST-aware ICT Silver Bullet "
        "windows (London 03-04 NY, NY AM 10-11 NY, NY PM 14-15 NY)."
    )
    entry_rules: ClassVar[tuple[str, ...]] = (
        "Active DST-aware Silver Bullet window (SB_LONDON, SB_NY_AM, or SB_NY_PM).",
        "Recent confirmed swing break (MSS) in direction of displacement.",
        "Uninvalidated FVG retracement entry (MARKET on tap or LIMIT at midpoint).",
    )
    exit_rules: ClassVar[tuple[str, ...]] = ("Hard SL beyond swing/FVG extreme; TP >= 2.0 RR.",)
    invalidation_rules: ClassVar[tuple[str, ...]] = ("Window closed, spread cap exceeded, or FVG invalidated.",)
    regime_requirements: ClassVar[tuple[str, ...]] = ("TRENDING_UP", "TRENDING_DOWN", "VOLATILE")
    session_requirements: ClassVar[tuple[str, ...]] = ("SB_LONDON", "SB_NY_AM", "SB_NY_PM")
    default_params: ClassVar[dict[str, Any]] = {
        "swing_left": 2,
        "swing_right": 2,
        "atr_period": 14,
        "fvg_min_atr_mult": 0.08,
        "max_fvg_age_bars": 8,
        "sl_buffer_atr": 0.20,
        "min_rr": 2.0,
        "target_rr": 2.2,
        "max_spread_points": 20.0,
        "expiry_minutes": 45,
    }

    def evaluate(self, context: StrategyContext) -> TradeProposal | None:
        p = self._params
        if not self.is_market_open(context) or not self.check_spread_allowed(context):
            return None
        sb_window = self._session_engine.get_active_silver_bullet(context.as_of_utc)
        if sb_window is None:
            return None

        tf_name, df = context.resolve_bars(
            context.primary_timeframe, self.default_mtf_preset.entry, self.default_mtf_preset.setup, Timeframe.M5
        )
        if len(df) < 25:
            return None
        atr_now = float(calc_atr(df, int(p["atr_period"])).iloc[-1])
        if not math.isfinite(atr_now) or atr_now <= 0.0:
            return None

        swings = find_confirmed_swings(
            df, left_bars=int(p["swing_left"]), right_bars=int(p["swing_right"]), as_of_utc=context.as_of_utc
        )
        fvgs = find_confirmed_fvgs(
            df, min_atr_mult=float(p["fvg_min_atr_mult"]), atr_period=int(p["atr_period"]), as_of_utc=context.as_of_utc
        )
        if len(swings) < 2 or not fvgs:
            return None

        n = len(df)
        close_now = float(df["close"].iloc[-1])
        low_now = float(df["low"].iloc[-1])
        high_now = float(df["high"].iloc[-1])
        open_now = float(df["open"].iloc[-1])
        bar_open_ts = ensure_utc(df["timestamp_utc"].iloc[-1])

        active_fvgs = [
            z for z in reversed(fvgs)
            if z.invalidated_at is None and (n - 1 - z.index) <= int(p["max_fvg_age_bars"])
        ]
        for fvg in active_fvgs:
            side = OrderSide.BUY if fvg.direction == "BULLISH" else OrderSide.SELL
            target_kind = "HIGH" if side == OrderSide.BUY else "LOW"
            prior_swings = [s for s in swings if s.kind == target_kind and s.available_at <= bar_open_ts]
            if not prior_swings:
                continue
            ref_swing = prior_swings[-1]
            mss_confirmed = (
                close_now > ref_swing.price if side == OrderSide.BUY else close_now < ref_swing.price
            )
            if not mss_confirmed:
                continue

            if side == OrderSide.BUY:
                tapped = low_now <= fvg.high and close_now >= fvg.low and close_now >= open_now
                entry = close_now if tapped else fvg.midpoint
                entry_type = "MARKET" if tapped else "LIMIT"
                if entry_type == "LIMIT" and close_now <= fvg.midpoint:
                    continue
                sl = fvg.low - float(p["sl_buffer_atr"]) * atr_now
                risk = max(context.min_stop_distance, entry - sl)
                if entry - sl < risk:
                    sl = entry - risk
                tp = entry + max(float(p["min_rr"]), float(p["target_rr"])) * risk
            else:
                tapped = high_now >= fvg.low and close_now <= fvg.high and close_now <= open_now
                entry = close_now if tapped else fvg.midpoint
                entry_type = "MARKET" if tapped else "LIMIT"
                if entry_type == "LIMIT" and close_now >= fvg.midpoint:
                    continue
                sl = fvg.high + float(p["sl_buffer_atr"]) * atr_now
                risk = max(context.min_stop_distance, sl - entry)
                if sl - entry < risk:
                    sl = entry + risk
                tp = entry - max(float(p["min_rr"]), float(p["target_rr"])) * risk

            evidence = [
                default_evidence(
                    "SESSION_ENGINE",
                    tf_name,
                    "SILVER_BULLET_WINDOW",
                    f"Active Silver Bullet window: {sb_window}.",
                    confidence=0.78,
                    metrics={"silver_bullet_window": sb_window},
                ),
                default_evidence(
                    "B02_PHANTOM",
                    tf_name,
                    "SILVER_BULLET_MSS_FVG",
                    f"{fvg.direction} FVG [{round_price(fvg.low, context.point)}, {round_price(fvg.high, context.point)}] after MSS past {round_price(ref_swing.price, context.point)}.",
                    confidence=0.72,
                    metrics={"ref_swing": round(ref_swing.price, 6), "entry_type": entry_type},
                ),
            ]
            proposal = build_trade_proposal(
                strategy_id=self.strategy_id,
                strategy_version=self.version,
                context=context,
                side=side,
                proposed_entry=entry,
                stop_loss=sl,
                take_profit=tp,
                evidence=evidence,
                invalidation_condition=f"FVG far boundary breached beyond {round_price(sl, context.point)} or Silver Bullet window ends.",
                entry_type=entry_type,  # type: ignore[arg-type]
                min_rr=float(p["min_rr"]),
                expiry_minutes=int(p["expiry_minutes"]),
            )
            if proposal is not None:
                return proposal
        return None


class SMCLiquiditySweepStrategy(BaseStrategy):
    """Confirmed EQH/EQL or swing sweep + reclaim + BOS continuation strategy."""

    strategy_id: ClassVar[str] = "smc_liquidity_sweep"
    display_name: ClassVar[str] = "SMC Liquidity Sweep + BOS"
    version: ClassVar[str] = "0.9.0"
    status: ClassVar[StrategyStatus] = StrategyStatus.EXPERIMENTAL
    default_mtf_preset: ClassVar[Any] = MTF_INTRADAY
    description: ClassVar[str] = (
        "Captures confirmed swing or equal-high/equal-low (EQH/EQL) liquidity excursions "
        "followed by a reclaim close and opposite structure break (BOS)."
    )
    entry_rules: ClassVar[tuple[str, ...]] = (
        "Confirmed swing or EQH/EQL sweep with reclaim close inside prior level.",
        "Subsequent BOS close breaking opposite confirmed internal swing.",
    )
    exit_rules: ClassVar[tuple[str, ...]] = ("SL beyond sweep extreme; TP >= 2.0 RR.",)
    invalidation_rules: ClassVar[tuple[str, ...]] = ("Close beyond swept extreme.",)
    regime_requirements: ClassVar[tuple[str, ...]] = ("RANGING", "VOLATILE", "TRENDING_UP", "TRENDING_DOWN")
    session_requirements: ClassVar[tuple[str, ...]] = ("LONDON", "NEW_YORK", "LONDON_NY_OVERLAP")
    default_params: ClassVar[dict[str, Any]] = {
        "swing_left": 2,
        "swing_right": 2,
        "eq_tolerance_pips": 3.0,
        "sweep_lookback_bars": 20,
        "atr_period": 14,
        "sl_buffer_atr": 0.25,
        "min_rr": 2.0,
        "target_rr": 2.2,
        "max_spread_points": 25.0,
        "expiry_minutes": 45,
    }

    def evaluate(self, context: StrategyContext) -> TradeProposal | None:
        p = self._params
        if not self.is_market_open(context) or not self.check_spread_allowed(context):
            return None

        tf_name, df = context.resolve_bars(
            context.primary_timeframe, self.default_mtf_preset.setup, Timeframe.H1
        )
        if len(df) < 30:
            return None
        atr_now = float(calc_atr(df, int(p["atr_period"])).iloc[-1])
        if not math.isfinite(atr_now) or atr_now <= 0.0:
            return None

        swings = find_confirmed_swings(
            df, left_bars=int(p["swing_left"]), right_bars=int(p["swing_right"]), as_of_utc=context.as_of_utc
        )
        sweeps = find_liquidity_sweeps(df, swings=swings, as_of_utc=context.as_of_utc)
        if not sweeps:
            return None
        eq_levels = find_equal_levels(swings, float(p["eq_tolerance_pips"]) * context.pip_size)

        n = len(df)
        close_now = float(df["close"].iloc[-1])
        bar_open_ts = ensure_utc(df["timestamp_utc"].iloc[-1])

        for sw in reversed(sweeps):
            if (n - 1 - sw.index) > int(p["sweep_lookback_bars"]):
                break
            side = OrderSide.BUY if sw.direction == "BULLISH" else OrderSide.SELL
            opp_kind = "HIGH" if side == OrderSide.BUY else "LOW"
            opp_swings = [s for s in swings if s.kind == opp_kind and s.available_at <= bar_open_ts]
            if not opp_swings:
                continue
            bos_level = opp_swings[-1].price
            bos_ok = close_now > bos_level if side == OrderSide.BUY else close_now < bos_level
            if not bos_ok:
                continue

            is_eq_pool = any(
                abs(eq.price - sw.swept_level) <= float(p["eq_tolerance_pips"]) * context.pip_size
                and eq.available_at <= sw.formed_at
                for eq in eq_levels
            )
            buf = float(p["sl_buffer_atr"]) * atr_now
            if side == OrderSide.BUY:
                sl = sw.sweep_extreme - buf
                risk = max(context.min_stop_distance, close_now - sl)
                if close_now - sl < risk:
                    sl = close_now - risk
                tp = close_now + max(float(p["min_rr"]), float(p["target_rr"])) * risk
            else:
                sl = sw.sweep_extreme + buf
                risk = max(context.min_stop_distance, sl - close_now)
                if sl - close_now < risk:
                    sl = close_now + risk
                tp = close_now - max(float(p["min_rr"]), float(p["target_rr"])) * risk

            pool_label = "EQH/EQL" if is_eq_pool else sw.source
            evidence = [
                default_evidence(
                    "B01_GHOST",
                    tf_name,
                    "LIQUIDITY_SWEEP_BOS",
                    f"Objective {pool_label} excursion at {round_price(sw.swept_level, context.point)} + reclaim + BOS past {round_price(bos_level, context.point)}.",
                    confidence=0.76 if is_eq_pool else 0.68,
                    metrics={
                        "pool_type": pool_label,
                        "swept_level": round(sw.swept_level, 6),
                        "bos_level": round(bos_level, 6),
                    },
                )
            ]
            proposal = build_trade_proposal(
                strategy_id=self.strategy_id,
                strategy_version=self.version,
                context=context,
                side=side,
                proposed_entry=close_now,
                stop_loss=sl,
                take_profit=tp,
                evidence=evidence,
                invalidation_condition=f"Close beyond sweep extreme {round_price(sl, context.point)}.",
                min_rr=float(p["min_rr"]),
                expiry_minutes=int(p["expiry_minutes"]),
            )
            if proposal is not None:
                return proposal
        return None


class ICTOTEStrategy(BaseStrategy):
    """Optimal Trade Entry (61.8% - 79.0% dealing range retracement) strategy."""

    strategy_id: ClassVar[str] = "ict_ote"
    display_name: ClassVar[str] = "ICT Optimal Trade Entry (OTE)"
    version: ClassVar[str] = "0.9.0"
    status: ClassVar[StrategyStatus] = StrategyStatus.EXPERIMENTAL
    default_mtf_preset: ClassVar[Any] = MTF_INTRADAY
    description: ClassVar[str] = (
        "Enters confirmed dealing-range pullbacks into the 61.8%-79.0% Fibonacci Optimal Trade "
        "Entry zone with directional candle confirmation."
    )
    entry_rules: ClassVar[tuple[str, ...]] = (
        "Latest confirmed dealing range defined by sequential swing low->high (bullish) or high->low (bearish).",
        "Current closed bar taps 61.8%-79.0% retracement and closes in dealing-range direction.",
    )
    exit_rules: ClassVar[tuple[str, ...]] = ("SL beyond dealing-range origin; TP at range target/extension >= 2.0 RR.",)
    invalidation_rules: ClassVar[tuple[str, ...]] = ("Close beyond 100% dealing-range origin.",)
    regime_requirements: ClassVar[tuple[str, ...]] = ("TRENDING_UP", "TRENDING_DOWN")
    session_requirements: ClassVar[tuple[str, ...]] = ("LONDON", "NEW_YORK", "LONDON_NY_OVERLAP")
    default_params: ClassVar[dict[str, Any]] = {
        "swing_left": 3,
        "swing_right": 3,
        "ote_low": 0.618,
        "ote_high": 0.790,
        "min_range_atr_mult": 2.0,
        "atr_period": 14,
        "sl_buffer_atr": 0.20,
        "min_rr": 2.0,
        "target_rr": 2.3,
        "max_spread_points": 25.0,
        "expiry_minutes": 60,
    }

    def evaluate(self, context: StrategyContext) -> TradeProposal | None:
        p = self._params
        if not self.is_market_open(context) or not self.check_spread_allowed(context):
            return None
        tf_name, df = context.resolve_bars(
            context.primary_timeframe, self.default_mtf_preset.setup, Timeframe.H1
        )
        if len(df) < 35:
            return None
        atr_now = float(calc_atr(df, int(p["atr_period"])).iloc[-1])
        if not math.isfinite(atr_now) or atr_now <= 0.0:
            return None

        swings = find_confirmed_swings(
            df, left_bars=int(p["swing_left"]), right_bars=int(p["swing_right"]), as_of_utc=context.as_of_utc
        )
        highs = [s for s in swings if s.kind == "HIGH"]
        lows = [s for s in swings if s.kind == "LOW"]
        if not highs or not lows:
            return None

        last_h, last_l = highs[-1], lows[-1]
        dealing_range = last_h.price - last_l.price
        if dealing_range < float(p["min_range_atr_mult"]) * atr_now or dealing_range <= 0.0:
            return None

        open_now = float(df["open"].iloc[-1])
        high_now = float(df["high"].iloc[-1])
        low_now = float(df["low"].iloc[-1])
        close_now = float(df["close"].iloc[-1])
        fib_lo, fib_hi = float(p["ote_low"]), float(p["ote_high"])
        buf = float(p["sl_buffer_atr"]) * atr_now

        side: OrderSide | None = None
        ote_lo = ote_hi = sl = tp = 0.0

        if last_h.index > last_l.index:
            # Bullish impulse low -> high; retrace into discount OTE zone.
            ote_hi = last_h.price - fib_lo * dealing_range
            ote_lo = last_h.price - fib_hi * dealing_range
            in_ote = low_now <= ote_hi and high_now >= ote_lo and close_now >= last_l.price
            if in_ote and close_now > open_now:
                side = OrderSide.BUY
                sl = last_l.price - buf
                risk = close_now - sl
                if risk <= 0.0:
                    return None
                tp = max(last_h.price, close_now + max(float(p["min_rr"]), float(p["target_rr"])) * risk)
        elif last_l.index > last_h.index:
            # Bearish impulse high -> low; retrace into premium OTE zone.
            ote_lo = last_l.price + fib_lo * dealing_range
            ote_hi = last_l.price + fib_hi * dealing_range
            in_ote = high_now >= ote_lo and low_now <= ote_hi and close_now <= last_h.price
            if in_ote and close_now < open_now:
                side = OrderSide.SELL
                sl = last_h.price + buf
                risk = sl - close_now
                if risk <= 0.0:
                    return None
                tp = min(last_l.price, close_now - max(float(p["min_rr"]), float(p["target_rr"])) * risk)

        if side is None:
            return None

        evidence = [
            default_evidence(
                "B02_PHANTOM",
                tf_name,
                "OTE_RETRACEMENT",
                f"{side.value} OTE tap inside [{round_price(ote_lo, context.point)}, {round_price(ote_hi, context.point)}] of dealing range [{round_price(last_l.price, context.point)}, {round_price(last_h.price, context.point)}].",
                confidence=0.69,
                metrics={
                    "range_low": round(last_l.price, 6),
                    "range_high": round(last_h.price, 6),
                    "ote_low": round(ote_lo, 6),
                    "ote_high": round(ote_hi, 6),
                },
            )
        ]
        return build_trade_proposal(
            strategy_id=self.strategy_id,
            strategy_version=self.version,
            context=context,
            side=side,
            proposed_entry=close_now,
            stop_loss=sl,
            take_profit=tp,
            evidence=evidence,
            invalidation_condition=f"Closed bar beyond dealing range origin {round_price(sl, context.point)}.",
            min_rr=float(p["min_rr"]),
            expiry_minutes=int(p["expiry_minutes"]),
        )


class ICTPowerOfThreeStrategy(BaseStrategy):
    """Power of Three (PO3): Asian Accumulation + Manipulation Excursion + Distribution."""

    strategy_id: ClassVar[str] = "ict_power_of_three"
    display_name: ClassVar[str] = "ICT Power of Three (AMD)"
    version: ClassVar[str] = "0.9.0"
    status: ClassVar[StrategyStatus] = StrategyStatus.EXPERIMENTAL
    default_mtf_preset: ClassVar[Any] = MTF_INTRADAY
    description: ClassVar[str] = (
        "Objective AMD model using completed Asian session range as accumulation, "
        "London/NY excursion beyond range boundary + reclaim as manipulation, "
        "and opposing boundary expansion as distribution."
    )
    entry_rules: ClassVar[tuple[str, ...]] = (
        "Completed DST-aware Asian range within min/max pip bounds.",
        "During London/NY session, recent bar sweeps Asian high/low and closes back inside.",
    )
    exit_rules: ClassVar[tuple[str, ...]] = ("SL beyond manipulation extreme; TP at opposing Asian boundary (>= 2.0 RR).",)
    invalidation_rules: ClassVar[tuple[str, ...]] = ("Close beyond manipulation extreme or Asian range invalid.",)
    regime_requirements: ClassVar[tuple[str, ...]] = ("VOLATILE", "TRENDING_UP", "TRENDING_DOWN")
    session_requirements: ClassVar[tuple[str, ...]] = ("LONDON", "NEW_YORK", "LONDON_NY_OVERLAP")
    default_params: ClassVar[dict[str, Any]] = {
        "min_asia_range_pips": 8.0,
        "max_asia_range_pips": 65.0,
        "atr_period": 14,
        "sl_buffer_atr": 0.25,
        "min_rr": 2.0,
        "target_rr": 2.2,
        "max_spread_points": 25.0,
        "expiry_minutes": 60,
    }

    def evaluate(self, context: StrategyContext) -> TradeProposal | None:
        p = self._params
        if not self.is_market_open(context) or not self.check_spread_allowed(context):
            return None
        sess_ctx = context.resolve_session_context(self._session_engine)
        if sess_ctx.session.name not in ("LONDON", "NEW_YORK", "LONDON_NY_OVERLAP"):
            return None

        tf_name, df = context.resolve_bars(
            context.primary_timeframe, self.default_mtf_preset.setup, Timeframe.M15, Timeframe.H1
        )
        if len(df) < 20:
            return None
        asia = _completed_asian_range(df, self._session_engine, context.as_of_utc)
        if asia is None:
            return None
        asia_high, asia_low, asia_open, asia_close = asia
        asia_range = asia_high - asia_low
        range_pips = asia_range / context.pip_size if context.pip_size > 0.0 else 0.0
        if range_pips < float(p["min_asia_range_pips"]) or range_pips > float(p["max_asia_range_pips"]):
            return None

        atr_now = float(calc_atr(df, int(p["atr_period"])).iloc[-1])
        if not math.isfinite(atr_now) or atr_now <= 0.0:
            return None

        open_now = float(df["open"].iloc[-1])
        high_now = float(df["high"].iloc[-1])
        low_now = float(df["low"].iloc[-1])
        close_now = float(df["close"].iloc[-1])
        buf = float(p["sl_buffer_atr"]) * atr_now

        side: OrderSide | None = None
        sl = tp = 0.0
        event_desc = ""

        # Manipulation sweep above Asian High -> bearish distribution reclaim.
        if high_now > asia_high and asia_low < close_now < asia_high and close_now < open_now:
            side = OrderSide.SELL
            sl = high_now + buf
            risk = sl - close_now
            tp = min(asia_low, close_now - max(float(p["min_rr"]), float(p["target_rr"])) * risk)
            event_desc = "ASIA_HIGH_EXCURSION_RECLAIM"
        # Manipulation sweep below Asian Low -> bullish distribution reclaim.
        elif low_now < asia_low and asia_low < close_now < asia_high and close_now > open_now:
            side = OrderSide.BUY
            sl = low_now - buf
            risk = close_now - sl
            tp = max(asia_high, close_now + max(float(p["min_rr"]), float(p["target_rr"])) * risk)
            event_desc = "ASIA_LOW_EXCURSION_RECLAIM"

        if side is None:
            return None

        evidence = [
            default_evidence(
                "B01_GHOST",
                tf_name,
                "PO3_AMD",
                f"{event_desc} against completed Asian range [{round_price(asia_low, context.point)}, {round_price(asia_high, context.point)}] ({range_pips:.1f} pips).",
                confidence=0.68,
                metrics={
                    "asia_high": round(asia_high, 6),
                    "asia_low": round(asia_low, 6),
                    "asia_range_pips": round(range_pips, 2),
                    "asia_close_utc": ensure_utc(asia_close).isoformat(),
                    "event": event_desc,
                },
            )
        ]
        return build_trade_proposal(
            strategy_id=self.strategy_id,
            strategy_version=self.version,
            context=context,
            side=side,
            proposed_entry=close_now,
            stop_loss=sl,
            take_profit=tp,
            evidence=evidence,
            invalidation_condition=f"Close beyond manipulation extreme {round_price(sl, context.point)}.",
            min_rr=float(p["min_rr"]),
            expiry_minutes=int(p["expiry_minutes"]),
        )


class ICTJudasSwingStrategy(BaseStrategy):
    """London/NY open false excursion beyond pre-session extreme + MSS reclaim."""

    strategy_id: ClassVar[str] = "ict_judas_swing"
    display_name: ClassVar[str] = "ICT Judas Swing"
    version: ClassVar[str] = "0.9.0"
    status: ClassVar[StrategyStatus] = StrategyStatus.EXPERIMENTAL
    default_mtf_preset: ClassVar[Any] = MTF_INTRADAY
    description: ClassVar[str] = (
        "Detects false opening excursions beyond the pre-session reference range during "
        "LONDON_OPEN or NY_AM Kill Zones followed by a reclaim close and opposite minor swing break."
    )
    entry_rules: ClassVar[tuple[str, ...]] = (
        "Active LONDON_OPEN or NY_AM Kill Zone.",
        "Price sweeps prior pre-session reference high/low and closes back inside with minor MSS.",
    )
    exit_rules: ClassVar[tuple[str, ...]] = ("SL beyond Judas extreme; TP >= 2.0 RR.",)
    invalidation_rules: ClassVar[tuple[str, ...]] = ("Outside Kill Zone or close beyond Judas extreme.",)
    regime_requirements: ClassVar[tuple[str, ...]] = ("VOLATILE", "RANGING", "TRENDING_UP", "TRENDING_DOWN")
    session_requirements: ClassVar[tuple[str, ...]] = ("LONDON_OPEN", "NY_AM")
    default_params: ClassVar[dict[str, Any]] = {
        "ref_bars": 12,
        "swing_left": 2,
        "swing_right": 2,
        "atr_period": 14,
        "sl_buffer_atr": 0.25,
        "min_rr": 2.0,
        "target_rr": 2.2,
        "max_spread_points": 20.0,
        "expiry_minutes": 45,
    }

    def evaluate(self, context: StrategyContext) -> TradeProposal | None:
        p = self._params
        if not self.is_market_open(context) or not self.check_spread_allowed(context):
            return None
        sess_ctx = context.resolve_session_context(self._session_engine)
        judas_kzs = [kz for kz in sess_ctx.active_kill_zones if kz in ("LONDON_OPEN", "NY_AM")]
        if not judas_kzs:
            return None

        tf_name, df = context.resolve_bars(
            context.primary_timeframe, self.default_mtf_preset.entry, self.default_mtf_preset.setup, Timeframe.M15
        )
        ref_n = int(p["ref_bars"])
        if len(df) < ref_n + 15:
            return None

        atr_now = float(calc_atr(df, int(p["atr_period"])).iloc[-1])
        if not math.isfinite(atr_now) or atr_now <= 0.0:
            return None

        ref_slice = df.iloc[-(ref_n + 1) : -1]
        ref_high = float(ref_slice["high"].max())
        ref_low = float(ref_slice["low"].min())
        open_now = float(df["open"].iloc[-1])
        high_now = float(df["high"].iloc[-1])
        low_now = float(df["low"].iloc[-1])
        close_now = float(df["close"].iloc[-1])
        buf = float(p["sl_buffer_atr"]) * atr_now

        swings = find_confirmed_swings(
            df.iloc[:-1],
            left_bars=int(p["swing_left"]),
            right_bars=int(p["swing_right"]),
            as_of_utc=context.as_of_utc - timedelta(seconds=1),
        )
        lows = [s for s in swings if s.kind == "LOW"]
        highs = [s for s in swings if s.kind == "HIGH"]

        side: OrderSide | None = None
        sl = tp = 0.0
        reason = ""

        if high_now > ref_high and close_now < ref_high and close_now < open_now:
            if not lows or close_now <= lows[-1].price or close_now < ref_high - 0.15 * (ref_high - ref_low):
                side = OrderSide.SELL
                sl = high_now + buf
                risk = sl - close_now
                tp = close_now - max(float(p["min_rr"]), float(p["target_rr"])) * risk
                reason = "BEARISH_JUDAS_HIGH_SWEEP"
        elif low_now < ref_low and close_now > ref_low and close_now > open_now:
            if not highs or close_now >= highs[-1].price or close_now > ref_low + 0.15 * (ref_high - ref_low):
                side = OrderSide.BUY
                sl = low_now - buf
                risk = close_now - sl
                tp = close_now + max(float(p["min_rr"]), float(p["target_rr"])) * risk
                reason = "BULLISH_JUDAS_LOW_SWEEP"

        if side is None:
            return None

        evidence = [
            default_evidence(
                "B01_GHOST",
                tf_name,
                "JUDAS_SWING",
                f"{reason} during {judas_kzs[0]} Kill Zone against prior {ref_n}-bar range [{round_price(ref_low, context.point)}, {round_price(ref_high, context.point)}].",
                confidence=0.67,
                metrics={"kill_zone": judas_kzs[0], "ref_high": round(ref_high, 6), "ref_low": round(ref_low, 6)},
            )
        ]
        return build_trade_proposal(
            strategy_id=self.strategy_id,
            strategy_version=self.version,
            context=context,
            side=side,
            proposed_entry=close_now,
            stop_loss=sl,
            take_profit=tp,
            evidence=evidence,
            invalidation_condition=f"Closed bar beyond Judas extreme {round_price(sl, context.point)}.",
            min_rr=float(p["min_rr"]),
            expiry_minutes=int(p["expiry_minutes"]),
        )


class TurtleSoupStrategy(BaseStrategy):
    """20-bar Donchian false breakout with close back inside the range."""

    strategy_id: ClassVar[str] = "turtle_soup"
    display_name: ClassVar[str] = "Turtle Soup (20-Bar False Breakout)"
    version: ClassVar[str] = "0.9.0"
    status: ClassVar[StrategyStatus] = StrategyStatus.EXPERIMENTAL
    default_mtf_preset: ClassVar[Any] = MTF_INTRADAY
    description: ClassVar[str] = (
        "Objective fade of a 20-bar high or low false breakout where price pierces the prior "
        "channel extreme and closes strictly back inside."
    )
    entry_rules: ClassVar[tuple[str, ...]] = (
        "Prior 20-bar high/low computed strictly from bars [t-20 .. t-1].",
        "Current bar wicks past 20-bar extreme by >= min_pierce_atr and closes back inside.",
    )
    exit_rules: ClassVar[tuple[str, ...]] = ("SL beyond false-breakout extreme; TP >= 2.0 RR.",)
    invalidation_rules: ClassVar[tuple[str, ...]] = ("Close outside the swept 20-bar extreme.",)
    regime_requirements: ClassVar[tuple[str, ...]] = ("RANGING", "VOLATILE")
    session_requirements: ClassVar[tuple[str, ...]] = ("LONDON", "NEW_YORK", "LONDON_NY_OVERLAP", "ASIA")
    default_params: ClassVar[dict[str, Any]] = {
        "lookback_bars": 20,
        "atr_period": 14,
        "min_pierce_atr": 0.05,
        "sl_buffer_atr": 0.25,
        "min_rr": 2.0,
        "target_rr": 2.2,
        "max_spread_points": 25.0,
        "expiry_minutes": 45,
    }

    def evaluate(self, context: StrategyContext) -> TradeProposal | None:
        p = self._params
        if not self.is_market_open(context) or not self.check_spread_allowed(context):
            return None

        tf_name, df = context.resolve_bars(
            context.primary_timeframe, self.default_mtf_preset.setup, Timeframe.H1
        )
        lb = int(p["lookback_bars"])
        if len(df) < lb + int(p["atr_period"]) + 2:
            return None

        atr_now = float(calc_atr(df, int(p["atr_period"])).iloc[-1])
        if not math.isfinite(atr_now) or atr_now <= 0.0:
            return None

        prev_high = float(df["high"].shift(1).rolling(lb).max().iloc[-1])
        prev_low = float(df["low"].shift(1).rolling(lb).min().iloc[-1])
        high_now = float(df["high"].iloc[-1])
        low_now = float(df["low"].iloc[-1])
        close_now = float(df["close"].iloc[-1])
        min_pierce = float(p["min_pierce_atr"]) * atr_now
        buf = float(p["sl_buffer_atr"]) * atr_now
        mid = 0.5 * (prev_high + prev_low)

        side: OrderSide | None = None
        sl = tp = 0.0
        swept = 0.0
        if high_now > prev_high + min_pierce and close_now < prev_high:
            side = OrderSide.SELL
            swept = prev_high
            sl = high_now + buf
            risk = sl - close_now
            tp = min(mid, close_now - max(float(p["min_rr"]), float(p["target_rr"])) * risk)
        elif low_now < prev_low - min_pierce and close_now > prev_low:
            side = OrderSide.BUY
            swept = prev_low
            sl = low_now - buf
            risk = close_now - sl
            tp = max(mid, close_now + max(float(p["min_rr"]), float(p["target_rr"])) * risk)

        if side is None:
            return None

        evidence = [
            default_evidence(
                "B03_CANDLE",
                tf_name,
                "TURTLE_SOUP_FALSE_BREAKOUT",
                f"20-bar channel extreme {round_price(swept, context.point)} pierced and reclaimed back inside.",
                confidence=0.65,
                metrics={"prev_20_high": round(prev_high, 6), "prev_20_low": round(prev_low, 6)},
            )
        ]
        return build_trade_proposal(
            strategy_id=self.strategy_id,
            strategy_version=self.version,
            context=context,
            side=side,
            proposed_entry=close_now,
            stop_loss=sl,
            take_profit=tp,
            evidence=evidence,
            invalidation_condition=f"Closed bar beyond false-breakout wick {round_price(sl, context.point)}.",
            min_rr=float(p["min_rr"]),
            expiry_minutes=int(p["expiry_minutes"]),
        )


ICT_SMC_SUITE_CLASSES: tuple[type[BaseStrategy], ...] = (
    ICTSilverBulletStrategy,
    SMCLiquiditySweepStrategy,
    ICTOTEStrategy,
    ICTPowerOfThreeStrategy,
    ICTJudasSwingStrategy,
    TurtleSoupStrategy,
)

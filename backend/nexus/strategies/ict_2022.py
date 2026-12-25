"""Deep baseline strategy: Objective Deterministic ICT 2022 Model (BASELINE_VALIDATED)."""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any, ClassVar

import numpy as np
import pandas as pd

from nexus.schemas.common import OrderSide, StrategyStatus, Timeframe
from nexus.schemas.trading import PositionInfo, SignalEvidence, TradeProposal
from nexus.strategies.base import (
    KILL_ZONES_PREFERRED,
    MTF_INTRADAY,
    BaseStrategy,
    FVGZone,
    LiquiditySweep,
    StrategyContext,
    SwingPoint,
    build_trade_proposal,
    calc_atr,
    calc_ema,
    default_evidence,
    ensure_utc,
    find_confirmed_fvgs,
    find_confirmed_swings,
    find_liquidity_sweeps,
    round_price,
)


class ICT2022ModelStrategy(BaseStrategy):
    """Objective, deterministic, zero-lookahead ICT 2022 Model.

    Sequence (all events strictly confirmed with ``available_at <= as_of_utc``):
      1. Higher-timeframe directional bias (confirmed swings + EMA).
      2. Objective liquidity sweep (wick excursion beyond prior confirmed BSL/SSL + reclaim close).
         NOTE: Treated purely as a price-action event, NOT proof of institutional manipulation.
      3. Displacement candle + Market Structure Shift (MSS breaking opposite confirmed swing).
      4. Confirmed 3-candle Fair Value Gap (FVG) created during/after the displacement leg.
      5. Kill Zone context preference (optional hard gate via ``require_kill_zone``).
      6. Retracement entry into uninvalidated FVG (MARKET on active tap, or LIMIT at midpoint).
    """

    strategy_id: ClassVar[str] = "ict_2022_model"
    display_name: ClassVar[str] = "ICT 2022 Model (Deterministic Baseline)"
    version: ClassVar[str] = "1.0.0"
    status: ClassVar[StrategyStatus] = StrategyStatus.BASELINE_VALIDATED
    default_mtf_preset: ClassVar[Any] = MTF_INTRADAY
    description: ClassVar[str] = (
        "Objective zero-lookahead ICT 2022 model combining HTF bias, confirmed BSL/SSL sweep "
        "with reclaim close, displacement + opposite swing MSS, uninvalidated FVG retracement "
        "entry, DST-aware Kill Zone preference, invalidation beyond sweep leg, and >=2.0 RR."
    )
    entry_rules: ClassVar[tuple[str, ...]] = (
        "HTF directional bias bullish (for long) or bearish (for short).",
        "Confirmed SSL sweep (long) or BSL sweep (short) within sweep_lookback_bars.",
        "Displacement candle (body >= mult*ATR, body/range >= threshold) + MSS close beyond opposite confirmed swing.",
        "Confirmed uninvalidated FVG on displacement leg; MARKET on tap/reject or LIMIT at FVG midpoint.",
    )
    exit_rules: ClassVar[tuple[str, ...]] = (
        "Hard stop loss beyond sweep extreme / FVG invalidation boundary + ATR buffer.",
        "Take profit at opposing confirmed liquidity pool (>= min_rr) or target_rr projection.",
        "Early exit on opposing confirmed Market Structure Shift.",
    )
    invalidation_rules: ClassVar[tuple[str, ...]] = (
        "Closed bar beyond the swept extreme or FVG far boundary.",
        "Spread exceeds max_spread_points or required Kill Zone inactive (when enabled).",
    )
    regime_requirements: ClassVar[tuple[str, ...]] = ("TRENDING_UP", "TRENDING_DOWN", "VOLATILE")
    session_requirements: ClassVar[tuple[str, ...]] = list(KILL_ZONES_PREFERRED)
    default_params: ClassVar[dict[str, Any]] = {
        "htf_ema_period": 50,
        "swing_left": 2,
        "swing_right": 2,
        "displacement_atr_mult": 1.1,
        "displacement_body_ratio": 0.50,
        "fvg_min_atr_mult": 0.08,
        "sweep_lookback_bars": 35,
        "mss_lookback_bars": 18,
        "max_fvg_age_bars": 12,
        "require_htf_bias": True,
        "require_kill_zone": False,
        "sl_buffer_atr": 0.20,
        "max_sl_atr_mult": 4.0,
        "min_rr": 2.0,
        "target_rr": 2.5,
        "max_spread_points": 25.0,
        "atr_period": 14,
        "expiry_minutes": 60,
        "allow_limit_entry": True,
        "max_limit_distance_atr": 1.5,
    }

    def _compute_htf_bias(
        self, context: StrategyContext, setup_tf: str, setup_df: pd.DataFrame
    ) -> tuple[str, str, dict[str, Any]]:
        p = self._params
        ema_p = int(p["htf_ema_period"])
        candidates = (
            self.default_mtf_preset.context,
            self.default_mtf_preset.structure,
            Timeframe.H4,
            Timeframe.H1,
            setup_tf,
        )
        chosen_tf = setup_tf
        chosen_df = setup_df
        for cand in candidates:
            tf_name, df = context.resolve_bars(cand)
            if len(df) >= ema_p + 5:
                chosen_tf = tf_name
                chosen_df = df
                break

        if len(chosen_df) < 20:
            return "NEUTRAL", chosen_tf, {"reason": "insufficient_htf_bars"}

        close_s = chosen_df["close"]
        actual_period = min(ema_p, max(10, len(chosen_df) - 2))
        ema_s = calc_ema(close_s, actual_period)
        ema_now = float(ema_s.iloc[-1])
        close_now = float(close_s.iloc[-1])
        ema_prev = float(ema_s.iloc[-min(4, len(ema_s) - 1)])

        swings = find_confirmed_swings(
            chosen_df, left_bars=int(p["swing_left"]), right_bars=int(p["swing_right"])
        )
        highs = [s for s in swings if s.kind == "HIGH"]
        lows = [s for s in swings if s.kind == "LOW"]
        swing_bias = "NEUTRAL"
        if len(highs) >= 2 and len(lows) >= 2:
            if highs[-1].price > highs[-2].price and lows[-1].price > lows[-2].price:
                swing_bias = "BULLISH"
            elif highs[-1].price < highs[-2].price and lows[-1].price < lows[-2].price:
                swing_bias = "BEARISH"

        ema_bias = "NEUTRAL"
        if math.isfinite(ema_now) and math.isfinite(ema_prev):
            if close_now > ema_now and ema_now >= ema_prev:
                ema_bias = "BULLISH"
            elif close_now < ema_now and ema_now <= ema_prev:
                ema_bias = "BEARISH"

        if swing_bias == ema_bias and swing_bias != "NEUTRAL":
            bias = swing_bias
        elif ema_bias != "NEUTRAL" and swing_bias == "NEUTRAL":
            bias = ema_bias
        elif swing_bias != "NEUTRAL" and ema_bias == "NEUTRAL":
            bias = swing_bias
        else:
            bias = ema_bias if ema_bias != "NEUTRAL" else "NEUTRAL"

        return bias, chosen_tf, {
            "ema_period": actual_period,
            "ema_bias": ema_bias,
            "swing_bias": swing_bias,
            "close": round(close_now, 6),
            "ema": round(ema_now, 6) if math.isfinite(ema_now) else None,
        }

    def _find_displacement_mss(
        self,
        df: pd.DataFrame,
        atr_vals: np.ndarray,
        swings: list[SwingPoint],
        sweep: LiquiditySweep,
    ) -> tuple[int, float, float, float] | None:
        """Find first causal displacement + MSS bar at/after ``sweep.index``.

        Returns ``(mss_bar_idx, broken_swing_price, body_size, body_ratio)`` or ``None``.
        """
        p = self._params
        n = len(df)
        max_idx = min(n - 1, sweep.index + int(p["mss_lookback_bars"]))
        opens = df["open"].to_numpy(dtype=float)
        highs = df["high"].to_numpy(dtype=float)
        lows = df["low"].to_numpy(dtype=float)
        closes = df["close"].to_numpy(dtype=float)
        ts_series = df["timestamp_utc"]

        target_kind = "HIGH" if sweep.direction == "BULLISH" else "LOW"
        disp_mult = float(p["displacement_atr_mult"])
        disp_ratio = float(p["displacement_body_ratio"])

        for j in range(sweep.index, max_idx + 1):
            atr_j = float(atr_vals[j])
            if not math.isfinite(atr_j) or atr_j <= 0.0:
                continue
            rng = highs[j] - lows[j]
            if rng <= 0.0:
                continue
            body = closes[j] - opens[j]
            abs_body = abs(body)
            ratio = abs_body / rng

            is_disp = abs_body >= disp_mult * atr_j and ratio >= disp_ratio
            if not is_disp:
                continue
            if sweep.direction == "BULLISH" and body <= 0.0:
                continue
            if sweep.direction == "BEARISH" and body >= 0.0:
                continue

            bar_open_ts = ensure_utc(ts_series.iloc[j])
            eligible_swings = [
                s
                for s in swings
                if s.kind == target_kind and s.available_at <= bar_open_ts and s.index < j
            ]
            if not eligible_swings:
                continue
            ref_swing = eligible_swings[-1]
            if sweep.direction == "BULLISH" and closes[j] > ref_swing.price:
                return j, ref_swing.price, float(abs_body), float(ratio)
            if sweep.direction == "BEARISH" and closes[j] < ref_swing.price:
                return j, ref_swing.price, float(abs_body), float(ratio)
        return None

    def _find_target_liquidity(
        self,
        swings: list[SwingPoint],
        side: OrderSide,
        entry: float,
        risk: float,
        min_rr: float,
        target_rr: float,
    ) -> tuple[float, str]:
        if side == OrderSide.BUY:
            candidates = sorted(s.price for s in swings if s.kind == "HIGH" and s.price > entry)
            for lvl in candidates:
                rr = (lvl - entry) / risk
                if min_rr <= rr <= 5.0:
                    return lvl, f"OPPOSING_BSL@{lvl:.5f}"
            return entry + target_rr * risk, f"FIXED_{target_rr:.1f}R_PROJECTION"

        candidates = sorted(
            (s.price for s in swings if s.kind == "LOW" and s.price < entry), reverse=True
        )
        for lvl in candidates:
            rr = (entry - lvl) / risk
            if min_rr <= rr <= 5.0:
                return lvl, f"OPPOSING_SSL@{lvl:.5f}"
        return entry - target_rr * risk, f"FIXED_{target_rr:.1f}R_PROJECTION"

    def evaluate(self, context: StrategyContext) -> TradeProposal | None:
        p = self._params
        if not self.is_market_open(context):
            return None
        if not self.check_spread_allowed(context):
            return None

        sess_ctx = context.resolve_session_context(self._session_engine)
        active_kzs = [kz for kz in sess_ctx.active_kill_zones if kz in KILL_ZONES_PREFERRED]
        in_kill_zone = len(active_kzs) > 0
        if bool(p["require_kill_zone"]) and not in_kill_zone:
            return None

        setup_tf, df = context.resolve_bars(
            context.primary_timeframe,
            self.default_mtf_preset.setup,
            self.default_mtf_preset.entry,
            Timeframe.H1,
        )
        min_bars = max(int(p["atr_period"]), int(p["swing_left"]) + int(p["swing_right"]) + 10, 30)
        if len(df) < min_bars:
            return None

        atr_s = calc_atr(df, int(p["atr_period"]))
        atr_vals = atr_s.to_numpy(dtype=float)
        atr_now = float(atr_vals[-1])
        if not math.isfinite(atr_now) or atr_now <= 0.0:
            return None

        htf_bias, htf_tf, htf_metrics = self._compute_htf_bias(context, setup_tf, df)
        swings = find_confirmed_swings(
            df, left_bars=int(p["swing_left"]), right_bars=int(p["swing_right"]), as_of_utc=context.as_of_utc
        )
        if len(swings) < 4:
            return None

        sweeps = find_liquidity_sweeps(df, swings=swings, as_of_utc=context.as_of_utc)
        if not sweeps:
            return None

        n = len(df)
        min_sweep_idx = max(0, n - 1 - int(p["sweep_lookback_bars"]))
        recent_sweeps = [sw for sw in reversed(sweeps) if sw.index >= min_sweep_idx]
        if not recent_sweeps:
            return None

        fvgs = find_confirmed_fvgs(
            df,
            min_atr_mult=float(p["fvg_min_atr_mult"]),
            atr_period=int(p["atr_period"]),
            as_of_utc=context.as_of_utc,
        )

        bar_low = float(df["low"].iloc[-1])
        bar_high = float(df["high"].iloc[-1])
        bar_close = float(df["close"].iloc[-1])
        bar_open = float(df["open"].iloc[-1])
        cutoff = ensure_utc(context.as_of_utc)

        for sw in recent_sweeps:
            if bool(p["require_htf_bias"]) and htf_bias != sw.direction:
                continue

            mss = self._find_displacement_mss(df, atr_vals, swings, sw)
            if mss is None:
                continue
            mss_idx, broken_lvl, disp_body, disp_ratio = mss

            # Pick the most recent uninvalidated FVG created along/after the sweep -> MSS leg.
            leg_fvgs = [
                z
                for z in fvgs
                if z.direction == sw.direction
                and z.invalidated_at is None
                and z.available_at <= cutoff
                and sw.index <= z.index <= min(n - 1, mss_idx + 3)
                and (n - 1 - z.index) <= int(p["max_fvg_age_bars"])
            ]
            if not leg_fvgs:
                continue
            fvg: FVGZone = leg_fvgs[-1]

            side = OrderSide.BUY if sw.direction == "BULLISH" else OrderSide.SELL
            entry_type: str = "MARKET"
            proposed_entry: float | None = None

            if side == OrderSide.BUY:
                tapped_now = bar_low <= fvg.high and bar_close >= fvg.low
                if tapped_now and bar_close >= bar_open:
                    entry_type = "MARKET"
                    proposed_entry = bar_close
                elif (
                    bool(p["allow_limit_entry"])
                    and bar_close > fvg.midpoint
                    and (bar_close - fvg.midpoint) <= float(p["max_limit_distance_atr"]) * atr_now
                    and (n - 1 - fvg.index) <= 4
                ):
                    entry_type = "LIMIT"
                    proposed_entry = fvg.midpoint
            else:
                tapped_now = bar_high >= fvg.low and bar_close <= fvg.high
                if tapped_now and bar_close <= bar_open:
                    entry_type = "MARKET"
                    proposed_entry = bar_close
                elif (
                    bool(p["allow_limit_entry"])
                    and bar_close < fvg.midpoint
                    and (fvg.midpoint - bar_close) <= float(p["max_limit_distance_atr"]) * atr_now
                    and (n - 1 - fvg.index) <= 4
                ):
                    entry_type = "LIMIT"
                    proposed_entry = fvg.midpoint

            if proposed_entry is None:
                continue

            buf = float(p["sl_buffer_atr"]) * atr_now
            min_risk = max(context.min_stop_distance, 0.5 * atr_now, context.spread_price * 2.5)
            max_risk = float(p["max_sl_atr_mult"]) * atr_now

            if side == OrderSide.BUY:
                sl = min(sw.sweep_extreme, fvg.low) - buf
                risk = proposed_entry - sl
                if risk < min_risk:
                    sl = proposed_entry - min_risk
                    risk = min_risk
                if risk > max_risk:
                    continue
            else:
                sl = max(sw.sweep_extreme, fvg.high) + buf
                risk = sl - proposed_entry
                if risk < min_risk:
                    sl = proposed_entry + min_risk
                    risk = min_risk
                if risk > max_risk:
                    continue

            tp, tp_source = self._find_target_liquidity(
                swings,
                side,
                proposed_entry,
                risk,
                min_rr=float(p["min_rr"]),
                target_rr=float(p["target_rr"]),
            )
            invalidation = (
                f"Closed bar beyond sweep extreme {round_price(sl, context.point)} or FVG "
                f"[{round_price(fvg.low, context.point)}, {round_price(fvg.high, context.point)}] invalidated."
            )

            kz_label = ",".join(active_kzs) if active_kzs else "OUTSIDE_KILL_ZONE"
            evidence: list[SignalEvidence] = [
                default_evidence(
                    "ICT_HTF_BIAS",
                    htf_tf,
                    "HTF_BIAS",
                    f"{htf_tf} bias={htf_bias} aligned with {side.value} setup.",
                    confidence=0.78 if htf_bias == sw.direction else 0.50,
                    metrics={"htf_bias": htf_bias, **htf_metrics},
                ),
                default_evidence(
                    "B01_GHOST",
                    setup_tf,
                    "LIQUIDITY_SWEEP",
                    (
                        f"Objective {sw.source} excursion at {round_price(sw.swept_level, context.point)} "
                        f"to {round_price(sw.sweep_extreme, context.point)} with reclaim close "
                        "(price-action event, not proof of manipulation)."
                    ),
                    confidence=0.76,
                    metrics={
                        "source": sw.source,
                        "swept_level": round(sw.swept_level, 6),
                        "sweep_extreme": round(sw.sweep_extreme, 6),
                        "available_at": sw.available_at.isoformat(),
                    },
                ),
                default_evidence(
                    "B02_PHANTOM",
                    setup_tf,
                    "MSS_DISPLACEMENT",
                    (
                        f"Confirmed displacement ({disp_body / atr_now:.2f} ATR, body ratio {disp_ratio:.2f}) "
                        f"with MSS close past {round_price(broken_lvl, context.point)}."
                    ),
                    confidence=0.80,
                    metrics={
                        "broken_swing_price": round(broken_lvl, 6),
                        "disp_atr_mult": round(disp_body / atr_now, 3),
                        "body_ratio": round(disp_ratio, 3),
                        "mss_bar_index": mss_idx,
                    },
                ),
                default_evidence(
                    "B02_PHANTOM",
                    setup_tf,
                    "FVG_RETRACEMENT_ENTRY",
                    (
                        f"{fvg.direction} FVG [{round_price(fvg.low, context.point)}, "
                        f"{round_price(fvg.high, context.point)}] uninvalidated; {entry_type} entry; TP={tp_source}."
                    ),
                    confidence=0.78 if entry_type == "MARKET" else 0.72,
                    metrics={
                        "fvg_low": round(fvg.low, 6),
                        "fvg_high": round(fvg.high, 6),
                        "fvg_midpoint": round(fvg.midpoint, 6),
                        "fvg_available_at": fvg.available_at.isoformat(),
                        "entry_type": entry_type,
                        "tp_source": tp_source,
                    },
                ),
                default_evidence(
                    "SESSION_ENGINE",
                    setup_tf,
                    "KILL_ZONE_CONTEXT",
                    f"Session={sess_ctx.session.name}; KillZone={kz_label}.",
                    confidence=0.82 if in_kill_zone else 0.52,
                    metrics={
                        "session": sess_ctx.session.name,
                        "in_kill_zone": in_kill_zone,
                        "kill_zones": kz_label,
                    },
                ),
            ]

            proposal = build_trade_proposal(
                strategy_id=self.strategy_id,
                strategy_version=self.version,
                context=context,
                side=side,
                proposed_entry=proposed_entry,
                stop_loss=sl,
                take_profit=tp,
                evidence=evidence,
                invalidation_condition=invalidation,
                entry_type=entry_type,  # type: ignore[arg-type]
                min_rr=float(p["min_rr"]),
                expiry_minutes=int(p["expiry_minutes"]),
            )
            if proposal is not None:
                return proposal

        return None

    def check_exit(self, position: PositionInfo, context: StrategyContext) -> str | None:
        p = self._params
        setup_tf, df = context.resolve_bars(
            context.primary_timeframe, self.default_mtf_preset.setup, Timeframe.H1
        )
        if len(df) < 15:
            return None
        swings = find_confirmed_swings(
            df, left_bars=int(p["swing_left"]), right_bars=int(p["swing_right"]), as_of_utc=context.as_of_utc
        )
        if not swings:
            return None
        close_now = float(df["close"].iloc[-1])
        bar_open_ts = ensure_utc(df["timestamp_utc"].iloc[-1])
        if position.side == OrderSide.BUY:
            lows = [s for s in swings if s.kind == "LOW" and s.available_at <= bar_open_ts]
            if lows and close_now < lows[-1].price:
                return f"{setup_tf} opposing bearish MSS close below {round_price(lows[-1].price, context.point)}"
        else:
            highs = [s for s in swings if s.kind == "HIGH" and s.available_at <= bar_open_ts]
            if highs and close_now > highs[-1].price:
                return f"{setup_tf} opposing bullish MSS close above {round_price(highs[-1].price, context.point)}"
        return None

"""Deep baseline strategy: Multi-Timeframe EMA Trend Following (BASELINE_VALIDATED)."""

from __future__ import annotations

import math
from typing import Any, ClassVar

from nexus.schemas.common import OrderSide, StrategyStatus, Timeframe
from nexus.schemas.trading import PositionInfo, SignalEvidence, TradeProposal
from nexus.strategies.base import (
    MTF_INTRADAY,
    BaseStrategy,
    StrategyContext,
    build_trade_proposal,
    calc_atr,
    calc_ema,
    calc_rsi,
    default_evidence,
    round_price,
)


class EMATrendFollowingStrategy(BaseStrategy):
    """Multi-timeframe EMA crossover/pullback trend strategy with ATR & cost gates.

    All computations use strictly closed bars with ``close_time_utc <= as_of_utc``.
    """

    strategy_id: ClassVar[str] = "ema_trend_following"
    display_name: ClassVar[str] = "EMA Trend Following (MTF Baseline)"
    version: ClassVar[str] = "1.0.0"
    status: ClassVar[StrategyStatus] = StrategyStatus.BASELINE_VALIDATED
    default_mtf_preset: ClassVar[Any] = MTF_INTRADAY
    description: ClassVar[str] = (
        "Deterministic multi-timeframe EMA trend-following baseline aligning entry-timeframe "
        "EMA crossovers or pullbacks with higher-timeframe EMA structure and slope, gated by "
        "ATR volatility bounds, spread ceiling, RSI confirmation, and minimum 2.0 planned RR."
    )
    entry_rules: ClassVar[tuple[str, ...]] = (
        "HTF EMA fast > slow with positive slow-EMA slope and close > slow EMA (mirror for short).",
        "Entry TF fresh fast/slow EMA crossover OR pullback touch near fast EMA with directional close.",
        "RSI within non-exhausted momentum band (default 45-72 long, 28-55 short).",
        "ATR within [min_atr_pips, max_atr_pips] and spread/ATR <= max_spread_to_atr_ratio.",
    )
    exit_rules: ClassVar[tuple[str, ...]] = (
        "Hard stop loss at structural swing/ATR level (never widened).",
        "Take profit >= 2.0 planned RR (default 2.2R).",
        "Early exit on confirmed opposing fast/slow EMA crossover with close beyond slow EMA.",
    )
    invalidation_rules: ClassVar[tuple[str, ...]] = (
        "Close beyond stop loss or structural swing low/high.",
        "Spread exceeds max_spread_points or HTF EMA trend flips against entry direction.",
    )
    regime_requirements: ClassVar[tuple[str, ...]] = ("TRENDING_UP", "TRENDING_DOWN")
    session_requirements: ClassVar[tuple[str, ...]] = (
        "LONDON",
        "NEW_YORK",
        "LONDON_NY_OVERLAP",
        "ASIA",
    )
    default_params: ClassVar[dict[str, Any]] = {
        "fast_ema": 9,
        "slow_ema": 21,
        "htf_ema_fast": 20,
        "htf_ema_slow": 50,
        "slope_lookback": 3,
        "atr_period": 14,
        "min_atr_pips": 1.0,
        "max_atr_pips": 80.0,
        "max_spread_points": 25.0,
        "max_spread_to_atr_ratio": 0.30,
        "sl_atr_mult": 1.5,
        "max_sl_atr_mult": 3.0,
        "swing_sl_lookback": 5,
        "min_rr": 2.0,
        "target_rr": 2.2,
        "pullback_tolerance_atr": 0.35,
        "rsi_period": 14,
        "rsi_buy_min": 45.0,
        "rsi_buy_max": 72.0,
        "rsi_sell_min": 28.0,
        "rsi_sell_max": 55.0,
        "allowed_sessions": ["LONDON", "NEW_YORK", "LONDON_NY_OVERLAP", "ASIA"],
        "expiry_minutes": 30,
    }

    def _resolve_htf_bias(
        self, context: StrategyContext, entry_tf: str, entry_df: Any
    ) -> tuple[str | None, str, float, float, float]:
        """Return ``(bias, htf_tf_name, htf_fast, htf_slow, htf_slope)`` causally."""
        p = self._params
        min_bars = int(p["htf_ema_slow"]) + int(p["slope_lookback"]) + 2
        candidates = (
            self.default_mtf_preset.context,
            self.default_mtf_preset.structure,
            Timeframe.H4,
            Timeframe.H1,
            entry_tf,
        )
        chosen_tf = entry_tf
        chosen_df = entry_df
        for cand in candidates:
            tf_name, df = context.resolve_bars(cand)
            if len(df) >= min_bars:
                chosen_tf = tf_name
                chosen_df = df
                break

        if len(chosen_df) < min_bars:
            return None, chosen_tf, math.nan, math.nan, math.nan

        fast_s = calc_ema(chosen_df["close"], int(p["htf_ema_fast"]))
        slow_s = calc_ema(chosen_df["close"], int(p["htf_ema_slow"]))
        lb = int(p["slope_lookback"])
        htf_fast = float(fast_s.iloc[-1])
        htf_slow = float(slow_s.iloc[-1])
        htf_slow_prev = float(slow_s.iloc[-1 - lb])
        htf_close = float(chosen_df["close"].iloc[-1])
        if not all(math.isfinite(x) for x in (htf_fast, htf_slow, htf_slow_prev, htf_close)):
            return None, chosen_tf, htf_fast, htf_slow, math.nan

        slope = htf_slow - htf_slow_prev
        if htf_fast > htf_slow and slope > 0.0 and htf_close > htf_slow:
            return "BULLISH", chosen_tf, htf_fast, htf_slow, slope
        if htf_fast < htf_slow and slope < 0.0 and htf_close < htf_slow:
            return "BEARISH", chosen_tf, htf_fast, htf_slow, slope
        return "NEUTRAL", chosen_tf, htf_fast, htf_slow, slope

    def evaluate(self, context: StrategyContext) -> TradeProposal | None:
        p = self._params
        if not self.is_market_open(context):
            return None
        if not self.check_spread_allowed(context):
            return None

        sess_ctx = context.resolve_session_context(self._session_engine)
        sess_name = context.session_info.name if context.session_info is not None else sess_ctx.session.name
        if sess_name not in p["allowed_sessions"]:
            return None

        entry_tf, entry_df = context.resolve_bars(
            context.primary_timeframe,
            self.default_mtf_preset.entry,
            self.default_mtf_preset.setup,
            Timeframe.H1,
        )
        min_entry_bars = max(int(p["slow_ema"]), int(p["atr_period"]), int(p["rsi_period"])) + 5
        if len(entry_df) < min_entry_bars:
            return None

        close = entry_df["close"]
        open_ = entry_df["open"]
        high = entry_df["high"]
        low = entry_df["low"]

        ema_fast_s = calc_ema(close, int(p["fast_ema"]))
        ema_slow_s = calc_ema(close, int(p["slow_ema"]))
        atr_s = calc_atr(entry_df, int(p["atr_period"]))
        rsi_s = calc_rsi(close, int(p["rsi_period"]))

        fast_now, fast_prev = float(ema_fast_s.iloc[-1]), float(ema_fast_s.iloc[-2])
        slow_now, slow_prev = float(ema_slow_s.iloc[-1]), float(ema_slow_s.iloc[-2])
        atr_now = float(atr_s.iloc[-1])
        rsi_now = float(rsi_s.iloc[-1])
        close_now = float(close.iloc[-1])
        open_now = float(open_.iloc[-1])
        high_now = float(high.iloc[-1])
        low_now = float(low.iloc[-1])

        if not all(
            math.isfinite(x)
            for x in (fast_now, fast_prev, slow_now, slow_prev, atr_now, rsi_now, close_now)
        ) or atr_now <= 0.0:
            return None

        pip_size = context.pip_size if context.pip_size > 0.0 else 0.0001
        atr_pips = atr_now / pip_size
        if atr_pips < float(p["min_atr_pips"]) or atr_pips > float(p["max_atr_pips"]):
            return None

        spread_price = context.spread_price
        spread_to_atr = spread_price / atr_now if atr_now > 0.0 else 1.0
        if spread_to_atr > float(p["max_spread_to_atr_ratio"]):
            return None

        htf_bias, htf_tf, htf_fast, htf_slow, htf_slope = self._resolve_htf_bias(
            context, entry_tf, entry_df
        )
        if htf_bias not in ("BULLISH", "BEARISH"):
            return None

        tol = float(p["pullback_tolerance_atr"]) * atr_now
        trigger_type: str | None = None
        side: OrderSide | None = None

        if htf_bias == "BULLISH":
            is_cross = fast_prev <= slow_prev and fast_now > slow_now and close_now > open_now
            is_pullback = (
                fast_now > slow_now
                and low_now <= fast_now + tol
                and close_now > fast_now
                and close_now > open_now
                and float(p["rsi_buy_min"]) <= rsi_now <= float(p["rsi_buy_max"])
            )
            if is_cross and float(p["rsi_buy_min"]) <= rsi_now <= float(p["rsi_buy_max"]):
                side = OrderSide.BUY
                trigger_type = "EMA_BULLISH_CROSSOVER"
            elif is_pullback:
                side = OrderSide.BUY
                trigger_type = "EMA_BULLISH_PULLBACK"
        else:
            is_cross = fast_prev >= slow_prev and fast_now < slow_now and close_now < open_now
            is_pullback = (
                fast_now < slow_now
                and high_now >= fast_now - tol
                and close_now < fast_now
                and close_now < open_now
                and float(p["rsi_sell_min"]) <= rsi_now <= float(p["rsi_sell_max"])
            )
            if is_cross and float(p["rsi_sell_min"]) <= rsi_now <= float(p["rsi_sell_max"]):
                side = OrderSide.SELL
                trigger_type = "EMA_BEARISH_CROSSOVER"
            elif is_pullback:
                side = OrderSide.SELL
                trigger_type = "EMA_BEARISH_PULLBACK"

        if side is None or trigger_type is None:
            return None

        sl_lb = max(2, int(p["swing_sl_lookback"]))
        sl_atr_dist = float(p["sl_atr_mult"]) * atr_now
        min_risk = max(context.min_stop_distance, 0.8 * atr_now, spread_price * 2.5)
        max_risk = float(p["max_sl_atr_mult"]) * atr_now
        target_rr = max(float(p["min_rr"]), float(p["target_rr"]))

        if side == OrderSide.BUY:
            struct_sl = float(low.iloc[-sl_lb:].min()) - 0.15 * atr_now
            atr_sl = close_now - sl_atr_dist
            sl = min(struct_sl, atr_sl)
            risk = close_now - sl
            if risk < min_risk:
                sl = close_now - min_risk
                risk = min_risk
            if risk > max_risk:
                return None
            tp = close_now + target_rr * risk
            invalidation = (
                f"Closed bar below structural/ATR stop {round_price(sl, context.point)} "
                f"or {htf_tf} EMA{p['htf_ema_fast']}/EMA{p['htf_ema_slow']} trend flip bearish."
            )
        else:
            struct_sl = float(high.iloc[-sl_lb:].max()) + 0.15 * atr_now
            atr_sl = close_now + sl_atr_dist
            sl = max(struct_sl, atr_sl)
            risk = sl - close_now
            if risk < min_risk:
                sl = close_now + min_risk
                risk = min_risk
            if risk > max_risk:
                return None
            tp = close_now - target_rr * risk
            invalidation = (
                f"Closed bar above structural/ATR stop {round_price(sl, context.point)} "
                f"or {htf_tf} EMA{p['htf_ema_fast']}/EMA{p['htf_ema_slow']} trend flip bullish."
            )

        ema_sep_atr = abs(fast_now - slow_now) / atr_now
        evidence: list[SignalEvidence] = [
            default_evidence(
                "EMA_TREND_HTF",
                htf_tf,
                "HTF_TREND_ALIGNMENT",
                f"{htf_tf} EMA{p['htf_ema_fast']}/{p['htf_ema_slow']} {htf_bias} with positive directional slope.",
                confidence=min(0.90, 0.62 + 0.12 * min(1.0, abs(htf_fast - htf_slow) / atr_now)),
                metrics={
                    "htf_bias": htf_bias,
                    "htf_ema_fast": round(htf_fast, 6),
                    "htf_ema_slow": round(htf_slow, 6),
                    "htf_slope": round(htf_slope, 8),
                },
            ),
            default_evidence(
                "EMA_TREND_ENTRY",
                entry_tf,
                trigger_type,
                f"{entry_tf} {trigger_type} aligned with {htf_bias} higher-timeframe trend.",
                confidence=0.72 if "CROSSOVER" in trigger_type else 0.66,
                metrics={
                    "ema_fast": round(fast_now, 6),
                    "ema_slow": round(slow_now, 6),
                    "ema_separation_atr": round(ema_sep_atr, 4),
                },
            ),
            default_evidence(
                "QUANT_VOLATILITY",
                entry_tf,
                "ATR_VOLATILITY_COST_FILTER",
                f"ATR={atr_pips:.2f} pips within regime bounds; spread={context.spread_points:.1f} pts ({spread_to_atr:.2%} of ATR).",
                confidence=max(0.50, 0.85 - spread_to_atr),
                metrics={
                    "atr_pips": round(atr_pips, 3),
                    "spread_points": round(context.spread_points, 2),
                    "spread_to_atr": round(spread_to_atr, 4),
                    "session": sess_name,
                },
            ),
            default_evidence(
                "QUANT_MOMENTUM",
                entry_tf,
                "RSI_MOMENTUM_CHECK",
                f"RSI({p['rsi_period']})={rsi_now:.2f} inside non-exhausted {side.value} band.",
                confidence=0.62,
                metrics={"rsi": round(rsi_now, 2)},
            ),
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
            invalidation_condition=invalidation,
            entry_type="MARKET",
            min_rr=float(p["min_rr"]),
            expiry_minutes=int(p["expiry_minutes"]),
        )

    def check_exit(self, position: PositionInfo, context: StrategyContext) -> str | None:
        p = self._params
        entry_tf, entry_df = context.resolve_bars(
            context.primary_timeframe, self.default_mtf_preset.entry, Timeframe.H1
        )
        if len(entry_df) < int(p["slow_ema"]) + 3:
            return None

        close = entry_df["close"]
        fast_s = calc_ema(close, int(p["fast_ema"]))
        slow_s = calc_ema(close, int(p["slow_ema"]))
        atr_s = calc_atr(entry_df, int(p["atr_period"]))
        fast_now, fast_prev = float(fast_s.iloc[-1]), float(fast_s.iloc[-2])
        slow_now, slow_prev = float(slow_s.iloc[-1]), float(slow_s.iloc[-2])
        close_now = float(close.iloc[-1])
        atr_now = float(atr_s.iloc[-1])
        if not all(math.isfinite(x) for x in (fast_now, fast_prev, slow_now, slow_prev, atr_now)):
            return None

        if position.side == OrderSide.BUY:
            if fast_prev >= slow_prev and fast_now < slow_now and close_now < slow_now:
                return f"{entry_tf} bearish EMA{p['fast_ema']}/{p['slow_ema']} crossover exit"
            if close_now < slow_now - 0.5 * atr_now:
                return f"{entry_tf} decisive close >0.5 ATR below EMA{p['slow_ema']}"
        else:
            if fast_prev <= slow_prev and fast_now > slow_now and close_now > slow_now:
                return f"{entry_tf} bullish EMA{p['fast_ema']}/{p['slow_ema']} crossover exit"
            if close_now > slow_now + 0.5 * atr_now:
                return f"{entry_tf} decisive close >0.5 ATR above EMA{p['slow_ema']}"
        return None

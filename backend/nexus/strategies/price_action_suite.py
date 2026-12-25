"""Experimental Price Action & Classic Quantitative strategy suite (ALL EXPERIMENTAL)."""

from __future__ import annotations

import math
from typing import Any, ClassVar

import numpy as np
import pandas as pd

from nexus.schemas.common import OrderSide, StrategyStatus, Timeframe
from nexus.schemas.trading import TradeProposal
from nexus.strategies.base import (
    MTF_INTRADAY,
    MTF_SCALPING,
    MTF_SWING,
    BaseStrategy,
    StrategyContext,
    build_trade_proposal,
    calc_adx,
    calc_atr,
    calc_bb,
    calc_ema,
    calc_rsi,
    calc_sma,
    default_evidence,
    ensure_utc,
    find_confirmed_swings,
    round_price,
)


class BreakoutRetestStrategy(BaseStrategy):
    """Confirmed swing breakout followed by clean retest and rejection close."""

    strategy_id: ClassVar[str] = "breakout_retest"
    display_name: ClassVar[str] = "Breakout & Retest"
    version: ClassVar[str] = "0.9.0"
    status: ClassVar[StrategyStatus] = StrategyStatus.EXPERIMENTAL
    default_mtf_preset: ClassVar[Any] = MTF_INTRADAY
    description: ClassVar[str] = (
        "Detects a decisive close breaking a confirmed swing high/low followed within "
        "breakout_lookback bars by a pullback retest and directional rejection close."
    )
    entry_rules: ClassVar[tuple[str, ...]] = (
        "Decisive breakout close beyond a previously confirmed swing high/low.",
        "Current bar retests broken level within retest_tolerance_atr and closes rejecting in breakout direction.",
    )
    exit_rules: ClassVar[tuple[str, ...]] = ("SL below/above retest candle & broken level; TP >= 2.0 RR.",)
    invalidation_rules: ClassVar[tuple[str, ...]] = ("Re-acceptance close back inside prior range.",)
    regime_requirements: ClassVar[tuple[str, ...]] = ("TRENDING_UP", "TRENDING_DOWN", "VOLATILE")
    session_requirements: ClassVar[tuple[str, ...]] = ("LONDON", "NEW_YORK", "LONDON_NY_OVERLAP")
    default_params: ClassVar[dict[str, Any]] = {
        "swing_left": 3,
        "swing_right": 3,
        "breakout_lookback": 15,
        "retest_tolerance_atr": 0.35,
        "min_breakout_atr": 0.20,
        "atr_period": 14,
        "sl_buffer_atr": 0.30,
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
        if len(df) < 35:
            return None
        atr_now = float(calc_atr(df, int(p["atr_period"])).iloc[-1])
        if not math.isfinite(atr_now) or atr_now <= 0.0:
            return None

        swings = find_confirmed_swings(
            df, left_bars=int(p["swing_left"]), right_bars=int(p["swing_right"]), as_of_utc=context.as_of_utc
        )
        if not swings:
            return None

        closes = df["close"].to_numpy(dtype=float)
        ts_series = df["timestamp_utc"]
        n = len(df)
        lookback = int(p["breakout_lookback"])
        tol = float(p["retest_tolerance_atr"]) * atr_now
        min_brk = float(p["min_breakout_atr"]) * atr_now
        buf = float(p["sl_buffer_atr"]) * atr_now

        open_now = float(df["open"].iloc[-1])
        high_now = float(df["high"].iloc[-1])
        low_now = float(df["low"].iloc[-1])
        close_now = float(df["close"].iloc[-1])

        start_j = max(1, n - 1 - lookback)
        for sp in reversed(swings):
            if sp.index >= n - 2:
                continue
            # Scan causal breakout bars strictly after swing confirmation.
            brk_idx = None
            for j in range(max(start_j, sp.confirm_index + 1), n - 1):
                if sp.available_at > ensure_utc(ts_series.iloc[j]):
                    continue
                if sp.kind == "HIGH" and closes[j - 1] <= sp.price and closes[j] > sp.price + min_brk:
                    brk_idx = j
                    break
                if sp.kind == "LOW" and closes[j - 1] >= sp.price and closes[j] < sp.price - min_brk:
                    brk_idx = j
                    break
            if brk_idx is None:
                continue

            if sp.kind == "HIGH":
                retested = low_now <= sp.price + tol and close_now > sp.price and close_now > open_now
                if retested:
                    sl = min(low_now, sp.price) - buf
                    risk = max(context.min_stop_distance, close_now - sl)
                    if close_now - sl < risk:
                        sl = close_now - risk
                    tp = close_now + max(float(p["min_rr"]), float(p["target_rr"])) * risk
                    ev = [
                        default_evidence(
                            "B03_CANDLE",
                            tf_name,
                            "BREAKOUT_RETEST_BUY",
                            f"Confirmed swing high {round_price(sp.price, context.point)} broken at idx={brk_idx} and retested with bullish close.",
                            confidence=0.69,
                            metrics={"level": round(sp.price, 6), "breakout_index": brk_idx},
                        )
                    ]
                    return build_trade_proposal(
                        strategy_id=self.strategy_id,
                        strategy_version=self.version,
                        context=context,
                        side=OrderSide.BUY,
                        proposed_entry=close_now,
                        stop_loss=sl,
                        take_profit=tp,
                        evidence=ev,
                        invalidation_condition=f"Close back below broken resistance {round_price(sl, context.point)}.",
                        min_rr=float(p["min_rr"]),
                        expiry_minutes=int(p["expiry_minutes"]),
                    )
            else:
                retested = high_now >= sp.price - tol and close_now < sp.price and close_now < open_now
                if retested:
                    sl = max(high_now, sp.price) + buf
                    risk = max(context.min_stop_distance, sl - close_now)
                    if sl - close_now < risk:
                        sl = close_now + risk
                    tp = close_now - max(float(p["min_rr"]), float(p["target_rr"])) * risk
                    ev = [
                        default_evidence(
                            "B03_CANDLE",
                            tf_name,
                            "BREAKOUT_RETEST_SELL",
                            f"Confirmed swing low {round_price(sp.price, context.point)} broken at idx={brk_idx} and retested with bearish close.",
                            confidence=0.69,
                            metrics={"level": round(sp.price, 6), "breakout_index": brk_idx},
                        )
                    ]
                    return build_trade_proposal(
                        strategy_id=self.strategy_id,
                        strategy_version=self.version,
                        context=context,
                        side=OrderSide.SELL,
                        proposed_entry=close_now,
                        stop_loss=sl,
                        take_profit=tp,
                        evidence=ev,
                        invalidation_condition=f"Close back above broken support {round_price(sl, context.point)}.",
                        min_rr=float(p["min_rr"]),
                        expiry_minutes=int(p["expiry_minutes"]),
                    )
        return None


class LondonBreakoutStrategy(BaseStrategy):
    """London open breakout of completed Asian session range."""

    strategy_id: ClassVar[str] = "london_breakout"
    display_name: ClassVar[str] = "London Asian-Range Breakout"
    version: ClassVar[str] = "0.9.0"
    status: ClassVar[StrategyStatus] = StrategyStatus.EXPERIMENTAL
    default_mtf_preset: ClassVar[Any] = MTF_INTRADAY
    description: ClassVar[str] = (
        "Trades decisive breakouts of the completed DST-aware Asian range during the "
        "opening hours of the London session with range-size and spread filters."
    )
    entry_rules: ClassVar[tuple[str, ...]] = (
        "Within first london_window_hours after DST-aware London open.",
        "Completed Asian range strictly within [min_asia_pips, max_asia_pips].",
        "First decisive breakout close above Asian high (BUY) or below Asian low (SELL).",
    )
    exit_rules: ClassVar[tuple[str, ...]] = ("SL at Asian midpoint/opposite bound; TP >= 2.0 RR.",)
    invalidation_rules: ClassVar[tuple[str, ...]] = ("Close back inside Asian range past midpoint.",)
    regime_requirements: ClassVar[tuple[str, ...]] = ("TRENDING_UP", "TRENDING_DOWN", "VOLATILE")
    session_requirements: ClassVar[tuple[str, ...]] = ("LONDON",)
    default_params: ClassVar[dict[str, Any]] = {
        "london_window_hours": 3.0,
        "min_asia_pips": 8.0,
        "max_asia_pips": 55.0,
        "min_body_ratio": 0.45,
        "atr_period": 14,
        "min_rr": 2.0,
        "target_rr": 2.2,
        "max_spread_points": 22.0,
        "expiry_minutes": 45,
    }

    def evaluate(self, context: StrategyContext) -> TradeProposal | None:
        p = self._params
        if not self.is_market_open(context) or not self.check_spread_allowed(context):
            return None
        cutoff = ensure_utc(context.as_of_utc)
        lon_open, _ = self._session_engine.get_session_boundaries(cutoff.date(), "LONDON")
        asia_open, asia_close = self._session_engine.get_session_boundaries(cutoff.date(), "ASIA")
        elapsed_h = (cutoff - lon_open).total_seconds() / 3600.0
        if elapsed_h < 0.0 or elapsed_h > float(p["london_window_hours"]) or asia_close > cutoff:
            return None

        tf_name, df = context.resolve_bars(
            context.primary_timeframe, self.default_mtf_preset.setup, Timeframe.M15, Timeframe.H1
        )
        if len(df) < 10:
            return None

        open_ts = pd.to_datetime(df["timestamp_utc"], utc=True)
        close_ts = pd.to_datetime(df["close_time_utc"], utc=True)
        asia_bars = df.loc[(open_ts >= pd.Timestamp(asia_open)) & (close_ts <= pd.Timestamp(asia_close))]
        if len(asia_bars) < 3:
            return None

        asia_high = float(asia_bars["high"].max())
        asia_low = float(asia_bars["low"].min())
        asia_mid = 0.5 * (asia_high + asia_low)
        range_pips = (asia_high - asia_low) / context.pip_size if context.pip_size > 0.0 else 0.0
        if range_pips < float(p["min_asia_pips"]) or range_pips > float(p["max_asia_pips"]):
            return None

        open_now = float(df["open"].iloc[-1])
        high_now = float(df["high"].iloc[-1])
        low_now = float(df["low"].iloc[-1])
        close_now = float(df["close"].iloc[-1])
        close_prev = float(df["close"].iloc[-2])
        bar_rng = high_now - low_now
        if bar_rng <= 0.0 or abs(close_now - open_now) / bar_rng < float(p["min_body_ratio"]):
            return None

        side: OrderSide | None = None
        sl = tp = 0.0
        if close_prev <= asia_high and close_now > asia_high and close_now > open_now:
            side = OrderSide.BUY
            sl = asia_mid
            risk = close_now - sl
            if risk <= context.min_stop_distance:
                return None
            tp = close_now + max(float(p["min_rr"]), float(p["target_rr"])) * risk
        elif close_prev >= asia_low and close_now < asia_low and close_now < open_now:
            side = OrderSide.SELL
            sl = asia_mid
            risk = sl - close_now
            if risk <= context.min_stop_distance:
                return None
            tp = close_now - max(float(p["min_rr"]), float(p["target_rr"])) * risk

        if side is None:
            return None

        ev = [
            default_evidence(
                "SESSION_ENGINE",
                tf_name,
                "LONDON_RANGE_BREAKOUT",
                f"London open breakout of completed Asian range [{round_price(asia_low, context.point)}, {round_price(asia_high, context.point)}] ({range_pips:.1f} pips).",
                confidence=0.68,
                metrics={"asia_high": round(asia_high, 6), "asia_low": round(asia_low, 6), "range_pips": round(range_pips, 2)},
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
            evidence=ev,
            invalidation_condition=f"Close back past Asian range midpoint {round_price(sl, context.point)}.",
            min_rr=float(p["min_rr"]),
            expiry_minutes=int(p["expiry_minutes"]),
        )


class MeanReversionStrategy(BaseStrategy):
    """Bollinger Band + RSI mean reversion gated to low-ADX ranging regimes."""

    strategy_id: ClassVar[str] = "mean_reversion"
    display_name: ClassVar[str] = "Bollinger/RSI Mean Reversion"
    version: ClassVar[str] = "0.9.0"
    status: ClassVar[StrategyStatus] = StrategyStatus.EXPERIMENTAL
    default_mtf_preset: ClassVar[Any] = MTF_INTRADAY
    description: ClassVar[str] = (
        "Fades Bollinger Band extremes with RSI oversold/overbought exhaustion strictly "
        "when Wilder ADX confirms a ranging regime and TP to mean/opposite band achieves >= 2.0 RR."
    )
    entry_rules: ClassVar[tuple[str, ...]] = (
        "ADX <= max_adx (default 25.0) confirming non-trending environment.",
        "Price pierces outer Bollinger Band with RSI <= 32 (long) or >= 68 (short) and closes back inside.",
    )
    exit_rules: ClassVar[tuple[str, ...]] = ("SL beyond outer band extreme; TP at upper/lower band >= 2.0 RR.",)
    invalidation_rules: ClassVar[tuple[str, ...]] = ("ADX trend breakout or close beyond band extreme stop.",)
    regime_requirements: ClassVar[tuple[str, ...]] = ("RANGING",)
    session_requirements: ClassVar[tuple[str, ...]] = ("ASIA", "LONDON", "NEW_YORK")
    default_params: ClassVar[dict[str, Any]] = {
        "bb_period": 20,
        "bb_std": 2.0,
        "rsi_period": 14,
        "rsi_oversold": 32.0,
        "rsi_overbought": 68.0,
        "adx_period": 14,
        "max_adx": 25.0,
        "atr_period": 14,
        "sl_atr_mult": 1.2,
        "min_rr": 2.0,
        "max_spread_points": 20.0,
        "expiry_minutes": 30,
    }

    def evaluate(self, context: StrategyContext) -> TradeProposal | None:
        p = self._params
        if not self.is_market_open(context) or not self.check_spread_allowed(context):
            return None
        tf_name, df = context.resolve_bars(
            context.primary_timeframe, self.default_mtf_preset.setup, Timeframe.H1
        )
        if len(df) < max(int(p["bb_period"]), int(p["adx_period"]) * 2) + 5:
            return None

        close = df["close"]
        upper, middle, lower, _ = calc_bb(close, int(p["bb_period"]), float(p["bb_std"]))
        rsi = calc_rsi(close, int(p["rsi_period"]))
        adx, _, _ = calc_adx(df, int(p["adx_period"]))
        atr = calc_atr(df, int(p["atr_period"]))

        adx_now = float(adx.iloc[-1])
        rsi_now = float(rsi.iloc[-1])
        atr_now = float(atr.iloc[-1])
        up_now, mid_now, lo_now = float(upper.iloc[-1]), float(middle.iloc[-1]), float(lower.iloc[-1])
        lo_prev, up_prev = float(lower.iloc[-2]), float(upper.iloc[-2])
        if not all(math.isfinite(x) for x in (adx_now, rsi_now, atr_now, up_now, mid_now, lo_now, lo_prev, up_prev)):
            return None
        if adx_now > float(p["max_adx"]) or atr_now <= 0.0:
            return None

        open_now = float(df["open"].iloc[-1])
        low_now = float(df["low"].iloc[-1])
        high_now = float(df["high"].iloc[-1])
        close_now = float(close.iloc[-1])
        low_prev = float(df["low"].iloc[-2])
        high_prev = float(df["high"].iloc[-2])
        sl_dist = float(p["sl_atr_mult"]) * atr_now

        side: OrderSide | None = None
        sl = tp = 0.0
        if (low_now <= lo_now or low_prev <= lo_prev) and close_now > lo_now and close_now > open_now and rsi_now <= float(p["rsi_oversold"]):
            side = OrderSide.BUY
            sl = min(low_now, lo_now) - 0.5 * sl_dist
            tp = up_now
        elif (high_now >= up_now or high_prev >= up_prev) and close_now < up_now and close_now < open_now and rsi_now >= float(p["rsi_overbought"]):
            side = OrderSide.SELL
            sl = max(high_now, up_now) + 0.5 * sl_dist
            tp = lo_now

        if side is None:
            return None

        ev = [
            default_evidence(
                "A03_VECTOR",
                tf_name,
                "MEAN_REVERSION_BB_RSI",
                f"Low-ADX ranging fade (ADX={adx_now:.1f}, RSI={rsi_now:.1f}) reclaiming inside BB({p['bb_period']}, {p['bb_std']}).",
                confidence=0.66,
                metrics={"adx": round(adx_now, 2), "rsi": round(rsi_now, 2), "bb_mid": round(mid_now, 6)},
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
            evidence=ev,
            invalidation_condition=f"Momentum breakdown past band stop {round_price(sl, context.point)} or ADX > {p['max_adx']}.",
            min_rr=float(p["min_rr"]),
            expiry_minutes=int(p["expiry_minutes"]),
        )


class SupportResistanceStrategy(BaseStrategy):
    """Causal clustered swing Support/Resistance bounce strategy."""

    strategy_id: ClassVar[str] = "support_resistance"
    display_name: ClassVar[str] = "Support & Resistance Bounce"
    version: ClassVar[str] = "0.9.0"
    status: ClassVar[StrategyStatus] = StrategyStatus.EXPERIMENTAL
    default_mtf_preset: ClassVar[Any] = MTF_INTRADAY
    description: ClassVar[str] = (
        "Clusters causally confirmed swing highs/lows into multi-touch horizontal S/R zones "
        "and enters directional rejection candles bouncing off active zones."
    )
    entry_rules: ClassVar[tuple[str, ...]] = (
        "S/R zone formed by >= min_touches confirmed swings within cluster_atr_mult * ATR.",
        "Current closed bar touches zone and prints bullish/bearish rejection close.",
    )
    exit_rules: ClassVar[tuple[str, ...]] = ("SL outside S/R zone + buffer; TP >= 2.0 RR.",)
    invalidation_rules: ClassVar[tuple[str, ...]] = ("Clean close through S/R zone.",)
    regime_requirements: ClassVar[tuple[str, ...]] = ("RANGING", "TRENDING_UP", "TRENDING_DOWN")
    session_requirements: ClassVar[tuple[str, ...]] = ("LONDON", "NEW_YORK", "LONDON_NY_OVERLAP", "ASIA")
    default_params: ClassVar[dict[str, Any]] = {
        "swing_left": 3,
        "swing_right": 3,
        "cluster_atr_mult": 0.6,
        "min_touches": 2,
        "atr_period": 14,
        "sl_buffer_atr": 0.35,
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
        if len(df) < 40:
            return None
        atr_now = float(calc_atr(df, int(p["atr_period"])).iloc[-1])
        if not math.isfinite(atr_now) or atr_now <= 0.0:
            return None

        swings = find_confirmed_swings(
            df, left_bars=int(p["swing_left"]), right_bars=int(p["swing_right"]), as_of_utc=context.as_of_utc
        )
        if len(swings) < int(p["min_touches"]) * 2:
            return None

        tol = float(p["cluster_atr_mult"]) * atr_now
        clusters: list[tuple[float, float, int]] = []  # (low, high, touches)
        for sp in sorted(swings, key=lambda s: s.price):
            if clusters and sp.price <= clusters[-1][1] + tol:
                lo, hi, cnt = clusters[-1]
                clusters[-1] = (lo, max(hi, sp.price), cnt + 1)
            else:
                clusters.append((sp.price, sp.price, 1))
        zones = [z for z in clusters if z[2] >= int(p["min_touches"])]
        if not zones:
            return None

        open_now = float(df["open"].iloc[-1])
        high_now = float(df["high"].iloc[-1])
        low_now = float(df["low"].iloc[-1])
        close_now = float(df["close"].iloc[-1])
        buf = float(p["sl_buffer_atr"]) * atr_now

        for z_lo, z_hi, touches in zones:
            if low_now <= z_hi and close_now > z_hi and close_now > open_now:
                sl = min(low_now, z_lo) - buf
                risk = max(context.min_stop_distance, close_now - sl)
                if close_now - sl < risk:
                    sl = close_now - risk
                tp = close_now + max(float(p["min_rr"]), float(p["target_rr"])) * risk
                ev = [
                    default_evidence(
                        "B03_CANDLE",
                        tf_name,
                        "SUPPORT_ZONE_BOUNCE",
                        f"Bullish bounce off {touches}-touch support zone [{round_price(z_lo, context.point)}, {round_price(z_hi, context.point)}].",
                        confidence=min(0.80, 0.58 + 0.05 * touches),
                        metrics={"zone_low": round(z_lo, 6), "zone_high": round(z_hi, 6), "touches": touches},
                    )
                ]
                return build_trade_proposal(
                    strategy_id=self.strategy_id,
                    strategy_version=self.version,
                    context=context,
                    side=OrderSide.BUY,
                    proposed_entry=close_now,
                    stop_loss=sl,
                    take_profit=tp,
                    evidence=ev,
                    invalidation_condition=f"Closed bar below support zone {round_price(sl, context.point)}.",
                    min_rr=float(p["min_rr"]),
                    expiry_minutes=int(p["expiry_minutes"]),
                )
            if high_now >= z_lo and close_now < z_lo and close_now < open_now:
                sl = max(high_now, z_hi) + buf
                risk = max(context.min_stop_distance, sl - close_now)
                if sl - close_now < risk:
                    sl = close_now + risk
                tp = close_now - max(float(p["min_rr"]), float(p["target_rr"])) * risk
                ev = [
                    default_evidence(
                        "B03_CANDLE",
                        tf_name,
                        "RESISTANCE_ZONE_BOUNCE",
                        f"Bearish bounce off {touches}-touch resistance zone [{round_price(z_lo, context.point)}, {round_price(z_hi, context.point)}].",
                        confidence=min(0.80, 0.58 + 0.05 * touches),
                        metrics={"zone_low": round(z_lo, 6), "zone_high": round(z_hi, 6), "touches": touches},
                    )
                ]
                return build_trade_proposal(
                    strategy_id=self.strategy_id,
                    strategy_version=self.version,
                    context=context,
                    side=OrderSide.SELL,
                    proposed_entry=close_now,
                    stop_loss=sl,
                    take_profit=tp,
                    evidence=ev,
                    invalidation_condition=f"Closed bar above resistance zone {round_price(sl, context.point)}.",
                    min_rr=float(p["min_rr"]),
                    expiry_minutes=int(p["expiry_minutes"]),
                )
        return None


class MomentumScalpingStrategy(BaseStrategy):
    """Low-timeframe EMA ribbon + volatility expansion + RSI impulse scalper."""

    strategy_id: ClassVar[str] = "momentum_scalping"
    display_name: ClassVar[str] = "Momentum Scalping (EMA Ribbon)"
    version: ClassVar[str] = "0.9.0"
    status: ClassVar[StrategyStatus] = StrategyStatus.EXPERIMENTAL
    default_mtf_preset: ClassVar[Any] = MTF_SCALPING
    description: ClassVar[str] = (
        "Scalping strategy aligning EMA(5/13/34) ribbon, expanding ATR, RSI(7) impulse, "
        "and strong candle body ratio under a strict spread ceiling."
    )
    entry_rules: ClassVar[tuple[str, ...]] = (
        "Tight spread <= max_spread_points (default 15.0 pts).",
        "EMA5 > EMA13 > EMA34 (mirror short) with ATR > SMA(ATR, 20).",
        "Directional impulse candle (body/range >= min_body_ratio) with RSI(7) momentum band.",
    )
    exit_rules: ClassVar[tuple[str, ...]] = ("Tight ATR stop; TP >= 2.0 RR.",)
    invalidation_rules: ClassVar[tuple[str, ...]] = ("Spread spike or EMA5/13 flip.",)
    regime_requirements: ClassVar[tuple[str, ...]] = ("TRENDING_UP", "TRENDING_DOWN", "VOLATILE")
    session_requirements: ClassVar[tuple[str, ...]] = ("LONDON", "LONDON_NY_OVERLAP", "NEW_YORK")
    default_params: ClassVar[dict[str, Any]] = {
        "ema_fast": 5,
        "ema_mid": 13,
        "ema_slow": 34,
        "rsi_period": 7,
        "atr_period": 14,
        "atr_sma_period": 20,
        "min_body_ratio": 0.55,
        "sl_atr_mult": 1.3,
        "min_rr": 2.0,
        "target_rr": 2.1,
        "max_spread_points": 15.0,
        "expiry_minutes": 10,
    }

    def evaluate(self, context: StrategyContext) -> TradeProposal | None:
        p = self._params
        if not self.is_market_open(context) or not self.check_spread_allowed(context):
            return None
        tf_name, df = context.resolve_bars(
            context.primary_timeframe, self.default_mtf_preset.entry, self.default_mtf_preset.setup, Timeframe.M5
        )
        if len(df) < int(p["ema_slow"]) + int(p["atr_sma_period"]):
            return None

        close = df["close"]
        e5 = calc_ema(close, int(p["ema_fast"]))
        e13 = calc_ema(close, int(p["ema_mid"]))
        e34 = calc_ema(close, int(p["ema_slow"]))
        rsi = calc_rsi(close, int(p["rsi_period"]))
        atr = calc_atr(df, int(p["atr_period"]))
        atr_avg = calc_sma(atr, int(p["atr_sma_period"]))

        f_now, m_now, s_now = float(e5.iloc[-1]), float(e13.iloc[-1]), float(e34.iloc[-1])
        rsi_now, atr_now, atr_avg_now = float(rsi.iloc[-1]), float(atr.iloc[-1]), float(atr_avg.iloc[-1])
        if not all(math.isfinite(x) for x in (f_now, m_now, s_now, rsi_now, atr_now, atr_avg_now)):
            return None
        if atr_now <= atr_avg_now or atr_now <= 0.0:
            return None

        open_now = float(df["open"].iloc[-1])
        high_now = float(df["high"].iloc[-1])
        low_now = float(df["low"].iloc[-1])
        close_now = float(close.iloc[-1])
        rng = high_now - low_now
        if rng <= 0.0 or abs(close_now - open_now) / rng < float(p["min_body_ratio"]):
            return None

        sl_dist = max(context.min_stop_distance, float(p["sl_atr_mult"]) * atr_now)
        side: OrderSide | None = None
        if f_now > m_now > s_now and close_now > f_now and close_now > open_now and 52.0 <= rsi_now <= 78.0:
            side = OrderSide.BUY
            sl = close_now - sl_dist
            tp = close_now + max(float(p["min_rr"]), float(p["target_rr"])) * sl_dist
        elif f_now < m_now < s_now and close_now < f_now and close_now < open_now and 22.0 <= rsi_now <= 48.0:
            side = OrderSide.SELL
            sl = close_now + sl_dist
            tp = close_now - max(float(p["min_rr"]), float(p["target_rr"])) * sl_dist

        if side is None:
            return None

        ev = [
            default_evidence(
                "A03_VECTOR",
                tf_name,
                "MOMENTUM_SCALP_RIBBON",
                f"EMA({p['ema_fast']}/{p['ema_mid']}/{p['ema_slow']}) aligned with expanding ATR and RSI({p['rsi_period']})={rsi_now:.1f}.",
                confidence=0.64,
                metrics={"rsi": round(rsi_now, 2), "atr_expansion_ratio": round(atr_now / atr_avg_now, 3)},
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
            evidence=ev,
            invalidation_condition=f"EMA ribbon collapse or stop hit at {round_price(sl, context.point)}.",
            min_rr=float(p["min_rr"]),
            expiry_minutes=int(p["expiry_minutes"]),
        )


class SwingTrendFollowingStrategy(BaseStrategy):
    """D1/H4/H1 multi-timeframe swing trend pullback strategy."""

    strategy_id: ClassVar[str] = "swing_trend_following"
    display_name: ClassVar[str] = "Swing Trend Following (D1/H4/H1)"
    version: ClassVar[str] = "0.9.0"
    status: ClassVar[StrategyStatus] = StrategyStatus.EXPERIMENTAL
    default_mtf_preset: ClassVar[Any] = MTF_SWING
    description: ClassVar[str] = (
        "Higher-timeframe swing trend strategy aligning D1/H4 EMA(20/50) bias with "
        "H1/H4 pullback reclaims of the fast moving average and wider ATR stops."
    )
    entry_rules: ClassVar[tuple[str, ...]] = (
        "D1 or H4 EMA(20) > EMA(50) and price > EMA(50) (mirror short).",
        "H1/H4 pullback touch near EMA(20) followed by directional reclaim close.",
    )
    exit_rules: ClassVar[tuple[str, ...]] = ("Wider 2.0 ATR stop; TP >= 2.2 RR.",)
    invalidation_rules: ClassVar[tuple[str, ...]] = ("HTF EMA(20/50) cross reversal or stop breach.",)
    regime_requirements: ClassVar[tuple[str, ...]] = ("TRENDING_UP", "TRENDING_DOWN")
    session_requirements: ClassVar[tuple[str, ...]] = ("LONDON", "NEW_YORK", "LONDON_NY_OVERLAP", "ASIA")
    default_params: ClassVar[dict[str, Any]] = {
        "ema_fast": 20,
        "ema_slow": 50,
        "atr_period": 14,
        "rsi_period": 14,
        "pullback_atr_tol": 0.45,
        "sl_atr_mult": 2.0,
        "min_rr": 2.0,
        "target_rr": 2.5,
        "max_spread_points": 30.0,
        "expiry_minutes": 180,
    }

    def evaluate(self, context: StrategyContext) -> TradeProposal | None:
        p = self._params
        if not self.is_market_open(context) or not self.check_spread_allowed(context):
            return None

        htf_tf, htf_df = context.resolve_bars(
            self.default_mtf_preset.context, self.default_mtf_preset.structure, context.primary_timeframe
        )
        entry_tf, entry_df = context.resolve_bars(
            self.default_mtf_preset.entry, self.default_mtf_preset.structure, context.primary_timeframe
        )
        min_bars = int(p["ema_slow"]) + 5
        if len(htf_df) < min_bars or len(entry_df) < min_bars:
            return None

        htf_fast = float(calc_ema(htf_df["close"], int(p["ema_fast"])).iloc[-1])
        htf_slow = float(calc_ema(htf_df["close"], int(p["ema_slow"])).iloc[-1])
        htf_close = float(htf_df["close"].iloc[-1])
        if not all(math.isfinite(x) for x in (htf_fast, htf_slow, htf_close)):
            return None

        bias = (
            "BULLISH"
            if htf_fast > htf_slow and htf_close > htf_slow
            else ("BEARISH" if htf_fast < htf_slow and htf_close < htf_slow else "NEUTRAL")
        )
        if bias == "NEUTRAL":
            return None

        close = entry_df["close"]
        e_fast = float(calc_ema(close, int(p["ema_fast"])).iloc[-1])
        e_slow = float(calc_ema(close, int(p["ema_slow"])).iloc[-1])
        atr_now = float(calc_atr(entry_df, int(p["atr_period"])).iloc[-1])
        rsi_now = float(calc_rsi(close, int(p["rsi_period"])).iloc[-1])
        if not all(math.isfinite(x) for x in (e_fast, e_slow, atr_now, rsi_now)) or atr_now <= 0.0:
            return None

        open_now = float(entry_df["open"].iloc[-1])
        high_now = float(entry_df["high"].iloc[-1])
        low_now = float(entry_df["low"].iloc[-1])
        close_now = float(close.iloc[-1])
        tol = float(p["pullback_atr_tol"]) * atr_now
        sl_dist = max(context.min_stop_distance, float(p["sl_atr_mult"]) * atr_now)

        side: OrderSide | None = None
        if bias == "BULLISH" and e_fast > e_slow and low_now <= e_fast + tol and close_now > e_fast and close_now > open_now and 42.0 <= rsi_now <= 70.0:
            side = OrderSide.BUY
            sl = min(float(entry_df["low"].iloc[-6:].min()), close_now - sl_dist)
            risk = close_now - sl
            tp = close_now + max(float(p["min_rr"]), float(p["target_rr"])) * risk
        elif bias == "BEARISH" and e_fast < e_slow and high_now >= e_fast - tol and close_now < e_fast and close_now < open_now and 30.0 <= rsi_now <= 58.0:
            side = OrderSide.SELL
            sl = max(float(entry_df["high"].iloc[-6:].max()), close_now + sl_dist)
            risk = sl - close_now
            tp = close_now - max(float(p["min_rr"]), float(p["target_rr"])) * risk

        if side is None:
            return None

        ev = [
            default_evidence(
                "SWING_TREND",
                htf_tf,
                "HTF_SWING_ALIGNMENT",
                f"{htf_tf} bias={bias}; {entry_tf} EMA({p['ema_fast']}) pullback reclaim confirmed.",
                confidence=0.71,
                metrics={"htf_bias": bias, "rsi": round(rsi_now, 2)},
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
            evidence=ev,
            invalidation_condition=f"Closed bar beyond swing stop {round_price(sl, context.point)} or {htf_tf} trend reversal.",
            min_rr=float(p["min_rr"]),
            expiry_minutes=int(p["expiry_minutes"]),
        )


PRICE_ACTION_SUITE_CLASSES: tuple[type[BaseStrategy], ...] = (
    BreakoutRetestStrategy,
    LondonBreakoutStrategy,
    MeanReversionStrategy,
    SupportResistanceStrategy,
    MomentumScalpingStrategy,
    SwingTrendFollowingStrategy,
)

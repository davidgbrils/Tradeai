"""Strictly causal price action engine (Agent B03 CANDLE).

Detects confirmed swing highs/lows, clustered support/resistance zones,
breakout & retest events, and candlestick reversal patterns. Every emitted
object carries explicit ``formed_at``, ``confirmed_at``, and ``available_at``
UTC timestamps corresponding to the CLOSE of the confirming bar, guaranteeing
zero look-ahead and exact prefix invariance.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, Sequence

import numpy as np
import pandas as pd
from pydantic import Field

from nexus.engines.indicators import TechnicalIndicatorEngine
from nexus.engines.market_data import TIMEFRAME_DELTAS
from nexus.schemas.common import NexusSchema, Timeframe
from nexus.schemas.market import Candle, ChartOverlay

UTC = timezone.utc

SwingKind = Literal["HIGH", "LOW"]
ZoneRole = Literal["SUPPORT", "RESISTANCE", "FLIP"]
BreakoutDirection = Literal["BULLISH", "BEARISH"]
BreakoutEventType = Literal["BREAKOUT", "RETEST"]
PatternName = Literal[
    "BULLISH_ENGULFING",
    "BEARISH_ENGULFING",
    "HAMMER",
    "SHOOTING_STAR",
    "INSIDE_BAR",
]


def _ensure_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=UTC)
    return ts.astimezone(UTC)


def _to_utc_datetime(val: Any) -> datetime:
    ts = pd.Timestamp(val)
    if ts.tzinfo is None:
        return ts.tz_localize(UTC).to_pydatetime()
    return ts.tz_convert(UTC).to_pydatetime()


def _infer_bar_delta(
    timestamps: pd.Series,
    timeframe: Timeframe | str | None = None,
) -> timedelta:
    if timeframe is not None:
        tf = timeframe if isinstance(timeframe, Timeframe) else Timeframe(timeframe)
        return TIMEFRAME_DELTAS[tf]
    if len(timestamps) >= 2:
        diffs = timestamps.diff().dropna()
        pos_diffs = diffs[diffs > pd.Timedelta(0)]
        if not pos_diffs.empty:
            return pos_diffs.median().to_pytimedelta()
    return timedelta(hours=1)


def _normalize_bars(
    candles_or_df: pd.DataFrame | Sequence[Candle],
    timeframe: Timeframe | str | None = None,
) -> tuple[pd.DataFrame, str, Timeframe | None]:
    """Normalize ``Candle`` sequences or DataFrames into a sorted OHLCV DataFrame."""
    symbol = ""
    inferred_tf: Timeframe | None = (
        timeframe
        if isinstance(timeframe, Timeframe)
        else (Timeframe(timeframe) if timeframe is not None else None)
    )

    if isinstance(candles_or_df, pd.DataFrame):
        if candles_or_df.empty:
            empty = pd.DataFrame(
                columns=[
                    "timestamp_utc",
                    "close_time_utc",
                    "open",
                    "high",
                    "low",
                    "close",
                    "volume",
                ]
            )
            return empty, symbol, inferred_tf
        df = candles_or_df.copy().reset_index(drop=False)
        required = ("open", "high", "low", "close")
        missing = [c for c in required if c not in df.columns]
        if missing:
            raise ValueError(f"Missing required OHLC columns: {missing}")

        if "timestamp_utc" in df.columns:
            ts = pd.to_datetime(df["timestamp_utc"], utc=True)
        elif isinstance(candles_or_df.index, pd.DatetimeIndex):
            idx = candles_or_df.index
            idx = idx.tz_localize(UTC) if idx.tz is None else idx.tz_convert(UTC)
            ts = pd.Series(idx)
        else:
            raise ValueError(
                "DataFrame must have a 'timestamp_utc' column or DatetimeIndex"
            )

        if "symbol" in df.columns and len(df) > 0:
            symbol = str(df["symbol"].iloc[0])
        if inferred_tf is None and "timeframe" in df.columns and len(df) > 0:
            try:
                inferred_tf = Timeframe(str(df["timeframe"].iloc[0]))
            except ValueError:
                inferred_tf = None

        bar_delta = _infer_bar_delta(ts, inferred_tf)
        if "close_time_utc" in df.columns:
            close_ts = pd.to_datetime(df["close_time_utc"], utc=True)
        else:
            close_ts = ts + bar_delta

        out = pd.DataFrame(
            {
                "timestamp_utc": ts.reset_index(drop=True),
                "close_time_utc": close_ts.reset_index(drop=True),
                "open": pd.to_numeric(df["open"], errors="coerce").astype("float64").reset_index(drop=True),
                "high": pd.to_numeric(df["high"], errors="coerce").astype("float64").reset_index(drop=True),
                "low": pd.to_numeric(df["low"], errors="coerce").astype("float64").reset_index(drop=True),
                "close": pd.to_numeric(df["close"], errors="coerce").astype("float64").reset_index(drop=True),
                "volume": (
                    pd.to_numeric(df["volume"], errors="coerce").fillna(0.0).astype("float64").reset_index(drop=True)
                    if "volume" in df.columns
                    else pd.Series(np.zeros(len(df), dtype=np.float64))
                ),
            }
        )
    else:
        candles = list(candles_or_df)
        if not candles:
            empty = pd.DataFrame(
                columns=[
                    "timestamp_utc",
                    "close_time_utc",
                    "open",
                    "high",
                    "low",
                    "close",
                    "volume",
                ]
            )
            return empty, symbol, inferred_tf
        symbol = candles[0].symbol
        if inferred_tf is None:
            inferred_tf = candles[0].timeframe
        bar_delta = TIMEFRAME_DELTAS[inferred_tf]
        rows = [
            {
                "timestamp_utc": _ensure_utc(c.timestamp_utc),
                "close_time_utc": _ensure_utc(c.timestamp_utc) + bar_delta,
                "open": float(c.open),
                "high": float(c.high),
                "low": float(c.low),
                "close": float(c.close),
                "volume": float(c.volume),
            }
            for c in candles
        ]
        out = pd.DataFrame(rows)
        out["timestamp_utc"] = pd.to_datetime(out["timestamp_utc"], utc=True)
        out["close_time_utc"] = pd.to_datetime(out["close_time_utc"], utc=True)

    if not out["timestamp_utc"].is_monotonic_increasing:
        raise ValueError("Input bars must be sorted ascending by timestamp_utc")
    return out, symbol, inferred_tf


class SwingPoint(NexusSchema):
    swing_id: str
    kind: SwingKind
    bar_index: int = Field(ge=0)
    confirm_bar_index: int = Field(ge=0)
    price: float
    formed_at: datetime
    confirmed_at: datetime
    available_at: datetime


class SupportResistanceZone(NexusSchema):
    zone_id: str
    role: ZoneRole
    price_low: float
    price_high: float
    mid_price: float
    touch_count: int = Field(ge=1)
    support_touches: int = Field(default=0, ge=0)
    resistance_touches: int = Field(default=0, ge=0)
    strength: float = Field(ge=0.0, le=1.0)
    is_flipped: bool = False
    first_touch_bar_index: int = Field(ge=0)
    last_touch_bar_index: int = Field(ge=0)
    swing_ids: list[str] = Field(default_factory=list)
    formed_at: datetime
    confirmed_at: datetime
    available_at: datetime


class BreakoutRetestEvent(NexusSchema):
    event_id: str
    zone_id: str
    event_type: BreakoutEventType
    direction: BreakoutDirection
    bar_index: int = Field(ge=0)
    breakout_bar_index: int = Field(ge=0)
    zone_low: float
    zone_high: float
    trigger_price: float
    confidence: float = Field(ge=0.0, le=1.0)
    formed_at: datetime
    confirmed_at: datetime
    available_at: datetime
    metadata: dict[str, Any] = Field(default_factory=dict)


class CandlestickPattern(NexusSchema):
    pattern_id: str
    pattern: PatternName
    direction: Literal["BULLISH", "BEARISH", "NEUTRAL"]
    bar_index: int = Field(ge=0)
    price_high: float
    price_low: float
    close_price: float
    confidence: float = Field(ge=0.0, le=1.0)
    formed_at: datetime
    confirmed_at: datetime
    available_at: datetime
    metadata: dict[str, Any] = Field(default_factory=dict)


class PriceActionAnalysis(NexusSchema):
    agent: str = "B03_CANDLE"
    symbol: str = ""
    timeframe: Timeframe | None = None
    as_of_utc: datetime | None = None
    bar_count: int = Field(ge=0)
    swings: list[SwingPoint] = Field(default_factory=list)
    sr_zones: list[SupportResistanceZone] = Field(default_factory=list)
    sr_zone_history: list[SupportResistanceZone] = Field(default_factory=list)
    breakouts_retests: list[BreakoutRetestEvent] = Field(default_factory=list)
    patterns: list[CandlestickPattern] = Field(default_factory=list)


class _ActiveZoneState:
    """Internal mutable causal state for an evolving S/R cluster."""

    __slots__ = (
        "zone_id",
        "price_low",
        "price_high",
        "anchor_price",
        "support_touches",
        "resistance_touches",
        "first_touch_bar_index",
        "last_touch_bar_index",
        "swing_ids",
        "formed_at",
        "confirmed_at",
        "available_at",
        "pending_breakout_dir",
        "pending_breakout_bar",
        "pending_breakout_time",
        "pending_retest_done",
        "zone_low_at_break",
        "zone_high_at_break",
        "version",
    )

    def __init__(self, zone_id: str, swing: SwingPoint, half_width: float) -> None:
        self.zone_id = zone_id
        self.anchor_price = swing.price
        self.price_low = swing.price - half_width
        self.price_high = swing.price + half_width
        self.support_touches = 1 if swing.kind == "LOW" else 0
        self.resistance_touches = 1 if swing.kind == "HIGH" else 0
        self.first_touch_bar_index = swing.bar_index
        self.last_touch_bar_index = swing.bar_index
        self.swing_ids = [swing.swing_id]
        self.formed_at = swing.formed_at
        self.confirmed_at = swing.confirmed_at
        self.available_at = swing.available_at
        self.pending_breakout_dir: BreakoutDirection | None = None
        self.pending_breakout_bar: int = -1
        self.pending_breakout_time: datetime | None = None
        self.pending_retest_done: bool = False
        self.zone_low_at_break: float = self.price_low
        self.zone_high_at_break: float = self.price_high
        self.version = 1

    @property
    def touch_count(self) -> int:
        return self.support_touches + self.resistance_touches

    @property
    def is_flipped(self) -> bool:
        return self.support_touches > 0 and self.resistance_touches > 0

    @property
    def role(self) -> ZoneRole:
        if self.is_flipped:
            return "FLIP"
        return "RESISTANCE" if self.resistance_touches > self.support_touches else "SUPPORT"

    @property
    def strength(self) -> float:
        # Purely function of zone's own touches & role flip (never bar count `n`).
        touch_score = min(1.0, self.touch_count / 5.0)
        flip_bonus = 0.15 if self.is_flipped else 0.0
        return round(min(1.0, 0.25 + 0.65 * touch_score + flip_bonus), 6)

    def add_swing(self, swing: SwingPoint, half_width: float) -> None:
        if swing.kind == "LOW":
            self.support_touches += 1
        else:
            self.resistance_touches += 1
        self.price_low = min(self.price_low, swing.price - half_width * 0.5)
        self.price_high = max(self.price_high, swing.price + half_width * 0.5)
        self.last_touch_bar_index = swing.bar_index
        self.swing_ids.append(swing.swing_id)
        self.available_at = swing.available_at
        self.version += 1

    def snapshot(self) -> SupportResistanceZone:
        return SupportResistanceZone(
            zone_id=self.zone_id,
            role=self.role,
            price_low=float(self.price_low),
            price_high=float(self.price_high),
            mid_price=float((self.price_low + self.price_high) / 2.0),
            touch_count=self.touch_count,
            support_touches=self.support_touches,
            resistance_touches=self.resistance_touches,
            strength=self.strength,
            is_flipped=self.is_flipped,
            first_touch_bar_index=self.first_touch_bar_index,
            last_touch_bar_index=self.last_touch_bar_index,
            swing_ids=list(self.swing_ids),
            formed_at=self.formed_at,
            confirmed_at=self.confirmed_at,
            available_at=self.available_at,
        )


class PriceActionEngine:
    """Strictly causal price action engine (Agent B03 CANDLE)."""

    AGENT_ID: str = "B03_CANDLE"

    def __init__(
        self,
        left_bars: int = 3,
        right_bars: int = 3,
        atr_period: int = 14,
        zone_atr_mult: float = 0.35,
        zone_half_width_atr_mult: float = 0.15,
        breakout_buffer_atr_mult: float = 0.10,
        retest_buffer_atr_mult: float = 0.20,
        min_breakout_body_ratio: float = 0.40,
        max_retest_bars: int = 24,
        fallback_atr_pct: float = 0.0015,
    ) -> None:
        if left_bars < 1 or right_bars < 1:
            raise ValueError("left_bars and right_bars must both be >= 1")
        if max_retest_bars < 1:
            raise ValueError("max_retest_bars must be >= 1")
        self.left_bars = left_bars
        self.right_bars = right_bars
        self.atr_period = atr_period
        self.zone_atr_mult = zone_atr_mult
        self.zone_half_width_atr_mult = zone_half_width_atr_mult
        self.breakout_buffer_atr_mult = breakout_buffer_atr_mult
        self.retest_buffer_atr_mult = retest_buffer_atr_mult
        self.min_breakout_body_ratio = min_breakout_body_ratio
        self.max_retest_bars = max_retest_bars
        self.fallback_atr_pct = fallback_atr_pct

    def _causal_atr_value(
        self,
        atr_arr: np.ndarray,
        close_arr: np.ndarray,
        idx: int,
    ) -> float:
        val = atr_arr[idx]
        if np.isfinite(val) and val > 0.0:
            return float(val)
        return max(float(close_arr[idx]) * self.fallback_atr_pct, 1e-8)

    def _detect_swing_at_confirm(
        self,
        confirm_idx: int,
        high_arr: np.ndarray,
        low_arr: np.ndarray,
        open_times: list[datetime],
        close_times: list[datetime],
    ) -> list[SwingPoint]:
        """Check whether candidate pivot ``confirm_idx - right_bars`` confirms on ``confirm_idx``."""
        pivot_idx = confirm_idx - self.right_bars
        if pivot_idx < self.left_bars:
            return []

        start = pivot_idx - self.left_bars
        end = pivot_idx + self.right_bars + 1
        ph = high_arr[pivot_idx]
        pl = low_arr[pivot_idx]
        confirm_ts = close_times[confirm_idx]
        formed_ts = open_times[pivot_idx]

        emitted: list[SwingPoint] = []

        # Strict on left side and >= on right side picks the first bar of flat plateaus
        # deterministically with zero dependency on bars after confirm_idx.
        left_highs = high_arr[start:pivot_idx]
        right_highs = high_arr[pivot_idx + 1 : end]
        if np.all(ph > left_highs) and np.all(ph >= right_highs):
            emitted.append(
                SwingPoint(
                    swing_id=f"SH_{pivot_idx}",
                    kind="HIGH",
                    bar_index=pivot_idx,
                    confirm_bar_index=confirm_idx,
                    price=float(ph),
                    formed_at=formed_ts,
                    confirmed_at=confirm_ts,
                    available_at=confirm_ts,
                )
            )

        left_lows = low_arr[start:pivot_idx]
        right_lows = low_arr[pivot_idx + 1 : end]
        if np.all(pl < left_lows) and np.all(pl <= right_lows):
            emitted.append(
                SwingPoint(
                    swing_id=f"SL_{pivot_idx}",
                    kind="LOW",
                    bar_index=pivot_idx,
                    confirm_bar_index=confirm_idx,
                    price=float(pl),
                    formed_at=formed_ts,
                    confirmed_at=confirm_ts,
                    available_at=confirm_ts,
                )
            )

        return emitted

    def _detect_patterns_at_bar(
        self,
        idx: int,
        open_arr: np.ndarray,
        high_arr: np.ndarray,
        low_arr: np.ndarray,
        close_arr: np.ndarray,
        open_times: list[datetime],
        close_times: list[datetime],
    ) -> list[CandlestickPattern]:
        """Strictly causal candlestick reversal pattern detection ending at bar ``idx``."""
        emitted: list[CandlestickPattern] = []
        o = float(open_arr[idx])
        h = float(high_arr[idx])
        l = float(low_arr[idx])
        c = float(close_arr[idx])
        bar_range = h - l
        if not (math.isfinite(bar_range) and bar_range > 0.0):
            return emitted

        body = abs(c - o)
        upper_wick = h - max(o, c)
        lower_wick = min(o, c) - l
        close_pos = (c - l) / bar_range
        confirm_ts = close_times[idx]

        # 3-bar trailing return purely for context annotation (strictly causal).
        prior_trend = "FLAT"
        if idx >= 3:
            prior_ret = close_arr[idx - 1] - close_arr[idx - 3]
            if prior_ret > 0:
                prior_trend = "UP"
            elif prior_ret < 0:
                prior_trend = "DOWN"

        # Single-bar pinbar / hammer / shooting star.
        effective_body = max(body, 0.05 * bar_range)
        if lower_wick >= 2.0 * effective_body and upper_wick <= 0.30 * bar_range and close_pos >= 0.65:
            wick_ratio = lower_wick / bar_range
            conf = min(0.95, max(0.50, 0.45 + 0.45 * wick_ratio + (0.08 if prior_trend == "DOWN" else 0.0)))
            emitted.append(
                CandlestickPattern(
                    pattern_id=f"PAT_HAMMER_{idx}",
                    pattern="HAMMER",
                    direction="BULLISH",
                    bar_index=idx,
                    price_high=h,
                    price_low=l,
                    close_price=c,
                    confidence=round(conf, 4),
                    formed_at=open_times[idx],
                    confirmed_at=confirm_ts,
                    available_at=confirm_ts,
                    metadata={
                        "is_pinbar": True,
                        "pinbar_type": "BULLISH_PINBAR",
                        "prior_trend": prior_trend,
                        "lower_wick_ratio": round(wick_ratio, 4),
                        "body_ratio": round(body / bar_range, 4),
                    },
                )
            )
        elif upper_wick >= 2.0 * effective_body and lower_wick <= 0.30 * bar_range and close_pos <= 0.35:
            wick_ratio = upper_wick / bar_range
            conf = min(0.95, max(0.50, 0.45 + 0.45 * wick_ratio + (0.08 if prior_trend == "UP" else 0.0)))
            emitted.append(
                CandlestickPattern(
                    pattern_id=f"PAT_SHOOTING_STAR_{idx}",
                    pattern="SHOOTING_STAR",
                    direction="BEARISH",
                    bar_index=idx,
                    price_high=h,
                    price_low=l,
                    close_price=c,
                    confidence=round(conf, 4),
                    formed_at=open_times[idx],
                    confirmed_at=confirm_ts,
                    available_at=confirm_ts,
                    metadata={
                        "is_pinbar": True,
                        "pinbar_type": "BEARISH_PINBAR",
                        "prior_trend": prior_trend,
                        "upper_wick_ratio": round(wick_ratio, 4),
                        "body_ratio": round(body / bar_range, 4),
                    },
                )
            )

        if idx == 0:
            return emitted

        po = float(open_arr[idx - 1])
        ph = float(high_arr[idx - 1])
        pl = float(low_arr[idx - 1])
        pc = float(close_arr[idx - 1])
        prev_range = ph - pl
        prev_body = abs(pc - po)
        eps = 1e-10
        two_bar_formed = open_times[idx - 1]

        # Bullish / bearish engulfing (require meaningful current body).
        if body > prev_body and body >= 0.45 * bar_range:
            if pc < po and c > o and o <= pc + eps and c >= po - eps:
                ratio = body / max(prev_body, 1e-8)
                conf = min(0.95, 0.55 + 0.15 * min(ratio, 2.5))
                emitted.append(
                    CandlestickPattern(
                        pattern_id=f"PAT_BULL_ENGULF_{idx}",
                        pattern="BULLISH_ENGULFING",
                        direction="BULLISH",
                        bar_index=idx,
                        price_high=h,
                        price_low=l,
                        close_price=c,
                        confidence=round(conf, 4),
                        formed_at=two_bar_formed,
                        confirmed_at=confirm_ts,
                        available_at=confirm_ts,
                        metadata={
                            "prior_trend": prior_trend,
                            "body_ratio": round(body / bar_range, 4),
                            "engulf_multiple": round(min(ratio, 100.0), 4),
                        },
                    )
                )
            elif pc > po and c < o and o >= pc - eps and c <= po + eps:
                ratio = body / max(prev_body, 1e-8)
                conf = min(0.95, 0.55 + 0.15 * min(ratio, 2.5))
                emitted.append(
                    CandlestickPattern(
                        pattern_id=f"PAT_BEAR_ENGULF_{idx}",
                        pattern="BEARISH_ENGULFING",
                        direction="BEARISH",
                        bar_index=idx,
                        price_high=h,
                        price_low=l,
                        close_price=c,
                        confidence=round(conf, 4),
                        formed_at=two_bar_formed,
                        confirmed_at=confirm_ts,
                        available_at=confirm_ts,
                        metadata={
                            "prior_trend": prior_trend,
                            "body_ratio": round(body / bar_range, 4),
                            "engulf_multiple": round(min(ratio, 100.0), 4),
                        },
                    )
                )

        # Inside bar compression.
        if prev_range > 0.0 and h <= ph and l >= pl and bar_range < prev_range:
            compression = 1.0 - (bar_range / prev_range)
            conf = min(0.90, 0.45 + 0.40 * compression)
            emitted.append(
                CandlestickPattern(
                    pattern_id=f"PAT_INSIDE_{idx}",
                    pattern="INSIDE_BAR",
                    direction="NEUTRAL",
                    bar_index=idx,
                    price_high=h,
                    price_low=l,
                    close_price=c,
                    confidence=round(conf, 4),
                    formed_at=two_bar_formed,
                    confirmed_at=confirm_ts,
                    available_at=confirm_ts,
                    metadata={
                        "mother_bar_high": ph,
                        "mother_bar_low": pl,
                        "compression_ratio": round(compression, 4),
                    },
                )
            )

        return emitted

    def analyze(
        self,
        candles_or_df: pd.DataFrame | Sequence[Candle],
        as_of_utc: datetime | None = None,
        timeframe: Timeframe | str | None = None,
    ) -> PriceActionAnalysis:
        """Run strictly causal price action analysis.

        When ``as_of_utc`` is provided, only closed bars with
        ``close_time_utc <= as_of_utc`` are processed and all returned objects
        are strictly guaranteed to satisfy ``available_at <= as_of_utc``.
        """
        df, symbol, inferred_tf = _normalize_bars(candles_or_df, timeframe=timeframe)
        cutoff = _ensure_utc(as_of_utc) if as_of_utc is not None else None
        if cutoff is not None and not df.empty:
            df = df.loc[df["close_time_utc"] <= pd.Timestamp(cutoff)].reset_index(drop=True)

        if df.empty:
            return PriceActionAnalysis(
                agent=self.AGENT_ID,
                symbol=symbol,
                timeframe=inferred_tf,
                as_of_utc=cutoff,
                bar_count=0,
            )

        # Causal Wilder ATR computed solely over bars 0..t.
        atr_arr = TechnicalIndicatorEngine.atr(df, period=self.atr_period).to_numpy(
            dtype=np.float64, copy=False
        )
        open_arr = df["open"].to_numpy(dtype=np.float64, copy=False)
        high_arr = df["high"].to_numpy(dtype=np.float64, copy=False)
        low_arr = df["low"].to_numpy(dtype=np.float64, copy=False)
        close_arr = df["close"].to_numpy(dtype=np.float64, copy=False)
        open_times = [_to_utc_datetime(t) for t in df["timestamp_utc"]]
        close_times = [_to_utc_datetime(t) for t in df["close_time_utc"]]

        swings: list[SwingPoint] = []
        active_zones: list[_ActiveZoneState] = []
        zone_history: list[SupportResistanceZone] = []
        breakouts_retests: list[BreakoutRetestEvent] = []
        patterns: list[CandlestickPattern] = []

        n = len(df)
        for idx in range(n):
            cur_open = float(open_arr[idx])
            cur_high = float(high_arr[idx])
            cur_low = float(low_arr[idx])
            cur_close = float(close_arr[idx])
            cur_range = max(cur_high - cur_low, 0.0)
            cur_body = abs(cur_close - cur_open)
            body_ratio = (cur_body / cur_range) if cur_range > 0.0 else 0.0
            cur_atr = self._causal_atr_value(atr_arr, close_arr, idx)
            cur_close_ts = close_times[idx]

            # 1) Check breakouts and retests against zones ALREADY confirmed before bar idx.
            if idx > 0 and active_zones:
                prev_close = float(close_arr[idx - 1])
                bo_buf = self.breakout_buffer_atr_mult * cur_atr
                rt_buf = self.retest_buffer_atr_mult * cur_atr

                for z in active_zones:
                    # Handle pending retest lifecycle first so same bar doesn't double-fire.
                    if z.pending_breakout_dir is not None and not z.pending_retest_done:
                        bars_since = idx - z.pending_breakout_bar
                        if bars_since > self.max_retest_bars:
                            z.pending_breakout_dir = None
                        elif bars_since >= 1:
                            if z.pending_breakout_dir == "BULLISH":
                                if cur_close < z.zone_low_at_break - bo_buf:
                                    # Failed breakout invalidates pending retest.
                                    z.pending_breakout_dir = None
                                elif (
                                    cur_low <= z.zone_high_at_break + rt_buf
                                    and cur_low >= z.zone_low_at_break - rt_buf
                                    and cur_close > z.zone_high_at_break
                                ):
                                    conf = min(0.95, round(0.55 + 0.30 * z.strength, 4))
                                    breakouts_retests.append(
                                        BreakoutRetestEvent(
                                            event_id=f"RT_{z.zone_id}_{idx}",
                                            zone_id=z.zone_id,
                                            event_type="RETEST",
                                            direction="BULLISH",
                                            bar_index=idx,
                                            breakout_bar_index=z.pending_breakout_bar,
                                            zone_low=z.zone_low_at_break,
                                            zone_high=z.zone_high_at_break,
                                            trigger_price=cur_close,
                                            confidence=conf,
                                            formed_at=z.pending_breakout_time or open_times[idx],
                                            confirmed_at=cur_close_ts,
                                            available_at=cur_close_ts,
                                            metadata={
                                                "bars_since_breakout": bars_since,
                                                "zone_role_at_break": z.role,
                                                "touch_count_at_break": z.touch_count,
                                            },
                                        )
                                    )
                                    z.pending_retest_done = True
                            else:  # BEARISH
                                if cur_close > z.zone_high_at_break + bo_buf:
                                    z.pending_breakout_dir = None
                                elif (
                                    cur_high >= z.zone_low_at_break - rt_buf
                                    and cur_high <= z.zone_high_at_break + rt_buf
                                    and cur_close < z.zone_low_at_break
                                ):
                                    conf = min(0.95, round(0.55 + 0.30 * z.strength, 4))
                                    breakouts_retests.append(
                                        BreakoutRetestEvent(
                                            event_id=f"RT_{z.zone_id}_{idx}",
                                            zone_id=z.zone_id,
                                            event_type="RETEST",
                                            direction="BEARISH",
                                            bar_index=idx,
                                            breakout_bar_index=z.pending_breakout_bar,
                                            zone_low=z.zone_low_at_break,
                                            zone_high=z.zone_high_at_break,
                                            trigger_price=cur_close,
                                            confidence=conf,
                                            formed_at=z.pending_breakout_time or open_times[idx],
                                            confirmed_at=cur_close_ts,
                                            available_at=cur_close_ts,
                                            metadata={
                                                "bars_since_breakout": bars_since,
                                                "zone_role_at_break": z.role,
                                                "touch_count_at_break": z.touch_count,
                                            },
                                        )
                                    )
                                    z.pending_retest_done = True

                    # Check fresh breakout crossing cleanly out of the zone.
                    if body_ratio >= self.min_breakout_body_ratio:
                        if prev_close <= z.price_high and cur_close > z.price_high + bo_buf:
                            conf = min(0.95, round(0.45 + 0.30 * body_ratio + 0.20 * z.strength, 4))
                            breakouts_retests.append(
                                BreakoutRetestEvent(
                                    event_id=f"BO_{z.zone_id}_{idx}_B",
                                    zone_id=z.zone_id,
                                    event_type="BREAKOUT",
                                    direction="BULLISH",
                                    bar_index=idx,
                                    breakout_bar_index=idx,
                                    zone_low=z.price_low,
                                    zone_high=z.price_high,
                                    trigger_price=cur_close,
                                    confidence=conf,
                                    formed_at=open_times[idx],
                                    confirmed_at=cur_close_ts,
                                    available_at=cur_close_ts,
                                    metadata={
                                        "body_ratio": round(body_ratio, 4),
                                        "zone_role": z.role,
                                        "touch_count": z.touch_count,
                                    },
                                )
                            )
                            z.pending_breakout_dir = "BULLISH"
                            z.pending_breakout_bar = idx
                            z.pending_breakout_time = open_times[idx]
                            z.pending_retest_done = False
                            z.zone_low_at_break = z.price_low
                            z.zone_high_at_break = z.price_high
                        elif prev_close >= z.price_low and cur_close < z.price_low - bo_buf:
                            conf = min(0.95, round(0.45 + 0.30 * body_ratio + 0.20 * z.strength, 4))
                            breakouts_retests.append(
                                BreakoutRetestEvent(
                                    event_id=f"BO_{z.zone_id}_{idx}_S",
                                    zone_id=z.zone_id,
                                    event_type="BREAKOUT",
                                    direction="BEARISH",
                                    bar_index=idx,
                                    breakout_bar_index=idx,
                                    zone_low=z.price_low,
                                    zone_high=z.price_high,
                                    trigger_price=cur_close,
                                    confidence=conf,
                                    formed_at=open_times[idx],
                                    confirmed_at=cur_close_ts,
                                    available_at=cur_close_ts,
                                    metadata={
                                        "body_ratio": round(body_ratio, 4),
                                        "zone_role": z.role,
                                        "touch_count": z.touch_count,
                                    },
                                )
                            )
                            z.pending_breakout_dir = "BEARISH"
                            z.pending_breakout_bar = idx
                            z.pending_breakout_time = open_times[idx]
                            z.pending_retest_done = False
                            z.zone_low_at_break = z.price_low
                            z.zone_high_at_break = z.price_high

            # 2) Confirm any swing pivot whose right confirmation window completes at idx.
            new_swings = self._detect_swing_at_confirm(
                idx, high_arr, low_arr, open_times, close_times
            )
            cluster_tol = self.zone_atr_mult * cur_atr
            half_w = self.zone_half_width_atr_mult * cur_atr
            for sw in new_swings:
                swings.append(sw)
                best_zone: _ActiveZoneState | None = None
                best_dist = float("inf")
                for z in active_zones:
                    z_mid = (z.price_low + z.price_high) / 2.0
                    dist = abs(sw.price - z_mid)
                    if dist <= cluster_tol and dist < best_dist:
                        best_dist = dist
                        best_zone = z
                if best_zone is None:
                    zone_id = f"SR_{len(active_zones) + 1}_{sw.bar_index}"
                    created = _ActiveZoneState(zone_id=zone_id, swing=sw, half_width=half_w)
                    active_zones.append(created)
                    zone_history.append(created.snapshot())
                else:
                    best_zone.add_swing(sw, half_width=half_w)
                    zone_history.append(best_zone.snapshot())

            # 3) Detect candlestick reversal patterns closing on bar idx.
            patterns.extend(
                self._detect_patterns_at_bar(
                    idx, open_arr, high_arr, low_arr, close_arr, open_times, close_times
                )
            )

        sr_zones = [z.snapshot() for z in active_zones]

        if cutoff is not None:
            swings = [s for s in swings if s.available_at <= cutoff]
            sr_zones = [z for z in sr_zones if z.available_at <= cutoff]
            zone_history = [z for z in zone_history if z.available_at <= cutoff]
            breakouts_retests = [e for e in breakouts_retests if e.available_at <= cutoff]
            patterns = [p for p in patterns if p.available_at <= cutoff]

        return PriceActionAnalysis(
            agent=self.AGENT_ID,
            symbol=symbol,
            timeframe=inferred_tf,
            as_of_utc=cutoff,
            bar_count=len(df),
            swings=swings,
            sr_zones=sr_zones,
            sr_zone_history=zone_history,
            breakouts_retests=breakouts_retests,
            patterns=patterns,
        )

    @classmethod
    def to_chart_overlays(
        cls,
        analysis: PriceActionAnalysis,
        symbol: str | None = None,
        timeframe: Timeframe | str | None = None,
        min_touches: int = 1,
    ) -> list[ChartOverlay]:
        """Convert S/R zones into valid ``ChartOverlay`` DTOs."""
        sym = symbol or analysis.symbol
        tf_val = timeframe or analysis.timeframe
        if tf_val is None:
            raise ValueError("timeframe is required when analysis.timeframe is None")
        tf = tf_val if isinstance(tf_val, Timeframe) else Timeframe(tf_val)

        overlays: list[ChartOverlay] = []
        for z in analysis.sr_zones:
            if z.touch_count < min_touches:
                continue
            direction: Literal["BULLISH", "BEARISH", "NEUTRAL"] = (
                "BULLISH"
                if z.role == "SUPPORT"
                else ("BEARISH" if z.role == "RESISTANCE" else "NEUTRAL")
            )
            color = (
                "#22c55e"
                if z.role == "SUPPORT"
                else ("#ef4444" if z.role == "RESISTANCE" else "#f59e0b")
            )
            overlays.append(
                ChartOverlay(
                    overlay_id=f"pa_{sym}_{tf.value}_{z.zone_id}",
                    symbol=sym,
                    timeframe=tf,
                    overlay_type="SUPPORT_RESISTANCE",
                    label=f"{z.role} ({z.touch_count})",
                    start_time_utc=z.formed_at,
                    end_time_utc=z.available_at,
                    price_high=z.price_high,
                    price_low=z.price_low,
                    direction=direction,
                    color=color,
                    metadata={
                        "agent": cls.AGENT_ID,
                        "zone_id": z.zone_id,
                        "touch_count": z.touch_count,
                        "strength": z.strength,
                        "is_flipped": z.is_flipped,
                        "formed_at": z.formed_at.isoformat(),
                        "confirmed_at": z.confirmed_at.isoformat(),
                        "available_at": z.available_at.isoformat(),
                    },
                )
            )
        return overlays


__all__ = [
    "BreakoutDirection",
    "BreakoutEventType",
    "BreakoutRetestEvent",
    "CandlestickPattern",
    "PatternName",
    "PriceActionAnalysis",
    "PriceActionEngine",
    "SupportResistanceZone",
    "SwingKind",
    "SwingPoint",
    "ZoneRole",
]

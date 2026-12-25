"""Zero-lookahead Market Structure engine (swings, internal/external trends, BOS, CHoCH, MSS).

Every emitted object carries explicit UTC ``formed_at`` and ``available_at`` timestamps
and is strictly immutable after creation so prefix slices ``analyze(bars[:t])`` match
``analyze(bars[:t + k])`` filtered to ``available_at <= bars[t - 1].close_time_utc``.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal

import numpy as np
import pandas as pd

from nexus.schemas.common import Timeframe

UTC = timezone.utc

TrendDirection = Literal["BULLISH", "BEARISH", "NEUTRAL"]
StructureTier = Literal["INTERNAL", "EXTERNAL"]
SwingKind = Literal["SWING_HIGH", "SWING_LOW"]
BreakEventType = Literal["BOS", "CHoCH", "MSS"]
BreakDirection = Literal["BULLISH", "BEARISH"]

_TIMEFRAME_DELTAS: dict[str, timedelta] = {
    Timeframe.M1.value: timedelta(minutes=1),
    Timeframe.M5.value: timedelta(minutes=5),
    Timeframe.M15.value: timedelta(minutes=15),
    Timeframe.M30.value: timedelta(minutes=30),
    Timeframe.H1.value: timedelta(hours=1),
    Timeframe.H4.value: timedelta(hours=4),
    Timeframe.D1.value: timedelta(days=1),
    Timeframe.W1.value: timedelta(weeks=1),
}

_CANONICAL_COLUMNS = (
    "timestamp_utc",
    "close_time_utc",
    "open",
    "high",
    "low",
    "close",
    "volume",
)


def ensure_utc(ts: datetime | pd.Timestamp) -> datetime:
    """Return a timezone-aware UTC ``datetime`` instance."""
    py_dt = ts.to_pydatetime() if isinstance(ts, pd.Timestamp) else ts
    if py_dt.tzinfo is None:
        return py_dt.replace(tzinfo=UTC)
    return py_dt.astimezone(UTC)


def make_event_id(prefix: str, *parts: object) -> str:
    """Build a deterministic short identifier stable across prefix truncations."""
    payload = "|".join(
        str(int(p.timestamp() * 1_000_000)) if isinstance(p, datetime) else str(p)
        for p in parts
    )
    digest = hashlib.blake2b(payload.encode("utf-8"), digest_size=6).hexdigest()
    return f"{prefix}_{digest}"


def _infer_bar_delta(df: pd.DataFrame, timeframe: Timeframe | str | None) -> timedelta:
    if timeframe is not None:
        key = timeframe.value if isinstance(timeframe, Timeframe) else timeframe.strip().upper()
        if key in _TIMEFRAME_DELTAS:
            return _TIMEFRAME_DELTAS[key]
    if "timeframe" in df.columns and not df.empty:
        raw_tf = df["timeframe"].iloc[0]
        if pd.notna(raw_tf):
            key = str(raw_tf).strip().upper()
            if key in _TIMEFRAME_DELTAS:
                return _TIMEFRAME_DELTAS[key]
    if len(df) >= 2:
        diffs = df["timestamp_utc"].diff().dropna()
        positive = diffs[diffs > pd.Timedelta(0)]
        if not positive.empty:
            return positive.min().to_pytimedelta()
    return timedelta(hours=1)


def normalize_ohlcv_df(
    df: pd.DataFrame,
    *,
    as_of_utc: datetime | None = None,
    timeframe: Timeframe | str | None = None,
) -> pd.DataFrame:
    """Normalize an OHLCV DataFrame into sorted, UTC-aware, causally filtered closed bars.

    If ``as_of_utc`` is provided, only bars with ``close_time_utc <= as_of_utc`` are kept.
    """
    if df is None or df.empty:
        return pd.DataFrame(columns=list(_CANONICAL_COLUMNS))

    work = df.copy()
    lower_map = {str(col).strip().lower(): col for col in work.columns}
    rename_map: dict[object, str] = {}

    if "timestamp_utc" not in lower_map:
        for alias in ("open_time_utc", "open_time", "datetime", "timestamp", "time"):
            if alias in lower_map:
                rename_map[lower_map[alias]] = "timestamp_utc"
                break
        else:
            if isinstance(work.index, pd.DatetimeIndex):
                work["timestamp_utc"] = work.index
            else:
                raise ValueError("OHLCV DataFrame must contain 'timestamp_utc' or a DatetimeIndex.")
    else:
        rename_map[lower_map["timestamp_utc"]] = "timestamp_utc"

    for std_col, aliases in (
        ("close_time_utc", ("close_time_utc", "close_time")),
        ("open", ("open", "o")),
        ("high", ("high", "h")),
        ("low", ("low", "l")),
        ("close", ("close", "c")),
        ("volume", ("volume", "tick_volume", "real_volume", "vol", "v")),
        ("timeframe", ("timeframe", "tf")),
        ("symbol", ("symbol",)),
    ):
        if std_col in work.columns:
            continue
        for alias in aliases:
            if alias in lower_map:
                rename_map[lower_map[alias]] = std_col
                break

    if rename_map:
        work = work.rename(columns=rename_map)

    missing = [col for col in ("open", "high", "low", "close") if col not in work.columns]
    if missing:
        raise ValueError(f"OHLCV DataFrame missing required columns: {missing}")

    work["timestamp_utc"] = pd.to_datetime(work["timestamp_utc"], utc=True)
    for col in ("open", "high", "low", "close"):
        work[col] = pd.to_numeric(work[col], errors="coerce").astype(float)

    if "volume" in work.columns:
        work["volume"] = pd.to_numeric(work["volume"], errors="coerce").fillna(0.0).astype(float)
    else:
        work["volume"] = 0.0

    work = (
        work.dropna(subset=["timestamp_utc", "open", "high", "low", "close"])
        .drop_duplicates(subset=["timestamp_utc"], keep="last")
        .sort_values("timestamp_utc")
        .reset_index(drop=True)
    )

    if "close_time_utc" in work.columns:
        work["close_time_utc"] = pd.to_datetime(work["close_time_utc"], utc=True)
        if work["close_time_utc"].isna().any():
            delta = _infer_bar_delta(work, timeframe)
            work["close_time_utc"] = work["close_time_utc"].fillna(work["timestamp_utc"] + delta)
    else:
        delta = _infer_bar_delta(work, timeframe)
        work["close_time_utc"] = work["timestamp_utc"] + delta

    if as_of_utc is not None:
        cutoff = pd.Timestamp(ensure_utc(as_of_utc))
        work = work[work["close_time_utc"] <= cutoff].reset_index(drop=True)

    return work


def compute_causal_atr(df: pd.DataFrame, period: int = 14) -> np.ndarray:
    """Compute strictly causal Wilder RMA Average True Range aligned to ``df`` rows."""
    if df.empty:
        return np.array([], dtype=float)
    if period < 1:
        raise ValueError("ATR period must be >= 1")
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    prev_close = df["close"].astype(float).shift(1)
    tr = pd.concat(
        [
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    atr = tr.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()
    return atr.to_numpy(dtype=float)


@dataclass(frozen=True, slots=True)
class SwingPoint:
    """Confirmed pivot swing high or swing low stamped at its confirming bar close."""

    swing_id: str
    kind: SwingKind
    tier: StructureTier
    bar_index: int
    confirm_bar_index: int
    price: float
    formed_at: datetime
    available_at: datetime


@dataclass(frozen=True, slots=True)
class StructureBreak:
    """Confirmed BOS, CHoCH, or MSS event on a closed candle beyond a confirmed swing."""

    break_id: str
    event_type: BreakEventType
    tier: StructureTier
    direction: BreakDirection
    broken_swing_id: str
    broken_level: float
    break_bar_index: int
    break_close: float
    break_body_size: float
    break_range: float
    body_to_range: float
    atr_at_break: float | None
    body_to_atr: float | None
    has_displacement: bool
    prior_trend: TrendDirection
    formed_at: datetime
    available_at: datetime


@dataclass(frozen=True, slots=True)
class StructureTierState:
    """Latest causal state summary for either INTERNAL or EXTERNAL market structure."""

    tier: StructureTier
    trend: TrendDirection
    last_swing_high: SwingPoint | None
    last_swing_low: SwingPoint | None
    last_break: StructureBreak | None
    available_at: datetime | None


@dataclass(frozen=True, slots=True)
class MarketStructureResult:
    """Complete immutable market structure analysis up to ``as_of_utc``."""

    as_of_utc: datetime | None
    bar_count: int
    internal_swings: list[SwingPoint]
    external_swings: list[SwingPoint]
    internal_breaks: list[StructureBreak]
    external_breaks: list[StructureBreak]
    internal_trend: TrendDirection
    external_trend: TrendDirection
    internal_state: StructureTierState
    external_state: StructureTierState

    @property
    def swings(self) -> list[SwingPoint]:
        """All confirmed internal and external swings sorted causally."""
        return sorted(
            [*self.internal_swings, *self.external_swings],
            key=lambda s: (s.available_at, s.tier, s.bar_index, s.kind),
        )

    @property
    def breaks(self) -> list[StructureBreak]:
        """All confirmed internal and external structure breaks sorted causally."""
        return sorted(
            [*self.internal_breaks, *self.external_breaks],
            key=lambda b: (b.available_at, b.tier, b.break_bar_index, b.direction),
        )


def _is_swing_high(highs: np.ndarray, pivot: int, left: int, right: int) -> bool:
    """Return True if ``pivot`` is strictly above left bars and >= right bars (leftmost tie-break)."""
    val = highs[pivot]
    if np.any(highs[pivot - left : pivot] >= val):
        return False
    if np.any(highs[pivot + 1 : pivot + right + 1] > val):
        return False
    return True


def _is_swing_low(lows: np.ndarray, pivot: int, left: int, right: int) -> bool:
    """Return True if ``pivot`` is strictly below left bars and <= right bars (leftmost tie-break)."""
    val = lows[pivot]
    if np.any(lows[pivot - left : pivot] <= val):
        return False
    if np.any(lows[pivot + 1 : pivot + right + 1] < val):
        return False
    return True


class MarketStructureEngine:
    """Causal, deterministic market structure engine tracking internal & external tiers."""

    def __init__(
        self,
        *,
        internal_left: int = 2,
        internal_right: int = 2,
        external_left: int = 5,
        external_right: int = 5,
        atr_period: int = 14,
        mss_displacement_atr_mult: float = 1.2,
        mss_min_body_ratio: float = 0.55,
    ) -> None:
        if internal_left < 1 or internal_right < 1:
            raise ValueError("internal_left and internal_right must be >= 1")
        if external_left < 1 or external_right < 1:
            raise ValueError("external_left and external_right must be >= 1")
        if atr_period < 1:
            raise ValueError("atr_period must be >= 1")
        self.internal_left = internal_left
        self.internal_right = internal_right
        self.external_left = external_left
        self.external_right = external_right
        self.atr_period = atr_period
        self.mss_displacement_atr_mult = mss_displacement_atr_mult
        self.mss_min_body_ratio = mss_min_body_ratio

    def _analyze_tier(
        self,
        *,
        tier: StructureTier,
        left: int,
        right: int,
        opens: np.ndarray,
        highs: np.ndarray,
        lows: np.ndarray,
        closes: np.ndarray,
        atr: np.ndarray,
        open_times: list[datetime],
        close_times: list[datetime],
    ) -> tuple[list[SwingPoint], list[StructureBreak], StructureTierState]:
        n = len(closes)
        swings: list[SwingPoint] = []
        breaks: list[StructureBreak] = []
        broken_ids: set[str] = set()

        trend: TrendDirection = "NEUTRAL"
        last_swing_high: SwingPoint | None = None
        last_swing_low: SwingPoint | None = None
        active_high: SwingPoint | None = None
        active_low: SwingPoint | None = None

        for b in range(n):
            # Step 1: Confirm pivot whose right-side confirmation bar just closed at b.
            pivot = b - right
            if pivot >= left:
                if _is_swing_high(highs, pivot, left, right):
                    price_h = float(highs[pivot])
                    sw_h = SwingPoint(
                        swing_id=make_event_id(
                            f"sw_{tier.lower()}_h",
                            open_times[pivot],
                            close_times[b],
                            round(price_h, 8),
                        ),
                        kind="SWING_HIGH",
                        tier=tier,
                        bar_index=pivot,
                        confirm_bar_index=b,
                        price=price_h,
                        formed_at=open_times[pivot],
                        available_at=close_times[b],
                    )
                    swings.append(sw_h)
                    last_swing_high = sw_h
                    active_high = sw_h

                if _is_swing_low(lows, pivot, left, right):
                    price_l = float(lows[pivot])
                    sw_l = SwingPoint(
                        swing_id=make_event_id(
                            f"sw_{tier.lower()}_l",
                            open_times[pivot],
                            close_times[b],
                            round(price_l, 8),
                        ),
                        kind="SWING_LOW",
                        tier=tier,
                        bar_index=pivot,
                        confirm_bar_index=b,
                        price=price_l,
                        formed_at=open_times[pivot],
                        available_at=close_times[b],
                    )
                    swings.append(sw_l)
                    last_swing_low = sw_l
                    active_low = sw_l

            # Step 2: Test closed bar b against currently confirmed unbroken swings.
            close_b = float(closes[b])
            open_b = float(opens[b])
            body_size = abs(close_b - open_b)
            candle_range = max(float(highs[b] - lows[b]), 0.0)
            body_to_range = body_size / candle_range if candle_range > 0.0 else 0.0
            atr_raw = float(atr[b])
            atr_at_break = atr_raw if np.isfinite(atr_raw) and atr_raw > 0.0 else None
            body_to_atr = (body_size / atr_at_break) if atr_at_break is not None else None
            has_displacement = bool(
                body_to_atr is not None
                and body_to_atr >= self.mss_displacement_atr_mult
                and body_to_range >= self.mss_min_body_ratio
            )

            if active_high is not None and active_high.swing_id not in broken_ids and close_b > active_high.price:
                broken_ids.add(active_high.swing_id)
                prior_trend = trend
                if prior_trend == "BEARISH":
                    event_type: BreakEventType = "MSS" if has_displacement else "CHoCH"
                else:
                    event_type = "BOS"
                trend = "BULLISH"
                breaks.append(
                    StructureBreak(
                        break_id=make_event_id(
                            f"brk_{tier.lower()}_{event_type.lower()}_u",
                            open_times[b],
                            active_high.swing_id,
                            round(close_b, 8),
                        ),
                        event_type=event_type,
                        tier=tier,
                        direction="BULLISH",
                        broken_swing_id=active_high.swing_id,
                        broken_level=active_high.price,
                        break_bar_index=b,
                        break_close=close_b,
                        break_body_size=body_size,
                        break_range=candle_range,
                        body_to_range=body_to_range,
                        atr_at_break=atr_at_break,
                        body_to_atr=body_to_atr,
                        has_displacement=has_displacement,
                        prior_trend=prior_trend,
                        formed_at=open_times[b],
                        available_at=close_times[b],
                    )
                )
                active_high = None

            if active_low is not None and active_low.swing_id not in broken_ids and close_b < active_low.price:
                broken_ids.add(active_low.swing_id)
                prior_trend = trend
                if prior_trend == "BULLISH":
                    event_type = "MSS" if has_displacement else "CHoCH"
                else:
                    event_type = "BOS"
                trend = "BEARISH"
                breaks.append(
                    StructureBreak(
                        break_id=make_event_id(
                            f"brk_{tier.lower()}_{event_type.lower()}_d",
                            open_times[b],
                            active_low.swing_id,
                            round(close_b, 8),
                        ),
                        event_type=event_type,
                        tier=tier,
                        direction="BEARISH",
                        broken_swing_id=active_low.swing_id,
                        broken_level=active_low.price,
                        break_bar_index=b,
                        break_close=close_b,
                        break_body_size=body_size,
                        break_range=candle_range,
                        body_to_range=body_to_range,
                        atr_at_break=atr_at_break,
                        body_to_atr=body_to_atr,
                        has_displacement=has_displacement,
                        prior_trend=prior_trend,
                        formed_at=open_times[b],
                        available_at=close_times[b],
                    )
                )
                active_low = None

        last_break = breaks[-1] if breaks else None
        state_candidates = [
            obj.available_at
            for obj in (last_swing_high, last_swing_low, last_break)
            if obj is not None
        ]
        state_available = max(state_candidates) if state_candidates else None
        state = StructureTierState(
            tier=tier,
            trend=trend,
            last_swing_high=last_swing_high,
            last_swing_low=last_swing_low,
            last_break=last_break,
            available_at=state_available,
        )
        return swings, breaks, state

    def analyze(
        self,
        df: pd.DataFrame,
        as_of_utc: datetime | None = None,
        *,
        timeframe: Timeframe | str | None = None,
    ) -> MarketStructureResult:
        """Analyze closed OHLCV bars and return strictly causal market structure state."""
        norm = normalize_ohlcv_df(df, as_of_utc=as_of_utc, timeframe=timeframe)
        if norm.empty:
            empty_int = StructureTierState("INTERNAL", "NEUTRAL", None, None, None, None)
            empty_ext = StructureTierState("EXTERNAL", "NEUTRAL", None, None, None, None)
            return MarketStructureResult(
                as_of_utc=ensure_utc(as_of_utc) if as_of_utc is not None else None,
                bar_count=0,
                internal_swings=[],
                external_swings=[],
                internal_breaks=[],
                external_breaks=[],
                internal_trend="NEUTRAL",
                external_trend="NEUTRAL",
                internal_state=empty_int,
                external_state=empty_ext,
            )

        opens = norm["open"].to_numpy(dtype=float)
        highs = norm["high"].to_numpy(dtype=float)
        lows = norm["low"].to_numpy(dtype=float)
        closes = norm["close"].to_numpy(dtype=float)
        atr = compute_causal_atr(norm, period=self.atr_period)
        open_times = [ensure_utc(ts) for ts in norm["timestamp_utc"]]
        close_times = [ensure_utc(ts) for ts in norm["close_time_utc"]]
        effective_as_of = ensure_utc(as_of_utc) if as_of_utc is not None else close_times[-1]

        int_swings, int_breaks, int_state = self._analyze_tier(
            tier="INTERNAL",
            left=self.internal_left,
            right=self.internal_right,
            opens=opens,
            highs=highs,
            lows=lows,
            closes=closes,
            atr=atr,
            open_times=open_times,
            close_times=close_times,
        )
        ext_swings, ext_breaks, ext_state = self._analyze_tier(
            tier="EXTERNAL",
            left=self.external_left,
            right=self.external_right,
            opens=opens,
            highs=highs,
            lows=lows,
            closes=closes,
            atr=atr,
            open_times=open_times,
            close_times=close_times,
        )
        return MarketStructureResult(
            as_of_utc=effective_as_of,
            bar_count=len(norm),
            internal_swings=int_swings,
            external_swings=ext_swings,
            internal_breaks=int_breaks,
            external_breaks=ext_breaks,
            internal_trend=int_state.trend,
            external_trend=ext_state.trend,
            internal_state=int_state,
            external_state=ext_state,
        )

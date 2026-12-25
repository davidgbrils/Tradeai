"""Base contracts, MTF presets, and strictly causal helpers for NEXUS strategies."""

from __future__ import annotations

import hashlib
import math
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, ClassVar, Literal

import numpy as np
import pandas as pd
from pydantic import Field

from nexus.engines.session import SessionContext, SessionEngine
from nexus.schemas.common import AccountMode, NexusSchema, OrderSide, StrategyStatus, Timeframe
from nexus.schemas.market import SessionInfo
from nexus.schemas.ml import MLPrediction
from nexus.schemas.trading import PositionInfo, SignalEvidence, TradeProposal

UTC = timezone.utc

TIMEFRAME_TIMEDELTAS: dict[str, timedelta] = {
    Timeframe.M1.value: timedelta(minutes=1),
    Timeframe.M5.value: timedelta(minutes=5),
    Timeframe.M15.value: timedelta(minutes=15),
    Timeframe.M30.value: timedelta(minutes=30),
    Timeframe.H1.value: timedelta(hours=1),
    Timeframe.H4.value: timedelta(hours=4),
    Timeframe.D1.value: timedelta(days=1),
    Timeframe.W1.value: timedelta(weeks=1),
}

KILL_ZONES_PREFERRED = ("LONDON_OPEN", "NY_AM", "LONDON_CLOSE", "NY_PM")


def ensure_utc(ts: datetime | pd.Timestamp) -> datetime:
    """Return a timezone-aware UTC ``datetime`` instance."""
    if isinstance(ts, pd.Timestamp):
        dt = ts.to_pydatetime()
    else:
        dt = ts
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def tf_key(tf: Timeframe | str) -> str:
    """Normalize a timeframe enum or string to canonical uppercase key."""
    return tf.value if isinstance(tf, Timeframe) else str(tf).strip().upper()


def timeframe_to_timedelta(tf: Timeframe | str) -> timedelta:
    """Return bar duration ``timedelta`` for a canonical NEXUS timeframe."""
    key = tf_key(tf)
    if key not in TIMEFRAME_TIMEDELTAS:
        raise ValueError(f"Unsupported timeframe: {tf!r}")
    return TIMEFRAME_TIMEDELTAS[key]


def price_digits_from_point(point: float) -> int:
    """Infer decimal precision from broker symbol ``point`` size."""
    if point <= 0.0 or not math.isfinite(point):
        return 5
    return max(0, min(8, int(round(-math.log10(point)))))


def round_price(price: float, point: float) -> float:
    """Round price to broker precision implied by ``point``."""
    return round(float(price), price_digits_from_point(point))


class MTFPreset(NexusSchema):
    """Multi-timeframe role hierarchy for causal top-down strategy evaluation."""

    name: str
    context: Timeframe
    structure: Timeframe
    setup: Timeframe
    entry: Timeframe

    INTRADAY: ClassVar[MTFPreset]
    SCALPING: ClassVar[MTFPreset]
    SWING: ClassVar[MTFPreset]


MTF_INTRADAY = MTFPreset(
    name="INTRADAY",
    context=Timeframe.H4,
    structure=Timeframe.H1,
    setup=Timeframe.M15,
    entry=Timeframe.M5,
)
MTF_SCALPING = MTFPreset(
    name="SCALPING",
    context=Timeframe.H1,
    structure=Timeframe.M15,
    setup=Timeframe.M5,
    entry=Timeframe.M1,
)
MTF_SWING = MTFPreset(
    name="SWING",
    context=Timeframe.D1,
    structure=Timeframe.H4,
    setup=Timeframe.H1,
    entry=Timeframe.H1,
)

MTFPreset.INTRADAY = MTF_INTRADAY
MTFPreset.SCALPING = MTF_SCALPING
MTFPreset.SWING = MTF_SWING

MTF_PRESETS: dict[str, MTFPreset] = {
    "INTRADAY": MTF_INTRADAY,
    "SCALPING": MTF_SCALPING,
    "SWING": MTF_SWING,
}


def get_mtf_preset(name: str) -> MTFPreset:
    """Look up a canonical MTF preset by name."""
    key = name.strip().upper()
    if key not in MTF_PRESETS:
        raise ValueError(f"Unknown MTF preset {name!r}. Valid: {sorted(MTF_PRESETS)}")
    return MTF_PRESETS[key]


class StrategyMetadata(NexusSchema):
    """Serializable strategy contract and validation metadata."""

    strategy_id: str
    name: str
    version: str
    status: StrategyStatus = StrategyStatus.EXPERIMENTAL
    supported_symbols: list[str] = Field(
        default_factory=lambda: ["EURUSD", "GBPUSD", "USDJPY", "XAUUSD"]
    )
    supported_timeframes: list[Timeframe] = Field(
        default_factory=lambda: [Timeframe.M1, Timeframe.M5, Timeframe.M15, Timeframe.H1, Timeframe.H4, Timeframe.D1]
    )
    mtf_preset: MTFPreset = Field(default_factory=lambda: MTF_INTRADAY)
    entry_rules: list[str] = Field(default_factory=list)
    exit_rules: list[str] = Field(default_factory=list)
    invalidation_rules: list[str] = Field(default_factory=list)
    regime_requirements: list[str] = Field(default_factory=list)
    session_requirements: list[str] = Field(default_factory=list)
    cost_constraints: dict[str, Any] = Field(default_factory=dict)
    parameters: dict[str, Any] = Field(default_factory=dict)
    description: str = ""


def prepare_ohlcv_df(
    df: pd.DataFrame | None,
    *,
    as_of_utc: datetime | None = None,
    timeframe: Timeframe | str | None = None,
) -> pd.DataFrame:
    """Normalize OHLCV DataFrame and enforce strict causality (``close_time_utc <= as_of_utc``).

    Supports either a ``timestamp_utc`` column or a ``DatetimeIndex``. Missing
    ``close_time_utc`` values are derived using ``timeframe`` or the median bar spacing.
    """
    required_cols = ("open", "high", "low", "close")
    if df is None or len(df) == 0:
        return pd.DataFrame(
            columns=["timestamp_utc", "close_time_utc", "open", "high", "low", "close", "volume"]
        )

    out = df.copy()
    if "timestamp_utc" not in out.columns:
        if isinstance(out.index, pd.DatetimeIndex):
            out = out.reset_index().rename(columns={out.index.name or "index": "timestamp_utc"})
        elif "timestamp" in out.columns:
            out = out.rename(columns={"timestamp": "timestamp_utc"})
        else:
            raise ValueError("OHLCV DataFrame must contain 'timestamp_utc' column or DatetimeIndex.")

    for col in required_cols:
        if col not in out.columns:
            raise ValueError(f"OHLCV DataFrame missing required column: {col!r}")
        out[col] = pd.to_numeric(out[col], errors="coerce").astype(float)

    if "volume" in out.columns:
        out["volume"] = pd.to_numeric(out["volume"], errors="coerce").fillna(0.0).astype(float)
    else:
        out["volume"] = 0.0

    out["timestamp_utc"] = pd.to_datetime(out["timestamp_utc"], utc=True)
    out = out.dropna(subset=["timestamp_utc", "open", "high", "low", "close"])
    out = out.sort_values("timestamp_utc", kind="mergesort").drop_duplicates(
        subset=["timestamp_utc"], keep="last"
    )

    if "close_time_utc" in out.columns:
        out["close_time_utc"] = pd.to_datetime(out["close_time_utc"], utc=True)
    else:
        if timeframe is not None:
            delta = timeframe_to_timedelta(timeframe)
        elif len(out) >= 2:
            diffs = out["timestamp_utc"].diff().dropna()
            delta = diffs.median() if len(diffs) else timedelta(hours=1)
        else:
            delta = timedelta(hours=1)
        out["close_time_utc"] = out["timestamp_utc"] + delta

    if as_of_utc is not None:
        cutoff = pd.Timestamp(ensure_utc(as_of_utc))
        out = out.loc[out["close_time_utc"] <= cutoff]

    return out.reset_index(drop=True)


@dataclass(slots=True)
class StrategyContext:
    """Point-in-time market and symbol context handed to ``BaseStrategy.evaluate``."""

    symbol: str
    primary_timeframe: Timeframe | str
    mtf_bars: dict[str, pd.DataFrame]
    as_of_utc: datetime
    session_info: SessionInfo | None = None
    account_mode: AccountMode = AccountMode.BACKTEST
    spread_points: float = 0.0
    commission_per_lot: float = 0.0
    pip_size: float = 0.0001
    point: float = 0.00001
    stops_level: int = 0
    ml_prediction: MLPrediction | None = None
    market_snapshot_id: str = ""
    contract_size: float = 100000.0
    slippage_points: float = 0.0
    _prepared_cache: dict[str, pd.DataFrame] = field(default_factory=dict, repr=False, compare=False)

    def __post_init__(self) -> None:
        self.symbol = self.symbol.strip().upper()
        self.as_of_utc = ensure_utc(self.as_of_utc)

    @property
    def spread_price(self) -> float:
        """Current spread expressed in symbol price units."""
        return max(0.0, float(self.spread_points)) * float(self.point)

    @property
    def spread_pips(self) -> float:
        """Current spread expressed in pips."""
        if self.pip_size <= 0.0:
            return 0.0
        return self.spread_price / float(self.pip_size)

    @property
    def min_stop_distance(self) -> float:
        """Broker minimum stops level distance in price units."""
        return max(0, int(self.stops_level)) * float(self.point)

    def estimated_round_trip_cost_price(self) -> float:
        """Estimate total round-trip friction (spread + commission + slippage) in price units."""
        comm_price = (
            max(0.0, float(self.commission_per_lot)) / float(self.contract_size)
            if self.contract_size > 0.0
            else 0.0
        )
        slip_price = max(0.0, float(self.slippage_points)) * float(self.point)
        return self.spread_price + comm_price + slip_price

    def estimated_costs_usd(self, reference_lot: float = 0.01) -> float:
        """Estimate round-trip execution cost in USD for ``reference_lot`` (default 0.01 micro-lot)."""
        cost_price = self.estimated_round_trip_cost_price()
        return round(max(0.0, cost_price * float(self.contract_size) * float(reference_lot)), 4)

    def get_bars(self, timeframe: Timeframe | str | None = None) -> pd.DataFrame:
        """Return strictly closed bars (``close_time_utc <= as_of_utc``) for ``timeframe``."""
        target = tf_key(timeframe if timeframe is not None else self.primary_timeframe)
        if target in self._prepared_cache:
            return self._prepared_cache[target]

        raw: pd.DataFrame | None = None
        for k, v in self.mtf_bars.items():
            if tf_key(k) == target:
                raw = v
                break
        df = prepare_ohlcv_df(raw, as_of_utc=self.as_of_utc, timeframe=target)
        self._prepared_cache[target] = df
        return df

    def resolve_bars(self, *preferred_timeframes: Timeframe | str) -> tuple[str, pd.DataFrame]:
        """Return the first non-empty causal OHLCV DataFrame matching ``preferred_timeframes``."""
        for tf in preferred_timeframes:
            key = tf_key(tf)
            df = self.get_bars(key)
            if len(df) > 0:
                return key, df
        pkey = tf_key(self.primary_timeframe)
        return pkey, self.get_bars(pkey)

    def resolve_session_context(self, engine: SessionEngine | None = None) -> SessionContext:
        """Return DST-aware ``SessionContext`` at ``as_of_utc``."""
        sess_engine = engine if engine is not None else SessionEngine()
        return sess_engine.get_session_context(self.as_of_utc)


# ---------------------------------------------------------------------------
# Strictly causal quantitative & market-structure helpers (ZERO look-ahead)
# ---------------------------------------------------------------------------


def calc_ema(series: pd.Series, period: int) -> pd.Series:
    """Strictly causal Exponential Moving Average (recursive, NaN until ``period`` bars)."""
    if period < 1:
        raise ValueError("EMA period must be >= 1")
    values = pd.to_numeric(series, errors="coerce").astype(float)
    return values.ewm(span=period, adjust=False, min_periods=period).mean()


def calc_sma(series: pd.Series, period: int) -> pd.Series:
    """Strictly causal Simple Moving Average."""
    if period < 1:
        raise ValueError("SMA period must be >= 1")
    values = pd.to_numeric(series, errors="coerce").astype(float)
    return values.rolling(window=period, min_periods=period).mean()


def calc_rsi(series: pd.Series, period: int = 14) -> pd.Series:
    """Strictly causal Wilder RSI bounded in ``[0, 100]``."""
    if period < 1:
        raise ValueError("RSI period must be >= 1")
    values = pd.to_numeric(series, errors="coerce").astype(float)
    delta = values.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = gain.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()

    rsi = pd.Series(np.nan, index=values.index, dtype=float)
    valid = avg_gain.notna() & avg_loss.notna()
    zero_loss = valid & (avg_loss == 0.0)
    zero_both = zero_loss & (avg_gain == 0.0)
    normal = valid & (avg_loss > 0.0)

    rs = avg_gain[normal] / avg_loss[normal]
    rsi.loc[normal] = 100.0 - (100.0 / (1.0 + rs))
    rsi.loc[zero_loss & ~zero_both] = 100.0
    rsi.loc[zero_both] = 50.0
    return rsi


def calc_atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Strictly causal Wilder Average True Range."""
    if period < 1:
        raise ValueError("ATR period must be >= 1")
    high = pd.to_numeric(df["high"], errors="coerce").astype(float)
    low = pd.to_numeric(df["low"], errors="coerce").astype(float)
    close = pd.to_numeric(df["close"], errors="coerce").astype(float)
    prev_close = close.shift(1)

    tr_components = pd.concat(
        [
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    )
    tr = tr_components.max(axis=1, skipna=True)
    return tr.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()


def calc_bb(
    series: pd.Series,
    period: int = 20,
    std_mult: float = 2.0,
) -> tuple[pd.Series, pd.Series, pd.Series, pd.Series]:
    """Strictly causal Bollinger Bands returning ``(upper, middle, lower, width)``."""
    if period < 1:
        raise ValueError("Bollinger period must be >= 1")
    values = pd.to_numeric(series, errors="coerce").astype(float)
    middle = values.rolling(window=period, min_periods=period).mean()
    std = values.rolling(window=period, min_periods=period).std(ddof=0)
    upper = middle + std_mult * std
    lower = middle - std_mult * std
    width = (upper - lower) / middle.replace(0.0, np.nan)
    return upper, middle, lower, width


def calc_adx(
    df: pd.DataFrame,
    period: int = 14,
) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Strictly causal Wilder ADX returning ``(adx, plus_di, minus_di)``."""
    if period < 1:
        raise ValueError("ADX period must be >= 1")
    high = pd.to_numeric(df["high"], errors="coerce").astype(float)
    low = pd.to_numeric(df["low"], errors="coerce").astype(float)
    atr = calc_atr(df, period=period)

    up_move = high.diff()
    down_move = -low.diff()
    plus_dm = pd.Series(
        np.where((up_move > down_move) & (up_move > 0.0), up_move, 0.0),
        index=df.index,
        dtype=float,
    )
    minus_dm = pd.Series(
        np.where((down_move > up_move) & (down_move > 0.0), down_move, 0.0),
        index=df.index,
        dtype=float,
    )
    # Match NaN at bar 0 where diff is undefined.
    plus_dm.iloc[:1] = np.nan
    minus_dm.iloc[:1] = np.nan

    smoothed_plus = plus_dm.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    smoothed_minus = minus_dm.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    safe_atr = atr.replace(0.0, np.nan)

    plus_di = 100.0 * (smoothed_plus / safe_atr)
    minus_di = 100.0 * (smoothed_minus / safe_atr)
    denom = (plus_di + minus_di).replace(0.0, np.nan)
    dx = 100.0 * ((plus_di - minus_di).abs() / denom)
    adx = dx.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    return adx, plus_di, minus_di


@dataclass(frozen=True, slots=True)
class SwingPoint:
    """Confirmed pivot high or low with explicit causal availability timestamp."""

    index: int
    confirm_index: int
    kind: Literal["HIGH", "LOW"]
    price: float
    formed_at: datetime
    available_at: datetime


@dataclass(frozen=True, slots=True)
class FVGZone:
    """Confirmed 3-candle Fair Value Gap stamped at the 3rd candle close."""

    index: int
    direction: Literal["BULLISH", "BEARISH"]
    low: float
    high: float
    midpoint: float
    size: float
    formed_at: datetime
    available_at: datetime
    tapped_at: datetime | None = None
    invalidated_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class EqualLevel:
    """Confirmed Equal Highs (EQH) or Equal Lows (EQL) liquidity pool."""

    kind: Literal["EQH", "EQL"]
    price: float
    first_index: int
    second_index: int
    formed_at: datetime
    available_at: datetime


@dataclass(frozen=True, slots=True)
class LiquiditySweep:
    """Objective price excursion beyond a confirmed prior liquidity level followed by reclaim.

    NOTE: A sweep is strictly an objective price-action event (wick excursion + close
    back inside the prior level), NOT proof of institutional manipulation.
    """

    index: int
    direction: Literal["BULLISH", "BEARISH"]
    swept_level: float
    sweep_extreme: float
    source_index: int
    source_available_at: datetime
    formed_at: datetime
    available_at: datetime
    source: str = "SWING"


def _fast_ensure_prepared(
    df: pd.DataFrame,
    as_of_utc: datetime | None = None,
) -> pd.DataFrame:
    """Avoid full DataFrame copy/re-parse when ``df`` is already normalized and causally bounded."""
    if (
        isinstance(df, pd.DataFrame)
        and len(df) > 0
        and "timestamp_utc" in df.columns
        and "close_time_utc" in df.columns
        and isinstance(df["timestamp_utc"].dtype, pd.DatetimeTZDtype)
        and isinstance(df["close_time_utc"].dtype, pd.DatetimeTZDtype)
        and df["high"].dtype == np.float64
        and df["low"].dtype == np.float64
        and df["close"].dtype == np.float64
        and df["timestamp_utc"].is_monotonic_increasing
        and isinstance(df.index, pd.RangeIndex)
    ):
        if as_of_utc is None or df["close_time_utc"].iloc[-1] <= pd.Timestamp(ensure_utc(as_of_utc)):
            return df
    return prepare_ohlcv_df(df, as_of_utc=as_of_utc)


def _ts_epoch_ns(series: pd.Series) -> np.ndarray:
    """Return int64 nanoseconds-since-epoch for fast causal timestamp comparison."""
    return pd.DatetimeIndex(series).as_unit("ns").asi8


def _ns_to_utc_dt(ns_val: int) -> datetime:
    """Convert int64 epoch nanoseconds to timezone-aware UTC ``datetime``."""
    return pd.Timestamp(int(ns_val), unit="ns", tz="UTC").to_pydatetime()


def find_confirmed_swings(
    df: pd.DataFrame,
    left_bars: int = 2,
    right_bars: int = 2,
    *,
    as_of_utc: datetime | None = None,
) -> list[SwingPoint]:
    """Return causally confirmed swing highs/lows.

    A pivot at bar ``i`` is ONLY confirmed after bar ``i + right_bars`` has closed
    (``available_at = close_time_utc[i + right_bars]``).
    """
    if left_bars < 1 or right_bars < 1:
        raise ValueError("left_bars and right_bars must be >= 1")
    norm = _fast_ensure_prepared(df, as_of_utc=as_of_utc)
    n = len(norm)
    if n < left_bars + right_bars + 1:
        return []

    highs = norm["high"].to_numpy(dtype=np.float64, copy=False)
    lows = norm["low"].to_numpy(dtype=np.float64, copy=False)
    open_ns = _ts_epoch_ns(norm["timestamp_utc"])
    close_ns = _ts_epoch_ns(norm["close_time_utc"])
    cutoff_ns = int(pd.Timestamp(ensure_utc(as_of_utc)).as_unit("ns").value) if as_of_utc is not None else None

    end_i = n - right_bars
    sl = slice(left_bars, end_i)
    h_center = highs[sl]
    l_center = lows[sl]

    is_sh = np.ones(end_i - left_bars, dtype=bool)
    is_sl = np.ones(end_i - left_bars, dtype=bool)
    for k in range(1, left_bars + 1):
        is_sh &= h_center > highs[left_bars - k : end_i - k]
        is_sl &= l_center < lows[left_bars - k : end_i - k]
    for k in range(1, right_bars + 1):
        is_sh &= h_center >= highs[left_bars + k : end_i + k]
        is_sl &= l_center <= lows[left_bars + k : end_i + k]

    # Collect in pivot index order (HIGH before LOW on same bar, matching reference).
    sh_indices = np.flatnonzero(is_sh) + left_bars
    sl_indices = np.flatnonzero(is_sl) + left_bars
    events: list[tuple[int, int, str]] = [(int(i), 0, "HIGH") for i in sh_indices]
    events.extend((int(i), 1, "LOW") for i in sl_indices)
    events.sort()

    swings: list[SwingPoint] = []
    for i, _, kind in events:
        confirm_idx = i + right_bars
        avail_ns = int(close_ns[confirm_idx])
        if cutoff_ns is not None and avail_ns > cutoff_ns:
            continue
        price = float(highs[i]) if kind == "HIGH" else float(lows[i])
        swings.append(
            SwingPoint(
                index=i,
                confirm_index=confirm_idx,
                kind=kind,  # type: ignore[arg-type]
                price=price,
                formed_at=_ns_to_utc_dt(int(open_ns[i])),
                available_at=_ns_to_utc_dt(avail_ns),
            )
        )
    return swings


def find_equal_levels(
    swings: list[SwingPoint],
    tolerance_price: float,
) -> list[EqualLevel]:
    """Identify EQH/EQL pools strictly from confirmed swings within ``tolerance_price``."""
    if tolerance_price < 0.0:
        raise ValueError("tolerance_price must be >= 0")
    eq_levels: list[EqualLevel] = []
    highs = [s for s in swings if s.kind == "HIGH"]
    lows = [s for s in swings if s.kind == "LOW"]

    for kind, group in (("EQH", highs), ("EQL", lows)):
        for idx in range(1, len(group)):
            prev_s = group[idx - 1]
            curr_s = group[idx]
            if abs(curr_s.price - prev_s.price) <= tolerance_price:
                level = max(prev_s.price, curr_s.price) if kind == "EQH" else min(prev_s.price, curr_s.price)
                eq_levels.append(
                    EqualLevel(
                        kind=kind,  # type: ignore[arg-type]
                        price=float(level),
                        first_index=prev_s.index,
                        second_index=curr_s.index,
                        formed_at=prev_s.formed_at,
                        available_at=curr_s.available_at,
                    )
                )
    return sorted(eq_levels, key=lambda item: (item.available_at, item.second_index))


def find_confirmed_fvgs(
    df: pd.DataFrame,
    *,
    min_gap_price: float = 0.0,
    min_atr_mult: float = 0.0,
    atr_period: int = 14,
    as_of_utc: datetime | None = None,
) -> list[FVGZone]:
    """Return causally confirmed 3-candle FVGs with causal tap/invalidation timestamps.

    A 3-candle FVG over bars ``(i-2, i-1, i)`` is confirmed ONLY when bar ``i`` closes.
    ``tapped_at`` and ``invalidated_at`` scan strictly within the provided closed bars
    (never past ``as_of_utc``).
    """
    norm = _fast_ensure_prepared(df, as_of_utc=as_of_utc)
    n = len(norm)
    if n < 3:
        return []

    highs = norm["high"].to_numpy(dtype=np.float64, copy=False)
    lows = norm["low"].to_numpy(dtype=np.float64, copy=False)
    closes = norm["close"].to_numpy(dtype=np.float64, copy=False)
    open_ns = _ts_epoch_ns(norm["timestamp_utc"])
    close_ns = _ts_epoch_ns(norm["close_time_utc"])

    thresholds = np.full(n - 2, float(min_gap_price), dtype=np.float64)
    if min_atr_mult > 0.0:
        atr_vals = calc_atr(norm, period=atr_period).to_numpy(dtype=np.float64, copy=False)[2:]
        finite = np.isfinite(atr_vals)
        thresholds[finite] = np.maximum(thresholds[finite], min_atr_mult * atr_vals[finite])

    bull_gaps = lows[2:] - highs[:-2]
    bear_gaps = lows[:-2] - highs[2:]
    bull_idx = np.flatnonzero((bull_gaps > 0.0) & (bull_gaps >= thresholds)) + 2
    bear_idx = np.flatnonzero((bear_gaps > 0.0) & (bear_gaps >= thresholds)) + 2

    events: list[tuple[int, int, str]] = [(int(i), 0, "BULLISH") for i in bull_idx]
    events.extend((int(i), 1, "BEARISH") for i in bear_idx)
    events.sort()

    zones: list[FVGZone] = []
    for i, _, direction in events:
        if direction == "BULLISH":
            z_low = float(highs[i - 2])
            z_high = float(lows[i])
            gap = z_high - z_low
            inv_rel = np.flatnonzero(closes[i + 1 :] < z_low)
            inv_j = (i + 1 + int(inv_rel[0])) if inv_rel.size else None
            tap_end = inv_j + 1 if inv_j is not None else n
            tap_rel = np.flatnonzero(lows[i + 1 : tap_end] <= z_high)
            tap_j = (i + 1 + int(tap_rel[0])) if tap_rel.size else None
        else:
            z_low = float(highs[i])
            z_high = float(lows[i - 2])
            gap = z_high - z_low
            inv_rel = np.flatnonzero(closes[i + 1 :] > z_high)
            inv_j = (i + 1 + int(inv_rel[0])) if inv_rel.size else None
            tap_end = inv_j + 1 if inv_j is not None else n
            tap_rel = np.flatnonzero(highs[i + 1 : tap_end] >= z_low)
            tap_j = (i + 1 + int(tap_rel[0])) if tap_rel.size else None

        zones.append(
            FVGZone(
                index=i,
                direction=direction,  # type: ignore[arg-type]
                low=z_low,
                high=z_high,
                midpoint=0.5 * (z_low + z_high),
                size=float(gap),
                formed_at=_ns_to_utc_dt(int(open_ns[i - 1])),
                available_at=_ns_to_utc_dt(int(close_ns[i])),
                tapped_at=_ns_to_utc_dt(int(close_ns[tap_j])) if tap_j is not None else None,
                invalidated_at=_ns_to_utc_dt(int(close_ns[inv_j])) if inv_j is not None else None,
            )
        )
    return zones


def find_liquidity_sweeps(
    df: pd.DataFrame,
    *,
    swings: list[SwingPoint] | None = None,
    left_bars: int = 2,
    right_bars: int = 2,
    min_pierce_price: float = 0.0,
    max_active_levels: int = 25,
    as_of_utc: datetime | None = None,
) -> list[LiquiditySweep]:
    """Detect objective BSL/SSL sweeps strictly after swing confirmation.

    A level becomes eligible ONLY at bars with ``timestamp_utc >= swing.available_at``.
    Each level is consumed once swept or cleanly closed through.
    """
    norm = _fast_ensure_prepared(df, as_of_utc=as_of_utc)
    n = len(norm)
    if n == 0:
        return []

    swing_list = (
        sorted(swings, key=lambda s: (s.available_at, s.index))
        if swings is not None
        else sorted(
            find_confirmed_swings(norm, left_bars=left_bars, right_bars=right_bars),
            key=lambda s: (s.available_at, s.index),
        )
    )
    if not swing_list:
        return []

    highs = norm["high"].to_numpy(dtype=np.float64, copy=False)
    lows = norm["low"].to_numpy(dtype=np.float64, copy=False)
    closes = norm["close"].to_numpy(dtype=np.float64, copy=False)
    open_ns = _ts_epoch_ns(norm["timestamp_utc"])
    close_ns = _ts_epoch_ns(norm["close_time_utc"])
    swing_avail_ns = [int(pd.Timestamp(ensure_utc(s.available_at)).as_unit("ns").value) for s in swing_list]
    n_swings = len(swing_list)

    active_highs: list[SwingPoint] = []
    active_lows: list[SwingPoint] = []
    cursor = 0
    sweeps: list[LiquiditySweep] = []

    for i in range(n):
        bar_open_ns = int(open_ns[i])
        while cursor < n_swings and swing_avail_ns[cursor] <= bar_open_ns:
            sp = swing_list[cursor]
            if sp.kind == "HIGH":
                active_highs.append(sp)
                if len(active_highs) > max_active_levels:
                    active_highs.pop(0)
            else:
                active_lows.append(sp)
                if len(active_lows) > max_active_levels:
                    active_lows.pop(0)
            cursor += 1

        h_i = float(highs[i])
        c_i = float(closes[i])
        if active_highs:
            remaining_highs: list[SwingPoint] = []
            best_bsl: SwingPoint | None = None
            for sp in active_highs:
                if h_i > sp.price + min_pierce_price:
                    if c_i < sp.price and (best_bsl is None or sp.price > best_bsl.price):
                        best_bsl = sp
                else:
                    remaining_highs.append(sp)
            active_highs = remaining_highs
            if best_bsl is not None:
                sweeps.append(
                    LiquiditySweep(
                        index=i,
                        direction="BEARISH",
                        swept_level=best_bsl.price,
                        sweep_extreme=h_i,
                        source_index=best_bsl.index,
                        source_available_at=best_bsl.available_at,
                        formed_at=_ns_to_utc_dt(bar_open_ns),
                        available_at=_ns_to_utc_dt(int(close_ns[i])),
                        source="BSL_SWING_HIGH",
                    )
                )

        l_i = float(lows[i])
        if active_lows:
            remaining_lows: list[SwingPoint] = []
            best_ssl: SwingPoint | None = None
            for sp in active_lows:
                if l_i < sp.price - min_pierce_price:
                    if c_i > sp.price and (best_ssl is None or sp.price < best_ssl.price):
                        best_ssl = sp
                else:
                    remaining_lows.append(sp)
            active_lows = remaining_lows
            if best_ssl is not None:
                sweeps.append(
                    LiquiditySweep(
                        index=i,
                        direction="BULLISH",
                        swept_level=best_ssl.price,
                        sweep_extreme=l_i,
                        source_index=best_ssl.index,
                        source_available_at=best_ssl.available_at,
                        formed_at=_ns_to_utc_dt(bar_open_ns),
                        available_at=_ns_to_utc_dt(int(close_ns[i])),
                        source="SSL_SWING_LOW",
                    )
                )

    return sweeps


def make_proposal_id(
    strategy_id: str,
    symbol: str,
    side: OrderSide,
    as_of_utc: datetime,
    entry: float,
) -> str:
    """Create a deterministic, replay-stable proposal identifier."""
    payload = f"{strategy_id}|{symbol.upper()}|{side.value}|{ensure_utc(as_of_utc).isoformat()}|{entry:.8f}"
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
    return f"prop-{digest}"


def build_trade_proposal(
    *,
    strategy_id: str,
    strategy_version: str,
    context: StrategyContext,
    side: OrderSide,
    proposed_entry: float,
    stop_loss: float,
    take_profit: float,
    evidence: list[SignalEvidence],
    invalidation_condition: str,
    entry_type: Literal["MARKET", "LIMIT", "STOP"] = "MARKET",
    min_rr: float = 2.0,
    expiry_minutes: int = 30,
    enforce_net_rr: bool = False,
) -> TradeProposal | None:
    """Validate geometry, stops level, and planned RR, then construct ``TradeProposal``."""
    entry = round_price(proposed_entry, context.point)
    sl = round_price(stop_loss, context.point)
    tp = round_price(take_profit, context.point)

    if not all(math.isfinite(x) and x > 0.0 for x in (entry, sl, tp)):
        return None

    if side == OrderSide.BUY:
        if not (sl < entry < tp):
            return None
        risk = entry - sl
        reward = tp - entry
    else:
        if not (tp < entry < sl):
            return None
        risk = sl - entry
        reward = entry - tp

    if risk <= 0.0 or reward <= 0.0:
        return None
    if context.min_stop_distance > 0.0 and risk < context.min_stop_distance:
        return None

    gross_rr = reward / risk
    cost_price = context.estimated_round_trip_cost_price()
    net_reward = reward - cost_price
    net_risk = risk + cost_price
    net_rr = (net_reward / net_risk) if (net_risk > 0.0 and net_reward > 0.0) else 0.0

    planned_rr = round(gross_rr, 4)
    if planned_rr < float(min_rr):
        return None
    if enforce_net_rr and net_rr < float(min_rr):
        return None

    snapshot_id = context.market_snapshot_id.strip() or (
        f"snap-{context.symbol}-{tf_key(context.primary_timeframe)}-{int(context.as_of_utc.timestamp())}"
    )

    return TradeProposal(
        proposal_id=make_proposal_id(strategy_id, context.symbol, side, context.as_of_utc, entry),
        strategy_id=strategy_id,
        strategy_version=strategy_version,
        symbol=context.symbol,
        side=side,
        entry_type=entry_type,
        proposed_entry=entry,
        stop_loss=sl,
        take_profit=tp,
        planned_rr=planned_rr,
        estimated_costs=context.estimated_costs_usd(reference_lot=0.01),
        market_snapshot_id=snapshot_id,
        evidence=evidence,
        invalidation_condition=invalidation_condition,
        expiration_time=context.as_of_utc + timedelta(minutes=max(1, int(expiry_minutes))),
        risk_approval_status="PENDING",
        execution_mode=context.account_mode,
    )


def default_evidence(
    source_agent: str,
    timeframe: Timeframe | str | None,
    signal_type: str,
    summary: str,
    confidence: float,
    metrics: dict[str, float | int | str | bool | None] | None = None,
    data_ref: str | None = None,
) -> SignalEvidence:
    """Build a clamped ``SignalEvidence`` record cleanly."""
    tf_enum: Timeframe | None = None
    if timeframe is not None:
        key = tf_key(timeframe)
        if key in Timeframe._value2member_map_:
            tf_enum = Timeframe(key)
    conf = max(0.0, min(1.0, float(confidence)))
    return SignalEvidence(
        source_agent=source_agent,
        timeframe=tf_enum,
        signal_type=signal_type,
        summary=summary,
        confidence=round(conf, 4),
        data_ref=data_ref,
        metrics=metrics or {},
    )


class BaseStrategy(ABC):
    """Abstract base class for all deterministic, zero-lookahead NEXUS strategies."""

    strategy_id: ClassVar[str]
    display_name: ClassVar[str]
    version: ClassVar[str] = "1.0.0"
    status: ClassVar[StrategyStatus] = StrategyStatus.EXPERIMENTAL
    default_mtf_preset: ClassVar[MTFPreset] = MTF_INTRADAY
    default_params: ClassVar[dict[str, Any]] = {}
    description: ClassVar[str] = ""
    entry_rules: ClassVar[tuple[str, ...]] = ()
    exit_rules: ClassVar[tuple[str, ...]] = ()
    invalidation_rules: ClassVar[tuple[str, ...]] = ()
    regime_requirements: ClassVar[tuple[str, ...]] = ()
    session_requirements: ClassVar[tuple[str, ...]] = ()
    supported_symbols: ClassVar[tuple[str, ...]] = ("EURUSD", "GBPUSD", "USDJPY", "XAUUSD")
    supported_timeframes: ClassVar[tuple[Timeframe, ...]] = (
        Timeframe.M1,
        Timeframe.M5,
        Timeframe.M15,
        Timeframe.H1,
        Timeframe.H4,
        Timeframe.D1,
    )

    def __init__(self, params: dict[str, Any] | None = None) -> None:
        self._params: dict[str, Any] = dict(self.default_params)
        self._session_engine = SessionEngine()
        if params:
            self.configure(params)

    @property
    def params(self) -> dict[str, Any]:
        """Return a shallow copy of current strategy parameters."""
        return dict(self._params)

    @property
    def metadata(self) -> StrategyMetadata:
        """Return canonical ``StrategyMetadata`` describing this strategy instance."""
        cost_constraints: dict[str, Any] = {}
        if "max_spread_points" in self._params:
            cost_constraints["max_spread_points"] = float(self._params["max_spread_points"])
        if "min_rr" in self._params:
            cost_constraints["min_planned_rr"] = float(self._params["min_rr"])
        return StrategyMetadata(
            strategy_id=self.strategy_id,
            name=self.display_name,
            version=self.version,
            status=self.status,
            supported_symbols=list(self.supported_symbols),
            supported_timeframes=list(self.supported_timeframes),
            mtf_preset=self.default_mtf_preset,
            entry_rules=list(self.entry_rules),
            exit_rules=list(self.exit_rules),
            invalidation_rules=list(self.invalidation_rules),
            regime_requirements=list(self.regime_requirements),
            session_requirements=list(self.session_requirements),
            cost_constraints=cost_constraints,
            parameters=dict(self._params),
            description=self.description,
        )

    def configure(self, params: dict[str, Any]) -> None:
        """Update configurable parameters; unknown keys raise ``ValueError``."""
        unknown = sorted(set(params.keys()) - set(self.default_params.keys()))
        if unknown:
            raise ValueError(
                f"Unknown parameter(s) for {self.strategy_id}: {unknown}. "
                f"Allowed: {sorted(self.default_params.keys())}"
            )
        self._params.update(params)

    def is_live_eligible(self) -> bool:
        """Return ``True`` ONLY when strategy status is ``StrategyStatus.BASELINE_VALIDATED``."""
        return self.metadata.status == StrategyStatus.BASELINE_VALIDATED

    def check_spread_allowed(self, context: StrategyContext) -> bool:
        """Return ``False`` when current spread exceeds configured ``max_spread_points``."""
        max_spread = self._params.get("max_spread_points")
        if max_spread is None:
            return True
        return float(context.spread_points) <= float(max_spread)

    def is_market_open(self, context: StrategyContext) -> bool:
        """Check whether FX market is open using ``SessionEngine`` and optional ``session_info``."""
        if context.session_info is not None and not context.session_info.is_active:
            return False
        return self._session_engine.is_market_open(context.as_of_utc)

    @abstractmethod
    def evaluate(self, context: StrategyContext) -> TradeProposal | None:
        """Evaluate strictly closed causal data in ``context`` and emit a ``TradeProposal`` or ``None``."""

    def check_exit(self, position: PositionInfo, context: StrategyContext) -> str | None:
        """Optional causal exit signal for an open position. Returns exit reason or ``None``."""
        return None

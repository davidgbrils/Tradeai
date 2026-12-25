"""Strictly causal technical indicator engine (Agent A03 VECTOR).

Every indicator value at bar ``t`` depends exclusively on input bars ``0..t``
(zero look-ahead / strict prefix invariance). Factor-family metadata is exposed
via ``INDICATOR_FAMILIES`` so downstream signal fusion can deduplicate correlated
indicators within the same family.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal, Sequence

import numpy as np
import pandas as pd

from nexus.schemas.common import Timeframe
from nexus.schemas.market import ChartOverlay

UTC = timezone.utc

IndicatorFamily = Literal["TREND", "MOMENTUM", "VOLATILITY", "VOLUME"]

# Canonical factor-family mapping for correlation deduplication in B09 FUSION.
INDICATOR_FAMILIES: dict[str, IndicatorFamily] = {
    # Short names
    "ema": "TREND",
    "sma": "TREND",
    "adx": "TREND",
    "plus_di": "TREND",
    "minus_di": "TREND",
    "rsi": "MOMENTUM",
    "macd": "MOMENTUM",
    "stochastic": "MOMENTUM",
    "atr": "VOLATILITY",
    "bollinger_bands": "VOLATILITY",
    "vwap": "VOLUME",
    # Default compute_all column names
    "ema_9": "TREND",
    "ema_20": "TREND",
    "ema_50": "TREND",
    "ema_200": "TREND",
    "sma_20": "TREND",
    "sma_50": "TREND",
    "adx_14": "TREND",
    "plus_di_14": "TREND",
    "minus_di_14": "TREND",
    "rsi_14": "MOMENTUM",
    "macd_line": "MOMENTUM",
    "macd_signal": "MOMENTUM",
    "macd_hist": "MOMENTUM",
    "stoch_k": "MOMENTUM",
    "stoch_d": "MOMENTUM",
    "atr_14": "VOLATILITY",
    "bb_upper": "VOLATILITY",
    "bb_middle": "TREND",
    "bb_lower": "VOLATILITY",
    "bb_width": "VOLATILITY",
}

_EMA_COLORS: dict[str, str] = {
    "ema_9": "#38bdf8",
    "ema_20": "#14b8a6",
    "ema_50": "#f59e0b",
    "ema_200": "#a855f7",
}

_REQUIRED_OHLC_COLS = ("high", "low", "close")


def _validate_positive_int(value: int, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be an integer >= 1, got {value!r}")
    return value


def _validate_ohlc_df(df: pd.DataFrame, require_volume: bool = False) -> None:
    missing = [col for col in _REQUIRED_OHLC_COLS if col not in df.columns]
    if require_volume and "volume" not in df.columns:
        missing.append("volume")
    if missing:
        raise ValueError(f"Missing required OHLCV columns: {missing}")


def _to_float_series(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series, errors="coerce").astype("float64")


def _wilder_rma(series: pd.Series, period: int) -> pd.Series:
    """Strictly causal Wilder Running Moving Average (RMA / SMMA).

    Seeds at the ``period``-th valid observation using the simple mean of the
    first ``period`` valid observations, then recurses forward only:
    ``rma[t] = (rma[t - 1] * (period - 1) + x[t]) / period``.
    """
    _validate_positive_int(period, "period")
    values = _to_float_series(series).to_numpy(dtype=np.float64, copy=False)
    n = values.shape[0]
    out = np.full(n, np.nan, dtype=np.float64)
    if n < period:
        return pd.Series(out, index=series.index, dtype="float64")

    valid_count = 0
    seed_sum = 0.0
    prev_rma = np.nan
    seeded = False

    for i in range(n):
        val = values[i]
        if not np.isfinite(val):
            continue
        if not seeded:
            seed_sum += val
            valid_count += 1
            if valid_count == period:
                prev_rma = seed_sum / float(period)
                out[i] = prev_rma
                seeded = True
        else:
            prev_rma = (prev_rma * (period - 1) + val) / float(period)
            out[i] = prev_rma

    return pd.Series(out, index=series.index, dtype="float64")


def _true_range(df: pd.DataFrame) -> pd.Series:
    """Strictly causal True Range series aligned to ``df.index``."""
    _validate_ohlc_df(df)
    high = _to_float_series(df["high"])
    low = _to_float_series(df["low"])
    prev_close = _to_float_series(df["close"]).shift(1)
    tr_components = pd.concat(
        [
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    )
    return tr_components.max(axis=1, skipna=True).astype("float64")


def _extract_utc_timestamps(df: pd.DataFrame) -> pd.Series:
    """Extract UTC bar-open timestamps as a pandas datetime64[ns, UTC] Series."""
    if "timestamp_utc" in df.columns:
        return pd.to_datetime(df["timestamp_utc"], utc=True)
    if isinstance(df.index, pd.DatetimeIndex):
        idx = df.index
        if idx.tz is None:
            idx = idx.tz_localize(UTC)
        else:
            idx = idx.tz_convert(UTC)
        return pd.Series(idx, index=df.index, name="timestamp_utc")
    raise ValueError(
        "DataFrame must contain a 'timestamp_utc' column or have a DatetimeIndex"
    )


def _clean_float(val: Any) -> float | None:
    if val is None:
        return None
    try:
        fval = float(val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(fval):
        return None
    return fval


def _to_utc_datetime(val: Any) -> datetime:
    ts = pd.Timestamp(val)
    if ts.tzinfo is None:
        return ts.tz_localize(UTC).to_pydatetime()
    return ts.tz_convert(UTC).to_pydatetime()


def _to_iso_utc(val: Any) -> str | None:
    if val is None or (isinstance(val, float) and not math.isfinite(val)):
        return None
    if pd.isna(val):
        return None
    return _to_utc_datetime(val).isoformat()


def _infer_family(col_name: str) -> IndicatorFamily:
    if col_name in INDICATOR_FAMILIES:
        return INDICATOR_FAMILIES[col_name]
    lower = col_name.lower()
    if lower.startswith(("ema_", "sma_", "adx_", "plus_di_", "minus_di_")):
        return "TREND"
    if lower.startswith(("rsi_", "macd_", "stoch_")):
        return "MOMENTUM"
    if lower.startswith(("atr_", "bb_")):
        return "VOLATILITY"
    if lower.startswith("vwap"):
        return "VOLUME"
    return "TREND"


@dataclass(frozen=True, slots=True)
class IndicatorConfig:
    """Default parameter configuration for ``TechnicalIndicatorEngine``."""

    ema_periods: tuple[int, ...] = (9, 20, 50, 200)
    sma_periods: tuple[int, ...] = (20, 50)
    rsi_period: int = 14
    macd_fast: int = 12
    macd_slow: int = 26
    macd_signal: int = 9
    atr_period: int = 14
    adx_period: int = 14
    bb_period: int = 20
    bb_std_mult: float = 2.0
    stoch_k_period: int = 14
    stoch_d_period: int = 3
    stoch_smooth_k: int = 3


class TechnicalIndicatorEngine:
    """Pure NumPy/Pandas strictly causal technical indicator engine (A03 VECTOR)."""

    AGENT_ID: str = "A03_VECTOR"

    def __init__(self, config: IndicatorConfig | None = None) -> None:
        self.config = config or IndicatorConfig()

    @staticmethod
    def ema(series: pd.Series, period: int) -> pd.Series:
        """Strictly causal Exponential Moving Average."""
        _validate_positive_int(period, "period")
        clean = _to_float_series(series)
        result = clean.ewm(span=period, adjust=False, min_periods=period).mean()
        result.name = f"ema_{period}"
        return result.astype("float64")

    @staticmethod
    def sma(series: pd.Series, period: int) -> pd.Series:
        """Strictly causal Simple Moving Average."""
        _validate_positive_int(period, "period")
        clean = _to_float_series(series)
        result = clean.rolling(window=period, min_periods=period).mean()
        result.name = f"sma_{period}"
        return result.astype("float64")

    @staticmethod
    def rsi(series: pd.Series, period: int = 14) -> pd.Series:
        """Strictly causal Relative Strength Index using Wilder smoothing."""
        _validate_positive_int(period, "period")
        clean = _to_float_series(series)
        delta = clean.diff()
        gain = delta.clip(lower=0.0)
        loss = (-delta).clip(lower=0.0)
        # Bar 0 has NaN delta; preserve NaN so Wilder seed uses bars 1..period.
        gain = gain.where(delta.notna(), np.nan)
        loss = loss.where(delta.notna(), np.nan)

        avg_gain = _wilder_rma(gain, period).to_numpy(dtype=np.float64, copy=False)
        avg_loss = _wilder_rma(loss, period).to_numpy(dtype=np.float64, copy=False)

        out = np.full(len(clean), np.nan, dtype=np.float64)
        for i in range(len(clean)):
            g = avg_gain[i]
            l = avg_loss[i]
            if not (np.isfinite(g) and np.isfinite(l)):
                continue
            if l == 0.0 and g == 0.0:
                out[i] = 50.0
            elif l == 0.0:
                out[i] = 100.0
            elif g == 0.0:
                out[i] = 0.0
            else:
                rs = g / l
                out[i] = 100.0 - (100.0 / (1.0 + rs))

        return pd.Series(out, index=series.index, name=f"rsi_{period}", dtype="float64")

    @classmethod
    def macd(
        cls,
        series: pd.Series,
        fast: int = 12,
        slow: int = 26,
        signal: int = 9,
    ) -> tuple[pd.Series, pd.Series, pd.Series]:
        """Strictly causal MACD returning ``(macd_line, signal_line, histogram)``."""
        _validate_positive_int(fast, "fast")
        _validate_positive_int(slow, "slow")
        _validate_positive_int(signal, "signal")
        if fast >= slow:
            raise ValueError(f"fast ({fast}) must be less than slow ({slow})")

        fast_ema = cls.ema(series, fast)
        slow_ema = cls.ema(series, slow)
        macd_line = (fast_ema - slow_ema).astype("float64")
        macd_line.name = "macd_line"

        signal_line = cls.ema(macd_line, signal)
        signal_line.name = "macd_signal"

        histogram = (macd_line - signal_line).astype("float64")
        histogram.name = "macd_hist"
        return macd_line, signal_line, histogram

    @staticmethod
    def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
        """Strictly causal Average True Range using Wilder smoothing."""
        _validate_positive_int(period, "period")
        tr = _true_range(df)
        result = _wilder_rma(tr, period)
        result.name = f"atr_{period}"
        return result.astype("float64")

    @staticmethod
    def adx(
        df: pd.DataFrame,
        period: int = 14,
    ) -> tuple[pd.Series, pd.Series, pd.Series]:
        """Strictly causal ADX returning ``(adx, plus_di, minus_di)``."""
        _validate_positive_int(period, "period")
        _validate_ohlc_df(df)

        high = _to_float_series(df["high"])
        low = _to_float_series(df["low"])
        up_move = high.diff()
        down_move = -low.diff()

        valid_diff = up_move.notna() & down_move.notna()
        plus_dm = pd.Series(
            np.where(valid_diff & (up_move > down_move) & (up_move > 0.0), up_move, 0.0),
            index=df.index,
            dtype="float64",
        ).where(valid_diff, np.nan)
        minus_dm = pd.Series(
            np.where(valid_diff & (down_move > up_move) & (down_move > 0.0), down_move, 0.0),
            index=df.index,
            dtype="float64",
        ).where(valid_diff, np.nan)

        # Align TR with DM (exclude bar 0 so all three Wilder RMAs seed identically).
        tr = _true_range(df).where(valid_diff, np.nan)

        smooth_tr = _wilder_rma(tr, period).to_numpy(dtype=np.float64, copy=False)
        smooth_plus = _wilder_rma(plus_dm, period).to_numpy(dtype=np.float64, copy=False)
        smooth_minus = _wilder_rma(minus_dm, period).to_numpy(dtype=np.float64, copy=False)

        n = len(df)
        plus_arr = np.full(n, np.nan, dtype=np.float64)
        minus_arr = np.full(n, np.nan, dtype=np.float64)
        dx_arr = np.full(n, np.nan, dtype=np.float64)

        for i in range(n):
            str_i = smooth_tr[i]
            sp_i = smooth_plus[i]
            sm_i = smooth_minus[i]
            if not (np.isfinite(str_i) and np.isfinite(sp_i) and np.isfinite(sm_i)):
                continue
            if str_i == 0.0:
                plus_arr[i] = 0.0
                minus_arr[i] = 0.0
                dx_arr[i] = 0.0
            else:
                p_di = 100.0 * sp_i / str_i
                m_di = 100.0 * sm_i / str_i
                plus_arr[i] = p_di
                minus_arr[i] = m_di
                di_sum = p_di + m_di
                dx_arr[i] = 0.0 if di_sum == 0.0 else 100.0 * abs(p_di - m_di) / di_sum

        plus_di = pd.Series(plus_arr, index=df.index, name=f"plus_di_{period}", dtype="float64")
        minus_di = pd.Series(minus_arr, index=df.index, name=f"minus_di_{period}", dtype="float64")
        dx_series = pd.Series(dx_arr, index=df.index, dtype="float64")
        adx_line = _wilder_rma(dx_series, period)
        adx_line.name = f"adx_{period}"
        return adx_line, plus_di, minus_di

    @classmethod
    def bollinger_bands(
        cls,
        series: pd.Series,
        period: int = 20,
        std_mult: float = 2.0,
    ) -> tuple[pd.Series, pd.Series, pd.Series, pd.Series]:
        """Strictly causal Bollinger Bands returning ``(upper, middle, lower, width)``."""
        _validate_positive_int(period, "period")
        if std_mult <= 0.0 or not math.isfinite(std_mult):
            raise ValueError(f"std_mult must be finite and > 0, got {std_mult!r}")

        clean = _to_float_series(series)
        middle = cls.sma(clean, period)
        middle.name = "bb_middle"
        rolling_std = clean.rolling(window=period, min_periods=period).std(ddof=0)
        upper = (middle + std_mult * rolling_std).astype("float64")
        upper.name = "bb_upper"
        lower = (middle - std_mult * rolling_std).astype("float64")
        lower.name = "bb_lower"
        width = ((upper - lower) / middle.replace(0.0, np.nan)).astype("float64")
        width.name = "bb_width"
        return upper, middle, lower, width

    @staticmethod
    def stochastic(
        df: pd.DataFrame,
        k_period: int = 14,
        d_period: int = 3,
        smooth_k: int = 3,
    ) -> tuple[pd.Series, pd.Series]:
        """Strictly causal Stochastic Oscillator returning ``(k, d)``."""
        _validate_positive_int(k_period, "k_period")
        _validate_positive_int(d_period, "d_period")
        _validate_positive_int(smooth_k, "smooth_k")
        _validate_ohlc_df(df)

        high = _to_float_series(df["high"])
        low = _to_float_series(df["low"])
        close = _to_float_series(df["close"])

        lowest_low = low.rolling(window=k_period, min_periods=k_period).min()
        highest_high = high.rolling(window=k_period, min_periods=k_period).max()
        span = highest_high - lowest_low

        raw_k_arr = np.full(len(df), np.nan, dtype=np.float64)
        span_vals = span.to_numpy(dtype=np.float64, copy=False)
        close_vals = close.to_numpy(dtype=np.float64, copy=False)
        low_vals = lowest_low.to_numpy(dtype=np.float64, copy=False)

        for i in range(len(df)):
            s = span_vals[i]
            c = close_vals[i]
            lo = low_vals[i]
            if not (np.isfinite(s) and np.isfinite(c) and np.isfinite(lo)):
                continue
            raw_k_arr[i] = 50.0 if s == 0.0 else 100.0 * (c - lo) / s

        raw_k = pd.Series(raw_k_arr, index=df.index, dtype="float64")
        k = raw_k.rolling(window=smooth_k, min_periods=smooth_k).mean().astype("float64")
        k.name = "stoch_k"
        d = k.rolling(window=d_period, min_periods=d_period).mean().astype("float64")
        d.name = "stoch_d"
        return k, d

    @staticmethod
    def vwap(df: pd.DataFrame) -> pd.Series:
        """Strictly causal session-resetting UTC-day VWAP."""
        _validate_ohlc_df(df, require_volume=True)
        if df.empty:
            return pd.Series([], index=df.index, name="vwap", dtype="float64")

        timestamps = _extract_utc_timestamps(df)
        utc_dates = timestamps.dt.floor("D")
        tp = (
            _to_float_series(df["high"])
            + _to_float_series(df["low"])
            + _to_float_series(df["close"])
        ) / 3.0
        vol = _to_float_series(df["volume"]).clip(lower=0.0)
        pv = tp * vol

        cum_pv = pv.groupby(utc_dates, sort=False).cumsum()
        cum_vol = vol.groupby(utc_dates, sort=False).cumsum()
        result = (cum_pv / cum_vol.replace(0.0, np.nan)).astype("float64")
        result.name = "vwap"
        return result

    def compute_all(self, df: pd.DataFrame) -> pd.DataFrame:
        """Compute all configured causal indicators aligned to input timestamps.

        Returns a DataFrame preserving ``df.index`` and carrying
        ``attrs["indicator_families"]`` mapping every indicator column to one of
        ``TREND | MOMENTUM | VOLATILITY | VOLUME``.
        """
        _validate_ohlc_df(df, require_volume=True)
        cfg = self.config
        close = _to_float_series(df["close"])

        data: dict[str, Any] = {}
        if "timestamp_utc" in df.columns:
            data["timestamp_utc"] = pd.to_datetime(df["timestamp_utc"], utc=True)
        elif isinstance(df.index, pd.DatetimeIndex):
            data["timestamp_utc"] = _extract_utc_timestamps(df)
        if "close_time_utc" in df.columns:
            data["close_time_utc"] = pd.to_datetime(df["close_time_utc"], utc=True)

        # Validate chronological ordering when timestamps are available.
        if "timestamp_utc" in data and not df.empty:
            ts_series = pd.Series(data["timestamp_utc"])
            if not ts_series.is_monotonic_increasing:
                raise ValueError("Input DataFrame timestamps must be sorted ascending")

        families: dict[str, IndicatorFamily] = {}

        for p in cfg.ema_periods:
            col = f"ema_{p}"
            data[col] = self.ema(close, p)
            families[col] = _infer_family(col)

        for p in cfg.sma_periods:
            col = f"sma_{p}"
            data[col] = self.sma(close, p)
            families[col] = _infer_family(col)

        rsi_col = f"rsi_{cfg.rsi_period}"
        data[rsi_col] = self.rsi(close, cfg.rsi_period)
        families[rsi_col] = "MOMENTUM"

        macd_line, macd_sig, macd_hist = self.macd(
            close,
            fast=cfg.macd_fast,
            slow=cfg.macd_slow,
            signal=cfg.macd_signal,
        )
        data["macd_line"] = macd_line
        data["macd_signal"] = macd_sig
        data["macd_hist"] = macd_hist
        families["macd_line"] = "MOMENTUM"
        families["macd_signal"] = "MOMENTUM"
        families["macd_hist"] = "MOMENTUM"

        atr_col = f"atr_{cfg.atr_period}"
        data[atr_col] = self.atr(df, cfg.atr_period)
        families[atr_col] = "VOLATILITY"

        adx_col = f"adx_{cfg.adx_period}"
        pdi_col = f"plus_di_{cfg.adx_period}"
        mdi_col = f"minus_di_{cfg.adx_period}"
        adx_line, plus_di, minus_di = self.adx(df, cfg.adx_period)
        data[adx_col] = adx_line
        data[pdi_col] = plus_di
        data[mdi_col] = minus_di
        families[adx_col] = "TREND"
        families[pdi_col] = "TREND"
        families[mdi_col] = "TREND"

        bb_upper, bb_middle, bb_lower, bb_width = self.bollinger_bands(
            close,
            period=cfg.bb_period,
            std_mult=cfg.bb_std_mult,
        )
        data["bb_upper"] = bb_upper
        data["bb_middle"] = bb_middle
        data["bb_lower"] = bb_lower
        data["bb_width"] = bb_width
        families["bb_upper"] = "VOLATILITY"
        families["bb_middle"] = "TREND"
        families["bb_lower"] = "VOLATILITY"
        families["bb_width"] = "VOLATILITY"

        stoch_k, stoch_d = self.stochastic(
            df,
            k_period=cfg.stoch_k_period,
            d_period=cfg.stoch_d_period,
            smooth_k=cfg.stoch_smooth_k,
        )
        data["stoch_k"] = stoch_k
        data["stoch_d"] = stoch_d
        families["stoch_k"] = "MOMENTUM"
        families["stoch_d"] = "MOMENTUM"

        data["vwap"] = self.vwap(df)
        families["vwap"] = "VOLUME"

        out = pd.DataFrame(data, index=df.index)
        out.attrs["indicator_families"] = families
        out.attrs["agent"] = self.AGENT_ID
        out.attrs["strictly_causal"] = True
        return out

    def latest_summary(
        self,
        df: pd.DataFrame,
        indicators_df: pd.DataFrame | None = None,
    ) -> dict[str, Any]:
        """Return clean JSON-serializable numeric readings for the latest bar."""
        ind = indicators_df if indicators_df is not None else self.compute_all(df)
        families: dict[str, IndicatorFamily] = dict(
            ind.attrs.get("indicator_families", INDICATOR_FAMILIES)
        )
        if df.empty or ind.empty:
            return {
                "agent": self.AGENT_ID,
                "bar_count": 0,
                "timestamp_utc": None,
                "close_time_utc": None,
                "close": None,
                "is_warmed_up": False,
                "values": {},
                "families": {
                    col: families.get(col, _infer_family(col))
                    for col in ind.columns
                    if col not in ("timestamp_utc", "close_time_utc")
                },
                "signals": {},
            }

        last_ind = ind.iloc[-1]
        last_close = _clean_float(df["close"].iloc[-1])

        values: dict[str, float | None] = {}
        active_families: dict[str, IndicatorFamily] = {}
        for col in ind.columns:
            if col in ("timestamp_utc", "close_time_utc"):
                continue
            values[col] = _clean_float(last_ind[col])
            active_families[col] = families.get(col, _infer_family(col))

        cfg = self.config
        rsi_val = values.get(f"rsi_{cfg.rsi_period}")
        macd_hist = values.get("macd_hist")
        adx_val = values.get(f"adx_{cfg.adx_period}")
        plus_di = values.get(f"plus_di_{cfg.adx_period}")
        minus_di = values.get(f"minus_di_{cfg.adx_period}")
        vwap_val = values.get("vwap")
        bb_upper = values.get("bb_upper")
        bb_lower = values.get("bb_lower")
        ema_fast = values.get(f"ema_{cfg.ema_periods[0]}") if cfg.ema_periods else None
        ema_mid = (
            values.get(f"ema_{cfg.ema_periods[1]}")
            if len(cfg.ema_periods) > 1
            else ema_fast
        )
        ema_slow = (
            values.get(f"ema_{cfg.ema_periods[2]}")
            if len(cfg.ema_periods) > 2
            else ema_mid
        )

        ema_bias: str = "NEUTRAL"
        if ema_fast is not None and ema_mid is not None:
            if ema_fast > ema_mid and (ema_slow is None or ema_mid >= ema_slow):
                ema_bias = "BULLISH"
            elif ema_fast < ema_mid and (ema_slow is None or ema_mid <= ema_slow):
                ema_bias = "BEARISH"

        rsi_state = "UNKNOWN"
        if rsi_val is not None:
            if rsi_val >= 70.0:
                rsi_state = "OVERBOUGHT"
            elif rsi_val <= 30.0:
                rsi_state = "OVERSOLD"
            elif rsi_val > 50.0:
                rsi_state = "BULLISH"
            elif rsi_val < 50.0:
                rsi_state = "BEARISH"
            else:
                rsi_state = "NEUTRAL"

        macd_bias = "UNKNOWN"
        if macd_hist is not None:
            macd_bias = "BULLISH" if macd_hist > 0 else ("BEARISH" if macd_hist < 0 else "NEUTRAL")

        adx_strength = "UNKNOWN"
        if adx_val is not None:
            adx_strength = "STRONG" if adx_val >= 25.0 else ("MODERATE" if adx_val >= 18.0 else "WEAK")

        di_bias = "UNKNOWN"
        if plus_di is not None and minus_di is not None:
            di_bias = "BULLISH" if plus_di > minus_di else ("BEARISH" if minus_di > plus_di else "NEUTRAL")

        price_vs_vwap = "UNKNOWN"
        if last_close is not None and vwap_val is not None:
            price_vs_vwap = (
                "ABOVE" if last_close > vwap_val else ("BELOW" if last_close < vwap_val else "AT")
            )

        bb_position: float | None = None
        if (
            last_close is not None
            and bb_upper is not None
            and bb_lower is not None
            and bb_upper > bb_lower
        ):
            bb_position = _clean_float((last_close - bb_lower) / (bb_upper - bb_lower))

        is_warmed_up = all(
            values.get(key) is not None
            for key in (
                f"rsi_{cfg.rsi_period}",
                f"atr_{cfg.atr_period}",
                f"adx_{cfg.adx_period}",
                "macd_hist",
                "bb_upper",
            )
        )

        ts_utc = _to_iso_utc(last_ind["timestamp_utc"]) if "timestamp_utc" in ind.columns else None
        close_ts = (
            _to_iso_utc(last_ind["close_time_utc"]) if "close_time_utc" in ind.columns else None
        )

        return {
            "agent": self.AGENT_ID,
            "bar_count": int(len(df)),
            "timestamp_utc": ts_utc,
            "close_time_utc": close_ts,
            "close": last_close,
            "is_warmed_up": is_warmed_up,
            "values": values,
            "families": active_families,
            "signals": {
                "ema_trend_bias": ema_bias,
                "rsi_state": rsi_state,
                "macd_bias": macd_bias,
                "adx_strength": adx_strength,
                "di_bias": di_bias,
                "price_vs_vwap": price_vs_vwap,
                "bb_position": bb_position,
            },
        }

    def to_chart_overlays(
        self,
        df: pd.DataFrame,
        symbol: str,
        timeframe: Timeframe | str,
        indicators_df: pd.DataFrame | None = None,
        overlay_columns: Sequence[str] | None = None,
        max_points: int = 200,
    ) -> list[ChartOverlay]:
        """Build TradingView Lightweight Charts ``ChartOverlay`` DTOs from indicators."""
        if df.empty:
            return []
        tf = timeframe if isinstance(timeframe, Timeframe) else Timeframe(timeframe)
        ind = indicators_df if indicators_df is not None else self.compute_all(df)
        if ind.empty:
            return []

        window = ind.iloc[-max(1, max_points) :]
        close_series = _to_float_series(df["close"]).iloc[-len(window) :]
        if "timestamp_utc" in window.columns:
            times = [_to_utc_datetime(t) for t in window["timestamp_utc"]]
        elif isinstance(window.index, pd.DatetimeIndex):
            times = [_to_utc_datetime(t) for t in window.index]
        else:
            raise ValueError("Cannot build ChartOverlay without timestamps")

        avail_times = (
            [_to_utc_datetime(t) for t in window["close_time_utc"]]
            if "close_time_utc" in window.columns
            else times
        )
        families: dict[str, IndicatorFamily] = dict(
            ind.attrs.get("indicator_families", INDICATOR_FAMILIES)
        )

        selected = (
            list(overlay_columns)
            if overlay_columns is not None
            else [f"ema_{p}" for p in self.config.ema_periods] + ["vwap"]
        )

        overlays: list[ChartOverlay] = []
        last_close = _clean_float(close_series.iloc[-1])

        for col in selected:
            if col not in window.columns:
                continue
            vals = window[col].to_numpy(dtype=np.float64, copy=False)
            points = [
                {"time": times[i].isoformat(), "value": float(vals[i])}
                for i in range(len(vals))
                if np.isfinite(vals[i])
            ]
            if not points:
                continue
            finite_vals = [p["value"] for p in points]
            latest_val = finite_vals[-1]
            direction: Literal["BULLISH", "BEARISH", "NEUTRAL"] = "NEUTRAL"
            if last_close is not None:
                if last_close > latest_val:
                    direction = "BULLISH"
                elif last_close < latest_val:
                    direction = "BEARISH"

            first_valid_idx = next(i for i in range(len(vals)) if np.isfinite(vals[i]))
            last_valid_idx = max(i for i in range(len(vals)) if np.isfinite(vals[i]))

            overlay_type: Literal["EMA", "ZONE"] = "EMA" if col.startswith(("ema_", "sma_")) else "ZONE"
            color = _EMA_COLORS.get(col, "#06b6d4" if col == "vwap" else "#94a3b8")

            overlays.append(
                ChartOverlay(
                    overlay_id=f"ind_{symbol}_{tf.value}_{col}",
                    symbol=symbol,
                    timeframe=tf,
                    overlay_type=overlay_type,
                    label=col.upper(),
                    start_time_utc=times[first_valid_idx],
                    end_time_utc=times[last_valid_idx],
                    price_high=max(finite_vals),
                    price_low=min(finite_vals),
                    direction=direction,
                    color=color,
                    metadata={
                        "agent": self.AGENT_ID,
                        "indicator": col,
                        "family": families.get(col, _infer_family(col)),
                        "latest_value": latest_val,
                        "available_at": avail_times[last_valid_idx].isoformat(),
                        "series": points,
                    },
                )
            )

        # Add combined Bollinger Band channel overlay when present and not excluded.
        if (
            overlay_columns is None
            and "bb_upper" in window.columns
            and "bb_lower" in window.columns
            and "bb_middle" in window.columns
        ):
            upper_vals = window["bb_upper"].to_numpy(dtype=np.float64, copy=False)
            mid_vals = window["bb_middle"].to_numpy(dtype=np.float64, copy=False)
            lower_vals = window["bb_lower"].to_numpy(dtype=np.float64, copy=False)
            band_points = [
                {
                    "time": times[i].isoformat(),
                    "upper": float(upper_vals[i]),
                    "middle": float(mid_vals[i]),
                    "lower": float(lower_vals[i]),
                }
                for i in range(len(times))
                if np.isfinite(upper_vals[i])
                and np.isfinite(mid_vals[i])
                and np.isfinite(lower_vals[i])
            ]
            if band_points:
                first_idx = next(
                    i
                    for i in range(len(times))
                    if np.isfinite(upper_vals[i])
                    and np.isfinite(mid_vals[i])
                    and np.isfinite(lower_vals[i])
                )
                last_idx = max(
                    i
                    for i in range(len(times))
                    if np.isfinite(upper_vals[i])
                    and np.isfinite(mid_vals[i])
                    and np.isfinite(lower_vals[i])
                )
                overlays.append(
                    ChartOverlay(
                        overlay_id=f"ind_{symbol}_{tf.value}_bb",
                        symbol=symbol,
                        timeframe=tf,
                        overlay_type="ZONE",
                        label=f"BB({self.config.bb_period},{self.config.bb_std_mult})",
                        start_time_utc=times[first_idx],
                        end_time_utc=times[last_idx],
                        price_high=max(p["upper"] for p in band_points),
                        price_low=min(p["lower"] for p in band_points),
                        direction="NEUTRAL",
                        color="#64748b",
                        metadata={
                            "agent": self.AGENT_ID,
                            "indicator": "bollinger_bands",
                            "family": "VOLATILITY",
                            "latest_upper": band_points[-1]["upper"],
                            "latest_middle": band_points[-1]["middle"],
                            "latest_lower": band_points[-1]["lower"],
                            "available_at": avail_times[last_idx].isoformat(),
                            "series": band_points,
                        },
                    )
                )

        return overlays


__all__ = [
    "INDICATOR_FAMILIES",
    "IndicatorConfig",
    "IndicatorFamily",
    "TechnicalIndicatorEngine",
]

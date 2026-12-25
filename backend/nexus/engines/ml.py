"""Leak-free baseline ML research, calibration, registry, inference, and drift engine (Agent B08 NEURON).

CRITICAL SAFETY INVARIANTS:
- Strict zero-lookahead feature engineering (closed-bar causal features only).
- Conservative triple-barrier labeling: if both TP and SL are touched within the
  same future bar, the label is ``0`` (SL assumed hit first).
- Strict chronological train/validation/test splits with index embargo AND
  timestamp purging (``label_end_time_utc < eval_start_time_utc``).
- Champion/Challenger governance: every newly trained model ALWAYS registers as
  ``promotion_status = "CHALLENGER"`` and is never auto-promoted to live use.
  Promotion to ``"CHAMPION"`` requires explicit non-empty ``approved_by`` with
  audit logging.
- Statistical honesty: accuracy, ROC-AUC, and Brier score are NOT profitability.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

import joblib
import numpy as np
import pandas as pd
from scipy import stats as scipy_stats
from sklearn.calibration import CalibratedClassifierCV, calibration_curve
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    brier_score_loss,
    f1_score,
    log_loss,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sqlalchemy import select
from sqlalchemy.orm import Session
from xgboost import XGBClassifier

try:
    from sklearn.frozen import FrozenEstimator as _FrozenEstimator
except ImportError:  # pragma: no cover - fallback for scikit-learn < 1.6
    _FrozenEstimator = None

from nexus.config import get_settings
from nexus.db.models import ModelVersionModel
from nexus.db.repositories import create_audit_log
from nexus.engines.indicators import TechnicalIndicatorEngine
from nexus.schemas.common import DataSourceType, Timeframe, utc_now
from nexus.schemas.ml import MLDriftReport, MLModelRecord, MLPrediction

UTC = timezone.utc

AGENT_ID: str = "B08_NEURON"
SUPPORTED_MODEL_TYPES: tuple[str, ...] = (
    "logistic_regression",
    "random_forest",
    "xgboost",
)
CONSERVATIVE_LABEL_RULE: str = "SL_FIRST_ON_SAME_BAR_AMBIGUITY"
ACCURACY_PROFITABILITY_NOTE: str = (
    "Classification accuracy, ROC-AUC, log loss, and Brier score measure statistical "
    "prediction quality only and do NOT equal trading profitability. Actual trading "
    "edge depends on risk-reward ratio, spread/commission/swap/slippage costs, "
    "regime stability, and position sizing."
)

PSI_MODERATE_THRESHOLD: float = 0.10
PSI_HIGH_THRESHOLD: float = 0.25
DEFAULT_RANDOM_STATE: int = 42
_PSI_EPS: float = 1e-4
_PSI_BINS: int = 10

_ALLOWED_HYPERPARAMS: dict[str, set[str]] = {
    "logistic_regression": {"alpha", "C", "max_iter", "class_weight", "solver"},
    "random_forest": {
        "n_estimators",
        "max_depth",
        "min_samples_split",
        "min_samples_leaf",
        "max_features",
        "class_weight",
    },
    "xgboost": {
        "n_estimators",
        "max_depth",
        "learning_rate",
        "subsample",
        "colsample_bytree",
        "min_child_weight",
        "reg_alpha",
        "reg_lambda",
        "gamma",
        "scale_pos_weight",
    },
}

_SAFE_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9_.\-]+$")


# --- Structured Exceptions ---


class MLEngineError(Exception):
    """Base error for B08 NEURON ML engine."""


class DataLeakageError(MLEngineError, ValueError):
    """Raised when train/evaluation splits or label horizons overlap."""


class ModelNotFoundError(MLEngineError, FileNotFoundError):
    """Raised when a requested model_id is absent from the registry."""


class ModelIntegrityError(MLEngineError, ValueError):
    """Raised when a model artifact fails path safety or SHA-256 verification."""


class PromotionError(MLEngineError, ValueError):
    """Raised when model promotion violates Champion/Challenger governance."""


# --- Data Containers ---


@dataclass(frozen=True)
class DatasetVersion:
    """Immutable dataset provenance and schema fingerprint."""

    dataset_hash: str
    dataset_version: str
    feature_schema: dict[str, str]
    data_source: str
    symbol: str
    timeframe: str
    date_range: dict[str, str]
    row_count: int
    positive_rate: float
    horizon_bars: int
    tp_atr_mult: float
    sl_atr_mult: float
    conservative_rule: str = CONSERVATIVE_LABEL_RULE

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SplitBundle:
    """Strictly purged chronological train / validation / test split."""

    X_train: pd.DataFrame
    y_train: pd.Series
    X_val: pd.DataFrame
    y_val: pd.Series
    X_test: pd.DataFrame
    y_test: pd.Series
    train_times: pd.Series
    val_times: pd.Series
    test_times: pd.Series
    train_label_end_times: pd.Series
    val_label_end_times: pd.Series
    test_label_end_times: pd.Series
    embargo_bars: int
    horizon_bars: int
    purged_train_rows: int
    purged_val_rows: int


@dataclass
class ModelRegistryEntry:
    """Rich versioned model metadata stored alongside the serialized artifact."""

    model_id: str
    model_name: str
    version: str
    model_type: str
    symbol: str
    timeframe: str
    promotion_status: Literal["CHALLENGER", "CHAMPION", "ARCHIVED"]
    status: Literal["TRAINED", "VALIDATED", "ACTIVE", "ARCHIVED", "FAILED"]
    dataset_source: str
    dataset_hash: str
    dataset_version: str
    feature_schema: dict[str, str]
    feature_columns: list[str]
    date_range: dict[str, str]
    artifact_path: str
    artifact_sha256: str
    train_metrics: dict[str, float | None]
    validation_metrics: dict[str, float | None]
    test_metrics: dict[str, float | None]
    walk_forward_metrics: dict[str, Any]
    calibration_method: str
    calibration_applied: bool
    calibration_curve: list[dict[str, Any]]
    feature_importances: dict[str, float]
    feature_coefficients: dict[str, float]
    hyperparameters: dict[str, Any]
    random_state: int
    leakage_checked: bool
    label_config: dict[str, Any]
    reference_feature_stats: dict[str, dict[str, Any]]
    approved_by: str | None = None
    approved_at: str | None = None
    accuracy_profitability_note: str = ACCURACY_PROFITABILITY_NOTE
    created_at: str = field(default_factory=lambda: utc_now().isoformat())
    audit_trail: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_model_record(self) -> MLModelRecord:
        """Convert to the canonical strict Pydantic ``MLModelRecord`` DTO."""
        clean_train = {
            k: float(v) for k, v in self.train_metrics.items() if isinstance(v, (int, float)) and math.isfinite(v)
        }
        clean_val = {
            k: float(v)
            for k, v in self.validation_metrics.items()
            if isinstance(v, (int, float)) and math.isfinite(v)
        }
        # Surface out-of-sample test metrics under explicit prefixes inside validation_metrics.
        for k, v in self.test_metrics.items():
            if isinstance(v, (int, float)) and math.isfinite(v):
                clean_val[f"test_{k}"] = float(v)

        return MLModelRecord(
            model_id=self.model_id,
            model_name=self.model_name,
            version=self.version,
            model_type=self.model_type.upper(),
            symbol=self.symbol,
            timeframe=_normalize_timeframe(self.timeframe),
            status=self.status,
            dataset_source=_normalize_data_source(self.dataset_source),
            artifact_path=self.artifact_path,
            feature_columns=list(self.feature_columns),
            train_metrics=clean_train,
            validation_metrics=clean_val,
            hyperparameters=dict(self.hyperparameters),
            leakage_checked=bool(self.leakage_checked),
            created_at=_parse_utc_datetime(self.created_at),
        )


# --- Internal Utilities ---


def _normalize_model_type(model_type: str) -> str:
    norm = str(model_type).strip().lower()
    if norm not in SUPPORTED_MODEL_TYPES:
        raise ValueError(
            f"Unsupported model_type {model_type!r}. Supported: {list(SUPPORTED_MODEL_TYPES)}"
        )
    return norm


def _normalize_timeframe(timeframe: Timeframe | str) -> Timeframe:
    if isinstance(timeframe, Timeframe):
        return timeframe
    return Timeframe(str(timeframe).strip().upper())


def _normalize_data_source(source: DataSourceType | str | None) -> DataSourceType:
    if source is None:
        return DataSourceType.SYNTHETIC_SEED_DATA
    if isinstance(source, DataSourceType):
        return source
    raw = str(source).strip().upper()
    try:
        return DataSourceType(raw)
    except ValueError:
        return DataSourceType.SYNTHETIC_SEED_DATA


def _parse_utc_datetime(value: datetime | str | pd.Timestamp) -> datetime:
    if isinstance(value, pd.Timestamp):
        ts = value
    elif isinstance(value, datetime):
        ts = pd.Timestamp(value)
    else:
        ts = pd.Timestamp(value)
    if ts.tzinfo is None:
        return ts.tz_localize(UTC).to_pydatetime()
    return ts.tz_convert(UTC).to_pydatetime()


def _to_utc_series(values: pd.Series | pd.Index | Sequence[Any], name: str = "ts") -> pd.Series:
    if isinstance(values, pd.Series):
        ser = pd.to_datetime(values, utc=True)
        ser.name = name
        return ser
    idx = pd.to_datetime(list(values), utc=True)
    return pd.Series(idx, name=name)


def _extract_bar_times(df: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    """Return ``(open_times_utc, close_times_utc)`` aligned to ``df.index``.

    Falls back to open times when ``close_time_utc`` is not provided.
    """
    if "timestamp_utc" in df.columns:
        open_ts = pd.to_datetime(df["timestamp_utc"], utc=True)
    elif isinstance(df.index, pd.DatetimeIndex):
        idx = df.index
        if idx.tz is None:
            idx = idx.tz_localize(UTC)
        else:
            idx = idx.tz_convert(UTC)
        open_ts = pd.Series(idx, index=df.index, name="timestamp_utc")
    else:
        raise ValueError("DataFrame must include a 'timestamp_utc' column or a DatetimeIndex")

    if not open_ts.is_monotonic_increasing:
        raise ValueError("Input DataFrame timestamps must be sorted ascending")

    if "close_time_utc" in df.columns:
        close_ts = pd.to_datetime(df["close_time_utc"], utc=True)
    else:
        close_ts = open_ts.copy()
        close_ts.name = "close_time_utc"

    return open_ts, close_ts


def _safe_divide(num: pd.Series, den: pd.Series, fill_when_zero: float = np.nan) -> pd.Series:
    num_f = pd.to_numeric(num, errors="coerce").astype("float64")
    den_f = pd.to_numeric(den, errors="coerce").astype("float64")
    out = num_f / den_f.replace(0.0, np.nan)
    if math.isfinite(fill_when_zero):
        out = out.where((den_f != 0.0) | den_f.isna(), fill_when_zero)
    return out.astype("float64")


def _clean_metric(value: Any) -> float | None:
    if value is None:
        return None
    try:
        fval = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(fval):
        return None
    return round(fval, 6)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    with tmp_path.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, allow_nan=False, default=str)
    os.replace(tmp_path, path)


def _validate_model_id(model_id: str) -> str:
    cleaned = str(model_id).strip()
    if not cleaned or not _SAFE_MODEL_ID_RE.match(cleaned) or ".." in cleaned:
        raise ModelNotFoundError(f"Invalid model_id: {model_id!r}")
    return cleaned


def _infer_data_source(df: pd.DataFrame, explicit_source: DataSourceType | str | None = None) -> str:
    if explicit_source is not None:
        return _normalize_data_source(explicit_source).value
    for col in ("data_source", "source"):
        if col in df.columns and not df.empty:
            val = df[col].iloc[-1]
            if pd.notna(val) and str(val).strip():
                return _normalize_data_source(str(val)).value
    return DataSourceType.SYNTHETIC_SEED_DATA.value


def _validate_ohlc_df(df: pd.DataFrame) -> None:
    required = {"open", "high", "low", "close"}
    missing = sorted(required - set(df.columns))
    if missing:
        raise ValueError(f"Missing required OHLC columns: {missing}")
    if df.empty:
        raise ValueError("Input OHLC DataFrame is empty")


# --- 1. Strictly Causal Feature Engineering ---


def build_features(df: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    """Build strictly causal closed-bar ML features aligned to ``df.index``.

    Every feature at bar ``t`` depends exclusively on bars ``0..t`` (strict prefix
    invariance — zero future-bar leakage). No global scaling or forward/backward
    fill is performed here; scalers belong strictly inside training-fold pipelines.
    """
    _validate_ohlc_df(df)
    _, close_ts = _extract_bar_times(df)

    open_ = pd.to_numeric(df["open"], errors="coerce").astype("float64")
    high = pd.to_numeric(df["high"], errors="coerce").astype("float64")
    low = pd.to_numeric(df["low"], errors="coerce").astype("float64")
    close = pd.to_numeric(df["close"], errors="coerce").astype("float64")

    if "spread_points" in df.columns:
        spread = pd.to_numeric(df["spread_points"], errors="coerce").astype("float64").clip(lower=0.0)
    else:
        spread = pd.Series(0.0, index=df.index, dtype="float64")

    feats: dict[str, pd.Series] = {}

    # Simple and log returns + explicit lags
    for k in (1, 3, 6, 12, 24):
        feats[f"ret_{k}"] = close.pct_change(k)
    log_close = np.log(close.where(close > 0.0, np.nan))
    for k in (1, 5, 12):
        feats[f"log_ret_{k}"] = log_close - log_close.shift(k)
    feats["log_ret_1_lag1"] = feats["log_ret_1"].shift(1)
    feats["log_ret_1_lag2"] = feats["log_ret_1"].shift(2)

    # Trend / EMA ratios (reusing verified causal TechnicalIndicatorEngine)
    ema_9 = TechnicalIndicatorEngine.ema(close, 9)
    ema_20 = TechnicalIndicatorEngine.ema(close, 20)
    ema_50 = TechnicalIndicatorEngine.ema(close, 50)
    feats["ema_9_20_ratio"] = _safe_divide(ema_9 - ema_20, close)
    feats["ema_20_50_ratio"] = _safe_divide(ema_20 - ema_50, close)
    feats["close_ema_20_ratio"] = _safe_divide(close - ema_20, close)
    feats["close_ema_50_ratio"] = _safe_divide(close - ema_50, close)
    feats["ema_20_slope_5"] = _safe_divide(ema_20 - ema_20.shift(5), close)

    # Momentum: RSI + lagged RSI + MACD histogram
    rsi_14 = TechnicalIndicatorEngine.rsi(close, 14)
    feats["rsi_14"] = rsi_14
    feats["rsi_14_lag1"] = rsi_14.shift(1)

    macd_line, _, macd_hist = TechnicalIndicatorEngine.macd(close, fast=12, slow=26, signal=9)
    feats["macd_line_pct"] = _safe_divide(macd_line, close)
    feats["macd_hist_pct"] = _safe_divide(macd_hist, close)
    feats["macd_hist_delta"] = feats["macd_hist_pct"] - feats["macd_hist_pct"].shift(1)

    # Volatility: ATR % and relative ATR ratio
    atr_14 = TechnicalIndicatorEngine.atr(df, 14)
    feats["atr_14_pct"] = _safe_divide(atr_14, close)
    atr_ma_50 = atr_14.rolling(window=50, min_periods=14).mean()
    feats["atr_ratio_50"] = _safe_divide(atr_14, atr_ma_50, fill_when_zero=1.0)

    # Directional strength: ADX / +DI / -DI
    adx_14, plus_di_14, minus_di_14 = TechnicalIndicatorEngine.adx(df, 14)
    feats["adx_14"] = adx_14
    feats["plus_di_14"] = plus_di_14
    feats["minus_di_14"] = minus_di_14
    feats["di_spread_14"] = plus_di_14 - minus_di_14

    # Bollinger Band width and normalized position
    bb_upper, _, bb_lower, bb_width = TechnicalIndicatorEngine.bollinger_bands(
        close, period=20, std_mult=2.0
    )
    feats["bb_width_20"] = bb_width
    feats["bb_pos_20"] = _safe_divide(close - bb_lower, bb_upper - bb_lower, fill_when_zero=0.5)

    # Rolling realized volatility (strictly backward-looking)
    log_r1 = feats["log_ret_1"]
    vol_10 = log_r1.rolling(window=10, min_periods=10).std(ddof=0)
    vol_24 = log_r1.rolling(window=24, min_periods=24).std(ddof=0)
    feats["vol_std_10"] = vol_10
    feats["vol_std_24"] = vol_24
    feats["vol_std_ratio"] = _safe_divide(vol_10, vol_24, fill_when_zero=1.0)

    # Candle range and wick geometry ratios
    candle_range = (high - low).clip(lower=0.0)
    body_high = pd.concat([open_, close], axis=1).max(axis=1)
    body_low = pd.concat([open_, close], axis=1).min(axis=1)
    feats["candle_range_pct"] = _safe_divide(candle_range, close)
    feats["candle_body_ratio"] = _safe_divide(close - open_, candle_range, fill_when_zero=0.0)
    feats["upper_wick_ratio"] = _safe_divide(high - body_high, candle_range, fill_when_zero=0.0)
    feats["lower_wick_ratio"] = _safe_divide(body_low - low, candle_range, fill_when_zero=0.0)
    feats["range_to_atr"] = _safe_divide(candle_range, atr_14, fill_when_zero=0.0)

    # Scale-invariant causal spread ratio relative to trailing 48-bar median spread
    spread_med_48 = spread.rolling(window=48, min_periods=1).median()
    spread_ratio = _safe_divide(spread, spread_med_48, fill_when_zero=1.0)
    feats["spread_ratio_48"] = spread_ratio.where(spread_med_48.notna(), 1.0)

    # Cyclical UTC hour and day-of-week encodings (known deterministically at bar close)
    hour_frac = close_ts.dt.hour.astype("float64") + (
        close_ts.dt.minute.astype("float64") / 60.0
    )
    dow = close_ts.dt.day_of_week.astype("float64")
    feats["hour_sin"] = np.sin(2.0 * np.pi * hour_frac / 24.0)
    feats["hour_cos"] = np.cos(2.0 * np.pi * hour_frac / 24.0)
    feats["dow_sin"] = np.sin(2.0 * np.pi * dow / 7.0)
    feats["dow_cos"] = np.cos(2.0 * np.pi * dow / 7.0)

    feature_columns = list(feats.keys())
    features_df = pd.DataFrame(feats, index=df.index, dtype="float64")
    features_df = features_df.replace([np.inf, -np.inf], np.nan)
    features_df.attrs["causal"] = True
    features_df.attrs["feature_columns"] = feature_columns
    return features_df[feature_columns], feature_columns


# --- 2. Conservative Triple-Barrier Label Generation ---


def generate_labels_with_end_times(
    df: pd.DataFrame,
    horizon_bars: int = 24,
    tp_atr_mult: float = 2.0,
    sl_atr_mult: float = 1.0,
    *,
    side: Literal["LONG", "SHORT"] = "LONG",
) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Generate triple-barrier TP-before-SL binary labels plus purging end timestamps.

    Explicit conservative rule: if both TP and SL are touched inside the same
    future candle, the label is ``0`` (SL assumed hit first). Trailing
    ``horizon_bars`` rows where the full horizon outcome is unknown are dropped.

    Returns ``(labels, label_end_time_utc, actual_touch_time_utc)`` aligned to
    the surviving original indices from ``df``. ``label_end_time_utc`` records the
    conservative horizon end timestamp (``close_time_utc[t + horizon_bars]``)
    used for strict chronological purging.
    """
    _validate_ohlc_df(df)
    if isinstance(horizon_bars, bool) or not isinstance(horizon_bars, int) or horizon_bars < 1:
        raise ValueError(f"horizon_bars must be an integer >= 1, got {horizon_bars!r}")
    if tp_atr_mult <= 0.0 or not math.isfinite(tp_atr_mult):
        raise ValueError(f"tp_atr_mult must be finite and > 0, got {tp_atr_mult!r}")
    if sl_atr_mult <= 0.0 or not math.isfinite(sl_atr_mult):
        raise ValueError(f"sl_atr_mult must be finite and > 0, got {sl_atr_mult!r}")
    norm_side = side.upper()
    if norm_side not in ("LONG", "SHORT"):
        raise ValueError(f"side must be 'LONG' or 'SHORT', got {side!r}")

    _, close_ts = _extract_bar_times(df)
    n = len(df)
    if n <= horizon_bars:
        raise ValueError(
            f"Need more than horizon_bars ({horizon_bars}) rows to generate labels; got {n}"
        )

    highs = pd.to_numeric(df["high"], errors="coerce").to_numpy(dtype=np.float64, copy=False)
    lows = pd.to_numeric(df["low"], errors="coerce").to_numpy(dtype=np.float64, copy=False)
    closes = pd.to_numeric(df["close"], errors="coerce").to_numpy(dtype=np.float64, copy=False)
    atr_vals = TechnicalIndicatorEngine.atr(df, 14).to_numpy(dtype=np.float64, copy=False)
    close_ts_arr = close_ts.to_numpy()

    last_valid = n - horizon_bars
    indices: list[Any] = []
    label_vals: list[int] = []
    horizon_end_vals: list[Any] = []
    touch_time_vals: list[Any] = []

    for t in range(last_valid):
        entry = closes[t]
        atr_t = atr_vals[t]
        if not (np.isfinite(entry) and np.isfinite(atr_t) and atr_t > 0.0):
            continue

        if norm_side == "LONG":
            tp_level = entry + tp_atr_mult * atr_t
            sl_level = entry - sl_atr_mult * atr_t
        else:
            tp_level = entry - tp_atr_mult * atr_t
            sl_level = entry + sl_atr_mult * atr_t

        label = 0
        touch_idx = t + horizon_bars
        for j in range(t + 1, t + horizon_bars + 1):
            hi_j = highs[j]
            lo_j = lows[j]
            if not (np.isfinite(hi_j) and np.isfinite(lo_j)):
                continue
            if norm_side == "LONG":
                hit_sl = lo_j <= sl_level
                hit_tp = hi_j >= tp_level
            else:
                hit_sl = hi_j >= sl_level
                hit_tp = lo_j <= tp_level

            # Conservative tie-breaker: SL always checked first on same candle.
            if hit_sl:
                label = 0
                touch_idx = j
                break
            if hit_tp:
                label = 1
                touch_idx = j
                break

        indices.append(df.index[t])
        label_vals.append(label)
        horizon_end_vals.append(close_ts_arr[t + horizon_bars])
        touch_time_vals.append(close_ts_arr[touch_idx])

    labels = pd.Series(label_vals, index=indices, name="target", dtype="int64")
    end_times = pd.Series(
        pd.to_datetime(horizon_end_vals, utc=True),
        index=indices,
        name="label_end_time_utc",
    )
    touch_times = pd.Series(
        pd.to_datetime(touch_time_vals, utc=True),
        index=indices,
        name="label_touch_time_utc",
    )

    labels.attrs["label_end_time_utc"] = end_times
    labels.attrs["label_touch_time_utc"] = touch_times
    labels.attrs["horizon_bars"] = horizon_bars
    labels.attrs["tp_atr_mult"] = float(tp_atr_mult)
    labels.attrs["sl_atr_mult"] = float(sl_atr_mult)
    labels.attrs["side"] = norm_side
    labels.attrs["conservative_rule"] = CONSERVATIVE_LABEL_RULE
    return labels, end_times, touch_times


def generate_labels(
    df: pd.DataFrame,
    horizon_bars: int = 24,
    tp_atr_mult: float = 2.0,
    sl_atr_mult: float = 1.0,
    *,
    side: Literal["LONG", "SHORT"] = "LONG",
) -> pd.Series:
    """Generate conservative triple-barrier binary labels (``1`` = TP before SL, ``0`` otherwise).

    Records ``label_end_time_utc`` (and ``label_touch_time_utc``) on ``series.attrs``
    for strict chronological purging and drops the trailing ``horizon_bars`` rows.
    """
    labels, _, _ = generate_labels_with_end_times(
        df,
        horizon_bars=horizon_bars,
        tp_atr_mult=tp_atr_mult,
        sl_atr_mult=sl_atr_mult,
        side=side,
    )
    return labels


# --- 3. Dataset Versioning & Schema ---


def compute_dataset_version(
    X: pd.DataFrame,
    y: pd.Series,
    feature_columns: Sequence[str],
    timestamps: pd.Series,
    *,
    data_source: DataSourceType | str = DataSourceType.SYNTHETIC_SEED_DATA,
    symbol: str = "UNKNOWN",
    timeframe: Timeframe | str = Timeframe.H1,
    horizon_bars: int = 24,
    tp_atr_mult: float = 2.0,
    sl_atr_mult: float = 1.0,
) -> DatasetVersion:
    """Compute a deterministic SHA-256 dataset fingerprint and schema record."""
    if len(X) != len(y) or len(X) != len(timestamps):
        raise ValueError("X, y, and timestamps must have equal lengths for dataset versioning")
    if X.empty:
        raise ValueError("Cannot version an empty dataset")

    ts_utc = _to_utc_series(timestamps, name="timestamp_utc")
    cols = list(feature_columns)
    feature_schema = {col: str(X[col].dtype) for col in cols}
    start_iso = _parse_utc_datetime(ts_utc.iloc[0]).isoformat()
    end_iso = _parse_utc_datetime(ts_utc.iloc[-1]).isoformat()
    src_str = _normalize_data_source(data_source).value
    tf_str = _normalize_timeframe(timeframe).value
    sym_str = symbol.strip().upper()
    pos_rate = float(y.mean()) if len(y) > 0 else 0.0

    header = {
        "symbol": sym_str,
        "timeframe": tf_str,
        "data_source": src_str,
        "feature_columns": cols,
        "feature_schema": feature_schema,
        "row_count": int(len(X)),
        "start_utc": start_iso,
        "end_utc": end_iso,
        "horizon_bars": int(horizon_bars),
        "tp_atr_mult": float(tp_atr_mult),
        "sl_atr_mult": float(sl_atr_mult),
        "conservative_rule": CONSERVATIVE_LABEL_RULE,
    }

    hasher = hashlib.sha256()
    hasher.update(json.dumps(header, sort_keys=True).encode("utf-8"))
    ts_us = ts_utc.dt.as_unit("us").astype("int64").to_numpy(dtype=np.int64, copy=False)
    hasher.update(np.ascontiguousarray(ts_us).tobytes())
    x_arr = np.ascontiguousarray(X[cols].to_numpy(dtype=np.float64, copy=True))
    hasher.update(x_arr.tobytes())
    y_arr = np.ascontiguousarray(y.to_numpy(dtype=np.int64, copy=False))
    hasher.update(y_arr.tobytes())

    digest = hasher.hexdigest()
    return DatasetVersion(
        dataset_hash=digest,
        dataset_version=f"ds_{sym_str.lower()}_{tf_str.lower()}_{digest[:12]}",
        feature_schema=feature_schema,
        data_source=src_str,
        symbol=sym_str,
        timeframe=tf_str,
        date_range={"start_utc": start_iso, "end_utc": end_iso},
        row_count=int(len(X)),
        positive_rate=round(pos_rate, 6),
        horizon_bars=int(horizon_bars),
        tp_atr_mult=float(tp_atr_mult),
        sl_atr_mult=float(sl_atr_mult),
    )


# --- 4. Strict Chronological Split, Purging, & Leakage Assertions ---


def assert_no_leakage(
    train_times: pd.Series | pd.Index | Sequence[Any],
    eval_times: pd.Series | pd.Index | Sequence[Any],
    train_label_end_times: pd.Series | pd.Index | Sequence[Any] | None = None,
    *,
    val_times: pd.Series | pd.Index | Sequence[Any] | None = None,
    val_label_end_times: pd.Series | pd.Index | Sequence[Any] | None = None,
    test_times: pd.Series | pd.Index | Sequence[Any] | None = None,
    min_gap: timedelta | None = None,
) -> bool:
    """Assert strict zero-overlap chronological separation between train and evaluation sets.

    Raises ``DataLeakageError`` if any timestamp overlaps, ordering is reversed,
    or any training label's forward horizon end timestamp reaches or crosses the
    earliest evaluation timestamp.
    """
    tr = _to_utc_series(train_times, "train_times")
    ev = _to_utc_series(eval_times, "eval_times")

    if tr.empty or ev.empty:
        raise DataLeakageError("train_times and eval_times must both be non-empty")

    tr_max = tr.max()
    ev_min = ev.min()

    overlap = set(tr.tolist()) & set(ev.tolist())
    if overlap:
        raise DataLeakageError(
            f"Timestamp overlap detected between train and eval ({len(overlap)} shared timestamps)"
        )
    if tr_max >= ev_min:
        raise DataLeakageError(
            f"Chronological ordering violated: max train time {tr_max.isoformat()} >= "
            f"min eval time {ev_min.isoformat()}"
        )
    if min_gap is not None and (ev_min - tr_max) < min_gap:
        raise DataLeakageError(
            f"Embargo gap too small: actual gap {ev_min - tr_max} < required {min_gap}"
        )

    if train_label_end_times is not None:
        tr_end = _to_utc_series(train_label_end_times, "train_label_end_times")
        if len(tr_end) != len(tr):
            raise DataLeakageError(
                f"train_label_end_times length ({len(tr_end)}) != train_times length ({len(tr)})"
            )
        tr_end_max = tr_end.max()
        if tr_end_max >= ev_min:
            raise DataLeakageError(
                f"Label horizon leakage detected: max train label_end_time_utc "
                f"{tr_end_max.isoformat()} >= min eval time {ev_min.isoformat()}"
            )

    if val_times is not None and test_times is not None:
        assert_no_leakage(
            val_times,
            test_times,
            val_label_end_times,
            min_gap=min_gap,
        )
    return True


def chronological_split(
    X: pd.DataFrame,
    y: pd.Series,
    label_end_time_utc: pd.Series,
    *,
    eval_time_utc: pd.Series | None = None,
    train_ratio: float = 0.60,
    val_ratio: float = 0.20,
    embargo_bars: int | None = None,
    horizon_bars: int = 24,
) -> SplitBundle:
    """Split aligned ``(X, y)`` chronologically with index embargo and label-horizon purging."""
    if not (0.0 < train_ratio < 1.0) or not (0.0 < val_ratio < 1.0) or (train_ratio + val_ratio) >= 1.0:
        raise ValueError(
            f"Invalid split ratios train_ratio={train_ratio}, val_ratio={val_ratio}; "
            "each must be > 0 and their sum must be < 1"
        )
    if horizon_bars < 1:
        raise ValueError(f"horizon_bars must be >= 1, got {horizon_bars!r}")

    eff_embargo = int(horizon_bars if embargo_bars is None else embargo_bars)
    if eff_embargo < horizon_bars:
        raise ValueError(
            f"embargo_bars ({eff_embargo}) must be >= horizon_bars ({horizon_bars}) "
            "to prevent label-horizon leakage"
        )
    if not (len(X) == len(y) == len(label_end_time_utc)):
        raise ValueError("X, y, and label_end_time_utc must have equal lengths")

    n = len(X)
    if n < (eff_embargo * 2 + 30):
        raise ValueError(
            f"Insufficient aligned rows ({n}) for purged 3-way split with embargo={eff_embargo}"
        )

    if eval_time_utc is not None:
        if len(eval_time_utc) != n:
            raise ValueError("eval_time_utc length must match X")
        times = pd.to_datetime(eval_time_utc, utc=True).reset_index(drop=True)
    elif isinstance(X.index, pd.DatetimeIndex):
        idx = X.index.tz_localize(UTC) if X.index.tz is None else X.index.tz_convert(UTC)
        times = pd.Series(idx, name="eval_time_utc")
    else:
        raise ValueError("Provide eval_time_utc or use a DatetimeIndex on X")

    end_times = pd.to_datetime(label_end_time_utc, utc=True).reset_index(drop=True)
    if not times.is_monotonic_increasing:
        raise ValueError("eval_time_utc must be sorted ascending before chronological splitting")

    val_start_pos = int(n * train_ratio)
    test_start_pos = int(n * (train_ratio + val_ratio))
    val_start_ts = times.iloc[val_start_pos]
    test_start_ts = times.iloc[test_start_pos]

    raw_train_positions = np.arange(0, val_start_pos, dtype=np.int64)
    end_us = end_times.dt.as_unit("us").astype("int64").to_numpy(dtype=np.int64, copy=False)
    val_start_us = int(val_start_ts.as_unit("us").value)
    test_start_us = int(test_start_ts.as_unit("us").value)

    keep_train = (
        (raw_train_positions < (val_start_pos - eff_embargo))
        & (end_us[raw_train_positions] < val_start_us)
    )
    train_pos = raw_train_positions[keep_train]
    purged_train = int(len(raw_train_positions) - len(train_pos))

    raw_val_positions = np.arange(val_start_pos, test_start_pos, dtype=np.int64)
    keep_val = (
        (raw_val_positions < (test_start_pos - eff_embargo))
        & (end_us[raw_val_positions] < test_start_us)
    )
    val_pos = raw_val_positions[keep_val]
    purged_val = int(len(raw_val_positions) - len(val_pos))

    test_pos = np.arange(test_start_pos, n, dtype=np.int64)

    if len(train_pos) == 0 or len(val_pos) == 0 or len(test_pos) == 0:
        raise ValueError(
            f"Purging left an empty split (train={len(train_pos)}, val={len(val_pos)}, "
            f"test={len(test_pos)}). Provide more history or reduce horizon/embargo."
        )

    bundle = SplitBundle(
        X_train=X.iloc[train_pos],
        y_train=y.iloc[train_pos],
        X_val=X.iloc[val_pos],
        y_val=y.iloc[val_pos],
        X_test=X.iloc[test_pos],
        y_test=y.iloc[test_pos],
        train_times=times.iloc[train_pos].set_axis(X.index[train_pos]).rename("eval_time_utc"),
        val_times=times.iloc[val_pos].set_axis(X.index[val_pos]).rename("eval_time_utc"),
        test_times=times.iloc[test_pos].set_axis(X.index[test_pos]).rename("eval_time_utc"),
        train_label_end_times=end_times.iloc[train_pos].set_axis(X.index[train_pos]).rename("label_end_time_utc"),
        val_label_end_times=end_times.iloc[val_pos].set_axis(X.index[val_pos]).rename("label_end_time_utc"),
        test_label_end_times=end_times.iloc[test_pos].set_axis(X.index[test_pos]).rename("label_end_time_utc"),
        embargo_bars=eff_embargo,
        horizon_bars=int(horizon_bars),
        purged_train_rows=purged_train,
        purged_val_rows=purged_val,
    )

    assert_no_leakage(
        bundle.train_times,
        bundle.val_times,
        bundle.train_label_end_times,
        val_times=bundle.val_times,
        val_label_end_times=bundle.val_label_end_times,
        test_times=bundle.test_times,
    )
    return bundle


# --- 5. Baseline Model Builders, Calibration, Metrics, & Feature Importance ---


def build_baseline_model(
    model_type: str,
    *,
    random_state: int = DEFAULT_RANDOM_STATE,
    hyperparameters: dict[str, Any] | None = None,
) -> Any:
    """Construct one of the 3 safe CPU baseline classifiers with fixed ``random_state``."""
    norm_type = _normalize_model_type(model_type)
    overrides = dict(hyperparameters or {})
    allowed = _ALLOWED_HYPERPARAMS[norm_type]
    unknown = sorted(set(overrides.keys()) - allowed)
    if unknown:
        raise ValueError(
            f"Unsupported hyperparameters for {norm_type}: {unknown}. Allowed: {sorted(allowed)}"
        )

    if norm_type == "logistic_regression":
        supports_alpha = "alpha" in LogisticRegression.__init__.__code__.co_varnames
        params: dict[str, Any] = {
            "max_iter": 1000,
            "class_weight": "balanced",
            "random_state": random_state,
        }
        if supports_alpha:
            params["alpha"] = 1.0
        else:
            params["C"] = 1.0
        params.update(overrides)
        if supports_alpha and "C" in params and "alpha" not in overrides:
            c_val = float(params.pop("C"))
            if c_val <= 0.0:
                raise ValueError(f"LogisticRegression C must be > 0, got {c_val}")
            params["alpha"] = 1.0 / c_val
        elif supports_alpha and "C" in params:
            params.pop("C")
        return Pipeline(
            [
                ("scaler", StandardScaler()),
                ("clf", LogisticRegression(**params)),
            ]
        )

    if norm_type == "random_forest":
        params = {
            "n_estimators": 200,
            "max_depth": 6,
            "min_samples_leaf": 20,
            "max_features": "sqrt",
            "class_weight": "balanced_subsample",
            "random_state": random_state,
            "n_jobs": 1,
        }
        params.update(overrides)
        return RandomForestClassifier(**params)

    # xgboost — safe deterministic single-threaded CPU configuration
    params = {
        "n_estimators": 200,
        "max_depth": 4,
        "learning_rate": 0.05,
        "subsample": 0.8,
        "colsample_bytree": 0.8,
        "min_child_weight": 5,
        "reg_lambda": 1.0,
        "eval_metric": "logloss",
        "tree_method": "hist",
        "verbosity": 0,
        "random_state": random_state,
        "n_jobs": 1,
    }
    params.update(overrides)
    return XGBClassifier(**params)


def _calibrate_fitted_model(
    fitted_model: Any,
    X_cal: pd.DataFrame,
    y_cal: pd.Series,
    *,
    method: Literal["sigmoid", "isotonic"] = "sigmoid",
) -> tuple[Any, str, bool]:
    """Calibrate an already-fitted classifier on a held-out chronological validation slice."""
    y_arr = y_cal.to_numpy(dtype=np.int64, copy=False)
    classes, counts = np.unique(y_arr, return_counts=True)
    if len(classes) < 2:
        return fitted_model, "none_single_class_val", False

    chosen_method: Literal["sigmoid", "isotonic"] = method
    if method == "isotonic" and (len(y_arr) < 50 or int(counts.min()) < 10):
        chosen_method = "sigmoid"

    if _FrozenEstimator is not None:
        calibrator = CalibratedClassifierCV(
            estimator=_FrozenEstimator(fitted_model),
            method=chosen_method,
        )
    else:  # pragma: no cover - sklearn < 1.6 compatibility
        calibrator = CalibratedClassifierCV(
            estimator=fitted_model,
            cv="prefit",
            method=chosen_method,
        )
    calibrator.fit(X_cal, y_arr)
    return calibrator, chosen_method, True


def _predict_pos_proba(model: Any, X: pd.DataFrame) -> np.ndarray:
    proba = np.asarray(model.predict_proba(X), dtype=np.float64)
    if proba.ndim == 2 and proba.shape[1] >= 2:
        pos = proba[:, 1]
    else:
        pos = proba.ravel()
    return np.clip(pos, 0.0, 1.0)


def _compute_calibration_curve_bins(
    y_true: np.ndarray,
    y_prob: np.ndarray,
    *,
    n_bins: int = 10,
) -> tuple[list[dict[str, Any]], float | None]:
    if len(y_true) == 0:
        return [], None
    probs = np.clip(y_prob, 0.0, 1.0)
    edges = np.linspace(0.0, 1.0, n_bins + 1)
    bins: list[dict[str, Any]] = []
    ece = 0.0
    total = float(len(y_true))

    for i in range(n_bins):
        lo = edges[i]
        hi = edges[i + 1]
        if i == n_bins - 1:
            mask = (probs >= lo) & (probs <= hi)
        else:
            mask = (probs >= lo) & (probs < hi)
        cnt = int(mask.sum())
        if cnt == 0:
            continue
        mean_pred = float(probs[mask].mean())
        frac_pos = float(y_true[mask].mean())
        ece += (cnt / total) * abs(frac_pos - mean_pred)
        bins.append(
            {
                "bin_index": i,
                "bin_lower": round(float(lo), 4),
                "bin_upper": round(float(hi), 4),
                "mean_predicted_prob": round(mean_pred, 6),
                "fraction_positive": round(frac_pos, 6),
                "count": cnt,
            }
        )

    # Also verify sklearn calibration_curve executes cleanly when both classes present.
    if len(np.unique(y_true)) >= 2 and len(y_true) >= 2:
        _ = calibration_curve(y_true, probs, n_bins=min(n_bins, len(y_true)), strategy="uniform")

    return bins, _clean_metric(ece)


def _evaluate_predictions(
    y_true: pd.Series | np.ndarray,
    y_prob: np.ndarray,
    *,
    raw_prob: np.ndarray | None = None,
    threshold: float = 0.50,
    n_bins: int = 10,
) -> tuple[dict[str, float | None], list[dict[str, Any]]]:
    y_arr = np.asarray(y_true, dtype=np.int64)
    probs = np.clip(np.asarray(y_prob, dtype=np.float64), 0.0, 1.0)
    preds = (probs >= threshold).astype(np.int64)
    unique_classes = np.unique(y_arr)

    brier = _clean_metric(brier_score_loss(y_arr, probs))
    brier_raw = _clean_metric(brier_score_loss(y_arr, np.clip(raw_prob, 0.0, 1.0))) if raw_prob is not None else brier
    ll = _clean_metric(log_loss(y_arr, np.clip(probs, 1e-15, 1.0 - 1e-15), labels=[0, 1]))
    roc_auc = (
        _clean_metric(roc_auc_score(y_arr, probs)) if len(unique_classes) >= 2 else None
    )
    bins, ece = _compute_calibration_curve_bins(y_arr, probs, n_bins=n_bins)

    metrics: dict[str, float | None] = {
        "brier_score": brier,
        "brier_score_raw": brier_raw,
        "log_loss": ll,
        "roc_auc": roc_auc,
        "ece": ece,
        "accuracy": _clean_metric(accuracy_score(y_arr, preds)),
        "precision": _clean_metric(precision_score(y_arr, preds, zero_division=0)),
        "recall": _clean_metric(recall_score(y_arr, preds, zero_division=0)),
        "f1": _clean_metric(f1_score(y_arr, preds, zero_division=0)),
        "positive_rate_actual": _clean_metric(float(y_arr.mean())),
        "positive_rate_pred_mean": _clean_metric(float(probs.mean())),
        "sample_count": float(len(y_arr)),
    }
    return metrics, bins


def _unwrap_estimator(model: Any) -> Any:
    est = model
    if isinstance(est, CalibratedClassifierCV):
        if getattr(est, "calibrated_classifiers_", None):
            est = est.calibrated_classifiers_[0].estimator
        elif getattr(est, "estimator", None) is not None:
            est = est.estimator
    if _FrozenEstimator is not None and isinstance(est, _FrozenEstimator):
        est = est.estimator
    elif hasattr(est, "estimator") and est.__class__.__name__ == "FrozenEstimator":
        est = est.estimator
    if isinstance(est, Pipeline):
        est = est.named_steps.get("clf", est.steps[-1][1])
    return est


def extract_feature_importances(
    model: Any,
    feature_columns: Sequence[str],
) -> dict[str, float]:
    """Extract normalized non-negative feature importances sorted descending."""
    est = _unwrap_estimator(model)
    cols = list(feature_columns)

    if hasattr(est, "feature_importances_"):
        raw = np.asarray(est.feature_importances_, dtype=np.float64).ravel()
        raw = np.where(np.isfinite(raw), np.abs(raw), 0.0)
    elif hasattr(est, "coef_"):
        coef = np.asarray(est.coef_, dtype=np.float64)
        raw = np.abs(coef[0] if coef.ndim > 1 else coef).ravel()
        raw = np.where(np.isfinite(raw), raw, 0.0)
    else:
        return {col: 0.0 for col in cols}

    if len(raw) != len(cols):
        raise ValueError(
            f"Feature importance length ({len(raw)}) != feature_columns length ({len(cols)})"
        )

    total = float(raw.sum())
    norm = raw / total if total > 0.0 else raw
    pairs = sorted(
        ((col, round(float(val), 6)) for col, val in zip(cols, norm)),
        key=lambda item: item[1],
        reverse=True,
    )
    return dict(pairs)


def _extract_feature_coefficients(
    model: Any,
    feature_columns: Sequence[str],
) -> dict[str, float]:
    est = _unwrap_estimator(model)
    if not hasattr(est, "coef_"):
        return {}
    coef = np.asarray(est.coef_, dtype=np.float64)
    raw = (coef[0] if coef.ndim > 1 else coef).ravel()
    pairs = sorted(
        (
            (col, round(float(val) if math.isfinite(val) else 0.0, 6))
            for col, val in zip(feature_columns, raw)
        ),
        key=lambda item: abs(item[1]),
        reverse=True,
    )
    return dict(pairs)


# --- 6. Population Stability Index (PSI) & Reference Feature Stats ---


def _build_reference_feature_stats(
    X_ref: pd.DataFrame,
    feature_columns: Sequence[str],
    *,
    n_bins: int = _PSI_BINS,
) -> dict[str, dict[str, Any]]:
    stats_map: dict[str, dict[str, Any]] = {}
    grid = np.linspace(0.0, 100.0, n_bins + 1)
    pct_grid = np.linspace(0.0, 100.0, 101)

    for col in feature_columns:
        vals = pd.to_numeric(X_ref[col], errors="coerce").to_numpy(dtype=np.float64)
        vals = vals[np.isfinite(vals)]
        if len(vals) == 0:
            stats_map[col] = {
                "is_constant": True,
                "constant_value": 0.0,
                "bin_edges": [],
                "expected_props": [],
                "percentiles_101": [0.0] * 101,
                "mean": 0.0,
                "std": 0.0,
                "min": 0.0,
                "max": 0.0,
                "sample_count": 0,
            }
            continue

        vmin = float(vals.min())
        vmax = float(vals.max())
        mean_v = float(vals.mean())
        std_v = float(vals.std(ddof=0))
        pct_101 = [round(float(x), 8) for x in np.percentile(vals, pct_grid)]

        if math.isclose(vmin, vmax, rel_tol=1e-9, abs_tol=1e-12):
            stats_map[col] = {
                "is_constant": True,
                "constant_value": vmin,
                "bin_edges": [],
                "expected_props": [],
                "percentiles_101": pct_101,
                "mean": mean_v,
                "std": 0.0,
                "min": vmin,
                "max": vmax,
                "sample_count": int(len(vals)),
            }
            continue

        raw_edges = np.unique(np.percentile(vals, grid))
        if len(raw_edges) < 2:
            stats_map[col] = {
                "is_constant": True,
                "constant_value": mean_v,
                "bin_edges": [],
                "expected_props": [],
                "percentiles_101": pct_101,
                "mean": mean_v,
                "std": std_v,
                "min": vmin,
                "max": vmax,
                "sample_count": int(len(vals)),
            }
            continue

        # Interior cut points only; outer bounds are treated as (-inf, +inf) at PSI evaluation.
        interior_edges = [float(e) for e in raw_edges[1:-1]]
        bounded = np.array([-np.inf, *interior_edges, np.inf], dtype=np.float64)
        counts, _ = np.histogram(vals, bins=bounded)
        props = counts.astype(np.float64) / float(counts.sum())

        stats_map[col] = {
            "is_constant": False,
            "constant_value": None,
            "bin_edges": interior_edges,
            "expected_props": [float(p) for p in props],
            "percentiles_101": pct_101,
            "mean": mean_v,
            "std": std_v,
            "min": vmin,
            "max": vmax,
            "sample_count": int(len(vals)),
        }

    return stats_map


def compute_psi(
    expected_edges: Sequence[float],
    expected_props: Sequence[float],
    actual_values: np.ndarray | Sequence[float],
    *,
    is_constant: bool = False,
    constant_value: float | None = None,
    eps: float = _PSI_EPS,
) -> float:
    """Compute Population Stability Index (PSI) between reference bins and actual values.

    Interpretation:
    - ``< 0.10``: stable
    - ``0.10 .. 0.25``: moderate shift
    - ``>= 0.25``: significant drift
    """
    actual = np.asarray(actual_values, dtype=np.float64)
    actual = actual[np.isfinite(actual)]
    if len(actual) == 0:
        return 0.0

    if is_constant:
        ref_val = 0.0 if constant_value is None else float(constant_value)
        same_frac = float(np.mean(np.isclose(actual, ref_val, rtol=1e-6, atol=1e-9)))
        if same_frac >= 1.0 - 1e-9:
            return 0.0
        exp_p = np.array([1.0 - eps, eps], dtype=np.float64)
        act_p = np.array([max(same_frac, eps), max(1.0 - same_frac, eps)], dtype=np.float64)
        exp_p /= exp_p.sum()
        act_p /= act_p.sum()
        return max(0.0, float(np.sum((act_p - exp_p) * np.log(act_p / exp_p))))

    if not expected_props:
        return 0.0

    bounded = np.array([-np.inf, *[float(e) for e in expected_edges], np.inf], dtype=np.float64)
    counts, _ = np.histogram(actual, bins=bounded)
    act_p = counts.astype(np.float64) / float(counts.sum())
    exp_p = np.asarray(expected_props, dtype=np.float64)
    if len(exp_p) != len(act_p):
        raise ValueError("expected_props length must equal len(expected_edges) + 1")

    exp_s = np.clip(exp_p, eps, None)
    act_s = np.clip(act_p, eps, None)
    exp_s /= exp_s.sum()
    act_s /= act_s.sum()
    psi = float(np.sum((act_s - exp_s) * np.log(act_s / exp_s)))
    return max(0.0, psi) if math.isfinite(psi) else 0.0


# --- Alignment Helper ---


def _prepare_aligned_dataset(
    df: pd.DataFrame,
    *,
    horizon_bars: int = 24,
    tp_atr_mult: float = 2.0,
    sl_atr_mult: float = 1.0,
    side: Literal["LONG", "SHORT"] = "LONG",
) -> tuple[pd.DataFrame, pd.Series, pd.Series, pd.Series, list[str]]:
    """Build causal features and conservative labels, dropping warmup & trailing unknown rows."""
    _, close_ts = _extract_bar_times(df)
    features_df, feature_columns = build_features(df)
    labels, end_times, _ = generate_labels_with_end_times(
        df,
        horizon_bars=horizon_bars,
        tp_atr_mult=tp_atr_mult,
        sl_atr_mult=sl_atr_mult,
        side=side,
    )

    common_idx = features_df.index.intersection(labels.index)
    X_aligned = features_df.loc[common_idx, feature_columns]
    valid_mask = X_aligned.notna().all(axis=1) & np.isfinite(X_aligned).all(axis=1)
    valid_idx = X_aligned.index[valid_mask]

    if len(valid_idx) == 0:
        raise ValueError("No valid rows remained after dropping feature warmup NaNs and label tail")

    eval_times = close_ts.loc[valid_idx]
    return (
        X_aligned.loc[valid_idx],
        labels.loc[valid_idx],
        end_times.loc[valid_idx],
        eval_times,
        feature_columns,
    )


# --- 7. Main MLEngine (Agent B08 NEURON) ---


class MLEngine:
    """Leak-free baseline ML research, calibration, registry, inference, and drift engine."""

    AGENT_ID: str = AGENT_ID

    def __init__(
        self,
        models_dir: Path | str | None = None,
        *,
        default_random_state: int = DEFAULT_RANDOM_STATE,
    ) -> None:
        settings = get_settings()
        self.models_dir = (
            Path(models_dir).resolve() if models_dir is not None else settings.resolved_models_dir
        )
        self.models_dir.mkdir(parents=True, exist_ok=True)
        self.default_random_state = int(default_random_state)

    # Convenience proxies to module-level pure functions
    @staticmethod
    def build_features(df: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
        return build_features(df)

    @staticmethod
    def generate_labels(
        df: pd.DataFrame,
        horizon_bars: int = 24,
        tp_atr_mult: float = 2.0,
        sl_atr_mult: float = 1.0,
        *,
        side: Literal["LONG", "SHORT"] = "LONG",
    ) -> pd.Series:
        return generate_labels(
            df,
            horizon_bars=horizon_bars,
            tp_atr_mult=tp_atr_mult,
            sl_atr_mult=sl_atr_mult,
            side=side,
        )

    @staticmethod
    def chronological_split(
        X: pd.DataFrame,
        y: pd.Series,
        label_end_time_utc: pd.Series,
        *,
        eval_time_utc: pd.Series | None = None,
        train_ratio: float = 0.60,
        val_ratio: float = 0.20,
        embargo_bars: int | None = None,
        horizon_bars: int = 24,
    ) -> SplitBundle:
        return chronological_split(
            X,
            y,
            label_end_time_utc,
            eval_time_utc=eval_time_utc,
            train_ratio=train_ratio,
            val_ratio=val_ratio,
            embargo_bars=embargo_bars,
            horizon_bars=horizon_bars,
        )

    @staticmethod
    def assert_no_leakage(
        train_times: pd.Series | pd.Index | Sequence[Any],
        eval_times: pd.Series | pd.Index | Sequence[Any],
        train_label_end_times: pd.Series | pd.Index | Sequence[Any] | None = None,
        *,
        val_times: pd.Series | pd.Index | Sequence[Any] | None = None,
        val_label_end_times: pd.Series | pd.Index | Sequence[Any] | None = None,
        test_times: pd.Series | pd.Index | Sequence[Any] | None = None,
        min_gap: timedelta | None = None,
    ) -> bool:
        return assert_no_leakage(
            train_times,
            eval_times,
            train_label_end_times,
            val_times=val_times,
            val_label_end_times=val_label_end_times,
            test_times=test_times,
            min_gap=min_gap,
        )

    def _model_dir(self, model_id: str) -> Path:
        safe_id = _validate_model_id(model_id)
        candidate = (self.models_dir / safe_id).resolve()
        if candidate.parent != self.models_dir:
            raise ModelIntegrityError(f"Model path escapes models_dir: {model_id!r}")
        return candidate

    def _next_version(self, model_name: str, db_session: Session | None = None) -> str:
        max_patch = -1
        for meta in self.list_models():
            if meta.get("model_name") == model_name:
                parts = str(meta.get("version", "1.0.0")).split(".")
                if len(parts) == 3 and parts[2].isdigit():
                    max_patch = max(max_patch, int(parts[2]))
        if db_session is not None:
            existing_versions = db_session.execute(
                select(ModelVersionModel.version).where(ModelVersionModel.model_name == model_name)
            ).scalars().all()
            for ver in existing_versions:
                parts = str(ver).split(".")
                if len(parts) == 3 and parts[2].isdigit():
                    max_patch = max(max_patch, int(parts[2]))
        return f"1.0.{max_patch + 1}"

    def _load_metadata(self, model_id: str) -> dict[str, Any]:
        mdir = self._model_dir(model_id)
        meta_path = mdir / "metadata.json"
        if not meta_path.exists():
            raise ModelNotFoundError(f"Model metadata not found for {model_id!r}")
        with meta_path.open("r", encoding="utf-8") as fh:
            return json.load(fh)

    def _load_verified_artifact(self, model_id: str) -> tuple[Any, dict[str, Any]]:
        mdir = self._model_dir(model_id)
        meta = self._load_metadata(model_id)
        artifact_path = (mdir / "model.joblib").resolve()
        checksum_path = (mdir / "checksum.sha256").resolve()
        if artifact_path.parent != mdir or not artifact_path.exists():
            raise ModelNotFoundError(f"Model artifact missing for {model_id!r}")
        if not checksum_path.exists():
            raise ModelIntegrityError(f"Checksum file missing for {model_id!r}")

        expected_sha = checksum_path.read_text(encoding="utf-8").strip().split()[0]
        meta_sha = str(meta.get("artifact_sha256", "")).strip()
        actual_sha = _sha256_file(artifact_path)
        if actual_sha != expected_sha or (meta_sha and actual_sha != meta_sha):
            raise ModelIntegrityError(
                f"SHA-256 verification failed for {model_id!r}: "
                f"actual={actual_sha[:12]} expected={expected_sha[:12]}"
            )
        model = joblib.load(artifact_path)
        return model, meta

    def walk_forward_validate(
        self,
        df: pd.DataFrame,
        *,
        model_type: str = "logistic_regression",
        horizon_bars: int = 24,
        tp_atr_mult: float = 2.0,
        sl_atr_mult: float = 1.0,
        side: Literal["LONG", "SHORT"] = "LONG",
        n_splits: int = 5,
        embargo_bars: int | None = None,
        hyperparameters: dict[str, Any] | None = None,
        calibration_method: Literal["sigmoid", "isotonic"] = "sigmoid",
        random_state: int | None = None,
    ) -> dict[str, Any]:
        """Run expanding-window purged walk-forward cross-validation (no shuffling)."""
        if isinstance(n_splits, bool) or not isinstance(n_splits, int) or n_splits < 2:
            raise ValueError(f"n_splits must be an integer >= 2, got {n_splits!r}")
        norm_type = _normalize_model_type(model_type)
        seed = self.default_random_state if random_state is None else int(random_state)
        eff_embargo = int(horizon_bars if embargo_bars is None else embargo_bars)
        if eff_embargo < horizon_bars:
            raise ValueError(
                f"embargo_bars ({eff_embargo}) must be >= horizon_bars ({horizon_bars})"
            )

        X, y, end_times, eval_times, _ = _prepare_aligned_dataset(
            df,
            horizon_bars=horizon_bars,
            tp_atr_mult=tp_atr_mult,
            sl_atr_mult=sl_atr_mult,
            side=side,
        )
        n = len(X)
        fold_size = n // (n_splits + 1)
        if fold_size < max(20, eff_embargo + 5):
            raise ValueError(
                f"Insufficient rows ({n}) for {n_splits} walk-forward folds with embargo={eff_embargo}"
            )

        folds: list[dict[str, Any]] = []
        end_us = end_times.dt.as_unit("us").astype("int64").to_numpy(dtype=np.int64, copy=False)

        for fold_idx in range(n_splits):
            train_end_pos = fold_size * (fold_idx + 1)
            val_start_pos = train_end_pos
            val_end_pos = n if fold_idx == n_splits - 1 else fold_size * (fold_idx + 2)
            val_start_ts = eval_times.iloc[val_start_pos]
            val_start_us = int(val_start_ts.as_unit("us").value)

            raw_tr = np.arange(0, train_end_pos, dtype=np.int64)
            keep_tr = (raw_tr < (val_start_pos - eff_embargo)) & (
                end_us[raw_tr] < val_start_us
            )
            tr_pos = raw_tr[keep_tr]
            val_pos = np.arange(val_start_pos, val_end_pos, dtype=np.int64)

            if len(tr_pos) < 30 or len(val_pos) < 5:
                continue

            assert_no_leakage(
                eval_times.iloc[tr_pos],
                eval_times.iloc[val_pos],
                end_times.iloc[tr_pos],
            )

            # Inner purged fit/cal split so fold validation set stays strictly out-of-sample.
            y_tr_all = y.iloc[tr_pos]
            if len(np.unique(y_tr_all.to_numpy())) < 2:
                continue

            cal_start_local = int(len(tr_pos) * 0.80)
            cal_pos = tr_pos[cal_start_local:]
            cal_start_ts = eval_times.iloc[cal_pos[0]]
            cal_start_us = int(cal_start_ts.as_unit("us").value)
            raw_fit = tr_pos[:cal_start_local]
            keep_fit = (raw_fit < (cal_pos[0] - eff_embargo)) & (
                end_us[raw_fit] < cal_start_us
            )
            fit_pos = raw_fit[keep_fit]

            if len(fit_pos) >= 25 and len(cal_pos) >= 15 and len(np.unique(y.iloc[fit_pos].to_numpy())) >= 2:
                assert_no_leakage(
                    eval_times.iloc[fit_pos],
                    eval_times.iloc[cal_pos],
                    end_times.iloc[fit_pos],
                )
                base_model = build_baseline_model(
                    norm_type, random_state=seed, hyperparameters=hyperparameters
                )
                base_model.fit(X.iloc[fit_pos], y.iloc[fit_pos].to_numpy(dtype=np.int64))
                fold_model, cal_used, cal_applied = _calibrate_fitted_model(
                    base_model,
                    X.iloc[cal_pos],
                    y.iloc[cal_pos],
                    method=calibration_method,
                )
            else:
                base_model = build_baseline_model(
                    norm_type, random_state=seed, hyperparameters=hyperparameters
                )
                base_model.fit(X.iloc[tr_pos], y_tr_all.to_numpy(dtype=np.int64))
                fold_model, cal_used, cal_applied = base_model, "none_fold_too_small", False

            val_probs = _predict_pos_proba(fold_model, X.iloc[val_pos])
            raw_probs = _predict_pos_proba(base_model, X.iloc[val_pos])
            fold_metrics, _ = _evaluate_predictions(
                y.iloc[val_pos], val_probs, raw_prob=raw_probs
            )
            folds.append(
                {
                    "fold": fold_idx + 1,
                    "train_size": int(len(tr_pos)),
                    "val_size": int(len(val_pos)),
                    "purged_rows": int(len(raw_tr) - len(tr_pos)),
                    "train_start_utc": _parse_utc_datetime(eval_times.iloc[tr_pos[0]]).isoformat(),
                    "train_end_utc": _parse_utc_datetime(eval_times.iloc[tr_pos[-1]]).isoformat(),
                    "val_start_utc": _parse_utc_datetime(eval_times.iloc[val_pos[0]]).isoformat(),
                    "val_end_utc": _parse_utc_datetime(eval_times.iloc[val_pos[-1]]).isoformat(),
                    "calibration_method": cal_used,
                    "calibration_applied": cal_applied,
                    **fold_metrics,
                }
            )

        if not folds:
            raise ValueError("Walk-forward validation produced 0 valid folds")

        summary: dict[str, float | None] = {}
        for key in ("brier_score", "log_loss", "roc_auc", "ece", "accuracy", "precision", "recall", "f1"):
            vals = [float(f[key]) for f in folds if f.get(key) is not None and math.isfinite(float(f[key]))]
            summary[f"{key}_mean"] = _clean_metric(float(np.mean(vals))) if vals else None
            summary[f"{key}_std"] = _clean_metric(float(np.std(vals, ddof=0))) if vals else None

        return {
            "model_type": norm_type,
            "n_splits_requested": n_splits,
            "n_splits_completed": len(folds),
            "embargo_bars": eff_embargo,
            "horizon_bars": horizon_bars,
            "leakage_checked": True,
            "summary": summary,
            "folds": folds,
            "accuracy_profitability_note": ACCURACY_PROFITABILITY_NOTE,
        }

    def train_and_register(
        self,
        df: pd.DataFrame,
        *,
        model_name: str,
        model_type: str = "logistic_regression",
        symbol: str = "EURUSD",
        timeframe: Timeframe | str = Timeframe.H1,
        horizon_bars: int = 24,
        tp_atr_mult: float = 2.0,
        sl_atr_mult: float = 1.0,
        side: Literal["LONG", "SHORT"] = "LONG",
        train_ratio: float = 0.60,
        val_ratio: float = 0.20,
        embargo_bars: int | None = None,
        n_splits: int = 5,
        calibration_method: Literal["sigmoid", "isotonic"] = "sigmoid",
        hyperparameters: dict[str, Any] | None = None,
        random_state: int | None = None,
        data_source: DataSourceType | str | None = None,
        version: str | None = None,
        db_session: Session | None = None,
    ) -> ModelRegistryEntry:
        """Train, calibrate, evaluate, version, and register a baseline model as ``CHALLENGER``.

        NEVER auto-promotes to ``CHAMPION``. Call ``promote_model(model_id, approved_by)``
        explicitly after independent review.
        """
        norm_type = _normalize_model_type(model_type)
        sym = symbol.strip().upper()
        tf = _normalize_timeframe(timeframe)
        seed = self.default_random_state if random_state is None else int(random_state)
        src = _infer_data_source(df, data_source)
        clean_name = model_name.strip()
        if not clean_name:
            raise ValueError("model_name must be non-empty")

        X, y, end_times, eval_times, feature_columns = _prepare_aligned_dataset(
            df,
            horizon_bars=horizon_bars,
            tp_atr_mult=tp_atr_mult,
            sl_atr_mult=sl_atr_mult,
            side=side,
        )

        ds_version = compute_dataset_version(
            X,
            y,
            feature_columns,
            eval_times,
            data_source=src,
            symbol=sym,
            timeframe=tf,
            horizon_bars=horizon_bars,
            tp_atr_mult=tp_atr_mult,
            sl_atr_mult=sl_atr_mult,
        )

        split = chronological_split(
            X,
            y,
            end_times,
            eval_time_utc=eval_times,
            train_ratio=train_ratio,
            val_ratio=val_ratio,
            embargo_bars=embargo_bars,
            horizon_bars=horizon_bars,
        )

        if len(np.unique(split.y_train.to_numpy())) < 2:
            raise ValueError("Training split contains only one label class; cannot train classifier")

        # 1. Fit baseline classifier strictly on purged training split.
        base_model = build_baseline_model(
            norm_type, random_state=seed, hyperparameters=hyperparameters
        )
        base_model.fit(split.X_train, split.y_train.to_numpy(dtype=np.int64))

        # 2. Calibrate probabilities strictly on chronological validation split.
        calibrated_model, cal_method_used, cal_applied = _calibrate_fitted_model(
            base_model,
            split.X_val,
            split.y_val,
            method=calibration_method,
        )

        # 3. Evaluate on train, validation (calibration), and untouched test splits.
        train_probs = _predict_pos_proba(calibrated_model, split.X_train)
        train_raw = _predict_pos_proba(base_model, split.X_train)
        train_metrics, _ = _evaluate_predictions(split.y_train, train_probs, raw_prob=train_raw)

        val_probs = _predict_pos_proba(calibrated_model, split.X_val)
        val_raw = _predict_pos_proba(base_model, split.X_val)
        val_metrics, _ = _evaluate_predictions(split.y_val, val_probs, raw_prob=val_raw)

        test_probs = _predict_pos_proba(calibrated_model, split.X_test)
        test_raw = _predict_pos_proba(base_model, split.X_test)
        test_metrics, test_cal_curve = _evaluate_predictions(split.y_test, test_probs, raw_prob=test_raw)

        # 4. Walk-forward cross-validation metrics (no shuffling, purged folds).
        wf_metrics = self.walk_forward_validate(
            df,
            model_type=norm_type,
            horizon_bars=horizon_bars,
            tp_atr_mult=tp_atr_mult,
            sl_atr_mult=sl_atr_mult,
            side=side,
            n_splits=n_splits,
            embargo_bars=split.embargo_bars,
            hyperparameters=hyperparameters,
            calibration_method=calibration_method,
            random_state=seed,
        )

        # 5. Extract feature importances (+ signed LR coefficients when applicable).
        importances = extract_feature_importances(calibrated_model, feature_columns)
        coefficients = _extract_feature_coefficients(calibrated_model, feature_columns)

        # 6. Capture reference distribution stats strictly from training split for drift monitoring.
        ref_stats = _build_reference_feature_stats(split.X_train, feature_columns)

        # 7. Persist versioned artifact + checksum + metadata JSON as CHALLENGER (never CHAMPION!).
        resolved_version = version.strip() if version and version.strip() else self._next_version(
            clean_name, db_session=db_session
        )
        model_id = (
            f"mdl_{norm_type[:6]}_{sym.lower()}_{tf.value.lower()}_"
            f"{resolved_version.replace('.', '_')}_{uuid4().hex[:8]}"
        )
        mdir = self._model_dir(model_id)
        mdir.mkdir(parents=True, exist_ok=True)
        artifact_path = mdir / "model.joblib"
        tmp_artifact = mdir / "model.joblib.tmp"
        joblib.dump(calibrated_model, tmp_artifact, compress=3)
        os.replace(tmp_artifact, artifact_path)

        artifact_sha256 = _sha256_file(artifact_path)
        (mdir / "checksum.sha256").write_text(f"{artifact_sha256}  model.joblib\n", encoding="utf-8")

        created_iso = utc_now().isoformat()
        # Capture effective estimator hyperparameters for audit reproducibility.
        effective_hp = dict(hyperparameters or {})
        effective_hp.setdefault("random_state", seed)
        effective_hp.setdefault("calibration_method", cal_method_used)
        effective_hp.setdefault("embargo_bars", split.embargo_bars)
        effective_hp.setdefault("horizon_bars", horizon_bars)
        effective_hp.setdefault("purged_train_rows", split.purged_train_rows)
        effective_hp.setdefault("purged_val_rows", split.purged_val_rows)

        entry = ModelRegistryEntry(
            model_id=model_id,
            model_name=clean_name,
            version=resolved_version,
            model_type=norm_type,
            symbol=sym,
            timeframe=tf.value,
            promotion_status="CHALLENGER",  # ALWAYS CHALLENGER — never auto-promoted!
            status="VALIDATED",
            dataset_source=src,
            dataset_hash=ds_version.dataset_hash,
            dataset_version=ds_version.dataset_version,
            feature_schema=ds_version.feature_schema,
            feature_columns=feature_columns,
            date_range=ds_version.date_range,
            artifact_path=str(artifact_path),
            artifact_sha256=artifact_sha256,
            train_metrics=train_metrics,
            validation_metrics=val_metrics,
            test_metrics=test_metrics,
            walk_forward_metrics=wf_metrics,
            calibration_method=cal_method_used,
            calibration_applied=cal_applied,
            calibration_curve=test_cal_curve,
            feature_importances=importances,
            feature_coefficients=coefficients,
            hyperparameters=effective_hp,
            random_state=seed,
            leakage_checked=True,
            label_config={
                "horizon_bars": int(horizon_bars),
                "tp_atr_mult": float(tp_atr_mult),
                "sl_atr_mult": float(sl_atr_mult),
                "side": side.upper(),
                "conservative_rule": CONSERVATIVE_LABEL_RULE,
                "train_ratio": float(train_ratio),
                "val_ratio": float(val_ratio),
                "embargo_bars": int(split.embargo_bars),
                "purged_train_rows": int(split.purged_train_rows),
                "purged_val_rows": int(split.purged_val_rows),
            },
            reference_feature_stats=ref_stats,
            approved_by=None,
            approved_at=None,
            accuracy_profitability_note=ACCURACY_PROFITABILITY_NOTE,
            created_at=created_iso,
            audit_trail=[
                {
                    "event": "REGISTERED_CHALLENGER",
                    "actor": AGENT_ID,
                    "timestamp_utc": created_iso,
                    "dataset_hash": ds_version.dataset_hash,
                    "artifact_sha256": artifact_sha256,
                    "note": "New model registered as CHALLENGER; explicit human approval required to promote.",
                }
            ],
        )
        _atomic_write_json(mdir / "metadata.json", entry.to_dict())

        if db_session is not None:
            record = entry.to_model_record()
            db_row = ModelVersionModel(
                model_id=record.model_id,
                model_name=record.model_name,
                version=record.version,
                model_type=record.model_type,
                symbol=record.symbol,
                timeframe=record.timeframe.value,
                status=record.status,
                dataset_source=record.dataset_source.value,
                artifact_path=record.artifact_path,
                feature_columns_json=record.feature_columns,
                train_metrics_json=record.train_metrics,
                validation_metrics_json=record.validation_metrics,
                hyperparameters_json=record.hyperparameters,
                leakage_checked=record.leakage_checked,
                created_at=record.created_at,
            )
            db_session.add(db_row)
            db_session.commit()
            create_audit_log(
                db_session,
                actor=AGENT_ID,
                action="ML_MODEL_REGISTERED_CHALLENGER",
                resource_type="model_version",
                resource_id=entry.model_id,
                severity="INFO",
                outcome="OK",
                details={
                    "model_name": entry.model_name,
                    "version": entry.version,
                    "model_type": entry.model_type,
                    "promotion_status": "CHALLENGER",
                    "dataset_hash": entry.dataset_hash,
                    "artifact_sha256": entry.artifact_sha256,
                },
            )

        return entry

    def get_model_metadata(self, model_id: str) -> dict[str, Any]:
        return self._load_metadata(model_id)

    def get_model_record(self, model_id: str) -> MLModelRecord:
        meta = self._load_metadata(model_id)
        entry = ModelRegistryEntry(**meta)
        return entry.to_model_record()

    def list_models(
        self,
        *,
        symbol: str | None = None,
        timeframe: Timeframe | str | None = None,
        promotion_status: Literal["CHALLENGER", "CHAMPION", "ARCHIVED"] | None = None,
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        sym_filter = symbol.strip().upper() if symbol else None
        tf_filter = _normalize_timeframe(timeframe).value if timeframe else None
        for meta_path in sorted(self.models_dir.glob("*/metadata.json")):
            try:
                with meta_path.open("r", encoding="utf-8") as fh:
                    meta = json.load(fh)
            except Exception:
                continue
            if sym_filter and str(meta.get("symbol", "")).upper() != sym_filter:
                continue
            if tf_filter and str(meta.get("timeframe", "")).upper() != tf_filter:
                continue
            if promotion_status and meta.get("promotion_status") != promotion_status:
                continue
            results.append(meta)
        return results

    def promote_model(
        self,
        model_id: str,
        approved_by: str,
        *,
        reason: str = "",
        db_session: Session | None = None,
    ) -> dict[str, Any]:
        """Explicitly promote a ``CHALLENGER`` model to ``CHAMPION`` (requires non-empty approver).

        Demotes any existing ``CHAMPION`` for the same ``(symbol, timeframe)`` to
        ``ARCHIVED`` and records an immutable audit trail entry.
        """
        approver = str(approved_by or "").strip()
        if not approver:
            raise PromotionError(
                "approved_by must be a non-empty identifier; models cannot be auto-promoted"
            )

        target_dir = self._model_dir(model_id)
        target_meta = self._load_metadata(model_id)
        # Verify artifact integrity before promoting.
        _ = self._load_verified_artifact(model_id)

        now_iso = utc_now().isoformat()
        target_sym = target_meta["symbol"]
        target_tf = target_meta["timeframe"]

        demoted_ids: list[str] = []
        for other in self.list_models(
            symbol=target_sym, timeframe=target_tf, promotion_status="CHAMPION"
        ):
            other_id = other["model_id"]
            if other_id == model_id:
                continue
            other["promotion_status"] = "ARCHIVED"
            other["status"] = "ARCHIVED"
            other.setdefault("audit_trail", []).append(
                {
                    "event": "DEMOTED_TO_ARCHIVED",
                    "actor": approver,
                    "timestamp_utc": now_iso,
                    "replaced_by": model_id,
                    "reason": reason or f"Superseded by promoted champion {model_id}",
                }
            )
            _atomic_write_json(self._model_dir(other_id) / "metadata.json", other)
            demoted_ids.append(other_id)
            if db_session is not None:
                db_other = db_session.get(ModelVersionModel, other_id)
                if db_other is not None:
                    db_other.status = "ARCHIVED"

        prev_status = target_meta.get("promotion_status", "CHALLENGER")
        target_meta["promotion_status"] = "CHAMPION"
        target_meta["status"] = "ACTIVE"
        target_meta["approved_by"] = approver
        target_meta["approved_at"] = now_iso
        target_meta.setdefault("audit_trail", []).append(
            {
                "event": "PROMOTED_TO_CHAMPION",
                "actor": approver,
                "timestamp_utc": now_iso,
                "previous_promotion_status": prev_status,
                "demoted_champions": demoted_ids,
                "reason": reason or "Explicit approved Champion promotion",
            }
        )
        _atomic_write_json(target_dir / "metadata.json", target_meta)

        if db_session is not None:
            db_target = db_session.get(ModelVersionModel, model_id)
            if db_target is not None:
                db_target.status = "ACTIVE"
            db_session.commit()
            create_audit_log(
                db_session,
                actor=approver,
                action="ML_MODEL_PROMOTED_CHAMPION",
                resource_type="model_version",
                resource_id=model_id,
                severity="WARNING",
                outcome="OK",
                details={
                    "symbol": target_sym,
                    "timeframe": target_tf,
                    "previous_promotion_status": prev_status,
                    "demoted_champions": demoted_ids,
                    "reason": reason,
                    "dataset_hash": target_meta.get("dataset_hash"),
                    "artifact_sha256": target_meta.get("artifact_sha256"),
                },
            )

        return target_meta

    # --- 8. Strictly Causal Inference API ---

    def predict_with_metadata(
        self,
        model_id: str,
        df: pd.DataFrame,
        symbol: str,
        as_of_utc: datetime | None = None,
    ) -> tuple[MLPrediction, dict[str, Any]]:
        """Run strictly causal last-row inference returning ``(MLPrediction, provenance_metadata)``."""
        _validate_ohlc_df(df)
        model, meta = self._load_verified_artifact(model_id)
        open_ts, close_ts = _extract_bar_times(df)

        if as_of_utc is not None:
            cutoff = pd.Timestamp(_parse_utc_datetime(as_of_utc))
            # Prefer strict closed-bar filtering when close_time_utc exists.
            bound_series = close_ts if "close_time_utc" in df.columns else open_ts
            causal_mask = bound_series <= cutoff
            causal_df = df.loc[causal_mask]
            if causal_df.empty:
                raise ValueError(
                    f"No closed bars available at or before as_of_utc={cutoff.isoformat()}"
                )
        else:
            causal_df = df

        features_df, _ = build_features(causal_df)
        feature_columns: list[str] = list(meta["feature_columns"])
        missing_cols = sorted(set(feature_columns) - set(features_df.columns))
        if missing_cols:
            raise ValueError(f"Feature schema mismatch; missing columns: {missing_cols}")

        last_row = features_df.iloc[[-1]][feature_columns]
        if not np.isfinite(last_row.to_numpy(dtype=np.float64)).all():
            bad_cols = [c for c in feature_columns if not math.isfinite(float(last_row[c].iloc[0]))]
            raise ValueError(
                f"Insufficient causal warmup history for {model_id}; non-finite features: {bad_cols}"
            )

        prob_up = float(_predict_pos_proba(model, last_row)[0])
        prob_up = min(1.0, max(0.0, prob_up))
        prob_down = min(1.0, max(0.0, 1.0 - prob_up))
        predicted_class = 1 if prob_up >= 0.5 else 0
        confidence = max(prob_up, prob_down)

        _, causal_close_ts = _extract_bar_times(causal_df)
        bar_close_dt = _parse_utc_datetime(causal_close_ts.iloc[-1])

        ds_hash = str(meta["dataset_hash"])
        tf = _normalize_timeframe(meta["timeframe"])
        sym = symbol.strip().upper()
        is_baseline_only = meta.get("promotion_status") != "CHAMPION"

        prediction = MLPrediction(
            prediction_id=f"pred_{ds_hash[:10]}_{uuid4().hex[:8]}",
            model_id=model_id,
            symbol=sym,
            timeframe=tf,
            timestamp_utc=bar_close_dt,
            predicted_class=predicted_class,
            probability_up=round(prob_up, 6),
            probability_down=round(prob_down, 6),
            confidence=round(confidence, 6),
            feature_snapshot={col: round(float(last_row[col].iloc[0]), 6) for col in feature_columns},
            is_baseline_only=is_baseline_only,
        )
        provenance = {
            "model_id": model_id,
            "model_type": meta["model_type"],
            "promotion_status": meta["promotion_status"],
            "dataset_hash": ds_hash,
            "dataset_version": meta["dataset_version"],
            "artifact_sha256": meta["artifact_sha256"],
            "calibration_applied": bool(meta.get("calibration_applied", False)),
            "calibration_method": meta.get("calibration_method"),
            "bar_close_time_utc": bar_close_dt.isoformat(),
            "as_of_utc": _parse_utc_datetime(as_of_utc).isoformat() if as_of_utc is not None else None,
            "accuracy_profitability_note": ACCURACY_PROFITABILITY_NOTE,
        }
        return prediction, provenance

    def predict(
        self,
        model_id: str,
        df: pd.DataFrame,
        symbol: str,
        as_of_utc: datetime | None = None,
    ) -> MLPrediction:
        """Return a strictly causal calibrated ``MLPrediction`` for the latest closed bar.

        Because ``MLPrediction`` forbids extra fields, the dataset SHA-256 prefix is
        encoded in ``prediction_id`` (``pred_<hash10>_<rand>``); call
        ``predict_with_metadata()`` or ``get_model_metadata(model_id)`` for the full
        ``dataset_hash``.
        """
        prediction, _ = self.predict_with_metadata(
            model_id=model_id, df=df, symbol=symbol, as_of_utc=as_of_utc
        )
        return prediction

    # --- 9. Drift Monitoring (PSI + KS) ---

    def detect_drift(
        self,
        model_id: str,
        recent_df: pd.DataFrame,
        *,
        symbol: str | None = None,
    ) -> MLDriftReport:
        """Compute per-feature Population Stability Index (PSI) and KS drift metrics."""
        _validate_ohlc_df(recent_df)
        meta = self._load_metadata(model_id)
        feature_columns: list[str] = list(meta["feature_columns"])
        ref_stats: dict[str, dict[str, Any]] = meta.get("reference_feature_stats", {})

        features_df, _ = build_features(recent_df)
        valid_df = features_df[feature_columns].replace([np.inf, -np.inf], np.nan).dropna()
        if len(valid_df) < 5:
            raise ValueError(
                f"Need at least 5 valid post-warmup feature rows for drift detection; got {len(valid_df)}"
            )

        feature_drifts: dict[str, float] = {}
        ks_scores: list[float] = []
        moderate_features: list[str] = []
        high_features: list[str] = []

        for col in feature_columns:
            st = ref_stats.get(col)
            if not st:
                continue
            actual_vals = valid_df[col].to_numpy(dtype=np.float64, copy=False)
            psi_val = compute_psi(
                expected_edges=st.get("bin_edges", []),
                expected_props=st.get("expected_props", []),
                actual_values=actual_vals,
                is_constant=bool(st.get("is_constant", False)),
                constant_value=st.get("constant_value"),
            )
            psi_rounded = round(psi_val, 6)
            feature_drifts[col] = psi_rounded
            if psi_val >= PSI_HIGH_THRESHOLD:
                high_features.append(col)
            elif psi_val >= PSI_MODERATE_THRESHOLD:
                moderate_features.append(col)

            ref_pcts = st.get("percentiles_101", [])
            if ref_pcts:
                ks_res = scipy_stats.ks_2samp(np.asarray(ref_pcts, dtype=np.float64), actual_vals)
                ks_val = float(ks_res.statistic)
                if math.isfinite(ks_val):
                    ks_scores.append(min(1.0, max(0.0, ks_val)))

        if not feature_drifts:
            raise ValueError(f"No reference feature statistics found for model {model_id!r}")

        mean_psi = float(np.mean(list(feature_drifts.values())))
        max_psi = float(np.max(list(feature_drifts.values())))
        mean_ks = round(float(np.mean(ks_scores)), 6) if ks_scores else None
        top_drifted = sorted(feature_drifts.items(), key=lambda item: item[1], reverse=True)[:5]
        top_str = ", ".join(f"{name}={score:.3f}" for name, score in top_drifted)

        if mean_psi >= PSI_HIGH_THRESHOLD:
            severity: Literal["LOW", "MODERATE", "HIGH"] = "HIGH"
            drift_detected = True
            recommendation = (
                f"Significant drift detected (mean PSI={mean_psi:.3f}, max PSI={max_psi:.3f}, "
                f"{len(high_features)} features >= 0.25). Schedule retraining as a new CHALLENGER. "
                f"Top drifted: {top_str}."
            )
        elif mean_psi >= PSI_MODERATE_THRESHOLD:
            severity = "MODERATE"
            drift_detected = True
            recommendation = (
                f"Moderate distribution shift (mean PSI={mean_psi:.3f}, max PSI={max_psi:.3f}, "
                f"{len(moderate_features)} moderate / {len(high_features)} high features). "
                f"Monitor closely and prepare candidate retrain. Top drifted: {top_str}."
            )
        else:
            severity = "LOW"
            drift_detected = False
            if high_features:
                recommendation = (
                    f"Aggregate distribution stable (mean PSI={mean_psi:.3f}), though localized "
                    f"shift observed (max PSI={max_psi:.3f}, high={high_features[:3]}). "
                    "Continue monitoring."
                )
            else:
                recommendation = (
                    f"Stable distribution (mean PSI={mean_psi:.3f}, max PSI={max_psi:.3f}). "
                    "No retraining required."
                )

        return MLDriftReport(
            report_id=f"drift_{uuid4().hex[:12]}",
            model_id=model_id,
            symbol=(symbol or meta["symbol"]).strip().upper(),
            evaluated_at=utc_now(),
            psi_score=round(mean_psi, 6),
            ks_statistic=mean_ks,
            feature_drifts=feature_drifts,
            drift_detected=drift_detected,
            severity=severity,
            recommendation=recommendation,
        )

    # --- 10. Honest Model Comparison ---

    def compare_models(self, model_ids: Sequence[str] | None = None) -> dict[str, Any]:
        """Compare registered models by proper scoring rules (Brier asc, ROC-AUC desc).

        Never equates statistical accuracy or calibration with trading profitability.
        """
        if model_ids is None:
            entries = self.list_models()
        else:
            entries = [self._load_metadata(mid) for mid in model_ids]

        if not entries:
            raise ValueError("No models available to compare")

        def _sort_key(meta: dict[str, Any]) -> tuple[float, float, float]:
            test_m = meta.get("test_metrics", {})
            val_m = meta.get("validation_metrics", {})
            brier = test_m.get("brier_score")
            if brier is None:
                brier = val_m.get("brier_score")
            ll = test_m.get("log_loss")
            if ll is None:
                ll = val_m.get("log_loss")
            auc = test_m.get("roc_auc")
            if auc is None:
                auc = val_m.get("roc_auc")
            brier_k = float(brier) if brier is not None else float("inf")
            auc_k = -float(auc) if auc is not None else 0.0
            ll_k = float(ll) if ll is not None else float("inf")
            return (brier_k, auc_k, ll_k)

        ordered = sorted(entries, key=_sort_key)
        ranking: list[dict[str, Any]] = []
        for rank, meta in enumerate(ordered, start=1):
            test_m = meta.get("test_metrics", {})
            wf_summary = (meta.get("walk_forward_metrics") or {}).get("summary", {})
            ranking.append(
                {
                    "rank": rank,
                    "model_id": meta["model_id"],
                    "model_name": meta["model_name"],
                    "version": meta["version"],
                    "model_type": meta["model_type"],
                    "symbol": meta["symbol"],
                    "timeframe": meta["timeframe"],
                    "promotion_status": meta["promotion_status"],
                    "dataset_hash": meta["dataset_hash"],
                    "calibration_method": meta.get("calibration_method"),
                    "test_brier_score": test_m.get("brier_score"),
                    "test_brier_score_raw": test_m.get("brier_score_raw"),
                    "test_log_loss": test_m.get("log_loss"),
                    "test_roc_auc": test_m.get("roc_auc"),
                    "test_ece": test_m.get("ece"),
                    "test_accuracy": test_m.get("accuracy"),
                    "wf_brier_mean": wf_summary.get("brier_score_mean"),
                    "wf_roc_auc_mean": wf_summary.get("roc_auc_mean"),
                    "top_features": list((meta.get("feature_importances") or {}).items())[:5],
                }
            )

        return {
            "compared_count": len(ranking),
            "metric_basis": "test_brier_score_asc_then_roc_auc_desc_then_log_loss_asc",
            "best_statistical_model_id": ranking[0]["model_id"],
            "auto_promoted": False,
            "ranking": ranking,
            "accuracy_profitability_note": ACCURACY_PROFITABILITY_NOTE,
        }


__all__ = [
    "ACCURACY_PROFITABILITY_NOTE",
    "AGENT_ID",
    "CONSERVATIVE_LABEL_RULE",
    "DEFAULT_RANDOM_STATE",
    "PSI_HIGH_THRESHOLD",
    "PSI_MODERATE_THRESHOLD",
    "SUPPORTED_MODEL_TYPES",
    "DataLeakageError",
    "DatasetVersion",
    "MLEngine",
    "MLEngineError",
    "ModelIntegrityError",
    "ModelNotFoundError",
    "ModelRegistryEntry",
    "PromotionError",
    "SplitBundle",
    "assert_no_leakage",
    "build_baseline_model",
    "build_features",
    "chronological_split",
    "compute_dataset_version",
    "compute_psi",
    "extract_feature_importances",
    "generate_labels",
    "generate_labels_with_end_times",
]

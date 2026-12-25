"""Zero-lookahead market data engine backed by DuckDB/Parquet storage."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from nexus.db.duckdb_store import DuckDBMarketStore
from nexus.engines.session import SessionEngine
from nexus.schemas.common import DataSourceType, NexusSchema, Timeframe, utc_now
from nexus.schemas.market import Candle, MarketSnapshot, SymbolSpec

UTC = timezone.utc

TIMEFRAME_DELTAS: dict[Timeframe, timedelta] = {
    Timeframe.M1: timedelta(minutes=1),
    Timeframe.M5: timedelta(minutes=5),
    Timeframe.M15: timedelta(minutes=15),
    Timeframe.M30: timedelta(minutes=30),
    Timeframe.H1: timedelta(hours=1),
    Timeframe.H4: timedelta(hours=4),
    Timeframe.D1: timedelta(days=1),
    Timeframe.W1: timedelta(weeks=1),
}

DEFAULT_SOURCE_PRIORITY: tuple[DataSourceType, ...] = (
    DataSourceType.BROKER_LIVE,
    DataSourceType.BROKER_HISTORICAL,
    DataSourceType.PARQUET_IMPORT,
    DataSourceType.CSV_IMPORT,
    DataSourceType.SYNTHETIC_SEED_DATA,
)

DEFAULT_SYMBOL_SPECS: dict[str, SymbolSpec] = {
    "EURUSD": SymbolSpec(
        symbol="EURUSD",
        description="Euro vs US Dollar",
        asset_class="FOREX",
        base_currency="EUR",
        quote_currency="USD",
        digits=5,
        point=0.00001,
        pip_size=0.0001,
        contract_size=100000.0,
        tick_size=0.00001,
        tick_value=1.0,
        spread_typical_points=12.0,
    ),
    "GBPUSD": SymbolSpec(
        symbol="GBPUSD",
        description="British Pound vs US Dollar",
        asset_class="FOREX",
        base_currency="GBP",
        quote_currency="USD",
        digits=5,
        point=0.00001,
        pip_size=0.0001,
        contract_size=100000.0,
        tick_size=0.00001,
        tick_value=1.0,
        spread_typical_points=15.0,
    ),
    "USDJPY": SymbolSpec(
        symbol="USDJPY",
        description="US Dollar vs Japanese Yen",
        asset_class="FOREX",
        base_currency="USD",
        quote_currency="JPY",
        digits=3,
        point=0.001,
        pip_size=0.01,
        contract_size=100000.0,
        tick_size=0.001,
        tick_value=0.67,
        spread_typical_points=14.0,
    ),
    "XAUUSD": SymbolSpec(
        symbol="XAUUSD",
        description="Spot Gold vs US Dollar",
        asset_class="METALS",
        base_currency="XAU",
        quote_currency="USD",
        digits=2,
        point=0.01,
        pip_size=0.10,
        contract_size=100.0,
        tick_size=0.01,
        tick_value=1.0,
        spread_typical_points=25.0,
    ),
}

_OHLCV_EMPTY_COLUMNS = [
    "timestamp_utc",
    "close_time_utc",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "spread_points",
    "symbol",
    "timeframe",
    "source",
    "data_source",
]


class MarketDataError(Exception):
    """Base structured exception for market data engine errors."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "MARKET_DATA_ERROR",
        symbol: str | None = None,
        timeframe: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.symbol = symbol
        self.timeframe = timeframe
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": str(self),
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "details": self.details,
        }


class DataMissingError(MarketDataError):
    """Raised when a requested symbol/timeframe dataset is missing or empty."""

    def __init__(
        self,
        message: str,
        *,
        symbol: str | None = None,
        timeframe: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            code="DATA_MISSING",
            symbol=symbol,
            timeframe=timeframe,
            details=details,
        )


class StaleMarketDataError(MarketDataError):
    """Raised when the latest available bar exceeds the freshness threshold."""

    def __init__(
        self,
        message: str,
        *,
        symbol: str | None = None,
        timeframe: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            code="STALE_MARKET_DATA",
            symbol=symbol,
            timeframe=timeframe,
            details=details,
        )


class InvalidDataFormatError(MarketDataError):
    """Raised when imported CSV/Parquet OHLCV data fails schema or integrity validation."""

    def __init__(
        self,
        message: str,
        *,
        symbol: str | None = None,
        timeframe: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            code="INVALID_DATA_FORMAT",
            symbol=symbol,
            timeframe=timeframe,
            details=details,
        )


class FreshnessReport(NexusSchema):
    """Structured freshness check output for a market data series."""

    is_fresh: bool
    is_stale: bool
    timeframe: Timeframe
    last_bar_time_utc: datetime
    checked_at_utc: datetime
    age_seconds: float
    max_age_seconds: float
    market_open: bool
    reason: str


def _ensure_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=UTC)
    return ts.astimezone(UTC)


def _normalize_timeframe(timeframe: Timeframe | str) -> Timeframe:
    if isinstance(timeframe, Timeframe):
        return timeframe
    return Timeframe(timeframe.strip().upper())


def _normalize_source(source: DataSourceType | str) -> DataSourceType:
    if isinstance(source, DataSourceType):
        return source
    return DataSourceType(source.strip().upper())


def _compute_atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    prev_close = df["close"].shift(1)
    tr = pd.concat(
        [
            df["high"] - df["low"],
            (df["high"] - prev_close).abs(),
            (df["low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()


def _compute_rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = gain.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    rsi = 100.0 - (100.0 / (1.0 + rs))
    return rsi.where(avg_loss != 0.0, 100.0)


def _classify_regime_and_volatility(
    df: pd.DataFrame,
) -> tuple[float | None, str, str, dict[str, float | None]]:
    """Compute causal ATR, RSI, EMAs, trend regime, and volatility state from closed bars."""
    extras: dict[str, float | None] = {"ema_20": None, "ema_50": None, "rsi_14": None}
    if len(df) < 15:
        return None, "UNKNOWN", "NORMAL", extras

    close = df["close"].astype(float)
    atr_series = _compute_atr(df, period=14)
    rsi_series = _compute_rsi(close, period=14)
    ema20 = close.ewm(span=20, adjust=False).mean()
    ema50 = close.ewm(span=50, adjust=False).mean()

    atr_val = float(atr_series.iloc[-1]) if pd.notna(atr_series.iloc[-1]) else None
    rsi_val = float(rsi_series.iloc[-1]) if pd.notna(rsi_series.iloc[-1]) else None
    ema20_val = float(ema20.iloc[-1])
    ema50_val = float(ema50.iloc[-1])
    extras = {"ema_20": round(ema20_val, 6), "ema_50": round(ema50_val, 6), "rsi_14": round(rsi_val, 2) if rsi_val is not None else None}

    valid_atr = atr_series.dropna()
    volatility_state = "NORMAL"
    if atr_val is not None and len(valid_atr) >= 10:
        baseline = float(valid_atr.tail(min(50, len(valid_atr))).median())
        if baseline > 0.0:
            ratio = atr_val / baseline
            if ratio >= 2.0:
                volatility_state = "EXTREME"
            elif ratio >= 1.35:
                volatility_state = "HIGH"
            elif ratio <= 0.65:
                volatility_state = "LOW"

    if volatility_state == "EXTREME":
        regime = "VOLATILITY_EXPANSION"
    elif len(df) >= 50 and atr_val and atr_val > 0.0:
        spread_ema = (ema20_val - ema50_val) / atr_val
        slope = (ema20_val - float(ema20.iloc[-5])) / atr_val if len(ema20) >= 6 else 0.0
        if spread_ema > 0.6 and slope > 0.15:
            regime = "TRENDING_UP"
        elif spread_ema < -0.6 and slope < -0.15:
            regime = "TRENDING_DOWN"
        else:
            regime = "RANGING"
    else:
        regime = "RANGING"

    return atr_val, regime, volatility_state, extras


def _normalize_imported_ohlcv(
    raw_df: pd.DataFrame,
    symbol: str,
    timeframe: Timeframe,
    source: DataSourceType,
) -> tuple[pd.DataFrame, int]:
    """Validate and normalize raw CSV/Parquet OHLCV rows to canonical NEXUS schema."""
    if raw_df.empty:
        raise InvalidDataFormatError(
            "Imported OHLCV dataset is empty",
            symbol=symbol,
            timeframe=timeframe.value,
        )

    df = raw_df.copy()
    lower_map = {str(col).strip().lower(): col for col in df.columns}
    rename_map: dict[Any, str] = {}

    if "timestamp_utc" not in lower_map:
        for candidate in ("datetime", "timestamp", "time", "date_time", "open_time"):
            if candidate in lower_map:
                rename_map[lower_map[candidate]] = "timestamp_utc"
                break
        else:
            if "date" in lower_map and "time" in lower_map:
                df["timestamp_utc"] = (
                    df[lower_map["date"]].astype(str).str.strip()
                    + " "
                    + df[lower_map["time"]].astype(str).str.strip()
                )
            elif "date" in lower_map:
                rename_map[lower_map["date"]] = "timestamp_utc"

    for std_name, aliases in (
        ("open", ("open", "o")),
        ("high", ("high", "h")),
        ("low", ("low", "l")),
        ("close", ("close", "c")),
        ("volume", ("volume", "tick_volume", "real_volume", "vol", "v")),
        ("spread_points", ("spread_points", "spread")),
        ("close_time_utc", ("close_time_utc", "close_time")),
    ):
        if std_name in lower_map:
            rename_map[lower_map[std_name]] = std_name
            continue
        for alias in aliases:
            if alias in lower_map:
                rename_map[lower_map[alias]] = std_name
                break

    df = df.rename(columns=rename_map)

    required = {"timestamp_utc", "open", "high", "low", "close"}
    missing = required - set(df.columns)
    if missing:
        raise InvalidDataFormatError(
            f"Missing required OHLCV columns: {sorted(missing)}",
            symbol=symbol,
            timeframe=timeframe.value,
            details={"missing_columns": sorted(missing), "found_columns": list(df.columns)},
        )

    df["timestamp_utc"] = pd.to_datetime(df["timestamp_utc"], utc=True, errors="coerce")
    for col in ("open", "high", "low", "close"):
        df[col] = pd.to_numeric(df[col], errors="coerce")

    if "volume" not in df.columns:
        df["volume"] = 0.0
    else:
        df["volume"] = pd.to_numeric(df["volume"], errors="coerce").fillna(0.0).clip(lower=0.0)

    if "spread_points" not in df.columns:
        df["spread_points"] = 0.0
    else:
        df["spread_points"] = (
            pd.to_numeric(df["spread_points"], errors="coerce").fillna(0.0).clip(lower=0.0)
        )

    initial_count = len(df)
    valid_mask = (
        df["timestamp_utc"].notna()
        & df["open"].notna()
        & df["high"].notna()
        & df["low"].notna()
        & df["close"].notna()
        & (df["open"] > 0.0)
        & (df["high"] > 0.0)
        & (df["low"] > 0.0)
        & (df["close"] > 0.0)
        & (df["high"] >= df["low"])
        & (df["high"] >= df[["open", "close"]].max(axis=1) - 1e-12)
        & (df["low"] <= df[["open", "close"]].min(axis=1) + 1e-12)
    )
    df = df.loc[valid_mask].copy()
    dropped = initial_count - len(df)

    if df.empty:
        raise InvalidDataFormatError(
            "No valid OHLCV rows remained after integrity validation",
            symbol=symbol,
            timeframe=timeframe.value,
            details={"dropped_invalid_rows": dropped},
        )

    tf_delta = TIMEFRAME_DELTAS[timeframe]
    if "close_time_utc" in df.columns:
        df["close_time_utc"] = pd.to_datetime(df["close_time_utc"], utc=True, errors="coerce")
        df["close_time_utc"] = df["close_time_utc"].fillna(df["timestamp_utc"] + tf_delta)
    else:
        df["close_time_utc"] = df["timestamp_utc"] + tf_delta

    df["symbol"] = symbol.upper()
    df["timeframe"] = timeframe.value
    df["source"] = source.value
    df["data_source"] = source.value

    ordered_cols = [col for col in _OHLCV_EMPTY_COLUMNS if col in df.columns]
    df = (
        df[ordered_cols]
        .drop_duplicates(subset=["timestamp_utc"], keep="last")
        .sort_values("timestamp_utc")
        .reset_index(drop=True)
    )
    return df, dropped


class MarketDataEngine:
    """Market data access layer enforcing strict zero-lookahead closed-candle alignment."""

    def __init__(
        self,
        store: DuckDBMarketStore | None = None,
        *,
        broker_adapter: Any | None = None,
        symbol_mapping: dict[str, str] | None = None,
        preferred_sources: tuple[DataSourceType, ...] = DEFAULT_SOURCE_PRIORITY,
        symbol_specs: dict[str, SymbolSpec] | None = None,
        session_engine: SessionEngine | None = None,
    ) -> None:
        self.store = store if store is not None else DuckDBMarketStore()
        self.broker_adapter = broker_adapter
        self.symbol_mapping = {k.upper(): v for k, v in (symbol_mapping or {}).items()}
        self.preferred_sources = preferred_sources
        self.symbol_specs = dict(DEFAULT_SYMBOL_SPECS)
        if symbol_specs:
            for key, spec in symbol_specs.items():
                self.symbol_specs[key.upper()] = spec
        self.session_engine = session_engine if session_engine is not None else SessionEngine()

    def resolve_broker_symbol(self, symbol: str) -> str:
        """Map a canonical NEXUS symbol (e.g., ``EURUSD``) to the configured broker symbol."""
        canonical = symbol.strip().upper()
        return self.symbol_mapping.get(canonical, canonical)

    def get_symbol_spec(self, symbol: str) -> SymbolSpec:
        """Return symbol specification (defaults to FX 5-digit spec if unknown)."""
        canonical = symbol.strip().upper()
        if canonical in self.symbol_specs:
            return self.symbol_specs[canonical]
        return SymbolSpec(symbol=canonical)

    def _resolve_source(
        self,
        symbol: str,
        timeframe: Timeframe,
        explicit_source: DataSourceType | str | None = None,
    ) -> DataSourceType | None:
        if explicit_source is not None:
            candidate = _normalize_source(explicit_source)
            return candidate if self.store.ohlcv_path(symbol, timeframe.value, candidate.value).exists() else None
        for src in self.preferred_sources:
            if self.store.ohlcv_path(symbol, timeframe.value, src.value).exists():
                return src
        return None

    def get_data_source(self, symbol: str, timeframe: Timeframe | str) -> DataSourceType:
        """Return the resolved ``DataSourceType`` backing ``(symbol, timeframe)``."""
        sym = symbol.strip().upper()
        tf = _normalize_timeframe(timeframe)
        resolved = self._resolve_source(sym, tf)
        if resolved is None:
            raise DataMissingError(
                f"No market dataset found for {sym} {tf.value}",
                symbol=sym,
                timeframe=tf.value,
            )
        return resolved

    def list_available_datasets(self) -> list[dict[str, Any]]:
        """List all OHLCV and tick Parquet datasets with timestamps and synthetic flags."""
        enriched: list[dict[str, Any]] = []
        for entry in self.store.list_datasets():
            kind = entry["kind"]
            parts = entry["relative_parts"]
            item = dict(entry)
            if kind == "ohlcv" and len(parts) == 3:
                source_str, sym_str, tf_file = parts
                tf_str = Path(tf_file).stem.upper()
                item["symbol"] = sym_str.upper()
                item["timeframe"] = tf_str
                item["source"] = source_str.upper()
                item["data_source"] = source_str.upper()
                item["is_synthetic"] = source_str.upper() == DataSourceType.SYNTHETIC_SEED_DATA.value
                try:
                    file_path = Path(entry["path"])
                    schema_names = set(pq.read_schema(file_path).names)
                    cols = ["timestamp_utc"] + (["close_time_utc"] if "close_time_utc" in schema_names else [])
                    ts_df = pd.read_parquet(file_path, columns=cols)
                    if not ts_df.empty:
                        ts = pd.to_datetime(ts_df["timestamp_utc"], utc=True)
                        first_ts = ts.min()
                        last_ts = ts.max()
                        item["first_timestamp_utc"] = first_ts.isoformat()
                        item["last_timestamp_utc"] = last_ts.isoformat()
                        if "close_time_utc" in ts_df.columns:
                            last_close = pd.to_datetime(ts_df["close_time_utc"], utc=True).max()
                        else:
                            last_close = last_ts + TIMEFRAME_DELTAS[_normalize_timeframe(tf_str)]
                        item["last_close_time_utc"] = last_close.isoformat()
                except Exception:
                    pass
            elif kind == "ticks" and len(parts) == 2:
                source_str, sym_file = parts
                item["symbol"] = Path(sym_file).stem.upper()
                item["source"] = source_str.upper()
                item["data_source"] = source_str.upper()
                item["is_synthetic"] = source_str.upper() == DataSourceType.SYNTHETIC_SEED_DATA.value
            enriched.append(item)
        return enriched

    def get_ohlcv(
        self,
        symbol: str,
        timeframe: Timeframe | str,
        limit: int | None = None,
        start_utc: datetime | None = None,
        end_utc: datetime | None = None,
        closed_only: bool = True,
        *,
        source: DataSourceType | str | None = None,
        raise_if_missing: bool = True,
    ) -> pd.DataFrame:
        """Fetch OHLCV bars sorted ascending, keeping the most recent ``limit`` bars.

        When ``closed_only=True``, bars are filtered strictly by
        ``close_time_utc <= cutoff_utc`` where ``cutoff_utc`` is ``end_utc`` (or current UTC).
        """
        sym = symbol.strip().upper()
        tf = _normalize_timeframe(timeframe)
        tf_delta = TIMEFRAME_DELTAS[tf]

        resolved_source = self._resolve_source(sym, tf, source)
        if resolved_source is None:
            if raise_if_missing:
                raise DataMissingError(
                    f"No OHLCV dataset found for {sym} {tf.value}"
                    + (f" (source={source})" if source else ""),
                    symbol=sym,
                    timeframe=tf.value,
                    details={"requested_source": str(source) if source else None},
                )
            return pd.DataFrame(columns=_OHLCV_EMPTY_COLUMNS)

        start_bound = _ensure_utc(start_utc) if start_utc is not None else None
        cutoff_bound = _ensure_utc(end_utc) if end_utc is not None else (utc_now() if closed_only else None)
        read_end_open = (cutoff_bound - tf_delta) if (closed_only and cutoff_bound is not None) else cutoff_bound

        # Read full filtered window (without DuckDB ASC LIMIT which returns oldest rows)
        # then slice the most recent `limit` closed bars.
        df = self.store.read_ohlcv(
            symbol=sym,
            timeframe=tf.value,
            source=resolved_source.value,
            start_time_utc=start_bound,
            end_time_utc=read_end_open,
            limit=None,
        )
        if df.empty:
            for col in _OHLCV_EMPTY_COLUMNS:
                if col not in df.columns:
                    df[col] = pd.Series(dtype="object")
            return df[_OHLCV_EMPTY_COLUMNS]

        df["timestamp_utc"] = pd.to_datetime(df["timestamp_utc"], utc=True)
        if "close_time_utc" not in df.columns:
            df["close_time_utc"] = df["timestamp_utc"] + tf_delta
        else:
            df["close_time_utc"] = pd.to_datetime(df["close_time_utc"], utc=True)
            df["close_time_utc"] = df["close_time_utc"].fillna(df["timestamp_utc"] + tf_delta)

        if "data_source" not in df.columns:
            df["data_source"] = df["source"] if "source" in df.columns else resolved_source.value
        if "source" not in df.columns:
            df["source"] = df["data_source"]

        # Double-check zero-lookahead boundary even if source file had custom close_time_utc values.
        if closed_only and cutoff_bound is not None:
            df = df.loc[df["close_time_utc"] <= pd.Timestamp(cutoff_bound)]
        elif cutoff_bound is not None:
            df = df.loc[df["timestamp_utc"] <= pd.Timestamp(cutoff_bound)]

        if start_bound is not None:
            df = df.loc[df["timestamp_utc"] >= pd.Timestamp(start_bound)]

        df = df.sort_values("timestamp_utc")
        if limit is not None and limit > 0:
            df = df.tail(int(limit))
        df = df.reset_index(drop=True)
        return df

    def get_mtf_bundle(
        self,
        symbol: str,
        timeframes: list[Timeframe | str] | tuple[Timeframe | str, ...],
        as_of_utc: datetime,
        *,
        limit_per_tf: int | None = 500,
        source: DataSourceType | str | None = None,
        strict_all_present: bool = True,
    ) -> dict[str, pd.DataFrame]:
        """Return strictly closed-candle multi-timeframe OHLCV bundle aligned at ``as_of_utc``.

        Enforces zero lookahead: every bar in every timeframe satisfies
        ``bar.close_time_utc <= as_of_utc`` so forming higher-timeframe bars are never exposed.
        """
        sym = symbol.strip().upper()
        cutoff = _ensure_utc(as_of_utc)
        cutoff_ts = pd.Timestamp(cutoff)
        bundle: dict[str, pd.DataFrame] = {}

        for raw_tf in timeframes:
            tf = _normalize_timeframe(raw_tf)
            df = self.get_ohlcv(
                symbol=sym,
                timeframe=tf,
                limit=limit_per_tf,
                end_utc=cutoff,
                closed_only=True,
                source=source,
                raise_if_missing=strict_all_present,
            )
            if not df.empty:
                max_close = df["close_time_utc"].max()
                if max_close > cutoff_ts:
                    raise MarketDataError(
                        f"Lookahead guard violated for {sym} {tf.value}: "
                        f"max close_time_utc {max_close} > as_of_utc {cutoff_ts}",
                        code="LOOKAHEAD_VIOLATION",
                        symbol=sym,
                        timeframe=tf.value,
                    )
            bundle[tf.value] = df

        return bundle

    def check_freshness(
        self,
        last_bar_time: datetime,
        timeframe: Timeframe | str,
        now_utc: datetime | None = None,
        max_age_multiplier: float = 2.5,
        *,
        raise_on_stale: bool = False,
        respect_market_hours: bool = False,
        symbol: str | None = None,
    ) -> FreshnessReport:
        """Evaluate whether ``last_bar_time`` is fresh relative to ``now_utc`` and timeframe."""
        tf = _normalize_timeframe(timeframe)
        if max_age_multiplier <= 0.0:
            raise ValueError("max_age_multiplier must be > 0")

        checked_at = _ensure_utc(now_utc) if now_utc is not None else utc_now()
        last_dt = _ensure_utc(last_bar_time)
        tf_seconds = TIMEFRAME_DELTAS[tf].total_seconds()
        max_age_seconds = tf_seconds * max_age_multiplier
        age_seconds = (checked_at - last_dt).total_seconds()
        market_open = self.session_engine.is_market_open(checked_at)

        if age_seconds < 0.0:
            # Future bar timestamp relative to checked_at is unsafe/invalid.
            is_stale = True
            reason = f"Bar timestamp {last_dt.isoformat()} is in the future relative to {checked_at.isoformat()}"
        elif respect_market_hours and not market_open:
            is_stale = False
            reason = "Market is closed (weekend/holiday); freshness staleness suppressed"
        elif age_seconds > max_age_seconds:
            is_stale = True
            reason = (
                f"Latest {tf.value} bar age {age_seconds:.0f}s exceeds threshold "
                f"{max_age_seconds:.0f}s ({max_age_multiplier}x {tf.value})"
            )
        else:
            is_stale = False
            reason = f"Fresh ({age_seconds:.0f}s <= {max_age_seconds:.0f}s threshold)"

        report = FreshnessReport(
            is_fresh=not is_stale,
            is_stale=is_stale,
            timeframe=tf,
            last_bar_time_utc=last_dt,
            checked_at_utc=checked_at,
            age_seconds=age_seconds,
            max_age_seconds=max_age_seconds,
            market_open=market_open,
            reason=reason,
        )
        if raise_on_stale and is_stale:
            raise StaleMarketDataError(
                reason,
                symbol=symbol.upper() if symbol else None,
                timeframe=tf.value,
                details=report.model_dump(mode="json"),
            )
        return report

    def create_snapshot(
        self,
        symbol: str,
        timeframe: Timeframe | str,
        as_of_utc: datetime | None = None,
        *,
        source: DataSourceType | str | None = None,
        lookback: int = 100,
        max_age_multiplier: float = 3.0,
        raise_on_stale: bool = False,
    ) -> MarketSnapshot:
        """Build a causal ``MarketSnapshot`` from closed candles at or before ``as_of_utc``."""
        sym = symbol.strip().upper()
        tf = _normalize_timeframe(timeframe)
        cutoff = _ensure_utc(as_of_utc) if as_of_utc is not None else utc_now()

        df = self.get_ohlcv(
            symbol=sym,
            timeframe=tf,
            limit=max(2, lookback),
            end_utc=cutoff,
            closed_only=True,
            source=source,
            raise_if_missing=True,
        )
        if df.empty:
            raise DataMissingError(
                f"No closed {tf.value} bars available for {sym} at or before {cutoff.isoformat()}",
                symbol=sym,
                timeframe=tf.value,
            )

        last_row = df.iloc[-1]
        spec = self.get_symbol_spec(sym)
        bar_open_utc = pd.Timestamp(last_row["timestamp_utc"]).to_pydatetime().astimezone(UTC)
        bar_close_utc = pd.Timestamp(last_row["close_time_utc"]).to_pydatetime().astimezone(UTC)

        mid = float(last_row["close"])
        spread_pts = float(last_row.get("spread_points", spec.spread_typical_points) or spec.spread_typical_points)
        half_spread_price = (spread_pts * spec.point) / 2.0
        bid = max(spec.point, round(mid - half_spread_price, spec.digits + 1))
        ask = round(mid + half_spread_price, spec.digits + 1)

        src_str = str(last_row.get("data_source") or last_row.get("source") or DataSourceType.SYNTHETIC_SEED_DATA.value)
        resolved_source = _normalize_source(src_str)

        freshness = self.check_freshness(
            last_bar_time=bar_close_utc,
            timeframe=tf,
            now_utc=cutoff,
            max_age_multiplier=max_age_multiplier,
            raise_on_stale=raise_on_stale,
            symbol=sym,
        )
        atr_val, regime, vol_state, extras = _classify_regime_and_volatility(df)
        session_ctx = self.session_engine.get_session_context(bar_close_utc)

        features: dict[str, float | int | str | bool | None] = {
            "open": float(last_row["open"]),
            "high": float(last_row["high"]),
            "low": float(last_row["low"]),
            "close": mid,
            "volume": float(last_row.get("volume", 0.0)),
            "bar_open_time_utc": bar_open_utc.isoformat(),
            "bar_close_time_utc": bar_close_utc.isoformat(),
            "data_source": resolved_source.value,
            "is_synthetic": resolved_source == DataSourceType.SYNTHETIC_SEED_DATA,
            "bars_used": int(len(df)),
            "freshness_reason": freshness.reason,
            "market_open": session_ctx.market_open,
            "active_kill_zones": ",".join(session_ctx.active_kill_zones),
            "silver_bullet_window": session_ctx.silver_bullet_window,
            **extras,
        }

        return MarketSnapshot(
            snapshot_id=f"snap_{sym}_{tf.value}_{uuid.uuid4().hex[:12]}",
            symbol=sym,
            timeframe=tf,
            timestamp_utc=bar_close_utc,
            bid=bid,
            ask=ask,
            mid=mid,
            spread_points=spread_pts,
            atr=round(atr_val, spec.digits + 2) if atr_val is not None else None,
            regime=regime,
            volatility_state=vol_state,  # type: ignore[arg-type]
            session=session_ctx.session,
            source=resolved_source,
            is_stale=freshness.is_stale,
            features=features,
            overlays=[],
        )

    def import_csv(
        self,
        path: str | Path,
        symbol: str,
        timeframe: Timeframe | str,
        *,
        source: DataSourceType | str = DataSourceType.CSV_IMPORT,
        merge_existing: bool = True,
    ) -> dict[str, Any]:
        """Validate, normalize, and store an OHLCV CSV file into DuckDB/Parquet."""
        file_path = Path(path).expanduser().resolve()
        if not file_path.exists():
            raise FileNotFoundError(f"CSV file not found: {file_path}")
        sym = symbol.strip().upper()
        tf = _normalize_timeframe(timeframe)
        src = _normalize_source(source)

        try:
            raw_df = pd.read_csv(file_path)
        except Exception as exc:
            raise InvalidDataFormatError(
                f"Failed to read CSV file {file_path}: {exc}",
                symbol=sym,
                timeframe=tf.value,
            ) from exc

        clean_df, dropped = _normalize_imported_ohlcv(raw_df, sym, tf, src)
        out_path = self.store.write_ohlcv(
            symbol=sym,
            timeframe=tf.value,
            data=clean_df,
            source=src.value,
            merge_existing=merge_existing,
        )
        return {
            "path": str(out_path),
            "symbol": sym,
            "timeframe": tf.value,
            "source": src.value,
            "data_source": src.value,
            "row_count": int(len(clean_df)),
            "dropped_invalid_rows": int(dropped),
            "first_timestamp_utc": clean_df["timestamp_utc"].iloc[0].isoformat(),
            "last_timestamp_utc": clean_df["timestamp_utc"].iloc[-1].isoformat(),
        }

    def import_parquet(
        self,
        path: str | Path,
        symbol: str,
        timeframe: Timeframe | str,
        *,
        source: DataSourceType | str = DataSourceType.PARQUET_IMPORT,
        merge_existing: bool = True,
    ) -> dict[str, Any]:
        """Validate, normalize, and store an OHLCV Parquet file into DuckDB/Parquet."""
        file_path = Path(path).expanduser().resolve()
        if not file_path.exists():
            raise FileNotFoundError(f"Parquet file not found: {file_path}")
        sym = symbol.strip().upper()
        tf = _normalize_timeframe(timeframe)
        src = _normalize_source(source)

        try:
            raw_df = pd.read_parquet(file_path)
        except Exception as exc:
            raise InvalidDataFormatError(
                f"Failed to read Parquet file {file_path}: {exc}",
                symbol=sym,
                timeframe=tf.value,
            ) from exc

        clean_df, dropped = _normalize_imported_ohlcv(raw_df, sym, tf, src)
        out_path = self.store.write_ohlcv(
            symbol=sym,
            timeframe=tf.value,
            data=clean_df,
            source=src.value,
            merge_existing=merge_existing,
        )
        return {
            "path": str(out_path),
            "symbol": sym,
            "timeframe": tf.value,
            "source": src.value,
            "data_source": src.value,
            "row_count": int(len(clean_df)),
            "dropped_invalid_rows": int(dropped),
            "first_timestamp_utc": clean_df["timestamp_utc"].iloc[0].isoformat(),
            "last_timestamp_utc": clean_df["timestamp_utc"].iloc[-1].isoformat(),
        }

    def df_to_candles(
        self,
        df: pd.DataFrame,
        symbol: str,
        timeframe: Timeframe | str,
    ) -> list[Candle]:
        """Convert a normalized OHLCV DataFrame into ``Candle`` schema objects."""
        sym = symbol.strip().upper()
        tf = _normalize_timeframe(timeframe)
        candles: list[Candle] = []
        for row in df.to_dict(orient="records"):
            src_raw = row.get("data_source") or row.get("source") or DataSourceType.SYNTHETIC_SEED_DATA.value
            candles.append(
                Candle(
                    symbol=sym,
                    timeframe=tf,
                    timestamp_utc=_ensure_utc(pd.Timestamp(row["timestamp_utc"]).to_pydatetime()),
                    open=float(row["open"]),
                    high=float(row["high"]),
                    low=float(row["low"]),
                    close=float(row["close"]),
                    volume=float(row.get("volume", 0.0)),
                    spread_points=float(row["spread_points"]) if pd.notna(row.get("spread_points")) else None,
                    source=_normalize_source(str(src_raw)),
                )
            )
        return candles

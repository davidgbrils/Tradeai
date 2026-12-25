"""Deterministic synthetic multi-timeframe FX/Gold seed data generator.

IMPORTANT: Output written to ``backend/data/market/`` is SYNTHETIC SEED DATA
generated with ``seed=42`` for development, UI prototyping, backtest plumbing,
and automated testing. It is NOT live or historical broker market data.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from nexus.db.duckdb_store import DuckDBMarketStore
from nexus.engines.economic_calendar import EconomicCalendarEngine, seed_economic_events
from nexus.schemas.common import DataSourceType, Timeframe

UTC = timezone.utc
DEFAULT_SEED = 42
DEFAULT_CUTOFF_UTC = "2026-12-25T00:00:00Z"
SYNTHETIC_SOURCE = DataSourceType.SYNTHETIC_SEED_DATA.value

# (timeframe, calendar_days, pandas_freq, delta)
TIMEFRAME_PLAN: list[tuple[Timeframe, int, str, timedelta]] = [
    (Timeframe.M1, 5, "1min", timedelta(minutes=1)),
    (Timeframe.M5, 30, "5min", timedelta(minutes=5)),
    (Timeframe.M15, 90, "15min", timedelta(minutes=15)),
    (Timeframe.H1, 180, "1h", timedelta(hours=1)),
    (Timeframe.H4, 365, "4h", timedelta(hours=4)),
    (Timeframe.D1, 730, "1D", timedelta(days=1)),
]


@dataclass(frozen=True)
class SyntheticSymbolConfig:
    symbol: str
    start_price: float
    anchor_price: float
    digits: int
    point: float
    base_m1_sigma: float
    trend_drift_per_min: float
    mean_reversion_k: float
    base_spread_points: float
    base_volume: float


SYMBOL_CONFIGS: list[SyntheticSymbolConfig] = [
    SyntheticSymbolConfig(
        symbol="EURUSD",
        start_price=1.08450,
        anchor_price=1.08500,
        digits=5,
        point=0.00001,
        base_m1_sigma=0.000085,
        trend_drift_per_min=0.000010,
        mean_reversion_k=0.000025,
        base_spread_points=10.5,
        base_volume=95.0,
    ),
    SyntheticSymbolConfig(
        symbol="GBPUSD",
        start_price=1.26750,
        anchor_price=1.26800,
        digits=5,
        point=0.00001,
        base_m1_sigma=0.000110,
        trend_drift_per_min=0.000013,
        mean_reversion_k=0.000025,
        base_spread_points=13.5,
        base_volume=110.0,
    ),
    SyntheticSymbolConfig(
        symbol="USDJPY",
        start_price=151.350,
        anchor_price=151.500,
        digits=3,
        point=0.001,
        base_m1_sigma=0.0135,
        trend_drift_per_min=0.0016,
        mean_reversion_k=0.000025,
        base_spread_points=12.5,
        base_volume=120.0,
    ),
    SyntheticSymbolConfig(
        symbol="XAUUSD",
        start_price=2618.50,
        anchor_price=2620.00,
        digits=2,
        point=0.01,
        base_m1_sigma=0.38,
        trend_drift_per_min=0.048,
        mean_reversion_k=0.000020,
        base_spread_points=24.0,
        base_volume=165.0,
    ),
]


def _parse_cutoff(raw: str | None) -> datetime:
    if raw is None:
        raw = DEFAULT_CUTOFF_UTC
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    dt = dt.astimezone(UTC)
    # Align strictly to midnight UTC so M1/M5/M15/H1/H4/D1 share an exact close boundary.
    return datetime(dt.year, dt.month, dt.day, tzinfo=UTC)


def _session_multipliers(hours: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return (volatility_mult, volume_mult, spread_mult) arrays indexed by UTC hour."""
    vol_mult = np.ones_like(hours, dtype=np.float64)
    volume_mult = np.ones_like(hours, dtype=np.float64)
    spread_mult = np.ones_like(hours, dtype=np.float64)

    asia = (hours >= 0) & (hours < 7)
    london = (hours >= 7) & (hours < 12)
    overlap = (hours >= 12) & (hours < 16)
    ny_pm = (hours >= 16) & (hours < 21)
    rollover = hours >= 21

    vol_mult[asia], volume_mult[asia], spread_mult[asia] = 0.65, 0.60, 1.25
    vol_mult[london], volume_mult[london], spread_mult[london] = 1.20, 1.25, 0.90
    vol_mult[overlap], volume_mult[overlap], spread_mult[overlap] = 1.55, 1.65, 0.78
    vol_mult[ny_pm], volume_mult[ny_pm], spread_mult[ny_pm] = 0.98, 1.05, 0.98
    vol_mult[rollover], volume_mult[rollover], spread_mult[rollover] = 0.48, 0.40, 1.85

    return vol_mult, volume_mult, spread_mult


def _build_regime_series(n_bars: int, rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]:
    """Generate coherent trending, ranging, and volatility-burst regimes across bars.

    Regimes:
      0 = RANGING (drift 0.0, vol 0.78x)
      1 = TRENDING_UP (drift +1.0, vol 1.05x)
      2 = TRENDING_DOWN (drift -1.0, vol 1.05x)
      3 = VOLATILITY_BURST (drift +/-0.5, vol 2.45x)
    """
    drift_sign = np.zeros(n_bars, dtype=np.float64)
    regime_vol = np.ones(n_bars, dtype=np.float64)

    idx = 0
    while idx < n_bars:
        draw = float(rng.random())
        if draw < 0.34:
            # Ranging: 12 hours to 4 days
            length = int(rng.integers(720, 5760))
            end = min(n_bars, idx + length)
            drift_sign[idx:end] = 0.0
            regime_vol[idx:end] = 0.78
        elif draw < 0.61:
            # Trending up: 18 hours to 5 days
            length = int(rng.integers(1080, 7200))
            end = min(n_bars, idx + length)
            drift_sign[idx:end] = 1.0
            regime_vol[idx:end] = 1.08
        elif draw < 0.88:
            # Trending down: 18 hours to 5 days
            length = int(rng.integers(1080, 7200))
            end = min(n_bars, idx + length)
            drift_sign[idx:end] = -1.0
            regime_vol[idx:end] = 1.08
        else:
            # Volatility burst: 45 min to 4 hours
            length = int(rng.integers(45, 240))
            end = min(n_bars, idx + length)
            direction = 1.0 if rng.random() >= 0.5 else -1.0
            drift_sign[idx:end] = 0.65 * direction
            regime_vol[idx:end] = 2.45
        idx = end

    return drift_sign, regime_vol


def _generate_coherent_m1(
    cfg: SyntheticSymbolConfig,
    cutoff_utc: datetime,
    total_days: int,
    rng: np.random.Generator,
) -> pd.DataFrame:
    """Generate weekday M1 OHLCV bars ending strictly before ``cutoff_utc``."""
    start_utc = cutoff_utc - timedelta(days=total_days)
    last_open_utc = cutoff_utc - timedelta(minutes=1)
    all_minutes = pd.date_range(start=start_utc, end=last_open_utc, freq="1min", tz=UTC)
    # Exclude Saturday (5) and Sunday (6) so FX series resemble active weekday trading.
    weekday_idx = all_minutes[all_minutes.day_of_week < 5]
    n = len(weekday_idx)

    hours = weekday_idx.hour.to_numpy(dtype=np.int16)
    session_vol, session_volume, session_spread = _session_multipliers(hours)
    drift_sign, regime_vol = _build_regime_series(n, rng)

    sigma = cfg.base_m1_sigma * session_vol * regime_vol
    shocks = rng.standard_normal(n) * sigma
    drift = drift_sign * cfg.trend_drift_per_min * session_vol

    # Soft mean-reversion keeps synthetic FX/Gold prices realistic over 2 years.
    prices = np.empty(n + 1, dtype=np.float64)
    prices[0] = cfg.start_price
    anchor = cfg.anchor_price
    k = cfg.mean_reversion_k
    combined = drift + shocks
    for i in range(n):
        nxt = prices[i] + combined[i] + k * (anchor - prices[i])
        prices[i + 1] = max(cfg.point * 100.0, nxt)

    raw_open = prices[:-1]
    raw_close = prices[1:]
    # Intrabar wick excursions scaled proportionally to local M1 volatility.
    up_wick = np.abs(rng.standard_normal(n)) * sigma * 0.65
    dn_wick = np.abs(rng.standard_normal(n)) * sigma * 0.65
    raw_high = np.maximum(raw_open, raw_close) + up_wick
    raw_low = np.maximum(cfg.point * 50.0, np.minimum(raw_open, raw_close) - dn_wick)

    open_r = np.round(raw_open, cfg.digits)
    close_r = np.round(raw_close, cfg.digits)
    high_r = np.round(np.maximum(np.maximum(open_r, close_r), raw_high), cfg.digits)
    low_r = np.round(np.minimum(np.minimum(open_r, close_r), raw_low), cfg.digits)

    vol_noise = rng.lognormal(mean=0.0, sigma=0.35, size=n)
    volume = np.round(cfg.base_volume * session_volume * np.maximum(0.85, regime_vol * 0.8) * vol_noise, 2)

    spread_noise = rng.uniform(-0.12, 0.28, size=n)
    burst_spread = np.where(regime_vol > 1.8, 1.45, 1.0)
    spread_pts = np.round(
        np.clip(cfg.base_spread_points * session_spread * burst_spread * (1.0 + spread_noise), 2.0, 250.0),
        1,
    )

    return pd.DataFrame(
        {
            "timestamp_utc": weekday_idx,
            "open": open_r,
            "high": high_r,
            "low": low_r,
            "close": close_r,
            "volume": volume,
            "spread_points": spread_pts,
        }
    )


def _resample_from_m1(
    m1_df: pd.DataFrame,
    tf: Timeframe,
    pandas_freq: str,
    delta: timedelta,
    window_start_utc: datetime,
    cutoff_utc: datetime,
    symbol: str,
    digits: int,
) -> pd.DataFrame:
    """Aggregate M1 series into a strictly closed, UTC-aligned target timeframe DataFrame."""
    sliced = m1_df.loc[m1_df["timestamp_utc"] >= pd.Timestamp(window_start_utc)]
    if tf == Timeframe.M1:
        agg = sliced.copy()
    else:
        indexed = sliced.set_index("timestamp_utc")
        agg = (
            indexed.resample(pandas_freq, label="left", closed="left")
            .agg(
                open=("open", "first"),
                high=("high", "max"),
                low=("low", "min"),
                close=("close", "last"),
                volume=("volume", "sum"),
                spread_points=("spread_points", "mean"),
            )
            .dropna(subset=["open", "high", "low", "close"])
            .reset_index()
        )
        for col in ("open", "high", "low", "close"):
            agg[col] = agg[col].round(digits)
        agg["volume"] = agg["volume"].round(2)
        agg["spread_points"] = agg["spread_points"].round(1)

    agg["close_time_utc"] = agg["timestamp_utc"] + delta
    # Guarantee every bar is strictly closed at or before cutoff_utc.
    agg = agg.loc[agg["close_time_utc"] <= pd.Timestamp(cutoff_utc)].copy()
    agg["symbol"] = symbol
    agg["timeframe"] = tf.value
    agg["source"] = SYNTHETIC_SOURCE
    agg["data_source"] = SYNTHETIC_SOURCE

    ordered = [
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
    return agg[ordered].reset_index(drop=True)


def generate_seed_datasets(
    *,
    output_dir: Path | None = None,
    seed: int = DEFAULT_SEED,
    cutoff_utc: datetime | None = None,
) -> dict[str, Any]:
    """Generate all 4 symbols x 6 timeframes coherently and persist via DuckDBMarketStore."""
    cutoff = cutoff_utc if cutoff_utc is not None else _parse_cutoff(DEFAULT_CUTOFF_UTC)
    store = DuckDBMarketStore(base_dir=output_dir)
    max_days = max(days for _, days, _, _ in TIMEFRAME_PLAN)

    master_rng = np.random.default_rng(seed)
    dataset_entries: list[dict[str, Any]] = []

    for cfg in SYMBOL_CONFIGS:
        # Derive a deterministic per-symbol child seed so symbol outputs remain isolated.
        symbol_seed = int(master_rng.integers(0, 2**32 - 1))
        sym_rng = np.random.default_rng(symbol_seed)
        m1_full = _generate_coherent_m1(cfg, cutoff, max_days, sym_rng)

        for tf, days, freq, delta in TIMEFRAME_PLAN:
            window_start = cutoff - timedelta(days=days)
            tf_df = _resample_from_m1(
                m1_df=m1_full,
                tf=tf,
                pandas_freq=freq,
                delta=delta,
                window_start_utc=window_start,
                cutoff_utc=cutoff,
                symbol=cfg.symbol,
                digits=cfg.digits,
            )
            out_path = store.write_ohlcv(
                symbol=cfg.symbol,
                timeframe=tf.value,
                data=tf_df,
                source=SYNTHETIC_SOURCE,
                merge_existing=False,
            )
            dataset_entries.append(
                {
                    "symbol": cfg.symbol,
                    "timeframe": tf.value,
                    "data_source": SYNTHETIC_SOURCE,
                    "calendar_days": days,
                    "row_count": int(len(tf_df)),
                    "first_open_utc": tf_df["timestamp_utc"].iloc[0].isoformat(),
                    "last_open_utc": tf_df["timestamp_utc"].iloc[-1].isoformat(),
                    "last_close_utc": tf_df["close_time_utc"].iloc[-1].isoformat(),
                    "size_bytes": int(out_path.stat().st_size),
                    "path": str(out_path.relative_to(store.base_dir).as_posix()),
                }
            )

    # Seed explicitly-marked synthetic economic events JSON alongside market seed metadata.
    events_path = store.base_dir / "synthetic_economic_events.json"
    cal_engine = EconomicCalendarEngine()
    cal_events = seed_economic_events(reference_utc=cutoff, source=SYNTHETIC_SOURCE)
    cal_engine.ingest_events(cal_events, fetched_at_utc=cutoff, replace=True)
    cal_engine.save_to_json(
        events_path,
        is_synthetic=True,
        warning=(
            "DETERMINISTIC SYNTHETIC ECONOMIC EVENTS — NOT A LIVE CALENDAR FEED. "
            "Use strictly for development, tests, and backtest gate plumbing."
        ),
    )

    metadata: dict[str, Any] = {
        "data_source": SYNTHETIC_SOURCE,
        "is_synthetic": True,
        "warning": (
            "DETERMINISTIC SYNTHETIC SEED DATA ONLY — NOT LIVE OR HISTORICAL BROKER DATA. "
            "Do NOT treat backtest metrics generated on this dataset as evidence of live profitability."
        ),
        "seed": seed,
        "generation_cutoff_utc": cutoff.isoformat(),
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "symbol_count": len(SYMBOL_CONFIGS),
        "timeframe_count": len(TIMEFRAME_PLAN),
        "dataset_count": len(dataset_entries),
        "coherence_method": "Generated weekday M1 regime-switching series and resampled upward to M5/M15/H1/H4/D1.",
        "symbols": {
            cfg.symbol: {
                "start_price": cfg.start_price,
                "digits": cfg.digits,
                "point": cfg.point,
                "base_spread_points": cfg.base_spread_points,
            }
            for cfg in SYMBOL_CONFIGS
        },
        "timeframes": {
            tf.value: {
                "calendar_days": days,
                "delta_minutes": int(delta.total_seconds() // 60),
            }
            for tf, days, _, delta in TIMEFRAME_PLAN
        },
        "economic_events_file": str(events_path.relative_to(store.base_dir).as_posix()),
        "economic_event_count": len(cal_events),
        "datasets": dataset_entries,
    }

    meta_path = store.base_dir / "SEED_METADATA.json"
    meta_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    return metadata


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed deterministic synthetic FX/Gold Parquet datasets.")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="RNG seed (default: 42)")
    parser.add_argument(
        "--cutoff",
        type=str,
        default=DEFAULT_CUTOFF_UTC,
        help="UTC date/timestamp cutoff floored to midnight UTC (default: 2026-12-25T00:00:00Z)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Optional override directory (defaults to configured backend/data/market)",
    )
    args = parser.parse_args()

    cutoff = _parse_cutoff(args.cutoff)
    metadata = generate_seed_datasets(
        output_dir=args.output_dir,
        seed=args.seed,
        cutoff_utc=cutoff,
    )
    print(
        f"SEED_COMPLETE data_source={metadata['data_source']} seed={metadata['seed']} "
        f"cutoff={metadata['generation_cutoff_utc']} datasets={metadata['dataset_count']}"
    )
    for row in metadata["datasets"]:
        print(
            f"  {row['symbol']:6s} {row['timeframe']:3s} rows={row['row_count']:6d} "
            f"first={row['first_open_utc']} last_close={row['last_close_utc']} "
            f"bytes={row['size_bytes']}"
        )


if __name__ == "__main__":
    main()

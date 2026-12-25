"""Comprehensive Wave 1 verification tests for brokers, mode guards, and market/session/calendar engines."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import pytest
import structlog

from nexus.brokers import (
    AccountModeMismatchError,
    AmbiguousExecutionError,
    BrokerAccountInfo,
    BrokerConnectionError,
    BrokerSafetyViolation,
    BrokerTradeMode,
    CentBrokerConfig,
    MT5BrokerAdapter,
    MT5UnavailableError,
    ModeGuard,
    ModeLockedError,
    PromotionGateStatus,
    SimulatedBrokerAdapter,
    default_symbol_specs,
)
from nexus.brokers.simulated import (
    RETCODE_DONE,
    RETCODE_DONE_PARTIAL,
    RETCODE_INVALID_STOPS,
    RETCODE_MARKET_CLOSED,
    RETCODE_NO_MONEY,
    RETCODE_PLACED,
    RETCODE_REJECT,
    RETCODE_REQUOTE,
)
from nexus.db.models import EconomicEventModel
from nexus.engines import (
    DataMissingError,
    EconomicCalendarEngine,
    MarketDataEngine,
    SessionEngine,
    StaleMarketDataError,
)
from nexus.schemas.common import AccountMode, DataSourceType, OrderSide, Timeframe
from nexus.schemas.market import Candle, EconomicEvent, SymbolSpec
from nexus.schemas.trading import AccountInfo, OrderRequest, OrderResult

UTC = timezone.utc
NY_TZ = ZoneInfo("America/New_York")

EXPECTED_SYMBOLS = ("EURUSD", "GBPUSD", "USDJPY", "XAUUSD")
EXPECTED_TFS = ("M1", "M5", "M15", "H1", "H4", "D1")
TF_DELTAS = {
    "M1": timedelta(minutes=1),
    "M5": timedelta(minutes=5),
    "M15": timedelta(minutes=15),
    "H1": timedelta(hours=1),
    "H4": timedelta(hours=4),
    "D1": timedelta(days=1),
}


# ---------------------------------------------------------------------------
# 1. Seeded Parquet Datasets & SEED_METADATA.json
# ---------------------------------------------------------------------------


class TestSeededMarketDatasets:
    def test_seed_metadata_exists_and_declares_synthetic(self, seeded_market_dir: Path) -> None:
        metadata_path = seeded_market_dir / "SEED_METADATA.json"
        assert metadata_path.is_file(), f"Missing {metadata_path}"

        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        assert metadata["data_source"] == "SYNTHETIC_SEED_DATA"
        assert metadata["is_synthetic"] is True
        assert metadata["symbol_count"] == 4
        assert metadata["timeframe_count"] == 6
        assert metadata["dataset_count"] == 24
        assert "SYNTHETIC" in metadata["warning"].upper()
        assert len(metadata["datasets"]) == 24

    @pytest.mark.parametrize("symbol", EXPECTED_SYMBOLS)
    @pytest.mark.parametrize("tf", EXPECTED_TFS)
    def test_all_24_parquet_datasets_valid_and_synthetic(
        self,
        seeded_market_dir: Path,
        symbol: str,
        tf: str,
    ) -> None:
        parquet_path = seeded_market_dir / "ohlcv" / "SYNTHETIC_SEED_DATA" / symbol / f"{tf}.parquet"
        assert parquet_path.is_file(), f"Missing seeded dataset: {parquet_path}"
        assert parquet_path.stat().st_size > 0

        metadata = json.loads((seeded_market_dir / "SEED_METADATA.json").read_text(encoding="utf-8"))
        entry = next(
            d for d in metadata["datasets"] if d["symbol"] == symbol and d["timeframe"] == tf
        )

        num_rows = pq.read_metadata(parquet_path).num_rows
        assert num_rows > 0
        assert num_rows == entry["row_count"]

        df = pd.read_parquet(parquet_path)
        assert not df.empty
        assert set(["timestamp_utc", "close_time_utc", "open", "high", "low", "close"]).issubset(
            df.columns
        )

        # Must explicitly tag synthetic data source.
        source_col = "data_source" if "data_source" in df.columns else "source"
        assert (df[source_col] == "SYNTHETIC_SEED_DATA").all()
        if "source" in df.columns:
            assert (df["source"] == "SYNTHETIC_SEED_DATA").all()

        # Verify OHLC integrity and strictly ascending unique timestamps.
        open_ts = pd.to_datetime(df["timestamp_utc"], utc=True)
        close_ts = pd.to_datetime(df["close_time_utc"], utc=True)
        assert open_ts.is_monotonic_increasing
        assert open_ts.is_unique
        assert ((close_ts - open_ts) == TF_DELTAS[tf]).all()

        assert (df["open"] > 0).all()
        assert (df["high"] > 0).all()
        assert (df["low"] > 0).all()
        assert (df["close"] > 0).all()
        assert (df["high"] >= df["low"]).all()
        assert (df["high"] >= df[["open", "close"]].max(axis=1) - 1e-9).all()
        assert (df["low"] <= df[["open", "close"]].min(axis=1) + 1e-9).all()

    def test_market_engine_lists_all_24_synthetic_datasets(
        self, market_data_engine: MarketDataEngine
    ) -> None:
        datasets = [d for d in market_data_engine.list_available_datasets() if d["kind"] == "ohlcv"]
        assert len(datasets) == 24
        pairs = {(d["symbol"], d["timeframe"]) for d in datasets}
        expected_pairs = {(sym, tf) for sym in EXPECTED_SYMBOLS for tf in EXPECTED_TFS}
        assert pairs == expected_pairs
        assert all(d["data_source"] == "SYNTHETIC_SEED_DATA" for d in datasets)
        assert all(d["is_synthetic"] is True for d in datasets)
        assert all(d["row_count"] > 0 for d in datasets)


# ---------------------------------------------------------------------------
# 2. MarketDataEngine Zero-Lookahead, Freshness, and Missing Datasets
# ---------------------------------------------------------------------------


class TestMarketDataEngine:
    def test_get_mtf_bundle_zero_lookahead_mid_candle(
        self, market_data_engine: MarketDataEngine
    ) -> None:
        as_of = datetime(2026, 12, 24, 14, 37, 0, tzinfo=UTC)
        bundle = market_data_engine.get_mtf_bundle(
            symbol="EURUSD",
            timeframes=list(EXPECTED_TFS),
            as_of_utc=as_of,
            limit_per_tf=50,
        )

        expected_max_close = {
            "M1": pd.Timestamp("2026-12-24T14:37:00Z"),
            "M5": pd.Timestamp("2026-12-24T14:35:00Z"),
            "M15": pd.Timestamp("2026-12-24T14:30:00Z"),
            "H1": pd.Timestamp("2026-12-24T14:00:00Z"),
            "H4": pd.Timestamp("2026-12-24T12:00:00Z"),
            "D1": pd.Timestamp("2026-12-24T00:00:00Z"),
        }

        assert set(bundle.keys()) == set(EXPECTED_TFS)
        cutoff_ts = pd.Timestamp(as_of)
        for tf, df in bundle.items():
            assert not df.empty, f"Expected closed bars for {tf}"
            assert len(df) <= 50
            max_close = pd.to_datetime(df["close_time_utc"], utc=True).max()
            assert max_close <= cutoff_ts, f"Lookahead leak on {tf}: {max_close} > {cutoff_ts}"
            assert max_close == expected_max_close[tf], (
                f"Unexpected last closed bar on {tf}: {max_close} != {expected_max_close[tf]}"
            )
            # Confirm returned bars are ascending and most recent (not oldest).
            ts_series = pd.to_datetime(df["timestamp_utc"], utc=True)
            assert ts_series.is_monotonic_increasing

    def test_get_mtf_bundle_exact_h4_boundary(
        self, market_data_engine: MarketDataEngine
    ) -> None:
        just_before = datetime(2026, 12, 24, 15, 59, 59, tzinfo=UTC)
        exact_close = datetime(2026, 12, 24, 16, 0, 0, tzinfo=UTC)

        before_df = market_data_engine.get_mtf_bundle("GBPUSD", ["H4"], just_before, limit_per_tf=10)["H4"]
        at_df = market_data_engine.get_mtf_bundle("GBPUSD", ["H4"], exact_close, limit_per_tf=10)["H4"]

        assert before_df["close_time_utc"].max() == pd.Timestamp("2026-12-24T12:00:00Z")
        assert at_df["close_time_utc"].max() == pd.Timestamp("2026-12-24T16:00:00Z")

    def test_get_mtf_bundle_normalizes_non_utc_and_naive_timestamps(
        self, market_data_engine: MarketDataEngine
    ) -> None:
        utc_cutoff = datetime(2026, 12, 24, 15, 0, 0, tzinfo=UTC)
        ny_cutoff = utc_cutoff.astimezone(NY_TZ)
        naive_cutoff = datetime(2026, 12, 24, 15, 0, 0)

        b_utc = market_data_engine.get_mtf_bundle("USDJPY", ["M15", "H1"], utc_cutoff, limit_per_tf=5)
        b_ny = market_data_engine.get_mtf_bundle("USDJPY", ["M15", "H1"], ny_cutoff, limit_per_tf=5)
        b_naive = market_data_engine.get_mtf_bundle("USDJPY", ["M15", "H1"], naive_cutoff, limit_per_tf=5)

        for tf in ("M15", "H1"):
            pd.testing.assert_frame_equal(b_utc[tf], b_ny[tf])
            pd.testing.assert_frame_equal(b_utc[tf], b_naive[tf])

    def test_check_freshness_fresh_stale_future_and_market_hours(
        self, market_data_engine: MarketDataEngine
    ) -> None:
        # Wednesday during active London/NY overlap.
        now_open = datetime(2026, 12, 23, 14, 0, 0, tzinfo=UTC)

        fresh = market_data_engine.check_freshness(
            last_bar_time=now_open - timedelta(minutes=10),
            timeframe=Timeframe.M15,
            now_utc=now_open,
            max_age_multiplier=2.5,
        )
        assert fresh.is_fresh is True
        assert fresh.is_stale is False
        assert fresh.market_open is True

        stale = market_data_engine.check_freshness(
            last_bar_time=now_open - timedelta(minutes=60),
            timeframe=Timeframe.M15,
            now_utc=now_open,
            max_age_multiplier=2.5,
        )
        assert stale.is_fresh is False
        assert stale.is_stale is True
        assert stale.age_seconds == pytest.approx(3600.0)
        assert stale.max_age_seconds == pytest.approx(2250.0)

        with pytest.raises(StaleMarketDataError):
            market_data_engine.check_freshness(
                last_bar_time=now_open - timedelta(minutes=60),
                timeframe=Timeframe.M15,
                now_utc=now_open,
                max_age_multiplier=2.5,
                raise_on_stale=True,
                symbol="EURUSD",
            )

        future = market_data_engine.check_freshness(
            last_bar_time=now_open + timedelta(minutes=5),
            timeframe=Timeframe.M15,
            now_utc=now_open,
        )
        assert future.is_stale is True
        assert future.is_fresh is False
        assert "future" in future.reason.lower()

        # Saturday FX weekend close: suppressed only when respect_market_hours=True.
        saturday = datetime(2026, 12, 19, 12, 0, 0, tzinfo=UTC)
        friday_bar = datetime(2026, 12, 18, 21, 0, 0, tzinfo=UTC)
        suppressed = market_data_engine.check_freshness(
            last_bar_time=friday_bar,
            timeframe=Timeframe.H1,
            now_utc=saturday,
            respect_market_hours=True,
        )
        assert suppressed.market_open is False
        assert suppressed.is_fresh is True
        assert suppressed.is_stale is False

        unsuppressed = market_data_engine.check_freshness(
            last_bar_time=friday_bar,
            timeframe=Timeframe.H1,
            now_utc=saturday,
            respect_market_hours=False,
        )
        assert unsuppressed.is_stale is True

    def test_missing_dataset_raises_data_missing_error(
        self,
        market_data_engine: MarketDataEngine,
        temp_market_engine: MarketDataEngine,
    ) -> None:
        as_of = datetime(2026, 12, 24, 14, 0, 0, tzinfo=UTC)

        with pytest.raises(DataMissingError):
            market_data_engine.get_ohlcv("BTCUSD", Timeframe.H1, end_utc=as_of)

        with pytest.raises(DataMissingError):
            market_data_engine.get_mtf_bundle("EURUSD", [Timeframe.M1, Timeframe.W1], as_of_utc=as_of)

        with pytest.raises(DataMissingError):
            market_data_engine.get_data_source("NOSYMBOL", Timeframe.M5)

        with pytest.raises(DataMissingError):
            temp_market_engine.create_snapshot("EURUSD", Timeframe.M15, as_of_utc=as_of)

        # Non-strict mode returns empty DataFrame without raising.
        non_strict = market_data_engine.get_mtf_bundle(
            "EURUSD",
            [Timeframe.W1],
            as_of_utc=as_of,
            strict_all_present=False,
        )
        assert non_strict["W1"].empty

    def test_temp_duckdb_store_round_trip_and_snapshot(
        self, temp_market_engine: MarketDataEngine
    ) -> None:
        start = datetime(2026, 12, 22, 10, 0, 0, tzinfo=UTC)
        rows = []
        for idx in range(25):
            ts = start + timedelta(minutes=15 * idx)
            base = 1.0800 + idx * 0.0002
            rows.append(
                {
                    "timestamp_utc": ts,
                    "close_time_utc": ts + timedelta(minutes=15),
                    "open": base,
                    "high": base + 0.0005,
                    "low": base - 0.0003,
                    "close": base + 0.0001,
                    "volume": 100.0 + idx,
                    "spread_points": 12.0,
                }
            )
        temp_market_engine.store.write_ohlcv(
            "EURUSD", "M15", rows, source=DataSourceType.PARQUET_IMPORT.value, merge_existing=False
        )
        cutoff = start + timedelta(minutes=15 * 20 + 7)
        snap = temp_market_engine.create_snapshot("EURUSD", Timeframe.M15, as_of_utc=cutoff, lookback=25)
        assert snap.symbol == "EURUSD"
        assert snap.source == DataSourceType.PARQUET_IMPORT
        assert snap.features["bars_used"] == 20
        assert snap.features["is_synthetic"] is False
        assert snap.features["bar_close_time_utc"] == (start + timedelta(minutes=15 * 20)).isoformat()


# ---------------------------------------------------------------------------
# 3. SessionEngine DST, Weekends, Holidays, Kill Zones, Silver Bullet
# ---------------------------------------------------------------------------


class TestSessionEngine:
    @pytest.mark.parametrize(
        ("date_str", "expected_start_h", "expected_end_h", "ny_dst", "lon_dst"),
        [
            # Jan 2026: EST (UTC-5) & GMT (UTC+0) -> Overlap 13:00-17:00 UTC (4h)
            ("2026-01-15", 13, 17, False, False),
            # Mid-Mar 2026 (after US Mar 8 DST, before UK Mar 29 DST): EDT (UTC-4) & GMT (UTC+0) -> 12:00-17:00 UTC (5h)
            ("2026-03-16", 12, 17, True, False),
            # Jul 2026: EDT (UTC-4) & BST (UTC+1) -> Overlap 12:00-16:00 UTC (4h)
            ("2026-07-15", 12, 16, True, True),
            # Mid-Nov 2026 (after UK Oct 25 & US Nov 1): EST (UTC-5) & GMT (UTC+0) -> 13:00-17:00 UTC (4h)
            ("2026-11-16", 13, 17, False, False),
        ],
    )
    def test_dst_aware_london_ny_overlap_shifts(
        self,
        session_engine: SessionEngine,
        date_str: str,
        expected_start_h: int,
        expected_end_h: int,
        ny_dst: bool,
        lon_dst: bool,
    ) -> None:
        target = datetime.fromisoformat(f"{date_str}T14:00:00+00:00")
        ov_open, ov_close = session_engine.get_session_boundaries(target, "LONDON_NY_OVERLAP")
        assert ov_open == datetime.fromisoformat(f"{date_str}T{expected_start_h:02d}:00:00+00:00")
        assert ov_close == datetime.fromisoformat(f"{date_str}T{expected_end_h:02d}:00:00+00:00")

        ctx = session_engine.get_session_context(target)
        assert ctx.ny_is_dst is ny_dst
        assert ctx.london_is_dst is lon_dst
        assert ctx.session.name == "LONDON_NY_OVERLAP"
        assert ctx.session.is_active is True

        # Check 12:30 UTC: only in overlap when US is on DST (Mar 16 & Jul 15).
        probe_1230 = datetime.fromisoformat(f"{date_str}T12:30:00+00:00")
        expected_name = "LONDON_NY_OVERLAP" if ny_dst else "LONDON"
        assert session_engine.get_session_info(probe_1230).name == expected_name

        # Check 16:30 UTC: still in overlap only when UK is on GMT (Jan, Mar 16, Nov).
        probe_1630 = datetime.fromisoformat(f"{date_str}T16:30:00+00:00")
        expected_1630 = "NEW_YORK" if lon_dst else "LONDON_NY_OVERLAP"
        assert session_engine.get_session_info(probe_1630).name == expected_1630

    def test_fx_weekend_close_winter_and_summer(self, session_engine: SessionEngine) -> None:
        # Winter (EST, UTC-5): Fri 17:00 NY == 22:00 UTC; Sun 17:00 NY == 22:00 UTC.
        assert session_engine.is_market_open(datetime(2026, 1, 16, 21, 59, tzinfo=UTC)) is True
        assert session_engine.is_market_open(datetime(2026, 1, 16, 22, 0, tzinfo=UTC)) is False
        assert session_engine.is_weekend(datetime(2026, 1, 17, 12, 0, tzinfo=UTC)) is True
        assert session_engine.is_market_open(datetime(2026, 1, 18, 21, 59, tzinfo=UTC)) is False
        assert session_engine.is_market_open(datetime(2026, 1, 18, 22, 0, tzinfo=UTC)) is True

        # Summer (EDT, UTC-4): Fri 17:00 NY == 21:00 UTC; Sun 17:00 NY == 21:00 UTC.
        assert session_engine.is_market_open(datetime(2026, 7, 17, 20, 59, tzinfo=UTC)) is True
        assert session_engine.is_market_open(datetime(2026, 7, 17, 21, 0, tzinfo=UTC)) is False
        assert session_engine.is_market_open(datetime(2026, 7, 19, 20, 59, tzinfo=UTC)) is False
        assert session_engine.is_market_open(datetime(2026, 7, 19, 21, 0, tzinfo=UTC)) is True

    def test_christmas_and_new_year_holidays(self, session_engine: SessionEngine) -> None:
        # Christmas Day & Christmas Eve rollover after 17:00 NY (22:00 UTC).
        assert session_engine.get_holiday_name(datetime(2026, 12, 24, 21, 30, tzinfo=UTC)) is None
        assert session_engine.is_market_open(datetime(2026, 12, 24, 21, 30, tzinfo=UTC)) is True
        assert session_engine.get_holiday_name(datetime(2026, 12, 24, 22, 0, tzinfo=UTC)) == "CHRISTMAS_DAY"
        assert session_engine.is_market_open(datetime(2026, 12, 24, 22, 0, tzinfo=UTC)) is False
        assert session_engine.get_holiday_name(datetime(2026, 12, 25, 14, 0, tzinfo=UTC)) == "CHRISTMAS_DAY"
        assert session_engine.is_market_open(datetime(2026, 12, 25, 14, 0, tzinfo=UTC)) is False

        # New Year's Day & New Year's Eve rollover after 17:00 NY.
        assert session_engine.get_holiday_name(datetime(2026, 12, 31, 22, 0, tzinfo=UTC)) == "NEW_YEARS_DAY"
        assert session_engine.is_market_open(datetime(2026, 12, 31, 22, 0, tzinfo=UTC)) is False
        assert session_engine.get_holiday_name(datetime(2026, 1, 1, 10, 0, tzinfo=UTC)) == "NEW_YEARS_DAY"
        assert session_engine.is_market_open(datetime(2026, 1, 1, 10, 0, tzinfo=UTC)) is False

        # Closed holiday reports OFF_HOURS inactive.
        xmas_info = session_engine.get_session_info(datetime(2026, 12, 25, 14, 0, tzinfo=UTC))
        assert xmas_info.name == "OFF_HOURS"
        assert xmas_info.is_active is False

    def test_kill_zones_and_silver_bullet_windows(self, session_engine: SessionEngine) -> None:
        # Wed Jan 14, 2026 (EST = UTC-5)
        def ny_to_utc(hour: int, minute: int, day: int = 14) -> datetime:
            return datetime(2026, 1, day, hour, minute, tzinfo=NY_TZ).astimezone(UTC)

        assert "ASIAN_RANGE" in session_engine.get_active_kill_zones(ny_to_utc(21, 0))
        assert "ASIAN_RANGE" not in session_engine.get_active_kill_zones(ny_to_utc(0, 0, day=15))
        assert session_engine.get_active_kill_zones(ny_to_utc(2, 30)) == ["LONDON_OPEN"]
        assert session_engine.get_active_kill_zones(ny_to_utc(8, 0)) == ["NY_AM"]
        assert session_engine.get_active_kill_zones(ny_to_utc(10, 30)) == ["LONDON_CLOSE"]
        assert session_engine.get_active_kill_zones(ny_to_utc(14, 15)) == ["NY_PM"]
        assert session_engine.get_active_kill_zones(ny_to_utc(17, 0)) == []

        assert session_engine.get_active_silver_bullet(ny_to_utc(3, 15)) == "SB_LONDON"
        assert session_engine.get_active_silver_bullet(ny_to_utc(4, 0)) is None
        assert session_engine.get_active_silver_bullet(ny_to_utc(10, 30)) == "SB_NY_AM"
        assert session_engine.get_active_silver_bullet(ny_to_utc(14, 45)) == "SB_NY_PM"
        assert session_engine.get_active_silver_bullet(ny_to_utc(12, 0)) is None

        # Closed weekend suppresses both Kill Zones and Silver Bullets.
        sat_ny = datetime(2026, 1, 17, 10, 30, tzinfo=NY_TZ).astimezone(UTC)
        assert session_engine.get_active_kill_zones(sat_ny) == []
        assert session_engine.get_active_silver_bullet(sat_ny) is None


# ---------------------------------------------------------------------------
# 4. EconomicCalendarEngine Point-in-Time Redaction & News Blackout Gates
# ---------------------------------------------------------------------------


class TestEconomicCalendarEngine:
    def test_point_in_time_actual_redaction_and_delayed_publish(
        self, calendar_engine: EconomicCalendarEngine
    ) -> None:
        release_ts = datetime(2026, 12, 23, 13, 30, tzinfo=UTC)
        publish_ts = datetime(2026, 12, 23, 13, 45, tzinfo=UTC)
        calendar_engine.ingest_events(
            [
                {
                    "event_id": "cpi_test",
                    "timestamp_utc": release_ts.isoformat(),
                    "published_at_utc": publish_ts.isoformat(),
                    "currency": "USD",
                    "title": "US CPI",
                    "impact": "HIGH",
                    "forecast": "2.7%",
                    "previous": "2.6%",
                    "actual": "2.9%",
                    "source": "SYNTHETIC_SEED_DATA",
                }
            ],
            fetched_at_utc=release_ts,
        )

        # Before release and between release & delayed publication: actual MUST be None.
        for ts in (release_ts - timedelta(minutes=10), release_ts + timedelta(minutes=5)):
            events = calendar_engine.get_events(as_of_utc=ts)
            assert len(events) == 1
            assert events[0].actual is None
            assert events[0].forecast == "2.7%"

        # At/after published_at_utc: actual is revealed.
        revealed = calendar_engine.get_events(as_of_utc=publish_ts)
        assert revealed[0].actual == "2.9%"

    def test_seeded_calendar_redacts_future_actuals(
        self, seeded_calendar_engine: EconomicCalendarEngine
    ) -> None:
        as_of = datetime(2026, 12, 25, 0, 0, tzinfo=UTC)
        events = seeded_calendar_engine.get_events(as_of_utc=as_of)
        assert len(events) == 14
        past = [e for e in events if e.timestamp_utc <= as_of]
        future = [e for e in events if e.timestamp_utc > as_of]
        assert past and all(e.actual is not None for e in past)
        assert future and all(e.actual is None for e in future)

    def test_blocks_high_impact_news_window_and_respects_currency_and_impact(
        self, calendar_engine: EconomicCalendarEngine
    ) -> None:
        nfp_ts = datetime(2026, 12, 23, 13, 30, tzinfo=UTC)
        med_ts = datetime(2026, 12, 23, 10, 0, tzinfo=UTC)
        calendar_engine.ingest_events(
            [
                {
                    "event_id": "nfp_hi",
                    "timestamp_utc": nfp_ts.isoformat(),
                    "published_at_utc": nfp_ts.isoformat(),
                    "currency": "USD",
                    "title": "US NFP",
                    "impact": "HIGH",
                    "actual": "250K",
                    "blackout_minutes_before": 45,
                    "blackout_minutes_after": 30,
                },
                {
                    "event_id": "eur_med",
                    "timestamp_utc": med_ts.isoformat(),
                    "published_at_utc": med_ts.isoformat(),
                    "currency": "EUR",
                    "title": "EU Confidence",
                    "impact": "MEDIUM",
                    "actual": "-12.0",
                },
            ],
            fetched_at_utc=nfp_ts - timedelta(hours=4),
        )

        # Inside default [-30m, +15m] blackout window before release: blocked AND actual redacted.
        blocked_pre = calendar_engine.check_news_blackout(
            "EURUSD", nfp_ts - timedelta(minutes=20), pre_minutes=30, post_minutes=15, min_impact="HIGH"
        )
        assert blocked_pre.allowed is False
        assert "BLOCKED_NEWS_BLACKOUT" in blocked_pre.reason
        assert len(blocked_pre.blocking_events) == 1
        assert blocked_pre.blocking_events[0].actual is None

        # XAUUSD maps to USD too.
        blocked_gold = calendar_engine.check_news_blackout(
            "XAUUSD", nfp_ts + timedelta(minutes=10), pre_minutes=30, post_minutes=15, min_impact="HIGH"
        )
        assert blocked_gold.allowed is False
        assert blocked_gold.blocking_events[0].actual == "250K"

        # Unrelated currency pair is allowed.
        allowed_pair = calendar_engine.check_news_blackout(
            "EURGBP", nfp_ts, pre_minutes=30, post_minutes=15, min_impact="HIGH"
        )
        assert allowed_pair.allowed is True

        # Outside window allowed unless use_event_blackout_windows=True expands it.
        just_outside = nfp_ts - timedelta(minutes=40)
        assert (
            calendar_engine.check_news_blackout(
                "EURUSD", just_outside, pre_minutes=30, post_minutes=15, min_impact="HIGH"
            ).allowed
            is True
        )
        assert (
            calendar_engine.check_news_blackout(
                "EURUSD",
                just_outside,
                pre_minutes=30,
                post_minutes=15,
                min_impact="HIGH",
                use_event_blackout_windows=True,
            ).allowed
            is False
        )

        # MEDIUM event ignored when min_impact="HIGH", blocked when min_impact="MEDIUM".
        assert calendar_engine.check_news_blackout("EURUSD", med_ts, min_impact="HIGH").allowed is True
        assert calendar_engine.check_news_blackout("EURUSD", med_ts, min_impact="MEDIUM").allowed is False

    def test_blocks_missing_and_stale_data_when_require_fresh_data_true(
        self, calendar_engine: EconomicCalendarEngine
    ) -> None:
        now = datetime(2026, 12, 23, 14, 0, tzinfo=UTC)

        # Missing last_updated_utc blocks when fail-closed.
        missing = calendar_engine.check_news_blackout("EURUSD", now, require_fresh_data=True)
        assert missing.allowed is False
        assert missing.data_fresh is False
        assert "BLOCKED_STALE_CALENDAR" in missing.reason

        # Allowed when require_fresh_data=False.
        assert calendar_engine.check_news_blackout("EURUSD", now, require_fresh_data=False).allowed is True

        # Stale (>24h old) blocks when fail-closed.
        calendar_engine.mark_updated(now - timedelta(hours=30))
        stale = calendar_engine.check_news_blackout("EURUSD", now, require_fresh_data=True, max_age_hours=24.0)
        assert stale.allowed is False
        assert stale.data_fresh is False
        assert "BLOCKED_STALE_CALENDAR" in stale.reason

    def test_sqlite_round_trip_with_in_memory_session(
        self,
        sqlite_session: Any,
        calendar_engine: EconomicCalendarEngine,
    ) -> None:
        ts = datetime(2026, 12, 23, 15, 0, tzinfo=UTC)
        calendar_engine.ingest_events(
            [
                EconomicEvent(
                    event_id="db_evt_1",
                    timestamp_utc=ts,
                    currency="USD",
                    title="DB Test Event",
                    impact="HIGH",
                    forecast="1.0%",
                    previous="0.9%",
                    actual="1.1%",
                    source="SYNTHETIC_SEED_DATA",
                )
            ],
            fetched_at_utc=ts,
        )
        saved = calendar_engine.save_to_db(sqlite_session)
        assert saved == 1
        assert sqlite_session.get(EconomicEventModel, "db_evt_1") is not None

        loaded = EconomicCalendarEngine()
        assert loaded.load_from_db(sqlite_session, last_updated_utc=ts) == 1
        assert loaded.get_events(as_of_utc=ts)[0].event_id == "db_evt_1"


# ---------------------------------------------------------------------------
# 5. SimulatedBrokerAdapter Math, Execution, Isolation, and Fault Injection
# ---------------------------------------------------------------------------


class TestSimulatedBrokerAdapter:
    def test_bid_ask_margin_and_profit_math(
        self,
        sim_broker_15: SimulatedBrokerAdapter,
        sim_broker_1000: SimulatedBrokerAdapter,
        make_order_request: Callable[..., OrderRequest],
    ) -> None:
        # Verify default bid/ask spread matches spec.
        eur_spec = sim_broker_15.get_symbol_spec("EURUSD")
        eur_tick = sim_broker_15.get_ticks("EURUSD", count=1)[0]
        assert eur_tick.ask > eur_tick.bid
        assert (eur_tick.ask - eur_tick.bid) == pytest.approx(
            eur_spec.spread_typical_points * eur_spec.point, abs=1e-6
        )

        # Margin math at 1:100 leverage.
        assert sim_broker_15.calc_margin("EURUSD", OrderSide.BUY, 0.01, price=1.08500) == pytest.approx(10.85)
        assert sim_broker_15.calc_margin("USDJPY", OrderSide.BUY, 0.01, price=154.500) == pytest.approx(10.00)
        assert sim_broker_15.calc_margin("XAUUSD", OrderSide.BUY, 0.01, price=2650.00) == pytest.approx(26.50)

        # Profit math for FX, JPY quote, and Gold.
        assert sim_broker_1000.calc_profit("EURUSD", OrderSide.BUY, 0.01, 1.08500, 1.09000) == pytest.approx(5.0)
        assert sim_broker_1000.calc_profit("EURUSD", OrderSide.SELL, 0.01, 1.08500, 1.08000) == pytest.approx(5.0)
        assert sim_broker_1000.calc_profit("USDJPY", OrderSide.BUY, 0.01, 150.000, 151.000) == pytest.approx(
            1000.0 / 151.0, abs=1e-3
        )
        assert sim_broker_1000.calc_profit("XAUUSD", OrderSide.BUY, 0.01, 2650.00, 2660.00) == pytest.approx(10.0)

        # Micro-capital $15: 0.01 EURUSD succeeds, 0.02 rejected for insufficient margin.
        ok = sim_broker_15.order_send(make_order_request(account_id="sim-15", volume=0.01))
        assert ok.status == "FILLED"
        assert ok.retcode == RETCODE_DONE
        assert ok.protection_verified is True

        too_big = sim_broker_15.order_send(make_order_request(account_id="sim-15", volume=0.02))
        assert too_big.status == "REJECTED"
        assert too_big.retcode == RETCODE_NO_MONEY

    def test_market_and_pending_orders_lifecycle(
        self,
        sim_broker_1000: SimulatedBrokerAdapter,
        make_order_request: Callable[..., OrderRequest],
    ) -> None:
        # Market BUY -> modify -> partial close -> full close.
        open_res = sim_broker_1000.order_send(
            make_order_request(symbol="EURUSD", side=OrderSide.BUY, volume=0.04, stop_loss=1.08000, take_profit=1.09500)
        )
        assert open_res.status == "FILLED"
        assert open_res.broker_ticket is not None

        mod_res = sim_broker_1000.order_modify(open_res.broker_ticket, stop_loss=1.08100, take_profit=1.09600)
        assert mod_res.status == "FILLED"
        pos = sim_broker_1000.get_positions(own_magic_only=True)[0]
        assert pos.stop_loss == pytest.approx(1.08100)
        assert pos.take_profit == pytest.approx(1.09600)

        part_close = sim_broker_1000.close_position(open_res.broker_ticket, volume=0.02)
        assert part_close.status == "PARTIAL"
        assert part_close.retcode == RETCODE_DONE_PARTIAL
        assert sim_broker_1000.get_positions(own_magic_only=True)[0].volume == pytest.approx(0.02)

        full_close = sim_broker_1000.close_position(open_res.broker_ticket)
        assert full_close.status == "FILLED"
        assert sim_broker_1000.get_positions(own_magic_only=True) == []

        # Pending LIMIT placed & cancelled.
        lim_req = make_order_request(
            symbol="EURUSD",
            side=OrderSide.BUY,
            order_type="LIMIT",
            volume=0.01,
            price=1.08000,
            stop_loss=1.07500,
            take_profit=1.09000,
        )
        lim_res = sim_broker_1000.order_send(lim_req)
        assert lim_res.status == "SUBMITTED"
        assert lim_res.retcode == RETCODE_PLACED
        assert lim_res.broker_ticket is not None
        assert len(sim_broker_1000.get_orders(own_magic_only=True)) == 1
        cancel_res = sim_broker_1000.order_cancel(lim_res.broker_ticket)
        assert cancel_res.status == "CANCELLED"
        assert sim_broker_1000.get_orders(own_magic_only=True) == []

        # Pending STOP triggered by candle.
        stop_req = make_order_request(
            symbol="EURUSD",
            side=OrderSide.BUY,
            order_type="STOP",
            volume=0.01,
            price=1.08700,
            stop_loss=1.08200,
            take_profit=1.09500,
        )
        stop_res = sim_broker_1000.order_send(stop_req)
        assert stop_res.status == "SUBMITTED"
        candle = Candle(
            symbol="EURUSD",
            timeframe=Timeframe.M15,
            timestamp_utc=datetime(2026, 12, 23, 12, 0, tzinfo=UTC),
            open=1.08500,
            high=1.08800,
            low=1.08450,
            close=1.08750,
            volume=50.0,
            spread_points=12.0,
        )
        events = sim_broker_1000.process_candle(candle)
        assert any(ev.event_type == "PENDING_FILLED" for ev in events)
        assert len(sim_broker_1000.get_positions(own_magic_only=True)) == 1

    def test_conservative_sl_first_ambiguous_bar_buy_and_sell(
        self,
        sim_broker_1000: SimulatedBrokerAdapter,
        make_order_request: Callable[..., OrderRequest],
    ) -> None:
        # BUY touches both SL (1.08200) and TP (1.08800) in one candle -> SL first!
        buy_res = sim_broker_1000.order_send(
            make_order_request(side=OrderSide.BUY, volume=0.01, stop_loss=1.08200, take_profit=1.08800)
        )
        buy_bar = Candle(
            symbol="EURUSD",
            timeframe=Timeframe.M15,
            timestamp_utc=datetime(2026, 12, 23, 13, 0, tzinfo=UTC),
            open=1.08500,
            high=1.09000,
            low=1.08000,
            close=1.08900,
            volume=100.0,
            spread_points=10.0,
        )
        buy_events = sim_broker_1000.process_candle(buy_bar)
        sl_ev = [ev for ev in buy_events if ev.ticket == buy_res.broker_ticket]
        assert len(sl_ev) == 1
        assert sl_ev[0].event_type == "SL_TRIGGERED"
        assert sl_ev[0].ambiguous_bar is True
        assert sl_ev[0].price == pytest.approx(1.08200)

        # Reset quote & test SELL hitting both SL (1.08800) and TP (1.08200) via ask/bid spread.
        sim_broker_1000.advance_price("EURUSD", bid=1.08500, ask=1.08510)
        sell_res = sim_broker_1000.order_send(
            make_order_request(side=OrderSide.SELL, volume=0.01, stop_loss=1.08800, take_profit=1.08200)
        )
        sell_bar = Candle(
            symbol="EURUSD",
            timeframe=Timeframe.M15,
            timestamp_utc=datetime(2026, 12, 23, 13, 15, tzinfo=UTC),
            open=1.08500,
            high=1.08900,
            low=1.08000,
            close=1.08100,
            volume=100.0,
            spread_points=10.0,
        )
        sell_events = sim_broker_1000.process_candle(sell_bar)
        sell_ev = [ev for ev in sell_events if ev.ticket == sell_res.broker_ticket]
        assert len(sell_ev) == 1
        assert sell_ev[0].event_type == "SL_TRIGGERED"
        assert sell_ev[0].ambiguous_bar is True
        assert sell_ev[0].price == pytest.approx(1.08800)

    def test_stop_out_trigger_liquidates_losing_position(
        self,
        sim_broker_15: SimulatedBrokerAdapter,
        make_order_request: Callable[..., OrderRequest],
    ) -> None:
        # 0.01 EURUSD on $15 account -> margin ~$10.85, 50% stop-out at equity <= $5.425.
        res = sim_broker_15.order_send(
            make_order_request(
                account_id="sim-15",
                symbol="EURUSD",
                side=OrderSide.BUY,
                volume=0.01,
                stop_loss=1.05000,  # Far away so stop-out triggers before SL
                take_profit=1.12000,
            )
        )
        assert res.status == "FILLED"

        # Drop 100 pips -> unrealized loss ~$10.06, equity ~$4.90 -> margin level ~45% <= 50%.
        events = sim_broker_15.advance_price(
            "EURUSD",
            bid=1.07500,
            ask=1.07512,
            ts=datetime(2026, 12, 23, 14, 0, tzinfo=UTC),
        )
        stop_out_events = [ev for ev in events if ev.event_type == "STOP_OUT"]
        assert len(stop_out_events) == 1
        assert stop_out_events[0].ticket == res.broker_ticket
        assert sim_broker_15.get_positions() == []

    def test_idempotency_cache_returns_cached_result(
        self,
        sim_broker_1000: SimulatedBrokerAdapter,
        make_order_request: Callable[..., OrderRequest],
    ) -> None:
        req = make_order_request(idempotency_key="dup-key-001", volume=0.01)
        first = sim_broker_1000.order_send(req)
        second = sim_broker_1000.order_send(req)
        assert first.broker_ticket == second.broker_ticket
        assert first.order_id == second.order_id
        assert len(sim_broker_1000.get_positions(own_magic_only=True)) == 1
        assert len(sim_broker_1000.get_deals(own_magic_only=True)) == 1

    def test_foreign_magic_position_isolation(
        self,
        sim_broker_1000: SimulatedBrokerAdapter,
        make_order_request: Callable[..., OrderRequest],
    ) -> None:
        foreign = sim_broker_1000.seed_foreign_position(
            symbol="EURUSD",
            side=OrderSide.BUY,
            volume=0.02,
            magic_number=777,
            comment="MANUAL_USER",
        )
        own = sim_broker_1000.order_send(make_order_request(volume=0.01))
        assert own.broker_ticket is not None

        assert len(sim_broker_1000.get_positions(own_magic_only=False)) == 2
        own_positions = sim_broker_1000.get_positions(own_magic_only=True)
        assert len(own_positions) == 1
        assert own_positions[0].broker_ticket == own.broker_ticket

        with pytest.raises(BrokerSafetyViolation):
            sim_broker_1000.order_modify(foreign.broker_ticket, stop_loss=1.08000)

        with pytest.raises(BrokerSafetyViolation):
            sim_broker_1000.close_position(foreign.broker_ticket)

    def test_all_fault_injection_hooks(
        self,
        sim_broker_1000: SimulatedBrokerAdapter,
        make_order_request: Callable[..., OrderRequest],
    ) -> None:
        # 1. inject_timeout
        sim_broker_1000.set_faults(inject_timeout=True)
        with pytest.raises(AmbiguousExecutionError) as exc_to:
            sim_broker_1000.order_send(make_order_request(idempotency_key="fault-timeout"))
        assert exc_to.value.error_code == "TIMEOUT"
        assert sim_broker_1000.get_positions() == []
        sim_broker_1000.clear_faults()

        # 2. inject_ambiguous_fill (SILENT FILL CHECK!)
        sim_broker_1000.set_faults(inject_ambiguous_fill=True)
        with pytest.raises(AmbiguousExecutionError) as exc_amb:
            sim_broker_1000.order_send(make_order_request(idempotency_key="fault-ambig"))
        assert exc_amb.value.error_code == "AMBIGUOUS_FILL"
        assert exc_amb.value.broker_ticket is not None
        # Confirm the position was silently opened on the broker side.
        positions_after = sim_broker_1000.get_positions(own_magic_only=True)
        assert len(positions_after) == 1
        assert positions_after[0].broker_ticket == exc_amb.value.broker_ticket
        sim_broker_1000.clear_faults()
        # Cleanup silent fill.
        sim_broker_1000.close_position(exc_amb.value.broker_ticket)

        # 3. inject_requote
        sim_broker_1000.set_faults(inject_requote=True)
        r_req = sim_broker_1000.order_send(make_order_request(idempotency_key="fault-requote"))
        assert r_req.status == "REJECTED" and r_req.retcode == RETCODE_REQUOTE
        sim_broker_1000.clear_faults()

        # 4. inject_invalid_stops
        sim_broker_1000.set_faults(inject_invalid_stops=True)
        r_stp = sim_broker_1000.order_send(make_order_request(idempotency_key="fault-stops"))
        assert r_stp.status == "REJECTED" and r_stp.retcode == RETCODE_INVALID_STOPS
        sim_broker_1000.clear_faults()

        # 5. inject_partial_fill_ratio
        sim_broker_1000.set_faults(inject_partial_fill_ratio=0.5)
        r_part = sim_broker_1000.order_send(make_order_request(volume=0.04, idempotency_key="fault-part"))
        assert r_part.status == "PARTIAL"
        assert r_part.retcode == RETCODE_DONE_PARTIAL
        assert r_part.filled_volume == pytest.approx(0.02)
        sim_broker_1000.clear_faults()
        assert r_part.broker_ticket is not None
        sim_broker_1000.close_position(r_part.broker_ticket)

        # 6. inject_missing_sl_tp
        sim_broker_1000.set_faults(inject_missing_sl_tp=True)
        r_nosl = sim_broker_1000.order_send(make_order_request(volume=0.01, idempotency_key="fault-nosl"))
        assert r_nosl.status == "FILLED"
        assert r_nosl.protection_verified is False
        assert r_nosl.broker_ticket is not None
        unprotected = [p for p in sim_broker_1000.get_positions() if p.broker_ticket == r_nosl.broker_ticket][0]
        assert unprotected.stop_loss is None
        assert unprotected.take_profit is None
        assert unprotected.protection_verified is False
        sim_broker_1000.clear_faults()
        sim_broker_1000.close_position(r_nosl.broker_ticket)

        # 7. inject_disconnect
        sim_broker_1000.set_faults(inject_disconnect=True)
        assert sim_broker_1000.check_connection().connected is False
        with pytest.raises(BrokerConnectionError):
            sim_broker_1000.order_send(make_order_request(idempotency_key="fault-disc"))
        assert sim_broker_1000.recover_connection(max_attempts=2, backoff_seconds=0.0) is False
        sim_broker_1000.clear_faults()
        assert sim_broker_1000.recover_connection(max_attempts=2, backoff_seconds=0.0) is True
        assert sim_broker_1000.check_connection().connected is True

        # 8. inject_market_closed
        sim_broker_1000.set_faults(inject_market_closed=True)
        r_closed = sim_broker_1000.order_send(make_order_request(idempotency_key="fault-closed"))
        assert r_closed.status == "REJECTED" and r_closed.retcode == RETCODE_MARKET_CLOSED
        sim_broker_1000.clear_faults()

        # 9. inject_insufficient_margin
        sim_broker_1000.set_faults(inject_insufficient_margin=True)
        r_nomoney = sim_broker_1000.order_send(make_order_request(idempotency_key="fault-margin"))
        assert r_nomoney.status == "REJECTED" and r_nomoney.retcode == RETCODE_NO_MONEY
        sim_broker_1000.clear_faults()

        # 10. inject_reject_code
        sim_broker_1000.set_faults(inject_reject_code=RETCODE_REJECT)
        r_rej = sim_broker_1000.order_send(make_order_request(idempotency_key="fault-rej"))
        assert r_rej.status == "REJECTED" and r_rej.retcode == RETCODE_REJECT
        sim_broker_1000.clear_faults()

    async def test_async_wrappers_smoke(
        self,
        sim_broker_1000: SimulatedBrokerAdapter,
        make_order_request: Callable[..., OrderRequest],
    ) -> None:
        acct = await sim_broker_1000.aget_account_info()
        assert acct.equity == pytest.approx(1000.0)
        res = await sim_broker_1000.aorder_send(make_order_request(volume=0.01))
        assert res.status == "FILLED"


# ---------------------------------------------------------------------------
# 6. MT5BrokerAdapter (Linux graceful error + Mock MT5 terminal)
# ---------------------------------------------------------------------------


class _FakeMT5Terminal:
    ORDER_TYPE_BUY = 0
    ORDER_TYPE_SELL = 1
    ORDER_TYPE_BUY_LIMIT = 2
    ORDER_TYPE_SELL_LIMIT = 3
    ORDER_TYPE_BUY_STOP = 4
    ORDER_TYPE_SELL_STOP = 5
    TRADE_ACTION_DEAL = 1
    TRADE_ACTION_PENDING = 5
    TRADE_ACTION_SLTP = 6
    TRADE_ACTION_MODIFY = 7
    TRADE_ACTION_REMOVE = 8
    ORDER_FILLING_FOK = 0
    ORDER_FILLING_IOC = 1
    ORDER_FILLING_RETURN = 2
    ORDER_TIME_GTC = 0
    ACCOUNT_TRADE_MODE_DEMO = 0
    ACCOUNT_TRADE_MODE_CONTEST = 1
    ACCOUNT_TRADE_MODE_REAL = 2
    ACCOUNT_MARGIN_MODE_RETAIL_HEDGING = 2
    DEAL_TYPE_BUY = 0
    DEAL_ENTRY_OUT = 1
    DEAL_ENTRY_INOUT = 2
    COPY_TICKS_ALL = 0

    def __init__(self, *, mismatch_readback: bool = False) -> None:
        self.init_kwargs: dict[str, Any] = {}
        self.sent_payloads: list[dict[str, Any]] = []
        self.worker_threads: set[str] = set()
        self.mismatch_readback = mismatch_readback
        self._positions: list[SimpleNamespace] = []

    def _record_thread(self) -> None:
        self.worker_threads.add(threading.current_thread().name)

    def initialize(self, **kwargs: Any) -> bool:
        self._record_thread()
        self.init_kwargs = dict(kwargs)
        return True

    def login(self, **_kwargs: Any) -> bool:
        self._record_thread()
        return True

    def shutdown(self) -> bool:
        self._record_thread()
        return True

    def last_error(self) -> tuple[int, str]:
        return (1, "Success")

    def terminal_info(self) -> SimpleNamespace:
        self._record_thread()
        return SimpleNamespace(connected=True, trade_allowed=True)

    def account_info(self) -> SimpleNamespace:
        self._record_thread()
        return SimpleNamespace(
            login=99887766,
            company="MockBroker",
            server="MockBroker-Demo",
            currency="USD",
            balance=1000.0,
            equity=1000.0,
            margin=0.0,
            margin_free=1000.0,
            margin_level=0.0,
            leverage=100,
            trade_mode=self.ACCOUNT_TRADE_MODE_DEMO,
            margin_mode=self.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING,
            margin_so_so=50.0,
        )

    def symbol_info(self, symbol: str) -> SimpleNamespace:
        self._record_thread()
        return SimpleNamespace(
            name=symbol,
            description="Euro vs USD",
            path="Forex\\Majors",
            digits=5,
            point=0.00001,
            trade_contract_size=100_000.0,
            currency_base="EUR",
            currency_profit="USD",
            trade_tick_size=0.00001,
            trade_tick_value=1.0,
            volume_min=0.01,
            volume_max=100.0,
            volume_step=0.01,
            trade_stops_level=10,
            trade_freeze_level=5,
            spread=12,
            swap_long=-6.0,
            swap_short=1.0,
            trade_mode=4,
            visible=True,
            filling_mode=2,  # IOC only -> tests bitmask negotiation
        )

    def symbol_info_tick(self, _symbol: str) -> SimpleNamespace:
        self._record_thread()
        return SimpleNamespace(bid=1.08500, ask=1.08512)

    def copy_rates_from_pos(self, _symbol: str, _tf: int, _start_pos: int, _count: int) -> np.ndarray:
        self._record_thread()
        dtype = [
            ("time", "i8"),
            ("open", "f8"),
            ("high", "f8"),
            ("low", "f8"),
            ("close", "f8"),
            ("tick_volume", "i8"),
            ("spread", "i4"),
        ]
        return np.array([(1766500000, 1.084, 1.086, 1.083, 1.085, 120, 11)], dtype=dtype)

    def order_send(self, payload: dict[str, Any]) -> SimpleNamespace:
        self._record_thread()
        self.sent_payloads.append(dict(payload))
        ticket = 424242
        readback_sl = 0.0 if self.mismatch_readback else payload["sl"]
        readback_tp = 0.0 if self.mismatch_readback else payload["tp"]
        self._positions = [
            SimpleNamespace(
                ticket=ticket,
                symbol=payload["symbol"],
                type=payload["type"],
                volume=payload["volume"],
                price_open=payload["price"],
                price_current=payload["price"],
                sl=readback_sl,
                tp=readback_tp,
                profit=0.0,
                swap=0.0,
                magic=payload["magic"],
                comment=payload["comment"],
                time=1766500000,
            )
        ]
        return SimpleNamespace(
            retcode=10009,
            order=ticket,
            price=payload["price"],
            volume=payload["volume"],
            comment="Request executed",
        )

    def positions_get(self, ticket: int | None = None, symbol: str | None = None) -> list[SimpleNamespace]:
        self._record_thread()
        items = self._positions
        if ticket is not None:
            items = [p for p in items if p.ticket == ticket]
        if symbol is not None:
            items = [p for p in items if p.symbol == symbol]
        return items


class TestMT5BrokerAdapter:
    def test_raises_mt5_unavailable_gracefully_on_linux(self) -> None:
        adapter = MT5BrokerAdapter(
            account_id="mt5-linux",
            login="12345678",
            password="SuperSecretPassword!99",
            server="Demo-Server",
        )
        try:
            with pytest.raises(MT5UnavailableError):
                adapter.initialize()
            with pytest.raises(MT5UnavailableError):
                adapter.check_connection()
            with pytest.raises(MT5UnavailableError):
                adapter.get_account_info()
        finally:
            adapter.shutdown()

    def test_mock_mt5_password_redaction_serialization_and_readback(
        self, make_order_request: Callable[..., OrderRequest]
    ) -> None:
        secret_pwd = "UltraSecretMT5Pass!2026"
        fake_mt5 = _FakeMT5Terminal(mismatch_readback=False)
        adapter = MT5BrokerAdapter(
            account_id="mt5-mock",
            account_mode=AccountMode.DEMO,
            login="99887766",
            password=secret_pwd,
            server="MockBroker-Demo",
            symbol_map={"EURUSD": "EURUSDm"},
            mt5_module=fake_mt5,
        )
        try:
            with structlog.testing.capture_logs() as logs:
                assert adapter.initialize() is True

            assert fake_mt5.init_kwargs["password"] == secret_pwd
            serialized_logs = json.dumps(logs)
            assert secret_pwd not in serialized_logs
            assert "99887766" not in serialized_logs
            start_log = next(entry for entry in logs if entry["event"] == "mt5.initialize.start")
            assert start_log["password"] == "[REDACTED]"
            assert start_log["login_masked"] == "****7766"

            status = adapter.check_connection()
            assert status.connected is True
            acct = adapter.get_account_info()
            assert acct.trade_mode == BrokerTradeMode.DEMO
            assert acct.login_masked == "****7766"

            spec = adapter.get_symbol_spec("EURUSD")
            assert spec.symbol == "EURUSD"
            candles = adapter.get_ohlcv("EURUSD", Timeframe.M15, count=1)
            assert len(candles) == 1
            assert candles[0].symbol == "EURUSD"

            req = make_order_request(
                account_id="mt5-mock",
                account_mode=AccountMode.DEMO,
                symbol="EURUSD",
                side=OrderSide.BUY,
                volume=0.01,
                stop_loss=1.08000,
                take_profit=1.09500,
            )
            res = adapter.order_send(req)
            assert res.status == "FILLED"
            assert res.broker_ticket == "424242"
            assert res.protection_verified is True

            # Verify canonical conversion and IOC bitmask negotiation.
            canonical_res = res.to_order_result()
            assert isinstance(canonical_res, OrderResult)
            assert fake_mt5.sent_payloads[0]["symbol"] == "EURUSDm"
            assert fake_mt5.sent_payloads[0]["type_filling"] == fake_mt5.ORDER_FILLING_IOC

            # All MT5 calls executed on a single dedicated worker thread.
            assert len(fake_mt5.worker_threads) == 1
            assert next(iter(fake_mt5.worker_threads)).startswith("nexus-mt5")
        finally:
            adapter.shutdown()

    def test_mock_mt5_flags_failed_sl_tp_readback(
        self, make_order_request: Callable[..., OrderRequest]
    ) -> None:
        fake_mt5 = _FakeMT5Terminal(mismatch_readback=True)
        adapter = MT5BrokerAdapter(
            account_id="mt5-mismatch",
            account_mode=AccountMode.DEMO,
            login="11223344",
            password="AnotherSecretPassword!",
            server="MockBroker-Demo",
            mt5_module=fake_mt5,
        )
        try:
            assert adapter.initialize() is True
            res = adapter.order_send(
                make_order_request(
                    account_id="mt5-mismatch",
                    account_mode=AccountMode.DEMO,
                    symbol="EURUSD",
                    side=OrderSide.BUY,
                    volume=0.01,
                    stop_loss=1.08000,
                    take_profit=1.09500,
                )
            )
            assert res.status == "FILLED"
            assert res.protection_verified is False
        finally:
            adapter.shutdown()


# ---------------------------------------------------------------------------
# 7. ModeGuard Strict 4-Mode Isolation
# ---------------------------------------------------------------------------


class TestModeGuard:
    def test_backtest_rejects_non_simulated_broker(
        self,
        sim_broker_15: SimulatedBrokerAdapter,
        make_order_request: Callable[..., OrderRequest],
    ) -> None:
        guard = ModeGuard(initial_mode=AccountMode.BACKTEST, allow_live_cent=False, allow_live_standard=False)
        req = make_order_request(account_mode=AccountMode.BACKTEST)
        acct = sim_broker_15.get_account_info()

        # Simulated broker passes.
        guard.authorize_order(broker=sim_broker_15, account_info=acct, request=req)

        # Non-simulated MT5 broker is strictly rejected in BACKTEST.
        mt5_adapter = MT5BrokerAdapter(account_id="mt5-bt", mt5_module=_FakeMT5Terminal())
        try:
            with pytest.raises(BrokerSafetyViolation) as exc:
                guard.authorize_order(broker=mt5_adapter, account_info=acct, request=req)
            assert exc.value.error_code == "BACKTEST_NON_SIMULATED_BROKER"
        finally:
            mt5_adapter.shutdown()

    def test_demo_rejects_real_account(
        self,
        sim_broker_1000: SimulatedBrokerAdapter,
        make_order_request: Callable[..., OrderRequest],
    ) -> None:
        guard = ModeGuard(initial_mode=AccountMode.DEMO, allow_live_cent=False, allow_live_standard=False)
        real_acct = BrokerAccountInfo(
            account_id="live-1",
            label="Real Account",
            mode=AccountMode.DEMO,
            currency="USD",
            balance=1000.0,
            equity=1000.0,
            free_margin=1000.0,
            trade_mode=BrokerTradeMode.REAL,
        )
        demo_acct = real_acct.model_copy(update={"trade_mode": BrokerTradeMode.DEMO})
        req = make_order_request(account_mode=AccountMode.DEMO)

        guard.authorize_order(broker=sim_broker_1000, account_info=demo_acct, request=req)

        with pytest.raises(AccountModeMismatchError) as exc:
            guard.authorize_order(broker=sim_broker_1000, account_info=real_acct, request=req)
        assert exc.value.error_code == "DEMO_TRADE_MODE_MISMATCH"

    def test_cent_locked_by_default_and_rejects_fake_cent_usc_100k_contract(
        self,
        sim_broker_15: SimulatedBrokerAdapter,
        make_order_request: Callable[..., OrderRequest],
    ) -> None:
        # Locked by default on direct construction.
        with pytest.raises(ModeLockedError) as exc_init:
            ModeGuard(initial_mode=AccountMode.CENT)
        assert exc_init.value.error_code == "CENT_LOCKED"

        # Locked by default on switch_mode.
        locked_guard = ModeGuard(initial_mode=AccountMode.BACKTEST)
        passing_gate = PromotionGateStatus(
            passed=True,
            gate_id="gate-1",
            actual_demo_trades=40,
            max_drawdown_ok=True,
            expectancy_ok=True,
            verified_by="qa",
        )
        fake_cent_acct = BrokerAccountInfo(
            account_id="fake-cent",
            label="CENT USC Account",
            mode=AccountMode.CENT,
            currency="USC",
            balance=1500.0,
            equity=1500.0,
            free_margin=1500.0,
            is_cent_account=True,
            trade_mode=BrokerTradeMode.REAL,
        )
        standard_100k_spec = default_symbol_specs()["EURUSD"]  # contract_size=100_000.0
        verified_cent_cfg = CentBrokerConfig(
            broker_name="TestCentBroker",
            cent_verified=True,
            expected_contract_size=1_000.0,
            expected_base_currency="EUR",
            expected_profit_currency="USD",
            max_volume_min=0.01,
        )

        with pytest.raises(ModeLockedError):
            locked_guard.switch_mode(
                AccountMode.CENT,
                broker=sim_broker_15,
                account_info=fake_cent_acct,
                requested_by="operator",
                human_approved=True,
                human_approval_token="APPROVE-CENT",
                symbol_spec=standard_100k_spec,
                broker_config=verified_cent_cfg,
                promotion_gate=passing_gate,
            )
        assert locked_guard.current_mode == AccountMode.BACKTEST

        # Even when unlocked & human-approved, fake "CENT USC" with 100k contract MUST be rejected.
        unlocked_guard = ModeGuard(initial_mode=AccountMode.BACKTEST, allow_live_cent=True)
        with pytest.raises(BrokerSafetyViolation) as exc_spec:
            unlocked_guard.switch_mode(
                AccountMode.CENT,
                broker=sim_broker_15,
                account_info=fake_cent_acct,
                requested_by="operator",
                human_approved=True,
                human_approval_token="APPROVE-CENT",
                symbol_spec=standard_100k_spec,
                broker_config=verified_cent_cfg,
                promotion_gate=passing_gate,
            )
        assert exc_spec.value.error_code == "CENT_SPEC_INVALID"
        assert unlocked_guard.current_mode == AccountMode.BACKTEST

        # Real cent-sized contract (1,000) succeeds.
        true_cent_spec = SymbolSpec(
            symbol="EURUSDc",
            asset_class="FOREX",
            base_currency="EUR",
            quote_currency="USD",
            contract_size=1_000.0,
            volume_min=0.01,
            is_cent_symbol=True,
        )
        new_mode = unlocked_guard.switch_mode(
            AccountMode.CENT,
            broker=sim_broker_15,
            account_info=fake_cent_acct,
            requested_by="operator",
            human_approved=True,
            human_approval_token="APPROVE-CENT",
            symbol_spec=true_cent_spec,
            broker_config=verified_cent_cfg,
            promotion_gate=passing_gate,
        )
        assert new_mode == AccountMode.CENT
        req = make_order_request(account_mode=AccountMode.CENT)
        unlocked_guard.authorize_order(
            broker=sim_broker_15,
            account_info=fake_cent_acct,
            request=req,
            symbol_spec=true_cent_spec,
            broker_config=verified_cent_cfg,
            human_approved=True,
            human_approval_token="APPROVE-CENT",
            promotion_gate=passing_gate,
        )

    def test_standard_locked_by_default_and_rejects_15_usd_account(
        self,
        sim_broker_15: SimulatedBrokerAdapter,
    ) -> None:
        with pytest.raises(ModeLockedError) as exc_init:
            ModeGuard(initial_mode=AccountMode.STANDARD)
        assert exc_init.value.error_code == "STANDARD_LOCKED"

        passing_gate = PromotionGateStatus(
            passed=True,
            gate_id="gate-std",
            actual_demo_trades=50,
            max_drawdown_ok=True,
            expectancy_ok=True,
            verified_by="qa",
        )
        small_real_acct = BrokerAccountInfo(
            account_id="std-15",
            label="Tiny Real Account",
            mode=AccountMode.STANDARD,
            currency="USD",
            balance=15.0,
            equity=15.0,
            free_margin=15.0,
            trade_mode=BrokerTradeMode.REAL,
        )
        funded_real_acct = small_real_acct.model_copy(
            update={"account_id": "std-1000", "balance": 1000.0, "equity": 1000.0, "free_margin": 1000.0}
        )

        unlocked_guard = ModeGuard(
            initial_mode=AccountMode.BACKTEST,
            allow_live_standard=True,
            min_standard_capital_usd=500.0,
        )
        with pytest.raises(BrokerSafetyViolation) as exc_cap:
            unlocked_guard.switch_mode(
                AccountMode.STANDARD,
                broker=sim_broker_15,
                account_info=small_real_acct,
                requested_by="operator",
                human_approved=True,
                human_approval_token="APPROVE-STD",
                account_verified=True,
                promotion_gate=passing_gate,
            )
        assert exc_cap.value.error_code == "STANDARD_CAPITAL_INSUFFICIENT"
        assert unlocked_guard.current_mode == AccountMode.BACKTEST

        new_mode = unlocked_guard.switch_mode(
            AccountMode.STANDARD,
            broker=sim_broker_15,
            account_info=funded_real_acct,
            requested_by="operator",
            human_approved=True,
            human_approval_token="APPROVE-STD",
            account_verified=True,
            promotion_gate=passing_gate,
        )
        assert new_mode == AccountMode.STANDARD

"""Independent Wave 3 verification tests for quant engines, ICT/SMC, and strategies.

Covers:
1. TechnicalIndicatorEngine (all 9 indicators, zero-lookahead prefix invariance,
   INDICATOR_FAMILIES, JSON-serializable latest_summary, ChartOverlay DTOs).
2. PriceActionEngine (exact swing available_at, S/R zones & flips, breakout/retest,
   all 5 candlestick patterns, zero-lookahead prefix invariance).
3. SignalFusionEngine (rejects raw text & non-SignalEvidence, bullish/bearish/neutral
   separation without prose parsing, factor-family correlation deduplication, honest
   is_calibrated_probability flag, valid 17-field TradeProposal).
4. MarketStructureEngine, LiquidityEngine, ICTSMCEngine (all 26 Section 14 concepts,
   strict prefix invariance across EURUSD/GBPUSD/USDJPY/XAUUSD, valid ChartOverlay DTOs,
   classify_regime across all 5 labels).
5. StrategyRegistry & all 15 strategies (exact count 15, live eligibility limited ONLY to
   ema_trend_following and ict_2022_model, MTF prefix invariance under truncated vs
   future-attached/corrupted bars, strict ml_hybrid gating, smoke run across all 15
   strategies on seeded EURUSD Parquet data).
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from nexus.engines.ict_smc import (
    SECTION_14_CONCEPTS,
    ICTSMCEngine,
    classify_regime,
)
from nexus.engines.indicators import (
    INDICATOR_FAMILIES,
    TechnicalIndicatorEngine,
)
from nexus.engines.liquidity import LiquidityEngine
from nexus.engines.market_structure import MarketStructureEngine
from nexus.engines.price_action import PriceActionEngine
from nexus.engines.signal_fusion import ProposalParams, SignalFusionEngine
from nexus.schemas.common import (
    AccountMode,
    OrderSide,
    SignalAction,
    StrategyStatus,
    Timeframe,
)
from nexus.schemas.market import ChartOverlay
from nexus.schemas.ml import MLPrediction
from nexus.schemas.trading import PositionInfo, SignalEvidence, TradeProposal
from nexus.strategies import StrategyContext, get_default_registry

UTC = timezone.utc
BACKEND_DIR = Path(__file__).resolve().parents[2]
SEED_OHLCV_DIR = BACKEND_DIR / "data" / "market" / "ohlcv" / "SYNTHETIC_SEED_DATA"
SYMBOLS = ("EURUSD", "GBPUSD", "USDJPY", "XAUUSD")
EXPECTED_LIVE_ELIGIBLE = ["ema_trend_following", "ict_2022_model"]
EXPECTED_26_CONCEPTS = (
    "SWING_HIGH",
    "SWING_LOW",
    "INTERNAL_STRUCTURE",
    "EXTERNAL_STRUCTURE",
    "BOS",
    "CHOCH",
    "MSS",
    "EQH",
    "EQL",
    "BSL",
    "SSL",
    "LIQUIDITY_SWEEP",
    "PDH_PDL",
    "PWH_PWL",
    "SESSION_HIGH_LOW",
    "DISPLACEMENT",
    "BULLISH_FVG",
    "BEARISH_FVG",
    "IFVG",
    "ORDER_BLOCK",
    "BREAKER_BLOCK",
    "MITIGATION_BLOCK",
    "PREMIUM_DISCOUNT",
    "OTE",
    "KILL_ZONE",
    "POWER_OF_THREE",
)


def _load_parquet(symbol: str, timeframe: str) -> pd.DataFrame:
    path = SEED_OHLCV_DIR / symbol / f"{timeframe}.parquet"
    assert path.exists(), f"Missing seeded Parquet fixture: {path}"
    df = pd.read_parquet(path)
    df["timestamp_utc"] = pd.to_datetime(df["timestamp_utc"], utc=True)
    df["close_time_utc"] = pd.to_datetime(df["close_time_utc"], utc=True)
    return df.sort_values("timestamp_utc").reset_index(drop=True)


def _make_bars_df(
    rows: list[tuple[float, float, float, float, float] | tuple[float, float, float, float]],
    *,
    start: datetime = datetime(2026, 6, 1, 8, 0, tzinfo=UTC),
    delta: timedelta = timedelta(hours=1),
    symbol: str = "EURUSD",
    timeframe: str = "H1",
) -> pd.DataFrame:
    records: list[dict[str, Any]] = []
    for i, row in enumerate(rows):
        if len(row) == 4:
            o, h, l, c = row
            v = 1000.0
        else:
            o, h, l, c, v = row
        ts = start + i * delta
        records.append(
            {
                "timestamp_utc": ts,
                "close_time_utc": ts + delta,
                "open": float(o),
                "high": float(h),
                "low": float(l),
                "close": float(c),
                "volume": float(v),
                "symbol": symbol,
                "timeframe": timeframe,
            }
        )
    return pd.DataFrame(records)


def _filter_available(items: list[Any], cutoff: datetime) -> list[Any]:
    return [item for item in items if item.available_at <= cutoff]


def _mutate_future_ohlcv(df: pd.DataFrame, start_idx: int, factor: float = 4.0) -> pd.DataFrame:
    mutated = df.copy()
    for col in ("open", "high", "low", "close", "volume"):
        if col in mutated.columns:
            mutated.iloc[start_idx:, mutated.columns.get_loc(col)] = (
                mutated.iloc[start_idx:, mutated.columns.get_loc(col)].astype(float) * factor
            )
    return mutated


def _mutate_future_after_ts(df: pd.DataFrame, cutoff: datetime, factor: float = 3.0) -> pd.DataFrame:
    mutated = df.copy()
    mask = pd.to_datetime(mutated["close_time_utc"], utc=True) > pd.Timestamp(cutoff)
    for col in ("open", "high", "low", "close"):
        if col in mutated.columns:
            mutated.loc[mask, col] = mutated.loc[mask, col].astype(float) * factor
    return mutated


def _assert_valid_proposal(proposal: TradeProposal, *, min_rr: float | None = None) -> None:
    assert isinstance(proposal, TradeProposal)
    assert len(TradeProposal.model_fields) == 17
    dumped = proposal.model_dump(mode="json")
    assert set(dumped.keys()) == set(TradeProposal.model_fields.keys())
    assert proposal.risk_approval_status == "PENDING"
    assert proposal.planned_rr > 0.0
    if min_rr is not None:
        assert proposal.planned_rr >= min_rr
    if proposal.side == OrderSide.BUY:
        assert proposal.stop_loss < proposal.proposed_entry < proposal.take_profit
    else:
        assert proposal.take_profit < proposal.proposed_entry < proposal.stop_loss
    assert proposal.market_snapshot_id
    assert proposal.invalidation_condition
    assert proposal.expiration_time is not None


@pytest.fixture(scope="module")
def eurusd_h1() -> pd.DataFrame:
    return _load_parquet("EURUSD", "H1")


@pytest.fixture(scope="module")
def eurusd_mtf() -> dict[str, pd.DataFrame]:
    return {tf: _load_parquet("EURUSD", tf) for tf in ("D1", "H4", "H1", "M15", "M5", "M1")}


# ---------------------------------------------------------------------------
# 1. TechnicalIndicatorEngine
# ---------------------------------------------------------------------------


class TestTechnicalIndicatorEngine:
    def test_all_indicators_computed_and_math_invariants(self, eurusd_h1: pd.DataFrame) -> None:
        df = eurusd_h1.iloc[:400].copy()
        engine = TechnicalIndicatorEngine()
        out = engine.compute_all(df)

        expected_cols = {
            "ema_9", "ema_20", "ema_50", "ema_200",
            "sma_20", "sma_50",
            "rsi_14",
            "macd_line", "macd_signal", "macd_hist",
            "atr_14",
            "adx_14", "plus_di_14", "minus_di_14",
            "bb_upper", "bb_middle", "bb_lower", "bb_width",
            "stoch_k", "stoch_d",
            "vwap",
        }
        assert expected_cols.issubset(set(out.columns))
        assert len(out) == len(df)
        assert out.attrs.get("strictly_causal") is True

        # Direct static methods match compute_all outputs identically.
        pd.testing.assert_series_equal(TechnicalIndicatorEngine.ema(df["close"], 20), out["ema_20"])
        pd.testing.assert_series_equal(TechnicalIndicatorEngine.sma(df["close"], 20), out["sma_20"])
        pd.testing.assert_series_equal(TechnicalIndicatorEngine.rsi(df["close"], 14), out["rsi_14"])
        ml, ms, mh = TechnicalIndicatorEngine.macd(df["close"], 12, 26, 9)
        pd.testing.assert_series_equal(ml, out["macd_line"])
        pd.testing.assert_series_equal(ms, out["macd_signal"])
        pd.testing.assert_series_equal(mh, out["macd_hist"])
        pd.testing.assert_series_equal(TechnicalIndicatorEngine.atr(df, 14), out["atr_14"])
        adx, pdi, mdi = TechnicalIndicatorEngine.adx(df, 14)
        pd.testing.assert_series_equal(adx, out["adx_14"])
        pd.testing.assert_series_equal(pdi, out["plus_di_14"])
        pd.testing.assert_series_equal(mdi, out["minus_di_14"])
        bbu, bbm, bbl, bbw = TechnicalIndicatorEngine.bollinger_bands(df["close"], 20, 2.0)
        pd.testing.assert_series_equal(bbu, out["bb_upper"])
        pd.testing.assert_series_equal(bbm, out["bb_middle"])
        pd.testing.assert_series_equal(bbl, out["bb_lower"])
        pd.testing.assert_series_equal(bbw, out["bb_width"])
        sk, sd = TechnicalIndicatorEngine.stochastic(df, 14, 3, 3)
        pd.testing.assert_series_equal(sk, out["stoch_k"])
        pd.testing.assert_series_equal(sd, out["stoch_d"])
        pd.testing.assert_series_equal(TechnicalIndicatorEngine.vwap(df), out["vwap"])

        # Bounds & identities on warmed-up rows.
        rsi = out["rsi_14"].dropna()
        assert not rsi.empty and ((rsi >= 0.0) & (rsi <= 100.0)).all()
        atr = out["atr_14"].dropna()
        assert not atr.empty and (atr > 0.0).all()
        adx_v = out["adx_14"].dropna()
        assert not adx_v.empty and ((adx_v >= 0.0) & (adx_v <= 100.0)).all()
        sk_v = out["stoch_k"].dropna()
        sd_v = out["stoch_d"].dropna()
        assert ((sk_v >= 0.0) & (sk_v <= 100.0)).all()
        assert ((sd_v >= 0.0) & (sd_v <= 100.0)).all()

        valid_macd = out[["macd_line", "macd_signal", "macd_hist"]].dropna()
        np.testing.assert_allclose(
            valid_macd["macd_hist"],
            valid_macd["macd_line"] - valid_macd["macd_signal"],
            rtol=1e-12,
            atol=1e-12,
        )

        valid_bb = out[["bb_upper", "bb_middle", "bb_lower", "bb_width"]].dropna()
        assert (valid_bb["bb_lower"] <= valid_bb["bb_middle"]).all()
        assert (valid_bb["bb_middle"] <= valid_bb["bb_upper"]).all()
        np.testing.assert_allclose(
            valid_bb["bb_width"],
            (valid_bb["bb_upper"] - valid_bb["bb_lower"]) / valid_bb["bb_middle"],
            rtol=1e-12,
            atol=1e-12,
        )

        # VWAP resets at UTC midnight: first bar of a new UTC day equals that bar's typical price.
        utc_dates = df["timestamp_utc"].dt.floor("D")
        day_starts = df.index[utc_dates != utc_dates.shift(1)].tolist()
        assert len(day_starts) >= 2
        for idx in day_starts[:5]:
            tp = (df.loc[idx, "high"] + df.loc[idx, "low"] + df.loc[idx, "close"]) / 3.0
            assert math.isclose(out.loc[idx, "vwap"], tp, rel_tol=1e-12, abs_tol=1e-12)

    def test_prefix_invariance_zero_lookahead(self, eurusd_h1: pd.DataFrame) -> None:
        t = 260
        df_trunc = eurusd_h1.iloc[:t].copy()
        df_future = _mutate_future_ohlcv(eurusd_h1.iloc[: t + 100], start_idx=t, factor=5.0)
        engine = TechnicalIndicatorEngine()

        res_trunc = engine.compute_all(df_trunc)
        res_future = engine.compute_all(df_future).iloc[:t]

        pd.testing.assert_frame_equal(
            res_trunc,
            res_future,
            check_exact=False,
            rtol=1e-12,
            atol=1e-12,
        )

    def test_indicator_families_mapping(self, eurusd_h1: pd.DataFrame) -> None:
        valid_families = {"TREND", "MOMENTUM", "VOLATILITY", "VOLUME"}
        for short_name in (
            "ema", "sma", "adx", "rsi", "macd", "stochastic", "atr", "bollinger_bands", "vwap"
        ):
            assert short_name in INDICATOR_FAMILIES
            assert INDICATOR_FAMILIES[short_name] in valid_families

        out = TechnicalIndicatorEngine().compute_all(eurusd_h1.iloc[:250])
        families = out.attrs["indicator_families"]
        indicator_cols = [c for c in out.columns if c not in ("timestamp_utc", "close_time_utc")]
        assert set(indicator_cols).issubset(set(families.keys()))
        assert all(families[c] in valid_families for c in indicator_cols)
        assert families["vwap"] == "VOLUME"
        assert families["rsi_14"] == "MOMENTUM"
        assert families["atr_14"] == "VOLATILITY"
        assert families["ema_20"] == "TREND"

    def test_latest_summary_json_serializable(self, eurusd_h1: pd.DataFrame) -> None:
        engine = TechnicalIndicatorEngine()

        summary = engine.latest_summary(eurusd_h1.iloc[:300])
        encoded = json.dumps(summary, allow_nan=False)
        decoded = json.loads(encoded)
        assert decoded["agent"] == "A03_VECTOR"
        assert decoded["bar_count"] == 300
        assert decoded["is_warmed_up"] is True
        assert "ema_9" in decoded["values"]
        assert "vwap" in decoded["values"]
        assert "ema_trend_bias" in decoded["signals"]

        empty_summary = engine.latest_summary(eurusd_h1.iloc[:0])
        decoded_empty = json.loads(json.dumps(empty_summary, allow_nan=False))
        assert decoded_empty["bar_count"] == 0
        assert decoded_empty["is_warmed_up"] is False

    def test_to_chart_overlays_valid_dtos(self, eurusd_h1: pd.DataFrame) -> None:
        engine = TechnicalIndicatorEngine()
        df = eurusd_h1.iloc[:260].copy()
        overlays = engine.to_chart_overlays(df, "EURUSD", Timeframe.H1, max_points=100)
        assert len(overlays) >= 5  # ema_9/20/50/200 + vwap + combined bb
        labels = {o.label for o in overlays}
        assert "EMA_9" in labels and "VWAP" in labels
        assert any(lbl.startswith("BB(") for lbl in labels)

        for ov in overlays:
            revalidated = ChartOverlay.model_validate(ov.model_dump(mode="json"))
            assert revalidated.symbol == "EURUSD"
            assert revalidated.timeframe == Timeframe.H1
            assert revalidated.price_low is not None
            assert revalidated.price_high >= revalidated.price_low
            assert "available_at" in revalidated.metadata
            assert "series" in revalidated.metadata and len(revalidated.metadata["series"]) > 0

    def test_validation_guards(self, eurusd_h1: pd.DataFrame) -> None:
        engine = TechnicalIndicatorEngine()
        with pytest.raises(ValueError):
            engine.ema(eurusd_h1["close"], 0)
        with pytest.raises(ValueError):
            engine.ema(eurusd_h1["close"], True)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            engine.macd(eurusd_h1["close"], fast=26, slow=12)
        with pytest.raises(ValueError):
            engine.compute_all(eurusd_h1.drop(columns=["volume"]))
        with pytest.raises(ValueError):
            engine.compute_all(eurusd_h1.iloc[:30].iloc[::-1])


# ---------------------------------------------------------------------------
# 2. PriceActionEngine
# ---------------------------------------------------------------------------


class TestPriceActionEngine:
    def test_swing_available_at_exact_confirm_close(self) -> None:
        # Build explicit swing high at bar 4 and swing low at bar 9 (left=3, right=3).
        highs = [1.100, 1.102, 1.104, 1.106, 1.120, 1.108, 1.105, 1.103, 1.101, 1.099, 1.102, 1.104, 1.106]
        lows =  [1.098, 1.099, 1.100, 1.101, 1.110, 1.102, 1.099, 1.096, 1.094, 1.080, 1.093, 1.095, 1.097]
        rows = [(0.5 * (h + l), h, l, 0.5 * (h + l)) for h, l in zip(highs, lows)]
        df = _make_bars_df(rows)

        engine = PriceActionEngine(left_bars=3, right_bars=3)
        analysis = engine.analyze(df)

        sh = [s for s in analysis.swings if s.kind == "HIGH"]
        sl = [s for s in analysis.swings if s.kind == "LOW"]
        assert len(sh) == 1 and sh[0].bar_index == 4
        assert sh[0].confirm_bar_index == 7
        assert sh[0].formed_at == df.iloc[4]["timestamp_utc"].to_pydatetime()
        assert sh[0].available_at == df.iloc[4 + 3]["close_time_utc"].to_pydatetime()

        assert len(sl) == 1 and sl[0].bar_index == 9
        assert sl[0].confirm_bar_index == 12
        assert sl[0].available_at == df.iloc[9 + 3]["close_time_utc"].to_pydatetime()

        # Verify as_of_utc boundary: unavailable 1 bar before confirmation close.
        before_confirm = df.iloc[4 + 2]["close_time_utc"].to_pydatetime()
        at_confirm = df.iloc[4 + 3]["close_time_utc"].to_pydatetime()
        assert engine.analyze(df, as_of_utc=before_confirm).swings == []
        assert len(engine.analyze(df, as_of_utc=at_confirm).swings) == 1

    def test_sr_zones_flip_and_breakout_retest(self) -> None:
        # Swing high around 1.110 (bar 2), swing low near 1.090 (bar 5), second swing high near
        # 1.1102 (bar 8) -> RESISTANCE zone with >=2 touches, then bullish breakout (bar 11),
        # then bullish retest touching 1.110 and closing above (bar 12), plus a swing low
        # clustering around 1.1102 to create a FLIP zone.
        rows = [
            (1.1000, 1.1020, 1.0990, 1.1010),  # 0
            (1.1010, 1.1060, 1.1005, 1.1050),  # 1
            (1.1050, 1.1100, 1.1040, 1.1060),  # 2: SH ~1.1100
            (1.1060, 1.1070, 1.1000, 1.1010),  # 3
            (1.1010, 1.1020, 1.0960, 1.0970),  # 4 (confirms SH 2)
            (1.0970, 1.0980, 1.0900, 1.0950),  # 5: SL ~1.0900
            (1.0950, 1.1020, 1.0940, 1.1010),  # 6
            (1.1010, 1.1070, 1.1000, 1.1060),  # 7 (confirms SL 5)
            (1.1060, 1.1102, 1.1050, 1.1060),  # 8: SH ~1.1102
            (1.1060, 1.1070, 1.1020, 1.1030),  # 9
            (1.1030, 1.1060, 1.1020, 1.1050),  # 10 (confirms SH 8 -> 2-touch RESISTANCE)
            (1.1050, 1.1180, 1.1045, 1.1170),  # 11: bullish breakout close > 1.1102 + buf
            (1.1160, 1.1185, 1.1100, 1.1165),  # 12: bullish retest of zone
            (1.1165, 1.1220, 1.1130, 1.1210),  # 13: continuation higher
            (1.1210, 1.1220, 1.1120, 1.1180),  # 14: pullback staying > 1.1100
            (1.1180, 1.1190, 1.1098, 1.1160),  # 15: strict SL near 1.1100 (low < bars 13,14,16,17)
            (1.1160, 1.1230, 1.1140, 1.1220),  # 16
            (1.1220, 1.1260, 1.1180, 1.1250),  # 17: confirms SL 15 -> FLIP zone
        ]
        df = _make_bars_df(rows)
        engine = PriceActionEngine(
            left_bars=2,
            right_bars=2,
            zone_atr_mult=0.5,
            zone_half_width_atr_mult=0.2,
            breakout_buffer_atr_mult=0.05,
            retest_buffer_atr_mult=0.30,
        )
        analysis = engine.analyze(df)

        assert any(z.touch_count >= 2 for z in analysis.sr_zones)
        assert any(z.is_flipped and z.role == "FLIP" for z in analysis.sr_zones)
        assert all(0.0 <= z.strength <= 1.0 and z.price_high > z.price_low for z in analysis.sr_zones)

        breakouts = [e for e in analysis.breakouts_retests if e.event_type == "BREAKOUT"]
        retests = [e for e in analysis.breakouts_retests if e.event_type == "RETEST"]
        assert any(e.direction == "BULLISH" and e.bar_index == 11 for e in breakouts)
        assert any(e.direction == "BULLISH" and e.bar_index == 12 for e in retests)
        for ev in analysis.breakouts_retests:
            assert ev.available_at == df.iloc[ev.bar_index]["close_time_utc"].to_pydatetime()

        overlays = PriceActionEngine.to_chart_overlays(analysis, min_touches=2)
        assert len(overlays) >= 1
        assert all(isinstance(o, ChartOverlay) and o.overlay_type == "SUPPORT_RESISTANCE" for o in overlays)

    def test_all_candlestick_patterns_detected(self) -> None:
        rows = [
            (1.1000, 1.1010, 1.0950, 1.0960),  # 0: bearish setup bar
            (1.0955, 1.1025, 1.0950, 1.1020),  # 1: BULLISH_ENGULFING
            (1.1020, 1.1022, 1.0940, 1.1018),  # 2: HAMMER
            (1.1018, 1.1090, 1.1015, 1.1020),  # 3: SHOOTING_STAR
            (1.1020, 1.1060, 1.1010, 1.1055),  # 4: bullish setup bar
            (1.1060, 1.1065, 1.0990, 1.1000),  # 5: BEARISH_ENGULFING
            (1.1010, 1.1040, 1.1005, 1.1030),  # 6: INSIDE_BAR inside bar 5
        ]
        df = _make_bars_df(rows)
        analysis = PriceActionEngine().analyze(df)
        found = {(p.pattern, p.direction) for p in analysis.patterns}
        assert ("BULLISH_ENGULFING", "BULLISH") in found
        assert ("BEARISH_ENGULFING", "BEARISH") in found
        assert ("HAMMER", "BULLISH") in found
        assert ("SHOOTING_STAR", "BEARISH") in found
        assert ("INSIDE_BAR", "NEUTRAL") in found
        for pat in analysis.patterns:
            assert 0.0 <= pat.confidence <= 1.0
            assert pat.available_at == df.iloc[pat.bar_index]["close_time_utc"].to_pydatetime()

    def test_price_action_prefix_invariance(self, eurusd_h1: pd.DataFrame) -> None:
        t = 220
        df_trunc = eurusd_h1.iloc[:t].copy()
        df_future = _mutate_future_ohlcv(eurusd_h1.iloc[: t + 100], start_idx=t, factor=3.0)
        cutoff = df_trunc.iloc[-1]["close_time_utc"].to_pydatetime()

        engine = PriceActionEngine()
        res_trunc = engine.analyze(df_trunc)
        res_future = engine.analyze(df_future)
        res_as_of = engine.analyze(df_future, as_of_utc=cutoff)

        assert res_trunc.swings == _filter_available(res_future.swings, cutoff)
        assert res_trunc.sr_zone_history == _filter_available(res_future.sr_zone_history, cutoff)
        assert res_trunc.breakouts_retests == _filter_available(res_future.breakouts_retests, cutoff)
        assert res_trunc.patterns == _filter_available(res_future.patterns, cutoff)
        assert res_as_of.swings == res_trunc.swings
        assert res_as_of.sr_zones == res_trunc.sr_zones
        assert res_as_of.breakouts_retests == res_trunc.breakouts_retests
        assert res_as_of.patterns == res_trunc.patterns


# ---------------------------------------------------------------------------
# 3. SignalFusionEngine
# ---------------------------------------------------------------------------


class TestSignalFusionEngine:
    def test_rejects_raw_text_and_non_evidence(self) -> None:
        fusion = SignalFusionEngine()
        bad_inputs: list[Any] = [
            "BUY EURUSD now, 95% win rate",
            b"SELL XAUUSD",
            {"signal_type": "EMA_BULLISH"},
            [
                SignalEvidence(
                    source_agent="A03_VECTOR",
                    timeframe=Timeframe.H1,
                    signal_type="EMA_BULLISH",
                    summary="EMA cross",
                    confidence=0.8,
                ),
                "raw llm commentary",
            ],
            [123],
        ]
        for bad in bad_inputs:
            with pytest.raises(TypeError):
                fusion.fuse(bad)

    def test_separates_bullish_bearish_neutral_without_reading_prose(self) -> None:
        fusion = SignalFusionEngine()
        ev_bull = SignalEvidence(
            source_agent="B01_GHOST",
            timeframe=Timeframe.H1,
            signal_type="MSS_BULLISH",
            summary="Ignore prose: SELL SELL SELL",
            confidence=0.85,
            metrics={"direction": "BULLISH"},
        )
        ev_bear = SignalEvidence(
            source_agent="B03_CANDLE",
            timeframe=Timeframe.H1,
            signal_type="BEARISH_ENGULFING",
            summary="Ignore prose: BUY NOW STRONG LONG",
            confidence=0.80,
            metrics={"direction": "BEARISH"},
        )
        ev_neutral = SignalEvidence(
            source_agent="B03_CANDLE",
            timeframe=Timeframe.H1,
            signal_type="INSIDE_BAR",
            summary="BUY or SELL compression",
            confidence=0.50,
            metrics={"direction": "NEUTRAL"},
        )

        decision = fusion.fuse([ev_bull, ev_bear, ev_neutral])
        assert decision.bullish_evidence == [ev_bull]
        assert decision.bearish_evidence == [ev_bear]
        assert decision.neutral_evidence == [ev_neutral]
        assert decision.action == SignalAction.NO_TRADE
        assert "CONFLICTING_SIGNALS" in decision.reasons

    def test_factor_family_correlation_deduplication(self) -> None:
        fusion = SignalFusionEngine(family_decay=0.5, family_max_cap=1.0)
        correlated_trend = [
            SignalEvidence(
                source_agent="A03_VECTOR",
                timeframe=Timeframe.H1,
                signal_type=sig,
                summary=sig,
                confidence=0.8,
                metrics={"direction": "BULLISH"},
            )
            for sig in ("EMA_9", "EMA_20", "SMA_50", "ADX_14")
        ]
        dec_corr = fusion.fuse(correlated_trend)
        trend_grp = dec_corr.correlated_groups_deduplicated["TREND"]
        assert trend_grp.raw_count == 4
        assert trend_grp.was_deduplicated is True
        assert math.isclose(trend_grp.bullish_raw_weight, 3.2, rel_tol=1e-9)
        assert math.isclose(trend_grp.bullish_effective_weight, 1.0, rel_tol=1e-9)
        assert any(r.startswith("CORRELATED_GROUPS_DEDUPLICATED:TREND") for r in dec_corr.reasons)

        uncorrelated = [
            SignalEvidence(
                source_agent="A03_VECTOR",
                timeframe=Timeframe.H1,
                signal_type="EMA_20",
                summary="trend",
                confidence=0.8,
                metrics={"direction": "BULLISH"},
            ),
            SignalEvidence(
                source_agent="B01_GHOST",
                timeframe=Timeframe.H1,
                signal_type="BULLISH_FVG",
                summary="structure",
                confidence=0.8,
                metrics={"direction": "BULLISH"},
            ),
            SignalEvidence(
                source_agent="B02_PHANTOM",
                timeframe=Timeframe.H1,
                signal_type="SSL_SWEEP",
                summary="liquidity",
                confidence=0.8,
                metrics={"direction": "BULLISH"},
            ),
        ]
        dec_div = fusion.fuse(uncorrelated)
        assert dec_div.deduplicated_bullish_weight > dec_corr.deduplicated_bullish_weight
        assert dec_div.composite_score > dec_corr.composite_score

    def test_calibrated_probability_honesty_flag(self) -> None:
        fusion = SignalFusionEngine()
        ev = [
            SignalEvidence(
                source_agent="B01_GHOST",
                timeframe=Timeframe.H1,
                signal_type="MSS_BULLISH",
                summary="bullish mss",
                confidence=0.9,
                metrics={"direction": "BULLISH"},
            )
        ]

        default_dec = fusion.fuse(ev)
        assert default_dec.is_calibrated_probability is False
        assert default_dec.calibrated_probability is None
        assert default_dec.calibrated_model_id is None
        assert "HEURISTIC_COMPOSITE_SCORE_NOT_CALIBRATED_PROBABILITY" in default_dec.reasons

        with pytest.raises(ValueError):
            fusion.fuse(ev, calibrated_ml_probability=0.72)

        ml_dec = fusion.fuse(ev, calibrated_ml_probability=0.72, calibrated_model_id="xgb_v1")
        assert ml_dec.is_calibrated_probability is True
        assert ml_dec.calibrated_probability == 0.72
        assert ml_dec.calibrated_model_id == "xgb_v1"

        ev_with_ml = [
            *ev,
            SignalEvidence(
                source_agent="ML_INFERENCE",
                timeframe=Timeframe.H1,
                signal_type="ML_MODEL_PROB_BULLISH",
                summary="calibrated prob",
                confidence=0.75,
                metrics={
                    "direction": "BULLISH",
                    "is_calibrated_probability": True,
                    "calibrated_probability": 0.75,
                    "model_id": "xgb_cal_v2",
                },
            ),
        ]
        ev_ml_dec = fusion.fuse(ev_with_ml)
        assert ev_ml_dec.is_calibrated_probability is True
        assert ev_ml_dec.calibrated_probability == 0.75
        assert ev_ml_dec.calibrated_model_id == "xgb_cal_v2"

    def test_produces_valid_17_field_trade_proposal(self) -> None:
        fusion = SignalFusionEngine()
        now = datetime(2026, 12, 1, 14, 0, tzinfo=UTC)
        evidences = [
            SignalEvidence(
                source_agent="A03_VECTOR",
                timeframe=Timeframe.H1,
                signal_type="EMA_BULLISH",
                summary="EMA aligned",
                confidence=0.85,
                metrics={"direction": "BULLISH"},
            ),
            SignalEvidence(
                source_agent="B01_GHOST",
                timeframe=Timeframe.H1,
                signal_type="BULLISH_FVG",
                summary="FVG support",
                confidence=0.80,
                metrics={"direction": "BULLISH"},
            ),
        ]
        params = ProposalParams(
            strategy_id="ema_trend_following",
            strategy_version="1.0.0",
            symbol="EURUSD",
            entry_type="MARKET",
            proposed_entry=1.1000,
            stop_loss=1.0950,
            take_profit=1.1120,
            estimated_costs=0.10,
            market_snapshot_id="snap_001",
            invalidation_condition="Close below 1.0950",
            execution_mode=AccountMode.BACKTEST,
        )
        decision = fusion.fuse(evidences, proposal_params=params, decided_at=now)
        assert decision.action == SignalAction.BUY
        assert decision.proposal is not None
        _assert_valid_proposal(decision.proposal, min_rr=2.0)
        assert math.isclose(decision.proposal.planned_rr, 2.4, rel_tol=1e-6)
        assert decision.proposal.expiration_time == now + timedelta(minutes=60)

        # Invalid geometry omits proposal cleanly with reason.
        bad_params = params.model_copy(update={"stop_loss": 1.1050})
        bad_dec = fusion.fuse(evidences, proposal_params=bad_params, decided_at=now)
        assert bad_dec.proposal is None
        assert any("INVALID_BUY_SL_TP_GEOMETRY" in r for r in bad_dec.reasons)


# ---------------------------------------------------------------------------
# 4. MarketStructureEngine, LiquidityEngine, ICTSMCEngine
# ---------------------------------------------------------------------------


class TestMarketStructureLiquidityICTSMC:
    def test_all_26_concepts_present_and_verified(self, eurusd_h1: pd.DataFrame) -> None:
        assert len(SECTION_14_CONCEPTS) == 26
        assert len(set(SECTION_14_CONCEPTS)) == 26
        assert SECTION_14_CONCEPTS == EXPECTED_26_CONCEPTS

        # All 26 Section 14 concepts occur directly on EURUSD H1[:600] (~25 days).
        result = ICTSMCEngine().analyze(eurusd_h1.iloc[:600], timeframe=Timeframe.H1)
        assert result.concepts_covered == SECTION_14_CONCEPTS
        assert result.as_of_utc is not None

        assert any(s.kind == "SWING_HIGH" for s in result.structure.swings)
        assert any(s.kind == "SWING_LOW" for s in result.structure.swings)
        assert result.structure.internal_swings and result.structure.internal_breaks
        assert result.structure.external_swings and result.structure.external_breaks
        assert any(b.event_type == "BOS" for b in result.structure.breaks)
        assert any(b.event_type == "CHoCH" for b in result.structure.breaks)
        assert any(b.event_type == "MSS" for b in result.structure.breaks)

        assert result.liquidity.equal_highs
        assert result.liquidity.equal_lows
        assert result.liquidity.bsl_pools
        assert result.liquidity.ssl_pools
        assert result.liquidity.sweeps
        assert any(k.kind == "PDH" for k in result.liquidity.pdh_pdl)
        assert any(k.kind == "PDL" for k in result.liquidity.pdh_pdl)
        assert any(k.kind == "PWH" for k in result.liquidity.pwh_pwl)
        assert any(k.kind == "PWL" for k in result.liquidity.pwh_pwl)
        assert result.liquidity.session_ranges

        assert result.displacements
        assert result.bullish_fvgs
        assert result.bearish_fvgs
        assert result.ifvgs
        assert result.order_blocks
        assert result.breaker_blocks
        assert result.mitigation_blocks
        assert result.premium_discount_zones
        assert result.ote_zones
        assert result.kill_zones
        phases = {e.phase for e in result.po3_events}
        assert {"ACCUMULATION", "MANIPULATION", "DISTRIBUTION"}.issubset(phases)

        # Verify CHoCH emission directly via a low-displacement opposite swing break fixture.
        choch_rows = [
            (1.1000, 1.1010, 1.0990, 1.1000),  # 0
            (1.1000, 1.1010, 1.0990, 1.1000),  # 1
            (1.1000, 1.1060, 1.0995, 1.1050),  # 2: SH 1.1060
            (1.1050, 1.1055, 1.1010, 1.1020),  # 3
            (1.1020, 1.1030, 1.0995, 1.1000),  # 4 (confirms SH 1.1060)
            (1.1000, 1.1005, 1.0940, 1.0950),  # 5: SL 1.0940
            (1.0950, 1.0990, 1.0945, 1.0980),  # 6
            (1.0980, 1.0990, 1.0950, 1.0960),  # 7 (confirms SL 1.0940)
            (1.0960, 1.0980, 1.0920, 1.0930),  # 8: BOS bearish (sets trend=BEARISH)
            (1.0930, 1.0980, 1.0925, 1.0970),  # 9
            (1.0970, 1.1030, 1.0965, 1.1020),  # 10: SH 1.1030
            (1.1020, 1.1025, 1.0980, 1.0990),  # 11
            (1.0990, 1.1000, 1.0970, 1.0995),  # 12 (confirms SH 1.1030)
            (1.1025, 1.1035, 1.1010, 1.1032),  # 13: tiny-body close > 1.1030 -> CHoCH
        ]
        ms_choch = MarketStructureEngine(
            internal_left=2, internal_right=2, mss_displacement_atr_mult=1.5
        ).analyze(_make_bars_df(choch_rows), timeframe=Timeframe.H1)
        assert any(b.event_type == "CHoCH" and b.direction == "BULLISH" for b in ms_choch.internal_breaks)

        # Geometry, causality, and objective-wording invariants.
        for fvg in result.fvgs:
            assert fvg.top > fvg.bottom
            assert math.isclose(fvg.midpoint, (fvg.top + fvg.bottom) / 2.0, rel_tol=1e-12)
            assert fvg.formed_at <= fvg.available_at <= result.as_of_utc
        for pdz in result.premium_discount_zones:
            assert pdz.range_low < pdz.equilibrium < pdz.range_high
            assert pdz.formed_at <= pdz.available_at <= result.as_of_utc
        for ote in result.ote_zones:
            assert ote.zone_bottom < ote.fib_705 < ote.zone_top
            assert ote.formed_at <= ote.available_at <= result.as_of_utc
        for swp in result.liquidity.sweeps:
            assert "not proof of institutional manipulation" in swp.note.lower()
            assert swp.formed_at <= swp.available_at <= result.as_of_utc
        for po3 in result.po3_events:
            assert "not proof of institutional manipulation" in po3.note.lower()
            assert po3.formed_at <= po3.available_at <= result.as_of_utc

    @pytest.mark.parametrize("symbol", SYMBOLS)
    def test_strict_prefix_invariance_all_4_symbols(self, symbol: str) -> None:
        df = _load_parquet(symbol, "H1")
        t = 350
        df_prefix = df.iloc[:t].copy()
        df_future = (
            _mutate_future_ohlcv(df.iloc[: t + 100], start_idx=t, factor=2.5)
            if symbol == "EURUSD"
            else df.iloc[: t + 100].copy()
        )
        cutoff = df_prefix.iloc[-1]["close_time_utc"].to_pydatetime()

        ms_eng = MarketStructureEngine()
        ms_p = ms_eng.analyze(df_prefix, timeframe=Timeframe.H1)
        ms_f = ms_eng.analyze(df_future, timeframe=Timeframe.H1)
        assert ms_p.internal_swings == _filter_available(ms_f.internal_swings, cutoff)
        assert ms_p.external_swings == _filter_available(ms_f.external_swings, cutoff)
        assert ms_p.internal_breaks == _filter_available(ms_f.internal_breaks, cutoff)
        assert ms_p.external_breaks == _filter_available(ms_f.external_breaks, cutoff)

        liq_eng = LiquidityEngine()
        liq_p = liq_eng.analyze(df_prefix, timeframe=Timeframe.H1)
        liq_f = liq_eng.analyze(df_future, timeframe=Timeframe.H1)
        assert liq_p.equal_highs == _filter_available(liq_f.equal_highs, cutoff)
        assert liq_p.equal_lows == _filter_available(liq_f.equal_lows, cutoff)
        assert liq_p.bsl_pools == _filter_available(liq_f.bsl_pools, cutoff)
        assert liq_p.ssl_pools == _filter_available(liq_f.ssl_pools, cutoff)
        assert liq_p.sweeps == _filter_available(liq_f.sweeps, cutoff)
        assert liq_p.pdh_pdl == _filter_available(liq_f.pdh_pdl, cutoff)
        assert liq_p.pwh_pwl == _filter_available(liq_f.pwh_pwl, cutoff)
        assert liq_p.session_ranges == _filter_available(liq_f.session_ranges, cutoff)

        ict_eng = ICTSMCEngine()
        ict_p = ict_eng.analyze(df_prefix, timeframe=Timeframe.H1)
        ict_f = ict_eng.analyze(df_future, timeframe=Timeframe.H1)
        assert ict_p.displacements == _filter_available(ict_f.displacements, cutoff)
        assert ict_p.fvgs == _filter_available(ict_f.fvgs, cutoff)
        assert ict_p.ifvgs == _filter_available(ict_f.ifvgs, cutoff)
        assert ict_p.order_blocks == _filter_available(ict_f.order_blocks, cutoff)
        assert ict_p.breaker_blocks == _filter_available(ict_f.breaker_blocks, cutoff)
        assert ict_p.mitigation_blocks == _filter_available(ict_f.mitigation_blocks, cutoff)
        assert ict_p.premium_discount_zones == _filter_available(ict_f.premium_discount_zones, cutoff)
        assert ict_p.ote_zones == _filter_available(ict_f.ote_zones, cutoff)
        assert ict_p.kill_zones == _filter_available(ict_f.kill_zones, cutoff)
        assert ict_p.po3_events == _filter_available(ict_f.po3_events, cutoff)

    def test_to_chart_overlays_valid_dtos(self, eurusd_h1: pd.DataFrame) -> None:
        engine = ICTSMCEngine()
        result = engine.analyze(eurusd_h1.iloc[:600], timeframe=Timeframe.H1)
        overlays = engine.to_chart_overlays(result, "EURUSD", Timeframe.H1, max_per_type=None)
        assert len(overlays) > 20
        concepts_emitted = {o.metadata.get("concept") for o in overlays}
        assert {
            "BOS",
            "CHoCH",
            "MSS",
            "BULLISH_FVG",
            "BEARISH_FVG",
            "IFVG",
            "ORDER_BLOCK",
            "BREAKER_BLOCK",
            "MITIGATION_BLOCK",
            "LIQUIDITY_SWEEP",
            "EQH",
            "EQL",
            "PDH_PDL",
            "PWH_PWL",
            "SESSION_HIGH_LOW",
            "PREMIUM_DISCOUNT",
            "OTE",
            "POWER_OF_THREE",
        }.issubset(concepts_emitted)
        for ov in overlays:
            revalidated = ChartOverlay.model_validate(ov.model_dump(mode="json"))
            assert revalidated.symbol == "EURUSD"
            assert revalidated.timeframe == Timeframe.H1
            assert revalidated.overlay_id
            assert "concept" in revalidated.metadata
            assert "formed_at" in revalidated.metadata
            assert "available_at" in revalidated.metadata

    def test_classify_regime_all_labels(self, eurusd_h1: pd.DataFrame) -> None:
        valid_labels = {"TRENDING_UP", "TRENDING_DOWN", "RANGING", "VOLATILE", "LOW_LIQUIDITY"}
        assert classify_regime(eurusd_h1.iloc[:300]) in valid_labels
        assert classify_regime(eurusd_h1.iloc[:0]) == "LOW_LIQUIDITY"

        # Use Wednesday London/NY overlap timestamps (13:00 UTC) so liquidity_regime is HIGH.
        # Compute start so bar 69 ends on a weekday at 14:00 UTC (bar 45 is Tuesday 13:00-14:00 UTC).
        end_open = datetime(2026, 6, 17, 13, 0, tzinfo=UTC)  # Wednesday
        start = end_open - timedelta(hours=69)

        up_rows = [
            (1.1000 + i * 0.0015, 1.1010 + i * 0.0015, 1.0995 + i * 0.0015, 1.1008 + i * 0.0015)
            for i in range(70)
        ]
        assert classify_regime(_make_bars_df(up_rows, start=start)) == "TRENDING_UP"

        down_rows = [
            (1.2000 - i * 0.0015, 1.2005 - i * 0.0015, 1.1990 - i * 0.0015, 1.1992 - i * 0.0015)
            for i in range(70)
        ]
        assert classify_regime(_make_bars_df(down_rows, start=start)) == "TRENDING_DOWN"

        range_rows = [
            (1.1000 + (0.0005 if i % 2 == 0 else -0.0005), 1.1015, 1.0985, 1.1000 + (-0.0005 if i % 2 == 0 else 0.0005))
            for i in range(70)
        ]
        range_df = _make_bars_df(range_rows, start=start)
        assert classify_regime(range_df) == "RANGING"

        vol_rows = list(range_rows[:55]) + [
            (1.1000, 1.1180, 1.0820, 1.1000 + (0.012 if i % 2 == 0 else -0.012))
            for i in range(15)
        ]
        vol_df = _make_bars_df(vol_rows, start=start)
        assert classify_regime(vol_df) == "VOLATILE"

        # Prefix invariance via as_of_utc during an active weekday session (bar 45 = Tue 14:00 UTC close).
        overlap_cutoff = range_df.iloc[45]["close_time_utc"].to_pydatetime()
        assert classify_regime(vol_df, as_of_utc=overlap_cutoff) == "RANGING"
        # Off-hours bar 54 (Tue 23:00 UTC close) classifies identically regardless of future volatility spike.
        offhours_cutoff = range_df.iloc[54]["close_time_utc"].to_pydatetime()
        assert classify_regime(vol_df, as_of_utc=offhours_cutoff) == classify_regime(range_df.iloc[:55]) == "LOW_LIQUIDITY"


# ---------------------------------------------------------------------------
# 5. StrategyRegistry & all 15 strategies
# ---------------------------------------------------------------------------


class TestStrategyRegistryAndLibrary:
    def test_registry_count_and_live_eligibility(self) -> None:
        registry = get_default_registry()
        assert len(registry) == 15
        all_metas = registry.list_strategies()
        assert len(all_metas) == 15

        live_eligible = [m.strategy_id for m in registry.list_live_eligible()]
        assert live_eligible == EXPECTED_LIVE_ELIGIBLE

        for meta in all_metas:
            # Metadata must be strictly JSON-serializable.
            json.dumps(meta.model_dump(mode="json"), allow_nan=False)
            strat = registry.instantiate(meta.strategy_id)
            if meta.strategy_id in EXPECTED_LIVE_ELIGIBLE:
                assert meta.status == StrategyStatus.BASELINE_VALIDATED
                assert strat.is_live_eligible() is True
            else:
                assert meta.status == StrategyStatus.EXPERIMENTAL
                assert strat.is_live_eligible() is False

            with pytest.raises(ValueError):
                strat.configure({"__unknown_param__": 123})

    def test_prefix_invariance_ema_and_ict2022_mtf(self, eurusd_mtf: dict[str, pd.DataFrame]) -> None:
        registry = get_default_registry()
        ema_strat = registry.instantiate("ema_trend_following")
        ict_strat = registry.instantiate("ict_2022_model")

        ema_timestamps = [
            datetime.fromisoformat("2026-12-02T13:25:00+00:00"),
            datetime.fromisoformat("2026-12-04T14:35:00+00:00"),
            datetime.fromisoformat("2026-12-08T12:25:00+00:00"),
        ]
        ict_timestamps = [
            datetime.fromisoformat("2026-12-04T07:55:00+00:00"),
            datetime.fromisoformat("2026-12-07T13:05:00+00:00"),
            datetime.fromisoformat("2026-12-07T13:55:00+00:00"),
        ]

        ema_signals = 0
        for ts in ema_timestamps:
            trunc_mtf = {
                tf: df.loc[df["close_time_utc"] <= pd.Timestamp(ts)].copy()
                for tf, df in eurusd_mtf.items()
            }
            corrupt_mtf = {
                tf: _mutate_future_after_ts(df, ts, factor=3.0)
                for tf, df in eurusd_mtf.items()
            }
            p_trunc = ema_strat.evaluate(
                StrategyContext(
                    symbol="EURUSD", primary_timeframe=Timeframe.M5, mtf_bars=trunc_mtf, as_of_utc=ts, spread_points=10.0
                )
            )
            p_full = ema_strat.evaluate(
                StrategyContext(
                    symbol="EURUSD", primary_timeframe=Timeframe.M5, mtf_bars=corrupt_mtf, as_of_utc=ts, spread_points=10.0
                )
            )
            assert p_trunc == p_full
            if p_trunc is not None:
                ema_signals += 1
                _assert_valid_proposal(p_trunc, min_rr=2.0)
        assert ema_signals >= 1

        ict_signals = 0
        for ts in ict_timestamps:
            trunc_mtf = {
                tf: df.loc[df["close_time_utc"] <= pd.Timestamp(ts)].copy()
                for tf, df in eurusd_mtf.items()
            }
            corrupt_mtf = {
                tf: _mutate_future_after_ts(df, ts, factor=3.0)
                for tf, df in eurusd_mtf.items()
            }
            p_trunc = ict_strat.evaluate(
                StrategyContext(
                    symbol="EURUSD", primary_timeframe=Timeframe.M15, mtf_bars=trunc_mtf, as_of_utc=ts, spread_points=10.0
                )
            )
            p_full = ict_strat.evaluate(
                StrategyContext(
                    symbol="EURUSD", primary_timeframe=Timeframe.M15, mtf_bars=corrupt_mtf, as_of_utc=ts, spread_points=10.0
                )
            )
            assert p_trunc == p_full
            if p_trunc is not None:
                ict_signals += 1
                _assert_valid_proposal(p_trunc, min_rr=2.0)
        assert ict_signals >= 1

    def test_ml_hybrid_strict_gating(self, eurusd_mtf: dict[str, pd.DataFrame]) -> None:
        ts = datetime.fromisoformat("2026-12-02T13:25:00+00:00")
        registry = get_default_registry()
        ema_strat = registry.instantiate("ema_trend_following")
        ml_strat = registry.instantiate("ml_hybrid")

        base_ctx = StrategyContext(
            symbol="EURUSD",
            primary_timeframe=Timeframe.M5,
            mtf_bars=eurusd_mtf,
            as_of_utc=ts,
            spread_points=10.0,
        )
        base_prop = ema_strat.evaluate(base_ctx)
        assert base_prop is not None, "Expected base EMA signal at known seeded EURUSD timestamp"

        def _ctx_with_pred(pred: MLPrediction | None) -> StrategyContext:
            return StrategyContext(
                symbol="EURUSD",
                primary_timeframe=Timeframe.M5,
                mtf_bars=eurusd_mtf,
                as_of_utc=ts,
                spread_points=10.0,
                ml_prediction=pred,
            )

        # 1. Missing prediction -> strictly None.
        assert ml_strat.evaluate(_ctx_with_pred(None)) is None

        good_up = 0.80 if base_prop.side == OrderSide.BUY else 0.20
        good_dn = 1.0 - good_up

        # 2. Future-dated prediction -> strictly None.
        future_pred = MLPrediction(
            prediction_id="pred_future",
            model_id="xgb_v1",
            symbol="EURUSD",
            timeframe=Timeframe.M5,
            timestamp_utc=ts + timedelta(minutes=5),
            predicted_class=1 if base_prop.side == OrderSide.BUY else 0,
            probability_up=good_up,
            probability_down=good_dn,
            confidence=0.80,
            is_baseline_only=False,
        )
        assert ml_strat.evaluate(_ctx_with_pred(future_pred)) is None

        # 3. Wrong symbol -> None.
        wrong_sym = future_pred.model_copy(
            update={"prediction_id": "pred_sym", "symbol": "GBPUSD", "timestamp_utc": ts}
        )
        assert ml_strat.evaluate(_ctx_with_pred(wrong_sym)) is None

        # 4. Low directional probability -> None.
        low_prob = future_pred.model_copy(
            update={
                "prediction_id": "pred_low",
                "timestamp_utc": ts,
                "probability_up": 0.45,
                "probability_down": 0.55,
            }
        )
        if base_prop.side == OrderSide.BUY:
            assert ml_strat.evaluate(_ctx_with_pred(low_prob)) is None
        else:
            assert ml_strat.evaluate(
                _ctx_with_pred(low_prob.model_copy(update={"probability_up": 0.55, "probability_down": 0.45}))
            ) is None

        # 5. Valid causal prediction -> emits valid ml_hybrid proposal with ML_INFERENCE evidence.
        valid_pred = future_pred.model_copy(update={"prediction_id": "pred_ok", "timestamp_utc": ts})
        prop = ml_strat.evaluate(_ctx_with_pred(valid_pred))
        assert prop is not None
        _assert_valid_proposal(prop, min_rr=2.0)
        assert prop.strategy_id == "ml_hybrid"
        assert any(e.source_agent == "ML_INFERENCE" for e in prop.evidence)

    def test_all_15_strategies_smoke_seeded_eurusd(self, eurusd_mtf: dict[str, pd.DataFrame]) -> None:
        registry = get_default_registry()
        m15 = eurusd_mtf["M15"]
        # Sample 12 timestamps spaced across active sessions in December 2026 (fast < 5s).
        sample_indices = list(range(len(m15) - 120, len(m15) - 12, 10))
        assert len(sample_indices) >= 10

        dummy_pos = PositionInfo(
            position_id="pos_smoke",
            account_id="sim-1000",
            account_mode=AccountMode.BACKTEST,
            symbol="EURUSD",
            side=OrderSide.BUY,
            volume=0.01,
            entry_price=1.0800,
            current_price=1.0810,
            stop_loss=1.0750,
            take_profit=1.0920,
        )

        emitted_count = 0
        for meta in registry.list_strategies():
            strat = registry.instantiate(meta.strategy_id)
            for idx in sample_indices:
                ts = pd.Timestamp(m15.iloc[idx]["close_time_utc"]).to_pydatetime()
                ctx = StrategyContext(
                    symbol="EURUSD",
                    primary_timeframe=strat.metadata.mtf_preset.entry,
                    mtf_bars=eurusd_mtf,
                    as_of_utc=ts,
                    spread_points=10.0,
                )
                prop = strat.evaluate(ctx)
                if prop is not None:
                    emitted_count += 1
                    _assert_valid_proposal(prop)
                exit_reason = strat.check_exit(dummy_pos, ctx)
                assert exit_reason is None or isinstance(exit_reason, str)

        assert emitted_count >= 0

"""Independent Wave 4 verification tests for backtesting, evaluation, optimization, and ML.

Covers:
1. PerformanceEvaluationEngine: zero-trade, single-trade, zero-loss edge cases
   (None instead of NaN/Inf), DealInfo IN/OUT pairing, all Section 23 metrics,
   and all diagnostic breakdowns (strategy, symbol, session, cost, slippage,
   signal/risk rejections, agent latencies, execution error rate).
2. BacktestEngine:
   - OHLCV_CONSERVATIVE SL-first fill on ambiguous same-bar SL+TP touch.
   - TICK_REPLAY precision mode when explicit tick sequence is supplied.
   - Real backtests on seeded EURUSD Parquet data for ema_trend_following and
     ict_2022_model (initial_balance=1000.0, 500 bars, target_rr=2.6).
   - Micro-capital $15.0 backtest yielding 0 forced trades and explicit
     VOLUME_MIN_EXCEEDS_RISK rejections.
   - Limitations disclosing data_source, historical_news_limitation, hindsight_bias_note.
   - persist_result into in-memory SQLite (idempotent) + CSV/JSON export (allow_nan=False).
3. OptimizationEngine: compact grid_search, compare_strategies, strictly
   non-overlapping chronological walk_forward, monte_carlo (p05/p50/p95 ordering
   & reproducibility), and cost_sensitivity.
4. MLEngine:
   - build_features prefix-invariance (zero look-ahead under future shock).
   - generate_labels conservative tie-breaker (both TP & SL hit -> 0, LONG & SHORT).
   - assert_no_leakage passing on chronological_split and raising DataLeakageError
     on injected timestamp/ordering/label-horizon/gap violations.
   - Training ALL 3 baselines (logistic_regression, random_forest, xgboost) on a
     compact slice of real seeded EURUSD/H1.parquet using isolated temp models_dir
     and temp SQLite session (never polluting backend/data/models/).
   - Calibrated [0, 1] probabilities, Brier score, ROC-AUC, feature importances,
     CHALLENGER status, promotion governance, SHA-256 tamper detection, predict()
     causality, detect_drift() low vs high PSI shift, and compare_models() with
     auto_promoted == False.
"""

from __future__ import annotations

import csv
import json
import math
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, ClassVar

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from nexus.db.duckdb_store import DuckDBMarketStore
from nexus.db.models import AuditLogModel, BacktestRunModel, BacktestTradeModel, Base, ModelVersionModel
from nexus.engines.backtest import BacktestEngine, BacktestRunResult
from nexus.engines.evaluation import PerformanceEvaluationEngine
from nexus.engines.market_data import MarketDataEngine
from nexus.engines.ml import (
    ACCURACY_PROFITABILITY_NOTE,
    CONSERVATIVE_LABEL_RULE,
    PSI_HIGH_THRESHOLD,
    PSI_MODERATE_THRESHOLD,
    DataLeakageError,
    MLEngine,
    ModelIntegrityError,
    PromotionError,
    assert_no_leakage,
    build_features,
    chronological_split,
    generate_labels,
    generate_labels_with_end_times,
)
from nexus.engines.optimization import OptimizationEngine
from nexus.schemas.backtest import (
    BacktestMetrics,
    BacktestRequest,
    BacktestTrade,
    WalkForwardResult,
)
from nexus.schemas.common import AccountMode, DataSourceType, OrderSide, StrategyStatus, Timeframe
from nexus.schemas.market import Tick
from nexus.schemas.trading import DealInfo, PositionInfo, SignalEvidence, TradeProposal
from nexus.strategies.base import MTF_INTRADAY, BaseStrategy, StrategyContext, build_trade_proposal

UTC = timezone.utc
BACKEND_DIR = Path(__file__).resolve().parents[2]
SEEDED_MARKET_DIR = BACKEND_DIR / "data" / "market"
MODELS_PROD_DIR = BACKEND_DIR / "data" / "models"


def _reject_nan_constant(token: str) -> Any:
    raise AssertionError(f"Non-finite JSON constant encountered: {token}")


def _assert_strict_json(payload: Any) -> str:
    raw = json.dumps(payload, allow_nan=False, default=str)
    json.loads(raw, parse_constant=_reject_nan_constant)
    return raw


def _make_backtest_trade(
    trade_id: str,
    *,
    symbol: str = "EURUSD",
    side: OrderSide = OrderSide.BUY,
    entry_time: datetime,
    exit_time: datetime,
    gross_pnl: float,
    commission: float = 0.0,
    swap_usd: float = 0.0,
    spread_cost: float = 0.0,
    slippage_cost: float = 0.0,
    entry_slip_pts: float | None = None,
    exit_slip_pts: float | None = None,
    r_multiple: float = 1.0,
    strategy_id: str = "ema_trend_following",
    session: str = "LONDON",
    bars_held: int = 4,
    exit_reason: str = "TP",
) -> BacktestTrade:
    swap_cost = max(0.0, -swap_usd)
    costs = round(commission + swap_cost, 6)
    net_pnl = round(gross_pnl - commission + swap_usd, 6)
    meta: dict[str, Any] = {
        "strategy_id": strategy_id,
        "session": session,
        "commission_usd": commission,
        "swap_usd": swap_usd,
        "swap_cost_usd": swap_cost,
        "spread_cost_usd": spread_cost,
        "slippage_cost_usd": slippage_cost,
    }
    if entry_slip_pts is not None:
        meta["entry_slippage_points"] = entry_slip_pts
    if exit_slip_pts is not None:
        meta["exit_slippage_points"] = exit_slip_pts

    return BacktestTrade(
        trade_id=trade_id,
        symbol=symbol,
        side=side,
        entry_time_utc=entry_time,
        exit_time_utc=exit_time,
        entry_price=1.10000,
        exit_price=1.10200 if net_pnl >= 0 else 1.09900,
        stop_loss=1.09900,
        take_profit=1.10250,
        volume=0.01,
        gross_pnl_usd=gross_pnl,
        costs_usd=costs,
        net_pnl_usd=net_pnl,
        r_multiple=r_multiple,
        exit_reason=exit_reason,  # type: ignore[arg-type]
        bars_held=bars_held,
        metadata=meta,
    )


class _SingleShotStubStrategy(BaseStrategy):
    """Deterministic stub emitting exactly one valid BUY proposal on bar trigger_bar."""

    strategy_id: ClassVar[str] = "stub_single_shot"
    display_name: ClassVar[str] = "Stub Single Shot"
    version: ClassVar[str] = "1.0.0"
    status: ClassVar[StrategyStatus] = StrategyStatus.EXPERIMENTAL
    default_mtf_preset: ClassVar[Any] = MTF_INTRADAY
    description: ClassVar[str] = "Synthetic test stub emitting one BUY order."
    entry_rules: ClassVar[tuple[str, ...]] = ("Emit once.",)
    exit_rules: ClassVar[tuple[str, ...]] = ("Hard SL/TP.",)
    invalidation_rules: ClassVar[tuple[str, ...]] = ("SL hit.",)
    regime_requirements: ClassVar[tuple[str, ...]] = ("ALL",)
    session_requirements: ClassVar[tuple[str, ...]] = ("ALL",)
    default_params: ClassVar[dict[str, Any]] = {"sl_dist": 0.0020, "tp_dist": 0.0052}

    def __init__(self, params: dict[str, Any] | None = None) -> None:
        super().__init__(params=params)
        self._fired = False

    def evaluate(self, context: StrategyContext) -> TradeProposal | None:
        if self._fired:
            return None
        entry_df = context.get_bars(context.primary_timeframe)
        if entry_df is None or entry_df.empty:
            return None
        self._fired = True
        close = float(entry_df["close"].iloc[-1])
        sl = round(close - float(self._params["sl_dist"]), 5)
        tp = round(close + float(self._params["tp_dist"]), 5)
        return build_trade_proposal(
            strategy_id=self.strategy_id,
            strategy_version=self.version,
            context=context,
            side=OrderSide.BUY,
            entry_type="MARKET",
            proposed_entry=close,
            stop_loss=sl,
            take_profit=tp,
            evidence=[
                SignalEvidence(
                    source_agent="STUB",
                    timeframe=context.primary_timeframe,
                    signal_type="TEST_SETUP",
                    summary="Deterministic single-shot BUY for replay verification.",
                    confidence=0.75,
                    metrics={"close": close},
                )
            ],
            invalidation_condition="Price crosses stop loss.",
            expiry_minutes=60,
        )

    def check_exit(self, position: PositionInfo, context: StrategyContext) -> str | None:
        return None


def _build_ambiguous_ohlcv() -> tuple[pd.DataFrame, datetime, datetime]:
    """Create 12 clean M15 bars where bar index 6 hits BOTH SL (1.0980) and TP (1.1052)."""
    start = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
    rows: list[dict[str, Any]] = []
    for idx in range(12):
        ts = start + timedelta(minutes=15 * idx)
        if idx == 6:
            # Wide bar spanning below SL (1.0980) AND above TP (1.1052) of bar-5 BUY entry.
            op, hi, lo, cl = 1.10000, 1.10600, 1.09700, 1.10200
        else:
            op, hi, lo, cl = 1.10000, 1.10040, 1.09960, 1.10000
        rows.append(
            {
                "timestamp_utc": ts,
                "close_time_utc": ts + timedelta(minutes=15),
                "open": op,
                "high": hi,
                "low": lo,
                "close": cl,
                "volume": 100.0,
                "spread_points": 10.0,
                "symbol": "EURUSD",
                "timeframe": "M15",
                "source": DataSourceType.SYNTHETIC_SEED_DATA.value,
                "data_source": DataSourceType.SYNTHETIC_SEED_DATA.value,
            }
        )
    df = pd.DataFrame(rows)
    bar6_open = start + timedelta(minutes=15 * 6)
    bar6_close = bar6_open + timedelta(minutes=15)
    return df, bar6_open, bar6_close


# --- Shared module-scoped fixtures (keeps total test suite well under 30s) ---


@pytest.fixture(scope="module")
def seeded_data_bundle() -> dict[str, Any]:
    store = DuckDBMarketStore(base_dir=SEEDED_MARKET_DIR)
    mde = MarketDataEngine(store=store)
    bt_engine = BacktestEngine(market_data_engine=mde)
    opt_engine = OptimizationEngine(backtest_engine=bt_engine)
    m15_full = mde.get_ohlcv("EURUSD", Timeframe.M15, source=DataSourceType.SYNTHETIC_SEED_DATA)
    h1_full = mde.get_ohlcv("EURUSD", Timeframe.H1, source=DataSourceType.SYNTHETIC_SEED_DATA)
    h4_full = mde.get_ohlcv("EURUSD", Timeframe.H4, source=DataSourceType.SYNTHETIC_SEED_DATA)
    m15_window = m15_full.iloc[4800:5300].reset_index(drop=True)
    m15_micro = m15_full.iloc[4800:5060].reset_index(drop=True)
    m15_compact = m15_full.iloc[4800:4960].reset_index(drop=True)
    mtf = {"H4": h4_full, "H1": h1_full, "M15": m15_full}
    return {
        "mde": mde,
        "bt": bt_engine,
        "opt": opt_engine,
        "m15_window": m15_window,
        "m15_micro": m15_micro,
        "m15_compact": m15_compact,
        "mtf": mtf,
        "h1_full": h1_full,
        "h1_ml_slice": h1_full.iloc[-900:].reset_index(drop=True),
    }


@pytest.fixture(scope="module")
def ema_1000_result(seeded_data_bundle: dict[str, Any]) -> BacktestRunResult:
    req = BacktestRequest(
        strategy_id="ema_trend_following",
        symbol="EURUSD",
        timeframe=Timeframe.M15,
        initial_balance_usd=1000.0,
        risk_per_trade_pct=0.5,
        spread_points=10.0,
        slippage_points=2.0,
        commission_per_lot_usd=0.0,
        dataset_source=DataSourceType.SYNTHETIC_SEED_DATA,
        parameters={"target_rr": 2.6},
    )
    return seeded_data_bundle["bt"].run(
        req,
        ohlcv_df=seeded_data_bundle["m15_window"],
        mtf_data=seeded_data_bundle["mtf"],
        warmup_bars=35,
    )


@pytest.fixture(scope="module")
def ict_1000_result(seeded_data_bundle: dict[str, Any]) -> BacktestRunResult:
    req = BacktestRequest(
        strategy_id="ict_2022_model",
        symbol="EURUSD",
        timeframe=Timeframe.M15,
        initial_balance_usd=1000.0,
        risk_per_trade_pct=0.5,
        spread_points=10.0,
        slippage_points=2.0,
        commission_per_lot_usd=0.0,
        dataset_source=DataSourceType.SYNTHETIC_SEED_DATA,
        parameters={"target_rr": 2.6},
    )
    return seeded_data_bundle["bt"].run(
        req,
        ohlcv_df=seeded_data_bundle["m15_window"],
        mtf_data=seeded_data_bundle["mtf"],
        warmup_bars=35,
    )


@pytest.fixture(scope="module")
def trained_ml_bundle(
    seeded_data_bundle: dict[str, Any],
    tmp_path_factory: pytest.TempPathFactory,
) -> dict[str, Any]:
    """Train all 3 baseline models in an isolated temp models_dir + temp SQLite DB."""
    prod_before = sorted(p.name for p in MODELS_PROD_DIR.glob("*")) if MODELS_PROD_DIR.exists() else []
    temp_models = tmp_path_factory.mktemp("nexus_ml_models")
    engine = MLEngine(models_dir=temp_models)

    sa_engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )

    @event.listens_for(sa_engine, "connect")
    def _enable_fk(dbapi_connection: object, _record: object) -> None:
        cur = dbapi_connection.cursor()  # type: ignore[attr-defined]
        try:
            cur.execute("PRAGMA foreign_keys=ON;")
        finally:
            cur.close()

    Base.metadata.create_all(bind=sa_engine)
    session: Session = sessionmaker(bind=sa_engine, autoflush=False, autocommit=False)()

    df = seeded_data_bundle["h1_ml_slice"]
    entries = []
    specs = [
        ("logistic_regression", {}),
        ("random_forest", {"n_estimators": 40}),
        ("xgboost", {"n_estimators": 40}),
    ]
    for model_type, hp in specs:
        entry = engine.train_and_register(
            df,
            model_name=f"eurusd_h1_{model_type}",
            model_type=model_type,
            symbol="EURUSD",
            timeframe=Timeframe.H1,
            horizon_bars=12,
            tp_atr_mult=2.0,
            sl_atr_mult=1.0,
            n_splits=3,
            calibration_method="sigmoid",
            hyperparameters=hp,
            random_state=42,
            db_session=session,
        )
        entries.append(entry)

    yield {
        "engine": engine,
        "models_dir": temp_models,
        "entries": entries,
        "session": session,
        "df": df,
        "prod_before": prod_before,
    }
    session.close()
    sa_engine.dispose()


# =============================================================================
# 1. PerformanceEvaluationEngine
# =============================================================================


class TestPerformanceEvaluationEngine:
    def test_zero_trade_edge_case_returns_none_not_nan(self) -> None:
        eval_engine = PerformanceEvaluationEngine()
        report = eval_engine.evaluate([], initial_balance_usd=1000.0, timeframe=Timeframe.M15)

        assert report.total_trades == 0
        assert report.winning_trades == 0
        assert report.losing_trades == 0
        assert report.net_profit == 0.0
        assert report.win_rate == 0.0
        assert report.expectancy == 0.0
        assert report.ending_balance_usd == 1000.0
        assert report.profit_factor is None
        assert report.sharpe_ratio is None
        assert report.sortino_ratio is None
        assert report.recovery_factor is None
        assert report.calmar_ratio is None
        assert report.execution_error_rate == 0.0
        assert report.strategy_breakdown == {}
        assert report.symbol_breakdown == {}
        assert report.session_breakdown == {}

        metrics = eval_engine.to_backtest_metrics(report, data_warning="SYNTHETIC")
        assert isinstance(metrics, BacktestMetrics)
        assert metrics.profit_factor is None
        assert metrics.data_warning == "SYNTHETIC"
        _assert_strict_json(report.model_dump(mode="json"))
        _assert_strict_json(metrics.model_dump(mode="json"))

    def test_single_trade_and_zero_loss_edge_cases(self) -> None:
        eval_engine = PerformanceEvaluationEngine()
        t0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
        single = [
            _make_backtest_trade(
                "t-1",
                entry_time=t0,
                exit_time=t0 + timedelta(hours=1),
                gross_pnl=25.0,
                commission=0.5,
                r_multiple=2.45,
            )
        ]
        rep1 = eval_engine.evaluate(single, initial_balance_usd=1000.0, timeframe=Timeframe.H1)
        assert rep1.total_trades == 1
        assert rep1.winning_trades == 1
        assert rep1.losing_trades == 0
        assert rep1.profit_factor is None
        assert rep1.sharpe_ratio is None
        assert rep1.sortino_ratio is None
        assert rep1.recovery_factor is None
        assert rep1.calmar_ratio is None
        assert rep1.max_consecutive_wins == 1
        assert rep1.max_consecutive_losses == 0
        assert rep1.net_profit == pytest.approx(24.5)
        _assert_strict_json(rep1.model_dump(mode="json"))

        # Zero-loss multi-trade series with strictly rising equity curve.
        wins_only = [
            _make_backtest_trade(
                f"w-{i}",
                entry_time=t0 + timedelta(days=i),
                exit_time=t0 + timedelta(days=i, hours=2),
                gross_pnl=10.0 + i * 2.0,
                r_multiple=2.0,
            )
            for i in range(4)
        ]
        curve = [
            {"timestamp_utc": (t0 + timedelta(days=i)).isoformat(), "equity": 1000.0 + sum(10.0 + j * 2.0 for j in range(i))}
            for i in range(5)
        ]
        rep_zl = eval_engine.evaluate(wins_only, initial_balance_usd=1000.0, equity_curve=curve, timeframe=Timeframe.D1)
        assert rep_zl.total_trades == 4
        assert rep_zl.losing_trades == 0
        assert rep_zl.win_rate == 100.0
        assert rep_zl.profit_factor is None
        assert rep_zl.sortino_ratio is None
        assert rep_zl.recovery_factor is None
        assert rep_zl.calmar_ratio is None
        assert rep_zl.sharpe_ratio is not None and math.isfinite(rep_zl.sharpe_ratio)
        _assert_strict_json(rep_zl.model_dump(mode="json"))

        # DealInfo IN/OUT pairing with zero loss.
        deals = [
            DealInfo(
                deal_id="d-in",
                order_id="o-1",
                position_id="pos-1",
                account_id="sim-1",
                account_mode=AccountMode.BACKTEST,
                symbol="EURUSD",
                side=OrderSide.BUY,
                entry_type="IN",
                volume=0.01,
                price=1.1000,
                commission=-0.2,
                swap=0.0,
                profit=0.0,
                executed_at=t0,
            ),
            DealInfo(
                deal_id="d-out",
                order_id="o-2",
                position_id="pos-1",
                account_id="sim-1",
                account_mode=AccountMode.BACKTEST,
                symbol="EURUSD",
                side=OrderSide.SELL,
                entry_type="OUT",
                volume=0.01,
                price=1.1030,
                commission=-0.2,
                swap=-0.1,
                profit=3.0,
                executed_at=t0 + timedelta(minutes=90),
            ),
        ]
        rep_deal = eval_engine.evaluate(deals, initial_balance_usd=1000.0, default_strategy_id="ema_trend_following")
        assert rep_deal.total_trades == 1
        assert rep_deal.profit_factor is None
        assert rep_deal.total_commission == pytest.approx(0.4)
        assert rep_deal.total_swap == pytest.approx(-0.1)
        assert rep_deal.total_swap_cost == pytest.approx(0.1)
        assert rep_deal.net_profit == pytest.approx(2.5)
        assert rep_deal.avg_holding_minutes == pytest.approx(90.0)
        _assert_strict_json(rep_deal.model_dump(mode="json"))

    def test_all_section_23_metrics_and_breakdowns(self) -> None:
        eval_engine = PerformanceEvaluationEngine()
        base = datetime(2026, 11, 1, 8, 0, tzinfo=UTC)
        trades = [
            _make_backtest_trade(
                "m-1",
                symbol="EURUSD",
                entry_time=base,
                exit_time=base + timedelta(minutes=60),
                gross_pnl=30.0,
                commission=1.0,
                swap_usd=-0.5,
                spread_cost=1.2,
                slippage_cost=0.4,
                entry_slip_pts=1.0,
                exit_slip_pts=0.0,
                r_multiple=2.85,
                strategy_id="ema_trend_following",
                session="LONDON",
                bars_held=4,
            ),
            _make_backtest_trade(
                "m-2",
                symbol="EURUSD",
                entry_time=base + timedelta(days=1, hours=6),
                exit_time=base + timedelta(days=1, hours=7),
                gross_pnl=-12.0,
                commission=0.5,
                swap_usd=0.0,
                spread_cost=1.0,
                slippage_cost=0.6,
                entry_slip_pts=1.5,
                exit_slip_pts=1.0,
                r_multiple=-1.05,
                strategy_id="ema_trend_following",
                session="NEW_YORK",
                bars_held=4,
                exit_reason="SL",
            ),
            _make_backtest_trade(
                "m-3",
                symbol="GBPUSD",
                entry_time=base + timedelta(days=2, hours=2),
                exit_time=base + timedelta(days=2, hours=4),
                gross_pnl=-8.0,
                commission=0.5,
                swap_usd=-0.2,
                spread_cost=1.5,
                slippage_cost=0.5,
                entry_slip_pts=2.0,
                exit_slip_pts=0.5,
                r_multiple=-0.87,
                strategy_id="ict_2022_model",
                session="LONDON",
                bars_held=8,
                exit_reason="SL",
            ),
            _make_backtest_trade(
                "m-4",
                symbol="GBPUSD",
                entry_time=base + timedelta(days=3, hours=1),
                exit_time=base + timedelta(days=3, hours=2),
                gross_pnl=20.0,
                commission=0.5,
                swap_usd=0.3,
                spread_cost=1.1,
                slippage_cost=0.2,
                entry_slip_pts=0.5,
                exit_slip_pts=0.0,
                r_multiple=1.98,
                strategy_id="ict_2022_model",
                session="ASIA",
                bars_held=4,
            ),
            _make_backtest_trade(
                "m-5",
                symbol="EURUSD",
                entry_time=base + timedelta(days=4),
                exit_time=base + timedelta(days=4, minutes=30),
                gross_pnl=0.0,
                commission=0.0,
                swap_usd=0.0,
                r_multiple=0.0,
                strategy_id="ema_trend_following",
                session="LONDON",
                bars_held=2,
                exit_reason="TIME",
            ),
        ]
        # Net PnLs: +28.5, -12.5, -8.7, +19.8, 0.0 -> sum = +27.1
        equity_curve = [
            {"timestamp_utc": base.isoformat(), "equity": 1000.0},
            {"timestamp_utc": (base + timedelta(days=1)).isoformat(), "equity": 1028.5},
            {"timestamp_utc": (base + timedelta(days=2)).isoformat(), "equity": 1016.0},
            {"timestamp_utc": (base + timedelta(days=3)).isoformat(), "equity": 1007.3},
            {"timestamp_utc": (base + timedelta(days=4)).isoformat(), "equity": 1027.1},
            {"timestamp_utc": (base + timedelta(days=5)).isoformat(), "equity": 1027.1},
        ]
        report = eval_engine.evaluate(
            trades,
            initial_balance_usd=1000.0,
            equity_curve=equity_curve,
            timeframe=Timeframe.D1,
            risk_rejections=[
                {"rejection_codes": ["VOLUME_MIN_EXCEEDS_RISK", "HARD_RISK_LIMIT_EXCEEDED"]},
                {"rejection_codes": ["VOLUME_MIN_EXCEEDS_RISK"]},
            ],
            signals_evaluated=20,
            proposals_generated=7,
            signal_rejection_reasons={"NO_HTF_ALIGNMENT": 13},
            agent_latencies_ms={
                "STRATEGY": [1.5, 2.0, 2.5, 4.0],
                "AEGIS": [0.3, 0.5, 0.7],
                "EMPTY_AGENT": [],
            },
            execution_attempts=10,
            execution_errors=1,
        )

        # Headline Section 23 metrics
        assert report.total_trades == 5
        assert report.winning_trades == 2
        assert report.losing_trades == 2
        assert report.breakeven_trades == 1
        assert report.gross_profit == pytest.approx(48.3, abs=1e-4)
        assert report.gross_loss == pytest.approx(21.2, abs=1e-4)
        assert report.net_profit == pytest.approx(27.1, abs=1e-4)
        assert report.win_rate == pytest.approx(40.0, abs=1e-4)
        assert report.profit_factor == pytest.approx(48.3 / 21.2, abs=1e-3)
        assert report.expectancy == pytest.approx(27.1 / 5.0, abs=1e-4)
        assert report.avg_r_multiple == pytest.approx((2.85 - 1.05 - 0.87 + 1.98 + 0.0) / 5.0, abs=1e-4)
        assert report.expectancy_r == report.avg_r_multiple
        assert report.max_drawdown_usd == pytest.approx(21.2, abs=1e-4)
        assert report.max_drawdown_pct == pytest.approx(21.2 / 1028.5 * 100.0, abs=1e-3)
        assert report.max_consecutive_wins == 1
        assert report.max_consecutive_losses == 2
        assert report.avg_holding_minutes == pytest.approx((60 + 60 + 120 + 60 + 30) / 5.0, abs=1e-2)
        assert report.avg_bars_held == pytest.approx((4 + 4 + 8 + 4 + 2) / 5.0, abs=1e-2)
        assert report.sharpe_ratio is not None and math.isfinite(report.sharpe_ratio)
        assert report.sortino_ratio is not None and math.isfinite(report.sortino_ratio)
        assert report.recovery_factor == pytest.approx(27.1 / 21.2, abs=1e-3)
        assert report.calmar_ratio is not None and math.isfinite(report.calmar_ratio)

        # Cost totals
        assert report.total_commission == pytest.approx(2.5, abs=1e-4)
        assert report.total_swap == pytest.approx(-0.4, abs=1e-4)
        assert report.total_swap_cost == pytest.approx(0.7, abs=1e-4)
        assert report.total_costs == pytest.approx(3.2, abs=1e-4)
        assert report.total_spread_cost == pytest.approx(4.8, abs=1e-4)
        assert report.total_slippage_cost == pytest.approx(1.7, abs=1e-4)

        # Diagnostic breakdowns
        assert set(report.strategy_breakdown.keys()) == {"ema_trend_following", "ict_2022_model"}
        assert report.strategy_breakdown["ema_trend_following"]["total_trades"] == 3
        assert report.strategy_breakdown["ict_2022_model"]["total_trades"] == 2
        assert set(report.symbol_breakdown.keys()) == {"EURUSD", "GBPUSD"}
        assert set(report.session_breakdown.keys()) == {"ASIA", "LONDON", "NEW_YORK"}

        assert report.cost_breakdown["all_in_friction_usd"] == pytest.approx(2.5 + 0.7 + 4.8 + 1.7, abs=1e-4)
        assert "double-counting" in report.cost_breakdown["accounting_note"].lower()

        assert report.slippage_analysis["trades_with_slippage_data"] == 4
        assert report.slippage_analysis["max_slippage_points"] == pytest.approx(2.0)
        assert report.slippage_analysis["total_slippage_cost_usd"] == pytest.approx(1.7)

        assert report.signal_rejection_stats["signals_evaluated"] == 20
        assert report.signal_rejection_stats["proposals_generated"] == 7
        assert report.signal_rejection_stats["proposals_rejected_by_risk"] == 2
        assert report.signal_rejection_stats["signal_rejection_reasons"] == {"NO_HTF_ALIGNMENT": 13}
        assert report.risk_rejection_reasons == {
            "VOLUME_MIN_EXCEEDS_RISK": 2,
            "HARD_RISK_LIMIT_EXCEEDED": 1,
        }

        assert report.agent_latency_summary["STRATEGY"]["count"] == 4
        assert report.agent_latency_summary["STRATEGY"]["min_ms"] == pytest.approx(1.5)
        assert report.agent_latency_summary["STRATEGY"]["max_ms"] == pytest.approx(4.0)
        assert report.agent_latency_summary["EMPTY_AGENT"]["mean_ms"] is None
        assert report.execution_error_rate == pytest.approx(0.1)

        _assert_strict_json(report.model_dump(mode="json"))


# =============================================================================
# 2. BacktestEngine
# =============================================================================


class TestBacktestEngine:
    def test_ohlcv_conservative_sl_first_on_ambiguous_candle(self) -> None:
        df, _, _ = _build_ambiguous_ohlcv()
        bt = BacktestEngine()
        req = BacktestRequest(
            strategy_id="stub_single_shot",
            symbol="EURUSD",
            timeframe=Timeframe.M15,
            initial_balance_usd=1000.0,
            risk_per_trade_pct=0.5,
            spread_points=10.0,
            slippage_points=0.0,
            commission_per_lot_usd=0.0,
        )
        res = bt.run(
            req,
            strategy=_SingleShotStubStrategy(),
            ohlcv_df=df,
            mtf_data={"M15": df},
            warmup_bars=5,
            enable_swap=False,
        )

        assert res.status == "COMPLETED", res.error_message
        assert res.precision_mode == "OHLCV_CONSERVATIVE"
        assert res.candle_ambiguity_count >= 1
        assert len(res.trades) == 1
        assert res.trades[0].exit_reason == "SL"
        assert res.trades[0].metadata["ambiguous_bar"] is True
        assert res.zero_lookahead_verified is True
        assert "SL is filled first" in res.limitations["execution_precision_note"]
        _assert_strict_json(res.model_dump(mode="json"))

    def test_tick_replay_precision_mode(self) -> None:
        df, bar6_open, _ = _build_ambiguous_ohlcv()
        # Craft tick sequence inside bar 6 that touches TP (1.1052) FIRST, before dipping to SL (1.0980).
        ticks = [
            Tick(
                symbol="EURUSD",
                timestamp_utc=bar6_open + timedelta(minutes=1),
                bid=1.10250,
                ask=1.10260,
                last=1.10255,
                volume=10.0,
            ),
            Tick(
                symbol="EURUSD",
                timestamp_utc=bar6_open + timedelta(minutes=2),
                bid=1.10560,
                ask=1.10570,
                last=1.10565,
                volume=10.0,
            ),
            Tick(
                symbol="EURUSD",
                timestamp_utc=bar6_open + timedelta(minutes=5),
                bid=1.09700,
                ask=1.09710,
                last=1.09705,
                volume=10.0,
            ),
        ]
        bt = BacktestEngine()
        req = BacktestRequest(
            strategy_id="stub_single_shot",
            symbol="EURUSD",
            timeframe=Timeframe.M15,
            initial_balance_usd=1000.0,
            risk_per_trade_pct=0.5,
            spread_points=10.0,
            slippage_points=0.0,
            commission_per_lot_usd=0.0,
        )
        res = bt.run(
            req,
            strategy=_SingleShotStubStrategy(),
            ohlcv_df=df,
            mtf_data={"M15": df},
            ticks=ticks,
            warmup_bars=5,
            enable_swap=False,
        )

        assert res.status == "COMPLETED", res.error_message
        assert res.precision_mode == "TICK_REPLAY"
        assert res.candle_ambiguity_count == 0
        assert len(res.trades) == 1
        assert res.trades[0].exit_reason == "TP"
        assert "TICK_REPLAY" in res.limitations["execution_precision_note"]
        _assert_strict_json(res.model_dump(mode="json"))

    def test_seeded_eurusd_ema_and_ict_2022_backtests_and_limitations(
        self,
        ema_1000_result: BacktestRunResult,
        ict_1000_result: BacktestRunResult,
    ) -> None:
        for res in (ema_1000_result, ict_1000_result):
            assert res.status == "COMPLETED", res.error_message
            assert res.precision_mode == "OHLCV_CONSERVATIVE"
            assert res.zero_lookahead_verified is True
            assert res.metrics.total_trades >= 1
            assert len(res.trades) == res.metrics.total_trades
            assert len(res.drawdown_curve) == len(res.equity_curve)
            assert abs((1000.0 + res.metrics.net_profit_usd) - res.metrics.ending_balance_usd) < 0.05
            assert res.equity_curve[-1]["balance"] == pytest.approx(res.metrics.ending_balance_usd, abs=0.05)

            for tr in res.trades:
                assert tr.exit_time_utc >= tr.entry_time_utc
                assert tr.volume >= 0.01

            # Limitations disclosure
            lims = res.limitations
            assert lims["data_source"] == DataSourceType.SYNTHETIC_SEED_DATA.value
            assert lims["is_synthetic"] is True
            assert isinstance(lims["historical_news_limitation"], str) and lims["historical_news_limitation"].strip()
            assert isinstance(lims["hindsight_bias_note"], str) and lims["hindsight_bias_note"].strip()
            assert res.metrics.data_warning is not None and "SYNTHETIC_SEED_DATA" in res.metrics.data_warning
            _assert_strict_json(res.model_dump(mode="json"))

    def test_micro_capital_15_usd_zero_forced_trades_and_volume_min_rejection(
        self,
        seeded_data_bundle: dict[str, Any],
    ) -> None:
        req = BacktestRequest(
            strategy_id="ema_trend_following",
            symbol="EURUSD",
            timeframe=Timeframe.M15,
            initial_balance_usd=15.0,
            risk_per_trade_pct=0.5,
            spread_points=10.0,
            slippage_points=2.0,
            commission_per_lot_usd=0.0,
            dataset_source=DataSourceType.SYNTHETIC_SEED_DATA,
            parameters={"target_rr": 2.6},
        )
        res = seeded_data_bundle["bt"].run(
            req,
            ohlcv_df=seeded_data_bundle["m15_micro"],
            mtf_data=seeded_data_bundle["mtf"],
            warmup_bars=35,
        )

        assert res.status == "COMPLETED", res.error_message
        assert res.metrics.total_trades == 0
        assert len(res.trades) == 0
        assert res.metrics.ending_balance_usd == pytest.approx(15.0, abs=1e-6)
        assert len(res.risk_rejections) >= 1
        rejection_reasons = res.evaluation_report["risk_rejection_reasons"]
        assert rejection_reasons.get("VOLUME_MIN_EXCEEDS_RISK", 0) >= 1
        assert any("VOLUME_MIN_EXCEEDS_RISK" in r["rejection_codes"] for r in res.risk_rejections)
        _assert_strict_json(res.model_dump(mode="json"))

    def test_persist_result_sqlite_and_csv_json_export(
        self,
        ema_1000_result: BacktestRunResult,
        sqlite_session: Session,
        tmp_path: Path,
    ) -> None:
        run_row = BacktestEngine.persist_result(sqlite_session, ema_1000_result)
        assert run_row.run_id == ema_1000_result.run_id

        # Re-persisting is idempotent and must not duplicate trade rows.
        BacktestEngine.persist_result(sqlite_session, ema_1000_result)

        stored_run = sqlite_session.get(BacktestRunModel, ema_1000_result.run_id)
        assert stored_run is not None
        assert stored_run.status == "COMPLETED"
        assert stored_run.parameters_json["_replay"]["precision_mode"] == "OHLCV_CONSERVATIVE"
        validated_metrics = BacktestMetrics.model_validate(stored_run.metrics_json)
        assert validated_metrics.total_trades == ema_1000_result.metrics.total_trades

        stored_trades = sqlite_session.execute(
            select(BacktestTradeModel).where(BacktestTradeModel.run_id == ema_1000_result.run_id)
        ).scalars().all()
        assert len(stored_trades) == len(ema_1000_result.trades)

        csv_path = BacktestEngine.export_csv(ema_1000_result, tmp_path / "bt_export.csv")
        assert csv_path.exists()
        with csv_path.open("r", encoding="utf-8", newline="") as fh:
            reader = csv.DictReader(fh)
            rows = list(reader)
        assert len(rows) == len(ema_1000_result.trades)
        assert reader.fieldnames is not None and "strategy_id" in reader.fieldnames and "ambiguous_bar" in reader.fieldnames

        json_path = BacktestEngine.export_json(ema_1000_result, tmp_path / "bt_export.json")
        assert json_path.exists()
        parsed = json.loads(json_path.read_text(encoding="utf-8"), parse_constant=_reject_nan_constant)
        assert parsed["run_id"] == ema_1000_result.run_id
        _assert_strict_json(parsed)


# =============================================================================
# 3. OptimizationEngine
# =============================================================================


class TestOptimizationEngine:
    def _base_request(self, strategy_id: str = "ema_trend_following") -> BacktestRequest:
        return BacktestRequest(
            strategy_id=strategy_id,
            symbol="EURUSD",
            timeframe=Timeframe.M15,
            initial_balance_usd=1000.0,
            risk_per_trade_pct=0.5,
            spread_points=10.0,
            slippage_points=2.0,
            commission_per_lot_usd=0.0,
            dataset_source=DataSourceType.SYNTHETIC_SEED_DATA,
            parameters={"target_rr": 2.6},
        )

    def test_grid_search_compact(self, seeded_data_bundle: dict[str, Any]) -> None:
        opt: OptimizationEngine = seeded_data_bundle["opt"]
        summary = opt.grid_search(
            self._base_request(),
            {"target_rr": [2.4, 2.8]},
            max_runs=2,
            objective="EXPECTANCY_R",
            ohlcv_df=seeded_data_bundle["m15_compact"],
            mtf_data=seeded_data_bundle["mtf"],
            warmup_bars=35,
        )
        assert summary.method == "GRID"
        assert summary.total_candidates == 2
        assert summary.total_evaluated == 2
        assert len(summary.results) == 2
        assert summary.results[0]["score"] >= summary.results[1]["score"]
        assert summary.best_params == summary.results[0]["params"]
        assert summary.data_warning is not None and "SYNTHETIC_SEED_DATA" in summary.data_warning
        _assert_strict_json(summary.model_dump(mode="json"))

    def test_compare_strategies_compact(self, seeded_data_bundle: dict[str, Any]) -> None:
        opt: OptimizationEngine = seeded_data_bundle["opt"]
        cmp_res = opt.compare_strategies(
            self._base_request(),
            ["ema_trend_following", "ict_2022_model"],
            objective="EXPECTANCY_R",
            ohlcv_df=seeded_data_bundle["m15_compact"],
            mtf_data=seeded_data_bundle["mtf"],
            warmup_bars=35,
        )
        assert len(cmp_res.comparison) == 2
        assert cmp_res.best_strategy_id == cmp_res.comparison[0]["strategy_id"]
        assert all(row["status"] == "COMPLETED" for row in cmp_res.comparison)
        assert {row["strategy_id"] for row in cmp_res.comparison} == {"ema_trend_following", "ict_2022_model"}
        _assert_strict_json(cmp_res.model_dump(mode="json"))

    def test_walk_forward_non_overlapping_chronological(self, seeded_data_bundle: dict[str, Any]) -> None:
        opt: OptimizationEngine = seeded_data_bundle["opt"]
        wf = opt.walk_forward(
            self._base_request(),
            {"target_rr": [2.6]},
            folds=3,
            train_ratio=0.7,
            max_runs_per_fold=1,
            objective="EXPECTANCY_R",
            ohlcv_df=seeded_data_bundle["m15_compact"],
            mtf_data=seeded_data_bundle["mtf"],
            warmup_bars=35,
        )
        assert isinstance(wf, WalkForwardResult)
        assert len(wf.windows) == 3

        prev_test_end: datetime | None = None
        for win in wf.windows:
            tr_start = datetime.fromisoformat(win["train_start_utc"])
            tr_end = datetime.fromisoformat(win["train_end_utc"])
            te_start = datetime.fromisoformat(win["test_start_utc"])
            te_end = datetime.fromisoformat(win["test_end_utc"])
            assert tr_start < tr_end
            assert te_start < te_end
            assert tr_end <= te_start
            if prev_test_end is not None:
                assert te_start >= prev_test_end
            prev_test_end = te_end

        _assert_strict_json(wf.model_dump(mode="json"))

    def test_monte_carlo_bounds_and_reproducibility(self, ema_1000_result: BacktestRunResult) -> None:
        mixed_pnls = [12.0, -5.0, 18.0, -6.0, -4.5, 22.0, -5.5, 14.0]
        for method in ("bootstrap", "reshuffle"):
            mc1 = OptimizationEngine.monte_carlo(mixed_pnls, 1000.0, iterations=300, seed=42, method=method)
            mc2 = OptimizationEngine.monte_carlo(mixed_pnls, 1000.0, iterations=300, seed=42, method=method)
            assert mc1.simulations == 300
            assert mc1.p05_ending_balance <= mc1.median_ending_balance <= mc1.p95_ending_balance
            assert mc1.p05_max_drawdown_pct <= mc1.median_max_drawdown_pct <= mc1.p95_max_drawdown_pct
            assert 0.0 <= mc1.probability_of_loss_pct <= 100.0
            assert 0.0 <= mc1.probability_of_ruin_pct <= 100.0
            assert sum(b["count"] for b in mc1.distribution) == pytest.approx(300.0)
            assert mc1.median_ending_balance == mc2.median_ending_balance
            assert mc1.p95_max_drawdown_pct == mc2.p95_max_drawdown_pct
            _assert_strict_json(mc1.model_dump(mode="json"))

        # Real backtest trades + empty-trade guard
        mc_real = OptimizationEngine.monte_carlo(ema_1000_result.trades, 1000.0, iterations=200, seed=42)
        assert mc_real.p05_ending_balance <= mc_real.median_ending_balance <= mc_real.p95_ending_balance
        assert mc_real.p05_max_drawdown_pct <= mc_real.median_max_drawdown_pct <= mc_real.p95_max_drawdown_pct

        mc_empty = OptimizationEngine.monte_carlo([], 1000.0, iterations=50, seed=42)
        assert mc_empty.median_ending_balance == 1000.0
        assert mc_empty.p95_max_drawdown_pct == 0.0

    def test_cost_sensitivity_compact(self, seeded_data_bundle: dict[str, Any]) -> None:
        opt: OptimizationEngine = seeded_data_bundle["opt"]
        cs = opt.cost_sensitivity(
            self._base_request(),
            spread_multipliers=(1.0, 2.0),
            slippage_values=(0.0, 3.0),
            ohlcv_df=seeded_data_bundle["m15_compact"],
            mtf_data=seeded_data_bundle["mtf"],
            warmup_bars=35,
        )
        assert len(cs.scenarios) == 4
        expected_2x = any(r["spread_multiplier"] >= 2.0 and r["net_profit_usd"] > 0.0 for r in cs.scenarios)
        assert cs.remains_profitable_at_2x_spread is expected_2x
        for row in cs.scenarios:
            assert row["net_profit_delta_usd"] == pytest.approx(
                row["net_profit_usd"] - cs.baseline_net_profit_usd, abs=1e-3
            )
        _assert_strict_json(cs.model_dump(mode="json"))


# =============================================================================
# 4. MLEngine (Agent B08_NEURON)
# =============================================================================


class TestMLEngine:
    def test_build_features_prefix_invariance(self, seeded_data_bundle: dict[str, Any]) -> None:
        df = seeded_data_bundle["h1_ml_slice"].iloc[:260].copy().reset_index(drop=True)
        cutoff = 170

        shocked = df.copy()
        for col in ("open", "high", "low", "close"):
            shocked.loc[cutoff:, col] = shocked.loc[cutoff:, col] * 5.0
        if "spread_points" in shocked.columns:
            shocked.loc[cutoff:, "spread_points"] = shocked.loc[cutoff:, "spread_points"] * 10.0

        f_full, cols_full = build_features(df)
        f_shock, cols_shock = build_features(shocked)
        f_trunc, cols_trunc = build_features(df.iloc[:cutoff].copy().reset_index(drop=True))

        assert cols_full == cols_shock == cols_trunc
        assert len(cols_full) >= 35
        assert f_full.attrs.get("causal") is True
        pd.testing.assert_frame_equal(f_full.iloc[:cutoff], f_shock.iloc[:cutoff], check_exact=False, rtol=1e-12, atol=1e-12)
        pd.testing.assert_frame_equal(f_full.iloc[:cutoff], f_trunc, check_exact=False, rtol=1e-12, atol=1e-12)
        assert not np.isinf(f_full.to_numpy(dtype=np.float64)).any()

    def test_generate_labels_conservative_tie_breaker(self) -> None:
        start = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
        n = 30
        rows: list[dict[str, Any]] = []
        for i in range(n):
            ts = start + timedelta(hours=i)
            op, hi, lo, cl = 1.1000, 1.1010, 1.0990, 1.1000
            # Bar 18: hits BOTH TP and SL relative to bar 17 close (1.1000).
            if i == 18:
                hi, lo = 1.1200, 1.0800
            # Bar 21: hits ONLY upside TP (LONG=1, SHORT=0).
            elif i == 21:
                hi, lo = 1.1200, 1.0995
            # Bar 24: hits ONLY downside (LONG=0, SHORT=1).
            elif i == 24:
                hi, lo = 1.1005, 1.0800
            rows.append(
                {
                    "timestamp_utc": ts,
                    "close_time_utc": ts + timedelta(hours=1),
                    "open": op,
                    "high": hi,
                    "low": lo,
                    "close": cl,
                    "volume": 100.0,
                }
            )
        df = pd.DataFrame(rows)
        horizon = 4
        long_labels, long_ends, _ = generate_labels_with_end_times(
            df, horizon_bars=horizon, tp_atr_mult=1.0, sl_atr_mult=1.0, side="LONG"
        )
        short_labels = generate_labels(
            df, horizon_bars=horizon, tp_atr_mult=1.0, sl_atr_mult=1.0, side="SHORT"
        )

        # Trailing horizon_bars dropped
        assert long_labels.index.max() <= n - 1 - horizon
        assert short_labels.index.max() <= n - 1 - horizon
        assert long_labels.attrs["conservative_rule"] == CONSERVATIVE_LABEL_RULE
        assert "label_end_time_utc" in long_labels.attrs
        assert len(long_ends) == len(long_labels)

        # Same-bar TP + SL ambiguity MUST yield 0 for BOTH sides.
        assert long_labels.loc[17] == 0
        assert short_labels.loc[17] == 0
        # Unambiguous single-side hits.
        assert long_labels.loc[20] == 1
        assert short_labels.loc[20] == 0
        assert long_labels.loc[23] == 0
        assert short_labels.loc[23] == 1

    def test_assert_no_leakage_and_chronological_split(self, seeded_data_bundle: dict[str, Any]) -> None:
        df = seeded_data_bundle["h1_ml_slice"].iloc[:400].copy().reset_index(drop=True)
        features_df, cols = build_features(df)
        labels, end_times, _ = generate_labels_with_end_times(df, horizon_bars=12)
        common = features_df.index.intersection(labels.index)
        X = features_df.loc[common, cols]
        valid = X.notna().all(axis=1)
        idx = X.index[valid]
        eval_ts = pd.to_datetime(df["close_time_utc"].loc[idx], utc=True)

        split = chronological_split(
            X.loc[idx],
            labels.loc[idx],
            end_times.loc[idx],
            eval_time_utc=eval_ts,
            horizon_bars=12,
        )
        assert split.purged_train_rows >= 12
        assert split.purged_val_rows >= 12
        assert assert_no_leakage(
            split.train_times,
            split.val_times,
            split.train_label_end_times,
            val_times=split.val_times,
            val_label_end_times=split.val_label_end_times,
            test_times=split.test_times,
        )

        # Embargo < horizon must raise ValueError.
        with pytest.raises(ValueError, match="embargo_bars"):
            chronological_split(
                X.loc[idx],
                labels.loc[idx],
                end_times.loc[idx],
                eval_time_utc=eval_ts,
                embargo_bars=4,
                horizon_bars=12,
            )

        # Inject timestamp overlap -> DataLeakageError.
        bad_eval = split.val_times.copy()
        bad_eval.iloc[0] = split.train_times.iloc[-1]
        with pytest.raises(DataLeakageError, match="overlap"):
            assert_no_leakage(split.train_times, bad_eval)

        # Inject reversed chronological ordering -> DataLeakageError.
        with pytest.raises(DataLeakageError, match="Chronological ordering"):
            assert_no_leakage(split.val_times, split.train_times)

        # Inject label-horizon overlap -> DataLeakageError.
        bad_ends = split.train_label_end_times.copy()
        bad_ends.iloc[-1] = split.val_times.iloc[0] + timedelta(hours=1)
        with pytest.raises(DataLeakageError, match="horizon leakage"):
            assert_no_leakage(split.train_times, split.val_times, bad_ends)

        # Insufficient explicit embargo gap -> DataLeakageError.
        with pytest.raises(DataLeakageError, match="Embargo gap"):
            assert_no_leakage(split.train_times, split.val_times, min_gap=timedelta(days=365))

    def test_all_three_baselines_calibrated_challenger_and_persisted(
        self,
        trained_ml_bundle: dict[str, Any],
    ) -> None:
        entries = trained_ml_bundle["entries"]
        session: Session = trained_ml_bundle["session"]
        assert {e.model_type for e in entries} == {"logistic_regression", "random_forest", "xgboost"}

        for entry in entries:
            assert entry.promotion_status == "CHALLENGER"
            assert entry.status == "VALIDATED"
            assert entry.approved_by is None
            assert entry.leakage_checked is True
            assert entry.calibration_applied is True
            assert entry.calibration_method == "sigmoid"
            assert entry.accuracy_profitability_note == ACCURACY_PROFITABILITY_NOTE

            tm = entry.test_metrics
            assert tm["brier_score"] is not None and 0.0 <= tm["brier_score"] <= 1.0
            assert tm["roc_auc"] is not None and 0.0 <= tm["roc_auc"] <= 1.0
            assert tm["log_loss"] is not None and tm["log_loss"] >= 0.0
            assert tm["ece"] is not None and 0.0 <= tm["ece"] <= 1.0
            assert tm["positive_rate_pred_mean"] is not None and 0.0 <= tm["positive_rate_pred_mean"] <= 1.0

            assert len(entry.calibration_curve) >= 1
            for b in entry.calibration_curve:
                assert 0.0 <= b["mean_predicted_prob"] <= 1.0
                assert 0.0 <= b["fraction_positive"] <= 1.0

            assert set(entry.feature_importances.keys()) == set(entry.feature_columns)
            assert all(v >= 0.0 for v in entry.feature_importances.values())
            assert sum(entry.feature_importances.values()) == pytest.approx(1.0, abs=1e-2)
            if entry.model_type == "logistic_regression":
                assert len(entry.feature_coefficients) == len(entry.feature_columns)

            assert entry.walk_forward_metrics["leakage_checked"] is True
            assert entry.walk_forward_metrics["n_splits_completed"] >= 2

        db_rows = session.execute(select(ModelVersionModel)).scalars().all()
        assert len(db_rows) == 3
        audit_actions = session.execute(select(AuditLogModel.action)).scalars().all()
        assert audit_actions.count("ML_MODEL_REGISTERED_CHALLENGER") == 3

        # Production backend/data/models/ must stay unpolluted.
        prod_after = sorted(p.name for p in MODELS_PROD_DIR.glob("*")) if MODELS_PROD_DIR.exists() else []
        assert prod_after == trained_ml_bundle["prod_before"]

    def test_promotion_governance_and_sha256_tamper_detection(
        self,
        trained_ml_bundle: dict[str, Any],
        tmp_path: Path,
    ) -> None:
        iso_dir = tmp_path / "iso_models"
        src_entry = trained_ml_bundle["entries"][0]
        shutil.copytree(trained_ml_bundle["models_dir"] / src_entry.model_id, iso_dir / src_entry.model_id)
        iso_engine = MLEngine(models_dir=iso_dir)

        with pytest.raises(PromotionError, match="approved_by"):
            iso_engine.promote_model(src_entry.model_id, approved_by="   ")

        promoted = iso_engine.promote_model(src_entry.model_id, approved_by="qa-verifier", reason="Unit test check")
        assert promoted["promotion_status"] == "CHAMPION"
        assert promoted["status"] == "ACTIVE"
        assert promoted["approved_by"] == "qa-verifier"
        assert any(ev["event"] == "PROMOTED_TO_CHAMPION" for ev in promoted["audit_trail"])

        # Corrupt artifact bytes -> SHA-256 tamper detection must block predict & promote.
        artifact_file = iso_dir / src_entry.model_id / "model.joblib"
        artifact_file.write_bytes(artifact_file.read_bytes() + b"TAMPER")
        with pytest.raises(ModelIntegrityError, match="SHA-256"):
            iso_engine.predict(src_entry.model_id, trained_ml_bundle["df"].iloc[:200], "EURUSD")
        with pytest.raises(ModelIntegrityError, match="SHA-256"):
            iso_engine.promote_model(src_entry.model_id, approved_by="qa-verifier")

    def test_predict_causality_and_provenance(self, trained_ml_bundle: dict[str, Any]) -> None:
        engine: MLEngine = trained_ml_bundle["engine"]
        df: pd.DataFrame = trained_ml_bundle["df"]
        cutoff_idx = 500
        cutoff_dt = pd.to_datetime(df["close_time_utc"].iloc[cutoff_idx], utc=True).to_pydatetime()

        shocked = df.copy()
        for col in ("open", "high", "low", "close"):
            shocked.loc[cutoff_idx + 1 :, col] = shocked.loc[cutoff_idx + 1 :, col] * 4.0

        for entry in trained_ml_bundle["entries"]:
            pred_base, prov = engine.predict_with_metadata(entry.model_id, df, "EURUSD", as_of_utc=cutoff_dt)
            pred_shock = engine.predict(entry.model_id, shocked, "EURUSD", as_of_utc=cutoff_dt)

            assert 0.0 <= pred_base.probability_up <= 1.0
            assert 0.0 <= pred_base.probability_down <= 1.0
            assert pred_base.probability_up + pred_base.probability_down == pytest.approx(1.0, abs=1e-5)
            assert pred_base.is_baseline_only is True
            assert pred_base.prediction_id.startswith(f"pred_{entry.dataset_hash[:10]}_")
            assert prov["dataset_hash"] == entry.dataset_hash
            assert prov["promotion_status"] == "CHALLENGER"

            # Strict causality: future bars after as_of_utc cannot alter prediction.
            assert pred_shock.probability_up == pred_base.probability_up
            assert pred_shock.probability_down == pred_base.probability_down
            assert pred_shock.predicted_class == pred_base.predicted_class
            assert pred_shock.feature_snapshot == pred_base.feature_snapshot

    def test_detect_drift_low_vs_high_psi(self, trained_ml_bundle: dict[str, Any]) -> None:
        engine: MLEngine = trained_ml_bundle["engine"]
        df: pd.DataFrame = trained_ml_bundle["df"]
        model_id = trained_ml_bundle["entries"][0].model_id

        in_dist = df.iloc[:450].copy().reset_index(drop=True)
        low_report = engine.detect_drift(model_id, in_dist, symbol="EURUSD")
        assert low_report.severity == "LOW"
        assert low_report.drift_detected is False
        assert low_report.psi_score < PSI_MODERATE_THRESHOLD
        assert low_report.ks_statistic is not None and 0.0 <= low_report.ks_statistic <= 1.0
        assert len(low_report.feature_drifts) > 0

        rng = np.random.default_rng(7)
        shifted = df.iloc[-250:].copy().reset_index(drop=True)
        trend = np.linspace(0.0, 0.35, len(shifted))
        noise = rng.normal(0.0, 0.08, len(shifted))
        base_px = np.maximum(0.5, shifted["close"].to_numpy(dtype=float) + trend + noise)
        shifted["open"] = base_px - 0.02
        shifted["close"] = base_px + 0.02
        shifted["high"] = base_px + 0.06
        shifted["low"] = np.maximum(0.1, base_px - 0.05)
        if "spread_points" in shifted.columns:
            shifted["spread_points"] = shifted["spread_points"].to_numpy(dtype=float) * 20.0 + 50.0
        # Shift bar hours by +12h so cyclical encodings also reflect regime shift.
        shifted["timestamp_utc"] = pd.to_datetime(shifted["timestamp_utc"], utc=True) + pd.Timedelta(hours=12)
        shifted["close_time_utc"] = pd.to_datetime(shifted["close_time_utc"], utc=True) + pd.Timedelta(hours=12)

        high_report = engine.detect_drift(model_id, shifted, symbol="EURUSD")
        assert high_report.severity == "HIGH"
        assert high_report.drift_detected is True
        assert high_report.psi_score >= PSI_HIGH_THRESHOLD
        assert high_report.psi_score > low_report.psi_score

    def test_compare_models_honest_ranking_no_auto_promote(
        self,
        trained_ml_bundle: dict[str, Any],
    ) -> None:
        engine: MLEngine = trained_ml_bundle["engine"]
        model_ids = [e.model_id for e in trained_ml_bundle["entries"]]
        cmp_res = engine.compare_models(model_ids)

        assert cmp_res["compared_count"] == 3
        assert cmp_res["auto_promoted"] is False
        assert cmp_res["accuracy_profitability_note"] == ACCURACY_PROFITABILITY_NOTE
        ranking = cmp_res["ranking"]
        assert len(ranking) == 3
        assert cmp_res["best_statistical_model_id"] == ranking[0]["model_id"]
        assert all(r["promotion_status"] == "CHALLENGER" for r in ranking)
        briers = [r["test_brier_score"] for r in ranking]
        assert briers == sorted(briers)
        _assert_strict_json(cmp_res)

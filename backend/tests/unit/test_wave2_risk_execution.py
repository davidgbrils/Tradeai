"""Comprehensive Wave 2 verification tests for risk, sizing, SL/TP, margin, portfolio, execution, position management, and journal engines."""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import sessionmaker

from nexus.brokers.base import (
    BrokerOrderResult,
    BrokerTradeMode,
)
from nexus.brokers.mode_guard import ModeGuard
from nexus.brokers.simulated import SimulatedBrokerAdapter, default_symbol_specs
from nexus.core.event_bus import EventBus
from nexus.db.models import TradingJournalModel
from nexus.engines.economic_calendar import EconomicCalendarEngine, NewsFilterResult
from nexus.engines.execution import (
    ControlStateError,
    DuplicateOrderError,
    ExecutionEngine,
    ExecutionSafetyError,
    ExecutionStatus,
    InvalidRiskApprovalError,
)
from nexus.engines.journal import TradingJournalEngine
from nexus.engines.margin_cost import MarginCostEngine
from nexus.engines.portfolio import PortfolioEngine, get_correlation_groups
from nexus.engines.position_mgmt import (
    BreakEvenRule,
    PositionManagementEngine,
    PositionManagementError,
    TrailingStopRule,
    is_sl_non_widening,
)
from nexus.engines.position_sizing import PositionSizingEngine, floor_volume_to_step
from nexus.engines.risk import (
    RiskAccountState,
    RiskEngine,
    RiskPolicy,
    SignedRiskDecision,
    create_default_risk_profile,
    verify_decision_token,
)
from nexus.engines.sl_tp import SLTPEngine, estimate_swap_allowance_usd
from nexus.schemas.common import AccountMode, OrderSide, StrategyStatus, Timeframe
from nexus.schemas.events import EventType
from nexus.schemas.market import EconomicEvent, MarketSnapshot, SymbolSpec
from nexus.schemas.trading import (
    AccountInfo,
    PositionInfo,
    RiskProfile,
    SignalEvidence,
    TradeProposal,
)

UTC = timezone.utc
BASE_NOW = datetime(2026, 12, 25, 14, 0, 0, tzinfo=UTC)
OWN_MAGIC = 20261225
FOREIGN_MAGIC = 0


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_snapshot(
    symbol: str = "EURUSD",
    *,
    bid: float = 1.08494,
    ask: float = 1.08506,
    spread_points: float = 12.0,
    ts: datetime | None = None,
    is_stale: bool = False,
    snapshot_id: str = "snap-eurusd-1",
) -> MarketSnapshot:
    return MarketSnapshot(
        snapshot_id=snapshot_id,
        symbol=symbol,
        timeframe=Timeframe.M15,
        timestamp_utc=ts or BASE_NOW,
        bid=bid,
        ask=ask,
        mid=round((bid + ask) / 2.0, 6),
        spread_points=spread_points,
        is_stale=is_stale,
    )


def _make_proposal(
    *,
    proposal_id: str = "prop-1",
    strategy_id: str = "ict_smc_baseline",
    strategy_version: str = "1.0.0",
    symbol: str = "EURUSD",
    side: OrderSide = OrderSide.BUY,
    entry_type: str = "MARKET",
    proposed_entry: float = 1.08506,
    stop_loss: float = 1.08306,
    take_profit: float = 1.09106,
    planned_rr: float = 3.0,
    estimated_costs: float = 0.38,
    market_snapshot_id: str = "snap-eurusd-1",
    expiration_time: datetime | None = None,
    execution_mode: AccountMode = AccountMode.BACKTEST,
) -> TradeProposal:
    return TradeProposal(
        proposal_id=proposal_id,
        strategy_id=strategy_id,
        strategy_version=strategy_version,
        symbol=symbol,
        side=side,
        entry_type=entry_type,  # type: ignore[arg-type]
        proposed_entry=proposed_entry,
        stop_loss=stop_loss,
        take_profit=take_profit,
        planned_rr=planned_rr,
        estimated_costs=estimated_costs,
        market_snapshot_id=market_snapshot_id,
        evidence=[
            SignalEvidence(
                source_agent="B02_STRUCTURE",
                timeframe=Timeframe.M15,
                signal_type="BOS",
                summary="Bullish BOS above M15 swing high with displacement.",
                confidence=0.82,
            ),
            SignalEvidence(
                source_agent="B04_LIQUIDITY",
                timeframe=Timeframe.H1,
                signal_type="SWEEP",
                summary="Sell-side liquidity swept at London open low.",
                confidence=0.76,
            ),
        ],
        invalidation_condition="Close below 1.08306 invalidates bullish structure.",
        expiration_time=expiration_time or (BASE_NOW + timedelta(minutes=15)),
        execution_mode=execution_mode,
    )


def _fresh_clear_news() -> NewsFilterResult:
    return NewsFilterResult(
        allowed=True,
        reason="No blocking high-impact news in window.",
        data_fresh=True,
        checked_at_utc=BASE_NOW,
        symbol="EURUSD",
        currencies_checked=["EUR", "USD"],
        min_impact="HIGH",
    )


def _make_position(
    position_id: str = "pos-1",
    *,
    symbol: str = "EURUSD",
    side: OrderSide = OrderSide.BUY,
    volume: float = 0.01,
    entry_price: float = 1.08506,
    current_price: float = 1.08506,
    stop_loss: float | None = 1.08306,
    take_profit: float | None = 1.09106,
    unrealized_pnl: float = 0.0,
    account_id: str = "sim-1000",
    account_mode: AccountMode = AccountMode.BACKTEST,
    status: str = "OPEN",
) -> PositionInfo:
    return PositionInfo(
        position_id=position_id,
        account_id=account_id,
        account_mode=account_mode,
        broker_ticket=position_id,
        symbol=symbol,
        side=side,
        volume=volume,
        entry_price=entry_price,
        current_price=current_price,
        stop_loss=stop_loss,
        take_profit=take_profit,
        unrealized_pnl=unrealized_pnl,
        protection_verified=(stop_loss is not None and take_profit is not None),
        status=status,  # type: ignore[arg-type]
        opened_at=BASE_NOW - timedelta(minutes=30),
    )


def _make_token_verifier(risk_engine: RiskEngine) -> Callable[[Any, TradeProposal], bool]:
    def _verify(decision: Any, proposal: TradeProposal) -> bool:
        return risk_engine.verify_decision_token(
            decision,
            proposal_id=proposal.proposal_id,
            volume=getattr(decision, "approved_volume", None),
            sl=proposal.stop_loss,
            tp=proposal.take_profit,
            symbol=proposal.symbol,
            side=proposal.side,
        )

    return _verify


def _wire_execution_engine(
    *,
    risk_engine: RiskEngine,
    mode_guard: ModeGuard | None = None,
    position_mgmt: PositionManagementEngine | None = None,
    journal_engine: TradingJournalEngine | None = None,
    event_bus: EventBus | None = None,
    magic_number: int = OWN_MAGIC,
    clock_fn: Callable[[], datetime] | None = None,
) -> ExecutionEngine:
    clock = clock_fn or (lambda: BASE_NOW)
    pm = position_mgmt or PositionManagementEngine(
        magic_number=magic_number,
        event_bus=event_bus,
        clock=clock,
    )
    return ExecutionEngine(
        mode_guard=mode_guard or ModeGuard(initial_mode=AccountMode.BACKTEST),
        position_mgmt=pm,
        journal_engine=journal_engine,
        event_bus=event_bus,
        magic_number=magic_number,
        token_verifier=_make_token_verifier(risk_engine),
        clock=clock,
    )


def _make_fresh_calendar(events: list[EconomicEvent] | None = None) -> EconomicCalendarEngine:
    cal = EconomicCalendarEngine()
    cal.ingest_events(events or [], fetched_at_utc=BASE_NOW - timedelta(minutes=5))
    return cal


def _eurusd_spec() -> SymbolSpec:
    return default_symbol_specs()["EURUSD"]


def _set_broker_quote(
    broker: SimulatedBrokerAdapter,
    symbol: str = "EURUSD",
    bid: float = 1.08494,
    ask: float = 1.08506,
    ts: datetime | None = None,
) -> None:
    broker.advance_price(symbol, bid=bid, ask=ask, ts=ts or BASE_NOW)


# ---------------------------------------------------------------------------
# 1. Default RiskProfile / RiskPolicy safe $10-$20 micro-capital parameters
# ---------------------------------------------------------------------------


class TestDefaultRiskProfile:
    def test_default_schema_and_factory_match_micro_capital_safe_defaults(self) -> None:
        raw_default = RiskProfile()
        factory_default = create_default_risk_profile()
        policy = RiskEngine().policy

        for obj in (raw_default, factory_default, policy):
            assert obj.risk_per_trade_pct == 0.5
            assert obj.hard_limit_pct == 1.0
            assert obj.daily_loss_halt_pct == 2.0
            assert obj.weekly_loss_halt_pct == 5.0
            assert obj.max_drawdown_halt_pct == 10.0
            assert obj.max_simultaneous_positions == 1
            assert obj.max_new_trades_per_day == 3
            assert obj.min_net_rr == 2.0
            assert obj.news_blackout_enabled is True
            assert obj.require_stop_loss is True
            assert obj.require_take_profit is True

        assert isinstance(policy, RiskPolicy)
        assert policy.hard_risk_limit_pct == 1.0
        assert policy.martingale_enabled is False
        assert policy.averaging_down_enabled is False
        assert policy.grid_averaging_enabled is False
        assert policy.allow_sl_widening is False
        assert policy.allow_cent_mode is False
        assert policy.allow_standard_mode is False

    def test_risk_policy_hard_risk_limit_alias_sync_and_conflict(self) -> None:
        policy = RiskPolicy(hard_risk_limit_pct=0.75)
        assert policy.hard_limit_pct == 0.75
        assert policy.hard_risk_limit_pct == 0.75

        with pytest.raises(ValueError, match="Conflicting"):
            RiskPolicy(hard_limit_pct=1.0, hard_risk_limit_pct=0.5)


# ---------------------------------------------------------------------------
# 2. Micro-capital $15 EURUSD 0.01 lot sizing -> NO_TRADE (never narrows SL)
# ---------------------------------------------------------------------------


class TestPositionSizingMicroAndStandard:
    def test_micro_15_eurusd_min_lot_returns_no_trade_without_narrowing_sl(
        self, sim_broker_15: SimulatedBrokerAdapter
    ) -> None:
        engine = PositionSizingEngine()
        spec = sim_broker_15.get_symbol_spec("EURUSD")
        entry = 1.08506
        sl = 1.08306  # 20 pips = $2.00 gross SL + $0.19 costs = $2.19 at 0.01 lot

        res = engine.calculate_size(
            equity=15.0,
            spec=spec,
            entry_price=entry,
            stop_loss=sl,
            risk_pct=0.5,
            hard_limit_pct=1.0,
            currency_denomination="USD",
            side=OrderSide.BUY,
            spread_points=12.0,
            commission_per_lot=7.0,
            slippage_points=0.0,
            broker=sim_broker_15,
            free_margin=15.0,
        )

        assert res.approved is False
        assert res.action == "NO_TRADE"
        assert res.volume == 0.0
        assert res.risk_budget_usd == pytest.approx(0.075, abs=1e-6)  # 0.5% of $15
        assert res.details["hard_limit_usd"] == pytest.approx(0.15, abs=1e-6)  # 1.0% of $15
        assert res.details["sl_narrowed"] is False
        assert res.details["stop_distance_points"] == pytest.approx(200.0, abs=1e-4)
        assert res.actual_risk_usd == pytest.approx(2.19, abs=1e-6)  # $2.00 + $0.12 + $0.07
        assert res.estimated_cost_usd == pytest.approx(0.19, abs=1e-6)
        assert res.risk_pct_actual == pytest.approx(14.6, abs=1e-4)  # 2.19 / 15 * 100
        assert "VOLUME_MIN_EXCEEDS_RISK_BUDGET" in res.reason

    def test_micro_15_even_tiny_sl_fails_hard_limit_due_to_costs(
        self, sim_broker_15: SimulatedBrokerAdapter
    ) -> None:
        engine = PositionSizingEngine()
        spec = sim_broker_15.get_symbol_spec("EURUSD")
        # Even a 1-pip SL risks $0.10 gross + $0.19 spread/commission = $0.29 > $0.15 hard limit
        res = engine.calculate_size(
            equity=15.0,
            spec=spec,
            entry_price=1.08506,
            stop_loss=1.08496,
            risk_pct=0.5,
            hard_limit_pct=1.0,
            side=OrderSide.BUY,
            spread_points=12.0,
            commission_per_lot=7.0,
            broker=sim_broker_15,
        )
        assert res.approved is False
        assert res.action == "NO_TRADE"
        assert res.volume == 0.0
        assert res.details["sl_narrowed"] is False
        assert res.actual_risk_usd == pytest.approx(0.29, abs=1e-6)

    # 3. $1000 EURUSD sizing -> strict Decimal floor to volume_step, exact cost accounting
    def test_1000_eurusd_strict_decimal_floor_and_exact_costs(
        self, sim_broker_1000: SimulatedBrokerAdapter
    ) -> None:
        engine = PositionSizingEngine()
        spec = sim_broker_1000.get_symbol_spec("EURUSD")

        # 200 pts SL = $200/lot; spread 12 pts = $12/lot; slippage 2 pts = $2/lot; comm = $7/lot
        # total_loss_per_lot = $221.00; budget = 0.5% of $1000 = $5.00
        # raw_volume = 5.0 / 221.0 = 0.02262443... -> strictly floored to 0.02
        res = engine.calculate_size(
            equity=1000.0,
            spec=spec,
            entry_price=1.08506,
            stop_loss=1.08306,
            risk_pct=0.5,
            hard_limit_pct=1.0,
            side=OrderSide.BUY,
            spread_points=12.0,
            commission_per_lot=7.0,
            slippage_points=2.0,
            broker=sim_broker_1000,
            free_margin=1000.0,
        )

        assert res.approved is True
        assert res.action == "TRADE"
        assert res.volume == 0.02
        assert res.risk_budget_usd == pytest.approx(5.0, abs=1e-6)
        assert res.estimated_cost_usd == pytest.approx(0.42, abs=1e-6)  # 0.02 * (12 + 2 + 7)
        assert res.actual_risk_usd == pytest.approx(4.42, abs=1e-6)  # 0.02 * 221.0
        assert res.risk_pct_actual == pytest.approx(0.442, abs=1e-6)
        assert res.details["calc_source"] == "BROKER_CALC_PROFIT"
        assert res.actual_risk_usd <= res.risk_budget_usd

    def test_decimal_floor_never_rounds_up_boundary_volume(self) -> None:
        # Construct case where raw_volume = 0.029999... (must floor to 0.02, NOT 0.03).
        assert floor_volume_to_step(
            Decimal("0.0299999999"),
            Decimal("0.01"),
            Decimal("0.01"),
            Decimal("100.0"),
        ) == Decimal("0.02")

        spec = _eurusd_spec().model_copy(
            update={"spread_typical_points": 0.0, "commission_per_lot_usd": 0.0}
        )
        # 100 pts SL ($100/lot), equity $1000, risk_pct=0.2999 -> budget $2.999 -> raw=0.02999 -> floor=0.02
        res = PositionSizingEngine().calculate_size(
            equity=1000.0,
            spec=spec,
            entry_price=1.08500,
            stop_loss=1.08400,
            risk_pct=0.2999,
            side=OrderSide.BUY,
            spread_points=0.0,
            commission_per_lot=0.0,
            slippage_points=0.0,
        )
        assert res.approved is True
        assert res.volume == 0.02
        assert res.actual_risk_usd == pytest.approx(2.0, abs=1e-6)
        assert res.actual_risk_usd <= res.risk_budget_usd

    def test_side_sl_mismatch_rejected(self) -> None:
        res = PositionSizingEngine().calculate_size(
            equity=1000.0,
            spec=_eurusd_spec(),
            entry_price=1.08500,
            stop_loss=1.08700,  # SL above entry for BUY
            side=OrderSide.BUY,
        )
        assert res.approved is False
        assert res.action == "NO_TRADE"
        assert "SIDE_SL_MISMATCH" in res.reason


# ---------------------------------------------------------------------------
# 4. SLTPEngine: reject SL widening/removal on BUY & SELL + net RR enforcement
# ---------------------------------------------------------------------------


class TestSLTPEngine:
    @pytest.mark.parametrize(
        ("side", "old_sl", "bad_widened_sl", "good_tightened_sl"),
        [
            (OrderSide.BUY, 1.08300, 1.08250, 1.08400),
            (OrderSide.SELL, 1.08700, 1.08750, 1.08600),
        ],
    )
    def test_rejects_sl_widening_and_removal_both_sides(
        self,
        side: OrderSide,
        old_sl: float,
        bad_widened_sl: float,
        good_tightened_sl: float,
    ) -> None:
        engine = SLTPEngine()

        widened = engine.validate_sl_modification(side, old_sl, bad_widened_sl, allow_widening=False)
        assert widened.allowed is False
        assert widened.is_widening is True
        assert widened.rejection_code == "SL_WIDENING_FORBIDDEN"

        for removed_val in (None, 0.0, -1.0):
            removed = engine.validate_sl_modification(side, old_sl, removed_val, allow_widening=False)
            assert removed.allowed is False
            assert removed.rejection_code == "SL_REMOVAL_FORBIDDEN"

        tightened = engine.validate_sl_modification(side, old_sl, good_tightened_sl, allow_widening=False)
        assert tightened.allowed is True
        assert tightened.is_tightening is True
        assert tightened.is_widening is False

        # Attaching an SL to an unprotected position is tightening and allowed.
        attached = engine.validate_sl_modification(side, None, old_sl, allow_widening=False)
        assert attached.allowed is True
        assert attached.is_tightening is True

    def test_enforces_net_rr_after_spread_commission_slippage_and_swap(self) -> None:
        engine = SLTPEngine()
        spec = _eurusd_spec()  # spread 12 pts ($12/lot), comm $7/lot, swap_long -6.5 pts/day

        # Gross RR = 2.1 (100 pts SL vs 210 pts TP), looks fine before costs:
        # gross_risk=$100, gross_reward=$210, costs=$12+$7+$5=$24 -> net_rr = (210-24)/(100+24) = 1.5 < 2.0
        res_fail = engine.validate_sl_tp(
            side=OrderSide.BUY,
            entry_price=1.08500,
            stop_loss=1.08400,
            take_profit=1.08710,
            spec=spec,
            min_net_rr=2.0,
            spread_points=12.0,
            commission_per_lot=7.0,
            slippage_points=5.0,
            volume=1.0,
        )
        assert res_fail.valid is False
        assert res_fail.gross_rr == pytest.approx(2.1, abs=1e-3)
        assert res_fail.net_rr == pytest.approx(1.5, abs=1e-3)
        assert res_fail.total_cost_usd == pytest.approx(24.0, abs=1e-4)
        assert "INSUFFICIENT_NET_RR" in res_fail.rejection_codes

        # Now compute exact TP achieving net RR >= 2.0 with 1 day holding swap debit.
        swap_usd = estimate_swap_allowance_usd(
            spec, OrderSide.BUY, volume=1.0, holding_days=1.0, reference_price=1.08500
        )
        assert swap_usd == pytest.approx(6.5, abs=1e-4)
        # Positive swap credit (SELL swap_short=+1.2) must be clamped to 0.0.
        assert estimate_swap_allowance_usd(
            spec, OrderSide.SELL, volume=1.0, holding_days=1.0, reference_price=1.08500
        ) == 0.0

        tp = engine.calculate_tp_for_net_rr(
            side=OrderSide.BUY,
            entry_price=1.08500,
            stop_loss=1.08400,
            target_net_rr=2.0,
            spec=spec,
            spread_points=12.0,
            commission_per_lot=7.0,
            slippage_points=5.0,
            swap_allowance_per_lot_usd=swap_usd,
        )
        res_pass = engine.validate_sl_tp(
            side=OrderSide.BUY,
            entry_price=1.08500,
            stop_loss=1.08400,
            take_profit=tp,
            spec=spec,
            min_net_rr=2.0,
            spread_points=12.0,
            commission_per_lot=7.0,
            slippage_points=5.0,
            holding_days=1.0,
            volume=1.0,
        )
        assert res_pass.valid is True
        assert res_pass.net_rr >= 2.0

    def test_stops_level_and_side_inconsistency_rejected(self) -> None:
        engine = SLTPEngine()
        spec = _eurusd_spec()  # stops_level_points=10 (0.00010)
        res = engine.validate_sl_tp(
            side=OrderSide.SELL,
            entry_price=1.08500,
            stop_loss=1.08505,  # only 5 pts < 10 pts
            take_profit=1.08200,
            spec=spec,
            min_net_rr=2.0,
        )
        assert res.valid is False
        assert "STOPS_LEVEL_VIOLATION" in res.rejection_codes


# ---------------------------------------------------------------------------
# 5. MarginCostEngine & PortfolioEngine
# ---------------------------------------------------------------------------


class TestMarginCostAndPortfolio:
    def test_margin_cost_free_margin_buffer_and_spread_spike_rejection(self) -> None:
        engine = MarginCostEngine()
        spec = _eurusd_spec()

        # 0.80 lots at 1:100 leverage requires ~$868 margin on $1000 equity -> buffer ~13.2% < 20%
        res_buffer = engine.evaluate(
            spec=spec,
            side=OrderSide.BUY,
            volume=0.80,
            entry_price=1.08500,
            equity=1000.0,
            free_margin=1000.0,
            leverage=100,
            spread_points=45.0,  # spread spike > 30.0 ceiling
            max_spread_points=30.0,
            min_free_margin_buffer_pct=20.0,
        )
        assert res_buffer.approved is False
        assert "FREE_MARGIN_BUFFER_BREACH" in res_buffer.rejection_codes
        assert "SPREAD_EXCEEDS_CEILING" in res_buffer.rejection_codes
        assert res_buffer.free_margin_buffer_pct < 20.0

        # Exceeding free margin outright -> INSUFFICIENT_FREE_MARGIN
        res_no_margin = engine.evaluate(
            spec=spec,
            side=OrderSide.BUY,
            volume=1.0,
            entry_price=1.08500,
            equity=1000.0,
            free_margin=500.0,
            leverage=100,
            spread_points=12.0,
            max_spread_points=30.0,
        )
        assert res_no_margin.approved is False
        assert "INSUFFICIENT_FREE_MARGIN" in res_no_margin.rejection_codes

        # Healthy position passes with exact cost breakdown.
        res_ok = engine.evaluate(
            spec=spec,
            side=OrderSide.BUY,
            volume=0.02,
            entry_price=1.08500,
            equity=1000.0,
            free_margin=1000.0,
            leverage=100,
            spread_points=12.0,
            max_spread_points=30.0,
            commission_per_lot=7.0,
            slippage_points=2.0,
        )
        assert res_ok.approved is True
        assert res_ok.costs.spread_cost_usd == pytest.approx(0.24, abs=1e-6)
        assert res_ok.costs.commission_usd == pytest.approx(0.14, abs=1e-6)
        assert res_ok.costs.slippage_cost_usd == pytest.approx(0.04, abs=1e-6)
        assert res_ok.costs.total_cost_usd == pytest.approx(0.42, abs=1e-6)

    def test_portfolio_correlation_and_anti_patterns(self) -> None:
        engine = PortfolioEngine()
        specs = default_symbol_specs()

        assert "USD_SHORT_MAJORS" in get_correlation_groups("EURUSDm")
        assert "USD_SHORT_MAJORS" in get_correlation_groups("GBPUSD")

        open_eur = _make_position(
            "pos-eur",
            symbol="EURUSD",
            side=OrderSide.BUY,
            volume=0.02,
            entry_price=1.08600,
            current_price=1.08450,
            stop_loss=1.08300,
            unrealized_pnl=-3.0,
        )

        # Correlation check: BUY GBPUSD shares SHORT USD with open BUY EURUSD.
        corr_res = engine.evaluate_portfolio(
            symbol="GBPUSD",
            side=OrderSide.BUY,
            entry_price=1.26500,
            volume=0.01,
            proposed_risk_usd=2.0,
            equity=1000.0,
            open_positions=[open_eur],
            spec=specs["GBPUSD"],
            spec_map=specs,
            max_open_risk_pct=1.0,
            max_correlated_positions=1,
        )
        assert corr_res.approved is False
        assert "CORRELATION_LIMIT_EXCEEDED" in corr_res.rejection_codes
        assert "pos-eur" in corr_res.correlated_positions
        assert "SHARED_SHORT_USD" in corr_res.correlation_groups_hit

        # Averaging-down + Martingale + Grid detection on same-side adverse add near entry.
        anti_res = engine.evaluate_portfolio(
            symbol="EURUSD",
            side=OrderSide.BUY,
            entry_price=1.08570,  # adverse (below 1.08600) and within 50 pts grid spacing
            volume=0.04,  # doubled relative to 0.02
            proposed_risk_usd=4.0,
            equity=1000.0,
            open_positions=[open_eur],
            spec=specs["EURUSD"],
            spec_map=specs,
            max_open_risk_pct=5.0,
            max_correlated_positions=5,
            martingale_enabled=False,
            averaging_down_enabled=False,
            grid_averaging_enabled=False,
            grid_spacing_points=50.0,
        )
        assert anti_res.approved is False
        assert "AVERAGING_DOWN_FORBIDDEN" in anti_res.rejection_codes
        assert "MARTINGALE_FORBIDDEN" in anti_res.rejection_codes
        assert "GRID_AVERAGING_FORBIDDEN" in anti_res.rejection_codes

        # Post-loss martingale detection even when no position is currently open.
        post_loss_res = engine.evaluate_portfolio(
            symbol="EURUSD",
            side=OrderSide.BUY,
            entry_price=1.08500,
            volume=0.03,
            proposed_risk_usd=3.0,
            equity=1000.0,
            open_positions=[],
            spec=specs["EURUSD"],
            last_closed_trade_volume=0.01,
            last_closed_trade_pnl=-2.50,
            last_closed_symbol="EURUSD",
        )
        assert post_loss_res.approved is False
        assert "MARTINGALE_FORBIDDEN" in post_loss_res.rejection_codes


# ---------------------------------------------------------------------------
# 6. RiskEngine (AEGIS): all 18 non-short-circuiting checks + HMAC signing
# ---------------------------------------------------------------------------


class TestRiskEngineAEGIS:
    def _acct(self, *, mode: AccountMode = AccountMode.BACKTEST, equity: float = 1000.0) -> AccountInfo:
        return AccountInfo(
            account_id="sim-1000",
            label="Sim 1000",
            mode=mode,
            currency="USD",
            balance=equity,
            equity=equity,
            free_margin=equity,
            leverage=100,
        )

    def test_approves_valid_proposal_with_all_18_checks_and_hmac_binding(
        self, sim_broker_1000: SimulatedBrokerAdapter
    ) -> None:
        _set_broker_quote(sim_broker_1000)
        risk = RiskEngine(economic_calendar=_make_fresh_calendar())
        proposal = _make_proposal()
        decision = risk.evaluate_proposal(
            proposal,
            self._acct(),
            sim_broker_1000.get_symbol_spec("EURUSD"),
            _make_snapshot(),
            broker=sim_broker_1000,
            now_utc=BASE_NOW,
        )
        assert isinstance(decision, SignedRiskDecision)
        assert decision.approved is True
        assert len(decision.checks) == 18
        assert all(c.passed for c in decision.checks)
        assert decision.rejection_codes == []
        assert decision.approved_volume == 0.02
        assert decision.approval_signature != ""

        # Valid token verification succeeds.
        assert risk.verify_decision_token(
            decision,
            proposal_id=proposal.proposal_id,
            volume=0.02,
            sl=proposal.stop_loss,
            tp=proposal.take_profit,
            symbol=proposal.symbol,
            side=proposal.side,
        ) is True

        # Tampering ANY bound field (volume, SL, TP, symbol, side, proposal_id) fails verification.
        assert risk.verify_decision_token(decision, volume=0.03) is False
        assert risk.verify_decision_token(decision, sl=1.08200) is False
        assert risk.verify_decision_token(decision, tp=1.09500) is False
        assert risk.verify_decision_token(decision, symbol="GBPUSD") is False
        assert risk.verify_decision_token(decision, side=OrderSide.SELL) is False
        assert risk.verify_decision_token(decision, proposal_id="prop-tampered") is False

        # Mutated decision copies also fail HMAC verification even with no override kwargs.
        for update in (
            {"approved_volume": 0.05},
            {"effective_stop_loss": 1.08100},
            {"effective_take_profit": 1.09900},
            {"symbol": "GBPUSD"},
            {"side": OrderSide.SELL},
            {"proposal_id": "prop-other"},
        ):
            tampered = decision.model_copy(update=update)
            assert risk.verify_decision_token(tampered) is False

        # Wrong secret key rejects genuine decision.
        assert verify_decision_token(
            decision,
            secret="wrong-secret-key",
            proposal_id=proposal.proposal_id,
            volume=decision.approved_volume,
            sl=decision.effective_stop_loss,
            tp=decision.effective_take_profit,
            symbol=decision.symbol,
            side=decision.side,
        ) is False

    def test_all_18_checks_run_without_short_circuiting(self) -> None:
        risk = RiskEngine()  # no calendar attached -> NEWS_DATA_MISSING
        risk.activate_kill_switch("Manual emergency halt", triggered_by="OPERATOR")
        proposal = _make_proposal(
            execution_mode=AccountMode.CENT,
            expiration_time=BASE_NOW - timedelta(minutes=5),
        )
        decision = risk.evaluate_proposal(
            proposal,
            self._acct(mode=AccountMode.CENT, equity=1000.0),
            _eurusd_spec(),
            None,  # missing + stale snapshot
            risk_state=RiskAccountState(
                daily_loss_pct=2.5,
                weekly_loss_pct=6.0,
                drawdown_pct=12.0,
                trades_today=3,
                consecutive_losses=3,
                last_loss_at_utc=BASE_NOW - timedelta(minutes=10),
            ),
            now_utc=BASE_NOW,
        )

        assert decision.approved is False
        assert len(decision.checks) == 18
        codes = set(decision.rejection_codes)
        assert {
            "KILL_SWITCH_ACTIVE",
            "CENT_MODE_LOCKED",
            "PROPOSAL_EXPIRED",
            "STALE_MARKET_DATA",
            "MISSING_MARKET_DATA",
            "NEWS_DATA_MISSING",
            "DAILY_LOSS_HALT",
            "WEEKLY_LOSS_HALT",
            "MAX_DRAWDOWN_HALT",
            "MAX_TRADES_PER_DAY_REACHED",
            "CONSECUTIVE_LOSS_COOLDOWN",
        }.issubset(codes)

    @pytest.mark.parametrize(
        ("kwargs", "expected_code"),
        [
            ({"daily_loss_pct": 2.0}, "DAILY_LOSS_HALT"),
            ({"weekly_loss_pct": 5.0}, "WEEKLY_LOSS_HALT"),
            ({"drawdown_pct": 10.0}, "MAX_DRAWDOWN_HALT"),
            ({"trades_today": 3}, "MAX_TRADES_PER_DAY_REACHED"),
            (
                {"consecutive_losses": 3, "last_loss_at_utc": BASE_NOW - timedelta(minutes=20)},
                "CONSECUTIVE_LOSS_COOLDOWN",
            ),
        ],
    )
    def test_individual_halts_and_cooldowns_block_entries(
        self, kwargs: dict[str, Any], expected_code: str
    ) -> None:
        risk = RiskEngine(economic_calendar=_make_fresh_calendar())
        decision = risk.evaluate_proposal(
            _make_proposal(),
            self._acct(),
            _eurusd_spec(),
            _make_snapshot(),
            risk_state=RiskAccountState(**kwargs),
            now_utc=BASE_NOW,
        )
        assert decision.approved is False
        assert len(decision.checks) == 18
        assert expected_code in decision.rejection_codes

    def test_news_blackout_missing_calendar_and_stale_snapshot_block(self) -> None:
        # Active HIGH-impact USD news event inside blackout window.
        nfp_event = EconomicEvent(
            event_id="evt-nfp",
            timestamp_utc=BASE_NOW + timedelta(minutes=10),
            currency="USD",
            title="US Non-Farm Payrolls",
            impact="HIGH",
            blackout_minutes_before=30,
            blackout_minutes_after=15,
        )
        risk_news = RiskEngine(economic_calendar=_make_fresh_calendar([nfp_event]))
        d_news = risk_news.evaluate_proposal(
            _make_proposal(),
            self._acct(),
            _eurusd_spec(),
            _make_snapshot(),
            now_utc=BASE_NOW,
        )
        assert d_news.approved is False
        assert "NEWS_BLACKOUT_ACTIVE" in d_news.rejection_codes

        # Missing calendar fails closed.
        risk_no_cal = RiskEngine()
        d_missing = risk_no_cal.evaluate_proposal(
            _make_proposal(),
            self._acct(),
            _eurusd_spec(),
            _make_snapshot(),
            now_utc=BASE_NOW,
        )
        assert d_missing.approved is False
        assert "NEWS_DATA_MISSING" in d_missing.rejection_codes

        # Stale snapshot blocked.
        d_stale = RiskEngine(economic_calendar=_make_fresh_calendar()).evaluate_proposal(
            _make_proposal(),
            self._acct(),
            _eurusd_spec(),
            _make_snapshot(ts=BASE_NOW - timedelta(seconds=600)),
            now_utc=BASE_NOW,
        )
        assert d_stale.approved is False
        assert "STALE_MARKET_DATA" in d_stale.rejection_codes

    def test_standard_mode_locked_by_default_and_kill_switch_reset_requires_auth(self) -> None:
        risk = RiskEngine(economic_calendar=_make_fresh_calendar())
        d_std = risk.evaluate_proposal(
            _make_proposal(execution_mode=AccountMode.STANDARD),
            self._acct(mode=AccountMode.STANDARD),
            _eurusd_spec(),
            _make_snapshot(),
            now_utc=BASE_NOW,
        )
        assert d_std.approved is False
        assert "STANDARD_MODE_LOCKED" in d_std.rejection_codes

        risk.activate_kill_switch("Drawdown spike", triggered_by="AEGIS")
        assert risk.is_kill_switch_active is True
        with pytest.raises(ValueError, match="authorized_by"):
            risk.reset_kill_switch(authorized_by="", confirmation_token="TOK-1")
        with pytest.raises(ValueError, match="confirmation_token"):
            risk.reset_kill_switch(authorized_by="david", confirmation_token="")
        risk.reset_kill_switch(authorized_by="david", confirmation_token="ACK-RESET-1")
        assert risk.is_kill_switch_active is False


# ---------------------------------------------------------------------------
# 7. ExecutionEngine (STRIKE) + RiskEngine (AEGIS) token integration
# ---------------------------------------------------------------------------


class TestExecutionTokenAndPreflight:
    def test_unapproved_tampered_experimental_demo_and_duplicate_idempotency(
        self, sim_broker_1000: SimulatedBrokerAdapter
    ) -> None:
        _set_broker_quote(sim_broker_1000)
        risk = RiskEngine(economic_calendar=_make_fresh_calendar())
        journal = TradingJournalEngine(persist=False)
        exec_engine = _wire_execution_engine(risk_engine=risk, journal_engine=journal)
        proposal = _make_proposal(proposal_id="prop-exec-1")
        acct = sim_broker_1000.get_account_info().to_account_info()
        spec = sim_broker_1000.get_symbol_spec("EURUSD")
        snap = _make_snapshot()

        # 1) Missing decision rejected.
        with pytest.raises(InvalidRiskApprovalError) as exc_none:
            exec_engine.execute_proposal(
                proposal,
                None,
                broker=sim_broker_1000,
                market_data_timestamp=BASE_NOW,
                now_utc=BASE_NOW,
            )
        assert exc_none.value.error_code == "MISSING_RISK_DECISION"

        # 2) Unapproved RiskDecision rejected.
        rejected_dec = risk.evaluate_proposal(
            proposal,
            acct,
            spec,
            snap,
            news_result=_fresh_clear_news(),
            risk_state=RiskAccountState(daily_loss_pct=5.0),
            now_utc=BASE_NOW,
        )
        assert rejected_dec.approved is False
        with pytest.raises(InvalidRiskApprovalError) as exc_unapp:
            exec_engine.execute_proposal(
                proposal,
                rejected_dec,
                broker=sim_broker_1000,
                market_data_timestamp=BASE_NOW,
                now_utc=BASE_NOW,
            )
        assert exc_unapp.value.error_code == "RISK_DECISION_NOT_APPROVED"

        # 3) Valid signed decision tampered on volume/SL/TP/side/symbol fails token check.
        approved_dec = risk.evaluate_proposal(
            proposal,
            acct,
            spec,
            snap,
            broker=sim_broker_1000,
            now_utc=BASE_NOW,
        )
        assert approved_dec.approved is True
        for tamper_update in (
            {"approved_volume": 0.04},
            {"effective_stop_loss": 1.08206},
            {"effective_take_profit": 1.09506},
            {"side": OrderSide.SELL},
        ):
            tampered = approved_dec.model_copy(update=tamper_update)
            with pytest.raises(InvalidRiskApprovalError) as exc_tamp:
                exec_engine.execute_proposal(
                    proposal,
                    tampered,
                    broker=sim_broker_1000,
                    market_data_timestamp=BASE_NOW,
                    now_utc=BASE_NOW,
                )
            assert exc_tamp.value.error_code == "RISK_TOKEN_INVALID"

        # Zero orders sent after all rejected attempts.
        assert sim_broker_1000.get_positions(own_magic_only=False) == []

        # 4) Valid execution succeeds once and logs journal entry.
        report = exec_engine.execute_proposal(
            proposal,
            approved_dec,
            broker=sim_broker_1000,
            market_data_timestamp=BASE_NOW,
            now_utc=BASE_NOW,
        )
        assert report.status == ExecutionStatus.FILLED
        assert report.filled_volume == 0.02
        assert report.protection_verified is True
        assert report.broker_ticket is not None
        assert len(report.preflight_checks) == 11
        assert all(c.passed for c in report.preflight_checks)
        assert len(journal.list_entries(outcome="OPEN")) == 1

        # 5) Duplicate proposal / idempotency key blocked.
        with pytest.raises(DuplicateOrderError) as exc_dup:
            exec_engine.execute_proposal(
                proposal,
                approved_dec,
                broker=sim_broker_1000,
                market_data_timestamp=BASE_NOW,
                now_utc=BASE_NOW,
            )
        assert exc_dup.value.error_code == "DUPLICATE_ORDER"
        assert len(sim_broker_1000.get_positions(own_magic_only=True)) == 1

    def test_experimental_strategy_blocked_in_live_demo_mode(self) -> None:
        demo_broker = SimulatedBrokerAdapter(
            account_id="demo-1000",
            label="Demo Account",
            initial_balance=1000.0,
            account_mode=AccountMode.DEMO,
            trade_mode=BrokerTradeMode.DEMO,
        )
        demo_broker.initialize()
        _set_broker_quote(demo_broker)

        risk = RiskEngine(economic_calendar=_make_fresh_calendar())
        exec_engine = _wire_execution_engine(
            risk_engine=risk,
            mode_guard=ModeGuard(initial_mode=AccountMode.DEMO),
        )
        proposal = _make_proposal(
            proposal_id="prop-demo-exp",
            execution_mode=AccountMode.DEMO,
        )
        decision = risk.evaluate_proposal(
            proposal,
            demo_broker.get_account_info().to_account_info(),
            demo_broker.get_symbol_spec("EURUSD"),
            _make_snapshot(),
            broker=demo_broker,
            now_utc=BASE_NOW,
        )
        assert decision.approved is True

        with pytest.raises(ExecutionSafetyError) as exc:
            exec_engine.execute_proposal(
                proposal,
                decision,
                broker=demo_broker,
                strategy_status=StrategyStatus.EXPERIMENTAL,
                market_data_timestamp=BASE_NOW,
                now_utc=BASE_NOW,
            )
        assert exc.value.failed_check == "strategy_status_check"
        assert demo_broker.get_positions(own_magic_only=False) == []


# ---------------------------------------------------------------------------
# 8. Ambiguous fill reconciliation (no double order_send) & timeout lock
# ---------------------------------------------------------------------------


class TestAmbiguousExecutionHandling:
    def test_inject_ambiguous_fill_reconciles_without_second_order_send(
        self,
        sim_broker_1000: SimulatedBrokerAdapter,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _set_broker_quote(sim_broker_1000)
        sim_broker_1000.set_faults(inject_ambiguous_fill=True)

        send_calls = {"count": 0}
        orig_send = sim_broker_1000.order_send

        def _counting_send(req: Any) -> BrokerOrderResult:
            send_calls["count"] += 1
            return orig_send(req)

        monkeypatch.setattr(sim_broker_1000, "order_send", _counting_send)

        risk = RiskEngine(economic_calendar=_make_fresh_calendar())
        exec_engine = _wire_execution_engine(risk_engine=risk)
        proposal = _make_proposal(proposal_id="prop-ambig-fill")
        decision = risk.evaluate_proposal(
            proposal,
            sim_broker_1000.get_account_info().to_account_info(),
            sim_broker_1000.get_symbol_spec("EURUSD"),
            _make_snapshot(),
            broker=sim_broker_1000,
            now_utc=BASE_NOW,
        )

        report = exec_engine.execute_proposal(
            proposal,
            decision,
            broker=sim_broker_1000,
            market_data_timestamp=BASE_NOW,
            now_utc=BASE_NOW,
        )
        assert send_calls["count"] == 1
        assert report.status == ExecutionStatus.RECONCILED_FILLED
        assert report.ambiguous_reconciled is True
        assert report.protection_verified is True
        assert len(sim_broker_1000.get_positions(own_magic_only=True)) == 1
        assert report.broker_ticket is not None

        # Retrying the same proposal must be rejected without calling order_send again.
        sim_broker_1000.clear_faults()
        with pytest.raises(DuplicateOrderError):
            exec_engine.execute_proposal(
                proposal,
                decision,
                broker=sim_broker_1000,
                market_data_timestamp=BASE_NOW,
                now_utc=BASE_NOW,
            )
        assert send_calls["count"] == 1

    def test_unconfirmed_timeout_locks_as_ambiguous_unconfirmed(
        self,
        sim_broker_1000: SimulatedBrokerAdapter,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _set_broker_quote(sim_broker_1000)
        sim_broker_1000.set_faults(inject_timeout=True)

        send_calls = {"count": 0}
        orig_send = sim_broker_1000.order_send

        def _counting_send(req: Any) -> BrokerOrderResult:
            send_calls["count"] += 1
            return orig_send(req)

        monkeypatch.setattr(sim_broker_1000, "order_send", _counting_send)

        risk = RiskEngine(economic_calendar=_make_fresh_calendar())
        exec_engine = _wire_execution_engine(risk_engine=risk)
        proposal = _make_proposal(proposal_id="prop-ambig-timeout")
        decision = risk.evaluate_proposal(
            proposal,
            sim_broker_1000.get_account_info().to_account_info(),
            sim_broker_1000.get_symbol_spec("EURUSD"),
            _make_snapshot(),
            broker=sim_broker_1000,
            now_utc=BASE_NOW,
        )

        report = exec_engine.execute_proposal(
            proposal,
            decision,
            broker=sim_broker_1000,
            market_data_timestamp=BASE_NOW,
            now_utc=BASE_NOW,
        )
        assert send_calls["count"] == 1
        assert report.status == ExecutionStatus.AMBIGUOUS_UNCONFIRMED
        assert report.error_code == "AMBIGUOUS_UNCONFIRMED"
        assert proposal.proposal_id in exec_engine.ambiguous_proposal_ids
        assert EventType.SYSTEM_DEGRADED.value in report.events_emitted

        # Subsequent retry must stay locked out.
        sim_broker_1000.clear_faults()
        with pytest.raises(DuplicateOrderError):
            exec_engine.execute_proposal(
                proposal,
                decision,
                broker=sim_broker_1000,
                market_data_timestamp=BASE_NOW,
                now_utc=BASE_NOW,
            )
        assert send_calls["count"] == 1


# ---------------------------------------------------------------------------
# 9. Missing SL/TP auto-repair via order_modify & safe close_position recovery
# ---------------------------------------------------------------------------


class TestMissingProtectionRepairAndRecovery:
    def test_inject_missing_sl_tp_repairs_via_order_modify(
        self, sim_broker_1000: SimulatedBrokerAdapter
    ) -> None:
        _set_broker_quote(sim_broker_1000)
        sim_broker_1000.set_faults(inject_missing_sl_tp=True)

        risk = RiskEngine(economic_calendar=_make_fresh_calendar())
        exec_engine = _wire_execution_engine(risk_engine=risk)
        proposal = _make_proposal(proposal_id="prop-repair-ok")
        decision = risk.evaluate_proposal(
            proposal,
            sim_broker_1000.get_account_info().to_account_info(),
            sim_broker_1000.get_symbol_spec("EURUSD"),
            _make_snapshot(),
            broker=sim_broker_1000,
            now_utc=BASE_NOW,
        )

        report = exec_engine.execute_proposal(
            proposal,
            decision,
            broker=sim_broker_1000,
            market_data_timestamp=BASE_NOW,
            now_utc=BASE_NOW,
        )
        assert report.status == ExecutionStatus.FILLED
        assert report.protection_repaired is True
        assert report.protection_verified is True
        assert report.recovery_closed is False
        assert report.stop_loss == pytest.approx(proposal.stop_loss)
        assert report.take_profit == pytest.approx(proposal.take_profit)
        assert EventType.PROTECTION_FAILED.value in report.events_emitted
        assert EventType.PROTECTION_VERIFIED.value in report.events_emitted

        open_pos = sim_broker_1000.get_positions(own_magic_only=True)
        assert len(open_pos) == 1
        assert open_pos[0].stop_loss == pytest.approx(proposal.stop_loss)
        assert open_pos[0].take_profit == pytest.approx(proposal.take_profit)

    def test_inject_missing_sl_tp_when_modify_fails_closes_position_and_emits_event(
        self,
        sim_broker_1000: SimulatedBrokerAdapter,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _set_broker_quote(sim_broker_1000)
        sim_broker_1000.set_faults(inject_missing_sl_tp=True)

        modify_calls = {"count": 0}

        def _failing_modify(*_args: Any, **_kwargs: Any) -> BrokerOrderResult:
            modify_calls["count"] += 1
            return BrokerOrderResult(
                order_id="ORD-FAIL",
                order_request_id="",
                status="REJECTED",
                retcode=10016,
                error_code="INVALID_STOPS",
                error_message="Simulated order_modify failure",
            )

        monkeypatch.setattr(sim_broker_1000, "order_modify", _failing_modify)

        risk = RiskEngine(economic_calendar=_make_fresh_calendar())
        exec_engine = _wire_execution_engine(risk_engine=risk)
        proposal = _make_proposal(proposal_id="prop-repair-fail")
        decision = risk.evaluate_proposal(
            proposal,
            sim_broker_1000.get_account_info().to_account_info(),
            sim_broker_1000.get_symbol_spec("EURUSD"),
            _make_snapshot(),
            broker=sim_broker_1000,
            now_utc=BASE_NOW,
        )

        report = exec_engine.execute_proposal(
            proposal,
            decision,
            broker=sim_broker_1000,
            market_data_timestamp=BASE_NOW,
            now_utc=BASE_NOW,
        )
        assert modify_calls["count"] == 1
        assert report.status == ExecutionStatus.CLOSED_UNPROTECTED_RECOVERY
        assert report.protection_verified is False
        assert report.protection_repaired is False
        assert report.recovery_closed is True
        assert report.error_code == "UNPROTECTED_RECOVERY_CLOSED"
        assert EventType.PROTECTION_FAILED.value in report.events_emitted
        assert EventType.POSITION_CLOSED.value in report.events_emitted
        assert sim_broker_1000.get_positions(own_magic_only=False) == []


# ---------------------------------------------------------------------------
# 10. Foreign-magic manual position isolation & emergency_close authorization
# ---------------------------------------------------------------------------


class TestForeignMagicIsolationAndEmergencyClose:
    def test_manual_foreign_magic_untouched_and_empty_auth_rejected(
        self,
        sim_broker_1000: SimulatedBrokerAdapter,
        make_order_request: Callable[..., Any],
    ) -> None:
        _set_broker_quote(sim_broker_1000)

        # Open a manual/foreign-magic position (magic=0) without SL/TP.
        manual_req = make_order_request(
            symbol="GBPUSD",
            side=OrderSide.BUY,
            volume=0.01,
            stop_loss=1.26000,
            take_profit=1.27500,
            account_id=sim_broker_1000.get_account_info().account_id,
            magic_number=FOREIGN_MAGIC,
            comment="MANUAL_USER_TRADE",
            idempotency_key="manual-1",
        )
        manual_fill = sim_broker_1000.order_send(manual_req)
        assert manual_fill.status == "FILLED"
        manual_ticket = manual_fill.broker_ticket

        # Open a NEXUS-owned position through ExecutionEngine.
        risk = RiskEngine(economic_calendar=_make_fresh_calendar())
        exec_engine = _wire_execution_engine(risk_engine=risk)
        proposal = _make_proposal(proposal_id="prop-own-emerg")
        decision = risk.evaluate_proposal(
            proposal,
            sim_broker_1000.get_account_info().to_account_info(),
            sim_broker_1000.get_symbol_spec("EURUSD"),
            _make_snapshot(),
            broker=sim_broker_1000,
            now_utc=BASE_NOW,
        )
        own_report = exec_engine.execute_proposal(
            proposal,
            decision,
            broker=sim_broker_1000,
            market_data_timestamp=BASE_NOW,
            now_utc=BASE_NOW,
        )
        assert own_report.status == ExecutionStatus.FILLED

        # Reconcile ignores the foreign manual position completely.
        recon = exec_engine.position_mgmt.reconcile_with_broker(sim_broker_1000)
        assert recon.is_clean is True
        assert recon.matched_tickets == [own_report.broker_ticket]
        assert recon.foreign_positions_ignored == 1
        assert recon.unprotected_positions == []

        # Empty authorized_by is rejected before closing anything.
        for bad_actor in ("", "   "):
            with pytest.raises(ControlStateError) as exc_auth:
                exec_engine.emergency_close(
                    sim_broker_1000,
                    authorized_by=bad_actor,
                    reason="Risk drill",
                )
            assert exc_auth.value.error_code == "EMERGENCY_AUTH_REQUIRED"
        assert len(sim_broker_1000.get_positions(own_magic_only=False)) == 2

        # Authorized emergency_close closes ONLY NEXUS-owned position; manual stays untouched.
        close_report = exec_engine.emergency_close(
            sim_broker_1000,
            authorized_by="david",
            reason="Operator emergency stop drill",
        )
        assert close_report.all_closed is True
        assert close_report.attempted_count == 1
        assert close_report.closed_count == 1
        assert close_report.foreign_positions_untouched == 1

        remaining = sim_broker_1000.get_positions(own_magic_only=False)
        assert len(remaining) == 1
        assert remaining[0].broker_ticket == manual_ticket
        assert remaining[0].magic_number == FOREIGN_MAGIC


# ---------------------------------------------------------------------------
# 11. pause_new_entries keeps RADAR monitoring active (BE/trail, recovery, drift)
# ---------------------------------------------------------------------------


class TestPauseMonitoringRecoveryAndDrift:
    def test_pause_blocks_new_entries_while_radar_manages_be_trailing_and_drift(
        self, sim_broker_1000: SimulatedBrokerAdapter
    ) -> None:
        _set_broker_quote(sim_broker_1000, bid=1.08494, ask=1.08506)
        risk = RiskEngine(economic_calendar=_make_fresh_calendar())
        pm = PositionManagementEngine(
            magic_number=OWN_MAGIC,
            break_even_rule=BreakEvenRule(enabled=True, trigger_rr=1.0, offset_points=2.0),
            trailing_stop_rule=TrailingStopRule(
                enabled=True,
                activation_rr=1.5,
                trail_distance_points=100.0,
                step_points=5.0,
            ),
            clock=lambda: BASE_NOW,
        )
        exec_engine = _wire_execution_engine(risk_engine=risk, position_mgmt=pm)

        p1 = _make_proposal(
            proposal_id="prop-radar-1",
            proposed_entry=1.08506,
            stop_loss=1.08306,  # risk = 0.00200 (200 pts)
            take_profit=1.09106,  # reward = 0.00600
        )
        d1 = risk.evaluate_proposal(
            p1,
            sim_broker_1000.get_account_info().to_account_info(),
            sim_broker_1000.get_symbol_spec("EURUSD"),
            _make_snapshot(),
            broker=sim_broker_1000,
            now_utc=BASE_NOW,
        )
        r1 = exec_engine.execute_proposal(
            p1,
            d1,
            broker=sim_broker_1000,
            market_data_timestamp=BASE_NOW,
            now_utc=BASE_NOW,
        )
        ticket = r1.broker_ticket
        assert ticket is not None

        # Pause new entries; monitoring must stay active.
        state = exec_engine.pause_new_entries("Scheduled maintenance")
        assert state.entries_paused is True
        assert state.monitoring_active is True
        assert pm.entries_paused is True
        assert pm.monitoring_active is True

        # New entry is rejected while paused.
        p2 = _make_proposal(proposal_id="prop-blocked-paused")
        d2 = risk.evaluate_proposal(
            p2,
            sim_broker_1000.get_account_info().to_account_info(),
            sim_broker_1000.get_symbol_spec("EURUSD"),
            _make_snapshot(),
            broker=sim_broker_1000,
            now_utc=BASE_NOW,
        )
        with pytest.raises(ControlStateError) as exc_pause:
            exec_engine.execute_proposal(
                p2,
                d2,
                broker=sim_broker_1000,
                market_data_timestamp=BASE_NOW,
                now_utc=BASE_NOW,
            )
        assert exc_pause.value.error_code == "ENTRIES_PAUSED"

        # Advance price to +1.0R (1.08706) -> RADAR moves SL to break-even (1.08508).
        _set_broker_quote(sim_broker_1000, bid=1.08710, ask=1.08722, ts=BASE_NOW + timedelta(minutes=5))
        be_actions = pm.monitor_cycle(sim_broker_1000, now_utc=BASE_NOW + timedelta(minutes=5))
        assert any(a.action == "SL_UPDATED_BE" and a.new_stop_loss == pytest.approx(1.08508) for a in be_actions)

        # Advance price to +2.0R (1.08906) -> trailing stop tightens SL to 1.08806 (peak - 100 pts).
        _set_broker_quote(sim_broker_1000, bid=1.08906, ask=1.08918, ts=BASE_NOW + timedelta(minutes=10))
        tr_actions = pm.monitor_cycle(sim_broker_1000, now_utc=BASE_NOW + timedelta(minutes=10))
        assert any(
            a.action == "SL_UPDATED_TRAILING" and a.new_stop_loss == pytest.approx(1.08806)
            for a in tr_actions
        )

        # Retrace price downward -> trailing SL MUST NOT widen!
        _set_broker_quote(sim_broker_1000, bid=1.08830, ask=1.08842, ts=BASE_NOW + timedelta(minutes=15))
        pm.monitor_cycle(sim_broker_1000, now_utc=BASE_NOW + timedelta(minutes=15))
        broker_pos = sim_broker_1000.get_positions(own_magic_only=True)[0]
        assert broker_pos.stop_loss == pytest.approx(1.08806)
        assert is_sl_non_widening(OrderSide.BUY, 1.08806, 1.08700) is False

        # Direct SL widening via RADAR is strictly forbidden.
        with pytest.raises(PositionManagementError) as exc_widen:
            pm.validate_and_modify_sl(sim_broker_1000, ticket, 1.08600, allow_widening=False)
        assert exc_widen.value.error_code == "SL_WIDENING_FORBIDDEN"

        # Restart recovery rebuilds active tracking cleanly from broker state.
        fresh_pm = PositionManagementEngine(magic_number=OWN_MAGIC, clock=lambda: BASE_NOW)
        recovery = fresh_pm.recover_on_restart(sim_broker_1000)
        assert len(recovery.recovered_positions) == 1
        assert recovery.recovered_positions[0].broker_ticket == ticket
        assert recovery.unprotected_tickets == []

        # Simulate external SL drift and verify reconcile_with_broker detects it.
        tracked = fresh_pm.get_position(ticket)
        assert tracked is not None
        stale_internal = tracked.to_position_info().model_copy(update={"stop_loss": 1.08306})
        drift_report = fresh_pm.reconcile_with_broker(sim_broker_1000, internal_positions=[stale_internal])
        assert drift_report.is_clean is False
        assert any(d.field == "stop_loss" and d.broker_value == pytest.approx(1.08806) for d in drift_report.sl_tp_drift)

        # Missing internal & missing broker detection.
        ghost_internal = stale_internal.model_copy(
            update={"position_id": "ghost-999", "broker_ticket": "ghost-999"}
        )
        miss_report = fresh_pm.reconcile_with_broker(sim_broker_1000, internal_positions=[ghost_internal])
        assert miss_report.is_clean is False
        assert len(miss_report.missing_internal) == 1
        assert miss_report.missing_broker == ["ghost-999"]


# ---------------------------------------------------------------------------
# 12. TradingJournalEngine SQLite round-trip + JSON/CSV export
# ---------------------------------------------------------------------------


class TestTradingJournalPersistenceAndExport:
    def test_sqlite_roundtrip_and_json_csv_export(
        self, sqlite_engine: Engine, tmp_path: Path
    ) -> None:
        session_factory = sessionmaker(
            bind=sqlite_engine,
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
        )
        writer = TradingJournalEngine(persist=True, session_factory=session_factory)
        proposal = _make_proposal(proposal_id="prop-jrn-1")
        risk = RiskEngine(economic_calendar=_make_fresh_calendar())
        decision = risk.evaluate_proposal(
            proposal,
            AccountInfo(
                account_id="sim-1000",
                label="Sim 1000",
                mode=AccountMode.BACKTEST,
                equity=1000.0,
                free_margin=1000.0,
            ),
            _eurusd_spec(),
            _make_snapshot(),
            now_utc=BASE_NOW,
        )

        entry_open = writer.record_trade_entry(
            proposal=proposal,
            risk_decision=decision,
            broker_ticket="1001",
            filled_price=1.08506,
            filled_volume=0.02,
            execution_latency_ms=12.4,
            slippage_points=0.5,
            spread_cost_usd=0.24,
            commission_usd=0.14,
            metadata={"api_key": "sk-secret-should-redact"},
        )
        entry_win = writer.record_trade_exit(
            symbol="EURUSD",
            account_mode=AccountMode.BACKTEST,
            side=OrderSide.BUY,
            realized_pnl_usd=10.50,
            position_id="1001",
            proposal_id="prop-jrn-1",
            strategy_id=proposal.strategy_id,
            broker_ticket="1001",
            entry_price=1.08506,
            exit_price=1.09050,
            stop_loss=1.08306,
            take_profit=1.09106,
            volume=0.02,
            initial_risk_usd=4.38,
            gross_pnl_usd=10.88,
            spread_cost_usd=0.24,
            commission_usd=0.14,
            swap_usd=-0.05,
            entry_rationale="M15 BOS + London open liquidity sweep.",
            exit_rationale="Manual scale-out near HTF supply.",
            evidence_summary="BOS=0.82 | SWEEP=0.76",
            lessons_learned="Clean follow-through after overlap open.",
        )
        entry_rej = writer.record_rejection(
            proposal=_make_proposal(proposal_id="prop-jrn-rej"),
            reason="VOLUME_MIN_EXCEEDS_RISK_BUDGET",
            outcome="NO_TRADE",
        )

        # Fresh reader instance confirms true SQLite persistence (not in-memory cache).
        reader = TradingJournalEngine(persist=True, session_factory=session_factory)
        reloaded_win = reader.get_entry(entry_win.entry_id)
        assert reloaded_win is not None
        assert reloaded_win.outcome == "WIN"
        assert reloaded_win.pnl_usd == pytest.approx(10.50, abs=1e-6)
        assert reloaded_win.r_multiple == pytest.approx(10.50 / 4.38, abs=1e-3)
        assert reloaded_win.metadata["costs"]["spread_cost_usd"] == pytest.approx(0.24)
        assert reloaded_win.metadata["costs"]["commission_usd"] == pytest.approx(0.14)
        assert reloaded_win.metadata["costs"]["swap_usd"] == pytest.approx(-0.05)

        reloaded_open = reader.get_entry(entry_open.entry_id)
        assert reloaded_open is not None
        assert reloaded_open.metadata["extra"]["api_key"] != "sk-secret-should-redact"

        all_entries = reader.list_entries()
        assert len(all_entries) == 3
        assert len(reader.list_entries(outcome="NO_TRADE")) == 1
        assert reader.list_entries(outcome="NO_TRADE")[0].entry_id == entry_rej.entry_id

        # Verify SQLite row count directly via SQLAlchemy session.
        with session_factory() as db:
            assert db.query(TradingJournalModel).count() == 3

        # JSON export round-trip.
        json_path = tmp_path / "journal_export.json"
        json_text = reader.export_json(path=json_path)
        assert json_path.read_text(encoding="utf-8") == json_text
        parsed_json = json.loads(json_text)
        assert len(parsed_json) == 3
        assert {row["outcome"] for row in parsed_json} == {"OPEN", "WIN", "NO_TRADE"}

        # CSV export round-trip.
        csv_path = tmp_path / "journal_export.csv"
        csv_text = reader.export_csv(path=csv_path)
        assert csv_path.read_bytes().decode("utf-8") == csv_text
        rows = list(csv.DictReader(io.StringIO(csv_text)))
        assert len(rows) == 3
        win_row = next(r for r in rows if r["entry_id"] == entry_win.entry_id)
        assert win_row["outcome"] == "WIN"
        assert float(win_row["pnl_usd"]) == pytest.approx(10.50)
        assert float(win_row["spread_cost_usd"]) == pytest.approx(0.24)
        assert float(win_row["commission_usd"]) == pytest.approx(0.14)
        assert float(win_row["swap_usd"]) == pytest.approx(-0.05)
        assert win_row["exit_rationale"] == "Manual scale-out near HTF supply."

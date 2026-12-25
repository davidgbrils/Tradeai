"""Zero-lookahead event-driven backtest engine (Agent E01 REPLAY).

Replays historical OHLCV bars (or optional ticks) strictly chronologically using
the exact same ``BaseStrategy``, ``RiskEngine``, ``PositionSizingEngine``,
``SLTPEngine``, ``SimulatedBrokerAdapter``, and ``SessionEngine`` components as
runtime trading. Never dispatches external broker orders (``AccountMode.BACKTEST``).
"""

from __future__ import annotations

import csv
import json
import math
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal, Sequence

import numpy as np
import pandas as pd
from pydantic import Field
from sqlalchemy.orm import Session

from nexus.brokers.base import BrokerPositionInfo
from nexus.brokers.simulated import (
    CandleExecutionEvent,
    SimulatedBrokerAdapter,
    default_symbol_specs,
)
from nexus.db.models import BacktestRunModel, BacktestTradeModel
from nexus.engines.economic_calendar import EconomicCalendarEngine
from nexus.engines.evaluation import PerformanceEvaluationEngine
from nexus.engines.market_data import TIMEFRAME_DELTAS, MarketDataEngine
from nexus.engines.position_sizing import value_per_price_unit_per_lot
from nexus.engines.risk import RiskAccountState, RiskEngine, RiskPolicy, create_default_risk_profile
from nexus.engines.session import NY_TZ, SessionEngine
from nexus.schemas.backtest import (
    BacktestMetrics,
    BacktestRequest,
    BacktestResult,
    BacktestTrade,
)
from nexus.schemas.common import AccountMode, DataSourceType, OrderSide, Timeframe, utc_now
from nexus.schemas.market import Candle, MarketSnapshot, SymbolSpec, Tick
from nexus.schemas.trading import AccountInfo, OrderRequest, PositionInfo, TradeProposal
from nexus.strategies.base import BaseStrategy, StrategyContext
from nexus.strategies.registry import StrategyRegistry, get_default_registry

UTC = timezone.utc

_CSV_FIELDS = (
    "trade_id",
    "symbol",
    "side",
    "entry_time_utc",
    "exit_time_utc",
    "entry_price",
    "exit_price",
    "stop_loss",
    "take_profit",
    "volume",
    "gross_pnl_usd",
    "costs_usd",
    "net_pnl_usd",
    "r_multiple",
    "exit_reason",
    "bars_held",
    "strategy_id",
    "session",
    "commission_usd",
    "swap_usd",
    "spread_cost_usd",
    "slippage_cost_usd",
    "ambiguous_bar",
)


def _ensure_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=UTC)
    return ts.astimezone(UTC)


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    return out if math.isfinite(out) else default


def _normalize_df(df: pd.DataFrame, symbol: str, timeframe: Timeframe, source: DataSourceType) -> pd.DataFrame:
    """Ensure canonical OHLCV columns, UTC timestamps, close_time_utc, and sorted RangeIndex."""
    out = df.copy()
    if "timestamp_utc" not in out.columns:
        if isinstance(out.index, pd.DatetimeIndex):
            out = out.reset_index().rename(columns={out.index.name or "index": "timestamp_utc"})
        elif "timestamp" in out.columns:
            out = out.rename(columns={"timestamp": "timestamp_utc"})
        elif "time" in out.columns:
            out = out.rename(columns={"time": "timestamp_utc"})
        else:
            raise ValueError("OHLCV dataset must include 'timestamp_utc' column.")

    tf_delta = TIMEFRAME_DELTAS[timeframe]
    out["timestamp_utc"] = pd.to_datetime(out["timestamp_utc"], utc=True)
    if "close_time_utc" not in out.columns:
        out["close_time_utc"] = out["timestamp_utc"] + tf_delta
    else:
        out["close_time_utc"] = pd.to_datetime(out["close_time_utc"], utc=True).fillna(
            out["timestamp_utc"] + tf_delta
        )

    for col in ("open", "high", "low", "close"):
        out[col] = pd.to_numeric(out[col], errors="coerce").astype(np.float64)
    if "volume" not in out.columns:
        out["volume"] = 0.0
    else:
        out["volume"] = pd.to_numeric(out["volume"], errors="coerce").fillna(0.0).clip(lower=0.0).astype(np.float64)
    if "spread_points" not in out.columns:
        out["spread_points"] = np.nan
    else:
        out["spread_points"] = pd.to_numeric(out["spread_points"], errors="coerce").astype(np.float64)

    out["symbol"] = symbol.upper()
    out["timeframe"] = timeframe.value
    out["data_source"] = source.value
    out["source"] = source.value

    out = (
        out.dropna(subset=["timestamp_utc", "open", "high", "low", "close"])
        .drop_duplicates(subset=["timestamp_utc"], keep="last")
        .sort_values("timestamp_utc", kind="mergesort")
        .reset_index(drop=True)
    )
    return out


class BacktestRunResult(BacktestResult):
    """Canonical ``BacktestResult`` extended with replay audit diagnostics."""

    drawdown_curve: list[dict[str, float | str]] = Field(default_factory=list)
    candle_ambiguity_count: int = Field(default=0, ge=0)
    precision_mode: Literal["OHLCV_CONSERVATIVE", "TICK_REPLAY"] = "OHLCV_CONSERVATIVE"
    risk_rejections: list[dict[str, Any]] = Field(default_factory=list)
    limitations: dict[str, Any] = Field(default_factory=dict)
    evaluation_report: dict[str, Any] = Field(default_factory=dict)

    def to_canonical(self) -> BacktestResult:
        """Strip extension fields to return a strict canonical ``BacktestResult``."""
        return BacktestResult(
            run_id=self.run_id,
            strategy_id=self.strategy_id,
            strategy_version=self.strategy_version,
            symbol=self.symbol,
            timeframe=self.timeframe,
            dataset_source=self.dataset_source,
            status=self.status,
            metrics=self.metrics.model_copy(deep=True),
            trades=[t.model_copy(deep=True) for t in self.trades],
            equity_curve=list(self.equity_curve),
            parameters=dict(self.parameters),
            zero_lookahead_verified=self.zero_lookahead_verified,
            started_at=self.started_at,
            completed_at=self.completed_at,
            error_message=self.error_message,
        )


@dataclass
class _OpenPositionMeta:
    ticket: str
    proposal_id: str
    strategy_id: str
    symbol: str
    side: OrderSide
    volume: float
    entry_price: float
    stop_loss: float
    take_profit: float
    entry_time_utc: datetime
    entry_bar_idx: int
    entry_spread_points: float
    entry_slippage_points: float
    entry_commission_usd: float
    initial_risk_usd: float
    session: str
    accrued_swap_usd: float = 0.0
    last_rollover_date_ny: datetime | None = None


@dataclass
class _PendingOrderMeta:
    ticket: str
    proposal: TradeProposal
    volume: float
    initial_risk_usd: float
    entry_spread_points: float
    session: str
    created_bar_idx: int
    expiration_time: datetime


@dataclass
class _DelayedOrder:
    execute_at_bar_idx: int
    proposal: TradeProposal
    order_request: OrderRequest
    initial_risk_usd: float
    entry_spread_points: float
    session: str


def _broker_pos_to_schema(pos: BrokerPositionInfo) -> PositionInfo:
    return PositionInfo(
        position_id=pos.position_id,
        account_id=pos.account_id,
        account_mode=pos.account_mode,
        broker_ticket=pos.broker_ticket,
        symbol=pos.symbol,
        side=pos.side,
        volume=pos.volume,
        entry_price=pos.entry_price,
        current_price=pos.current_price,
        stop_loss=pos.stop_loss,
        take_profit=pos.take_profit,
        unrealized_pnl=pos.unrealized_pnl,
        realized_pnl=pos.realized_pnl,
        swap=pos.swap,
        commission=pos.commission,
        protection_verified=pos.protection_verified,
        status=pos.status,
        opened_at=pos.opened_at,
        closed_at=pos.closed_at,
    )


def _count_fx_rollovers(prev_ts: datetime, curr_ts: datetime) -> list[int]:
    """Return weekday indices (Mon=0..Sun=6) for each 17:00 America/New_York rollover crossed."""
    if curr_ts <= prev_ts:
        return []
    prev_ny = _ensure_utc(prev_ts).astimezone(NY_TZ)
    curr_ny = _ensure_utc(curr_ts).astimezone(NY_TZ)
    crossed: list[int] = []
    day_cursor = prev_ny.date()
    end_date = curr_ny.date()
    while day_cursor <= end_date:
        roll_dt = datetime(day_cursor.year, day_cursor.month, day_cursor.day, 17, 0, tzinfo=NY_TZ)
        if prev_ny < roll_dt <= curr_ny:
            wd = day_cursor.weekday()
            # Standard FX rollover occurs Mon-Fri evenings (Sat/Sun closed).
            if wd <= 4:
                crossed.append(wd)
        day_cursor += timedelta(days=1)
    return crossed


class BacktestEngine:
    """Agent E01 REPLAY — strictly causal event-driven backtester."""

    def __init__(
        self,
        *,
        market_data_engine: MarketDataEngine | None = None,
        strategy_registry: StrategyRegistry | None = None,
        session_engine: SessionEngine | None = None,
        evaluation_engine: PerformanceEvaluationEngine | None = None,
        economic_calendar: EconomicCalendarEngine | None = None,
        symbol_specs: dict[str, SymbolSpec] | None = None,
    ) -> None:
        self.market_data = market_data_engine if market_data_engine is not None else MarketDataEngine()
        self.registry = strategy_registry if strategy_registry is not None else get_default_registry()
        self.session_engine = session_engine if session_engine is not None else SessionEngine()
        self.evaluation_engine = (
            evaluation_engine
            if evaluation_engine is not None
            else PerformanceEvaluationEngine(session_engine=self.session_engine)
        )
        self.economic_calendar = economic_calendar
        self.symbol_specs = dict(default_symbol_specs())
        if symbol_specs:
            for k, spec in symbol_specs.items():
                self.symbol_specs[k.upper()] = spec

    def _resolve_spec(self, request: BacktestRequest) -> SymbolSpec:
        sym = request.symbol.upper().strip()
        base = self.symbol_specs.get(sym) or self.market_data.get_symbol_spec(sym)
        return base.model_copy(
            update={
                "symbol": sym,
                "commission_per_lot_usd": float(request.commission_per_lot_usd),
            }
        )

    def _load_primary_df(
        self,
        request: BacktestRequest,
        *,
        ohlcv_df: pd.DataFrame | None = None,
    ) -> tuple[pd.DataFrame, DataSourceType]:
        sym = request.symbol.upper().strip()
        tf = request.timeframe
        source = request.dataset_source

        if ohlcv_df is not None:
            return _normalize_df(ohlcv_df, sym, tf, source), source

        if request.dataset_path:
            file_path = Path(request.dataset_path).expanduser().resolve()
            if not file_path.exists():
                raise FileNotFoundError(f"Backtest dataset not found: {file_path}")
            if file_path.suffix.lower() in (".parquet", ".pq"):
                raw = pd.read_parquet(file_path)
            elif file_path.suffix.lower() == ".csv":
                raw = pd.read_csv(file_path)
            else:
                raise ValueError(f"Unsupported dataset extension: {file_path.suffix}")
            return _normalize_df(raw, sym, tf, source), source

        df = self.market_data.get_ohlcv(
            symbol=sym,
            timeframe=tf,
            start_utc=None,
            end_utc=None,
            closed_only=False,
            source=source,
            raise_if_missing=True,
        )
        return _normalize_df(df, sym, tf, source), source

    def _load_mtf_frames(
        self,
        request: BacktestRequest,
        primary_df: pd.DataFrame,
        strategy: BaseStrategy,
        source: DataSourceType,
        *,
        mtf_data: dict[str, pd.DataFrame] | None = None,
    ) -> dict[str, tuple[pd.DataFrame, np.ndarray]]:
        """Preload lean sorted MTF DataFrames with int64 close_time_utc arrays for O(log N) causal slicing."""
        sym = request.symbol.upper().strip()
        preset = strategy.metadata.mtf_preset
        wanted = {
            request.timeframe.value,
            preset.context.value,
            preset.structure.value,
            preset.setup.value,
            preset.entry.value,
        }
        lean_cols = ["timestamp_utc", "close_time_utc", "open", "high", "low", "close", "volume"]
        frames: dict[str, tuple[pd.DataFrame, np.ndarray]] = {}

        def _pack(df_in: pd.DataFrame) -> tuple[pd.DataFrame, np.ndarray]:
            lean = df_in[lean_cols].reset_index(drop=True)
            close_ns = pd.DatetimeIndex(lean["close_time_utc"]).as_unit("ns").asi8
            return lean, close_ns

        if mtf_data is not None:
            for k, raw in mtf_data.items():
                tf_key = str(k).strip().upper()
                if tf_key in Timeframe._value2member_map_ and raw is not None and len(raw) > 0:
                    norm = _normalize_df(raw, sym, Timeframe(tf_key), source)
                    frames[tf_key] = _pack(norm)

        # Always store primary timeframe from primary_df if not overridden.
        if request.timeframe.value not in frames:
            frames[request.timeframe.value] = _pack(primary_df)

        if mtf_data is None and not request.dataset_path:
            for tf_str in wanted:
                if tf_str in frames:
                    continue
                try:
                    raw = self.market_data.get_ohlcv(
                        symbol=sym,
                        timeframe=Timeframe(tf_str),
                        closed_only=False,
                        source=source,
                        raise_if_missing=False,
                    )
                    if len(raw) > 0:
                        norm = _normalize_df(raw, sym, Timeframe(tf_str), source)
                        frames[tf_str] = _pack(norm)
                except Exception:
                    continue
        return frames

    @staticmethod
    def _build_causal_mtf_bundle(
        frames: dict[str, tuple[pd.DataFrame, np.ndarray]],
        ref_close_ns: int,
        lookback: int,
    ) -> dict[str, pd.DataFrame]:
        bundle: dict[str, pd.DataFrame] = {}
        for tf_key, (df, close_ns) in frames.items():
            end_idx = int(np.searchsorted(close_ns, ref_close_ns, side="right"))
            if end_idx <= 0:
                bundle[tf_key] = df.iloc[0:0]
                continue
            if int(close_ns[end_idx - 1]) > ref_close_ns:
                raise RuntimeError(
                    f"Look-ahead violation in backtest: {tf_key} close_ns {close_ns[end_idx - 1]} > {ref_close_ns}"
                )
            start_idx = max(0, end_idx - lookback)
            bundle[tf_key] = df.iloc[start_idx:end_idx]
        return bundle

    @staticmethod
    def _point_value_per_lot_usd(spec: SymbolSpec, price: float) -> float:
        from decimal import Decimal

        unit_val = value_per_price_unit_per_lot(
            spec,
            reference_price=Decimal(str(max(price, spec.point))),
            account_currency="USD",
        )
        return float(unit_val) * spec.point

    def _build_risk_policy(
        self,
        request: BacktestRequest,
        *,
        risk_policy: RiskPolicy | None,
        calendar: EconomicCalendarEngine | None,
        strict_news_gate: bool,
    ) -> tuple[RiskPolicy, str]:
        if risk_policy is not None:
            policy = risk_policy.model_copy(deep=True)
        else:
            base = create_default_risk_profile()
            base = base.model_copy(update={"risk_per_trade_pct": request.risk_per_trade_pct})
            policy = RiskPolicy.from_profile(base)

        if calendar is not None:
            if strict_news_gate:
                news_note = (
                    "Point-in-time economic calendar supplied with strict freshness gate enabled. "
                    "Verify whether source events are synthetic fixtures rather than verified historical news."
                )
            else:
                policy = policy.model_copy(update={"require_fresh_news_data": False})
                news_note = (
                    "Economic calendar supplied for replay, but calendar freshness enforcement was disabled "
                    "for historical dates (synthetic_economic_events.json covers limited dates around 2026-12-25)."
                )
        elif strict_news_gate:
            news_note = (
                "No historical economic calendar supplied and strict_news_gate=True; "
                "AEGIS blocks entries fail-closed with NEWS_DATA_MISSING."
            )
        else:
            policy = policy.model_copy(
                update={"news_blackout_enabled": False, "require_fresh_news_data": False}
            )
            news_note = (
                "Point-in-time historical news data was unavailable; news blackout filtering "
                "was disabled for this historical replay. Live execution enforces news blackout fail-closed."
            )
        return policy, news_note

    def run(
        self,
        request: BacktestRequest,
        *,
        strategy: BaseStrategy | None = None,
        risk_policy: RiskPolicy | None = None,
        risk_engine: RiskEngine | None = None,
        ohlcv_df: pd.DataFrame | None = None,
        mtf_data: dict[str, pd.DataFrame] | None = None,
        ticks: Sequence[Tick] | None = None,
        spread_multiplier: float = 1.0,
        execution_delay_bars: int = 0,
        leverage: int = 100,
        stop_out_level_pct: float = 50.0,
        enable_swap: bool = True,
        strict_news_gate: bool = False,
        use_strategy_exits: bool = False,
        max_holding_bars: int | None = None,
        warmup_bars: int = 35,
        mtf_lookback_bars: int = 180,
        skip_eval_at_max_positions: bool = True,
    ) -> BacktestRunResult:
        """Run a strictly causal event-driven backtest and return ``BacktestRunResult``."""
        started_at = utc_now()
        run_id = f"bt-{uuid.uuid4().hex[:12]}"
        sym = request.symbol.upper().strip()
        tf = request.timeframe
        eff_spread_mult = max(0.0, float(spread_multiplier))
        delay_bars = max(0, int(execution_delay_bars))

        try:
            strat = (
                strategy
                if strategy is not None
                else self.registry.instantiate(request.strategy_id, params=request.parameters or None)
            )
            spec = self._resolve_spec(request)
            primary_df, source = self._load_primary_df(request, ohlcv_df=ohlcv_df)
            mtf_frames = self._load_mtf_frames(request, primary_df, strat, source, mtf_data=mtf_data)

            if primary_df.empty:
                raise ValueError(f"Empty OHLCV dataset for {sym} {tf.value}")

            # Filter simulation window strictly while keeping earlier bars in mtf_frames for causal warmup!
            start_utc = _ensure_utc(request.start_time_utc) if request.start_time_utc is not None else None
            end_utc = _ensure_utc(request.end_time_utc) if request.end_time_utc is not None else None

            open_ts_series = primary_df["timestamp_utc"]
            sim_mask = pd.Series(True, index=primary_df.index)
            if start_utc is not None:
                sim_mask &= open_ts_series >= pd.Timestamp(start_utc)
            if end_utc is not None:
                sim_mask &= primary_df["close_time_utc"] <= pd.Timestamp(end_utc)
            sim_indices = np.flatnonzero(sim_mask.to_numpy(dtype=bool))
            if sim_indices.size == 0:
                raise ValueError(
                    f"No bars found for {sym} {tf.value} within [{start_utc}, {end_utc}]."
                )

            # Build strictly isolated BACKTEST broker adapter (NEVER live/external!).
            broker = SimulatedBrokerAdapter(
                account_id=f"backtest-{run_id}",
                label="NEXUS Backtest Simulator",
                initial_balance=float(request.initial_balance_usd),
                leverage=int(leverage),
                currency="USD",
                margin_mode="HEDGING",
                account_mode=AccountMode.BACKTEST,
                stop_out_level_pct=float(stop_out_level_pct),
                slippage_points=float(request.slippage_points),
                spread_multiplier=eff_spread_mult,
                symbol_specs={sym: spec},
            )
            broker.initialize()

            calendar = self.economic_calendar
            policy, news_note = self._build_risk_policy(
                request,
                risk_policy=risk_policy,
                calendar=calendar,
                strict_news_gate=strict_news_gate,
            )
            if risk_engine is not None:
                aegis = risk_engine
            else:
                aegis = RiskEngine(policy=policy, economic_calendar=calendar)

            # Precision mode: tick replay only when genuine tick data is supplied.
            tick_list: list[Tick] = (
                sorted(ticks, key=lambda t: _ensure_utc(t.timestamp_utc)) if ticks else []
            )
            precision_mode: Literal["OHLCV_CONSERVATIVE", "TICK_REPLAY"] = (
                "TICK_REPLAY" if tick_list else "OHLCV_CONSERVATIVE"
            )
            tick_cursor = 0
            n_ticks = len(tick_list)

            # Pre-extract numpy arrays for fast chronological iteration.
            opens = primary_df["open"].to_numpy(dtype=np.float64)
            highs = primary_df["high"].to_numpy(dtype=np.float64)
            lows = primary_df["low"].to_numpy(dtype=np.float64)
            closes = primary_df["close"].to_numpy(dtype=np.float64)
            volumes = primary_df["volume"].to_numpy(dtype=np.float64)
            spreads_raw = primary_df["spread_points"].to_numpy(dtype=np.float64)
            open_ns_arr = pd.DatetimeIndex(primary_df["timestamp_utc"]).as_unit("ns").asi8
            close_ns_arr = pd.DatetimeIndex(primary_df["close_time_utc"]).as_unit("ns").asi8

            open_meta: dict[str, _OpenPositionMeta] = {}
            pending_meta: dict[str, _PendingOrderMeta] = {}
            delayed_queue: list[_DelayedOrder] = []
            closed_trades: list[BacktestTrade] = []
            equity_curve: list[dict[str, float | str]] = []
            drawdown_curve: list[dict[str, float | str]] = []
            risk_rejections: list[dict[str, Any]] = []
            agent_latencies_ms: dict[str, list[float]] = {
                "STRATEGY": [],
                "AEGIS": [],
                "EXECUTION": [],
            }

            candle_ambiguity_count = 0
            zero_lookahead_verified = True
            signals_evaluated = 0
            proposals_generated = 0
            execution_attempts = 0
            execution_errors = 0
            realized_swap_total = 0.0
            trade_seq = 0

            # Loss-tracking & risk-state counters
            init_bal = float(request.initial_balance_usd)
            peak_equity = init_bal
            current_day_key: tuple[int, int, int] | None = None
            day_start_equity = init_bal
            trades_today = 0
            current_week_key: tuple[int, int] | None = None
            week_start_equity = init_bal
            consecutive_losses = 0
            last_loss_at_utc: datetime | None = None
            last_closed_vol: float | None = None
            last_closed_pnl: float | None = None
            last_closed_sym: str | None = None

            def calc_total_accrued_open_swap() -> float:
                return sum(m.accrued_swap_usd for m in open_meta.values())

            def record_closed_trade(
                ev: CandleExecutionEvent,
                exit_reason: Literal["TP", "SL", "TIME", "END_OF_DATA", "MANUAL"],
                bar_idx: int,
                exit_slippage_points: float,
                raw_exit_event: str,
                exit_detail: str = "",
            ) -> None:
                nonlocal trade_seq, realized_swap_total, consecutive_losses
                nonlocal last_loss_at_utc, last_closed_vol, last_closed_pnl, last_closed_sym
                nonlocal candle_ambiguity_count

                meta = open_meta.pop(ev.ticket, None)
                if meta is None:
                    return
                if ev.ambiguous_bar:
                    candle_ambiguity_count += 1

                deal = ev.deal
                exit_price = float(deal.price if deal is not None else ev.price)
                gross_pnl = float(deal.profit if deal is not None else ev.pnl_usd)
                exit_comm = abs(float(deal.commission if deal is not None else ev.commission_usd))
                total_comm = round(meta.entry_commission_usd + exit_comm, 6)
                swap_usd = round(meta.accrued_swap_usd + float(ev.swap_usd), 6)
                realized_swap_total += swap_usd
                swap_cost_usd = max(0.0, -swap_usd)
                costs_usd = round(total_comm + swap_cost_usd, 6)
                net_pnl = round(gross_pnl - total_comm + swap_usd, 6)

                pv_entry = self._point_value_per_lot_usd(spec, meta.entry_price)
                pv_exit = self._point_value_per_lot_usd(spec, exit_price)
                spread_cost_usd = round(meta.entry_spread_points * pv_entry * meta.volume, 6)
                slip_cost_usd = round(
                    (meta.entry_slippage_points * pv_entry + exit_slippage_points * pv_exit)
                    * meta.volume,
                    6,
                )
                r_mult = (net_pnl / meta.initial_risk_usd) if meta.initial_risk_usd > 0.0 else 0.0

                trade_seq += 1
                closed_trades.append(
                    BacktestTrade(
                        trade_id=f"tr-{run_id}-{trade_seq:04d}",
                        symbol=meta.symbol,
                        side=meta.side,
                        entry_time_utc=meta.entry_time_utc,
                        exit_time_utc=_ensure_utc(ev.timestamp_utc),
                        entry_price=meta.entry_price,
                        exit_price=exit_price,
                        stop_loss=meta.stop_loss,
                        take_profit=meta.take_profit,
                        volume=meta.volume,
                        gross_pnl_usd=round(gross_pnl, 6),
                        costs_usd=costs_usd,
                        net_pnl_usd=net_pnl,
                        r_multiple=round(r_mult, 4),
                        exit_reason=exit_reason,
                        bars_held=max(0, bar_idx - meta.entry_bar_idx),
                        metadata={
                            "ticket": meta.ticket,
                            "proposal_id": meta.proposal_id,
                            "strategy_id": meta.strategy_id,
                            "session": meta.session,
                            "commission_usd": total_comm,
                            "swap_usd": swap_usd,
                            "swap_cost_usd": round(swap_cost_usd, 6),
                            "swap_credit_usd": round(max(0.0, swap_usd), 6),
                            "entry_spread_points": round(meta.entry_spread_points, 4),
                            "spread_cost_usd": spread_cost_usd,
                            "entry_slippage_points": round(meta.entry_slippage_points, 4),
                            "exit_slippage_points": round(exit_slippage_points, 4),
                            "slippage_cost_usd": slip_cost_usd,
                            "ambiguous_bar": bool(ev.ambiguous_bar),
                            "raw_exit_event": raw_exit_event,
                            "stop_out": raw_exit_event == "STOP_OUT",
                            "exit_detail": exit_detail,
                        },
                    )
                )

                # Update consecutive loss / anti-martingale state counters.
                last_closed_vol = meta.volume
                last_closed_pnl = net_pnl
                last_closed_sym = meta.symbol
                if net_pnl < 0.0:
                    consecutive_losses += 1
                    last_loss_at_utc = _ensure_utc(ev.timestamp_utc)
                elif net_pnl > 0.0:
                    consecutive_losses = 0

            def handle_broker_events(events: list[CandleExecutionEvent], bar_idx: int) -> None:
                for ev in events:
                    if ev.event_type == "PENDING_FILLED":
                        pmeta = pending_meta.pop(ev.ticket, None)
                        # Note: pending order ticket changes on fill in SimulatedBrokerAdapter!
                        if pmeta is None:
                            # Match by symbol/side/volume created earliest.
                            match_key = next(
                                (
                                    k
                                    for k, v in pending_meta.items()
                                    if v.proposal.symbol == ev.symbol
                                    and v.proposal.side == ev.side
                                    and abs(v.volume - ev.volume) < 1e-8
                                ),
                                None,
                            )
                            if match_key is not None:
                                pmeta = pending_meta.pop(match_key)
                        if pmeta is not None:
                            pos = ev.position
                            open_meta[ev.ticket] = _OpenPositionMeta(
                                ticket=ev.ticket,
                                proposal_id=pmeta.proposal.proposal_id,
                                strategy_id=pmeta.proposal.strategy_id,
                                symbol=ev.symbol,
                                side=ev.side,
                                volume=ev.volume,
                                entry_price=float(ev.price),
                                stop_loss=float(pos.stop_loss if pos and pos.stop_loss else pmeta.proposal.stop_loss),
                                take_profit=float(pos.take_profit if pos and pos.take_profit else pmeta.proposal.take_profit),
                                entry_time_utc=_ensure_utc(ev.timestamp_utc),
                                entry_bar_idx=bar_idx,
                                entry_spread_points=pmeta.entry_spread_points,
                                entry_slippage_points=(
                                    abs(ev.price - pmeta.proposal.proposed_entry) / spec.point
                                    if pmeta.proposal.entry_type == "STOP"
                                    else 0.0
                                ),
                                entry_commission_usd=abs(float(ev.commission_usd)),
                                initial_risk_usd=pmeta.initial_risk_usd,
                                session=pmeta.session,
                            )
                    elif ev.event_type == "TP_TRIGGERED":
                        record_closed_trade(ev, "TP", bar_idx, 0.0, "TP_TRIGGERED")
                    elif ev.event_type == "SL_TRIGGERED":
                        record_closed_trade(
                            ev, "SL", bar_idx, float(request.slippage_points), "SL_TRIGGERED"
                        )
                    elif ev.event_type == "STOP_OUT":
                        record_closed_trade(ev, "SL", bar_idx, 0.0, "STOP_OUT", "Margin stop-out")

            def submit_order_now(
                proposal: TradeProposal,
                order_req: OrderRequest,
                initial_risk_usd: float,
                entry_spread_pts: float,
                session_name: str,
                bar_idx: int,
                bar_close_dt: datetime,
            ) -> None:
                nonlocal execution_attempts, execution_errors, trades_today
                execution_attempts += 1
                t0 = time.perf_counter()
                res = broker.order_send(order_req)
                agent_latencies_ms["EXECUTION"].append((time.perf_counter() - t0) * 1000.0)

                if res.status in ("FILLED", "PARTIAL") and res.broker_ticket:
                    trades_today += 1
                    open_meta[res.broker_ticket] = _OpenPositionMeta(
                        ticket=res.broker_ticket,
                        proposal_id=proposal.proposal_id,
                        strategy_id=proposal.strategy_id,
                        symbol=sym,
                        side=proposal.side,
                        volume=float(res.filled_volume),
                        entry_price=float(res.filled_price or proposal.proposed_entry),
                        stop_loss=float(order_req.stop_loss),
                        take_profit=float(order_req.take_profit),
                        entry_time_utc=_ensure_utc(res.executed_at),
                        entry_bar_idx=bar_idx,
                        entry_spread_points=entry_spread_pts,
                        entry_slippage_points=float(res.slippage_points or 0.0),
                        entry_commission_usd=abs(float(res.commission_usd)),
                        initial_risk_usd=initial_risk_usd,
                        session=session_name,
                    )
                elif res.status == "SUBMITTED" and res.broker_ticket:
                    trades_today += 1
                    pending_meta[res.broker_ticket] = _PendingOrderMeta(
                        ticket=res.broker_ticket,
                        proposal=proposal,
                        volume=float(order_req.volume),
                        initial_risk_usd=initial_risk_usd,
                        entry_spread_points=entry_spread_pts,
                        session=session_name,
                        created_bar_idx=bar_idx,
                        expiration_time=_ensure_utc(proposal.expiration_time),
                    )
                else:
                    execution_errors += 1
                    risk_rejections.append(
                        {
                            "timestamp_utc": bar_close_dt.isoformat(),
                            "proposal_id": proposal.proposal_id,
                            "strategy_id": proposal.strategy_id,
                            "symbol": sym,
                            "side": proposal.side.value,
                            "rejection_codes": [res.error_code or "BROKER_REJECTED"],
                            "reasons": [res.error_message or res.raw_comment],
                        }
                    )

            prev_bar_close_dt: datetime | None = None
            last_bar_idx = int(sim_indices[-1])

            for i in sim_indices:
                bar_idx = int(i)
                bar_open_dt = pd.Timestamp(int(open_ns_arr[bar_idx]), unit="ns", tz="UTC").to_pydatetime()
                bar_close_dt = pd.Timestamp(int(close_ns_arr[bar_idx]), unit="ns", tz="UTC").to_pydatetime()
                bar_close_ns = int(close_ns_arr[bar_idx])

                raw_sp = spreads_raw[bar_idx]
                base_spread_pts = (
                    float(raw_sp)
                    if (math.isfinite(raw_sp) and raw_sp >= 0.0)
                    else float(request.spread_points)
                )
                eff_spread_pts = round(base_spread_pts * eff_spread_mult, 4)
                spread_price = eff_spread_pts * spec.point

                candle = Candle(
                    symbol=sym,
                    timeframe=tf,
                    timestamp_utc=bar_open_dt,
                    open=float(opens[bar_idx]),
                    high=float(highs[bar_idx]),
                    low=float(lows[bar_idx]),
                    close=float(closes[bar_idx]),
                    volume=float(volumes[bar_idx]),
                    spread_points=base_spread_pts,
                    source=source,
                )

                # Reset daily/weekly counters at UTC calendar boundaries.
                day_key = (bar_close_dt.year, bar_close_dt.month, bar_close_dt.day)
                week_iso = bar_close_dt.isocalendar()
                week_key = (week_iso[0], week_iso[1])

                # 1. Execute any delayed orders scheduled for this bar's OPEN before bar high/low replay.
                due_orders = [d for d in delayed_queue if d.execute_at_bar_idx <= bar_idx]
                if due_orders:
                    delayed_queue = [d for d in delayed_queue if d.execute_at_bar_idx > bar_idx]
                    bid_open = round(float(opens[bar_idx]), spec.digits)
                    ask_open = round(float(opens[bar_idx]) + spread_price, spec.digits)
                    open_events = broker.advance_price(sym, bid_open, ask_open, ts=bar_open_dt)
                    handle_broker_events(open_events, bar_idx)
                    for d_order in due_orders:
                        submit_order_now(
                            d_order.proposal,
                            d_order.order_request,
                            d_order.initial_risk_usd,
                            d_order.entry_spread_points,
                            d_order.session,
                            bar_idx,
                            bar_open_dt,
                        )

                # 2. Replay ticks (if supplied) OR conservative OHLCV bar.
                if tick_list:
                    while tick_cursor < n_ticks:
                        tk = tick_list[tick_cursor]
                        tk_ts = _ensure_utc(tk.timestamp_utc)
                        if tk_ts > bar_close_dt:
                            break
                        if tk_ts >= bar_open_dt and tk.symbol.upper() == sym:
                            evts = broker.advance_price(
                                sym, float(tk.bid), float(tk.ask), ts=tk_ts, volume=float(tk.volume)
                            )
                            handle_broker_events(evts, bar_idx)
                        tick_cursor += 1
                    # Ensure quote matches bar close when no tick landed exactly on close.
                    evts = broker.advance_price(
                        sym,
                        round(float(closes[bar_idx]), spec.digits),
                        round(float(closes[bar_idx]) + spread_price, spec.digits),
                        ts=bar_close_dt,
                    )
                    handle_broker_events(evts, bar_idx)
                else:
                    bar_events = broker.process_candle(candle)
                    handle_broker_events(bar_events, bar_idx)

                # 3. Cancel expired working pending orders.
                for p_ticket in list(pending_meta.keys()):
                    pmeta = pending_meta[p_ticket]
                    if bar_close_dt >= pmeta.expiration_time:
                        broker.order_cancel(p_ticket)
                        pending_meta.pop(p_ticket, None)

                # 4. Accrue overnight FX rollover swap (17:00 America/New_York; triple swap Wednesday).
                if enable_swap and prev_bar_close_dt is not None and open_meta:
                    rollover_days = _count_fx_rollovers(prev_bar_close_dt, bar_close_dt)
                    if rollover_days:
                        pv_now = self._point_value_per_lot_usd(spec, float(closes[bar_idx]))
                        for meta in open_meta.values():
                            swap_pts = spec.swap_long if meta.side == OrderSide.BUY else spec.swap_short
                            for wd in rollover_days:
                                mult = 3.0 if wd == 2 else 1.0
                                meta.accrued_swap_usd += swap_pts * pv_now * meta.volume * mult

                # 5. Optional max holding bars or strategy exit check (strictly causal).
                if max_holding_bars is not None and max_holding_bars > 0 and open_meta:
                    for ticket, meta in list(open_meta.items()):
                        if (bar_idx - meta.entry_bar_idx) >= max_holding_bars:
                            deals_before = len(broker.get_deals(symbol=sym, own_magic_only=True))
                            close_res = broker.close_position(ticket, comment="TIME_EXIT")
                            if close_res.filled_volume > 0:
                                deals_after = broker.get_deals(symbol=sym, own_magic_only=True)
                                out_deal = deals_after[-1] if len(deals_after) > deals_before else None
                                ev_time = CandleExecutionEvent(
                                    event_type="SL_TRIGGERED",
                                    ticket=ticket,
                                    symbol=sym,
                                    side=meta.side,
                                    volume=close_res.filled_volume,
                                    price=float(close_res.filled_price or closes[bar_idx]),
                                    pnl_usd=float(out_deal.profit if out_deal else 0.0),
                                    commission_usd=close_res.commission_usd,
                                    swap_usd=0.0,
                                    ambiguous_bar=False,
                                    timestamp_utc=bar_close_dt,
                                    deal=out_deal,
                                )
                                record_closed_trade(
                                    ev_time,
                                    "TIME",
                                    bar_idx,
                                    float(close_res.slippage_points or 0.0),
                                    "TIME_EXIT",
                                    f"max_holding_bars={max_holding_bars}",
                                )

                # Compute account state incorporating accrued swap honestly.
                acct_raw = broker.get_account_info()
                open_swap_total = calc_total_accrued_open_swap()
                eff_balance = round(float(acct_raw.balance) + realized_swap_total, 4)
                eff_equity = round(float(acct_raw.equity) + realized_swap_total + open_swap_total, 4)
                eff_free_margin = round(max(0.0, eff_equity - float(acct_raw.margin)), 4)

                if day_key != current_day_key:
                    current_day_key = day_key
                    day_start_equity = max(eff_equity, 1e-9)
                    trades_today = 0
                if week_key != current_week_key:
                    current_week_key = week_key
                    week_start_equity = max(eff_equity, 1e-9)

                if eff_equity > peak_equity:
                    peak_equity = eff_equity
                dd_usd = max(0.0, peak_equity - eff_equity)
                dd_pct = (dd_usd / peak_equity * 100.0) if peak_equity > 0.0 else 0.0
                daily_loss_pct = (
                    max(0.0, (day_start_equity - eff_equity) / day_start_equity * 100.0)
                    if day_start_equity > 0.0
                    else 0.0
                )
                weekly_loss_pct = (
                    max(0.0, (week_start_equity - eff_equity) / week_start_equity * 100.0)
                    if week_start_equity > 0.0
                    else 0.0
                )

                # Record equity and drawdown curve points.
                iso_ts = bar_close_dt.isoformat()
                equity_curve.append(
                    {
                        "timestamp_utc": iso_ts,
                        "balance": eff_balance,
                        "equity": eff_equity,
                        "unrealized_pnl": round(eff_equity - eff_balance, 4),
                        "drawdown_usd": round(dd_usd, 4),
                        "drawdown_pct": round(dd_pct, 4),
                        "open_positions": float(len(open_meta)),
                    }
                )
                drawdown_curve.append(
                    {
                        "timestamp_utc": iso_ts,
                        "drawdown_usd": round(dd_usd, 4),
                        "drawdown_pct": round(dd_pct, 4),
                    }
                )

                # Skip strategy evaluation on final bar (no forward execution bar) or warmup.
                if bar_idx == last_bar_idx or bar_idx < warmup_bars:
                    prev_bar_close_dt = bar_close_dt
                    continue

                if use_strategy_exits and open_meta:
                    mtf_bundle = self._build_causal_mtf_bundle(mtf_frames, bar_close_ns, mtf_lookback_bars)
                    session_info = self.session_engine.get_session_info(bar_close_dt)
                    exit_ctx = StrategyContext(
                        symbol=sym,
                        primary_timeframe=tf,
                        mtf_bars=mtf_bundle,
                        as_of_utc=bar_close_dt,
                        session_info=session_info,
                        account_mode=AccountMode.BACKTEST,
                        spread_points=eff_spread_pts,
                        commission_per_lot=spec.commission_per_lot_usd,
                        pip_size=spec.pip_size,
                        point=spec.point,
                        stops_level=spec.stops_level_points,
                        market_snapshot_id=f"snap-{run_id}-{bar_idx}",
                        contract_size=spec.contract_size,
                        slippage_points=float(request.slippage_points),
                        _prepared_cache=mtf_bundle,
                    )
                    for bpos in broker.get_positions(symbol=sym, own_magic_only=True):
                        if bpos.position_id not in open_meta:
                            continue
                        exit_msg = strat.check_exit(_broker_pos_to_schema(bpos), exit_ctx)
                        if exit_msg:
                            deals_before = len(broker.get_deals(symbol=sym, own_magic_only=True))
                            cres = broker.close_position(bpos.position_id, comment="STRATEGY_EXIT")
                            if cres.filled_volume > 0:
                                deals_after = broker.get_deals(symbol=sym, own_magic_only=True)
                                out_deal = deals_after[-1] if len(deals_after) > deals_before else None
                                ev_strat = CandleExecutionEvent(
                                    event_type="SL_TRIGGERED",
                                    ticket=bpos.position_id,
                                    symbol=sym,
                                    side=bpos.side,
                                    volume=cres.filled_volume,
                                    price=float(cres.filled_price or closes[bar_idx]),
                                    pnl_usd=float(out_deal.profit if out_deal else 0.0),
                                    commission_usd=cres.commission_usd,
                                    swap_usd=0.0,
                                    ambiguous_bar=False,
                                    timestamp_utc=bar_close_dt,
                                    deal=out_deal,
                                )
                                record_closed_trade(
                                    ev_strat,
                                    "MANUAL",
                                    bar_idx,
                                    float(cres.slippage_points or 0.0),
                                    "STRATEGY_EXIT",
                                    exit_msg,
                                )
                else:
                    mtf_bundle = None

                total_committed = len(open_meta) + len(pending_meta) + len(delayed_queue)
                if skip_eval_at_max_positions and total_committed >= aegis.policy.max_simultaneous_positions:
                    prev_bar_close_dt = bar_close_dt
                    continue

                # 6. Build strictly causal MTF bundle (close_ns <= bar_close_ns verified inside helper).
                if mtf_bundle is None:
                    mtf_bundle = self._build_causal_mtf_bundle(mtf_frames, bar_close_ns, mtf_lookback_bars)

                session_info = self.session_engine.get_session_info(bar_close_dt)
                snap_id = f"snap-{run_id}-{bar_idx}"
                ctx = StrategyContext(
                    symbol=sym,
                    primary_timeframe=tf,
                    mtf_bars=mtf_bundle,
                    as_of_utc=bar_close_dt,
                    session_info=session_info,
                    account_mode=AccountMode.BACKTEST,
                    spread_points=eff_spread_pts,
                    commission_per_lot=spec.commission_per_lot_usd,
                    pip_size=spec.pip_size,
                    point=spec.point,
                    stops_level=spec.stops_level_points,
                    market_snapshot_id=snap_id,
                    contract_size=spec.contract_size,
                    slippage_points=float(request.slippage_points),
                    _prepared_cache=mtf_bundle,
                )

                signals_evaluated += 1
                t_strat = time.perf_counter()
                proposal = strat.evaluate(ctx)
                agent_latencies_ms["STRATEGY"].append((time.perf_counter() - t_strat) * 1000.0)

                if proposal is None:
                    prev_bar_close_dt = bar_close_dt
                    continue

                proposals_generated += 1
                proposal = proposal.model_copy(update={"execution_mode": AccountMode.BACKTEST})

                bid_now = round(float(closes[bar_idx]), spec.digits)
                ask_now = round(float(closes[bar_idx]) + spread_price, spec.digits)
                snapshot = MarketSnapshot(
                    snapshot_id=snap_id,
                    symbol=sym,
                    timeframe=tf,
                    timestamp_utc=bar_close_dt,
                    bid=bid_now,
                    ask=ask_now,
                    mid=round((bid_now + ask_now) / 2.0, spec.digits + 1),
                    spread_points=eff_spread_pts,
                    session=session_info,
                    source=source,
                    is_stale=False,
                )
                account_schema = AccountInfo(
                    account_id=acct_raw.account_id,
                    label=acct_raw.label,
                    broker="LOCAL_SIM",
                    mode=AccountMode.BACKTEST,
                    currency="USD",
                    balance=max(0.0, eff_balance),
                    equity=max(0.0, eff_equity),
                    margin=float(acct_raw.margin),
                    free_margin=eff_free_margin,
                    margin_level_pct=acct_raw.margin_level_pct,
                    leverage=int(leverage),
                    is_locked=False,
                    is_active=True,
                    updated_at=bar_close_dt,
                )
                risk_state = RiskAccountState(
                    daily_loss_pct=daily_loss_pct,
                    weekly_loss_pct=weekly_loss_pct,
                    drawdown_pct=dd_pct,
                    trades_today=trades_today,
                    consecutive_losses=consecutive_losses,
                    last_loss_at_utc=last_loss_at_utc,
                    last_closed_trade_volume=last_closed_vol,
                    last_closed_trade_pnl=last_closed_pnl,
                    last_closed_symbol=last_closed_sym,
                    emergency_kill_switch=False,
                )
                open_pos_schemas = [
                    _broker_pos_to_schema(p)
                    for p in broker.get_positions(own_magic_only=True)
                ]

                t_risk = time.perf_counter()
                decision = aegis.evaluate_proposal(
                    proposal=proposal,
                    account=account_schema,
                    spec=spec,
                    snapshot=snapshot,
                    open_positions=open_pos_schemas,
                    risk_state=risk_state,
                    economic_calendar=calendar,
                    broker=broker,
                    spec_map={sym: spec},
                    now_utc=bar_close_dt,
                    spread_points=eff_spread_pts,
                    slippage_points=float(request.slippage_points),
                    commission_per_lot=spec.commission_per_lot_usd,
                )
                agent_latencies_ms["AEGIS"].append((time.perf_counter() - t_risk) * 1000.0)

                if not decision.approved:
                    reasons = [c.reason for c in decision.checks if not c.passed]
                    risk_rejections.append(
                        {
                            "timestamp_utc": bar_close_dt.isoformat(),
                            "proposal_id": proposal.proposal_id,
                            "strategy_id": proposal.strategy_id,
                            "symbol": sym,
                            "side": proposal.side.value,
                            "rejection_codes": list(decision.rejection_codes),
                            "reasons": reasons,
                        }
                    )
                    prev_bar_close_dt = bar_close_dt
                    continue

                if not aegis.verify_decision_token(
                    decision,
                    proposal_id=proposal.proposal_id,
                    volume=decision.approved_volume,
                    sl=decision.effective_stop_loss,
                    tp=decision.effective_take_profit,
                    symbol=sym,
                    side=proposal.side,
                ):
                    risk_rejections.append(
                        {
                            "timestamp_utc": bar_close_dt.isoformat(),
                            "proposal_id": proposal.proposal_id,
                            "strategy_id": proposal.strategy_id,
                            "symbol": sym,
                            "side": proposal.side.value,
                            "rejection_codes": ["INVALID_RISK_SIGNATURE"],
                            "reasons": ["HMAC risk approval token failed verification."],
                        }
                    )
                    prev_bar_close_dt = bar_close_dt
                    continue

                order_req = OrderRequest(
                    order_request_id=f"oreq-{uuid.uuid4().hex[:12]}",
                    proposal_id=proposal.proposal_id,
                    risk_decision_id=decision.decision_id,
                    account_id=acct_raw.account_id,
                    account_mode=AccountMode.BACKTEST,
                    symbol=sym,
                    side=proposal.side,
                    order_type=proposal.entry_type,
                    volume=float(decision.approved_volume),
                    price=float(proposal.proposed_entry) if proposal.entry_type != "MARKET" else None,
                    stop_loss=float(decision.effective_stop_loss or proposal.stop_loss),
                    take_profit=float(decision.effective_take_profit or proposal.take_profit),
                    deviation_points=max(10, int(math.ceil(request.slippage_points)) + 5),
                    comment=f"BT:{proposal.strategy_id[:20]}",
                    idempotency_key=f"{run_id}:{bar_idx}:{proposal.proposal_id}",
                )
                init_risk = max(
                    float(decision.estimated_risk_usd),
                    abs(proposal.proposed_entry - float(order_req.stop_loss))
                    * self._point_value_per_lot_usd(spec, proposal.proposed_entry)
                    * order_req.volume,
                )

                if delay_bars > 0:
                    delayed_queue.append(
                        _DelayedOrder(
                            execute_at_bar_idx=bar_idx + delay_bars,
                            proposal=proposal,
                            order_request=order_req,
                            initial_risk_usd=init_risk,
                            entry_spread_points=eff_spread_pts,
                            session=session_info.name,
                        )
                    )
                else:
                    submit_order_now(
                        proposal,
                        order_req,
                        init_risk,
                        eff_spread_pts,
                        session_info.name,
                        bar_idx,
                        bar_close_dt,
                    )

                prev_bar_close_dt = bar_close_dt

            # 7. Cancel remaining pending orders and liquidate any open positions at END_OF_DATA.
            for p_ticket in list(pending_meta.keys()):
                broker.order_cancel(p_ticket)
                pending_meta.pop(p_ticket, None)

            final_open_positions = broker.get_positions(own_magic_only=True)
            final_ts = pd.Timestamp(int(close_ns_arr[last_bar_idx]), unit="ns", tz="UTC").to_pydatetime()
            for bpos in final_open_positions:
                deals_before = len(broker.get_deals(symbol=sym, own_magic_only=True))
                cres = broker.close_position(bpos.position_id, comment="END_OF_DATA")
                if cres.filled_volume > 0:
                    deals_after = broker.get_deals(symbol=sym, own_magic_only=True)
                    out_deal = deals_after[-1] if len(deals_after) > deals_before else None
                    ev_eod = CandleExecutionEvent(
                        event_type="SL_TRIGGERED",
                        ticket=bpos.position_id,
                        symbol=bpos.symbol,
                        side=bpos.side,
                        volume=cres.filled_volume,
                        price=float(cres.filled_price or closes[last_bar_idx]),
                        pnl_usd=float(out_deal.profit if out_deal else 0.0),
                        commission_usd=cres.commission_usd,
                        swap_usd=0.0,
                        ambiguous_bar=False,
                        timestamp_utc=final_ts,
                        deal=out_deal,
                    )
                    record_closed_trade(
                        ev_eod,
                        "END_OF_DATA",
                        last_bar_idx,
                        float(cres.slippage_points or 0.0),
                        "END_OF_DATA",
                        "Position closed at end of replay dataset",
                    )

            # Update final equity curve point to exact final realized balance after EOD close.
            if equity_curve:
                final_bal = round(float(broker.get_account_info().balance) + realized_swap_total, 4)
                if final_bal > peak_equity:
                    peak_equity = final_bal
                final_dd_usd = max(0.0, peak_equity - final_bal)
                final_dd_pct = (final_dd_usd / peak_equity * 100.0) if peak_equity > 0.0 else 0.0
                equity_curve[-1]["balance"] = final_bal
                equity_curve[-1]["equity"] = final_bal
                equity_curve[-1]["unrealized_pnl"] = 0.0
                equity_curve[-1]["drawdown_usd"] = round(final_dd_usd, 4)
                equity_curve[-1]["drawdown_pct"] = round(final_dd_pct, 4)
                equity_curve[-1]["open_positions"] = 0.0
                drawdown_curve[-1]["drawdown_usd"] = round(final_dd_usd, 4)
                drawdown_curve[-1]["drawdown_pct"] = round(final_dd_pct, 4)

            is_synthetic = source == DataSourceType.SYNTHETIC_SEED_DATA
            data_warning = (
                "SYNTHETIC_SEED_DATA: Results are generated on deterministic synthetic bars "
                "and MUST NOT be treated as evidence of live profitability."
                if is_synthetic
                else None
            )

            eval_report = self.evaluation_engine.evaluate(
                closed_trades,
                initial_balance_usd=init_bal,
                equity_curve=equity_curve,
                timeframe=tf,
                default_strategy_id=strat.strategy_id,
                risk_rejections=risk_rejections,
                signals_evaluated=signals_evaluated,
                proposals_generated=proposals_generated,
                agent_latencies_ms=agent_latencies_ms,
                execution_attempts=execution_attempts,
                execution_errors=execution_errors,
            )
            metrics: BacktestMetrics = self.evaluation_engine.to_backtest_metrics(
                eval_report,
                data_warning=data_warning,
            )

            limitations: dict[str, Any] = {
                "data_source": source.value,
                "is_synthetic": is_synthetic,
                "data_warning": data_warning,
                "historical_news_limitation": news_note,
                "hindsight_bias_note": (
                    "No historical LLM predictions or future-leaking features were used during replay. "
                    "All MTF bars were strictly sliced with close_time_utc <= ref_close_time."
                ),
                "execution_precision_note": (
                    "OHLCV_CONSERVATIVE: intrabar tick ordering is unknown; when both SL and TP touch "
                    "within the same candle [low, high], SL is filled first and candle_ambiguity_count "
                    "is incremented."
                    if precision_mode == "OHLCV_CONSERVATIVE"
                    else "TICK_REPLAY: orders and SL/TP were evaluated against supplied historical ticks."
                ),
                "swap_model_note": (
                    "Rollover swap accrued at 17:00 America/New_York (triple swap on Wednesday)."
                    if enable_swap
                    else "Overnight rollover swap accrual was disabled for this run."
                ),
                "loss_limit_disclaimer": (
                    "Daily/weekly/drawdown thresholds are halt policies, not guarantees against "
                    "market gaps, slippage spikes, or broker stop-out."
                ),
            }

            completed_at = utc_now()
            return BacktestRunResult(
                run_id=run_id,
                strategy_id=strat.strategy_id,
                strategy_version=strat.version,
                symbol=sym,
                timeframe=tf,
                dataset_source=source,
                status="COMPLETED",
                metrics=metrics,
                trades=closed_trades,
                equity_curve=equity_curve,
                drawdown_curve=drawdown_curve,
                parameters=strat.params,
                zero_lookahead_verified=zero_lookahead_verified,
                candle_ambiguity_count=candle_ambiguity_count,
                precision_mode=precision_mode,
                risk_rejections=risk_rejections,
                limitations=limitations,
                evaluation_report=eval_report.model_dump(mode="json"),
                started_at=started_at,
                completed_at=completed_at,
            )
        except Exception as exc:
            return BacktestRunResult(
                run_id=run_id,
                strategy_id=request.strategy_id,
                strategy_version=request.strategy_version,
                symbol=sym,
                timeframe=tf,
                dataset_source=request.dataset_source,
                status="FAILED",
                metrics=BacktestMetrics(ending_balance_usd=float(request.initial_balance_usd)),
                parameters=dict(request.parameters),
                zero_lookahead_verified=False,
                precision_mode="TICK_REPLAY" if ticks else "OHLCV_CONSERVATIVE",
                started_at=started_at,
                completed_at=utc_now(),
                error_message=str(exc),
            )

    @staticmethod
    def persist_result(session: Session, result: BacktestResult) -> BacktestRunModel:
        """Persist a backtest run and its trades into SQLite ``backtest_runs`` + ``backtest_trades``."""
        params_payload = dict(result.parameters)
        if isinstance(result, BacktestRunResult):
            params_payload["_replay"] = {
                "precision_mode": result.precision_mode,
                "candle_ambiguity_count": result.candle_ambiguity_count,
                "limitations": result.limitations,
                "risk_rejections_count": len(result.risk_rejections),
                "risk_rejection_reasons": result.evaluation_report.get("risk_rejection_reasons", {}),
            }

        existing = session.get(BacktestRunModel, result.run_id)
        if existing is None:
            run_row = BacktestRunModel(
                run_id=result.run_id,
                strategy_id=result.strategy_id,
                strategy_version=result.strategy_version,
                symbol=result.symbol,
                timeframe=result.timeframe.value,
                dataset_source=result.dataset_source.value,
                status=result.status,
                parameters_json=params_payload,
                metrics_json=result.metrics.model_dump(mode="json"),
                equity_curve_json=list(result.equity_curve),
                zero_lookahead_verified=result.zero_lookahead_verified,
                error_message=result.error_message,
                started_at=result.started_at,
                completed_at=result.completed_at,
            )
            session.add(run_row)
        else:
            existing.status = result.status
            existing.parameters_json = params_payload
            existing.metrics_json = result.metrics.model_dump(mode="json")
            existing.equity_curve_json = list(result.equity_curve)
            existing.zero_lookahead_verified = result.zero_lookahead_verified
            existing.error_message = result.error_message
            existing.completed_at = result.completed_at
            run_row = existing

        for tr in result.trades:
            if session.get(BacktestTradeModel, tr.trade_id) is None:
                session.add(
                    BacktestTradeModel(
                        trade_id=tr.trade_id,
                        run_id=result.run_id,
                        symbol=tr.symbol,
                        side=tr.side.value,
                        entry_time_utc=tr.entry_time_utc,
                        exit_time_utc=tr.exit_time_utc,
                        entry_price=tr.entry_price,
                        exit_price=tr.exit_price,
                        stop_loss=tr.stop_loss,
                        take_profit=tr.take_profit,
                        volume=tr.volume,
                        gross_pnl_usd=tr.gross_pnl_usd,
                        costs_usd=tr.costs_usd,
                        net_pnl_usd=tr.net_pnl_usd,
                        r_multiple=tr.r_multiple,
                        exit_reason=tr.exit_reason,
                        bars_held=tr.bars_held,
                        metadata_json=dict(tr.metadata),
                    )
                )

        session.commit()
        return run_row

    @staticmethod
    def export_csv(result: BacktestResult, path: str | Path) -> Path:
        """Export backtest trade ledger to CSV."""
        target = Path(path).expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=_CSV_FIELDS)
            writer.writeheader()
            for tr in result.trades:
                meta = tr.metadata or {}
                writer.writerow(
                    {
                        "trade_id": tr.trade_id,
                        "symbol": tr.symbol,
                        "side": tr.side.value,
                        "entry_time_utc": tr.entry_time_utc.isoformat(),
                        "exit_time_utc": tr.exit_time_utc.isoformat(),
                        "entry_price": tr.entry_price,
                        "exit_price": tr.exit_price,
                        "stop_loss": tr.stop_loss,
                        "take_profit": tr.take_profit,
                        "volume": tr.volume,
                        "gross_pnl_usd": tr.gross_pnl_usd,
                        "costs_usd": tr.costs_usd,
                        "net_pnl_usd": tr.net_pnl_usd,
                        "r_multiple": tr.r_multiple,
                        "exit_reason": tr.exit_reason,
                        "bars_held": tr.bars_held,
                        "strategy_id": meta.get("strategy_id", result.strategy_id),
                        "session": meta.get("session", ""),
                        "commission_usd": meta.get("commission_usd", 0.0),
                        "swap_usd": meta.get("swap_usd", 0.0),
                        "spread_cost_usd": meta.get("spread_cost_usd", 0.0),
                        "slippage_cost_usd": meta.get("slippage_cost_usd", 0.0),
                        "ambiguous_bar": meta.get("ambiguous_bar", False),
                    }
                )
        return target

    @staticmethod
    def export_json(result: BacktestResult, path: str | Path) -> Path:
        """Export full backtest result payload as strict JSON (no NaN/Inf)."""
        target = Path(path).expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = result.model_dump(mode="json")
        target.write_text(json.dumps(payload, indent=2, allow_nan=False), encoding="utf-8")
        return target

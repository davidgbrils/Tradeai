"""Deterministic performance evaluation and diagnostic reporting (Agent E02 METRIC)."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from datetime import datetime, timezone
from statistics import median
from typing import Any, Sequence

import numpy as np
from pydantic import Field

from nexus.engines.session import SessionEngine
from nexus.schemas.backtest import BacktestMetrics, BacktestTrade
from nexus.schemas.common import NexusSchema, Timeframe
from nexus.schemas.trading import DealInfo

UTC = timezone.utc

# FX 24/5 annualization factors (~252 trading days per year).
PERIODS_PER_YEAR: dict[Timeframe, float] = {
    Timeframe.M1: 252.0 * 1440.0,
    Timeframe.M5: 252.0 * 288.0,
    Timeframe.M15: 252.0 * 96.0,
    Timeframe.M30: 252.0 * 48.0,
    Timeframe.H1: 252.0 * 24.0,
    Timeframe.H4: 252.0 * 6.0,
    Timeframe.D1: 252.0,
    Timeframe.W1: 52.0,
}


def _ensure_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=UTC)
    return ts.astimezone(UTC)


def _parse_ts(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return _ensure_utc(value)
    if isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            return _ensure_utc(datetime.fromisoformat(text))
        except ValueError:
            return None
    return None


def _clean_float(value: float | None, decimals: int = 6) -> float | None:
    """Return rounded finite float or ``None`` (prevents NaN/Inf in JSON payloads)."""
    if value is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    return round(num, decimals)


def _percentile(values: Sequence[float], pct: float) -> float | None:
    if not values:
        return None
    arr = np.asarray(values, dtype=np.float64)
    val = float(np.percentile(arr, pct))
    return _clean_float(val, 4)


class _NormalizedTrade:
    """Internal unified view over ``BacktestTrade`` or ``DealInfo`` records."""

    __slots__ = (
        "trade_id",
        "strategy_id",
        "symbol",
        "session",
        "entry_time_utc",
        "exit_time_utc",
        "gross_pnl_usd",
        "costs_usd",
        "net_pnl_usd",
        "r_multiple",
        "holding_minutes",
        "commission_usd",
        "swap_usd",
        "swap_cost_usd",
        "spread_cost_usd",
        "slippage_cost_usd",
        "entry_slippage_points",
        "exit_slippage_points",
    )

    def __init__(
        self,
        *,
        trade_id: str,
        strategy_id: str,
        symbol: str,
        session: str,
        entry_time_utc: datetime,
        exit_time_utc: datetime,
        gross_pnl_usd: float,
        costs_usd: float,
        net_pnl_usd: float,
        r_multiple: float | None,
        commission_usd: float,
        swap_usd: float,
        swap_cost_usd: float,
        spread_cost_usd: float,
        slippage_cost_usd: float,
        entry_slippage_points: float | None,
        exit_slippage_points: float | None,
    ) -> None:
        self.trade_id = trade_id
        self.strategy_id = strategy_id
        self.symbol = symbol
        self.session = session
        self.entry_time_utc = entry_time_utc
        self.exit_time_utc = exit_time_utc
        self.gross_pnl_usd = gross_pnl_usd
        self.costs_usd = max(0.0, costs_usd)
        self.net_pnl_usd = net_pnl_usd
        self.r_multiple = r_multiple
        delta_sec = max(0.0, (exit_time_utc - entry_time_utc).total_seconds())
        self.holding_minutes = delta_sec / 60.0
        self.commission_usd = max(0.0, commission_usd)
        self.swap_usd = swap_usd
        self.swap_cost_usd = max(0.0, swap_cost_usd)
        self.spread_cost_usd = max(0.0, spread_cost_usd)
        self.slippage_cost_usd = max(0.0, slippage_cost_usd)
        self.entry_slippage_points = entry_slippage_points
        self.exit_slippage_points = exit_slippage_points


class EvaluationReport(NexusSchema):
    """Comprehensive Section 23 evaluation output with JSON-safe finite values."""

    # Core headline metrics
    net_profit: float = 0.0
    gross_profit: float = 0.0
    gross_loss: float = 0.0
    win_rate: float = Field(default=0.0, ge=0.0, le=100.0)
    profit_factor: float | None = None
    expectancy: float = 0.0
    expectancy_r: float = 0.0
    max_drawdown_pct: float = Field(default=0.0, ge=0.0)
    max_drawdown_usd: float = Field(default=0.0, ge=0.0)
    avg_r_multiple: float = 0.0
    sharpe_ratio: float | None = None
    sortino_ratio: float | None = None
    recovery_factor: float | None = None
    calmar_ratio: float | None = None
    max_consecutive_wins: int = Field(default=0, ge=0)
    max_consecutive_losses: int = Field(default=0, ge=0)
    avg_holding_minutes: float = Field(default=0.0, ge=0.0)
    avg_bars_held: float = Field(default=0.0, ge=0.0)
    total_trades: int = Field(default=0, ge=0)
    winning_trades: int = Field(default=0, ge=0)
    losing_trades: int = Field(default=0, ge=0)
    breakeven_trades: int = Field(default=0, ge=0)
    avg_win_usd: float = 0.0
    avg_loss_usd: float = 0.0
    ending_balance_usd: float = 0.0
    net_return_pct: float = 0.0

    # Cost metrics
    total_costs: float = Field(default=0.0, ge=0.0)
    total_commission: float = Field(default=0.0, ge=0.0)
    total_swap: float = 0.0
    total_swap_cost: float = Field(default=0.0, ge=0.0)
    total_spread_cost: float = Field(default=0.0, ge=0.0)
    total_slippage_cost: float = Field(default=0.0, ge=0.0)

    # Diagnostic breakdowns
    strategy_breakdown: dict[str, dict[str, Any]] = Field(default_factory=dict)
    symbol_breakdown: dict[str, dict[str, Any]] = Field(default_factory=dict)
    session_breakdown: dict[str, dict[str, Any]] = Field(default_factory=dict)
    cost_breakdown: dict[str, Any] = Field(default_factory=dict)
    slippage_analysis: dict[str, Any] = Field(default_factory=dict)
    signal_rejection_stats: dict[str, Any] = Field(default_factory=dict)
    risk_rejection_reasons: dict[str, int] = Field(default_factory=dict)
    agent_latency_summary: dict[str, dict[str, float | int | None]] = Field(default_factory=dict)
    execution_error_rate: float = Field(default=0.0, ge=0.0, le=1.0)
    metadata: dict[str, Any] = Field(default_factory=dict)


class PerformanceEvaluationEngine:
    """Agent E02 METRIC — deterministic performance & telemetry evaluation."""

    def __init__(self, session_engine: SessionEngine | None = None) -> None:
        self.session_engine = session_engine if session_engine is not None else SessionEngine()

    def _normalize_trades(
        self,
        records: Sequence[BacktestTrade | DealInfo],
        *,
        default_strategy_id: str = "UNKNOWN",
    ) -> list[_NormalizedTrade]:
        if not records:
            return []

        if isinstance(records[0], BacktestTrade):
            out: list[_NormalizedTrade] = []
            for item in records:
                assert isinstance(item, BacktestTrade)
                meta = item.metadata or {}
                entry_ts = _ensure_utc(item.entry_time_utc)
                exit_ts = _ensure_utc(item.exit_time_utc)
                strategy_id = str(meta.get("strategy_id") or default_strategy_id)
                session_name = str(
                    meta.get("session") or self.session_engine.get_session_info(entry_ts).name
                )
                commission = float(meta.get("commission_usd", 0.0) or 0.0)
                swap_usd = float(meta.get("swap_usd", 0.0) or 0.0)
                swap_cost = float(meta.get("swap_cost_usd", max(0.0, -swap_usd)) or 0.0)
                if commission == 0.0 and swap_cost == 0.0 and item.costs_usd > 0.0:
                    commission = float(item.costs_usd)
                spread_cost = float(meta.get("spread_cost_usd", 0.0) or 0.0)
                slip_cost = float(meta.get("slippage_cost_usd", 0.0) or 0.0)
                entry_slip = meta.get("entry_slippage_points")
                exit_slip = meta.get("exit_slippage_points")

                out.append(
                    _NormalizedTrade(
                        trade_id=item.trade_id,
                        strategy_id=strategy_id,
                        symbol=item.symbol.upper(),
                        session=session_name,
                        entry_time_utc=entry_ts,
                        exit_time_utc=exit_ts,
                        gross_pnl_usd=float(item.gross_pnl_usd),
                        costs_usd=float(item.costs_usd),
                        net_pnl_usd=float(item.net_pnl_usd),
                        r_multiple=float(item.r_multiple) if math.isfinite(item.r_multiple) else 0.0,
                        commission_usd=commission,
                        swap_usd=swap_usd,
                        swap_cost_usd=swap_cost,
                        spread_cost_usd=spread_cost,
                        slippage_cost_usd=slip_cost,
                        entry_slippage_points=float(entry_slip) if entry_slip is not None else None,
                        exit_slippage_points=float(exit_slip) if exit_slip is not None else None,
                    )
                )
            out.sort(key=lambda t: (t.exit_time_utc, t.entry_time_utc, t.trade_id))
            return out

        # Normalize DealInfo records (pair IN/OUT by position_id when present).
        in_deals: dict[str, DealInfo] = {}
        out_trades: list[_NormalizedTrade] = []
        for deal in records:
            assert isinstance(deal, DealInfo)
            deal_ts = _ensure_utc(deal.executed_at)
            if deal.entry_type == "IN":
                if deal.position_id:
                    in_deals[deal.position_id] = deal
                continue
            entry_deal = in_deals.pop(deal.position_id, None) if deal.position_id else None
            entry_ts = _ensure_utc(entry_deal.executed_at) if entry_deal is not None else deal_ts
            entry_comm = abs(float(entry_deal.commission)) if entry_deal is not None else 0.0
            exit_comm = abs(float(deal.commission))
            total_comm = entry_comm + exit_comm
            swap_usd = float(deal.swap) + (float(entry_deal.swap) if entry_deal is not None else 0.0)
            swap_cost = max(0.0, -swap_usd)
            gross_pnl = float(deal.profit)
            net_pnl = gross_pnl - total_comm + swap_usd
            costs_usd = total_comm + swap_cost
            session_name = self.session_engine.get_session_info(entry_ts).name
            out_trades.append(
                _NormalizedTrade(
                    trade_id=deal.deal_id,
                    strategy_id=default_strategy_id,
                    symbol=deal.symbol.upper(),
                    session=session_name,
                    entry_time_utc=entry_ts,
                    exit_time_utc=deal_ts,
                    gross_pnl_usd=gross_pnl,
                    costs_usd=costs_usd,
                    net_pnl_usd=net_pnl,
                    r_multiple=None,
                    commission_usd=total_comm,
                    swap_usd=swap_usd,
                    swap_cost_usd=swap_cost,
                    spread_cost_usd=0.0,
                    slippage_cost_usd=0.0,
                    entry_slippage_points=None,
                    exit_slippage_points=None,
                )
            )
        out_trades.sort(key=lambda t: (t.exit_time_utc, t.entry_time_utc, t.trade_id))
        return out_trades

    @staticmethod
    def _compute_drawdown_stats(
        equities: Sequence[float],
        initial_balance: float,
    ) -> tuple[float, float]:
        if not equities:
            return 0.0, 0.0
        peak = max(float(initial_balance), float(equities[0]))
        max_dd_usd = 0.0
        max_dd_pct = 0.0
        for raw in equities:
            eq = float(raw)
            if not math.isfinite(eq):
                continue
            if eq > peak:
                peak = eq
            dd_usd = peak - eq
            if dd_usd > max_dd_usd:
                max_dd_usd = dd_usd
            if peak > 0.0:
                dd_pct = (dd_usd / peak) * 100.0
                if dd_pct > max_dd_pct:
                    max_dd_pct = dd_pct
        return max_dd_usd, max_dd_pct

    @staticmethod
    def _compute_streaks(trades: Sequence[_NormalizedTrade]) -> tuple[int, int]:
        max_wins = 0
        max_losses = 0
        cur_wins = 0
        cur_losses = 0
        for tr in trades:
            if tr.net_pnl_usd > 0.0:
                cur_wins += 1
                cur_losses = 0
                if cur_wins > max_wins:
                    max_wins = cur_wins
            elif tr.net_pnl_usd < 0.0:
                cur_losses += 1
                cur_wins = 0
                if cur_losses > max_losses:
                    max_losses = cur_losses
            else:
                cur_wins = 0
                cur_losses = 0
        return max_wins, max_losses

    @staticmethod
    def _infer_periods_per_year(
        equity_curve: Sequence[dict[str, float | str]],
        timeframe: Timeframe | None,
    ) -> tuple[float, str]:
        if timeframe is not None and timeframe in PERIODS_PER_YEAR:
            return PERIODS_PER_YEAR[timeframe], f"timeframe:{timeframe.value}"
        if len(equity_curve) >= 3:
            timestamps: list[datetime] = []
            for point in equity_curve:
                ts = _parse_ts(point.get("timestamp_utc") or point.get("time"))
                if ts is not None:
                    timestamps.append(ts)
            if len(timestamps) >= 3:
                deltas = [
                    (timestamps[i] - timestamps[i - 1]).total_seconds()
                    for i in range(1, len(timestamps))
                    if (timestamps[i] - timestamps[i - 1]).total_seconds() > 0.0
                ]
                if deltas:
                    med_sec = float(median(deltas))
                    if med_sec > 0.0:
                        inferred = (252.0 * 86400.0) / med_sec
                        return max(1.0, min(362880.0, inferred)), "inferred_from_timestamps"
        return 252.0, "default_daily"

    @staticmethod
    def _summarize_group(group_trades: Sequence[_NormalizedTrade]) -> dict[str, Any]:
        total = len(group_trades)
        wins = [t for t in group_trades if t.net_pnl_usd > 0.0]
        losses = [t for t in group_trades if t.net_pnl_usd < 0.0]
        breakeven = total - len(wins) - len(losses)
        gross_profit = sum(t.net_pnl_usd for t in wins)
        gross_loss = abs(sum(t.net_pnl_usd for t in losses))
        net_profit = gross_profit - gross_loss
        pf = (gross_profit / gross_loss) if gross_loss > 0.0 else None
        r_vals = [t.r_multiple for t in group_trades if t.r_multiple is not None]
        avg_r = (sum(r_vals) / len(r_vals)) if r_vals else 0.0
        total_costs = sum(t.costs_usd for t in group_trades)
        return {
            "total_trades": total,
            "wins": len(wins),
            "losses": len(losses),
            "breakeven": breakeven,
            "win_rate_pct": _clean_float((len(wins) / total * 100.0) if total else 0.0, 4) or 0.0,
            "net_profit_usd": _clean_float(net_profit, 4) or 0.0,
            "gross_profit_usd": _clean_float(gross_profit, 4) or 0.0,
            "gross_loss_usd": _clean_float(gross_loss, 4) or 0.0,
            "profit_factor": _clean_float(pf, 4),
            "expectancy_usd": _clean_float((net_profit / total) if total else 0.0, 4) or 0.0,
            "avg_r_multiple": _clean_float(avg_r, 4) or 0.0,
            "total_costs_usd": _clean_float(total_costs, 4) or 0.0,
            "avg_holding_minutes": _clean_float(
                (sum(t.holding_minutes for t in group_trades) / total) if total else 0.0, 2
            )
            or 0.0,
        }

    @staticmethod
    def _summarize_latencies(
        agent_latencies_ms: dict[str, Sequence[float]] | None,
    ) -> dict[str, dict[str, float | int | None]]:
        if not agent_latencies_ms:
            return {}
        summary: dict[str, dict[str, float | int | None]] = {}
        for agent_id in sorted(agent_latencies_ms.keys()):
            raw_vals = [
                float(v) for v in agent_latencies_ms[agent_id] if v is not None and math.isfinite(float(v)) and float(v) >= 0.0
            ]
            if not raw_vals:
                summary[agent_id] = {
                    "count": 0,
                    "min_ms": None,
                    "mean_ms": None,
                    "median_ms": None,
                    "p95_ms": None,
                    "max_ms": None,
                }
                continue
            summary[agent_id] = {
                "count": len(raw_vals),
                "min_ms": _clean_float(min(raw_vals), 4),
                "mean_ms": _clean_float(sum(raw_vals) / len(raw_vals), 4),
                "median_ms": _clean_float(float(median(raw_vals)), 4),
                "p95_ms": _percentile(raw_vals, 95.0),
                "max_ms": _clean_float(max(raw_vals), 4),
            }
        return summary

    def evaluate(
        self,
        trades: Sequence[BacktestTrade | DealInfo],
        *,
        initial_balance_usd: float = 15.0,
        equity_curve: Sequence[dict[str, float | str]] | None = None,
        timeframe: Timeframe | None = None,
        default_strategy_id: str = "UNKNOWN",
        risk_free_rate_annual: float = 0.0,
        risk_rejections: Sequence[dict[str, Any]] | None = None,
        risk_rejection_reasons: dict[str, int] | None = None,
        signal_rejection_stats: dict[str, Any] | None = None,
        signals_evaluated: int = 0,
        proposals_generated: int = 0,
        signal_rejection_reasons: dict[str, int] | None = None,
        agent_latencies_ms: dict[str, Sequence[float]] | None = None,
        execution_attempts: int = 0,
        execution_errors: int = 0,
    ) -> EvaluationReport:
        """Compute all Section 23 metrics and diagnostic breakdowns deterministically."""
        init_bal = max(0.0, float(initial_balance_usd))
        norm = self._normalize_trades(trades, default_strategy_id=default_strategy_id)
        total_trades = len(norm)

        wins = [t for t in norm if t.net_pnl_usd > 0.0]
        losses = [t for t in norm if t.net_pnl_usd < 0.0]
        breakeven = total_trades - len(wins) - len(losses)

        gross_profit = sum(t.net_pnl_usd for t in wins)
        gross_loss = abs(sum(t.net_pnl_usd for t in losses))
        net_profit = sum(t.net_pnl_usd for t in norm)
        ending_balance = init_bal + net_profit
        net_return_pct = (net_profit / init_bal * 100.0) if init_bal > 0.0 else 0.0

        win_rate = (len(wins) / total_trades * 100.0) if total_trades > 0 else 0.0
        profit_factor = (gross_profit / gross_loss) if gross_loss > 0.0 else None
        expectancy = (net_profit / total_trades) if total_trades > 0 else 0.0
        avg_win = (gross_profit / len(wins)) if wins else 0.0
        avg_loss = (gross_loss / len(losses)) if losses else 0.0

        r_values = [t.r_multiple for t in norm if t.r_multiple is not None and math.isfinite(t.r_multiple)]
        avg_r = (sum(r_values) / len(r_values)) if r_values else 0.0

        avg_holding_minutes = (
            sum(t.holding_minutes for t in norm) / total_trades if total_trades > 0 else 0.0
        )
        bars_held_list = [
            int(item.bars_held) for item in trades if isinstance(item, BacktestTrade)
        ]
        avg_bars_held = (sum(bars_held_list) / len(bars_held_list)) if bars_held_list else 0.0
        max_consec_wins, max_consec_losses = self._compute_streaks(norm)

        # Build equity series for drawdown and risk-adjusted ratios.
        eq_points = list(equity_curve or [])
        eq_values: list[float] = []
        if eq_points:
            for pt in eq_points:
                raw_eq = pt.get("equity")
                if raw_eq is not None:
                    try:
                        val = float(raw_eq)
                        if math.isfinite(val):
                            eq_values.append(val)
                    except (TypeError, ValueError):
                        pass
            if eq_values:
                ending_balance = eq_values[-1]
                net_profit_curve = ending_balance - init_bal
                # Keep trade sum exact when trades exist; equity curve already tracks ending balance.
                if total_trades == 0 and abs(net_profit_curve) > 0.0:
                    net_profit = net_profit_curve
                    net_return_pct = (net_profit / init_bal * 100.0) if init_bal > 0.0 else 0.0
        else:
            running = init_bal
            eq_values.append(running)
            for tr in norm:
                running += tr.net_pnl_usd
                eq_values.append(running)

        max_dd_usd, max_dd_pct = self._compute_drawdown_stats(eq_values, init_bal)

        # Sharpe & Sortino computed strictly from period returns without emitting NaN/Inf.
        sharpe_ratio: float | None = None
        sortino_ratio: float | None = None
        periods_per_year, sharpe_basis = self._infer_periods_per_year(eq_points, timeframe)

        if len(eq_values) >= 3:
            arr = np.asarray(eq_values, dtype=np.float64)
            prev = arr[:-1]
            valid = prev > 0.0
            rets = np.zeros_like(prev)
            rets[valid] = (arr[1:][valid] - prev[valid]) / prev[valid]
            rets = rets[valid]
            if rets.size >= 2:
                rf_per_period = risk_free_rate_annual / periods_per_year
                excess = rets - rf_per_period
                mean_ex = float(np.mean(excess))
                std_ex = float(np.std(excess, ddof=1))
                if std_ex > 1e-12:
                    sharpe_ratio = (mean_ex / std_ex) * math.sqrt(periods_per_year)
                downside = np.minimum(0.0, excess)
                downside_dev = float(np.sqrt(np.mean(downside * downside)))
                if downside_dev > 1e-12:
                    sortino_ratio = (mean_ex / downside_dev) * math.sqrt(periods_per_year)
        elif total_trades >= 2:
            # Fallback to trade-level returns when no bar-by-bar equity curve is supplied.
            sharpe_basis = "trade_sequence_unannualized"
            trade_rets: list[float] = []
            bal = init_bal
            for tr in norm:
                if bal > 0.0:
                    trade_rets.append(tr.net_pnl_usd / bal)
                bal += tr.net_pnl_usd
            if len(trade_rets) >= 2:
                r_arr = np.asarray(trade_rets, dtype=np.float64)
                mean_r = float(np.mean(r_arr))
                std_r = float(np.std(r_arr, ddof=1))
                if std_r > 1e-12:
                    sharpe_ratio = (mean_r / std_r) * math.sqrt(float(len(trade_rets)))
                downside = np.minimum(0.0, r_arr)
                dd_dev = float(np.sqrt(np.mean(downside * downside)))
                if dd_dev > 1e-12:
                    sortino_ratio = (mean_r / dd_dev) * math.sqrt(float(len(trade_rets)))

        recovery_factor = (net_profit / max_dd_usd) if max_dd_usd > 0.0 else None

        # Calmar ratio = annualized return % / max drawdown % (only if curve span > 0 and max_dd > 0).
        calmar_ratio: float | None = None
        if max_dd_pct > 0.0 and len(eq_points) >= 2:
            t0 = _parse_ts(eq_points[0].get("timestamp_utc") or eq_points[0].get("time"))
            t1 = _parse_ts(eq_points[-1].get("timestamp_utc") or eq_points[-1].get("time"))
            if t0 is not None and t1 is not None and t1 > t0:
                years = (t1 - t0).total_seconds() / (365.25 * 86400.0)
                if years >= (1.0 / 365.25):
                    ann_return_pct = net_return_pct / years
                    calmar_ratio = ann_return_pct / max_dd_pct

        # Costs and slippage breakdown
        total_commission = sum(t.commission_usd for t in norm)
        total_swap = sum(t.swap_usd for t in norm)
        total_swap_cost = sum(t.swap_cost_usd for t in norm)
        total_spread_cost = sum(t.spread_cost_usd for t in norm)
        total_slippage_cost = sum(t.slippage_cost_usd for t in norm)
        total_costs = sum(t.costs_usd for t in norm)
        all_in_friction = total_commission + total_swap_cost + total_spread_cost + total_slippage_cost
        cost_to_gross = (total_costs / gross_profit * 100.0) if gross_profit > 0.0 else None

        entry_slips = [t.entry_slippage_points for t in norm if t.entry_slippage_points is not None]
        exit_slips = [t.exit_slippage_points for t in norm if t.exit_slippage_points is not None]
        all_slips = [*entry_slips, *exit_slips]
        slippage_analysis: dict[str, Any] = {
            "trades_with_slippage_data": sum(
                1 for t in norm if t.entry_slippage_points is not None or t.exit_slippage_points is not None
            ),
            "avg_entry_slippage_points": _clean_float(
                sum(entry_slips) / len(entry_slips), 4
            )
            if entry_slips
            else 0.0,
            "avg_exit_slippage_points": _clean_float(
                sum(exit_slips) / len(exit_slips), 4
            )
            if exit_slips
            else 0.0,
            "max_slippage_points": _clean_float(max(all_slips), 4) if all_slips else 0.0,
            "total_slippage_cost_usd": _clean_float(total_slippage_cost, 4) or 0.0,
            "avg_slippage_cost_usd": _clean_float(
                (total_slippage_cost / total_trades) if total_trades > 0 else 0.0, 4
            )
            or 0.0,
        }

        cost_breakdown: dict[str, Any] = {
            "total_costs_usd": _clean_float(total_costs, 4) or 0.0,
            "total_commission_usd": _clean_float(total_commission, 4) or 0.0,
            "total_swap_usd": _clean_float(total_swap, 4) or 0.0,
            "total_swap_cost_usd": _clean_float(total_swap_cost, 4) or 0.0,
            "total_spread_cost_usd": _clean_float(total_spread_cost, 4) or 0.0,
            "total_slippage_cost_usd": _clean_float(total_slippage_cost, 4) or 0.0,
            "all_in_friction_usd": _clean_float(all_in_friction, 4) or 0.0,
            "cost_to_gross_profit_pct": _clean_float(cost_to_gross, 4),
            "accounting_note": (
                "spread_cost_usd and slippage_cost_usd are already embedded inside broker fill prices "
                "(gross_pnl_usd); total_costs_usd tracks explicit cash fees (commission + swap debits) "
                "so net_pnl_usd = gross_pnl_usd - commission_usd + swap_usd without double-counting."
            ),
        }

        # Group breakdowns
        by_strategy: dict[str, list[_NormalizedTrade]] = defaultdict(list)
        by_symbol: dict[str, list[_NormalizedTrade]] = defaultdict(list)
        by_session: dict[str, list[_NormalizedTrade]] = defaultdict(list)
        for tr in norm:
            by_strategy[tr.strategy_id].append(tr)
            by_symbol[tr.symbol].append(tr)
            by_session[tr.session].append(tr)

        strategy_breakdown = {k: self._summarize_group(by_strategy[k]) for k in sorted(by_strategy)}
        symbol_breakdown = {k: self._summarize_group(by_symbol[k]) for k in sorted(by_symbol)}
        session_breakdown = {k: self._summarize_group(by_session[k]) for k in sorted(by_session)}

        # Rejections telemetry
        rej_counter: Counter[str] = Counter()
        if risk_rejection_reasons:
            for code, cnt in risk_rejection_reasons.items():
                rej_counter[str(code)] += int(cnt)
        if risk_rejections:
            for rec in risk_rejections:
                codes = rec.get("rejection_codes") or []
                for code in codes:
                    rej_counter[str(code)] += 1
        sorted_risk_rejections = {
            k: int(v) for k, v in sorted(rej_counter.items(), key=lambda kv: (-kv[1], kv[0]))
        }

        if signal_rejection_stats is not None:
            sig_stats = dict(signal_rejection_stats)
        else:
            rejected_proposals = len(risk_rejections) if risk_rejections is not None else 0
            if proposals_generated > 0:
                approval_rate = max(
                    0.0, min(100.0, ((proposals_generated - rejected_proposals) / proposals_generated) * 100.0)
                )
            else:
                approval_rate = 0.0
            sig_stats = {
                "signals_evaluated": int(signals_evaluated),
                "proposals_generated": int(proposals_generated),
                "signals_with_no_setup": max(0, int(signals_evaluated) - int(proposals_generated)),
                "proposals_rejected_by_risk": rejected_proposals,
                "signal_rejection_reasons": dict(signal_rejection_reasons or {}),
                "approval_rate_pct": _clean_float(approval_rate, 2) or 0.0,
            }

        latency_summary = self._summarize_latencies(agent_latencies_ms)
        exec_error_rate = (
            max(0.0, min(1.0, float(execution_errors) / float(execution_attempts)))
            if execution_attempts > 0
            else 0.0
        )

        return EvaluationReport(
            net_profit=_clean_float(net_profit, 4) or 0.0,
            gross_profit=_clean_float(gross_profit, 4) or 0.0,
            gross_loss=_clean_float(gross_loss, 4) or 0.0,
            win_rate=_clean_float(win_rate, 4) or 0.0,
            profit_factor=_clean_float(profit_factor, 4),
            expectancy=_clean_float(expectancy, 4) or 0.0,
            expectancy_r=_clean_float(avg_r, 4) or 0.0,
            max_drawdown_pct=_clean_float(max_dd_pct, 4) or 0.0,
            max_drawdown_usd=_clean_float(max_dd_usd, 4) or 0.0,
            avg_r_multiple=_clean_float(avg_r, 4) or 0.0,
            sharpe_ratio=_clean_float(sharpe_ratio, 4),
            sortino_ratio=_clean_float(sortino_ratio, 4),
            recovery_factor=_clean_float(recovery_factor, 4),
            calmar_ratio=_clean_float(calmar_ratio, 4),
            max_consecutive_wins=max_consec_wins,
            max_consecutive_losses=max_consec_losses,
            avg_holding_minutes=_clean_float(avg_holding_minutes, 2) or 0.0,
            avg_bars_held=_clean_float(avg_bars_held, 2) or 0.0,
            total_trades=total_trades,
            winning_trades=len(wins),
            losing_trades=len(losses),
            breakeven_trades=breakeven,
            avg_win_usd=_clean_float(avg_win, 4) or 0.0,
            avg_loss_usd=_clean_float(avg_loss, 4) or 0.0,
            ending_balance_usd=_clean_float(ending_balance, 4) or 0.0,
            net_return_pct=_clean_float(net_return_pct, 4) or 0.0,
            total_costs=_clean_float(total_costs, 4) or 0.0,
            total_commission=_clean_float(total_commission, 4) or 0.0,
            total_swap=_clean_float(total_swap, 4) or 0.0,
            total_swap_cost=_clean_float(total_swap_cost, 4) or 0.0,
            total_spread_cost=_clean_float(total_spread_cost, 4) or 0.0,
            total_slippage_cost=_clean_float(total_slippage_cost, 4) or 0.0,
            strategy_breakdown=strategy_breakdown,
            symbol_breakdown=symbol_breakdown,
            session_breakdown=session_breakdown,
            cost_breakdown=cost_breakdown,
            slippage_analysis=slippage_analysis,
            signal_rejection_stats=sig_stats,
            risk_rejection_reasons=sorted_risk_rejections,
            agent_latency_summary=latency_summary,
            execution_error_rate=_clean_float(exec_error_rate, 6) or 0.0,
            metadata={
                "sharpe_basis": sharpe_basis,
                "periods_per_year": round(periods_per_year, 2),
                "initial_balance_usd": _clean_float(init_bal, 4) or 0.0,
                "equity_curve_points": len(eq_values),
            },
        )

    @staticmethod
    def to_backtest_metrics(
        report: EvaluationReport,
        *,
        data_warning: str | None = None,
    ) -> BacktestMetrics:
        """Convert an ``EvaluationReport`` to the canonical ``BacktestMetrics`` schema."""
        return BacktestMetrics(
            total_trades=report.total_trades,
            winning_trades=report.winning_trades,
            losing_trades=report.losing_trades,
            win_rate_pct=min(100.0, max(0.0, report.win_rate)),
            net_profit_usd=report.net_profit,
            net_return_pct=report.net_return_pct,
            gross_profit_usd=report.gross_profit,
            gross_loss_usd=report.gross_loss,
            profit_factor=report.profit_factor,
            expectancy_usd=report.expectancy,
            expectancy_r=report.expectancy_r,
            max_drawdown_usd=max(0.0, report.max_drawdown_usd),
            max_drawdown_pct=max(0.0, report.max_drawdown_pct),
            sharpe_ratio=report.sharpe_ratio,
            sortino_ratio=report.sortino_ratio,
            calmar_ratio=report.calmar_ratio,
            avg_win_usd=report.avg_win_usd,
            avg_loss_usd=report.avg_loss_usd,
            avg_bars_held=report.avg_bars_held,
            total_costs_usd=report.total_costs,
            ending_balance_usd=report.ending_balance_usd,
            data_warning=data_warning,
        )

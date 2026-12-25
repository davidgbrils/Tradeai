"""Parameter optimization, strategy comparison, walk-forward, Monte Carlo, and cost sensitivity."""

from __future__ import annotations

import itertools
import math
import random
import uuid
from typing import Any, Literal, Sequence

import numpy as np
import pandas as pd
from pydantic import Field

from nexus.engines.backtest import BacktestEngine, BacktestRunResult
from nexus.engines.risk import RiskPolicy
from nexus.schemas.backtest import (
    BacktestMetrics,
    BacktestRequest,
    BacktestTrade,
    MonteCarloResult,
    WalkForwardResult,
)
from nexus.schemas.common import DataSourceType, NexusSchema, Timeframe
from nexus.strategies.registry import StrategyRegistry, get_default_registry

ObjectiveName = Literal["NET_PROFIT", "SHARPE", "PROFIT_FACTOR", "EXPECTANCY_R"]


def _clean_float(value: float | None, decimals: int = 4) -> float | None:
    if value is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    return round(num, decimals)


def _score_metrics(metrics: BacktestMetrics, objective: ObjectiveName) -> float:
    """Return a deterministic finite ranking score (higher is better)."""
    if objective == "NET_PROFIT":
        return float(metrics.net_profit_usd)
    if objective == "SHARPE":
        return float(metrics.sharpe_ratio) if metrics.sharpe_ratio is not None else -10.0
    if objective == "PROFIT_FACTOR":
        if metrics.total_trades == 0:
            return 0.0
        if metrics.profit_factor is not None:
            return float(metrics.profit_factor)
        return 10.0 if metrics.gross_profit_usd > 0.0 else 0.0
    # Default: EXPECTANCY_R
    return float(metrics.expectancy_r)


def _expand_grid(param_grid: dict[str, Sequence[Any]]) -> list[dict[str, Any]]:
    if not param_grid:
        return [{}]
    keys = sorted(param_grid.keys())
    values = [list(param_grid[k]) for k in keys]
    if any(len(v) == 0 for v in values):
        return [{}]
    return [dict(zip(keys, combo, strict=True)) for combo in itertools.product(*values)]


class DetailedMonteCarloResult(MonteCarloResult):
    """Canonical ``MonteCarloResult`` extended with 5th-percentile max drawdown."""

    p05_max_drawdown_pct: float = Field(default=0.0, ge=0.0)
    method: Literal["bootstrap", "reshuffle"] = "bootstrap"
    seed: int = 42

    def to_canonical(self) -> MonteCarloResult:
        return MonteCarloResult(
            run_id=self.run_id,
            simulations=self.simulations,
            median_ending_balance=self.median_ending_balance,
            p05_ending_balance=self.p05_ending_balance,
            p95_ending_balance=self.p95_ending_balance,
            median_max_drawdown_pct=self.median_max_drawdown_pct,
            p95_max_drawdown_pct=self.p95_max_drawdown_pct,
            probability_of_loss_pct=self.probability_of_loss_pct,
            probability_of_ruin_pct=self.probability_of_ruin_pct,
            distribution=list(self.distribution),
        )


class OptimizationSummary(NexusSchema):
    """Ranked result of grid or random search optimization."""

    run_id: str
    method: Literal["GRID", "RANDOM"]
    strategy_id: str
    symbol: str
    timeframe: Timeframe
    objective: ObjectiveName
    total_candidates: int
    total_evaluated: int
    best_params: dict[str, Any] = Field(default_factory=dict)
    best_score: float = 0.0
    best_metrics: dict[str, Any] = Field(default_factory=dict)
    results: list[dict[str, Any]] = Field(default_factory=list)
    data_warning: str | None = None


class StrategyComparisonResult(NexusSchema):
    """Side-by-side deterministic evaluation of multiple strategies."""

    run_id: str
    symbol: str
    timeframe: Timeframe
    objective: ObjectiveName
    best_strategy_id: str | None = None
    comparison: list[dict[str, Any]] = Field(default_factory=list)
    data_warning: str | None = None


class CostSensitivityResult(NexusSchema):
    """Performance degradation matrix across spread multipliers and slippage levels."""

    run_id: str
    strategy_id: str
    symbol: str
    timeframe: Timeframe
    baseline_net_profit_usd: float = 0.0
    remains_profitable_at_2x_spread: bool = False
    scenarios: list[dict[str, Any]] = Field(default_factory=list)
    data_warning: str | None = None


class OptimizationEngine:
    """Robustness, search, comparison, walk-forward, and stress-testing engine."""

    def __init__(
        self,
        backtest_engine: BacktestEngine | None = None,
        *,
        strategy_registry: StrategyRegistry | None = None,
    ) -> None:
        self.registry = strategy_registry if strategy_registry is not None else get_default_registry()
        self.backtest_engine = (
            backtest_engine
            if backtest_engine is not None
            else BacktestEngine(strategy_registry=self.registry)
        )

    def _preload_data(
        self,
        base_request: BacktestRequest,
        *,
        ohlcv_df: pd.DataFrame | None = None,
        mtf_data: dict[str, pd.DataFrame] | None = None,
    ) -> tuple[pd.DataFrame, dict[str, pd.DataFrame]]:
        """Load primary and MTF frames once so repeated search runs never re-read Parquet."""
        if ohlcv_df is not None:
            primary_df, source = self.backtest_engine._load_primary_df(base_request, ohlcv_df=ohlcv_df)
        else:
            primary_df, source = self.backtest_engine._load_primary_df(base_request)

        if mtf_data is not None:
            return primary_df, dict(mtf_data)

        strat = self.registry.instantiate(base_request.strategy_id, params=base_request.parameters or None)
        frames = self.backtest_engine._load_mtf_frames(base_request, primary_df, strat, source)
        raw_mtf = {k: v[0] for k, v in frames.items()}
        return primary_df, raw_mtf

    def _run_batch(
        self,
        base_request: BacktestRequest,
        combos: list[dict[str, Any]],
        *,
        method: Literal["GRID", "RANDOM"],
        total_candidates: int,
        objective: ObjectiveName,
        risk_policy: RiskPolicy | None = None,
        ohlcv_df: pd.DataFrame | None = None,
        mtf_data: dict[str, pd.DataFrame] | None = None,
        backtest_kwargs: dict[str, Any] | None = None,
    ) -> OptimizationSummary:
        run_id = f"opt-{uuid.uuid4().hex[:12]}"
        primary_df, cached_mtf = self._preload_data(
            base_request, ohlcv_df=ohlcv_df, mtf_data=mtf_data
        )
        bt_kw = dict(backtest_kwargs or {})

        entries: list[dict[str, Any]] = []
        warning: str | None = (
            "SYNTHETIC_SEED_DATA: Optimization results reflect synthetic bars only; "
            "do NOT treat parameter rankings as live edge."
            if base_request.dataset_source == DataSourceType.SYNTHETIC_SEED_DATA
            else None
        )

        for idx, override in enumerate(combos):
            merged_params = {**base_request.parameters, **override}
            req = base_request.model_copy(update={"parameters": merged_params})
            res: BacktestRunResult = self.backtest_engine.run(
                req,
                risk_policy=risk_policy,
                ohlcv_df=primary_df,
                mtf_data=cached_mtf,
                **bt_kw,
            )
            score = _score_metrics(res.metrics, objective) if res.status == "COMPLETED" else -1e6
            entries.append(
                {
                    "rank_index": idx,
                    "run_id": res.run_id,
                    "status": res.status,
                    "params": merged_params,
                    "score": _clean_float(score, 4) or 0.0,
                    "total_trades": res.metrics.total_trades,
                    "win_rate_pct": res.metrics.win_rate_pct,
                    "net_profit_usd": res.metrics.net_profit_usd,
                    "profit_factor": res.metrics.profit_factor,
                    "expectancy_r": res.metrics.expectancy_r,
                    "max_drawdown_pct": res.metrics.max_drawdown_pct,
                    "sharpe_ratio": res.metrics.sharpe_ratio,
                    "total_costs_usd": res.metrics.total_costs_usd,
                    "candle_ambiguity_count": res.candle_ambiguity_count,
                    "error_message": res.error_message,
                }
            )

        entries.sort(
            key=lambda e: (
                e["status"] == "COMPLETED",
                e["score"],
                e["net_profit_usd"],
                -e["max_drawdown_pct"],
            ),
            reverse=True,
        )
        best = entries[0] if entries else {}
        return OptimizationSummary(
            run_id=run_id,
            method=method,
            strategy_id=base_request.strategy_id,
            symbol=base_request.symbol.upper(),
            timeframe=base_request.timeframe,
            objective=objective,
            total_candidates=total_candidates,
            total_evaluated=len(entries),
            best_params=dict(best.get("params", {})),
            best_score=float(best.get("score", 0.0)),
            best_metrics={
                k: best.get(k)
                for k in (
                    "total_trades",
                    "win_rate_pct",
                    "net_profit_usd",
                    "profit_factor",
                    "expectancy_r",
                    "max_drawdown_pct",
                    "sharpe_ratio",
                    "total_costs_usd",
                )
            }
            if best
            else {},
            results=entries,
            data_warning=warning,
        )

    def grid_search(
        self,
        base_request: BacktestRequest,
        param_grid: dict[str, Sequence[Any]],
        max_runs: int = 25,
        *,
        objective: ObjectiveName = "EXPECTANCY_R",
        risk_policy: RiskPolicy | None = None,
        ohlcv_df: pd.DataFrame | None = None,
        mtf_data: dict[str, pd.DataFrame] | None = None,
        **backtest_kwargs: Any,
    ) -> OptimizationSummary:
        """Exhaustive deterministic grid search capped at ``max_runs``."""
        all_combos = _expand_grid(param_grid)
        limit = max(1, int(max_runs))
        selected = all_combos[:limit]
        return self._run_batch(
            base_request,
            selected,
            method="GRID",
            total_candidates=len(all_combos),
            objective=objective,
            risk_policy=risk_policy,
            ohlcv_df=ohlcv_df,
            mtf_data=mtf_data,
            backtest_kwargs=backtest_kwargs,
        )

    def random_search(
        self,
        base_request: BacktestRequest,
        param_grid: dict[str, Sequence[Any]],
        max_runs: int = 25,
        *,
        seed: int = 42,
        objective: ObjectiveName = "EXPECTANCY_R",
        risk_policy: RiskPolicy | None = None,
        ohlcv_df: pd.DataFrame | None = None,
        mtf_data: dict[str, pd.DataFrame] | None = None,
        **backtest_kwargs: Any,
    ) -> OptimizationSummary:
        """Deterministic random search without replacement over ``param_grid``."""
        all_combos = _expand_grid(param_grid)
        rng = random.Random(seed)
        limit = min(max(1, int(max_runs)), len(all_combos))
        selected = rng.sample(all_combos, k=limit)
        return self._run_batch(
            base_request,
            selected,
            method="RANDOM",
            total_candidates=len(all_combos),
            objective=objective,
            risk_policy=risk_policy,
            ohlcv_df=ohlcv_df,
            mtf_data=mtf_data,
            backtest_kwargs=backtest_kwargs,
        )

    def compare_strategies(
        self,
        base_request: BacktestRequest,
        strategy_ids: Sequence[str],
        *,
        objective: ObjectiveName = "EXPECTANCY_R",
        risk_policy: RiskPolicy | None = None,
        ohlcv_df: pd.DataFrame | None = None,
        mtf_data: dict[str, pd.DataFrame] | None = None,
        **backtest_kwargs: Any,
    ) -> StrategyComparisonResult:
        """Evaluate multiple strategies side-by-side on identical data and cost assumptions."""
        run_id = f"cmp-{uuid.uuid4().hex[:12]}"
        primary_df, cached_mtf = self._preload_data(
            base_request, ohlcv_df=ohlcv_df, mtf_data=mtf_data
        )
        rows: list[dict[str, Any]] = []
        warning: str | None = (
            "SYNTHETIC_SEED_DATA: Strategy comparison on synthetic bars is for verification only."
            if base_request.dataset_source == DataSourceType.SYNTHETIC_SEED_DATA
            else None
        )

        for sid in strategy_ids:
            req = base_request.model_copy(update={"strategy_id": sid, "parameters": {}})
            res = self.backtest_engine.run(
                req,
                risk_policy=risk_policy,
                ohlcv_df=primary_df,
                mtf_data=cached_mtf,
                **backtest_kwargs,
            )
            score = _score_metrics(res.metrics, objective) if res.status == "COMPLETED" else -1e6
            meta = self.registry.get(sid) if sid in self.registry else None
            rows.append(
                {
                    "strategy_id": sid,
                    "strategy_status": meta.status.value if meta is not None else "UNKNOWN",
                    "run_id": res.run_id,
                    "status": res.status,
                    "precision_mode": res.precision_mode,
                    "total_trades": res.metrics.total_trades,
                    "win_rate_pct": res.metrics.win_rate_pct,
                    "net_profit_usd": res.metrics.net_profit_usd,
                    "profit_factor": res.metrics.profit_factor,
                    "expectancy_r": res.metrics.expectancy_r,
                    "max_drawdown_pct": res.metrics.max_drawdown_pct,
                    "sharpe_ratio": res.metrics.sharpe_ratio,
                    "sortino_ratio": res.metrics.sortino_ratio,
                    "total_costs_usd": res.metrics.total_costs_usd,
                    "candle_ambiguity_count": res.candle_ambiguity_count,
                    "risk_rejection_count": len(res.risk_rejections),
                    "score": _clean_float(score, 4) or 0.0,
                    "error_message": res.error_message,
                }
            )

        rows.sort(
            key=lambda r: (r["status"] == "COMPLETED", r["score"], r["net_profit_usd"]),
            reverse=True,
        )
        best_sid = rows[0]["strategy_id"] if rows else None
        return StrategyComparisonResult(
            run_id=run_id,
            symbol=base_request.symbol.upper(),
            timeframe=base_request.timeframe,
            objective=objective,
            best_strategy_id=best_sid,
            comparison=rows,
            data_warning=warning,
        )

    def walk_forward(
        self,
        base_request: BacktestRequest,
        param_grid: dict[str, Sequence[Any]],
        folds: int = 3,
        train_ratio: float = 0.7,
        *,
        objective: ObjectiveName = "EXPECTANCY_R",
        max_runs_per_fold: int = 12,
        min_oos_trades: int = 1,
        risk_policy: RiskPolicy | None = None,
        ohlcv_df: pd.DataFrame | None = None,
        mtf_data: dict[str, pd.DataFrame] | None = None,
        **backtest_kwargs: Any,
    ) -> WalkForwardResult:
        """Rolling chronological walk-forward validation with non-overlapping OOS windows."""
        run_id = f"wf-{uuid.uuid4().hex[:12]}"
        k_folds = max(1, int(folds))
        ratio = float(train_ratio)
        if not (0.1 < ratio < 0.95):
            raise ValueError(f"train_ratio must be in (0.1, 0.95), got {train_ratio}")

        primary_df, cached_mtf = self._preload_data(
            base_request, ohlcv_df=ohlcv_df, mtf_data=mtf_data
        )
        start_bound = pd.Timestamp(base_request.start_time_utc) if base_request.start_time_utc else None
        end_bound = pd.Timestamp(base_request.end_time_utc) if base_request.end_time_utc else None
        if start_bound is not None and start_bound.tzinfo is None:
            start_bound = start_bound.tz_localize("UTC")
        if end_bound is not None and end_bound.tzinfo is None:
            end_bound = end_bound.tz_localize("UTC")

        scoped = primary_df
        if start_bound is not None:
            scoped = scoped.loc[scoped["timestamp_utc"] >= start_bound]
        if end_bound is not None:
            scoped = scoped.loc[scoped["close_time_utc"] <= end_bound]
        scoped = scoped.reset_index(drop=True)

        total_bars = len(scoped)
        if total_bars < max(60, k_folds * 30):
            raise ValueError(
                f"Insufficient bars ({total_bars}) for {k_folds}-fold walk-forward validation."
            )

        # Rolling window geometry: non-overlapping OOS segments covering the full forward span.
        oos_frac = 1.0 - ratio
        window_size = int(total_bars / (1.0 + (k_folds - 1) * oos_frac))
        test_size = max(10, int(window_size * oos_frac))
        train_size = window_size - test_size
        if train_size < 20 or test_size < 10:
            raise ValueError(
                f"Invalid fold geometry (train_size={train_size}, test_size={test_size}) for {total_bars} bars."
            )

        windows: list[dict[str, Any]] = []
        is_metrics: list[float] = []
        oos_metrics: list[float] = []
        total_oos_trades = 0

        for fold_idx in range(k_folds):
            tr_start_idx = fold_idx * test_size
            tr_end_idx = tr_start_idx + train_size
            te_start_idx = tr_end_idx
            te_end_idx = total_bars if fold_idx == k_folds - 1 else min(total_bars, te_start_idx + test_size)
            if te_end_idx <= te_start_idx:
                break

            tr_start_ts = pd.Timestamp(scoped["timestamp_utc"].iloc[tr_start_idx]).to_pydatetime()
            tr_end_ts = pd.Timestamp(scoped["close_time_utc"].iloc[tr_end_idx - 1]).to_pydatetime()
            te_start_ts = pd.Timestamp(scoped["timestamp_utc"].iloc[te_start_idx]).to_pydatetime()
            te_end_ts = pd.Timestamp(scoped["close_time_utc"].iloc[te_end_idx - 1]).to_pydatetime()

            train_req = base_request.model_copy(
                update={"start_time_utc": tr_start_ts, "end_time_utc": tr_end_ts}
            )
            train_opt = self.grid_search(
                train_req,
                param_grid,
                max_runs=max_runs_per_fold,
                objective=objective,
                risk_policy=risk_policy,
                ohlcv_df=primary_df,
                mtf_data=cached_mtf,
                **backtest_kwargs,
            )

            test_req = base_request.model_copy(
                update={
                    "start_time_utc": te_start_ts,
                    "end_time_utc": te_end_ts,
                    "parameters": dict(train_opt.best_params),
                }
            )
            oos_res = self.backtest_engine.run(
                test_req,
                risk_policy=risk_policy,
                ohlcv_df=primary_df,
                mtf_data=cached_mtf,
                **backtest_kwargs,
            )
            is_val = float(train_opt.best_score)
            oos_val = _score_metrics(oos_res.metrics, objective) if oos_res.status == "COMPLETED" else 0.0
            is_metrics.append(is_val)
            oos_metrics.append(oos_val)
            total_oos_trades += oos_res.metrics.total_trades

            windows.append(
                {
                    "fold": fold_idx + 1,
                    "train_start_utc": tr_start_ts.isoformat(),
                    "train_end_utc": tr_end_ts.isoformat(),
                    "test_start_utc": te_start_ts.isoformat(),
                    "test_end_utc": te_end_ts.isoformat(),
                    "train_bars": int(tr_end_idx - tr_start_idx),
                    "test_bars": int(te_end_idx - te_start_idx),
                    "best_params": dict(train_opt.best_params),
                    "in_sample_metric": _clean_float(is_val, 4) or 0.0,
                    "out_of_sample_metric": _clean_float(oos_val, 4) or 0.0,
                    "in_sample_trades": int(train_opt.best_metrics.get("total_trades", 0) or 0),
                    "out_of_sample_trades": oos_res.metrics.total_trades,
                    "in_sample_net_profit_usd": float(train_opt.best_metrics.get("net_profit_usd", 0.0) or 0.0),
                    "out_of_sample_net_profit_usd": oos_res.metrics.net_profit_usd,
                    "out_of_sample_drawdown_pct": oos_res.metrics.max_drawdown_pct,
                    "out_of_sample_win_rate_pct": oos_res.metrics.win_rate_pct,
                }
            )

        is_avg = (sum(is_metrics) / len(is_metrics)) if is_metrics else 0.0
        oos_avg = (sum(oos_metrics) / len(oos_metrics)) if oos_metrics else 0.0
        degradation = (oos_avg / is_avg) if abs(is_avg) > 1e-9 else None
        passed = (
            bool(windows)
            and total_oos_trades >= max(1, int(min_oos_trades))
            and oos_avg > 0.0
            and degradation is not None
            and degradation >= 0.5
        )
        return WalkForwardResult(
            run_id=run_id,
            strategy_id=base_request.strategy_id,
            symbol=base_request.symbol.upper(),
            timeframe=base_request.timeframe,
            windows=windows,
            in_sample_avg_metric=_clean_float(is_avg, 4) or 0.0,
            out_of_sample_avg_metric=_clean_float(oos_avg, 4) or 0.0,
            degradation_ratio=_clean_float(degradation, 4),
            passed_robustness=passed,
        )

    @staticmethod
    def monte_carlo(
        trades: Sequence[BacktestTrade | float],
        initial_balance: float,
        iterations: int = 500,
        seed: int = 42,
        *,
        ruin_threshold_pct: float = 50.0,
        method: Literal["bootstrap", "reshuffle"] = "bootstrap",
        bins: int = 20,
    ) -> DetailedMonteCarloResult:
        """Monte Carlo resampling/reshuffling of realized trade PnL sequences."""
        run_id = f"mc-{uuid.uuid4().hex[:12]}"
        n_iter = max(1, int(iterations))
        init_bal = max(0.0, float(initial_balance))
        ruin_equity = init_bal * max(0.0, 1.0 - float(ruin_threshold_pct) / 100.0)

        pnl_vals = [
            float(t.net_pnl_usd) if isinstance(t, BacktestTrade) else float(t)
            for t in trades
        ]
        pnl_arr = np.asarray([p for p in pnl_vals if math.isfinite(p)], dtype=np.float64)
        n_trades = pnl_arr.size

        if n_trades == 0:
            return DetailedMonteCarloResult(
                run_id=run_id,
                simulations=n_iter,
                median_ending_balance=round(init_bal, 4),
                p05_ending_balance=round(init_bal, 4),
                p95_ending_balance=round(init_bal, 4),
                p05_max_drawdown_pct=0.0,
                median_max_drawdown_pct=0.0,
                p95_max_drawdown_pct=0.0,
                probability_of_loss_pct=0.0,
                probability_of_ruin_pct=0.0,
                distribution=[
                    {"bin_start": round(init_bal, 4), "bin_end": round(init_bal, 4), "count": float(n_iter), "pct": 100.0}
                ],
                method=method,
                seed=seed,
            )

        rng = np.random.default_rng(seed)
        ending_balances = np.empty(n_iter, dtype=np.float64)
        max_drawdowns = np.empty(n_iter, dtype=np.float64)
        loss_count = 0
        ruin_count = 0

        for idx in range(n_iter):
            if method == "reshuffle":
                seq = rng.permutation(pnl_arr)
            else:
                seq = rng.choice(pnl_arr, size=n_trades, replace=True)

            equity_path = np.empty(n_trades + 1, dtype=np.float64)
            equity_path[0] = init_bal
            np.cumsum(seq, out=equity_path[1:])
            equity_path[1:] += init_bal
            np.maximum(equity_path, 0.0, out=equity_path)

            peaks = np.maximum.accumulate(equity_path)
            with np.errstate(divide="ignore", invalid="ignore"):
                dd_pct = np.where(peaks > 0.0, (peaks - equity_path) / peaks * 100.0, 0.0)
            max_dd = float(np.max(dd_pct))
            end_bal = float(equity_path[-1])

            ending_balances[idx] = end_bal
            max_drawdowns[idx] = max_dd
            if end_bal < init_bal:
                loss_count += 1
            if float(np.min(equity_path)) <= ruin_equity:
                ruin_count += 1

        counts, edges = np.histogram(ending_balances, bins=max(1, int(bins)))
        distribution = [
            {
                "bin_start": round(float(edges[i]), 4),
                "bin_end": round(float(edges[i + 1]), 4),
                "count": float(counts[i]),
                "pct": round(float(counts[i]) / n_iter * 100.0, 2),
            }
            for i in range(len(counts))
        ]

        return DetailedMonteCarloResult(
            run_id=run_id,
            simulations=n_iter,
            median_ending_balance=round(float(np.percentile(ending_balances, 50)), 4),
            p05_ending_balance=round(float(np.percentile(ending_balances, 5)), 4),
            p95_ending_balance=round(float(np.percentile(ending_balances, 95)), 4),
            p05_max_drawdown_pct=round(float(np.percentile(max_drawdowns, 5)), 4),
            median_max_drawdown_pct=round(float(np.percentile(max_drawdowns, 50)), 4),
            p95_max_drawdown_pct=round(float(np.percentile(max_drawdowns, 95)), 4),
            probability_of_loss_pct=round(loss_count / n_iter * 100.0, 2),
            probability_of_ruin_pct=round(ruin_count / n_iter * 100.0, 2),
            distribution=distribution,
            method=method,
            seed=seed,
        )

    def cost_sensitivity(
        self,
        base_request: BacktestRequest,
        spread_multipliers: Sequence[float] = (1.0, 1.5, 2.0),
        slippage_values: Sequence[float] = (0.0, 2.0, 5.0),
        *,
        risk_policy: RiskPolicy | None = None,
        ohlcv_df: pd.DataFrame | None = None,
        mtf_data: dict[str, pd.DataFrame] | None = None,
        **backtest_kwargs: Any,
    ) -> CostSensitivityResult:
        """Stress-test strategy performance across spread multipliers and slippage points."""
        run_id = f"cs-{uuid.uuid4().hex[:12]}"
        primary_df, cached_mtf = self._preload_data(
            base_request, ohlcv_df=ohlcv_df, mtf_data=mtf_data
        )
        warning: str | None = (
            "SYNTHETIC_SEED_DATA: Cost sensitivity reflects synthetic bars only."
            if base_request.dataset_source == DataSourceType.SYNTHETIC_SEED_DATA
            else None
        )

        scenarios: list[dict[str, Any]] = []
        baseline_pnl: float | None = None
        profitable_2x = False

        for sm in spread_multipliers:
            for slp in slippage_values:
                req = base_request.model_copy(update={"slippage_points": float(slp)})
                res = self.backtest_engine.run(
                    req,
                    risk_policy=risk_policy,
                    ohlcv_df=primary_df,
                    mtf_data=cached_mtf,
                    spread_multiplier=float(sm),
                    **backtest_kwargs,
                )
                cost_bd = res.evaluation_report.get("cost_breakdown", {})
                pnl = res.metrics.net_profit_usd
                if abs(float(sm) - 1.0) < 1e-9 and (
                    baseline_pnl is None or abs(float(slp) - float(base_request.slippage_points)) < 1e-9
                ):
                    baseline_pnl = pnl
                if float(sm) >= 2.0 and pnl > 0.0:
                    profitable_2x = True

                scenarios.append(
                    {
                        "spread_multiplier": float(sm),
                        "slippage_points": float(slp),
                        "status": res.status,
                        "total_trades": res.metrics.total_trades,
                        "win_rate_pct": res.metrics.win_rate_pct,
                        "net_profit_usd": pnl,
                        "profit_factor": res.metrics.profit_factor,
                        "expectancy_r": res.metrics.expectancy_r,
                        "max_drawdown_pct": res.metrics.max_drawdown_pct,
                        "total_costs_usd": res.metrics.total_costs_usd,
                        "total_spread_cost_usd": cost_bd.get("total_spread_cost_usd", 0.0),
                        "total_slippage_cost_usd": cost_bd.get("total_slippage_cost_usd", 0.0),
                        "risk_rejection_count": len(res.risk_rejections),
                    }
                )

        base_val = baseline_pnl if baseline_pnl is not None else (scenarios[0]["net_profit_usd"] if scenarios else 0.0)
        for row in scenarios:
            row["net_profit_delta_usd"] = round(float(row["net_profit_usd"]) - float(base_val), 4)

        return CostSensitivityResult(
            run_id=run_id,
            strategy_id=base_request.strategy_id,
            symbol=base_request.symbol.upper(),
            timeframe=base_request.timeframe,
            baseline_net_profit_usd=round(float(base_val), 4),
            remains_profitable_at_2x_spread=profitable_2x,
            scenarios=scenarios,
            data_warning=warning,
        )

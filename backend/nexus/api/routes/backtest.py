"""Backtesting, export, grid search, strategy comparison, walk-forward, Monte Carlo, and cost sensitivity."""

from __future__ import annotations

import csv
import io
import json
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from nexus.api.deps import NexusRuntime, get_runtime, require_auth
from nexus.db.models import BacktestRunModel, BacktestTradeModel
from nexus.db.session import get_db
from nexus.schemas.backtest import BacktestRequest
from nexus.schemas.common import Timeframe, utc_now

router = APIRouter(tags=["backtest", "optimization"])


class GridSearchRequest(BaseModel):
    base_request: BacktestRequest
    param_grid: dict[str, list[Any]]
    max_runs: int = Field(default=25, ge=1, le=200)
    objective: str = "EXPECTANCY_R"


class CompareStrategiesRequest(BaseModel):
    base_request: BacktestRequest
    strategy_ids: list[str]
    objective: str = "EXPECTANCY_R"


class WalkForwardRequest(BaseModel):
    base_request: BacktestRequest
    param_grid: dict[str, list[Any]] = Field(default_factory=dict)
    folds: int = Field(default=3, ge=2, le=10)
    train_ratio: float = Field(default=0.7, gt=0.2, lt=0.95)
    objective: str = "EXPECTANCY_R"
    max_runs_per_fold: int = Field(default=10, ge=1, le=50)
    min_oos_trades: int = Field(default=1, ge=0)


class MonteCarloRequest(BaseModel):
    trades_pnl: list[float] = Field(default_factory=list)
    initial_balance: float = Field(default=1000.0, gt=0.0)
    iterations: int = Field(default=500, ge=50, le=10000)
    seed: int = 42
    ruin_threshold_pct: float = Field(default=50.0, gt=0.0, le=100.0)
    method: str = "RESAMPLE"
    run_id: str | None = None


class CostSensitivityRequest(BaseModel):
    base_request: BacktestRequest
    spread_multipliers: list[float] = Field(default_factory=lambda: [1.0, 1.5, 2.0])
    slippage_values: list[float] = Field(default_factory=lambda: [0.0, 2.0, 5.0])


def _run_row_to_dict(row: BacktestRunModel, trades: list[BacktestTradeModel] | None = None) -> dict[str, Any]:
    return {
        "run_id": row.run_id,
        "strategy_id": row.strategy_id,
        "strategy_version": row.strategy_version,
        "symbol": row.symbol,
        "timeframe": row.timeframe,
        "dataset_source": row.dataset_source,
        "status": row.status,
        "metrics": dict(row.metrics_json or {}),
        "trades": [
            {
                "trade_id": t.trade_id,
                "symbol": t.symbol,
                "side": t.side,
                "entry_time_utc": t.entry_time_utc.isoformat() if t.entry_time_utc else None,
                "exit_time_utc": t.exit_time_utc.isoformat() if t.exit_time_utc else None,
                "entry_price": float(t.entry_price),
                "exit_price": float(t.exit_price),
                "stop_loss": float(t.stop_loss),
                "take_profit": float(t.take_profit),
                "volume": float(t.volume),
                "gross_pnl_usd": float(t.gross_pnl_usd),
                "costs_usd": float(t.costs_usd),
                "net_pnl_usd": float(t.net_pnl_usd),
                "r_multiple": float(t.r_multiple),
                "exit_reason": t.exit_reason,
                "bars_held": int(t.bars_held),
                "metadata": dict(t.metadata_json or {}),
            }
            for t in (trades or [])
        ],
        "equity_curve": list(row.equity_curve_json or []),
        "parameters": dict(row.parameters_json or {}),
        "zero_lookahead_verified": bool(row.zero_lookahead_verified),
        "started_at": row.started_at.isoformat() if row.started_at else utc_now().isoformat(),
        "completed_at": row.completed_at.isoformat() if row.completed_at else None,
        "error_message": row.error_message,
    }


@router.post("/backtest/run")
def run_backtest(
    request: BacktestRequest,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    try:
        result = runtime.backtest_engine.run(request)
        runtime.backtest_engine.persist_result(db, result)
        runtime.audit.log(
            actor=actor,
            action="backtest.run",
            resource_type="backtest_run",
            resource_id=result.run_id,
            details={"strategy_id": result.strategy_id, "symbol": result.symbol, "timeframe": result.timeframe.value},
        )
        return result.model_dump(mode="json")
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/backtest/runs")
def list_backtest_runs(
    limit: int = Query(default=25, ge=1, le=200),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    rows = db.execute(
        select(BacktestRunModel).order_by(desc(BacktestRunModel.started_at)).limit(limit)
    ).scalars().all()
    return [_run_row_to_dict(row) for row in rows]


@router.get("/backtest/runs/{run_id}")
def get_backtest_run(
    run_id: str,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    row = db.get(BacktestRunModel, run_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Backtest run not found: {run_id}")
    trades = db.execute(
        select(BacktestTradeModel).where(BacktestTradeModel.run_id == run_id)
    ).scalars().all()
    return _run_row_to_dict(row, list(trades))


@router.get("/backtest/runs/{run_id}/export")
def export_backtest_run(
    run_id: str,
    format: str = Query(default="json", pattern="^(json|csv)$"),
    db: Session = Depends(get_db),
) -> Response:
    row = db.get(BacktestRunModel, run_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Backtest run not found: {run_id}")
    trades = list(
        db.execute(select(BacktestTradeModel).where(BacktestTradeModel.run_id == run_id)).scalars().all()
    )
    payload = _run_row_to_dict(row, trades)
    if format == "csv":
        buf = io.StringIO()
        fieldnames = [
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
        ]
        writer = csv.DictWriter(buf, fieldnames=fieldnames)
        writer.writeheader()
        for t in payload["trades"]:
            writer.writerow({k: t.get(k) for k in fieldnames})
        return Response(
            content=buf.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="backtest_{run_id}.csv"'},
        )
    return Response(
        content=json.dumps(payload, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="backtest_{run_id}.json"'},
    )


def _dump_any(obj: Any) -> dict[str, Any]:
    if hasattr(obj, "model_dump"):
        return obj.model_dump(mode="json")
    if hasattr(obj, "__dict__"):
        return json.loads(json.dumps(obj.__dict__, default=str))
    return {"result": str(obj)}


@router.get("/optimization/runs")
def list_optimization_runs(runtime: NexusRuntime = Depends(get_runtime)) -> list[dict[str, Any]]:
    return list(runtime.optimization_runs)


@router.post("/optimization/grid")
def run_grid_search(
    body: GridSearchRequest,
    _actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    try:
        res = runtime.optimization_engine.grid_search(
            body.base_request,
            body.param_grid,
            max_runs=body.max_runs,
            objective=body.objective,  # type: ignore[arg-type]
        )
        record = {"run_id": f"opt_grid_{uuid4().hex[:10]}", "kind": "grid", "created_at": utc_now().isoformat(), **_dump_any(res)}
        runtime.optimization_runs.appendleft(record)
        return record
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/optimization/compare")
def compare_strategies(
    body: CompareStrategiesRequest,
    _actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    try:
        res = runtime.optimization_engine.compare_strategies(
            body.base_request,
            body.strategy_ids,
            objective=body.objective,  # type: ignore[arg-type]
        )
        record = {"run_id": f"opt_cmp_{uuid4().hex[:10]}", "kind": "compare", "created_at": utc_now().isoformat(), **_dump_any(res)}
        runtime.optimization_runs.appendleft(record)
        return record
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/optimization/walk-forward")
def run_walk_forward(
    body: WalkForwardRequest,
    _actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    try:
        res = runtime.optimization_engine.walk_forward(
            body.base_request,
            body.param_grid,
            folds=body.folds,
            train_ratio=body.train_ratio,
            objective=body.objective,  # type: ignore[arg-type]
            max_runs_per_fold=body.max_runs_per_fold,
            min_oos_trades=body.min_oos_trades,
        )
        record = {"run_id": f"opt_wf_{uuid4().hex[:10]}", "kind": "walk_forward", "created_at": utc_now().isoformat(), **_dump_any(res)}
        runtime.optimization_runs.appendleft(record)
        return record
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/optimization/monte-carlo")
def run_monte_carlo(
    body: MonteCarloRequest,
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    pnl_series = list(body.trades_pnl)
    if not pnl_series and body.run_id:
        trades = db.execute(
            select(BacktestTradeModel).where(BacktestTradeModel.run_id == body.run_id)
        ).scalars().all()
        pnl_series = [float(t.net_pnl_usd) for t in trades]
    if not pnl_series:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide trades_pnl list or a valid run_id with executed trades.",
        )
    try:
        res = runtime.optimization_engine.monte_carlo(
            pnl_series,
            initial_balance=body.initial_balance,
            iterations=body.iterations,
            seed=body.seed,
            ruin_threshold_pct=body.ruin_threshold_pct,
            method=body.method,  # type: ignore[arg-type]
        )
        record = {"run_id": f"opt_mc_{uuid4().hex[:10]}", "kind": "monte_carlo", "created_at": utc_now().isoformat(), **_dump_any(res)}
        runtime.optimization_runs.appendleft(record)
        return record
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/optimization/cost-sensitivity")
def run_cost_sensitivity(
    body: CostSensitivityRequest,
    _actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    try:
        res = runtime.optimization_engine.cost_sensitivity(
            body.base_request,
            body.spread_multipliers,
            body.slippage_values,
        )
        record = {"run_id": f"opt_cs_{uuid4().hex[:10]}", "kind": "cost_sensitivity", "created_at": utc_now().isoformat(), **_dump_any(res)}
        runtime.optimization_runs.appendleft(record)
        return record
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

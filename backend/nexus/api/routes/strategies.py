"""Strategy catalog, inspection, parameter updates, and enable/disable toggle routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from nexus.api.deps import NexusRuntime, get_runtime, require_auth, strategy_rows_to_dict
from nexus.db.models import StrategyModel, StrategyVersionModel
from nexus.db.session import get_db
from nexus.schemas.common import StrategyStatus, utc_now

router = APIRouter(prefix="/strategies", tags=["strategies"])


class StrategyUpdateRequest(BaseModel):
    status: StrategyStatus | None = None
    parameters: dict[str, Any] | None = None
    enabled: bool | None = None


class StrategyToggleRequest(BaseModel):
    enabled: bool | None = None


def _latest_strategy_version(db: Session, strategy_id: str) -> StrategyVersionModel | None:
    return db.execute(
        select(StrategyVersionModel)
        .where(StrategyVersionModel.strategy_id == strategy_id)
        .order_by(desc(StrategyVersionModel.id))
        .limit(1)
    ).scalar_one_or_none()


@router.get("")
def list_strategies(
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> list[dict[str, Any]]:
    rows = db.execute(select(StrategyModel).order_by(StrategyModel.strategy_id.asc())).scalars().all()
    items = []
    for row in rows:
        ver = _latest_strategy_version(db, row.strategy_id)
        enabled = runtime.strategy_enabled.get(row.strategy_id, row.status != "DISABLED")
        items.append(strategy_rows_to_dict(row, ver, runtime_enabled=enabled))
    return items


@router.get("/{strategy_id}")
def get_strategy(
    strategy_id: str,
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    row = db.get(StrategyModel, strategy_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Strategy not found: {strategy_id}")
    ver = _latest_strategy_version(db, row.strategy_id)
    enabled = runtime.strategy_enabled.get(row.strategy_id, row.status != "DISABLED")
    payload = strategy_rows_to_dict(row, ver, runtime_enabled=enabled)
    try:
        meta = runtime.strategy_registry.get(strategy_id)
        payload["entry_rules"] = list(meta.entry_rules)
        payload["exit_rules"] = list(meta.exit_rules)
        payload["invalidation_rules"] = list(meta.invalidation_rules)
        payload["regime_requirements"] = list(meta.regime_requirements)
        payload["session_requirements"] = list(meta.session_requirements)
    except KeyError:
        pass
    return payload


@router.patch("/{strategy_id}")
def update_strategy(
    strategy_id: str,
    body: StrategyUpdateRequest,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    row = db.get(StrategyModel, strategy_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Strategy not found: {strategy_id}")
    ver = _latest_strategy_version(db, row.strategy_id)

    if body.status is not None:
        row.status = body.status.value
        runtime.strategy_enabled[strategy_id] = body.status != StrategyStatus.DISABLED
    if body.enabled is not None:
        runtime.strategy_enabled[strategy_id] = body.enabled
        if not body.enabled:
            row.status = StrategyStatus.DISABLED.value
    if body.parameters is not None and ver is not None:
        merged = dict(ver.parameters or {})
        merged.update(body.parameters)
        ver.parameters = merged
    row.updated_at = utc_now()
    db.commit()
    db.refresh(row)

    runtime.audit.log(
        actor=actor,
        action="strategy.updated",
        resource_type="strategy",
        resource_id=strategy_id,
        details=body.model_dump(exclude_none=True),
    )
    enabled = runtime.strategy_enabled.get(strategy_id, row.status != "DISABLED")
    return strategy_rows_to_dict(row, ver, runtime_enabled=enabled)


@router.post("/{strategy_id}/toggle")
def toggle_strategy(
    strategy_id: str,
    body: StrategyToggleRequest | None = None,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    row = db.get(StrategyModel, strategy_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Strategy not found: {strategy_id}")
    current = runtime.strategy_enabled.get(strategy_id, row.status != "DISABLED")
    next_enabled = (not current) if (body is None or body.enabled is None) else bool(body.enabled)
    runtime.strategy_enabled[strategy_id] = next_enabled
    if next_enabled:
        runtime.execution_engine.resume_strategy(strategy_id)
        if row.status == "DISABLED":
            row.status = "EXPERIMENTAL"
    else:
        runtime.execution_engine.stop_strategy(strategy_id, reason="operator_toggle")
        row.status = "DISABLED"
    row.updated_at = utc_now()
    db.commit()
    db.refresh(row)

    runtime.audit.log(
        actor=actor,
        action="strategy.toggled",
        resource_type="strategy",
        resource_id=strategy_id,
        details={"enabled": next_enabled},
    )
    ver = _latest_strategy_version(db, strategy_id)
    return strategy_rows_to_dict(row, ver, runtime_enabled=next_enabled)

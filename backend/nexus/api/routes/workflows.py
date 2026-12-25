"""DAG workflow CRUD, templates, mandatory risk-gate validation, and execution routes."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from nexus.agents.workflow_engine import WorkflowValidationError
from nexus.api.deps import NexusRuntime, get_runtime, require_auth, workflow_rows_to_dict
from nexus.db.models import WorkflowModel, WorkflowVersionModel
from nexus.db.session import get_db
from nexus.schemas.common import utc_now
from nexus.schemas.workflow import WorkflowDefinition, WorkflowRunRecord

router = APIRouter(prefix="/workflows", tags=["workflows"])


def _latest_version(db: Session, workflow_id: str) -> WorkflowVersionModel | None:
    return db.execute(
        select(WorkflowVersionModel)
        .where(WorkflowVersionModel.workflow_id == workflow_id)
        .order_by(desc(WorkflowVersionModel.version))
        .limit(1)
    ).scalar_one_or_none()


def _upsert_workflow(
    db: Session,
    wf: WorkflowDefinition,
    *,
    actor: str,
    runtime: NexusRuntime,
) -> dict[str, Any]:
    validation = runtime.workflow_engine.validate_workflow(wf)
    if not validation.valid:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "WORKFLOW_VALIDATION_FAILED",
                "errors": validation.errors,
                "warnings": validation.warnings,
            },
        )
    existing = db.get(WorkflowModel, wf.workflow_id)
    if existing is None:
        wf_row = WorkflowModel(
            workflow_id=wf.workflow_id,
            name=wf.name,
            description=wf.description,
            active_version=1,
            is_active=wf.is_active,
        )
        db.add(wf_row)
        db.flush()
        next_ver = 1
    else:
        latest = _latest_version(db, wf.workflow_id)
        next_ver = int(latest.version if latest else existing.active_version) + 1
        existing.name = wf.name
        existing.description = wf.description
        existing.active_version = next_ver
        existing.is_active = wf.is_active
        existing.updated_at = utc_now()
        wf_row = existing

    ver_row = WorkflowVersionModel(
        workflow_id=wf.workflow_id,
        version=next_ver,
        nodes_json=[n.model_dump(mode="json") for n in wf.nodes],
        edges_json=[e.model_dump(mode="json") for e in wf.edges],
        metadata_json=dict(wf.metadata),
        validation_status="VALID",
        created_by=actor,
    )
    db.add(ver_row)
    db.commit()
    db.refresh(wf_row)
    db.refresh(ver_row)
    runtime.audit.log(
        actor=actor,
        action="workflow.saved",
        resource_type="workflow",
        resource_id=wf.workflow_id,
        details={"version": next_ver, "nodes": len(wf.nodes), "edges": len(wf.edges)},
    )
    return workflow_rows_to_dict(wf_row, ver_row)


# --- Static routes MUST precede /{workflow_id} ---


@router.get("")
def list_workflows(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    rows = db.execute(select(WorkflowModel).order_by(WorkflowModel.workflow_id.asc())).scalars().all()
    return [workflow_rows_to_dict(row, _latest_version(db, row.workflow_id)) for row in rows]


@router.post("")
def create_workflow(
    definition: WorkflowDefinition,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    return _upsert_workflow(db, definition, actor=actor, runtime=runtime)


@router.get("/templates")
def get_workflow_templates(runtime: NexusRuntime = Depends(get_runtime)) -> list[dict[str, Any]]:
    return [t.model_dump(mode="json") for t in runtime.workflow_engine.get_default_templates()]


@router.post("/validate")
def validate_workflow(
    definition: dict[str, Any],
    _actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    result = runtime.workflow_engine.validate_workflow(definition)
    return result.model_dump(mode="json")


# --- Parameterized /{workflow_id} routes ---


@router.get("/{workflow_id}")
def get_workflow(workflow_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    row = db.get(WorkflowModel, workflow_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Workflow not found: {workflow_id}")
    return workflow_rows_to_dict(row, _latest_version(db, workflow_id))


@router.put("/{workflow_id}")
def save_workflow(
    workflow_id: str,
    definition: WorkflowDefinition,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    normalized = definition.model_copy(update={"workflow_id": workflow_id})
    return _upsert_workflow(db, normalized, actor=actor, runtime=runtime)


@router.post("/{workflow_id}/run")
def run_workflow(
    workflow_id: str,
    payload: dict[str, Any] | None = None,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    row = db.get(WorkflowModel, workflow_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Workflow not found: {workflow_id}")
    ver = _latest_version(db, workflow_id)
    wf_def = WorkflowDefinition.model_validate(workflow_rows_to_dict(row, ver))
    run_id = f"wfr_{uuid4().hex[:12]}"
    body = payload or {}
    symbol = str(body.get("symbol") or "EURUSD").upper()
    try:
        compiled = runtime.workflow_engine.compile_to_langgraph(wf_def)
        final_state = compiled.invoke(
            {
                "workflow_run_id": run_id,
                "symbol": symbol,
                "risk_approved": False,  # Safe dry-run default — never bypasses AEGIS.
                "node_outputs": {},
                "trace": [],
            }
        )
        run_rec = WorkflowRunRecord(
            workflow_run_id=run_id,
            workflow_id=workflow_id,
            version=wf_def.version,
            account_mode=runtime.mode_guard.current_mode,
            symbol=symbol,
            status="COMPLETED",
            summary={
                "trace": list(final_state.get("trace") or []),
                "nodes_executed": len(final_state.get("trace") or []),
                "risk_approved": bool(final_state.get("risk_approved", False)),
            },
            completed_at=utc_now(),
        )
        runtime.workflow_runs.appendleft(run_rec)
        runtime.audit.log(
            actor=actor,
            action="workflow.executed",
            resource_type="workflow_run",
            resource_id=run_id,
            details={"workflow_id": workflow_id, "symbol": symbol},
        )
        return run_rec.model_dump(mode="json")
    except WorkflowValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "WORKFLOW_VALIDATION_FAILED", "errors": exc.result.errors},
        ) from exc


@router.get("/{workflow_id}/runs")
def list_workflow_runs(
    workflow_id: str,
    runtime: NexusRuntime = Depends(get_runtime),
) -> list[dict[str, Any]]:
    return [r.model_dump(mode="json") for r in runtime.workflow_runs if r.workflow_id == workflow_id]

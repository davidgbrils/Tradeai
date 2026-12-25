"""Multi-agent roster, config, chat/command, meetings, tasks, messages, and ATLAS cycle routes."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from nexus.agents.roster import get_roster_entry, resolve_agent_id
from nexus.api.deps import NexusRuntime, agent_row_to_dict, get_runtime, require_auth
from nexus.db.models import AgentMessageModel, AgentModel, AgentRunModel, TaskModel
from nexus.db.repositories import get_active_agent_config, save_agent_config_version
from nexus.db.session import get_db
from nexus.schemas.agents import AgentConfigUpdate, ChatQuery
from nexus.schemas.common import Timeframe, utc_now

router = APIRouter(prefix="/agents", tags=["agents"])


class ToggleAgentRequest(BaseModel):
    enabled: bool | None = None
    reason: str = "operator_toggle"


class CommandRequest(BaseModel):
    query: str = Field(min_length=1, max_length=4000)
    context: dict[str, Any] = Field(default_factory=dict)
    symbol: str | None = None


class MeetingRequest(BaseModel):
    topic: str = Field(min_length=1, max_length=300)
    participant_ids: list[str] = Field(min_length=1)
    context: dict[str, Any] = Field(default_factory=dict)


class RunCycleRequest(BaseModel):
    symbol: str = "EURUSD"
    timeframe: Timeframe = Timeframe.M15
    timeout_seconds: float | None = Field(default=None, gt=0.0, le=120.0)


def _resolve_agent_or_404(agent_id: str) -> str:
    try:
        return resolve_agent_id(agent_id)
    except Exception:
        try:
            return get_roster_entry(agent_id).agent_id
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Unknown agent_id: {agent_id}",
            ) from exc


def _to_json_safe(value: Any, *, _depth: int = 0) -> Any:
    if _depth > 8:
        return str(value)
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    # Avoid serializing huge pandas DataFrames / Series into JSON responses.
    cls_name = type(value).__name__
    mod_name = type(value).__module__
    if mod_name.startswith("pandas") and cls_name in ("DataFrame", "Series"):
        return {"_type": cls_name, "rows": int(len(value))}
    if hasattr(value, "item") and mod_name.startswith("numpy"):
        return value.item()
    if hasattr(value, "model_dump"):
        return _to_json_safe(value.model_dump(mode="json"), _depth=_depth + 1)
    if hasattr(value, "__dataclass_fields__"):
        import dataclasses

        return _to_json_safe(dataclasses.asdict(value), _depth=_depth + 1)
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, dict):
        return {
            str(k): _to_json_safe(v, _depth=_depth + 1)
            for k, v in value.items()
            if str(k) not in ("ohlcv_df", "mtf_bars")
        }
    if isinstance(value, (list, tuple)):
        return [_to_json_safe(item, _depth=_depth + 1) for item in value]
    if hasattr(value, "value"):
        return _to_json_safe(value.value, _depth=_depth + 1)
    return str(value)


def _sanitize_cycle_summary(raw: dict[str, Any]) -> dict[str, Any]:
    """Recursively strip non-JSON-serializable objects (e.g. DataFrames) from ATLAS run_cycle output."""
    drop_keys = {"ohlcv_df", "mtf_bars"}
    return {
        str(k): _to_json_safe(v)
        for k, v in raw.items()
        if str(k) not in drop_keys
    }


# --- Static routes MUST precede /{agent_id} ---


@router.get("")
def list_agents(
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> list[dict[str, Any]]:
    rows = db.execute(select(AgentModel).order_by(AgentModel.agent_id.asc())).scalars().all()
    runtime_statuses = {s["agent_id"]: s for s in runtime.atlas.get_agent_statuses()}
    items = []
    for row in rows:
        item = agent_row_to_dict(row)
        rt = runtime_statuses.get(row.agent_id)
        if rt:
            item["state"] = rt.get("state", item["state"])
            item["enabled"] = rt.get("enabled", item["enabled"])
        items.append(item)
    return items


@router.get("/runs")
def list_agent_runs(
    agent_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=500),
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> list[dict[str, Any]]:
    stmt = select(AgentRunModel)
    if agent_id:
        stmt = stmt.where(AgentRunModel.agent_id == agent_id)
    rows = db.execute(stmt.order_by(desc(AgentRunModel.started_at)).limit(limit)).scalars().all()
    if rows:
        return [
            {
                "run_id": r.run_id,
                "agent_id": r.agent_id,
                "task_id": r.task_id,
                "workflow_run_id": r.workflow_run_id,
                "status": r.status,
                "state_before": r.state_before,
                "state_after": r.state_after,
                "latency_ms": r.latency_ms,
                "model_id": r.model_id,
                "summary": r.summary,
                "started_at": r.started_at.isoformat() if r.started_at else None,
                "completed_at": r.completed_at.isoformat() if r.completed_at else None,
            }
            for r in rows
        ]
    return runtime.atlas.get_run_history(limit=limit)


@router.get("/tasks")
def list_agent_tasks(
    task_status: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    stmt = select(TaskModel)
    if task_status:
        stmt = stmt.where(TaskModel.status == task_status.upper())
    rows = db.execute(stmt.order_by(desc(TaskModel.created_at)).limit(limit)).scalars().all()
    return [
        {
            "task_id": r.task_id,
            "correlation_id": r.correlation_id,
            "workflow_run_id": r.workflow_run_id,
            "agent_id": r.agent_id,
            "task_type": r.task_type,
            "status": r.status,
            "priority": r.priority,
            "input_payload": dict(r.input_payload or {}),
            "output_payload": r.output_payload,
            "error_message": r.error_message,
            "created_at": r.created_at.isoformat() if r.created_at else None,
            "completed_at": r.completed_at.isoformat() if r.completed_at else None,
        }
        for r in rows
    ]


@router.get("/messages")
def list_agent_messages(
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> list[dict[str, Any]]:
    rows = db.execute(
        select(AgentMessageModel).order_by(desc(AgentMessageModel.timestamp_utc)).limit(limit)
    ).scalars().all()
    if rows:
        return [
            {
                "message_id": r.message_id,
                "correlation_id": r.correlation_id,
                "workflow_run_id": r.workflow_run_id,
                "sender_agent_id": r.sender_agent_id,
                "recipient_agent_id": r.recipient_agent_id,
                "channel": r.channel,
                "message_type": r.message_type,
                "content": r.content,
                "structured_payload": dict(r.structured_payload or {}),
                "timestamp_utc": r.timestamp_utc.isoformat() if r.timestamp_utc else None,
            }
            for r in rows
        ]
    msgs = []
    for ev in runtime.event_bus.get_recent(limit=limit * 2):
        ev_type = ev.event_type.value if hasattr(ev.event_type, "value") else str(ev.event_type)
        if ev_type == "agent.message.sent":
            msgs.append(ev.model_dump(mode="json"))
    return msgs[-limit:]


@router.post("/chat")
def agent_chat(
    body: ChatQuery,
    _actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    resp = runtime.chat_service.answer(body, symbol=body.symbol)
    return resp.model_dump(mode="json")


@router.post("/command")
def agent_command(
    body: CommandRequest,
    _actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    symbol = body.symbol or (body.context.get("symbol") if isinstance(body.context.get("symbol"), str) else None)
    resp = runtime.chat_service.answer(ChatQuery(query=body.query, symbol=symbol), symbol=symbol)
    return resp.model_dump(mode="json")


@router.get("/meetings")
def list_meetings(runtime: NexusRuntime = Depends(get_runtime)) -> list[dict[str, Any]]:
    return list(runtime.meetings)


@router.post("/meetings")
async def create_meeting(
    body: MeetingRequest,
    actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    result = runtime.atlas.run_meeting(body.topic, body.participant_ids, context=body.context or None)
    await asyncio.sleep(0.05)
    runtime.office_events.drain_subscriber()
    runtime.meetings.appendleft(result)
    runtime.audit.log(
        actor=actor,
        action="agent.meeting_run",
        resource_type="meeting",
        resource_id=str(result.get("meeting_id") or ""),
        details={"topic": body.topic, "participants": body.participant_ids},
    )
    return result


@router.post("/run-cycle")
async def run_atlas_cycle(
    body: RunCycleRequest | None = None,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    req = body or RunCycleRequest()
    account = runtime.get_active_account(db)
    raw = runtime.atlas.run_cycle(
        req.symbol.upper(),
        req.timeframe,
        mode=runtime.mode_guard.current_mode,
        mode_locked=True if runtime.mode_guard.current_mode.value == "BACKTEST" else False,
        account_info=account,
        timeout_seconds=req.timeout_seconds,
    )
    # Yield so create_task(event_bus.publish(...)) commits and OfficeEventEngine projects all events.
    await asyncio.sleep(0.1)
    runtime.office_events.drain_subscriber()
    summary = _sanitize_cycle_summary(raw)
    runtime.audit.log(
        actor=actor,
        action="atlas.cycle_completed",
        resource_type="workflow_run",
        resource_id=str(summary.get("workflow_run_id") or ""),
        details={"symbol": req.symbol.upper(), "timeframe": req.timeframe.value, "status": summary.get("status")},
    )
    return summary


# --- Parameterized /{agent_id} routes ---


@router.get("/{agent_id}")
def get_agent(
    agent_id: str,
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    canonical = _resolve_agent_or_404(agent_id)
    row = db.get(AgentModel, canonical)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Agent not found: {canonical}")
    item = agent_row_to_dict(row)
    cfg = get_active_agent_config(db, canonical)
    if cfg is not None:
        item["config"] = {
            "version": cfg.version,
            "enabled": cfg.enabled,
            "llm_role": cfg.llm_role,
            "model_id": cfg.model_id,
            "temperature": cfg.temperature,
            "max_tokens": cfg.max_tokens,
            "timeout_seconds": cfg.timeout_seconds,
            "parameters": dict(cfg.parameters_json or {}),
            "reason": cfg.reason,
        }
    return item


@router.get("/{agent_id}/config")
def get_agent_config(agent_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    canonical = _resolve_agent_or_404(agent_id)
    cfg = get_active_agent_config(db, canonical)
    if cfg is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Agent config not found: {canonical}")
    return {
        "agent_id": canonical,
        "version": cfg.version,
        "enabled": cfg.enabled,
        "llm_role": cfg.llm_role,
        "model_id": cfg.model_id,
        "temperature": cfg.temperature,
        "max_tokens": cfg.max_tokens,
        "timeout_seconds": cfg.timeout_seconds,
        "system_prompt": cfg.system_prompt,
        "parameters": dict(cfg.parameters_json or {}),
        "reason": cfg.reason,
        "created_at": cfg.created_at.isoformat() if cfg.created_at else None,
    }


def _save_config_update(
    agent_id: str,
    body: AgentConfigUpdate,
    actor: str,
    db: Session,
    runtime: NexusRuntime,
) -> dict[str, Any]:
    canonical = _resolve_agent_or_404(agent_id)
    entry = get_roster_entry(canonical)
    if entry.is_critical and body.enabled is False:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Critical agent {canonical} cannot be disabled.",
        )
    existing = get_active_agent_config(db, canonical)
    enabled = body.enabled if body.enabled is not None else (existing.enabled if existing else True)
    llm_role = body.llm_role if body.llm_role is not None else (existing.llm_role if existing else entry.model_slot)
    model_id = body.model_id if body.model_id is not None else (existing.model_id if existing else None)
    record = save_agent_config_version(
        db,
        canonical,
        enabled=enabled,
        llm_role=llm_role,
        model_id=model_id,
        temperature=body.temperature if body.temperature is not None else (existing.temperature if existing else 0.1),
        max_tokens=body.max_tokens if body.max_tokens is not None else (existing.max_tokens if existing else 1024),
        timeout_seconds=body.timeout_seconds if body.timeout_seconds is not None else (existing.timeout_seconds if existing else 60.0),
        system_prompt=body.system_prompt if body.system_prompt is not None else (existing.system_prompt if existing else ""),
        parameters=body.parameters if body.parameters is not None else (dict(existing.parameters_json or {}) if existing else {}),
        reason=body.reason,
    )
    if body.model_id is not None:
        runtime.llm_gateway.set_agent_model_override(canonical, body.model_id or None)
    if body.enabled is not None and canonical in runtime.atlas.agents:
        runtime.atlas.agents[canonical].set_enabled(bool(body.enabled))
    runtime.audit.log(
        actor=actor,
        action="agent.config_updated",
        resource_type="agent",
        resource_id=canonical,
        details={"version": record.version, "enabled": enabled, "model_id": model_id},
    )
    row = db.get(AgentModel, canonical)
    return agent_row_to_dict(row) if row else {"agent_id": canonical, "version": record.version}


@router.patch("/{agent_id}")
def patch_agent(
    agent_id: str,
    body: AgentConfigUpdate,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    return _save_config_update(agent_id, body, actor, db, runtime)


@router.put("/{agent_id}/config")
def put_agent_config(
    agent_id: str,
    body: AgentConfigUpdate,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    return _save_config_update(agent_id, body, actor, db, runtime)


@router.patch("/{agent_id}/config")
def patch_agent_config(
    agent_id: str,
    body: AgentConfigUpdate,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    return _save_config_update(agent_id, body, actor, db, runtime)


@router.post("/{agent_id}/toggle")
def toggle_agent(
    agent_id: str,
    body: ToggleAgentRequest | None = None,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    canonical = _resolve_agent_or_404(agent_id)
    entry = get_roster_entry(canonical)
    row = db.get(AgentModel, canonical)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Agent not found: {canonical}")
    next_enabled = (not row.enabled) if (body is None or body.enabled is None) else bool(body.enabled)
    if entry.is_critical and not next_enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Critical agent {canonical} cannot be disabled.",
        )
    return _save_config_update(
        canonical,
        AgentConfigUpdate(enabled=next_enabled, reason=body.reason if body else "operator_toggle"),
        actor,
        db,
        runtime,
    )


@router.post("/{agent_id}/test")
def test_agent(
    agent_id: str,
    _actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    canonical = _resolve_agent_or_404(agent_id)
    entry = get_roster_entry(canonical)
    agent = runtime.atlas.agents.get(canonical)
    if agent is None:
        return {
            "agent_id": canonical,
            "ok": True,
            "role": entry.role,
            "state": "IDLE",
            "uses_llm": entry.uses_llm,
            "note": "Orchestrator or roster entry verified.",
            "checked_at": utc_now().isoformat(),
        }
    snap = agent.status_snapshot()
    return {
        "agent_id": canonical,
        "ok": True,
        "uses_llm": entry.uses_llm,
        "status": snap,
        "checked_at": utc_now().isoformat(),
    }

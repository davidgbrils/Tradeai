"""Health, component status, event log, QA, audit log, and notification routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from nexus.api.deps import (
    NexusRuntime,
    event_row_to_dict,
    get_runtime,
    qa_report_row_to_dict,
    require_auth,
)
from nexus.config import get_settings
from nexus.core.notifications import NotificationSeverity
from nexus.db.repositories import list_audit_logs, list_events
from nexus.db.session import get_db
from nexus.schemas.common import utc_now
from nexus.security.secrets import redact_dict

router = APIRouter(tags=["health", "qa"])


@router.get("/health")
def get_health(runtime: NexusRuntime = Depends(get_runtime)) -> dict[str, Any]:
    return runtime.build_health_payload()


@router.get("/health/components")
def get_health_components(runtime: NexusRuntime = Depends(get_runtime)) -> dict[str, Any]:
    base = runtime.build_health_payload()
    llm_health = runtime.llm_gateway.get_health()
    calendar_freshness = runtime.economic_calendar.get_freshness_status()
    ctrl = runtime.execution_engine.control_state.snapshot()
    return redact_dict(
        {
            "overall_status": base["status"],
            "timestamp_utc": utc_now().isoformat(),
            "components": {
                "database": {"status": "OK" if base["db_ok"] else "ERROR", **(base["details"].get("db") or {})},
                "duckdb_parquet": {
                    "status": "OK" if base["duckdb_ok"] else "DEGRADED",
                    "datasets_count": len(runtime.market_data_engine.list_available_datasets()),
                },
                "broker_simulated": (
                    lambda s: {
                        "connected": s.connected,
                        "message": s.message,
                        "latency_ms": s.latency_ms,
                        "server": s.server,
                        "terminal_connected": s.terminal_connected,
                        "trade_allowed": s.trade_allowed,
                        "checked_at": s.checked_at.isoformat() if s.checked_at else None,
                    }
                )(runtime.sim_broker.check_connection()),
                "broker_mt5": {
                    "connected": base["mt5_connected"],
                    "status": base["mt5_status"],
                },
                "llm_gateway": llm_health,
                "economic_calendar": calendar_freshness,
                "execution_engine": ctrl,
                "risk_engine": {
                    "kill_switch_active": runtime.risk_engine.is_kill_switch_active,
                    "cent_locked": runtime.mode_guard.is_cent_locked,
                    "standard_locked": runtime.mode_guard.is_standard_locked,
                },
                "event_bus": runtime.event_bus.stats(),
                "scheduler": {
                    "running": runtime.scheduler.is_running,
                    "jobs": runtime.scheduler.list_jobs(),
                },
                "websocket": {
                    "active_connections": runtime.ws_manager.active_count if runtime.ws_manager else 0,
                },
                "agents": {
                    "total_registered": len(runtime.atlas.get_agent_statuses()),
                },
            },
        }
    )


@router.get("/health/events")
def get_health_events(
    limit: int = Query(default=50, ge=1, le=500),
    since_sequence: int = Query(default=0, ge=0),
    event_type: str | None = Query(default=None),
    agent_id: str | None = Query(default=None),
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> list[dict[str, Any]]:
    rows = list_events(
        db,
        since_sequence=since_sequence,
        event_type=event_type,
        agent_id=agent_id,
        limit=limit,
    )
    if rows:
        items = [event_row_to_dict(row) for row in rows]
        return items[-limit:] if since_sequence == 0 else items
    recent = runtime.event_bus.get_recent(limit=limit)
    return [ev.model_dump(mode="json") for ev in recent]


@router.get("/qa/reports")
def get_qa_reports(
    limit: int = Query(default=20, ge=1, le=200),
    suite_name: str | None = Query(default=None),
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> list[dict[str, Any]]:
    rows = runtime.qa_engine.get_reports(db, suite_name=suite_name, limit=limit)
    return [qa_report_row_to_dict(row) for row in rows]


@router.post("/qa/run")
def run_qa_checks(
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    raw = runtime.qa_engine.run_runtime_health_checks(persist=True)
    runtime.audit.log(
        actor=actor,
        action="qa.run",
        resource_type="qa_report",
        resource_id=str(raw.get("report_id") or ""),
        details={"status": raw.get("status"), "passed": raw.get("checks_passed"), "failed": raw.get("checks_failed")},
    )
    reports = runtime.qa_engine.get_reports(db, limit=1)
    if reports:
        return qa_report_row_to_dict(reports[0])
    return raw


def _fetch_audit_logs(db: Session, limit: int, actor: str | None, action: str | None) -> list[dict[str, Any]]:
    rows = list_audit_logs(db, actor=actor, action=action, limit=limit)
    return [
        {
            "audit_id": row.audit_id,
            "actor": row.actor,
            "action": row.action,
            "resource_type": row.resource_type,
            "resource_id": row.resource_id,
            "severity": row.severity,
            "outcome": row.outcome,
            "details": redact_dict(dict(row.details_json or {})),
            "ip_address": row.ip_address,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows
    ]


@router.get("/qa/audit-logs")
def get_qa_audit_logs(
    limit: int = Query(default=100, ge=1, le=1000),
    actor: str | None = Query(default=None),
    action: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    return _fetch_audit_logs(db, limit, actor, action)


@router.get("/audit/logs")
def get_audit_logs(
    limit: int = Query(default=100, ge=1, le=1000),
    actor: str | None = Query(default=None),
    action: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    return _fetch_audit_logs(db, limit, actor, action)


def _fetch_notifications(
    runtime: NexusRuntime,
    limit: int,
    unread_only: bool,
    severity: str | None,
) -> list[dict[str, Any]]:
    sev: NotificationSeverity | None = None
    if severity:
        try:
            sev = NotificationSeverity(severity.upper().strip())
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid notification severity: {severity}",
            )
    items = runtime.notifications.list_notifications(
        unread_only=unread_only,
        severity=sev,
        limit=limit,
    )
    return [item.model_dump(mode="json") for item in items]


@router.get("/qa/notifications")
def get_qa_notifications(
    limit: int = Query(default=50, ge=1, le=500),
    unread_only: bool = Query(default=False),
    severity: str | None = Query(default=None),
    runtime: NexusRuntime = Depends(get_runtime),
) -> list[dict[str, Any]]:
    return _fetch_notifications(runtime, limit, unread_only, severity)


@router.get("/notifications")
def get_notifications(
    limit: int = Query(default=50, ge=1, le=500),
    unread_only: bool = Query(default=False),
    severity: str | None = Query(default=None),
    runtime: NexusRuntime = Depends(get_runtime),
) -> list[dict[str, Any]]:
    return _fetch_notifications(runtime, limit, unread_only, severity)


@router.post("/notifications/{notification_id}/read")
def mark_notification_read(
    notification_id: str,
    _actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    updated = runtime.notifications.mark_read(notification_id)
    if not updated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Notification not found.")
    return {"ok": True, "notification_id": notification_id}


@router.post("/notifications/read-all")
def mark_all_notifications_read(
    _actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    count = runtime.notifications.mark_all_read()
    return {"ok": True, "marked_read": count}


@router.get("/auth/status")
def get_auth_status() -> dict[str, Any]:
    settings = get_settings()
    return {
        "auth_required_for_mutations": True,
        "scheme": "Bearer",
        "env_token_configured": settings.NEXUS_API_TOKEN is not None,
        "local_token_file_exists": settings.api_token_path.exists(),
        "local_token_file_path": str(settings.api_token_path),
    }

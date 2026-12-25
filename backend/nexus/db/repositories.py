"""Reusable SQLAlchemy repository helpers for core NEXUS persistence operations."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from nexus.db.models import (
    AccountModel,
    AgentConfigurationModel,
    AgentModel,
    AuditLogModel,
    LLMRequestModel,
    LLMUsageModel,
    OfficeLayoutModel,
    QAReportModel,
    SystemEventModel,
)
from nexus.schemas.common import utc_now
from nexus.schemas.events import EventEnvelope, TokenUsage
from nexus.schemas.llm import LLMRequestLog
from nexus.schemas.office import OfficeLayout


# --- System Events ---


def get_max_event_sequence(db: Session) -> int:
    value = db.execute(select(func.max(SystemEventModel.sequence_number))).scalar()
    return int(value or 0)


def save_event(db: Session, envelope: EventEnvelope) -> SystemEventModel:
    existing = db.get(SystemEventModel, envelope.event_id)
    if existing is not None:
        return existing

    token_usage_dict: dict[str, Any] | None = None
    if isinstance(envelope.token_usage, TokenUsage):
        token_usage_dict = envelope.token_usage.model_dump()
    elif isinstance(envelope.token_usage, dict):
        token_usage_dict = dict(envelope.token_usage)

    record = SystemEventModel(
        event_id=envelope.event_id,
        sequence_number=envelope.sequence_number,
        correlation_id=envelope.correlation_id,
        workflow_run_id=envelope.workflow_run_id,
        task_id=envelope.task_id,
        agent_id=envelope.agent_id,
        parent_task_id=envelope.parent_task_id,
        event_type=envelope.event_type.value
        if hasattr(envelope.event_type, "value")
        else str(envelope.event_type),
        timestamp_utc=envelope.timestamp_utc,
        account_mode=envelope.account_mode.value
        if hasattr(envelope.account_mode, "value")
        else str(envelope.account_mode),
        symbol=envelope.symbol,
        status=envelope.status,
        input_ref=envelope.input_ref,
        output_ref=envelope.output_ref,
        error_code=envelope.error_code,
        latency_ms=envelope.latency_ms,
        model_id=envelope.model_id,
        token_usage_json=token_usage_dict,
        schema_version=envelope.schema_version,
        payload_json=envelope.payload,
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record


def list_events(
    db: Session,
    *,
    since_sequence: int = 0,
    event_type: str | None = None,
    agent_id: str | None = None,
    correlation_id: str | None = None,
    limit: int = 200,
) -> list[SystemEventModel]:
    stmt = select(SystemEventModel).where(SystemEventModel.sequence_number > since_sequence)
    if event_type:
        stmt = stmt.where(SystemEventModel.event_type == event_type)
    if agent_id:
        stmt = stmt.where(SystemEventModel.agent_id == agent_id)
    if correlation_id:
        stmt = stmt.where(SystemEventModel.correlation_id == correlation_id)
    stmt = stmt.order_by(SystemEventModel.sequence_number.asc()).limit(min(max(limit, 1), 5000))
    return list(db.execute(stmt).scalars().all())


# --- Audit Logs ---


def create_audit_log(
    db: Session,
    *,
    actor: str,
    action: str,
    resource_type: str,
    resource_id: str | None = None,
    severity: str = "INFO",
    outcome: str = "OK",
    details: dict[str, Any] | None = None,
    ip_address: str | None = None,
) -> AuditLogModel:
    record = AuditLogModel(
        audit_id=str(uuid4()),
        actor=actor,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        severity=severity.upper(),
        outcome=outcome,
        details_json=details or {},
        ip_address=ip_address,
        created_at=utc_now(),
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record


def list_audit_logs(
    db: Session,
    *,
    actor: str | None = None,
    action: str | None = None,
    limit: int = 100,
) -> list[AuditLogModel]:
    stmt = select(AuditLogModel)
    if actor:
        stmt = stmt.where(AuditLogModel.actor == actor)
    if action:
        stmt = stmt.where(AuditLogModel.action == action)
    stmt = stmt.order_by(desc(AuditLogModel.created_at)).limit(min(max(limit, 1), 1000))
    return list(db.execute(stmt).scalars().all())


# --- Accounts ---


def upsert_account(db: Session, payload: dict[str, Any]) -> AccountModel:
    account_id = str(payload["account_id"])
    existing = db.get(AccountModel, account_id)
    if existing is None:
        record = AccountModel(**payload)
        db.add(record)
    else:
        for key, value in payload.items():
            if key != "account_id" and hasattr(existing, key):
                setattr(existing, key, value)
        existing.updated_at = utc_now()
        record = existing
    db.commit()
    db.refresh(record)
    return record


def list_accounts(db: Session, *, mode: str | None = None) -> list[AccountModel]:
    stmt = select(AccountModel)
    if mode:
        stmt = stmt.where(AccountModel.mode == mode.upper())
    stmt = stmt.order_by(AccountModel.account_id.asc())
    return list(db.execute(stmt).scalars().all())


# --- Agents & Versioned Configurations ---


def get_active_agent_config(db: Session, agent_id: str) -> AgentConfigurationModel | None:
    stmt = (
        select(AgentConfigurationModel)
        .where(
            AgentConfigurationModel.agent_id == agent_id,
            AgentConfigurationModel.is_active.is_(True),
        )
        .order_by(desc(AgentConfigurationModel.version))
        .limit(1)
    )
    return db.execute(stmt).scalar_one_or_none()


def save_agent_config_version(
    db: Session,
    agent_id: str,
    *,
    enabled: bool = True,
    llm_role: str | None = None,
    model_id: str | None = None,
    temperature: float = 0.1,
    max_tokens: int = 1024,
    timeout_seconds: float = 60.0,
    system_prompt: str = "",
    parameters: dict[str, Any] | None = None,
    reason: str = "update",
) -> AgentConfigurationModel:
    agent = db.get(AgentModel, agent_id)
    if agent is None:
        raise ValueError(f"Unknown agent_id: {agent_id}")

    max_ver = db.execute(
        select(func.max(AgentConfigurationModel.version)).where(
            AgentConfigurationModel.agent_id == agent_id
        )
    ).scalar()
    next_version = int(max_ver or 0) + 1

    current_rows = db.execute(
        select(AgentConfigurationModel).where(
            AgentConfigurationModel.agent_id == agent_id,
            AgentConfigurationModel.is_active.is_(True),
        )
    ).scalars().all()
    for row in current_rows:
        row.is_active = False

    record = AgentConfigurationModel(
        agent_id=agent_id,
        version=next_version,
        is_active=True,
        enabled=enabled,
        llm_role=llm_role,
        model_id=model_id,
        temperature=temperature,
        max_tokens=max_tokens,
        timeout_seconds=timeout_seconds,
        system_prompt=system_prompt,
        parameters_json=parameters or {},
        reason=reason,
    )
    agent.enabled = enabled
    agent.llm_role = llm_role
    agent.model_id = model_id
    agent.updated_at = utc_now()

    db.add(record)
    db.commit()
    db.refresh(record)
    return record


# --- LLM Requests & Daily Usage Rollups ---


def save_llm_request(db: Session, log: LLMRequestLog) -> LLMRequestModel:
    record = LLMRequestModel(
        request_id=log.request_id,
        correlation_id=log.correlation_id,
        agent_id=log.agent_id,
        task_id=log.task_id,
        llm_role=log.llm_role,
        model_id=log.model_id,
        base_url=log.base_url,
        status=log.status,
        prompt_tokens=log.prompt_tokens,
        completion_tokens=log.completion_tokens,
        total_tokens=log.total_tokens,
        estimated_cost_usd=log.estimated_cost_usd,
        latency_ms=log.latency_ms,
        error_code=log.error_code,
        error_message=log.error_message,
        retry_count=log.retry_count,
        created_at=log.created_at,
    )
    db.add(record)

    usage_date = log.created_at.strftime("%Y-%m-%d")
    agent_key = log.agent_id or "GLOBAL"
    usage = db.execute(
        select(LLMUsageModel).where(
            LLMUsageModel.usage_date == usage_date,
            LLMUsageModel.model_id == log.model_id,
            LLMUsageModel.agent_id == agent_key,
        )
    ).scalar_one_or_none()

    is_error = log.status not in ("OK", "FALLBACK_USED")
    if usage is None:
        usage = LLMUsageModel(
            usage_date=usage_date,
            model_id=log.model_id,
            agent_id=agent_key,
            request_count=1,
            error_count=1 if is_error else 0,
            prompt_tokens=log.prompt_tokens,
            completion_tokens=log.completion_tokens,
            total_tokens=log.total_tokens,
            estimated_cost_usd=log.estimated_cost_usd or 0.0,
        )
        db.add(usage)
    else:
        usage.request_count += 1
        if is_error:
            usage.error_count += 1
        usage.prompt_tokens += log.prompt_tokens
        usage.completion_tokens += log.completion_tokens
        usage.total_tokens += log.total_tokens
        usage.estimated_cost_usd += log.estimated_cost_usd or 0.0
        usage.updated_at = utc_now()

    db.commit()
    db.refresh(record)
    return record


def list_llm_requests(
    db: Session,
    *,
    since: datetime | None = None,
    limit: int = 100,
) -> list[LLMRequestModel]:
    stmt = select(LLMRequestModel)
    if since is not None:
        stmt = stmt.where(LLMRequestModel.created_at >= since)
    stmt = stmt.order_by(desc(LLMRequestModel.created_at)).limit(min(max(limit, 1), 1000))
    return list(db.execute(stmt).scalars().all())


# --- Office Layouts ---


def upsert_office_layout(db: Session, layout: OfficeLayout) -> OfficeLayoutModel:
    existing = db.get(OfficeLayoutModel, layout.layout_id)
    rooms_data = [room.model_dump(mode="json") for room in layout.rooms]
    furniture_data = [item.model_dump(mode="json") for item in layout.furniture]
    if existing is None:
        record = OfficeLayoutModel(
            layout_id=layout.layout_id,
            name=layout.name,
            version=layout.version,
            canvas_width=layout.canvas_width,
            canvas_height=layout.canvas_height,
            tile_size=layout.tile_size,
            theme=layout.theme,
            rooms_json=rooms_data,
            furniture_json=furniture_data,
            waypoints_json=layout.waypoints,
            is_active=layout.is_active,
            updated_at=utc_now(),
        )
        db.add(record)
    else:
        existing.name = layout.name
        existing.version = layout.version
        existing.canvas_width = layout.canvas_width
        existing.canvas_height = layout.canvas_height
        existing.tile_size = layout.tile_size
        existing.theme = layout.theme
        existing.rooms_json = rooms_data
        existing.furniture_json = furniture_data
        existing.waypoints_json = layout.waypoints
        existing.is_active = layout.is_active
        existing.updated_at = utc_now()
        record = existing
    db.commit()
    db.refresh(record)
    return record


def get_active_office_layout(db: Session, layout_id: str | None = None) -> OfficeLayoutModel | None:
    if layout_id:
        return db.get(OfficeLayoutModel, layout_id)
    stmt = (
        select(OfficeLayoutModel)
        .where(OfficeLayoutModel.is_active.is_(True))
        .order_by(desc(OfficeLayoutModel.updated_at))
        .limit(1)
    )
    return db.execute(stmt).scalar_one_or_none()


# --- QA Reports ---


def save_qa_report(
    db: Session,
    *,
    suite_name: str,
    status: str,
    checks_total: int,
    checks_passed: int,
    checks_failed: int,
    findings: list[dict[str, Any]],
    summary: str,
) -> QAReportModel:
    record = QAReportModel(
        report_id=str(uuid4()),
        suite_name=suite_name,
        status=status.upper(),
        checks_total=checks_total,
        checks_passed=checks_passed,
        checks_failed=checks_failed,
        findings_json=findings,
        summary=summary,
        created_at=utc_now(),
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record


def list_qa_reports(
    db: Session,
    *,
    suite_name: str | None = None,
    limit: int = 50,
) -> list[QAReportModel]:
    stmt = select(QAReportModel)
    if suite_name:
        stmt = stmt.where(QAReportModel.suite_name == suite_name)
    stmt = stmt.order_by(desc(QAReportModel.created_at)).limit(min(max(limit, 1), 500))
    return list(db.execute(stmt).scalars().all())

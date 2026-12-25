"""Event bus taxonomy and envelope contracts."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import uuid4

from pydantic import ConfigDict, Field

from nexus.schemas.common import AccountMode, NexusSchema, utc_now


class EventType(StrEnum):
    """All 31 canonical domain and telemetry events in NEXUS."""

    AGENT_REGISTERED = "agent.registered"
    AGENT_TASK_QUEUED = "agent.task.queued"
    AGENT_TASK_ASSIGNED = "agent.task.assigned"
    AGENT_TASK_STARTED = "agent.task.started"
    AGENT_TASK_PROGRESS = "agent.task.progress"
    AGENT_TASK_COMPLETED = "agent.task.completed"
    AGENT_TASK_FAILED = "agent.task.failed"
    AGENT_MESSAGE_SENT = "agent.message.sent"
    AGENT_STATE_CHANGED = "agent.state.changed"
    AGENT_HEARTBEAT = "agent.heartbeat"
    WORKFLOW_STARTED = "workflow.started"
    WORKFLOW_COMPLETED = "workflow.completed"
    MARKET_SNAPSHOT_CREATED = "market.snapshot.created"
    SIGNAL_CREATED = "signal.created"
    SIGNAL_REJECTED = "signal.rejected"
    RISK_APPROVED = "risk.approved"
    RISK_REJECTED = "risk.rejected"
    ORDER_SUBMITTED = "order.submitted"
    ORDER_FILLED = "order.filled"
    ORDER_REJECTED = "order.rejected"
    POSITION_OPENED = "position.opened"
    POSITION_UPDATED = "position.updated"
    POSITION_CLOSED = "position.closed"
    PROTECTION_VERIFIED = "protection.verified"
    PROTECTION_FAILED = "protection.failed"
    SYSTEM_DEGRADED = "system.degraded"
    SYSTEM_RECOVERED = "system.recovered"
    BACKTEST_STARTED = "backtest.started"
    BACKTEST_COMPLETED = "backtest.completed"
    MODEL_TRAINING_STARTED = "model.training.started"
    MODEL_TRAINING_COMPLETED = "model.training.completed"


class TokenUsage(NexusSchema):
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    estimated_cost_usd: float | None = Field(default=None, ge=0.0)


class EventEnvelope(NexusSchema):
    """Canonical event envelope emitted across EventBus, WebSocket, and SQLite."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True, extra="ignore")

    event_id: str = Field(default_factory=lambda: str(uuid4()))
    correlation_id: str | None = None
    workflow_run_id: str | None = None
    task_id: str | None = None
    agent_id: str | None = None
    parent_task_id: str | None = None
    event_type: EventType
    timestamp_utc: datetime = Field(default_factory=utc_now)
    sequence_number: int = Field(default=0, ge=0)
    account_mode: AccountMode = AccountMode.BACKTEST
    symbol: str | None = None
    status: str = "OK"
    input_ref: str | None = None
    output_ref: str | None = None
    error_code: str | None = None
    latency_ms: float | None = Field(default=None, ge=0.0)
    model_id: str | None = None
    token_usage: TokenUsage | dict[str, Any] | None = None
    schema_version: str = "1.0"
    payload: dict[str, Any] = Field(default_factory=dict)

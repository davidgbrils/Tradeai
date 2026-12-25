"""Agent definitions, configuration updates, tasks, runs, messages, and command chat schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from nexus.schemas.common import AgentState, Division, NexusSchema, utc_now


class AgentDefinition(NexusSchema):
    agent_id: str
    display_name: str
    codename: str
    role: str
    division: Division
    description: str
    runtime_kind: Literal["ORCHESTRATOR", "DETERMINISTIC", "LLM_ASSISTED", "HYBRID", "OBSERVER"]
    state: AgentState = AgentState.IDLE
    enabled: bool = True
    is_critical: bool = False
    can_be_disabled: bool = True
    llm_role: str | None = None
    model_id: str | None = None
    tools_allowed: list[str] = Field(default_factory=list)
    inputs: list[str] = Field(default_factory=list)
    outputs: list[str] = Field(default_factory=list)
    version: str = "1.0.0"
    room_id: str | None = None
    seat_id: str | None = None
    avatar_key: str | None = None
    last_heartbeat_at: datetime | None = None


class AgentConfigUpdate(NexusSchema):
    enabled: bool | None = None
    llm_role: str | None = None
    model_id: str | None = None
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, ge=1, le=32768)
    timeout_seconds: float | None = Field(default=None, gt=0.0, le=300.0)
    system_prompt: str | None = None
    parameters: dict[str, Any] | None = None
    reason: str = "manual_update"


class AgentTaskRecord(NexusSchema):
    task_id: str
    correlation_id: str | None = None
    workflow_run_id: str | None = None
    parent_task_id: str | None = None
    agent_id: str
    task_type: str
    status: Literal["QUEUED", "ASSIGNED", "RUNNING", "COMPLETED", "FAILED", "CANCELLED", "BLOCKED"]
    priority: int = Field(default=50, ge=0, le=100)
    input_payload: dict[str, Any] = Field(default_factory=dict)
    output_payload: dict[str, Any] | None = None
    error_message: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    started_at: datetime | None = None
    completed_at: datetime | None = None


class AgentRunRecord(NexusSchema):
    run_id: str
    agent_id: str
    task_id: str | None = None
    workflow_run_id: str | None = None
    status: Literal["STARTED", "COMPLETED", "FAILED", "DEGRADED", "SKIPPED"]
    state_before: AgentState = AgentState.IDLE
    state_after: AgentState = AgentState.COMPLETED
    latency_ms: float | None = Field(default=None, ge=0.0)
    model_id: str | None = None
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    error_code: str | None = None
    error_message: str | None = None
    summary: str = ""
    started_at: datetime = Field(default_factory=utc_now)
    completed_at: datetime | None = None


class AgentMessage(NexusSchema):
    message_id: str
    correlation_id: str | None = None
    workflow_run_id: str | None = None
    sender_agent_id: str
    recipient_agent_id: str | None = None
    channel: str = "coordination"
    message_type: Literal["COMMAND", "REQUEST", "RESPONSE", "SIGNAL", "VETO", "ALERT", "SUMMARY"]
    content: str
    structured_payload: dict[str, Any] = Field(default_factory=dict)
    timestamp_utc: datetime = Field(default_factory=utc_now)


class ChatQuery(NexusSchema):
    query: str = Field(min_length=1, max_length=4000)
    session_id: str | None = None
    target_agent_id: str | None = None
    include_system_context: bool = True
    symbol: str | None = None


class ChatResponse(NexusSchema):
    response_id: str
    session_id: str
    agent_id: str = "ATLAS"
    answer: str
    cited_events: list[str] = Field(default_factory=list)
    cited_entities: dict[str, Any] = Field(default_factory=dict)
    used_llm: bool = False
    model_id: str | None = None
    latency_ms: float | None = Field(default=None, ge=0.0)
    timestamp_utc: datetime = Field(default_factory=utc_now)

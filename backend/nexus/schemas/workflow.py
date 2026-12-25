"""Workflow graph definition, validation, and run record schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from nexus.schemas.common import AccountMode, NexusSchema, utc_now


class WorkflowNode(NexusSchema):
    node_id: str
    node_type: Literal["TRIGGER", "AGENT", "CONDITION", "RISK_GATE", "EXECUTION", "SINK"]
    label: str
    agent_id: str | None = None
    position_x: float = 0.0
    position_y: float = 0.0
    config: dict[str, Any] = Field(default_factory=dict)
    is_locked: bool = False


class WorkflowEdge(NexusSchema):
    edge_id: str
    source: str
    target: str
    label: str | None = None
    condition: str | None = None
    animated: bool = False


class WorkflowDefinition(NexusSchema):
    workflow_id: str
    name: str
    description: str = ""
    version: int = Field(default=1, ge=1)
    is_active: bool = True
    nodes: list[WorkflowNode] = Field(default_factory=list)
    edges: list[WorkflowEdge] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class WorkflowValidationResult(NexusSchema):
    valid: bool
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    has_risk_gate: bool = False
    has_cycle: bool = False
    unreachable_nodes: list[str] = Field(default_factory=list)
    execution_order: list[str] = Field(default_factory=list)


class WorkflowRunRecord(NexusSchema):
    workflow_run_id: str
    workflow_id: str
    version: int = Field(default=1, ge=1)
    correlation_id: str | None = None
    account_mode: AccountMode = AccountMode.BACKTEST
    symbol: str | None = None
    status: Literal["QUEUED", "RUNNING", "COMPLETED", "FAILED", "CANCELLED", "VETOED"]
    current_node_id: str | None = None
    summary: dict[str, Any] = Field(default_factory=dict)
    error_message: str | None = None
    started_at: datetime = Field(default_factory=utc_now)
    completed_at: datetime | None = None

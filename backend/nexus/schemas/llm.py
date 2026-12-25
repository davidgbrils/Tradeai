"""NineRouter / OpenAI-compatible LLM provider, telemetry, and prompt test schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from nexus.schemas.common import NexusSchema, utc_now


class LLMProviderConfig(NexusSchema):
    provider: str = "openai_compatible"
    base_url: str = "http://127.0.0.1:20128/v1"
    api_key_configured: bool = False
    api_key_masked: str = ""
    enabled: bool = True
    default_model: str = ""
    orchestrator_model: str = ""
    reasoning_model: str = ""
    fast_model: str = ""
    sentiment_model: str = ""
    evaluation_model: str = ""
    fallback_model: str = ""
    timeout_seconds: float = Field(default=60.0, gt=0.0)
    max_retries: int = Field(default=2, ge=0)
    max_concurrency: int = Field(default=3, ge=1)
    daily_budget_usd: float | None = Field(default=None, ge=0.0)
    status: Literal["UNKNOWN", "ONLINE", "OFFLINE", "DEGRADED", "DISABLED"] = "UNKNOWN"
    last_checked_at: datetime | None = None


class LLMModelInfo(NexusSchema):
    model_id: str
    display_name: str | None = None
    provider: str | None = None
    context_window: int | None = Field(default=None, ge=1)
    supports_json: bool = True
    supports_tools: bool = False
    recommended_roles: list[str] = Field(default_factory=list)
    available: bool = True
    raw_metadata: dict[str, Any] = Field(default_factory=dict)


class LLMRequestLog(NexusSchema):
    request_id: str
    correlation_id: str | None = None
    agent_id: str | None = None
    task_id: str | None = None
    llm_role: str = "default"
    model_id: str
    base_url: str
    status: Literal["OK", "ERROR", "TIMEOUT", "RATE_LIMITED", "FALLBACK_USED", "BUDGET_BLOCKED"]
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    estimated_cost_usd: float | None = Field(default=None, ge=0.0)
    latency_ms: float = Field(default=0.0, ge=0.0)
    error_code: str | None = None
    error_message: str | None = None
    retry_count: int = Field(default=0, ge=0)
    created_at: datetime = Field(default_factory=utc_now)


class LLMUsageSummary(NexusSchema):
    period_label: str = "24h"
    total_requests: int = Field(default=0, ge=0)
    successful_requests: int = Field(default=0, ge=0)
    failed_requests: int = Field(default=0, ge=0)
    total_prompt_tokens: int = Field(default=0, ge=0)
    total_completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    estimated_cost_usd: float | None = Field(default=None, ge=0.0)
    avg_latency_ms: float = Field(default=0.0, ge=0.0)
    by_model: dict[str, dict[str, Any]] = Field(default_factory=dict)
    by_agent: dict[str, dict[str, Any]] = Field(default_factory=dict)


class LLMPromptTestRequest(NexusSchema):
    prompt: str = Field(min_length=1, max_length=8000)
    system_prompt: str = "You are a concise quantitative trading assistant. Respond clearly."
    model_id: str | None = None
    llm_role: str = "fast"
    temperature: float = Field(default=0.1, ge=0.0, le=2.0)
    max_tokens: int = Field(default=256, ge=1, le=4096)


class LLMPromptTestResponse(NexusSchema):
    ok: bool
    model_id: str
    output_text: str = ""
    latency_ms: float = Field(default=0.0, ge=0.0)
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    error_message: str | None = None
    used_fallback: bool = False

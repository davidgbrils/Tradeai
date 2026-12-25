"""NineRouter OpenAI-compatible async LLM gateway with full resilience and telemetry."""

from __future__ import annotations

import asyncio
import contextvars
import hashlib
import json
import os
import re
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from enum import StrEnum
from typing import Any, Literal, TypeVar
from urllib.parse import urlparse
from uuid import uuid4

import httpx
from pydantic import BaseModel, Field, SecretStr, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from nexus.config import NexusSettings, get_settings
from nexus.core.event_bus import EventBus
from nexus.db.models import LLMUsageModel
from nexus.db.repositories import save_llm_request
from nexus.llm.prompts import strip_thinking_tags
from nexus.schemas.common import NexusSchema, utc_now
from nexus.schemas.events import EventEnvelope, EventType
from nexus.schemas.llm import (
    LLMModelInfo,
    LLMPromptTestRequest,
    LLMPromptTestResponse,
    LLMProviderConfig,
    LLMRequestLog,
    LLMUsageSummary,
)
from nexus.security.secrets import SecretStore, mask_secret, redact_dict

T = TypeVar("T", bound=BaseModel)

_JSON_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.IGNORECASE | re.DOTALL)
_IN_RETRY_CONTEXT: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "nexus_llm_in_retry_context", default=False
)

_AGENT_ROLE_MAP: dict[str, str] = {
    "M00": "orchestrator",
    "ATLAS": "orchestrator",
    "A04": "reasoning",
    "MACRO": "reasoning",
    "A05": "sentiment",
    "PULSE": "sentiment",
    "E02": "evaluation",
    "METRIC": "evaluation",
    "E03": "evaluation",
    "SCRIBE": "evaluation",
}


class CircuitBreakerState(StrEnum):
    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF_OPEN"


class LLMError(Exception):
    """Typed base exception for gateway failures."""

    def __init__(
        self,
        message: str,
        *,
        error_code: str = "LLM_ERROR",
        model_id: str = "",
        status_code: int | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.model_id = model_id
        self.status_code = status_code
        self.retryable = retryable


class LLMUnavailableError(LLMError):
    """Raised when LLM service, key, model, or structured output is unavailable."""


class LLMBudgetExceededError(LLMUnavailableError):
    """Raised when the configured daily USD budget blocks a non-critical LLM call."""


class LLMCircuitOpenError(LLMUnavailableError):
    """Raised when the gateway circuit breaker is OPEN and rejecting calls."""


class ModelCapabilities(NexusSchema):
    """Probed runtime capabilities for an OpenAI-compatible model endpoint."""

    model_id: str
    supports_json_mode: bool = False
    supports_json_schema: bool = False
    supports_tools: bool = False
    supports_streaming: bool = False
    probe_status: Literal["VERIFIED", "PARTIAL", "UNAVAILABLE", "ERROR"] = "UNAVAILABLE"
    error_message: str | None = None
    checked_at: datetime = Field(default_factory=utc_now)


class LLMResponse(NexusSchema):
    """Structured gateway response honoring explicit degraded-mode reporting."""

    request_id: str = Field(default_factory=lambda: str(uuid4()))
    status: Literal[
        "OK",
        "DEGRADED",
        "ERROR",
        "TIMEOUT",
        "RATE_LIMITED",
        "FALLBACK_USED",
        "BUDGET_BLOCKED",
        "CIRCUIT_OPEN",
        "CACHED",
    ] = "DEGRADED"
    degraded: bool = False
    content: str | None = None
    parsed: Any | None = None
    model_id: str = ""
    base_url: str = ""
    llm_role: str = "default"
    agent_id: str | None = None
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    estimated_cost_usd: float | None = Field(default=None, ge=0.0)
    latency_ms: float = Field(default=0.0, ge=0.0)
    retry_count: int = Field(default=0, ge=0)
    used_fallback: bool = False
    cache_hit: bool = False
    deduplicated: bool = False
    error_code: str | None = None
    error_message: str | None = None
    created_at: datetime = Field(default_factory=utc_now)


def _normalize_base_url(raw_url: str) -> str:
    cleaned = raw_url.strip().rstrip("/")
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"LLM base_url must be a valid http(s) URL, got: {raw_url!r}")
    return cleaned


def _extract_json_text(text: str) -> str:
    cleaned = strip_thinking_tags(text)
    fenced = _JSON_FENCE_RE.match(cleaned)
    if fenced:
        cleaned = fenced.group(1).strip()
    return cleaned


def _parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    stripped = value.strip()
    try:
        delay = float(stripped)
        return max(0.0, delay)
    except ValueError:
        pass
    try:
        target = parsedate_to_datetime(stripped)
        if target.tzinfo is None:
            target = target.replace(tzinfo=timezone.utc)
        delta = (target - utc_now()).total_seconds()
        return max(0.0, delta)
    except Exception:
        return None


def _parse_optional_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
        if parsed >= 0.0:
            return parsed
    except (TypeError, ValueError):
        return None
    return None


def _extract_message_content(payload: dict[str, Any]) -> str:
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        return ""
    message = choices[0].get("message") if isinstance(choices[0], dict) else None
    if not isinstance(message, dict):
        return ""
    content = message.get("content")
    if isinstance(content, str):
        return strip_thinking_tags(content)
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text", "")))
        return strip_thinking_tags("".join(parts))
    return ""


class NineRouterGateway:
    """Async OpenAI-compatible gateway targeting NineRouter by default.

    Guarantees:
    - Never exposes raw API keys in configs, logs, exceptions, or health responses.
    - Never stores private chain-of-thought.
    - Never fabricates analysis or confidence scores when unavailable.
    """

    def __init__(
        self,
        *,
        config: LLMProviderConfig | None = None,
        settings: NexusSettings | None = None,
        api_key: str | SecretStr | None = None,
        secret_store: SecretStore | None = None,
        require_api_key: bool = True,
        http_client: httpx.AsyncClient | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        db_session_factory: Callable[[], Session] | None = None,
        event_bus: EventBus | None = None,
        manual_models: list[LLMModelInfo | str] | None = None,
        agent_model_overrides: dict[str, str] | None = None,
        pricing_table: dict[str, tuple[float, float]] | None = None,
        circuit_failure_threshold: int = 3,
        circuit_cooldown_seconds: float = 30.0,
        cache_ttl_seconds: float = 60.0,
        cache_max_entries: int = 256,
        backoff_base_seconds: float = 0.25,
        backoff_max_seconds: float = 8.0,
        router_handles_fallback: bool = True,
        max_request_logs: int = 1000,
    ) -> None:
        self._settings = settings or get_settings()
        self._secret_store = secret_store
        self._require_api_key = require_api_key
        self._db_session_factory = db_session_factory
        self._event_bus = event_bus
        self._router_handles_fallback = router_handles_fallback

        self._api_key: SecretStr | None = self._resolve_initial_api_key(api_key)
        self._config = self._build_initial_config(config)

        self._owns_client = http_client is None
        if http_client is not None:
            self._client: httpx.AsyncClient | None = http_client
            self._transport: httpx.AsyncBaseTransport | None = None
        else:
            self._client = None
            self._transport = transport

        self._manual_models: dict[str, LLMModelInfo] = {}
        for item in manual_models or []:
            info = (
                item
                if isinstance(item, LLMModelInfo)
                else LLMModelInfo(
                    model_id=str(item).strip(),
                    display_name=str(item).strip(),
                    available=True,
                    raw_metadata={"source": "manual"},
                )
            )
            if info.model_id:
                self._manual_models[info.model_id] = info

        self._discovered_models: dict[str, LLMModelInfo] = {}
        self._capabilities_cache: dict[str, ModelCapabilities] = {}
        self._agent_model_overrides: dict[str, str] = {
            k.strip().upper(): v.strip()
            for k, v in (agent_model_overrides or {}).items()
            if k.strip() and v.strip()
        }
        self._pricing_table: dict[str, tuple[float, float]] = dict(pricing_table or {})

        # Circuit breaker state
        self._circuit_failure_threshold = max(1, int(circuit_failure_threshold))
        self._circuit_cooldown_seconds = max(0.01, float(circuit_cooldown_seconds))
        self._circuit_state: CircuitBreakerState = CircuitBreakerState.CLOSED
        self._consecutive_failures = 0
        self._circuit_opened_at: float | None = None
        self._half_open_probe_in_flight = False

        # Retry/backoff settings
        self._backoff_base_seconds = max(0.0, float(backoff_base_seconds))
        self._backoff_max_seconds = max(self._backoff_base_seconds, float(backoff_max_seconds))

        # Response cache & in-flight request deduplication
        self._cache_ttl_seconds = max(0.0, float(cache_ttl_seconds))
        self._cache_max_entries = max(1, int(cache_max_entries))
        self._cache: OrderedDict[str, tuple[float, LLMResponse]] = OrderedDict()
        self._inflight: dict[str, asyncio.Future[LLMResponse]] = {}
        self._cache_hits = 0
        self._cache_misses = 0
        self._dedup_hits = 0

        # Concurrency guard
        self._semaphore = asyncio.Semaphore(max(1, self._config.max_concurrency))
        self._active_requests = 0
        self._peak_concurrency = 0

        # Telemetry & daily spend accounting
        self._request_logs: deque[LLMRequestLog] = deque(maxlen=max(10, int(max_request_logs)))
        self._daily_spend_usd: dict[str, float] = {}
        self._db_seeded_dates: set[str] = set()
        self._last_error_code: str | None = None
        self._last_error_message: str | None = None

    def _resolve_initial_api_key(self, explicit_key: str | SecretStr | None) -> SecretStr | None:
        if explicit_key is not None:
            raw = (
                explicit_key.get_secret_value()
                if isinstance(explicit_key, SecretStr)
                else str(explicit_key)
            )
            cleaned = raw.strip()
            return SecretStr(cleaned) if cleaned else None

        if self._secret_store is not None:
            for secret_name in ("LLM_API_KEY", "ninerouter_api_key"):
                try:
                    stored = self._secret_store.get_secret(secret_name)
                except Exception:
                    stored = None
                if stored and stored.strip():
                    return SecretStr(stored.strip())

        if self._settings.LLM_API_KEY is not None:
            raw = self._settings.LLM_API_KEY.get_secret_value().strip()
            if raw:
                return SecretStr(raw)

        env_key = os.environ.get("LLM_API_KEY", "").strip()
        if env_key:
            return SecretStr(env_key)

        return None

    def _build_initial_config(self, config: LLMProviderConfig | None) -> LLMProviderConfig:
        if config is not None:
            base_url = _normalize_base_url(config.base_url)
            configured = self._api_key is not None
            masked = mask_secret(self._api_key) if configured else ""
            initial_status = config.status
            if not config.enabled:
                initial_status = "DISABLED"
            return config.model_copy(
                update={
                    "base_url": base_url,
                    "api_key_configured": configured,
                    "api_key_masked": masked,
                    "status": initial_status,
                }
            )

        base_url = _normalize_base_url(self._settings.LLM_BASE_URL)
        configured = self._api_key is not None
        masked = mask_secret(self._api_key) if configured else ""
        return LLMProviderConfig(
            provider=self._settings.LLM_PROVIDER,
            base_url=base_url,
            api_key_configured=configured,
            api_key_masked=masked,
            enabled=self._settings.LLM_ENABLED,
            default_model=self._settings.LLM_DEFAULT_MODEL,
            orchestrator_model=self._settings.LLM_ORCHESTRATOR_MODEL,
            reasoning_model=self._settings.LLM_REASONING_MODEL,
            fast_model=self._settings.LLM_FAST_MODEL,
            sentiment_model=self._settings.LLM_SENTIMENT_MODEL,
            evaluation_model=self._settings.LLM_EVALUATION_MODEL,
            fallback_model=self._settings.LLM_FALLBACK_MODEL,
            timeout_seconds=self._settings.LLM_TIMEOUT_SECONDS,
            max_retries=self._settings.LLM_MAX_RETRIES,
            max_concurrency=self._settings.LLM_MAX_CONCURRENCY,
            daily_budget_usd=self._settings.LLM_DAILY_BUDGET_USD,
            status="DISABLED" if not self._settings.LLM_ENABLED else "UNKNOWN",
        )

    @property
    def config(self) -> LLMProviderConfig:
        return self._config.model_copy()

    @property
    def circuit_state(self) -> CircuitBreakerState:
        return self._circuit_state

    @property
    def router_handles_fallback(self) -> bool:
        return self._router_handles_fallback

    def get_config(self) -> LLMProviderConfig:
        """Return safe provider config with masked API key only."""
        return self._config.model_copy()

    def set_api_key(self, api_key: str | SecretStr | None, *, persist: bool = False) -> None:
        """Update backend-only API key without exposing raw credential text."""
        if api_key is None:
            self._api_key = None
        else:
            raw = (
                api_key.get_secret_value()
                if isinstance(api_key, SecretStr)
                else str(api_key)
            ).strip()
            self._api_key = SecretStr(raw) if raw else None

        configured = self._api_key is not None
        self._config = self._config.model_copy(
            update={
                "api_key_configured": configured,
                "api_key_masked": mask_secret(self._api_key) if configured else "",
            }
        )
        if persist and self._secret_store is not None:
            if self._api_key is not None:
                self._secret_store.set_secret("LLM_API_KEY", self._api_key.get_secret_value())
            else:
                self._secret_store.delete_secret("LLM_API_KEY")

    def set_agent_model_override(self, agent_id: str, model_id: str | None) -> None:
        """Assign or clear a per-agent model override."""
        key = agent_id.strip().upper()
        if not key:
            return
        if model_id and model_id.strip():
            self._agent_model_overrides[key] = model_id.strip()
        else:
            self._agent_model_overrides.pop(key, None)

    def _get_raw_api_key(self) -> str:
        if self._api_key is None:
            return ""
        return self._api_key.get_secret_value().strip()

    def _sanitize_error_text(self, text: str, max_len: int = 400) -> str:
        cleaned = strip_thinking_tags(str(text or ""))
        raw_key = self._get_raw_api_key()
        if raw_key and len(raw_key) >= 4 and raw_key in cleaned:
            cleaned = cleaned.replace(raw_key, "[REDACTED]")
        cleaned = str(redact_dict(cleaned))
        if len(cleaned) > max_len:
            cleaned = cleaned[:max_len] + "...[truncated]"
        return cleaned

    def _build_headers(self, *, retry_attempt: int = 0) -> dict[str, str]:
        headers: dict[str, str] = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-Nexus-Client": "NEXUS-Gateway",
            "X-Nexus-Retry-Attempt": str(retry_attempt),
            "X-Nexus-Fallback-Mode": "router" if self._router_handles_fallback else "client",
        }
        if self._router_handles_fallback:
            headers["X-Nexus-Disable-Nested-Retry"] = "true"
        raw_key = self._get_raw_api_key()
        if raw_key:
            headers["Authorization"] = f"Bearer {raw_key}"
        return headers

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self._config.base_url,
                timeout=httpx.Timeout(self._config.timeout_seconds),
                transport=self._transport,
            )
        return self._client

    async def aclose(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None

    async def __aenter__(self) -> NineRouterGateway:
        return self

    async def __aexit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> None:
        await self.aclose()

    def _set_status(
        self,
        status: Literal["UNKNOWN", "ONLINE", "OFFLINE", "DEGRADED", "DISABLED"],
        *,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> None:
        safe_msg = self._sanitize_error_text(error_message) if error_message else None
        self._last_error_code = error_code
        self._last_error_message = safe_msg
        self._config = self._config.model_copy(
            update={"status": status, "last_checked_at": utc_now()}
        )

    async def _emit_system_event(
        self,
        event_type: EventType,
        *,
        status: str,
        error_code: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        if self._event_bus is None:
            return
        try:
            envelope = EventEnvelope(
                event_type=event_type,
                agent_id="LLM_GATEWAY",
                status=status,
                error_code=error_code,
                payload=redact_dict(payload or {}),
            )
            await self._event_bus.publish(envelope)
        except Exception:
            return

    # --- Circuit Breaker ---

    def _cooldown_remaining_seconds(self) -> float:
        if self._circuit_state != CircuitBreakerState.OPEN or self._circuit_opened_at is None:
            return 0.0
        elapsed = time.monotonic() - self._circuit_opened_at
        return max(0.0, self._circuit_cooldown_seconds - elapsed)

    def _allow_request_through_circuit(self) -> bool:
        if self._circuit_state == CircuitBreakerState.CLOSED:
            return True
        if self._circuit_state == CircuitBreakerState.OPEN:
            if self._cooldown_remaining_seconds() <= 0.0:
                self._circuit_state = CircuitBreakerState.HALF_OPEN
                self._half_open_probe_in_flight = True
                return True
            return False
        # HALF_OPEN: permit only one concurrent recovery probe.
        if self._half_open_probe_in_flight:
            return False
        self._half_open_probe_in_flight = True
        return True

    async def _record_circuit_success(self) -> None:
        prev_state = self._circuit_state
        self._consecutive_failures = 0
        self._circuit_opened_at = None
        self._half_open_probe_in_flight = False
        self._circuit_state = CircuitBreakerState.CLOSED
        if prev_state in (CircuitBreakerState.OPEN, CircuitBreakerState.HALF_OPEN):
            await self._emit_system_event(
                EventType.SYSTEM_RECOVERED,
                status="ONLINE",
                payload={"previous_circuit_state": prev_state.value, "base_url": self._config.base_url},
            )

    async def _record_circuit_failure(self, *, error_code: str, error_message: str) -> None:
        prev_state = self._circuit_state
        self._half_open_probe_in_flight = False
        self._consecutive_failures += 1
        should_open = (
            prev_state == CircuitBreakerState.HALF_OPEN
            or self._consecutive_failures >= self._circuit_failure_threshold
        )
        if should_open:
            self._circuit_state = CircuitBreakerState.OPEN
            self._circuit_opened_at = time.monotonic()
            if prev_state != CircuitBreakerState.OPEN:
                await self._emit_system_event(
                    EventType.SYSTEM_DEGRADED,
                    status="DEGRADED",
                    error_code=error_code,
                    payload={
                        "circuit_state": CircuitBreakerState.OPEN.value,
                        "consecutive_failures": self._consecutive_failures,
                        "cooldown_seconds": self._circuit_cooldown_seconds,
                        "error_message": self._sanitize_error_text(error_message),
                    },
                )

    def reset_circuit_breaker(self) -> None:
        """Manually reset the circuit breaker to CLOSED."""
        self._circuit_state = CircuitBreakerState.CLOSED
        self._consecutive_failures = 0
        self._circuit_opened_at = None
        self._half_open_probe_in_flight = False

    # --- Routing, Cost, Budget ---

    def resolve_model(self, agent_id: str | None = None, role_slot: str | None = None) -> str:
        """Resolve model ID from per-agent overrides, role slots, default, then fallback."""
        if agent_id:
            override = self._agent_model_overrides.get(agent_id.strip().upper())
            if override:
                return override

        normalized_role = (role_slot or "").strip().lower()
        if not normalized_role and agent_id:
            normalized_role = _AGENT_ROLE_MAP.get(agent_id.strip().upper(), "default")
        if not normalized_role:
            normalized_role = "default"

        role_map = {
            "orchestrator": self._config.orchestrator_model,
            "reasoning": self._config.reasoning_model,
            "fast": self._config.fast_model,
            "sentiment": self._config.sentiment_model,
            "evaluation": self._config.evaluation_model,
            "default": self._config.default_model,
            "fallback": self._config.fallback_model,
        }
        for candidate in (
            role_map.get(normalized_role, ""),
            self._config.default_model,
            self._config.fallback_model,
        ):
            if candidate and candidate.strip():
                return candidate.strip()
        return ""

    def _estimate_cost(
        self,
        model_id: str,
        prompt_tokens: int,
        completion_tokens: int,
        *,
        usage_payload: dict[str, Any] | None = None,
        headers: httpx.Headers | None = None,
    ) -> float | None:
        if usage_payload:
            for key in ("cost", "total_cost_usd", "estimated_cost_usd", "cost_usd"):
                direct = _parse_optional_float(usage_payload.get(key))
                if direct is not None:
                    return round(direct, 8)
        if headers:
            for hkey in ("x-cost-usd", "x-estimated-cost-usd"):
                direct = _parse_optional_float(headers.get(hkey))
                if direct is not None:
                    return round(direct, 8)

        rates: tuple[float, float] | None = None
        if model_id in self._pricing_table:
            rates = self._pricing_table[model_id]
        else:
            best_prefix = ""
            for prefix, candidate_rates in self._pricing_table.items():
                if model_id.startswith(prefix) and len(prefix) > len(best_prefix):
                    best_prefix = prefix
                    rates = candidate_rates
        if rates is None:
            return None
        input_rate, output_rate = rates
        cost = (prompt_tokens / 1_000_000.0) * input_rate + (
            completion_tokens / 1_000_000.0
        ) * output_rate
        return round(max(0.0, cost), 8)

    def _today_key(self) -> str:
        return utc_now().strftime("%Y-%m-%d")

    def _seed_daily_spend_from_db(self, date_key: str) -> None:
        if self._db_session_factory is None or date_key in self._db_seeded_dates:
            return
        self._db_seeded_dates.add(date_key)
        db: Session | None = None
        try:
            db = self._db_session_factory()
            total = db.execute(
                select(func.coalesce(func.sum(LLMUsageModel.estimated_cost_usd), 0.0)).where(
                    LLMUsageModel.usage_date == date_key
                )
            ).scalar()
            db_spend = float(total or 0.0)
            self._daily_spend_usd[date_key] = max(self._daily_spend_usd.get(date_key, 0.0), db_spend)
        except Exception:
            return
        finally:
            if db is not None:
                db.close()

    def get_daily_spend_usd(self) -> float:
        date_key = self._today_key()
        self._seed_daily_spend_from_db(date_key)
        return round(self._daily_spend_usd.get(date_key, 0.0), 8)

    def _add_daily_spend(self, cost_usd: float | None, *, timestamp: datetime | None = None) -> None:
        if cost_usd is None or cost_usd <= 0.0:
            return
        date_key = (timestamp or utc_now()).strftime("%Y-%m-%d")
        self._seed_daily_spend_from_db(date_key)
        self._daily_spend_usd[date_key] = self._daily_spend_usd.get(date_key, 0.0) + float(cost_usd)

    def _is_budget_exceeded(self) -> bool:
        budget = self._config.daily_budget_usd
        if budget is None:
            return False
        return self.get_daily_spend_usd() >= budget

    # --- Telemetry & Logging ---

    def _record_request_log(self, log: LLMRequestLog) -> None:
        sanitized = log.model_copy(
            update={
                "error_message": self._sanitize_error_text(log.error_message)
                if log.error_message
                else None
            }
        )
        self._request_logs.append(sanitized)
        self._add_daily_spend(sanitized.estimated_cost_usd, timestamp=sanitized.created_at)

        if self._db_session_factory is not None:
            db: Session | None = None
            try:
                db = self._db_session_factory()
                save_llm_request(db, sanitized)
            except Exception:
                pass
            finally:
                if db is not None:
                    db.close()

    # --- Cache Key & Eviction ---

    def _build_cache_key(
        self,
        *,
        model_id: str,
        messages: list[dict[str, str]],
        temperature: float,
        max_tokens: int,
        schema_version: str,
        response_schema_name: str,
    ) -> str:
        canonical = json.dumps(
            {
                "base_url": self._config.base_url,
                "model_id": model_id,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "schema_version": schema_version,
                "response_schema_name": response_schema_name,
            },
            sort_keys=True,
            ensure_ascii=False,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def _cache_get(self, key: str) -> LLMResponse | None:
        if self._cache_ttl_seconds <= 0.0:
            return None
        entry = self._cache.get(key)
        if entry is None:
            return None
        expires_at, response = entry
        if time.monotonic() >= expires_at:
            self._cache.pop(key, None)
            return None
        self._cache.move_to_end(key)
        return response.model_copy(update={"cache_hit": True, "deduplicated": False})

    def _cache_set(self, key: str, response: LLMResponse) -> None:
        if self._cache_ttl_seconds <= 0.0 or response.degraded:
            return
        if response.status not in ("OK", "FALLBACK_USED"):
            return
        expires_at = time.monotonic() + self._cache_ttl_seconds
        self._cache[key] = (expires_at, response.model_copy())
        self._cache.move_to_end(key)
        while len(self._cache) > self._cache_max_entries:
            self._cache.popitem(last=False)

    def clear_cache(self) -> None:
        self._cache.clear()

    # --- Preflight Gate ---

    def _preflight_error(
        self,
        *,
        model_id: str,
        is_critical: bool,
        check_model: bool = True,
        check_circuit: bool = True,
        check_budget: bool = True,
    ) -> tuple[str, str, str] | None:
        """Return (response_status, error_code, error_message) or None if ready."""
        if not self._config.enabled:
            return ("DEGRADED", "LLM_DISABLED", "LLM gateway is disabled by configuration.")
        if self._require_api_key and not self._get_raw_api_key():
            return ("DEGRADED", "API_KEY_MISSING", "LLM API key is not configured.")
        if check_model and not model_id:
            return (
                "DEGRADED",
                "MODEL_NOT_CONFIGURED",
                "No model ID configured for requested agent/role slot.",
            )
        if check_budget and not is_critical and self._is_budget_exceeded():
            return (
                "BUDGET_BLOCKED",
                "BUDGET_EXCEEDED",
                f"Daily LLM budget (${self._config.daily_budget_usd:.4f}) exceeded.",
            )
        if check_circuit and not self._allow_request_through_circuit():
            remaining = self._cooldown_remaining_seconds()
            return (
                "CIRCUIT_OPEN",
                "CIRCUIT_OPEN",
                f"Circuit breaker is OPEN; retry after {remaining:.1f}s cooldown.",
            )
        return None

    def _raise_for_degraded(self, response: LLMResponse) -> None:
        if response.error_code == "BUDGET_EXCEEDED":
            raise LLMBudgetExceededError(
                response.error_message or "Daily LLM budget exceeded.",
                error_code=response.error_code,
                model_id=response.model_id,
            )
        if response.error_code == "CIRCUIT_OPEN":
            raise LLMCircuitOpenError(
                response.error_message or "LLM circuit breaker is OPEN.",
                error_code=response.error_code,
                model_id=response.model_id,
            )
        raise LLMUnavailableError(
            response.error_message or "LLM service unavailable.",
            error_code=response.error_code or "LLM_UNAVAILABLE",
            model_id=response.model_id,
        )

    async def _run_with_concurrency(self, coro: Any) -> Any:
        async with self._semaphore:
            self._active_requests += 1
            if self._active_requests > self._peak_concurrency:
                self._peak_concurrency = self._active_requests
            try:
                return await coro
            finally:
                self._active_requests -= 1

    # --- Discovery, Connection Test & Capability Probing ---

    def _parse_model_entry(self, entry: dict[str, Any]) -> LLMModelInfo | None:
        model_id = str(entry.get("id") or entry.get("model_id") or "").strip()
        if not model_id:
            return None
        caps = entry.get("capabilities") if isinstance(entry.get("capabilities"), dict) else {}
        cached_cap = self._capabilities_cache.get(model_id)
        supports_json = bool(
            cached_cap.supports_json_mode
            if cached_cap is not None
            else caps.get("json_mode", entry.get("supports_json", True))
        )
        supports_tools = bool(
            cached_cap.supports_tools
            if cached_cap is not None
            else caps.get("tools", entry.get("supports_tools", False))
        )
        context_window = entry.get("context_window") or entry.get("context_length")
        ctx_int = int(context_window) if isinstance(context_window, (int, float)) and context_window >= 1 else None
        raw_meta = redact_dict(
            {
                "source": "discovered",
                "owned_by": entry.get("owned_by"),
                "object": entry.get("object"),
            }
        )
        return LLMModelInfo(
            model_id=model_id,
            display_name=str(entry.get("display_name") or model_id),
            provider=str(entry.get("owned_by") or self._config.provider),
            context_window=ctx_int,
            supports_json=supports_json,
            supports_tools=supports_tools,
            available=True,
            raw_metadata=raw_meta,
        )

    def get_known_models(self) -> list[LLMModelInfo]:
        """Return merged list of discovered and manually configured models."""
        merged: dict[str, LLMModelInfo] = dict(self._manual_models)
        merged.update(self._discovered_models)
        return sorted(merged.values(), key=lambda m: m.model_id)

    async def discover_models(
        self,
        *,
        include_manual: bool = True,
        raise_on_error: bool = False,
    ) -> list[LLMModelInfo]:
        """Query ``GET /models`` on NineRouter / OpenAI-compatible server."""
        preflight = self._preflight_error(
            model_id="",
            is_critical=True,
            check_model=False,
            check_budget=False,
            check_circuit=True,
        )
        if preflight is not None:
            _status, err_code, err_msg = preflight
            self._set_status(
                "DISABLED" if err_code == "LLM_DISABLED" else "DEGRADED",
                error_code=err_code,
                error_message=err_msg,
            )
            if raise_on_error:
                raise LLMUnavailableError(err_msg, error_code=err_code)
            return list(self._manual_models.values()) if include_manual else []

        client = self._get_client()
        try:
            resp = await self._run_with_concurrency(
                client.get("/models", headers=self._build_headers(retry_attempt=0))
            )
        except httpx.TimeoutException as exc:
            msg = self._sanitize_error_text(f"Model discovery timed out: {exc}")
            await self._record_circuit_failure(error_code="TIMEOUT", error_message=msg)
            self._set_status("OFFLINE", error_code="TIMEOUT", error_message=msg)
            if raise_on_error:
                raise LLMUnavailableError(msg, error_code="TIMEOUT", retryable=True) from exc
            return []
        except httpx.HTTPError as exc:
            msg = self._sanitize_error_text(f"Model discovery failed: {exc}")
            await self._record_circuit_failure(error_code="UNREACHABLE", error_message=msg)
            self._set_status("OFFLINE", error_code="UNREACHABLE", error_message=msg)
            if raise_on_error:
                raise LLMUnavailableError(msg, error_code="UNREACHABLE", retryable=True) from exc
            return []

        if resp.status_code in (401, 403):
            msg = f"Authentication failed with HTTP {resp.status_code}."
            self._set_status("DEGRADED", error_code="AUTH_FAILED", error_message=msg)
            self._half_open_probe_in_flight = False
            if raise_on_error:
                raise LLMUnavailableError(msg, error_code="AUTH_FAILED", status_code=resp.status_code)
            return []

        if resp.status_code >= 500:
            msg = f"Model discovery upstream error HTTP {resp.status_code}."
            await self._record_circuit_failure(error_code="UPSTREAM_ERROR", error_message=msg)
            self._set_status("DEGRADED", error_code="UPSTREAM_ERROR", error_message=msg)
            if raise_on_error:
                raise LLMUnavailableError(msg, error_code="UPSTREAM_ERROR", status_code=resp.status_code, retryable=True)
            return []

        if resp.status_code >= 400:
            msg = self._sanitize_error_text(f"Model discovery rejected HTTP {resp.status_code}: {resp.text}")
            self._half_open_probe_in_flight = False
            self._set_status("DEGRADED", error_code="DISCOVERY_ERROR", error_message=msg)
            if raise_on_error:
                raise LLMUnavailableError(msg, error_code="DISCOVERY_ERROR", status_code=resp.status_code)
            return []

        try:
            body = resp.json()
        except ValueError as exc:
            msg = "Model discovery returned invalid JSON."
            self._half_open_probe_in_flight = False
            self._set_status("DEGRADED", error_code="INVALID_JSON", error_message=msg)
            if raise_on_error:
                raise LLMUnavailableError(msg, error_code="INVALID_JSON") from exc
            return []

        raw_entries = body.get("data") if isinstance(body, dict) else body
        discovered: dict[str, LLMModelInfo] = {}
        if isinstance(raw_entries, list):
            for item in raw_entries:
                if isinstance(item, dict):
                    parsed = self._parse_model_entry(item)
                    if parsed is not None:
                        discovered[parsed.model_id] = parsed

        self._discovered_models = discovered
        await self._record_circuit_success()
        self._set_status("ONLINE", error_code=None, error_message=None)

        if include_manual:
            merged: dict[str, LLMModelInfo] = dict(self._manual_models)
            merged.update(discovered)
            return sorted(merged.values(), key=lambda m: m.model_id)
        return sorted(discovered.values(), key=lambda m: m.model_id)

    async def test_connection(self) -> dict[str, Any]:
        """Verify reachability and auth against NineRouter ``GET /models``."""
        started = time.perf_counter()
        models = await self.discover_models(include_manual=False, raise_on_error=False)
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        ok = self._config.status == "ONLINE"
        result = {
            "ok": ok,
            "status": self._config.status,
            "base_url": self._config.base_url,
            "auth_verified": ok,
            "api_key_configured": self._config.api_key_configured,
            "api_key_masked": self._config.api_key_masked,
            "model_count": len(models),
            "models": [m.model_id for m in models],
            "latency_ms": latency_ms,
            "circuit_state": self._circuit_state.value,
            "error_code": self._last_error_code,
            "error_message": self._last_error_message,
            "checked_at": utc_now().isoformat(),
        }
        return redact_dict(result)

    async def probe_capabilities(self, model_id: str) -> ModelCapabilities:
        """Probe JSON structured output, tool calling, and streaming support for a model."""
        target_model = model_id.strip()
        preflight = self._preflight_error(
            model_id=target_model,
            is_critical=False,
            check_model=True,
            check_circuit=True,
            check_budget=True,
        )
        if preflight is not None:
            _status, _code, msg = preflight
            return ModelCapabilities(
                model_id=target_model,
                probe_status="UNAVAILABLE",
                error_message=msg,
            )

        client = self._get_client()
        supports_json_schema = False
        supports_json_mode = False
        supports_tools = False
        supports_streaming = False
        errors: list[str] = []

        # 1. Structured JSON schema probe, falling back to json_object probe.
        try:
            schema_payload = {
                "model": target_model,
                "messages": [{"role": "user", "content": 'Return JSON {"ok": true}.'}],
                "temperature": 0.0,
                "max_tokens": 32,
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "NexusProbe",
                        "strict": True,
                        "schema": {
                            "type": "object",
                            "properties": {"ok": {"type": "boolean"}},
                            "required": ["ok"],
                            "additionalProperties": False,
                        },
                    },
                },
            }
            r_schema = await self._run_with_concurrency(
                client.post(
                    "/chat/completions",
                    headers=self._build_headers(retry_attempt=0),
                    json=schema_payload,
                )
            )
            if r_schema.status_code == 200:
                body = r_schema.json()
                txt = _extract_json_text(_extract_message_content(body))
                parsed = json.loads(txt)
                if isinstance(parsed, dict) and "ok" in parsed:
                    supports_json_schema = True
                    supports_json_mode = True
            else:
                obj_payload = {
                    "model": target_model,
                    "messages": [{"role": "user", "content": 'Return JSON {"ok": true}.'}],
                    "temperature": 0.0,
                    "max_tokens": 32,
                    "response_format": {"type": "json_object"},
                }
                r_obj = await self._run_with_concurrency(
                    client.post(
                        "/chat/completions",
                        headers=self._build_headers(retry_attempt=0),
                        json=obj_payload,
                    )
                )
                if r_obj.status_code == 200:
                    body = r_obj.json()
                    txt = _extract_json_text(_extract_message_content(body))
                    parsed = json.loads(txt)
                    if isinstance(parsed, dict):
                        supports_json_mode = True
        except Exception as exc:
            errors.append(f"json_probe: {self._sanitize_error_text(str(exc), max_len=120)}")

        # 2. Tool calling probe.
        try:
            tool_payload = {
                "model": target_model,
                "messages": [{"role": "user", "content": "Call nexus_ping tool."}],
                "temperature": 0.0,
                "max_tokens": 32,
                "tools": [
                    {
                        "type": "function",
                        "function": {
                            "name": "nexus_ping",
                            "description": "Connectivity capability probe.",
                            "parameters": {
                                "type": "object",
                                "properties": {"ping": {"type": "string"}},
                            },
                        },
                    }
                ],
                "tool_choice": "auto",
            }
            r_tool = await self._run_with_concurrency(
                client.post(
                    "/chat/completions",
                    headers=self._build_headers(retry_attempt=0),
                    json=tool_payload,
                )
            )
            if r_tool.status_code == 200:
                supports_tools = True
        except Exception as exc:
            errors.append(f"tool_probe: {self._sanitize_error_text(str(exc), max_len=120)}")

        # 3. Streaming SSE probe.
        try:
            stream_payload = {
                "model": target_model,
                "messages": [{"role": "user", "content": "Reply OK."}],
                "temperature": 0.0,
                "max_tokens": 8,
                "stream": True,
            }
            async def _check_stream() -> bool:
                async with client.stream(
                    "POST",
                    "/chat/completions",
                    headers=self._build_headers(retry_attempt=0),
                    json=stream_payload,
                ) as s_resp:
                    if s_resp.status_code != 200:
                        return False
                    async for line in s_resp.aiter_lines():
                        stripped = line.strip()
                        if stripped.startswith("data:"):
                            return True
                    return False

            supports_streaming = await self._run_with_concurrency(_check_stream())
        except Exception as exc:
            errors.append(f"stream_probe: {self._sanitize_error_text(str(exc), max_len=120)}")

        any_ok = supports_json_mode or supports_tools or supports_streaming
        status: Literal["VERIFIED", "PARTIAL", "UNAVAILABLE", "ERROR"]
        if supports_json_mode and supports_tools and supports_streaming:
            status = "VERIFIED"
        elif any_ok:
            status = "PARTIAL"
        elif errors:
            status = "ERROR"
        else:
            status = "UNAVAILABLE"

        caps = ModelCapabilities(
            model_id=target_model,
            supports_json_mode=supports_json_mode,
            supports_json_schema=supports_json_schema,
            supports_tools=supports_tools,
            supports_streaming=supports_streaming,
            probe_status=status,
            error_message="; ".join(errors) if errors else None,
        )
        self._capabilities_cache[target_model] = caps
        if target_model in self._discovered_models:
            self._discovered_models[target_model] = self._discovered_models[target_model].model_copy(
                update={
                    "supports_json": supports_json_mode,
                    "supports_tools": supports_tools,
                }
            )
        return caps

    # --- Completion & Structured Output ---

    async def complete(
        self,
        messages: list[dict[str, str]],
        *,
        model_id: str | None = None,
        agent_id: str | None = None,
        role_slot: str = "default",
        task_id: str | None = None,
        correlation_id: str | None = None,
        schema_version: str = "v1.0.0",
        response_schema_name: str = "text",
        response_format: dict[str, Any] | None = None,
        temperature: float = 0.0,
        max_tokens: int = 1024,
        timeout_seconds: float | None = None,
        use_cache: bool = True,
        deduplicate: bool = True,
        is_critical: bool = False,
        raise_on_error: bool = False,
    ) -> LLMResponse:
        """Execute a chat completion with caching, coalescing, breaker, and anti-double-retry."""
        resolved_model = (model_id or "").strip() or self.resolve_model(agent_id, role_slot)
        preflight = self._preflight_error(
            model_id=resolved_model,
            is_critical=is_critical,
            check_model=True,
            check_budget=True,
            check_circuit=True,
        )
        if preflight is not None:
            resp_status, err_code, err_msg = preflight
            log_status: Literal[
                "OK", "ERROR", "TIMEOUT", "RATE_LIMITED", "FALLBACK_USED", "BUDGET_BLOCKED"
            ] = "BUDGET_BLOCKED" if err_code == "BUDGET_EXCEEDED" else "ERROR"
            response = LLMResponse(
                status=resp_status,  # type: ignore[arg-type]
                degraded=True,
                content=None,
                model_id=resolved_model,
                base_url=self._config.base_url,
                llm_role=role_slot,
                agent_id=agent_id,
                error_code=err_code,
                error_message=err_msg,
            )
            self._record_request_log(
                LLMRequestLog(
                    request_id=response.request_id,
                    correlation_id=correlation_id,
                    agent_id=agent_id,
                    task_id=task_id,
                    llm_role=role_slot,
                    model_id=resolved_model or "UNCONFIGURED",
                    base_url=self._config.base_url,
                    status=log_status,
                    error_code=err_code,
                    error_message=err_msg,
                    retry_count=0,
                )
            )
            if raise_on_error:
                self._raise_for_degraded(response)
            return response

        cache_key = self._build_cache_key(
            model_id=resolved_model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            schema_version=schema_version,
            response_schema_name=response_schema_name,
        )
        if use_cache:
            cached = self._cache_get(cache_key)
            if cached is not None:
                self._cache_hits += 1
                return cached
            self._cache_misses += 1

        if deduplicate and cache_key in self._inflight:
            self._dedup_hits += 1
            shared = await asyncio.shield(self._inflight[cache_key])
            dedup_copy = shared.model_copy(update={"deduplicated": True, "cache_hit": False})
            if raise_on_error and dedup_copy.degraded:
                self._raise_for_degraded(dedup_copy)
            return dedup_copy

        future: asyncio.Future[LLMResponse] | None = None
        if deduplicate:
            loop = asyncio.get_running_loop()
            future = loop.create_future()
            self._inflight[cache_key] = future

        try:
            response = await self._execute_chat_request(
                messages=messages,
                primary_model=resolved_model,
                agent_id=agent_id,
                role_slot=role_slot,
                task_id=task_id,
                correlation_id=correlation_id,
                response_format=response_format,
                temperature=temperature,
                max_tokens=max_tokens,
                timeout_seconds=timeout_seconds,
            )
            if use_cache and not response.degraded and response.status in ("OK", "FALLBACK_USED"):
                self._cache_set(cache_key, response)
            if future is not None and not future.done():
                future.set_result(response)
        except Exception as exc:
            if future is not None and not future.done():
                future.set_exception(exc)
            raise
        finally:
            if deduplicate and self._inflight.get(cache_key) is future:
                self._inflight.pop(cache_key, None)

        if raise_on_error and response.degraded:
            self._raise_for_degraded(response)
        return response

    async def _execute_chat_request(
        self,
        *,
        messages: list[dict[str, str]],
        primary_model: str,
        agent_id: str | None,
        role_slot: str,
        task_id: str | None,
        correlation_id: str | None,
        response_format: dict[str, Any] | None,
        temperature: float,
        max_tokens: int,
        timeout_seconds: float | None,
    ) -> LLMResponse:
        request_id = str(uuid4())
        started = time.perf_counter()
        timeout_val = timeout_seconds if timeout_seconds is not None else self._config.timeout_seconds

        # Anti-double-retry guard: prevent nested retry amplification.
        in_nested_retry = _IN_RETRY_CONTEXT.get()
        max_retries = 0 if in_nested_retry else self._config.max_retries
        fallback_model = self._config.fallback_model.strip()
        can_client_fallback = (
            not self._router_handles_fallback
            and not in_nested_retry
            and bool(fallback_model)
            and fallback_model != primary_model
        )

        token = _IN_RETRY_CONTEXT.set(True)
        retry_count = 0
        used_fallback = False
        active_model = primary_model
        final_error_code: str | None = None
        final_error_message: str | None = None
        final_status: Literal[
            "OK",
            "DEGRADED",
            "ERROR",
            "TIMEOUT",
            "RATE_LIMITED",
            "FALLBACK_USED",
            "BUDGET_BLOCKED",
            "CIRCUIT_OPEN",
        ] = "DEGRADED"
        log_status: Literal[
            "OK", "ERROR", "TIMEOUT", "RATE_LIMITED", "FALLBACK_USED", "BUDGET_BLOCKED"
        ] = "ERROR"

        client = self._get_client()
        try:
            models_to_try = [primary_model]
            if can_client_fallback:
                models_to_try.append(fallback_model)

            for model_idx, candidate_model in enumerate(models_to_try):
                active_model = candidate_model
                if model_idx > 0:
                    used_fallback = True

                attempt = 0
                while True:
                    payload: dict[str, Any] = {
                        "model": candidate_model,
                        "messages": messages,
                        "temperature": temperature,
                        "max_tokens": max_tokens,
                    }
                    if response_format is not None:
                        payload["response_format"] = response_format

                    try:
                        resp = await self._run_with_concurrency(
                            client.post(
                                "/chat/completions",
                                headers=self._build_headers(retry_attempt=retry_count),
                                json=payload,
                                timeout=httpx.Timeout(timeout_val),
                            )
                        )
                    except httpx.TimeoutException as exc:
                        final_error_code = "TIMEOUT"
                        final_error_message = self._sanitize_error_text(f"Request timed out: {exc}")
                        final_status = "TIMEOUT"
                        log_status = "TIMEOUT"
                        if (
                            not self._router_handles_fallback
                            and attempt < max_retries
                        ):
                            attempt += 1
                            retry_count += 1
                            delay = min(
                                self._backoff_max_seconds,
                                self._backoff_base_seconds * (2 ** (attempt - 1)),
                            )
                            await asyncio.sleep(delay)
                            continue
                        await self._record_circuit_failure(
                            error_code=final_error_code,
                            error_message=final_error_message,
                        )
                        self._set_status("OFFLINE", error_code=final_error_code, error_message=final_error_message)
                        break
                    except httpx.HTTPError as exc:
                        final_error_code = "UNREACHABLE"
                        final_error_message = self._sanitize_error_text(f"Connection failed: {exc}")
                        final_status = "DEGRADED"
                        log_status = "ERROR"
                        if (
                            not self._router_handles_fallback
                            and attempt < max_retries
                        ):
                            attempt += 1
                            retry_count += 1
                            delay = min(
                                self._backoff_max_seconds,
                                self._backoff_base_seconds * (2 ** (attempt - 1)),
                            )
                            await asyncio.sleep(delay)
                            continue
                        await self._record_circuit_failure(
                            error_code=final_error_code,
                            error_message=final_error_message,
                        )
                        self._set_status("OFFLINE", error_code=final_error_code, error_message=final_error_message)
                        break

                    if resp.status_code == 200:
                        try:
                            data = resp.json()
                        except ValueError:
                            final_error_code = "INVALID_JSON"
                            final_error_message = "Upstream returned non-JSON completion body."
                            final_status = "DEGRADED"
                            log_status = "ERROR"
                            self._half_open_probe_in_flight = False
                            self._set_status("DEGRADED", error_code=final_error_code, error_message=final_error_message)
                            break

                        content = _extract_message_content(data)
                        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
                        prompt_tokens = int(usage.get("prompt_tokens") or 0)
                        completion_tokens = int(usage.get("completion_tokens") or 0)
                        total_tokens = int(usage.get("total_tokens") or (prompt_tokens + completion_tokens))
                        cost = self._estimate_cost(
                            str(data.get("model") or candidate_model),
                            prompt_tokens,
                            completion_tokens,
                            usage_payload=usage,
                            headers=resp.headers,
                        )
                        router_fb = resp.headers.get("x-ninerouter-fallback-used", "").lower() == "true" or (
                            resp.headers.get("x-router-fallback-used", "").lower() == "true"
                        )
                        effective_fallback = used_fallback or router_fb
                        resolved_returned_model = str(data.get("model") or candidate_model)
                        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)

                        await self._record_circuit_success()
                        self._set_status("ONLINE", error_code=None, error_message=None)

                        status_out: Literal["OK", "FALLBACK_USED"] = (
                            "FALLBACK_USED" if effective_fallback else "OK"
                        )
                        response = LLMResponse(
                            request_id=request_id,
                            status=status_out,
                            degraded=False,
                            content=content,
                            model_id=resolved_returned_model,
                            base_url=self._config.base_url,
                            llm_role=role_slot,
                            agent_id=agent_id,
                            prompt_tokens=prompt_tokens,
                            completion_tokens=completion_tokens,
                            total_tokens=total_tokens,
                            estimated_cost_usd=cost,
                            latency_ms=latency_ms,
                            retry_count=retry_count,
                            used_fallback=effective_fallback,
                        )
                        self._record_request_log(
                            LLMRequestLog(
                                request_id=request_id,
                                correlation_id=correlation_id,
                                agent_id=agent_id,
                                task_id=task_id,
                                llm_role=role_slot,
                                model_id=resolved_returned_model,
                                base_url=self._config.base_url,
                                status=status_out,
                                prompt_tokens=prompt_tokens,
                                completion_tokens=completion_tokens,
                                total_tokens=total_tokens,
                                estimated_cost_usd=cost,
                                latency_ms=latency_ms,
                                retry_count=retry_count,
                            )
                        )
                        return response

                    if resp.status_code == 429:
                        final_error_code = "RATE_LIMITED"
                        final_error_message = "Rate limited by upstream LLM gateway (HTTP 429)."
                        final_status = "RATE_LIMITED"
                        log_status = "RATE_LIMITED"
                        if attempt < max_retries:
                            retry_after = _parse_retry_after(resp.headers.get("retry-after"))
                            backoff = min(
                                self._backoff_max_seconds,
                                self._backoff_base_seconds * (2**attempt),
                            )
                            delay = retry_after if retry_after is not None else backoff
                            delay = min(self._backoff_max_seconds, max(0.0, delay))
                            attempt += 1
                            retry_count += 1
                            await asyncio.sleep(delay)
                            continue
                        self._half_open_probe_in_flight = False
                        self._set_status("DEGRADED", error_code=final_error_code, error_message=final_error_message)
                        break

                    if resp.status_code in (401, 403):
                        final_error_code = "AUTH_FAILED"
                        final_error_message = f"Authentication failed with HTTP {resp.status_code}."
                        final_status = "DEGRADED"
                        log_status = "ERROR"
                        self._half_open_probe_in_flight = False
                        self._set_status("DEGRADED", error_code=final_error_code, error_message=final_error_message)
                        # Do not retry/fallback on invalid credentials.
                        models_to_try = []
                        break

                    if resp.status_code >= 500:
                        final_error_code = "UPSTREAM_ERROR"
                        final_error_message = self._sanitize_error_text(
                            f"Upstream HTTP {resp.status_code}: {resp.text}"
                        )
                        final_status = "ERROR"
                        log_status = "ERROR"
                        # Anti-double-retry: do NOT loop retries on 5xx when NineRouter handles fallback.
                        if not self._router_handles_fallback and attempt < max_retries:
                            attempt += 1
                            retry_count += 1
                            delay = min(
                                self._backoff_max_seconds,
                                self._backoff_base_seconds * (2 ** (attempt - 1)),
                            )
                            await asyncio.sleep(delay)
                            continue
                        await self._record_circuit_failure(
                            error_code=final_error_code,
                            error_message=final_error_message,
                        )
                        self._set_status("DEGRADED", error_code=final_error_code, error_message=final_error_message)
                        break

                    # Other 4xx client error.
                    final_error_code = f"HTTP_{resp.status_code}"
                    final_error_message = self._sanitize_error_text(
                        f"Upstream rejected request (HTTP {resp.status_code}): {resp.text}"
                    )
                    final_status = "ERROR"
                    log_status = "ERROR"
                    self._half_open_probe_in_flight = False
                    break

                # Stop fallback if breaker opened or credentials rejected.
                if (
                    self._circuit_state == CircuitBreakerState.OPEN
                    or final_error_code == "AUTH_FAILED"
                    or (final_status == "ERROR" and (final_error_code or "").startswith("HTTP_"))
                ):
                    break

            latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
            degraded_response = LLMResponse(
                request_id=request_id,
                status=final_status,
                degraded=True,
                content=None,
                parsed=None,
                model_id=active_model,
                base_url=self._config.base_url,
                llm_role=role_slot,
                agent_id=agent_id,
                latency_ms=latency_ms,
                retry_count=retry_count,
                used_fallback=used_fallback,
                error_code=final_error_code or "LLM_UNAVAILABLE",
                error_message=final_error_message or "LLM request failed.",
            )
            self._record_request_log(
                LLMRequestLog(
                    request_id=request_id,
                    correlation_id=correlation_id,
                    agent_id=agent_id,
                    task_id=task_id,
                    llm_role=role_slot,
                    model_id=active_model,
                    base_url=self._config.base_url,
                    status=log_status,
                    latency_ms=latency_ms,
                    error_code=degraded_response.error_code,
                    error_message=degraded_response.error_message,
                    retry_count=retry_count,
                )
            )
            return degraded_response
        finally:
            _IN_RETRY_CONTEXT.reset(token)

    async def complete_structured(
        self,
        messages: list[dict[str, str]],
        response_model: type[T],
        *,
        model_id: str | None = None,
        agent_id: str | None = None,
        role_slot: str = "default",
        task_id: str | None = None,
        correlation_id: str | None = None,
        schema_version: str = "v1.0.0",
        temperature: float = 0.0,
        max_tokens: int = 1024,
        timeout_seconds: float | None = None,
        use_cache: bool = True,
        deduplicate: bool = True,
        is_critical: bool = False,
        raise_on_error: bool = False,
    ) -> LLMResponse:
        """Complete and strictly validate JSON output against a Pydantic ``response_model``."""
        resolved_model = (model_id or "").strip() or self.resolve_model(agent_id, role_slot)
        caps = self._capabilities_cache.get(resolved_model)
        schema_dict = response_model.model_json_schema()

        if caps is not None and caps.supports_json_schema:
            response_format: dict[str, Any] = {
                "type": "json_schema",
                "json_schema": {
                    "name": response_model.__name__,
                    "strict": False,
                    "schema": schema_dict,
                },
            }
        else:
            response_format = {"type": "json_object"}

        response = await self.complete(
            messages,
            model_id=resolved_model,
            agent_id=agent_id,
            role_slot=role_slot,
            task_id=task_id,
            correlation_id=correlation_id,
            schema_version=schema_version,
            response_schema_name=response_model.__name__,
            response_format=response_format,
            temperature=temperature,
            max_tokens=max_tokens,
            timeout_seconds=timeout_seconds,
            use_cache=use_cache,
            deduplicate=deduplicate,
            is_critical=is_critical,
            raise_on_error=raise_on_error,
        )

        if response.degraded or response.content is None:
            return response

        raw_json = _extract_json_text(response.content)
        try:
            decoded = json.loads(raw_json)
            validated = response_model.model_validate(decoded)
        except (ValueError, ValidationError) as exc:
            err_msg = self._sanitize_error_text(
                f"Structured output failed {response_model.__name__} validation: {exc}"
            )
            degraded = response.model_copy(
                update={
                    "status": "DEGRADED",
                    "degraded": True,
                    "content": None,
                    "parsed": None,
                    "error_code": "STRUCTURED_OUTPUT_INVALID",
                    "error_message": err_msg,
                }
            )
            if raise_on_error:
                self._raise_for_degraded(degraded)
            return degraded

        return response.model_copy(update={"parsed": validated, "content": raw_json})

    async def test_prompt(self, request: LLMPromptTestRequest) -> LLMPromptTestResponse:
        """Execute a safe uncached prompt test for the LLM Provider Center playground."""
        resolved_model = (request.model_id or "").strip() or self.resolve_model(
            role_slot=request.llm_role
        )
        messages = [
            {
                "role": "system",
                "content": (
                    f"{request.system_prompt}\n"
                    "Provide concise answers only; never emit private chain-of-thought or <think> tags."
                ),
            },
            {"role": "user", "content": request.prompt},
        ]
        response = await self.complete(
            messages,
            model_id=resolved_model,
            agent_id="PLAYGROUND",
            role_slot=request.llm_role,
            temperature=request.temperature,
            max_tokens=request.max_tokens,
            use_cache=False,
            deduplicate=False,
            raise_on_error=False,
        )
        ok = not response.degraded and response.content is not None
        return LLMPromptTestResponse(
            ok=ok,
            model_id=response.model_id or resolved_model,
            output_text=strip_thinking_tags(response.content) if ok and response.content else "",
            latency_ms=response.latency_ms,
            prompt_tokens=response.prompt_tokens,
            completion_tokens=response.completion_tokens,
            total_tokens=response.total_tokens,
            error_message=response.error_message,
            used_fallback=response.used_fallback,
        )

    # --- Health & Usage Summaries ---

    def get_health(self) -> dict[str, Any]:
        """Return safe runtime health snapshot with all credentials masked/redacted."""
        spend_usd = self.get_daily_spend_usd()
        budget_usd = self._config.daily_budget_usd
        remaining = round(max(0.0, budget_usd - spend_usd), 8) if budget_usd is not None else None
        snapshot = {
            "provider": self._config.provider,
            "base_url": self._config.base_url,
            "enabled": self._config.enabled,
            "status": self._config.status,
            "api_key_configured": self._config.api_key_configured,
            "api_key_masked": self._config.api_key_masked,
            "default_model": self._config.default_model,
            "fallback_model": self._config.fallback_model,
            "router_handles_fallback": self._router_handles_fallback,
            "circuit_state": self._circuit_state.value,
            "consecutive_failures": self._consecutive_failures,
            "circuit_failure_threshold": self._circuit_failure_threshold,
            "cooldown_remaining_seconds": round(self._cooldown_remaining_seconds(), 2),
            "active_requests": self._active_requests,
            "peak_concurrency": self._peak_concurrency,
            "max_concurrency": self._config.max_concurrency,
            "cache_size": len(self._cache),
            "cache_hits": self._cache_hits,
            "cache_misses": self._cache_misses,
            "dedup_hits": self._dedup_hits,
            "daily_budget_usd": budget_usd,
            "daily_spend_usd": spend_usd,
            "budget_remaining_usd": remaining,
            "budget_exceeded": self._is_budget_exceeded(),
            "known_models_count": len(self.get_known_models()),
            "capabilities_probed_count": len(self._capabilities_cache),
            "last_checked_at": (
                self._config.last_checked_at.isoformat()
                if self._config.last_checked_at is not None
                else None
            ),
            "last_error_code": self._last_error_code,
            "last_error_message": self._last_error_message,
        }
        return redact_dict(snapshot)

    def list_request_logs(
        self,
        limit: int = 100,
        *,
        agent_id: str | None = None,
        model_id: str | None = None,
    ) -> list[LLMRequestLog]:
        """Return newest-first sanitized request logs (never contains prompts or CoT)."""
        items = list(self._request_logs)
        if agent_id:
            items = [row for row in items if row.agent_id == agent_id]
        if model_id:
            items = [row for row in items if row.model_id == model_id]
        items.reverse()
        return items[: max(1, min(limit, 1000))]

    def get_usage_summary(
        self,
        period_label: str = "24h",
        *,
        since: datetime | None = None,
    ) -> LLMUsageSummary:
        """Aggregate token usage, latency, success/failure, and cost estimates."""
        rows = list(self._request_logs)
        if since is not None:
            rows = [row for row in rows if row.created_at >= since]

        total_requests = len(rows)
        successful = 0
        failed = 0
        prompt_tokens = 0
        completion_tokens = 0
        total_tokens = 0
        latencies: list[float] = []
        cost_sum = 0.0
        has_any_cost = False
        by_model: dict[str, dict[str, Any]] = {}
        by_agent: dict[str, dict[str, Any]] = {}

        for row in rows:
            is_ok = row.status in ("OK", "FALLBACK_USED")
            if is_ok:
                successful += 1
            else:
                failed += 1
            prompt_tokens += row.prompt_tokens
            completion_tokens += row.completion_tokens
            total_tokens += row.total_tokens
            latencies.append(row.latency_ms)
            if row.estimated_cost_usd is not None:
                cost_sum += row.estimated_cost_usd
                has_any_cost = True

            m_bucket = by_model.setdefault(
                row.model_id,
                {"requests": 0, "errors": 0, "tokens": 0, "cost_usd": 0.0},
            )
            m_bucket["requests"] += 1
            if not is_ok:
                m_bucket["errors"] += 1
            m_bucket["tokens"] += row.total_tokens
            if row.estimated_cost_usd is not None:
                m_bucket["cost_usd"] = round(m_bucket["cost_usd"] + row.estimated_cost_usd, 8)

            a_key = row.agent_id or "GLOBAL"
            a_bucket = by_agent.setdefault(
                a_key,
                {"requests": 0, "errors": 0, "tokens": 0, "cost_usd": 0.0},
            )
            a_bucket["requests"] += 1
            if not is_ok:
                a_bucket["errors"] += 1
            a_bucket["tokens"] += row.total_tokens
            if row.estimated_cost_usd is not None:
                a_bucket["cost_usd"] = round(a_bucket["cost_usd"] + row.estimated_cost_usd, 8)

        avg_latency = round(sum(latencies) / len(latencies), 2) if latencies else 0.0
        return LLMUsageSummary(
            period_label=period_label,
            total_requests=total_requests,
            successful_requests=successful,
            failed_requests=failed,
            total_prompt_tokens=prompt_tokens,
            total_completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            estimated_cost_usd=round(cost_sum, 8) if has_any_cost else None,
            avg_latency_ms=avg_latency,
            by_model=by_model,
            by_agent=by_agent,
        )

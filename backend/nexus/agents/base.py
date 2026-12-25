"""Base RuntimeAgent ABC emitting typed EventEnvelope telemetry with structured findings."""

from __future__ import annotations

import asyncio
import logging
import time
from abc import ABC, abstractmethod
from collections.abc import Coroutine
from typing import Any, Protocol, runtime_checkable
from uuid import uuid4

from nexus.agents.roster import RosterEntry
from nexus.core.event_bus import EventBus
from nexus.schemas.common import AccountMode, AgentState, utc_now
from nexus.schemas.events import EventEnvelope, EventType

logger = logging.getLogger(__name__)


@runtime_checkable
class LLMGatewayProtocol(Protocol):
    """Duck-typed optional LLM gateway interface (e.g. NineRouter client)."""

    async def complete(
        self,
        prompt: str,
        *,
        system_prompt: str = "",
        role: str = "fast",
        model_id: str | None = None,
        temperature: float = 0.1,
        max_tokens: int = 256,
        agent_id: str | None = None,
        correlation_id: str | None = None,
    ) -> Any: ...


def emit_event_sync(event_bus: EventBus | None, event: EventEnvelope) -> EventEnvelope:
    """Publish an EventEnvelope onto EventBus safely from sync or async contexts."""
    if event_bus is None:
        return event
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        try:
            return asyncio.run(event_bus.publish(event))
        except Exception as exc:  # pragma: no cover - defensive fallback
            logger.warning("EventBus sync publish failed for %s: %s", event.event_type, exc)
            return event
    else:
        loop.create_task(event_bus.publish(event))
        return event


async def emit_event_async(event_bus: EventBus | None, event: EventEnvelope) -> EventEnvelope:
    """Publish an EventEnvelope directly awaiting EventBus when inside async code."""
    if event_bus is None:
        return event
    return await event_bus.publish(event)


def extract_llm_text(result: Any) -> tuple[bool, str, str | None, dict[str, Any]]:
    """Normalize duck-typed LLM gateway response into (ok, text, model_id, token_usage)."""
    if result is None:
        return False, "", None, {}
    if isinstance(result, str):
        return bool(result.strip()), result.strip(), None, {}
    if isinstance(result, dict):
        ok = bool(result.get("ok", True))
        text = str(result.get("output_text") or result.get("text") or result.get("content") or "").strip()
        model_id = result.get("model_id")
        usage = {
            "prompt_tokens": int(result.get("prompt_tokens", 0) or 0),
            "completion_tokens": int(result.get("completion_tokens", 0) or 0),
            "total_tokens": int(result.get("total_tokens", 0) or 0),
        }
        return ok and bool(text), text, str(model_id) if model_id else None, usage
    ok = bool(getattr(result, "ok", True))
    text = str(
        getattr(result, "output_text", None)
        or getattr(result, "text", None)
        or getattr(result, "content", None)
        or ""
    ).strip()
    model_id = getattr(result, "model_id", None)
    usage = {
        "prompt_tokens": int(getattr(result, "prompt_tokens", 0) or 0),
        "completion_tokens": int(getattr(result, "completion_tokens", 0) or 0),
        "total_tokens": int(getattr(result, "total_tokens", 0) or 0),
    }
    return ok and bool(text), text, str(model_id) if model_id else None, usage


def invoke_optional_llm(
    llm_gateway: Any | None,
    *,
    prompt: str,
    system_prompt: str,
    role: str,
    agent_id: str,
    correlation_id: str | None = None,
    max_tokens: int = 256,
    temperature: float = 0.1,
) -> dict[str, Any]:
    """Safely call an optional duck-typed LLM gateway.

    Returns ``{"available": False, "degraded": True, ...}`` whenever absent,
    disabled, offline, or failing — never crashes and never fabricates LLM text.
    """
    if llm_gateway is None:
        return {
            "available": False,
            "degraded": True,
            "used_llm": False,
            "output_text": "",
            "model_id": None,
            "token_usage": {},
            "reason": "llm_gateway_not_configured",
        }

    # Support multiple common method names via duck typing without importing nexus.llm.
    method = None
    for candidate_name in ("complete", "generate", "chat", "ainvoke", "prompt_test"):
        candidate = getattr(llm_gateway, candidate_name, None)
        if callable(candidate):
            method = candidate
            break
    if method is None:
        return {
            "available": False,
            "degraded": True,
            "used_llm": False,
            "output_text": "",
            "model_id": None,
            "token_usage": {},
            "reason": "llm_gateway_missing_callable",
        }

    try:
        try:
            raw = method(
                prompt,
                system_prompt=system_prompt,
                role=role,
                temperature=temperature,
                max_tokens=max_tokens,
                agent_id=agent_id,
                correlation_id=correlation_id,
            )
        except TypeError:
            raw = method(prompt)

        if isinstance(raw, Coroutine):
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                raw = asyncio.run(raw)
            else:
                raw.close()
                return {
                    "available": False,
                    "degraded": True,
                    "used_llm": False,
                    "output_text": "",
                    "model_id": None,
                    "token_usage": {},
                    "reason": "async_llm_called_from_running_loop",
                }

        ok, text, model_id, usage = extract_llm_text(raw)
        if not ok:
            return {
                "available": False,
                "degraded": True,
                "used_llm": False,
                "output_text": "",
                "model_id": model_id,
                "token_usage": usage,
                "reason": "llm_returned_empty_or_error",
            }
        return {
            "available": True,
            "degraded": False,
            "used_llm": True,
            "output_text": text,
            "model_id": model_id,
            "token_usage": usage,
            "reason": "ok",
        }
    except Exception as exc:
        return {
            "available": False,
            "degraded": True,
            "used_llm": False,
            "output_text": "",
            "model_id": None,
            "token_usage": {},
            "reason": f"llm_error:{type(exc).__name__}",
        }


def sanitize_findings(payload: dict[str, Any]) -> dict[str, Any]:
    """Strip any forbidden private chain-of-thought keys from structured agent output."""
    blocked = {"chain_of_thought", "cot", "reasoning_trace", "private_thought", "scratchpad"}
    cleaned: dict[str, Any] = {}
    for key, value in payload.items():
        if str(key).lower() in blocked:
            continue
        cleaned[key] = value
    return cleaned


class RuntimeAgent(ABC):
    """Abstract base class for all 31 NEXUS logical runtime agents.

    Subclasses implement ``_execute(context)`` returning a strictly structured
    findings dictionary (no private chain-of-thought). Lifecycle transitions
    automatically emit canonical ``EventEnvelope`` events to the shared ``EventBus``.
    """

    def __init__(
        self,
        entry: RosterEntry,
        *,
        event_bus: EventBus | None = None,
        account_mode: AccountMode = AccountMode.BACKTEST,
        enabled: bool = True,
        working_state: AgentState = AgentState.ANALYZING,
        llm_gateway: Any | None = None,
    ) -> None:
        self.entry = entry
        self.event_bus = event_bus
        self.account_mode = account_mode
        self._working_state = working_state
        self.llm_gateway = llm_gateway
        self._state: AgentState = AgentState.IDLE
        self._enabled: bool = True if entry.is_critical else bool(enabled)
        self._current_task_id: str | None = None
        self._last_heartbeat_at = utc_now()
        self._last_latency_ms: float | None = None
        self._last_error: str | None = None
        self._run_count: int = 0
        self._error_count: int = 0
        self._emitted_events: list[EventEnvelope] = []

    @property
    def agent_id(self) -> str:
        return self.entry.agent_id

    @property
    def state(self) -> AgentState:
        return self._state

    @property
    def enabled(self) -> bool:
        return True if self.entry.is_critical else self._enabled

    def set_enabled(self, enabled: bool) -> None:
        """Enable or disable a non-critical agent; raises ValueError for critical agents."""
        if self.entry.is_critical and not enabled:
            raise ValueError(f"Critical safety agent {self.agent_id} cannot be disabled.")
        self._enabled = bool(enabled)
        self._transition(
            AgentState.IDLE if self._enabled else AgentState.OFFLINE,
            reason="enabled" if self._enabled else "disabled",
        )

    @property
    def emitted_events(self) -> list[EventEnvelope]:
        return list(self._emitted_events)

    def _emit(
        self,
        event_type: EventType,
        *,
        correlation_id: str | None = None,
        workflow_run_id: str | None = None,
        task_id: str | None = None,
        symbol: str | None = None,
        status: str = "OK",
        error_code: str | None = None,
        latency_ms: float | None = None,
        model_id: str | None = None,
        token_usage: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
    ) -> EventEnvelope:
        envelope = EventEnvelope(
            event_id=str(uuid4()),
            correlation_id=correlation_id,
            workflow_run_id=workflow_run_id,
            task_id=task_id,
            agent_id=self.agent_id,
            event_type=event_type,
            timestamp_utc=utc_now(),
            account_mode=self.account_mode,
            symbol=symbol,
            status=status,
            error_code=error_code,
            latency_ms=latency_ms,
            model_id=model_id,
            token_usage=token_usage or None,
            payload=payload or {},
        )
        stamped = emit_event_sync(self.event_bus, envelope)
        self._emitted_events.append(stamped)
        if len(self._emitted_events) > 200:
            self._emitted_events = self._emitted_events[-200:]
        return stamped

    def register(self, *, correlation_id: str | None = None) -> EventEnvelope:
        """Emit canonical ``agent.registered`` telemetry for this agent."""
        self._last_heartbeat_at = utc_now()
        return self._emit(
            EventType.AGENT_REGISTERED,
            correlation_id=correlation_id,
            payload={
                "codename": self.entry.codename,
                "name": self.entry.name,
                "role": self.entry.role,
                "division": self.entry.division.value,
                "room_id": self.entry.default_room,
                "desk_id": self.entry.desk_id,
                "is_critical": self.entry.is_critical,
                "uses_llm": self.entry.uses_llm,
                "model_slot": self.entry.model_slot,
            },
        )

    def heartbeat(
        self,
        *,
        status_text: str = "",
        correlation_id: str | None = None,
        workflow_run_id: str | None = None,
    ) -> EventEnvelope:
        """Emit canonical ``agent.heartbeat`` updating liveness timestamp."""
        self._last_heartbeat_at = utc_now()
        return self._emit(
            EventType.AGENT_HEARTBEAT,
            correlation_id=correlation_id,
            workflow_run_id=workflow_run_id,
            status="OK" if self._state != AgentState.ERROR else "ERROR",
            payload={
                "state": self._state.value,
                "room_id": self.entry.default_room,
                "desk_id": self.entry.desk_id,
                "current_task_id": self._current_task_id,
                "status_text": status_text,
            },
        )

    def send_message(
        self,
        recipient_agent_id: str | None,
        *,
        message_type: str = "SUMMARY",
        content: str,
        structured_payload: dict[str, Any] | None = None,
        channel: str = "coordination",
        correlation_id: str | None = None,
        workflow_run_id: str | None = None,
        symbol: str | None = None,
    ) -> EventEnvelope:
        """Emit canonical ``agent.message.sent`` for structured inter-agent coordination."""
        return self._emit(
            EventType.AGENT_MESSAGE_SENT,
            correlation_id=correlation_id,
            workflow_run_id=workflow_run_id,
            symbol=symbol,
            payload={
                "sender_agent_id": self.agent_id,
                "recipient_agent_id": recipient_agent_id,
                "channel": channel,
                "message_type": message_type,
                "content": content,
                "structured_payload": sanitize_findings(structured_payload or {}),
            },
        )

    def _transition(
        self,
        new_state: AgentState,
        *,
        reason: str = "",
        correlation_id: str | None = None,
        workflow_run_id: str | None = None,
        task_id: str | None = None,
        symbol: str | None = None,
        room_id: str | None = None,
        status_text: str | None = None,
        speech_bubble: str | None = None,
    ) -> None:
        prev = self._state
        self._state = new_state
        self._last_heartbeat_at = utc_now()
        self._emit(
            EventType.AGENT_STATE_CHANGED,
            correlation_id=correlation_id,
            workflow_run_id=workflow_run_id,
            task_id=task_id,
            symbol=symbol,
            status="ERROR" if new_state == AgentState.ERROR else ("DEGRADED" if new_state == AgentState.DEGRADED else "OK"),
            payload={
                "state_before": prev.value,
                "state_after": new_state.value,
                "state": new_state.value,
                "reason": reason,
                "room_id": room_id or self.entry.default_room,
                "desk_id": self.entry.desk_id,
                "status_text": status_text or reason or new_state.value,
                "speech_bubble": speech_bubble,
            },
        )

    def run(self, context: dict[str, Any]) -> dict[str, Any]:
        """Execute one structured agent task with full lifecycle EventEnvelope telemetry."""
        correlation_id = context.get("correlation_id")
        workflow_run_id = context.get("workflow_run_id")
        symbol = context.get("symbol")
        task_id = str(context.get("task_id") or f"task-{self.agent_id}-{uuid4().hex[:8]}")
        account_mode = context.get("account_mode")
        if isinstance(account_mode, AccountMode):
            self.account_mode = account_mode

        if not self.enabled:
            return {
                "agent_id": self.agent_id,
                "codename": self.entry.codename,
                "status": "SKIPPED",
                "state": self._state.value,
                "summary": f"{self.entry.name} is disabled.",
                "findings": {},
                "degraded": False,
                "used_llm": False,
                "latency_ms": 0.0,
                "task_id": task_id,
            }

        self._current_task_id = task_id
        self._emit(
            EventType.AGENT_TASK_QUEUED,
            correlation_id=correlation_id,
            workflow_run_id=workflow_run_id,
            task_id=task_id,
            symbol=symbol,
            payload={"task_type": self.entry.role, "division": self.entry.division.value},
        )
        self._emit(
            EventType.AGENT_TASK_ASSIGNED,
            correlation_id=correlation_id,
            workflow_run_id=workflow_run_id,
            task_id=task_id,
            symbol=symbol,
            payload={"assigned_agent_id": self.agent_id, "room_id": self.entry.default_room},
        )
        self._transition(
            self._working_state,
            reason=f"Executing {self.entry.role}",
            correlation_id=correlation_id,
            workflow_run_id=workflow_run_id,
            task_id=task_id,
            symbol=symbol,
            status_text=self.entry.role,
        )
        self._emit(
            EventType.AGENT_TASK_STARTED,
            correlation_id=correlation_id,
            workflow_run_id=workflow_run_id,
            task_id=task_id,
            symbol=symbol,
            payload={"state": self._working_state.value},
        )

        started = time.perf_counter()
        try:
            raw_result = self._execute(context)
            latency_ms = round((time.perf_counter() - started) * 1000.0, 3)
            self._last_latency_ms = latency_ms
            self._run_count += 1
            self._last_error = None

            cleaned = sanitize_findings(raw_result if isinstance(raw_result, dict) else {"value": raw_result})
            is_degraded = bool(cleaned.get("degraded", False))
            status_label = str(cleaned.get("status") or ("DEGRADED" if is_degraded else "OK"))
            final_state = AgentState.DEGRADED if is_degraded else (
                AgentState.BLOCKED if status_label == "BLOCKED" else AgentState.COMPLETED
            )
            summary = str(cleaned.get("summary") or f"{self.entry.name} completed.")
            model_id = cleaned.get("model_id")
            token_usage = cleaned.get("token_usage") if isinstance(cleaned.get("token_usage"), dict) else None

            self._transition(
                final_state,
                reason=summary[:180],
                correlation_id=correlation_id,
                workflow_run_id=workflow_run_id,
                task_id=task_id,
                symbol=symbol,
                status_text=summary[:120],
            )
            self._emit(
                EventType.AGENT_TASK_COMPLETED,
                correlation_id=correlation_id,
                workflow_run_id=workflow_run_id,
                task_id=task_id,
                symbol=symbol,
                status=status_label,
                latency_ms=latency_ms,
                model_id=str(model_id) if model_id else None,
                token_usage=token_usage,
                payload={
                    "summary": summary[:240],
                    "degraded": is_degraded,
                    "used_llm": bool(cleaned.get("used_llm", False)),
                },
            )
            self._current_task_id = None
            return {
                "agent_id": self.agent_id,
                "codename": self.entry.codename,
                "status": status_label,
                "state": final_state.value,
                "summary": summary,
                "findings": cleaned.get("findings", cleaned),
                "degraded": is_degraded,
                "used_llm": bool(cleaned.get("used_llm", False)),
                "model_id": model_id,
                "token_usage": token_usage or {},
                "latency_ms": latency_ms,
                "task_id": task_id,
            }
        except Exception as exc:
            latency_ms = round((time.perf_counter() - started) * 1000.0, 3)
            self._last_latency_ms = latency_ms
            self._error_count += 1
            self._last_error = f"{type(exc).__name__}: {exc}"
            self._transition(
                AgentState.ERROR,
                reason=self._last_error[:180],
                correlation_id=correlation_id,
                workflow_run_id=workflow_run_id,
                task_id=task_id,
                symbol=symbol,
                status_text=self._last_error[:120],
            )
            self._emit(
                EventType.AGENT_TASK_FAILED,
                correlation_id=correlation_id,
                workflow_run_id=workflow_run_id,
                task_id=task_id,
                symbol=symbol,
                status="ERROR",
                error_code=type(exc).__name__,
                latency_ms=latency_ms,
                payload={"error": str(exc)[:300]},
            )
            self._current_task_id = None
            return {
                "agent_id": self.agent_id,
                "codename": self.entry.codename,
                "status": "FAILED",
                "state": AgentState.ERROR.value,
                "summary": f"{self.entry.name} failed: {self._last_error}",
                "findings": {"error_type": type(exc).__name__, "error": str(exc)[:300]},
                "degraded": True,
                "used_llm": False,
                "latency_ms": latency_ms,
                "task_id": task_id,
            }

    def status_snapshot(self) -> dict[str, Any]:
        """Return health and runtime status summary for ATLAS/API reporting."""
        now = utc_now()
        age_seconds = max(0.0, (now - self._last_heartbeat_at).total_seconds())
        return {
            "agent_id": self.agent_id,
            "codename": self.entry.codename,
            "name": self.entry.name,
            "division": self.entry.division.value,
            "role": self.entry.role,
            "room_id": self.entry.default_room,
            "desk_id": self.entry.desk_id,
            "state": self._state.value,
            "enabled": self.enabled,
            "is_critical": self.entry.is_critical,
            "can_be_disabled": self.entry.can_be_disabled,
            "uses_llm": self.entry.uses_llm,
            "model_slot": self.entry.model_slot,
            "current_task_id": self._current_task_id,
            "last_heartbeat_at": self._last_heartbeat_at.isoformat(),
            "heartbeat_age_seconds": round(age_seconds, 3),
            "last_latency_ms": self._last_latency_ms,
            "run_count": self._run_count,
            "error_count": self._error_count,
            "last_error": self._last_error,
        }

    @abstractmethod
    def _execute(self, context: dict[str, Any]) -> dict[str, Any]:
        """Run agent-specific deterministic or LLM-assisted logic and return structured dict."""

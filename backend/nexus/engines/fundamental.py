"""Agent A04 (MACRO) event-driven fundamental and central bank summary engine."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from nexus.engines.economic_calendar import extract_symbol_currencies
from nexus.llm.gateway import NineRouterGateway
from nexus.llm.prompts import build_prompt_messages
from nexus.schemas.common import NexusSchema, utc_now
from nexus.schemas.market import EconomicEvent
from nexus.security.prompt_guard import detect_prompt_injection, sanitize_external_text


class MacroSummaryPayload(NexusSchema):
    """Structured JSON schema returned by the LLM for A04 MACRO synthesis."""

    currency: str
    rate_bias: Literal["HAWKISH", "DOVISH", "NEUTRAL", "UNKNOWN"] = "UNKNOWN"
    inflation_signal: Literal["HEATING", "COOLING", "IN_LINE", "UNKNOWN"] = "UNKNOWN"
    growth_employment_signal: Literal["STRENGTHENING", "WEAKENING", "MIXED", "UNKNOWN"] = "UNKNOWN"
    central_bank_stance: str = ""
    macro_summary: str
    key_drivers: list[str] = Field(default_factory=list)
    evidence_event_ids: list[str] = Field(default_factory=list)
    data_limitations: list[str] = Field(default_factory=list)


class FundamentalSummaryResult(NexusSchema):
    """Honest degraded-aware output envelope produced by ``FundamentalEngine``."""

    agent_id: str = "A04"
    symbol: str
    currencies: list[str] = Field(default_factory=list)
    status: Literal["OK", "DEGRADED", "INSUFFICIENT_DATA"] = "DEGRADED"
    degraded: bool = True
    used_llm: bool = False
    model_id: str | None = None
    prompt_version: str = "v1.0.0"
    events_analyzed: int = Field(default=0, ge=0)
    source_summary: dict[str, int] = Field(default_factory=dict)
    has_synthetic_data: bool = False
    injection_detected: bool = False
    injection_patterns: list[str] = Field(default_factory=list)
    deterministic_metrics: dict[str, Any] = Field(default_factory=dict)
    summary: MacroSummaryPayload | None = None
    error_code: str | None = None
    error_message: str | None = None
    generated_at_utc: datetime = Field(default_factory=utc_now)


def _normalize_event_dict(event: EconomicEvent | dict[str, Any]) -> dict[str, Any]:
    if isinstance(event, EconomicEvent):
        return event.model_dump(mode="json")
    return dict(event)


def _categorize_macro_topic(title: str) -> str:
    lower = title.lower()
    if any(k in lower for k in ("rate", "fomc", "ecb", "boe", "boj", "rba", "rbnz", "boc", "snb", "central bank", "policy")):
        return "rates_policy"
    if any(k in lower for k in ("cpi", "ppi", "pce", "inflation")):
        return "inflation"
    if any(k in lower for k in ("gdp", "growth", "pmi", "retail")):
        return "gdp_activity"
    if any(k in lower for k in ("nfp", "payroll", "unemployment", "employment", "jobs", "claims", "wage")):
        return "employment"
    return "other"


class FundamentalEngine:
    """Event-driven macroeconomic summary engine (Agent ``A04 MACRO``).

    Designed for scheduled or event-driven updates only — never invoked per-tick.
    Honestly reports ``status="DEGRADED"`` when external macro feeds or the LLM gateway
    are unavailable and never fabricates macro figures or policy bias.
    """

    def __init__(
        self,
        llm_gateway: NineRouterGateway | None = None,
        *,
        prompt_id: str = "macro_fundamental_summary",
        quarantine_injected: bool = True,
    ) -> None:
        self._llm_gateway = llm_gateway
        self._prompt_id = prompt_id
        self._quarantine_injected = quarantine_injected

    def _compute_deterministic_metrics(
        self,
        sanitized_events: list[dict[str, Any]],
    ) -> tuple[dict[str, Any], dict[str, int], bool]:
        by_source: dict[str, int] = {}
        by_currency: dict[str, int] = {}
        by_topic: dict[str, int] = {}
        high_impact = 0
        medium_impact = 0
        low_impact = 0
        released = 0
        upcoming = 0
        has_synthetic = False

        for ev in sanitized_events:
            source = str(ev.get("source") or "UNKNOWN")
            by_source[source] = by_source.get(source, 0) + 1
            if "SYNTHETIC" in source.upper():
                has_synthetic = True

            ccy = str(ev.get("currency") or "").upper()
            if ccy:
                by_currency[ccy] = by_currency.get(ccy, 0) + 1

            topic = _categorize_macro_topic(str(ev.get("title") or ""))
            by_topic[topic] = by_topic.get(topic, 0) + 1

            impact = str(ev.get("impact") or "").upper()
            if impact == "HIGH":
                high_impact += 1
            elif impact == "MEDIUM":
                medium_impact += 1
            else:
                low_impact += 1

            if ev.get("actual") not in (None, ""):
                released += 1
            else:
                upcoming += 1

        metrics = {
            "total_events": len(sanitized_events),
            "high_impact_count": high_impact,
            "medium_impact_count": medium_impact,
            "low_impact_count": low_impact,
            "released_count": released,
            "upcoming_count": upcoming,
            "by_currency": by_currency,
            "by_topic": by_topic,
        }
        return metrics, by_source, has_synthetic

    async def summarize(
        self,
        symbol: str,
        events: list[EconomicEvent | dict[str, Any]] | None = None,
        *,
        policy_notes: str = "",
        as_of_utc: datetime | None = None,
        correlation_id: str | None = None,
        task_id: str | None = None,
    ) -> FundamentalSummaryResult:
        """Synthesize macro drivers for ``symbol`` from structured events and policy notes."""
        clean_symbol = sanitize_external_text(symbol, max_length=32).upper()
        currencies = extract_symbol_currencies(clean_symbol)
        currency_set = set(currencies)
        effective_as_of = as_of_utc or utc_now()

        raw_events = list(events or [])
        cleaned_policy = sanitize_external_text(policy_notes, max_length=4000)

        injection_patterns: set[str] = set()
        if cleaned_policy:
            flagged, matched = detect_prompt_injection(cleaned_policy)
            if flagged:
                injection_patterns.update(matched)
                if self._quarantine_injected:
                    cleaned_policy = ""

        sanitized_events: list[dict[str, Any]] = []
        relevant_events_raw: list[dict[str, Any]] = []
        for raw_ev in raw_events:
            ev = _normalize_event_dict(raw_ev)
            ev_ccy = str(ev.get("currency") or "").upper().strip()
            if currency_set and ev_ccy and ev_ccy not in currency_set:
                continue
            relevant_events_raw.append(ev)

            title = sanitize_external_text(str(ev.get("title") or ""), max_length=300)
            source = sanitize_external_text(str(ev.get("source") or "EXTERNAL"), max_length=64)
            flagged, matched = detect_prompt_injection(f"{title}\n{source}")
            if flagged:
                injection_patterns.update(matched)
                if self._quarantine_injected:
                    continue

            sanitized_events.append(
                {
                    "event_id": sanitize_external_text(str(ev.get("event_id") or ""), max_length=64),
                    "timestamp_utc": str(ev.get("timestamp_utc") or ""),
                    "currency": ev_ccy,
                    "title": title,
                    "impact": sanitize_external_text(str(ev.get("impact") or "MEDIUM"), max_length=16).upper(),
                    "forecast": sanitize_external_text(str(ev.get("forecast")), max_length=64) if ev.get("forecast") is not None else None,
                    "previous": sanitize_external_text(str(ev.get("previous")), max_length=64) if ev.get("previous") is not None else None,
                    "actual": sanitize_external_text(str(ev.get("actual")), max_length=64) if ev.get("actual") is not None else None,
                    "source": source,
                }
            )

        metrics, by_source, has_synthetic = self._compute_deterministic_metrics(sanitized_events)
        patterns_list = sorted(injection_patterns)
        injection_detected = bool(patterns_list)

        if not raw_events and not policy_notes.strip():
            return FundamentalSummaryResult(
                symbol=clean_symbol,
                currencies=currencies,
                status="DEGRADED",
                degraded=True,
                events_analyzed=0,
                source_summary={},
                has_synthetic_data=False,
                injection_detected=False,
                injection_patterns=[],
                deterministic_metrics=metrics,
                summary=None,
                error_code="MACRO_FEED_UNAVAILABLE",
                error_message="No macroeconomic events or central bank policy notes were supplied.",
            )

        if not sanitized_events and not cleaned_policy:
            err_code = "MACRO_INPUT_QUARANTINED" if injection_detected else "NO_RELEVANT_MACRO_EVENTS"
            err_msg = (
                "All supplied macro text was quarantined due to prompt injection patterns."
                if injection_detected
                else f"No macroeconomic events matched currencies {currencies or [clean_symbol]}."
            )
            return FundamentalSummaryResult(
                symbol=clean_symbol,
                currencies=currencies,
                status="DEGRADED" if injection_detected else "INSUFFICIENT_DATA",
                degraded=True,
                events_analyzed=0,
                source_summary=by_source,
                has_synthetic_data=has_synthetic,
                injection_detected=injection_detected,
                injection_patterns=patterns_list,
                deterministic_metrics=metrics,
                summary=None,
                error_code=err_code,
                error_message=err_msg,
            )

        if self._llm_gateway is None:
            return FundamentalSummaryResult(
                symbol=clean_symbol,
                currencies=currencies,
                status="DEGRADED",
                degraded=True,
                used_llm=False,
                events_analyzed=len(sanitized_events),
                source_summary=by_source,
                has_synthetic_data=has_synthetic,
                injection_detected=injection_detected,
                injection_patterns=patterns_list,
                deterministic_metrics=metrics,
                summary=None,
                error_code="LLM_GATEWAY_UNAVAILABLE",
                error_message="LLM gateway is not configured; returning factual event counts only.",
            )

        template, messages = build_prompt_messages(
            self._prompt_id,
            context={
                "symbol": clean_symbol,
                "currencies": ",".join(currencies) if currencies else clean_symbol,
                "as_of_utc": effective_as_of.isoformat(),
                "economic_events": json.dumps(sanitized_events, ensure_ascii=False, sort_keys=True),
                "policy_notes": cleaned_policy,
            },
        )

        response = await self._llm_gateway.complete_structured(
            messages,
            MacroSummaryPayload,
            agent_id="A04",
            role_slot=template.llm_role,
            task_id=task_id,
            correlation_id=correlation_id,
            schema_version=template.version,
            temperature=template.default_temperature,
            max_tokens=template.default_max_tokens,
            raise_on_error=False,
        )

        if response.degraded or not isinstance(response.parsed, MacroSummaryPayload):
            return FundamentalSummaryResult(
                symbol=clean_symbol,
                currencies=currencies,
                status="DEGRADED",
                degraded=True,
                used_llm=False,
                model_id=response.model_id or None,
                prompt_version=template.version,
                events_analyzed=len(sanitized_events),
                source_summary=by_source,
                has_synthetic_data=has_synthetic,
                injection_detected=injection_detected,
                injection_patterns=patterns_list,
                deterministic_metrics=metrics,
                summary=None,
                error_code=response.error_code or "LLM_UNAVAILABLE",
                error_message=response.error_message or "LLM unavailable for macro summary.",
            )

        summary: MacroSummaryPayload = response.parsed
        if has_synthetic:
            note = "Includes SYNTHETIC_SEED_DATA events; not live economic releases."
            if note not in summary.data_limitations:
                summary = summary.model_copy(
                    update={"data_limitations": [*summary.data_limitations, note]}
                )

        return FundamentalSummaryResult(
            symbol=clean_symbol,
            currencies=currencies,
            status="OK",
            degraded=False,
            used_llm=True,
            model_id=response.model_id or None,
            prompt_version=template.version,
            events_analyzed=len(sanitized_events),
            source_summary=by_source,
            has_synthetic_data=has_synthetic,
            injection_detected=injection_detected,
            injection_patterns=patterns_list,
            deterministic_metrics=metrics,
            summary=summary,
            error_code=None,
            error_message=None,
        )

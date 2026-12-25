"""Agent A05 (PULSE) event-driven news sentiment and risk-regime classification engine."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from nexus.llm.gateway import NineRouterGateway
from nexus.llm.prompts import build_prompt_messages
from nexus.schemas.common import NexusSchema, utc_now
from nexus.security.prompt_guard import detect_prompt_injection, sanitize_external_text


class NewsHeadline(NexusSchema):
    """Structured untrusted news item supplied to ``SentimentEngine``."""

    headline_id: str
    title: str
    source: str = "external"
    summary: str = ""
    published_at_utc: datetime | None = None
    symbols: list[str] = Field(default_factory=list)


class SentimentClassificationPayload(NexusSchema):
    """Structured JSON schema returned by the LLM for A05 PULSE sentiment assessment."""

    symbol: str
    sentiment_label: Literal["BULLISH", "BEARISH", "NEUTRAL", "MIXED", "UNCERTAIN"] = "UNCERTAIN"
    risk_regime: Literal["RISK_ON", "RISK_OFF", "NEUTRAL", "UNKNOWN"] = "UNKNOWN"
    sentiment_score: float = Field(ge=-1.0, le=1.0)
    headline_count: int = Field(default=0, ge=0)
    rationale: str
    key_themes: list[str] = Field(default_factory=list)
    evidence_headline_ids: list[str] = Field(default_factory=list)
    data_limitations: list[str] = Field(default_factory=list)


class SentimentAssessmentResult(NexusSchema):
    """Honest degraded-aware output envelope produced by ``SentimentEngine``."""

    agent_id: str = "A05"
    symbol: str
    status: Literal["OK", "DEGRADED", "INSUFFICIENT_DATA"] = "DEGRADED"
    degraded: bool = True
    used_llm: bool = False
    model_id: str | None = None
    prompt_version: str = "v1.0.0"
    headlines_analyzed: int = Field(default=0, ge=0)
    quarantined_headlines: int = Field(default=0, ge=0)
    injection_detected: bool = False
    injection_patterns: list[str] = Field(default_factory=list)
    flagged_headline_ids: list[str] = Field(default_factory=list)
    assessment: SentimentClassificationPayload | None = None
    error_code: str | None = None
    error_message: str | None = None
    generated_at_utc: datetime = Field(default_factory=utc_now)


def _normalize_headline(item: NewsHeadline | dict[str, Any], index: int) -> dict[str, Any]:
    if isinstance(item, NewsHeadline):
        return item.model_dump(mode="json")
    raw = dict(item)
    if not raw.get("headline_id"):
        raw["headline_id"] = f"hl-{index + 1}"
    return raw


class SentimentEngine:
    """Event-driven sentiment and risk-on/risk-off engine (Agent ``A05 PULSE``).

    Strictly event-driven / scheduled — NEVER call per-tick.
    Scans every external headline with ``detect_prompt_injection``, frames content with
    ``wrap_untrusted_data``, and honestly returns ``status="DEGRADED"`` when news feeds
    or the LLM gateway are unavailable (never fabricates sentiment scores).
    """

    def __init__(
        self,
        llm_gateway: NineRouterGateway | None = None,
        *,
        prompt_id: str = "pulse_sentiment_classification",
        quarantine_injected: bool = True,
    ) -> None:
        self._llm_gateway = llm_gateway
        self._prompt_id = prompt_id
        self._quarantine_injected = quarantine_injected

    async def assess(
        self,
        symbol: str,
        headlines: list[NewsHeadline | dict[str, Any]] | None = None,
        *,
        correlation_id: str | None = None,
        task_id: str | None = None,
    ) -> SentimentAssessmentResult:
        """Assess currency-pair sentiment and risk regime from untrusted news headlines."""
        clean_symbol = sanitize_external_text(symbol, max_length=32).upper()
        raw_items = list(headlines or [])

        if not raw_items:
            return SentimentAssessmentResult(
                symbol=clean_symbol,
                status="DEGRADED",
                degraded=True,
                headlines_analyzed=0,
                quarantined_headlines=0,
                assessment=None,
                error_code="NEWS_FEED_UNAVAILABLE",
                error_message="No news headlines were provided for sentiment classification.",
            )

        sanitized_items: list[dict[str, Any]] = []
        flagged_ids: list[str] = []
        matched_patterns: set[str] = set()
        quarantined = 0

        for idx, item in enumerate(raw_items):
            data = _normalize_headline(item, idx)
            hid = sanitize_external_text(str(data.get("headline_id") or f"hl-{idx + 1}"), max_length=64)
            title = sanitize_external_text(str(data.get("title") or ""), max_length=400)
            summary = sanitize_external_text(str(data.get("summary") or ""), max_length=1200)
            source = sanitize_external_text(str(data.get("source") or "external"), max_length=64)

            combined = f"{source}\n{title}\n{summary}"
            flagged, patterns = detect_prompt_injection(combined)
            if flagged:
                flagged_ids.append(hid)
                matched_patterns.update(patterns)
                if self._quarantine_injected:
                    quarantined += 1
                    continue

            if not title and not summary:
                continue

            sanitized_items.append(
                {
                    "headline_id": hid,
                    "source": source,
                    "title": title,
                    "summary": summary,
                    "published_at_utc": str(data.get("published_at_utc") or ""),
                }
            )

        patterns_list = sorted(matched_patterns)
        injection_detected = bool(flagged_ids)

        if not sanitized_items:
            if injection_detected:
                return SentimentAssessmentResult(
                    symbol=clean_symbol,
                    status="DEGRADED",
                    degraded=True,
                    headlines_analyzed=0,
                    quarantined_headlines=quarantined,
                    injection_detected=True,
                    injection_patterns=patterns_list,
                    flagged_headline_ids=flagged_ids,
                    assessment=None,
                    error_code="ALL_HEADLINES_QUARANTINED",
                    error_message="All supplied headlines were quarantined due to prompt injection patterns.",
                )
            return SentimentAssessmentResult(
                symbol=clean_symbol,
                status="INSUFFICIENT_DATA",
                degraded=True,
                headlines_analyzed=0,
                quarantined_headlines=quarantined,
                injection_detected=False,
                injection_patterns=[],
                flagged_headline_ids=[],
                assessment=None,
                error_code="EMPTY_HEADLINES",
                error_message="Supplied headlines contained no usable text content.",
            )

        if self._llm_gateway is None:
            return SentimentAssessmentResult(
                symbol=clean_symbol,
                status="DEGRADED",
                degraded=True,
                used_llm=False,
                headlines_analyzed=len(sanitized_items),
                quarantined_headlines=quarantined,
                injection_detected=injection_detected,
                injection_patterns=patterns_list,
                flagged_headline_ids=flagged_ids,
                assessment=None,
                error_code="LLM_GATEWAY_UNAVAILABLE",
                error_message="LLM gateway is not configured; cannot classify sentiment honestly.",
            )

        template, messages = build_prompt_messages(
            self._prompt_id,
            context={
                "symbol": clean_symbol,
                "headline_count": len(sanitized_items),
                "headlines": json.dumps(sanitized_items, ensure_ascii=False, sort_keys=True),
            },
        )

        response = await self._llm_gateway.complete_structured(
            messages,
            SentimentClassificationPayload,
            agent_id="A05",
            role_slot=template.llm_role,
            task_id=task_id,
            correlation_id=correlation_id,
            schema_version=template.version,
            temperature=template.default_temperature,
            max_tokens=template.default_max_tokens,
            raise_on_error=False,
        )

        if response.degraded or not isinstance(response.parsed, SentimentClassificationPayload):
            return SentimentAssessmentResult(
                symbol=clean_symbol,
                status="DEGRADED",
                degraded=True,
                used_llm=False,
                model_id=response.model_id or None,
                prompt_version=template.version,
                headlines_analyzed=len(sanitized_items),
                quarantined_headlines=quarantined,
                injection_detected=injection_detected,
                injection_patterns=patterns_list,
                flagged_headline_ids=flagged_ids,
                assessment=None,
                error_code=response.error_code or "LLM_UNAVAILABLE",
                error_message=response.error_message or "LLM unavailable for sentiment assessment.",
            )

        assessment: SentimentClassificationPayload = response.parsed
        if quarantined > 0:
            note = f"{quarantined} headline(s) quarantined due to detected prompt injection patterns."
            if note not in assessment.data_limitations:
                assessment = assessment.model_copy(
                    update={"data_limitations": [*assessment.data_limitations, note]}
                )

        return SentimentAssessmentResult(
            symbol=clean_symbol,
            status="OK",
            degraded=False,
            used_llm=True,
            model_id=response.model_id or None,
            prompt_version=template.version,
            headlines_analyzed=len(sanitized_items),
            quarantined_headlines=quarantined,
            injection_detected=injection_detected,
            injection_patterns=patterns_list,
            flagged_headline_ids=flagged_ids,
            assessment=assessment,
            error_code=None,
            error_message=None,
        )

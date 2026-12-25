# ADR-002: NineRouter OpenAI-Compatible LLM Gateway

- **Status:** Accepted
- **Date:** 2026-12-25
- **Scope:** LLM integration (`backend/nexus/llm/*`, `.env.example`)

## Context

NEXUS uses LLMs for orchestration assistance, market-regime/news synthesis, strategy hypothesis explanation, and post-trade journaling across 30 logical agents. Hard-coding vendor SDKs (OpenAI, Anthropic, Google, local Ollama) into individual agents fragments key management, cost accounting, retry logic, and fallback routing. The operator standardizes local model routing through **NineRouter** at `http://127.0.0.1:20128/v1`.

## Decision

Route **all** LLM traffic through a single OpenAI-compatible gateway module targeting `LLM_BASE_URL` (default `http://127.0.0.1:20128/v1`) with:
- Tiered role variables: `LLM_DEFAULT_MODEL`, `LLM_ORCHESTRATOR_MODEL`, `LLM_REASONING_MODEL`, `LLM_FAST_MODEL`, `LLM_SENTIMENT_MODEL`, `LLM_EVALUATION_MODEL`, `LLM_FALLBACK_MODEL`.
- Operational guardrails: `LLM_TIMEOUT_SECONDS=60`, `LLM_MAX_RETRIES=2`, `LLM_MAX_CONCURRENCY=3`, `LLM_DAILY_BUDGET_USD`, and `LLM_ENABLED` kill flag.
- Security controls: Fernet-encrypted API key storage, recursive secret redaction before writing `llm_requests` / `audit_logs`, and untrusted-data framing via `security/prompt_guard.py`.
- Event-driven invocation only (bar closes, user requests, scheduled summaries — **never** per-tick).

## Alternatives Considered

- **Direct per-provider SDKs inside agents:** Rejected. Duplicates retries, timeouts, secret handling, and token tracking across 30 agents.
- **Unbounded concurrent LLM calls / per-tick invocation:** Rejected. Exhausts rate limits, spikes latency/cost, and introduces non-deterministic execution timing.

## Consequences

- **Positive:** One place to swap models, enforce budgets, apply fallback models, redact logs, and stub cleanly with a local mock HTTP server in CI/Linux VM where NineRouter is not running.
- **Negative:** Adds a local loopback service dependency (`http://127.0.0.1:20128/v1`) for live AI features. When unreachable, agents degrade cleanly (`system.degraded` / `DEGRADED`) without blocking `AEGIS`, `RADAR`, or emergency close paths.

## Verification

- Automated tests run against a local mock OpenAI-compatible HTTP server confirming tier routing, concurrency cap (`<= 3`), retry/fallback behavior, timeout handling, budget halt, and secret redaction in `llm_requests` and `llm_usage`.
- Live NineRouter verification remains gated as external dependency `EXT-02` in `PROJECT_STATUS.md` until tested against a running NineRouter service.

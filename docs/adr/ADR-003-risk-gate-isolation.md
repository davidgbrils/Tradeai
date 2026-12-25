# ADR-003: Isolated Deterministic Risk Gate (`AEGIS`)

- **Status:** Accepted
- **Date:** 2026-12-25
- **Scope:** Risk management & execution safety (`backend/nexus/risk/*`, `execution/*`, `risk_decisions`)

## Context

NEXUS operates on small starting capital (default `$15.00`) and integrates probabilistic LLMs for analysis and synthesis. Allowing an LLM, workflow graph, or frontend control to size positions freely, skip stop losses, or place orders directly creates catastrophic drawdown and prompt-injection exposure.

## Decision

Isolate **`AEGIS`** as a pure, **deterministic, veto-only Python risk gate** positioned strictly between `TradeProposal` generation and `STRIKE` order execution:
1. Zero LLM dependencies, zero external network calls, and zero prompt interpretation inside the risk evaluation path.
2. Enforces non-bypassable numeric limits sourced from validated backend config (defaults: `0.5%` risk/trade, `1.0%` hard cap, `2.0%` daily loss halt, `5.0%` weekly loss halt, `10.0%` max drawdown halt, `1` simultaneous position, `3` new trades/day, minimum `2.0` net RR after estimated costs).
3. Enforces hard server-side mode locks (`CENT` and `STANDARD` rejected unconditionally unless explicitly unlocked outside agent/LLM control).
4. Requires explicit, valid stop-loss and take-profit prices satisfying broker `stops_level` rules and writes every decision (approved or rejected with check breakdown) immutably to `risk_decisions`.
5. Execution engine accepts orders **only** when accompanied by a signed/linked `RiskDecision` with `approved=True` matching the proposal ID, symbol, side, and mode.

## Alternatives Considered

- **Prompt-based risk checks via an LLM "Risk Agent":** Rejected. Non-deterministic, susceptible to hallucination, latency spikes, and indirect prompt injection from market news/events.
- **UI-only validation:** Rejected. Trivial to bypass via API calls, bugs, or automated loops.

## Consequences

- **Positive:** Bounded downside per trade and per period; immune to prompt injection or LLM outages; complete audit trail of every veto and approval; verifiable mathematically with unit and property-based tests.
- **Negative:** Conservative defaults reject marginal setups and may hold zero positions during volatile or high-spread sessions. That is an intentional capital-preservation trade-off.

## Verification

- Deterministic unit tests and Hypothesis property tests verifying `risk_amount_usd <= balance * hard_limit_pct` across arbitrary symbol specs, lot steps, and extreme inputs.
- Integration test confirming `STRIKE` rejects any `OrderRequest` lacking an approved `risk_decisions` record, and confirms `CENT`/`STANDARD` mode orders return hard rejection (`risk.rejected` / HTTP `403`).
- Protection check confirming `RADAR` raises `protection.failed` if a broker fill lacks SL/TP.

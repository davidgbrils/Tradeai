# ADR-001: Modular Monolith Architecture

- **Status:** Accepted
- **Date:** 2026-12-25
- **Scope:** Overall system topology (`backend/nexus/*`, `frontend/src/*`)

## Context

NEXUS is a single-operator AI quantitative trading terminal intended to run locally on a Windows laptop alongside MetaTrader 5 and NineRouter, and later migrate to a single Windows VPS. The platform coordinates multiple subsystems — REST/WebSocket API, durable `EventBus`, `ATLAS` LangGraph orchestrator, 30 logical runtime agents, isolated deterministic risk gate, execution/broker adapters, backtesting/ML labs, and a PixiJS Virtual Office — on modest hardware (4 vCPUs / 15 GiB RAM in Linux dev VM; no GPU).

## Decision

Build NEXUS as an **event-driven modular monolith** with two local processes:
1. **Backend (`backend/nexus/`):** Single FastAPI Python 3.12+ process organized into strict internal modules (`config`, `schemas`, `db`, `security`, `core`, and planned Waves 1–5 packages: `data`, `risk`, `brokers`, `execution`, `llm`, `agents`, `quant`, `ml`, `api`).
2. **Frontend (`frontend/src/`):** Single Next.js / TypeScript app bound to `127.0.0.1:3000`, communicating exclusively via REST (`/api/v1/*`) and WebSocket (`/ws/events`).

Modules interact via shared Pydantic v2 schemas and the typed `EventBus` (`EventEnvelope`), never by bypassing subsystem boundaries.

## Alternatives Considered

- **Microservices (Docker Compose / Kubernetes per agent division):** Rejected. Adds IPC serialization overhead, distributed tracing complexity, multi-container Windows/MT5 IPC friction (MT5 is Windows-native), and excess RAM overhead for a single-user deployment.
- **Pure scripts / monolithic notebook:** Rejected. Cannot enforce deterministic risk isolation, auditability, typed event replay, or clean UI decoupling.

## Consequences

- **Positive:** Simple local startup and debugging; single atomic Alembic migration history; low memory footprint; straightforward migration from Windows laptop to Windows VPS; clear seam for future process extraction if scale ever demands it.
- **Negative:** A fatal process crash halts backend subsystems together (mitigated by clean process supervision, persistent SQLite WAL state, idempotent order keys, and broker-side SL/TP protection). CPU-heavy backtests or ML training must run asynchronously in worker threads/executors to avoid starving the FastAPI event loop.

## Verification

- Clean package boundary enforcement (`nexus.schemas` has zero API/UI imports; `nexus.risk` has zero LLM imports).
- Single-host startup binds strictly to `127.0.0.1:8000` (API) and `127.0.0.1:3000` (UI).
- End-to-end Wave 0–8 tests execute inside the single backend process without external message brokers.

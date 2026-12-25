# ADR-005: Decoupled PixiJS Virtual Office HQ

- **Status:** Accepted
- **Date:** 2026-12-25
- **Scope:** Virtual Office visualization (`frontend/src/components/office/*`, `store/officeStore.ts`, `office_*` tables)

## Context

NEXUS includes an interactive Virtual Office HQ visualizing `ATLAS` and 30 specialized agent slots working across 6 divisions in real time and via replay. Rendering animated sprites in a browser can be CPU/GPU-intensive (especially on laptops or headless Linux VMs with no GPU) and risks coupling cosmetic UI state to critical trading telemetry or misleading the operator with fake "busy" animations when the backend drops.

## Decision

Strictly **decouple** the PixiJS Virtual Office from the trading engine and backend runtime:
1. **Read-Only Event Consumer:** The Virtual Office reads initial state from a REST snapshot and subscribes solely to `/ws/events` (`EventEnvelope`) — it has zero write path to execution, risk, or agent orchestration.
2. **No Fabricated Liveness:** On WebSocket disconnect, `officeStore.connectionState` flips strictly to `DISCONNECTED`, halting live status illusions. Every sprite state maps directly to one of the 19 canonical backend `AgentState` values.
3. **Monotonic Sequence & Dedup:** `officeStore` tracks `lastSequence` and bounded `seenEventIds` to handle reconnects cleanly without duplicate animations.
4. **Deterministic Replay & Layout Persistence:** Layouts, character slots, asset hashes, and compact animation timelines live in dedicated SQLite tables (`office_layouts`, `character_configurations`, `asset_manifest`, `office_event_replay`) so replay scrubs reflect persisted events verbatim.
5. **Graceful Low-Performance Toggle:** Users (and automated tests) can disable the PixiJS canvas via `officeCanvasEnabled` / `lowPerformanceMode` with zero impact on trading routes, WebSocket ingestion, or alerts.

## Alternatives Considered

- **Simulated idle/busy loop in frontend:** Rejected. Directly violates operational truthfulness — operators must immediately trust whether agents are genuinely `WORKING`, `BLOCKED`, `DEGRADED`, or `OFFLINE`.
- **Embedding Virtual Office state inside backend agent loop:** Rejected. Couples 60 FPS frame timing and rendering crashes to trading execution latency.

## Consequences

- **Positive:** Zero latency or failure blast radius from UI graphics to trading/risk; runs acceptably on CPU-only hardware via Low-Performance mode; faithful replay auditability of past trading cycles.
- **Negative:** Requires maintaining explicit schema synchronization between the 19 `AgentState` / 31 `EventType` backend enums and frontend Zod/TypeScript types (`officeStore.ts`).

## Verification

- Unit test verifying `officeStore` sets `DISCONNECTED` immediately on socket drop and deduplicates replayed `event_id` values.
- Confirm disabling the office canvas keeps `/terminal`, `/risk`, and WebSocket event streams fully operational.
- E2E Playwright check on GPU-less Ubuntu VM (`/usr/bin/google-chrome`) confirming no uncaught canvas errors or console leaks.

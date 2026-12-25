# PROJECT_STATUS.md — NEXUS AI Quantitative Trading Terminal

> **Living Status Tracker** — Last Updated: `2026-12-25` (Wave 0 Foundation Initialized)
> **Repository Root:** `/home/antigravity/davidgbrils/Tradeai`
> **Safety Posture:** `BACKTEST` active; `DEMO` broker-gated; `CENT` and `STANDARD` hard-locked.

---

## 1. Environment Snapshot (Verified)

Facts captured verbatim from the active Wave 0 execution host:

| Component | Verified Value |
| --- | --- |
| **OS** | Ubuntu 24.04.5 LTS (`x86_64`), Linux 6.18.65 |
| **Compute** | 4 vCPUs, 15 GiB RAM, 85 GiB free disk, no GPU |
| **Python** | Python 3.12.16 (`uv` at `/opt/pipx/bin/uv`) |
| **Node.js / Package Managers** | Node.js v22.23.5, npm 12.2.2, pnpm 12.21.0 |
| **VCS / Browser** | Git 2.56.1, `/usr/bin/google-chrome` |
| **Registries** | PyPI & npm registries reachable |
| **MetaTrader 5** | NOT installed on Linux VM (Windows-only terminal & `MetaTrader5` wheel). Windows-ready adapter planned/implemented; live verification requires Windows host with MT5 terminal & demo account. |
| **NineRouter (`http://127.0.0.1:20128/v1`)** | NOT reachable on VM. OpenAI-compatible gateway planned/implemented & tested via local mock server; live verification requires running NineRouter service. |
| **Native Antigravity Swarm** | Available and active (`wave-0` started) |

---

## 2. Dependency Graph (Waves 0–10)

```mermaid
flowchart TD
    W0["Wave 0: Foundation (Backend, Frontend, Docs)"]
    W1["Wave 1: Data & Storage Layer (Market Data, Parquet, Seeds)"]
    W2["Wave 2: Risk Gate & Broker Adapters (AEGIS, MT5, Paper)"]
    W3["Wave 3: LLM Gateway & Agent Runtime (NineRouter, ATLAS, 30 Agents)"]
    W4["Wave 4: Quant Engine (Strategies, Backtest, Walk-Forward, ML)"]
    W5["Wave 5: FastAPI REST & WebSocket API Layer"]
    W6["Wave 6: Frontend Terminal & Lab Pages (28 Routes)"]
    W7["Wave 7: PixiJS Virtual Office HQ & Replay"]
    W8["Wave 8: Integration, E2E & Adversarial QA"]
    W9["Wave 9: Security Audit & Performance Hardening"]
    W10["Wave 10: Release Packaging & Windows Handover"]

    W0 --> W1
    W0 --> W2
    W0 --> W3
    W1 --> W4
    W2 --> W4
    W2 --> W5
    W3 --> W5
    W4 --> W5
    W0 --> W6
    W5 --> W6
    W5 --> W7
    W6 --> W7
    W6 --> W8
    W7 --> W8
    W8 --> W9
    W9 --> W10
```

---

## 3. Wave 0–10 Task Board

| Task ID | Wave | Owner Role | Scope | Status | Acceptance Criteria |
| --- | --- | --- | --- | --- | --- |
| `W0-BE` | Wave 0 | `foundation-backend` | `.gitignore`, `.env.example`, `backend/pyproject.toml`, `uv.lock`, `config.py`, Pydantic v2 `schemas/` (19 `AgentState`, 31 `EventType`), SQLAlchemy 2.0 `db/models.py` (33 tables), Alembic `0001_initial_nexus_schema.py`, DuckDB/Parquet store, `security/`, `core/` (`EventBus`, scheduler, audit, notifications, QA engine) | In Progress | `uv sync`, `alembic upgrade head`, 33 SQLite tables verified, clean imports of `nexus.{config,schemas,db,security,core}` |
| `W0-FE` | Wave 0 | `foundation-frontend` | `frontend/` Next.js + TS + Tailwind v4 + shadcn-style UI primitives, `globals.css` dark quant palette, `layout.tsx`, `lib/{utils,types,api,ws,nav}.ts` (28 routes), `store/{systemStore,officeStore}.ts` (31 slots), `components/layout/*`, `FirstRunWizard.tsx`, Vitest & Playwright configs | In Progress | `pnpm install` + `pnpm tsc --noEmit` exits 0 with zero TypeScript errors |
| `W0-DOC` | Wave 0 | `docs-foundation` | `PROJECT_STATUS.md`, `ARCHITECTURE.md`, `docs/DATABASE_SCHEMA.md`, `docs/adr/ADR-001`..`ADR-006` | Complete | All 9 files exist, non-empty, valid Markdown/Mermaid syntax, zero HTML tags in Mermaid labels |
| `W1-DATA` | Wave 1 | Data Engineering | Synthetic seed generator (labeled `SYNTHETIC_SEED_DATA`), CSV/Parquet importer, DuckDB OHLCV/tick query layer, session/economic calendar store, market snapshot builder | Planned | Idempotent ingestion, DuckDB query tests pass, no synthetic data mislabeled as `BROKER_LIVE` or `BROKER_HISTORICAL` |
| `W2-RISK` | Wave 2 | Risk & Execution | Deterministic `AEGIS` Risk Gate (isolated module, veto-only, $15 default capital, 0.5% risk/trade, 1.0% hard cap, daily/weekly/DD halts, min 2.0 net RR, max 1 open position, max 3 trades/day), circuit breakers, emergency kill switch | Planned | 100% deterministic unit tests + Hypothesis property tests; zero bypass paths from LLM or UI |
| `W2-BRK` | Wave 2 | Broker Adapters | Paper/Backtest simulator adapter, MT5 Windows-ready adapter (`sys_platform == "win32"` guarded), mode locks (`CENT` & `STANDARD` disabled by default), SL/TP protection verification | Planned | Paper adapter fills/SL/TP/costs verified; MT5 gracefully reports `UNAVAILABLE` on Linux VM |
| `W3-LLM` | Wave 3 | LLM Platform | NineRouter OpenAI-compatible gateway (`http://127.0.0.1:20128/v1`), model tier routing (`orchestrator`, `reasoning`, `fast`, `sentiment`, `evaluation`, `fallback`), concurrency cap (3), retries, daily budget guard, prompt-injection guard, `llm_requests`/`llm_usage` logging | Planned | Verified against local mock OpenAI-compatible server; secrets redacted; rate limits & fallback verified |
| `W3-AGT` | Wave 3 | Agent Orchestration | `ATLAS` LangGraph Supervisor + 30 logical runtime agents across 6 divisions, event-driven pipeline (`SCOUT` -> `VECTOR`/`GHOST`/`PHANTOM` -> `FUSION` -> `AEGIS` -> `STRIKE` -> `RADAR` -> `SCRIBE`/`METRIC`), workflow DAG validator & runner | Planned | Full mocked cycle runs end-to-end; `AEGIS` veto halts execution; every transition emits `EventEnvelope` |
| `W4-QNT` | Wave 4 | Quant & ML Labs | Zero-lookahead vectorized/event-driven backtest engine, spread/slippage/commission modeling, baseline & experimental strategies, walk-forward & Monte Carlo analysis, scikit-learn/XGBoost training & drift detection | Planned | Zero-lookahead shift-invariance tests pass; reproducible seeded backtest artifacts persisted |
| `W5-API` | Wave 5 | Backend API | FastAPI REST `/api/v1/*` endpoints (auth-guarded mutations, rate-limited), WebSocket `/ws/events` with replay-from-sequence & heartbeat, health & diagnostics endpoints, OpenAPI schema | Planned | API contract & auth tests pass; WS reconnect/replay preserves monotonic `sequence_number` |
| `W6-UI` | Wave 6 | Frontend Terminal | All 28 Next.js routes across Terminal, Virtual HQ & AI, Quant & Labs, Risk & Ops, and System; Lightweight Charts trading terminal; React Flow workflow editor; Recharts analytics; live WS hydration | Planned | `pnpm build` passes; zero hydration/console errors; all 28 routes render with empty/loading/error states |
| `W7-OFF` | Wave 7 | Virtual Office HQ | PixiJS 2D/2.5D virtual office canvas decoupled from trading engine, 31 character slots, room/layout persistence (`office_layouts`, `character_configurations`, `asset_manifest`), `office_event_replay` scrubber, strict `DISCONNECTED` state on WS drop | Planned | Office never fakes `ACTIVE` on WS disconnect; low-performance toggle disables canvas cleanly; replay matches persisted sequence |
| `W8-QA` | Wave 8 | QA & Integration | Backend pytest suite, frontend Vitest unit tests, Playwright headless Chrome E2E (`/usr/bin/google-chrome`), chaos/fault-injection (NineRouter timeout, WS drop, DB busy, risk veto) | Planned | All unit/integration/E2E tests pass with recorded command outputs in Section 5 |
| `W9-SEC` | Wave 9 | Security & Perf | Auth & Fernet secret-store audit, prompt-injection regression tests, CORS/host binding (`127.0.0.1`), SQLite WAL & DuckDB concurrency stress check, bundle & memory profiling | Planned | Zero leaked secrets in logs/DB/API; all mutations reject unauthenticated requests |
| `W10-REL` | Wave 10 | Release Engineering | Windows launcher scripts (`PowerShell`/batch setup), MT5 verification runbook, NineRouter startup guide, VPS migration checklist, final `PROJECT_STATUS.md` sign-off | Planned | Clean Windows setup checklist verified; release docs match actual build & test artifacts |

---

## 4. Blockers & External Dependencies

| ID | Dependency / Blocker | Impact | Mitigation in VM | Exit Criteria |
| --- | --- | --- | --- | --- |
| `EXT-01` | **MetaTrader 5 Windows Terminal & `MetaTrader5` Python wheel** | Cannot execute live/demo MT5 IPC calls or verify broker symbol specs on Ubuntu Linux. | Guarded conditional dependency (`MetaTrader5; sys_platform == "win32"`), clean broker interface, full paper/backtest simulator adapter. | Run MT5 smoke test & demo order protection verification on Windows host with MT5 terminal + demo account. |
| `EXT-02` | **NineRouter Service (`http://127.0.0.1:20128/v1`)** | Live LLM completions, token billing, and provider-side model discovery cannot be verified on VM. | OpenAI-compatible client configured for NineRouter URL; tested deterministically against local mock HTTP server; `LLM_ENABLED=false` safe fallback supported. | Run live prompt, fallback, latency, and token accounting check against running NineRouter service. |
| `EXT-03` | **Real Broker Historical Market Data** | Strategy calibration, out-of-sample validation, and realistic spread modeling cannot rely on synthetic bars. | Synthetic fixture generator explicitly tagged `SYNTHETIC_SEED_DATA`; CSV/Parquet importer ready for broker exports. | Import verified `BROKER_HISTORICAL` OHLCV/tick exports into DuckDB/Parquet and re-run baseline walk-forward validation. |
| `EXT-04` | **No GPU on Dev VM** | CPU-only training/inference for ML models (`scikit-learn`, `xgboost`) and headless browser rendering. | Keep feature pipelines compact, limit XGBoost tree depth/threads appropriately, enable Low-Performance toggle in Virtual Office. | Confirm acceptable training latency and Playwright frame stability on 4 vCPUs / 15 GiB RAM. |

---

## 5. Actual Test Results

Wave 0 backend/frontend verification is still pending; documentation validation passed. Results will be recorded verbatim here after each wave finishes.

| Wave | Suite / Command | Status | Result Summary | Timestamp (UTC) |
| --- | --- | --- | --- | --- |
| Wave 0 | `backend`: `uv sync && uv run alembic upgrade head` + 33-table check | Pending | Awaiting `foundation-backend` verification run | — |
| Wave 0 | `backend`: module import smoke test | Pending | Awaiting `foundation-backend` verification run | — |
| Wave 0 | `frontend`: `pnpm tsc --noEmit` | Pending | Awaiting `foundation-frontend` verification run | — |
| Wave 0 | `docs`: Markdown/Mermaid structural validation | Pass | 9/9 files non-empty, 33/33 tables documented, 14/14 verified env facts present, 5 Mermaid diagrams valid (balanced blocks, no HTML tags, special chars quoted) | `2026-12-25T13:47:51Z` |
| Waves 1–10 | Unit / Integration / Zero-Lookahead / E2E / Security | Not Started | Blocked on Wave 0 completion | — |

---

## 6. Next Actions

1. Complete and verify Wave 0 deliverables from `foundation-backend` (33 SQLite tables migrated, core/security/schemas importable) and `foundation-frontend` (`pnpm tsc --noEmit` clean).
2. Record exact Wave 0 verification outputs in Section 5 (`Actual Test Results`) and commit clean Wave 0 baseline.
3. Kick off parallel Wave 1 (`W1-DATA`), Wave 2 (`W2-RISK`, `W2-BRK`), and Wave 3 (`W3-LLM`, `W3-AGT`) workers against locked Wave 0 Pydantic/TS/DB contracts.
4. Keep `CENT` and `STANDARD` account modes hard-locked until `EXT-01` (MT5 Windows demo), `EXT-02` (NineRouter live), and `EXT-03` (real broker history) pass documented acceptance gates.

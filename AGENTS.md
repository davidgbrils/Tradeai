# AGENTS.md — Contributor & AI Coding Agent Guardrails

This document defines mandatory invariants, repository boundaries, and verification commands for human developers and AI coding agents working inside `/home/antigravity/davidgbrils/Tradeai`.

---

## 1. Non-Negotiable Safety Invariants

Never violate or weaken these rules under any circumstance:

1. **Zero Risk-Gate Bypass:** Every trade proposal MUST pass deterministic `C01_AEGIS` (`backend/nexus/engines/risk.py`, 18 checks) and carry a valid HMAC-signed `RiskDecision` token verified by the 2-arg `_verify_risk_decision_token(decision, proposal)` binding in `backend/nexus/agents/atlas.py`.
2. **`order_send` Isolation:** Broker order submission (`order_send`) is permitted **only** inside:
   - `backend/nexus/brokers/base.py` (abstract contract)
   - `backend/nexus/brokers/mt5_adapter.py` (guarded by `ModeGuard`)
   - `backend/nexus/brokers/simulated.py` (simulated/backtest broker)
   - `backend/nexus/engines/execution.py` (`D01_STRIKE`, 11 pre-flight checks)
   - `backend/nexus/engines/backtest.py` (simulated-only backtest loop)
   - **FORBIDDEN** in `agents/atlas.py`, `agents/chat.py`, `llm/*`, `engines/office_events.py`, workflow nodes, or frontend code.
3. **Default Live Mode Locks:** Keep `ALLOW_LIVE_CENT: bool = False` and `ALLOW_LIVE_STANDARD: bool = False` in `backend/nexus/config.py`. Do not auto-unlock, bypass `ModeGuard`, or treat ticker/currency labels (e.g., `USC`) as proof of cent contract specs.
4. **Critical Non-Disableable Agents (5):** `M00_ATLAS`, `C01_AEGIS`, `D01_STRIKE`, `D02_RADAR`, `E04_ARGUS` MUST always remain enabled (`can_be_disabled == False`).
5. **Selective LLM Only (5 Agents):** Only `M00_ATLAS`, `A04_MACRO`, `A05_PULSE`, `E02_METRIC`, and `E03_SCRIBE` may invoke the LLM gateway. All other 26 agents are deterministic/observer.
6. **Auth on All Mutations:** Every `POST`/`PUT`/`PATCH`/`DELETE` FastAPI route (**62/62**) MUST declare `Depends(require_auth)`. Keep default host binding at `127.0.0.1` and strict localhost CORS (`http://127.0.0.1:3000,http://localhost:3000`).
7. **Zero Arbitrary Code Execution:** Never introduce `eval()`, `exec()`, `subprocess`, `os.system()`, `os.popen()`, `pickle.load()`, or `yaml.load()`. Keep workflow blocklist guards (`CODE_INJECTION_BLOCKED`, `RISK_GATE_BYPASS`, `CYCLE_DETECTED`) intact.
8. **Zero Lookahead Bias:** Indicators, ICT/SMC detections (`SECTION_14_CONCEPTS`), strategies, and ML features MUST remain strictly causal (prefix-invariant on closed bars).
9. **Honest Data & State Labeling:** Never label `SYNTHETIC_SEED_DATA` as `BROKER_LIVE` or `BROKER_HISTORICAL`. Never fake `ACTIVE` agent statuses in `/office` when WebSocket is `DISCONNECTED`. Never commit `.env`, `.api_token`, `.nexus.key`, or `secrets.enc`.

---

## 2. Repository Map

```text
Tradeai/
├── backend/
│   ├── alembic/                 # Migration 0001_initial_nexus_schema.py (33 app tables, 52 explicit indexes)
│   ├── data/market/             # 24 SYNTHETIC_SEED_DATA Parquet files + SEED_METADATA.json + 14 events
│   ├── nexus/
│   │   ├── agents/              # roster.py (31 agents), atlas.py, workflow_engine.py, chat.py
│   │   ├── api/routes/          # 12 route modules (133 HTTP ops) + ws.py (2 WS endpoints)
│   │   ├── brokers/             # base.py, simulated.py, mt5_adapter.py, mode_guard.py
│   │   ├── core/                # event_bus.py, scheduler.py, audit.py, notifications.py, qa_engine.py
│   │   ├── db/                  # SQLAlchemy 2.0 models (33 tables) & session/WAL setup
│   │   ├── engines/             # 21 engines (risk, execution, ict_smc, backtest, ml, etc.)
│   │   ├── llm/                 # gateway.py (NineRouter), direct_adapter.py, prompts.py
│   │   ├── schemas/             # Pydantic v2 contracts (19 AgentState, 31 EventType)
│   │   ├── security/            # auth.py, secrets.py, rate_limit.py, prompt_guard.py
│   │   ├── strategies/          # registry.py (15 strategies: 2 baseline, 13 experimental)
│   │   ├── config.py            # NexusSettings (safe local-first defaults)
│   │   └── main.py              # FastAPI app factory & CORS middleware
│   └── tests/                   # unit/, integration/, safety/test_mandatory_safety_42.py
├── frontend/
│   ├── e2e/nexus.spec.ts        # Playwright E2E suite (45 tests)
│   ├── public/office-assets/    # 125 original procedural pixel-art assets (91 PNG + 34 JSON)
│   └── src/
│       ├── __tests__/           # Vitest (office_workflow.test.ts, stores_api.test.ts)
│       ├── app/                 # 28 Next.js App Router pages + icon.svg
│       ├── components/          # layout/, charts/, office/ (PixiJS v8), workflow/ (React Flow)
│       ├── lib/                 # api.ts, ws.ts, nav.ts, types.ts, utils.ts
│       └── store/               # systemStore.ts, officeStore.ts
├── scripts/                     # generate_office_assets.py, seed_sample_market_data.py
└── docs/                        # Reference guides, ADRs (ADR-001..006), QA reports
```

---

## 3. Verification Commands

Run relevant checks after every change before declaring work complete:

```bash
# Backend full suite (221 tests: 179 unit/integration + 42 safety)
cd backend && uv run pytest -v --tb=short

# Backend safety & runtime quick check (84 tests)
cd backend && uv run pytest tests/safety/test_mandatory_safety_42.py tests/integration/test_wave5_api_runtime.py -q

# Frontend unit tests (46 tests)
cd frontend && pnpm vitest run

# Frontend typecheck & production build (32 static outputs)
cd frontend && pnpm tsc --noEmit && pnpm build

# Playwright E2E (requires live backend on 127.0.0.1:8000 and frontend on 127.0.0.1:3000)
cd frontend && NEXUS_E2E_TOKEN=<token> pnpm exec playwright test
```

### Quick Safety Audits
```bash
# Verify order_send isolation
rg -n "order_send" backend/nexus/

# Verify zero unsafe execution/deserialization primitives
rg -n "eval\(|exec\(|subprocess|os\.system|os\.popen|pickle\.load|yaml\.load" backend/nexus/

# Verify no tracked secrets
git ls-files .env backend/data/.api_token backend/data/.nexus.key backend/data/secrets.enc
```

---

## 4. Coding & Documentation Conventions

- **Python:** Type hints everywhere (`from __future__ import annotations`), Pydantic v2 schemas, `Decimal` for lot sizing and monetary precision (`position_sizing.py`), UTC timezone-aware datetimes, explicit `NexusSchema` contracts.
- **TypeScript/React:** Strict TS (`pnpm tsc --noEmit`), avoid `Math.random()` or `Date.now()` in initial `useState` values (prevents React #418 hydration errors—use `useEffect`), keep pure simulation/graph logic Vitest-safe outside `'use client'` canvas files.
- **Virtual Office Assets:** All pixel art in `frontend/public/office-assets/` is generated by `scripts/generate_office_assets.py` (seed `2026`, `third_party_assets_used: false`). Never download third-party sprites.
- **Security Redaction:** Log payloads through `redact_dict()` and display secrets only via `mask_secret()`. Preserve `0o600` POSIX permissions for `.api_token`, `.nexus.key`, and `secrets.enc`.
- **Docs Integrity:** Ground every count, route, strategy, and test figure in actual repository files and `docs/qa/QA_REPORT.md`. Do not fabricate live broker or NineRouter verification results.

---

## 5. Key ADRs

- [ADR-001](file:///home/antigravity/davidgbrils/Tradeai/docs/adr/ADR-001-modular-monolith.md) — Modular monolith architecture
- [ADR-002](file:///home/antigravity/davidgbrils/Tradeai/docs/adr/ADR-002-ninerouter-llm-gateway.md) — NineRouter LLM gateway
- [ADR-003](file:///home/antigravity/davidgbrils/Tradeai/docs/adr/ADR-003-risk-gate-isolation.md) — Deterministic risk-gate isolation
- [ADR-004](file:///home/antigravity/davidgbrils/Tradeai/docs/adr/ADR-004-zero-lookahead-engine.md) — Zero-lookahead quantitative engine
- [ADR-005](file:///home/antigravity/davidgbrils/Tradeai/docs/adr/ADR-005-virtual-office-decoupling.md) — Virtual Office decoupling
- [ADR-006](file:///home/antigravity/davidgbrils/Tradeai/docs/adr/ADR-006-sqlite-duckdb-storage.md) — SQLite WAL + DuckDB/Parquet storage

# PROJECT_STATUS.md — NEXUS AI Quantitative Trading Terminal

> **Living Status Tracker** — Last Updated: `2026-12-25` (Waves 9–10 Documentation & Release Handover)
> **Repository Root:** `/home/antigravity/davidgbrils/Tradeai`
> **Safety Posture:** `BACKTEST` active & verified · `DEMO` engineering complete (pending Windows MT5 & real data) · `CENT` **DEFAULT LOCKED** · `STANDARD` **DEFAULT LOCKED**.

---

## 1. Environment Snapshot (Verified)

| Component | Verified Value |
| --- | --- |
| **OS** | Ubuntu 24.04 (`x86_64`), Linux `6.18.65` |
| **Compute** | `4` vCPUs, `15 GiB` RAM (`14 GiB` available), CPU-only (no GPU) |
| **Python** | Python `3.12` (`fastapi 0.168.4`, `pydantic 2.14.4`, `sqlalchemy 2.1.10`, `alembic 1.20.1`, `duckdb 2.0.1`, `langgraph 1.3.6`, `apscheduler 3.11.4`, `scikit-learn 1.10.0`, `xgboost 3.5.0`, `pillow 13.0.0`, `httpx 0.29.0`, `openai 3.76.1`) |
| **Node.js / pnpm** | Node.js `v22.23.5`, pnpm `12.21.0` (`next 15.5.31`, `react 19.3.1`, `pixi.js 8.24.0`, `lightweight-charts 5.4.0`) |
| **Browser** | `/usr/bin/google-chrome` (Playwright E2E verified) |
| **MetaTrader 5** | **NOT installed on Linux VM** (`MetaTrader5>=5.0; sys_platform == "win32"`). Adapter complete & mock-verified; live verification requires Windows host (`EXT-01`). |
| **NineRouter (`http://127.0.0.1:20128/v1`)** | **NOT reachable on VM.** Gateway complete & verified against local mock HTTP server; live verification requires running NineRouter service (`EXT-02`). |

---

## 2. Wave Completion Graph (Waves 0–10)

```mermaid
flowchart TD
    W0["Wave 0: Foundation (d623ab9)"]
    W1["Wave 1: Brokers & Market Data (ca6bacd)"]
    W2["Wave 2: Risk AEGIS & Execution STRIKE (e958b10)"]
    W3["Wave 3: Quant, ICT/SMC 26 Concepts & 15 Strategies (791b176)"]
    W4["Wave 4: Backtest, Optimization & ML Lab (2c39faa)"]
    W5["Wave 5: NineRouter, ATLAS 31 Agents & FastAPI API (5d7b080)"]
    W6["Wave 6: 26 Core Next.js Terminal Pages (428ea4b)"]
    W7["Wave 7: 125 Pixel Assets, Virtual Office & Workflows (b462991)"]
    W8["Wave 8: Safety-42, E2E, Sec/Perf Audit & 5 Bug Fixes (a9f85e4)"]
    W9["Waves 9-10: Documentation & Release Handover"]

    W0 --> W1
    W0 --> W2
    W1 --> W3
    W2 --> W3
    W3 --> W4
    W4 --> W5
    W5 --> W6
    W6 --> W7
    W7 --> W8
    W8 --> W9
```

---

## 3. Git Commit & Milestone History

| Wave | Commit | Status | Verified Milestone Summary |
| --- | --- | --- | --- |
| **Wave 0** | `d623ab9` | **Complete** | Foundation backend (`33` SQLite tables, schemas, security, `EventBus`), Next.js shell, `ARCHITECTURE.md`, `DATABASE_SCHEMA.md`, `ADR-001`..`ADR-006` |
| **Wave 1** | `ca6bacd` | **Complete** | `SimulatedBrokerAdapter`, `MT5BrokerAdapter`, `ModeGuard`, `MarketDataEngine`, `SessionEngine`, `EconomicCalendarEngine`, `24` seeded Parquet datasets (`93,696` rows, `3.9 MB`) — `59/59` tests |
| **Wave 2** | `e958b10` | **Complete** | `C01_AEGIS` (18 checks), `SCALE` (`Decimal`), `ANCHOR`, `MARGIN`, `BALANCE`, `D01_STRIKE` (11 pre-flight + recovery), `RADAR`/`GUARD`/`SYNC`, `SCRIBE` journal — `90/90` tests |
| **Wave 3** | `791b176` | **Complete** | Indicators (`VECTOR`), price action (`CANDLE`), signal fusion (`FUSION`), zero-lookahead ICT/SMC 26-concept engine (`GHOST`/`PHANTOM`), 15-strategy registry — `116/116` tests |
| **Wave 4** | `2c39faa` | **Complete** | `BacktestEngine` (`REPLAY`), `OptimizationEngine`, `PerformanceEvaluationEngine` (`METRIC`), `MLEngine` (`NEURON`: LogReg/RF/XGBoost + calibration + drift) — `137/137` tests |
| **Wave 5** | `5d7b080` | **Complete** | NineRouter LLM gateway, `M00_ATLAS` LangGraph orchestrator, 31-agent roster, `WorkflowEngine` (18 categories), `AgentChatService`, `OfficeEventEngine`, FastAPI REST (`133` ops) + WS (`2` routes) — `179/179` tests |
| **Wave 6** | `428ea4b` | **Complete** | 26 core Next.js pages (`TradingChart` Lightweight v5, scanners, quant labs, risk/ops, AI/admin, LLM center) + 7 surgical backend fixes — `179/179` pytest (`0` warnings), `pnpm build` PASS |
| **Wave 7** | `b462991` | **Complete** | **125** original procedural pixel-art assets (`91 PNG + 34 JSON`, `1.174 MiB`), PixiJS v8 + Canvas2D Virtual Office HQ (11 rooms, 31 sprites), React Flow 18-category Workflow Editor, **28/28** routes build PASS, `27/27` Vitest PASS |
| **Wave 8** | `a9f85e4` | **Complete** | **42/42** mandatory safety tests (`SAFETY-01`..`SAFETY-42`), **46/46** Vitest, **45/45** Playwright E2E, security/perf audit (`QA_REPORT.md`, `DEMO_READINESS_REPORT.md`), visual browser QA, **5 real bug fixes**, **221/221** backend pytest PASS |
| **Waves 9–10** | *(this release)* | **Complete** | Full documentation & release suite (16 files: `README.md`, `AGENTS.md`, `SECURITY.md`, `PROJECT_STATUS.md`, `docs/API.md`, `AGENT_ROSTER.md`, `ENGINES.md`, `STRATEGIES.md`, operational/readiness guides, `KNOWN_LIMITATIONS.md`, `RELEASE_CHECKLIST.md`) |

---

## 4. Exact Verified Test & Audit Results (Wave 8)

| Suite / Check | Command / Scope | Status | Exact Measured Result |
| --- | --- | --- | --- |
| **Backend Full Pytest** | `cd backend && uv run pytest -v --tb=short` | **PASS** | **221/221 passed, 0 failed, 0 skipped, 0 warnings** (`49.75s`) incl. **42/42 mandatory safety tests (`SAFETY-01`..`SAFETY-42`)** |
| **Backend Post-Fix Re-Check** | `uv run pytest tests/safety/test_mandatory_safety_42.py tests/integration/test_wave5_api_runtime.py -q` | **PASS** | **84/84 passed in `14.82s`** |
| **Frontend Unit (Vitest)** | `cd frontend && pnpm vitest run` | **PASS** | **46/46 passed** in `1.81s` (`office_workflow.test.ts` 27/27 + `stores_api.test.ts` 19/19) |
| **Frontend Typecheck & Build** | `cd frontend && pnpm tsc --noEmit && pnpm build` | **PASS** | **32/32 static pages** generated (28 app routes + `/_not-found` + `/icon.svg`), zero errors, zero warnings |
| **Playwright E2E** | Live `127.0.0.1:8000` & `127.0.0.1:3000`, `/usr/bin/google-chrome` | **PASS** | **45/45 verified** (44/45 full run + fixed selector #30 re-run 1/1 in `2.8s`); **28/28** routes HTTP `200`, `0` `console.error`, `0` `pageerror`; **10/10** responsive overflow checks (`1440×900` & `1280×800`) |
| **Visual Browser QA** | `browser` subagent at `1440×900` (`http://localhost:3000`) | **PASS** | `/office` (WebGL PixiJS, 11 rooms, 31 sprites, `DISCONNECTED`/`Offline: 31`) **PASS**; `/llm` **PASS**; minor offline polish notes logged in [KNOWN_LIMITATIONS.md](file:///home/antigravity/davidgbrils/Tradeai/docs/KNOWN_LIMITATIONS.md) |
| **FastAPI Auth Audit** | AST/OpenAPI inspection + live `TestClient` | **PASS** | **133** HTTP ops (**62/62** mutating routes require `require_auth`; **0** unprotected) |
| **SQLite WAL & Schema** | `backend/data/nexus.db` read-only + temp runtime probe | **PASS** | **33** app tables (`+ alembic_version` = `34`), **52** explicit indexes (`+ 36` auto), `wal`, `busy_timeout=5000`, `quick_check=ok` |
| **Dependency Audit** | `pnpm audit --prod` / `pnpm audit` | **OPEN** | `5` prod (`3` high, `2` moderate), `11` total (`2` critical dev-only); `pip-audit` not installed (`EXT-05`) |

### 5 Real Bugs Found & Fixed in Wave 8
1. `backend/nexus/agents/atlas.py:155-169` — wrapped 1-arg `risk_engine.verify_decision_token` in 2-arg `_verify_risk_decision_token(decision, proposal)`.
2. Missing favicon causing 404 `console.error` across all 28 routes — added `frontend/src/app/icon.svg` & `frontend/public/favicon.ico`.
3. `frontend/src/app/command/page.tsx:97` — React #418 hydration mismatch (`Math.random()` moved to `useEffect`).
4. `frontend/src/app/calendar/page.tsx:102` — React #418 hydration mismatch (`Date.now()` moved to `useEffect`).
5. `frontend/src/app/backtesting/page.tsx:679-681` — `min="60" step="50"` blocked default `500` form submit; updated to `min="50" max="5000" step="10"`.

---

## 5. Integration Status: Mock/Simulated vs. Pending External Services

| Category | Status | Details |
| --- | --- | --- |
| **Implementation Complete & Verified (Mock/Simulated)** | **READY** | Core engines, REST API (`133` ops), WS (`2` routes), Virtual Office (`125` original assets), Workflow Editor (`18` categories), Backtesting, Optimization, ML Lab, NineRouter gateway (local mock HTTP), MT5 adapter (mock terminal + `SimulatedBrokerAdapter`). |
| **Pending External Local Services (NOT yet live-verified)** | **PENDING** | Live Windows MT5 terminal + demo account (`EXT-01`); live NineRouter at `http://127.0.0.1:20128/v1` (`EXT-02`); real `BROKER_HISTORICAL` tick/OHLCV data (`EXT-03`); live economic calendar feed (`EXT-04`). |
| **Data Warning** | **ACTIVE** | Bundled data is `SYNTHETIC_SEED_DATA` (`seed=42`). High synthetic Sharpe (`16–18+`) / AUC reflects generator autocorrelation and tiny samples—NOT live FX edge. |
| **Account Promotion Posture** | **ENFORCED** | `BACKTEST` **active** · `DEMO` **pending `EXT-01`–`EXT-04`** · `CENT` **LOCKED (`403`)** · `STANDARD` **LOCKED (`403`)**. |

---

## 6. External Blockers (`EXT-01`–`EXT-05`)

| ID | Blocker | Action Required |
| --- | --- | --- |
| `EXT-01` | Windows MetaTrader 5 terminal + demo account | Install on Windows host, verify `POST /api/v1/accounts/validate-demo`, stops-level enforcement, and restart reconciliation (`docs/MT5_SETUP_GUIDE.md`) |
| `EXT-02` | Live NineRouter service (`http://127.0.0.1:20128/v1`) | Start gateway, store key via `/llm` UI (Fernet), verify discovery, probe latency, fallback, and `llm_usage` billing (`docs/NINEROUTER_GUIDE.md`) |
| `EXT-03` | Real `BROKER_HISTORICAL` tick/OHLCV data | Import multi-year broker exports for EURUSD/GBPUSD/USDJPY/XAUUSD and re-run walk-forward/Monte Carlo (`docs/BACKTESTING_GUIDE.md`) |
| `EXT-04` | Real economic calendar feed | Replace `14` synthetic events, confirm `is_calendar_fresh()` fail-closed gating and NFP/CPI/FOMC blackouts |
| `EXT-05` | Python SCA & npm advisory remediation | Run `pip-audit` on `backend/uv.lock`; upgrade `next`/`postcss`, `zod`, `vitest`/`jsdom` and re-run test suite |

---

## 7. Next Actions

1. Remediate `EXT-05` (`next`/`postcss`, `zod`, `vitest`/`jsdom`, plus CI `pip-audit`).
2. Complete Windows demo handover following [docs/MT5_SETUP_GUIDE.md](file:///home/antigravity/davidgbrils/Tradeai/docs/MT5_SETUP_GUIDE.md) and [docs/DEMO_TRADING_GUIDE.md](file:///home/antigravity/davidgbrils/Tradeai/docs/DEMO_TRADING_GUIDE.md).
3. Start NineRouter and verify [docs/NINEROUTER_GUIDE.md](file:///home/antigravity/davidgbrils/Tradeai/docs/NINEROUTER_GUIDE.md).
4. Ingest `BROKER_HISTORICAL` data (`EXT-03`) and live calendar (`EXT-04`); validate baseline strategies out-of-sample.
5. Keep `CENT` and `STANDARD` hard-locked until all checklist items in [docs/CENT_READINESS_GUIDE.md](file:///home/antigravity/davidgbrils/Tradeai/docs/CENT_READINESS_GUIDE.md) and [docs/STANDARD_READINESS_GUIDE.md](file:///home/antigravity/davidgbrils/Tradeai/docs/STANDARD_READINESS_GUIDE.md) are genuinely satisfied.

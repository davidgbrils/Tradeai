# QA_REPORT.md — Security, Schema & Performance Verification

> **Wave:** Wave 8 (`qa-security-perf`)  
> **Repository:** `/home/antigravity/davidgbrils/Tradeai`  
> **Date:** `2026-12-25`  
> **Host Environment:** Ubuntu 24.04 (`x86_64`), `4` vCPUs, `15 GiB` RAM (`14 GiB` available), CPU-only (no GPU)  
> **Toolchain:** Python `3.12` (`fastapi 0.168.4`, `sqlalchemy 2.1.10`, `duckdb 2.0.1`, `scikit-learn 1.10.0`, `xgboost 3.5.0`, `pydantic 2.14.4`), Node `v22.23.5`, pnpm `12.21.0`  
> **Isolation Guarantee:** All mutating checks and benchmarks ran against temporary SQLite DBs, temp `models_dir`, and temp `secrets_dir` under `/tmp/`. `backend/data/nexus.db` (`536,576` bytes) was inspected read-only; `backend/data/models/` was not written.

---

## 1. Executive Summary

| Area | Status | Key Measured Result |
| --- | --- | --- |
| Localhost Bind & Mode Locks | PASS | `NEXUS_HOST=127.0.0.1`, `NEXUS_PORT=8000`, `ALLOW_LIVE_CENT=False`, `ALLOW_LIVE_STANDARD=False` |
| CORS Policy | PASS | Explicit localhost allow-list (`http://127.0.0.1:3000`, `http://localhost:3000`); evil origin rejected (`400`, no ACAO header) |
| FastAPI Mutating Auth Coverage | PASS | **62 / 62** mutating (`POST`/`PUT`/`PATCH`/`DELETE`) routes enforce `require_auth` (**0 unprotected**) |
| Secret Encryption & Redaction | PASS | Fernet roundtrip verified, `0o600` key & store permissions, `0` raw leaks in HTTP responses/audit logs/source |
| `order_send` Isolation | PASS | Zero calls in `agents/atlas.py`, `agents/chat.py`, `llm/*`, or `engines/office_events.py` (only `brokers/*`, `engines/execution.py`, and simulated `engines/backtest.py:763`) |
| Arbitrary Code Execution Audit | PASS | Zero `eval(`, `exec(`, `subprocess`, `os.system`, `os.popen`, `pickle.load`, or `yaml.load` calls in `backend/nexus/` |
| Dependency Audit | FINDINGS | `backend/uv.lock` & `frontend/pnpm-lock.yaml` present; `pnpm audit --prod` reported **5 vulns (3 high, 2 moderate)**; `pip-audit` not installed |
| SQLite WAL & Schema Integrity | PASS | **33** app tables (`+ alembic_version` = `34`), **52** explicit indexes (`+ 36` auto), `wal`, `busy_timeout=5000`, `quick_check=ok` |
| Performance & Memory Footprint | PASS | DuckDB warm median `54.79–56.90 ms`, ICT/SMC `147.35 ms`, ATLAS cycle `635.16 ms`, idle backend RSS `355.23 MB`, peak benchmark RSS `377.59 MB` |
| Office Asset Payload | PASS | `125` files, `1,230,822` bytes (`1.174 MiB` exact; `1.5M` on-disk `du -sh`) |

---

## 2. Security Audit Results (Actual Executed Checks)

### 2.1 Network Binding, Default Mode Locks & CORS

Verified via `nexus.config.get_settings()` and live FastAPI `TestClient` `OPTIONS` preflight checks:

| Check | Measured Output | Result |
| --- | --- | --- |
| `NEXUS_HOST` | `127.0.0.1` | PASS |
| `NEXUS_PORT` | `8000` | PASS |
| `LLM_BASE_URL` | `http://127.0.0.1:20128/v1` | PASS |
| `NEXUS_ALLOWED_ORIGINS` | `['http://127.0.0.1:3000', 'http://localhost:3000']` | PASS |
| `ALLOW_LIVE_CENT` / `is_cent_locked` | `False` / `True` | PASS |
| `ALLOW_LIVE_STANDARD` / `is_standard_locked` | `False` / `True` | PASS |
| `OPTIONS /api/v1/accounts` (`Origin: https://evil.example.com`) | HTTP `400`, `access-control-allow-origin: null` | PASS |
| `OPTIONS /api/v1/accounts` (`Origin: http://127.0.0.1:3000`) | HTTP `200`, `access-control-allow-origin: http://127.0.0.1:3000` | PASS |

`CORSMiddleware` in [main.py](file:///home/antigravity/davidgbrils/Tradeai/backend/nexus/main.py#L60-L66) sets `allow_credentials=True` with explicit allowed methods (`GET`, `POST`, `PUT`, `PATCH`, `DELETE`, `OPTIONS`) and headers (`Authorization`, `Content-Type`, `Accept`). Because `allow_origins` is restricted to explicit localhost origins (no wildcard `*`), this configuration is safe for local-only deployment.

### 2.2 FastAPI Route Authentication Coverage

FastAPI `0.168.4` wraps included routers in `_IncludedRouter` objects. Route traversal inspected `original_router.routes`, `include_context.prefix`, and inherited/route-level dependencies, and cross-checked against `app.openapi()`:

- **Collected HTTP routes:** `133` (`133` OpenAPI operations; 1 cosmetic converter difference: collected `{model_id:path}` vs OpenAPI `{model_id}` on `POST /api/v1/llm/models/{model_id}/probe`).
- **Mutating routes (`POST` / `PUT` / `PATCH` / `DELETE`):** **`62`**
- **Protected by `require_auth`:** **`62` / `62` (100%)**
- **Unprotected mutating routes:** **`0`**
- **`GET` routes requiring auth:** `0` (`71` `GET` routes serve localhost read-only status/analytics; verified secret-bearing views are masked/redacted).
- **WebSocket routes:** `2` (`/ws/{channel}`, `/api/v1/ws/{channel}`). Both are read-only telemetry streams (only handle `ping`/`pong`/`snapshot` client frames — no order/config mutations). Invalid channels close with code `1008`; invalid `?token=` closes with code `4401`. Anonymous localhost read-only connections are intentionally permitted for local UI telemetry ([ws.py](file:///home/antigravity/davidgbrils/Tradeai/backend/nexus/api/ws.py#L114-L119)).

#### Live `TestClient` Auth, Mode-Lock & Path-Traversal Probes

Executed against `create_app()` with isolated temp DB, temp secrets dir, and `NEXUS_API_TOKEN=qa-test-bearer-token-99999`:

| Request | Auth Header | Expected | Actual HTTP | Result |
| --- | --- | --- | --- | --- |
| `POST /api/v1/accounts/mode` (`{"mode":"CENT"}`) | None | `401` | `401` | PASS |
| `POST /api/v1/emergency/close-all` (`{"authorized_by":"qa"}`) | None | `401` | `401` | PASS |
| `PUT /api/v1/settings` (`{"foo":"bar"}`) | None | `401` | `401` | PASS |
| `PUT /api/v1/settings` (`{"foo":"bar"}`) | `Bearer wrong` | `401` | `401` | PASS |
| `PATCH /api/v1/settings` (`{"foo":"bar"}`) | `Bearer wrong` | `401` | `401` | PASS |
| `POST /api/v1/accounts/mode` (`CENT`, `human_approved=true`) | Valid bearer | `403` (`CENT_LOCKED`) | `403` | PASS |
| `POST /api/v1/accounts/mode` (`STANDARD`, `human_approved=true`) | Valid bearer | `403` (`STANDARD_LOCKED`) | `403` | PASS |
| `POST /api/v1/settings/restore` (`{"backup_path":"/etc/passwd"}`) | Valid bearer | `403` (outside `backups/`) | `403` | PASS |
| `GET /api/v1/health` | None | `200` | `200` | PASS |

### 2.3 Secret Encryption, Redaction & Hardcoded Secret Scan

Verified [secrets.py](file:///home/antigravity/davidgbrils/Tradeai/backend/nexus/security/secrets.py) with an isolated temp `SecretStore`, canary string `sk-test-secret-1234567890abcdef`, and live HTTP canary `sk-live-canary-secret-value-XYZ987`:

- **Fernet encryption roundtrip:** `fernet_roundtrip_ok: true`, `plaintext_absent_from_ciphertext: true`, `ciphertext_bytes: 164`.
- **POSIX file permissions:** `.nexus.key` = `0o600`, `secrets.enc` = `0o600`.
- **`mask_secret()`:** `"sk-test-secret-1234567890abcdef"` → `"sk...cdef"`; short secret `"abc123"` → `"***"`.
- **`redact_dict()`:**
  - `api_key` → `"[REDACTED]"`
  - `mt5_password` → `"[REDACTED]"`
  - `nested.authorization` (`Bearer ...`) → `"[REDACTED]"`
  - `nested.note` (inline `sk-...`) → `"leaked [REDACTED]"`
  - `llm_api_key_configured` → `true` (boolean presence flag preserved)
- **Live HTTP canary (`PUT /api/v1/llm/config` → `GET /api/v1/llm/config` → `GET /api/v1/settings`):**
  - `PUT /api/v1/llm/config`: `200`, raw key present = `false`; audit log emitted `{"api_key_updated": "[REDACTED]"}`.
  - `GET /api/v1/llm/config`: raw key present = `false`, `api_key_masked = "sk...Z987"`, `api_key_configured = true`.
  - `GET /api/v1/settings`: raw key present = `false`.
- **Source tree secret grep (`backend/nexus/` & `frontend/src/`):**
  - Word-boundary key pattern scan (`\bsk-...`, `\bAIza...`, `\bghp_...`, `\bAKIA...`, `BEGIN ... PRIVATE KEY`): **`0` matches**.
  - Hardcoded env secret assignment scan (`NEXUS_API_TOKEN`, `LLM_API_KEY`, `MT5_PASSWORD`): **`0` matches**.
  - *(Note: an initial unanchored `sk-` scan matched DOM identifiers `risk-profile-form` and `risk-gate-bypass-alert`; zero actual keys.)*
- **Git tracking check:** `git ls-files .env backend/data/.api_token backend/data/.nexus.key backend/data/secrets.enc` returned empty (**none tracked**).

> **Minor Observation (Audit Detail Usability):** In `llm.py:88`, `redact_dict({**updates, "api_key_updated": True})` redacts the boolean key `api_key_updated` to `"[REDACTED]"` because it matches `api[_-]?key` and does not end with `_configured`. This is **fail-safe** (no leak), though renaming to `api_key_updated_flag` or exempting boolean `*_updated` fields would improve audit readability.

### 2.4 `order_send` Isolation Audit

Executed `rg -n "order_send" backend/nexus/`:

| File | Lines | Role | Allowed? |
| --- | --- | --- | --- |
| `backend/nexus/brokers/base.py` | 399, 531–532 | Abstract `BrokerAdapter.order_send` / `aorder_send` contract | Yes |
| `backend/nexus/brokers/mt5_adapter.py` | 859, 876, 879, 946, 1002, 1049, 1124 | Windows MT5 IPC adapter (guarded by `ModeGuard`) | Yes |
| `backend/nexus/brokers/simulated.py` | 984, 994 | Simulated/backtest broker adapter | Yes |
| `backend/nexus/brokers/mode_guard.py` | 319 | Docstring only (`Authorize an order_send...`) | Yes (no call) |
| `backend/nexus/engines/execution.py` | 4, 164, 1172, 1231, 1280, 1798 | `STRIKE` execution engine call after 11 pre-flight checks | Yes |
| `backend/nexus/engines/backtest.py` | 763 | `BacktestEngine` calling simulated `broker.order_send(order_req)` | Yes (sim-only) |

- `backend/nexus/agents/atlas.py`: **`0` matches**
- `backend/nexus/agents/chat.py`: **`0` matches**
- `backend/nexus/llm/*`: **`0` matches**
- `backend/nexus/engines/office_events.py`: **`0` matches**

### 2.5 Arbitrary Code Execution & Deserialization Audit

- **Targeted scan (`backend/nexus/agents/`, `backend/nexus/llm/`):**
  - Actual `eval(`, `exec(`, `subprocess`, `os.system`, `os.popen`, `__import__`, `compile(` execution calls: **`0`**.
  - Only matches were:
    - Security blocklist literals and regex in [workflow_engine.py](file:///home/antigravity/davidgbrils/Tradeai/backend/nexus/agents/workflow_engine.py#L145-L165) (defensive guard returning `CODE_INJECTION_BLOCKED`).
    - Regex `re.compile(...)` in `chat.py`, `gateway.py`, `prompts.py`.
    - LangGraph `graph.compile()` in `atlas.py:687` and `workflow_engine.py:659`.
- **Broader scan (entire `backend/nexus/`):**
  - `eval(`, `exec(`, `subprocess`, `os.system`, `os.popen`, `pickle.load`, `yaml.load`: **`0` calls**.
  - `joblib` check: [ml.py](file:///home/antigravity/davidgbrils/Tradeai/backend/nexus/engines/ml.py#L1478-L1497) uses `joblib.dump()` / `joblib.load()` for local ML model artifacts. Before calling `joblib.load()`, it enforces:
    1. Path-traversal containment (`artifact_path.parent != mdir`).
    2. Presence of `checksum.sha256`.
    3. Dual SHA-256 verification against both `checksum.sha256` and `metadata.json["artifact_sha256"]`.
    - **Security Note:** Because `joblib` wraps pickle serialization, model loading is safe only for trusted locally-trained artifacts; importing untrusted external `.joblib` files should remain prohibited.

### 2.6 Dependency Lockfiles & Vulnerability Audit

| Ecosystem | Lockfile | Size / Entries | Audit Tool | Findings |
| --- | --- | --- | --- | --- |
| Python (`backend/`) | `backend/uv.lock` | `753 KB` / `94` `[[package]]` entries | `pip-audit` / `bandit` / `safety` **not installed** in VM | Pending CI / Wave 9 Python advisory scan |
| Node (`frontend/`) | `frontend/pnpm-lock.yaml` | `109 KB` / `360` package entries (`359` audited) | `pnpm audit --prod` (online) | **5 vulns** (`0` critical, `3` high, `2` moderate) across `89` prod / `164` total deps |
| Node (`frontend/`, incl. dev) | `frontend/pnpm-lock.yaml` | `126` prod + `195` dev + `114` optional | `pnpm audit` (online) | **11 vulns** (`2` critical, `4` high, `5` moderate) |

#### Recorded `pnpm audit` Advisories (High & Critical)

| Scope | Severity | Package | Vulnerable Range → Patched | Advisory ID | Path |
| --- | --- | --- | --- | --- | --- |
| **Prod** | HIGH | `postcss` | `<=8.5.11` → `>=8.5.12` | `GHSA-6g55-p6wh-862q` | `.>next>postcss` (`8.4.31`/`8.5.35` in lockfile) |
| **Prod** | HIGH | `postcss` | `<=8.5.17` → `>=8.5.18` | `GHSA-r28c-9q8g-f849` | `.>next>postcss` |
| **Prod** | HIGH | `zod` | `<4.6.6` → `>=4.6.6` | `GHSA-mrhx-c7xc-m3w5` | `.>zod` (`3.25.76` pinned) |
| **Prod** | MODERATE | `postcss` | `<8.5.10` → `>=8.5.10` | `GHSA-qx2v-qp2m-jg93` | `.>next>postcss` |
| **Prod** | MODERATE | `postcss` | `<=8.5.22` → `>=8.5.23` | `GHSA-fxqj-rqcc-2cmp` | `.>next>postcss` |
| Dev-only | CRITICAL | `tinypool` | `<=2.1.0` → `>=2.1.1` | `GHSA-5gmw-xhrv-c9v3` | `.>vitest>tinypool` |
| Dev-only | CRITICAL | `tinypool` | `<2.1.2` → `>=2.1.2` | `GHSA-85c8-ppgw-ccpr` | `.>vitest>tinypool` |
| Dev-only | HIGH | `parse5` | `>=7.0.0 <8.1.1` → `>=8.1.1` | `GHSA-wp8c-jm64-5g84` | `.>jsdom>parse5`, `.>vitest>jsdom>parse5` |

> **Action Item (Wave 9):** Upgrade `next` (pulls patched `postcss >=8.5.23`), evaluate `zod` upgrade to `>=4.6.6`, and upgrade `vitest`/`jsdom` to resolve dev-only `tinypool`/`parse5` advisories. Note risk exposure on localhost single-user dev setup is lower than public multi-tenant hosting, but these should be patched before any production or shared deployment.

---

## 3. SQLite WAL & Schema Index Audit

Inspected `backend/data/nexus.db` (`536,576` bytes) read-only and verified runtime PRAGMAs via `create_nexus_engine()` + `check_db_health()` on a temp copy in `/tmp/`:

| Check | Read-Only `sqlite3` Probe | Runtime `check_db_health()` (Temp Copy) | Expected | Result |
| --- | --- | --- | --- | --- |
| Application Tables | **`33`** (+ `alembic_version` = `34`) | `34` (incl. `alembic_version`) | `33` app tables | PASS |
| Explicit Indexes | **`52`** (+ `36` SQLite auto-indexes = `88`) | — | Indexed FKs/timestamps | PASS |
| `PRAGMA journal_mode` | `wal` | `wal` | `wal` | PASS |
| `PRAGMA busy_timeout` | `5000` | `5000` | `5000` ms | PASS |
| `PRAGMA foreign_keys` | `0` *(default per raw sqlite3 conn)* | `true` *(set by SQLAlchemy listener)* | `ON` at runtime | PASS |
| `PRAGMA quick_check` | `ok` | `ok` | `ok` | PASS |

All 33 application tables confirmed present:  
`accounts`, `agent_configurations`, `agent_messages`, `agent_runs`, `agents`, `asset_manifest`, `audit_logs`, `backtest_runs`, `backtest_trades`, `character_configurations`, `deals`, `economic_events`, `equity_snapshots`, `llm_requests`, `llm_usage`, `market_snapshots`, `model_versions`, `office_event_replay`, `office_layouts`, `orders`, `positions`, `qa_reports`, `risk_decisions`, `signals`, `strategies`, `strategy_versions`, `symbols`, `system_events`, `tasks`, `trade_proposals`, `trading_journal`, `workflow_versions`, `workflows`.

*(Note: opening `backend/data/nexus.db` in WAL mode via `sqlite3` `mode=ro` created empty `nexus.db-wal` (0 B) and `nexus.db-shm` (32 KB) sidecars; both are ignored via `.gitignore` `data/*.db*`.)*

---

## 4. Performance Benchmarks (Actual Measured Numbers)

All benchmarks executed via `backend/.venv/bin/python` on `4` vCPU / `15 GiB` RAM (CPU-only), `LLM_ENABLED=false`, isolated temp SQLite DB & `models_dir`. RSS reported as `(current VmRSS MB, peak ru_maxrss MB)`.

### 4.1 Compute & I/O Latency

| Benchmark | Dataset / Params | Individual Runs (ms) | Cold / Median (ms) | RSS Cur / Peak (MB) |
| --- | --- | --- | --- | --- |
| Baseline Python process | Pre-import | — | — | `30.68` / `30.48` |
| `DuckDBMarketStore.read_ohlcv` | `EURUSD M15`, `1,000` rows | warm: `[85.64, 54.79, 67.74, 52.39, 54.00]` | cold `184.50` / warm med **`54.79`** | `195.24` / `199.96` |
| `DuckDBMarketStore.read_ohlcv` | `EURUSD H1`, `3,096` rows (full) | warm: `[75.86, 50.96, 61.19, 56.62, 56.90]` | cold `59.34` / warm med **`56.90`** | `195.24` / `199.96` |
| `ICTSMCEngine.analyze` | `EURUSD H1`, `500` bars | `[147.35, 168.19, 139.97]` | median **`147.35`** | `198.70` / `199.96` |
| `BacktestEngine.run` (`ema_trend_following`) | `EURUSD M15`, `500` bars, `SYNTHETIC_SEED_DATA` | `[3366.84]` | **`3,366.84`** (`3.37 s`) · `4` trades, synth Sharpe `18.045` | `227.34` / `228.36` |
| `BacktestEngine.run` (`ict_2022_model`) | `EURUSD M15`, `500` bars, `SYNTHETIC_SEED_DATA` | `[5635.10]` | **`5,635.10`** (`5.64 s`) · `2` trades, synth Sharpe `16.7435` | `226.87` / `231.77` |
| `MLEngine.train_and_register` (`logistic_regression`) | `EURUSD M15`, `1,500` rows, `horizon=12`, `n_splits=3` | `[2834.26]` | **`2,834.26`** (`2.83 s`) · `VALIDATED` | `319.07` / `318.59` |
| `MLEngine.train_and_register` (`random_forest`) | `EURUSD M15`, `1,500` rows, `horizon=12`, `n_splits=3` | `[6751.37]` | **`6,751.37`** (`6.75 s`) · `VALIDATED` | `322.84` / `322.40` |
| `ATLASOrchestrator.run_cycle` | `EURUSD M15`, `LLM_ENABLED=false` | `[635.16, 635.08, 1187.97]` | median **`635.16`** · `COMPLETED_NO_TRADE` | `371.06` / `377.59` |

*(Slight `cur > peak` sub-MB delta arises from Linux `VmRSS` instant read vs `getrusage().ru_maxrss` page rounding. Peak RSS across the entire combined benchmark script was **`377.59 MB`**, ~`2.5%` of the VM's `15 GiB` RAM.)*

### 4.2 Standalone Backend Memory Footprint

Measured in a separate fresh Python process (`LLM_ENABLED=false`, temp SQLite DB):

| Stage | Current `VmRSS` (MB) | Peak `ru_maxrss` (MB) |
| --- | ---: | ---: |
| After importing `nexus.main.app` + `NexusRuntime` | `301.66` | `301.33` |
| After `await runtime.startup()` (31 agents, 15 strategies, 14 events, scheduler) | **`355.23`** | **`357.52`** |

### 4.3 Frontend Virtual Office Asset Payload (`frontend/public/office-assets/`)

| Subdirectory / File | File Count | Exact Bytes | Notes |
| --- | ---: | ---: | --- |
| `characters/` (31 PNG + 31 JSON) | `62` | `1,060,573` | `128×720` atlases (`4×15` grid, `32×48` cells) |
| `avatars/` (31 PNG) | `31` | `31,797` | `48×48` portrait busts |
| `tiles/` (14 PNG) | `14` | `3,513` | `32×32` architectural tiles |
| `furniture/` (15 PNG) | `15` | `7,564` | Props & desks |
| `tilemap.json` | `1` | `91,645` | `40×28` HQ floorplan + walkable matrix |
| `manifest.json` | `1` | `35,127` | Asset registry |
| `credits.json` | `1` | `603` | Original procedural license |
| **Total** | **`125`** | **`1,230,822` (`1.174 MiB`)** | `du -sh` disk usage: `1.5M` |

---

## 5. Test Suite Inventory & Wave History

### 5.1 Existing Backend Test Files (`tests/unit` & `tests/integration`)

| Test File | `def test_*` Count |
| --- | ---: |
| `backend/tests/unit/test_wave1_brokers_market.py` | `33` |
| `backend/tests/unit/test_wave2_risk_execution.py` | `26` |
| `backend/tests/unit/test_wave3_quant_ict_strategies.py` | `23` |
| `backend/tests/unit/test_wave4_backtest_ml.py` | `21` |
| `backend/tests/integration/test_wave5_api_runtime.py` | `21` |

`backend/.venv/bin/pytest --collect-only -q tests/unit tests/integration`: **`179 tests collected in 3.19s`** (parametrized expansions included).

### 5.2 Git Commit Verification History (`wave-0`–`wave-7`)

| Wave | Commit | Recorded Result |
| --- | --- | --- |
| Wave 0 | `d623ab9` | Foundation backend (33 SQLite tables, schemas, security, EventBus), Next.js shell, architecture docs |
| Wave 1 | `ca6bacd` | `59/59` tests passing (`SimulatedBrokerAdapter`, `MT5BrokerAdapter`, `ModeGuard`, 24 seeded Parquet datasets) |
| Wave 2 | `e958b10` | `90/90` tests passing (`AEGIS` 18 checks, `SCALE`, `ANCHOR`, `MARGIN`, `BALANCE`, `STRIKE` 11 pre-flight) |
| Wave 3 | `791b176` | `116/116` tests passing (`VECTOR`, `CANDLE`, `FUSION`, ICT/SMC 26-concept engine, 15 strategies) |
| Wave 4 | `2c39faa` | `137/137` tests passing (`BacktestEngine`, `OptimizationEngine`, `METRIC`, `NEURON` ML + drift) |
| Wave 5 | `5d7b080` | `179/179` tests passing (NineRouter gateway, `ATLAS`, 31 agents, `WorkflowEngine`, FastAPI REST+WS) |
| Wave 6 | `428ea4b` | `179/179` pytest PASS (`0` warnings) + `pnpm build` PASS (26 core pages + 7 surgical backend fixes) |
| Wave 7 | `b462991` | `125` procedural assets, Virtual Office HQ + Workflow Editor, `28/28` routes build PASS, `27/27` Vitest PASS |

### 5.3 Parallel Wave 8 Suites (Not Executed by `qa-security-perf`)

- **`qa-safety-backend` (`backend/tests/safety/test_mandatory_safety_42.py`, SAFETY-01..SAFETY-42):** *Executed in parallel Wave 8 — see coordinator verification.*
- **`qa-frontend-e2e` (`frontend/src/__tests__/stores_api.test.ts` + Playwright 28-route E2E `frontend/e2e/nexus.spec.ts`):** *Executed in parallel Wave 8 — see coordinator verification.*

---

## Wave 8 Final Verification Addendum (Post-Bugfix Coordinator Run)

### 5 Real Bugs Found & Fixed During Wave 8 QA
1. **`backend/nexus/agents/atlas.py:155-169`** — `ExecutionEngine` called `token_verifier(decision, proposal)` with 2 positional args while `ATLASOrchestrator` passed 1-arg `risk_engine.verify_decision_token` directly (failed closed with `RISK_TOKEN_INVALID`). **Fixed:** wrapped in 2-arg `_verify_risk_decision_token(decision, proposal)` binding `proposal_id`, `volume`, `sl`, `tp`, `symbol`, `side`, and `require_approved=True`.
2. **Missing Favicon (404 `console.error` across all 28 routes)** — **Fixed:** added `frontend/src/app/icon.svg` and generated `frontend/public/favicon.ico`.
3. **`frontend/src/app/command/page.tsx:97`** — React #418 hydration mismatch from `Math.random()` inside `useState` initializer. **Fixed:** moved random `sessionId` generation into `useEffect`.
4. **`frontend/src/app/calendar/page.tsx:102`** — React #418 hydration mismatch from `Date.now()` inside `useState` initializer. **Fixed:** initialized `nowMs` to `null` until mounted in `useEffect`.
5. **`frontend/src/app/backtesting/page.tsx:679-681`** — HTML5 `min="60" max="5000" step="50"` silently blocked default `500` form submission (`60 + 50n` excludes `500`). **Fixed:** updated to `min="50" max="5000" step="10"`.

### Exact Final Automated Test Counts
- **Backend Full Pytest** (`qa-safety-backend`, `uv run pytest -v --tb=short` in `backend/`): **221 passed, 0 failed, 0 skipped** in `49.75s` (179 unit/integration + **42/42 mandatory safety tests `SAFETY-01`..`SAFETY-42`**).
- **Backend Post-Fix Re-Check** (`task-378`, `uv run pytest tests/safety/test_mandatory_safety_42.py tests/integration/test_wave5_api_runtime.py -q`): **84 passed in `14.82s`**.
- **Frontend Unit Tests** (`pnpm vitest run` in `frontend/`): **46 passed (2/2 files) in `1.81s`** (`office_workflow.test.ts` 27/27 + `stores_api.test.ts` 19/19).
- **Frontend Production Build** (`task-379`, `pnpm tsc --noEmit && pnpm build`): **exit 0 — 32/32 static pages generated** (28 app routes + `/_not-found` + `/icon.svg`, zero errors, zero warnings).
- **Playwright E2E** (`task-397`, `NEXUS_E2E_TOKEN=e2e-local-test-token pnpm exec playwright test` against live `127.0.0.1:8000` & `127.0.0.1:3000` with `/usr/bin/google-chrome`):
  - Full run: **44 passed, 1 failed** (only stale selector `input[min="60"][max="5000"]` after fix #5; **28/28 routes HTTP 200 with zero `console.error` and zero `pageerror`**, **10/10 responsive overflow checks passed** at `1440×900` & `1280×800`).
  - Targeted re-run after updating selector to `min="50"` & `150` bars: **1/1 passed in `2.8s` (`45/45` total verified)**.

### Visual Browser QA Inspection (`browser` subagent, `http://localhost:3000`, `1440×900`)
- Verified `/`, `/terminal`, `/office`, `/workflows`, `/llm`, and `/backtesting` returned HTTP 200 with 0 broken frontend assets.
- Note: The `browser` subagent's sandbox isolated `http://localhost:3000` from `http://127.0.0.1:8000`, so API fetches rendered honest offline/disconnected states (while Playwright inside the VM verified full live backend connectivity).
- **`/office` PASS**: WebGL PixiJS (`30 FPS cap`, `802×471`) rendered crisp 2.5D pixel-art across all 11 rooms and 31 sprites with honest `DISCONNECTED` / `Offline: 31` state.
- **`/llm` PASS**: Base URL `http://127.0.0.1:20128/v1`, masked `type="password"` API key field, honest `UNKNOWN` status, `Circuit: CLOSED`.
- **Minor cosmetic polish notes observed in offline mode**: literal markdown backticks in subtitle strings on `/`; `NO SOURCE` badge when backend unreachable on `/terminal`; subtle violet/indigo icon accent on `Sentiment (A05_PULSE)` in `/workflows` palette; strategy dropdown stays on `"Loading strategies..."` when backend fetch fails on `/backtesting`; header status pill showed amber `WS SYNC` during initial offline reconnect on `/llm`/`/backtesting`.

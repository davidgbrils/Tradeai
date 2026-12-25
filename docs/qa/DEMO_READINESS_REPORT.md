# DEMO_READINESS_REPORT.md — Section 44 Account Promotion Gate Evaluation

> **Wave:** Wave 8 (`qa-security-perf`)  
> **Date:** `2026-12-25`  
> **Active Mode Posture:** **`BACKTEST` active** · **`DEMO` engineering complete / pending Windows MT5 & real data** · **`CENT` LOCKED** · **`STANDARD` LOCKED**  
> **Source of Gate Logic:** [mode_guard.py](file:///home/antigravity/davidgbrils/Tradeai/backend/nexus/brokers/mode_guard.py) & [accounts.py](file:///home/antigravity/davidgbrils/Tradeai/backend/nexus/api/routes/accounts.py#L39-L101)

---

## 1. Section 44 Account Promotion Gate Matrix

| Gate | Overall Status | Engineering Complete | Integration Verified (Linux VM) | Pending External / Live Requirements |
| --- | --- | --- | --- | --- |
| **`BACKTEST → DEMO`** | **PENDING WINDOWS MT5 & LIVE DATA** *(engineering ready)* | **YES** — `MT5BrokerAdapter`, `ModeGuard.validate_demo()`, `AEGIS` 18-check risk gate, `STRIKE` 11 pre-flight checks, SL/TP protection verification, restart reconciliation, auth-guarded REST API (`62/62` mutations), Virtual Office & 28-route UI | **YES (Simulated)** — Wave 1–7 suites (`179/179` pytest, `27/27` Vitest, `28/28` build); live security probes passed (`401`/`403` locks, secret redaction); parallel Wave 8 safety-42 & E2E reported in coordinator verification | **NO live MT5 connection:** `mt5_terminal_connected=false` on Linux VM (`MetaTrader5` wheel is Windows-only). No live `NineRouter` LLM check, no `BROKER_HISTORICAL` walk-forward pass, no live economic calendar feed |
| **`DEMO → CENT`** | **NOT READY / HARD-LOCKED** | **YES** — `ALLOW_LIVE_CENT` default `False`, `validate_cent_account_spec()`, `CentBrokerConfig` verification, `PromotionGateStatus` (`min_demo_trades >= 30`), explicit human approval check | **YES (Lock Verified)** — Authenticated `POST /api/v1/accounts/mode` (`mode="CENT"`, `human_approved=true`) returned **`HTTP 403` (`CENT_LOCKED`)** | **ALL unmet:** see Section 2.2 below (`0/30` demo trades, `expectancy_ok=false`, `max_drawdown_ok=false`, no `CentBrokerConfig`, `ALLOW_LIVE_CENT=false`, no human approval, no live data/LLM) |
| **`CENT → STANDARD`** | **NOT READY / HARD-LOCKED** | **YES** — `ALLOW_LIVE_STANDARD` default `False`, `min_standard_capital_usd=500.0`, real-account & explicit human approval enforcement | **YES (Lock Verified)** — Authenticated `POST /api/v1/accounts/mode` (`mode="STANDARD"`, `human_approved=true`) returned **`HTTP 403` (`STANDARD_LOCKED`)** | **ALL unmet:** see Section 2.3 below (`ALLOW_LIVE_STANDARD=false`, equity `< $500`, default capital `$15.00`, no CENT track record, `verified_real_account=false`, no human approval) |

---

## 2. Detailed Gate Requirements Breakdown

### 2.1 `BACKTEST → DEMO`

| Requirement | Status | Evidence / Detail |
| --- | --- | --- |
| Deterministic Risk Gate (`C01 AEGIS`) & sizing (`SCALE`) | Engineering Complete | Isolated module, `18` checks, `$15.00` default capital, `0.5%` risk/trade, `1.0%` hard limit, `2.0%` daily / `5.0%` weekly / `10.0%` DD halts, min `2.0` net RR |
| `STRIKE` Pre-flight & No-Bypass Guarantees | Engineering Complete | `11` pre-flight checks before `broker.order_send`; `order_send` isolated from `agents/atlas.py`, `agents/chat.py`, `llm/*`, `office_events.py` |
| Backend Mutating Route Authentication | Integration Verified | `62/62` mutating endpoints enforce `require_auth`; live `401` checks passed |
| Localhost Binding, CORS & Secret Store | Integration Verified | `127.0.0.1` default, strict localhost CORS, Fernet `0o600` store, `0` canary leaks |
| `ModeGuard.validate_demo()` rejects REAL accounts | Engineering Complete | Checks broker-reported `trade_mode == DEMO`; rejects `REAL` / `CONTEST` / `UNVERIFIED` |
| `MT5BrokerAdapter` Connected to Windows MT5 Demo Terminal | **Pending** | `mt5_terminal_connected: false` (Ubuntu Linux VM has no MT5 terminal or `MetaTrader5` wheel) |
| Live `BROKER_HISTORICAL` Validation | **Pending** | Only `SYNTHETIC_SEED_DATA` (`seed=42`) exists in `backend/data/market/` |
| Live `NineRouter` LLM Endpoint Verification | **Pending** | `http://127.0.0.1:20128/v1` unreachable on VM; tested only with `LLM_ENABLED=false` / mocks |
| Real Economic Calendar Feed Verification | **Pending** | Only `14` synthetic events in `synthetic_economic_events.json` |
| Production npm Dependency Remediation | **Recommended** | `pnpm audit --prod` flagged `3` high (`postcss`, `zod`) & `2` moderate (`postcss`) advisories (see [QA_REPORT.md](file:///home/antigravity/davidgbrils/Tradeai/docs/qa/QA_REPORT.md)) |

### 2.2 `DEMO → CENT` (LOCKED — Do NOT Unlock)

Every unmet requirement preventing promotion from `DEMO` to `CENT`:

- [ ] `env_allow_live_cent` = **`False`** (`ALLOW_LIVE_CENT=False` in [config.py](file:///home/antigravity/davidgbrils/Tradeai/backend/nexus/config.py#L61))
- [ ] `min_demo_trades_30` = **`False`** (`actual_demo_trades = 0` / `30` required in `deals` table)
- [ ] `positive_expectancy` = **`False`** (no live DEMO trade history; requires `>= 30` trades and positive net PnL)
- [ ] `max_drawdown_ok` = **`False`** (no live DEMO drawdown track record)
- [ ] `verified_cent_contract_spec` = **`False`** (no broker-verified `CentBrokerConfig` checking `contract_size`, `currency_base`, `currency_profit`, `volume_min <= 0.01`, and `trade_mode == REAL`; ticker/currency strings alone such as `USC` are explicitly rejected by `validate_cent_account_spec()`)
- [ ] `explicit_human_approval` = **`False`** (requires explicit human sign-off and approval token)
- [ ] Windows MT5 execution, fill/slippage/swap/commission accuracy, and SL/TP auto-repair unverified against a real broker demo server
- [ ] Real `BROKER_HISTORICAL` walk-forward validation not yet executed
- [ ] Live `NineRouter` service & prompt-guard behavior under real model responses not yet verified
- [ ] Python dependency scan (`pip-audit`) not yet run; `pnpm audit` advisories unresolved

### 2.3 `CENT → STANDARD` (LOCKED — Do NOT Unlock)

Every unmet requirement preventing promotion from `CENT` to `STANDARD`:

- [ ] `env_allow_live_standard` = **`False`** (`ALLOW_LIVE_STANDARD=False` in [config.py](file:///home/antigravity/davidgbrils/Tradeai/backend/nexus/config.py#L62))
- [ ] `min_equity_500_usd` = **`False`** (default risk capital is `$15.00` USD; minimum threshold in `ModeGuard` & `/accounts/promotion-gates` is `$500.00`)
- [ ] `verified_real_account` = **`False`** (no verified real broker account connected)
- [ ] No completed `DEMO → CENT` track record or live cent statistical validation
- [ ] `explicit_human_approval` = **`False`**
- [ ] All external blockers (`EXT-01`–`EXT-04`) and dependency triage remain open

---

## 3. External Blockers Checklist (Required Before Live/Demo Sign-Off)

| ID | Blocker | Current VM State | Required Action for Verification |
| --- | --- | --- | --- |
| `EXT-01` | **MetaTrader 5 Windows Terminal + Demo Account** | Missing (Linux x86_64 VM; `MetaTrader5` wheel is `sys_platform == "win32"` only) | Install on Windows host, attach demo account (never real!), verify `POST /api/v1/accounts/validate-demo`, inspect broker `SymbolSpec`, confirm SL/TP placement, stops-level enforcement, and restart reconciliation |
| `EXT-02` | **NineRouter Service (`http://127.0.0.1:20128/v1`)** | Unreachable on VM | Start local NineRouter gateway, store API key via UI/Fernet `SecretStore`, verify model discovery, live probe latency, token/cost logging in `llm_usage`, fallback routing, and HTTP 429/timeout degradation |
| `EXT-03` | **Real Broker Historical Tick / OHLCV Data** | Missing (only `SYNTHETIC_SEED_DATA` present) | Export multi-year broker OHLCV/tick history (EURUSD, GBPUSD, USDJPY, XAUUSD), import as `BROKER_HISTORICAL` into DuckDB/Parquet, re-run zero-lookahead backtests, walk-forward, and Monte Carlo stress tests with realistic variable spreads & slippage |
| `EXT-04` | **Real Economic Calendar Feed** | Missing (only `14` synthetic events in `synthetic_economic_events.json`) | Configure a verified live/historical macro news calendar feed, confirm freshness gate (`is_calendar_fresh()` fails closed when stale or future-dated), and test high-impact blackout enforcement around actual NFP/CPI/FOMC timestamps |
| `EXT-05` | **Python SCA Scan & npm Advisory Triage** | `pip-audit` not installed; `pnpm audit --prod` has `3` high / `2` moderate | Run `pip-audit` in CI/online env; upgrade `next`/`postcss`, `zod`, `vitest`/`jsdom` and re-run `pnpm audit` + full test suite |

---

## 4. Warning on `SYNTHETIC_SEED_DATA` Metrics

> [!CAUTION]
> **DO NOT treat any backtest Sharpe ratio, win rate, profit factor, or ML AUC computed on `SYNTHETIC_SEED_DATA` as evidence of live FX trading edge.**

Facts from `backend/data/market/SEED_METADATA.json`:
- **Origin:** Deterministic synthetic generator (`seed=42`, `is_synthetic: true`, `generation_cutoff_utc: "2026-12-25T00:00:00+00:00"`).
- **Coverage:** `24` Parquet datasets (`4` symbols × `6` timeframes: `M1`, `M5`, `M15`, `H1`, `H4`, `D1`), resampled upward from synthetic weekday M1 regime-switching series, plus `14` synthetic economic events.
- **Concrete Example from Wave 8 Benchmarks (`EURUSD M15`, `500` bars, `SYNTHETIC_SEED_DATA`):**
  - `ema_trend_following`: **`4` trades**, reported **`sharpe_ratio = 18.045`**
  - `ict_2022_model`: **`2` trades**, reported **`sharpe_ratio = 16.7435`**

Why these numbers are **invalid** for live capital decisions:
1. **Artificial Dynamics:** Regime-switching synthetic bars lack real institutional order flow, stop hunts, correlation shocks, liquidity vacuums, central-bank interventions, and rollover spikes.
2. **Tiny Sample Size:** Annualizing returns over `2–4` trades on `500` M15 bars (~5 trading days) produces absurdly inflated Sharpe ratios (`16–18+`) with zero statistical significance.
3. **Unrealistic Cost/Fill Regime:** Synthetic constant base spreads (`10.5` pts EURUSD, `13.5` pts GBPUSD, `12.5` pts USDJPY, `24.0` pts XAUUSD) do not reflect widening during news releases, session open/close, or low-liquidity Asian/Friday-close hours.
4. **Overfitting Risk in ML:** High AUC or accuracy on synthetic features only confirms the classifier learned the generator's mathematical rules — not real FX predictability.

**Purpose of `SYNTHETIC_SEED_DATA`:** Software verification only (schema integrity, UI rendering, zero-lookahead prefix invariance, execution pipeline wiring, and latency benchmarking). Strategy profitability claims require multi-year `BROKER_HISTORICAL` out-of-sample walk-forward results followed by `>= 30` monitored `DEMO` trades on a real broker feed.

---

## 5. Recommended Next Steps (Windows Demo Handover Sequence)

1. Verify parallel Wave 8 results (`SAFETY-01..42` and Playwright 28-route E2E) and resolve any reported defects.
2. Patch `frontend` npm advisories (`next`/`postcss`, `zod`, `vitest`/`jsdom`) and execute `pip-audit` on `backend/uv.lock`.
3. Provision Windows host with MT5 terminal + **DEMO** account, configure `.env` (`ALLOW_LIVE_CENT=false`, `ALLOW_LIVE_STANDARD=false`), and pass `EXT-01`.
4. Start NineRouter (`http://127.0.0.1:20128/v1`) and verify `EXT-02` via `/llm` UI & masked secret check.
5. Ingest multi-year `BROKER_HISTORICAL` data (`EXT-03`) and live economic calendar (`EXT-04`), re-run strategy baselines, and keep `DEMO` under observation for at least **`30` trades** before even evaluating `DEMO → CENT` unlocks.

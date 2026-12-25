# docs/KNOWN_LIMITATIONS.md — Honest Limitations & Open Items

> **Last Updated:** `2026-12-25` (grounded in [QA_REPORT.md](file:///home/antigravity/davidgbrils/Tradeai/docs/qa/QA_REPORT.md) and [DEMO_READINESS_REPORT.md](file:///home/antigravity/davidgbrils/Tradeai/docs/qa/DEMO_READINESS_REPORT.md))

---

## 1. External Service & Live Integration Gaps (`EXT-01`–`EXT-04`)

NEXUS's backend, API, UI, Virtual Office, Workflow Editor, NineRouter client, and MT5 adapter are **implementation-complete and verified under mocks/simulation**. The following external services are **NOT yet live-verified**:

| ID | Limitation | Current Behavior |
| --- | --- | --- |
| `EXT-01` | **No Windows MetaTrader 5 terminal on Linux VM** (`MetaTrader5` wheel is `sys_platform == "win32"`) | `mt5_terminal_connected: false`; simulation uses `SimulatedBrokerAdapter` |
| `EXT-02` | **NineRouter (`http://127.0.0.1:20128/v1`) unreachable on VM** | Verified against local mock HTTP server only; live model discovery, token billing, and rate-limit headers unverified |
| `EXT-03` | **No real broker historical tick/OHLCV data bundled** | Only `SYNTHETIC_SEED_DATA` (`24` Parquet files, `93,696` rows, `seed=42`) exists |
| `EXT-04` | **No live economic calendar feed configured** | Only `14` synthetic events in `synthetic_economic_events.json` |

---

## 2. `SYNTHETIC_SEED_DATA` Warning

- Bundled OHLCV datasets are generated deterministically from regime-switching weekday M1 bars (`seed=42`) with static base spreads (`10.5` EURUSD, `13.5` GBPUSD, `12.5` USDJPY, `24.0` XAUUSD pts).
- Synthetic backtests produce statistically meaningless inflated metrics (e.g., `ema_trend_following`: `4` trades, synth Sharpe `18.045`; `ict_2022_model`: `2` trades, synth Sharpe `16.7435` on `500` M15 bars).
- ML models trained on synthetic features only learn generator autocorrelation—**not live FX predictability**.

---

## 3. Financial Risk & Execution Semantics

- **Loss limits are halt policies, not guarantees:** `2.0%` daily, `5.0%` weekly, and `10.0%` max DD halts block *new* entries once breached. Market gaps, weekend gaps, slippage spikes, spread blowouts, or liquidity vacuums can cause realized losses exceeding those percentages.
- **Standard lot sizing incompatible with micro-capital:** `$15.00` default equity cannot safely trade standard `0.01` lots (`1,000` units); `STANDARD` mode is hard-locked with a `$500.00` minimum threshold.
- **No multi-tenant hardening:** Designed strictly for localhost single-user operation (`127.0.0.1`). Not hardened for direct internet exposure without TLS, reverse-proxy auth, and firewall isolation.
- **Windows file permissions:** POSIX `chmod 0o600` is a no-op on Windows; operators must apply NTFS ACLs to `backend\data\` and `.env`.

---

## 4. Security & Dependency Audit Open Items (`EXT-05`)

- **`pnpm audit --prod` (`frontend/pnpm-lock.yaml`):** **5 advisories** (`0` critical, `3` high, `2` moderate): `postcss` (via `next`: `GHSA-6g55-p6wh-862q` HIGH, `GHSA-r28c-9q8g-f849` HIGH, `GHSA-qx2v-qp2m-jg93` MOD, `GHSA-fxqj-rqcc-2cmp` MOD) and `zod` (`3.25.76` pinned, `GHSA-mrhx-c7xc-m3w5` HIGH → `>=4.6.6`).
- **`pnpm audit` (incl. dev):** **11 advisories** (`2` critical dev-only `tinypool` via `vitest`: `GHSA-5gmw-xhrv-c9v3`, `GHSA-85c8-ppgw-ccpr`; `1` high dev-only `parse5` via `jsdom`: `GHSA-wp8c-jm64-5g84`).
- **Python SCA not yet run:** `pip-audit`, `bandit`, and `safety` were not installed in the dev VM (`backend/uv.lock` has `94` packages awaiting CI scan).
- **`joblib` trust boundary:** `ml.py` guards `joblib.load()` with path containment and dual SHA-256 verification, but `joblib` wraps pickle internally—**never import untrusted external `.joblib` artifacts**.
- **Audit detail usability (fail-safe):** `PUT /api/v1/llm/config` passes `api_key_updated: True` through `redact_dict()`, redacting the boolean to `"[REDACTED]"` (no secret leak, slightly less readable audit log entry).

---

## 5. Hardware & Offline Visual QA Notes

- **CPU-only compute:** No GPU was present on the verification VM (`4` vCPUs, `15 GiB` RAM). ML models use compact deterministic CPU configs (single-threaded XGBoost). Virtual Office offers Low-Perf Mode (`15 FPS`) and Canvas-Off roster fallback.
- **Minor offline cosmetic polish notes (observed when backend was unreachable in sandboxed `browser` QA at `1440×900`):**
  1. Literal markdown backticks rendered in subtitle strings on `/`.
  2. `NO SOURCE` badge shown on `/terminal` when backend unreachable.
  3. Subtle violet/indigo icon accent on `Sentiment (A05_PULSE)` in `/workflows` palette.
  4. Strategy dropdown stayed on `"Loading strategies..."` on `/backtesting` when backend fetch failed.
  5. Header status pill showed amber `WS SYNC` during initial offline reconnect on `/llm` and `/backtesting`.
- **Cosmetic FastAPI route converter note:** `POST /api/v1/llm/models/{model_id}/probe` appears as `{model_id:path}` internally vs `{model_id}` in OpenAPI schema (functionally identical).

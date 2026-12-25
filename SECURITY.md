# SECURITY.md — Security Model, Verified Controls & Advisories

> **Last Audited:** `2026-12-25` (Wave 8 `qa-security-perf`, documented in [QA_REPORT.md](file:///home/antigravity/davidgbrils/Tradeai/docs/qa/QA_REPORT.md))
> **Deployment Scope:** Localhost single-user workstation (`127.0.0.1`). **Not hardened for public multi-tenant exposure.**

---

## 1. Security Architecture Summary

| Control | Implementation | Verified Status |
| --- | --- | --- |
| **Network Binding** | `NEXUS_HOST=127.0.0.1`, `NEXUS_PORT=8000` (`backend/nexus/config.py`) | **PASS** |
| **CORS Policy** | Explicit allow-list: `http://127.0.0.1:3000`, `http://localhost:3000` (no `*`) | **PASS** (`evil.example.com` rejected HTTP `400`, no ACAO) |
| **Mutating Endpoint Auth** | `require_auth` bearer check (`secrets.compare_digest`, constant-time) | **PASS** (**62/62** mutating routes protected; **0** unprotected) |
| **WebSocket Auth** | Read-only streams (`/ws/{channel}`, `/api/v1/ws/{channel}`); invalid channel → `1008`, invalid `?token=` → `4401` | **PASS** (no mutation handlers over WS) |
| **Rate Limiting** | `SlidingWindowRateLimiter` (`backend/nexus/security/rate_limit.py`) | Implemented |
| **Live Mode Locks** | `ALLOW_LIVE_CENT=False`, `ALLOW_LIVE_STANDARD=False` (`ModeGuard`) | **PASS** (HTTP `403` `CENT_LOCKED` / `STANDARD_LOCKED`) |
| **Secret Storage** | Fernet encryption (`cryptography`), `.nexus.key` & `secrets.enc` & `.api_token` mode `0o600` | **PASS** (roundtrip verified, 0 plaintext leaks) |
| **Secret Redaction** | `mask_secret()` & `redact_dict()` applied to API views & audit logs | **PASS** (live canary verified; 0 source leaks) |
| **Git Secret Hygiene** | `.env`, `.api_token`, `.nexus.key`, `secrets.enc` gitignored | **PASS** (`git ls-files` returned empty) |
| **`order_send` Isolation** | Restricted to `brokers/*`, `engines/execution.py`, simulated `engines/backtest.py` | **PASS** (`0` hits in `atlas.py`, `chat.py`, `llm/*`, `office_events.py`) |
| **Code Execution Guard** | Zero `eval(`, `exec(`, `subprocess`, `os.system`, `os.popen`, `pickle.load`, `yaml.load` | **PASS** (Workflow engine enforces `CODE_INJECTION_BLOCKED`) |
| **Path Traversal Guard** | Settings restore rejects paths outside `backups/` (`HTTP 403`); ML loader checks `artifact_path.parent != mdir` | **PASS** (`/etc/passwd` rejected HTTP `403`) |
| **ML Artifact Integrity** | Dual SHA-256 verification (`checksum.sha256` + `metadata.json["artifact_sha256"]`) before `joblib.load()` | **PASS** *(local trusted artifacts only)* |
| **Prompt-Injection Defense** | `backend/nexus/security/prompt_guard.py` + untrusted-data framing for news/headlines/chat | Implemented (tested in `SAFETY-01`..`SAFETY-42`) |
| **Workflow DAG Validation** | Blocks `RISK_GATE_BYPASS` (including diamond partial bypasses), `CYCLE_DETECTED`, `CODE_INJECTION_BLOCKED` | **PASS** (Vitest + backend safety suite) |
| **Tamper-Evident Risk Token** | HMAC-signed `RiskDecision` verified via 2-arg `_verify_risk_decision_token(decision, proposal)` | **PASS** (fixed & re-verified in Wave 8) |

---

## 2. Authentication & Secret Lifecycle

### Local Bearer Token (`backend/nexus/security/auth.py`)
- Set `NEXUS_API_TOKEN` in `.env`, **or** let the backend auto-generate a `32`-byte URL-safe token persisted atomically at `backend/data/.api_token` with POSIX mode `0o600`.
- Protected routes (**62/62** `POST`/`PUT`/`PATCH`/`DELETE` endpoints) require:
  ```http
  Authorization: Bearer <token>
  ```
- Unauthenticated or wrong-token requests return `HTTP 401`.
- The `71` `GET` routes are localhost read-only status/analytics endpoints; secret-bearing views (`GET /api/v1/llm/config`, `GET /api/v1/settings`) return masked strings (`sk...Z987`) and boolean `*_configured` flags only.
- On WebSocket routes, anonymous localhost read-only connections are permitted for local UI telemetry, while any supplied invalid `?token=` closes with code `4401` and any unknown channel closes with code `1008`.

### Fernet Encrypted Secrets (`backend/nexus/security/secrets.py`)
- Master key stored in `backend/data/.nexus.key` (`0o600`).
- Encrypted key-value store stored in `backend/data/secrets.enc` (`0o600`).
- On Windows hosts, POSIX `chmod` is a no-op; protect `backend/data/` with user-scoped NTFS ACLs.
- **Minor Audit Usability Note:** `PUT /api/v1/llm/config` passes `{"api_key_updated": True}` through `redact_dict()`, which fail-safely redacts `api_key_updated` to `"[REDACTED]"` (no secret leak, slightly less readable audit entry).

---

## 3. Deserialization & Trusted Artifact Boundary

- `backend/nexus/engines/ml.py` stores and loads scikit-learn/XGBoost artifacts via `joblib.dump()` / `joblib.load()`, wrapped by:
  1. Directory containment (`artifact_path.parent == mdir`).
  2. Mandatory `checksum.sha256`.
  3. Dual SHA-256 verification against `checksum.sha256` and `metadata.json["artifact_sha256"]`.
- Because `joblib` uses pickle internally, **do NOT import untrusted external `.joblib` model files**. Only load artifacts trained locally by NEXUS.

---

## 4. Known Dependency Advisories (Open — Action Required Before Shared/Live Use)

Audited on `2026-12-25` in [QA_REPORT.md](file:///home/antigravity/davidgbrils/Tradeai/docs/qa/QA_REPORT.md#L134-L156):

| Ecosystem | Scope | Findings | Summary |
| --- | --- | --- | --- |
| **Node (`frontend/pnpm-lock.yaml`)** | `pnpm audit --prod` | **5 vulnerabilities** (`0` critical, `3` high, `2` moderate) | `postcss` (via `next`: `GHSA-6g55-p6wh-862q` HIGH, `GHSA-r28c-9q8g-f849` HIGH, `GHSA-qx2v-qp2m-jg93` MOD, `GHSA-fxqj-rqcc-2cmp` MOD) and `zod` (`3.25.76` pinned, `GHSA-mrhx-c7xc-m3w5` HIGH → `>=4.6.6`) |
| **Node (`frontend/pnpm-lock.yaml`)** | `pnpm audit` (incl. dev) | **11 vulnerabilities** (`2` critical, `4` high, `5` moderate) | Adds dev-only `tinypool` (via `vitest`: `GHSA-5gmw-xhrv-c9v3`, `GHSA-85c8-ppgw-ccpr` CRITICAL) and `parse5` (via `jsdom`: `GHSA-wp8c-jm64-5g84` HIGH) |
| **Python (`backend/uv.lock`)** | `pip-audit` / `bandit` / `safety` | **Not yet run** | Tools were not installed in the dev VM (`EXT-05`); run in CI or online environment before production deployment |

**Risk posture:** Exposure on a single-user localhost dev workstation is lower than public multi-tenant hosting, but these advisories should be remediated before any shared, remote, or live-capital deployment.

---

## 5. Mandatory Safety Test Coverage

- `backend/tests/safety/test_mandatory_safety_42.py`: **42/42 passing** (`SAFETY-01`..`SAFETY-42`) as part of **221/221** backend pytest tests (`0` failed, `0` skipped, `0` warnings).
- Live HTTP probes verified `401` (missing/wrong bearer), `403` (`CENT_LOCKED`, `STANDARD_LOCKED`, restore path traversal), `400` (evil CORS origin), and zero canary leakage across `PUT /api/v1/llm/config`, `GET /api/v1/llm/config`, `GET /api/v1/settings`, and audit logs.

---

## 6. Operational Security Rules & Vulnerability Reporting

1. **Never expose ports `8000` or `3000` directly to the internet** without TLS termination, reverse-proxy authentication, and firewalling.
2. **Never commit secrets or broker logs** containing account numbers, passwords, or API keys.
3. **Reporting:** Report security issues privately to the repository maintainer via a private security advisory or direct maintainer channel rather than opening a public issue containing exploit details or credentials.

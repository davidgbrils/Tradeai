# docs/RELEASE_CHECKLIST.md — Waves 9–10 Release & Handover Checklist

> **Release Date:** `2026-12-25`
> **Commit Baseline:** `a9f85e4` (`wave-8`) + Waves 9–10 documentation/release suite
> **Go / No-Go Verdict:**
> - **`BACKTEST` (Local Research & Simulation):** **GO**
> - **`DEMO` (Windows MT5):** **PENDING** (`EXT-01`–`EXT-04` external local services)
> - **`CENT` (Live Micro):** **NO-GO / DEFAULT LOCKED (`HTTP 403 CENT_LOCKED`)**
> - **`STANDARD` (Live Standard):** **NO-GO / DEFAULT LOCKED (`HTTP 403 STANDARD_LOCKED`)**

---

## 1. Automated Code, Build & Test Gates (Verified)

- [x] **Backend full pytest suite:** **221/221 passed, 0 failed, 0 skipped, 0 warnings** (`49.75s`) incl. **42/42 mandatory safety tests (`SAFETY-01`..`SAFETY-42`)**.
- [x] **Backend post-`atlas.py`-fix targeted re-check:** **84/84 passed in `14.82s`**.
- [x] **Frontend unit tests (Vitest):** **46/46 passed** (`office_workflow.test.ts` 27/27 + `stores_api.test.ts` 19/19).
- [x] **Frontend typecheck & production build:** `pnpm tsc --noEmit && pnpm build` **PASS** (**32/32 static pages**: 28 app routes + `/_not-found` + `/icon.svg`, zero errors, zero warnings).
- [x] **Playwright E2E (live `127.0.0.1:8000` & `127.0.0.1:3000`):** **45/45 verified** (44/45 full run + selector #30 fix re-run 1/1; 28/28 routes HTTP `200`, `0` `console.error`, `0` `pageerror`; 10/10 responsive overflow checks at `1440×900` & `1280×800`).
- [x] **Visual Browser QA (`1440×900`):** `/office` (WebGL PixiJS, 11 rooms, 31 sprites) **PASS**, `/llm` **PASS**.
- [x] **Wave 8 bug fixes landed:** `_verify_risk_decision_token(decision, proposal)` 2-arg binding, favicon `icon.svg`/`favicon.ico`, hydration fixes on `/command` & `/calendar`, `/backtesting` bar input `min="50" step="10"`.

---

## 2. Security, Schema & Asset Gates

- [x] **Localhost binding & strict CORS:** `127.0.0.1:8000`, explicit origins `http://127.0.0.1:3000,http://localhost:3000` (`evil.example.com` rejected HTTP `400`).
- [x] **Auth coverage:** **62/62** mutating FastAPI routes enforce `require_auth` (**0** unprotected) across **133** HTTP ops.
- [x] **Default live locks verified:** `ALLOW_LIVE_CENT=False` (`HTTP 403 CENT_LOCKED`), `ALLOW_LIVE_STANDARD=False` (`HTTP 403 STANDARD_LOCKED`).
- [x] **Secret store & hygiene:** Fernet roundtrip verified, `.api_token` / `.nexus.key` / `secrets.enc` mode `0o600`, `0` canary leaks, `0` tracked secret files in Git.
- [x] **`order_send` & code-exec isolation:** `0` unauthorized `order_send` calls; `0` `eval`/`exec`/`subprocess`/`os.system`/`os.popen`/`pickle.load`/`yaml.load` calls.
- [x] **SQLite WAL integrity:** **33** app tables (`+ alembic_version` = `34`), **52** explicit indexes (`+ 36` auto), `wal`, `busy_timeout=5000`, `quick_check=ok`.
- [x] **Asset licensing:** **125** original procedural pixel-art assets (`91 PNG + 34 JSON`, `1.174 MiB`, `third_party_assets_used: false`) verified in `docs/ASSET_LICENSE_MANIFEST.md` and `credits.json`.
- [ ] **Open SCA remediation (`EXT-05`):** Run `pip-audit` on `backend/uv.lock`; upgrade `next`/`postcss`, `zod`, `vitest`/`jsdom` and re-run full test suites.

---

## 3. Documentation Release Set (16 Files)

- [x] Root: `README.md`, `AGENTS.md`, `SECURITY.md`, `PROJECT_STATUS.md`
- [x] Reference: `docs/API.md`, `docs/AGENT_ROSTER.md`, `docs/ENGINES.md`, `docs/STRATEGIES.md`
- [x] Operational Guides: `docs/NINEROUTER_GUIDE.md`, `docs/MT5_SETUP_GUIDE.md`, `docs/BACKTESTING_GUIDE.md`, `docs/DEMO_TRADING_GUIDE.md`
- [x] Governance & Release: `docs/CENT_READINESS_GUIDE.md`, `docs/STANDARD_READINESS_GUIDE.md`, `docs/KNOWN_LIMITATIONS.md`, `docs/RELEASE_CHECKLIST.md`

---

## 4. Windows Handover & Backup/Restore Runbook

### Startup Sequence
1. Copy `.env.example` → `.env` (verify `ALLOW_LIVE_CENT=false`, `ALLOW_LIVE_STANDARD=false`).
2. Restrict NTFS permissions on `.env` and `backend\data\` to the operator account.
3. Backend: `cd backend && uv sync && uv run alembic upgrade head && uv run uvicorn nexus.main:app --host 127.0.0.1 --port 8000`.
4. Frontend: `cd frontend && pnpm install && pnpm build && pnpm start`.
5. Run [MT5_SETUP_GUIDE.md](file:///home/antigravity/davidgbrils/Tradeai/docs/MT5_SETUP_GUIDE.md) (`EXT-01`) and [NINEROUTER_GUIDE.md](file:///home/antigravity/davidgbrils/Tradeai/docs/NINEROUTER_GUIDE.md) (`EXT-02`).
6. Import `BROKER_HISTORICAL` data (`EXT-03`) and live economic calendar (`EXT-04`).

### Backup & Restore Verification
```bash
TOKEN="$(cat backend/data/.api_token)"

# Create snapshot inside backups/
curl -s -X POST http://127.0.0.1:8000/api/v1/settings/backup \
  -H "Authorization: Bearer $TOKEN" | jq .

# Restore snapshot (path-contained inside backups/; traversal returns HTTP 403)
curl -s -X POST http://127.0.0.1:8000/api/v1/settings/restore \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"backup_path":"backups/<backup-file>"}' | jq .
```

### Final Pre-Live Gate Check
- [ ] `EXT-01` Windows MT5 DEMO verified (SL/TP + restart reconciliation)
- [ ] `EXT-02` Live NineRouter verified (or intentionally `LLM_ENABLED=false`)
- [ ] `EXT-03` Multi-year `BROKER_HISTORICAL` validation completed
- [ ] `EXT-04` Live economic calendar freshness & blackout verified
- [ ] `EXT-05` `pip-audit` + `pnpm audit` advisories remediated
- [ ] Minor offline UI polish notes triaged if desired

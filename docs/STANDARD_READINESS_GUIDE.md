# docs/STANDARD_READINESS_GUIDE.md — `CENT → STANDARD` Promotion Gate (LOCKED)

> **Current Gate Status:** **NOT READY / DEFAULT LOCKED (`HTTP 403 STANDARD_LOCKED`).**
> **DO NOT set `ALLOW_LIVE_STANDARD=true` until every single requirement below—including a proven `CENT` live track record and `$500.00` minimum equity—is satisfied.**
> **Source of Gate Logic:** [mode_guard.py](file:///home/antigravity/davidgbrils/Tradeai/backend/nexus/brokers/mode_guard.py) & [accounts.py](file:///home/antigravity/davidgbrils/Tradeai/backend/nexus/api/routes/accounts.py)

---

## 1. Current Verified Lock State

Authenticated `POST /api/v1/accounts/mode` with `{"mode":"STANDARD","human_approved":true}` was executed live in Wave 8 and returned **`HTTP 403` (`STANDARD_LOCKED`)**.

| Requirement | Current State | Evidence |
| --- | --- | --- |
| `ALLOW_LIVE_STANDARD` | **`False`** | Default in `backend/nexus/config.py:62` |
| `min_equity_500_usd` (`>= $500.00`) | **`False`** | Default capital is `$15.00` USD (`RISK_DEFAULT_CAPITAL_USD=15.0`) |
| `verified_real_account` | **`False`** | No verified real broker account connected |
| Completed `DEMO → CENT` track record | **`False`** | No live CENT execution history |
| `explicit_human_approval` | **`False`** | Requires explicit human approval + token |

---

## 2. Why Standard Lot Sizing Is Prohibited at Micro-Capital

On a standard FX contract (`100,000` units/lot), `0.01` minimum lot controls `1,000` currency units (`~$0.10/pip` on `EURUSD`). On `$15.00` equity with `0.5%` risk (`$0.075`), a minimum `0.01` standard lot cannot fit any realistic stop-loss beyond `< 1` pip (smaller than typical spread + stops level). Therefore `ModeGuard` and `/api/v1/accounts/promotion-gates` enforce a **`$500.00` minimum capital threshold** for `STANDARD` mode.

---

## 3. Mandatory Unlock Checklist (All Currently Unchecked)

- [ ] **All `DEMO → CENT` criteria completed** (see [docs/CENT_READINESS_GUIDE.md](file:///home/antigravity/davidgbrils/Tradeai/docs/CENT_READINESS_GUIDE.md)).
- [ ] **Verified live `CENT` track record** demonstrating positive net expectancy, controlled drawdown, and faithful slippage/swap/commission modeling across market regimes.
- [ ] **Account equity `>= $500.00` USD** verified directly from broker `AccountInfo` (not estimated or overridden).
- [ ] **Verified real broker account** (`trade_mode == REAL`, regulated broker execution, verified `SymbolSpec` stops/freeze levels, margin requirements, and rollover behavior).
- [ ] **External blockers `EXT-01`–`EXT-05` fully closed**, including patched `pnpm audit` advisories and clean `pip-audit` scan.
- [ ] **Disaster recovery verified:** SQLite backup/restore tested (`POST /api/v1/settings/backup` & `/restore`), Windows VPS/host uptime monitoring, restart reconciliation (`D04_SYNC`), and emergency close-all drill completed.
- [ ] **Loss-limit acknowledgment:** Operator understands `2%` daily / `5%` weekly / `10%` max DD limits are **halt policies** on new entries, not gap-proof loss caps.
- [ ] **Explicit human approval:** Set `ALLOW_LIVE_STANDARD=true` manually in local `.env` and call `POST /api/v1/accounts/mode` with `human_approved=true` and `human_approval_token`.

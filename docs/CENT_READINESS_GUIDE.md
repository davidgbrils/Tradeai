# docs/CENT_READINESS_GUIDE.md — `DEMO → CENT` Promotion Gate (LOCKED)

> **Current Gate Status:** **NOT READY / DEFAULT LOCKED (`HTTP 403 CENT_LOCKED`).**
> **DO NOT set `ALLOW_LIVE_CENT=true` until every single requirement below is genuinely satisfied and manually signed off.**
> **Source of Gate Logic:** [mode_guard.py](file:///home/antigravity/davidgbrils/Tradeai/backend/nexus/brokers/mode_guard.py) & [accounts.py](file:///home/antigravity/davidgbrils/Tradeai/backend/nexus/api/routes/accounts.py)

---

## 1. Current Verified Lock State

Authenticated `POST /api/v1/accounts/mode` with `{"mode":"CENT","human_approved":true}` was executed live in Wave 8 and returned **`HTTP 403` (`CENT_LOCKED`)**.

| Requirement | Current State | Evidence |
| --- | --- | --- |
| `ALLOW_LIVE_CENT` | **`False`** | Default in `backend/nexus/config.py:61` |
| `min_demo_trades` (`>= 30`) | **`0 / 30`** | No live DEMO trades in `deals` table |
| `expectancy_ok` | **`False`** | Requires `>= 30` DEMO trades and positive net PnL |
| `max_drawdown_ok` | **`False`** | Requires `>= 30` DEMO trades and acceptable drawdown |
| `verified_cent_contract_spec` | **`False`** | No broker-verified `CentBrokerConfig` |
| `explicit_human_approval` | **`False`** | Requires operator approval + approval token |

---

## 2. Strict Cent Contract Economics (`validate_cent_account_spec()`)

NEXUS **never** trusts account labels or currency strings such as `"USC"` alone as proof of cent sizing. Before `CENT` trading is permitted, `validate_cent_account_spec()` in `mode_guard.py` verifies:

1. **Explicit `CentBrokerConfig`:** `broker_name`, `cent_verified=True`, `expected_contract_size`, `expected_base_currency`, `expected_profit_currency`, `max_volume_min=0.01`, `require_real_trade_mode=True`.
2. **Non-empty `currency_base` & `currency_profit`** on the broker `SymbolSpec`.
3. **Genuine Cent-Scale `contract_size`:**
   - Default fallback limits: `FOREX <= 1,000.0`, `METAL <= 10.0` (standard `100,000` FX / `100` metal contracts are rejected!).
4. **`volume_min <= max_volume_min` (`<= 0.01` safe default).**
5. **`trade_mode == REAL`** when `require_real_trade_mode=True` (`CONTEST` accounts are always prohibited).

---

## 3. Micro-Capital (`$15.00`) Risk Math Warning

With `RISK_DEFAULT_CAPITAL_USD=15.0` and `RISK_PER_TRADE_PCT=0.5%`, risk budget is **`$0.075` per trade** (`$0.15` hard limit at `1.0%`). Even with a cent contract (`1,000` units/lot at `0.01` min lot = `10` units), spread/commission widening during news or rollover can represent a substantial share of stop distance. Always audit live cent spreads, swap, and minimum stop-loss distance via `C02_SCALE` and `C05_MARGIN`.

---

## 4. Mandatory Unlock Checklist (All Currently Unchecked)

- [ ] `EXT-01`: Windows MetaTrader 5 terminal & DEMO execution verified (`MT5BrokerAdapter` + restart reconciliation + SL/TP auto-repair).
- [ ] `EXT-02`: Live NineRouter gateway verified at `http://127.0.0.1:20128/v1` (or explicitly documented `LLM_ENABLED=false` operation).
- [ ] `EXT-03`: Multi-year `BROKER_HISTORICAL` walk-forward & Monte Carlo validation completed for `BASELINE_VALIDATED` strategies (never `SYNTHETIC_SEED_DATA`).
- [ ] `EXT-04`: Live economic calendar feed verified with fail-closed blackout behavior.
- [ ] `EXT-05`: `pnpm audit` prod advisories remediated (`postcss`/`next`, `zod`) and `pip-audit` executed on `backend/uv.lock`.
- [ ] At least **`30` completed DEMO deals** recorded in SQLite `deals` table with positive expectancy and controlled drawdown.
- [ ] Fill/slippage/swap/commission delta between `DEMO` and `BACKTEST` audited and acceptable.
- [ ] Broker `SymbolSpec` verified via `CentBrokerConfig` (`contract_size`, `currency_base`, `currency_profit`, `volume_min`, `trade_mode == REAL`).
- [ ] Emergency controls (`/emergency/pause-entries`, `/emergency/flatten`, `/emergency/close-all`) drill-tested on DEMO.
- [ ] Explicit human sign-off granted, `ALLOW_LIVE_CENT=true` set intentionally in local `.env`, and `POST /api/v1/accounts/mode` called with `human_approved=true` and `human_approval_token`.

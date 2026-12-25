# docs/DEMO_TRADING_GUIDE.md — Safe Demo Trading Operations Guide

> **Promotion Status (`BACKTEST → DEMO`):** Engineering complete & simulated-verified; **live DEMO execution is pending `EXT-01` (Windows MT5 demo terminal), `EXT-02` (NineRouter optional), `EXT-03` (`BROKER_HISTORICAL` validation), and `EXT-04` (live economic calendar).**
> **Hard Locks:** `CENT` and `STANDARD` remain **DEFAULT LOCKED (`HTTP 403`)**.

---

## 1. End-to-End Demo Execution Pipeline

```mermaid
sequenceDiagram
    participant OP as "Operator / Scheduler"
    participant AT as "M00_ATLAS Orchestrator"
    participant FU as "B09_FUSION"
    participant AE as "C01_AEGIS (18 Checks)"
    participant ST as "D01_STRIKE (11 Pre-Flight)"
    participant BR as "MT5BrokerAdapter (DEMO Only)"
    participant RA as "D02_RADAR + D04_SYNC"
    participant JR as "E03_SCRIBE + E02_METRIC"

    OP->>AT: Run Cycle (symbol, timeframe)
    AT->>FU: Fuse causal quant signals -> TradeProposal
    FU->>AE: Evaluate 18 deterministic risk checks
    alt Risk Rejected (veto)
        AE-->>JR: Log rejection + reason (no order_send)
    else Risk Approved
        AE->>ST: Pass HMAC-signed RiskDecision token
        ST->>ST: Verify 2-arg token binding + 11 pre-flight checks
        ST->>BR: order_send (only after ModeGuard confirms DEMO)
        BR-->>RA: Order fill / ticket / SL & TP confirmation
        RA->>RA: Verify protective SL/TP & reconcile state
        RA-->>JR: Persist deal, journal entry, and metrics
    end
```

---

## 2. Pre-Demo Checklist

Before running `DEMO` cycles on Windows:
- [ ] Complete [docs/MT5_SETUP_GUIDE.md](file:///home/antigravity/davidgbrils/Tradeai/docs/MT5_SETUP_GUIDE.md) and confirm `POST /api/v1/accounts/validate-demo` passes on a **DEMO** account (never `REAL`).
- [ ] Confirm `ALLOW_LIVE_CENT=false` and `ALLOW_LIVE_STANDARD=false` in `.env`.
- [ ] Confirm `GET /api/v1/accounts/promotion-gates` reports `cent_locked: true`, `standard_locked: true`.
- [ ] Verify `BASELINE_VALIDATED` strategies only (`ema_trend_following`, `ict_2022_model`) are enabled; leave the `13` `EXPERIMENTAL` strategies disabled for demo tracking.
- [ ] Import real `BROKER_HISTORICAL` history (`EXT-03`) and confirm walk-forward behavior with realistic spreads/commission.
- [ ] Verify live economic calendar freshness (`EXT-04`) so `news_blackout_and_freshness` fails closed around high-impact releases.
- [ ] Verify risk profile defaults on `/risk`: `$15.00` capital reference (or actual demo balance), `0.5%` risk/trade, `1.0%` hard cap, `2.0%` daily / `5.0%` weekly / `10.0%` max DD halts, `max_simultaneous_positions=1`, `max_new_trades_per_day=3`, `min_net_rr=2.0`.

---

## 3. Daily Monitoring Workflow

| Page | URL | Purpose |
| --- | --- | --- |
| **Overview** | `/` | Account summary, active mode badge, risk budget, health |
| **Trading Terminal** | `/terminal` | Live chart, overlays, proposals, order tickets |
| **Virtual Office** | `/office` | Decoupled PixiJS HQ (`31` sprites); verify `LIVE` vs `DISCONNECTED` honestly |
| **Risk Management** | `/risk` | `C01_AEGIS` profile, recent decisions, rejection audit |
| **Position Manager** | `/positions` | Active positions, SL/TP protection status, `D04_SYNC` reconciliation |
| **Trading Journal** | `/journal` | Structured `E03_SCRIBE` trade & rejection log |
| **Performance Analytics** | `/analytics` | Equity curve, drawdown, attribution |
| **Emergency Control** | `/emergency` | Immediate pause, flatten, close-all, stop-service controls |

---

## 4. Emergency Controls (Bearer Auth Required)

All emergency controls require `Authorization: Bearer <token>`:

| Action | Endpoint | Effect |
| --- | --- | --- |
| **Pause New Entries** | `POST /api/v1/emergency/pause-entries` | Blocks new proposals; `D02_RADAR` continues protecting open positions |
| **Pause Bot** | `POST /api/v1/emergency/pause` | Pauses automated cycles |
| **Stop Strategy** | `POST /api/v1/emergency/stop-strategy` | Stops a single strategy immediately |
| **Flatten / Close All** | `POST /api/v1/emergency/flatten` / `close-all` | Closes all open positions via `ExecutionEngine` |
| **Stop Service** | `POST /api/v1/emergency/stop-service` | Halts execution service loop |
| **Reset / Resume** | `POST /api/v1/emergency/reset` / `resume` | Explicit operator reset after investigating root cause |

```bash
TOKEN="$(cat backend/data/.api_token)"
curl -s -X POST http://127.0.0.1:8000/api/v1/emergency/pause-entries \
  -H "Authorization: Bearer $TOKEN" | jq .
```

---

## 5. Collecting the 30-Trade Demo Track Record

The `DEMO → CENT` gate in `backend/nexus/api/routes/accounts.py` requires **at least `30` completed DEMO deals** in the `deals` table with positive expectancy and acceptable drawdown before any human promotion review can even begin. During this period:
1. Track slippage, spread widening, swap, and commission drift versus `SimulatedBrokerAdapter` expectations.
2. Verify SL/TP attachment and restart reconciliation across multiple terminal/backend restarts.
3. Keep `CENT` and `STANDARD` hard-locked.

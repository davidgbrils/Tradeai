# ARCHITECTURE.md — NEXUS AI Quantitative Trading Terminal

> **Architectural Style:** Event-Driven Modular Monolith (Single-Host Local First)
> **Default Account Capital Profile:** \$15.00 (`DEMO` / `BACKTEST`), `CENT` & `STANDARD` hard-locked
> **Primary Bind Address:** `127.0.0.1` (FastAPI `:8000`, Next.js `:3000`, NineRouter `:20128`)

---

## 1. Design Principles

1. **Deterministic Safety Before AI Autonomy:** LLMs propose, summarize, and classify context; deterministic Python code enforces risk limits, position sizing, stop-loss placement, and mode locks.
2. **Event-Driven, Never Per-Tick LLM:** Every agent wake-up is driven by closed-bar snapshots, scheduled jobs, or explicit user commands — never raw tick streams.
3. **Strict Mode & Data Provenance Isolation:** `BACKTEST`, `DEMO`, `CENT`, and `STANDARD` execution paths and records are strictly partitioned. Synthetic data is permanently tagged `SYNTHETIC_SEED_DATA`.
4. **Decoupled Presentation:** The PixiJS Virtual Office HQ is a pure read-only event subscriber. UI lag, browser crashes, or disabling the canvas have zero effect on trading or risk monitoring.
5. **Local-First Modular Monolith:** Clean internal package boundaries preserve future extraction options without paying distributed-system operational overhead on a single Windows workstation.

---

## 2. System Context

```mermaid
flowchart TD
    subgraph UI["Frontend Web Layer (Next.js / TypeScript / 127.0.0.1:3000)"]
        WEB["Trading Terminal & Quant Labs (28 Routes)"]
        OFFICE["PixiJS Virtual Office HQ (31 Character Slots)"]
    end

    subgraph API["FastAPI Backend Monolith (127.0.0.1:8000)"]
        REST["REST API (/api/v1/*) + Bearer Auth"]
        WS["WebSocket Stream (/ws/events)"]
        BUS["Durable EventBus (Monotonic Seq + Dedup + Replay)"]
        SCHED["APScheduler (Periodic & Bar-Close Jobs)"]
        ATLAS["ATLAS LangGraph Supervisor"]
        AGENTS["30 Logical Runtime Agents (6 Divisions)"]
        RISK["AEGIS Deterministic Risk Gate (Isolated Veto)"]
        EXEC["Execution Engine & Protection Monitor"]
        BRK["Broker Adapters (Paper/Backtest + MT5 Windows)"]
        LLM["NineRouter LLM Gateway (OpenAI-Compatible)"]
    end

    subgraph DATA["Local Persistence Layer"]
        SQLITE["SQLite WAL (33 Operational & Audit Tables)"]
        DUCK["DuckDB + Parquet (OHLCV & Tick Datasets)"]
        MODELS["Model Artifacts (scikit-learn / XGBoost)"]
    end

    subgraph EXT["External / Host Services"]
        NR["NineRouter Service (http://127.0.0.1:20128/v1)"]
        MT5["MetaTrader 5 Terminal (Windows Host IPC)"]
    end

    WEB -->|"HTTPS/HTTP + Bearer Token"| REST
    WEB -->|"WS Events"| WS
    OFFICE -->|"Read-Only WS Subscribe + Replay"| WS

    REST --> BUS
    REST --> SQLITE
    REST --> DUCK
    WS --> BUS
    SCHED --> BUS

    BUS --> ATLAS
    ATLAS --> AGENTS
    AGENTS --> LLM
    LLM -->|"HTTP + Concurrency Cap (3)"| NR

    AGENTS -->|"TradeProposal"| RISK
    RISK -->|"RiskDecision (Approve / Veto)"| EXEC
    RISK -->|"risk.approved / risk.rejected"| BUS
    EXEC --> BRK
    BRK -->|"Windows Only IPC"| MT5

    BUS --> SQLITE
    EXEC --> SQLITE
    AGENTS --> SQLITE
    DUCK --> AGENTS
    MODELS --> AGENTS
```

### Component Boundaries

| Component | Package / Path (Planned & Wave 0) | Responsibility |
| --- | --- | --- |
| **Web UI** | `frontend/src/app/*`, `components/*` | 28 Next.js App Router views, TradingView Lightweight Charts, React Flow workflow editor, Recharts analytics, TanStack Query + Zustand state. |
| **PixiJS Virtual Office** | `frontend/src/components/office/*`, `store/officeStore.ts` | Read-only 2D/2.5D visualization of `ATLAS` + 30 agent slots, driven solely by `EventEnvelope` stream & persisted `office_event_replay`. Never fabricates `ACTIVE` when disconnected. |
| **FastAPI & Auth** | `backend/nexus/api/*`, `security/*` | Localhost REST & WebSocket server; constant-time bearer token check (`NEXUS_API_TOKEN` or `0600` local token file) on all state-changing routes; Fernet secret encryption and recursive log redaction. |
| **Durable EventBus** | `backend/nexus/core/event_bus.py` | Monotonic `sequence_number`, `event_id` deduplication, bounded subscriber queues (backpressure), ring-buffer snapshots, DB persistence hook, replay queries. |
| **ATLAS LangGraph** | `backend/nexus/agents/atlas.py` (Wave 3) | Supervisor state graph routing structured tasks across 6 divisions with bounded retries and schema validation. |
| **30 Logical Runtime Agents** | `backend/nexus/agents/*` (Wave 3) | Specialized division workers emitting 31 canonical `EventType` transitions across 19 `AgentState` values. |
| **Deterministic Risk Gate (`AEGIS`)** | `backend/nexus/risk/*` (Wave 2) | Isolated veto-only Python engine evaluating hard caps, equity/drawdown halts, trade frequency, spread/cost guards, and minimum net RR. |
| **Execution Engine & Broker Adapters** | `backend/nexus/execution/*`, `brokers/*` (Wave 2) | Idempotent order submission, SL/TP protection verification, reconciliation, paper/backtest simulator, and `sys_platform == "win32"` guarded MT5 IPC adapter. |
| **NineRouter Gateway** | `backend/nexus/llm/*` (Wave 3) | OpenAI-compatible HTTP client targeting `http://127.0.0.1:20128/v1` with tier routing, concurrency cap (3), timeout/retry, daily budget tracking, and prompt-injection framing. |
| **SQLite + DuckDB/Parquet** | `backend/nexus/db/*` | Dual-engine local storage (see `docs/DATABASE_SCHEMA.md` and `ADR-006`). |

---

## 3. Logical Agent Roster (31 Virtual Office Slots)

The architecture defines **`ATLAS`** (LangGraph Supervisor slot) plus **30 specialized logical runtime agents** organized across **6 divisions** (5 agents per division), implemented progressively starting in Wave 3:

| Division | Slots (5 Runtime Agents Each) | Primary Mandate |
| --- | --- | --- |
| **Orchestration Root** | `ATLAS` (LangGraph Supervisor — Slot 0) | Routes workflow DAGs, supervises task completion, handles retries & degradation. |
| `COMMAND` | `DISPATCH`, `CHRONOS`, `SENTINEL`, `LEDGER`, `ENVOY` | Task routing, session scheduling, system health watch, budget/token ledger, user Q&A synthesis. |
| `MARKET_INTELLIGENCE` | `SCOUT`, `MACRO`, `NEWS`, `PULSE`, `REGIME` | Bar-close market snapshots, macro calendar context, headline sentiment, volatility pulse, regime classification. |
| `STRATEGY_QUANT` | `VECTOR`, `GHOST`, `PHANTOM`, `FUSION`, `FORGE` | Quantitative indicators (`VECTOR`), ICT/SMC structure (`GHOST`), price-action/orderflow proxy (`PHANTOM`), confluence & `TradeProposal` synthesis (`FUSION`), backtest/ML research support (`FORGE`). |
| `RISK_MANAGEMENT` | `AEGIS`, `EXPOSURE`, `MARGIN`, `VOLGUARD`, `KILLSWITCH` | Mandatory deterministic veto gate (`AEGIS`), correlation/exposure check, margin buffer check, volatility throttling, circuit-breaker monitoring. |
| `EXECUTION_MONITORING` | `STRIKE`, `RADAR`, `SLIPPAGE`, `RECONCILE`, `BROKER` | Order routing (`STRIKE`), open position & SL/TP protection check (`RADAR`), fill-cost audit, broker state reconciliation, adapter telemetry. |
| `EVALUATION_QA` | `SCRIBE`, `METRIC`, `DRIFT`, `AUDITOR`, `TESTER` | Trading journal logging (`SCRIBE`), attribution & performance stats (`METRIC`), ML drift watch, audit/compliance checks, QA report generation. |

---

## 4. Event-Driven Trading Cycle Sequence

Every bar-close trading cycle executes through typed `EventEnvelope` messages with a shared `correlation_id` and `workflow_run_id`. `AEGIS` is a mandatory deterministic veto gate — neither `FUSION` nor `ATLAS` can invoke `STRIKE` directly.

```mermaid
sequenceDiagram
    autonumber
    participant BUS as "EventBus"
    participant SCOUT as "SCOUT (Market Intel)"
    participant VEC as "VECTOR (Quant)"
    participant GHO as "GHOST (ICT/SMC)"
    participant PHA as "PHANTOM (Price Action)"
    participant FUS as "FUSION (Synthesis)"
    participant AEG as "AEGIS (Deterministic Risk Gate)"
    participant STR as "STRIKE (Execution)"
    participant RAD as "RADAR (Position Monitor)"
    participant SCR as "SCRIBE (Journal)"
    participant MET as "METRIC (Analytics)"

    BUS->>SCOUT: "Bar-close / workflow.started"
    SCOUT->>BUS: "market.snapshot.created"
    par Parallel Analysis
        BUS->>VEC: "Analyze indicators & regime"
        BUS->>GHO: "Analyze liquidity & structure"
        BUS->>PHA: "Analyze price action & flow"
    end
    VEC-->>BUS: "signal.created (quant evidence)"
    GHO-->>BUS: "signal.created (ICT/SMC evidence)"
    PHA-->>BUS: "signal.created (PA evidence)"
    BUS->>FUS: "Collect evidence bundle"
    FUS->>BUS: "TradeProposal (16 required fields)"
    BUS->>AEG: "Submit proposal for mandatory check"
    alt Risk Approved
        AEG->>BUS: "risk.approved (sized lot + hard SL/TP)"
        BUS->>STR: "Authorized OrderRequest"
        STR->>BUS: "order.submitted -> order.filled"
        STR->>BUS: "position.opened"
        BUS->>RAD: "Verify broker SL/TP protection"
        alt Protection Confirmed
            RAD->>BUS: "protection.verified"
        else Protection Missing
            RAD->>BUS: "protection.failed + emergency close"
        end
        RAD->>BUS: "position.updated / position.closed"
    else Risk Vetoed
        AEG->>BUS: "risk.rejected (reason codes)"
    end
    par Post-Cycle Recording
        BUS->>SCR: "Persist trading_journal entry"
        BUS->>MET: "Update equity & KPI metrics"
    end
    MET-->>BUS: "workflow.completed"
```

---

## 5. Mode Isolation Architecture

Execution modes are enforced across configuration, database rows, API authorization, risk checks, and UI chrome. Promotion to live real-money modes (`CENT` or `STANDARD`) cannot occur through LLM output or accidental defaults.

```mermaid
flowchart LR
    subgraph MODES["AccountMode Isolation Boundary"]
        BT["BACKTEST (Active Default - Simulated Engine)"]
        DM["DEMO (Broker-Gated - MT5 Demo Only)"]
        CT["CENT (HARD LOCKED - Explicit Unlock Required)"]
        ST["STANDARD (HARD LOCKED - Explicit Unlock Required)"]
    end

    subgraph GUARDS["Enforced Separation Controls"]
        G1["Tagged on Every Table Row & EventEnvelope"]
        G2["Separate Account Balance, Equity & Drawdown State"]
        G3["Distinct Strategy Promotion & Risk Profile Thresholds"]
        G4["Server-Side Mode Guard Rejects Locked Mode Orders"]
        G5["UI TopBar Badges: BACKTEST / DEMO / CENT LOCKED / STANDARD LOCKED"]
    end

    subgraph ADAPTERS["Execution Target"]
        SIM["Local Zero-Lookahead Paper/Backtest Engine"]
        MT5D["MT5 Demo Account IPC (Windows Only)"]
        BLOCK["Hard Reject (HTTP 403 / risk.rejected)"]
    end

    BT --> G1
    DM --> G1
    CT --> G1
    ST --> G1

    G1 --> G2 --> G3 --> G4 --> G5

    BT --> SIM
    DM --> MT5D
    CT --> BLOCK
    ST --> BLOCK
```

### Default Safety Risk Parameters (`.env.example`)

| Parameter | Default Value | Purpose |
| --- | --- | --- |
| `RISK_DEFAULT_CAPITAL_USD` | `15.0` | Baseline micro-capital assumption |
| `RISK_PER_TRADE_PCT` | `0.5%` | Standard per-trade risk budget |
| `RISK_HARD_LIMIT_PCT` | `1.0%` | Absolute ceiling per trade (never exceeded) |
| `RISK_DAILY_LOSS_HALT_PCT` | `2.0%` | Halts new entries for the UTC trading day |
| `RISK_WEEKLY_LOSS_HALT_PCT` | `5.0%` | Halts new entries for the trading week |
| `RISK_MAX_DRAWDOWN_HALT_PCT` | `10.0%` | Global drawdown circuit breaker |
| `RISK_MAX_SIMULTANEOUS_POSITIONS` | `1` | Single-position exposure limit |
| `RISK_MAX_NEW_TRADES_PER_DAY` | `3` | Daily over-trading protection |
| `RISK_MIN_NET_RR` | `2.0` | Minimum reward-to-risk after spread/slippage/fees |

---

## 6. Deployment Topology & Migration Path

NEXUS develops and runs automated non-MT5 CI on Linux (Ubuntu 24.04.5 LTS), deploys initially on a local Windows laptop alongside MetaTrader 5 and NineRouter, and migrates cleanly to a dedicated Windows VPS with no architectural rewrite.

```mermaid
flowchart LR
    subgraph DEV["Stage 1: Linux Dev / CI VM (Current)"]
        D1["Ubuntu 24.04.5 LTS (4 vCPU, 15 GiB RAM)"]
        D2["FastAPI + SQLite + DuckDB + Next.js"]
        D3["Mock LLM Server + Paper/Backtest Engine"]
        D4["Headless Chrome E2E + Pytest + Vitest"]
    end

    subgraph WIN["Stage 2: Windows Local Laptop (Demo Validation)"]
        W1["Windows 10/11 Host (127.0.0.1 Loopback)"]
        W2["NEXUS Backend (uv) + Frontend (pnpm)"]
        W3["NineRouter Service (127.0.0.1:20128)"]
        W4["MT5 Terminal (Demo Account IPC)"]
    end

    subgraph VPS["Stage 3: Future Windows VPS (24/7 Operations)"]
        V1["Windows Server VPS (Static IP, Low Broker Latency)"]
        V2["NSSM / Windows Service Managed Processes"]
        V3["Automated SQLite Online Backups + Parquet Sync"]
        V4["Tailscale / WireGuard Private Admin Access"]
        V5["MT5 Terminal + Monitored NineRouter Service"]
    end

    DEV -->|"Git Push + Lockfiles (uv.lock, pnpm-lock.yaml)"| WIN
    WIN -->|"Same Monolith + Backed-Up data/ & .env"| VPS
```

### Migration Checklist (Laptop -> Windows VPS)

1. Verify `backend/uv.lock` and `frontend/pnpm-lock.yaml` install cleanly on the target Windows Server image.
2. Transfer encrypted `data/secrets.enc` + `data/.nexus.key` securely out-of-band (never via Git) and configure a fresh `NEXUS_API_TOKEN`.
3. Keep NEXUS bound to `127.0.0.1` behind a private VPN tunnel (WireGuard/Tailscale) — never expose ports `8000`, `3000`, or `20128` directly to the public internet.
4. Schedule SQLite online backups (`backup_sqlite()`) and verify WAL checkpointing + restore drill before enabling 24/7 demo trading.
5. Re-run broker symbol spec sync, minimum stop-distance checks, and demo SL/TP protection verification on the VPS MT5 instance.

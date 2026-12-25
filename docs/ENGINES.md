# docs/ENGINES.md — Deterministic Engines & Orchestration Flow

> **Location:** `backend/nexus/engines/` (**24** specialized engine modules + `__init__.py` = `25` files) + `backend/nexus/agents/atlas.py`
> **Design Principle:** Quantitative analysis, risk gating, sizing, execution, and backtesting are 100% deterministic. LLMs are strictly optional and isolated from `order_send` and risk approvals.

---

## 1. `M00_ATLAS` LangGraph Execution Flow

`ATLASOrchestrator` (`backend/nexus/agents/atlas.py`) compiles an 8-node LangGraph pipeline:

```mermaid
flowchart TD
    START(["Cycle Start (symbol, timeframe)"])
    MI["market_intel (SCOUT, WATCHER, VECTOR, CHRONOS, SENTINEL, MACRO*, PULSE*)"]
    SQ["strategy_quant (GHOST, PHANTOM, CANDLE, BLAZE, NOVA, HORIZON, REGIME, NEURON)"]
    SF["signal_fusion (B09_FUSION -> TradeProposal)"]
    RR["risk_review (C01_AEGIS: 18 Checks + HMAC Token)"]
    EX["execute (D01_STRIKE: 11 Pre-Flight Checks -> BrokerAdapter)"]
    REJ["record_rejection (Audit + EventBus)"]
    MON["monitor (D02_RADAR, D04_SYNC)"]
    EVAL["evaluate_journal (E02_METRIC*, E03_SCRIBE*, E04_ARGUS)"]

    START --> MI
    MI --> SQ
    SQ --> SF
    SF --> RR
    RR -- "APPROVED + Valid HMAC Token" --> EX
    RR -- "REJECTED / NO PROPOSAL" --> REJ
    EX --> MON
    REJ --> EVAL
    MON --> EVAL
```

*(`*` indicates selective optional LLM assistance; deterministic fallback runs cleanly when `LLM_ENABLED=false` or NineRouter is offline.)*

---

## 2. All 24 Engine Modules (`backend/nexus/engines/`)

| Module | Primary Class(es) | Responsibility |
| --- | --- | --- |
| `market_data.py` | `MarketDataEngine`, `FreshnessReport` | DuckDB/Parquet OHLCV reads, canonical `MarketSnapshot`, freshness & completeness validation |
| `session.py` | `SessionEngine`, `SessionContext` | Asia/London/NY sessions, DST transitions, holidays, kill zones, Silver Bullet windows |
| `economic_calendar.py` | `EconomicCalendarEngine`, `NewsFilterResult` | High-impact blackout windows, `is_calendar_fresh()` fail-closed staleness guard |
| `fundamental.py` | `FundamentalEngine`, `FundamentalSummaryResult` | Optional macro brief synthesis (`A04_MACRO`); reports `DEGRADED` offline |
| `sentiment.py` | `SentimentEngine`, `SentimentAssessmentResult` | Untrusted headline sentiment classification (`A05_PULSE`) via `prompt_guard` |
| `indicators.py` | `TechnicalIndicatorEngine`, `IndicatorConfig` | Causal EMA, SMA, RSI, MACD, ADX, ATR, Bollinger Bands, Stochastic, VWAP |
| `price_action.py` | `PriceActionAnalysis`, `SupportResistanceZone` | Swing points, S/R clustering, flips, breakout/retest, candlestick patterns |
| `market_structure.py` | `MarketStructureEngine`, `MarketStructureResult` | Causal internal/external swings, BOS, CHoCH, MSS state tracking |
| `liquidity.py` | `EqualLevel`, `LiquidityPool`, `LiquiditySweep` | EQH/EQL, BSL/SSL pools, sweeps, PDH/PDL, PWH/PWL, session ranges |
| `ict_smc.py` | `ICTSMCEngine`, `ICTSMCResult` | Zero-lookahead detection of all **26** `SECTION_14_CONCEPTS` (see [STRATEGIES.md](file:///home/antigravity/davidgbrils/Tradeai/docs/STRATEGIES.md)) |
| `signal_fusion.py` | `SignalFusionEngine`, `FusionDecision` | Deduplicates correlated factor families, builds typed `TradeProposal` objects |
| `position_sizing.py` | `PositionSizingEngine`, `PositionSizeResult` | Conservative `Decimal` lot sizing with step flooring and micro-capital (`$15`) checks |
| `sl_tp.py` | `SLTPEngine`, `SLTPValidationResult` | Structural SL/TP validation, broker stops/freeze levels, net cost-adjusted R:R |
| `portfolio.py` | `PortfolioEngine`, `PortfolioCheckResult` | Correlation legs, open-risk caps, forbids martingale/grid/averaging-down |
| `margin_cost.py` | `MarginCostEngine`, `CostBreakdown` | Required margin, free-margin buffer, spread, commission, slippage, swap |
| `risk.py` | `RiskPolicy` (`C01_AEGIS`) | Mandatory **18-check** deterministic gate issuing HMAC-signed `RiskDecision` tokens |
| `execution.py` | `ExecutionEngine` (`D01_STRIKE`) | Sole live/demo order executor enforcing **11 pre-flight checks** + idempotency + SL/TP recovery |
| `position_mgmt.py` | `TrackedPosition`, `BreakEvenRule`, `TrailingStopRule` | Active position protection (`D02_RADAR`), break-even, trailing stop, time-exit rules |
| `backtest.py` | `BacktestEngine`, `BacktestRunResult` | Causal event-driven bar simulator calling `SimulatedBrokerAdapter` only |
| `optimization.py` | `OptimizationEngine`, `DetailedMonteCarloResult` | Grid search, walk-forward, Monte Carlo, cost sensitivity, strategy comparison |
| `ml.py` | `MLEngine`, `DataLeakageError`, `ModelIntegrityError` | LogReg / RandomForest / XGBoost training, dual SHA-256 `joblib` guard, drift monitoring |
| `evaluation.py` | `PerformanceEvaluationEngine`, `EvaluationReport` | Deterministic KPIs (`E02_METRIC`) + optional LLM narrative |
| `journal.py` | `TradingJournalEngine` | Structured trade/rejection chronicler (`E03_SCRIBE`) persisted to `trading_journal` |
| `office_events.py` | `OfficeEventEngine`, `ReadOnlyOfficeReplayEvent` | Decoupled event-to-office projection & `read_only=true` replay builder |

*(Note: `backend/nexus/engines/` contains `25` `.py` files total: `24` specialized engine modules + `__init__.py`.)*

---

## 3. `C01_AEGIS` — 18 Deterministic Risk Checks (`risk.py`)

Loss-limit percentages (`2%` daily, `5%` weekly, `10%` max DD) are **halt policies** blocking new entries once breached—not guarantees against realized losses from gaps or slippage.

| # | Check ID | Purpose |
| ---: | --- | --- |
| 1 | `kill_switch_inactive` | Rejects all entries if emergency kill switch is engaged |
| 2 | `account_mode_allowed` | Verifies active `AccountMode` matches `ModeGuard` (live locks honored) |
| 3 | `symbol_trade_permission` | Enforces allowed-symbol allow-list (`EURUSD`, `GBPUSD`, `XAUUSD` default) |
| 4 | `proposal_fields_and_expiry` | Validates prices, side, volume, and non-expired proposal TTL |
| 5 | `market_data_freshness` | Fails closed on stale ticks/bars (`max_data_age_seconds=300.0`) |
| 6 | `market_data_completeness` | Checks bid/ask/symbol spec completeness |
| 7 | `spread_filter` | Rejects entries exceeding `max_spread_points` (`30.0` default) |
| 8 | `news_blackout_and_freshness` | Enforces high-impact blackout window and calendar freshness |
| 9 | `stops_and_freeze_level` | Enforces mandatory SL/TP and broker stops/freeze distances |
| 10 | `net_risk_reward` | Enforces cost-adjusted net R:R (`>= 2.0` default) |
| 11 | `position_sizing_and_hard_limit` | `Decimal` lot sizing (`0.5%` default, `1.0%` hard cap) |
| 12 | `margin_and_free_buffer` | Validates required margin and `min_free_margin_buffer_pct` (`20.0%`) |
| 13 | `max_simultaneous_positions` | Caps open positions (`1` default) |
| 14 | `portfolio_exposure_and_correlation` | Caps open risk (`1.0%`) & correlated positions (`1`) |
| 15 | `daily_loss_halt` | Halts new entries at `2.0%` daily loss |
| 16 | `weekly_loss_halt` | Halts new entries at `5.0%` weekly loss |
| 17 | `max_drawdown_halt` | Halts new entries at `10.0%` peak-to-trough DD |
| 18 | `frequency_cooldown_and_anti_patterns` | Caps `3` new trades/day; blocks martingale, grid, averaging down, SL widening |

**Token Binding (Fixed in Wave 8):** `ATLASOrchestrator._verify_risk_decision_token(decision, proposal)` binds `proposal_id`, `volume`, `sl`, `tp`, `symbol`, `side`, and `require_approved=True` against `AEGIS`'s HMAC signature.

---

## 4. `D01_STRIKE` — 11 Pre-Flight Execution Checks (`execution.py`)

Before calling `broker.order_send()`, `ExecutionEngine` runs:
1. Account mode check (`ModeGuard` validation)
2. Account identity match
3. Strategy status / version check (`BASELINE_VALIDATED` gating)
4. Proposal expiration check
5. Market data freshness check
6. Risk approval check (HMAC-signed `RiskDecision` token verification)
7. Live price, cost, lot, margin, SL, TP recomputation sanity check
8. Broker `order_check(request)` pass
9. Duplicate order idempotency key check
10. Emergency stop / `pause_new_entries` / service / strategy control flags
11. Protective SL/TP presence check

---

## 5. Measured CPU-Only Performance Benchmarks (`QA_REPORT.md`)

Measured on Ubuntu 24.04 (`4` vCPUs, `15 GiB` RAM, CPU-only, `LLM_ENABLED=false`, temp SQLite DB):

| Benchmark | Parameters | Median / Duration | Peak RSS |
| --- | --- | --- | ---: |
| `DuckDBMarketStore.read_ohlcv` | `EURUSD M15`, `1,000` rows | warm median **`54.79 ms`** (cold `184.50 ms`) | `199.96 MB` |
| `DuckDBMarketStore.read_ohlcv` | `EURUSD H1`, `3,096` rows | warm median **`56.90 ms`** (cold `59.34 ms`) | `199.96 MB` |
| `ICTSMCEngine.analyze` | `EURUSD H1`, `500` bars | median **`147.35 ms`** | `199.96 MB` |
| `BacktestEngine.run` (`ema_trend_following`) | `EURUSD M15`, `500` bars (`SYNTHETIC_SEED_DATA`) | **`3,366.84 ms`** (`3.37 s`) | `228.36 MB` |
| `BacktestEngine.run` (`ict_2022_model`) | `EURUSD M15`, `500` bars (`SYNTHETIC_SEED_DATA`) | **`5,635.10 ms`** (`5.64 s`) | `231.77 MB` |
| `MLEngine.train_and_register` (`logistic_regression`) | `EURUSD M15`, `1,500` rows, `n_splits=3` | **`2,834.26 ms`** (`2.83 s`) | `318.59 MB` |
| `MLEngine.train_and_register` (`random_forest`) | `EURUSD M15`, `1,500` rows, `n_splits=3` | **`6,751.37 ms`** (`6.75 s`) | `322.40 MB` |
| `ATLASOrchestrator.run_cycle` | `EURUSD M15`, `LLM_ENABLED=false` | median **`635.16 ms`** | `377.59 MB` |
| Standalone backend runtime idle | After `await runtime.startup()` (31 agents, 15 strategies) | — | **`357.52 MB`** |

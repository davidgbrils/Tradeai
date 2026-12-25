# docs/AGENT_ROSTER.md — Permanent 31-Agent Roster & Workflow Categories

> **Source of Truth:** [roster.py](file:///home/antigravity/davidgbrils/Tradeai/backend/nexus/agents/roster.py) & [workflow_engine.py](file:///home/antigravity/davidgbrils/Tradeai/backend/nexus/agents/workflow_engine.py)
> **Totals:** **31** permanent logical runtime agents (`M00_ATLAS` + 30 specialists across 6 divisions) · **5** critical non-disableable · **5** selective-LLM agents · **26** deterministic/observer agents.

---

## 1. Critical & Selective-LLM Summary

- **Critical Non-Disableable Agents (`is_critical=True`, `can_be_disabled=False` — 5):**
  `M00_ATLAS`, `C01_AEGIS`, `D01_STRIKE`, `D02_RADAR`, `E04_ARGUS`
- **Selective-LLM Agents (`uses_llm=True` — 5):**
  | Agent ID | Model Slot | Runtime Kind | Degradation When Offline |
  | --- | --- | --- | --- |
  | `M00_ATLAS` | `orchestrator` | `ORCHESTRATOR` | Runs deterministic LangGraph orchestration |
  | `A04_MACRO` | `reasoning` | `LLM_ASSISTED` | Reports `DEGRADED`, omits narrative macro synthesis |
  | `A05_PULSE` | `sentiment` | `LLM_ASSISTED` | Reports `DEGRADED`, omits LLM sentiment classification |
  | `E02_METRIC` | `evaluation` | `HYBRID` | Computes exact quant metrics deterministically; skips narrative |
  | `E03_SCRIBE` | `fast` | `HYBRID` | Persists structured journal entries; skips narrative summary |

All other **26** agents execute strictly deterministically with zero LLM dependency.

---

## 2. Full 31-Agent Roster by Division

### Command (1) — `command_room` (`Command Bridge`)
| Agent ID | Codename | Role | Runtime | Critical | LLM Slot | Desk | Inputs → Outputs |
| --- | --- | --- | --- | :---: | --- | --- | --- |
| `M00_ATLAS` | `ATLAS` | Master Runtime Orchestrator | `ORCHESTRATOR` | **Yes** | `orchestrator` | `desk_m00` | `market_request`, `workflow_definition`, `operator_command` → `cycle_report`, `meeting_summary`, `agent_tasks` |

### Market Intelligence (8) — `market_intel_room` (`Market Intelligence Floor`)
| Agent ID | Codename | Role | Runtime | Critical | LLM Slot | Desk | Inputs → Outputs |
| --- | --- | --- | --- | :---: | --- | --- | --- |
| `A01_SCOUT` | `SCOUT` | OHLCV Data & Snapshot Collector | `DETERMINISTIC` | No | — | `desk_a01` | `symbol`, `timeframe` → `market_snapshot`, `ohlcv_bars` |
| `A02_WATCHER` | `WATCHER` | Freshness, Spread & Volatility Monitor | `DETERMINISTIC` | No | — | `desk_a02` | `market_snapshot`, `ohlcv_bars` → `freshness_report`, `volatility_alert` |
| `A03_VECTOR` | `VECTOR` | Multi-Timeframe Bundle Synchronizer | `DETERMINISTIC` | No | — | `desk_a03` | `symbol`, `timeframes` → `mtf_bundle` |
| `A04_MACRO` | `MACRO` | Macro & Fundamental Context Analyst | `LLM_ASSISTED` | No | `reasoning` | `desk_a04` | `symbol`, `economic_events` → `macro_brief`, `signal_evidence` |
| `A05_PULSE` | `PULSE` | News & Sentiment Pulse Analyst | `LLM_ASSISTED` | No | `sentiment` | `desk_a05` | `symbol`, `headlines` → `sentiment_brief`, `signal_evidence` |
| `A06_CHRONOS` | `CHRONOS` | Trading Session & Kill-Zone Analyst | `DETERMINISTIC` | No | — | `desk_a06` | `timestamp_utc` → `session_context`, `signal_evidence` |
| `A07_SENTINEL` | `SENTINEL` | Economic Calendar & Blackout Guard | `DETERMINISTIC` | No | — | `desk_a07` | `symbol`, `timestamp_utc` → `news_filter_result` |
| `A08_ORBIT` | `ORBIT` | Cross-Asset & Correlation Monitor | `DETERMINISTIC` | No | — | `desk_a08` | `symbol`, `open_positions` → `correlation_context` |

### Strategy & Quant (9) — `strategy_quant_room` (`Strategy & Quant Lab`)
| Agent ID | Codename | Role | Runtime | Critical | LLM Slot | Desk | Inputs → Outputs |
| --- | --- | --- | --- | :---: | --- | --- | --- |
| `B01_GHOST` | `GHOST` | ICT / SMC Concept Specialist | `DETERMINISTIC` | No | — | `desk_b01` | `ohlcv_bars`, `session_context` → `ict_smc_result`, `signal_evidence` |
| `B02_PHANTOM` | `PHANTOM` | Market Structure & Liquidity Specialist | `DETERMINISTIC` | No | — | `desk_b02` | `ohlcv_bars` → `structure_result`, `liquidity_result`, `signal_evidence` |
| `B03_CANDLE` | `CANDLE` | Price Action & S/R Analyst | `DETERMINISTIC` | No | — | `desk_b03` | `ohlcv_bars` → `price_action_result`, `signal_evidence` |
| `B04_BLAZE` | `BLAZE` | Trend & Momentum Indicator Analyst | `DETERMINISTIC` | No | — | `desk_b04` | `ohlcv_bars` → `indicator_summary`, `signal_evidence` |
| `B05_NOVA` | `NOVA` | Volatility & Mean-Reversion Analyst | `DETERMINISTIC` | No | — | `desk_b05` | `ohlcv_bars`, `indicator_summary` → `mean_reversion_signal`, `signal_evidence` |
| `B06_HORIZON` | `HORIZON` | Higher-Timeframe Bias Analyst | `DETERMINISTIC` | No | — | `desk_b06` | `mtf_bundle` → `htf_bias`, `signal_evidence` |
| `B07_REGIME` | `REGIME` | Market Regime Classifier | `DETERMINISTIC` | No | — | `desk_b07` | `ohlcv_bars` → `regime_label` |
| `B08_NEURON` | `NEURON` | ML Inference & Drift Specialist | `DETERMINISTIC` | No | — | `desk_b08` | `ohlcv_bars`, `symbol`, `timeframe` → `ml_prediction`, `signal_evidence` |
| `B09_FUSION` | `FUSION` | Typed Signal Fusion & Proposal Builder | `DETERMINISTIC` | No | — | `desk_b09` | `signal_evidences`, `proposal_params` → `fusion_decision`, `trade_proposal` |

### Risk Management (5) — `risk_room` (`Risk Citadel`)
| Agent ID | Codename | Role | Runtime | Critical | LLM Slot | Desk | Inputs → Outputs |
| --- | --- | --- | --- | :---: | --- | --- | --- |
| `C01_AEGIS` | `AEGIS` | Independent Deterministic Risk Gate | `DETERMINISTIC` | **Yes** | — | `desk_c01` | `trade_proposal`, `account_info`, `symbol_spec`, `market_snapshot` → `signed_risk_decision` |
| `C02_SCALE` | `SCALE` | Position Sizing Specialist (`Decimal`) | `DETERMINISTIC` | No | — | `desk_c02` | `account_info`, `symbol_spec`, `entry_price`, `stop_loss` → `position_size_result` |
| `C03_ANCHOR` | `ANCHOR` | Stop-Loss / Take-Profit Validator | `DETERMINISTIC` | No | — | `desk_c03` | `trade_proposal`, `symbol_spec` → `sl_tp_validation` |
| `C04_BALANCE` | `BALANCE` | Portfolio & Anti-Pattern Guard | `DETERMINISTIC` | No | — | `desk_c04` | `trade_proposal`, `open_positions` → `portfolio_check_result` |
| `C05_MARGIN` | `MARGIN` | Margin & Transaction Cost Auditor | `DETERMINISTIC` | No | — | `desk_c05` | `account_info`, `symbol_spec`, `volume` → `margin_cost_result` |

### Execution & Monitoring (4) — `execution_room` (`Execution Desk`)
| Agent ID | Codename | Role | Runtime | Critical | LLM Slot | Desk | Inputs → Outputs |
| --- | --- | --- | --- | :---: | --- | --- | --- |
| `D01_STRIKE` | `STRIKE` | Fail-Closed Sole Order Executor | `DETERMINISTIC` | **Yes** | — | `desk_d01` | `trade_proposal`, `signed_risk_decision` → `execution_report` |
| `D02_RADAR` | `RADAR` | Active Position & Protection Monitor | `DETERMINISTIC` | **Yes** | — | `desk_d02` | `broker_positions`, `market_ticks` → `management_actions` |
| `D03_GUARD` | `GUARD` | Operational Lock & Control Watchdog | `DETERMINISTIC` | No | — | `desk_d03` | `account_mode`, `control_state` → `guard_status` |
| `D04_SYNC` | `SYNC` | Broker Reconciliation Coordinator | `DETERMINISTIC` | No | — | `desk_d04` | `broker_positions`, `internal_positions` → `reconciliation_report` |

### Evaluation & QA (4) — `eval_qa_room` (`Evaluation & QA Suite`)
| Agent ID | Codename | Role | Runtime | Critical | LLM Slot | Desk | Inputs → Outputs |
| --- | --- | --- | --- | :---: | --- | --- | --- |
| `E01_REPLAY` | `REPLAY` | Zero-Lookahead Backtest Engineer | `DETERMINISTIC` | No | — | `desk_e01` | `backtest_request` → `backtest_result` |
| `E02_METRIC` | `METRIC` | Performance & Diagnostics Analyst | `HYBRID` | No | `evaluation` | `desk_e02` | `trades`, `risk_rejections`, `agent_latencies` → `evaluation_report` |
| `E03_SCRIBE` | `SCRIBE` | Trading Journal & Audit Chronicler | `HYBRID` | No | `fast` | `desk_e03` | `trade_proposal`, `risk_decision`, `execution_report` → `journal_entry` |
| `E04_ARGUS` | `ARGUS` | Runtime Safety & QA Auditor | `OBSERVER` | **Yes** | — | `desk_e04` | `cycle_context`, `runtime_state` → `qa_report` |

> **Alias Resolution:** `get_roster_entry()` accepts full ID (`C01_AEGIS`), prefix (`C01`), or codename (`AEGIS`).
> **Shared War Room:** `meeting_room` hosts structured agent meetings persisted in SQLite (`GET/POST /api/v1/agents/meetings`).

---

## 3. Workflow Editor 18 Node Categories

From `NodeCategory` in [workflow_engine.py](file:///home/antigravity/davidgbrils/Tradeai/backend/nexus/agents/workflow_engine.py):

| # | Category | Schema `node_type` | Default Agent |
| ---: | --- | --- | --- |
| 1 | `TRIGGER` | `TRIGGER` | — |
| 2 | `MARKET_DATA` | `AGENT` | `A01_SCOUT` |
| 3 | `TECHNICAL_ANALYSIS` | `AGENT` | `B04_BLAZE` |
| 4 | `ICT_SMC` | `AGENT` | `B01_GHOST` |
| 5 | `PRICE_ACTION` | `AGENT` | `B03_CANDLE` |
| 6 | `FUNDAMENTAL` | `AGENT` | `A04_MACRO` |
| 7 | `NEWS` | `AGENT` | `A07_SENTINEL` |
| 8 | `SENTIMENT` | `AGENT` | `A05_PULSE` |
| 9 | `MACHINE_LEARNING` | `AGENT` | `B08_NEURON` |
| 10 | `STRATEGY` | `AGENT` | `B04_BLAZE` |
| 11 | `CONDITIONAL` | `CONDITION` | — |
| 12 | `SIGNAL_FUSION` | `AGENT` | `B09_FUSION` |
| 13 | `RISK` | `RISK_GATE` | `C01_AEGIS` |
| 14 | `EXECUTION` | `EXECUTION` | `D01_STRIKE` |
| 15 | `MONITORING` | `AGENT` | `D02_RADAR` |
| 16 | `JOURNAL` | `SINK` | `E03_SCRIBE` |
| 17 | `EVALUATION` | `SINK` | `E02_METRIC` |
| 18 | `NOTIFICATION` | `SINK` | `E04_ARGUS` |

**Validation Guards:** `WorkflowEngine` and frontend `workflowUtils.ts` reject:
- Any path to `EXECUTION` bypassing `RISK` (`RISK_GATE_BYPASS`, including diamond partial bypasses).
- Cycles (`CYCLE_DETECTED`).
- Forbidden code-execution keys/literals (`CODE_INJECTION_BLOCKED`).

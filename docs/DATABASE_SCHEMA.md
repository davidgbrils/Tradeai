# DATABASE_SCHEMA.md — NEXUS Persistence Specification

> **Dual-Engine Local Storage:** SQLite 3 (WAL mode, 33 operational tables) + DuckDB / Parquet (analytical OHLCV & tick datasets)
> **Default SQLite Path:** `data/nexus.db` (`NEXUS_DB_PATH`)
> **Default Parquet Root:** `data/market` (`NEXUS_PARQUET_DIR`)
> **Migrations:** Alembic (`backend/alembic/versions/0001_initial_nexus_schema.py`)

---

## 1. Storage Split Overview

| Store | Engine | Workload | Why Separate |
| --- | --- | --- | --- |
| **Operational & Audit State** | SQLite 3 (`WAL`, `foreign_keys=ON`, `busy_timeout=5000`) | Transactional CRUD, orders, risk decisions, agent runs, LLM logs, event replay, Virtual Office config | Strong ACID guarantees, foreign-key integrity, simple single-file backup |
| **Historical & Tick Market Data** | DuckDB + Apache Parquet | Append-heavy OHLCV bars, tick streams, multi-year backtest scans, vectorized feature joins | Columnar compression and fast scans without blocking SQLite writers |
| **ML Artifacts & Secrets** | Local filesystem (`data/models/`, `data/secrets.enc`) | Serialized models (`scikit-learn`/`XGBoost`) + Fernet-encrypted credentials | Binary blobs & keys stay out of relational tables and Git |

---

## 2. SQLite Table Inventory (33 Tables)

All 33 tables are created and versioned via SQLAlchemy 2.0 Declarative models (`backend/nexus/db/models.py`) and Alembic migration `0001_initial_nexus_schema.py`. All timestamps are stored in UTC ISO-8601 format; monetary/price fields avoid lossy rounding; mode-scoped tables carry `account_mode` (`BACKTEST`, `DEMO`, `CENT`, `STANDARD`) for strict isolation.

### 2.1 Accounts, Market Catalog & Strategy Governance (6 Tables)

| # | Table | Purpose | Key Columns / Relationships | Primary Indexes |
| --- | --- | --- | --- | --- |
| 1 | `accounts` | Mode-isolated trading accounts (`BACKTEST`, `DEMO`, locked `CENT`/`STANDARD`) | `id` (PK), `account_mode`, `broker_name`, `login_ref`, `currency`, `initial_balance`, `balance`, `equity`, `leverage`, `is_locked`, `is_active`, `created_at`, `updated_at` | `account_mode`, `is_active` |
| 2 | `symbols` | Tradeable instrument specs synced from broker or seed catalog | `id` (PK), `symbol` (UQ), `asset_class`, `base_currency`, `quote_currency`, `digits`, `point`, `contract_size`, `min_lot`, `max_lot`, `lot_step`, `spread_typical`, `stops_level`, `data_source_type`, `updated_at` | `symbol`, `asset_class` |
| 3 | `strategies` | Master registry of trading strategies and governance status | `id` (PK), `strategy_key` (UQ), `name`, `description`, `status` (`BASELINE_VALIDATED`/`EXPERIMENTAL`/`DISABLED`), `active_version_id` (FK), `created_at`, `updated_at` | `strategy_key`, `status` |
| 4 | `strategy_versions` | Immutable versioned strategy definitions & parameter snapshots | `id` (PK), `strategy_id` (FK -> `strategies`), `version`, `parameters_json`, `rules_spec_json`, `promoted_by`, `validation_summary_json`, `created_at` | `(strategy_id, version)` UQ |
| 5 | `workflows` | LangGraph / React Flow workflow DAG registry | `id` (PK), `workflow_key` (UQ), `name`, `description`, `is_active`, `active_version_id` (FK), `created_at`, `updated_at` | `workflow_key`, `is_active` |
| 6 | `workflow_versions` | Immutable versioned node/edge graph specs | `id` (PK), `workflow_id` (FK -> `workflows`), `version`, `nodes_json`, `edges_json`, `validation_status`, `created_at` | `(workflow_id, version)` UQ |

### 2.2 Agent Runtime, Orchestration & Comms (5 Tables)

| # | Table | Purpose | Key Columns / Relationships | Primary Indexes |
| --- | --- | --- | --- | --- |
| 7 | `agents` | Registry of `ATLAS` + 30 logical runtime agents across 6 divisions | `id` (PK), `agent_id` (UQ), `name`, `division`, `role`, `current_state` (19 `AgentState` values), `is_deterministic`, `is_enabled`, `last_heartbeat_at`, `created_at` | `agent_id`, `division`, `current_state` |
| 8 | `agent_configurations` | Mutable runtime config overrides per agent (model tier, timeouts, prompts) | `id` (PK), `agent_id` (FK -> `agents`), `config_version`, `model_tier`, `system_prompt`, `max_tokens`, `temperature`, `timeout_seconds`, `extra_json`, `updated_at` | `agent_id`, `(agent_id, config_version)` |
| 9 | `agent_runs` | Execution trace for every agent invocation | `id` (PK), `run_id` (UQ), `agent_id` (FK), `task_id` (FK nullable), `workflow_run_id`, `correlation_id`, `status`, `input_ref`, `output_ref`, `error_code`, `latency_ms`, `model_id`, `token_usage_json`, `started_at`, `completed_at` | `workflow_run_id`, `correlation_id`, `agent_id`, `started_at` |
| 10 | `agent_messages` | Structured inter-agent messages emitted during workflows & reviews | `id` (PK), `message_id` (UQ), `correlation_id`, `workflow_run_id`, `from_agent_id`, `to_agent_id`, `message_type`, `payload_json`, `created_at` | `correlation_id`, `from_agent_id`, `to_agent_id`, `created_at` |
| 11 | `tasks` | Queued, assigned, active, and completed task records | `id` (PK), `task_id` (UQ), `parent_task_id` (nullable), `correlation_id`, `workflow_run_id`, `assigned_agent_id` (FK), `task_type`, `priority`, `status`, `payload_json`, `result_json`, `error_code`, `created_at`, `updated_at` | `status`, `assigned_agent_id`, `workflow_run_id`, `correlation_id` |

### 2.3 Signals, Proposals, Risk Gate & Execution (7 Tables)

| # | Table | Purpose | Key Columns / Relationships | Primary Indexes |
| --- | --- | --- | --- | --- |
| 12 | `market_snapshots` | Bar-close market state snapshots with data provenance tags | `id` (PK), `snapshot_id` (UQ), `symbol`, `timeframe`, `bar_timestamp_utc`, `ohlcv_json`, `spread`, `session_name`, `indicators_json`, `data_source_type`, `created_at` | `(symbol, timeframe, bar_timestamp_utc)`, `data_source_type` |
| 13 | `signals` | Evidence-backed directional or `NO_TRADE` signals from analysis agents | `id` (PK), `signal_id` (UQ), `correlation_id`, `agent_id`, `strategy_id` (nullable), `symbol`, `timeframe`, `action` (`BUY`/`SELL`/`HOLD`/`NO_TRADE`), `confidence`, `evidence_json`, `market_snapshot_id`, `account_mode`, `created_at` | `symbol`, `account_mode`, `correlation_id`, `created_at` |
| 14 | `trade_proposals` | Complete 16-field `TradeProposal` records awaiting/completed risk review | `id` (PK), `proposal_id` (UQ), `strategy_id`, `strategy_version`, `symbol`, `side`, `entry_type`, `proposed_entry`, `stop_loss`, `take_profit`, `planned_rr`, `estimated_costs`, `market_snapshot_id`, `evidence_json`, `invalidation_condition`, `expiration_time`, `risk_approval_status`, `execution_mode`, `correlation_id`, `created_at` | `execution_mode`, `risk_approval_status`, `symbol`, `created_at` |
| 15 | `risk_decisions` | Immutable deterministic `AEGIS` approval or veto records with check breakdown | `id` (PK), `decision_id` (UQ), `proposal_id` (FK -> `trade_proposals`), `account_mode`, `approved` (bool), `approved_lot_size`, `risk_amount_usd`, `risk_pct`, `checks_json`, `rejection_reasons_json`, `risk_profile_snapshot_json`, `decided_at` | `proposal_id`, `account_mode`, `approved`, `decided_at` |
| 16 | `orders` | Order submission lifecycle (intent -> broker ticket -> fill/reject/cancel) | `id` (PK), `order_id` (UQ), `client_order_id` (UQ idempotency key), `broker_ticket`, `proposal_id` (FK), `decision_id` (FK), `account_id` (FK), `account_mode`, `symbol`, `side`, `order_type`, `volume`, `requested_price`, `stop_loss`, `take_profit`, `status`, `error_code`, `submitted_at`, `updated_at` | `account_mode`, `status`, `broker_ticket`, `symbol` |
| 17 | `deals` | Immutable executed fill records (entry, partial, exit, fees, swap) | `id` (PK), `deal_id` (UQ), `broker_deal_ticket`, `order_id` (FK -> `orders`), `account_id` (FK), `account_mode`, `symbol`, `side`, `volume`, `fill_price`, `commission`, `swap`, `slippage`, `realized_pnl`, `executed_at` | `order_id`, `account_mode`, `symbol`, `executed_at` |
| 18 | `positions` | Open and closed position state + broker protection verification | `id` (PK), `position_id` (UQ), `broker_position_ticket`, `account_id` (FK), `account_mode`, `symbol`, `side`, `volume`, `open_price`, `current_price`, `stop_loss`, `take_profit`, `protection_status`, `unrealized_pnl`, `realized_pnl`, `status`, `opened_at`, `closed_at`, `updated_at` | `account_mode`, `status`, `symbol`, `protection_status` |

### 2.4 Journaling, Equity & Quant Research (6 Tables)

| # | Table | Purpose | Key Columns / Relationships | Primary Indexes |
| --- | --- | --- | --- | --- |
| 19 | `trading_journal` | Human & `SCRIBE` post-trade narrative, tags, lessons, and error attribution | `id` (PK), `entry_id` (UQ), `account_mode`, `proposal_id` (nullable), `position_id` (nullable), `symbol`, `strategy_id`, `summary`, `rationale`, `lessons_json`, `tags_json`, `created_at`, `updated_at` | `account_mode`, `symbol`, `strategy_id`, `created_at` |
| 20 | `equity_snapshots` | Periodic balance/equity/drawdown time-series per account mode | `id` (PK), `account_id` (FK), `account_mode`, `balance`, `equity`, `margin_used`, `free_margin`, `drawdown_pct`, `snapshot_at` | `(account_id, snapshot_at)`, `account_mode` |
| 21 | `backtest_runs` | Backtest, walk-forward, and Monte Carlo run configs + summary KPIs | `id` (PK), `run_id` (UQ), `strategy_id` (FK), `strategy_version_id` (FK nullable), `symbol`, `timeframe`, `data_source_type`, `date_from`, `date_to`, `parameters_json`, `cost_model_json`, `metrics_json`, `status`, `started_at`, `completed_at` | `strategy_id`, `status`, `data_source_type`, `started_at` |
| 22 | `backtest_trades` | Simulated individual trades produced by a `backtest_runs` job | `id` (PK), `run_id` (FK -> `backtest_runs`), `symbol`, `side`, `entry_time`, `exit_time`, `entry_price`, `exit_price`, `stop_loss`, `take_profit`, `volume`, `gross_pnl`, `costs`, `net_pnl`, `rr_realized`, `exit_reason` | `run_id`, `entry_time` |
| 23 | `model_versions` | Registered ML models (`scikit-learn`/`XGBoost`), metrics, artifact paths, drift flags | `id` (PK), `model_version_id` (UQ), `model_family`, `target_symbol`, `timeframe`, `feature_schema_json`, `training_metrics_json`, `validation_metrics_json`, `artifact_path`, `data_source_type`, `status`, `drift_score`, `created_at` | `model_family`, `status`, `target_symbol` |
| 24 | `economic_events` | Scheduled macro releases for volatility windows & news blackout checks | `id` (PK), `event_key` (UQ), `currency`, `title`, `impact`, `scheduled_at_utc`, `actual`, `forecast`, `previous`, `source`, `updated_at` | `scheduled_at_utc`, `currency`, `impact` |

### 2.5 LLM Gateway, Observability, Audit & QA (5 Tables)

| # | Table | Purpose | Key Columns / Relationships | Primary Indexes |
| --- | --- | --- | --- | --- |
| 25 | `llm_requests` | Redacted prompt/completion metadata, latency, retries & error status per call | `id` (PK), `request_id` (UQ), `correlation_id`, `agent_id`, `provider`, `model_id`, `model_tier`, `prompt_tokens`, `completion_tokens`, `total_tokens`, `estimated_cost_usd`, `latency_ms`, `retry_count`, `status`, `error_code`, `created_at` | `correlation_id`, `agent_id`, `model_id`, `created_at` |
| 26 | `llm_usage` | Daily/model aggregated LLM token & budget usage rollups | `id` (PK), `usage_date`, `provider`, `model_id`, `agent_id` (nullable), `request_count`, `error_count`, `prompt_tokens`, `completion_tokens`, `total_cost_usd`, `updated_at` | `(usage_date, provider, model_id, agent_id)` UQ |
| 27 | `system_events` | Persisted `EventEnvelope` stream (31 canonical `EventType`s) for replay | `id` (PK), `event_id` (UQ), `sequence_number` (UQ monotonic), `correlation_id`, `workflow_run_id`, `task_id`, `agent_id`, `parent_task_id`, `event_type`, `account_mode`, `symbol`, `status`, `input_ref`, `output_ref`, `error_code`, `latency_ms`, `model_id`, `token_usage_json`, `schema_version`, `payload_json`, `timestamp_utc` | `sequence_number`, `event_type`, `correlation_id`, `timestamp_utc` |
| 28 | `audit_logs` | Immutable security & operational audit log (secrets recursively redacted) | `id` (PK), `audit_id` (UQ), `actor`, `action`, `resource_type`, `resource_id`, `account_mode`, `severity`, `details_redacted_json`, `client_ip`, `created_at` | `action`, `severity`, `created_at` |
| 29 | `qa_reports` | Automated runtime, DB integrity, risk-gate & test QA report snapshots | `id` (PK), `report_id` (UQ), `suite_name`, `status` (`PASS`/`WARN`/`FAIL`), `checks_passed`, `checks_failed`, `summary_json`, `created_at` | `suite_name`, `status`, `created_at` |

### 2.6 Virtual Office HQ (4 Tables)

| # | Table | Purpose | Key Columns / Relationships | Primary Indexes |
| --- | --- | --- | --- | --- |
| 30 | `office_layouts` | Persisted room geometry, desks, meeting zones & theme definitions | `id` (PK), `layout_id` (UQ), `name`, `theme`, `width`, `height`, `rooms_json`, `furniture_json`, `is_active`, `updated_at` | `is_active`, `layout_id` |
| 31 | `character_configurations` | Avatar appearance, desk assignment, division tint & label for all 31 slots | `id` (PK), `agent_id` (UQ), `display_name`, `division`, `desk_id`, `room_id`, `sprite_key`, `accent_color`, `metadata_json`, `updated_at` | `agent_id`, `division` |
| 32 | `asset_manifest` | Registered PixiJS sprite/tileset/audio asset metadata & integrity hashes | `id` (PK), `asset_key` (UQ), `asset_type`, `path`, `sha256`, `version`, `metadata_json`, `created_at` | `asset_key`, `asset_type` |
| 33 | `office_event_replay` | Compact replay timeline rows linking office animation state to `system_events` | `id` (PK), `event_id` (UQ), `sequence_number` (FK/index), `agent_id`, `event_type`, `target_state`, `room_id`, `meeting_group_id`, `animation_hint`, `timestamp_utc` | `sequence_number`, `agent_id`, `timestamp_utc` |

---

## 3. DuckDB & Parquet Market Data Layout

Managed by `backend/nexus/db/duckdb_store.py`. All datasets carry `data_source_type` (`SYNTHETIC_SEED_DATA`, `BROKER_HISTORICAL`, `BROKER_LIVE`, `CSV_IMPORT`, `PARQUET_IMPORT`) in directory partitioning or column metadata so synthetic bars can never contaminate real broker analytics.

```text
data/market/
├── ohlcv/
│   └── source=<DATA_SOURCE_TYPE>/
│       └── symbol=<SYMBOL>/
│           └── timeframe=<TF>/
│               └── year=<YYYY>/
│                   └── part-<YYYY>-<MM>.parquet
├── ticks/
│   └── source=<DATA_SOURCE_TYPE>/
│       └── symbol=<SYMBOL>/
│           └── date=<YYYY-MM-DD>/
│               └── ticks.parquet
└── catalog.duckdb   # Optional ephemeral/local DuckDB view catalog over Parquet globs
```

### Canonical Parquet Schemas

| Dataset | Columns |
| --- | --- |
| **OHLCV** | `timestamp_utc` (TIMESTAMP UTC), `symbol` (VARCHAR), `timeframe` (VARCHAR), `open` (DOUBLE), `high` (DOUBLE), `low` (DOUBLE), `close` (DOUBLE), `volume` (DOUBLE), `spread_points` (DOUBLE), `data_source_type` (VARCHAR) |
| **Ticks** | `timestamp_utc` (TIMESTAMP UTC), `symbol` (VARCHAR), `bid` (DOUBLE), `ask` (DOUBLE), `last` (DOUBLE nullable), `volume` (DOUBLE nullable), `flags` (INTEGER nullable), `data_source_type` (VARCHAR) |

**Query Pattern:** DuckDB scans Parquet files read-only via `read_parquet(..., hive_partitioning=true)` with explicit `timestamp_utc <= :as_of` filters to preserve zero-lookahead invariants. Writes write atomically to a `.tmp` file before `os.replace()` so readers never see partial Parquet files.

---

## 4. SQLite WAL, Backup & Retention Policy

### Runtime PRAGMAs (Enforced per Connection in `db/session.py`)

```sql
PRAGMA journal_mode = WAL;
PRAGMA busy_timeout = 5000;
PRAGMA foreign_keys = ON;
```

- Single-writer friendly discipline: keep write transactions short; never hold an open SQLite transaction across network calls (NineRouter or MT5 IPC).
- WAL checkpoints (`PRAGMA wal_checkpoint(TRUNCATE);`) run during scheduled maintenance windows and cleanly on shutdown.

### Backup & Restore Policy

- **Hot Backups:** Use SQLite's online Backup API (`backup_sqlite(target_path)`) — never raw file copy of an active `.db` without its `-wal`/`-shm` companion files.
- **Schedule:** Pre-migration automatic backup (`data/backups/pre-migrate-<UTC>.db`), daily rolling backup on laptop/VPS deployment, and pre-upgrade backup before switching mode locks.
- **Restore Verification:** `restore_sqlite(source_path)` restores into a staging file, runs `PRAGMA integrity_check;`, checks all 33 expected tables exist, then swaps atomically with services stopped.
- **Git Exclusion:** `.gitignore` excludes `data/*.db*`, `data/secrets*`, and `data/models/*.pkl`.

### Data Retention Guidelines

| Category | Hot Retention (Active DB) | Archive / Pruning Rule |
| --- | --- | --- |
| `orders`, `deals`, `positions`, `risk_decisions`, `trade_proposals`, `trading_journal`, `audit_logs` | Indefinite (immutable ledger) | Never auto-delete; export encrypted yearly archives if disk-constrained. |
| `accounts`, `strategies`, `strategy_versions`, `workflows`, `workflow_versions`, `agents`, `model_versions` | Indefinite | Versioned; soft-disable instead of deleting referenced rows. |
| `system_events`, `office_event_replay`, `agent_runs`, `agent_messages`, `tasks` | 90 days hot | Compact/export older rows to compressed Parquet archive when row count exceeds thresholds. |
| `llm_requests` | 30–90 days hot (redacted metadata) | Daily rollups stay indefinitely in `llm_usage`. |
| `market_snapshots`, `equity_snapshots` | 180 days hot (SQLite) | Full multi-year OHLCV/tick history lives in Parquet under `data/market/`. |
| `qa_reports`, `economic_events` | 180 days hot | Prune superseded transient QA runs only after exporting release baselines. |

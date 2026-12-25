import { z } from "zod";

/* ============================================================================
 * Core Enums (exact match to backend/nexus/schemas/common.py & events.py)
 * ========================================================================== */

export const AccountModeSchema = z.enum(["BACKTEST", "DEMO", "CENT", "STANDARD"]);
export type AccountMode = z.infer<typeof AccountModeSchema>;

export const TimeframeSchema = z.enum([
  "M1",
  "M5",
  "M15",
  "M30",
  "H1",
  "H4",
  "D1",
  "W1",
]);
export type Timeframe = z.infer<typeof TimeframeSchema>;

export const OrderSideSchema = z.enum(["BUY", "SELL"]);
export type OrderSide = z.infer<typeof OrderSideSchema>;

export const SignalActionSchema = z.enum(["BUY", "SELL", "HOLD", "NO_TRADE"]);
export type SignalAction = z.infer<typeof SignalActionSchema>;

export const StrategyStatusSchema = z.enum([
  "BASELINE_VALIDATED",
  "EXPERIMENTAL",
  "DISABLED",
]);
export type StrategyStatus = z.infer<typeof StrategyStatusSchema>;

export const DivisionSchema = z.enum([
  "COMMAND",
  "MARKET_INTELLIGENCE",
  "STRATEGY_QUANT",
  "RISK_MANAGEMENT",
  "EXECUTION_MONITORING",
  "EVALUATION_QA",
]);
export type Division = z.infer<typeof DivisionSchema>;

export const AGENT_STATES = [
  "OFFLINE",
  "IDLE",
  "QUEUED",
  "ASSIGNED",
  "THINKING",
  "FETCHING_DATA",
  "ANALYZING",
  "WORKING",
  "COMMUNICATING",
  "WAITING",
  "RISK_REVIEW",
  "EXECUTING",
  "MONITORING",
  "BACKTESTING",
  "TRAINING",
  "COMPLETED",
  "BLOCKED",
  "ERROR",
  "DEGRADED",
] as const;

export const AgentStateSchema = z.enum(AGENT_STATES);
export type AgentState = z.infer<typeof AgentStateSchema>;

export const DataSourceTypeSchema = z.enum([
  "SYNTHETIC_SEED_DATA",
  "BROKER_HISTORICAL",
  "BROKER_LIVE",
  "CSV_IMPORT",
  "PARQUET_IMPORT",
]);
export type DataSourceType = z.infer<typeof DataSourceTypeSchema>;

export const EVENT_TYPES = [
  "agent.registered",
  "agent.task.queued",
  "agent.task.assigned",
  "agent.task.started",
  "agent.task.progress",
  "agent.task.completed",
  "agent.task.failed",
  "agent.message.sent",
  "agent.state.changed",
  "agent.heartbeat",
  "workflow.started",
  "workflow.completed",
  "market.snapshot.created",
  "signal.created",
  "signal.rejected",
  "risk.approved",
  "risk.rejected",
  "order.submitted",
  "order.filled",
  "order.rejected",
  "position.opened",
  "position.updated",
  "position.closed",
  "protection.verified",
  "protection.failed",
  "system.degraded",
  "system.recovered",
  "backtest.started",
  "backtest.completed",
  "model.training.started",
  "model.training.completed",
] as const;

export const EventTypeSchema = z.enum(EVENT_TYPES);
export type EventType = z.infer<typeof EventTypeSchema>;

export const ConnectionStateSchema = z.enum([
  "CONNECTED",
  "CONNECTING",
  "DISCONNECTED",
]);
export type ConnectionState = z.infer<typeof ConnectionStateSchema>;

/* ============================================================================
 * Event Envelope (backend/nexus/schemas/events.py)
 * ========================================================================== */

export const TokenUsageSchema = z.object({
  prompt_tokens: z.number().int().nonnegative().default(0),
  completion_tokens: z.number().int().nonnegative().default(0),
  total_tokens: z.number().int().nonnegative().default(0),
  estimated_cost_usd: z.number().nonnegative().nullable().optional(),
});
export type TokenUsage = z.infer<typeof TokenUsageSchema>;

export const EventEnvelopeSchema = z.object({
  event_id: z.string(),
  correlation_id: z.string().nullable().optional(),
  workflow_run_id: z.string().nullable().optional(),
  task_id: z.string().nullable().optional(),
  agent_id: z.string().nullable().optional(),
  parent_task_id: z.string().nullable().optional(),
  event_type: EventTypeSchema,
  timestamp_utc: z.string(),
  sequence_number: z.number().int().nonnegative().default(0),
  account_mode: AccountModeSchema.default("BACKTEST"),
  symbol: z.string().nullable().optional(),
  status: z.string().default("OK"),
  input_ref: z.string().nullable().optional(),
  output_ref: z.string().nullable().optional(),
  error_code: z.string().nullable().optional(),
  latency_ms: z.number().nonnegative().nullable().optional(),
  model_id: z.string().nullable().optional(),
  token_usage: z
    .union([TokenUsageSchema, z.record(z.string(), z.unknown())])
    .nullable()
    .optional(),
  schema_version: z.string().default("1.0"),
  payload: z.record(z.string(), z.unknown()).default({}),
});
export type EventEnvelope = z.infer<typeof EventEnvelopeSchema>;

/* ============================================================================
 * Market Data (backend/nexus/schemas/market.py)
 * ========================================================================== */

export const CandleSchema = z.object({
  symbol: z.string(),
  timeframe: TimeframeSchema,
  timestamp_utc: z.string(),
  open: z.number().positive(),
  high: z.number().positive(),
  low: z.number().positive(),
  close: z.number().positive(),
  volume: z.number().nonnegative().default(0),
  spread_points: z.number().nonnegative().nullable().optional(),
  source: DataSourceTypeSchema.default("SYNTHETIC_SEED_DATA"),
});
export type Candle = z.infer<typeof CandleSchema>;

export const SymbolSpecSchema = z.object({
  symbol: z.string(),
  description: z.string().default(""),
  asset_class: z.string().default("FOREX"),
  base_currency: z.string().default(""),
  quote_currency: z.string().default(""),
  digits: z.number().int().default(5),
  point: z.number().positive().default(0.00001),
  pip_size: z.number().positive().default(0.0001),
  contract_size: z.number().positive().default(100000),
  tick_size: z.number().positive().default(0.00001),
  tick_value: z.number().positive().default(1),
  volume_min: z.number().positive().default(0.01),
  volume_max: z.number().positive().default(100),
  volume_step: z.number().positive().default(0.01),
  stops_level_points: z.number().int().nonnegative().default(0),
  freeze_level_points: z.number().int().nonnegative().default(0),
  spread_typical_points: z.number().nonnegative().default(0),
  commission_per_lot_usd: z.number().nonnegative().default(0),
  swap_long: z.number().default(0),
  swap_short: z.number().default(0),
  tradeable: z.boolean().default(true),
  is_cent_symbol: z.boolean().default(false),
});
export type SymbolSpec = z.infer<typeof SymbolSpecSchema>;

export const EconomicEventSchema = z.object({
  event_id: z.string(),
  timestamp_utc: z.string(),
  currency: z.string(),
  title: z.string(),
  impact: z.enum(["LOW", "MEDIUM", "HIGH"]),
  forecast: z.string().nullable().optional(),
  previous: z.string().nullable().optional(),
  actual: z.string().nullable().optional(),
  source: z.string().default("LOCAL_CALENDAR"),
  blackout_minutes_before: z.number().int().nonnegative().default(15),
  blackout_minutes_after: z.number().int().nonnegative().default(15),
});
export type EconomicEvent = z.infer<typeof EconomicEventSchema>;

/* ============================================================================
 * Trading, Risk, Positions & Accounts (backend/nexus/schemas/trading.py)
 * ========================================================================== */

export const AccountInfoSchema = z.object({
  account_id: z.string(),
  label: z.string(),
  broker: z.string().default("LOCAL_SIM"),
  server: z.string().default(""),
  login_masked: z.string().default(""),
  mode: AccountModeSchema.default("BACKTEST"),
  currency: z.string().default("USD"),
  balance: z.number().nonnegative().default(15),
  equity: z.number().nonnegative().default(15),
  margin: z.number().nonnegative().default(0),
  free_margin: z.number().nonnegative().default(15),
  margin_level_pct: z.number().nonnegative().nullable().optional(),
  leverage: z.number().int().positive().default(100),
  is_locked: z.boolean().default(false),
  is_active: z.boolean().default(true),
  is_cent_account: z.boolean().default(false),
  updated_at: z.string(),
});
export type AccountInfo = z.infer<typeof AccountInfoSchema>;

export const SignalEvidenceSchema = z.object({
  source_agent: z.string(),
  timeframe: TimeframeSchema.nullable().optional(),
  signal_type: z.string(),
  summary: z.string(),
  confidence: z.number().min(0).max(1),
  data_ref: z.string().nullable().optional(),
  metrics: z
    .record(z.string(), z.union([z.number(), z.string(), z.boolean(), z.null()]))
    .default({}),
});
export type SignalEvidence = z.infer<typeof SignalEvidenceSchema>;

export const TradeProposalSchema = z.object({
  proposal_id: z.string(),
  strategy_id: z.string(),
  strategy_version: z.string(),
  symbol: z.string(),
  side: OrderSideSchema,
  entry_type: z.enum(["MARKET", "LIMIT", "STOP"]).default("MARKET"),
  proposed_entry: z.number().positive(),
  stop_loss: z.number().positive(),
  take_profit: z.number().positive(),
  planned_rr: z.number().positive(),
  estimated_costs: z.number().nonnegative().default(0),
  market_snapshot_id: z.string(),
  evidence: z.array(SignalEvidenceSchema).default([]),
  invalidation_condition: z.string(),
  expiration_time: z.string(),
  risk_approval_status: z
    .enum(["PENDING", "APPROVED", "REJECTED", "EXPIRED"])
    .default("PENDING"),
  execution_mode: AccountModeSchema.default("BACKTEST"),
});
export type TradeProposal = z.infer<typeof TradeProposalSchema>;

export const RiskCheckItemSchema = z.object({
  check_name: z.string(),
  passed: z.boolean(),
  actual_value: z.union([z.string(), z.number(), z.boolean()]).nullable().optional(),
  threshold_value: z.union([z.string(), z.number(), z.boolean()]).nullable().optional(),
  reason: z.string(),
});
export type RiskCheckItem = z.infer<typeof RiskCheckItemSchema>;

export const RiskDecisionSchema = z.object({
  decision_id: z.string(),
  proposal_id: z.string(),
  approved: z.boolean(),
  account_mode: AccountModeSchema,
  approved_volume: z.number().nonnegative().default(0),
  estimated_risk_usd: z.number().nonnegative().default(0),
  estimated_risk_pct: z.number().nonnegative().default(0),
  net_rr: z.number().nullable().optional(),
  effective_stop_loss: z.number().nullable().optional(),
  effective_take_profit: z.number().nullable().optional(),
  rejection_codes: z.array(z.string()).default([]),
  checks: z.array(RiskCheckItemSchema).default([]),
  decided_by: z.string().default("AEGIS"),
  decided_at: z.string(),
});
export type RiskDecision = z.infer<typeof RiskDecisionSchema>;

export const PositionInfoSchema = z.object({
  position_id: z.string(),
  account_id: z.string(),
  account_mode: AccountModeSchema,
  broker_ticket: z.string().nullable().optional(),
  symbol: z.string(),
  side: OrderSideSchema,
  volume: z.number().positive(),
  entry_price: z.number().positive(),
  current_price: z.number().positive(),
  stop_loss: z.number().nullable().optional(),
  take_profit: z.number().nullable().optional(),
  unrealized_pnl: z.number().default(0),
  realized_pnl: z.number().default(0),
  swap: z.number().default(0),
  commission: z.number().default(0),
  protection_verified: z.boolean().default(false),
  status: z.enum(["OPEN", "CLOSING", "CLOSED"]).default("OPEN"),
  strategy_id: z.string().nullable().optional(),
  opened_at: z.string(),
  closed_at: z.string().nullable().optional(),
});
export type PositionInfo = z.infer<typeof PositionInfoSchema>;

/* ============================================================================
 * Agents & Workflows (backend/nexus/schemas/agents.py & workflow.py)
 * ========================================================================== */

export const AgentDefinitionSchema = z.object({
  agent_id: z.string(),
  display_name: z.string(),
  codename: z.string(),
  role: z.string(),
  division: DivisionSchema,
  description: z.string(),
  runtime_kind: z.enum([
    "ORCHESTRATOR",
    "DETERMINISTIC",
    "LLM_ASSISTED",
    "HYBRID",
    "OBSERVER",
  ]),
  state: AgentStateSchema.default("IDLE"),
  enabled: z.boolean().default(true),
  is_critical: z.boolean().default(false),
  can_be_disabled: z.boolean().default(true),
  llm_role: z.string().nullable().optional(),
  model_id: z.string().nullable().optional(),
  tools_allowed: z.array(z.string()).default([]),
  inputs: z.array(z.string()).default([]),
  outputs: z.array(z.string()).default([]),
  version: z.string().default("1.0.0"),
  room_id: z.string().nullable().optional(),
  seat_id: z.string().nullable().optional(),
  avatar_key: z.string().nullable().optional(),
  last_heartbeat_at: z.string().nullable().optional(),
});
export type AgentDefinition = z.infer<typeof AgentDefinitionSchema>;

export const WorkflowNodeSchema = z.object({
  node_id: z.string(),
  node_type: z.enum([
    "TRIGGER",
    "AGENT",
    "CONDITION",
    "RISK_GATE",
    "EXECUTION",
    "SINK",
  ]),
  label: z.string(),
  agent_id: z.string().nullable().optional(),
  position_x: z.number().default(0),
  position_y: z.number().default(0),
  config: z.record(z.string(), z.unknown()).default({}),
  is_locked: z.boolean().default(false),
});
export type WorkflowNode = z.infer<typeof WorkflowNodeSchema>;

export const WorkflowEdgeSchema = z.object({
  edge_id: z.string(),
  source: z.string(),
  target: z.string(),
  label: z.string().nullable().optional(),
  condition: z.string().nullable().optional(),
  animated: z.boolean().default(false),
});
export type WorkflowEdge = z.infer<typeof WorkflowEdgeSchema>;

export const WorkflowDefinitionSchema = z.object({
  workflow_id: z.string(),
  name: z.string(),
  description: z.string().default(""),
  version: z.number().int().positive().default(1),
  is_active: z.boolean().default(true),
  nodes: z.array(WorkflowNodeSchema).default([]),
  edges: z.array(WorkflowEdgeSchema).default([]),
  metadata: z.record(z.string(), z.unknown()).default({}),
  created_at: z.string().optional(),
  updated_at: z.string().optional(),
});
export type WorkflowDefinition = z.infer<typeof WorkflowDefinitionSchema>;

/* ============================================================================
 * Strategies, Backtesting & ML (backend/nexus/schemas/backtest.py & ml.py)
 * ========================================================================== */

export const StrategySummarySchema = z.object({
  strategy_id: z.string(),
  name: z.string(),
  version: z.string().default("1.0.0"),
  status: StrategyStatusSchema,
  description: z.string().default(""),
  symbols: z.array(z.string()).default([]),
  timeframes: z.array(TimeframeSchema).default([]),
  parameters: z.record(z.string(), z.unknown()).default({}),
  win_rate_pct: z.number().nullable().optional(),
  profit_factor: z.number().nullable().optional(),
  sharpe_ratio: z.number().nullable().optional(),
  max_drawdown_pct: z.number().nullable().optional(),
  total_trades: z.number().int().default(0),
  updated_at: z.string().optional(),
});
export type StrategySummary = z.infer<typeof StrategySummarySchema>;

export const BacktestMetricsSchema = z.object({
  total_trades: z.number().int().nonnegative().default(0),
  winning_trades: z.number().int().nonnegative().default(0),
  losing_trades: z.number().int().nonnegative().default(0),
  win_rate_pct: z.number().min(0).max(100).default(0),
  net_profit_usd: z.number().default(0),
  net_return_pct: z.number().default(0),
  gross_profit_usd: z.number().default(0),
  gross_loss_usd: z.number().default(0),
  profit_factor: z.number().nullable().optional(),
  expectancy_usd: z.number().default(0),
  expectancy_r: z.number().default(0),
  max_drawdown_usd: z.number().nonnegative().default(0),
  max_drawdown_pct: z.number().nonnegative().default(0),
  sharpe_ratio: z.number().nullable().optional(),
  sortino_ratio: z.number().nullable().optional(),
  calmar_ratio: z.number().nullable().optional(),
  avg_win_usd: z.number().default(0),
  avg_loss_usd: z.number().default(0),
  avg_bars_held: z.number().default(0),
  total_costs_usd: z.number().default(0),
  ending_balance_usd: z.number().default(15),
  data_warning: z.string().nullable().optional(),
});
export type BacktestMetrics = z.infer<typeof BacktestMetricsSchema>;

export const BacktestResultSchema = z.object({
  run_id: z.string(),
  strategy_id: z.string(),
  strategy_version: z.string(),
  symbol: z.string(),
  timeframe: TimeframeSchema,
  dataset_source: DataSourceTypeSchema.default("SYNTHETIC_SEED_DATA"),
  status: z.enum(["QUEUED", "RUNNING", "COMPLETED", "FAILED"]),
  metrics: BacktestMetricsSchema,
  trades: z.array(z.record(z.string(), z.unknown())).default([]),
  equity_curve: z
    .array(z.record(z.string(), z.union([z.number(), z.string()])))
    .default([]),
  parameters: z.record(z.string(), z.unknown()).default({}),
  zero_lookahead_verified: z.boolean().default(true),
  started_at: z.string(),
  completed_at: z.string().nullable().optional(),
  error_message: z.string().nullable().optional(),
});
export type BacktestResult = z.infer<typeof BacktestResultSchema>;

export const MLModelRecordSchema = z.object({
  model_id: z.string(),
  model_name: z.string(),
  version: z.string(),
  model_type: z.string(),
  symbol: z.string(),
  timeframe: TimeframeSchema,
  status: z
    .enum(["TRAINED", "VALIDATED", "ACTIVE", "ARCHIVED", "FAILED"])
    .default("TRAINED"),
  dataset_source: DataSourceTypeSchema.default("SYNTHETIC_SEED_DATA"),
  artifact_path: z.string().nullable().optional(),
  feature_columns: z.array(z.string()).default([]),
  train_metrics: z.record(z.string(), z.number()).default({}),
  validation_metrics: z.record(z.string(), z.number()).default({}),
  hyperparameters: z.record(z.string(), z.unknown()).default({}),
  leakage_checked: z.boolean().default(true),
  created_at: z.string(),
});
export type MLModelRecord = z.infer<typeof MLModelRecordSchema>;

/* ============================================================================
 * LLM Provider (backend/nexus/schemas/llm.py)
 * ========================================================================== */

export const LLMProviderConfigSchema = z.object({
  provider: z.string().default("openai_compatible"),
  base_url: z.string().default("http://127.0.0.1:20128/v1"),
  api_key_configured: z.boolean().default(false),
  api_key_masked: z.string().default(""),
  enabled: z.boolean().default(true),
  default_model: z.string().default(""),
  orchestrator_model: z.string().default(""),
  reasoning_model: z.string().default(""),
  fast_model: z.string().default(""),
  sentiment_model: z.string().default(""),
  evaluation_model: z.string().default(""),
  fallback_model: z.string().default(""),
  timeout_seconds: z.number().positive().default(60),
  max_retries: z.number().int().nonnegative().default(2),
  max_concurrency: z.number().int().positive().default(3),
  daily_budget_usd: z.number().nonnegative().nullable().optional(),
  status: z
    .enum(["UNKNOWN", "ONLINE", "OFFLINE", "DEGRADED", "DISABLED"])
    .default("UNKNOWN"),
  last_checked_at: z.string().nullable().optional(),
});
export type LLMProviderConfig = z.infer<typeof LLMProviderConfigSchema>;

/* ============================================================================
 * Virtual Office (backend/nexus/schemas/office.py)
 * ========================================================================== */

export const OfficeRoomSchema = z.object({
  room_id: z.string(),
  name: z.string(),
  division: DivisionSchema.nullable().optional(),
  x: z.number(),
  y: z.number(),
  width: z.number().positive(),
  height: z.number().positive(),
  floor_style: z.string().default("slate_wood"),
  wall_color: z.string().default("#1b2638"),
  accent_color: z.string().default("#14b8a6"),
  label_position: z.enum(["TOP", "CENTER", "BOTTOM"]).default("TOP"),
});
export type OfficeRoom = z.infer<typeof OfficeRoomSchema>;

export const OfficeFurnitureSchema = z.object({
  furniture_id: z.string(),
  room_id: z.string(),
  furniture_type: z.string(),
  x: z.number(),
  y: z.number(),
  width: z.number().positive(),
  height: z.number().positive(),
  rotation: z.number().default(0),
  z_index: z.number().int().default(0),
  metadata: z.record(z.string(), z.unknown()).default({}),
});
export type OfficeFurniture = z.infer<typeof OfficeFurnitureSchema>;

export const OfficeLayoutSchema = z.object({
  layout_id: z.string().default("nexus_hq_v1"),
  name: z.string().default("NEXUS Quant HQ"),
  version: z.number().int().positive().default(1),
  canvas_width: z.number().int().positive().default(1920),
  canvas_height: z.number().int().positive().default(1080),
  tile_size: z.number().int().positive().default(32),
  theme: z.string().default("dark_executive"),
  rooms: z.array(OfficeRoomSchema).default([]),
  furniture: z.array(OfficeFurnitureSchema).default([]),
  waypoints: z.record(z.string(), z.array(z.number())).default({}),
  is_active: z.boolean().default(true),
  updated_at: z.string().optional(),
});
export type OfficeLayout = z.infer<typeof OfficeLayoutSchema>;

export const OfficeAgentStatusSchema = z.object({
  agent_id: z.string(),
  state: AgentStateSchema,
  room_id: z.string(),
  x: z.number(),
  y: z.number(),
  target_room_id: z.string().nullable().optional(),
  target_x: z.number().nullable().optional(),
  target_y: z.number().nullable().optional(),
  current_task_id: z.string().nullable().optional(),
  status_text: z.string().default(""),
  speech_bubble: z.string().nullable().optional(),
  last_event_seq: z.number().int().nonnegative().default(0),
  updated_at: z.string().optional(),
});
export type OfficeAgentStatus = z.infer<typeof OfficeAgentStatusSchema>;

export const OfficeSnapshotSchema = z.object({
  layout_id: z.string(),
  last_sequence: z.number().int().nonnegative().default(0),
  connection_state: ConnectionStateSchema.default("CONNECTED"),
  agents: z.array(OfficeAgentStatusSchema).default([]),
  active_meetings: z.array(z.record(z.string(), z.unknown())).default([]),
  generated_at: z.string(),
});
export type OfficeSnapshot = z.infer<typeof OfficeSnapshotSchema>;

/* ============================================================================
 * QA & Health
 * ========================================================================== */

export const QACheckItemSchema = z.object({
  check_id: z.string(),
  category: z.string(),
  name: z.string(),
  status: z.enum(["PASS", "WARN", "FAIL", "SKIP"]),
  message: z.string().default(""),
  details: z.record(z.string(), z.unknown()).default({}),
});
export type QACheckItem = z.infer<typeof QACheckItemSchema>;

export const QAReportSchema = z.object({
  report_id: z.string(),
  generated_at_utc: z.string(),
  overall_status: z.enum(["PASS", "WARN", "FAIL"]),
  passed_count: z.number().int().default(0),
  warn_count: z.number().int().default(0),
  fail_count: z.number().int().default(0),
  checks: z.array(QACheckItemSchema).default([]),
  summary: z.string().default(""),
});
export type QAReport = z.infer<typeof QAReportSchema>;

export const HealthResponseSchema = z.object({
  status: z.string(),
  service: z.string().optional(),
  version: z.string().optional(),
  timestamp_utc: z.string().optional(),
  account_mode: AccountModeSchema.optional(),
  db_ok: z.boolean().optional(),
  duckdb_ok: z.boolean().optional(),
  mt5_connected: z.boolean().optional(),
  mt5_status: z.string().optional(),
  llm_reachable: z.boolean().optional(),
  llm_status: z.string().optional(),
  emergency_paused: z.boolean().optional(),
  details: z.record(z.string(), z.unknown()).optional(),
});
export type HealthResponse = z.infer<typeof HealthResponseSchema>;

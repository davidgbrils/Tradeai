import type { Edge, Node } from "@xyflow/react";
import type {
  AccountMode,
  WorkflowDefinition,
  WorkflowEdge,
  WorkflowNode,
} from "@/lib/types";

/* ============================================================================
 * 18 Canonical NEXUS Workflow Node Categories (exact match to
 * backend/nexus/agents/workflow_engine.py)
 * ========================================================================== */

export const NODE_CATEGORY_VALUES = [
  "TRIGGER",
  "MARKET_DATA",
  "TECHNICAL_ANALYSIS",
  "ICT_SMC",
  "PRICE_ACTION",
  "FUNDAMENTAL",
  "NEWS",
  "SENTIMENT",
  "MACHINE_LEARNING",
  "STRATEGY",
  "CONDITIONAL",
  "SIGNAL_FUSION",
  "RISK",
  "EXECUTION",
  "MONITORING",
  "JOURNAL",
  "EVALUATION",
  "NOTIFICATION",
] as const;

export type NodeCategory = (typeof NODE_CATEGORY_VALUES)[number];

export type SchemaNodeType = WorkflowNode["node_type"];

export type NodeCategoryGroup =
  | "Ingress & Control"
  | "Market Analysis"
  | "Strategy & Routing"
  | "Risk & Execution"
  | "Audit & Feedback";

export type WorkflowNodeStatus =
  | "IDLE"
  | "QUEUED"
  | "RUNNING"
  | "COMPLETED"
  | "ERROR"
  | "DEGRADED"
  | "BLOCKED";

export interface NodeCategoryMeta {
  category: NodeCategory;
  label: string;
  shortLabel: string;
  group: NodeCategoryGroup;
  schemaNodeType: SchemaNodeType;
  defaultAgentId: string | null;
  accepts: readonly string[];
  emits: readonly string[];
  accentColor: string;
  accentSoft: string;
  description: string;
  lockedByDefault: boolean;
  defaultTimeoutSeconds: number;
  defaultRetryCount: number;
  defaultConfig: Record<string, unknown>;
}

export const NODE_CATEGORIES: readonly NodeCategoryMeta[] = [
  {
    category: "TRIGGER",
    label: "Trigger",
    shortLabel: "TRG",
    group: "Ingress & Control",
    schemaNodeType: "TRIGGER",
    defaultAgentId: null,
    accepts: [],
    emits: ["EVENT", "ANY"],
    accentColor: "#38bdf8",
    accentSoft: "rgba(56, 189, 248, 0.14)",
    description: "Initiates a DAG cycle on bar close, schedule, kill-zone, or manual run.",
    lockedByDefault: false,
    defaultTimeoutSeconds: 10,
    defaultRetryCount: 0,
    defaultConfig: { timeframe: "M15" },
  },
  {
    category: "MARKET_DATA",
    label: "Market Data",
    shortLabel: "MKT",
    group: "Ingress & Control",
    schemaNodeType: "AGENT",
    defaultAgentId: "A01_SCOUT",
    accepts: ["EVENT", "MARKET", "ANY"],
    emits: ["MARKET"],
    accentColor: "#14b8a6",
    accentSoft: "rgba(20, 184, 166, 0.14)",
    description: "Fetches validated OHLCV candles and builds causal MarketSnapshot objects.",
    lockedByDefault: false,
    defaultTimeoutSeconds: 20,
    defaultRetryCount: 2,
    defaultConfig: { timeframe: "M15", lookback_bars: 250 },
  },
  {
    category: "TECHNICAL_ANALYSIS",
    label: "Technical Analysis",
    shortLabel: "TA",
    group: "Market Analysis",
    schemaNodeType: "AGENT",
    defaultAgentId: "B04_BLAZE",
    accepts: ["MARKET", "EVENT"],
    emits: ["EVIDENCE", "FEATURES"],
    accentColor: "#3b82f6",
    accentSoft: "rgba(59, 130, 246, 0.14)",
    description: "Computes EMA, SMA, RSI, MACD, ADX, ATR, Bollinger Bands, and VWAP features.",
    lockedByDefault: false,
    defaultTimeoutSeconds: 20,
    defaultRetryCount: 1,
    defaultConfig: { indicators: ["ema_20", "ema_50", "rsi_14", "atr_14"] },
  },
  {
    category: "ICT_SMC",
    label: "ICT / SMC",
    shortLabel: "ICT",
    group: "Market Analysis",
    schemaNodeType: "AGENT",
    defaultAgentId: "B01_GHOST",
    accepts: ["MARKET", "EVENT"],
    emits: ["EVIDENCE", "FEATURES"],
    accentColor: "#60a5fa",
    accentSoft: "rgba(96, 165, 250, 0.14)",
    description: "Detects zero-lookahead FVGs, Order Blocks, BOS/MSS, sweeps, and OTE zones.",
    lockedByDefault: false,
    defaultTimeoutSeconds: 25,
    defaultRetryCount: 1,
    defaultConfig: { require_displacement: true, require_killzone: true },
  },
  {
    category: "PRICE_ACTION",
    label: "Price Action",
    shortLabel: "PA",
    group: "Market Analysis",
    schemaNodeType: "AGENT",
    defaultAgentId: "B03_CANDLE",
    accepts: ["MARKET", "EVENT"],
    emits: ["EVIDENCE", "FEATURES"],
    accentColor: "#2dd4bf",
    accentSoft: "rgba(45, 212, 191, 0.14)",
    description: "Analyzes candlestick patterns, S/R flips, and breakout/retest structures.",
    lockedByDefault: false,
    defaultTimeoutSeconds: 20,
    defaultRetryCount: 1,
    defaultConfig: { min_rejection_ratio: 1.5 },
  },
  {
    category: "FUNDAMENTAL",
    label: "Fundamental",
    shortLabel: "FND",
    group: "Market Analysis",
    schemaNodeType: "AGENT",
    defaultAgentId: "A04_MACRO",
    accepts: ["MARKET", "EVENT"],
    emits: ["EVIDENCE", "CONTEXT"],
    accentColor: "#8b6240",
    accentSoft: "rgba(139, 98, 64, 0.2)",
    description: "Synthesizes macro regimes and central-bank context (optional LLM).",
    lockedByDefault: false,
    defaultTimeoutSeconds: 45,
    defaultRetryCount: 1,
    defaultConfig: { use_llm_optional: true },
  },
  {
    category: "NEWS",
    label: "News Guard",
    shortLabel: "NWS",
    group: "Market Analysis",
    schemaNodeType: "AGENT",
    defaultAgentId: "A07_SENTINEL",
    accepts: ["MARKET", "EVENT"],
    emits: ["EVIDENCE", "CONTEXT", "GATE"],
    accentColor: "#d97706",
    accentSoft: "rgba(217, 119, 6, 0.16)",
    description: "Checks economic calendar blackout windows and high-impact event gates.",
    lockedByDefault: false,
    defaultTimeoutSeconds: 15,
    defaultRetryCount: 1,
    defaultConfig: { blackout_minutes_before: 15, blackout_minutes_after: 15 },
  },
  {
    category: "SENTIMENT",
    label: "Sentiment",
    shortLabel: "SNT",
    group: "Market Analysis",
    schemaNodeType: "AGENT",
    defaultAgentId: "A05_PULSE",
    accepts: ["MARKET", "EVENT"],
    emits: ["EVIDENCE", "CONTEXT"],
    accentColor: "#0ea5e9",
    accentSoft: "rgba(14, 165, 233, 0.14)",
    description: "Scores headline/market sentiment pulse while treating external text as untrusted.",
    lockedByDefault: false,
    defaultTimeoutSeconds: 45,
    defaultRetryCount: 1,
    defaultConfig: { use_llm_optional: true },
  },
  {
    category: "MACHINE_LEARNING",
    label: "Machine Learning",
    shortLabel: "ML",
    group: "Market Analysis",
    schemaNodeType: "AGENT",
    defaultAgentId: "B08_NEURON",
    accepts: ["MARKET", "FEATURES"],
    emits: ["EVIDENCE", "PREDICTION"],
    accentColor: "#0d9488",
    accentSoft: "rgba(13, 148, 136, 0.18)",
    description: "Runs leakage-checked local champion model inference and drift monitoring.",
    lockedByDefault: false,
    defaultTimeoutSeconds: 30,
    defaultRetryCount: 1,
    defaultConfig: { fail_on_drift: false },
  },
  {
    category: "STRATEGY",
    label: "Strategy",
    shortLabel: "STR",
    group: "Strategy & Routing",
    schemaNodeType: "AGENT",
    defaultAgentId: "B04_BLAZE",
    accepts: ["MARKET", "FEATURES", "EVIDENCE", "CONTEXT", "PREDICTION", "GATE"],
    emits: ["EVIDENCE", "PROPOSAL"],
    accentColor: "#2563eb",
    accentSoft: "rgba(37, 99, 235, 0.16)",
    description: "Evaluates deterministic strategy rules and emits structured trade evidence.",
    lockedByDefault: false,
    defaultTimeoutSeconds: 25,
    defaultRetryCount: 1,
    defaultConfig: { strategy_id: "ema_trend_following" },
  },
  {
    category: "CONDITIONAL",
    label: "Conditional",
    shortLabel: "CND",
    group: "Strategy & Routing",
    schemaNodeType: "CONDITION",
    defaultAgentId: null,
    accepts: [
      "EVENT",
      "MARKET",
      "EVIDENCE",
      "FEATURES",
      "CONTEXT",
      "PREDICTION",
      "GATE",
      "PROPOSAL",
      "RISK_DECISION",
      "EXECUTION",
    ],
    emits: [
      "EVENT",
      "MARKET",
      "EVIDENCE",
      "PROPOSAL",
      "RISK_DECISION",
      "EXECUTION",
    ],
    accentColor: "#94a3b8",
    accentSoft: "rgba(148, 163, 184, 0.14)",
    description: "Deterministic branching node routing signals or status checks down DAG paths.",
    lockedByDefault: false,
    defaultTimeoutSeconds: 5,
    defaultRetryCount: 0,
    defaultConfig: { operator: "all_passed" },
  },
  {
    category: "SIGNAL_FUSION",
    label: "Signal Fusion",
    shortLabel: "FUS",
    group: "Strategy & Routing",
    schemaNodeType: "AGENT",
    defaultAgentId: "B09_FUSION",
    accepts: ["EVIDENCE", "FEATURES", "CONTEXT", "PREDICTION", "PROPOSAL", "GATE"],
    emits: ["PROPOSAL", "EVIDENCE"],
    accentColor: "#0284c7",
    accentSoft: "rgba(2, 132, 199, 0.16)",
    description: "Deduplicates correlated evidence families and constructs typed TradeProposals.",
    lockedByDefault: false,
    defaultTimeoutSeconds: 20,
    defaultRetryCount: 1,
    defaultConfig: { min_confidence: 0.6 },
  },
  {
    category: "RISK",
    label: "Risk Gate (AEGIS)",
    shortLabel: "RSK",
    group: "Risk & Execution",
    schemaNodeType: "RISK_GATE",
    defaultAgentId: "C01_AEGIS",
    accepts: ["PROPOSAL", "EVIDENCE", "CONTEXT", "GATE", "EVENT"],
    emits: ["RISK_DECISION"],
    accentColor: "#f59e0b",
    accentSoft: "rgba(245, 158, 11, 0.16)",
    description: "Mandatory 18-check deterministic gate issuing HMAC-signed approvals. Cannot be bypassed.",
    lockedByDefault: true,
    defaultTimeoutSeconds: 15,
    defaultRetryCount: 0,
    defaultConfig: { require_hmac: true },
  },
  {
    category: "EXECUTION",
    label: "Execution (STRIKE)",
    shortLabel: "EXC",
    group: "Risk & Execution",
    schemaNodeType: "EXECUTION",
    defaultAgentId: "D01_STRIKE",
    accepts: ["RISK_DECISION"],
    emits: ["EXECUTION"],
    accentColor: "#10b981",
    accentSoft: "rgba(16, 185, 129, 0.15)",
    description: "Fail-closed sole broker order sender requiring signed RISK_DECISION approval.",
    lockedByDefault: true,
    defaultTimeoutSeconds: 30,
    defaultRetryCount: 0,
    defaultConfig: { dry_run: true },
  },
  {
    category: "MONITORING",
    label: "Monitoring",
    shortLabel: "MON",
    group: "Risk & Execution",
    schemaNodeType: "AGENT",
    defaultAgentId: "D02_RADAR",
    accepts: ["EXECUTION", "RISK_DECISION", "EVENT", "MARKET"],
    emits: ["MONITOR", "EVENT"],
    accentColor: "#059669",
    accentSoft: "rgba(5, 150, 105, 0.16)",
    description: "Supervises open positions, SL/TP protection verification, and trailing rules.",
    lockedByDefault: true,
    defaultTimeoutSeconds: 20,
    defaultRetryCount: 2,
    defaultConfig: { verify_sl_tp: true },
  },
  {
    category: "JOURNAL",
    label: "Journal",
    shortLabel: "JRN",
    group: "Audit & Feedback",
    schemaNodeType: "SINK",
    defaultAgentId: "E03_SCRIBE",
    accepts: [
      "EXECUTION",
      "RISK_DECISION",
      "MONITOR",
      "PROPOSAL",
      "EVIDENCE",
      "EVALUATION",
      "EVENT",
    ],
    emits: ["RECORD"],
    accentColor: "#a47551",
    accentSoft: "rgba(164, 117, 81, 0.18)",
    description: "Records structured trade proposals, vetoes, fills, and lessons learned.",
    lockedByDefault: false,
    defaultTimeoutSeconds: 30,
    defaultRetryCount: 2,
    defaultConfig: { include_llm_note: false },
  },
  {
    category: "EVALUATION",
    label: "Evaluation",
    shortLabel: "EVL",
    group: "Audit & Feedback",
    schemaNodeType: "SINK",
    defaultAgentId: "E02_METRIC",
    accepts: ["EXECUTION", "RISK_DECISION", "MONITOR", "RECORD", "EVENT"],
    emits: ["EVALUATION", "RECORD"],
    accentColor: "#78909c",
    accentSoft: "rgba(120, 144, 156, 0.18)",
    description: "Computes risk-adjusted metrics, slippage drift, and cycle diagnostics.",
    lockedByDefault: false,
    defaultTimeoutSeconds: 35,
    defaultRetryCount: 1,
    defaultConfig: { compute_attribution: true },
  },
  {
    category: "NOTIFICATION",
    label: "Notification",
    shortLabel: "NTF",
    group: "Audit & Feedback",
    schemaNodeType: "SINK",
    defaultAgentId: "E04_ARGUS",
    accepts: [
      "EXECUTION",
      "RISK_DECISION",
      "MONITOR",
      "RECORD",
      "EVALUATION",
      "EVENT",
      "EVIDENCE",
    ],
    emits: [],
    accentColor: "#e09f3e",
    accentSoft: "rgba(224, 159, 62, 0.15)",
    description: "Terminal sink dispatching QA alerts and audit notifications.",
    lockedByDefault: false,
    defaultTimeoutSeconds: 15,
    defaultRetryCount: 2,
    defaultConfig: { channel: "terminal_audit" },
  },
] as const;

export const CATEGORY_GROUPS: readonly NodeCategoryGroup[] = [
  "Ingress & Control",
  "Market Analysis",
  "Strategy & Routing",
  "Risk & Execution",
  "Audit & Feedback",
] as const;

export const CATEGORY_MAP: Record<NodeCategory, NodeCategoryMeta> =
  NODE_CATEGORIES.reduce(
    (acc, item) => {
      acc[item.category] = item;
      return acc;
    },
    {} as Record<NodeCategory, NodeCategoryMeta>
  );

/* ============================================================================
 * Permanent 31 NEXUS Agent Roster (exact match to backend/nexus/agents/roster.py)
 * ========================================================================== */

export interface AgentOption {
  agentId: string;
  label: string;
  division: string;
  isCritical: boolean;
}

export const NEXUS_AGENT_OPTIONS: readonly AgentOption[] = [
  { agentId: "M00_ATLAS", label: "M00 ATLAS — Orchestrator", division: "COMMAND", isCritical: true },
  { agentId: "A01_SCOUT", label: "A01 SCOUT — OHLCV Data", division: "MARKET_INTELLIGENCE", isCritical: false },
  { agentId: "A02_WATCHER", label: "A02 WATCHER — Freshness & Spread", division: "MARKET_INTELLIGENCE", isCritical: false },
  { agentId: "A03_VECTOR", label: "A03 VECTOR — MTF Bundle", division: "MARKET_INTELLIGENCE", isCritical: false },
  { agentId: "A04_MACRO", label: "A04 MACRO — Macro Context", division: "MARKET_INTELLIGENCE", isCritical: false },
  { agentId: "A05_PULSE", label: "A05 PULSE — Sentiment Pulse", division: "MARKET_INTELLIGENCE", isCritical: false },
  { agentId: "A06_CHRONOS", label: "A06 CHRONOS — Kill-Zones", division: "MARKET_INTELLIGENCE", isCritical: false },
  { agentId: "A07_SENTINEL", label: "A07 SENTINEL — News Blackout", division: "MARKET_INTELLIGENCE", isCritical: false },
  { agentId: "A08_ORBIT", label: "A08 ORBIT — Correlation", division: "MARKET_INTELLIGENCE", isCritical: false },
  { agentId: "B01_GHOST", label: "B01 GHOST — ICT / SMC", division: "STRATEGY_QUANT", isCritical: false },
  { agentId: "B02_PHANTOM", label: "B02 PHANTOM — Structure & Liq.", division: "STRATEGY_QUANT", isCritical: false },
  { agentId: "B03_CANDLE", label: "B03 CANDLE — Price Action", division: "STRATEGY_QUANT", isCritical: false },
  { agentId: "B04_BLAZE", label: "B04 BLAZE — Technical Indicators", division: "STRATEGY_QUANT", isCritical: false },
  { agentId: "B05_NOVA", label: "B05 NOVA — Volatility / MR", division: "STRATEGY_QUANT", isCritical: false },
  { agentId: "B06_HORIZON", label: "B06 HORIZON — HTF Bias", division: "STRATEGY_QUANT", isCritical: false },
  { agentId: "B07_REGIME", label: "B07 REGIME — Regime Classifier", division: "STRATEGY_QUANT", isCritical: false },
  { agentId: "B08_NEURON", label: "B08 NEURON — ML Inference", division: "STRATEGY_QUANT", isCritical: false },
  { agentId: "B09_FUSION", label: "B09 FUSION — Signal Fusion", division: "STRATEGY_QUANT", isCritical: false },
  { agentId: "C01_AEGIS", label: "C01 AEGIS — Mandatory Risk Gate", division: "RISK_MANAGEMENT", isCritical: true },
  { agentId: "C02_SCALE", label: "C02 SCALE — Position Sizing", division: "RISK_MANAGEMENT", isCritical: false },
  { agentId: "C03_ANCHOR", label: "C03 ANCHOR — SL/TP Validator", division: "RISK_MANAGEMENT", isCritical: false },
  { agentId: "C04_BALANCE", label: "C04 BALANCE — Portfolio Guard", division: "RISK_MANAGEMENT", isCritical: false },
  { agentId: "C05_MARGIN", label: "C05 MARGIN — Margin Auditor", division: "RISK_MANAGEMENT", isCritical: false },
  { agentId: "D01_STRIKE", label: "D01 STRIKE — Sole Order Executor", division: "EXECUTION_MONITORING", isCritical: true },
  { agentId: "D02_RADAR", label: "D02 RADAR — Position Monitor", division: "EXECUTION_MONITORING", isCritical: true },
  { agentId: "D03_GUARD", label: "D03 GUARD — Lock Watchdog", division: "EXECUTION_MONITORING", isCritical: false },
  { agentId: "D04_SYNC", label: "D04 SYNC — Broker Reconcile", division: "EXECUTION_MONITORING", isCritical: false },
  { agentId: "E01_REPLAY", label: "E01 REPLAY — Backtest Engineer", division: "EVALUATION_QA", isCritical: false },
  { agentId: "E02_METRIC", label: "E02 METRIC — Diagnostics", division: "EVALUATION_QA", isCritical: false },
  { agentId: "E03_SCRIBE", label: "E03 SCRIBE — Journal Chronicler", division: "EVALUATION_QA", isCritical: false },
  { agentId: "E04_ARGUS", label: "E04 ARGUS — Safety & QA Auditor", division: "EVALUATION_QA", isCritical: true },
] as const;

const KNOWN_AGENT_ALIASES: ReadonlySet<string> = (() => {
  const aliases = new Set<string>();
  for (const agent of NEXUS_AGENT_OPTIONS) {
    const idUpper = agent.agentId.toUpperCase();
    aliases.add(idUpper);
    const parts = idUpper.split("_");
    if (parts[0]) aliases.add(parts[0]);
    if (parts[1]) aliases.add(parts[1]);
  }
  return aliases;
})();

export function isKnownAgentId(agentId: string): boolean {
  return KNOWN_AGENT_ALIASES.has(agentId.trim().toUpperCase());
}

/* ============================================================================
 * Code-Injection Guard Constants (exact mirror of workflow_engine.py)
 * ========================================================================== */

export const FORBIDDEN_CODE_KEYS: ReadonlySet<string> = new Set([
  "eval",
  "exec",
  "code",
  "script",
  "shell",
  "__import__",
  "subprocess",
  "os_system",
  "popen",
  "compile",
  "python_code",
  "command",
]);

export const FORBIDDEN_CODE_VALUE_RE =
  /(__import__\s*\(|subprocess\.|os\.system\s*\(|\beval\s*\(|\bexec\s*\(|\bpopen\s*\()/i;

export function findForbiddenCodeHits(
  value: unknown,
  path = "config"
): string[] {
  const hits: string[] = [];
  scanCodeInjection(value, path, hits);
  return hits;
}

export function scanCodeInjection(
  value: unknown,
  path: string,
  errors: string[]
): void {
  if (value === null || value === undefined) return;
  if (Array.isArray(value)) {
    for (let idx = 0; idx < value.length; idx++) {
      scanCodeInjection(value[idx], `${path}[${idx}]`, errors);
    }
    return;
  }
  if (typeof value === "object") {
    for (const [key, val] of Object.entries(value as Record<string, unknown>)) {
      if (FORBIDDEN_CODE_KEYS.has(key.toLowerCase())) {
        errors.push(
          `CODE_INJECTION_BLOCKED: forbidden field '${key}' at ${path}.`
        );
      }
      scanCodeInjection(val, `${path}.${key}`, errors);
    }
    return;
  }
  if (typeof value === "string") {
    const match = FORBIDDEN_CODE_VALUE_RE.exec(value);
    if (match?.[1]) {
      errors.push(
        `CODE_INJECTION_BLOCKED: forbidden expression '${match[1]}' at ${path}.`
      );
    }
  }
}

/* ============================================================================
 * React Flow Data Contracts
 * ========================================================================== */

export interface WorkflowNodeData extends Record<string, unknown> {
  category: NodeCategory;
  label: string;
  agentId: string | null;
  timeoutSeconds: number;
  retryCount: number;
  config: Record<string, unknown>;
  isLocked: boolean;
  status: WorkflowNodeStatus;
  validationErrors: string[];
  validationWarnings: string[];
  debugMode: boolean;
  executionOrder: number | null;
  lastLatencyMs: number | null;
  lastOutputSummary: string | null;
}

export interface WorkflowEdgeData extends Record<string, unknown> {
  condition?: string | null;
  portWarning?: string | null;
  validationError?: string | null;
  runActive?: boolean;
}

export type WorkflowFlowNode = Node<WorkflowNodeData, "nexusNode">;
export type WorkflowFlowEdge = Edge<WorkflowEdgeData>;

export interface WorkflowValidationResult {
  valid: boolean;
  errors: string[];
  warnings: string[];
  has_risk_gate: boolean;
  has_cycle: boolean;
  unreachable_nodes: string[];
  execution_order: string[];
}

export interface WorkflowRunRecord {
  workflow_run_id: string;
  workflow_id: string;
  version: number;
  correlation_id?: string | null;
  account_mode: AccountMode;
  symbol?: string | null;
  status: "QUEUED" | "RUNNING" | "COMPLETED" | "FAILED" | "CANCELLED" | "VETOED";
  current_node_id?: string | null;
  summary: Record<string, unknown>;
  error_message?: string | null;
  started_at: string;
  completed_at?: string | null;
}

/* ============================================================================
 * Port Compatibility & Category Resolution
 * ========================================================================== */

export function isNodeCategory(value: unknown): value is NodeCategory {
  return (
    typeof value === "string" &&
    (NODE_CATEGORY_VALUES as readonly string[]).includes(value.toUpperCase())
  );
}

export function resolveNodeCategoryFromSchema(node: {
  node_type: string;
  label?: string;
  agent_id?: string | null;
  config?: Record<string, unknown>;
}): NodeCategory | null {
  const cfg = node.config ?? {};
  const explicit = cfg.category ?? cfg.node_category;
  if (explicit !== undefined && explicit !== null) {
    const key = String(explicit).trim().toUpperCase();
    return isNodeCategory(key) ? key : null;
  }

  const rawType = String(node.node_type ?? "").trim().toUpperCase();
  if (isNodeCategory(rawType)) return rawType;

  if (rawType === "TRIGGER") return "TRIGGER";
  if (rawType === "CONDITION") return "CONDITIONAL";
  if (rawType === "RISK_GATE") return "RISK";
  if (rawType === "EXECUTION") return "EXECUTION";

  const hint = `${node.label ?? ""} ${node.agent_id ?? ""}`.toUpperCase();
  if (rawType === "SINK") {
    if (hint.includes("EVAL") || hint.includes("METRIC") || hint.includes("E02")) {
      return "EVALUATION";
    }
    if (hint.includes("NOTIF") || hint.includes("ALERT") || hint.includes("ARGUS")) {
      return "NOTIFICATION";
    }
    return "JOURNAL";
  }

  if (rawType === "AGENT") {
    if (hint.includes("SCOUT") || hint.includes("A01") || hint.includes("DATA")) {
      return "MARKET_DATA";
    }
    if (hint.includes("FUSION") || hint.includes("B09")) return "SIGNAL_FUSION";
    if (hint.includes("GHOST") || hint.includes("ICT") || hint.includes("SMC") || hint.includes("B01")) {
      return "ICT_SMC";
    }
    if (hint.includes("CANDLE") || hint.includes("PRICE") || hint.includes("B03")) {
      return "PRICE_ACTION";
    }
    if (hint.includes("BLAZE") || hint.includes("EMA") || hint.includes("TECH") || hint.includes("B04")) {
      return "TECHNICAL_ANALYSIS";
    }
    if (hint.includes("MACRO") || hint.includes("FUND") || hint.includes("A04")) {
      return "FUNDAMENTAL";
    }
    if (hint.includes("SENTINEL") || hint.includes("NEWS") || hint.includes("A07")) {
      return "NEWS";
    }
    if (hint.includes("PULSE") || hint.includes("SENT") || hint.includes("A05")) {
      return "SENTIMENT";
    }
    if (hint.includes("NEURON") || hint.includes("ML") || hint.includes("B08")) {
      return "MACHINE_LEARNING";
    }
    if (hint.includes("RADAR") || hint.includes("MON") || hint.includes("D02")) {
      return "MONITORING";
    }
    if (hint.includes("STRAT")) return "STRATEGY";
  }
  return null;
}

export interface PortCompatibility {
  compatible: boolean;
  sharedPorts: string[];
  reason?: string;
}

export function arePortsCompatible(
  sourceCategory: NodeCategory,
  targetCategory: NodeCategory
): PortCompatibility {
  const srcMeta = CATEGORY_MAP[sourceCategory];
  const tgtMeta = CATEGORY_MAP[targetCategory];

  if (srcMeta.emits.length === 0) {
    return {
      compatible: false,
      sharedPorts: [],
      reason: `Terminal node (${sourceCategory}) cannot emit outputs.`,
    };
  }
  if (tgtMeta.accepts.length === 0) {
    return {
      compatible: false,
      sharedPorts: [],
      reason: `Entry node (${targetCategory}) cannot accept inputs.`,
    };
  }

  const shared = srcMeta.emits.filter((port) => tgtMeta.accepts.includes(port));
  if (
    shared.length > 0 ||
    srcMeta.emits.includes("ANY") ||
    tgtMeta.accepts.includes("ANY")
  ) {
    return {
      compatible: true,
      sharedPorts: shared.length > 0 ? shared : ["ANY"],
    };
  }

  return {
    compatible: false,
    sharedPorts: [],
    reason: `${sourceCategory} emits [${[...srcMeta.emits].sort().join(", ")}] but ${targetCategory} accepts [${[...tgtMeta.accepts].sort().join(", ")}].`,
  };
}

/* ============================================================================
 * Pure Local Validator (mirrors backend WorkflowEngine.validate_workflow)
 * ========================================================================== */

export interface ValidatableNodeLike {
  id?: string;
  node_id?: string;
  node_type?: string;
  label?: string;
  agent_id?: string | null;
  config?: Record<string, unknown>;
  is_locked?: boolean;
  data?: Partial<WorkflowNodeData>;
}

export interface ValidatableEdgeLike {
  id?: string;
  edge_id?: string;
  source: string;
  target: string;
  label?: unknown;
  condition?: string | null;
  data?: Partial<WorkflowEdgeData>;
}

interface NormalizedNode {
  nodeId: string;
  label: string;
  category: NodeCategory | null;
  schemaNodeType: string | null;
  agentId: string | null;
  config: Record<string, unknown>;
}

function findPathWithoutNodes(
  entries: readonly string[],
  target: string,
  adj: Map<string, string[]>,
  blocked: ReadonlySet<string>
): string[] | null {
  const parent = new Map<string, string | null>();
  const queue: string[] = [];

  for (const start of entries) {
    if (blocked.has(start) || parent.has(start)) continue;
    parent.set(start, null);
    queue.push(start);
  }

  let head = 0;
  while (head < queue.length) {
    const curr = queue[head++];
    if (curr === undefined) break;
    if (curr === target) {
      const path: string[] = [];
      let cursor: string | null | undefined = curr;
      while (cursor !== null && cursor !== undefined) {
        path.push(cursor);
        cursor = parent.get(cursor);
      }
      path.reverse();
      return path;
    }

    const neighbors = adj.get(curr) ?? [];
    for (const nxt of neighbors) {
      if (blocked.has(nxt) || parent.has(nxt)) continue;
      parent.set(nxt, curr);
      queue.push(nxt);
    }
  }

  return null;
}

/**
 * Pure DAG validator mirroring backend/nexus/agents/workflow_engine.py:
 * - Code injection check (`CODE_INJECTION_BLOCKED`)
 * - 18-category & schema node_type check (`INVALID_NODE_CATEGORY`, `NODE_TYPE_MISMATCH`)
 * - Permanent 31-agent roster check (`UNKNOWN_AGENT_ID`)
 * - Typed port compatibility check (`PORT_INCOMPATIBLE`)
 * - Cycle detection via self-loops + Kahn's topological sort (`CYCLE_DETECTED`)
 * - Reachability / dead-end warnings (`NO_TRIGGER_NODE`, `DISCONNECTED_NODE`, `ISOLATED_NODE`, `BRANCH_DEAD_END`)
 * - Exact O(V+E) mandatory Risk Gate path enforcement (`RISK_GATE_BYPASS`)
 */
export function validateWorkflowLocally(
  nodes: readonly ValidatableNodeLike[],
  edges: readonly ValidatableEdgeLike[],
  metadata?: Record<string, unknown>
): WorkflowValidationResult {
  const errors: string[] = [];
  const warnings: string[] = [];

  if (metadata) {
    scanCodeInjection(metadata, "metadata", errors);
  }

  if (nodes.length === 0) {
    errors.push("EMPTY_WORKFLOW: workflow must contain at least one node.");
    return {
      valid: false,
      errors,
      warnings,
      has_risk_gate: false,
      has_cycle: false,
      unreachable_nodes: [],
      execution_order: [],
    };
  }

  const nodeMap = new Map<string, NormalizedNode>();
  const categories = new Map<string, NodeCategory>();

  for (const rawNode of nodes) {
    const nodeId = String(rawNode.node_id ?? rawNode.id ?? "").trim();
    if (!nodeId) {
      errors.push("INVALID_NODE_ID: node_id cannot be empty.");
      continue;
    }
    if (nodeMap.has(nodeId)) {
      errors.push(`DUPLICATE_NODE_ID: '${nodeId}' appears multiple times.`);
      continue;
    }

    const label = String(rawNode.data?.label ?? rawNode.label ?? nodeId);
    const agentIdRaw =
      rawNode.data?.agentId !== undefined
        ? rawNode.data.agentId
        : rawNode.agent_id ?? null;
    const agentId =
      typeof agentIdRaw === "string" && agentIdRaw.trim().length > 0
        ? agentIdRaw.trim()
        : null;
    const mergedConfig: Record<string, unknown> = {
      ...(rawNode.config ?? {}),
      ...(rawNode.data?.config ?? {}),
    };

    const explicitCategory = rawNode.data?.category;
    let category: NodeCategory | null = null;
    if (explicitCategory !== undefined && explicitCategory !== null) {
      const upper = String(explicitCategory).trim().toUpperCase();
      category = isNodeCategory(upper) ? upper : null;
    } else if (rawNode.node_type !== undefined) {
      category = resolveNodeCategoryFromSchema({
        node_type: rawNode.node_type,
        label,
        agent_id: agentId,
        config: mergedConfig,
      });
    }

    const schemaNodeType =
      rawNode.node_type ??
      (category ? CATEGORY_MAP[category].schemaNodeType : null);

    nodeMap.set(nodeId, {
      nodeId,
      label,
      category,
      schemaNodeType,
      agentId,
      config: mergedConfig,
    });

    scanCodeInjection(mergedConfig, `nodes.${nodeId}.config`, errors);
    scanCodeInjection(label, `nodes.${nodeId}.label`, errors);

    if (category === null) {
      errors.push(
        `INVALID_NODE_CATEGORY: node '${nodeId}' does not map to any of the 18 NEXUS categories.`
      );
    } else {
      categories.set(nodeId, category);
      const expectedSchemaType = CATEGORY_MAP[category].schemaNodeType;
      if (schemaNodeType && schemaNodeType !== expectedSchemaType) {
        errors.push(
          `NODE_TYPE_MISMATCH: node '${nodeId}' category '${category}' requires schema node_type '${expectedSchemaType}', got '${schemaNodeType}'.`
        );
      }
    }

    if (agentId && !isKnownAgentId(agentId)) {
      errors.push(
        `UNKNOWN_AGENT_ID: node '${nodeId}' references unknown agent '${agentId}'.`
      );
    }

    if (category === "RISK") {
      if (
        mergedConfig.disabled === true ||
        mergedConfig.bypass === true ||
        mergedConfig.enabled === false
      ) {
        errors.push(
          `RISK_GATE_BYPASS: RISK node '${nodeId}' cannot be disabled or bypassed.`
        );
      }
    }
  }

  const seenEdgeIds = new Set<string>();
  const adj = new Map<string, string[]>();
  const inDegree = new Map<string, number>();
  for (const nid of nodeMap.keys()) {
    adj.set(nid, []);
    inDegree.set(nid, 0);
  }

  for (const rawEdge of edges) {
    const edgeId = String(rawEdge.edge_id ?? rawEdge.id ?? "").trim();
    if (seenEdgeIds.has(edgeId)) {
      errors.push(`DUPLICATE_EDGE_ID: '${edgeId}' appears multiple times.`);
    }
    seenEdgeIds.add(edgeId);

    const condition = rawEdge.data?.condition ?? rawEdge.condition ?? null;
    if (condition) {
      scanCodeInjection(condition, `edges.${edgeId}.condition`, errors);
    }

    if (!nodeMap.has(rawEdge.source)) {
      errors.push(
        `INVALID_EDGE: edge '${edgeId}' source '${rawEdge.source}' does not exist.`
      );
      continue;
    }
    if (!nodeMap.has(rawEdge.target)) {
      errors.push(
        `INVALID_EDGE: edge '${edgeId}' target '${rawEdge.target}' does not exist.`
      );
      continue;
    }
    if (rawEdge.source === rawEdge.target) {
      errors.push(`CYCLE_DETECTED: self-loop on node '${rawEdge.source}'.`);
    }

    adj.get(rawEdge.source)?.push(rawEdge.target);
    inDegree.set(rawEdge.target, (inDegree.get(rawEdge.target) ?? 0) + 1);

    const srcCat = categories.get(rawEdge.source);
    const tgtCat = categories.get(rawEdge.target);
    if (srcCat && tgtCat) {
      const srcMeta = CATEGORY_MAP[srcCat];
      const tgtMeta = CATEGORY_MAP[tgtCat];
      if (srcMeta.emits.length === 0) {
        errors.push(
          `PORT_INCOMPATIBLE: terminal node '${rawEdge.source}' (${srcCat}) cannot emit to '${rawEdge.target}'.`
        );
      } else if (tgtMeta.accepts.length === 0) {
        errors.push(
          `PORT_INCOMPATIBLE: entry node '${rawEdge.target}' (${tgtCat}) cannot accept input from '${rawEdge.source}'.`
        );
      } else {
        const compat = arePortsCompatible(srcCat, tgtCat);
        if (!compat.compatible) {
          errors.push(
            `PORT_INCOMPATIBLE: edge '${edgeId}' connects '${rawEdge.source}' (${srcCat} emits [${[...srcMeta.emits].sort().join(", ")}]) to '${rawEdge.target}' (${tgtCat} accepts [${[...tgtMeta.accepts].sort().join(", ")}]).`
          );
        }
      }
    }
  }

  // Kahn's topological sort for DAG cycle detection
  const indegWork = new Map<string, number>(inDegree);
  const queue: string[] = [];
  for (const [nid, deg] of indegWork.entries()) {
    if (deg === 0) queue.push(nid);
  }
  const topoOrder: string[] = [];
  let qHead = 0;
  while (qHead < queue.length) {
    const curr = queue[qHead++];
    if (curr === undefined) break;
    topoOrder.push(curr);
    for (const nxt of adj.get(curr) ?? []) {
      const nextDeg = (indegWork.get(nxt) ?? 0) - 1;
      indegWork.set(nxt, nextDeg);
      if (nextDeg === 0) queue.push(nxt);
    }
  }

  const hasCycle = topoOrder.length !== nodeMap.size;
  if (hasCycle) {
    errors.push(
      "CYCLE_DETECTED: workflow graph contains a cycle and is not a valid DAG."
    );
  }

  // Trigger & reachability checks
  const triggerNodes: string[] = [];
  for (const [nid, cat] of categories.entries()) {
    if (cat === "TRIGGER") triggerNodes.push(nid);
  }

  const entrySet = new Set<string>(triggerNodes);
  for (const [nid, deg] of inDegree.entries()) {
    if (deg === 0) entrySet.add(nid);
  }
  const entryNodes = [...entrySet].sort();

  if (triggerNodes.length === 0) {
    warnings.push("NO_TRIGGER_NODE: workflow has no explicit TRIGGER node.");
  }

  const reachable = new Set<string>();
  const bfs = triggerNodes.length > 0 ? [...triggerNodes] : [...entryNodes];
  let bHead = 0;
  while (bHead < bfs.length) {
    const curr = bfs[bHead++];
    if (curr === undefined || reachable.has(curr)) continue;
    reachable.add(curr);
    for (const nxt of adj.get(curr) ?? []) {
      if (!reachable.has(nxt)) bfs.push(nxt);
    }
  }

  const unreachable = [...nodeMap.keys()]
    .filter((nid) => !reachable.has(nid))
    .sort();
  for (const nid of unreachable) {
    warnings.push(
      `DISCONNECTED_NODE: node '${nid}' is unreachable from trigger nodes.`
    );
  }

  for (const [nid, cat] of categories.entries()) {
    const degIn = inDegree.get(nid) ?? 0;
    const outs = adj.get(nid) ?? [];
    if (degIn === 0 && outs.length === 0 && nodeMap.size > 1) {
      warnings.push(
        `ISOLATED_NODE: node '${nid}' has no incoming or outgoing edges.`
      );
    }
    if (cat === "CONDITIONAL" && outs.length === 0) {
      warnings.push(
        `BRANCH_DEAD_END: CONDITIONAL node '${nid}' has no outgoing branch.`
      );
    }
  }

  // Mandatory RISK gate enforcement (exact BFS blocking RISK nodes)
  const riskNodes = new Set<string>();
  const execNodes: string[] = [];
  for (const [nid, cat] of categories.entries()) {
    if (cat === "RISK") riskNodes.add(nid);
    if (cat === "EXECUTION") execNodes.push(nid);
  }
  const hasRiskGate = riskNodes.size > 0;

  if (execNodes.length > 0) {
    if (riskNodes.size === 0) {
      errors.push(
        `RISK_GATE_BYPASS: workflow contains EXECUTION node(s) [${execNodes.join(", ")}] without any RISK gate node.`
      );
    } else {
      for (const execId of execNodes) {
        const bypassPath = findPathWithoutNodes(entryNodes, execId, adj, riskNodes);
        if (bypassPath !== null) {
          errors.push(
            `RISK_GATE_BYPASS: path ${bypassPath.join(" -> ")} reaches EXECUTION node '${execId}' without passing through a RISK gate.`
          );
        }
      }
    }
  }

  return {
    valid: errors.length === 0,
    errors,
    warnings,
    has_risk_gate: hasRiskGate,
    has_cycle: hasCycle,
    unreachable_nodes: unreachable,
    execution_order: hasCycle ? [] : topoOrder,
  };
}

export function extractErrorCode(message: string): string {
  const idx = message.indexOf(":");
  if (idx > 0) {
    return message.slice(0, idx).trim();
  }
  return "VALIDATION_ERROR";
}

export interface ValidationHighlights {
  nodeErrors: Map<string, string[]>;
  nodeWarnings: Map<string, string[]>;
  edgeErrors: Map<string, string[]>;
  hasRiskGateBypass: boolean;
}

export function extractValidationHighlights(
  result: WorkflowValidationResult,
  nodeIds: readonly string[],
  edges: readonly { id: string; source: string; target: string }[]
): ValidationHighlights {
  const nodeErrors = new Map<string, string[]>();
  const nodeWarnings = new Map<string, string[]>();
  const edgeErrors = new Map<string, string[]>();

  const pushMap = (map: Map<string, string[]>, key: string, msg: string) => {
    const existing = map.get(key);
    if (existing) {
      if (!existing.includes(msg)) existing.push(msg);
    } else {
      map.set(key, [msg]);
    }
  };

  let hasRiskGateBypass = false;

  for (const err of result.errors) {
    if (err.startsWith("RISK_GATE_BYPASS")) {
      hasRiskGateBypass = true;
    }
    for (const nid of nodeIds) {
      if (
        err.includes(`'${nid}'`) ||
        err.includes(`nodes.${nid}.`) ||
        err.includes(`[${nid}]`) ||
        err.includes(` ${nid} ->`) ||
        err.includes(`-> ${nid} `) ||
        err.includes(`-> ${nid}`)
      ) {
        pushMap(nodeErrors, nid, err);
      }
    }
    for (const edge of edges) {
      if (
        err.includes(`edge '${edge.id}'`) ||
        err.includes(`edges.${edge.id}.`)
      ) {
        pushMap(edgeErrors, edge.id, err);
      }
      if (
        err.startsWith("RISK_GATE_BYPASS") &&
        err.includes(`${edge.source} -> ${edge.target}`)
      ) {
        pushMap(edgeErrors, edge.id, err);
      }
    }
  }

  for (const warn of result.warnings) {
    for (const nid of nodeIds) {
      if (warn.includes(`'${nid}'`)) {
        pushMap(nodeWarnings, nid, warn);
      }
    }
  }

  for (const nid of result.unreachable_nodes) {
    const msg = `DISCONNECTED_NODE: node '${nid}' is unreachable from trigger nodes.`;
    pushMap(nodeWarnings, nid, msg);
  }

  return { nodeErrors, nodeWarnings, edgeErrors, hasRiskGateBypass };
}

/* ============================================================================
 * Conversion Helpers: React Flow <-> Canonical Backend WorkflowDefinition
 * ========================================================================== */

export function createFlowNodeFromCategory(
  category: NodeCategory,
  position: { x: number; y: number },
  overrides?: Partial<{
    id: string;
    label: string;
    agentId: string | null;
    timeoutSeconds: number;
    retryCount: number;
    config: Record<string, unknown>;
    isLocked: boolean;
  }>
): WorkflowFlowNode {
  const meta = CATEGORY_MAP[category];
  const suffix = Math.random().toString(36).slice(2, 7);
  const id = overrides?.id ?? `${meta.shortLabel.toLowerCase()}_${suffix}`;
  const baseConfig: Record<string, unknown> = {
    ...meta.defaultConfig,
    ...(overrides?.config ?? {}),
    category,
  };
  return {
    id,
    type: "nexusNode",
    position,
    data: {
      category,
      label: overrides?.label ?? meta.label,
      agentId:
        overrides?.agentId !== undefined ? overrides.agentId : meta.defaultAgentId,
      timeoutSeconds: overrides?.timeoutSeconds ?? meta.defaultTimeoutSeconds,
      retryCount: overrides?.retryCount ?? meta.defaultRetryCount,
      config: baseConfig,
      isLocked: overrides?.isLocked ?? meta.lockedByDefault,
      status: "IDLE",
      validationErrors: [],
      validationWarnings: [],
      debugMode: false,
      executionOrder: null,
      lastLatencyMs: null,
      lastOutputSummary: null,
    },
  };
}

export function fromWorkflowDefinition(def: WorkflowDefinition): {
  nodes: WorkflowFlowNode[];
  edges: WorkflowFlowEdge[];
} {
  const nodes: WorkflowFlowNode[] = def.nodes.map((node) => {
    const resolved =
      resolveNodeCategoryFromSchema({
        node_type: node.node_type,
        label: node.label,
        agent_id: node.agent_id,
        config: node.config,
      }) ?? "MARKET_DATA";
    const meta = CATEGORY_MAP[resolved];
    const rawCfg = { ...(node.config ?? {}) };
    const timeoutVal =
      typeof rawCfg.timeout_seconds === "number" &&
      Number.isFinite(rawCfg.timeout_seconds)
        ? rawCfg.timeout_seconds
        : meta.defaultTimeoutSeconds;
    const retryVal =
      typeof rawCfg.retry_count === "number" &&
      Number.isFinite(rawCfg.retry_count)
        ? rawCfg.retry_count
        : meta.defaultRetryCount;

    delete rawCfg.timeout_seconds;
    delete rawCfg.retry_count;
    rawCfg.category = resolved;

    return {
      id: node.node_id,
      type: "nexusNode",
      position: { x: node.position_x, y: node.position_y },
      data: {
        category: resolved,
        label: node.label,
        agentId: node.agent_id ?? null,
        timeoutSeconds: timeoutVal,
        retryCount: retryVal,
        config: rawCfg,
        isLocked: Boolean(node.is_locked || meta.lockedByDefault),
        status: "IDLE",
        validationErrors: [],
        validationWarnings: [],
        debugMode: false,
        executionOrder: null,
        lastLatencyMs: null,
        lastOutputSummary: null,
      },
    };
  });

  const nodeCatById = new Map<string, NodeCategory>(
    nodes.map((n) => [n.id, n.data.category])
  );

  const edges: WorkflowFlowEdge[] = def.edges.map((edge) => {
    const srcCat = nodeCatById.get(edge.source);
    const tgtCat = nodeCatById.get(edge.target);
    const compat: PortCompatibility =
      srcCat && tgtCat
        ? arePortsCompatible(srcCat, tgtCat)
        : { compatible: true, sharedPorts: [] };
    return {
      id: edge.edge_id,
      source: edge.source,
      target: edge.target,
      label: edge.label ?? edge.condition ?? undefined,
      animated: Boolean(edge.animated),
      type: "smoothstep",
      data: {
        condition: edge.condition ?? null,
        portWarning: compat.compatible ? null : compat.reason ?? "Incompatible ports",
        validationError: null,
        runActive: false,
      },
    };
  });

  return { nodes, edges };
}

export function toWorkflowDefinition(
  meta: {
    workflow_id: string;
    name: string;
    description: string;
    version: number;
    is_active?: boolean;
    metadata?: Record<string, unknown>;
  },
  nodes: readonly WorkflowFlowNode[],
  edges: readonly WorkflowFlowEdge[]
): WorkflowDefinition {
  const wfNodes: WorkflowNode[] = nodes.map((node) => {
    const catMeta = CATEGORY_MAP[node.data.category];
    const cleanConfig: Record<string, unknown> = {
      ...node.data.config,
      category: node.data.category,
      timeout_seconds: node.data.timeoutSeconds,
      retry_count: node.data.retryCount,
    };
    return {
      node_id: node.id,
      node_type: catMeta.schemaNodeType,
      label: node.data.label,
      agent_id: node.data.agentId ?? null,
      position_x: Math.round(node.position.x),
      position_y: Math.round(node.position.y),
      config: cleanConfig,
      is_locked: node.data.isLocked,
    };
  });

  const wfEdges: WorkflowEdge[] = edges.map((edge) => ({
    edge_id: edge.id,
    source: edge.source,
    target: edge.target,
    label: typeof edge.label === "string" ? edge.label : null,
    condition: edge.data?.condition ?? null,
    animated: Boolean(edge.animated),
  }));

  return {
    workflow_id: meta.workflow_id.trim() || "custom_workflow",
    name: meta.name.trim() || "Custom Workflow",
    description: meta.description,
    version: Math.max(1, Math.trunc(meta.version || 1)),
    is_active: meta.is_active ?? true,
    nodes: wfNodes,
    edges: wfEdges,
    metadata: meta.metadata ?? {},
  };
}

/* ============================================================================
 * Mandatory Bypass Sample (TRIGGER -> STRATEGY -> EXECUTION)
 * ========================================================================== */

export function buildBypassSample(): {
  workflow: WorkflowDefinition;
  nodes: WorkflowFlowNode[];
  edges: WorkflowFlowEdge[];
} {
  const workflow: WorkflowDefinition = {
    workflow_id: "bypass_test_sample",
    name: "Risk Gate Bypass Test (INVALID)",
    description:
      "Intentionally omits C01 AEGIS Risk Gate between STRATEGY and EXECUTION to prove mandatory RISK_GATE_BYPASS enforcement.",
    version: 1,
    is_active: false,
    nodes: [
      {
        node_id: "trigger_bypass",
        node_type: "TRIGGER",
        label: "Bar Close Trigger",
        agent_id: null,
        position_x: 80,
        position_y: 180,
        config: { category: "TRIGGER", timeframe: "M15" },
        is_locked: false,
      },
      {
        node_id: "strategy_bypass",
        node_type: "AGENT",
        label: "Direct Strategy Signal",
        agent_id: "B04_BLAZE",
        position_x: 380,
        position_y: 180,
        config: { category: "STRATEGY", strategy_id: "ema_trend_following" },
        is_locked: false,
      },
      {
        node_id: "exec_bypass",
        node_type: "EXECUTION",
        label: "D01 STRIKE Executor (Ungated)",
        agent_id: "D01_STRIKE",
        position_x: 700,
        position_y: 180,
        config: { category: "EXECUTION" },
        is_locked: true,
      },
    ],
    edges: [
      {
        edge_id: "eb1",
        source: "trigger_bypass",
        target: "strategy_bypass",
        label: null,
        condition: null,
        animated: false,
      },
      {
        edge_id: "eb2",
        source: "strategy_bypass",
        target: "exec_bypass",
        label: "bypass_attempt",
        condition: null,
        animated: false,
      },
    ],
    metadata: { bypass_test: true },
  };

  const { nodes, edges } = fromWorkflowDefinition(workflow);
  return { workflow, nodes, edges };
}

/* ============================================================================
 * Built-in Offline Fallback Templates (exact mirror of backend templates)
 * ========================================================================== */

export function getBuiltinTemplateFallbacks(): WorkflowDefinition[] {
  return [
    {
      workflow_id: "tmpl_ema_trend_v1",
      name: "EMA Trend Pipeline",
      description:
        "Deterministic EMA Trend Following pipeline gated by C01 AEGIS.",
      version: 1,
      is_active: true,
      nodes: [
        { node_id: "trigger_bar", node_type: "TRIGGER", label: "Bar Close Trigger", agent_id: null, config: { category: "TRIGGER", timeframe: "M15" }, position_x: 40, position_y: 180, is_locked: false },
        { node_id: "scout_data", node_type: "AGENT", label: "A01 Market Data", agent_id: "A01_SCOUT", config: { category: "MARKET_DATA" }, position_x: 300, position_y: 180, is_locked: false },
        { node_id: "blaze_ta", node_type: "AGENT", label: "B04 Technical Analysis", agent_id: "B04_BLAZE", config: { category: "TECHNICAL_ANALYSIS" }, position_x: 560, position_y: 180, is_locked: false },
        { node_id: "ema_strat", node_type: "AGENT", label: "EMA Trend Strategy", agent_id: "B04_BLAZE", config: { category: "STRATEGY", strategy_id: "ema_trend_following" }, position_x: 820, position_y: 180, is_locked: false },
        { node_id: "fusion_gate", node_type: "AGENT", label: "B09 Signal Fusion", agent_id: "B09_FUSION", config: { category: "SIGNAL_FUSION" }, position_x: 1080, position_y: 180, is_locked: false },
        { node_id: "aegis_risk", node_type: "RISK_GATE", label: "C01 AEGIS Risk Gate", agent_id: "C01_AEGIS", config: { category: "RISK" }, is_locked: true, position_x: 1340, position_y: 180 },
        { node_id: "strike_exec", node_type: "EXECUTION", label: "D01 STRIKE Executor", agent_id: "D01_STRIKE", config: { category: "EXECUTION" }, is_locked: true, position_x: 1620, position_y: 80 },
        { node_id: "radar_mon", node_type: "AGENT", label: "D02 RADAR Monitor", agent_id: "D02_RADAR", config: { category: "MONITORING" }, is_locked: true, position_x: 1890, position_y: 80 },
        { node_id: "scribe_log", node_type: "SINK", label: "E03 SCRIBE Journal", agent_id: "E03_SCRIBE", config: { category: "JOURNAL" }, position_x: 1890, position_y: 280, is_locked: false },
        { node_id: "metric_eval", node_type: "SINK", label: "E02 METRIC Evaluation", agent_id: "E02_METRIC", config: { category: "EVALUATION" }, position_x: 2160, position_y: 180, is_locked: false },
      ],
      edges: [
        { edge_id: "e1", source: "trigger_bar", target: "scout_data", label: null, condition: null, animated: false },
        { edge_id: "e2", source: "scout_data", target: "blaze_ta", label: null, condition: null, animated: false },
        { edge_id: "e3", source: "blaze_ta", target: "ema_strat", label: null, condition: null, animated: false },
        { edge_id: "e4", source: "ema_strat", target: "fusion_gate", label: null, condition: null, animated: false },
        { edge_id: "e5", source: "fusion_gate", target: "aegis_risk", label: null, condition: null, animated: false },
        { edge_id: "e6", source: "aegis_risk", target: "strike_exec", label: "risk_approved", condition: "risk_approved", animated: false },
        { edge_id: "e7", source: "aegis_risk", target: "scribe_log", label: "risk_rejected", condition: "risk_rejected", animated: false },
        { edge_id: "e8", source: "strike_exec", target: "radar_mon", label: null, condition: null, animated: false },
        { edge_id: "e9", source: "radar_mon", target: "scribe_log", label: null, condition: null, animated: false },
        { edge_id: "e10", source: "scribe_log", target: "metric_eval", label: null, condition: null, animated: false },
      ],
      metadata: { template: true, strategy_id: "ema_trend_following" },
    },
    {
      workflow_id: "tmpl_ict_2022_v1",
      name: "ICT 2022 Multi-Agent Pipeline",
      description:
        "Multi-division ICT 2022 setup pipeline with news, macro, sentiment, ML, fusion, and mandatory C01 AEGIS risk gate.",
      version: 1,
      is_active: true,
      nodes: [
        { node_id: "trigger_kz", node_type: "TRIGGER", label: "Kill-Zone Trigger", agent_id: null, config: { category: "TRIGGER", timeframe: "M15" }, position_x: 40, position_y: 300, is_locked: false },
        { node_id: "scout_ohlcv", node_type: "AGENT", label: "A01 Market Data", agent_id: "A01_SCOUT", config: { category: "MARKET_DATA" }, position_x: 300, position_y: 300, is_locked: false },
        { node_id: "ghost_ict", node_type: "AGENT", label: "B01 ICT / SMC", agent_id: "B01_GHOST", config: { category: "ICT_SMC" }, position_x: 570, position_y: 40, is_locked: false },
        { node_id: "candle_pa", node_type: "AGENT", label: "B03 Price Action", agent_id: "B03_CANDLE", config: { category: "PRICE_ACTION" }, position_x: 570, position_y: 170, is_locked: false },
        { node_id: "sentinel_news", node_type: "AGENT", label: "A07 News Blackout", agent_id: "A07_SENTINEL", config: { category: "NEWS" }, position_x: 570, position_y: 300, is_locked: false },
        { node_id: "macro_ctx", node_type: "AGENT", label: "A04 Macro Context", agent_id: "A04_MACRO", config: { category: "FUNDAMENTAL" }, position_x: 570, position_y: 430, is_locked: false },
        { node_id: "pulse_sent", node_type: "AGENT", label: "A05 Sentiment Pulse", agent_id: "A05_PULSE", config: { category: "SENTIMENT" }, position_x: 570, position_y: 560, is_locked: false },
        { node_id: "ict_strat", node_type: "AGENT", label: "ICT 2022 Strategy", agent_id: "B01_GHOST", config: { category: "STRATEGY", strategy_id: "ict_2022_model" }, position_x: 850, position_y: 105, is_locked: false },
        { node_id: "neuron_ml", node_type: "AGENT", label: "B08 ML Inference", agent_id: "B08_NEURON", config: { category: "MACHINE_LEARNING" }, position_x: 850, position_y: 430, is_locked: false },
        { node_id: "fusion_ict", node_type: "AGENT", label: "B09 Signal Fusion", agent_id: "B09_FUSION", config: { category: "SIGNAL_FUSION" }, position_x: 1130, position_y: 300, is_locked: false },
        { node_id: "aegis_ict", node_type: "RISK_GATE", label: "C01 AEGIS Risk Gate", agent_id: "C01_AEGIS", config: { category: "RISK" }, is_locked: true, position_x: 1400, position_y: 300 },
        { node_id: "strike_ict", node_type: "EXECUTION", label: "D01 STRIKE Executor", agent_id: "D01_STRIKE", config: { category: "EXECUTION" }, is_locked: true, position_x: 1680, position_y: 180 },
        { node_id: "radar_ict", node_type: "AGENT", label: "D02 RADAR Monitor", agent_id: "D02_RADAR", config: { category: "MONITORING" }, is_locked: true, position_x: 1950, position_y: 180 },
        { node_id: "scribe_ict", node_type: "SINK", label: "E03 SCRIBE Journal", agent_id: "E03_SCRIBE", config: { category: "JOURNAL" }, position_x: 1950, position_y: 400, is_locked: false },
        { node_id: "metric_ict", node_type: "SINK", label: "E02 METRIC Eval", agent_id: "E02_METRIC", config: { category: "EVALUATION" }, position_x: 2220, position_y: 300, is_locked: false },
        { node_id: "argus_notify", node_type: "SINK", label: "E04 ARGUS Alert", agent_id: "E04_ARGUS", config: { category: "NOTIFICATION" }, position_x: 2490, position_y: 300, is_locked: false },
      ],
      edges: [
        { edge_id: "i1", source: "trigger_kz", target: "scout_ohlcv", label: null, condition: null, animated: false },
        { edge_id: "i2", source: "scout_ohlcv", target: "ghost_ict", label: null, condition: null, animated: false },
        { edge_id: "i3", source: "scout_ohlcv", target: "candle_pa", label: null, condition: null, animated: false },
        { edge_id: "i4", source: "scout_ohlcv", target: "sentinel_news", label: null, condition: null, animated: false },
        { edge_id: "i5", source: "scout_ohlcv", target: "macro_ctx", label: null, condition: null, animated: false },
        { edge_id: "i6", source: "scout_ohlcv", target: "pulse_sent", label: null, condition: null, animated: false },
        { edge_id: "i7", source: "scout_ohlcv", target: "neuron_ml", label: null, condition: null, animated: false },
        { edge_id: "i8", source: "ghost_ict", target: "ict_strat", label: null, condition: null, animated: false },
        { edge_id: "i9", source: "candle_pa", target: "ict_strat", label: null, condition: null, animated: false },
        { edge_id: "i10", source: "sentinel_news", target: "fusion_ict", label: null, condition: null, animated: false },
        { edge_id: "i11", source: "macro_ctx", target: "fusion_ict", label: null, condition: null, animated: false },
        { edge_id: "i12", source: "pulse_sent", target: "fusion_ict", label: null, condition: null, animated: false },
        { edge_id: "i13", source: "neuron_ml", target: "fusion_ict", label: null, condition: null, animated: false },
        { edge_id: "i14", source: "ict_strat", target: "fusion_ict", label: null, condition: null, animated: false },
        { edge_id: "i15", source: "fusion_ict", target: "aegis_ict", label: null, condition: null, animated: false },
        { edge_id: "i16", source: "aegis_ict", target: "strike_ict", label: "risk_approved", condition: "risk_approved", animated: false },
        { edge_id: "i17", source: "aegis_ict", target: "scribe_ict", label: "risk_rejected", condition: "risk_rejected", animated: false },
        { edge_id: "i18", source: "strike_ict", target: "radar_ict", label: null, condition: null, animated: false },
        { edge_id: "i19", source: "radar_ict", target: "scribe_ict", label: null, condition: null, animated: false },
        { edge_id: "i20", source: "scribe_ict", target: "metric_ict", label: null, condition: null, animated: false },
        { edge_id: "i21", source: "metric_ict", target: "argus_notify", label: null, condition: null, animated: false },
      ],
      metadata: { template: true, strategy_id: "ict_2022_model" },
    },
  ];
}

/* ============================================================================
 * JSON Import / Error Parsing Helpers
 * ========================================================================== */

export function parseWorkflowJson(raw: string): {
  workflow: WorkflowDefinition | null;
  error: string | null;
} {
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch (err) {
    return {
      workflow: null,
      error: `Invalid JSON: ${err instanceof Error ? err.message : "parse error"}`,
    };
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    return { workflow: null, error: "Workflow JSON must be an object." };
  }
  const obj = parsed as Record<string, unknown>;
  if (!Array.isArray(obj.nodes) || !Array.isArray(obj.edges)) {
    return {
      workflow: null,
      error: "Workflow JSON must contain 'nodes' and 'edges' arrays.",
    };
  }

  const normalizedNodes: WorkflowNode[] = [];
  for (const item of obj.nodes) {
    if (!item || typeof item !== "object" || Array.isArray(item)) {
      return { workflow: null, error: "Every entry in 'nodes' must be an object." };
    }
    const n = item as Record<string, unknown>;
    const nodeId = typeof n.node_id === "string" ? n.node_id : typeof n.id === "string" ? n.id : "";
    if (!nodeId) {
      return { workflow: null, error: "Every node must define a 'node_id'." };
    }
    const rawType = String(n.node_type ?? "AGENT").toUpperCase();
    const cfg =
      n.config && typeof n.config === "object" && !Array.isArray(n.config)
        ? { ...(n.config as Record<string, unknown>) }
        : {};
    const resolvedCat =
      resolveNodeCategoryFromSchema({
        node_type: rawType,
        label: typeof n.label === "string" ? n.label : nodeId,
        agent_id: typeof n.agent_id === "string" ? n.agent_id : null,
        config: cfg,
      }) ?? (isNodeCategory(rawType) ? rawType : "MARKET_DATA");
    cfg.category = cfg.category ?? resolvedCat;

    normalizedNodes.push({
      node_id: nodeId,
      node_type: CATEGORY_MAP[resolvedCat].schemaNodeType,
      label: typeof n.label === "string" ? n.label : nodeId,
      agent_id: typeof n.agent_id === "string" ? n.agent_id : null,
      position_x: typeof n.position_x === "number" ? n.position_x : 0,
      position_y: typeof n.position_y === "number" ? n.position_y : 0,
      config: cfg,
      is_locked: Boolean(n.is_locked),
    });
  }

  const normalizedEdges: WorkflowEdge[] = [];
  for (let i = 0; i < obj.edges.length; i++) {
    const item = obj.edges[i];
    if (!item || typeof item !== "object" || Array.isArray(item)) {
      return { workflow: null, error: "Every entry in 'edges' must be an object." };
    }
    const e = item as Record<string, unknown>;
    if (typeof e.source !== "string" || typeof e.target !== "string") {
      return {
        workflow: null,
        error: "Every edge must define string 'source' and 'target'.",
      };
    }
    normalizedEdges.push({
      edge_id:
        typeof e.edge_id === "string"
          ? e.edge_id
          : typeof e.id === "string"
          ? e.id
          : `e_imp_${i + 1}`,
      source: e.source,
      target: e.target,
      label: typeof e.label === "string" ? e.label : null,
      condition: typeof e.condition === "string" ? e.condition : null,
      animated: Boolean(e.animated),
    });
  }

  return {
    workflow: {
      workflow_id:
        typeof obj.workflow_id === "string" && obj.workflow_id.trim()
          ? obj.workflow_id.trim()
          : `imported_${Date.now().toString(36)}`,
      name:
        typeof obj.name === "string" && obj.name.trim()
          ? obj.name.trim()
          : "Imported Workflow",
      description: typeof obj.description === "string" ? obj.description : "",
      version:
        typeof obj.version === "number" && obj.version >= 1
          ? Math.trunc(obj.version)
          : 1,
      is_active: typeof obj.is_active === "boolean" ? obj.is_active : true,
      nodes: normalizedNodes,
      edges: normalizedEdges,
      metadata:
        obj.metadata && typeof obj.metadata === "object" && !Array.isArray(obj.metadata)
          ? (obj.metadata as Record<string, unknown>)
          : {},
    },
    error: null,
  };
}

export function extractApiValidationDetails(err: unknown): {
  message: string;
  errors: string[];
  warnings: string[];
} {
  if (err && typeof err === "object" && "details" in err) {
    const details = (err as { details?: unknown }).details;
    if (details && typeof details === "object" && "detail" in details) {
      const inner = (details as { detail?: unknown }).detail;
      if (inner && typeof inner === "object") {
        const innerObj = inner as Record<string, unknown>;
        const errs = Array.isArray(innerObj.errors)
          ? innerObj.errors.map(String)
          : [];
        const warns = Array.isArray(innerObj.warnings)
          ? innerObj.warnings.map(String)
          : [];
        if (errs.length > 0 || warns.length > 0) {
          return {
            message:
              typeof innerObj.code === "string"
                ? innerObj.code
                : "WORKFLOW_VALIDATION_FAILED",
            errors: errs,
            warnings: warns,
          };
        }
      } else if (typeof inner === "string") {
        return { message: inner, errors: [], warnings: [] };
      }
    }
  }
  return {
    message: err instanceof Error ? err.message : "Request failed",
    errors: [],
    warnings: [],
  };
}

/**
 * Normalize backend validation response into a strongly typed `WorkflowValidationResult`.
 */
export function normalizeValidationResponse(
  raw: Record<string, unknown>
): WorkflowValidationResult {
  return {
    valid: Boolean(raw.valid),
    errors: Array.isArray(raw.errors) ? raw.errors.map(String) : [],
    warnings: Array.isArray(raw.warnings) ? raw.warnings.map(String) : [],
    has_risk_gate: Boolean(raw.has_risk_gate),
    has_cycle: Boolean(raw.has_cycle),
    unreachable_nodes: Array.isArray(raw.unreachable_nodes)
      ? raw.unreachable_nodes.map(String)
      : [],
    execution_order: Array.isArray(raw.execution_order)
      ? raw.execution_order.map(String)
      : [],
  };
}

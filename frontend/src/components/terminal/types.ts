import type {
  Candle,
  DataSourceType,
  Timeframe,
} from "@/lib/types";

export const SUPPORTED_SYMBOLS = [
  "EURUSD",
  "GBPUSD",
  "USDJPY",
  "XAUUSD",
] as const;

export const SUPPORTED_TIMEFRAMES: Timeframe[] = [
  "M1",
  "M5",
  "M15",
  "M30",
  "H1",
  "H4",
  "D1",
];

export type ChartOverlayType =
  | "ORDER_BLOCK"
  | "FAIR_VALUE_GAP"
  | "LIQUIDITY_SWEEP"
  | "STRUCTURE_BOS"
  | "STRUCTURE_CHOCH"
  | "SUPPORT_RESISTANCE"
  | "EMA"
  | "TRADE_LEVEL"
  | "ZONE";

export interface ChartOverlayDTO {
  overlay_id: string;
  symbol: string;
  timeframe: Timeframe;
  overlay_type: ChartOverlayType;
  label: string;
  start_time_utc: string;
  end_time_utc?: string | null;
  price_high: number;
  price_low?: number | null;
  direction: "BULLISH" | "BEARISH" | "NEUTRAL";
  color: string;
  metadata: Record<string, unknown>;
}

export interface ICTScannerCounts {
  candles: number;
  overlays: number;
  bullish_fvgs: number;
  bearish_fvgs: number;
  order_blocks: number;
}

export interface ICTScannerResponse {
  symbol: string;
  timeframe: Timeframe;
  data_source: DataSourceType | string;
  regime: string;
  candles: Candle[];
  overlays: ChartOverlayDTO[];
  counts: ICTScannerCounts;
  generated_at_utc: string;
}

export interface IndicatorSummaryDTO {
  agent?: string;
  bar_count?: number;
  timestamp_utc?: string | null;
  close_time_utc?: string | null;
  close?: number | null;
  is_warmed_up?: boolean;
  values?: Record<string, number | null>;
  families?: Record<string, string>;
  signals?: {
    ema_trend_bias?: string;
    rsi_state?: string;
    macd_bias?: string;
    adx_strength?: string;
    di_bias?: string;
    price_vs_vwap?: string;
    bb_position?: number | null;
  };
}

export interface MarketScannerRow {
  symbol: string;
  timeframe: Timeframe | string;
  mid?: number;
  bid?: number;
  ask?: number;
  spread_points?: number;
  regime?: string;
  volatility_state?: string;
  is_stale?: boolean;
  source?: DataSourceType | string;
  indicators?: IndicatorSummaryDTO;
  status?: string;
  error?: string;
}

export interface SessionInfoDTO {
  name: "ASIA" | "LONDON" | "NEW_YORK" | "LONDON_NY_OVERLAP" | "OFF_HOURS";
  is_active: boolean;
  open_utc: string;
  close_utc: string;
  minutes_to_next_change?: number | null;
  liquidity_regime?: "LOW" | "NORMAL" | "HIGH";
}

export interface MarketSnapshotDTO {
  snapshot_id: string;
  symbol: string;
  timeframe: Timeframe;
  timestamp_utc: string;
  bid: number;
  ask: number;
  mid: number;
  spread_points: number;
  atr?: number | null;
  regime: string;
  volatility_state: "LOW" | "NORMAL" | "HIGH" | "EXTREME";
  session?: SessionInfoDTO | null;
  source: DataSourceType | string;
  is_stale: boolean;
  features: Record<string, string | number | boolean | null>;
  overlays?: ChartOverlayDTO[];
}

export interface OrderInfoDTO {
  order_id: string;
  order_request_id?: string | null;
  proposal_id?: string | null;
  risk_decision_id?: string | null;
  account_id: string;
  account_mode: string;
  broker_ticket?: string | null;
  symbol: string;
  side: "BUY" | "SELL";
  order_type: string;
  requested_volume: number;
  filled_volume: number;
  requested_price?: number | null;
  filled_price?: number | null;
  stop_loss?: number | null;
  take_profit?: number | null;
  slippage_points?: number | null;
  commission_usd: number;
  status: string;
  protection_verified: boolean;
  error_code?: string | null;
  error_message?: string | null;
  submitted_at?: string | null;
  executed_at?: string | null;
}

export interface RiskProfileDTO {
  profile_id?: string;
  risk_per_trade_pct?: number;
  hard_limit_pct?: number;
  max_daily_loss_pct?: number;
  max_weekly_loss_pct?: number;
  max_drawdown_pct?: number;
  max_open_positions?: number;
  min_rr?: number;
  max_spread_points?: number;
}

export interface RiskStatusDTO {
  agent_id?: string;
  kill_switch_active: boolean;
  account_mode: string;
  account_equity_usd: number;
  open_positions_count: number;
  cent_locked: boolean;
  standard_locked: boolean;
  profile?: RiskProfileDTO;
  execution_controls?: Record<string, unknown>;
}

export interface AnalyticsSummaryDTO {
  account_mode: string;
  balance_usd: number;
  equity_usd: number;
  total_trades: number;
  winning_trades: number;
  losing_trades: number;
  win_rate_pct: number;
  net_profit_usd: number;
  gross_profit_usd: number;
  gross_loss_usd: number;
  profit_factor: number | null;
  data_note?: string;
}

export interface EquityCurvePointDTO {
  timestamp_utc: string | null;
  balance: number;
  equity: number;
  drawdown_pct: number;
  open_positions: number;
}

export interface PromotionGatesDTO {
  active_mode: string;
  cent_locked: boolean;
  standard_locked: boolean;
  gates: Array<{
    gate_id: string;
    target_mode: string;
    unlocked: boolean;
    requirements: Array<{
      name: string;
      passed: boolean;
      detail?: string;
    }>;
  }>;
}

export interface AgentRunDTO {
  run_id: string;
  agent_id: string;
  task_id?: string | null;
  workflow_run_id?: string | null;
  status: string;
  state_before?: string | null;
  state_after?: string | null;
  latency_ms?: number | null;
  model_id?: string | null;
  summary?: string | null;
  started_at?: string | null;
  completed_at?: string | null;
}

export interface CycleSummaryDTO {
  workflow_run_id?: string;
  correlation_id?: string;
  symbol?: string;
  timeframe?: string;
  account_mode?: string;
  status?: string;
  aegis_ran?: boolean;
  executed?: boolean;
  rejection_reason?: string | null;
  has_conflict?: boolean;
  qa_passed?: boolean;
  degraded_agents?: string[];
  agent_count_executed?: number;
  latency_ms?: number;
}

export interface OverlayToggles {
  ema20: boolean;
  ema50: boolean;
  ema200: boolean;
  fvg: boolean;
  orderBlocks: boolean;
  pdOte: boolean;
  liquidity: boolean;
  structure: boolean;
  sessions: boolean;
  entries: boolean;
  priceLines: boolean;
}

export const DEFAULT_OVERLAY_TOGGLES: OverlayToggles = {
  ema20: true,
  ema50: true,
  ema200: true,
  fvg: true,
  orderBlocks: true,
  pdOte: false,
  liquidity: true,
  structure: true,
  sessions: true,
  entries: true,
  priceLines: true,
};

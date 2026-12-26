"use client";

import * as React from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Download,
  History,
  KeyRound,
  Play,
  RefreshCw,
  ShieldAlert,
  TriangleAlert,
} from "lucide-react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  ApiError,
  DEFAULT_API_BASE_URL,
  apiRequest,
  getApiToken,
} from "@/lib/api";
import type { BacktestMetrics, DataSourceType, StrategyStatus, Timeframe } from "@/lib/types";
import { cn, formatPct, formatPrice, formatUSD, formatUTC } from "@/lib/utils";
import { Alert } from "@/components/ui/alert";
import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

interface StrategyOption {
  strategy_id: string;
  name: string;
  version: string;
  status: StrategyStatus;
}

interface BacktestTradeItem {
  trade_id?: string;
  symbol?: string;
  side?: string;
  entry_time_utc?: string | null;
  exit_time_utc?: string | null;
  entry_price?: number;
  exit_price?: number;
  stop_loss?: number;
  take_profit?: number;
  volume?: number;
  gross_pnl_usd?: number;
  costs_usd?: number;
  net_pnl_usd?: number;
  r_multiple?: number;
  exit_reason?: string;
  bars_held?: number;
  metadata?: Record<string, unknown>;
}

interface SessionSummary {
  total_trades?: number;
  wins?: number;
  losses?: number;
  win_rate_pct?: number;
  net_profit_usd?: number;
  avg_r_multiple?: number;
}

interface BacktestLimitations {
  data_source?: string;
  is_synthetic?: boolean;
  data_warning?: string | null;
  historical_news_limitation?: string;
  hindsight_bias_note?: string;
  execution_precision_note?: string;
  swap_model_note?: string;
  loss_limit_disclaimer?: string;
}

interface BacktestRunFull {
  run_id: string;
  strategy_id: string;
  strategy_version: string;
  symbol: string;
  timeframe: Timeframe;
  dataset_source: DataSourceType;
  status: "QUEUED" | "RUNNING" | "COMPLETED" | "FAILED";
  metrics: BacktestMetrics;
  trades: BacktestTradeItem[];
  equity_curve: Array<Record<string, number | string>>;
  drawdown_curve?: Array<Record<string, number | string>>;
  parameters: Record<string, unknown>;
  zero_lookahead_verified: boolean;
  candle_ambiguity_count?: number;
  precision_mode?: "OHLCV_CONSERVATIVE" | "TICK_REPLAY";
  risk_rejections?: Array<Record<string, unknown>>;
  limitations?: BacktestLimitations;
  evaluation_report?: {
    session_breakdown?: Record<string, SessionSummary>;
    risk_rejection_reasons?: Record<string, number>;
    cost_breakdown?: Record<string, unknown>;
  };
  started_at: string;
  completed_at?: string | null;
  error_message?: string | null;
}

interface ReplayMeta {
  precision_mode?: string;
  candle_ambiguity_count?: number;
  limitations?: BacktestLimitations;
  risk_rejections_count?: number;
  risk_rejection_reasons?: Record<string, number>;
}

const SYMBOLS = ["EURUSD", "GBPUSD", "USDJPY", "XAUUSD"] as const;
const TIMEFRAMES: Timeframe[] = ["M1", "M5", "M15", "M30", "H1", "H4", "D1"];
const TYPICAL_SPREAD_POINTS: Record<string, number> = {
  EURUSD: 10,
  GBPUSD: 14,
  USDJPY: 12,
  XAUUSD: 25,
};

function classifyUtcSession(iso: string | null | undefined): string {
  if (!iso) return "UNKNOWN";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "UNKNOWN";
  const h = d.getUTCHours();
  if (h >= 12 && h < 16) return "LONDON_NY_OVERLAP";
  if (h >= 7 && h < 12) return "LONDON";
  if (h >= 16 && h < 21) return "NEW_YORK";
  if (h >= 0 && h < 7) return "ASIA";
  return "OFF_HOURS";
}

function formatAxisTime(iso: string): string {
  if (!iso) return "";
  return iso.slice(5, 16).replace("T", " ");
}

function statusVariant(status: string): BadgeVariant {
  if (status === "COMPLETED") return "emerald";
  if (status === "FAILED") return "crimson";
  return "amber";
}

export default function BacktestingPage() {
  const queryClient = useQueryClient();

  const [strategyId, setStrategyId] = React.useState("");
  const [symbol, setSymbol] = React.useState("EURUSD");
  const [timeframe, setTimeframe] = React.useState<Timeframe>("M15");
  const [initialBalance, setInitialBalance] = React.useState("1000");
  const [riskPerTradePct, setRiskPerTradePct] = React.useState("0.5");
  const [barLimit, setBarLimit] = React.useState("500");
  const [commissionPerLot, setCommissionPerLot] = React.useState("0");
  const [slippagePoints, setSlippagePoints] = React.useState("2");
  const [spreadMult, setSpreadMult] = React.useState("1.0");
  const [targetRr, setTargetRr] = React.useState("2.5");
  const [useBarWindow, setUseBarWindow] = React.useState(false);

  const [selectedRunId, setSelectedRunId] = React.useState<string | null>(null);
  const [lastExecutedRun, setLastExecutedRun] =
    React.useState<BacktestRunFull | null>(null);
  const [authMessage, setAuthMessage] = React.useState<string | null>(null);
  const [runError, setRunError] = React.useState<string | null>(null);
  const [exportStatus, setExportStatus] = React.useState<string | null>(null);

  const strategiesQuery = useQuery({
    queryKey: ["strategies"],
    queryFn: () => apiRequest<StrategyOption[]>("/strategies"),
  });

  const strategies = React.useMemo(
    () => strategiesQuery.data ?? [],
    [strategiesQuery.data]
  );

  React.useEffect(() => {
    if (!strategyId && strategies.length > 0) {
      const preferred =
        strategies.find((s) => s.status === "BASELINE_VALIDATED") ??
        strategies[0];
      if (preferred) setStrategyId(preferred.strategy_id);
    }
  }, [strategyId, strategies]);

  const runsQuery = useQuery({
    queryKey: ["backtest", "runs"],
    queryFn: () =>
      apiRequest<BacktestRunFull[]>("/backtest/runs", { query: { limit: 25 } }),
  });

  const runs = React.useMemo(() => runsQuery.data ?? [], [runsQuery.data]);

  React.useEffect(() => {
    if (!selectedRunId && !lastExecutedRun && runs.length > 0) {
      const first = runs[0];
      if (first) setSelectedRunId(first.run_id);
    }
  }, [selectedRunId, lastExecutedRun, runs]);

  const runDetailQuery = useQuery({
    queryKey: ["backtest", "run", selectedRunId],
    queryFn: () =>
      apiRequest<BacktestRunFull>(
        `/backtest/runs/${encodeURIComponent(selectedRunId ?? "")}`
      ),
    enabled: Boolean(
      selectedRunId &&
        (!lastExecutedRun || lastExecutedRun.run_id !== selectedRunId)
    ),
  });

  const runMutation = useMutation({
    mutationFn: async () => {
      const strat = strategies.find((s) => s.strategy_id === strategyId);
      const baseSpread = TYPICAL_SPREAD_POINTS[symbol] ?? 10;
      const mult = Math.max(0.1, Number(spreadMult) || 1.0);
      const parsedBal = Math.max(1, Number(initialBalance) || 1000);
      const parsedRisk = Math.min(100, Math.max(0.05, Number(riskPerTradePct) || 0.5));
      const parsedComm = Math.max(0, Number(commissionPerLot) || 0);
      const parsedSlip = Math.max(0, Number(slippagePoints) || 0);
      const parsedRr = Number(targetRr);
      const parsedBars = Math.min(5000, Math.max(60, Number(barLimit) || 500));

      let startTimeUtc: string | undefined;
      let endTimeUtc: string | undefined;

      // Only slice timestamps when user explicitly enables bar-limit windowing,
      // deriving real UTC bounds from actual stored candles.
      if (useBarWindow) {
        const candles = await apiRequest<Array<{ timestamp_utc: string }>>(
          "/market/candles",
          {
            query: { symbol, timeframe, limit: parsedBars },
          }
        );
        const firstCandle = candles[0];
        const lastCandle = candles[candles.length - 1];
        if (firstCandle && lastCandle) {
          startTimeUtc = firstCandle.timestamp_utc;
          endTimeUtc = lastCandle.timestamp_utc;
        }
      }

      const payload: Record<string, unknown> = {
        strategy_id: strategyId,
        strategy_version: strat?.version ?? "1.0.0",
        symbol,
        timeframe,
        initial_balance_usd: parsedBal,
        risk_per_trade_pct: parsedRisk,
        spread_points: Number((baseSpread * mult).toFixed(2)),
        slippage_points: parsedSlip,
        commission_per_lot_usd: parsedComm,
        dataset_source: "SYNTHETIC_SEED_DATA",
        parameters:
          Number.isFinite(parsedRr) && parsedRr > 0
            ? { target_rr: parsedRr }
            : {},
        random_seed: 42,
      };
      if (startTimeUtc) payload["start_time_utc"] = startTimeUtc;
      if (endTimeUtc) payload["end_time_utc"] = endTimeUtc;

      return apiRequest<BacktestRunFull>("/backtest/run", {
        method: "POST",
        body: payload,
        timeoutMs: 60_000,
      });
    },
    onSuccess: (res) => {
      setAuthMessage(null);
      setRunError(null);
      setLastExecutedRun(res);
      setSelectedRunId(res.run_id);
      void queryClient.invalidateQueries({ queryKey: ["backtest", "runs"] });
    },
    onError: (err) => {
      if (err instanceof ApiError && (err.status === 401 || err.status === 403)) {
        setAuthMessage(
          `Authentication required (HTTP ${err.status}): Save your NEXUS Bearer API token in Settings (localStorage key "nexus_api_token") to run backtests.`
        );
        setRunError(null);
      } else {
        setRunError(
          err instanceof Error ? err.message : "Backtest request failed."
        );
      }
    },
  });

  const activeRun: BacktestRunFull | null = React.useMemo(() => {
    if (lastExecutedRun && lastExecutedRun.run_id === selectedRunId) {
      return lastExecutedRun;
    }
    if (runDetailQuery.data) return runDetailQuery.data;
    return runs.find((r) => r.run_id === selectedRunId) ?? lastExecutedRun ?? null;
  }, [lastExecutedRun, selectedRunId, runDetailQuery.data, runs]);

  const replayMeta: ReplayMeta = React.useMemo(() => {
    const raw = activeRun?.parameters?.["_replay"];
    return raw && typeof raw === "object" ? (raw as ReplayMeta) : {};
  }, [activeRun]);

  const precisionMode =
    activeRun?.precision_mode ?? replayMeta.precision_mode ?? "OHLCV_CONSERVATIVE";
  const ambiguityCount =
    activeRun?.candle_ambiguity_count ?? replayMeta.candle_ambiguity_count ?? 0;
  const limitations: BacktestLimitations | undefined =
    activeRun?.limitations ?? replayMeta.limitations;

  const equityData = React.useMemo(() => {
    const pts = activeRun?.equity_curve ?? [];
    // Downsample evenly above 250 points for crisp fast Recharts rendering
    const step = pts.length > 250 ? Math.ceil(pts.length / 250) : 1;
    let peak = 0;
    const out: Array<{
      label: string;
      equity: number;
      balance: number;
      drawdownPct: number;
    }> = [];
    for (let i = 0; i < pts.length; i += 1) {
      const p = pts[i];
      if (!p) continue;
      const equity = Number(p["equity"] ?? p["balance"] ?? 0);
      const balance = Number(p["balance"] ?? equity);
      if (equity > peak) peak = equity;
      const rawDd = p["drawdown_pct"];
      const ddPct =
        rawDd !== undefined
          ? Number(rawDd)
          : peak > 0
            ? ((peak - equity) / peak) * 100
            : 0;
      if (i % step === 0 || i === pts.length - 1) {
        const ts = String(p["timestamp_utc"] ?? p["time"] ?? i);
        out.push({
          label: formatAxisTime(ts),
          equity: Number(equity.toFixed(2)),
          balance: Number(balance.toFixed(2)),
          drawdownPct: Number((-Math.abs(ddPct)).toFixed(3)),
        });
      }
    }
    return out;
  }, [activeRun]);

  const sessionData = React.useMemo(() => {
    const reportSessions = activeRun?.evaluation_report?.session_breakdown;
    if (reportSessions && Object.keys(reportSessions).length > 0) {
      return {
        source: "engine_report" as const,
        rows: Object.entries(reportSessions).map(([session, s]) => ({
          session,
          netPnl: Number((s.net_profit_usd ?? 0).toFixed(2)),
          trades: s.total_trades ?? 0,
          winRate: Number((s.win_rate_pct ?? 0).toFixed(1)),
        })),
      };
    }
    const trades = activeRun?.trades ?? [];
    const buckets = new Map<string, { netPnl: number; trades: number; wins: number }>();
    for (const tr of trades) {
      const metaSess =
        typeof tr.metadata?.["session"] === "string"
          ? tr.metadata["session"]
          : classifyUtcSession(tr.entry_time_utc);
      const prev = buckets.get(metaSess) ?? { netPnl: 0, trades: 0, wins: 0 };
      const pnl = Number(tr.net_pnl_usd ?? 0);
      prev.netPnl += pnl;
      prev.trades += 1;
      if (pnl > 0) prev.wins += 1;
      buckets.set(metaSess, prev);
    }
    return {
      source: "derived_from_trades" as const,
      rows: Array.from(buckets.entries())
        .sort((a, b) => a[0].localeCompare(b[0]))
        .map(([session, b]) => ({
          session,
          netPnl: Number(b.netPnl.toFixed(2)),
          trades: b.trades,
          winRate: b.trades > 0 ? Number(((b.wins / b.trades) * 100).toFixed(1)) : 0,
        })),
    };
  }, [activeRun]);

  const rejectionReasons = React.useMemo(() => {
    const reportRej = activeRun?.evaluation_report?.risk_rejection_reasons;
    if (reportRej && Object.keys(reportRej).length > 0) {
      return Object.entries(reportRej).sort((a, b) => b[1] - a[1]);
    }
    if (
      replayMeta.risk_rejection_reasons &&
      Object.keys(replayMeta.risk_rejection_reasons).length > 0
    ) {
      return Object.entries(replayMeta.risk_rejection_reasons).sort(
        (a, b) => b[1] - a[1]
      );
    }
    const list = activeRun?.risk_rejections ?? [];
    const counts = new Map<string, number>();
    for (const rec of list) {
      const codes = Array.isArray(rec["rejection_codes"])
        ? rec["rejection_codes"]
        : [];
      for (const code of codes) {
        const key = String(code);
        counts.set(key, (counts.get(key) ?? 0) + 1);
      }
    }
    return Array.from(counts.entries()).sort((a, b) => b[1] - a[1]);
  }, [activeRun, replayMeta]);

  const handleExport = async (format: "csv" | "json") => {
    if (!activeRun) return;
    setExportStatus(null);
    const url = `${DEFAULT_API_BASE_URL.replace(/\/+$/, "")}/backtest/runs/${encodeURIComponent(activeRun.run_id)}/export?format=${format}`;
    try {
      const token = getApiToken();
      const headers = new Headers();
      if (token) headers.set("Authorization", `Bearer ${token}`);
      const res = await fetch(url, { headers });
      if (!res.ok) {
        throw new Error(`Export failed (HTTP ${res.status})`);
      }
      const blob = await res.blob();
      const objectUrl = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = objectUrl;
      a.download = `backtest_${activeRun.run_id}.${format}`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(objectUrl);
      setExportStatus(`Exported backtest_${activeRun.run_id}.${format}`);
    } catch (err) {
      setExportStatus(
        err instanceof Error ? err.message : "Unable to export run."
      );
    }
  };

  const priceDigits =
    activeRun?.symbol === "USDJPY" ? 3 : activeRun?.symbol === "XAUUSD" ? 2 : 5;

  return (
    <div className="space-y-5 p-4 sm:p-6">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <History className="h-5 w-5 text-[#14b8a6]" />
            <h1 className="text-xl font-semibold tracking-tight text-[#e5edf8]">
              Backtesting Lab
            </h1>
            <Badge variant="amber">SYNTHETIC_SEED_DATA</Badge>
            <Badge variant="blue" className="font-mono">
              {precisionMode}
            </Badge>
          </div>
          <p className="mt-1 text-xs text-[#8fa1bb]">
            Zero-lookahead chronological replay (E01 REPLAY) using identical strategy, sizing, and AEGIS risk gating.
          </p>
        </div>

        <div className="flex items-center gap-2">
          {activeRun && (
            <>
              <Button
                variant="outline"
                size="sm"
                onClick={() => void handleExport("csv")}
              >
                <Download className="h-3.5 w-3.5" />
                Export CSV
              </Button>
              <Button
                variant="outline"
                size="sm"
                onClick={() => void handleExport("json")}
              >
                <Download className="h-3.5 w-3.5" />
                Export JSON
              </Button>
            </>
          )}
          <Button
            variant="outline"
            size="sm"
            onClick={() => void runsQuery.refetch()}
            disabled={runsQuery.isFetching}
          >
            <RefreshCw
              className={cn("h-3.5 w-3.5", runsQuery.isFetching && "animate-spin")}
            />
            Refresh Runs
          </Button>
        </div>
      </div>

      {exportStatus && (
        <Alert variant="info">{exportStatus}</Alert>
      )}

      {authMessage && (
        <Alert variant="danger" title="Operator Authentication Required">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <span>{authMessage}</span>
            <Link href="/settings">
              <Button variant="outline" size="sm">
                <KeyRound className="h-3.5 w-3.5" />
                Open Settings
              </Button>
            </Link>
          </div>
        </Alert>
      )}

      {runError && (
        <Alert variant="danger" title="Backtest Execution Error">
          {runError}
        </Alert>
      )}

      {/* Backtest Runner Form */}
      <Card>
        <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2 py-3.5">
          <div>
            <CardTitle>Run New Replay</CardTitle>
            <CardDescription>
              POST /api/v1/backtest/run · Strictly closed-bar causal evaluation (no future LLM hindsight)
            </CardDescription>
          </div>
          <div className="flex items-center gap-1.5">
            <Button
              type="button"
              variant={initialBalance === "1000" ? "secondary" : "ghost"}
              size="sm"
              onClick={() => setInitialBalance("1000")}
            >
              $1,000 Paper
            </Button>
            <Button
              type="button"
              variant={initialBalance === "15" ? "secondary" : "ghost"}
              size="sm"
              onClick={() => setInitialBalance("15")}
            >
              $15 Micro-Capital
            </Button>
          </div>
        </CardHeader>
        <CardContent className="p-4">
          <form
            className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5"
            onSubmit={(e) => {
              e.preventDefault();
              if (!strategyId) return;
              runMutation.mutate();
            }}
          >
            <div className="lg:col-span-2">
              <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                Strategy
              </label>
              <Select
                value={strategyId}
                onChange={(e) => setStrategyId(e.target.value)}
                disabled={strategies.length === 0}
              >
                {strategies.length === 0 ? (
                  <option value="">
                    {strategiesQuery.isError
                      ? "Strategies unavailable (backend offline)"
                      : "Loading strategies..."}
                  </option>
                ) : (
                  strategies.map((s) => (
                    <option key={s.strategy_id} value={s.strategy_id}>
                      {s.strategy_id} — {s.name} ({s.status})
                    </option>
                  ))
                )}
              </Select>
            </div>

            <div>
              <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                Symbol
              </label>
              <Select value={symbol} onChange={(e) => setSymbol(e.target.value)}>
                {SYMBOLS.map((s) => (
                  <option key={s} value={s}>
                    {s}
                  </option>
                ))}
              </Select>
            </div>

            <div>
              <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                Timeframe
              </label>
              <Select
                value={timeframe}
                onChange={(e) => setTimeframe(e.target.value as Timeframe)}
              >
                {TIMEFRAMES.map((tf) => (
                  <option key={tf} value={tf}>
                    {tf}
                  </option>
                ))}
              </Select>
            </div>

            <div>
              <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                Initial Balance ($)
              </label>
              <Input
                type="number"
                min="1"
                step="1"
                value={initialBalance}
                onChange={(e) => setInitialBalance(e.target.value)}
                className="font-mono-num"
              />
            </div>

            <div>
              <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                Risk / Trade (%)
              </label>
              <Input
                type="number"
                min="0.05"
                max="10"
                step="0.05"
                value={riskPerTradePct}
                onChange={(e) => setRiskPerTradePct(e.target.value)}
                className="font-mono-num"
              />
            </div>

            <div>
              <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                Bar Limit ({useBarWindow ? "Active" : "Full Dataset"})
              </label>
              <div className="flex items-center gap-2">
                <Input
                  type="number"
                  min="50"
                  max="5000"
                  step="10"
                  value={barLimit}
                  onChange={(e) => setBarLimit(e.target.value)}
                  disabled={!useBarWindow}
                  className="font-mono-num"
                />
                <input
                  type="checkbox"
                  checked={useBarWindow}
                  onChange={(e) => setUseBarWindow(e.target.checked)}
                  aria-label="Enable bar limit slicing"
                  title="Slice UTC bounds from last N candles"
                  className="h-4 w-4 accent-[#14b8a6]"
                />
              </div>
            </div>

            <div>
              <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                Commission ($/lot)
              </label>
              <Input
                type="number"
                min="0"
                step="0.5"
                value={commissionPerLot}
                onChange={(e) => setCommissionPerLot(e.target.value)}
                className="font-mono-num"
              />
            </div>

            <div>
              <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                Slippage (pts)
              </label>
              <Input
                type="number"
                min="0"
                step="0.5"
                value={slippagePoints}
                onChange={(e) => setSlippagePoints(e.target.value)}
                className="font-mono-num"
              />
            </div>

            <div>
              <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                Spread Mult (×{TYPICAL_SPREAD_POINTS[symbol] ?? 10}pt)
              </label>
              <Input
                type="number"
                min="0.5"
                max="5"
                step="0.25"
                value={spreadMult}
                onChange={(e) => setSpreadMult(e.target.value)}
                className="font-mono-num"
              />
            </div>

            <div>
              <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                target_rr Override
              </label>
              <Input
                type="number"
                min="0.5"
                max="10"
                step="0.1"
                value={targetRr}
                onChange={(e) => setTargetRr(e.target.value)}
                className="font-mono-num"
              />
            </div>

            <div className="flex items-end lg:col-span-4 justify-end gap-3">
              <span className="font-mono-num text-[11px] text-[#8fa1bb]">
                Effective spread:{" "}
                {((TYPICAL_SPREAD_POINTS[symbol] ?? 10) * (Number(spreadMult) || 1)).toFixed(1)} pts
              </span>
              <Button
                type="submit"
                disabled={runMutation.isPending || !strategyId}
              >
                <Play className="h-3.5 w-3.5" />
                {runMutation.isPending ? "Running Replay..." : "Execute Backtest"}
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>

      {/* Persisted runs + active result */}
      <div className="grid items-start gap-4 xl:grid-cols-12">
        {/* Persisted Runs List */}
        <Card className="xl:col-span-3">
          <CardHeader className="py-3">
            <CardTitle>Persisted Runs</CardTitle>
            <CardDescription>{runs.length} recent runs</CardDescription>
          </CardHeader>
          <CardContent className="p-2">
            {runsQuery.isLoading ? (
              <div className="space-y-2 p-2">
                {Array.from({ length: 5 }).map((_, i) => (
                  <Skeleton key={i} className="h-14 w-full" />
                ))}
              </div>
            ) : runsQuery.isError ? (
              <div className="p-2">
                <Alert variant="danger">
                  {runsQuery.error instanceof Error
                    ? runsQuery.error.message
                    : "Unable to load runs."}
                </Alert>
              </div>
            ) : runs.length === 0 ? (
              <EmptyState
                title="No persisted runs"
                description="Execute a backtest above to populate replay history."
                className="border-0 bg-transparent py-8"
              />
            ) : (
              <div className="max-h-[680px] space-y-1 overflow-y-auto pr-1">
                {runs.map((r) => {
                  const selected = activeRun?.run_id === r.run_id;
                  const net = r.metrics?.net_profit_usd ?? 0;
                  return (
                    <button
                      key={r.run_id}
                      type="button"
                      onClick={() => setSelectedRunId(r.run_id)}
                      className={cn(
                        "w-full rounded-md border p-2.5 text-left transition-colors",
                        selected
                          ? "border-[#14b8a6]/50 bg-[#172133]"
                          : "border-[#25334a]/70 bg-[#0e1522] hover:bg-[#172133]/60"
                      )}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="truncate font-mono text-[11px] font-medium text-[#e5edf8]">
                          {r.strategy_id}
                        </span>
                        <Badge variant={statusVariant(r.status)} className="px-1.5 py-0 text-[9px]">
                          {r.status}
                        </Badge>
                      </div>
                      <div className="font-mono-num mt-1 flex items-center justify-between text-[11px]">
                        <span className="text-[#8fa1bb]">
                          {r.symbol} · {r.timeframe}
                        </span>
                        <span
                          className={
                            net > 0
                              ? "text-[#10b981]"
                              : net < 0
                                ? "text-[#ef4444]"
                                : "text-[#8fa1bb]"
                          }
                        >
                          {formatUSD(net, { signed: true })}
                        </span>
                      </div>
                      <div className="font-mono-num mt-0.5 text-[10px] text-[#8fa1bb]">
                        {formatUTC(r.started_at, { includeSeconds: false })}
                      </div>
                    </button>
                  );
                })}
              </div>
            )}
          </CardContent>
        </Card>

        {/* Active Run Telemetry */}
        <div className="space-y-4 xl:col-span-9">
          {!activeRun ? (
            <EmptyState
              title="No backtest selected"
              description="Run a new replay or choose a persisted run from the left panel to inspect equity curves, session attribution, risk rejections, and trade logs."
            />
          ) : (
            <>
              {/* Limitations Warning Banner */}
              <Alert
                variant="warning"
                title={`Replay Precision: ${precisionMode} · Source: ${activeRun.dataset_source}`}
              >
                <div className="space-y-1 text-[11px]">
                  <p>
                    <strong>Data Provenance:</strong>{" "}
                    {limitations?.data_warning ??
                      activeRun.metrics.data_warning ??
                      "SYNTHETIC_SEED_DATA: Results reflect synthetic bars only and must NOT be treated as live trading expectancy."}
                  </p>
                  <p>
                    <strong>Historical News Limitation:</strong>{" "}
                    {limitations?.historical_news_limitation ??
                      "Historical macro calendar / news feeds are point-in-time redacted or seeded; real past news slippage may differ."}
                  </p>
                  <p>
                    <strong>Zero LLM Hindsight:</strong>{" "}
                    {limitations?.hindsight_bias_note ??
                      "No historical LLM predictions or future-leaking features were used during replay."}
                  </p>
                  <p>
                    <strong>Execution Precision:</strong>{" "}
                    {limitations?.execution_precision_note ??
                      "OHLCV_CONSERVATIVE fills SL first when both SL and TP touch within the same bar."}
                  </p>
                </div>
              </Alert>

              {/* Header meta */}
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-[#25334a] bg-[#111827] px-4 py-2.5 text-xs">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-mono font-semibold text-[#e5edf8]">
                    {activeRun.run_id}
                  </span>
                  <Badge variant="teal">
                    {activeRun.strategy_id} v{activeRun.strategy_version}
                  </Badge>
                  <Badge variant="outline" className="font-mono">
                    {activeRun.symbol} · {activeRun.timeframe}
                  </Badge>
                  <Badge
                    variant={activeRun.zero_lookahead_verified ? "emerald" : "crimson"}
                  >
                    {activeRun.zero_lookahead_verified
                      ? "ZERO-LOOKAHEAD VERIFIED"
                      : "LOOKAHEAD UNVERIFIED"}
                  </Badge>
                </div>
                <span className="font-mono-num text-[11px] text-[#8fa1bb]">
                  {formatUTC(activeRun.started_at)}
                </span>
              </div>

              {activeRun.status === "FAILED" && activeRun.error_message && (
                <Alert variant="danger" title="Run Failed">
                  {activeRun.error_message}
                </Alert>
              )}

              {/* KPI Grid */}
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
                {[
                  {
                    label: "Net Profit",
                    value: formatUSD(activeRun.metrics.net_profit_usd, {
                      signed: true,
                    }),
                    sub: formatPct(activeRun.metrics.net_return_pct, {
                      signed: true,
                    }),
                    tone:
                      activeRun.metrics.net_profit_usd > 0
                        ? "text-[#10b981]"
                        : activeRun.metrics.net_profit_usd < 0
                          ? "text-[#ef4444]"
                          : "text-[#e5edf8]",
                  },
                  {
                    label: "Win Rate",
                    value: formatPct(activeRun.metrics.win_rate_pct, {
                      decimals: 1,
                    }),
                    sub: `${activeRun.metrics.winning_trades}W / ${activeRun.metrics.losing_trades}L (${activeRun.metrics.total_trades})`,
                    tone: "text-[#e5edf8]",
                  },
                  {
                    label: "Profit Factor",
                    value:
                      activeRun.metrics.profit_factor != null
                        ? activeRun.metrics.profit_factor.toFixed(2)
                        : "—",
                    sub: `Gross +${formatUSD(activeRun.metrics.gross_profit_usd)} / -${formatUSD(Math.abs(activeRun.metrics.gross_loss_usd))}`,
                    tone: "text-[#e5edf8]",
                  },
                  {
                    label: "Expectancy",
                    value: `${activeRun.metrics.expectancy_r >= 0 ? "+" : ""}${activeRun.metrics.expectancy_r.toFixed(2)}R`,
                    sub: `${formatUSD(activeRun.metrics.expectancy_usd, { signed: true })} / trade`,
                    tone:
                      activeRun.metrics.expectancy_r > 0
                        ? "text-[#10b981]"
                        : activeRun.metrics.expectancy_r < 0
                          ? "text-[#ef4444]"
                          : "text-[#e5edf8]",
                  },
                  {
                    label: "Max Drawdown",
                    value: formatPct(activeRun.metrics.max_drawdown_pct, {
                      decimals: 2,
                    }),
                    sub: formatUSD(activeRun.metrics.max_drawdown_usd),
                    tone: "text-[#ef4444]",
                  },
                  {
                    label: "Sharpe Ratio",
                    value:
                      activeRun.metrics.sharpe_ratio != null
                        ? activeRun.metrics.sharpe_ratio.toFixed(2)
                        : "—",
                    sub: "Annualized return/vol",
                    tone: "text-[#e5edf8]",
                  },
                  {
                    label: "Sortino Ratio",
                    value:
                      activeRun.metrics.sortino_ratio != null
                        ? activeRun.metrics.sortino_ratio.toFixed(2)
                        : "—",
                    sub: "Downside deviation",
                    tone: "text-[#e5edf8]",
                  },
                  {
                    label: "Total Costs",
                    value: formatUSD(activeRun.metrics.total_costs_usd),
                    sub: "Commission + swap debits",
                    tone: "text-[#f59e0b]",
                  },
                  {
                    label: "Ambiguity Count",
                    value: String(ambiguityCount),
                    sub: "SL-first same-bar fills",
                    tone:
                      ambiguityCount > 0 ? "text-[#f59e0b]" : "text-[#10b981]",
                  },
                  {
                    label: "Ending Balance",
                    value: formatUSD(activeRun.metrics.ending_balance_usd),
                    sub: `Avg bars: ${activeRun.metrics.avg_bars_held.toFixed(1)}`,
                    tone: "text-[#5eead4]",
                  },
                ].map((k) => (
                  <Card key={k.label}>
                    <CardContent className="p-3">
                      <div className="text-[10px] uppercase tracking-wider text-[#8fa1bb]">
                        {k.label}
                      </div>
                      <div
                        className={cn(
                          "font-mono-num mt-1 text-lg font-semibold",
                          k.tone
                        )}
                      >
                        {k.value}
                      </div>
                      <div className="font-mono-num mt-0.5 truncate text-[10px] text-[#8fa1bb]">
                        {k.sub}
                      </div>
                    </CardContent>
                  </Card>
                ))}
              </div>

              {/* Equity & Drawdown Charts */}
              <div className="grid gap-4 lg:grid-cols-2">
                <Card>
                  <CardHeader className="py-3">
                    <CardTitle>Equity & Balance Curve</CardTitle>
                    <CardDescription>
                      Mark-to-market equity (teal) vs realized balance (blue)
                    </CardDescription>
                  </CardHeader>
                  <CardContent className="h-64 p-3">
                    {equityData.length === 0 ? (
                      <EmptyState
                        title="No equity curve points"
                        description="No bars were recorded for this run."
                        className="h-full border-0"
                      />
                    ) : (
                      <ResponsiveContainer width="100%" height="100%">
                        <AreaChart
                          data={equityData}
                          margin={{ top: 8, right: 12, bottom: 8, left: 0 }}
                        >
                          <defs>
                            <linearGradient id="btEqFill" x1="0" y1="0" x2="0" y2="1">
                              <stop offset="5%" stopColor="#14b8a6" stopOpacity={0.28} />
                              <stop offset="95%" stopColor="#14b8a6" stopOpacity={0} />
                            </linearGradient>
                          </defs>
                          <CartesianGrid
                            stroke="#25334a"
                            strokeDasharray="3 3"
                            vertical={false}
                          />
                          <XAxis
                            dataKey="label"
                            tick={{ fill: "#8fa1bb", fontSize: 10 }}
                            axisLine={{ stroke: "#25334a" }}
                            tickLine={false}
                            minTickGap={28}
                          />
                          <YAxis
                            domain={["auto", "auto"]}
                            tick={{ fill: "#8fa1bb", fontSize: 10 }}
                            axisLine={false}
                            tickLine={false}
                            tickFormatter={(v) => `$${Number(v).toFixed(0)}`}
                          />
                          <Tooltip
                            contentStyle={{
                              backgroundColor: "#111827",
                              border: "1px solid #25334a",
                              fontSize: 12,
                              color: "#e5edf8",
                            }}
                          />
                          <Area
                            type="monotone"
                            dataKey="equity"
                            name="Equity ($)"
                            stroke="#14b8a6"
                            strokeWidth={2}
                            fill="url(#btEqFill)"
                            isAnimationActive={false}
                          />
                          <Area
                            type="monotone"
                            dataKey="balance"
                            name="Balance ($)"
                            stroke="#3b82f6"
                            strokeWidth={1.5}
                            fill="none"
                            isAnimationActive={false}
                          />
                        </AreaChart>
                      </ResponsiveContainer>
                    )}
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader className="py-3">
                    <CardTitle>Drawdown Curve (%)</CardTitle>
                    <CardDescription>
                      Peak-to-trough underwater percentage across replay
                    </CardDescription>
                  </CardHeader>
                  <CardContent className="h-64 p-3">
                    {equityData.length === 0 ? (
                      <EmptyState
                        title="No drawdown curve"
                        description="No bars were recorded for this run."
                        className="h-full border-0"
                      />
                    ) : (
                      <ResponsiveContainer width="100%" height="100%">
                        <AreaChart
                          data={equityData}
                          margin={{ top: 8, right: 12, bottom: 8, left: 0 }}
                        >
                          <defs>
                            <linearGradient id="btDdFill" x1="0" y1="0" x2="0" y2="1">
                              <stop offset="5%" stopColor="#ef4444" stopOpacity={0} />
                              <stop offset="95%" stopColor="#ef4444" stopOpacity={0.3} />
                            </linearGradient>
                          </defs>
                          <CartesianGrid
                            stroke="#25334a"
                            strokeDasharray="3 3"
                            vertical={false}
                          />
                          <XAxis
                            dataKey="label"
                            tick={{ fill: "#8fa1bb", fontSize: 10 }}
                            axisLine={{ stroke: "#25334a" }}
                            tickLine={false}
                            minTickGap={28}
                          />
                          <YAxis
                            domain={["auto", 0]}
                            tick={{ fill: "#8fa1bb", fontSize: 10 }}
                            axisLine={false}
                            tickLine={false}
                            tickFormatter={(v) => `${Number(v).toFixed(1)}%`}
                          />
                          <ReferenceLine y={0} stroke="#25334a" />
                          <Tooltip
                            contentStyle={{
                              backgroundColor: "#111827",
                              border: "1px solid #25334a",
                              fontSize: 12,
                              color: "#e5edf8",
                            }}
                          />
                          <Area
                            type="monotone"
                            dataKey="drawdownPct"
                            name="Drawdown (%)"
                            stroke="#ef4444"
                            strokeWidth={1.75}
                            fill="url(#btDdFill)"
                            isAnimationActive={false}
                          />
                        </AreaChart>
                      </ResponsiveContainer>
                    )}
                  </CardContent>
                </Card>
              </div>

              {/* Session Breakdown + Risk Rejection Reasons */}
              <div className="grid gap-4 lg:grid-cols-2">
                <Card>
                  <CardHeader className="py-3">
                    <CardTitle>Session Breakdown (Net PnL $)</CardTitle>
                    <CardDescription>
                      {sessionData.source === "engine_report"
                        ? "From E02 METRIC evaluation report"
                        : "Derived from persisted trade UTC timestamps"}
                    </CardDescription>
                  </CardHeader>
                  <CardContent className="h-56 p-3">
                    {sessionData.rows.length === 0 ? (
                      <EmptyState
                        title="No trades for session breakdown"
                        description="This replay produced 0 closed trades."
                        className="h-full border-0"
                      />
                    ) : (
                      <ResponsiveContainer width="100%" height="100%">
                        <BarChart
                          data={sessionData.rows}
                          margin={{ top: 8, right: 12, bottom: 8, left: 0 }}
                        >
                          <CartesianGrid
                            stroke="#25334a"
                            strokeDasharray="3 3"
                            vertical={false}
                          />
                          <XAxis
                            dataKey="session"
                            tick={{ fill: "#8fa1bb", fontSize: 10 }}
                            axisLine={{ stroke: "#25334a" }}
                            tickLine={false}
                          />
                          <YAxis
                            tick={{ fill: "#8fa1bb", fontSize: 10 }}
                            axisLine={false}
                            tickLine={false}
                            tickFormatter={(v) => `$${Number(v).toFixed(0)}`}
                          />
                          <ReferenceLine y={0} stroke="#8fa1bb" strokeOpacity={0.4} />
                          <Tooltip
                            contentStyle={{
                              backgroundColor: "#111827",
                              border: "1px solid #25334a",
                              fontSize: 12,
                              color: "#e5edf8",
                            }}
                          />
                          <Bar dataKey="netPnl" name="Net PnL ($)" radius={[3, 3, 0, 0]}>
                            {sessionData.rows.map((row) => (
                              <Cell
                                key={row.session}
                                fill={row.netPnl >= 0 ? "#10b981" : "#ef4444"}
                              />
                            ))}
                          </Bar>
                        </BarChart>
                      </ResponsiveContainer>
                    )}
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader className="py-3">
                    <CardTitle className="flex items-center gap-2">
                      <ShieldAlert className="h-4 w-4 text-[#f59e0b]" />
                      Risk Rejection Reasons (C01 AEGIS)
                    </CardTitle>
                    <CardDescription>
                      Proposals rejected by isolated risk gates during replay
                    </CardDescription>
                  </CardHeader>
                  <CardContent className="p-4">
                    {rejectionReasons.length === 0 ? (
                      <div className="flex items-center gap-2 rounded-md border border-[#25334a] bg-[#0e1522] p-4 text-xs text-[#8fa1bb]">
                        <TriangleAlert className="h-4 w-4 text-[#14b8a6]" />
                        <span>
                          No risk rejection codes recorded for this run (total rejected:{" "}
                          <span className="font-mono-num text-[#e5edf8]">
                            {replayMeta.risk_rejections_count ??
                              activeRun.risk_rejections?.length ??
                              0}
                          </span>
                          ).
                        </span>
                      </div>
                    ) : (
                      <div className="space-y-2">
                        {rejectionReasons.map(([code, count]) => {
                          const max = rejectionReasons[0]?.[1] ?? 1;
                          const pct = max > 0 ? (count / max) * 100 : 0;
                          return (
                            <div key={code} className="space-y-1">
                              <div className="flex items-center justify-between text-xs">
                                <span className="font-mono text-[#e5edf8]">
                                  {code}
                                </span>
                                <span className="font-mono-num text-[#f59e0b]">
                                  {count}
                                </span>
                              </div>
                              <div className="h-1.5 w-full overflow-hidden rounded-full bg-[#0e1522]">
                                <div
                                  className="h-full bg-[#f59e0b]"
                                  style={{ width: `${pct}%` }}
                                />
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </CardContent>
                </Card>
              </div>

              {/* Trade History */}
              <Card className="overflow-hidden">
                <CardHeader className="py-3">
                  <CardTitle>
                    Trade History ({activeRun.trades.length})
                  </CardTitle>
                  <CardDescription>
                    Closed trades persisted with exact prices, volume, explicit costs, and R-multiples
                  </CardDescription>
                </CardHeader>
                {activeRun.trades.length === 0 ? (
                  <CardContent className="p-5">
                    <EmptyState
                      title="No executed trades"
                      description="Either no strategy signals fired or all proposals were blocked by AEGIS risk limits (check rejection reasons above)."
                    />
                  </CardContent>
                ) : (
                  <div className="max-h-96 overflow-auto">
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Side</TableHead>
                          <TableHead>Entry (UTC)</TableHead>
                          <TableHead>Exit (UTC)</TableHead>
                          <TableHead className="text-right">Entry</TableHead>
                          <TableHead className="text-right">Exit</TableHead>
                          <TableHead className="text-right">Vol</TableHead>
                          <TableHead className="text-right">Costs</TableHead>
                          <TableHead className="text-right">Net PnL</TableHead>
                          <TableHead className="text-right">R</TableHead>
                          <TableHead>Reason</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {activeRun.trades.map((tr, idx) => {
                          const net = Number(tr.net_pnl_usd ?? 0);
                          const rMult = Number(tr.r_multiple ?? 0);
                          return (
                            <TableRow key={tr.trade_id ?? idx}>
                              <TableCell>
                                <Badge
                                  variant={tr.side === "BUY" ? "emerald" : "crimson"}
                                >
                                  {tr.side ?? "—"}
                                </Badge>
                              </TableCell>
                              <TableCell className="font-mono-num whitespace-nowrap text-[11px] text-[#8fa1bb]">
                                {formatUTC(tr.entry_time_utc, {
                                  includeSeconds: false,
                                })}
                              </TableCell>
                              <TableCell className="font-mono-num whitespace-nowrap text-[11px] text-[#8fa1bb]">
                                {formatUTC(tr.exit_time_utc, {
                                  includeSeconds: false,
                                })}
                              </TableCell>
                              <TableCell className="font-mono-num text-right text-[#e5edf8]">
                                {formatPrice(tr.entry_price, priceDigits)}
                              </TableCell>
                              <TableCell className="font-mono-num text-right text-[#e5edf8]">
                                {formatPrice(tr.exit_price, priceDigits)}
                              </TableCell>
                              <TableCell className="font-mono-num text-right text-[#8fa1bb]">
                                {tr.volume != null ? tr.volume.toFixed(2) : "—"}
                              </TableCell>
                              <TableCell className="font-mono-num text-right text-[#f59e0b]">
                                {formatUSD(tr.costs_usd)}
                              </TableCell>
                              <TableCell
                                className={cn(
                                  "font-mono-num text-right font-medium",
                                  net > 0
                                    ? "text-[#10b981]"
                                    : net < 0
                                      ? "text-[#ef4444]"
                                      : "text-[#8fa1bb]"
                                )}
                              >
                                {formatUSD(net, { signed: true })}
                              </TableCell>
                              <TableCell
                                className={cn(
                                  "font-mono-num text-right",
                                  rMult > 0
                                    ? "text-[#10b981]"
                                    : rMult < 0
                                      ? "text-[#ef4444]"
                                      : "text-[#8fa1bb]"
                                )}
                              >
                                {rMult >= 0 ? "+" : ""}
                                {rMult.toFixed(2)}R
                              </TableCell>
                              <TableCell>
                                <Badge variant="outline">
                                  {tr.exit_reason ?? "—"}
                                </Badge>
                              </TableCell>
                            </TableRow>
                          );
                        })}
                      </TableBody>
                    </Table>
                  </div>
                )}
              </Card>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

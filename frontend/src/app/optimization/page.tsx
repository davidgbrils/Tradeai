"use client";

import * as React from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  KeyRound,
  Play,
  RefreshCw,
  SlidersHorizontal,
} from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { ApiError, apiRequest } from "@/lib/api";
import type { StrategyStatus, Timeframe } from "@/lib/types";
import { cn, formatPct, formatUSD, formatUTC } from "@/lib/utils";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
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
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

interface StrategyOption {
  strategy_id: string;
  name: string;
  version: string;
  status: StrategyStatus;
}

interface BacktestRunSummary {
  run_id: string;
  strategy_id: string;
  symbol: string;
  timeframe: string;
  metrics?: {
    total_trades?: number;
    net_profit_usd?: number;
  };
}

interface GridSearchResult {
  run_id: string;
  kind?: string;
  strategy_id: string;
  symbol: string;
  timeframe: string;
  objective: string;
  total_candidates: number;
  total_evaluated: number;
  best_params: Record<string, unknown>;
  best_score: number;
  results: Array<{
    run_id: string;
    status: string;
    params: Record<string, unknown>;
    score: number;
    total_trades: number;
    win_rate_pct: number;
    net_profit_usd: number;
    profit_factor: number | null;
    expectancy_r: number;
    max_drawdown_pct: number;
    sharpe_ratio: number | null;
    total_costs_usd: number;
    candle_ambiguity_count?: number;
    error_message?: string | null;
  }>;
  data_warning?: string | null;
}

interface CompareResult {
  run_id: string;
  symbol: string;
  timeframe: string;
  objective: string;
  best_strategy_id: string | null;
  comparison: Array<{
    strategy_id: string;
    strategy_status: string;
    status: string;
    total_trades: number;
    win_rate_pct: number;
    net_profit_usd: number;
    profit_factor: number | null;
    expectancy_r: number;
    max_drawdown_pct: number;
    sharpe_ratio: number | null;
    total_costs_usd: number;
    candle_ambiguity_count?: number;
    risk_rejection_count?: number;
    score: number;
  }>;
  data_warning?: string | null;
}

interface WalkForwardResult {
  run_id: string;
  strategy_id: string;
  symbol: string;
  timeframe: string;
  in_sample_avg_metric: number;
  out_of_sample_avg_metric: number;
  degradation_ratio: number | null;
  passed_robustness: boolean;
  windows: Array<{
    fold: number;
    train_start_utc: string;
    train_end_utc: string;
    test_start_utc: string;
    test_end_utc: string;
    train_bars: number;
    test_bars: number;
    best_params: Record<string, unknown>;
    in_sample_metric: number;
    out_of_sample_metric: number;
    in_sample_trades: number;
    out_of_sample_trades: number;
    in_sample_net_profit_usd: number;
    out_of_sample_net_profit_usd: number;
    out_of_sample_drawdown_pct: number;
    out_of_sample_win_rate_pct: number;
  }>;
}

interface MonteCarloResult {
  run_id: string;
  simulations: number;
  median_ending_balance: number;
  p05_ending_balance: number;
  p95_ending_balance: number;
  p05_max_drawdown_pct?: number;
  median_max_drawdown_pct: number;
  p95_max_drawdown_pct: number;
  probability_of_loss_pct: number;
  probability_of_ruin_pct: number;
  method?: string;
  seed?: number;
  distribution: Array<{
    bin_start: number;
    bin_end: number;
    count: number;
    pct: number;
  }>;
}

interface CostSensitivityResult {
  run_id: string;
  strategy_id: string;
  symbol: string;
  timeframe: string;
  baseline_net_profit_usd: number;
  remains_profitable_at_2x_spread: boolean;
  scenarios: Array<{
    spread_multiplier: number;
    slippage_points: number;
    status: string;
    total_trades: number;
    win_rate_pct: number;
    net_profit_usd: number;
    net_profit_delta_usd: number;
    profit_factor: number | null;
    expectancy_r: number;
    max_drawdown_pct: number;
    total_costs_usd: number;
    risk_rejection_count: number;
  }>;
  data_warning?: string | null;
}

interface OptimizationRunLog {
  run_id: string;
  kind: string;
  created_at: string;
  [key: string]: unknown;
}

const SYMBOLS = ["EURUSD", "GBPUSD", "USDJPY", "XAUUSD"] as const;
const TIMEFRAMES: Timeframe[] = ["M5", "M15", "M30", "H1", "H4", "D1"];
const OBJECTIVES = [
  "EXPECTANCY_R",
  "NET_PROFIT",
  "SHARPE",
  "PROFIT_FACTOR",
] as const;

export default function OptimizationPage() {
  const queryClient = useQueryClient();
  const [activeTab, setActiveTab] = React.useState("grid");

  // Shared base_request params
  const [strategyId, setStrategyId] = React.useState("");
  const [symbol, setSymbol] = React.useState("EURUSD");
  const [timeframe, setTimeframe] = React.useState<Timeframe>("M15");
  const [initialBalance, setInitialBalance] = React.useState("1000");
  const [riskPerTradePct, setRiskPerTradePct] = React.useState("0.5");
  const [objective, setObjective] = React.useState<string>("EXPECTANCY_R");

  // Grid Search
  const [gridJson, setGridJson] = React.useState(
    '{\n  "target_rr": [1.5, 2.0, 2.5, 3.0]\n}'
  );
  const [gridMaxRuns, setGridMaxRuns] = React.useState("12");
  const [gridResult, setGridResult] = React.useState<GridSearchResult | null>(
    null
  );

  // Compare
  const [compareIds, setCompareIds] = React.useState<string[]>([]);
  const [compareResult, setCompareResult] =
    React.useState<CompareResult | null>(null);

  // Walk-Forward
  const [wfGridJson, setWfGridJson] = React.useState(
    '{\n  "target_rr": [1.5, 2.5]\n}'
  );
  const [wfFolds, setWfFolds] = React.useState("3");
  const [wfTrainRatio, setWfTrainRatio] = React.useState("0.7");
  const [wfResult, setWfResult] = React.useState<WalkForwardResult | null>(null);

  // Monte Carlo
  const [mcRunId, setMcRunId] = React.useState("");
  const [mcCustomPnl, setMcCustomPnl] = React.useState("");
  const [mcIterations, setMcIterations] = React.useState("500");
  const [mcRuinPct, setMcRuinPct] = React.useState("50");
  const [mcMethod, setMcMethod] = React.useState<"bootstrap" | "reshuffle">(
    "bootstrap"
  );
  const [mcResult, setMcResult] = React.useState<MonteCarloResult | null>(null);

  // Cost Sensitivity
  const [spreadMultsStr, setSpreadMultsStr] = React.useState("1.0, 1.5, 2.0");
  const [slippagesStr, setSlippagesStr] = React.useState("0.0, 2.0, 5.0");
  const [costResult, setCostResult] =
    React.useState<CostSensitivityResult | null>(null);

  // Recent runs drawer/inspector
  const [selectedLogRun, setSelectedLogRun] =
    React.useState<OptimizationRunLog | null>(null);

  const [authMessage, setAuthMessage] = React.useState<string | null>(null);
  const [errorMessage, setErrorMessage] = React.useState<string | null>(null);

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
      const base =
        strategies.find((s) => s.status === "BASELINE_VALIDATED") ??
        strategies[0];
      if (base) setStrategyId(base.strategy_id);
    }
    if (compareIds.length === 0 && strategies.length > 0) {
      const defaults = strategies
        .filter((s) => s.status === "BASELINE_VALIDATED")
        .map((s) => s.strategy_id);
      setCompareIds(
        defaults.length > 0
          ? defaults
          : strategies.slice(0, 3).map((s) => s.strategy_id)
      );
    }
  }, [strategies, strategyId, compareIds.length]);

  const btRunsQuery = useQuery({
    queryKey: ["backtest", "runs"],
    queryFn: () =>
      apiRequest<BacktestRunSummary[]>("/backtest/runs", {
        query: { limit: 25 },
      }),
  });
  const btRuns = React.useMemo(() => btRunsQuery.data ?? [], [btRunsQuery.data]);

  const optRunsQuery = useQuery({
    queryKey: ["optimization", "runs"],
    queryFn: () => apiRequest<OptimizationRunLog[]>("/optimization/runs"),
  });
  const optRuns = React.useMemo(
    () => optRunsQuery.data ?? [],
    [optRunsQuery.data]
  );

  const handleApiError = (err: unknown) => {
    if (err instanceof ApiError && (err.status === 401 || err.status === 403)) {
      setAuthMessage(
        `Authentication required (HTTP ${err.status}): Save your NEXUS Bearer API token in Settings (localStorage key "nexus_api_token") to run optimization jobs.`
      );
      setErrorMessage(null);
    } else {
      setErrorMessage(
        err instanceof Error ? err.message : "Optimization request failed."
      );
    }
  };

  const buildBaseRequest = (overrideStrategyId?: string) => {
    const sid = overrideStrategyId ?? strategyId;
    const strat = strategies.find((s) => s.strategy_id === sid);
    return {
      strategy_id: sid,
      strategy_version: strat?.version ?? "1.0.0",
      symbol,
      timeframe,
      initial_balance_usd: Math.max(1, Number(initialBalance) || 1000),
      risk_per_trade_pct: Math.min(
        100,
        Math.max(0.05, Number(riskPerTradePct) || 0.5)
      ),
      spread_points: symbol === "XAUUSD" ? 25 : symbol === "GBPUSD" ? 14 : 10,
      slippage_points: 2.0,
      commission_per_lot_usd: 0.0,
      dataset_source: "SYNTHETIC_SEED_DATA",
      parameters: {},
      random_seed: 42,
    };
  };

  const gridMutation = useMutation({
    mutationFn: async () => {
      let parsedGrid: Record<string, unknown[]>;
      try {
        parsedGrid = JSON.parse(gridJson) as Record<string, unknown[]>;
      } catch {
        throw new Error("Invalid parameter grid JSON.");
      }
      return apiRequest<GridSearchResult>("/optimization/grid", {
        method: "POST",
        body: {
          base_request: buildBaseRequest(),
          param_grid: parsedGrid,
          max_runs: Math.min(200, Math.max(1, Number(gridMaxRuns) || 12)),
          objective,
        },
        timeoutMs: 120_000,
      });
    },
    onSuccess: (res) => {
      setAuthMessage(null);
      setErrorMessage(null);
      setGridResult(res);
      void queryClient.invalidateQueries({ queryKey: ["optimization", "runs"] });
    },
    onError: handleApiError,
  });

  const compareMutation = useMutation({
    mutationFn: async () => {
      if (compareIds.length === 0) {
        throw new Error("Select at least one strategy to compare.");
      }
      return apiRequest<CompareResult>("/optimization/compare", {
        method: "POST",
        body: {
          base_request: buildBaseRequest(compareIds[0]),
          strategy_ids: compareIds,
          objective,
        },
        timeoutMs: 120_000,
      });
    },
    onSuccess: (res) => {
      setAuthMessage(null);
      setErrorMessage(null);
      setCompareResult(res);
      void queryClient.invalidateQueries({ queryKey: ["optimization", "runs"] });
    },
    onError: handleApiError,
  });

  const wfMutation = useMutation({
    mutationFn: async () => {
      let parsedGrid: Record<string, unknown[]>;
      try {
        parsedGrid = JSON.parse(wfGridJson) as Record<string, unknown[]>;
      } catch {
        throw new Error("Invalid walk-forward parameter grid JSON.");
      }
      return apiRequest<WalkForwardResult>("/optimization/walk-forward", {
        method: "POST",
        body: {
          base_request: buildBaseRequest(),
          param_grid: parsedGrid,
          folds: Math.min(10, Math.max(2, Number(wfFolds) || 3)),
          train_ratio: Math.min(0.94, Math.max(0.21, Number(wfTrainRatio) || 0.7)),
          objective,
          max_runs_per_fold: 10,
          min_oos_trades: 1,
        },
        timeoutMs: 120_000,
      });
    },
    onSuccess: (res) => {
      setAuthMessage(null);
      setErrorMessage(null);
      setWfResult(res);
      void queryClient.invalidateQueries({ queryKey: ["optimization", "runs"] });
    },
    onError: handleApiError,
  });

  const mcMutation = useMutation({
    mutationFn: async () => {
      const parsedPnl = mcCustomPnl
        .split(/[,\s]+/)
        .map((s) => s.trim())
        .filter(Boolean)
        .map(Number)
        .filter((n) => Number.isFinite(n));
      if (parsedPnl.length === 0 && !mcRunId) {
        throw new Error(
          "Select a persisted backtest run_id or enter comma-separated trade PnL values."
        );
      }
      return apiRequest<MonteCarloResult>("/optimization/monte-carlo", {
        method: "POST",
        body: {
          trades_pnl: parsedPnl,
          run_id: parsedPnl.length === 0 ? mcRunId : null,
          initial_balance: Math.max(1, Number(initialBalance) || 1000),
          iterations: Math.min(10000, Math.max(50, Number(mcIterations) || 500)),
          seed: 42,
          ruin_threshold_pct: Math.min(
            100,
            Math.max(1, Number(mcRuinPct) || 50)
          ),
          method: mcMethod,
        },
        timeoutMs: 60_000,
      });
    },
    onSuccess: (res) => {
      setAuthMessage(null);
      setErrorMessage(null);
      setMcResult(res);
      void queryClient.invalidateQueries({ queryKey: ["optimization", "runs"] });
    },
    onError: handleApiError,
  });

  const costMutation = useMutation({
    mutationFn: async () => {
      const spreadMults = spreadMultsStr
        .split(",")
        .map((s) => Number(s.trim()))
        .filter((n) => Number.isFinite(n) && n > 0);
      const slippages = slippagesStr
        .split(",")
        .map((s) => Number(s.trim()))
        .filter((n) => Number.isFinite(n) && n >= 0);
      if (spreadMults.length === 0 || slippages.length === 0) {
        throw new Error("Enter at least one spread multiplier and slippage level.");
      }
      return apiRequest<CostSensitivityResult>(
        "/optimization/cost-sensitivity",
        {
          method: "POST",
          body: {
            base_request: buildBaseRequest(),
            spread_multipliers: spreadMults,
            slippage_values: slippages,
          },
          timeoutMs: 120_000,
        }
      );
    },
    onSuccess: (res) => {
      setAuthMessage(null);
      setErrorMessage(null);
      setCostResult(res);
      void queryClient.invalidateQueries({ queryKey: ["optimization", "runs"] });
    },
    onError: handleApiError,
  });

  const toggleCompareId = (sid: string) => {
    setCompareIds((prev) =>
      prev.includes(sid) ? prev.filter((x) => x !== sid) : [...prev, sid]
    );
  };

  const mcFanData = React.useMemo(() => {
    if (!mcResult) return [];
    const init = Number(initialBalance) || 1000;
    return [
      { label: "Initial Balance", balance: init, fill: "#3b82f6" },
      {
        label: "P05 (Worst 5%)",
        balance: Number(mcResult.p05_ending_balance.toFixed(2)),
        fill: "#ef4444",
      },
      {
        label: "P50 (Median)",
        balance: Number(mcResult.median_ending_balance.toFixed(2)),
        fill: "#14b8a6",
      },
      {
        label: "P95 (Best 5%)",
        balance: Number(mcResult.p95_ending_balance.toFixed(2)),
        fill: "#10b981",
      },
    ];
  }, [mcResult, initialBalance]);

  const mcDistData = React.useMemo(() => {
    if (!mcResult) return [];
    return mcResult.distribution.map((d) => ({
      bucket: `$${Math.round(d.bin_start)}–$${Math.round(d.bin_end)}`,
      count: d.count,
      pct: d.pct,
    }));
  }, [mcResult]);

  return (
    <div className="space-y-5 p-4 sm:p-6">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <SlidersHorizontal className="h-5 w-5 text-[#14b8a6]" />
            <h1 className="text-xl font-semibold tracking-tight text-[#e5edf8]">
              Optimization Lab
            </h1>
            <Badge variant="amber">SYNTHETIC_SEED_DATA</Badge>
          </div>
          <p className="mt-1 text-xs text-[#8fa1bb]">
            Grid search, multi-strategy comparison, rolling walk-forward validation, Monte Carlo stress testing, and cost sensitivity.
          </p>
        </div>

        <Button
          variant="outline"
          size="sm"
          onClick={() => void optRunsQuery.refetch()}
          disabled={optRunsQuery.isFetching}
        >
          <RefreshCw
            className={cn("h-3.5 w-3.5", optRunsQuery.isFetching && "animate-spin")}
          />
          Refresh Runs
        </Button>
      </div>

      <Alert variant="warning" title="Overfitting & Synthetic Data Warning">
        Parameter optimization on{" "}
        <span className="font-mono font-semibold">SYNTHETIC_SEED_DATA</span> is
        strictly for pipeline verification. Never treat in-sample grid winners
        as live trading edge without out-of-sample walk-forward robustness and
        broker historical validation.
      </Alert>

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

      {errorMessage && (
        <Alert variant="danger" title="Optimization Request Error">
          {errorMessage}
        </Alert>
      )}

      {/* Shared Context Bar */}
      <Card>
        <CardContent className="grid gap-3 p-4 sm:grid-cols-2 lg:grid-cols-6">
          <div className="lg:col-span-2">
            <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
              Primary Strategy
            </label>
            <Select
              value={strategyId}
              onChange={(e) => setStrategyId(e.target.value)}
            >
              {strategies.map((s) => (
                <option key={s.strategy_id} value={s.strategy_id}>
                  {s.strategy_id} — {s.name}
                </option>
              ))}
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
              Balance ($)
            </label>
            <Input
              type="number"
              min="1"
              value={initialBalance}
              onChange={(e) => setInitialBalance(e.target.value)}
              className="font-mono-num"
            />
          </div>
          <div>
            <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
              Objective
            </label>
            <Select
              value={objective}
              onChange={(e) => setObjective(e.target.value)}
            >
              {OBJECTIVES.map((o) => (
                <option key={o} value={o}>
                  {o}
                </option>
              ))}
            </Select>
          </div>
        </CardContent>
      </Card>

      {/* Tabs */}
      <Tabs value={activeTab} onValueChange={setActiveTab}>
        <TabsList className="flex-wrap">
          <TabsTrigger value="grid">Grid Search</TabsTrigger>
          <TabsTrigger value="compare">Strategy Compare</TabsTrigger>
          <TabsTrigger value="walk-forward">Walk-Forward</TabsTrigger>
          <TabsTrigger value="monte-carlo">Monte Carlo</TabsTrigger>
          <TabsTrigger value="cost-sensitivity">Cost Sensitivity</TabsTrigger>
          <TabsTrigger value="runs">Recent Runs ({optRuns.length})</TabsTrigger>
        </TabsList>

        {/* GRID SEARCH */}
        <TabsContent value="grid" className="space-y-4">
          <Card>
            <CardHeader className="py-3">
              <CardTitle>Deterministic Grid Search</CardTitle>
              <CardDescription>
                POST /api/v1/optimization/grid · Evaluates combinations on cached OHLCV/MTF bars
              </CardDescription>
            </CardHeader>
            <CardContent className="grid gap-4 p-4 lg:grid-cols-3">
              <div className="lg:col-span-2">
                <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                  Parameter Grid (JSON)
                </label>
                <textarea
                  value={gridJson}
                  onChange={(e) => setGridJson(e.target.value)}
                  rows={4}
                  className="font-mono-num w-full rounded-md border border-[#25334a] bg-[#0b111c] p-3 text-xs text-[#e5edf8] focus:border-[#14b8a6] focus:outline-none"
                />
              </div>
              <div className="space-y-3">
                <div>
                  <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                    Max Runs
                  </label>
                  <Input
                    type="number"
                    min="1"
                    max="200"
                    value={gridMaxRuns}
                    onChange={(e) => setGridMaxRuns(e.target.value)}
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
                <Button
                  className="w-full"
                  disabled={gridMutation.isPending || !strategyId}
                  onClick={() => gridMutation.mutate()}
                >
                  <Play className="h-3.5 w-3.5" />
                  {gridMutation.isPending ? "Searching..." : "Run Grid Search"}
                </Button>
              </div>
            </CardContent>
          </Card>

          {gridResult && (
            <div className="space-y-4">
              {gridResult.data_warning && (
                <Alert variant="warning">{gridResult.data_warning}</Alert>
              )}
              <div className="grid gap-3 sm:grid-cols-4">
                <Card>
                  <CardContent className="p-3.5">
                    <div className="text-[10px] uppercase text-[#8fa1bb]">
                      Evaluated / Candidates
                    </div>
                    <div className="font-mono-num mt-1 text-xl font-semibold text-[#e5edf8]">
                      {gridResult.total_evaluated} / {gridResult.total_candidates}
                    </div>
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="p-3.5">
                    <div className="text-[10px] uppercase text-[#8fa1bb]">
                      Best Score ({gridResult.objective})
                    </div>
                    <div className="font-mono-num mt-1 text-xl font-semibold text-[#14b8a6]">
                      {gridResult.best_score.toFixed(4)}
                    </div>
                  </CardContent>
                </Card>
                <Card className="sm:col-span-2">
                  <CardContent className="p-3.5">
                    <div className="text-[10px] uppercase text-[#8fa1bb]">
                      Best Params
                    </div>
                    <div className="font-mono-num mt-1 truncate text-xs text-[#e5edf8]">
                      {JSON.stringify(gridResult.best_params)}
                    </div>
                  </CardContent>
                </Card>
              </div>

              <Card>
                <CardHeader className="py-3">
                  <CardTitle>Ranked Grid Candidates</CardTitle>
                </CardHeader>
                <CardContent className="h-56 p-3">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart
                      data={gridResult.results.map((r, i) => ({
                        name: `#${i + 1}`,
                        score: r.score,
                        netPnl: r.net_profit_usd,
                      }))}
                    >
                      <CartesianGrid
                        stroke="#25334a"
                        strokeDasharray="3 3"
                        vertical={false}
                      />
                      <XAxis
                        dataKey="name"
                        tick={{ fill: "#8fa1bb", fontSize: 10 }}
                        axisLine={{ stroke: "#25334a" }}
                      />
                      <YAxis
                        tick={{ fill: "#8fa1bb", fontSize: 10 }}
                        axisLine={false}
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
                      <Bar dataKey="score" name={`Score (${gridResult.objective})`} fill="#14b8a6" radius={[3, 3, 0, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </CardContent>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Params</TableHead>
                      <TableHead className="text-right">Score</TableHead>
                      <TableHead className="text-right">Trades</TableHead>
                      <TableHead className="text-right">Win %</TableHead>
                      <TableHead className="text-right">Net PnL</TableHead>
                      <TableHead className="text-right">PF</TableHead>
                      <TableHead className="text-right">Exp R</TableHead>
                      <TableHead className="text-right">Max DD</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {gridResult.results.map((row, idx) => (
                      <TableRow key={row.run_id ?? idx}>
                        <TableCell className="font-mono-num text-[11px] text-[#e5edf8]">
                          {JSON.stringify(row.params)}
                        </TableCell>
                        <TableCell className="font-mono-num text-right text-[#5eead4]">
                          {row.score.toFixed(4)}
                        </TableCell>
                        <TableCell className="font-mono-num text-right">
                          {row.total_trades}
                        </TableCell>
                        <TableCell className="font-mono-num text-right">
                          {formatPct(row.win_rate_pct, { decimals: 1 })}
                        </TableCell>
                        <TableCell
                          className={cn(
                            "font-mono-num text-right",
                            row.net_profit_usd >= 0
                              ? "text-[#10b981]"
                              : "text-[#ef4444]"
                          )}
                        >
                          {formatUSD(row.net_profit_usd, { signed: true })}
                        </TableCell>
                        <TableCell className="font-mono-num text-right">
                          {row.profit_factor != null
                            ? row.profit_factor.toFixed(2)
                            : "—"}
                        </TableCell>
                        <TableCell className="font-mono-num text-right">
                          {row.expectancy_r.toFixed(2)}R
                        </TableCell>
                        <TableCell className="font-mono-num text-right text-[#ef4444]">
                          {formatPct(row.max_drawdown_pct, { decimals: 2 })}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </Card>
            </div>
          )}
        </TabsContent>

        {/* MULTI-STRATEGY COMPARE */}
        <TabsContent value="compare" className="space-y-4">
          <Card>
            <CardHeader className="py-3">
              <CardTitle>Multi-Strategy Side-by-Side Comparison</CardTitle>
              <CardDescription>
                POST /api/v1/optimization/compare · Identical data window and cost assumptions
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4 p-4">
              <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
                {strategies.map((s) => {
                  const checked = compareIds.includes(s.strategy_id);
                  return (
                    <label
                      key={s.strategy_id}
                      className={cn(
                        "flex cursor-pointer items-center justify-between gap-2 rounded-md border px-3 py-2 text-xs transition-colors",
                        checked
                          ? "border-[#14b8a6]/50 bg-[#14b8a6]/10"
                          : "border-[#25334a] bg-[#0e1522] hover:bg-[#172133]"
                      )}
                    >
                      <span className="flex items-center gap-2 min-w-0">
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => toggleCompareId(s.strategy_id)}
                          className="accent-[#14b8a6]"
                        />
                        <span className="truncate font-mono text-[11px] text-[#e5edf8]">
                          {s.strategy_id}
                        </span>
                      </span>
                      <Badge
                        variant={
                          s.status === "BASELINE_VALIDATED"
                            ? "emerald"
                            : "amber"
                        }
                        className="text-[9px]"
                      >
                        {s.status === "BASELINE_VALIDATED" ? "BASE" : "EXP"}
                      </Badge>
                    </label>
                  );
                })}
              </div>
              <div className="flex justify-end">
                <Button
                  disabled={compareMutation.isPending || compareIds.length === 0}
                  onClick={() => compareMutation.mutate()}
                >
                  <Play className="h-3.5 w-3.5" />
                  {compareMutation.isPending
                    ? "Comparing..."
                    : `Compare ${compareIds.length} Strategies`}
                </Button>
              </div>
            </CardContent>
          </Card>

          {compareResult && (
            <Card className="overflow-hidden">
              <CardHeader className="py-3">
                <CardTitle>
                  Comparison Ranking · Best:{" "}
                  <span className="font-mono text-[#5eead4]">
                    {compareResult.best_strategy_id ?? "—"}
                  </span>
                </CardTitle>
                {compareResult.data_warning && (
                  <CardDescription className="text-[#fcd34d]">
                    {compareResult.data_warning}
                  </CardDescription>
                )}
              </CardHeader>
              <CardContent className="h-60 p-3">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart
                    data={compareResult.comparison.map((r) => ({
                      strategy: r.strategy_id,
                      netPnl: r.net_profit_usd,
                      score: r.score,
                    }))}
                    margin={{ top: 8, right: 12, bottom: 20, left: 0 }}
                  >
                    <CartesianGrid
                      stroke="#25334a"
                      strokeDasharray="3 3"
                      vertical={false}
                    />
                    <XAxis
                      dataKey="strategy"
                      tick={{ fill: "#8fa1bb", fontSize: 10 }}
                      axisLine={{ stroke: "#25334a" }}
                    />
                    <YAxis
                      tick={{ fill: "#8fa1bb", fontSize: 10 }}
                      axisLine={false}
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
                    <Bar dataKey="netPnl" name="Net PnL ($)" radius={[3, 3, 0, 0]}>
                      {compareResult.comparison.map((row) => (
                        <Cell
                          key={row.strategy_id}
                          fill={row.net_profit_usd >= 0 ? "#10b981" : "#ef4444"}
                        />
                      ))}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              </CardContent>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Strategy</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead className="text-right">Score</TableHead>
                    <TableHead className="text-right">Trades</TableHead>
                    <TableHead className="text-right">Win %</TableHead>
                    <TableHead className="text-right">Net PnL</TableHead>
                    <TableHead className="text-right">Exp R</TableHead>
                    <TableHead className="text-right">Max DD</TableHead>
                    <TableHead className="text-right">Rejections</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {compareResult.comparison.map((r) => (
                    <TableRow key={r.strategy_id}>
                      <TableCell className="font-mono text-[#e5edf8]">
                        {r.strategy_id}
                      </TableCell>
                      <TableCell>
                        <Badge
                          variant={
                            r.strategy_status === "BASELINE_VALIDATED"
                              ? "emerald"
                              : "amber"
                          }
                        >
                          {r.strategy_status}
                        </Badge>
                      </TableCell>
                      <TableCell className="font-mono-num text-right text-[#5eead4]">
                        {r.score.toFixed(4)}
                      </TableCell>
                      <TableCell className="font-mono-num text-right">
                        {r.total_trades}
                      </TableCell>
                      <TableCell className="font-mono-num text-right">
                        {formatPct(r.win_rate_pct, { decimals: 1 })}
                      </TableCell>
                      <TableCell
                        className={cn(
                          "font-mono-num text-right",
                          r.net_profit_usd >= 0
                            ? "text-[#10b981]"
                            : "text-[#ef4444]"
                        )}
                      >
                        {formatUSD(r.net_profit_usd, { signed: true })}
                      </TableCell>
                      <TableCell className="font-mono-num text-right">
                        {r.expectancy_r.toFixed(2)}R
                      </TableCell>
                      <TableCell className="font-mono-num text-right text-[#ef4444]">
                        {formatPct(r.max_drawdown_pct, { decimals: 2 })}
                      </TableCell>
                      <TableCell className="font-mono-num text-right text-[#f59e0b]">
                        {r.risk_rejection_count ?? 0}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </Card>
          )}
        </TabsContent>

        {/* WALK-FORWARD */}
        <TabsContent value="walk-forward" className="space-y-4">
          <Card>
            <CardHeader className="py-3">
              <CardTitle>Rolling Walk-Forward Validation</CardTitle>
              <CardDescription>
                POST /api/v1/optimization/walk-forward · Non-overlapping out-of-sample (OOS) windows
              </CardDescription>
            </CardHeader>
            <CardContent className="grid gap-4 p-4 lg:grid-cols-3">
              <div className="lg:col-span-2">
                <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                  Per-Fold Parameter Grid (JSON)
                </label>
                <textarea
                  value={wfGridJson}
                  onChange={(e) => setWfGridJson(e.target.value)}
                  rows={4}
                  className="font-mono-num w-full rounded-md border border-[#25334a] bg-[#0b111c] p-3 text-xs text-[#e5edf8] focus:border-[#14b8a6] focus:outline-none"
                />
              </div>
              <div className="space-y-3">
                <div className="grid grid-cols-2 gap-2">
                  <div>
                    <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                      Folds
                    </label>
                    <Input
                      type="number"
                      min="2"
                      max="10"
                      value={wfFolds}
                      onChange={(e) => setWfFolds(e.target.value)}
                      className="font-mono-num"
                    />
                  </div>
                  <div>
                    <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                      Train Ratio
                    </label>
                    <Input
                      type="number"
                      min="0.3"
                      max="0.9"
                      step="0.05"
                      value={wfTrainRatio}
                      onChange={(e) => setWfTrainRatio(e.target.value)}
                      className="font-mono-num"
                    />
                  </div>
                </div>
                <Button
                  className="w-full"
                  disabled={wfMutation.isPending || !strategyId}
                  onClick={() => wfMutation.mutate()}
                >
                  <Play className="h-3.5 w-3.5" />
                  {wfMutation.isPending
                    ? "Validating..."
                    : "Run Walk-Forward"}
                </Button>
              </div>
            </CardContent>
          </Card>

          {wfResult && (
            <div className="space-y-4">
              <div className="grid gap-3 sm:grid-cols-4">
                <Card>
                  <CardContent className="p-3.5">
                    <div className="text-[10px] uppercase text-[#8fa1bb]">
                      Robustness Verdict
                    </div>
                    <div className="mt-1.5">
                      <Badge
                        variant={
                          wfResult.passed_robustness ? "emerald" : "crimson"
                        }
                      >
                        {wfResult.passed_robustness ? "PASSED" : "FAILED"}
                      </Badge>
                    </div>
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="p-3.5">
                    <div className="text-[10px] uppercase text-[#8fa1bb]">
                      In-Sample Avg
                    </div>
                    <div className="font-mono-num mt-1 text-xl font-semibold text-[#3b82f6]">
                      {wfResult.in_sample_avg_metric.toFixed(4)}
                    </div>
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="p-3.5">
                    <div className="text-[10px] uppercase text-[#8fa1bb]">
                      Out-of-Sample Avg
                    </div>
                    <div className="font-mono-num mt-1 text-xl font-semibold text-[#14b8a6]">
                      {wfResult.out_of_sample_avg_metric.toFixed(4)}
                    </div>
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="p-3.5">
                    <div className="text-[10px] uppercase text-[#8fa1bb]">
                      Degradation Ratio (OOS/IS)
                    </div>
                    <div className="font-mono-num mt-1 text-xl font-semibold text-[#e5edf8]">
                      {wfResult.degradation_ratio != null
                        ? wfResult.degradation_ratio.toFixed(3)
                        : "—"}
                    </div>
                  </CardContent>
                </Card>
              </div>

              <Card className="overflow-hidden">
                <CardHeader className="py-3">
                  <CardTitle>In-Sample vs Out-of-Sample by Fold</CardTitle>
                </CardHeader>
                <CardContent className="h-60 p-3">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart
                      data={wfResult.windows.map((w) => ({
                        fold: `Fold ${w.fold}`,
                        inSample: w.in_sample_metric,
                        outOfSample: w.out_of_sample_metric,
                      }))}
                    >
                      <CartesianGrid
                        stroke="#25334a"
                        strokeDasharray="3 3"
                        vertical={false}
                      />
                      <XAxis
                        dataKey="fold"
                        tick={{ fill: "#8fa1bb", fontSize: 10 }}
                        axisLine={{ stroke: "#25334a" }}
                      />
                      <YAxis
                        tick={{ fill: "#8fa1bb", fontSize: 10 }}
                        axisLine={false}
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
                      <Legend wrapperStyle={{ fontSize: 11 }} />
                      <Bar dataKey="inSample" name="In-Sample" fill="#3b82f6" radius={[3, 3, 0, 0]} />
                      <Bar dataKey="outOfSample" name="Out-of-Sample" fill="#14b8a6" radius={[3, 3, 0, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </CardContent>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Fold</TableHead>
                      <TableHead>Selected Params</TableHead>
                      <TableHead className="text-right">IS Metric</TableHead>
                      <TableHead className="text-right">OOS Metric</TableHead>
                      <TableHead className="text-right">OOS Trades</TableHead>
                      <TableHead className="text-right">OOS Net PnL</TableHead>
                      <TableHead className="text-right">OOS DD</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {wfResult.windows.map((w) => (
                      <TableRow key={w.fold}>
                        <TableCell className="font-mono-num">
                          #{w.fold}
                          <div className="text-[10px] text-[#8fa1bb]">
                            {w.train_bars}tr / {w.test_bars}te bars
                          </div>
                        </TableCell>
                        <TableCell className="font-mono-num text-[11px]">
                          {JSON.stringify(w.best_params)}
                        </TableCell>
                        <TableCell className="font-mono-num text-right text-[#93c5fd]">
                          {w.in_sample_metric.toFixed(4)}
                        </TableCell>
                        <TableCell className="font-mono-num text-right text-[#5eead4]">
                          {w.out_of_sample_metric.toFixed(4)}
                        </TableCell>
                        <TableCell className="font-mono-num text-right">
                          {w.out_of_sample_trades}
                        </TableCell>
                        <TableCell
                          className={cn(
                            "font-mono-num text-right",
                            w.out_of_sample_net_profit_usd >= 0
                              ? "text-[#10b981]"
                              : "text-[#ef4444]"
                          )}
                        >
                          {formatUSD(w.out_of_sample_net_profit_usd, {
                            signed: true,
                          })}
                        </TableCell>
                        <TableCell className="font-mono-num text-right text-[#ef4444]">
                          {formatPct(w.out_of_sample_drawdown_pct, {
                            decimals: 2,
                          })}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </Card>
            </div>
          )}
        </TabsContent>

        {/* MONTE CARLO */}
        <TabsContent value="monte-carlo" className="space-y-4">
          <Card>
            <CardHeader className="py-3">
              <CardTitle>Monte Carlo Stress Testing</CardTitle>
              <CardDescription>
                POST /api/v1/optimization/monte-carlo · Bootstrap resampling or trade-order reshuffling
              </CardDescription>
            </CardHeader>
            <CardContent className="grid gap-3 p-4 lg:grid-cols-4">
              <div className="lg:col-span-2">
                <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                  Source Backtest Run ID
                </label>
                <Select
                  value={mcRunId}
                  onChange={(e) => setMcRunId(e.target.value)}
                >
                  <option value="">Use custom PnL list below</option>
                  {btRuns.map((r) => (
                    <option key={r.run_id} value={r.run_id}>
                      {r.run_id} ({r.strategy_id} · {r.symbol} ·{" "}
                      {r.metrics?.total_trades ?? 0} trades)
                    </option>
                  ))}
                </Select>
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                  Method
                </label>
                <Select
                  value={mcMethod}
                  onChange={(e) =>
                    setMcMethod(e.target.value as "bootstrap" | "reshuffle")
                  }
                >
                  <option value="bootstrap">bootstrap (with replacement)</option>
                  <option value="reshuffle">reshuffle (permutation)</option>
                </Select>
              </div>
              <div className="grid grid-cols-2 gap-2">
                <div>
                  <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                    Iterations
                  </label>
                  <Input
                    type="number"
                    min="50"
                    max="10000"
                    value={mcIterations}
                    onChange={(e) => setMcIterations(e.target.value)}
                    className="font-mono-num"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                    Ruin %
                  </label>
                  <Input
                    type="number"
                    min="1"
                    max="100"
                    value={mcRuinPct}
                    onChange={(e) => setMcRuinPct(e.target.value)}
                    className="font-mono-num"
                  />
                </div>
              </div>
              <div className="lg:col-span-3">
                <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                  Optional Custom Trade PnL USD (comma-separated, overrides Run ID)
                </label>
                <Input
                  value={mcCustomPnl}
                  onChange={(e) => setMcCustomPnl(e.target.value)}
                  placeholder="e.g. 12.5, -5.0, 18.2, -4.8, 9.4, -5.1"
                  className="font-mono-num text-xs"
                />
              </div>
              <div className="flex items-end">
                <Button
                  className="w-full"
                  disabled={mcMutation.isPending}
                  onClick={() => mcMutation.mutate()}
                >
                  <Play className="h-3.5 w-3.5" />
                  {mcMutation.isPending ? "Simulating..." : "Run Monte Carlo"}
                </Button>
              </div>
            </CardContent>
          </Card>

          {mcResult && (
            <div className="space-y-4">
              <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
                <Card>
                  <CardContent className="p-3.5">
                    <div className="text-[10px] uppercase text-[#8fa1bb]">
                      P05 Ending Balance
                    </div>
                    <div className="font-mono-num mt-1 text-lg font-semibold text-[#ef4444]">
                      {formatUSD(mcResult.p05_ending_balance)}
                    </div>
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="p-3.5">
                    <div className="text-[10px] uppercase text-[#8fa1bb]">
                      P50 Median Balance
                    </div>
                    <div className="font-mono-num mt-1 text-lg font-semibold text-[#14b8a6]">
                      {formatUSD(mcResult.median_ending_balance)}
                    </div>
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="p-3.5">
                    <div className="text-[10px] uppercase text-[#8fa1bb]">
                      P95 Ending Balance
                    </div>
                    <div className="font-mono-num mt-1 text-lg font-semibold text-[#10b981]">
                      {formatUSD(mcResult.p95_ending_balance)}
                    </div>
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="p-3.5">
                    <div className="text-[10px] uppercase text-[#8fa1bb]">
                      Prob. of Loss
                    </div>
                    <div className="font-mono-num mt-1 text-lg font-semibold text-[#f59e0b]">
                      {formatPct(mcResult.probability_of_loss_pct)}
                    </div>
                    <div className="font-mono-num text-[10px] text-[#8fa1bb]">
                      Med DD: {formatPct(mcResult.median_max_drawdown_pct)}
                    </div>
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="p-3.5">
                    <div className="text-[10px] uppercase text-[#8fa1bb]">
                      Prob. of Ruin
                    </div>
                    <div className="font-mono-num mt-1 text-lg font-semibold text-[#ef4444]">
                      {formatPct(mcResult.probability_of_ruin_pct)}
                    </div>
                    <div className="font-mono-num text-[10px] text-[#8fa1bb]">
                      P95 DD: {formatPct(mcResult.p95_max_drawdown_pct)}
                    </div>
                  </CardContent>
                </Card>
              </div>

              <div className="grid gap-4 lg:grid-cols-2">
                <Card>
                  <CardHeader className="py-3">
                    <CardTitle>P05 / P50 / P95 Outcome Summary</CardTitle>
                    <CardDescription>
                      {mcResult.simulations} iterations ({mcResult.method ?? mcMethod}) vs initial balance
                    </CardDescription>
                  </CardHeader>
                  <CardContent className="h-64 p-3">
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={mcFanData}>
                        <CartesianGrid
                          stroke="#25334a"
                          strokeDasharray="3 3"
                          vertical={false}
                        />
                        <XAxis
                          dataKey="label"
                          tick={{ fill: "#8fa1bb", fontSize: 10 }}
                          axisLine={{ stroke: "#25334a" }}
                        />
                        <YAxis
                          tick={{ fill: "#8fa1bb", fontSize: 10 }}
                          axisLine={false}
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
                        <Bar dataKey="balance" name="Ending Balance ($)" radius={[3, 3, 0, 0]}>
                          {mcFanData.map((d) => (
                            <Cell key={d.label} fill={d.fill} />
                          ))}
                        </Bar>
                      </BarChart>
                    </ResponsiveContainer>
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader className="py-3">
                    <CardTitle>Ending Balance Distribution</CardTitle>
                    <CardDescription>
                      Histogram across simulated terminal equity buckets
                    </CardDescription>
                  </CardHeader>
                  <CardContent className="h-64 p-3">
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={mcDistData}>
                        <CartesianGrid
                          stroke="#25334a"
                          strokeDasharray="3 3"
                          vertical={false}
                        />
                        <XAxis
                          dataKey="bucket"
                          tick={{ fill: "#8fa1bb", fontSize: 9 }}
                          axisLine={{ stroke: "#25334a" }}
                          minTickGap={16}
                        />
                        <YAxis
                          tick={{ fill: "#8fa1bb", fontSize: 10 }}
                          axisLine={false}
                          tickFormatter={(v) => `${v}%`}
                        />
                        <Tooltip
                          contentStyle={{
                            backgroundColor: "#111827",
                            border: "1px solid #25334a",
                            fontSize: 12,
                            color: "#e5edf8",
                          }}
                        />
                        <Bar dataKey="pct" name="Share (%)" fill="#3b82f6" radius={[2, 2, 0, 0]} />
                      </BarChart>
                    </ResponsiveContainer>
                  </CardContent>
                </Card>
              </div>
            </div>
          )}
        </TabsContent>

        {/* COST SENSITIVITY */}
        <TabsContent value="cost-sensitivity" className="space-y-4">
          <Card>
            <CardHeader className="py-3">
              <CardTitle>Spread & Slippage Stress Matrix</CardTitle>
              <CardDescription>
                POST /api/v1/optimization/cost-sensitivity · Tests survivability at elevated friction
              </CardDescription>
            </CardHeader>
            <CardContent className="grid gap-3 p-4 sm:grid-cols-3">
              <div>
                <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                  Spread Multipliers (comma-sep)
                </label>
                <Input
                  value={spreadMultsStr}
                  onChange={(e) => setSpreadMultsStr(e.target.value)}
                  className="font-mono-num"
                />
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                  Slippage Points (comma-sep)
                </label>
                <Input
                  value={slippagesStr}
                  onChange={(e) => setSlippagesStr(e.target.value)}
                  className="font-mono-num"
                />
              </div>
              <div className="flex items-end">
                <Button
                  className="w-full"
                  disabled={costMutation.isPending || !strategyId}
                  onClick={() => costMutation.mutate()}
                >
                  <Play className="h-3.5 w-3.5" />
                  {costMutation.isPending
                    ? "Running Matrix..."
                    : "Run Cost Sensitivity"}
                </Button>
              </div>
            </CardContent>
          </Card>

          {costResult && (
            <Card className="overflow-hidden">
              <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2 py-3">
                <div>
                  <CardTitle>
                    Baseline Net PnL:{" "}
                    <span className="font-mono-num text-[#5eead4]">
                      {formatUSD(costResult.baseline_net_profit_usd, {
                        signed: true,
                      })}
                    </span>
                  </CardTitle>
                  {costResult.data_warning && (
                    <CardDescription className="text-[#fcd34d]">
                      {costResult.data_warning}
                    </CardDescription>
                  )}
                </div>
                <Badge
                  variant={
                    costResult.remains_profitable_at_2x_spread
                      ? "emerald"
                      : "crimson"
                  }
                >
                  2× Spread:{" "}
                  {costResult.remains_profitable_at_2x_spread
                    ? "PROFITABLE"
                    : "UNPROFITABLE"}
                </Badge>
              </CardHeader>
              <CardContent className="h-56 p-3">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart
                    data={costResult.scenarios.map((sc) => ({
                      label: `${sc.spread_multiplier}× / ${sc.slippage_points}pt`,
                      netPnl: sc.net_profit_usd,
                    }))}
                  >
                    <CartesianGrid
                      stroke="#25334a"
                      strokeDasharray="3 3"
                      vertical={false}
                    />
                    <XAxis
                      dataKey="label"
                      tick={{ fill: "#8fa1bb", fontSize: 10 }}
                      axisLine={{ stroke: "#25334a" }}
                    />
                    <YAxis
                      tick={{ fill: "#8fa1bb", fontSize: 10 }}
                      axisLine={false}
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
                    <Bar dataKey="netPnl" name="Net PnL ($)" radius={[3, 3, 0, 0]}>
                      {costResult.scenarios.map((sc, i) => (
                        <Cell
                          key={i}
                          fill={sc.net_profit_usd >= 0 ? "#10b981" : "#ef4444"}
                        />
                      ))}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              </CardContent>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Spread Mult</TableHead>
                    <TableHead>Slippage (pts)</TableHead>
                    <TableHead className="text-right">Trades</TableHead>
                    <TableHead className="text-right">Win %</TableHead>
                    <TableHead className="text-right">Net PnL</TableHead>
                    <TableHead className="text-right">Delta vs Base</TableHead>
                    <TableHead className="text-right">Max DD</TableHead>
                    <TableHead className="text-right">Costs</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {costResult.scenarios.map((sc, i) => (
                    <TableRow key={i}>
                      <TableCell className="font-mono-num">
                        {sc.spread_multiplier}×
                      </TableCell>
                      <TableCell className="font-mono-num">
                        {sc.slippage_points} pts
                      </TableCell>
                      <TableCell className="font-mono-num text-right">
                        {sc.total_trades}
                      </TableCell>
                      <TableCell className="font-mono-num text-right">
                        {formatPct(sc.win_rate_pct, { decimals: 1 })}
                      </TableCell>
                      <TableCell
                        className={cn(
                          "font-mono-num text-right font-medium",
                          sc.net_profit_usd >= 0
                            ? "text-[#10b981]"
                            : "text-[#ef4444]"
                        )}
                      >
                        {formatUSD(sc.net_profit_usd, { signed: true })}
                      </TableCell>
                      <TableCell
                        className={cn(
                          "font-mono-num text-right",
                          sc.net_profit_delta_usd >= 0
                            ? "text-[#10b981]"
                            : "text-[#ef4444]"
                        )}
                      >
                        {formatUSD(sc.net_profit_delta_usd, { signed: true })}
                      </TableCell>
                      <TableCell className="font-mono-num text-right text-[#ef4444]">
                        {formatPct(sc.max_drawdown_pct, { decimals: 2 })}
                      </TableCell>
                      <TableCell className="font-mono-num text-right text-[#f59e0b]">
                        {formatUSD(sc.total_costs_usd)}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </Card>
          )}
        </TabsContent>

        {/* RECENT RUNS */}
        <TabsContent value="runs" className="space-y-4">
          <Card className="overflow-hidden">
            <CardHeader className="py-3">
              <CardTitle>Recent Optimization Runs</CardTitle>
              <CardDescription>
                GET /api/v1/optimization/runs · Runtime ring buffer (up to 100 runs)
              </CardDescription>
            </CardHeader>
            {optRuns.length === 0 ? (
              <CardContent className="p-5">
                <EmptyState
                  title="No optimization runs yet"
                  description="Execute a Grid Search, Strategy Compare, Walk-Forward, Monte Carlo, or Cost Sensitivity run to record history here."
                />
              </CardContent>
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Run ID</TableHead>
                    <TableHead>Kind</TableHead>
                    <TableHead>Created (UTC)</TableHead>
                    <TableHead className="text-right">Action</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {optRuns.map((run) => (
                    <TableRow key={run.run_id}>
                      <TableCell className="font-mono text-[#e5edf8]">
                        {run.run_id}
                      </TableCell>
                      <TableCell>
                        <Badge variant="teal">{run.kind}</Badge>
                      </TableCell>
                      <TableCell className="font-mono-num text-[#8fa1bb]">
                        {formatUTC(run.created_at)}
                      </TableCell>
                      <TableCell className="text-right">
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => setSelectedLogRun(run)}
                        >
                          Inspect JSON
                        </Button>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </Card>

          {selectedLogRun && (
            <Card>
              <CardHeader className="flex flex-row items-center justify-between py-3">
                <CardTitle className="font-mono text-sm">
                  {selectedLogRun.run_id} ({selectedLogRun.kind})
                </CardTitle>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => setSelectedLogRun(null)}
                >
                  Close
                </Button>
              </CardHeader>
              <CardContent className="p-4">
                <pre className="font-mono-num max-h-96 overflow-auto rounded-md border border-[#25334a] bg-[#0b111c] p-3 text-[11px] text-[#e5edf8]">
                  {JSON.stringify(selectedLogRun, null, 2)}
                </pre>
              </CardContent>
            </Card>
          )}
        </TabsContent>
      </Tabs>
    </div>
  );
}

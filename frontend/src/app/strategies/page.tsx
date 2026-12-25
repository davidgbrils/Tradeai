"use client";

import * as React from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CheckCircle2,
  FlaskConical,
  KeyRound,
  Layers,
  Lock,
  RefreshCw,
  Search,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
  TriangleAlert,
} from "lucide-react";
import { ApiError, apiRequest } from "@/lib/api";
import type { StrategyStatus, Timeframe } from "@/lib/types";
import { cn, formatPct, formatUTC } from "@/lib/utils";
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
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

interface StrategyListItem {
  strategy_id: string;
  name: string;
  version: string;
  status: StrategyStatus;
  description: string;
  symbols: string[];
  timeframes: Timeframe[];
  parameters: Record<string, unknown>;
  win_rate_pct?: number | null;
  profit_factor?: number | null;
  sharpe_ratio?: number | null;
  max_drawdown_pct?: number | null;
  total_trades: number;
  updated_at?: string;
}

interface StrategyDetail extends StrategyListItem {
  entry_rules?: string[];
  exit_rules?: string[];
  invalidation_rules?: string[];
  regime_requirements?: string[];
  session_requirements?: string[];
  cost_rules?: string[];
  mtf_preset?: string | { name?: string; context?: string; structure?: string; setup?: string; entry?: string };
  category?: string;
}

type StatusFilter = "ALL" | StrategyStatus;

function statusBadgeVariant(status: StrategyStatus): BadgeVariant {
  switch (status) {
    case "BASELINE_VALIDATED":
      return "emerald";
    case "EXPERIMENTAL":
      return "amber";
    case "DISABLED":
      return "outline";
  }
}

function formatParamValue(val: unknown): string {
  if (val === null || val === undefined) return "—";
  if (typeof val === "boolean") return val ? "true" : "false";
  if (typeof val === "number") return Number.isFinite(val) ? String(val) : "—";
  if (typeof val === "string") return val;
  try {
    return JSON.stringify(val);
  } catch {
    return String(val);
  }
}

function deriveCostConstraintEntries(params: Record<string, unknown>): Array<[string, string]> {
  const keys = [
    "min_rr",
    "target_rr",
    "max_spread_points",
    "max_spread_pips",
    "commission_per_lot",
    "slippage_points",
    "max_cost_to_target_ratio",
    "atr_sl_mult",
    "sl_atr_mult",
    "tp_atr_mult",
  ];
  return keys
    .filter((k) => k in params)
    .map((k) => [k, formatParamValue(params[k])]);
}

function inferMtfPreset(detail: StrategyDetail): string | null {
  if (typeof detail.mtf_preset === "string" && detail.mtf_preset.trim()) {
    return detail.mtf_preset;
  }
  if (detail.mtf_preset && typeof detail.mtf_preset === "object") {
    const p = detail.mtf_preset;
    const parts = [p.context, p.structure, p.setup, p.entry].filter(Boolean);
    return p.name
      ? parts.length > 0
        ? `${p.name} (${parts.join(" → ")})`
        : p.name
      : parts.join(" → ") || null;
  }
  if (typeof detail.category === "string" && detail.category.trim()) {
    return detail.category;
  }
  const paramPreset = detail.parameters["mtf_preset"];
  if (typeof paramPreset === "string" && paramPreset.trim()) {
    return paramPreset;
  }
  return null;
}

export default function StrategiesPage() {
  const queryClient = useQueryClient();
  const [search, setSearch] = React.useState("");
  const [statusFilter, setStatusFilter] = React.useState<StatusFilter>("ALL");
  const [liveEligibleOnly, setLiveEligibleOnly] = React.useState(false);
  const [selectedId, setSelectedId] = React.useState<string | null>(null);
  const [showRawJson, setShowRawJson] = React.useState(false);
  const [authMessage, setAuthMessage] = React.useState<string | null>(null);
  const [actionFeedback, setActionFeedback] = React.useState<{
    tone: "success" | "danger";
    message: string;
  } | null>(null);

  const strategiesQuery = useQuery({
    queryKey: ["strategies"],
    queryFn: () => apiRequest<StrategyListItem[]>("/strategies"),
  });

  const strategies = React.useMemo(
    () => strategiesQuery.data ?? [],
    [strategiesQuery.data]
  );

  React.useEffect(() => {
    if (!selectedId && strategies.length > 0) {
      const first = strategies[0];
      if (first) setSelectedId(first.strategy_id);
    }
  }, [selectedId, strategies]);

  const detailQuery = useQuery({
    queryKey: ["strategies", "detail", selectedId],
    queryFn: () =>
      apiRequest<StrategyDetail>(
        `/strategies/${encodeURIComponent(selectedId ?? "")}`
      ),
    enabled: Boolean(selectedId),
  });

  const toggleMutation = useMutation({
    mutationFn: async (vars: { strategyId: string; enabled: boolean }) =>
      apiRequest<StrategyListItem>(
        `/strategies/${encodeURIComponent(vars.strategyId)}/toggle`,
        {
          method: "POST",
          body: { enabled: vars.enabled },
        }
      ),
    onSuccess: (updated) => {
      setAuthMessage(null);
      setActionFeedback({
        tone: "success",
        message: `${updated.strategy_id} updated to ${updated.status}.`,
      });
      void queryClient.invalidateQueries({ queryKey: ["strategies"] });
      if (selectedId === updated.strategy_id) {
        void queryClient.invalidateQueries({
          queryKey: ["strategies", "detail", updated.strategy_id],
        });
      }
    },
    onError: (err) => {
      if (err instanceof ApiError && (err.status === 401 || err.status === 403)) {
        setAuthMessage(
          `Authentication required (HTTP ${err.status}): Save your NEXUS Bearer API token in Settings (localStorage key "nexus_api_token") to toggle strategies.`
        );
        setActionFeedback(null);
      } else {
        setActionFeedback({
          tone: "danger",
          message:
            err instanceof Error ? err.message : "Failed to toggle strategy.",
        });
      }
    },
  });

  const counts = React.useMemo(() => {
    let baseline = 0;
    let experimental = 0;
    let disabled = 0;
    for (const s of strategies) {
      if (s.status === "BASELINE_VALIDATED") baseline += 1;
      else if (s.status === "EXPERIMENTAL") experimental += 1;
      else if (s.status === "DISABLED") disabled += 1;
    }
    return {
      total: strategies.length,
      baseline,
      experimental,
      disabled,
    };
  }, [strategies]);

  const filtered = React.useMemo(() => {
    const q = search.trim().toLowerCase();
    return strategies.filter((s) => {
      if (liveEligibleOnly && s.status !== "BASELINE_VALIDATED") return false;
      if (statusFilter !== "ALL" && s.status !== statusFilter) return false;
      if (!q) return true;
      return (
        s.strategy_id.toLowerCase().includes(q) ||
        s.name.toLowerCase().includes(q) ||
        s.description.toLowerCase().includes(q) ||
        s.symbols.some((sym) => sym.toLowerCase().includes(q)) ||
        s.timeframes.some((tf) => tf.toLowerCase().includes(q))
      );
    });
  }, [strategies, search, statusFilter, liveEligibleOnly]);

  const selectedDetail = detailQuery.data ?? null;
  const costConstraints = React.useMemo(
    () =>
      selectedDetail
        ? deriveCostConstraintEntries(selectedDetail.parameters ?? {})
        : [],
    [selectedDetail]
  );

  return (
    <div className="space-y-5 p-4 sm:p-6">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <FlaskConical className="h-5 w-5 text-[#14b8a6]" />
            <h1 className="text-xl font-semibold tracking-tight text-[#e5edf8]">
              Strategy Lab
            </h1>
            <Badge variant="teal" className="font-mono-num">
              {counts.total} / 15 CATALOG
            </Badge>
          </div>
          <p className="mt-1 text-xs text-[#8fa1bb]">
            Inspect deterministic strategy rules, MTF hierarchy, parameter defaults, and live-eligibility gating.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <Link href="/backtesting">
            <Button variant="secondary" size="sm">
              Run Backtest
            </Button>
          </Link>
          <Button
            variant="outline"
            size="sm"
            onClick={() => void strategiesQuery.refetch()}
            disabled={strategiesQuery.isFetching}
          >
            <RefreshCw
              className={cn("h-3.5 w-3.5", strategiesQuery.isFetching && "animate-spin")}
            />
            Refresh
          </Button>
        </div>
      </div>

      {/* Governance banner */}
      <Alert variant="warning" title="Live-Execution Gating & Validation Honesty">
        Only strategies explicitly marked{" "}
        <span className="font-mono font-semibold text-[#6ee7b7]">
          BASELINE_VALIDATED
        </span>{" "}
        are eligible for live execution checks.{" "}
        <span className="font-mono font-semibold text-[#fcd34d]">
          EXPERIMENTAL
        </span>{" "}
        strategies remain strictly blocked from live execution regardless of toggle state, and seeded metrics reflect{" "}
        <span className="font-mono font-semibold">SYNTHETIC_SEED_DATA</span>{" "}
        unless broker history is imported.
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

      {actionFeedback && (
        <Alert
          variant={actionFeedback.tone === "success" ? "success" : "danger"}
        >
          <div className="flex items-center justify-between gap-2">
            <span>{actionFeedback.message}</span>
            <button
              type="button"
              onClick={() => setActionFeedback(null)}
              className="text-[11px] underline opacity-80 hover:opacity-100"
            >
              Dismiss
            </button>
          </div>
        </Alert>
      )}

      {/* KPI Strip */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Card>
          <CardContent className="p-4">
            <div className="flex items-center justify-between text-[11px] uppercase tracking-wider text-[#8fa1bb]">
              <span>Registered Strategies</span>
              <Layers className="h-3.5 w-3.5 text-[#3b82f6]" />
            </div>
            <div className="font-mono-num mt-1.5 text-2xl font-semibold text-[#e5edf8]">
              {strategiesQuery.isLoading ? "—" : counts.total}
            </div>
            <p className="mt-0.5 text-[11px] text-[#8fa1bb]">
              Loaded live from /api/v1/strategies
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="p-4">
            <div className="flex items-center justify-between text-[11px] uppercase tracking-wider text-[#8fa1bb]">
              <span>Baseline Validated</span>
              <ShieldCheck className="h-3.5 w-3.5 text-[#10b981]" />
            </div>
            <div className="font-mono-num mt-1.5 text-2xl font-semibold text-[#10b981]">
              {strategiesQuery.isLoading ? "—" : counts.baseline}
            </div>
            <p className="mt-0.5 text-[11px] text-[#8fa1bb]">
              Live-eligible (subject to ModeGuard & AEGIS)
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="p-4">
            <div className="flex items-center justify-between text-[11px] uppercase tracking-wider text-[#8fa1bb]">
              <span>Experimental</span>
              <Lock className="h-3.5 w-3.5 text-[#f59e0b]" />
            </div>
            <div className="font-mono-num mt-1.5 text-2xl font-semibold text-[#f59e0b]">
              {strategiesQuery.isLoading ? "—" : counts.experimental}
            </div>
            <p className="mt-0.5 text-[11px] text-[#8fa1bb]">
              Blocked from live execution
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="p-4">
            <div className="flex items-center justify-between text-[11px] uppercase tracking-wider text-[#8fa1bb]">
              <span>Disabled</span>
              <ShieldAlert className="h-3.5 w-3.5 text-[#8fa1bb]" />
            </div>
            <div className="font-mono-num mt-1.5 text-2xl font-semibold text-[#e5edf8]">
              {strategiesQuery.isLoading ? "—" : counts.disabled}
            </div>
            <p className="mt-0.5 text-[11px] text-[#8fa1bb]">
              Paused by operator toggle
            </p>
          </CardContent>
        </Card>
      </div>

      {/* Filters */}
      <Card>
        <CardContent className="flex flex-wrap items-center justify-between gap-3 p-3.5">
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative w-64 max-w-full">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[#8fa1bb]" />
              <Input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search ID, name, symbol, TF..."
                className="h-8 pl-8 text-xs"
              />
            </div>

            <div className="flex flex-wrap items-center gap-1 rounded-md border border-[#25334a] bg-[#0e1522] p-0.5">
              {(
                [
                  "ALL",
                  "BASELINE_VALIDATED",
                  "EXPERIMENTAL",
                  "DISABLED",
                ] as StatusFilter[]
              ).map((st) => (
                <button
                  key={st}
                  type="button"
                  onClick={() => setStatusFilter(st)}
                  className={cn(
                    "rounded px-2.5 py-1 text-[11px] font-medium transition-colors",
                    statusFilter === st
                      ? "bg-[#172133] text-[#e5edf8] border border-[#25334a]"
                      : "text-[#8fa1bb] hover:text-[#e5edf8] border border-transparent"
                  )}
                >
                  {st === "ALL"
                    ? "All"
                    : st === "BASELINE_VALIDATED"
                      ? "Baseline"
                      : st === "EXPERIMENTAL"
                        ? "Experimental"
                        : "Disabled"}
                </button>
              ))}
            </div>
          </div>

          <label className="flex cursor-pointer items-center gap-2.5 text-xs text-[#e5edf8]">
            <Switch
              checked={liveEligibleOnly}
              onCheckedChange={setLiveEligibleOnly}
              aria-label="Show live-eligible strategies only"
            />
            <span>Live-Eligible Only</span>
          </label>
        </CardContent>
      </Card>

      {/* Main content */}
      {strategiesQuery.isLoading ? (
        <div className="grid gap-4 xl:grid-cols-12">
          <Card className="xl:col-span-7">
            <CardContent className="space-y-3 p-5">
              {Array.from({ length: 8 }).map((_, i) => (
                <Skeleton key={i} className="h-10 w-full" />
              ))}
            </CardContent>
          </Card>
          <Card className="xl:col-span-5">
            <CardContent className="space-y-3 p-5">
              <Skeleton className="h-6 w-2/3" />
              <Skeleton className="h-24 w-full" />
              <Skeleton className="h-40 w-full" />
            </CardContent>
          </Card>
        </div>
      ) : strategiesQuery.isError ? (
        <Alert variant="danger" title="Failed to Load Strategies Catalog">
          {strategiesQuery.error instanceof Error
            ? strategiesQuery.error.message
            : "Backend API is unreachable. Ensure the FastAPI server is running."}
        </Alert>
      ) : strategies.length === 0 ? (
        <EmptyState
          title="No strategies returned by backend"
          description="The backend returned an empty strategy registry. Confirm database seeding completed on FastAPI startup."
          action={
            <Button
              variant="secondary"
              size="sm"
              onClick={() => void strategiesQuery.refetch()}
            >
              Retry Fetch
            </Button>
          }
        />
      ) : (
        <div className="grid items-start gap-4 xl:grid-cols-12">
          {/* Table */}
          <Card className="xl:col-span-7 overflow-hidden">
            <CardHeader className="flex flex-row items-center justify-between py-3">
              <div>
                <CardTitle>Strategy Catalog</CardTitle>
                <CardDescription>
                  Showing {filtered.length} of {strategies.length} registered strategies
                </CardDescription>
              </div>
              <Badge variant="outline" className="font-mono-num">
                NO AUTO-PROMOTION
              </Badge>
            </CardHeader>
            {filtered.length === 0 ? (
              <CardContent>
                <EmptyState
                  title="No matching strategies"
                  description="Adjust your search query or status filters."
                />
              </CardContent>
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Strategy</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead>Markets / TFs</TableHead>
                    <TableHead className="text-right">Win / PF</TableHead>
                    <TableHead className="text-right">Enabled</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {filtered.map((s) => {
                    const isSelected = selectedId === s.strategy_id;
                    const isEnabled = s.status !== "DISABLED";
                    const isToggling =
                      toggleMutation.isPending &&
                      toggleMutation.variables?.strategyId === s.strategy_id;
                    return (
                      <TableRow
                        key={s.strategy_id}
                        data-state={isSelected ? "selected" : undefined}
                        onClick={() => setSelectedId(s.strategy_id)}
                        className={cn(
                          "cursor-pointer",
                          isSelected && "bg-[#172133]"
                        )}
                      >
                        <TableCell>
                          <div className="flex flex-col">
                            <span className="font-medium text-[#e5edf8]">
                              {s.name}
                            </span>
                            <span className="font-mono-num text-[11px] text-[#8fa1bb]">
                              {s.strategy_id} · v{s.version}
                            </span>
                          </div>
                        </TableCell>
                        <TableCell>
                          <div className="flex flex-col items-start gap-1">
                            <Badge variant={statusBadgeVariant(s.status)}>
                              {s.status === "BASELINE_VALIDATED" && (
                                <CheckCircle2 className="h-3 w-3" />
                              )}
                              {s.status === "EXPERIMENTAL" && (
                                <TriangleAlert className="h-3 w-3" />
                              )}
                              {s.status}
                            </Badge>
                            {s.status === "EXPERIMENTAL" && (
                              <span className="text-[10px] text-[#f59e0b]">
                                Blocked from live
                              </span>
                            )}
                          </div>
                        </TableCell>
                        <TableCell>
                          <div className="flex flex-col gap-1">
                            <div className="flex flex-wrap gap-1">
                              {s.symbols.slice(0, 4).map((sym) => (
                                <span
                                  key={sym}
                                  className="font-mono-num rounded bg-[#0e1522] px-1.5 py-0.5 text-[10px] text-[#e5edf8] border border-[#25334a]"
                                >
                                  {sym}
                                </span>
                              ))}
                              {s.symbols.length > 4 && (
                                <span className="text-[10px] text-[#8fa1bb]">
                                  +{s.symbols.length - 4}
                                </span>
                              )}
                            </div>
                            <span className="font-mono-num text-[10px] text-[#8fa1bb]">
                              {s.timeframes.join(", ") || "—"}
                            </span>
                          </div>
                        </TableCell>
                        <TableCell className="text-right font-mono-num">
                          <div className="text-[#e5edf8]">
                            {s.win_rate_pct != null
                              ? formatPct(s.win_rate_pct, { decimals: 1 })
                              : "—"}
                          </div>
                          <div className="text-[11px] text-[#8fa1bb]">
                            PF:{" "}
                            {s.profit_factor != null
                              ? s.profit_factor.toFixed(2)
                              : "—"}
                          </div>
                        </TableCell>
                        <TableCell
                          className="text-right"
                          onClick={(e) => e.stopPropagation()}
                        >
                          <div className="inline-flex justify-end">
                            <Switch
                              checked={isEnabled}
                              disabled={isToggling}
                              aria-label={`Toggle ${s.strategy_id}`}
                              onCheckedChange={(checked) =>
                                toggleMutation.mutate({
                                  strategyId: s.strategy_id,
                                  enabled: checked,
                                })
                              }
                            />
                          </div>
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            )}
          </Card>

          {/* Inspector */}
          <Card className="xl:col-span-5 xl:sticky xl:top-4">
            {!selectedId ? (
              <CardContent className="p-6">
                <EmptyState
                  title="Select a strategy"
                  description="Click any row in the catalog to inspect entry, exit, invalidation, regime, session rules, and configurable parameters."
                />
              </CardContent>
            ) : detailQuery.isLoading ? (
              <CardContent className="space-y-3 p-5">
                <Skeleton className="h-6 w-2/3" />
                <Skeleton className="h-16 w-full" />
                <Skeleton className="h-32 w-full" />
              </CardContent>
            ) : detailQuery.isError || !selectedDetail ? (
              <CardContent className="p-5">
                <Alert variant="danger" title="Failed to Load Strategy Detail">
                  {detailQuery.error instanceof Error
                    ? detailQuery.error.message
                    : "Unable to load selected strategy."}
                </Alert>
              </CardContent>
            ) : (
              <>
                <CardHeader className="gap-2">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div>
                      <CardTitle className="text-base">
                        {selectedDetail.name}
                      </CardTitle>
                      <CardDescription className="font-mono-num">
                        {selectedDetail.strategy_id} · v{selectedDetail.version}
                      </CardDescription>
                    </div>
                    <Badge variant={statusBadgeVariant(selectedDetail.status)}>
                      {selectedDetail.status}
                    </Badge>
                  </div>
                  <p className="text-xs leading-relaxed text-[#8fa1bb]">
                    {selectedDetail.description || "No description provided."}
                  </p>
                  {selectedDetail.status === "EXPERIMENTAL" && (
                    <Alert variant="warning" className="py-2">
                      <strong>Blocked from live execution:</strong> Experimental
                      strategies may only run in BACKTEST or DEMO evaluation until
                      validated and promoted.
                    </Alert>
                  )}
                  {selectedDetail.status === "BASELINE_VALIDATED" && (
                    <Alert variant="success" className="py-2">
                      <strong>Live-eligible baseline:</strong> Passes registry
                      status check (still gated by ModeGuard, AEGIS risk engine,
                      and kill switches).
                    </Alert>
                  )}
                </CardHeader>

                <CardContent className="space-y-4">
                  {/* Metadata Grid */}
                  <div className="grid grid-cols-2 gap-2.5 text-xs">
                    <div className="rounded-md border border-[#25334a] bg-[#0e1522] p-2.5">
                      <span className="text-[10px] uppercase tracking-wider text-[#8fa1bb]">
                        MTF Preset
                      </span>
                      <div className="font-mono-num mt-1 font-medium text-[#5eead4]">
                        {inferMtfPreset(selectedDetail) ?? "Configured per strategy"}
                      </div>
                    </div>
                    <div className="rounded-md border border-[#25334a] bg-[#0e1522] p-2.5">
                      <span className="text-[10px] uppercase tracking-wider text-[#8fa1bb]">
                        Updated (UTC)
                      </span>
                      <div className="font-mono-num mt-1 text-[#e5edf8]">
                        {formatUTC(selectedDetail.updated_at, {
                          includeSeconds: false,
                        })}
                      </div>
                    </div>
                    <div className="rounded-md border border-[#25334a] bg-[#0e1522] p-2.5">
                      <span className="text-[10px] uppercase tracking-wider text-[#8fa1bb]">
                        Supported Symbols
                      </span>
                      <div className="font-mono-num mt-1 text-[#e5edf8]">
                        {selectedDetail.symbols.join(", ") || "—"}
                      </div>
                    </div>
                    <div className="rounded-md border border-[#25334a] bg-[#0e1522] p-2.5">
                      <span className="text-[10px] uppercase tracking-wider text-[#8fa1bb]">
                        Supported Timeframes
                      </span>
                      <div className="font-mono-num mt-1 text-[#e5edf8]">
                        {selectedDetail.timeframes.join(", ") || "—"}
                      </div>
                    </div>
                  </div>

                  {/* Validation Stats */}
                  <div className="grid grid-cols-4 gap-2 rounded-md border border-[#25334a] bg-[#0e1522] p-3 text-center">
                    <div>
                      <div className="text-[10px] uppercase text-[#8fa1bb]">
                        Trades
                      </div>
                      <div className="font-mono-num mt-0.5 text-sm font-semibold text-[#e5edf8]">
                        {selectedDetail.total_trades}
                      </div>
                    </div>
                    <div>
                      <div className="text-[10px] uppercase text-[#8fa1bb]">
                        Win Rate
                      </div>
                      <div className="font-mono-num mt-0.5 text-sm font-semibold text-[#e5edf8]">
                        {selectedDetail.win_rate_pct != null
                          ? formatPct(selectedDetail.win_rate_pct, { decimals: 1 })
                          : "—"}
                      </div>
                    </div>
                    <div>
                      <div className="text-[10px] uppercase text-[#8fa1bb]">
                        Sharpe
                      </div>
                      <div className="font-mono-num mt-0.5 text-sm font-semibold text-[#e5edf8]">
                        {selectedDetail.sharpe_ratio != null
                          ? selectedDetail.sharpe_ratio.toFixed(2)
                          : "—"}
                      </div>
                    </div>
                    <div>
                      <div className="text-[10px] uppercase text-[#8fa1bb]">
                        Max DD
                      </div>
                      <div className="font-mono-num mt-0.5 text-sm font-semibold text-[#ef4444]">
                        {selectedDetail.max_drawdown_pct != null
                          ? formatPct(selectedDetail.max_drawdown_pct, {
                              decimals: 1,
                            })
                          : "—"}
                      </div>
                    </div>
                  </div>

                  {/* Rules */}
                  <RuleList
                    title="Entry Rules"
                    items={selectedDetail.entry_rules}
                    dotColor="bg-[#10b981]"
                  />
                  <RuleList
                    title="Exit Rules"
                    items={selectedDetail.exit_rules}
                    dotColor="bg-[#3b82f6]"
                  />
                  <RuleList
                    title="Invalidation Rules"
                    items={selectedDetail.invalidation_rules}
                    dotColor="bg-[#ef4444]"
                  />

                  <div className="grid gap-3 sm:grid-cols-2">
                    <RuleChipBlock
                      title="Regime Requirements"
                      items={selectedDetail.regime_requirements}
                      variant="blue"
                    />
                    <RuleChipBlock
                      title="Session Requirements"
                      items={selectedDetail.session_requirements}
                      variant="teal"
                    />
                  </div>

                  {/* Cost & R:R rules derived from returned cost_rules or parameters */}
                  <div className="space-y-1.5">
                    <h4 className="text-[11px] font-semibold uppercase tracking-wider text-[#8fa1bb]">
                      Cost & Risk-Reward Rules
                    </h4>
                    {selectedDetail.cost_rules && selectedDetail.cost_rules.length > 0 ? (
                      <ul className="space-y-1 text-xs text-[#e5edf8]">
                        {selectedDetail.cost_rules.map((r, idx) => (
                          <li key={idx} className="flex items-start gap-2">
                            <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-[#f59e0b]" />
                            <span>{r}</span>
                          </li>
                        ))}
                      </ul>
                    ) : costConstraints.length > 0 ? (
                      <div className="flex flex-wrap gap-1.5">
                        {costConstraints.map(([k, v]) => (
                          <Badge key={k} variant="outline" className="font-mono-num">
                            {k}: <span className="text-[#e5edf8]">{v}</span>
                          </Badge>
                        ))}
                      </div>
                    ) : (
                      <p className="text-xs text-[#8fa1bb]">
                        No strategy-specific cost overrides; enforced globally by C01_AEGIS (spread, commission, slippage, min Net R:R).
                      </p>
                    )}
                  </div>

                  {/* Parameters */}
                  <div className="space-y-2 border-t border-[#25334a]/80 pt-3">
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-1.5">
                        <SlidersHorizontal className="h-3.5 w-3.5 text-[#14b8a6]" />
                        <h4 className="text-[11px] font-semibold uppercase tracking-wider text-[#8fa1bb]">
                          Configurable Parameters
                        </h4>
                      </div>
                      <button
                        type="button"
                        onClick={() => setShowRawJson((v) => !v)}
                        className="text-[11px] text-[#5eead4] hover:underline"
                      >
                        {showRawJson ? "Table View" : "Raw JSON"}
                      </button>
                    </div>

                    {Object.keys(selectedDetail.parameters ?? {}).length === 0 ? (
                      <p className="text-xs text-[#8fa1bb]">
                        No configurable parameters declared.
                      </p>
                    ) : showRawJson ? (
                      <pre className="font-mono-num max-h-56 overflow-auto rounded-md border border-[#25334a] bg-[#0b111c] p-3 text-[11px] text-[#e5edf8]">
                        {JSON.stringify(selectedDetail.parameters, null, 2)}
                      </pre>
                    ) : (
                      <div className="max-h-56 overflow-auto rounded-md border border-[#25334a] bg-[#0e1522]">
                        <table className="w-full text-xs">
                          <tbody>
                            {Object.entries(selectedDetail.parameters).map(
                              ([k, v]) => (
                                <tr
                                  key={k}
                                  className="border-b border-[#25334a]/60 last:border-0"
                                >
                                  <td className="font-mono px-3 py-1.5 text-[11px] text-[#8fa1bb]">
                                    {k}
                                  </td>
                                  <td className="font-mono-num px-3 py-1.5 text-right text-[11px] font-medium text-[#e5edf8]">
                                    {formatParamValue(v)}
                                  </td>
                                </tr>
                              )
                            )}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </div>
                </CardContent>
              </>
            )}
          </Card>
        </div>
      )}
    </div>
  );
}

function RuleList({
  title,
  items,
  dotColor,
}: {
  title: string;
  items?: string[];
  dotColor: string;
}) {
  return (
    <div className="space-y-1.5">
      <h4 className="text-[11px] font-semibold uppercase tracking-wider text-[#8fa1bb]">
        {title}
      </h4>
      {!items || items.length === 0 ? (
        <p className="text-xs text-[#8fa1bb]">Not declared in metadata.</p>
      ) : (
        <ul className="space-y-1 rounded-md border border-[#25334a] bg-[#0e1522] p-2.5 text-xs leading-relaxed text-[#e5edf8]">
          {items.map((rule, idx) => (
            <li key={idx} className="flex items-start gap-2">
              <span
                className={cn("mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full", dotColor)}
              />
              <span>{rule}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function RuleChipBlock({
  title,
  items,
  variant,
}: {
  title: string;
  items?: string[];
  variant: BadgeVariant;
}) {
  return (
    <div className="space-y-1.5">
      <h4 className="text-[11px] font-semibold uppercase tracking-wider text-[#8fa1bb]">
        {title}
      </h4>
      {!items || items.length === 0 ? (
        <p className="text-xs text-[#8fa1bb]">Any / unspecified</p>
      ) : (
        <div className="flex flex-wrap gap-1.5">
          {items.map((item, idx) => (
            <Badge key={idx} variant={variant}>
              {item}
            </Badge>
          ))}
        </div>
      )}
    </div>
  );
}

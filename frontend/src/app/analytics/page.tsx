"use client";

import * as React from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  BarChart3,
  LineChart as LineChartIcon,
  RefreshCw,
  ShieldAlert,
  TrendingDown,
  TrendingUp,
} from "lucide-react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Line,
  ComposedChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
  ReferenceLine,
} from "recharts";
import { ApiError, apiRequest } from "@/lib/api";
import type { AccountMode, RiskDecision, TradeProposal } from "@/lib/types";
import { cn, formatDuration, formatPct, formatUSD, formatUTC } from "@/lib/utils";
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
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";

interface AnalyticsSummary {
  account_mode: AccountMode;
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
  data_note: string;
}

interface EquityCurvePoint {
  timestamp_utc: string | null;
  balance: number;
  equity: number;
  drawdown_pct: number;
  open_positions: number;
}

interface StrategyAttributionItem {
  strategy_id: string;
  trades: number;
  net_pnl_usd: number;
}

interface DealRecord {
  deal_id: string;
  position_id: string | null;
  account_mode: string;
  symbol: string;
  entry_type: string;
  commission: number;
  swap: number;
  profit: number;
  executed_at: string | null;
}

interface OrderRecord {
  order_id: string;
  account_mode: string;
  slippage_points: number | null;
  status: string;
}

interface JournalBrief {
  account_mode: string;
  r_multiple: number | null;
  metadata?: {
    actual_r_multiple?: number | null;
    execution_latency_ms?: number | null;
  };
}

function errorMessage(err: unknown): string {
  if (err instanceof ApiError) return err.message;
  if (err instanceof Error) return err.message;
  return "Unexpected error";
}

function classifySessionUTC(iso: string | null): string {
  if (!iso) return "Unknown";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "Unknown";
  const h = d.getUTCHours();
  if (h < 7) return "Asian (00–07)";
  if (h < 13) return "London (07–13)";
  if (h < 16) return "LDN/NY Overlap";
  if (h < 21) return "New York (16–21)";
  return "Rollover (21–24)";
}

interface CustomTooltipPayloadItem {
  name?: string;
  value?: number | string;
  color?: string;
  dataKey?: string;
}

function DarkChartTooltip({
  active,
  payload,
  label,
  valueFormatter,
}: {
  active?: boolean;
  payload?: CustomTooltipPayloadItem[];
  label?: string;
  valueFormatter?: (value: number, name: string) => string;
}) {
  if (!active || !payload || payload.length === 0) return null;
  return (
    <div className="rounded-md border border-[#25334a] bg-[#0b111c] px-3 py-2 text-[11px] shadow-xl">
      {label && <div className="mb-1 font-mono-num text-[#8fa1bb]">{label}</div>}
      <div className="space-y-1">
        {payload.map((entry, idx) => {
          const numVal = typeof entry.value === "number" ? entry.value : Number(entry.value);
          const name = String(entry.name ?? entry.dataKey ?? "");
          return (
            <div key={idx} className="flex items-center justify-between gap-4 font-mono-num">
              <span className="flex items-center gap-1.5 text-[#8fa1bb]">
                <span
                  className="h-2 w-2 rounded-full"
                  style={{ backgroundColor: entry.color ?? "#14b8a6" }}
                />
                {name}
              </span>
              <span className="font-semibold text-[#e5edf8]">
                {Number.isFinite(numVal)
                  ? valueFormatter
                    ? valueFormatter(numVal, name)
                    : numVal.toFixed(2)
                  : String(entry.value ?? "—")}
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

function KpiCard({
  label,
  value,
  sub,
  tone = "default",
  loading = false,
}: {
  label: string;
  value: string;
  sub?: string;
  tone?: "default" | "emerald" | "crimson" | "teal" | "amber";
  loading?: boolean;
}) {
  const toneClass =
    tone === "emerald"
      ? "text-[#6ee7b7]"
      : tone === "crimson"
        ? "text-[#fca5a5]"
        : tone === "teal"
          ? "text-[#5eead4]"
          : tone === "amber"
            ? "text-[#fde68a]"
            : "text-[#e5edf8]";

  return (
    <Card>
      <CardContent className="p-4">
        <div className="text-[11px] uppercase tracking-wider text-[#8fa1bb]">{label}</div>
        {loading ? (
          <Skeleton className="mt-2 h-7 w-24" />
        ) : (
          <div className={cn("mt-2 font-mono-num text-xl font-bold", toneClass)}>
            {value}
          </div>
        )}
        {sub && <p className="mt-1 font-mono-num text-[11px] text-[#8fa1bb]">{sub}</p>}
      </CardContent>
    </Card>
  );
}

export default function AnalyticsPage() {
  const [selectedMode, setSelectedMode] = React.useState<"ACTIVE" | AccountMode>("ACTIVE");
  const modeParam = selectedMode === "ACTIVE" ? undefined : selectedMode;

  const summaryQuery = useQuery({
    queryKey: ["analytics", "summary", selectedMode],
    queryFn: () =>
      apiRequest<AnalyticsSummary>("/analytics/summary", {
        query: { mode: modeParam },
      }),
    refetchInterval: 15_000,
  });

  const equityQuery = useQuery({
    queryKey: ["analytics", "equity-curve", selectedMode],
    queryFn: () =>
      apiRequest<EquityCurvePoint[]>("/analytics/equity-curve", {
        query: { mode: modeParam },
      }),
    refetchInterval: 15_000,
  });

  const attributionQuery = useQuery({
    queryKey: ["analytics", "attribution", selectedMode],
    queryFn: () =>
      apiRequest<StrategyAttributionItem[]>("/analytics/attribution", {
        query: { mode: modeParam },
      }),
    refetchInterval: 15_000,
  });

  const dealsQuery = useQuery({
    queryKey: ["trading", "deals", "analytics"],
    queryFn: () =>
      apiRequest<DealRecord[]>("/trading/deals", { query: { limit: 1000 } }),
    refetchInterval: 20_000,
  });

  const ordersQuery = useQuery({
    queryKey: ["trading", "orders", "analytics"],
    queryFn: () =>
      apiRequest<OrderRecord[]>("/trading/orders", { query: { limit: 500 } }),
    refetchInterval: 20_000,
  });

  const decisionsQuery = useQuery({
    queryKey: ["risk", "decisions", "analytics"],
    queryFn: () =>
      apiRequest<RiskDecision[]>("/risk/decisions", { query: { limit: 500 } }),
    refetchInterval: 20_000,
  });

  const proposalsQuery = useQuery({
    queryKey: ["trading", "proposals", "analytics"],
    queryFn: () =>
      apiRequest<TradeProposal[]>("/trading/proposals", { query: { limit: 500 } }),
    refetchInterval: 20_000,
  });

  const journalQuery = useQuery({
    queryKey: ["journal", "analytics"],
    queryFn: () =>
      apiRequest<JournalBrief[]>("/journal", { query: { limit: 500 } }),
    refetchInterval: 20_000,
  });

  const summary = summaryQuery.data ?? null;
  const activeMode = summary?.account_mode ?? modeParam;
  const equityCurve = equityQuery.data ?? [];
  const strategyAttribution = attributionQuery.data ?? [];

  // Scope secondary datasets strictly to the active analytics mode (no cross-mode mixing!)
  const modeDeals = React.useMemo(
    () =>
      (dealsQuery.data ?? []).filter((d) =>
        activeMode ? d.account_mode === activeMode : true
      ),
    [dealsQuery.data, activeMode]
  );

  const modeOrders = React.useMemo(
    () =>
      (ordersQuery.data ?? []).filter((o) =>
        activeMode ? o.account_mode === activeMode : true
      ),
    [ordersQuery.data, activeMode]
  );

  const modeDecisions = React.useMemo(
    () =>
      (decisionsQuery.data ?? []).filter((d) =>
        activeMode ? d.account_mode === activeMode : true
      ),
    [decisionsQuery.data, activeMode]
  );

  const modeProposals = React.useMemo(
    () =>
      (proposalsQuery.data ?? []).filter((p) =>
        activeMode ? p.execution_mode === activeMode : true
      ),
    [proposalsQuery.data, activeMode]
  );

  const modeJournal = React.useMemo(
    () =>
      (journalQuery.data ?? []).filter((j) =>
        activeMode ? j.account_mode === activeMode : true
      ),
    [journalQuery.data, activeMode]
  );

  // Compute honest Section 23 derived KPIs strictly from persisted records
  const derived = React.useMemo(() => {
    const closedDeals = modeDeals
      .filter((d) => d.entry_type === "OUT" || d.entry_type === "INOUT")
      .sort((a, b) =>
        (a.executed_at ?? "").localeCompare(b.executed_at ?? "")
      );

    // Consecutive win/loss streaks
    let maxWinStreak = 0;
    let maxLossStreak = 0;
    let curW = 0;
    let curL = 0;
    for (const d of closedDeals) {
      if (d.profit > 0) {
        curW += 1;
        curL = 0;
        if (curW > maxWinStreak) maxWinStreak = curW;
      } else if (d.profit < 0) {
        curL += 1;
        curW = 0;
        if (curL > maxLossStreak) maxLossStreak = curL;
      } else {
        curW = 0;
        curL = 0;
      }
    }

    // Avg hold time from matching IN -> OUT position_id timestamps
    const inByPos = new Map<string, number>();
    for (const d of modeDeals) {
      if (d.entry_type === "IN" && d.position_id && d.executed_at) {
        const ms = new Date(d.executed_at).getTime();
        if (Number.isFinite(ms)) inByPos.set(d.position_id, ms);
      }
    }
    const holdDurationsMs: number[] = [];
    for (const d of closedDeals) {
      if (d.position_id && d.executed_at && inByPos.has(d.position_id)) {
        const outMs = new Date(d.executed_at).getTime();
        const inMs = inByPos.get(d.position_id)!;
        if (Number.isFinite(outMs) && outMs >= inMs) {
          holdDurationsMs.push(outMs - inMs);
        }
      }
    }
    const avgHoldMs =
      holdDurationsMs.length > 0
        ? holdDurationsMs.reduce((a, b) => a + b, 0) / holdDurationsMs.length
        : null;

    // Total commission + swap costs
    const totalCommission = modeDeals.reduce((sum, d) => sum + (d.commission || 0), 0);
    const totalSwap = modeDeals.reduce((sum, d) => sum + (d.swap || 0), 0);
    const totalCosts = totalCommission - totalSwap; // negative swap adds cost

    // Average slippage from orders
    const slips = modeOrders
      .map((o) => o.slippage_points)
      .filter((v): v is number => typeof v === "number" && Number.isFinite(v));
    const avgSlippage =
      slips.length > 0 ? slips.reduce((a, b) => a + b, 0) / slips.length : null;
    const rejectedOrders = modeOrders.filter((o) => o.status === "REJECTED").length;

    // Expectancy ($) and R from journal
    const expectancyUsd =
      summary && summary.total_trades > 0
        ? summary.net_profit_usd / summary.total_trades
        : null;
    const rValues = modeJournal
      .map((j) => j.r_multiple ?? j.metadata?.actual_r_multiple)
      .filter((v): v is number => typeof v === "number" && Number.isFinite(v));
    const expectancyR =
      rValues.length > 0 ? rValues.reduce((a, b) => a + b, 0) / rValues.length : null;

    // Drawdown & sample Sharpe/Sortino from equity snapshots (strictly honest threshold >= 10 points)
    let maxDdPct = 0;
    let maxDdUsd = 0;
    let peakEq = -Infinity;
    for (const pt of equityCurve) {
      if (pt.equity > peakEq) peakEq = pt.equity;
      const ddUsd = Math.max(0, peakEq - pt.equity);
      if (ddUsd > maxDdUsd) maxDdUsd = ddUsd;
      if (pt.drawdown_pct > maxDdPct) maxDdPct = pt.drawdown_pct;
    }

    let sampleSharpe: number | null = null;
    let sampleSortino: number | null = null;
    if (equityCurve.length >= 10) {
      const rets: number[] = [];
      for (let i = 1; i < equityCurve.length; i++) {
        const prevPt = equityCurve[i - 1];
        const currPt = equityCurve[i];
        if (prevPt && currPt && prevPt.equity > 0) {
          rets.push((currPt.equity - prevPt.equity) / prevPt.equity);
        }
      }
      if (rets.length >= 9) {
        const mean = rets.reduce((a, b) => a + b, 0) / rets.length;
        const variance =
          rets.reduce((a, r) => a + (r - mean) ** 2, 0) / (rets.length - 1);
        const std = Math.sqrt(variance);
        if (std > 1e-12) sampleSharpe = (mean / std) * Math.sqrt(rets.length);
        const neg = rets.filter((r) => r < 0);
        if (neg.length > 0) {
          const downVar = neg.reduce((a, r) => a + r ** 2, 0) / neg.length;
          const downStd = Math.sqrt(downVar);
          if (downStd > 1e-12) sampleSortino = (mean / downStd) * Math.sqrt(rets.length);
        }
      }
    }

    const recoveryFactor =
      summary && summary.total_trades > 0 && maxDdUsd > 0
        ? summary.net_profit_usd / maxDdUsd
        : null;

    // Symbol breakdown from closed deals
    const bySymbol = new Map<string, { symbol: string; net_pnl_usd: number; trades: number }>();
    for (const d of closedDeals) {
      const cur = bySymbol.get(d.symbol) ?? { symbol: d.symbol, net_pnl_usd: 0, trades: 0 };
      cur.net_pnl_usd = Number((cur.net_pnl_usd + d.profit).toFixed(2));
      cur.trades += 1;
      bySymbol.set(d.symbol, cur);
    }

    // Session breakdown from closed deals
    const bySession = new Map<string, { session: string; net_pnl_usd: number; trades: number }>();
    for (const d of closedDeals) {
      const sess = classifySessionUTC(d.executed_at);
      const cur = bySession.get(sess) ?? { session: sess, net_pnl_usd: 0, trades: 0 };
      cur.net_pnl_usd = Number((cur.net_pnl_usd + d.profit).toFixed(2));
      cur.trades += 1;
      bySession.set(sess, cur);
    }

    // Risk & Signal Rejection Stats
    const approvedDecisions = modeDecisions.filter((d) => d.approved).length;
    const rejectedDecisions = modeDecisions.length - approvedDecisions;
    const codeCounts = new Map<string, number>();
    for (const d of modeDecisions) {
      for (const code of d.rejection_codes ?? []) {
        codeCounts.set(code, (codeCounts.get(code) ?? 0) + 1);
      }
    }
    const rejectionCodeChart = Array.from(codeCounts.entries())
      .map(([code, count]) => ({ code, count }))
      .sort((a, b) => b.count - a.count)
      .slice(0, 8);

    const propApproved = modeProposals.filter((p) => p.risk_approval_status === "APPROVED").length;
    const propRejected = modeProposals.filter((p) => p.risk_approval_status === "REJECTED").length;
    const propExpired = modeProposals.filter((p) => p.risk_approval_status === "EXPIRED").length;

    return {
      closedCount: closedDeals.length,
      maxWinStreak,
      maxLossStreak,
      avgHoldMs,
      totalCommission,
      totalSwap,
      totalCosts,
      avgSlippage,
      rejectedOrders,
      expectancyUsd,
      expectancyR,
      maxDdPct,
      maxDdUsd,
      sampleSharpe,
      sampleSortino,
      recoveryFactor,
      symbolChart: Array.from(bySymbol.values()).sort((a, b) => b.net_pnl_usd - a.net_pnl_usd),
      sessionChart: Array.from(bySession.values()),
      approvedDecisions,
      rejectedDecisions,
      rejectionCodeChart,
      propTotal: modeProposals.length,
      propApproved,
      propRejected,
      propExpired,
    };
  }, [modeDeals, modeOrders, modeDecisions, modeProposals, modeJournal, equityCurve, summary]);

  const equityChartData = React.useMemo(
    () =>
      equityCurve.map((pt, idx) => ({
        label: pt.timestamp_utc ? formatUTC(pt.timestamp_utc, { includeSeconds: false }) : `#${idx + 1}`,
        shortLabel: pt.timestamp_utc ? pt.timestamp_utc.slice(5, 16).replace("T", " ") : `#${idx + 1}`,
        balance: Number(pt.balance.toFixed(2)),
        equity: Number(pt.equity.toFixed(2)),
        drawdown_pct: Number(pt.drawdown_pct.toFixed(2)),
      })),
    [equityCurve]
  );

  const handleRefresh = () => {
    void summaryQuery.refetch();
    void equityQuery.refetch();
    void attributionQuery.refetch();
    void dealsQuery.refetch();
    void ordersQuery.refetch();
    void decisionsQuery.refetch();
    void proposalsQuery.refetch();
    void journalQuery.refetch();
  };

  const isLoadingCore = summaryQuery.isLoading || equityQuery.isLoading;

  return (
    <div className="space-y-6 p-4 sm:p-6">
      {/* Header */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="text-lg font-semibold tracking-tight text-[#e5edf8]">
              Performance Analytics — E02 METRIC
            </h2>
            <Badge variant="teal">MODE: {activeMode ?? "—"}</Badge>
          </div>
          <p className="mt-1 text-xs text-[#8fa1bb]">
            Section 23 quantitative KPIs, equity & drawdown curves, strategy/symbol/session attribution, and risk/signal rejection diagnostics.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Select
            value={selectedMode}
            onChange={(e) => setSelectedMode(e.target.value as "ACTIVE" | AccountMode)}
            className="h-8 w-40 text-xs"
          >
            <option value="ACTIVE">Active Mode</option>
            <option value="BACKTEST">BACKTEST</option>
            <option value="DEMO">DEMO</option>
            <option value="CENT">CENT</option>
            <option value="STANDARD">STANDARD</option>
          </Select>
          <Button variant="secondary" size="sm" onClick={handleRefresh}>
            <RefreshCw
              className={cn(
                "h-3.5 w-3.5",
                (summaryQuery.isFetching || equityQuery.isFetching) && "animate-spin"
              )}
              aria-hidden="true"
            />
            Refresh
          </Button>
        </div>
      </div>

      {/* Honest Data Notice */}
      {summaryQuery.isError ? (
        <Alert variant="danger" title="Failed to load analytics summary">
          {errorMessage(summaryQuery.error)}
        </Alert>
      ) : summary && summary.total_trades === 0 ? (
        <Alert variant="info" title={`No closed trades in ${summary.account_mode} mode`}>
          {summary.data_note} Ratios requiring closed trade returns or ≥10 equity snapshots display{" "}
          <span className="font-mono-num font-semibold">—</span> honestly instead of fabricated placeholder numbers.
        </Alert>
      ) : null}

      {/* Section 23 KPI Tier 1: Returns & Edge */}
      <div>
        <h3 className="mb-2.5 text-[11px] font-semibold uppercase tracking-wider text-[#8fa1bb]">
          Return & Statistical Edge
        </h3>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6">
          <KpiCard
            label="Net PnL"
            loading={isLoadingCore}
            value={
              summary && summary.total_trades > 0
                ? formatUSD(summary.net_profit_usd, { signed: true })
                : "—"
            }
            sub={summary ? `Eq: ${formatUSD(summary.equity_usd)}` : undefined}
            tone={
              summary && summary.total_trades > 0
                ? summary.net_profit_usd >= 0
                  ? "emerald"
                  : "crimson"
                : "default"
            }
          />
          <KpiCard
            label="Gross Profit / Loss"
            loading={isLoadingCore}
            value={
              summary && summary.total_trades > 0
                ? `${formatUSD(summary.gross_profit_usd)} / -${formatUSD(summary.gross_loss_usd)}`
                : "—"
            }
            sub={summary ? `Bal: ${formatUSD(summary.balance_usd)}` : undefined}
          />
          <KpiCard
            label="Win Rate"
            loading={isLoadingCore}
            value={
              summary && summary.total_trades > 0
                ? formatPct(summary.win_rate_pct)
                : "—"
            }
            sub={
              summary
                ? `${summary.winning_trades}W · ${summary.losing_trades}L (${summary.total_trades} trades)`
                : undefined
            }
            tone="teal"
          />
          <KpiCard
            label="Profit Factor"
            loading={isLoadingCore}
            value={
              summary?.profit_factor !== null && summary?.profit_factor !== undefined
                ? summary.profit_factor.toFixed(2)
                : "—"
            }
            sub="Gross Profit ÷ Gross Loss"
          />
          <KpiCard
            label="Expectancy ($)"
            loading={isLoadingCore}
            value={
              derived.expectancyUsd !== null
                ? formatUSD(derived.expectancyUsd, { signed: true })
                : "—"
            }
            sub="Net PnL per closed trade"
          />
          <KpiCard
            label="Expectancy (R)"
            loading={journalQuery.isLoading}
            value={
              derived.expectancyR !== null
                ? `${derived.expectancyR >= 0 ? "+" : ""}${derived.expectancyR.toFixed(2)}R`
                : "—"
            }
            sub="From E03 SCRIBE R-multiples"
          />
        </div>
      </div>

      {/* Section 23 KPI Tier 2: Risk-Adjusted & Execution */}
      <div>
        <h3 className="mb-2.5 text-[11px] font-semibold uppercase tracking-wider text-[#8fa1bb]">
          Drawdown, Risk-Adjusted Ratios & Execution Quality
        </h3>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6">
          <KpiCard
            label="Max Drawdown"
            loading={equityQuery.isLoading}
            value={equityCurve.length > 0 ? formatPct(derived.maxDdPct) : "—"}
            sub={equityCurve.length > 0 ? `Peak-trough: ${formatUSD(derived.maxDdUsd)}` : "Needs equity snapshots"}
            tone={derived.maxDdPct >= 5 ? "crimson" : derived.maxDdPct > 0 ? "amber" : "default"}
          />
          <KpiCard
            label="Sharpe Ratio"
            loading={equityQuery.isLoading}
            value={derived.sampleSharpe !== null ? derived.sampleSharpe.toFixed(2) : "—"}
            sub={
              equityCurve.length < 10
                ? "Needs ≥10 snapshots"
                : "Sample equity-curve Sharpe"
            }
          />
          <KpiCard
            label="Sortino Ratio"
            loading={equityQuery.isLoading}
            value={derived.sampleSortino !== null ? derived.sampleSortino.toFixed(2) : "—"}
            sub={
              equityCurve.length < 10
                ? "Needs ≥10 snapshots"
                : "Downside deviation basis"
            }
          />
          <KpiCard
            label="Recovery Factor"
            loading={isLoadingCore}
            value={derived.recoveryFactor !== null ? derived.recoveryFactor.toFixed(2) : "—"}
            sub="Net Profit ÷ Max DD ($)"
          />
          <KpiCard
            label="Consec. W / L"
            loading={dealsQuery.isLoading}
            value={
              derived.closedCount > 0
                ? `${derived.maxWinStreak}W / ${derived.maxLossStreak}L`
                : "—"
            }
            sub="Max streaks from closed deals"
          />
          <KpiCard
            label="Avg Hold / Slip / Costs"
            loading={dealsQuery.isLoading || ordersQuery.isLoading}
            value={derived.avgHoldMs !== null ? formatDuration(derived.avgHoldMs, "ms") : "—"}
            sub={`Slip: ${derived.avgSlippage !== null ? `${derived.avgSlippage.toFixed(1)}pts` : "—"} · Costs: ${modeDeals.length > 0 ? formatUSD(derived.totalCosts) : "—"}`}
          />
        </div>
      </div>

      {/* Charts Row 1: Equity Curve + Drawdown */}
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-12">
        <Card className="xl:col-span-8">
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <LineChartIcon className="h-4 w-4 text-[#14b8a6]" aria-hidden="true" />
              Equity & Balance Curve
            </CardTitle>
            <CardDescription>
              Persisted snapshots from <code className="font-mono-num">/api/v1/analytics/equity-curve</code> ({equityChartData.length} points).
            </CardDescription>
          </CardHeader>
          <CardContent>
            {equityQuery.isLoading ? (
              <Skeleton className="h-72 w-full" />
            ) : equityChartData.length === 0 ? (
              <EmptyState
                icon={Activity}
                title="No equity snapshots persisted yet"
                description="Equity and balance points will plot here automatically as the trading loop or demo validation runs."
              />
            ) : (
              <div className="h-72 w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <ComposedChart data={equityChartData} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                    <defs>
                      <linearGradient id="nexusEquityFill" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="5%" stopColor="#14b8a6" stopOpacity={0.28} />
                        <stop offset="95%" stopColor="#14b8a6" stopOpacity={0.02} />
                      </linearGradient>
                    </defs>
                    <CartesianGrid strokeDasharray="3 3" stroke="#1e2a3d" vertical={false} />
                    <XAxis
                      dataKey="shortLabel"
                      tick={{ fill: "#8fa1bb", fontSize: 10 }}
                      axisLine={{ stroke: "#25334a" }}
                      tickLine={false}
                      minTickGap={28}
                    />
                    <YAxis
                      tick={{ fill: "#8fa1bb", fontSize: 10 }}
                      axisLine={false}
                      tickLine={false}
                      domain={["auto", "auto"]}
                      tickFormatter={(v) => `$${Number(v).toFixed(0)}`}
                      width={56}
                    />
                    <Tooltip
                      content={
                        <DarkChartTooltip
                          valueFormatter={(val) => formatUSD(val)}
                        />
                      }
                    />
                    <Area
                      type="monotone"
                      dataKey="equity"
                      name="Equity"
                      stroke="#14b8a6"
                      strokeWidth={2}
                      fill="url(#nexusEquityFill)"
                      dot={false}
                    />
                    <Line
                      type="monotone"
                      dataKey="balance"
                      name="Balance"
                      stroke="#3b82f6"
                      strokeWidth={1.5}
                      strokeDasharray="4 4"
                      dot={false}
                    />
                  </ComposedChart>
                </ResponsiveContainer>
              </div>
            )}
          </CardContent>
        </Card>

        <Card className="xl:col-span-4">
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <TrendingDown className="h-4 w-4 text-[#ef4444]" aria-hidden="true" />
              Drawdown Curve (%)
            </CardTitle>
            <CardDescription>Peak-to-trough percentage drawdown across snapshots.</CardDescription>
          </CardHeader>
          <CardContent>
            {equityQuery.isLoading ? (
              <Skeleton className="h-72 w-full" />
            ) : equityChartData.length === 0 ? (
              <EmptyState
                icon={TrendingDown}
                title="No drawdown data"
                description="Waiting for equity curve snapshots."
              />
            ) : (
              <div className="h-72 w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <AreaChart data={equityChartData} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                    <defs>
                      <linearGradient id="nexusDdFill" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="5%" stopColor="#ef4444" stopOpacity={0.32} />
                        <stop offset="95%" stopColor="#ef4444" stopOpacity={0.03} />
                      </linearGradient>
                    </defs>
                    <CartesianGrid strokeDasharray="3 3" stroke="#1e2a3d" vertical={false} />
                    <XAxis
                      dataKey="shortLabel"
                      tick={{ fill: "#8fa1bb", fontSize: 10 }}
                      axisLine={{ stroke: "#25334a" }}
                      tickLine={false}
                      minTickGap={32}
                    />
                    <YAxis
                      tick={{ fill: "#8fa1bb", fontSize: 10 }}
                      axisLine={false}
                      tickLine={false}
                      tickFormatter={(v) => `${Number(v).toFixed(1)}%`}
                      width={48}
                    />
                    <Tooltip
                      content={
                        <DarkChartTooltip valueFormatter={(val) => `${val.toFixed(2)}%`} />
                      }
                    />
                    <Area
                      type="monotone"
                      dataKey="drawdown_pct"
                      name="Drawdown %"
                      stroke="#ef4444"
                      strokeWidth={2}
                      fill="url(#nexusDdFill)"
                    />
                  </AreaChart>
                </ResponsiveContainer>
              </div>
            )}
          </CardContent>
        </Card>
      </div>

      {/* Charts Row 2: Strategy / Symbol / Session Attribution */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <BarChart3 className="h-4 w-4 text-[#3b82f6]" aria-hidden="true" />
              Attribution by Strategy
            </CardTitle>
            <CardDescription>From <code className="font-mono-num">/api/v1/analytics/attribution</code>.</CardDescription>
          </CardHeader>
          <CardContent>
            {strategyAttribution.length === 0 ? (
              <EmptyState
                icon={BarChart3}
                title="No strategy attribution"
                description="Realized positions grouped by strategy will display here."
              />
            ) : (
              <div className="h-60 w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={strategyAttribution} margin={{ top: 8, right: 8, left: 0, bottom: 8 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#1e2a3d" vertical={false} />
                    <XAxis dataKey="strategy_id" tick={{ fill: "#8fa1bb", fontSize: 10 }} axisLine={{ stroke: "#25334a" }} tickLine={false} />
                    <YAxis tick={{ fill: "#8fa1bb", fontSize: 10 }} axisLine={false} tickLine={false} tickFormatter={(v) => `$${v}`} width={48} />
                    <ReferenceLine y={0} stroke="#334663" />
                    <Tooltip content={<DarkChartTooltip valueFormatter={(v) => formatUSD(v, { signed: true })} />} />
                    <Bar dataKey="net_pnl_usd" name="Net PnL" radius={[4, 4, 0, 0]}>
                      {strategyAttribution.map((item) => (
                        <Cell key={item.strategy_id} fill={item.net_pnl_usd >= 0 ? "#10b981" : "#ef4444"} />
                      ))}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              </div>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <TrendingUp className="h-4 w-4 text-[#14b8a6]" aria-hidden="true" />
              Breakdown by Symbol
            </CardTitle>
            <CardDescription>Computed from closed deals in {activeMode ?? "—"} mode.</CardDescription>
          </CardHeader>
          <CardContent>
            {derived.symbolChart.length === 0 ? (
              <EmptyState
                icon={TrendingUp}
                title="No symbol deals yet"
                description="Closed trade deals grouped by symbol will appear here."
              />
            ) : (
              <div className="h-60 w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={derived.symbolChart} margin={{ top: 8, right: 8, left: 0, bottom: 8 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#1e2a3d" vertical={false} />
                    <XAxis dataKey="symbol" tick={{ fill: "#8fa1bb", fontSize: 10 }} axisLine={{ stroke: "#25334a" }} tickLine={false} />
                    <YAxis tick={{ fill: "#8fa1bb", fontSize: 10 }} axisLine={false} tickLine={false} tickFormatter={(v) => `$${v}`} width={48} />
                    <ReferenceLine y={0} stroke="#334663" />
                    <Tooltip content={<DarkChartTooltip valueFormatter={(v) => formatUSD(v, { signed: true })} />} />
                    <Bar dataKey="net_pnl_usd" name="Net PnL" radius={[4, 4, 0, 0]}>
                      {derived.symbolChart.map((item) => (
                        <Cell key={item.symbol} fill={item.net_pnl_usd >= 0 ? "#14b8a6" : "#ef4444"} />
                      ))}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              </div>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Activity className="h-4 w-4 text-[#f59e0b]" aria-hidden="true" />
              Breakdown by Session (UTC)
            </CardTitle>
            <CardDescription>Realized PnL across FX trading sessions.</CardDescription>
          </CardHeader>
          <CardContent>
            {derived.sessionChart.length === 0 ? (
              <EmptyState
                icon={Activity}
                title="No session data yet"
                description="Session performance calculates from closed deal timestamps."
              />
            ) : (
              <div className="h-60 w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={derived.sessionChart} margin={{ top: 8, right: 8, left: 0, bottom: 8 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#1e2a3d" vertical={false} />
                    <XAxis dataKey="session" tick={{ fill: "#8fa1bb", fontSize: 9 }} axisLine={{ stroke: "#25334a" }} tickLine={false} />
                    <YAxis tick={{ fill: "#8fa1bb", fontSize: 10 }} axisLine={false} tickLine={false} tickFormatter={(v) => `$${v}`} width={48} />
                    <ReferenceLine y={0} stroke="#334663" />
                    <Tooltip content={<DarkChartTooltip valueFormatter={(v) => formatUSD(v, { signed: true })} />} />
                    <Bar dataKey="net_pnl_usd" name="Net PnL" radius={[4, 4, 0, 0]}>
                      {derived.sessionChart.map((item) => (
                        <Cell key={item.session} fill={item.net_pnl_usd >= 0 ? "#3b82f6" : "#ef4444"} />
                      ))}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              </div>
            )}
          </CardContent>
        </Card>
      </div>

      {/* Risk & Signal Rejection Stats */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <ShieldAlert className="h-4 w-4 text-[#f59e0b]" aria-hidden="true" />
            Risk Gate & Signal Rejection Statistics ({activeMode ?? "—"})
          </CardTitle>
          <CardDescription>
            Live counts from <code className="font-mono-num">/api/v1/risk/decisions</code>, <code className="font-mono-num">/api/v1/trading/proposals</code>, and <code className="font-mono-num">/api/v1/trading/orders</code>.
          </CardDescription>
        </CardHeader>
        <CardContent className="grid grid-cols-1 gap-6 lg:grid-cols-12">
          <div className="grid grid-cols-2 gap-3 lg:col-span-5">
            <div className="rounded-md border border-[#25334a] bg-[#0e1522] p-3">
              <div className="text-[10px] uppercase tracking-wider text-[#8fa1bb]">
                AEGIS Decisions
              </div>
              <div className="mt-1 font-mono-num text-lg font-bold">
                <span className="text-[#6ee7b7]">{derived.approvedDecisions}</span>
                <span className="mx-1 text-[#25334a]">/</span>
                <span className="text-[#fca5a5]">{derived.rejectedDecisions}</span>
              </div>
              <div className="text-[11px] text-[#8fa1bb]">Approved / Rejected</div>
            </div>
            <div className="rounded-md border border-[#25334a] bg-[#0e1522] p-3">
              <div className="text-[10px] uppercase tracking-wider text-[#8fa1bb]">
                Trade Proposals
              </div>
              <div className="mt-1 font-mono-num text-lg font-bold text-[#e5edf8]">
                {derived.propTotal}
              </div>
              <div className="font-mono-num text-[11px] text-[#8fa1bb]">
                {derived.propApproved} OK · {derived.propRejected} REJ · {derived.propExpired} EXP
              </div>
            </div>
            <div className="rounded-md border border-[#25334a] bg-[#0e1522] p-3">
              <div className="text-[10px] uppercase tracking-wider text-[#8fa1bb]">
                Broker Order Rejections
              </div>
              <div
                className={cn(
                  "mt-1 font-mono-num text-lg font-bold",
                  derived.rejectedOrders > 0 ? "text-[#fca5a5]" : "text-[#e5edf8]"
                )}
              >
                {derived.rejectedOrders}
              </div>
              <div className="text-[11px] text-[#8fa1bb]">
                Out of {modeOrders.length} orders
              </div>
            </div>
            <div className="rounded-md border border-[#25334a] bg-[#0e1522] p-3">
              <div className="text-[10px] uppercase tracking-wider text-[#8fa1bb]">
                Commission / Swap Drag
              </div>
              <div className="mt-1 font-mono-num text-lg font-bold text-[#e5edf8]">
                {modeDeals.length > 0 ? formatUSD(derived.totalCosts) : "—"}
              </div>
              <div className="font-mono-num text-[11px] text-[#8fa1bb]">
                Comm {formatUSD(derived.totalCommission)} · Swap {formatUSD(derived.totalSwap, { signed: true })}
              </div>
            </div>
          </div>

          <div className="lg:col-span-7">
            {derived.rejectionCodeChart.length === 0 ? (
              <EmptyState
                icon={ShieldAlert}
                title="No risk rejections recorded"
                description="Rejection code frequencies from C01 AEGIS evaluations will plot here."
              />
            ) : (
              <div className="h-52 w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart
                    data={derived.rejectionCodeChart}
                    layout="vertical"
                    margin={{ top: 4, right: 16, left: 8, bottom: 4 }}
                  >
                    <CartesianGrid strokeDasharray="3 3" stroke="#1e2a3d" horizontal={false} />
                    <XAxis type="number" allowDecimals={false} tick={{ fill: "#8fa1bb", fontSize: 10 }} axisLine={{ stroke: "#25334a" }} tickLine={false} />
                    <YAxis
                      type="category"
                      dataKey="code"
                      width={175}
                      tick={{ fill: "#e5edf8", fontSize: 10 }}
                      axisLine={false}
                      tickLine={false}
                    />
                    <Tooltip
                      content={<DarkChartTooltip valueFormatter={(v) => `${Math.round(v)}`} />}
                    />
                    <Bar dataKey="count" name="Rejections" fill="#f59e0b" radius={[0, 4, 4, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            )}
          </div>
        </CardContent>
      </Card>
    </div>
  );
}

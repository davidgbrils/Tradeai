"use client";

import * as React from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  ArrowUpRight,
  Bot,
  Building2,
  CandlestickChart,
  Cpu,
  FlaskConical,
  Lock,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Wallet,
  WifiOff,
  Workflow,
} from "lucide-react";
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { DataSourceBadge } from "@/components/terminal/DataSourceBadge";
import {
  getApprovalBadgeVariant,
  getEventBadgeVariant,
  getRegimeBadgeVariant,
  getSymbolDigits,
  isSyntheticSource,
} from "@/components/terminal/helpers";
import type {
  AnalyticsSummaryDTO,
  EquityCurvePointDTO,
  MarketScannerRow,
  PromotionGatesDTO,
  RiskStatusDTO,
} from "@/components/terminal/types";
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
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { api, apiRequest } from "@/lib/api";
import type { AccountInfo, EventEnvelope } from "@/lib/types";
import { cn, formatPct, formatPrice, formatUSD, formatUTC } from "@/lib/utils";
import { useSystemStore } from "@/store/systemStore";

const QUICK_LINKS = [
  {
    href: "/terminal",
    title: "Trading Terminal",
    description: "Candlesticks, ICT/SMC overlays, proposals & AEGIS checks",
    icon: CandlestickChart,
    accent: "text-[#14b8a6]",
  },
  {
    href: "/office",
    title: "Virtual Office",
    description: "Live PixiJS floor visualizing ATLAS & 30 specialist agents",
    icon: Building2,
    accent: "text-[#3b82f6]",
  },
  {
    href: "/backtesting",
    title: "Backtesting Lab",
    description: "Zero-lookahead simulation with spreads, slippage & costs",
    icon: FlaskConical,
    accent: "text-[#10b981]",
  },
  {
    href: "/workflows",
    title: "Workflow Editor",
    description: "Visual graph editor for validated LangGraph pipelines",
    icon: Workflow,
    accent: "text-[#f59e0b]",
  },
  {
    href: "/llm",
    title: "LLM Provider Center",
    description: "NineRouter endpoint, routing matrix & usage telemetry",
    icon: Cpu,
    accent: "text-[#0ea5e9]",
  },
];

export default function OverviewPage() {
  const connectionState = useSystemStore((s) => s.connectionState);
  const storeBackendOnline = useSystemStore((s) => s.backendOnline);
  const storeAccountMode = useSystemStore((s) => s.accountMode);
  const mt5Status = useSystemStore((s) => s.mt5Status);
  const llmStatus = useSystemStore((s) => s.llmStatus);
  const emergencyPaused = useSystemStore((s) => s.emergencyPaused);
  const recentWsEvents = useSystemStore((s) => s.recentEvents);

  const healthQuery = useQuery({
    queryKey: ["overview", "health"],
    queryFn: () => api.health.get(),
    refetchInterval: 15_000,
  });

  const accountsQuery = useQuery({
    queryKey: ["overview", "accounts"],
    queryFn: () => api.accounts.list(),
    refetchInterval: 15_000,
  });

  const positionsQuery = useQuery({
    queryKey: ["overview", "positions"],
    queryFn: () => api.trading.positions(),
    refetchInterval: 10_000,
  });

  const proposalsQuery = useQuery({
    queryKey: ["overview", "proposals"],
    queryFn: () => api.trading.proposals(8),
    refetchInterval: 15_000,
  });

  const agentsQuery = useQuery({
    queryKey: ["overview", "agents"],
    queryFn: () => api.agents.list(),
    refetchInterval: 20_000,
  });

  const riskStatusQuery = useQuery({
    queryKey: ["overview", "risk-status"],
    queryFn: () => apiRequest<RiskStatusDTO>("/risk/status"),
    refetchInterval: 15_000,
  });

  const gatesQuery = useQuery({
    queryKey: ["overview", "promotion-gates"],
    queryFn: () => apiRequest<PromotionGatesDTO>("/accounts/promotion-gates"),
    refetchInterval: 30_000,
  });

  const eventsQuery = useQuery({
    queryKey: ["overview", "events"],
    queryFn: () => api.health.events(25),
    refetchInterval: 12_000,
  });

  const scannerQuery = useQuery({
    queryKey: ["overview", "scanner-market"],
    queryFn: () =>
      apiRequest<MarketScannerRow[]>("/scanner/market", {
        query: { timeframe: "M15" },
      }),
    refetchInterval: 20_000,
  });

  const activeMode =
    healthQuery.data?.account_mode ??
    riskStatusQuery.data?.account_mode ??
    storeAccountMode;

  const equityCurveQuery = useQuery({
    queryKey: ["overview", "equity-curve", activeMode],
    queryFn: () =>
      apiRequest<EquityCurvePointDTO[]>("/analytics/equity-curve", {
        query: { mode: activeMode },
      }),
    refetchInterval: 30_000,
  });

  const analyticsQuery = useQuery({
    queryKey: ["overview", "analytics-summary", activeMode],
    queryFn: () =>
      apiRequest<AnalyticsSummaryDTO>("/analytics/summary", {
        query: { mode: activeMode },
      }),
    refetchInterval: 30_000,
  });

  const backendOnline = healthQuery.isSuccess || storeBackendOnline;
  const backendError = healthQuery.isError && !storeBackendOnline;

  const activeAccount: AccountInfo | null = React.useMemo(() => {
    const list = accountsQuery.data ?? [];
    return (
      list.find((a) => a.is_active) ??
      list.find((a) => a.mode === activeMode) ??
      list[0] ??
      null
    );
  }, [accountsQuery.data, activeMode]);

  const positions = positionsQuery.data ?? [];
  const floatingPnl = React.useMemo(
    () => positions.reduce((sum, p) => sum + (p.unrealized_pnl || 0), 0),
    [positions]
  );

  const agents = agentsQuery.data ?? [];
  const enabledAgents = agents.filter((a) => a.enabled).length;
  const degradedAgents = agents.filter(
    (a) => a.state === "ERROR" || a.state === "DEGRADED" || a.state === "BLOCKED"
  ).length;

  const centLocked =
    gatesQuery.data?.cent_locked ?? riskStatusQuery.data?.cent_locked ?? true;
  const standardLocked =
    gatesQuery.data?.standard_locked ??
    riskStatusQuery.data?.standard_locked ??
    true;
  const killSwitchActive =
    riskStatusQuery.data?.kill_switch_active ??
    healthQuery.data?.emergency_paused ??
    emergencyPaused;

  const mergedEvents = React.useMemo<EventEnvelope[]>(() => {
    const byId = new Map<string, EventEnvelope>();
    for (const ev of recentWsEvents) byId.set(ev.event_id, ev);
    for (const ev of eventsQuery.data ?? []) {
      if (!byId.has(ev.event_id)) byId.set(ev.event_id, ev);
    }
    return Array.from(byId.values())
      .sort((a, b) => {
        const tsDiff = Date.parse(b.timestamp_utc) - Date.parse(a.timestamp_utc);
        if (Number.isFinite(tsDiff) && tsDiff !== 0) return tsDiff;
        return (b.sequence_number ?? 0) - (a.sequence_number ?? 0);
      })
      .slice(0, 18);
  }, [recentWsEvents, eventsQuery.data]);

  const scannerRows = scannerQuery.data ?? [];
  const primaryDataSource =
    scannerRows.find((r) => r.source)?.source ?? null;
  const hasSyntheticData = scannerRows.some((r) => isSyntheticSource(r.source));

  const equityData = React.useMemo(() => {
    return (equityCurveQuery.data ?? []).map((pt, idx) => ({
      idx,
      label: pt.timestamp_utc
        ? pt.timestamp_utc.slice(5, 16).replace("T", " ")
        : `#${idx + 1}`,
      equity: pt.equity,
      balance: pt.balance,
      drawdown_pct: pt.drawdown_pct,
    }));
  }, [equityCurveQuery.data]);

  const isRefreshing =
    healthQuery.isFetching ||
    accountsQuery.isFetching ||
    positionsQuery.isFetching ||
    scannerQuery.isFetching;

  const refreshAll = () => {
    void healthQuery.refetch();
    void accountsQuery.refetch();
    void positionsQuery.refetch();
    void proposalsQuery.refetch();
    void agentsQuery.refetch();
    void riskStatusQuery.refetch();
    void gatesQuery.refetch();
    void eventsQuery.refetch();
    void scannerQuery.refetch();
    void equityCurveQuery.refetch();
    void analyticsQuery.refetch();
  };

  return (
    <div className="mx-auto max-w-[1600px] space-y-5">
      {/* Page Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-[#e5edf8]">
            NEXUS Overview Dashboard
          </h1>
          <p className="mt-0.5 text-xs text-[#8fa1bb]">
            Real-time operational summary across execution isolation, AEGIS risk
            gates, multi-agent orchestration, and market telemetry.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <DataSourceBadge source={primaryDataSource} />
          <Badge variant={connectionState === "CONNECTED" ? "emerald" : "outline"}>
            WS: {connectionState}
          </Badge>
          <Button
            variant="secondary"
            size="sm"
            onClick={refreshAll}
            disabled={isRefreshing}
          >
            <RefreshCw
              className={cn("h-3.5 w-3.5", isRefreshing && "animate-spin")}
              aria-hidden="true"
            />
            Refresh
          </Button>
        </div>
      </div>

      {/* Disconnected Banner */}
      {backendError && (
        <Alert variant="danger" title="DISCONNECTED — FastAPI Backend Unreachable">
          Could not reach the NEXUS backend API. Displayed metrics show{" "}
          <span className="font-mono-num">—</span> rather than fabricated numbers.
          Start the backend server on port 8000 and refresh.
        </Alert>
      )}

      {/* Safety & Data-Source Status Banner */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[#25334a] bg-[#111827] px-4 py-3">
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <ShieldCheck className="h-4 w-4 shrink-0 text-[#14b8a6]" aria-hidden="true" />
          <span className="font-semibold text-[#e5edf8]">Safety Controls:</span>
          <Badge variant={centLocked ? "amber" : "crimson"}>
            <Lock className="h-3 w-3" aria-hidden="true" />
            CENT {centLocked ? "LOCKED" : "UNLOCKED"}
          </Badge>
          <Badge variant={standardLocked ? "amber" : "crimson"}>
            <Lock className="h-3 w-3" aria-hidden="true" />
            STANDARD {standardLocked ? "LOCKED" : "UNLOCKED"}
          </Badge>
          <Badge variant="blue">Live Trading Disabled by Default</Badge>
          {killSwitchActive && (
            <Badge variant="crimson">KILL SWITCH ACTIVE</Badge>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2 text-[11px] text-[#8fa1bb]">
          {hasSyntheticData ? (
            <span className="text-[#fcd34d]">
              Seeded synthetic candles active — verify broker history before promotion.
            </span>
          ) : (
            <span>
              {backendOnline
                ? "Mode isolation enforced by backend ModeGuard."
                : "Backend safety telemetry unavailable."}
            </span>
          )}
        </div>
      </div>

      {/* KPI Strip */}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5">
        {/* Account & Balance/Equity */}
        <Card>
          <CardContent className="p-4">
            <div className="flex items-center justify-between">
              <span className="text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                Account ({activeMode})
              </span>
              <Wallet className="h-4 w-4 text-[#14b8a6]" aria-hidden="true" />
            </div>
            {accountsQuery.isLoading ? (
              <Skeleton className="mt-2 h-7 w-28" />
            ) : (
              <div className="font-mono-num mt-2 text-2xl font-semibold text-[#e5edf8]">
                {activeAccount ? formatUSD(activeAccount.equity) : "—"}
              </div>
            )}
            <div className="font-mono-num mt-1.5 flex items-center justify-between text-[11px] text-[#8fa1bb]">
              <span>
                Bal: {activeAccount ? formatUSD(activeAccount.balance) : "—"}
              </span>
              <span>
                Free: {activeAccount ? formatUSD(activeAccount.free_margin) : "—"}
              </span>
            </div>
          </CardContent>
        </Card>

        {/* Open Positions */}
        <Card>
          <CardContent className="p-4">
            <div className="flex items-center justify-between">
              <span className="text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                Open Positions
              </span>
              <CandlestickChart className="h-4 w-4 text-[#3b82f6]" aria-hidden="true" />
            </div>
            {positionsQuery.isLoading ? (
              <Skeleton className="mt-2 h-7 w-20" />
            ) : (
              <div className="font-mono-num mt-2 text-2xl font-semibold text-[#e5edf8]">
                {positionsQuery.isError ? "—" : positions.length}
              </div>
            )}
            <div className="font-mono-num mt-1.5 flex items-center justify-between text-[11px]">
              <span className="text-[#8fa1bb]">Floating PnL</span>
              <span
                className={cn(
                  positionsQuery.isError
                    ? "text-[#8fa1bb]"
                    : floatingPnl > 0
                    ? "text-[#10b981]"
                    : floatingPnl < 0
                    ? "text-[#ef4444]"
                    : "text-[#e5edf8]"
                )}
              >
                {positionsQuery.isError
                  ? "—"
                  : formatUSD(floatingPnl, { signed: true })}
              </span>
            </div>
          </CardContent>
        </Card>

        {/* Active Agents */}
        <Card>
          <CardContent className="p-4">
            <div className="flex items-center justify-between">
              <span className="text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                Active Agents
              </span>
              <Bot className="h-4 w-4 text-[#14b8a6]" aria-hidden="true" />
            </div>
            {agentsQuery.isLoading ? (
              <Skeleton className="mt-2 h-7 w-24" />
            ) : (
              <div className="font-mono-num mt-2 text-2xl font-semibold text-[#e5edf8]">
                {agentsQuery.isError ? "—" : `${enabledAgents} / ${agents.length || 31}`}
              </div>
            )}
            <div className="mt-1.5 flex items-center justify-between text-[11px] text-[#8fa1bb]">
              <span>M00_ATLAS + 30</span>
              {degradedAgents > 0 ? (
                <Badge variant="amber" className="px-1.5 py-0 text-[10px]">
                  {degradedAgents} alert
                </Badge>
              ) : (
                <span className="text-[#10b981]">
                  {agentsQuery.isError ? "Offline" : "Nominal"}
                </span>
              )}
            </div>
          </CardContent>
        </Card>

        {/* Risk Gate Status */}
        <Card>
          <CardContent className="p-4">
            <div className="flex items-center justify-between">
              <span className="text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                AEGIS Risk Gate
              </span>
              <ShieldAlert
                className={cn(
                  "h-4 w-4",
                  killSwitchActive ? "text-[#ef4444]" : "text-[#10b981]"
                )}
                aria-hidden="true"
              />
            </div>
            {riskStatusQuery.isLoading ? (
              <Skeleton className="mt-2 h-7 w-28" />
            ) : (
              <div className="mt-2 flex items-center gap-2">
                <span
                  className={cn(
                    "font-mono-num text-xl font-semibold",
                    riskStatusQuery.isError
                      ? "text-[#8fa1bb]"
                      : killSwitchActive
                      ? "text-[#ef4444]"
                      : "text-[#10b981]"
                  )}
                >
                  {riskStatusQuery.isError
                    ? "DISCONNECTED"
                    : killSwitchActive
                    ? "HALTED"
                    : "ARMED"}
                </span>
              </div>
            )}
            <div className="font-mono-num mt-1.5 flex items-center justify-between text-[11px] text-[#8fa1bb]">
              <span>
                Risk:{" "}
                {riskStatusQuery.data?.profile?.risk_per_trade_pct !== undefined
                  ? formatPct(riskStatusQuery.data.profile.risk_per_trade_pct, {
                      decimals: 1,
                    })
                  : "—"}
              </span>
              <span>
                DD:{" "}
                {riskStatusQuery.data?.profile?.max_drawdown_pct !== undefined
                  ? formatPct(riskStatusQuery.data.profile.max_drawdown_pct, {
                      decimals: 1,
                    })
                  : "—"}
              </span>
            </div>
          </CardContent>
        </Card>

        {/* Infrastructure Status */}
        <Card>
          <CardContent className="p-4">
            <div className="flex items-center justify-between">
              <span className="text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                Services Status
              </span>
              <Activity className="h-4 w-4 text-[#3b82f6]" aria-hidden="true" />
            </div>
            <div className="mt-2 space-y-1.5 text-[11px]">
              <div className="flex items-center justify-between">
                <span className="text-[#8fa1bb]">FastAPI</span>
                <Badge
                  variant={backendOnline ? "emerald" : "crimson"}
                  className="px-1.5 py-0 text-[10px]"
                >
                  {backendOnline ? "ONLINE" : "OFFLINE"}
                </Badge>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-[#8fa1bb]">MT5 Bridge</span>
                <Badge
                  variant={mt5Status.online ? "emerald" : "outline"}
                  className="px-1.5 py-0 text-[10px]"
                >
                  {mt5Status.online ? "ONLINE" : "OFFLINE"}
                </Badge>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-[#8fa1bb]">NineRouter</span>
                <Badge
                  variant={llmStatus.online ? "emerald" : "amber"}
                  className="px-1.5 py-0 text-[10px]"
                >
                  {llmStatus.online ? "ONLINE" : "OFFLINE"}
                </Badge>
              </div>
            </div>
          </CardContent>
        </Card>
      </div>

      {/* Equity Curve + Market Watch Row */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <Card className="xl:col-span-8">
          <CardHeader className="flex flex-row items-center justify-between space-y-0">
            <div>
              <CardTitle>Equity Snapshot & Curve ({activeMode})</CardTitle>
              <CardDescription>
                Persisted account snapshots from{" "}
                <code className="font-mono text-[#c5d4ea]">/api/v1/analytics/equity-curve</code>
              </CardDescription>
            </div>
            <div className="font-mono-num flex items-center gap-3 text-[11px] text-[#8fa1bb]">
              <span>
                Trades:{" "}
                <strong className="text-[#e5edf8]">
                  {analyticsQuery.data ? analyticsQuery.data.total_trades : "—"}
                </strong>
              </span>
              <span>
                Win Rate:{" "}
                <strong className="text-[#e5edf8]">
                  {analyticsQuery.data
                    ? formatPct(analyticsQuery.data.win_rate_pct, { decimals: 1 })
                    : "—"}
                </strong>
              </span>
              <span>
                Net:{" "}
                <strong
                  className={cn(
                    !analyticsQuery.data
                      ? "text-[#8fa1bb]"
                      : analyticsQuery.data.net_profit_usd > 0
                      ? "text-[#10b981]"
                      : analyticsQuery.data.net_profit_usd < 0
                      ? "text-[#ef4444]"
                      : "text-[#e5edf8]"
                  )}
                >
                  {analyticsQuery.data
                    ? formatUSD(analyticsQuery.data.net_profit_usd, { signed: true })
                    : "—"}
                </strong>
              </span>
            </div>
          </CardHeader>
          <CardContent className="p-4">
            {equityCurveQuery.isLoading ? (
              <Skeleton className="h-56 w-full" />
            ) : equityData.length >= 2 ? (
              <div className="h-56 w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <AreaChart
                    data={equityData}
                    margin={{ top: 8, right: 12, left: 0, bottom: 0 }}
                  >
                    <defs>
                      <linearGradient id="nexusEquityGrad" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="5%" stopColor="#14b8a6" stopOpacity={0.28} />
                        <stop offset="95%" stopColor="#14b8a6" stopOpacity={0.02} />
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
                    />
                    <YAxis
                      tick={{ fill: "#8fa1bb", fontSize: 10 }}
                      axisLine={false}
                      tickLine={false}
                      width={52}
                      tickFormatter={(v: number) => `$${v.toFixed(0)}`}
                    />
                    <Tooltip
                      contentStyle={{
                        backgroundColor: "#111827",
                        border: "1px solid #25334a",
                        borderRadius: "6px",
                        fontSize: "11px",
                        color: "#e5edf8",
                      }}
                      formatter={(value: number | string) =>
                        formatUSD(typeof value === "number" ? value : Number(value))
                      }
                    />
                    <Area
                      type="monotone"
                      dataKey="equity"
                      stroke="#14b8a6"
                      strokeWidth={2}
                      fill="url(#nexusEquityGrad)"
                      name="Equity"
                    />
                    <Area
                      type="monotone"
                      dataKey="balance"
                      stroke="#3b82f6"
                      strokeWidth={1.5}
                      strokeDasharray="4 4"
                      fill="none"
                      name="Balance"
                    />
                  </AreaChart>
                </ResponsiveContainer>
              </div>
            ) : (
              <EmptyState
                icon={backendError ? WifiOff : Activity}
                title={
                  backendError
                    ? "DISCONNECTED — Equity telemetry unavailable"
                    : "No persisted equity snapshots yet"
                }
                description={
                  analyticsQuery.data?.data_note ??
                  "Run a backtest simulation or execute a verified DEMO cycle to populate equity curve history."
                }
                action={
                  <div className="flex flex-wrap items-center justify-center gap-2">
                    <Link href="/backtesting">
                      <Button size="sm">Open Backtesting Lab</Button>
                    </Link>
                    <Link href="/terminal">
                      <Button variant="secondary" size="sm">
                        Open Terminal
                      </Button>
                    </Link>
                  </div>
                }
                className="h-56"
              />
            )}
          </CardContent>
        </Card>

        {/* Mini Market Watch */}
        <Card className="xl:col-span-4">
          <CardHeader className="flex flex-row items-center justify-between space-y-0">
            <div>
              <CardTitle>Market Watch (M15)</CardTitle>
              <CardDescription>
                Live <code className="font-mono text-[#c5d4ea]">/scanner/market</code> snapshot
              </CardDescription>
            </div>
            <Link
              href="/scanner/market"
              className="text-xs font-medium text-[#14b8a6] hover:underline"
            >
              Scanner →
            </Link>
          </CardHeader>
          <CardContent className="p-3">
            {scannerQuery.isLoading ? (
              <div className="space-y-2 p-2">
                {[1, 2, 3, 4].map((i) => (
                  <Skeleton key={i} className="h-12 w-full" />
                ))}
              </div>
            ) : scannerRows.length === 0 ? (
              <EmptyState
                icon={WifiOff}
                title={scannerQuery.isError ? "DISCONNECTED" : "No instruments"}
                description="Market scanner returned no data."
                className="py-8"
              />
            ) : (
              <div className="space-y-2">
                {scannerRows.map((row) => {
                  const digits = getSymbolDigits(row.symbol);
                  const bias = row.indicators?.signals?.ema_trend_bias;
                  return (
                    <Link
                      key={row.symbol}
                      href={`/terminal?symbol=${encodeURIComponent(row.symbol)}&timeframe=M15`}
                      className="flex items-center justify-between rounded-md border border-[#25334a] bg-[#0e1522] px-3 py-2.5 transition-colors hover:border-[#14b8a6]/60 hover:bg-[#172133]"
                    >
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <span className="text-xs font-semibold text-[#e5edf8]">
                            {row.symbol}
                          </span>
                          <Badge
                            variant={getRegimeBadgeVariant(row.regime)}
                            className="px-1.5 py-0 text-[10px]"
                          >
                            {row.regime ?? row.status ?? "UNAVAILABLE"}
                          </Badge>
                        </div>
                        <div className="font-mono-num mt-0.5 text-[10px] text-[#8fa1bb]">
                          Sprd{" "}
                          {typeof row.spread_points === "number"
                            ? `${row.spread_points.toFixed(1)}pt`
                            : "—"}
                          {bias ? ` · EMA ${bias}` : ""}
                          {row.is_stale ? " · STALE" : ""}
                        </div>
                      </div>
                      <div className="text-right">
                        <div className="font-mono-num text-xs font-semibold text-[#e5edf8]">
                          {typeof row.mid === "number"
                            ? formatPrice(row.mid, digits)
                            : "—"}
                        </div>
                        <span className="text-[10px] text-[#14b8a6]">
                          Open Chart ↗
                        </span>
                      </div>
                    </Link>
                  );
                })}
              </div>
            )}
          </CardContent>
        </Card>
      </div>

      {/* Quick Navigation Cards */}
      <div>
        <h2 className="mb-2.5 text-xs font-semibold uppercase tracking-wider text-[#8fa1bb]">
          Quick Navigation
        </h2>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
          {QUICK_LINKS.map((item) => {
            const Icon = item.icon;
            return (
              <Link
                key={item.href}
                href={item.href}
                className="group flex flex-col justify-between rounded-lg border border-[#25334a] bg-[#111827] p-4 transition-colors hover:border-[#14b8a6]/60 hover:bg-[#172133]"
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="flex h-8 w-8 items-center justify-center rounded-md border border-[#25334a] bg-[#0b111c]">
                    <Icon className={cn("h-4 w-4", item.accent)} aria-hidden="true" />
                  </div>
                  <ArrowUpRight
                    className="h-4 w-4 text-[#8fa1bb] transition-transform group-hover:-translate-y-0.5 group-hover:translate-x-0.5 group-hover:text-[#14b8a6]"
                    aria-hidden="true"
                  />
                </div>
                <div className="mt-3">
                  <p className="text-sm font-semibold text-[#e5edf8]">
                    {item.title}
                  </p>
                  <p className="mt-0.5 text-[11px] leading-relaxed text-[#8fa1bb]">
                    {item.description}
                  </p>
                </div>
              </Link>
            );
          })}
        </div>
      </div>

      {/* Bottom Grid: Trade Proposals + Recent EventEnvelope Stream */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <Card className="xl:col-span-6">
          <CardHeader className="flex flex-row items-center justify-between space-y-0">
            <div>
              <CardTitle>Active & Recent Trade Proposals</CardTitle>
              <CardDescription>
                Evaluated strictly through C01_AEGIS before any execution
              </CardDescription>
            </div>
            <Link
              href="/terminal"
              className="text-xs font-medium text-[#14b8a6] hover:underline"
            >
              View in Terminal →
            </Link>
          </CardHeader>
          <CardContent className="p-0">
            {proposalsQuery.isLoading ? (
              <div className="space-y-2 p-4">
                <Skeleton className="h-9 w-full" />
                <Skeleton className="h-9 w-full" />
                <Skeleton className="h-9 w-full" />
              </div>
            ) : (proposalsQuery.data ?? []).length === 0 ? (
              <div className="p-4">
                <EmptyState
                  title={
                    proposalsQuery.isError
                      ? "DISCONNECTED — Proposals unavailable"
                      : "No trade proposals generated"
                  }
                  description="Trigger an ATLAS cycle from the Trading Terminal or AI Command Center to evaluate live setups."
                  className="py-8"
                />
              </div>
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Symbol</TableHead>
                    <TableHead>Side</TableHead>
                    <TableHead className="text-right">Entry</TableHead>
                    <TableHead className="text-right">SL / TP</TableHead>
                    <TableHead className="text-right">R:R</TableHead>
                    <TableHead>AEGIS Status</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {(proposalsQuery.data ?? []).map((p) => {
                    const d = getSymbolDigits(p.symbol);
                    return (
                      <TableRow key={p.proposal_id}>
                        <TableCell className="font-semibold">
                          <Link
                            href={`/terminal?symbol=${encodeURIComponent(p.symbol)}`}
                            className="hover:text-[#14b8a6]"
                          >
                            {p.symbol}
                          </Link>
                        </TableCell>
                        <TableCell>
                          <Badge
                            variant={p.side === "BUY" ? "emerald" : "crimson"}
                          >
                            {p.side}
                          </Badge>
                        </TableCell>
                        <TableCell className="font-mono-num text-right text-xs">
                          {formatPrice(p.proposed_entry, d)}
                        </TableCell>
                        <TableCell className="font-mono-num text-right text-[11px] text-[#8fa1bb]">
                          {formatPrice(p.stop_loss, d)} /{" "}
                          {formatPrice(p.take_profit, d)}
                        </TableCell>
                        <TableCell className="font-mono-num text-right text-xs">
                          {p.planned_rr.toFixed(2)}R
                        </TableCell>
                        <TableCell>
                          <Badge
                            variant={getApprovalBadgeVariant(
                              p.risk_approval_status
                            )}
                          >
                            {p.risk_approval_status}
                          </Badge>
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            )}
          </CardContent>
        </Card>

        <Card className="xl:col-span-6">
          <CardHeader className="flex flex-row items-center justify-between space-y-0">
            <div>
              <CardTitle>Recent EventEnvelope Stream</CardTitle>
              <CardDescription>
                Live WebSocket feed merged with{" "}
                <code className="font-mono text-[#c5d4ea]">/api/v1/health/events</code>
              </CardDescription>
            </div>
            <Link
              href="/health"
              className="text-xs font-medium text-[#14b8a6] hover:underline"
            >
              System Health →
            </Link>
          </CardHeader>
          <CardContent className="p-0">
            {eventsQuery.isLoading && mergedEvents.length === 0 ? (
              <div className="space-y-2 p-4">
                <Skeleton className="h-9 w-full" />
                <Skeleton className="h-9 w-full" />
                <Skeleton className="h-9 w-full" />
              </div>
            ) : mergedEvents.length === 0 ? (
              <div className="p-4">
                <EmptyState
                  title={
                    eventsQuery.isError
                      ? "DISCONNECTED — Event stream unreachable"
                      : "No events recorded yet"
                  }
                  description="Agent heartbeats, workflow runs, signals, and risk decisions will stream here automatically."
                  className="py-8"
                />
              </div>
            ) : (
              <div className="max-h-[340px] divide-y divide-[#25334a]/70 overflow-y-auto">
                {mergedEvents.map((ev) => (
                  <div
                    key={ev.event_id}
                    className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5 text-xs hover:bg-[#172133]/50"
                  >
                    <div className="flex min-w-0 items-center gap-2">
                      <Badge
                        variant={getEventBadgeVariant(ev.event_type, ev.status)}
                        className="font-mono-num shrink-0 text-[10px]"
                      >
                        {ev.event_type}
                      </Badge>
                      <span className="truncate font-medium text-[#e5edf8]">
                        {ev.agent_id ?? "SYSTEM"}
                      </span>
                      {ev.symbol && (
                        <Badge variant="outline" className="px-1.5 py-0 text-[10px]">
                          {ev.symbol}
                        </Badge>
                      )}
                    </div>
                    <div className="font-mono-num flex shrink-0 items-center gap-2 text-[10px] text-[#8fa1bb]">
                      {ev.latency_ms !== null && ev.latency_ms !== undefined && (
                        <span>{Math.round(ev.latency_ms)}ms</span>
                      )}
                      <span>#{ev.sequence_number}</span>
                      <span>
                        {formatUTC(ev.timestamp_utc, { includeDate: false })}
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

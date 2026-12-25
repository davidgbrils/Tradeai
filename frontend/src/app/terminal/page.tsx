"use client";

import * as React from "react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CheckCircle2,
  Lock,
  Play,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import { DataSourceBadge } from "@/components/terminal/DataSourceBadge";
import {
  getApprovalBadgeVariant,
  getRegimeBadgeVariant,
  getSymbolDigits,
  readNumber,
  readString,
} from "@/components/terminal/helpers";
import {
  DEFAULT_OVERLAY_TOGGLES,
  SUPPORTED_SYMBOLS,
  SUPPORTED_TIMEFRAMES,
  type AgentRunDTO,
  type AnalyticsSummaryDTO,
  type CycleSummaryDTO,
  type ICTScannerResponse,
  type MarketSnapshotDTO,
  type OrderInfoDTO,
  type OverlayToggles,
  type RiskStatusDTO,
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
import {
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from "@/components/ui/tabs";
import { ApiError, api, apiRequest } from "@/lib/api";
import type { AccountInfo, Timeframe } from "@/lib/types";
import { cn, formatPct, formatPrice, formatUSD, formatUTC } from "@/lib/utils";
import { useSystemStore } from "@/store/systemStore";

const TradingChart = dynamic(
  () => import("@/components/terminal/TradingChart"),
  {
    ssr: false,
    loading: () => (
      <div className="flex h-[500px] items-center justify-center rounded-lg border border-[#25334a] bg-[#0b111c] text-xs text-[#8fa1bb]">
        Initializing TradingView Lightweight Charts…
      </div>
    ),
  }
);

const OVERLAY_ITEMS: Array<{
  key: keyof OverlayToggles;
  label: string;
  swatch: string;
}> = [
  { key: "ema20", label: "EMA 20", swatch: "#14b8a6" },
  { key: "ema50", label: "EMA 50", swatch: "#3b82f6" },
  { key: "ema200", label: "EMA 200", swatch: "#f59e0b" },
  { key: "fvg", label: "FVG / IFVG", swatch: "#10b981" },
  { key: "orderBlocks", label: "Order Blocks", swatch: "#e11d48" },
  { key: "pdOte", label: "P/D & OTE", swatch: "#0ea5e9" },
  { key: "liquidity", label: "Liquidity", swatch: "#94a3b8" },
  { key: "structure", label: "BOS / CHoCH", swatch: "#f59e0b" },
  { key: "sessions", label: "Sessions", swatch: "#64748b" },
  { key: "entries", label: "Entries", swatch: "#10b981" },
  { key: "priceLines", label: "SL / TP Lines", swatch: "#ef4444" },
];

function isValidTimeframe(tf: string | null): tf is Timeframe {
  if (!tf) return false;
  return SUPPORTED_TIMEFRAMES.includes(tf.toUpperCase() as Timeframe);
}

function TerminalInner() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const queryClient = useQueryClient();
  const storeAccountMode = useSystemStore((s) => s.accountMode);

  const initialSym = searchParams.get("symbol")?.toUpperCase() ?? "EURUSD";
  const initialTfRaw = searchParams.get("timeframe")?.toUpperCase() ?? "M15";

  const [symbol, setSymbol] = React.useState<string>(
    (SUPPORTED_SYMBOLS as readonly string[]).includes(initialSym)
      ? initialSym
      : "EURUSD"
  );
  const [timeframe, setTimeframe] = React.useState<Timeframe>(
    isValidTimeframe(initialTfRaw) ? initialTfRaw : "M15"
  );
  const [toggles, setToggles] = React.useState<OverlayToggles>(
    DEFAULT_OVERLAY_TOGGLES
  );
  const [activeTab, setActiveTab] = React.useState("positions");
  const [cycleResult, setCycleResult] = React.useState<CycleSummaryDTO | null>(
    null
  );
  const [cycleError, setCycleError] = React.useState<string | null>(null);
  const [closeError, setCloseError] = React.useState<string | null>(null);
  const [confirmCloseId, setConfirmCloseId] = React.useState<string | null>(
    null
  );

  const updateSymbolTf = (nextSym: string, nextTf: Timeframe) => {
    setSymbol(nextSym);
    setTimeframe(nextTf);
    router.replace(
      `/terminal?symbol=${encodeURIComponent(nextSym)}&timeframe=${encodeURIComponent(nextTf)}`,
      { scroll: false }
    );
  };

  const toggleOverlay = (key: keyof OverlayToggles) => {
    setToggles((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  // Market & overlays query
  const ictQuery = useQuery({
    queryKey: ["terminal", "ict-smc", symbol, timeframe],
    queryFn: () =>
      apiRequest<ICTScannerResponse>("/scanner/ict-smc", {
        query: { symbol, timeframe, limit: 250 },
      }),
    refetchInterval: 20_000,
  });

  const snapshotQuery = useQuery({
    queryKey: ["terminal", "snapshot", symbol, timeframe],
    queryFn: () =>
      apiRequest<MarketSnapshotDTO>("/market/snapshot", {
        query: { symbol, timeframe },
      }),
    refetchInterval: 15_000,
  });

  const accountsQuery = useQuery({
    queryKey: ["terminal", "accounts"],
    queryFn: () => api.accounts.list(),
    refetchInterval: 15_000,
  });

  const riskStatusQuery = useQuery({
    queryKey: ["terminal", "risk-status"],
    queryFn: () => apiRequest<RiskStatusDTO>("/risk/status"),
    refetchInterval: 15_000,
  });

  const positionsQuery = useQuery({
    queryKey: ["terminal", "positions"],
    queryFn: () => api.trading.positions(),
    refetchInterval: 10_000,
  });

  const ordersQuery = useQuery({
    queryKey: ["terminal", "orders"],
    queryFn: () =>
      apiRequest<OrderInfoDTO[]>("/trading/orders", { query: { limit: 50 } }),
    refetchInterval: 15_000,
  });

  const proposalsQuery = useQuery({
    queryKey: ["terminal", "proposals"],
    queryFn: () => api.trading.proposals(50),
    refetchInterval: 15_000,
  });

  const riskDecisionsQuery = useQuery({
    queryKey: ["terminal", "risk-decisions"],
    queryFn: () => api.risk.decisions(50),
    refetchInterval: 15_000,
  });

  const agentRunsQuery = useQuery({
    queryKey: ["terminal", "agent-runs"],
    queryFn: () =>
      apiRequest<AgentRunDTO[]>("/agents/runs", { query: { limit: 25 } }),
    refetchInterval: 15_000,
  });

  const activeMode =
    riskStatusQuery.data?.account_mode ?? storeAccountMode;

  const analyticsQuery = useQuery({
    queryKey: ["terminal", "analytics-summary", activeMode],
    queryFn: () =>
      apiRequest<AnalyticsSummaryDTO>("/analytics/summary", {
        query: { mode: activeMode },
      }),
    refetchInterval: 30_000,
  });

  const runCycleMutation = useMutation({
    mutationFn: () =>
      apiRequest<CycleSummaryDTO>("/agents/run-cycle", {
        method: "POST",
        body: { symbol, timeframe },
        timeoutMs: 90_000,
      }),
    onMutate: () => {
      setCycleError(null);
    },
    onSuccess: (data) => {
      setCycleResult(data);
      setActiveTab("analysis");
      void queryClient.invalidateQueries({ queryKey: ["terminal"] });
    },
    onError: (err) => {
      if (err instanceof ApiError && (err.status === 401 || err.status === 403)) {
        setCycleError(
          `Authentication required (${err.status}). Configure your local Bearer token in Settings before triggering an ATLAS cycle.`
        );
      } else {
        setCycleError(
          err instanceof Error ? err.message : "Failed to execute ATLAS cycle."
        );
      }
    },
  });

  const closePositionMutation = useMutation({
    mutationFn: (positionId: string) =>
      api.trading.closePosition(positionId, "terminal_operator_close"),
    onMutate: () => {
      setCloseError(null);
    },
    onSuccess: () => {
      setConfirmCloseId(null);
      void queryClient.invalidateQueries({ queryKey: ["terminal", "positions"] });
      void queryClient.invalidateQueries({ queryKey: ["terminal", "accounts"] });
    },
    onError: (err) => {
      if (err instanceof ApiError && (err.status === 401 || err.status === 403)) {
        setCloseError(
          `Authentication required (${err.status}). Set your Bearer token in Settings to close positions.`
        );
      } else {
        setCloseError(
          err instanceof Error ? err.message : "Failed to close position."
        );
      }
    },
  });

  const digits = getSymbolDigits(symbol);
  const candles = ictQuery.data?.candles ?? [];
  const overlays = ictQuery.data?.overlays ?? [];
  const dataSource = ictQuery.data?.data_source ?? snapshotQuery.data?.source ?? null;

  const positions = positionsQuery.data ?? [];
  const orders = ordersQuery.data ?? [];
  const proposals = proposalsQuery.data ?? [];
  const riskDecisions = riskDecisionsQuery.data ?? [];
  const agentRuns = agentRunsQuery.data ?? [];

  const activeAccount: AccountInfo | null = React.useMemo(() => {
    const list = accountsQuery.data ?? [];
    return (
      list.find((a) => a.is_active) ??
      list.find((a) => a.mode === activeMode) ??
      list[0] ??
      null
    );
  }, [accountsQuery.data, activeMode]);

  const floatingPnl = React.useMemo(
    () => positions.reduce((acc, p) => acc + (p.unrealized_pnl || 0), 0),
    [positions]
  );

  const latestProposal = React.useMemo(() => {
    return (
      proposals.find((p) => p.symbol.toUpperCase() === symbol) ??
      proposals[0] ??
      null
    );
  }, [proposals, symbol]);

  const latestDecision = React.useMemo(() => {
    if (!latestProposal) return riskDecisions[0] ?? null;
    return (
      riskDecisions.find((d) => d.proposal_id === latestProposal.proposal_id) ??
      riskDecisions[0] ??
      null
    );
  }, [latestProposal, riskDecisions]);

  const snapshot = snapshotQuery.data ?? null;
  const feat = snapshot?.features as Record<string, unknown> | undefined;
  const ema20Val = readNumber(feat, "ema_20");
  const ema50Val = readNumber(feat, "ema_50");
  const rsi14Val = readNumber(feat, "rsi_14");
  const killZonesRaw = readString(feat, "active_kill_zones");

  const isDisconnected = ictQuery.isError && snapshotQuery.isError;
  const isRefreshing = ictQuery.isFetching || snapshotQuery.isFetching;

  const refreshAll = () => {
    void ictQuery.refetch();
    void snapshotQuery.refetch();
    void positionsQuery.refetch();
    void ordersQuery.refetch();
    void proposalsQuery.refetch();
    void riskDecisionsQuery.refetch();
    void accountsQuery.refetch();
    void agentRunsQuery.refetch();
  };

  return (
    <div className="mx-auto max-w-[1680px] space-y-4">
      {/* Terminal Header Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[#25334a] bg-[#111827] px-3.5 py-2.5">
        <div className="flex flex-wrap items-center gap-3">
          {/* Symbol Selector */}
          <div className="flex items-center gap-1 rounded-md border border-[#25334a] bg-[#0b111c] p-0.5">
            {SUPPORTED_SYMBOLS.map((sym) => (
              <button
                key={sym}
                type="button"
                onClick={() => updateSymbolTf(sym, timeframe)}
                className={cn(
                  "rounded px-2.5 py-1 text-xs font-semibold tracking-wide transition-colors",
                  symbol === sym
                    ? "bg-[#172133] text-[#14b8a6] border border-[#14b8a6]/40"
                    : "border border-transparent text-[#8fa1bb] hover:text-[#e5edf8]"
                )}
              >
                {sym}
              </button>
            ))}
          </div>

          {/* Timeframe Selector */}
          <div className="flex flex-wrap items-center gap-1 rounded-md border border-[#25334a] bg-[#0b111c] p-0.5">
            {SUPPORTED_TIMEFRAMES.map((tf) => (
              <button
                key={tf}
                type="button"
                onClick={() => updateSymbolTf(symbol, tf)}
                className={cn(
                  "font-mono-num rounded px-2 py-1 text-[11px] font-medium transition-colors",
                  timeframe === tf
                    ? "bg-[#172133] text-[#e5edf8] border border-[#334663]"
                    : "border border-transparent text-[#8fa1bb] hover:text-[#e5edf8]"
                )}
              >
                {tf}
              </button>
            ))}
          </div>

          <DataSourceBadge source={dataSource} />
          {snapshot?.is_stale && <Badge variant="amber">STALE DATA</Badge>}
        </div>

        <div className="flex flex-wrap items-center gap-2">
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
            Sync
          </Button>
          <Button
            size="sm"
            onClick={() => runCycleMutation.mutate()}
            disabled={runCycleMutation.isPending}
          >
            <Play className="h-3.5 w-3.5" aria-hidden="true" />
            {runCycleMutation.isPending ? "Running ATLAS…" : "Run ATLAS Cycle"}
          </Button>
        </div>
      </div>

      {/* Overlay Toggles Bar */}
      <div className="flex flex-wrap items-center gap-1.5 rounded-md border border-[#25334a] bg-[#0e1522] px-3 py-2">
        <span className="mr-1 text-[10px] font-semibold uppercase tracking-wider text-[#8fa1bb]">
          Overlays:
        </span>
        {OVERLAY_ITEMS.map((item) => {
          const active = toggles[item.key];
          return (
            <button
              key={item.key}
              type="button"
              onClick={() => toggleOverlay(item.key)}
              aria-pressed={active}
              className={cn(
                "inline-flex items-center gap-1.5 rounded border px-2 py-0.5 text-[11px] font-medium transition-colors",
                active
                  ? "border-[#14b8a6]/45 bg-[#172133] text-[#e5edf8]"
                  : "border-[#25334a] bg-transparent text-[#8fa1bb] hover:text-[#e5edf8]"
              )}
            >
              <span
                className="h-2 w-2 rounded-full"
                style={{
                  backgroundColor: active ? item.swatch : "#334663",
                }}
              />
              {item.label}
            </button>
          );
        })}
      </div>

      {/* ATLAS Cycle Notifications */}
      {cycleError && (
        <Alert variant="warning" title="ATLAS Cycle Not Executed">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span>{cycleError}</span>
            <Link href="/settings" className="underline text-[#e5edf8]">
              Open Settings →
            </Link>
          </div>
        </Alert>
      )}
      {cycleResult && (
        <Alert
          variant={cycleResult.executed ? "success" : "info"}
          title={`ATLAS Cycle ${cycleResult.status ?? "COMPLETED"} (${cycleResult.workflow_run_id ?? "—"})`}
        >
          <div className="font-mono-num flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px]">
            <span>
              Symbol: <strong>{cycleResult.symbol ?? symbol}</strong>{" "}
              {cycleResult.timeframe ?? timeframe}
            </span>
            <span>
              AEGIS Ran: <strong>{cycleResult.aegis_ran ? "YES" : "NO"}</strong>
            </span>
            <span>
              Executed: <strong>{cycleResult.executed ? "YES" : "NO"}</strong>
            </span>
            <span>
              Agents: <strong>{cycleResult.agent_count_executed ?? "—"}</strong>
            </span>
            {typeof cycleResult.latency_ms === "number" && (
              <span>
                Latency: <strong>{Math.round(cycleResult.latency_ms)}ms</strong>
              </span>
            )}
            {cycleResult.rejection_reason && (
              <span className="text-[#fcd34d]">
                Reason: {cycleResult.rejection_reason}
              </span>
            )}
          </div>
        </Alert>
      )}

      {/* Main 12-col Terminal Workspace */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        {/* Left: Chart + Bottom Data Tabs */}
        <div className="min-w-0 space-y-4 xl:col-span-9">
          <TradingChart
            symbol={symbol}
            timeframe={timeframe}
            candles={candles}
            overlays={overlays}
            toggles={toggles}
            positions={positions}
            proposals={proposals}
            dataSource={dataSource}
            height={500}
            loading={ictQuery.isLoading}
            disconnected={isDisconnected}
            errorMessage={
              ictQuery.error instanceof Error ? ictQuery.error.message : null
            }
          />

          {/* Bottom Operational Tabs */}
          <Card>
            <CardContent className="p-4">
              {closeError && (
                <Alert variant="warning" className="mb-3" title="Position Close Error">
                  {closeError}
                </Alert>
              )}
              <Tabs value={activeTab} onValueChange={setActiveTab}>
                <div className="overflow-x-auto pb-1">
                  <TabsList>
                    <TabsTrigger value="positions">
                      Open Positions ({positions.length})
                    </TabsTrigger>
                    <TabsTrigger value="orders">
                      Pending Orders ({orders.length})
                    </TabsTrigger>
                    <TabsTrigger value="proposals">
                      Trade Proposals ({proposals.length})
                    </TabsTrigger>
                    <TabsTrigger value="risk">
                      Risk Decisions ({riskDecisions.length})
                    </TabsTrigger>
                    <TabsTrigger value="analysis">
                      Agent Analysis ({agentRuns.length})
                    </TabsTrigger>
                  </TabsList>
                </div>

                {/* Positions Tab */}
                <TabsContent value="positions">
                  {positionsQuery.isLoading ? (
                    <Skeleton className="h-24 w-full" />
                  ) : positions.length === 0 ? (
                    <EmptyState
                      title={
                        positionsQuery.isError
                          ? "DISCONNECTED — Positions unavailable"
                          : "No open positions"
                      }
                      description="Positions executed after C01_AEGIS approval appear here with live SL/TP protection verification."
                      className="py-6"
                    />
                  ) : (
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Symbol</TableHead>
                          <TableHead>Side</TableHead>
                          <TableHead className="text-right">Vol</TableHead>
                          <TableHead className="text-right">Entry</TableHead>
                          <TableHead className="text-right">Current</TableHead>
                          <TableHead className="text-right">SL / TP</TableHead>
                          <TableHead className="text-right">uPnL</TableHead>
                          <TableHead>Protection</TableHead>
                          <TableHead className="text-right">Action</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {positions.map((pos) => {
                          const d = getSymbolDigits(pos.symbol);
                          const isArmed = confirmCloseId === pos.position_id;
                          return (
                            <TableRow key={pos.position_id}>
                              <TableCell className="font-semibold">
                                {pos.symbol}
                              </TableCell>
                              <TableCell>
                                <Badge
                                  variant={
                                    pos.side === "BUY" ? "emerald" : "crimson"
                                  }
                                >
                                  {pos.side}
                                </Badge>
                              </TableCell>
                              <TableCell className="font-mono-num text-right text-xs">
                                {pos.volume.toFixed(2)}
                              </TableCell>
                              <TableCell className="font-mono-num text-right text-xs">
                                {formatPrice(pos.entry_price, d)}
                              </TableCell>
                              <TableCell className="font-mono-num text-right text-xs">
                                {formatPrice(pos.current_price, d)}
                              </TableCell>
                              <TableCell className="font-mono-num text-right text-[11px] text-[#8fa1bb]">
                                {formatPrice(pos.stop_loss, d)} /{" "}
                                {formatPrice(pos.take_profit, d)}
                              </TableCell>
                              <TableCell
                                className={cn(
                                  "font-mono-num text-right text-xs font-semibold",
                                  pos.unrealized_pnl > 0
                                    ? "text-[#10b981]"
                                    : pos.unrealized_pnl < 0
                                    ? "text-[#ef4444]"
                                    : "text-[#e5edf8]"
                                )}
                              >
                                {formatUSD(pos.unrealized_pnl, { signed: true })}
                              </TableCell>
                              <TableCell>
                                <Badge
                                  variant={
                                    pos.protection_verified
                                      ? "emerald"
                                      : "crimson"
                                  }
                                >
                                  {pos.protection_verified ? "VERIFIED" : "UNVERIFIED"}
                                </Badge>
                              </TableCell>
                              <TableCell className="text-right">
                                {isArmed ? (
                                  <div className="inline-flex items-center gap-1">
                                    <Button
                                      size="sm"
                                      variant="danger"
                                      disabled={closePositionMutation.isPending}
                                      onClick={() =>
                                        closePositionMutation.mutate(
                                          pos.position_id
                                        )
                                      }
                                    >
                                      Confirm
                                    </Button>
                                    <Button
                                      size="sm"
                                      variant="ghost"
                                      onClick={() => setConfirmCloseId(null)}
                                    >
                                      Cancel
                                    </Button>
                                  </div>
                                ) : (
                                  <Button
                                    size="sm"
                                    variant="outline"
                                    onClick={() =>
                                      setConfirmCloseId(pos.position_id)
                                    }
                                  >
                                    Close
                                  </Button>
                                )}
                              </TableCell>
                            </TableRow>
                          );
                        })}
                      </TableBody>
                    </Table>
                  )}
                </TabsContent>

                {/* Orders Tab */}
                <TabsContent value="orders">
                  {ordersQuery.isLoading ? (
                    <Skeleton className="h-24 w-full" />
                  ) : orders.length === 0 ? (
                    <EmptyState
                      title={
                        ordersQuery.isError
                          ? "DISCONNECTED — Orders unavailable"
                          : "No orders recorded"
                      }
                      description="Pending and executed orders persisted in SQLite will appear here."
                      className="py-6"
                    />
                  ) : (
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Order ID</TableHead>
                          <TableHead>Symbol</TableHead>
                          <TableHead>Side / Type</TableHead>
                          <TableHead className="text-right">Req / Fill</TableHead>
                          <TableHead className="text-right">Price</TableHead>
                          <TableHead className="text-right">SL / TP</TableHead>
                          <TableHead>Status</TableHead>
                          <TableHead>Submitted</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {orders.map((ord) => {
                          const d = getSymbolDigits(ord.symbol);
                          return (
                            <TableRow key={ord.order_id}>
                              <TableCell className="font-mono-num text-[11px] text-[#8fa1bb]">
                                {ord.order_id.slice(0, 12)}
                              </TableCell>
                              <TableCell className="font-semibold">
                                {ord.symbol}
                              </TableCell>
                              <TableCell>
                                <Badge
                                  variant={
                                    ord.side === "BUY" ? "emerald" : "crimson"
                                  }
                                >
                                  {ord.side} {ord.order_type}
                                </Badge>
                              </TableCell>
                              <TableCell className="font-mono-num text-right text-xs">
                                {ord.requested_volume.toFixed(2)} /{" "}
                                {ord.filled_volume.toFixed(2)}
                              </TableCell>
                              <TableCell className="font-mono-num text-right text-xs">
                                {formatPrice(
                                  ord.filled_price ?? ord.requested_price,
                                  d
                                )}
                              </TableCell>
                              <TableCell className="font-mono-num text-right text-[11px] text-[#8fa1bb]">
                                {formatPrice(ord.stop_loss, d)} /{" "}
                                {formatPrice(ord.take_profit, d)}
                              </TableCell>
                              <TableCell>
                                <Badge variant={getApprovalBadgeVariant(ord.status)}>
                                  {ord.status}
                                </Badge>
                              </TableCell>
                              <TableCell className="font-mono-num text-[11px] text-[#8fa1bb]">
                                {formatUTC(ord.submitted_at, {
                                  includeDate: false,
                                })}
                              </TableCell>
                            </TableRow>
                          );
                        })}
                      </TableBody>
                    </Table>
                  )}
                </TabsContent>

                {/* Proposals Tab */}
                <TabsContent value="proposals">
                  {proposalsQuery.isLoading ? (
                    <Skeleton className="h-24 w-full" />
                  ) : proposals.length === 0 ? (
                    <EmptyState
                      title={
                        proposalsQuery.isError
                          ? "DISCONNECTED — Proposals unavailable"
                          : "No trade proposals yet"
                      }
                      description="Run an ATLAS cycle to evaluate current market structure through strategy & AEGIS risk gates."
                      className="py-6"
                    />
                  ) : (
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Symbol</TableHead>
                          <TableHead>Strategy</TableHead>
                          <TableHead>Side</TableHead>
                          <TableHead className="text-right">Entry</TableHead>
                          <TableHead className="text-right">SL / TP</TableHead>
                          <TableHead className="text-right">Planned R:R</TableHead>
                          <TableHead>Evidence</TableHead>
                          <TableHead>Status</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {proposals.map((prop) => {
                          const d = getSymbolDigits(prop.symbol);
                          return (
                            <TableRow key={prop.proposal_id}>
                              <TableCell className="font-semibold">
                                {prop.symbol}
                              </TableCell>
                              <TableCell className="text-xs text-[#8fa1bb]">
                                {prop.strategy_id}
                              </TableCell>
                              <TableCell>
                                <Badge
                                  variant={
                                    prop.side === "BUY" ? "emerald" : "crimson"
                                  }
                                >
                                  {prop.side}
                                </Badge>
                              </TableCell>
                              <TableCell className="font-mono-num text-right text-xs">
                                {formatPrice(prop.proposed_entry, d)}
                              </TableCell>
                              <TableCell className="font-mono-num text-right text-[11px] text-[#8fa1bb]">
                                {formatPrice(prop.stop_loss, d)} /{" "}
                                {formatPrice(prop.take_profit, d)}
                              </TableCell>
                              <TableCell className="font-mono-num text-right text-xs">
                                {prop.planned_rr.toFixed(2)}R
                              </TableCell>
                              <TableCell className="font-mono-num text-xs text-[#8fa1bb]">
                                {prop.evidence.length} item(s)
                              </TableCell>
                              <TableCell>
                                <Badge
                                  variant={getApprovalBadgeVariant(
                                    prop.risk_approval_status
                                  )}
                                >
                                  {prop.risk_approval_status}
                                </Badge>
                              </TableCell>
                            </TableRow>
                          );
                        })}
                      </TableBody>
                    </Table>
                  )}
                </TabsContent>

                {/* Risk Decisions (AEGIS) Tab */}
                <TabsContent value="risk">
                  {riskDecisionsQuery.isLoading ? (
                    <Skeleton className="h-24 w-full" />
                  ) : riskDecisions.length === 0 ? (
                    <EmptyState
                      title={
                        riskDecisionsQuery.isError
                          ? "DISCONNECTED — AEGIS decisions unavailable"
                          : "No AEGIS risk decisions logged"
                      }
                      description="Every trade proposal produces an audited deterministic risk evaluation from C01_AEGIS."
                      className="py-6"
                    />
                  ) : (
                    <div className="space-y-2.5">
                      {riskDecisions.slice(0, 15).map((dec) => (
                        <div
                          key={dec.decision_id}
                          className="rounded-md border border-[#25334a] bg-[#0e1522] p-3 text-xs"
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="flex flex-wrap items-center gap-2">
                              <Badge
                                variant={dec.approved ? "emerald" : "crimson"}
                              >
                                {dec.approved ? "APPROVED" : "REJECTED"}
                              </Badge>
                              <span className="font-mono-num font-medium text-[#e5edf8]">
                                {dec.proposal_id}
                              </span>
                              <Badge variant="outline">{dec.decided_by}</Badge>
                              <Badge variant="outline">{dec.account_mode}</Badge>
                            </div>
                            <div className="font-mono-num flex flex-wrap items-center gap-3 text-[11px] text-[#8fa1bb]">
                              <span>Vol: {dec.approved_volume.toFixed(2)}</span>
                              <span>
                                Risk: {formatUSD(dec.estimated_risk_usd)} (
                                {formatPct(dec.estimated_risk_pct, { decimals: 2 })}
                                )
                              </span>
                              {dec.net_rr !== null &&
                                dec.net_rr !== undefined && (
                                  <span>Net R:R: {dec.net_rr.toFixed(2)}R</span>
                                )}
                              <span>
                                {formatUTC(dec.decided_at, {
                                  includeDate: false,
                                })}
                              </span>
                            </div>
                          </div>
                          {dec.rejection_codes.length > 0 && (
                            <div className="mt-2 flex flex-wrap gap-1.5">
                              {dec.rejection_codes.map((code) => (
                                <Badge
                                  key={code}
                                  variant="crimson"
                                  className="font-mono-num text-[10px]"
                                >
                                  {code}
                                </Badge>
                              ))}
                            </div>
                          )}
                          {dec.checks.length > 0 && (
                            <div className="mt-2 grid grid-cols-1 gap-1.5 sm:grid-cols-2 lg:grid-cols-3">
                              {dec.checks.map((chk) => (
                                <div
                                  key={`${dec.decision_id}-${chk.check_name}`}
                                  className="flex items-start gap-1.5 rounded border border-[#25334a]/70 bg-[#111827] px-2 py-1.5 text-[10px]"
                                >
                                  {chk.passed ? (
                                    <CheckCircle2 className="mt-0.5 h-3 w-3 shrink-0 text-[#10b981]" />
                                  ) : (
                                    <XCircle className="mt-0.5 h-3 w-3 shrink-0 text-[#ef4444]" />
                                  )}
                                  <div className="min-w-0">
                                    <div className="font-mono-num font-semibold text-[#e5edf8]">
                                      {chk.check_name}
                                    </div>
                                    <div className="text-[#8fa1bb] truncate">
                                      {chk.reason}
                                    </div>
                                  </div>
                                </div>
                              ))}
                            </div>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </TabsContent>

                {/* Agent Analysis Tab */}
                <TabsContent value="analysis">
                  {agentRunsQuery.isLoading ? (
                    <Skeleton className="h-24 w-full" />
                  ) : agentRuns.length === 0 ? (
                    <EmptyState
                      title={
                        agentRunsQuery.isError
                          ? "DISCONNECTED — Agent run history unavailable"
                          : "No agent runs recorded yet"
                      }
                      description="Click Run ATLAS Cycle in the toolbar above to execute a multi-agent evaluation pipeline."
                      className="py-6"
                    />
                  ) : (
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Agent</TableHead>
                          <TableHead>Status</TableHead>
                          <TableHead>Transition</TableHead>
                          <TableHead className="text-right">Latency</TableHead>
                          <TableHead>Summary</TableHead>
                          <TableHead>Started</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {agentRuns.map((run) => (
                          <TableRow key={run.run_id}>
                            <TableCell className="font-mono-num font-semibold text-[#14b8a6]">
                              {run.agent_id}
                            </TableCell>
                            <TableCell>
                              <Badge variant={getApprovalBadgeVariant(run.status)}>
                                {run.status}
                              </Badge>
                            </TableCell>
                            <TableCell className="font-mono-num text-[11px] text-[#8fa1bb]">
                              {run.state_before ?? "—"} → {run.state_after ?? "—"}
                            </TableCell>
                            <TableCell className="font-mono-num text-right text-xs">
                              {typeof run.latency_ms === "number"
                                ? `${Math.round(run.latency_ms)}ms`
                                : "—"}
                            </TableCell>
                            <TableCell className="max-w-xs truncate text-xs text-[#8fa1bb]">
                              {run.summary ?? "—"}
                            </TableCell>
                            <TableCell className="font-mono-num text-[11px] text-[#8fa1bb]">
                              {formatUTC(run.started_at, { includeDate: false })}
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  )}
                </TabsContent>
              </Tabs>
            </CardContent>
          </Card>
        </div>

        {/* Right Sidebar: Account Summary, Market Snapshot, Latest Proposal/Risk */}
        <div className="space-y-4 xl:col-span-3">
          {/* Account Summary */}
          <Card>
            <CardHeader className="pb-3">
              <div className="flex items-center justify-between gap-2">
                <CardTitle>Account Summary</CardTitle>
                <div className="flex items-center gap-1.5">
                  <Badge variant="blue">{activeMode}</Badge>
                  {(activeAccount?.is_locked ||
                    activeMode === "CENT" ||
                    activeMode === "STANDARD") && (
                    <Badge variant="amber">
                      <Lock className="h-2.5 w-2.5" />
                      LOCK
                    </Badge>
                  )}
                </div>
              </div>
              <CardDescription>
                {activeAccount?.label ?? "Backend account state"}
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-2.5 p-4 text-xs">
              <div className="flex items-center justify-between">
                <span className="text-[#8fa1bb]">Balance</span>
                <span className="font-mono-num font-semibold text-[#e5edf8]">
                  {activeAccount ? formatUSD(activeAccount.balance) : "—"}
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-[#8fa1bb]">Equity</span>
                <span className="font-mono-num font-semibold text-[#e5edf8]">
                  {activeAccount ? formatUSD(activeAccount.equity) : "—"}
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-[#8fa1bb]">Free Margin</span>
                <span className="font-mono-num text-[#e5edf8]">
                  {activeAccount ? formatUSD(activeAccount.free_margin) : "—"}
                </span>
              </div>
              <div className="flex items-center justify-between border-t border-[#25334a]/70 pt-2">
                <span className="text-[#8fa1bb]">Floating PnL</span>
                <span
                  className={cn(
                    "font-mono-num font-semibold",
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
              <div className="flex items-center justify-between">
                <span className="text-[#8fa1bb]">Realized PnL</span>
                <span
                  className={cn(
                    "font-mono-num font-semibold",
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
                    ? formatUSD(analyticsQuery.data.net_profit_usd, {
                        signed: true,
                      })
                    : "—"}
                </span>
              </div>
            </CardContent>
          </Card>

          {/* Market Snapshot */}
          <Card>
            <CardHeader className="pb-3">
              <div className="flex items-center justify-between gap-2">
                <CardTitle>Market Snapshot</CardTitle>
                <Badge variant={getRegimeBadgeVariant(snapshot?.regime)}>
                  {snapshot?.regime ?? "—"}
                </Badge>
              </div>
              <CardDescription>
                {symbol} {timeframe} causal snapshot
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-2 p-4 text-xs">
              <div className="flex items-center justify-between">
                <span className="text-[#8fa1bb]">Bid / Ask</span>
                <span className="font-mono-num text-[#e5edf8]">
                  {snapshot
                    ? `${formatPrice(snapshot.bid, digits)} / ${formatPrice(snapshot.ask, digits)}`
                    : "—"}
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-[#8fa1bb]">Spread</span>
                <span className="font-mono-num text-[#e5edf8]">
                  {snapshot ? `${snapshot.spread_points.toFixed(1)} pt` : "—"}
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-[#8fa1bb]">ATR (14)</span>
                <span className="font-mono-num text-[#e5edf8]">
                  {snapshot?.atr !== null && snapshot?.atr !== undefined
                    ? formatPrice(snapshot.atr, digits + 1)
                    : "—"}
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-[#8fa1bb]">EMA 20 / 50</span>
                <span className="font-mono-num text-[#e5edf8]">
                  {ema20Val !== null ? formatPrice(ema20Val, digits) : "—"} /{" "}
                  {ema50Val !== null ? formatPrice(ema50Val, digits) : "—"}
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-[#8fa1bb]">RSI (14)</span>
                <span className="font-mono-num text-[#e5edf8]">
                  {rsi14Val !== null ? rsi14Val.toFixed(1) : "—"}
                </span>
              </div>
              <div className="flex items-center justify-between border-t border-[#25334a]/70 pt-2">
                <span className="text-[#8fa1bb]">Volatility</span>
                <Badge variant={snapshot?.volatility_state === "HIGH" || snapshot?.volatility_state === "EXTREME" ? "amber" : "outline"}>
                  {snapshot?.volatility_state ?? "—"}
                </Badge>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-[#8fa1bb]">Session</span>
                <Badge variant="teal">
                  {snapshot?.session?.name ?? "—"}
                </Badge>
              </div>
              <div className="flex items-center justify-between gap-2">
                <span className="text-[#8fa1bb]">Kill Zone</span>
                <span className="font-mono-num text-right text-[11px] text-[#e5edf8]">
                  {killZonesRaw || "NONE"}
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-[#8fa1bb]">Freshness</span>
                <Badge variant={snapshot ? (snapshot.is_stale ? "amber" : "emerald") : "outline"}>
                  {snapshot ? (snapshot.is_stale ? "STALE" : "FRESH") : "—"}
                </Badge>
              </div>
            </CardContent>
          </Card>

          {/* Latest Proposal & AEGIS Decision Breakdown */}
          <Card>
            <CardHeader className="pb-3">
              <div className="flex items-center justify-between gap-2">
                <CardTitle>Latest Proposal & AEGIS</CardTitle>
                {latestDecision?.approved ? (
                  <ShieldCheck className="h-4 w-4 text-[#10b981]" />
                ) : (
                  <ShieldAlert className="h-4 w-4 text-[#f59e0b]" />
                )}
              </div>
              <CardDescription>
                Deterministic risk-gate breakdown
              </CardDescription>
            </CardHeader>
            <CardContent className="p-4 text-xs">
              {!latestProposal ? (
                <p className="text-[#8fa1bb]">
                  No proposals available. Run an ATLAS cycle to inspect setup
                  evidence and C01_AEGIS evaluation.
                </p>
              ) : (
                <div className="space-y-3">
                  <div className="flex items-center justify-between">
                    <span className="font-semibold text-[#e5edf8]">
                      {latestProposal.symbol}{" "}
                      <Badge
                        variant={
                          latestProposal.side === "BUY" ? "emerald" : "crimson"
                        }
                        className="ml-1"
                      >
                        {latestProposal.side}
                      </Badge>
                    </span>
                    <Badge
                      variant={getApprovalBadgeVariant(
                        latestProposal.risk_approval_status
                      )}
                    >
                      {latestProposal.risk_approval_status}
                    </Badge>
                  </div>
                  <div className="grid grid-cols-2 gap-2 rounded-md border border-[#25334a] bg-[#0e1522] p-2.5 font-mono-num text-[11px]">
                    <div>
                      <span className="block text-[#8fa1bb]">Entry</span>
                      <span className="text-[#e5edf8]">
                        {formatPrice(
                          latestProposal.proposed_entry,
                          getSymbolDigits(latestProposal.symbol)
                        )}
                      </span>
                    </div>
                    <div>
                      <span className="block text-[#8fa1bb]">Planned R:R</span>
                      <span className="text-[#14b8a6]">
                        {latestProposal.planned_rr.toFixed(2)}R
                      </span>
                    </div>
                    <div>
                      <span className="block text-[#8fa1bb]">Stop Loss</span>
                      <span className="text-[#ef4444]">
                        {formatPrice(
                          latestProposal.stop_loss,
                          getSymbolDigits(latestProposal.symbol)
                        )}
                      </span>
                    </div>
                    <div>
                      <span className="block text-[#8fa1bb]">Take Profit</span>
                      <span className="text-[#10b981]">
                        {formatPrice(
                          latestProposal.take_profit,
                          getSymbolDigits(latestProposal.symbol)
                        )}
                      </span>
                    </div>
                  </div>
                  {latestDecision && (
                    <div className="space-y-1.5 border-t border-[#25334a]/70 pt-2">
                      <div className="flex items-center justify-between">
                        <span className="text-[#8fa1bb]">AEGIS Decision</span>
                        <Badge
                          variant={
                            latestDecision.approved ? "emerald" : "crimson"
                          }
                        >
                          {latestDecision.approved ? "APPROVED" : "REJECTED"}
                        </Badge>
                      </div>
                      <div className="flex items-center justify-between font-mono-num text-[11px]">
                        <span className="text-[#8fa1bb]">Sized Volume</span>
                        <span>{latestDecision.approved_volume.toFixed(2)} lot</span>
                      </div>
                      <div className="flex items-center justify-between font-mono-num text-[11px]">
                        <span className="text-[#8fa1bb]">Est. Risk</span>
                        <span>
                          {formatUSD(latestDecision.estimated_risk_usd)} (
                          {formatPct(latestDecision.estimated_risk_pct, {
                            decimals: 2,
                          })}
                          )
                        </span>
                      </div>
                      {latestDecision.rejection_codes.length > 0 && (
                        <div className="flex flex-wrap gap-1 pt-1">
                          {latestDecision.rejection_codes.map((code) => (
                            <Badge
                              key={code}
                              variant="crimson"
                              className="font-mono-num text-[10px]"
                            >
                              {code}
                            </Badge>
                          ))}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              )}
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  );
}

export default function TradingTerminalPage() {
  return (
    <React.Suspense
      fallback={
        <div className="mx-auto max-w-[1680px] space-y-4">
          <Skeleton className="h-12 w-full" />
          <Skeleton className="h-[500px] w-full" />
        </div>
      }
    >
      <TerminalInner />
    </React.Suspense>
  );
}

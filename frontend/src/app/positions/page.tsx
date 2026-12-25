"use client";

import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  KeyRound,
  Layers,
  ListOrdered,
  ReceiptText,
  RefreshCw,
  Search,
  ShieldAlert,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import { ApiError, apiRequest } from "@/lib/api";
import type { PositionInfo } from "@/lib/types";
import { cn, formatPrice, formatUSD, formatUTC } from "@/lib/utils";
import { useSystemStore } from "@/store/systemStore";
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
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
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
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

interface OrderRecord {
  order_id: string;
  order_request_id: string;
  proposal_id: string;
  risk_decision_id: string;
  account_id: string;
  account_mode: string;
  broker_ticket: string | null;
  symbol: string;
  side: string;
  order_type: string;
  requested_volume: number;
  filled_volume: number;
  requested_price: number | null;
  filled_price: number | null;
  stop_loss: number | null;
  take_profit: number | null;
  slippage_points: number | null;
  commission_usd: number;
  status: string;
  protection_verified: boolean;
  error_code: string | null;
  error_message: string | null;
  submitted_at: string | null;
  executed_at: string | null;
}

interface DealRecord {
  deal_id: string;
  order_id: string;
  position_id: string | null;
  account_id: string;
  account_mode: string;
  broker_deal_ticket: string | null;
  symbol: string;
  side: string;
  entry_type: string;
  volume: number;
  price: number;
  commission: number;
  swap: number;
  profit: number;
  executed_at: string | null;
}

interface RiskStatusBrief {
  account_mode: string;
  open_positions_count: number;
  profile?: {
    max_simultaneous_positions?: number;
  };
}

type PositionWithMagic = PositionInfo & { magic_number?: number };

const ORDER_STATUS_VARIANT: Record<string, BadgeVariant> = {
  FILLED: "emerald",
  SIMULATED: "teal",
  SUBMITTED: "blue",
  PARTIAL: "amber",
  REJECTED: "crimson",
  CANCELLED: "outline",
};

function priceDigits(symbol: string): number {
  const s = symbol.toUpperCase();
  if (s.includes("JPY")) return 3;
  if (s.includes("XAU") || s.includes("XAG")) return 2;
  return 5;
}

function errorMessage(err: unknown): string {
  if (err instanceof ApiError) return err.message;
  if (err instanceof Error) return err.message;
  return "Unexpected error";
}

function isAuthError(err: unknown): boolean {
  return err instanceof ApiError && err.status === 401;
}

export default function PositionsPage() {
  const queryClient = useQueryClient();
  const apiToken = useSystemStore((s) => s.apiToken);
  const setApiToken = useSystemStore((s) => s.setApiToken);

  const [showTokenBar, setShowTokenBar] = React.useState(false);
  const [tokenDraft, setTokenDraft] = React.useState("");

  const [orderStatusFilter, setOrderStatusFilter] = React.useState("ALL");
  const [orderSearch, setOrderSearch] = React.useState("");
  const [dealTypeFilter, setDealTypeFilter] = React.useState("ALL");
  const [dealSearch, setDealSearch] = React.useState("");

  const [closeTarget, setCloseTarget] = React.useState<PositionWithMagic | null>(null);
  const [closeReason, setCloseReason] = React.useState("operator_close");
  const [actionMessage, setActionMessage] = React.useState<{
    variant: "success" | "danger";
    text: string;
  } | null>(null);

  const positionsQuery = useQuery({
    queryKey: ["trading", "positions"],
    queryFn: () => apiRequest<PositionWithMagic[]>("/trading/positions"),
    refetchInterval: 5_000,
  });

  const ordersQuery = useQuery({
    queryKey: ["trading", "orders"],
    queryFn: () => apiRequest<OrderRecord[]>("/trading/orders", { query: { limit: 100 } }),
    refetchInterval: 10_000,
  });

  const dealsQuery = useQuery({
    queryKey: ["trading", "deals"],
    queryFn: () => apiRequest<DealRecord[]>("/trading/deals", { query: { limit: 200 } }),
    refetchInterval: 10_000,
  });

  const riskStatusQuery = useQuery({
    queryKey: ["risk", "status"],
    queryFn: () => apiRequest<RiskStatusBrief>("/risk/status"),
    refetchInterval: 15_000,
  });

  const closeMutation = useMutation({
    mutationFn: ({ positionId, reason }: { positionId: string; reason: string }) =>
      apiRequest<{ ok: boolean; position_id: string }>(`/trading/positions/${encodeURIComponent(positionId)}/close`, {
        method: "POST",
        body: { reason },
      }),
    onSuccess: (res) => {
      setActionMessage({
        variant: "success",
        text: `Close command sent for position ${res.position_id}.`,
      });
      setCloseTarget(null);
      void queryClient.invalidateQueries({ queryKey: ["trading", "positions"] });
      void queryClient.invalidateQueries({ queryKey: ["trading", "orders"] });
      void queryClient.invalidateQueries({ queryKey: ["trading", "deals"] });
    },
    onError: (err) => {
      if (isAuthError(err)) setShowTokenBar(true);
      setActionMessage({
        variant: "danger",
        text: isAuthError(err)
          ? "Authorization required (401): enter your operator API token above to close positions."
          : errorMessage(err),
      });
      setCloseTarget(null);
    },
  });

  const positions = positionsQuery.data ?? [];
  const orders = ordersQuery.data ?? [];
  const deals = dealsQuery.data ?? [];

  const verifiedCount = positions.filter((p) => p.protection_verified).length;
  const missingCount = positions.length - verifiedCount;
  const floatingPnl = positions.reduce((acc, p) => acc + (p.unrealized_pnl || 0), 0);
  const netCosts = positions.reduce((acc, p) => acc + (p.swap || 0) + (p.commission || 0), 0);
  const totalVolume = positions.reduce((acc, p) => acc + (p.volume || 0), 0);

  const filteredOrders = React.useMemo(() => {
    const q = orderSearch.trim().toLowerCase();
    return orders.filter((o) => {
      if (orderStatusFilter !== "ALL" && o.status !== orderStatusFilter) return false;
      if (!q) return true;
      return (
        o.symbol.toLowerCase().includes(q) ||
        o.order_id.toLowerCase().includes(q) ||
        (o.broker_ticket ?? "").toLowerCase().includes(q) ||
        o.proposal_id.toLowerCase().includes(q)
      );
    });
  }, [orders, orderStatusFilter, orderSearch]);

  const filteredDeals = React.useMemo(() => {
    const q = dealSearch.trim().toLowerCase();
    return deals.filter((d) => {
      if (dealTypeFilter !== "ALL" && d.entry_type !== dealTypeFilter) return false;
      if (!q) return true;
      return (
        d.symbol.toLowerCase().includes(q) ||
        d.deal_id.toLowerCase().includes(q) ||
        (d.position_id ?? "").toLowerCase().includes(q) ||
        (d.broker_deal_ticket ?? "").toLowerCase().includes(q)
      );
    });
  }, [deals, dealTypeFilter, dealSearch]);

  const handleRefreshAll = () => {
    void positionsQuery.refetch();
    void ordersQuery.refetch();
    void dealsQuery.refetch();
    void riskStatusQuery.refetch();
  };

  const handleSaveToken = (e: React.FormEvent) => {
    e.preventDefault();
    setApiToken(tokenDraft.trim() || null);
    setTokenDraft("");
    setShowTokenBar(false);
  };

  return (
    <div className="space-y-6 p-4 sm:p-6">
      {/* Header */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="text-lg font-semibold tracking-tight text-[#e5edf8]">
              Position Manager — D02 RADAR · D03 GUARD · D04 SYNC
            </h2>
            {missingCount > 0 ? (
              <Badge variant="crimson">
                <ShieldAlert className="h-3 w-3" aria-hidden="true" />
                {missingCount} UNPROTECTED
              </Badge>
            ) : (
              <Badge variant="teal">
                <ShieldCheck className="h-3 w-3" aria-hidden="true" />
                PROTECTION OK
              </Badge>
            )}
          </div>
          <p className="mt-1 text-xs text-[#8fa1bb]">
            Real-time open positions, SL/TP protection verification, order execution ledger, and closed deal history.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => setShowTokenBar((v) => !v)}
          >
            <KeyRound className="h-3.5 w-3.5" aria-hidden="true" />
            {apiToken ? "API Token Set" : "Set API Token"}
          </Button>
          <Button variant="secondary" size="sm" onClick={handleRefreshAll}>
            <RefreshCw
              className={cn(
                "h-3.5 w-3.5",
                (positionsQuery.isFetching || ordersQuery.isFetching || dealsQuery.isFetching) &&
                  "animate-spin"
              )}
              aria-hidden="true"
            />
            Refresh
          </Button>
        </div>
      </div>

      {/* Inline Token Bar */}
      {showTokenBar && (
        <Card className="border-[#14b8a6]/35 bg-[#0e1522]">
          <CardContent className="flex flex-col gap-3 p-4 sm:flex-row sm:items-center">
            <div className="min-w-0 flex-1 text-xs text-[#8fa1bb]">
              <span className="font-semibold text-[#e5edf8]">Operator Bearer Token</span> — required to close open positions via <code className="font-mono-num text-[#e5edf8]">POST /trading/positions/:id/close</code>.
            </div>
            <form onSubmit={handleSaveToken} className="flex items-center gap-2">
              <Input
                type="password"
                placeholder={apiToken ? "Replace saved token..." : "Enter NEXUS_API_TOKEN"}
                value={tokenDraft}
                onChange={(e) => setTokenDraft(e.target.value)}
                className="w-56 font-mono-num text-xs"
              />
              <Button type="submit" size="sm">Save</Button>
              {apiToken && (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => {
                    setApiToken(null);
                    setShowTokenBar(false);
                  }}
                >
                  Clear
                </Button>
              )}
            </form>
          </CardContent>
        </Card>
      )}

      {/* Magic-Number Isolation Policy */}
      <Alert variant="info" title="Magic-Number Isolation (D04 SYNC Ownership Policy)">
        NEXUS exclusively tracks and manages orders tagged with its own magic number (default{" "}
        <span className="font-mono-num font-semibold text-[#e5edf8]">20261225</span>).{" "}
        <strong>Manual positions and orders opened by other EAs are NEVER modified or closed.</strong>
      </Alert>

      {actionMessage && (
        <Alert variant={actionMessage.variant}>{actionMessage.text}</Alert>
      )}

      {/* KPI Strip */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <Card>
          <CardContent className="p-4">
            <div className="text-[11px] uppercase tracking-wider text-[#8fa1bb]">
              Open Positions
            </div>
            {positionsQuery.isLoading ? (
              <Skeleton className="mt-2 h-7 w-24" />
            ) : (
              <div className="mt-2 font-mono-num text-xl font-bold text-[#e5edf8]">
                {positions.length}
                <span className="ml-1 text-sm font-normal text-[#8fa1bb]">
                  / {riskStatusQuery.data?.profile?.max_simultaneous_positions ?? 1} max
                </span>
              </div>
            )}
            <p className="mt-1 text-[11px] text-[#8fa1bb]">
              Active mode: {riskStatusQuery.data?.account_mode ?? "—"}
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="p-4">
            <div className="text-[11px] uppercase tracking-wider text-[#8fa1bb]">
              SL/TP Protection (D03 GUARD)
            </div>
            {positionsQuery.isLoading ? (
              <Skeleton className="mt-2 h-7 w-28" />
            ) : (
              <div className="mt-2 flex items-center gap-2 font-mono-num text-xl font-bold">
                <span className="text-[#6ee7b7]">{verifiedCount}</span>
                <span className="text-sm font-normal text-[#8fa1bb]">VERIFIED</span>
                <span className="text-[#25334a]">/</span>
                <span className={missingCount > 0 ? "text-[#fca5a5]" : "text-[#8fa1bb]"}>
                  {missingCount}
                </span>
                <span className="text-sm font-normal text-[#8fa1bb]">MISSING</span>
              </div>
            )}
            <p className="mt-1 text-[11px] text-[#8fa1bb]">
              Verified broker-side stop-loss & take-profit
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="p-4">
            <div className="text-[11px] uppercase tracking-wider text-[#8fa1bb]">
              Floating Unrealized PnL
            </div>
            {positionsQuery.isLoading ? (
              <Skeleton className="mt-2 h-7 w-28" />
            ) : (
              <div
                className={cn(
                  "mt-2 font-mono-num text-xl font-bold",
                  floatingPnl > 0
                    ? "text-[#6ee7b7]"
                    : floatingPnl < 0
                      ? "text-[#fca5a5]"
                      : "text-[#e5edf8]"
                )}
              >
                {positions.length === 0 ? "—" : formatUSD(floatingPnl, { signed: true })}
              </div>
            )}
            <p className="mt-1 font-mono-num text-[11px] text-[#8fa1bb]">
              Swap + Comm: {positions.length === 0 ? "—" : formatUSD(netCosts, { signed: true })}
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="p-4">
            <div className="text-[11px] uppercase tracking-wider text-[#8fa1bb]">
              Open Volume & Ledger
            </div>
            {positionsQuery.isLoading ? (
              <Skeleton className="mt-2 h-7 w-24" />
            ) : (
              <div className="mt-2 font-mono-num text-xl font-bold text-[#e5edf8]">
                {totalVolume.toFixed(2)} <span className="text-sm font-normal text-[#8fa1bb]">lots</span>
              </div>
            )}
            <p className="mt-1 font-mono-num text-[11px] text-[#8fa1bb]">
              Orders: {orders.length} · Deals: {deals.length}
            </p>
          </CardContent>
        </Card>
      </div>

      {/* Main Tabs: Open Positions | Orders | Deals */}
      <Tabs defaultValue="positions">
        <TabsList>
          <TabsTrigger value="positions" className="gap-1.5">
            <Layers className="h-3.5 w-3.5" aria-hidden="true" />
            Open Positions ({positions.length})
          </TabsTrigger>
          <TabsTrigger value="orders" className="gap-1.5">
            <ListOrdered className="h-3.5 w-3.5" aria-hidden="true" />
            Orders ({orders.length})
          </TabsTrigger>
          <TabsTrigger value="deals" className="gap-1.5">
            <ReceiptText className="h-3.5 w-3.5" aria-hidden="true" />
            Deals ({deals.length})
          </TabsTrigger>
        </TabsList>

        {/* TAB 1: Open Positions */}
        <TabsContent value="positions">
          <Card>
            <CardHeader>
              <CardTitle>Active Broker & Simulated Positions</CardTitle>
              <CardDescription>
                Polled every 5s from <code className="font-mono-num">/api/v1/trading/positions</code>. Manual positions are strictly ignored.
              </CardDescription>
            </CardHeader>
            <CardContent className="p-0">
              {positionsQuery.isLoading ? (
                <div className="space-y-2 p-5">
                  {Array.from({ length: 3 }).map((_, i) => (
                    <Skeleton key={i} className="h-10 w-full" />
                  ))}
                </div>
              ) : positionsQuery.isError ? (
                <div className="p-5">
                  <Alert variant="danger" title="Failed to load open positions">
                    {errorMessage(positionsQuery.error)}
                  </Alert>
                </div>
              ) : positions.length === 0 ? (
                <div className="p-5">
                  <EmptyState
                    icon={Layers}
                    title="No open positions"
                    description="Active NEXUS-owned positions tracked by D02 RADAR and verified by D03 GUARD will appear here in real time."
                  />
                </div>
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Position / Ticket</TableHead>
                      <TableHead>Symbol</TableHead>
                      <TableHead>Side</TableHead>
                      <TableHead className="text-right">Volume</TableHead>
                      <TableHead className="text-right">Entry</TableHead>
                      <TableHead className="text-right">Current</TableHead>
                      <TableHead className="text-right">SL</TableHead>
                      <TableHead className="text-right">TP</TableHead>
                      <TableHead>Protection</TableHead>
                      <TableHead>Magic</TableHead>
                      <TableHead className="text-right">Floating PnL</TableHead>
                      <TableHead>Opened (UTC)</TableHead>
                      <TableHead className="text-right">Action</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {positions.map((pos) => {
                      const d = priceDigits(pos.symbol);
                      const hasStops = pos.stop_loss !== null && pos.stop_loss !== undefined && pos.take_profit !== null && pos.take_profit !== undefined;
                      const protectionOk = pos.protection_verified && hasStops;
                      return (
                        <TableRow key={pos.position_id}>
                          <TableCell className="font-mono-num">
                            <div className="text-[#e5edf8]">{pos.position_id}</div>
                            <div className="text-[10px] text-[#8fa1bb]">
                              {pos.broker_ticket ? `#${pos.broker_ticket}` : pos.account_mode}
                              {pos.strategy_id ? ` · ${pos.strategy_id}` : ""}
                            </div>
                          </TableCell>
                          <TableCell className="font-mono-num font-semibold text-[#e5edf8]">
                            {pos.symbol}
                          </TableCell>
                          <TableCell>
                            <Badge variant={pos.side === "BUY" ? "emerald" : "crimson"}>
                              {pos.side}
                            </Badge>
                          </TableCell>
                          <TableCell className="font-mono-num text-right">
                            {pos.volume.toFixed(2)}
                          </TableCell>
                          <TableCell className="font-mono-num text-right">
                            {formatPrice(pos.entry_price, d)}
                          </TableCell>
                          <TableCell className="font-mono-num text-right">
                            {formatPrice(pos.current_price, d)}
                          </TableCell>
                          <TableCell className="font-mono-num text-right">
                            {pos.stop_loss ? formatPrice(pos.stop_loss, d) : (
                              <span className="text-[#fca5a5]">MISSING</span>
                            )}
                          </TableCell>
                          <TableCell className="font-mono-num text-right">
                            {pos.take_profit ? formatPrice(pos.take_profit, d) : (
                              <span className="text-[#fca5a5]">MISSING</span>
                            )}
                          </TableCell>
                          <TableCell>
                            <Badge variant={protectionOk ? "emerald" : "crimson"}>
                              {protectionOk ? (
                                <>
                                  <ShieldCheck className="h-3 w-3" aria-hidden="true" />
                                  VERIFIED
                                </>
                              ) : (
                                <>
                                  <ShieldAlert className="h-3 w-3" aria-hidden="true" />
                                  MISSING
                                </>
                              )}
                            </Badge>
                          </TableCell>
                          <TableCell className="font-mono-num text-[11px] text-[#8fa1bb]">
                            {pos.magic_number ?? "20261225"}
                          </TableCell>
                          <TableCell
                            className={cn(
                              "font-mono-num text-right font-semibold",
                              pos.unrealized_pnl > 0
                                ? "text-[#6ee7b7]"
                                : pos.unrealized_pnl < 0
                                  ? "text-[#fca5a5]"
                                  : "text-[#e5edf8]"
                            )}
                          >
                            {formatUSD(pos.unrealized_pnl, { signed: true })}
                          </TableCell>
                          <TableCell className="font-mono-num whitespace-nowrap text-[#8fa1bb]">
                            {formatUTC(pos.opened_at)}
                          </TableCell>
                          <TableCell className="text-right">
                            <Button
                              variant="danger"
                              size="sm"
                              className="h-7 px-2.5 text-[11px]"
                              onClick={() => {
                                setCloseTarget(pos);
                                setCloseReason("operator_close");
                              }}
                            >
                              <XCircle className="h-3 w-3" aria-hidden="true" />
                              Close
                            </Button>
                          </TableCell>
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
              )}
            </CardContent>
          </Card>
        </TabsContent>

        {/* TAB 2: Orders */}
        <TabsContent value="orders">
          <Card>
            <CardHeader className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
              <div>
                <CardTitle>Order Execution History</CardTitle>
                <CardDescription>Loaded from <code className="font-mono-num">/api/v1/trading/orders</code> (latest 100 orders).</CardDescription>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <Select
                  value={orderStatusFilter}
                  onChange={(e) => setOrderStatusFilter(e.target.value)}
                  className="h-8 w-36 text-xs"
                >
                  <option value="ALL">All Statuses</option>
                  <option value="FILLED">FILLED</option>
                  <option value="SIMULATED">SIMULATED</option>
                  <option value="SUBMITTED">SUBMITTED</option>
                  <option value="PARTIAL">PARTIAL</option>
                  <option value="REJECTED">REJECTED</option>
                  <option value="CANCELLED">CANCELLED</option>
                </Select>
                <div className="relative">
                  <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[#8fa1bb]" />
                  <Input
                    placeholder="Filter symbol / ID..."
                    value={orderSearch}
                    onChange={(e) => setOrderSearch(e.target.value)}
                    className="h-8 w-44 pl-8 text-xs"
                  />
                </div>
              </div>
            </CardHeader>
            <CardContent className="p-0">
              {ordersQuery.isLoading ? (
                <div className="space-y-2 p-5">
                  {Array.from({ length: 4 }).map((_, i) => (
                    <Skeleton key={i} className="h-10 w-full" />
                  ))}
                </div>
              ) : ordersQuery.isError ? (
                <div className="p-5">
                  <Alert variant="danger" title="Failed to load orders">
                    {errorMessage(ordersQuery.error)}
                  </Alert>
                </div>
              ) : filteredOrders.length === 0 ? (
                <div className="p-5">
                  <EmptyState
                    icon={ListOrdered}
                    title="No orders found"
                    description={
                      orders.length === 0
                        ? "Submitted and executed NEXUS orders will appear here."
                        : "No orders match your current filter."
                    }
                  />
                </div>
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Submitted (UTC)</TableHead>
                      <TableHead>Order / Ticket</TableHead>
                      <TableHead>Mode</TableHead>
                      <TableHead>Symbol</TableHead>
                      <TableHead>Side / Type</TableHead>
                      <TableHead className="text-right">Vol (Fill/Req)</TableHead>
                      <TableHead className="text-right">Price (Fill)</TableHead>
                      <TableHead className="text-right">Slippage</TableHead>
                      <TableHead className="text-right">Comm</TableHead>
                      <TableHead>Protection</TableHead>
                      <TableHead>Status</TableHead>
                      <TableHead>Error</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {filteredOrders.map((o) => {
                      const d = priceDigits(o.symbol);
                      return (
                        <TableRow key={o.order_id}>
                          <TableCell className="font-mono-num whitespace-nowrap text-[#8fa1bb]">
                            {formatUTC(o.submitted_at)}
                          </TableCell>
                          <TableCell className="font-mono-num">
                            <div className="text-[#e5edf8]">{o.order_id}</div>
                            <div className="text-[10px] text-[#8fa1bb]">
                              {o.broker_ticket ? `#${o.broker_ticket}` : o.proposal_id}
                            </div>
                          </TableCell>
                          <TableCell>
                            <Badge variant="outline">{o.account_mode}</Badge>
                          </TableCell>
                          <TableCell className="font-mono-num font-semibold">{o.symbol}</TableCell>
                          <TableCell className="whitespace-nowrap">
                            <Badge variant={o.side === "BUY" ? "emerald" : "crimson"}>
                              {o.side}
                            </Badge>
                            <span className="ml-1.5 text-[11px] text-[#8fa1bb]">{o.order_type}</span>
                          </TableCell>
                          <TableCell className="font-mono-num text-right">
                            {o.filled_volume.toFixed(2)} / {o.requested_volume.toFixed(2)}
                          </TableCell>
                          <TableCell className="font-mono-num text-right">
                            {o.filled_price ? formatPrice(o.filled_price, d) : "—"}
                          </TableCell>
                          <TableCell className="font-mono-num text-right">
                            {o.slippage_points !== null && o.slippage_points !== undefined
                              ? `${o.slippage_points.toFixed(1)} pts`
                              : "—"}
                          </TableCell>
                          <TableCell className="font-mono-num text-right">
                            {formatUSD(o.commission_usd)}
                          </TableCell>
                          <TableCell>
                            <Badge variant={o.protection_verified ? "emerald" : "crimson"} className="text-[10px]">
                              {o.protection_verified ? "VERIFIED" : "MISSING"}
                            </Badge>
                          </TableCell>
                          <TableCell>
                            <Badge variant={ORDER_STATUS_VARIANT[o.status] ?? "default"}>
                              {o.status}
                            </Badge>
                          </TableCell>
                          <TableCell className="max-w-[200px] truncate text-[11px] text-[#fca5a5]" title={o.error_message ?? undefined}>
                            {o.error_code ? `${o.error_code}: ${o.error_message ?? ""}` : "—"}
                          </TableCell>
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
              )}
            </CardContent>
          </Card>
        </TabsContent>

        {/* TAB 3: Deals */}
        <TabsContent value="deals">
          <Card>
            <CardHeader className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
              <div>
                <CardTitle>Broker & Simulated Deals Ledger</CardTitle>
                <CardDescription>Loaded from <code className="font-mono-num">/api/v1/trading/deals</code> (latest 200 deals).</CardDescription>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <Select
                  value={dealTypeFilter}
                  onChange={(e) => setDealTypeFilter(e.target.value)}
                  className="h-8 w-32 text-xs"
                >
                  <option value="ALL">All Types</option>
                  <option value="IN">IN</option>
                  <option value="OUT">OUT</option>
                  <option value="INOUT">INOUT</option>
                </Select>
                <div className="relative">
                  <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[#8fa1bb]" />
                  <Input
                    placeholder="Filter symbol / deal..."
                    value={dealSearch}
                    onChange={(e) => setDealSearch(e.target.value)}
                    className="h-8 w-44 pl-8 text-xs"
                  />
                </div>
              </div>
            </CardHeader>
            <CardContent className="p-0">
              {dealsQuery.isLoading ? (
                <div className="space-y-2 p-5">
                  {Array.from({ length: 4 }).map((_, i) => (
                    <Skeleton key={i} className="h-10 w-full" />
                  ))}
                </div>
              ) : dealsQuery.isError ? (
                <div className="p-5">
                  <Alert variant="danger" title="Failed to load deals">
                    {errorMessage(dealsQuery.error)}
                  </Alert>
                </div>
              ) : filteredDeals.length === 0 ? (
                <div className="p-5">
                  <EmptyState
                    icon={ReceiptText}
                    title="No deals recorded"
                    description={
                      deals.length === 0
                        ? "Executed fills and closed trade deals will populate this ledger automatically."
                        : "No deals match your current filter."
                    }
                  />
                </div>
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Executed (UTC)</TableHead>
                      <TableHead>Deal / Ticket</TableHead>
                      <TableHead>Position ID</TableHead>
                      <TableHead>Mode</TableHead>
                      <TableHead>Symbol</TableHead>
                      <TableHead>Side</TableHead>
                      <TableHead>Entry</TableHead>
                      <TableHead className="text-right">Volume</TableHead>
                      <TableHead className="text-right">Price</TableHead>
                      <TableHead className="text-right">Commission</TableHead>
                      <TableHead className="text-right">Swap</TableHead>
                      <TableHead className="text-right">Profit</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {filteredDeals.map((deal) => (
                      <TableRow key={deal.deal_id}>
                        <TableCell className="font-mono-num whitespace-nowrap text-[#8fa1bb]">
                          {formatUTC(deal.executed_at)}
                        </TableCell>
                        <TableCell className="font-mono-num">
                          <div className="text-[#e5edf8]">{deal.deal_id}</div>
                          {deal.broker_deal_ticket && (
                            <div className="text-[10px] text-[#8fa1bb]">#{deal.broker_deal_ticket}</div>
                          )}
                        </TableCell>
                        <TableCell className="font-mono-num text-[#8fa1bb]">
                          {deal.position_id ?? "—"}
                        </TableCell>
                        <TableCell>
                          <Badge variant="outline">{deal.account_mode}</Badge>
                        </TableCell>
                        <TableCell className="font-mono-num font-semibold">{deal.symbol}</TableCell>
                        <TableCell>
                          <Badge variant={deal.side === "BUY" ? "emerald" : "crimson"}>
                            {deal.side}
                          </Badge>
                        </TableCell>
                        <TableCell>
                          <Badge variant={deal.entry_type === "IN" ? "blue" : "teal"} className="text-[10px]">
                            {deal.entry_type}
                          </Badge>
                        </TableCell>
                        <TableCell className="font-mono-num text-right">
                          {deal.volume.toFixed(2)}
                        </TableCell>
                        <TableCell className="font-mono-num text-right">
                          {formatPrice(deal.price, priceDigits(deal.symbol))}
                        </TableCell>
                        <TableCell className="font-mono-num text-right">
                          {formatUSD(deal.commission)}
                        </TableCell>
                        <TableCell className="font-mono-num text-right">
                          {formatUSD(deal.swap, { signed: true })}
                        </TableCell>
                        <TableCell
                          className={cn(
                            "font-mono-num text-right font-semibold",
                            deal.profit > 0
                              ? "text-[#6ee7b7]"
                              : deal.profit < 0
                                ? "text-[#fca5a5]"
                                : "text-[#e5edf8]"
                          )}
                        >
                          {formatUSD(deal.profit, { signed: true })}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>

      {/* Close Position Confirmation Dialog */}
      <Dialog open={closeTarget !== null} onOpenChange={(open) => !open && setCloseTarget(null)}>
        <DialogContent onClose={() => setCloseTarget(null)} className="max-w-md">
          <DialogHeader>
            <DialogTitle>Close NEXUS Position</DialogTitle>
            <DialogDescription>
              Submits market close via <code className="font-mono-num">POST /api/v1/trading/positions/{closeTarget?.position_id}/close</code>.
            </DialogDescription>
          </DialogHeader>
          <DialogBody className="space-y-3">
            {closeTarget && (
              <div className="rounded border border-[#25334a] bg-[#0e1522] p-3 font-mono-num text-xs">
                <div className="flex justify-between">
                  <span className="text-[#8fa1bb]">Symbol / Side</span>
                  <span className="font-semibold text-[#e5edf8]">
                    {closeTarget.symbol} {closeTarget.side} {closeTarget.volume.toFixed(2)} lots
                  </span>
                </div>
                <div className="mt-1 flex justify-between">
                  <span className="text-[#8fa1bb]">Floating PnL</span>
                  <span className={closeTarget.unrealized_pnl >= 0 ? "text-[#6ee7b7]" : "text-[#fca5a5]"}>
                    {formatUSD(closeTarget.unrealized_pnl, { signed: true })}
                  </span>
                </div>
              </div>
            )}
            <label className="block space-y-1 text-xs">
              <span className="text-[#8fa1bb]">Close Reason (audited)</span>
              <Input
                value={closeReason}
                onChange={(e) => setCloseReason(e.target.value)}
                placeholder="operator_close"
              />
            </label>
          </DialogBody>
          <DialogFooter>
            <Button variant="ghost" onClick={() => setCloseTarget(null)}>
              Cancel
            </Button>
            <Button
              variant="danger"
              disabled={closeMutation.isPending || !closeTarget}
              onClick={() =>
                closeTarget &&
                closeMutation.mutate({
                  positionId: closeTarget.position_id,
                  reason: closeReason.trim() || "operator_close",
                })
              }
            >
              {closeMutation.isPending ? "Closing..." : "Confirm Close Position"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

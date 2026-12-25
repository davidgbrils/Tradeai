"use client";

import * as React from "react";
import { useRouter } from "next/navigation";
import { useQueries, useQuery } from "@tanstack/react-query";
import { ArrowUpRight, RefreshCw, WifiOff } from "lucide-react";
import { DataSourceBadge } from "@/components/terminal/DataSourceBadge";
import {
  getRegimeBadgeVariant,
  getSymbolDigits,
  readNumber,
  readString,
} from "@/components/terminal/helpers";
import {
  SUPPORTED_SYMBOLS,
  SUPPORTED_TIMEFRAMES,
  type MarketScannerRow,
  type MarketSnapshotDTO,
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
import { apiRequest } from "@/lib/api";
import type { Timeframe } from "@/lib/types";
import { cn, formatPrice } from "@/lib/utils";

export default function MarketScannerPage() {
  const router = useRouter();
  const [timeframe, setTimeframe] = React.useState<Timeframe>("M15");

  const scannerQuery = useQuery({
    queryKey: ["scanner", "market", timeframe],
    queryFn: () =>
      apiRequest<MarketScannerRow[]>("/scanner/market", {
        query: {
          symbols: SUPPORTED_SYMBOLS.join(","),
          timeframe,
        },
      }),
    refetchInterval: 20_000,
  });

  // Enrich each symbol with real /market/snapshot session & kill-zone context
  const snapshotQueries = useQueries({
    queries: SUPPORTED_SYMBOLS.map((sym) => ({
      queryKey: ["scanner", "market-snapshot", sym, timeframe],
      queryFn: () =>
        apiRequest<MarketSnapshotDTO>("/market/snapshot", {
          query: { symbol: sym, timeframe },
        }),
      refetchInterval: 20_000,
    })),
  });

  const snapshotBySymbol = React.useMemo(() => {
    const map = new Map<string, MarketSnapshotDTO>();
    SUPPORTED_SYMBOLS.forEach((sym, i) => {
      const data = snapshotQueries[i]?.data;
      if (data) map.set(sym, data);
    });
    return map;
  }, [snapshotQueries]);

  const rows = scannerQuery.data ?? [];
  const availableCount = rows.filter((r) => r.status !== "UNAVAILABLE").length;
  const staleCount = rows.filter((r) => r.is_stale).length;
  const bullishCount = rows.filter(
    (r) => r.indicators?.signals?.ema_trend_bias === "BULLISH"
  ).length;
  const bearishCount = rows.filter(
    (r) => r.indicators?.signals?.ema_trend_bias === "BEARISH"
  ).length;
  const avgSpread = React.useMemo(() => {
    const valid = rows
      .map((r) => r.spread_points)
      .filter((v): v is number => typeof v === "number" && Number.isFinite(v));
    if (valid.length === 0) return null;
    return valid.reduce((a, b) => a + b, 0) / valid.length;
  }, [rows]);

  const activeSession =
    snapshotBySymbol.get("EURUSD")?.session?.name ??
    Array.from(snapshotBySymbol.values()).find((s) => s.session)?.session?.name ??
    "—";

  const primarySource =
    rows.find((r) => r.source)?.source ??
    Array.from(snapshotBySymbol.values())[0]?.source ??
    null;

  const isRefreshing =
    scannerQuery.isFetching || snapshotQueries.some((q) => q.isFetching);

  const handleRefresh = () => {
    void scannerQuery.refetch();
    for (const q of snapshotQueries) void q.refetch();
  };

  return (
    <div className="mx-auto max-w-[1600px] space-y-5">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-[#e5edf8]">
            Market Scanner
          </h1>
          <p className="mt-0.5 text-xs text-[#8fa1bb]">
            Multi-symbol price, spread, ATR, RSI, EMA trend bias, regime, session,
            and kill-zone telemetry from `/api/v1/scanner/market`.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <DataSourceBadge source={primarySource} />
          <div className="flex items-center gap-1 rounded-md border border-[#25334a] bg-[#0b111c] p-0.5">
            {SUPPORTED_TIMEFRAMES.map((tf) => (
              <button
                key={tf}
                type="button"
                onClick={() => setTimeframe(tf)}
                className={cn(
                  "font-mono-num rounded px-2 py-1 text-[11px] font-medium transition-colors",
                  timeframe === tf
                    ? "bg-[#172133] text-[#14b8a6] border border-[#14b8a6]/40"
                    : "border border-transparent text-[#8fa1bb] hover:text-[#e5edf8]"
                )}
              >
                {tf}
              </button>
            ))}
          </div>
          <Button
            variant="secondary"
            size="sm"
            onClick={handleRefresh}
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

      {scannerQuery.isError && (
        <Alert variant="danger" title="DISCONNECTED — Market Scanner Unreachable">
          Could not fetch `/api/v1/scanner/market`. Check that the backend is
          running on port 8000.
        </Alert>
      )}

      {/* KPI Summary Strip */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
        <Card>
          <CardContent className="p-3.5">
            <p className="text-[10px] font-semibold uppercase tracking-wider text-[#8fa1bb]">
              Symbols Active
            </p>
            <p className="font-mono-num mt-1 text-xl font-semibold text-[#e5edf8]">
              {scannerQuery.isError ? "—" : `${availableCount} / ${SUPPORTED_SYMBOLS.length}`}
            </p>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="p-3.5">
            <p className="text-[10px] font-semibold uppercase tracking-wider text-[#8fa1bb]">
              Avg Spread
            </p>
            <p className="font-mono-num mt-1 text-xl font-semibold text-[#e5edf8]">
              {avgSpread !== null ? `${avgSpread.toFixed(1)} pt` : "—"}
            </p>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="p-3.5">
            <p className="text-[10px] font-semibold uppercase tracking-wider text-[#8fa1bb]">
              EMA Bias Split
            </p>
            <p className="font-mono-num mt-1 text-xl font-semibold text-[#e5edf8]">
              <span className="text-[#10b981]">{bullishCount}</span>
              <span className="mx-1 text-[#8fa1bb]">/</span>
              <span className="text-[#ef4444]">{bearishCount}</span>
            </p>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="p-3.5">
            <p className="text-[10px] font-semibold uppercase tracking-wider text-[#8fa1bb]">
              Active Session
            </p>
            <p className="mt-1 text-sm font-semibold text-[#14b8a6]">
              {activeSession}
            </p>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="p-3.5">
            <p className="text-[10px] font-semibold uppercase tracking-wider text-[#8fa1bb]">
              Stale Feeds
            </p>
            <p
              className={cn(
                "font-mono-num mt-1 text-xl font-semibold",
                staleCount > 0 ? "text-[#f59e0b]" : "text-[#10b981]"
              )}
            >
              {scannerQuery.isError ? "—" : staleCount}
            </p>
          </CardContent>
        </Card>
      </div>

      {/* Scanner Table */}
      <Card>
        <CardHeader className="flex flex-row items-center justify-between space-y-0">
          <div>
            <CardTitle>Cross-Symbol Matrix ({timeframe})</CardTitle>
            <CardDescription>
              Click any instrument row to open it directly in the Trading Terminal
              with matching timeframe and overlays.
            </CardDescription>
          </div>
        </CardHeader>
        <CardContent className="p-0">
          {scannerQuery.isLoading ? (
            <div className="space-y-2 p-5">
              {[1, 2, 3, 4].map((i) => (
                <Skeleton key={i} className="h-12 w-full" />
              ))}
            </div>
          ) : rows.length === 0 ? (
            <div className="p-5">
              <EmptyState
                icon={WifiOff}
                title={
                  scannerQuery.isError
                    ? "DISCONNECTED — No scanner data"
                    : "No symbols returned"
                }
                description="Verify backend market data store contains EURUSD, GBPUSD, USDJPY, and XAUUSD series."
              />
            </div>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Symbol</TableHead>
                  <TableHead className="text-right">Mid Price</TableHead>
                  <TableHead className="text-right">Spread</TableHead>
                  <TableHead className="text-right">ATR (14)</TableHead>
                  <TableHead className="text-right">RSI (14)</TableHead>
                  <TableHead>EMA Bias</TableHead>
                  <TableHead>Regime</TableHead>
                  <TableHead>Session</TableHead>
                  <TableHead>Kill Zone</TableHead>
                  <TableHead>Freshness</TableHead>
                  <TableHead>Source</TableHead>
                  <TableHead className="text-right">Terminal</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((row) => {
                  const digits = getSymbolDigits(row.symbol);
                  const snap = snapshotBySymbol.get(row.symbol);
                  const indValues = row.indicators?.values;
                  const atrVal =
                    readNumber(indValues, "atr_14") ?? snap?.atr ?? null;
                  const rsiVal =
                    readNumber(indValues, "rsi_14") ??
                    readNumber(snap?.features as Record<string, unknown>, "rsi_14");
                  const emaBias =
                    row.indicators?.signals?.ema_trend_bias ?? "UNKNOWN";
                  const sessionName = snap?.session?.name ?? "—";
                  const killZone =
                    readString(
                      snap?.features as Record<string, unknown>,
                      "active_kill_zones"
                    ) ?? "NONE";
                  const isUnavailable = row.status === "UNAVAILABLE";

                  return (
                    <TableRow
                      key={row.symbol}
                      onClick={() =>
                        router.push(
                          `/terminal?symbol=${encodeURIComponent(row.symbol)}&timeframe=${encodeURIComponent(timeframe)}`
                        )
                      }
                      className="cursor-pointer transition-colors hover:bg-[#172133]"
                    >
                      <TableCell className="font-semibold text-[#e5edf8]">
                        {row.symbol}
                      </TableCell>
                      <TableCell className="font-mono-num text-right text-xs font-medium">
                        {isUnavailable
                          ? "—"
                          : formatPrice(row.mid ?? snap?.mid, digits)}
                      </TableCell>
                      <TableCell className="font-mono-num text-right text-xs text-[#8fa1bb]">
                        {typeof row.spread_points === "number"
                          ? `${row.spread_points.toFixed(1)}pt`
                          : "—"}
                      </TableCell>
                      <TableCell className="font-mono-num text-right text-xs text-[#8fa1bb]">
                        {atrVal !== null ? formatPrice(atrVal, digits + 1) : "—"}
                      </TableCell>
                      <TableCell
                        className={cn(
                          "font-mono-num text-right text-xs font-medium",
                          rsiVal === null
                            ? "text-[#8fa1bb]"
                            : rsiVal >= 70
                            ? "text-[#f59e0b]"
                            : rsiVal <= 30
                            ? "text-[#14b8a6]"
                            : "text-[#e5edf8]"
                        )}
                      >
                        {rsiVal !== null ? rsiVal.toFixed(1) : "—"}
                      </TableCell>
                      <TableCell>
                        <Badge
                          variant={
                            emaBias === "BULLISH"
                              ? "emerald"
                              : emaBias === "BEARISH"
                              ? "crimson"
                              : "outline"
                          }
                        >
                          {emaBias}
                        </Badge>
                      </TableCell>
                      <TableCell>
                        <Badge
                          variant={
                            isUnavailable
                              ? "crimson"
                              : getRegimeBadgeVariant(row.regime)
                          }
                        >
                          {isUnavailable ? "UNAVAILABLE" : row.regime ?? "—"}
                        </Badge>
                      </TableCell>
                      <TableCell>
                        <Badge variant="teal">{sessionName}</Badge>
                      </TableCell>
                      <TableCell className="font-mono-num text-[11px] text-[#8fa1bb]">
                        {killZone || "NONE"}
                      </TableCell>
                      <TableCell>
                        <Badge
                          variant={
                            isUnavailable
                              ? "crimson"
                              : row.is_stale
                              ? "amber"
                              : "emerald"
                          }
                        >
                          {isUnavailable
                            ? "ERROR"
                            : row.is_stale
                            ? "STALE"
                            : "FRESH"}
                        </Badge>
                      </TableCell>
                      <TableCell>
                        <DataSourceBadge
                          source={row.source ?? snap?.source}
                          compact
                        />
                      </TableCell>
                      <TableCell className="text-right">
                        <span className="inline-flex items-center gap-1 text-xs font-medium text-[#14b8a6]">
                          Open
                          <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
                        </span>
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

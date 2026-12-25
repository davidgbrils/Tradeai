"use client";

import * as React from "react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { ArrowUpRight, RefreshCw, WifiOff } from "lucide-react";
import { DataSourceBadge } from "@/components/terminal/DataSourceBadge";
import {
  extractOverlayConcept,
  formatTimestampDiff,
  getDirectionBadgeVariant,
  getRegimeBadgeVariant,
  getSymbolDigits,
} from "@/components/terminal/helpers";
import {
  DEFAULT_OVERLAY_TOGGLES,
  SUPPORTED_SYMBOLS,
  SUPPORTED_TIMEFRAMES,
  type ChartOverlayDTO,
  type ICTScannerResponse,
  type OverlayToggles,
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
import { apiRequest } from "@/lib/api";
import type { Timeframe } from "@/lib/types";
import { cn, formatPrice, formatUTC } from "@/lib/utils";

const TradingChart = dynamic(
  () => import("@/components/terminal/TradingChart"),
  {
    ssr: false,
    loading: () => (
      <div className="flex h-[420px] items-center justify-center rounded-lg border border-[#25334a] bg-[#0b111c] text-xs text-[#8fa1bb]">
        Loading ICT/SMC chart preview…
      </div>
    ),
  }
);

function summarizeMetadata(overlay: ChartOverlayDTO): string {
  const m = overlay.metadata ?? {};
  const parts: string[] = [];
  if (typeof m.tier === "string") parts.push(`tier=${m.tier}`);
  if (typeof m.pool_side === "string") parts.push(`side=${m.pool_side}`);
  if (typeof m.phase === "string") parts.push(`phase=${m.phase}`);
  if (typeof m.session_name === "string") parts.push(`sess=${m.session_name}`);
  if (typeof m.gap_atr_ratio === "number")
    parts.push(`gap=${m.gap_atr_ratio.toFixed(2)}ATR`);
  if (typeof m.body_to_atr === "number")
    parts.push(`body=${m.body_to_atr.toFixed(2)}ATR`);
  if (typeof m.touch_count === "number") parts.push(`touches=${m.touch_count}`);
  if (typeof m.equilibrium === "number")
    parts.push(`eq=${m.equilibrium.toFixed(5)}`);
  if (typeof m.had_prior_sweep === "boolean")
    parts.push(m.had_prior_sweep ? "swept" : "no-sweep");
  return parts.length > 0 ? parts.join(" · ") : "—";
}

const PREVIEW_TOGGLES: OverlayToggles = {
  ...DEFAULT_OVERLAY_TOGGLES,
  pdOte: true,
  ema200: false,
};

export default function IctSmcScannerPage() {
  const [symbol, setSymbol] = React.useState<string>("EURUSD");
  const [timeframe, setTimeframe] = React.useState<Timeframe>("H1");
  const [limit, setLimit] = React.useState<number>(250);
  const [conceptFilter, setConceptFilter] = React.useState<string>("ALL");
  const [directionFilter, setDirectionFilter] = React.useState<string>("ALL");
  const [search, setSearch] = React.useState<string>("");
  const [includeIndicators, setIncludeIndicators] =
    React.useState<boolean>(false);

  const scanQuery = useQuery({
    queryKey: ["scanner", "ict-smc", symbol, timeframe, limit],
    queryFn: () =>
      apiRequest<ICTScannerResponse>("/scanner/ict-smc", {
        query: { symbol, timeframe, limit },
      }),
    refetchInterval: 30_000,
  });

  const data = scanQuery.data ?? null;
  const overlays = data?.overlays ?? [];
  const candles = data?.candles ?? [];
  const digits = getSymbolDigits(symbol);

  // Derive accurate concept counts strictly from real returned overlays + backend counts
  const conceptCounts = React.useMemo(() => {
    let bos = 0;
    let choch = 0;
    let mss = 0;
    let eqh = 0;
    let eql = 0;
    let bslSweeps = 0;
    let sslSweeps = 0;
    let pdhPdl = 0;
    let pwhPwl = 0;
    let bullFvg = 0;
    let bearFvg = 0;
    let ifvg = 0;
    let orderBlocks = 0;
    let breakers = 0;
    let mitigations = 0;
    let pdZones = 0;
    let ote = 0;
    let po3 = 0;
    let sessions = 0;
    let srZones = 0;

    for (const o of overlays) {
      const c = extractOverlayConcept(o);
      if (c === "BOS") bos += 1;
      else if (c === "CHOCH") choch += 1;
      else if (c === "MSS") mss += 1;
      else if (c === "EQH") eqh += 1;
      else if (c === "EQL") eql += 1;
      else if (c === "LIQUIDITY_SWEEP") {
        const side = String(o.metadata?.pool_side ?? "").toUpperCase();
        if (side === "SSL" || o.direction === "BULLISH") sslSweeps += 1;
        else bslSweeps += 1;
      } else if (c === "PDH_PDL") pdhPdl += 1;
      else if (c === "PWH_PWL") pwhPwl += 1;
      else if (c === "BULLISH_FVG") bullFvg += 1;
      else if (c === "BEARISH_FVG") bearFvg += 1;
      else if (c === "IFVG") ifvg += 1;
      else if (c === "ORDER_BLOCK") orderBlocks += 1;
      else if (c === "BREAKER_BLOCK") breakers += 1;
      else if (c === "MITIGATION_BLOCK") mitigations += 1;
      else if (c === "PREMIUM_DISCOUNT") pdZones += 1;
      else if (c === "OTE") ote += 1;
      else if (c === "POWER_OF_THREE") po3 += 1;
      else if (c === "SESSION_HIGH_LOW") sessions += 1;
      else if (c === "SR_ZONE") srZones += 1;
    }

    return {
      bos,
      choch,
      mss,
      swings: bos + choch + mss, // structural breaks anchored to confirmed swings
      eqh,
      eql,
      bslSweeps,
      sslSweeps,
      totalSweeps: bslSweeps + sslSweeps,
      pdhPdl,
      pwhPwl,
      bullFvg: data?.counts?.bullish_fvgs ?? bullFvg,
      bearFvg: data?.counts?.bearish_fvgs ?? bearFvg,
      ifvg,
      orderBlocks: data?.counts?.order_blocks ?? orderBlocks,
      breakers,
      mitigations,
      pdZones,
      ote,
      po3,
      sessions,
      srZones,
    };
  }, [overlays, data?.counts]);

  const availableConcepts = React.useMemo(() => {
    const set = new Set<string>();
    for (const o of overlays) {
      if (!includeIndicators && (o.overlay_type === "EMA" || o.metadata?.indicator)) {
        continue;
      }
      set.add(extractOverlayConcept(o));
    }
    return Array.from(set).sort();
  }, [overlays, includeIndicators]);

  const filteredOverlays = React.useMemo(() => {
    const needle = search.trim().toLowerCase();
    return overlays.filter((o) => {
      const isInd = o.overlay_type === "EMA" || Boolean(o.metadata?.indicator);
      if (!includeIndicators && isInd) return false;
      const concept = extractOverlayConcept(o);
      if (conceptFilter !== "ALL" && concept !== conceptFilter) return false;
      if (directionFilter !== "ALL" && o.direction !== directionFilter) {
        return false;
      }
      if (needle) {
        const hay = `${o.label} ${concept} ${o.overlay_type} ${o.overlay_id}`.toLowerCase();
        if (!hay.includes(needle)) return false;
      }
      return true;
    });
  }, [overlays, includeIndicators, conceptFilter, directionFilter, search]);

  const summaryCards = [
    { label: "Structure Breaks", value: conceptCounts.swings, sub: "BOS/CHoCH/MSS" },
    { label: "BOS", value: conceptCounts.bos, sub: "Continuation" },
    { label: "CHoCH", value: conceptCounts.choch, sub: "Character" },
    { label: "MSS", value: conceptCounts.mss, sub: "Shift" },
    { label: "EQH / EQL", value: `${conceptCounts.eqh} / ${conceptCounts.eql}`, sub: "Equal highs/lows" },
    { label: "BSL / SSL Sweeps", value: `${conceptCounts.bslSweeps} / ${conceptCounts.sslSweeps}`, sub: `${conceptCounts.totalSweeps} total` },
    { label: "Bullish FVG", value: conceptCounts.bullFvg, sub: "Backend count" },
    { label: "Bearish FVG", value: conceptCounts.bearFvg, sub: "Backend count" },
    { label: "IFVG", value: conceptCounts.ifvg, sub: "Inverse FVG" },
    { label: "Order Blocks", value: conceptCounts.orderBlocks, sub: "Backend count" },
    { label: "Breaker Blocks", value: conceptCounts.breakers, sub: "Failed OBs" },
    { label: "Mitigation Blocks", value: conceptCounts.mitigations, sub: "Retest zones" },
    { label: "P/D Zones", value: conceptCounts.pdZones, sub: "Equilibrium" },
    { label: "OTE Zones", value: conceptCounts.ote, sub: "0.618–0.79" },
    { label: "PO3 Events", value: conceptCounts.po3, sub: "AMD phases" },
    { label: "Key Levels", value: conceptCounts.pdhPdl + conceptCounts.pwhPwl, sub: `PD:${conceptCounts.pdhPdl} PW:${conceptCounts.pwhPwl}` },
  ];

  return (
    <div className="mx-auto max-w-[1600px] space-y-5">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-[#e5edf8]">
            ICT / SMC Scanner
          </h1>
          <p className="mt-0.5 text-xs text-[#8fa1bb]">
            Causal structure, liquidity, FVG, Order Block, Breaker, Mitigation,
            P/D, OTE, and PO3 overlays from `/api/v1/scanner/ict-smc`.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center gap-1 rounded-md border border-[#25334a] bg-[#0b111c] p-0.5">
            {SUPPORTED_SYMBOLS.map((sym) => (
              <button
                key={sym}
                type="button"
                onClick={() => setSymbol(sym)}
                className={cn(
                  "rounded px-2.5 py-1 text-xs font-semibold transition-colors",
                  symbol === sym
                    ? "bg-[#172133] text-[#14b8a6] border border-[#14b8a6]/40"
                    : "border border-transparent text-[#8fa1bb] hover:text-[#e5edf8]"
                )}
              >
                {sym}
              </button>
            ))}
          </div>
          <div className="flex items-center gap-1 rounded-md border border-[#25334a] bg-[#0b111c] p-0.5">
            {SUPPORTED_TIMEFRAMES.map((tf) => (
              <button
                key={tf}
                type="button"
                onClick={() => setTimeframe(tf)}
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
          <div className="w-24">
            <Select
              aria-label="Candle limit"
              value={String(limit)}
              onChange={(e) => setLimit(Number(e.target.value))}
              className="h-8 text-xs"
            >
              <option value="150">150 bars</option>
              <option value="250">250 bars</option>
              <option value="400">400 bars</option>
            </Select>
          </div>
          <Button
            variant="secondary"
            size="sm"
            onClick={() => void scanQuery.refetch()}
            disabled={scanQuery.isFetching}
          >
            <RefreshCw
              className={cn("h-3.5 w-3.5", scanQuery.isFetching && "animate-spin")}
              aria-hidden="true"
            />
            Scan
          </Button>
        </div>
      </div>

      {/* Zero-Lookahead & Non-Manipulation Note */}
      <Alert variant="info" title="Zero-Lookahead Confirmation & Statistical Framing Note">
        Every overlay reports both <code className="font-mono-num text-[#e5edf8]">formed_at</code>{" "}
        and causal <code className="font-mono-num text-[#e5edf8]">available_at</code>{" "}
        UTC timestamps — strategies may only read a concept at or after{" "}
        <code className="font-mono-num text-[#e5edf8]">available_at</code> (zero lookahead).
        ICT/SMC terminology such as &ldquo;sweep&rdquo;, &ldquo;liquidity&rdquo;, or PO3
        &ldquo;manipulation&rdquo; describes repeatable statistical price-action geometry
        on closed candles, not claims of verified institutional manipulation.
      </Alert>

      {/* Status Row */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[#25334a] bg-[#111827] px-4 py-2.5 text-xs">
        <div className="flex flex-wrap items-center gap-2.5">
          <span className="font-semibold text-[#e5edf8]">
            {symbol} · {timeframe}
          </span>
          <Badge variant={getRegimeBadgeVariant(data?.regime)}>
            Regime: {data?.regime ?? "—"}
          </Badge>
          <DataSourceBadge source={data?.data_source} />
          <Badge variant="outline" className="font-mono-num">
            {data?.counts?.candles ?? 0} candles · {data?.counts?.overlays ?? 0} overlays
          </Badge>
        </div>
        <div className="flex items-center gap-3">
          <span className="font-mono-num text-[11px] text-[#8fa1bb]">
            Generated: {formatUTC(data?.generated_at_utc)}
          </span>
          <Link
            href={`/terminal?symbol=${encodeURIComponent(symbol)}&timeframe=${encodeURIComponent(timeframe)}`}
            className="inline-flex items-center gap-1 font-medium text-[#14b8a6] hover:underline"
          >
            Open in Terminal
            <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
          </Link>
        </div>
      </div>

      {scanQuery.isError && (
        <Alert variant="danger" title="DISCONNECTED — ICT/SMC Scanner Error">
          {scanQuery.error instanceof Error
            ? scanQuery.error.message
            : "Could not reach /api/v1/scanner/ict-smc."}
        </Alert>
      )}

      {/* Concept Summary Counters */}
      <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4 lg:grid-cols-8">
        {summaryCards.map((c) => (
          <Card key={c.label}>
            <CardContent className="p-3">
              <p className="truncate text-[10px] font-semibold uppercase tracking-wider text-[#8fa1bb]">
                {c.label}
              </p>
              <p className="font-mono-num mt-1 text-lg font-semibold text-[#e5edf8]">
                {scanQuery.isLoading ? "—" : c.value}
              </p>
              <p className="truncate text-[10px] text-[#8fa1bb]">{c.sub}</p>
            </CardContent>
          </Card>
        ))}
      </div>

      {/* Embedded Chart Preview */}
      <TradingChart
        symbol={symbol}
        timeframe={timeframe}
        candles={candles}
        overlays={overlays}
        toggles={PREVIEW_TOGGLES}
        dataSource={data?.data_source}
        height={420}
        loading={scanQuery.isLoading}
        disconnected={scanQuery.isError}
        errorMessage={
          scanQuery.error instanceof Error ? scanQuery.error.message : null
        }
      />

      {/* Filterable Overlay Table */}
      <Card>
        <CardHeader className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
          <div>
            <CardTitle>Detected Overlays ({filteredOverlays.length})</CardTitle>
            <CardDescription>
              Audit exact causal formation & availability timestamps for every
              returned overlay. Note: raw swing points are reflected through
              confirmed BOS/CHoCH/MSS overlays in this payload.
            </CardDescription>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Input
              placeholder="Search label / concept / id…"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className="h-8 w-48 text-xs"
            />
            <div className="w-40">
              <Select
                aria-label="Filter concept"
                value={conceptFilter}
                onChange={(e) => setConceptFilter(e.target.value)}
                className="h-8 text-xs"
              >
                <option value="ALL">All Concepts</option>
                {availableConcepts.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </Select>
            </div>
            <div className="w-32">
              <Select
                aria-label="Filter direction"
                value={directionFilter}
                onChange={(e) => setDirectionFilter(e.target.value)}
                className="h-8 text-xs"
              >
                <option value="ALL">All Sides</option>
                <option value="BULLISH">BULLISH</option>
                <option value="BEARISH">BEARISH</option>
                <option value="NEUTRAL">NEUTRAL</option>
              </Select>
            </div>
            <button
              type="button"
              onClick={() => setIncludeIndicators((v) => !v)}
              className={cn(
                "rounded border px-2.5 py-1.5 text-[11px] font-medium transition-colors",
                includeIndicators
                  ? "border-[#14b8a6]/50 bg-[#172133] text-[#14b8a6]"
                  : "border-[#25334a] text-[#8fa1bb] hover:text-[#e5edf8]"
              )}
            >
              {includeIndicators ? "Showing Indicators" : "Include Indicators"}
            </button>
          </div>
        </CardHeader>
        <CardContent className="p-0">
          {scanQuery.isLoading ? (
            <div className="space-y-2 p-5">
              {[1, 2, 3, 4, 5].map((i) => (
                <Skeleton key={i} className="h-10 w-full" />
              ))}
            </div>
          ) : filteredOverlays.length === 0 ? (
            <div className="p-5">
              <EmptyState
                icon={scanQuery.isError ? WifiOff : undefined}
                title={
                  scanQuery.isError
                    ? "DISCONNECTED — No scanner response"
                    : "No overlays match current filters"
                }
                description="Try switching symbol/timeframe or resetting concept and direction filters."
              />
            </div>
          ) : (
            <div className="max-h-[480px] overflow-y-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Label</TableHead>
                    <TableHead>Concept</TableHead>
                    <TableHead>Direction</TableHead>
                    <TableHead className="text-right">Price High</TableHead>
                    <TableHead className="text-right">Price Low</TableHead>
                    <TableHead>formed_at (UTC)</TableHead>
                    <TableHead>available_at (UTC)</TableHead>
                    <TableHead className="text-right">Lag</TableHead>
                    <TableHead>Metadata</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {filteredOverlays.map((o) => {
                    const concept = extractOverlayConcept(o);
                    const formedAt =
                      typeof o.metadata?.formed_at === "string"
                        ? o.metadata.formed_at
                        : o.start_time_utc;
                    const availableAt =
                      typeof o.metadata?.available_at === "string"
                        ? o.metadata.available_at
                        : o.end_time_utc ?? o.start_time_utc;

                    return (
                      <TableRow key={o.overlay_id}>
                        <TableCell className="font-semibold text-[#e5edf8]">
                          {o.label}
                        </TableCell>
                        <TableCell>
                          <Badge variant="outline" className="font-mono-num text-[10px]">
                            {concept}
                          </Badge>
                        </TableCell>
                        <TableCell>
                          <Badge variant={getDirectionBadgeVariant(o.direction)}>
                            {o.direction}
                          </Badge>
                        </TableCell>
                        <TableCell className="font-mono-num text-right text-xs">
                          {formatPrice(o.price_high, digits)}
                        </TableCell>
                        <TableCell className="font-mono-num text-right text-xs text-[#8fa1bb]">
                          {o.price_low !== null && o.price_low !== undefined
                            ? formatPrice(o.price_low, digits)
                            : "—"}
                        </TableCell>
                        <TableCell className="font-mono-num text-[11px] text-[#8fa1bb] whitespace-nowrap">
                          {formatUTC(formedAt)}
                        </TableCell>
                        <TableCell className="font-mono-num text-[11px] text-[#e5edf8] whitespace-nowrap">
                          {formatUTC(availableAt)}
                        </TableCell>
                        <TableCell className="font-mono-num text-right text-[11px] text-[#14b8a6]">
                          {formatTimestampDiff(formedAt, availableAt)}
                        </TableCell>
                        <TableCell className="font-mono-num text-[11px] text-[#8fa1bb]">
                          {summarizeMetadata(o)}
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

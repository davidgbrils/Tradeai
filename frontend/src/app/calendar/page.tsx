"use client";

import * as React from "react";
import { useQuery } from "@tanstack/react-query";
import {
  CalendarClock,
  Clock,
  RefreshCw,
  Search,
  ShieldAlert,
  TriangleAlert,
} from "lucide-react";
import { apiRequest } from "@/lib/api";
import type { EconomicEvent } from "@/lib/types";
import { cn, formatUTC } from "@/lib/utils";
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

interface CalendarFreshness {
  data_fresh: boolean;
  last_updated_utc: string | null;
  checked_at_utc?: string;
  age_hours: number | null;
  max_age_hours?: number;
  event_count: number;
  reason: string;
}

interface IntelligenceFreshnessEnvelope {
  data_warning?: string;
  calendar_freshness?: CalendarFreshness;
}

const SYMBOLS = ["ALL", "EURUSD", "GBPUSD", "USDJPY", "XAUUSD"] as const;
const IMPACTS = ["LOW", "MEDIUM", "HIGH"] as const;

type BlackoutState = "BLACKOUT_ACTIVE" | "UPCOMING" | "PASSED";

function impactVariant(impact: EconomicEvent["impact"]): BadgeVariant {
  if (impact === "HIGH") return "crimson";
  if (impact === "MEDIUM") return "amber";
  return "blue";
}

function computeBlackoutState(
  ev: EconomicEvent,
  nowMs: number
): { state: BlackoutState; deltaMin: number } {
  const eventMs = new Date(ev.timestamp_utc).getTime();
  if (!Number.isFinite(eventMs)) return { state: "UPCOMING", deltaMin: 0 };
  const startMs = eventMs - ev.blackout_minutes_before * 60_000;
  const endMs = eventMs + ev.blackout_minutes_after * 60_000;
  if (nowMs >= startMs && nowMs <= endMs) {
    return { state: "BLACKOUT_ACTIVE", deltaMin: Math.round((eventMs - nowMs) / 60_000) };
  }
  if (nowMs < startMs) {
    return { state: "UPCOMING", deltaMin: Math.round((eventMs - nowMs) / 60_000) };
  }
  return { state: "PASSED", deltaMin: Math.round((nowMs - eventMs) / 60_000) };
}

function formatRelativeMinutes(min: number, state: BlackoutState): string {
  const abs = Math.abs(min);
  const label =
    abs < 60
      ? `${abs}m`
      : abs < 1440
        ? `${Math.floor(abs / 60)}h ${abs % 60}m`
        : `${Math.floor(abs / 1440)}d ${Math.floor((abs % 1440) / 60)}h`;
  if (state === "BLACKOUT_ACTIVE") {
    return min >= 0 ? `Event in ${label}` : `${label} post-event`;
  }
  if (state === "UPCOMING") return `in ${label}`;
  return `${label} ago`;
}

export default function CalendarPage() {
  const [symbol, setSymbol] = React.useState<string>("ALL");
  const [minImpact, setMinImpact] = React.useState<string>("LOW");
  const [currencyFilter, setCurrencyFilter] = React.useState<string>("ALL");
  const [search, setSearch] = React.useState("");
  const [nowMs, setNowMs] = React.useState<number | null>(null);

  React.useEffect(() => {
    setNowMs(Date.now());
    const id = window.setInterval(() => setNowMs(Date.now()), 30_000);
    return () => window.clearInterval(id);
  }, []);

  const calendarQuery = useQuery({
    queryKey: ["market", "calendar", symbol, minImpact],
    queryFn: () =>
      apiRequest<EconomicEvent[]>("/market/calendar", {
        query: {
          symbol: symbol === "ALL" ? undefined : symbol,
          min_impact: minImpact,
          limit: 200,
        },
      }),
    refetchInterval: 60_000,
  });

  const freshnessQuery = useQuery({
    queryKey: ["market", "intelligence", "freshness"],
    queryFn: () =>
      apiRequest<IntelligenceFreshnessEnvelope>("/market/intelligence", {
        query: { symbol: "EURUSD" },
      }),
    staleTime: 60_000,
  });

  const events = React.useMemo(
    () => calendarQuery.data ?? [],
    [calendarQuery.data]
  );

  const currencies = React.useMemo(() => {
    const set = new Set<string>();
    for (const ev of events) {
      if (ev.currency) set.add(ev.currency.toUpperCase());
    }
    return ["ALL", ...Array.from(set).sort()];
  }, [events]);

  const filtered = React.useMemo(() => {
    const q = search.trim().toLowerCase();
    return events.filter((ev) => {
      if (currencyFilter !== "ALL" && ev.currency.toUpperCase() !== currencyFilter) {
        return false;
      }
      if (!q) return true;
      return (
        ev.title.toLowerCase().includes(q) ||
        ev.currency.toLowerCase().includes(q) ||
        ev.source.toLowerCase().includes(q)
      );
    });
  }, [events, currencyFilter, search]);

  const hasSynthetic = React.useMemo(
    () =>
      events.length === 0 ||
      events.some((ev) => ev.source.toUpperCase().includes("SYNTHETIC")),
    [events]
  );

  const stats = React.useMemo(() => {
    let highCount = 0;
    let activeBlackouts = 0;
    let nextEvent: EconomicEvent | null = null;
    let nextTs = Infinity;
    for (const ev of events) {
      if (ev.impact === "HIGH") highCount += 1;
      if (nowMs !== null) {
        const b = computeBlackoutState(ev, nowMs);
        if (b.state === "BLACKOUT_ACTIVE" && ev.impact === "HIGH") {
          activeBlackouts += 1;
        }
        const ts = new Date(ev.timestamp_utc).getTime();
        if (Number.isFinite(ts) && ts >= nowMs && ts < nextTs) {
          nextTs = ts;
          nextEvent = ev;
        }
      }
    }
    return { total: events.length, highCount, activeBlackouts, nextEvent };
  }, [events, nowMs]);

  const freshness = freshnessQuery.data?.calendar_freshness;

  return (
    <div className="space-y-5 p-4 sm:p-6">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <CalendarClock className="h-5 w-5 text-[#14b8a6]" />
            <h1 className="text-xl font-semibold tracking-tight text-[#e5edf8]">
              Economic Calendar
            </h1>
            {hasSynthetic && (
              <Badge variant="amber">SYNTHETIC_SEED_DATA</Badge>
            )}
          </div>
          <p className="mt-1 text-xs text-[#8fa1bb]">
            Scheduled macroeconomic releases with UTC timestamps and AEGIS news-blackout windows.
          </p>
        </div>

        <Button
          variant="outline"
          size="sm"
          onClick={() => {
            void calendarQuery.refetch();
            void freshnessQuery.refetch();
          }}
          disabled={calendarQuery.isFetching}
        >
          <RefreshCw
            className={cn("h-3.5 w-3.5", calendarQuery.isFetching && "animate-spin")}
          />
          Refresh
        </Button>
      </div>

      {/* Explicit Data Disclosure */}
      <Alert variant="warning" title="Data Source Disclosure — Economic Calendar">
        {freshnessQuery.data?.data_warning ??
          "Economic calendar uses SYNTHETIC_SEED_DATA unless an external live calendar feed is configured. Do not treat seeded release timestamps or forecast values as live macroeconomic events."}
        {freshness && (
          <div className="mt-1.5 flex flex-wrap items-center gap-3 text-[11px] text-[#e5edf8]">
            <span>
              Feed Fresh:{" "}
              <strong
                className={
                  freshness.data_fresh ? "text-[#6ee7b7]" : "text-[#fca5a5]"
                }
              >
                {freshness.data_fresh ? "YES" : "STALE"}
              </strong>
            </span>
            <span className="font-mono-num">
              Age:{" "}
              {freshness.age_hours != null
                ? `${freshness.age_hours.toFixed(2)}h`
                : "—"}
            </span>
            <span>Reason: {freshness.reason}</span>
          </div>
        )}
      </Alert>

      {/* KPI Strip */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Card>
          <CardContent className="p-4">
            <div className="text-[11px] uppercase tracking-wider text-[#8fa1bb]">
              Events Loaded
            </div>
            <div className="font-mono-num mt-1.5 text-2xl font-semibold text-[#e5edf8]">
              {calendarQuery.isLoading ? "—" : stats.total}
            </div>
            <p className="mt-0.5 text-[11px] text-[#8fa1bb]">
              Live from /api/v1/market/calendar
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="p-4">
            <div className="flex items-center justify-between text-[11px] uppercase tracking-wider text-[#8fa1bb]">
              <span>High Impact</span>
              <TriangleAlert className="h-3.5 w-3.5 text-[#ef4444]" />
            </div>
            <div className="font-mono-num mt-1.5 text-2xl font-semibold text-[#ef4444]">
              {calendarQuery.isLoading ? "—" : stats.highCount}
            </div>
            <p className="mt-0.5 text-[11px] text-[#8fa1bb]">
              Triggers AEGIS blackout protection
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="p-4">
            <div className="flex items-center justify-between text-[11px] uppercase tracking-wider text-[#8fa1bb]">
              <span>Active Blackouts</span>
              <ShieldAlert className="h-3.5 w-3.5 text-[#f59e0b]" />
            </div>
            <div
              className={cn(
                "font-mono-num mt-1.5 text-2xl font-semibold",
                stats.activeBlackouts > 0 ? "text-[#ef4444]" : "text-[#10b981]"
              )}
            >
              {calendarQuery.isLoading ? "—" : stats.activeBlackouts}
            </div>
            <p className="mt-0.5 text-[11px] text-[#8fa1bb]">
              HIGH-impact windows active right now
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="p-4">
            <div className="flex items-center justify-between text-[11px] uppercase tracking-wider text-[#8fa1bb]">
              <span>Next Upcoming</span>
              <Clock className="h-3.5 w-3.5 text-[#3b82f6]" />
            </div>
            {stats.nextEvent ? (
              <>
                <div className="mt-1.5 truncate text-sm font-semibold text-[#e5edf8]">
                  {stats.nextEvent.currency} · {stats.nextEvent.title}
                </div>
                <p className="font-mono-num mt-0.5 text-[11px] text-[#8fa1bb]">
                  {formatUTC(stats.nextEvent.timestamp_utc, {
                    includeSeconds: false,
                  })}
                </p>
              </>
            ) : (
              <>
                <div className="mt-1.5 text-sm font-semibold text-[#8fa1bb]">
                  None upcoming
                </div>
                <p className="mt-0.5 text-[11px] text-[#8fa1bb]">
                  All seeded events are in the past or filtered out
                </p>
              </>
            )}
          </CardContent>
        </Card>
      </div>

      {/* Filters */}
      <Card>
        <CardContent className="flex flex-wrap items-end gap-3 p-3.5">
          <div className="w-40">
            <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
              Symbol Pair
            </label>
            <Select
              value={symbol}
              onChange={(e) => {
                setSymbol(e.target.value);
                setCurrencyFilter("ALL");
              }}
            >
              {SYMBOLS.map((sym) => (
                <option key={sym} value={sym}>
                  {sym === "ALL" ? "All Currencies" : sym}
                </option>
              ))}
            </Select>
          </div>

          <div className="w-40">
            <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
              Min Impact
            </label>
            <Select
              value={minImpact}
              onChange={(e) => setMinImpact(e.target.value)}
            >
              {IMPACTS.map((imp) => (
                <option key={imp} value={imp}>
                  {imp}+
                </option>
              ))}
            </Select>
          </div>

          <div className="min-w-[200px] flex-1">
            <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
              Search
            </label>
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[#8fa1bb]" />
              <Input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Filter event title, currency, source..."
                className="pl-8 text-xs"
              />
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-1">
            {currencies.map((ccy) => (
              <button
                key={ccy}
                type="button"
                onClick={() => setCurrencyFilter(ccy)}
                className={cn(
                  "rounded border px-2 py-1 text-[11px] font-mono transition-colors",
                  currencyFilter === ccy
                    ? "border-[#14b8a6]/50 bg-[#14b8a6]/15 text-[#5eead4]"
                    : "border-[#25334a] bg-[#0e1522] text-[#8fa1bb] hover:text-[#e5edf8]"
                )}
              >
                {ccy}
              </button>
            ))}
          </div>
        </CardContent>
      </Card>

      {/* Events Table */}
      <Card className="overflow-hidden">
        <CardHeader className="flex flex-row items-center justify-between py-3">
          <div>
            <CardTitle>Scheduled Releases & Blackout Windows</CardTitle>
            <CardDescription>
              Showing {filtered.length} event(s) · Point-in-time redaction enforced in backtests
            </CardDescription>
          </div>
          <span className="font-mono-num text-[11px] text-[#8fa1bb]">
            Now: {nowMs !== null ? formatUTC(nowMs, { includeSeconds: false }) : "—"}
          </span>
        </CardHeader>

        {calendarQuery.isLoading ? (
          <CardContent className="space-y-2.5 p-5">
            {Array.from({ length: 7 }).map((_, i) => (
              <Skeleton key={i} className="h-9 w-full" />
            ))}
          </CardContent>
        ) : calendarQuery.isError ? (
          <CardContent className="p-5">
            <Alert variant="danger" title="Calendar Endpoint Unavailable">
              {calendarQuery.error instanceof Error
                ? calendarQuery.error.message
                : "Could not load /api/v1/market/calendar."}
            </Alert>
          </CardContent>
        ) : filtered.length === 0 ? (
          <CardContent className="p-5">
            <EmptyState
              title="No matching economic events"
              description="Try relaxing your symbol, currency, or minimum impact filters."
            />
          </CardContent>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Scheduled (UTC)</TableHead>
                <TableHead>CCY</TableHead>
                <TableHead>Impact</TableHead>
                <TableHead>Event</TableHead>
                <TableHead className="text-right">Forecast</TableHead>
                <TableHead className="text-right">Previous</TableHead>
                <TableHead className="text-right">Actual</TableHead>
                <TableHead>Blackout Window</TableHead>
                <TableHead>Source</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {filtered.map((ev) => {
                const { state, deltaMin } =
                  nowMs !== null
                    ? computeBlackoutState(ev, nowMs)
                    : { state: "PASSED" as const, deltaMin: 0 };
                const isSyntheticRow = ev.source
                  .toUpperCase()
                  .includes("SYNTHETIC");
                return (
                  <TableRow
                    key={ev.event_id}
                    className={cn(
                      state === "BLACKOUT_ACTIVE" &&
                        ev.impact === "HIGH" &&
                        "bg-[#ef4444]/8"
                    )}
                  >
                    <TableCell className="font-mono-num whitespace-nowrap text-[#e5edf8]">
                      {formatUTC(ev.timestamp_utc, { includeSeconds: false })}
                      <div className="text-[10px] text-[#8fa1bb]">
                        {formatRelativeMinutes(deltaMin, state)}
                      </div>
                    </TableCell>
                    <TableCell>
                      <Badge variant="default" className="font-mono">
                        {ev.currency}
                      </Badge>
                    </TableCell>
                    <TableCell>
                      <Badge variant={impactVariant(ev.impact)}>
                        {ev.impact}
                      </Badge>
                    </TableCell>
                    <TableCell className="font-medium text-[#e5edf8]">
                      {ev.title}
                    </TableCell>
                    <TableCell className="font-mono-num text-right text-[#8fa1bb]">
                      {ev.forecast ?? "—"}
                    </TableCell>
                    <TableCell className="font-mono-num text-right text-[#8fa1bb]">
                      {ev.previous ?? "—"}
                    </TableCell>
                    <TableCell className="font-mono-num text-right font-medium text-[#e5edf8]">
                      {ev.actual ?? "—"}
                    </TableCell>
                    <TableCell>
                      <div className="flex flex-col items-start gap-1">
                        <Badge
                          variant={
                            state === "BLACKOUT_ACTIVE"
                              ? "crimson"
                              : state === "UPCOMING"
                                ? "teal"
                                : "outline"
                          }
                        >
                          {state === "BLACKOUT_ACTIVE"
                            ? "ACTIVE BLACKOUT"
                            : state === "UPCOMING"
                              ? "UPCOMING"
                              : "PASSED"}
                        </Badge>
                        <span className="font-mono-num text-[10px] text-[#8fa1bb]">
                          -{ev.blackout_minutes_before}m / +
                          {ev.blackout_minutes_after}m
                        </span>
                      </div>
                    </TableCell>
                    <TableCell>
                      <Badge variant={isSyntheticRow ? "amber" : "outline"}>
                        {ev.source}
                      </Badge>
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        )}
      </Card>
    </div>
  );
}

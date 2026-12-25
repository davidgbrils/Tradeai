"use client";

import * as React from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  Bot,
  Cpu,
  Database,
  HardDrive,
  Radio,
  RefreshCw,
  Server,
  ShieldCheck,
  Timer,
} from "lucide-react";
import { api, apiRequest, ApiError } from "@/lib/api";
import type { EventEnvelope } from "@/lib/types";
import { cn, formatUTC } from "@/lib/utils";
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
import { Switch } from "@/components/ui/switch";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

interface HealthComponentsResponse {
  overall_status: string;
  timestamp_utc: string;
  components: Record<string, Record<string, unknown>>;
}

interface ComponentCardView {
  key: string;
  title: string;
  status: string;
  detail: string;
  icon: React.ComponentType<{ className?: string }>;
}

function badgeForStatus(
  status: string
): "emerald" | "amber" | "crimson" | "outline" | "blue" {
  const s = status.toUpperCase();
  if (s === "OK" || s === "ONLINE" || s === "CONNECTED" || s === "RUNNING" || s === "HEALTHY") {
    return "emerald";
  }
  if (s === "DEGRADED" || s === "PAUSED" || s === "PARTIAL" || s === "UNKNOWN") {
    return "amber";
  }
  if (s === "OFFLINE" || s === "ERROR" || s === "FAIL" || s === "DISCONNECTED" || s === "STOPPED") {
    return "crimson";
  }
  return "blue";
}

function buildComponentViews(
  baseStatus: string,
  components: Record<string, Record<string, unknown>>
): ComponentCardView[] {
  const db = components.database ?? {};
  const duck = components.duckdb_parquet ?? {};
  const mt5 = components.broker_mt5 ?? {};
  const llm = components.llm_gateway ?? {};
  const bus = components.event_bus ?? {};
  const sched = components.scheduler ?? {};
  const agents = components.agents ?? {};
  const risk = components.risk_engine ?? {};

  return [
    {
      key: "fastapi",
      title: "FastAPI Runtime",
      status: baseStatus.toUpperCase() || "UNKNOWN",
      detail: "Control plane HTTP + WebSocket API",
      icon: Server,
    },
    {
      key: "sqlite",
      title: "SQLite WAL",
      status: String(db.status ?? "UNKNOWN"),
      detail: db.journal_mode
        ? `mode=${String(db.journal_mode)} · latency=${String(db.latency_ms ?? "—")}ms`
        : "Operational transactional store",
      icon: Database,
    },
    {
      key: "duckdb",
      title: "DuckDB / Parquet",
      status: String(duck.status ?? "UNKNOWN"),
      detail: `${String(duck.datasets_count ?? 0)} datasets indexed`,
      icon: HardDrive,
    },
    {
      key: "mt5",
      title: "MT5 Adapter",
      status: mt5.connected ? "ONLINE" : String(mt5.status ?? "OFFLINE"),
      detail: mt5.connected
        ? "Terminal connected"
        : "Bridge disconnected (demo/live gated)",
      icon: Activity,
    },
    {
      key: "llm",
      title: "NineRouter Gateway",
      status: String(llm.status ?? "OFFLINE"),
      detail: `url=${String(llm.base_url ?? "—")} · circuit=${String(llm.circuit_state ?? "CLOSED")}`,
      icon: Cpu,
    },
    {
      key: "event_bus",
      title: "EventBus",
      status: "ONLINE",
      detail: `published=${String(bus.published_count ?? bus.total_published ?? 0)} · subs=${String(bus.subscriber_count ?? 0)}`,
      icon: Radio,
    },
    {
      key: "scheduler",
      title: "Scheduler",
      status: sched.running ? "RUNNING" : "STOPPED",
      detail: `${Array.isArray(sched.jobs) ? sched.jobs.length : 0} scheduled jobs`,
      icon: Timer,
    },
    {
      key: "atlas",
      title: "ATLAS Multi-Agent",
      status: Number(agents.total_registered ?? 0) >= 31 ? "ONLINE" : "DEGRADED",
      detail: `${String(agents.total_registered ?? 0)} agents registered · kill_switch=${String(Boolean(risk.kill_switch_active))}`,
      icon: Bot,
    },
  ];
}

export default function SystemHealthPage() {
  const [autoRefresh, setAutoRefresh] = React.useState(true);
  const [eventTypeFilter, setEventTypeFilter] = React.useState("ALL");

  const healthQuery = useQuery({
    queryKey: ["health", "base"],
    queryFn: () => api.health.get(),
    refetchInterval: autoRefresh ? 10_000 : false,
  });

  const componentsQuery = useQuery({
    queryKey: ["health", "components"],
    queryFn: () => apiRequest<HealthComponentsResponse>("/health/components"),
    refetchInterval: autoRefresh ? 10_000 : false,
  });

  const eventsQuery = useQuery({
    queryKey: ["health", "events"],
    queryFn: () => apiRequest<EventEnvelope[]>("/health/events", { query: { limit: 80 } }),
    refetchInterval: autoRefresh ? 8_000 : false,
  });

  const views = React.useMemo(
    () =>
      buildComponentViews(
        healthQuery.data?.status ?? componentsQuery.data?.overall_status ?? "OFFLINE",
        componentsQuery.data?.components ?? {}
      ),
    [healthQuery.data, componentsQuery.data]
  );

  const eventTypes = React.useMemo(() => {
    const set = new Set<string>();
    for (const ev of eventsQuery.data ?? []) {
      set.add(ev.event_type);
    }
    return Array.from(set).sort();
  }, [eventsQuery.data]);

  const filteredEvents = React.useMemo(() => {
    const list = eventsQuery.data ?? [];
    if (eventTypeFilter === "ALL") return list;
    return list.filter((e) => e.event_type === eventTypeFilter);
  }, [eventsQuery.data, eventTypeFilter]);

  const overallStatus = String(
    healthQuery.data?.status ?? componentsQuery.data?.overall_status ?? "OFFLINE"
  ).toUpperCase();

  return (
    <div className="mx-auto flex max-w-[1600px] flex-col gap-5 p-4 lg:p-6">
      {/* Header */}
      <div className="flex flex-col gap-3 border-b border-[#25334a] pb-4 lg:flex-row lg:items-center lg:justify-between">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <Activity className="h-5 w-5 text-[#14b8a6]" />
            <h1 className="text-xl font-semibold tracking-tight text-[#e5edf8]">
              System Health
            </h1>
            <Badge variant={badgeForStatus(overallStatus)}>
              <ShieldCheck className="h-3 w-3" />
              {overallStatus}
            </Badge>
            {healthQuery.data?.account_mode && (
              <Badge variant="blue">{healthQuery.data.account_mode}</Badge>
            )}
          </div>
          <p className="text-xs text-[#8fa1bb]">
            Real-time component matrix covering FastAPI, SQLite WAL, DuckDB/Parquet, MT5 adapter, NineRouter, EventBus, Scheduler, and ATLAS.
          </p>
        </div>

        <div className="flex items-center gap-3">
          <div className="flex items-center gap-2 text-xs text-[#8fa1bb]">
            <Switch checked={autoRefresh} onCheckedChange={setAutoRefresh} />
            <span>Auto-refresh (10s)</span>
          </div>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => {
              void healthQuery.refetch();
              void componentsQuery.refetch();
              void eventsQuery.refetch();
            }}
          >
            <RefreshCw
              className={cn(
                "h-3.5 w-3.5",
                (healthQuery.isFetching || componentsQuery.isFetching) && "animate-spin"
              )}
            />
            Refresh
          </Button>
        </div>
      </div>

      {(healthQuery.isError || componentsQuery.isError) && (
        <Alert variant="danger" title="Backend health endpoint unreachable">
          {healthQuery.error instanceof ApiError
            ? healthQuery.error.message
            : componentsQuery.error instanceof ApiError
              ? componentsQuery.error.message
              : "Check that FastAPI is running on the configured API URL."}
        </Alert>
      )}

      {/* Component Matrix */}
      {componentsQuery.isLoading ? (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {Array.from({ length: 8 }).map((_, i) => (
            <Skeleton key={i} className="h-28 w-full" />
          ))}
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {views.map((comp) => {
            const Icon = comp.icon;
            return (
              <Card key={comp.key}>
                <CardContent className="space-y-2 p-4">
                  <div className="flex items-center justify-between gap-2">
                    <span className="flex items-center gap-2 text-xs font-semibold text-[#e5edf8]">
                      <Icon className="h-4 w-4 text-[#14b8a6]" />
                      {comp.title}
                    </span>
                    <Badge variant={badgeForStatus(comp.status)}>{comp.status}</Badge>
                  </div>
                  <p className="font-mono-num text-[11px] leading-relaxed text-[#8fa1bb]">
                    {comp.detail}
                  </p>
                </CardContent>
              </Card>
            );
          })}
        </div>
      )}

      {/* System Events Stream */}
      <Card>
        <CardHeader className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <CardTitle>Recent system_events Stream</CardTitle>
            <CardDescription>
              Last check: {formatUTC(componentsQuery.data?.timestamp_utc ?? healthQuery.data?.timestamp_utc)}
            </CardDescription>
          </div>
          <div className="w-60">
            <Select
              aria-label="Filter event type"
              value={eventTypeFilter}
              onChange={(e) => setEventTypeFilter(e.target.value)}
            >
              <option value="ALL">All Event Types ({eventsQuery.data?.length ?? 0})</option>
              {eventTypes.map((et) => (
                <option key={et} value={et}>
                  {et}
                </option>
              ))}
            </Select>
          </div>
        </CardHeader>
        <CardContent className="p-0">
          {eventsQuery.isLoading ? (
            <div className="space-y-2 p-4">
              <Skeleton className="h-10 w-full" />
              <Skeleton className="h-10 w-full" />
            </div>
          ) : filteredEvents.length === 0 ? (
            <div className="p-6">
              <EmptyState
                title="No system events recorded"
                description="Events emitted by EventBus, ATLAS, risk gating, and brokers appear here."
              />
            </div>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Seq</TableHead>
                  <TableHead>Time (UTC)</TableHead>
                  <TableHead>Event Type</TableHead>
                  <TableHead>Agent</TableHead>
                  <TableHead>Symbol</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Error Code</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {filteredEvents.map((ev) => (
                  <TableRow key={ev.event_id}>
                    <TableCell className="font-mono-num text-[#8fa1bb]">
                      #{ev.sequence_number}
                    </TableCell>
                    <TableCell className="font-mono-num text-[#8fa1bb]">
                      {formatUTC(ev.timestamp_utc, { includeDate: false })}
                    </TableCell>
                    <TableCell className="font-mono-num font-medium text-[#5eead4]">
                      {ev.event_type}
                    </TableCell>
                    <TableCell className="font-mono-num text-[#e5edf8]">
                      {ev.agent_id ?? "—"}
                    </TableCell>
                    <TableCell className="font-mono-num text-[#93c5fd]">
                      {ev.symbol ?? "—"}
                    </TableCell>
                    <TableCell>
                      <Badge variant={badgeForStatus(ev.status)}>{ev.status}</Badge>
                    </TableCell>
                    <TableCell className="font-mono-num text-[#fca5a5]">
                      {ev.error_code ?? "—"}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

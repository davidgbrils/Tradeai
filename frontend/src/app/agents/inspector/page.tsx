"use client";

import * as React from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  Building2,
  Cpu,
  HeartPulse,
  Lock,
  MessagesSquare,
  RefreshCw,
  SearchCode,
  ShieldCheck,
  Workflow,
} from "lucide-react";
import { api, apiRequest, ApiError } from "@/lib/api";
import type { AgentDefinition } from "@/lib/types";
import { cn, formatDuration, formatUTC } from "@/lib/utils";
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
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

interface AgentRunRow {
  run_id: string;
  agent_id: string;
  task_id: string | null;
  workflow_run_id: string | null;
  status: string;
  state_before: string;
  state_after: string;
  latency_ms: number | null;
  model_id: string | null;
  summary: string;
  started_at: string | null;
  completed_at: string | null;
}

interface AgentTaskRow {
  task_id: string;
  correlation_id: string | null;
  workflow_run_id: string | null;
  agent_id: string;
  task_type: string;
  status: string;
  priority: number;
  input_payload: Record<string, unknown>;
  output_payload: Record<string, unknown> | null;
  error_message: string | null;
  created_at: string | null;
  completed_at: string | null;
}

interface AgentMessageRow {
  message_id?: string;
  event_id?: string;
  sender_agent_id?: string;
  recipient_agent_id?: string | null;
  agent_id?: string | null;
  channel?: string;
  message_type?: string;
  content?: string;
  structured_payload?: Record<string, unknown>;
  payload?: Record<string, unknown>;
  timestamp_utc?: string | null;
}

const REDACTED_KEYS = new Set([
  "chain_of_thought",
  "reasoning_content",
  "thinking",
  "private_reasoning",
  "raw_thoughts",
  "thought",
]);

function stripPrivateReasoning(value: unknown): unknown {
  if (value === null || value === undefined) return value;
  if (typeof value === "string") {
    return value.replace(/<think>[\s\S]*?<\/think>/gi, "[redacted]").trim();
  }
  if (Array.isArray(value)) {
    return value.map(stripPrivateReasoning);
  }
  if (typeof value === "object") {
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(value as Record<string, unknown>)) {
      if (REDACTED_KEYS.has(k.toLowerCase())) continue;
      out[k] = stripPrivateReasoning(v);
    }
    return out;
  }
  return value;
}

function formatHeartbeatAge(iso: string | null | undefined, nowMs: number): string {
  if (!iso) return "No heartbeat";
  const ts = new Date(iso).getTime();
  if (Number.isNaN(ts)) return "Unknown";
  const diffSec = Math.max(0, Math.floor((nowMs - ts) / 1000));
  if (diffSec < 60) return `${diffSec}s ago`;
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)}m ${diffSec % 60}s ago`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)}h ago`;
  return `${Math.floor(diffSec / 86400)}d ago`;
}

function stateBadgeVariant(
  state: string
): "teal" | "blue" | "emerald" | "amber" | "crimson" | "outline" {
  if (state === "ERROR" || state === "BLOCKED") return "crimson";
  if (state === "DEGRADED" || state === "WAITING") return "amber";
  if (state === "COMPLETED" || state === "MONITORING") return "emerald";
  if (state === "WORKING" || state === "ANALYZING" || state === "EXECUTING") return "blue";
  if (state === "IDLE") return "teal";
  return "outline";
}

export default function AgentInspectorPage() {
  const [selectedId, setSelectedId] = React.useState<string>("M00_ATLAS");
  const [nowMs, setNowMs] = React.useState<number>(() => Date.now());

  React.useEffect(() => {
    const id = window.setInterval(() => setNowMs(Date.now()), 5_000);
    return () => window.clearInterval(id);
  }, []);

  const agentsQuery = useQuery({
    queryKey: ["agents", "list"],
    queryFn: () => api.agents.list(),
    refetchInterval: 15_000,
  });

  const detailQuery = useQuery({
    queryKey: ["agents", "detail", selectedId],
    queryFn: () =>
      apiRequest<AgentDefinition & { config?: Record<string, unknown> }>(
        `/agents/${encodeURIComponent(selectedId)}`
      ),
    enabled: Boolean(selectedId),
    refetchInterval: 15_000,
  });

  const runsQuery = useQuery({
    queryKey: ["agents", "runs", selectedId],
    queryFn: () =>
      apiRequest<AgentRunRow[]>("/agents/runs", {
        query: { agent_id: selectedId, limit: 30 },
      }),
    enabled: Boolean(selectedId),
  });

  const tasksQuery = useQuery({
    queryKey: ["agents", "tasks"],
    queryFn: () =>
      apiRequest<AgentTaskRow[]>("/agents/tasks", { query: { limit: 150 } }),
  });

  const messagesQuery = useQuery({
    queryKey: ["agents", "messages"],
    queryFn: () =>
      apiRequest<AgentMessageRow[]>("/agents/messages", {
        query: { limit: 150 },
      }),
  });

  const agents = React.useMemo(() => {
    const list = agentsQuery.data ?? [];
    return [...list].sort((a, b) => {
      if (a.agent_id === "M00_ATLAS") return -1;
      if (b.agent_id === "M00_ATLAS") return 1;
      return a.agent_id.localeCompare(b.agent_id);
    });
  }, [agentsQuery.data]);

  const activeAgent = detailQuery.data ?? agents.find((a) => a.agent_id === selectedId) ?? null;

  const agentTasks = React.useMemo(
    () => (tasksQuery.data ?? []).filter((t) => t.agent_id === selectedId),
    [tasksQuery.data, selectedId]
  );

  const agentMessages = React.useMemo(
    () =>
      (messagesQuery.data ?? []).filter((m) => {
        const sender = m.sender_agent_id ?? m.agent_id ?? "";
        const recip = m.recipient_agent_id ?? "";
        return sender === selectedId || recip === selectedId;
      }),
    [messagesQuery.data, selectedId]
  );

  const structuredFindings = React.useMemo(() => {
    const findings: Array<{
      id: string;
      source: "run" | "task";
      timestamp: string | null;
      status: string;
      title: string;
      data: unknown;
    }> = [];
    for (const run of runsQuery.data ?? []) {
      if (run.summary) {
        findings.push({
          id: run.run_id,
          source: "run",
          timestamp: run.completed_at ?? run.started_at,
          status: run.status,
          title: `${run.state_before} → ${run.state_after}`,
          data: stripPrivateReasoning(run.summary),
        });
      }
    }
    for (const task of agentTasks) {
      if (task.output_payload && Object.keys(task.output_payload).length > 0) {
        findings.push({
          id: task.task_id,
          source: "task",
          timestamp: task.completed_at ?? task.created_at,
          status: task.status,
          title: task.task_type,
          data: stripPrivateReasoning(task.output_payload),
        });
      }
    }
    return findings.slice(0, 20);
  }, [runsQuery.data, agentTasks]);

  const refreshAll = () => {
    void agentsQuery.refetch();
    void detailQuery.refetch();
    void runsQuery.refetch();
    void tasksQuery.refetch();
    void messagesQuery.refetch();
  };

  return (
    <div className="mx-auto flex max-w-[1600px] flex-col gap-5 p-4 lg:p-6">
      {/* Header */}
      <div className="flex flex-col gap-3 border-b border-[#25334a] pb-4 lg:flex-row lg:items-center lg:justify-between">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <SearchCode className="h-5 w-5 text-[#14b8a6]" />
            <h1 className="text-xl font-semibold tracking-tight text-[#e5edf8]">
              Agent Inspector
            </h1>
            <Badge variant="outline">Section 30 Telemetry</Badge>
            <Badge variant="emerald">
              <ShieldCheck className="h-3 w-3" />
              No Chain-of-Thought Exposed
            </Badge>
          </div>
          <p className="text-xs text-[#8fa1bb]">
            Inspect metadata, heartbeat age, model routing slot, permissions, recent tasks, communications, and structured findings across all 31 agents.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="w-60">
            <Select
              aria-label="Inspect agent"
              value={selectedId}
              onChange={(e) => setSelectedId(e.target.value)}
            >
              {agents.length === 0 ? (
                <option value="M00_ATLAS">M00_ATLAS</option>
              ) : (
                agents.map((a) => (
                  <option key={a.agent_id} value={a.agent_id}>
                    {a.agent_id} — {a.display_name}
                  </option>
                ))
              )}
            </Select>
          </div>
          <Link href="/office">
            <Button variant="outline" size="sm">
              <Building2 className="h-3.5 w-3.5" />
              Office
            </Button>
          </Link>
          <Link href="/workflows">
            <Button variant="outline" size="sm">
              <Workflow className="h-3.5 w-3.5" />
              Workflows
            </Button>
          </Link>
          <Link href="/agents/comms">
            <Button variant="outline" size="sm">
              <MessagesSquare className="h-3.5 w-3.5" />
              Comms
            </Button>
          </Link>
          <Button variant="ghost" size="sm" onClick={refreshAll}>
            <RefreshCw
              className={cn("h-3.5 w-3.5", detailQuery.isFetching && "animate-spin")}
            />
          </Button>
        </div>
      </div>

      {(agentsQuery.isError || detailQuery.isError) && (
        <Alert variant="danger" title="Error loading agent telemetry">
          {detailQuery.error instanceof ApiError
            ? detailQuery.error.message
            : agentsQuery.error instanceof ApiError
              ? agentsQuery.error.message
              : "Backend unreachable."}
        </Alert>
      )}

      {!activeAgent && agentsQuery.isLoading ? (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-4">
          {Array.from({ length: 4 }).map((_, i) => (
            <Skeleton key={i} className="h-28 w-full" />
          ))}
        </div>
      ) : !activeAgent ? (
        <EmptyState
          title="Agent unavailable"
          description="Ensure the NEXUS backend is running and seeded with the 31-agent roster."
        />
      ) : (
        <>
          {/* Section 30 Overview Metrics */}
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <Card>
              <CardContent className="space-y-1.5 p-4">
                <div className="flex items-center justify-between text-[11px] uppercase tracking-wider text-[#8fa1bb]">
                  <span>Current State</span>
                  <Activity className="h-3.5 w-3.5 text-[#14b8a6]" />
                </div>
                <div className="flex items-center gap-2">
                  <Badge variant={stateBadgeVariant(activeAgent.state)}>
                    {activeAgent.state}
                  </Badge>
                  {activeAgent.is_critical && (
                    <Badge variant="amber">
                      <Lock className="h-2.5 w-2.5" />
                      CRITICAL
                    </Badge>
                  )}
                </div>
                <p className="text-[11px] text-[#8fa1bb]">
                  {activeAgent.enabled ? "Runtime enabled" : "Runtime disabled"} · v{activeAgent.version}
                </p>
              </CardContent>
            </Card>

            <Card>
              <CardContent className="space-y-1.5 p-4">
                <div className="flex items-center justify-between text-[11px] uppercase tracking-wider text-[#8fa1bb]">
                  <span>Heartbeat Age</span>
                  <HeartPulse className="h-3.5 w-3.5 text-[#10b981]" />
                </div>
                <div className="font-mono-num text-lg font-semibold text-[#e5edf8]">
                  {formatHeartbeatAge(activeAgent.last_heartbeat_at, nowMs)}
                </div>
                <p className="font-mono-num text-[10px] text-[#8fa1bb]">
                  {formatUTC(activeAgent.last_heartbeat_at)}
                </p>
              </CardContent>
            </Card>

            <Card>
              <CardContent className="space-y-1.5 p-4">
                <div className="flex items-center justify-between text-[11px] uppercase tracking-wider text-[#8fa1bb]">
                  <span>Model Slot</span>
                  <Cpu className="h-3.5 w-3.5 text-[#3b82f6]" />
                </div>
                <div className="font-mono-num truncate text-sm font-semibold text-[#e5edf8]">
                  {activeAgent.model_id ?? activeAgent.llm_role ?? "Deterministic"}
                </div>
                <p className="text-[11px] text-[#8fa1bb]">
                  Slot: {activeAgent.llm_role ?? "none"} · {activeAgent.runtime_kind}
                </p>
              </CardContent>
            </Card>

            <Card>
              <CardContent className="space-y-1.5 p-4">
                <div className="flex items-center justify-between text-[11px] uppercase tracking-wider text-[#8fa1bb]">
                  <span>Division & Seat</span>
                  <Building2 className="h-3.5 w-3.5 text-[#8fa1bb]" />
                </div>
                <div className="truncate text-sm font-semibold text-[#e5edf8]">
                  {activeAgent.division.replaceAll("_", " ")}
                </div>
                <p className="font-mono-num text-[11px] text-[#8fa1bb]">
                  {activeAgent.room_id ?? "—"} / {activeAgent.seat_id ?? "—"}
                </p>
              </CardContent>
            </Card>
          </div>

          {/* Metadata & Permissions */}
          <Card>
            <CardHeader>
              <CardTitle>
                {activeAgent.agent_id} — {activeAgent.display_name} ({activeAgent.codename})
              </CardTitle>
              <CardDescription>
                {activeAgent.role} · {activeAgent.description}
              </CardDescription>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-4 md:grid-cols-3">
              <div className="space-y-2 rounded-md border border-[#25334a] bg-[#0b111c] p-3">
                <h4 className="text-[11px] font-semibold uppercase tracking-wider text-[#8fa1bb]">
                  Allowed Permissions ({activeAgent.tools_allowed.length})
                </h4>
                {activeAgent.tools_allowed.length === 0 ? (
                  <p className="text-xs text-[#8fa1bb]">No external tools assigned.</p>
                ) : (
                  <div className="flex flex-wrap gap-1.5">
                    {activeAgent.tools_allowed.map((perm) => (
                      <Badge
                        key={perm}
                        variant={perm.includes("order") ? "amber" : "blue"}
                        className="font-mono-num text-[10px]"
                      >
                        {perm}
                      </Badge>
                    ))}
                  </div>
                )}
              </div>

              <div className="space-y-2 rounded-md border border-[#25334a] bg-[#0b111c] p-3">
                <h4 className="text-[11px] font-semibold uppercase tracking-wider text-[#8fa1bb]">
                  Declared Inputs ({activeAgent.inputs.length})
                </h4>
                {activeAgent.inputs.length === 0 ? (
                  <p className="text-xs text-[#8fa1bb]">—</p>
                ) : (
                  <div className="flex flex-wrap gap-1.5">
                    {activeAgent.inputs.map((inp) => (
                      <Badge key={inp} variant="outline" className="text-[10px]">
                        {inp}
                      </Badge>
                    ))}
                  </div>
                )}
              </div>

              <div className="space-y-2 rounded-md border border-[#25334a] bg-[#0b111c] p-3">
                <h4 className="text-[11px] font-semibold uppercase tracking-wider text-[#8fa1bb]">
                  Declared Outputs ({activeAgent.outputs.length})
                </h4>
                {activeAgent.outputs.length === 0 ? (
                  <p className="text-xs text-[#8fa1bb]">—</p>
                ) : (
                  <div className="flex flex-wrap gap-1.5">
                    {activeAgent.outputs.map((out) => (
                      <Badge key={out} variant="teal" className="text-[10px]">
                        {out}
                      </Badge>
                    ))}
                  </div>
                )}
              </div>
            </CardContent>
          </Card>

          {/* Tabs for Tasks, Comms, Findings, Runs */}
          <Tabs defaultValue="findings">
            <TabsList>
              <TabsTrigger value="findings">
                Structured Findings ({structuredFindings.length})
              </TabsTrigger>
              <TabsTrigger value="tasks">
                Recent Tasks ({agentTasks.length})
              </TabsTrigger>
              <TabsTrigger value="comms">
                Communication History ({agentMessages.length})
              </TabsTrigger>
              <TabsTrigger value="runs">
                Run History ({runsQuery.data?.length ?? 0})
              </TabsTrigger>
            </TabsList>

            <TabsContent value="findings">
              <Card>
                <CardContent className="p-4">
                  {structuredFindings.length === 0 ? (
                    <EmptyState
                      title="No structured findings recorded"
                      description="Run an ATLAS cycle from AI Command or trigger a workflow to generate structured outputs for this agent."
                    />
                  ) : (
                    <div className="space-y-3">
                      {structuredFindings.map((item) => (
                        <div
                          key={`${item.source}-${item.id}`}
                          className="rounded-md border border-[#25334a] bg-[#0b111c] p-3"
                        >
                          <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                            <div className="flex items-center gap-2">
                              <Badge variant={item.source === "task" ? "blue" : "teal"}>
                                {item.source.toUpperCase()}
                              </Badge>
                              <span className="text-xs font-semibold text-[#e5edf8]">
                                {item.title}
                              </span>
                              <Badge variant={stateBadgeVariant(item.status)}>
                                {item.status}
                              </Badge>
                            </div>
                            <span className="font-mono-num text-[10px] text-[#8fa1bb]">
                              {formatUTC(item.timestamp)}
                            </span>
                          </div>
                          <pre className="font-mono-num max-h-48 overflow-auto rounded border border-[#25334a]/70 bg-[#111827] p-2.5 text-[11px] text-[#e5edf8]">
                            {typeof item.data === "string"
                              ? item.data
                              : JSON.stringify(item.data, null, 2)}
                          </pre>
                        </div>
                      ))}
                    </div>
                  )}
                </CardContent>
              </Card>
            </TabsContent>

            <TabsContent value="tasks">
              <Card>
                <CardContent className="p-0">
                  {agentTasks.length === 0 ? (
                    <div className="p-5">
                      <EmptyState
                        title="No tasks assigned to this agent"
                        description="Tasks created during orchestration cycles appear here."
                      />
                    </div>
                  ) : (
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Task ID</TableHead>
                          <TableHead>Type</TableHead>
                          <TableHead>Status</TableHead>
                          <TableHead>Correlation</TableHead>
                          <TableHead>Created</TableHead>
                          <TableHead>Error</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {agentTasks.map((task) => (
                          <TableRow key={task.task_id}>
                            <TableCell className="font-mono-num text-[#e5edf8]">
                              {task.task_id.slice(0, 12)}
                            </TableCell>
                            <TableCell>{task.task_type}</TableCell>
                            <TableCell>
                              <Badge variant={stateBadgeVariant(task.status)}>
                                {task.status}
                              </Badge>
                            </TableCell>
                            <TableCell className="font-mono-num text-[#8fa1bb]">
                              {task.correlation_id ? task.correlation_id.slice(0, 12) : "—"}
                            </TableCell>
                            <TableCell className="font-mono-num text-[#8fa1bb]">
                              {formatUTC(task.created_at)}
                            </TableCell>
                            <TableCell className="max-w-xs truncate text-[#fca5a5]">
                              {task.error_message ?? "—"}
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  )}
                </CardContent>
              </Card>
            </TabsContent>

            <TabsContent value="comms">
              <Card>
                <CardContent className="p-4">
                  {agentMessages.length === 0 ? (
                    <EmptyState
                      title="No inter-agent messages recorded"
                      description="Direct coordination messages involving this agent appear here."
                    />
                  ) : (
                    <div className="space-y-2.5">
                      {agentMessages.map((msg, idx) => {
                        const id = msg.message_id ?? msg.event_id ?? `msg-${idx}`;
                        const sender = msg.sender_agent_id ?? msg.agent_id ?? "UNKNOWN";
                        const recipient = msg.recipient_agent_id ?? "BROADCAST";
                        const body =
                          msg.content ??
                          (typeof msg.payload?.content === "string"
                            ? msg.payload.content
                            : JSON.stringify(stripPrivateReasoning(msg.payload ?? {})));
                        return (
                          <div
                            key={id}
                            className="rounded-md border border-[#25334a] bg-[#0b111c] p-3 text-xs"
                          >
                            <div className="mb-1 flex flex-wrap items-center justify-between gap-2">
                              <div className="flex items-center gap-2">
                                <span className="font-mono-num font-semibold text-[#5eead4]">
                                  {sender}
                                </span>
                                <span className="text-[#8fa1bb]">→</span>
                                <span className="font-mono-num font-semibold text-[#93c5fd]">
                                  {recipient}
                                </span>
                                {msg.message_type && (
                                  <Badge variant="outline">{msg.message_type}</Badge>
                                )}
                              </div>
                              <span className="font-mono-num text-[10px] text-[#8fa1bb]">
                                {formatUTC(msg.timestamp_utc)}
                              </span>
                            </div>
                            <p className="text-[#e5edf8]">{String(stripPrivateReasoning(body))}</p>
                          </div>
                        );
                      })}
                    </div>
                  )}
                </CardContent>
              </Card>
            </TabsContent>

            <TabsContent value="runs">
              <Card>
                <CardContent className="p-0">
                  {(runsQuery.data ?? []).length === 0 ? (
                    <div className="p-5">
                      <EmptyState
                        title="No run history yet"
                        description="Completed execution runs for this agent will be listed here."
                      />
                    </div>
                  ) : (
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Run ID</TableHead>
                          <TableHead>Status</TableHead>
                          <TableHead>Transition</TableHead>
                          <TableHead>Latency</TableHead>
                          <TableHead>Model</TableHead>
                          <TableHead>Started</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {(runsQuery.data ?? []).map((run) => (
                          <TableRow key={run.run_id}>
                            <TableCell className="font-mono-num">
                              {run.run_id.slice(0, 12)}
                            </TableCell>
                            <TableCell>
                              <Badge variant={stateBadgeVariant(run.status)}>
                                {run.status}
                              </Badge>
                            </TableCell>
                            <TableCell className="font-mono-num text-[#8fa1bb]">
                              {run.state_before} → {run.state_after}
                            </TableCell>
                            <TableCell className="font-mono-num">
                              {formatDuration(run.latency_ms)}
                            </TableCell>
                            <TableCell className="font-mono-num text-[#8fa1bb]">
                              {run.model_id ?? "deterministic"}
                            </TableCell>
                            <TableCell className="font-mono-num text-[#8fa1bb]">
                              {formatUTC(run.started_at)}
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
        </>
      )}
    </div>
  );
}

"use client";

import * as React from "react";
import { useQuery } from "@tanstack/react-query";
import { KanbanSquare, RefreshCw, Search } from "lucide-react";
import { apiRequest, ApiError } from "@/lib/api";
import { cn, formatDuration, formatUTC } from "@/lib/utils";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { EmptyState } from "@/components/ui/empty-state";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";

interface TaskRecord {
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

interface RunLatencyRow {
  task_id: string | null;
  latency_ms: number | null;
}

const BOARD_COLUMNS = [
  { key: "QUEUED", label: "QUEUED", badge: "outline" as const, accent: "border-t-[#8fa1bb]" },
  { key: "RUNNING", label: "RUNNING", badge: "blue" as const, accent: "border-t-[#3b82f6]" },
  { key: "COMPLETED", label: "COMPLETED", badge: "emerald" as const, accent: "border-t-[#10b981]" },
  { key: "FAILED", label: "FAILED", badge: "crimson" as const, accent: "border-t-[#ef4444]" },
  { key: "DEGRADED", label: "DEGRADED", badge: "amber" as const, accent: "border-t-[#f59e0b]" },
];

function mapTaskToColumn(rawStatus: string): string {
  const s = rawStatus.toUpperCase();
  if (s === "QUEUED" || s === "ASSIGNED" || s === "PENDING") return "QUEUED";
  if (s === "RUNNING" || s === "STARTED" || s === "IN_PROGRESS") return "RUNNING";
  if (s === "COMPLETED" || s === "OK") return "COMPLETED";
  if (s === "FAILED" || s === "ERROR" || s === "CANCELLED") return "FAILED";
  return "DEGRADED";
}

function extractSymbol(task: TaskRecord): string | null {
  const inSym = task.input_payload?.symbol;
  if (typeof inSym === "string" && inSym.trim()) return inSym.toUpperCase();
  const outSym = task.output_payload?.symbol;
  if (typeof outSym === "string" && outSym.trim()) return outSym.toUpperCase();
  return null;
}

function computeTaskLatencyMs(
  task: TaskRecord,
  runLatencyByTask: Map<string, number>
): number | null {
  const recorded = runLatencyByTask.get(task.task_id);
  if (typeof recorded === "number") return recorded;
  if (task.created_at && task.completed_at) {
    const start = new Date(task.created_at).getTime();
    const end = new Date(task.completed_at).getTime();
    if (!Number.isNaN(start) && !Number.isNaN(end) && end >= start) {
      return end - start;
    }
  }
  return null;
}

export default function AgentTasksPage() {
  const [search, setSearch] = React.useState("");
  const [selectedTask, setSelectedTask] = React.useState<TaskRecord | null>(null);

  const tasksQuery = useQuery({
    queryKey: ["agents", "tasks", "board"],
    queryFn: () =>
      apiRequest<TaskRecord[]>("/agents/tasks", { query: { limit: 250 } }),
    refetchInterval: 8_000,
  });

  const runsQuery = useQuery({
    queryKey: ["agents", "runs", "latencies"],
    queryFn: () =>
      apiRequest<RunLatencyRow[]>("/agents/runs", { query: { limit: 250 } }),
    refetchInterval: 15_000,
  });

  const runLatencyByTask = React.useMemo(() => {
    const map = new Map<string, number>();
    for (const run of runsQuery.data ?? []) {
      if (run.task_id && typeof run.latency_ms === "number") {
        map.set(run.task_id, run.latency_ms);
      }
    }
    return map;
  }, [runsQuery.data]);

  const filteredTasks = React.useMemo(() => {
    const q = search.trim().toLowerCase();
    return (tasksQuery.data ?? []).filter((task) => {
      if (!q) return true;
      const sym = extractSymbol(task) ?? "";
      return (
        task.task_id.toLowerCase().includes(q) ||
        task.agent_id.toLowerCase().includes(q) ||
        task.task_type.toLowerCase().includes(q) ||
        (task.correlation_id ?? "").toLowerCase().includes(q) ||
        sym.toLowerCase().includes(q)
      );
    });
  }, [tasksQuery.data, search]);

  const grouped = React.useMemo(() => {
    const buckets: Record<string, TaskRecord[]> = {
      QUEUED: [],
      RUNNING: [],
      COMPLETED: [],
      FAILED: [],
      DEGRADED: [],
    };
    for (const task of filteredTasks) {
      const col = mapTaskToColumn(task.status);
      const arr = buckets[col];
      if (arr) arr.push(task);
    }
    return buckets;
  }, [filteredTasks]);

  return (
    <div className="mx-auto flex max-w-[1680px] flex-col gap-5 p-4 lg:p-6">
      {/* Header */}
      <div className="flex flex-col gap-3 border-b border-[#25334a] pb-4 lg:flex-row lg:items-center lg:justify-between">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <KanbanSquare className="h-5 w-5 text-[#14b8a6]" />
            <h1 className="text-xl font-semibold tracking-tight text-[#e5edf8]">
              Task Board
            </h1>
            <Badge variant="teal" className="font-mono-num">
              {filteredTasks.length} Tasks
            </Badge>
          </div>
          <p className="text-xs text-[#8fa1bb]">
            Multi-agent orchestration tasks grouped by execution status with correlation ID, latency, agent ID, and symbol.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <div className="relative w-64">
            <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-[#8fa1bb]" />
            <Input
              placeholder="Filter agent, symbol, corr ID..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className="pl-8 text-xs"
            />
          </div>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => {
              void tasksQuery.refetch();
              void runsQuery.refetch();
            }}
          >
            <RefreshCw
              className={cn("h-3.5 w-3.5", tasksQuery.isFetching && "animate-spin")}
            />
          </Button>
        </div>
      </div>

      {tasksQuery.isError && (
        <Alert variant="danger" title="Failed to load tasks">
          {tasksQuery.error instanceof ApiError
            ? tasksQuery.error.message
            : "Backend unreachable."}
        </Alert>
      )}

      {tasksQuery.isLoading ? (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-3 xl:grid-cols-5">
          {BOARD_COLUMNS.map((col) => (
            <Skeleton key={col.key} className="h-80 w-full" />
          ))}
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5">
          {BOARD_COLUMNS.map((col) => {
            const items = grouped[col.key] ?? [];
            return (
              <Card
                key={col.key}
                className={cn("flex min-h-[420px] flex-col border-t-2", col.accent)}
              >
                <CardHeader className="flex flex-row items-center justify-between px-3.5 py-3">
                  <CardTitle className="text-xs tracking-wider">{col.label}</CardTitle>
                  <Badge variant={col.badge} className="font-mono-num">
                    {items.length}
                  </Badge>
                </CardHeader>
                <CardContent className="flex-1 space-y-2.5 overflow-y-auto p-3">
                  {items.length === 0 ? (
                    <EmptyState
                      title={`No ${col.label.toLowerCase()} tasks`}
                      className="border-dashed px-3 py-8"
                    />
                  ) : (
                    items.map((task) => {
                      const symbol = extractSymbol(task);
                      const latencyMs = computeTaskLatencyMs(task, runLatencyByTask);
                      return (
                        <button
                          key={task.task_id}
                          type="button"
                          onClick={() => setSelectedTask(task)}
                          className="w-full rounded-md border border-[#25334a] bg-[#0b111c] p-3 text-left transition-colors hover:border-[#14b8a6]/60 hover:bg-[#172133]/70"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-mono-num text-[11px] font-semibold text-[#5eead4]">
                              {task.agent_id}
                            </span>
                            {symbol && (
                              <Badge variant="blue" className="font-mono-num text-[9px]">
                                {symbol}
                              </Badge>
                            )}
                          </div>
                          <p className="mt-1 truncate text-xs font-medium text-[#e5edf8]">
                            {task.task_type}
                          </p>
                          <div className="mt-2 flex flex-wrap items-center justify-between gap-1 text-[10px] text-[#8fa1bb]">
                            <span className="font-mono-num">
                              corr:{task.correlation_id ? task.correlation_id.slice(0, 8) : "—"}
                            </span>
                            <span className="font-mono-num text-[#e5edf8]">
                              {formatDuration(latencyMs)}
                            </span>
                          </div>
                          {task.error_message && (
                            <p className="mt-1.5 line-clamp-2 rounded bg-[#ef4444]/10 px-1.5 py-1 text-[10px] text-[#fca5a5]">
                              {task.error_message}
                            </p>
                          )}
                          <div className="font-mono-num mt-1.5 text-[10px] text-[#8fa1bb]/80">
                            {formatUTC(task.created_at, { includeDate: false })}
                          </div>
                        </button>
                      );
                    })
                  )}
                </CardContent>
              </Card>
            );
          })}
        </div>
      )}

      {/* Task Detail Dialog */}
      <Dialog
        open={selectedTask !== null}
        onOpenChange={(open) => {
          if (!open) setSelectedTask(null);
        }}
      >
        <DialogContent onClose={() => setSelectedTask(null)}>
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <span className="font-mono-num">{selectedTask?.agent_id}</span>
              <span>— {selectedTask?.task_type}</span>
              {selectedTask && (
                <Badge variant="outline">{selectedTask.status}</Badge>
              )}
            </DialogTitle>
            <DialogDescription className="font-mono-num">
              Task {selectedTask?.task_id} · Correlation{" "}
              {selectedTask?.correlation_id ?? "—"}
            </DialogDescription>
          </DialogHeader>
          {selectedTask && (
            <DialogBody className="space-y-4">
              <div className="grid grid-cols-2 gap-3 text-xs sm:grid-cols-4">
                <div className="rounded border border-[#25334a] bg-[#0b111c] p-2.5">
                  <div className="text-[10px] text-[#8fa1bb]">Symbol</div>
                  <div className="font-mono-num mt-0.5 font-semibold text-[#e5edf8]">
                    {extractSymbol(selectedTask) ?? "—"}
                  </div>
                </div>
                <div className="rounded border border-[#25334a] bg-[#0b111c] p-2.5">
                  <div className="text-[10px] text-[#8fa1bb]">Latency</div>
                  <div className="font-mono-num mt-0.5 font-semibold text-[#e5edf8]">
                    {formatDuration(
                      computeTaskLatencyMs(selectedTask, runLatencyByTask)
                    )}
                  </div>
                </div>
                <div className="rounded border border-[#25334a] bg-[#0b111c] p-2.5">
                  <div className="text-[10px] text-[#8fa1bb]">Priority</div>
                  <div className="font-mono-num mt-0.5 font-semibold text-[#e5edf8]">
                    {selectedTask.priority}
                  </div>
                </div>
                <div className="rounded border border-[#25334a] bg-[#0b111c] p-2.5">
                  <div className="text-[10px] text-[#8fa1bb]">Workflow Run</div>
                  <div className="font-mono-num mt-0.5 truncate font-semibold text-[#e5edf8]">
                    {selectedTask.workflow_run_id?.slice(0, 10) ?? "—"}
                  </div>
                </div>
              </div>

              {selectedTask.error_message && (
                <Alert variant="danger" title="Task Error">
                  {selectedTask.error_message}
                </Alert>
              )}

              <div>
                <h4 className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-[#8fa1bb]">
                  Input Payload
                </h4>
                <pre className="font-mono-num max-h-40 overflow-auto rounded border border-[#25334a] bg-[#0b111c] p-3 text-[11px] text-[#8fa1bb]">
                  {JSON.stringify(selectedTask.input_payload, null, 2)}
                </pre>
              </div>

              <div>
                <h4 className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-[#8fa1bb]">
                  Output Payload
                </h4>
                <pre className="font-mono-num max-h-48 overflow-auto rounded border border-[#25334a] bg-[#0b111c] p-3 text-[11px] text-[#e5edf8]">
                  {JSON.stringify(selectedTask.output_payload ?? {}, null, 2)}
                </pre>
              </div>
            </DialogBody>
          )}
        </DialogContent>
      </Dialog>
    </div>
  );
}

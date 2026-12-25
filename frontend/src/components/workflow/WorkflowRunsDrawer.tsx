"use client";

import * as React from "react";
import { ChevronDown, ChevronUp, History, Play, RefreshCw, ShieldCheck } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { cn, formatUTC } from "@/lib/utils";
import type { WorkflowRunRecord } from "./workflowUtils";

export interface WorkflowRunsDrawerProps {
  open: boolean;
  onToggle: () => void;
  runs: readonly WorkflowRunRecord[];
  loading: boolean;
  error: string | null;
  activeRunId: string | null;
  onRefresh: () => void;
  onReplayTrace: (run: WorkflowRunRecord) => void;
}

function statusBadgeVariant(status: WorkflowRunRecord["status"]) {
  switch (status) {
    case "COMPLETED":
      return "emerald" as const;
    case "RUNNING":
      return "teal" as const;
    case "QUEUED":
      return "blue" as const;
    case "VETOED":
      return "amber" as const;
    case "FAILED":
    case "CANCELLED":
      return "crimson" as const;
  }
}

export function WorkflowRunsDrawer({
  open,
  onToggle,
  runs,
  loading,
  error,
  activeRunId,
  onRefresh,
  onReplayTrace,
}: WorkflowRunsDrawerProps) {
  return (
    <section
      aria-label="Workflow Run History"
      className="shrink-0 border-t border-[#25334a] bg-[#111827]"
    >
      {/* Drawer Header Bar */}
      <div className="flex h-9 items-center justify-between gap-3 px-3.5">
        <button
          type="button"
          onClick={onToggle}
          className="flex items-center gap-2 text-xs font-semibold text-[#e5edf8] hover:text-[#5eead4]"
        >
          <History className="h-3.5 w-3.5 text-[#14b8a6]" aria-hidden="true" />
          <span>Run History</span>
          <span className="font-mono-num rounded border border-[#25334a] bg-[#0b111c] px-1.5 py-0.5 text-[10px] text-[#8fa1bb]">
            {runs.length}
          </span>
          {open ? (
            <ChevronDown className="h-3.5 w-3.5 text-[#8fa1bb]" />
          ) : (
            <ChevronUp className="h-3.5 w-3.5 text-[#8fa1bb]" />
          )}
        </button>

        <div className="flex items-center gap-2">
          <span className="hidden text-[10.5px] text-[#64748b] sm:inline">
            Backend runs execute as safe dry-run (risk_approved defaults false)
          </span>
          <Button
            variant="ghost"
            size="sm"
            onClick={onRefresh}
            disabled={loading}
            className="h-7 px-2 text-[11px]"
          >
            <RefreshCw
              className={cn("h-3 w-3", loading && "animate-spin")}
              aria-hidden="true"
            />
            Refresh
          </Button>
        </div>
      </div>

      {/* Expandable Table Body */}
      {open && (
        <div className="max-h-52 overflow-auto border-t border-[#25334a] bg-[#0b111c]">
          {error && (
            <div className="border-b border-[#ef4444]/35 bg-[#ef4444]/10 px-3.5 py-2 text-[11px] text-[#fecaca]">
              {error}
            </div>
          )}

          {runs.length === 0 ? (
            <div className="flex items-center justify-center py-6 text-xs text-[#64748b]">
              {loading
                ? "Loading workflow runs..."
                : "No runs recorded for this workflow yet. Save and click Run to execute a dry-run trace."}
            </div>
          ) : (
            <table className="w-full min-w-[680px] text-left text-[11px]">
              <thead className="sticky top-0 border-b border-[#25334a] bg-[#111827] text-[10px] tracking-wider text-[#8fa1bb] uppercase">
                <tr>
                  <th className="px-3.5 py-2 font-medium">Run ID</th>
                  <th className="px-2.5 py-2 font-medium">Ver</th>
                  <th className="px-2.5 py-2 font-medium">Mode</th>
                  <th className="px-2.5 py-2 font-medium">Symbol</th>
                  <th className="px-2.5 py-2 font-medium">Status</th>
                  <th className="px-2.5 py-2 font-medium">Risk Gate</th>
                  <th className="px-2.5 py-2 font-medium">Trace</th>
                  <th className="px-2.5 py-2 font-medium">Completed (UTC)</th>
                  <th className="px-3.5 py-2 text-right font-medium">Replay</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#25334a]/60">
                {runs.map((run) => {
                  const summary = run.summary ?? {};
                  const trace = Array.isArray(summary.trace)
                    ? summary.trace.map(String)
                    : [];
                  const nodesExecuted =
                    typeof summary.nodes_executed === "number"
                      ? summary.nodes_executed
                      : trace.length;
                  const riskApproved = Boolean(summary.risk_approved);
                  const isActive = activeRunId === run.workflow_run_id;

                  return (
                    <tr
                      key={run.workflow_run_id}
                      className={cn(
                        "transition-colors hover:bg-[#172133]/70",
                        isActive && "bg-[#14b8a6]/10"
                      )}
                    >
                      <td className="px-3.5 py-2 font-mono-num text-[#e5edf8]">
                        {run.workflow_run_id}
                      </td>
                      <td className="px-2.5 py-2 font-mono-num text-[#8fa1bb]">
                        v{run.version}
                      </td>
                      <td className="px-2.5 py-2">
                        <Badge variant="outline" className="font-mono-num text-[9.5px]">
                          {run.account_mode}
                        </Badge>
                      </td>
                      <td className="px-2.5 py-2 font-mono-num text-[#cbd5e1]">
                        {run.symbol ?? "—"}
                      </td>
                      <td className="px-2.5 py-2">
                        <Badge
                          variant={statusBadgeVariant(run.status)}
                          className="text-[9.5px]"
                        >
                          {run.status}
                        </Badge>
                      </td>
                      <td className="px-2.5 py-2">
                        <span
                          className={cn(
                            "inline-flex items-center gap-1 font-mono-num text-[10px]",
                            riskApproved ? "text-[#6ee7b7]" : "text-[#fcd34d]"
                          )}
                        >
                          <ShieldCheck className="h-3 w-3" aria-hidden="true" />
                          {riskApproved ? "APPROVED" : "DRY-RUN VETO"}
                        </span>
                      </td>
                      <td
                        className="max-w-[210px] truncate px-2.5 py-2 font-mono-num text-[10px] text-[#8fa1bb]"
                        title={trace.join(" → ")}
                      >
                        {nodesExecuted} nodes
                        {trace.length > 0 ? `: ${trace.join(" → ")}` : ""}
                      </td>
                      <td className="px-2.5 py-2 font-mono-num text-[#8fa1bb]">
                        {formatUTC(run.completed_at ?? run.started_at)}
                      </td>
                      <td className="px-3.5 py-2 text-right">
                        <Button
                          variant="ghost"
                          size="sm"
                          disabled={trace.length === 0}
                          onClick={() => onReplayTrace(run)}
                          className="h-6 px-2 text-[10px]"
                        >
                          <Play className="h-2.5 w-2.5" aria-hidden="true" />
                          Animate
                        </Button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
      )}
    </section>
  );
}

"use client";

import * as React from "react";
import { Handle, Position, type NodeProps } from "@xyflow/react";
import {
  Activity,
  AlertCircle,
  BarChart3,
  Bell,
  BookOpen,
  Brain,
  CandlestickChart,
  CheckCircle2,
  Clock,
  Crosshair,
  Database,
  GitBranch,
  Globe,
  Layers,
  Lock,
  Newspaper,
  Play,
  Radar,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Target,
  TriangleAlert,
  Zap,
} from "lucide-react";
import { cn } from "@/lib/utils";
import {
  CATEGORY_MAP,
  type NodeCategory,
  type WorkflowFlowNode,
  type WorkflowNodeStatus,
} from "./workflowUtils";

export function getCategoryIcon(
  category: NodeCategory
): React.ComponentType<{ className?: string; style?: React.CSSProperties }> {
  switch (category) {
    case "TRIGGER":
      return Zap;
    case "MARKET_DATA":
      return Database;
    case "TECHNICAL_ANALYSIS":
      return BarChart3;
    case "ICT_SMC":
      return Crosshair;
    case "PRICE_ACTION":
      return CandlestickChart;
    case "FUNDAMENTAL":
      return Globe;
    case "NEWS":
      return Newspaper;
    case "SENTIMENT":
      return Activity;
    case "MACHINE_LEARNING":
      return Brain;
    case "STRATEGY":
      return Target;
    case "CONDITIONAL":
      return GitBranch;
    case "SIGNAL_FUSION":
      return Layers;
    case "RISK":
      return ShieldCheck;
    case "EXECUTION":
      return Play;
    case "MONITORING":
      return Radar;
    case "JOURNAL":
      return BookOpen;
    case "EVALUATION":
      return CheckCircle2;
    case "NOTIFICATION":
      return Bell;
  }
}

const STATUS_STYLE: Record<
  WorkflowNodeStatus,
  { label: string; dotClass: string; pillClass: string; cardGlow?: string }
> = {
  IDLE: {
    label: "IDLE",
    dotClass: "bg-[#64748b]",
    pillClass: "border-[#25334a] bg-[#0e1522] text-[#8fa1bb]",
  },
  QUEUED: {
    label: "QUEUED",
    dotClass: "bg-[#3b82f6]",
    pillClass: "border-[#3b82f6]/40 bg-[#3b82f6]/12 text-[#93c5fd]",
  },
  RUNNING: {
    label: "RUNNING",
    dotClass: "bg-[#14b8a6] animate-ping",
    pillClass: "border-[#14b8a6]/60 bg-[#14b8a6]/15 text-[#5eead4] animate-pulse",
    cardGlow: "ring-2 ring-[#14b8a6]/70 border-[#14b8a6]",
  },
  COMPLETED: {
    label: "COMPLETED",
    dotClass: "bg-[#10b981]",
    pillClass: "border-[#10b981]/45 bg-[#10b981]/15 text-[#6ee7b7]",
    cardGlow: "border-[#10b981]/70",
  },
  ERROR: {
    label: "ERROR",
    dotClass: "bg-[#ef4444]",
    pillClass: "border-[#ef4444]/55 bg-[#ef4444]/15 text-[#fca5a5]",
    cardGlow: "border-[#ef4444] ring-1 ring-[#ef4444]/60",
  },
  DEGRADED: {
    label: "DEGRADED",
    dotClass: "bg-[#f59e0b]",
    pillClass: "border-[#f59e0b]/50 bg-[#f59e0b]/15 text-[#fcd34d]",
    cardGlow: "border-[#f59e0b]/80",
  },
  BLOCKED: {
    label: "BLOCKED",
    dotClass: "bg-[#ef4444]",
    pillClass: "border-[#ef4444]/60 bg-[#ef4444]/18 text-[#fecaca]",
    cardGlow: "border-[#ef4444] ring-1 ring-[#ef4444]/70",
  },
};

export const NexusWorkflowNode = React.memo(function NexusWorkflowNode({
  id,
  data,
  selected,
}: NodeProps<WorkflowFlowNode>) {
  const meta = CATEGORY_MAP[data.category];
  const Icon = getCategoryIcon(data.category);
  const statusMeta = STATUS_STYLE[data.status ?? "IDLE"];

  const hasErrors = data.validationErrors.length > 0;
  const hasWarnings = !hasErrors && data.validationWarnings.length > 0;
  const isRiskNode = data.category === "RISK";

  return (
    <div
      data-testid={`workflow-node-${id}`}
      data-category={data.category}
      className={cn(
        "group relative w-[232px] overflow-visible rounded-lg border bg-[#172133] text-[#e5edf8] shadow-[0_8px_24px_rgba(4,8,16,0.45)] transition-all duration-150",
        hasErrors
          ? "border-[#ef4444] bg-[#21151a] ring-2 ring-[#ef4444]/55"
          : hasWarnings
          ? "border-[#f59e0b]/75 ring-1 ring-[#f59e0b]/35"
          : statusMeta.cardGlow
          ? statusMeta.cardGlow
          : selected
          ? "border-[#14b8a6] ring-2 ring-[#14b8a6]/50"
          : "border-[#25334a] hover:border-[#3c5273]"
      )}
    >
      {/* Top institutional category accent strip */}
      <div
        className="h-[3.5px] w-full rounded-t-[7px]"
        style={{ backgroundColor: hasErrors ? "#ef4444" : meta.accentColor }}
      />

      {/* Typed Input Handle (omitted on TRIGGER entry nodes) */}
      {meta.accepts.length > 0 && (
        <Handle
          type="target"
          position={Position.Left}
          title={`Accepts: ${meta.accepts.join(", ")}`}
          className="!h-3 !w-3 !-left-[7px] !rounded-full !border-2 !border-[#0b111c] transition-transform hover:!scale-125"
          style={{ backgroundColor: hasErrors ? "#ef4444" : meta.accentColor }}
        />
      )}

      {/* Header */}
      <div className="flex items-start justify-between gap-2 px-3 pt-2.5 pb-1.5">
        <div className="flex min-w-0 items-center gap-2">
          <div
            className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md border border-[#25334a]"
            style={{ backgroundColor: meta.accentSoft }}
          >
            <Icon
              className="h-3.5 w-3.5"
              style={{ color: hasErrors ? "#fca5a5" : meta.accentColor }}
            />
          </div>
          <div className="min-w-0">
            <div className="flex items-center gap-1">
              <span
                className="font-mono-num text-[9.5px] font-semibold tracking-wider uppercase"
                style={{ color: hasErrors ? "#fca5a5" : meta.accentColor }}
              >
                {meta.category.replace(/_/g, " ")}
              </span>
            </div>
            <p
              className="truncate text-xs font-semibold text-[#e5edf8]"
              title={data.label}
            >
              {data.label}
            </p>
          </div>
        </div>

        <div className="flex shrink-0 items-center gap-1">
          {data.isLocked && (
            <span
              title={
                isRiskNode
                  ? "Locked Mandatory Risk Gate (cannot bypass)"
                  : "Locked safety-critical node"
              }
              className="flex h-5 w-5 items-center justify-center rounded border border-[#f59e0b]/40 bg-[#f59e0b]/12 text-[#fcd34d]"
            >
              <Lock className="h-2.5 w-2.5" aria-hidden="true" />
            </span>
          )}
          {hasErrors && (
            <span
              title={data.validationErrors.join("\n")}
              className="flex h-5 w-5 items-center justify-center rounded border border-[#ef4444]/60 bg-[#ef4444]/20 text-[#fca5a5]"
            >
              {data.validationErrors.some((e) =>
                e.startsWith("RISK_GATE_BYPASS")
              ) ? (
                <ShieldAlert className="h-3 w-3" aria-hidden="true" />
              ) : (
                <AlertCircle className="h-3 w-3" aria-hidden="true" />
              )}
            </span>
          )}
          {hasWarnings && (
            <span
              title={data.validationWarnings.join("\n")}
              className="flex h-5 w-5 items-center justify-center rounded border border-[#f59e0b]/50 bg-[#f59e0b]/15 text-[#fcd34d]"
            >
              <TriangleAlert className="h-3 w-3" aria-hidden="true" />
            </span>
          )}
        </div>
      </div>

      {/* Agent & Execution State Row */}
      <div className="flex items-center justify-between gap-1.5 px-3 pb-2">
        <span
          className={cn(
            "font-mono-num truncate rounded border px-1.5 py-0.5 text-[10px] font-medium",
            data.agentId
              ? "border-[#25334a] bg-[#0e1522] text-[#cbd5e1]"
              : "border-[#25334a]/70 bg-[#0b111c] text-[#64748b]"
          )}
          title={data.agentId ?? "Deterministic system node"}
        >
          {data.agentId ?? "SYSTEM"}
        </span>

        <span
          className={cn(
            "inline-flex shrink-0 items-center gap-1 rounded border px-1.5 py-0.5 text-[9.5px] font-semibold tracking-wide",
            statusMeta.pillClass
          )}
        >
          <span
            className={cn("h-1.5 w-1.5 rounded-full", statusMeta.dotClass)}
            aria-hidden="true"
          />
          {statusMeta.label}
        </span>
      </div>

      {/* Ports & Timeout / Retry Badges */}
      <div className="flex items-center justify-between gap-1 border-t border-[#25334a]/70 bg-[#111827]/70 px-3 py-1.5 text-[9.5px] text-[#8fa1bb] rounded-b-[7px]">
        <div className="flex items-center gap-2 font-mono-num">
          <span
            className="inline-flex items-center gap-0.5"
            title={`Timeout: ${data.timeoutSeconds}s`}
          >
            <Clock className="h-2.5 w-2.5 text-[#64748b]" aria-hidden="true" />
            {data.timeoutSeconds}s
          </span>
          <span
            className="inline-flex items-center gap-0.5"
            title={`Max retries: ${data.retryCount}`}
          >
            <RefreshCw className="h-2.5 w-2.5 text-[#64748b]" aria-hidden="true" />
            r{data.retryCount}
          </span>
        </div>

        <div className="flex items-center gap-1 font-mono-num text-[9px]">
          <span className="rounded bg-[#0b111c] px-1 py-0.5 text-[#64748b]">
            IN:{meta.accepts.length}
          </span>
          <span className="rounded bg-[#0b111c] px-1 py-0.5 text-[#8fa1bb]">
            OUT:{meta.emits.length}
          </span>
        </div>
      </div>

      {/* Inline Validation Message Strip */}
      {hasErrors && (
        <div className="border-t border-[#ef4444]/40 bg-[#ef4444]/12 px-2.5 py-1 text-[9.5px] leading-snug text-[#fecaca] rounded-b-[7px]">
          <p className="truncate font-medium" title={data.validationErrors.join(" | ")}>
            {data.validationErrors[0]}
          </p>
        </div>
      )}

      {/* Debug Mode Footer */}
      {data.debugMode && (
        <div className="border-t border-[#25334a] bg-[#0b111c] px-2.5 py-1.5 font-mono-num text-[9px] text-[#8fa1bb] space-y-0.5 rounded-b-[7px]">
          <div className="flex items-center justify-between gap-2">
            <span className="truncate text-[#93c5fd]">id: {id}</span>
            {data.executionOrder !== null && (
              <span className="shrink-0 rounded bg-[#172133] px-1 text-[#5eead4]">
                #{data.executionOrder}
              </span>
            )}
          </div>
          <div className="flex items-center justify-between gap-1 text-[#64748b]">
            <span>{meta.schemaNodeType}</span>
            {data.lastLatencyMs !== null && (
              <span className="text-[#10b981]">{data.lastLatencyMs}ms</span>
            )}
          </div>
          {meta.accepts.length > 0 && (
            <p className="truncate text-[#64748b]" title={meta.accepts.join(", ")}>
              in: {meta.accepts.slice(0, 3).join(",")}
              {meta.accepts.length > 3 ? `+${meta.accepts.length - 3}` : ""}
            </p>
          )}
          {meta.emits.length > 0 && (
            <p className="truncate text-[#8fa1bb]" title={meta.emits.join(", ")}>
              out: {meta.emits.slice(0, 3).join(",")}
              {meta.emits.length > 3 ? `+${meta.emits.length - 3}` : ""}
            </p>
          )}
          {data.lastOutputSummary && (
            <p
              className="truncate text-[#fcd34d]"
              title={data.lastOutputSummary}
            >
              {data.lastOutputSummary}
            </p>
          )}
        </div>
      )}

      {/* Typed Output Handle (omitted on NOTIFICATION terminal sink) */}
      {meta.emits.length > 0 && (
        <Handle
          type="source"
          position={Position.Right}
          title={`Emits: ${meta.emits.join(", ")}`}
          className="!h-3 !w-3 !-right-[7px] !rounded-full !border-2 !border-[#0b111c] transition-transform hover:!scale-125"
          style={{ backgroundColor: hasErrors ? "#ef4444" : meta.accentColor }}
        />
      )}
    </div>
  );
});

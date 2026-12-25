"use client";

import * as React from "react";
import Link from "next/link";
import {
  Activity,
  AlertTriangle,
  Crosshair,
  ExternalLink,
  ListChecks,
  MessageSquare,
  Shield,
  Workflow,
  X,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import type { AgentDefinition, EventEnvelope } from "@/lib/types";
import { cn } from "@/lib/utils";
import { formatHeartbeatAge, sanitizeStructuredDisplay } from "./layoutUtils";
import { getStateVisual } from "./stateMachine";
import type { OfficeLiveAgent, OfficeTilemapRoom } from "./types";

export interface AgentInspectorDrawerProps {
  agent: OfficeLiveAgent | null;
  rooms: OfficeTilemapRoom[];
  recentEvents: EventEnvelope[];
  backendOnline: boolean;
  onClose: () => void;
  onFocusDesk: (agentId: string) => void;
}

interface AgentRunRow {
  run_id?: string;
  agent_id?: string;
  task_id?: string | null;
  status?: string;
  latency_ms?: number | null;
  model_id?: string | null;
  summary?: string | null;
  started_at?: string | null;
  completed_at?: string | null;
  token_usage?: Record<string, unknown> | null;
  input_ref?: string | null;
  output_ref?: string | null;
}

interface AgentTaskRow {
  task_id?: string;
  agent_id?: string;
  task_type?: string;
  status?: string;
  error_message?: string | null;
  created_at?: string | null;
  completed_at?: string | null;
  input_payload?: Record<string, unknown>;
  output_payload?: Record<string, unknown> | null;
}

interface AgentMsgRow {
  message_id?: string;
  event_id?: string;
  sender_agent_id?: string;
  recipient_agent_id?: string;
  message_type?: string;
  content?: string;
  timestamp_utc?: string;
  agent_id?: string;
  payload?: Record<string, unknown>;
}

export function AgentInspectorDrawer({
  agent,
  rooms,
  recentEvents,
  backendOnline,
  onClose,
  onFocusDesk,
}: AgentInspectorDrawerProps) {
  const [detail, setDetail] = React.useState<AgentDefinition | null>(null);
  const [runs, setRuns] = React.useState<AgentRunRow[]>([]);
  const [tasks, setTasks] = React.useState<AgentTaskRow[]>([]);
  const [messages, setMessages] = React.useState<AgentMsgRow[]>([]);
  const [loading, setLoading] = React.useState(false);
  const [nowMs, setNowMs] = React.useState(() => Date.now());

  // Tick heartbeat age cleanly every 5s
  React.useEffect(() => {
    const id = window.setInterval(() => setNowMs(Date.now()), 5000);
    return () => window.clearInterval(id);
  }, []);

  React.useEffect(() => {
    if (!agent) return;
    let cancelled = false;
    setDetail(null);
    setRuns([]);
    setTasks([]);
    setMessages([]);

    if (!backendOnline) {
      setLoading(false);
      return;
    }

    setLoading(true);
    Promise.allSettled([
      api.agents.get(agent.agent_id),
      api.agents.runs({ agent_id: agent.agent_id, limit: 25 }),
      api.agents.tasks(),
      api.agents.messages(50),
    ])
      .then(([detRes, runRes, taskRes, msgRes]) => {
        if (cancelled) return;
        if (detRes.status === "fulfilled") setDetail(detRes.value);
        if (runRes.status === "fulfilled" && Array.isArray(runRes.value)) {
          setRuns(runRes.value as AgentRunRow[]);
        }
        if (taskRes.status === "fulfilled" && Array.isArray(taskRes.value)) {
          const filtered = (taskRes.value as AgentTaskRow[]).filter(
            (t) => t.agent_id === agent.agent_id
          );
          setTasks(filtered.slice(0, 6));
        }
        if (msgRes.status === "fulfilled" && Array.isArray(msgRes.value)) {
          const filtered = (msgRes.value as AgentMsgRow[]).filter(
            (m) =>
              m.sender_agent_id === agent.agent_id ||
              m.recipient_agent_id === agent.agent_id ||
              m.agent_id === agent.agent_id
          );
          setMessages(filtered.slice(0, 6));
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [agent?.agent_id, backendOnline]);

  if (!agent) {
    return (
      <div className="flex h-full flex-col items-center justify-center rounded-lg border border-[#25334a] bg-[#111827] p-5 text-center">
        <Activity className="mb-2 h-6 w-6 text-[#334663]" />
        <p className="text-xs font-medium text-[#e5edf8]">No Agent Selected</p>
        <p className="mt-1 text-[11px] text-[#8fa1bb]">
          Click any of the 31 characters on the office floor to inspect live
          status, model config, metrics, findings, and comms.
        </p>
      </div>
    );
  }

  const spec = getStateVisual(agent.state);
  const room = rooms.find((r) => r.room_id === agent.room_id);
  const homeRoom = rooms.find((r) => r.room_id === agent.home_room_id);

  // Aggregate metrics strictly from real backend data + events (zero fabrication)
  const agentEvents = recentEvents.filter((e) => e.agent_id === agent.agent_id);
  const latestEvent = agentEvents[0];
  const latestRun = runs[0];
  const activeTask = tasks.find(
    (t) => t.status === "RUNNING" || t.status === "QUEUED" || t.status === "IN_PROGRESS"
  ) ?? tasks[0];

  const latencies = runs
    .map((r) => (typeof r.latency_ms === "number" ? r.latency_ms : null))
    .filter((v): v is number => v !== null && Number.isFinite(v));
  const avgLatencyMs =
    latencies.length > 0
      ? Math.round(latencies.reduce((a, b) => a + b, 0) / latencies.length)
      : null;

  const errorCount =
    runs.filter((r) => (r.status ?? "").toUpperCase().includes("FAIL") || (r.status ?? "").toUpperCase().includes("ERROR")).length +
    tasks.filter((t) => (t.status ?? "").toUpperCase().includes("FAIL") || (t.status ?? "").toUpperCase().includes("ERROR")).length;

  let promptTokens = 0;
  let completionTokens = 0;
  let totalTokens = 0;
  let hasTokenMetrics = false;
  for (const ev of agentEvents) {
    if (ev.token_usage && typeof ev.token_usage === "object") {
      const tu = ev.token_usage as Record<string, unknown>;
      const pt = typeof tu.prompt_tokens === "number" ? tu.prompt_tokens : 0;
      const ct = typeof tu.completion_tokens === "number" ? tu.completion_tokens : 0;
      const tt = typeof tu.total_tokens === "number" ? tu.total_tokens : pt + ct;
      if (pt > 0 || ct > 0 || tt > 0) {
        promptTokens += pt;
        completionTokens += ct;
        totalTokens += tt;
        hasTokenMetrics = true;
      }
    }
  }

  const hbSource = detail?.last_heartbeat_at ?? agent.updated_at ?? latestEvent?.timestamp_utc;
  const hb = formatHeartbeatAge(hbSource, nowMs);

  const healthLabel =
    agent.state === "OFFLINE"
      ? "Offline"
      : agent.state === "ERROR"
        ? "Error"
        : agent.state === "DEGRADED" || agent.state === "BLOCKED"
          ? "Degraded"
          : hb.level === "offline" && !backendOnline
            ? "Offline"
            : hb.level === "stale"
              ? "Stale Heartbeat"
              : "Healthy";

  const assignedModel =
    detail?.model_id ??
    agent.model_id ??
    latestRun?.model_id ??
    latestEvent?.model_id ??
    (agent.uses_llm ? "Default (Unassigned)" : "Deterministic Engine");
  const providerName = agent.uses_llm ? "NineRouter (OpenAI-compat)" : "Local Python Runtime";

  // Structured findings ONLY — strictly strips any private chain-of-thought keys!
  const findingPairs = sanitizeStructuredDisplay(
    activeTask?.output_payload ?? latestEvent?.payload ?? {}
  );
  const inputRef =
    latestEvent?.input_ref ??
    latestRun?.input_ref ??
    (detail?.inputs?.length ? detail.inputs.join(", ") : null);
  const outputRef =
    latestEvent?.output_ref ??
    latestRun?.output_ref ??
    (detail?.outputs?.length ? detail.outputs.join(", ") : null);

  return (
    <aside
      aria-label={`Agent Inspector: ${agent.display_name}`}
      className="flex h-full flex-col overflow-hidden rounded-lg border border-[#25334a] bg-[#111827] text-[#e5edf8]"
    >
      {/* Header */}
      <div className="flex shrink-0 items-start gap-3 border-b border-[#25334a] bg-[#0f172a] p-3">
        <div
          className="relative h-12 w-12 shrink-0 overflow-hidden rounded border bg-[#0b111c]"
          style={{ borderColor: agent.accent_color }}
        >
          <img
            src={agent.avatar_path}
            alt={`${agent.display_name} avatar`}
            width={48}
            height={48}
            className="h-12 w-12"
            style={{ imageRendering: "pixelated" }}
          />
        </div>

        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1.5">
            <h2 className="truncate text-sm font-semibold text-[#e5edf8]">
              {agent.display_name}
            </h2>
            {agent.is_critical && (
              <Shield
                className="h-3.5 w-3.5 shrink-0 text-[#f59e0b]"
                aria-label="Critical agent"
              />
            )}
          </div>
          <p className="truncate text-[11px] text-[#8fa1bb]">{agent.role || detail?.role || "Specialist Agent"}</p>
          <div className="mt-1.5 flex flex-wrap items-center gap-1">
            <span
              className={cn(
                "inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-semibold tracking-wide",
                spec.badgeBgClass,
                spec.badgeTextClass,
                spec.badgeBorderClass
              )}
            >
              <span
                className="h-1.5 w-1.5 rounded-full"
                style={{ backgroundColor: spec.color }}
              />
              {spec.label}
            </span>
            <Badge variant="outline" className="px-1.5 py-0 text-[10px]">
              {agent.division.replaceAll("_", " ")}
            </Badge>
          </div>
        </div>

        <button
          type="button"
          onClick={onClose}
          className="rounded p-1 text-[#8fa1bb] hover:bg-[#172133] hover:text-[#e5edf8]"
          aria-label="Close inspector"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      {/* Scrollable Section 30 body */}
      <div className="flex-1 space-y-3 overflow-y-auto p-3 text-xs">
        {spec.isCosmeticIdle && (
          <div className="rounded border border-[#25334a] bg-[#172133]/70 px-2.5 py-1.5 text-[11px] text-[#8fa1bb]">
            Standby (<strong className="text-[#cbd5e1]">IDLE</strong>) — no active AI task running.
          </div>
        )}

        {/* Quick actions */}
        <div className="grid grid-cols-2 gap-1.5">
          <Button
            size="sm"
            variant="secondary"
            className="h-7 justify-start text-[11px]"
            onClick={() => onFocusDesk(agent.agent_id)}
          >
            <Crosshair className="h-3.5 w-3.5 text-[#14b8a6]" />
            Focus Desk
          </Button>
          <Link
            href="/workflows"
            className="inline-flex h-7 items-center gap-1.5 rounded-md border border-[#25334a] bg-[#172133] px-2.5 text-[11px] font-medium text-[#e5edf8] hover:bg-[#1e2c44]"
          >
            <Workflow className="h-3.5 w-3.5 text-[#3b82f6]" />
            View Workflow
          </Link>
          <Link
            href="/agents/comms"
            className="inline-flex h-7 items-center gap-1.5 rounded-md border border-[#25334a] bg-[#172133] px-2.5 text-[11px] font-medium text-[#e5edf8] hover:bg-[#1e2c44]"
          >
            <MessageSquare className="h-3.5 w-3.5 text-[#38bdf8]" />
            View Logs
          </Link>
          <Link
            href="/agents/tasks"
            className="inline-flex h-7 items-center gap-1.5 rounded-md border border-[#25334a] bg-[#172133] px-2.5 text-[11px] font-medium text-[#e5edf8] hover:bg-[#1e2c44]"
          >
            <ListChecks className="h-3.5 w-3.5 text-[#10b981]" />
            Task History
          </Link>
        </div>

        {/* Status & Heartbeat */}
        <Section title="Runtime Status & Health">
          <KV label="Agent ID" value={agent.agent_id} mono />
          <KV label="Current Room" value={room?.label ?? agent.room_id} />
          <KV label="Home Desk" value={`${agent.desk_id} (${homeRoom?.label ?? agent.home_room_id})`} />
          <KV label="Current Task" value={agent.current_task_id ?? activeTask?.task_id ?? "None"} mono />
          <KV
            label="Start Time"
            value={
              activeTask?.created_at
                ? new Date(activeTask.created_at).toLocaleTimeString()
                : latestRun?.started_at
                  ? new Date(latestRun.started_at).toLocaleTimeString()
                  : "—"
            }
            mono
          />
          <KV
            label="Last Heartbeat"
            value={hb.label}
            mono
            tone={hb.level === "fresh" ? "ok" : hb.level === "stale" ? "warn" : "muted"}
          />
          <KV
            label="Health"
            value={healthLabel}
            tone={
              healthLabel === "Healthy"
                ? "ok"
                : healthLabel === "Error"
                  ? "err"
                  : healthLabel === "Offline"
                    ? "muted"
                    : "warn"
            }
          />
          <KV label="Status Text" value={agent.status_text || "—"} />
        </Section>

        {/* Model & Telemetry */}
        <Section title="Model & Execution Metrics">
          <KV label="Assigned Model" value={assignedModel} mono />
          <KV label="Provider" value={providerName} />
          <KV
            label="Token Usage"
            value={
              agent.uses_llm
                ? hasTokenMetrics
                  ? `${totalTokens.toLocaleString()} (${promptTokens}/${completionTokens})`
                  : "0 logged"
                : "N/A (Deterministic)"
            }
            mono
          />
          <KV
            label="Avg Latency"
            value={avgLatencyMs !== null ? `${avgLatencyMs} ms` : backendOnline ? "No runs" : "Offline"}
            mono
          />
          <KV
            label="Error Count"
            value={String(errorCount)}
            mono
            tone={errorCount > 0 ? "err" : "ok"}
          />
        </Section>

        {/* Structured Findings (chain-of-thought strictly excluded) */}
        <Section title="Structured Findings">
          {loading ? (
            <p className="text-[11px] text-[#64748b]">Loading telemetry…</p>
          ) : latestRun?.summary || Object.keys(findingPairs).length > 0 ? (
            <div className="space-y-1.5">
              {latestRun?.summary && (
                <p className="rounded border border-[#25334a] bg-[#0b111c] p-2 text-[11px] text-[#cbd5e1]">
                  {latestRun.summary}
                </p>
              )}
              {Object.entries(findingPairs)
                .slice(0, 6)
                .map(([k, v]) => (
                  <KV key={k} label={k} value={v} mono />
                ))}
            </div>
          ) : (
            <p className="text-[11px] text-[#64748b]">
              {backendOnline ? "No structured findings recorded yet." : "Unavailable while offline."}
            </p>
          )}
          <p className="mt-1.5 text-[10px] text-[#64748b]">
            Private chain-of-thought is never stored or displayed.
          </p>
        </Section>

        {/* Input / Output Refs */}
        <Section title="Input / Output References">
          <KV label="Input Ref" value={inputRef ?? "—"} mono />
          <KV label="Output Ref" value={outputRef ?? "—"} mono />
        </Section>

        {/* Recent Tasks */}
        <Section title="Recent Tasks">
          {tasks.length === 0 ? (
            <p className="text-[11px] text-[#64748b]">
              {backendOnline ? "No tasks recorded for this agent." : "Unavailable while offline."}
            </p>
          ) : (
            <div className="space-y-1.5">
              {tasks.map((t, i) => (
                <div
                  key={t.task_id ?? i}
                  className="rounded border border-[#25334a] bg-[#0b111c] p-2 text-[11px]"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate font-mono-num font-medium text-[#e5edf8]">
                      {t.task_type ?? t.task_id ?? "Task"}
                    </span>
                    <span
                      className={cn(
                        "rounded px-1.5 py-0.5 text-[9px] font-semibold uppercase",
                        (t.status ?? "").includes("FAIL")
                          ? "bg-[#ef4444]/15 text-[#fca5a5]"
                          : (t.status ?? "").includes("COMPLETE")
                            ? "bg-[#10b981]/15 text-[#6ee7b7]"
                            : "bg-[#172133] text-[#8fa1bb]"
                      )}
                    >
                      {t.status ?? "UNKNOWN"}
                    </span>
                  </div>
                  {t.error_message && (
                    <p className="mt-1 flex items-center gap-1 text-[10px] text-[#fca5a5]">
                      <AlertTriangle className="h-3 w-3 shrink-0" />
                      <span className="truncate">{t.error_message}</span>
                    </p>
                  )}
                </div>
              ))}
            </div>
          )}
        </Section>

        {/* Communication History */}
        <Section title="Recent Inter-Agent Comms">
          {messages.length === 0 ? (
            <p className="text-[11px] text-[#64748b]">
              {backendOnline ? "No messages logged for this agent." : "Unavailable while offline."}
            </p>
          ) : (
            <div className="space-y-1.5">
              {messages.map((m, idx) => {
                const sender = m.sender_agent_id ?? m.agent_id ?? "SYSTEM";
                const recip =
                  m.recipient_agent_id ??
                  (typeof m.payload?.to_agent_id === "string"
                    ? m.payload.to_agent_id
                    : "ALL");
                const text =
                  m.content ??
                  (typeof m.payload?.summary === "string"
                    ? m.payload.summary
                    : m.message_type ?? "event");
                return (
                  <div
                    key={m.message_id ?? m.event_id ?? idx}
                    className="rounded border border-[#25334a] bg-[#0b111c] p-2 text-[11px]"
                  >
                    <div className="flex items-center justify-between text-[10px] text-[#8fa1bb]">
                      <span className="font-mono-num">
                        {sender} → {recip}
                      </span>
                      {m.timestamp_utc && (
                        <span className="font-mono-num text-[#64748b]">
                          {new Date(m.timestamp_utc).toLocaleTimeString()}
                        </span>
                      )}
                    </div>
                    <p className="mt-0.5 line-clamp-2 text-[#cbd5e1]">{text}</p>
                  </div>
                );
              })}
            </div>
          )}
        </Section>

        {/* Permissions */}
        <Section title="Permissions & Safeguards">
          <KV
            label="Enabled"
            value={detail ? (detail.enabled ? "Yes" : "Disabled") : backendOnline ? "Unknown" : "Offline"}
          />
          <KV label="Critical Gate" value={agent.is_critical ? "Yes (Locked On)" : "No"} tone={agent.is_critical ? "warn" : "muted"} />
          <KV
            label="Disableable"
            value={detail ? (detail.can_be_disabled ? "Yes" : "No") : agent.is_critical ? "No" : "Yes"}
          />
          <div className="pt-1">
            <span className="text-[10px] text-[#8fa1bb]">Tools Allowed</span>
            <div className="mt-1 flex flex-wrap gap-1">
              {detail?.tools_allowed?.length ? (
                detail.tools_allowed.map((tool) => (
                  <span
                    key={tool}
                    className="rounded border border-[#25334a] bg-[#0b111c] px-1.5 py-0.5 font-mono-num text-[10px] text-[#cbd5e1]"
                  >
                    {tool}
                  </span>
                ))
              ) : (
                <span className="text-[10px] text-[#64748b]">
                  {backendOnline ? "Read-only / none configured" : "Unavailable offline"}
                </span>
              )}
            </div>
          </div>
          <Link
            href="/agents/inspector"
            className="mt-2 inline-flex items-center gap-1 text-[10px] font-medium text-[#5eead4] hover:underline"
          >
            Open Full Agent Inspector <ExternalLink className="h-3 w-3" />
          </Link>
        </Section>
      </div>
    </aside>
  );
}

function Section({
  title,
  children,
}: {
  title: string;
  children: React.ReactNode;
}) {
  return (
    <section className="rounded border border-[#25334a] bg-[#172133]/55 p-2.5">
      <h3 className="mb-2 text-[10px] font-semibold tracking-wider text-[#8fa1bb] uppercase">
        {title}
      </h3>
      <div className="space-y-1">{children}</div>
    </section>
  );
}

function KV({
  label,
  value,
  mono = false,
  tone = "default",
}: {
  label: string;
  value: string;
  mono?: boolean;
  tone?: "default" | "ok" | "warn" | "err" | "muted";
}) {
  return (
    <div className="flex items-start justify-between gap-2 text-[11px]">
      <span className="shrink-0 text-[#8fa1bb]">{label}</span>
      <span
        className={cn(
          "max-w-[62%] truncate text-right",
          mono && "font-mono-num",
          tone === "ok" && "text-[#6ee7b7]",
          tone === "warn" && "text-[#fcd34d]",
          tone === "err" && "text-[#fca5a5]",
          tone === "muted" && "text-[#64748b]",
          tone === "default" && "text-[#e5edf8]"
        )}
        title={value}
      >
        {value}
      </span>
    </div>
  );
}

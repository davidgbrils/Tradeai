"use client";

import * as React from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Bot,
  Cpu,
  ExternalLink,
  Play,
  RefreshCw,
  Send,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Terminal,
} from "lucide-react";
import { api, apiRequest, ApiError } from "@/lib/api";
import type { AgentDefinition, Timeframe } from "@/lib/types";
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
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";

interface ChatResponsePayload {
  response_id: string;
  session_id: string;
  agent_id: string;
  answer: string;
  cited_events: string[];
  cited_entities: Record<string, unknown>;
  used_llm: boolean;
  model_id: string | null;
  latency_ms: number | null;
  timestamp_utc: string;
}

interface ChatMessageEntry {
  id: string;
  role: "operator" | "agent";
  agent_id: string;
  text: string;
  timestamp_utc: string;
  symbol?: string | null;
  cited_events?: string[];
  cited_entities?: Record<string, unknown>;
  used_llm?: boolean;
  model_id?: string | null;
  latency_ms?: number | null;
  blocked?: boolean;
  flags?: string[];
}

const QUICK_ASK_CHIPS: string[] = [
  "Mengapa tidak ada entry?",
  "Apa kondisi EURUSD?",
  "Apa alasan risk rejection?",
  "Agent mana yang error?",
  "Bagaimana hasil backtesting?",
];

const SYMBOLS = ["", "EURUSD", "GBPUSD", "USDJPY", "XAUUSD", "AUDUSD", "USDCAD", "USDCHF"];
const TIMEFRAMES: Timeframe[] = ["M1", "M5", "M15", "M30", "H1", "H4", "D1"];

function extractErrorMessage(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.status === 401 || err.status === 403) {
      return `${err.message} (Configure your Bearer Token in Settings to authenticate.)`;
    }
    return err.message;
  }
  return err instanceof Error ? err.message : "Unexpected request error";
}

function sanitizeJsonPreview(value: unknown): string {
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

export default function AICommandPage() {
  const queryClient = useQueryClient();
  const [sessionId, setSessionId] = React.useState<string>("pending");
  React.useEffect(() => {
    setSessionId(`cmd-${Math.random().toString(36).slice(2, 10)}`);
  }, []);
  const [targetAgentId, setTargetAgentId] = React.useState<string>("M00_ATLAS");
  const [symbolFilter, setSymbolFilter] = React.useState<string>("");
  const [cycleSymbol, setCycleSymbol] = React.useState<string>("EURUSD");
  const [cycleTimeframe, setCycleTimeframe] = React.useState<Timeframe>("M15");
  const [promptInput, setPromptInput] = React.useState<string>("");
  const [messages, setMessages] = React.useState<ChatMessageEntry[]>([]);
  const [cycleResult, setCycleResult] = React.useState<Record<string, unknown> | null>(null);
  const [expandedEvidenceId, setExpandedEvidenceId] = React.useState<string | null>(null);
  const scrollEndRef = React.useRef<HTMLDivElement | null>(null);

  const agentsQuery = useQuery({
    queryKey: ["agents", "list"],
    queryFn: () => api.agents.list(),
    refetchInterval: 30_000,
  });

  const agents: AgentDefinition[] = React.useMemo(() => {
    const list = agentsQuery.data ?? [];
    return [...list].sort((a, b) => {
      if (a.agent_id === "M00_ATLAS") return -1;
      if (b.agent_id === "M00_ATLAS") return 1;
      return a.agent_id.localeCompare(b.agent_id);
    });
  }, [agentsQuery.data]);

  const selectedAgent = React.useMemo(
    () => agents.find((a) => a.agent_id === targetAgentId),
    [agents, targetAgentId]
  );

  React.useEffect(() => {
    scrollEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages.length]);

  const chatMutation = useMutation({
    mutationFn: async (queryText: string) => {
      return apiRequest<ChatResponsePayload>("/agents/chat", {
        method: "POST",
        timeoutMs: 60_000,
        body: {
          query: queryText,
          session_id: sessionId,
          target_agent_id: targetAgentId,
          include_system_context: true,
          symbol: symbolFilter || null,
        },
      });
    },
    onSuccess: (res) => {
      const entities = res.cited_entities ?? {};
      const blocked = entities.blocked === true;
      const flags = Array.isArray(entities.flags)
        ? entities.flags.map((f) => String(f))
        : [];
      setMessages((prev) => [
        ...prev,
        {
          id: res.response_id,
          role: "agent",
          agent_id: res.agent_id,
          text: res.answer,
          timestamp_utc: res.timestamp_utc,
          cited_events: res.cited_events ?? [],
          cited_entities: entities,
          used_llm: res.used_llm,
          model_id: res.model_id,
          latency_ms: res.latency_ms,
          blocked,
          flags,
        },
      ]);
    },
  });

  const cycleMutation = useMutation({
    mutationFn: async () => {
      return apiRequest<Record<string, unknown>>("/agents/run-cycle", {
        method: "POST",
        timeoutMs: 120_000,
        body: {
          symbol: cycleSymbol,
          timeframe: cycleTimeframe,
        },
      });
    },
    onSuccess: (data) => {
      setCycleResult(data);
      void queryClient.invalidateQueries({ queryKey: ["agents"] });
    },
  });

  const handleSend = React.useCallback(
    (overrideText?: string) => {
      const text = (overrideText ?? promptInput).trim();
      if (!text || chatMutation.isPending) return;
      if (!overrideText) setPromptInput("");
      setMessages((prev) => [
        ...prev,
        {
          id: `op-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
          role: "operator",
          agent_id: targetAgentId,
          text,
          timestamp_utc: new Date().toISOString(),
          symbol: symbolFilter || null,
        },
      ]);
      chatMutation.mutate(text);
    },
    [promptInput, chatMutation, targetAgentId, symbolFilter]
  );

  const degradedCount = agents.filter(
    (a) => a.state === "ERROR" || a.state === "DEGRADED"
  ).length;

  return (
    <div className="mx-auto flex max-w-[1600px] flex-col gap-5 p-4 lg:p-6">
      {/* Header */}
      <div className="flex flex-col gap-3 border-b border-[#25334a] pb-4 lg:flex-row lg:items-center lg:justify-between">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <Terminal className="h-5 w-5 text-[#14b8a6]" />
            <h1 className="text-xl font-semibold tracking-tight text-[#e5edf8]">
              AI Command Center
            </h1>
            <Badge variant="emerald">
              <ShieldCheck className="h-3 w-3" />
              Read-Only Grounded Chat
            </Badge>
            <Badge variant="outline">No Direct order_send</Badge>
          </div>
          <p className="text-xs text-[#8fa1bb]">
            Query M00 ATLAS or any of the 30 specialist agents using live SQLite, EventBus, and market snapshot telemetry. Private chain-of-thought is never displayed.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Link href="/agents/inspector">
            <Button variant="outline" size="sm">
              <ExternalLink className="h-3.5 w-3.5" />
              Agent Inspector
            </Button>
          </Link>
          <Link href="/agents/tasks">
            <Button variant="outline" size="sm">
              Task Board
            </Button>
          </Link>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => void agentsQuery.refetch()}
            disabled={agentsQuery.isFetching}
          >
            <RefreshCw
              className={cn("h-3.5 w-3.5", agentsQuery.isFetching && "animate-spin")}
            />
            Refresh Roster
          </Button>
        </div>
      </div>

      {/* Main Split Grid */}
      <div className="grid grid-cols-1 gap-5 xl:grid-cols-12">
        {/* Left: Chat Console */}
        <Card className="flex min-h-[600px] flex-col xl:col-span-8">
          <CardHeader className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <CardTitle className="flex items-center gap-2">
                <Bot className="h-4 w-4 text-[#14b8a6]" />
                Operator Console — {targetAgentId}
              </CardTitle>
              <CardDescription>
                {selectedAgent
                  ? `${selectedAgent.role} · ${selectedAgent.division} · Session ${sessionId}`
                  : `Session ${sessionId}`}
              </CardDescription>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <div className="w-52">
                <Select
                  aria-label="Target agent"
                  value={targetAgentId}
                  onChange={(e) => setTargetAgentId(e.target.value)}
                >
                  {agents.length === 0 ? (
                    <option value="M00_ATLAS">M00_ATLAS — Orchestrator</option>
                  ) : (
                    agents.map((agent) => (
                      <option key={agent.agent_id} value={agent.agent_id}>
                        {agent.agent_id} — {agent.display_name}
                      </option>
                    ))
                  )}
                </Select>
              </div>
              <div className="w-32">
                <Select
                  aria-label="Symbol context"
                  value={symbolFilter}
                  onChange={(e) => setSymbolFilter(e.target.value)}
                >
                  <option value="">Auto Symbol</option>
                  {SYMBOLS.filter(Boolean).map((sym) => (
                    <option key={sym} value={sym}>
                      {sym}
                    </option>
                  ))}
                </Select>
              </div>
            </div>
          </CardHeader>

          {/* Quick-Ask Chips */}
          <div className="flex flex-wrap items-center gap-1.5 border-b border-[#25334a]/80 bg-[#0e1522] px-5 py-2.5">
            <span className="mr-1 text-[10px] font-semibold uppercase tracking-wider text-[#8fa1bb]">
              Quick Ask:
            </span>
            {QUICK_ASK_CHIPS.map((chip) => (
              <button
                key={chip}
                type="button"
                disabled={chatMutation.isPending}
                onClick={() => handleSend(chip)}
                className="rounded-full border border-[#25334a] bg-[#172133] px-2.5 py-1 text-[11px] text-[#e5edf8] transition-colors hover:border-[#14b8a6]/60 hover:bg-[#14b8a6]/15 hover:text-[#5eead4] disabled:opacity-50"
              >
                {chip}
              </button>
            ))}
          </div>

          {/* Messages Feed */}
          <CardContent className="flex-1 space-y-4 overflow-y-auto bg-[#0b111c]/60 p-5">
            {messages.length === 0 ? (
              <EmptyState
                icon={Sparkles}
                title="Ready for grounded telemetry queries"
                description="Ask about risk rejections, market regime, missing entries, agent health, or backtest results. Prompt-injection or direct order commands are blocked automatically."
                className="my-12"
              />
            ) : (
              messages.map((msg) => {
                const isOperator = msg.role === "operator";
                const citedEvents = msg.cited_events ?? [];
                const citedEntities = msg.cited_entities ?? {};
                const entityKeys = Object.keys(citedEntities).filter(
                  (k) => k !== "blocked" && k !== "flags"
                );
                const hasEvidence = citedEvents.length > 0 || entityKeys.length > 0;
                const expanded = expandedEvidenceId === msg.id;

                return (
                  <div
                    key={msg.id}
                    className={cn(
                      "flex flex-col gap-1.5",
                      isOperator ? "items-end" : "items-start"
                    )}
                  >
                    <div className="flex items-center gap-2 text-[11px] text-[#8fa1bb]">
                      <span className="font-semibold text-[#e5edf8]">
                        {isOperator ? "Operator" : msg.agent_id}
                      </span>
                      {!isOperator && msg.blocked && (
                        <Badge variant="crimson">
                          <ShieldAlert className="h-3 w-3" />
                          POLICY REFUSAL
                        </Badge>
                      )}
                      {!isOperator && !msg.blocked && (
                        <Badge variant={msg.used_llm ? "blue" : "teal"}>
                          <Cpu className="h-3 w-3" />
                          {msg.used_llm ? msg.model_id ?? "LLM" : "Deterministic Grounded"}
                        </Badge>
                      )}
                      {!isOperator && typeof msg.latency_ms === "number" && (
                        <span className="font-mono-num text-[10px]">
                          {formatDuration(msg.latency_ms)}
                        </span>
                      )}
                      <span className="font-mono-num text-[10px]">
                        {formatUTC(msg.timestamp_utc, { includeDate: false })}
                      </span>
                    </div>

                    <div
                      className={cn(
                        "max-w-[90%] rounded-lg border px-4 py-3 text-sm leading-relaxed",
                        isOperator
                          ? "border-[#14b8a6]/35 bg-[#14b8a6]/12 text-[#e5edf8]"
                          : msg.blocked
                            ? "border-[#ef4444]/50 bg-[#ef4444]/10 text-[#fecaca]"
                            : "border-[#25334a] bg-[#111827] text-[#e5edf8]"
                      )}
                    >
                      <p className="whitespace-pre-wrap">{msg.text}</p>

                      {!isOperator && msg.blocked && (msg.flags?.length ?? 0) > 0 && (
                        <div className="mt-2.5 flex flex-wrap items-center gap-1.5 border-t border-[#ef4444]/30 pt-2">
                          <span className="text-[10px] font-semibold uppercase tracking-wider text-[#fca5a5]">
                            Blocked Patterns:
                          </span>
                          {msg.flags?.map((flag) => (
                            <Badge key={flag} variant="crimson" className="font-mono-num text-[10px]">
                              {flag}
                            </Badge>
                          ))}
                        </div>
                      )}

                      {!isOperator && hasEvidence && (
                        <div className="mt-3 border-t border-[#25334a]/80 pt-2.5">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className="text-[10px] font-semibold uppercase tracking-wider text-[#8fa1bb]">
                                Evidence Citations:
                              </span>
                              {citedEvents.slice(0, 5).map((evId) => (
                                <Badge
                                  key={evId}
                                  variant="outline"
                                  className="font-mono-num text-[10px]"
                                >
                                  evt:{evId.slice(0, 8)}
                                </Badge>
                              ))}
                              {entityKeys.map((key) => (
                                <Badge
                                  key={key}
                                  variant="blue"
                                  className="text-[10px]"
                                >
                                  {key}
                                </Badge>
                              ))}
                            </div>
                            <button
                              type="button"
                              onClick={() =>
                                setExpandedEvidenceId(expanded ? null : msg.id)
                              }
                              className="text-[11px] font-medium text-[#14b8a6] hover:underline"
                            >
                              {expanded ? "Hide Payload" : "Inspect Citations"}
                            </button>
                          </div>

                          {expanded && (
                            <pre className="font-mono-num mt-2 max-h-56 overflow-auto rounded border border-[#25334a] bg-[#0b111c] p-2.5 text-[11px] text-[#8fa1bb]">
                              {sanitizeJsonPreview({
                                cited_events: citedEvents,
                                cited_entities: citedEntities,
                              })}
                            </pre>
                          )}
                        </div>
                      )}
                    </div>
                  </div>
                );
              })
            )}

            {chatMutation.isPending && (
              <div className="flex items-center gap-2 rounded-md border border-[#25334a] bg-[#111827] px-4 py-3 text-xs text-[#8fa1bb]">
                <RefreshCw className="h-3.5 w-3.5 animate-spin text-[#14b8a6]" />
                Grounding response from live runtime telemetry...
              </div>
            )}

            {chatMutation.isError && (
              <Alert variant="danger" title="Chat request failed">
                {extractErrorMessage(chatMutation.error)}
              </Alert>
            )}
            <div ref={scrollEndRef} />
          </CardContent>

          {/* Input Bar */}
          <form
            onSubmit={(e) => {
              e.preventDefault();
              handleSend();
            }}
            className="flex items-center gap-2 border-t border-[#25334a] bg-[#111827] px-5 py-3.5"
          >
            <Input
              value={promptInput}
              onChange={(e) => setPromptInput(e.target.value)}
              placeholder={`Ask ${targetAgentId} (EN/ID) — e.g. "Mengapa tidak ada entry?"`}
              disabled={chatMutation.isPending}
              className="flex-1"
            />
            <Button
              type="submit"
              disabled={!promptInput.trim() || chatMutation.isPending}
            >
              <Send className="h-4 w-4" />
              Send
            </Button>
          </form>
        </Card>

        {/* Right: Run ATLAS Cycle & Safety Status */}
        <div className="flex flex-col gap-5 xl:col-span-4">
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <Play className="h-4 w-4 text-[#14b8a6]" />
                Run ATLAS Cycle
              </CardTitle>
              <CardDescription>
                Triggers a full multi-agent analysis cycle through risk gating (C01 AEGIS) in the active mode.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              <div className="grid grid-cols-2 gap-3">
                <div className="space-y-1">
                  <label className="text-[11px] font-medium text-[#8fa1bb]">
                    Symbol
                  </label>
                  <Select
                    value={cycleSymbol}
                    onChange={(e) => setCycleSymbol(e.target.value)}
                  >
                    {SYMBOLS.filter(Boolean).map((sym) => (
                      <option key={sym} value={sym}>
                        {sym}
                      </option>
                    ))}
                  </Select>
                </div>
                <div className="space-y-1">
                  <label className="text-[11px] font-medium text-[#8fa1bb]">
                    Timeframe
                  </label>
                  <Select
                    value={cycleTimeframe}
                    onChange={(e) => setCycleTimeframe(e.target.value as Timeframe)}
                  >
                    {TIMEFRAMES.map((tf) => (
                      <option key={tf} value={tf}>
                        {tf}
                      </option>
                    ))}
                  </Select>
                </div>
              </div>

              <Button
                className="w-full"
                onClick={() => cycleMutation.mutate()}
                disabled={cycleMutation.isPending}
              >
                {cycleMutation.isPending ? (
                  <>
                    <RefreshCw className="h-4 w-4 animate-spin" />
                    Running ATLAS Cycle...
                  </>
                ) : (
                  <>
                    <Play className="h-4 w-4" />
                    Run ATLAS Cycle
                  </>
                )}
              </Button>

              {cycleMutation.isError && (
                <Alert variant="danger" title="Cycle execution failed">
                  {extractErrorMessage(cycleMutation.error)}
                </Alert>
              )}

              {cycleResult && (
                <div className="space-y-2 rounded-md border border-[#25334a] bg-[#0b111c] p-3">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[11px] font-semibold uppercase tracking-wider text-[#8fa1bb]">
                      Latest Cycle Result
                    </span>
                    <Badge
                      variant={
                        String(cycleResult.status ?? "").includes("ERROR") ||
                        String(cycleResult.status ?? "").includes("FAIL")
                          ? "crimson"
                          : "teal"
                      }
                    >
                      {String(cycleResult.status ?? "COMPLETED")}
                    </Badge>
                  </div>
                  <div className="space-y-1 text-xs text-[#8fa1bb]">
                    {cycleResult.workflow_run_id != null && (
                      <div className="flex justify-between gap-2">
                        <span>Workflow Run</span>
                        <span className="font-mono-num text-[#e5edf8]">
                          {String(cycleResult.workflow_run_id).slice(0, 14)}
                        </span>
                      </div>
                    )}
                    {cycleResult.rejection_reason != null && (
                      <div className="flex justify-between gap-2">
                        <span>Outcome Note</span>
                        <span className="font-mono-num text-right text-[#fcd34d]">
                          {String(cycleResult.rejection_reason)}
                        </span>
                      </div>
                    )}
                  </div>
                  <pre className="font-mono-num max-h-48 overflow-auto rounded border border-[#25334a]/70 bg-[#111827] p-2 text-[10px] text-[#8fa1bb]">
                    {sanitizeJsonPreview(cycleResult)}
                  </pre>
                </div>
              )}
            </CardContent>
          </Card>

          {/* Roster Summary Card */}
          <Card>
            <CardHeader>
              <CardTitle>Roster Readiness</CardTitle>
              <CardDescription>
                Live snapshot of all registered NEXUS agents
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              {agentsQuery.isLoading ? (
                <div className="space-y-2">
                  <Skeleton className="h-8 w-full" />
                  <Skeleton className="h-8 w-full" />
                </div>
              ) : agentsQuery.isError ? (
                <Alert variant="warning" title="Unable to load roster">
                  {extractErrorMessage(agentsQuery.error)}
                </Alert>
              ) : (
                <div className="grid grid-cols-3 gap-2">
                  <div className="rounded-md border border-[#25334a] bg-[#0b111c] p-3">
                    <div className="text-[10px] uppercase tracking-wider text-[#8fa1bb]">
                      Total
                    </div>
                    <div className="font-mono-num mt-1 text-lg font-semibold text-[#e5edf8]">
                      {agents.length}
                    </div>
                  </div>
                  <div className="rounded-md border border-[#25334a] bg-[#0b111c] p-3">
                    <div className="text-[10px] uppercase tracking-wider text-[#8fa1bb]">
                      Enabled
                    </div>
                    <div className="font-mono-num mt-1 text-lg font-semibold text-[#10b981]">
                      {agents.filter((a) => a.enabled).length}
                    </div>
                  </div>
                  <div className="rounded-md border border-[#25334a] bg-[#0b111c] p-3">
                    <div className="text-[10px] uppercase tracking-wider text-[#8fa1bb]">
                      Alerts
                    </div>
                    <div
                      className={cn(
                        "font-mono-num mt-1 text-lg font-semibold",
                        degradedCount > 0 ? "text-[#ef4444]" : "text-[#8fa1bb]"
                      )}
                    >
                      {degradedCount}
                    </div>
                  </div>
                </div>
              )}

              <Alert variant="info" title="Security Boundary">
                <span className="flex items-start gap-1.5">
                  <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#93c5fd]" />
                  AI Command enforces prompt-injection detection and has zero direct access to broker order execution. Only C01 AEGIS-approved proposals can reach D01 STRIKE.
                </span>
              </Alert>
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  );
}

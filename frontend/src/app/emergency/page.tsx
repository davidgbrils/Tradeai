"use client";

import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  Ban,
  CheckCircle2,
  KeyRound,
  OctagonX,
  PauseCircle,
  Play,
  Power,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  ShieldCheck,
  Square,
} from "lucide-react";
import { ApiError, apiRequest } from "@/lib/api";
import type { StrategySummary } from "@/lib/types";
import { cn, formatUTC } from "@/lib/utils";
import { useSystemStore } from "@/store/systemStore";
import { Alert } from "@/components/ui/alert";
import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";

interface ExecutionControlsSnapshot {
  entries_paused: boolean;
  entries_paused_reason: string;
  entries_paused_at: string | null;
  service_stopped: boolean;
  service_stopped_reason: string;
  service_stopped_at: string | null;
  stopped_strategies: Record<string, string>;
  emergency_stop_active: boolean;
  emergency_stop_reason: string;
  emergency_stop_at: string | null;
  monitoring_active: boolean;
}

interface EmergencyStatusResponse {
  kill_switch_active: boolean;
  execution_controls: ExecutionControlsSnapshot;
  bot_status: string;
  timestamp_utc: string;
}

interface BotStatusResponse {
  status: string;
  mode: string;
  active_strategy_ids: string[];
  symbols: string[];
  started_at: string | null;
  updated_at: string;
  last_error: string | null;
  execution_controls: ExecutionControlsSnapshot;
  kill_switch_active: boolean;
}

interface EmergencyCloseReport {
  ok: boolean;
  authorized_by: string;
  reason: string;
  attempted_count: number;
  closed_count: number;
  failed_count: number;
  foreign_positions_untouched: number;
  cancelled_pending_count: number;
  executed_at: string;
}

function errorMessage(err: unknown): string {
  if (err instanceof ApiError) return err.message;
  if (err instanceof Error) return err.message;
  return "Unexpected error";
}

function isAuthError(err: unknown): boolean {
  return err instanceof ApiError && err.status === 401;
}

function botBadgeVariant(status: string | undefined): BadgeVariant {
  if (status === "RUNNING") return "emerald";
  if (status === "PAUSED") return "amber";
  return "crimson";
}

export default function EmergencyPage() {
  const queryClient = useQueryClient();
  const apiToken = useSystemStore((s) => s.apiToken);
  const setApiToken = useSystemStore((s) => s.setApiToken);
  const setEmergencyPaused = useSystemStore((s) => s.setEmergencyPaused);

  const [showTokenBar, setShowTokenBar] = React.useState(false);
  const [tokenDraft, setTokenDraft] = React.useState("");

  // Per-card inputs
  const [pauseReason, setPauseReason] = React.useState("operator_pause_entries");
  const [stopStrategyId, setStopStrategyId] = React.useState("");
  const [customStrategyId, setCustomStrategyId] = React.useState("");
  const [stopStrategyReason, setStopStrategyReason] = React.useState("operator_stop_strategy");
  const [stopServiceReason, setStopServiceReason] = React.useState("operator_stop_service");
  const [stopServiceConfirmOpen, setStopServiceConfirmOpen] = React.useState(false);

  // Authorized Emergency Close state
  const [closeAuthorizedBy, setCloseAuthorizedBy] = React.useState("");
  const [closeReason, setCloseReason] = React.useState("");
  const [closeDialogOpen, setCloseDialogOpen] = React.useState(false);
  const [closeConfirmText, setCloseConfirmText] = React.useState("");
  const [closeReport, setCloseReport] = React.useState<EmergencyCloseReport | null>(null);

  // Reset / Resume state
  const [resetReason, setResetReason] = React.useState("operator_verified_recovery");
  const [resetDialogOpen, setResetDialogOpen] = React.useState(false);

  const [feedback, setFeedback] = React.useState<{
    variant: "success" | "warning" | "danger";
    title: string;
    text: string;
  } | null>(null);

  const emergencyQuery = useQuery({
    queryKey: ["emergency", "status"],
    queryFn: () => apiRequest<EmergencyStatusResponse>("/emergency/status"),
    refetchInterval: 4_000,
  });

  const botQuery = useQuery({
    queryKey: ["bot", "status"],
    queryFn: () => apiRequest<BotStatusResponse>("/bot/status"),
    refetchInterval: 4_000,
  });

  const strategiesQuery = useQuery({
    queryKey: ["strategies", "emergency"],
    queryFn: () => apiRequest<StrategySummary[]>("/strategies"),
    staleTime: 30_000,
  });

  const emergency = emergencyQuery.data ?? null;
  const bot = botQuery.data ?? null;
  const controls = emergency?.execution_controls ?? bot?.execution_controls ?? null;

  React.useEffect(() => {
    if (emergency) {
      setEmergencyPaused(
        Boolean(
          emergency.kill_switch_active ||
            emergency.execution_controls?.entries_paused ||
            emergency.execution_controls?.service_stopped
        )
      );
    }
  }, [emergency, setEmergencyPaused]);

  React.useEffect(() => {
    const firstStrategy = strategiesQuery.data?.[0];
    if (!stopStrategyId && firstStrategy) {
      setStopStrategyId(firstStrategy.strategy_id);
    }
  }, [strategiesQuery.data, stopStrategyId]);

  const invalidateControlState = () => {
    void queryClient.invalidateQueries({ queryKey: ["emergency", "status"] });
    void queryClient.invalidateQueries({ queryKey: ["bot", "status"] });
    void queryClient.invalidateQueries({ queryKey: ["risk", "status"] });
    void queryClient.invalidateQueries({ queryKey: ["strategies"] });
  };

  const handleMutationError = (label: string, err: unknown) => {
    if (isAuthError(err)) setShowTokenBar(true);
    setFeedback({
      variant: "danger",
      title: `${label} Failed`,
      text: isAuthError(err)
        ? "Authorization required (401): enter your operator API token above to execute emergency or bot controls."
        : errorMessage(err),
    });
  };

  // Bot lifecycle mutations
  const botActionMutation = useMutation({
    mutationFn: (action: "start" | "pause" | "stop") =>
      apiRequest<BotStatusResponse>(`/bot/${action}`, { method: "POST" }),
    onSuccess: (res, action) => {
      setFeedback({
        variant: action === "start" ? "success" : "warning",
        title: `Bot ${action.toUpperCase()}`,
        text: `Bot state is now ${res.status} (mode: ${res.mode}).`,
      });
      invalidateControlState();
    },
    onError: (err) => handleMutationError("Bot Control", err),
  });

  // Control 1: Pause New Entries
  const pauseEntriesMutation = useMutation({
    mutationFn: (reason: string) =>
      apiRequest<EmergencyStatusResponse>("/emergency/pause-entries", {
        method: "POST",
        body: { reason },
      }),
    onSuccess: () => {
      setFeedback({
        variant: "warning",
        title: "New Entries Paused",
        text: "All new entry proposals are blocked. Active positions remain monitored by D02 RADAR and protected by D03 GUARD.",
      });
      invalidateControlState();
    },
    onError: (err) => handleMutationError("Pause Entries", err),
  });

  // Control 2: Stop Strategy
  const stopStrategyMutation = useMutation({
    mutationFn: (payload: { strategy_id: string; reason: string }) =>
      apiRequest<EmergencyStatusResponse>("/emergency/stop-strategy", {
        method: "POST",
        body: payload,
      }),
    onSuccess: (_res, vars) => {
      setFeedback({
        variant: "warning",
        title: `Strategy Stopped: ${vars.strategy_id}`,
        text: `Strategy "${vars.strategy_id}" halted independently without stopping the entire service.`,
      });
      invalidateControlState();
    },
    onError: (err) => handleMutationError("Stop Strategy", err),
  });

  // Control 3: Stop Service
  const stopServiceMutation = useMutation({
    mutationFn: (reason: string) =>
      apiRequest<EmergencyStatusResponse>("/emergency/stop-service", {
        method: "POST",
        body: { reason },
      }),
    onSuccess: () => {
      setStopServiceConfirmOpen(false);
      setFeedback({
        variant: "danger",
        title: "Trading Service Stopped",
        text: "Service loop halted, AEGIS kill switch activated, and bot marked STOPPED. Existing broker positions were NOT auto-closed.",
      });
      invalidateControlState();
    },
    onError: (err) => {
      setStopServiceConfirmOpen(false);
      handleMutationError("Stop Service", err);
    },
  });

  // Control 4: Authorized Emergency Close
  const closeAllMutation = useMutation({
    mutationFn: (payload: { reason: string }) =>
      apiRequest<EmergencyCloseReport>("/emergency/close-all", {
        method: "POST",
        body: payload,
      }),
    onSuccess: (report) => {
      setCloseDialogOpen(false);
      setCloseConfirmText("");
      setCloseReport(report);
      setFeedback({
        variant: report.failed_count > 0 ? "danger" : "warning",
        title: report.failed_count > 0 ? "Emergency Close Completed With Failures" : "Emergency Close Executed",
        text: `Closed ${report.closed_count}/${report.attempted_count} NEXUS-owned positions (failed: ${report.failed_count}, cancelled pending: ${report.cancelled_pending_count}, foreign untouched: ${report.foreign_positions_untouched}).`,
      });
      invalidateControlState();
      void queryClient.invalidateQueries({ queryKey: ["trading", "positions"] });
    },
    onError: (err) => {
      setCloseDialogOpen(false);
      setCloseConfirmText("");
      handleMutationError("Authorized Emergency Close", err);
    },
  });

  // Reset / Resume
  const resetMutation = useMutation({
    mutationFn: (reason: string) =>
      apiRequest<EmergencyStatusResponse>("/emergency/reset", {
        method: "POST",
        body: { reason },
      }),
    onSuccess: () => {
      setResetDialogOpen(false);
      setFeedback({
        variant: "success",
        title: "Emergency Flags Reset",
        text: "Kill switch, service stop, and entry pause flags cleared. Bot remains stopped until explicitly started.",
      });
      invalidateControlState();
    },
    onError: (err) => {
      setResetDialogOpen(false);
      handleMutationError("Emergency Reset", err);
    },
  });

  const handleSaveToken = (e: React.FormEvent) => {
    e.preventDefault();
    setApiToken(tokenDraft.trim() || null);
    setTokenDraft("");
    setShowTokenBar(false);
  };

  const resolvedStrategyId =
    stopStrategyId === "__custom__" ? customStrategyId.trim() : stopStrategyId.trim();

  const stoppedStrategiesEntries = Object.entries(controls?.stopped_strategies ?? {});

  const canOpenCloseDialog =
    closeAuthorizedBy.trim().length > 0 && closeReason.trim().length > 0;
  const closeConfirmed = closeConfirmText.trim().toUpperCase() === "CLOSE ALL";

  return (
    <div className="space-y-6 p-4 sm:p-6">
      {/* Header */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-lg font-semibold tracking-tight text-[#e5edf8]">
              Emergency Control — Section 20
            </h2>
            <Badge variant={botBadgeVariant(bot?.status ?? emergency?.bot_status)}>
              BOT: {bot?.status ?? emergency?.bot_status ?? "—"}
            </Badge>
            <Badge variant={emergency?.kill_switch_active ? "crimson" : "emerald"}>
              KILL SWITCH: {emergency?.kill_switch_active ? "ACTIVE" : "STANDBY"}
            </Badge>
          </div>
          <p className="mt-1 text-xs text-[#8fa1bb]">
            Four explicitly separated operational controls with strict audit logging and magic-number isolation.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => setShowTokenBar((v) => !v)}
          >
            <KeyRound className="h-3.5 w-3.5" aria-hidden="true" />
            {apiToken ? "API Token Set" : "Set API Token"}
          </Button>
          <Button
            variant="secondary"
            size="sm"
            onClick={() => {
              void emergencyQuery.refetch();
              void botQuery.refetch();
            }}
          >
            <RefreshCw
              className={cn(
                "h-3.5 w-3.5",
                (emergencyQuery.isFetching || botQuery.isFetching) && "animate-spin"
              )}
              aria-hidden="true"
            />
            Refresh
          </Button>
        </div>
      </div>

      {/* Inline Token Bar */}
      {showTokenBar && (
        <Card className="border-[#14b8a6]/35 bg-[#0e1522]">
          <CardContent className="flex flex-col gap-3 p-4 sm:flex-row sm:items-center">
            <div className="min-w-0 flex-1 text-xs text-[#8fa1bb]">
              <span className="font-semibold text-[#e5edf8]">Operator Bearer Token</span> — required for all emergency and bot control endpoints.
            </div>
            <form onSubmit={handleSaveToken} className="flex items-center gap-2">
              <Input
                type="password"
                placeholder={apiToken ? "Replace saved token..." : "Enter NEXUS_API_TOKEN"}
                value={tokenDraft}
                onChange={(e) => setTokenDraft(e.target.value)}
                className="w-56 font-mono-num text-xs"
              />
              <Button type="submit" size="sm">Save</Button>
              {apiToken && (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => {
                    setApiToken(null);
                    setShowTokenBar(false);
                  }}
                >
                  Clear
                </Button>
              )}
            </form>
          </CardContent>
        </Card>
      )}

      {feedback && (
        <Alert variant={feedback.variant} title={feedback.title}>
          {feedback.text}
        </Alert>
      )}

      {(emergencyQuery.isError || botQuery.isError) && (
        <Alert variant="danger" title="Failed to read live control status">
          {errorMessage(emergencyQuery.error ?? botQuery.error)}
        </Alert>
      )}

      {/* Live Bot Status & Reset/Resume Panel */}
      <Card>
        <CardHeader className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <CardTitle className="flex items-center gap-2">
              <Activity className="h-4 w-4 text-[#14b8a6]" aria-hidden="true" />
              Live Bot & Safety Flag Telemetry
            </CardTitle>
            <CardDescription>
              Polled every 4s from /api/v1/bot/status and /api/v1/emergency/status.
            </CardDescription>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button
              size="sm"
              variant="success"
              disabled={botActionMutation.isPending}
              onClick={() => botActionMutation.mutate("start")}
            >
              <Play className="h-3.5 w-3.5" aria-hidden="true" />
              Start Bot
            </Button>
            <Button
              size="sm"
              variant="secondary"
              disabled={botActionMutation.isPending}
              onClick={() => botActionMutation.mutate("pause")}
            >
              <PauseCircle className="h-3.5 w-3.5" aria-hidden="true" />
              Pause Bot
            </Button>
            <Button
              size="sm"
              variant="outline"
              disabled={botActionMutation.isPending}
              onClick={() => botActionMutation.mutate("stop")}
            >
              <Square className="h-3.5 w-3.5" aria-hidden="true" />
              Stop Bot
            </Button>
            <Button
              size="sm"
              variant="outline"
              className="border-[#14b8a6]/45 text-[#5eead4] hover:bg-[#14b8a6]/15"
              onClick={() => setResetDialogOpen(true)}
            >
              <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
              Reset / Resume
            </Button>
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          {emergencyQuery.isLoading || botQuery.isLoading ? (
            <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
              {Array.from({ length: 5 }).map((_, i) => (
                <Skeleton key={i} className="h-16 w-full" />
              ))}
            </div>
          ) : (
            <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
              <div className="rounded border border-[#25334a] bg-[#0e1522] p-3">
                <div className="text-[10px] uppercase tracking-wider text-[#8fa1bb]">
                  Bot Status
                </div>
                <div className="mt-1">
                  <Badge variant={botBadgeVariant(bot?.status)}>{bot?.status ?? "—"}</Badge>
                </div>
                <div className="mt-1 font-mono-num text-[10px] text-[#8fa1bb]">
                  Mode: {bot?.mode ?? "—"}
                </div>
              </div>
              <div className="rounded border border-[#25334a] bg-[#0e1522] p-3">
                <div className="text-[10px] uppercase tracking-wider text-[#8fa1bb]">
                  Entries Gate
                </div>
                <div className="mt-1">
                  <Badge variant={controls?.entries_paused ? "amber" : "emerald"}>
                    {controls?.entries_paused ? "PAUSED" : "OPEN"}
                  </Badge>
                </div>
                {controls?.entries_paused_reason && (
                  <div className="mt-1 truncate text-[10px] text-[#8fa1bb]" title={controls.entries_paused_reason}>
                    {controls.entries_paused_reason}
                  </div>
                )}
              </div>
              <div className="rounded border border-[#25334a] bg-[#0e1522] p-3">
                <div className="text-[10px] uppercase tracking-wider text-[#8fa1bb]">
                  Service Loop
                </div>
                <div className="mt-1">
                  <Badge variant={controls?.service_stopped ? "crimson" : "emerald"}>
                    {controls?.service_stopped ? "STOPPED" : "ACTIVE"}
                  </Badge>
                </div>
                {controls?.service_stopped_reason && (
                  <div className="mt-1 truncate text-[10px] text-[#8fa1bb]" title={controls.service_stopped_reason}>
                    {controls.service_stopped_reason}
                  </div>
                )}
              </div>
              <div className="rounded border border-[#25334a] bg-[#0e1522] p-3">
                <div className="text-[10px] uppercase tracking-wider text-[#8fa1bb]">
                  Position Monitor
                </div>
                <div className="mt-1">
                  <Badge variant={controls?.monitoring_active ? "teal" : "crimson"}>
                    {controls?.monitoring_active ? (
                      <>
                        <ShieldCheck className="h-3 w-3" aria-hidden="true" />
                        RADAR ACTIVE
                      </>
                    ) : (
                      <>
                        <ShieldAlert className="h-3 w-3" aria-hidden="true" />
                        INACTIVE
                      </>
                    )}
                  </Badge>
                </div>
                <div className="mt-1 text-[10px] text-[#8fa1bb]">D02 RADAR / D03 GUARD</div>
              </div>
              <div className="rounded border border-[#25334a] bg-[#0e1522] p-3">
                <div className="text-[10px] uppercase tracking-wider text-[#8fa1bb]">
                  Kill Switch
                </div>
                <div className="mt-1">
                  <Badge variant={emergency?.kill_switch_active ? "crimson" : "emerald"}>
                    {emergency?.kill_switch_active ? "ENGAGED" : "STANDBY"}
                  </Badge>
                </div>
                <div className="mt-1 font-mono-num text-[10px] text-[#8fa1bb]">
                  {emergency ? formatUTC(emergency.timestamp_utc, { includeDate: false }) : "—"}
                </div>
              </div>
            </div>
          )}

          <div className="flex flex-wrap gap-x-6 gap-y-2 text-[11px] text-[#8fa1bb]">
            <span>
              Active strategies:{" "}
              <strong className="font-mono-num text-[#e5edf8]">
                {bot?.active_strategy_ids?.length
                  ? bot.active_strategy_ids.join(", ")
                  : "None"}
              </strong>
            </span>
            <span>
              Symbols:{" "}
              <strong className="font-mono-num text-[#e5edf8]">
                {bot?.symbols?.join(", ") || "—"}
              </strong>
            </span>
            <span className="font-mono-num">
              Started: {bot?.started_at ? formatUTC(bot.started_at) : "—"}
            </span>
            <span className="font-mono-num">
              Updated: {bot?.updated_at ? formatUTC(bot.updated_at) : "—"}
            </span>
          </div>

          {bot?.last_error && (
            <Alert variant="danger" title="Last Bot Error">
              {bot.last_error}
            </Alert>
          )}
        </CardContent>
      </Card>

      {/* 4 DISTINCTLY SEPARATED SECTION 20 CONTROL CARDS */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        {/* 1. Pause New Entries */}
        <Card className="flex flex-col border-[#f59e0b]/40">
          <CardHeader className="bg-[#f59e0b]/5">
            <div className="flex items-center justify-between gap-2">
              <CardTitle className="flex items-center gap-2 text-[#fde68a]">
                <PauseCircle className="h-5 w-5 text-[#f59e0b]" aria-hidden="true" />
                1. Pause New Entries
              </CardTitle>
              <Badge variant={controls?.entries_paused ? "amber" : "outline"}>
                {controls?.entries_paused ? "ACTIVE" : "READY"}
              </Badge>
            </div>
            <CardDescription>
              Endpoint: <code className="font-mono-num text-[#e5edf8]">POST /api/v1/emergency/pause-entries</code>
            </CardDescription>
          </CardHeader>
          <CardContent className="flex-1 space-y-3">
            <Alert variant="warning" title="RADAR Monitoring Remains Active">
              Halts all new entry proposals and sets bot status to PAUSED.{" "}
              <strong>
                Active open positions REMAIN actively monitored by D02 RADAR and protected by D03 GUARD.
              </strong>
            </Alert>
            <label className="block space-y-1 text-xs">
              <span className="text-[#8fa1bb]">Pause Reason (audited)</span>
              <Input
                value={pauseReason}
                onChange={(e) => setPauseReason(e.target.value)}
                placeholder="operator_pause_entries"
              />
            </label>
          </CardContent>
          <CardFooter className="justify-end">
            <Button
              variant="secondary"
              className="border-[#f59e0b]/45 bg-[#f59e0b]/15 text-[#fde68a] hover:bg-[#f59e0b]/25"
              disabled={pauseEntriesMutation.isPending}
              onClick={() =>
                pauseEntriesMutation.mutate(pauseReason.trim() || "operator_pause_entries")
              }
            >
              <PauseCircle className="h-4 w-4" aria-hidden="true" />
              {pauseEntriesMutation.isPending ? "Pausing..." : "Pause New Entries"}
            </Button>
          </CardFooter>
        </Card>

        {/* 2. Stop Strategy */}
        <Card className="flex flex-col border-[#3b82f6]/40">
          <CardHeader className="bg-[#3b82f6]/5">
            <div className="flex items-center justify-between gap-2">
              <CardTitle className="flex items-center gap-2 text-[#bfdbfe]">
                <Ban className="h-5 w-5 text-[#3b82f6]" aria-hidden="true" />
                2. Stop Strategy
              </CardTitle>
              <Badge variant={stoppedStrategiesEntries.length > 0 ? "blue" : "outline"}>
                {stoppedStrategiesEntries.length} STOPPED
              </Badge>
            </div>
            <CardDescription>
              Endpoint: <code className="font-mono-num text-[#e5edf8]">POST /api/v1/emergency/stop-strategy</code>
            </CardDescription>
          </CardHeader>
          <CardContent className="flex-1 space-y-3">
            <p className="text-xs leading-relaxed text-[#8fa1bb]">
              Isolates and disables a single strategy by ID without interrupting other strategies, the service loop, or open position monitoring.
            </p>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <label className="space-y-1 text-xs">
                <span className="text-[#8fa1bb]">Target Strategy</span>
                <Select
                  value={stopStrategyId}
                  onChange={(e) => setStopStrategyId(e.target.value)}
                >
                  {(strategiesQuery.data ?? []).map((s) => (
                    <option key={s.strategy_id} value={s.strategy_id}>
                      {s.strategy_id} ({s.name})
                    </option>
                  ))}
                  <option value="__custom__">Custom Strategy ID...</option>
                </Select>
              </label>
              <label className="space-y-1 text-xs">
                <span className="text-[#8fa1bb]">Reason</span>
                <Input
                  value={stopStrategyReason}
                  onChange={(e) => setStopStrategyReason(e.target.value)}
                  placeholder="operator_stop_strategy"
                />
              </label>
            </div>
            {stopStrategyId === "__custom__" && (
              <label className="block space-y-1 text-xs">
                <span className="text-[#8fa1bb]">Custom Strategy ID</span>
                <Input
                  value={customStrategyId}
                  onChange={(e) => setCustomStrategyId(e.target.value)}
                  placeholder="e.g. ema_pullback_v1"
                  className="font-mono-num"
                />
              </label>
            )}
            {stoppedStrategiesEntries.length > 0 && (
              <div className="rounded border border-[#25334a] bg-[#0b111c] p-2.5 text-[11px]">
                <div className="mb-1 font-semibold text-[#8fa1bb]">Currently Stopped Strategies</div>
                <div className="space-y-1">
                  {stoppedStrategiesEntries.map(([sid, reason]) => (
                    <div key={sid} className="flex items-center justify-between gap-2 font-mono-num">
                      <span className="text-[#93c5fd]">{sid}</span>
                      <span className="truncate text-[#8fa1bb]">{reason}</span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </CardContent>
          <CardFooter className="justify-end">
            <Button
              variant="secondary"
              className="border-[#3b82f6]/45 bg-[#3b82f6]/15 text-[#bfdbfe] hover:bg-[#3b82f6]/25"
              disabled={stopStrategyMutation.isPending || !resolvedStrategyId}
              onClick={() =>
                stopStrategyMutation.mutate({
                  strategy_id: resolvedStrategyId,
                  reason: stopStrategyReason.trim() || "operator_stop_strategy",
                })
              }
            >
              <Ban className="h-4 w-4" aria-hidden="true" />
              {stopStrategyMutation.isPending ? "Stopping..." : "Stop Selected Strategy"}
            </Button>
          </CardFooter>
        </Card>

        {/* 3. Stop Service */}
        <Card className="flex flex-col border-[#f59e0b]/50">
          <CardHeader className="bg-[#f97316]/5">
            <div className="flex items-center justify-between gap-2">
              <CardTitle className="flex items-center gap-2 text-[#fdba74]">
                <Power className="h-5 w-5 text-[#f97316]" aria-hidden="true" />
                3. Stop Service
              </CardTitle>
              <Badge variant={controls?.service_stopped ? "crimson" : "outline"}>
                {controls?.service_stopped ? "STOPPED" : "RUNNING"}
              </Badge>
            </div>
            <CardDescription>
              Endpoint: <code className="font-mono-num text-[#e5edf8]">POST /api/v1/emergency/stop-service</code>
            </CardDescription>
          </CardHeader>
          <CardContent className="flex-1 space-y-3">
            <p className="text-xs leading-relaxed text-[#8fa1bb]">
              Cleanly stops the autonomous trading loop, engages the AEGIS kill switch, and sets bot status to{" "}
              <strong className="text-[#e5edf8]">STOPPED</strong>. Does{" "}
              <strong className="text-[#e5edf8]">NOT</strong> auto-close existing broker positions; broker-side SL/TP remain in place.
            </p>
            <label className="block space-y-1 text-xs">
              <span className="text-[#8fa1bb]">Stop Service Reason (audited)</span>
              <Input
                value={stopServiceReason}
                onChange={(e) => setStopServiceReason(e.target.value)}
                placeholder="operator_stop_service"
              />
            </label>
          </CardContent>
          <CardFooter className="justify-end">
            <Button
              variant="danger"
              disabled={stopServiceMutation.isPending}
              onClick={() => setStopServiceConfirmOpen(true)}
            >
              <Power className="h-4 w-4" aria-hidden="true" />
              Stop Trading Service
            </Button>
          </CardFooter>
        </Card>

        {/* 4. Authorized Emergency Close */}
        <Card className="flex flex-col border-[#ef4444]/60 bg-[#1a1014]">
          <CardHeader className="border-[#ef4444]/30 bg-[#ef4444]/10">
            <div className="flex items-center justify-between gap-2">
              <CardTitle className="flex items-center gap-2 text-[#fecaca]">
                <OctagonX className="h-5 w-5 text-[#ef4444]" aria-hidden="true" />
                4. Authorized Emergency Close
              </CardTitle>
              <Badge variant="crimson">HIGH IMPACT</Badge>
            </div>
            <CardDescription className="text-[#fca5a5]/80">
              Endpoint: <code className="font-mono-num text-[#fecaca]">POST /api/v1/emergency/close-all</code>
            </CardDescription>
          </CardHeader>
          <CardContent className="flex-1 space-y-3">
            <Alert variant="danger" title="Magic-Number Scoped Liquidation">
              Closes <strong>ONLY NEXUS-owned magic positions</strong> (default{" "}
              <span className="font-mono-num">magic_number: 20261225</span>) and cancels pending NEXUS orders.
              Manual trader positions and other EAs remain <strong>untouched</strong>.
            </Alert>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <label className="space-y-1 text-xs">
                <span className="text-[#fecaca]">Authorized By (required) *</span>
                <Input
                  value={closeAuthorizedBy}
                  onChange={(e) => setCloseAuthorizedBy(e.target.value)}
                  placeholder="Operator name / initials"
                  className="border-[#ef4444]/40 bg-[#0b111c]"
                />
              </label>
              <label className="space-y-1 text-xs">
                <span className="text-[#fecaca]">Reason (required) *</span>
                <Input
                  value={closeReason}
                  onChange={(e) => setCloseReason(e.target.value)}
                  placeholder="e.g. abnormal slippage / news shock"
                  className="border-[#ef4444]/40 bg-[#0b111c]"
                />
              </label>
            </div>

            {closeReport && (
              <div className="rounded-md border border-[#25334a] bg-[#0b111c] p-3 font-mono-num text-[11px] text-[#e5edf8]">
                <div className="mb-1 flex items-center gap-1.5 text-xs font-semibold">
                  <CheckCircle2 className="h-3.5 w-3.5 text-[#f59e0b]" />
                  Last Emergency Close Report
                </div>
                <div className="grid grid-cols-2 gap-x-4 gap-y-1 text-[#8fa1bb]">
                  <span>Attempted: <strong className="text-[#e5edf8]">{closeReport.attempted_count}</strong></span>
                  <span>Closed: <strong className="text-[#6ee7b7]">{closeReport.closed_count}</strong></span>
                  <span>Failed: <strong className={closeReport.failed_count > 0 ? "text-[#fca5a5]" : "text-[#e5edf8]"}>{closeReport.failed_count}</strong></span>
                  <span>Pending Cancelled: <strong className="text-[#e5edf8]">{closeReport.cancelled_pending_count}</strong></span>
                  <span>Foreign Untouched: <strong className="text-[#5eead4]">{closeReport.foreign_positions_untouched}</strong></span>
                  <span>At: <strong className="text-[#e5edf8]">{formatUTC(closeReport.executed_at, { includeDate: false })}</strong></span>
                </div>
              </div>
            )}
          </CardContent>
          <CardFooter className="justify-between border-[#ef4444]/25 bg-[#120b0e]">
            <span className="text-[11px] text-[#fca5a5]/80">
              {canOpenCloseDialog
                ? "Ready for final confirmation dialog."
                : "Fill Authorized By & Reason to unlock."}
            </span>
            <Button
              variant="danger"
              className="border-[#ef4444] bg-[#ef4444] font-semibold text-[#0b111c] hover:bg-[#dc2626]"
              disabled={!canOpenCloseDialog || closeAllMutation.isPending}
              onClick={() => {
                setCloseConfirmText("");
                setCloseDialogOpen(true);
              }}
            >
              <OctagonX className="h-4 w-4" aria-hidden="true" />
              Authorize Emergency Close...
            </Button>
          </CardFooter>
        </Card>
      </div>

      {/* Stop Service Confirmation Dialog */}
      <Dialog open={stopServiceConfirmOpen} onOpenChange={setStopServiceConfirmOpen}>
        <DialogContent onClose={() => setStopServiceConfirmOpen(false)} className="max-w-md">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2 text-[#fdba74]">
              <Power className="h-4 w-4" aria-hidden="true" />
              Confirm Stop Service
            </DialogTitle>
            <DialogDescription>
              Halts the trading loop and engages AEGIS kill switch. Broker positions are NOT automatically closed.
            </DialogDescription>
          </DialogHeader>
          <DialogBody className="text-xs text-[#8fa1bb]">
            Reason to audit:{" "}
            <span className="font-mono-num text-[#e5edf8]">
              {stopServiceReason.trim() || "operator_stop_service"}
            </span>
          </DialogBody>
          <DialogFooter>
            <Button variant="ghost" onClick={() => setStopServiceConfirmOpen(false)}>
              Cancel
            </Button>
            <Button
              variant="danger"
              disabled={stopServiceMutation.isPending}
              onClick={() =>
                stopServiceMutation.mutate(
                  stopServiceReason.trim() || "operator_stop_service"
                )
              }
            >
              {stopServiceMutation.isPending ? "Stopping..." : "Confirm Stop Service"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Authorized Emergency Close Final Dialog */}
      <Dialog open={closeDialogOpen} onOpenChange={setCloseDialogOpen}>
        <DialogContent onClose={() => setCloseDialogOpen(false)} className="max-w-lg border-[#ef4444]/60">
          <DialogHeader className="bg-[#ef4444]/10">
            <DialogTitle className="flex items-center gap-2 text-[#fecaca]">
              <OctagonX className="h-5 w-5 text-[#ef4444]" aria-hidden="true" />
              Final Confirmation — Authorized Emergency Close
            </DialogTitle>
            <DialogDescription className="text-[#fca5a5]/90">
              Closes ONLY NEXUS-owned magic positions and cancels pending NEXUS orders.
            </DialogDescription>
          </DialogHeader>
          <DialogBody className="space-y-4">
            <div className="rounded border border-[#25334a] bg-[#0e1522] p-3 text-xs">
              <div className="flex justify-between">
                <span className="text-[#8fa1bb]">Authorized By</span>
                <span className="font-semibold text-[#e5edf8]">{closeAuthorizedBy}</span>
              </div>
              <div className="mt-1.5 flex justify-between gap-4">
                <span className="text-[#8fa1bb]">Reason</span>
                <span className="text-right font-mono-num text-[#e5edf8]">{closeReason}</span>
              </div>
            </div>
            <label className="block space-y-1.5 text-xs">
              <span className="text-[#fecaca]">
                Type <strong className="font-mono-num">CLOSE ALL</strong> to execute:
              </span>
              <Input
                value={closeConfirmText}
                onChange={(e) => setCloseConfirmText(e.target.value)}
                placeholder="CLOSE ALL"
                className="border-[#ef4444]/40 font-mono-num uppercase"
              />
            </label>
          </DialogBody>
          <DialogFooter>
            <Button variant="ghost" onClick={() => setCloseDialogOpen(false)}>
              Cancel
            </Button>
            <Button
              variant="danger"
              className="border-[#ef4444] bg-[#ef4444] font-semibold text-[#0b111c] hover:bg-[#dc2626]"
              disabled={!closeConfirmed || closeAllMutation.isPending}
              onClick={() =>
                closeAllMutation.mutate({
                  reason: `[Authorized by: ${closeAuthorizedBy.trim()}] ${closeReason.trim()}`,
                })
              }
            >
              {closeAllMutation.isPending
                ? "Closing NEXUS Positions..."
                : "Execute Emergency Close"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Reset / Resume Confirmation Dialog */}
      <Dialog open={resetDialogOpen} onOpenChange={setResetDialogOpen}>
        <DialogContent onClose={() => setResetDialogOpen(false)} className="max-w-md">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <RotateCcw className="h-4 w-4 text-[#14b8a6]" aria-hidden="true" />
              Reset / Resume Emergency State
            </DialogTitle>
            <DialogDescription>
              Calls <code className="font-mono-num">POST /api/v1/emergency/reset</code> to clear entry pause, service stop, and AEGIS kill switch.
            </DialogDescription>
          </DialogHeader>
          <DialogBody className="space-y-3">
            <Alert variant="info">
              Clearing emergency flags does <strong>not</strong> automatically restart the bot loop. Click <strong>Start Bot</strong> explicitly when ready.
            </Alert>
            <label className="block space-y-1 text-xs">
              <span className="text-[#8fa1bb]">Recovery Verification Reason</span>
              <Input
                value={resetReason}
                onChange={(e) => setResetReason(e.target.value)}
                placeholder="operator_verified_recovery"
              />
            </label>
          </DialogBody>
          <DialogFooter>
            <Button variant="ghost" onClick={() => setResetDialogOpen(false)}>
              Cancel
            </Button>
            <Button
              disabled={resetMutation.isPending}
              onClick={() =>
                resetMutation.mutate(
                  resetReason.trim() || "operator_verified_recovery"
                )
              }
            >
              {resetMutation.isPending ? "Resetting..." : "Reset Emergency Flags"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

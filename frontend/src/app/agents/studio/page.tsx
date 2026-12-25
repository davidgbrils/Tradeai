"use client";

import * as React from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Bot,
  CheckCircle2,
  FlaskConical,
  Lock,
  RefreshCw,
  Save,
  Search,
  ShieldCheck,
} from "lucide-react";
import { api, apiRequest, ApiError } from "@/lib/api";
import type { AgentDefinition, Division } from "@/lib/types";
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
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";

const CRITICAL_SAFETY_AGENTS = new Set([
  "M00_ATLAS",
  "C01_AEGIS",
  "D01_STRIKE",
  "D02_RADAR",
  "E04_ARGUS",
]);

interface AgentConfigResponse {
  agent_id: string;
  version: number;
  enabled: boolean;
  llm_role: string | null;
  model_id: string | null;
  temperature: number;
  max_tokens: number;
  timeout_seconds: number;
  system_prompt: string;
  parameters: Record<string, unknown>;
  reason: string;
  created_at: string | null;
}

interface CharacterConfigResponse {
  agent_id: string;
  display_name: string;
  codename: string;
  division: string;
  sprite_key: string;
  skin_tone: string;
  outfit_color: string;
  hair_color: string;
  accent_color: string;
  idle_animation: string;
  scale: number;
  home_room_id: string;
  home_seat_x: number;
  home_seat_y: number;
  facing: string;
  metadata: Record<string, unknown>;
}

interface StudioFormState {
  display_name: string;
  role: string;
  avatar_key: string;
  outfit_color: string;
  hair_color: string;
  accent_color: string;
  desk_id: string;
  home_room_id: string;
  llm_role: string;
  model_id: string;
  system_prompt: string;
  schedule: string;
  timeout_seconds: string;
  max_retries: string;
  temperature: string;
  max_tokens: string;
  enabled: boolean;
  reason: string;
}

const DIVISIONS: Array<"ALL" | Division> = [
  "ALL",
  "COMMAND",
  "MARKET_INTELLIGENCE",
  "STRATEGY_QUANT",
  "RISK_MANAGEMENT",
  "EXECUTION_MONITORING",
  "EVALUATION_QA",
];

const LLM_ROLES = ["", "orchestrator", "reasoning", "fast", "sentiment", "evaluation"];

const ROOM_OPTIONS = [
  "command_room",
  "market_intel_room",
  "strategy_quant_room",
  "risk_room",
  "execution_room",
  "eval_qa_room",
];

function isCriticalAgent(agent: AgentDefinition): boolean {
  return (
    CRITICAL_SAFETY_AGENTS.has(agent.agent_id) ||
    agent.is_critical ||
    !agent.can_be_disabled
  );
}

function extractError(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.status === 401 || err.status === 403) {
      return `${err.message} (Check Bearer Token in Settings or critical agent protection.)`;
    }
    return err.message;
  }
  return err instanceof Error ? err.message : "Operation failed";
}

function getParamString(params: Record<string, unknown>, key: string, fallback: string): string {
  const val = params[key];
  return typeof val === "string" ? val : fallback;
}

function getParamNumber(params: Record<string, unknown>, key: string, fallback: number): number {
  const val = params[key];
  return typeof val === "number" && Number.isFinite(val) ? val : fallback;
}

export default function AgentStudioPage() {
  const queryClient = useQueryClient();
  const [search, setSearch] = React.useState("");
  const [divisionFilter, setDivisionFilter] = React.useState<"ALL" | Division>("ALL");
  const [selectedId, setSelectedId] = React.useState<string>("M00_ATLAS");
  const [form, setForm] = React.useState<StudioFormState | null>(null);
  const [saveNotice, setSaveNotice] = React.useState<string | null>(null);
  const [saveWarning, setSaveWarning] = React.useState<string | null>(null);
  const [testResult, setTestResult] = React.useState<Record<string, unknown> | null>(null);

  const agentsQuery = useQuery({
    queryKey: ["agents", "list"],
    queryFn: () => api.agents.list(),
  });

  const charactersQuery = useQuery({
    queryKey: ["office", "characters"],
    queryFn: () => apiRequest<CharacterConfigResponse[]>("/office/characters"),
  });

  const llmModelsQuery = useQuery({
    queryKey: ["llm", "models"],
    queryFn: () => api.llm.models(),
  });

  const configQuery = useQuery({
    queryKey: ["agents", "config", selectedId],
    queryFn: () =>
      apiRequest<AgentConfigResponse>(
        `/agents/${encodeURIComponent(selectedId)}/config`
      ),
    enabled: Boolean(selectedId),
  });

  const agents = React.useMemo(() => {
    const list = agentsQuery.data ?? [];
    return [...list].sort((a, b) => {
      if (a.agent_id === "M00_ATLAS") return -1;
      if (b.agent_id === "M00_ATLAS") return 1;
      return a.agent_id.localeCompare(b.agent_id);
    });
  }, [agentsQuery.data]);

  const filteredAgents = React.useMemo(() => {
    const q = search.trim().toLowerCase();
    return agents.filter((agent) => {
      if (divisionFilter !== "ALL" && agent.division !== divisionFilter) {
        return false;
      }
      if (!q) return true;
      return (
        agent.agent_id.toLowerCase().includes(q) ||
        agent.display_name.toLowerCase().includes(q) ||
        agent.role.toLowerCase().includes(q) ||
        agent.codename.toLowerCase().includes(q)
      );
    });
  }, [agents, divisionFilter, search]);

  const selectedAgent = React.useMemo(
    () => agents.find((a) => a.agent_id === selectedId) ?? null,
    [agents, selectedId]
  );

  const selectedCharacter = React.useMemo(
    () => (charactersQuery.data ?? []).find((c) => c.agent_id === selectedId) ?? null,
    [charactersQuery.data, selectedId]
  );

  const availableModelIds = React.useMemo(() => {
    const rows = llmModelsQuery.data ?? [];
    return rows
      .map((row) => (typeof row.model_id === "string" ? row.model_id : ""))
      .filter(Boolean);
  }, [llmModelsQuery.data]);

  React.useEffect(() => {
    if (!selectedAgent) return;
    const cfg = configQuery.data;
    const params = cfg?.parameters ?? {};
    const lockedOn = isCriticalAgent(selectedAgent);
    setForm({
      display_name: getParamString(
        params,
        "display_name",
        selectedCharacter?.display_name ?? selectedAgent.display_name
      ),
      role: getParamString(params, "role", selectedAgent.role),
      avatar_key: getParamString(
        params,
        "avatar_key",
        selectedCharacter?.sprite_key ?? selectedAgent.avatar_key ?? ""
      ),
      outfit_color: getParamString(
        params,
        "outfit_color",
        selectedCharacter?.outfit_color ?? "#1e293b"
      ),
      hair_color: getParamString(
        params,
        "hair_color",
        selectedCharacter?.hair_color ?? "#334155"
      ),
      accent_color: getParamString(
        params,
        "accent_color",
        selectedCharacter?.accent_color ?? "#14b8a6"
      ),
      desk_id: getParamString(
        params,
        "desk_id",
        selectedAgent.seat_id ??
          (typeof selectedCharacter?.metadata?.desk_id === "string"
            ? selectedCharacter.metadata.desk_id
            : "")
      ),
      home_room_id:
        selectedCharacter?.home_room_id ?? selectedAgent.room_id ?? "command_room",
      llm_role: cfg?.llm_role ?? selectedAgent.llm_role ?? "",
      model_id: cfg?.model_id ?? selectedAgent.model_id ?? "",
      system_prompt: cfg?.system_prompt ?? "",
      schedule: getParamString(params, "schedule", "event_driven"),
      timeout_seconds: String(cfg?.timeout_seconds ?? 60),
      max_retries: String(getParamNumber(params, "max_retries", 2)),
      temperature: String(cfg?.temperature ?? 0.1),
      max_tokens: String(cfg?.max_tokens ?? 1024),
      enabled: lockedOn ? true : (cfg?.enabled ?? selectedAgent.enabled),
      reason: "studio_update",
    });
    setTestResult(null);
    setSaveNotice(null);
    setSaveWarning(null);
  }, [selectedAgent, selectedCharacter, configQuery.data]);

  const saveMutation = useMutation({
    mutationFn: async () => {
      if (!selectedAgent || !form) throw new Error("No agent selected");
      const lockedOn = isCriticalAgent(selectedAgent);
      const timeoutVal = Number(form.timeout_seconds);
      const tempVal = Number(form.temperature);
      const tokensVal = Number(form.max_tokens);
      const retriesVal = Number(form.max_retries);

      const safeTimeout =
        Number.isFinite(timeoutVal) && timeoutVal > 0 && timeoutVal <= 300
          ? timeoutVal
          : 60;
      const safeTemp =
        Number.isFinite(tempVal) && tempVal >= 0 && tempVal <= 2 ? tempVal : 0.1;
      const safeTokens =
        Number.isFinite(tokensVal) && tokensVal >= 1 && tokensVal <= 32768
          ? Math.round(tokensVal)
          : 1024;
      const safeRetries =
        Number.isFinite(retriesVal) && retriesVal >= 0 && retriesVal <= 10
          ? Math.round(retriesVal)
          : 2;

      const updatedAgent = await apiRequest<AgentDefinition>(
        `/agents/${encodeURIComponent(selectedAgent.agent_id)}/config`,
        {
          method: "PUT",
          body: {
            enabled: lockedOn ? true : form.enabled,
            llm_role: form.llm_role || null,
            model_id: form.model_id.trim() || null,
            temperature: safeTemp,
            max_tokens: safeTokens,
            timeout_seconds: safeTimeout,
            system_prompt: form.system_prompt,
            parameters: {
              ...(configQuery.data?.parameters ?? {}),
              display_name: form.display_name.trim(),
              role: form.role.trim(),
              avatar_key: form.avatar_key.trim(),
              outfit_color: form.outfit_color,
              hair_color: form.hair_color,
              accent_color: form.accent_color,
              desk_id: form.desk_id.trim(),
              home_room_id: form.home_room_id,
              schedule: form.schedule.trim(),
              max_retries: safeRetries,
            },
            reason: form.reason.trim() || "studio_update",
          },
        }
      );

      let characterWarn: string | null = null;
      if (selectedCharacter) {
        try {
          await apiRequest<CharacterConfigResponse>(
            `/office/characters/${encodeURIComponent(selectedAgent.agent_id)}`,
            {
              method: "PUT",
              body: {
                display_name: form.display_name.trim() || selectedCharacter.display_name,
                sprite_key: form.avatar_key.trim() || selectedCharacter.sprite_key,
                outfit_color: form.outfit_color,
                hair_color: form.hair_color,
                accent_color: form.accent_color,
                home_room_id: form.home_room_id,
                metadata: {
                  ...(selectedCharacter.metadata ?? {}),
                  desk_id: form.desk_id.trim(),
                },
              },
            }
          );
        } catch (charErr) {
          characterWarn = `Agent config saved, but office character sync returned: ${extractError(charErr)}`;
        }
      }

      return { updatedAgent, characterWarn };
    },
    onSuccess: ({ characterWarn }) => {
      setSaveNotice(`Saved versioned configuration for ${selectedId}.`);
      setSaveWarning(characterWarn);
      void queryClient.invalidateQueries({ queryKey: ["agents"] });
      void queryClient.invalidateQueries({ queryKey: ["office", "characters"] });
    },
  });

  const toggleMutation = useMutation({
    mutationFn: async (params: { agentId: string; enabled: boolean }) => {
      return apiRequest<AgentDefinition>(
        `/agents/${encodeURIComponent(params.agentId)}/toggle`,
        {
          method: "POST",
          body: { enabled: params.enabled, reason: "studio_toggle" },
        }
      );
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["agents"] });
    },
  });

  const testMutation = useMutation({
    mutationFn: async (agentId: string) => {
      return apiRequest<Record<string, unknown>>(
        `/agents/${encodeURIComponent(agentId)}/test`,
        { method: "POST" }
      );
    },
    onSuccess: (data) => {
      setTestResult(data);
    },
  });

  const selectedIsCritical = selectedAgent ? isCriticalAgent(selectedAgent) : false;

  return (
    <div className="mx-auto flex max-w-[1600px] flex-col gap-5 p-4 lg:p-6">
      {/* Header */}
      <div className="flex flex-col gap-3 border-b border-[#25334a] pb-4 lg:flex-row lg:items-center lg:justify-between">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <Bot className="h-5 w-5 text-[#14b8a6]" />
            <h1 className="text-xl font-semibold tracking-tight text-[#e5edf8]">
              Agent Studio
            </h1>
            <Badge variant="teal" className="font-mono-num">
              {agents.length} Agents
            </Badge>
            <Badge variant="amber">
              <ShieldCheck className="h-3 w-3" />
              5 Critical Safety Locks
            </Badge>
          </div>
          <p className="text-xs text-[#8fa1bb]">
            Customize name, role, avatar, clothing, desk, model override, prompt, schedule, timeout, and retries across M00 ATLAS and all 30 specialist agents.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Link href="/office">
            <Button variant="outline" size="sm">
              Virtual Office
            </Button>
          </Link>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => {
              void agentsQuery.refetch();
              void charactersQuery.refetch();
            }}
            disabled={agentsQuery.isFetching}
          >
            <RefreshCw
              className={cn("h-3.5 w-3.5", agentsQuery.isFetching && "animate-spin")}
            />
            Refresh
          </Button>
        </div>
      </div>

      {agentsQuery.isError && (
        <Alert variant="danger" title="Failed to load agent roster">
          {extractError(agentsQuery.error)}
        </Alert>
      )}

      <div className="grid grid-cols-1 gap-5 xl:grid-cols-12">
        {/* Roster List */}
        <Card className="flex max-h-[760px] flex-col xl:col-span-4">
          <CardHeader className="space-y-2.5">
            <CardTitle>Permanent Agent Roster (31)</CardTitle>
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-[#8fa1bb]" />
              <Input
                placeholder="Search ID, name, or role..."
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                className="pl-8 text-xs"
              />
            </div>
            <Select
              aria-label="Filter by division"
              value={divisionFilter}
              onChange={(e) =>
                setDivisionFilter(e.target.value as "ALL" | Division)
              }
            >
              {DIVISIONS.map((div) => (
                <option key={div} value={div}>
                  {div === "ALL" ? "All Divisions" : div.replaceAll("_", " ")}
                </option>
              ))}
            </Select>
          </CardHeader>

          <CardContent className="flex-1 space-y-1.5 overflow-y-auto p-3">
            {agentsQuery.isLoading ? (
              <div className="space-y-2 p-2">
                {Array.from({ length: 8 }).map((_, idx) => (
                  <Skeleton key={idx} className="h-14 w-full" />
                ))}
              </div>
            ) : filteredAgents.length === 0 ? (
              <EmptyState
                title="No matching agents"
                description="Adjust your division filter or search query."
                className="py-8"
              />
            ) : (
              filteredAgents.map((agent) => {
                const critical = isCriticalAgent(agent);
                const selected = agent.agent_id === selectedId;
                return (
                  <div
                    key={agent.agent_id}
                    onClick={() => setSelectedId(agent.agent_id)}
                    role="button"
                    tabIndex={0}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        setSelectedId(agent.agent_id);
                      }
                    }}
                    className={cn(
                      "flex cursor-pointer items-center justify-between gap-2 rounded-md border px-3 py-2.5 transition-colors",
                      selected
                        ? "border-[#14b8a6]/60 bg-[#172133]"
                        : "border-[#25334a]/70 bg-[#0b111c] hover:border-[#334663] hover:bg-[#172133]/60"
                    )}
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-1.5">
                        <span className="font-mono-num text-xs font-semibold text-[#e5edf8]">
                          {agent.agent_id}
                        </span>
                        {critical && (
                          <Badge variant="amber" className="px-1.5 py-0 text-[10px]">
                            <ShieldCheck className="h-2.5 w-2.5" />
                            LOCKED
                          </Badge>
                        )}
                      </div>
                      <p className="truncate text-[11px] text-[#8fa1bb]">
                        {agent.display_name} · {agent.role}
                      </p>
                      <div className="mt-1 flex items-center gap-1.5">
                        <Badge
                          variant={
                            agent.state === "ERROR"
                              ? "crimson"
                              : agent.state === "DEGRADED"
                                ? "amber"
                                : "outline"
                          }
                          className="px-1.5 py-0 text-[9px]"
                        >
                          {agent.state}
                        </Badge>
                        <span className="text-[10px] text-[#8fa1bb]">
                          {agent.runtime_kind}
                        </span>
                      </div>
                    </div>
                    <div
                      onClick={(e) => e.stopPropagation()}
                      className="flex flex-col items-end gap-1"
                    >
                      <Switch
                        aria-label={`Toggle ${agent.agent_id}`}
                        checked={critical ? true : agent.enabled}
                        disabled={critical || toggleMutation.isPending}
                        onCheckedChange={(checked) => {
                          if (critical) return;
                          toggleMutation.mutate({
                            agentId: agent.agent_id,
                            enabled: checked,
                          });
                        }}
                      />
                      {critical && (
                        <span className="flex items-center gap-0.5 text-[9px] text-[#fcd34d]">
                          <Lock className="h-2.5 w-2.5" />
                          ON
                        </span>
                      )}
                    </div>
                  </div>
                );
              })
            )}
          </CardContent>
        </Card>

        {/* Configuration Editor */}
        <Card className="xl:col-span-8">
          <CardHeader className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <CardTitle className="flex flex-wrap items-center gap-2">
                <span>
                  {selectedAgent
                    ? `${selectedAgent.agent_id} — ${selectedAgent.display_name}`
                    : "Select an agent"}
                </span>
                {selectedIsCritical && (
                  <Badge variant="amber">
                    <ShieldCheck className="h-3 w-3" />
                    Critical Safety Agent — Locked ON
                  </Badge>
                )}
                {configQuery.data && (
                  <Badge variant="outline" className="font-mono-num">
                    v{configQuery.data.version}
                  </Badge>
                )}
              </CardTitle>
              <CardDescription>
                {selectedAgent
                  ? `${selectedAgent.division} · ${selectedAgent.description}`
                  : "Pick any agent from the roster to edit configuration."}
              </CardDescription>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Button
                variant="secondary"
                size="sm"
                disabled={!selectedAgent || testMutation.isPending}
                onClick={() => {
                  if (selectedAgent) testMutation.mutate(selectedAgent.agent_id);
                }}
              >
                <FlaskConical className="h-3.5 w-3.5" />
                {testMutation.isPending ? "Testing..." : "Test Agent"}
              </Button>
              <Button
                size="sm"
                disabled={!selectedAgent || !form || saveMutation.isPending}
                onClick={() => saveMutation.mutate()}
              >
                <Save className="h-3.5 w-3.5" />
                {saveMutation.isPending ? "Saving..." : "Save Config"}
              </Button>
            </div>
          </CardHeader>

          <CardContent className="space-y-5">
            {toggleMutation.isError && (
              <Alert variant="danger" title="Toggle rejected">
                {extractError(toggleMutation.error)}
              </Alert>
            )}
            {saveMutation.isError && (
              <Alert variant="danger" title="Failed to save agent configuration">
                {extractError(saveMutation.error)}
              </Alert>
            )}
            {saveNotice && (
              <Alert variant="success" title="Configuration persisted">
                {saveNotice}
              </Alert>
            )}
            {saveWarning && (
              <Alert variant="warning" title="Partial sync warning">
                {saveWarning}
              </Alert>
            )}
            {testMutation.isError && (
              <Alert variant="danger" title="Agent test failed">
                {extractError(testMutation.error)}
              </Alert>
            )}
            {testResult && (
              <div className="rounded-md border border-[#10b981]/35 bg-[#10b981]/10 p-3 text-xs">
                <div className="mb-1.5 flex items-center justify-between">
                  <span className="flex items-center gap-1.5 font-semibold text-[#6ee7b7]">
                    <CheckCircle2 className="h-3.5 w-3.5" />
                    Agent Self-Test Result ({selectedId})
                  </span>
                  {typeof testResult.checked_at === "string" && (
                    <span className="font-mono-num text-[10px] text-[#8fa1bb]">
                      {formatUTC(testResult.checked_at)}
                    </span>
                  )}
                </div>
                <pre className="font-mono-num max-h-40 overflow-auto rounded border border-[#25334a] bg-[#0b111c] p-2 text-[10px] text-[#e5edf8]">
                  {JSON.stringify(testResult, null, 2)}
                </pre>
              </div>
            )}

            {configQuery.isLoading || !form || !selectedAgent ? (
              <div className="space-y-3">
                <Skeleton className="h-10 w-full" />
                <Skeleton className="h-24 w-full" />
                <Skeleton className="h-32 w-full" />
              </div>
            ) : (
              <div className="space-y-5">
                {/* Identity & Enable Switch */}
                <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
                  <div className="space-y-1">
                    <label className="text-[11px] font-medium text-[#8fa1bb]">
                      Display Name
                    </label>
                    <Input
                      value={form.display_name}
                      onChange={(e) =>
                        setForm({ ...form, display_name: e.target.value })
                      }
                    />
                  </div>
                  <div className="space-y-1">
                    <label className="text-[11px] font-medium text-[#8fa1bb]">
                      Role Title
                    </label>
                    <Input
                      value={form.role}
                      onChange={(e) => setForm({ ...form, role: e.target.value })}
                    />
                  </div>
                  <div className="flex flex-col justify-between rounded-md border border-[#25334a] bg-[#0b111c] px-3 py-2">
                    <span className="text-[11px] font-medium text-[#8fa1bb]">
                      Runtime Activation
                    </span>
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-medium text-[#e5edf8]">
                        {selectedIsCritical
                          ? "Locked ON (Safety Core)"
                          : form.enabled
                            ? "Enabled"
                            : "Disabled"}
                      </span>
                      <Switch
                        checked={selectedIsCritical ? true : form.enabled}
                        disabled={selectedIsCritical}
                        onCheckedChange={(checked) => {
                          if (!selectedIsCritical) {
                            setForm({ ...form, enabled: checked });
                          }
                        }}
                      />
                    </div>
                  </div>
                </div>

                {/* Avatar, Clothing & Desk */}
                <div className="rounded-md border border-[#25334a] bg-[#0e1522] p-4">
                  <h3 className="mb-3 text-xs font-semibold uppercase tracking-wider text-[#8fa1bb]">
                    Virtual Office Appearance & Desk Assignment
                  </h3>
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
                    <div className="space-y-1">
                      <label className="text-[11px] text-[#8fa1bb]">
                        Avatar / Sprite Key
                      </label>
                      <Input
                        value={form.avatar_key}
                        onChange={(e) =>
                          setForm({ ...form, avatar_key: e.target.value })
                        }
                        placeholder="avatar_atlas"
                      />
                    </div>
                    <div className="space-y-1">
                      <label className="text-[11px] text-[#8fa1bb]">Desk ID</label>
                      <Input
                        value={form.desk_id}
                        onChange={(e) =>
                          setForm({ ...form, desk_id: e.target.value })
                        }
                        placeholder="desk_m00"
                      />
                    </div>
                    <div className="space-y-1">
                      <label className="text-[11px] text-[#8fa1bb]">
                        Home Room
                      </label>
                      <Select
                        value={form.home_room_id}
                        onChange={(e) =>
                          setForm({ ...form, home_room_id: e.target.value })
                        }
                      >
                        {ROOM_OPTIONS.map((room) => (
                          <option key={room} value={room}>
                            {room}
                          </option>
                        ))}
                      </Select>
                    </div>
                    <div className="space-y-1">
                      <label className="text-[11px] text-[#8fa1bb]">
                        Clothing / Outfit Color
                      </label>
                      <div className="flex items-center gap-2">
                        <input
                          type="color"
                          value={form.outfit_color}
                          onChange={(e) =>
                            setForm({ ...form, outfit_color: e.target.value })
                          }
                          className="h-9 w-11 cursor-pointer rounded border border-[#25334a] bg-[#0b111c] p-0.5"
                        />
                        <Input
                          className="font-mono-num"
                          value={form.outfit_color}
                          onChange={(e) =>
                            setForm({ ...form, outfit_color: e.target.value })
                          }
                        />
                      </div>
                    </div>
                    <div className="space-y-1">
                      <label className="text-[11px] text-[#8fa1bb]">
                        Hair Color
                      </label>
                      <div className="flex items-center gap-2">
                        <input
                          type="color"
                          value={form.hair_color}
                          onChange={(e) =>
                            setForm({ ...form, hair_color: e.target.value })
                          }
                          className="h-9 w-11 cursor-pointer rounded border border-[#25334a] bg-[#0b111c] p-0.5"
                        />
                        <Input
                          className="font-mono-num"
                          value={form.hair_color}
                          onChange={(e) =>
                            setForm({ ...form, hair_color: e.target.value })
                          }
                        />
                      </div>
                    </div>
                    <div className="space-y-1">
                      <label className="text-[11px] text-[#8fa1bb]">
                        Accent Color
                      </label>
                      <div className="flex items-center gap-2">
                        <input
                          type="color"
                          value={form.accent_color}
                          onChange={(e) =>
                            setForm({ ...form, accent_color: e.target.value })
                          }
                          className="h-9 w-11 cursor-pointer rounded border border-[#25334a] bg-[#0b111c] p-0.5"
                        />
                        <Input
                          className="font-mono-num"
                          value={form.accent_color}
                          onChange={(e) =>
                            setForm({ ...form, accent_color: e.target.value })
                          }
                        />
                      </div>
                    </div>
                  </div>
                </div>

                {/* Model Override & Runtime Limits */}
                <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3">
                  <div className="space-y-1">
                    <label className="text-[11px] font-medium text-[#8fa1bb]">
                      LLM Role Slot
                    </label>
                    <Select
                      value={form.llm_role}
                      onChange={(e) =>
                        setForm({ ...form, llm_role: e.target.value })
                      }
                    >
                      {LLM_ROLES.map((r) => (
                        <option key={r || "none"} value={r}>
                          {r ? r : "None / Deterministic"}
                        </option>
                      ))}
                    </Select>
                  </div>
                  <div className="space-y-1 lg:col-span-2">
                    <label className="text-[11px] font-medium text-[#8fa1bb]">
                      Model Override (leave blank to use role slot default)
                    </label>
                    <Input
                      list="nexus-studio-models"
                      value={form.model_id}
                      onChange={(e) =>
                        setForm({ ...form, model_id: e.target.value })
                      }
                      placeholder="e.g. gpt-4o-mini or claude-3-5-sonnet"
                      className="font-mono-num"
                    />
                    <datalist id="nexus-studio-models">
                      {availableModelIds.map((m) => (
                        <option key={m} value={m} />
                      ))}
                    </datalist>
                  </div>
                  <div className="space-y-1">
                    <label className="text-[11px] font-medium text-[#8fa1bb]">
                      Schedule / Cadence
                    </label>
                    <Input
                      value={form.schedule}
                      onChange={(e) =>
                        setForm({ ...form, schedule: e.target.value })
                      }
                      placeholder="event_driven | */15 * * * *"
                    />
                  </div>
                  <div className="space-y-1">
                    <label className="text-[11px] font-medium text-[#8fa1bb]">
                      Timeout (seconds, max 300)
                    </label>
                    <Input
                      type="number"
                      min={1}
                      max={300}
                      step="1"
                      className="font-mono-num"
                      value={form.timeout_seconds}
                      onChange={(e) =>
                        setForm({ ...form, timeout_seconds: e.target.value })
                      }
                    />
                  </div>
                  <div className="space-y-1">
                    <label className="text-[11px] font-medium text-[#8fa1bb]">
                      Max Retries (0–10)
                    </label>
                    <Input
                      type="number"
                      min={0}
                      max={10}
                      step="1"
                      className="font-mono-num"
                      value={form.max_retries}
                      onChange={(e) =>
                        setForm({ ...form, max_retries: e.target.value })
                      }
                    />
                  </div>
                  <div className="space-y-1">
                    <label className="text-[11px] font-medium text-[#8fa1bb]">
                      Temperature (0–2)
                    </label>
                    <Input
                      type="number"
                      min={0}
                      max={2}
                      step="0.05"
                      className="font-mono-num"
                      value={form.temperature}
                      onChange={(e) =>
                        setForm({ ...form, temperature: e.target.value })
                      }
                    />
                  </div>
                  <div className="space-y-1">
                    <label className="text-[11px] font-medium text-[#8fa1bb]">
                      Max Tokens
                    </label>
                    <Input
                      type="number"
                      min={1}
                      max={32768}
                      step="64"
                      className="font-mono-num"
                      value={form.max_tokens}
                      onChange={(e) =>
                        setForm({ ...form, max_tokens: e.target.value })
                      }
                    />
                  </div>
                  <div className="space-y-1">
                    <label className="text-[11px] font-medium text-[#8fa1bb]">
                      Change Reason (Audit)
                    </label>
                    <Input
                      value={form.reason}
                      onChange={(e) =>
                        setForm({ ...form, reason: e.target.value })
                      }
                      placeholder="studio_update"
                    />
                  </div>
                </div>

                {/* System Prompt */}
                <div className="space-y-1.5">
                  <label className="text-[11px] font-medium text-[#8fa1bb]">
                    System Prompt Override (versioned — never stores private chain-of-thought)
                  </label>
                  <textarea
                    rows={5}
                    value={form.system_prompt}
                    onChange={(e) =>
                      setForm({ ...form, system_prompt: e.target.value })
                    }
                    placeholder="Optional instruction override applied when this agent invokes an LLM slot..."
                    className="w-full rounded-md border border-[#25334a] bg-[#0b111c] px-3 py-2 font-mono text-xs text-[#e5edf8] placeholder:text-[#8fa1bb]/60 focus-visible:border-[#14b8a6] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[#14b8a6]"
                  />
                </div>
              </div>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

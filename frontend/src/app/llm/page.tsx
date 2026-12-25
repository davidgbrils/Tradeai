"use client";

import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  CheckCircle2,
  Cpu,
  KeyRound,
  Play,
  RefreshCw,
  Save,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import { api, apiRequest, ApiError } from "@/lib/api";
import type { LLMProviderConfig } from "@/lib/types";
import { cn, formatDuration, formatUSD, formatUTC } from "@/lib/utils";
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
import { Progress } from "@/components/ui/progress";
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
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

interface LLMModelRow {
  model_id: string;
  display_name?: string | null;
  provider?: string | null;
  context_window?: number | null;
  supports_json?: boolean;
  supports_tools?: boolean;
  recommended_roles?: string[];
  available?: boolean;
}

interface ModelCapabilities {
  model_id: string;
  supports_json_mode: boolean;
  supports_json_schema: boolean;
  supports_tools: boolean;
  supports_streaming: boolean;
  probe_status: string;
  error_message: string | null;
  checked_at: string;
}

interface LLMUsageSummary {
  period_label: string;
  total_requests: number;
  successful_requests: number;
  failed_requests: number;
  total_prompt_tokens: number;
  total_completion_tokens: number;
  total_tokens: number;
  estimated_cost_usd: number | null;
  avg_latency_ms: number;
  by_model: Record<string, { requests?: number; errors?: number; tokens?: number; cost_usd?: number }>;
  by_agent: Record<string, { requests?: number; errors?: number; tokens?: number; cost_usd?: number }>;
}

interface LLMRequestLogRow {
  request_id: string;
  agent_id: string | null;
  llm_role: string;
  model_id: string;
  status: string;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  estimated_cost_usd: number | null;
  latency_ms: number;
  error_code: string | null;
  error_message: string | null;
  retry_count: number;
  created_at: string;
}

interface AgentRoutingResponse {
  role_slots: Record<string, string>;
  agent_routing: Record<string, { override: string | null; resolved_model: string }>;
  overrides: Record<string, string>;
}

interface PromptTestResult {
  ok: boolean;
  model_id: string;
  output_text: string;
  latency_ms: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  error_message: string | null;
  used_fallback: boolean;
}

function statusBadgeVariant(
  status: string
): "emerald" | "amber" | "crimson" | "outline" | "blue" {
  const s = status.toUpperCase();
  if (s === "ONLINE" || s === "OK" || s === "VERIFIED") return "emerald";
  if (s === "DEGRADED" || s === "PARTIAL" || s === "FALLBACK_USED" || s === "RATE_LIMITED") {
    return "amber";
  }
  if (s === "OFFLINE" || s === "ERROR" || s === "TIMEOUT" || s === "BUDGET_BLOCKED") {
    return "crimson";
  }
  if (s === "DISABLED") return "outline";
  return "blue";
}

function errText(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.status === 401 || err.status === 403) {
      return `${err.message} (Configure your Bearer Token in Settings.)`;
    }
    return err.message;
  }
  return err instanceof Error ? err.message : "Request failed";
}

function capCell(supported: boolean | undefined): React.ReactNode {
  if (supported === undefined) {
    return <span className="text-[11px] text-[#8fa1bb]">Unprobed</span>;
  }
  return supported ? (
    <span className="inline-flex items-center gap-1 text-[#6ee7b7]">
      <CheckCircle2 className="h-3.5 w-3.5" /> Yes
    </span>
  ) : (
    <span className="inline-flex items-center gap-1 text-[#fca5a5]">
      <XCircle className="h-3.5 w-3.5" /> No
    </span>
  );
}

export default function LLMProviderCenterPage() {
  const queryClient = useQueryClient();

  const [baseUrl, setBaseUrl] = React.useState("http://127.0.0.1:20128/v1");
  const [apiKeyDraft, setApiKeyDraft] = React.useState("");
  const [enabled, setEnabled] = React.useState(true);
  const [defaultModel, setDefaultModel] = React.useState("");
  const [orchestratorModel, setOrchestratorModel] = React.useState("");
  const [reasoningModel, setReasoningModel] = React.useState("");
  const [fastModel, setFastModel] = React.useState("");
  const [sentimentModel, setSentimentModel] = React.useState("");
  const [evaluationModel, setEvaluationModel] = React.useState("");
  const [fallbackModel, setFallbackModel] = React.useState("");
  const [dailyBudget, setDailyBudget] = React.useState("");
  const [timeoutSec, setTimeoutSec] = React.useState("60");
  const [maxRetries, setMaxRetries] = React.useState("2");
  const [maxConcurrency, setMaxConcurrency] = React.useState("3");

  const [routingDraft, setRoutingDraft] = React.useState<Record<string, string>>({});
  const [probeCache, setProbeCache] = React.useState<Record<string, ModelCapabilities>>({});
  const [connectionResult, setConnectionResult] = React.useState<Record<string, unknown> | null>(null);
  const [configNotice, setConfigNotice] = React.useState<string | null>(null);
  const [routingNotice, setRoutingNotice] = React.useState<string | null>(null);

  // Prompt Playground
  const [playModel, setPlayModel] = React.useState("");
  const [playRole, setPlayRole] = React.useState("fast");
  const [playSystem, setPlaySystem] = React.useState(
    "You are a concise quantitative trading assistant. Respond clearly."
  );
  const [playPrompt, setPlayPrompt] = React.useState(
    'Summarize EURUSD M15 risk checklist in 3 concise bullet points.'
  );
  const [structuredMode, setStructuredMode] = React.useState(false);
  const [playResult, setPlayResult] = React.useState<PromptTestResult | null>(null);
  const [jsonValidation, setJsonValidation] = React.useState<{
    valid: boolean;
    message: string;
  } | null>(null);

  const configQuery = useQuery({
    queryKey: ["llm", "config"],
    queryFn: () => api.llm.config(),
  });

  const healthQuery = useQuery({
    queryKey: ["llm", "health"],
    queryFn: () => apiRequest<Record<string, unknown>>("/llm/health"),
    refetchInterval: 15_000,
  });

  const modelsQuery = useQuery({
    queryKey: ["llm", "models"],
    queryFn: () => apiRequest<LLMModelRow[]>("/llm/models"),
  });

  const usageQuery = useQuery({
    queryKey: ["llm", "usage"],
    queryFn: () => apiRequest<LLMUsageSummary>("/llm/usage"),
    refetchInterval: 20_000,
  });

  const requestsQuery = useQuery({
    queryKey: ["llm", "requests"],
    queryFn: () => apiRequest<LLMRequestLogRow[]>("/llm/requests", { query: { limit: 100 } }),
    refetchInterval: 20_000,
  });

  const routingQuery = useQuery({
    queryKey: ["llm", "agent-routing"],
    queryFn: () => apiRequest<AgentRoutingResponse>("/llm/agent-routing"),
  });

  React.useEffect(() => {
    const cfg: LLMProviderConfig | undefined = configQuery.data;
    if (!cfg) return;
    setBaseUrl(cfg.base_url || "http://127.0.0.1:20128/v1");
    setEnabled(cfg.enabled);
    setDefaultModel(cfg.default_model || "");
    setOrchestratorModel(cfg.orchestrator_model || "");
    setReasoningModel(cfg.reasoning_model || "");
    setFastModel(cfg.fast_model || "");
    setSentimentModel(cfg.sentiment_model || "");
    setEvaluationModel(cfg.evaluation_model || "");
    setFallbackModel(cfg.fallback_model || "");
    setDailyBudget(cfg.daily_budget_usd != null ? String(cfg.daily_budget_usd) : "");
    setTimeoutSec(String(cfg.timeout_seconds ?? 60));
    setMaxRetries(String(cfg.max_retries ?? 2));
    setMaxConcurrency(String(cfg.max_concurrency ?? 3));
  }, [configQuery.data]);

  React.useEffect(() => {
    const r = routingQuery.data;
    if (!r) return;
    const next: Record<string, string> = {};
    for (const [aid, info] of Object.entries(r.agent_routing ?? {})) {
      next[aid] = info.override ?? "";
    }
    setRoutingDraft(next);
  }, [routingQuery.data]);

  const saveConfigMutation = useMutation({
    mutationFn: async (clearKey?: boolean) => {
      const payload: Record<string, unknown> = {
        base_url: baseUrl.trim(),
        enabled,
        default_model: defaultModel.trim(),
        orchestrator_model: orchestratorModel.trim(),
        reasoning_model: reasoningModel.trim(),
        fast_model: fastModel.trim(),
        sentiment_model: sentimentModel.trim(),
        evaluation_model: evaluationModel.trim(),
        fallback_model: fallbackModel.trim(),
        timeout_seconds: Math.max(1, Number(timeoutSec) || 60),
        max_retries: Math.max(0, Math.min(10, Math.round(Number(maxRetries) || 0))),
        max_concurrency: Math.max(1, Math.min(32, Math.round(Number(maxConcurrency) || 3))),
      };
      if (dailyBudget.trim() !== "" && Number.isFinite(Number(dailyBudget))) {
        payload.daily_budget_usd = Math.max(0, Number(dailyBudget));
      }
      if (clearKey) {
        payload.api_key = "";
      } else if (apiKeyDraft.trim() !== "") {
        payload.api_key = apiKeyDraft.trim();
      }
      return apiRequest<LLMProviderConfig>("/llm/config", {
        method: "PUT",
        body: payload,
      });
    },
    onSuccess: (updated) => {
      // Never retain raw API key in client state after saving
      setApiKeyDraft("");
      setConfigNotice(
        updated.api_key_configured
          ? `Configuration saved. API key stored securely (${updated.api_key_masked || "masked"}).`
          : "Configuration saved. No API key currently stored."
      );
      void queryClient.invalidateQueries({ queryKey: ["llm"] });
    },
  });

  const testConnMutation = useMutation({
    mutationFn: () =>
      apiRequest<Record<string, unknown>>("/llm/test-connection", {
        method: "POST",
        timeoutMs: 30_000,
      }),
    onSuccess: (res) => {
      setConnectionResult(res);
      void queryClient.invalidateQueries({ queryKey: ["llm"] });
    },
  });

  const refreshModelsMutation = useMutation({
    mutationFn: () =>
      apiRequest<LLMModelRow[]>("/llm/models", { query: { refresh: true } }),
    onSuccess: (list) => {
      queryClient.setQueryData(["llm", "models"], list);
      void queryClient.invalidateQueries({ queryKey: ["llm", "health"] });
    },
  });

  const probeModelMutation = useMutation({
    mutationFn: (modelId: string) =>
      apiRequest<ModelCapabilities>(
        `/llm/models/${encodeURIComponent(modelId)}/probe`,
        { method: "POST", timeoutMs: 45_000 }
      ),
    onSuccess: (caps) => {
      setProbeCache((prev) => ({ ...prev, [caps.model_id]: caps }));
    },
  });

  const saveRoutingMutation = useMutation({
    mutationFn: () => {
      const overrides: Record<string, string | null> = {};
      for (const [aid, val] of Object.entries(routingDraft)) {
        overrides[aid] = val.trim() || null;
      }
      return apiRequest<AgentRoutingResponse>("/llm/agent-routing", {
        method: "PUT",
        body: { overrides },
      });
    },
    onSuccess: (data) => {
      queryClient.setQueryData(["llm", "agent-routing"], data);
      setRoutingNotice("Per-agent model routing overrides updated.");
    },
  });

  const promptMutation = useMutation({
    mutationFn: () => {
      const finalPrompt = structuredMode
        ? `${playPrompt.trim()}\n\nReturn strictly valid JSON with keys: {"symbol": string, "bias": "BULLISH"|"BEARISH"|"NEUTRAL", "checklist": string[]}. No markdown fences.`
        : playPrompt.trim();
      return apiRequest<PromptTestResult>("/llm/test-prompt", {
        method: "POST",
        timeoutMs: 60_000,
        body: {
          prompt: finalPrompt,
          system_prompt: playSystem.trim(),
          model_id: playModel.trim() || null,
          llm_role: playRole,
          temperature: 0.1,
          max_tokens: 384,
        },
      });
    },
    onSuccess: (res) => {
      setPlayResult(res);
      if (structuredMode && res.ok) {
        const cleaned = res.output_text
          .trim()
          .replace(/^```(?:json)?\s*/i, "")
          .replace(/\s*```$/, "");
        try {
          JSON.parse(cleaned);
          setJsonValidation({
            valid: true,
            message: "Output parsed as valid structured JSON.",
          });
        } catch (err) {
          setJsonValidation({
            valid: false,
            message: `Invalid JSON output: ${err instanceof Error ? err.message : "parse error"}`,
          });
        }
      } else {
        setJsonValidation(null);
      }
      void queryClient.invalidateQueries({ queryKey: ["llm", "requests"] });
      void queryClient.invalidateQueries({ queryKey: ["llm", "usage"] });
    },
  });

  const cfg = configQuery.data;
  const health = healthQuery.data;
  const usage = usageQuery.data;
  const requests = requestsQuery.data ?? [];
  const models = modelsQuery.data ?? [];
  const statusLabel = String(health?.status ?? cfg?.status ?? "UNKNOWN").toUpperCase();
  const rateLimitCount = requests.filter((r) => r.status === "RATE_LIMITED").length;
  const errorCount =
    usage?.failed_requests ??
    requests.filter((r) => r.status !== "OK" && r.status !== "FALLBACK_USED").length;
  const dailySpend =
    typeof health?.daily_spend_usd === "number"
      ? health.daily_spend_usd
      : (usage?.estimated_cost_usd ?? 0);
  const budgetCap =
    typeof health?.daily_budget_usd === "number"
      ? health.daily_budget_usd
      : cfg?.daily_budget_usd ?? null;

  return (
    <div className="mx-auto flex max-w-[1600px] flex-col gap-5 p-4 lg:p-6">
      {/* Header */}
      <div className="flex flex-col gap-3 border-b border-[#25334a] pb-4 lg:flex-row lg:items-center lg:justify-between">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <Cpu className="h-5 w-5 text-[#14b8a6]" />
            <h1 className="text-xl font-semibold tracking-tight text-[#e5edf8]">
              LLM Provider Center
            </h1>
            <Badge variant={statusBadgeVariant(statusLabel)}>
              <Activity className="h-3 w-3" />
              {statusLabel}
            </Badge>
            <Badge variant="outline">Section 7 · NineRouter</Badge>
            <Badge variant="emerald">
              <ShieldCheck className="h-3 w-3" />
              Masked Key Vault
            </Badge>
          </div>
          <p className="text-xs text-[#8fa1bb]">
            OpenAI-compatible NineRouter gateway configuration, capability probing, model routing, usage telemetry, and prompt playground.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="secondary"
            size="sm"
            onClick={() => testConnMutation.mutate()}
            disabled={testConnMutation.isPending}
          >
            <RefreshCw
              className={cn("h-3.5 w-3.5", testConnMutation.isPending && "animate-spin")}
            />
            {testConnMutation.isPending ? "Testing..." : "Test Connection"}
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={() => refreshModelsMutation.mutate()}
            disabled={refreshModelsMutation.isPending}
          >
            Discover Models
          </Button>
        </div>
      </div>

      {/* Honest Connection Alert */}
      {(statusLabel === "OFFLINE" || statusLabel === "DEGRADED") && (
        <Alert
          variant={statusLabel === "OFFLINE" ? "warning" : "info"}
          title={`NineRouter Gateway is ${statusLabel}`}
        >
          {typeof health?.last_error_message === "string" && health.last_error_message
            ? health.last_error_message
            : "The configured LLM endpoint is currently unreachable. Deterministic engines and C01 AEGIS risk gating remain fully operational."}
        </Alert>
      )}

      {testConnMutation.isError && (
        <Alert variant="danger" title="Connection test failed">
          {errText(testConnMutation.error)}
        </Alert>
      )}
      {connectionResult && (
        <Alert
          variant={connectionResult.ok ? "success" : "warning"}
          title={`Connection Probe: ${String(connectionResult.status ?? "UNKNOWN")}`}
        >
          Base URL <span className="font-mono-num">{String(connectionResult.base_url)}</span> ·{" "}
          Models discovered:{" "}
          <span className="font-mono-num">{String(connectionResult.model_count ?? 0)}</span> ·{" "}
          Latency:{" "}
          <span className="font-mono-num">
            {formatDuration(
              typeof connectionResult.latency_ms === "number"
                ? connectionResult.latency_ms
                : null
            )}
          </span>
          {typeof connectionResult.error_message === "string" &&
          connectionResult.error_message
            ? ` · ${connectionResult.error_message}`
            : ""}
        </Alert>
      )}

      {/* Telemetry KPI Row */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-6">
        <Card>
          <CardContent className="p-3.5">
            <div className="text-[10px] uppercase tracking-wider text-[#8fa1bb]">
              Requests
            </div>
            <div className="font-mono-num mt-1 text-lg font-semibold text-[#e5edf8]">
              {usage?.total_requests ?? 0}
            </div>
            <div className="font-mono-num text-[10px] text-[#10b981]">
              {usage?.successful_requests ?? 0} ok
            </div>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="p-3.5">
            <div className="text-[10px] uppercase tracking-wider text-[#8fa1bb]">
              Total Tokens
            </div>
            <div className="font-mono-num mt-1 text-lg font-semibold text-[#e5edf8]">
              {(usage?.total_tokens ?? 0).toLocaleString("en-US")}
            </div>
            <div className="font-mono-num text-[10px] text-[#8fa1bb]">
              {(usage?.total_prompt_tokens ?? 0).toLocaleString("en-US")}p /{" "}
              {(usage?.total_completion_tokens ?? 0).toLocaleString("en-US")}c
            </div>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="p-3.5">
            <div className="text-[10px] uppercase tracking-wider text-[#8fa1bb]">
              Avg Latency
            </div>
            <div className="font-mono-num mt-1 text-lg font-semibold text-[#e5edf8]">
              {formatDuration(usage?.avg_latency_ms ?? null)}
            </div>
            <div className="font-mono-num text-[10px] text-[#8fa1bb]">
              Circuit: {String(health?.circuit_state ?? "CLOSED")}
            </div>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="p-3.5">
            <div className="text-[10px] uppercase tracking-wider text-[#8fa1bb]">
              Errors
            </div>
            <div
              className={cn(
                "font-mono-num mt-1 text-lg font-semibold",
                errorCount > 0 ? "text-[#ef4444]" : "text-[#8fa1bb]"
              )}
            >
              {errorCount}
            </div>
            <div className="text-[10px] text-[#8fa1bb]">Recent window</div>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="p-3.5">
            <div className="text-[10px] uppercase tracking-wider text-[#8fa1bb]">
              Rate Limits
            </div>
            <div
              className={cn(
                "font-mono-num mt-1 text-lg font-semibold",
                rateLimitCount > 0 ? "text-[#f59e0b]" : "text-[#8fa1bb]"
              )}
            >
              {rateLimitCount}
            </div>
            <div className="text-[10px] text-[#8fa1bb]">HTTP 429 events</div>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="space-y-1 p-3.5">
            <div className="text-[10px] uppercase tracking-wider text-[#8fa1bb]">
              Est. Cost (USD)
            </div>
            <div className="font-mono-num text-lg font-semibold text-[#5eead4]">
              {formatUSD(dailySpend, { decimals: 4 })}
            </div>
            {budgetCap !== null && budgetCap > 0 ? (
              <Progress
                value={dailySpend}
                max={budgetCap}
                tone={dailySpend >= budgetCap ? "crimson" : "teal"}
                className="h-1.5"
              />
            ) : (
              <div className="text-[10px] text-[#8fa1bb]">No daily cap set</div>
            )}
          </CardContent>
        </Card>
      </div>

      <Tabs defaultValue="config">
        <TabsList className="flex-wrap">
          <TabsTrigger value="config">Provider Config</TabsTrigger>
          <TabsTrigger value="models">Models & Capabilities ({models.length})</TabsTrigger>
          <TabsTrigger value="routing">Model Routing</TabsTrigger>
          <TabsTrigger value="history">Request History ({requests.length})</TabsTrigger>
          <TabsTrigger value="playground">Prompt Playground</TabsTrigger>
        </TabsList>

        {/* TAB 1: Config */}
        <TabsContent value="config">
          <Card>
            <CardHeader className="flex flex-row items-center justify-between">
              <div>
                <CardTitle>Gateway Connection & Budget</CardTitle>
                <CardDescription>
                  Raw API keys are write-only and encrypted in the backend SecretStore. Only masked previews are ever returned.
                </CardDescription>
              </div>
              <div className="flex items-center gap-2 text-xs text-[#8fa1bb]">
                <Switch checked={enabled} onCheckedChange={setEnabled} />
                <span>{enabled ? "Enabled" : "Disabled"}</span>
              </div>
            </CardHeader>
            <CardContent className="space-y-4">
              {saveConfigMutation.isError && (
                <Alert variant="danger" title="Save failed">
                  {errText(saveConfigMutation.error)}
                </Alert>
              )}
              {configNotice && (
                <Alert variant="success" title="Saved">
                  {configNotice}
                </Alert>
              )}

              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                <div className="space-y-1">
                  <label className="text-[11px] font-medium text-[#8fa1bb]">
                    Base URL (OpenAI-compatible)
                  </label>
                  <Input
                    className="font-mono-num"
                    value={baseUrl}
                    onChange={(e) => setBaseUrl(e.target.value)}
                    placeholder="http://127.0.0.1:20128/v1"
                  />
                </div>
                <div className="space-y-1">
                  <label className="flex items-center justify-between text-[11px] font-medium text-[#8fa1bb]">
                    <span className="flex items-center gap-1">
                      <KeyRound className="h-3 w-3" />
                      API Key (Write-Only)
                    </span>
                    <Badge variant={cfg?.api_key_configured ? "emerald" : "outline"}>
                      {cfg?.api_key_configured
                        ? `Stored: ${cfg.api_key_masked || "****"}`
                        : "Not configured"}
                    </Badge>
                  </label>
                  <div className="flex gap-2">
                    <Input
                      type="password"
                      autoComplete="new-password"
                      value={apiKeyDraft}
                      onChange={(e) => setApiKeyDraft(e.target.value)}
                      placeholder="Enter new key to replace (never shown after save)"
                    />
                    {cfg?.api_key_configured && (
                      <Button
                        variant="danger"
                        size="sm"
                        onClick={() => saveConfigMutation.mutate(true)}
                        disabled={saveConfigMutation.isPending}
                      >
                        Clear
                      </Button>
                    )}
                  </div>
                </div>
              </div>

              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <div className="space-y-1">
                  <label className="text-[11px] text-[#8fa1bb]">Default Model</label>
                  <Input
                    className="font-mono-num"
                    value={defaultModel}
                    onChange={(e) => setDefaultModel(e.target.value)}
                    placeholder="provider/model"
                  />
                </div>
                <div className="space-y-1">
                  <label className="text-[11px] text-[#8fa1bb]">Fallback Model</label>
                  <Input
                    className="font-mono-num"
                    value={fallbackModel}
                    onChange={(e) => setFallbackModel(e.target.value)}
                    placeholder="optional fallback"
                  />
                </div>
                <div className="space-y-1">
                  <label className="text-[11px] text-[#8fa1bb]">Daily Budget (USD)</label>
                  <Input
                    type="number"
                    min={0}
                    step="0.5"
                    className="font-mono-num"
                    value={dailyBudget}
                    onChange={(e) => setDailyBudget(e.target.value)}
                    placeholder="Unlimited"
                  />
                </div>
                <div className="space-y-1">
                  <label className="text-[11px] text-[#8fa1bb]">Timeout (s)</label>
                  <Input
                    type="number"
                    min={1}
                    max={600}
                    className="font-mono-num"
                    value={timeoutSec}
                    onChange={(e) => setTimeoutSec(e.target.value)}
                  />
                </div>
                <div className="space-y-1">
                  <label className="text-[11px] text-[#8fa1bb]">Max Retries</label>
                  <Input
                    type="number"
                    min={0}
                    max={10}
                    className="font-mono-num"
                    value={maxRetries}
                    onChange={(e) => setMaxRetries(e.target.value)}
                  />
                </div>
                <div className="space-y-1">
                  <label className="text-[11px] text-[#8fa1bb]">Max Concurrency</label>
                  <Input
                    type="number"
                    min={1}
                    max={32}
                    className="font-mono-num"
                    value={maxConcurrency}
                    onChange={(e) => setMaxConcurrency(e.target.value)}
                  />
                </div>
              </div>

              <div className="flex justify-end pt-2">
                <Button
                  onClick={() => saveConfigMutation.mutate(false)}
                  disabled={saveConfigMutation.isPending}
                >
                  <Save className="h-4 w-4" />
                  {saveConfigMutation.isPending ? "Saving..." : "Save Provider Config"}
                </Button>
              </div>
            </CardContent>
          </Card>
        </TabsContent>

        {/* TAB 2: Models & Capability Matrix */}
        <TabsContent value="models">
          <Card>
            <CardHeader className="flex flex-row items-center justify-between">
              <div>
                <CardTitle>Available Models & Capability Matrix</CardTitle>
                <CardDescription>
                  Probe each model directly for json_schema, tool_calling, and streaming support.
                </CardDescription>
              </div>
              <Button
                variant="outline"
                size="sm"
                onClick={() => refreshModelsMutation.mutate()}
                disabled={refreshModelsMutation.isPending}
              >
                <RefreshCw
                  className={cn("h-3.5 w-3.5", refreshModelsMutation.isPending && "animate-spin")}
                />
                Refresh from Gateway
              </Button>
            </CardHeader>
            <CardContent className="p-0">
              {refreshModelsMutation.isError && (
                <div className="p-4">
                  <Alert variant="warning" title="Model discovery issue">
                    {errText(refreshModelsMutation.error)}
                  </Alert>
                </div>
              )}
              {modelsQuery.isLoading ? (
                <div className="space-y-2 p-4">
                  <Skeleton className="h-10 w-full" />
                  <Skeleton className="h-10 w-full" />
                </div>
              ) : models.length === 0 ? (
                <div className="p-6">
                  <EmptyState
                    title="No models discovered yet"
                    description="Connect NineRouter at http://127.0.0.1:20128/v1 and click Discover Models to populate the capability matrix."
                  />
                </div>
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Model ID</TableHead>
                      <TableHead>Provider</TableHead>
                      <TableHead>json_schema</TableHead>
                      <TableHead>tool_calling</TableHead>
                      <TableHead>streaming</TableHead>
                      <TableHead>Probe Status</TableHead>
                      <TableHead className="text-right">Action</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {models.map((m) => {
                      const probed = probeCache[m.model_id];
                      return (
                        <TableRow key={m.model_id}>
                          <TableCell className="font-mono-num font-medium text-[#e5edf8]">
                            {m.model_id}
                          </TableCell>
                          <TableCell className="text-[#8fa1bb]">
                            {m.provider ?? "—"}
                          </TableCell>
                          <TableCell>
                            {capCell(probed ? probed.supports_json_schema : undefined)}
                          </TableCell>
                          <TableCell>
                            {capCell(probed ? probed.supports_tools : m.supports_tools)}
                          </TableCell>
                          <TableCell>
                            {capCell(probed ? probed.supports_streaming : undefined)}
                          </TableCell>
                          <TableCell>
                            {probed ? (
                              <Badge variant={statusBadgeVariant(probed.probe_status)}>
                                {probed.probe_status}
                              </Badge>
                            ) : (
                              <Badge variant="outline">NOT PROBED</Badge>
                            )}
                          </TableCell>
                          <TableCell className="text-right">
                            <Button
                              variant="secondary"
                              size="sm"
                              disabled={probeModelMutation.isPending}
                              onClick={() => probeModelMutation.mutate(m.model_id)}
                            >
                              Probe
                            </Button>
                          </TableCell>
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
              )}
            </CardContent>
          </Card>
        </TabsContent>

        {/* TAB 3: Role Slots & Per-Agent Routing */}
        <TabsContent value="routing">
          <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
            <Card>
              <CardHeader>
                <CardTitle>Default Role Slot Assignments</CardTitle>
                <CardDescription>
                  Update role slots here and click Save Role Slots to apply across agents.
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-3">
                {[
                  { label: "Orchestrator (M00 ATLAS)", value: orchestratorModel, set: setOrchestratorModel },
                  { label: "Reasoning (A04 MACRO)", value: reasoningModel, set: setReasoningModel },
                  { label: "Fast Slot", value: fastModel, set: setFastModel },
                  { label: "Sentiment (A05 PULSE)", value: sentimentModel, set: setSentimentModel },
                  { label: "Evaluation (E02/E03)", value: evaluationModel, set: setEvaluationModel },
                  { label: "Fallback Model", value: fallbackModel, set: setFallbackModel },
                ].map((slot) => (
                  <div key={slot.label} className="grid grid-cols-1 gap-1 sm:grid-cols-5 sm:items-center">
                    <label className="text-xs text-[#8fa1bb] sm:col-span-2">{slot.label}</label>
                    <Input
                      className="font-mono-num sm:col-span-3"
                      value={slot.value}
                      onChange={(e) => slot.set(e.target.value)}
                      placeholder={defaultModel || "inherit default"}
                    />
                  </div>
                ))}
                <div className="flex justify-end pt-2">
                  <Button
                    size="sm"
                    onClick={() => saveConfigMutation.mutate(false)}
                    disabled={saveConfigMutation.isPending}
                  >
                    <Save className="h-3.5 w-3.5" />
                    Save Role Slots
                  </Button>
                </div>
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle>Per-Agent Model Routing Overrides</CardTitle>
                <CardDescription>
                  Override individual LLM-enabled agents (leave blank to inherit role slot).
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-3">
                {saveRoutingMutation.isError && (
                  <Alert variant="danger" title="Routing update failed">
                    {errText(saveRoutingMutation.error)}
                  </Alert>
                )}
                {routingNotice && (
                  <Alert variant="success" title="Routing saved">
                    {routingNotice}
                  </Alert>
                )}
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Agent</TableHead>
                      <TableHead>Resolved</TableHead>
                      <TableHead>Override</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {Object.entries(routingQuery.data?.agent_routing ?? {}).map(
                      ([aid, info]) => (
                        <TableRow key={aid}>
                          <TableCell className="font-mono-num font-semibold text-[#5eead4]">
                            {aid}
                          </TableCell>
                          <TableCell className="font-mono-num text-[#8fa1bb]">
                            {info.resolved_model || "unset"}
                          </TableCell>
                          <TableCell>
                            <Input
                              className="font-mono-num h-8 text-xs"
                              value={routingDraft[aid] ?? ""}
                              onChange={(e) =>
                                setRoutingDraft((prev) => ({
                                  ...prev,
                                  [aid]: e.target.value,
                                }))
                              }
                              placeholder="inherit slot"
                            />
                          </TableCell>
                        </TableRow>
                      )
                    )}
                  </TableBody>
                </Table>
                <div className="flex justify-end pt-1">
                  <Button
                    size="sm"
                    onClick={() => saveRoutingMutation.mutate()}
                    disabled={saveRoutingMutation.isPending}
                  >
                    <Save className="h-3.5 w-3.5" />
                    Save Agent Overrides
                  </Button>
                </div>
              </CardContent>
            </Card>
          </div>
        </TabsContent>

        {/* TAB 4: Request History */}
        <TabsContent value="history">
          <Card>
            <CardHeader>
              <CardTitle>Sanitized Request History</CardTitle>
              <CardDescription>
                Prompt bodies and private chain-of-thought are excluded from telemetry logs.
              </CardDescription>
            </CardHeader>
            <CardContent className="p-0">
              {requests.length === 0 ? (
                <div className="p-6">
                  <EmptyState
                    title="No LLM requests logged yet"
                    description="Use the Prompt Playground or run an LLM-enabled agent cycle to record gateway telemetry."
                  />
                </div>
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Time</TableHead>
                      <TableHead>Agent</TableHead>
                      <TableHead>Model</TableHead>
                      <TableHead>Status</TableHead>
                      <TableHead>Tokens</TableHead>
                      <TableHead>Latency</TableHead>
                      <TableHead>Cost</TableHead>
                      <TableHead>Error</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {requests.map((req) => (
                      <TableRow key={req.request_id}>
                        <TableCell className="font-mono-num text-[#8fa1bb]">
                          {formatUTC(req.created_at, { includeDate: false })}
                        </TableCell>
                        <TableCell className="font-mono-num text-[#5eead4]">
                          {req.agent_id ?? "GLOBAL"}
                        </TableCell>
                        <TableCell className="font-mono-num">
                          {req.model_id}
                        </TableCell>
                        <TableCell>
                          <Badge variant={statusBadgeVariant(req.status)}>
                            {req.status}
                          </Badge>
                        </TableCell>
                        <TableCell className="font-mono-num">
                          {req.total_tokens}
                        </TableCell>
                        <TableCell className="font-mono-num">
                          {formatDuration(req.latency_ms)}
                        </TableCell>
                        <TableCell className="font-mono-num">
                          {req.estimated_cost_usd != null
                            ? formatUSD(req.estimated_cost_usd, { decimals: 5 })
                            : "—"}
                        </TableCell>
                        <TableCell className="max-w-xs truncate text-[#fca5a5]">
                          {req.error_message ?? "—"}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
            </CardContent>
          </Card>
        </TabsContent>

        {/* TAB 5: Prompt Playground + Structured Output Test */}
        <TabsContent value="playground">
          <Card>
            <CardHeader>
              <CardTitle>Prompt Playground & Structured Output Test</CardTitle>
              <CardDescription>
                Executes POST /api/v1/llm/test-prompt directly against your configured gateway (uncached).
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
                <div className="space-y-1">
                  <label className="text-[11px] text-[#8fa1bb]">Role Slot</label>
                  <Select value={playRole} onChange={(e) => setPlayRole(e.target.value)}>
                    <option value="fast">fast</option>
                    <option value="orchestrator">orchestrator</option>
                    <option value="reasoning">reasoning</option>
                    <option value="sentiment">sentiment</option>
                    <option value="evaluation">evaluation</option>
                  </Select>
                </div>
                <div className="space-y-1">
                  <label className="text-[11px] text-[#8fa1bb]">
                    Model Override (optional)
                  </label>
                  <Input
                    className="font-mono-num"
                    value={playModel}
                    onChange={(e) => setPlayModel(e.target.value)}
                    placeholder={defaultModel || "use role slot default"}
                  />
                </div>
                <div className="flex items-center justify-between rounded-md border border-[#25334a] bg-[#0b111c] px-3 py-2">
                  <div>
                    <div className="text-xs font-medium text-[#e5edf8]">
                      Structured JSON Test
                    </div>
                    <div className="text-[10px] text-[#8fa1bb]">
                      Appends strict schema instruction & validates JSON
                    </div>
                  </div>
                  <Switch
                    checked={structuredMode}
                    onCheckedChange={setStructuredMode}
                  />
                </div>
              </div>

              <div className="space-y-1">
                <label className="text-[11px] text-[#8fa1bb]">System Prompt</label>
                <Input
                  value={playSystem}
                  onChange={(e) => setPlaySystem(e.target.value)}
                />
              </div>

              <div className="space-y-1">
                <label className="text-[11px] text-[#8fa1bb]">User Prompt</label>
                <textarea
                  rows={4}
                  value={playPrompt}
                  onChange={(e) => setPlayPrompt(e.target.value)}
                  className="w-full rounded-md border border-[#25334a] bg-[#0b111c] px-3 py-2 text-xs text-[#e5edf8] focus-visible:border-[#14b8a6] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[#14b8a6]"
                />
              </div>

              <div className="flex justify-end">
                <Button
                  disabled={!playPrompt.trim() || promptMutation.isPending}
                  onClick={() => promptMutation.mutate()}
                >
                  <Play className="h-4 w-4" />
                  {promptMutation.isPending ? "Running Probe..." : "Run Prompt Test"}
                </Button>
              </div>

              {promptMutation.isError && (
                <Alert variant="danger" title="Prompt test failed">
                  {errText(promptMutation.error)}
                </Alert>
              )}

              {playResult && (
                <div className="space-y-3 rounded-md border border-[#25334a] bg-[#0b111c] p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge variant={playResult.ok ? "emerald" : "crimson"}>
                        {playResult.ok ? "OK" : "FAILED"}
                      </Badge>
                      <span className="font-mono-num text-xs text-[#e5edf8]">
                        {playResult.model_id}
                      </span>
                      {playResult.used_fallback && (
                        <Badge variant="amber">FALLBACK USED</Badge>
                      )}
                    </div>
                    <div className="font-mono-num flex items-center gap-3 text-[11px] text-[#8fa1bb]">
                      <span>{formatDuration(playResult.latency_ms)}</span>
                      <span>{playResult.total_tokens} tokens</span>
                    </div>
                  </div>

                  {jsonValidation && (
                    <Alert
                      variant={jsonValidation.valid ? "success" : "danger"}
                      title="Structured Output Validation"
                    >
                      {jsonValidation.message}
                    </Alert>
                  )}

                  {playResult.error_message && (
                    <Alert variant="warning" title="Gateway Error">
                      {playResult.error_message}
                    </Alert>
                  )}

                  {playResult.output_text && (
                    <pre className="font-mono-num max-h-64 overflow-auto whitespace-pre-wrap rounded border border-[#25334a] bg-[#111827] p-3 text-xs text-[#e5edf8]">
                      {playResult.output_text}
                    </pre>
                  )}
                </div>
              )}
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>
    </div>
  );
}

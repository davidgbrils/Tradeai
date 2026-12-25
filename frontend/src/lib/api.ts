import type {
  AccountInfo,
  AccountMode,
  AgentDefinition,
  BacktestResult,
  Candle,
  EconomicEvent,
  EventEnvelope,
  HealthResponse,
  LLMProviderConfig,
  MLModelRecord,
  OfficeLayout,
  OfficeSnapshot,
  PositionInfo,
  QAReport,
  RiskDecision,
  StrategySummary,
  SymbolSpec,
  Timeframe,
  TradeProposal,
  WorkflowDefinition,
} from "./types";

export const DEFAULT_API_BASE_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000/api/v1";

export const API_TOKEN_STORAGE_KEY = "nexus_api_token";

export class ApiError extends Error {
  public readonly status: number;
  public readonly code: string;
  public readonly url: string;
  public readonly details: unknown;

  constructor(params: {
    message: string;
    status: number;
    code?: string;
    url: string;
    details?: unknown;
  }) {
    super(params.message);
    this.name = "ApiError";
    this.status = params.status;
    this.code = params.code ?? `HTTP_${params.status}`;
    this.url = params.url;
    this.details = params.details;
  }
}

let inMemoryApiToken: string | null = null;

export function setRuntimeApiToken(token: string | null): void {
  inMemoryApiToken = token && token.trim().length > 0 ? token.trim() : null;
  if (typeof window !== "undefined") {
    if (inMemoryApiToken) {
      window.localStorage.setItem(API_TOKEN_STORAGE_KEY, inMemoryApiToken);
    } else {
      window.localStorage.removeItem(API_TOKEN_STORAGE_KEY);
    }
  }
}

export function getApiToken(): string | null {
  if (inMemoryApiToken) return inMemoryApiToken;
  if (typeof window !== "undefined") {
    const stored = window.localStorage.getItem(API_TOKEN_STORAGE_KEY);
    if (stored && stored.trim().length > 0) return stored.trim();
  }
  const envToken = process.env.NEXT_PUBLIC_API_TOKEN;
  return envToken && envToken.trim().length > 0 ? envToken.trim() : null;
}

export interface RequestOptions extends Omit<RequestInit, "body"> {
  body?: unknown;
  query?: Record<string, string | number | boolean | undefined | null>;
  token?: string | null;
  timeoutMs?: number;
}

function buildUrl(
  path: string,
  query?: Record<string, string | number | boolean | undefined | null>
): string {
  const base = DEFAULT_API_BASE_URL.replace(/\/+$/, "");
  const cleanPath = path.startsWith("/") ? path : `/${path}`;
  const url = new URL(`${base}${cleanPath}`);
  if (query) {
    for (const [key, value] of Object.entries(query)) {
      if (value !== undefined && value !== null && value !== "") {
        url.searchParams.set(key, String(value));
      }
    }
  }
  return url.toString();
}

export async function apiRequest<T = unknown>(
  path: string,
  options: RequestOptions = {}
): Promise<T> {
  const { body, query, token, timeoutMs = 15_000, headers, ...init } = options;
  const url = buildUrl(path, query);
  const resolvedToken = token !== undefined ? token : getApiToken();

  const reqHeaders = new Headers(headers);
  if (!reqHeaders.has("Accept")) {
    reqHeaders.set("Accept", "application/json");
  }
  if (body !== undefined && !reqHeaders.has("Content-Type")) {
    reqHeaders.set("Content-Type", "application/json");
  }
  if (resolvedToken && !reqHeaders.has("Authorization")) {
    reqHeaders.set("Authorization", `Bearer ${resolvedToken}`);
  }

  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), timeoutMs);

  // Merge caller signal if provided
  const callerSignal = init.signal;
  if (callerSignal) {
    if (callerSignal.aborted) {
      controller.abort();
    } else {
      callerSignal.addEventListener("abort", () => controller.abort(), {
        once: true,
      });
    }
  }

  try {
    const response = await fetch(url, {
      ...init,
      headers: reqHeaders,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal: controller.signal,
    });

    const contentType = response.headers.get("content-type") ?? "";
    const isJson = contentType.includes("application/json");
    const payload = isJson ? await response.json() : await response.text();

    if (!response.ok) {
      const obj =
        payload && typeof payload === "object"
          ? (payload as Record<string, unknown>)
          : null;
      const detail =
        (typeof obj?.detail === "string" ? obj.detail : null) ??
        (typeof obj?.message === "string" ? obj.message : null) ??
        (typeof obj?.error === "string" ? obj.error : null) ??
        (typeof payload === "string" && payload.trim().length > 0
          ? payload
          : response.statusText || "Request failed");
      const code =
        typeof obj?.code === "string" ? obj.code : `HTTP_${response.status}`;

      throw new ApiError({
        message: detail,
        status: response.status,
        code,
        url,
        details: payload,
      });
    }

    return payload as T;
  } catch (error) {
    if (error instanceof ApiError) throw error;
    if (error instanceof DOMException && error.name === "AbortError") {
      throw new ApiError({
        message: `Request timed out after ${timeoutMs}ms`,
        status: 408,
        code: "TIMEOUT",
        url,
      });
    }
    throw new ApiError({
      message:
        error instanceof Error ? error.message : "Network error contacting API",
      status: 0,
      code: "NETWORK_ERROR",
      url,
      details: error,
    });
  } finally {
    clearTimeout(timeoutId);
  }
}

/* ============================================================================
 * Domain-grouped API helpers
 * ========================================================================== */

export const api = {
  health: {
    get: () => apiRequest<HealthResponse>("/health"),
    components: () =>
      apiRequest<Record<string, unknown>>("/health/components"),
    events: (limit = 50) =>
      apiRequest<EventEnvelope[]>("/health/events", { query: { limit } }),
  },

  accounts: {
    list: () => apiRequest<AccountInfo[]>("/accounts"),
    get: (accountId: string) =>
      apiRequest<AccountInfo>(`/accounts/${encodeURIComponent(accountId)}`),
    switchMode: (mode: AccountMode) =>
      apiRequest<AccountInfo>("/accounts/mode", {
        method: "POST",
        body: { mode },
      }),
    validateDemo: () =>
      apiRequest<Record<string, unknown>>("/accounts/validate-demo", {
        method: "POST",
      }),
  },

  market: {
    symbols: () => apiRequest<SymbolSpec[]>("/market/symbols"),
    candles: (params: {
      symbol: string;
      timeframe: Timeframe;
      limit?: number;
      start_utc?: string;
      end_utc?: string;
    }) =>
      apiRequest<Candle[]>("/market/candles", {
        query: {
          symbol: params.symbol,
          timeframe: params.timeframe,
          limit: params.limit ?? 300,
          start_utc: params.start_utc,
          end_utc: params.end_utc,
        },
      }),
    snapshot: (symbol: string, timeframe: Timeframe) =>
      apiRequest<Record<string, unknown>>("/market/snapshot", {
        query: { symbol, timeframe },
      }),
    calendar: () => apiRequest<EconomicEvent[]>("/market/calendar"),
    intelligence: (symbol?: string) =>
      apiRequest<Record<string, unknown>>("/market/intelligence", {
        query: { symbol },
      }),
  },

  scanner: {
    market: (params?: { symbols?: string; timeframe?: Timeframe }) =>
      apiRequest<Record<string, unknown>[]>("/scanner/market", {
        query: params,
      }),
    ictSmc: (params?: { symbol?: string; timeframe?: Timeframe }) =>
      apiRequest<Record<string, unknown>[]>("/scanner/ict-smc", {
        query: params,
      }),
  },

  strategies: {
    list: () => apiRequest<StrategySummary[]>("/strategies"),
    get: (strategyId: string) =>
      apiRequest<StrategySummary>(
        `/strategies/${encodeURIComponent(strategyId)}`
      ),
    update: (strategyId: string, payload: Record<string, unknown>) =>
      apiRequest<StrategySummary>(
        `/strategies/${encodeURIComponent(strategyId)}`,
        { method: "PATCH", body: payload }
      ),
  },

  trading: {
    proposals: (limit = 50) =>
      apiRequest<TradeProposal[]>("/trading/proposals", { query: { limit } }),
    submitProposal: (proposal: Partial<TradeProposal>) =>
      apiRequest<TradeProposal>("/trading/proposals", {
        method: "POST",
        body: proposal,
      }),
    positions: () => apiRequest<PositionInfo[]>("/trading/positions"),
    orders: (limit = 50) =>
      apiRequest<Record<string, unknown>[]>("/trading/orders", {
        query: { limit },
      }),
    deals: (limit = 100) =>
      apiRequest<Record<string, unknown>[]>("/trading/deals", {
        query: { limit },
      }),
    closePosition: (positionId: string, reason = "operator_close") =>
      apiRequest<Record<string, unknown>>(
        `/trading/positions/${encodeURIComponent(positionId)}/close`,
        { method: "POST", body: { reason } }
      ),
  },

  risk: {
    profile: () => apiRequest<Record<string, unknown>>("/risk/profile"),
    updateProfile: (payload: Record<string, unknown>) =>
      apiRequest<Record<string, unknown>>("/risk/profile", {
        method: "PATCH",
        body: payload,
      }),
    decisions: (limit = 50) =>
      apiRequest<RiskDecision[]>("/risk/decisions", { query: { limit } }),
    status: () => apiRequest<Record<string, unknown>>("/risk/status"),
  },

  backtest: {
    list: (limit = 25) =>
      apiRequest<BacktestResult[]>("/backtest/runs", { query: { limit } }),
    get: (runId: string) =>
      apiRequest<BacktestResult>(`/backtest/runs/${encodeURIComponent(runId)}`),
    run: (payload: Record<string, unknown>) =>
      apiRequest<BacktestResult>("/backtest/run", {
        method: "POST",
        body: payload,
        timeoutMs: 60_000,
      }),
  },

  optimization: {
    runWalkForward: (payload: Record<string, unknown>) =>
      apiRequest<Record<string, unknown>>("/optimization/walk-forward", {
        method: "POST",
        body: payload,
        timeoutMs: 60_000,
      }),
    runMonteCarlo: (payload: Record<string, unknown>) =>
      apiRequest<Record<string, unknown>>("/optimization/monte-carlo", {
        method: "POST",
        body: payload,
        timeoutMs: 60_000,
      }),
    runs: () => apiRequest<Record<string, unknown>[]>("/optimization/runs"),
  },

  ml: {
    models: () => apiRequest<MLModelRecord[]>("/ml/models"),
    train: (payload: Record<string, unknown>) =>
      apiRequest<MLModelRecord>("/ml/train", {
        method: "POST",
        body: payload,
        timeoutMs: 60_000,
      }),
    drift: (modelId?: string) =>
      apiRequest<Record<string, unknown>>("/ml/drift", {
        query: { model_id: modelId },
      }),
  },

  agents: {
    list: () => apiRequest<AgentDefinition[]>("/agents"),
    get: (agentId: string) =>
      apiRequest<AgentDefinition>(`/agents/${encodeURIComponent(agentId)}`),
    updateConfig: (agentId: string, payload: Record<string, unknown>) =>
      apiRequest<AgentDefinition>(`/agents/${encodeURIComponent(agentId)}`, {
        method: "PATCH",
        body: payload,
      }),
    runs: (params?: { agent_id?: string; limit?: number }) =>
      apiRequest<Record<string, unknown>[]>("/agents/runs", { query: params }),
    messages: (limit = 100) =>
      apiRequest<Record<string, unknown>[]>("/agents/messages", {
        query: { limit },
      }),
    tasks: (status?: string) =>
      apiRequest<Record<string, unknown>[]>("/agents/tasks", {
        query: { status },
      }),
    command: (query: string, context?: Record<string, unknown>) =>
      apiRequest<Record<string, unknown>>("/agents/command", {
        method: "POST",
        body: { query, context },
        timeoutMs: 60_000,
      }),
  },

  workflows: {
    list: () => apiRequest<WorkflowDefinition[]>("/workflows"),
    get: (workflowId: string) =>
      apiRequest<WorkflowDefinition>(
        `/workflows/${encodeURIComponent(workflowId)}`
      ),
    save: (workflow: WorkflowDefinition) =>
      apiRequest<WorkflowDefinition>(
        `/workflows/${encodeURIComponent(workflow.workflow_id)}`,
        { method: "PUT", body: workflow }
      ),
    validate: (workflow: WorkflowDefinition) =>
      apiRequest<Record<string, unknown>>("/workflows/validate", {
        method: "POST",
        body: workflow,
      }),
    execute: (workflowId: string, payload?: Record<string, unknown>) =>
      apiRequest<Record<string, unknown>>(
        `/workflows/${encodeURIComponent(workflowId)}/run`,
        { method: "POST", body: payload ?? {} }
      ),
  },

  llm: {
    config: () => apiRequest<LLMProviderConfig>("/llm/config"),
    updateConfig: (payload: Record<string, unknown>) =>
      apiRequest<LLMProviderConfig>("/llm/config", {
        method: "PATCH",
        body: payload,
      }),
    models: () => apiRequest<Record<string, unknown>[]>("/llm/models"),
    testConnection: () =>
      apiRequest<Record<string, unknown>>("/llm/test", { method: "POST" }),
    testPrompt: (payload: { model?: string; prompt: string }) =>
      apiRequest<Record<string, unknown>>("/llm/test-prompt", {
        method: "POST",
        body: payload,
        timeoutMs: 60_000,
      }),
    usage: () => apiRequest<Record<string, unknown>>("/llm/usage"),
    requests: (limit = 50) =>
      apiRequest<Record<string, unknown>[]>("/llm/requests", {
        query: { limit },
      }),
  },

  office: {
    snapshot: () => apiRequest<OfficeSnapshot>("/office/snapshot"),
    layout: () => apiRequest<OfficeLayout>("/office/layout"),
    saveLayout: (layout: OfficeLayout) =>
      apiRequest<OfficeLayout>("/office/layout", {
        method: "PUT",
        body: layout,
      }),
    replay: (params?: { from_seq?: number; limit?: number }) =>
      apiRequest<EventEnvelope[]>("/office/replay", { query: params }),
  },

  journal: {
    list: (limit = 100) =>
      apiRequest<Record<string, unknown>[]>("/journal", { query: { limit } }),
    create: (entry: Record<string, unknown>) =>
      apiRequest<Record<string, unknown>>("/journal", {
        method: "POST",
        body: entry,
      }),
  },

  analytics: {
    summary: (mode?: AccountMode) =>
      apiRequest<Record<string, unknown>>("/analytics/summary", {
        query: { mode },
      }),
    equityCurve: (mode?: AccountMode) =>
      apiRequest<Record<string, unknown>[]>("/analytics/equity-curve", {
        query: { mode },
      }),
    attribution: (mode?: AccountMode) =>
      apiRequest<Record<string, unknown>>("/analytics/attribution", {
        query: { mode },
      }),
  },

  settings: {
    get: () => apiRequest<Record<string, unknown>>("/settings"),
    update: (payload: Record<string, unknown>) =>
      apiRequest<Record<string, unknown>>("/settings", {
        method: "PATCH",
        body: payload,
      }),
    backup: () =>
      apiRequest<Record<string, unknown>>("/settings/backup", {
        method: "POST",
      }),
  },

  qa: {
    reports: (limit = 20) =>
      apiRequest<QAReport[]>("/qa/reports", { query: { limit } }),
    run: () => apiRequest<QAReport>("/qa/run", { method: "POST" }),
    auditLogs: (limit = 100) =>
      apiRequest<Record<string, unknown>[]>("/qa/audit-logs", {
        query: { limit },
      }),
    notifications: (limit = 50) =>
      apiRequest<Record<string, unknown>[]>("/qa/notifications", {
        query: { limit },
      }),
  },

  emergency: {
    status: () => apiRequest<Record<string, unknown>>("/emergency/status"),
    pause: (reason = "operator_pause") =>
      apiRequest<Record<string, unknown>>("/emergency/pause", {
        method: "POST",
        body: { reason },
      }),
    resume: (reason = "operator_resume") =>
      apiRequest<Record<string, unknown>>("/emergency/resume", {
        method: "POST",
        body: { reason },
      }),
    flattenAll: (confirmation: string) =>
      apiRequest<Record<string, unknown>>("/emergency/flatten", {
        method: "POST",
        body: { confirmation },
      }),
  },
};

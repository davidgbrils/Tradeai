import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  API_TOKEN_STORAGE_KEY,
  ApiError,
  DEFAULT_API_BASE_URL,
  api,
  apiRequest,
  getApiToken,
  setRuntimeApiToken,
} from "@/lib/api";
import { ALL_NAV_ITEMS, NAV_GROUPS, findNavItemByPath } from "@/lib/nav";
import type { EventEnvelope, OfficeSnapshot } from "@/lib/types";
import { NexusWebSocketClient, deriveDefaultWsUrl } from "@/lib/ws";
import { MAX_OFFICE_SLOTS, useOfficeStore } from "@/store/officeStore";
import { useSystemStore } from "@/store/systemStore";

function makeEvent(overrides: Partial<EventEnvelope> = {}): EventEnvelope {
  return {
    event_id: "evt-1",
    event_type: "agent.task.started",
    timestamp_utc: "2026-12-25T12:00:00Z",
    sequence_number: 1,
    account_mode: "DEMO",
    status: "OK",
    schema_version: "1.0",
    payload: {},
    ...overrides,
  };
}

class MockWebSocket {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSING = 2;
  static readonly CLOSED = 3;
  static instances: MockWebSocket[] = [];

  public readonly url: string;
  public readyState = MockWebSocket.CONNECTING;
  public sent: string[] = [];
  public closeCalls: Array<{ code?: number; reason?: string }> = [];
  public onopen: ((ev: Event) => void) | null = null;
  public onmessage: ((ev: MessageEvent<unknown>) => void) | null = null;
  public onerror: ((ev: Event) => void) | null = null;
  public onclose: ((ev: CloseEvent) => void) | null = null;

  constructor(url: string) {
    this.url = url;
    MockWebSocket.instances.push(this);
  }

  send(data: string): void {
    this.sent.push(data);
  }

  close(code?: number, reason?: string): void {
    this.closeCalls.push({ code, reason });
    this.readyState = MockWebSocket.CLOSED;
    this.onclose?.({} as CloseEvent);
  }

  simulateOpen(): void {
    this.readyState = MockWebSocket.OPEN;
    this.onopen?.(new Event("open"));
  }

  simulateMessage(data: unknown): void {
    const payload = typeof data === "string" ? data : JSON.stringify(data);
    this.onmessage?.({ data: payload } as MessageEvent<unknown>);
  }

  simulateClose(): void {
    this.readyState = MockWebSocket.CLOSED;
    this.onclose?.({} as CloseEvent);
  }

  simulateError(): void {
    this.onerror?.(new Event("error"));
  }
}

function resetSystemStore(): void {
  useSystemStore.setState({
    connectionState: "DISCONNECTED",
    accountMode: "DEMO",
    backendOnline: false,
    mt5Status: {
      label: "MT5 Offline",
      online: false,
      detail: "Bridge not connected",
    },
    llmStatus: {
      label: "NineRouter Offline",
      online: false,
      detail: "Endpoint unreachable",
    },
    lowPerformanceMode: false,
    officeCanvasEnabled: true,
    emergencyPaused: false,
    sidebarCollapsed: false,
    mobileSidebarOpen: false,
    wizardOpen: false,
    apiToken: null,
    recentEvents: [],
    lastHealthCheckUtc: null,
  });
}

describe("systemStore", () => {
  beforeEach(() => {
    window.localStorage.clear();
    setRuntimeApiToken(null);
    resetSystemStore();
  });

  it("exposes safe initial defaults", () => {
    const state = useSystemStore.getState();
    expect(state.connectionState).toBe("DISCONNECTED");
    expect(state.accountMode).toBe("DEMO");
    expect(state.backendOnline).toBe(false);
    expect(state.mt5Status.online).toBe(false);
    expect(state.llmStatus.online).toBe(false);
    expect(state.lowPerformanceMode).toBe(false);
    expect(state.officeCanvasEnabled).toBe(true);
    expect(state.emergencyPaused).toBe(false);
    expect(state.apiToken).toBeNull();
    expect(state.recentEvents).toEqual([]);
  });

  it("updates connection, mode, services, UI flags, and timestamps", () => {
    const s = useSystemStore.getState();
    s.setConnectionState("CONNECTED");
    s.setAccountMode("BACKTEST");
    s.setBackendOnline(true);
    s.setMt5Status({ label: "MT5 Ready", online: true, detail: "Demo 1234" });
    s.setLlmStatus({ label: "NineRouter OK", online: true });
    s.setEmergencyPaused(true);
    s.toggleSidebarCollapsed();
    s.setMobileSidebarOpen(true);
    s.setWizardOpen(true);
    s.setLastHealthCheckUtc("2026-12-25T19:00:00Z");

    const updated = useSystemStore.getState();
    expect(updated.connectionState).toBe("CONNECTED");
    expect(updated.accountMode).toBe("BACKTEST");
    expect(updated.backendOnline).toBe(true);
    expect(updated.mt5Status.online).toBe(true);
    expect(updated.llmStatus.label).toBe("NineRouter OK");
    expect(updated.emergencyPaused).toBe(true);
    expect(updated.sidebarCollapsed).toBe(true);
    expect(updated.mobileSidebarOpen).toBe(true);
    expect(updated.wizardOpen).toBe(true);
    expect(updated.lastHealthCheckUtc).toBe("2026-12-25T19:00:00Z");
  });

  it("couples lowPerformanceMode and officeCanvasEnabled safely", () => {
    const s = useSystemStore.getState();
    s.setLowPerformanceMode(true);
    expect(useSystemStore.getState().lowPerformanceMode).toBe(true);
    expect(useSystemStore.getState().officeCanvasEnabled).toBe(false);

    // Turning off via setLowPerformanceMode preserves explicit canvas state
    s.setLowPerformanceMode(false);
    expect(useSystemStore.getState().lowPerformanceMode).toBe(false);
    expect(useSystemStore.getState().officeCanvasEnabled).toBe(false);

    // toggleLowPerformanceMode switches canvas inversely
    s.toggleLowPerformanceMode();
    expect(useSystemStore.getState().lowPerformanceMode).toBe(true);
    expect(useSystemStore.getState().officeCanvasEnabled).toBe(false);
    s.toggleLowPerformanceMode();
    expect(useSystemStore.getState().lowPerformanceMode).toBe(false);
    expect(useSystemStore.getState().officeCanvasEnabled).toBe(true);
  });

  it("syncs trimmed apiToken into runtime storage and clears blank values", () => {
    const s = useSystemStore.getState();
    s.setApiToken("  secret-bearer-token  ");
    expect(useSystemStore.getState().apiToken).toBe("secret-bearer-token");
    expect(window.localStorage.getItem(API_TOKEN_STORAGE_KEY)).toBe("secret-bearer-token");
    expect(getApiToken()).toBe("secret-bearer-token");

    s.setApiToken("   ");
    expect(useSystemStore.getState().apiToken).toBeNull();
    expect(window.localStorage.getItem(API_TOKEN_STORAGE_KEY)).toBeNull();
  });

  it("prepends, deduplicates, caps at 120, and clears recentEvents", () => {
    const s = useSystemStore.getState();
    s.pushEvent(makeEvent({ event_id: "e1", sequence_number: 1 }));
    s.pushEvent(makeEvent({ event_id: "e1", sequence_number: 2 }));
    s.pushEvent(makeEvent({ event_id: "e2", sequence_number: 3 }));
    expect(useSystemStore.getState().recentEvents.map((e) => e.event_id)).toEqual(["e2", "e1"]);

    for (let i = 3; i <= 140; i += 1) {
      s.pushEvent(makeEvent({ event_id: `e${i}`, sequence_number: i + 1 }));
    }
    const events = useSystemStore.getState().recentEvents;
    expect(events).toHaveLength(120);
    expect(events[0]?.event_id).toBe("e140");
    expect(events[119]?.event_id).toBe("e21");

    s.clearEvents();
    expect(useSystemStore.getState().recentEvents).toEqual([]);
  });
});

describe("officeStore", () => {
  beforeEach(() => {
    useOfficeStore.getState().reset();
  });

  it("initializes 31 OFFLINE agent slots and resets cleanly", () => {
    const state = useOfficeStore.getState();
    const agents = Object.values(state.agentsById);
    expect(MAX_OFFICE_SLOTS).toBe(31);
    expect(agents).toHaveLength(31);
    expect(agents.every((a) => a.state === "OFFLINE")).toBe(true);
    expect(state.lastSequence).toBe(-1);
    expect(state.replayMode).toBe(false);
  });

  it("applies snapshots and enforces monotonic sequence ordering and event_id dedup", () => {
    const snapshot: OfficeSnapshot = {
      layout_id: "hq-v1",
      generated_at: "2026-12-25T18:00:00Z",
      connection_state: "CONNECTED",
      last_sequence: 10,
      agents: [
        {
          agent_id: "M00_ATLAS",
          state: "IDLE",
          room_id: "master_command",
          x: 640,
          y: 160,
          status_text: "Ready",
          last_event_seq: 10,
        },
        {
          agent_id: "C01_AEGIS",
          state: "RISK_REVIEW",
          room_id: "risk_management",
          x: 420,
          y: 420,
          status_text: "Reviewing",
          last_event_seq: 10,
        },
      ],
      active_meetings: [{ meeting_id: "mtg-1", participants: ["M00_ATLAS", "C01_AEGIS"] }],
    };

    const store = useOfficeStore.getState();
    store.applySnapshot(snapshot);
    expect(useOfficeStore.getState().lastSequence).toBe(10);
    expect(useOfficeStore.getState().layoutId).toBe("hq-v1");
    expect(useOfficeStore.getState().activeMeetings).toHaveLength(1);
    expect(useOfficeStore.getState().agentsById["M00_ATLAS"]?.state).toBe("IDLE");

    // Stale seq <= 10 must be rejected in live mode
    store.applyEvent(
      makeEvent({ event_id: "stale-9", agent_id: "M00_ATLAS", sequence_number: 9 })
    );
    store.applyEvent(
      makeEvent({ event_id: "stale-10", agent_id: "M00_ATLAS", sequence_number: 10 })
    );
    expect(useOfficeStore.getState().agentsById["M00_ATLAS"]?.state).toBe("IDLE");
    expect(useOfficeStore.getState().animationQueue).toHaveLength(0);

    // Newer seq advances state and queues animation
    store.applyEvent(
      makeEvent({
        event_id: "live-11",
        agent_id: "M00_ATLAS",
        event_type: "agent.task.started",
        sequence_number: 11,
        task_id: "task-11",
        payload: { message: "Running cycle" },
      })
    );
    expect(useOfficeStore.getState().lastSequence).toBe(11);
    expect(useOfficeStore.getState().agentsById["M00_ATLAS"]?.state).toBe("WORKING");
    expect(useOfficeStore.getState().agentsById["M00_ATLAS"]?.current_task_id).toBe("task-11");
    expect(useOfficeStore.getState().agentsById["M00_ATLAS"]?.status_text).toBe("Running cycle");
    expect(useOfficeStore.getState().animationQueue).toHaveLength(1);

    // Duplicate event_id suppressed even with higher sequence
    store.applyEvent(
      makeEvent({
        event_id: "live-11",
        agent_id: "M00_ATLAS",
        event_type: "agent.task.failed",
        sequence_number: 12,
      })
    );
    expect(useOfficeStore.getState().lastSequence).toBe(11);
    expect(useOfficeStore.getState().agentsById["M00_ATLAS"]?.state).toBe("WORKING");
    expect(useOfficeStore.getState().animationQueue).toHaveLength(1);

    // Dequeue & clear animations
    const item = store.dequeueAnimation();
    expect(item?.event_id).toBe("live-11");
    expect(useOfficeStore.getState().animationQueue).toHaveLength(0);

    for (let i = 0; i < 110; i += 1) {
      store.applyEvent(
        makeEvent({
          event_id: `burst-${i}`,
          agent_id: "M00_ATLAS",
          sequence_number: 20 + i,
        })
      );
    }
    expect(useOfficeStore.getState().animationQueue).toHaveLength(100);
    store.clearAnimations();
    expect(useOfficeStore.getState().animationQueue).toHaveLength(0);
  });

  it("flips active agents to OFFLINE on disconnect outside replay mode", () => {
    const store = useOfficeStore.getState();
    store.setConnectionState("CONNECTED");
    store.applyEvent(
      makeEvent({
        event_id: "active-1",
        agent_id: "atlas",
        event_type: "order.submitted",
        sequence_number: 1,
      })
    );
    store.applyEvent(
      makeEvent({
        event_id: "err-2",
        agent_id: "slot-02",
        event_type: "agent.task.failed",
        sequence_number: 2,
      })
    );
    expect(useOfficeStore.getState().agentsById["atlas"]?.state).toBe("EXECUTING");
    expect(useOfficeStore.getState().agentsById["slot-02"]?.state).toBe("ERROR");

    store.setConnectionState("DISCONNECTED");
    expect(useOfficeStore.getState().connectionState).toBe("DISCONNECTED");
    expect(useOfficeStore.getState().agentsById["atlas"]?.state).toBe("OFFLINE");
    expect(useOfficeStore.getState().agentsById["atlas"]?.lastKnownState).toBe("EXECUTING");
    expect(useOfficeStore.getState().agentsById["atlas"]?.status_text).toBe("Disconnected");
    // Terminal ERROR state is preserved honestly
    expect(useOfficeStore.getState().agentsById["slot-02"]?.state).toBe("ERROR");
  });

  it("supports replay mode toggle, clamped speed, out-of-order replay frames, and preserves state on disconnect", () => {
    const store = useOfficeStore.getState();
    store.applyEvent(
      makeEvent({
        event_id: "seq-50",
        agent_id: "atlas",
        event_type: "agent.task.progress",
        sequence_number: 50,
      })
    );
    expect(useOfficeStore.getState().lastSequence).toBe(50);

    store.setReplayMode(true);
    store.setReplaySpeed(99);
    expect(useOfficeStore.getState().replaySpeed).toBe(8);
    store.setReplaySpeed(0.01);
    expect(useOfficeStore.getState().replaySpeed).toBe(0.25);
    store.setReplayPaused(true);
    expect(useOfficeStore.getState().replayPaused).toBe(true);

    // Replay mode accepts historical sequence <= lastSequence
    store.applyEvent(
      makeEvent({
        event_id: "replay-10",
        agent_id: "atlas",
        event_type: "risk.approved",
        sequence_number: 10,
      })
    );
    expect(useOfficeStore.getState().agentsById["atlas"]?.state).toBe("RISK_REVIEW");

    // Disconnect while in replay mode does not clobber playback state
    store.setConnectionState("DISCONNECTED");
    expect(useOfficeStore.getState().agentsById["atlas"]?.state).toBe("RISK_REVIEW");

    store.reset();
    expect(useOfficeStore.getState().replayMode).toBe(false);
    expect(useOfficeStore.getState().replaySpeed).toBe(1);
    expect(useOfficeStore.getState().replayPaused).toBe(false);
    expect(useOfficeStore.getState().lastSequence).toBe(-1);
  });
});

describe("api.ts", () => {
  const originalFetch = globalThis.fetch;

  beforeEach(() => {
    window.localStorage.clear();
    setRuntimeApiToken(null);
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
    vi.restoreAllMocks();
  });

  it("constructs ApiError with default and explicit codes", () => {
    const errDefault = new ApiError({
      message: "Unauthorized",
      status: 401,
      url: "http://127.0.0.1:8000/api/v1/accounts/mode",
    });
    expect(errDefault).toBeInstanceOf(Error);
    expect(errDefault.name).toBe("ApiError");
    expect(errDefault.status).toBe(401);
    expect(errDefault.code).toBe("HTTP_401");

    const errCustom = new ApiError({
      message: "Locked",
      status: 403,
      code: "MODE_LOCKED",
      url: "http://127.0.0.1:8000/api/v1/accounts/mode",
      details: { mode: "CENT" },
    });
    expect(errCustom.code).toBe("MODE_LOCKED");
    expect(errCustom.details).toEqual({ mode: "CENT" });
  });

  it("builds URLs cleanly, skips empty query params, and injects Bearer token headers", async () => {
    const fetchMock = vi.fn().mockImplementation(() =>
      Promise.resolve(
        new Response(JSON.stringify({ ok: true }), {
          status: 200,
          headers: { "content-type": "application/json" },
        })
      )
    );
    globalThis.fetch = fetchMock as typeof fetch;

    setRuntimeApiToken("unit-test-token");
    await apiRequest("market/candles", {
      query: {
        symbol: "EURUSD",
        timeframe: "M15",
        limit: 200,
        start_utc: undefined,
        end_utc: null,
        empty: "",
      },
    });

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [calledUrl, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    const parsed = new URL(calledUrl);
    expect(`${parsed.origin}${parsed.pathname}`).toBe(
      `${DEFAULT_API_BASE_URL.replace(/\/+$/, "")}/market/candles`
    );
    expect(parsed.searchParams.get("symbol")).toBe("EURUSD");
    expect(parsed.searchParams.get("timeframe")).toBe("M15");
    expect(parsed.searchParams.get("limit")).toBe("200");
    expect(parsed.searchParams.has("start_utc")).toBe(false);
    expect(parsed.searchParams.has("end_utc")).toBe(false);
    expect(parsed.searchParams.has("empty")).toBe(false);

    const headers = init.headers as Headers;
    expect(headers.get("Accept")).toBe("application/json");
    expect(headers.get("Content-Type")).toBeNull();
    expect(headers.get("Authorization")).toBe("Bearer unit-test-token");

    // Explicit token override & JSON body header
    await apiRequest("/accounts/mode", {
      method: "POST",
      body: { mode: "BACKTEST" },
      token: "override-token",
    });
    const [, postInit] = fetchMock.mock.calls[1] as [string, RequestInit];
    const postHeaders = postInit.headers as Headers;
    expect(postHeaders.get("Content-Type")).toBe("application/json");
    expect(postHeaders.get("Authorization")).toBe("Bearer override-token");
    expect(postInit.body).toBe(JSON.stringify({ mode: "BACKTEST" }));

    // Explicit token: null omits Authorization header even if stored
    await apiRequest("/health", { token: null });
    const [, noAuthInit] = fetchMock.mock.calls[2] as [string, RequestInit];
    expect((noAuthInit.headers as Headers).get("Authorization")).toBeNull();
  });

  it("reads token from localStorage when in-memory token is unset", () => {
    window.localStorage.setItem(API_TOKEN_STORAGE_KEY, "  stored-tok  ");
    expect(getApiToken()).toBe("stored-tok");
  });

  it("maps HTTP JSON errors, plain text errors, timeouts, and network errors to ApiError", async () => {
    globalThis.fetch = vi.fn().mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: "Risk gate bypass", code: "RISK_GATE_BYPASS" }), {
        status: 422,
        headers: { "content-type": "application/json" },
      })
    ) as typeof fetch;

    await expect(apiRequest("/workflows/validate", { method: "POST", body: {} })).rejects.toMatchObject({
      name: "ApiError",
      status: 422,
      code: "RISK_GATE_BYPASS",
      message: "Risk gate bypass",
    });

    globalThis.fetch = vi.fn().mockResolvedValueOnce(
      new Response("Service unavailable", {
        status: 503,
        headers: { "content-type": "text/plain" },
      })
    ) as typeof fetch;

    await expect(apiRequest("/health")).rejects.toMatchObject({
      name: "ApiError",
      status: 503,
      code: "HTTP_503",
      message: "Service unavailable",
    });

    globalThis.fetch = vi.fn().mockRejectedValueOnce(
      new DOMException("The operation was aborted.", "AbortError")
    ) as typeof fetch;

    await expect(apiRequest("/health", { timeoutMs: 25 })).rejects.toMatchObject({
      name: "ApiError",
      status: 408,
      code: "TIMEOUT",
    });

    globalThis.fetch = vi.fn().mockRejectedValueOnce(new TypeError("Failed to fetch")) as typeof fetch;

    await expect(apiRequest("/health")).rejects.toMatchObject({
      name: "ApiError",
      status: 0,
      code: "NETWORK_ERROR",
      message: "Failed to fetch",
    });
  });

  it("exposes domain helpers hitting expected paths", async () => {
    const fetchMock = vi.fn().mockImplementation(() =>
      Promise.resolve(
        new Response(JSON.stringify({}), {
          status: 200,
          headers: { "content-type": "application/json" },
        })
      )
    );
    globalThis.fetch = fetchMock as typeof fetch;

    await api.health.events(25);
    await api.llm.config();
    await api.backtest.run({ symbol: "EURUSD" });
    await api.office.replay({ from_seq: 5, limit: 10 });

    const urls = fetchMock.mock.calls.map((c) => c[0] as string);
    expect(urls[0]).toContain("/health/events?limit=25");
    expect(urls[1]).toContain("/llm/config");
    expect(urls[2]).toContain("/backtest/run");
    expect(urls[3]).toContain("/office/replay?from_seq=5&limit=10");
  });
});

describe("ws.ts", () => {
  const originalWebSocket = globalThis.WebSocket;
  const originalApiUrl = process.env.NEXT_PUBLIC_API_URL;
  const originalWsUrl = process.env.NEXT_PUBLIC_WS_URL;

  beforeEach(() => {
    MockWebSocket.instances = [];
    window.localStorage.clear();
    vi.useFakeTimers();
    vi.spyOn(Math, "random").mockReturnValue(0);
    globalThis.WebSocket = MockWebSocket as unknown as typeof WebSocket;
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    globalThis.WebSocket = originalWebSocket;
    if (originalApiUrl === undefined) delete process.env.NEXT_PUBLIC_API_URL;
    else process.env.NEXT_PUBLIC_API_URL = originalApiUrl;
    if (originalWsUrl === undefined) delete process.env.NEXT_PUBLIC_WS_URL;
    else process.env.NEXT_PUBLIC_WS_URL = originalWsUrl;
  });

  it("derives ws/wss URLs from NEXT_PUBLIC_API_URL or honors explicit NEXT_PUBLIC_WS_URL", () => {
    delete process.env.NEXT_PUBLIC_WS_URL;
    process.env.NEXT_PUBLIC_API_URL = "http://127.0.0.1:8000/api/v1/";
    expect(deriveDefaultWsUrl()).toBe("ws://127.0.0.1:8000/api/v1/ws/events");

    process.env.NEXT_PUBLIC_API_URL = "https://nexus.local/api/v1";
    expect(deriveDefaultWsUrl()).toBe("wss://nexus.local/api/v1/ws/events");

    process.env.NEXT_PUBLIC_WS_URL = "ws://127.0.0.1:9000/custom";
    expect(deriveDefaultWsUrl()).toBe("ws://127.0.0.1:9000/custom");
  });

  it("deduplicates event IDs, drops stale sequences, detects gaps, and handles ping/pong/ack/snapshot frames", () => {
    const onEvent = vi.fn();
    const onSequenceGap = vi.fn();
    const onSnapshot = vi.fn();
    const onError = vi.fn();
    const onStateChange = vi.fn();

    const client = new NexusWebSocketClient({
      url: "ws://127.0.0.1:8000/api/v1/ws/events",
      getToken: () => "ws-tok",
      onEvent,
      onSequenceGap,
      onSnapshot,
      onError,
      onStateChange,
    });

    client.connect();
    const ws = MockWebSocket.instances[0]!;
    expect(ws.url).toBe("ws://127.0.0.1:8000/api/v1/ws/events?token=ws-tok");
    expect(client.getConnectionState()).toBe("CONNECTING");

    ws.simulateOpen();
    expect(client.getConnectionState()).toBe("CONNECTED");
    expect(onStateChange).toHaveBeenLastCalledWith("CONNECTED");

    // Server ping -> client replies pong
    ws.simulateMessage({ type: "ping" });
    expect(ws.sent).toHaveLength(1);
    expect(JSON.parse(ws.sent[0]!).type).toBe("pong");

    // pong and ack frames ignored cleanly
    ws.simulateMessage({ type: "pong" });
    ws.simulateMessage({ type: "ack" });
    expect(onEvent).not.toHaveBeenCalled();
    expect(onError).not.toHaveBeenCalled();

    // Snapshot frame routed to onSnapshot
    ws.simulateMessage({ type: "snapshot", data: { last_sequence: 1 } });
    expect(onSnapshot).toHaveBeenCalledWith({ last_sequence: 1 });

    // Direct event envelope
    ws.simulateMessage(makeEvent({ event_id: "evt-1", sequence_number: 1 }));
    // Duplicate event_id suppressed
    ws.simulateMessage(makeEvent({ event_id: "evt-1", sequence_number: 2 }));
    // Out-of-order stale frame dropped
    ws.simulateMessage(makeEvent({ event_id: "evt-stale", sequence_number: 1 }));
    // Sequence gap (1 -> 4) fires onSequenceGap(2, 4) and still delivers wrapped event
    ws.simulateMessage({ event: makeEvent({ event_id: "evt-4", sequence_number: 4 }) });

    expect(onEvent).toHaveBeenCalledTimes(2);
    expect(onEvent.mock.calls[0]?.[0].event_id).toBe("evt-1");
    expect(onEvent.mock.calls[1]?.[0].event_id).toBe("evt-4");
    expect(onSequenceGap).toHaveBeenCalledWith(2, 4);
    expect(client.getLastSequence()).toBe(4);

    // Invalid JSON and invalid schema report errors without throwing
    ws.simulateMessage("{not-json");
    ws.simulateMessage({ event_id: "bad-only" });
    expect(onError).toHaveBeenCalledTimes(2);

    client.disconnect();
    expect(client.getConnectionState()).toBe("DISCONNECTED");
  });

  it("uses default heartbeat (20000ms) and exponential reconnect backoff (1000ms..30000ms)", () => {
    const client = new NexusWebSocketClient({
      url: "ws://127.0.0.1:8000/api/v1/ws/events",
    });

    client.connect();
    const first = MockWebSocket.instances[0]!;
    first.simulateOpen();

    // Heartbeat fires at 20,000ms default interval
    vi.advanceTimersByTime(19_999);
    expect(first.sent).toHaveLength(0);
    vi.advanceTimersByTime(1);
    expect(first.sent).toHaveLength(1);
    expect(JSON.parse(first.sent[0]!).type).toBe("ping");

    // Verify exponential reconnect backoff sequence: 1s, 2s, 4s, 8s, 16s, 30s (capped)
    const expectedDelays = [1_000, 2_000, 4_000, 8_000, 16_000, 30_000, 30_000];
    expectedDelays.forEach((delayMs, idx) => {
      const current = MockWebSocket.instances[idx]!;
      current.simulateClose();
      expect(client.getConnectionState()).toBe("DISCONNECTED");
      vi.advanceTimersByTime(delayMs - 1);
      expect(MockWebSocket.instances).toHaveLength(idx + 1);
      vi.advanceTimersByTime(1);
      expect(MockWebSocket.instances).toHaveLength(idx + 2);
    });

    // Opening resets backoff counter back to 1000ms
    const latest = MockWebSocket.instances[MockWebSocket.instances.length - 1]!;
    latest.simulateOpen();
    const countBeforeDrop = MockWebSocket.instances.length;
    latest.simulateClose();
    vi.advanceTimersByTime(999);
    expect(MockWebSocket.instances).toHaveLength(countBeforeDrop);
    vi.advanceTimersByTime(1);
    expect(MockWebSocket.instances).toHaveLength(countBeforeDrop + 1);

    // Manual disconnect stops heartbeat and never reconnects
    client.disconnect();
    vi.advanceTimersByTime(60_000);
    expect(MockWebSocket.instances).toHaveLength(countBeforeDrop + 1);
  });
});

describe("nav.ts", () => {
  const EXPECTED_ROUTES = [
    "/",
    "/terminal",
    "/scanner/market",
    "/scanner/ict-smc",
    "/office",
    "/command",
    "/agents/studio",
    "/agents/inspector",
    "/agents/comms",
    "/agents/tasks",
    "/workflows",
    "/strategies",
    "/backtesting",
    "/optimization",
    "/ml",
    "/calendar",
    "/intelligence",
    "/risk",
    "/accounts",
    "/positions",
    "/journal",
    "/analytics",
    "/emergency",
    "/llm",
    "/health",
    "/qa",
    "/notifications",
    "/settings",
  ];

  it("contains all 28 unique application routes across 5 groups", () => {
    expect(NAV_GROUPS).toHaveLength(5);
    expect(ALL_NAV_ITEMS).toHaveLength(28);

    const hrefs = ALL_NAV_ITEMS.map((item) => item.href);
    const ids = ALL_NAV_ITEMS.map((item) => item.id);
    expect(new Set(hrefs).size).toBe(28);
    expect(new Set(ids).size).toBe(28);
    expect(new Set(hrefs)).toEqual(new Set(EXPECTED_ROUTES));
  });

  it("resolves exact paths, root, nested routes, and unknown routes cleanly", () => {
    expect(findNavItemByPath("/")?.href).toBe("/");
    expect(findNavItemByPath("/terminal")?.href).toBe("/terminal");
    expect(findNavItemByPath("/office")?.href).toBe("/office");
    expect(findNavItemByPath("/agents/studio/detail")?.href).toBe("/agents/studio");
    expect(findNavItemByPath("/unknown/route")).toBeUndefined();
  });
});

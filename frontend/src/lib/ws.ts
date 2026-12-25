import {
  type ConnectionState,
  type EventEnvelope,
  EventEnvelopeSchema,
} from "./types";

export interface NexusWebSocketOptions {
  /** Full WebSocket URL. Defaults to deriving ws://.../ws/events from NEXT_PUBLIC_API_URL. */
  url?: string;
  /** Token getter for optional query/subprotocol auth. */
  getToken?: () => string | null;
  /** Called whenever connection state transitions. Strictly reports DISCONNECTED on drop. */
  onStateChange?: (state: ConnectionState) => void;
  /** Called for each validated, deduplicated EventEnvelope. */
  onEvent?: (event: EventEnvelope) => void;
  /** Called when an inbound event jumps sequence numbers (gap > 1). Consumer should re-fetch snapshot. */
  onSequenceGap?: (expectedSeq: number, receivedSeq: number) => void;
  /** Called when a full snapshot frame arrives over WS. */
  onSnapshot?: (snapshot: Record<string, unknown>) => void;
  /** Called on parse or transport errors (never throws). */
  onError?: (error: unknown) => void;
  /** Heartbeat ping interval in milliseconds (default: 20000ms). */
  heartbeatIntervalMs?: number;
  /** Base reconnect backoff in milliseconds (default: 1000ms). */
  initialBackoffMs?: number;
  /** Maximum reconnect backoff in milliseconds (default: 30000ms). */
  maxBackoffMs?: number;
  /** Bounded deduplication ring size (default: 2000 event IDs). */
  maxSeenEvents?: number;
}

export function deriveDefaultWsUrl(): string {
  const explicit = process.env.NEXT_PUBLIC_WS_URL;
  if (explicit && explicit.trim().length > 0) {
    return explicit.trim();
  }
  const apiBase =
    process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000/api/v1";
  try {
    const parsed = new URL(apiBase);
    parsed.protocol = parsed.protocol === "https:" ? "wss:" : "ws:";
    const cleanPath = parsed.pathname.replace(/\/+$/, "");
    parsed.pathname = `${cleanPath}/ws/events`;
    parsed.search = "";
    return parsed.toString();
  } catch {
    return "ws://127.0.0.1:8000/api/v1/ws/events";
  }
}

export class NexusWebSocketClient {
  private readonly url: string;
  private readonly options: Required<
    Pick<
      NexusWebSocketOptions,
      | "heartbeatIntervalMs"
      | "initialBackoffMs"
      | "maxBackoffMs"
      | "maxSeenEvents"
    >
  > &
    NexusWebSocketOptions;

  private socket: WebSocket | null = null;
  private state: ConnectionState = "DISCONNECTED";
  private manualClose = false;
  private reconnectAttempt = 0;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private heartbeatTimer: ReturnType<typeof setInterval> | null = null;

  private lastSequence = -1;
  private seenIds = new Set<string>();
  private seenOrder: string[] = [];

  constructor(options: NexusWebSocketOptions = {}) {
    this.url = options.url ?? deriveDefaultWsUrl();
    this.options = {
      ...options,
      heartbeatIntervalMs: options.heartbeatIntervalMs ?? 20_000,
      initialBackoffMs: options.initialBackoffMs ?? 1_000,
      maxBackoffMs: options.maxBackoffMs ?? 30_000,
      maxSeenEvents: options.maxSeenEvents ?? 2_000,
    };
  }

  public getConnectionState(): ConnectionState {
    return this.state;
  }

  public getLastSequence(): number {
    return this.lastSequence;
  }

  /**
   * Synchronize sequence watermark after loading an authoritative REST snapshot.
   */
  public setLastSequence(seq: number): void {
    if (Number.isInteger(seq) && seq >= this.lastSequence) {
      this.lastSequence = seq;
    }
  }

  public resetTracking(): void {
    this.lastSequence = -1;
    this.seenIds.clear();
    this.seenOrder = [];
  }

  public connect(): void {
    if (typeof window === "undefined" || typeof WebSocket === "undefined") {
      this.setState("DISCONNECTED");
      return;
    }
    if (
      this.socket &&
      (this.socket.readyState === WebSocket.OPEN ||
        this.socket.readyState === WebSocket.CONNECTING)
    ) {
      return;
    }

    this.manualClose = false;
    this.clearReconnectTimer();
    this.setState("CONNECTING");

    const targetUrl = this.buildAuthenticatedUrl();
    try {
      const ws = new WebSocket(targetUrl);
      this.socket = ws;

      ws.onopen = () => {
        if (this.socket !== ws) return;
        this.reconnectAttempt = 0;
        this.setState("CONNECTED");
        this.startHeartbeat();
      };

      ws.onmessage = (message: MessageEvent<unknown>) => {
        if (this.socket !== ws) return;
        this.handleRawMessage(message.data);
      };

      ws.onerror = (event) => {
        if (this.socket !== ws) return;
        this.options.onError?.(event);
      };

      ws.onclose = () => {
        if (this.socket !== ws) return;
        this.stopHeartbeat();
        this.socket = null;
        this.setState("DISCONNECTED");
        if (!this.manualClose) {
          this.scheduleReconnect();
        }
      };
    } catch (error) {
      this.options.onError?.(error);
      this.setState("DISCONNECTED");
      if (!this.manualClose) {
        this.scheduleReconnect();
      }
    }
  }

  public disconnect(): void {
    this.manualClose = true;
    this.clearReconnectTimer();
    this.stopHeartbeat();
    if (this.socket) {
      const current = this.socket;
      this.socket = null;
      try {
        current.close(1000, "client_disconnect");
      } catch {
        // Ignore close errors on already-terminated sockets
      }
    }
    this.setState("DISCONNECTED");
  }

  public send(payload: Record<string, unknown>): boolean {
    if (!this.socket || this.socket.readyState !== WebSocket.OPEN) {
      return false;
    }
    try {
      this.socket.send(JSON.stringify(payload));
      return true;
    } catch (error) {
      this.options.onError?.(error);
      return false;
    }
  }

  private buildAuthenticatedUrl(): string {
    const token =
      this.options.getToken?.() ??
      (typeof window !== "undefined"
        ? window.localStorage.getItem("nexus_api_token")
        : null) ??
      process.env.NEXT_PUBLIC_API_TOKEN ??
      null;
    if (!token || token.trim().length === 0) {
      return this.url;
    }
    try {
      const parsed = new URL(this.url);
      parsed.searchParams.set("token", token.trim());
      return parsed.toString();
    } catch {
      return this.url;
    }
  }

  private handleRawMessage(raw: unknown): void {
    if (typeof raw !== "string") return;
    let parsed: unknown;
    try {
      parsed = JSON.parse(raw);
    } catch (error) {
      this.options.onError?.(error);
      return;
    }

    if (!parsed || typeof parsed !== "object") return;
    const record = parsed as Record<string, unknown>;

    // Heartbeat / control frames
    if (record.type === "pong" || record.type === "ping" || record.type === "ack") {
      if (record.type === "ping") {
        this.send({ type: "pong", timestamp_utc: new Date().toISOString() });
      }
      return;
    }

    // Optional full snapshot envelope over WS
    if (record.type === "snapshot" && record.data && typeof record.data === "object") {
      this.options.onSnapshot?.(record.data as Record<string, unknown>);
      return;
    }

    // Standard EventEnvelope (either direct or wrapped under `event`)
    const candidate =
      record.event && typeof record.event === "object" ? record.event : record;
    const result = EventEnvelopeSchema.safeParse(candidate);
    if (!result.success) {
      this.options.onError?.(result.error);
      return;
    }

    const evt = result.data;
    if (this.seenIds.has(evt.event_id)) {
      return;
    }
    this.recordSeen(evt.event_id);

    // Monotonic sequence tracking & gap detection
    if (this.lastSequence >= 0 && evt.sequence_number > this.lastSequence + 1) {
      this.options.onSequenceGap?.(this.lastSequence + 1, evt.sequence_number);
    }
    if (evt.sequence_number <= this.lastSequence) {
      // Out-of-order stale frame after a newer event; still drop to keep store monotonic
      return;
    }
    this.lastSequence = evt.sequence_number;
    this.options.onEvent?.(evt);
  }

  private recordSeen(eventId: string): void {
    this.seenIds.add(eventId);
    this.seenOrder.push(eventId);
    if (this.seenOrder.length > this.options.maxSeenEvents) {
      const oldest = this.seenOrder.shift();
      if (oldest !== undefined) {
        this.seenIds.delete(oldest);
      }
    }
  }

  private startHeartbeat(): void {
    this.stopHeartbeat();
    this.heartbeatTimer = setInterval(() => {
      this.send({ type: "ping", timestamp_utc: new Date().toISOString() });
    }, this.options.heartbeatIntervalMs);
  }

  private stopHeartbeat(): void {
    if (this.heartbeatTimer !== null) {
      clearInterval(this.heartbeatTimer);
      this.heartbeatTimer = null;
    }
  }

  private scheduleReconnect(): void {
    this.clearReconnectTimer();
    const exp = Math.min(
      this.options.maxBackoffMs,
      this.options.initialBackoffMs * 2 ** this.reconnectAttempt
    );
    const jitter = Math.floor(Math.random() * Math.min(500, exp * 0.25));
    this.reconnectAttempt += 1;
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      if (!this.manualClose) {
        this.connect();
      }
    }, exp + jitter);
  }

  private clearReconnectTimer(): void {
    if (this.reconnectTimer !== null) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
  }

  private setState(next: ConnectionState): void {
    if (this.state === next) return;
    this.state = next;
    this.options.onStateChange?.(next);
  }
}

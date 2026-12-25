"use client";

import { create } from "zustand";
import {
  type AgentState,
  AgentStateSchema,
  type ConnectionState,
  type Division,
  type EventEnvelope,
  type OfficeAgentStatus,
  type OfficeSnapshot,
} from "@/lib/types";

export const MAX_OFFICE_SLOTS = 31; // ATLAS orchestrator + 30 logical runtime agents
const MAX_SEEN_EVENT_IDS = 2_000;
const MAX_ANIMATION_QUEUE = 100;

export interface OfficeAgentRecord extends OfficeAgentStatus {
  codename: string;
  display_name: string;
  division: Division;
  role: string;
  model_id?: string | null;
  is_orchestrator?: boolean;
  is_mandatory_gate?: boolean;
  lastKnownState: AgentState;
}

export interface OfficeAnimationItem {
  id: string;
  event_id: string;
  event_type: EventEnvelope["event_type"];
  agent_id: string | null;
  target_agent_id?: string | null;
  label: string;
  timestamp_utc: string;
  payload?: Record<string, unknown>;
}

const DEFAULT_SLOT_IDS: ReadonlyArray<{
  agent_id: string;
  codename: string;
  division: Division;
  role: string;
  room_id: string;
  x: number;
  y: number;
  is_orchestrator?: boolean;
  is_mandatory_gate?: boolean;
}> = [
  { agent_id: "atlas", codename: "ATLAS", division: "COMMAND", role: "Chief Orchestrator", room_id: "command", x: 960, y: 180, is_orchestrator: true },
  { agent_id: "slot-02", codename: "SCOUT", division: "MARKET_INTELLIGENCE", role: "Market Data & Scanner", room_id: "market_intelligence", x: 180, y: 200 },
  { agent_id: "slot-03", codename: "PULSE", division: "MARKET_INTELLIGENCE", role: "Volatility & Session", room_id: "market_intelligence", x: 260, y: 200 },
  { agent_id: "slot-04", codename: "CHRONOS", division: "MARKET_INTELLIGENCE", role: "Economic Calendar", room_id: "market_intelligence", x: 340, y: 200 },
  { agent_id: "slot-05", codename: "SENTINEL", division: "MARKET_INTELLIGENCE", role: "News & Sentiment", room_id: "market_intelligence", x: 180, y: 280 },
  { agent_id: "slot-06", codename: "COMPASS", division: "MARKET_INTELLIGENCE", role: "Macro Context", room_id: "market_intelligence", x: 260, y: 280 },
  { agent_id: "slot-07", codename: "REGIME", division: "MARKET_INTELLIGENCE", role: "Market Regime", room_id: "market_intelligence", x: 340, y: 280 },
  { agent_id: "slot-08", codename: "VECTOR", division: "STRATEGY_QUANT", role: "Trend & Momentum", room_id: "strategy_quant", x: 180, y: 520 },
  { agent_id: "slot-09", codename: "GHOST", division: "STRATEGY_QUANT", role: "ICT/SMC Structure", room_id: "strategy_quant", x: 260, y: 520 },
  { agent_id: "slot-10", codename: "PHANTOM", division: "STRATEGY_QUANT", role: "Liquidity & FVG", room_id: "strategy_quant", x: 340, y: 520 },
  { agent_id: "slot-11", codename: "FUSION", division: "STRATEGY_QUANT", role: "Signal Synthesis", room_id: "strategy_quant", x: 420, y: 520 },
  { agent_id: "slot-12", codename: "SIGMA", division: "STRATEGY_QUANT", role: "Statistical Arbitrage", room_id: "strategy_quant", x: 180, y: 600 },
  { agent_id: "slot-13", codename: "ORACLE", division: "STRATEGY_QUANT", role: "ML Prediction", room_id: "strategy_quant", x: 260, y: 600 },
  { agent_id: "slot-14", codename: "BACKLAB", division: "STRATEGY_QUANT", role: "Backtest Engine", room_id: "strategy_quant", x: 340, y: 600 },
  { agent_id: "slot-15", codename: "TUNER", division: "STRATEGY_QUANT", role: "Walk-Forward Optimizer", room_id: "strategy_quant", x: 420, y: 600 },
  { agent_id: "slot-16", codename: "FORGE", division: "STRATEGY_QUANT", role: "Strategy Builder", room_id: "strategy_quant", x: 300, y: 680 },
  { agent_id: "slot-17", codename: "AEGIS", division: "RISK_MANAGEMENT", role: "Mandatory Risk Gate", room_id: "risk_management", x: 820, y: 520, is_mandatory_gate: true },
  { agent_id: "slot-18", codename: "SHIELD", division: "RISK_MANAGEMENT", role: "Drawdown Monitor", room_id: "risk_management", x: 920, y: 520 },
  { agent_id: "slot-19", codename: "VAULT", division: "RISK_MANAGEMENT", role: "Capital Preservation", room_id: "risk_management", x: 1020, y: 520 },
  { agent_id: "slot-20", codename: "WARDEN", division: "RISK_MANAGEMENT", role: "Exposure & Correlation", room_id: "risk_management", x: 870, y: 600 },
  { agent_id: "slot-21", codename: "JUDGE", division: "RISK_MANAGEMENT", role: "Policy Compliance", room_id: "risk_management", x: 970, y: 600 },
  { agent_id: "slot-22", codename: "STRIKE", division: "EXECUTION_MONITORING", role: "Order Execution", room_id: "execution_monitoring", x: 1400, y: 220 },
  { agent_id: "slot-23", codename: "RADAR", division: "EXECUTION_MONITORING", role: "Position Monitoring", room_id: "execution_monitoring", x: 1500, y: 220 },
  { agent_id: "slot-24", codename: "GUARD", division: "EXECUTION_MONITORING", role: "SL/TP Protection", room_id: "execution_monitoring", x: 1600, y: 220 },
  { agent_id: "slot-25", codename: "BRIDGE", division: "EXECUTION_MONITORING", role: "Broker Adapter", room_id: "execution_monitoring", x: 1450, y: 300 },
  { agent_id: "slot-26", codename: "ROUTER", division: "EXECUTION_MONITORING", role: "Execution Routing", room_id: "execution_monitoring", x: 1550, y: 300 },
  { agent_id: "slot-27", codename: "SCRIBE", division: "EVALUATION_QA", role: "Trading Journal", room_id: "evaluation_qa", x: 1400, y: 560 },
  { agent_id: "slot-28", codename: "METRIC", division: "EVALUATION_QA", role: "Performance Analytics", room_id: "evaluation_qa", x: 1500, y: 560 },
  { agent_id: "slot-29", codename: "AUDITOR", division: "EVALUATION_QA", role: "Audit & Integrity", room_id: "evaluation_qa", x: 1600, y: 560 },
  { agent_id: "slot-30", codename: "INSPECTOR", division: "EVALUATION_QA", role: "QA Verification", room_id: "evaluation_qa", x: 1450, y: 640 },
  { agent_id: "slot-31", codename: "DRIFT", division: "EVALUATION_QA", role: "Model Drift Monitor", room_id: "evaluation_qa", x: 1550, y: 640 },
];

function createInitialAgentsMap(): Record<string, OfficeAgentRecord> {
  const map: Record<string, OfficeAgentRecord> = {};
  for (const slot of DEFAULT_SLOT_IDS) {
    map[slot.agent_id] = {
      agent_id: slot.agent_id,
      codename: slot.codename,
      display_name: slot.codename,
      division: slot.division,
      role: slot.role,
      state: "OFFLINE",
      lastKnownState: "OFFLINE",
      room_id: slot.room_id,
      x: slot.x,
      y: slot.y,
      status_text: "Offline",
      last_event_seq: 0,
      is_orchestrator: slot.is_orchestrator ?? false,
      is_mandatory_gate: slot.is_mandatory_gate ?? false,
    };
  }
  return map;
}

const ACTIVE_STATES = new Set<AgentState>([
  "IDLE",
  "QUEUED",
  "ASSIGNED",
  "THINKING",
  "FETCHING_DATA",
  "ANALYZING",
  "WORKING",
  "COMMUNICATING",
  "WAITING",
  "RISK_REVIEW",
  "EXECUTING",
  "MONITORING",
  "BACKTESTING",
  "TRAINING",
]);

function inferStateFromEvent(event: EventEnvelope): AgentState | null {
  const payloadState = event.payload.state ?? event.payload.new_state;
  if (typeof payloadState === "string") {
    const parsed = AgentStateSchema.safeParse(payloadState);
    if (parsed.success) return parsed.data;
  }

  switch (event.event_type) {
    case "agent.registered":
    case "agent.heartbeat":
      return "IDLE";
    case "agent.task.queued":
      return "QUEUED";
    case "agent.task.assigned":
      return "ASSIGNED";
    case "agent.task.started":
      return "WORKING";
    case "agent.task.progress":
      return "ANALYZING";
    case "agent.task.completed":
      return "COMPLETED";
    case "agent.task.failed":
      return "ERROR";
    case "agent.message.sent":
      return "COMMUNICATING";
    case "risk.approved":
    case "risk.rejected":
      return "RISK_REVIEW";
    case "order.submitted":
    case "order.filled":
    case "order.rejected":
      return "EXECUTING";
    case "position.opened":
    case "position.updated":
    case "protection.verified":
      return "MONITORING";
    case "protection.failed":
      return "ERROR";
    case "backtest.started":
      return "BACKTESTING";
    case "backtest.completed":
      return "COMPLETED";
    case "model.training.started":
      return "TRAINING";
    case "model.training.completed":
      return "COMPLETED";
    case "system.degraded":
      return "DEGRADED";
    case "system.recovered":
      return "IDLE";
    default:
      return null;
  }
}

function recordBoundedSeen(
  existingSet: Set<string>,
  existingOrder: string[],
  eventId: string
): { seenEventIds: Set<string>; seenOrder: string[] } {
  const nextSet = new Set(existingSet);
  const nextOrder = existingOrder.slice();
  nextSet.add(eventId);
  nextOrder.push(eventId);
  while (nextOrder.length > MAX_SEEN_EVENT_IDS) {
    const dropped = nextOrder.shift();
    if (dropped !== undefined) {
      nextSet.delete(dropped);
    }
  }
  return { seenEventIds: nextSet, seenOrder: nextOrder };
}

export interface OfficeStoreState {
  agentsById: Record<string, OfficeAgentRecord>;
  lastSequence: number;
  seenEventIds: Set<string>;
  seenOrder: string[];
  animationQueue: OfficeAnimationItem[];
  selectedAgentId: string | null;
  selectedRoomId: string | null;
  divisionFilter: Division | "ALL";
  replayMode: boolean;
  replaySpeed: number;
  replayPaused: boolean;
  activeMeetings: Array<Record<string, unknown>>;
  connectionState: ConnectionState;
  lastSnapshotAtUtc: string | null;
  layoutId: string | null;

  setConnectionState: (state: ConnectionState) => void;
  setSelectedAgentId: (agentId: string | null) => void;
  setSelectedRoomId: (roomId: string | null) => void;
  setDivisionFilter: (division: Division | "ALL") => void;
  setReplayMode: (enabled: boolean) => void;
  setReplaySpeed: (speed: number) => void;
  setReplayPaused: (paused: boolean) => void;
  dequeueAnimation: () => OfficeAnimationItem | undefined;
  clearAnimations: () => void;
  applySnapshot: (snapshot: OfficeSnapshot) => void;
  applyEvent: (event: EventEnvelope) => void;
  reset: () => void;
}

export const useOfficeStore = create<OfficeStoreState>((set, get) => ({
  agentsById: createInitialAgentsMap(),
  lastSequence: -1,
  seenEventIds: new Set<string>(),
  seenOrder: [],
  animationQueue: [],
  selectedAgentId: null,
  selectedRoomId: null,
  divisionFilter: "ALL",
  replayMode: false,
  replaySpeed: 1,
  replayPaused: false,
  activeMeetings: [],
  connectionState: "DISCONNECTED",
  lastSnapshotAtUtc: null,
  layoutId: null,

  setConnectionState: (connectionState) =>
    set((state) => {
      // Strictly never fake ACTIVE/WORKING when WebSocket drops (outside replay mode).
      if (connectionState === "DISCONNECTED" && !state.replayMode) {
        const offlineAgents: Record<string, OfficeAgentRecord> = {};
        for (const [id, agent] of Object.entries(state.agentsById)) {
          const wasActive = ACTIVE_STATES.has(agent.state);
          offlineAgents[id] = wasActive
            ? {
                ...agent,
                lastKnownState: agent.state,
                state: "OFFLINE",
                status_text: "Disconnected",
              }
            : agent;
        }
        return {
          connectionState: "DISCONNECTED",
          agentsById: offlineAgents,
        };
      }
      return { connectionState };
    }),

  setSelectedAgentId: (selectedAgentId) => set({ selectedAgentId }),
  setSelectedRoomId: (selectedRoomId) => set({ selectedRoomId }),
  setDivisionFilter: (divisionFilter) => set({ divisionFilter }),
  setReplayMode: (replayMode) => set({ replayMode }),
  setReplaySpeed: (replaySpeed) =>
    set({ replaySpeed: Math.max(0.25, Math.min(8, replaySpeed)) }),
  setReplayPaused: (replayPaused) => set({ replayPaused }),

  dequeueAnimation: () => {
    const queue = get().animationQueue;
    if (queue.length === 0) return undefined;
    const first = queue[0];
    set({ animationQueue: queue.slice(1) });
    return first;
  },

  clearAnimations: () => set({ animationQueue: [] }),

  applySnapshot: (snapshot) =>
    set((state) => {
      const nextAgents: Record<string, OfficeAgentRecord> = {};
      if (snapshot.agents.length > 0) {
        for (const agent of snapshot.agents) {
          const prior = state.agentsById[agent.agent_id];
          nextAgents[agent.agent_id] = {
            codename: prior?.codename ?? agent.agent_id.toUpperCase(),
            display_name: prior?.display_name ?? agent.agent_id.toUpperCase(),
            division: prior?.division ?? "COMMAND",
            role: prior?.role ?? "",
            is_orchestrator: prior?.is_orchestrator ?? false,
            is_mandatory_gate: prior?.is_mandatory_gate ?? false,
            ...agent,
            lastKnownState: agent.state,
          };
        }
      } else {
        Object.assign(nextAgents, createInitialAgentsMap());
      }

      return {
        agentsById: nextAgents,
        lastSequence: snapshot.last_sequence,
        activeMeetings: snapshot.active_meetings ?? [],
        lastSnapshotAtUtc: snapshot.generated_at,
        layoutId: snapshot.layout_id,
        connectionState: snapshot.connection_state ?? state.connectionState,
      };
    }),

  applyEvent: (event) =>
    set((state) => {
      if (state.seenEventIds.has(event.event_id)) {
        return state;
      }
      if (
        !state.replayMode &&
        state.lastSequence >= 0 &&
        event.sequence_number <= state.lastSequence
      ) {
        return state;
      }

      const { seenEventIds, seenOrder } = recordBoundedSeen(
        state.seenEventIds,
        state.seenOrder,
        event.event_id
      );

      const nextAgents = { ...state.agentsById };
      const targetId = event.agent_id;
      const derivedState = inferStateFromEvent(event);

      if (targetId) {
        const existing = nextAgents[targetId];
        const statusText =
          typeof event.payload.message === "string"
            ? event.payload.message
            : typeof event.payload.summary === "string"
              ? event.payload.summary
              : existing?.status_text ?? event.event_type;
        if (existing) {
          nextAgents[targetId] = {
            ...existing,
            state: derivedState ?? existing.state,
            lastKnownState: derivedState ?? existing.lastKnownState,
            current_task_id: event.task_id ?? existing.current_task_id,
            status_text: statusText,
            speech_bubble:
              typeof event.payload.speech_bubble === "string"
                ? event.payload.speech_bubble
                : existing.speech_bubble,
            last_event_seq: event.sequence_number,
            updated_at: event.timestamp_utc,
            model_id: event.model_id ?? existing.model_id,
          };
        } else if (Object.keys(nextAgents).length < MAX_OFFICE_SLOTS + 8) {
          nextAgents[targetId] = {
            agent_id: targetId,
            codename:
              typeof event.payload.codename === "string"
                ? event.payload.codename
                : targetId.toUpperCase(),
            display_name:
              typeof event.payload.codename === "string"
                ? event.payload.codename
                : targetId.toUpperCase(),
            division: "COMMAND",
            role: "",
            state: derivedState ?? "IDLE",
            lastKnownState: derivedState ?? "IDLE",
            room_id:
              typeof event.payload.room_id === "string"
                ? event.payload.room_id
                : "command",
            x: 960,
            y: 180,
            current_task_id: event.task_id ?? null,
            status_text: statusText,
            last_event_seq: event.sequence_number,
            updated_at: event.timestamp_utc,
            model_id: event.model_id ?? null,
          };
        }
      }

      const animItem: OfficeAnimationItem = {
        id: `${event.event_id}-anim`,
        event_id: event.event_id,
        event_type: event.event_type,
        agent_id: event.agent_id ?? null,
        target_agent_id:
          typeof event.payload.to_agent_id === "string"
            ? event.payload.to_agent_id
            : null,
        label: event.event_type,
        timestamp_utc: event.timestamp_utc,
        payload: event.payload,
      };
      const nextQueue = [...state.animationQueue, animItem];
      if (nextQueue.length > MAX_ANIMATION_QUEUE) {
        nextQueue.splice(0, nextQueue.length - MAX_ANIMATION_QUEUE);
      }

      return {
        agentsById: nextAgents,
        lastSequence: Math.max(state.lastSequence, event.sequence_number),
        seenEventIds,
        seenOrder,
        animationQueue: nextQueue,
      };
    }),

  reset: () =>
    set({
      agentsById: createInitialAgentsMap(),
      lastSequence: -1,
      seenEventIds: new Set<string>(),
      seenOrder: [],
      animationQueue: [],
      selectedAgentId: null,
      selectedRoomId: null,
      divisionFilter: "ALL",
      replayMode: false,
      replaySpeed: 1,
      replayPaused: false,
      activeMeetings: [],
      connectionState: "DISCONNECTED",
      lastSnapshotAtUtc: null,
      layoutId: null,
    }),
}));

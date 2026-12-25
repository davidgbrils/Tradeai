/**
 * Pure Virtual Office Agent State Machine mapping all 19 AgentState values
 * to the 15 procedural spritesheet animation keys + honest visual indicators.
 * Safe for Node/Vitest environments (zero DOM, React, or PixiJS imports).
 */

import type { AgentState } from "@/lib/types";
import type { AnimationKey } from "./types";

export type StateVisualCategory =
  | "offline"
  | "idle"
  | "active"
  | "waiting"
  | "completed"
  | "warning"
  | "error";

export interface AgentStateVisualSpec {
  state: AgentState;
  animation: AnimationKey;
  label: string;
  shortLabel: string;
  category: StateVisualCategory;
  /** Hex accent used on canvas badges/rings/dots (strictly institutional palette). */
  color: string;
  badgeBgClass: string;
  badgeTextClass: string;
  badgeBorderClass: string;
  /** True ONLY for IDLE standby — guarantees IDLE is never mistaken for active AI work. */
  isCosmeticIdle: boolean;
  /** True ONLY while actively executing or coordinating real work. */
  isActiveWork: boolean;
  /** Subtle monitor glow when actively analyzing/executing at desk. */
  monitorGlow: boolean;
  /** Draw communication beam toward target agent / from M00_ATLAS. */
  showBeam: boolean;
  /** Draw pulsing amber/crimson alert ring. */
  alertPulse: boolean;
  /** Draw shield review overlay (e.g. C01_AEGIS during RISK_REVIEW). */
  showShield: boolean;
  /** Sprite alpha multiplier (dims offline agents). */
  spriteAlpha: number;
}

export const ALL_AGENT_STATES: ReadonlyArray<AgentState> = [
  "OFFLINE",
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
  "COMPLETED",
  "BLOCKED",
  "ERROR",
  "DEGRADED",
] as const;

export const AGENT_STATE_VISUALS: Record<AgentState, AgentStateVisualSpec> = {
  OFFLINE: {
    state: "OFFLINE",
    animation: "idle",
    label: "Offline",
    shortLabel: "OFF",
    category: "offline",
    color: "#64748b",
    badgeBgClass: "bg-[#1e293b]/70",
    badgeTextClass: "text-[#94a3b8]",
    badgeBorderClass: "border-[#334155]",
    isCosmeticIdle: false,
    isActiveWork: false,
    monitorGlow: false,
    showBeam: false,
    alertPulse: false,
    showShield: false,
    spriteAlpha: 0.45,
  },
  IDLE: {
    state: "IDLE",
    animation: "idle",
    label: "IDLE",
    shortLabel: "IDLE",
    category: "idle",
    color: "#64748b",
    badgeBgClass: "bg-[#172133]",
    badgeTextClass: "text-[#8fa1bb]",
    badgeBorderClass: "border-[#25334a]",
    isCosmeticIdle: true,
    isActiveWork: false,
    monitorGlow: false,
    showBeam: false,
    alertPulse: false,
    showShield: false,
    spriteAlpha: 0.9,
  },
  QUEUED: {
    state: "QUEUED",
    animation: "sit",
    label: "Queued",
    shortLabel: "QUE",
    category: "active",
    color: "#3b82f6",
    badgeBgClass: "bg-[#3b82f6]/15",
    badgeTextClass: "text-[#93c5fd]",
    badgeBorderClass: "border-[#3b82f6]/35",
    isCosmeticIdle: false,
    isActiveWork: true,
    monitorGlow: false,
    showBeam: false,
    alertPulse: false,
    showShield: false,
    spriteAlpha: 1,
  },
  ASSIGNED: {
    state: "ASSIGNED",
    animation: "communicating",
    label: "Assigned",
    shortLabel: "ASN",
    category: "active",
    color: "#38bdf8",
    badgeBgClass: "bg-[#38bdf8]/15",
    badgeTextClass: "text-[#7dd3fc]",
    badgeBorderClass: "border-[#38bdf8]/35",
    isCosmeticIdle: false,
    isActiveWork: true,
    monitorGlow: true,
    showBeam: true,
    alertPulse: false,
    showShield: false,
    spriteAlpha: 1,
  },
  THINKING: {
    state: "THINKING",
    animation: "thinking",
    label: "Thinking",
    shortLabel: "THK",
    category: "active",
    color: "#3b82f6",
    badgeBgClass: "bg-[#3b82f6]/15",
    badgeTextClass: "text-[#93c5fd]",
    badgeBorderClass: "border-[#3b82f6]/40",
    isCosmeticIdle: false,
    isActiveWork: true,
    monitorGlow: true,
    showBeam: false,
    alertPulse: false,
    showShield: false,
    spriteAlpha: 1,
  },
  FETCHING_DATA: {
    state: "FETCHING_DATA",
    animation: "reading",
    label: "Fetching Data",
    shortLabel: "DAT",
    category: "active",
    color: "#14b8a6",
    badgeBgClass: "bg-[#14b8a6]/15",
    badgeTextClass: "text-[#5eead4]",
    badgeBorderClass: "border-[#14b8a6]/35",
    isCosmeticIdle: false,
    isActiveWork: true,
    monitorGlow: true,
    showBeam: false,
    alertPulse: false,
    showShield: false,
    spriteAlpha: 1,
  },
  ANALYZING: {
    state: "ANALYZING",
    animation: "analyzing_chart",
    label: "Analyzing",
    shortLabel: "ANL",
    category: "active",
    color: "#14b8a6",
    badgeBgClass: "bg-[#14b8a6]/15",
    badgeTextClass: "text-[#5eead4]",
    badgeBorderClass: "border-[#14b8a6]/40",
    isCosmeticIdle: false,
    isActiveWork: true,
    monitorGlow: true,
    showBeam: false,
    alertPulse: false,
    showShield: false,
    spriteAlpha: 1,
  },
  WORKING: {
    state: "WORKING",
    animation: "typing",
    label: "Working",
    shortLabel: "WRK",
    category: "active",
    color: "#10b981",
    badgeBgClass: "bg-[#10b981]/15",
    badgeTextClass: "text-[#6ee7b7]",
    badgeBorderClass: "border-[#10b981]/40",
    isCosmeticIdle: false,
    isActiveWork: true,
    monitorGlow: true,
    showBeam: false,
    alertPulse: false,
    showShield: false,
    spriteAlpha: 1,
  },
  COMMUNICATING: {
    state: "COMMUNICATING",
    animation: "communicating",
    label: "Communicating",
    shortLabel: "COM",
    category: "active",
    color: "#38bdf8",
    badgeBgClass: "bg-[#38bdf8]/15",
    badgeTextClass: "text-[#7dd3fc]",
    badgeBorderClass: "border-[#38bdf8]/40",
    isCosmeticIdle: false,
    isActiveWork: true,
    monitorGlow: false,
    showBeam: true,
    alertPulse: false,
    showShield: false,
    spriteAlpha: 1,
  },
  WAITING: {
    state: "WAITING",
    animation: "sit",
    label: "Waiting",
    shortLabel: "WAIT",
    category: "waiting",
    color: "#94a3b8",
    badgeBgClass: "bg-[#1f2c42]",
    badgeTextClass: "text-[#cbd5e1]",
    badgeBorderClass: "border-[#334663]",
    isCosmeticIdle: false,
    isActiveWork: false,
    monitorGlow: false,
    showBeam: false,
    alertPulse: false,
    showShield: false,
    spriteAlpha: 0.92,
  },
  RISK_REVIEW: {
    state: "RISK_REVIEW",
    animation: "reading",
    label: "Risk Review",
    shortLabel: "RSK",
    category: "active",
    color: "#f59e0b",
    badgeBgClass: "bg-[#f59e0b]/15",
    badgeTextClass: "text-[#fcd34d]",
    badgeBorderClass: "border-[#f59e0b]/45",
    isCosmeticIdle: false,
    isActiveWork: true,
    monitorGlow: true,
    showBeam: false,
    alertPulse: false,
    showShield: true,
    spriteAlpha: 1,
  },
  EXECUTING: {
    state: "EXECUTING",
    animation: "typing",
    label: "Executing",
    shortLabel: "EXE",
    category: "active",
    color: "#10b981",
    badgeBgClass: "bg-[#10b981]/20",
    badgeTextClass: "text-[#6ee7b7]",
    badgeBorderClass: "border-[#10b981]/50",
    isCosmeticIdle: false,
    isActiveWork: true,
    monitorGlow: true,
    showBeam: false,
    alertPulse: false,
    showShield: false,
    spriteAlpha: 1,
  },
  MONITORING: {
    state: "MONITORING",
    animation: "analyzing_chart",
    label: "Monitoring",
    shortLabel: "MON",
    category: "active",
    color: "#10b981",
    badgeBgClass: "bg-[#10b981]/15",
    badgeTextClass: "text-[#6ee7b7]",
    badgeBorderClass: "border-[#10b981]/40",
    isCosmeticIdle: false,
    isActiveWork: true,
    monitorGlow: true,
    showBeam: false,
    alertPulse: false,
    showShield: false,
    spriteAlpha: 1,
  },
  BACKTESTING: {
    state: "BACKTESTING",
    animation: "analyzing_chart",
    label: "Backtesting",
    shortLabel: "BKT",
    category: "active",
    color: "#3b82f6",
    badgeBgClass: "bg-[#3b82f6]/15",
    badgeTextClass: "text-[#93c5fd]",
    badgeBorderClass: "border-[#3b82f6]/40",
    isCosmeticIdle: false,
    isActiveWork: true,
    monitorGlow: true,
    showBeam: false,
    alertPulse: false,
    showShield: false,
    spriteAlpha: 1,
  },
  TRAINING: {
    state: "TRAINING",
    animation: "typing",
    label: "Training",
    shortLabel: "TRN",
    category: "active",
    color: "#0ea5e9",
    badgeBgClass: "bg-[#0ea5e9]/15",
    badgeTextClass: "text-[#7dd3fc]",
    badgeBorderClass: "border-[#0ea5e9]/40",
    isCosmeticIdle: false,
    isActiveWork: true,
    monitorGlow: true,
    showBeam: false,
    alertPulse: false,
    showShield: false,
    spriteAlpha: 1,
  },
  COMPLETED: {
    state: "COMPLETED",
    animation: "completed",
    label: "Completed",
    shortLabel: "DONE",
    category: "completed",
    color: "#10b981",
    badgeBgClass: "bg-[#10b981]/15",
    badgeTextClass: "text-[#6ee7b7]",
    badgeBorderClass: "border-[#10b981]/35",
    isCosmeticIdle: false,
    isActiveWork: false,
    monitorGlow: false,
    showBeam: false,
    alertPulse: false,
    showShield: false,
    spriteAlpha: 1,
  },
  BLOCKED: {
    state: "BLOCKED",
    animation: "alert",
    label: "Blocked",
    shortLabel: "BLK",
    category: "warning",
    color: "#f59e0b",
    badgeBgClass: "bg-[#f59e0b]/15",
    badgeTextClass: "text-[#fcd34d]",
    badgeBorderClass: "border-[#f59e0b]/45",
    isCosmeticIdle: false,
    isActiveWork: false,
    monitorGlow: false,
    showBeam: false,
    alertPulse: true,
    showShield: false,
    spriteAlpha: 1,
  },
  ERROR: {
    state: "ERROR",
    animation: "error",
    label: "Error",
    shortLabel: "ERR",
    category: "error",
    color: "#dc2626",
    badgeBgClass: "bg-[#ef4444]/15",
    badgeTextClass: "text-[#fca5a5]",
    badgeBorderClass: "border-[#ef4444]/50",
    isCosmeticIdle: false,
    isActiveWork: false,
    monitorGlow: false,
    showBeam: false,
    alertPulse: true,
    showShield: false,
    spriteAlpha: 1,
  },
  DEGRADED: {
    state: "DEGRADED",
    animation: "alert",
    label: "Degraded",
    shortLabel: "DEG",
    category: "warning",
    color: "#f59e0b",
    badgeBgClass: "bg-[#f59e0b]/15",
    badgeTextClass: "text-[#fcd34d]",
    badgeBorderClass: "border-[#f59e0b]/45",
    isCosmeticIdle: false,
    isActiveWork: false,
    monitorGlow: false,
    showBeam: false,
    alertPulse: true,
    showShield: false,
    spriteAlpha: 0.9,
  },
};

export function getStateVisual(state: AgentState): AgentStateVisualSpec {
  return AGENT_STATE_VISUALS[state] ?? AGENT_STATE_VISUALS.OFFLINE;
}

export function getAgentAnimationKey(
  state: AgentState,
  context: {
    walkAnim?: Extract<
      AnimationKey,
      "walk_up" | "walk_down" | "walk_left" | "walk_right"
    > | null;
    inMeeting?: boolean;
  } = {}
): AnimationKey {
  if (context.walkAnim) {
    return context.walkAnim;
  }
  if (context.inMeeting && state !== "OFFLINE" && state !== "ERROR") {
    return "meeting";
  }
  return getStateVisual(state).animation;
}

export interface AgentStateCounts {
  total: number;
  active: number;
  idle: number;
  waiting: number;
  completed: number;
  degraded: number;
  error: number;
  offline: number;
}

export function countAgentStates(
  states: ReadonlyArray<AgentState>
): AgentStateCounts {
  const counts: AgentStateCounts = {
    total: states.length,
    active: 0,
    idle: 0,
    waiting: 0,
    completed: 0,
    degraded: 0,
    error: 0,
    offline: 0,
  };
  for (const state of states) {
    const spec = getStateVisual(state);
    switch (spec.category) {
      case "active":
        counts.active += 1;
        break;
      case "idle":
        counts.idle += 1;
        break;
      case "waiting":
        counts.waiting += 1;
        break;
      case "completed":
        counts.completed += 1;
        break;
      case "warning":
        counts.degraded += 1;
        break;
      case "error":
        counts.error += 1;
        break;
      case "offline":
      default:
        counts.offline += 1;
        break;
    }
  }
  return counts;
}

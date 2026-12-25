"use client";

import { create } from "zustand";
import { setRuntimeApiToken } from "@/lib/api";
import type {
  AccountMode,
  ConnectionState,
  EventEnvelope,
} from "@/lib/types";

export interface ServiceStatus {
  label: string;
  online: boolean;
  detail?: string;
}

const MAX_RECENT_EVENTS = 120;

export interface SystemState {
  connectionState: ConnectionState;
  accountMode: AccountMode;
  backendOnline: boolean;
  mt5Status: ServiceStatus;
  llmStatus: ServiceStatus;
  lowPerformanceMode: boolean;
  officeCanvasEnabled: boolean;
  emergencyPaused: boolean;
  sidebarCollapsed: boolean;
  mobileSidebarOpen: boolean;
  wizardOpen: boolean;
  apiToken: string | null;
  recentEvents: EventEnvelope[];
  lastHealthCheckUtc: string | null;

  setConnectionState: (state: ConnectionState) => void;
  setAccountMode: (mode: AccountMode) => void;
  setBackendOnline: (online: boolean) => void;
  setMt5Status: (status: ServiceStatus) => void;
  setLlmStatus: (status: ServiceStatus) => void;
  setLowPerformanceMode: (enabled: boolean) => void;
  toggleLowPerformanceMode: () => void;
  setOfficeCanvasEnabled: (enabled: boolean) => void;
  setEmergencyPaused: (paused: boolean) => void;
  setSidebarCollapsed: (collapsed: boolean) => void;
  toggleSidebarCollapsed: () => void;
  setMobileSidebarOpen: (open: boolean) => void;
  setWizardOpen: (open: boolean) => void;
  setApiToken: (token: string | null) => void;
  pushEvent: (event: EventEnvelope) => void;
  clearEvents: () => void;
  setLastHealthCheckUtc: (timestamp: string | null) => void;
}

export const useSystemStore = create<SystemState>((set) => ({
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

  setConnectionState: (connectionState) => set({ connectionState }),
  setAccountMode: (accountMode) => set({ accountMode }),
  setBackendOnline: (backendOnline) => set({ backendOnline }),
  setMt5Status: (mt5Status) => set({ mt5Status }),
  setLlmStatus: (llmStatus) => set({ llmStatus }),
  setLowPerformanceMode: (lowPerformanceMode) =>
    set((state) => ({
      lowPerformanceMode,
      officeCanvasEnabled: lowPerformanceMode ? false : state.officeCanvasEnabled,
    })),
  toggleLowPerformanceMode: () =>
    set((state) => {
      const next = !state.lowPerformanceMode;
      return {
        lowPerformanceMode: next,
        officeCanvasEnabled: next ? false : true,
      };
    }),
  setOfficeCanvasEnabled: (officeCanvasEnabled) => set({ officeCanvasEnabled }),
  setEmergencyPaused: (emergencyPaused) => set({ emergencyPaused }),
  setSidebarCollapsed: (sidebarCollapsed) => set({ sidebarCollapsed }),
  toggleSidebarCollapsed: () =>
    set((state) => ({ sidebarCollapsed: !state.sidebarCollapsed })),
  setMobileSidebarOpen: (mobileSidebarOpen) => set({ mobileSidebarOpen }),
  setWizardOpen: (wizardOpen) => set({ wizardOpen }),
  setApiToken: (apiToken) => {
    setRuntimeApiToken(apiToken);
    set({ apiToken: apiToken && apiToken.trim().length > 0 ? apiToken.trim() : null });
  },
  pushEvent: (event) =>
    set((state) => {
      if (state.recentEvents.some((e) => e.event_id === event.event_id)) {
        return state;
      }
      const next = [event, ...state.recentEvents];
      if (next.length > MAX_RECENT_EVENTS) {
        next.length = MAX_RECENT_EVENTS;
      }
      return { recentEvents: next };
    }),
  clearEvents: () => set({ recentEvents: [] }),
  setLastHealthCheckUtc: (lastHealthCheckUtc) => set({ lastHealthCheckUtc }),
}));

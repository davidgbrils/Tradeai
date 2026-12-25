"use client";

import * as React from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { API_TOKEN_STORAGE_KEY, api } from "@/lib/api";
import { NexusWebSocketClient } from "@/lib/ws";
import { useOfficeStore } from "@/store/officeStore";
import { useSystemStore } from "@/store/systemStore";

export function Providers({ children }: { children: React.ReactNode }) {
  const [queryClient] = React.useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            staleTime: 10_000,
            retry: 1,
            refetchOnWindowFocus: false,
          },
          mutations: {
            retry: 0,
          },
        },
      })
  );

  React.useEffect(() => {
    const systemStore = useSystemStore.getState();
    const storedToken = window.localStorage.getItem(API_TOKEN_STORAGE_KEY);
    if (storedToken && storedToken.trim().length > 0) {
      systemStore.setApiToken(storedToken.trim());
    }

    let cancelled = false;
    let syncingSnapshot = false;

    const syncOfficeSnapshot = async () => {
      if (syncingSnapshot || cancelled) return;
      syncingSnapshot = true;
      try {
        const snapshot = await api.office.snapshot();
        if (!cancelled) {
          useOfficeStore.getState().applySnapshot(snapshot);
          wsClient.setLastSequence(snapshot.last_sequence);
        }
      } catch {
        // Offline or route unavailable — leave store in honest state
      } finally {
        syncingSnapshot = false;
      }
    };

    const pollHealth = async () => {
      try {
        const health = await api.health.get();
        if (cancelled) return;
        const sys = useSystemStore.getState();
        sys.setBackendOnline(true);
        sys.setLastHealthCheckUtc(health.timestamp_utc ?? new Date().toISOString());
        if (health.account_mode) {
          sys.setAccountMode(health.account_mode);
        }
        if (typeof health.emergency_paused === "boolean") {
          sys.setEmergencyPaused(health.emergency_paused);
        }
        if (typeof health.mt5_connected === "boolean" || health.mt5_status) {
          sys.setMt5Status({
            label: health.mt5_connected ? "MT5 Online" : "MT5 Offline",
            online: Boolean(health.mt5_connected),
            detail: health.mt5_status ?? (health.mt5_connected ? "Connected" : "Disconnected"),
          });
        }
        if (typeof health.llm_reachable === "boolean" || health.llm_status) {
          sys.setLlmStatus({
            label: health.llm_reachable ? "NineRouter Online" : "NineRouter Offline",
            online: Boolean(health.llm_reachable),
            detail:
              health.llm_status ??
              (health.llm_reachable ? "Endpoint reachable" : "Endpoint unreachable"),
          });
        }
      } catch {
        if (cancelled) return;
        const sys = useSystemStore.getState();
        sys.setBackendOnline(false);
        sys.setLastHealthCheckUtc(new Date().toISOString());
        sys.setMt5Status({
          label: "MT5 Offline",
          online: false,
          detail: "Backend unreachable",
        });
        sys.setLlmStatus({
          label: "NineRouter Offline",
          online: false,
          detail: "Backend unreachable",
        });
      }
    };

    const wsClient = new NexusWebSocketClient({
      getToken: () => useSystemStore.getState().apiToken,
      onStateChange: (nextState) => {
        useSystemStore.getState().setConnectionState(nextState);
        useOfficeStore.getState().setConnectionState(nextState);
        if (nextState === "CONNECTED") {
          void syncOfficeSnapshot();
        }
      },
      onEvent: (event) => {
        useSystemStore.getState().pushEvent(event);
        useOfficeStore.getState().applyEvent(event);
        if (event.event_type === "system.degraded") {
          useSystemStore.getState().setBackendOnline(true);
        }
      },
      onSequenceGap: () => {
        void syncOfficeSnapshot();
      },
      onError: () => {
        // Swallow transport errors in console noise; UI renders honest DISCONNECTED badge
      },
    });

    void pollHealth();
    wsClient.connect();
    const healthTimer = window.setInterval(() => {
      void pollHealth();
    }, 15_000);

    return () => {
      cancelled = true;
      window.clearInterval(healthTimer);
      wsClient.disconnect();
    };
  }, []);

  return (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  );
}

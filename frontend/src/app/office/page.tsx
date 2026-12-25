"use client";

import * as React from "react";
import dynamic from "next/dynamic";
import {
  Building2,
  Eye,
  EyeOff,
  History,
  LayoutGrid,
  PencilRuler,
  Users,
  WifiOff,
  Zap,
} from "lucide-react";
import { AgentInspectorDrawer } from "@/components/office/AgentInspectorDrawer";
import {
  cloneTilemap,
  mergeOfficeLayoutIntoTilemap,
  parseImportedOfficeJson,
  recomputeWalkableGrid,
  tilemapToOfficeLayout,
} from "@/components/office/layoutUtils";
import { MeetingRoomPanel } from "@/components/office/MeetingRoomPanel";
import { OfficeEditorToolbar } from "@/components/office/OfficeEditorToolbar";
import { OfficeMinimap } from "@/components/office/OfficeMinimap";
import { OfficeReplayBar } from "@/components/office/OfficeReplayBar";
import { OfficeRosterPanel } from "@/components/office/OfficeRosterPanel";
import { validateDeskReachability } from "@/components/office/pathfinding";
import { countAgentStates } from "@/components/office/stateMachine";
import {
  type CameraFocusTarget,
  type CameraViewport,
  type CommunicationBeam,
  DIVISION_SHORT_LABELS,
  type LayoutValidationReport,
  type OfficeAssetManifest,
  type OfficeEditorControls,
  type OfficeLiveAgent,
  type OfficeReplayItem,
  type OfficeThemeId,
  type OfficeTilemap,
  type OfficeTilemapRoom,
  resolveRoomId,
} from "@/components/office/types";
import { Button } from "@/components/ui/button";
import { api, apiRequest } from "@/lib/api";
import type { AgentState, Division, OfficeLayout } from "@/lib/types";
import { cn } from "@/lib/utils";
import { useOfficeStore } from "@/store/officeStore";
import { useSystemStore } from "@/store/systemStore";

const PixiOfficeCanvas = dynamic(
  () => import("@/components/office/PixiOfficeCanvas"),
  {
    ssr: false,
    loading: () => (
      <div className="flex h-full w-full items-center justify-center rounded-lg border border-[#25334a] bg-[#0b111c] text-xs text-[#8fa1bb]">
        Initializing Virtual Office canvas…
      </div>
    ),
  }
);

const DIVISION_FILTERS: ReadonlyArray<Division | "ALL"> = [
  "ALL",
  "COMMAND",
  "MARKET_INTELLIGENCE",
  "STRATEGY_QUANT",
  "RISK_MANAGEMENT",
  "EXECUTION_MONITORING",
  "EVALUATION_QA",
];

type RightPanelTab = "inspector" | "meetings" | "editor" | "closed";

const DRAFT_STORAGE_KEY = "nexus_office_layout_draft_v1";

export default function VirtualOfficePage() {
  const agentsByIdStore = useOfficeStore((s) => s.agentsById);
  const connectionState = useOfficeStore((s) => s.connectionState);
  const activeMeetingsRaw = useOfficeStore((s) => s.activeMeetings);
  const divisionFilter = useOfficeStore((s) => s.divisionFilter);
  const setDivisionFilter = useOfficeStore((s) => s.setDivisionFilter);
  const selectedAgentId = useOfficeStore((s) => s.selectedAgentId);
  const setSelectedAgentId = useOfficeStore((s) => s.setSelectedAgentId);
  const selectedRoomId = useOfficeStore((s) => s.selectedRoomId);
  const setSelectedRoomId = useOfficeStore((s) => s.setSelectedRoomId);
  const replayMode = useOfficeStore((s) => s.replayMode);
  const setReplayMode = useOfficeStore((s) => s.setReplayMode);
  const applySnapshot = useOfficeStore((s) => s.applySnapshot);

  const backendOnline = useSystemStore((s) => s.backendOnline);
  const recentEvents = useSystemStore((s) => s.recentEvents);
  const lowPerformanceMode = useSystemStore((s) => s.lowPerformanceMode);
  const toggleLowPerformanceMode = useSystemStore(
    (s) => s.toggleLowPerformanceMode
  );
  const officeCanvasEnabled = useSystemStore((s) => s.officeCanvasEnabled);
  const setOfficeCanvasEnabled = useSystemStore(
    (s) => s.setOfficeCanvasEnabled
  );

  const [manifest, setManifest] = React.useState<OfficeAssetManifest | null>(
    null
  );
  const [canonicalTilemap, setCanonicalTilemap] =
    React.useState<OfficeTilemap | null>(null);
  const [tilemap, setTilemap] = React.useState<OfficeTilemap | null>(null);
  const [assetError, setAssetError] = React.useState<string | null>(null);

  const [theme, setTheme] = React.useState<OfficeThemeId>("institutional_dark");
  const [rightPanel, setRightPanel] = React.useState<RightPanelTab>("inspector");
  const [viewport, setViewport] = React.useState<CameraViewport | null>(null);
  const [focusTarget, setFocusTarget] =
    React.useState<CameraFocusTarget | null>(null);
  const [validation, setValidation] =
    React.useState<LayoutValidationReport | null>(null);
  const [editorStatus, setEditorStatus] = React.useState<{
    message: string;
    tone: "info" | "ok" | "err";
  } | null>(null);
  const [editorBusy, setEditorBusy] = React.useState(false);

  const [editor, setEditor] = React.useState<OfficeEditorControls>({
    enabled: false,
    tool: "select",
    selectedFurnitureSprite: "potted_plant",
    selectedDeskAgentId: "A01_SCOUT",
    selectedRoomId: "master_command",
  });

  // Historical playback overlay map (strictly read-only; never touches backend orders).
  const [replayOverrides, setReplayOverrides] = React.useState<Record<
    string,
    { state?: AgentState; room_id?: string; status_text?: string; speech_bubble?: string | null; seq?: number; ts?: string }
  > | null>(null);

  // Load static local assets (manifest.json + tilemap.json) + initial backend snapshot.
  React.useEffect(() => {
    let cancelled = false;
    Promise.all([
      fetch("/office-assets/manifest.json").then((r) => {
        if (!r.ok) throw new Error(`manifest.json HTTP ${r.status}`);
        return r.json() as Promise<OfficeAssetManifest>;
      }),
      fetch("/office-assets/tilemap.json").then((r) => {
        if (!r.ok) throw new Error(`tilemap.json HTTP ${r.status}`);
        return r.json() as Promise<OfficeTilemap>;
      }),
    ])
      .then(([mf, tm]) => {
        if (cancelled) return;
        setManifest(mf);
        setCanonicalTilemap(cloneTilemap(tm));
        setTilemap(cloneTilemap(tm));
        const firstFurn = Object.keys(mf.furniture).sort()[0];
        if (firstFurn) {
          setEditor((prev) => ({
            ...prev,
            selectedFurnitureSprite: firstFurn,
            selectedDeskAgentId: mf.characters[1]?.agent_id ?? "M00_ATLAS",
          }));
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setAssetError(
            err instanceof Error
              ? err.message
              : "Failed to load virtual office assets."
          );
        }
      });

    // Fetch initial snapshot (honestly swallow offline errors so DISCONNECTED banner shows).
    api.office
      .snapshot()
      .then((snap) => {
        if (!cancelled) applySnapshot(snap);
      })
      .catch(() => undefined);

    return () => {
      cancelled = true;
    };
  }, [applySnapshot]);

  // Clear replayMode cleanly if operator navigates away.
  React.useEffect(() => {
    return () => {
      if (useOfficeStore.getState().replayMode) {
        useOfficeStore.getState().setReplayMode(false);
      }
    };
  }, []);

  // Derive active meeting participant map -> meeting_seats[0..7]
  const meetingSeatByAgent = React.useMemo(() => {
    const map = new Map<string, number>();
    let seatIdx = 0;
    for (const mtg of activeMeetingsRaw) {
      const parts = Array.isArray(mtg.participants) ? mtg.participants : [];
      for (const p of parts) {
        if (typeof p === "string" && !map.has(p) && seatIdx < 8) {
          map.set(p, seatIdx);
          seatIdx += 1;
        }
      }
    }
    return map;
  }, [activeMeetingsRaw]);

  // Build authoritative 31-agent merged list keyed strictly to manifest characters.
  const isDisconnectedLive =
    !replayMode && (connectionState !== "CONNECTED" || !backendOnline);

  const liveAgents = React.useMemo<OfficeLiveAgent[]>(() => {
    if (!manifest || !tilemap) return [];
    return manifest.characters.map((ch) => {
      const stored = agentsByIdStore[ch.agent_id];
      const replayOv = replayMode && replayOverrides ? replayOverrides[ch.agent_id] : undefined;
      const inMeeting = !isDisconnectedLive && meetingSeatByAgent.has(ch.agent_id);
      const seatIndex = inMeeting ? meetingSeatByAgent.get(ch.agent_id) ?? null : null;

      let effectiveState: AgentState = stored?.state ?? "OFFLINE";
      let roomId = resolveRoomId(
        stored?.room_id ?? ch.room_id,
        tilemap.rooms,
        ch.room_id
      );
      let statusText = stored?.status_text ?? "Standby";
      let speechBubble = stored?.speech_bubble ?? null;
      let updatedAt = stored?.updated_at ?? null;
      let lastSeq = stored?.last_event_seq ?? 0;

      if (replayMode && replayOv) {
        if (replayOv.state) effectiveState = replayOv.state;
        if (replayOv.room_id) {
          roomId = resolveRoomId(replayOv.room_id, tilemap.rooms, ch.room_id);
        }
        if (replayOv.status_text) statusText = replayOv.status_text;
        if (replayOv.speech_bubble !== undefined) {
          speechBubble = replayOv.speech_bubble;
        }
        if (replayOv.ts) updatedAt = replayOv.ts;
        if (replayOv.seq !== undefined) lastSeq = replayOv.seq;
      } else if (replayMode && !replayOv) {
        effectiveState = "IDLE";
        roomId = ch.room_id;
        statusText = "Replay standby";
        speechBubble = null;
      } else if (isDisconnectedLive) {
        // Strictly NEVER display stale fake ACTIVE badges when offline!
        effectiveState = "OFFLINE";
        roomId = ch.room_id;
        statusText = "Disconnected";
        speechBubble = null;
      } else if (inMeeting) {
        roomId = "meeting_room";
      }

      const latestCommEvent = !isDisconnectedLive
        ? recentEvents.find(
            (ev) =>
              ev.agent_id === ch.agent_id &&
              (ev.event_type === "agent.message.sent" ||
                ev.event_type === "agent.task.assigned")
          )
        : undefined;
      const commTarget =
        latestCommEvent && typeof latestCommEvent.payload.to_agent_id === "string"
          ? latestCommEvent.payload.to_agent_id
          : latestCommEvent &&
              typeof latestCommEvent.payload.recipient_agent_id === "string"
            ? latestCommEvent.payload.recipient_agent_id
            : null;

      return {
        agent_id: ch.agent_id,
        codename: ch.codename,
        display_name: ch.name,
        role: stored?.role || "",
        division: ch.division,
        desk_id: ch.desk_id,
        home_room_id: ch.room_id,
        backend_default_room: ch.backend_default_room,
        room_id: roomId,
        target_room_id: stored?.target_room_id
          ? resolveRoomId(stored.target_room_id, tilemap.rooms, ch.room_id)
          : null,
        state: effectiveState,
        lastKnownState: stored?.lastKnownState ?? effectiveState,
        is_critical: ch.is_critical,
        uses_llm: ch.uses_llm,
        accent_color: ch.accent_color,
        avatar_path: ch.avatar,
        current_task_id: stored?.current_task_id ?? null,
        status_text: statusText,
        speech_bubble: speechBubble,
        last_event_seq: lastSeq,
        updated_at: updatedAt,
        model_id: stored?.model_id ?? null,
        in_meeting: inMeeting,
        meeting_seat_index: seatIndex,
        comm_target_agent_id: commTarget,
      };
    });
  }, [
    manifest,
    tilemap,
    agentsByIdStore,
    replayMode,
    replayOverrides,
    isDisconnectedLive,
    meetingSeatByAgent,
    recentEvents,
  ]);

  const liveAgentsMap = React.useMemo(() => {
    const m = new Map<string, OfficeLiveAgent>();
    for (const a of liveAgents) m.set(a.agent_id, a);
    return m;
  }, [liveAgents]);

  // Transient communication beams derived from recent real WS `agent.message.sent` events.
  const activeBeams = React.useMemo<CommunicationBeam[]>(() => {
    if (isDisconnectedLive) return [];
    const now = Date.now();
    const out: CommunicationBeam[] = [];
    for (const ev of recentEvents.slice(0, 12)) {
      if (
        ev.event_type !== "agent.message.sent" &&
        ev.event_type !== "agent.task.assigned"
      ) {
        continue;
      }
      const evTime = Date.parse(ev.timestamp_utc);
      if (Number.isNaN(evTime) || now - evTime > 20_000) continue;
      const fromId = ev.agent_id ?? "M00_ATLAS";
      const toId =
        typeof ev.payload.to_agent_id === "string"
          ? ev.payload.to_agent_id
          : typeof ev.payload.recipient_agent_id === "string"
            ? ev.payload.recipient_agent_id
            : null;
      if (fromId && toId && liveAgentsMap.has(fromId) && liveAgentsMap.has(toId)) {
        out.push({
          id: ev.event_id,
          fromAgentId: fromId,
          toAgentId: toId,
          label: ev.event_type,
          createdAtMs: evTime,
          expiresAtMs: evTime + 20_000,
        });
      }
    }
    return out;
  }, [recentEvents, isDisconnectedLive, liveAgentsMap]);

  const stateCounts = React.useMemo(
    () => countAgentStates(liveAgents.map((a) => a.state)),
    [liveAgents]
  );

  const selectedAgent = selectedAgentId
    ? liveAgentsMap.get(selectedAgentId) ?? null
    : null;

  const focusNonceRef = React.useRef(1);
  const jumpToWorld = React.useCallback((x: number, y: number, zoom?: number) => {
    focusNonceRef.current += 1;
    setFocusTarget({ x, y, zoom, nonce: focusNonceRef.current });
  }, []);

  const jumpToRoom = React.useCallback(
    (room: OfficeTilemapRoom) => {
      if (!tilemap) return;
      const ts = tilemap.tile_size;
      setSelectedRoomId(room.room_id);
      const cx = (room.bounds.x + room.bounds.w / 2) * ts;
      const cy = (room.bounds.y + room.bounds.h / 2) * ts;
      jumpToWorld(cx, cy, 1.35);
    },
    [tilemap, setSelectedRoomId, jumpToWorld]
  );

  const focusAgentDesk = React.useCallback(
    (agentId: string) => {
      if (!tilemap) return;
      const desk = tilemap.desks[agentId];
      if (!desk) return;
      const ts = tilemap.tile_size;
      setSelectedAgentId(agentId);
      setSelectedRoomId(desk.room_id);
      jumpToWorld(desk.x * ts + ts / 2, desk.y * ts + ts / 2, 1.85);
    },
    [tilemap, setSelectedAgentId, setSelectedRoomId, jumpToWorld]
  );

  const handleSelectAgent = React.useCallback(
    (agentId: string | null) => {
      setSelectedAgentId(agentId);
      if (agentId && !editor.enabled) {
        setRightPanel("inspector");
      }
    },
    [setSelectedAgentId, editor.enabled]
  );

  // Sync editor toggle with right drawer
  const toggleEditorMode = () => {
    const nextEnabled = !editor.enabled;
    setEditor((prev) => ({ ...prev, enabled: nextEnabled }));
    setRightPanel(nextEnabled ? "editor" : "inspector");
  };

  // Editor mutators
  const handlePlaceFurniture = React.useCallback(
    (sprite: string, tx: number, ty: number, roomId: string) => {
      if (!tilemap || !manifest) return;
      const ref = manifest.furniture[sprite];
      if (!ref) return;
      const wTiles = Math.max(1, Math.round(ref.width / tilemap.tile_size));
      const hTiles = Math.max(1, Math.round(ref.height / tilemap.tile_size));
      const layer =
        sprite === "office_chair"
          ? "chairs"
          : sprite === "whiteboard" || sprite === "wall_chart_display"
            ? "wall"
            : "furniture";
      const next = cloneTilemap(tilemap);
      next.furniture.push({
        furniture_id: `custom_${sprite}_${Date.now()}`,
        sprite,
        room_id: roomId,
        x: tx,
        y: ty,
        w: wTiles,
        h: Math.min(2, hTiles),
        layer,
        blocks: layer === "furniture",
        metadata: { placed_by: "operator" },
      });
      next.walkable = recomputeWalkableGrid(next);
      setTilemap(next);
      setValidation(null);
      setEditorStatus({
        message: `Placed ${sprite} at (${tx}, ${ty}) in ${roomId}.`,
        tone: "info",
      });
    },
    [tilemap, manifest]
  );

  const handleRemoveFurnitureAt = React.useCallback(
    (tx: number, ty: number) => {
      if (!tilemap) return;
      const idx = [...tilemap.furniture]
        .reverse()
        .findIndex(
          (f) => tx >= f.x && tx < f.x + f.w && ty >= f.y && ty < f.y + f.h
        );
      if (idx === -1) return;
      const realIdx = tilemap.furniture.length - 1 - idx;
      const removed = tilemap.furniture[realIdx];
      const next = cloneTilemap(tilemap);
      next.furniture.splice(realIdx, 1);
      next.walkable = recomputeWalkableGrid(next);
      setTilemap(next);
      setValidation(null);
      setEditorStatus({
        message: `Removed ${removed?.sprite ?? "furniture"} (${removed?.furniture_id}).`,
        tone: "info",
      });
    },
    [tilemap]
  );

  const handleReassignDesk = React.useCallback(
    (agentId: string, tx: number, ty: number, roomId: string) => {
      if (!tilemap) return;
      const prev = tilemap.desks[agentId];
      if (!prev) return;
      const next = cloneTilemap(tilemap);
      next.desks[agentId] = {
        ...prev,
        x: tx,
        y: ty,
        room_id: roomId === "corridor" ? prev.room_id : roomId,
      };
      setTilemap(next);
      setValidation(null);
      setEditorStatus({
        message: `Reassigned ${agentId} seat to (${tx}, ${ty}) in ${roomId}.`,
        tone: "ok",
      });
    },
    [tilemap]
  );

  const handleToggleWalkable = React.useCallback(
    (tx: number, ty: number) => {
      if (!tilemap) return;
      const next = cloneTilemap(tilemap);
      const row = next.walkable[ty];
      if (!row || row[tx] === undefined) return;
      row[tx] = row[tx] === 1 ? 0 : 1;
      setTilemap(next);
      setValidation(null);
    },
    [tilemap]
  );

  const handleUpdateRoom = React.useCallback(
    (roomId: string, patch: { label?: string; accent_color?: string }) => {
      if (!tilemap) return;
      setTilemap((prev) => {
        if (!prev) return prev;
        return {
          ...prev,
          rooms: prev.rooms.map((r) =>
            r.room_id === roomId ? { ...r, ...patch } : r
          ),
        };
      });
    },
    [tilemap]
  );

  const handleValidateLayout = React.useCallback(() => {
    if (!tilemap) return;
    const report = validateDeskReachability(
      tilemap.walkable,
      tilemap.corridor_spawn,
      tilemap.desks,
      tilemap.meeting_seats
    );
    setValidation(report);
    setEditorStatus({
      message: report.ok
        ? `Valid: ${report.reachableDesks}/${report.totalDesks} desks & ${report.reachableSeats}/${report.totalSeats} seats reachable.`
        : `Blocked: ${report.unreachableAgents.length} desk(s) unreachable.`,
      tone: report.ok ? "ok" : "err",
    });
  }, [tilemap]);

  const handleSaveLayout = React.useCallback(async () => {
    if (!tilemap) return;
    const report = validateDeskReachability(
      tilemap.walkable,
      tilemap.corridor_spawn,
      tilemap.desks,
      tilemap.meeting_seats
    );
    setValidation(report);
    if (!report.ok) {
      setEditorStatus({
        message: "Cannot save: fix unreachable desks first.",
        tone: "err",
      });
      return;
    }

    setEditorBusy(true);
    const payload = tilemapToOfficeLayout(tilemap, theme);
    try {
      await api.office.saveLayout(payload);
      window.localStorage.setItem(DRAFT_STORAGE_KEY, JSON.stringify({ tilemap, theme }));
      setEditorStatus({ message: "Saved layout to backend.", tone: "ok" });
    } catch (err) {
      window.localStorage.setItem(DRAFT_STORAGE_KEY, JSON.stringify({ tilemap, theme }));
      setEditorStatus({
        message: `Backend save failed (${err instanceof Error ? err.message : "offline"}) — kept local browser draft.`,
        tone: "err",
      });
    } finally {
      setEditorBusy(false);
    }
  }, [tilemap, theme]);

  const handleLoadLayout = React.useCallback(async () => {
    if (!canonicalTilemap) return;
    setEditorBusy(true);
    try {
      const saved = await api.office.layout();
      const merged = mergeOfficeLayoutIntoTilemap(canonicalTilemap, saved);
      setTilemap(merged.tilemap);
      if (merged.theme) setTheme(merged.theme);
      setEditorStatus({
        message: merged.applied
          ? "Loaded saved layout from backend."
          : "Backend has legacy coordinates — applied room accents onto 40×28 map.",
        tone: "ok",
      });
    } catch {
      const rawDraft = window.localStorage.getItem(DRAFT_STORAGE_KEY);
      if (rawDraft) {
        const parsed = JSON.parse(rawDraft) as {
          tilemap?: OfficeTilemap;
          theme?: OfficeThemeId;
        };
        if (parsed.tilemap) {
          setTilemap(parsed.tilemap);
          if (parsed.theme) setTheme(parsed.theme);
          setEditorStatus({
            message: "Backend offline — loaded local browser draft.",
            tone: "info",
          });
        }
      } else {
        setEditorStatus({
          message: "Could not load layout (backend offline, no local draft).",
          tone: "err",
        });
      }
    } finally {
      setEditorBusy(false);
    }
  }, [canonicalTilemap]);

  const handleExportJson = React.useCallback(() => {
    if (!tilemap) return;
    const blob = new Blob([JSON.stringify(tilemap, null, 2)], {
      type: "application/json",
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "nexus_office_layout.json";
    a.click();
    URL.revokeObjectURL(url);
    setEditorStatus({ message: "Exported nexus_office_layout.json.", tone: "ok" });
  }, [tilemap]);

  const handleImportJson = React.useCallback(
    async (file: File) => {
      if (!canonicalTilemap) return;
      try {
        const text = await file.text();
        const result = parseImportedOfficeJson(text, canonicalTilemap);
        setTilemap(result.tilemap);
        if (result.theme) setTheme(result.theme);
        setValidation(null);
        setEditorStatus({
          message: `Imported ${result.source} from ${file.name}.`,
          tone: "ok",
        });
      } catch (err) {
        setEditorStatus({
          message:
            err instanceof Error ? err.message : "Failed to import JSON layout.",
          tone: "err",
        });
      }
    },
    [canonicalTilemap]
  );

  const handleResetLayout = React.useCallback(async () => {
    if (!canonicalTilemap) return;
    setEditorBusy(true);
    try {
      // Try /office/layout/reset first, fallback to backend's POST /office/layout.
      try {
        await apiRequest<OfficeLayout>("/office/layout/reset", { method: "POST" });
      } catch {
        await apiRequest<OfficeLayout>("/office/layout", { method: "POST" });
      }
      setEditorStatus({ message: "Reset HQ layout on backend & locally.", tone: "ok" });
    } catch {
      setEditorStatus({
        message: "Restored canonical HQ locally (backend offline/unauthorized).",
        tone: "info",
      });
    } finally {
      setTilemap(cloneTilemap(canonicalTilemap));
      setTheme("institutional_dark");
      setValidation(null);
      window.localStorage.removeItem(DRAFT_STORAGE_KEY);
      setEditorBusy(false);
    }
  }, [canonicalTilemap]);

  // Replay handler — strictly deterministic read-only projection up to index `idx`.
  const handleApplyReplayIndex = React.useCallback(
    (events: OfficeReplayItem[], idx: number) => {
      const next: Record<
        string,
        {
          state?: AgentState;
          room_id?: string;
          status_text?: string;
          speech_bubble?: string | null;
          seq?: number;
          ts?: string;
        }
      > = {};
      for (let i = 0; i <= idx && i < events.length; i += 1) {
        const ev = events[i]!;
        if (!ev.agent_id) continue;
        const prior = next[ev.agent_id] ?? {};
        next[ev.agent_id] = {
          state: ev.state ?? prior.state,
          room_id: ev.room_id ?? prior.room_id,
          status_text: ev.message || ev.event_type,
          speech_bubble:
            typeof ev.payload.speech_bubble === "string"
              ? ev.payload.speech_bubble
              : prior.speech_bubble ?? null,
          seq: ev.sequence_number,
          ts: ev.timestamp_utc,
        };
      }
      setReplayOverrides(next);
    },
    []
  );

  const enterReplayMode = () => {
    setReplayMode(true);
    setReplayOverrides({});
    setEditor((prev) => ({ ...prev, enabled: false }));
  };

  const exitReplayMode = () => {
    setReplayMode(false);
    setReplayOverrides(null);
    api.office
      .snapshot()
      .then((snap) => applySnapshot(snap))
      .catch(() => undefined);
  };

  if (assetError) {
    return (
      <div className="flex h-[60vh] flex-col items-center justify-center rounded-lg border border-[#ef4444]/40 bg-[#111827] p-6 text-center">
        <Building2 className="mb-2 h-8 w-8 text-[#ef4444]" />
        <h1 className="text-sm font-semibold text-[#e5edf8]">
          Virtual Office Assets Unavailable
        </h1>
        <p className="mt-1 text-xs text-[#fca5a5]">{assetError}</p>
      </div>
    );
  }

  return (
    <div className="flex h-[calc(100vh-5.5rem)] min-h-[600px] flex-col gap-2.5">
      {/* Prominent DISCONNECTED banner — NEVER shows stale fake ACTIVE badges */}
      {isDisconnectedLive && (
        <div
          role="alert"
          className="flex shrink-0 flex-wrap items-center justify-between gap-2 rounded-md border border-[#ef4444]/50 bg-[#ef4444]/15 px-3 py-1.5 text-xs text-[#fecaca]"
        >
          <span className="flex items-center gap-2 font-semibold tracking-wide">
            <WifiOff className="h-4 w-4 text-[#ef4444]" />
            <span>DISCONNECTED</span>
            <span className="font-normal text-[#fca5a5]">
              — Backend / WebSocket offline. All 31 agents shown honestly as
              OFFLINE (no simulated active states).
            </span>
          </span>
          <span className="rounded border border-[#ef4444]/40 bg-[#0b111c]/60 px-2 py-0.5 font-mono-num text-[10px]">
            WS: {connectionState}
          </span>
        </div>
      )}

      {/* Compact institutional top toolbar */}
      <header className="flex shrink-0 flex-col gap-2 rounded-lg border border-[#25334a] bg-[#111827] p-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded border border-[#14b8a6]/35 bg-[#14b8a6]/10 text-[#14b8a6]">
              <Building2 className="h-4 w-4" />
            </div>
            <div>
              <h1 className="text-sm font-semibold text-[#e5edf8]">
                NEXUS Virtual Office HQ
              </h1>
              <p className="text-[10px] text-[#8fa1bb]">
                11 rooms · 31 roster agents · 2.5D pixel-art command floor
              </p>
            </div>
          </div>

          {/* Live agent state counters */}
          <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
            <CounterPill label="Active" count={stateCounts.active} tone="emerald" />
            <CounterPill label="Idle" count={stateCounts.idle} tone="slate" />
            <CounterPill
              label="Degraded"
              count={stateCounts.degraded + stateCounts.error}
              tone="amber"
            />
            <CounterPill
              label="Offline"
              count={stateCounts.offline}
              tone="muted"
            />
          </div>

          {/* View & control toggles */}
          <div className="flex flex-wrap items-center gap-1.5">
            {tilemap && (
              <select
                aria-label="Room quick-jump"
                value={selectedRoomId ?? ""}
                onChange={(e) => {
                  const room = tilemap.rooms.find(
                    (r) => r.room_id === e.target.value
                  );
                  if (room) jumpToRoom(room);
                }}
                className="h-7 rounded border border-[#25334a] bg-[#0b111c] px-2 text-[11px] text-[#e5edf8]"
              >
                <option value="">Jump to Room…</option>
                {tilemap.rooms.map((r) => (
                  <option key={r.room_id} value={r.room_id}>
                    {r.label}
                  </option>
                ))}
              </select>
            )}

            <Button
              size="sm"
              variant={lowPerformanceMode ? "secondary" : "outline"}
              className="h-7 px-2 text-[11px]"
              onClick={toggleLowPerformanceMode}
              title="Toggle Low-Performance Mode"
            >
              <Zap
                className={cn(
                  "h-3.5 w-3.5",
                  lowPerformanceMode ? "text-[#f59e0b]" : "text-[#8fa1bb]"
                )}
              />
              {lowPerformanceMode ? "Low-Perf ON" : "Low-Perf"}
            </Button>

            <Button
              size="sm"
              variant={officeCanvasEnabled ? "outline" : "secondary"}
              className="h-7 px-2 text-[11px]"
              onClick={() => setOfficeCanvasEnabled(!officeCanvasEnabled)}
              title="Toggle PixiJS/Canvas rendering (panels remain 100% functional)"
            >
              {officeCanvasEnabled ? (
                <Eye className="h-3.5 w-3.5 text-[#14b8a6]" />
              ) : (
                <EyeOff className="h-3.5 w-3.5 text-[#f59e0b]" />
              )}
              {officeCanvasEnabled ? "Canvas On" : "Canvas Off"}
            </Button>

            <Button
              size="sm"
              variant={rightPanel === "meetings" ? "default" : "outline"}
              className="h-7 px-2 text-[11px]"
              onClick={() =>
                setRightPanel((p) => (p === "meetings" ? "inspector" : "meetings"))
              }
            >
              <Users className="h-3.5 w-3.5" />
              Meetings
            </Button>

            <Button
              size="sm"
              variant={editor.enabled ? "default" : "outline"}
              className="h-7 px-2 text-[11px]"
              onClick={toggleEditorMode}
              disabled={replayMode}
            >
              <PencilRuler className="h-3.5 w-3.5" />
              Editor
            </Button>

            <Button
              size="sm"
              variant={replayMode ? "secondary" : "outline"}
              className={cn(
                "h-7 px-2 text-[11px]",
                replayMode && "border-[#f59e0b]/60 text-[#fcd34d]"
              )}
              onClick={() => (replayMode ? exitReplayMode() : enterReplayMode())}
            >
              <History className="h-3.5 w-3.5" />
              {replayMode ? "Exit Replay" : "Replay"}
            </Button>
          </div>
        </div>

        {/* Division filter chips */}
        <div className="flex flex-wrap items-center gap-1 border-t border-[#25334a]/70 pt-2">
          <span className="mr-1 text-[10px] font-semibold tracking-wider text-[#64748b] uppercase">
            Filter:
          </span>
          {DIVISION_FILTERS.map((div) => {
            const active = divisionFilter === div;
            return (
              <button
                key={div}
                type="button"
                onClick={() => setDivisionFilter(div)}
                className={cn(
                  "rounded border px-2 py-0.5 text-[10px] font-medium transition-colors",
                  active
                    ? "border-[#14b8a6] bg-[#14b8a6]/15 text-[#5eead4]"
                    : "border-[#25334a] bg-[#0b111c] text-[#8fa1bb] hover:text-[#e5edf8]"
                )}
              >
                {DIVISION_SHORT_LABELS[div]}
              </button>
            );
          })}
          <span className="ml-auto hidden items-center gap-1 text-[10px] text-[#64748b] lg:flex">
            <LayoutGrid className="h-3 w-3" />
            Scroll to zoom · Drag to pan · Click agent to inspect
          </span>
        </div>
      </header>

      {/* Main split workspace: Canvas/Roster + Minimap | Right Panel */}
      <div className="grid min-h-0 flex-1 grid-cols-1 gap-2.5 lg:grid-cols-[minmax(0,1fr)_336px]">
        {/* Left: Primary office stage + compact minimap footer */}
        <div className="flex min-h-0 flex-col gap-2">
          <div className="min-h-[340px] flex-1">
            {!tilemap || !manifest ? (
              <div className="flex h-full items-center justify-center rounded-lg border border-[#25334a] bg-[#0b111c] text-xs text-[#8fa1bb]">
                Loading NEXUS HQ tilemap & 31 character sprites…
              </div>
            ) : officeCanvasEnabled ? (
              <PixiOfficeCanvas
                tilemap={tilemap}
                manifest={manifest}
                agents={liveAgents}
                beams={activeBeams}
                selectedAgentId={selectedAgentId}
                divisionFilter={divisionFilter}
                theme={theme}
                fpsCap={30}
                lowPerformanceMode={lowPerformanceMode}
                focusTarget={focusTarget}
                editor={editor}
                replayMode={replayMode}
                onSelectAgent={handleSelectAgent}
                onViewportChange={setViewport}
                onPlaceFurniture={handlePlaceFurniture}
                onRemoveFurnitureAt={handleRemoveFurnitureAt}
                onReassignDesk={handleReassignDesk}
                onToggleWalkable={handleToggleWalkable}
                onSelectRoomForEdit={(rid) =>
                  setEditor((prev) => ({ ...prev, selectedRoomId: rid }))
                }
              />
            ) : (
              <OfficeRosterPanel
                rooms={tilemap.rooms}
                agents={liveAgents}
                selectedAgentId={selectedAgentId}
                divisionFilter={divisionFilter}
                onSelectAgent={(aid) => handleSelectAgent(aid)}
              />
            )}
          </div>

          {tilemap && (
            <div className="shrink-0">
              <OfficeMinimap
                tilemap={tilemap}
                agents={liveAgents}
                viewport={viewport}
                selectedAgentId={selectedAgentId}
                selectedRoomId={selectedRoomId}
                onJumpToWorld={jumpToWorld}
                onJumpToRoom={jumpToRoom}
              />
            </div>
          )}
        </div>

        {/* Right: Inspector / Meeting Room / Layout Editor */}
        <div className="min-h-[280px] overflow-hidden">
          {rightPanel === "editor" && editor.enabled && tilemap && manifest ? (
            <OfficeEditorToolbar
              editor={editor}
              tilemap={tilemap}
              manifest={manifest}
              theme={theme}
              validation={validation}
              statusMessage={editorStatus?.message ?? null}
              statusTone={editorStatus?.tone ?? "info"}
              busy={editorBusy}
              onChangeEditor={(patch) =>
                setEditor((prev) => ({ ...prev, ...patch }))
              }
              onChangeTheme={setTheme}
              onUpdateRoom={handleUpdateRoom}
              onValidate={handleValidateLayout}
              onSave={() => void handleSaveLayout()}
              onLoad={() => void handleLoadLayout()}
              onExportJson={handleExportJson}
              onImportJson={(file) => void handleImportJson(file)}
              onReset={() => void handleResetLayout()}
              onClose={() => {
                setEditor((prev) => ({ ...prev, enabled: false }));
                setRightPanel("inspector");
              }}
            />
          ) : rightPanel === "meetings" ? (
            <MeetingRoomPanel
              activeMeetingsRaw={activeMeetingsRaw}
              agentsById={liveAgentsMap}
              backendOnline={backendOnline}
              onSelectAgent={(aid) => {
                focusAgentDesk(aid);
                setRightPanel("inspector");
              }}
              onClose={() => setRightPanel("inspector")}
            />
          ) : (
            <AgentInspectorDrawer
              agent={selectedAgent}
              rooms={tilemap?.rooms ?? []}
              recentEvents={recentEvents}
              backendOnline={backendOnline}
              onClose={() => setSelectedAgentId(null)}
              onFocusDesk={focusAgentDesk}
            />
          )}
        </div>
      </div>

      {/* Bottom: Historical Playback Bar (read-only) */}
      {replayMode && (
        <OfficeReplayBar
          backendOnline={backendOnline}
          onApplyReplayIndex={handleApplyReplayIndex}
          onExit={exitReplayMode}
        />
      )}
    </div>
  );
}

function CounterPill({
  label,
  count,
  tone,
}: {
  label: string;
  count: number;
  tone: "emerald" | "slate" | "amber" | "muted";
}) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded border px-2 py-0.5 font-medium",
        tone === "emerald" &&
          "border-[#10b981]/35 bg-[#10b981]/10 text-[#6ee7b7]",
        tone === "slate" && "border-[#25334a] bg-[#172133] text-[#cbd5e1]",
        tone === "amber" &&
          "border-[#f59e0b]/40 bg-[#f59e0b]/10 text-[#fcd34d]",
        tone === "muted" && "border-[#25334a] bg-[#0b111c] text-[#8fa1bb]"
      )}
    >
      <span>{label}</span>
      <span className="font-mono-num font-bold">{count}</span>
    </span>
  );
}

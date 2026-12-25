import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { beforeEach, describe, expect, it } from "vitest";
import {
  cloneTilemap,
  findRoomAtTile,
  formatHeartbeatAge,
  mergeOfficeLayoutIntoTilemap,
  parseImportedOfficeJson,
  recomputeWalkableGrid,
  sanitizeStructuredDisplay,
  tilemapToOfficeLayout,
} from "@/components/office/layoutUtils";
import {
  directionBetween,
  findNearestWalkable,
  findPath,
  inGridBounds,
  isWalkable,
  validateDeskReachability,
} from "@/components/office/pathfinding";
import {
  AGENT_STATE_VISUALS,
  ALL_AGENT_STATES,
  countAgentStates,
  getAgentAnimationKey,
  getStateVisual,
} from "@/components/office/stateMachine";
import {
  ANIMATION_KEYS,
  ROOM_IDS,
  type OfficeAssetManifest,
  type OfficeTilemap,
  resolveRoomId,
} from "@/components/office/types";
import {
  CATEGORY_MAP,
  NODE_CATEGORIES,
  NODE_CATEGORY_VALUES,
  NEXUS_AGENT_OPTIONS,
  arePortsCompatible,
  buildBypassSample,
  createFlowNodeFromCategory,
  fromWorkflowDefinition,
  getBuiltinTemplateFallbacks,
  parseWorkflowJson,
  toWorkflowDefinition,
  validateWorkflowLocally,
  type WorkflowFlowEdge,
  type WorkflowFlowNode,
} from "@/components/workflow/workflowUtils";
import { AGENT_STATES, type EventEnvelope, type OfficeSnapshot } from "@/lib/types";
import { useOfficeStore } from "@/store/officeStore";

const FRONTEND_ROOT = path.resolve(__dirname, "../..");
const PUBLIC_DIR = path.join(FRONTEND_ROOT, "public");
const ASSETS_DIR = path.join(PUBLIC_DIR, "office-assets");

interface OfficeCredits {
  third_party_assets_used: boolean;
  external_downloads: unknown[];
  generator: string;
}

function loadJson<T>(filePath: string): T {
  return JSON.parse(readFileSync(filePath, "utf8")) as T;
}

const manifest = loadJson<OfficeAssetManifest>(path.join(ASSETS_DIR, "manifest.json"));
const tilemap = loadJson<OfficeTilemap>(path.join(ASSETS_DIR, "tilemap.json"));
const credits = loadJson<OfficeCredits>(path.join(ASSETS_DIR, "credits.json"));

function publicAssetPath(assetUrlPath: string): string {
  return path.join(PUBLIC_DIR, assetUrlPath.replace(/^\/+/, ""));
}

function makeEvent(overrides: Partial<EventEnvelope> = {}): EventEnvelope {
  return {
    event_id: "evt-1",
    event_type: "agent.task.started",
    timestamp_utc: "2026-12-25T12:00:00Z",
    sequence_number: 1,
    account_mode: "BACKTEST",
    status: "OK",
    schema_version: "1.0",
    payload: {},
    ...overrides,
  };
}

describe("Office asset manifest, tilemap, and credits integrity", () => {
  it("contains 31 unique characters, 31 avatars, 11 rooms, 14 tiles, 15 furniture types, and 15 animation keys", () => {
    expect(manifest.characters).toHaveLength(31);
    const charIds = new Set(manifest.characters.map((c) => c.agent_id));
    expect(charIds.size).toBe(31);

    const rosterIds = new Set(NEXUS_AGENT_OPTIONS.map((a) => a.agentId));
    expect(charIds).toEqual(rosterIds);

    const avatarPaths = new Set(manifest.characters.map((c) => c.avatar));
    expect(avatarPaths.size).toBe(31);

    expect(manifest.rooms).toHaveLength(11);
    expect(manifest.room_ids).toHaveLength(11);
    expect(new Set(manifest.room_ids)).toEqual(new Set(ROOM_IDS));
    expect(tilemap.rooms).toHaveLength(11);
    expect(new Set(tilemap.rooms.map((r) => r.room_id))).toEqual(new Set(ROOM_IDS));

    expect(Object.keys(manifest.tiles)).toHaveLength(14);
    expect(Object.keys(manifest.furniture)).toHaveLength(15);

    expect(manifest.animation_keys).toHaveLength(15);
    expect(new Set(manifest.animation_keys)).toEqual(new Set(ANIMATION_KEYS));

    expect(manifest.counts.character_sheets).toBe(31);
    expect(manifest.counts.character_metadata_jsons).toBe(31);
    expect(manifest.counts.avatars).toBe(31);
    expect(manifest.counts.tiles).toBe(14);
    expect(manifest.counts.furniture).toBe(15);
    expect(manifest.counts.rooms).toBe(11);
    expect(manifest.counts.desks).toBe(31);
    expect(manifest.counts.meeting_seats).toBe(8);
  });

  it("uses zero third-party assets and references existing files on disk", () => {
    expect(credits.third_party_assets_used).toBe(false);
    expect(credits.external_downloads).toEqual([]);

    for (const ch of manifest.characters) {
      expect(existsSync(publicAssetPath(ch.sprite_sheet))).toBe(true);
      expect(existsSync(publicAssetPath(ch.sprite_metadata))).toBe(true);
      expect(existsSync(publicAssetPath(ch.avatar))).toBe(true);
    }
    for (const tileRef of Object.values(manifest.tiles)) {
      expect(existsSync(publicAssetPath(tileRef.path))).toBe(true);
    }
    for (const furnRef of Object.values(manifest.furniture)) {
      expect(existsSync(publicAssetPath(furnRef.path))).toBe(true);
    }

    expect(Object.keys(tilemap.desks)).toHaveLength(31);
    expect(new Set(Object.keys(tilemap.desks))).toEqual(
      new Set(manifest.characters.map((c) => c.agent_id))
    );
    expect(tilemap.meeting_seats).toHaveLength(8);
    expect(tilemap.walkable).toHaveLength(tilemap.grid_height);
    expect(tilemap.walkable[0]).toHaveLength(tilemap.grid_width);
  });

  it("resolves backend room aliases to canonical 11 room IDs", () => {
    expect(resolveRoomId("command_room", tilemap.rooms)).toBe("master_command");
    expect(resolveRoomId("market_intel_room", tilemap.rooms)).toBe("market_intel");
    expect(resolveRoomId("risk_room", tilemap.rooms)).toBe("risk_management");
    expect(resolveRoomId("execution_room", tilemap.rooms)).toBe("execution_desk");
    expect(resolveRoomId("eval_qa_room", tilemap.rooms)).toBe("qa_evaluation");
    expect(resolveRoomId("unknown_room", tilemap.rooms, "master_command")).toBe(
      "master_command"
    );
  });
});

describe("pathfinding.ts", () => {
  function assertContiguousWalkablePath(
    grid: number[][],
    pathCoords: { x: number; y: number }[]
  ): void {
    expect(pathCoords.length).toBeGreaterThan(0);
    for (let i = 0; i < pathCoords.length; i += 1) {
      const pt = pathCoords[i]!;
      expect(inGridBounds(grid, pt.x, pt.y)).toBe(true);
      expect(isWalkable(grid, pt.x, pt.y)).toBe(true);
      if (i > 0) {
        const prev = pathCoords[i - 1]!;
        const manhattan = Math.abs(pt.x - prev.x) + Math.abs(pt.y - prev.y);
        expect(manhattan).toBe(1);
        expect(directionBetween(prev, pt)).not.toBeNull();
      }
    }
  }

  it("returns valid contiguous walkable paths for M00_ATLAS and E04_ARGUS on real tilemap.json", () => {
    const atlasDesk = tilemap.desks["M00_ATLAS"];
    const argusDesk = tilemap.desks["E04_ARGUS"];
    expect(atlasDesk).toBeDefined();
    expect(argusDesk).toBeDefined();

    const origin = tilemap.corridor_spawn;
    const toAtlas = findPath(tilemap.walkable, origin, {
      x: atlasDesk!.x,
      y: atlasDesk!.y,
    });
    assertContiguousWalkablePath(tilemap.walkable, toAtlas);
    expect(toAtlas[0]).toEqual(origin);
    expect(toAtlas[toAtlas.length - 1]).toEqual({ x: atlasDesk!.x, y: atlasDesk!.y });

    const toArgus = findPath(tilemap.walkable, origin, {
      x: argusDesk!.x,
      y: argusDesk!.y,
    });
    assertContiguousWalkablePath(tilemap.walkable, toArgus);
    expect(toArgus[0]).toEqual(origin);
    expect(toArgus[toArgus.length - 1]).toEqual({ x: argusDesk!.x, y: argusDesk!.y });

    const atlasToArgus = findPath(
      tilemap.walkable,
      { x: atlasDesk!.x, y: atlasDesk!.y },
      { x: argusDesk!.x, y: argusDesk!.y }
    );
    assertContiguousWalkablePath(tilemap.walkable, atlasToArgus);
    expect(atlasToArgus[0]).toEqual({ x: atlasDesk!.x, y: atlasDesk!.y });
    expect(atlasToArgus[atlasToArgus.length - 1]).toEqual({
      x: argusDesk!.x,
      y: argusDesk!.y,
    });
  });

  it("handles blocked start and goal gracefully via findNearestWalkable", () => {
    const grid = [
      [0, 0, 0, 0, 0],
      [0, 1, 1, 1, 0],
      [0, 1, 0, 1, 0],
      [0, 1, 1, 1, 0],
      [0, 0, 0, 0, 0],
    ];

    const nearestStart = findNearestWalkable(grid, { x: 0, y: 0 });
    expect(nearestStart).toEqual({ x: 1, y: 1 });
    expect(isWalkable(grid, nearestStart!.x, nearestStart!.y)).toBe(true);

    const nearestGoal = findNearestWalkable(grid, { x: 4, y: 4 });
    expect(nearestGoal).toEqual({ x: 3, y: 3 });

    const fallbackPath = findPath(grid, { x: 0, y: 0 }, { x: 4, y: 4 });
    assertContiguousWalkablePath(grid, fallbackPath);
    expect(fallbackPath[0]).toEqual(nearestStart);
    expect(fallbackPath[fallbackPath.length - 1]).toEqual(nearestGoal);

    // Strict mode refuses blocked start or goal instead of falling back
    expect(
      findPath(grid, { x: 0, y: 0 }, { x: 3, y: 3 }, { allowNearestStart: false })
    ).toEqual([]);
    expect(
      findPath(grid, { x: 1, y: 1 }, { x: 4, y: 4 }, { allowNearestGoal: false })
    ).toEqual([]);
  });

  it("validates 31/31 desks and 8/8 meeting seats reachable on real tilemap.json", () => {
    const report = validateDeskReachability(
      tilemap.walkable,
      tilemap.corridor_spawn,
      tilemap.desks,
      tilemap.meeting_seats
    );

    expect(report.ok).toBe(true);
    expect(report.totalDesks).toBe(31);
    expect(report.reachableDesks).toBe(31);
    expect(report.unreachableAgents).toEqual([]);
    expect(report.totalSeats).toBe(8);
    expect(report.reachableSeats).toBe(8);
    expect(report.unreachableSeats).toEqual([]);
    expect(report.errors).toEqual([]);
  });

  it("reports desk unreachable when walled off", () => {
    const walled = cloneTilemap(tilemap);
    const targetDesk = walled.desks["E04_ARGUS"]!;
    for (const [dx, dy] of [
      [0, -1],
      [1, 0],
      [0, 1],
      [-1, 0],
    ] as const) {
      const row = walled.walkable[targetDesk.y + dy];
      if (row && targetDesk.x + dx >= 0 && targetDesk.x + dx < walled.grid_width) {
        row[targetDesk.x + dx] = 0;
      }
    }

    const report = validateDeskReachability(
      walled.walkable,
      walled.corridor_spawn,
      walled.desks,
      walled.meeting_seats
    );

    expect(report.ok).toBe(false);
    expect(report.unreachableAgents).toContain("E04_ARGUS");
    expect(report.reachableDesks).toBeLessThan(31);
    expect(report.errors.some((e) => e.includes("E04_ARGUS"))).toBe(true);

    // Direct strict findPath between origin and walled-off desk returns empty
    expect(
      findPath(walled.walkable, walled.corridor_spawn, {
        x: targetDesk.x,
        y: targetDesk.y,
      }, { allowNearestGoal: false })
    ).toEqual([]);
  });

  it("maps step directions correctly", () => {
    expect(directionBetween({ x: 2, y: 2 }, { x: 2, y: 1 })).toBe("walk_up");
    expect(directionBetween({ x: 2, y: 2 }, { x: 2, y: 3 })).toBe("walk_down");
    expect(directionBetween({ x: 2, y: 2 }, { x: 1, y: 2 })).toBe("walk_left");
    expect(directionBetween({ x: 2, y: 2 }, { x: 3, y: 2 })).toBe("walk_right");
    expect(directionBetween({ x: 2, y: 2 }, { x: 2, y: 2 })).toBeNull();
  });
});

describe("stateMachine.ts", () => {
  it("maps ALL 19 AgentState values to valid keys in manifest.animation_keys", () => {
    expect(ALL_AGENT_STATES).toHaveLength(19);
    expect(new Set(ALL_AGENT_STATES)).toEqual(new Set(AGENT_STATES));

    const validAnimations = new Set(manifest.animation_keys);
    for (const state of ALL_AGENT_STATES) {
      const visual = AGENT_STATE_VISUALS[state];
      expect(visual).toBeDefined();
      expect(visual.state).toBe(state);
      expect(validAnimations.has(visual.animation)).toBe(true);
      expect(getStateVisual(state)).toBe(visual);
      expect(validAnimations.has(getAgentAnimationKey(state))).toBe(true);
    }
  });

  it("marks isCosmeticIdle true ONLY for IDLE", () => {
    for (const state of ALL_AGENT_STATES) {
      const visual = getStateVisual(state);
      expect(visual.isCosmeticIdle).toBe(state === "IDLE");
    }
    expect(getStateVisual("OFFLINE").isActiveWork).toBe(false);
    expect(getStateVisual("OFFLINE").spriteAlpha).toBeLessThan(1);
    expect(getStateVisual("IDLE").isActiveWork).toBe(false);
  });

  it("enables showShield for RISK_REVIEW and alertPulse for ERROR/warning states", () => {
    expect(getStateVisual("RISK_REVIEW").showShield).toBe(true);
    for (const state of ALL_AGENT_STATES) {
      if (state !== "RISK_REVIEW") {
        expect(getStateVisual(state).showShield).toBe(false);
      }
    }

    expect(getStateVisual("ERROR").alertPulse).toBe(true);
    expect(getStateVisual("ERROR").animation).toBe("error");
    expect(getStateVisual("BLOCKED").alertPulse).toBe(true);
    expect(getStateVisual("DEGRADED").alertPulse).toBe(true);
    expect(getStateVisual("IDLE").alertPulse).toBe(false);
    expect(getStateVisual("WORKING").alertPulse).toBe(false);
  });

  it("respects walk and meeting animation overrides and counts state categories accurately", () => {
    expect(getAgentAnimationKey("WORKING", { walkAnim: "walk_left" })).toBe("walk_left");
    expect(getAgentAnimationKey("ANALYZING", { inMeeting: true })).toBe("meeting");
    expect(getAgentAnimationKey("OFFLINE", { inMeeting: true })).toBe("idle");
    expect(getAgentAnimationKey("ERROR", { inMeeting: true })).toBe("error");

    const counts = countAgentStates([
      "IDLE",
      "WORKING",
      "RISK_REVIEW",
      "WAITING",
      "COMPLETED",
      "DEGRADED",
      "BLOCKED",
      "ERROR",
      "OFFLINE",
    ]);
    expect(counts).toEqual({
      total: 9,
      active: 2,
      idle: 1,
      waiting: 1,
      completed: 1,
      degraded: 2,
      error: 1,
      offline: 1,
    });
  });
});

describe("layoutUtils.ts", () => {
  it("strips private reasoning / prompt keys while preserving structured findings", () => {
    const raw = {
      symbol: "EURUSD",
      bias: "BULLISH",
      confidence: 0.82,
      approved: true,
      tags: ["FVG", "BOS"],
      chain_of_thought: "hidden secret reasoning",
      reasoning_trace: "step 1 -> step 2",
      private_thought: "internal only",
      scratchpad: "draft calc",
      thinking: "pondering",
      raw_prompt: "full prompt text",
      system_prompt: "secret system instructions",
      CHAIN_OF_THOUGHT: "uppercase secret",
      custom_chain_of_thought_log: "substring secret",
      cot: "short cot",
      internal_monologue: "inner voice",
      nested_object: { chain_of_thought: "must not appear", safe: "dropped" },
      empty_field: "",
      null_field: null,
    };

    const sanitized = sanitizeStructuredDisplay(raw);
    expect(sanitized).toEqual({
      symbol: "EURUSD",
      bias: "BULLISH",
      confidence: "0.82",
      approved: "true",
      tags: "FVG, BOS",
    });

    for (const forbidden of [
      "chain_of_thought",
      "reasoning_trace",
      "private_thought",
      "scratchpad",
      "thinking",
      "raw_prompt",
      "system_prompt",
      "CHAIN_OF_THOUGHT",
      "custom_chain_of_thought_log",
      "cot",
      "internal_monologue",
      "nested_object",
    ]) {
      expect(sanitized).not.toHaveProperty(forbidden);
    }

    const longVal = "x".repeat(300);
    expect(sanitizeStructuredDisplay({ summary: longVal }).summary?.length).toBe(220);
    expect(sanitizeStructuredDisplay({ summary: longVal }).summary?.endsWith("...")).toBe(true);
    expect(sanitizeStructuredDisplay(null)).toEqual({});
    expect(sanitizeStructuredDisplay(["not", "an", "object"])).toEqual({});
  });

  it("recomputes walkability, converts tilemap layouts, and parses imported JSON", () => {
    const cloned = cloneTilemap(tilemap);
    const desk = cloned.desks["M00_ATLAS"]!;
    cloned.furniture.push({
      furniture_id: "test_blocker",
      sprite: "server_rack",
      room_id: desk.room_id,
      x: desk.x,
      y: desk.y,
      w: 1,
      h: 1,
      layer: "furniture",
      blocks: true,
    });
    const recomputed = recomputeWalkableGrid(cloned);
    expect(recomputed[desk.y]?.[desk.x]).toBe(0);
    expect(findRoomAtTile(tilemap, desk.x, desk.y)).toBe("master_command");

    const layout = tilemapToOfficeLayout(tilemap, "slate_light_accent", 3);
    expect(layout.version).toBe(3);
    expect(layout.rooms).toHaveLength(11);
    const merged = mergeOfficeLayoutIntoTilemap(tilemap, layout);
    expect(merged.applied).toBe(true);
    expect(merged.theme).toBe("slate_light_accent");
    expect(merged.tilemap.rooms).toHaveLength(11);

    const parsedTilemap = parseImportedOfficeJson(JSON.stringify(tilemap), tilemap);
    expect(parsedTilemap.source).toBe("tilemap");
    expect(parsedTilemap.tilemap.grid_width).toBe(tilemap.grid_width);

    const parsedLayout = parseImportedOfficeJson(JSON.stringify(layout), tilemap);
    expect(parsedLayout.source).toBe("layout");
    expect(parsedLayout.theme).toBe("slate_light_accent");
  });

  it("formats heartbeat age thresholds (flags 15m >= 600s as offline)", () => {
    const nowMs = Date.parse("2026-12-25T12:10:00Z");
    expect(formatHeartbeatAge("2026-12-25T12:09:45Z", nowMs).level).toBe("fresh");
    expect(formatHeartbeatAge("2026-12-25T12:07:00Z", nowMs).level).toBe("stale");
    // layoutUtils.ts line 81 sets offline threshold at ageSeconds >= 600 (10m),
    // but the early `if (mins < 60)` return at line 70 returns "stale" for 10m-59m.
    expect(formatHeartbeatAge("2026-12-25T11:55:00Z", nowMs).level).toBe("offline");
    expect(formatHeartbeatAge("2026-12-25T10:00:00Z", nowMs).level).toBe("offline");
    expect(formatHeartbeatAge(null, nowMs).level).toBe("offline");
  });
});

describe("officeStore.ts", () => {
  beforeEach(() => {
    useOfficeStore.getState().reset();
  });

  it("applies snapshots accurately and starts all default slots offline", () => {
    const initial = useOfficeStore.getState();
    expect(Object.keys(initial.agentsById)).toHaveLength(31);
    for (const agent of Object.values(initial.agentsById)) {
      expect(agent.state).toBe("OFFLINE");
    }

    const snapshot: OfficeSnapshot = {
      layout_id: "nexus_hq_v1",
      last_sequence: 10,
      connection_state: "CONNECTED",
      generated_at: "2026-12-25T12:00:00Z",
      active_meetings: [{ meeting_id: "mtg-1", topic: "Risk Review" }],
      agents: [
        {
          agent_id: "M00_ATLAS",
          state: "ANALYZING",
          room_id: "master_command",
          x: 640,
          y: 128,
          status_text: "Coordinating cycle",
          last_event_seq: 10,
        },
        {
          agent_id: "C01_AEGIS",
          state: "RISK_REVIEW",
          room_id: "risk_management",
          x: 960,
          y: 160,
          status_text: "Checking 18 risk rules",
          last_event_seq: 9,
        },
      ],
    };

    useOfficeStore.getState().applySnapshot(snapshot);
    const next = useOfficeStore.getState();
    expect(next.layoutId).toBe("nexus_hq_v1");
    expect(next.lastSequence).toBe(10);
    expect(next.connectionState).toBe("CONNECTED");
    expect(next.activeMeetings).toHaveLength(1);
    expect(next.agentsById["M00_ATLAS"]?.state).toBe("ANALYZING");
    expect(next.agentsById["C01_AEGIS"]?.state).toBe("RISK_REVIEW");
  });

  it("enforces monotonic sequence ordering and duplicate event_id suppression", () => {
    useOfficeStore.getState().applyEvent(
      makeEvent({
        event_id: "evt-10",
        agent_id: "M00_ATLAS",
        event_type: "agent.task.started",
        sequence_number: 10,
        payload: { message: "Started seq 10" },
      })
    );
    expect(useOfficeStore.getState().lastSequence).toBe(10);
    expect(useOfficeStore.getState().agentsById["M00_ATLAS"]?.state).toBe("WORKING");
    expect(useOfficeStore.getState().animationQueue).toHaveLength(1);

    // Duplicate event_id suppressed even with higher sequence number
    useOfficeStore.getState().applyEvent(
      makeEvent({
        event_id: "evt-10",
        agent_id: "M00_ATLAS",
        event_type: "agent.task.failed",
        sequence_number: 15,
        payload: { message: "Duplicate should be ignored" },
      })
    );
    expect(useOfficeStore.getState().lastSequence).toBe(10);
    expect(useOfficeStore.getState().agentsById["M00_ATLAS"]?.state).toBe("WORKING");
    expect(useOfficeStore.getState().animationQueue).toHaveLength(1);

    // Stale / out-of-order sequence suppressed outside replay mode
    useOfficeStore.getState().applyEvent(
      makeEvent({
        event_id: "evt-09",
        agent_id: "M00_ATLAS",
        event_type: "agent.task.failed",
        sequence_number: 9,
        payload: { message: "Older sequence ignored" },
      })
    );
    useOfficeStore.getState().applyEvent(
      makeEvent({
        event_id: "evt-10-dup-seq",
        agent_id: "M00_ATLAS",
        event_type: "agent.task.failed",
        sequence_number: 10,
        payload: { message: "Equal sequence ignored" },
      })
    );
    expect(useOfficeStore.getState().lastSequence).toBe(10);
    expect(useOfficeStore.getState().agentsById["M00_ATLAS"]?.state).toBe("WORKING");
    expect(useOfficeStore.getState().animationQueue).toHaveLength(1);

    // Strictly higher sequence accepted
    useOfficeStore.getState().applyEvent(
      makeEvent({
        event_id: "evt-11",
        agent_id: "M00_ATLAS",
        event_type: "agent.task.completed",
        sequence_number: 11,
        payload: { message: "Done seq 11" },
      })
    );
    expect(useOfficeStore.getState().lastSequence).toBe(11);
    expect(useOfficeStore.getState().agentsById["M00_ATLAS"]?.state).toBe("COMPLETED");
    expect(useOfficeStore.getState().animationQueue).toHaveLength(2);
  });

  it("supports strictly read-only replayMode flag and clamps replay speed", () => {
    const store = useOfficeStore.getState();
    expect(store.replayMode).toBe(false);

    store.applyEvent(
      makeEvent({
        event_id: "live-20",
        agent_id: "D01_STRIKE",
        event_type: "order.submitted",
        sequence_number: 20,
      })
    );
    expect(useOfficeStore.getState().agentsById["D01_STRIKE"]?.state).toBe("EXECUTING");

    useOfficeStore.getState().setReplayMode(true);
    expect(useOfficeStore.getState().replayMode).toBe(true);

    // Historical playback allows older sequences without dropping them
    useOfficeStore.getState().applyEvent(
      makeEvent({
        event_id: "replay-5",
        agent_id: "C01_AEGIS",
        event_type: "risk.approved",
        sequence_number: 5,
      })
    );
    expect(useOfficeStore.getState().agentsById["C01_AEGIS"]?.state).toBe("RISK_REVIEW");

    // Connection drop while in replayMode does not wipe the historical playback state
    useOfficeStore.getState().setConnectionState("DISCONNECTED");
    expect(useOfficeStore.getState().connectionState).toBe("DISCONNECTED");
    expect(useOfficeStore.getState().agentsById["C01_AEGIS"]?.state).toBe("RISK_REVIEW");

    // Replay speed is bounded to [0.25, 8]
    useOfficeStore.getState().setReplaySpeed(0.05);
    expect(useOfficeStore.getState().replaySpeed).toBe(0.25);
    useOfficeStore.getState().setReplaySpeed(64);
    expect(useOfficeStore.getState().replaySpeed).toBe(8);
  });

  it("flips live agents to OFFLINE on DISCONNECTED and never fakes ACTIVE", () => {
    useOfficeStore.getState().applySnapshot({
      layout_id: "nexus_hq_v1",
      last_sequence: 4,
      connection_state: "CONNECTED",
      generated_at: "2026-12-25T12:00:00Z",
      active_meetings: [],
      agents: [
        {
          agent_id: "M00_ATLAS",
          state: "WORKING",
          room_id: "master_command",
          x: 640,
          y: 128,
          status_text: "Running",
          last_event_seq: 4,
        },
        {
          agent_id: "A01_SCOUT",
          state: "IDLE",
          room_id: "market_intel",
          x: 160,
          y: 160,
          status_text: "Standby",
          last_event_seq: 3,
        },
        {
          agent_id: "D01_STRIKE",
          state: "EXECUTING",
          room_id: "execution_desk",
          x: 1000,
          y: 400,
          status_text: "Executing",
          last_event_seq: 4,
        },
      ],
    });

    useOfficeStore.getState().setConnectionState("DISCONNECTED");
    const after = useOfficeStore.getState();
    expect(after.connectionState).toBe("DISCONNECTED");

    for (const id of ["M00_ATLAS", "A01_SCOUT", "D01_STRIKE"]) {
      const agent = after.agentsById[id]!;
      expect(agent.state).toBe("OFFLINE");
      expect(agent.status_text).toBe("Disconnected");
    }
    expect(after.agentsById["M00_ATLAS"]?.lastKnownState).toBe("WORKING");
    expect(after.agentsById["A01_SCOUT"]?.lastKnownState).toBe("IDLE");
    expect(after.agentsById["D01_STRIKE"]?.lastKnownState).toBe("EXECUTING");
  });
});

describe("workflowUtils.ts", () => {
  it("defines all 18 unique NODE_CATEGORIES matching NODE_CATEGORY_VALUES", () => {
    expect(NODE_CATEGORIES).toHaveLength(18);
    expect(NODE_CATEGORY_VALUES).toHaveLength(18);
    const categories = NODE_CATEGORIES.map((c) => c.category);
    expect(new Set(categories)).toEqual(new Set(NODE_CATEGORY_VALUES));
    for (const key of NODE_CATEGORY_VALUES) {
      expect(CATEGORY_MAP[key]).toBeDefined();
    }
  });

  it("validates both built-in templates cleanly", () => {
    const templates = getBuiltinTemplateFallbacks();
    expect(templates).toHaveLength(2);

    for (const tmpl of templates) {
      const { nodes, edges } = fromWorkflowDefinition(tmpl);
      const res = validateWorkflowLocally(nodes, edges, tmpl.metadata);
      expect(res.valid).toBe(true);
      expect(res.errors).toEqual([]);
      expect(res.has_risk_gate).toBe(true);
      expect(res.has_cycle).toBe(false);
      expect(res.unreachable_nodes).toEqual([]);
      expect(res.execution_order.length).toBe(tmpl.nodes.length);
    }
  });

  it("rejects buildBypassSample() with RISK_GATE_BYPASS", () => {
    const { workflow, nodes, edges } = buildBypassSample();
    const res = validateWorkflowLocally(nodes, edges, workflow.metadata);
    expect(res.valid).toBe(false);
    expect(res.has_risk_gate).toBe(false);
    expect(res.errors.some((e) => e.includes("RISK_GATE_BYPASS"))).toBe(true);
  });

  it("rejects diamond partial bypass even when a RISK node exists on the sibling branch", () => {
    const trigger = createFlowNodeFromCategory("TRIGGER", { x: 0, y: 0 }, { id: "trg" });
    const cond = createFlowNodeFromCategory("CONDITIONAL", { x: 200, y: 0 }, { id: "cnd" });
    const risk = createFlowNodeFromCategory("RISK", { x: 400, y: -100 }, { id: "rsk" });
    const exec = createFlowNodeFromCategory("EXECUTION", { x: 650, y: 0 }, { id: "exc" });
    const nodes: WorkflowFlowNode[] = [trigger, cond, risk, exec];
    const edges: WorkflowFlowEdge[] = [
      { id: "e1", source: "trg", target: "cnd" },
      { id: "e2", source: "cnd", target: "rsk" },
      { id: "e3", source: "rsk", target: "exc" },
      // Partial bypass branch skipping RISK
      { id: "e4", source: "cnd", target: "exc" },
    ];

    const res = validateWorkflowLocally(nodes, edges);
    expect(res.valid).toBe(false);
    expect(res.has_risk_gate).toBe(true);
    expect(
      res.errors.some(
        (e) => e.startsWith("RISK_GATE_BYPASS") && e.includes("cnd -> exc")
      )
    ).toBe(true);
  });

  it("rejects disabled/bypassed RISK node config with RISK_GATE_BYPASS", () => {
    const trigger = createFlowNodeFromCategory("TRIGGER", { x: 0, y: 0 }, { id: "trg" });
    const risk = createFlowNodeFromCategory(
      "RISK",
      { x: 200, y: 0 },
      { id: "rsk", config: { bypass: true } }
    );
    const exec = createFlowNodeFromCategory("EXECUTION", { x: 400, y: 0 }, { id: "exc" });
    const res = validateWorkflowLocally(
      [trigger, risk, exec],
      [
        { id: "e1", source: "trg", target: "rsk" },
        { id: "e2", source: "rsk", target: "exc" },
      ]
    );
    expect(res.valid).toBe(false);
    expect(res.errors.some((e) => e.includes("RISK_GATE_BYPASS"))).toBe(true);
  });

  it("rejects code-injection keys (eval, script, subprocess) and expressions with CODE_INJECTION_BLOCKED", () => {
    const injectedKeys = ["eval", "script", "subprocess"] as const;
    for (const badKey of injectedKeys) {
      const trigger = createFlowNodeFromCategory(
        "TRIGGER",
        { x: 0, y: 0 },
        { id: `trg_${badKey}`, config: { [badKey]: "payload" } }
      );
      const res = validateWorkflowLocally([trigger], []);
      expect(res.valid).toBe(false);
      expect(
        res.errors.some(
          (e) => e.includes("CODE_INJECTION_BLOCKED") && e.includes(badKey)
        )
      ).toBe(true);
    }

    const exprNode = createFlowNodeFromCategory(
      "STRATEGY",
      { x: 0, y: 0 },
      { id: "strat_expr", config: { nested: { note: "os.system('rm -rf /')" } } }
    );
    const exprRes = validateWorkflowLocally([exprNode], []);
    expect(exprRes.valid).toBe(false);
    expect(exprRes.errors.some((e) => e.includes("CODE_INJECTION_BLOCKED"))).toBe(true);
  });

  it("rejects cycles and self-loops with CYCLE_DETECTED", () => {
    const a = createFlowNodeFromCategory("CONDITIONAL", { x: 0, y: 0 }, { id: "c1" });
    const b = createFlowNodeFromCategory("CONDITIONAL", { x: 200, y: 0 }, { id: "c2" });
    const c = createFlowNodeFromCategory("CONDITIONAL", { x: 400, y: 0 }, { id: "c3" });

    const cycleRes = validateWorkflowLocally(
      [a, b, c],
      [
        { id: "e1", source: "c1", target: "c2" },
        { id: "e2", source: "c2", target: "c3" },
        { id: "e3", source: "c3", target: "c1" },
      ]
    );
    expect(cycleRes.valid).toBe(false);
    expect(cycleRes.has_cycle).toBe(true);
    expect(cycleRes.execution_order).toEqual([]);
    expect(cycleRes.errors.some((e) => e.includes("CYCLE_DETECTED"))).toBe(true);

    const selfLoopRes = validateWorkflowLocally(
      [a],
      [{ id: "self", source: "c1", target: "c1" }]
    );
    expect(selfLoopRes.valid).toBe(false);
    expect(selfLoopRes.has_cycle).toBe(true);
    expect(selfLoopRes.errors.some((e) => e.includes("CYCLE_DETECTED"))).toBe(true);
  });

  it("checks port compatibility rules and round-trips workflow JSON import/export", () => {
    expect(arePortsCompatible("NOTIFICATION", "MARKET_DATA").compatible).toBe(false);
    expect(arePortsCompatible("STRATEGY", "TRIGGER").compatible).toBe(false);
    expect(arePortsCompatible("RISK", "EXECUTION").compatible).toBe(true);

    const original = getBuiltinTemplateFallbacks()[1]!;
    const flowInitial = fromWorkflowDefinition(original);
    const exported = toWorkflowDefinition(
      {
        workflow_id: original.workflow_id,
        name: original.name,
        description: original.description,
        version: original.version,
        is_active: original.is_active,
        metadata: original.metadata,
      },
      flowInitial.nodes,
      flowInitial.edges
    );
    const serialized = JSON.stringify(exported, null, 2);
    const imported = parseWorkflowJson(serialized);

    expect(imported.error).toBeNull();
    expect(imported.workflow).not.toBeNull();
    const roundTripped = imported.workflow!;
    expect(roundTripped.workflow_id).toBe(original.workflow_id);
    expect(roundTripped.name).toBe(original.name);
    expect(roundTripped.version).toBe(original.version);
    expect(roundTripped.nodes).toHaveLength(original.nodes.length);
    expect(roundTripped.edges).toHaveLength(original.edges.length);

    for (let i = 0; i < original.nodes.length; i += 1) {
      expect(roundTripped.nodes[i]?.node_id).toBe(original.nodes[i]?.node_id);
      expect(roundTripped.nodes[i]?.node_type).toBe(original.nodes[i]?.node_type);
      expect(roundTripped.nodes[i]?.agent_id).toBe(original.nodes[i]?.agent_id);
      expect(roundTripped.nodes[i]?.config.category).toBe(
        original.nodes[i]?.config.category
      );
      expect(roundTripped.nodes[i]?.position_x).toBe(original.nodes[i]?.position_x);
      expect(roundTripped.nodes[i]?.position_y).toBe(original.nodes[i]?.position_y);
    }

    const roundFlow = fromWorkflowDefinition(roundTripped);
    const validation = validateWorkflowLocally(
      roundFlow.nodes,
      roundFlow.edges,
      roundTripped.metadata
    );
    expect(validation.valid).toBe(true);
    expect(validation.errors).toEqual([]);

    expect(parseWorkflowJson("{bad json").error).not.toBeNull();
    expect(parseWorkflowJson(JSON.stringify({ nodes: [] })).error).not.toBeNull();
  });
});

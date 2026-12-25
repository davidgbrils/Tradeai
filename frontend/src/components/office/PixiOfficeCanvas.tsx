"use client";

import * as React from "react";
import {
  Application,
  Container,
  Graphics,
  Rectangle,
  Sprite,
  Text,
  TextStyle,
  Texture,
  TextureStyle,
} from "pixi.js";
import { cn } from "@/lib/utils";
import { findRoomAtTile } from "./layoutUtils";
import { directionBetween, findPath, isWalkable } from "./pathfinding";
import { getAgentAnimationKey, getStateVisual } from "./stateMachine";
import {
  type AnimationKey,
  type CameraFocusTarget,
  type CameraViewport,
  type CharacterSpriteMetadata,
  type CommunicationBeam,
  type FacingDir,
  OFFICE_THEMES,
  type OfficeAssetManifest,
  type OfficeEditorControls,
  type OfficeLiveAgent,
  type OfficeThemeId,
  type OfficeTilemap,
  type OfficeTilemapFurniture,
  type TileCoord,
} from "./types";
import type { Division } from "@/lib/types";

interface LoadedAssets {
  tiles: Record<string, HTMLImageElement>;
  furniture: Record<string, HTMLImageElement>;
  sheets: Record<string, HTMLImageElement>;
  meta: Record<string, CharacterSpriteMetadata>;
}

interface SimAgent {
  agentId: string;
  px: number;
  py: number;
  facing: FacingDir;
  path: TileCoord[];
  pathIndex: number;
  goalKey: string;
  animKey: AnimationKey;
  animTime: number;
}

interface CameraState {
  x: number;
  y: number;
  zoom: number;
  targetX: number;
  targetY: number;
  targetZoom: number;
  animating: boolean;
}

export interface PixiOfficeCanvasProps {
  tilemap: OfficeTilemap;
  manifest: OfficeAssetManifest;
  agents: OfficeLiveAgent[];
  beams: CommunicationBeam[];
  selectedAgentId: string | null;
  divisionFilter: Division | "ALL";
  theme: OfficeThemeId;
  fpsCap?: number;
  lowPerformanceMode?: boolean;
  focusTarget?: CameraFocusTarget | null;
  editor: OfficeEditorControls;
  replayMode?: boolean;
  onSelectAgent: (agentId: string | null) => void;
  onViewportChange?: (viewport: CameraViewport) => void;
  onPlaceFurniture?: (sprite: string, tx: number, ty: number, roomId: string) => void;
  onRemoveFurnitureAt?: (tx: number, ty: number) => void;
  onReassignDesk?: (agentId: string, tx: number, ty: number, roomId: string) => void;
  onToggleWalkable?: (tx: number, ty: number) => void;
  onSelectRoomForEdit?: (roomId: string) => void;
}

function loadImage(src: string): Promise<HTMLImageElement | null> {
  return new Promise((resolve) => {
    const img = new Image();
    img.crossOrigin = "anonymous";
    img.decoding = "async";
    img.onload = () => resolve(img);
    img.onerror = () => resolve(null);
    img.src = src;
  });
}

function hexToNumber(hex: string, fallback = 0x14b8a6): number {
  const clean = hex.trim().replace(/^#/, "");
  if (!/^[0-9a-fA-F]{6}$/.test(clean)) return fallback;
  return parseInt(clean, 16);
}

function hexToRgba(hex: string, alpha: number): string {
  const n = hexToNumber(hex, 0x14b8a6);
  const r = (n >> 16) & 255;
  const g = (n >> 8) & 255;
  const b = n & 255;
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

function getAgentGoalTile(
  agent: OfficeLiveAgent,
  tilemap: OfficeTilemap
): { tile: TileCoord; facing: FacingDir; key: string } {
  if (
    agent.in_meeting &&
    agent.meeting_seat_index !== null &&
    tilemap.meeting_seats.length > 0
  ) {
    const seat =
      tilemap.meeting_seats[
        agent.meeting_seat_index % tilemap.meeting_seats.length
      ];
    if (seat) {
      return {
        tile: { x: seat.x, y: seat.y },
        facing: seat.facing,
        key: `seat:${seat.seat_index}:${seat.x},${seat.y}`,
      };
    }
  }

  const desk = tilemap.desks[agent.agent_id];
  if (agent.room_id === agent.home_room_id || !agent.room_id) {
    if (desk) {
      return {
        tile: { x: desk.x, y: desk.y },
        facing: desk.facing,
        key: `desk:${desk.x},${desk.y}`,
      };
    }
  }

  const targetRoom = tilemap.rooms.find((r) => r.room_id === agent.room_id);
  if (targetRoom?.waypoint) {
    // Deterministic slight spread inside room so multiple visitors don't stack.
    const hash = agent.agent_id
      .split("")
      .reduce((acc, ch) => acc + ch.charCodeAt(0), 0);
    const dx = (hash % 3) - 1;
    const dy = (Math.floor(hash / 3) % 2);
    const wx = Math.max(
      targetRoom.bounds.x,
      Math.min(targetRoom.bounds.x + targetRoom.bounds.w - 1, targetRoom.waypoint.x + dx)
    );
    const wy = Math.max(
      targetRoom.bounds.y,
      Math.min(targetRoom.bounds.y + targetRoom.bounds.h - 1, targetRoom.waypoint.y + dy)
    );
    return {
      tile: { x: wx, y: wy },
      facing: "S",
      key: `room:${targetRoom.room_id}:${wx},${wy}`,
    };
  }

  if (desk) {
    return {
      tile: { x: desk.x, y: desk.y },
      facing: desk.facing,
      key: `desk:${desk.x},${desk.y}`,
    };
  }
  return {
    tile: { x: tilemap.corridor_spawn.x, y: tilemap.corridor_spawn.y },
    facing: "S",
    key: "spawn",
  };
}

function getFrameRect(
  meta: CharacterSpriteMetadata | undefined,
  animKey: AnimationKey,
  animTime: number,
  manifest: OfficeAssetManifest
): { x: number; y: number; w: number; h: number; frameName: string } {
  const fps = manifest.animation_fps[animKey] ?? 4;
  const loop = manifest.animation_loop[animKey] ?? true;
  const animList = meta?.animations[animKey] ?? meta?.animations.idle ?? [];
  const count = Math.max(1, animList.length || manifest.frame_counts[animKey] || 1);
  const rawIdx = Math.floor(animTime * fps);
  const idx = loop ? rawIdx % count : Math.min(count - 1, rawIdx);
  const frameName = animList[idx] ?? `${animKey}_${idx}`;
  const frameDef = meta?.frames[frameName];
  if (frameDef) {
    return {
      x: frameDef.frame.x,
      y: frameDef.frame.y,
      w: frameDef.frame.w,
      h: frameDef.frame.h,
      frameName,
    };
  }
  const row = Math.max(0, manifest.animation_keys.indexOf(animKey));
  const cw = manifest.sprite_atlas.cell_width;
  const ch = manifest.sprite_atlas.cell_height;
  return {
    x: (idx % manifest.sprite_atlas.columns) * cw,
    y: row * ch,
    w: cw,
    h: ch,
    frameName,
  };
}

function drawRoundedRectPath(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number
): void {
  const radius = Math.min(r, w / 2, h / 2);
  ctx.beginPath();
  ctx.moveTo(x + radius, y);
  ctx.lineTo(x + w - radius, y);
  ctx.quadraticCurveTo(x + w, y, x + w, y + radius);
  ctx.lineTo(x + w, y + h - radius);
  ctx.quadraticCurveTo(x + w, y + h, x + w - radius, y + h);
  ctx.lineTo(x + radius, y + h);
  ctx.quadraticCurveTo(x, y + h, x, y + h - radius);
  ctx.lineTo(x, y + radius);
  ctx.quadraticCurveTo(x, y, x + radius, y);
  ctx.closePath();
}

export default function PixiOfficeCanvas({
  tilemap,
  manifest,
  agents,
  beams,
  selectedAgentId,
  divisionFilter,
  theme,
  fpsCap = 30,
  lowPerformanceMode = false,
  focusTarget,
  editor,
  replayMode = false,
  onSelectAgent,
  onViewportChange,
  onPlaceFurniture,
  onRemoveFurnitureAt,
  onReassignDesk,
  onToggleWalkable,
  onSelectRoomForEdit,
}: PixiOfficeCanvasProps) {
  const containerRef = React.useRef<HTMLDivElement | null>(null);
  const hostRef = React.useRef<HTMLDivElement | null>(null);

  const [assets, setAssets] = React.useState<LoadedAssets | null>(null);
  const [assetsProgress, setAssetsProgress] = React.useState<{
    loaded: number;
    total: number;
  }>({ loaded: 0, total: 1 });
  const [rendererMode, setRendererMode] = React.useState<
    "initializing" | "webgl" | "canvas2d"
  >("initializing");
  const [fallbackReason, setFallbackReason] = React.useState<string | null>(null);
  const [tabHidden, setTabHidden] = React.useState(false);

  // Refs holding latest reactive props so the RAF loop never restarts on event updates.
  const tilemapRef = React.useRef(tilemap);
  const manifestRef = React.useRef(manifest);
  const agentsRef = React.useRef(agents);
  const beamsRef = React.useRef(beams);
  const selectedRef = React.useRef(selectedAgentId);
  const filterRef = React.useRef(divisionFilter);
  const themeRef = React.useRef(theme);
  const fpsCapRef = React.useRef(lowPerformanceMode ? Math.min(fpsCap, 15) : fpsCap);
  const lowPerfRef = React.useRef(lowPerformanceMode);
  const editorRef = React.useRef(editor);
  const replayRef = React.useRef(replayMode);
  const onViewportChangeRef = React.useRef(onViewportChange);
  const hoveredAgentRef = React.useRef<string | null>(null);
  const hoveredTileRef = React.useRef<TileCoord | null>(null);
  const simAgentsRef = React.useRef<Map<string, SimAgent>>(new Map());
  const cameraRef = React.useRef<CameraState>({
    x: tilemap.world_width_px / 2,
    y: tilemap.world_height_px / 2,
    zoom: 1,
    targetX: tilemap.world_width_px / 2,
    targetY: tilemap.world_height_px / 2,
    targetZoom: 1,
    animating: false,
  });
  const tilemapRevisionRef = React.useRef(0);
  const lastViewportEmitRef = React.useRef(0);
  const viewSizeRef = React.useRef({ w: 960, h: 600 });

  React.useEffect(() => {
    tilemapRef.current = tilemap;
    tilemapRevisionRef.current += 1;
  }, [tilemap]);
  React.useEffect(() => {
    manifestRef.current = manifest;
  }, [manifest]);
  React.useEffect(() => {
    agentsRef.current = agents;
  }, [agents]);
  React.useEffect(() => {
    beamsRef.current = beams;
  }, [beams]);
  React.useEffect(() => {
    selectedRef.current = selectedAgentId;
  }, [selectedAgentId]);
  React.useEffect(() => {
    filterRef.current = divisionFilter;
  }, [divisionFilter]);
  React.useEffect(() => {
    themeRef.current = theme;
  }, [theme]);
  React.useEffect(() => {
    fpsCapRef.current = lowPerformanceMode ? Math.min(fpsCap, 15) : fpsCap;
    lowPerfRef.current = lowPerformanceMode;
  }, [fpsCap, lowPerformanceMode]);
  React.useEffect(() => {
    editorRef.current = editor;
  }, [editor]);
  React.useEffect(() => {
    replayRef.current = replayMode;
  }, [replayMode]);
  React.useEffect(() => {
    onViewportChangeRef.current = onViewportChange;
  }, [onViewportChange]);

  // Preload all procedural PNG assets + character JSON metadata once.
  React.useEffect(() => {
    let cancelled = false;
    const tileEntries = Object.entries(manifest.tiles);
    const furnEntries = Object.entries(manifest.furniture);
    const charEntries = manifest.characters;
    const total =
      tileEntries.length + furnEntries.length + charEntries.length * 2;
    let loaded = 0;

    const bump = () => {
      loaded += 1;
      if (!cancelled) {
        setAssetsProgress({ loaded, total: Math.max(1, total) });
      }
    };

    const run = async () => {
      const next: LoadedAssets = {
        tiles: {},
        furniture: {},
        sheets: {},
        meta: {},
      };

      const tasks: Array<Promise<void>> = [];

      for (const [key, ref] of tileEntries) {
        tasks.push(
          loadImage(ref.path).then((img) => {
            if (img) next.tiles[key] = img;
            bump();
          })
        );
      }

      for (const [key, ref] of furnEntries) {
        tasks.push(
          loadImage(ref.path).then((img) => {
            if (img) next.furniture[key] = img;
            bump();
          })
        );
      }

      for (const ch of charEntries) {
        tasks.push(
          loadImage(ch.sprite_sheet).then((img) => {
            if (img) next.sheets[ch.agent_id] = img;
            bump();
          })
        );
        tasks.push(
          fetch(ch.sprite_metadata)
            .then((r) => (r.ok ? r.json() : null))
            .then((json: CharacterSpriteMetadata | null) => {
              if (json) next.meta[ch.agent_id] = json;
            })
            .catch(() => undefined)
            .finally(bump)
        );
      }

      await Promise.all(tasks);
      if (!cancelled) {
        setAssets(next);
      }
    };

    void run();
    return () => {
      cancelled = true;
    };
  }, [manifest]);

  // Pause rendering automatically when browser tab is hidden.
  React.useEffect(() => {
    const onVisibility = () => setTabHidden(document.hidden);
    setTabHidden(document.hidden);
    document.addEventListener("visibilitychange", onVisibility);
    return () => document.removeEventListener("visibilitychange", onVisibility);
  }, []);

  // Keep camera target synced when parent requests a focus jump.
  React.useEffect(() => {
    if (!focusTarget) return;
    const cam = cameraRef.current;
    cam.targetX = focusTarget.x;
    cam.targetY = focusTarget.y;
    if (focusTarget.zoom !== undefined) {
      cam.targetZoom = Math.max(0.45, Math.min(2.8, focusTarget.zoom));
    }
    cam.animating = true;
  }, [focusTarget]);

  // Helper to fit the whole HQ comfortably in the viewport.
  const fitCamera = React.useCallback(() => {
    const { w, h } = viewSizeRef.current;
    const tm = tilemapRef.current;
    if (w <= 0 || h <= 0) return;
    const fitZoom = Math.max(
      0.45,
      Math.min(1.8, Math.min((w - 24) / tm.world_width_px, (h - 24) / tm.world_height_px))
    );
    const cam = cameraRef.current;
    cam.targetX = tm.world_width_px / 2;
    cam.targetY = tm.world_height_px / 2;
    cam.targetZoom = fitZoom;
    cam.x = cam.targetX;
    cam.y = cam.targetY;
    cam.zoom = cam.targetZoom;
    cam.animating = false;
  }, []);

  // Convert screen coordinates (relative to container) into world pixel coords.
  const screenToWorld = React.useCallback((sx: number, sy: number) => {
    const { w, h } = viewSizeRef.current;
    const cam = cameraRef.current;
    return {
      x: (sx - w / 2) / cam.zoom + cam.x,
      y: (sy - h / 2) / cam.zoom + cam.y,
    };
  }, []);

  // Advance A* simulation state for all 31 characters.
  const stepSimulation = React.useCallback((dt: number) => {
    const tm = tilemapRef.current;
    const ts = tm.tile_size;
    const simMap = simAgentsRef.current;
    const list = agentsRef.current;
    const speedPx = lowPerfRef.current ? 128 : 108;

    for (const agent of list) {
      const goal = getAgentGoalTile(agent, tm);
      let sim = simMap.get(agent.agent_id);
      if (!sim) {
        const startX = goal.tile.x * ts + ts / 2;
        const startY = goal.tile.y * ts + ts * 0.72;
        sim = {
          agentId: agent.agent_id,
          px: startX,
          py: startY,
          facing: goal.facing,
          path: [],
          pathIndex: 0,
          goalKey: goal.key,
          animKey: getAgentAnimationKey(agent.state, {
            inMeeting: agent.in_meeting,
          }),
          animTime:
            (agent.agent_id.charCodeAt(0) + agent.agent_id.charCodeAt(1)) * 0.13,
        };
        simMap.set(agent.agent_id, sim);
      }

      if (sim.goalKey !== goal.key) {
        sim.goalKey = goal.key;
        const curTile: TileCoord = {
          x: Math.max(0, Math.min(tm.grid_width - 1, Math.floor(sim.px / ts))),
          y: Math.max(0, Math.min(tm.grid_height - 1, Math.floor(sim.py / ts))),
        };
        if (agent.state === "OFFLINE" && !replayRef.current) {
          // Keep offline agents parked calmly without walking around like live AI.
          sim.px = goal.tile.x * ts + ts / 2;
          sim.py = goal.tile.y * ts + ts * 0.72;
          sim.facing = goal.facing;
          sim.path = [];
          sim.pathIndex = 0;
        } else {
          const path = findPath(tm.walkable, curTile, goal.tile);
          if (path.length > 1) {
            sim.path = path.slice(1);
            sim.pathIndex = 0;
          } else {
            sim.path = [];
            sim.pathIndex = 0;
            sim.px = goal.tile.x * ts + ts / 2;
            sim.py = goal.tile.y * ts + ts * 0.72;
            sim.facing = goal.facing;
          }
        }
      }

      let walkAnim: Extract<
        AnimationKey,
        "walk_up" | "walk_down" | "walk_left" | "walk_right"
      > | null = null;

      if (sim.pathIndex < sim.path.length) {
        const nextTile = sim.path[sim.pathIndex]!;
        const tx = nextTile.x * ts + ts / 2;
        const ty = nextTile.y * ts + ts * 0.72;
        const dx = tx - sim.px;
        const dy = ty - sim.py;
        const dist = Math.hypot(dx, dy);
        const step = speedPx * dt;

        if (dist <= step) {
          sim.px = tx;
          sim.py = ty;
          sim.pathIndex += 1;
          if (sim.pathIndex >= sim.path.length) {
            sim.facing = goal.facing;
            sim.path = [];
            sim.pathIndex = 0;
          }
        } else {
          const dir = directionBetween({ x: sim.px, y: sim.py }, { x: tx, y: ty });
          walkAnim = dir;
          if (dir === "walk_left") sim.facing = "W";
          if (dir === "walk_right") sim.facing = "E";
          if (dir === "walk_up") sim.facing = "N";
          if (dir === "walk_down") sim.facing = "S";
          sim.px += (dx / dist) * step;
          sim.py += (dy / dist) * step;
        }
      }

      const nextAnim = getAgentAnimationKey(agent.state, {
        walkAnim,
        inMeeting: agent.in_meeting,
      });
      if (nextAnim !== sim.animKey) {
        sim.animKey = nextAnim;
        sim.animTime = 0;
      } else {
        sim.animTime += dt;
      }
    }

    // Smooth camera focus interpolation
    const cam = cameraRef.current;
    if (cam.animating) {
      const alpha = Math.min(1, dt * 8);
      cam.x += (cam.targetX - cam.x) * alpha;
      cam.y += (cam.targetY - cam.y) * alpha;
      cam.zoom += (cam.targetZoom - cam.zoom) * alpha;
      if (
        Math.abs(cam.targetX - cam.x) < 0.5 &&
        Math.abs(cam.targetY - cam.y) < 0.5 &&
        Math.abs(cam.targetZoom - cam.zoom) < 0.002
      ) {
        cam.x = cam.targetX;
        cam.y = cam.targetY;
        cam.zoom = cam.targetZoom;
        cam.animating = false;
      }
    }

    // Emit throttled viewport rectangle for minimap
    const now = performance.now();
    if (onViewportChangeRef.current && now - lastViewportEmitRef.current > 90) {
      lastViewportEmitRef.current = now;
      const { w, h } = viewSizeRef.current;
      const vw = w / cam.zoom;
      const vh = h / cam.zoom;
      onViewportChangeRef.current({
        x: cam.x - vw / 2,
        y: cam.y - vh / 2,
        w: vw,
        h: vh,
        zoom: cam.zoom,
      });
    }
  }, []);

  // Hit-test topmost agent under world pixel coordinates.
  const hitTestAgent = React.useCallback((wx: number, wy: number): string | null => {
    const simMap = simAgentsRef.current;
    const candidates = agentsRef.current
      .map((a) => ({ agent: a, sim: simMap.get(a.agent_id) }))
      .filter((item): item is { agent: OfficeLiveAgent; sim: SimAgent } => Boolean(item.sim))
      .sort((a, b) => b.sim.py - a.sim.py);

    for (const { agent, sim } of candidates) {
      // Sprite is 32x48 anchored at (0.5, 0.9)
      if (
        wx >= sim.px - 17 &&
        wx <= sim.px + 17 &&
        wy >= sim.py - 46 &&
        wy <= sim.py + 8
      ) {
        return agent.agent_id;
      }
    }
    return null;
  }, []);

  // Primary PixiJS v8 engine with automatic Canvas2D fallback (init failure OR webglcontextlost).
  React.useEffect(() => {
    if (!assets || !hostRef.current) return;

    const host = hostRef.current;
    let cancelled = false;
    let activeMode: "webgl" | "canvas2d" = "webgl";
    let rafId = 0;
    let lastFrameMs = performance.now();
    let lastSimMs = performance.now();

    let pixiApp: Application | null = null;
    let canvas2dEl: HTMLCanvasElement | null = null;
    const createdTextures: Texture[] = [];
    const baseSources = new Set<Texture["source"]>();

    // Size observer shared across both renderers.
    const updateSize = () => {
      const rect = host.getBoundingClientRect();
      const w = Math.max(300, Math.floor(rect.width));
      const h = Math.max(240, Math.floor(rect.height));
      const prev = viewSizeRef.current;
      viewSizeRef.current = { w, h };
      if (pixiApp) {
        try {
          pixiApp.renderer.resize(w, h);
        } catch {
          // Ignore resize during teardown
        }
      }
      if (canvas2dEl) {
        const dpr = Math.min(window.devicePixelRatio || 1, 2);
        canvas2dEl.width = Math.floor(w * dpr);
        canvas2dEl.height = Math.floor(h * dpr);
        canvas2dEl.style.width = `${w}px`;
        canvas2dEl.style.height = `${h}px`;
      }
      if (prev.w === 960 && prev.h === 600) {
        fitCamera();
      }
    };

    const resizeObserver = new ResizeObserver(updateSize);
    resizeObserver.observe(host);
    updateSize();
    fitCamera();

    // ------------------------- Canvas2D Fallback -------------------------
    const startCanvas2D = (reason: string) => {
      if (cancelled) return;
      activeMode = "canvas2d";
      setRendererMode("canvas2d");
      setFallbackReason(reason);

      if (pixiApp) {
        try {
          pixiApp.destroy({ removeView: true }, { children: true, texture: false });
        } catch {
          // ignore
        }
        pixiApp = null;
      }

      while (host.firstChild) {
        host.removeChild(host.firstChild);
      }

      const canvas = document.createElement("canvas");
      canvas.setAttribute("aria-label", "NEXUS Virtual Office Canvas (2D)");
      canvas.style.display = "block";
      canvas.style.width = "100%";
      canvas.style.height = "100%";
      canvas.style.imageRendering = "pixelated";
      host.appendChild(canvas);
      canvas2dEl = canvas;
      updateSize();

      const ctx = canvas.getContext("2d");
      if (!ctx) return;

      const draw2D = (nowMs: number) => {
        const tm = tilemapRef.current;
        const mf = manifestRef.current;
        const ts = tm.tile_size;
        const palette = OFFICE_THEMES[themeRef.current];
        const { w, h } = viewSizeRef.current;
        const dpr = Math.min(window.devicePixelRatio || 1, 2);
        const cam = cameraRef.current;

        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        ctx.imageSmoothingEnabled = false;
        ctx.fillStyle = palette.worldBg;
        ctx.fillRect(0, 0, w, h);

        ctx.save();
        ctx.translate(w / 2, h / 2);
        ctx.scale(cam.zoom, cam.zoom);
        ctx.translate(-cam.x, -cam.y);

        // World border backdrop
        ctx.fillStyle = "#080d16";
        ctx.fillRect(-6, -6, tm.world_width_px + 12, tm.world_height_px + 12);

        // 1. Floor & wall tiles
        for (let y = 0; y < tm.grid_height; y += 1) {
          const row = tm.floor_tiles[y];
          if (!row) continue;
          for (let x = 0; x < tm.grid_width; x += 1) {
            const tileKey = row[x] ?? "wall_solid";
            const img = assets.tiles[tileKey];
            if (img) {
              ctx.drawImage(img, x * ts, y * ts, ts, ts);
            } else {
              ctx.fillStyle = tileKey.startsWith("wall_") ? "#1b2638" : "#111827";
              ctx.fillRect(x * ts, y * ts, ts, ts);
            }
          }
        }

        // Subtle theme wash over floor
        if (palette.floorWashAlpha > 0) {
          ctx.fillStyle = hexToRgba(palette.floorWash, palette.floorWashAlpha);
          ctx.fillRect(0, 0, tm.world_width_px, tm.world_height_px);
        }

        // Subtle room accent borders
        for (const room of tm.rooms) {
          const rx = room.bounds.x * ts;
          const ry = room.bounds.y * ts;
          const rw = room.bounds.w * ts;
          const rh = room.bounds.h * ts;
          ctx.strokeStyle = hexToRgba(room.accent_color, 0.35);
          ctx.lineWidth = 1.5;
          ctx.strokeRect(rx + 1, ry + 1, rw - 2, rh - 2);
        }

        // Optional editor grid + walkability overlay
        const ed = editorRef.current;
        if (ed.enabled) {
          for (let y = 0; y < tm.grid_height; y += 1) {
            for (let x = 0; x < tm.grid_width; x += 1) {
              const walk = isWalkable(tm.walkable, x, y);
              if (ed.tool === "walkable_paint") {
                ctx.fillStyle = walk
                  ? "rgba(16, 185, 129, 0.14)"
                  : "rgba(239, 68, 68, 0.22)";
                ctx.fillRect(x * ts, y * ts, ts, ts);
              }
              ctx.strokeStyle = palette.gridLine;
              ctx.lineWidth = 0.5;
              ctx.strokeRect(x * ts, y * ts, ts, ts);
            }
          }
          const ht = hoveredTileRef.current;
          if (ht && ht.x >= 0 && ht.x < tm.grid_width && ht.y >= 0 && ht.y < tm.grid_height) {
            const valid =
              ed.tool === "furniture_remove" ||
              ed.tool === "room_edit" ||
              ed.tool === "walkable_paint" ||
              isWalkable(tm.walkable, ht.x, ht.y);
            ctx.fillStyle = valid
              ? "rgba(20, 184, 166, 0.26)"
              : "rgba(239, 68, 68, 0.3)";
            ctx.fillRect(ht.x * ts, ht.y * ts, ts, ts);
            ctx.strokeStyle = valid ? "#14b8a6" : "#ef4444";
            ctx.lineWidth = 1.5;
            ctx.strokeRect(ht.x * ts, ht.y * ts, ts, ts);
          }
        }

        // 2. Wall & chair layer furniture
        for (const f of tm.furniture) {
          if (f.layer === "furniture") continue;
          const img = assets.furniture[f.sprite];
          if (!img) continue;
          ctx.drawImage(img, f.x * ts, f.y * ts, f.w * ts, img.height);
        }

        // 3. Subtle monitor glow beneath desks of actively analyzing/executing agents
        const activeDeskIds = new Map<string, string>();
        for (const agent of agentsRef.current) {
          const spec = getStateVisual(agent.state);
          if (spec.monitorGlow) {
            activeDeskIds.set(agent.agent_id, spec.color);
          }
        }
        const pulse = 0.5 + 0.5 * Math.sin(nowMs * 0.005);
        for (const [aid, glowHex] of activeDeskIds.entries()) {
          const desk = tm.desks[aid];
          if (!desk) continue;
          const gx = desk.desk_tile_x * ts + (desk.desk_width * ts) / 2;
          const gy = desk.desk_tile_y * ts + 20;
          const grad = ctx.createRadialGradient(gx, gy, 2, gx, gy, 34);
          grad.addColorStop(0, hexToRgba(glowHex, 0.26 + pulse * 0.1));
          grad.addColorStop(1, "rgba(0,0,0,0)");
          ctx.fillStyle = grad;
          ctx.beginPath();
          ctx.arc(gx, gy, 34, 0, Math.PI * 2);
          ctx.fill();
        }

        // 4. Depth-sorted layer: main furniture + 31 animated characters
        type DrawItem =
          | { kind: "furn"; sortY: number; item: OfficeTilemapFurniture }
          | { kind: "char"; sortY: number; agent: OfficeLiveAgent; sim: SimAgent };

        const drawList: DrawItem[] = [];
        for (const f of tm.furniture) {
          if (f.layer !== "furniture") continue;
          const sortY = (f.y + f.h) * ts - 4;
          drawList.push({ kind: "furn", sortY, item: f });
        }
        const simMap = simAgentsRef.current;
        for (const agent of agentsRef.current) {
          const sim = simMap.get(agent.agent_id);
          if (!sim) continue;
          drawList.push({ kind: "char", sortY: sim.py, agent, sim });
        }
        drawList.sort((a, b) => a.sortY - b.sortY);

        const activeFilter = filterRef.current;
        const selectedId = selectedRef.current;
        const hoveredId = hoveredAgentRef.current;

        for (const entry of drawList) {
          if (entry.kind === "furn") {
            const f = entry.item;
            const img = assets.furniture[f.sprite];
            if (!img) continue;
            // Align taller oblique sprites (e.g. server racks 32x64) to tile bottom edge
            const drawH = img.height;
            const drawW = img.width;
            const drawX = f.x * ts;
            const drawY = (f.y + f.h) * ts - drawH;
            ctx.drawImage(img, drawX, drawY, drawW, drawH);
          } else {
            const { agent, sim } = entry;
            const spec = getStateVisual(agent.state);
            const matchesFilter =
              activeFilter === "ALL" || agent.division === activeFilter;
            const isSelected = agent.agent_id === selectedId;
            const isHovered = agent.agent_id === hoveredId;

            const alpha =
              spec.spriteAlpha * (matchesFilter ? 1 : 0.22);

            ctx.save();
            ctx.globalAlpha = alpha;

            // Ground shadow
            ctx.fillStyle = "rgba(0,0,0,0.4)";
            ctx.beginPath();
            ctx.ellipse(sim.px, sim.py + 2, 10, 4, 0, 0, Math.PI * 2);
            ctx.fill();

            // Alert pulse ring (ERROR/BLOCKED/DEGRADED or E04_ARGUS alert)
            if (spec.alertPulse) {
              ctx.strokeStyle = hexToRgba(spec.color, 0.45 + pulse * 0.45);
              ctx.lineWidth = 2;
              ctx.beginPath();
              ctx.ellipse(
                sim.px,
                sim.py + 1,
                14 + pulse * 5,
                6 + pulse * 2,
                0,
                0,
                Math.PI * 2
              );
              ctx.stroke();
            }

            // Selection / hover ring
            if (isSelected || isHovered) {
              ctx.strokeStyle = isSelected ? "#14b8a6" : "#93c5fd";
              ctx.lineWidth = isSelected ? 2 : 1.25;
              ctx.beginPath();
              ctx.ellipse(sim.px, sim.py + 2, 14, 6, 0, 0, Math.PI * 2);
              ctx.stroke();
            }

            // Character sprite cell
            const sheet = assets.sheets[agent.agent_id];
            const meta = assets.meta[agent.agent_id];
            const frame = getFrameRect(meta, sim.animKey, sim.animTime, mf);
            if (sheet) {
              ctx.drawImage(
                sheet,
                frame.x,
                frame.y,
                frame.w,
                frame.h,
                Math.round(sim.px - frame.w / 2),
                Math.round(sim.py - frame.h * 0.9),
                frame.w,
                frame.h
              );
            } else {
              ctx.fillStyle = agent.accent_color;
              ctx.fillRect(sim.px - 8, sim.py - 28, 16, 26);
            }

            // Shield badge on C01_AEGIS (or any agent in RISK_REVIEW)
            if (agent.agent_id === "C01_AEGIS" || spec.showShield) {
              const bx = sim.px + 11;
              const by = sim.py - 34;
              ctx.fillStyle = spec.showShield ? "#f59e0b" : "#1e293b";
              ctx.strokeStyle = "#f59e0b";
              ctx.lineWidth = 1.2;
              ctx.beginPath();
              ctx.moveTo(bx, by - 5);
              ctx.lineTo(bx + 5, by - 3);
              ctx.lineTo(bx + 4, by + 3);
              ctx.lineTo(bx, by + 6);
              ctx.lineTo(bx - 4, by + 3);
              ctx.lineTo(bx - 5, by - 3);
              ctx.closePath();
              ctx.fill();
              ctx.stroke();
            }

            // Alert diamond on E04_ARGUS when in warning/error or sentinel standby pip
            if (agent.agent_id === "E04_ARGUS" && (spec.alertPulse || isSelected)) {
              const ax = sim.px - 11;
              const ay = sim.py - 36;
              ctx.fillStyle = spec.alertPulse ? spec.color : "#e07a5f";
              ctx.beginPath();
              ctx.arc(ax, ay, 3.5 + (spec.alertPulse ? pulse * 1.5 : 0), 0, Math.PI * 2);
              ctx.fill();
            }

            // Name + status dot pill below feet (only concise info)
            const label = agent.codename;
            ctx.font = "600 9px Inter, system-ui, sans-serif";
            const textW = ctx.measureText(label).width;
            const pillW = textW + 14;
            const pillX = sim.px - pillW / 2;
            const pillY = sim.py + 5;
            ctx.fillStyle = isSelected
              ? "rgba(20, 184, 166, 0.25)"
              : "rgba(11, 17, 28, 0.86)";
            drawRoundedRectPath(ctx, pillX, pillY, pillW, 13, 3);
            ctx.fill();
            ctx.strokeStyle = isSelected
              ? "#14b8a6"
              : "rgba(51, 70, 99, 0.7)";
            ctx.lineWidth = 0.8;
            ctx.stroke();

            // Status indicator dot
            ctx.fillStyle = spec.color;
            ctx.beginPath();
            ctx.arc(pillX + 5.5, pillY + 6.5, 2.5, 0, Math.PI * 2);
            ctx.fill();

            ctx.fillStyle = matchesFilter ? "#e5edf8" : "#94a3b8";
            ctx.textAlign = "left";
            ctx.textBaseline = "middle";
            ctx.fillText(label, pillX + 10, pillY + 6.8);

            // Explicit subtle IDLE label above head so standby is never mistaken for active work
            if (spec.isCosmeticIdle && matchesFilter && cam.zoom >= 0.72) {
              ctx.font = "600 7px Inter, system-ui, sans-serif";
              ctx.fillStyle = "rgba(15, 23, 42, 0.78)";
              drawRoundedRectPath(ctx, sim.px - 12, sim.py - 51, 24, 10, 2);
              ctx.fill();
              ctx.fillStyle = "#8fa1bb";
              ctx.textAlign = "center";
              ctx.fillText("IDLE", sim.px, sim.py - 45.7);
            }

            // Compact speech bubble preview when communicating (never chain-of-thought)
            if (agent.speech_bubble && matchesFilter && !spec.isCosmeticIdle && agent.state !== "OFFLINE") {
              const msg =
                agent.speech_bubble.length > 26
                  ? `${agent.speech_bubble.slice(0, 23)}...`
                  : agent.speech_bubble;
              ctx.font = "500 8px Inter, system-ui, sans-serif";
              const bw = Math.min(130, ctx.measureText(msg).width + 10);
              const bx = sim.px - bw / 2;
              const by = sim.py - 61;
              ctx.fillStyle = "rgba(23, 33, 51, 0.94)";
              drawRoundedRectPath(ctx, bx, by, bw, 14, 4);
              ctx.fill();
              ctx.strokeStyle = hexToRgba(spec.color, 0.65);
              ctx.lineWidth = 1;
              ctx.stroke();
              ctx.fillStyle = "#e5edf8";
              ctx.textAlign = "center";
              ctx.fillText(msg, sim.px, by + 7.2);
            }

            ctx.restore();
          }
        }

        // 5. Communication beams (explicit transient + active COMMUNICATING/ASSIGNED)
        const nowWall = Date.now();
        const beamPairs: Array<{ from: SimAgent; to: SimAgent; color: string }> = [];
        const atlasSim = simMap.get("M00_ATLAS");

        for (const agent of agentsRef.current) {
          const spec = getStateVisual(agent.state);
          if (!spec.showBeam) continue;
          const targetId = agent.comm_target_agent_id;
          const selfSim = simMap.get(agent.agent_id);
          if (!selfSim) continue;
          if (targetId && simMap.has(targetId)) {
            beamPairs.push({
              from: selfSim,
              to: simMap.get(targetId)!,
              color: spec.color,
            });
          } else if (atlasSim && agent.agent_id !== "M00_ATLAS") {
            beamPairs.push({ from: atlasSim, to: selfSim, color: "#38bdf8" });
          }
        }
        for (const beam of beamsRef.current) {
          if (beam.expiresAtMs <= nowWall) continue;
          const fromSim = simMap.get(beam.fromAgentId);
          const toSim = simMap.get(beam.toAgentId);
          if (fromSim && toSim) {
            beamPairs.push({ from: fromSim, to: toSim, color: "#14b8a6" });
          }
        }

        for (const pair of beamPairs) {
          const x1 = pair.from.px;
          const y1 = pair.from.py - 20;
          const x2 = pair.to.px;
          const y2 = pair.to.py - 20;
          ctx.save();
          ctx.strokeStyle = hexToRgba(pair.color, 0.72);
          ctx.lineWidth = 1.8;
          ctx.setLineDash([6, 4]);
          ctx.lineDashOffset = -(nowMs * 0.03);
          ctx.beginPath();
          ctx.moveTo(x1, y1);
          ctx.lineTo(x2, y2);
          ctx.stroke();

          // Travelling packet dot
          const t = (nowMs * 0.0012) % 1;
          ctx.setLineDash([]);
          ctx.fillStyle = "#e5edf8";
          ctx.beginPath();
          ctx.arc(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t, 2.8, 0, Math.PI * 2);
          ctx.fill();
          ctx.restore();
        }

        // 6. All 11 room labels
        ctx.font = "700 10px Inter, system-ui, sans-serif";
        ctx.textAlign = "left";
        ctx.textBaseline = "middle";
        for (const room of tm.rooms) {
          const lx = room.bounds.x * ts + 6;
          const ly = room.bounds.y * ts + 10;
          const label = room.label.toUpperCase();
          const lw = ctx.measureText(label).width + 12;
          ctx.fillStyle = palette.roomLabelBg;
          drawRoundedRectPath(ctx, lx - 2, ly - 7, lw, 14, 3);
          ctx.fill();
          ctx.fillStyle = room.accent_color;
          ctx.fillRect(lx - 2, ly - 7, 3, 14);
          ctx.fillStyle = palette.roomLabelText;
          ctx.fillText(label, lx + 5, ly + 0.5);
        }

        ctx.restore();
      };

      const loop2D = (nowMs: number) => {
        if (cancelled || activeMode !== "canvas2d") return;
        rafId = requestAnimationFrame(loop2D);
        if (document.hidden) {
          lastSimMs = nowMs;
          lastFrameMs = nowMs;
          return;
        }
        const minInterval = 1000 / Math.max(5, fpsCapRef.current);
        if (nowMs - lastFrameMs < minInterval) return;
        const dt = Math.min(0.1, (nowMs - lastSimMs) / 1000);
        lastSimMs = nowMs;
        lastFrameMs = nowMs;
        stepSimulation(dt);
        draw2D(nowMs);
      };

      rafId = requestAnimationFrame(loop2D);
    };

    // ------------------------- PixiJS v8 Primary -------------------------
    const startPixi = async () => {
      try {
        TextureStyle.defaultOptions.scaleMode = "nearest";

        const app = new Application();
        const { w, h } = viewSizeRef.current;
        await app.init({
          width: w,
          height: h,
          backgroundColor: OFFICE_THEMES[themeRef.current].worldBgHex,
          antialias: false,
          resolution: Math.min(window.devicePixelRatio || 1, 2),
          autoDensity: true,
          preference: "webgl",
          roundPixels: true,
        });

        if (cancelled) {
          app.destroy({ removeView: true }, { children: true, texture: false });
          return;
        }

        pixiApp = app;
        const canvas = app.canvas;
        canvas.setAttribute("aria-label", "NEXUS Virtual Office Canvas (PixiJS)");
        canvas.style.display = "block";
        canvas.style.width = "100%";
        canvas.style.height = "100%";
        canvas.style.imageRendering = "pixelated";

        const onContextLost = (ev: Event) => {
          ev.preventDefault();
          cancelAnimationFrame(rafId);
          startCanvas2D("WebGL context lost — switched to Canvas2D fallback");
        };
        canvas.addEventListener("webglcontextlost", onContextLost, false);

        while (host.firstChild) {
          host.removeChild(host.firstChild);
        }
        host.appendChild(canvas);

        // Build crisp nearest-neighbor Pixi textures from shared HTMLImageElements
        const makeBaseTexture = (img: HTMLImageElement): Texture => {
          const tex = Texture.from(img);
          tex.source.scaleMode = "nearest";
          baseSources.add(tex.source);
          createdTextures.push(tex);
          return tex;
        };

        const tileTextures: Record<string, Texture> = {};
        for (const [k, img] of Object.entries(assets.tiles)) {
          tileTextures[k] = makeBaseTexture(img);
        }

        const furnTextures: Record<string, Texture> = {};
        for (const [k, img] of Object.entries(assets.furniture)) {
          furnTextures[k] = makeBaseTexture(img);
        }

        const charFrames: Record<string, Record<string, Texture>> = {};
        for (const [aid, img] of Object.entries(assets.sheets)) {
          const base = makeBaseTexture(img);
          const meta = assets.meta[aid];
          const frameMap: Record<string, Texture> = {};
          if (meta) {
            for (const [fname, fdef] of Object.entries(meta.frames)) {
              const sub = new Texture({
                source: base.source,
                frame: new Rectangle(
                  fdef.frame.x,
                  fdef.frame.y,
                  fdef.frame.w,
                  fdef.frame.h
                ),
              });
              createdTextures.push(sub);
              frameMap[fname] = sub;
            }
          }
          charFrames[aid] = frameMap;
        }

        // World scene layers
        const world = new Container();
        const floorLayer = new Container();
        const wallFurnLayer = new Container();
        const glowLayer = new Graphics();
        const editorOverlay = new Graphics();
        const sortLayer = new Container();
        sortLayer.sortableChildren = true;
        const beamLayer = new Graphics();
        const labelLayer = new Container();

        world.addChild(
          floorLayer,
          editorOverlay,
          wallFurnLayer,
          glowLayer,
          sortLayer,
          beamLayer,
          labelLayer
        );
        app.stage.addChild(world);

        let builtRevision = -1;
        let builtTheme: OfficeThemeId | null = null;
        const roomWashGraphics = new Graphics();

        const furnSprites = new Map<string, Sprite>();
        const rebuildStaticLayers = () => {
          const tm = tilemapRef.current;
          const ts = tm.tile_size;
          const palette = OFFICE_THEMES[themeRef.current];
          app.renderer.background.color = palette.worldBgHex;

          floorLayer.removeChildren();
          wallFurnLayer.removeChildren();
          labelLayer.removeChildren();
          for (const sp of furnSprites.values()) {
            sortLayer.removeChild(sp);
            sp.destroy();
          }
          furnSprites.clear();

          // Backdrop border
          const bg = new Graphics()
            .rect(-6, -6, tm.world_width_px + 12, tm.world_height_px + 12)
            .fill(0x080d16);
          floorLayer.addChild(bg);

          // Floor & wall tiles
          for (let y = 0; y < tm.grid_height; y += 1) {
            const row = tm.floor_tiles[y];
            if (!row) continue;
            for (let x = 0; x < tm.grid_width; x += 1) {
              const key = row[x] ?? "wall_solid";
              const tex = tileTextures[key];
              if (tex) {
                const sp = new Sprite(tex);
                sp.x = x * ts;
                sp.y = y * ts;
                sp.width = ts;
                sp.height = ts;
                floorLayer.addChild(sp);
              }
            }
          }

          roomWashGraphics.clear();
          if (palette.floorWashAlpha > 0) {
            roomWashGraphics
              .rect(0, 0, tm.world_width_px, tm.world_height_px)
              .fill({
                color: hexToNumber(palette.floorWash, 0x1e293b),
                alpha: palette.floorWashAlpha,
              });
          }
          for (const room of tm.rooms) {
            roomWashGraphics
              .rect(
                room.bounds.x * ts + 1,
                room.bounds.y * ts + 1,
                room.bounds.w * ts - 2,
                room.bounds.h * ts - 2
              )
              .stroke({
                width: 1.5,
                color: hexToNumber(room.accent_color, 0x14b8a6),
                alpha: 0.35,
              });
          }
          floorLayer.addChild(roomWashGraphics);

          // Furniture layers
          for (const f of tm.furniture) {
            const tex = furnTextures[f.sprite];
            if (!tex) continue;
            const sp = new Sprite(tex);
            if (f.layer === "furniture") {
              sp.x = f.x * ts;
              sp.y = (f.y + f.h) * ts - tex.height;
              sp.zIndex = (f.y + f.h) * ts - 4;
              sortLayer.addChild(sp);
              furnSprites.set(f.furniture_id, sp);
            } else {
              sp.x = f.x * ts;
              sp.y = f.y * ts;
              wallFurnLayer.addChild(sp);
            }
          }

          // Room labels
          for (const room of tm.rooms) {
            const lx = room.bounds.x * ts + 6;
            const ly = room.bounds.y * ts + 3;
            const txt = new Text({
              text: room.label.toUpperCase(),
              style: new TextStyle({
                fontFamily: "Inter, system-ui, sans-serif",
                fontSize: 9,
                fontWeight: "700",
                fill: palette.roomLabelText,
              }),
            });
            txt.x = lx + 6;
            txt.y = ly + 2;

            const pill = new Graphics()
              .roundRect(lx - 1, ly, txt.width + 13, 14, 3)
              .fill({
                color: hexToNumber(
                  themeRef.current === "warm_executive" ? "#181310" : "#0b111c",
                  0x0b111c
                ),
                alpha: 0.88,
              })
              .rect(lx - 1, ly, 3, 14)
              .fill(hexToNumber(room.accent_color, 0x14b8a6));
            labelLayer.addChild(pill, txt);
          }

          builtRevision = tilemapRevisionRef.current;
          builtTheme = themeRef.current;
        };

        // Per-agent PixiJS node cache
        interface AgentNode {
          container: Container;
          ring: Graphics;
          sprite: Sprite;
          badge: Graphics;
          pillBg: Graphics;
          pillText: Text;
          idleBg: Graphics;
          idleText: Text;
          bubbleBg: Graphics;
          bubbleText: Text;
          lastLabel: string;
          lastBubble: string;
        }
        const agentNodes = new Map<string, AgentNode>();

        const ensureAgentNode = (agent: OfficeLiveAgent): AgentNode => {
          const existing = agentNodes.get(agent.agent_id);
          if (existing) return existing;

          const container = new Container();
          const ring = new Graphics();
          const initialFrame =
            charFrames[agent.agent_id]?.idle_0 ?? Texture.EMPTY;
          const sprite = new Sprite(initialFrame);
          sprite.anchor.set(0.5, 0.9);
          const badge = new Graphics();
          const pillBg = new Graphics();
          const pillText = new Text({
            text: agent.codename,
            style: new TextStyle({
              fontFamily: "Inter, system-ui, sans-serif",
              fontSize: 9,
              fontWeight: "600",
              fill: "#e5edf8",
            }),
          });
          pillText.x = 0;
          pillText.y = 6;

          const idleBg = new Graphics();
          const idleText = new Text({
            text: "IDLE",
            style: new TextStyle({
              fontFamily: "Inter, system-ui, sans-serif",
              fontSize: 7,
              fontWeight: "700",
              fill: "#8fa1bb",
            }),
          });
          idleText.anchor.set(0.5, 0.5);
          idleText.x = 0;
          idleText.y = -46;

          const bubbleBg = new Graphics();
          const bubbleText = new Text({
            text: "",
            style: new TextStyle({
              fontFamily: "Inter, system-ui, sans-serif",
              fontSize: 8,
              fontWeight: "500",
              fill: "#e5edf8",
            }),
          });
          bubbleText.anchor.set(0.5, 0.5);
          bubbleText.x = 0;
          bubbleText.y = -54;

          container.addChild(
            ring,
            sprite,
            badge,
            pillBg,
            pillText,
            idleBg,
            idleText,
            bubbleBg,
            bubbleText
          );
          sortLayer.addChild(container);

          const node: AgentNode = {
            container,
            ring,
            sprite,
            badge,
            pillBg,
            pillText,
            idleBg,
            idleText,
            bubbleBg,
            bubbleText,
            lastLabel: "",
            lastBubble: "",
          };
          agentNodes.set(agent.agent_id, node);
          return node;
        };

        // Stop PixiJS default ticker so we strictly enforce FPS cap & visibility pause!
        app.ticker.stop();

        activeMode = "webgl";
        setRendererMode("webgl");
        setFallbackReason(null);

        const renderPixi = (nowMs: number) => {
          if (cancelled || activeMode !== "webgl") return;
          rafId = requestAnimationFrame(renderPixi);
          if (document.hidden) {
            lastSimMs = nowMs;
            lastFrameMs = nowMs;
            return;
          }
          const minInterval = 1000 / Math.max(5, fpsCapRef.current);
          if (nowMs - lastFrameMs < minInterval) return;
          const dt = Math.min(0.1, (nowMs - lastSimMs) / 1000);
          lastSimMs = nowMs;
          lastFrameMs = nowMs;

          stepSimulation(dt);

          if (
            builtRevision !== tilemapRevisionRef.current ||
            builtTheme !== themeRef.current
          ) {
            rebuildStaticLayers();
          }

          const { w, h } = viewSizeRef.current;
          const cam = cameraRef.current;
          world.x = Math.round(w / 2 - cam.x * cam.zoom);
          world.y = Math.round(h / 2 - cam.y * cam.zoom);
          world.scale.set(cam.zoom);

          const tm = tilemapRef.current;
          const ts = tm.tile_size;
          const mf = manifestRef.current;
          const pulse = 0.5 + 0.5 * Math.sin(nowMs * 0.005);

          // Editor overlay
          editorOverlay.clear();
          const ed = editorRef.current;
          if (ed.enabled) {
            for (let y = 0; y < tm.grid_height; y += 1) {
              for (let x = 0; x < tm.grid_width; x += 1) {
                if (ed.tool === "walkable_paint") {
                  const walk = isWalkable(tm.walkable, x, y);
                  editorOverlay
                    .rect(x * ts, y * ts, ts, ts)
                    .fill({
                      color: walk ? 0x10b981 : 0xef4444,
                      alpha: walk ? 0.14 : 0.22,
                    });
                }
                editorOverlay
                  .rect(x * ts, y * ts, ts, ts)
                  .stroke({ width: 0.5, color: 0x94a3b8, alpha: 0.1 });
              }
            }
            const ht = hoveredTileRef.current;
            if (ht && ht.x >= 0 && ht.x < tm.grid_width && ht.y >= 0 && ht.y < tm.grid_height) {
              const valid =
                ed.tool === "furniture_remove" ||
                ed.tool === "room_edit" ||
                ed.tool === "walkable_paint" ||
                isWalkable(tm.walkable, ht.x, ht.y);
              editorOverlay
                .rect(ht.x * ts, ht.y * ts, ts, ts)
                .fill({ color: valid ? 0x14b8a6 : 0xef4444, alpha: 0.28 })
                .stroke({ width: 1.5, color: valid ? 0x14b8a6 : 0xef4444 });
            }
          }

          // Subtle monitor glow layer
          glowLayer.clear();
          for (const agent of agentsRef.current) {
            const spec = getStateVisual(agent.state);
            if (!spec.monitorGlow) continue;
            const desk = tm.desks[agent.agent_id];
            if (!desk) continue;
            const gx = desk.desk_tile_x * ts + (desk.desk_width * ts) / 2;
            const gy = desk.desk_tile_y * ts + 20;
            glowLayer
              .circle(gx, gy, 28 + pulse * 4)
              .fill({ color: hexToNumber(spec.color, 0x14b8a6), alpha: 0.14 + pulse * 0.08 });
          }

          // Update 31 character sprites & overlays
          const simMap = simAgentsRef.current;
          const activeFilter = filterRef.current;
          const selectedId = selectedRef.current;
          const hoveredId = hoveredAgentRef.current;

          for (const agent of agentsRef.current) {
            const sim = simMap.get(agent.agent_id);
            if (!sim) continue;
            const node = ensureAgentNode(agent);
            const spec = getStateVisual(agent.state);
            const matchesFilter =
              activeFilter === "ALL" || agent.division === activeFilter;
            const isSelected = agent.agent_id === selectedId;
            const isHovered = agent.agent_id === hoveredId;

            node.container.x = Math.round(sim.px);
            node.container.y = Math.round(sim.py);
            node.container.zIndex = sim.py;
            node.container.alpha =
              spec.spriteAlpha * (matchesFilter ? 1 : 0.22);

            const frame = getFrameRect(
              assets.meta[agent.agent_id],
              sim.animKey,
              sim.animTime,
              mf
            );
            const tex = charFrames[agent.agent_id]?.[frame.frameName];
            if (tex && node.sprite.texture !== tex) {
              node.sprite.texture = tex;
            }

            // Contact shadow, selection ring, alert pulse
            node.ring.clear();
            node.ring
              .ellipse(0, 2, 10, 4)
              .fill({ color: 0x000000, alpha: 0.4 });
            if (spec.alertPulse) {
              node.ring
                .ellipse(0, 1, 14 + pulse * 5, 6 + pulse * 2)
                .stroke({
                  width: 2,
                  color: hexToNumber(spec.color, 0xf59e0b),
                  alpha: 0.45 + pulse * 0.45,
                });
            }
            if (isSelected || isHovered) {
              node.ring
                .ellipse(0, 2, 14, 6)
                .stroke({
                  width: isSelected ? 2 : 1.25,
                  color: isSelected ? 0x14b8a6 : 0x93c5fd,
                });
            }

            // Shield crest on C01_AEGIS & alert pip on E04_ARGUS
            node.badge.clear();
            if (agent.agent_id === "C01_AEGIS" || spec.showShield) {
              node.badge
                .poly([11, -39, 16, -37, 15, -31, 11, -28, 7, -31, 6, -37])
                .fill(spec.showShield ? 0xf59e0b : 0x1e293b)
                .stroke({ width: 1.2, color: 0xf59e0b });
            }
            if (agent.agent_id === "E04_ARGUS" && (spec.alertPulse || isSelected)) {
              node.badge
                .circle(-11, -36, 3.5 + (spec.alertPulse ? pulse * 1.4 : 0))
                .fill(spec.alertPulse ? hexToNumber(spec.color, 0xdc2626) : 0xe07a5f);
            }

            // Name pill
            if (node.lastLabel !== agent.codename) {
              node.pillText.text = agent.codename;
              node.lastLabel = agent.codename;
            }
            const pillW = node.pillText.width + 14;
            const pillX = -pillW / 2;
            node.pillText.x = pillX + 10;
            node.pillBg.clear();
            node.pillBg
              .roundRect(pillX, 5, pillW, 13, 3)
              .fill({
                color: isSelected ? 0x0f3b3b : 0x0b111c,
                alpha: 0.88,
              })
              .stroke({
                width: 0.8,
                color: isSelected ? 0x14b8a6 : 0x334663,
                alpha: 0.85,
              })
              .circle(pillX + 5.5, 11.5, 2.5)
              .fill(hexToNumber(spec.color, 0x64748b));

            // Subtle IDLE tag so standby is never mistaken for active work
            const showIdle = spec.isCosmeticIdle && matchesFilter && cam.zoom >= 0.72;
            node.idleBg.visible = showIdle;
            node.idleText.visible = showIdle;
            if (showIdle) {
              node.idleBg.clear();
              node.idleBg
                .roundRect(-12, -51, 24, 10, 2)
                .fill({ color: 0x0f172a, alpha: 0.8 });
            }

            // Compact speech bubble (never chain-of-thought)
            const bubbleRaw =
              agent.speech_bubble &&
              matchesFilter &&
              !spec.isCosmeticIdle &&
              agent.state !== "OFFLINE"
                ? agent.speech_bubble.length > 26
                  ? `${agent.speech_bubble.slice(0, 23)}...`
                  : agent.speech_bubble
                : "";
            if (bubbleRaw !== node.lastBubble) {
              node.bubbleText.text = bubbleRaw;
              node.lastBubble = bubbleRaw;
            }
            node.bubbleBg.visible = bubbleRaw.length > 0;
            node.bubbleText.visible = bubbleRaw.length > 0;
            if (bubbleRaw.length > 0) {
              const bw = Math.min(130, node.bubbleText.width + 10);
              node.bubbleBg.clear();
              node.bubbleBg
                .roundRect(-bw / 2, -61, bw, 14, 4)
                .fill({ color: 0x172133, alpha: 0.94 })
                .stroke({
                  width: 1,
                  color: hexToNumber(spec.color, 0x14b8a6),
                  alpha: 0.75,
                });
            }
          }

          // Communication beams
          beamLayer.clear();
          const nowWall = Date.now();
          const atlasSim = simMap.get("M00_ATLAS");
          const pairs: Array<{ from: SimAgent; to: SimAgent; color: number }> = [];

          for (const agent of agentsRef.current) {
            const spec = getStateVisual(agent.state);
            if (!spec.showBeam) continue;
            const selfSim = simMap.get(agent.agent_id);
            if (!selfSim) continue;
            if (agent.comm_target_agent_id && simMap.has(agent.comm_target_agent_id)) {
              pairs.push({
                from: selfSim,
                to: simMap.get(agent.comm_target_agent_id)!,
                color: hexToNumber(spec.color, 0x38bdf8),
              });
            } else if (atlasSim && agent.agent_id !== "M00_ATLAS") {
              pairs.push({ from: atlasSim, to: selfSim, color: 0x38bdf8 });
            }
          }
          for (const b of beamsRef.current) {
            if (b.expiresAtMs <= nowWall) continue;
            const fs = simMap.get(b.fromAgentId);
            const tsSim = simMap.get(b.toAgentId);
            if (fs && tsSim) {
              pairs.push({ from: fs, to: tsSim, color: 0x14b8a6 });
            }
          }
          for (const pair of pairs) {
            const x1 = pair.from.px;
            const y1 = pair.from.py - 20;
            const x2 = pair.to.px;
            const y2 = pair.to.py - 20;
            beamLayer
              .moveTo(x1, y1)
              .lineTo(x2, y2)
              .stroke({ width: 1.8, color: pair.color, alpha: 0.65 });
            const t = (nowMs * 0.0012) % 1;
            beamLayer
              .circle(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t, 2.8)
              .fill(0xe5edf8);
          }

          app.renderer.render(app.stage);
        };

        rafId = requestAnimationFrame(renderPixi);
      } catch (err) {
        const message =
          err instanceof Error ? err.message : "WebGL unavailable";
        startCanvas2D(`PixiJS WebGL fallback (${message})`);
      }
    };

    void startPixi();

    return () => {
      cancelled = true;
      cancelAnimationFrame(rafId);
      resizeObserver.disconnect();
      if (pixiApp) {
        try {
          pixiApp.destroy({ removeView: true }, { children: true, texture: false });
        } catch {
          // ignore
        }
        pixiApp = null;
      }
      for (const tex of createdTextures) {
        try {
          tex.destroy(false);
        } catch {
          // ignore
        }
      }
      for (const src of baseSources) {
        try {
          src.destroy();
        } catch {
          // ignore
        }
      }
      if (canvas2dEl && canvas2dEl.parentNode === host) {
        host.removeChild(canvas2dEl);
      }
    };
  }, [assets, fitCamera, stepSimulation]);

  // Pointer & wheel interaction handlers (shared across PixiJS & Canvas2D!).
  const dragStateRef = React.useRef<{
    active: boolean;
    moved: boolean;
    startX: number;
    startY: number;
    camStartX: number;
    camStartY: number;
  }>({
    active: false,
    moved: false,
    startX: 0,
    startY: 0,
    camStartX: 0,
    camStartY: 0,
  });

  const handlePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0 && e.button !== 1) return;
    const cam = cameraRef.current;
    cam.animating = false;
    dragStateRef.current = {
      active: true,
      moved: false,
      startX: e.clientX,
      startY: e.clientY,
      camStartX: cam.x,
      camStartY: cam.y,
    };
    e.currentTarget.setPointerCapture(e.pointerId);
  };

  const handlePointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const sx = e.clientX - rect.left;
    const sy = e.clientY - rect.top;
    const world = screenToWorld(sx, sy);

    const tm = tilemapRef.current;
    hoveredTileRef.current = {
      x: Math.floor(world.x / tm.tile_size),
      y: Math.floor(world.y / tm.tile_size),
    };
    hoveredAgentRef.current = hitTestAgent(world.x, world.y);

    const ds = dragStateRef.current;
    if (!ds.active) return;
    const dx = e.clientX - ds.startX;
    const dy = e.clientY - ds.startY;
    if (Math.hypot(dx, dy) > 5) {
      ds.moved = true;
    }
    if (ds.moved) {
      const cam = cameraRef.current;
      cam.x = ds.camStartX - dx / cam.zoom;
      cam.y = ds.camStartY - dy / cam.zoom;
      cam.targetX = cam.x;
      cam.targetY = cam.y;
    }
  };

  const handlePointerUp = (e: React.PointerEvent<HTMLDivElement>) => {
    const ds = dragStateRef.current;
    const wasDrag = ds.moved;
    ds.active = false;
    ds.moved = false;
    try {
      e.currentTarget.releasePointerCapture(e.pointerId);
    } catch {
      // ignore
    }

    if (wasDrag) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const world = screenToWorld(e.clientX - rect.left, e.clientY - rect.top);
    const tm = tilemapRef.current;
    const tx = Math.floor(world.x / tm.tile_size);
    const ty = Math.floor(world.y / tm.tile_size);
    const inBounds =
      tx >= 0 && tx < tm.grid_width && ty >= 0 && ty < tm.grid_height;

    const ed = editorRef.current;
    if (ed.enabled && inBounds) {
      const roomId = findRoomAtTile(tm, tx, ty);
      if (ed.tool === "furniture_place") {
        onPlaceFurniture?.(ed.selectedFurnitureSprite, tx, ty, roomId);
        return;
      }
      if (ed.tool === "furniture_remove") {
        onRemoveFurnitureAt?.(tx, ty);
        return;
      }
      if (ed.tool === "desk_reassign") {
        onReassignDesk?.(ed.selectedDeskAgentId, tx, ty, roomId);
        return;
      }
      if (ed.tool === "walkable_paint") {
        onToggleWalkable?.(tx, ty);
        return;
      }
      if (ed.tool === "room_edit") {
        if (roomId !== "corridor") {
          onSelectRoomForEdit?.(roomId);
        }
        return;
      }
    }

    const hitId = hitTestAgent(world.x, world.y);
    onSelectAgent(hitId);
  };

  const handleDoubleClick = (e: React.MouseEvent<HTMLDivElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const world = screenToWorld(e.clientX - rect.left, e.clientY - rect.top);
    const hitId = hitTestAgent(world.x, world.y);
    if (!hitId) {
      fitCamera();
      return;
    }
    const sim = simAgentsRef.current.get(hitId);
    if (sim) {
      const cam = cameraRef.current;
      cam.targetX = sim.px;
      cam.targetY = sim.py - 12;
      cam.targetZoom = Math.max(1.4, cam.zoom);
      cam.animating = true;
      onSelectAgent(hitId);
    }
  };

  const handleWheel = (e: React.WheelEvent<HTMLDivElement>) => {
    e.preventDefault();
    const rect = e.currentTarget.getBoundingClientRect();
    const sx = e.clientX - rect.left;
    const sy = e.clientY - rect.top;
    const before = screenToWorld(sx, sy);

    const cam = cameraRef.current;
    cam.animating = false;
    const factor = e.deltaY < 0 ? 1.12 : 0.89;
    const nextZoom = Math.max(0.45, Math.min(2.8, cam.zoom * factor));
    const { w, h } = viewSizeRef.current;
    cam.zoom = nextZoom;
    cam.targetZoom = nextZoom;
    cam.x = before.x - (sx - w / 2) / nextZoom;
    cam.y = before.y - (sy - h / 2) / nextZoom;
    cam.targetX = cam.x;
    cam.targetY = cam.y;
  };

  return (
    <div
      ref={containerRef}
      className={cn(
        "relative h-full w-full overflow-hidden rounded-lg border border-[#25334a] select-none",
        editor.enabled && editor.tool !== "select" ? "cursor-crosshair" : "cursor-grab active:cursor-grabbing"
      )}
      style={{ backgroundColor: OFFICE_THEMES[theme].worldBg }}
      onPointerDown={handlePointerDown}
      onPointerMove={handlePointerMove}
      onPointerUp={handlePointerUp}
      onPointerCancel={handlePointerUp}
      onDoubleClick={handleDoubleClick}
      onWheel={handleWheel}
    >
      <div ref={hostRef} className="h-full w-full" />

      {/* Asset loading overlay */}
      {!assets && (
        <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 bg-[#0b111c]/95 text-xs text-[#8fa1bb]">
          <div className="h-1.5 w-48 overflow-hidden rounded-full bg-[#172133]">
            <div
              className="h-full bg-[#14b8a6] transition-all"
              style={{
                width: `${Math.round((assetsProgress.loaded / assetsProgress.total) * 100)}%`,
              }}
            />
          </div>
          <span className="font-mono-num">
            Loading HQ pixel assets ({assetsProgress.loaded}/{assetsProgress.total})
          </span>
        </div>
      )}

      {/* Subtle renderer status pill */}
      <div className="pointer-events-none absolute bottom-2 left-2 flex items-center gap-2 rounded border border-[#25334a] bg-[#0b111c]/88 px-2 py-1 text-[10px] font-medium text-[#8fa1bb]">
        <span
          className={cn(
            "h-1.5 w-1.5 rounded-full",
            tabHidden
              ? "bg-[#64748b]"
              : rendererMode === "webgl"
                ? "bg-[#10b981]"
                : rendererMode === "canvas2d"
                  ? "bg-[#38bdf8]"
                  : "bg-[#f59e0b]"
          )}
        />
        <span>
          {rendererMode === "webgl"
            ? "WebGL · PixiJS"
            : rendererMode === "canvas2d"
              ? "Canvas2D Fallback"
              : "Initializing"}
        </span>
        <span className="text-[#475569]">·</span>
        <span className="font-mono-num">
          {tabHidden ? "Paused (hidden)" : `${lowPerformanceMode ? Math.min(fpsCap, 15) : fpsCap} FPS cap`}
        </span>
        {fallbackReason && (
          <span className="hidden text-[#f59e0b] md:inline" title={fallbackReason}>
            · Software Mode
          </span>
        )}
      </div>

      {/* Camera fit control */}
      <div className="absolute right-2 bottom-2 flex items-center gap-1">
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            const cam = cameraRef.current;
            cam.targetZoom = Math.min(2.8, cam.zoom * 1.2);
            cam.animating = true;
          }}
          className="h-7 w-7 rounded border border-[#25334a] bg-[#0b111c]/90 text-xs font-semibold text-[#e5edf8] hover:bg-[#172133]"
          title="Zoom in"
        >
          +
        </button>
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            const cam = cameraRef.current;
            cam.targetZoom = Math.max(0.45, cam.zoom * 0.83);
            cam.animating = true;
          }}
          className="h-7 w-7 rounded border border-[#25334a] bg-[#0b111c]/90 text-xs font-semibold text-[#e5edf8] hover:bg-[#172133]"
          title="Zoom out"
        >
          −
        </button>
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            fitCamera();
          }}
          className="h-7 rounded border border-[#25334a] bg-[#0b111c]/90 px-2 text-[10px] font-medium text-[#e5edf8] hover:bg-[#172133]"
          title="Fit HQ to screen"
        >
          Fit
        </button>
      </div>
    </div>
  );
}

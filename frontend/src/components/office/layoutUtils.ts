import type { OfficeLayout } from "@/lib/types";
import type {
  OfficeThemeId,
  OfficeTilemap,
  OfficeTilemapFurniture,
} from "./types";

const FORBIDDEN_THOUGHT_KEYS = new Set([
  "chain_of_thought",
  "cot",
  "reasoning_trace",
  "private_thought",
  "internal_monologue",
  "scratchpad",
  "thinking",
  "raw_prompt",
  "system_prompt",
]);

function stripForbiddenKeys(value: unknown, depth = 0): unknown {
  if (depth > 3 || value === null || value === undefined) return value;
  if (Array.isArray(value)) {
    return value.slice(0, 6).map((item) => stripForbiddenKeys(item, depth + 1));
  }
  if (typeof value === "object") {
    const cleaned: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(value as Record<string, unknown>)) {
      const lower = k.toLowerCase();
      if (FORBIDDEN_THOUGHT_KEYS.has(lower) || lower.includes("chain_of_thought")) {
        continue;
      }
      cleaned[k] = stripForbiddenKeys(v, depth + 1);
    }
    return cleaned;
  }
  return value;
}

/**
 * Recursively strips private reasoning / chain-of-thought keys before displaying
 * any backend finding, event payload, or meeting output in the UI.
 */
export function sanitizeStructuredDisplay(
  value: unknown,
  depth = 0
): Record<string, string> {
  const out: Record<string, string> = {};
  if (!value || typeof value !== "object" || Array.isArray(value) || depth > 2) {
    return out;
  }
  for (const [key, val] of Object.entries(value as Record<string, unknown>)) {
    const lower = key.toLowerCase();
    if (FORBIDDEN_THOUGHT_KEYS.has(lower) || lower.includes("chain_of_thought")) {
      continue;
    }
    if (val === null || val === undefined || val === "") continue;
    if (typeof val === "string") {
      out[key] = val.length > 220 ? `${val.slice(0, 217)}...` : val;
    } else if (typeof val === "number" || typeof val === "boolean") {
      out[key] = String(val);
    } else if (Array.isArray(val)) {
      const compact = val
        .slice(0, 6)
        .map((v) =>
          typeof v === "string" || typeof v === "number"
            ? String(v)
            : JSON.stringify(stripForbiddenKeys(v, depth + 1))
        )
        .join(", ");
      if (compact) out[key] = compact;
    }
  }
  return out;
}

export function formatHeartbeatAge(
  timestampUtc: string | null | undefined,
  nowMs: number = Date.now()
): { label: string; ageSeconds: number | null; level: "fresh" | "stale" | "offline" } {
  if (!timestampUtc) {
    return { label: "Never", ageSeconds: null, level: "offline" };
  }
  const parsed = Date.parse(timestampUtc);
  if (Number.isNaN(parsed)) {
    return { label: "Unknown", ageSeconds: null, level: "offline" };
  }
  const ageSeconds = Math.max(0, Math.floor((nowMs - parsed) / 1000));
  if (ageSeconds < 60) {
    return { label: `${ageSeconds}s ago`, ageSeconds, level: "fresh" };
  }
  const mins = Math.floor(ageSeconds / 60);
  const secs = ageSeconds % 60;
  if (mins < 60) {
    return {
      label: `${mins}m ${secs}s ago`,
      ageSeconds,
      level: ageSeconds >= 600 ? "offline" : ageSeconds >= 120 ? "stale" : "fresh",
    };
  }
  const hours = Math.floor(mins / 60);
  return {
    label: `${hours}h ${mins % 60}m ago`,
    ageSeconds,
    level: "offline",
  };
}

/**
 * Recomputes walkable matrix from structural tiles (floor vs wall) and furniture blocking flags.
 */
export function recomputeWalkableGrid(
  tilemap: OfficeTilemap,
  furniture: OfficeTilemapFurniture[] = tilemap.furniture
): number[][] {
  const h = tilemap.grid_height;
  const w = tilemap.grid_width;
  const next: number[][] = [];
  for (let y = 0; y < h; y += 1) {
    const row: number[] = [];
    const tileRow = tilemap.floor_tiles[y];
    for (let x = 0; x < w; x += 1) {
      const tile = tileRow?.[x] ?? "wall_solid";
      const isStructuralWalkable =
        tile.startsWith("floor_") || tile === "wall_doorway";
      row.push(isStructuralWalkable ? 1 : 0);
    }
    next.push(row);
  }

  for (const item of furniture) {
    if (!item.blocks) continue;
    for (let dy = 0; dy < Math.max(1, item.h); dy += 1) {
      for (let dx = 0; dx < Math.max(1, item.w); dx += 1) {
        const tx = item.x + dx;
        const ty = item.y + dy;
        const targetRow = next[ty];
        if (targetRow && tx >= 0 && tx < w) {
          targetRow[tx] = 0;
        }
      }
    }
  }
  return next;
}

/**
 * Converts a frontend tilemap to the backend `OfficeLayout` schema (`PUT /api/v1/office/layout`).
 */
export function tilemapToOfficeLayout(
  tilemap: OfficeTilemap,
  theme: OfficeThemeId,
  version = 1
): OfficeLayout {
  const tileSize = tilemap.tile_size;
  const waypoints: Record<string, number[]> = {};
  for (const [agentId, desk] of Object.entries(tilemap.desks)) {
    waypoints[agentId] = [desk.x * tileSize, desk.y * tileSize];
  }
  for (const room of tilemap.rooms) {
    if (room.waypoint) {
      waypoints[`room:${room.room_id}`] = [
        room.waypoint.x * tileSize,
        room.waypoint.y * tileSize,
      ];
    }
  }

  return {
    layout_id: tilemap.map_id || "nexus_hq_v1",
    name: tilemap.name || "NEXUS Quant HQ",
    version: Math.max(1, version),
    canvas_width: tilemap.world_width_px,
    canvas_height: tilemap.world_height_px,
    tile_size: tileSize,
    theme,
    rooms: tilemap.rooms.map((r) => ({
      room_id: r.room_id,
      name: r.label,
      division: r.division ?? null,
      x: r.bounds.x * tileSize,
      y: r.bounds.y * tileSize,
      width: r.bounds.w * tileSize,
      height: r.bounds.h * tileSize,
      floor_style: r.floor_tile,
      wall_color: "#1b2638",
      accent_color: r.accent_color,
      label_position: "TOP" as const,
    })),
    furniture: tilemap.furniture.map((f, idx) => ({
      furniture_id: f.furniture_id,
      room_id: f.room_id,
      furniture_type: f.sprite,
      x: f.x * tileSize,
      y: f.y * tileSize,
      width: Math.max(1, f.w) * tileSize,
      height: Math.max(1, f.h) * tileSize,
      rotation: 0,
      z_index: f.layer === "wall" ? 0 : f.layer === "chairs" ? 1 : 2 + idx % 10,
      metadata: {
        ...(f.metadata ?? {}),
        layer: f.layer,
        blocks: f.blocks,
        tile_x: f.x,
        tile_y: f.y,
        tile_w: f.w,
        tile_h: f.h,
      },
    })),
    waypoints,
    is_active: true,
    updated_at: new Date().toISOString(),
  };
}

/**
 * Safely merges a saved backend `OfficeLayout` onto the canonical `40x28` tilemap
 * (only applies compatible coordinates so legacy 1920x1080 defaults never corrupt the grid!).
 */
export function mergeOfficeLayoutIntoTilemap(
  baseTilemap: OfficeTilemap,
  layout: OfficeLayout
): { tilemap: OfficeTilemap; theme?: OfficeThemeId; applied: boolean } {
  const sameDimensions =
    layout.canvas_width === baseTilemap.world_width_px &&
    layout.canvas_height === baseTilemap.world_height_px &&
    layout.tile_size === baseTilemap.tile_size;

  const themeCandidate = layout.theme;
  const resolvedTheme: OfficeThemeId | undefined =
    themeCandidate === "institutional_dark" ||
    themeCandidate === "slate_light_accent" ||
    themeCandidate === "warm_executive"
      ? themeCandidate
      : undefined;

  if (!sameDimensions) {
    // Only apply matching room label/accent edits when backend still holds legacy 1920x1080 layout.
    const nextRooms = baseTilemap.rooms.map((room) => {
      const match = layout.rooms.find(
        (lr) => lr.room_id === room.room_id || lr.room_id === room.backend_room_alias
      );
      if (!match) return room;
      return {
        ...room,
        accent_color: match.accent_color || room.accent_color,
      };
    });
    return {
      tilemap: { ...baseTilemap, rooms: nextRooms },
      theme: resolvedTheme,
      applied: false,
    };
  }

  const ts = baseTilemap.tile_size;
  const nextRooms = baseTilemap.rooms.map((room) => {
    const match = layout.rooms.find((lr) => lr.room_id === room.room_id);
    if (!match) return room;
    return {
      ...room,
      label: match.name || room.label,
      accent_color: match.accent_color || room.accent_color,
    };
  });

  const nextFurniture: OfficeTilemapFurniture[] =
    layout.furniture.length > 0
      ? layout.furniture.map((f) => {
          const meta = f.metadata ?? {};
          const tx =
            typeof meta.tile_x === "number" ? meta.tile_x : Math.round(f.x / ts);
          const ty =
            typeof meta.tile_y === "number" ? meta.tile_y : Math.round(f.y / ts);
          const tw =
            typeof meta.tile_w === "number"
              ? meta.tile_w
              : Math.max(1, Math.round(f.width / ts));
          const th =
            typeof meta.tile_h === "number"
              ? meta.tile_h
              : Math.max(1, Math.round(f.height / ts));
          const layer =
            meta.layer === "wall" || meta.layer === "chairs" || meta.layer === "furniture"
              ? meta.layer
              : "furniture";
          const blocks =
            typeof meta.blocks === "boolean" ? meta.blocks : layer === "furniture";
          return {
            furniture_id: f.furniture_id,
            sprite: f.furniture_type,
            room_id: f.room_id,
            x: Math.max(0, Math.min(baseTilemap.grid_width - 1, tx)),
            y: Math.max(0, Math.min(baseTilemap.grid_height - 1, ty)),
            w: Math.max(1, tw),
            h: Math.max(1, th),
            layer,
            blocks,
            metadata: meta,
          };
        })
      : baseTilemap.furniture;

  const nextDesks = { ...baseTilemap.desks };
  for (const [key, coords] of Object.entries(layout.waypoints ?? {})) {
    if (key.startsWith("room:") || !nextDesks[key]) continue;
    if (!Array.isArray(coords) || coords.length < 2) continue;
    const tx = Math.round((coords[0] ?? 0) / ts);
    const ty = Math.round((coords[1] ?? 0) / ts);
    if (
      tx >= 0 &&
      tx < baseTilemap.grid_width &&
      ty >= 0 &&
      ty < baseTilemap.grid_height
    ) {
      nextDesks[key] = { ...nextDesks[key]!, x: tx, y: ty };
    }
  }

  const nextWalkable = recomputeWalkableGrid(baseTilemap, nextFurniture);
  return {
    tilemap: {
      ...baseTilemap,
      rooms: nextRooms,
      furniture: nextFurniture,
      desks: nextDesks,
      walkable: nextWalkable,
    },
    theme: resolvedTheme,
    applied: true,
  };
}

export function findRoomAtTile(
  tilemap: OfficeTilemap,
  x: number,
  y: number
): string {
  for (const room of tilemap.rooms) {
    const b = room.bounds;
    if (x >= b.x && x < b.x + b.w && y >= b.y && y < b.y + b.h) {
      return room.room_id;
    }
  }
  return "corridor";
}

export function cloneTilemap(tilemap: OfficeTilemap): OfficeTilemap {
  return {
    ...tilemap,
    rooms: tilemap.rooms.map((r) => ({ ...r, bounds: { ...r.bounds } })),
    desks: Object.fromEntries(
      Object.entries(tilemap.desks).map(([k, v]) => [k, { ...v }])
    ),
    meeting_seats: tilemap.meeting_seats.map((s) => ({ ...s })),
    furniture: tilemap.furniture.map((f) => ({
      ...f,
      metadata: f.metadata ? { ...f.metadata } : {},
    })),
    walkable: tilemap.walkable.map((row) => row.slice()),
    floor_tiles: tilemap.floor_tiles.map((row) => row.slice()),
  };
}

export function parseImportedOfficeJson(
  rawText: string,
  baseTilemap: OfficeTilemap
): { tilemap: OfficeTilemap; theme?: OfficeThemeId; source: string } {
  const parsed: unknown = JSON.parse(rawText);
  if (!parsed || typeof parsed !== "object") {
    throw new Error("Invalid JSON: expected an object.");
  }
  const obj = parsed as Record<string, unknown>;
  // Full tilemap format
  if (Array.isArray(obj.floor_tiles) && Array.isArray(obj.walkable) && obj.desks) {
    const candidate = obj as unknown as OfficeTilemap;
    if (
      candidate.grid_width !== baseTilemap.grid_width ||
      candidate.grid_height !== baseTilemap.grid_height
    ) {
      throw new Error(
        `Incompatible grid dimensions: expected ${baseTilemap.grid_width}x${baseTilemap.grid_height}.`
      );
    }
    return { tilemap: cloneTilemap(candidate), source: "tilemap" };
  }
  // Backend OfficeLayout format
  if (Array.isArray(obj.rooms) && Array.isArray(obj.furniture)) {
    const merged = mergeOfficeLayoutIntoTilemap(
      baseTilemap,
      obj as unknown as OfficeLayout
    );
    return { tilemap: merged.tilemap, theme: merged.theme, source: "layout" };
  }
  throw new Error("Unrecognized layout JSON structure.");
}

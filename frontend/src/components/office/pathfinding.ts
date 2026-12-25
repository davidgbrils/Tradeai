/**
 * Pure deterministic A* pathfinding over the Virtual Office 2D walkability grid.
 * Safe for Node/Vitest environments (zero DOM, React, or PixiJS imports).
 */

import type {
  AnimationKey,
  LayoutValidationReport,
  OfficeDeskPlacement,
  OfficeMeetingSeat,
  TileCoord,
} from "./types";

export type WalkableGrid = ReadonlyArray<ReadonlyArray<number | boolean>>;

export interface FindPathOptions {
  /** Fall back to nearest walkable tile when `start` is blocked (default: true). */
  allowNearestStart?: boolean;
  /** Fall back to nearest walkable tile when `goal` is blocked (default: true). */
  allowNearestGoal?: boolean;
  /** Maximum BFS radius when searching for nearest walkable neighbor (default: 12). */
  maxNearestRadius?: number;
  /** Safety cap on expanded nodes (default: 10000). */
  maxIterations?: number;
}

const CARDINAL_DIRS: ReadonlyArray<TileCoord> = [
  { x: 0, y: -1 },
  { x: 1, y: 0 },
  { x: 0, y: 1 },
  { x: -1, y: 0 },
];

export function inGridBounds(grid: WalkableGrid, x: number, y: number): boolean {
  if (!Number.isInteger(x) || !Number.isInteger(y)) return false;
  if (y < 0 || y >= grid.length) return false;
  const row = grid[y];
  return row !== undefined && x >= 0 && x < row.length;
}

export function isWalkable(grid: WalkableGrid, x: number, y: number): boolean {
  if (!inGridBounds(grid, x, y)) return false;
  const cell = grid[y]?.[x];
  return cell === true || cell === 1;
}

function clampCoord(grid: WalkableGrid, coord: TileCoord): TileCoord | null {
  const height = grid.length;
  if (height === 0) return null;
  const maxY = height - 1;
  const y = Math.max(0, Math.min(maxY, Math.round(coord.y)));
  const row = grid[y];
  if (!row || row.length === 0) return null;
  const x = Math.max(0, Math.min(row.length - 1, Math.round(coord.x)));
  return { x, y };
}

function tileKey(x: number, y: number): string {
  return `${x},${y}`;
}

function manhattan(a: TileCoord, b: TileCoord): number {
  return Math.abs(a.x - b.x) + Math.abs(a.y - b.y);
}

/**
 * Finds the nearest walkable tile to `target` using deterministic BFS ring search.
 * Ties are broken deterministically by Manhattan distance, then `(y, x)`.
 */
export function findNearestWalkable(
  grid: WalkableGrid,
  target: TileCoord,
  maxRadius = 12
): TileCoord | null {
  const origin = clampCoord(grid, target);
  if (!origin) return null;
  if (isWalkable(grid, origin.x, origin.y)) {
    return origin;
  }

  for (let radius = 1; radius <= maxRadius; radius += 1) {
    const candidates: TileCoord[] = [];
    for (let dy = -radius; dy <= radius; dy += 1) {
      for (let dx = -radius; dx <= radius; dx += 1) {
        if (Math.max(Math.abs(dx), Math.abs(dy)) !== radius) continue;
        const nx = origin.x + dx;
        const ny = origin.y + dy;
        if (isWalkable(grid, nx, ny)) {
          candidates.push({ x: nx, y: ny });
        }
      }
    }
    if (candidates.length > 0) {
      candidates.sort((a, b) => {
        const da = manhattan(origin, a);
        const db = manhattan(origin, b);
        if (da !== db) return da - db;
        if (a.y !== b.y) return a.y - b.y;
        return a.x - b.x;
      });
      return candidates[0] ?? null;
    }
  }
  return null;
}

interface HeapNode {
  x: number;
  y: number;
  g: number;
  h: number;
  f: number;
}

function compareNodes(a: HeapNode, b: HeapNode): number {
  if (a.f !== b.f) return a.f - b.f;
  if (a.h !== b.h) return a.h - b.h;
  if (a.y !== b.y) return a.y - b.y;
  return a.x - b.x;
}

/**
 * Deterministic 4-neighbor A* pathfinding over `grid`.
 * Returns waypoints `[start, ..., goal]` (inclusive), or `[]` if unreachable.
 */
export function findPath(
  grid: WalkableGrid,
  start: TileCoord,
  goal: TileCoord,
  options: FindPathOptions = {}
): TileCoord[] {
  const {
    allowNearestStart = true,
    allowNearestGoal = true,
    maxNearestRadius = 12,
    maxIterations = 10_000,
  } = options;

  if (grid.length === 0 || (grid[0]?.length ?? 0) === 0) {
    return [];
  }

  const rawStart = clampCoord(grid, start);
  const rawGoal = clampCoord(grid, goal);
  if (!rawStart || !rawGoal) return [];

  const resolvedStart = isWalkable(grid, rawStart.x, rawStart.y)
    ? rawStart
    : allowNearestStart
      ? findNearestWalkable(grid, rawStart, maxNearestRadius)
      : null;

  const resolvedGoal = isWalkable(grid, rawGoal.x, rawGoal.y)
    ? rawGoal
    : allowNearestGoal
      ? findNearestWalkable(grid, rawGoal, maxNearestRadius)
      : null;

  if (!resolvedStart || !resolvedGoal) {
    return [];
  }

  if (resolvedStart.x === resolvedGoal.x && resolvedStart.y === resolvedGoal.y) {
    return [{ x: resolvedStart.x, y: resolvedStart.y }];
  }

  const startKey = tileKey(resolvedStart.x, resolvedStart.y);
  const goalKey = tileKey(resolvedGoal.x, resolvedGoal.y);

  const open: HeapNode[] = [
    {
      x: resolvedStart.x,
      y: resolvedStart.y,
      g: 0,
      h: manhattan(resolvedStart, resolvedGoal),
      f: manhattan(resolvedStart, resolvedGoal),
    },
  ];
  const gScore = new Map<string, number>([[startKey, 0]]);
  const cameFrom = new Map<string, TileCoord>();
  const closed = new Set<string>();

  let iterations = 0;

  while (open.length > 0 && iterations < maxIterations) {
    iterations += 1;

    // Pick lowest-cost node deterministically (grid is 40x28 so linear scan is very fast).
    let bestIdx = 0;
    let bestNode = open[0]!;
    for (let i = 1; i < open.length; i += 1) {
      const candidate = open[i]!;
      if (compareNodes(candidate, bestNode) < 0) {
        bestIdx = i;
        bestNode = candidate;
      }
    }
    open.splice(bestIdx, 1);

    const currentKey = tileKey(bestNode.x, bestNode.y);
    if (closed.has(currentKey)) continue;
    closed.add(currentKey);

    if (currentKey === goalKey) {
      const path: TileCoord[] = [{ x: bestNode.x, y: bestNode.y }];
      let cursorKey = currentKey;
      while (cameFrom.has(cursorKey)) {
        const prev = cameFrom.get(cursorKey)!;
        path.push({ x: prev.x, y: prev.y });
        cursorKey = tileKey(prev.x, prev.y);
      }
      path.reverse();
      return path;
    }

    const bestG = gScore.get(currentKey) ?? bestNode.g;
    if (bestNode.g > bestG) continue;

    for (const dir of CARDINAL_DIRS) {
      const nx = bestNode.x + dir.x;
      const ny = bestNode.y + dir.y;
      if (!isWalkable(grid, nx, ny)) continue;

      const nextKey = tileKey(nx, ny);
      if (closed.has(nextKey)) continue;

      const tentativeG = bestG + 1;
      const prevG = gScore.get(nextKey);
      if (prevG === undefined || tentativeG < prevG) {
        const h = manhattan({ x: nx, y: ny }, resolvedGoal);
        gScore.set(nextKey, tentativeG);
        cameFrom.set(nextKey, { x: bestNode.x, y: bestNode.y });
        open.push({ x: nx, y: ny, g: tentativeG, h, f: tentativeG + h });
      }
    }
  }

  return [];
}

/**
 * Returns the directional walk animation key between two adjacent waypoints.
 */
export function directionBetween(
  from: TileCoord,
  to: TileCoord
): Extract<AnimationKey, "walk_up" | "walk_down" | "walk_left" | "walk_right"> | null {
  const dx = to.x - from.x;
  const dy = to.y - from.y;
  if (Math.abs(dx) < 0.001 && Math.abs(dy) < 0.001) return null;
  if (Math.abs(dx) >= Math.abs(dy)) {
    return dx > 0 ? "walk_right" : "walk_left";
  }
  return dy > 0 ? "walk_down" : "walk_up";
}

/**
 * Validates that every agent desk (and optionally every meeting seat) is reachable
 * from `origin` over the walkable grid using strict exact-tile BFS/A*.
 */
export function validateDeskReachability(
  grid: WalkableGrid,
  origin: TileCoord,
  desks: Record<string, OfficeDeskPlacement>,
  meetingSeats: OfficeMeetingSeat[] = []
): LayoutValidationReport {
  const errors: string[] = [];
  const warnings: string[] = [];
  const unreachableAgents: string[] = [];
  const unreachableSeats: number[] = [];

  const start = isWalkable(grid, origin.x, origin.y)
    ? origin
    : findNearestWalkable(grid, origin, 6);

  if (!start) {
    return {
      ok: false,
      origin,
      totalDesks: Object.keys(desks).length,
      reachableDesks: 0,
      unreachableAgents: Object.keys(desks).sort(),
      totalSeats: meetingSeats.length,
      reachableSeats: 0,
      unreachableSeats: meetingSeats.map((s) => s.seat_index),
      warnings,
      errors: ["Corridor spawn tile has no walkable neighborhood."],
    };
  }

  if (!isWalkable(grid, origin.x, origin.y)) {
    warnings.push(
      `Origin (${origin.x}, ${origin.y}) is blocked; validated from nearest walkable (${start.x}, ${start.y}).`
    );
  }

  // Single deterministic BFS flood-fill from start for O(W*H) validation speed.
  const visited = new Set<string>([tileKey(start.x, start.y)]);
  const queue: TileCoord[] = [start];
  while (queue.length > 0) {
    const cur = queue.shift()!;
    for (const dir of CARDINAL_DIRS) {
      const nx = cur.x + dir.x;
      const ny = cur.y + dir.y;
      const key = tileKey(nx, ny);
      if (visited.has(key)) continue;
      if (isWalkable(grid, nx, ny)) {
        visited.add(key);
        queue.push({ x: nx, y: ny });
      }
    }
  }

  const deskEntries = Object.entries(desks).sort(([a], [b]) => a.localeCompare(b));
  let reachableDesks = 0;
  for (const [agentId, desk] of deskEntries) {
    const exactOk = isWalkable(grid, desk.x, desk.y) && visited.has(tileKey(desk.x, desk.y));
    if (exactOk) {
      reachableDesks += 1;
    } else {
      // Check whether any adjacent approach tile is reachable so warnings stay clear.
      const adjReachable = CARDINAL_DIRS.some((d) =>
        visited.has(tileKey(desk.x + d.x, desk.y + d.y))
      );
      unreachableAgents.push(agentId);
      if (adjReachable && !isWalkable(grid, desk.x, desk.y)) {
        errors.push(`Desk tile for ${agentId} at (${desk.x}, ${desk.y}) is blocked.`);
      } else {
        errors.push(`Agent desk ${agentId} at (${desk.x}, ${desk.y}) is unreachable.`);
      }
    }
  }

  let reachableSeats = 0;
  for (const seat of meetingSeats) {
    if (isWalkable(grid, seat.x, seat.y) && visited.has(tileKey(seat.x, seat.y))) {
      reachableSeats += 1;
    } else {
      unreachableSeats.push(seat.seat_index);
      warnings.push(
        `Meeting seat #${seat.seat_index} at (${seat.x}, ${seat.y}) is unreachable.`
      );
    }
  }

  if (deskEntries.length < 31) {
    warnings.push(`Expected 31 desks, found ${deskEntries.length}.`);
  }

  return {
    ok: unreachableAgents.length === 0 && errors.length === 0,
    origin: start,
    totalDesks: deskEntries.length,
    reachableDesks,
    unreachableAgents,
    totalSeats: meetingSeats.length,
    reachableSeats,
    unreachableSeats,
    warnings,
    errors,
  };
}

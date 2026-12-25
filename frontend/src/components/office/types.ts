import type { AgentState, Division, OfficeLayout } from "@/lib/types";

export type FacingDir = "N" | "S" | "E" | "W";

export type TileCoord = {
  x: number;
  y: number;
};

export const ANIMATION_KEYS = [
  "idle",
  "walk_up",
  "walk_down",
  "walk_left",
  "walk_right",
  "sit",
  "typing",
  "reading",
  "thinking",
  "analyzing_chart",
  "communicating",
  "meeting",
  "alert",
  "error",
  "completed",
] as const;

export type AnimationKey = (typeof ANIMATION_KEYS)[number];

export const ROOM_IDS = [
  "master_command",
  "market_intel",
  "strategy_quant",
  "risk_management",
  "execution_desk",
  "qa_evaluation",
  "ml_lab",
  "server_room",
  "meeting_room",
  "lounge",
  "emergency_control",
] as const;

export type RoomId = (typeof ROOM_IDS)[number];

export type OfficeThemeId =
  | "institutional_dark"
  | "slate_light_accent"
  | "warm_executive";

export interface OfficeThemePalette {
  id: OfficeThemeId;
  label: string;
  description: string;
  worldBg: string;
  worldBgHex: number;
  gridLine: string;
  corridorTint: string;
  roomLabelBg: string;
  roomLabelText: string;
  floorWash: string;
  floorWashAlpha: number;
  accentOverride?: string;
}

export const OFFICE_THEMES: Record<OfficeThemeId, OfficeThemePalette> = {
  institutional_dark: {
    id: "institutional_dark",
    label: "Institutional Dark",
    description: "Deep navy slate canvas with restrained teal and muted blue cues",
    worldBg: "#0b111c",
    worldBgHex: 0x0b111c,
    gridLine: "rgba(148, 163, 184, 0.08)",
    corridorTint: "rgba(15, 23, 42, 0.14)",
    roomLabelBg: "rgba(11, 17, 28, 0.86)",
    roomLabelText: "#e5edf8",
    floorWash: "#0b111c",
    floorWashAlpha: 0,
  },
  slate_light_accent: {
    id: "slate_light_accent",
    label: "Slate Light Accent",
    description: "Cooler high-contrast slate wash for bright room visibility",
    worldBg: "#121c2c",
    worldBgHex: 0x121c2c,
    gridLine: "rgba(203, 213, 225, 0.12)",
    corridorTint: "rgba(148, 163, 184, 0.08)",
    roomLabelBg: "rgba(23, 33, 51, 0.92)",
    roomLabelText: "#f1f5f9",
    floorWash: "#cbd5e1",
    floorWashAlpha: 0.08,
  },
  warm_executive: {
    id: "warm_executive",
    label: "Warm Executive",
    description: "Muted walnut-amber architectural glaze with dark charcoal framing",
    worldBg: "#14110f",
    worldBgHex: 0x14110f,
    gridLine: "rgba(214, 181, 146, 0.09)",
    corridorTint: "rgba(139, 98, 64, 0.08)",
    roomLabelBg: "rgba(24, 19, 16, 0.9)",
    roomLabelText: "#f3e8dc",
    floorWash: "#8b6240",
    floorWashAlpha: 0.1,
  },
};

export interface RectBounds {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface OfficeTilemapRoom {
  room_id: string;
  label: string;
  backend_room_alias: string | null;
  division?: Division | null;
  bounds: RectBounds;
  floor_tile: string;
  accent_color: string;
  doors?: TileCoord[];
  waypoint?: TileCoord;
}

export interface OfficeDeskPlacement {
  x: number;
  y: number;
  facing: FacingDir;
  room_id: string;
  desk_id: string;
  desk_tile_x: number;
  desk_tile_y: number;
  desk_width: number;
  backend_default_room?: string;
}

export interface OfficeMeetingSeat {
  seat_index: number;
  x: number;
  y: number;
  facing: FacingDir;
  room_id: string;
}

export type FurnitureLayer = "wall" | "chairs" | "furniture";

export interface OfficeTilemapFurniture {
  furniture_id: string;
  sprite: string;
  room_id: string;
  x: number;
  y: number;
  w: number;
  h: number;
  layer: FurnitureLayer;
  blocks: boolean;
  metadata?: Record<string, unknown>;
}

export interface OfficeTilemap {
  schema_version: string;
  map_id: string;
  name: string;
  projection: string;
  grid_width: number;
  grid_height: number;
  tile_size: number;
  world_width_px: number;
  world_height_px: number;
  corridor_spawn: TileCoord;
  corridors: Array<{ id: string; x: number; y: number; w: number; h: number }>;
  floor_tiles: string[][];
  walkable: number[][];
  rooms: OfficeTilemapRoom[];
  desks: Record<string, OfficeDeskPlacement>;
  meeting_seats: OfficeMeetingSeat[];
  furniture: OfficeTilemapFurniture[];
  reachability_check?: Record<string, unknown>;
}

export interface OfficeManifestRoom {
  room_id: string;
  label: string;
  backend_room_alias: string | null;
  floor_tile: string;
  accent_color: string;
  bounds: RectBounds;
}

export interface OfficeManifestCharacter {
  agent_id: string;
  codename: string;
  name: string;
  division: Division;
  desk_id: string;
  room_id: string;
  backend_default_room: string;
  is_critical: boolean;
  uses_llm: boolean;
  sprite_sheet: string;
  sprite_metadata: string;
  avatar: string;
  sheet_width: number;
  sheet_height: number;
  cell_width: number;
  cell_height: number;
  avatar_width: number;
  avatar_height: number;
  clothing: string;
  accent_color: string;
  roster_accent_color?: string;
  accessories: string[];
}

export interface OfficeManifestAssetRef {
  path: string;
  width: number;
  height: number;
}

export interface OfficeAssetManifest {
  schema_version: string;
  generator: string;
  generator_version: string;
  seed: number;
  license: string;
  projection: string;
  tile_size: number;
  grid_width: number;
  grid_height: number;
  sprite_atlas: {
    cell_width: number;
    cell_height: number;
    columns: number;
    rows: number;
    width: number;
    height: number;
    total_frames_per_character: number;
  };
  animation_keys: AnimationKey[];
  frame_counts: Record<AnimationKey, number>;
  animation_fps: Record<AnimationKey, number>;
  animation_loop: Record<AnimationKey, boolean>;
  palette: Record<string, string>;
  room_ids: string[];
  rooms: OfficeManifestRoom[];
  tilemap: string;
  credits: string;
  characters: OfficeManifestCharacter[];
  tiles: Record<string, OfficeManifestAssetRef>;
  furniture: Record<string, OfficeManifestAssetRef>;
  counts: Record<string, number>;
  total_assets: number;
}

export interface SpriteFrameDef {
  frame: { x: number; y: number; w: number; h: number };
  rotated: boolean;
  trimmed: boolean;
  spriteSourceSize: { x: number; y: number; w: number; h: number };
  sourceSize: { w: number; h: number };
  anchor?: { x: number; y: number };
}

export interface CharacterSpriteMetadata {
  frames: Record<string, SpriteFrameDef>;
  animations: Record<string, string[]>;
  animation_specs?: Record<
    string,
    { row?: number; frame_count?: number; fps?: number; loop?: boolean }
  >;
  meta: {
    image: string;
    size: { w: number; h: number };
    cellWidth: number;
    cellHeight: number;
    columns: number;
    rows: number;
    totalFrames: number;
    pixelArt?: boolean;
  };
  character?: {
    agent_id: string;
    codename: string;
    name: string;
    division: Division;
    role: string;
    is_critical: boolean;
    uses_llm: boolean;
    accent_color: string;
    office_room_id: string;
    backend_default_room: string;
    desk_id: string;
    facing: FacingDir;
  };
}

export interface OfficeLiveAgent {
  agent_id: string;
  codename: string;
  display_name: string;
  role: string;
  division: Division;
  desk_id: string;
  home_room_id: string;
  backend_default_room: string;
  room_id: string;
  target_room_id: string | null;
  state: AgentState;
  lastKnownState: AgentState;
  is_critical: boolean;
  uses_llm: boolean;
  accent_color: string;
  avatar_path: string;
  current_task_id: string | null;
  status_text: string;
  speech_bubble: string | null;
  last_event_seq: number;
  updated_at: string | null;
  model_id: string | null;
  in_meeting: boolean;
  meeting_seat_index: number | null;
  comm_target_agent_id: string | null;
}

export interface CommunicationBeam {
  id: string;
  fromAgentId: string;
  toAgentId: string;
  label: string;
  createdAtMs: number;
  expiresAtMs: number;
}

export interface OfficeMeetingRecord {
  meeting_id: string;
  topic: string;
  participants: string[];
  room_id: string;
  status: "LIVE" | "COMPLETED" | "SCHEDULED";
  started_at: string | null;
  completed_at: string | null;
  findings: Array<{ agent_id: string; summary: string }>;
  decision_summary: string | null;
}

export interface OfficeReplayItem {
  replay_id: string;
  sequence_number: number;
  event_id: string;
  event_type: string;
  agent_id: string | null;
  room_id: string | null;
  target_room_id: string | null;
  state: AgentState | null;
  message: string;
  payload: Record<string, unknown>;
  timestamp_utc: string;
  read_only: boolean;
}

export type EditorTool =
  | "select"
  | "furniture_place"
  | "furniture_remove"
  | "desk_reassign"
  | "walkable_paint"
  | "room_edit";

export interface OfficeEditorControls {
  enabled: boolean;
  tool: EditorTool;
  selectedFurnitureSprite: string;
  selectedDeskAgentId: string;
  selectedRoomId: string | null;
}

export interface LayoutValidationReport {
  ok: boolean;
  origin: TileCoord;
  totalDesks: number;
  reachableDesks: number;
  unreachableAgents: string[];
  totalSeats: number;
  reachableSeats: number;
  unreachableSeats: number[];
  warnings: string[];
  errors: string[];
}

export interface CameraViewport {
  x: number;
  y: number;
  w: number;
  h: number;
  zoom: number;
}

export interface CameraFocusTarget {
  x: number;
  y: number;
  zoom?: number;
  nonce: number;
}

export type OfficeLayoutPayload = OfficeLayout;

const ROOM_ALIAS_MAP: Record<string, string> = {
  command_room: "master_command",
  command: "master_command",
  master_command: "master_command",
  market_intel_room: "market_intel",
  market_intelligence: "market_intel",
  market_intel: "market_intel",
  strategy_quant_room: "strategy_quant",
  strategy_quant: "strategy_quant",
  risk_room: "risk_management",
  risk_management: "risk_management",
  execution_room: "execution_desk",
  execution_monitoring: "execution_desk",
  execution_desk: "execution_desk",
  eval_qa_room: "qa_evaluation",
  evaluation_qa: "qa_evaluation",
  qa_evaluation: "qa_evaluation",
  ml_lab: "ml_lab",
  server_room: "server_room",
  meeting_room: "meeting_room",
  lounge: "lounge",
  emergency_control: "emergency_control",
};

/**
 * Resolves a backend room alias (e.g. `command_room`, `risk_room`) or raw room ID
 * into the canonical 11-room tilemap `room_id`.
 */
export function resolveRoomId(
  rawRoomId: string | null | undefined,
  rooms: OfficeTilemapRoom[] = [],
  fallbackRoomId = "master_command"
): string {
  if (!rawRoomId) return fallbackRoomId;
  const trimmed = rawRoomId.trim();
  if (!trimmed) return fallbackRoomId;

  const direct = rooms.find((r) => r.room_id === trimmed);
  if (direct) return direct.room_id;

  const byAlias = rooms.find((r) => r.backend_room_alias === trimmed);
  if (byAlias) return byAlias.room_id;

  const mapped = ROOM_ALIAS_MAP[trimmed.toLowerCase()];
  if (mapped) return mapped;

  return fallbackRoomId;
}

export const DIVISION_SHORT_LABELS: Record<Division | "ALL", string> = {
  ALL: "All Divisions",
  COMMAND: "Command",
  MARKET_INTELLIGENCE: "Market Intel",
  STRATEGY_QUANT: "Strategy & Quant",
  RISK_MANAGEMENT: "Risk",
  EXECUTION_MONITORING: "Execution",
  EVALUATION_QA: "QA & Eval",
};

export const DIVISION_COLORS: Record<Division, string> = {
  COMMAND: "#38bdf8",
  MARKET_INTELLIGENCE: "#14b8a6",
  STRATEGY_QUANT: "#3b82f6",
  RISK_MANAGEMENT: "#f59e0b",
  EXECUTION_MONITORING: "#10b981",
  EVALUATION_QA: "#e07a5f",
};

"use client";

import * as React from "react";
import { cn } from "@/lib/utils";
import { getStateVisual } from "./stateMachine";
import type {
  CameraViewport,
  OfficeLiveAgent,
  OfficeTilemap,
  OfficeTilemapRoom,
} from "./types";

export interface OfficeMinimapProps {
  tilemap: OfficeTilemap;
  agents: OfficeLiveAgent[];
  viewport: CameraViewport | null;
  selectedAgentId: string | null;
  selectedRoomId: string | null;
  onJumpToWorld: (wx: number, wy: number, zoom?: number) => void;
  onJumpToRoom: (room: OfficeTilemapRoom) => void;
}

const SHORT_ROOM_LABELS: Record<string, string> = {
  master_command: "Command",
  market_intel: "Intel",
  strategy_quant: "Strategy",
  risk_management: "Risk",
  execution_desk: "Execution",
  qa_evaluation: "QA & Eval",
  ml_lab: "ML Lab",
  server_room: "Servers",
  meeting_room: "Meeting",
  lounge: "Lounge",
  emergency_control: "Emergency",
};

export function OfficeMinimap({
  tilemap,
  agents,
  viewport,
  selectedAgentId,
  selectedRoomId,
  onJumpToWorld,
  onJumpToRoom,
}: OfficeMinimapProps) {
  const svgRef = React.useRef<SVGSVGElement | null>(null);
  const draggingRef = React.useRef(false);

  const worldW = tilemap.world_width_px;
  const worldH = tilemap.world_height_px;
  const ts = tilemap.tile_size;

  const activeCountByRoom = React.useMemo(() => {
    const counts: Record<string, number> = {};
    for (const a of agents) {
      if (getStateVisual(a.state).isActiveWork) {
        counts[a.room_id] = (counts[a.room_id] ?? 0) + 1;
      }
    }
    return counts;
  }, [agents]);

  const jumpFromPointer = (clientX: number, clientY: number) => {
    const el = svgRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;
    const nx = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
    const ny = Math.max(0, Math.min(1, (clientY - rect.top) / rect.height));
    onJumpToWorld(nx * worldW, ny * worldH);
  };

  return (
    <div className="flex flex-col gap-2 rounded-lg border border-[#25334a] bg-[#111827] p-2 sm:flex-row sm:items-center sm:gap-3">
      {/* Compact interactive SVG minimap */}
      <div className="w-[184px] shrink-0">
        <svg
          ref={svgRef}
          viewBox={`0 0 ${worldW} ${worldH}`}
          className="block w-full cursor-crosshair rounded border border-[#25334a] bg-[#0b111c]"
          style={{ aspectRatio: `${worldW} / ${worldH}` }}
          onPointerDown={(e) => {
            draggingRef.current = true;
            e.currentTarget.setPointerCapture(e.pointerId);
            jumpFromPointer(e.clientX, e.clientY);
          }}
          onPointerMove={(e) => {
            if (!draggingRef.current) return;
            jumpFromPointer(e.clientX, e.clientY);
          }}
          onPointerUp={(e) => {
            draggingRef.current = false;
            try {
              e.currentTarget.releasePointerCapture(e.pointerId);
            } catch {
              // ignore
            }
          }}
          role="img"
          aria-label="Interactive HQ floor minimap"
        >
          {/* Corridors */}
          {tilemap.corridors.map((c) => (
            <rect
              key={c.id}
              x={c.x * ts}
              y={c.y * ts}
              width={c.w * ts}
              height={c.h * ts}
              fill="#141e2e"
            />
          ))}

          {/* All 11 rooms */}
          {tilemap.rooms.map((room) => {
            const isSelected = room.room_id === selectedRoomId;
            return (
              <g key={room.room_id}>
                <rect
                  x={room.bounds.x * ts}
                  y={room.bounds.y * ts}
                  width={room.bounds.w * ts}
                  height={room.bounds.h * ts}
                  fill={isSelected ? "#1d2d45" : "#111b2c"}
                  stroke={room.accent_color}
                  strokeOpacity={isSelected ? 0.95 : 0.55}
                  strokeWidth={isSelected ? 10 : 5}
                />
                <text
                  x={room.bounds.x * ts + 14}
                  y={room.bounds.y * ts + 38}
                  fill="#cbd5e1"
                  fontSize="28"
                  fontWeight="700"
                  fontFamily="Inter, system-ui, sans-serif"
                >
                  {(SHORT_ROOM_LABELS[room.room_id] ?? room.label).toUpperCase()}
                </text>
              </g>
            );
          })}

          {/* Live 31 agent dots */}
          {agents.map((agent) => {
            const desk = tilemap.desks[agent.agent_id];
            const meetingSeat =
              agent.in_meeting && agent.meeting_seat_index !== null
                ? tilemap.meeting_seats[
                    agent.meeting_seat_index % Math.max(1, tilemap.meeting_seats.length)
                  ]
                : undefined;
            const coord = meetingSeat ?? desk;
            if (!coord) return null;
            const spec = getStateVisual(agent.state);
            const isSel = agent.agent_id === selectedAgentId;
            const cx = coord.x * ts + ts / 2;
            const cy = coord.y * ts + ts / 2;
            return (
              <g key={agent.agent_id}>
                {isSel && (
                  <circle
                    cx={cx}
                    cy={cy}
                    r={22}
                    fill="none"
                    stroke="#14b8a6"
                    strokeWidth={6}
                  />
                )}
                <circle
                  cx={cx}
                  cy={cy}
                  r={agent.is_critical ? 14 : 11}
                  fill={spec.color}
                  fillOpacity={spec.category === "offline" ? 0.5 : 0.95}
                  stroke="#0b111c"
                  strokeWidth={3}
                />
              </g>
            );
          })}

          {/* Current camera viewport rectangle */}
          {viewport && (
            <rect
              x={viewport.x}
              y={viewport.y}
              width={viewport.w}
              height={viewport.h}
              fill="rgba(20, 184, 166, 0.08)"
              stroke="#5eead4"
              strokeWidth={6}
              strokeDasharray="16 10"
            />
          )}
        </svg>
      </div>

      {/* Room quick-jump pills & legend */}
      <div className="flex min-w-0 flex-1 flex-col gap-1.5">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[10px] font-semibold tracking-wider text-[#8fa1bb] uppercase">
            HQ Minimap · Click to Pan · 11 Rooms
          </span>
          <span className="font-mono-num text-[10px] text-[#64748b]">
            {tilemap.grid_width}×{tilemap.grid_height} · {tilemap.world_width_px}×{tilemap.world_height_px}px
          </span>
        </div>

        <div className="flex flex-wrap gap-1">
          {tilemap.rooms.map((room) => {
            const activeCount = activeCountByRoom[room.room_id] ?? 0;
            const isSel = room.room_id === selectedRoomId;
            return (
              <button
                key={room.room_id}
                type="button"
                onClick={() => onJumpToRoom(room)}
                className={cn(
                  "inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-medium transition-colors",
                  isSel
                    ? "border-[#14b8a6] bg-[#14b8a6]/15 text-[#5eead4]"
                    : "border-[#25334a] bg-[#172133] text-[#8fa1bb] hover:border-[#334663] hover:text-[#e5edf8]"
                )}
                title={`Jump to ${room.label}`}
              >
                <span
                  className="h-1.5 w-1.5 rounded-full"
                  style={{ backgroundColor: room.accent_color }}
                />
                <span>{SHORT_ROOM_LABELS[room.room_id] ?? room.label}</span>
                {activeCount > 0 && (
                  <span className="font-mono-num text-[9px] text-[#5eead4]">
                    {activeCount}
                  </span>
                )}
              </button>
            );
          })}
        </div>

        <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[9px] text-[#64748b]">
          <span className="inline-flex items-center gap-1">
            <span className="h-1.5 w-1.5 rounded-full bg-[#10b981]" /> Active / Executing
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="h-1.5 w-1.5 rounded-full bg-[#14b8a6]" /> Analyzing
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="h-1.5 w-1.5 rounded-full bg-[#38bdf8]" /> Communicating
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="h-1.5 w-1.5 rounded-full bg-[#f59e0b]" /> Risk / Degraded
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="h-1.5 w-1.5 rounded-full bg-[#dc2626]" /> Error
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="h-1.5 w-1.5 rounded-full bg-[#64748b]" /> IDLE / Offline
          </span>
        </div>
      </div>
    </div>
  );
}

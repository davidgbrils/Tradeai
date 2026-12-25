"use client";

import * as React from "react";
import { Shield } from "lucide-react";
import { cn } from "@/lib/utils";
import type { Division } from "@/lib/types";
import { getStateVisual } from "./stateMachine";
import type { OfficeLiveAgent, OfficeTilemapRoom } from "./types";

export interface OfficeRosterPanelProps {
  rooms: OfficeTilemapRoom[];
  agents: OfficeLiveAgent[];
  selectedAgentId: string | null;
  divisionFilter: Division | "ALL";
  onSelectAgent: (agentId: string) => void;
}

/**
 * Zero-Canvas accessible roster panel grouped by all 11 rooms.
 * Keeps the entire Virtual Office 100% functional when PixiJS/Canvas is disabled
 * or Low-Performance Mode is active.
 */
export function OfficeRosterPanel({
  rooms,
  agents,
  selectedAgentId,
  divisionFilter,
  onSelectAgent,
}: OfficeRosterPanelProps) {
  const byRoom = React.useMemo(() => {
    const map = new Map<string, OfficeLiveAgent[]>();
    for (const r of rooms) map.set(r.room_id, []);
    for (const a of agents) {
      const bucket = map.get(a.room_id) ?? [];
      bucket.push(a);
      map.set(a.room_id, bucket);
    }
    return map;
  }, [rooms, agents]);

  return (
    <div className="h-full overflow-y-auto rounded-lg border border-[#25334a] bg-[#0b111c] p-3">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded border border-[#25334a] bg-[#111827] px-3 py-2 text-xs text-[#8fa1bb]">
        <span>
          <strong className="text-[#e5edf8]">Panel Mode Active</strong> — 2D/WebGL
          canvas is turned off. All 31 agents remain live and inspectable below.
        </span>
      </div>
      <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
        {rooms.map((room) => {
          const roomAgents = byRoom.get(room.room_id) ?? [];
          return (
            <section
              key={room.room_id}
              className="rounded-lg border border-[#25334a] bg-[#111827] p-2.5"
              style={{ borderTopColor: room.accent_color, borderTopWidth: 2 }}
            >
              <div className="mb-2 flex items-center justify-between gap-2">
                <h3 className="truncate text-[11px] font-semibold text-[#e5edf8]">
                  {room.label}
                </h3>
                <span className="font-mono-num text-[10px] text-[#64748b]">
                  {roomAgents.length}
                </span>
              </div>
              {roomAgents.length === 0 ? (
                <p className="rounded border border-dashed border-[#25334a] px-2 py-3 text-center text-[10px] text-[#64748b]">
                  Unoccupied
                </p>
              ) : (
                <div className="space-y-1.5">
                  {roomAgents.map((agent) => {
                    const spec = getStateVisual(agent.state);
                    const matches =
                      divisionFilter === "ALL" ||
                      agent.division === divisionFilter;
                    const isSel = agent.agent_id === selectedAgentId;
                    return (
                      <button
                        key={agent.agent_id}
                        type="button"
                        onClick={() => onSelectAgent(agent.agent_id)}
                        className={cn(
                          "flex w-full items-center gap-2 rounded border p-1.5 text-left transition-colors",
                          isSel
                            ? "border-[#14b8a6] bg-[#14b8a6]/12"
                            : "border-[#25334a] bg-[#172133]/65 hover:border-[#334663]",
                          !matches && "opacity-35"
                        )}
                      >
                        <img
                          src={agent.avatar_path}
                          alt={`${agent.display_name} avatar`}
                          width={32}
                          height={32}
                          className="h-8 w-8 shrink-0 rounded border border-[#25334a] bg-[#0b111c]"
                          style={{ imageRendering: "pixelated" }}
                        />
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-1">
                            <span className="truncate text-[11px] font-semibold text-[#e5edf8]">
                              {agent.codename}
                            </span>
                            {agent.is_critical && (
                              <Shield className="h-3 w-3 shrink-0 text-[#f59e0b]" />
                            )}
                          </div>
                          <p className="truncate text-[10px] text-[#8fa1bb]">
                            {agent.role}
                          </p>
                        </div>
                        <span
                          className={cn(
                            "shrink-0 rounded border px-1.5 py-0.5 text-[9px] font-semibold",
                            spec.badgeBgClass,
                            spec.badgeTextClass,
                            spec.badgeBorderClass
                          )}
                        >
                          {spec.shortLabel}
                        </span>
                      </button>
                    );
                  })}
                </div>
              )}
            </section>
          );
        })}
      </div>
    </div>
  );
}

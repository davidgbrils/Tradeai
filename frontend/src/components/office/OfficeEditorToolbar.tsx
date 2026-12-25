"use client";

import * as React from "react";
import {
  CheckCircle2,
  Download,
  Grid3X3,
  MousePointer2,
  Paintbrush,
  RotateCcw,
  Save,
  ShieldCheck,
  Sofa,
  Trash2,
  Upload,
  UserCheck,
  X,
  XCircle,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import {
  type EditorTool,
  type LayoutValidationReport,
  OFFICE_THEMES,
  type OfficeAssetManifest,
  type OfficeEditorControls,
  type OfficeThemeId,
  type OfficeTilemap,
} from "./types";

export interface OfficeEditorToolbarProps {
  editor: OfficeEditorControls;
  tilemap: OfficeTilemap;
  manifest: OfficeAssetManifest;
  theme: OfficeThemeId;
  validation: LayoutValidationReport | null;
  statusMessage: string | null;
  statusTone?: "info" | "ok" | "err";
  busy?: boolean;
  onChangeEditor: (next: Partial<OfficeEditorControls>) => void;
  onChangeTheme: (theme: OfficeThemeId) => void;
  onUpdateRoom: (roomId: string, patch: { label?: string; accent_color?: string }) => void;
  onValidate: () => void;
  onSave: () => void;
  onLoad: () => void;
  onExportJson: () => void;
  onImportJson: (file: File) => void;
  onReset: () => void;
  onClose: () => void;
}

const TOOL_BUTTONS: Array<{
  id: EditorTool;
  label: string;
  hint: string;
  icon: React.ComponentType<{ className?: string }>;
}> = [
  { id: "select", label: "Select", hint: "Pan & inspect", icon: MousePointer2 },
  { id: "furniture_place", label: "Place", hint: "Click tile to add furniture", icon: Sofa },
  { id: "furniture_remove", label: "Remove", hint: "Click furniture to delete", icon: Trash2 },
  { id: "desk_reassign", label: "Desk", hint: "Click tile to move agent desk", icon: UserCheck },
  { id: "walkable_paint", label: "Walkable", hint: "Click tile to toggle walkability", icon: Grid3X3 },
  { id: "room_edit", label: "Room", hint: "Click room to edit label/color", icon: Paintbrush },
];

export function OfficeEditorToolbar({
  editor,
  tilemap,
  manifest,
  theme,
  validation,
  statusMessage,
  statusTone = "info",
  busy = false,
  onChangeEditor,
  onChangeTheme,
  onUpdateRoom,
  onValidate,
  onSave,
  onLoad,
  onExportJson,
  onImportJson,
  onReset,
  onClose,
}: OfficeEditorToolbarProps) {
  const fileRef = React.useRef<HTMLInputElement | null>(null);
  const furnitureKeys = React.useMemo(
    () => Object.keys(manifest.furniture).sort(),
    [manifest.furniture]
  );
  const selectedRoom = React.useMemo(
    () => tilemap.rooms.find((r) => r.room_id === editor.selectedRoomId) ?? tilemap.rooms[0],
    [tilemap.rooms, editor.selectedRoomId]
  );

  return (
    <aside
      aria-label="Office Layout Editor"
      className="flex h-full flex-col overflow-hidden rounded-lg border border-[#25334a] bg-[#111827] text-[#e5edf8]"
    >
      <div className="flex shrink-0 items-center justify-between border-b border-[#25334a] bg-[#0f172a] px-3 py-2.5">
        <div>
          <h2 className="text-xs font-semibold text-[#e5edf8]">
            Office Layout Editor
          </h2>
          <p className="text-[10px] text-[#8fa1bb]">
            Furniture, desks, walkability & themes
          </p>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="rounded p-1 text-[#8fa1bb] hover:bg-[#172133] hover:text-[#e5edf8]"
          aria-label="Close editor"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      <div className="flex-1 space-y-3 overflow-y-auto p-3 text-xs">
        {/* Tool grid */}
        <section className="rounded border border-[#25334a] bg-[#172133]/55 p-2.5">
          <p className="mb-2 text-[10px] font-semibold tracking-wider text-[#8fa1bb] uppercase">
            Edit Tool
          </p>
          <div className="grid grid-cols-3 gap-1.5">
            {TOOL_BUTTONS.map((t) => {
              const Icon = t.icon;
              const active = editor.tool === t.id;
              return (
                <button
                  key={t.id}
                  type="button"
                  onClick={() => onChangeEditor({ tool: t.id })}
                  title={t.hint}
                  className={cn(
                    "flex flex-col items-center gap-1 rounded border px-1.5 py-2 text-[10px] font-medium transition-colors",
                    active
                      ? "border-[#14b8a6] bg-[#14b8a6]/15 text-[#5eead4]"
                      : "border-[#25334a] bg-[#0b111c] text-[#8fa1bb] hover:text-[#e5edf8]"
                  )}
                >
                  <Icon className="h-3.5 w-3.5" />
                  {t.label}
                </button>
              );
            })}
          </div>
          <p className="mt-2 text-[10px] text-[#64748b]">
            {TOOL_BUTTONS.find((t) => t.id === editor.tool)?.hint}
          </p>
        </section>

        {/* Furniture picker */}
        {editor.tool === "furniture_place" && (
          <section className="rounded border border-[#25334a] bg-[#172133]/55 p-2.5">
            <label className="mb-1.5 block text-[10px] font-semibold tracking-wider text-[#8fa1bb] uppercase">
              Furniture Sprite
            </label>
            <select
              value={editor.selectedFurnitureSprite}
              onChange={(e) =>
                onChangeEditor({ selectedFurnitureSprite: e.target.value })
              }
              className="h-8 w-full rounded border border-[#25334a] bg-[#0b111c] px-2 text-xs text-[#e5edf8]"
            >
              {furnitureKeys.map((key) => {
                const ref = manifest.furniture[key];
                return (
                  <option key={key} value={key}>
                    {key} ({ref?.width}×{ref?.height})
                  </option>
                );
              })}
            </select>
          </section>
        )}

        {/* Desk reassignment picker */}
        {editor.tool === "desk_reassign" && (
          <section className="rounded border border-[#25334a] bg-[#172133]/55 p-2.5">
            <label className="mb-1.5 block text-[10px] font-semibold tracking-wider text-[#8fa1bb] uppercase">
              Reassign Agent Desk
            </label>
            <select
              value={editor.selectedDeskAgentId}
              onChange={(e) =>
                onChangeEditor({ selectedDeskAgentId: e.target.value })
              }
              className="h-8 w-full rounded border border-[#25334a] bg-[#0b111c] px-2 font-mono-num text-xs text-[#e5edf8]"
            >
              {manifest.characters.map((c) => (
                <option key={c.agent_id} value={c.agent_id}>
                  {c.agent_id} — {c.codename}
                </option>
              ))}
            </select>
            <p className="mt-1.5 text-[10px] text-[#64748b]">
              Click any walkable tile on the map to relocate this agent&apos;s home
              seat and A* waypoint.
            </p>
          </section>
        )}

        {/* Room inspector */}
        <section className="rounded border border-[#25334a] bg-[#172133]/55 p-2.5">
          <label className="mb-1.5 block text-[10px] font-semibold tracking-wider text-[#8fa1bb] uppercase">
            Room Label & Accent
          </label>
          <select
            value={selectedRoom?.room_id ?? ""}
            onChange={(e) => onChangeEditor({ selectedRoomId: e.target.value })}
            className="mb-2 h-8 w-full rounded border border-[#25334a] bg-[#0b111c] px-2 text-xs text-[#e5edf8]"
          >
            {tilemap.rooms.map((r) => (
              <option key={r.room_id} value={r.room_id}>
                {r.label} ({r.room_id})
              </option>
            ))}
          </select>
          {selectedRoom && (
            <div className="space-y-2">
              <input
                type="text"
                value={selectedRoom.label}
                onChange={(e) =>
                  onUpdateRoom(selectedRoom.room_id, { label: e.target.value })
                }
                className="h-8 w-full rounded border border-[#25334a] bg-[#0b111c] px-2 text-xs text-[#e5edf8]"
                placeholder="Room label"
              />
              <div className="flex items-center justify-between gap-2">
                <span className="text-[11px] text-[#8fa1bb]">Accent Color</span>
                <label className="flex items-center gap-1.5">
                  <input
                    type="color"
                    value={selectedRoom.accent_color}
                    onChange={(e) =>
                      onUpdateRoom(selectedRoom.room_id, {
                        accent_color: e.target.value,
                      })
                    }
                    className="h-6 w-8 cursor-pointer rounded border border-[#25334a] bg-transparent"
                  />
                  <span className="font-mono-num text-[10px] text-[#cbd5e1]">
                    {selectedRoom.accent_color}
                  </span>
                </label>
              </div>
            </div>
          )}
        </section>

        {/* Office Themes */}
        <section className="rounded border border-[#25334a] bg-[#172133]/55 p-2.5">
          <p className="mb-2 text-[10px] font-semibold tracking-wider text-[#8fa1bb] uppercase">
            Office Theme
          </p>
          <div className="space-y-1.5">
            {(Object.keys(OFFICE_THEMES) as OfficeThemeId[]).map((id) => {
              const t = OFFICE_THEMES[id];
              const active = theme === id;
              return (
                <button
                  key={id}
                  type="button"
                  onClick={() => onChangeTheme(id)}
                  className={cn(
                    "flex w-full items-center justify-between rounded border px-2.5 py-1.5 text-left text-[11px] transition-colors",
                    active
                      ? "border-[#14b8a6] bg-[#14b8a6]/15 text-[#e5edf8]"
                      : "border-[#25334a] bg-[#0b111c] text-[#8fa1bb] hover:text-[#e5edf8]"
                  )}
                >
                  <span>{t.label}</span>
                  <span
                    className="h-3 w-3 rounded-full border border-[#334663]"
                    style={{ backgroundColor: t.worldBg }}
                  />
                </button>
              );
            })}
          </div>
        </section>

        {/* Validation */}
        <section className="rounded border border-[#25334a] bg-[#172133]/55 p-2.5">
          <div className="mb-2 flex items-center justify-between">
            <span className="text-[10px] font-semibold tracking-wider text-[#8fa1bb] uppercase">
              Reachability Check
            </span>
            <Button
              size="sm"
              variant="secondary"
              className="h-7 px-2 text-[11px]"
              onClick={onValidate}
            >
              <ShieldCheck className="h-3.5 w-3.5 text-[#14b8a6]" />
              Validate
            </Button>
          </div>
          {validation ? (
            <div
              className={cn(
                "rounded border p-2 text-[11px]",
                validation.ok
                  ? "border-[#10b981]/40 bg-[#10b981]/10 text-[#6ee7b7]"
                  : "border-[#ef4444]/40 bg-[#ef4444]/10 text-[#fca5a5]"
              )}
            >
              <div className="flex items-center gap-1.5 font-semibold">
                {validation.ok ? (
                  <CheckCircle2 className="h-3.5 w-3.5" />
                ) : (
                  <XCircle className="h-3.5 w-3.5" />
                )}
                <span>
                  {validation.reachableDesks}/{validation.totalDesks} desks ·{" "}
                  {validation.reachableSeats}/{validation.totalSeats} seats
                </span>
              </div>
              {validation.errors.length > 0 && (
                <ul className="mt-1 list-inside list-disc space-y-0.5 text-[10px]">
                  {validation.errors.slice(0, 6).map((err, i) => (
                    <li key={i}>{err}</li>
                  ))}
                </ul>
              )}
            </div>
          ) : (
            <p className="text-[10px] text-[#64748b]">
              Run validation to verify all 31 desks and 8 meeting seats remain
              reachable from corridor spawn.
            </p>
          )}
        </section>

        {/* Actions: Save, Load, Export, Import, Reset */}
        <section className="rounded border border-[#25334a] bg-[#172133]/55 p-2.5">
          <p className="mb-2 text-[10px] font-semibold tracking-wider text-[#8fa1bb] uppercase">
            Persistence & JSON
          </p>
          <div className="grid grid-cols-2 gap-1.5">
            <Button
              size="sm"
              className="h-7 text-[11px]"
              onClick={onSave}
              disabled={busy}
            >
              <Save className="h-3.5 w-3.5" />
              Save Layout
            </Button>
            <Button
              size="sm"
              variant="secondary"
              className="h-7 text-[11px]"
              onClick={onLoad}
              disabled={busy}
            >
              <Upload className="h-3.5 w-3.5" />
              Load Saved
            </Button>
            <Button
              size="sm"
              variant="outline"
              className="h-7 text-[11px]"
              onClick={onExportJson}
            >
              <Download className="h-3.5 w-3.5" />
              Export JSON
            </Button>
            <Button
              size="sm"
              variant="outline"
              className="h-7 text-[11px]"
              onClick={() => fileRef.current?.click()}
            >
              <Upload className="h-3.5 w-3.5" />
              Import JSON
            </Button>
          </div>
          <input
            ref={fileRef}
            type="file"
            accept="application/json,.json"
            className="hidden"
            onChange={(e) => {
              const file = e.target.files?.[0];
              if (file) onImportJson(file);
              e.target.value = "";
            }}
          />
          <Button
            size="sm"
            variant="danger"
            className="mt-1.5 h-7 w-full text-[11px]"
            onClick={onReset}
            disabled={busy}
          >
            <RotateCcw className="h-3.5 w-3.5" />
            Reset to Canonical HQ
          </Button>
        </section>

        {statusMessage && (
          <div
            className={cn(
              "rounded border px-2.5 py-1.5 text-[11px]",
              statusTone === "ok"
                ? "border-[#10b981]/40 bg-[#10b981]/10 text-[#6ee7b7]"
                : statusTone === "err"
                  ? "border-[#ef4444]/40 bg-[#ef4444]/10 text-[#fca5a5]"
                  : "border-[#25334a] bg-[#0b111c] text-[#cbd5e1]"
            )}
          >
            {statusMessage}
          </div>
        )}
      </div>
    </aside>
  );
}

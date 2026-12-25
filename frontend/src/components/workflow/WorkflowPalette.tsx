"use client";

import * as React from "react";
import { Lock, Plus, Search, X } from "lucide-react";
import { cn } from "@/lib/utils";
import { getCategoryIcon } from "./NexusWorkflowNode";
import {
  CATEGORY_GROUPS,
  NODE_CATEGORIES,
  type NodeCategory,
} from "./workflowUtils";

export const WORKFLOW_DRAG_MIME = "application/nexus-workflow-category";

export interface WorkflowPaletteProps {
  readOnly: boolean;
  onAddCategory: (category: NodeCategory) => void;
}

export function WorkflowPalette({
  readOnly,
  onAddCategory,
}: WorkflowPaletteProps) {
  const [query, setQuery] = React.useState("");

  const filtered = React.useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return NODE_CATEGORIES;
    return NODE_CATEGORIES.filter((meta) => {
      return (
        meta.category.toLowerCase().includes(q) ||
        meta.label.toLowerCase().includes(q) ||
        meta.group.toLowerCase().includes(q) ||
        meta.description.toLowerCase().includes(q) ||
        (meta.defaultAgentId?.toLowerCase().includes(q) ?? false) ||
        meta.accepts.some((p) => p.toLowerCase().includes(q)) ||
        meta.emits.some((p) => p.toLowerCase().includes(q))
      );
    });
  }, [query]);

  const handleDragStart = (
    event: React.DragEvent<HTMLButtonElement>,
    category: NodeCategory
  ) => {
    if (readOnly) {
      event.preventDefault();
      return;
    }
    event.dataTransfer.setData(WORKFLOW_DRAG_MIME, category);
    event.dataTransfer.effectAllowed = "move";
  };

  return (
    <aside
      aria-label="Node Category Palette"
      className="flex h-full w-64 shrink-0 flex-col border-r border-[#25334a] bg-[#111827]"
    >
      {/* Header */}
      <div className="border-b border-[#25334a] px-3 py-2.5">
        <div className="flex items-center justify-between gap-2">
          <h2 className="text-xs font-semibold tracking-wide text-[#e5edf8] uppercase">
            Node Palette
          </h2>
          <span className="font-mono-num rounded border border-[#25334a] bg-[#0b111c] px-1.5 py-0.5 text-[10px] text-[#5eead4]">
            {filtered.length}/{NODE_CATEGORIES.length}
          </span>
        </div>
        <p className="mt-0.5 text-[10.5px] text-[#8fa1bb]">
          {readOnly
            ? "Locked in Read-Only Live View"
            : "Drag onto canvas or click to add"}
        </p>

        {/* Search Input */}
        <div className="relative mt-2">
          <Search
            className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[#64748b]"
            aria-hidden="true"
          />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search 18 categories..."
            aria-label="Filter node categories"
            className="h-8 w-full rounded-md border border-[#25334a] bg-[#0b111c] pl-8 pr-7 text-xs text-[#e5edf8] placeholder:text-[#64748b] focus-visible:border-[#14b8a6] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[#14b8a6]"
          />
          {query && (
            <button
              type="button"
              onClick={() => setQuery("")}
              aria-label="Clear search"
              className="absolute right-2 top-1/2 -translate-y-1/2 rounded p-0.5 text-[#64748b] hover:text-[#e5edf8]"
            >
              <X className="h-3 w-3" />
            </button>
          )}
        </div>
      </div>

      {/* Category List */}
      <div className="flex-1 overflow-y-auto px-2.5 py-2 space-y-3">
        {CATEGORY_GROUPS.map((groupName) => {
          const items = filtered.filter((item) => item.group === groupName);
          if (items.length === 0) return null;
          return (
            <section key={groupName} className="space-y-1.5">
              <h3 className="px-1 text-[10px] font-semibold tracking-wider text-[#64748b] uppercase">
                {groupName}
              </h3>
              <div className="space-y-1">
                {items.map((meta) => {
                  const Icon = getCategoryIcon(meta.category);
                  return (
                    <button
                      key={meta.category}
                      type="button"
                      draggable={!readOnly}
                      disabled={readOnly}
                      onDragStart={(e) => handleDragStart(e, meta.category)}
                      onClick={() => onAddCategory(meta.category)}
                      title={meta.description}
                      data-testid={`palette-item-${meta.category}`}
                      className={cn(
                        "group flex w-full items-center gap-2 rounded-md border border-[#25334a]/80 bg-[#172133] px-2 py-1.5 text-left transition-colors",
                        readOnly
                          ? "cursor-not-allowed opacity-55"
                          : "cursor-grab hover:border-[#3c5273] hover:bg-[#1c283d] active:cursor-grabbing"
                      )}
                    >
                      <span
                        className="h-7 w-1 shrink-0 rounded-full"
                        style={{ backgroundColor: meta.accentColor }}
                        aria-hidden="true"
                      />
                      <span
                        className="flex h-6 w-6 shrink-0 items-center justify-center rounded border border-[#25334a]"
                        style={{ backgroundColor: meta.accentSoft }}
                      >
                        <Icon
                          className="h-3.5 w-3.5"
                          style={{ color: meta.accentColor }}
                        />
                      </span>
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-1">
                          <span className="truncate text-[11.5px] font-medium text-[#e5edf8]">
                            {meta.label}
                          </span>
                          {meta.lockedByDefault && (
                            <Lock
                              className="h-2.5 w-2.5 shrink-0 text-[#f59e0b]"
                              aria-label="Safety-critical locked category"
                            />
                          )}
                        </div>
                        <div className="flex items-center justify-between gap-1 font-mono-num text-[9.5px] text-[#8fa1bb]">
                          <span className="truncate">
                            {meta.defaultAgentId ?? meta.shortLabel}
                          </span>
                          <span className="shrink-0 text-[#64748b]">
                            {meta.accepts.length}→{meta.emits.length}
                          </span>
                        </div>
                      </div>
                      {!readOnly && (
                        <Plus
                          className="h-3.5 w-3.5 shrink-0 text-[#64748b] opacity-0 transition-opacity group-hover:opacity-100 group-hover:text-[#14b8a6]"
                          aria-hidden="true"
                        />
                      )}
                    </button>
                  );
                })}
              </div>
            </section>
          );
        })}

        {filtered.length === 0 && (
          <div className="rounded-md border border-dashed border-[#25334a] px-3 py-6 text-center text-xs text-[#64748b]">
            No categories match &ldquo;{query}&rdquo;.
          </div>
        )}
      </div>
    </aside>
  );
}

"use client";

import * as React from "react";
import {
  History,
  Pause,
  Play,
  RotateCcw,
  SkipBack,
  SkipForward,
  X,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { apiRequest } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { OfficeReplayItem } from "./types";

export interface OfficeReplayBarProps {
  backendOnline: boolean;
  onApplyReplayIndex: (events: OfficeReplayItem[], index: number) => void;
  onExit: () => void;
}

const SPEEDS = [0.5, 1, 2, 4] as const;

export function OfficeReplayBar({
  backendOnline,
  onApplyReplayIndex,
  onExit,
}: OfficeReplayBarProps) {
  const [events, setEvents] = React.useState<OfficeReplayItem[]>([]);
  const [index, setIndex] = React.useState(0);
  const [playing, setPlaying] = React.useState(false);
  const [speed, setSpeed] = React.useState<number>(1);
  const [loading, setLoading] = React.useState(true);
  const [error, setError] = React.useState<string | null>(null);

  React.useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);

    apiRequest<Array<Record<string, unknown>>>("/office/replay", {
      query: { from_seq: 0, limit: 500, read_only: true },
    })
      .then((raw) => {
        if (cancelled) return;
        const normalized: OfficeReplayItem[] = Array.isArray(raw)
          ? raw.map((ev, idx) => ({
              replay_id: String(ev.replay_id ?? ev.event_id ?? `rep-${idx}`),
              sequence_number:
                typeof ev.sequence_number === "number" ? ev.sequence_number : idx,
              event_id: String(ev.event_id ?? `evt-${idx}`),
              event_type: String(ev.event_type ?? "agent.state.changed"),
              agent_id: typeof ev.agent_id === "string" ? ev.agent_id : null,
              room_id: typeof ev.room_id === "string" ? ev.room_id : null,
              target_room_id:
                typeof ev.target_room_id === "string" ? ev.target_room_id : null,
              state:
                typeof ev.state === "string"
                  ? (ev.state as OfficeReplayItem["state"])
                  : null,
              message: String(ev.message ?? ""),
              payload:
                ev.payload && typeof ev.payload === "object"
                  ? (ev.payload as Record<string, unknown>)
                  : {},
              timestamp_utc: String(
                ev.timestamp_utc ?? new Date().toISOString()
              ),
              read_only: true,
            }))
          : [];
        setEvents(normalized);
        setIndex(0);
        if (normalized.length > 0) {
          onApplyReplayIndex(normalized, 0);
        }
      })
      .catch((err) => {
        if (cancelled) return;
        setError(
          backendOnline
            ? err instanceof Error
              ? err.message
              : "Failed to load replay events."
            : "Backend offline — cannot load historical replay events."
        );
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [backendOnline]);

  // Playback timer respecting speed control (0.5x / 1x / 2x / 4x)
  React.useEffect(() => {
    if (!playing || events.length === 0) return;
    const intervalMs = Math.max(120, Math.round(900 / speed));
    const timer = window.setInterval(() => {
      setIndex((prev) => {
        const next = prev + 1;
        if (next >= events.length) {
          setPlaying(false);
          return events.length - 1;
        }
        onApplyReplayIndex(events, next);
        return next;
      });
    }, intervalMs);
    return () => window.clearInterval(timer);
  }, [playing, speed, events, onApplyReplayIndex]);

  const jumpTo = (nextIdx: number) => {
    if (events.length === 0) return;
    const clamped = Math.max(0, Math.min(events.length - 1, nextIdx));
    setIndex(clamped);
    onApplyReplayIndex(events, clamped);
  };

  const current = events[index];

  return (
    <div
      role="region"
      aria-label="Historical Replay Controller"
      className="shrink-0 overflow-hidden rounded-lg border border-[#f59e0b]/50 bg-[#111827]"
    >
      {/* Prominent read-only historical playback warning banner */}
      <div className="flex items-center justify-between gap-2 border-b border-[#f59e0b]/40 bg-[#f59e0b]/15 px-3 py-1.5 text-[11px] font-bold tracking-wider text-[#fcd34d] uppercase">
        <span className="flex items-center gap-2">
          <History className="h-3.5 w-3.5 shrink-0" />
          HISTORICAL PLAYBACK — READ ONLY (NO ORDERS SENT)
        </span>
        <button
          type="button"
          onClick={onExit}
          className="inline-flex items-center gap-1 rounded border border-[#f59e0b]/50 bg-[#0b111c]/60 px-2 py-0.5 text-[10px] font-semibold text-[#fcd34d] hover:bg-[#0b111c]"
        >
          <X className="h-3 w-3" />
          Exit Replay
        </button>
      </div>

      <div className="flex flex-wrap items-center gap-3 px-3 py-2">
        {/* Transport buttons */}
        <div className="flex items-center gap-1">
          <Button
            size="icon"
            variant="secondary"
            className="h-7 w-7"
            disabled={events.length === 0}
            onClick={() => {
              setPlaying(false);
              jumpTo(0);
            }}
            title="Restart replay"
          >
            <RotateCcw className="h-3.5 w-3.5" />
          </Button>
          <Button
            size="icon"
            variant="secondary"
            className="h-7 w-7"
            disabled={events.length === 0 || index <= 0}
            onClick={() => {
              setPlaying(false);
              jumpTo(index - 1);
            }}
            title="Step back"
          >
            <SkipBack className="h-3.5 w-3.5" />
          </Button>
          <Button
            size="icon"
            variant="default"
            className="h-7 w-7 bg-[#f59e0b] text-[#0b111c] hover:bg-[#d97706]"
            disabled={events.length === 0}
            onClick={() => {
              if (index >= events.length - 1 && !playing) {
                jumpTo(0);
              }
              setPlaying((p) => !p);
            }}
            title={playing ? "Pause" : "Play"}
          >
            {playing ? (
              <Pause className="h-3.5 w-3.5" />
            ) : (
              <Play className="h-3.5 w-3.5" />
            )}
          </Button>
          <Button
            size="icon"
            variant="secondary"
            className="h-7 w-7"
            disabled={events.length === 0 || index >= events.length - 1}
            onClick={() => {
              setPlaying(false);
              jumpTo(index + 1);
            }}
            title="Step forward"
          >
            <SkipForward className="h-3.5 w-3.5" />
          </Button>
        </div>

        {/* Speed pills */}
        <div className="flex items-center gap-0.5 rounded border border-[#25334a] bg-[#0b111c] p-0.5">
          {SPEEDS.map((s) => (
            <button
              key={s}
              type="button"
              onClick={() => setSpeed(s)}
              className={cn(
                "rounded px-1.5 py-0.5 font-mono-num text-[10px] font-semibold transition-colors",
                speed === s
                  ? "bg-[#f59e0b]/25 text-[#fcd34d]"
                  : "text-[#8fa1bb] hover:text-[#e5edf8]"
              )}
            >
              {s}x
            </button>
          ))}
        </div>

        {/* Scrubber */}
        <div className="flex min-w-[200px] flex-1 flex-col gap-1">
          {loading ? (
            <span className="text-[11px] text-[#8fa1bb]">
              Loading replay history…
            </span>
          ) : error ? (
            <span className="text-[11px] text-[#fca5a5]">{error}</span>
          ) : events.length === 0 ? (
            <span className="text-[11px] text-[#8fa1bb]">
              No replay events recorded yet. Run an ATLAS cycle or workflow to
              capture historical telemetry.
            </span>
          ) : (
            <>
              <input
                type="range"
                min={0}
                max={Math.max(0, events.length - 1)}
                value={index}
                onChange={(e) => {
                  setPlaying(false);
                  jumpTo(Number(e.target.value));
                }}
                aria-label="Replay timeline scrubber"
                className="h-1.5 w-full cursor-pointer accent-[#f59e0b]"
              />
              <div className="flex items-center justify-between gap-2 text-[10px] text-[#8fa1bb]">
                <span className="font-mono-num">
                  Event {index + 1}/{events.length} · seq #
                  {current?.sequence_number ?? 0}
                </span>
                <span className="truncate text-[#cbd5e1]">
                  {current?.agent_id ? `${current.agent_id}: ` : ""}
                  {current?.event_type}
                  {current?.state ? ` → ${current.state}` : ""}
                </span>
                <span className="font-mono-num shrink-0">
                  {current?.timestamp_utc
                    ? new Date(current.timestamp_utc).toLocaleTimeString()
                    : ""}
                </span>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

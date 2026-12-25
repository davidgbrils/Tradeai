"use client";

import * as React from "react";
import { RefreshCw, Users, X } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { apiRequest } from "@/lib/api";
import { sanitizeStructuredDisplay } from "./layoutUtils";
import type { OfficeLiveAgent, OfficeMeetingRecord } from "./types";

export interface MeetingRoomPanelProps {
  activeMeetingsRaw: Array<Record<string, unknown>>;
  agentsById: Map<string, OfficeLiveAgent>;
  backendOnline: boolean;
  onSelectAgent: (agentId: string) => void;
  onClose: () => void;
}

function normalizeMeeting(
  raw: Record<string, unknown>,
  isLive: boolean
): OfficeMeetingRecord {
  const participants = Array.isArray(raw.participants)
    ? raw.participants.filter((p): p is string => typeof p === "string")
    : Array.isArray(raw.participant_ids)
      ? raw.participant_ids.filter((p): p is string => typeof p === "string")
      : [];

  const findings: Array<{ agent_id: string; summary: string }> = [];
  if (Array.isArray(raw.findings)) {
    for (const item of raw.findings) {
      if (item && typeof item === "object") {
        const obj = item as Record<string, unknown>;
        const safe = sanitizeStructuredDisplay(obj);
        const aid = typeof obj.agent_id === "string" ? obj.agent_id : "AGENT";
        const text =
          safe.summary ?? safe.finding ?? safe.message ?? safe.conclusion ?? "";
        if (text) findings.push({ agent_id: aid, summary: text });
      }
    }
  } else if (Array.isArray(raw.contributions)) {
    for (const item of raw.contributions) {
      if (item && typeof item === "object") {
        const obj = item as Record<string, unknown>;
        const safe = sanitizeStructuredDisplay(obj);
        const aid = typeof obj.agent_id === "string" ? obj.agent_id : "AGENT";
        const text = safe.summary ?? safe.content ?? safe.message ?? "";
        if (text) findings.push({ agent_id: aid, summary: text });
      }
    }
  }

  const decisionRaw =
    typeof raw.decision_summary === "string"
      ? raw.decision_summary
      : typeof raw.decision === "string"
        ? raw.decision
        : typeof raw.summary === "string"
          ? raw.summary
          : null;

  return {
    meeting_id: String(raw.meeting_id ?? raw.workflow_run_id ?? Math.random()),
    topic: String(raw.topic ?? "Coordination Meeting"),
    participants,
    room_id: String(raw.room_id ?? "meeting_room"),
    status: isLive ? "LIVE" : "COMPLETED",
    started_at:
      typeof raw.started_at === "string"
        ? raw.started_at
        : typeof raw.timestamp_utc === "string"
          ? raw.timestamp_utc
          : null,
    completed_at:
      typeof raw.completed_at === "string" ? raw.completed_at : null,
    findings,
    decision_summary: decisionRaw,
  };
}

export function MeetingRoomPanel({
  activeMeetingsRaw,
  agentsById,
  backendOnline,
  onSelectAgent,
  onClose,
}: MeetingRoomPanelProps) {
  const [history, setHistory] = React.useState<OfficeMeetingRecord[]>([]);
  const [loading, setLoading] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);

  const loadMeetings = React.useCallback(async () => {
    if (!backendOnline) {
      setError("Backend offline — showing live snapshot events only.");
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const data = await apiRequest<Array<Record<string, unknown>>>(
        "/agents/meetings"
      );
      if (Array.isArray(data)) {
        setHistory(data.map((item) => normalizeMeeting(item, false)));
      }
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Could not load meeting history."
      );
    } finally {
      setLoading(false);
    }
  }, [backendOnline]);

  React.useEffect(() => {
    void loadMeetings();
  }, [loadMeetings]);

  const liveMeetings = React.useMemo(
    () => activeMeetingsRaw.map((m) => normalizeMeeting(m, true)),
    [activeMeetingsRaw]
  );

  const mergedMeetings = React.useMemo(() => {
    const byId = new Map<string, OfficeMeetingRecord>();
    for (const m of liveMeetings) byId.set(m.meeting_id, m);
    for (const m of history) {
      if (!byId.has(m.meeting_id)) byId.set(m.meeting_id, m);
    }
    return Array.from(byId.values());
  }, [liveMeetings, history]);

  return (
    <aside
      aria-label="Meeting Room Panel"
      className="flex h-full flex-col overflow-hidden rounded-lg border border-[#25334a] bg-[#111827] text-[#e5edf8]"
    >
      <div className="flex shrink-0 items-center justify-between border-b border-[#25334a] bg-[#0f172a] px-3 py-2.5">
        <div className="flex items-center gap-2">
          <Users className="h-4 w-4 text-[#14b8a6]" />
          <div>
            <h2 className="text-xs font-semibold text-[#e5edf8]">
              War Room Meetings
            </h2>
            <p className="text-[10px] text-[#8fa1bb]">
              {liveMeetings.length} active · {history.length} recorded
            </p>
          </div>
        </div>
        <div className="flex items-center gap-1">
          <Button
            size="icon"
            variant="ghost"
            className="h-7 w-7"
            onClick={() => void loadMeetings()}
            disabled={loading}
            title="Refresh meetings from backend (read-only)"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
          </Button>
          <button
            type="button"
            onClick={onClose}
            className="rounded p-1 text-[#8fa1bb] hover:bg-[#172133] hover:text-[#e5edf8]"
            aria-label="Close meeting panel"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      </div>

      <div className="flex-1 space-y-2.5 overflow-y-auto p-3">
        {error && (
          <div className="rounded border border-[#f59e0b]/40 bg-[#f59e0b]/10 px-2.5 py-1.5 text-[11px] text-[#fcd34d]">
            {error}
          </div>
        )}

        {mergedMeetings.length === 0 ? (
          <div className="flex flex-col items-center justify-center rounded border border-dashed border-[#25334a] bg-[#0b111c] p-5 text-center">
            <Users className="mb-2 h-5 w-5 text-[#334663]" />
            <p className="text-xs font-medium text-[#cbd5e1]">
              No Workflow Meetings Active
            </p>
            <p className="mt-1 text-[11px] text-[#8fa1bb]">
              When ATLAS convenes specialists during a real backend workflow,
              agents walk to the Meeting Room and their concise findings appear
              here automatically.
            </p>
          </div>
        ) : (
          mergedMeetings.map((mtg) => (
            <div
              key={mtg.meeting_id}
              className="rounded border border-[#25334a] bg-[#172133]/70 p-2.5"
            >
              <div className="flex items-start justify-between gap-2">
                <h3 className="text-xs font-semibold text-[#e5edf8]">
                  {mtg.topic}
                </h3>
                <Badge
                  variant={mtg.status === "LIVE" ? "emerald" : "outline"}
                  className="px-1.5 py-0 text-[9px]"
                >
                  {mtg.status}
                </Badge>
              </div>
              {mtg.started_at && (
                <p className="mt-0.5 font-mono-num text-[10px] text-[#64748b]">
                  {new Date(mtg.started_at).toLocaleString()}
                </p>
              )}

              {/* Participants */}
              {mtg.participants.length > 0 && (
                <div className="mt-2 flex flex-wrap gap-1">
                  {mtg.participants.map((pid) => {
                    const live = agentsById.get(pid);
                    return (
                      <button
                        key={pid}
                        type="button"
                        onClick={() => onSelectAgent(pid)}
                        className="inline-flex items-center gap-1 rounded border border-[#25334a] bg-[#0b111c] px-1.5 py-0.5 text-[10px] text-[#cbd5e1] hover:border-[#14b8a6]"
                      >
                        {live && (
                          <img
                            src={live.avatar_path}
                            alt=""
                            width={14}
                            height={14}
                            className="h-3.5 w-3.5 rounded-sm"
                            style={{ imageRendering: "pixelated" }}
                          />
                        )}
                        <span className="font-mono-num">
                          {live?.codename ?? pid}
                        </span>
                      </button>
                    );
                  })}
                </div>
              )}

              {/* Concise findings (zero chain-of-thought) */}
              {mtg.findings.length > 0 && (
                <div className="mt-2 space-y-1">
                  <p className="text-[10px] font-semibold tracking-wider text-[#8fa1bb] uppercase">
                    Key Findings
                  </p>
                  {mtg.findings.map((f, idx) => (
                    <div
                      key={`${mtg.meeting_id}-f-${idx}`}
                      className="rounded border border-[#25334a] bg-[#0b111c] px-2 py-1 text-[11px] text-[#cbd5e1]"
                    >
                      <span className="mr-1.5 font-mono-num text-[10px] font-semibold text-[#5eead4]">
                        {f.agent_id}:
                      </span>
                      {f.summary}
                    </div>
                  ))}
                </div>
              )}

              {/* Decision summary */}
              {mtg.decision_summary && (
                <div className="mt-2 rounded border border-[#14b8a6]/30 bg-[#14b8a6]/10 px-2 py-1.5 text-[11px] text-[#e5edf8]">
                  <span className="mr-1 font-semibold text-[#5eead4]">
                    Decision:
                  </span>
                  {mtg.decision_summary}
                </div>
              )}
            </div>
          ))
        )}
      </div>

      <div className="shrink-0 border-t border-[#25334a] bg-[#0b111c] px-3 py-2 text-[10px] text-[#64748b]">
        Event-driven from backend workflows · Zero extra LLM calls.
      </div>
    </aside>
  );
}

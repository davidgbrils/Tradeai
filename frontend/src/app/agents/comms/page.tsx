"use client";

import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  MessagesSquare,
  Plus,
  RefreshCw,
  Search,
  Users,
} from "lucide-react";
import { api, apiRequest, ApiError } from "@/lib/api";
import type { Division } from "@/lib/types";
import { cn, formatUTC } from "@/lib/utils";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { EmptyState } from "@/components/ui/empty-state";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

interface RawMessageRecord {
  message_id?: string;
  event_id?: string;
  correlation_id?: string | null;
  workflow_run_id?: string | null;
  sender_agent_id?: string;
  recipient_agent_id?: string | null;
  agent_id?: string | null;
  channel?: string;
  message_type?: string;
  content?: string;
  structured_payload?: Record<string, unknown>;
  payload?: Record<string, unknown>;
  timestamp_utc?: string | null;
}

interface NormalizedMessage {
  id: string;
  correlation_id: string | null;
  sender: string;
  recipient: string;
  channel: string;
  message_type: string;
  content: string;
  timestamp_utc: string | null;
  structured_payload: Record<string, unknown>;
}

interface MeetingRecord {
  meeting_id?: string;
  topic?: string;
  participants?: string[];
  participant_ids?: string[];
  summary?: string;
  consensus?: string;
  messages?: Array<Record<string, unknown>>;
  created_at?: string;
  timestamp_utc?: string;
  [key: string]: unknown;
}

const DIVISIONS: Array<"ALL" | Division> = [
  "ALL",
  "COMMAND",
  "MARKET_INTELLIGENCE",
  "STRATEGY_QUANT",
  "RISK_MANAGEMENT",
  "EXECUTION_MONITORING",
  "EVALUATION_QA",
];

function normalizeMessage(raw: RawMessageRecord, index: number): NormalizedMessage {
  const payload = raw.payload ?? raw.structured_payload ?? {};
  const sender =
    raw.sender_agent_id ??
    (typeof payload.sender_agent_id === "string" ? payload.sender_agent_id : null) ??
    raw.agent_id ??
    "SYSTEM";
  const recipient =
    raw.recipient_agent_id ??
    (typeof payload.recipient_agent_id === "string" ? payload.recipient_agent_id : null) ??
    "BROADCAST";
  const content =
    raw.content ??
    (typeof payload.content === "string"
      ? payload.content
      : typeof payload.summary === "string"
        ? payload.summary
        : JSON.stringify(payload));
  return {
    id: raw.message_id ?? raw.event_id ?? `msg-${index}`,
    correlation_id: raw.correlation_id ?? null,
    sender,
    recipient,
    channel:
      raw.channel ?? (typeof payload.channel === "string" ? payload.channel : "coordination"),
    message_type:
      raw.message_type ??
      (typeof payload.message_type === "string" ? payload.message_type : "MESSAGE"),
    content,
    timestamp_utc: raw.timestamp_utc ?? null,
    structured_payload: raw.structured_payload ?? payload,
  };
}

function msgTypeVariant(
  msgType: string
): "teal" | "blue" | "emerald" | "amber" | "crimson" | "outline" {
  const upper = msgType.toUpperCase();
  if (upper === "VETO" || upper === "ALERT") return "crimson";
  if (upper === "SIGNAL") return "emerald";
  if (upper === "COMMAND") return "teal";
  if (upper === "REQUEST" || upper === "RESPONSE") return "blue";
  if (upper === "SUMMARY") return "amber";
  return "outline";
}

export default function AgentCommsPage() {
  const queryClient = useQueryClient();
  const [divisionFilter, setDivisionFilter] = React.useState<"ALL" | Division>("ALL");
  const [agentFilter, setAgentFilter] = React.useState<string>("ALL");
  const [search, setSearch] = React.useState<string>("");
  const [autoRefresh, setAutoRefresh] = React.useState<boolean>(true);
  const [meetingOpen, setMeetingOpen] = React.useState<boolean>(false);
  const [meetingTopic, setMeetingTopic] = React.useState<string>("EURUSD Regime Alignment");
  const [meetingParticipants, setMeetingParticipants] = React.useState<string>(
    "M00_ATLAS,A01_PRICE,B09_FUSION,C01_AEGIS"
  );

  const agentsQuery = useQuery({
    queryKey: ["agents", "list"],
    queryFn: () => api.agents.list(),
  });

  const messagesQuery = useQuery({
    queryKey: ["agents", "messages", "stream"],
    queryFn: () =>
      apiRequest<RawMessageRecord[]>("/agents/messages", { query: { limit: 200 } }),
    refetchInterval: autoRefresh ? 5_000 : false,
  });

  const meetingsQuery = useQuery({
    queryKey: ["agents", "meetings"],
    queryFn: () => apiRequest<MeetingRecord[]>("/agents/meetings"),
    refetchInterval: autoRefresh ? 10_000 : false,
  });

  const divisionByAgent = React.useMemo(() => {
    const map = new Map<string, Division>();
    for (const a of agentsQuery.data ?? []) {
      map.set(a.agent_id, a.division);
    }
    return map;
  }, [agentsQuery.data]);

  const normalizedMessages = React.useMemo(
    () => (messagesQuery.data ?? []).map((m, idx) => normalizeMessage(m, idx)),
    [messagesQuery.data]
  );

  const filteredMessages = React.useMemo(() => {
    const q = search.trim().toLowerCase();
    return normalizedMessages.filter((msg) => {
      if (agentFilter !== "ALL" && msg.sender !== agentFilter && msg.recipient !== agentFilter) {
        return false;
      }
      if (divisionFilter !== "ALL") {
        const sDiv = divisionByAgent.get(msg.sender);
        const rDiv = divisionByAgent.get(msg.recipient);
        if (sDiv !== divisionFilter && rDiv !== divisionFilter) return false;
      }
      if (!q) return true;
      return (
        msg.sender.toLowerCase().includes(q) ||
        msg.recipient.toLowerCase().includes(q) ||
        msg.content.toLowerCase().includes(q) ||
        msg.channel.toLowerCase().includes(q) ||
        msg.message_type.toLowerCase().includes(q)
      );
    });
  }, [normalizedMessages, agentFilter, divisionFilter, divisionByAgent, search]);

  const filteredMeetings = React.useMemo(() => {
    const list = meetingsQuery.data ?? [];
    return list.filter((mt) => {
      const participants = (mt.participants ?? mt.participant_ids ?? []).map(String);
      if (agentFilter !== "ALL" && !participants.includes(agentFilter)) {
        return false;
      }
      if (divisionFilter !== "ALL") {
        const matchesDiv = participants.some(
          (pid) => divisionByAgent.get(pid) === divisionFilter
        );
        if (!matchesDiv) return false;
      }
      return true;
    });
  }, [meetingsQuery.data, agentFilter, divisionFilter, divisionByAgent]);

  const conveneMutation = useMutation({
    mutationFn: async () => {
      const participantIds = meetingParticipants
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      return apiRequest<MeetingRecord>("/agents/meetings", {
        method: "POST",
        timeoutMs: 60_000,
        body: {
          topic: meetingTopic.trim(),
          participant_ids: participantIds,
          context: {},
        },
      });
    },
    onSuccess: () => {
      setMeetingOpen(false);
      void queryClient.invalidateQueries({ queryKey: ["agents", "meetings"] });
      void queryClient.invalidateQueries({ queryKey: ["agents", "messages"] });
    },
  });

  return (
    <div className="mx-auto flex max-w-[1600px] flex-col gap-5 p-4 lg:p-6">
      {/* Header */}
      <div className="flex flex-col gap-3 border-b border-[#25334a] pb-4 lg:flex-row lg:items-center lg:justify-between">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <MessagesSquare className="h-5 w-5 text-[#14b8a6]" />
            <h1 className="text-xl font-semibold tracking-tight text-[#e5edf8]">
              Agent Communication
            </h1>
            <Badge variant="teal" className="font-mono-num">
              {filteredMessages.length} Messages
            </Badge>
            <Badge variant="blue" className="font-mono-num">
              {filteredMeetings.length} Meetings
            </Badge>
          </div>
          <p className="text-xs text-[#8fa1bb]">
            Live inter-agent message stream and structured coordination meetings with division and agent filters.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <div className="flex items-center gap-2 text-xs text-[#8fa1bb]">
            <Switch checked={autoRefresh} onCheckedChange={setAutoRefresh} />
            <span>Live Poll (5s)</span>
          </div>
          <Button size="sm" onClick={() => setMeetingOpen(true)}>
            <Plus className="h-3.5 w-3.5" />
            Convene Meeting
          </Button>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => {
              void messagesQuery.refetch();
              void meetingsQuery.refetch();
            }}
          >
            <RefreshCw
              className={cn(
                "h-3.5 w-3.5",
                (messagesQuery.isFetching || meetingsQuery.isFetching) && "animate-spin"
              )}
            />
          </Button>
        </div>
      </div>

      {/* Filters */}
      <Card>
        <CardContent className="grid grid-cols-1 gap-3 p-4 md:grid-cols-3">
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-[#8fa1bb]" />
            <Input
              placeholder="Search content, channel, sender..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className="pl-8 text-xs"
            />
          </div>
          <Select
            aria-label="Filter by division"
            value={divisionFilter}
            onChange={(e) => setDivisionFilter(e.target.value as "ALL" | Division)}
          >
            {DIVISIONS.map((div) => (
              <option key={div} value={div}>
                {div === "ALL" ? "All Divisions" : div.replaceAll("_", " ")}
              </option>
            ))}
          </Select>
          <Select
            aria-label="Filter by agent"
            value={agentFilter}
            onChange={(e) => setAgentFilter(e.target.value)}
          >
            <option value="ALL">All Agents</option>
            {(agentsQuery.data ?? []).map((a) => (
              <option key={a.agent_id} value={a.agent_id}>
                {a.agent_id} — {a.display_name}
              </option>
            ))}
          </Select>
        </CardContent>
      </Card>

      {(messagesQuery.isError || meetingsQuery.isError) && (
        <Alert variant="danger" title="Communication stream error">
          {messagesQuery.error instanceof ApiError
            ? messagesQuery.error.message
            : meetingsQuery.error instanceof ApiError
              ? meetingsQuery.error.message
              : "Failed to contact backend."}
        </Alert>
      )}

      <Tabs defaultValue="messages">
        <TabsList>
          <TabsTrigger value="messages">
            Message Stream ({filteredMessages.length})
          </TabsTrigger>
          <TabsTrigger value="meetings">
            Coordination Meetings ({filteredMeetings.length})
          </TabsTrigger>
        </TabsList>

        <TabsContent value="messages">
          <Card>
            <CardContent className="p-4">
              {messagesQuery.isLoading ? (
                <div className="space-y-2.5">
                  {Array.from({ length: 6 }).map((_, i) => (
                    <Skeleton key={i} className="h-16 w-full" />
                  ))}
                </div>
              ) : filteredMessages.length === 0 ? (
                <EmptyState
                  icon={MessagesSquare}
                  title="No inter-agent messages match current filters"
                  description="Run an ATLAS cycle or convene a coordination meeting to populate live agent traffic."
                />
              ) : (
                <div className="space-y-2.5">
                  {filteredMessages.map((msg) => (
                    <div
                      key={msg.id}
                      className="rounded-md border border-[#25334a] bg-[#0b111c] p-3.5 transition-colors hover:border-[#334663]"
                    >
                      <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2 text-xs">
                          <Badge variant={msgTypeVariant(msg.message_type)}>
                            {msg.message_type}
                          </Badge>
                          <span className="font-mono-num font-semibold text-[#5eead4]">
                            {msg.sender}
                          </span>
                          <span className="text-[#8fa1bb]">→</span>
                          <span className="font-mono-num font-semibold text-[#93c5fd]">
                            {msg.recipient}
                          </span>
                          <Badge variant="outline" className="text-[10px]">
                            #{msg.channel}
                          </Badge>
                        </div>
                        <div className="flex items-center gap-2 text-[10px] text-[#8fa1bb]">
                          {msg.correlation_id && (
                            <span className="font-mono-num">
                              corr:{msg.correlation_id.slice(0, 10)}
                            </span>
                          )}
                          <span className="font-mono-num">
                            {formatUTC(msg.timestamp_utc)}
                          </span>
                        </div>
                      </div>
                      <p className="whitespace-pre-wrap text-xs leading-relaxed text-[#e5edf8]">
                        {msg.content}
                      </p>
                    </div>
                  ))}
                </div>
              )}
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="meetings">
          <Card>
            <CardContent className="p-4">
              {meetingsQuery.isLoading ? (
                <div className="space-y-2.5">
                  <Skeleton className="h-24 w-full" />
                  <Skeleton className="h-24 w-full" />
                </div>
              ) : filteredMeetings.length === 0 ? (
                <EmptyState
                  icon={Users}
                  title="No coordination meetings yet"
                  description="Convene a structured multi-agent meeting to align signals and risk review across divisions."
                  action={
                    <Button size="sm" onClick={() => setMeetingOpen(true)}>
                      <Plus className="h-3.5 w-3.5" />
                      Convene Meeting
                    </Button>
                  }
                />
              ) : (
                <div className="space-y-3">
                  {filteredMeetings.map((mt, idx) => {
                    const participants = (mt.participants ?? mt.participant_ids ?? []).map(
                      String
                    );
                    return (
                      <Card key={mt.meeting_id ?? `mt-${idx}`} className="bg-[#0b111c]">
                        <CardHeader className="py-3">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <CardTitle>{mt.topic ?? "Coordination Meeting"}</CardTitle>
                            <span className="font-mono-num text-[10px] text-[#8fa1bb]">
                              {formatUTC(mt.timestamp_utc ?? mt.created_at)}
                            </span>
                          </div>
                          <CardDescription className="flex flex-wrap gap-1.5 pt-1">
                            {participants.map((p) => (
                              <Badge key={p} variant="teal" className="font-mono-num text-[10px]">
                                {p}
                              </Badge>
                            ))}
                          </CardDescription>
                        </CardHeader>
                        <CardContent className="space-y-2 p-4">
                          {mt.summary && (
                            <p className="text-xs leading-relaxed text-[#e5edf8]">
                              {mt.summary}
                            </p>
                          )}
                          <pre className="font-mono-num max-h-44 overflow-auto rounded border border-[#25334a] bg-[#111827] p-2.5 text-[10px] text-[#8fa1bb]">
                            {JSON.stringify(mt, null, 2)}
                          </pre>
                        </CardContent>
                      </Card>
                    );
                  })}
                </div>
              )}
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>

      {/* Convene Meeting Dialog */}
      <Dialog open={meetingOpen} onOpenChange={setMeetingOpen}>
        <DialogContent onClose={() => setMeetingOpen(false)}>
          <DialogHeader>
            <DialogTitle>Convene Agent Coordination Meeting</DialogTitle>
            <DialogDescription>
              Calls POST /api/v1/agents/meetings through M00 ATLAS. Requires authentication token.
            </DialogDescription>
          </DialogHeader>
          <DialogBody className="space-y-3">
            {conveneMutation.isError && (
              <Alert variant="danger" title="Meeting failed">
                {conveneMutation.error instanceof ApiError
                  ? conveneMutation.error.message
                  : "Request failed."}
              </Alert>
            )}
            <div className="space-y-1">
              <label className="text-[11px] font-medium text-[#8fa1bb]">Topic</label>
              <Input
                value={meetingTopic}
                onChange={(e) => setMeetingTopic(e.target.value)}
                placeholder="EURUSD Session Review"
              />
            </div>
            <div className="space-y-1">
              <label className="text-[11px] font-medium text-[#8fa1bb]">
                Participant Agent IDs (comma-separated)
              </label>
              <Input
                value={meetingParticipants}
                onChange={(e) => setMeetingParticipants(e.target.value)}
                className="font-mono-num"
              />
            </div>
          </DialogBody>
          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setMeetingOpen(false)}>
              Cancel
            </Button>
            <Button
              size="sm"
              disabled={!meetingTopic.trim() || conveneMutation.isPending}
              onClick={() => conveneMutation.mutate()}
            >
              {conveneMutation.isPending ? "Running..." : "Start Meeting"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

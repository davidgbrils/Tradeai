"use client";

import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bell, CheckCheck, CheckCircle2, RefreshCw } from "lucide-react";
import { apiRequest, ApiError } from "@/lib/api";
import { cn, formatUTC } from "@/lib/utils";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";

interface NotificationRow {
  notification_id: string;
  severity: "INFO" | "SUCCESS" | "WARNING" | "ERROR" | "CRITICAL" | string;
  category: string;
  title: string;
  message: string;
  source: string;
  read: boolean;
  metadata?: Record<string, unknown>;
  created_at: string;
}

const SEVERITY_FILTERS = ["ALL", "CRITICAL", "WARNING", "INFO"] as const;
type SeverityFilter = (typeof SEVERITY_FILTERS)[number];

function severityBadge(
  severity: string
): "crimson" | "amber" | "blue" | "emerald" | "outline" {
  const s = severity.toUpperCase();
  if (s === "CRITICAL" || s === "ERROR") return "crimson";
  if (s === "WARNING") return "amber";
  if (s === "SUCCESS") return "emerald";
  if (s === "INFO") return "blue";
  return "outline";
}

function errMsg(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.status === 401 || err.status === 403) {
      return `${err.message} (Configure your Bearer Token in Settings.)`;
    }
    return err.message;
  }
  return err instanceof Error ? err.message : "Request failed";
}

export default function NotificationsPage() {
  const queryClient = useQueryClient();
  const [severityFilter, setSeverityFilter] = React.useState<SeverityFilter>("ALL");
  const [unreadOnly, setUnreadOnly] = React.useState(false);

  const notificationsQuery = useQuery({
    queryKey: ["notifications", severityFilter, unreadOnly],
    queryFn: () =>
      apiRequest<NotificationRow[]>("/notifications", {
        query: {
          limit: 100,
          unread_only: unreadOnly || undefined,
          severity: severityFilter === "ALL" ? undefined : severityFilter,
        },
      }),
    refetchInterval: 10_000,
  });

  const ackOneMutation = useMutation({
    mutationFn: (id: string) =>
      apiRequest<{ ok: boolean }>(`/notifications/${encodeURIComponent(id)}/read`, {
        method: "POST",
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["notifications"] });
    },
  });

  const ackAllMutation = useMutation({
    mutationFn: () =>
      apiRequest<{ ok: boolean; marked_read: number }>("/notifications/read-all", {
        method: "POST",
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["notifications"] });
    },
  });

  const items = notificationsQuery.data ?? [];
  const unreadCount = items.filter((n) => !n.read).length;

  return (
    <div className="mx-auto flex max-w-[1400px] flex-col gap-5 p-4 lg:p-6">
      {/* Header */}
      <div className="flex flex-col gap-3 border-b border-[#25334a] pb-4 lg:flex-row lg:items-center lg:justify-between">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <Bell className="h-5 w-5 text-[#14b8a6]" />
            <h1 className="text-xl font-semibold tracking-tight text-[#e5edf8]">
              Notification Center
            </h1>
            <Badge variant={unreadCount > 0 ? "amber" : "outline"} className="font-mono-num">
              {unreadCount} Unread
            </Badge>
          </div>
          <p className="text-xs text-[#8fa1bb]">
            System alerts, risk vetoes, protection verification events, and operational notices.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <div className="flex items-center gap-2 text-xs text-[#8fa1bb]">
            <Switch checked={unreadOnly} onCheckedChange={setUnreadOnly} />
            <span>Unread only</span>
          </div>
          <Button
            variant="secondary"
            size="sm"
            disabled={unreadCount === 0 || ackAllMutation.isPending}
            onClick={() => ackAllMutation.mutate()}
          >
            <CheckCheck className="h-3.5 w-3.5" />
            Acknowledge All
          </Button>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => void notificationsQuery.refetch()}
          >
            <RefreshCw
              className={cn(
                "h-3.5 w-3.5",
                notificationsQuery.isFetching && "animate-spin"
              )}
            />
          </Button>
        </div>
      </div>

      {/* Severity Filter Chips */}
      <div className="flex flex-wrap items-center gap-2">
        {SEVERITY_FILTERS.map((sev) => {
          const active = severityFilter === sev;
          return (
            <button
              key={sev}
              type="button"
              onClick={() => setSeverityFilter(sev)}
              className={cn(
                "rounded-md border px-3 py-1.5 text-xs font-medium transition-colors",
                active
                  ? "border-[#14b8a6]/60 bg-[#14b8a6]/15 text-[#5eead4]"
                  : "border-[#25334a] bg-[#111827] text-[#8fa1bb] hover:bg-[#172133] hover:text-[#e5edf8]"
              )}
            >
              {sev}
            </button>
          );
        })}
      </div>

      {(notificationsQuery.isError || ackOneMutation.isError || ackAllMutation.isError) && (
        <Alert variant="danger" title="Notification action error">
          {errMsg(
            ackOneMutation.error ?? ackAllMutation.error ?? notificationsQuery.error
          )}
        </Alert>
      )}

      {/* List */}
      <Card>
        <CardContent className="p-4">
          {notificationsQuery.isLoading ? (
            <div className="space-y-2.5">
              {Array.from({ length: 4 }).map((_, idx) => (
                <Skeleton key={idx} className="h-20 w-full" />
              ))}
            </div>
          ) : items.length === 0 ? (
            <EmptyState
              icon={Bell}
              title="No notifications"
              description={
                severityFilter === "ALL" && !unreadOnly
                  ? "All clear. Critical alerts, risk vetoes, and operational notices will appear here."
                  : "No notifications match the current severity or unread filter."
              }
            />
          ) : (
            <div className="space-y-2.5">
              {items.map((item) => (
                <div
                  key={item.notification_id}
                  className={cn(
                    "flex flex-col gap-3 rounded-md border p-4 transition-colors sm:flex-row sm:items-start sm:justify-between",
                    item.read
                      ? "border-[#25334a]/70 bg-[#0b111c]/60 opacity-80"
                      : "border-[#25334a] bg-[#111827]"
                  )}
                >
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge variant={severityBadge(item.severity)}>
                        {item.severity}
                      </Badge>
                      <Badge variant="outline" className="text-[10px]">
                        {item.category}
                      </Badge>
                      <span className="text-sm font-semibold text-[#e5edf8]">
                        {item.title}
                      </span>
                      {item.read && (
                        <span className="inline-flex items-center gap-1 text-[10px] text-[#6ee7b7]">
                          <CheckCircle2 className="h-3 w-3" />
                          Acknowledged
                        </span>
                      )}
                    </div>
                    <p className="text-xs leading-relaxed text-[#8fa1bb]">
                      {item.message}
                    </p>
                    <div className="font-mono-num flex flex-wrap items-center gap-3 text-[10px] text-[#8fa1bb]/80">
                      <span>source:{item.source}</span>
                      <span>{formatUTC(item.created_at)}</span>
                    </div>
                  </div>
                  {!item.read && (
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={ackOneMutation.isPending}
                      onClick={() => ackOneMutation.mutate(item.notification_id)}
                      className="shrink-0"
                    >
                      <CheckCircle2 className="h-3.5 w-3.5" />
                      Acknowledge
                    </Button>
                  )}
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

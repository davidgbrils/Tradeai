"use client";

import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ChevronDown,
  ChevronRight,
  ClipboardCheck,
  Play,
  RefreshCw,
  Search,
  ShieldCheck,
} from "lucide-react";
import { api, apiRequest, ApiError } from "@/lib/api";
import type { QAReport } from "@/lib/types";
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
import { EmptyState } from "@/components/ui/empty-state";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

interface AuditLogRow {
  audit_id: string;
  actor: string;
  action: string;
  resource_type: string;
  resource_id: string | null;
  severity: string;
  outcome: string;
  details: Record<string, unknown>;
  ip_address: string | null;
  created_at: string | null;
}

function qaBadge(status: string): "emerald" | "amber" | "crimson" | "outline" {
  const s = status.toUpperCase();
  if (s === "PASS" || s === "OK" || s === "SUCCESS") return "emerald";
  if (s === "WARN" || s === "WARNING") return "amber";
  if (s === "FAIL" || s === "ERROR" || s === "DENIED") return "crimson";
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

export default function QAAuditPage() {
  const queryClient = useQueryClient();
  const [expandedReportId, setExpandedReportId] = React.useState<string | null>(null);
  const [auditFilter, setAuditFilter] = React.useState("");

  const reportsQuery = useQuery({
    queryKey: ["qa", "reports"],
    queryFn: () => api.qa.reports(25),
  });

  const auditQuery = useQuery({
    queryKey: ["qa", "audit-logs"],
    queryFn: () =>
      apiRequest<AuditLogRow[]>("/qa/audit-logs", { query: { limit: 150 } }),
  });

  const runQaMutation = useMutation({
    mutationFn: () => api.qa.run(),
    onSuccess: (report: QAReport) => {
      setExpandedReportId(report.report_id);
      void queryClient.invalidateQueries({ queryKey: ["qa"] });
    },
  });

  const reports = reportsQuery.data ?? [];
  const filteredAuditLogs = React.useMemo(() => {
    const q = auditFilter.trim().toLowerCase();
    const list = auditQuery.data ?? [];
    if (!q) return list;
    return list.filter(
      (row) =>
        row.actor.toLowerCase().includes(q) ||
        row.action.toLowerCase().includes(q) ||
        row.resource_type.toLowerCase().includes(q) ||
        (row.resource_id ?? "").toLowerCase().includes(q)
    );
  }, [auditQuery.data, auditFilter]);

  return (
    <div className="mx-auto flex max-w-[1600px] flex-col gap-5 p-4 lg:p-6">
      {/* Header */}
      <div className="flex flex-col gap-3 border-b border-[#25334a] pb-4 lg:flex-row lg:items-center lg:justify-between">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <ClipboardCheck className="h-5 w-5 text-[#14b8a6]" />
            <h1 className="text-xl font-semibold tracking-tight text-[#e5edf8]">
              QA & Audit Center
            </h1>
            <Badge variant="emerald">
              <ShieldCheck className="h-3 w-3" />
              Redacted Audit Trail
            </Badge>
          </div>
          <p className="text-xs text-[#8fa1bb]">
            Run E04 ARGUS runtime verification checks, review historical QA reports, and inspect secret-redacted audit logs.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <Button
            size="sm"
            onClick={() => runQaMutation.mutate()}
            disabled={runQaMutation.isPending}
          >
            <Play className="h-3.5 w-3.5" />
            {runQaMutation.isPending ? "Running Runtime QA..." : "Run Runtime QA"}
          </Button>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => {
              void reportsQuery.refetch();
              void auditQuery.refetch();
            }}
          >
            <RefreshCw
              className={cn(
                "h-3.5 w-3.5",
                (reportsQuery.isFetching || auditQuery.isFetching) && "animate-spin"
              )}
            />
          </Button>
        </div>
      </div>

      {runQaMutation.isError && (
        <Alert variant="danger" title="Runtime QA run failed">
          {errMsg(runQaMutation.error)}
        </Alert>
      )}
      {runQaMutation.isSuccess && (
        <Alert
          variant={
            runQaMutation.data.overall_status === "PASS"
              ? "success"
              : runQaMutation.data.overall_status === "WARN"
                ? "warning"
                : "danger"
          }
          title={`QA Run Complete: ${runQaMutation.data.overall_status}`}
        >
          Passed:{" "}
          <span className="font-mono-num">{runQaMutation.data.passed_count}</span> · Warn:{" "}
          <span className="font-mono-num">{runQaMutation.data.warn_count}</span> · Fail:{" "}
          <span className="font-mono-num">{runQaMutation.data.fail_count}</span>
        </Alert>
      )}

      <Tabs defaultValue="reports">
        <TabsList>
          <TabsTrigger value="reports">QA Reports ({reports.length})</TabsTrigger>
          <TabsTrigger value="audit">
            Audit Logs ({filteredAuditLogs.length})
          </TabsTrigger>
        </TabsList>

        <TabsContent value="reports">
          <Card>
            <CardContent className="p-4">
              {reportsQuery.isLoading ? (
                <div className="space-y-2">
                  <Skeleton className="h-16 w-full" />
                  <Skeleton className="h-16 w-full" />
                </div>
              ) : reportsQuery.isError ? (
                <Alert variant="danger" title="Failed to load QA reports">
                  {errMsg(reportsQuery.error)}
                </Alert>
              ) : reports.length === 0 ? (
                <EmptyState
                  icon={ClipboardCheck}
                  title="No QA reports generated yet"
                  description="Click Run Runtime QA to execute health, safety lock, and database verification checks."
                  action={
                    <Button size="sm" onClick={() => runQaMutation.mutate()}>
                      <Play className="h-3.5 w-3.5" />
                      Run Runtime QA
                    </Button>
                  }
                />
              ) : (
                <div className="space-y-2.5">
                  {reports.map((report) => {
                    const expanded = expandedReportId === report.report_id;
                    return (
                      <div
                        key={report.report_id}
                        className="rounded-md border border-[#25334a] bg-[#0b111c]"
                      >
                        <button
                          type="button"
                          onClick={() =>
                            setExpandedReportId(expanded ? null : report.report_id)
                          }
                          className="flex w-full flex-wrap items-center justify-between gap-2 px-4 py-3 text-left transition-colors hover:bg-[#172133]/60"
                        >
                          <div className="flex flex-wrap items-center gap-2">
                            {expanded ? (
                              <ChevronDown className="h-4 w-4 text-[#8fa1bb]" />
                            ) : (
                              <ChevronRight className="h-4 w-4 text-[#8fa1bb]" />
                            )}
                            <Badge variant={qaBadge(report.overall_status)}>
                              {report.overall_status}
                            </Badge>
                            <span className="font-mono-num text-xs font-semibold text-[#e5edf8]">
                              {report.report_id.slice(0, 14)}
                            </span>
                            <span className="text-xs text-[#8fa1bb]">
                              {report.summary}
                            </span>
                          </div>
                          <div className="font-mono-num flex items-center gap-3 text-[11px]">
                            <span className="text-[#6ee7b7]">
                              {report.passed_count} pass
                            </span>
                            <span className="text-[#fcd34d]">
                              {report.warn_count} warn
                            </span>
                            <span className="text-[#fca5a5]">
                              {report.fail_count} fail
                            </span>
                            <span className="text-[#8fa1bb]">
                              {formatUTC(report.generated_at_utc)}
                            </span>
                          </div>
                        </button>
                        {expanded && (
                          <div className="border-t border-[#25334a] p-3">
                            <Table>
                              <TableHeader>
                                <TableRow>
                                  <TableHead>Check</TableHead>
                                  <TableHead>Category</TableHead>
                                  <TableHead>Status</TableHead>
                                  <TableHead>Message</TableHead>
                                </TableRow>
                              </TableHeader>
                              <TableBody>
                                {report.checks.map((chk) => (
                                  <TableRow key={chk.check_id}>
                                    <TableCell className="font-mono-num font-medium text-[#e5edf8]">
                                      {chk.name}
                                    </TableCell>
                                    <TableCell className="text-[#8fa1bb]">
                                      {chk.category}
                                    </TableCell>
                                    <TableCell>
                                      <Badge variant={qaBadge(chk.status)}>
                                        {chk.status}
                                      </Badge>
                                    </TableCell>
                                    <TableCell className="text-[#8fa1bb]">
                                      {chk.message || "—"}
                                    </TableCell>
                                  </TableRow>
                                ))}
                              </TableBody>
                            </Table>
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="audit">
          <Card>
            <CardHeader className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
              <div>
                <CardTitle>Audit Logs (Redacted)</CardTitle>
                <CardDescription>
                  Immutable operator and runtime actions with secrets stripped server-side.
                </CardDescription>
              </div>
              <div className="relative w-64">
                <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-[#8fa1bb]" />
                <Input
                  value={auditFilter}
                  onChange={(e) => setAuditFilter(e.target.value)}
                  placeholder="Filter actor, action, resource..."
                  className="pl-8 text-xs"
                />
              </div>
            </CardHeader>
            <CardContent className="p-0">
              {auditQuery.isLoading ? (
                <div className="space-y-2 p-4">
                  <Skeleton className="h-10 w-full" />
                  <Skeleton className="h-10 w-full" />
                </div>
              ) : auditQuery.isError ? (
                <div className="p-4">
                  <Alert variant="danger" title="Failed to load audit logs">
                    {errMsg(auditQuery.error)}
                  </Alert>
                </div>
              ) : filteredAuditLogs.length === 0 ? (
                <div className="p-6">
                  <EmptyState
                    title="No audit log entries match"
                    description="Authenticated actions, config edits, QA runs, and backup operations are recorded here."
                  />
                </div>
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Time (UTC)</TableHead>
                      <TableHead>Actor</TableHead>
                      <TableHead>Action</TableHead>
                      <TableHead>Resource</TableHead>
                      <TableHead>Outcome</TableHead>
                      <TableHead>Details (Redacted)</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {filteredAuditLogs.map((row) => (
                      <TableRow key={row.audit_id}>
                        <TableCell className="font-mono-num whitespace-nowrap text-[#8fa1bb]">
                          {formatUTC(row.created_at)}
                        </TableCell>
                        <TableCell className="font-mono-num text-[#5eead4]">
                          {row.actor}
                        </TableCell>
                        <TableCell className="font-mono-num font-medium text-[#e5edf8]">
                          {row.action}
                        </TableCell>
                        <TableCell className="font-mono-num text-[#8fa1bb]">
                          {row.resource_type}
                          {row.resource_id ? `:${row.resource_id}` : ""}
                        </TableCell>
                        <TableCell>
                          <Badge variant={qaBadge(row.outcome)}>
                            {row.outcome}
                          </Badge>
                        </TableCell>
                        <TableCell className="font-mono-num max-w-sm truncate text-[11px] text-[#8fa1bb]">
                          {JSON.stringify(row.details ?? {})}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>
    </div>
  );
}

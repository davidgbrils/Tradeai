"use client";

import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  BookOpenText,
  Download,
  FileJson,
  KeyRound,
  Plus,
  RefreshCw,
  Search,
  ShieldCheck,
  ShieldX,
} from "lucide-react";
import { ApiError, apiRequest } from "@/lib/api";
import type { AccountMode, OrderSide } from "@/lib/types";
import { cn, formatDuration, formatPrice, formatUSD, formatUTC } from "@/lib/utils";
import { useSystemStore } from "@/store/systemStore";
import { Alert } from "@/components/ui/alert";
import { Badge, type BadgeVariant } from "@/components/ui/badge";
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
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

type JournalOutcome =
  | "WIN"
  | "LOSS"
  | "BREAKEVEN"
  | "REJECTED"
  | "NO_TRADE"
  | "OPEN";

interface JournalCosts {
  spread_cost_usd?: number;
  commission_usd?: number;
  swap_usd?: number;
  net_drag_usd?: number;
}

interface JournalRiskDecisionSummary {
  decision_id?: string | null;
  proposal_id?: string | null;
  approved?: boolean | null;
  approved_volume?: number | null;
  estimated_risk_usd?: number | null;
  estimated_risk_pct?: number | null;
  net_rr?: number | null;
  rejection_codes?: string[];
}

interface JournalMetadata {
  entry_rationale?: string;
  exit_rationale?: string;
  evidence_summary?: string;
  risk_decision?: JournalRiskDecisionSummary | null;
  execution_latency_ms?: number | null;
  slippage_points?: number | null;
  costs?: JournalCosts;
  gross_pnl_usd?: number | null;
  realized_pnl_usd?: number | null;
  actual_r_multiple?: number | null;
  planned_rr?: number | null;
  entry_price?: number | null;
  exit_price?: number | null;
  stop_loss?: number | null;
  take_profit?: number | null;
  volume?: number | null;
  broker_ticket?: string | null;
  extra?: Record<string, unknown>;
}

interface JournalEntryData {
  entry_id: string;
  position_id: string | null;
  proposal_id: string | null;
  strategy_id: string | null;
  symbol: string;
  account_mode: AccountMode;
  side: OrderSide | null;
  outcome: JournalOutcome;
  pnl_usd: number;
  r_multiple: number | null;
  summary: string;
  lessons_learned: string;
  tags: string[];
  metadata: JournalMetadata;
  created_at: string;
}

const OUTCOME_VARIANT: Record<JournalOutcome, BadgeVariant> = {
  WIN: "emerald",
  LOSS: "crimson",
  BREAKEVEN: "outline",
  OPEN: "blue",
  REJECTED: "amber",
  NO_TRADE: "default",
};

function errorMessage(err: unknown): string {
  if (err instanceof ApiError) return err.message;
  if (err instanceof Error) return err.message;
  return "Unexpected error";
}

function isAuthError(err: unknown): boolean {
  return err instanceof ApiError && err.status === 401;
}

function priceDigits(symbol: string): number {
  const s = symbol.toUpperCase();
  if (s.includes("JPY")) return 3;
  if (s.includes("XAU") || s.includes("XAG")) return 2;
  return 5;
}

export default function JournalPage() {
  const queryClient = useQueryClient();
  const apiToken = useSystemStore((s) => s.apiToken);
  const setApiToken = useSystemStore((s) => s.setApiToken);

  const [showTokenBar, setShowTokenBar] = React.useState(false);
  const [tokenDraft, setTokenDraft] = React.useState("");

  // Filters
  const [searchText, setSearchText] = React.useState("");
  const [outcomeFilter, setOutcomeFilter] = React.useState<string>("ALL");
  const [modeFilter, setModeFilter] = React.useState<string>("ALL");
  const [symbolFilter, setSymbolFilter] = React.useState<string>("ALL");
  const [strategyFilter, setStrategyFilter] = React.useState<string>("ALL");

  // Selection / Detail modal
  const [selectedEntry, setSelectedEntry] = React.useState<JournalEntryData | null>(null);

  // Create Note modal
  const [createOpen, setCreateOpen] = React.useState(false);
  const [noteSymbol, setNoteSymbol] = React.useState("EURUSD");
  const [noteOutcome, setNoteOutcome] = React.useState<JournalOutcome>("NO_TRADE");
  const [noteSide, setNoteSide] = React.useState<"" | OrderSide>("");
  const [noteStrategy, setNoteStrategy] = React.useState("");
  const [noteSummary, setNoteSummary] = React.useState("");
  const [noteLessons, setNoteLessons] = React.useState("");
  const [noteTags, setNoteTags] = React.useState("");
  const [createError, setCreateError] = React.useState<string | null>(null);
  const [pageNotice, setPageNotice] = React.useState<{
    variant: "success" | "danger";
    text: string;
  } | null>(null);

  const journalQuery = useQuery({
    queryKey: ["journal"],
    queryFn: () =>
      apiRequest<JournalEntryData[]>("/journal", { query: { limit: 250 } }),
    refetchInterval: 15_000,
  });

  const createMutation = useMutation({
    mutationFn: (payload: Record<string, unknown>) =>
      apiRequest<JournalEntryData>("/journal", {
        method: "POST",
        body: payload,
      }),
    onSuccess: (created) => {
      setCreateOpen(false);
      setNoteSummary("");
      setNoteLessons("");
      setNoteTags("");
      setCreateError(null);
      setPageNotice({
        variant: "success",
        text: `Journal entry ${created.entry_id} recorded by E03 SCRIBE.`,
      });
      void queryClient.invalidateQueries({ queryKey: ["journal"] });
    },
    onError: (err) => {
      if (isAuthError(err)) setShowTokenBar(true);
      setCreateError(
        isAuthError(err)
          ? "Authorization required (401): enter your operator API token above to create a journal entry."
          : errorMessage(err)
      );
    },
  });

  const entries = journalQuery.data ?? [];

  const symbolOptions = React.useMemo(
    () => Array.from(new Set(entries.map((e) => e.symbol))).sort(),
    [entries]
  );

  const strategyOptions = React.useMemo(
    () =>
      Array.from(
        new Set(entries.map((e) => e.strategy_id).filter((s): s is string => Boolean(s)))
      ).sort(),
    [entries]
  );

  const filteredEntries = React.useMemo(() => {
    const q = searchText.trim().toLowerCase();
    return entries.filter((entry) => {
      if (outcomeFilter !== "ALL" && entry.outcome !== outcomeFilter) return false;
      if (modeFilter !== "ALL" && entry.account_mode !== modeFilter) return false;
      if (symbolFilter !== "ALL" && entry.symbol !== symbolFilter) return false;
      if (strategyFilter !== "ALL" && (entry.strategy_id ?? "") !== strategyFilter) {
        return false;
      }
      if (!q) return true;
      const meta = entry.metadata ?? {};
      return (
        entry.entry_id.toLowerCase().includes(q) ||
        entry.symbol.toLowerCase().includes(q) ||
        entry.summary.toLowerCase().includes(q) ||
        (entry.strategy_id ?? "").toLowerCase().includes(q) ||
        (entry.proposal_id ?? "").toLowerCase().includes(q) ||
        (meta.entry_rationale ?? "").toLowerCase().includes(q) ||
        (meta.exit_rationale ?? "").toLowerCase().includes(q) ||
        (meta.evidence_summary ?? "").toLowerCase().includes(q) ||
        entry.lessons_learned.toLowerCase().includes(q) ||
        entry.tags.some((t) => t.toLowerCase().includes(q))
      );
    });
  }, [entries, outcomeFilter, modeFilter, symbolFilter, strategyFilter, searchText]);

  // Honest summary metrics from filtered entries
  const stats = React.useMemo(() => {
    const wins = filteredEntries.filter((e) => e.outcome === "WIN").length;
    const losses = filteredEntries.filter((e) => e.outcome === "LOSS").length;
    const be = filteredEntries.filter((e) => e.outcome === "BREAKEVEN").length;
    const rejected = filteredEntries.filter(
      (e) => e.outcome === "REJECTED" || e.outcome === "NO_TRADE"
    ).length;
    const totalPnl = filteredEntries.reduce((sum, e) => sum + (e.pnl_usd || 0), 0);
    const rVals = filteredEntries
      .map((e) => e.r_multiple ?? e.metadata?.actual_r_multiple)
      .filter((v): v is number => typeof v === "number" && Number.isFinite(v));
    const avgR = rVals.length > 0 ? rVals.reduce((a, b) => a + b, 0) / rVals.length : null;
    const latencies = filteredEntries
      .map((e) => e.metadata?.execution_latency_ms)
      .filter((v): v is number => typeof v === "number" && Number.isFinite(v));
    const avgLatency =
      latencies.length > 0
        ? latencies.reduce((a, b) => a + b, 0) / latencies.length
        : null;
    return { wins, losses, be, rejected, totalPnl, avgR, avgLatency };
  }, [filteredEntries]);

  const handleExportJson = () => {
    const payload = JSON.stringify(filteredEntries, null, 2);
    const blob = new Blob([payload], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `nexus_journal_${new Date().toISOString().slice(0, 10)}.json`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  };

  const handleCreateSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!noteSummary.trim()) {
      setCreateError("Summary is required.");
      return;
    }
    setCreateError(null);
    createMutation.mutate({
      symbol: noteSymbol.trim().toUpperCase() || "EURUSD",
      outcome: noteOutcome,
      side: noteSide || null,
      strategy_id: noteStrategy.trim() || null,
      summary: noteSummary.trim(),
      lessons_learned: noteLessons.trim(),
      tags: noteTags
        .split(",")
        .map((t) => t.trim())
        .filter(Boolean),
    });
  };

  const handleSaveToken = (e: React.FormEvent) => {
    e.preventDefault();
    setApiToken(tokenDraft.trim() || null);
    setTokenDraft("");
    setShowTokenBar(false);
  };

  const clearFilters = () => {
    setSearchText("");
    setOutcomeFilter("ALL");
    setModeFilter("ALL");
    setSymbolFilter("ALL");
    setStrategyFilter("ALL");
  };

  return (
    <div className="space-y-6 p-4 sm:p-6">
      {/* Header */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="text-lg font-semibold tracking-tight text-[#e5edf8]">
              Trading Journal — E03 SCRIBE
            </h2>
            <Badge variant="teal">AUDIT RECORD</Badge>
          </div>
          <p className="mt-1 text-xs text-[#8fa1bb]">
            Structured entry/exit rationale, evidence snapshots, deterministic risk verdicts, execution latency, slippage, costs, and realized R-multiples.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => setShowTokenBar((v) => !v)}
          >
            <KeyRound className="h-3.5 w-3.5" aria-hidden="true" />
            {apiToken ? "API Token Set" : "Set API Token"}
          </Button>
          <Button
            variant="outline"
            size="sm"
            disabled={filteredEntries.length === 0}
            onClick={handleExportJson}
          >
            <Download className="h-3.5 w-3.5" aria-hidden="true" />
            Export JSON ({filteredEntries.length})
          </Button>
          <Button
            variant="secondary"
            size="sm"
            onClick={() => void journalQuery.refetch()}
          >
            <RefreshCw
              className={cn("h-3.5 w-3.5", journalQuery.isFetching && "animate-spin")}
              aria-hidden="true"
            />
            Refresh
          </Button>
          <Button size="sm" onClick={() => setCreateOpen(true)}>
            <Plus className="h-3.5 w-3.5" aria-hidden="true" />
            New Note
          </Button>
        </div>
      </div>

      {/* Inline Token Bar */}
      {showTokenBar && (
        <Card className="border-[#14b8a6]/35 bg-[#0e1522]">
          <CardContent className="flex flex-col gap-3 p-4 sm:flex-row sm:items-center">
            <div className="min-w-0 flex-1 text-xs text-[#8fa1bb]">
              <span className="font-semibold text-[#e5edf8]">Operator Bearer Token</span> — required to log manual journal notes via{" "}
              <code className="font-mono-num text-[#e5edf8]">POST /api/v1/journal</code>.
            </div>
            <form onSubmit={handleSaveToken} className="flex items-center gap-2">
              <Input
                type="password"
                placeholder={apiToken ? "Replace saved token..." : "Enter NEXUS_API_TOKEN"}
                value={tokenDraft}
                onChange={(e) => setTokenDraft(e.target.value)}
                className="w-56 font-mono-num text-xs"
              />
              <Button type="submit" size="sm">Save</Button>
              {apiToken && (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => {
                    setApiToken(null);
                    setShowTokenBar(false);
                  }}
                >
                  Clear
                </Button>
              )}
            </form>
          </CardContent>
        </Card>
      )}

      {pageNotice && <Alert variant={pageNotice.variant}>{pageNotice.text}</Alert>}

      {/* Summary Strip */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <Card>
          <CardContent className="p-4">
            <div className="text-[11px] uppercase tracking-wider text-[#8fa1bb]">
              Matching Entries
            </div>
            {journalQuery.isLoading ? (
              <Skeleton className="mt-2 h-7 w-20" />
            ) : (
              <div className="mt-2 font-mono-num text-xl font-bold text-[#e5edf8]">
                {filteredEntries.length}
                <span className="ml-1.5 text-xs font-normal text-[#8fa1bb]">
                  / {entries.length} total
                </span>
              </div>
            )}
            <p className="mt-1 font-mono-num text-[11px] text-[#8fa1bb]">
              Rejected / No-Trade: {stats.rejected}
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="p-4">
            <div className="text-[11px] uppercase tracking-wider text-[#8fa1bb]">
              Outcomes (W / L / BE)
            </div>
            {journalQuery.isLoading ? (
              <Skeleton className="mt-2 h-7 w-28" />
            ) : (
              <div className="mt-2 font-mono-num text-xl font-bold">
                <span className="text-[#6ee7b7]">{stats.wins}</span>
                <span className="mx-1 text-[#25334a]">/</span>
                <span className="text-[#fca5a5]">{stats.losses}</span>
                <span className="mx-1 text-[#25334a]">/</span>
                <span className="text-[#8fa1bb]">{stats.be}</span>
              </div>
            )}
            <p className="mt-1 text-[11px] text-[#8fa1bb]">
              Derived from persisted journal outcomes
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="p-4">
            <div className="text-[11px] uppercase tracking-wider text-[#8fa1bb]">
              Realized PnL (Filtered)
            </div>
            {journalQuery.isLoading ? (
              <Skeleton className="mt-2 h-7 w-24" />
            ) : (
              <div
                className={cn(
                  "mt-2 font-mono-num text-xl font-bold",
                  filteredEntries.length === 0
                    ? "text-[#8fa1bb]"
                    : stats.totalPnl > 0
                      ? "text-[#6ee7b7]"
                      : stats.totalPnl < 0
                        ? "text-[#fca5a5]"
                        : "text-[#e5edf8]"
                )}
              >
                {filteredEntries.length === 0 ? "—" : formatUSD(stats.totalPnl, { signed: true })}
              </div>
            )}
            <p className="mt-1 text-[11px] text-[#8fa1bb]">
              Sum of logged entry realized PnL
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="p-4">
            <div className="text-[11px] uppercase tracking-wider text-[#8fa1bb]">
              Avg R-Multiple / Latency
            </div>
            {journalQuery.isLoading ? (
              <Skeleton className="mt-2 h-7 w-32" />
            ) : (
              <div className="mt-2 font-mono-num text-xl font-bold text-[#e5edf8]">
                {stats.avgR !== null ? `${stats.avgR >= 0 ? "+" : ""}${stats.avgR.toFixed(2)}R` : "—"}
                <span className="mx-1.5 text-[#25334a]">·</span>
                <span className="text-base text-[#8fa1bb]">
                  {stats.avgLatency !== null ? formatDuration(stats.avgLatency, "ms") : "—"}
                </span>
              </div>
            )}
            <p className="mt-1 text-[11px] text-[#8fa1bb]">
              Computed strictly from non-null records
            </p>
          </CardContent>
        </Card>
      </div>

      {/* Filters + Entries Table */}
      <Card>
        <CardHeader className="space-y-3">
          <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <CardTitle>Journal Ledger</CardTitle>
              <CardDescription>
                Click any entry to inspect rationale, evidence summary, risk gate output, costs, and raw JSON.
              </CardDescription>
            </div>
            {(searchText ||
              outcomeFilter !== "ALL" ||
              modeFilter !== "ALL" ||
              symbolFilter !== "ALL" ||
              strategyFilter !== "ALL") && (
              <Button variant="ghost" size="sm" onClick={clearFilters}>
                Clear Filters
              </Button>
            )}
          </div>

          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-5">
            <div className="relative lg:col-span-2">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[#8fa1bb]" />
              <Input
                value={searchText}
                onChange={(e) => setSearchText(e.target.value)}
                placeholder="Search rationale, evidence, tag, ID..."
                className="h-8 pl-8 text-xs"
              />
            </div>
            <Select
              value={outcomeFilter}
              onChange={(e) => setOutcomeFilter(e.target.value)}
              className="h-8 text-xs"
            >
              <option value="ALL">All Outcomes</option>
              <option value="WIN">WIN</option>
              <option value="LOSS">LOSS</option>
              <option value="BREAKEVEN">BREAKEVEN</option>
              <option value="OPEN">OPEN</option>
              <option value="REJECTED">REJECTED</option>
              <option value="NO_TRADE">NO_TRADE</option>
            </Select>
            <Select
              value={modeFilter}
              onChange={(e) => setModeFilter(e.target.value)}
              className="h-8 text-xs"
            >
              <option value="ALL">All Modes</option>
              <option value="BACKTEST">BACKTEST</option>
              <option value="DEMO">DEMO</option>
              <option value="CENT">CENT</option>
              <option value="STANDARD">STANDARD</option>
            </Select>
            <div className="flex gap-2">
              <Select
                value={symbolFilter}
                onChange={(e) => setSymbolFilter(e.target.value)}
                className="h-8 text-xs"
              >
                <option value="ALL">All Symbols</option>
                {symbolOptions.map((s) => (
                  <option key={s} value={s}>
                    {s}
                  </option>
                ))}
              </Select>
              {strategyOptions.length > 0 && (
                <Select
                  value={strategyFilter}
                  onChange={(e) => setStrategyFilter(e.target.value)}
                  className="h-8 text-xs"
                >
                  <option value="ALL">All Strat.</option>
                  {strategyOptions.map((s) => (
                    <option key={s} value={s}>
                      {s}
                    </option>
                  ))}
                </Select>
              )}
            </div>
          </div>
        </CardHeader>

        <CardContent className="p-0">
          {journalQuery.isLoading ? (
            <div className="space-y-2 p-5">
              {Array.from({ length: 4 }).map((_, i) => (
                <Skeleton key={i} className="h-12 w-full" />
              ))}
            </div>
          ) : journalQuery.isError ? (
            <div className="p-5">
              <Alert variant="danger" title="Failed to load journal entries">
                {errorMessage(journalQuery.error)}
              </Alert>
            </div>
          ) : filteredEntries.length === 0 ? (
            <div className="p-5">
              <EmptyState
                icon={BookOpenText}
                title="No journal entries logged"
                description={
                  entries.length === 0
                    ? "E03 SCRIBE will record executed entries, closed outcomes, rejected proposals, and manual operator notes here."
                    : "No journal records match your active filter criteria."
                }
                action={
                  entries.length === 0 ? (
                    <Button size="sm" onClick={() => setCreateOpen(true)}>
                      <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                      Log First Note
                    </Button>
                  ) : (
                    <Button variant="outline" size="sm" onClick={clearFilters}>
                      Reset Filters
                    </Button>
                  )
                }
              />
            </div>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Timestamp (UTC)</TableHead>
                  <TableHead>Outcome</TableHead>
                  <TableHead>Mode</TableHead>
                  <TableHead>Symbol / Side</TableHead>
                  <TableHead>Strategy</TableHead>
                  <TableHead className="text-right">PnL</TableHead>
                  <TableHead className="text-right">R-Mult</TableHead>
                  <TableHead className="text-right">Latency</TableHead>
                  <TableHead className="text-right">Slippage</TableHead>
                  <TableHead className="text-right">Costs</TableHead>
                  <TableHead>Summary / Rationale</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {filteredEntries.map((entry) => {
                  const meta = entry.metadata ?? {};
                  const costs = meta.costs ?? {};
                  const rMult = entry.r_multiple ?? meta.actual_r_multiple ?? null;
                  const netDrag =
                    typeof costs.net_drag_usd === "number" ? costs.net_drag_usd : null;

                  return (
                    <TableRow
                      key={entry.entry_id}
                      className="cursor-pointer"
                      onClick={() => setSelectedEntry(entry)}
                    >
                      <TableCell className="font-mono-num whitespace-nowrap text-[#8fa1bb]">
                        <div>{formatUTC(entry.created_at)}</div>
                        <div className="text-[10px]">{entry.entry_id}</div>
                      </TableCell>
                      <TableCell>
                        <Badge variant={OUTCOME_VARIANT[entry.outcome] ?? "default"}>
                          {entry.outcome}
                        </Badge>
                      </TableCell>
                      <TableCell>
                        <Badge variant="outline">{entry.account_mode}</Badge>
                      </TableCell>
                      <TableCell className="whitespace-nowrap">
                        <span className="font-mono-num font-semibold text-[#e5edf8]">
                          {entry.symbol}
                        </span>
                        {entry.side && (
                          <Badge
                            variant={entry.side === "BUY" ? "emerald" : "crimson"}
                            className="ml-1.5 text-[10px]"
                          >
                            {entry.side}
                          </Badge>
                        )}
                      </TableCell>
                      <TableCell className="font-mono-num text-[#8fa1bb]">
                        {entry.strategy_id ?? "—"}
                      </TableCell>
                      <TableCell
                        className={cn(
                          "font-mono-num text-right font-semibold",
                          entry.pnl_usd > 0
                            ? "text-[#6ee7b7]"
                            : entry.pnl_usd < 0
                              ? "text-[#fca5a5]"
                              : "text-[#e5edf8]"
                        )}
                      >
                        {formatUSD(entry.pnl_usd, { signed: true })}
                      </TableCell>
                      <TableCell className="font-mono-num text-right">
                        {rMult !== null
                          ? `${rMult >= 0 ? "+" : ""}${rMult.toFixed(2)}R`
                          : "—"}
                      </TableCell>
                      <TableCell className="font-mono-num text-right text-[#8fa1bb]">
                        {meta.execution_latency_ms !== null &&
                        meta.execution_latency_ms !== undefined
                          ? formatDuration(meta.execution_latency_ms, "ms")
                          : "—"}
                      </TableCell>
                      <TableCell className="font-mono-num text-right text-[#8fa1bb]">
                        {meta.slippage_points !== null &&
                        meta.slippage_points !== undefined
                          ? `${meta.slippage_points.toFixed(1)} pts`
                          : "—"}
                      </TableCell>
                      <TableCell className="font-mono-num text-right text-[#8fa1bb]">
                        {netDrag !== null ? formatUSD(netDrag, { decimals: 3 }) : "—"}
                      </TableCell>
                      <TableCell className="max-w-xs">
                        <div className="truncate text-[#e5edf8]" title={entry.summary}>
                          {entry.summary}
                        </div>
                        {meta.evidence_summary && (
                          <div
                            className="truncate text-[10px] text-[#8fa1bb]"
                            title={meta.evidence_summary}
                          >
                            {meta.evidence_summary}
                          </div>
                        )}
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>

      {/* Detail Dialog */}
      <Dialog
        open={selectedEntry !== null}
        onOpenChange={(open) => !open && setSelectedEntry(null)}
      >
        <DialogContent onClose={() => setSelectedEntry(null)} className="max-w-3xl">
          {selectedEntry && (
            <>
              <DialogHeader>
                <DialogTitle className="flex flex-wrap items-center gap-2">
                  <span className="font-mono-num">{selectedEntry.entry_id}</span>
                  <Badge variant={OUTCOME_VARIANT[selectedEntry.outcome] ?? "default"}>
                    {selectedEntry.outcome}
                  </Badge>
                  <Badge variant="outline">{selectedEntry.account_mode}</Badge>
                  <span className="font-mono-num text-sm text-[#8fa1bb]">
                    {selectedEntry.symbol}
                    {selectedEntry.side ? ` · ${selectedEntry.side}` : ""}
                  </span>
                </DialogTitle>
                <DialogDescription className="font-mono-num">
                  {formatUTC(selectedEntry.created_at)} · Strategy:{" "}
                  {selectedEntry.strategy_id ?? "—"} · Proposal:{" "}
                  {selectedEntry.proposal_id ?? "—"} · Position:{" "}
                  {selectedEntry.position_id ?? "—"}
                </DialogDescription>
              </DialogHeader>

              <DialogBody className="space-y-4">
                <div className="rounded-md border border-[#25334a] bg-[#0e1522] p-3 text-xs leading-relaxed text-[#e5edf8]">
                  <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-[#8fa1bb]">
                    Summary
                  </div>
                  {selectedEntry.summary}
                </div>

                {/* Rationale & Evidence */}
                <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                  <div className="rounded-md border border-[#25334a] bg-[#0b111c] p-3 text-xs">
                    <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-[#8fa1bb]">
                      Entry Rationale
                    </div>
                    <p className="leading-relaxed text-[#e5edf8]">
                      {selectedEntry.metadata?.entry_rationale || "—"}
                    </p>
                  </div>
                  <div className="rounded-md border border-[#25334a] bg-[#0b111c] p-3 text-xs">
                    <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-[#8fa1bb]">
                      Exit Rationale
                    </div>
                    <p className="leading-relaxed text-[#e5edf8]">
                      {selectedEntry.metadata?.exit_rationale || "—"}
                    </p>
                  </div>
                </div>

                <div className="rounded-md border border-[#25334a] bg-[#0b111c] p-3 text-xs">
                  <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-[#8fa1bb]">
                    Evidence Summary
                  </div>
                  <p className="leading-relaxed text-[#e5edf8]">
                    {selectedEntry.metadata?.evidence_summary || "No evidence attached."}
                  </p>
                </div>

                {/* Execution & Costs */}
                <div className="grid grid-cols-2 gap-2 font-mono-num text-[11px] sm:grid-cols-4">
                  <div className="rounded border border-[#25334a] bg-[#0e1522] px-2.5 py-2">
                    <div className="text-[#8fa1bb]">Entry / Exit</div>
                    <div className="mt-0.5 text-[#e5edf8]">
                      {selectedEntry.metadata?.entry_price
                        ? formatPrice(
                            selectedEntry.metadata.entry_price,
                            priceDigits(selectedEntry.symbol)
                          )
                        : "—"}{" "}
                      /{" "}
                      {selectedEntry.metadata?.exit_price
                        ? formatPrice(
                            selectedEntry.metadata.exit_price,
                            priceDigits(selectedEntry.symbol)
                          )
                        : "—"}
                    </div>
                  </div>
                  <div className="rounded border border-[#25334a] bg-[#0e1522] px-2.5 py-2">
                    <div className="text-[#8fa1bb]">SL / TP</div>
                    <div className="mt-0.5 text-[#e5edf8]">
                      {selectedEntry.metadata?.stop_loss
                        ? formatPrice(
                            selectedEntry.metadata.stop_loss,
                            priceDigits(selectedEntry.symbol)
                          )
                        : "—"}{" "}
                      /{" "}
                      {selectedEntry.metadata?.take_profit
                        ? formatPrice(
                            selectedEntry.metadata.take_profit,
                            priceDigits(selectedEntry.symbol)
                          )
                        : "—"}
                    </div>
                  </div>
                  <div className="rounded border border-[#25334a] bg-[#0e1522] px-2.5 py-2">
                    <div className="text-[#8fa1bb]">Latency / Slippage</div>
                    <div className="mt-0.5 text-[#e5edf8]">
                      {selectedEntry.metadata?.execution_latency_ms !== null &&
                      selectedEntry.metadata?.execution_latency_ms !== undefined
                        ? formatDuration(selectedEntry.metadata.execution_latency_ms, "ms")
                        : "—"}{" "}
                      /{" "}
                      {selectedEntry.metadata?.slippage_points !== null &&
                      selectedEntry.metadata?.slippage_points !== undefined
                        ? `${selectedEntry.metadata.slippage_points.toFixed(1)} pts`
                        : "—"}
                    </div>
                  </div>
                  <div className="rounded border border-[#25334a] bg-[#0e1522] px-2.5 py-2">
                    <div className="text-[#8fa1bb]">PnL / R-Multiple</div>
                    <div className="mt-0.5 text-[#e5edf8]">
                      {formatUSD(selectedEntry.pnl_usd, { signed: true })} /{" "}
                      {selectedEntry.r_multiple !== null
                        ? `${selectedEntry.r_multiple >= 0 ? "+" : ""}${selectedEntry.r_multiple.toFixed(2)}R`
                        : "—"}
                    </div>
                  </div>
                  <div className="rounded border border-[#25334a] bg-[#0e1522] px-2.5 py-2">
                    <div className="text-[#8fa1bb]">Spread Cost</div>
                    <div className="mt-0.5 text-[#e5edf8]">
                      {formatUSD(selectedEntry.metadata?.costs?.spread_cost_usd ?? 0, {
                        decimals: 4,
                      })}
                    </div>
                  </div>
                  <div className="rounded border border-[#25334a] bg-[#0e1522] px-2.5 py-2">
                    <div className="text-[#8fa1bb]">Commission</div>
                    <div className="mt-0.5 text-[#e5edf8]">
                      {formatUSD(selectedEntry.metadata?.costs?.commission_usd ?? 0, {
                        decimals: 4,
                      })}
                    </div>
                  </div>
                  <div className="rounded border border-[#25334a] bg-[#0e1522] px-2.5 py-2">
                    <div className="text-[#8fa1bb]">Swap</div>
                    <div className="mt-0.5 text-[#e5edf8]">
                      {formatUSD(selectedEntry.metadata?.costs?.swap_usd ?? 0, {
                        signed: true,
                        decimals: 4,
                      })}
                    </div>
                  </div>
                  <div className="rounded border border-[#25334a] bg-[#0e1522] px-2.5 py-2">
                    <div className="text-[#8fa1bb]">Net Cost Drag</div>
                    <div className="mt-0.5 text-[#e5edf8]">
                      {formatUSD(selectedEntry.metadata?.costs?.net_drag_usd ?? 0, {
                        decimals: 4,
                      })}
                    </div>
                  </div>
                </div>

                {/* Risk Decision */}
                {selectedEntry.metadata?.risk_decision && (
                  <div className="rounded-md border border-[#25334a] bg-[#0e1522] p-3 text-xs">
                    <div className="mb-2 flex items-center gap-2">
                      {selectedEntry.metadata.risk_decision.approved ? (
                        <ShieldCheck className="h-4 w-4 text-[#10b981]" />
                      ) : (
                        <ShieldX className="h-4 w-4 text-[#ef4444]" />
                      )}
                      <span className="font-semibold text-[#e5edf8]">
                        C01 AEGIS Risk Decision
                      </span>
                      <Badge
                        variant={
                          selectedEntry.metadata.risk_decision.approved
                            ? "emerald"
                            : "crimson"
                        }
                      >
                        {selectedEntry.metadata.risk_decision.approved
                          ? "APPROVED"
                          : "REJECTED"}
                      </Badge>
                    </div>
                    <div className="flex flex-wrap gap-4 font-mono-num text-[11px] text-[#8fa1bb]">
                      <span>
                        ID: {selectedEntry.metadata.risk_decision.decision_id ?? "—"}
                      </span>
                      <span>
                        Vol: {selectedEntry.metadata.risk_decision.approved_volume ?? "—"}
                      </span>
                      <span>
                        Est. Risk:{" "}
                        {formatUSD(selectedEntry.metadata.risk_decision.estimated_risk_usd)} (
                        {selectedEntry.metadata.risk_decision.estimated_risk_pct ?? "—"}%)
                      </span>
                      <span>
                        Net RR: {selectedEntry.metadata.risk_decision.net_rr ?? "—"}
                      </span>
                    </div>
                    {(selectedEntry.metadata.risk_decision.rejection_codes ?? []).length > 0 && (
                      <div className="mt-2 flex flex-wrap gap-1">
                        {selectedEntry.metadata.risk_decision.rejection_codes?.map((code) => (
                          <Badge key={code} variant="crimson" className="font-mono-num text-[10px]">
                            {code}
                          </Badge>
                        ))}
                      </div>
                    )}
                  </div>
                )}

                {selectedEntry.lessons_learned && (
                  <div className="rounded-md border border-[#14b8a6]/30 bg-[#14b8a6]/5 p-3 text-xs">
                    <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-[#5eead4]">
                      Lessons Learned
                    </div>
                    <p className="leading-relaxed text-[#e5edf8]">
                      {selectedEntry.lessons_learned}
                    </p>
                  </div>
                )}

                {selectedEntry.tags.length > 0 && (
                  <div className="flex flex-wrap gap-1.5">
                    {selectedEntry.tags.map((tag) => (
                      <Badge key={tag} variant="outline" className="font-mono-num text-[10px]">
                        #{tag}
                      </Badge>
                    ))}
                  </div>
                )}

                <details className="rounded-md border border-[#25334a] bg-[#0b111c] p-3">
                  <summary className="flex cursor-pointer items-center gap-1.5 text-xs font-medium text-[#8fa1bb]">
                    <FileJson className="h-3.5 w-3.5" aria-hidden="true" />
                    Inspect Raw JSON Payload
                  </summary>
                  <pre className="mt-2 max-h-56 overflow-auto font-mono-num text-[11px] leading-relaxed text-[#8fa1bb]">
                    {JSON.stringify(selectedEntry, null, 2)}
                  </pre>
                </details>
              </DialogBody>
              <DialogFooter>
                <Button variant="secondary" size="sm" onClick={() => setSelectedEntry(null)}>
                  Close
                </Button>
              </DialogFooter>
            </>
          )}
        </DialogContent>
      </Dialog>

      {/* Create Manual Journal Note Dialog */}
      <Dialog open={createOpen} onOpenChange={setCreateOpen}>
        <DialogContent onClose={() => setCreateOpen(false)} className="max-w-lg">
          <DialogHeader>
            <DialogTitle>Log Journal Note — E03 SCRIBE</DialogTitle>
            <DialogDescription>
              Persists an operator observation to <code className="font-mono-num">POST /api/v1/journal</code>.
            </DialogDescription>
          </DialogHeader>
          <form onSubmit={handleCreateSubmit}>
            <DialogBody className="space-y-3">
              {createError && <Alert variant="danger">{createError}</Alert>}
              <div className="grid grid-cols-2 gap-3">
                <label className="space-y-1 text-xs">
                  <span className="text-[#8fa1bb]">Symbol</span>
                  <Input
                    className="font-mono-num uppercase"
                    value={noteSymbol}
                    onChange={(e) => setNoteSymbol(e.target.value)}
                  />
                </label>
                <label className="space-y-1 text-xs">
                  <span className="text-[#8fa1bb]">Outcome</span>
                  <Select
                    value={noteOutcome}
                    onChange={(e) => setNoteOutcome(e.target.value as JournalOutcome)}
                  >
                    <option value="NO_TRADE">NO_TRADE</option>
                    <option value="REJECTED">REJECTED</option>
                    <option value="OPEN">OPEN</option>
                    <option value="WIN">WIN</option>
                    <option value="LOSS">LOSS</option>
                    <option value="BREAKEVEN">BREAKEVEN</option>
                  </Select>
                </label>
                <label className="space-y-1 text-xs">
                  <span className="text-[#8fa1bb]">Side (optional)</span>
                  <Select
                    value={noteSide}
                    onChange={(e) => setNoteSide(e.target.value as "" | OrderSide)}
                  >
                    <option value="">None</option>
                    <option value="BUY">BUY</option>
                    <option value="SELL">SELL</option>
                  </Select>
                </label>
                <label className="space-y-1 text-xs">
                  <span className="text-[#8fa1bb]">Strategy ID (optional)</span>
                  <Input
                    value={noteStrategy}
                    onChange={(e) => setNoteStrategy(e.target.value)}
                    placeholder="e.g. ema_pullback"
                  />
                </label>
              </div>
              <label className="block space-y-1 text-xs">
                <span className="text-[#8fa1bb]">Summary *</span>
                <textarea
                  rows={3}
                  required
                  value={noteSummary}
                  onChange={(e) => setNoteSummary(e.target.value)}
                  placeholder="Describe trade thesis, market structure context, or why NO_TRADE was chosen..."
                  className="w-full rounded-md border border-[#25334a] bg-[#0b111c] px-3 py-2 text-xs text-[#e5edf8] placeholder:text-[#8fa1bb]/60 focus-visible:outline-none focus-visible:border-[#14b8a6]"
                />
              </label>
              <label className="block space-y-1 text-xs">
                <span className="text-[#8fa1bb]">Lessons Learned</span>
                <textarea
                  rows={2}
                  value={noteLessons}
                  onChange={(e) => setNoteLessons(e.target.value)}
                  placeholder="Post-trade takeaway or execution improvement..."
                  className="w-full rounded-md border border-[#25334a] bg-[#0b111c] px-3 py-2 text-xs text-[#e5edf8] placeholder:text-[#8fa1bb]/60 focus-visible:outline-none focus-visible:border-[#14b8a6]"
                />
              </label>
              <label className="block space-y-1 text-xs">
                <span className="text-[#8fa1bb]">Tags (comma-separated)</span>
                <Input
                  value={noteTags}
                  onChange={(e) => setNoteTags(e.target.value)}
                  placeholder="london, spread_filter, review"
                />
              </label>
            </DialogBody>
            <DialogFooter>
              <Button type="button" variant="ghost" onClick={() => setCreateOpen(false)}>
                Cancel
              </Button>
              <Button type="submit" disabled={createMutation.isPending}>
                {createMutation.isPending ? "Saving..." : "Save Entry"}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}

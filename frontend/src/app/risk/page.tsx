"use client";

import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Calculator,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  KeyRound,
  Lock,
  Pencil,
  RefreshCw,
  Save,
  Search,
  ShieldAlert,
  ShieldCheck,
  ShieldOff,
  X,
  XCircle,
} from "lucide-react";
import { ApiError, apiRequest } from "@/lib/api";
import type { OrderSide, RiskDecision, SymbolSpec } from "@/lib/types";
import { cn, formatPct, formatPrice, formatUSD, formatUTC } from "@/lib/utils";
import { useSystemStore } from "@/store/systemStore";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { Input } from "@/components/ui/input";
import { Progress } from "@/components/ui/progress";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

interface RiskProfileData {
  profile_id: string;
  name: string;
  risk_per_trade_pct: number;
  hard_limit_pct: number;
  daily_loss_halt_pct: number;
  weekly_loss_halt_pct: number;
  max_drawdown_halt_pct: number;
  max_simultaneous_positions: number;
  max_new_trades_per_day: number;
  max_spread_points: number;
  min_net_rr: number;
  max_slippage_points: number;
  news_blackout_enabled: boolean;
  require_stop_loss: boolean;
  require_take_profit: boolean;
  allowed_symbols: string[];
}

interface ExecutionControlsSnapshot {
  entries_paused: boolean;
  entries_paused_reason: string;
  service_stopped: boolean;
  emergency_stop_active: boolean;
  monitoring_active: boolean;
  stopped_strategies: Record<string, string>;
}

interface RiskStatusData {
  agent_id: string;
  kill_switch_active: boolean;
  account_mode: string;
  account_equity_usd: number;
  open_positions_count: number;
  cent_locked: boolean;
  standard_locked: boolean;
  profile: RiskProfileData;
  execution_controls: ExecutionControlsSnapshot;
}

interface PositionSizeResultData {
  approved: boolean;
  action: string;
  volume: number;
  actual_risk_usd: number;
  risk_budget_usd: number;
  estimated_cost_usd: number;
  risk_pct_actual: number;
  reason: string;
  details: {
    symbol?: string;
    side?: string;
    currency_denomination?: string;
    calc_source?: string;
    stop_distance_price?: number;
    stop_distance_points?: number;
    spread_points?: number;
    slippage_points?: number;
    commission_per_lot_usd?: number;
    gross_loss_per_lot_usd?: number;
    cost_per_lot_usd?: number;
    total_loss_per_lot_usd?: number;
    volume_min?: number;
    volume_max?: number;
    volume_step?: number;
    volume_min_risk_usd?: number;
    volume_min_risk_pct?: number;
    hard_limit_pct?: number | null;
    hard_limit_usd?: number;
    sl_narrowed?: boolean;
    raw_volume?: number;
    estimated_margin_usd?: number;
    volume_capped_to_max?: boolean;
  };
}

const DEFAULT_PAIR_PRESETS: Record<string, { entry: string; slBuy: string; slSell: string }> = {
  EURUSD: { entry: "1.08500", slBuy: "1.08300", slSell: "1.08700" },
  GBPUSD: { entry: "1.26500", slBuy: "1.26250", slSell: "1.26750" },
  USDJPY: { entry: "152.500", slBuy: "152.100", slSell: "152.900" },
  XAUUSD: { entry: "2650.00", slBuy: "2640.00", slSell: "2660.00" },
};

const LOCKED_TECHNIQUES = [
  {
    name: "Martingale Sizing",
    code: "ANTI_MARTINGALE",
    detail: "Increasing lot size after losses is permanently prohibited in C01 AEGIS.",
  },
  {
    name: "Averaging Down",
    code: "NO_AVG_DOWN",
    detail: "Adding to losing positions is blocked across all execution modes.",
  },
  {
    name: "Grid Averaging",
    code: "NO_GRID",
    detail: "Unhedged grid layering violates single-risk-unit micro-capital preservation.",
  },
  {
    name: "Stop-Loss Widening",
    code: "NO_SL_WIDENING",
    detail: "SL may only be preserved or tightened; widening risk beyond plan is rejected.",
  },
] as const;

function errorMessage(err: unknown): string {
  if (err instanceof ApiError) return err.message;
  if (err instanceof Error) return err.message;
  return "Unexpected error";
}

function isAuthError(err: unknown): boolean {
  return err instanceof ApiError && (err.status === 401 || err.status === 403);
}

export default function RiskManagementPage() {
  const queryClient = useQueryClient();
  const apiToken = useSystemStore((s) => s.apiToken);
  const setApiToken = useSystemStore((s) => s.setApiToken);

  const [showTokenBar, setShowTokenBar] = React.useState(false);
  const [tokenDraft, setTokenDraft] = React.useState("");

  // Profile editor state
  const [editingProfile, setEditingProfile] = React.useState(false);
  const [draft, setDraft] = React.useState<RiskProfileData | null>(null);
  const [allowedSymbolsDraft, setAllowedSymbolsDraft] = React.useState("");
  const [profileNotice, setProfileNotice] = React.useState<{
    variant: "success" | "danger";
    text: string;
  } | null>(null);

  // Position Size Calculator state (defaults to $15.0 EURUSD per spec)
  const [calcSymbol, setCalcSymbol] = React.useState("EURUSD");
  const [calcSide, setCalcSide] = React.useState<OrderSide>("BUY");
  const [calcEquity, setCalcEquity] = React.useState("15.0");
  const [calcEntry, setCalcEntry] = React.useState(DEFAULT_PAIR_PRESETS.EURUSD?.entry ?? "1.08500");
  const [calcSl, setCalcSl] = React.useState(DEFAULT_PAIR_PRESETS.EURUSD?.slBuy ?? "1.08300");
  const [calcRiskPct, setCalcRiskPct] = React.useState("0.5");
  const [calcError, setCalcError] = React.useState<string | null>(null);
  const [calcResult, setCalcResult] = React.useState<PositionSizeResultData | null>(null);

  // Decisions table state
  const [decisionFilter, setDecisionFilter] = React.useState<"ALL" | "APPROVED" | "REJECTED">("ALL");
  const [decisionQuery, setDecisionQuery] = React.useState("");
  const [expandedDecisionId, setExpandedDecisionId] = React.useState<string | null>(null);

  const riskStatusQuery = useQuery({
    queryKey: ["risk", "status"],
    queryFn: () => apiRequest<RiskStatusData>("/risk/status"),
    refetchInterval: 10_000,
  });

  const riskProfileQuery = useQuery({
    queryKey: ["risk", "profile"],
    queryFn: () => apiRequest<RiskProfileData>("/risk/profile"),
  });

  const decisionsQuery = useQuery({
    queryKey: ["risk", "decisions"],
    queryFn: () => apiRequest<RiskDecision[]>("/risk/decisions", { query: { limit: 100 } }),
    refetchInterval: 10_000,
  });

  const symbolsQuery = useQuery({
    queryKey: ["market", "symbols"],
    queryFn: () => apiRequest<SymbolSpec[]>("/market/symbols"),
    staleTime: 60_000,
  });

  const profile = riskProfileQuery.data ?? riskStatusQuery.data?.profile ?? null;
  const status = riskStatusQuery.data ?? null;

  React.useEffect(() => {
    if (profile && !editingProfile) {
      setDraft(profile);
      setAllowedSymbolsDraft((profile.allowed_symbols ?? []).join(", "));
    }
  }, [profile, editingProfile]);

  React.useEffect(() => {
    if (profile && calcRiskPct === "0.5" && profile.risk_per_trade_pct !== 0.5) {
      setCalcRiskPct(String(profile.risk_per_trade_pct));
    }
  }, [profile, calcRiskPct]);

  const symbolOptions = React.useMemo(() => {
    if (symbolsQuery.data && symbolsQuery.data.length > 0) {
      return symbolsQuery.data.map((s) => s.symbol);
    }
    if (profile?.allowed_symbols && profile.allowed_symbols.length > 0) {
      return profile.allowed_symbols;
    }
    return ["EURUSD", "GBPUSD", "USDJPY", "XAUUSD"];
  }, [symbolsQuery.data, profile]);

  const selectedSymbolSpec = React.useMemo(
    () => symbolsQuery.data?.find((s) => s.symbol === calcSymbol) ?? null,
    [symbolsQuery.data, calcSymbol]
  );

  const handleSymbolChange = (nextSymbol: string) => {
    setCalcSymbol(nextSymbol);
    const preset = DEFAULT_PAIR_PRESETS[nextSymbol];
    if (preset) {
      setCalcEntry(preset.entry);
      setCalcSl(calcSide === "BUY" ? preset.slBuy : preset.slSell);
    }
    setCalcResult(null);
    setCalcError(null);
  };

  const handleSideChange = (nextSide: OrderSide) => {
    setCalcSide(nextSide);
    const preset = DEFAULT_PAIR_PRESETS[calcSymbol];
    if (preset && calcEntry === preset.entry) {
      setCalcSl(nextSide === "BUY" ? preset.slBuy : preset.slSell);
    }
    setCalcResult(null);
    setCalcError(null);
  };

  const updateProfileMutation = useMutation({
    mutationFn: (payload: RiskProfileData) =>
      apiRequest<RiskProfileData>("/risk/profile", {
        method: "PATCH",
        body: payload,
      }),
    onSuccess: (updated) => {
      queryClient.setQueryData(["risk", "profile"], updated);
      void queryClient.invalidateQueries({ queryKey: ["risk", "status"] });
      setEditingProfile(false);
      setProfileNotice({
        variant: "success",
        text: `RiskProfile "${updated.name}" saved and applied to C01 AEGIS.`,
      });
    },
    onError: (err) => {
      if (isAuthError(err)) setShowTokenBar(true);
      setProfileNotice({
        variant: "danger",
        text: isAuthError(err)
          ? `Authorization required (${err instanceof ApiError ? err.status : 401}): enter a valid operator API token below to modify RiskProfile.`
          : errorMessage(err),
      });
    },
  });

  const calculateSizeMutation = useMutation({
    mutationFn: (payload: {
      symbol: string;
      side: OrderSide;
      equity: number;
      entry_price: number;
      stop_loss: number;
      risk_pct: number;
    }) =>
      apiRequest<PositionSizeResultData>("/risk/calculate-size", {
        method: "POST",
        body: payload,
      }),
    onSuccess: (res) => {
      setCalcResult(res);
      setCalcError(null);
    },
    onError: (err) => {
      if (isAuthError(err)) setShowTokenBar(true);
      setCalcResult(null);
      setCalcError(
        isAuthError(err)
          ? `Authorization required (${err instanceof ApiError ? err.status : 401}): enter your operator API token above to run the C02 SCALE calculator.`
          : errorMessage(err)
      );
    },
  });

  const handleSaveProfile = (e: React.FormEvent) => {
    e.preventDefault();
    if (!draft) return;
    if (draft.risk_per_trade_pct > draft.hard_limit_pct) {
      setProfileNotice({
        variant: "danger",
        text: "Per-trade risk (%) cannot exceed the hard limit (%).",
      });
      return;
    }
    const parsedSymbols = allowedSymbolsDraft
      .split(",")
      .map((s) => s.trim().toUpperCase())
      .filter(Boolean);
    if (parsedSymbols.length === 0) {
      setProfileNotice({
        variant: "danger",
        text: "At least one allowed symbol is required.",
      });
      return;
    }
    setProfileNotice(null);
    updateProfileMutation.mutate({
      ...draft,
      allowed_symbols: parsedSymbols,
    });
  };

  const handleCalculate = (e: React.FormEvent) => {
    e.preventDefault();
    const equityNum = Number(calcEquity);
    const entryNum = Number(calcEntry);
    const slNum = Number(calcSl);
    const riskNum = Number(calcRiskPct);

    if (!Number.isFinite(equityNum) || equityNum <= 0) {
      setCalcError("Equity must be a positive number.");
      return;
    }
    if (!Number.isFinite(entryNum) || entryNum <= 0 || !Number.isFinite(slNum) || slNum <= 0) {
      setCalcError("Entry price and Stop Loss must be positive numbers.");
      return;
    }
    if (entryNum === slNum) {
      setCalcError("Stop Loss cannot equal Entry Price.");
      return;
    }
    if (!Number.isFinite(riskNum) || riskNum <= 0 || riskNum > 100) {
      setCalcError("Risk % must be between 0 and 100.");
      return;
    }
    setCalcError(null);
    calculateSizeMutation.mutate({
      symbol: calcSymbol.trim().toUpperCase(),
      side: calcSide,
      equity: equityNum,
      entry_price: entryNum,
      stop_loss: slNum,
      risk_pct: riskNum,
    });
  };

  const handleRefreshAll = () => {
    void riskStatusQuery.refetch();
    void riskProfileQuery.refetch();
    void decisionsQuery.refetch();
    void symbolsQuery.refetch();
  };

  const handleSaveToken = (e: React.FormEvent) => {
    e.preventDefault();
    setApiToken(tokenDraft.trim() || null);
    setTokenDraft("");
    setShowTokenBar(false);
  };

  const filteredDecisions = React.useMemo(() => {
    const items = decisionsQuery.data ?? [];
    const q = decisionQuery.trim().toLowerCase();
    return items.filter((d) => {
      if (decisionFilter === "APPROVED" && !d.approved) return false;
      if (decisionFilter === "REJECTED" && d.approved) return false;
      if (!q) return true;
      return (
        d.decision_id.toLowerCase().includes(q) ||
        d.proposal_id.toLowerCase().includes(q) ||
        d.account_mode.toLowerCase().includes(q) ||
        (d.rejection_codes ?? []).some((c) => c.toLowerCase().includes(q))
      );
    });
  }, [decisionsQuery.data, decisionFilter, decisionQuery]);

  const approvedCount = (decisionsQuery.data ?? []).filter((d) => d.approved).length;
  const rejectedCount = (decisionsQuery.data ?? []).length - approvedCount;

  const isLoading = riskStatusQuery.isLoading || riskProfileQuery.isLoading;
  const hasLoadError = riskStatusQuery.isError && riskProfileQuery.isError;

  const calcUtilizationPct = React.useMemo(() => {
    if (!calcResult || calcResult.risk_budget_usd <= 0) return 0;
    return Math.min(100, (calcResult.actual_risk_usd / calcResult.risk_budget_usd) * 100);
  }, [calcResult]);

  return (
    <div className="space-y-6 p-4 sm:p-6">
      {/* Page Header */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="text-lg font-semibold tracking-tight text-[#e5edf8]">
              Risk Management — C01 AEGIS
            </h2>
            <Badge variant="teal">DETERMINISTIC GATE</Badge>
            {status?.kill_switch_active ? (
              <Badge variant="crimson">KILL SWITCH ACTIVE</Badge>
            ) : (
              <Badge variant="emerald">GATE ARMED</Badge>
            )}
          </div>
          <p className="mt-1 text-xs text-[#8fa1bb]">
            Hard-limit enforcement, micro-capital position sizing (C02 SCALE), circuit-breaker thresholds, and immutable veto log.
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
          <Button variant="secondary" size="sm" onClick={handleRefreshAll}>
            <RefreshCw
              className={cn(
                "h-3.5 w-3.5",
                (riskStatusQuery.isFetching || decisionsQuery.isFetching) && "animate-spin"
              )}
              aria-hidden="true"
            />
            Refresh
          </Button>
        </div>
      </div>

      {/* Inline Operator Token Bar */}
      {showTokenBar && (
        <Card className="border-[#14b8a6]/35 bg-[#0e1522]">
          <CardContent className="flex flex-col gap-3 p-4 sm:flex-row sm:items-center">
            <div className="min-w-0 flex-1 text-xs text-[#8fa1bb]">
              <span className="font-semibold text-[#e5edf8]">Operator Bearer Token</span> — required for write operations (<code className="font-mono-num text-[#e5edf8]">PATCH /risk/profile</code>) and authenticated calculations (<code className="font-mono-num text-[#e5edf8]">POST /risk/calculate-size</code>). Stored locally in browser memory/localStorage only.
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

      {/* Mandatory Halt-Policy Disclaimer */}
      <Alert variant="warning" title="Halt-Policy Risk Disclaimer (Gap & Slippage Exposure)">
        Daily (<span className="font-mono-num">{profile ? formatPct(profile.daily_loss_halt_pct) : "2.00%"}</span>),
        weekly (<span className="font-mono-num">{profile ? formatPct(profile.weekly_loss_halt_pct) : "5.00%"}</span>), and
        max drawdown (<span className="font-mono-num">{profile ? formatPct(profile.max_drawdown_halt_pct) : "10.00%"}</span>)
        halts block <strong>new</strong> entry proposals once breached. They do <strong>NOT guarantee</strong> maximum realized loss across weekend market gaps, high-impact news spikes, broker requotes, or extreme liquidity slippage.
      </Alert>

      {/* Load Error */}
      {hasLoadError && (
        <Alert variant="danger" title="Unable to reach AEGIS Risk Endpoints">
          {errorMessage(riskStatusQuery.error ?? riskProfileQuery.error)}. Verify the backend API is running and retry.
        </Alert>
      )}

      {/* Top KPI Strip */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <Card>
          <CardContent className="p-4">
            <div className="flex items-center justify-between text-[11px] uppercase tracking-wider text-[#8fa1bb]">
              <span>AEGIS Status</span>
              {status?.kill_switch_active ? (
                <ShieldOff className="h-4 w-4 text-[#ef4444]" aria-hidden="true" />
              ) : (
                <ShieldCheck className="h-4 w-4 text-[#10b981]" aria-hidden="true" />
              )}
            </div>
            {isLoading ? (
              <Skeleton className="mt-2 h-7 w-28" />
            ) : (
              <div className="mt-2 flex items-baseline gap-2">
                <span
                  className={cn(
                    "font-mono-num text-xl font-bold",
                    status?.kill_switch_active ? "text-[#fca5a5]" : "text-[#6ee7b7]"
                  )}
                >
                  {status?.kill_switch_active ? "HALTED" : "ARMED"}
                </span>
                <Badge variant="blue">{status?.account_mode ?? "—"}</Badge>
              </div>
            )}
            <p className="mt-1 text-[11px] text-[#8fa1bb]">
              Entries: {status?.execution_controls?.entries_paused ? "PAUSED" : "OPEN"} · Monitoring:{" "}
              {status?.execution_controls?.monitoring_active ? "ACTIVE" : "OFF"}
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="p-4">
            <div className="flex items-center justify-between text-[11px] uppercase tracking-wider text-[#8fa1bb]">
              <span>Risk / Trade vs Hard Cap</span>
              <ShieldAlert className="h-4 w-4 text-[#14b8a6]" aria-hidden="true" />
            </div>
            {isLoading ? (
              <Skeleton className="mt-2 h-7 w-32" />
            ) : (
              <div className="mt-2 font-mono-num text-xl font-bold text-[#e5edf8]">
                {profile ? `${formatPct(profile.risk_per_trade_pct)} / ${formatPct(profile.hard_limit_pct)}` : "—"}
              </div>
            )}
            <p className="mt-1 font-mono-num text-[11px] text-[#8fa1bb]">
              Min Net RR: {profile ? `${profile.min_net_rr.toFixed(2)}R` : "—"} · Active Equity:{" "}
              {status ? formatUSD(status.account_equity_usd) : "—"}
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="p-4">
            <div className="flex items-center justify-between text-[11px] uppercase tracking-wider text-[#8fa1bb]">
              <span>Drawdown Halt Limits</span>
              <AlertTriangle className="h-4 w-4 text-[#f59e0b]" aria-hidden="true" />
            </div>
            {isLoading ? (
              <Skeleton className="mt-2 h-7 w-36" />
            ) : (
              <div className="mt-2 font-mono-num text-xl font-bold text-[#fde68a]">
                {profile
                  ? `${profile.daily_loss_halt_pct}% / ${profile.weekly_loss_halt_pct}% / ${profile.max_drawdown_halt_pct}%`
                  : "—"}
              </div>
            )}
            <p className="mt-1 text-[11px] text-[#8fa1bb]">Daily / Weekly / Max DD circuit breakers</p>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="p-4">
            <div className="flex items-center justify-between text-[11px] uppercase tracking-wider text-[#8fa1bb]">
              <span>Exposure & Veto Stats</span>
              <CheckCircle2 className="h-4 w-4 text-[#3b82f6]" aria-hidden="true" />
            </div>
            {isLoading ? (
              <Skeleton className="mt-2 h-7 w-28" />
            ) : (
              <div className="mt-2 font-mono-num text-xl font-bold text-[#e5edf8]">
                {status ? `${status.open_positions_count} / ${profile?.max_simultaneous_positions ?? 1}` : "—"}
              </div>
            )}
            <p className="mt-1 font-mono-num text-[11px] text-[#8fa1bb]">
              Decisions: <span className="text-[#6ee7b7]">{approvedCount} OK</span> ·{" "}
              <span className="text-[#fca5a5]">{rejectedCount} REJ</span>
            </p>
          </CardContent>
        </Card>
      </div>

      {/* Main Split: RiskProfile Editor + Locked Guardrails | Interactive Size Calculator */}
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-12">
        {/* Left: RiskProfile Viewer/Editor + Hard-Locked Techniques */}
        <div className="space-y-6 xl:col-span-7">
          <Card>
            <CardHeader className="flex flex-row items-start justify-between gap-4 space-y-0">
              <div>
                <CardTitle>Active RiskProfile (<span className="font-mono-num">{profile?.profile_id ?? "default"}</span>)</CardTitle>
                <CardDescription>
                  Loaded directly from <code className="font-mono-num">/api/v1/risk/profile</code>. Updates require operator auth token (<code className="font-mono-num text-[#e5edf8]">PATCH /risk/profile</code>).
                </CardDescription>
              </div>
              {!editingProfile ? (
                <Button
                  variant="outline"
                  size="sm"
                  disabled={!profile}
                  onClick={() => {
                    if (profile) {
                      setDraft(profile);
                      setAllowedSymbolsDraft((profile.allowed_symbols ?? []).join(", "));
                      setProfileNotice(null);
                      setEditingProfile(true);
                    }
                  }}
                >
                  <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                  Edit Profile
                </Button>
              ) : (
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => {
                    setEditingProfile(false);
                    setProfileNotice(null);
                    if (profile) {
                      setDraft(profile);
                      setAllowedSymbolsDraft((profile.allowed_symbols ?? []).join(", "));
                    }
                  }}
                >
                  <X className="h-3.5 w-3.5" aria-hidden="true" />
                  Cancel
                </Button>
              )}
            </CardHeader>
            <CardContent className="space-y-4">
              {profileNotice && (
                <Alert variant={profileNotice.variant}>{profileNotice.text}</Alert>
              )}

              {!draft ? (
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
                  {Array.from({ length: 9 }).map((_, idx) => (
                    <Skeleton key={idx} className="h-14 w-full" />
                  ))}
                </div>
              ) : (
                <form id="risk-profile-form" onSubmit={handleSaveProfile} className="space-y-4">
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
                    <label className="space-y-1 text-xs">
                      <span className="text-[#8fa1bb]">Profile Name</span>
                      <Input
                        value={draft.name}
                        disabled={!editingProfile}
                        onChange={(e) => setDraft({ ...draft, name: e.target.value })}
                      />
                    </label>
                    <label className="space-y-1 text-xs">
                      <span className="text-[#8fa1bb]">Risk / Trade (%)</span>
                      <Input
                        type="number"
                        step="0.05"
                        min="0.05"
                        max="100"
                        className="font-mono-num"
                        value={draft.risk_per_trade_pct}
                        disabled={!editingProfile}
                        onChange={(e) =>
                          setDraft({ ...draft, risk_per_trade_pct: Number(e.target.value) })
                        }
                      />
                    </label>
                    <label className="space-y-1 text-xs">
                      <span className="text-[#8fa1bb]">Hard Limit (%)</span>
                      <Input
                        type="number"
                        step="0.05"
                        min="0.05"
                        max="100"
                        className="font-mono-num"
                        value={draft.hard_limit_pct}
                        disabled={!editingProfile}
                        onChange={(e) =>
                          setDraft({ ...draft, hard_limit_pct: Number(e.target.value) })
                        }
                      />
                    </label>
                    <label className="space-y-1 text-xs">
                      <span className="text-[#8fa1bb]">Daily Loss Halt (%)</span>
                      <Input
                        type="number"
                        step="0.1"
                        min="0.1"
                        max="100"
                        className="font-mono-num"
                        value={draft.daily_loss_halt_pct}
                        disabled={!editingProfile}
                        onChange={(e) =>
                          setDraft({ ...draft, daily_loss_halt_pct: Number(e.target.value) })
                        }
                      />
                    </label>
                    <label className="space-y-1 text-xs">
                      <span className="text-[#8fa1bb]">Weekly Loss Halt (%)</span>
                      <Input
                        type="number"
                        step="0.1"
                        min="0.1"
                        max="100"
                        className="font-mono-num"
                        value={draft.weekly_loss_halt_pct}
                        disabled={!editingProfile}
                        onChange={(e) =>
                          setDraft({ ...draft, weekly_loss_halt_pct: Number(e.target.value) })
                        }
                      />
                    </label>
                    <label className="space-y-1 text-xs">
                      <span className="text-[#8fa1bb]">Max Drawdown Halt (%)</span>
                      <Input
                        type="number"
                        step="0.5"
                        min="0.5"
                        max="100"
                        className="font-mono-num"
                        value={draft.max_drawdown_halt_pct}
                        disabled={!editingProfile}
                        onChange={(e) =>
                          setDraft({ ...draft, max_drawdown_halt_pct: Number(e.target.value) })
                        }
                      />
                    </label>
                    <label className="space-y-1 text-xs">
                      <span className="text-[#8fa1bb]">Max Simultaneous Positions</span>
                      <Input
                        type="number"
                        step="1"
                        min="1"
                        className="font-mono-num"
                        value={draft.max_simultaneous_positions}
                        disabled={!editingProfile}
                        onChange={(e) =>
                          setDraft({
                            ...draft,
                            max_simultaneous_positions: Math.max(1, Math.round(Number(e.target.value))),
                          })
                        }
                      />
                    </label>
                    <label className="space-y-1 text-xs">
                      <span className="text-[#8fa1bb]">Max New Trades / Day</span>
                      <Input
                        type="number"
                        step="1"
                        min="1"
                        className="font-mono-num"
                        value={draft.max_new_trades_per_day}
                        disabled={!editingProfile}
                        onChange={(e) =>
                          setDraft({
                            ...draft,
                            max_new_trades_per_day: Math.max(1, Math.round(Number(e.target.value))),
                          })
                        }
                      />
                    </label>
                    <label className="space-y-1 text-xs">
                      <span className="text-[#8fa1bb]">Min Net RR (after costs)</span>
                      <Input
                        type="number"
                        step="0.1"
                        min="0.5"
                        className="font-mono-num"
                        value={draft.min_net_rr}
                        disabled={!editingProfile}
                        onChange={(e) =>
                          setDraft({ ...draft, min_net_rr: Number(e.target.value) })
                        }
                      />
                    </label>
                    <label className="space-y-1 text-xs">
                      <span className="text-[#8fa1bb]">Max Spread (points)</span>
                      <Input
                        type="number"
                        step="1"
                        min="0"
                        className="font-mono-num"
                        value={draft.max_spread_points}
                        disabled={!editingProfile}
                        onChange={(e) =>
                          setDraft({ ...draft, max_spread_points: Number(e.target.value) })
                        }
                      />
                    </label>
                    <label className="space-y-1 text-xs">
                      <span className="text-[#8fa1bb]">Max Slippage (points)</span>
                      <Input
                        type="number"
                        step="1"
                        min="0"
                        className="font-mono-num"
                        value={draft.max_slippage_points}
                        disabled={!editingProfile}
                        onChange={(e) =>
                          setDraft({ ...draft, max_slippage_points: Number(e.target.value) })
                        }
                      />
                    </label>
                    <label className="space-y-1 text-xs sm:col-span-2 lg:col-span-1">
                      <span className="text-[#8fa1bb]">Allowed Symbols (CSV)</span>
                      <Input
                        className="font-mono-num uppercase"
                        value={allowedSymbolsDraft}
                        disabled={!editingProfile}
                        onChange={(e) => setAllowedSymbolsDraft(e.target.value)}
                      />
                    </label>
                  </div>

                  {/* Toggles */}
                  <div className="grid grid-cols-1 gap-3 border-t border-[#25334a]/80 pt-3 sm:grid-cols-3">
                    <div className="flex items-center justify-between rounded-md border border-[#25334a] bg-[#0e1522] px-3 py-2">
                      <span className="text-xs text-[#e5edf8]">News Blackout</span>
                      <Switch
                        checked={draft.news_blackout_enabled}
                        disabled={!editingProfile}
                        onCheckedChange={(checked) =>
                          setDraft({ ...draft, news_blackout_enabled: checked })
                        }
                      />
                    </div>
                    <div className="flex items-center justify-between rounded-md border border-[#25334a] bg-[#0e1522] px-3 py-2">
                      <span className="text-xs text-[#e5edf8]">Require Stop Loss</span>
                      <Switch
                        checked={draft.require_stop_loss}
                        disabled={!editingProfile}
                        onCheckedChange={(checked) =>
                          setDraft({ ...draft, require_stop_loss: checked })
                        }
                      />
                    </div>
                    <div className="flex items-center justify-between rounded-md border border-[#25334a] bg-[#0e1522] px-3 py-2">
                      <span className="text-xs text-[#e5edf8]">Require Take Profit</span>
                      <Switch
                        checked={draft.require_take_profit}
                        disabled={!editingProfile}
                        onCheckedChange={(checked) =>
                          setDraft({ ...draft, require_take_profit: checked })
                        }
                      />
                    </div>
                  </div>
                </form>
              )}
            </CardContent>
            {editingProfile && (
              <CardFooter className="justify-end gap-2">
                <span className="mr-auto text-[11px] text-[#8fa1bb]">
                  All changes are audited by AuditLogger (<code className="font-mono-num">risk.profile_updated</code>).
                </span>
                <Button
                  type="submit"
                  form="risk-profile-form"
                  disabled={updateProfileMutation.isPending}
                >
                  <Save className="h-3.5 w-3.5" aria-hidden="true" />
                  {updateProfileMutation.isPending ? "Saving..." : "Save RiskProfile"}
                </Button>
              </CardFooter>
            )}
          </Card>

          {/* Hard-Locked Forbidden Risk Techniques */}
          <Card className="border-[#ef4444]/25">
            <CardHeader>
              <div className="flex items-center justify-between gap-2">
                <CardTitle className="flex items-center gap-2">
                  <Lock className="h-4 w-4 text-[#ef4444]" aria-hidden="true" />
                  Hard-Locked Prohibited Risk Techniques
                </CardTitle>
                <Badge variant="crimson">IMMUTABLY DISABLED</Badge>
              </div>
              <CardDescription>
                Enforced architecturally inside RiskPolicy and C01 AEGIS. Cannot be toggled on from the UI.
              </CardDescription>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              {LOCKED_TECHNIQUES.map((tech) => (
                <div
                  key={tech.code}
                  className="flex items-start justify-between gap-3 rounded-md border border-[#25334a] bg-[#0e1522] p-3"
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="text-xs font-semibold text-[#e5edf8]">{tech.name}</span>
                      <Badge variant="crimson" className="text-[10px]">
                        <Lock className="h-2.5 w-2.5" aria-hidden="true" />
                        DISABLED
                      </Badge>
                    </div>
                    <p className="mt-1 text-[11px] leading-relaxed text-[#8fa1bb]">{tech.detail}</p>
                  </div>
                  <Switch checked={false} disabled onCheckedChange={() => {}} aria-label={`${tech.name} disabled`} />
                </div>
              ))}
            </CardContent>
          </Card>
        </div>

        {/* Right: Interactive Position Size Calculator (C02 SCALE) */}
        <div className="xl:col-span-5">
          <Card className="h-full border-[#14b8a6]/30">
            <CardHeader>
              <div className="flex items-center justify-between gap-2">
                <CardTitle className="flex items-center gap-2">
                  <Calculator className="h-4 w-4 text-[#14b8a6]" aria-hidden="true" />
                  Position Size Calculator — C02 SCALE
                </CardTitle>
                <Badge variant="teal">DECIMAL FLOOR</Badge>
              </div>
              <CardDescription>
                Live call to <code className="font-mono-num">POST /api/v1/risk/calculate-size</code>. Defaults to <span className="font-mono-num">$15.0</span> EURUSD so minimum-lot over-risk honestly returns <span className="font-mono-num">NO_TRADE</span>.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <form onSubmit={handleCalculate} className="space-y-3">
                {/* Quick Equity Presets */}
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="mr-1 text-[11px] text-[#8fa1bb]">Equity presets:</span>
                  {[
                    { label: "$15 Micro", val: "15.0" },
                    { label: "$100", val: "100.0" },
                    { label: "$1,000", val: "1000.0" },
                    { label: "$10,000", val: "10000.0" },
                  ].map((preset) => (
                    <Button
                      key={preset.val}
                      type="button"
                      variant={calcEquity === preset.val ? "default" : "outline"}
                      size="sm"
                      className="h-7 px-2 text-[11px] font-mono-num"
                      onClick={() => {
                        setCalcEquity(preset.val);
                        setCalcResult(null);
                      }}
                    >
                      {preset.label}
                    </Button>
                  ))}
                  {status && (
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      className="h-7 px-2 text-[11px] font-mono-num"
                      onClick={() => {
                        setCalcEquity(String(status.account_equity_usd));
                        setCalcResult(null);
                      }}
                    >
                      Active ({formatUSD(status.account_equity_usd)})
                    </Button>
                  )}
                </div>

                <div className="grid grid-cols-2 gap-3">
                  <label className="space-y-1 text-xs">
                    <span className="text-[#8fa1bb]">Symbol</span>
                    <Select
                      value={calcSymbol}
                      onChange={(e) => handleSymbolChange(e.target.value)}
                    >
                      {symbolOptions.map((sym) => (
                        <option key={sym} value={sym}>
                          {sym}
                        </option>
                      ))}
                    </Select>
                  </label>
                  <label className="space-y-1 text-xs">
                    <span className="text-[#8fa1bb]">Side</span>
                    <Select
                      value={calcSide}
                      onChange={(e) => handleSideChange(e.target.value as OrderSide)}
                    >
                      <option value="BUY">BUY (SL below Entry)</option>
                      <option value="SELL">SELL (SL above Entry)</option>
                    </Select>
                  </label>
                  <label className="space-y-1 text-xs">
                    <span className="text-[#8fa1bb]">Equity (USD)</span>
                    <Input
                      type="number"
                      step="0.5"
                      min="0.01"
                      className="font-mono-num"
                      value={calcEquity}
                      onChange={(e) => setCalcEquity(e.target.value)}
                    />
                  </label>
                  <label className="space-y-1 text-xs">
                    <span className="text-[#8fa1bb]">Risk Budget (%)</span>
                    <Input
                      type="number"
                      step="0.05"
                      min="0.05"
                      max="100"
                      className="font-mono-num"
                      value={calcRiskPct}
                      onChange={(e) => setCalcRiskPct(e.target.value)}
                    />
                  </label>
                  <label className="space-y-1 text-xs">
                    <span className="text-[#8fa1bb]">Entry Price</span>
                    <Input
                      type="number"
                      step="any"
                      className="font-mono-num"
                      value={calcEntry}
                      onChange={(e) => setCalcEntry(e.target.value)}
                    />
                  </label>
                  <label className="space-y-1 text-xs">
                    <span className="text-[#8fa1bb]">Stop Loss</span>
                    <Input
                      type="number"
                      step="any"
                      className="font-mono-num"
                      value={calcSl}
                      onChange={(e) => setCalcSl(e.target.value)}
                    />
                  </label>
                </div>

                {selectedSymbolSpec && (
                  <div className="flex flex-wrap gap-x-4 gap-y-1 rounded border border-[#25334a] bg-[#0e1522] px-3 py-2 font-mono-num text-[11px] text-[#8fa1bb]">
                    <span>min: {selectedSymbolSpec.volume_min}</span>
                    <span>step: {selectedSymbolSpec.volume_step}</span>
                    <span>spread: {selectedSymbolSpec.spread_typical_points} pts</span>
                    <span>comm: {formatUSD(selectedSymbolSpec.commission_per_lot_usd)}/lot</span>
                  </div>
                )}

                <Button
                  type="submit"
                  className="w-full"
                  disabled={calculateSizeMutation.isPending}
                >
                  <Calculator className="h-4 w-4" aria-hidden="true" />
                  {calculateSizeMutation.isPending ? "Calculating via C02 SCALE..." : "Calculate Position Size"}
                </Button>
              </form>

              {calcError && (
                <Alert variant="danger" title="Calculation Failed">
                  {calcError}
                </Alert>
              )}

              {calcResult ? (
                <div
                  className={cn(
                    "space-y-3 rounded-lg border p-4",
                    calcResult.approved
                      ? "border-[#10b981]/40 bg-[#10b981]/5"
                      : "border-[#ef4444]/40 bg-[#ef4444]/5"
                  )}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      {calcResult.approved ? (
                        <CheckCircle2 className="h-5 w-5 text-[#10b981]" aria-hidden="true" />
                      ) : (
                        <XCircle className="h-5 w-5 text-[#ef4444]" aria-hidden="true" />
                      )}
                      <span
                        className={cn(
                          "font-mono-num text-base font-bold",
                          calcResult.approved ? "text-[#6ee7b7]" : "text-[#fca5a5]"
                        )}
                      >
                        {calcResult.action}
                      </span>
                    </div>
                    <Badge variant={calcResult.approved ? "emerald" : "crimson"}>
                      {calcResult.volume > 0 ? `${calcResult.volume} lots` : "0.00 lots"}
                    </Badge>
                  </div>

                  <p className="text-xs leading-relaxed text-[#e5edf8]">{calcResult.reason}</p>

                  <div className="space-y-1">
                    <div className="flex items-center justify-between font-mono-num text-[11px] text-[#8fa1bb]">
                      <span>Risk Budget Utilization</span>
                      <span>
                        {formatUSD(calcResult.actual_risk_usd, { decimals: 4 })} /{" "}
                        {formatUSD(calcResult.risk_budget_usd, { decimals: 4 })}
                      </span>
                    </div>
                    <Progress
                      value={calcUtilizationPct}
                      tone={calcResult.approved ? "emerald" : "crimson"}
                    />
                  </div>

                  <div className="grid grid-cols-2 gap-2 font-mono-num text-[11px]">
                    <div className="rounded border border-[#25334a] bg-[#0b111c] px-2.5 py-1.5">
                      <div className="text-[#8fa1bb]">Actual Risk %</div>
                      <div className={cn("font-semibold", calcResult.approved ? "text-[#6ee7b7]" : "text-[#fca5a5]")}>
                        {formatPct(calcResult.risk_pct_actual, { decimals: 3 })}
                      </div>
                    </div>
                    <div className="rounded border border-[#25334a] bg-[#0b111c] px-2.5 py-1.5">
                      <div className="text-[#8fa1bb]">Est. Costs (USD)</div>
                      <div className="font-semibold text-[#e5edf8]">
                        {formatUSD(calcResult.estimated_cost_usd, { decimals: 4 })}
                      </div>
                    </div>
                    <div className="rounded border border-[#25334a] bg-[#0b111c] px-2.5 py-1.5">
                      <div className="text-[#8fa1bb]">Stop Distance</div>
                      <div className="font-semibold text-[#e5edf8]">
                        {calcResult.details?.stop_distance_points !== undefined
                          ? `${Math.round(calcResult.details.stop_distance_points)} pts`
                          : "—"}
                      </div>
                    </div>
                    <div className="rounded border border-[#25334a] bg-[#0b111c] px-2.5 py-1.5">
                      <div className="text-[#8fa1bb]">Min-Lot Risk</div>
                      <div className="font-semibold text-[#e5edf8]">
                        {calcResult.details?.volume_min_risk_usd !== undefined
                          ? `${formatUSD(calcResult.details.volume_min_risk_usd, { decimals: 2 })} (${formatPct(calcResult.details.volume_min_risk_pct)})`
                          : "—"}
                      </div>
                    </div>
                    <div className="rounded border border-[#25334a] bg-[#0b111c] px-2.5 py-1.5">
                      <div className="text-[#8fa1bb]">Est. Margin</div>
                      <div className="font-semibold text-[#e5edf8]">
                        {calcResult.details?.estimated_margin_usd !== undefined
                          ? formatUSD(calcResult.details.estimated_margin_usd)
                          : "—"}
                      </div>
                    </div>
                    <div className="rounded border border-[#25334a] bg-[#0b111c] px-2.5 py-1.5">
                      <div className="text-[#8fa1bb]">SL Narrowed / Source</div>
                      <div className="font-semibold text-[#e5edf8]">
                        {calcResult.details?.sl_narrowed ? "YES" : "NEVER"} ·{" "}
                        {calcResult.details?.calc_source ?? "—"}
                      </div>
                    </div>
                  </div>
                </div>
              ) : (
                <div className="rounded-lg border border-dashed border-[#25334a] bg-[#0e1522]/60 p-4 text-xs text-[#8fa1bb]">
                  Click <strong>Calculate Position Size</strong> to invoke the deterministic backend engine.
                  Try <span className="font-mono-num text-[#e5edf8]">$15 Micro</span> on <span className="font-mono-num text-[#e5edf8]">EURUSD</span> to verify honest <span className="font-mono-num text-[#fca5a5]">NO_TRADE</span> rejection when <span className="font-mono-num">0.01</span> lot exceeds the risk budget, then compare with <span className="font-mono-num text-[#e5edf8]">$1,000</span>.
                </div>
              )}
            </CardContent>
          </Card>
        </div>
      </div>

      {/* Live AEGIS Decisions Table */}
      <Card>
        <CardHeader className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <CardTitle>AEGIS Decisions & Rejection Audit Log</CardTitle>
            <CardDescription>
              Persisted evaluations from <code className="font-mono-num">/api/v1/risk/decisions</code>. Click any row to inspect individual deterministic checks.
            </CardDescription>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {(["ALL", "APPROVED", "REJECTED"] as const).map((tab) => (
              <Button
                key={tab}
                size="sm"
                variant={decisionFilter === tab ? "default" : "outline"}
                className="h-7 px-2.5 text-[11px]"
                onClick={() => setDecisionFilter(tab)}
              >
                {tab}
              </Button>
            ))}
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[#8fa1bb]" />
              <Input
                value={decisionQuery}
                onChange={(e) => setDecisionQuery(e.target.value)}
                placeholder="Filter ID or code..."
                className="h-7 w-44 pl-8 text-xs"
              />
            </div>
          </div>
        </CardHeader>
        <CardContent className="p-0">
          {decisionsQuery.isLoading ? (
            <div className="space-y-2 p-5">
              {Array.from({ length: 4 }).map((_, i) => (
                <Skeleton key={i} className="h-10 w-full" />
              ))}
            </div>
          ) : decisionsQuery.isError ? (
            <div className="p-5">
              <Alert variant="danger" title="Failed to load AEGIS decisions">
                {errorMessage(decisionsQuery.error)}
              </Alert>
            </div>
          ) : filteredDecisions.length === 0 ? (
            <div className="p-5">
              <EmptyState
                icon={ShieldCheck}
                title="No risk decisions recorded"
                description={
                  (decisionsQuery.data ?? []).length === 0
                    ? "Trade proposals evaluated by C01 AEGIS will appear here with exact approval/rejection check breakdowns."
                    : "No decisions match the active filter."
                }
              />
            </div>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead className="w-8" />
                  <TableHead>Timestamp (UTC)</TableHead>
                  <TableHead>Decision ID</TableHead>
                  <TableHead>Proposal ID</TableHead>
                  <TableHead>Mode</TableHead>
                  <TableHead>Verdict</TableHead>
                  <TableHead className="text-right">Volume</TableHead>
                  <TableHead className="text-right">Est. Risk</TableHead>
                  <TableHead className="text-right">Net RR</TableHead>
                  <TableHead>Rejection Codes</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {filteredDecisions.map((d) => {
                  const expanded = expandedDecisionId === d.decision_id;
                  return (
                    <React.Fragment key={d.decision_id}>
                      <TableRow
                        className="cursor-pointer"
                        onClick={() =>
                          setExpandedDecisionId(expanded ? null : d.decision_id)
                        }
                      >
                        <TableCell className="text-[#8fa1bb]">
                          {expanded ? (
                            <ChevronUp className="h-3.5 w-3.5" />
                          ) : (
                            <ChevronDown className="h-3.5 w-3.5" />
                          )}
                        </TableCell>
                        <TableCell className="font-mono-num whitespace-nowrap text-[#8fa1bb]">
                          {formatUTC(d.decided_at)}
                        </TableCell>
                        <TableCell className="font-mono-num text-[#e5edf8]">
                          {d.decision_id}
                        </TableCell>
                        <TableCell className="font-mono-num text-[#8fa1bb]">
                          {d.proposal_id}
                        </TableCell>
                        <TableCell>
                          <Badge variant="outline">{d.account_mode}</Badge>
                        </TableCell>
                        <TableCell>
                          <Badge variant={d.approved ? "emerald" : "crimson"}>
                            {d.approved ? "APPROVED" : "REJECTED"}
                          </Badge>
                        </TableCell>
                        <TableCell className="font-mono-num text-right">
                          {d.approved_volume.toFixed(2)}
                        </TableCell>
                        <TableCell className="font-mono-num text-right">
                          {formatUSD(d.estimated_risk_usd)} ({formatPct(d.estimated_risk_pct)})
                        </TableCell>
                        <TableCell className="font-mono-num text-right">
                          {d.net_rr !== null && d.net_rr !== undefined
                            ? `${d.net_rr.toFixed(2)}R`
                            : "—"}
                        </TableCell>
                        <TableCell>
                          <div className="flex flex-wrap gap-1">
                            {(d.rejection_codes ?? []).length === 0 ? (
                              <span className="text-[#8fa1bb]">—</span>
                            ) : (
                              d.rejection_codes.map((code) => (
                                <Badge key={code} variant="crimson" className="font-mono-num text-[10px]">
                                  {code}
                                </Badge>
                              ))
                            )}
                          </div>
                        </TableCell>
                      </TableRow>
                      {expanded && (
                        <TableRow className="bg-[#0e1522] hover:bg-[#0e1522]">
                          <TableCell colSpan={10} className="p-4">
                            <div className="mb-2 flex flex-wrap items-center gap-4 text-[11px] text-[#8fa1bb]">
                              <span>Decided by: <strong className="text-[#e5edf8]">{d.decided_by}</strong></span>
                              <span className="font-mono-num">
                                Effective SL: <strong className="text-[#e5edf8]">{d.effective_stop_loss ? formatPrice(d.effective_stop_loss) : "—"}</strong>
                              </span>
                              <span className="font-mono-num">
                                Effective TP: <strong className="text-[#e5edf8]">{d.effective_take_profit ? formatPrice(d.effective_take_profit) : "—"}</strong>
                              </span>
                            </div>
                            {(d.checks ?? []).length === 0 ? (
                              <p className="text-xs text-[#8fa1bb]">No individual check items recorded.</p>
                            ) : (
                              <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
                                {d.checks.map((chk, idx) => (
                                  <div
                                    key={`${chk.check_name}-${idx}`}
                                    className={cn(
                                      "rounded border px-3 py-2 text-xs",
                                      chk.passed
                                        ? "border-[#10b981]/25 bg-[#10b981]/5"
                                        : "border-[#ef4444]/30 bg-[#ef4444]/5"
                                    )}
                                  >
                                    <div className="flex items-center justify-between gap-2">
                                      <span className="font-mono-num font-semibold text-[#e5edf8]">
                                        {chk.check_name}
                                      </span>
                                      <Badge variant={chk.passed ? "emerald" : "crimson"} className="text-[10px]">
                                        {chk.passed ? "PASS" : "FAIL"}
                                      </Badge>
                                    </div>
                                    <p className="mt-1 text-[11px] text-[#8fa1bb]">{chk.reason}</p>
                                    {(chk.actual_value !== null && chk.actual_value !== undefined) ||
                                    (chk.threshold_value !== null && chk.threshold_value !== undefined) ? (
                                      <div className="mt-1 font-mono-num text-[10px] text-[#8fa1bb]">
                                        actual: {String(chk.actual_value ?? "—")} · limit:{" "}
                                        {String(chk.threshold_value ?? "—")}
                                      </div>
                                    ) : null}
                                  </div>
                                ))}
                              </div>
                            )}
                          </TableCell>
                        </TableRow>
                      )}
                    </React.Fragment>
                  );
                })}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

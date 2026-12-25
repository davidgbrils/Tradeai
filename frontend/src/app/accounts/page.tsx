"use client";

import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowRight,
  CheckCircle2,
  FlaskConical,
  KeyRound,
  Lock,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Unlock,
  Wallet,
  XCircle,
} from "lucide-react";
import { ApiError, apiRequest } from "@/lib/api";
import type { AccountInfo, AccountMode } from "@/lib/types";
import { cn, formatPct, formatUSD, formatUTC } from "@/lib/utils";
import { useSystemStore } from "@/store/systemStore";
import { Alert } from "@/components/ui/alert";
import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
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
import { Input } from "@/components/ui/input";
import { Progress } from "@/components/ui/progress";
import { Skeleton } from "@/components/ui/skeleton";

interface PromotionRequirement {
  name: string;
  passed: boolean;
  detail?: string;
}

interface PromotionGate {
  gate_id: string;
  target_mode: AccountMode;
  unlocked: boolean;
  min_demo_trades?: number;
  actual_demo_trades?: number;
  expectancy_ok?: boolean;
  max_drawdown_ok?: boolean;
  min_capital_usd?: number;
  requirements: PromotionRequirement[];
}

interface PromotionGatesResponse {
  active_mode: AccountMode;
  cent_locked: boolean;
  standard_locked: boolean;
  gates: PromotionGate[];
}

interface ValidateDemoResponse {
  valid: boolean;
  mode: string;
  connected: boolean;
  status: string;
  message?: string;
  account?: Record<string, unknown>;
  checked_at: string;
}

const MODE_ORDER: AccountMode[] = ["BACKTEST", "DEMO", "CENT", "STANDARD"];

const MODE_META: Record<
  AccountMode,
  {
    title: string;
    subtitle: string;
    badgeVariant: BadgeVariant;
    defaultLocked: boolean;
  }
> = {
  BACKTEST: {
    title: "BACKTEST",
    subtitle: "Isolated local simulation engine — zero broker order transmission.",
    badgeVariant: "blue",
    defaultLocked: false,
  },
  DEMO: {
    title: "DEMO",
    subtitle: "MetaTrader 5 paper validation account — requires live MT5 terminal.",
    badgeVariant: "teal",
    defaultLocked: false,
  },
  CENT: {
    title: "CENT",
    subtitle: "Micro real-capital USC account — DEFAULT LOCKED pending promotion gate.",
    badgeVariant: "amber",
    defaultLocked: true,
  },
  STANDARD: {
    title: "STANDARD",
    subtitle: "Standard real-capital USD account — DEFAULT LOCKED pending human approval.",
    badgeVariant: "crimson",
    defaultLocked: true,
  },
};

function humanizeReqName(name: string): string {
  return name
    .replaceAll("_", " ")
    .replace(/\benv\b/gi, "ENV")
    .replace(/\bmt5\b/gi, "MT5")
    .replace(/\busd\b/gi, "USD")
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

function errorMessage(err: unknown): string {
  if (err instanceof ApiError) return err.message;
  if (err instanceof Error) return err.message;
  return "Unexpected error";
}

function isAuthError(err: unknown): boolean {
  return err instanceof ApiError && err.status === 401;
}

export default function AccountsPage() {
  const queryClient = useQueryClient();
  const apiToken = useSystemStore((s) => s.apiToken);
  const setApiToken = useSystemStore((s) => s.setApiToken);
  const setStoreAccountMode = useSystemStore((s) => s.setAccountMode);

  const [showTokenBar, setShowTokenBar] = React.useState(false);
  const [tokenDraft, setTokenDraft] = React.useState("");

  const [demoValidation, setDemoValidation] = React.useState<ValidateDemoResponse | null>(null);
  const [demoError, setDemoError] = React.useState<string | null>(null);

  const [switchTarget, setSwitchTarget] = React.useState<AccountMode | null>(null);
  const [humanApproved, setHumanApproved] = React.useState(false);
  const [accountVerified, setAccountVerified] = React.useState(false);
  const [approvalToken, setApprovalToken] = React.useState("");
  const [switchError, setSwitchError] = React.useState<string | null>(null);
  const [switchSuccess, setSwitchSuccess] = React.useState<string | null>(null);

  const accountsQuery = useQuery({
    queryKey: ["accounts"],
    queryFn: () => apiRequest<AccountInfo[]>("/accounts"),
    refetchInterval: 15_000,
  });

  const gatesQuery = useQuery({
    queryKey: ["accounts", "promotion-gates"],
    queryFn: () => apiRequest<PromotionGatesResponse>("/accounts/promotion-gates"),
    refetchInterval: 15_000,
  });

  const validateDemoMutation = useMutation({
    mutationFn: () =>
      apiRequest<ValidateDemoResponse>("/accounts/validate-demo", { method: "POST" }),
    onSuccess: (res) => {
      setDemoValidation(res);
      setDemoError(null);
      void gatesQuery.refetch();
    },
    onError: (err) => {
      if (isAuthError(err)) setShowTokenBar(true);
      setDemoValidation(null);
      setDemoError(
        isAuthError(err)
          ? "Authorization required (401): enter your operator API token above to run DEMO validation."
          : errorMessage(err)
      );
    },
  });

  const switchModeMutation = useMutation({
    mutationFn: (payload: {
      mode: AccountMode;
      human_approved: boolean;
      human_approval_token: string | null;
      account_verified: boolean;
    }) =>
      apiRequest<AccountInfo>("/accounts/mode", {
        method: "POST",
        body: payload,
      }),
    onSuccess: (acct) => {
      setStoreAccountMode(acct.mode);
      setSwitchSuccess(`Active execution mode switched to ${acct.mode} (${acct.account_id}).`);
      setSwitchError(null);
      setSwitchTarget(null);
      void queryClient.invalidateQueries({ queryKey: ["accounts"] });
      void queryClient.invalidateQueries({ queryKey: ["accounts", "promotion-gates"] });
      void queryClient.invalidateQueries({ queryKey: ["risk", "status"] });
    },
    onError: (err) => {
      if (isAuthError(err)) setShowTokenBar(true);
      setSwitchError(errorMessage(err));
    },
  });

  const accountsByMode = React.useMemo(() => {
    const map = new Map<AccountMode, AccountInfo>();
    for (const acct of accountsQuery.data ?? []) {
      map.set(acct.mode, acct);
    }
    return map;
  }, [accountsQuery.data]);

  const gatesData = gatesQuery.data ?? null;
  const isTargetLive = switchTarget === "CENT" || switchTarget === "STANDARD";
  const targetEnvLocked =
    switchTarget === "CENT"
      ? Boolean(gatesData?.cent_locked ?? true)
      : switchTarget === "STANDARD"
        ? Boolean(gatesData?.standard_locked ?? true)
        : false;

  const openSwitchDialog = (mode: AccountMode) => {
    setSwitchTarget(mode);
    setHumanApproved(false);
    setAccountVerified(false);
    setApprovalToken("");
    setSwitchError(null);
    setSwitchSuccess(null);
  };

  const handleConfirmSwitch = (e: React.FormEvent) => {
    e.preventDefault();
    if (!switchTarget) return;
    if (isTargetLive && (!humanApproved || !accountVerified)) {
      setSwitchError(
        "Live promotion requires explicit human approval and verified contract-spec confirmation."
      );
      return;
    }
    switchModeMutation.mutate({
      mode: switchTarget,
      human_approved: isTargetLive ? humanApproved : true,
      human_approval_token: approvalToken.trim() || null,
      account_verified: isTargetLive ? accountVerified : true,
    });
  };

  const handleSaveToken = (e: React.FormEvent) => {
    e.preventDefault();
    setApiToken(tokenDraft.trim() || null);
    setTokenDraft("");
    setShowTokenBar(false);
  };

  return (
    <div className="space-y-6 p-4 sm:p-6">
      {/* Header */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="text-lg font-semibold tracking-tight text-[#e5edf8]">
              Account Manager & Mode Isolation
            </h2>
            <Badge variant="teal">
              ACTIVE: {gatesData?.active_mode ?? "—"}
            </Badge>
            <Badge variant="amber">
              <Lock className="h-3 w-3" aria-hidden="true" />
              CENT {gatesData?.cent_locked === false ? "UNLOCKED" : "LOCKED"}
            </Badge>
            <Badge variant="crimson">
              <Lock className="h-3 w-3" aria-hidden="true" />
              STANDARD {gatesData?.standard_locked === false ? "UNLOCKED" : "LOCKED"}
            </Badge>
          </div>
          <p className="mt-1 text-xs text-[#8fa1bb]">
            Strict separation between BACKTEST, DEMO, CENT, and STANDARD. Live account promotion is never automatic.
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
            variant="secondary"
            size="sm"
            disabled={validateDemoMutation.isPending}
            onClick={() => validateDemoMutation.mutate()}
          >
            <FlaskConical className="h-3.5 w-3.5 text-[#14b8a6]" aria-hidden="true" />
            {validateDemoMutation.isPending ? "Validating DEMO..." : "Validate Demo Account"}
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              void accountsQuery.refetch();
              void gatesQuery.refetch();
            }}
          >
            <RefreshCw
              className={cn(
                "h-3.5 w-3.5",
                (accountsQuery.isFetching || gatesQuery.isFetching) && "animate-spin"
              )}
              aria-hidden="true"
            />
            Refresh
          </Button>
        </div>
      </div>

      {/* Inline API Token Bar */}
      {showTokenBar && (
        <Card className="border-[#14b8a6]/35 bg-[#0e1522]">
          <CardContent className="flex flex-col gap-3 p-4 sm:flex-row sm:items-center">
            <div className="min-w-0 flex-1 text-xs text-[#8fa1bb]">
              <span className="font-semibold text-[#e5edf8]">Operator Bearer Token</span> — required for <code className="font-mono-num text-[#e5edf8]">POST /accounts/mode</code> and <code className="font-mono-num text-[#e5edf8]">POST /accounts/validate-demo</code>.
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

      {/* Safety Notice */}
      <Alert variant="warning" title="Manual Promotion Policy (No Automatic Live Unlock)">
        <strong>CENT</strong> and <strong>STANDARD</strong> accounts are <strong>DEFAULT LOCKED</strong>.
        Switching to either real-capital mode requires: (1) environment unlock flag enabled server-side, (2) all promotion gates passing, (3) broker contract-spec verification (min lot, tick value, stop level, USC vs USD denomination), and (4) explicit human approval.
      </Alert>

      {/* Action feedback alerts */}
      {switchSuccess && <Alert variant="success" title="Mode Switch Complete">{switchSuccess}</Alert>}
      {demoError && <Alert variant="danger" title="Demo Validation Error">{demoError}</Alert>}
      {demoValidation && (
        <Alert
          variant={demoValidation.valid ? "success" : "warning"}
          title={`DEMO Validation: ${demoValidation.status}`}
        >
          <div className="space-y-1">
            <p>
              {demoValidation.message ??
                (demoValidation.valid
                  ? "MT5 DEMO account verified and isolated from live modes."
                  : "DEMO validation did not pass.")}
            </p>
            <p className="font-mono-num text-[11px] opacity-80">
              Connected: {demoValidation.connected ? "YES" : "NO"} · Checked:{" "}
              {formatUTC(demoValidation.checked_at)}
            </p>
          </div>
        </Alert>
      )}

      {/* Error State */}
      {accountsQuery.isError && (
        <Alert variant="danger" title="Failed to load accounts">
          {errorMessage(accountsQuery.error)}
        </Alert>
      )}

      {/* 4 Account Cards */}
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        {MODE_ORDER.map((mode) => {
          const meta = MODE_META[mode];
          const acct = accountsByMode.get(mode);
          const envLocked =
            mode === "CENT"
              ? gatesData?.cent_locked ?? true
              : mode === "STANDARD"
                ? gatesData?.standard_locked ?? true
                : false;
          const isLocked = Boolean(acct?.is_locked || envLocked);
          const isActive = Boolean(acct?.is_active || gatesData?.active_mode === mode);

          return (
            <Card
              key={mode}
              className={cn(
                "flex flex-col",
                isActive && "border-[#14b8a6]/55",
                !isActive && isLocked && "border-[#25334a] bg-[#0e1522]/80"
              )}
            >
              <CardHeader className="flex flex-row items-start justify-between gap-3 space-y-0">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <Wallet className="h-4 w-4 text-[#8fa1bb]" aria-hidden="true" />
                    <CardTitle className="text-base">{meta.title}</CardTitle>
                    <Badge variant={meta.badgeVariant}>{mode}</Badge>
                    {isActive && <Badge variant="emerald">ACTIVE</Badge>}
                    {isLocked && (
                      <Badge variant={mode === "STANDARD" ? "crimson" : "amber"}>
                        <Lock className="h-3 w-3" aria-hidden="true" />
                        DEFAULT LOCKED
                      </Badge>
                    )}
                  </div>
                  <CardDescription className="mt-1">{meta.subtitle}</CardDescription>
                </div>
              </CardHeader>

              <CardContent className="flex-1 space-y-4">
                {accountsQuery.isLoading ? (
                  <div className="space-y-2">
                    <Skeleton className="h-6 w-40" />
                    <Skeleton className="h-16 w-full" />
                  </div>
                ) : !acct ? (
                  <div className="rounded-md border border-dashed border-[#25334a] bg-[#0b111c] p-4 text-xs text-[#8fa1bb]">
                    No persisted account record found for <span className="font-mono-num text-[#e5edf8]">{mode}</span> in <code className="font-mono-num">/api/v1/accounts</code>.
                  </div>
                ) : (
                  <>
                    <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                      <div>
                        <span className="font-semibold text-[#e5edf8]">{acct.label}</span>
                        <span className="ml-2 font-mono-num text-[#8fa1bb]">
                          ({acct.account_id})
                        </span>
                      </div>
                      <span className="font-mono-num text-[11px] text-[#8fa1bb]">
                        {acct.broker} {acct.server ? `· ${acct.server}` : ""}{" "}
                        {acct.login_masked ? `· ${acct.login_masked}` : ""}
                      </span>
                    </div>

                    <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3">
                      <div className="rounded border border-[#25334a] bg-[#0b111c] px-3 py-2">
                        <div className="text-[10px] uppercase tracking-wider text-[#8fa1bb]">
                          Balance ({acct.currency})
                        </div>
                        <div className="mt-0.5 font-mono-num text-sm font-semibold text-[#e5edf8]">
                          {formatUSD(acct.balance)}
                        </div>
                      </div>
                      <div className="rounded border border-[#25334a] bg-[#0b111c] px-3 py-2">
                        <div className="text-[10px] uppercase tracking-wider text-[#8fa1bb]">
                          Equity ({acct.currency})
                        </div>
                        <div className="mt-0.5 font-mono-num text-sm font-semibold text-[#e5edf8]">
                          {formatUSD(acct.equity)}
                        </div>
                      </div>
                      <div className="rounded border border-[#25334a] bg-[#0b111c] px-3 py-2">
                        <div className="text-[10px] uppercase tracking-wider text-[#8fa1bb]">
                          Free Margin
                        </div>
                        <div className="mt-0.5 font-mono-num text-sm font-semibold text-[#e5edf8]">
                          {formatUSD(acct.free_margin)}
                        </div>
                      </div>
                      <div className="rounded border border-[#25334a] bg-[#0b111c] px-3 py-2">
                        <div className="text-[10px] uppercase tracking-wider text-[#8fa1bb]">
                          Used Margin
                        </div>
                        <div className="mt-0.5 font-mono-num text-sm text-[#e5edf8]">
                          {formatUSD(acct.margin)}
                        </div>
                      </div>
                      <div className="rounded border border-[#25334a] bg-[#0b111c] px-3 py-2">
                        <div className="text-[10px] uppercase tracking-wider text-[#8fa1bb]">
                          Margin Level
                        </div>
                        <div className="mt-0.5 font-mono-num text-sm text-[#e5edf8]">
                          {acct.margin_level_pct !== null && acct.margin_level_pct !== undefined
                            ? formatPct(acct.margin_level_pct)
                            : "—"}
                        </div>
                      </div>
                      <div className="rounded border border-[#25334a] bg-[#0b111c] px-3 py-2">
                        <div className="text-[10px] uppercase tracking-wider text-[#8fa1bb]">
                          Leverage / Type
                        </div>
                        <div className="mt-0.5 font-mono-num text-sm text-[#e5edf8]">
                          1:{acct.leverage} · {acct.is_cent_account ? "CENT" : "STD"}
                        </div>
                      </div>
                    </div>

                    <div className="text-[11px] font-mono-num text-[#8fa1bb]">
                      Updated: {formatUTC(acct.updated_at)}
                    </div>
                  </>
                )}
              </CardContent>

              <CardFooter className="gap-2">
                {mode === "DEMO" && (
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={validateDemoMutation.isPending}
                    onClick={() => validateDemoMutation.mutate()}
                  >
                    <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
                    Validate DEMO
                  </Button>
                )}
                <div className="flex-1" />
                <Button
                  size="sm"
                  variant={
                    isActive
                      ? "secondary"
                      : isLocked
                        ? "danger"
                        : "default"
                  }
                  disabled={!acct || isActive}
                  onClick={() => openSwitchDialog(mode)}
                >
                  {isLocked ? (
                    <Lock className="h-3.5 w-3.5" aria-hidden="true" />
                  ) : (
                    <Unlock className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                  {isActive ? "Current Mode" : isLocked ? `Switch to ${mode} (Gated)` : `Switch to ${mode}`}
                </Button>
              </CardFooter>
            </Card>
          );
        })}
      </div>

      {/* Promotion Gate Checklist */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <ShieldAlert className="h-4 w-4 text-[#14b8a6]" aria-hidden="true" />
            Promotion Gate Checklist (<code className="font-mono-num text-[#8fa1bb]">/api/v1/accounts/promotion-gates</code>)
          </CardTitle>
          <CardDescription>
            Every prerequisite required before advancing execution authority from simulation to real capital.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {gatesQuery.isLoading ? (
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
              {Array.from({ length: 3 }).map((_, i) => (
                <Skeleton key={i} className="h-52 w-full" />
              ))}
            </div>
          ) : gatesQuery.isError ? (
            <Alert variant="danger" title="Unable to fetch promotion gates">
              {errorMessage(gatesQuery.error)}
            </Alert>
          ) : (
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
              {(gatesData?.gates ?? []).map((gate) => {
                const labelMap: Record<string, string> = {
                  backtest_to_demo: "BACKTEST → DEMO",
                  demo_to_cent: "DEMO → CENT",
                  cent_to_standard: "CENT → STANDARD",
                };
                const title = labelMap[gate.gate_id] ?? gate.gate_id.toUpperCase();
                const passedCount = gate.requirements.filter((r) => r.passed).length;
                const totalCount = gate.requirements.length;
                const demoPct =
                  gate.min_demo_trades && gate.min_demo_trades > 0
                    ? Math.min(100, ((gate.actual_demo_trades ?? 0) / gate.min_demo_trades) * 100)
                    : null;

                return (
                  <div
                    key={gate.gate_id}
                    className={cn(
                      "flex flex-col rounded-lg border p-4",
                      gate.unlocked
                        ? "border-[#14b8a6]/35 bg-[#0e1522]"
                        : "border-[#25334a] bg-[#0e1522]/70"
                    )}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5 text-sm font-semibold text-[#e5edf8]">
                        <span>{title.split("→")[0]}</span>
                        <ArrowRight className="h-3.5 w-3.5 text-[#8fa1bb]" aria-hidden="true" />
                        <span>{gate.target_mode}</span>
                      </div>
                      <Badge variant={gate.unlocked ? "teal" : "amber"}>
                        {gate.unlocked ? (
                          <>
                            <Unlock className="h-3 w-3" aria-hidden="true" />
                            UNLOCKED
                          </>
                        ) : (
                          <>
                            <Lock className="h-3 w-3" aria-hidden="true" />
                            LOCKED
                          </>
                        )}
                      </Badge>
                    </div>

                    <div className="mt-2 flex items-center justify-between font-mono-num text-[11px] text-[#8fa1bb]">
                      <span>Requirements Passed</span>
                      <span>
                        {passedCount} / {totalCount}
                      </span>
                    </div>
                    <Progress
                      value={totalCount > 0 ? (passedCount / totalCount) * 100 : 0}
                      tone={passedCount === totalCount ? "emerald" : "amber"}
                      className="mt-1.5"
                    />

                    {demoPct !== null && (
                      <div className="mt-3 rounded border border-[#25334a] bg-[#0b111c] p-2.5 text-[11px]">
                        <div className="flex items-center justify-between font-mono-num text-[#8fa1bb]">
                          <span>DEMO Trades Progress</span>
                          <span className="text-[#e5edf8]">
                            {gate.actual_demo_trades ?? 0} / {gate.min_demo_trades}
                          </span>
                        </div>
                        <Progress value={demoPct} tone="blue" className="mt-1.5 h-1.5" />
                        <div className="mt-2 flex flex-wrap gap-2">
                          <Badge variant={gate.expectancy_ok ? "emerald" : "outline"} className="text-[10px]">
                            Expectancy: {gate.expectancy_ok ? "OK" : "PENDING"}
                          </Badge>
                          <Badge variant={gate.max_drawdown_ok ? "emerald" : "outline"} className="text-[10px]">
                            Max DD: {gate.max_drawdown_ok ? "OK" : "PENDING"}
                          </Badge>
                        </div>
                      </div>
                    )}

                    {gate.min_capital_usd !== undefined && (
                      <div className="mt-3 rounded border border-[#25334a] bg-[#0b111c] px-2.5 py-2 font-mono-num text-[11px] text-[#8fa1bb]">
                        Minimum recommended equity:{" "}
                        <span className="font-semibold text-[#e5edf8]">
                          {formatUSD(gate.min_capital_usd)}
                        </span>
                      </div>
                    )}

                    <ul className="mt-3 space-y-2 text-xs">
                      {gate.requirements.map((req) => (
                        <li
                          key={req.name}
                          className="flex items-start gap-2 rounded border border-[#25334a]/70 bg-[#0b111c] px-2.5 py-2"
                        >
                          {req.passed ? (
                            <CheckCircle2
                              className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#10b981]"
                              aria-hidden="true"
                            />
                          ) : (
                            <XCircle
                              className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#ef4444]"
                              aria-hidden="true"
                            />
                          )}
                          <div className="min-w-0">
                            <div className={cn("font-medium", req.passed ? "text-[#a7f3d0]" : "text-[#e5edf8]")}>
                              {humanizeReqName(req.name)}
                            </div>
                            {req.detail && (
                              <p className="mt-0.5 text-[11px] text-[#8fa1bb]">{req.detail}</p>
                            )}
                          </div>
                        </li>
                      ))}
                    </ul>
                  </div>
                );
              })}
            </div>
          )}
        </CardContent>
      </Card>

      {/* Explicit Mode Switch Dialog */}
      <Dialog open={switchTarget !== null} onOpenChange={(open) => !open && setSwitchTarget(null)}>
        <DialogContent onClose={() => setSwitchTarget(null)}>
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              {isTargetLive ? (
                <Lock className="h-4 w-4 text-[#ef4444]" aria-hidden="true" />
              ) : (
                <Unlock className="h-4 w-4 text-[#14b8a6]" aria-hidden="true" />
              )}
              Switch Account Mode → {switchTarget}
            </DialogTitle>
            <DialogDescription>
              Calls <code className="font-mono-num">POST /api/v1/accounts/mode</code> with server-side ModeGuard enforcement and full audit logging.
            </DialogDescription>
          </DialogHeader>
          <form onSubmit={handleConfirmSwitch}>
            <DialogBody className="space-y-4">
              {isTargetLive && (
                <Alert variant={targetEnvLocked ? "danger" : "warning"} title="Real-Capital Live Mode Warning">
                  Switching to <strong>{switchTarget}</strong> requires explicit human approval, verified broker contract specifications (lot min/step, tick value, stop level, currency denomination), and passing all promotion gates. Promotion is <strong>never automatic</strong>.
                  {targetEnvLocked && (
                    <span className="mt-1 block font-semibold">
                      Server reports <strong>{switchTarget}</strong> is currently ENV-locked. Submitting will be rejected with HTTP 403 (<code className="font-mono-num">ModeLockedError</code>) and logged in the audit trail.
                    </span>
                  )}
                </Alert>
              )}

              {switchError && (
                <Alert variant="danger" title="Mode Switch Blocked">
                  {switchError}
                </Alert>
              )}

              {isTargetLive && (
                <div className="space-y-3">
                  <label className="flex cursor-pointer items-start gap-2.5 rounded-md border border-[#25334a] bg-[#0e1522] p-3 text-xs">
                    <input
                      type="checkbox"
                      checked={humanApproved}
                      onChange={(e) => setHumanApproved(e.target.checked)}
                      className="mt-0.5 h-4 w-4 accent-[#14b8a6]"
                    />
                    <span className="text-[#e5edf8]">
                      <strong>Explicit Human Approval:</strong> I manually authorize switching NEXUS to {switchTarget} mode and accept real-capital execution risk.
                    </span>
                  </label>
                  <label className="flex cursor-pointer items-start gap-2.5 rounded-md border border-[#25334a] bg-[#0e1522] p-3 text-xs">
                    <input
                      type="checkbox"
                      checked={accountVerified}
                      onChange={(e) => setAccountVerified(e.target.checked)}
                      className="mt-0.5 h-4 w-4 accent-[#14b8a6]"
                    />
                    <span className="text-[#e5edf8]">
                      <strong>Contract-Spec Verification:</strong> I verified broker account type, currency denomination (USD vs USC), min lot size, tick value, commission, and stop/freeze levels.
                    </span>
                  </label>
                  <label className="block space-y-1 text-xs">
                    <span className="text-[#8fa1bb]">Human Approval Token (if configured on server)</span>
                    <Input
                      type="password"
                      placeholder="Optional approval token"
                      value={approvalToken}
                      onChange={(e) => setApprovalToken(e.target.value)}
                      className="font-mono-num"
                    />
                  </label>
                </div>
              )}

              {!isTargetLive && (
                <p className="text-xs leading-relaxed text-[#8fa1bb]">
                  You are switching to <strong>{switchTarget}</strong> mode. Active mode changes are recorded in AuditLogger and immediately update AEGIS and ATLAS runtime context.
                  {switchTarget === "DEMO" && " Note: DEMO requires an active MetaTrader 5 desktop terminal connection."}
                </p>
              )}
            </DialogBody>
            <DialogFooter>
              <Button type="button" variant="ghost" onClick={() => setSwitchTarget(null)}>
                Cancel
              </Button>
              <Button
                type="submit"
                variant={isTargetLive ? "danger" : "default"}
                disabled={
                  switchModeMutation.isPending ||
                  (isTargetLive && (!humanApproved || !accountVerified))
                }
              >
                {switchModeMutation.isPending ? "Switching..." : `Confirm Switch to ${switchTarget}`}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}

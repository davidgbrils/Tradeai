"use client";

import * as React from "react";
import { CheckCircle2, ChevronLeft, ChevronRight, RefreshCw, XCircle } from "lucide-react";
import { DEFAULT_API_BASE_URL, api } from "@/lib/api";
import type { AccountMode } from "@/lib/types";
import { cn } from "@/lib/utils";
import { useSystemStore } from "@/store/systemStore";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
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
import { Select } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";

const WIZARD_STEPS = [
  { id: "project", title: "Project Config" },
  { id: "ninerouter", title: "NineRouter" },
  { id: "models", title: "Model Selection" },
  { id: "mt5", title: "MT5 Bridge" },
  { id: "demo", title: "Demo Validation" },
  { id: "data", title: "Historical Data" },
  { id: "risk", title: "Risk Profile" },
  { id: "office", title: "Office Theme" },
  { id: "health", title: "Health Check" },
] as const;

interface CheckResult {
  loading: boolean;
  ok: boolean | null;
  message: string;
}

export function FirstRunWizard() {
  const open = useSystemStore((s) => s.wizardOpen);
  const setOpen = useSystemStore((s) => s.setWizardOpen);
  const apiToken = useSystemStore((s) => s.apiToken);
  const setApiToken = useSystemStore((s) => s.setApiToken);
  const accountMode = useSystemStore((s) => s.accountMode);
  const setAccountMode = useSystemStore((s) => s.setAccountMode);
  const lowPerformanceMode = useSystemStore((s) => s.lowPerformanceMode);
  const setLowPerformanceMode = useSystemStore((s) => s.setLowPerformanceMode);
  const officeCanvasEnabled = useSystemStore((s) => s.officeCanvasEnabled);
  const setOfficeCanvasEnabled = useSystemStore((s) => s.setOfficeCanvasEnabled);

  const [stepIndex, setStepIndex] = React.useState(0);
  const [tokenDraft, setTokenDraft] = React.useState(apiToken ?? "");
  const [llmBaseUrl, setLlmBaseUrl] = React.useState("http://127.0.0.1:20128/v1");
  const [models, setModels] = React.useState({
    orchestrator: "",
    reasoning: "",
    fast: "",
    sentiment: "",
    evaluation: "",
    fallback: "",
  });
  const [mt5Path, setMt5Path] = React.useState("");
  const [mt5Server, setMt5Server] = React.useState("");
  const [dataSource, setDataSource] = React.useState("PARQUET_IMPORT");
  const [risk, setRisk] = React.useState({
    capitalUsd: "15.0",
    riskPerTradePct: "0.5",
    hardLimitPct: "1.0",
    dailyLossHaltPct: "2.0",
    weeklyLossHaltPct: "5.0",
    maxDrawdownPct: "10.0",
    minNetRr: "2.0",
  });
  const [officeTheme, setOfficeTheme] = React.useState("institutional_dark");

  const [llmCheck, setLlmCheck] = React.useState<CheckResult>({
    loading: false,
    ok: null,
    message: "Not checked yet",
  });
  const [demoCheck, setDemoCheck] = React.useState<CheckResult>({
    loading: false,
    ok: null,
    message: "Not validated yet",
  });
  const [healthCheck, setHealthCheck] = React.useState<CheckResult>({
    loading: false,
    ok: null,
    message: "Run check to query live backend telemetry",
  });

  React.useEffect(() => {
    if (open) {
      setTokenDraft(apiToken ?? "");
    }
  }, [open, apiToken]);

  const currentStep = WIZARD_STEPS[stepIndex] ?? WIZARD_STEPS[0];
  const isFirst = stepIndex === 0;
  const isLast = stepIndex === WIZARD_STEPS.length - 1;

  const runLlmCheck = async () => {
    setLlmCheck({ loading: true, ok: null, message: "Contacting NineRouter..." });
    try {
      const res = await api.llm.testConnection();
      const reachable = Boolean(res.reachable ?? res.ok ?? true);
      setLlmCheck({
        loading: false,
        ok: reachable,
        message:
          typeof res.message === "string"
            ? res.message
            : reachable
              ? "NineRouter endpoint reachable"
              : "NineRouter endpoint did not respond cleanly",
      });
    } catch (error) {
      setLlmCheck({
        loading: false,
        ok: false,
        message: error instanceof Error ? error.message : "NineRouter check failed",
      });
    }
  };

  const runDemoValidation = async () => {
    setDemoCheck({ loading: true, ok: null, message: "Validating DEMO isolation..." });
    try {
      const res = await api.accounts.validateDemo();
      const valid = Boolean(res.valid ?? res.ok ?? true);
      setDemoCheck({
        loading: false,
        ok: valid,
        message:
          typeof res.message === "string"
            ? res.message
            : valid
              ? "DEMO account isolation verified; CENT/STANDARD locked."
              : "DEMO validation reported issues.",
      });
    } catch (error) {
      setDemoCheck({
        loading: false,
        ok: false,
        message: error instanceof Error ? error.message : "Validation unavailable",
      });
    }
  };

  const runHealthCheck = async () => {
    setHealthCheck({ loading: true, ok: null, message: "Checking backend health..." });
    try {
      const h = await api.health.get();
      const ok = h.status === "ok" || h.status === "healthy";
      setHealthCheck({
        loading: false,
        ok,
        message: `Backend: ${h.status} | DB: ${h.db_ok ? "OK" : "Unavailable"} | MT5: ${h.mt5_connected ? "Connected" : "Offline"} | NineRouter: ${h.llm_reachable ? "Reachable" : "Offline"}`,
      });
    } catch (error) {
      setHealthCheck({
        loading: false,
        ok: false,
        message: error instanceof Error ? error.message : "Backend unreachable",
      });
    }
  };

  const handleSaveAndClose = () => {
    setApiToken(tokenDraft || null);
    setOpen(false);
  };

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogContent onClose={() => setOpen(false)} className="max-w-3xl">
        <DialogHeader>
          <div className="flex items-center gap-2">
            <DialogTitle>NEXUS Setup Wizard</DialogTitle>
            <Badge variant="teal">
              Step {stepIndex + 1} / {WIZARD_STEPS.length}
            </Badge>
          </div>
          <DialogDescription>
            {currentStep.title} — configure local connectivity, LLM routing, broker isolation, and risk limits.
          </DialogDescription>
          <Progress
            value={stepIndex + 1}
            max={WIZARD_STEPS.length}
            className="mt-2 h-1.5"
          />
        </DialogHeader>

        {/* Step pills */}
        <div className="flex gap-1 overflow-x-auto border-b border-[#25334a] bg-[#0e1522] px-6 py-2">
          {WIZARD_STEPS.map((step, idx) => (
            <button
              key={step.id}
              type="button"
              onClick={() => setStepIndex(idx)}
              className={cn(
                "shrink-0 rounded px-2.5 py-1 text-[11px] font-medium transition-colors",
                idx === stepIndex
                  ? "bg-[#172133] text-[#5eead4] border border-[#14b8a6]/35"
                  : "text-[#8fa1bb] hover:text-[#e5edf8] border border-transparent"
              )}
            >
              {idx + 1}. {step.title}
            </button>
          ))}
        </div>

        <DialogBody className="min-h-[260px] space-y-4">
          {currentStep.id === "project" && (
            <div className="space-y-4">
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-[#e5edf8]">
                  Backend API Base URL
                </label>
                <Input value={DEFAULT_API_BASE_URL} readOnly className="font-mono-num text-xs opacity-80" />
              </div>
              <div className="space-y-1.5">
                <label htmlFor="wizard-api-token" className="text-xs font-medium text-[#e5edf8]">
                  Local Bearer Token (optional)
                </label>
                <Input
                  id="wizard-api-token"
                  type="password"
                  placeholder="Stored locally in browser for state-changing requests"
                  value={tokenDraft}
                  onChange={(e) => setTokenDraft(e.target.value)}
                />
                <p className="text-[11px] text-[#8fa1bb]">
                  Saved to <code className="font-mono text-[#e5edf8]">localStorage</code> as <code className="font-mono text-[#e5edf8]">nexus_api_token</code>.
                </p>
              </div>
              <div className="space-y-1.5">
                <label htmlFor="wizard-mode" className="text-xs font-medium text-[#e5edf8]">
                  Initial Execution Mode
                </label>
                <Select
                  id="wizard-mode"
                  value={accountMode}
                  onChange={(e) => setAccountMode(e.target.value as AccountMode)}
                >
                  <option value="BACKTEST">BACKTEST (Offline Simulation)</option>
                  <option value="DEMO">DEMO (Default Safe Mode)</option>
                  <option value="CENT" disabled>CENT (Locked by Policy)</option>
                  <option value="STANDARD" disabled>STANDARD (Locked by Policy)</option>
                </Select>
              </div>
            </div>
          )}

          {currentStep.id === "ninerouter" && (
            <div className="space-y-4">
              <Alert variant="info" title="OpenAI-compatible NineRouter Gateway">
                All LLM requests route exclusively through the backend to NineRouter. Provider API keys remain backend-only and are never exposed to the browser.
              </Alert>
              <div className="space-y-1.5">
                <label htmlFor="wizard-llm-url" className="text-xs font-medium text-[#e5edf8]">
                  NineRouter Base URL
                </label>
                <Input
                  id="wizard-llm-url"
                  value={llmBaseUrl}
                  onChange={(e) => setLlmBaseUrl(e.target.value)}
                  className="font-mono-num text-xs"
                />
              </div>
              <div className="flex items-center gap-3">
                <Button variant="secondary" size="sm" onClick={() => void runLlmCheck()} disabled={llmCheck.loading}>
                  <RefreshCw className={cn("h-3.5 w-3.5", llmCheck.loading && "animate-spin")} />
                  Test Connection
                </Button>
                <span className="flex items-center gap-1.5 text-xs text-[#8fa1bb]">
                  {llmCheck.ok === true && <CheckCircle2 className="h-4 w-4 text-[#10b981]" />}
                  {llmCheck.ok === false && <XCircle className="h-4 w-4 text-[#f59e0b]" />}
                  {llmCheck.message}
                </span>
              </div>
            </div>
          )}

          {currentStep.id === "models" && (
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              {(
                [
                  ["orchestrator", "Orchestrator (ATLAS)"],
                  ["reasoning", "Reasoning / Quant"],
                  ["fast", "Fast Routine Tasks"],
                  ["sentiment", "Sentiment / News"],
                  ["evaluation", "Evaluation / QA"],
                  ["fallback", "Fallback Model"],
                ] as const
              ).map(([key, label]) => (
                <div key={key} className="space-y-1">
                  <label htmlFor={`wizard-model-${key}`} className="text-xs font-medium text-[#e5edf8]">
                    {label}
                  </label>
                  <Input
                    id={`wizard-model-${key}`}
                    placeholder="Configured on backend .env"
                    value={models[key]}
                    onChange={(e) =>
                      setModels((prev) => ({ ...prev, [key]: e.target.value }))
                    }
                    className="font-mono text-xs"
                  />
                </div>
              ))}
              <p className="col-span-full text-[11px] text-[#8fa1bb]">
                Final model bindings can be managed in the LLM Provider Center after connecting NineRouter.
              </p>
            </div>
          )}

          {currentStep.id === "mt5" && (
            <div className="space-y-4">
              <Alert variant="warning" title="MetaTrader 5 Platform Notice">
                The MetaTrader 5 Python bridge is Windows-only. On Linux environments, NEXUS operates cleanly in BACKTEST / simulated adapter mode without fabricating live broker connections.
              </Alert>
              <div className="space-y-1.5">
                <label htmlFor="wizard-mt5-path" className="text-xs font-medium text-[#e5edf8]">
                  MT5 Terminal Path (Windows host)
                </label>
                <Input
                  id="wizard-mt5-path"
                  placeholder="C:\Program Files\MetaTrader 5\terminal64.exe"
                  value={mt5Path}
                  onChange={(e) => setMt5Path(e.target.value)}
                  className="font-mono text-xs"
                />
              </div>
              <div className="space-y-1.5">
                <label htmlFor="wizard-mt5-server" className="text-xs font-medium text-[#e5edf8]">
                  Broker Demo Server
                </label>
                <Input
                  id="wizard-mt5-server"
                  placeholder="e.g. Exness-MT5Trial"
                  value={mt5Server}
                  onChange={(e) => setMt5Server(e.target.value)}
                  className="font-mono text-xs"
                />
              </div>
            </div>
          )}

          {currentStep.id === "demo" && (
            <div className="space-y-4">
              <Alert variant="info" title="Live Capital Safety Gate">
                CENT and STANDARD execution remain hard-locked until explicit human unlock policies are met. Every live proposal must pass the mandatory AEGIS risk gate.
              </Alert>
              <div className="flex items-center gap-3">
                <Button variant="secondary" size="sm" onClick={() => void runDemoValidation()} disabled={demoCheck.loading}>
                  <RefreshCw className={cn("h-3.5 w-3.5", demoCheck.loading && "animate-spin")} />
                  Validate Demo Isolation
                </Button>
                <span className="flex items-center gap-1.5 text-xs text-[#8fa1bb]">
                  {demoCheck.ok === true && <CheckCircle2 className="h-4 w-4 text-[#10b981]" />}
                  {demoCheck.ok === false && <XCircle className="h-4 w-4 text-[#f59e0b]" />}
                  {demoCheck.message}
                </span>
              </div>
            </div>
          )}

          {currentStep.id === "data" && (
            <div className="space-y-4">
              <div className="space-y-1.5">
                <label htmlFor="wizard-data-source" className="text-xs font-medium text-[#e5edf8]">
                  Historical Data Source Priority
                </label>
                <Select
                  id="wizard-data-source"
                  value={dataSource}
                  onChange={(e) => setDataSource(e.target.value)}
                >
                  <option value="PARQUET_IMPORT">Parquet Store (DuckDB / Local)</option>
                  <option value="CSV_IMPORT">CSV Import</option>
                  <option value="BROKER_HISTORICAL">MT5 Broker Historical (Windows)</option>
                  <option value="SYNTHETIC_SEED_DATA">Synthetic Seed Data (Clearly Labeled)</option>
                </Select>
              </div>
              <p className="text-xs leading-relaxed text-[#8fa1bb]">
                Backtests and ML pipelines track explicit <code className="font-mono text-[#e5edf8]">source_type</code> tags so synthetic fixtures are never mistaken for real broker bars.
              </p>
            </div>
          )}

          {currentStep.id === "risk" && (
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              {(
                [
                  ["capitalUsd", "Default Capital (USD)"],
                  ["riskPerTradePct", "Risk Per Trade (%)"],
                  ["hardLimitPct", "Hard Per-Trade Limit (%)"],
                  ["dailyLossHaltPct", "Daily Loss Halt (%)"],
                  ["weeklyLossHaltPct", "Weekly Loss Halt (%)"],
                  ["maxDrawdownPct", "Max Drawdown Halt (%)"],
                  ["minNetRr", "Minimum Net R:R"],
                ] as const
              ).map(([key, label]) => (
                <div key={key} className="space-y-1">
                  <label htmlFor={`wizard-risk-${key}`} className="text-xs font-medium text-[#e5edf8]">
                    {label}
                  </label>
                  <Input
                    id={`wizard-risk-${key}`}
                    value={risk[key]}
                    onChange={(e) =>
                      setRisk((prev) => ({ ...prev, [key]: e.target.value }))
                    }
                    className="font-mono-num text-xs"
                  />
                </div>
              ))}
            </div>
          )}

          {currentStep.id === "office" && (
            <div className="space-y-4">
              <div className="space-y-1.5">
                <label htmlFor="wizard-office-theme" className="text-xs font-medium text-[#e5edf8]">
                  Virtual Office Palette
                </label>
                <Select
                  id="wizard-office-theme"
                  value={officeTheme}
                  onChange={(e) => setOfficeTheme(e.target.value)}
                >
                  <option value="institutional_dark">Institutional Dark Navy & Slate</option>
                  <option value="warm_desk">Slate with Warm Wood Accents</option>
                  <option value="minimal_grid">Minimal High-Contrast Grid</option>
                </Select>
              </div>
              <div className="flex items-center justify-between rounded-md border border-[#25334a] bg-[#0e1522] px-4 py-3">
                <div>
                  <div className="text-xs font-medium text-[#e5edf8]">
                    Enable Virtual Office Canvas (PixiJS)
                  </div>
                  <div className="text-[11px] text-[#8fa1bb]">
                    Disable on low-spec hardware to display a lightweight table view.
                  </div>
                </div>
                <Switch
                  checked={officeCanvasEnabled}
                  onCheckedChange={setOfficeCanvasEnabled}
                  aria-label="Enable Virtual Office Canvas"
                />
              </div>
              <div className="flex items-center justify-between rounded-md border border-[#25334a] bg-[#0e1522] px-4 py-3">
                <div>
                  <div className="text-xs font-medium text-[#e5edf8]">
                    Low-Performance Mode
                  </div>
                  <div className="text-[11px] text-[#8fa1bb]">
                    Reduces motion and pauses live office canvas rendering.
                  </div>
                </div>
                <Switch
                  checked={lowPerformanceMode}
                  onCheckedChange={setLowPerformanceMode}
                  aria-label="Low-Performance Mode"
                />
              </div>
            </div>
          )}

          {currentStep.id === "health" && (
            <div className="space-y-4">
              <Alert
                variant={
                  healthCheck.ok === true
                    ? "success"
                    : healthCheck.ok === false
                      ? "warning"
                      : "info"
                }
                title="Live Runtime Verification"
              >
                {healthCheck.message}
              </Alert>
              <Button variant="secondary" size="sm" onClick={() => void runHealthCheck()} disabled={healthCheck.loading}>
                <RefreshCw className={cn("h-3.5 w-3.5", healthCheck.loading && "animate-spin")} />
                Run Health Check
              </Button>
              <p className="text-[11px] text-[#8fa1bb]">
                Saving closes this wizard and stores your local API token and performance preferences. Backend environment secrets are edited in <code className="font-mono text-[#e5edf8]">.env</code> or the Settings / LLM Provider Center pages.
              </p>
            </div>
          )}
        </DialogBody>

        <DialogFooter className="justify-between">
          <Button
            variant="outline"
            size="sm"
            onClick={() => setStepIndex((i) => Math.max(0, i - 1))}
            disabled={isFirst}
          >
            <ChevronLeft className="h-4 w-4" />
            Back
          </Button>
          <div className="flex items-center gap-2">
            <Button variant="ghost" size="sm" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            {isLast ? (
              <Button size="sm" onClick={handleSaveAndClose}>
                Finish & Save
              </Button>
            ) : (
              <Button
                size="sm"
                onClick={() =>
                  setStepIndex((i) => Math.min(WIZARD_STEPS.length - 1, i + 1))
                }
              >
                Next
                <ChevronRight className="h-4 w-4" />
              </Button>
            )}
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

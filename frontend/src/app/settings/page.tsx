"use client";

import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CheckCircle2,
  Database,
  KeyRound,
  Monitor,
  RefreshCw,
  RotateCcw,
  Save,
  Settings,
  ShieldCheck,
  Sparkles,
  Trash2,
} from "lucide-react";
import {
  api,
  apiRequest,
  ApiError,
  DEFAULT_API_BASE_URL,
  getApiToken,
  setRuntimeApiToken,
} from "@/lib/api";
import { useSystemStore } from "@/store/systemStore";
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
import { Input } from "@/components/ui/input";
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

interface SettingsResponse {
  runtime: Record<string, unknown>;
  system: Record<string, unknown>;
  llm_configured: boolean;
  cent_locked: boolean;
  standard_locked: boolean;
}

interface AuthStatusResponse {
  auth_required_for_mutations: boolean;
  scheme: string;
  env_token_configured: boolean;
  local_token_file_exists: boolean;
  local_token_file_path: string;
}

interface WizardStatusResponse {
  wizard_completed: boolean;
  steps: Record<string, boolean>;
  active_mode: string;
  dataset_count: number;
}

interface BackupResult {
  ok: boolean;
  backup_file: string;
  backup_path: string;
  size_bytes: number;
  created_at: string;
}

function maskTokenPreview(token: string | null): string {
  if (!token) return "Not set";
  if (token.length <= 6) return "••••••";
  return `••••••${token.slice(-4)}`;
}

function errText(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.status === 401 || err.status === 403) {
      return `${err.message} (Save a valid Bearer Token above first.)`;
    }
    return err.message;
  }
  return err instanceof Error ? err.message : "Operation failed";
}

export default function SettingsPage() {
  const queryClient = useQueryClient();

  const lowPerformanceMode = useSystemStore((s) => s.lowPerformanceMode);
  const setLowPerformanceMode = useSystemStore((s) => s.setLowPerformanceMode);
  const officeCanvasEnabled = useSystemStore((s) => s.officeCanvasEnabled);
  const setOfficeCanvasEnabled = useSystemStore((s) => s.setOfficeCanvasEnabled);
  const setWizardOpen = useSystemStore((s) => s.setWizardOpen);
  const setStoreApiToken = useSystemStore((s) => s.setApiToken);

  const [tokenInput, setTokenInput] = React.useState("");
  const [tokenConfigured, setTokenConfigured] = React.useState(false);
  const [tokenPreview, setTokenPreview] = React.useState("Not set");
  const [tokenNotice, setTokenNotice] = React.useState<string | null>(null);

  const [lastBackup, setLastBackup] = React.useState<BackupResult | null>(null);
  const [restorePath, setRestorePath] = React.useState("");
  const [restoreConfirmOpen, setRestoreConfirmOpen] = React.useState(false);
  const [restoreNotice, setRestoreNotice] = React.useState<string | null>(null);

  React.useEffect(() => {
    const existing = getApiToken();
    setTokenConfigured(Boolean(existing));
    setTokenPreview(maskTokenPreview(existing));
  }, []);

  const settingsQuery = useQuery({
    queryKey: ["settings", "main"],
    queryFn: () => apiRequest<SettingsResponse>("/settings"),
  });

  const authStatusQuery = useQuery({
    queryKey: ["settings", "auth-status"],
    queryFn: () => apiRequest<AuthStatusResponse>("/auth/status"),
  });

  const wizardQuery = useQuery({
    queryKey: ["settings", "wizard-status"],
    queryFn: () => apiRequest<WizardStatusResponse>("/settings/wizard-status"),
  });

  const backupMutation = useMutation({
    mutationFn: () => apiRequest<BackupResult>("/settings/backup", { method: "POST" }),
    onSuccess: (res) => {
      setLastBackup(res);
      setRestorePath(res.backup_path);
    },
  });

  const restoreMutation = useMutation({
    mutationFn: (backupPath: string) =>
      apiRequest<{ ok: boolean; restored_from: string; restored_at: string }>(
        "/settings/restore",
        {
          method: "POST",
          body: { backup_path: backupPath.trim() },
        }
      ),
    onSuccess: (res) => {
      setRestoreConfirmOpen(false);
      setRestoreNotice(`Restored SQLite database from ${res.restored_from} (${formatUTC(res.restored_at)}).`);
      void queryClient.invalidateQueries();
    },
  });

  const handleSaveToken = () => {
    const cleaned = tokenInput.trim();
    if (!cleaned) return;
    setRuntimeApiToken(cleaned);
    setStoreApiToken(cleaned);
    setTokenConfigured(true);
    setTokenPreview(maskTokenPreview(cleaned));
    // Clear raw token draft immediately from UI state
    setTokenInput("");
    setTokenNotice("Bearer token saved to browser localStorage.");
    void queryClient.invalidateQueries({ queryKey: ["settings", "auth-status"] });
  };

  const handleClearToken = () => {
    setRuntimeApiToken(null);
    setStoreApiToken(null);
    setTokenInput("");
    setTokenConfigured(false);
    setTokenPreview("Not set");
    setTokenNotice("Bearer token cleared from browser localStorage.");
  };

  const sysEntries = React.useMemo(
    () => Object.entries(settingsQuery.data?.system ?? {}),
    [settingsQuery.data]
  );

  const runtimeEntries = React.useMemo(
    () => Object.entries(settingsQuery.data?.runtime ?? {}),
    [settingsQuery.data]
  );

  return (
    <div className="mx-auto flex max-w-[1400px] flex-col gap-5 p-4 lg:p-6">
      {/* Header */}
      <div className="flex flex-col gap-3 border-b border-[#25334a] pb-4 lg:flex-row lg:items-center lg:justify-between">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <Settings className="h-5 w-5 text-[#14b8a6]" />
            <h1 className="text-xl font-semibold tracking-tight text-[#e5edf8]">
              Settings
            </h1>
            <Badge variant="emerald">
              <ShieldCheck className="h-3 w-3" />
              Local Token Vault
            </Badge>
          </div>
          <p className="text-xs text-[#8fa1bb]">
            API connectivity, local Bearer token authentication, performance modes, setup wizard, database backups, and environment diagnostics.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="secondary"
            size="sm"
            onClick={() => setWizardOpen(true)}
          >
            <Sparkles className="h-3.5 w-3.5" />
            Launch Setup Wizard
          </Button>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => {
              void settingsQuery.refetch();
              void authStatusQuery.refetch();
              void wizardQuery.refetch();
            }}
          >
            <RefreshCw
              className={cn("h-3.5 w-3.5", settingsQuery.isFetching && "animate-spin")}
            />
          </Button>
        </div>
      </div>

      {/* API Connection & Bearer Token */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <KeyRound className="h-4 w-4 text-[#14b8a6]" />
              Backend API & Bearer Token
            </CardTitle>
            <CardDescription>
              Required to authorize state-changing actions (agent edits, LLM config, QA runs, backups). Saved locally via localStorage — never logged or displayed in plain text.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="rounded-md border border-[#25334a] bg-[#0b111c] p-3 text-xs">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[#8fa1bb]">Backend API Base URL</span>
                <Badge variant={settingsQuery.isError ? "crimson" : "emerald"}>
                  {settingsQuery.isError ? "UNREACHABLE" : "CONFIGURED"}
                </Badge>
              </div>
              <p className="font-mono-num mt-1 break-all text-[#e5edf8]">
                {DEFAULT_API_BASE_URL}
              </p>
            </div>

            <div className="space-y-2">
              <div className="flex items-center justify-between text-xs">
                <span className="font-medium text-[#8fa1bb]">
                  Local Bearer Token
                </span>
                <Badge variant={tokenConfigured ? "teal" : "outline"} className="font-mono-num">
                  {tokenConfigured ? `Active: ${tokenPreview}` : "Not Set"}
                </Badge>
              </div>
              <div className="flex gap-2">
                <Input
                  type="password"
                  autoComplete="new-password"
                  placeholder="Paste NEXUS Bearer token..."
                  value={tokenInput}
                  onChange={(e) => setTokenInput(e.target.value)}
                />
                <Button
                  size="sm"
                  disabled={!tokenInput.trim()}
                  onClick={handleSaveToken}
                >
                  <Save className="h-3.5 w-3.5" />
                  Save
                </Button>
                <Button
                  variant="danger"
                  size="sm"
                  disabled={!tokenConfigured}
                  onClick={handleClearToken}
                >
                  <Trash2 className="h-3.5 w-3.5" />
                  Clear
                </Button>
              </div>
            </div>

            {tokenNotice && (
              <Alert variant="success" title="Token updated">
                {tokenNotice}
              </Alert>
            )}

            {authStatusQuery.data && (
              <div className="grid grid-cols-2 gap-2 text-[11px]">
                <div className="rounded border border-[#25334a] bg-[#0b111c] p-2.5">
                  <div className="text-[#8fa1bb]">Env Token Configured</div>
                  <div className="font-mono-num mt-0.5 font-semibold text-[#e5edf8]">
                    {authStatusQuery.data.env_token_configured ? "YES" : "NO"}
                  </div>
                </div>
                <div className="rounded border border-[#25334a] bg-[#0b111c] p-2.5">
                  <div className="text-[#8fa1bb]">Local Token File</div>
                  <div className="font-mono-num mt-0.5 font-semibold text-[#e5edf8]">
                    {authStatusQuery.data.local_token_file_exists ? "EXISTS" : "MISSING"}
                  </div>
                </div>
              </div>
            )}
          </CardContent>
        </Card>

        {/* Display & Performance Toggles + Wizard */}
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Monitor className="h-4 w-4 text-[#14b8a6]" />
              Interface Performance & Setup
            </CardTitle>
            <CardDescription>
              Client-side rendering toggles and First-Run Setup Wizard checklist.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="flex items-center justify-between rounded-md border border-[#25334a] bg-[#0b111c] px-4 py-3">
              <div className="space-y-0.5">
                <p className="text-sm font-medium text-[#e5edf8]">
                  Low Performance Mode
                </p>
                <p className="text-xs text-[#8fa1bb]">
                  Reduces animation overhead and automatically disables the PixiJS Virtual Office canvas.
                </p>
              </div>
              <Switch
                checked={lowPerformanceMode}
                onCheckedChange={setLowPerformanceMode}
              />
            </div>

            <div className="flex items-center justify-between rounded-md border border-[#25334a] bg-[#0b111c] px-4 py-3">
              <div className="space-y-0.5">
                <p className="text-sm font-medium text-[#e5edf8]">
                  Virtual Office Canvas
                </p>
                <p className="text-xs text-[#8fa1bb]">
                  Enable real-time 2D PixiJS command floor visualization at /office.
                </p>
              </div>
              <Switch
                checked={officeCanvasEnabled}
                onCheckedChange={setOfficeCanvasEnabled}
              />
            </div>

            <div className="rounded-md border border-[#25334a] bg-[#0b111c] p-3.5">
              <div className="mb-2 flex items-center justify-between">
                <span className="text-xs font-semibold text-[#e5edf8]">
                  First-Run Setup Readiness
                </span>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => setWizardOpen(true)}
                >
                  <Sparkles className="h-3.5 w-3.5" />
                  Open Wizard
                </Button>
              </div>
              {wizardQuery.data ? (
                <div className="grid grid-cols-2 gap-1.5 text-[11px]">
                  {Object.entries(wizardQuery.data.steps ?? {}).map(([step, ok]) => (
                    <div key={step} className="flex items-center gap-1.5">
                      <CheckCircle2
                        className={cn(
                          "h-3.5 w-3.5 shrink-0",
                          ok ? "text-[#10b981]" : "text-[#8fa1bb]/50"
                        )}
                      />
                      <span className="truncate text-[#8fa1bb]">
                        {step.replaceAll("_", " ")}
                      </span>
                    </div>
                  ))}
                </div>
              ) : (
                <p className="text-xs text-[#8fa1bb]">
                  Wizard status unavailable while backend is offline.
                </p>
              )}
            </div>
          </CardContent>
        </Card>
      </div>

      {/* Database Backup & Restore */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Database className="h-4 w-4 text-[#14b8a6]" />
            SQLite Backup & Restore
          </CardTitle>
          <CardDescription>
            Creates atomic SQLite snapshots inside the backend managed backups directory. Restores are restricted to that directory only.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          {backupMutation.isError && (
            <Alert variant="danger" title="Backup failed">
              {errText(backupMutation.error)}
            </Alert>
          )}
          {restoreMutation.isError && (
            <Alert variant="danger" title="Restore failed">
              {errText(restoreMutation.error)}
            </Alert>
          )}
          {restoreNotice && (
            <Alert variant="success" title="Database restored">
              {restoreNotice}
            </Alert>
          )}

          <div className="flex flex-wrap items-center gap-3">
            <Button
              onClick={() => backupMutation.mutate()}
              disabled={backupMutation.isPending}
            >
              <Database className="h-4 w-4" />
              {backupMutation.isPending ? "Creating Backup..." : "Create SQLite Backup"}
            </Button>
            {lastBackup && (
              <div className="font-mono-num text-xs text-[#6ee7b7]">
                Saved {lastBackup.backup_file} (
                {(lastBackup.size_bytes / 1024).toFixed(1)} KB)
              </div>
            )}
          </div>

          <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
            <Input
              className="font-mono-num flex-1"
              value={restorePath}
              onChange={(e) => setRestorePath(e.target.value)}
              placeholder="Managed backup path (e.g. /.../backups/nexus_backup_YYYYMMDD_HHMMSS.db)"
            />
            <Button
              variant="danger"
              disabled={!restorePath.trim() || restoreMutation.isPending}
              onClick={() => setRestoreConfirmOpen(true)}
            >
              <RotateCcw className="h-4 w-4" />
              Restore Backup
            </Button>
          </div>
        </CardContent>
      </Card>

      {/* Environment Status */}
      <Card>
        <CardHeader>
          <CardTitle>Environment Status</CardTitle>
          <CardDescription>
            Redacted runtime and system configuration from GET /api/v1/settings.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {settingsQuery.isLoading ? (
            <div className="space-y-2">
              <Skeleton className="h-10 w-full" />
              <Skeleton className="h-10 w-full" />
            </div>
          ) : settingsQuery.isError ? (
            <Alert variant="warning" title="Unable to load backend environment status">
              {errText(settingsQuery.error)}
            </Alert>
          ) : (
            <div className="space-y-4">
              <div className="flex flex-wrap gap-2">
                <Badge
                  variant={settingsQuery.data?.llm_configured ? "emerald" : "amber"}
                >
                  LLM Key: {settingsQuery.data?.llm_configured ? "Configured" : "Missing"}
                </Badge>
                <Badge
                  variant={settingsQuery.data?.cent_locked ? "emerald" : "crimson"}
                >
                  Live Cent: {settingsQuery.data?.cent_locked ? "LOCKED" : "UNLOCKED"}
                </Badge>
                <Badge
                  variant={settingsQuery.data?.standard_locked ? "emerald" : "crimson"}
                >
                  Live Standard: {settingsQuery.data?.standard_locked ? "LOCKED" : "UNLOCKED"}
                </Badge>
              </div>

              <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Runtime Key</TableHead>
                      <TableHead>Value</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {runtimeEntries.map(([k, v]) => (
                      <TableRow key={k}>
                        <TableCell className="font-mono-num text-[#8fa1bb]">{k}</TableCell>
                        <TableCell className="font-mono-num text-[#e5edf8]">
                          {typeof v === "object" ? JSON.stringify(v) : String(v)}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>

                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>System Key</TableHead>
                      <TableHead>Value</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {sysEntries.map(([k, v]) => (
                      <TableRow key={k}>
                        <TableCell className="font-mono-num text-[#8fa1bb]">{k}</TableCell>
                        <TableCell className="font-mono-num break-all text-[#e5edf8]">
                          {typeof v === "object" ? JSON.stringify(v) : String(v)}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            </div>
          )}
        </CardContent>
      </Card>

      {/* Restore Confirmation Dialog */}
      <Dialog open={restoreConfirmOpen} onOpenChange={setRestoreConfirmOpen}>
        <DialogContent onClose={() => setRestoreConfirmOpen(false)}>
          <DialogHeader>
            <DialogTitle>Confirm SQLite Database Restore</DialogTitle>
            <DialogDescription>
              This replaces the active SQLite database with the selected backup snapshot and re-initializes the connection pool.
            </DialogDescription>
          </DialogHeader>
          <DialogBody>
            <div className="rounded-md border border-[#ef4444]/40 bg-[#ef4444]/10 p-3 font-mono text-xs text-[#fecaca]">
              {restorePath}
            </div>
          </DialogBody>
          <DialogFooter>
            <Button
              variant="outline"
              size="sm"
              onClick={() => setRestoreConfirmOpen(false)}
            >
              Cancel
            </Button>
            <Button
              variant="danger"
              size="sm"
              disabled={restoreMutation.isPending}
              onClick={() => restoreMutation.mutate(restorePath)}
            >
              {restoreMutation.isPending ? "Restoring..." : "Confirm Restore"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

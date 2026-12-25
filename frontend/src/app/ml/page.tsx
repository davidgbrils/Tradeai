"use client";

import * as React from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  BrainCircuit,
  CheckCircle2,
  KeyRound,
  Play,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  TriangleAlert,
} from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { ApiError, apiRequest } from "@/lib/api";
import type { Timeframe } from "@/lib/types";
import { cn, formatUTC } from "@/lib/utils";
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

interface CalibrationPoint {
  prob_pred?: number;
  prob_true?: number;
  mean_predicted_value?: number;
  fraction_of_positives?: number;
}

interface MLModelItem {
  model_id: string;
  model_name: string;
  version: string;
  model_type: string;
  symbol: string;
  timeframe: Timeframe;
  status: string;
  promotion_status?: "CHALLENGER" | "CHAMPION" | "ARCHIVED";
  dataset_source: string;
  feature_columns: string[];
  train_metrics: Record<string, number | null | undefined>;
  validation_metrics: Record<string, number | null | undefined>;
  test_metrics?: Record<string, number | null | undefined>;
  feature_importances?: Record<string, number>;
  calibration_curve?: CalibrationPoint[];
  hyperparameters?: Record<string, unknown>;
  leakage_checked?: boolean;
  approved_by?: string | null;
  created_at: string;
}

interface DriftReport {
  report_id: string;
  model_id: string;
  symbol: string;
  evaluated_at: string;
  psi_score: number;
  ks_statistic: number | null;
  feature_drifts: Record<string, number>;
  drift_detected: boolean;
  severity: "LOW" | "MODERATE" | "HIGH";
  recommendation: string;
}

interface CompareResponse {
  compared_count: number;
  metric_basis: string;
  best_statistical_model_id: string;
  auto_promoted: boolean;
  accuracy_profitability_note?: string;
  ranking: Array<{
    rank: number;
    model_id: string;
    model_name: string;
    version: string;
    model_type: string;
    symbol: string;
    timeframe: string;
    promotion_status: string;
    test_brier_score: number | null;
    test_roc_auc: number | null;
    test_log_loss: number | null;
    test_ece: number | null;
    test_accuracy: number | null;
    wf_brier_mean?: number | null;
    wf_roc_auc_mean?: number | null;
    top_features?: Array<[string, number]>;
  }>;
}

const SYMBOLS = ["EURUSD", "GBPUSD", "USDJPY", "XAUUSD"] as const;
const TIMEFRAMES: Timeframe[] = ["M5", "M15", "M30", "H1", "H4", "D1"];
const MODEL_TYPES = [
  { value: "logistic_regression", label: "Logistic Regression (Baseline)" },
  { value: "random_forest", label: "Random Forest Classifier" },
  { value: "xgboost", label: "XGBoost Classifier" },
] as const;

function resolvePromotionStatus(
  m: MLModelItem
): "CHALLENGER" | "CHAMPION" | "ARCHIVED" {
  if (m.promotion_status) return m.promotion_status;
  if (m.status === "ACTIVE") return "CHAMPION";
  if (m.status === "ARCHIVED") return "ARCHIVED";
  return "CHALLENGER";
}

function promotionBadgeVariant(status: string): BadgeVariant {
  if (status === "CHAMPION") return "emerald";
  if (status === "ARCHIVED") return "outline";
  return "amber";
}

function extractMetric(
  m: MLModelItem,
  key: "brier_score" | "roc_auc" | "log_loss" | "ece" | "accuracy"
): number | null {
  const fromTest = m.test_metrics?.[key];
  if (typeof fromTest === "number" && Number.isFinite(fromTest)) return fromTest;
  const fromValTest = m.validation_metrics?.[`test_${key}`];
  if (typeof fromValTest === "number" && Number.isFinite(fromValTest)) {
    return fromValTest;
  }
  const fromVal = m.validation_metrics?.[key];
  if (typeof fromVal === "number" && Number.isFinite(fromVal)) return fromVal;
  return null;
}

function fmtMetric(val: number | null | undefined, digits = 4): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return "—";
  return val.toFixed(digits);
}

export default function MLPage() {
  const queryClient = useQueryClient();

  // Training form
  const [modelName, setModelName] = React.useState("eurusd_m15_rf");
  const [modelType, setModelType] = React.useState<string>("random_forest");
  const [symbol, setSymbol] = React.useState("EURUSD");
  const [timeframe, setTimeframe] = React.useState<Timeframe>("M15");
  const [barLimit, setBarLimit] = React.useState("600");
  const [horizonBars, setHorizonBars] = React.useState("8");
  const [tpAtrMult, setTpAtrMult] = React.useState("2.0");
  const [slAtrMult, setSlAtrMult] = React.useState("1.0");

  // Selection, comparison & promote dialog
  const [selectedModelId, setSelectedModelId] = React.useState<string | null>(
    null
  );
  const [compareIds, setCompareIds] = React.useState<string[]>([]);
  const [compareResult, setCompareResult] =
    React.useState<CompareResponse | null>(null);

  const [promoteOpen, setPromoteOpen] = React.useState(false);
  const [approvedBy, setApprovedBy] = React.useState("");
  const [promoteReason, setPromoteReason] = React.useState("");

  const [authMessage, setAuthMessage] = React.useState<string | null>(null);
  const [actionMessage, setActionMessage] = React.useState<{
    tone: "success" | "danger";
    text: string;
  } | null>(null);

  const modelsQuery = useQuery({
    queryKey: ["ml", "models"],
    queryFn: () => apiRequest<MLModelItem[]>("/ml/models"),
  });

  const models = React.useMemo(
    () => modelsQuery.data ?? [],
    [modelsQuery.data]
  );

  React.useEffect(() => {
    if (!selectedModelId && models.length > 0) {
      const first = models[0];
      if (first) setSelectedModelId(first.model_id);
    }
  }, [selectedModelId, models]);

  const selectedModel = React.useMemo(
    () => models.find((m) => m.model_id === selectedModelId) ?? null,
    [models, selectedModelId]
  );

  const driftQuery = useQuery({
    queryKey: ["ml", "drift", selectedModelId],
    queryFn: () =>
      apiRequest<DriftReport>(
        `/ml/models/${encodeURIComponent(selectedModelId ?? "")}/drift`,
        { query: { limit: 250 } }
      ),
    enabled: Boolean(selectedModelId),
    retry: false,
  });

  const handleApiError = (err: unknown, context: string) => {
    if (err instanceof ApiError && (err.status === 401 || err.status === 403)) {
      setAuthMessage(
        `Authentication required (HTTP ${err.status}): Save your NEXUS Bearer API token in Settings (localStorage key "nexus_api_token") to ${context}.`
      );
      setActionMessage(null);
    } else {
      setActionMessage({
        tone: "danger",
        text: err instanceof Error ? err.message : `Failed to ${context}.`,
      });
    }
  };

  const trainMutation = useMutation({
    mutationFn: () =>
      apiRequest<MLModelItem>("/ml/train", {
        method: "POST",
        body: {
          model_name: modelName.trim() || `${symbol.toLowerCase()}_${timeframe.toLowerCase()}_${modelType}`,
          model_type: modelType,
          symbol,
          timeframe,
          limit: Math.min(5000, Math.max(120, Number(barLimit) || 600)),
          horizon_bars: Math.min(200, Math.max(1, Number(horizonBars) || 8)),
          tp_atr_mult: Math.max(0.2, Number(tpAtrMult) || 2.0),
          sl_atr_mult: Math.max(0.2, Number(slAtrMult) || 1.0),
          hyperparameters: {},
        },
        timeoutMs: 120_000,
      }),
    onSuccess: (created) => {
      setAuthMessage(null);
      setActionMessage({
        tone: "success",
        text: `Trained ${created.model_id} (${created.model_type}) — registered as CHALLENGER (never auto-promoted).`,
      });
      setSelectedModelId(created.model_id);
      void queryClient.invalidateQueries({ queryKey: ["ml", "models"] });
    },
    onError: (err) => handleApiError(err, "train ML models"),
  });

  const compareMutation = useMutation({
    mutationFn: () => {
      const ids =
        compareIds.length > 0
          ? compareIds
          : models.map((m) => m.model_id);
      if (ids.length === 0) {
        throw new Error("No registered models available to compare.");
      }
      return apiRequest<CompareResponse>("/ml/compare", {
        method: "POST",
        body: { model_ids: ids },
      });
    },
    onSuccess: (res) => {
      setAuthMessage(null);
      setActionMessage(null);
      setCompareResult(res);
    },
    onError: (err) => handleApiError(err, "compare ML models"),
  });

  const promoteMutation = useMutation({
    mutationFn: () => {
      const approver = approvedBy.trim();
      if (!selectedModelId) throw new Error("No model selected.");
      if (!approver) {
        throw new Error("approved_by is required for Champion promotion.");
      }
      return apiRequest<MLModelItem>(
        `/ml/models/${encodeURIComponent(selectedModelId)}/promote`,
        {
          method: "POST",
          body: {
            reason: `approved_by=${approver}; ${promoteReason.trim() || "operator_promotion"}`,
          },
        }
      );
    },
    onSuccess: (updated) => {
      setAuthMessage(null);
      setPromoteOpen(false);
      setPromoteReason("");
      setActionMessage({
        tone: "success",
        text: `Promoted ${updated.model_id} to CHAMPION with explicit operator approval (${approvedBy.trim()}).`,
      });
      void queryClient.invalidateQueries({ queryKey: ["ml", "models"] });
    },
    onError: (err) => handleApiError(err, "promote ML model"),
  });

  const featureImportanceData = React.useMemo(() => {
    if (!selectedModel) return [];
    const direct = selectedModel.feature_importances;
    if (direct && Object.keys(direct).length > 0) {
      return Object.entries(direct)
        .sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]))
        .slice(0, 12)
        .map(([feature, importance]) => ({
          feature,
          importance: Number(importance.toFixed(4)),
        }));
    }
    const fromCompare = compareResult?.ranking.find(
      (r) => r.model_id === selectedModel.model_id
    )?.top_features;
    if (fromCompare && fromCompare.length > 0) {
      return fromCompare.map(([feature, importance]) => ({
        feature,
        importance: Number(Number(importance).toFixed(4)),
      }));
    }
    return [];
  }, [selectedModel, compareResult]);

  const calibrationData = React.useMemo(() => {
    const curve = selectedModel?.calibration_curve ?? [];
    if (curve.length === 0) return [];
    return curve
      .map((pt) => {
        const pred = pt.prob_pred ?? pt.mean_predicted_value;
        const actual = pt.prob_true ?? pt.fraction_of_positives;
        if (typeof pred !== "number" || typeof actual !== "number") return null;
        return {
          predicted: Number(pred.toFixed(3)),
          observed: Number(actual.toFixed(3)),
          ideal: Number(pred.toFixed(3)),
        };
      })
      .filter((x): x is { predicted: number; observed: number; ideal: number } => x !== null);
  }, [selectedModel]);

  const driftChartData = React.useMemo(() => {
    const map = driftQuery.data?.feature_drifts ?? {};
    return Object.entries(map)
      .sort((a, b) => b[1] - a[1])
      .slice(0, 12)
      .map(([feature, psi]) => ({
        feature,
        psi: Number(psi.toFixed(4)),
      }));
  }, [driftQuery.data]);

  const toggleCompare = (id: string) => {
    setCompareIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]
    );
  };

  return (
    <div className="space-y-5 p-4 sm:p-6">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <BrainCircuit className="h-5 w-5 text-[#14b8a6]" />
            <h1 className="text-xl font-semibold tracking-tight text-[#e5edf8]">
              Machine Learning Lab
            </h1>
            <Badge variant="outline">B08 NEURON</Badge>
            <Badge variant="amber">SYNTHETIC_SEED_DATA</Badge>
          </div>
          <p className="mt-1 text-xs text-[#8fa1bb]">
            Leak-free purged chronological ML training, calibration diagnostics, PSI drift monitoring, and human-approved Champion/Challenger promotion.
          </p>
        </div>

        <Button
          variant="outline"
          size="sm"
          onClick={() => void modelsQuery.refetch()}
          disabled={modelsQuery.isFetching}
        >
          <RefreshCw
            className={cn("h-3.5 w-3.5", modelsQuery.isFetching && "animate-spin")}
          />
          Refresh Models
        </Button>
      </div>

      {/* Explicit Governance Banner */}
      <Alert
        variant="warning"
        title="Champion/Challenger Governance & Statistical Honesty"
      >
        Every newly trained model ALWAYS registers as{" "}
        <span className="font-mono font-semibold text-[#fcd34d]">
          CHALLENGER
        </span>{" "}
        and <strong>NEVER auto-promotes</strong>. Promoting a model to{" "}
        <span className="font-mono font-semibold text-[#6ee7b7]">
          CHAMPION
        </span>{" "}
        requires explicit human sign-off (<span className="font-mono">approved_by</span>).{" "}
        <strong>Accuracy ≠ Profitability:</strong> ROC-AUC, Brier score, log loss,
        and ECE measure statistical calibration only and do not guarantee live trading edge.
      </Alert>

      {authMessage && (
        <Alert variant="danger" title="Operator Authentication Required">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <span>{authMessage}</span>
            <Link href="/settings">
              <Button variant="outline" size="sm">
                <KeyRound className="h-3.5 w-3.5" />
                Open Settings
              </Button>
            </Link>
          </div>
        </Alert>
      )}

      {actionMessage && (
        <Alert
          variant={actionMessage.tone === "success" ? "success" : "danger"}
        >
          {actionMessage.text}
        </Alert>
      )}

      {/* Training Form */}
      <Card>
        <CardHeader className="py-3.5">
          <CardTitle>Train New Challenger Model</CardTitle>
          <CardDescription>
            POST /api/v1/ml/train · Strict SL-first conservative triple-barrier labels with timestamp purging & embargo
          </CardDescription>
        </CardHeader>
        <CardContent className="p-4">
          <form
            className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4"
            onSubmit={(e) => {
              e.preventDefault();
              trainMutation.mutate();
            }}
          >
            <div>
              <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                Model Name
              </label>
              <Input
                value={modelName}
                onChange={(e) => setModelName(e.target.value)}
                placeholder="eurusd_m15_rf"
                className="font-mono text-xs"
              />
            </div>

            <div>
              <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                Algorithm
              </label>
              <Select
                value={modelType}
                onChange={(e) => setModelType(e.target.value)}
              >
                {MODEL_TYPES.map((mt) => (
                  <option key={mt.value} value={mt.value}>
                    {mt.label}
                  </option>
                ))}
              </Select>
            </div>

            <div>
              <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                Symbol
              </label>
              <Select value={symbol} onChange={(e) => setSymbol(e.target.value)}>
                {SYMBOLS.map((s) => (
                  <option key={s} value={s}>
                    {s}
                  </option>
                ))}
              </Select>
            </div>

            <div>
              <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                Timeframe
              </label>
              <Select
                value={timeframe}
                onChange={(e) => setTimeframe(e.target.value as Timeframe)}
              >
                {TIMEFRAMES.map((tf) => (
                  <option key={tf} value={tf}>
                    {tf}
                  </option>
                ))}
              </Select>
            </div>

            <div>
              <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                Bar Limit
              </label>
              <Input
                type="number"
                min="120"
                max="5000"
                value={barLimit}
                onChange={(e) => setBarLimit(e.target.value)}
                className="font-mono-num"
              />
            </div>

            <div>
              <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                Horizon (bars)
              </label>
              <Input
                type="number"
                min="1"
                max="200"
                value={horizonBars}
                onChange={(e) => setHorizonBars(e.target.value)}
                className="font-mono-num"
              />
            </div>

            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                  TP ATR×
                </label>
                <Input
                  type="number"
                  min="0.5"
                  step="0.1"
                  value={tpAtrMult}
                  onChange={(e) => setTpAtrMult(e.target.value)}
                  className="font-mono-num"
                />
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                  SL ATR×
                </label>
                <Input
                  type="number"
                  min="0.5"
                  step="0.1"
                  value={slAtrMult}
                  onChange={(e) => setSlAtrMult(e.target.value)}
                  className="font-mono-num"
                />
              </div>
            </div>

            <div className="flex items-end">
              <Button
                type="submit"
                className="w-full"
                disabled={trainMutation.isPending}
              >
                <Play className="h-3.5 w-3.5" />
                {trainMutation.isPending ? "Training..." : "Train Challenger"}
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>

      {/* Models Registry & Selected Inspector */}
      <div className="grid items-start gap-4 xl:grid-cols-12">
        <Card className="xl:col-span-5 overflow-hidden">
          <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2 py-3">
            <div>
              <CardTitle>Registered Models ({models.length})</CardTitle>
              <CardDescription>
                GET /api/v1/ml/models · Check models to compare
              </CardDescription>
            </div>
            <Button
              variant="secondary"
              size="sm"
              disabled={compareMutation.isPending || models.length === 0}
              onClick={() => compareMutation.mutate()}
            >
              Compare {compareIds.length > 0 ? `(${compareIds.length})` : "All"}
            </Button>
          </CardHeader>

          {modelsQuery.isLoading ? (
            <CardContent className="space-y-2.5 p-4">
              {Array.from({ length: 4 }).map((_, i) => (
                <Skeleton key={i} className="h-14 w-full" />
              ))}
            </CardContent>
          ) : modelsQuery.isError ? (
            <CardContent className="p-4">
              <Alert variant="danger" title="Failed to Load Model Registry">
                {modelsQuery.error instanceof Error
                  ? modelsQuery.error.message
                  : "Unable to contact /api/v1/ml/models."}
              </Alert>
            </CardContent>
          ) : models.length === 0 ? (
            <CardContent className="p-4">
              <EmptyState
                title="No registered models"
                description="Train a Logistic Regression, Random Forest, or XGBoost baseline above. Newly trained models always appear as CHALLENGER."
              />
            </CardContent>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead className="w-8" />
                  <TableHead>Model</TableHead>
                  <TableHead>Role</TableHead>
                  <TableHead className="text-right">Brier / AUC</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {models.map((m) => {
                  const role = resolvePromotionStatus(m);
                  const brier = extractMetric(m, "brier_score");
                  const auc = extractMetric(m, "roc_auc");
                  const selected = selectedModelId === m.model_id;
                  return (
                    <TableRow
                      key={m.model_id}
                      data-state={selected ? "selected" : undefined}
                      onClick={() => setSelectedModelId(m.model_id)}
                      className={cn(
                        "cursor-pointer",
                        selected && "bg-[#172133]"
                      )}
                    >
                      <TableCell onClick={(e) => e.stopPropagation()}>
                        <input
                          type="checkbox"
                          checked={compareIds.includes(m.model_id)}
                          onChange={() => toggleCompare(m.model_id)}
                          aria-label={`Select ${m.model_id} for comparison`}
                          className="accent-[#14b8a6]"
                        />
                      </TableCell>
                      <TableCell>
                        <div className="font-medium text-[#e5edf8]">
                          {m.model_name}
                        </div>
                        <div className="font-mono-num text-[10px] text-[#8fa1bb]">
                          {m.model_type} · {m.symbol} {m.timeframe} · v{m.version}
                        </div>
                      </TableCell>
                      <TableCell>
                        <Badge variant={promotionBadgeVariant(role)}>
                          {role}
                        </Badge>
                      </TableCell>
                      <TableCell className="font-mono-num text-right text-[11px]">
                        <div className="text-[#e5edf8]">
                          {fmtMetric(brier, 4)}
                        </div>
                        <div className="text-[#8fa1bb]">
                          AUC {fmtMetric(auc, 3)}
                        </div>
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          )}
        </Card>

        {/* Inspector */}
        <div className="space-y-4 xl:col-span-7">
          {!selectedModel ? (
            <EmptyState
              title="Select a model to inspect"
              description="Choose any registered model to review Brier/ROC-AUC/Log Loss/ECE metrics, feature importance, calibration curve, PSI drift monitor, and promotion controls."
            />
          ) : (
            <>
              {/* Model Header & Promote */}
              <Card>
                <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3 py-4">
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <CardTitle className="text-base">
                        {selectedModel.model_name}
                      </CardTitle>
                      <Badge
                        variant={promotionBadgeVariant(
                          resolvePromotionStatus(selectedModel)
                        )}
                      >
                        {resolvePromotionStatus(selectedModel)}
                      </Badge>
                      {selectedModel.leakage_checked ? (
                        <Badge variant="emerald">
                          <ShieldCheck className="h-3 w-3" />
                          LEAKAGE CHECKED
                        </Badge>
                      ) : (
                        <Badge variant="crimson">
                          <ShieldAlert className="h-3 w-3" />
                          UNCHECKED
                        </Badge>
                      )}
                      <Badge variant="amber">
                        {selectedModel.dataset_source}
                      </Badge>
                    </div>
                    <CardDescription className="font-mono-num">
                      {selectedModel.model_id} · {selectedModel.model_type} ·{" "}
                      {selectedModel.symbol} {selectedModel.timeframe} ·{" "}
                      {formatUTC(selectedModel.created_at, {
                        includeSeconds: false,
                      })}
                    </CardDescription>
                  </div>

                  {resolvePromotionStatus(selectedModel) !== "CHAMPION" && (
                    <Button
                      variant="success"
                      size="sm"
                      onClick={() => setPromoteOpen(true)}
                    >
                      <CheckCircle2 className="h-3.5 w-3.5" />
                      Promote to Champion
                    </Button>
                  )}
                </CardHeader>

                <CardContent className="grid grid-cols-2 gap-3 p-4 sm:grid-cols-5">
                  {[
                    {
                      label: "Brier Score",
                      val: fmtMetric(extractMetric(selectedModel, "brier_score")),
                      note: "Lower is better",
                    },
                    {
                      label: "ROC-AUC",
                      val: fmtMetric(extractMetric(selectedModel, "roc_auc")),
                      note: "Statistical rank only",
                    },
                    {
                      label: "Log Loss",
                      val: fmtMetric(extractMetric(selectedModel, "log_loss")),
                      note: "Lower is better",
                    },
                    {
                      label: "ECE",
                      val: fmtMetric(extractMetric(selectedModel, "ece")),
                      note: "Calibration error",
                    },
                    {
                      label: "Accuracy",
                      val: fmtMetric(extractMetric(selectedModel, "accuracy")),
                      note: "NOT profitability!",
                    },
                  ].map((m) => (
                    <div
                      key={m.label}
                      className="rounded-md border border-[#25334a] bg-[#0e1522] p-2.5"
                    >
                      <div className="text-[10px] uppercase tracking-wider text-[#8fa1bb]">
                        {m.label}
                      </div>
                      <div className="font-mono-num mt-1 text-lg font-semibold text-[#e5edf8]">
                        {m.val}
                      </div>
                      <div className="text-[10px] text-[#8fa1bb]">{m.note}</div>
                    </div>
                  ))}
                </CardContent>
              </Card>

              {/* Feature Importance & Calibration Charts */}
              <div className="grid gap-4 lg:grid-cols-2">
                <Card>
                  <CardHeader className="py-3">
                    <CardTitle>Feature Importance</CardTitle>
                    <CardDescription>
                      Top causal features contributing to predictions
                    </CardDescription>
                  </CardHeader>
                  <CardContent className="h-60 p-3">
                    {featureImportanceData.length === 0 ? (
                      <div className="flex h-full flex-col justify-center space-y-2 p-2">
                        <p className="text-xs text-[#8fa1bb]">
                          Importance weights were not returned in the summary DTO. Click{" "}
                          <span className="font-medium text-[#e5edf8]">
                            Compare
                          </span>{" "}
                          to fetch top feature weights when available.
                        </p>
                        {selectedModel.feature_columns.length > 0 && (
                          <div className="flex flex-wrap gap-1 pt-1">
                            {selectedModel.feature_columns.slice(0, 12).map((col) => (
                              <Badge key={col} variant="outline" className="font-mono text-[10px]">
                                {col}
                              </Badge>
                            ))}
                          </div>
                        )}
                      </div>
                    ) : (
                      <ResponsiveContainer width="100%" height="100%">
                        <BarChart
                          data={featureImportanceData}
                          layout="vertical"
                          margin={{ top: 4, right: 16, bottom: 4, left: 20 }}
                        >
                          <CartesianGrid
                            stroke="#25334a"
                            strokeDasharray="3 3"
                            horizontal={false}
                          />
                          <XAxis
                            type="number"
                            tick={{ fill: "#8fa1bb", fontSize: 10 }}
                            axisLine={{ stroke: "#25334a" }}
                          />
                          <YAxis
                            type="category"
                            dataKey="feature"
                            width={100}
                            tick={{ fill: "#8fa1bb", fontSize: 9 }}
                            axisLine={false}
                          />
                          <Tooltip
                            contentStyle={{
                              backgroundColor: "#111827",
                              border: "1px solid #25334a",
                              fontSize: 12,
                              color: "#e5edf8",
                            }}
                          />
                          <Bar
                            dataKey="importance"
                            fill="#14b8a6"
                            radius={[0, 3, 3, 0]}
                          />
                        </BarChart>
                      </ResponsiveContainer>
                    )}
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader className="py-3">
                    <CardTitle>Calibration Curve</CardTitle>
                    <CardDescription>
                      Predicted probability vs observed positive rate (dashed = ideal)
                    </CardDescription>
                  </CardHeader>
                  <CardContent className="h-60 p-3">
                    {calibrationData.length === 0 ? (
                      <EmptyState
                        icon={TriangleAlert}
                        title="Calibration curve bins unavailable"
                        description="Summary endpoint returned scalar Brier/ECE metrics without per-bin reliability curve points."
                        className="h-full border-0"
                      />
                    ) : (
                      <ResponsiveContainer width="100%" height="100%">
                        <LineChart
                          data={calibrationData}
                          margin={{ top: 8, right: 16, bottom: 8, left: 0 }}
                        >
                          <CartesianGrid
                            stroke="#25334a"
                            strokeDasharray="3 3"
                          />
                          <XAxis
                            dataKey="predicted"
                            type="number"
                            domain={[0, 1]}
                            tick={{ fill: "#8fa1bb", fontSize: 10 }}
                            axisLine={{ stroke: "#25334a" }}
                          />
                          <YAxis
                            domain={[0, 1]}
                            tick={{ fill: "#8fa1bb", fontSize: 10 }}
                            axisLine={false}
                          />
                          <Tooltip
                            contentStyle={{
                              backgroundColor: "#111827",
                              border: "1px solid #25334a",
                              fontSize: 12,
                              color: "#e5edf8",
                            }}
                          />
                          <Line
                            type="linear"
                            dataKey="ideal"
                            name="Perfect Calibration"
                            stroke="#8fa1bb"
                            strokeDasharray="4 4"
                            dot={false}
                            isAnimationActive={false}
                          />
                          <Line
                            type="monotone"
                            dataKey="observed"
                            name="Model Observed Rate"
                            stroke="#14b8a6"
                            strokeWidth={2}
                            dot={{ r: 3, fill: "#14b8a6" }}
                            isAnimationActive={false}
                          />
                        </LineChart>
                      </ResponsiveContainer>
                    )}
                  </CardContent>
                </Card>
              </div>

              {/* PSI Drift Monitor */}
              <Card>
                <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2 py-3">
                  <div>
                    <CardTitle className="flex items-center gap-2">
                      <Activity className="h-4 w-4 text-[#3b82f6]" />
                      PSI Drift Monitor
                    </CardTitle>
                    <CardDescription>
                      GET /api/v1/ml/models/{selectedModel.model_id}/drift · Moderate ≥ 0.10, High ≥ 0.25
                    </CardDescription>
                  </div>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => void driftQuery.refetch()}
                    disabled={driftQuery.isFetching}
                  >
                    <RefreshCw
                      className={cn(
                        "h-3.5 w-3.5",
                        driftQuery.isFetching && "animate-spin"
                      )}
                    />
                    Check Drift
                  </Button>
                </CardHeader>
                <CardContent className="space-y-3 p-4">
                  {driftQuery.isLoading ? (
                    <Skeleton className="h-32 w-full" />
                  ) : driftQuery.isError ? (
                    <Alert variant="warning">
                      {driftQuery.error instanceof Error
                        ? driftQuery.error.message
                        : "Drift check unavailable for this model."}
                    </Alert>
                  ) : driftQuery.data ? (
                    <>
                      <div className="flex flex-wrap items-center gap-3 text-xs">
                        <Badge
                          variant={
                            driftQuery.data.severity === "HIGH"
                              ? "crimson"
                              : driftQuery.data.severity === "MODERATE"
                                ? "amber"
                                : "emerald"
                          }
                        >
                          {driftQuery.data.severity} DRIFT
                        </Badge>
                        <span className="font-mono-num text-[#e5edf8]">
                          Mean PSI:{" "}
                          <strong>{driftQuery.data.psi_score.toFixed(4)}</strong>
                        </span>
                        <span className="font-mono-num text-[#8fa1bb]">
                          Mean KS:{" "}
                          {driftQuery.data.ks_statistic != null
                            ? driftQuery.data.ks_statistic.toFixed(4)
                            : "—"}
                        </span>
                        <span className="font-mono-num text-[11px] text-[#8fa1bb]">
                          {formatUTC(driftQuery.data.evaluated_at, {
                            includeSeconds: false,
                          })}
                        </span>
                      </div>
                      <p className="text-xs text-[#8fa1bb]">
                        {driftQuery.data.recommendation}
                      </p>
                      {driftChartData.length > 0 && (
                        <div className="h-52">
                          <ResponsiveContainer width="100%" height="100%">
                            <BarChart
                              data={driftChartData}
                              margin={{ top: 8, right: 16, bottom: 20, left: 0 }}
                            >
                              <CartesianGrid
                                stroke="#25334a"
                                strokeDasharray="3 3"
                                vertical={false}
                              />
                              <XAxis
                                dataKey="feature"
                                tick={{ fill: "#8fa1bb", fontSize: 9 }}
                                axisLine={{ stroke: "#25334a" }}
                              />
                              <YAxis
                                tick={{ fill: "#8fa1bb", fontSize: 10 }}
                                axisLine={false}
                              />
                              <ReferenceLine
                                y={0.1}
                                stroke="#f59e0b"
                                strokeDasharray="4 4"
                              />
                              <ReferenceLine
                                y={0.25}
                                stroke="#ef4444"
                                strokeDasharray="4 4"
                              />
                              <Tooltip
                                contentStyle={{
                                  backgroundColor: "#111827",
                                  border: "1px solid #25334a",
                                  fontSize: 12,
                                  color: "#e5edf8",
                                }}
                              />
                              <Bar dataKey="psi" name="PSI" radius={[3, 3, 0, 0]}>
                                {driftChartData.map((d) => (
                                  <Cell
                                    key={d.feature}
                                    fill={
                                      d.psi >= 0.25
                                        ? "#ef4444"
                                        : d.psi >= 0.1
                                          ? "#f59e0b"
                                          : "#10b981"
                                    }
                                  />
                                ))}
                              </Bar>
                            </BarChart>
                          </ResponsiveContainer>
                        </div>
                      )}
                    </>
                  ) : null}
                </CardContent>
              </Card>
            </>
          )}
        </div>
      </div>

      {/* Model Comparison Result */}
      {compareResult && (
        <Card className="overflow-hidden">
          <CardHeader className="py-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <CardTitle>Model Comparison (POST /api/v1/ml/compare)</CardTitle>
                <CardDescription>
                  Ranked by {compareResult.metric_basis} · Best statistical:{" "}
                  <span className="font-mono text-[#5eead4]">
                    {compareResult.best_statistical_model_id}
                  </span>
                </CardDescription>
              </div>
              <Badge variant="outline">
                auto_promoted: {String(compareResult.auto_promoted)}
              </Badge>
            </div>
            {compareResult.accuracy_profitability_note && (
              <p className="mt-1 text-[11px] text-[#fcd34d]">
                {compareResult.accuracy_profitability_note}
              </p>
            )}
          </CardHeader>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Rank</TableHead>
                <TableHead>Model</TableHead>
                <TableHead>Role</TableHead>
                <TableHead className="text-right">Brier</TableHead>
                <TableHead className="text-right">ROC-AUC</TableHead>
                <TableHead className="text-right">Log Loss</TableHead>
                <TableHead className="text-right">ECE</TableHead>
                <TableHead className="text-right">Accuracy</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {compareResult.ranking.map((r) => (
                <TableRow key={r.model_id}>
                  <TableCell className="font-mono-num">#{r.rank}</TableCell>
                  <TableCell>
                    <div className="font-medium text-[#e5edf8]">
                      {r.model_name}
                    </div>
                    <div className="font-mono-num text-[10px] text-[#8fa1bb]">
                      {r.model_type} · {r.symbol} {r.timeframe}
                    </div>
                  </TableCell>
                  <TableCell>
                    <Badge variant={promotionBadgeVariant(r.promotion_status)}>
                      {r.promotion_status}
                    </Badge>
                  </TableCell>
                  <TableCell className="font-mono-num text-right text-[#5eead4]">
                    {fmtMetric(r.test_brier_score)}
                  </TableCell>
                  <TableCell className="font-mono-num text-right">
                    {fmtMetric(r.test_roc_auc)}
                  </TableCell>
                  <TableCell className="font-mono-num text-right">
                    {fmtMetric(r.test_log_loss)}
                  </TableCell>
                  <TableCell className="font-mono-num text-right">
                    {fmtMetric(r.test_ece)}
                  </TableCell>
                  <TableCell className="font-mono-num text-right text-[#8fa1bb]">
                    {fmtMetric(r.test_accuracy)}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Card>
      )}

      {/* Human-Approved Promote Dialog */}
      <Dialog open={promoteOpen} onOpenChange={setPromoteOpen}>
        <DialogContent onClose={() => setPromoteOpen(false)}>
          <DialogHeader>
            <DialogTitle>Promote Challenger to Champion</DialogTitle>
            <DialogDescription>
              Human sign-off is required. Promoting{" "}
              <span className="font-mono text-[#e5edf8]">
                {selectedModel?.model_id}
              </span>{" "}
              archives any existing CHAMPION for {selectedModel?.symbol}{" "}
              {selectedModel?.timeframe}.
            </DialogDescription>
          </DialogHeader>
          <DialogBody className="space-y-4">
            <Alert variant="warning">
              Remember: Statistical quality (ROC-AUC, Brier, ECE) does NOT equal
              trading profitability. Verify out-of-sample backtest results and
              cost sensitivity before promoting.
            </Alert>
            <div>
              <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                approved_by (Required)
              </label>
              <Input
                value={approvedBy}
                onChange={(e) => setApprovedBy(e.target.value)}
                placeholder="e.g. quant-lead / operator-name"
                required
              />
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-medium uppercase tracking-wider text-[#8fa1bb]">
                Justification / Audit Note
              </label>
              <Input
                value={promoteReason}
                onChange={(e) => setPromoteReason(e.target.value)}
                placeholder="Verified calibration, drift, and OOS replay metrics"
              />
            </div>
          </DialogBody>
          <DialogFooter>
            <Button
              variant="outline"
              size="sm"
              onClick={() => setPromoteOpen(false)}
            >
              Cancel
            </Button>
            <Button
              variant="success"
              size="sm"
              disabled={!approvedBy.trim() || promoteMutation.isPending}
              onClick={() => promoteMutation.mutate()}
            >
              {promoteMutation.isPending
                ? "Promoting..."
                : "Confirm Human-Approved Promotion"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

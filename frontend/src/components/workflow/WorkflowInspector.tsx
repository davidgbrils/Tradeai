"use client";

import * as React from "react";
import {
  AlertCircle,
  Lock,
  ShieldAlert,
  Trash2,
  TriangleAlert,
  X,
} from "lucide-react";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { cn } from "@/lib/utils";
import {
  CATEGORY_MAP,
  NEXUS_AGENT_OPTIONS,
  arePortsCompatible,
  findForbiddenCodeHits,
  type WorkflowFlowEdge,
  type WorkflowFlowNode,
  type WorkflowValidationResult,
} from "./workflowUtils";

export interface WorkflowMetaDraft {
  workflow_id: string;
  name: string;
  description: string;
  version: number;
  is_active: boolean;
}

export interface WorkflowInspectorProps {
  selectedNode: WorkflowFlowNode | null;
  selectedEdge: WorkflowFlowEdge | null;
  nodes: readonly WorkflowFlowNode[];
  edges: readonly WorkflowFlowEdge[];
  workflowMeta: WorkflowMetaDraft;
  validation: WorkflowValidationResult | null;
  readOnly: boolean;
  onUpdateNode: (
    nodeId: string,
    updates: {
      label?: string;
      agentId?: string | null;
      timeoutSeconds?: number;
      retryCount?: number;
      config?: Record<string, unknown>;
    }
  ) => void;
  onDeleteNode: (nodeId: string) => void;
  onUpdateEdge: (
    edgeId: string,
    updates: { label?: string; condition?: string | null }
  ) => void;
  onDeleteEdge: (edgeId: string) => void;
  onUpdateWorkflowMeta: (updates: Partial<WorkflowMetaDraft>) => void;
  onClearSelection: () => void;
}

export function WorkflowInspector({
  selectedNode,
  selectedEdge,
  nodes,
  edges,
  workflowMeta,
  validation,
  readOnly,
  onUpdateNode,
  onDeleteNode,
  onUpdateEdge,
  onDeleteEdge,
  onUpdateWorkflowMeta,
  onClearSelection,
}: WorkflowInspectorProps) {
  const [paramsText, setParamsText] = React.useState("{}");
  const [jsonError, setJsonError] = React.useState<string | null>(null);
  const [forbiddenHits, setForbiddenHits] = React.useState<string[]>([]);

  React.useEffect(() => {
    if (!selectedNode) {
      setParamsText("{}");
      setJsonError(null);
      setForbiddenHits([]);
      return;
    }
    const formatted = JSON.stringify(selectedNode.data.config ?? {}, null, 2);
    setParamsText(formatted);
    setJsonError(null);
    setForbiddenHits(findForbiddenCodeHits(selectedNode.data.config ?? {}));
  }, [selectedNode?.id, selectedNode?.data.config]);

  const handleParamsChange = (nextText: string) => {
    setParamsText(nextText);
    if (!selectedNode) return;
    try {
      const parsed = JSON.parse(nextText);
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
        setJsonError("Parameters must be a JSON object.");
        setForbiddenHits([]);
        return;
      }
      setJsonError(null);
      const hits = findForbiddenCodeHits(parsed);
      setForbiddenHits(hits);
      onUpdateNode(selectedNode.id, {
        config: parsed as Record<string, unknown>,
      });
    } catch (err) {
      setJsonError(
        err instanceof Error ? `Invalid JSON: ${err.message}` : "Invalid JSON"
      );
      setForbiddenHits(findForbiddenCodeHits(nextText, "config_raw"));
    }
  };

  if (selectedNode) {
    const meta = CATEGORY_MAP[selectedNode.data.category];
    const isRisk = selectedNode.data.category === "RISK";
    const riskDisabledFlag =
      isRisk &&
      (selectedNode.data.config.disabled === true ||
        selectedNode.data.config.bypass === true ||
        selectedNode.data.config.enabled === false);

    return (
      <aside
        aria-label="Node Configuration Inspector"
        className="flex h-full w-80 shrink-0 flex-col border-l border-[#25334a] bg-[#111827]"
      >
        <div className="flex items-center justify-between border-b border-[#25334a] px-3.5 py-2.5">
          <div className="min-w-0">
            <h2 className="text-xs font-semibold tracking-wide text-[#e5edf8] uppercase">
              Node Inspector
            </h2>
            <p className="font-mono-num truncate text-[10px] text-[#8fa1bb]">
              {selectedNode.id}
            </p>
          </div>
          <button
            type="button"
            onClick={onClearSelection}
            aria-label="Close inspector selection"
            className="rounded p-1 text-[#8fa1bb] hover:bg-[#172133] hover:text-[#e5edf8]"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-3.5 space-y-4">
          {/* Category & Badges */}
          <div className="space-y-2 rounded-md border border-[#25334a] bg-[#0b111c] p-2.5">
            <div className="flex flex-wrap items-center gap-1.5">
              <span
                className="inline-flex items-center gap-1 rounded border border-[#25334a] px-2 py-0.5 font-mono-num text-[10px] font-semibold"
                style={{
                  color: meta.accentColor,
                  backgroundColor: meta.accentSoft,
                }}
              >
                {meta.category}
              </span>
              <Badge variant="outline" className="font-mono-num text-[10px]">
                {meta.schemaNodeType}
              </Badge>
              {selectedNode.data.isLocked && (
                <Badge variant="amber" className="text-[10px]">
                  <Lock className="h-2.5 w-2.5" aria-hidden="true" />
                  LOCKED
                </Badge>
              )}
            </div>
            <p className="text-[11px] leading-relaxed text-[#8fa1bb]">
              {meta.description}
            </p>
            <div className="grid grid-cols-2 gap-2 pt-1 font-mono-num text-[9.5px]">
              <div className="rounded border border-[#25334a]/70 bg-[#111827] px-2 py-1">
                <p className="text-[#64748b] uppercase">Accepts</p>
                <p className="mt-0.5 text-[#cbd5e1] break-words">
                  {meta.accepts.length > 0 ? meta.accepts.join(", ") : "NONE (Entry)"}
                </p>
              </div>
              <div className="rounded border border-[#25334a]/70 bg-[#111827] px-2 py-1">
                <p className="text-[#64748b] uppercase">Emits</p>
                <p className="mt-0.5 text-[#5eead4] break-words">
                  {meta.emits.length > 0 ? meta.emits.join(", ") : "NONE (Sink)"}
                </p>
              </div>
            </div>
          </div>

          {/* Node Validation Errors / Warnings */}
          {selectedNode.data.validationErrors.length > 0 && (
            <Alert variant="danger" title="Validation Errors">
              <ul className="space-y-1 text-[11px]">
                {selectedNode.data.validationErrors.map((err, i) => (
                  <li key={`${i}-${err}`} className="break-words font-mono-num">
                    {err}
                  </li>
                ))}
              </ul>
            </Alert>
          )}
          {selectedNode.data.validationWarnings.length > 0 && (
            <Alert variant="warning" title="Warnings">
              <ul className="space-y-1 text-[11px]">
                {selectedNode.data.validationWarnings.map((warn, i) => (
                  <li key={`${i}-${warn}`} className="break-words font-mono-num">
                    {warn}
                  </li>
                ))}
              </ul>
            </Alert>
          )}

          {isRisk && (
            <Alert
              variant={riskDisabledFlag ? "danger" : "warning"}
              title="Mandatory Risk Gate Policy"
            >
              {riskDisabledFlag
                ? "Bypass flag detected! Backend blocks saving or running workflows with disabled/bypassed RISK gates (RISK_GATE_BYPASS)."
                : "C01 AEGIS cannot be disabled or bypassed. Setting disabled/bypass flags or removing this node triggers RISK_GATE_BYPASS."}
            </Alert>
          )}

          {/* Editable Config Fields */}
          <div className="space-y-3">
            <div className="space-y-1">
              <label
                htmlFor="wf-node-label"
                className="text-[11px] font-medium text-[#cbd5e1]"
              >
                Node Label
              </label>
              <Input
                id="wf-node-label"
                value={selectedNode.data.label}
                disabled={readOnly}
                onChange={(e) =>
                  onUpdateNode(selectedNode.id, { label: e.target.value })
                }
                className="h-8 text-xs"
              />
            </div>

            <div className="space-y-1">
              <label
                htmlFor="wf-node-agent"
                className="text-[11px] font-medium text-[#cbd5e1]"
              >
                Assigned Agent ID
              </label>
              <Select
                id="wf-node-agent"
                value={selectedNode.data.agentId ?? ""}
                disabled={readOnly}
                onChange={(e) =>
                  onUpdateNode(selectedNode.id, {
                    agentId: e.target.value ? e.target.value : null,
                  })
                }
                className="h-8 text-xs"
              >
                <option value="">None (Deterministic / System)</option>
                {NEXUS_AGENT_OPTIONS.map((agent) => (
                  <option key={agent.agentId} value={agent.agentId}>
                    {agent.label}
                  </option>
                ))}
              </Select>
            </div>

            <div className="grid grid-cols-2 gap-2.5">
              <div className="space-y-1">
                <label
                  htmlFor="wf-node-timeout"
                  className="text-[11px] font-medium text-[#cbd5e1]"
                >
                  Timeout (sec)
                </label>
                <Input
                  id="wf-node-timeout"
                  type="number"
                  min={1}
                  max={600}
                  value={selectedNode.data.timeoutSeconds}
                  disabled={readOnly}
                  onChange={(e) => {
                    const num = Number.parseInt(e.target.value, 10);
                    if (Number.isFinite(num) && num >= 1) {
                      onUpdateNode(selectedNode.id, {
                        timeoutSeconds: Math.min(600, num),
                      });
                    }
                  }}
                  className="h-8 font-mono-num text-xs"
                />
              </div>

              <div className="space-y-1">
                <label
                  htmlFor="wf-node-retries"
                  className="text-[11px] font-medium text-[#cbd5e1]"
                >
                  Retries
                </label>
                <Input
                  id="wf-node-retries"
                  type="number"
                  min={0}
                  max={10}
                  value={selectedNode.data.retryCount}
                  disabled={readOnly}
                  onChange={(e) => {
                    const num = Number.parseInt(e.target.value, 10);
                    if (Number.isFinite(num) && num >= 0) {
                      onUpdateNode(selectedNode.id, {
                        retryCount: Math.min(10, num),
                      });
                    }
                  }}
                  className="h-8 font-mono-num text-xs"
                />
              </div>
            </div>

            {/* Parameters JSON + Code Injection Security Notice */}
            <div className="space-y-1.5">
              <div className="flex items-center justify-between gap-2">
                <label
                  htmlFor="wf-node-params"
                  className="text-[11px] font-medium text-[#cbd5e1]"
                >
                  Parameters (JSON)
                </label>
                <span className="text-[10px] text-[#64748b]">
                  No arbitrary code
                </span>
              </div>
              <textarea
                id="wf-node-params"
                rows={7}
                spellCheck={false}
                value={paramsText}
                disabled={readOnly}
                onChange={(e) => handleParamsChange(e.target.value)}
                className={cn(
                  "w-full rounded-md border bg-[#0b111c] px-2.5 py-2 font-mono-num text-[11px] leading-relaxed text-[#e5edf8] focus-visible:outline-none focus-visible:ring-1",
                  jsonError || forbiddenHits.length > 0
                    ? "border-[#ef4444] focus-visible:ring-[#ef4444]"
                    : "border-[#25334a] focus-visible:border-[#14b8a6] focus-visible:ring-[#14b8a6]",
                  readOnly && "cursor-not-allowed opacity-60"
                )}
              />
              <p className="flex items-start gap-1.5 text-[10px] leading-snug text-[#8fa1bb]">
                <ShieldAlert
                  className="mt-0.5 h-3 w-3 shrink-0 text-[#f59e0b]"
                  aria-hidden="true"
                />
                <span>
                  Backend security forbids arbitrary code fields (
                  <code className="text-[#fcd34d]">eval</code>,{" "}
                  <code className="text-[#fcd34d]">exec</code>,{" "}
                  <code className="text-[#fcd34d]">script</code>,{" "}
                  <code className="text-[#fcd34d]">code</code>,{" "}
                  <code className="text-[#fcd34d]">shell</code>,{" "}
                  <code className="text-[#fcd34d]">subprocess</code>).
                </span>
              </p>

              {jsonError && (
                <p className="flex items-center gap-1 text-[10.5px] text-[#fca5a5]">
                  <AlertCircle className="h-3 w-3 shrink-0" />
                  {jsonError}
                </p>
              )}

              {forbiddenHits.length > 0 && (
                <Alert variant="danger" title="CODE_INJECTION_BLOCKED">
                  <ul className="space-y-0.5 font-mono-num text-[10px]">
                    {forbiddenHits.map((hit, idx) => (
                      <li key={`${idx}-${hit}`}>{hit}</li>
                    ))}
                  </ul>
                </Alert>
              )}
            </div>

            {/* Last run telemetry */}
            {(selectedNode.data.lastOutputSummary ||
              selectedNode.data.executionOrder !== null) && (
              <div className="space-y-1 rounded-md border border-[#25334a] bg-[#0b111c] p-2.5 text-[10.5px]">
                <p className="font-semibold text-[#cbd5e1]">Execution Telemetry</p>
                <div className="flex justify-between font-mono-num text-[#8fa1bb]">
                  <span>Status</span>
                  <span className="text-[#5eead4]">
                    {selectedNode.data.status}
                  </span>
                </div>
                {selectedNode.data.executionOrder !== null && (
                  <div className="flex justify-between font-mono-num text-[#8fa1bb]">
                    <span>Topo Step</span>
                    <span>#{selectedNode.data.executionOrder}</span>
                  </div>
                )}
                {selectedNode.data.lastLatencyMs !== null && (
                  <div className="flex justify-between font-mono-num text-[#8fa1bb]">
                    <span>Duration</span>
                    <span>{selectedNode.data.lastLatencyMs}ms</span>
                  </div>
                )}
                {selectedNode.data.lastOutputSummary && (
                  <p className="pt-1 font-mono-num text-[10px] text-[#fcd34d]">
                    {selectedNode.data.lastOutputSummary}
                  </p>
                )}
              </div>
            )}
          </div>
        </div>

        {/* Footer Delete Action */}
        <div className="border-t border-[#25334a] p-3">
          <Button
            variant="danger"
            size="sm"
            className="w-full"
            disabled={readOnly}
            onClick={() => onDeleteNode(selectedNode.id)}
          >
            <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
            {selectedNode.data.isLocked
              ? "Remove Locked Node (Triggers Guard)"
              : "Delete Node"}
          </Button>
        </div>
      </aside>
    );
  }

  if (selectedEdge) {
    const srcNode = nodes.find((n) => n.id === selectedEdge.source);
    const tgtNode = nodes.find((n) => n.id === selectedEdge.target);
    const compat =
      srcNode && tgtNode
        ? arePortsCompatible(srcNode.data.category, tgtNode.data.category)
        : null;

    return (
      <aside
        aria-label="Edge Configuration Inspector"
        className="flex h-full w-80 shrink-0 flex-col border-l border-[#25334a] bg-[#111827]"
      >
        <div className="flex items-center justify-between border-b border-[#25334a] px-3.5 py-2.5">
          <div>
            <h2 className="text-xs font-semibold tracking-wide text-[#e5edf8] uppercase">
              Edge Inspector
            </h2>
            <p className="font-mono-num text-[10px] text-[#8fa1bb]">
              {selectedEdge.id}
            </p>
          </div>
          <button
            type="button"
            onClick={onClearSelection}
            aria-label="Close inspector selection"
            className="rounded p-1 text-[#8fa1bb] hover:bg-[#172133] hover:text-[#e5edf8]"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-3.5 space-y-4">
          <div className="rounded-md border border-[#25334a] bg-[#0b111c] p-2.5 space-y-1.5 text-[11px]">
            <div className="flex items-center justify-between gap-2 font-mono-num">
              <span className="text-[#8fa1bb]">Source</span>
              <span className="truncate text-[#e5edf8]">
                {srcNode ? `${srcNode.data.label} (${srcNode.data.category})` : selectedEdge.source}
              </span>
            </div>
            <div className="flex items-center justify-between gap-2 font-mono-num">
              <span className="text-[#8fa1bb]">Target</span>
              <span className="truncate text-[#e5edf8]">
                {tgtNode ? `${tgtNode.data.label} (${tgtNode.data.category})` : selectedEdge.target}
              </span>
            </div>
          </div>

          {compat && !compat.compatible && (
            <Alert variant="warning" title="PORT_INCOMPATIBLE">
              {compat.reason}
            </Alert>
          )}
          {compat && compat.compatible && (
            <Alert variant="success" title="Ports Compatible">
              Shared contract: <code className="font-mono-num">{compat.sharedPorts.join(", ")}</code>
            </Alert>
          )}

          {selectedEdge.data?.validationError && (
            <Alert variant="danger" title="Validation Error">
              <p className="font-mono-num text-[10.5px]">
                {selectedEdge.data.validationError}
              </p>
            </Alert>
          )}

          <div className="space-y-1">
            <label
              htmlFor="wf-edge-label"
              className="text-[11px] font-medium text-[#cbd5e1]"
            >
              Edge Label
            </label>
            <Input
              id="wf-edge-label"
              value={typeof selectedEdge.label === "string" ? selectedEdge.label : ""}
              disabled={readOnly}
              placeholder="e.g. risk_approved"
              onChange={(e) =>
                onUpdateEdge(selectedEdge.id, { label: e.target.value })
              }
              className="h-8 text-xs"
            />
          </div>

          <div className="space-y-1">
            <label
              htmlFor="wf-edge-condition"
              className="text-[11px] font-medium text-[#cbd5e1]"
            >
              Routing Condition (declarative)
            </label>
            <Input
              id="wf-edge-condition"
              value={selectedEdge.data?.condition ?? ""}
              disabled={readOnly}
              placeholder="risk_approved | risk_rejected"
              onChange={(e) =>
                onUpdateEdge(selectedEdge.id, {
                  condition: e.target.value.trim() ? e.target.value : null,
                })
              }
              className="h-8 font-mono-num text-xs"
            />
          </div>
        </div>

        <div className="border-t border-[#25334a] p-3">
          <Button
            variant="danger"
            size="sm"
            className="w-full"
            disabled={readOnly}
            onClick={() => onDeleteEdge(selectedEdge.id)}
          >
            <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
            Delete Connection
          </Button>
        </div>
      </aside>
    );
  }

  // Default: Workflow Metadata & Summary Inspector
  const riskCount = nodes.filter((n) => n.data.category === "RISK").length;
  const execCount = nodes.filter((n) => n.data.category === "EXECUTION").length;

  return (
    <aside
      aria-label="Workflow Inspector"
      className="flex h-full w-80 shrink-0 flex-col border-l border-[#25334a] bg-[#111827]"
    >
      <div className="border-b border-[#25334a] px-3.5 py-2.5">
        <h2 className="text-xs font-semibold tracking-wide text-[#e5edf8] uppercase">
          Workflow Inspector
        </h2>
        <p className="text-[10.5px] text-[#8fa1bb]">
          Select a node or edge to inspect config
        </p>
      </div>

      <div className="flex-1 overflow-y-auto p-3.5 space-y-4">
        <div className="space-y-3">
          <div className="space-y-1">
            <label
              htmlFor="wf-meta-id"
              className="text-[11px] font-medium text-[#cbd5e1]"
            >
              Workflow ID
            </label>
            <Input
              id="wf-meta-id"
              value={workflowMeta.workflow_id}
              disabled={readOnly}
              onChange={(e) =>
                onUpdateWorkflowMeta({
                  workflow_id: e.target.value.replace(/\s+/g, "_"),
                })
              }
              className="h-8 font-mono-num text-xs"
            />
          </div>

          <div className="space-y-1">
            <label
              htmlFor="wf-meta-name"
              className="text-[11px] font-medium text-[#cbd5e1]"
            >
              Workflow Name
            </label>
            <Input
              id="wf-meta-name"
              value={workflowMeta.name}
              disabled={readOnly}
              onChange={(e) => onUpdateWorkflowMeta({ name: e.target.value })}
              className="h-8 text-xs"
            />
          </div>

          <div className="space-y-1">
            <label
              htmlFor="wf-meta-desc"
              className="text-[11px] font-medium text-[#cbd5e1]"
            >
              Description
            </label>
            <textarea
              id="wf-meta-desc"
              rows={3}
              value={workflowMeta.description}
              disabled={readOnly}
              onChange={(e) =>
                onUpdateWorkflowMeta({ description: e.target.value })
              }
              className="w-full rounded-md border border-[#25334a] bg-[#0b111c] px-2.5 py-1.5 text-xs text-[#e5edf8] focus-visible:border-[#14b8a6] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[#14b8a6] disabled:opacity-55"
            />
          </div>

          <div className="flex items-center justify-between rounded-md border border-[#25334a] bg-[#0b111c] px-3 py-2">
            <div>
              <p className="text-[11px] font-medium text-[#e5edf8]">Active</p>
              <p className="text-[10px] text-[#64748b]">
                Version v{workflowMeta.version}
              </p>
            </div>
            <Switch
              checked={workflowMeta.is_active}
              disabled={readOnly}
              aria-label="Toggle workflow active state"
              onCheckedChange={(checked) =>
                onUpdateWorkflowMeta({ is_active: checked })
              }
            />
          </div>
        </div>

        {/* Graph Summary Stats */}
        <div className="grid grid-cols-2 gap-2">
          <div className="rounded-md border border-[#25334a] bg-[#0b111c] p-2.5">
            <p className="text-[10px] text-[#8fa1bb] uppercase">Nodes / Edges</p>
            <p className="mt-0.5 font-mono-num text-sm font-semibold text-[#e5edf8]">
              {nodes.length} / {edges.length}
            </p>
          </div>
          <div className="rounded-md border border-[#25334a] bg-[#0b111c] p-2.5">
            <p className="text-[10px] text-[#8fa1bb] uppercase">Risk / Exec</p>
            <p className="mt-0.5 font-mono-num text-sm font-semibold">
              <span className={riskCount > 0 ? "text-[#10b981]" : "text-[#ef4444]"}>
                {riskCount}
              </span>
              <span className="text-[#64748b]"> / </span>
              <span className="text-[#e5edf8]">{execCount}</span>
            </p>
          </div>
        </div>

        {validation && (
          <div className="space-y-2 rounded-md border border-[#25334a] bg-[#0b111c] p-2.5 text-[11px]">
            <div className="flex items-center justify-between">
              <span className="font-semibold text-[#cbd5e1]">
                Last Validation
              </span>
              <Badge variant={validation.valid ? "emerald" : "crimson"}>
                {validation.valid ? "VALID DAG" : "BLOCKED"}
              </Badge>
            </div>
            <div className="flex items-center justify-between font-mono-num text-[10.5px] text-[#8fa1bb]">
              <span>Risk Gate Present</span>
              <span
                className={
                  validation.has_risk_gate ? "text-[#6ee7b7]" : "text-[#fca5a5]"
                }
              >
                {validation.has_risk_gate ? "YES" : "NO"}
              </span>
            </div>
            <div className="flex items-center justify-between font-mono-num text-[10.5px] text-[#8fa1bb]">
              <span>Cycle Free</span>
              <span
                className={
                  validation.has_cycle ? "text-[#fca5a5]" : "text-[#6ee7b7]"
                }
              >
                {validation.has_cycle ? "CYCLE FOUND" : "YES"}
              </span>
            </div>
            {validation.errors.length > 0 && (
              <p className="flex items-center gap-1 text-[10px] text-[#fca5a5]">
                <AlertCircle className="h-3 w-3 shrink-0" />
                {validation.errors.length} error(s) must be resolved to save
              </p>
            )}
            {validation.warnings.length > 0 && (
              <p className="flex items-center gap-1 text-[10px] text-[#fcd34d]">
                <TriangleAlert className="h-3 w-3 shrink-0" />
                {validation.warnings.length} warning(s)
              </p>
            )}
          </div>
        )}
      </div>
    </aside>
  );
}

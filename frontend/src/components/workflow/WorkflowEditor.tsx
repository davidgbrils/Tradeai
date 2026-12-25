"use client";

import * as React from "react";
import {
  Background,
  BackgroundVariant,
  Controls,
  MarkerType,
  MiniMap,
  ReactFlow,
  ReactFlowProvider,
  addEdge,
  useEdgesState,
  useNodesState,
  useReactFlow,
  type Connection,
  type Edge,
  type NodeTypes,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import {
  AlertCircle,
  Bug,
  CheckCircle2,
  Download,
  Eye,
  EyeOff,
  FolderOpen,
  Play,
  Save,
  ShieldAlert,
  ShieldCheck,
  Trash2,
  TriangleAlert,
  Undo2,
  Upload,
  Workflow as WorkflowIcon,
} from "lucide-react";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { api, apiRequest } from "@/lib/api";
import type { WorkflowDefinition } from "@/lib/types";
import { cn } from "@/lib/utils";
import { NexusWorkflowNode } from "./NexusWorkflowNode";
import {
  WorkflowInspector,
  type WorkflowMetaDraft,
} from "./WorkflowInspector";
import { WORKFLOW_DRAG_MIME, WorkflowPalette } from "./WorkflowPalette";
import { WorkflowRunsDrawer } from "./WorkflowRunsDrawer";
import {
  CATEGORY_MAP,
  arePortsCompatible,
  buildBypassSample,
  createFlowNodeFromCategory,
  extractApiValidationDetails,
  extractErrorCode,
  extractValidationHighlights,
  fromWorkflowDefinition,
  getBuiltinTemplateFallbacks,
  isNodeCategory,
  normalizeValidationResponse,
  parseWorkflowJson,
  toWorkflowDefinition,
  validateWorkflowLocally,
  type NodeCategory,
  type WorkflowFlowEdge,
  type WorkflowFlowNode,
  type WorkflowNodeStatus,
  type WorkflowRunRecord,
  type WorkflowValidationResult,
} from "./workflowUtils";

const NODE_TYPES: NodeTypes = {
  nexusNode: NexusWorkflowNode,
};

interface HistorySnapshot {
  nodes: WorkflowFlowNode[];
  edges: WorkflowFlowEdge[];
  meta: WorkflowMetaDraft;
}

interface NoticeBanner {
  variant: "info" | "success" | "warning" | "danger";
  title: string;
  message: string;
}

const MAX_UNDO_STEPS = 30;

function cloneSnapshot(
  nodes: WorkflowFlowNode[],
  edges: WorkflowFlowEdge[],
  meta: WorkflowMetaDraft
): HistorySnapshot {
  return {
    nodes: nodes.map((n) => ({
      ...n,
      position: { ...n.position },
      data: {
        ...n.data,
        config: { ...n.data.config },
        validationErrors: [...n.data.validationErrors],
        validationWarnings: [...n.data.validationWarnings],
      },
    })),
    edges: edges.map((e) => ({
      ...e,
      data: e.data ? { ...e.data } : undefined,
    })),
    meta: { ...meta },
  };
}

function decorateEdgeStyle(edge: WorkflowFlowEdge): WorkflowFlowEdge {
  const isRunActive = Boolean(edge.data?.runActive);
  const hasError = Boolean(edge.data?.validationError);
  const hasPortWarn = Boolean(edge.data?.portWarning);

  const stroke = isRunActive
    ? "#14b8a6"
    : hasError
    ? "#ef4444"
    : hasPortWarn
    ? "#f59e0b"
    : "#3c5273";

  return {
    ...edge,
    type: edge.type ?? "smoothstep",
    animated: isRunActive || hasError,
    style: {
      stroke,
      strokeWidth: isRunActive ? 2.6 : hasError ? 2.4 : hasPortWarn ? 2.0 : 1.75,
      strokeDasharray: hasError || hasPortWarn ? "6 4" : undefined,
    },
    markerEnd: {
      type: MarkerType.ArrowClosed,
      width: 16,
      height: 16,
      color: stroke,
    },
    labelStyle: {
      fill: hasError ? "#fecaca" : hasPortWarn ? "#fde68a" : "#cbd5e1",
      fontSize: 10,
      fontWeight: 600,
    },
    labelBgStyle: {
      fill: "#0b111c",
      fillOpacity: 0.9,
      stroke: hasError ? "#ef4444" : "#25334a",
      strokeWidth: 1,
    },
    labelBgPadding: [4, 2],
    labelBgBorderRadius: 4,
  };
}

function WorkflowEditorInner() {
  const reactFlow = useReactFlow<WorkflowFlowNode, WorkflowFlowEdge>();
  const fileInputRef = React.useRef<HTMLInputElement | null>(null);
  const animTimersRef = React.useRef<number[]>([]);
  const mountedRef = React.useRef(true);

  const [nodes, setNodes, onNodesChange] = useNodesState<WorkflowFlowNode>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<WorkflowFlowEdge>([]);

  const [workflowMeta, setWorkflowMeta] = React.useState<WorkflowMetaDraft>({
    workflow_id: "tmpl_ema_trend_v1",
    name: "EMA Trend Pipeline",
    description:
      "Deterministic EMA Trend Following pipeline gated by C01 AEGIS.",
    version: 1,
    is_active: true,
  });

  const [savedWorkflows, setSavedWorkflows] = React.useState<WorkflowDefinition[]>([]);
  const [templates, setTemplates] = React.useState<WorkflowDefinition[]>(() =>
    getBuiltinTemplateFallbacks()
  );
  const [templatesSource, setTemplatesSource] = React.useState<"backend" | "fallback">(
    "fallback"
  );
  const [backendAvailable, setBackendAvailable] = React.useState<boolean | null>(
    null
  );

  const [selectedNodeId, setSelectedNodeId] = React.useState<string | null>(null);
  const [selectedEdgeId, setSelectedEdgeId] = React.useState<string | null>(null);

  const [debugMode, setDebugMode] = React.useState(false);
  const [readOnly, setReadOnly] = React.useState(false);
  const [runSymbol, setRunSymbol] = React.useState("EURUSD");

  const [validation, setValidation] = React.useState<WorkflowValidationResult | null>(
    null
  );
  const [validationSource, setValidationSource] = React.useState<
    "backend" | "local" | null
  >(null);
  const [notice, setNotice] = React.useState<NoticeBanner | null>(null);

  const [busyAction, setBusyAction] = React.useState<
    null | "validate" | "save" | "run" | "load"
  >(null);

  const [runsDrawerOpen, setRunsDrawerOpen] = React.useState(false);
  const [runs, setRuns] = React.useState<WorkflowRunRecord[]>([]);
  const [runsLoading, setRunsLoading] = React.useState(false);
  const [runsError, setRunsError] = React.useState<string | null>(null);
  const [activeRunId, setActiveRunId] = React.useState<string | null>(null);

  const [history, setHistory] = React.useState<HistorySnapshot[]>([]);

  const clearAnimations = React.useCallback(() => {
    for (const timer of animTimersRef.current) {
      window.clearTimeout(timer);
    }
    animTimersRef.current = [];
  }, []);

  React.useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      clearAnimations();
    };
  }, [clearAnimations]);

  const pushHistory = React.useCallback(() => {
    setHistory((prev) => {
      const next = [...prev, cloneSnapshot(nodes, edges, workflowMeta)];
      if (next.length > MAX_UNDO_STEPS) {
        next.shift();
      }
      return next;
    });
  }, [nodes, edges, workflowMeta]);

  // Apply validation results cleanly onto nodes and edges
  const applyValidationToGraph = React.useCallback(
    (
      result: WorkflowValidationResult,
      currentNodes: WorkflowFlowNode[],
      currentEdges: WorkflowFlowEdge[]
    ) => {
      const highlights = extractValidationHighlights(
        result,
        currentNodes.map((n) => n.id),
        currentEdges.map((e) => ({ id: e.id, source: e.source, target: e.target }))
      );
      const orderIndex = new Map<string, number>();
      result.execution_order.forEach((nid, idx) => {
        orderIndex.set(nid, idx + 1);
      });

      setNodes(
        currentNodes.map((node) => ({
          ...node,
          data: {
            ...node.data,
            validationErrors: highlights.nodeErrors.get(node.id) ?? [],
            validationWarnings: highlights.nodeWarnings.get(node.id) ?? [],
            executionOrder: orderIndex.get(node.id) ?? null,
          },
        }))
      );

      setEdges(
        currentEdges.map((edge) => {
          const errs = highlights.edgeErrors.get(edge.id) ?? [];
          return decorateEdgeStyle({
            ...edge,
            data: {
              ...edge.data,
              validationError: errs[0] ?? null,
            },
          });
        })
      );
    },
    [setNodes, setEdges]
  );

  // Sync debugMode flag across nodes
  React.useEffect(() => {
    setNodes((prev) =>
      prev.map((n) =>
        n.data.debugMode === debugMode
          ? n
          : { ...n, data: { ...n.data, debugMode } }
      )
    );
  }, [debugMode, setNodes]);

  const loadDefinitionIntoCanvas = React.useCallback(
    (
      def: WorkflowDefinition,
      options?: { recordHistory?: boolean; autoValidate?: boolean; label?: string }
    ) => {
      clearAnimations();
      if (options?.recordHistory) {
        pushHistory();
      }
      const { nodes: nextNodes, edges: nextEdges } = fromWorkflowDefinition(def);
      const styledNodes = nextNodes.map((n) => ({
        ...n,
        data: { ...n.data, debugMode },
      }));
      const styledEdges = nextEdges.map(decorateEdgeStyle);

      setWorkflowMeta({
        workflow_id: def.workflow_id,
        name: def.name,
        description: def.description ?? "",
        version: def.version ?? 1,
        is_active: def.is_active ?? true,
      });
      setSelectedNodeId(null);
      setSelectedEdgeId(null);
      setActiveRunId(null);

      if (options?.autoValidate) {
        const localRes = validateWorkflowLocally(styledNodes, styledEdges, def.metadata);
        setValidation(localRes);
        setValidationSource("local");
        applyValidationToGraph(localRes, styledNodes, styledEdges);
      } else {
        setNodes(styledNodes);
        setEdges(styledEdges);
        setValidation(null);
        setValidationSource(null);
      }

      if (options?.label) {
        setNotice({
          variant: "info",
          title: "Workflow Loaded",
          message: options.label,
        });
      }

      window.requestAnimationFrame(() => {
        if (mountedRef.current) {
          void reactFlow.fitView({ padding: 0.16, duration: 280 });
        }
      });
    },
    [
      clearAnimations,
      pushHistory,
      debugMode,
      applyValidationToGraph,
      setNodes,
      setEdges,
      reactFlow,
    ]
  );

  // Initial fetch of saved workflows & built-in templates from backend
  const fetchLists = React.useCallback(async () => {
    setBusyAction("load");
    try {
      const [wfList, tmplList] = await Promise.all([
        api.workflows.list(),
        apiRequest<WorkflowDefinition[]>("/workflows/templates"),
      ]);
      if (!mountedRef.current) return;
      setSavedWorkflows(wfList);
      if (Array.isArray(tmplList) && tmplList.length > 0) {
        setTemplates(tmplList);
        setTemplatesSource("backend");
      }
      setBackendAvailable(true);
      return { wfList, tmplList };
    } catch {
      if (!mountedRef.current) return;
      setBackendAvailable(false);
      setTemplatesSource("fallback");
      return null;
    } finally {
      if (mountedRef.current) setBusyAction(null);
    }
  }, []);

  const fetchRuns = React.useCallback(async (workflowId: string) => {
    if (!workflowId.trim()) return;
    setRunsLoading(true);
    setRunsError(null);
    try {
      const data = await apiRequest<WorkflowRunRecord[]>(
        `/workflows/${encodeURIComponent(workflowId)}/runs`
      );
      if (!mountedRef.current) return;
      setRuns(Array.isArray(data) ? data : []);
    } catch (err) {
      if (!mountedRef.current) return;
      setRunsError(
        err instanceof Error
          ? `Unable to load run history: ${err.message}`
          : "Unable to load run history"
      );
    } finally {
      if (mountedRef.current) setRunsLoading(false);
    }
  }, []);

  // Bootstrap initial template on mount
  const bootstrappedRef = React.useRef(false);
  React.useEffect(() => {
    if (bootstrappedRef.current) return;
    bootstrappedRef.current = true;
    const fallbackFirst = getBuiltinTemplateFallbacks()[0];
    if (fallbackFirst) {
      loadDefinitionIntoCanvas(fallbackFirst, { autoValidate: true });
    }
    void fetchLists().then((res) => {
      if (!mountedRef.current || !res) return;
      const preferred =
        res.tmplList[0] ?? res.wfList[0] ?? null;
      if (preferred) {
        loadDefinitionIntoCanvas(preferred, { autoValidate: true });
        void fetchRuns(preferred.workflow_id);
      }
    });
  }, [fetchLists, fetchRuns, loadDefinitionIntoCanvas]);

  // Animated execution trace playback along edges and nodes
  const animateExecutionTrace = React.useCallback(
    (run: WorkflowRunRecord) => {
      clearAnimations();
      setActiveRunId(run.workflow_run_id);
      const summary = run.summary ?? {};
      const trace = Array.isArray(summary.trace) ? summary.trace.map(String) : [];
      const riskApproved = Boolean(summary.risk_approved);

      if (trace.length === 0) {
        setNotice({
          variant: "warning",
          title: "Empty Trace",
          message: `Run ${run.workflow_run_id} completed with no executed node trace.`,
        });
        return;
      }

      // Reset statuses first
      setNodes((prev) =>
        prev.map((n) => ({
          ...n,
          data: {
            ...n.data,
            status: trace.includes(n.id) ? "QUEUED" : "IDLE",
            lastLatencyMs: null,
            lastOutputSummary: null,
          },
        }))
      );
      setEdges((prev) =>
        prev.map((e) => decorateEdgeStyle({ ...e, data: { ...e.data, runActive: false } }))
      );

      trace.forEach((nodeId, stepIdx) => {
        const startTimer = window.setTimeout(() => {
          if (!mountedRef.current) return;
          const prevNodeId = stepIdx > 0 ? trace[stepIdx - 1] : null;

          setNodes((prev) =>
            prev.map((n) => {
              if (n.id === nodeId) {
                return {
                  ...n,
                  data: {
                    ...n.data,
                    status: "RUNNING",
                    executionOrder: stepIdx + 1,
                  },
                };
              }
              return n;
            })
          );

          if (prevNodeId) {
            setEdges((prev) =>
              prev.map((e) => {
                const match = e.source === prevNodeId && e.target === nodeId;
                return decorateEdgeStyle({
                  ...e,
                  data: { ...e.data, runActive: match },
                });
              })
            );
          }

          const finishTimer = window.setTimeout(() => {
            if (!mountedRef.current) return;
            setNodes((prev) =>
              prev.map((n) => {
                if (n.id !== nodeId) return n;
                const isRisk = n.data.category === "RISK";
                const finalStatus: WorkflowNodeStatus =
                  isRisk && !riskApproved ? "DEGRADED" : "COMPLETED";
                return {
                  ...n,
                  data: {
                    ...n.data,
                    status: finalStatus,
                    lastOutputSummary:
                      isRisk && !riskApproved
                        ? "SAFE DRY-RUN: risk_approved=false"
                        : `step #${stepIdx + 1} OK`,
                  },
                };
              })
            );

            if (stepIdx === trace.length - 1) {
              setEdges((prev) =>
                prev.map((e) =>
                  decorateEdgeStyle({
                    ...e,
                    data: { ...e.data, runActive: false },
                  })
                )
              );
            }
          }, 340);

          animTimersRef.current.push(finishTimer);
        }, stepIdx * 420);

        animTimersRef.current.push(startTimer);
      });
    },
    [clearAnimations, setNodes, setEdges]
  );

  /* ============================================================================
   * Graph Mutations
   * ========================================================================== */

  const handleConnect = React.useCallback(
    (connection: Connection) => {
      if (readOnly || !connection.source || !connection.target) return;
      const srcNode = nodes.find((n) => n.id === connection.source);
      const tgtNode = nodes.find((n) => n.id === connection.target);

      let portWarning: string | null = null;
      if (srcNode && tgtNode) {
        const compat = arePortsCompatible(
          srcNode.data.category,
          tgtNode.data.category
        );
        if (!compat.compatible) {
          portWarning = compat.reason ?? "Incompatible port types";
          // Intentionally ALLOW the connection so users can build bypass graphs to test the validator!
          setNotice({
            variant: "warning",
            title: "PORT_INCOMPATIBLE (Allowed for Testing)",
            message: `${portWarning} Connection added so you can validate or test Risk Gate enforcement.`,
          });
        }
      }

      pushHistory();
      const edgeId = `e_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 5)}`;
      const newEdge = decorateEdgeStyle({
        id: edgeId,
        source: connection.source,
        target: connection.target,
        sourceHandle: connection.sourceHandle ?? undefined,
        targetHandle: connection.targetHandle ?? undefined,
        type: "smoothstep",
        data: {
          condition: null,
          portWarning,
          validationError: null,
          runActive: false,
        },
      });
      setEdges((eds) => addEdge(newEdge, eds));
    },
    [readOnly, nodes, pushHistory, setEdges]
  );

  const handleAddCategory = React.useCallback(
    (category: NodeCategory, position?: { x: number; y: number }) => {
      if (readOnly) return;
      pushHistory();
      const meta = CATEGORY_MAP[category];
      const offset = (nodes.length % 6) * 26;
      const pos =
        position ??
        reactFlow.screenToFlowPosition({
          x: window.innerWidth * 0.45 + offset,
          y: window.innerHeight * 0.42 + offset,
        });
      const nextNode = createFlowNodeFromCategory(category, pos);
      nextNode.data.debugMode = debugMode;
      setNodes((prev) => [...prev, nextNode]);
      setSelectedNodeId(nextNode.id);
      setSelectedEdgeId(null);
      setNotice({
        variant: "info",
        title: `Added ${meta.label}`,
        message: `Node '${nextNode.id}' (${meta.defaultAgentId ?? "SYSTEM"}) placed on canvas.`,
      });
    },
    [readOnly, pushHistory, nodes.length, reactFlow, debugMode, setNodes]
  );

  const handleDragOver = React.useCallback(
    (event: React.DragEvent<HTMLDivElement>) => {
      event.preventDefault();
      event.dataTransfer.dropEffect = readOnly ? "none" : "move";
    },
    [readOnly]
  );

  const handleDrop = React.useCallback(
    (event: React.DragEvent<HTMLDivElement>) => {
      event.preventDefault();
      if (readOnly) return;
      const rawCategory = event.dataTransfer.getData(WORKFLOW_DRAG_MIME);
      if (!isNodeCategory(rawCategory)) return;
      const position = reactFlow.screenToFlowPosition({
        x: event.clientX,
        y: event.clientY,
      });
      handleAddCategory(rawCategory, position);
    },
    [readOnly, reactFlow, handleAddCategory]
  );

  const handleUpdateNode = React.useCallback(
    (
      nodeId: string,
      updates: {
        label?: string;
        agentId?: string | null;
        timeoutSeconds?: number;
        retryCount?: number;
        config?: Record<string, unknown>;
      }
    ) => {
      if (readOnly) return;
      setNodes((prev) =>
        prev.map((node) => {
          if (node.id !== nodeId) return node;
          return {
            ...node,
            data: {
              ...node.data,
              ...(updates.label !== undefined ? { label: updates.label } : {}),
              ...(updates.agentId !== undefined
                ? { agentId: updates.agentId }
                : {}),
              ...(updates.timeoutSeconds !== undefined
                ? { timeoutSeconds: updates.timeoutSeconds }
                : {}),
              ...(updates.retryCount !== undefined
                ? { retryCount: updates.retryCount }
                : {}),
              ...(updates.config !== undefined ? { config: updates.config } : {}),
            },
          };
        })
      );
    },
    [readOnly, setNodes]
  );

  const handleDeleteNode = React.useCallback(
    (nodeId: string) => {
      if (readOnly) return;
      pushHistory();
      const target = nodes.find((n) => n.id === nodeId);
      setNodes((prev) => prev.filter((n) => n.id !== nodeId));
      setEdges((prev) =>
        prev.filter((e) => e.source !== nodeId && e.target !== nodeId)
      );
      setSelectedNodeId(null);
      if (target?.data.isLocked) {
        setNotice({
          variant: "warning",
          title: "Locked Safety Node Removed",
          message: `Removed '${target.data.label}'. Re-run Validate to verify mandatory RISK gate enforcement.`,
        });
      }
    },
    [readOnly, pushHistory, nodes, setNodes, setEdges]
  );

  const handleUpdateEdge = React.useCallback(
    (edgeId: string, updates: { label?: string; condition?: string | null }) => {
      if (readOnly) return;
      setEdges((prev) =>
        prev.map((edge) => {
          if (edge.id !== edgeId) return edge;
          return decorateEdgeStyle({
            ...edge,
            ...(updates.label !== undefined ? { label: updates.label } : {}),
            data: {
              ...edge.data,
              ...(updates.condition !== undefined
                ? { condition: updates.condition }
                : {}),
            },
          });
        })
      );
    },
    [readOnly, setEdges]
  );

  const handleDeleteEdge = React.useCallback(
    (edgeId: string) => {
      if (readOnly) return;
      pushHistory();
      setEdges((prev) => prev.filter((e) => e.id !== edgeId));
      setSelectedEdgeId(null);
    },
    [readOnly, pushHistory, setEdges]
  );

  const handleUndo = React.useCallback(() => {
    if (readOnly || history.length === 0) return;
    const prevSnap = history[history.length - 1];
    if (!prevSnap) return;
    setHistory((h) => h.slice(0, -1));
    setNodes(prevSnap.nodes.map((n) => ({ ...n, data: { ...n.data, debugMode } })));
    setEdges(prevSnap.edges.map(decorateEdgeStyle));
    setWorkflowMeta(prevSnap.meta);
    setNotice({
      variant: "info",
      title: "Undid Last Change",
      message: "Restored previous graph snapshot.",
    });
  }, [readOnly, history, debugMode, setNodes, setEdges]);

  const handleClear = React.useCallback(() => {
    if (readOnly) return;
    if (nodes.length === 0 && edges.length === 0) return;
    clearAnimations();
    pushHistory();
    setNodes([]);
    setEdges([]);
    setSelectedNodeId(null);
    setSelectedEdgeId(null);
    setValidation(null);
    setValidationSource(null);
    setNotice({
      variant: "info",
      title: "Canvas Cleared",
      message: "Click Undo to restore the previous workflow graph.",
    });
  }, [readOnly, nodes.length, edges.length, clearAnimations, pushHistory, setNodes, setEdges]);

  /* ============================================================================
   * Toolbar Actions: Validate, Save/Version, Run, Bypass, Import/Export
   * ========================================================================== */

  const handleValidate = React.useCallback(async () => {
    setBusyAction("validate");
    const def = toWorkflowDefinition(workflowMeta, nodes, edges);
    const localResult = validateWorkflowLocally(nodes, edges, def.metadata);

    try {
      const remoteRaw = await api.workflows.validate(def);
      const remoteResult = normalizeValidationResponse(remoteRaw);
      if (!mountedRef.current) return;
      setBackendAvailable(true);
      setValidation(remoteResult);
      setValidationSource("backend");
      applyValidationToGraph(remoteResult, nodes, edges);
      setNotice({
        variant: remoteResult.valid
          ? remoteResult.warnings.length > 0
            ? "warning"
            : "success"
          : "danger",
        title: remoteResult.valid
          ? "Backend Validation Passed"
          : "Backend Validation Blocked Workflow",
        message: remoteResult.valid
          ? `${remoteResult.execution_order.length} nodes validated in DAG order (${remoteResult.warnings.length} warning(s)).`
          : `${remoteResult.errors.length} error(s) detected by WorkflowEngine.`,
      });
    } catch (err) {
      if (!mountedRef.current) return;
      setValidation(localResult);
      setValidationSource("local");
      applyValidationToGraph(localResult, nodes, edges);
      const detail = extractApiValidationDetails(err);
      setNotice({
        variant: localResult.valid ? "warning" : "danger",
        title: localResult.valid
          ? "Local Validation Passed (Backend Unavailable)"
          : "Validation Blocked (Local Mirror)",
        message: `${detail.message}. Applied strict client-side validator mirroring backend rules (${localResult.errors.length} error(s)).`,
      });
    } finally {
      if (mountedRef.current) setBusyAction(null);
    }
  }, [workflowMeta, nodes, edges, applyValidationToGraph]);

  const handleSave = React.useCallback(async () => {
    if (readOnly) return;
    setBusyAction("save");
    const def = toWorkflowDefinition(workflowMeta, nodes, edges);
    try {
      const saved = await api.workflows.save(def);
      if (!mountedRef.current) return;
      setBackendAvailable(true);
      setWorkflowMeta({
        workflow_id: saved.workflow_id,
        name: saved.name,
        description: saved.description ?? "",
        version: saved.version,
        is_active: saved.is_active,
      });
      setSavedWorkflows((prev) => {
        const exists = prev.some((w) => w.workflow_id === saved.workflow_id);
        return exists
          ? prev.map((w) => (w.workflow_id === saved.workflow_id ? saved : w))
          : [...prev, saved];
      });
      const validRes = validateWorkflowLocally(nodes, edges, saved.metadata);
      setValidation(validRes);
      setValidationSource("backend");
      applyValidationToGraph(validRes, nodes, edges);
      setNotice({
        variant: "success",
        title: `Saved Version v${saved.version}`,
        message: `Persisted '${saved.name}' (${saved.workflow_id}) to backend.`,
      });
    } catch (err) {
      if (!mountedRef.current) return;
      const details = extractApiValidationDetails(err);
      if (details.errors.length > 0) {
        const localFallback = validateWorkflowLocally(nodes, edges);
        const merged: WorkflowValidationResult = {
          valid: false,
          errors: details.errors,
          warnings: details.warnings,
          has_risk_gate: localFallback.has_risk_gate,
          has_cycle: details.errors.some((e) => e.startsWith("CYCLE_DETECTED")),
          unreachable_nodes: localFallback.unreachable_nodes,
          execution_order: [],
        };
        setValidation(merged);
        setValidationSource("backend");
        applyValidationToGraph(merged, nodes, edges);
      }
      setNotice({
        variant: "danger",
        title: "Save Blocked",
        message:
          details.errors.length > 0
            ? `${details.message}: ${details.errors[0]}`
            : details.message,
      });
    } finally {
      if (mountedRef.current) setBusyAction(null);
    }
  }, [readOnly, workflowMeta, nodes, edges, applyValidationToGraph]);

  const handleRun = React.useCallback(async () => {
    setBusyAction("run");
    const sym = runSymbol.trim().toUpperCase() || "EURUSD";
    try {
      const rawRun = await api.workflows.execute(workflowMeta.workflow_id, {
        symbol: sym,
      });
      const runRecord = rawRun as unknown as WorkflowRunRecord;
      if (!mountedRef.current) return;
      setBackendAvailable(true);
      setRuns((prev) => [runRecord, ...prev.filter((r) => r.workflow_run_id !== runRecord.workflow_run_id)]);
      setRunsDrawerOpen(true);
      animateExecutionTrace(runRecord);
      setNotice({
        variant: "success",
        title: `Run ${runRecord.workflow_run_id} Completed`,
        message: `Executed dry-run on ${sym} (${runRecord.account_mode}). risk_approved defaults false — AEGIS veto path respected.`,
      });
    } catch (err) {
      if (!mountedRef.current) return;
      const details = extractApiValidationDetails(err);
      if (details.errors.length > 0) {
        const localFallback = validateWorkflowLocally(nodes, edges);
        const merged: WorkflowValidationResult = {
          valid: false,
          errors: details.errors,
          warnings: details.warnings,
          has_risk_gate: localFallback.has_risk_gate,
          has_cycle: details.errors.some((e) => e.startsWith("CYCLE_DETECTED")),
          unreachable_nodes: localFallback.unreachable_nodes,
          execution_order: [],
        };
        setValidation(merged);
        setValidationSource("backend");
        applyValidationToGraph(merged, nodes, edges);
      }
      setNotice({
        variant: "danger",
        title: "Workflow Execution Rejected",
        message:
          details.errors.length > 0
            ? `${details.message}: ${details.errors[0]}`
            : `${details.message}. Ensure this workflow is saved and the backend API token is configured.`,
      });
    } finally {
      if (mountedRef.current) setBusyAction(null);
    }
  }, [runSymbol, workflowMeta.workflow_id, animateExecutionTrace, nodes, edges, applyValidationToGraph]);

  const handleLoadBypassSample = React.useCallback(() => {
    const sample = buildBypassSample();
    loadDefinitionIntoCanvas(sample.workflow, {
      recordHistory: true,
      autoValidate: true,
    });
    setNotice({
      variant: "danger",
      title: "RISK_GATE_BYPASS Test Graph Loaded",
      message:
        "Loaded TRIGGER -> STRATEGY -> EXECUTION without C01 AEGIS. Validator flagged the mandatory RISK_GATE_BYPASS error immediately.",
    });
  }, [loadDefinitionIntoCanvas]);

  const handleExportJson = React.useCallback(() => {
    const def = toWorkflowDefinition(workflowMeta, nodes, edges);
    const blob = new Blob([JSON.stringify(def, null, 2)], {
      type: "application/json",
    });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `${def.workflow_id}_v${def.version}.json`;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    URL.revokeObjectURL(url);
    setNotice({
      variant: "success",
      title: "Exported Workflow JSON",
      message: `Downloaded ${def.workflow_id}_v${def.version}.json.`,
    });
  }, [workflowMeta, nodes, edges]);

  const handleImportFile = React.useCallback(
    async (event: React.ChangeEvent<HTMLInputElement>) => {
      const file = event.target.files?.[0];
      event.target.value = "";
      if (!file || readOnly) return;
      try {
        const text = await file.text();
        const { workflow, error } = parseWorkflowJson(text);
        if (!workflow || error) {
          setNotice({
            variant: "danger",
            title: "JSON Import Failed",
            message: error ?? "Malformed workflow JSON.",
          });
          return;
        }
        loadDefinitionIntoCanvas(workflow, {
          recordHistory: true,
          autoValidate: true,
          label: `Imported '${workflow.name}' (${workflow.nodes.length} nodes, ${workflow.edges.length} edges).`,
        });
      } catch (err) {
        setNotice({
          variant: "danger",
          title: "JSON Import Failed",
          message: err instanceof Error ? err.message : "Could not read file.",
        });
      }
    },
    [readOnly, loadDefinitionIntoCanvas]
  );

  const handleSelectSaved = React.useCallback(
    (workflowId: string) => {
      if (!workflowId) return;
      const found = savedWorkflows.find((w) => w.workflow_id === workflowId);
      if (found) {
        loadDefinitionIntoCanvas(found, {
          recordHistory: true,
          autoValidate: true,
          label: `Loaded saved workflow '${found.name}' v${found.version}.`,
        });
        void fetchRuns(found.workflow_id);
      }
    },
    [savedWorkflows, loadDefinitionIntoCanvas, fetchRuns]
  );

  const handleSelectTemplate = React.useCallback(
    (templateId: string) => {
      if (!templateId) return;
      const found = templates.find((t) => t.workflow_id === templateId);
      if (found) {
        loadDefinitionIntoCanvas(found, {
          recordHistory: true,
          autoValidate: true,
          label: `Loaded template '${found.name}' (${templatesSource}).`,
        });
        if (backendAvailable) {
          void fetchRuns(found.workflow_id);
        }
      }
    },
    [templates, templatesSource, backendAvailable, loadDefinitionIntoCanvas, fetchRuns]
  );

  const focusNodeByError = React.useCallback(
    (errorText: string) => {
      const target = nodes.find(
        (n) =>
          errorText.includes(`'${n.id}'`) ||
          errorText.includes(`nodes.${n.id}.`) ||
          errorText.includes(`-> ${n.id}`)
      );
      if (target) {
        setSelectedNodeId(target.id);
        setSelectedEdgeId(null);
        void reactFlow.setCenter(
          target.position.x + 116,
          target.position.y + 56,
          { zoom: 1.05, duration: 280 }
        );
      }
    },
    [nodes, reactFlow]
  );

  const selectedNode = React.useMemo(
    () => nodes.find((n) => n.id === selectedNodeId) ?? null,
    [nodes, selectedNodeId]
  );
  const selectedEdge = React.useMemo(
    () => edges.find((e) => e.id === selectedEdgeId) ?? null,
    [edges, selectedEdgeId]
  );

  const hasRiskGateBypass = Boolean(
    validation?.errors.some((err) => err.startsWith("RISK_GATE_BYPASS"))
  );

  return (
    <div className="nexus-workflow-shell flex h-[calc(100vh-5.5rem)] min-h-[640px] flex-col overflow-hidden rounded-lg border border-[#25334a] bg-[#0b111c]">
      {/* Scoped dark-navy React Flow theme overrides */}
      <style>{`
        .nexus-workflow-shell .react-flow {
          background-color: #0b111c;
        }
        .nexus-workflow-shell .react-flow__controls {
          background-color: #111827;
          border: 1px solid #25334a;
          border-radius: 6px;
          box-shadow: 0 8px 20px rgba(0, 0, 0, 0.45);
          overflow: hidden;
        }
        .nexus-workflow-shell .react-flow__controls-button {
          background-color: #111827;
          border-bottom: 1px solid #25334a;
          color: #cbd5e1;
          fill: #cbd5e1;
        }
        .nexus-workflow-shell .react-flow__controls-button:hover {
          background-color: #172133;
          color: #5eead4;
          fill: #5eead4;
        }
        .nexus-workflow-shell .react-flow__controls-button:last-child {
          border-bottom: none;
        }
        .nexus-workflow-shell .react-flow__minimap {
          background-color: #111827;
          border: 1px solid #25334a;
          border-radius: 6px;
        }
        .nexus-workflow-shell .react-flow__attribution {
          background-color: rgba(11, 17, 28, 0.75);
          color: #64748b;
          font-size: 9px;
          padding: 2px 6px;
          border-radius: 4px 0 0 0;
        }
        .nexus-workflow-shell .react-flow__attribution a {
          color: #8fa1bb;
        }
        .nexus-workflow-shell .react-flow__edge.selected .react-flow__edge-path {
          stroke: #14b8a6;
          stroke-width: 2.8;
        }
      `}</style>

      {/* Top Toolbar */}
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-[#25334a] bg-[#111827] px-3 py-2">
        <div className="flex flex-wrap items-center gap-2 min-w-0">
          <div className="flex items-center gap-2 pr-2 border-r border-[#25334a]">
            <WorkflowIcon
              className="h-4 w-4 text-[#14b8a6] shrink-0"
              aria-hidden="true"
            />
            <div className="leading-tight">
              <h1 className="text-xs font-semibold text-[#e5edf8] whitespace-nowrap">
                Workflow Editor
              </h1>
              <p className="font-mono-num text-[9.5px] text-[#8fa1bb] whitespace-nowrap">
                {workflowMeta.name} · v{workflowMeta.version}
              </p>
            </div>
          </div>

          {/* Saved Workflows Selector */}
          <div className="w-44">
            <Select
              aria-label="Load saved workflow"
              value=""
              onChange={(e) => handleSelectSaved(e.target.value)}
              className="h-8 text-xs"
            >
              <option value="">
                {savedWorkflows.length > 0
                  ? `Load Saved (${savedWorkflows.length})`
                  : "Saved Workflows"}
              </option>
              {savedWorkflows.map((wf) => (
                <option key={wf.workflow_id} value={wf.workflow_id}>
                  {wf.name} (v{wf.version})
                </option>
              ))}
            </Select>
          </div>

          {/* Built-in Templates Selector */}
          <div className="w-52">
            <Select
              aria-label="Load built-in template"
              value=""
              onChange={(e) => handleSelectTemplate(e.target.value)}
              className="h-8 text-xs"
            >
              <option value="">
                Templates ({templatesSource === "backend" ? "Live" : "Local"})
              </option>
              {templates.map((tmpl) => (
                <option key={tmpl.workflow_id} value={tmpl.workflow_id}>
                  {tmpl.name}
                </option>
              ))}
            </Select>
          </div>

          {/* Backend status pill */}
          <Badge
            variant={
              backendAvailable === true
                ? "emerald"
                : backendAvailable === false
                ? "amber"
                : "outline"
            }
            className="text-[10px]"
          >
            {backendAvailable === true
              ? "API Online"
              : backendAvailable === false
              ? "Offline Mode"
              : "Connecting..."}
          </Badge>
        </div>

        {/* Action Controls */}
        <div className="flex flex-wrap items-center gap-1.5">
          <Button
            variant="secondary"
            size="sm"
            onClick={() => void handleValidate()}
            disabled={busyAction !== null}
            className="h-8 text-xs"
          >
            <ShieldCheck className="h-3.5 w-3.5 text-[#14b8a6]" />
            Validate
          </Button>

          <Button
            variant="danger"
            size="sm"
            onClick={handleLoadBypassSample}
            disabled={busyAction !== null}
            title="Loads TRIGGER -> STRATEGY -> EXECUTION to verify mandatory RISK_GATE_BYPASS enforcement"
            className="h-8 text-xs"
          >
            <ShieldAlert className="h-3.5 w-3.5" />
            Test Bypass
          </Button>

          <Button
            variant="secondary"
            size="sm"
            onClick={() => void handleSave()}
            disabled={readOnly || busyAction !== null}
            className="h-8 text-xs"
          >
            <Save className="h-3.5 w-3.5" />
            Save
          </Button>

          <div className="flex items-center gap-1 rounded-md border border-[#25334a] bg-[#0b111c] pl-2 pr-1">
            <Input
              aria-label="Execution symbol"
              value={runSymbol}
              onChange={(e) => setRunSymbol(e.target.value.toUpperCase())}
              className="h-7 w-[72px] border-0 bg-transparent px-0 font-mono-num text-[11px] focus-visible:ring-0"
              maxLength={12}
              placeholder="EURUSD"
            />
            <Button
              variant="default"
              size="sm"
              onClick={() => void handleRun()}
              disabled={busyAction !== null}
              className="h-6 px-2.5 text-[11px]"
            >
              <Play className="h-3 w-3" />
              Run
            </Button>
          </div>

          {/* Import / Export */}
          <input
            ref={fileInputRef}
            type="file"
            accept="application/json,.json"
            onChange={(e) => void handleImportFile(e)}
            className="hidden"
          />
          <Button
            variant="outline"
            size="sm"
            disabled={readOnly}
            onClick={() => fileInputRef.current?.click()}
            title="Import Workflow JSON"
            className="h-8 px-2.5 text-xs"
          >
            <Upload className="h-3.5 w-3.5" />
            <span className="hidden xl:inline">Import</span>
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={handleExportJson}
            title="Export Workflow JSON"
            className="h-8 px-2.5 text-xs"
          >
            <Download className="h-3.5 w-3.5" />
            <span className="hidden xl:inline">Export</span>
          </Button>

          {/* Undo / Clear */}
          <Button
            variant="ghost"
            size="sm"
            disabled={readOnly || history.length === 0}
            onClick={handleUndo}
            title="Undo last graph change"
            className="h-8 px-2 text-xs"
          >
            <Undo2 className="h-3.5 w-3.5" />
          </Button>
          <Button
            variant="ghost"
            size="sm"
            disabled={readOnly || (nodes.length === 0 && edges.length === 0)}
            onClick={handleClear}
            title="Clear canvas"
            className="h-8 px-2 text-xs hover:text-[#fca5a5]"
          >
            <Trash2 className="h-3.5 w-3.5" />
          </Button>

          {/* Toggles: Debug Mode & Read-Only Live View */}
          <Button
            variant={debugMode ? "success" : "outline"}
            size="sm"
            onClick={() => setDebugMode((d) => !d)}
            aria-pressed={debugMode}
            className="h-8 px-2.5 text-xs"
          >
            <Bug className="h-3.5 w-3.5" />
            <span className="hidden lg:inline">Debug</span>
          </Button>
          <Button
            variant={readOnly ? "secondary" : "outline"}
            size="sm"
            onClick={() => setReadOnly((r) => !r)}
            aria-pressed={readOnly}
            className={cn(
              "h-8 px-2.5 text-xs",
              readOnly && "border-[#f59e0b]/60 bg-[#f59e0b]/15 text-[#fcd34d]"
            )}
          >
            {readOnly ? (
              <Eye className="h-3.5 w-3.5" />
            ) : (
              <EyeOff className="h-3.5 w-3.5" />
            )}
            <span className="hidden lg:inline">
              {readOnly ? "Live View" : "Edit Mode"}
            </span>
          </Button>
        </div>
      </header>

      {/* Mandatory RISK_GATE_BYPASS Alert Banner */}
      {hasRiskGateBypass && validation && (
        <div
          role="alert"
          data-testid="risk-gate-bypass-alert"
          className="flex items-start justify-between gap-3 border-b border-[#ef4444]/60 bg-[#ef4444]/18 px-4 py-2.5 text-xs text-[#fecaca]"
        >
          <div className="flex items-start gap-2.5 min-w-0">
            <ShieldAlert
              className="mt-0.5 h-4 w-4 shrink-0 text-[#ef4444]"
              aria-hidden="true"
            />
            <div className="space-y-0.5 min-w-0">
              <p className="font-semibold text-[#fee2e2] tracking-wide">
                MANDATORY RISK_GATE_BYPASS ENFORCEMENT — EXECUTION BLOCKED
              </p>
              <p className="font-mono-num text-[11px] leading-snug break-words">
                {validation.errors
                  .filter((e) => e.startsWith("RISK_GATE_BYPASS"))
                  .join(" • ")}
              </p>
            </div>
          </div>
          <Badge variant="crimson" className="shrink-0 font-mono-num">
            C01_AEGIS REQUIRED
          </Badge>
        </div>
      )}

      {/* Validation Summary & Crisp Error Badges Strip */}
      {validation && (validation.errors.length > 0 || validation.warnings.length > 0 || validation.valid) && (
        <div className="flex flex-wrap items-center gap-1.5 border-b border-[#25334a] bg-[#0e1522] px-3 py-1.5 text-[11px]">
          <Badge
            variant={validation.valid ? "emerald" : "crimson"}
            className="text-[10px]"
          >
            {validation.valid ? (
              <CheckCircle2 className="h-3 w-3" />
            ) : (
              <AlertCircle className="h-3 w-3" />
            )}
            {validation.valid ? "VALID DAG" : `${validation.errors.length} ERRORS`}
          </Badge>

          {validationSource && (
            <span className="font-mono-num text-[10px] text-[#64748b] pr-1">
              [{validationSource}]
            </span>
          )}

          {validation.errors.map((err, idx) => (
            <button
              key={`err-${idx}-${err}`}
              type="button"
              onClick={() => focusNodeByError(err)}
              title={err}
              className="inline-flex max-w-[320px] items-center gap-1 truncate rounded border border-[#ef4444]/50 bg-[#ef4444]/12 px-2 py-0.5 font-mono-num text-[10px] font-medium text-[#fca5a5] hover:bg-[#ef4444]/22"
            >
              <AlertCircle className="h-2.5 w-2.5 shrink-0" />
              <span className="truncate">{extractErrorCode(err)}</span>
            </button>
          ))}

          {validation.warnings.slice(0, 4).map((warn, idx) => (
            <button
              key={`warn-${idx}-${warn}`}
              type="button"
              onClick={() => focusNodeByError(warn)}
              title={warn}
              className="inline-flex max-w-[260px] items-center gap-1 truncate rounded border border-[#f59e0b]/45 bg-[#f59e0b]/12 px-2 py-0.5 font-mono-num text-[10px] font-medium text-[#fcd34d] hover:bg-[#f59e0b]/22"
            >
              <TriangleAlert className="h-2.5 w-2.5 shrink-0" />
              <span className="truncate">{extractErrorCode(warn)}</span>
            </button>
          ))}

          {validation.valid && validation.execution_order.length > 0 && (
            <span
              className="ml-auto hidden truncate font-mono-num text-[10px] text-[#8fa1bb] xl:inline max-w-[480px]"
              title={validation.execution_order.join(" → ")}
            >
              Order: {validation.execution_order.join(" → ")}
            </span>
          )}
        </div>
      )}

      {/* Action Feedback Notice */}
      {notice && (
        <div className="border-b border-[#25334a] bg-[#0b111c] px-3 py-1.5">
          <Alert
            variant={notice.variant}
            title={notice.title}
            className="py-1.5 px-3 text-[11px]"
          >
            <div className="flex items-center justify-between gap-2">
              <span>{notice.message}</span>
              <button
                type="button"
                onClick={() => setNotice(null)}
                className="shrink-0 text-[10px] font-semibold underline opacity-80 hover:opacity-100"
              >
                Dismiss
              </button>
            </div>
          </Alert>
        </div>
      )}

      {/* Main Workspace: Left Palette | React Flow Canvas | Right Inspector */}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        <WorkflowPalette
          readOnly={readOnly}
          onAddCategory={(cat) => handleAddCategory(cat)}
        />

        <div
          className="relative min-w-0 flex-1"
          onDragOver={handleDragOver}
          onDrop={handleDrop}
        >
          {nodes.length === 0 && (
            <div className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center p-6">
              <div className="rounded-lg border border-dashed border-[#25334a] bg-[#111827]/90 px-6 py-5 text-center space-y-2 max-w-sm">
                <FolderOpen className="mx-auto h-6 w-6 text-[#14b8a6]" />
                <p className="text-xs font-semibold text-[#e5edf8]">
                  Empty Workflow Canvas
                </p>
                <p className="text-[11px] text-[#8fa1bb]">
                  Drag any of the 18 node categories from the left palette, load a built-in template, or click Test Bypass to verify Risk Gate checks.
                </p>
              </div>
            </div>
          )}

          <ReactFlow<WorkflowFlowNode, WorkflowFlowEdge>
            nodes={nodes}
            edges={edges}
            nodeTypes={NODE_TYPES}
            onNodesChange={readOnly ? undefined : onNodesChange}
            onEdgesChange={readOnly ? undefined : onEdgesChange}
            onConnect={handleConnect}
            onNodeDragStart={() => {
              if (!readOnly) pushHistory();
            }}
            onSelectionChange={({ nodes: selNodes, edges: selEdges }) => {
              const firstNode = selNodes[0];
              const firstEdge = selEdges[0];
              setSelectedNodeId(firstNode ? firstNode.id : null);
              setSelectedEdgeId(!firstNode && firstEdge ? firstEdge.id : null);
            }}
            nodesDraggable={!readOnly}
            nodesConnectable={!readOnly}
            elementsSelectable={true}
            deleteKeyCode={readOnly ? null : ["Backspace", "Delete"]}
            fitView
            fitViewOptions={{ padding: 0.16 }}
            minZoom={0.2}
            maxZoom={2.0}
            proOptions={{ hideAttribution: true }}
            defaultEdgeOptions={{ type: "smoothstep" }}
          >
            <Background
              variant={BackgroundVariant.Dots}
              color="#25334a"
              gap={20}
              size={1.2}
            />
            <Controls showInteractive={!readOnly} />
            <MiniMap
              pannable
              zoomable
              maskColor="rgba(11, 17, 28, 0.72)"
              nodeStrokeWidth={2}
              nodeColor={(n) => {
                const data = n.data as Partial<Record<string, unknown>> | undefined;
                const errs = data?.validationErrors;
                if (Array.isArray(errs) && errs.length > 0) {
                  return "#ef4444";
                }
                const cat = data?.category;
                return isNodeCategory(cat)
                  ? CATEGORY_MAP[cat].accentColor
                  : "#3b82f6";
              }}
            />
          </ReactFlow>

          {readOnly && (
            <div className="pointer-events-none absolute top-3 left-3 z-10 inline-flex items-center gap-1.5 rounded border border-[#f59e0b]/50 bg-[#111827]/95 px-2.5 py-1 text-[10.5px] font-semibold text-[#fcd34d]">
              <Eye className="h-3.5 w-3.5" aria-hidden="true" />
              READ-ONLY LIVE VIEW (Edits Locked)
            </div>
          )}
        </div>

        <WorkflowInspector
          selectedNode={selectedNode}
          selectedEdge={selectedEdge}
          nodes={nodes}
          edges={edges}
          workflowMeta={workflowMeta}
          validation={validation}
          readOnly={readOnly}
          onUpdateNode={handleUpdateNode}
          onDeleteNode={handleDeleteNode}
          onUpdateEdge={handleUpdateEdge}
          onDeleteEdge={handleDeleteEdge}
          onUpdateWorkflowMeta={(updates) => {
            if (!readOnly) {
              setWorkflowMeta((prev) => ({ ...prev, ...updates }));
            }
          }}
          onClearSelection={() => {
            setSelectedNodeId(null);
            setSelectedEdgeId(null);
          }}
        />
      </div>

      {/* Bottom Collapsible Run History Drawer */}
      <WorkflowRunsDrawer
        open={runsDrawerOpen}
        onToggle={() => setRunsDrawerOpen((o) => !o)}
        runs={runs}
        loading={runsLoading}
        error={runsError}
        activeRunId={activeRunId}
        onRefresh={() => void fetchRuns(workflowMeta.workflow_id)}
        onReplayTrace={animateExecutionTrace}
      />
    </div>
  );
}

export function WorkflowEditor() {
  return (
    <ReactFlowProvider>
      <WorkflowEditorInner />
    </ReactFlowProvider>
  );
}

export default WorkflowEditor;

"""DAG Workflow Engine supporting all 18 NEXUS node categories, strict validation, and LangGraph compilation."""

from __future__ import annotations

import re
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Literal, TypedDict

from langgraph.graph import END, StateGraph

from nexus.agents.roster import get_roster_entry
from nexus.schemas.workflow import (
    WorkflowDefinition,
    WorkflowEdge,
    WorkflowNode,
    WorkflowValidationResult,
)


class NodeCategory(StrEnum):
    """All 18 canonical NEXUS workflow node categories (Section 24)."""

    TRIGGER = "TRIGGER"
    MARKET_DATA = "MARKET_DATA"
    TECHNICAL_ANALYSIS = "TECHNICAL_ANALYSIS"
    ICT_SMC = "ICT_SMC"
    PRICE_ACTION = "PRICE_ACTION"
    FUNDAMENTAL = "FUNDAMENTAL"
    NEWS = "NEWS"
    SENTIMENT = "SENTIMENT"
    MACHINE_LEARNING = "MACHINE_LEARNING"
    STRATEGY = "STRATEGY"
    CONDITIONAL = "CONDITIONAL"
    SIGNAL_FUSION = "SIGNAL_FUSION"
    RISK = "RISK"
    EXECUTION = "EXECUTION"
    MONITORING = "MONITORING"
    JOURNAL = "JOURNAL"
    EVALUATION = "EVALUATION"
    NOTIFICATION = "NOTIFICATION"


SchemaNodeType = Literal["TRIGGER", "AGENT", "CONDITION", "RISK_GATE", "EXECUTION", "SINK"]

CATEGORY_TO_SCHEMA_NODE_TYPE: dict[NodeCategory, SchemaNodeType] = {
    NodeCategory.TRIGGER: "TRIGGER",
    NodeCategory.MARKET_DATA: "AGENT",
    NodeCategory.TECHNICAL_ANALYSIS: "AGENT",
    NodeCategory.ICT_SMC: "AGENT",
    NodeCategory.PRICE_ACTION: "AGENT",
    NodeCategory.FUNDAMENTAL: "AGENT",
    NodeCategory.NEWS: "AGENT",
    NodeCategory.SENTIMENT: "AGENT",
    NodeCategory.MACHINE_LEARNING: "AGENT",
    NodeCategory.STRATEGY: "AGENT",
    NodeCategory.CONDITIONAL: "CONDITION",
    NodeCategory.SIGNAL_FUSION: "AGENT",
    NodeCategory.RISK: "RISK_GATE",
    NodeCategory.EXECUTION: "EXECUTION",
    NodeCategory.MONITORING: "AGENT",
    NodeCategory.JOURNAL: "SINK",
    NodeCategory.EVALUATION: "SINK",
    NodeCategory.NOTIFICATION: "SINK",
}

CATEGORY_DEFAULT_AGENTS: dict[NodeCategory, str | None] = {
    NodeCategory.TRIGGER: None,
    NodeCategory.MARKET_DATA: "A01_SCOUT",
    NodeCategory.TECHNICAL_ANALYSIS: "B04_BLAZE",
    NodeCategory.ICT_SMC: "B01_GHOST",
    NodeCategory.PRICE_ACTION: "B03_CANDLE",
    NodeCategory.FUNDAMENTAL: "A04_MACRO",
    NodeCategory.NEWS: "A07_SENTINEL",
    NodeCategory.SENTIMENT: "A05_PULSE",
    NodeCategory.MACHINE_LEARNING: "B08_NEURON",
    NodeCategory.STRATEGY: "B04_BLAZE",
    NodeCategory.CONDITIONAL: None,
    NodeCategory.SIGNAL_FUSION: "B09_FUSION",
    NodeCategory.RISK: "C01_AEGIS",
    NodeCategory.EXECUTION: "D01_STRIKE",
    NodeCategory.MONITORING: "D02_RADAR",
    NodeCategory.JOURNAL: "E03_SCRIBE",
    NodeCategory.EVALUATION: "E02_METRIC",
    NodeCategory.NOTIFICATION: "E04_ARGUS",
}


@dataclass(frozen=True)
class PortSpec:
    accepts: frozenset[str]
    emits: frozenset[str]


CATEGORY_PORTS: dict[NodeCategory, PortSpec] = {
    NodeCategory.TRIGGER: PortSpec(accepts=frozenset(), emits=frozenset({"EVENT", "ANY"})),
    NodeCategory.MARKET_DATA: PortSpec(accepts=frozenset({"EVENT", "MARKET", "ANY"}), emits=frozenset({"MARKET"})),
    NodeCategory.TECHNICAL_ANALYSIS: PortSpec(accepts=frozenset({"MARKET", "EVENT"}), emits=frozenset({"EVIDENCE", "FEATURES"})),
    NodeCategory.ICT_SMC: PortSpec(accepts=frozenset({"MARKET", "EVENT"}), emits=frozenset({"EVIDENCE", "FEATURES"})),
    NodeCategory.PRICE_ACTION: PortSpec(accepts=frozenset({"MARKET", "EVENT"}), emits=frozenset({"EVIDENCE", "FEATURES"})),
    NodeCategory.FUNDAMENTAL: PortSpec(accepts=frozenset({"MARKET", "EVENT"}), emits=frozenset({"EVIDENCE", "CONTEXT"})),
    NodeCategory.NEWS: PortSpec(accepts=frozenset({"MARKET", "EVENT"}), emits=frozenset({"EVIDENCE", "CONTEXT", "GATE"})),
    NodeCategory.SENTIMENT: PortSpec(accepts=frozenset({"MARKET", "EVENT"}), emits=frozenset({"EVIDENCE", "CONTEXT"})),
    NodeCategory.MACHINE_LEARNING: PortSpec(accepts=frozenset({"MARKET", "FEATURES"}), emits=frozenset({"EVIDENCE", "PREDICTION"})),
    NodeCategory.STRATEGY: PortSpec(
        accepts=frozenset({"MARKET", "FEATURES", "EVIDENCE", "CONTEXT", "PREDICTION", "GATE"}),
        emits=frozenset({"EVIDENCE", "PROPOSAL"}),
    ),
    NodeCategory.CONDITIONAL: PortSpec(
        accepts=frozenset({"EVENT", "MARKET", "EVIDENCE", "FEATURES", "CONTEXT", "PREDICTION", "GATE", "PROPOSAL", "RISK_DECISION", "EXECUTION"}),
        emits=frozenset({"EVENT", "MARKET", "EVIDENCE", "PROPOSAL", "RISK_DECISION", "EXECUTION"}),
    ),
    NodeCategory.SIGNAL_FUSION: PortSpec(
        accepts=frozenset({"EVIDENCE", "FEATURES", "CONTEXT", "PREDICTION", "PROPOSAL", "GATE"}),
        emits=frozenset({"PROPOSAL", "EVIDENCE"}),
    ),
    NodeCategory.RISK: PortSpec(
        accepts=frozenset({"PROPOSAL", "EVIDENCE", "CONTEXT", "GATE", "EVENT"}),
        emits=frozenset({"RISK_DECISION"}),
    ),
    NodeCategory.EXECUTION: PortSpec(
        accepts=frozenset({"RISK_DECISION"}),
        emits=frozenset({"EXECUTION"}),
    ),
    NodeCategory.MONITORING: PortSpec(
        accepts=frozenset({"EXECUTION", "RISK_DECISION", "EVENT", "MARKET"}),
        emits=frozenset({"MONITOR", "EVENT"}),
    ),
    NodeCategory.JOURNAL: PortSpec(
        accepts=frozenset({"EXECUTION", "RISK_DECISION", "MONITOR", "PROPOSAL", "EVIDENCE", "EVALUATION", "EVENT"}),
        emits=frozenset({"RECORD"}),
    ),
    NodeCategory.EVALUATION: PortSpec(
        accepts=frozenset({"EXECUTION", "RISK_DECISION", "MONITOR", "RECORD", "EVENT"}),
        emits=frozenset({"EVALUATION", "RECORD"}),
    ),
    NodeCategory.NOTIFICATION: PortSpec(
        accepts=frozenset({"EXECUTION", "RISK_DECISION", "MONITOR", "RECORD", "EVALUATION", "EVENT", "EVIDENCE"}),
        emits=frozenset(),
    ),
}

_FORBIDDEN_CODE_KEYS = frozenset(
    {
        "eval",
        "exec",
        "code",
        "script",
        "shell",
        "__import__",
        "subprocess",
        "os_system",
        "popen",
        "compile",
        "python_code",
        "command",
    }
)

_FORBIDDEN_CODE_VALUE_RE = re.compile(
    r"(__import__\s*\(|subprocess\.|os\.system\s*\(|\beval\s*\(|\bexec\s*\(|\bpopen\s*\()",
    re.IGNORECASE,
)


class WorkflowValidationError(ValueError):
    """Raised when attempting to compile an invalid or unsafe workflow graph."""

    def __init__(self, result: WorkflowValidationResult) -> None:
        self.result = result
        super().__init__(f"Workflow validation failed: {'; '.join(result.errors)}")


class WorkflowState(TypedDict, total=False):
    workflow_id: str
    symbol: str
    timeframe: str
    node_outputs: dict[str, Any]
    risk_approved: bool
    executed: bool
    halted: bool
    errors: list[str]
    trace: list[str]


def _scan_code_injection(value: Any, path: str, errors: list[str]) -> None:
    if isinstance(value, dict):
        for key, val in value.items():
            key_str = str(key)
            if key_str.lower() in _FORBIDDEN_CODE_KEYS:
                errors.append(f"CODE_INJECTION_BLOCKED: forbidden field '{key_str}' at {path}.")
            _scan_code_injection(val, f"{path}.{key_str}", errors)
    elif isinstance(value, (list, tuple)):
        for idx, item in enumerate(value):
            _scan_code_injection(item, f"{path}[{idx}]", errors)
    elif isinstance(value, str):
        match = _FORBIDDEN_CODE_VALUE_RE.search(value)
        if match:
            errors.append(
                f"CODE_INJECTION_BLOCKED: forbidden expression '{match.group(1)}' at {path}."
            )


def _normalize_raw_definition(definition: WorkflowDefinition | dict[str, Any]) -> tuple[WorkflowDefinition | None, dict[str, str], list[str]]:
    """Accept canonical ``WorkflowDefinition`` OR dict payload using 18-category ``node_type``."""
    if isinstance(definition, WorkflowDefinition):
        cats: dict[str, str] = {}
        for node in definition.nodes:
            explicit = node.config.get("category") or node.config.get("node_category")
            if explicit is not None:
                cats[node.node_id] = str(explicit).strip().upper()
        return definition, cats, []

    if not isinstance(definition, dict):
        return None, {}, ["INVALID_DEFINITION: expected WorkflowDefinition or dict."]

    errors: list[str] = []
    raw_nodes = definition.get("nodes") or []
    parsed_nodes: list[WorkflowNode] = []
    explicit_cats: dict[str, str] = {}

    for raw_n in raw_nodes:
        if not isinstance(raw_n, dict):
            errors.append("INVALID_NODE: node must be an object.")
            continue
        nid = str(raw_n.get("node_id", "")).strip()
        raw_type = str(raw_n.get("node_type", "")).strip().upper()
        cfg = dict(raw_n.get("config") or {})
        raw_cat = str(cfg.get("category") or cfg.get("node_category") or raw_type).strip().upper()
        if raw_cat in NodeCategory._value2member_map_:
            cat_enum = NodeCategory(raw_cat)
            schema_type = CATEGORY_TO_SCHEMA_NODE_TYPE[cat_enum]
            cfg.setdefault("category", cat_enum.value)
            explicit_cats[nid] = cat_enum.value
        elif raw_type in {"TRIGGER", "AGENT", "CONDITION", "RISK_GATE", "EXECUTION", "SINK"}:
            schema_type = raw_type  # type: ignore[assignment]
            if cfg.get("category") or cfg.get("node_category"):
                explicit_cats[nid] = raw_cat
        else:
            errors.append(f"INVALID_NODE_CATEGORY: node '{nid}' has unknown type/category '{raw_cat}'.")
            continue

        parsed_nodes.append(
            WorkflowNode(
                node_id=nid,
                node_type=schema_type,
                label=str(raw_n.get("label") or nid),
                agent_id=raw_n.get("agent_id"),
                position_x=float(raw_n.get("position_x", 0.0) or 0.0),
                position_y=float(raw_n.get("position_y", 0.0) or 0.0),
                config=cfg,
                is_locked=bool(raw_n.get("is_locked", False)),
            )
        )

    parsed_edges: list[WorkflowEdge] = []
    for raw_e in definition.get("edges") or []:
        if not isinstance(raw_e, dict):
            errors.append("INVALID_EDGE: edge must be an object.")
            continue
        parsed_edges.append(
            WorkflowEdge(
                edge_id=str(raw_e.get("edge_id", "")).strip(),
                source=str(raw_e.get("source", "")).strip(),
                target=str(raw_e.get("target", "")).strip(),
                label=raw_e.get("label"),
                condition=raw_e.get("condition"),
                animated=bool(raw_e.get("animated", False)),
            )
        )

    if errors:
        return None, explicit_cats, errors

    wf = WorkflowDefinition(
        workflow_id=str(definition.get("workflow_id") or "custom_workflow"),
        name=str(definition.get("name") or "Custom Workflow"),
        description=str(definition.get("description") or ""),
        version=int(definition.get("version", 1)),
        is_active=bool(definition.get("is_active", True)),
        nodes=parsed_nodes,
        edges=parsed_edges,
        metadata=dict(definition.get("metadata") or {}),
    )
    return wf, explicit_cats, []


def _resolve_node_category(node: WorkflowNode, explicit_override: str | None = None) -> NodeCategory | None:
    raw_cat = explicit_override or node.config.get("category") or node.config.get("node_category")
    if raw_cat is not None:
        key = str(raw_cat).strip().upper()
        if key in NodeCategory._value2member_map_:
            return NodeCategory(key)
        return None

    # Infer cleanly from canonical schema node_type when category omitted.
    if node.node_type == "TRIGGER":
        return NodeCategory.TRIGGER
    if node.node_type == "CONDITION":
        return NodeCategory.CONDITIONAL
    if node.node_type == "RISK_GATE":
        return NodeCategory.RISK
    if node.node_type == "EXECUTION":
        return NodeCategory.EXECUTION
    if node.node_type == "SINK":
        hint = f"{node.label} {node.agent_id or ''}".upper()
        if "EVAL" in hint or "METRIC" in hint or "E02" in hint:
            return NodeCategory.EVALUATION
        if "NOTIF" in hint or "ALERT" in hint or "ARGUS" in hint:
            return NodeCategory.NOTIFICATION
        return NodeCategory.JOURNAL
    if node.node_type == "AGENT":
        hint = f"{node.label} {node.agent_id or ''}".upper()
        if "SCOUT" in hint or "A01" in hint or "DATA" in hint:
            return NodeCategory.MARKET_DATA
        if "FUSION" in hint or "B09" in hint:
            return NodeCategory.SIGNAL_FUSION
        if "GHOST" in hint or "ICT" in hint or "SMC" in hint or "B01" in hint:
            return NodeCategory.ICT_SMC
        if "CANDLE" in hint or "PRICE" in hint or "B03" in hint:
            return NodeCategory.PRICE_ACTION
        if "BLAZE" in hint or "EMA" in hint or "TECH" in hint or "B04" in hint:
            return NodeCategory.TECHNICAL_ANALYSIS
        if "MACRO" in hint or "FUND" in hint or "A04" in hint:
            return NodeCategory.FUNDAMENTAL
        if "SENTINEL" in hint or "NEWS" in hint or "A07" in hint:
            return NodeCategory.NEWS
        if "PULSE" in hint or "SENT" in hint or "A05" in hint:
            return NodeCategory.SENTIMENT
        if "NEURON" in hint or "ML" in hint or "B08" in hint:
            return NodeCategory.MACHINE_LEARNING
        if "RADAR" in hint or "MON" in hint or "D02" in hint:
            return NodeCategory.MONITORING
        if "STRAT" in hint:
            return NodeCategory.STRATEGY
    return None


class WorkflowEngine:
    """Validates, stores built-in templates for, and compiles NEXUS DAG workflows into LangGraph."""

    SUPPORTED_NODE_CATEGORIES: tuple[NodeCategory, ...] = tuple(NodeCategory)

    def validate_workflow(
        self,
        definition: WorkflowDefinition | dict[str, Any],
    ) -> WorkflowValidationResult:
        """Validate workflow topology, 18-category types, ports, code safety, and mandatory RISK gate."""
        wf, explicit_cats, pre_errors = _normalize_raw_definition(definition)
        if wf is None:
            return WorkflowValidationResult(valid=False, errors=pre_errors)

        errors: list[str] = []
        warnings: list[str] = []

        # 1. Code-injection defense on metadata, nodes, and edges.
        _scan_code_injection(wf.metadata, "metadata", errors)
        if not wf.nodes:
            errors.append("EMPTY_WORKFLOW: workflow must contain at least one node.")
            return WorkflowValidationResult(valid=False, errors=errors, warnings=warnings)

        node_map: dict[str, WorkflowNode] = {}
        categories: dict[str, NodeCategory] = {}
        for node in wf.nodes:
            if not node.node_id.strip():
                errors.append("INVALID_NODE_ID: node_id cannot be empty.")
                continue
            if node.node_id in node_map:
                errors.append(f"DUPLICATE_NODE_ID: '{node.node_id}' appears multiple times.")
                continue
            node_map[node.node_id] = node

            _scan_code_injection(node.config, f"nodes.{node.node_id}.config", errors)
            _scan_code_injection(node.label, f"nodes.{node.node_id}.label", errors)

            cat = _resolve_node_category(node, explicit_cats.get(node.node_id))
            if cat is None:
                errors.append(
                    f"INVALID_NODE_CATEGORY: node '{node.node_id}' does not map to any of the 18 NEXUS categories."
                )
            else:
                categories[node.node_id] = cat
                expected_schema_type = CATEGORY_TO_SCHEMA_NODE_TYPE[cat]
                if node.node_type != expected_schema_type:
                    errors.append(
                        f"NODE_TYPE_MISMATCH: node '{node.node_id}' category '{cat.value}' "
                        f"requires schema node_type '{expected_schema_type}', got '{node.node_type}'."
                    )

            if node.agent_id:
                try:
                    get_roster_entry(node.agent_id)
                except KeyError:
                    errors.append(
                        f"UNKNOWN_AGENT_ID: node '{node.node_id}' references unknown agent '{node.agent_id}'."
                    )

            if cat == NodeCategory.RISK:
                if (
                    node.config.get("disabled") is True
                    or node.config.get("bypass") is True
                    or node.config.get("enabled") is False
                ):
                    errors.append(
                        f"RISK_GATE_BYPASS: RISK node '{node.node_id}' cannot be disabled or bypassed."
                    )

        # 2. Edges, self-loops, duplicate IDs, and typed port compatibility.
        seen_edge_ids: set[str] = set()
        adj: dict[str, list[str]] = {nid: [] for nid in node_map}
        rev_adj: dict[str, list[str]] = {nid: [] for nid in node_map}
        in_degree: dict[str, int] = {nid: 0 for nid in node_map}

        for edge in wf.edges:
            if edge.edge_id in seen_edge_ids:
                errors.append(f"DUPLICATE_EDGE_ID: '{edge.edge_id}' appears multiple times.")
            seen_edge_ids.add(edge.edge_id)
            if edge.condition:
                _scan_code_injection(edge.condition, f"edges.{edge.edge_id}.condition", errors)
            if edge.source not in node_map:
                errors.append(f"INVALID_EDGE: edge '{edge.edge_id}' source '{edge.source}' does not exist.")
                continue
            if edge.target not in node_map:
                errors.append(f"INVALID_EDGE: edge '{edge.edge_id}' target '{edge.target}' does not exist.")
                continue
            if edge.source == edge.target:
                errors.append(f"CYCLE_DETECTED: self-loop on node '{edge.source}'.")

            adj[edge.source].append(edge.target)
            rev_adj[edge.target].append(edge.source)
            in_degree[edge.target] += 1

            src_cat = categories.get(edge.source)
            tgt_cat = categories.get(edge.target)
            if src_cat is not None and tgt_cat is not None:
                src_ports = CATEGORY_PORTS[src_cat]
                tgt_ports = CATEGORY_PORTS[tgt_cat]
                if not src_ports.emits:
                    errors.append(
                        f"PORT_INCOMPATIBLE: terminal node '{edge.source}' ({src_cat.value}) cannot emit to '{edge.target}'."
                    )
                elif not tgt_ports.accepts:
                    errors.append(
                        f"PORT_INCOMPATIBLE: entry node '{edge.target}' ({tgt_cat.value}) cannot accept input from '{edge.source}'."
                    )
                elif not (src_ports.emits & tgt_ports.accepts) and "ANY" not in src_ports.emits and "ANY" not in tgt_ports.accepts:
                    errors.append(
                        f"PORT_INCOMPATIBLE: edge '{edge.edge_id}' connects '{edge.source}' ({src_cat.value} emits "
                        f"{sorted(src_ports.emits)}) to '{edge.target}' ({tgt_cat.value} accepts {sorted(tgt_ports.accepts)})."
                    )

        # 3. Topological sort & DAG cycle detection (Kahn's algorithm).
        indeg_work = dict(in_degree)
        queue: deque[str] = deque(nid for nid, deg in indeg_work.items() if deg == 0)
        topo_order: list[str] = []
        while queue:
            curr = queue.popleft()
            topo_order.append(curr)
            for nxt in adj[curr]:
                indeg_work[nxt] -= 1
                if indeg_work[nxt] == 0:
                    queue.append(nxt)

        has_cycle = len(topo_order) != len(node_map)
        if has_cycle:
            errors.append("CYCLE_DETECTED: workflow graph contains a cycle and is not a valid DAG.")

        # 4. Trigger & reachability / disconnected warnings + branch/merge checks.
        trigger_nodes = [nid for nid, cat in categories.items() if cat == NodeCategory.TRIGGER]
        entry_nodes = sorted(set(trigger_nodes) | {nid for nid, deg in in_degree.items() if deg == 0})
        if not trigger_nodes:
            warnings.append("NO_TRIGGER_NODE: workflow has no explicit TRIGGER node.")

        reachable: set[str] = set()
        bfs: deque[str] = deque(trigger_nodes if trigger_nodes else entry_nodes)
        while bfs:
            curr = bfs.popleft()
            if curr in reachable:
                continue
            reachable.add(curr)
            for nxt in adj[curr]:
                if nxt not in reachable:
                    bfs.append(nxt)

        unreachable = sorted(nid for nid in node_map if nid not in reachable)
        for nid in unreachable:
            warnings.append(f"DISCONNECTED_NODE: node '{nid}' is unreachable from trigger nodes.")
        for nid, cat in categories.items():
            if in_degree[nid] == 0 and not adj[nid] and len(node_map) > 1:
                warnings.append(f"ISOLATED_NODE: node '{nid}' has no incoming or outgoing edges.")
            if cat == NodeCategory.CONDITIONAL and not adj[nid]:
                warnings.append(f"BRANCH_DEAD_END: CONDITIONAL node '{nid}' has no outgoing branch.")

        # 5. MANDATORY RISK GATE ENFORCEMENT (O(V+E), exact across ALL paths).
        risk_nodes = {nid for nid, cat in categories.items() if cat == NodeCategory.RISK}
        exec_nodes = [nid for nid, cat in categories.items() if cat == NodeCategory.EXECUTION]
        has_risk_gate = bool(risk_nodes)

        if exec_nodes:
            if not risk_nodes:
                errors.append(
                    "RISK_GATE_BYPASS: workflow contains EXECUTION node(s) "
                    f"{exec_nodes} without any RISK gate node."
                )
            else:
                # BFS from every entry node while blocking traversal through RISK nodes.
                # If ANY EXECUTION node is reached, there exists a path from entry -> EXECUTION
                # that bypasses every RISK gate.
                for exec_id in exec_nodes:
                    bypass_path = self._find_path_without_nodes(entry_nodes, exec_id, adj, risk_nodes)
                    if bypass_path is not None:
                        errors.append(
                            f"RISK_GATE_BYPASS: path {' -> '.join(bypass_path)} reaches "
                            f"EXECUTION node '{exec_id}' without passing through a RISK gate."
                        )

        return WorkflowValidationResult(
            valid=not errors,
            errors=errors,
            warnings=warnings,
            has_risk_gate=has_risk_gate,
            has_cycle=has_cycle,
            unreachable_nodes=unreachable,
            execution_order=topo_order if not has_cycle else [],
        )

    @staticmethod
    def _find_path_without_nodes(
        entries: list[str],
        target: str,
        adj: dict[str, list[str]],
        blocked: set[str],
    ) -> list[str] | None:
        parent: dict[str, str | None] = {}
        queue: deque[str] = deque()
        for start in entries:
            if start in blocked:
                continue
            if start not in parent:
                parent[start] = None
                queue.append(start)
        while queue:
            curr = queue.popleft()
            if curr == target:
                path: list[str] = []
                node: str | None = curr
                while node is not None:
                    path.append(node)
                    node = parent[node]
                path.reverse()
                return path
            for nxt in adj.get(curr, ()):
                if nxt in blocked or nxt in parent:
                    continue
                parent[nxt] = curr
                queue.append(nxt)
        return None

    def compile_to_langgraph(
        self,
        definition: WorkflowDefinition | dict[str, Any],
        *,
        node_handlers: dict[str, Callable[[WorkflowState], dict[str, Any]]] | None = None,
    ) -> Any:
        """Validate ``definition`` and compile it into a real runnable LangGraph ``StateGraph``."""
        validation = self.validate_workflow(definition)
        if not validation.valid:
            raise WorkflowValidationError(validation)

        wf, explicit_cats, _ = _normalize_raw_definition(definition)
        assert wf is not None
        handlers = node_handlers or {}

        graph = StateGraph(WorkflowState)
        node_map = {n.node_id: n for n in wf.nodes}
        categories = {
            n.node_id: _resolve_node_category(n, explicit_cats.get(n.node_id)) or NodeCategory.MARKET_DATA
            for n in wf.nodes
        }

        adj: dict[str, list[str]] = {n.node_id: [] for n in wf.nodes}
        in_degree: dict[str, int] = {n.node_id: 0 for n in wf.nodes}
        for edge in wf.edges:
            adj[edge.source].append(edge.target)
            in_degree[edge.target] += 1

        def _make_node_fn(node: WorkflowNode, cat: NodeCategory) -> Callable[[WorkflowState], WorkflowState]:
            custom = handlers.get(node.node_id) or handlers.get(cat.value)

            def _run(state: WorkflowState) -> WorkflowState:
                outputs = dict(state.get("node_outputs") or {})
                trace = list(state.get("trace") or [])
                trace.append(node.node_id)
                if custom is not None:
                    res = custom(state)
                    outputs[node.node_id] = res
                    updated: WorkflowState = {
                        **state,
                        "node_outputs": outputs,
                        "trace": trace,
                    }
                    if cat == NodeCategory.RISK and isinstance(res, dict) and "approved" in res:
                        updated["risk_approved"] = bool(res["approved"])
                    if cat == NodeCategory.EXECUTION and isinstance(res, dict) and "executed" in res:
                        updated["executed"] = bool(res["executed"])
                    return updated

                outputs[node.node_id] = {
                    "category": cat.value,
                    "agent_id": node.agent_id or CATEGORY_DEFAULT_AGENTS.get(cat),
                    "status": "OK",
                }
                return {**state, "node_outputs": outputs, "trace": trace}

            return _run

        for node in wf.nodes:
            graph.add_node(node.node_id, _make_node_fn(node, categories[node.node_id]))

        triggers = [n.node_id for n in wf.nodes if categories[n.node_id] == NodeCategory.TRIGGER]
        entries = triggers if triggers else [nid for nid, deg in in_degree.items() if deg == 0]
        if len(entries) == 1:
            graph.set_entry_point(entries[0])
        else:
            # Fan out from a synthetic entry router when multiple entry nodes exist.
            graph.add_node("__nexus_start__", lambda s: s)
            graph.set_entry_point("__nexus_start__")
            for entry_id in entries:
                graph.add_edge("__nexus_start__", entry_id)

        for nid, targets in adj.items():
            if not targets:
                graph.add_edge(nid, END)
            elif categories[nid] == NodeCategory.RISK and any(
                categories[t] == NodeCategory.EXECUTION for t in targets
            ):
                exec_targets = [t for t in targets if categories[t] == NodeCategory.EXECUTION]
                non_exec_targets = [t for t in targets if categories[t] != NodeCategory.EXECUTION]

                def _risk_router(
                    state: WorkflowState,
                    _exec: list[str] = exec_targets,
                    _fallback: list[str] = non_exec_targets,
                ) -> str:
                    if state.get("risk_approved", False):
                        return _exec[0]
                    return _fallback[0] if _fallback else END

                mapping = {t: t for t in targets}
                if not non_exec_targets:
                    mapping[END] = END
                graph.add_conditional_edges(nid, _risk_router, mapping)
            else:
                for tgt in targets:
                    graph.add_edge(nid, tgt)

        return graph.compile()

    def get_default_templates(self) -> list[WorkflowDefinition]:
        """Return both validated built-in NEXUS workflow templates."""
        ema_nodes = [
            WorkflowNode(node_id="trigger_bar", node_type="TRIGGER", label="Bar Close Trigger", config={"category": "TRIGGER", "timeframe": "M15"}, position_x=40, position_y=180),
            WorkflowNode(node_id="scout_data", node_type="AGENT", label="A01 Market Data", agent_id="A01_SCOUT", config={"category": "MARKET_DATA"}, position_x=220, position_y=180),
            WorkflowNode(node_id="blaze_ta", node_type="AGENT", label="B04 Technical Analysis", agent_id="B04_BLAZE", config={"category": "TECHNICAL_ANALYSIS"}, position_x=420, position_y=180),
            WorkflowNode(node_id="ema_strat", node_type="AGENT", label="EMA Trend Strategy", agent_id="B04_BLAZE", config={"category": "STRATEGY", "strategy_id": "ema_trend_following"}, position_x=620, position_y=180),
            WorkflowNode(node_id="fusion_gate", node_type="AGENT", label="B09 Signal Fusion", agent_id="B09_FUSION", config={"category": "SIGNAL_FUSION"}, position_x=820, position_y=180),
            WorkflowNode(node_id="aegis_risk", node_type="RISK_GATE", label="C01 AEGIS Risk Gate", agent_id="C01_AEGIS", config={"category": "RISK"}, is_locked=True, position_x=1020, position_y=180),
            WorkflowNode(node_id="strike_exec", node_type="EXECUTION", label="D01 STRIKE Executor", agent_id="D01_STRIKE", config={"category": "EXECUTION"}, is_locked=True, position_x=1220, position_y=120),
            WorkflowNode(node_id="radar_mon", node_type="AGENT", label="D02 RADAR Monitor", agent_id="D02_RADAR", config={"category": "MONITORING"}, is_locked=True, position_x=1420, position_y=120),
            WorkflowNode(node_id="scribe_log", node_type="SINK", label="E03 SCRIBE Journal", agent_id="E03_SCRIBE", config={"category": "JOURNAL"}, position_x=1420, position_y=260),
            WorkflowNode(node_id="metric_eval", node_type="SINK", label="E02 METRIC Evaluation", agent_id="E02_METRIC", config={"category": "EVALUATION"}, position_x=1620, position_y=180),
        ]
        ema_edges = [
            WorkflowEdge(edge_id="e1", source="trigger_bar", target="scout_data"),
            WorkflowEdge(edge_id="e2", source="scout_data", target="blaze_ta"),
            WorkflowEdge(edge_id="e3", source="blaze_ta", target="ema_strat"),
            WorkflowEdge(edge_id="e4", source="ema_strat", target="fusion_gate"),
            WorkflowEdge(edge_id="e5", source="fusion_gate", target="aegis_risk"),
            WorkflowEdge(edge_id="e6", source="aegis_risk", target="strike_exec", condition="risk_approved"),
            WorkflowEdge(edge_id="e7", source="aegis_risk", target="scribe_log", condition="risk_rejected"),
            WorkflowEdge(edge_id="e8", source="strike_exec", target="radar_mon"),
            WorkflowEdge(edge_id="e9", source="radar_mon", target="scribe_log"),
            WorkflowEdge(edge_id="e10", source="scribe_log", target="metric_eval"),
        ]
        ema_template = WorkflowDefinition(
            workflow_id="tmpl_ema_trend_v1",
            name="EMA Trend Pipeline",
            description="Deterministic EMA Trend Following pipeline gated by C01 AEGIS.",
            version=1,
            nodes=ema_nodes,
            edges=ema_edges,
            metadata={"template": True, "strategy_id": "ema_trend_following"},
        )

        ict_nodes = [
            WorkflowNode(node_id="trigger_kz", node_type="TRIGGER", label="Kill-Zone Trigger", config={"category": "TRIGGER", "timeframe": "M15"}, position_x=40, position_y=220),
            WorkflowNode(node_id="scout_ohlcv", node_type="AGENT", label="A01 Market Data", agent_id="A01_SCOUT", config={"category": "MARKET_DATA"}, position_x=220, position_y=220),
            WorkflowNode(node_id="ghost_ict", node_type="AGENT", label="B01 ICT / SMC", agent_id="B01_GHOST", config={"category": "ICT_SMC"}, position_x=420, position_y=80),
            WorkflowNode(node_id="candle_pa", node_type="AGENT", label="B03 Price Action", agent_id="B03_CANDLE", config={"category": "PRICE_ACTION"}, position_x=420, position_y=180),
            WorkflowNode(node_id="sentinel_news", node_type="AGENT", label="A07 News Blackout", agent_id="A07_SENTINEL", config={"category": "NEWS"}, position_x=420, position_y=280),
            WorkflowNode(node_id="macro_ctx", node_type="AGENT", label="A04 Macro Context", agent_id="A04_MACRO", config={"category": "FUNDAMENTAL"}, position_x=420, position_y=380),
            WorkflowNode(node_id="pulse_sent", node_type="AGENT", label="A05 Sentiment Pulse", agent_id="A05_PULSE", config={"category": "SENTIMENT"}, position_x=420, position_y=480),
            WorkflowNode(node_id="neuron_ml", node_type="AGENT", label="B08 ML Inference", agent_id="B08_NEURON", config={"category": "MACHINE_LEARNING"}, position_x=640, position_y=320),
            WorkflowNode(node_id="ict_strat", node_type="AGENT", label="ICT 2022 Strategy", agent_id="B01_GHOST", config={"category": "STRATEGY", "strategy_id": "ict_2022_model"}, position_x=640, position_y=140),
            WorkflowNode(node_id="fusion_ict", node_type="AGENT", label="B09 Signal Fusion", agent_id="B09_FUSION", config={"category": "SIGNAL_FUSION"}, position_x=860, position_y=220),
            WorkflowNode(node_id="aegis_ict", node_type="RISK_GATE", label="C01 AEGIS Risk Gate", agent_id="C01_AEGIS", config={"category": "RISK"}, is_locked=True, position_x=1080, position_y=220),
            WorkflowNode(node_id="strike_ict", node_type="EXECUTION", label="D01 STRIKE Executor", agent_id="D01_STRIKE", config={"category": "EXECUTION"}, is_locked=True, position_x=1280, position_y=140),
            WorkflowNode(node_id="radar_ict", node_type="AGENT", label="D02 RADAR Monitor", agent_id="D02_RADAR", config={"category": "MONITORING"}, is_locked=True, position_x=1480, position_y=140),
            WorkflowNode(node_id="scribe_ict", node_type="SINK", label="E03 SCRIBE Journal", agent_id="E03_SCRIBE", config={"category": "JOURNAL"}, position_x=1480, position_y=300),
            WorkflowNode(node_id="metric_ict", node_type="SINK", label="E02 METRIC Eval", agent_id="E02_METRIC", config={"category": "EVALUATION"}, position_x=1680, position_y=220),
            WorkflowNode(node_id="argus_notify", node_type="SINK", label="E04 ARGUS Alert", agent_id="E04_ARGUS", config={"category": "NOTIFICATION"}, position_x=1680, position_y=360),
        ]
        ict_edges = [
            WorkflowEdge(edge_id="i1", source="trigger_kz", target="scout_ohlcv"),
            WorkflowEdge(edge_id="i2", source="scout_ohlcv", target="ghost_ict"),
            WorkflowEdge(edge_id="i3", source="scout_ohlcv", target="candle_pa"),
            WorkflowEdge(edge_id="i4", source="scout_ohlcv", target="sentinel_news"),
            WorkflowEdge(edge_id="i5", source="scout_ohlcv", target="macro_ctx"),
            WorkflowEdge(edge_id="i6", source="scout_ohlcv", target="pulse_sent"),
            WorkflowEdge(edge_id="i7", source="scout_ohlcv", target="neuron_ml"),
            WorkflowEdge(edge_id="i8", source="ghost_ict", target="ict_strat"),
            WorkflowEdge(edge_id="i9", source="candle_pa", target="ict_strat"),
            WorkflowEdge(edge_id="i10", source="sentinel_news", target="fusion_ict"),
            WorkflowEdge(edge_id="i11", source="macro_ctx", target="fusion_ict"),
            WorkflowEdge(edge_id="i12", source="pulse_sent", target="fusion_ict"),
            WorkflowEdge(edge_id="i13", source="neuron_ml", target="fusion_ict"),
            WorkflowEdge(edge_id="i14", source="ict_strat", target="fusion_ict"),
            WorkflowEdge(edge_id="i15", source="fusion_ict", target="aegis_ict"),
            WorkflowEdge(edge_id="i16", source="aegis_ict", target="strike_ict", condition="risk_approved"),
            WorkflowEdge(edge_id="i17", source="aegis_ict", target="scribe_ict", condition="risk_rejected"),
            WorkflowEdge(edge_id="i18", source="strike_ict", target="radar_ict"),
            WorkflowEdge(edge_id="i19", source="radar_ict", target="scribe_ict"),
            WorkflowEdge(edge_id="i20", source="scribe_ict", target="metric_ict"),
            WorkflowEdge(edge_id="i21", source="metric_ict", target="argus_notify"),
        ]
        ict_template = WorkflowDefinition(
            workflow_id="tmpl_ict_2022_v1",
            name="ICT 2022 Multi-Agent Pipeline",
            description="Multi-division ICT 2022 setup pipeline with news, macro, sentiment, ML, fusion, and mandatory C01 AEGIS risk gate.",
            version=1,
            nodes=ict_nodes,
            edges=ict_edges,
            metadata={"template": True, "strategy_id": "ict_2022_model"},
        )
        return [ema_template, ict_template]

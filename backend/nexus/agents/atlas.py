"""M00 ATLAS — Master LangGraph Runtime Orchestrator coordinating all 30 specialist agents."""

from __future__ import annotations

import secrets
import threading
import time
from datetime import datetime, timezone
from typing import Any, TypedDict
from uuid import uuid4

from langgraph.graph import END, StateGraph

from nexus.agents.base import RuntimeAgent, emit_event_sync
from nexus.agents.divisions import (
    build_eval_qa_agents,
    build_execution_mon_agents,
    build_market_intel_agents,
    build_risk_mgmt_agents,
    build_strategy_quant_agents,
)
from nexus.agents.roster import get_roster_entry, resolve_agent_id
from nexus.brokers.base import BrokerAdapter
from nexus.config import get_settings
from nexus.core.event_bus import EventBus
from nexus.core.qa_engine import QAEngine
from nexus.engines.backtest import BacktestEngine
from nexus.engines.economic_calendar import EconomicCalendarEngine
from nexus.engines.evaluation import PerformanceEvaluationEngine
from nexus.engines.execution import ExecutionEngine
from nexus.engines.journal import TradingJournalEngine
from nexus.engines.market_data import MarketDataEngine
from nexus.engines.ml import MLEngine
from nexus.engines.position_mgmt import PositionManagementEngine
from nexus.engines.risk import RiskAccountState, RiskEngine, RiskPolicy
from nexus.engines.session import SessionEngine
from nexus.engines.signal_fusion import SignalFusionEngine
from nexus.schemas.common import AccountMode, AgentState, Timeframe, utc_now
from nexus.schemas.events import EventEnvelope, EventType
from nexus.schemas.trading import AccountInfo
from nexus.strategies.registry import StrategyRegistry, get_default_registry


class PolicyViolationError(PermissionError):
    """Raised when an operation attempts to cross ATLAS's hard safety boundaries."""


class CycleState(TypedDict, total=False):
    workflow_run_id: str
    correlation_id: str
    symbol: str
    timeframe: str
    account_mode: AccountMode
    mode_locked: bool
    as_of_utc: datetime | None
    deadline_monotonic: float
    cancelled: bool
    timed_out: bool
    account_info: AccountInfo
    risk_state: RiskAccountState | None
    open_positions: list[Any]
    symbol_spec: Any
    ohlcv_df: Any
    mtf_bars: dict[str, Any]
    snapshot: Any
    session_context: Any
    news_filter_result: Any
    evidences: list[Any]
    candidate_proposals: list[Any]
    indicator_summary: dict[str, Any]
    calibrated_ml_probability: float | None
    calibrated_model_id: str | None
    fusion_decision: Any
    trade_proposal: Any
    has_conflict: bool
    risk_decision: Any
    aegis_ran: bool
    guard_findings: dict[str, Any]
    executed: bool
    execution_report: Any
    rejection_reason: str | None
    monitor_findings: dict[str, Any]
    evaluation_findings: dict[str, Any]
    journal_findings: dict[str, Any]
    qa_findings: dict[str, Any]
    agent_outputs: dict[str, dict[str, Any]]
    agent_latencies_ms: dict[str, list[float]]
    degraded_agents: list[str]
    events_emitted: int
    status: str
    errors: list[str]


def _ensure_utc(ts: datetime | None) -> datetime:
    if ts is None:
        return utc_now()
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


class ATLASOrchestrator:
    """Master Runtime Orchestrator (M00 ATLAS) powered by a real LangGraph ``StateGraph``.

    Hard policy boundaries:
    - Never invokes broker order sending directly; execution goes exclusively through D01 STRIKE.
    - Never bypasses C01 AEGIS deterministic risk review.
    - Never executes in ``BACKTEST`` mode or while mode is locked.
    - Never modifies risk limits, live mode, active account, or strategy version without an
      explicit operator authorization token.
    """

    def __init__(
        self,
        *,
        event_bus: EventBus | None = None,
        market_data_engine: MarketDataEngine | None = None,
        session_engine: SessionEngine | None = None,
        economic_calendar: EconomicCalendarEngine | None = None,
        strategy_registry: StrategyRegistry | None = None,
        ml_engine: MLEngine | None = None,
        fusion_engine: SignalFusionEngine | None = None,
        risk_engine: RiskEngine | None = None,
        execution_engine: ExecutionEngine | None = None,
        position_mgmt: PositionManagementEngine | None = None,
        journal_engine: TradingJournalEngine | None = None,
        evaluation_engine: PerformanceEvaluationEngine | None = None,
        backtest_engine: BacktestEngine | None = None,
        qa_engine: QAEngine | None = None,
        broker: BrokerAdapter | None = None,
        llm_gateway: Any | None = None,
        account_mode: AccountMode = AccountMode.BACKTEST,
        default_timeout_seconds: float = 30.0,
        authorization_token: str | None = None,
        register_on_init: bool = True,
    ) -> None:
        self.entry = get_roster_entry("M00_ATLAS")
        self.agent_id = self.entry.agent_id
        self.event_bus = event_bus or EventBus()
        self.account_mode = account_mode
        self.default_timeout_seconds = max(1.0, float(default_timeout_seconds))
        self._authorization_token = authorization_token
        self.llm_gateway = llm_gateway
        self.broker = broker

        self.market_data_engine = market_data_engine or MarketDataEngine()
        self.session_engine = session_engine or SessionEngine()
        self.economic_calendar = economic_calendar or EconomicCalendarEngine()
        self.strategy_registry = strategy_registry or get_default_registry()
        self.ml_engine = ml_engine or MLEngine()
        self.fusion_engine = fusion_engine or SignalFusionEngine()
        self.risk_engine = risk_engine or RiskEngine()
        self.journal_engine = journal_engine or TradingJournalEngine(persist=False)
        self.position_mgmt = position_mgmt or PositionManagementEngine(event_bus=self.event_bus)
        def _verify_risk_decision_token(decision: Any, proposal: Any) -> bool:
            return self.risk_engine.verify_decision_token(
                decision,
                proposal_id=getattr(proposal, "proposal_id", None),
                volume=getattr(decision, "approved_volume", None),
                sl=getattr(decision, "effective_stop_loss", None),
                tp=getattr(decision, "effective_take_profit", None),
                symbol=getattr(proposal, "symbol", None),
                side=getattr(proposal, "side", None),
                require_approved=True,
            )

        self.execution_engine = execution_engine or ExecutionEngine(
            position_mgmt=self.position_mgmt,
            journal_engine=self.journal_engine,
            event_bus=self.event_bus,
            token_verifier=_verify_risk_decision_token,
        )
        self.evaluation_engine = evaluation_engine or PerformanceEvaluationEngine(
            session_engine=self.session_engine
        )
        self.backtest_engine = backtest_engine
        self.qa_engine = qa_engine or QAEngine()

        self._agents: dict[str, RuntimeAgent] = {}
        self._agents.update(
            build_market_intel_agents(
                market_data_engine=self.market_data_engine,
                session_engine=self.session_engine,
                economic_calendar=self.economic_calendar,
                llm_gateway=llm_gateway,
                event_bus=self.event_bus,
                account_mode=account_mode,
            )
        )
        self._agents.update(
            build_strategy_quant_agents(
                strategy_registry=self.strategy_registry,
                ml_engine=self.ml_engine,
                fusion_engine=self.fusion_engine,
                event_bus=self.event_bus,
                account_mode=account_mode,
            )
        )
        self._agents.update(
            build_risk_mgmt_agents(
                risk_engine=self.risk_engine,
                event_bus=self.event_bus,
                account_mode=account_mode,
            )
        )
        self._agents.update(
            build_execution_mon_agents(
                execution_engine=self.execution_engine,
                position_mgmt=self.position_mgmt,
                broker=self.broker,
                event_bus=self.event_bus,
                account_mode=account_mode,
            )
        )
        self._agents.update(
            build_eval_qa_agents(
                backtest_engine=self.backtest_engine,
                evaluation_engine=self.evaluation_engine,
                journal_engine=self.journal_engine,
                qa_engine=self.qa_engine,
                llm_gateway=llm_gateway,
                event_bus=self.event_bus,
                account_mode=account_mode,
            )
        )

        self._atlas_state: AgentState = AgentState.IDLE
        self._last_heartbeat_at = utc_now()
        self._current_run_id: str | None = None
        self._cancel_flags: dict[str, threading.Event] = {}
        self._lock = threading.Lock()
        self._run_history: list[dict[str, Any]] = []

        self._graph = self._build_graph()

        if register_on_init:
            self.register_all_agents()

    @property
    def agents(self) -> dict[str, RuntimeAgent]:
        return dict(self._agents)

    def _emit_atlas(
        self,
        event_type: EventType,
        *,
        correlation_id: str | None = None,
        workflow_run_id: str | None = None,
        symbol: str | None = None,
        status: str = "OK",
        error_code: str | None = None,
        latency_ms: float | None = None,
        payload: dict[str, Any] | None = None,
    ) -> EventEnvelope:
        env = EventEnvelope(
            event_id=str(uuid4()),
            correlation_id=correlation_id,
            workflow_run_id=workflow_run_id,
            agent_id=self.agent_id,
            event_type=event_type,
            timestamp_utc=utc_now(),
            account_mode=self.account_mode,
            symbol=symbol,
            status=status,
            error_code=error_code,
            latency_ms=latency_ms,
            payload=payload or {},
        )
        return emit_event_sync(self.event_bus, env)

    def _set_atlas_state(
        self,
        new_state: AgentState,
        *,
        reason: str = "",
        correlation_id: str | None = None,
        workflow_run_id: str | None = None,
        symbol: str | None = None,
    ) -> None:
        prev = self._atlas_state
        self._atlas_state = new_state
        self._last_heartbeat_at = utc_now()
        self._emit_atlas(
            EventType.AGENT_STATE_CHANGED,
            correlation_id=correlation_id,
            workflow_run_id=workflow_run_id,
            symbol=symbol,
            payload={
                "state_before": prev.value,
                "state_after": new_state.value,
                "state": new_state.value,
                "reason": reason,
                "room_id": self.entry.default_room,
                "desk_id": self.entry.desk_id,
                "status_text": reason or new_state.value,
            },
        )

    def register_all_agents(self) -> int:
        """Emit ``agent.registered`` for M00 ATLAS and all 30 specialist runtime agents."""
        corr = f"boot-{uuid4().hex[:8]}"
        self._emit_atlas(
            EventType.AGENT_REGISTERED,
            correlation_id=corr,
            payload={
                "codename": self.entry.codename,
                "name": self.entry.name,
                "role": self.entry.role,
                "division": self.entry.division.value,
                "room_id": self.entry.default_room,
                "desk_id": self.entry.desk_id,
                "is_critical": self.entry.is_critical,
                "uses_llm": self.entry.uses_llm,
                "model_slot": self.entry.model_slot,
            },
        )
        for agent in self._agents.values():
            agent.register(correlation_id=corr)
        return 1 + len(self._agents)

    # --- Hard Policy Boundary Enforcement ---

    def _verify_authorization_token(self, token: str | None, action: str) -> None:
        if not token or not token.strip():
            raise PolicyViolationError(
                f"ATLAS cannot perform '{action}' without an explicit authorization token."
            )
        expected = self._authorization_token
        if expected is None:
            raise PolicyViolationError(
                f"ATLAS cannot perform '{action}': no operator authorization token configured."
            )
        if not secrets.compare_digest(token.strip().encode("utf-8"), expected.strip().encode("utf-8")):
            raise PolicyViolationError(
                f"ATLAS denied '{action}': invalid authorization token."
            )

    def modify_risk_limits(self, new_policy: RiskPolicy, *, authorization_token: str | None = None) -> RiskPolicy:
        self._verify_authorization_token(authorization_token, "modify_risk_limits")
        self.risk_engine.policy = new_policy
        return new_policy

    def switch_live_mode(self, mode: AccountMode, *, authorization_token: str | None = None) -> AccountMode:
        self._verify_authorization_token(authorization_token, "switch_live_mode")
        settings = get_settings()
        if mode == AccountMode.CENT and settings.is_cent_locked:
            raise PolicyViolationError("CENT mode is locked by configuration (ALLOW_LIVE_CENT=false).")
        if mode == AccountMode.STANDARD and settings.is_standard_locked:
            raise PolicyViolationError("STANDARD mode is locked by configuration (ALLOW_LIVE_STANDARD=false).")
        self.account_mode = mode
        return mode

    def switch_account(self, account_id: str, *, authorization_token: str | None = None) -> str:
        self._verify_authorization_token(authorization_token, "switch_account")
        return account_id

    def change_strategy_version(
        self,
        strategy_id: str,
        version: str,
        *,
        authorization_token: str | None = None,
    ) -> dict[str, str]:
        self._verify_authorization_token(authorization_token, "change_strategy_version")
        return {"strategy_id": strategy_id, "version": version}

    def bypass_aegis(self, *_args: Any, **_kwargs: Any) -> None:
        raise PolicyViolationError("Hard policy violation: C01 AEGIS risk review cannot be bypassed.")

    # --- Cancellation & Timeout ---

    def cancel_cycle(self, workflow_run_id: str) -> bool:
        with self._lock:
            flag = self._cancel_flags.get(workflow_run_id)
        if flag is None:
            return False
        flag.set()
        return True

    def _check_guardrails(self, state: CycleState) -> tuple[bool, str | None]:
        run_id = state.get("workflow_run_id", "")
        with self._lock:
            flag = self._cancel_flags.get(run_id)
        if flag is not None and flag.is_set():
            return False, "CANCELLED"
        deadline = state.get("deadline_monotonic")
        if deadline is not None and time.monotonic() > deadline:
            return False, "TIMEOUT"
        return True, None

    def _record_agent_result(self, state: CycleState, result: dict[str, Any]) -> None:
        outputs = state.setdefault("agent_outputs", {})
        outputs[result["agent_id"]] = result
        latencies = state.setdefault("agent_latencies_ms", {})
        latencies.setdefault(result["agent_id"], []).append(float(result.get("latency_ms") or 0.0))
        if result.get("degraded"):
            degraded = state.setdefault("degraded_agents", [])
            if result["agent_id"] not in degraded:
                degraded.append(result["agent_id"])

    def _agent_base_ctx(self, state: CycleState) -> dict[str, Any]:
        return {
            "correlation_id": state.get("correlation_id"),
            "workflow_run_id": state.get("workflow_run_id"),
            "symbol": state.get("symbol"),
            "timeframe": state.get("timeframe"),
            "account_mode": state.get("account_mode", self.account_mode),
            "mode_locked": state.get("mode_locked", True),
            "as_of_utc": state.get("as_of_utc"),
            "snapshot": state.get("snapshot"),
            "symbol_spec": state.get("symbol_spec"),
            "ohlcv_df": state.get("ohlcv_df"),
            "mtf_bars": state.get("mtf_bars"),
            "open_positions": state.get("open_positions", []),
            "account_info": state.get("account_info"),
            "risk_state": state.get("risk_state"),
            "news_filter_result": state.get("news_filter_result"),
            "broker": self.broker,
        }

    # --- LangGraph Nodes ---

    def _node_market_intel(self, state: CycleState) -> CycleState:
        ok, stop_reason = self._check_guardrails(state)
        if not ok:
            state["status"] = stop_reason or "CANCELLED"
            state["cancelled"] = stop_reason == "CANCELLED"
            state["timed_out"] = stop_reason == "TIMEOUT"
            return state

        base = self._agent_base_ctx(state)
        scout_res = self._agents["A01_SCOUT"].run(base)
        self._record_agent_result(state, scout_res)
        sf = scout_res.get("findings", {})
        if sf.get("snapshot") is not None:
            state["snapshot"] = sf["snapshot"]
        if sf.get("symbol_spec") is not None:
            state["symbol_spec"] = sf["symbol_spec"]
        if sf.get("ohlcv_df") is not None:
            state["ohlcv_df"] = sf["ohlcv_df"]
        if sf.get("as_of_utc") and state.get("as_of_utc") is None:
            state["as_of_utc"] = _ensure_utc(datetime.fromisoformat(str(sf["as_of_utc"])))

        base = self._agent_base_ctx(state)
        for aid in ("A02_WATCHER", "A03_VECTOR", "A06_CHRONOS", "A07_SENTINEL", "A08_ORBIT", "A04_MACRO", "A05_PULSE"):
            if aid == "A04_MACRO" or aid == "A05_PULSE":
                if self.llm_gateway is None:
                    # Still emit honest DEGRADED state without making external calls.
                    pass
            res = self._agents[aid].run(base)
            self._record_agent_result(state, res)
            f = res.get("findings", {})
            if aid == "A03_VECTOR" and f.get("mtf_bars"):
                state["mtf_bars"] = f["mtf_bars"]
            elif aid == "A06_CHRONOS" and f.get("session_context") is not None:
                state["session_context"] = f["session_context"]
            elif aid == "A07_SENTINEL" and f.get("news_filter_result") is not None:
                state["news_filter_result"] = f["news_filter_result"]
            if f.get("evidences"):
                state.setdefault("evidences", []).extend(f["evidences"])
        return state

    def _node_strategy_quant(self, state: CycleState) -> CycleState:
        ok, stop_reason = self._check_guardrails(state)
        if not ok:
            state["status"] = stop_reason or "CANCELLED"
            state["cancelled"] = stop_reason == "CANCELLED"
            state["timed_out"] = stop_reason == "TIMEOUT"
            return state

        base = self._agent_base_ctx(state)
        evidences = list(state.get("evidences") or [])
        candidates = list(state.get("candidate_proposals") or [])

        for aid in ("B01_GHOST", "B02_PHANTOM", "B03_CANDLE", "B04_BLAZE"):
            res = self._agents[aid].run(base)
            self._record_agent_result(state, res)
            f = res.get("findings", {})
            evidences.extend(f.get("evidences") or [])
            candidates.extend(f.get("candidate_proposals") or [])
            if aid == "B04_BLAZE" and isinstance(f.get("indicator_summary"), dict):
                state["indicator_summary"] = f["indicator_summary"]
                base["indicator_summary"] = f["indicator_summary"]

        for aid in ("B05_NOVA", "B06_HORIZON", "B07_REGIME", "B08_NEURON"):
            res = self._agents[aid].run(base)
            self._record_agent_result(state, res)
            f = res.get("findings", {})
            evidences.extend(f.get("evidences") or [])
            if aid == "B08_NEURON":
                state["calibrated_ml_probability"] = f.get("calibrated_ml_probability")
                state["calibrated_model_id"] = f.get("calibrated_model_id")

        state["evidences"] = evidences
        state["candidate_proposals"] = candidates
        return state

    def _node_signal_fusion(self, state: CycleState) -> CycleState:
        ok, stop_reason = self._check_guardrails(state)
        if not ok:
            state["status"] = stop_reason or "CANCELLED"
            state["cancelled"] = stop_reason == "CANCELLED"
            state["timed_out"] = stop_reason == "TIMEOUT"
            return state

        ctx = self._agent_base_ctx(state)
        ctx["evidences"] = state.get("evidences") or []
        ctx["candidate_proposals"] = state.get("candidate_proposals") or []
        ctx["calibrated_ml_probability"] = state.get("calibrated_ml_probability")
        ctx["calibrated_model_id"] = state.get("calibrated_model_id")
        res = self._agents["B09_FUSION"].run(ctx)
        self._record_agent_result(state, res)
        f = res.get("findings", {})
        state["fusion_decision"] = f.get("fusion_decision")
        state["trade_proposal"] = f.get("trade_proposal")
        state["has_conflict"] = bool(f.get("has_conflict", False))
        return state

    def _node_risk_review(self, state: CycleState) -> CycleState:
        # C01 AEGIS is mandatory on every cycle — never skipped even when conflict exists.
        ctx = self._agent_base_ctx(state)
        ctx["trade_proposal"] = state.get("trade_proposal")

        scale_res = self._agents["C02_SCALE"].run(ctx)
        self._record_agent_result(state, scale_res)
        pos_size = (scale_res.get("findings") or {}).get("position_size")
        ctx["sized_volume"] = float(getattr(pos_size, "volume", 0.0) or 0.0)
        ctx["estimated_risk_usd"] = float(getattr(pos_size, "actual_risk_usd", 0.0) or 0.0)

        for aid in ("C03_ANCHOR", "C04_BALANCE", "C05_MARGIN"):
            res = self._agents[aid].run(ctx)
            self._record_agent_result(state, res)

        aegis_res = self._agents["C01_AEGIS"].run(ctx)
        self._record_agent_result(state, aegis_res)
        state["aegis_ran"] = True
        state["risk_decision"] = (aegis_res.get("findings") or {}).get("risk_decision")
        return state

    def _route_after_risk(self, state: CycleState) -> str:
        if state.get("cancelled") or state.get("timed_out"):
            return "record_rejection"
        if not state.get("aegis_ran", False):
            return "record_rejection"
        proposal = state.get("trade_proposal")
        decision = state.get("risk_decision")
        mode = state.get("account_mode", self.account_mode)
        mode_locked = bool(state.get("mode_locked", mode in {AccountMode.CENT, AccountMode.STANDARD}))
        if (
            proposal is not None
            and decision is not None
            and bool(getattr(decision, "approved", False))
            and mode != AccountMode.BACKTEST
            and not mode_locked
            and not self.risk_engine.is_kill_switch_active
        ):
            return "execute"
        return "record_rejection"

    def _node_execute(self, state: CycleState) -> CycleState:
        ctx = self._agent_base_ctx(state)
        ctx["trade_proposal"] = state.get("trade_proposal")
        ctx["risk_decision"] = state.get("risk_decision")
        ctx["kill_switch_active"] = self.risk_engine.is_kill_switch_active

        guard_res = self._agents["D03_GUARD"].run(ctx)
        self._record_agent_result(state, guard_res)
        state["guard_findings"] = guard_res.get("findings", {})
        if not bool(state["guard_findings"].get("execution_permitted", False)):
            state["executed"] = False
            reasons = state["guard_findings"].get("reasons") or ["GUARD_BLOCKED"]
            state["rejection_reason"] = ",".join(str(r) for r in reasons)
            return state

        # Strictly delegate execution to D01 STRIKE (never direct broker calls from ATLAS).
        strike_res = self._agents["D01_STRIKE"].run(ctx)
        self._record_agent_result(state, strike_res)
        sf = strike_res.get("findings", {})
        state["executed"] = bool(sf.get("executed", False))
        state["execution_report"] = sf.get("execution_report")
        if not state["executed"]:
            state["rejection_reason"] = str(sf.get("error_code") or sf.get("execution_status") or "EXECUTION_REJECTED")

        sync_res = self._agents["D04_SYNC"].run(ctx)
        self._record_agent_result(state, sync_res)
        return state

    def _node_record_rejection(self, state: CycleState) -> CycleState:
        state["executed"] = False
        if state.get("cancelled"):
            state["rejection_reason"] = "CYCLE_CANCELLED"
        elif state.get("timed_out"):
            state["rejection_reason"] = "CYCLE_TIMEOUT"
        elif state.get("trade_proposal") is None:
            state["rejection_reason"] = "NO_ACTIONABLE_SIGNAL"
        elif state.get("risk_decision") is None:
            state["rejection_reason"] = "AEGIS_DECISION_MISSING"
        elif not bool(getattr(state["risk_decision"], "approved", False)):
            codes = list(getattr(state["risk_decision"], "rejection_codes", []) or [])
            state["rejection_reason"] = ",".join(codes) if codes else "RISK_REJECTED"
        elif state.get("account_mode", self.account_mode) == AccountMode.BACKTEST:
            state["rejection_reason"] = "BACKTEST_MODE_NO_LIVE_EXECUTION"
        elif state.get("mode_locked", True):
            state["rejection_reason"] = "MODE_LOCKED"
        else:
            state["rejection_reason"] = "POLICY_BLOCKED"

        ctx = self._agent_base_ctx(state)
        ctx["kill_switch_active"] = self.risk_engine.is_kill_switch_active
        guard_res = self._agents["D03_GUARD"].run(ctx)
        self._record_agent_result(state, guard_res)
        state["guard_findings"] = guard_res.get("findings", {})
        return state

    def _node_monitor(self, state: CycleState) -> CycleState:
        ctx = self._agent_base_ctx(state)
        radar_res = self._agents["D02_RADAR"].run(ctx)
        self._record_agent_result(state, radar_res)
        state["monitor_findings"] = radar_res.get("findings", {})
        if not state.get("executed"):
            sync_res = self._agents["D04_SYNC"].run(ctx)
            self._record_agent_result(state, sync_res)
        return state

    def _node_evaluate_journal(self, state: CycleState) -> CycleState:
        ctx = self._agent_base_ctx(state)
        ctx["trade_proposal"] = state.get("trade_proposal")
        ctx["risk_decision"] = state.get("risk_decision")
        ctx["execution_report"] = state.get("execution_report")
        ctx["rejection_reason"] = state.get("rejection_reason")
        ctx["executed"] = state.get("executed", False)
        ctx["aegis_ran"] = state.get("aegis_ran", False)
        ctx["agent_latencies_ms"] = state.get("agent_latencies_ms") or {}
        ctx["signals_evaluated"] = len(state.get("evidences") or [])
        ctx["proposals_generated"] = 1 if state.get("trade_proposal") is not None else 0
        if state.get("risk_decision") is not None and not bool(getattr(state["risk_decision"], "approved", False)):
            ctx["risk_rejections"] = [
                {
                    "proposal_id": state["risk_decision"].proposal_id,
                    "rejection_codes": list(state["risk_decision"].rejection_codes),
                }
            ]

        replay_res = self._agents["E01_REPLAY"].run(ctx)
        self._record_agent_result(state, replay_res)

        metric_res = self._agents["E02_METRIC"].run(ctx)
        self._record_agent_result(state, metric_res)
        state["evaluation_findings"] = metric_res.get("findings", {})

        scribe_res = self._agents["E03_SCRIBE"].run(ctx)
        self._record_agent_result(state, scribe_res)
        state["journal_findings"] = scribe_res.get("findings", {})

        argus_res = self._agents["E04_ARGUS"].run(ctx)
        self._record_agent_result(state, argus_res)
        state["qa_findings"] = argus_res.get("findings", {})

        if not state.get("status"):
            if state.get("cancelled"):
                state["status"] = "CANCELLED"
            elif state.get("timed_out"):
                state["status"] = "TIMEOUT"
            elif not bool(state["qa_findings"].get("passed", True)):
                state["status"] = "QA_BLOCKED"
            elif state.get("executed"):
                state["status"] = "EXECUTED"
            else:
                state["status"] = "COMPLETED_NO_TRADE"
        return state

    def _build_graph(self) -> Any:
        graph = StateGraph(CycleState)
        graph.add_node("market_intel", self._node_market_intel)
        graph.add_node("strategy_quant", self._node_strategy_quant)
        graph.add_node("signal_fusion", self._node_signal_fusion)
        graph.add_node("risk_review", self._node_risk_review)
        graph.add_node("execute", self._node_execute)
        graph.add_node("record_rejection", self._node_record_rejection)
        graph.add_node("monitor", self._node_monitor)
        graph.add_node("evaluate_journal", self._node_evaluate_journal)

        graph.set_entry_point("market_intel")
        graph.add_edge("market_intel", "strategy_quant")
        graph.add_edge("strategy_quant", "signal_fusion")
        graph.add_edge("signal_fusion", "risk_review")
        graph.add_conditional_edges(
            "risk_review",
            self._route_after_risk,
            {
                "execute": "execute",
                "record_rejection": "record_rejection",
            },
        )
        graph.add_edge("execute", "monitor")
        graph.add_edge("record_rejection", "monitor")
        graph.add_edge("monitor", "evaluate_journal")
        graph.add_edge("evaluate_journal", END)
        return graph.compile()

    def _resolve_account_info(self, account_info: AccountInfo | None, mode: AccountMode) -> AccountInfo:
        if account_info is not None:
            return account_info
        if self.broker is not None:
            try:
                return self.broker.get_account_info()
            except Exception:
                pass
        settings = get_settings()
        return AccountInfo(
            account_id=f"sim-{mode.value.lower()}",
            label=f"Default {mode.value} Account",
            mode=mode,
            balance=float(settings.RISK_DEFAULT_CAPITAL_USD),
            equity=float(settings.RISK_DEFAULT_CAPITAL_USD),
            free_margin=float(settings.RISK_DEFAULT_CAPITAL_USD),
            leverage=100,
            is_locked=mode in {AccountMode.CENT, AccountMode.STANDARD},
        )

    def run_cycle(
        self,
        symbol: str = "EURUSD",
        timeframe: Timeframe | str = "M15",
        *,
        mode: AccountMode | None = None,
        mode_locked: bool | None = None,
        account_info: AccountInfo | None = None,
        risk_state: RiskAccountState | None = None,
        open_positions: list[Any] | None = None,
        as_of_utc: datetime | None = None,
        timeout_seconds: float | None = None,
        correlation_id: str | None = None,
        workflow_run_id: str | None = None,
    ) -> dict[str, Any]:
        """Execute one full LangGraph multi-agent trading cycle for ``symbol``/``timeframe``."""
        sym = symbol.upper().strip()
        tf = timeframe.value if isinstance(timeframe, Timeframe) else str(timeframe).upper().strip()
        active_mode = mode or self.account_mode
        settings = get_settings()
        if mode_locked is None:
            effective_locked = (
                settings.is_cent_locked
                if active_mode == AccountMode.CENT
                else (settings.is_standard_locked if active_mode == AccountMode.STANDARD else False)
            )
        else:
            effective_locked = bool(mode_locked)

        run_id = workflow_run_id or f"run-{uuid4().hex[:12]}"
        corr_id = correlation_id or f"corr-{uuid4().hex[:12]}"
        timeout = float(timeout_seconds if timeout_seconds is not None else self.default_timeout_seconds)

        cancel_flag = threading.Event()
        with self._lock:
            self._cancel_flags[run_id] = cancel_flag
            self._current_run_id = run_id

        started = time.perf_counter()
        self._set_atlas_state(
            AgentState.WORKING,
            reason=f"Orchestrating {sym} {tf} cycle ({active_mode.value})",
            correlation_id=corr_id,
            workflow_run_id=run_id,
            symbol=sym,
        )
        self._emit_atlas(
            EventType.WORKFLOW_STARTED,
            correlation_id=corr_id,
            workflow_run_id=run_id,
            symbol=sym,
            payload={
                "workflow_id": "atlas_langgraph_cycle_v1",
                "timeframe": tf,
                "account_mode": active_mode.value,
                "mode_locked": effective_locked,
            },
        )

        acct = self._resolve_account_info(account_info, active_mode)
        positions = list(open_positions or [])
        if not positions and self.broker is not None:
            try:
                positions = list(self.broker.get_positions())
            except Exception:
                positions = []

        initial_state: CycleState = {
            "workflow_run_id": run_id,
            "correlation_id": corr_id,
            "symbol": sym,
            "timeframe": tf,
            "account_mode": active_mode,
            "mode_locked": effective_locked,
            "as_of_utc": _ensure_utc(as_of_utc) if as_of_utc is not None else None,
            "deadline_monotonic": time.monotonic() + timeout,
            "cancelled": False,
            "timed_out": False,
            "account_info": acct,
            "risk_state": risk_state,
            "open_positions": positions,
            "evidences": [],
            "candidate_proposals": [],
            "agent_outputs": {},
            "agent_latencies_ms": {},
            "degraded_agents": [],
            "aegis_ran": False,
            "executed": False,
            "errors": [],
        }

        try:
            final_state: CycleState = self._graph.invoke(initial_state)
            latency_ms = round((time.perf_counter() - started) * 1000.0, 3)
            final_status = str(final_state.get("status") or "COMPLETED_NO_TRADE")
            self._set_atlas_state(
                AgentState.COMPLETED if final_status not in {"CANCELLED", "TIMEOUT", "QA_BLOCKED"} else AgentState.DEGRADED,
                reason=f"Cycle {final_status}: {sym} {tf}",
                correlation_id=corr_id,
                workflow_run_id=run_id,
                symbol=sym,
            )
            self._emit_atlas(
                EventType.WORKFLOW_COMPLETED,
                correlation_id=corr_id,
                workflow_run_id=run_id,
                symbol=sym,
                status=final_status,
                latency_ms=latency_ms,
                payload={
                    "workflow_id": "atlas_langgraph_cycle_v1",
                    "executed": bool(final_state.get("executed", False)),
                    "aegis_ran": bool(final_state.get("aegis_ran", False)),
                    "rejection_reason": final_state.get("rejection_reason"),
                    "has_conflict": bool(final_state.get("has_conflict", False)),
                    "degraded_agents": list(final_state.get("degraded_agents") or []),
                },
            )
            result = {
                "workflow_run_id": run_id,
                "correlation_id": corr_id,
                "symbol": sym,
                "timeframe": tf,
                "account_mode": active_mode.value,
                "status": final_status,
                "aegis_ran": bool(final_state.get("aegis_ran", False)),
                "executed": bool(final_state.get("executed", False)),
                "rejection_reason": final_state.get("rejection_reason"),
                "has_conflict": bool(final_state.get("has_conflict", False)),
                "snapshot": final_state.get("snapshot"),
                "fusion_decision": final_state.get("fusion_decision"),
                "trade_proposal": final_state.get("trade_proposal"),
                "risk_decision": final_state.get("risk_decision"),
                "execution_report": final_state.get("execution_report"),
                "journal_entry": (final_state.get("journal_findings") or {}).get("journal_entry"),
                "qa_passed": bool((final_state.get("qa_findings") or {}).get("passed", True)),
                "degraded_agents": list(final_state.get("degraded_agents") or []),
                "agent_count_executed": len(final_state.get("agent_outputs") or {}),
                "agent_outputs": final_state.get("agent_outputs") or {},
                "latency_ms": latency_ms,
            }
            self._run_history.append({k: v for k, v in result.items() if k not in {"snapshot", "agent_outputs"}})
            if len(self._run_history) > 100:
                self._run_history = self._run_history[-100:]
            return result
        finally:
            with self._lock:
                self._cancel_flags.pop(run_id, None)
                if self._current_run_id == run_id:
                    self._current_run_id = None

    def run_meeting(
        self,
        topic: str,
        participant_ids: list[str],
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Convene a structured inter-agent War Room meeting (ZERO extra LLM calls)."""
        meeting_id = f"mtg-{uuid4().hex[:10]}"
        corr_id = f"corr-{meeting_id}"
        ctx = context or {}
        symbol = ctx.get("symbol")

        resolved_ids: list[str] = []
        for pid in participant_ids:
            canonical = resolve_agent_id(pid)
            if canonical not in resolved_ids:
                resolved_ids.append(canonical)

        self._emit_atlas(
            EventType.WORKFLOW_STARTED,
            correlation_id=corr_id,
            workflow_run_id=meeting_id,
            symbol=symbol,
            payload={
                "workflow_id": "structured_meeting",
                "meeting_id": meeting_id,
                "topic": topic,
                "participants": resolved_ids,
                "room_id": "meeting_room",
                "uses_llm": False,
            },
        )
        self._set_atlas_state(
            AgentState.COMMUNICATING,
            reason=f"Meeting: {topic}",
            correlation_id=corr_id,
            workflow_run_id=meeting_id,
            symbol=symbol,
        )

        messages: list[dict[str, Any]] = []
        for pid in resolved_ids:
            agent = self._agents.get(pid)
            if agent is not None:
                agent._transition(
                    AgentState.COMMUNICATING,
                    reason=f"Meeting: {topic[:80]}",
                    correlation_id=corr_id,
                    workflow_run_id=meeting_id,
                    symbol=symbol,
                    room_id="meeting_room",
                    status_text=f"In War Room: {topic[:60]}",
                )
                status_snap = agent.status_snapshot()
                msg_content = f"{agent.entry.name} status={status_snap['state']}, runs={status_snap['run_count']}."
                ev = agent.send_message(
                    self.agent_id,
                    message_type="SUMMARY",
                    content=msg_content,
                    structured_payload={"meeting_id": meeting_id, "topic": topic, "state": status_snap["state"]},
                    channel="war_room",
                    correlation_id=corr_id,
                    workflow_run_id=meeting_id,
                    symbol=symbol,
                )
                messages.append({"event_id": ev.event_id, "agent_id": pid, "content": msg_content})
                agent._transition(
                    AgentState.IDLE,
                    reason="Meeting adjourned",
                    correlation_id=corr_id,
                    workflow_run_id=meeting_id,
                    symbol=symbol,
                    room_id=agent.entry.default_room,
                )

        self._set_atlas_state(
            AgentState.IDLE,
            reason=f"Meeting adjourned: {topic[:80]}",
            correlation_id=corr_id,
            workflow_run_id=meeting_id,
            symbol=symbol,
        )
        self._emit_atlas(
            EventType.WORKFLOW_COMPLETED,
            correlation_id=corr_id,
            workflow_run_id=meeting_id,
            symbol=symbol,
            payload={
                "workflow_id": "structured_meeting",
                "meeting_id": meeting_id,
                "topic": topic,
                "participants": resolved_ids,
                "message_count": len(messages),
                "uses_llm": False,
            },
        )
        return {
            "meeting_id": meeting_id,
            "topic": topic,
            "participants": resolved_ids,
            "room_id": "meeting_room",
            "used_llm": False,
            "messages": messages,
            "completed_at": utc_now().isoformat(),
        }

    def get_agent_statuses(self) -> list[dict[str, Any]]:
        """Return health and runtime status snapshots for all 31 agents (M00 + 30)."""
        age = max(0.0, (utc_now() - self._last_heartbeat_at).total_seconds())
        atlas_snap = {
            "agent_id": self.agent_id,
            "codename": self.entry.codename,
            "name": self.entry.name,
            "division": self.entry.division.value,
            "role": self.entry.role,
            "room_id": self.entry.default_room,
            "desk_id": self.entry.desk_id,
            "state": self._atlas_state.value,
            "enabled": True,
            "is_critical": True,
            "can_be_disabled": False,
            "uses_llm": self.entry.uses_llm,
            "model_slot": self.entry.model_slot,
            "current_task_id": self._current_run_id,
            "last_heartbeat_at": self._last_heartbeat_at.isoformat(),
            "heartbeat_age_seconds": round(age, 3),
            "last_latency_ms": None,
            "run_count": len(self._run_history),
            "error_count": 0,
            "last_error": None,
        }
        return [atlas_snap] + [agent.status_snapshot() for agent in self._agents.values()]

    def get_run_history(self, limit: int = 20) -> list[dict[str, Any]]:
        if limit <= 0:
            return []
        return list(self._run_history[-limit:])

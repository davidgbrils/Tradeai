"""Evaluation & QA Division agents (E01 REPLAY through E04 ARGUS)."""

from __future__ import annotations

from typing import Any

from nexus.agents.base import RuntimeAgent, invoke_optional_llm
from nexus.agents.roster import get_roster_entry
from nexus.core.event_bus import EventBus
from nexus.core.qa_engine import QAEngine
from nexus.engines.backtest import BacktestEngine
from nexus.engines.evaluation import PerformanceEvaluationEngine
from nexus.engines.journal import TradingJournalEngine
from nexus.schemas.common import AccountMode, AgentState
from nexus.schemas.trading import TradeProposal


class ReplayAgent(RuntimeAgent):
    """E01 REPLAY — zero-lookahead backtesting engine wrapper."""

    def __init__(
        self,
        *,
        backtest_engine: BacktestEngine | None = None,
        event_bus: EventBus | None = None,
        account_mode: AccountMode = AccountMode.BACKTEST,
    ) -> None:
        super().__init__(
            get_roster_entry("E01_REPLAY"),
            event_bus=event_bus,
            account_mode=account_mode,
            working_state=AgentState.BACKTESTING,
        )
        self.backtest_engine = backtest_engine

    def _execute(self, context: dict[str, Any]) -> dict[str, Any]:
        request = context.get("backtest_request")
        if request is None:
            return {
                "status": "OK",
                "summary": "REPLAY standby (no backtest request attached to cycle).",
                "findings": {"ran_backtest": False},
            }
        engine = self.backtest_engine or BacktestEngine()
        result = engine.run(request)
        canonical = result.to_canonical()
        return {
            "status": "OK",
            "summary": (
                f"REPLAY backtest {canonical.run_id}: trades={canonical.metrics.total_trades}, "
                f"net_profit={canonical.metrics.net_profit_usd:.2f} USD."
            ),
            "findings": {"ran_backtest": True, "backtest_result": canonical},
        }


class MetricAgent(RuntimeAgent):
    """E02 METRIC — deterministic performance diagnostics + optional LLM commentary."""

    def __init__(
        self,
        *,
        evaluation_engine: PerformanceEvaluationEngine | None = None,
        llm_gateway: Any | None = None,
        event_bus: EventBus | None = None,
        account_mode: AccountMode = AccountMode.BACKTEST,
    ) -> None:
        super().__init__(
            get_roster_entry("E02_METRIC"),
            event_bus=event_bus,
            account_mode=account_mode,
            working_state=AgentState.ANALYZING,
            llm_gateway=llm_gateway,
        )
        self.evaluation_engine = evaluation_engine or PerformanceEvaluationEngine()

    def _execute(self, context: dict[str, Any]) -> dict[str, Any]:
        trades = list(context.get("trades") or [])
        risk_rejections = list(context.get("risk_rejections") or [])
        initial_balance = float(context.get("initial_balance_usd", 15.0))
        eval_report = self.evaluation_engine.evaluate(
            trades,
            initial_balance_usd=initial_balance,
            risk_rejections=risk_rejections,
            agent_latencies_ms=context.get("agent_latencies_ms"),
            signals_evaluated=int(context.get("signals_evaluated", 0)),
            proposals_generated=int(context.get("proposals_generated", 0)),
        )

        # Optional LLM narrative — report degraded honestly if offline without failing metrics.
        llm_note: str | None = None
        llm_degraded = False
        used_llm = False
        model_id = None
        token_usage: dict[str, Any] = {}
        if context.get("generate_llm_summary", False) or self.llm_gateway is not None:
            llm_res = invoke_optional_llm(
                self.llm_gateway,
                prompt=(
                    f"Summarize evaluation metrics concisely: trades={len(trades)}, "
                    f"rejections={len(risk_rejections)}, initial_balance=${initial_balance:.2f}."
                ),
                system_prompt="You are E02 METRIC. Never invent statistics beyond the provided numbers.",
                role=self.entry.model_slot or "evaluation",
                agent_id=self.agent_id,
                correlation_id=context.get("correlation_id"),
                max_tokens=160,
            )
            used_llm = bool(llm_res["used_llm"])
            llm_degraded = bool(llm_res["degraded"])
            llm_note = llm_res["output_text"] or None
            model_id = llm_res["model_id"]
            token_usage = llm_res["token_usage"]

        return {
            "status": "DEGRADED" if llm_degraded and context.get("require_llm", False) else "OK",
            "degraded": llm_degraded and bool(context.get("require_llm", False)),
            "used_llm": used_llm,
            "model_id": model_id,
            "token_usage": token_usage,
            "summary": f"METRIC evaluated {len(trades)} trades and {len(risk_rejections)} rejections.",
            "findings": {
                "evaluation_report": eval_report,
                "trade_count": len(trades),
                "rejection_count": len(risk_rejections),
                "llm_summary": llm_note,
                "llm_degraded": llm_degraded,
            },
        }


class ScribeAgent(RuntimeAgent):
    """E03 SCRIBE — trading journal recorder with optional LLM note drafting."""

    def __init__(
        self,
        *,
        journal_engine: TradingJournalEngine | None = None,
        llm_gateway: Any | None = None,
        event_bus: EventBus | None = None,
        account_mode: AccountMode = AccountMode.BACKTEST,
    ) -> None:
        super().__init__(
            get_roster_entry("E03_SCRIBE"),
            event_bus=event_bus,
            account_mode=account_mode,
            working_state=AgentState.WORKING,
            llm_gateway=llm_gateway,
        )
        self.journal_engine = journal_engine or TradingJournalEngine(persist=False)

    def _execute(self, context: dict[str, Any]) -> dict[str, Any]:
        symbol = str(context.get("symbol", "EURUSD")).upper()
        proposal: TradeProposal | None = context.get("trade_proposal")
        risk_decision = context.get("risk_decision")
        exec_report = context.get("execution_report")
        reason = str(context.get("rejection_reason") or "NO_TRADE")
        mode = context.get("account_mode") or self.account_mode

        entry = None
        if exec_report is not None and proposal is not None and getattr(exec_report, "status", "") in {"FILLED", "SUBMITTED", "PARTIAL"}:
            entry = self.journal_engine.record_trade_entry(
                proposal=proposal,
                order_result=exec_report.order_result,
                position=exec_report.position,
                tags=["atlas_cycle", mode.value.lower()],
            )
        elif proposal is not None:
            entry = self.journal_engine.record_rejection(
                proposal=proposal,
                reason=reason,
                outcome="REJECTED" if risk_decision is not None and not risk_decision.approved else "NO_TRADE",
                risk_decision=risk_decision,
                tags=["atlas_cycle", mode.value.lower()],
            )
        else:
            entry = self.journal_engine.create_entry(
                symbol=symbol,
                account_mode=mode,
                outcome="NO_TRADE",
                summary=f"Cycle completed without actionable TradeProposal ({reason}).",
                tags=["atlas_cycle", "no_proposal", mode.value.lower()],
                metadata={"reason": reason, "correlation_id": context.get("correlation_id")},
            )

        used_llm = False
        model_id = None
        token_usage: dict[str, Any] = {}
        llm_note = None
        llm_degraded = False
        if context.get("generate_llm_summary", False) or self.llm_gateway is not None:
            llm_res = invoke_optional_llm(
                self.llm_gateway,
                prompt=f"Write one concise journal note for {symbol}: outcome={entry.outcome}, reason={reason}.",
                system_prompt="You are E03 SCRIBE. Write factual trading journal notes only.",
                role=self.entry.model_slot or "fast",
                agent_id=self.agent_id,
                correlation_id=context.get("correlation_id"),
                max_tokens=120,
            )
            used_llm = bool(llm_res["used_llm"])
            llm_degraded = bool(llm_res["degraded"])
            llm_note = llm_res["output_text"] or None
            model_id = llm_res["model_id"]
            token_usage = llm_res["token_usage"]

        return {
            "status": "OK",
            "used_llm": used_llm,
            "model_id": model_id,
            "token_usage": token_usage,
            "summary": f"SCRIBE recorded journal entry {entry.entry_id} (outcome={entry.outcome}).",
            "findings": {
                "journal_entry": entry,
                "entry_id": entry.entry_id,
                "outcome": entry.outcome,
                "llm_note": llm_note,
                "llm_degraded": llm_degraded,
            },
        }


class ArgusAgent(RuntimeAgent):
    """E04 ARGUS — critical non-disableable runtime safety & invariant QA auditor."""

    def __init__(
        self,
        *,
        qa_engine: QAEngine | None = None,
        event_bus: EventBus | None = None,
        account_mode: AccountMode = AccountMode.BACKTEST,
    ) -> None:
        super().__init__(
            get_roster_entry("E04_ARGUS"),
            event_bus=event_bus,
            account_mode=account_mode,
            working_state=AgentState.MONITORING,
        )
        self.qa_engine = qa_engine or QAEngine()

    def _execute(self, context: dict[str, Any]) -> dict[str, Any]:
        # Verify mandatory cycle safety invariants strictly deterministically.
        executed = bool(context.get("executed", False))
        aegis_ran = bool(context.get("aegis_ran", False))
        risk_decision = context.get("risk_decision")
        mode = context.get("account_mode") or self.account_mode

        findings: list[dict[str, Any]] = []
        no_bypass = (not executed) or (
            aegis_ran
            and risk_decision is not None
            and bool(getattr(risk_decision, "approved", False))
        )
        findings.append(
            {
                "check": "aegis_mandatory_gate",
                "passed": no_bypass,
                "detail": f"executed={executed}, aegis_ran={aegis_ran}",
            }
        )
        no_backtest_live_exec = not (mode == AccountMode.BACKTEST and executed)
        findings.append(
            {
                "check": "backtest_mode_isolation",
                "passed": no_backtest_live_exec,
                "detail": f"mode={mode.value}, executed={executed}",
            }
        )

        if context.get("run_db_health_checks", False):
            db_qa = self.qa_engine.run_runtime_health_checks(persist=False)
            findings.extend(db_qa.get("findings", []))

        passed_all = all(bool(item.get("passed")) for item in findings)
        return {
            "status": "OK" if passed_all else "BLOCKED",
            "summary": f"ARGUS QA audit: {sum(1 for f in findings if f['passed'])}/{len(findings)} checks passed.",
            "findings": {
                "passed": passed_all,
                "checks": findings,
                "aegis_bypass_detected": not no_bypass,
            },
        }


def build_eval_qa_agents(
    *,
    backtest_engine: BacktestEngine | None = None,
    evaluation_engine: PerformanceEvaluationEngine | None = None,
    journal_engine: TradingJournalEngine | None = None,
    qa_engine: QAEngine | None = None,
    llm_gateway: Any | None = None,
    event_bus: EventBus | None = None,
    account_mode: AccountMode = AccountMode.BACKTEST,
) -> dict[str, RuntimeAgent]:
    """Instantiate all 4 Evaluation & QA Division agents (E04 ARGUS is critical)."""
    agents: list[RuntimeAgent] = [
        ReplayAgent(backtest_engine=backtest_engine, event_bus=event_bus, account_mode=account_mode),
        MetricAgent(evaluation_engine=evaluation_engine, llm_gateway=llm_gateway, event_bus=event_bus, account_mode=account_mode),
        ScribeAgent(journal_engine=journal_engine, llm_gateway=llm_gateway, event_bus=event_bus, account_mode=account_mode),
        ArgusAgent(qa_engine=qa_engine, event_bus=event_bus, account_mode=account_mode),
    ]
    return {agent.agent_id: agent for agent in agents}

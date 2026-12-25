"""Execution & Monitoring Division agents (D01 STRIKE through D04 SYNC)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from nexus.agents.base import RuntimeAgent
from nexus.agents.roster import get_roster_entry
from nexus.brokers.base import BrokerAdapter
from nexus.core.event_bus import EventBus
from nexus.engines.execution import ExecutionEngine
from nexus.engines.position_mgmt import PositionManagementEngine
from nexus.schemas.common import AccountMode, AgentState, utc_now
from nexus.schemas.trading import TradeProposal


def _ensure_utc(ts: datetime | None) -> datetime:
    if ts is None:
        return utc_now()
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


class StrikeAgent(RuntimeAgent):
    """D01 STRIKE — critical sole order executor delegating strictly to ExecutionEngine."""

    def __init__(
        self,
        *,
        execution_engine: ExecutionEngine | None = None,
        broker: BrokerAdapter | None = None,
        event_bus: EventBus | None = None,
        account_mode: AccountMode = AccountMode.BACKTEST,
    ) -> None:
        super().__init__(
            get_roster_entry("D01_STRIKE"),
            event_bus=event_bus,
            account_mode=account_mode,
            working_state=AgentState.EXECUTING,
        )
        self.execution_engine = execution_engine
        self.broker = broker

    def _execute(self, context: dict[str, Any]) -> dict[str, Any]:
        proposal: TradeProposal | None = context.get("trade_proposal")
        risk_decision = context.get("risk_decision")
        broker = context.get("broker") or self.broker
        if self.execution_engine is None:
            return {
                "status": "BLOCKED",
                "summary": "D01 STRIKE blocked: ExecutionEngine not attached.",
                "findings": {"executed": False, "reason": "EXECUTION_ENGINE_MISSING"},
            }
        if broker is None:
            return {
                "status": "BLOCKED",
                "summary": "D01 STRIKE blocked: Broker adapter not attached.",
                "findings": {"executed": False, "reason": "BROKER_MISSING"},
            }
        if proposal is None or risk_decision is None or not bool(getattr(risk_decision, "approved", False)):
            return {
                "status": "BLOCKED",
                "summary": "D01 STRIKE blocked: AEGIS-approved RiskDecision required.",
                "findings": {"executed": False, "reason": "AEGIS_APPROVAL_REQUIRED"},
            }

        snapshot = context.get("snapshot")
        report = self.execution_engine.execute_proposal(
            proposal,
            risk_decision,
            broker=broker,
            market_data_timestamp=_ensure_utc(snapshot.timestamp_utc) if snapshot is not None else None,
            is_market_data_stale=bool(snapshot.is_stale) if snapshot is not None else False,
            now_utc=_ensure_utc(context.get("as_of_utc")),
            raise_on_safety_error=False,
        )
        return {
            "status": "OK" if report.status in {"FILLED", "SUBMITTED", "PARTIAL"} else "BLOCKED",
            "summary": f"STRIKE execution status={report.status} (ticket={report.broker_ticket}).",
            "findings": {
                "executed": report.status in {"FILLED", "SUBMITTED", "PARTIAL"},
                "execution_report": report,
                "execution_status": report.status,
                "broker_ticket": report.broker_ticket,
                "error_code": report.error_code,
            },
        }


class RadarAgent(RuntimeAgent):
    """D02 RADAR — critical active position & protection monitor."""

    def __init__(
        self,
        *,
        position_mgmt: PositionManagementEngine | None = None,
        broker: BrokerAdapter | None = None,
        event_bus: EventBus | None = None,
        account_mode: AccountMode = AccountMode.BACKTEST,
    ) -> None:
        super().__init__(
            get_roster_entry("D02_RADAR"),
            event_bus=event_bus,
            account_mode=account_mode,
            working_state=AgentState.MONITORING,
        )
        self.position_mgmt = position_mgmt or PositionManagementEngine(event_bus=event_bus)
        self.broker = broker

    def _execute(self, context: dict[str, Any]) -> dict[str, Any]:
        broker = context.get("broker") or self.broker
        if broker is None:
            return {
                "status": "OK",
                "summary": "RADAR monitoring idle (no broker attached).",
                "findings": {"actions": [], "active_positions": len(self.position_mgmt.list_active_positions())},
            }
        actions = self.position_mgmt.monitor_cycle(broker, now_utc=_ensure_utc(context.get("as_of_utc")))
        return {
            "status": "OK",
            "summary": (
                f"RADAR monitor cycle complete: {len(actions)} actions, "
                f"{len(self.position_mgmt.list_active_positions())} tracked open positions."
            ),
            "findings": {
                "actions": actions,
                "action_count": len(actions),
                "active_positions": len(self.position_mgmt.list_active_positions()),
                "monitoring_active": self.position_mgmt.monitoring_active,
            },
        }


class GuardAgent(RuntimeAgent):
    """D03 GUARD — operational control lock, pause & kill-switch watchdog."""

    def __init__(
        self,
        *,
        execution_engine: ExecutionEngine | None = None,
        event_bus: EventBus | None = None,
        account_mode: AccountMode = AccountMode.BACKTEST,
    ) -> None:
        super().__init__(
            get_roster_entry("D03_GUARD"),
            event_bus=event_bus,
            account_mode=account_mode,
            working_state=AgentState.MONITORING,
        )
        self.execution_engine = execution_engine

    def _execute(self, context: dict[str, Any]) -> dict[str, Any]:
        mode = context.get("account_mode") or self.account_mode
        mode_locked = bool(context.get("mode_locked", mode in {AccountMode.CENT, AccountMode.STANDARD}))
        kill_switch = bool(context.get("kill_switch_active", False))
        entries_paused = False
        service_stopped = False
        if self.execution_engine is not None:
            snap = self.execution_engine.control_state.snapshot()
            entries_paused = bool(snap.get("entries_paused", False))
            service_stopped = bool(snap.get("service_stopped", False))

        execution_permitted = (
            mode != AccountMode.BACKTEST
            and not mode_locked
            and not kill_switch
            and not entries_paused
            and not service_stopped
        )
        reasons: list[str] = []
        if mode == AccountMode.BACKTEST:
            reasons.append("BACKTEST_MODE_NO_LIVE_EXECUTION")
        if mode_locked:
            reasons.append("MODE_LOCKED")
        if kill_switch:
            reasons.append("KILL_SWITCH_ACTIVE")
        if entries_paused:
            reasons.append("ENTRIES_PAUSED")
        if service_stopped:
            reasons.append("SERVICE_STOPPED")

        return {
            "status": "OK" if execution_permitted else "BLOCKED",
            "summary": f"GUARD execution_permitted={execution_permitted} (reasons={reasons}).",
            "findings": {
                "execution_permitted": execution_permitted,
                "mode_locked": mode_locked,
                "kill_switch_active": kill_switch,
                "entries_paused": entries_paused,
                "service_stopped": service_stopped,
                "reasons": reasons,
            },
        }


class SyncAgent(RuntimeAgent):
    """D04 SYNC — broker/internal position and order reconciliation coordinator."""

    def __init__(
        self,
        *,
        position_mgmt: PositionManagementEngine | None = None,
        broker: BrokerAdapter | None = None,
        event_bus: EventBus | None = None,
        account_mode: AccountMode = AccountMode.BACKTEST,
    ) -> None:
        super().__init__(
            get_roster_entry("D04_SYNC"),
            event_bus=event_bus,
            account_mode=account_mode,
            working_state=AgentState.MONITORING,
        )
        self.position_mgmt = position_mgmt or PositionManagementEngine(event_bus=event_bus)
        self.broker = broker

    def _execute(self, context: dict[str, Any]) -> dict[str, Any]:
        broker = context.get("broker") or self.broker
        if broker is None:
            return {
                "status": "OK",
                "summary": "SYNC idle (no broker attached).",
                "findings": {"reconciled": True, "is_clean": True},
            }
        report = self.position_mgmt.reconcile_with_broker(broker)
        return {
            "status": "OK" if report.is_clean else "DEGRADED",
            "degraded": not report.is_clean,
            "summary": f"SYNC reconciliation is_clean={report.is_clean}.",
            "findings": {"reconciliation_report": report, "is_clean": report.is_clean},
        }


def build_execution_mon_agents(
    *,
    execution_engine: ExecutionEngine | None = None,
    position_mgmt: PositionManagementEngine | None = None,
    broker: BrokerAdapter | None = None,
    event_bus: EventBus | None = None,
    account_mode: AccountMode = AccountMode.BACKTEST,
) -> dict[str, RuntimeAgent]:
    """Instantiate all 4 Execution & Monitoring Division agents."""
    pm = position_mgmt or (execution_engine.position_mgmt if execution_engine is not None else PositionManagementEngine(event_bus=event_bus))
    agents: list[RuntimeAgent] = [
        StrikeAgent(execution_engine=execution_engine, broker=broker, event_bus=event_bus, account_mode=account_mode),
        RadarAgent(position_mgmt=pm, broker=broker, event_bus=event_bus, account_mode=account_mode),
        GuardAgent(execution_engine=execution_engine, event_bus=event_bus, account_mode=account_mode),
        SyncAgent(position_mgmt=pm, broker=broker, event_bus=event_bus, account_mode=account_mode),
    ]
    return {agent.agent_id: agent for agent in agents}

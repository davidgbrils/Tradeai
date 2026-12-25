"""Risk Management Division agents (C01 AEGIS through C05 MARGIN)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from nexus.agents.base import RuntimeAgent
from nexus.agents.roster import get_roster_entry
from nexus.core.event_bus import EventBus
from nexus.engines.margin_cost import MarginCostEngine
from nexus.engines.portfolio import PortfolioEngine
from nexus.engines.position_sizing import PositionSizingEngine
from nexus.engines.risk import RiskAccountState, RiskEngine, RiskPolicy
from nexus.engines.sl_tp import SLTPEngine
from nexus.schemas.common import AccountMode, AgentState, utc_now
from nexus.schemas.events import EventType
from nexus.schemas.trading import AccountInfo, TradeProposal


def _ensure_utc(ts: datetime | None) -> datetime:
    if ts is None:
        return utc_now()
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


class AegisAgent(RuntimeAgent):
    """C01 AEGIS — critical non-disableable deterministic 18-check risk gate."""

    def __init__(
        self,
        *,
        risk_engine: RiskEngine | None = None,
        event_bus: EventBus | None = None,
        account_mode: AccountMode = AccountMode.BACKTEST,
    ) -> None:
        super().__init__(
            get_roster_entry("C01_AEGIS"),
            event_bus=event_bus,
            account_mode=account_mode,
            working_state=AgentState.RISK_REVIEW,
        )
        self.risk_engine = risk_engine or RiskEngine()

    def _execute(self, context: dict[str, Any]) -> dict[str, Any]:
        proposal: TradeProposal | None = context.get("trade_proposal")
        symbol = str(context.get("symbol", proposal.symbol if proposal else "EURUSD")).upper()
        if proposal is None:
            return {
                "status": "OK",
                "summary": f"No TradeProposal submitted to C01 AEGIS for {symbol}.",
                "findings": {"risk_decision": None, "approved": False, "rejection_codes": ["NO_PROPOSAL"]},
            }

        account: AccountInfo = context["account_info"]
        spec = context["symbol_spec"]
        snapshot = context.get("snapshot")
        open_positions = list(context.get("open_positions") or [])
        risk_state: RiskAccountState | None = context.get("risk_state")
        news_result = context.get("news_filter_result")
        now_utc = _ensure_utc(context.get("as_of_utc"))

        decision = self.risk_engine.evaluate_proposal(
            proposal,
            account,
            spec,
            snapshot,
            open_positions=open_positions,
            risk_state=risk_state,
            news_result=news_result,
            now_utc=now_utc,
            spread_points=float(snapshot.spread_points) if snapshot is not None else None,
        )

        event_type = EventType.RISK_APPROVED if decision.approved else EventType.RISK_REJECTED
        self._emit(
            event_type,
            correlation_id=context.get("correlation_id"),
            workflow_run_id=context.get("workflow_run_id"),
            symbol=symbol,
            status="APPROVED" if decision.approved else "REJECTED",
            error_code=",".join(decision.rejection_codes[:3]) if decision.rejection_codes else None,
            payload={
                "decision_id": decision.decision_id,
                "proposal_id": decision.proposal_id,
                "approved": decision.approved,
                "approved_volume": decision.approved_volume,
                "estimated_risk_usd": decision.estimated_risk_usd,
                "estimated_risk_pct": decision.estimated_risk_pct,
                "net_rr": decision.net_rr,
                "rejection_codes": list(decision.rejection_codes),
                "checks_passed": sum(1 for c in decision.checks if c.passed),
                "checks_total": len(decision.checks),
            },
        )
        return {
            "status": "OK" if decision.approved else "BLOCKED",
            "summary": (
                f"AEGIS {'APPROVED' if decision.approved else 'REJECTED'} {proposal.proposal_id} "
                f"(vol={decision.approved_volume}, risk={decision.estimated_risk_pct:.2f}%, "
                f"codes={decision.rejection_codes})."
            ),
            "findings": {
                "risk_decision": decision,
                "approved": decision.approved,
                "approved_volume": decision.approved_volume,
                "estimated_risk_usd": decision.estimated_risk_usd,
                "estimated_risk_pct": decision.estimated_risk_pct,
                "net_rr": decision.net_rr,
                "rejection_codes": list(decision.rejection_codes),
                "checks_count": len(decision.checks),
            },
        }


class ScaleAgent(RuntimeAgent):
    """C02 SCALE — conservative Decimal position sizing helper."""

    def __init__(
        self,
        *,
        sizing_engine: PositionSizingEngine | None = None,
        policy: RiskPolicy | None = None,
        event_bus: EventBus | None = None,
        account_mode: AccountMode = AccountMode.BACKTEST,
    ) -> None:
        super().__init__(
            get_roster_entry("C02_SCALE"),
            event_bus=event_bus,
            account_mode=account_mode,
            working_state=AgentState.RISK_REVIEW,
        )
        self.sizing_engine = sizing_engine or PositionSizingEngine()
        self.policy = policy or RiskPolicy()

    def _execute(self, context: dict[str, Any]) -> dict[str, Any]:
        proposal: TradeProposal | None = context.get("trade_proposal")
        account: AccountInfo | None = context.get("account_info")
        spec = context.get("symbol_spec")
        if proposal is None or account is None or spec is None:
            return {"status": "OK", "summary": "No proposal to size.", "findings": {"position_size": None}}
        res = self.sizing_engine.calculate_size(
            equity=float(account.equity),
            spec=spec,
            entry_price=float(proposal.proposed_entry),
            stop_loss=float(proposal.stop_loss),
            risk_pct=float(self.policy.risk_per_trade_pct),
            side=proposal.side,
            hard_limit_pct=float(self.policy.hard_limit_pct),
            free_margin=float(account.free_margin),
        )
        return {
            "status": "OK" if res.approved else "BLOCKED",
            "summary": f"Sizing: approved={res.approved}, volume={res.volume}, risk_pct={res.risk_pct_actual:.2f}%.",
            "findings": {"position_size": res, "approved": res.approved, "volume": res.volume, "risk_pct_actual": res.risk_pct_actual},
        }


class AnchorAgent(RuntimeAgent):
    """C03 ANCHOR — structural SL/TP & net R:R validator."""

    def __init__(
        self,
        *,
        sl_tp_engine: SLTPEngine | None = None,
        policy: RiskPolicy | None = None,
        event_bus: EventBus | None = None,
        account_mode: AccountMode = AccountMode.BACKTEST,
    ) -> None:
        super().__init__(
            get_roster_entry("C03_ANCHOR"),
            event_bus=event_bus,
            account_mode=account_mode,
            working_state=AgentState.RISK_REVIEW,
        )
        self.sl_tp_engine = sl_tp_engine or SLTPEngine()
        self.policy = policy or RiskPolicy()

    def _execute(self, context: dict[str, Any]) -> dict[str, Any]:
        proposal: TradeProposal | None = context.get("trade_proposal")
        spec = context.get("symbol_spec")
        snapshot = context.get("snapshot")
        if proposal is None or spec is None:
            return {"status": "OK", "summary": "No proposal SL/TP to validate.", "findings": {"sl_tp": None}}
        res = self.sl_tp_engine.validate_sl_tp(
            side=proposal.side,
            entry_price=float(proposal.proposed_entry),
            stop_loss=float(proposal.stop_loss),
            take_profit=float(proposal.take_profit),
            spec=spec,
            min_net_rr=float(self.policy.min_net_rr),
            spread_points=float(snapshot.spread_points) if snapshot is not None else None,
            current_bid=float(snapshot.bid) if snapshot is not None else None,
            current_ask=float(snapshot.ask) if snapshot is not None else None,
        )
        return {
            "status": "OK" if res.valid else "BLOCKED",
            "summary": f"SL/TP valid={res.valid}, net_rr={res.net_rr}.",
            "findings": {"sl_tp": res, "valid": res.valid, "net_rr": res.net_rr},
        }


class BalanceAgent(RuntimeAgent):
    """C04 BALANCE — portfolio correlation & anti-pattern guard."""

    def __init__(
        self,
        *,
        portfolio_engine: PortfolioEngine | None = None,
        policy: RiskPolicy | None = None,
        event_bus: EventBus | None = None,
        account_mode: AccountMode = AccountMode.BACKTEST,
    ) -> None:
        super().__init__(
            get_roster_entry("C04_BALANCE"),
            event_bus=event_bus,
            account_mode=account_mode,
            working_state=AgentState.RISK_REVIEW,
        )
        self.portfolio_engine = portfolio_engine or PortfolioEngine()
        self.policy = policy or RiskPolicy()

    def _execute(self, context: dict[str, Any]) -> dict[str, Any]:
        proposal: TradeProposal | None = context.get("trade_proposal")
        account: AccountInfo | None = context.get("account_info")
        if proposal is None or account is None:
            return {"status": "OK", "summary": "No proposal for portfolio check.", "findings": {"portfolio": None}}
        volume = float(context.get("sized_volume") or 0.01)
        res = self.portfolio_engine.evaluate_portfolio(
            symbol=proposal.symbol,
            side=proposal.side,
            entry_price=float(proposal.proposed_entry),
            volume=max(volume, 0.01),
            proposed_risk_usd=float(context.get("estimated_risk_usd") or 0.0),
            equity=float(account.equity),
            open_positions=list(context.get("open_positions") or []),
            spec=context.get("symbol_spec"),
            max_open_risk_pct=float(self.policy.max_open_risk_pct),
            max_correlated_positions=int(self.policy.max_correlated_positions),
        )
        return {
            "status": "OK" if res.approved else "BLOCKED",
            "summary": f"Portfolio check approved={res.approved}.",
            "findings": {"portfolio": res, "approved": res.approved},
        }


class MarginAgent(RuntimeAgent):
    """C05 MARGIN — margin buffer & full cost breakdown auditor."""

    def __init__(
        self,
        *,
        margin_cost_engine: MarginCostEngine | None = None,
        policy: RiskPolicy | None = None,
        event_bus: EventBus | None = None,
        account_mode: AccountMode = AccountMode.BACKTEST,
    ) -> None:
        super().__init__(
            get_roster_entry("C05_MARGIN"),
            event_bus=event_bus,
            account_mode=account_mode,
            working_state=AgentState.RISK_REVIEW,
        )
        self.margin_cost_engine = margin_cost_engine or MarginCostEngine()
        self.policy = policy or RiskPolicy()

    def _execute(self, context: dict[str, Any]) -> dict[str, Any]:
        proposal: TradeProposal | None = context.get("trade_proposal")
        account: AccountInfo | None = context.get("account_info")
        spec = context.get("symbol_spec")
        snapshot = context.get("snapshot")
        if proposal is None or account is None or spec is None:
            return {"status": "OK", "summary": "No proposal for margin audit.", "findings": {"margin": None}}
        volume = float(context.get("sized_volume") or spec.volume_min)
        res = self.margin_cost_engine.evaluate(
            spec=spec,
            side=proposal.side,
            volume=max(volume, spec.volume_min),
            entry_price=float(proposal.proposed_entry),
            equity=float(account.equity),
            free_margin=float(account.free_margin),
            leverage=int(account.leverage),
            spread_points=float(snapshot.spread_points) if snapshot is not None else None,
            max_spread_points=float(self.policy.max_spread_points),
            min_free_margin_buffer_pct=float(self.policy.min_free_margin_buffer_pct),
        )
        return {
            "status": "OK" if res.approved else "BLOCKED",
            "summary": f"Margin audit approved={res.approved}.",
            "findings": {"margin": res, "approved": res.approved},
        }


def build_risk_mgmt_agents(
    *,
    risk_engine: RiskEngine | None = None,
    event_bus: EventBus | None = None,
    account_mode: AccountMode = AccountMode.BACKTEST,
) -> dict[str, RuntimeAgent]:
    """Instantiate all 5 Risk Management Division agents (C01 AEGIS is mandatory & critical)."""
    engine = risk_engine or RiskEngine()
    policy = getattr(engine, "policy", RiskPolicy())
    agents: list[RuntimeAgent] = [
        AegisAgent(risk_engine=engine, event_bus=event_bus, account_mode=account_mode),
        ScaleAgent(policy=policy, event_bus=event_bus, account_mode=account_mode),
        AnchorAgent(policy=policy, event_bus=event_bus, account_mode=account_mode),
        BalanceAgent(policy=policy, event_bus=event_bus, account_mode=account_mode),
        MarginAgent(policy=policy, event_bus=event_bus, account_mode=account_mode),
    ]
    return {agent.agent_id: agent for agent in agents}

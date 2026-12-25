"""Trading, positions, orders, risk, journal, analytics, bot, and emergency control routes."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from nexus.api.deps import NexusRuntime, get_runtime, require_auth
from nexus.db.models import (
    DealModel,
    EquitySnapshotModel,
    OrderModel,
    PositionModel,
    RiskDecisionModel,
    TradeProposalModel,
)
from nexus.db.session import get_db
from nexus.engines.risk import RiskPolicy
from nexus.schemas.common import AccountMode, OrderSide, Timeframe, utc_now
from nexus.schemas.trading import PositionInfo, RiskProfile, TradeProposal

router = APIRouter(tags=["trading", "risk", "emergency"])


class ClosePositionRequest(BaseModel):
    reason: str = "operator_close"


class EmergencyReasonRequest(BaseModel):
    reason: str = "operator_request"


class StopStrategyRequest(BaseModel):
    strategy_id: str
    reason: str = "operator_stop"


class FlattenRequest(BaseModel):
    confirmation: str = ""
    reason: str = "operator_emergency_close"


class CalculateSizeRequest(BaseModel):
    symbol: str = "EURUSD"
    side: OrderSide = OrderSide.BUY
    equity: float | None = Field(default=None, gt=0.0)
    entry_price: float = Field(gt=0.0)
    stop_loss: float = Field(gt=0.0)
    risk_pct: float | None = Field(default=None, gt=0.0, le=100.0)


class ProposalSubmitRequest(BaseModel):
    strategy_id: str = "manual_review"
    strategy_version: str = "1.0.0"
    symbol: str = "EURUSD"
    side: OrderSide = OrderSide.BUY
    entry_type: str = "MARKET"
    proposed_entry: float = Field(gt=0.0)
    stop_loss: float = Field(gt=0.0)
    take_profit: float = Field(gt=0.0)
    invalidation_condition: str = "manual_invalidation"


class JournalCreateRequest(BaseModel):
    symbol: str = "EURUSD"
    outcome: str = "NO_TRADE"
    summary: str = Field(min_length=1, max_length=4000)
    strategy_id: str | None = None
    position_id: str | None = None
    proposal_id: str | None = None
    side: OrderSide | None = None
    pnl_usd: float = 0.0
    r_multiple: float | None = None
    lessons_learned: str = ""
    tags: list[str] = Field(default_factory=list)


def _list_positions_data(db: Session, runtime: NexusRuntime) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for tracked in runtime.position_mgmt.list_active_positions():
        items.append(tracked.to_position_info().model_dump(mode="json"))
    if not items:
        rows = db.execute(
            select(PositionModel).where(PositionModel.status == "OPEN").order_by(desc(PositionModel.opened_at))
        ).scalars().all()
        for row in rows:
            items.append(
                {
                    "position_id": row.position_id,
                    "account_id": row.account_id,
                    "account_mode": row.account_mode,
                    "broker_ticket": row.broker_ticket,
                    "symbol": row.symbol,
                    "side": row.side,
                    "volume": float(row.volume),
                    "entry_price": float(row.entry_price),
                    "current_price": float(row.current_price),
                    "stop_loss": row.stop_loss,
                    "take_profit": row.take_profit,
                    "unrealized_pnl": float(row.unrealized_pnl),
                    "realized_pnl": float(row.realized_pnl),
                    "swap": float(row.swap),
                    "commission": float(row.commission),
                    "protection_verified": bool(row.protection_verified),
                    "status": row.status,
                    "strategy_id": row.strategy_id,
                    "opened_at": row.opened_at.isoformat() if row.opened_at else None,
                    "closed_at": row.closed_at.isoformat() if row.closed_at else None,
                }
            )
    return items


@router.get("/trading/positions")
def get_trading_positions(
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> list[dict[str, Any]]:
    return _list_positions_data(db, runtime)


@router.get("/positions")
def get_positions_alias(
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> list[dict[str, Any]]:
    return _list_positions_data(db, runtime)


@router.post("/trading/positions/{position_id}/close")
def close_position(
    position_id: str,
    body: ClosePositionRequest | None = None,
    actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    reason = body.reason if body else "operator_close"
    broker = runtime.active_broker()
    tracked = runtime.position_mgmt.get_position(position_id)
    if tracked is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Open position not found: {position_id}")
    try:
        result = broker.close_position(position_id, comment=reason[:31])
        runtime.position_mgmt.mark_closed(position_id, reason=reason)
        runtime.audit.log(
            actor=actor,
            action="position.closed",
            resource_type="position",
            resource_id=position_id,
            details={"reason": reason, "status": getattr(result, "status", "CLOSED")},
        )
        return {"ok": True, "position_id": position_id, "reason": reason}
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


def _list_orders_data(db: Session, limit: int) -> list[dict[str, Any]]:
    rows = db.execute(
        select(OrderModel).order_by(desc(OrderModel.submitted_at)).limit(limit)
    ).scalars().all()
    return [
        {
            "order_id": r.order_id,
            "order_request_id": r.order_request_id,
            "proposal_id": r.proposal_id,
            "risk_decision_id": r.risk_decision_id,
            "account_id": r.account_id,
            "account_mode": r.account_mode,
            "broker_ticket": r.broker_ticket,
            "symbol": r.symbol,
            "side": r.side,
            "order_type": r.order_type,
            "requested_volume": float(r.requested_volume),
            "filled_volume": float(r.filled_volume),
            "requested_price": r.requested_price,
            "filled_price": r.filled_price,
            "stop_loss": r.stop_loss,
            "take_profit": r.take_profit,
            "slippage_points": r.slippage_points,
            "commission_usd": float(r.commission_usd),
            "status": r.status,
            "protection_verified": bool(r.protection_verified),
            "error_code": r.error_code,
            "error_message": r.error_message,
            "submitted_at": r.submitted_at.isoformat() if r.submitted_at else None,
            "executed_at": r.executed_at.isoformat() if r.executed_at else None,
        }
        for r in rows
    ]


@router.get("/trading/orders")
def get_trading_orders(
    limit: int = Query(default=50, ge=1, le=500),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    return _list_orders_data(db, limit)


@router.get("/orders")
def get_orders_alias(
    limit: int = Query(default=50, ge=1, le=500),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    return _list_orders_data(db, limit)


@router.get("/trading/deals")
def get_trading_deals(
    limit: int = Query(default=100, ge=1, le=1000),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    rows = db.execute(select(DealModel).order_by(desc(DealModel.executed_at)).limit(limit)).scalars().all()
    return [
        {
            "deal_id": r.deal_id,
            "order_id": r.order_id,
            "position_id": r.position_id,
            "account_id": r.account_id,
            "account_mode": r.account_mode,
            "broker_deal_ticket": r.broker_deal_ticket,
            "symbol": r.symbol,
            "side": r.side,
            "entry_type": r.entry_type,
            "volume": float(r.volume),
            "price": float(r.price),
            "commission": float(r.commission),
            "swap": float(r.swap),
            "profit": float(r.profit),
            "executed_at": r.executed_at.isoformat() if r.executed_at else None,
        }
        for r in rows
    ]


@router.get("/trading/proposals")
def get_trading_proposals(
    limit: int = Query(default=50, ge=1, le=500),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    rows = db.execute(
        select(TradeProposalModel).order_by(desc(TradeProposalModel.created_at)).limit(limit)
    ).scalars().all()
    return [
        {
            "proposal_id": r.proposal_id,
            "strategy_id": r.strategy_id,
            "strategy_version": r.strategy_version,
            "symbol": r.symbol,
            "side": r.side,
            "entry_type": r.entry_type,
            "proposed_entry": float(r.proposed_entry),
            "stop_loss": float(r.stop_loss),
            "take_profit": float(r.take_profit),
            "planned_rr": float(r.planned_rr),
            "estimated_costs": float(r.estimated_costs),
            "market_snapshot_id": r.market_snapshot_id,
            "evidence": list(r.evidence_json or []),
            "invalidation_condition": r.invalidation_condition,
            "expiration_time": r.expiration_time.isoformat() if r.expiration_time else utc_now().isoformat(),
            "risk_approval_status": r.risk_approval_status,
            "execution_mode": r.execution_mode,
        }
        for r in rows
    ]


@router.post("/trading/proposals")
def submit_trading_proposal(
    body: ProposalSubmitRequest,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    """Evaluate a submitted proposal strictly through C01 AEGIS; never executes directly."""
    sym = body.symbol.strip().upper()
    risk_dist = abs(body.proposed_entry - body.stop_loss)
    reward_dist = abs(body.take_profit - body.proposed_entry)
    if risk_dist <= 0 or reward_dist <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Stop loss and take profit must differ from entry.")
    planned_rr = round(reward_dist / risk_dist, 4)

    snap = runtime.market_data_engine.create_snapshot(sym, Timeframe.M15, raise_on_stale=False)
    spec = runtime.market_data_engine.get_symbol_spec(sym)
    account = runtime.get_active_account(db)

    proposal_id = f"prop_{uuid4().hex[:12]}"
    proposal = TradeProposal(
        proposal_id=proposal_id,
        strategy_id=body.strategy_id,
        strategy_version=body.strategy_version,
        symbol=sym,
        side=body.side,
        entry_type="MARKET" if body.entry_type not in ("MARKET", "LIMIT", "STOP") else body.entry_type,  # type: ignore[arg-type]
        proposed_entry=body.proposed_entry,
        stop_loss=body.stop_loss,
        take_profit=body.take_profit,
        planned_rr=planned_rr,
        estimated_costs=0.0,
        market_snapshot_id=snap.snapshot_id,
        evidence=[],
        invalidation_condition=body.invalidation_condition,
        expiration_time=utc_now() + timedelta(minutes=15),
        risk_approval_status="PENDING",
        execution_mode=runtime.mode_guard.current_mode,
    )
    open_positions = [
        PositionInfo(**p) for p in _list_positions_data(db, runtime)
    ]
    signed_decision = runtime.risk_engine.evaluate_proposal(
        proposal,
        account,
        spec,
        snap,
        open_positions=open_positions,
        broker=runtime.active_broker(),
        mode_guard=runtime.mode_guard,
    )
    approval_status = "APPROVED" if signed_decision.approved else "REJECTED"
    proposal = proposal.model_copy(update={"risk_approval_status": approval_status})

    db.add(
        TradeProposalModel(
            proposal_id=proposal.proposal_id,
            strategy_id=proposal.strategy_id,
            strategy_version=proposal.strategy_version,
            symbol=proposal.symbol,
            side=proposal.side.value,
            entry_type=proposal.entry_type,
            proposed_entry=proposal.proposed_entry,
            stop_loss=proposal.stop_loss,
            take_profit=proposal.take_profit,
            planned_rr=proposal.planned_rr,
            estimated_costs=proposal.estimated_costs,
            market_snapshot_id=proposal.market_snapshot_id,
            evidence_json=[],
            invalidation_condition=proposal.invalidation_condition,
            expiration_time=proposal.expiration_time,
            risk_approval_status=approval_status,
            execution_mode=proposal.execution_mode.value,
        )
    )
    db.flush()
    rd = signed_decision.to_risk_decision()
    db.add(
        RiskDecisionModel(
            decision_id=rd.decision_id,
            proposal_id=rd.proposal_id,
            approved=rd.approved,
            account_mode=rd.account_mode.value,
            approved_volume=rd.approved_volume,
            estimated_risk_usd=rd.estimated_risk_usd,
            estimated_risk_pct=rd.estimated_risk_pct,
            net_rr=rd.net_rr,
            effective_stop_loss=rd.effective_stop_loss,
            effective_take_profit=rd.effective_take_profit,
            rejection_codes_json=list(rd.rejection_codes),
            checks_json=[c.model_dump(mode="json") for c in rd.checks],
            decided_by=rd.decided_by,
            decided_at=rd.decided_at,
        )
    )
    db.commit()

    runtime.audit.log(
        actor=actor,
        action="proposal.evaluated",
        resource_type="trade_proposal",
        resource_id=proposal.proposal_id,
        details={"approved": rd.approved, "rejection_codes": rd.rejection_codes},
    )
    result = proposal.model_dump(mode="json")
    result["risk_decision"] = rd.model_dump(mode="json")
    return result


def _list_risk_decisions(db: Session, limit: int) -> list[dict[str, Any]]:
    rows = db.execute(
        select(RiskDecisionModel).order_by(desc(RiskDecisionModel.decided_at)).limit(limit)
    ).scalars().all()
    return [
        {
            "decision_id": r.decision_id,
            "proposal_id": r.proposal_id,
            "approved": bool(r.approved),
            "account_mode": r.account_mode,
            "approved_volume": float(r.approved_volume),
            "estimated_risk_usd": float(r.estimated_risk_usd),
            "estimated_risk_pct": float(r.estimated_risk_pct),
            "net_rr": r.net_rr,
            "effective_stop_loss": r.effective_stop_loss,
            "effective_take_profit": r.effective_take_profit,
            "rejection_codes": list(r.rejection_codes_json or []),
            "checks": list(r.checks_json or []),
            "decided_by": r.decided_by,
            "decided_at": r.decided_at.isoformat() if r.decided_at else utc_now().isoformat(),
        }
        for r in rows
    ]


@router.get("/trading/risk-decisions")
def get_trading_risk_decisions(
    limit: int = Query(default=50, ge=1, le=500),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    return _list_risk_decisions(db, limit)


@router.get("/risk/decisions")
def get_risk_decisions(
    limit: int = Query(default=50, ge=1, le=500),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    return _list_risk_decisions(db, limit)


@router.get("/risk/profile")
def get_risk_profile(runtime: NexusRuntime = Depends(get_runtime)) -> dict[str, Any]:
    return runtime.risk_profile.model_dump(mode="json")


def _apply_risk_profile_update(
    payload: dict[str, Any],
    actor: str,
    runtime: NexusRuntime,
) -> dict[str, Any]:
    current = runtime.risk_profile.model_dump()
    current.update({k: v for k, v in payload.items() if k in current})
    try:
        updated = RiskProfile.model_validate(current)
        policy = RiskPolicy.from_profile(updated)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    runtime.risk_profile = updated
    runtime.risk_engine.policy = policy
    runtime.audit.log(
        actor=actor,
        action="risk.profile_updated",
        resource_type="risk_profile",
        resource_id=updated.profile_id,
        details=updated.model_dump(mode="json"),
    )
    return updated.model_dump(mode="json")


@router.patch("/risk/profile")
def patch_risk_profile(
    payload: dict[str, Any],
    actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    return _apply_risk_profile_update(payload, actor, runtime)


@router.put("/risk/profile")
def put_risk_profile(
    payload: dict[str, Any],
    actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    return _apply_risk_profile_update(payload, actor, runtime)


@router.get("/risk/status")
def get_risk_status(
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    account = runtime.get_active_account(db)
    open_positions = _list_positions_data(db, runtime)
    return {
        "agent_id": "C01_AEGIS",
        "kill_switch_active": runtime.risk_engine.is_kill_switch_active,
        "account_mode": runtime.mode_guard.current_mode.value,
        "account_equity_usd": account.equity,
        "open_positions_count": len(open_positions),
        "cent_locked": runtime.mode_guard.is_cent_locked,
        "standard_locked": runtime.mode_guard.is_standard_locked,
        "profile": runtime.risk_profile.model_dump(mode="json"),
        "execution_controls": runtime.execution_engine.control_state.snapshot(),
    }


@router.post("/risk/calculate-size")
def calculate_position_size(
    body: CalculateSizeRequest,
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    sym = body.symbol.strip().upper()
    spec = runtime.market_data_engine.get_symbol_spec(sym)
    account = runtime.get_active_account(db)
    equity = body.equity if body.equity is not None else account.equity
    risk_pct = body.risk_pct if body.risk_pct is not None else runtime.risk_profile.risk_per_trade_pct
    res = runtime.sizing_engine.calculate_size(
        equity=equity,
        spec=spec,
        entry_price=body.entry_price,
        stop_loss=body.stop_loss,
        risk_pct=risk_pct,
        side=body.side,
        hard_limit_pct=runtime.risk_profile.hard_limit_pct,
        broker=runtime.active_broker(),
        free_margin=account.free_margin,
    )
    return res.model_dump(mode="json") if hasattr(res, "model_dump") else dict(res.__dict__)


@router.get("/journal")
def list_journal(
    limit: int = Query(default=100, ge=1, le=500),
    symbol: str | None = Query(default=None),
    strategy_id: str | None = Query(default=None),
    runtime: NexusRuntime = Depends(get_runtime),
) -> list[dict[str, Any]]:
    entries = runtime.journal_engine.list_entries(
        symbol=symbol.upper() if symbol else None,
        strategy_id=strategy_id,
        limit=limit,
    )
    return [e.model_dump(mode="json") for e in entries]


@router.post("/journal")
def create_journal_entry(
    body: JournalCreateRequest,
    actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    entry = runtime.journal_engine.create_entry(
        symbol=body.symbol.upper(),
        account_mode=runtime.mode_guard.current_mode,
        outcome=body.outcome.upper(),  # type: ignore[arg-type]
        summary=body.summary,
        strategy_id=body.strategy_id,
        position_id=body.position_id,
        proposal_id=body.proposal_id,
        side=body.side,
        pnl_usd=body.pnl_usd,
        r_multiple=body.r_multiple,
        lessons_learned=body.lessons_learned,
        tags=body.tags,
        metadata={"created_by": actor},
    )
    return entry.model_dump(mode="json")


@router.get("/analytics/summary")
def get_analytics_summary(
    mode: AccountMode | None = None,
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    target_mode = (mode or runtime.mode_guard.current_mode).value
    deals = db.execute(select(DealModel).where(DealModel.account_mode == target_mode)).scalars().all()
    closed = [d for d in deals if d.entry_type in ("OUT", "INOUT")]
    total = len(closed)
    wins = [d for d in closed if float(d.profit or 0.0) > 0]
    losses = [d for d in closed if float(d.profit or 0.0) < 0]
    net_profit = sum(float(d.profit or 0.0) for d in closed)
    gross_profit = sum(float(d.profit or 0.0) for d in wins)
    gross_loss = abs(sum(float(d.profit or 0.0) for d in losses))
    pf = (gross_profit / gross_loss) if gross_loss > 0 else None
    account = runtime.get_active_account(db)
    return {
        "account_mode": target_mode,
        "balance_usd": account.balance,
        "equity_usd": account.equity,
        "total_trades": total,
        "winning_trades": len(wins),
        "losing_trades": len(losses),
        "win_rate_pct": round((len(wins) / total) * 100.0, 2) if total > 0 else 0.0,
        "net_profit_usd": round(net_profit, 2),
        "gross_profit_usd": round(gross_profit, 2),
        "gross_loss_usd": round(gross_loss, 2),
        "profit_factor": round(pf, 3) if pf is not None else None,
        "data_note": "No live/demo trades executed yet." if total == 0 else "Computed from persisted deals.",
    }


@router.get("/analytics/equity-curve")
def get_analytics_equity_curve(
    mode: AccountMode | None = None,
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> list[dict[str, Any]]:
    target_mode = (mode or runtime.mode_guard.current_mode).value
    rows = db.execute(
        select(EquitySnapshotModel)
        .where(EquitySnapshotModel.account_mode == target_mode)
        .order_by(EquitySnapshotModel.timestamp_utc.asc())
        .limit(500)
    ).scalars().all()
    return [
        {
            "timestamp_utc": r.timestamp_utc.isoformat() if r.timestamp_utc else None,
            "balance": float(r.balance),
            "equity": float(r.equity),
            "drawdown_pct": float(r.drawdown_pct),
            "open_positions": int(r.open_positions),
        }
        for r in rows
    ]


@router.get("/analytics/attribution")
def get_analytics_attribution(
    mode: AccountMode | None = None,
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> list[dict[str, Any]]:
    target_mode = (mode or runtime.mode_guard.current_mode).value
    positions = db.execute(
        select(PositionModel).where(PositionModel.account_mode == target_mode)
    ).scalars().all()
    grouped: dict[str, dict[str, Any]] = {}
    for p in positions:
        key = p.strategy_id or "unassigned"
        bucket = grouped.setdefault(key, {"strategy_id": key, "trades": 0, "net_pnl_usd": 0.0})
        bucket["trades"] += 1
        bucket["net_pnl_usd"] = round(bucket["net_pnl_usd"] + float(p.realized_pnl or 0.0), 2)
    return list(grouped.values())


# --- Bot Controls ---


@router.get("/bot/status")
def get_bot_status(runtime: NexusRuntime = Depends(get_runtime)) -> dict[str, Any]:
    return {
        **runtime.bot_state.to_dict(),
        "execution_controls": runtime.execution_engine.control_state.snapshot(),
        "kill_switch_active": runtime.risk_engine.is_kill_switch_active,
    }


@router.post("/bot/start")
def start_bot(
    actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    if runtime.risk_engine.is_kill_switch_active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot start bot while AEGIS emergency kill switch is active.",
        )
    if runtime.execution_engine.control_state.service_stopped:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot start bot while service emergency stop is active. Reset emergency stop first.",
        )
    runtime.bot_state.status = "RUNNING"
    runtime.bot_state.started_at = utc_now().isoformat()
    runtime.bot_state.updated_at = utc_now().isoformat()
    runtime.bot_state.active_strategy_ids = [
        sid for sid, enabled in runtime.strategy_enabled.items() if enabled
    ]
    runtime.audit.log(actor=actor, action="bot.started", resource_type="bot", resource_id="nexus-bot")
    return runtime.bot_state.to_dict()


@router.post("/bot/pause")
def pause_bot(
    actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    runtime.bot_state.status = "PAUSED"
    runtime.bot_state.updated_at = utc_now().isoformat()
    runtime.execution_engine.pause_new_entries("bot_paused")
    runtime.audit.log(actor=actor, action="bot.paused", resource_type="bot", resource_id="nexus-bot")
    return runtime.bot_state.to_dict()


@router.post("/bot/stop")
def stop_bot(
    actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    runtime.bot_state.status = "STOPPED"
    runtime.bot_state.updated_at = utc_now().isoformat()
    runtime.execution_engine.pause_new_entries("bot_stopped")
    runtime.audit.log(actor=actor, action="bot.stopped", resource_type="bot", resource_id="nexus-bot")
    return runtime.bot_state.to_dict()


# --- Emergency Controls ---


@router.get("/emergency/status")
def get_emergency_status(runtime: NexusRuntime = Depends(get_runtime)) -> dict[str, Any]:
    return {
        "kill_switch_active": runtime.risk_engine.is_kill_switch_active,
        "execution_controls": runtime.execution_engine.control_state.snapshot(),
        "bot_status": runtime.bot_state.status,
        "timestamp_utc": utc_now().isoformat(),
    }


def _pause_entries(reason: str, actor: str, runtime: NexusRuntime) -> dict[str, Any]:
    runtime.execution_engine.pause_new_entries(reason)
    runtime.risk_engine.activate_kill_switch(reason, triggered_by=actor)
    runtime.bot_state.status = "PAUSED"
    runtime.bot_state.updated_at = utc_now().isoformat()
    runtime.audit.log(
        actor=actor,
        action="emergency.pause_entries",
        resource_type="execution_control",
        resource_id="global",
        severity="WARNING",
        details={"reason": reason},
    )
    return get_emergency_status(runtime)


@router.post("/emergency/pause")
def emergency_pause(
    body: EmergencyReasonRequest | None = None,
    actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    return _pause_entries(body.reason if body else "operator_pause", actor, runtime)


@router.post("/emergency/pause-entries")
def emergency_pause_entries(
    body: EmergencyReasonRequest | None = None,
    actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    return _pause_entries(body.reason if body else "operator_pause_entries", actor, runtime)


@router.post("/emergency/stop-strategy")
def emergency_stop_strategy(
    body: StopStrategyRequest,
    actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    runtime.execution_engine.stop_strategy(body.strategy_id, reason=body.reason)
    runtime.strategy_enabled[body.strategy_id] = False
    runtime.audit.log(
        actor=actor,
        action="emergency.stop_strategy",
        resource_type="strategy",
        resource_id=body.strategy_id,
        severity="WARNING",
        details={"reason": body.reason},
    )
    return get_emergency_status(runtime)


@router.post("/emergency/stop-service")
def emergency_stop_service(
    body: EmergencyReasonRequest | None = None,
    actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    reason = body.reason if body else "operator_stop_service"
    runtime.execution_engine.stop_service(reason)
    runtime.risk_engine.activate_kill_switch(reason, triggered_by=actor)
    runtime.bot_state.status = "STOPPED"
    runtime.bot_state.updated_at = utc_now().isoformat()
    runtime.audit.log(
        actor=actor,
        action="emergency.stop_service",
        resource_type="service",
        resource_id="nexus-api",
        severity="CRITICAL",
        details={"reason": reason},
    )
    return get_emergency_status(runtime)


def _close_all(reason: str, actor: str, runtime: NexusRuntime) -> dict[str, Any]:
    broker = runtime.active_broker()
    runtime.risk_engine.activate_kill_switch(reason, triggered_by=actor)
    report = runtime.execution_engine.emergency_close(
        broker,
        authorized_by=actor,
        reason=reason,
        cancel_pending_orders=True,
    )
    runtime.bot_state.status = "STOPPED"
    runtime.bot_state.updated_at = utc_now().isoformat()
    runtime.audit.log(
        actor=actor,
        action="emergency.close_all",
        resource_type="positions",
        resource_id="all_own_magic",
        severity="CRITICAL",
        details={"reason": reason, "closed_count": report.closed_count, "failed_count": report.failed_count},
    )
    return {
        "ok": report.all_closed,
        "authorized_by": report.authorized_by,
        "reason": report.reason,
        "attempted_count": report.attempted_count,
        "closed_count": report.closed_count,
        "failed_count": report.failed_count,
        "foreign_positions_untouched": report.foreign_positions_untouched,
        "cancelled_pending_count": report.cancelled_pending_count,
        "executed_at": report.executed_at.isoformat(),
    }


@router.post("/emergency/close-all")
def emergency_close_all(
    body: EmergencyReasonRequest | None = None,
    actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    return _close_all(body.reason if body else "operator_close_all", actor, runtime)


@router.post("/emergency/flatten")
def emergency_flatten(
    body: FlattenRequest,
    actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    if body.confirmation.strip().upper() not in ("FLATTEN", "CLOSE_ALL", "CONFIRM"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Confirmation string must be 'FLATTEN', 'CLOSE_ALL', or 'CONFIRM'.",
        )
    return _close_all(body.reason, actor, runtime)


def _reset_emergency(reason: str, actor: str, runtime: NexusRuntime) -> dict[str, Any]:
    runtime.execution_engine.reset_emergency_stop(authorized_by=actor, reason=reason)
    runtime.execution_engine.resume_new_entries(authorized_by=actor)
    if runtime.risk_engine.is_kill_switch_active:
        runtime.risk_engine.reset_kill_switch(authorized_by=actor, confirmation_token=actor)
    runtime.audit.log(
        actor=actor,
        action="emergency.reset",
        resource_type="execution_control",
        resource_id="global",
        details={"reason": reason},
    )
    return get_emergency_status(runtime)


@router.post("/emergency/resume")
def emergency_resume(
    body: EmergencyReasonRequest | None = None,
    actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    return _reset_emergency(body.reason if body else "operator_resume", actor, runtime)


@router.post("/emergency/reset")
def emergency_reset(
    body: EmergencyReasonRequest | None = None,
    actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    return _reset_emergency(body.reason if body else "operator_reset", actor, runtime)

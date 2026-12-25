"""Account listing, safe mode switching, DEMO validation, and promotion gates."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus.api.deps import NexusRuntime, account_row_to_dict, get_runtime, require_auth
from nexus.brokers.base import BrokerError, ModeLockedError
from nexus.db.models import AccountModel, DealModel
from nexus.db.repositories import list_accounts
from nexus.db.session import get_db
from nexus.schemas.common import AccountMode, utc_now
from nexus.schemas.trading import AccountInfo

router = APIRouter(prefix="/accounts", tags=["accounts"])


class ModeSwitchRequest(BaseModel):
    mode: AccountMode
    human_approved: bool = False
    human_approval_token: str | None = Field(default=None, max_length=256)
    account_verified: bool = False


@router.get("")
def get_accounts(
    mode: AccountMode | None = None,
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    rows = list_accounts(db, mode=mode.value if mode else None)
    return [account_row_to_dict(row) for row in rows]


@router.get("/promotion-gates")
def get_promotion_gates(
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    demo_deals = db.execute(
        select(DealModel).where(DealModel.account_mode == AccountMode.DEMO.value)
    ).scalars().all()
    actual_demo_trades = len(demo_deals)
    min_demo_trades = 30
    total_pnl = sum(float(d.profit or 0.0) for d in demo_deals)
    expectancy_ok = actual_demo_trades >= min_demo_trades and total_pnl > 0.0
    max_drawdown_ok = actual_demo_trades >= min_demo_trades and total_pnl >= 0.0

    return {
        "active_mode": runtime.mode_guard.current_mode.value,
        "cent_locked": runtime.mode_guard.is_cent_locked,
        "standard_locked": runtime.mode_guard.is_standard_locked,
        "gates": [
            {
                "gate_id": "backtest_to_demo",
                "target_mode": "DEMO",
                "unlocked": True,
                "requirements": [
                    {
                        "name": "mt5_terminal_connected",
                        "passed": runtime.mt5_adapter.check_connection().connected
                        if getattr(runtime.mt5_adapter, "_mt5_module", None) is not None
                        else False,
                        "detail": "Requires Windows host with MetaTrader 5 desktop terminal.",
                    }
                ],
            },
            {
                "gate_id": "demo_to_cent",
                "target_mode": "CENT",
                "unlocked": not runtime.mode_guard.is_cent_locked,
                "min_demo_trades": min_demo_trades,
                "actual_demo_trades": actual_demo_trades,
                "expectancy_ok": expectancy_ok,
                "max_drawdown_ok": max_drawdown_ok,
                "requirements": [
                    {"name": "env_allow_live_cent", "passed": not runtime.mode_guard.is_cent_locked},
                    {"name": "min_demo_trades_30", "passed": actual_demo_trades >= min_demo_trades},
                    {"name": "positive_expectancy", "passed": expectancy_ok},
                    {"name": "verified_cent_contract_spec", "passed": False},
                    {"name": "explicit_human_approval", "passed": False},
                ],
            },
            {
                "gate_id": "cent_to_standard",
                "target_mode": "STANDARD",
                "unlocked": not runtime.mode_guard.is_standard_locked,
                "min_capital_usd": 500.0,
                "requirements": [
                    {"name": "env_allow_live_standard", "passed": not runtime.mode_guard.is_standard_locked},
                    {"name": "min_equity_500_usd", "passed": False},
                    {"name": "verified_real_account", "passed": False},
                    {"name": "explicit_human_approval", "passed": False},
                ],
            },
        ],
    }


@router.get("/{account_id}")
def get_account(account_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    row = db.get(AccountModel, account_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Account not found: {account_id}")
    return account_row_to_dict(row)


@router.post("/mode")
def switch_account_mode(
    body: ModeSwitchRequest,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    target = body.mode
    broker = runtime.sim_broker if target == AccountMode.BACKTEST else runtime.mt5_adapter
    row = db.execute(select(AccountModel).where(AccountModel.mode == target.value).limit(1)).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"No account configured for mode {target.value}")
    acct_info = AccountInfo(**account_row_to_dict(row))

    try:
        new_mode = runtime.mode_guard.switch_mode(
            target,
            broker=broker,
            account_info=acct_info,
            requested_by=actor,
            human_approved=body.human_approved,
            human_approval_token=body.human_approval_token,
            account_verified=body.account_verified,
            promotion_gate=None,
        )
    except ModeLockedError as exc:
        runtime.audit.log(
            actor=actor,
            action="account.mode_switch_blocked",
            resource_type="account_mode",
            resource_id=target.value,
            severity="WARNING",
            outcome="BLOCKED",
            details={"error_code": exc.error_code, "reason": str(exc)},
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except BrokerError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    all_accounts = db.execute(select(AccountModel)).scalars().all()
    for acct in all_accounts:
        acct.is_active = acct.mode == new_mode.value
        acct.updated_at = utc_now()
    db.commit()
    db.refresh(row)

    runtime.bot_state.mode = new_mode
    runtime.atlas.account_mode = new_mode
    runtime.audit.log(
        actor=actor,
        action="account.mode_switched",
        resource_type="account_mode",
        resource_id=new_mode.value,
        details={"account_id": row.account_id},
    )
    return account_row_to_dict(row)


@router.post("/validate-demo")
def validate_demo_account(
    actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    try:
        status_obj = runtime.mt5_adapter.check_connection()
        if not status_obj.connected:
            return {
                "valid": False,
                "mode": "DEMO",
                "connected": False,
                "status": "MT5_NOT_CONNECTED",
                "message": status_obj.message,
                "checked_at": utc_now().isoformat(),
            }
        info = runtime.mt5_adapter.get_account_info()
        runtime.mode_guard.validate_demo(info)
        runtime.audit.log(
            actor=actor,
            action="account.demo_validated",
            resource_type="account",
            resource_id=info.account_id,
            details={"server": info.server, "login_masked": info.login_masked},
        )
        return {
            "valid": True,
            "mode": "DEMO",
            "connected": True,
            "status": "DEMO_VERIFIED",
            "account": info.model_dump(mode="json", exclude={"trade_mode", "margin_mode", "stop_out_level_pct", "company"}),
            "checked_at": utc_now().isoformat(),
        }
    except Exception as exc:
        return {
            "valid": False,
            "mode": "DEMO",
            "connected": False,
            "status": getattr(exc, "error_code", "MT5_UNAVAILABLE"),
            "message": str(exc),
            "checked_at": utc_now().isoformat(),
        }

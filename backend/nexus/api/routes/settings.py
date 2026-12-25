"""Application settings, first-run wizard status, and SQLite backup/restore routes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from nexus.api.deps import NexusRuntime, get_runtime, require_auth
from nexus.db.session import backup_sqlite, init_db, reset_engine, restore_sqlite
from nexus.schemas.common import utc_now
from nexus.security.secrets import redact_dict

router = APIRouter(prefix="/settings", tags=["settings"])


class RestoreRequest(BaseModel):
    backup_path: str


def _safe_backup_dir(runtime: NexusRuntime) -> Path:
    d = runtime.settings.resolved_db_path.parent / "backups"
    d.mkdir(parents=True, exist_ok=True)
    return d.resolve()


@router.get("")
def get_settings_view(runtime: NexusRuntime = Depends(get_runtime)) -> dict[str, Any]:
    return redact_dict(
        {
            "runtime": dict(runtime.runtime_settings),
            "system": runtime.settings.redacted_summary(),
            "llm_configured": runtime.llm_gateway.get_config().api_key_configured,
            "cent_locked": runtime.mode_guard.is_cent_locked,
            "standard_locked": runtime.mode_guard.is_standard_locked,
        }
    )


@router.patch("")
def patch_settings(
    payload: dict[str, Any],
    actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    updated = runtime.save_runtime_settings(payload)
    runtime.audit.log(
        actor=actor,
        action="settings.updated",
        resource_type="settings",
        resource_id="runtime",
        details=redact_dict(payload),
    )
    return redact_dict({"runtime": updated, "system": runtime.settings.redacted_summary()})


@router.put("")
def put_settings(
    payload: dict[str, Any],
    actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    return patch_settings(payload, actor=actor, runtime=runtime)


@router.get("/wizard-status")
def get_wizard_status(runtime: NexusRuntime = Depends(get_runtime)) -> dict[str, Any]:
    llm_cfg = runtime.llm_gateway.get_config()
    datasets = runtime.market_data_engine.list_available_datasets()
    return {
        "wizard_completed": bool(runtime.runtime_settings.get("wizard_completed", False)),
        "steps": {
            "database_ready": runtime.settings.resolved_db_path.exists(),
            "market_data_seeded": len(datasets) > 0,
            "llm_api_key_configured": llm_cfg.api_key_configured,
            "llm_model_selected": bool(llm_cfg.default_model),
            "mt5_credentials_configured": bool(runtime.settings.MT5_LOGIN and runtime.settings.MT5_SERVER),
            "live_modes_locked": runtime.mode_guard.is_cent_locked and runtime.mode_guard.is_standard_locked,
        },
        "active_mode": runtime.mode_guard.current_mode.value,
        "dataset_count": len(datasets),
    }


@router.post("/backup")
def create_backup(
    actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    backup_dir = _safe_backup_dir(runtime)
    stamp = utc_now().strftime("%Y%m%d_%H%M%S")
    target = backup_dir / f"nexus_backup_{stamp}.db"
    try:
        saved = backup_sqlite(target, source_path=runtime.settings.resolved_db_path)
        runtime.audit.log(
            actor=actor,
            action="settings.backup_created",
            resource_type="database",
            resource_id=saved.name,
            details={"size_bytes": saved.stat().st_size},
        )
        return {
            "ok": True,
            "backup_file": saved.name,
            "backup_path": str(saved),
            "size_bytes": saved.stat().st_size,
            "created_at": utc_now().isoformat(),
        }
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from exc


@router.post("/restore")
def restore_backup(
    body: RestoreRequest,
    actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    backup_dir = _safe_backup_dir(runtime)
    candidate = Path(body.backup_path).expanduser().resolve()
    # Restrict restores strictly to files inside the managed backups directory.
    try:
        candidate.relative_to(backup_dir)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Restore path must reside within the backend backups directory.",
        ) from exc
    if not candidate.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Backup file not found.")
    try:
        restored = restore_sqlite(candidate, target_path=runtime.settings.resolved_db_path)
        reset_engine(restored)
        init_db()
        runtime.audit.log(
            actor=actor,
            action="settings.backup_restored",
            resource_type="database",
            resource_id=candidate.name,
        )
        return {"ok": True, "restored_from": candidate.name, "restored_at": utc_now().isoformat()}
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

"""Virtual AI Office (PixiJS) snapshot, layout, character config, replay, and asset manifest routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus.agents.roster import build_default_office_layout
from nexus.api.deps import (
    NexusRuntime,
    get_runtime,
    office_layout_row_to_model,
    require_auth,
)
from nexus.db.models import AssetManifestModel, CharacterConfigurationModel
from nexus.db.repositories import get_active_office_layout, upsert_office_layout
from nexus.db.session import get_db
from nexus.schemas.common import utc_now
from nexus.schemas.office import CharacterConfig, OfficeLayout

router = APIRouter(prefix="/office", tags=["office"])


def _char_row_to_dict(row: CharacterConfigurationModel) -> dict[str, Any]:
    return {
        "agent_id": row.agent_id,
        "display_name": row.display_name,
        "codename": row.codename,
        "division": row.division,
        "sprite_key": row.sprite_key,
        "skin_tone": row.skin_tone,
        "outfit_color": row.outfit_color,
        "hair_color": row.hair_color,
        "accent_color": row.accent_color,
        "idle_animation": row.idle_animation,
        "scale": float(row.scale),
        "home_room_id": row.home_room_id,
        "home_seat_x": float(row.home_seat_x),
        "home_seat_y": float(row.home_seat_y),
        "facing": row.facing,
        "metadata": dict(row.metadata_json or {}),
    }


@router.get("/snapshot")
def get_office_snapshot(runtime: NexusRuntime = Depends(get_runtime)) -> dict[str, Any]:
    runtime.office_events.drain_subscriber()
    return runtime.office_events.get_snapshot().model_dump(mode="json")


@router.get("/layout")
def get_office_layout(db: Session = Depends(get_db)) -> dict[str, Any]:
    row = get_active_office_layout(db)
    if row is None:
        default_layout = build_default_office_layout()
        row = upsert_office_layout(db, default_layout)
    return office_layout_row_to_model(row).model_dump(mode="json")


@router.put("/layout")
def save_office_layout(
    layout: OfficeLayout,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    saved = upsert_office_layout(db, layout)
    runtime.office_events.layout_id = saved.layout_id
    runtime.audit.log(
        actor=actor,
        action="office.layout_saved",
        resource_type="office_layout",
        resource_id=saved.layout_id,
        details={"version": saved.version, "rooms": len(layout.rooms), "furniture": len(layout.furniture)},
    )
    return office_layout_row_to_model(saved).model_dump(mode="json")


@router.post("/layout")
def reset_office_layout(
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    default_layout = build_default_office_layout()
    saved = upsert_office_layout(db, default_layout)
    runtime.office_events.layout_id = saved.layout_id
    runtime.audit.log(
        actor=actor,
        action="office.layout_reset",
        resource_type="office_layout",
        resource_id=saved.layout_id,
    )
    return office_layout_row_to_model(saved).model_dump(mode="json")


@router.get("/characters")
def list_office_characters(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    rows = db.execute(
        select(CharacterConfigurationModel).order_by(CharacterConfigurationModel.agent_id.asc())
    ).scalars().all()
    return [_char_row_to_dict(r) for r in rows]


@router.get("/characters/{agent_id}")
def get_office_character(agent_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    row = db.get(CharacterConfigurationModel, agent_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Character not found: {agent_id}")
    return _char_row_to_dict(row)


def _update_character(
    agent_id: str,
    payload: dict[str, Any],
    actor: str,
    db: Session,
    runtime: NexusRuntime,
) -> dict[str, Any]:
    row = db.get(CharacterConfigurationModel, agent_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Character not found: {agent_id}")
    merged = _char_row_to_dict(row)
    merged.update({k: v for k, v in payload.items() if k in merged and k != "agent_id"})
    validated = CharacterConfig.model_validate(merged)
    row.display_name = validated.display_name
    row.sprite_key = validated.sprite_key
    row.skin_tone = validated.skin_tone
    row.outfit_color = validated.outfit_color
    row.hair_color = validated.hair_color
    row.accent_color = validated.accent_color
    row.idle_animation = validated.idle_animation
    row.scale = validated.scale
    row.home_room_id = validated.home_room_id
    row.home_seat_x = validated.home_seat_x
    row.home_seat_y = validated.home_seat_y
    row.facing = validated.facing
    row.metadata_json = dict(validated.metadata)
    row.updated_at = utc_now()
    db.commit()
    db.refresh(row)
    runtime.audit.log(
        actor=actor,
        action="office.character_updated",
        resource_type="character_config",
        resource_id=agent_id,
    )
    return _char_row_to_dict(row)


@router.put("/characters/{agent_id}")
def put_office_character(
    agent_id: str,
    payload: dict[str, Any],
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    return _update_character(agent_id, payload, actor, db, runtime)


@router.patch("/characters/{agent_id}")
def patch_office_character(
    agent_id: str,
    payload: dict[str, Any],
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    return _update_character(agent_id, payload, actor, db, runtime)


@router.get("/replay")
def get_office_replay(
    from_seq: int = Query(default=0, ge=0),
    since_seq: int | None = Query(default=None, ge=0),
    limit: int = Query(default=200, ge=1, le=2000),
    runtime: NexusRuntime = Depends(get_runtime),
) -> list[dict[str, Any]]:
    runtime.office_events.drain_subscriber()
    seq = since_seq if since_seq is not None else from_seq
    events = runtime.office_events.get_replay_events(since_seq=seq, limit=limit)
    return [ev.model_dump(mode="json") for ev in events]


@router.get("/assets/manifest")
def get_office_assets_manifest(db: Session = Depends(get_db)) -> dict[str, Any]:
    rows = db.execute(select(AssetManifestModel).order_by(AssetManifestModel.asset_key.asc())).scalars().all()
    assets = [
        {
            "asset_key": r.asset_key,
            "category": r.category,
            "file_path": r.file_path,
            "mime_type": r.mime_type,
            "width_px": r.width_px,
            "height_px": r.height_px,
            "checksum_sha256": r.checksum_sha256,
            "metadata": dict(r.metadata_json or {}),
        }
        for r in rows
    ]
    return {"assets": assets, "count": len(assets), "generated_at_utc": utc_now().isoformat()}

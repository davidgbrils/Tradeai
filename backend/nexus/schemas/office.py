"""Virtual AI Office (PixiJS) layout, character, snapshot, and replay schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from nexus.schemas.common import AgentState, Division, NexusSchema, utc_now


class CharacterConfig(NexusSchema):
    agent_id: str
    display_name: str
    codename: str
    division: Division
    sprite_key: str
    skin_tone: str = "#d9b38c"
    outfit_color: str = "#14b8a6"
    hair_color: str = "#1f2937"
    accent_color: str = "#3b82f6"
    idle_animation: str = "idle_breathe"
    scale: float = Field(default=1.0, gt=0.2, le=4.0)
    home_room_id: str
    home_seat_x: float
    home_seat_y: float
    facing: Literal["N", "S", "E", "W"] = "S"
    metadata: dict[str, Any] = Field(default_factory=dict)


class OfficeRoom(NexusSchema):
    room_id: str
    name: str
    division: Division | None = None
    x: float
    y: float
    width: float = Field(gt=0.0)
    height: float = Field(gt=0.0)
    floor_style: str = "slate_wood"
    wall_color: str = "#1b2638"
    accent_color: str = "#14b8a6"
    label_position: Literal["TOP", "CENTER", "BOTTOM"] = "TOP"


class OfficeFurniture(NexusSchema):
    furniture_id: str
    room_id: str
    furniture_type: str
    x: float
    y: float
    width: float = Field(gt=0.0)
    height: float = Field(gt=0.0)
    rotation: float = 0.0
    z_index: int = 0
    metadata: dict[str, Any] = Field(default_factory=dict)


class OfficeLayout(NexusSchema):
    layout_id: str = "nexus_hq_v1"
    name: str = "NEXUS Quant HQ"
    version: int = Field(default=1, ge=1)
    canvas_width: int = Field(default=1920, gt=0)
    canvas_height: int = Field(default=1080, gt=0)
    tile_size: int = Field(default=32, gt=0)
    theme: str = "dark_executive"
    rooms: list[OfficeRoom] = Field(default_factory=list)
    furniture: list[OfficeFurniture] = Field(default_factory=list)
    waypoints: dict[str, list[float]] = Field(default_factory=dict)
    is_active: bool = True
    updated_at: datetime = Field(default_factory=utc_now)


class OfficeAgentStatus(NexusSchema):
    agent_id: str
    state: AgentState
    room_id: str
    x: float
    y: float
    target_room_id: str | None = None
    target_x: float | None = None
    target_y: float | None = None
    current_task_id: str | None = None
    status_text: str = ""
    speech_bubble: str | None = None
    last_event_seq: int = 0
    updated_at: datetime = Field(default_factory=utc_now)


class OfficeSnapshot(NexusSchema):
    layout_id: str
    last_sequence: int = Field(default=0, ge=0)
    connection_state: Literal["CONNECTED", "CONNECTING", "DISCONNECTED"] = "CONNECTED"
    agents: list[OfficeAgentStatus] = Field(default_factory=list)
    active_meetings: list[dict[str, Any]] = Field(default_factory=list)
    generated_at: datetime = Field(default_factory=utc_now)


class OfficeReplayEvent(NexusSchema):
    replay_id: str
    sequence_number: int = Field(ge=0)
    event_id: str
    event_type: str
    agent_id: str | None = None
    room_id: str | None = None
    target_room_id: str | None = None
    state: AgentState | None = None
    message: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)
    timestamp_utc: datetime = Field(default_factory=utc_now)

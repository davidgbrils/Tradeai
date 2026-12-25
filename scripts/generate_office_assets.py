#!/usr/bin/env python3
"""Deterministic procedural pixel-art asset generator for the NEXUS Virtual Office HQ.

Generates 100% original, MIT-compatible NEXUS pixel-art assets (zero external downloads,
zero third-party sprite copies) using Pillow and a fixed seed (``seed=2026``).

Outputs under ``frontend/public/office-assets/``:
  - ``characters/{agent_id}.png``  (128x720 atlas, 4 cols x 15 rows, 32x48 cells)
  - ``characters/{agent_id}.json`` (PixiJS-compatible spritesheet metadata + traits)
  - ``avatars/{agent_id}.png``     (48x48 nearest-neighbor framed bust portrait)
  - ``tiles/*.png``                (14 seamless 32x32 architectural floor/wall tiles)
  - ``furniture/*.png``            (15 crisp 2.5D furniture & prop sprites)
  - ``tilemap.json``               (40x28 11-room HQ floorplan, walkable matrix, desks, seats)
  - ``manifest.json``              (asset registry, dimensions, counts, generator metadata)
  - ``credits.json``               (original procedural license & provenance declaration)

Usage:
  backend/.venv/bin/python scripts/generate_office_assets.py
  backend/.venv/bin/python scripts/generate_office_assets.py --preview-dir /tmp/nexus_preview
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from nexus.agents.roster import AGENT_ROSTER, RosterEntry  # noqa: E402
from nexus.schemas.common import Division  # noqa: E402

GENERATOR_NAME = "nexus-procedural-pixel-studio"
GENERATOR_VERSION = "1.0.0"
DEFAULT_SEED = 2026
GENERATED_TIMESTAMP_UTC = "2026-12-25T00:00:00Z"  # Deterministic fixed timestamp

CELL_W = 32
CELL_H = 48
ATLAS_COLS = 4
TILE_SIZE = 32
GRID_W = 40
GRID_H = 28
AVATAR_SIZE = 48

# 15 canonical Virtual Office animation states: (state_name, frame_count, fps, loop)
ANIMATION_SPECS: tuple[tuple[str, int, int, bool], ...] = (
    ("idle", 4, 3, True),
    ("walk_up", 4, 8, True),
    ("walk_down", 4, 8, True),
    ("walk_left", 4, 8, True),
    ("walk_right", 4, 8, True),
    ("sit", 2, 2, True),
    ("typing", 4, 8, True),
    ("reading", 3, 3, True),
    ("thinking", 3, 3, True),
    ("analyzing_chart", 4, 5, True),
    ("communicating", 4, 6, True),
    ("meeting", 3, 4, True),
    ("alert", 2, 5, True),
    ("error", 2, 6, True),
    ("completed", 3, 5, False),
)
ATLAS_ROWS = len(ANIMATION_SPECS)
ATLAS_W = CELL_W * ATLAS_COLS  # 128
ATLAS_H = CELL_H * ATLAS_ROWS  # 720

# Strict NEXUS Quant HQ Visual Palette (dark navy, charcoal, slate, teal, muted blue, warm wood)
# NOTE: Deliberately avoids purple-on-dark and neon overload.
PALETTE = {
    "void": "#0b111c",
    "outline": "#090e17",
    "charcoal": "#111827",
    "charcoal_hi": "#1a2436",
    "slate_deep": "#172133",
    "slate": "#1f2c42",
    "slate_mid": "#293954",
    "slate_hi": "#394d6e",
    "slate_edge": "#4c6285",
    "metal_dark": "#334155",
    "metal": "#64748b",
    "metal_hi": "#94a3b8",
    "glass_dark": "#163044",
    "glass_mid": "#23516e",
    "glass_hi": "#5ca4c4",
    "teal_deep": "#0f5b56",
    "teal": "#14b8a6",
    "teal_hi": "#2dd4bf",
    "blue_deep": "#1e3a5f",
    "blue": "#3b82f6",
    "blue_hi": "#60a5fa",
    "sky": "#38bdf8",
    "amber_deep": "#78440a",
    "amber": "#f59e0b",
    "amber_hi": "#fbbf24",
    "warm_light": "#fde68a",
    "emerald_deep": "#065f46",
    "emerald": "#10b981",
    "emerald_hi": "#34d399",
    "red_deep": "#7f1d1d",
    "red": "#dc2626",
    "red_hi": "#f87171",
    "coral": "#e07a5f",
    "wood_dark": "#452d1a",
    "wood_shadow": "#614128",
    "wood": "#8b6240",
    "wood_hi": "#a97c54",
    "wood_spec": "#c49a74",
    "plant_dark": "#0f3d23",
    "plant_mid": "#1b6b3a",
    "plant_hi": "#339458",
    "plant_tip": "#52b374",
    "white_soft": "#dbe4f0",
    "white_dim": "#b3c0d1",
    "white_shadow": "#7e8fa6",
}


def rgba(hex_color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    h = hex_color.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), alpha)


def shade(hex_color: str, factor: float, alpha: int = 255) -> tuple[int, int, int, int]:
    r, g, b, _ = rgba(hex_color)
    return (
        max(0, min(255, int(round(r * factor)))),
        max(0, min(255, int(round(g * factor)))),
        max(0, min(255, int(round(b * factor)))),
        alpha,
    )


def mix(hex_a: str, hex_b: str, t: float, alpha: int = 255) -> tuple[int, int, int, int]:
    ra, ga, ba, _ = rgba(hex_a)
    rb, gb, bb, _ = rgba(hex_b)
    return (
        int(round(ra + (rb - ra) * t)),
        int(round(ga + (gb - ga) * t)),
        int(round(ba + (bb - ba) * t)),
        alpha,
    )


def hex_from_rgb(rgb: tuple[int, int, int, int] | tuple[int, int, int]) -> str:
    return f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}"


def stable_rng(seed: int, key: str) -> random.Random:
    digest = hashlib.sha256(f"{seed}:{key}".encode("utf-8")).digest()
    return random.Random(int.from_bytes(digest[:8], "big"))


def px_rect(
    draw: ImageDraw.ImageDraw,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    fill: tuple[int, int, int, int],
    outline: tuple[int, int, int, int] | None = None,
) -> None:
    if x1 < x0 or y1 < y0:
        return
    draw.rectangle([x0, y0, x1, y1], fill=fill, outline=outline)


# ---------------------------------------------------------------------------
# Division Visual Identity (strict no-purple-on-dark remap)
# ---------------------------------------------------------------------------
DIVISION_STYLE: dict[Division, dict[str, Any]] = {
    Division.COMMAND: {
        "accent": "#38bdf8",
        "accent_deep": "#0369a1",
        "garment_base": "#172336",
        "garment_alt": "#1e2e46",
        "pants": "#111827",
        "label": "Command",
    },
    Division.MARKET_INTELLIGENCE: {
        "accent": "#14b8a6",
        "accent_deep": "#0f766e",
        "garment_base": "#162c34",
        "garment_alt": "#1c3842",
        "pants": "#141d29",
        "label": "Market Intelligence",
    },
    Division.STRATEGY_QUANT: {
        "accent": "#3b82f6",
        "accent_deep": "#1d4ed8",
        "garment_base": "#19263c",
        "garment_alt": "#223452",
        "pants": "#121a28",
        "label": "Strategy & Quant",
    },
    Division.RISK_MANAGEMENT: {
        "accent": "#f59e0b",
        "accent_deep": "#b45309",
        "garment_base": "#2b241c",
        "garment_alt": "#382f24",
        "pants": "#17171c",
        "label": "Risk Management",
    },
    Division.EXECUTION_MONITORING: {
        "accent": "#10b981",
        "accent_deep": "#047857",
        "garment_base": "#122b26",
        "garment_alt": "#183832",
        "pants": "#121c1d",
        "label": "Execution & Monitoring",
    },
    Division.EVALUATION_QA: {
        "accent": "#e07a5f",
        "accent_deep": "#9f4631",
        "garment_base": "#2b2024",
        "garment_alt": "#38292f",
        "pants": "#161822",
        "label": "QA & Evaluation",
    },
}

SKIN_TONES: tuple[tuple[str, str], ...] = (
    ("porcelain", "#f2d2be"),
    ("warm_ivory", "#e8be9e"),
    ("light_olive", "#d6a77e"),
    ("golden_tan", "#c48d63"),
    ("warm_brown", "#9f6944"),
    ("deep_espresso", "#73472d"),
)

HAIR_COLORS: tuple[tuple[str, str], ...] = (
    ("obsidian", "#141821"),
    ("espresso", "#2b1d16"),
    ("chestnut", "#4a2c1d"),
    ("auburn", "#6b3222"),
    ("ash_brown", "#59483b"),
    ("dark_blonde", "#8c6d46"),
    ("silver_slate", "#8592a4"),
    ("steel_grey", "#4b5563"),
)

HAIRSTYLES: tuple[str, ...] = (
    "executive_part",
    "short_crop",
    "textured_fade",
    "swept_bangs",
    "bob_cut",
    "ponytail",
    "wavy_medium",
    "slick_back",
    "curly_crown",
    "bun_updo",
)

BODY_TYPES: tuple[str, ...] = ("standard", "broad", "slim", "tall")


@dataclass(frozen=True)
class CharacterProfile:
    agent_id: str
    codename: str
    name: str
    division: str
    role: str
    is_critical: bool
    uses_llm: bool
    body_type: str
    skin_tone_name: str
    skin_tone: str
    hairstyle: str
    hair_color_name: str
    hair_color: str
    clothing: str
    garment_color: str
    accent_color: str
    roster_accent_color: str
    pants_color: str
    accessories: tuple[str, ...]
    office_room_id: str
    backend_default_room: str
    desk_id: str
    facing: str


# Intentional role-authentic overrides so iconic agents are instantly recognizable
_CURATED_PROFILES: dict[str, dict[str, Any]] = {
    "M00_ATLAS": {
        "body_type": "tall",
        "hairstyle": "executive_part",
        "hair_color": ("silver_slate", "#8592a4"),
        "clothing": "blazer",
        "accent": "#38bdf8",
        "garment": "#0f192b",
        "accessories": ("badge", "headset", "tablet"),
    },
    "B08_NEURON": {
        "body_type": "slim",
        "hairstyle": "wavy_medium",
        "clothing": "lab_coat",
        "accent": "#0ea5e9",
        "garment": "#c8d4e3",
        "accessories": ("glasses", "tablet"),
    },
    "B05_NOVA": {
        "clothing": "lab_coat",
        "garment": "#c2cfde",
        "accessories": ("glasses",),
    },
    "B09_FUSION": {
        "body_type": "standard",
        "clothing": "lab_coat",
        "accent": "#2563eb",
        "garment": "#cbd5e1",
        "accessories": ("glasses", "tablet", "badge"),
    },
    "C01_AEGIS": {
        "body_type": "broad",
        "hairstyle": "slick_back",
        "clothing": "blazer",
        "accent": "#f59e0b",
        "garment": "#3b2c1a",
        "accessories": ("badge", "glasses"),
    },
    "D01_STRIKE": {
        "body_type": "standard",
        "hairstyle": "textured_fade",
        "clothing": "hoodie",
        "accent": "#10b981",
        "garment": "#0e2f27",
        "accessories": ("headset", "badge"),
    },
    "D02_RADAR": {
        "body_type": "slim",
        "hairstyle": "ponytail",
        "clothing": "hoodie",
        "accent": "#34d399",
        "garment": "#10332b",
        "accessories": ("headset", "badge", "glasses"),
    },
    "E04_ARGUS": {
        "body_type": "tall",
        "hairstyle": "bob_cut",
        "clothing": "blazer",
        "accent": "#fb7185",
        "garment": "#3d1d26",
        "accessories": ("glasses", "badge", "clipboard"),
    },
}

_DIVISION_CLOTHING_CYCLE: dict[Division, tuple[str, ...]] = {
    Division.COMMAND: ("blazer",),
    Division.MARKET_INTELLIGENCE: ("shirt", "vest", "shirt", "blazer"),
    Division.STRATEGY_QUANT: ("hoodie", "hoodie", "shirt", "vest"),
    Division.RISK_MANAGEMENT: ("vest", "blazer", "vest", "shirt"),
    Division.EXECUTION_MONITORING: ("hoodie", "shirt", "vest"),
    Division.EVALUATION_QA: ("shirt", "hoodie", "vest", "blazer"),
}


def build_character_profiles(seed: int) -> list[CharacterProfile]:
    profiles: list[CharacterProfile] = []
    for idx, entry in enumerate(AGENT_ROSTER):
        rng = stable_rng(seed, f"char:{entry.agent_id}")
        div_style = DIVISION_STYLE[entry.division]
        curated = _CURATED_PROFILES.get(entry.agent_id, {})

        body_type = curated.get("body_type", BODY_TYPES[(idx + rng.randrange(4)) % len(BODY_TYPES)])
        skin_name, skin_hex = SKIN_TONES[(idx * 2 + rng.randrange(len(SKIN_TONES))) % len(SKIN_TONES)]
        hair_name, hair_hex = curated.get(
            "hair_color",
            HAIR_COLORS[(idx * 3 + rng.randrange(len(HAIR_COLORS))) % len(HAIR_COLORS)],
        )
        hairstyle = curated.get("hairstyle", HAIRSTYLES[(idx + rng.randrange(len(HAIRSTYLES))) % len(HAIRSTYLES)])
        clothing_pool = _DIVISION_CLOTHING_CYCLE[entry.division]
        clothing = curated.get("clothing", clothing_pool[idx % len(clothing_pool)])

        accent_hex = curated.get("accent", div_style["accent"])
        if "garment" in curated:
            garment_hex = curated["garment"]
        elif clothing == "lab_coat":
            garment_hex = "#cbd5e1"
        else:
            garment_hex = div_style["garment_base"] if idx % 2 == 0 else div_style["garment_alt"]

        if "accessories" in curated:
            accessories = tuple(curated["accessories"])
        else:
            acc: list[str] = []
            if entry.is_critical or rng.random() < 0.35:
                acc.append("badge")
            if entry.division in (Division.MARKET_INTELLIGENCE, Division.EXECUTION_MONITORING) and rng.random() < 0.5:
                acc.append("headset")
            if rng.random() < 0.45:
                acc.append("glasses")
            if entry.agent_id in ("C03_ANCHOR", "C05_MARGIN", "E03_SCRIBE", "A07_SENTINEL"):
                acc.append("clipboard")
            elif entry.agent_id in ("A03_VECTOR", "E02_METRIC", "A04_MACRO", "B01_GHOST"):
                acc.append("tablet")
            elif rng.random() < 0.3:
                acc.append(rng.choice(["clipboard", "tablet"]))
            if not acc:
                acc.append("badge")
            accessories = tuple(dict.fromkeys(acc))

        office_room_id = _map_agent_to_office_room(entry)
        profiles.append(
            CharacterProfile(
                agent_id=entry.agent_id,
                codename=entry.codename,
                name=entry.name,
                division=entry.division.value,
                role=entry.role,
                is_critical=entry.is_critical,
                uses_llm=entry.uses_llm,
                body_type=body_type,
                skin_tone_name=skin_name,
                skin_tone=skin_hex,
                hairstyle=hairstyle,
                hair_color_name=hair_name,
                hair_color=hair_hex,
                clothing=clothing,
                garment_color=garment_hex,
                accent_color=accent_hex,
                roster_accent_color=entry.accent_color,
                pants_color=div_style["pants"],
                accessories=accessories,
                office_room_id=office_room_id,
                backend_default_room=entry.default_room,
                desk_id=entry.desk_id,
                facing=entry.facing,
            )
        )
    return profiles


def _map_agent_to_office_room(entry: RosterEntry) -> str:
    if entry.agent_id == "M00_ATLAS":
        return "master_command"
    if entry.agent_id == "B08_NEURON":
        return "ml_lab"
    mapping = {
        "command_room": "master_command",
        "market_intel_room": "market_intel",
        "strategy_quant_room": "strategy_quant",
        "risk_room": "risk_management",
        "execution_room": "execution_desk",
        "eval_qa_room": "qa_evaluation",
    }
    return mapping.get(entry.default_room, "strategy_quant")


# ---------------------------------------------------------------------------
# Modular Character Sprite Renderer (32x48 cell, selective dark outlines)
# ---------------------------------------------------------------------------
def _apply_outline(img: Image.Image, outline_color: tuple[int, int, int, int]) -> Image.Image:
    w, h = img.size
    src = img.load()
    out = img.copy()
    dst = out.load()
    for y in range(h):
        for x in range(w):
            if src[x, y][3] == 0:
                has_opaque = False
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nx, ny = x + dx, y + dy
                    if 0 <= nx < w and 0 <= ny < h and src[nx, ny][3] > 200:
                        has_opaque = True
                        break
                if has_opaque:
                    dst[x, y] = outline_color
    return out


def _draw_hair_back(
    draw: ImageDraw.ImageDraw,
    style: str,
    hx: int,
    hy: int,
    hair_dark: tuple[int, int, int, int],
    hair_base: tuple[int, int, int, int],
    view: str,
) -> None:
    if style in ("bob_cut", "wavy_medium"):
        px_rect(draw, hx - 1, hy + 4, hx + 12, hy + 13, hair_dark)
        px_rect(draw, hx, hy + 5, hx + 11, hy + 11, hair_base)
    elif style == "ponytail":
        if view == "left":
            px_rect(draw, hx + 10, hy + 4, hx + 14, hy + 11, hair_dark)
            px_rect(draw, hx + 11, hy + 5, hx + 13, hy + 10, hair_base)
        elif view == "right":
            px_rect(draw, hx - 3, hy + 4, hx + 1, hy + 11, hair_dark)
            px_rect(draw, hx - 2, hy + 5, hx, hy + 10, hair_base)
        elif view == "up":
            px_rect(draw, hx + 4, hy + 5, hx + 7, hy + 12, hair_dark)
            px_rect(draw, hx + 5, hy + 6, hx + 6, hy + 11, hair_base)
        else:
            px_rect(draw, hx + 10, hy + 6, hx + 12, hy + 10, hair_dark)
    elif style == "bun_updo":
        bx = hx + 4 if view in ("front", "up") else (hx + 9 if view == "left" else hx - 1)
        px_rect(draw, bx, hy - 2, bx + 3, hy + 1, hair_dark)
        px_rect(draw, bx + 1, hy - 2, bx + 2, hy, hair_base)


def _draw_hair_top(
    draw: ImageDraw.ImageDraw,
    style: str,
    hx: int,
    hy: int,
    hair_base: tuple[int, int, int, int],
    hair_hi: tuple[int, int, int, int],
    hair_dark: tuple[int, int, int, int],
    view: str,
) -> None:
    if view == "up":
        px_rect(draw, hx, hy, hx + 11, hy + 9, hair_base)
        px_rect(draw, hx + 1, hy - 1, hx + 10, hy + 1, hair_hi)
        px_rect(draw, hx, hy + 7, hx + 11, hy + 10, hair_dark)
        if style == "textured_fade":
            px_rect(draw, hx + 1, hy + 6, hx + 10, hy + 9, hair_dark)
        return

    # Base crown
    px_rect(draw, hx, hy, hx + 11, hy + 3, hair_base)
    px_rect(draw, hx + 1, hy - 1, hx + 10, hy, hair_base)
    px_rect(draw, hx + 2, hy, hx + 7, hy + 1, hair_hi)

    if view == "front":
        if style == "executive_part":
            px_rect(draw, hx, hy + 3, hx + 2, hy + 6, hair_dark)
            px_rect(draw, hx + 10, hy + 3, hx + 11, hy + 5, hair_dark)
            px_rect(draw, hx + 2, hy + 2, hx + 6, hy + 3, hair_hi)
            px_rect(draw, hx + 7, hy + 2, hx + 7, hy + 2, hair_dark)
        elif style == "short_crop":
            px_rect(draw, hx, hy + 2, hx + 1, hy + 5, hair_dark)
            px_rect(draw, hx + 10, hy + 2, hx + 11, hy + 5, hair_dark)
        elif style == "textured_fade":
            px_rect(draw, hx + 1, hy - 2, hx + 10, hy, hair_base)
            px_rect(draw, hx + 2, hy - 2, hx + 6, hy - 1, hair_hi)
            px_rect(draw, hx, hy + 3, hx + 1, hy + 5, hair_dark)
            px_rect(draw, hx + 10, hy + 3, hx + 11, hy + 5, hair_dark)
        elif style == "swept_bangs":
            px_rect(draw, hx, hy + 2, hx + 6, hy + 4, hair_base)
            px_rect(draw, hx + 1, hy + 2, hx + 5, hy + 3, hair_hi)
            px_rect(draw, hx + 9, hy + 2, hx + 11, hy + 6, hair_dark)
        elif style == "bob_cut":
            px_rect(draw, hx - 1, hy + 2, hx + 1, hy + 10, hair_base)
            px_rect(draw, hx + 10, hy + 2, hx + 12, hy + 10, hair_base)
            px_rect(draw, hx, hy + 2, hx + 11, hy + 3, hair_dark)
        elif style == "ponytail":
            px_rect(draw, hx, hy + 2, hx + 1, hy + 6, hair_dark)
            px_rect(draw, hx + 10, hy + 2, hx + 11, hy + 6, hair_dark)
            px_rect(draw, hx + 3, hy + 1, hx + 8, hy + 2, hair_hi)
        elif style == "wavy_medium":
            px_rect(draw, hx - 1, hy + 1, hx + 1, hy + 9, hair_dark)
            px_rect(draw, hx + 10, hy + 1, hx + 12, hy + 9, hair_dark)
            px_rect(draw, hx + 2, hy + 2, hx + 9, hy + 3, hair_base)
        elif style == "slick_back":
            px_rect(draw, hx + 1, hy - 1, hx + 10, hy + 2, hair_hi)
            px_rect(draw, hx, hy + 2, hx + 1, hy + 4, hair_dark)
            px_rect(draw, hx + 10, hy + 2, hx + 11, hy + 4, hair_dark)
        elif style == "curly_crown":
            for cx in (hx, hx + 3, hx + 6, hx + 9):
                px_rect(draw, cx, hy - 2, cx + 2, hy + 1, hair_base)
            px_rect(draw, hx + 2, hy - 2, hx + 5, hy - 1, hair_hi)
            px_rect(draw, hx, hy + 2, hx + 1, hy + 5, hair_dark)
            px_rect(draw, hx + 10, hy + 2, hx + 11, hy + 5, hair_dark)
        elif style == "bun_updo":
            px_rect(draw, hx + 3, hy - 3, hx + 8, hy - 1, hair_base)
            px_rect(draw, hx + 4, hy - 3, hx + 6, hy - 2, hair_hi)
            px_rect(draw, hx, hy + 2, hx + 1, hy + 5, hair_dark)
            px_rect(draw, hx + 10, hy + 2, hx + 11, hy + 5, hair_dark)
    else:
        # Left / Right profile cap
        if view == "left":
            px_rect(draw, hx + 7, hy + 2, hx + 11, hy + 8, hair_dark)
            px_rect(draw, hx + 6, hy + 1, hx + 10, hy + 5, hair_base)
            px_rect(draw, hx, hy + 2, hx + 3, hy + 3, hair_base)
        else:
            px_rect(draw, hx, hy + 2, hx + 4, hy + 8, hair_dark)
            px_rect(draw, hx + 1, hy + 1, hx + 5, hy + 5, hair_base)
            px_rect(draw, hx + 8, hy + 2, hx + 11, hy + 3, hair_base)
        if style == "curly_crown":
            px_rect(draw, hx + 2, hy - 2, hx + 9, hy, hair_base)


def render_character_frame(
    profile: CharacterProfile,
    anim: str,
    frame_idx: int,
) -> Image.Image:
    canvas = Image.new("RGBA", (CELL_W, CELL_H), (0, 0, 0, 0))
    body_layer = Image.new("RGBA", (CELL_W, CELL_H), (0, 0, 0, 0))
    fx_layer = Image.new("RGBA", (CELL_W, CELL_H), (0, 0, 0, 0))
    d = ImageDraw.Draw(body_layer)
    fxd = ImageDraw.Draw(fx_layer)

    skin = rgba(profile.skin_tone)
    skin_shadow = shade(profile.skin_tone, 0.80)
    skin_hi = shade(profile.skin_tone, 1.09)
    hair = rgba(profile.hair_color)
    hair_dark = shade(profile.hair_color, 0.65)
    hair_hi = shade(profile.hair_color, 1.25)
    garment = rgba(profile.garment_color)
    garment_dark = shade(profile.garment_color, 0.72)
    garment_hi = shade(profile.garment_color, 1.22)
    accent = rgba(profile.accent_color)
    accent_dark = shade(profile.accent_color, 0.70)
    pants = rgba(profile.pants_color)
    pants_dark = shade(profile.pants_color, 0.70)
    shoe = rgba("#0d121d")
    shoe_hi = rgba("#263248")
    shirt_light = rgba("#d7e0eb")
    shirt_shadow = rgba("#a5b4c7")

    # Body dimensions
    torso_w = 12
    height_shift = 0
    if profile.body_type == "broad":
        torso_w = 14
    elif profile.body_type == "slim":
        torso_w = 10
    elif profile.body_type == "tall":
        height_shift = -1

    cx = 16
    view = "front"
    if anim == "walk_up":
        view = "up"
    elif anim == "walk_left":
        view = "left"
    elif anim == "walk_right":
        view = "right"

    # Animation offsets (distinct pose & limb motion per animation)
    bob_y = 0
    left_leg_y = 0
    right_leg_y = 0
    left_leg_x = 0
    right_leg_x = 0
    left_arm_dy = 0
    right_arm_dy = 0
    left_arm_raise = False
    right_arm_raise = False
    seated = anim in ("sit", "typing", "meeting")
    blink = False
    head_dx = 0
    head_dy = 0

    if anim == "idle":
        bob_y = 1 if frame_idx in (1, 2) else 0
        blink = frame_idx == 3
        left_arm_dy = 1 if frame_idx == 2 else 0
        right_arm_dy = 1 if frame_idx == 1 else 0
    elif anim in ("walk_up", "walk_down"):
        cycle = [
            (-1, -2, 2, -2, 2),
            (0, 0, 0, 0, 0),
            (-1, 2, -2, 2, -2),
            (0, 0, 0, 0, 0),
        ][frame_idx % 4]
        bob_y, left_leg_y, right_leg_y, left_arm_dy, right_arm_dy = cycle
    elif anim == "walk_left":
        cycle = [(-1, -2, 2), (0, 0, 0), (-1, 2, -2), (0, 0, 0)][frame_idx % 4]
        bob_y, left_leg_x, right_leg_x = cycle
        left_arm_dy = -left_leg_x // 2
        right_arm_dy = -right_leg_x // 2
    elif anim == "walk_right":
        cycle = [(-1, 2, -2), (0, 0, 0), (-1, -2, 2), (0, 0, 0)][frame_idx % 4]
        bob_y, left_leg_x, right_leg_x = cycle
        left_arm_dy = left_leg_x // 2
        right_arm_dy = right_leg_x // 2
    elif anim == "sit":
        bob_y = 3 + (1 if frame_idx == 1 else 0)
        blink = frame_idx == 1
    elif anim == "typing":
        bob_y = 3
        head_dy = 1 if frame_idx % 2 == 0 else 0
        left_arm_dy = -2 if frame_idx in (0, 2) else 0
        right_arm_dy = -2 if frame_idx in (1, 3) else 0
    elif anim == "reading":
        bob_y = 1 if frame_idx == 1 else 0
        head_dx = [-1, 0, 1][frame_idx % 3]
        head_dy = 1
        right_arm_raise = True
    elif anim == "thinking":
        bob_y = 0 if frame_idx != 1 else -1
        head_dx = 1 if frame_idx == 2 else 0
        right_arm_raise = True
    elif anim == "analyzing_chart":
        bob_y = 0 if frame_idx % 2 == 0 else -1
        left_arm_raise = True
        right_arm_dy = -1 if frame_idx in (1, 3) else 0
    elif anim == "communicating":
        bob_y = 0 if frame_idx % 2 == 0 else -1
        right_arm_raise = frame_idx in (0, 2)
        left_arm_dy = -2 if frame_idx == 1 else 0
    elif anim == "meeting":
        bob_y = 3
        head_dy = 1 if frame_idx == 1 else 0
        left_arm_dy = -1 if frame_idx == 2 else 0
    elif anim == "alert":
        bob_y = -2 if frame_idx == 0 else 0
        left_arm_raise = True
        right_arm_raise = True
    elif anim == "error":
        bob_y = 1 if frame_idx == 1 else 0
        head_dx = -1 if frame_idx == 0 else 1
        left_arm_dy = -2
        right_arm_dy = -2
    elif anim == "completed":
        bob_y = -2 if frame_idx == 1 else (-1 if frame_idx == 2 else 0)
        right_arm_raise = True

    # Seated chair back subtle silhouette behind character
    if seated:
        px_rect(d, cx - 8, 22 + bob_y, cx + 8, 36, rgba("#1e293b"))
        px_rect(d, cx - 7, 23 + bob_y, cx + 7, 26 + bob_y, rgba("#334155"))

    torso_top = 22 + height_shift + bob_y
    torso_bot = torso_top + (10 if not seated else 9)
    hx = cx - 6 + head_dx
    hy = torso_top - 14 + head_dy

    tx0 = cx - torso_w // 2
    tx1 = tx0 + torso_w - 1

    # Ground drop shadow directly onto final canvas (un-outlined)
    sh_d = ImageDraw.Draw(canvas)
    shadow_w = 10 if not seated else 11
    sh_d.ellipse([cx - shadow_w, 41, cx + shadow_w, 45], fill=(5, 9, 16, 130))

    # --- Legs & Shoes ---
    if not seated:
        if view in ("front", "up"):
            # Left leg
            px_rect(d, cx - 4, torso_bot + 1, cx - 1, 39 + left_leg_y, pants)
            px_rect(d, cx - 4, torso_bot + 1, cx - 3, 39 + left_leg_y, pants_dark)
            px_rect(d, cx - 5, 40 + left_leg_y, cx - 1, 42 + left_leg_y, shoe)
            px_rect(d, cx - 4, 40 + left_leg_y, cx - 2, 40 + left_leg_y, shoe_hi)
            # Right leg
            px_rect(d, cx + 1, torso_bot + 1, cx + 4, 39 + right_leg_y, pants)
            px_rect(d, cx + 3, torso_bot + 1, cx + 4, 39 + right_leg_y, pants_dark)
            px_rect(d, cx + 1, 40 + right_leg_y, cx + 5, 42 + right_leg_y, shoe)
            px_rect(d, cx + 2, 40 + right_leg_y, cx + 4, 40 + right_leg_y, shoe_hi)
        else:
            # Side profile stride
            px_rect(d, cx - 2 + left_leg_x, torso_bot + 1, cx + 1 + left_leg_x, 39, pants_dark)
            px_rect(d, cx - 3 + left_leg_x, 40, cx + 2 + left_leg_x, 42, shoe)
            px_rect(d, cx - 1 + right_leg_x, torso_bot + 1, cx + 2 + right_leg_x, 39, pants)
            px_rect(d, cx - 2 + right_leg_x, 40, cx + 3 + right_leg_x, 42, shoe)
    else:
        # Bent seated knees
        px_rect(d, cx - 5, torso_bot + 1, cx + 5, torso_bot + 4, pants)
        px_rect(d, cx - 5, torso_bot + 4, cx - 2, 41, pants_dark)
        px_rect(d, cx + 2, torso_bot + 4, cx + 5, 41, pants_dark)
        px_rect(d, cx - 5, 40, cx - 1, 42, shoe)
        px_rect(d, cx + 1, 40, cx + 5, 42, shoe)

    # --- Torso & Modular Clothing ---
    px_rect(d, tx0, torso_top, tx1, torso_bot, garment)
    px_rect(d, tx0, torso_top, tx0 + 1, torso_bot, garment_dark)
    px_rect(d, tx1 - 1, torso_top, tx1, torso_bot, garment_dark)
    px_rect(d, tx0 + 2, torso_top, tx1 - 2, torso_top + 1, garment_hi)

    if view != "up":
        if profile.clothing == "blazer":
            # Inner crisp shirt V + division tie
            px_rect(d, cx - 2, torso_top, cx + 2, torso_top + 5, shirt_light)
            px_rect(d, cx - 1, torso_top + 1, cx + 1, torso_bot - 2, accent)
            px_rect(d, cx, torso_top + 1, cx, torso_bot - 2, accent_dark)
            # Lapels
            px_rect(d, cx - 3, torso_top, cx - 2, torso_top + 4, garment_hi)
            px_rect(d, cx + 2, torso_top, cx + 3, torso_top + 4, garment_hi)
            if profile.is_critical:
                px_rect(d, cx - 4, torso_top + 3, cx - 3, torso_top + 4, rgba(PALETTE["amber"]))
        elif profile.clothing == "vest":
            # Shirt collar + sleeves peeking + division tie
            px_rect(d, cx - 2, torso_top, cx + 2, torso_top + 2, shirt_light)
            px_rect(d, cx - 1, torso_top + 2, cx, torso_bot - 2, accent)
            px_rect(d, cx - 3, torso_top + 4, cx - 3, torso_bot, garment_dark)
            px_rect(d, cx + 3, torso_top + 4, cx + 3, torso_bot, garment_dark)
            px_rect(d, tx0 + 2, torso_top + 1, tx0 + 2, torso_bot, accent_dark)
        elif profile.clothing == "hoodie":
            # Zip & drawstrings + hood collar
            px_rect(d, tx0 + 1, torso_top, tx1 - 1, torso_top + 1, garment_dark)
            px_rect(d, cx, torso_top + 1, cx, torso_bot, accent)
            px_rect(d, cx - 2, torso_top + 1, cx - 2, torso_top + 4, shirt_light)
            px_rect(d, cx + 2, torso_top + 1, cx + 2, torso_top + 4, shirt_light)
            px_rect(d, tx0 + 2, torso_bot - 1, tx1 - 2, torso_bot, accent_dark)
        elif profile.clothing == "lab_coat":
            # Bright cool-slate lab coat over dark turtleneck + division accent bar
            px_rect(d, cx - 2, torso_top, cx + 2, torso_bot, rgba("#132032"))
            px_rect(d, cx - 1, torso_top + 1, cx + 1, torso_top + 3, accent)
            px_rect(d, tx0, torso_bot - 1, tx1, torso_bot, rgba("#94a3b8"))
            px_rect(d, tx0 + 2, torso_top + 5, tx0 + 3, torso_top + 6, rgba("#94a3b8"))
        else:
            # Crisp button shirt with lanyard
            px_rect(d, cx - 2, torso_top, cx + 2, torso_top + 1, shirt_light)
            px_rect(d, cx - 2, torso_top + 1, cx - 1, torso_top + 5, accent)
            px_rect(d, cx + 1, torso_top + 1, cx + 2, torso_top + 5, accent)
            px_rect(d, cx, torso_top + 2, cx, torso_bot, shirt_shadow)
        # Belt
        px_rect(d, tx0, torso_bot, tx1, torso_bot, rgba("#0b1019"))
        px_rect(d, cx - 1, torso_bot, cx + 1, torso_bot, rgba(PALETTE["metal"]))
        # Badge accessory on chest
        if "badge" in profile.accessories:
            px_rect(d, cx + 2, torso_top + 4, cx + 4, torso_top + 6, rgba(PALETTE["white_soft"]))
            px_rect(d, cx + 2, torso_top + 4, cx + 4, torso_top + 4, accent)
    else:
        # Back view seam + division stripe across shoulders
        px_rect(d, tx0 + 2, torso_top + 2, tx1 - 2, torso_top + 2, accent_dark)
        px_rect(d, cx, torso_top + 3, cx, torso_bot, garment_dark)

    # --- Arms & Hands ---
    sleeve_col = shirt_light if profile.clothing == "vest" else garment
    sleeve_dark = shirt_shadow if profile.clothing == "vest" else garment_dark

    if view in ("front", "up"):
        # Left arm
        if left_arm_raise:
            px_rect(d, tx0 - 3, torso_top - 3, tx0 - 1, torso_top + 4, sleeve_col)
            px_rect(d, tx0 - 3, torso_top - 5, tx0 - 1, torso_top - 3, skin)
        else:
            px_rect(d, tx0 - 3, torso_top + 1 + left_arm_dy, tx0 - 1, torso_bot - 1 + left_arm_dy, sleeve_dark)
            px_rect(d, tx0 - 3, torso_bot + left_arm_dy, tx0 - 1, torso_bot + 1 + left_arm_dy, skin)
        # Right arm
        if right_arm_raise:
            if anim == "thinking":
                px_rect(d, tx1 + 1, torso_top - 1, tx1 + 2, torso_top + 4, sleeve_col)
                px_rect(d, cx + 4, hy + 11, cx + 6, hy + 12, skin)
            elif anim == "completed":
                px_rect(d, tx1 + 1, torso_top - 6, tx1 + 3, torso_top + 3, sleeve_col)
                px_rect(d, tx1 + 1, torso_top - 9, tx1 + 3, torso_top - 6, skin)
            else:
                px_rect(d, tx1 + 1, torso_top - 3, tx1 + 3, torso_top + 4, sleeve_col)
                px_rect(d, tx1 + 1, torso_top - 5, tx1 + 3, torso_top - 3, skin)
        else:
            px_rect(d, tx1 + 1, torso_top + 1 + right_arm_dy, tx1 + 3, torso_bot - 1 + right_arm_dy, sleeve_col)
            px_rect(d, tx1 + 1, torso_bot + right_arm_dy, tx1 + 3, torso_bot + 1 + right_arm_dy, skin)
    else:
        # Profile single foreground arm
        ax = cx - 1 if view == "left" else cx - 1
        px_rect(d, ax, torso_top + 2 + left_arm_dy, ax + 3, torso_bot - 1 + left_arm_dy, sleeve_col)
        px_rect(d, ax, torso_bot + left_arm_dy, ax + 3, torso_bot + 1 + left_arm_dy, skin)

    # --- Neck ---
    px_rect(d, cx - 2, torso_top - 2, cx + 1, torso_top, skin_shadow)

    # --- Head ---
    _draw_hair_back(d, profile.hairstyle, hx, hy, hair_dark, hair, view)
    px_rect(d, hx, hy + 1, hx + 11, hy + 11, skin)
    px_rect(d, hx + 1, hy + 12, hx + 10, hy + 12, skin_shadow)
    px_rect(d, hx + 1, hy + 1, hx + 10, hy + 2, skin_hi)

    # Ears
    if view == "front":
        px_rect(d, hx - 1, hy + 6, hx - 1, hy + 8, skin_shadow)
        px_rect(d, hx + 12, hy + 6, hx + 12, hy + 8, skin_shadow)

    # Hair top
    _draw_hair_top(d, profile.hairstyle, hx, hy, hair, hair_hi, hair_dark, view)

    # Facial features (eyes, brows, mouth, glasses, headset)
    eye_col = rgba("#0d1522")
    if view == "front":
        if blink:
            px_rect(d, hx + 2, hy + 7, hx + 4, hy + 7, eye_col)
            px_rect(d, hx + 7, hy + 7, hx + 9, hy + 7, eye_col)
        else:
            px_rect(d, hx + 3, hy + 6, hx + 4, hy + 8, eye_col)
            px_rect(d, hx + 7, hy + 6, hx + 8, hy + 8, eye_col)
            px_rect(d, hx + 3, hy + 6, hx + 3, hy + 6, rgba("#e2e8f0"))
            px_rect(d, hx + 7, hy + 6, hx + 7, hy + 6, rgba("#e2e8f0"))
        # Subtle expression mouth
        if anim == "alert":
            px_rect(d, hx + 5, hy + 10, hx + 6, hy + 11, rgba("#5a2727"))
        elif anim == "error":
            px_rect(d, hx + 4, hy + 10, hx + 7, hy + 10, rgba("#7f1d1d"))
        elif anim == "completed":
            px_rect(d, hx + 4, hy + 10, hx + 7, hy + 10, skin_shadow)
            px_rect(d, hx + 5, hy + 11, hx + 6, hy + 11, rgba("#ffffff"))
        else:
            px_rect(d, hx + 5, hy + 10, hx + 6, hy + 10, skin_shadow)

        if "glasses" in profile.accessories:
            frame = rgba("#1e293b")
            lens = rgba("#7dd3fc", 65)
            px_rect(fxd, hx + 2, hy + 6, hx + 4, hy + 8, lens)
            px_rect(fxd, hx + 7, hy + 6, hx + 9, hy + 8, lens)
            fxd.rectangle([hx + 1, hy + 5, hx + 5, hy + 9], outline=frame)
            fxd.rectangle([hx + 6, hy + 5, hx + 10, hy + 9], outline=frame)
            fxd.point((hx + 5, hy + 7), fill=frame)
            fxd.point((hx + 6, hy + 7), fill=frame)
            fxd.point((hx + 2, hy + 6), fill=rgba("#e0f2fe", 170))
            fxd.point((hx + 7, hy + 6), fill=rgba("#e0f2fe", 170))
        if "headset" in profile.accessories:
            px_rect(d, hx - 1, hy + 4, hx, hy + 8, rgba("#0f172a"))
            px_rect(d, hx - 1, hy + 5, hx - 1, hy + 7, accent)
            px_rect(d, hx, hy + 9, hx + 4, hy + 9, rgba("#475569"))
            d.point((hx + 4, hy + 9), fill=rgba(PALETTE["teal_hi"]))
    elif view in ("left", "right"):
        ex = hx + 2 if view == "left" else hx + 8
        px_rect(d, ex, hy + 6, ex + 1, hy + 8, eye_col)
        d.point((ex, hy + 6), fill=rgba("#e2e8f0"))
        if "glasses" in profile.accessories:
            px_rect(fxd, ex, hy + 6, ex + 1, hy + 8, rgba("#7dd3fc", 60))
            fxd.rectangle([ex - 1, hy + 5, ex + 2, hy + 9], outline=rgba("#1e293b"))
            fxd.point((ex, hy + 6), fill=rgba("#e0f2fe", 160))
        if "headset" in profile.accessories:
            hx_pad = hx + 7 if view == "left" else hx + 3
            px_rect(d, hx_pad, hy + 4, hx_pad + 2, hy + 8, rgba("#0f172a"))
            d.point((hx_pad + 1, hy + 6), fill=accent)

    # --- Held props & State FX (distinct per state, never clutter) ---
    if anim == "typing":
        # Mini keyboard edge + cyan screen bounce glow
        px_rect(fxd, cx - 7, torso_bot + 1, cx + 7, torso_bot + 3, rgba("#334155"), outline=rgba(PALETTE["outline"]))
        glow_col = rgba(PALETTE["teal_hi"], 150) if frame_idx % 2 == 0 else rgba(PALETTE["blue_hi"], 150)
        key_x = cx - 4 + (frame_idx * 2) % 7
        px_rect(fxd, key_x, torso_bot + 1, key_x + 1, torso_bot + 1, glow_col)
        px_rect(fxd, hx + 2, hy + 9, hx + 9, hy + 10, rgba(PALETTE["teal"], 45))
    elif anim == "reading":
        # Crisp clipboard/tablet held with animated eye-scan line
        px_rect(fxd, cx + 5, torso_top + 1, cx + 12, torso_top + 10, rgba("#475569"), outline=rgba(PALETTE["outline"]))
        px_rect(fxd, cx + 6, torso_top + 2, cx + 11, torso_top + 9, rgba("#dbe4f0"))
        line_y = torso_top + 3 + (frame_idx % 3) * 2
        px_rect(fxd, cx + 7, line_y, cx + 10, line_y, rgba(profile.accent_color))
        px_rect(fxd, cx + 7, torso_top + 4, cx + 9, torso_top + 4, rgba("#64748b"))
    elif anim == "thinking":
        # Animated 1 -> 2 -> 3 thought dots floating upper-right
        dots = [(cx + 8, hy + 3), (cx + 10, hy), (cx + 13, hy - 2)]
        for i in range(frame_idx + 1):
            dx_p, dy_p = dots[i]
            rad = 1 if i == 2 else 0
            px_rect(fxd, dx_p - rad, dy_p - rad, dx_p + rad, dy_p + rad, rgba(PALETTE["white_soft"]), outline=rgba(PALETTE["slate"]))
    elif anim == "analyzing_chart":
        # Floating mini candlestick hologram on left hand
        px_rect(fxd, 2, 13, 12, 23, rgba("#0c1c2c", 220), outline=rgba(PALETTE["teal"]))
        bars = [
            (4, 19 - (frame_idx % 2), 21, PALETTE["emerald"]),
            (6, 16, 20 + (frame_idx % 2), PALETTE["red_hi"]),
            (8, 15 - (frame_idx % 2), 19, PALETTE["emerald"]),
            (10, 14, 18 - (frame_idx % 2), PALETTE["sky"]),
        ]
        for bx, by0, by1, bcol in bars:
            px_rect(fxd, bx, by0, bx, by1, rgba(bcol))
    elif anim == "communicating":
        # Tiny oscillating audio/speech waveform bubble
        px_rect(fxd, 22, 6, 30, 13, rgba("#172133", 230), outline=rgba(profile.accent_color))
        h_vals = [
            (2, 4, 2),
            (4, 2, 4),
            (3, 4, 1),
            (1, 3, 4),
        ][frame_idx % 4]
        for i, hv in enumerate(h_vals):
            bx = 24 + i * 2
            px_rect(fxd, bx, 11 - hv, bx, 11, rgba(PALETTE["teal_hi"]))
    elif anim == "meeting":
        # Tiny notepad resting in front
        px_rect(fxd, cx - 5, torso_bot + 1, cx + 2, torso_bot + 4, rgba("#334155"), outline=rgba(PALETTE["outline"]))
        px_rect(fxd, cx - 4, torso_bot + 2, cx + 1, torso_bot + 3, rgba("#cbd5e1"))
        if frame_idx == 2:
            d.point((cx + 3, torso_top + 1), fill=rgba(profile.accent_color))
    elif anim == "alert":
        # Pulsing amber warning triangle badge above head
        col = rgba(PALETTE["amber"]) if frame_idx == 0 else rgba(PALETTE["amber_hi"])
        px_rect(fxd, cx - 3, 2, cx + 3, 6, col, outline=rgba(PALETTE["outline"]))
        px_rect(fxd, cx, 3, cx, 4, rgba(PALETTE["outline"]))
        fxd.point((cx, 5), fill=rgba(PALETTE["outline"]))
    elif anim == "error":
        # Crisp crimson alert badge pulsing
        col = rgba(PALETTE["red"]) if frame_idx == 0 else rgba(PALETTE["red_hi"])
        px_rect(fxd, cx - 3, 1, cx + 3, 7, col, outline=rgba(PALETTE["outline"]))
        px_rect(fxd, cx - 1, 2, cx + 1, 4, rgba("#ffffff"))
        px_rect(fxd, cx - 1, 6, cx + 1, 6, rgba("#ffffff"))
    elif anim == "completed":
        # Crisp emerald checkmark sparkle above shoulder
        y_off = -1 if frame_idx == 1 else 0
        px_rect(fxd, 22, 6 + y_off, 29, 13 + y_off, rgba(PALETTE["emerald_deep"], 235), outline=rgba(PALETTE["emerald_hi"]))
        fxd.line([(24, 10 + y_off), (25, 11 + y_off), (27, 8 + y_off)], fill=rgba("#ffffff"), width=1)
        if frame_idx >= 1:
            fxd.point((21, 5 + y_off), fill=rgba(PALETTE["warm_light"]))
            fxd.point((30, 14 + y_off), fill=rgba(PALETTE["emerald_hi"]))
    elif anim == "idle" and ("tablet" in profile.accessories or "clipboard" in profile.accessories):
        if "tablet" in profile.accessories:
            px_rect(fxd, tx0 - 4, torso_top + 6 + left_arm_dy, tx0 - 1, torso_top + 11 + left_arm_dy, rgba("#1e293b"), outline=rgba(PALETTE["outline"]))
            px_rect(fxd, tx0 - 3, torso_top + 7 + left_arm_dy, tx0 - 2, torso_top + 9 + left_arm_dy, rgba(PALETTE["teal_hi"], 190))
        else:
            px_rect(fxd, tx1 + 1, torso_top + 6 + right_arm_dy, tx1 + 4, torso_top + 11 + right_arm_dy, rgba("#6b4c32"), outline=rgba(PALETTE["outline"]))
            px_rect(fxd, tx1 + 2, torso_top + 7 + right_arm_dy, tx1 + 3, torso_top + 10 + right_arm_dy, rgba("#dbe4f0"))

    outlined = _apply_outline(body_layer, rgba(PALETTE["outline"]))
    canvas = Image.alpha_composite(canvas, outlined)
    canvas = Image.alpha_composite(canvas, fx_layer)
    return canvas


def build_character_spritesheet(profile: CharacterProfile) -> tuple[Image.Image, dict[str, Any]]:
    sheet = Image.new("RGBA", (ATLAS_W, ATLAS_H), (0, 0, 0, 0))
    frames_meta: dict[str, Any] = {}
    animations_map: dict[str, list[str]] = {}
    animation_specs: dict[str, Any] = {}

    for row_idx, (anim_name, frame_count, fps, loop) in enumerate(ANIMATION_SPECS):
        anim_keys: list[str] = []
        for col_idx in range(frame_count):
            frame_img = render_character_frame(profile, anim_name, col_idx)
            fx = col_idx * CELL_W
            fy = row_idx * CELL_H
            sheet.paste(frame_img, (fx, fy), frame_img)
            key = f"{anim_name}_{col_idx}"
            anim_keys.append(key)
            frames_meta[key] = {
                "frame": {"x": fx, "y": fy, "w": CELL_W, "h": CELL_H},
                "rotated": False,
                "trimmed": False,
                "spriteSourceSize": {"x": 0, "y": 0, "w": CELL_W, "h": CELL_H},
                "sourceSize": {"w": CELL_W, "h": CELL_H},
                "anchor": {"x": 0.5, "y": 0.90},
            }
        animations_map[anim_name] = anim_keys
        animation_specs[anim_name] = {
            "row": row_idx,
            "frames": frame_count,
            "fps": fps,
            "loop": loop,
        }

    metadata = {
        "frames": frames_meta,
        "animations": animations_map,
        "animation_specs": animation_specs,
        "meta": {
            "app": GENERATOR_NAME,
            "version": GENERATOR_VERSION,
            "image": f"{profile.agent_id}.png",
            "format": "RGBA8888",
            "size": {"w": ATLAS_W, "h": ATLAS_H},
            "scale": "1",
            "cellWidth": CELL_W,
            "cellHeight": CELL_H,
            "columns": ATLAS_COLS,
            "rows": ATLAS_ROWS,
            "totalFrames": sum(fc for _, fc, _, _ in ANIMATION_SPECS),
            "pixelArt": True,
        },
        "character": asdict(profile),
    }
    return sheet, metadata


# ---------------------------------------------------------------------------
# 48x48 Portrait Avatar Renderer (crisp framed bust portrait)
# ---------------------------------------------------------------------------
def render_avatar(profile: CharacterProfile) -> Image.Image:
    # Draw natively at 24x24 pixel-art resolution? Better: crisp native 48x48 pixel craft!
    img = Image.new("RGBA", (AVATAR_SIZE, AVATAR_SIZE), rgba(PALETTE["void"]))
    d = ImageDraw.Draw(img)

    accent = rgba(profile.accent_color)
    accent_dim = shade(profile.accent_color, 0.42)
    accent_soft = shade(profile.accent_color, 0.72)

    # Dark navy background with subtle architectural diagonal grid
    for y in range(2, AVATAR_SIZE - 2):
        bg_t = (y - 2) / (AVATAR_SIZE - 4)
        row_col = mix("#0d1524", "#172438", bg_t)
        d.line([(2, y), (AVATAR_SIZE - 3, y)], fill=row_col)
    for y in range(4, AVATAR_SIZE - 4, 6):
        for x in range(4, AVATAR_SIZE - 4):
            if (x + y) % 12 == 0:
                d.point((x, y), fill=mix("#172438", profile.accent_color, 0.14))

    # Subtle radial backlight behind bust
    d.ellipse([8, 10, 39, 44], fill=mix("#132033", profile.accent_color, 0.16))

    # Render bust on separate layer so selective dark outline wraps cleanly
    bust = Image.new("RGBA", (AVATAR_SIZE, AVATAR_SIZE), (0, 0, 0, 0))
    bd = ImageDraw.Draw(bust)

    skin = rgba(profile.skin_tone)
    skin_sh = shade(profile.skin_tone, 0.80)
    skin_hi = shade(profile.skin_tone, 1.09)
    hair = rgba(profile.hair_color)
    hair_dark = shade(profile.hair_color, 0.65)
    hair_hi = shade(profile.hair_color, 1.25)
    garment = rgba(profile.garment_color)
    garment_dark = shade(profile.garment_color, 0.70)
    garment_hi = shade(profile.garment_color, 1.20)
    shirt_light = rgba("#dbe4f0")

    # Shoulders & torso bust
    px_rect(bd, 8, 34, 39, 45, garment)
    px_rect(bd, 10, 32, 37, 34, garment_hi)
    px_rect(bd, 8, 36, 12, 45, garment_dark)
    px_rect(bd, 35, 36, 39, 45, garment_dark)

    if profile.clothing == "blazer":
        px_rect(bd, 19, 32, 28, 45, shirt_light)
        px_rect(bd, 22, 34, 25, 45, accent)
        px_rect(bd, 17, 32, 19, 40, garment_hi)
        px_rect(bd, 28, 32, 30, 40, garment_hi)
        if profile.is_critical:
            px_rect(bd, 13, 37, 15, 39, rgba(PALETTE["amber"]))
    elif profile.clothing == "lab_coat":
        px_rect(bd, 19, 32, 28, 45, rgba("#132032"))
        px_rect(bd, 21, 34, 26, 38, accent)
        px_rect(bd, 17, 33, 18, 45, rgba("#94a3b8"))
        px_rect(bd, 29, 33, 30, 45, rgba("#94a3b8"))
    elif profile.clothing == "hoodie":
        px_rect(bd, 23, 33, 24, 45, accent)
        px_rect(bd, 19, 34, 19, 42, shirt_light)
        px_rect(bd, 28, 34, 28, 42, shirt_light)
    elif profile.clothing == "vest":
        px_rect(bd, 19, 32, 28, 37, shirt_light)
        px_rect(bd, 22, 36, 25, 45, accent)
        px_rect(bd, 14, 34, 16, 45, garment_dark)
        px_rect(bd, 31, 34, 33, 45, garment_dark)
    else:
        px_rect(bd, 18, 32, 29, 36, shirt_light)
        px_rect(bd, 20, 34, 22, 43, accent)
        px_rect(bd, 25, 34, 27, 43, accent)

    if "badge" in profile.accessories:
        px_rect(bd, 30, 39, 35, 43, rgba(PALETTE["white_soft"]))
        px_rect(bd, 30, 39, 35, 40, accent)

    # Neck
    px_rect(bd, 20, 28, 27, 33, skin_sh)

    # Hair back
    if profile.hairstyle in ("bob_cut", "wavy_medium"):
        px_rect(bd, 11, 13, 36, 31, hair_dark)
        px_rect(bd, 12, 15, 35, 28, hair)
    elif profile.hairstyle == "ponytail":
        px_rect(bd, 33, 18, 38, 29, hair_dark)
        px_rect(bd, 34, 19, 37, 27, hair)
    elif profile.hairstyle == "bun_updo":
        px_rect(bd, 18, 3, 29, 9, hair_dark)
        px_rect(bd, 20, 4, 27, 7, hair)

    # Head
    px_rect(bd, 14, 10, 33, 28, skin)
    px_rect(bd, 16, 29, 31, 30, skin_sh)
    px_rect(bd, 15, 11, 32, 13, skin_hi)
    # Ears
    px_rect(bd, 12, 18, 13, 23, skin_sh)
    px_rect(bd, 34, 18, 35, 23, skin_sh)

    # Hair front/crown
    px_rect(bd, 13, 7, 34, 13, hair)
    px_rect(bd, 15, 5, 32, 7, hair)
    px_rect(bd, 17, 6, 27, 8, hair_hi)
    if profile.hairstyle == "executive_part":
        px_rect(bd, 13, 12, 16, 18, hair_dark)
        px_rect(bd, 31, 12, 34, 17, hair_dark)
        px_rect(bd, 15, 10, 24, 12, hair_hi)
        px_rect(bd, 25, 10, 26, 11, hair_dark)
    elif profile.hairstyle == "swept_bangs":
        px_rect(bd, 13, 11, 26, 15, hair)
        px_rect(bd, 15, 11, 24, 13, hair_hi)
        px_rect(bd, 31, 12, 34, 19, hair_dark)
    elif profile.hairstyle == "bob_cut":
        px_rect(bd, 11, 11, 15, 27, hair)
        px_rect(bd, 32, 11, 36, 27, hair)
        px_rect(bd, 14, 11, 33, 13, hair_dark)
    elif profile.hairstyle == "curly_crown":
        for bx in (13, 19, 25, 30):
            px_rect(bd, bx, 4, bx + 4, 8, hair)
        px_rect(bd, 17, 5, 24, 7, hair_hi)
        px_rect(bd, 13, 12, 15, 18, hair_dark)
        px_rect(bd, 32, 12, 34, 18, hair_dark)
    else:
        px_rect(bd, 13, 12, 15, 18, hair_dark)
        px_rect(bd, 32, 12, 34, 18, hair_dark)

    # Eyes & brows
    px_rect(bd, 17, 16, 21, 16, hair_dark)
    px_rect(bd, 26, 16, 30, 16, hair_dark)
    px_rect(bd, 18, 18, 21, 21, rgba("#0d1522"))
    px_rect(bd, 26, 18, 29, 21, rgba("#0d1522"))
    px_rect(bd, 18, 18, 19, 19, rgba("#e2e8f0"))
    px_rect(bd, 26, 18, 27, 19, rgba("#e2e8f0"))
    # Subtle nose & confident neutral mouth
    px_rect(bd, 23, 22, 24, 23, skin_sh)
    px_rect(bd, 21, 26, 26, 26, skin_sh)

    bust_glasses = Image.new("RGBA", (AVATAR_SIZE, AVATAR_SIZE), (0, 0, 0, 0))
    bgd = ImageDraw.Draw(bust_glasses)
    if "glasses" in profile.accessories:
        frame = rgba("#1e293b")
        lens = rgba("#7dd3fc", 65)
        px_rect(bgd, 17, 18, 21, 21, lens)
        px_rect(bgd, 26, 18, 30, 21, lens)
        bgd.rectangle([16, 17, 22, 22], outline=frame)
        bgd.rectangle([25, 17, 31, 22], outline=frame)
        px_rect(bgd, 23, 19, 24, 19, frame)
        bgd.point((17, 18), fill=rgba("#e0f2fe", 180))
        bgd.point((26, 18), fill=rgba("#e0f2fe", 180))
    if "headset" in profile.accessories:
        px_rect(bd, 11, 15, 14, 23, rgba("#0f172a"))
        px_rect(bd, 11, 17, 12, 21, accent)
        px_rect(bd, 12, 24, 22, 25, rgba("#475569"))
        px_rect(bd, 21, 24, 22, 25, rgba(PALETTE["teal_hi"]))

    bust_outlined = _apply_outline(bust, rgba(PALETTE["outline"]))
    img = Image.alpha_composite(img, bust_outlined)
    img = Image.alpha_composite(img, bust_glasses)

    # Double pixel chamfered division border frame
    fd = ImageDraw.Draw(img)
    fd.rectangle([0, 0, AVATAR_SIZE - 1, AVATAR_SIZE - 1], outline=rgba(PALETTE["outline"]))
    fd.rectangle([1, 1, AVATAR_SIZE - 2, AVATAR_SIZE - 2], outline=accent_dim)
    fd.rectangle([2, 2, AVATAR_SIZE - 3, AVATAR_SIZE - 3], outline=mix(PALETTE["slate"], profile.accent_color, 0.35))
    # Corner accent ticks
    for cx_c, cy_c in ((1, 1), (AVATAR_SIZE - 4, 1), (1, AVATAR_SIZE - 4), (AVATAR_SIZE - 4, AVATAR_SIZE - 4)):
        px_rect(fd, cx_c, cy_c, cx_c + 2, cy_c + 2, accent_soft)
    # Critical safety agent diamond pip in top-right
    if profile.is_critical:
        px_rect(fd, AVATAR_SIZE - 9, 4, AVATAR_SIZE - 5, 8, rgba(PALETTE["amber"]), outline=rgba(PALETTE["outline"]))
        fd.point((AVATAR_SIZE - 7, 5), fill=rgba(PALETTE["warm_light"]))

    return img


# ---------------------------------------------------------------------------
# Architectural Tiles (14 crisp 32x32 seamless 2.5D bevel tiles)
# ---------------------------------------------------------------------------
def build_tiles(seed: int) -> dict[str, Image.Image]:
    tiles: dict[str, Image.Image] = {}

    def new_tile(base: str) -> tuple[Image.Image, ImageDraw.ImageDraw]:
        im = Image.new("RGBA", (TILE_SIZE, TILE_SIZE), rgba(base))
        return im, ImageDraw.Draw(im)

    # 1. Command marble-slate
    im, d = new_tile("#141e2e")
    rng = stable_rng(seed, "tile:marble")
    px_rect(d, 0, 0, 31, 31, rgba("#152032"), outline=rgba("#0e1623"))
    d.line([(1, 1), (30, 1)], fill=rgba("#203049"))
    d.line([(1, 1), (1, 30)], fill=rgba("#1e2d44"))
    # Subtle diagonal marble vein
    for i in range(4, 28):
        if rng.random() < 0.72:
            vx = i
            vy = (i + (1 if rng.random() < 0.4 else 0)) % 30
            d.point((vx, vy), fill=rgba("#1f314a"))
            d.point((vx, (vy + 1) % 30), fill=rgba("#19283d"))
    # Tiny teal/steel corner pin inlay
    d.point((1, 1), fill=rgba("#2b4b63"))
    d.point((30, 30), fill=rgba("#2b4b63"))
    tiles["floor_command_marble"] = im

    # 2. Command inlay center tile (subtle diamond bevel emblem)
    im, d = new_tile("#152134")
    px_rect(d, 0, 0, 31, 31, rgba("#152134"), outline=rgba("#0d1522"))
    d.polygon([(16, 4), (27, 16), (16, 27), (4, 16)], fill=rgba("#192940"), outline=rgba("#294a63"))
    d.polygon([(16, 10), (21, 16), (16, 21), (10, 16)], fill=rgba("#132032"), outline=rgba("#14b8a6", 120))
    tiles["floor_command_inlay"] = im

    # 3. Trading grid-slate (beveled technical tile with subtle cross-hatch)
    im, d = new_tile("#121a28")
    px_rect(d, 0, 0, 31, 31, rgba("#131d2c"), outline=rgba("#0d1420"))
    for step in (8, 16, 24):
        d.line([(step, 1), (step, 30)], fill=rgba("#182436"))
        d.line([(1, step), (30, step)], fill=rgba("#182436"))
    d.line([(1, 1), (30, 1)], fill=rgba("#1e2c42"))
    d.line([(1, 1), (1, 30)], fill=rgba("#1b283d"))
    d.point((16, 16), fill=rgba("#263954"))
    tiles["floor_trading_grid"] = im

    # 4. Warm wood lounge floor (staggered planks with subtle grain)
    im, d = new_tile("#4b3423")
    rng = stable_rng(seed, "tile:wood")
    plank_colors = ["#5e412b", "#664730", "#593c28", "#61432d"]
    for row in range(4):
        y0 = row * 8
        col = plank_colors[row % len(plank_colors)]
        px_rect(d, 0, y0, 31, y0 + 7, rgba(col))
        d.line([(0, y0), (31, y0)], fill=shade(col, 1.15))
        d.line([(0, y0 + 7), (31, y0 + 7)], fill=shade(col, 0.72))
        seam_x = (row * 11 + 6) % 30
        d.line([(seam_x, y0), (seam_x, y0 + 7)], fill=shade(col, 0.65))
        for _ in range(3):
            gx = rng.randint(1, 26)
            gy = y0 + rng.randint(2, 5)
            d.line([(gx, gy), (gx + rng.randint(2, 5), gy)], fill=shade(col, 0.88))
    tiles["floor_wood_lounge"] = im

    # 5. Server raised-floor (perforated cold-aisle data center tile)
    im, d = new_tile("#101722")
    px_rect(d, 0, 0, 31, 31, rgba("#121a26"), outline=rgba("#090e16"))
    px_rect(d, 2, 2, 29, 29, rgba("#16202e"), outline=rgba("#223045"))
    for py in range(5, 27, 4):
        for px in range(5, 27, 4):
            px_rect(d, px, py, px + 1, py + 1, rgba("#0b111b"))
            d.point((px, py + 2), fill=rgba("#1f2e42"))
    # Subtle cold-aisle seam highlight
    d.line([(1, 15), (30, 15)], fill=rgba("#14b8a6", 45))
    tiles["floor_server_raised"] = im

    # 6. ML Lab clean-tile (crisp brushed cool-slate laboratory panels)
    im, d = new_tile("#162231")
    px_rect(d, 0, 0, 31, 31, rgba("#172536"), outline=rgba("#0f1926"))
    px_rect(d, 1, 1, 15, 15, rgba("#1a293c"), outline=rgba("#132030"))
    px_rect(d, 16, 1, 30, 15, rgba("#182738"), outline=rgba("#132030"))
    px_rect(d, 1, 16, 15, 30, rgba("#182738"), outline=rgba("#132030"))
    px_rect(d, 16, 16, 30, 30, rgba("#1a293c"), outline=rgba("#132030"))
    d.point((2, 2), fill=rgba("#29425e"))
    d.point((17, 17), fill=rgba("#29425e"))
    d.point((15, 15), fill=rgba("#246082"))
    tiles["floor_lab_clean"] = im

    # 7. Emergency control steel-stripe (dark treadplate steel)
    im, d = new_tile("#181e28")
    px_rect(d, 0, 0, 31, 31, rgba("#19202b"), outline=rgba("#0d121a"))
    for y in range(2, 30, 6):
        for x in range(2, 30, 6):
            d.line([(x, y), (x + 2, y + 2)], fill=rgba("#283242"))
            d.point((x, y + 1), fill=rgba("#10151f"))
    d.line([(1, 1), (30, 1)], fill=rgba("#2a3446"))
    tiles["floor_emergency_steel"] = im

    # 8. Emergency hazard border tile
    im, d = new_tile("#181e28")
    px_rect(d, 0, 0, 31, 31, rgba("#19202b"), outline=rgba("#0d121a"))
    for sx in range(-32, 64, 8):
        d.polygon([(sx, 24), (sx + 4, 24), (sx + 8, 31), (sx + 4, 31)], fill=rgba("#7f1d1d"))
        d.polygon([(sx + 4, 24), (sx + 6, 24), (sx + 10, 31), (sx + 8, 31)], fill=rgba("#b45309"))
    d.line([(0, 23), (31, 23)], fill=rgba("#334155"))
    tiles["floor_hazard_border"] = im

    # 9. Corridor slate (large elongated matte tiles with directional guide)
    im, d = new_tile("#141c29")
    px_rect(d, 0, 0, 31, 31, rgba("#151e2c"), outline=rgba("#0f1622"))
    d.line([(0, 16), (31, 16)], fill=rgba("#101724"))
    d.line([(1, 1), (30, 1)], fill=rgba("#212f45"))
    d.line([(1, 17), (30, 17)], fill=rgba("#1e2b40"))
    # Subtle matte speckling
    rng = stable_rng(seed, "tile:corridor")
    for _ in range(18):
        d.point((rng.randint(1, 30), rng.randint(1, 30)), fill=rgba("#1b2638"))
    tiles["floor_corridor_slate"] = im

    # 10. Solid extruded wall segment (top cap + front facade + baseboard)
    im, d = new_tile("#0b111c")
    px_rect(d, 0, 0, 31, 8, rgba("#25344b"), outline=rgba("#0d1420"))  # Top cap
    d.line([(0, 8), (31, 8)], fill=rgba("#3b4f6e"))  # Crisp edge bevel
    px_rect(d, 0, 9, 31, 27, rgba("#172234"))  # Front face
    d.line([(0, 18), (31, 18)], fill=rgba("#1d2b40"))  # Subtle panel seam
    d.line([(15, 9), (15, 27)], fill=rgba("#131c2b"))
    px_rect(d, 0, 28, 31, 31, rgba("#0f1624"))  # Baseboard
    d.line([(0, 27), (31, 27)], fill=rgba("#2d405b"))
    tiles["wall_solid"] = im

    # 11. Wall top edge cap (outer perimeter / vertical pillar)
    im, d = new_tile("#0b111c")
    px_rect(d, 0, 0, 31, 31, rgba("#202e42"), outline=rgba("#0a0f18"))
    px_rect(d, 2, 2, 29, 29, rgba("#283952"), outline=rgba("#394d6e"))
    d.line([(3, 3), (28, 3)], fill=rgba("#4b6182"))
    tiles["wall_top"] = im

    # 12. Wall glass frame (architectural glazed room divider)
    im, d = new_tile("#141c29")
    px_rect(d, 0, 0, 31, 6, rgba("#25344b"), outline=rgba("#0d1420"))  # Header beam
    px_rect(d, 0, 7, 31, 25, rgba("#19394e"))  # Tinted glass
    d.line([(2, 23), (12, 9)], fill=rgba("#4c98b8", 110))
    d.line([(4, 24), (15, 9)], fill=rgba("#7ec4de", 70))
    px_rect(d, 0, 7, 1, 25, rgba("#33445e"))  # Mullion left
    px_rect(d, 30, 7, 31, 25, rgba("#33445e"))  # Mullion right
    px_rect(d, 0, 26, 31, 31, rgba("#1b2638"))  # Lower sill
    d.line([(0, 25), (31, 25)], fill=rgba("#38bdf8", 95))
    tiles["wall_glass_frame"] = im

    # 13. Wall doorway threshold (walkable transition with brushed steel strip)
    im, d = new_tile("#151e2c")
    px_rect(d, 0, 0, 31, 31, rgba("#172133"), outline=rgba("#0f1726"))
    px_rect(d, 0, 12, 31, 19, rgba("#26354d"))
    d.line([(0, 12), (31, 12)], fill=rgba("#475d7d"))
    d.line([(0, 19), (31, 19)], fill=rgba("#475d7d"))
    d.line([(2, 15), (29, 15)], fill=rgba("#14b8a6", 120))
    tiles["wall_doorway"] = im

    # 14. Structural corner pilaster
    im, d = new_tile("#0b111c")
    px_rect(d, 0, 0, 31, 31, rgba("#1c273b"), outline=rgba("#0a0f18"))
    px_rect(d, 4, 4, 27, 27, rgba("#27374f"), outline=rgba("#3d5170"))
    px_rect(d, 11, 11, 20, 20, rgba("#141e2e"))
    d.point((15, 15), fill=rgba("#14b8a6", 140))
    tiles["wall_corner"] = im

    return tiles


# ---------------------------------------------------------------------------
# Furniture Sprites (15 crisp 2.5D architectural HQ props)
# ---------------------------------------------------------------------------
def _draw_mini_chart(d: ImageDraw.ImageDraw, x0: int, y0: int, x1: int, y1: int, variant: int = 0) -> None:
    px_rect(d, x0, y0, x1, y1, rgba("#0b1420"))
    # Subtle grid
    mid_y = (y0 + y1) // 2
    d.line([(x0 + 1, mid_y), (x1 - 1, mid_y)], fill=rgba("#18273a"))
    w = x1 - x0 - 2
    if w < 4:
        return
    if variant == 0:
        # Candlesticks
        for i, bx in enumerate(range(x0 + 2, x1 - 1, 3)):
            if bx >= x1:
                break
            up = (i % 3 != 1)
            top = y0 + 2 + ((i * 3) % max(2, (y1 - y0) // 2))
            bot = min(y1 - 1, top + 2 + (i % 3))
            col = rgba(PALETTE["emerald"]) if up else rgba(PALETTE["red_hi"])
            px_rect(d, bx, top, bx + 1, bot, col)
    else:
        # Equity curve / smooth trendline
        pts = []
        for i, bx in enumerate(range(x0 + 1, x1, 2)):
            by = max(y0 + 1, min(y1 - 1, y1 - 2 - int((i * 1.1) % max(3, y1 - y0 - 2))))
            pts.append((bx, by))
        if len(pts) >= 2:
            d.line(pts, fill=rgba(PALETTE["teal_hi"]), width=1)


def build_furniture(seed: int) -> dict[str, Image.Image]:
    items: dict[str, Image.Image] = {}

    # 1. Workstation desk (64x48)
    im = Image.new("RGBA", (64, 48), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    px_rect(d, 3, 41, 61, 45, (4, 8, 15, 115))  # Drop shadow
    # Steel legs
    px_rect(d, 6, 30, 9, 42, rgba("#1e293b"), outline=rgba(PALETTE["outline"]))
    px_rect(d, 54, 30, 57, 42, rgba("#1e293b"), outline=rgba(PALETTE["outline"]))
    # Front modesty panel
    px_rect(d, 9, 30, 54, 39, rgba("#192436"), outline=rgba(PALETTE["outline"]))
    d.line([(10, 31), (53, 31)], fill=rgba("#2b3c56"))
    # Warm wood tabletop (2.5D top + front lip)
    px_rect(d, 4, 18, 59, 28, rgba(PALETTE["wood"]), outline=rgba(PALETTE["outline"]))
    px_rect(d, 5, 19, 58, 21, rgba(PALETTE["wood_hi"]))
    d.line([(6, 20), (24, 20)], fill=rgba(PALETTE["wood_spec"]))
    px_rect(d, 4, 29, 59, 31, rgba(PALETTE["wood_shadow"]), outline=rgba(PALETTE["outline"]))
    # Desk mat & keyboard & mouse
    px_rect(d, 19, 22, 44, 27, rgba("#111827"))
    px_rect(d, 22, 23, 36, 26, rgba("#334155"))
    px_rect(d, 39, 24, 41, 26, rgba("#64748b"))
    # Single sleek monitor
    px_rect(d, 28, 19, 35, 21, rgba("#334155"))
    px_rect(d, 31, 15, 32, 19, rgba("#475569"))
    px_rect(d, 18, 5, 45, 17, rgba("#1e293b"), outline=rgba(PALETTE["outline"]))
    _draw_mini_chart(d, 20, 7, 43, 15, variant=1)
    # Tiny mug
    px_rect(d, 49, 21, 52, 24, rgba("#cbd5e1"), outline=rgba(PALETTE["outline"]))
    d.point((50, 22), fill=rgba("#6b4423"))
    items["workstation_desk"] = im

    # 2. Dual monitor desk (64x48)
    im = Image.new("RGBA", (64, 48), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    px_rect(d, 3, 41, 61, 45, (4, 8, 15, 120))
    px_rect(d, 6, 30, 9, 42, rgba("#1e293b"), outline=rgba(PALETTE["outline"]))
    px_rect(d, 54, 30, 57, 42, rgba("#1e293b"), outline=rgba(PALETTE["outline"]))
    px_rect(d, 9, 30, 54, 39, rgba("#182233"), outline=rgba(PALETTE["outline"]))
    px_rect(d, 10, 34, 53, 34, rgba("#14b8a6", 85))
    px_rect(d, 4, 18, 59, 28, rgba(PALETTE["wood"]), outline=rgba(PALETTE["outline"]))
    px_rect(d, 5, 19, 58, 21, rgba(PALETTE["wood_hi"]))
    px_rect(d, 4, 29, 59, 31, rgba(PALETTE["wood_shadow"]), outline=rgba(PALETTE["outline"]))
    # Desk mat & backlit keyboard
    px_rect(d, 16, 22, 48, 27, rgba("#111827"))
    px_rect(d, 20, 23, 37, 26, rgba("#334155"))
    d.line([(21, 24), (36, 24)], fill=rgba("#14b8a6", 120))
    px_rect(d, 41, 23, 44, 26, rgba("#64748b"))
    # Monitor stands
    px_rect(d, 18, 16, 20, 20, rgba("#475569"))
    px_rect(d, 43, 16, 45, 20, rgba("#475569"))
    # Dual angled monitors
    px_rect(d, 6, 4, 30, 17, rgba("#1e293b"), outline=rgba(PALETTE["outline"]))
    _draw_mini_chart(d, 8, 6, 28, 15, variant=0)
    px_rect(d, 33, 4, 57, 17, rgba("#1e293b"), outline=rgba(PALETTE["outline"]))
    _draw_mini_chart(d, 35, 6, 55, 15, variant=1)
    items["dual_monitor_desk"] = im

    # 3. Executive command desk for M00_ATLAS (96x56)
    im = Image.new("RGBA", (96, 56), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    px_rect(d, 4, 48, 92, 53, (4, 8, 15, 130))
    px_rect(d, 7, 30, 88, 48, rgba("#162032"), outline=rgba(PALETTE["outline"]))
    px_rect(d, 10, 32, 85, 45, rgba("#1c2940"))
    px_rect(d, 10, 38, 85, 39, rgba("#38bdf8", 130))  # Subtle cool accent strip
    px_rect(d, 4, 20, 91, 31, rgba(PALETTE["wood_dark"]), outline=rgba(PALETTE["outline"]))
    px_rect(d, 5, 21, 90, 29, rgba(PALETTE["wood"]))
    px_rect(d, 6, 22, 89, 24, rgba(PALETTE["wood_hi"]))
    # Leather blotter
    px_rect(d, 30, 23, 65, 29, rgba("#0f172a"))
    px_rect(d, 36, 24, 54, 28, rgba("#334155"))
    # Triple panoramic monitor arc
    px_rect(d, 10, 4, 33, 19, rgba("#1e293b"), outline=rgba(PALETTE["outline"]))
    _draw_mini_chart(d, 12, 6, 31, 17, variant=0)
    px_rect(d, 35, 3, 60, 19, rgba("#1e293b"), outline=rgba(PALETTE["outline"]))
    _draw_mini_chart(d, 37, 5, 58, 17, variant=1)
    px_rect(d, 62, 4, 85, 19, rgba("#1e293b"), outline=rgba(PALETTE["outline"]))
    _draw_mini_chart(d, 64, 6, 83, 17, variant=0)
    # Brushed steel corner trim
    px_rect(d, 7, 30, 9, 48, rgba("#475569"))
    px_rect(d, 86, 30, 88, 48, rgba("#475569"))
    items["command_desk"] = im

    # 4. Wall chart display (96x32 — fits cleanly inside 32px architectural wall row)
    im = Image.new("RGBA", (96, 32), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    px_rect(d, 3, 2, 92, 28, rgba("#0d1522"), outline=rgba("#3b4f6e"))
    px_rect(d, 5, 4, 90, 26, rgba("#09111b"))
    # 3 crisp quantitative sub-panels
    _draw_mini_chart(d, 7, 6, 40, 20, variant=0)
    _draw_mini_chart(d, 43, 6, 70, 20, variant=1)
    # Orderbook/risk depth bars on right
    for i, by in enumerate(range(7, 20, 3)):
        bw = 6 + (i * 5) % 11
        col = rgba(PALETTE["emerald"]) if i < 3 else rgba(PALETTE["amber"])
        px_rect(d, 73, by, 73 + bw, by + 1, col)
    # Ticker status bar bottom
    px_rect(d, 7, 22, 88, 25, rgba("#131d2d"))
    for i, sx in enumerate((10, 28, 48, 68)):
        col = rgba(PALETTE["teal"]) if i % 2 == 0 else rgba(PALETTE["sky"])
        px_rect(d, sx, 23, sx + 12, 24, col)
    # Bottom wall bracket shadow
    px_rect(d, 10, 29, 85, 31, (4, 8, 15, 110))
    items["wall_chart_display"] = im

    # 5. Server rack (32x64)
    im = Image.new("RGBA", (32, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    px_rect(d, 3, 56, 29, 61, (4, 8, 15, 130))
    # Top bevel cap
    px_rect(d, 4, 4, 27, 10, rgba("#2c3b52"), outline=rgba(PALETTE["outline"]))
    d.line([(5, 5), (26, 5)], fill=rgba("#4b6182"))
    # Rack body
    px_rect(d, 4, 11, 27, 57, rgba("#121a26"), outline=rgba(PALETTE["outline"]))
    px_rect(d, 6, 13, 25, 55, rgba("#0c121b"))
    rng = stable_rng(seed, "furn:server_rack")
    for unit_y in range(15, 53, 5):
        px_rect(d, 7, unit_y, 24, unit_y + 3, rgba("#1c2838"))
        for vx in range(9, 19, 2):
            d.point((vx, unit_y + 1), fill=rgba("#0a0f18"))
            d.point((vx, unit_y + 2), fill=rgba("#0a0f18"))
        led_col = rng.choice([PALETTE["emerald"], PALETTE["teal_hi"], PALETTE["amber"], PALETTE["sky"]])
        d.point((21, unit_y + 1), fill=rgba(led_col))
        d.point((23, unit_y + 1), fill=rgba(PALETTE["emerald_hi"]) if rng.random() > 0.3 else rgba("#1e293b"))
    items["server_rack"] = im

    # 6. ML GPU Training rack (32x64)
    im = Image.new("RGBA", (32, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    px_rect(d, 3, 56, 29, 61, (4, 8, 15, 130))
    px_rect(d, 4, 4, 27, 10, rgba("#33445e"), outline=rgba(PALETTE["outline"]))
    px_rect(d, 4, 11, 27, 57, rgba("#172334"), outline=rgba(PALETTE["outline"]))
    px_rect(d, 7, 14, 9, 53, rgba(PALETTE["sky"], 190))  # Liquid cooling rail
    px_rect(d, 22, 14, 24, 53, rgba(PALETTE["teal"], 180))
    for uy in range(15, 53, 6):
        px_rect(d, 11, uy, 20, uy + 4, rgba("#25344b"))
        d.line([(12, uy + 2), (19, uy + 2)], fill=rgba("#0e1726"))
        d.point((19, uy + 1), fill=rgba(PALETTE["sky"]))
    items["training_rack"] = im

    # 7. Conference table (128x48)
    im = Image.new("RGBA", (128, 48), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    px_rect(d, 6, 38, 122, 44, (4, 8, 15, 125))
    # Pedestal bases
    px_rect(d, 22, 28, 34, 40, rgba("#1c2638"), outline=rgba(PALETTE["outline"]))
    px_rect(d, 94, 28, 106, 40, rgba("#1c2638"), outline=rgba(PALETTE["outline"]))
    # Warm walnut tabletop
    px_rect(d, 4, 8, 123, 27, rgba(PALETTE["wood"]), outline=rgba(PALETTE["outline"]))
    px_rect(d, 6, 10, 121, 13, rgba(PALETTE["wood_hi"]))
    d.line([(8, 11), (60, 11)], fill=rgba(PALETTE["wood_spec"]))
    px_rect(d, 4, 28, 123, 31, rgba(PALETTE["wood_shadow"]), outline=rgba(PALETTE["outline"]))
    # Recessed brushed-steel power strip center
    px_rect(d, 24, 16, 103, 20, rgba("#1c2738"), outline=rgba("#3b4f6e"))
    for px in (36, 56, 76, 92):
        d.point((px, 18), fill=rgba(PALETTE["teal"], 170))
    # Minimalist laptops & folders on table
    px_rect(d, 14, 11, 22, 15, rgba("#334155"), outline=rgba(PALETTE["outline"]))
    px_rect(d, 48, 22, 56, 26, rgba("#dbe4f0"), outline=rgba(PALETTE["outline"]))
    px_rect(d, 82, 11, 90, 15, rgba("#334155"), outline=rgba(PALETTE["outline"]))
    items["conference_table"] = im

    # 8. Lounge sofa (96x48)
    im = Image.new("RGBA", (96, 48), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    px_rect(d, 4, 38, 92, 44, (4, 8, 15, 115))
    # Warm wood base plinth
    px_rect(d, 6, 33, 89, 39, rgba(PALETTE["wood_shadow"]), outline=rgba(PALETTE["outline"]))
    # Sofa backrest
    px_rect(d, 6, 8, 89, 23, rgba("#1e2d3f"), outline=rgba(PALETTE["outline"]))
    px_rect(d, 10, 10, 34, 21, rgba("#283c54"))
    px_rect(d, 36, 10, 59, 21, rgba("#283c54"))
    px_rect(d, 61, 10, 85, 21, rgba("#283c54"))
    # Teal accent throw pillow
    px_rect(d, 12, 16, 20, 23, rgba("#0f766e"), outline=rgba(PALETTE["outline"]))
    px_rect(d, 13, 17, 19, 19, rgba(PALETTE["teal"]))
    # Seat cushions
    px_rect(d, 10, 22, 85, 33, rgba("#2c4159"), outline=rgba(PALETTE["outline"]))
    px_rect(d, 12, 23, 34, 28, rgba("#364e6b"))
    px_rect(d, 36, 23, 59, 28, rgba("#364e6b"))
    px_rect(d, 61, 23, 83, 28, rgba("#364e6b"))
    # Armrests
    px_rect(d, 4, 15, 11, 34, rgba("#223247"), outline=rgba(PALETTE["outline"]))
    px_rect(d, 84, 15, 91, 34, rgba("#223247"), outline=rgba(PALETTE["outline"]))
    items["lounge_sofa"] = im

    # 9. Coffee table (64x36)
    im = Image.new("RGBA", (64, 36), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    px_rect(d, 5, 27, 59, 32, (4, 8, 15, 110))
    px_rect(d, 8, 22, 11, 29, rgba(PALETTE["wood_dark"]), outline=rgba(PALETTE["outline"]))
    px_rect(d, 52, 22, 55, 29, rgba(PALETTE["wood_dark"]), outline=rgba(PALETTE["outline"]))
    px_rect(d, 6, 8, 57, 21, rgba(PALETTE["wood"]), outline=rgba(PALETTE["outline"]))
    px_rect(d, 10, 11, 53, 18, rgba("#203a4f"))  # Smoked glass inset
    d.line([(13, 12), (26, 12)], fill=rgba("#5aa6c4", 120))
    px_rect(d, 6, 21, 57, 23, rgba(PALETTE["wood_shadow"]), outline=rgba(PALETTE["outline"]))
    # Ceramic mugs
    px_rect(d, 16, 13, 19, 16, rgba("#e2e8f0"), outline=rgba(PALETTE["outline"]))
    px_rect(d, 42, 14, 45, 17, rgba("#e2e8f0"), outline=rgba(PALETTE["outline"]))
    items["coffee_table"] = im

    # 10. Emergency console (128x48)
    im = Image.new("RGBA", (128, 48), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    px_rect(d, 4, 40, 124, 45, (4, 8, 15, 130))
    # Reinforced steel base with hazard trim
    px_rect(d, 6, 26, 121, 41, rgba("#1e2430"), outline=rgba(PALETTE["outline"]))
    for sx in range(8, 118, 10):
        px_rect(d, sx, 37, sx + 5, 39, rgba("#b45309"))
    # Console deck
    px_rect(d, 4, 17, 123, 27, rgba("#293140"), outline=rgba(PALETTE["outline"]))
    # Guarded red kill-switch module (center!)
    px_rect(d, 56, 19, 71, 25, rgba("#3f1515"), outline=rgba(PALETTE["red_hi"]))
    px_rect(d, 59, 20, 68, 24, rgba(PALETTE["red"]))
    d.point((61, 21), fill=rgba("#fecaca"))
    # Amber interlock toggles left/right
    for tx in (18, 24, 30, 96, 102, 108):
        px_rect(d, tx, 21, tx + 2, 23, rgba(PALETTE["amber"]))
    # Dual diagnostic warning screens
    px_rect(d, 14, 4, 48, 16, rgba("#151c27"), outline=rgba(PALETTE["outline"]))
    px_rect(d, 16, 6, 46, 14, rgba("#1e0e12"))
    d.line([(18, 12), (24, 10), (31, 11), (38, 8), (44, 9)], fill=rgba(PALETTE["amber_hi"]))
    px_rect(d, 79, 4, 113, 16, rgba("#151c27"), outline=rgba(PALETTE["outline"]))
    px_rect(d, 81, 6, 111, 14, rgba("#0c1c1a"))
    px_rect(d, 84, 8, 94, 12, rgba(PALETTE["emerald"]))
    px_rect(d, 97, 8, 108, 12, rgba(PALETTE["red"]))
    items["emergency_console"] = im

    # 11. Potted plant (32x48)
    im = Image.new("RGBA", (32, 48), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    px_rect(d, 8, 41, 24, 45, (4, 8, 15, 115))
    # Ceramic charcoal pot
    px_rect(d, 10, 30, 21, 42, rgba("#253042"), outline=rgba(PALETTE["outline"]))
    px_rect(d, 9, 28, 22, 31, rgba("#33445c"), outline=rgba(PALETTE["outline"]))
    px_rect(d, 11, 30, 20, 31, rgba("#3a2a1d"))  # Soil
    # Layered botanical leaves (natural muted green)
    leaves = [
        (14, 14, 17, 29, PALETTE["plant_dark"]),
        (7, 20, 15, 27, PALETTE["plant_mid"]),
        (17, 19, 25, 26, PALETTE["plant_mid"]),
        (10, 12, 16, 22, PALETTE["plant_mid"]),
        (16, 10, 22, 20, PALETTE["plant_hi"]),
        (12, 6, 19, 15, PALETTE["plant_hi"]),
        (14, 7, 17, 11, PALETTE["plant_tip"]),
    ]
    for lx0, ly0, lx1, ly1, col in leaves:
        d.ellipse([lx0, ly0, lx1, ly1], fill=rgba(col))
    im = _apply_outline(im, rgba(PALETTE["outline"]))
    items["potted_plant"] = im

    # 12. Floor lamp (32x48)
    im = Image.new("RGBA", (32, 48), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    # Subtle warm ambient halo (controlled, not neon!)
    d.ellipse([4, 3, 27, 26], fill=rgba(PALETTE["warm_light"], 26))
    d.ellipse([8, 6, 23, 21], fill=rgba(PALETTE["amber_hi"], 38))
    px_rect(d, 10, 41, 21, 44, (4, 8, 15, 110))
    # Weighted circular base
    px_rect(d, 11, 40, 20, 42, rgba("#334155"), outline=rgba(PALETTE["outline"]))
    # Slim brushed-metal stem
    px_rect(d, 15, 15, 16, 40, rgba("#64748b"), outline=rgba(PALETTE["outline"]))
    # Linen warm-amber shade
    d.polygon([(9, 16), (12, 7), (19, 7), (22, 16)], fill=rgba("#d9a959"), outline=rgba(PALETTE["outline"]))
    d.line([(12, 8), (19, 8)], fill=rgba(PALETTE["warm_light"]))
    d.line([(10, 15), (21, 15)], fill=rgba("#f59e0b"))
    items["floor_lamp"] = im

    # 13. Glass partition (32x48)
    im = Image.new("RGBA", (32, 48), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    px_rect(d, 1, 2, 30, 45, rgba("#1e445e", 130))
    d.line([(5, 41), (22, 6)], fill=rgba("#7ec4de", 95))
    d.line([(9, 41), (26, 6)], fill=rgba("#bae6fd", 65))
    # Aluminum mullions
    px_rect(d, 0, 0, 31, 3, rgba("#33445e"), outline=rgba(PALETTE["outline"]))
    px_rect(d, 0, 43, 31, 47, rgba("#25344b"), outline=rgba(PALETTE["outline"]))
    px_rect(d, 0, 0, 2, 47, rgba("#293954"), outline=rgba(PALETTE["outline"]))
    px_rect(d, 29, 0, 31, 47, rgba("#293954"), outline=rgba(PALETTE["outline"]))
    items["glass_partition"] = im

    # 14. Whiteboard (64x32 — fits cleanly inside 32px architectural wall row)
    im = Image.new("RGBA", (64, 32), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    px_rect(d, 3, 2, 60, 26, rgba("#dbe4f0"), outline=rgba("#475569"))
    px_rect(d, 5, 4, 58, 24, rgba("#e6edf5"))
    # Sketched architecture boxes & trendline
    px_rect(d, 9, 7, 20, 13, rgba("#cbd5e1"), outline=rgba("#3b82f6"))
    px_rect(d, 27, 7, 38, 13, rgba("#cbd5e1"), outline=rgba("#14b8a6"))
    d.line([(20, 10), (27, 10)], fill=rgba("#334155"))
    d.line([(9, 21), (18, 18), (26, 20), (36, 15), (46, 16), (54, 10)], fill=rgba("#0f766e"), width=1)
    # Sticky notes
    px_rect(d, 44, 6, 49, 10, rgba("#fcd34d"))
    px_rect(d, 51, 17, 56, 21, rgba("#fca5a5"))
    # Aluminum marker tray + markers
    px_rect(d, 8, 26, 55, 29, rgba("#64748b"), outline=rgba(PALETTE["outline"]))
    px_rect(d, 14, 25, 20, 26, rgba("#0f766e"))
    px_rect(d, 23, 25, 29, 26, rgba("#dc2626"))
    px_rect(d, 6, 30, 57, 31, (4, 8, 15, 95))
    items["whiteboard"] = im

    # 15. Office chair (32x36)
    im = Image.new("RGBA", (32, 36), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    px_rect(d, 9, 28, 22, 33, (4, 8, 15, 105))
    # Star caster base
    px_rect(d, 15, 25, 16, 30, rgba("#475569"))
    d.line([(10, 30), (21, 30)], fill=rgba("#334155"), width=2)
    # Seat cushion
    px_rect(d, 9, 18, 22, 24, rgba("#1e293b"), outline=rgba(PALETTE["outline"]))
    px_rect(d, 11, 19, 20, 21, rgba("#334155"))
    # Backrest
    px_rect(d, 10, 5, 21, 18, rgba("#1a2436"), outline=rgba(PALETTE["outline"]))
    px_rect(d, 12, 7, 19, 14, rgba("#283952"))
    px_rect(d, 12, 14, 19, 15, rgba("#14b8a6", 110))
    items["office_chair"] = im

    return items


# ---------------------------------------------------------------------------
# 40x28 HQ Floorplan & Tilemap Builder (ALL 11 required rooms!)
# ---------------------------------------------------------------------------
def build_tilemap(profiles: list[CharacterProfile]) -> dict[str, Any]:
    # 0 = blocked, 1 = walkable
    walkable: list[list[int]] = [[0 for _ in range(GRID_W)] for _ in range(GRID_H)]
    floor_layer: list[list[str]] = [["wall_solid" for _ in range(GRID_W)] for _ in range(GRID_H)]

    rooms: list[dict[str, Any]] = [
        # --- North Wing (interior y=1..7, south wall y=8) ---
        {
            "room_id": "market_intel",
            "label": "Market Intelligence Room",
            "backend_room_alias": "market_intel_room",
            "division": Division.MARKET_INTELLIGENCE.value,
            "bounds": {"x": 1, "y": 1, "w": 13, "h": 7},
            "floor_tile": "floor_trading_grid",
            "accent_color": "#14b8a6",
            "doors": [{"x": 6, "y": 8}, {"x": 7, "y": 8}],
            "waypoint": {"x": 7, "y": 4},
        },
        {
            "room_id": "master_command",
            "label": "Master Command Center",
            "backend_room_alias": "command_room",
            "division": Division.COMMAND.value,
            "bounds": {"x": 15, "y": 1, "w": 11, "h": 7},
            "floor_tile": "floor_command_marble",
            "accent_color": "#38bdf8",
            "doors": [{"x": 19, "y": 8}, {"x": 20, "y": 8}, {"x": 21, "y": 8}],
            "waypoint": {"x": 20, "y": 5},
        },
        {
            "room_id": "risk_management",
            "label": "Risk Management Room",
            "backend_room_alias": "risk_room",
            "division": Division.RISK_MANAGEMENT.value,
            "bounds": {"x": 27, "y": 1, "w": 12, "h": 7},
            "floor_tile": "floor_trading_grid",
            "accent_color": "#f59e0b",
            "doors": [{"x": 32, "y": 8}, {"x": 33, "y": 8}],
            "waypoint": {"x": 33, "y": 4},
        },
        # --- Middle Wing (interior y=12..17, north wall y=11, south wall y=18) ---
        {
            "room_id": "strategy_quant",
            "label": "Strategy & Quant Research Room",
            "backend_room_alias": "strategy_quant_room",
            "division": Division.STRATEGY_QUANT.value,
            "bounds": {"x": 1, "y": 12, "w": 14, "h": 6},
            "floor_tile": "floor_trading_grid",
            "accent_color": "#3b82f6",
            "doors": [{"x": 6, "y": 11}, {"x": 7, "y": 11}, {"x": 6, "y": 18}, {"x": 7, "y": 18}],
            "waypoint": {"x": 8, "y": 14},
        },
        {
            "room_id": "ml_lab",
            "label": "Machine Learning Lab",
            "backend_room_alias": "strategy_quant_room",
            "division": Division.STRATEGY_QUANT.value,
            "bounds": {"x": 16, "y": 12, "w": 7, "h": 6},
            "floor_tile": "floor_lab_clean",
            "accent_color": "#0ea5e9",
            "doors": [{"x": 19, "y": 11}, {"x": 19, "y": 18}],
            "waypoint": {"x": 19, "y": 15},
        },
        {
            "room_id": "server_room",
            "label": "Server Room",
            "backend_room_alias": None,
            "division": None,
            "bounds": {"x": 24, "y": 12, "w": 5, "h": 6},
            "floor_tile": "floor_server_raised",
            "accent_color": "#14b8a6",
            "doors": [{"x": 26, "y": 11}, {"x": 26, "y": 18}],
            "waypoint": {"x": 26, "y": 14},
        },
        {
            "room_id": "execution_desk",
            "label": "Execution Desk",
            "backend_room_alias": "execution_room",
            "division": Division.EXECUTION_MONITORING.value,
            "bounds": {"x": 30, "y": 12, "w": 9, "h": 6},
            "floor_tile": "floor_trading_grid",
            "accent_color": "#10b981",
            "doors": [{"x": 33, "y": 11}, {"x": 34, "y": 11}, {"x": 33, "y": 18}, {"x": 34, "y": 18}],
            "waypoint": {"x": 34, "y": 14},
        },
        # --- South Wing (interior y=22..26, north wall y=21) ---
        {
            "room_id": "qa_evaluation",
            "label": "QA & Evaluation Room",
            "backend_room_alias": "eval_qa_room",
            "division": Division.EVALUATION_QA.value,
            "bounds": {"x": 1, "y": 22, "w": 11, "h": 5},
            "floor_tile": "floor_trading_grid",
            "accent_color": "#e07a5f",
            "doors": [{"x": 5, "y": 21}, {"x": 6, "y": 21}],
            "waypoint": {"x": 5, "y": 24},
        },
        {
            "room_id": "meeting_room",
            "label": "Meeting Room",
            "backend_room_alias": "meeting_room",
            "division": None,
            "bounds": {"x": 13, "y": 22, "w": 9, "h": 5},
            "floor_tile": "floor_wood_lounge",
            "accent_color": "#94a3b8",
            "doors": [{"x": 16, "y": 21}, {"x": 17, "y": 21}],
            "waypoint": {"x": 17, "y": 22},
        },
        {
            "room_id": "lounge",
            "label": "Lounge",
            "backend_room_alias": None,
            "division": None,
            "bounds": {"x": 23, "y": 22, "w": 9, "h": 5},
            "floor_tile": "floor_wood_lounge",
            "accent_color": "#d97706",
            "doors": [{"x": 27, "y": 21}, {"x": 28, "y": 21}],
            "waypoint": {"x": 27, "y": 24},
        },
        {
            "room_id": "emergency_control",
            "label": "Emergency Control Room",
            "backend_room_alias": None,
            "division": None,
            "bounds": {"x": 33, "y": 22, "w": 6, "h": 5},
            "floor_tile": "floor_emergency_steel",
            "accent_color": "#dc2626",
            "doors": [{"x": 35, "y": 21}, {"x": 36, "y": 21}],
            "waypoint": {"x": 35, "y": 24},
        },
    ]

    # Mark structural walls around corridors
    for x in range(GRID_W):
        floor_layer[0][x] = "wall_solid"
        floor_layer[GRID_H - 1][x] = "wall_top"
    for y in range(GRID_H):
        floor_layer[y][0] = "wall_top"
        floor_layer[y][GRID_W - 1] = "wall_top"

    # Carve rooms
    for r in rooms:
        b = r["bounds"]
        for ty in range(b["y"], b["y"] + b["h"]):
            for tx in range(b["x"], b["x"] + b["w"]):
                walkable[ty][tx] = 1
                floor_layer[ty][tx] = r["floor_tile"]

    # Command room executive inlay carpet diamond accents
    for (ix, iy) in ((19, 4), (20, 4), (21, 4), (20, 3), (20, 5)):
        floor_layer[iy][ix] = "floor_command_inlay"

    # Emergency control hazard trim row directly in front of south-wall console
    for hx in range(33, 39):
        floor_layer[25][hx] = "floor_hazard_border"

    # Horizontal corridors (y=9..10 and y=19..20)
    for cy in (9, 10, 19, 20):
        for cx in range(1, GRID_W - 1):
            walkable[cy][cx] = 1
            floor_layer[cy][cx] = "floor_corridor_slate"

    # Interior horizontal partition walls (glazed segments on y=8, 11, 18, 21)
    for wy in (8, 11, 18, 21):
        for wx in range(1, GRID_W - 1):
            floor_layer[wy][wx] = "wall_glass_frame" if wx % 3 != 0 else "wall_solid"
    # Reinforced divider on emergency room front
    for wx in range(33, 39):
        floor_layer[21][wx] = "wall_solid"
    # Vertical room dividers get corner pilasters
    for vy in range(1, 9):
        for vx in (14, 26):
            floor_layer[vy][vx] = "wall_corner" if vy in (1, 8) else "wall_glass_frame"
    for vy in range(11, 19):
        for vx in (15, 23, 29):
            floor_layer[vy][vx] = "wall_corner" if vy in (11, 18) else "wall_glass_frame"
    for vy in range(21, 27):
        for vx in (12, 22, 32):
            floor_layer[vy][vx] = "wall_corner" if vy in (21, 26) else "wall_glass_frame"

    # Open all doorways cleanly
    for r in rooms:
        for door in r["doors"]:
            dx, dy = door["x"], door["y"]
            walkable[dy][dx] = 1
            floor_layer[dy][dx] = "wall_doorway"

    # Place furniture and 31 exact desks (blocking occupied tiles cleanly)
    furniture: list[dict[str, Any]] = []
    desks: dict[str, dict[str, Any]] = {}
    profile_by_id = {p.agent_id: p for p in profiles}

    def place_furniture(
        fid: str,
        sprite: str,
        room_id: str,
        tx: int,
        ty: int,
        tw: int,
        th: int,
        blocks: bool = True,
        layer: str = "furniture",
        metadata: dict[str, Any] | None = None,
    ) -> None:
        if blocks:
            for by in range(ty, ty + th):
                for bx in range(tx, tx + tw):
                    if 0 <= by < GRID_H and 0 <= bx < GRID_W:
                        walkable[by][bx] = 0
        furniture.append(
            {
                "furniture_id": fid,
                "sprite": sprite,
                "room_id": room_id,
                "x": tx,
                "y": ty,
                "w": tw,
                "h": th,
                "layer": layer,
                "blocks": blocks,
                "metadata": metadata or {},
            }
        )

    def place_desk(
        agent_id: str,
        room_id: str,
        tx: int,
        ty: int,
        tw: int = 2,
        sprite: str = "dual_monitor_desk",
        facing: str = "N",
        seat_dx: int = 0,
        seat_dy: int = 1,
    ) -> None:
        p = profile_by_id[agent_id]
        place_furniture(
            fid=p.desk_id,
            sprite=sprite,
            room_id=room_id,
            tx=tx,
            ty=ty,
            tw=tw,
            th=1,
            blocks=True,
            metadata={"agent_id": agent_id, "codename": p.codename, "desk_id": p.desk_id},
        )
        sx = tx + seat_dx
        sy = ty + seat_dy
        # Chair sprite sits visually on the seat tile (non-blocking so agent can sit/walk onto seat)
        furniture.append(
            {
                "furniture_id": f"chair_{p.desk_id}",
                "sprite": "office_chair",
                "room_id": room_id,
                "x": sx,
                "y": sy,
                "w": 1,
                "h": 1,
                "layer": "chairs",
                "blocks": False,
                "metadata": {"agent_id": agent_id},
            }
        )
        desks[agent_id] = {
            "x": sx,
            "y": sy,
            "facing": facing,
            "room_id": room_id,
            "desk_id": p.desk_id,
            "desk_tile_x": tx,
            "desk_tile_y": ty,
            "desk_width": tw,
            "backend_default_room": p.backend_default_room,
        }

    # --- Room 1: market_intel (A01..A08) ---
    place_furniture("mi_chart_w", "wall_chart_display", "market_intel", 2, 0, 3, 1, blocks=False, layer="wall")
    place_furniture("mi_board", "whiteboard", "market_intel", 6, 0, 2, 1, blocks=False, layer="wall")
    place_furniture("mi_chart_e", "wall_chart_display", "market_intel", 9, 0, 3, 1, blocks=False, layer="wall")
    for aid, dx in (("A01_SCOUT", 2), ("A02_WATCHER", 5), ("A03_VECTOR", 8), ("A04_MACRO", 11)):
        place_desk(aid, "market_intel", dx, 2, tw=2, sprite="dual_monitor_desk", facing="N", seat_dx=0, seat_dy=1)
    for aid, dx in (("A05_PULSE", 2), ("A06_CHRONOS", 5), ("A07_SENTINEL", 8), ("A08_ORBIT", 11)):
        place_desk(aid, "market_intel", dx, 5, tw=2, sprite="workstation_desk" if aid == "A06_CHRONOS" else "dual_monitor_desk", facing="N", seat_dx=0, seat_dy=1)
    place_furniture("mi_plant_nw", "potted_plant", "market_intel", 1, 1, 1, 1, blocks=True)
    place_furniture("mi_lamp_ne", "floor_lamp", "market_intel", 13, 1, 1, 1, blocks=True)

    # --- Room 2: master_command (M00_ATLAS) ---
    place_furniture("cmd_chart_center", "wall_chart_display", "master_command", 19, 0, 3, 1, blocks=False, layer="wall")
    place_furniture("cmd_board_w", "whiteboard", "master_command", 16, 0, 2, 1, blocks=False, layer="wall")
    place_furniture("cmd_chart_e", "wall_chart_display", "master_command", 22, 0, 3, 1, blocks=False, layer="wall")
    place_desk("M00_ATLAS", "master_command", 19, 3, tw=3, sprite="command_desk", facing="S", seat_dx=1, seat_dy=1)
    place_furniture("cmd_plant_nw", "potted_plant", "master_command", 15, 1, 1, 1, blocks=True)
    place_furniture("cmd_plant_ne", "potted_plant", "master_command", 25, 1, 1, 1, blocks=True)
    place_furniture("cmd_lamp_w", "floor_lamp", "master_command", 15, 6, 1, 1, blocks=True)
    place_furniture("cmd_lamp_e", "floor_lamp", "master_command", 25, 6, 1, 1, blocks=True)

    # --- Room 3: risk_management (C01..C05) ---
    place_furniture("risk_chart_center", "wall_chart_display", "risk_management", 31, 0, 3, 1, blocks=False, layer="wall")
    place_furniture("risk_board", "whiteboard", "risk_management", 35, 0, 2, 1, blocks=False, layer="wall")
    place_desk("C02_SCALE", "risk_management", 28, 2, tw=2, sprite="dual_monitor_desk", facing="N", seat_dx=0, seat_dy=1)
    place_desk("C01_AEGIS", "risk_management", 32, 2, tw=2, sprite="dual_monitor_desk", facing="S", seat_dx=1, seat_dy=1)
    place_desk("C03_ANCHOR", "risk_management", 36, 2, tw=2, sprite="workstation_desk", facing="N", seat_dx=0, seat_dy=1)
    place_desk("C04_BALANCE", "risk_management", 29, 5, tw=2, sprite="dual_monitor_desk", facing="N", seat_dx=0, seat_dy=1)
    place_desk("C05_MARGIN", "risk_management", 35, 5, tw=2, sprite="workstation_desk", facing="N", seat_dx=0, seat_dy=1)
    place_furniture("risk_plant_nw", "potted_plant", "risk_management", 27, 1, 1, 1, blocks=True)
    place_furniture("risk_lamp_se", "floor_lamp", "risk_management", 38, 7, 1, 1, blocks=True)

    # --- Room 4: strategy_quant (B01..B07, B09 — B08_NEURON is in ml_lab) ---
    place_furniture("sq_chart_w", "wall_chart_display", "strategy_quant", 2, 11, 3, 1, blocks=False, layer="wall")
    place_furniture("sq_board", "whiteboard", "strategy_quant", 10, 11, 2, 1, blocks=False, layer="wall")
    for aid, dx in (("B01_GHOST", 2), ("B02_PHANTOM", 5), ("B03_CANDLE", 8), ("B04_BLAZE", 11)):
        place_desk(aid, "strategy_quant", dx, 12, tw=2, sprite="dual_monitor_desk", facing="N", seat_dx=0, seat_dy=1)
    for aid, dx in (("B05_NOVA", 2), ("B06_HORIZON", 5), ("B07_REGIME", 8), ("B09_FUSION", 11)):
        place_desk(aid, "strategy_quant", dx, 15, tw=2, sprite="dual_monitor_desk" if aid in ("B05_NOVA", "B09_FUSION") else "workstation_desk", facing="N", seat_dx=0, seat_dy=1)
    place_furniture("sq_plant_ne", "potted_plant", "strategy_quant", 14, 12, 1, 1, blocks=True)
    place_furniture("sq_lamp_sw", "floor_lamp", "strategy_quant", 1, 17, 1, 1, blocks=True)

    # --- Room 5: ml_lab (B08_NEURON + GPU training racks) ---
    place_furniture("ml_board", "whiteboard", "ml_lab", 20, 11, 2, 1, blocks=False, layer="wall")
    place_furniture("ml_rack_1", "training_rack", "ml_lab", 16, 12, 1, 1, blocks=True)
    place_furniture("ml_rack_2", "training_rack", "ml_lab", 17, 12, 1, 1, blocks=True)
    place_furniture("ml_rack_3", "training_rack", "ml_lab", 22, 12, 1, 1, blocks=True)
    place_desk("B08_NEURON", "ml_lab", 18, 14, tw=2, sprite="dual_monitor_desk", facing="N", seat_dx=0, seat_dy=1)
    place_furniture("ml_lamp", "floor_lamp", "ml_lab", 16, 17, 1, 1, blocks=True)

    # --- Room 6: server_room (raised floor + server racks) ---
    for i, rx in enumerate((24, 25, 27, 28)):
        place_furniture(f"srv_rack_n{i}", "server_rack", "server_room", rx, 12, 1, 1, blocks=True)
    for i, rx in enumerate((24, 28)):
        place_furniture(f"srv_rack_s{i}", "server_rack", "server_room", rx, 16, 1, 1, blocks=True)

    # --- Room 7: execution_desk (D01..D04) ---
    place_furniture("exec_chart", "wall_chart_display", "execution_desk", 35, 11, 3, 1, blocks=False, layer="wall")
    place_desk("D01_STRIKE", "execution_desk", 31, 12, tw=2, sprite="dual_monitor_desk", facing="N", seat_dx=0, seat_dy=1)
    place_desk("D02_RADAR", "execution_desk", 35, 12, tw=2, sprite="dual_monitor_desk", facing="N", seat_dx=0, seat_dy=1)
    place_desk("D03_GUARD", "execution_desk", 31, 15, tw=2, sprite="workstation_desk", facing="N", seat_dx=0, seat_dy=1)
    place_desk("D04_SYNC", "execution_desk", 35, 15, tw=2, sprite="dual_monitor_desk", facing="N", seat_dx=0, seat_dy=1)
    place_furniture("exec_plant", "potted_plant", "execution_desk", 38, 12, 1, 1, blocks=True)

    # --- Room 8: qa_evaluation (E01..E04) ---
    place_furniture("qa_board", "whiteboard", "qa_evaluation", 2, 21, 2, 1, blocks=False, layer="wall")
    place_furniture("qa_chart", "wall_chart_display", "qa_evaluation", 8, 21, 3, 1, blocks=False, layer="wall")
    place_desk("E01_REPLAY", "qa_evaluation", 2, 22, tw=2, sprite="dual_monitor_desk", facing="N", seat_dx=0, seat_dy=1)
    place_desk("E02_METRIC", "qa_evaluation", 7, 22, tw=2, sprite="dual_monitor_desk", facing="N", seat_dx=0, seat_dy=1)
    place_desk("E03_SCRIBE", "qa_evaluation", 2, 25, tw=2, sprite="workstation_desk", facing="N", seat_dx=0, seat_dy=1)
    place_desk("E04_ARGUS", "qa_evaluation", 7, 25, tw=2, sprite="dual_monitor_desk", facing="S", seat_dx=1, seat_dy=1)
    place_furniture("qa_plant", "potted_plant", "qa_evaluation", 11, 22, 1, 1, blocks=True)

    # --- Room 9: meeting_room (conference table + 8 exact meeting seats) ---
    place_furniture("mtg_board", "whiteboard", "meeting_room", 13, 21, 2, 1, blocks=False, layer="wall")
    place_furniture("mtg_chart", "wall_chart_display", "meeting_room", 19, 21, 3, 1, blocks=False, layer="wall")
    place_furniture("war_room_table", "conference_table", "meeting_room", 15, 24, 4, 1, blocks=True)
    meeting_seats: list[dict[str, Any]] = []
    for idx, sx in enumerate((15, 16, 17, 18)):
        meeting_seats.append({"seat_index": idx, "x": sx, "y": 23, "facing": "S", "room_id": "meeting_room"})
        furniture.append(
            {
                "furniture_id": f"mtg_chair_n{idx}",
                "sprite": "office_chair",
                "room_id": "meeting_room",
                "x": sx,
                "y": 23,
                "w": 1,
                "h": 1,
                "layer": "chairs",
                "blocks": False,
                "metadata": {"meeting_seat": idx},
            }
        )
    for idx, sx in enumerate((15, 16, 17, 18), start=4):
        meeting_seats.append({"seat_index": idx, "x": sx, "y": 25, "facing": "N", "room_id": "meeting_room"})
        furniture.append(
            {
                "furniture_id": f"mtg_chair_s{idx}",
                "sprite": "office_chair",
                "room_id": "meeting_room",
                "x": sx,
                "y": 25,
                "w": 1,
                "h": 1,
                "layer": "chairs",
                "blocks": False,
                "metadata": {"meeting_seat": idx},
            }
        )
    place_furniture("mtg_plant", "potted_plant", "meeting_room", 21, 22, 1, 1, blocks=True)

    # --- Room 10: lounge (sofas, coffee table, plants, floor lamp) ---
    place_furniture("lng_sofa_n", "lounge_sofa", "lounge", 24, 22, 3, 1, blocks=True)
    place_furniture("lng_coffee", "coffee_table", "lounge", 25, 24, 2, 1, blocks=True)
    place_furniture("lng_sofa_s", "lounge_sofa", "lounge", 28, 25, 3, 1, blocks=True)
    place_furniture("lng_lamp", "floor_lamp", "lounge", 23, 22, 1, 1, blocks=True)
    place_furniture("lng_plant_ne", "potted_plant", "lounge", 31, 22, 1, 1, blocks=True)
    place_furniture("lng_plant_sw", "potted_plant", "lounge", 23, 26, 1, 1, blocks=True)

    # --- Room 11: emergency_control (hazard steel floor + emergency console bank) ---
    place_furniture("emg_board", "whiteboard", "emergency_control", 33, 21, 2, 1, blocks=False, layer="wall")
    place_furniture("emg_console", "emergency_console", "emergency_control", 34, 26, 4, 1, blocks=True)
    place_furniture("emg_lamp_w", "floor_lamp", "emergency_control", 33, 26, 1, 1, blocks=True)
    place_furniture("emg_lamp_e", "floor_lamp", "emergency_control", 38, 26, 1, 1, blocks=True)

    # Subtle corridor decorative planters & glass accents (keeping corridor spine clear!)
    place_furniture("cor_plant_nw", "potted_plant", "corridor", 1, 9, 1, 1, blocks=True)
    place_furniture("cor_plant_ne", "potted_plant", "corridor", 38, 9, 1, 1, blocks=True)
    place_furniture("cor_plant_sw", "potted_plant", "corridor", 1, 20, 1, 1, blocks=True)
    place_furniture("cor_plant_se", "potted_plant", "corridor", 38, 20, 1, 1, blocks=True)

    # Subtle floor decals/glass accents in corridor pillars
    place_furniture("cor_lamp_m1", "floor_lamp", "corridor", 14, 9, 1, 1, blocks=True)
    place_furniture("cor_lamp_m2", "floor_lamp", "corridor", 26, 9, 1, 1, blocks=True)

    return {
        "schema_version": "1.0.0",
        "map_id": "nexus_hq_v1",
        "name": "NEXUS Quantitative Trading HQ",
        "projection": "oblique_2_5d",
        "grid_width": GRID_W,
        "grid_height": GRID_H,
        "tile_size": TILE_SIZE,
        "world_width_px": GRID_W * TILE_SIZE,
        "world_height_px": GRID_H * TILE_SIZE,
        "corridor_spawn": {"x": 20, "y": 9},
        "corridors": [
            {"id": "corridor_north", "x": 1, "y": 9, "w": 38, "h": 2},
            {"id": "corridor_south", "x": 1, "y": 19, "w": 38, "h": 2},
        ],
        "floor_tiles": floor_layer,
        "walkable": walkable,
        "rooms": rooms,
        "desks": desks,
        "meeting_seats": meeting_seats,
        "furniture": furniture,
    }


# ---------------------------------------------------------------------------
# BFS / A* Reachability & Integrity Verification
# ---------------------------------------------------------------------------
def verify_reachability(tilemap: dict[str, Any]) -> dict[str, Any]:
    walkable = tilemap["walkable"]
    gw = tilemap["grid_width"]
    gh = tilemap["grid_height"]
    sx = tilemap["corridor_spawn"]["x"]
    sy = tilemap["corridor_spawn"]["y"]
    assert walkable[sy][sx] == 1, f"Corridor spawn ({sx}, {sy}) is blocked!"

    visited: set[tuple[int, int]] = {(sx, sy)}
    q: deque[tuple[int, int]] = deque([(sx, sy)])
    while q:
        cx, cy = q.popleft()
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nx, ny = cx + dx, cy + dy
            if 0 <= nx < gw and 0 <= ny < gh and walkable[ny][nx] == 1 and (nx, ny) not in visited:
                visited.add((nx, ny))
                q.append((nx, ny))

    missing_desks: list[str] = []
    for agent_id, desk in tilemap["desks"].items():
        coord = (desk["x"], desk["y"])
        if walkable[coord[1]][coord[0]] != 1 or coord not in visited:
            missing_desks.append(f"{agent_id}@{coord}")

    missing_seats: list[str] = []
    for seat in tilemap["meeting_seats"]:
        coord = (seat["x"], seat["y"])
        if walkable[coord[1]][coord[0]] != 1 or coord not in visited:
            missing_seats.append(f"seat_{seat['seat_index']}@{coord}")

    missing_rooms: list[str] = []
    for r in tilemap["rooms"]:
        wp = (r["waypoint"]["x"], r["waypoint"]["y"])
        if walkable[wp[1]][wp[0]] != 1 or wp not in visited:
            missing_rooms.append(f"{r['room_id']}@{wp}")

    if missing_desks or missing_seats or missing_rooms:
        raise RuntimeError(
            f"Reachability verification failed! desks={missing_desks}, seats={missing_seats}, rooms={missing_rooms}"
        )

    return {
        "origin": [sx, sy],
        "total_walkable_tiles": sum(sum(row) for row in walkable),
        "reachable_tiles": len(visited),
        "reachable_desks": len(tilemap["desks"]),
        "reachable_meeting_seats": len(tilemap["meeting_seats"]),
        "reachable_rooms": len(tilemap["rooms"]),
    }


def verify_animation_motion(sheet: Image.Image, agent_id: str) -> None:
    for row_idx, (anim_name, frame_count, _fps, _loop) in enumerate(ANIMATION_SPECS):
        prev_bytes: bytes | None = None
        for col_idx in range(frame_count):
            crop = sheet.crop(
                (col_idx * CELL_W, row_idx * CELL_H, (col_idx + 1) * CELL_W, (row_idx + 1) * CELL_H)
            )
            bbox = crop.getbbox()
            if bbox is None:
                raise RuntimeError(f"Empty animation frame: {agent_id} {anim_name}[{col_idx}]")
            raw = crop.tobytes()
            if prev_bytes is not None and raw == prev_bytes:
                raise RuntimeError(f"Static duplicate consecutive frame: {agent_id} {anim_name}[{col_idx}]")
            prev_bytes = raw


def render_preview_composites(
    preview_dir: Path,
    tilemap: dict[str, Any],
    tiles: dict[str, Image.Image],
    furniture: dict[str, Image.Image],
    sheets: dict[str, Image.Image],
    avatars: dict[str, Image.Image],
    profiles: list[CharacterProfile],
) -> None:
    preview_dir.mkdir(parents=True, exist_ok=True)
    # 1. Full HQ composite preview
    hq = Image.new("RGBA", (GRID_W * TILE_SIZE, GRID_H * TILE_SIZE), rgba(PALETTE["void"]))
    for ty in range(GRID_H):
        for tx in range(GRID_W):
            t_key = tilemap["floor_tiles"][ty][tx]
            hq.alpha_composite(tiles[t_key], (tx * TILE_SIZE, ty * TILE_SIZE))

    # Wall mounted layer
    for f in tilemap["furniture"]:
        if f["layer"] == "wall":
            spr = furniture[f["sprite"]]
            px = f["x"] * TILE_SIZE + (f["w"] * TILE_SIZE - spr.width) // 2
            py = f["y"] * TILE_SIZE + (f["h"] * TILE_SIZE - spr.height)
            hq.alpha_composite(spr, (px, py))

    # Chairs layer
    for f in tilemap["furniture"]:
        if f["layer"] == "chairs":
            spr = furniture[f["sprite"]]
            px = f["x"] * TILE_SIZE + (TILE_SIZE - spr.width) // 2
            py = f["y"] * TILE_SIZE + (TILE_SIZE - spr.height) - 2
            hq.alpha_composite(spr, (px, py))

    # Y-sorted furniture + agents at their desks
    drawables: list[tuple[int, Image.Image, int, int]] = []
    for f in tilemap["furniture"]:
        if f["layer"] == "furniture":
            spr = furniture[f["sprite"]]
            px = f["x"] * TILE_SIZE + (f["w"] * TILE_SIZE - spr.width) // 2
            py = (f["y"] + f["h"]) * TILE_SIZE - spr.height
            drawables.append(((f["y"] + f["h"]) * TILE_SIZE, spr, px, py))

    for agent_id, desk in tilemap["desks"].items():
        # Pick typing frame 0 for lively preview
        row_idx = next(i for i, spec in enumerate(ANIMATION_SPECS) if spec[0] == "typing")
        frame = sheets[agent_id].crop((0, row_idx * CELL_H, CELL_W, (row_idx + 1) * CELL_H))
        px = desk["x"] * TILE_SIZE + (TILE_SIZE - CELL_W) // 2
        py = (desk["y"] + 1) * TILE_SIZE - CELL_H + 4
        drawables.append(((desk["y"] + 1) * TILE_SIZE + 2, frame, px, py))

    for _, spr, px, py in sorted(drawables, key=lambda t: t[0]):
        hq.alpha_composite(spr, (px, py))

    hq.save(preview_dir / "hq_preview.png")

    # 2. Avatars contact sheet (8 cols x 4 rows, 2x scaled crisp nearest)
    cols = 8
    rows = 4
    pad = 8
    cell = AVATAR_SIZE * 2
    av_sheet = Image.new("RGBA", (cols * (cell + pad) + pad, rows * (cell + pad) + pad), rgba(PALETTE["void"]))
    for i, p in enumerate(profiles):
        av = avatars[p.agent_id].resize((cell, cell), Image.Resampling.NEAREST)
        cx = pad + (i % cols) * (cell + pad)
        cy = pad + (i // cols) * (cell + pad)
        av_sheet.alpha_composite(av, (cx, cy))
    av_sheet.save(preview_dir / "avatars_preview.png")

    # 3. Hero character animation strip (M00_ATLAS, C01_AEGIS, B08_NEURON, D01_STRIKE)
    hero_ids = ["M00_ATLAS", "C01_AEGIS", "B08_NEURON", "D01_STRIKE"]
    strip = Image.new("RGBA", (len(hero_ids) * ATLAS_W, ATLAS_H), rgba(PALETTE["void"]))
    for i, aid in enumerate(hero_ids):
        strip.alpha_composite(sheets[aid], (i * ATLAS_W, 0))
    strip.save(preview_dir / "hero_sheets_preview.png")


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate deterministic NEXUS Virtual Office pixel-art assets.")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="Deterministic RNG seed (default: 2026).")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=REPO_ROOT / "frontend" / "public" / "office-assets",
        help="Target output directory.",
    )
    parser.add_argument(
        "--preview-dir",
        type=Path,
        default=None,
        help="Optional directory to write composite HQ/avatar preview PNGs outside public assets.",
    )
    args = parser.parse_args()

    out_dir: Path = args.output_dir
    chars_dir = out_dir / "characters"
    avatars_dir = out_dir / "avatars"
    tiles_dir = out_dir / "tiles"
    furn_dir = out_dir / "furniture"
    for d in (chars_dir, avatars_dir, tiles_dir, furn_dir):
        d.mkdir(parents=True, exist_ok=True)

    profiles = build_character_profiles(args.seed)
    assert len(profiles) == 31, f"Expected 31 roster agents, got {len(profiles)}"

    # Generate & save character spritesheets + metadata JSON + avatars
    sheets: dict[str, Image.Image] = {}
    avatars: dict[str, Image.Image] = {}
    manifest_characters: list[dict[str, Any]] = []
    for profile in profiles:
        sheet, meta = build_character_spritesheet(profile)
        verify_animation_motion(sheet, profile.agent_id)
        sheet_path = chars_dir / f"{profile.agent_id}.png"
        meta_path = chars_dir / f"{profile.agent_id}.json"
        sheet.save(sheet_path, format="PNG", optimize=False)
        meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
        sheets[profile.agent_id] = sheet

        avatar = render_avatar(profile)
        avatar_path = avatars_dir / f"{profile.agent_id}.png"
        avatar.save(avatar_path, format="PNG", optimize=False)
        avatars[profile.agent_id] = avatar

        manifest_characters.append(
            {
                "agent_id": profile.agent_id,
                "codename": profile.codename,
                "name": profile.name,
                "division": profile.division,
                "desk_id": profile.desk_id,
                "room_id": profile.office_room_id,
                "backend_default_room": profile.backend_default_room,
                "is_critical": profile.is_critical,
                "uses_llm": profile.uses_llm,
                "sprite_sheet": f"/office-assets/characters/{profile.agent_id}.png",
                "sprite_metadata": f"/office-assets/characters/{profile.agent_id}.json",
                "avatar": f"/office-assets/avatars/{profile.agent_id}.png",
                "sheet_width": ATLAS_W,
                "sheet_height": ATLAS_H,
                "cell_width": CELL_W,
                "cell_height": CELL_H,
                "avatar_width": AVATAR_SIZE,
                "avatar_height": AVATAR_SIZE,
                "clothing": profile.clothing,
                "accent_color": profile.accent_color,
                "roster_accent_color": profile.roster_accent_color,
                "accessories": list(profile.accessories),
            }
        )

    # Generate & save tiles
    tiles = build_tiles(args.seed)
    manifest_tiles: dict[str, dict[str, Any]] = {}
    for key, tile_img in sorted(tiles.items()):
        p = tiles_dir / f"{key}.png"
        tile_img.save(p, format="PNG", optimize=False)
        manifest_tiles[key] = {
            "path": f"/office-assets/tiles/{key}.png",
            "width": tile_img.width,
            "height": tile_img.height,
        }

    # Generate & save furniture
    furniture_imgs = build_furniture(args.seed)
    manifest_furniture: dict[str, dict[str, Any]] = {}
    for key, furn_img in sorted(furniture_imgs.items()):
        p = furn_dir / f"{key}.png"
        furn_img.save(p, format="PNG", optimize=False)
        manifest_furniture[key] = {
            "path": f"/office-assets/furniture/{key}.png",
            "width": furn_img.width,
            "height": furn_img.height,
        }

    # Generate & verify tilemap
    tilemap = build_tilemap(profiles)
    reachability = verify_reachability(tilemap)
    tilemap["reachability_check"] = reachability
    tilemap_path = out_dir / "tilemap.json"
    tilemap_path.write_text(json.dumps(tilemap, indent=2) + "\n", encoding="utf-8")

    # Credits / license provenance
    credits = {
        "project": "NEXUS AI Quantitative Trading Terminal",
        "license": "Proprietary / Project-Original MIT-compatible",
        "generator": GENERATOR_NAME,
        "generator_version": GENERATOR_VERSION,
        "seed": args.seed,
        "generated_at_utc": GENERATED_TIMESTAMP_UTC,
        "third_party_assets_used": False,
        "external_downloads": [],
        "copyright_holders": ["NEXUS Project Contributors"],
        "notes": (
            "100% original procedural pixel-art assets generated locally by "
            "scripts/generate_office_assets.py using Pillow. Zero copyrighted sprites, "
            "zero external texture downloads, zero unlicensed font bitmaps."
        ),
    }
    (out_dir / "credits.json").write_text(json.dumps(credits, indent=2) + "\n", encoding="utf-8")

    # Asset counts
    png_count = len(sheets) + len(avatars) + len(tiles) + len(furniture_imgs)
    json_count = len(sheets) + 3  # per-character json + tilemap + manifest + credits
    total_assets = png_count + json_count

    manifest = {
        "schema_version": "1.0.0",
        "generator": GENERATOR_NAME,
        "generator_version": GENERATOR_VERSION,
        "seed": args.seed,
        "generated_at_utc": GENERATED_TIMESTAMP_UTC,
        "license": credits["license"],
        "projection": tilemap["projection"],
        "tile_size": TILE_SIZE,
        "grid_width": GRID_W,
        "grid_height": GRID_H,
        "sprite_atlas": {
            "cell_width": CELL_W,
            "cell_height": CELL_H,
            "columns": ATLAS_COLS,
            "rows": ATLAS_ROWS,
            "width": ATLAS_W,
            "height": ATLAS_H,
            "total_frames_per_character": sum(fc for _, fc, _, _ in ANIMATION_SPECS),
        },
        "animation_keys": [spec[0] for spec in ANIMATION_SPECS],
        "frame_counts": {spec[0]: spec[1] for spec in ANIMATION_SPECS},
        "animation_fps": {spec[0]: spec[2] for spec in ANIMATION_SPECS},
        "animation_loop": {spec[0]: spec[3] for spec in ANIMATION_SPECS},
        "palette": {
            "void": PALETTE["void"],
            "charcoal": PALETTE["charcoal"],
            "slate": PALETTE["slate"],
            "teal": PALETTE["teal"],
            "blue": PALETTE["blue"],
            "wood": PALETTE["wood"],
            "amber": PALETTE["amber"],
            "emerald": PALETTE["emerald"],
            "red": PALETTE["red"],
        },
        "room_ids": [r["room_id"] for r in tilemap["rooms"]],
        "rooms": [
            {
                "room_id": r["room_id"],
                "label": r["label"],
                "backend_room_alias": r["backend_room_alias"],
                "floor_tile": r["floor_tile"],
                "accent_color": r["accent_color"],
                "bounds": r["bounds"],
            }
            for r in tilemap["rooms"]
        ],
        "tilemap": "/office-assets/tilemap.json",
        "credits": "/office-assets/credits.json",
        "characters": manifest_characters,
        "tiles": manifest_tiles,
        "furniture": manifest_furniture,
        "counts": {
            "character_sheets": len(sheets),
            "character_metadata_jsons": len(sheets),
            "avatars": len(avatars),
            "tiles": len(tiles),
            "furniture": len(furniture_imgs),
            "rooms": len(tilemap["rooms"]),
            "desks": len(tilemap["desks"]),
            "meeting_seats": len(tilemap["meeting_seats"]),
            "png_files": png_count,
            "json_files": json_count,
        },
        "total_assets": total_assets,
        "reachability_check": reachability,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    if args.preview_dir is not None:
        render_preview_composites(args.preview_dir, tilemap, tiles, furniture_imgs, sheets, avatars, profiles)

    print(
        f"NEXUS Office Assets generated OK | seed={args.seed} | "
        f"chars={len(sheets)} | avatars={len(avatars)} | tiles={len(tiles)} | "
        f"furniture={len(furniture_imgs)} | rooms={len(tilemap['rooms'])} | "
        f"total_assets={total_assets} | png={png_count} | json={json_count} | "
        f"reachable_desks={reachability['reachable_desks']}/31 | "
        f"reachable_seats={reachability['reachable_meeting_seats']}/8 | "
        f"reachable_tiles={reachability['reachable_tiles']}/{reachability['total_walkable_tiles']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

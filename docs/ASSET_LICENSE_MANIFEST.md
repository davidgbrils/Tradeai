# ASSET_LICENSE_MANIFEST.md — NEXUS Virtual Office Assets

> **License Classification:** Proprietary / Project-Original MIT-compatible
> **Generator:** `nexus-procedural-pixel-studio` v`1.0.0` (`scripts/generate_office_assets.py`)
> **Deterministic Seed:** `2026`
> **Third-Party Assets Used:** **None (`0`)** — zero external downloads, zero copied sprites, zero third-party bitmap fonts.

---

## 1. Provenance & Compliance Statement

All Virtual Office visual assets under `frontend/public/office-assets/` are **100% originally authored and procedurally rendered** locally in Python using Pillow (`PIL.Image` / `PIL.ImageDraw`). Running `scripts/generate_office_assets.py` requires **zero network access** and reproduces byte-identical PNG sprites and JSON metadata from the same seed (`seed=2026`) and Pillow version.

No copyrighted characters, commercial tilesets, scraped game sprites, or external asset packs were copied, traced, remixed, or downloaded.

Machine-readable provenance is emitted alongside the assets in:
- `frontend/public/office-assets/credits.json`
- `frontend/public/office-assets/manifest.json`

---

## 2. Asset Inventory Summary

| Category | Directory / File | Count | Format | Dimensions |
| --- | --- | ---: | --- | --- |
| Character Sprite Sheets | `frontend/public/office-assets/characters/{agent_id}.png` | 31 | PNG (`RGBA`) | `128 × 720` px (`4 × 15` grid, `32 × 48` cell) |
| Character Atlas Metadata | `frontend/public/office-assets/characters/{agent_id}.json` | 31 | JSON (PixiJS) | 50 frames across 15 animations |
| Bust Portrait Avatars | `frontend/public/office-assets/avatars/{agent_id}.png` | 31 | PNG (`RGBA`) | `48 × 48` px |
| Architectural Floor & Wall Tiles | `frontend/public/office-assets/tiles/*.png` | 14 | PNG (`RGBA`) | `32 × 32` px |
| Furniture & Prop Sprites | `frontend/public/office-assets/furniture/*.png` | 15 | PNG (`RGBA`) | `32–128 × 32–64` px (see Section 4) |
| HQ Floorplan & Pathfinding Grid | `frontend/public/office-assets/tilemap.json` | 1 | JSON | `40 × 28` tiles (`1280 × 896` px world) |
| Asset Registry | `frontend/public/office-assets/manifest.json` | 1 | JSON | Complete schema & counts |
| License & Provenance | `frontend/public/office-assets/credits.json` | 1 | JSON | MIT-compatible declaration |
| **Total Generated Assets** | `frontend/public/office-assets/**` | **125** | **91 PNG + 34 JSON** | — |

---

## 3. Architectural Tile Assets (`tiles/*.png`, `32 × 32` px)

| Asset Key | Path | Purpose | License |
| --- | --- | --- | --- |
| `floor_command_marble` | `/office-assets/tiles/floor_command_marble.png` | Master Command Center floor | Project-Original MIT-compatible |
| `floor_command_inlay` | `/office-assets/tiles/floor_command_inlay.png` | Executive diamond inlay accent (`master_command`) | Project-Original MIT-compatible |
| `floor_trading_grid` | `/office-assets/tiles/floor_trading_grid.png` | Trading, research, risk, execution & QA floor | Project-Original MIT-compatible |
| `floor_wood_lounge` | `/office-assets/tiles/floor_wood_lounge.png` | Warm wood plank floor (`lounge`, `meeting_room`) | Project-Original MIT-compatible |
| `floor_server_raised` | `/office-assets/tiles/floor_server_raised.png` | Perforated raised-floor tile (`server_room`) | Project-Original MIT-compatible |
| `floor_lab_clean` | `/office-assets/tiles/floor_lab_clean.png` | Clean brushed slate panel (`ml_lab`) | Project-Original MIT-compatible |
| `floor_emergency_steel` | `/office-assets/tiles/floor_emergency_steel.png` | Treadplate steel floor (`emergency_control`) | Project-Original MIT-compatible |
| `floor_hazard_border` | `/office-assets/tiles/floor_hazard_border.png` | Hazard-stripe perimeter trim (`emergency_control`) | Project-Original MIT-compatible |
| `floor_corridor_slate` | `/office-assets/tiles/floor_corridor_slate.png` | North & south horizontal corridor spines | Project-Original MIT-compatible |
| `wall_solid` | `/office-assets/tiles/wall_solid.png` | Solid extruded slate wall segment | Project-Original MIT-compatible |
| `wall_top` | `/office-assets/tiles/wall_top.png` | Perimeter outer wall cap | Project-Original MIT-compatible |
| `wall_glass_frame` | `/office-assets/tiles/wall_glass_frame.png` | Glazed aluminum room divider | Project-Original MIT-compatible |
| `wall_doorway` | `/office-assets/tiles/wall_doorway.png` | Walkable steel doorway threshold | Project-Original MIT-compatible |
| `wall_corner` | `/office-assets/tiles/wall_corner.png` | Structural pilaster corner pillar | Project-Original MIT-compatible |

---

## 4. Furniture & Prop Assets (`furniture/*.png`)

| Asset Key | Dimensions | Path | License |
| --- | --- | --- | --- |
| `workstation_desk` | `64 × 48` px | `/office-assets/furniture/workstation_desk.png` | Project-Original MIT-compatible |
| `dual_monitor_desk` | `64 × 48` px | `/office-assets/furniture/dual_monitor_desk.png` | Project-Original MIT-compatible |
| `command_desk` | `96 × 56` px | `/office-assets/furniture/command_desk.png` | Project-Original MIT-compatible |
| `wall_chart_display` | `96 × 32` px | `/office-assets/furniture/wall_chart_display.png` | Project-Original MIT-compatible |
| `server_rack` | `32 × 64` px | `/office-assets/furniture/server_rack.png` | Project-Original MIT-compatible |
| `training_rack` | `32 × 64` px | `/office-assets/furniture/training_rack.png` | Project-Original MIT-compatible |
| `conference_table` | `128 × 48` px | `/office-assets/furniture/conference_table.png` | Project-Original MIT-compatible |
| `lounge_sofa` | `96 × 48` px | `/office-assets/furniture/lounge_sofa.png` | Project-Original MIT-compatible |
| `coffee_table` | `64 × 36` px | `/office-assets/furniture/coffee_table.png` | Project-Original MIT-compatible |
| `emergency_console` | `128 × 48` px | `/office-assets/furniture/emergency_console.png` | Project-Original MIT-compatible |
| `potted_plant` | `32 × 48` px | `/office-assets/furniture/potted_plant.png` | Project-Original MIT-compatible |
| `floor_lamp` | `32 × 48` px | `/office-assets/furniture/floor_lamp.png` | Project-Original MIT-compatible |
| `glass_partition` | `32 × 48` px | `/office-assets/furniture/glass_partition.png` | Project-Original MIT-compatible |
| `whiteboard` | `64 × 32` px | `/office-assets/furniture/whiteboard.png` | Project-Original MIT-compatible |
| `office_chair` | `32 × 36` px | `/office-assets/furniture/office_chair.png` | Project-Original MIT-compatible |

---

## 5. Character Assets (31 Roster Agents — 1:1 with `backend/nexus/agents/roster.py`)

All 31 permanent NEXUS agents (`M00_ATLAS` + 30 specialists across 6 divisions) each have:
- `characters/{agent_id}.png` (`128 × 720` px)
- `characters/{agent_id}.json` (PixiJS spritesheet frame map + modular character traits)
- `avatars/{agent_id}.png` (`48 × 48` px)

Groups:
- **Command (1):** `M00_ATLAS`
- **Market Intelligence (8):** `A01_SCOUT`, `A02_WATCHER`, `A03_VECTOR`, `A04_MACRO`, `A05_PULSE`, `A06_CHRONOS`, `A07_SENTINEL`, `A08_ORBIT`
- **Strategy & Quant (9):** `B01_GHOST`, `B02_PHANTOM`, `B03_CANDLE`, `B04_BLAZE`, `B05_NOVA`, `B06_HORIZON`, `B07_REGIME`, `B08_NEURON`, `B09_FUSION`
- **Risk Management (5):** `C01_AEGIS`, `C02_SCALE`, `C03_ANCHOR`, `C04_BALANCE`, `C05_MARGIN`
- **Execution & Monitoring (4):** `D01_STRIKE`, `D02_RADAR`, `D03_GUARD`, `D04_SYNC`
- **Evaluation & QA (4):** `E01_REPLAY`, `E02_METRIC`, `E03_SCRIBE`, `E04_ARGUS`

---

## 6. Verification Checksums (Sample, `seed=2026`)

```text
SHA256 manifest.json:              fad7d7997494a483
SHA256 tilemap.json:               7a77ea8e2bcae666
SHA256 credits.json:               24624e9e0a940de4
SHA256 characters/M00_ATLAS.png:   64e22635476b574c
SHA256 avatars/M00_ATLAS.png:      4ede64cfcc33e23d
```

---

## 7. Dependencies & Regeneration

Only Python 3.11+ and `Pillow` (already included in `backend/.venv`) are required to regenerate the full asset pack:

```bash
backend/.venv/bin/python scripts/generate_office_assets.py
```

Optional preview contact sheets can be rendered to a scratch directory without polluting `frontend/public/office-assets/`:

```bash
backend/.venv/bin/python scripts/generate_office_assets.py --preview-dir /tmp/nexus_office_preview
```

Any change to `backend/nexus/agents/roster.py` automatically stays synchronized on regeneration because `scripts/generate_office_assets.py` imports `AGENT_ROSTER` directly.

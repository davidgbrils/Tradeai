# VIRTUAL_OFFICE.md — NEXUS Virtual Office HQ Asset & Layout Guide

> **Style:** Crisp 2.5D Oblique Pixel-Art Quantitative Trading Headquarters
> **World Dimensions:** `40 × 28` tiles (`32 × 32` px base tile = `1280 × 896` px logical world)
> **Asset Root:** `frontend/public/office-assets/`
> **Source of Truth for Agents:** `backend/nexus/agents/roster.py` (`M00_ATLAS` + 30 specialists = **31 characters**)

---

## 1. Visual Design System

The Virtual Office matches NEXUS's institutional dark quantitative trading terminal aesthetic with controlled warm/cool lighting — deliberately avoiding neon overload and purple-on-dark gradients.

| Role | Token | Hex | Usage |
| --- | --- | --- | --- |
| Void / Canvas Background | `void` | `#0b111c` | Backdrop, portrait framing, shadow anchors |
| Charcoal Base | `charcoal` | `#111827` | Desk mats, rack chassis, shadows |
| Slate Surface | `slate` | `#1f2c42` | Architectural walls, partitions, floor bevels |
| Teal Accent | `teal` | `#14b8a6` | Market Intelligence, doorway strips, subtle UI highlights |
| Muted Blue | `blue` | `#3b82f6` | Strategy & Quant division, chart overlays |
| Sky Blue | `sky` | `#38bdf8` | Command (`M00_ATLAS`) & ML Lab cooling rails |
| Warm Wood | `wood` | `#8b6240` | Executive desktops, conference table, lounge/meeting flooring |
| Amber / Gold | `amber` | `#f59e0b` | Risk Management, warm lamps, critical safety pips |
| Emerald | `emerald` | `#10b981` | Execution Desk, bullish chart pixels, completed checkmarks |
| Coral / Terracotta | `coral` | `#e07a5f` | QA & Evaluation division accent (zero purple) |
| Emergency Red | `red` | `#dc2626` | Emergency kill-switch console, hazard border, error badges |

> **Critical Safety Indicator:** Only the 5 safety-critical non-disableable agents (`M00_ATLAS`, `C01_AEGIS`, `D01_STRIKE`, `D02_RADAR`, `E04_ARGUS`) carry an amber diamond security pip in the top-right corner of their `48 × 48` bust avatar and a gold lapel pin on blazer sprites.

---

## 2. Procedural Asset Pipeline

```text
backend/nexus/agents/roster.py (AGENT_ROSTER: 31 agents)
              │
              ▼
scripts/generate_office_assets.py  (seed=2026, Pillow RGBA integer pixel drawing)
              ├──► characters/{agent_id}.png   (128×720 atlas, 4 cols × 15 rows)
              ├──► characters/{agent_id}.json  (PixiJS Spritesheet JSON + modular traits)
              ├──► avatars/{agent_id}.png      (48×48 framed bust portrait)
              ├──► tiles/*.png                 (14 seamless 32×32 tiles)
              ├──► furniture/*.png             (15 extruded 2.5D props)
              ├──► tilemap.json                (40×28 map, walkable matrix, desks, seats)
              ├──► manifest.json               (full registry, frame specs, counts)
              └──► credits.json                (original procedural license)
```

### Regeneration Command

```bash
cd /home/antigravity/davidgbrils/Tradeai
backend/.venv/bin/python scripts/generate_office_assets.py
```

The script enforces three built-in quality assertions before succeeding:
1. Exactly 31 roster characters generated from `AGENT_ROSTER`.
2. Every animation frame is non-empty and consecutive frames differ (zero static duplicate frames).
3. BFS reachability from corridor spawn `(20, 9)` reaches **100%** of desk seat tiles (`31/31`), meeting seats (`8/8`), room waypoints (`11/11`), and walkable tiles (`703/703`).

---

## 3. 11-Room HQ Floorplan (`tilemap.json`)

The map uses two full-width horizontal corridors (`corridor_north` at `y=9..10` and `corridor_south` at `y=19..20`) joining three architectural wings. Every interior room connects through walkable `wall_doorway` thresholds.

```text
Row  0.. 8  [ market_intel (1,1 13x7) ] | [ master_command (15,1 11x7) ] | [ risk_management (27,1 12x7) ]
Row  9..10  =========================== corridor_north (x=1..38, y=9..10) ===============================
Row 11..18  [ strategy_quant (1,12 14x6) ] | [ ml_lab (16,12 7x6) ] | [server] | [ execution_desk (30,12 9x6) ]
Row 19..20  =========================== corridor_south (x=1..38, y=19..20) ==============================
Row 21..27  [ qa_evaluation (1,22 11x5) ] | [ meeting_room (13,22 9x5) ] | [ lounge (23,22 9x5) ] | [emg]
```

| # | `room_id` | Label | Bounds (`x, y, w, h`) | Floor Tile | Backend Alias | Assigned Residents |
| ---: | --- | --- | --- | --- | --- | --- |
| 1 | `master_command` | Master Command Center | `15, 1, 11, 7` | `floor_command_marble` + `floor_command_inlay` | `command_room` | `M00_ATLAS` |
| 2 | `market_intel` | Market Intelligence Room | `1, 1, 13, 7` | `floor_trading_grid` | `market_intel_room` | `A01`–`A08` (8 desks) |
| 3 | `strategy_quant` | Strategy & Quant Research Room | `1, 12, 14, 6` | `floor_trading_grid` | `strategy_quant_room` | `B01`–`B07`, `B09` (8 desks) |
| 4 | `risk_management` | Risk Management Room | `27, 1, 12, 7` | `floor_trading_grid` | `risk_room` | `C01`–`C05` (5 desks) |
| 5 | `execution_desk` | Execution Desk | `30, 12, 9, 6` | `floor_trading_grid` | `execution_room` | `D01`–`D04` (4 desks) |
| 6 | `qa_evaluation` | QA & Evaluation Room | `1, 22, 11, 5` | `floor_trading_grid` | `eval_qa_room` | `E01`–`E04` (4 desks) |
| 7 | `ml_lab` | Machine Learning Lab | `16, 12, 7, 6` | `floor_lab_clean` | `strategy_quant_room` | `B08_NEURON` + 3 GPU racks |
| 8 | `server_room` | Server Room | `24, 12, 5, 6` | `floor_server_raised` | `null` | 6 server racks |
| 9 | `meeting_room` | Meeting Room | `13, 22, 9, 5` | `floor_wood_lounge` | `meeting_room` | Conference table + 8 seats (`y=23`, `y=25`) |
| 10 | `lounge` | Lounge | `23, 22, 9, 5` | `floor_wood_lounge` | `null` | 2 sofas, coffee table, lamps, plants |
| 11 | `emergency_control` | Emergency Control Room | `33, 22, 6, 5` | `floor_emergency_steel` + `floor_hazard_border` | `null` | Emergency console bank + beacons |

> Note on `B08_NEURON`: Backend `roster.py` assigns `default_room="strategy_quant_room"`. In the 11-room HQ floorplan, `B08_NEURON` sits inside `ml_lab` with `backend_default_room: "strategy_quant_room"` preserved in both `tilemap.json` and `manifest.json`.

### Key `tilemap.json` Schema Fields

- `projection`: `"oblique_2_5d"` (crisp full-bleed `32 × 32` tile grid; zero diamond dead corners)
- `grid_width`, `grid_height`, `tile_size`, `world_width_px`, `world_height_px`: `40`, `28`, `32`, `1280`, `896`
- `corridor_spawn`: `{ "x": 20, "y": 9 }` (central atrium north corridor)
- `floor_tiles[y][x]`: exact tile sprite key (`tiles/{key}.png`)
- `walkable[y][x]`: `1` walkable, `0` blocked (outer walls, interior glass partitions, furniture footprints)
- `rooms[]`: room bounds, label, `floor_tile`, `accent_color`, `doors[]`, `waypoint`, `backend_room_alias`
- `desks{agent_id}`: `{ x, y, facing, room_id, desk_id, desk_tile_x, desk_tile_y, desk_width, backend_default_room }`
  - `(x, y)` is the **walkable seat/approach tile** where the character renders and A* paths terminate.
- `meeting_seats[]`: 8 walkable seat coordinates around `war_room_table` (`x=15..18`, north row `y=23` facing `"S"`, south row `y=25` facing `"N"`).
- `furniture[]`: `{ furniture_id, sprite, room_id, x, y, w, h, layer, blocks, metadata }` across `wall`, `chairs`, and `furniture` layers.

---

## 4. 31-Character Modular Customization

Every character sprite is composed procedurally from reusable pixel layers with a 1px selective dark outline (`#090e17`):

- **Body types (4):** `standard`, `broad`, `slim`, `tall`
- **Skin tones (6):** `porcelain`, `warm_ivory`, `light_olive`, `golden_tan`, `warm_brown`, `deep_espresso`
- **Hairstyles (10):** `executive_part`, `short_crop`, `textured_fade`, `swept_bangs`, `bob_cut`, `ponytail`, `wavy_medium`, `slick_back`, `curly_crown`, `bun_updo`
- **Hair colors (8):** `obsidian`, `espresso`, `chestnut`, `auburn`, `ash_brown`, `dark_blonde`, `silver_slate`, `steel_grey`
- **Clothing archetypes (5):**
  - `blazer` — Executive tailored jacket, collared shirt, division tie, lapel pin (`M00_ATLAS`, `C01_AEGIS`, `E04_ARGUS`, leads)
  - `vest` — Finance waistcoat over crisp light shirt
  - `shirt` — Button-down shirt with division lanyard
  - `hoodie` — Modern quant zip-hoodie with drawstrings
  - `lab_coat` — Crisp research coat over dark turtleneck (`B08_NEURON`, `B05_NOVA`, `B09_FUSION`)
- **Accessories:** `glasses` (alpha-composited translucent lenses over eyes), `headset` (mic boom + division earcup), `badge` (ID badge / critical lapel pin), `clipboard`, `tablet`

Each `characters/{agent_id}.json` stores both the PixiJS atlas frame dictionary and the full `character` trait metadata object so Agent Studio UIs can inspect or correlate appearance overrides directly.

---

## 5. Sprite Sheet Atlas & 15 Animation States

- **Atlas size:** `128 × 720` px (`4` columns × `15` rows)
- **Cell size:** `32 × 48` px (`anchor: { x: 0.5, y: 0.90 }`)
- **Total frames per character:** `50` crisp frames
- **Rendering rule:** Set PixiJS scale mode / CSS `image-rendering: pixelated` (`nearest-neighbor`) so pixel edges stay razor-sharp at any zoom level.

| Row | Animation Key | Frames | FPS | Loop | Visual Motion & Backend `AgentState` Mapping |
| ---: | --- | ---: | ---: | --- | --- |
| 0 | `idle` | 4 | 3 | `true` | Breathing bob, frame-3 blink, held tablet/clipboard → `IDLE`, `OFFLINE` (dimmed) |
| 1 | `walk_up` | 4 | 8 | `true` | Northbound stride & arm swing → pathfinding `dy < 0` |
| 2 | `walk_down` | 4 | 8 | `true` | Southbound stride & arm swing → pathfinding `dy > 0` |
| 3 | `walk_left` | 4 | 8 | `true` | Westbound profile stride → pathfinding `dx < 0` |
| 4 | `walk_right` | 4 | 8 | `true` | Eastbound profile stride → pathfinding `dx > 0` |
| 5 | `sit` | 2 | 2 | `true` | Seated breathing posture w/ chair silhouette → `WAITING`, `QUEUED`, `ASSIGNED` |
| 6 | `typing` | 4 | 8 | `true` | Alternating keyboard hands + screen bounce glow → `WORKING`, `EXECUTING`, `BACKTESTING`, `TRAINING` |
| 7 | `reading` | 3 | 3 | `true` | Raised dossier/clipboard w/ animated eye-scan bar → `FETCHING_DATA`, `MONITORING` |
| 8 | `thinking` | 3 | 3 | `true` | Hand to chin + progressive `1→2→3` floating thought dots → `THINKING` |
| 9 | `analyzing_chart` | 4 | 5 | `true` | Floating mini candlestick hologram pulsing → `ANALYZING`, `RISK_REVIEW` |
| 10 | `communicating` | 4 | 6 | `true` | Gesturing + animated speech waveform badge → `COMMUNICATING` |
| 11 | `meeting` | 3 | 4 | `true` | Seated inward nodding w/ notepad → active meeting at `meeting_seats[]` |
| 12 | `alert` | 2 | 5 | `true` | Raised alert posture + pulsing amber warning marker → `BLOCKED`, `DEGRADED` |
| 13 | `error` | 2 | 6 | `true` | Recoiled jitter + pulsing crimson error badge → `ERROR` |
| 14 | `completed` | 3 | 5 | `false` | Raised hand + emerald checkmark sparkle → `COMPLETED` |

> **Honest State Rule:** When the backend WebSocket stream is disconnected, the Virtual Office renderer MUST display agents dimmed / static (`OFFLINE` or frozen last snapshot) and NEVER fabricate live `typing` / `analyzing_chart` activity.

---

## 6. PixiJS Integration Quickstart

1. Fetch `/office-assets/manifest.json` and `/office-assets/tilemap.json`.
2. Preload all 14 tile textures (`manifest.tiles`), 15 furniture textures (`manifest.furniture`), and 31 character spritesheets via `manifest.characters[i].sprite_metadata` (standard PixiJS `Spritesheet` JSON format with `frames`, `animations`, `meta`).
3. Draw `tilemap.floor_tiles[y][x]` at `(x * 32, y * 32)`.
4. Draw `layer === "wall"` furniture on wall rows (`y=0, 11, 21`), then `layer === "chairs"` underneath seated agents.
5. Depth-sort (`y`-sort) `layer === "furniture"` sprites and active character `AnimatedSprite` instances together by foot baseline `y` so characters walk cleanly in front of and behind desks.
6. Run A* over `tilemap.walkable` (`1` = open, `0` = blocked) between `desks[agent_id]` coordinates and `meeting_seats[]`.

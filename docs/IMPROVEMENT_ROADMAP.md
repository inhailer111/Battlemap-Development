# InfinityGrid Tabletop — Improvement Roadmap

> Static code audit generated from commit `a5ce835` (`main`).  
> No source files were modified — this document is intended to be reviewed on your main machine and applied incrementally.

**Codebase Snapshot**
- **59 Python files** (`33,298` lines total)
- **`app/multiclient/static/client.js`** (`2,182` lines)
- **`app/core/_fast_kernels.pyx`** (`1,179` lines)
- **Already in good shape:** zero bare `except:` blocks, `malloc`/`free` cleanup in `_fast_kernels.pyx` is properly wrapped in `try/finally`, dynamic `innerHTML` paths checked in `client.js` consistently use `escapeHtml()`, and `_read_ws_frame` enforces a 4 MB payload cap.

---

## 1. Realistic World Generation (`app/worldgen2.py`)

**Goal:** Near real-life worlds where towns, roads, rivers, and blocks make geographic sense instead of feeling random or locked to a global grid.

### What's currently limiting realism
1. **Backwards generation order (`__post_init__`, lines 739–741 & line 1157):**  
   `_build_counties()` → `_build_state_settlements()` (which calls `_build_state_highways()` at line 1157) → `_build_rivers()`.  
   Both settlements **and** highways are placed before rivers exist, so neither can react to water crossings, valleys, or confluences.
2. **Uniform random settlement placement (`_build_state_settlements`, lines 1044–1085):**  
   Cities, towns, villages, and farms pick random `(px, py)` points inside each county polygon. The only terrain check is `not self.is_water(px, py)` — there is no slope, elevation, river distance, or biome/moisture scoring.
3. **Decorative road curves (`_make_curved_road`, lines 1159–1186; `_build_state_highways`, lines 1188–1240):**  
   Highways connect hubs with a Euclidean MST + nearest-neighbor loops, then wiggle each straight segment using two `sin`/`cos` control points + Chaikin smoothing. Roads ignore elevation, ridges, and rivers.
4. **Axis-aligned town grids (`_plan_grid_town`, lines 1793–1890):**  
   Towns sit on a fixed `cols × rows` `0°/90°` grid centered at `(cx, cy)`. Nearby highways (`hw_segs`) are only used to keep buildings from colliding with them, rather than orienting Main Street along the incoming road or riverbank. *(Reuse the existing `_warped_node_cache`, `_ring_node_cache`, and `_style_params` groundwork later in the file for organic distortion.)*

### Recommended 4-step pipeline
1. **Flip order & add site suitability scoring:**
   - Run `_build_rivers()` **before** `_build_state_settlements()` and `_build_state_highways()`.
   - Sample ~30–40 candidate sites per settlement and pick the highest-scoring spot based on:
     - **Low local slope** (finite-difference gradient on `self.elevation(x, y)`).
     - **Water bonus** (close to a river or shoreline, safely above flood/water level).
     - **Biome / moisture fit** (farms on gentle fertile flats; timber/mining villages near forests or ridges; cities at confluences, coasts, or broad valleys).
2. **Replace `sin`/`cos` curves with coarse A\* cost-surface highways:**
   - Build a low-res grid (e.g., `128×128` or `256×256` — fast in Python, trivial to move to `_fast_kernels.pyx` if needed).
   - Move cost = `distance + slope² * k + river_crossing_penalty` so roads follow valleys, wrap around hills, and cross rivers at narrow/flat spots (automatically yielding natural **bridge/ford** nodes).
   - Apply an **existing-road discount (~`0.3×` cost)** so new roads merge into trunk routes and Y-junctions instead of crisscrossing straight lines.
3. **Place smaller settlements from the road & river network:**
   - Place primary **cities** first → route highways between them → place **towns** preferentially at **highway junctions and river crossings** → scatter **villages/farms** as short spurs off those roads on arable terrain.
4. **Align town layouts to incoming geography:**
   - Rotate each town's spine / Main Street to match its dominant incoming highway tangent (or river tangent) instead of always `0°/90°`.
   - Blend district styles within larger settlements: an organic/warped core hugging the river or crossroads, an optional planned block neighborhood on flat ground, and loose frontage lots trailing down outgoing roads.

### Additional `worldgen2.py` performance & correctness items
- **Spatial indexing (`settlements_in_rect`, line 1285; `roads_in_rect`, line 1426):** Both currently perform linear scans over all items per query. A coarse grid-bucket index avoids full scans as maps grow.
- **Exact segment-vs-rect test (`roads_in_rect`, lines 1441–1452):** Currently checks the road segment's AABB against the query rect, which can return false positives for diagonal highways near corners.

---

## 2. Bugs, Resilience & Test Gaps

### WebSocket mid-frame disconnect bug (`app/multiclient/server.py`, lines 45–68)
- In `_read_ws_frame()`, only the initial 2-byte header `reader.readexactly(2)` is wrapped in `try/except (asyncio.IncompleteReadError, ConnectionError, OSError)`.
  - If a client disconnects while reading the extended length (2/8 bytes), mask key (4 bytes), or payload, an unhandled exception escapes instead of returning `(None, b"")`.
  - **Fix:** Wrap the full frame read in that `try/except`.
- The byte-by-byte XOR unmask loop (`for i in range(length): unmasked[i] = data[i] ^ mask_key[i & 3]`) is slow for large frames (up to 4 MB).
  - **Fix:** Use word/bulk XOR (e.g., `int.from_bytes` XOR or repeating-mask bytewise helpers).
- Fragmented WebSocket frames (`FIN == 0` / continuation opcode `0x0`) are not reassembled.

### Broad silent exception handling (`69` `except ...: pass` blocks across `app/`)
- Heaviest in networking:
  - `app/multiclient/relay_server.py`: **15** broad `except Exception:` blocks
  - `app/multiclient/server.py`: **9** broad `except Exception:` blocks
- **Fix:** Narrow catches to expected errors (`ConnectionError`, `OSError`, `asyncio.CancelledError`) and log unexpected exceptions (at `debug`/`warning` level) so dropped connections and relay glitches aren't silently swallowed.

### Missing automated test suite
- There are currently **zero `test_*.py` files** in the repository (only `--smoke-test` in `app/battlemap2.py`).
- **Highest-value starter tests (`pytest`):**
  1. **Cython vs. pure-Python parity:** Compare `_fast_kernels.pyx` outputs against pure-Python fallbacks in `worldgen2.py` (`mix`, smooth noise, fbm, distance/overlap) and `vision/raycast.py`.
  2. **Deterministic worldgen:** Same seed produces identical counties, rivers, settlements, and highways.
  3. **Raycast edge cases:** Empty wall lists, overlapping corners, cone boundaries, and `segs_near`.
  4. **WebSocket frame parsing:** Normal, extended-length, oversized (>4 MB rejection), and mid-frame EOF disconnects.

---

## 3. Runtime Performance Wins

### `app/multiclient/static/client.js` (lines 620–636)
- **Avoid `JSON.stringify` diffing on every snapshot:**  
  Currently runs `JSON.stringify(state.sheets || [])` and `JSON.stringify(state.ruleset_ref || {})` on every incoming state snapshot just to detect changes.  
  **Fix:** Emit lightweight integer revision counters (`sheets_rev`, `rules_rev`) from `app/multiclient/state_serializer.py` and compare integers in the browser.
- **Fix `rollsKey` rollover edge case (line 611):**  
  `rolls.length + '|' + (rolls[rolls.length - 1] || '')` can miss changes if the roll list is ever edited or capped at a fixed buffer size. Pair it with a monotonic `rolls_rev` counter from the server.

### `app/map_canvas/vision/raycast.py` (lines 138–169)
- **Deduplicate cone corner rays:** `visibility_polygon` deduplicates angles via `seen_q`, but `visibility_cone_polygon` appends corner offset rays without deduplicating, casting redundant rays around tight corners.
- **Share ray-prep / reduce repeated wall scans:** If multiple lights/tokens update per frame, consider spatial bucketing (chunk grid) of wall segments before calling `_prepare_segments`.

---

## 4. Maintainability: Largest Files & Functions to Split

| Lines | Symbol / File | Notes |
| ---: | :--- | :--- |
| `606 L` | `build_sheet_widget` — `app/ui_docks/sheets/contagion.py:64` | Split tabs/sections into small widget builders |
| `479 L` | `build_app_stylesheet` — `app/core/config.py:121` | Move QSS templates into static `.qss` files with token substitution |
| `447 L` | `build_dock` — `app/ui_docks/dock_panels.py:27` | Break per-section dock builders into helpers |
| `410 L` | `build_player_state_snapshot` — `app/multiclient/state_serializer.py:368` | Separate terrain/tokens/sheets/rules serialization + add revision counters |
| `407 L` | `_ensure_terrain_cache` — `app/map_canvas/iso_view.py:637` | Extract tile rasterization and overlay blending helpers |
| `315 L` | `_plan_grid_town` — `app/worldgen2.py:1793` | Inside a `3,813`-line module; split worldgen into `terrain.py`, `settlements.py`, `roads.py`, `town_planner.py`, `interiors.py` |
| `246 L` | `_populate_buildings_along_curve` — `app/worldgen2.py:2646` | Natural part of `town_planner.py` |
| `225 L` | `generate_building_interior` — `app/worldgen2.py:319` | Natural standalone `interiors.py` |
| `192 L` | `contextMenuEvent` — `app/map_canvas/views.py:1266` | In a `2,228`-line file; consider moving context-menu builders to a dedicated module |

### Documentation
- **Add a root `README.md`:** Currently only `other/README.txt` exists (covering an older worldgen remake). Add a brief root README with setup steps, run command (`python app/battlemap2.py`), optional Cython build command (`other/build_cython.py`), and architecture overview.

---

## 5. Viewport, Camera & Low-Res Surround Buffer (`app/map_canvas/views.py`)

**Goal:** Eliminate panning/zooming hitches and the ultra-blurry surround buffer **without** blowing up RAM or CPU usage on low-end hardware.

### Verified root causes
1. **Why the surround buffer looks super low-res (lines 277–282):**
   ```python
   max_side = 1080.0 if is_pv else 1280.0
   s_scale = min(0.35, max_side / max(1.0, float(max(vw * 3, vh * 3))))
   ```
   A `3×3` viewport crammed into a `1280 px` max side drops to **`~0.22×` scale on a 1920×1080 screen** (every pixel stretched **~4.5×**) — and even on smaller screens it's hard-capped at `0.35×` (`~3×` blur).
   *(Note: This blur comes from the single `max_side = 1280` / `0.35` scale cap in `_refresh_surround_buffer()`, not just mipmap level selection.)*
2. **Double synchronous render inside `paintEvent()` (lines 396–410):**  
   When panning within 10% of the surround edge or zooming past `2.35×` / `0.42×`, `_paint_nav_proxy()` synchronously calls **both** `_refresh_surround_buffer()` (renders 3×3 screens) **and** `_refresh_nav_proxy()` (renders the crisp center right afterward) on the Qt UI thread mid-gesture.
3. **Cold-capture stall on every gesture start (lines 346–360):**  
   `_begin_dm_fast_nav(capture_proxy=True)` clears `_proxy_pm = None` before the first frame of a pan/zoom, and `_on_dm_nav_settled()` clears `_proxy_pm = None` again on pause while toggling `FullViewportUpdate` ↔ `SmartViewportUpdate` and calling `refresh_token_geometry()` / `sync_player_view(fast=False)`. Every new flick pays a cold re-capture stall.
4. **Nearest-neighbor upscaling shimmer (lines 442 & 456):**  
   Both surround and center proxies blit with `QPainter.SmoothPixmapTransform = False`, turning `~4.5×` upscaling into chunky blocks during motion.
5. **Integer scrollbar drift & anchor wobble (lines 548–558 & 1637–1643):**  
   `zoom()` rounds `vp_pos` via `QPoint(round(...))` before `mapToScene()`, and both `centerOn()` and `h.setValue(h.value() - d.x())` snap to integer scrollbars—causing micro-stutter and cursor drift on repeated wheel ticks, trackpads, or tablet pens.

### Recommended low-memory, crisp-texture fix
1. **Replace the single `3×3` `1280 px` bitmap with a capped LRU tile cache (`512×512` tiles):**
   - Each `512×512` RGBA tile uses **`~1 MB` RAM**.
   - Capping the LRU cache at **`16–20` tiles (`~16–20 MB` max RAM)** lets you keep tiles near **`0.85×–1.0×` resolution** (crisp textures!) while panning in any direction—instead of crushing 9 screens into `1280 px`.
   - Alternatively, as a smaller first step: drop the surround margin from `3×3` to **`2×2`** (or `1.6×–2.0×`) and raise `s_scale` / `max_side` so pixel stretch stays under `~1.5×`.
   - Render newly exposed tiles **incrementally (1 tile per tick / idle bake)** instead of baking a full `3×3` region inside `paintEvent()`.
2. **Keep a warm proxy across gestures:**  
   Never set `_proxy_pm = None` before frame 1 of a pan/zoom—blit the last rendered frame immediately while refreshing only what's needed.
3. **Never bake the surround buffer inside `paintEvent()`:**  
   Only defer surround/edge-tile baking to `_surround_idle_timer` (after settle or between frames).
4. **Turn on `SmoothPixmapTransform` when scaling:**  
   Use bilinear filtering whenever `cur_z != proxy_z` (zooming); keep `False` for 1:1 pure pans where pixel-exact blit is fastest and sharpest.
5. **Preserve subpixel camera math & coalesce wheel ticks:**  
   Keep `vp_pos` as `QPointF`, accumulate float pan residuals between `mouseMoveEvent` calls (or migrate to a float `(cam_x, cam_y, zoom)` camera), and coalesce rapid `wheelEvent` ticks to ~16 ms so `refresh_level()` / `on_zoom_changed()` fire at most once per frame.

---

## Low-End Hardware Guardrails
Keep every change in this roadmap aligned with the repo's existing low-spec design (`PySide6`-only runtime, `nogil` Cython kernels with pure-Python fallbacks in `app/core/_fast_kernels.pyx`, palette reuse):
- **Zero new runtime dependencies.**
- **One-time worldgen budgets:** Coarse A\* road routing (`128×128` grid) and ~30–40 suitability samples run *once* at world creation (not per frame) and can drop into `_fast_kernels.pyx` if needed.
- **Net runtime wins:** Revision counters (`client.js`), cone-angle deduplication (`raycast.py`), bulk XOR unmasking (`server.py`), spatial rect buckets (`worldgen2.py`), and warm-proxy/tile-cache panning all *reduce* CPU/frame work on older hardware.

---

## Suggested Implementation Order
1. Add the small `pytest` suite (Cython parity + WebSocket frame tests + deterministic worldgen).
2. Fix viewport smoothness & crisp panning in `app/map_canvas/views.py` (stop clearing `_proxy_pm` on gesture start, move surround baking out of `paintEvent()`, enable `SmoothPixmapTransform` when zooming, coalesce wheel ticks, then swap the `3×3` `1280 px` bitmap for a capped `512×512` LRU tile cache).
3. Fix `_read_ws_frame` mid-frame error handling, fast XOR unmasking, and narrow/log silent `except` blocks in `server.py` and `relay_server.py`.
4. Add `sheets_rev` / `rules_rev` / `rolls_rev` in `state_serializer.py` & `client.js`, and deduplicate angles in `visibility_cone_polygon`.
5. Flip `WorldGen` ordering (`rivers` first) → add site suitability scoring → add coarse A\* road routing → orient town spines along incoming highways/rivers.
6. Split `worldgen2.py` and the 400–600 line UI builders as you touch them, and add a root `README.md`.

Battlemap2 WorldGen Remake Files
==============================

Files included in this archive:
1. worldgen2.py
   - Rebuilt WorldGen class with connected highway network (spanning tree + regional loops),
     village & farm feeder roads, rivers, elevation/moisture/biome helpers, CHUNK_FT = 250,
     self.done tracking, and plan_chunk(cx, cy).
2. map_canvas/world_assets.py
   - Safe terrain/biome/dot/river/road renderer that reuses QColor palettes to avoid
     heap/allocation aborts and normalizes road styles.
3. map_canvas/canvas_items.py
   - RoadItem with style aliasing ("Asphalt" -> "Paved") and safe fallback styling.
4. ui_docks/session_controller_run_detail_snippet.py
   - Guarded run_detail method that safely initializes/checks w.done.

Tip: Back up your existing ~/Claude_Apps/IG_MOD_WORKING folder before copying files over.

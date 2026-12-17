"""Toggleable Isometric 2.5D Tactical Encounter Diorama View.

Projects a bounded encounter slice (auto-sized just larger than the active vision radius)
from the live 2D QGraphicsScene + Elevation heightfield into a smooth, rotatable 2.5D
diorama with sheer stratified cliffs, extruded architectural buildings, organic foliage,
flying token altitude, live Fog of War, Hill/Cliff/Ramp sculpt brushes, and a true 3D ruler.
"""
import math
from PySide6.QtCore import Qt, QPointF, QRectF, QTimer, Signal
from PySide6.QtGui import (
    QBrush, QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPainterPath,
    QPen, QPixmap, QPolygonF,
)
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)
from core.config import UNITS_PER_FT, CELL, Floors, STATUS_COLORS
from map_canvas.canvas_items import (
    BuildingItem, DoorWallItem, FenceItem, PropItem, RoadItem, TerrainItem, TokenItem,
)
from map_canvas.elevation import (
    Elevation, base_terrain_ft, building_height_ft, collect_grading_context,
    eval_content_aware_ft, measure_distance_3d_ft, sculpt_hill, sculpt_plateau,
    sculpt_ramp, settlement_flatten_factor, FLOOR_ELEVATION_FT,
)
from map_canvas.vision import Vision
from map_canvas.world_assets import Atlas


def _clip_poly_to_box(pts, x0: float, y0: float, x1: float, y1: float):
    """Sutherland-Hodgman polygon clip against axis-aligned box [x0, x1] x [y0, y1]."""
    def _clip_edge(poly, inside_fn, intersect_fn):
        if not poly:
            return []
        out = []
        prev = poly[-1]
        prev_in = inside_fn(prev)
        for cur in poly:
            cur_in = inside_fn(cur)
            if cur_in:
                if not prev_in:
                    out.append(intersect_fn(prev, cur))
                out.append(cur)
            elif prev_in:
                out.append(intersect_fn(prev, cur))
            prev, prev_in = cur, cur_in
        return out

    def _ix(a, b, bx):
        dx = b[0] - a[0]
        t = (bx - a[0]) / dx if abs(dx) > 1e-9 else 0.0
        return (bx, a[1] + t * (b[1] - a[1]))

    def _iy(a, b, by):
        dy = b[1] - a[1]
        t = (by - a[1]) / dy if abs(dy) > 1e-9 else 0.0
        return (a[0] + t * (b[0] - a[0]), by)

    poly = list(pts)
    poly = _clip_edge(poly, lambda p: p[0] >= x0, lambda a, b: _ix(a, b, x0))
    poly = _clip_edge(poly, lambda p: p[0] <= x1, lambda a, b: _ix(a, b, x1))
    poly = _clip_edge(poly, lambda p: p[1] >= y0, lambda a, b: _iy(a, b, y0))
    poly = _clip_edge(poly, lambda p: p[1] <= y1, lambda a, b: _iy(a, b, y1))
    return poly


def _clip_seg_to_box(ax: float, ay: float, bx: float, by: float, x0: float, y0: float, x1: float, y1: float):
    """Liang-Barsky segment clip against [x0, x1] x [y0, y1]. Returns (cx0, cy0, cx1, cy1) or None."""
    dx, dy = bx - ax, by - ay
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, ax - x0), (dx, x1 - ax), (-dy, ay - y0), (dy, y1 - ay)):
        if abs(p) < 1e-12:
            if q < 0.0:
                return None
        else:
            r = q / p
            if p < 0.0:
                if r > t1:
                    return None
                if r > t0:
                    t0 = r
            else:
                if r < t0:
                    return None
                if r < t1:
                    t1 = r
    return (ax + t0 * dx, ay + t0 * dy, ax + t1 * dx, ay + t1 * dy)


_TERRAIN_TO_ISO_MAT = {
    "Grass": "park_grass",
    "Forest": "forest",
    "Water": "water",
    "Sand": "sand",
    "Farmland": "farmland",
    "Scrub": "bank",
    "Rock": "stone",
    "Snow": "snow",
}


def _hash2(a: int, b: int, s: int = 17) -> float:
    n = (a * 374761393 + b * 668265263 + s * 1442695041) & 0xFFFFFFFF
    n = ((n ^ (n >> 13)) * 1274126177) & 0xFFFFFFFF
    n = (n ^ (n >> 16)) & 0xFFFFFFFF
    return n / 4294967296.0


def _shade_color(r: float, g: float, b: float, mult: float, tint: float = 0.0) -> QColor:
    return QColor(
        max(0, min(255, int(round(r * mult + tint)))),
        max(0, min(255, int(round(g * mult + tint)))),
        max(0, min(255, int(round(b * mult + tint * 0.7)))),
    )


class IsoCanvas(QWidget):
    """Hardware-friendly QPainter isometric diorama canvas with cached terrain mesh."""

    readoutChanged = Signal(str)
    stateSynced = Signal()

    def __init__(self, scene, main, is_player: bool = False, parent=None):
        super().__init__(parent)
        self.scene = scene
        self.main = main
        self.is_player = bool(is_player)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.setMinimumSize(320, 240)

        # Shared pre-allocated fonts (avoid constructing QFont/QFontMetricsF inside paintEvent!)
        self._font_bld = QFont()
        self._font_bld.setBold(True)
        self._font_bld.setPixelSize(10)
        self._font_badge = QFont()
        self._font_badge.setBold(True)
        self._font_badge.setPixelSize(10)
        self._fm_badge = QFontMetricsF(self._font_badge)
        self._font_ruler = QFont()
        self._font_ruler.setBold(True)
        self._font_ruler.setPixelSize(12)
        self._fm_ruler = QFontMetricsF(self._font_ruler)
        self._font_ruler_z = QFont()
        self._font_ruler_z.setBold(True)
        self._font_ruler_z.setPixelSize(11)
        self._fm_ruler_z = QFontMetricsF(self._font_ruler_z)
        self._font_tok_cache = {}

        # Smooth fast-zoom settle timer & throttled Player Iso sync timer
        self._is_zooming = False
        self._zoom_settle_timer = QTimer(self)
        self._zoom_settle_timer.setSingleShot(True)
        self._zoom_settle_timer.setInterval(110)
        self._zoom_settle_timer.timeout.connect(self._on_zoom_settled)
        self._sync_throttle_timer = QTimer(self)
        self._sync_throttle_timer.setSingleShot(True)
        self._sync_throttle_timer.setInterval(33)
        self._sync_throttle_timer.timeout.connect(self.stateSynced.emit)

        # Encounter slice geometry (in 5 ft grid cells)
        self.origin_gx = -11
        self.origin_gy = -11
        self.grid_n = 22
        self.size_mode = "auto"  # "auto" | 18 | 24 | 32

        # Camera state
        self.rot = 0  # 0, 1, 2, 3 (90 deg steps)
        self.zoom = 1.0
        self.pan_x = 0.0
        self.pan_y = 0.0

        # Interaction state (DM only)
        self.mode = "ruler"  # "ruler" | "move" | "hill" | "cliff" | "ramp"
        self.selected_token = None
        self.hover_tile = None
        self._pan_start = None
        self._dragging_ruler = False
        self._ramp_start = None
        self.ruler_a = None  # (gx_local, gy_local, z_abs_ft)
        self.ruler_b = None

        # Cached terrain grid + pre-rendered terrain QPixmap
        self._verts = []      # (N+1) x (N+1) absolute feet
        self._surf_z = []     # N x N precomputed surface elevation (ground or roof) for O(1) picking/tokens
        self._tiles = []      # N x N dicts: mat, tint, tuft, flower, pebble
        self._arena_blds = [] # [(bminx_ft, bminy_ft, bmaxx_ft, bmaxy_ft, b)]
        self._road_centerlines = []  # list of (style, (gx0, gy0, gx1, gy1)) clipped to [0, N]
        self._base_min_ft = 0.0
        self._max_rel_ft = 20.0
        self._avg_rel_ft = 0.0
        self._terrain_pm = None
        self._terrain_key = None
        self._terrain_bx0 = 0.0
        self._terrain_by0 = 0.0
        self._terrain_tw = 0.0
        self._static_occluders = []  # [(depth, kind_str, item, rx0, ry0, rx1, ry1)] relative to (ox, oy)
        self._arena_tokens = []      # cached TokenItem list refreshed on scene_sig change
        self._arena_tokens_sig = None

    def _on_zoom_settled(self):
        self._is_zooming = False
        self.update()
        self.stateSynced.emit()

    def _schedule_sync(self):
        if not self._sync_throttle_timer.isActive():
            self._sync_throttle_timer.start()

    # ---- Slice framing & terrain sampling
    def auto_grid_size(self) -> int:
        if self.size_mode != "auto":
            return int(self.size_mode)
        vis_ft = Vision.night_ft if Vision.night else Vision.day_ft
        # Sized cleanly just larger than the standard vision radius (~diameter + 30 ft margin)
        n = int(round((float(vis_ft) * 2.0 + 30.0) / 5.0))
        return max(18, min(32, n))

    def frame_center(self, center_u: QPointF):
        """Center the isometric encounter slice on scene point `center_u` and rebuild terrain."""
        self.grid_n = self.auto_grid_size()
        cgx = int(round((center_u.x() / UNITS_PER_FT) / 5.0))
        cgy = int(round((center_u.y() / UNITS_PER_FT) / 5.0))
        self.origin_gx = cgx - self.grid_n // 2
        self.origin_gy = cgy - self.grid_n // 2
        self.pan_x = 0.0
        self.pan_y = 0.0
        self.ruler_a = None
        self.ruler_b = None
        self.rebuild_terrain()
        self.update()
        self.stateSynced.emit()

    def sync_from(self, other: "IsoCanvas"):
        """Copy framing, rotation, zoom, cached terrain mesh, and active 3D ruler from DM IsoCanvas to Player IsoCanvas."""
        changed_bounds = (
            self.origin_gx != other.origin_gx
            or self.origin_gy != other.origin_gy
            or self.grid_n != other.grid_n
        )
        changed_rot = (self.rot != other.rot)
        self.origin_gx = other.origin_gx
        self.origin_gy = other.origin_gy
        self.grid_n = other.grid_n
        self.rot = other.rot
        self.zoom = other.zoom
        self.pan_x = other.pan_x
        self.pan_y = other.pan_y
        self.ruler_a = other.ruler_a
        self.ruler_b = other.ruler_b
        self._is_zooming = bool(getattr(other, "_is_zooming", False))
        # Share the DM's already-sampled heightfield & tile materials in O(1) instead of re-sampling 1,089 points twice!
        if other._verts:
            if changed_bounds or changed_rot or not self._verts or self._verts is not other._verts:
                self._verts = other._verts
                self._surf_z = other._surf_z
                self._tiles = other._tiles
                self._arena_blds = other._arena_blds
                self._road_centerlines = other._road_centerlines
                self._base_min_ft = other._base_min_ft
                self._max_rel_ft = other._max_rel_ft
                self._avg_rel_ft = other._avg_rel_ft
                if changed_bounds or changed_rot:
                    self._terrain_key = None
        elif changed_bounds or not self._verts:
            self.rebuild_terrain()
        self.update()

    def rebuild_terrain(self):
        """Sample the content-aware (N+1)x(N+1) heightfield + road/park/water/cliff materials from Atlas + 2D scene."""
        n = self.grid_n
        world = Atlas.current
        ox_ft = self.origin_gx * 5.0
        oy_ft = self.origin_gy * 5.0
        upf = UNITS_PER_FT
        arena_rect_u = QRectF(
            ox_ft * upf,
            oy_ft * upf,
            n * 5.0 * upf,
            n * 5.0 * upf,
        )

        # Build shared content-aware grading context once (smooth towns, flat cross-section roads, graded building pads)
        flr = Floors.active
        ctx = collect_grading_context(
            self.scene, ox_ft, oy_ft, ox_ft + n * 5.0, oy_ft + n * 5.0, world=world, active_floor=flr
        )

        # Gather ALL active-floor roads (fast segment math — zero QPainterPathStroker overhead!),
        # painted TerrainItems (parks/forests/sand/water/etc.), and world highways
        scene_road_segs = []  # (minx, miny, maxx, maxy, ax, ay, dx, dy, l2, hw2, style_str)
        terrains = []         # (QPainterPath, QRectF, terrain_name)
        waters = []           # (QPainterPath, QRectF)
        centerlines = []      # (style_str, (gx0, gy0, gx1, gy1))
        if self.scene is not None:
            for it in self.scene.items(arena_rect_u.adjusted(-60, -60, 60, 60)):
                if (getattr(it, "floor", "1F") or "1F") != flr:
                    continue
                if isinstance(it, RoadItem):
                    rstyle = str(getattr(it, "style", "Paved") or "Paved")
                    hw = max(6.0, float(getattr(it, "width", 20.0) or 20.0) * 0.5)
                    hw2 = hw * hw
                    pos = it.pos()
                    px_u, py_u = pos.x(), pos.y()
                    pts = it.pts
                    for k in range(len(pts) - 1):
                        ax = (pts[k].x() + px_u) / upf
                        ay = (pts[k].y() + py_u) / upf
                        bx = (pts[k + 1].x() + px_u) / upf
                        by = (pts[k + 1].y() + py_u) / upf
                        minx = (ax if ax < bx else bx) - hw
                        maxx = (bx if ax < bx else ax) + hw
                        miny = (ay if ay < by else by) - hw
                        maxy = (by if ay < by else ay) + hw
                        dx, dy = bx - ax, by - ay
                        scene_road_segs.append((minx, miny, maxx, maxy, ax, ay, dx, dy, dx * dx + dy * dy, hw2, rstyle))
                        cl = _clip_seg_to_box(
                            (ax - ox_ft) / 5.0, (ay - oy_ft) / 5.0,
                            (bx - ox_ft) / 5.0, (by - oy_ft) / 5.0,
                            0.0, 0.0, float(n), float(n),
                        )
                        if cl is not None:
                            centerlines.append((rstyle, cl))
                elif isinstance(it, TerrainItem):
                    tname = str(getattr(it, "terrain", "Grass") or "Grass")
                    tpath = (
                        it.path().translated(it.pos())
                        if getattr(it, "mode", "brush") == "rect"
                        else it.shape().translated(it.pos())
                    )
                    tb = tpath.boundingRect()
                    terrains.append((tpath, tb, tname))
                    if tname == "Water":
                        waters.append((tpath, tb))

        # World highways passing through arena (for areas outside scene RoadItems)
        world_road_segs = []
        if world is not None and hasattr(world, "roads_in_rect"):
            try:
                for rd in world.roads_in_rect(ox_ft - 60.0, oy_ft - 60.0, ox_ft + n * 5.0 + 60.0, oy_ft + n * 5.0 + 60.0):
                    rpts = rd.get("pts", [])
                    hw = max(6.0, float(rd.get("width", 20.0) or 20.0) * 0.5)
                    hw2 = hw * hw
                    rstyle = str(rd.get("style", "Paved") or "Paved")
                    for k in range(len(rpts) - 1):
                        ax, ay = float(rpts[k][0]), float(rpts[k][1])
                        bx, by = float(rpts[k + 1][0]), float(rpts[k + 1][1])
                        minx = (ax if ax < bx else bx) - hw
                        maxx = (bx if ax < bx else ax) + hw
                        miny = (ay if ay < by else by) - hw
                        maxy = (by if ay < by else ay) + hw
                        dx, dy = bx - ax, by - ay
                        world_road_segs.append((minx, miny, maxx, maxy, ax, ay, dx, dy, dx * dx + dy * dy, hw2, rstyle))
                        cl = _clip_seg_to_box(
                            (ax - ox_ft) / 5.0, (ay - oy_ft) / 5.0,
                            (bx - ox_ft) / 5.0, (by - oy_ft) / 5.0,
                            0.0, 0.0, float(n), float(n),
                        )
                        if cl is not None:
                            centerlines.append((rstyle, cl))
            except Exception:
                pass

        all_road_segs = scene_road_segs + world_road_segs

        def _road_style_at_ft(x_ft: float, y_ft: float):
            for minx, miny, maxx, maxy, ax, ay, dx, dy, l2, hw2, rstyle in all_road_segs:
                if x_ft < minx or x_ft > maxx or y_ft < miny or y_ft > maxy:
                    continue
                if l2 < 1e-6:
                    d2 = (x_ft - ax) ** 2 + (y_ft - ay) ** 2
                else:
                    u = ((x_ft - ax) * dx + (y_ft - ay) * dy) / l2
                    if u < 0.0:
                        u = 0.0
                    elif u > 1.0:
                        u = 1.0
                    d2 = (x_ft - (ax + u * dx)) ** 2 + (y_ft - (ay + u * dy)) ** 2
                if d2 <= hw2:
                    return rstyle
            return None

        verts = []
        lo_h = 1e9
        hi_h = -1e9
        for j in range(n + 1):
            fy = oy_ft + j * 5.0
            py_u = fy * upf
            row = []
            for i in range(n + 1):
                fx = ox_ft + i * 5.0
                h = eval_content_aware_ft(fx, fy, world, ctx=ctx)
                if waters:
                    pt_u = QPointF(fx * upf, py_u)
                    in_water = any(wb.contains(pt_u) and wp.contains(pt_u) for wp, wb in waters)
                    if in_water and _road_style_at_ft(fx, fy) is None:
                        h -= 4.5
                row.append(h)
                if h < lo_h:
                    lo_h = h
                if h > hi_h:
                    hi_h = h
            verts.append(row)

        has_terrain_fn = world is not None and hasattr(world, "terrain") and callable(world.terrain)
        has_biome_fn = world is not None and hasattr(world, "biome") and callable(world.biome)
        has_is_water = world is not None and hasattr(world, "is_water") and callable(world.is_water)
        has_biome_at = world is not None and hasattr(world, "biome_at") and callable(world.biome_at)
        in_town_area = bool(ctx["settlements"] or len(ctx["buildings"]) >= 2)

        tiles = []
        for j in range(n):
            row = []
            fy_c = oy_ft + (j + 0.5) * 5.0
            py_u = fy_c * upf
            for i in range(n):
                fx_c = ox_ft + (i + 0.5) * 5.0

                # 1. Check scene RoadItems & world highways (fast pure-math segment distance!)
                road_style = _road_style_at_ft(fx_c, fy_c) if all_road_segs else None

                # 2. Check painted TerrainItems (parks, grass, forest, water, sand, farmland, etc.)
                painted_terrain = None
                if terrains:
                    pt_u = QPointF(fx_c * upf, py_u)
                    for tpath, tb, tname in terrains:
                        if tb.contains(pt_u) and tpath.contains(pt_u):
                            painted_terrain = tname
                            break

                in_water = (painted_terrain == "Water")
                bname = None
                if not in_water:
                    if has_terrain_fn and has_biome_fn:
                        we, wm = world.terrain(fx_c, fy_c)
                        bname = world.biome(we, wm, fx_c, fy_c)
                        if we < -0.42 or str(bname).lower() == "water":
                            in_water = True
                    elif has_is_water:
                        in_water = bool(world.is_water(fx_c, fy_c))

                h00, h10, h11, h01 = verts[j][i], verts[j][i + 1], verts[j + 1][i + 1], verts[j + 1][i]
                slope = max(abs(h10 - h00), abs(h01 - h00), abs(h11 - h10), abs(h11 - h01))

                if road_style is not None and in_water:
                    mat = "bridge"
                elif road_style is not None:
                    rs_low = road_style.lower()
                    if "dirt" in rs_low:
                        mat = "road_dirt"
                    elif "cobble" in rs_low:
                        mat = "road_cobble"
                    else:
                        mat = "road_paved"
                elif painted_terrain is not None:
                    mat = _TERRAIN_TO_ISO_MAT.get(painted_terrain, "park_grass")
                elif in_water:
                    mat = "water"
                elif slope >= 11.5:
                    mat = "cliff"
                else:
                    if bname is None:
                        bname = world.biome_at(fx_c, fy_c) if has_biome_at else "Grass"
                    bl = str(bname).lower()
                    t_flat = settlement_flatten_factor(fx_c, fy_c, world, settlements=ctx["settlements"]) if in_town_area else 0.0
                    if "snow" in bl:
                        mat = "snow"
                    elif "forest" in bl:
                        mat = "forest"
                    elif "farm" in bl:
                        mat = "farmland"
                    elif "sand" in bl:
                        mat = "sand"
                    elif slope >= 8.0 or ("rock" in bl and t_flat < 0.45 and not in_town_area):
                        mat = "stone"
                    elif in_town_area or t_flat >= 0.45:
                        mat = "town_turf"
                    elif "scrub" in bl:
                        mat = "bank"
                    else:
                        mat = "grass"

                gx_abs = self.origin_gx + i
                gy_abs = self.origin_gy + j
                row.append({
                    "mat": mat,
                    "slope": slope,
                    "tuft": _hash2(gx_abs, gy_abs, 101),
                    "tint": (_hash2(gx_abs, gy_abs, 202) - 0.5) * 14.0,
                    "flower": _hash2(gx_abs, gy_abs, 303) > 0.87 and mat in ("grass", "park_grass"),
                })
            tiles.append(row)

        self._verts = verts
        self._tiles = tiles
        self._arena_blds = [
            (bminx, bminy, bmaxx, bmaxy, b)
            for bminx, bminy, bmaxx, bmaxy, _pad_h, b in ctx["buildings"]
        ]
        # Precompute N x N surface height table (ground + building roofs) for O(1) picking & token placement!
        surf_z = []
        rel_sum = 0.0
        for j in range(n):
            fy_c = oy_ft + (j + 0.5) * 5.0
            py_u = fy_c * upf
            srow = []
            v0 = verts[j]
            v1 = verts[j + 1]
            for i in range(n):
                fx_c = ox_ft + (i + 0.5) * 5.0
                base = (v0[i] + v0[i + 1] + v1[i] + v1[i + 1]) * 0.25
                z_val = base
                if self._arena_blds:
                    pt_u = None
                    for bminx, bminy, bmaxx, bmaxy, b in self._arena_blds:
                        if bminx <= fx_c <= bmaxx and bminy <= fy_c <= bmaxy:
                            if pt_u is None:
                                pt_u = QPointF(fx_c * upf, py_u)
                            if b.contains_scene_point(pt_u):
                                if getattr(b, "has_player_inside", False):
                                    z_val = base + FLOOR_ELEVATION_FT.get(flr, 0.0)
                                else:
                                    z_val = base + building_height_ft(b)
                                break
                srow.append(z_val)
                rel_sum += base
            surf_z.append(srow)
        self._surf_z = surf_z
        self._road_centerlines = centerlines
        self._base_min_ft = lo_h if lo_h < 1e8 else 0.0
        self._max_rel_ft = max(15.0, (hi_h - self._base_min_ft) + 25.0)
        self._avg_rel_ft = (rel_sum / max(1, n * n)) - self._base_min_ft
        self._terrain_key = None

    # ---- Projection math
    def _rot_pt(self, x: float, y: float):
        n = float(self.grid_n)
        if self.rot == 0:
            return x, y
        if self.rot == 1:
            return n - y, x
        if self.rot == 2:
            return n - x, n - y
        return y, n - x

    def _metrics(self):
        w = max(1.0, float(self.width()))
        h = max(1.0, float(self.height()))
        n = float(self.grid_n)
        tw = min(w / (n + 2.2), (h * 1.45) / (n + 2.5), 42.0) * self.zoom
        th = tw * 0.52
        # Adapt vertical scale slightly for dramatic 60-100 ft mountain cliffs so everything fits cleanly!
        base_ft_z = tw * 0.072
        if self._max_rel_ft > 50.0:
            ft_z = base_ft_z * (50.0 / self._max_rel_ft) ** 0.45
        else:
            ft_z = base_ft_z
        ox = w * 0.5 + self.pan_x
        oy = h * 0.24 + self.pan_y
        return w, h, tw, th, ft_z, ox, oy

    def _proj(self, gx: float, gy: float, z_abs_ft: float, m) -> QPointF:
        _, _, tw, th, ft_z, ox, oy = m
        rx, ry = self._rot_pt(gx, gy)
        rel_z = z_abs_ft - self._base_min_ft
        return QPointF(
            ox + (rx - ry) * (tw * 0.5),
            oy + (rx + ry) * (th * 0.5) - rel_z * ft_z,
        )

    def _scene_to_local_grid(self, x_u: float, y_u: float):
        return (x_u / UNITS_PER_FT) / 5.0 - self.origin_gx, (y_u / UNITS_PER_FT) / 5.0 - self.origin_gy

    def _local_grid_to_scene(self, gx: float, gy: float) -> QPointF:
        return QPointF(
            (self.origin_gx + gx) * 5.0 * UNITS_PER_FT,
            (self.origin_gy + gy) * 5.0 * UNITS_PER_FT,
        )

    def _ground_ft_local(self, gx: float, gy: float) -> float:
        if not self._verts:
            return 0.0
        n = self.grid_n
        x0 = max(0, min(n, int(math.floor(gx))))
        y0 = max(0, min(n, int(math.floor(gy))))
        x1 = min(n, x0 + 1)
        y1 = min(n, y0 + 1)
        fx = max(0.0, min(1.0, gx - x0))
        fy = max(0.0, min(1.0, gy - y0))
        a = self._verts[y0][x0] * (1.0 - fx) + self._verts[y0][x1] * fx
        b = self._verts[y1][x0] * (1.0 - fx) + self._verts[y1][x1] * fx
        return a * (1.0 - fy) + b * fy

    def _surface_ft_tile(self, gx: int, gy: int) -> float:
        if self._surf_z and 0 <= gy < len(self._surf_z) and 0 <= gx < len(self._surf_z[gy]):
            if not self._arena_blds:
                return self._surf_z[gy][gx]
            # O(1) AABB check in pure Python so dynamic player-inside-building state stays live with zero scene.items() calls!
            fx_c = (self.origin_gx + gx + 0.5) * 5.0
            fy_c = (self.origin_gy + gy + 0.5) * 5.0
            for bminx, bminy, bmaxx, bmaxy, b in self._arena_blds:
                if bminx <= fx_c <= bmaxx and bminy <= fy_c <= bmaxy:
                    pt_u = QPointF(fx_c * UNITS_PER_FT, fy_c * UNITS_PER_FT)
                    if b.contains_scene_point(pt_u):
                        base = self._ground_ft_local(gx + 0.5, gy + 0.5)
                        if getattr(b, "has_player_inside", False):
                            return base + FLOOR_ELEVATION_FT.get(Floors.active, 0.0)
                        return base + building_height_ft(b)
            return self._surf_z[gy][gx]
        return self._ground_ft_local(gx + 0.5, gy + 0.5)

    def _vision_factor_scene(self, sp: QPointF) -> float:
        if not Vision.fog_on:
            return 1.0
        if not self.is_player and not Vision.show_on_dm:
            return 1.0
        if not Vision.visible_bbox.isEmpty() and Vision.visible_bbox.contains(sp):
            if Vision.visible.contains(sp):
                return 1.0
        if Vision.remember:
            eb = Vision.seen.controlPointRect()
            if not eb.isEmpty() and eb.contains(sp) and Vision.seen.contains(sp):
                return 0.62 if self.is_player else 0.78
        return 0.34 if self.is_player else 0.58

    # ---- Pan-independent cached diorama renderer (terrain + roads + static buildings/walls/props!)
    def _scene_static_sig(self):
        if self.scene is None:
            return (0, 0, Floors.active, ())
        undo_idx = self.main.undo.index() if hasattr(self.main, "undo") else 0
        inside_ids = tuple(
            id(b) for _, _, _, _, b in self._arena_blds if getattr(b, "has_player_inside", False)
        )
        return (len(self.scene.items()), undo_idx, Floors.active, inside_ids)

    def _ensure_terrain_cache(self, m):
        w, h, tw, th, ft_z, _ox, _oy = m
        scene_sig = self._scene_static_sig()
        key = (
            self.origin_gx, self.origin_gy, self.grid_n,
            self.rot, round(tw, 3), round(ft_z, 4),
            Elevation.version, Vision.version, Vision.fog_on, Vision.night,
            Vision.show_on_dm, Vision.remember, self.is_player, scene_sig,
        )
        if self._terrain_key == key and self._terrain_pm is not None:
            return

        n = self.grid_n
        verts = self._verts
        tiles = self._tiles
        if not verts:
            self._terrain_pm = None
            self._static_occluders = []
            self._terrain_key = key
            return

        # Gather static arena drawables (buildings, walls/fences, props) once per diorama cache build
        arena_rect_u = QRectF(
            self.origin_gx * 5.0 * UNITS_PER_FT,
            self.origin_gy * 5.0 * UNITS_PER_FT,
            n * 5.0 * UNITS_PER_FT,
            n * 5.0 * UNITS_PER_FT,
        )
        flr = Floors.active
        static_items = []
        max_extrude_ft = 18.0
        if self.scene is not None:
            for it in self.scene.items(arena_rect_u):
                if (getattr(it, "floor", "1F") or "1F") != flr:
                    continue
                if isinstance(it, BuildingItem):
                    c_u = it.sceneBoundingRect().center()
                    gx, gy = self._scene_to_local_grid(c_u.x(), c_u.y())
                    rx, ry = self._rot_pt(gx, gy)
                    bh = building_height_ft(it)
                    if bh > max_extrude_ft:
                        max_extrude_ft = bh
                    static_items.append((rx + ry - 0.15, "bld", it))
                elif isinstance(it, (DoorWallItem, FenceItem)):
                    c_u = it.sceneBoundingRect().center()
                    gx, gy = self._scene_to_local_grid(c_u.x(), c_u.y())
                    rx, ry = self._rot_pt(gx, gy)
                    static_items.append((rx + ry + 0.05, "wall", it))
                elif isinstance(it, PropItem):
                    c_u = it.sceneBoundingRect().center()
                    gx, gy = self._scene_to_local_grid(c_u.x(), c_u.y())
                    if -0.2 <= gx <= n + 0.2 and -0.2 <= gy <= n + 0.2:
                        rx, ry = self._rot_pt(gx, gy)
                        static_items.append((rx + ry + 0.1, "prop", it))
        static_items.sort(key=lambda t: t[0])

        # Compute exact local bounding box of the projected diorama (with ox=0, oy=0) including extruded building roofs!
        m0 = (w, h, tw, th, ft_z, 0.0, 0.0)
        base_cut = self._base_min_ft - 12.0
        min_x = 1e9
        max_x = -1e9
        min_y = 1e9
        max_y = -1e9
        for j in range(n + 1):
            row_v = verts[j]
            for i in range(n + 1):
                pt_top = self._proj(i, j, row_v[i], m0)
                pt_bot = self._proj(i, j, base_cut, m0)
                if pt_top.x() < min_x: min_x = pt_top.x()
                if pt_top.x() > max_x: max_x = pt_top.x()
                if pt_top.y() < min_y: min_y = pt_top.y()
                if pt_bot.y() > max_y: max_y = pt_bot.y()
        pad_x = 40.0
        pad_top = max(44.0, max_extrude_ft * ft_z + 28.0)
        pad_bot = 24.0
        bx0 = math.floor(min_x - pad_x)
        by0 = math.floor(min_y - pad_top)
        pw = max(1, int(math.ceil(max_x + pad_x - bx0)))
        ph = max(1, int(math.ceil(max_y + pad_bot - by0)))

        pm = QPixmap(pw, ph)
        # Opaque fill matching the canvas backdrop makes blitting a raw memcpy (4-6x faster than alpha-blending ARGB!)
        pm.fill(QColor("#0a1020" if Vision.night else "#0c111c"))
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing, True)
        ml = (w, h, tw, th, ft_z, -bx0, -by0)

        # 1. Depth-sorted terrain quads (smooth contoured slopes + crisp stratified sheer cliffs!)
        order = []
        for j in range(n):
            for i in range(n):
                rx, ry = self._rot_pt(i + 0.5, j + 0.5)
                order.append((rx + ry, i, j))
        order.sort(key=lambda t: t[0])

        sun_ang = -math.pi * 0.72 + self.rot * (math.pi * 0.5)
        lx, ly, lz = math.cos(sun_ang) * 0.55, math.sin(sun_ang) * 0.55, 0.82
        night_r = 0.74 if Vision.night else 1.0
        night_g = 0.80 if Vision.night else 1.0
        night_b = 1.05 if Vision.night else 1.0

        grid_pen = QPen(QColor(15, 23, 42, 42), 0.75)
        road_grid_pen = QPen(QColor(15, 23, 42, 22), 0.65)
        strata_pen = QPen(QColor(24, 16, 10, 125), 1.15)
        lip_pen = QPen(QColor(15, 10, 6, 160), 1.5)

        for _, gx, gy in order:
            t = tiles[gy][gx]
            h00, h10, h11, h01 = verts[gy][gx], verts[gy][gx + 1], verts[gy + 1][gx + 1], verts[gy + 1][gx]
            p00 = self._proj(gx, gy, h00, ml)
            p10 = self._proj(gx + 1, gy, h10, ml)
            p11 = self._proj(gx + 1, gy + 1, h11, ml)
            p01 = self._proj(gx, gy + 1, h01, ml)

            sx = ((h10 - h00) + (h11 - h01)) * 0.5
            sy = ((h01 - h00) + (h11 - h10)) * 0.5
            nx, ny, nz = -sx * 0.14, -sy * 0.14, 1.0
            nlen = math.sqrt(nx * nx + ny * ny + nz * nz)
            ndotl = max(0.52, min(1.30, (nx * lx + ny * ly + nz * lz) / nlen))

            sp_c = self._local_grid_to_scene(gx + 0.5, gy + 0.5)
            vis = self._vision_factor_scene(sp_c)
            shade = ndotl * vis

            mat = t["mat"]
            is_road_mat = False
            if mat == "water":
                r, g, b = 46, 122, 204
            elif mat in ("road", "road_paved"):
                r, g, b = 74, 80, 92
                is_road_mat = True
            elif mat == "road_cobble":
                r, g, b = 142, 132, 114
                is_road_mat = True
            elif mat == "road_dirt":
                r, g, b = 138, 110, 74
                is_road_mat = True
            elif mat == "bridge":
                r, g, b = 152, 108, 64
                is_road_mat = True
            elif mat == "park_grass":
                r, g, b = 122, 180, 88
            elif mat == "town_turf":
                r, g, b = 104, 114, 72
            elif mat == "forest":
                r, g, b = 56, 112, 62
            elif mat == "farmland":
                r, g, b = 176, 158, 86
            elif mat == "sand":
                r, g, b = 204, 186, 132
            elif mat == "bank":
                r, g, b = 136, 120, 82
            elif mat == "cliff":
                r, g, b = 114, 96, 82
            elif mat == "stone":
                r, g, b = 132, 138, 146
            elif mat == "snow":
                r, g, b = 216, 226, 238
            else:
                rel_h = max(0.0, ((h00 + h10 + h11 + h01) * 0.25) - self._base_min_ft)
                r = 76 + min(34.0, rel_h * 0.9)
                g = 128 + min(26.0, rel_h * 0.7)
                b = 60 + min(18.0, rel_h * 0.4)

            quad = QPolygonF([p00, p10, p11, p01])
            p.setPen(road_grid_pen if is_road_mat else grid_pen)
            tile_tint = (t["tint"] * 0.35 if is_road_mat else t["tint"]) * vis
            p.setBrush(_shade_color(r * night_r, g * night_g, b * night_b, shade, tile_tint))
            p.drawPolygon(quad)

            cx = (p00.x() + p10.x() + p11.x() + p01.x()) * 0.25
            cy = (p00.y() + p10.y() + p11.y() + p01.y()) * 0.25
            hval = ((gx * 73856093) ^ (gy * 19349663)) & 0xFFFF

            def _qpt(u: float, v: float) -> QPointF:
                iu, iv = 1.0 - u, 1.0 - v
                return QPointF(
                    p00.x() * iu * iv + p10.x() * u * iv + p11.x() * u * v + p01.x() * iu * v,
                    p00.y() * iu * iv + p10.y() * u * iv + p11.y() * u * v + p01.y() * iu * v,
                )

            if mat == "cliff":
                # Stratified rock face lines + crisp cliff lip shadow!
                p.setPen(strata_pen)
                for frac in (0.28, 0.55, 0.80):
                    a = QPointF(p00.x() + (p01.x() - p00.x()) * frac, p00.y() + (p01.y() - p00.y()) * frac)
                    b_pt = QPointF(p10.x() + (p11.x() - p10.x()) * frac, p10.y() + (p11.y() - p10.y()) * frac)
                    p.drawLine(a, b_pt)
                if t["slope"] >= 14.0:
                    p.setPen(lip_pen)
                    p.drawLine(p00, p10)
            elif mat == "road_cobble":
                # Illustrated staggered cobblestone facets with dark mortar & top-left highlight
                p.setPen(QPen(QColor(40, 35, 28, int(175 * vis)), 0.85))
                for cu, cv, dv in ((0.26, 0.27, 8), (0.72, 0.30, -10), (0.32, 0.72, -6), (0.76, 0.74, 12)):
                    pt = _qpt(cu, cv)
                    p.setBrush(_shade_color((148 + dv) * night_r, (138 + dv) * night_g, (118 + dv) * night_b, shade))
                    p.drawEllipse(pt, max(2.2, tw * 0.12), max(1.3, tw * 0.068))
                # Stone curb edge where bordering non-road tiles
                curb_pen = QPen(QColor(56, 48, 38, int(185 * vis)), 1.6)
                p.setPen(curb_pen)
                for dx, dy, ea, eb in ((0, -1, p00, p10), (1, 0, p10, p11), (0, 1, p11, p01), (-1, 0, p01, p00)):
                    nx_i, ny_i = gx + dx, gy + dy
                    if 0 <= nx_i < n and 0 <= ny_i < n and not str(tiles[ny_i][nx_i]["mat"]).startswith("road"):
                        p.drawLine(ea, eb)
            elif mat in ("road", "road_paved"):
                # Asphalt aggregate grain + occasional weathered tar crack + crisp curb
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(130, 140, 155, int(75 * vis)))
                p.drawEllipse(_qpt(0.28 + (hval & 7) * 0.04, 0.35), 1.1, 0.7)
                p.setBrush(QColor(34, 38, 46, int(95 * vis)))
                p.drawEllipse(_qpt(0.68, 0.62 - ((hval >> 3) & 7) * 0.03), 1.1, 0.7)
                if (hval % 5) == 0:
                    p.setPen(QPen(QColor(24, 28, 36, int(130 * vis)), 0.85))
                    p.drawLine(_qpt(0.22, 0.35), _qpt(0.55, 0.52))
                    p.drawLine(_qpt(0.55, 0.52), _qpt(0.78, 0.44))
                curb_pen = QPen(QColor(168, 176, 190, int(155 * vis)), 1.6)
                p.setPen(curb_pen)
                for dx, dy, ea, eb in ((0, -1, p00, p10), (1, 0, p10, p11), (0, 1, p11, p01), (-1, 0, p01, p00)):
                    nx_i, ny_i = gx + dx, gy + dy
                    if 0 <= nx_i < n and 0 <= ny_i < n and not str(tiles[ny_i][nx_i]["mat"]).startswith("road"):
                        p.drawLine(ea, eb)
            elif mat == "road_dirt":
                # Subtle worn wheel-rut dashes + scattered pebbles
                p.setPen(QPen(QColor(78, 56, 32, int(115 * vis)), 1.1))
                p.drawLine(_qpt(0.24, 0.25), _qpt(0.24, 0.75))
                p.drawLine(_qpt(0.74, 0.25), _qpt(0.74, 0.75))
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(186, 168, 134, int(145 * vis)))
                p.drawEllipse(_qpt(0.48 + (hval & 3) * 0.05, 0.45), 1.5, 0.9)
                p.setBrush(QColor(92, 68, 42, int(135 * vis)))
                p.drawEllipse(_qpt(0.35, 0.68), 1.3, 0.8)
            elif mat == "water":
                # Layered stylized ripples + shoreline foam where adjacent to land
                p.setPen(QPen(QColor(224, 244, 255, int(125 * vis)), 1.15))
                p.drawLine(QPointF(cx - tw * 0.17, cy - 0.8), QPointF(cx + tw * 0.13, cy - 0.3))
                p.setPen(QPen(QColor(24, 66, 112, int(95 * vis)), 1.0))
                p.drawLine(QPointF(cx - tw * 0.11, cy + 2.2), QPointF(cx + tw * 0.16, cy + 2.5))
                foam_pen = QPen(QColor(210, 240, 255, int(165 * vis)), 1.8)
                p.setPen(foam_pen)
                for dx, dy, ea, eb in ((0, -1, p00, p10), (1, 0, p10, p11), (0, 1, p11, p01), (-1, 0, p01, p00)):
                    nx_i, ny_i = gx + dx, gy + dy
                    if 0 <= nx_i < n and 0 <= ny_i < n and tiles[ny_i][nx_i]["mat"] != "water":
                        p.drawLine(ea, eb)
            elif mat == "farmland":
                # Perspective-correct plowed furrow rows + crop stubble ticks
                p.setPen(QPen(QColor(96, 74, 34, int(135 * vis)), 1.1))
                for fv in (0.24, 0.52, 0.80):
                    p.drawLine(_qpt(0.08, fv), _qpt(0.92, fv))
                p.setPen(QPen(QColor(228, 208, 120, int(125 * vis)), 0.9))
                for fv in (0.34, 0.64):
                    p.drawLine(_qpt(0.14, fv), _qpt(0.86, fv))
            elif mat == "sand":
                # Wind-swept dune ripple crest & tiny pebbles
                p.setPen(QPen(QColor(156, 128, 76, int(105 * vis)), 1.1))
                p.drawLine(_qpt(0.16, 0.42), _qpt(0.82, 0.54))
                p.setPen(QPen(QColor(250, 240, 206, int(125 * vis)), 0.95))
                p.drawLine(_qpt(0.18, 0.36), _qpt(0.80, 0.48))
            elif mat == "stone":
                # Faceted rock cracks & mineral glint
                p.setPen(QPen(QColor(46, 52, 60, int(145 * vis)), 1.0))
                p.drawLine(_qpt(0.20, 0.30), _qpt(0.54, 0.52))
                p.drawLine(_qpt(0.54, 0.52), _qpt(0.82, 0.36))
                p.drawLine(_qpt(0.54, 0.52), _qpt(0.46, 0.82))
            elif mat == "snow":
                # Crisp pale-blue snowdrift contour & frost sparkle
                p.setPen(QPen(QColor(148, 178, 212, int(115 * vis)), 1.1))
                p.drawLine(_qpt(0.18, 0.58), _qpt(0.80, 0.44))
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(255, 255, 255, int(205 * vis)))
                p.drawEllipse(_qpt(0.45, 0.36), 1.3, 1.3)
            elif mat == "bridge":
                p.setPen(QPen(QColor(54, 32, 14, int(140 * vis)), 1.2))
                for fv in (0.25, 0.50, 0.75):
                    p.drawLine(_qpt(0.05, fv), _qpt(0.95, fv))
            elif mat == "forest":
                # Illustrated fern frond + fallen russet leaf specks
                if t["tuft"] > 0.42:
                    p.setPen(QPen(_shade_color(84 * night_r, 152 * night_g, 74 * night_b, shade), 1.15))
                    p.drawLine(QPointF(cx, cy + 1.0), QPointF(cx - 3.2, cy - 2.6))
                    p.drawLine(QPointF(cx, cy + 1.0), QPointF(cx + 3.0, cy - 2.4))
                    p.drawLine(QPointF(cx, cy + 1.0), QPointF(cx, cy - 3.4))
                if (hval % 3) == 0:
                    p.setPen(Qt.NoPen)
                    p.setBrush(QColor(154, 112, 56, int(165 * vis)))
                    p.drawEllipse(_qpt(0.66, 0.62), 1.6, 1.0)
            elif mat in ("grass", "park_grass", "town_turf") and t["tuft"] > 0.50:
                # Illustrated V-tuft grass blades + optional wildflower speck
                tx = cx + (t["tuft"] - 0.72) * 7.5
                ty = cy + 0.8
                tr_g = 158 if mat == "park_grass" else 138
                p.setPen(QPen(_shade_color(68 * night_r, tr_g * night_g, 52 * night_b, shade), 1.15, Qt.SolidLine, Qt.RoundCap))
                p.drawLine(QPointF(tx, ty), QPointF(tx - 2.4, ty - 3.4))
                p.drawLine(QPointF(tx, ty), QPointF(tx + 0.4, ty - 4.0))
                p.drawLine(QPointF(tx, ty), QPointF(tx + 2.6, ty - 3.0))
                if t["flower"]:
                    p.setPen(Qt.NoPen)
                    p.setBrush(QColor(254, 240, 138, int(215 * vis)))
                    p.drawEllipse(QPointF(tx + 2.8, ty - 2.0), 1.3, 1.3)

        # 1b. Crisp dashed centerlines projected onto paved roads (following road elevation!)
        if self._road_centerlines:
            dash_pen = QPen(QColor(241, 245, 249, 175), max(1.2, 1.5 * self.zoom), Qt.DashLine)
            dash_pen.setDashPattern([4.0, 4.0])
            p.setPen(dash_pen)
            p.setBrush(Qt.NoBrush)
            for rstyle, (gx0, gy0, gx1, gy1) in self._road_centerlines:
                if "paved" not in rstyle.lower():
                    continue
                seg_len = math.hypot(gx1 - gx0, gy1 - gy0)
                steps = max(1, int(math.ceil(seg_len / 1.5)))
                path = QPainterPath()
                for s_i in range(steps + 1):
                    frac = s_i / steps
                    gx = gx0 + (gx1 - gx0) * frac
                    gy = gy0 + (gy1 - gy0) * frac
                    pt_p = self._proj(gx, gy, self._ground_ft_local(gx, gy) + 0.15, ml)
                    if s_i == 0:
                        path.moveTo(pt_p)
                    else:
                        path.lineTo(pt_p)
                p.drawPath(path)

        # 2. Earthy cross-section diorama skirt along the two forward edges (with 5 ft contour marks!)
        edge_a, edge_b = [], []
        for i in range(n + 1):
            if self.rot == 0:
                edge_a.append((i, n))
                edge_b.append((n, i))
            elif self.rot == 1:
                edge_a.append((n, n - i))
                edge_b.append((i, 0))
            elif self.rot == 2:
                edge_a.append((n - i, 0))
                edge_b.append((0, n - i))
            else:
                edge_a.append((0, i))
                edge_b.append((n - i, n))

        for pts, c_top, c_bot in (
            (edge_a, QColor("#6b4c32"), QColor("#3c2919")),
            (edge_b, QColor("#4d3522"), QColor("#2a1b10")),
        ):
            for idx in range(len(pts) - 1):
                x0, y0 = pts[idx]
                x1, y1 = pts[idx + 1]
                p0 = self._proj(x0, y0, verts[y0][x0], ml)
                p1 = self._proj(x1, y1, verts[y1][x1], ml)
                b0 = self._proj(x0, y0, base_cut, ml)
                b1 = self._proj(x1, y1, base_cut, ml)
                grad = QLinearGradient(0, p0.y(), 0, b0.y())
                grad.setColorAt(0.0, c_top)
                grad.setColorAt(1.0, c_bot)
                p.setPen(Qt.NoPen)
                p.setBrush(QBrush(grad))
                p.drawPolygon(QPolygonF([p0, p1, b1, b0]))
                # 5 ft strata ticks on cross-section cut
                p.setPen(QPen(QColor(15, 10, 6, 80), 0.9))
                z_lo = math.ceil(base_cut / 5.0) * 5.0
                z_hi = min(verts[y0][x0], verts[y1][x1])
                z_cur = z_lo
                while z_cur < z_hi:
                    p.drawLine(self._proj(x0, y0, z_cur, ml), self._proj(x1, y1, z_cur, ml))
                    z_cur += 5.0

        # 3. Bake static buildings, walls/fences, and props right into the cached diorama QPixmap!
        # Record their screen-relative bounding boxes so paintEvent only overdraws 0-2 foreground occluders over tokens!
        occluders = []
        nf = float(n)
        for depth, kind, it in static_items:
            if kind == "bld":
                self._draw_building(p, it, ml)
                raw_c = [self._scene_to_local_grid(x, y) for x, y in it.world_corners()]
                clipped = _clip_poly_to_box(raw_c, 0.0, 0.0, nf, nf)
                if len(clipped) >= 3:
                    czs = [self._ground_ft_local(gx, gy) for gx, gy in clipped]
                    bz, tz = min(czs), max(czs) + building_height_ft(it)
                    pts_b = [self._proj(gx, gy, bz, m0) for gx, gy in clipped]
                    pts_t = [self._proj(gx, gy, tz, m0) for gx, gy in clipped]
                    xs = [pt.x() for pt in pts_b] + [pt.x() for pt in pts_t]
                    ys = [pt.y() for pt in pts_b] + [pt.y() for pt in pts_t]
                    occluders.append((depth, "bld", it, min(xs) - 8.0, min(ys) - 16.0, max(xs) + 8.0, max(ys) + 8.0))
            elif kind == "wall":
                self._draw_wall_or_fence(p, it, ml)
                pts = getattr(it, "pts", None) or []
                if len(pts) >= 2:
                    pos = it.pos()
                    gpts = [self._scene_to_local_grid(pt.x() + pos.x(), pt.y() + pos.y()) for pt in pts]
                    proj_b = [self._proj(gx, gy, self._ground_ft_local(gx, gy), m0) for gx, gy in gpts]
                    proj_t = [self._proj(gx, gy, self._ground_ft_local(gx, gy) + 10.0, m0) for gx, gy in gpts]
                    xs = [pt.x() for pt in proj_b] + [pt.x() for pt in proj_t]
                    ys = [pt.y() for pt in proj_b] + [pt.y() for pt in proj_t]
                    occluders.append((depth, "wall", it, min(xs) - 6.0, min(ys) - 6.0, max(xs) + 6.0, max(ys) + 6.0))
            else:
                self._draw_prop(p, it, ml)
                c_u = it.sceneBoundingRect().center()
                gx, gy = self._scene_to_local_grid(c_u.x(), c_u.y())
                pt = self._proj(gx, gy, self._ground_ft_local(gx, gy), m0)
                sc = max(0.65, min(1.5, (it.w / (CELL * 1.4)))) * self.zoom
                occluders.append((depth, "prop", it, pt.x() - 16.0 * sc, pt.y() - 28.0 * sc, pt.x() + 16.0 * sc, pt.y() + 8.0 * sc))

        p.end()
        self._terrain_pm = pm
        self._terrain_bx0 = bx0
        self._terrain_by0 = by0
        self._terrain_tw = tw
        self._static_occluders = occluders
        self._terrain_key = key

    # ---- Paint buildings, walls, trees, tokens, and 3D ruler
    def _draw_building(self, p: QPainter, b: BuildingItem, m):
        corners_u = b.world_corners()
        raw_corners = [self._scene_to_local_grid(x, y) for x, y in corners_u]
        # Clip footprint cleanly to diorama bounds [0, grid_n] x [0, grid_n] so edge buildings never float in space!
        n_f = float(self.grid_n)
        g_corners = _clip_poly_to_box(raw_corners, 0.0, 0.0, n_f, n_f)
        if len(g_corners) < 3:
            return
        k_n = len(g_corners)
        corner_zs = [self._ground_ft_local(gx, gy) for gx, gy in g_corners]
        base_z = min(corner_zs)
        wall_h = building_height_ft(b)
        top_z = max(corner_zs) + wall_h

        sp_c = b.sceneBoundingRect().center()
        vis = self._vision_factor_scene(sp_c)
        if self.is_player and Vision.fog_on and id(b) not in Vision.shown_ids and not getattr(b, "has_player_inside", False):
            return

        bot = [self._proj(gx, gy, base_z, m) for gx, gy in g_corners]
        top = [self._proj(gx, gy, top_z, m) for gx, gy in g_corners]
        base_col = b._base_color() if hasattr(b, "_base_color") else QColor("#64748b")
        wall_a = _shade_color(base_col.red(), base_col.green(), base_col.blue(), 0.85 * vis)
        wall_b = _shade_color(base_col.red(), base_col.green(), base_col.blue(), 0.62 * vis)
        roof_col = _shade_color(base_col.red(), base_col.green(), base_col.blue(), 1.02 * vis)

        p.save()
        # Ground cast shadow
        sox, soy = 10.0 * self.zoom, 5.0 * self.zoom
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(6, 10, 18, int(85 * vis)))
        p.drawPolygon(QPolygonF([QPointF(pt.x() + sox, pt.y() + soy) for pt in bot]))

        # Fade walls & open roof if player is inside building!
        open_inside = bool(getattr(b, "has_player_inside", False))
        if open_inside:
            p.setPen(QPen(QColor(226, 232, 240, 140), 1.4))
            p.setBrush(_shade_color(68, 54, 42, vis))
            p.drawPolygon(QPolygonF(bot))
            p.setOpacity(0.32)

        # Draw front-facing walls (outward normal pointing downward in screen space, works for any clipped convex polygon!)
        # Ensure consistent screen-space winding (positive signed area = CW in Qt Y-down coords)
        area2 = 0.0
        for i in range(k_n):
            j = (i + 1) % k_n
            area2 += bot[i].x() * bot[j].y() - bot[j].x() * bot[i].y()
        sign = 1.0 if area2 >= 0.0 else -1.0
        mid_x = sum(pt.x() for pt in bot) / k_n
        _, _, _, _, ft_z, _, _ = m
        for i in range(k_n):
            j = (i + 1) % k_n
            ex = bot[j].x() - bot[i].x()
            ey = bot[j].y() - bot[i].y()
            # Outward normal for CW polygon in Y-down screen space is (ey, -ex) * sign -> front-facing when ny > 0
            out_ny = -ex * sign
            if out_ny <= 1e-3:
                continue
            is_right = (bot[i].x() + bot[j].x()) * 0.5 > mid_x
            p.setPen(QPen(QColor(15, 23, 42, 140), 1.0))
            p.setBrush(wall_b if is_right else wall_a)
            p.drawPolygon(QPolygonF([bot[i], bot[j], top[j], top[i]]))
            # Subtle lit windows on facade (only on walls wide enough after clipping)
            edge_px = math.hypot(ex, ey)
            if wall_h >= 10.0 and not open_inside and edge_px >= 28.0 * self.zoom:
                for frac in (0.30, 0.70):
                    wx = bot[i].x() + ex * frac
                    wy = bot[i].y() + ey * frac - wall_h * ft_z * 0.52
                    p.setBrush(QColor(254, 240, 138, int(195 * vis)))
                    p.setPen(QPen(QColor(30, 20, 12, 180), 0.9))
                    p.drawRect(QRectF(wx - 3.0 * self.zoom, wy - 2.6 * self.zoom, 6.0 * self.zoom, 5.2 * self.zoom))

        # Roof
        if not open_inside:
            p.setPen(QPen(QColor(226, 232, 240, 120), 1.3))
            p.setBrush(roof_col)
            p.drawPolygon(QPolygonF(top))
            # Illustrated roof course lines (shingles / ribs) + subtle sunlit/shadow half split on quad roofs
            if k_n == 4:
                t0, t1, t2, t3 = top[0], top[1], top[2], top[3]
                d01 = math.hypot(t1.x() - t0.x(), t1.y() - t0.y())
                d12 = math.hypot(t2.x() - t1.x(), t2.y() - t1.y())
                # Draw subtle darker shadow half + shingle/rib courses along the longer roof axis
                if d01 >= d12:
                    m_l = QPointF((t0.x() + t3.x()) * 0.5, (t0.y() + t3.y()) * 0.5)
                    m_r = QPointF((t1.x() + t2.x()) * 0.5, (t1.y() + t2.y()) * 0.5)
                    p.setPen(Qt.NoPen)
                    p.setBrush(QColor(10, 14, 22, int(42 * vis)))
                    p.drawPolygon(QPolygonF([m_l, m_r, t2, t3]))
                    course_pen = QPen(QColor(15, 20, 28, int(72 * vis)), 0.9)
                    p.setPen(course_pen)
                    for cf in (0.18, 0.34, 0.66, 0.82):
                        a = QPointF(t0.x() + (t3.x() - t0.x()) * cf, t0.y() + (t3.y() - t0.y()) * cf)
                        b_pt = QPointF(t1.x() + (t2.x() - t1.x()) * cf, t1.y() + (t2.y() - t1.y()) * cf)
                        p.drawLine(a, b_pt)
                    p.setPen(QPen(QColor(245, 248, 255, int(110 * vis)), 1.3))
                    p.drawLine(m_l, m_r)
                else:
                    m_t = QPointF((t0.x() + t1.x()) * 0.5, (t0.y() + t1.y()) * 0.5)
                    m_b = QPointF((t3.x() + t2.x()) * 0.5, (t3.y() + t2.y()) * 0.5)
                    p.setPen(Qt.NoPen)
                    p.setBrush(QColor(10, 14, 22, int(42 * vis)))
                    p.drawPolygon(QPolygonF([m_t, t1, t2, m_b]))
                    course_pen = QPen(QColor(15, 20, 28, int(72 * vis)), 0.9)
                    p.setPen(course_pen)
                    for cf in (0.18, 0.34, 0.66, 0.82):
                        a = QPointF(t0.x() + (t1.x() - t0.x()) * cf, t0.y() + (t1.y() - t0.y()) * cf)
                        b_pt = QPointF(t3.x() + (t2.x() - t3.x()) * cf, t3.y() + (t2.y() - t3.y()) * cf)
                        p.drawLine(a, b_pt)
                    p.setPen(QPen(QColor(245, 248, 255, int(110 * vis)), 1.3))
                    p.drawLine(m_t, m_b)
            # Roof height + label tag
            rc = QPointF(sum(pt.x() for pt in top) / k_n, sum(pt.y() for pt in top) / k_n)
            lbl = b.label or b.kind
            rel_top = top_z - self._base_min_ft
            tag = f"{lbl} ({rel_top:+.0f}ft)" if lbl else f"+{rel_top:.0f}ft"
            p.setFont(self._font_bld)
            p.setPen(QColor(248, 250, 252, int(225 * vis)))
            p.drawText(QRectF(rc.x() - 60, rc.y() - 9, 120, 18), Qt.AlignCenter, tag)
        p.restore()

    def _draw_wall_or_fence(self, p: QPainter, it, m):
        pts = getattr(it, "pts", None) or []
        if len(pts) < 2:
            return
        pos = it.pos()
        is_door = isinstance(it, DoorWallItem)
        h_ft = 10.0 if is_door else (5.0 if getattr(it, "style", "Wood") == "Wood" else 8.0)
        if is_door and getattr(it, "is_open", False):
            h_ft = 2.0
        col = QColor("#f59e0b") if (is_door and getattr(it, "is_door", False)) else (
            QColor("#60a5fa") if is_door else QColor("#8b6b4a")
        )
        p.save()
        for idx in range(len(pts) - 1):
            p1_u = pts[idx] + pos
            p2_u = pts[idx + 1] + pos
            g1 = self._scene_to_local_grid(p1_u.x(), p1_u.y())
            g2 = self._scene_to_local_grid(p2_u.x(), p2_u.y())
            z1 = self._ground_ft_local(*g1)
            z2 = self._ground_ft_local(*g2)
            b1 = self._proj(g1[0], g1[1], z1, m)
            b2 = self._proj(g2[0], g2[1], z2, m)
            t1 = self._proj(g1[0], g1[1], z1 + h_ft, m)
            t2 = self._proj(g2[0], g2[1], z2 + h_ft, m)
            p.setPen(QPen(QColor(15, 23, 42, 160), 1.0))
            p.setBrush(QColor(col.red(), col.green(), col.blue(), 195))
            p.drawPolygon(QPolygonF([b1, b2, t2, t1]))
        p.restore()

    def _draw_prop(self, p: QPainter, pr: PropItem, m):
        c_u = pr.sceneBoundingRect().center()
        gx, gy = self._scene_to_local_grid(c_u.x(), c_u.y())
        vis = self._vision_factor_scene(c_u)
        if self.is_player and Vision.fog_on and not Vision.show.contains(c_u):
            return
        z = self._ground_ft_local(gx, gy)
        pt = self._proj(gx, gy, z, m)
        sc = max(0.65, min(1.5, (pr.w / (CELL * 1.4)))) * self.zoom
        kind = str(getattr(pr, "kind", "")).lower()

        p.save()
        p.setPen(Qt.NoPen)
        if "tree" in kind or "pine" in kind or "bush" in kind:
            p.setBrush(QColor(8, 16, 10, int(90 * vis)))
            p.drawEllipse(QPointF(pt.x() + 4.5 * sc, pt.y() + 1.5 * sc), 9.5 * sc, 4.5 * sc)
            p.setBrush(_shade_color(92, 62, 38, vis))
            p.drawRect(QRectF(pt.x() - 2.0 * sc, pt.y() - 11.5 * sc, 4.0 * sc, 12.0 * sc))
            for dx, dy, rad, rgb in (
                (0.0, -14.5, 9.0, (30, 76, 36)),
                (-5.0, -12.5, 6.4, (38, 92, 42)),
                (5.0, -12.0, 6.2, (26, 68, 32)),
                (-2.2, -18.0, 7.0, (56, 126, 52)),
                (2.8, -17.0, 5.6, (48, 112, 46)),
                (-3.0, -20.5, 4.4, (92, 166, 72)),
            ):
                p.setBrush(_shade_color(rgb[0], rgb[1], rgb[2], vis))
                p.drawEllipse(QPointF(pt.x() + dx * sc, pt.y() + dy * sc), rad * sc, rad * sc)
        elif "rock" in kind or "boulder" in kind:
            p.setBrush(QColor(10, 14, 20, int(75 * vis)))
            p.drawEllipse(QPointF(pt.x() + 2 * sc, pt.y() + 1 * sc), 7.0 * sc, 3.5 * sc)
            p.setBrush(_shade_color(108, 116, 126, vis))
            p.drawEllipse(QPointF(pt.x(), pt.y() - 2.5 * sc), 6.0 * sc, 4.0 * sc)
            p.setBrush(_shade_color(154, 164, 174, vis))
            p.drawEllipse(QPointF(pt.x() - 1.8 * sc, pt.y() - 4.0 * sc), 3.0 * sc, 1.8 * sc)
        else:
            # Generic 2.5D crate / car / furniture marker
            p.setBrush(QColor(10, 14, 20, int(80 * vis)))
            p.drawEllipse(QPointF(pt.x() + 2 * sc, pt.y() + 1 * sc), 6.5 * sc, 3.2 * sc)
            col = QColor("#b45309") if ("crate" in kind or "table" in kind or "bed" in kind or "chest" in kind) else QColor("#64748b")
            p.setBrush(_shade_color(col.red(), col.green(), col.blue(), vis))
            p.setPen(QPen(QColor(15, 23, 42, 160), 0.9))
            p.drawRoundedRect(QRectF(pt.x() - 5.5 * sc, pt.y() - 7.0 * sc, 11.0 * sc, 7.0 * sc), 2, 2)
        p.restore()

    def _draw_token(self, p: QPainter, tok: TokenItem, m):
        c_u = tok.center()
        if self.is_player and Vision.fog_on and not tok.player and not Vision.visible.contains(c_u):
            return
        gx, gy = self._scene_to_local_grid(c_u.x(), c_u.y())
        ix = max(0, min(self.grid_n - 1, int(math.floor(gx))))
        iy = max(0, min(self.grid_n - 1, int(math.floor(gy))))
        surf_ft = self._surface_ft_tile(ix, iy)
        alt_ft = float(getattr(tok, "altitude_ft", 0.0) or 0.0)
        tot_ft = surf_ft + alt_ft

        g_pt = self._proj(gx, gy, surf_ft, m)
        t_pt = self._proj(gx, gy, tot_ft, m)
        rad = max(9.0, 10.5 * self.zoom * (0.85 + 0.25 * min(3, tok.size)))

        p.save()
        if alt_ft >= 1.0:
            # Flying shadow + vertical drop-line
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 115))
            p.drawEllipse(g_pt, rad * 0.85, rad * 0.42)
            p.setPen(QPen(QColor("#fb923c"), 1.8, Qt.DashLine))
            p.drawLine(g_pt, t_pt)
        else:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 100))
            p.drawEllipse(QPointF(t_pt.x(), t_pt.y() + 1.5), rad * 0.92, rad * 0.46)

        cy = t_pt.y() - rad * 0.95
        disc_c = QPointF(t_pt.x(), cy)
        sel = (self.selected_token is tok) or tok.isSelected()
        p.setBrush(tok.color)
        p.setPen(QPen(QColor("#facc15") if sel else QColor("#f8fafc"), 2.8 if sel else 2.0))
        p.drawEllipse(disc_c, rad, rad)

        # Initials (reuse cached QFont per pixel size)
        px_sz = max(10, int(round(rad * 0.85)))
        tfont = self._font_tok_cache.get(px_sz)
        if tfont is None:
            tfont = QFont()
            tfont.setBold(True)
            tfont.setPixelSize(px_sz)
            self._font_tok_cache[px_sz] = tfont
        p.setFont(tfont)
        p.setPen(QColor("#ffffff"))
        p.drawText(QRectF(disc_c.x() - rad, disc_c.y() - rad, rad * 2, rad * 2), Qt.AlignCenter, tok.initials or "?")

        # Status dots
        for s_idx, s_name in enumerate((tok.statuses or [])[:4]):
            ang = -math.pi * 0.25 + s_idx * 0.55
            p.setBrush(QColor(STATUS_COLORS.get(s_name, "#ffffff")))
            p.setPen(QPen(QColor("#0f172a"), 1.2))
            p.drawEllipse(QPointF(disc_c.x() + math.cos(ang) * rad, disc_c.y() + math.sin(ang) * rad), 3.3, 3.3)

        # Relative combat elevation badge
        rel_ft = tot_ft - self._base_min_ft
        badge = f"+{rel_ft:.0f}ft ✈" if alt_ft >= 1.0 else f"{rel_ft:+.0f}ft"
        p.setFont(self._font_badge)
        bw = self._fm_badge.horizontalAdvance(badge) + 8.0
        box = QRectF(disc_c.x() - bw * 0.5, disc_c.y() - rad - 16.0, bw, 14.0)
        p.setPen(QPen(QColor("#f59e0b") if alt_ft >= 1.0 else QColor(148, 163, 184, 140), 1.0))
        p.setBrush(QColor(15, 23, 42, 225))
        p.drawRoundedRect(box, 3.5, 3.5)
        p.setPen(QColor("#fdba74") if alt_ft >= 1.0 else QColor("#e2e8f0"))
        p.drawText(box, Qt.AlignCenter, badge)
        p.restore()

    def _draw_ruler(self, p: QPainter, m):
        if self.ruler_a is None or self.ruler_b is None:
            return
        ax, ay, az = self.ruler_a
        bx, by, bz = self.ruler_b
        pa = self._proj(ax + 0.5, ay + 0.5, az, m)
        pb = self._proj(bx + 0.5, by + 0.5, bz, m)
        p_corner = self._proj(bx + 0.5, by + 0.5, az, m)

        sa = self._local_grid_to_scene(ax + 0.5, ay + 0.5)
        sb = self._local_grid_to_scene(bx + 0.5, by + 0.5)
        xy_ft, dz_ft, d3_ft = measure_distance_3d_ft(sa, sb, az, bz)

        z_arrow = f"+{dz_ft:.0f}ft ↑" if dz_ft > 0.5 else (f"{dz_ft:.0f}ft ↓" if dz_ft < -0.5 else "0ft")
        self.readoutChanged.emit(f"XY {xy_ft:.0f} ft · Z {z_arrow} · 3D {d3_ft:.0f} ft")

        p.save()
        if abs(dz_ft) >= 1.0:
            p.setPen(QPen(QColor(56, 189, 248, 210), 2.0, Qt.DashLine))
            p.drawLine(QPointF(pa.x(), pa.y() - 6), QPointF(p_corner.x(), p_corner.y() - 6))

            p.setPen(QPen(QColor("#fbbf24"), 2.6, Qt.DotLine))
            p.drawLine(QPointF(p_corner.x(), p_corner.y() - 6), QPointF(pb.x(), pb.y() - 6))

            my = (p_corner.y() + pb.y()) * 0.5 - 6
            p.setFont(self._font_ruler_z)
            ztxt = f"{dz_ft:+.0f} ft {'↑' if dz_ft > 0 else '↓'}"
            zw = self._fm_ruler_z.horizontalAdvance(ztxt) + 10.0
            zbox = QRectF(p_corner.x() + 6.0, my - 9.0, zw, 18.0)
            p.setBrush(QColor(15, 23, 42, 235))
            p.setPen(QPen(QColor("#fbbf24"), 1.2))
            p.drawRoundedRect(zbox, 4, 4)
            p.setPen(QColor("#fde68a"))
            p.drawText(zbox, Qt.AlignCenter, ztxt)

        p.setPen(QPen(QColor("#38bdf8"), 2.8))
        p.drawLine(QPointF(pa.x(), pa.y() - 6), QPointF(pb.x(), pb.y() - 6))
        p.setBrush(QColor("#38bdf8"))
        p.setPen(QPen(QColor("#ffffff"), 1.4))
        for pt in (pa, pb):
            p.drawEllipse(QPointF(pt.x(), pt.y() - 6), 4.5, 4.5)

        mid = QPointF((pa.x() + pb.x()) * 0.5, (pa.y() + pb.y()) * 0.5 - 16.0)
        lbl = f"3D: {d3_ft:.0f} ft  (XY {xy_ft:.0f})"
        p.setFont(self._font_ruler)
        lw = self._fm_ruler.horizontalAdvance(lbl) + 14.0
        box = QRectF(mid.x() - lw * 0.5, mid.y() - 10.0, lw, 20.0)
        p.setBrush(QColor(15, 23, 42, 240))
        p.setPen(QPen(QColor("#38bdf8"), 1.5))
        p.drawRoundedRect(box, 6, 6)
        p.setPen(QColor("#f8fafc"))
        p.drawText(box, Qt.AlignCenter, lbl)
        p.restore()

    def paintEvent(self, e):
        if not self._verts:
            self.rebuild_terrain()
        m = self._metrics()
        if not (self._is_zooming and self._terrain_pm is not None and self._terrain_tw > 1e-4):
            self._ensure_terrain_cache(m)

        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#0a1020" if Vision.night else "#0c111c"))
        if self._terrain_pm is not None:
            _, _, tw, _, _, ox, oy = m
            if self._is_zooming and self._terrain_tw > 1e-4 and abs(tw - self._terrain_tw) > 1e-3:
                sc = tw / self._terrain_tw
                dst = QRectF(
                    ox + self._terrain_bx0 * sc,
                    oy + self._terrain_by0 * sc,
                    self._terrain_pm.width() * sc,
                    self._terrain_pm.height() * sc,
                )
                p.drawPixmap(dst, self._terrain_pm, QRectF(0.0, 0.0, self._terrain_pm.width(), self._terrain_pm.height()))
            else:
                p.drawPixmap(int(round(ox + self._terrain_bx0)), int(round(oy + self._terrain_by0)), self._terrain_pm)
        p.setRenderHint(QPainter.Antialiasing, True)

        # Hover highlight quad
        if not self.is_player and self.hover_tile is not None:
            hx, hy = self.hover_tile
            if 0 <= hx < self.grid_n and 0 <= hy < self.grid_n:
                v = self._verts
                quad = QPolygonF([
                    self._proj(hx, hy, v[hy][hx], m),
                    self._proj(hx + 1, hy, v[hy][hx + 1], m),
                    self._proj(hx + 1, hy + 1, v[hy + 1][hx + 1], m),
                    self._proj(hx, hy + 1, v[hy + 1][hx], m),
                ])
                p.setPen(QPen(QColor("#facc15"), 2.0))
                p.setBrush(QColor(250, 204, 21, 38))
                p.drawPolygon(quad)

        # Dynamic foreground pass: O(active tokens) via WeakSet (zero 2,500-item scene.items() scan per frame!)
        n = self.grid_n
        flr = Floors.active
        _, _, tw_cur, _, _, ox, oy = m
        is_moving = self._is_zooming or (self._pan_start is not None)
        zoom_ratio = (tw_cur / self._terrain_tw) if (self._is_zooming and self._terrain_tw > 1e-4) else 1.0

        vis_tokens = []
        tok_boxes = []
        for tk in list(TokenItem._instances):
            try:
                if tk.scene() is not self.scene or (getattr(tk, "floor", "1F") or "1F") != flr:
                    continue
                c_u = tk.center()
            except RuntimeError:
                TokenItem._instances.discard(tk)
                continue
            gx, gy = self._scene_to_local_grid(c_u.x(), c_u.y())
            if -0.5 <= gx <= n + 0.5 and -0.5 <= gy <= n + 0.5:
                rx, ry = self._rot_pt(gx, gy)
                depth = rx + ry + 0.75
                vis_tokens.append((depth, tk))
                ix = max(0, min(n - 1, int(math.floor(gx))))
                iy = max(0, min(n - 1, int(math.floor(gy))))
                tot_ft = self._surface_ft_tile(ix, iy) + float(getattr(tk, "altitude_ft", 0.0) or 0.0)
                tpt = self._proj(gx, gy, tot_ft, m)
                rad = max(9.0, 10.5 * self.zoom * (0.85 + 0.25 * min(3, tk.size)))
                tx0 = tpt.x() - rad - 18.0
                ty0 = tpt.y() - rad * 2.0 - 20.0
                tx1 = tpt.x() + rad + 18.0
                ty1 = tpt.y() + 8.0
                tok_boxes.append((depth, tx0, ty0, tx1, ty1))

        vis_tokens.sort(key=lambda pair: pair[0])
        for _, tk in vis_tokens:
            self._draw_token(p, tk, m)

        # Overdraw ONLY static buildings/walls/props that sit in front of a token and overlap its screen bbox (exact 2.5D occlusion!)
        if tok_boxes and self._static_occluders and not is_moving:
            for o_depth, o_kind, o_it, rx0, ry0, rx1, ry1 in self._static_occluders:
                ox0 = ox + rx0 * zoom_ratio
                oy0 = oy + ry0 * zoom_ratio
                ox1 = ox + rx1 * zoom_ratio
                oy1 = oy + ry1 * zoom_ratio
                overlaps_behind = False
                for t_depth, tx0, ty0, tx1, ty1 in tok_boxes:
                    if o_depth > t_depth and ox1 >= tx0 and ox0 <= tx1 and oy1 >= ty0 and oy0 <= ty1:
                        overlaps_behind = True
                        break
                if overlaps_behind:
                    if o_kind == "bld":
                        self._draw_building(p, o_it, m)
                    elif o_kind == "wall":
                        self._draw_wall_or_fence(p, o_it, m)
                    else:
                        self._draw_prop(p, o_it, m)

        self._draw_ruler(p, m)
        p.end()

    # ---- Picking & interaction
    def _inv_rot_pt(self, rx: float, ry: float):
        n = float(self.grid_n)
        if self.rot == 0:
            return rx, ry
        if self.rot == 1:
            return ry, n - rx
        if self.rot == 2:
            return n - rx, n - ry
        return n - ry, rx

    def _pick_tile(self, pos: QPointF):
        if not self._verts:
            return None
        m = self._metrics()
        _, _, tw, th, ft_z, ox, oy = m
        mx, my = pos.x(), pos.y()
        n = self.grid_n
        inv_rx = max(6.0, tw * 0.55)
        inv_ry = max(4.0, th * 0.65)

        # Analytic inverse-isometric seed + small local search window (25-80 tiles instead of 1,024 + zero scene.items!)
        a = (mx - ox) / max(1e-6, tw * 0.5)
        b = (my - oy + self._avg_rel_ft * ft_z) / max(1e-6, th * 0.5)
        rx_est = 0.5 * (a + b)
        ry_est = 0.5 * (b - a)
        gx_est, gy_est = self._inv_rot_pt(rx_est, ry_est)
        rad = max(5, int(math.ceil((self._max_rel_ft * ft_z) / max(4.0, th))) + 2)
        i0 = max(0, int(math.floor(gx_est)) - rad)
        i1 = min(n - 1, int(math.ceil(gx_est)) + rad)
        j0 = max(0, int(math.floor(gy_est)) - rad)
        j1 = min(n - 1, int(math.ceil(gy_est)) + rad)

        surf_z = self._surf_z
        base_min = self._base_min_ft
        half_tw = tw * 0.5
        half_th = th * 0.5
        rot = self.rot
        nf = float(n)

        best = None
        best_d = 1e9
        for j in range(j0, j1 + 1):
            srow = surf_z[j] if surf_z else None
            gy_c = j + 0.5
            for i in range(i0, i1 + 1):
                gx_c = i + 0.5
                if rot == 0:
                    rx, ry = gx_c, gy_c
                elif rot == 1:
                    rx, ry = nf - gy_c, gx_c
                elif rot == 2:
                    rx, ry = nf - gx_c, nf - gy_c
                else:
                    rx, ry = gy_c, nf - gx_c
                z_ft = srow[i] if srow is not None else self._ground_ft_local(gx_c, gy_c)
                px = ox + (rx - ry) * half_tw
                py = oy + (rx + ry) * half_th - (z_ft - base_min) * ft_z
                dx = (mx - px) / inv_rx
                dy = (my - py) / inv_ry
                d = dx * dx + dy * dy
                if d < 1.15 and d < best_d:
                    best_d = d
                    best = (i, j)
        return best

    def _token_at_tile(self, gx: int, gy: int):
        sp = self._local_grid_to_scene(gx + 0.5, gy + 0.5)
        flr = Floors.active
        if self.scene is None:
            return None
        for it in self.scene.items(QRectF(sp.x() - CELL * 0.6, sp.y() - CELL * 0.6, CELL * 1.2, CELL * 1.2)):
            if isinstance(it, TokenItem) and (getattr(it, "floor", "1F") or "1F") == flr:
                return it
        return None

    def _tile_total_elev_ft(self, gx: int, gy: int) -> float:
        tok = self._token_at_tile(gx, gy)
        base = self._surface_ft_tile(gx, gy)
        return base + (float(getattr(tok, "altitude_ft", 0.0) or 0.0) if tok is not None else 0.0)

    def wheelEvent(self, e):
        dy = e.angleDelta().y()
        if dy == 0:
            return
        self.zoom = max(0.65, min(2.2, self.zoom * (1.12 if dy > 0 else 1.0 / 1.12)))
        # Scale cached terrain QPixmap smoothly during wheel scroll; sharpen to crisp 1:1 once scrolling settles!
        self._is_zooming = True
        self._zoom_settle_timer.start()
        self.update()
        self._schedule_sync()
        e.accept()

    def keyPressEvent(self, e):
        if not self.is_player:
            if e.key() == Qt.Key_Q:
                self.rotate_step(-1)
                e.accept()
                return
            if e.key() == Qt.Key_E:
                self.rotate_step(1)
                e.accept()
                return
        super().keyPressEvent(e)

    def rotate_step(self, delta: int):
        self.rot = (self.rot + delta) % 4
        self._terrain_key = None
        self.update()
        self.stateSynced.emit()

    def mousePressEvent(self, e):
        if self.is_player:
            return
        pos = e.position()
        if e.button() == Qt.MiddleButton or (e.button() == Qt.RightButton and self.mode not in ("hill", "cliff")):
            self._pan_start = pos
            self.setCursor(Qt.ClosedHandCursor)
            e.accept()
            return

        hit = self._pick_tile(pos)
        if hit is None:
            return
        gx, gy = hit
        wx_ft = (self.origin_gx + gx + 0.5) * 5.0
        wy_ft = (self.origin_gy + gy + 0.5) * 5.0

        if self.mode == "hill":
            lower = (e.button() == Qt.RightButton) or bool(e.modifiers() & Qt.ShiftModifier)
            sculpt_hill(wx_ft, wy_ft, delta_ft=(-5.0 if lower else 5.0))
            self.rebuild_terrain()
            self.main.clear_world_caches()
            self.readoutChanged.emit(f"Sculpted hill ({self._surface_ft_tile(gx, gy) - self._base_min_ft:+.0f} ft)")
            self.update()
            self.stateSynced.emit()
        elif self.mode == "cliff":
            lower = (e.button() == Qt.RightButton) or bool(e.modifiers() & Qt.ShiftModifier)
            sculpt_plateau(wx_ft, wy_ft, delta_ft=(-15.0 if lower else 15.0))
            self.rebuild_terrain()
            self.main.clear_world_caches()
            self.readoutChanged.emit(f"Stamped cliff plateau ({self._surface_ft_tile(gx, gy) - self._base_min_ft:+.0f} ft)")
            self.update()
            self.stateSynced.emit()
        elif self.mode == "ramp":
            self._ramp_start = (wx_ft, wy_ft)
            self.readoutChanged.emit("Drag to top/bottom of cliff to carve walkable ramp...")
        elif self.mode == "move":
            tok = self._token_at_tile(gx, gy)
            if tok is not None:
                self.selected_token = tok
                self.scene.clearSelection()
                tok.setSelected(True)
                self.readoutChanged.emit(f"Selected {tok.name or tok.initials} ({self._tile_total_elev_ft(gx, gy) - self._base_min_ft:+.0f} ft)")
            elif self.selected_token is not None:
                try:
                    sel_alive = self.selected_token.scene() is self.scene
                except RuntimeError:
                    sel_alive = False
                    self.selected_token = None
                if sel_alive:
                    sp = self._local_grid_to_scene(gx + 0.5, gy + 0.5)
                    d = self.selected_token.size * CELL
                    old_p = self.selected_token.pos()
                    new_p = QPointF(sp.x() - d * 0.5, sp.y() - d * 0.5)
                    from map_canvas.overlays import MoveCommand
                    self.main.undo.push(MoveCommand([(self.selected_token, old_p, new_p)]))
                    self.main.schedule_vision()
                    self.readoutChanged.emit(
                        f"Moved {self.selected_token.name or self.selected_token.initials} → {self._tile_total_elev_ft(gx, gy) - self._base_min_ft:+.0f} ft"
                    )
            self.update()
            self.stateSynced.emit()
        else:
            # 3D Ruler
            self._dragging_ruler = True
            z = self._tile_total_elev_ft(gx, gy)
            self.ruler_a = (gx, gy, z)
            self.ruler_b = (gx, gy, z)
            self.update()
            self.stateSynced.emit()

    def mouseMoveEvent(self, e):
        if self.is_player:
            return
        pos = e.position()
        if self._pan_start is not None:
            d = pos - self._pan_start
            self._pan_start = pos
            self.pan_x += d.x()
            self.pan_y += d.y()
            # Pan-independent terrain cache: pure O(1) pixmap blit, NEVER wipe _terrain_key here!
            self.update()
            self._schedule_sync()
            return
        hit = self._pick_tile(pos)
        changed = (hit != self.hover_tile)
        self.hover_tile = hit
        if self._dragging_ruler and hit is not None:
            gx, gy = hit
            self.ruler_b = (gx, gy, self._tile_total_elev_ft(gx, gy))
            self._schedule_sync()
            self.update()
        elif changed:
            self.update()

    def mouseReleaseEvent(self, e):
        if self.is_player:
            return
        if self._pan_start is not None:
            self._pan_start = None
            self.setCursor(Qt.CrossCursor)
            self.update()
            self.stateSynced.emit()
        if self._dragging_ruler:
            self._dragging_ruler = False
            self.stateSynced.emit()
        if self._ramp_start is not None:
            hit = self._pick_tile(e.position())
            if hit is not None:
                gx, gy = hit
                wx1 = (self.origin_gx + gx + 0.5) * 5.0
                wy1 = (self.origin_gy + gy + 0.5) * 5.0
                sculpt_ramp(self._ramp_start[0], self._ramp_start[1], wx1, wy1, Atlas.current)
                self.rebuild_terrain()
                self.main.clear_world_caches()
                self.readoutChanged.emit("Carved walkable mountain ramp.")
                self.update()
                self.stateSynced.emit()
            self._ramp_start = None


class IsoEncounterWidget(QWidget):
    """Container pairing IsoCanvas with a compact DM encounter toolbar (hidden on Player Screen)."""

    exitRequested = Signal()

    def __init__(self, scene, main, is_player: bool = False, parent=None):
        super().__init__(parent)
        self.main = main
        self.is_player = bool(is_player)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self.canvas = IsoCanvas(scene, main, is_player=is_player, parent=self)

        if not self.is_player:
            bar = QWidget(self)
            bar.setStyleSheet("background:#151b28; border-bottom:1px solid #2b3448;")
            bl = QHBoxLayout(bar)
            bl.setContentsMargins(8, 4, 8, 4)
            bl.setSpacing(5)

            btn_exit = QPushButton("← 2D Map")
            btn_exit.clicked.connect(self.exitRequested.emit)
            bl.addWidget(btn_exit)

            btn_rl = QPushButton("⟲ Q")
            btn_rl.setToolTip("Rotate Isometric Camera 90° CCW (Q)")
            btn_rl.clicked.connect(lambda: self.canvas.rotate_step(-1))
            bl.addWidget(btn_rl)

            btn_rr = QPushButton("⟳ E")
            btn_rr.setToolTip("Rotate Isometric Camera 90° CW (E)")
            btn_rr.clicked.connect(lambda: self.canvas.rotate_step(1))
            bl.addWidget(btn_rr)

            self.size_combo = QComboBox()
            self.size_combo.addItem("Auto (Vision+)", "auto")
            self.size_combo.addItem("18×18 (90 ft)", 18)
            self.size_combo.addItem("24×24 (120 ft)", 24)
            self.size_combo.addItem("32×32 (160 ft)", 32)
            self.size_combo.currentIndexChanged.connect(self._on_size_changed)
            bl.addWidget(self.size_combo)

            btn_recenter = QPushButton("Re-center")
            btn_recenter.setToolTip("Re-center arena on party / 2D view")
            btn_recenter.clicked.connect(self._recenter)
            bl.addWidget(btn_recenter)

            self._mode_btns = {}
            for mkey, mlbl, mtip in (
                ("ruler", "3D Ruler", "Drag tile-to-tile for XY, vertical Z, and true 3D distance"),
                ("move", "Move Token", "Click a token, then click any cliff/rooftop to move it"),
                ("hill", "Hill ±5ft", "Left-click raises smooth hill · Right/Shift-click lowers"),
                ("cliff", "Cliff ±15ft", "Left-click stamps sheer cliff plateau · Right/Shift-click lowers"),
                ("ramp", "Ramp", "Drag from cliff base to top to carve a smooth trail"),
            ):
                b = QPushButton(mlbl)
                b.setCheckable(True)
                b.setToolTip(mtip)
                b.clicked.connect(lambda _=False, k=mkey: self.set_mode(k))
                bl.addWidget(b)
                self._mode_btns[mkey] = b

            self.btn_alt_up = QPushButton("+5ft Fly")
            self.btn_alt_up.clicked.connect(lambda: self._bump_selected_alt(5.0))
            self.btn_alt_dn = QPushButton("-5ft")
            self.btn_alt_dn.clicked.connect(lambda: self._bump_selected_alt(-5.0))
            bl.addWidget(self.btn_alt_up)
            bl.addWidget(self.btn_alt_dn)

            bl.addStretch(1)
            self.readout_lbl = QLabel("Drag to measure 3D distance · Q/E to rotate")
            self.readout_lbl.setStyleSheet("color:#93c5fd; font-weight:bold; font-family:monospace;")
            bl.addWidget(self.readout_lbl)
            self.canvas.readoutChanged.connect(self.readout_lbl.setText)

            lay.addWidget(bar)
            self.set_mode("ruler")

        lay.addWidget(self.canvas, 1)

    def set_mode(self, mode: str):
        self.canvas.mode = mode
        for k, btn in getattr(self, "_mode_btns", {}).items():
            btn.setChecked(k == mode)
        show_alt = (mode == "move")
        if hasattr(self, "btn_alt_up"):
            self.btn_alt_up.setVisible(show_alt)
            self.btn_alt_dn.setVisible(show_alt)

    def _on_size_changed(self, idx: int):
        val = self.size_combo.itemData(idx)
        self.canvas.size_mode = val
        self._recenter()

    def _recenter(self):
        c = self.main.iso_default_center() if hasattr(self.main, "iso_default_center") else QPointF(0, 0)
        self.canvas.frame_center(c)

    def _bump_selected_alt(self, delta: float):
        tok = self.canvas.selected_token
        if tok is None:
            sel = [x for x in self.canvas.scene.selectedItems() if isinstance(x, TokenItem)]
            tok = sel[0] if sel else None
        if tok is not None:
            cur = float(getattr(tok, "altitude_ft", 0.0) or 0.0)
            self.main.set_token_altitude(tok, max(0.0, cur + delta))
            self.canvas.update()
            self.canvas.stateSynced.emit()

    def refresh_scene(self):
        self.canvas._terrain_key = None
        self.canvas.update()

"""Toggleable Isometric 2.5D Tactical Encounter Diorama View.

Projects a bounded encounter slice (auto-sized just larger than the active vision radius)
from the live 2D QGraphicsScene + Elevation heightfield into a smooth, rotatable 2.5D
diorama with sheer stratified cliffs, extruded architectural buildings, organic foliage,
flying token altitude, live Fog of War, Hill/Cliff/Ramp sculpt brushes, and a true 3D ruler.
"""
import math
from PySide6.QtCore import Qt, QPointF, QRectF, Signal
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
    Elevation, base_terrain_ft, building_height_ft, measure_distance_3d_ft,
    sculpt_hill, sculpt_plateau, sculpt_ramp, FLOOR_ELEVATION_FT,
)
from map_canvas.vision import Vision
from map_canvas.world_assets import Atlas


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
        self.setMinimumSize(320, 240)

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
        self._tiles = []      # N x N dicts: mat, tint, tuft, flower, pebble
        self._base_min_ft = 0.0
        self._max_rel_ft = 20.0
        self._terrain_pm = None
        self._terrain_key = None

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
        """Copy framing, rotation, zoom, and active 3D ruler from the DM IsoCanvas to the Player IsoCanvas."""
        changed_bounds = (
            self.origin_gx != other.origin_gx
            or self.origin_gy != other.origin_gy
            or self.grid_n != other.grid_n
        )
        self.origin_gx = other.origin_gx
        self.origin_gy = other.origin_gy
        self.grid_n = other.grid_n
        self.rot = other.rot
        self.zoom = other.zoom
        self.pan_x = other.pan_x
        self.pan_y = other.pan_y
        self.ruler_a = other.ruler_a
        self.ruler_b = other.ruler_b
        if changed_bounds or not self._verts:
            self.rebuild_terrain()
        else:
            self._terrain_key = None
        self.update()

    def rebuild_terrain(self):
        """Sample the (N+1)x(N+1) heightfield + road/water/cliff materials from Atlas + 2D scene items."""
        n = self.grid_n
        world = Atlas.current
        ox_ft = self.origin_gx * 5.0
        oy_ft = self.origin_gy * 5.0
        arena_rect_u = QRectF(
            ox_ft * UNITS_PER_FT,
            oy_ft * UNITS_PER_FT,
            n * 5.0 * UNITS_PER_FT,
            n * 5.0 * UNITS_PER_FT,
        )

        # Gather roads, water terrains, and buildings in this slice once for fast material classification
        flr = Floors.active
        roads, waters, blds = [], [], []
        if self.scene is not None:
            for it in self.scene.items(arena_rect_u.adjusted(-60, -60, 60, 60)):
                if (getattr(it, "floor", "1F") or "1F") != flr:
                    continue
                if isinstance(it, RoadItem):
                    roads.append(it.shape().translated(it.pos()))
                elif isinstance(it, TerrainItem) and getattr(it, "terrain", "") == "Water":
                    waters.append(it.shape().translated(it.pos()))
                elif isinstance(it, BuildingItem):
                    blds.append(it)

        verts = []
        lo_h = 1e9
        hi_h = -1e9
        for j in range(n + 1):
            fy = oy_ft + j * 5.0
            row = []
            for i in range(n + 1):
                fx = ox_ft + i * 5.0
                h = base_terrain_ft(fx, fy, world)
                pt_u = QPointF(fx * UNITS_PER_FT, fy * UNITS_PER_FT)
                in_water = any(wp.contains(pt_u) for wp in waters)
                on_road = any(rp.contains(pt_u) for rp in roads)
                if in_water and not on_road:
                    h -= 5.0
                row.append(h)
                if h < lo_h:
                    lo_h = h
                if h > hi_h:
                    hi_h = h
            verts.append(row)

        # Gently grade ground flat directly underneath each building footprint so walls sit flush!
        for b in blds:
            bc = b.sceneBoundingRect().center()
            b_base = base_terrain_ft(bc.x() / UNITS_PER_FT, bc.y() / UNITS_PER_FT, world)
            for j in range(n + 1):
                fy = oy_ft + j * 5.0
                for i in range(n + 1):
                    fx = ox_ft + i * 5.0
                    if b.contains_scene_point(QPointF(fx * UNITS_PER_FT, fy * UNITS_PER_FT)):
                        verts[j][i] = b_base

        tiles = []
        for j in range(n):
            row = []
            fy_c = oy_ft + (j + 0.5) * 5.0
            for i in range(n):
                fx_c = ox_ft + (i + 0.5) * 5.0
                pt_u = QPointF(fx_c * UNITS_PER_FT, fy_c * UNITS_PER_FT)
                on_road = any(rp.contains(pt_u) for rp in roads)
                in_water = any(wp.contains(pt_u) for wp in waters)
                if not in_water and world is not None and hasattr(world, "is_water"):
                    in_water = bool(world.is_water(fx_c, fy_c))
                h00, h10, h11, h01 = verts[j][i], verts[j][i + 1], verts[j + 1][i + 1], verts[j + 1][i]
                slope = max(abs(h10 - h00), abs(h01 - h00), abs(h11 - h10), abs(h11 - h01))

                if on_road and in_water:
                    mat = "bridge"
                elif on_road:
                    mat = "road"
                elif in_water:
                    mat = "water"
                elif slope >= 9.5:
                    mat = "cliff"
                else:
                    bname = world.biome_at(fx_c, fy_c) if (world is not None and hasattr(world, "biome_at")) else "Grass"
                    bl = str(bname).lower()
                    if "rock" in bl or "snow" in bl or slope >= 5.5:
                        mat = "stone" if "snow" not in bl else "snow"
                    elif "sand" in bl or "scrub" in bl:
                        mat = "bank"
                    else:
                        mat = "grass"

                gx_abs = self.origin_gx + i
                gy_abs = self.origin_gy + j
                row.append({
                    "mat": mat,
                    "slope": slope,
                    "tuft": _hash2(gx_abs, gy_abs, 101),
                    "tint": (_hash2(gx_abs, gy_abs, 202) - 0.5) * 16.0,
                    "flower": _hash2(gx_abs, gy_abs, 303) > 0.87 and mat == "grass",
                })
            tiles.append(row)

        self._verts = verts
        self._tiles = tiles
        self._base_min_ft = lo_h if lo_h < 1e8 else 0.0
        self._max_rel_ft = max(15.0, (hi_h - self._base_min_ft) + 25.0)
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
        base = self._ground_ft_local(gx + 0.5, gy + 0.5)
        sp = self._local_grid_to_scene(gx + 0.5, gy + 0.5)
        flr = Floors.active
        if self.scene is not None:
            for it in self.scene.items(QRectF(sp.x() - 4, sp.y() - 4, 8, 8)):
                if isinstance(it, BuildingItem) and (getattr(it, "floor", "1F") or "1F") == flr:
                    if it.contains_scene_point(sp):
                        if getattr(it, "has_player_inside", False):
                            return base + FLOOR_ELEVATION_FT.get(flr, 0.0)
                        return base + building_height_ft(it)
        return base

    def _vision_factor_scene(self, sp: QPointF) -> float:
        if not Vision.fog_on:
            return 1.0
        if not self.is_player and not Vision.show_on_dm:
            return 1.0
        if Vision.visible.contains(sp):
            return 1.0
        if Vision.remember and Vision.seen.contains(sp):
            return 0.62 if self.is_player else 0.78
        return 0.34 if self.is_player else 0.58

    # ---- Cached terrain mesh renderer
    def _ensure_terrain_cache(self, m):
        w, h, tw, th, ft_z, ox, oy = m
        iw, ih = max(1, int(round(w))), max(1, int(round(h)))
        key = (
            iw, ih, self.origin_gx, self.origin_gy, self.grid_n,
            self.rot, round(self.zoom, 4), round(self.pan_x, 1), round(self.pan_y, 1),
            Elevation.version, Vision.version, Vision.fog_on, Vision.night,
            Vision.show_on_dm, Vision.remember, self.is_player,
        )
        if self._terrain_key == key and self._terrain_pm is not None:
            return

        pm = QPixmap(iw, ih)
        pm.fill(QColor("#0a1020" if Vision.night else "#0c111c"))
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing, True)

        n = self.grid_n
        verts = self._verts
        tiles = self._tiles
        if not verts:
            p.end()
            self._terrain_pm = pm
            self._terrain_key = key
            return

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
        strata_pen = QPen(QColor(24, 16, 10, 125), 1.15)
        lip_pen = QPen(QColor(15, 10, 6, 160), 1.5)

        for _, gx, gy in order:
            t = tiles[gy][gx]
            h00, h10, h11, h01 = verts[gy][gx], verts[gy][gx + 1], verts[gy + 1][gx + 1], verts[gy + 1][gx]
            p00 = self._proj(gx, gy, h00, m)
            p10 = self._proj(gx + 1, gy, h10, m)
            p11 = self._proj(gx + 1, gy + 1, h11, m)
            p01 = self._proj(gx, gy + 1, h01, m)

            sx = ((h10 - h00) + (h11 - h01)) * 0.5
            sy = ((h01 - h00) + (h11 - h10)) * 0.5
            nx, ny, nz = -sx * 0.14, -sy * 0.14, 1.0
            nlen = math.sqrt(nx * nx + ny * ny + nz * nz)
            ndotl = max(0.52, min(1.30, (nx * lx + ny * ly + nz * lz) / nlen))

            sp_c = self._local_grid_to_scene(gx + 0.5, gy + 0.5)
            vis = self._vision_factor_scene(sp_c)
            shade = ndotl * vis

            mat = t["mat"]
            if mat == "water":
                r, g, b = 46, 122, 204
            elif mat == "bank":
                r, g, b = 136, 114, 78
            elif mat == "road":
                r, g, b = 102, 108, 118
            elif mat == "bridge":
                r, g, b = 152, 108, 64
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
            p.setPen(grid_pen)
            p.setBrush(_shade_color(r * night_r, g * night_g, b * night_b, shade, t["tint"] * vis))
            p.drawPolygon(quad)

            cx = (p00.x() + p10.x() + p11.x() + p01.x()) * 0.25
            cy = (p00.y() + p10.y() + p11.y() + p01.y()) * 0.25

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
            elif mat == "water":
                p.setPen(QPen(QColor(224, 242, 254, int(80 * vis)), 1.0))
                p.drawLine(QPointF(cx - tw * 0.16, cy), QPointF(cx + tw * 0.14, cy + 0.5))
            elif mat == "bridge":
                p.setPen(QPen(QColor(54, 32, 14, int(115 * vis)), 1.1))
                p.drawLine(QPointF((p00.x() + p01.x()) * 0.5, (p00.y() + p01.y()) * 0.5),
                           QPointF((p10.x() + p11.x()) * 0.5, (p10.y() + p11.y()) * 0.5))
            elif mat == "grass" and t["tuft"] > 0.55:
                p.setPen(Qt.NoPen)
                p.setBrush(_shade_color(56 * night_r, 104 * night_g, 44 * night_b, shade))
                p.drawEllipse(QPointF(cx + (t["tuft"] - 0.75) * 7.0, cy), 2.1, 1.1)
                if t["flower"]:
                    p.setBrush(QColor(254, 240, 138, int(210 * vis)))
                    p.drawRect(QRectF(cx + 1.5, cy - 1.5, 2.0, 2.0))

        # 2. Earthy cross-section diorama skirt along the two forward edges (with 5 ft contour marks!)
        base_cut = self._base_min_ft - 12.0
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
                p0 = self._proj(x0, y0, verts[y0][x0], m)
                p1 = self._proj(x1, y1, verts[y1][x1], m)
                b0 = self._proj(x0, y0, base_cut, m)
                b1 = self._proj(x1, y1, base_cut, m)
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
                    p.drawLine(self._proj(x0, y0, z_cur, m), self._proj(x1, y1, z_cur, m))
                    z_cur += 5.0

        p.end()
        self._terrain_pm = pm
        self._terrain_key = key

    # ---- Paint buildings, walls, trees, tokens, and 3D ruler
    def _draw_building(self, p: QPainter, b: BuildingItem, m):
        corners_u = b.world_corners()
        g_corners = [self._scene_to_local_grid(x, y) for x, y in corners_u]
        cx_g = sum(pt[0] for pt in g_corners) * 0.25
        cy_g = sum(pt[1] for pt in g_corners) * 0.25
        base_z = self._ground_ft_local(cx_g, cy_g)
        wall_h = building_height_ft(b)
        top_z = base_z + wall_h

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

        # Draw front-facing walls (2 edges with largest screen Y)
        edges = sorted(
            [(i, (i + 1) % 4, (bot[i].y() + bot[(i + 1) % 4].y()) * 0.5) for i in range(4)],
            key=lambda e: e[2],
        )
        mid_x = sum(pt.x() for pt in bot) * 0.25
        _, _, _, _, ft_z, _, _ = m
        for i, j, _ in edges[2:]:
            is_right = (bot[i].x() + bot[j].x()) * 0.5 > mid_x
            p.setPen(QPen(QColor(15, 23, 42, 140), 1.0))
            p.setBrush(wall_b if is_right else wall_a)
            p.drawPolygon(QPolygonF([bot[i], bot[j], top[j], top[i]]))
            # Subtle lit windows on facade
            if wall_h >= 10.0 and not open_inside:
                for frac in (0.30, 0.70):
                    wx = bot[i].x() + (bot[j].x() - bot[i].x()) * frac
                    wy = bot[i].y() + (bot[j].y() - bot[i].y()) * frac - wall_h * ft_z * 0.52
                    p.setBrush(QColor(254, 240, 138, int(195 * vis)))
                    p.setPen(QPen(QColor(30, 20, 12, 180), 0.9))
                    p.drawRect(QRectF(wx - 3.0 * self.zoom, wy - 2.6 * self.zoom, 6.0 * self.zoom, 5.2 * self.zoom))

        # Roof
        if not open_inside:
            p.setPen(QPen(QColor(226, 232, 240, 120), 1.3))
            p.setBrush(roof_col)
            p.drawPolygon(QPolygonF(top))
            # Roof height + label tag
            rc = QPointF(sum(pt.x() for pt in top) * 0.25, sum(pt.y() for pt in top) * 0.25)
            lbl = b.label or b.kind
            rel_top = top_z - self._base_min_ft
            tag = f"{lbl} ({rel_top:+.0f}ft)" if lbl else f"+{rel_top:.0f}ft"
            font = QFont()
            font.setBold(True)
            font.setPixelSize(10)
            p.setFont(font)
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

        # Initials
        font = QFont()
        font.setBold(True)
        font.setPixelSize(max(10, int(round(rad * 0.85))))
        p.setFont(font)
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
        bf = QFont()
        bf.setBold(True)
        bf.setPixelSize(10)
        p.setFont(bf)
        fm = QFontMetricsF(bf)
        bw = fm.horizontalAdvance(badge) + 8.0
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
            font_z = QFont()
            font_z.setBold(True)
            font_z.setPixelSize(11)
            p.setFont(font_z)
            fmz = QFontMetricsF(font_z)
            ztxt = f"{dz_ft:+.0f} ft {'↑' if dz_ft > 0 else '↓'}"
            zw = fmz.horizontalAdvance(ztxt) + 10.0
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
        font = QFont()
        font.setBold(True)
        font.setPixelSize(12)
        p.setFont(font)
        fm = QFontMetricsF(font)
        lw = fm.horizontalAdvance(lbl) + 14.0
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
        self._ensure_terrain_cache(m)

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        if self._terrain_pm is not None:
            p.drawPixmap(0, 0, self._terrain_pm)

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

        # Depth-sort live buildings, walls, fences, props, and tokens inside the encounter arena!
        n = self.grid_n
        arena_rect_u = QRectF(
            self.origin_gx * 5.0 * UNITS_PER_FT,
            self.origin_gy * 5.0 * UNITS_PER_FT,
            n * 5.0 * UNITS_PER_FT,
            n * 5.0 * UNITS_PER_FT,
        )
        flr = Floors.active
        drawables = []
        if self.scene is not None:
            for it in self.scene.items(arena_rect_u):
                if (getattr(it, "floor", "1F") or "1F") != flr:
                    continue
                if isinstance(it, BuildingItem):
                    c_u = it.sceneBoundingRect().center()
                    gx, gy = self._scene_to_local_grid(c_u.x(), c_u.y())
                    rx, ry = self._rot_pt(gx, gy)
                    drawables.append((rx + ry - 0.15, lambda b=it: self._draw_building(p, b, m)))
                elif isinstance(it, (DoorWallItem, FenceItem)):
                    c_u = it.sceneBoundingRect().center()
                    gx, gy = self._scene_to_local_grid(c_u.x(), c_u.y())
                    rx, ry = self._rot_pt(gx, gy)
                    drawables.append((rx + ry + 0.05, lambda w=it: self._draw_wall_or_fence(p, w, m)))
                elif isinstance(it, PropItem):
                    c_u = it.sceneBoundingRect().center()
                    gx, gy = self._scene_to_local_grid(c_u.x(), c_u.y())
                    if -0.2 <= gx <= n + 0.2 and -0.2 <= gy <= n + 0.2:
                        rx, ry = self._rot_pt(gx, gy)
                        drawables.append((rx + ry + 0.1, lambda pr=it: self._draw_prop(p, pr, m)))
                elif isinstance(it, TokenItem):
                    c_u = it.center()
                    gx, gy = self._scene_to_local_grid(c_u.x(), c_u.y())
                    if -0.5 <= gx <= n + 0.5 and -0.5 <= gy <= n + 0.5:
                        rx, ry = self._rot_pt(gx, gy)
                        drawables.append((rx + ry + 0.75, lambda tk=it: self._draw_token(p, tk, m)))

        drawables.sort(key=lambda pair: pair[0])
        for _, fn in drawables:
            fn()

        self._draw_ruler(p, m)
        p.end()

    # ---- Picking & interaction
    def _pick_tile(self, pos: QPointF):
        if not self._verts:
            return None
        m = self._metrics()
        _, _, tw, th, _, _, _ = m
        mx, my = pos.x(), pos.y()
        best = None
        best_d = 1e9
        for j in range(self.grid_n):
            for i in range(self.grid_n):
                pt = self._proj(i + 0.5, j + 0.5, self._surface_ft_tile(i, j), m)
                dx = (mx - pt.x()) / max(6.0, tw * 0.55)
                dy = (my - pt.y()) / max(4.0, th * 0.65)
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
        self._terrain_key = None
        self.update()
        self.stateSynced.emit()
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
            elif self.selected_token is not None and self.selected_token.scene() is self.scene:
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
            self._terrain_key = None
            self.update()
            self.stateSynced.emit()
            return
        hit = self._pick_tile(pos)
        self.hover_tile = hit
        if self._dragging_ruler and hit is not None:
            gx, gy = hit
            self.ruler_b = (gx, gy, self._tile_total_elev_ft(gx, gy))
            self.stateSynced.emit()
        self.update()

    def mouseReleaseEvent(self, e):
        if self.is_player:
            return
        if self._pan_start is not None:
            self._pan_start = None
            self.setCursor(Qt.CrossCursor)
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

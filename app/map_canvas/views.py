import math
from PySide6.QtCore import Qt, QPoint, QPointF, QRectF, QLineF, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPixmap, QTransform
from PySide6.QtWidgets import QFrame, QGraphicsView, QInputDialog, QMainWindow, QMenu
from PySide6.QtSvg import QSvgRenderer
from core.config import (
    CELL, UNITS_PER_FT, LEVELS, ZOOM_MIN, ZOOM_MAX, STATUS_COLORS,
    STANDARD_BUILDING_FT, DARK_PEN, FLOOR_ORDER, Floors, FORTIFICATION_PRESETS,
    HAZARD_PRESETS, LIGHT_PRESETS, Zoom, fmt_len, worldgen,
)
from core.math_utils import Snap, level_for_zoom, snap_point_to_grid
from map_canvas.canvas_items import (
    TokenItem, BuildingItem, RoadItem, FenceItem, DoorWallItem,
    PropItem, TerrainItem, RevealItem, UnderlayItem, StrokeItem,
    HazardItem, PinItem,
)
from map_canvas.vision import draw_overlay
from map_canvas.elevation import Elevation, draw_2d_contours, surface_elevation_ft
from map_canvas.world_assets import Atlas, PROP_UNITS, get_prop_asset, draw_world
from map_canvas.overlays import (
    Pointer, Ruler, Template, Chalk,
    chalk_begin, chalk_move, chalk_end, draw_chalk,
    draw_ruler_and_template, draw_pointer, draw_pings,
    AddCommand, RemoveCommand, MoveCommand, ToggleDoorCommand,
)

# ----------------------------------------------------------------------------- view
class MapView(QGraphicsView):
    def __init__(self, scene, undo, main):
        super().__init__(scene)
        self.undo, self.main = undo, main
        self.tool = "select"
        self.snap, self.show_grid, self.dark = True, True, True
        self.pen_color, self.pen_width, self.fill = QColor(DARK_PEN), 4, False
        self.road_style, self.road_width, self.road_mode = "Paved", 20, "Curved"
        self.terrain_type, self.terrain_mode, self.terrain_brush = "Grass", "Brush", 4
        self.prop_kind, self.prop_rot = "car", 0
        self.building_kind, self.building_mode, self.fence_style = "House", "Standard", "Wood"
        self.doorwall_kind = "door"
        self.doorwall_open = False
        self.hazard_kind = "fire"
        self.hazard_size_sq = 2
        self.prefab_rot = 0
        self.active_prefab = None
        self._hover_scene_pt = None
        self.erase_filter = "all"
        self._pan = self._pan_btn = None
        self._space = False
        self._cur = self._start = self._end = None
        self._erased, self._press_pos = [], {}
        self._calibrating_underlay = None
        self._is_navigating = False
        self._suppress_view_notify = False
        self._nav_settle_timer = QTimer(self)
        self._nav_settle_timer.setSingleShot(True)
        self._nav_settle_timer.setInterval(110)
        self._nav_settle_timer.timeout.connect(self._on_dm_nav_settled)
        self.setFrameShape(QFrame.NoFrame)
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self.setOptimizationFlags(
            QGraphicsView.DontSavePainterState | QGraphicsView.DontAdjustForAntialiasing
        )
        self.setTransformationAnchor(QGraphicsView.NoAnchor)
        self.setResizeAnchor(QGraphicsView.AnchorViewCenter)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setViewportUpdateMode(QGraphicsView.SmartViewportUpdate)
        self.setMouseTracking(True)
        self.set_tool("select")

    def _begin_dm_fast_nav(self):
        if not self._is_navigating:
            self._is_navigating = True
            self.setRenderHint(QPainter.Antialiasing, False)
        self._nav_settle_timer.start()

    def _on_dm_nav_settled(self):
        self._is_navigating = False
        self.setRenderHint(QPainter.Antialiasing, True)
        if getattr(self.main, "ready", False):
            self.main.refresh_token_geometry()
            if getattr(self.main, "mirror", False) and getattr(self.main, "player_win", None) is not None:
                self.main.sync_player_view(fast=False)
        self.viewport().update()

    def delete_selected(self):
        items = [i for i in self.scene().selectedItems() if not getattr(i, "locked", False)]
        if items:
            self.undo.push(RemoveCommand(self.scene(), items))

    def set_tool(self, t):
        self.tool = t
        self.setDragMode(QGraphicsView.RubberBandDrag if t == "select" else QGraphicsView.NoDrag)
        if t != "select":
            self.scene().clearSelection()
        if t != "measure":
            Ruler.active = False
        if t != "template":
            Template.active = False
        self.refresh_cursor()
        self.viewport().update()
        if getattr(self.main, "player_win", None) is not None:
            self.main.player_win.view.viewport().update()

    def refresh_cursor(self):
        c = Qt.OpenHandCursor if self._space else {"select": Qt.ArrowCursor,
                                                  "token": Qt.PointingHandCursor}.get(self.tool, Qt.CrossCursor)
        self.viewport().setCursor(c)

    def snap_pt(self, p):
        return snap_point_to_grid(p) if self.snap else p

    def snap_road(self, p, width_ft):
        if not self.snap or Snap.grid_type != "square":
            return self.snap_pt(p)
        g = Snap.step
        n = max(1, round(width_ft * UNITS_PER_FT / g))
        if n % 2:
            return QPointF((math.floor(p.x() / g) + 0.5) * g, (math.floor(p.y() / g) + 0.5) * g)
        return QPointF(round(p.x() / g) * g, round(p.y() / g) * g)

    def standard_building_rect(self, center):
        w_ft, h_ft = STANDARD_BUILDING_FT.get(self.building_kind, (35, 30))
        w, h = w_ft * UNITS_PER_FT, h_ft * UNITS_PER_FT
        if self.snap and Snap.grid_type == "square":
            tl = QPointF(round((center.x() - w / 2) / CELL) * CELL,
                         round((center.y() - h / 2) / CELL) * CELL)
            return QRectF(tl.x(), tl.y(), w, h)
        c = self.snap_pt(center)
        return QRectF(c.x() - w / 2, c.y() - h / 2, w, h)

    def building_rect(self, a, b):
        if self.snap and Snap.grid_type == "square":
            g = Snap.step
            x0, x1 = sorted((math.floor(a.x() / g), math.floor(b.x() / g)))
            y0, y1 = sorted((math.floor(a.y() / g), math.floor(b.y() / g)))
            return QRectF(x0 * g, y0 * g, (x1 - x0 + 1) * g, (y1 - y0 + 1) * g)
        return QRectF(a, b).normalized()

    def zoom(self, factor, center=False, vp_pos=None):
        cur = self.transform().m11()
        new_z = max(ZOOM_MIN, min(ZOOM_MAX, cur * factor))
        if abs(new_z - cur) < 1e-9 * max(1.0, cur):
            return
        self._begin_dm_fast_nav()
        vp_rect = self.viewport().rect()
        if center or vp_pos is None:
            vp_qpt = vp_rect.center()
        else:
            vp_qpt = QPoint(round(vp_pos.x()), round(vp_pos.y()))
        scene_pt = self.mapToScene(vp_qpt)
        dx_px = vp_qpt.x() - vp_rect.width() * 0.5
        dy_px = vp_qpt.y() - vp_rect.height() * 0.5
        new_center = QPointF(scene_pt.x() - dx_px / new_z, scene_pt.y() - dy_px / new_z)
        self._suppress_view_notify = True
        try:
            self.setTransformationAnchor(QGraphicsView.NoAnchor)
            self.setTransform(QTransform.fromScale(new_z, new_z))
            self.centerOn(new_center)
        finally:
            self._suppress_view_notify = False
        self.refresh_level()

    def refresh_level(self):
        lvl = level_for_zoom(self.transform().m11())
        Snap.step = LEVELS[lvl][1] * UNITS_PER_FT
        self.main.update_scale_ui(lvl)
        Zoom.dm = self.transform().m11()
        self.main.on_zoom_changed()

    def set_zoom(self, z):
        z = max(ZOOM_MIN, min(ZOOM_MAX, float(z)))
        c = self.mapToScene(self.viewport().rect().center())
        self._suppress_view_notify = True
        try:
            self.setTransformationAnchor(QGraphicsView.NoAnchor)
            self.setTransform(QTransform.fromScale(z, z))
            self.centerOn(c)
        finally:
            self._suppress_view_notify = False
        self.refresh_level()

    def focus_items(self, items):
        rect = None
        for it in items:
            d = it.size * CELL
            r = QRectF(it.pos().x(), it.pos().y(), d, d)
            rect = r if rect is None else rect.united(r)
        if rect is None:
            return
        rect.adjust(-4 * CELL, -4 * CELL, 4 * CELL, 4 * CELL)
        self.fitInView(rect, Qt.KeepAspectRatio)
        z = self.transform().m11()
        if z > ZOOM_MAX or z < ZOOM_MIN:
            self.set_zoom(max(ZOOM_MIN, min(ZOOM_MAX, z)))
        self.refresh_level()

    def show_status(self, sp):
        fx_i = int(round(sp.x() / UNITS_PER_FT))
        fy_i = int(round(sp.y() / UNITS_PER_FT))
        elev_key = (fx_i, fy_i, Elevation.version, id(Atlas.current), Floors.active)
        cached_elev = getattr(self, "_last_status_elev", None)
        if cached_elev is not None and cached_elev[0] == elev_key:
            elev_ft = cached_elev[1]
        else:
            elev_ft = surface_elevation_ft(self.scene(), sp.x(), sp.y(), Atlas.current)
            self._last_status_elev = (elev_key, elev_ft)
        self.main.coord_pill.setText(
            f"X: {fx_i:,d} ft   Y: {fy_i:,d} ft   Elev: {elev_ft:+.0f} ft"
        )
        self.main.scale_pill.setText(f"1 sq = {fmt_len(Snap.step)}")
        cur, t = self._cur, self.tool
        msg = ""
        if self._calibrating_underlay is not None:
            msg = "CALIBRATE GRID: Drag a box across ONE grid square on the imported map image."
        elif cur is not None:
            if isinstance(cur, BuildingItem):
                msg = f"Building: {fmt_len(cur.w)} x {fmt_len(cur.h)}"
            elif t in ("line", "road", "fence", "doorwall"):
                msg = f"Length: {fmt_len(QLineF(self._start, self._end).length())}"
            elif t == "rect" or (t in ("terrain", "reveal") and cur.mode == "rect"):
                msg = (f"Area: {fmt_len(abs(self._end.x() - self._start.x()))} x "
                       f"{fmt_len(abs(self._end.y() - self._start.y()))}")
        self.main.statusBar().showMessage(msg)

    def _draw_macro_world_overlay(self, painter: QPainter) -> None:
        """Draw zoomed-out county labels, highways, rivers, and collision-free city/town labels."""
        scale = self.transform().m11()
        if scale >= 0.08:
            return

        w = getattr(Atlas.current, "world", None) or Atlas.current
        if w is None:
            return

        on_tv = bool(self.viewport().property("player_view"))
        start_name = "" if on_tv else str(getattr(w, "starting_town_name", "") or "")
        draw_macro_lines = scale < 0.015
        towns_src = []
        start_added = False
        if start_name:
            for s in getattr(w, "all_settlements", lambda: [])():
                if s.name == start_name:
                    towns_src.append({
                        "x": s.x * UNITS_PER_FT, "y": s.y * UNITS_PER_FT,
                        "name": s.name, "kind": s.kind, "is_start": True,
                    })
                    start_added = True
                    break
        for s in getattr(w, "cities", []):
            if start_added and s.name == start_name:
                continue
            towns_src.append({"x": s.x * UNITS_PER_FT, "y": s.y * UNITS_PER_FT, "name": s.name, "kind": "city"})
        if scale >= 0.00018:
            for s in getattr(w, "towns", []):
                if start_added and s.name == start_name:
                    continue
                towns_src.append({"x": s.x * UNITS_PER_FT, "y": s.y * UNITS_PER_FT, "name": s.name, "kind": "town"})
        if scale >= 0.0008:
            for s in getattr(w, "villages", []):
                if start_added and s.name == start_name:
                    continue
                towns_src.append({"x": s.x * UNITS_PER_FT, "y": s.y * UNITS_PER_FT, "name": s.name, "kind": "village"})

        counties = getattr(w, "counties", []) if scale < 0.0045 else []
        macro_hw_path = None
        macro_riv_path = None
        if draw_macro_lines:
            mp_cache = getattr(self, "_macro_paths_cache", None)
            mp_key = (id(w), len(getattr(w, "highways", ())), len(getattr(w, "rivers", ())))
            if mp_cache is not None and mp_cache[0] == mp_key:
                macro_hw_path, macro_riv_path = mp_cache[1], mp_cache[2]
            else:
                hw_p = QPainterPath()
                for road in getattr(w, "highways", []):
                    pts = road.get("pts", []) if isinstance(road, dict) else []
                    if len(pts) >= 2:
                        hw_p.moveTo(pts[0][0] * UNITS_PER_FT, pts[0][1] * UNITS_PER_FT)
                        for px, py in pts[1:]:
                            hw_p.lineTo(px * UNITS_PER_FT, py * UNITS_PER_FT)
                riv_p = QPainterPath()
                for riv in getattr(w, "rivers", []):
                    pts = riv.get("pts", []) if isinstance(riv, dict) else []
                    if len(pts) >= 2:
                        riv_p.moveTo(pts[0][0] * UNITS_PER_FT, pts[0][1] * UNITS_PER_FT)
                        for px, py in pts[1:]:
                            riv_p.lineTo(px * UNITS_PER_FT, py * UNITS_PER_FT)
                macro_hw_path = hw_p if not hw_p.isEmpty() else None
                macro_riv_path = riv_p if not riv_p.isEmpty() else None
                self._macro_paths_cache = (mp_key, macro_hw_path, macro_riv_path)

        if not (towns_src or macro_hw_path is not None or macro_riv_path is not None or counties):
            return

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # 1. Macro highways (single cached QPainterPath instead of rebuilding 200 paths every frame!)
        if macro_hw_path is not None:
            border_pen = QPen(QColor("#1e2026"), 4.2)
            border_pen.setCosmetic(True)
            border_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            border_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(border_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(macro_hw_path)

            core_pen = QPen(QColor("#64748b"), 2.0)
            core_pen.setCosmetic(True)
            core_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            core_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(core_pen)
            painter.drawPath(macro_hw_path)

        # 2. Macro rivers (single cached QPainterPath)
        if macro_riv_path is not None:
            river_pen = QPen(QColor("#2576c4"), 2.2)
            river_pen.setCosmetic(True)
            river_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(river_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(macro_riv_path)

        painter.resetTransform()
        vp_rect = self.viewport().rect().adjusted(-140, -50, 140, 50)

        # 3. County watermarks + style subtitle on state-scale views
        if counties:
            c_font = QFont("Sans Serif", 10, QFont.Weight.Bold)
            s_font = QFont("Sans Serif", 8)
            style_labels = getattr(worldgen, "COUNTY_STYLE_LABELS", {}).get(getattr(w, "genre", "Contagion"), {})
            for county in counties:
                sp = self.mapFromScene(QPointF(county.x * UNITS_PER_FT, county.y * UNITS_PER_FT))
                cx, cy = float(sp.x()), float(sp.y())
                if not vp_rect.contains(int(cx), int(cy)):
                    continue
                cname = county.name.upper()
                sub = style_labels.get(county.style, county.style.title())
                painter.setFont(c_font)
                fm_c = QFontMetrics(c_font)
                cw = fm_c.horizontalAdvance(cname)
                ch = fm_c.height()
                # Soft drop-shadow + translucent county header
                painter.setPen(QColor(10, 14, 22, 190))
                painter.drawText(QPointF(cx - cw * 0.5 + 1, cy - 2 + 1), cname)
                col = QColor(county.color).lighter(140)
                col.setAlpha(215)
                painter.setPen(col)
                painter.drawText(QPointF(cx - cw * 0.5, cy - 2), cname)

                painter.setFont(s_font)
                fm_s = QFontMetrics(s_font)
                sw = fm_s.horizontalAdvance(sub)
                painter.setPen(QColor(10, 14, 22, 180))
                painter.drawText(QPointF(cx - sw * 0.5 + 1, cy + ch - 4 + 1), sub)
                painter.setPen(QColor(226, 232, 240, 185))
                painter.drawText(QPointF(cx - sw * 0.5, cy + ch - 4), sub)

        # 4. Screen-space town pins & readable pill-backed collision-free labels
        font = QFont("Sans Serif", 9, QFont.Weight.Bold)
        painter.setFont(font)
        fm = QFontMetrics(font)
        placed_rects = []
        offsets = [
            (10, -14),
            (10, 8),
            (-6, -24),
            (-6, 16),
        ]

        for t in towns_src:
            sp = self.mapFromScene(QPointF(t["x"], t["y"]))
            cx, cy = float(sp.x()), float(sp.y())
            if not vp_rect.contains(int(cx), int(cy)):
                continue
            is_start = bool(t.get("is_start", False))
            pin_r = 7.5 if is_start else (6.0 if t.get("kind") == "city" else 4.4)

            if is_start:
                # GM-only golden beacon rings around the Starting Town
                painter.setBrush(QColor(250, 204, 21, 55))
                painter.setPen(QPen(QColor("#facc15"), 2.0))
                painter.drawEllipse(QPointF(cx, cy), 14.5, 14.5)
                painter.setPen(QPen(QColor("#0f172a"), 1.8))
                painter.setBrush(QColor("#f59e0b"))
                painter.drawEllipse(QPointF(cx, cy), pin_r, pin_r)
            elif draw_macro_lines:
                painter.setPen(QPen(QColor("#f8fafc"), 1.6))
                painter.setBrush(QColor("#2563eb") if t.get("kind") == "city" else QColor("#334155"))
                painter.drawEllipse(QPointF(cx, cy), pin_r, pin_r)

            raw_name = str(t.get("name", "Town"))
            name = f"★ {raw_name} · STARTING TOWN" if is_start else raw_name
            tw = fm.horizontalAdvance(name)
            th = fm.height()
            pad_x, pad_y = (8.0, 3.0) if is_start else (6.0, 2.0)

            chosen = None
            for ox, oy in offsets:
                cand = QRectF(cx + ox, cy + oy - th, tw + pad_x * 2, th + pad_y * 2)
                if is_start or not any(cand.intersects(r.adjusted(-3, -2, 3, 2)) for r in placed_rects):
                    chosen = cand
                    break
            if chosen is None:
                continue
            placed_rects.append(chosen)

            if is_start:
                painter.setBrush(QColor(24, 20, 8, 240))
                painter.setPen(QPen(QColor("#facc15"), 1.8))
                painter.drawRoundedRect(chosen, 5.0, 5.0)
                painter.setPen(QColor("#fef08a"))
                painter.drawText(chosen, Qt.AlignmentFlag.AlignCenter, name)
            else:
                painter.setBrush(QColor(15, 20, 30, 215))
                border_col = QColor(96, 165, 250, 190) if t.get("kind") == "city" else QColor(148, 163, 184, 150)
                painter.setPen(QPen(border_col, 1.0))
                painter.drawRoundedRect(chosen, 4.0, 4.0)
                painter.setPen(QColor("#f8fafc"))
                painter.drawText(chosen, Qt.AlignmentFlag.AlignCenter, name)

        painter.restore()

    def drawBackground(self, p, rect):
        p.fillRect(rect, QColor("#1e2127") if self.dark else QColor("#f5f0e6"))
        if Atlas.current is not None:
            try:
                draw_world(self, p, rect)
            except Exception:
                if not Atlas.warned:
                    Atlas.warned = True
                    import traceback
                    traceback.print_exc()
        if Elevation.show_contours:
            try:
                vr = self.mapToScene(self.viewport().rect()).boundingRect()
                draw_2d_contours(self, p, vr, self.transform().m11(), Atlas.current)
            except Exception:
                pass
        g = LEVELS[level_for_zoom(self.transform().m11())][1] * UNITS_PER_FT
        step = g * self.transform().m11()
        if not self.show_grid or Snap.grid_type == "none" or step < 4:
            return
        minor = QColor(255, 255, 255, 26) if self.dark else QColor(90, 70, 40, 50)
        major = QColor(255, 255, 255, 72) if self.dark else QColor(90, 70, 40, 120)
        l, t, r, b = rect.left(), rect.top(), rect.right(), rect.bottom()

        if Snap.grid_type == "square":
            is_nav = bool(getattr(self, "_is_navigating", False))
            # Axis-aligned straight grid lines render ~4x faster and crisper with AA disabled!
            was_aa = bool(p.renderHints() & QPainter.Antialiasing)
            if was_aa:
                p.setRenderHint(QPainter.Antialiasing, False)
            minor_lines, major_lines = [], []
            draw_minor = (step >= 10) and not is_nav
            for i in range(math.floor(l / g), math.ceil(r / g) + 1):
                if i % 5 == 0:
                    major_lines.append(QLineF(i * g, t, i * g, b))
                elif draw_minor:
                    minor_lines.append(QLineF(i * g, t, i * g, b))
            for j in range(math.floor(t / g), math.ceil(b / g) + 1):
                if j % 5 == 0:
                    major_lines.append(QLineF(l, j * g, r, j * g))
                elif draw_minor:
                    minor_lines.append(QLineF(l, j * g, r, j * g))
            if minor_lines:
                p.setPen(QPen(minor, 0))
                p.drawLines(minor_lines)
            if major_lines:
                p.setPen(QPen(major, 0))
                p.drawLines(major_lines)
            if was_aa:
                p.setRenderHint(QPainter.Antialiasing, True)
        elif Snap.grid_type in ("hex_pointy", "hex_flat"):
            if step < 10:
                return
            p.setPen(QPen(major, 0))
            R = g / math.sqrt(3)
            if Snap.grid_type == "hex_pointy":
                dx, dy = math.sqrt(3) * R, 1.5 * R
                r0, r1 = math.floor(t / dy) - 1, math.ceil(b / dy) + 1
                c0, c1 = math.floor(l / dx) - 1, math.ceil(r / dx) + 1
                corners = [QPointF(R * math.cos(math.radians(60 * k - 30)),
                                   R * math.sin(math.radians(60 * k - 30))) for k in range(6)]
                lines = []
                for row in range(r0, r1 + 1):
                    cy = row * dy
                    off = (dx / 2) if (row % 2) else 0.0
                    for col in range(c0, c1 + 1):
                        cx = col * dx + off
                        for k in range(3):
                            a, b_pt = corners[k], corners[k + 1]
                            lines.append(QLineF(cx + a.x(), cy + a.y(), cx + b_pt.x(), cy + b_pt.y()))
                p.drawLines(lines)
            else:
                dx, dy = 1.5 * R, math.sqrt(3) * R
                c0, c1 = math.floor(l / dx) - 1, math.ceil(r / dx) + 1
                r0, r1 = math.floor(t / dy) - 1, math.ceil(b / dy) + 1
                corners = [QPointF(R * math.cos(math.radians(60 * k)),
                                   R * math.sin(math.radians(60 * k))) for k in range(6)]
                lines = []
                for col in range(c0, c1 + 1):
                    cx = col * dx
                    off = (dy / 2) if (col % 2) else 0.0
                    for row in range(r0, r1 + 1):
                        cy = row * dy + off
                        for k in range(3):
                            a, b_pt = corners[k], corners[k + 1]
                            lines.append(QLineF(cx + a.x(), cy + a.y(), cx + b_pt.x(), cy + b_pt.y()))
                p.drawLines(lines)

    def drawForeground(self, p, rect):
        draw_overlay(self, p, rect, False)
        draw_chalk(self, p)
        draw_ruler_and_template(self, p)
        draw_pings(self, p)
        if self.tool == "prefab" and self.active_prefab and self._hover_scene_pt is not None:
            pt = self.snap_pt(self._hover_scene_pt)
            pw = float(self.active_prefab.get("width", CELL * 4))
            ph = float(self.active_prefab.get("height", CELL * 4))
            p.save()
            p.translate(pt)
            p.rotate(self.prefab_rot)
            pen = QPen(QColor("#38bdf8"), 2.0, Qt.DashLine)
            pen.setCosmetic(True)
            p.setPen(pen)
            p.setBrush(QColor(56, 189, 248, 36))
            p.drawRect(QRectF(-pw / 2.0, -ph / 2.0, pw, ph))
            p.restore()
        self._draw_macro_world_overlay(p)

    def leaveEvent(self, e):
        super().leaveEvent(e)
        if Pointer.dm is not None:
            Pointer.dm = None
            self.main.update_player_pointer()

    def scrollContentsBy(self, dx, dy):
        super().scrollContentsBy(dx, dy)
        if not getattr(self, "_suppress_view_notify", False):
            self.main.on_dm_view_changed()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.main.on_dm_view_changed()

    def wheelEvent(self, e):
        dy = e.angleDelta().y()
        if dy == 0:
            dy = e.pixelDelta().y()
        if dy == 0:
            e.accept()
            return
        steps = max(-1.5, min(1.5, dy / 120.0))
        self.zoom(1.25 ** steps, vp_pos=e.position())
        e.accept()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Space and not e.isAutoRepeat():
            self._space = True
            self.refresh_cursor()
            return
        if e.key() in (Qt.Key_Q, Qt.Key_E):
            delta = -15.0 if e.key() == Qt.Key_Q else 15.0
            if self.main.rotate_selected_tokens_light(delta):
                e.accept()
                return
        super().keyPressEvent(e)

    def keyReleaseEvent(self, e):
        if e.key() == Qt.Key_Space and not e.isAutoRepeat():
            self._space = False
            self.refresh_cursor()
            return
        super().keyReleaseEvent(e)

    def _add_floor_submenu(self, menu, items):
        sub_f = menu.addMenu("Move to Floor")
        cur_f = getattr(items[0], "floor", "1F") if len(items) == 1 else None
        for flr in FLOOR_ORDER:
            act = sub_f.addAction(flr)
            if cur_f is not None:
                act.setCheckable(True)
                act.setChecked(flr == cur_f)
            act.triggered.connect(lambda _=False, f=flr, its=list(items): self.main.move_items_to_floor(its, f))

    def _add_structural_hp_menu(self, menu, item):
        sub_hp = menu.addMenu("Structural HP / Fortify")
        for label, hp_val in FORTIFICATION_PRESETS:
            sub_hp.addAction(label, lambda _=False, h=hp_val, it=item: self.main.fortify_structure(it, h))
        sub_hp.addSeparator()
        sub_hp.addAction("Custom Max HP...", lambda _=False, it=item: self._prompt_custom_hp(it))
        if item.hp_max > 0:
            sub_hp.addAction("Clear Structural HP", lambda _=False, it=item: self.main.fortify_structure(it, 0))
            sub_dmg = menu.addMenu(f"Damage Structure ({item.hp_cur}/{item.hp_max} HP)")
            for amt in (1, 2, 3, 5, 8):
                sub_dmg.addAction(f"-{amt} HP", lambda _=False, a=amt, it=item: self.main.damage_structure(it, a))
            sub_dmg.addSeparator()
            sub_dmg.addAction("Custom Damage...", lambda _=False, it=item: self._prompt_damage_structure(it))
            menu.addAction("Repair Structure (Full HP)", lambda _=False, it=item: self.main.repair_structure(it))

    def _prompt_custom_hp(self, item):
        val, ok = QInputDialog.getInt(self, "Structural Max HP", "Set Max HP (0 to clear):", item.hp_max or 15, 0, 500)
        if ok:
            self.main.fortify_structure(item, val)

    def _prompt_damage_structure(self, item):
        val, ok = QInputDialog.getInt(self, "Damage Structure", "Damage amount:", 5, 1, 500)
        if ok:
            self.main.damage_structure(item, val)

    def _top_active_item(self, pos):
        """Return topmost item at viewport `pos` on the active floor, ignoring ghosted 1F reference items."""
        active = Floors.active
        for cand in self.items(pos):
            if hasattr(cand, "floor") and (getattr(cand, "floor", "1F") or "1F") != active:
                continue
            return cand
        return None

    def _ghost_building_at(self, pos):
        """Return a ghosted 1F BuildingItem under `pos` when viewing another floor (e.g. 2F / B1 / Roof)."""
        if Floors.active == "1F" or not Floors.show_ghost:
            return None
        for cand in self.items(pos):
            if isinstance(cand, BuildingItem) and (getattr(cand, "floor", "1F") or "1F") == "1F":
                return cand
        return None

    def contextMenuEvent(self, e):
        it = self._top_active_item(e.pos())
        sel = [x for x in self.scene().selectedItems() if hasattr(x, "to_dict")]
        if isinstance(it, PinItem):
            menu = QMenu(self)
            menu.addAction("Edit Pin && DM Notes...", lambda: self.main.edit_pin(it))
            vis_lbl = "Hide from Player Screen (DM-Only)" if it.visible_to_players else "Show Pin && Title on Player Screen"
            menu.addAction(vis_lbl, lambda: self.main.toggle_pin_visibility(it))
            self._add_floor_submenu(menu, [it])
            menu.addSeparator()
            menu.addAction("Delete Pin", lambda: self.main.delete_items([it]))
            menu.exec(e.globalPos())
            self._clear_sticky_pan()
            e.accept()
            return
        if isinstance(it, HazardItem):
            menu = QMenu(self)
            def _resize_haz():
                val, ok = QInputDialog.getInt(self, "Hazard Size", "Size (squares):", it.size_sq, 1, 30)
                if ok:
                    it.prepareGeometryChange()
                    it.size_sq = val
                    it.update()
                    self.main.refresh_views()
            menu.addAction("Resize Hazard...", _resize_haz)
            self._add_floor_submenu(menu, [it])
            menu.addSeparator()
            menu.addAction("Delete Hazard", lambda: self.undo.push(RemoveCommand(self.scene(), [it])))
            menu.exec(e.globalPos())
            self._clear_sticky_pan()
            e.accept()
            return
        if isinstance(it, TokenItem):
            menu = QMenu(self)
            menu.addAction("Edit Token...", lambda: self.main.edit_token(it))
            sub = menu.addMenu("Toggle Status")
            for sname in STATUS_COLORS:
                act = sub.addAction(sname)
                act.setCheckable(True)
                act.setChecked(sname in it.statuses)
                act.triggered.connect(lambda checked, s=sname, tok=it: self.main.toggle_token_status(tok, s, checked))
            sub_l = menu.addMenu("Light / Flashlight")
            for lbl, lft, lcone, lcol in LIGHT_PRESETS:
                sub_l.addAction(
                    lbl,
                    lambda _=False, tok=it, rf=lft, rc=lcone, col=lcol: self.main.set_token_light(tok, rf, rc, col),
                )
            sub_l.addSeparator()
            click_sp = self.mapToScene(e.pos())
            sub_l.addAction("Aim Light Toward Cursor", lambda tok=it, pt=click_sp: self.main.aim_token_light_at(tok, pt))
            sub_alt = menu.addMenu(f"Altitude / Fly ({getattr(it, 'altitude_ft', 0.0):+.0f} ft)")
            sub_alt.addAction("+5 ft Higher", lambda tok=it: self.main.set_token_altitude(tok, getattr(tok, "altitude_ft", 0.0) + 5.0))
            sub_alt.addAction("-5 ft Lower", lambda tok=it: self.main.set_token_altitude(tok, max(0.0, getattr(tok, "altitude_ft", 0.0) - 5.0)))
            sub_alt.addSeparator()
            for alt_v in (0, 5, 10, 15, 20, 30, 50):
                lbl_a = "Land (0 ft)" if alt_v == 0 else f"+{alt_v} ft"
                sub_alt.addAction(lbl_a, lambda _=False, tok=it, av=float(alt_v): self.main.set_token_altitude(tok, av))
            if hasattr(self.main, "combat_dock"):
                menu.addAction("Add to Combat Tracker", lambda tok=it: (self.main.combat_dock.add_tokens([tok]), self.main.combat_dock.raise_()))
            self._add_floor_submenu(menu, [it])
            if len(sel) >= 1:
                menu.addAction("Save Selection as Prefab...", self.main.save_selection_as_prefab)
            menu.addSeparator()
            menu.addAction("Delete Token", lambda: self.undo.push(RemoveCommand(self.scene(), [it])))
            menu.exec(e.globalPos())
            self._clear_sticky_pan()
            e.accept()
            return
        if isinstance(it, BuildingItem):
            menu = QMenu(self)
            menu.addAction("Edit Building...", lambda: self.main.edit_building(it))
            menu.addAction("Generate Interior Furniture", lambda: self.main.populate_building_interior(it, force=True))
            sub_story = menu.addMenu("Add Story on Floor (Copy Footprint)")
            b_cur = getattr(it, "floor", "1F") or "1F"
            for flr in FLOOR_ORDER:
                if flr == b_cur:
                    continue
                sub_story.addAction(
                    f"Create {flr} Story",
                    lambda _=False, f=flr, bld=it: self.main.duplicate_building_to_floor(bld, f, generate_interior=False),
                )
            self._add_floor_submenu(menu, [it])
            if hasattr(self.main, "contagion_gm_dock"):
                gm = self.main.contagion_gm_dock
                matched = gm.zone_for_building(it)
                menu.addSeparator()
                menu.addAction(
                    f"Generate Loot Table ({matched})",
                    lambda: gm.scavenge_building(it, show_dialog=True),
                )
                sub_loot = menu.addMenu("Generate Loot Table (Choose Zone)")
                for zname in gm.scavenge_zones():
                    sub_loot.addAction(
                        zname,
                        lambda _=False, zn=zname: gm.scavenge_building(it, zone_override=zn, show_dialog=True),
                    )
                menu.addAction(
                    "Roll Breach / Entry Hazard (d20)",
                    lambda: gm.roll_simple_table("location_breaches", f"Breach ({it.label or it.kind})", show_dialog=True),
                )
                # Building Status Stamps (Looted / Searched / Barricaded / Safehouse / Cleared)
                def _stamp_building(tag_val, bld=it):
                    bld.status_tag = tag_val
                    bld.update()
                    self.main.refresh_views()
                    bridge = getattr(self.main, "_multiclient_bridge", None)
                    if bridge is not None and bridge.is_running:
                        bridge.push_state_if_changed(force=True)
                    bname = bld.label or bld.kind
                    self.main.statusBar().showMessage(
                        f"Stamped '{bname}' as {tag_val}." if tag_val else f"Cleared status stamp on '{bname}'."
                    )

                cur_st = getattr(it, "status_tag", "")
                menu.addAction(
                    "Clear 'Looted' Stamp" if cur_st == "Looted" else "✓ Mark as Looted",
                    lambda: _stamp_building("" if cur_st == "Looted" else "Looted"),
                )
                sub_st = menu.addMenu("Mark Building Status")
                for st_lbl in ("Looted", "Searched", "Barricaded", "Safehouse", "Cleared"):
                    prefix = "● " if cur_st == st_lbl else ""
                    sub_st.addAction(f"{prefix}{st_lbl}", lambda _=False, sv=st_lbl: _stamp_building(sv))
                if cur_st:
                    sub_st.addSeparator()
                    sub_st.addAction("Clear Status Stamp", lambda: _stamp_building(""))
            menu.addSeparator()
            if len(sel) >= 1:
                menu.addAction("Save Selection as Prefab...", self.main.save_selection_as_prefab)
            menu.addAction("Delete Building", lambda: self.undo.push(RemoveCommand(self.scene(), [it])))
            menu.exec(e.globalPos())
            self._clear_sticky_pan()
            e.accept()
            return
        if isinstance(it, DoorWallItem):
            menu = QMenu(self)
            if it.interactive:
                lbl = "Close" if it.is_open else "Open"
                kind_lbl = "Door" if it.is_door else "Window"
                menu.addAction(
                    f"{lbl} {kind_lbl}",
                    lambda dw=it: self.undo.push(ToggleDoorCommand(dw, on_change=self.main.schedule_vision)),
                )
            self._add_structural_hp_menu(menu, it)
            self._add_floor_submenu(menu, [it])
            menu.addSeparator()
            menu.addAction("Delete", lambda: self.undo.push(RemoveCommand(self.scene(), [it])))
            menu.exec(e.globalPos())
            self._clear_sticky_pan()
            e.accept()
            return
        if isinstance(it, FenceItem):
            menu = QMenu(self)
            self._add_structural_hp_menu(menu, it)
            self._add_floor_submenu(menu, [it])
            menu.addSeparator()
            menu.addAction("Delete Fence", lambda: self.undo.push(RemoveCommand(self.scene(), [it])))
            menu.exec(e.globalPos())
            self._clear_sticky_pan()
            e.accept()
            return
        if sel:
            menu = QMenu(self)
            menu.addAction("Save Selection as Prefab...", self.main.save_selection_as_prefab)
            self._add_floor_submenu(menu, sel)
            menu.addSeparator()
            menu.addAction("Drop Map Pin Here...", lambda: self.main.create_pin_at(self.mapToScene(e.pos())))
            menu.exec(e.globalPos())
            self._clear_sticky_pan()
            e.accept()
            return
        ghost_b = self._ghost_building_at(e.pos())
        if ghost_b is not None:
            flr = Floors.active
            menu = QMenu(self)
            menu.addAction(
                f"Create {flr} Story Here (Copy Footprint)",
                lambda bld=ghost_b, f=flr: self.main.duplicate_building_to_floor(bld, f, generate_interior=False),
            )
            menu.addAction(
                f"Create {flr} Story + Generate Interior",
                lambda bld=ghost_b, f=flr: self.main.duplicate_building_to_floor(bld, f, generate_interior=True),
            )
            menu.addSeparator()
            menu.addAction("Switch Back to 1F", lambda: self.main.set_active_floor("1F"))
            menu.exec(e.globalPos())
            self._clear_sticky_pan()
            e.accept()
            return
        super().contextMenuEvent(e)

    def mouseDoubleClickEvent(self, e):
        if self.tool == "select":
            pos = e.position().toPoint()
            it = self._top_active_item(pos)
            if isinstance(it, PinItem):
                self.main.edit_pin(it)
                e.accept()
                return
            if isinstance(it, DoorWallItem) and it.interactive:
                self.undo.push(ToggleDoorCommand(it, on_change=self.main.schedule_vision))
                e.accept()
                return
            if isinstance(it, (TokenItem, BuildingItem)):
                (self.main.edit_token if isinstance(it, TokenItem) else self.main.edit_building)(it)
                e.accept()
                return
            if it is None and self._ghost_building_at(pos) is not None:
                self.main.statusBar().showMessage(
                    f"1F reference ghost — right-click to create a {Floors.active} story here or switch back to 1F."
                )
                e.accept()
                return
            super().mouseDoubleClickEvent(e)
        else:
            self.mousePressEvent(e)

    def mousePressEvent(self, e):
        pos = e.position().toPoint()
        if e.button() in (Qt.MiddleButton, Qt.RightButton) or (e.button() == Qt.LeftButton and self._space):
            self._pan, self._pan_btn = pos, e.button()
            self.viewport().setCursor(Qt.ClosedHandCursor)
            e.accept()
            return
        if e.button() != Qt.LeftButton:
            return
        sp = self.mapToScene(pos)

        if self._calibrating_underlay is not None:
            self._start = self._end = sp
            self._cur = StrokeItem([], "#22d3ee", 2 / max(self.transform().m11(), 1e-6))
            self.scene().addItem(self._cur)
            return

        t = self.tool
        if t == "select":
            super().mousePressEvent(e)
            Snap.dragging = True
            self._press_pos = {it: it.pos() for it in self.scene().selectedItems()}
            sel_toks = [it for it in self.scene().selectedItems() if isinstance(it, TokenItem)]
            if sel_toks:
                self.main.update_token_perk_preview(sel_toks[0])
        elif t == "measure":
            Ruler.active = True
            Ruler.start = Ruler.end = self.snap_pt(sp)
            self.main.refresh_views()
        elif t == "template":
            Template.active = True
            Template.start = self.snap_pt(sp)
            Template.end = QPointF(Template.start.x() + Template.size_ft * UNITS_PER_FT, Template.start.y())
            self.main.refresh_views()
        elif t == "pen":
            self._cur = StrokeItem([sp, QPointF(sp.x() + 0.01, sp.y())], self.pen_color,
                                   self.pen_width * Snap.step / CELL)
            self._last = sp
            self.scene().addItem(self._cur)
        elif t in ("line", "rect"):
            self._start = self._end = self.snap_pt(sp)
            self._cur = StrokeItem([], self.pen_color, self.pen_width * Snap.step / CELL,
                                   self.fill and t == "rect")
            self.scene().addItem(self._cur)
        elif t == "road":
            self._road_straight = (self.road_mode == "Straight") or bool(e.modifiers() & Qt.ShiftModifier)
            if self._road_straight:
                self._start = self._end = self.snap_road(sp, self.road_width)
                self._cur = RoadItem([self._start, self._end], self.road_style, self.road_width)
            else:
                self._start = self._end = self._last = sp
                self._cur = RoadItem([sp, QPointF(sp.x() + 0.01, sp.y())], self.road_style, self.road_width)
            self.scene().addItem(self._cur)
        elif t == "fence":
            self._start = self._end = self.snap_pt(sp)
            self._cur = FenceItem([self._start, self._end], self.fence_style, Snap.step / CELL)
            self.scene().addItem(self._cur)
        elif t == "doorwall":
            it = self._top_active_item(pos)
            if isinstance(it, DoorWallItem) and it.interactive:
                self.undo.push(ToggleDoorCommand(it, on_change=self.main.schedule_vision))
                kind_lbl = "Door" if it.is_door else "Window"
                state_lbl = "Open" if it.is_open else "Closed"
                self.main.statusBar().showMessage(f"{kind_lbl}: {state_lbl}")
                return
            self._start = self._end = self.snap_pt(sp)
            self._cur = DoorWallItem(
                [self._start, self._end],
                kind=self.doorwall_kind,
                is_open=getattr(self, "doorwall_open", False),
            )
            self.scene().addItem(self._cur)
        elif t == "building":
            self._start = sp
            self._bld_standard = (self.building_mode == "Standard") and not (e.modifiers() & Qt.ShiftModifier)
            self._cur = BuildingItem(self.building_kind, CELL, CELL)
            if self._bld_standard:
                self._cur.set_rect(self.standard_building_rect(sp))
            else:
                self._cur.set_rect(self.building_rect(sp, sp))
            self.scene().addItem(self._cur)
        elif t in ("terrain", "reveal"):
            width_ft = self.terrain_brush * Snap.step / UNITS_PER_FT
            if self.terrain_mode == "Rectangle":
                self._start = self._end = self.snap_pt(sp)
                pts, mode = [self._start, self._start], "rect"
            else:
                pts, mode = [sp, QPointF(sp.x() + 0.01, sp.y())], "brush"
                self._last = sp
            self._cur = (TerrainItem(pts, self.terrain_type, mode, width_ft) if t == "terrain"
                         else RevealItem(pts, mode, width_ft))
            self.scene().addItem(self._cur)
        elif t == "prop":
            if self.prop_kind in PROP_UNITS:
                pw, ph = PROP_UNITS[self.prop_kind]
            else:
                asset = get_prop_asset(self.prop_kind)
                if isinstance(asset, QSvgRenderer) and asset.isValid():
                    vb = asset.viewBoxF()
                    aspect = (vb.width() / vb.height()) if vb.height() > 0 else 1.0
                    pw, ph = 100 * aspect, 100
                elif isinstance(asset, QPixmap) and not asset.isNull():
                    aspect = (asset.width() / asset.height()) if asset.height() > 0 else 1.0
                    pw, ph = 100 * aspect, 100
                else:
                    pw, ph = 100, 100
            c = self.snap_pt(sp)
            prop = PropItem(self.prop_kind, pw, ph, self.prop_rot)
            prop.floor = Floors.active
            prop.setPos(c.x() - pw / 2, c.y() - ph / 2)
            self.undo.push(AddCommand(self.scene(), [prop], "Place prop"))
        elif t == "pin":
            self.main.create_pin_at(sp)
        elif t == "hazard":
            c = self.snap_pt(sp)
            haz = HazardItem(self.hazard_kind, self.hazard_size_sq, floor=Floors.active)
            haz.setPos(c)
            self.undo.push(AddCommand(self.scene(), [haz], f"Place {haz.label}"))
        elif t == "prefab":
            self.main.stamp_active_prefab_at(self.snap_pt(sp))
        elif t == "chalk":
            chalk_begin(sp, self.transform().m11())
            self.main.refresh_views()
        elif t == "token":
            self.place_token(sp)
        elif t == "eraser":
            self._erased = []
            self.erase_at(sp)

    def mouseMoveEvent(self, e):
        pos = e.position().toPoint()
        if self._pan is not None:
            if not (e.buttons() & (Qt.MiddleButton | Qt.RightButton)) and not self._space:
                self._clear_sticky_pan()
                return
            d = pos - self._pan
            if d.x() != 0 or d.y() != 0:
                self._pan = pos
                self._begin_dm_fast_nav()
                h, v = self.horizontalScrollBar(), self.verticalScrollBar()
                h.setValue(h.value() - d.x())
                v.setValue(v.value() - d.y())
            return
        sp = self.mapToScene(pos)
        self._hover_scene_pt = sp
        if self.tool == "prefab" and self.active_prefab:
            self.viewport().update()
        if Pointer.laser:
            Pointer.dm = sp
            self.main.update_player_pointer()

        if self._calibrating_underlay is not None and self._cur is not None and (e.buttons() & Qt.LeftButton):
            self._end = sp
            s = self._start
            self._cur.pts = [s, QPointF(sp.x(), s.y()), sp, QPointF(s.x(), sp.y()), s]
            self._cur.rebuild()
            self.show_status(sp)
            return

        t = self.tool
        if not (e.buttons() & Qt.LeftButton) or t == "select":
            super().mouseMoveEvent(e)
        elif t == "measure" and Ruler.active:
            Ruler.end = self.snap_pt(sp)
            self.main.refresh_views()
        elif t == "template" and Template.active:
            Template.end = self.snap_pt(sp)
            self.main.refresh_views()
        elif t == "pen" and self._cur:
            if (sp - self._last).manhattanLength() * self.transform().m11() >= 2:
                self._cur.add_point(sp)
                self._last = sp
        elif t in ("line", "rect") and self._cur:
            self._end = end = self.snap_pt(sp)
            s = self._start
            if t == "line":
                self._cur.pts = [s, end]
            else:
                self._cur.pts = [s, QPointF(end.x(), s.y()), end, QPointF(s.x(), end.y()), s]
            self._cur.rebuild()
        elif t == "road" and self._cur:
            if getattr(self, "_road_straight", False):
                self._end = self.snap_road(sp, self.road_width)
                self._cur.pts = [self._start, self._end]
                self._cur.rebuild()
            elif (sp - self._last).manhattanLength() * self.transform().m11() >= 8:
                self._end = sp
                self._cur.pts.append(QPointF(sp))
                self._cur.rebuild()
                self._last = sp
        elif t in ("fence", "doorwall") and self._cur:
            self._end = self.snap_pt(sp)
            self._cur.pts = [self._start, self._end]
            self._cur.rebuild()
        elif t == "building" and self._cur:
            if getattr(self, "_bld_standard", False):
                self._cur.set_rect(self.standard_building_rect(sp))
            else:
                self._cur.set_rect(self.building_rect(self._start, sp))
        elif t in ("terrain", "reveal") and self._cur:
            if self._cur.mode == "rect":
                self._end = self.snap_pt(sp)
                s0, end = self._start, self._end
                self._cur.pts = [s0, QPointF(end.x(), s0.y()), end, QPointF(s0.x(), end.y()), s0]
                self._cur.rebuild()
            elif (sp - self._last).manhattanLength() * self.transform().m11() >= 2:
                self._cur.add_point(sp)
                self._last = sp
        elif t == "chalk":
            chalk_move(sp, self.transform().m11())
            self.main.refresh_views()
        elif t == "eraser":
            self.erase_at(sp)
        self.show_status(sp)

    def mouseReleaseEvent(self, e):
        if self._pan is not None:
            if e.button() == self._pan_btn:
                self._pan = None
                self.refresh_cursor()
            return
        if e.button() != Qt.LeftButton:
            return

        if self._calibrating_underlay is not None and self._cur is not None:
            self.scene().removeItem(self._cur)
            self._cur = None
            underlay = self._calibrating_underlay
            self._calibrating_underlay = None
            w_box = abs(self._end.x() - self._start.x())
            h_box = abs(self._end.y() - self._start.y())
            sq = max(w_box, h_box)
            if sq > 2:
                scale_factor = CELL / sq
                underlay.prepareGeometryChange()
                underlay.w *= scale_factor
                underlay.h *= scale_factor
                underlay.setPos(0, 0)
                underlay.update()
                self.main.statusBar().showMessage("Grid calibrated to 5 ft squares!")
            return

        t = self.tool
        if t == "select":
            super().mouseReleaseEvent(e)
            Snap.dragging = False
            moves = []
            for it, old in self._press_pos.items():
                if it.scene() is not None and it.pos() != old:
                    if Snap.on and not isinstance(it, TokenItem):
                        snapped = snap_point_to_grid(it.pos())
                        if snapped != it.pos():
                            it.setPos(snapped)
                    if it.pos() != old:
                        moves.append((it, old, it.pos()))
            self._press_pos = {}
            if moves:
                self.undo.push(MoveCommand(moves))
        elif t in ("pen", "line", "rect", "road", "fence", "doorwall", "building", "terrain", "reveal") and self._cur:
            item, self._cur = self._cur, None
            self.scene().removeItem(item)
            curved_road = (t == "road" and not getattr(self, "_road_straight", False))
            if curved_road and len(item.pts) >= 3 and worldgen is not None:
                smoothed = worldgen.chaikin([(p.x(), p.y()) for p in item.pts], 2)
                item.pts = [QPointF(x, y) for x, y in smoothed]
                item.rebuild()
            keep = (t in ("pen", "building") or curved_road
                    or (t in ("terrain", "reveal") and item.mode == "brush")
                    or self._start != self._end)
            if t == "building" and (item.w < 4 or item.h < 4):
                keep = False
            if keep:
                if hasattr(item, "floor"):
                    item.floor = Floors.active
                self.undo.push(AddCommand(self.scene(), [item], "Draw"))
        elif t == "chalk":
            chalk_end()
        elif t == "eraser" and self._erased:
            self.undo.push(RemoveCommand(self.scene(), self._erased))
            self._erased = []

    def _clear_sticky_pan(self):
        self._pan = None
        self._pan_btn = None
        self._space = False
        Snap.dragging = False
        self._press_pos = {}
        self.refresh_cursor()

    def focusOutEvent(self, e):
        self._clear_sticky_pan()
        super().focusOutEvent(e)

    def erase_at(self, sp):
        r = 10 / self.transform().m11()
        big_done = False
        for it in self.scene().items(QRectF(sp.x() - r, sp.y() - r, 2 * r, 2 * r), Qt.IntersectsItemShape):
            if getattr(it, "floor", "1F") != Floors.active:
                continue
            if self.erase_filter == "drawings":
                if isinstance(it, (StrokeItem, RevealItem)):
                    self.scene().removeItem(it)
                    self._erased.append(it)
                continue
            big = isinstance(it, (RoadItem, BuildingItem, TerrainItem))
            if isinstance(it, (StrokeItem, FenceItem, DoorWallItem, PropItem, RevealItem, HazardItem)) or (big and not big_done):
                big_done = big_done or big
                self.scene().removeItem(it)
                self._erased.append(it)

    def place_token(self, sp):
        toks = self.main.make_tokens(sp)
        for tk in toks:
            tk.floor = Floors.active
        self.undo.push(AddCommand(self.scene(), toks, "Place tokens" if len(toks) > 1 else "Place token"))


# ----------------------------------------------------------------------------- player screen
class PlayerView(QGraphicsView):
    def __init__(self, scene, main):
        super().__init__(scene)
        self.main = main
        self.viewport().setProperty("player_view", True)
        self.viewport().setCursor(Qt.OpenHandCursor)
        self.viewport().setMouseTracking(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self.setOptimizationFlags(
            QGraphicsView.DontSavePainterState | QGraphicsView.DontAdjustForAntialiasing
        )
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setViewportUpdateMode(QGraphicsView.SmartViewportUpdate)
        self.setInteractive(False)
        self.setTransformationAnchor(QGraphicsView.NoAnchor)
        self.setResizeAnchor(QGraphicsView.AnchorViewCenter)
        self.player_tool = "pan"  # "pan", "ruler", "ping"
        self._pan = None
        self._draw = False
        self._measuring = False
        self._is_navigating = False
        self._hold_pos = None
        self._hold_scene_pt = None

        # Debounce heavy sync/detail/antialias restore after panning or zooming so 60 FPS stays silky smooth
        self._nav_settle_timer = QTimer(self)
        self._nav_settle_timer.setSingleShot(True)
        self._nav_settle_timer.setInterval(110)
        self._nav_settle_timer.timeout.connect(self._on_nav_settled)

        self._nav_sync_timer = QTimer(self)
        self._nav_sync_timer.setSingleShot(True)
        self._nav_sync_timer.setInterval(55)
        self._nav_sync_timer.timeout.connect(self._emit_navigated)

        # Dedicated settle timer for GM mirror-follow bursts (restores full AA/fog without breaking Mirror mode)
        self._mirror_settle_timer = QTimer(self)
        self._mirror_settle_timer.setSingleShot(True)
        self._mirror_settle_timer.setInterval(120)
        self._mirror_settle_timer.timeout.connect(self._on_mirror_nav_settled)

        # Press-and-hold timer for quick Map Pings even in Pan mode
        self._ping_hold_timer = QTimer(self)
        self._ping_hold_timer.setSingleShot(True)
        self._ping_hold_timer.setInterval(300)
        self._ping_hold_timer.timeout.connect(self._trigger_hold_ping)

    def set_player_tool(self, tool: str):
        self.player_tool = tool if tool in ("pan", "ruler", "ping") else "pan"
        if self.player_tool != "ruler" and self._measuring:
            self._measuring = False
            Ruler.active = False
            self.main.refresh_views()
        cur = Qt.OpenHandCursor if self.player_tool == "pan" else Qt.CrossCursor
        self.viewport().setCursor(cur)

    def _begin_fast_nav(self):
        self._mirror_settle_timer.stop()
        if not self._is_navigating:
            self._is_navigating = True
            self.setRenderHint(QPainter.Antialiasing, False)
        self._nav_settle_timer.start()
        if not self._nav_sync_timer.isActive():
            self._nav_sync_timer.start()

    def _begin_mirror_fast_nav(self):
        self._nav_sync_timer.stop()
        self._nav_settle_timer.stop()
        if not self._is_navigating:
            self._is_navigating = True
            self.setRenderHint(QPainter.Antialiasing, False)
        self._mirror_settle_timer.start()

    def _on_mirror_nav_settled(self):
        if self._is_navigating:
            self._is_navigating = False
            self.setRenderHint(QPainter.Antialiasing, True)
            Zoom.tv = self.transform().m11()
            self.main.refresh_token_geometry()
            if getattr(self.main, "mirror", False):
                self.main.sync_player_view(fast=False)
            self.viewport().update()

    def _emit_navigated(self):
        Zoom.tv = self.transform().m11()
        self.main.player_navigated()

    def _on_nav_settled(self):
        self._is_navigating = False
        self.setRenderHint(QPainter.Antialiasing, True)
        Zoom.tv = self.transform().m11()
        self.main.refresh_token_geometry()
        self.main.player_navigated()
        self.viewport().update()

    def _trigger_hold_ping(self):
        if self._hold_scene_pt is not None and self._pan is not None:
            pt = self._hold_scene_pt
            self._pan = None
            self._hold_pos = None
            self._hold_scene_pt = None
            self.viewport().setCursor(Qt.OpenHandCursor)
            self._drop_ping(pt)

    def _drop_ping(self, scene_pt):
        lbl = ""
        pw = getattr(self.main, "player_win", None)
        if pw is not None and hasattr(pw, "active_player_label"):
            lbl = pw.active_player_label()
        self.main.trigger_ping(scene_pt, color="#38bdf8", label=lbl or "Ping")

    @property
    def dark(self):
        return self.main.view.dark

    @property
    def show_grid(self):
        return self.main.player_grid

    def drawBackground(self, p, rect):
        MapView.drawBackground(self, p, rect)

    def drawForeground(self, p, rect):
        draw_overlay(self, p, rect, True)
        draw_chalk(self, p)
        draw_ruler_and_template(self, p)
        draw_pings(self, p)
        draw_pointer(self, p)
        if self.transform().m11() < 0.08:
            MapView._draw_macro_world_overlay(self, p)

    def show_rect(self, rect, fast: bool = False):
        vp = self.viewport()
        if vp.width() <= 0 or vp.height() <= 0 or rect.width() <= 0 or rect.height() <= 0:
            return
        if fast:
            self._begin_mirror_fast_nav()
        s = max(ZOOM_MIN, min(ZOOM_MAX, min(vp.width() / rect.width(), vp.height() / rect.height())))
        cur_s = self.transform().m11()
        if abs(s - cur_s) > 1e-4 * max(1.0, cur_s):
            old_anchor = self.transformationAnchor()
            self.setTransformationAnchor(QGraphicsView.NoAnchor)
            self.setTransform(QTransform.fromScale(s, s))
            self.setTransformationAnchor(old_anchor)
        self.centerOn(rect.center())
        new_z = self.transform().m11()
        old_z = Zoom.tv
        Zoom.tv = new_z
        if not fast and (old_z <= 0.0 or abs(new_z - old_z) / max(old_z, 1e-6) > 0.03):
            self.main.refresh_token_geometry()

    def zoom_by(self, factor, center=False, vp_pos=None):
        cur = self.transform().m11()
        new_z = max(ZOOM_MIN, min(ZOOM_MAX, cur * factor))
        if abs(new_z - cur) < 1e-9 * max(1.0, cur):
            return
        self._begin_fast_nav()
        vp_rect = self.viewport().rect()
        if center or vp_pos is None:
            vp_qpt = vp_rect.center()
        else:
            vp_qpt = QPoint(round(vp_pos.x()), round(vp_pos.y()))
        scene_pt = self.mapToScene(vp_qpt)
        dx_px = vp_qpt.x() - vp_rect.width() * 0.5
        dy_px = vp_qpt.y() - vp_rect.height() * 0.5
        new_center = QPointF(scene_pt.x() - dx_px / new_z, scene_pt.y() - dy_px / new_z)
        self.setTransformationAnchor(QGraphicsView.NoAnchor)
        self.setTransform(QTransform.fromScale(new_z, new_z))
        self.centerOn(new_center)
        Zoom.tv = self.transform().m11()

    def nudge(self, dx, dy):
        self._begin_fast_nav()
        h, v = self.horizontalScrollBar(), self.verticalScrollBar()
        h.setValue(h.value() + dx)
        v.setValue(v.value() + dy)

    def wheelEvent(self, e):
        dy = e.angleDelta().y()
        if dy == 0:
            dy = e.pixelDelta().y()
        if dy == 0:
            e.accept()
            return
        steps = max(-1.5, min(1.5, dy / 120.0))
        self.zoom_by(1.22 ** steps, vp_pos=e.position())
        e.accept()

    def mousePressEvent(self, e):
        pos = e.position().toPoint()
        sp = self.mapToScene(pos)
        if e.button() == Qt.LeftButton and self.main.view.tool == "chalk":
            self._draw = True
            chalk_begin(sp, self.transform().m11())
            self.main.refresh_views()
        elif e.button() == Qt.LeftButton and (self.player_tool == "ping" or bool(e.modifiers() & Qt.ShiftModifier)):
            self._drop_ping(sp)
        elif e.button() == Qt.LeftButton and self.player_tool == "ruler":
            self._measuring = True
            Ruler.active = True
            Ruler.start = snap_point_to_grid(sp) if Snap.on else sp
            Ruler.end = Ruler.start
            self.main.refresh_views()
        else:
            self._pan = pos
            self._hold_pos = pos
            self._hold_scene_pt = sp
            self.viewport().setCursor(Qt.ClosedHandCursor)
            if e.button() == Qt.LeftButton and self.player_tool == "pan":
                self._ping_hold_timer.start()
        e.accept()

    def mouseMoveEvent(self, e):
        pos = e.position().toPoint()
        sp = self.mapToScene(pos)
        if self._draw:
            Pointer.tv = sp
            chalk_move(sp, self.transform().m11())
            self.main.refresh_views()
        elif self._measuring:
            Ruler.end = snap_point_to_grid(sp) if Snap.on else sp
            self.main.refresh_views()
        elif self._pan is not None:
            if self._hold_pos is not None:
                if (pos - self._hold_pos).manhattanLength() <= 6:
                    return
                self._ping_hold_timer.stop()
                self._hold_pos = None
                self._pan = pos
                return
            d = pos - self._pan
            if d.x() != 0 or d.y() != 0:
                self._pan = pos
                self._begin_fast_nav()
                h, v = self.horizontalScrollBar(), self.verticalScrollBar()
                h.setValue(h.value() - d.x())
                v.setValue(v.value() - d.y())
        elif Pointer.laser:
            Pointer.tv = sp
            self.viewport().update()
        else:
            if Pointer.tv is not None:
                Pointer.tv = None
                self.viewport().update()

    def mouseReleaseEvent(self, e):
        self._ping_hold_timer.stop()
        self._hold_pos = None
        self._hold_scene_pt = None
        if self._draw:
            chalk_end()
            self._draw = False
        if self._measuring:
            self._measuring = False
            Ruler.active = False
            self.main.refresh_views()
        if self._pan is not None:
            self._pan = None
            cur = Qt.OpenHandCursor if self.player_tool == "pan" else Qt.CrossCursor
            self.viewport().setCursor(cur)

    def leaveEvent(self, e):
        self._ping_hold_timer.stop()
        if Pointer.tv is not None:
            Pointer.tv = None
            self.viewport().update()
        super().leaveEvent(e)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.main.sync_player_view()

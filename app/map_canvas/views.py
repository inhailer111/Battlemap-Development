import math
from PySide6.QtCore import Qt, QEvent, QPoint, QPointF, QRectF, QLineF, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPixmap, QPointingDevice, QRegion, QTransform
from PySide6.QtWidgets import QFrame, QGraphicsItem, QGraphicsView, QInputDialog, QMainWindow, QMenu, QStyleOptionGraphicsItem
from PySide6.QtSvg import QSvgRenderer
from core.config import (
    CELL, UNITS_PER_FT, LEVELS, ZOOM_MIN, ZOOM_MAX, STATUS_COLORS,
    STANDARD_BUILDING_FT, DARK_PEN, FLOOR_ORDER, Floors, FORTIFICATION_PRESETS,
    HAZARD_PRESETS, LIGHT_PRESETS, Zoom, fmt_len, worldgen,
)
from core.math_utils import Snap, level_for_zoom, snap_point_to_grid
from core.tablet import TABLET_CFG, pressure_width_multiplier
from map_canvas.canvas_items import (
    TokenItem, BuildingItem, RoadItem, FenceItem, DoorWallItem,
    PropItem, TerrainItem, RevealItem, UnderlayItem, StrokeItem,
    HazardItem, PinItem,
)
from map_canvas.vision import Vision, draw_overlay, draw_overlay_for_rect
from map_canvas.elevation import Elevation, draw_2d_contours, surface_elevation_ft
from map_canvas.world_assets import Atlas, PROP_UNITS, get_prop_asset, draw_world, _WORLD_TILE_PYRAMID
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
        self._pan_origin = None
        self._pan_moved = False
        self._suppress_ctx_menu = False
        self._space = False
        # Native Pen Display / XP-Pen Artist 13.3 Pro stylus state
        self._tablet_drawing = False
        self._tablet_last_pressure = 0.5
        self._tablet_pre_eraser_tool = None
        self._stylus_in_use = False
        self._stylus_press_vp = None
        self._cur = self._start = self._end = None
        self._erased, self._press_pos = [], {}
        self._calibrating_underlay = None
        self._is_navigating = False
        self._suppress_view_notify = False
        # Two-Layer Foveated Motion Compositor:
        # 1) Low-res Surround Buffer (~3x3 screens = 1 full screen beyond every edge, ~4 MB RAM)
        #    so panning & zooming out ALWAYS reveal pre-rendered buildings/roads/terrain with ZERO blank edges!
        # 2) Crisp High-Res Viewport Center (~0.85x) layered on top, snapping to 100% native AA detail on settle
        #    while anything off-screen automatically returns to the compact low-res surround buffer.
        self._proxy_pm = None
        self._proxy_rect = None
        self._proxy_z = 0.0
        self._proxy_active = False
        self._capturing_proxy = False
        self._surround_pm = None
        self._surround_rect = None
        self._surround_z = 0.0
        self._surround_vis_sig = None
        self._surround_dirty = True
        self._surround_idle_timer = QTimer(self)
        self._surround_idle_timer.setSingleShot(True)
        self._surround_idle_timer.setInterval(180)
        self._surround_idle_timer.timeout.connect(self._on_surround_idle_bake)
        self._nav_settle_timer = QTimer(self)
        self._nav_settle_timer.setSingleShot(True)
        self._nav_settle_timer.setInterval(120)
        self._nav_settle_timer.timeout.connect(self._on_dm_nav_settled)
        if undo is not None and hasattr(undo, "indexChanged"):
            undo.indexChanged.connect(self._on_scene_mutated_invalidate)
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
        self.viewport().setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.viewport().setAttribute(Qt.WA_TabletTracking, True)
        self.viewport().setAutoFillBackground(False)
        self.setMouseTracking(True)
        self.set_tool("select")

    def _on_scene_mutated_invalidate(self, _idx=0):
        self.invalidate_surround_buffer(rebake=True)
        pw = getattr(self.main, "player_win", None)
        if pw is not None and hasattr(pw, "view") and hasattr(pw.view, "invalidate_surround_buffer"):
            pw.view.invalidate_surround_buffer(rebake=True)

    def invalidate_surround_buffer(self, rebake: bool = True):
        """Mark the off-screen low-res surround buffer stale (or free it when clearing/switching worlds)."""
        self._surround_dirty = True
        if not rebake:
            self._surround_pm = None
            self._surround_rect = None
            self._surround_z = 0.0
            if hasattr(self, "_surround_idle_timer"):
                try:
                    self._surround_idle_timer.stop()
                except RuntimeError:
                    pass
            return
        if not self._is_navigating and not self._capturing_proxy and self.isVisible():
            if hasattr(self, "_surround_idle_timer"):
                try:
                    self._surround_idle_timer.start(220)
                except RuntimeError:
                    pass

    def _on_surround_idle_bake(self):
        """Quietly pre-bake the 3x3 low-res surround buffer while idle so the next pan/zoom starts at 0 ms."""
        if self._is_navigating or self._capturing_proxy or not self.isVisible():
            return
        if self.scene() is None:
            return
        vp = self.viewport()
        if vp.width() <= 0 or vp.height() <= 0:
            return
        cur_z = self.transform().m11()
        vr = self.mapToScene(vp.rect()).boundingRect()
        need_bake = self._surround_dirty or self._surround_pm is None or self._surround_rect is None
        if not need_bake:
            # Recenter surround buffer whenever the viewport drifted >30% off center or zoom changed >20%
            c_old = self._surround_rect.center()
            c_new = vr.center()
            if (abs(c_new.x() - c_old.x()) > vr.width() * 0.30
                    or abs(c_new.y() - c_old.y()) > vr.height() * 0.30):
                need_bake = True
            elif abs(cur_z - self._surround_z) / max(1e-9, self._surround_z) > 0.20:
                need_bake = True
        if need_bake:
            self._refresh_surround_buffer()

    def _render_scene_region(self, scene_rect: QRectF, out_w: int, out_h: int, cur_z: float, low_res: bool = False) -> QPixmap:
        """Render an arbitrary scene rectangle (center high-res OR 3x3 low-res surround) with strict GM/Player privacy."""
        bg_col = QColor("#1e2127") if self.dark else QColor("#f5f0e6")
        is_pv = bool(self.viewport().property("player_view"))
        pm = QPixmap(max(16, int(out_w)), max(16, int(out_h)))
        pm.fill(bg_col)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing, False)
        p.setRenderHint(QPainter.SmoothPixmapTransform, False)

        sx = pm.width() / max(1e-6, scene_rect.width())
        sy = pm.height() / max(1e-6, scene_rect.height())
        tf = QTransform()
        tf.scale(sx, sy)
        tf.translate(-scene_rect.left(), -scene_rect.top())

        prev_pv = Zoom.painting_player_view
        prev_dm_nav = Zoom.dm_nav
        prev_tv_nav = Zoom.tv_nav
        prev_bs = Zoom.baking_surround
        Zoom.painting_player_view = is_pv
        Zoom.baking_surround = bool(low_res)
        if is_pv:
            Zoom.tv_nav = True
        else:
            Zoom.dm_nav = True
        try:
            # 1. World terrain pyramid, rivers, highways, elevation contours & optional grid
            p.save()
            p.setTransform(tf)
            if Atlas.current is not None:
                try:
                    draw_world(self, p, scene_rect, scene_rect=scene_rect, scale_override=sx)
                except Exception:
                    pass
            if Elevation.show_contours:
                try:
                    draw_2d_contours(self, p, scene_rect, sx, Atlas.current)
                except Exception:
                    pass
            if not low_res:
                MapView._draw_grid_lines(self, p, scene_rect, cur_z)
            p.restore()

            # 2. Scene items (merged roads, terrain, buildings, props, tokens, pins) above macro cull threshold.
            # Direct AscendingOrder paint loop avoids PySide6/Python 3.14 QGraphicsScene::render Shiboken bugs
            # AND lets us skip redundant RoadItem calls + off-screen PinItems for ~3x faster surround baking!
            if cur_z >= 0.014 and self.scene() is not None:
                RoadItem.begin_view_paint(self, paint_rect=scene_rect)
                opt = QStyleOptionGraphicsItem()
                scale_ratio = sx / max(1e-6, cur_z)
                try:
                    for it in self.scene().items(
                        scene_rect,
                        Qt.IntersectsItemBoundingRect,
                        Qt.AscendingOrder,
                    ):
                        if not it.isVisible():
                            continue
                        if low_res and isinstance(it, PinItem):
                            continue
                        if isinstance(it, RoadItem) and RoadItem._drawn_epoch == RoadItem._paint_epoch and it.opacity() >= 0.99:
                            continue
                        p.save()
                        if it.flags() & QGraphicsItem.ItemIgnoresTransformations:
                            pt_px = tf.map(it.scenePos())
                            it_tf = QTransform()
                            it_tf.translate(pt_px.x(), pt_px.y())
                            if abs(scale_ratio - 1.0) > 1e-3:
                                it_tf.scale(scale_ratio, scale_ratio)
                            p.setTransform(it_tf)
                        else:
                            p.setTransform(it.sceneTransform() * tf)
                        op = it.opacity()
                        if op < 0.999:
                            p.setOpacity(op)
                        it.paint(p, opt, None)
                        p.restore()
                finally:
                    RoadItem._paint_rect_override = None

            # 3. Bake Night tint, dynamic lights & Fog of War ONCE into the buffer so panning/zooming
            #    incurs 0.00 ms per-frame fog overhead with zero fog seam between center and surround!
            draw_overlay_for_rect(p, scene_rect, tf, pm.width(), pm.height(), is_pv)
        finally:
            Zoom.painting_player_view = prev_pv
            Zoom.dm_nav = prev_dm_nav
            Zoom.tv_nav = prev_tv_nav
            Zoom.baking_surround = prev_bs
            p.end()
        return pm

    def _bump_settle_timers(self):
        """Restart active settle timers after a capture so a busy frame never causes back-to-back recaptures."""
        if hasattr(self, "_nav_settle_timer") and self._nav_settle_timer.isActive():
            self._nav_settle_timer.start()
        if hasattr(self, "_mirror_settle_timer") and self._mirror_settle_timer.isActive():
            self._mirror_settle_timer.start()
        main_win = getattr(self, "main", None)
        if main_win is not None:
            dm_v = getattr(main_win, "view", None)
            if dm_v is not None and dm_v is not self and hasattr(dm_v, "_nav_settle_timer") and dm_v._nav_settle_timer.isActive():
                dm_v._nav_settle_timer.start()
            pw = getattr(main_win, "player_win", None)
            if pw is not None:
                pv = getattr(pw, "view", None)
                if pv is not None and pv is not self and hasattr(pv, "_mirror_settle_timer") and pv._mirror_settle_timer.isActive():
                    pv._mirror_settle_timer.start()

    def _refresh_surround_buffer(self):
        """Bake a 3x3-screen (1 full screen margin on all 4 sides) low-res surround buffer (~4 MB RAM)."""
        if self._capturing_proxy:
            return
        vp = self.viewport()
        vw, vh = vp.width(), vp.height()
        if vw <= 0 or vh <= 0:
            return
        cur_z = self.transform().m11()
        vr = self.mapToScene(vp.rect()).boundingRect()
        if vr.width() <= 1e-3 or vr.height() <= 1e-3:
            return
        # 1.0x full viewport margin on EVERY side -> 3.0x width x 3.0x height surrounding canvas!
        expanded_vr = vr.adjusted(-vr.width(), -vr.height(), vr.width(), vr.height())
        is_pv = bool(vp.property("player_view"))
        max_side = 1080.0 if is_pv else 1280.0
        s_scale = min(0.35, max_side / max(1.0, float(max(vw * 3, vh * 3))))
        sw = max(96, int(round(vw * 3.0 * s_scale)))
        sh = max(96, int(round(vh * 3.0 * s_scale)))

        self._capturing_proxy = True
        try:
            pm = MapView._render_scene_region(self, expanded_vr, sw, sh, cur_z, low_res=True)
        finally:
            self._capturing_proxy = False
        self._surround_pm = pm
        self._surround_rect = expanded_vr
        self._surround_z = cur_z
        self._surround_vis_sig = (Vision.version, Vision.night, Vision.fog_on, Vision.show_on_dm)
        self._surround_dirty = False
        MapView._bump_settle_timers(self)

    def _refresh_nav_proxy(self):
        """Render the crisp high-res viewport center snapshot (composited over the 3x3 low-res surround buffer)."""
        if self._capturing_proxy:
            return
        vp = self.viewport()
        vw, vh = vp.width(), vp.height()
        if vw <= 0 or vh <= 0:
            return
        cur_z = self.transform().m11()
        vr = self.mapToScene(vp.rect()).boundingRect()
        if vr.width() <= 1e-3 or vr.height() <= 1e-3:
            return
        is_pv = bool(vp.property("player_view"))
        max_side = 1152.0 if is_pv else 1280.0
        base_scale = 0.75 if is_pv else 0.84
        scale_p = min(base_scale, max_side / max(1.0, float(max(vw, vh))))
        pw = max(64, int(round(vw * scale_p)))
        ph = max(64, int(round(vh * scale_p)))

        self._capturing_proxy = True
        try:
            pm = MapView._render_scene_region(self, vr, pw, ph, cur_z, low_res=False)
        finally:
            self._capturing_proxy = False
        self._proxy_pm = pm
        self._proxy_rect = vr
        self._proxy_z = cur_z
        MapView._bump_settle_timers(self)

    def _begin_dm_fast_nav(self, capture_proxy: bool = False):
        if hasattr(self, "_surround_idle_timer"):
            try:
                self._surround_idle_timer.stop()
            except RuntimeError:
                pass
        if not self._is_navigating:
            self._is_navigating = True
            Zoom.dm_nav = True
            self.setRenderHint(QPainter.Antialiasing, False)
            self.setRenderHint(QPainter.SmoothPixmapTransform, False)
        if capture_proxy and not self._proxy_active:
            self._proxy_active = True
            self._proxy_pm = None
            self._proxy_rect = None
            self.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)
        self._nav_settle_timer.start()

    def _on_dm_nav_settled(self):
        self._is_navigating = False
        Zoom.dm_nav = False
        if self._proxy_active:
            self._proxy_active = False
            self._proxy_pm = None
            self._proxy_rect = None
            self.setViewportUpdateMode(QGraphicsView.SmartViewportUpdate)
        self.setRenderHint(QPainter.Antialiasing, True)
        self.setRenderHint(QPainter.SmoothPixmapTransform, True)
        if getattr(self.main, "ready", False):
            self.main.refresh_token_geometry()
            if getattr(self.main, "mirror", False) and getattr(self.main, "player_win", None) is not None:
                self.main.sync_player_view(fast=False)
            if hasattr(self.main, "schedule_detail"):
                self.main.schedule_detail()
        self.viewport().update()
        # Quietly recenter/refresh the 3x3 low-res surround buffer after crisp detail snaps back!
        if hasattr(self, "_surround_idle_timer"):
            try:
                self._surround_idle_timer.start(180)
            except RuntimeError:
                pass

    def _paint_nav_proxy(self) -> bool:
        if not (self._proxy_active and not self._capturing_proxy):
            return False
        vp = self.viewport()
        vw, vh = vp.width(), vp.height()
        if vw <= 0 or vh <= 0:
            return False
        cur_z = self.transform().m11()
        vr = self.mapToScene(vp.rect()).boundingRect()
        is_pv = bool(vp.property("player_view"))

        vis_sig = (Vision.version, Vision.night, Vision.fog_on, Vision.show_on_dm)
        # 1. Ensure the 3x3 low-res surround buffer covers the viewport with >= 10% safety margin on all 4 sides
        #    so panning/zooming out NEVER hits a blank edge!
        need_surround = (
            self._surround_pm is None
            or self._surround_pm.isNull()
            or self._surround_rect is None
            or self._surround_dirty
            or getattr(self, "_surround_vis_sig", None) != vis_sig
        )
        if not need_surround:
            s_ratio = cur_z / max(1e-9, self._surround_z)
            safe_inner = self._surround_rect.adjusted(
                vr.width() * 0.10, vr.height() * 0.10,
                -vr.width() * 0.10, -vr.height() * 0.10,
            )
            if s_ratio > 2.35 or s_ratio < 0.42 or not safe_inner.contains(vr):
                need_surround = True
        if need_surround:
            MapView._refresh_surround_buffer(self)
            # Refresh the crisp center whenever we recenter the surround buffer too
            MapView._refresh_nav_proxy(self)

        # 2. Ensure the crisp center snapshot stays sharp across >2x zoom steps
        need_center = (self._proxy_pm is None or self._proxy_pm.isNull() or self._proxy_rect is None)
        if not need_center:
            c_ratio = cur_z / max(1e-9, self._proxy_z)
            z_hi = 2.35 if is_pv else 2.15
            z_lo = 0.42 if is_pv else 0.46
            if c_ratio > z_hi or c_ratio < z_lo:
                need_center = True
        if need_center:
            MapView._refresh_nav_proxy(self)

        has_sur = (self._surround_pm is not None and not self._surround_pm.isNull() and self._surround_rect is not None)
        has_ctr = (self._proxy_pm is not None and not self._proxy_pm.isNull() and self._proxy_rect is not None)
        if not has_sur and not has_ctr:
            return False

        vp_tf = self.viewportTransform()
        vrect = vp.rect()
        vrect_f = QRectF(vrect)
        p = QPainter(vp)

        # Fallback background only if extreme jump momentarily exceeded the 3x3 surround rect
        if not has_sur or not self._surround_rect.contains(vr):
            p.fillRect(vrect, QColor("#1e2127") if self.dark else QColor("#f5f0e6"))

        dst_c = vp_tf.mapRect(self._proxy_rect) if has_ctr else QRectF()
        ctr_vis = has_ctr and dst_c.intersects(vrect_f)

        # Layer 1: Low-res 3x3 surround buffer (unclipped fast-path blit — skipped entirely if crisp center covers screen!)
        ctr_covers_all = ctr_vis and dst_c.contains(vrect_f)
        if has_sur and not ctr_covers_all:
            dst_s = vp_tf.mapRect(self._surround_rect)
            vis_dst_s = dst_s.intersected(vrect_f)
            if not vis_dst_s.isEmpty() and dst_s.width() > 1e-3 and dst_s.height() > 1e-3:
                sw_px = float(self._surround_pm.width())
                sh_px = float(self._surround_pm.height())
                u0 = (vis_dst_s.left() - dst_s.left()) / dst_s.width() * sw_px
                v0 = (vis_dst_s.top() - dst_s.top()) / dst_s.height() * sh_px
                u1 = (vis_dst_s.right() - dst_s.left()) / dst_s.width() * sw_px
                v1 = (vis_dst_s.bottom() - dst_s.top()) / dst_s.height() * sh_px
                src_s = QRectF(u0, v0, max(1.0, u1 - u0), max(1.0, v1 - v0))
                p.setRenderHint(QPainter.SmoothPixmapTransform, False)
                p.drawPixmap(vis_dst_s, self._surround_pm, src_s)

        # Layer 2: Crisp high-res viewport center on top (clipped to visible on-screen sub-rect!)
        if ctr_vis:
            vis_dst_c = dst_c.intersected(vrect_f)
            if not vis_dst_c.isEmpty() and dst_c.width() > 1e-3 and dst_c.height() > 1e-3:
                cw_px = float(self._proxy_pm.width())
                ch_px = float(self._proxy_pm.height())
                cu0 = (vis_dst_c.left() - dst_c.left()) / dst_c.width() * cw_px
                cv0 = (vis_dst_c.top() - dst_c.top()) / dst_c.height() * ch_px
                cu1 = (vis_dst_c.right() - dst_c.left()) / dst_c.width() * cw_px
                cv1 = (vis_dst_c.bottom() - dst_c.top()) / dst_c.height() * ch_px
                src_c = QRectF(cu0, cv0, max(1.0, cu1 - cu0), max(1.0, cv1 - cv0))
                p.setRenderHint(QPainter.SmoothPixmapTransform, False)
                p.drawPixmap(vis_dst_c, self._proxy_pm, src_c)

        # Layer 3: Ultra-light live transient overlays only (Chalk/Ruler/Pings & macro town names < 0.014;
        #          Fog/Night are already baked seamlessly into Layers 1 & 2, and full GM callouts snap back on settle!)
        if Chalk.strokes or Ruler.active or Template.active or (not is_pv and cur_z < 0.014):
            p.save()
            p.setTransform(vp_tf)
            draw_chalk(self, p)
            draw_ruler_and_template(self, p)
            draw_pings(self, p)
            if not is_pv and cur_z < 0.014:
                self._draw_macro_world_overlay(p)
            p.restore()
        p.end()
        return True

    def paintEvent(self, event):
        prev_pv = Zoom.painting_player_view
        Zoom.painting_player_view = False
        try:
            if self._paint_nav_proxy():
                return
            RoadItem.begin_view_paint(self)
            super().paintEvent(event)
        finally:
            Zoom.painting_player_view = prev_pv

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
        self._begin_dm_fast_nav(capture_proxy=True)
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

        on_tv = Zoom.painting_player_view or bool(self.viewport().property("player_view"))
        # Hide macro Starting Town pin once zoomed into street-level view where the 12 individual Starting Locations shine
        start_name = "" if (on_tv or scale >= 0.045) else str(getattr(w, "starting_town_name", "") or "")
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
        if not (towns_src or counties):
            return

        painter.save()
        painter.resetTransform()
        vp = self.viewport()
        dev = painter.device()
        if dev is not None and vp.width() > 0 and vp.height() > 0 and (dev.width() != vp.width() or dev.height() != vp.height()):
            painter.scale(dev.width() / float(vp.width()), dev.height() / float(vp.height()))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        vp_rect = vp.rect().adjusted(-140, -50, 140, 50)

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
        RoadItem.begin_view_paint(self)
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
        MapView._draw_grid_lines(self, p, rect, self.transform().m11())

    def _draw_grid_lines(self, p, rect, cur_z):
        g = LEVELS[level_for_zoom(cur_z)][1] * UNITS_PER_FT
        step = g * cur_z
        if not self.show_grid or Snap.grid_type == "none" or step < 4:
            return
        minor = QColor(255, 255, 255, 26) if self.dark else QColor(90, 70, 40, 50)
        major = QColor(255, 255, 255, 72) if self.dark else QColor(90, 70, 40, 120)
        l, t, r, b = rect.left(), rect.top(), rect.right(), rect.bottom()

        if Snap.grid_type == "square":
            # Axis-aligned straight grid lines render ~4x faster and crisper with AA disabled!
            was_aa = bool(p.renderHints() & QPainter.Antialiasing)
            if was_aa:
                p.setRenderHint(QPainter.Antialiasing, False)
            minor_lines, major_lines = [], []
            draw_minor = (step >= 10)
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
        self._draw_starting_zone_overlay(p)

    def _draw_starting_zone_overlay(self, painter: QPainter) -> None:
        """GM-only screen-space numbered beacons & collision-free callout banners for all 12 Starting Town locations."""
        if Zoom.painting_player_view or bool(self.viewport().property("player_view")):
            return
        scale = self.transform().m11()
        if scale < 0.015:
            return
        sc = self.scene()
        if sc is None:
            return
        candidates = BuildingItem._START_ZONE_ITEMS
        if not candidates:
            return
        vp_rect = self.viewport().rect()
        vr = self.mapToScene(vp_rect.adjusted(-160, -120, 160, 120)).boundingRect()

        sz_buildings = []
        active_flr = Floors.active
        for it in list(candidates):
            try:
                if it.scene() is not sc or not it.start_zone_job:
                    continue
                if (getattr(it, "floor", "1F") or "1F") != active_flr:
                    continue
                sbr = it.sceneBoundingRect()
            except RuntimeError:
                BuildingItem._START_ZONE_ITEMS.discard(it)
                continue
            if not vr.intersects(sbr):
                continue
            sp = self.mapFromScene(sbr.center())
            sz_buildings.append((float(sp.y()), float(sp.x()), it))
        if not sz_buildings:
            return
        sz_buildings.sort(key=lambda t: (t[0], t[1]))

        painter.save()
        painter.resetTransform()
        vp_w, vp_h = self.viewport().width(), self.viewport().height()
        dev = painter.device()
        if dev is not None and vp_w > 0 and vp_h > 0 and (dev.width() != vp_w or dev.height() != vp_h):
            painter.scale(dev.width() / float(vp_w), dev.height() / float(vp_h))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        num_font = getattr(self, "_sz_num_font", None)
        if num_font is None:
            num_font = QFont("Sans Serif", 8, QFont.Weight.Bold)
            lbl_font = QFont("Sans Serif", 9, QFont.Weight.Bold)
            self._sz_num_font = num_font
            self._sz_lbl_font = lbl_font
            self._sz_fm_lbl = QFontMetrics(lbl_font)
        lbl_font = self._sz_lbl_font
        fm_lbl = self._sz_fm_lbl
        placed_rects = []
        # Reserve beacon circles first so callout pills never cover ANY building's numbered beacon!
        beacon_rects = [QRectF(cx - 16.0, cy - 16.0, 32.0, 32.0) for cy, cx, _ in sz_buildings]
        is_nav = bool(getattr(self, "_is_navigating", False))

        # Generous candidate callout offsets around each building beacon (zero pill/beacon overlap!)
        offsets = [
            (0, -32), (0, 32), (0, -56), (0, 56),
            (72, -26), (-72, -26), (72, 28), (-72, 28),
            (110, 0), (-110, 0), (96, -46), (-96, -46),
            (96, 46), (-96, 46), (0, -82), (0, 82),
            (130, -28), (-130, -28), (130, 28), (-130, 28),
            (0, -108), (0, 108),
        ]

        for idx_i, (cy, cx, b) in enumerate(sz_buildings, 1):
            sz_col = QColor(getattr(b, "start_zone_color", "") or "#facc15")
            raw_job = str(b.start_zone_job)
            # Extract leading number if formatted as "1 · IT", else use ordinal index
            if "·" in raw_job and raw_job.split("·", 1)[0].strip().isdigit():
                num_str = raw_job.split("·", 1)[0].strip()
                job_clean = raw_job.split("·", 1)[1].strip()
            else:
                num_str = str(idx_i)
                job_clean = raw_job
            fac = str(b.label or b.kind or "").strip()
            pill_txt = f"★ {num_str}. {job_clean} ({fac})" if (fac and fac.lower() not in job_clean.lower()) else f"★ {num_str}. {job_clean}"

            # 1. Always draw the glowing numbered beacon badge right over the building center
            glow = QColor(sz_col)
            glow.setAlpha(90)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(glow)
            painter.drawEllipse(QPointF(cx, cy), 14.5, 14.5)

            painter.setBrush(sz_col)
            painter.setPen(QPen(QColor("#fef08a"), 2.0))
            painter.drawEllipse(QPointF(cx, cy), 9.5, 9.5)
            painter.setFont(num_font)
            painter.setPen(QColor("#0b1120"))
            painter.drawText(QRectF(cx - 10.0, cy - 10.0, 20.0, 20.0), Qt.AlignmentFlag.AlignCenter, num_str)

            # 2. Collision-free labeled callout pill + leader line (skipped only during active drag for 60 FPS)
            if is_nav or scale < 0.024:
                continue
            painter.setFont(lbl_font)
            tw = fm_lbl.horizontalAdvance(pill_txt) + 14.0
            th = fm_lbl.height() + 6.0
            chosen = None
            for ox, oy in offsets:
                px = cx + ox - tw * 0.5
                py = cy + oy - th * 0.5
                # Keep inside visible viewport
                px = max(6.0, min(float(vp_rect.width()) - tw - 6.0, px))
                py = max(6.0, min(float(vp_rect.height()) - th - 6.0, py))
                cand = QRectF(px, py, tw, th)
                if any(cand.intersects(r.adjusted(-4.0, -3.0, 4.0, 3.0)) for r in placed_rects):
                    continue
                if any(cand.intersects(br) for br in beacon_rects):
                    continue
                chosen = cand
                break
            if chosen is None:
                # Fallback stacked neatly above/below away from placed rects
                px = max(6.0, min(float(vp_rect.width()) - tw - 6.0, cx - tw * 0.5))
                py = max(6.0, cy + 36.0 + (idx_i % 4) * (th + 4.0))
                chosen = QRectF(px, py, tw, th)
            placed_rects.append(chosen)

            # Sleek leader line connecting pill edge back to beacon
            l_pen = QPen(sz_col, 1.6)
            painter.setPen(l_pen)
            painter.drawLine(QPointF(cx, cy), chosen.center())

            # Re-draw beacon on top of leader line
            painter.setBrush(sz_col)
            painter.setPen(QPen(QColor("#fef08a"), 2.0))
            painter.drawEllipse(QPointF(cx, cy), 9.5, 9.5)
            painter.setFont(num_font)
            painter.setPen(QColor("#0b1120"))
            painter.drawText(QRectF(cx - 10.0, cy - 10.0, 20.0, 20.0), Qt.AlignmentFlag.AlignCenter, num_str)

            # High-contrast dark frosted callout pill with job-color border
            painter.setBrush(QColor(11, 17, 32, 238))
            painter.setPen(QPen(sz_col, 1.8))
            painter.drawRoundedRect(chosen, 6.0, 6.0)
            painter.setFont(lbl_font)
            painter.setPen(QColor("#fef9c3"))
            painter.drawText(chosen, Qt.AlignmentFlag.AlignCenter, pill_txt)

        painter.restore()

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
        if hasattr(self.main, "_position_welcome_card"):
            self.main._position_welcome_card()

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
        # XP-Pen Artist 13.3 Pro Red Dial default Brush Size keys ([ / ])
        if e.key() in (Qt.Key_BracketLeft, Qt.Key_BracketRight):
            step = -1 if e.key() == Qt.Key_BracketLeft else 1
            self._adjust_active_brush_size(step)
            e.accept()
            return
        super().keyPressEvent(e)

    def _adjust_active_brush_size(self, step: int):
        """Adjust active Pen, Chalk, or Terrain brush size (XP-Pen Artist 13.3 Pro Red Dial [ / ] support)."""
        t = self.tool
        if t == "chalk":
            Chalk.width = max(1, min(40, int(Chalk.width) + step))
            if hasattr(self.main, "chalk_w"):
                self.main.chalk_w.setValue(Chalk.width)
            self.main.statusBar().showMessage(f"Chalk width: {Chalk.width} px")
        elif t in ("terrain", "reveal"):
            nv = max(1, min(30, int(self.terrain_brush) + step))
            self.terrain_brush = nv
            if hasattr(self.main, "terrain_w"):
                self.main.terrain_w.setValue(nv)
            self.main.statusBar().showMessage(f"Terrain brush: {nv} sq")
        else:
            nv = max(1, min(40, int(self.pen_width) + step))
            self.pen_width = nv
            if hasattr(self.main, "pen_w"):
                self.main.pen_w.setValue(nv)
            self.main.statusBar().showMessage(f"Pen width: {nv} px")

    def viewportEvent(self, e):
        """Handle native QTabletEvent from XP-Pen Artist 13.3 Pro / pen displays (pressure + auto-eraser + low jitter)."""
        et = e.type()
        if et in (QEvent.TabletPress, QEvent.TabletMove, QEvent.TabletRelease) and TABLET_CFG.get("enabled", True):
            self._stylus_in_use = True
            if self._handle_tablet_event(e):
                return True
        return super().viewportEvent(e)

    def _handle_tablet_event(self, e) -> bool:
        et = e.type()
        pos_f = e.position()
        pos = pos_f.toPoint()
        sp = self.mapToScene(pos)
        raw_p = max(0.0, min(1.0, float(e.pressure())))
        is_eraser_tip = (e.pointerType() == QPointingDevice.PointerType.Eraser)
        auto_erase = bool(TABLET_CFG.get("auto_eraser", True))

        # Automatic Pen <-> Eraser switching for XP-Pen stylus barrel toggle / eraser tip
        if auto_erase and is_eraser_tip and et == QEvent.TabletPress and self.tool != "eraser":
            self._tablet_pre_eraser_tool = self.tool
            self.main.set_tool("eraser")
        elif (
            auto_erase
            and not is_eraser_tip
            and self._tablet_pre_eraser_tool is not None
            and et in (QEvent.TabletPress, QEvent.TabletMove)
            and not self._tablet_drawing
        ):
            prev_t = self._tablet_pre_eraser_tool
            self._tablet_pre_eraser_tool = None
            self.main.set_tool(prev_t)

        # Let stylus barrel buttons (Right / Middle pan & context menus) and non-pressure tools fall through
        # cleanly to Qt's mouse pipeline with anti-jitter tap stabilization!
        btns = e.buttons()
        if et == QEvent.TabletPress:
            self._stylus_press_vp = pos
            if (btns & (Qt.RightButton | Qt.MiddleButton)) or self._space:
                return False
            if self._calibrating_underlay is not None:
                return False
            if self.tool == "pen" and TABLET_CFG.get("pressure_enabled", True):
                self._tablet_drawing = True
                self._tablet_last_pressure = max(0.05, raw_p)
                pm = pressure_width_multiplier(self._tablet_last_pressure)
                self._cur = StrokeItem(
                    [sp, QPointF(sp.x() + 0.01, sp.y())],
                    self.pen_color,
                    self.pen_width * Snap.step / CELL,
                    pressures=[pm, pm],
                )
                self._last = sp
                self.scene().addItem(self._cur)
                e.accept()
                return True
            if self.tool == "chalk" and Chalk.mode == "Pen" and TABLET_CFG.get("pressure_enabled", True):
                self._tablet_drawing = True
                self._tablet_last_pressure = max(0.05, raw_p)
                pm = pressure_width_multiplier(self._tablet_last_pressure)
                chalk_begin(sp, self.transform().m11(), pressure=pm)
                self.main.refresh_views()
                e.accept()
                return True
            return False

        if et == QEvent.TabletMove:
            self._hover_scene_pt = sp
            if not self._tablet_drawing:
                return False
            # Exponential smoothing prevents 8,192-level jitter from creating spiky strokes
            sm_p = 0.65 * raw_p + 0.35 * self._tablet_last_pressure
            self._tablet_last_pressure = sm_p
            pm = pressure_width_multiplier(sm_p)
            if self.tool == "pen" and self._cur is not None:
                if (sp - self._last).manhattanLength() * self.transform().m11() >= 1.5:
                    self._cur.add_point(sp, pressure=pm)
                    self._last = sp
            elif self.tool == "chalk":
                chalk_move(sp, self.transform().m11(), pressure=pm)
                self.main.refresh_views()
            self.show_status(sp)
            e.accept()
            return True

        if et == QEvent.TabletRelease:
            self._stylus_press_vp = None
            if self._tablet_drawing:
                self._tablet_drawing = False
                if self.tool == "pen" and self._cur is not None:
                    item = self._cur
                    self._cur = None
                    self.scene().removeItem(item)
                    if hasattr(item, "floor"):
                        item.floor = Floors.active
                    self.undo.push(AddCommand(self.scene(), [item], "Draw (Stylus)"))
                elif self.tool == "chalk":
                    chalk_end()
                e.accept()
                return True
            if auto_erase and is_eraser_tip and self._tablet_pre_eraser_tool is not None:
                prev_t = self._tablet_pre_eraser_tool
                self._tablet_pre_eraser_tool = None
                QTimer.singleShot(0, lambda pt=prev_t: self.main.set_tool(pt))
            return False

        return False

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
        if getattr(self, "_suppress_ctx_menu", False):
            self._suppress_ctx_menu = False
            e.accept()
            return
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
            self._pan_origin = pos
            self._pan_moved = False
            self._suppress_ctx_menu = False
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
            deadzone = int(TABLET_CFG.get("jitter_deadzone_px", 6)) if self._stylus_in_use else 3
            if not self._pan_moved and self._pan_origin is not None:
                if (pos - self._pan_origin).manhattanLength() <= deadzone:
                    return
                self._pan_moved = True
                if self._pan_btn == Qt.RightButton:
                    self._suppress_ctx_menu = True
                self._pan = pos
                return
            d = pos - self._pan
            if d.x() != 0 or d.y() != 0:
                self._pan = pos
                self._begin_dm_fast_nav(capture_proxy=True)
                h, v = self.horizontalScrollBar(), self.verticalScrollBar()
                self._suppress_view_notify = True
                try:
                    h.setValue(h.value() - d.x())
                    v.setValue(v.value() - d.y())
                finally:
                    self._suppress_view_notify = False
                self.main.on_dm_view_changed()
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
            # Stylus anti-jitter tap stabilizer: prevent tiny 1-6px pen hand tremor from nudging tokens on tap!
            if (
                t == "select"
                and (e.buttons() & Qt.LeftButton)
                and self._stylus_in_use
                and self._stylus_press_vp is not None
            ):
                dz = int(TABLET_CFG.get("jitter_deadzone_px", 6))
                if (pos - self._stylus_press_vp).manhattanLength() <= dz:
                    return
                self._stylus_press_vp = None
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
                if self._pan_moved and self._pan_btn == Qt.RightButton:
                    self._suppress_ctx_menu = True
                self._pan = None
                self._pan_origin = None
                self._pan_moved = False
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
            was_dragging = bool(Snap.dragging)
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
            if was_dragging:
                # Snap fog-of-war back from fast drag resolution to crisp settled AA immediately on drop
                self.main.refresh_views()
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
        self.viewport().setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.viewport().setAttribute(Qt.WA_TabletTracking, True)
        self.viewport().setAutoFillBackground(False)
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
        self._last_synced_rect = None
        self.setInteractive(False)
        self.setTransformationAnchor(QGraphicsView.NoAnchor)
        self.setResizeAnchor(QGraphicsView.AnchorViewCenter)
        self.player_tool = "pan"  # "pan", "ruler", "ping"
        self._pan = None
        self._draw = False
        self._measuring = False
        self._is_navigating = False
        self._proxy_pm = None
        self._proxy_rect = None
        self._proxy_z = 0.0
        self._proxy_active = False
        self._capturing_proxy = False
        self._surround_pm = None
        self._surround_rect = None
        self._surround_z = 0.0
        self._surround_vis_sig = None
        self._surround_dirty = True
        self._surround_idle_timer = QTimer(self)
        self._surround_idle_timer.setSingleShot(True)
        self._surround_idle_timer.setInterval(210)
        self._surround_idle_timer.timeout.connect(self._on_surround_idle_bake)
        self._hold_pos = None
        self._hold_scene_pt = None

        # Debounce heavy sync/detail/antialias restore after panning or zooming so 60 FPS stays silky smooth
        self._nav_settle_timer = QTimer(self)
        self._nav_settle_timer.setSingleShot(True)
        self._nav_settle_timer.setInterval(135)
        self._nav_settle_timer.timeout.connect(self._on_nav_settled)

        # Dedicated settle timer for GM mirror-follow bursts (restores full AA/fog without breaking Mirror mode)
        self._mirror_settle_timer = QTimer(self)
        self._mirror_settle_timer.setSingleShot(True)
        self._mirror_settle_timer.setInterval(155)
        self._mirror_settle_timer.timeout.connect(self._on_mirror_nav_settled)

        # Debounce resize sync so window resizing stays smooth
        self._resize_sync_timer = QTimer(self)
        self._resize_sync_timer.setSingleShot(True)
        self._resize_sync_timer.setInterval(50)
        self._resize_sync_timer.timeout.connect(self._on_resize_settled)

        # Press-and-hold timer for quick Map Pings even in Pan mode
        self._ping_hold_timer = QTimer(self)
        self._ping_hold_timer.setSingleShot(True)
        self._ping_hold_timer.setInterval(300)
        self._ping_hold_timer.timeout.connect(self._trigger_hold_ping)

    def _on_resize_settled(self):
        if getattr(self.main, "ready", False):
            self.main.sync_player_view(fast=False)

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
        if hasattr(self, "_surround_idle_timer"):
            try:
                self._surround_idle_timer.stop()
            except RuntimeError:
                pass
        # Immediately unlock Follow-GM mode ONCE without mutating PlayerFrame or triggering GM repaints mid-drag!
        if getattr(self.main, "mirror", False) and hasattr(self.main, "detach_mirror_for_player_nav"):
            self.main.detach_mirror_for_player_nav()
        if not self._is_navigating:
            self._is_navigating = True
            Zoom.tv_nav = True
            self.setRenderHint(QPainter.Antialiasing, False)
            self.setRenderHint(QPainter.SmoothPixmapTransform, False)
        if not self._proxy_active:
            self._proxy_active = True
            self._proxy_pm = None
            self._proxy_rect = None
            self.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)
        self._nav_settle_timer.start(120)

    def _begin_mirror_fast_nav(self):
        try:
            self._nav_settle_timer.stop()
            if hasattr(self, "_surround_idle_timer"):
                self._surround_idle_timer.stop()
        except RuntimeError:
            return
        if not self._is_navigating:
            self._is_navigating = True
            Zoom.tv_nav = True
            self.setRenderHint(QPainter.Antialiasing, False)
            self.setRenderHint(QPainter.SmoothPixmapTransform, False)
        if not self._proxy_active:
            self._proxy_active = True
            self._proxy_pm = None
            self._proxy_rect = None
            self.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)
        self._mirror_settle_timer.start()

    def _end_nav_mode(self):
        """Cleanly exit fast-nav motion-proxy mode and restore full AA + SmartViewportUpdate."""
        was_nav = self._is_navigating or self._proxy_active
        self._is_navigating = False
        Zoom.tv_nav = False
        if self._proxy_active:
            self._proxy_active = False
            self._proxy_pm = None
            self._proxy_rect = None
            self.setViewportUpdateMode(QGraphicsView.SmartViewportUpdate)
        if was_nav:
            self.setRenderHint(QPainter.Antialiasing, True)
            self.setRenderHint(QPainter.SmoothPixmapTransform, True)
            if hasattr(self, "_surround_idle_timer"):
                try:
                    self._surround_idle_timer.start(210)
                except RuntimeError:
                    pass
        return was_nav

    def _on_scene_mutated_invalidate(self, _idx=0):
        self.invalidate_surround_buffer(rebake=True)
        pw = getattr(self.main, "player_win", None)
        if pw is not None and hasattr(pw, "view") and hasattr(pw.view, "invalidate_surround_buffer"):
            pw.view.invalidate_surround_buffer(rebake=True)

    def invalidate_surround_buffer(self, rebake: bool = True):
        MapView.invalidate_surround_buffer(self, rebake=rebake)

    def _on_surround_idle_bake(self):
        MapView._on_surround_idle_bake(self)

    def _refresh_surround_buffer(self):
        MapView._refresh_surround_buffer(self)

    def _on_mirror_nav_settled(self):
        if self._end_nav_mode():
            Zoom.tv = self.transform().m11()
            self.main.refresh_token_geometry()
            if getattr(self.main, "mirror", False):
                self.main.sync_player_view(fast=False)
            self.viewport().update()

    def _emit_navigated(self):
        Zoom.tv = self.transform().m11()
        self.main.player_navigated()

    def _on_nav_settled(self):
        self._end_nav_mode()
        self._last_synced_rect = None
        Zoom.tv = self.transform().m11()
        self.main.refresh_token_geometry()
        self.main.player_navigated()
        self.viewport().update()

    def _refresh_nav_proxy(self):
        MapView._refresh_nav_proxy(self)

    def paintEvent(self, event):
        prev_pv = Zoom.painting_player_view
        Zoom.painting_player_view = True
        try:
            if MapView._paint_nav_proxy(self):
                return
            RoadItem.begin_view_paint(self)
            super().paintEvent(event)
        finally:
            Zoom.painting_player_view = prev_pv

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
        s = max(ZOOM_MIN, min(ZOOM_MAX, min(vp.width() / rect.width(), vp.height() / rect.height())))
        was_nav = False
        if fast:
            last = self._last_synced_rect
            if last is not None:
                c0, c1 = last.center(), rect.center()
                if (abs(c0.x() - c1.x()) * s < 0.35 and abs(c0.y() - c1.y()) * s < 0.35
                        and abs(last.width() - rect.width()) < 1e-4 * max(1.0, rect.width())):
                    return
            self._begin_mirror_fast_nav()
        else:
            # Immediately exit mirror-nav proxy mode on settled sync so we never double-settle 5 ms later!
            self._mirror_settle_timer.stop()
            was_nav = self._end_nav_mode()

        self._last_synced_rect = QRectF(rect)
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
        if not fast:
            if old_z <= 0.0 or abs(new_z - old_z) / max(old_z, 1e-6) > 0.03:
                self.main.refresh_token_geometry()
            if was_nav:
                self.viewport().update()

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
            if self._is_navigating:
                self._nav_settle_timer.start(45)

    def leaveEvent(self, e):
        self._ping_hold_timer.stop()
        if Pointer.tv is not None:
            Pointer.tv = None
            self.viewport().update()
        super().leaveEvent(e)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._last_synced_rect = None
        if hasattr(self, "_resize_sync_timer"):
            self._resize_sync_timer.start()
        else:
            self.main.sync_player_view()

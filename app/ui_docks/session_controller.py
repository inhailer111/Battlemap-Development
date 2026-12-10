import math
import random
import threading
import time
from PySide6.QtCore import Qt, QPointF, QRectF, QLineF, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox
from core.config import (
    UNITS_PER_FT, CELL, LEVELS, JUMP_PX, Floors, Zoom, Tokens,
    level_for_zoom, fmt_len, auto_initials, worldgen,
)
from map_canvas.canvas_items import (
    TokenItem, RoadItem, FenceItem, DoorWallItem, BuildingItem,
    TerrainItem, PropItem, PlayerFrame,
)
from map_canvas.vision import (
    Vision, vision_range_ft, reset_explored, update_vision,
)
from map_canvas.world_assets import (
    DETAIL_ZOOM, ENEMY_LOOK, Atlas, _PROP_FT_SOURCE, _QPATHS,
)
from map_canvas.overlays import add_ping, has_active_pings, GenerateInteriorCommand
from ui_docks.player_window import PlayerWindow
from ui_docks.dialogs import GenerateDialog, DungeonDialog


class SessionControllerMixin:
    """Vision updates, building interiors, player TV screen sync, and world/dungeon generation."""

    def setup_vision(self):
        self.vision_timer = QTimer(self)
        self.vision_timer.setSingleShot(True)
        self.vision_timer.setInterval(40)
        self.vision_timer.timeout.connect(self.run_vision)
        self.detail_timer = QTimer(self)
        self.detail_timer.setSingleShot(True)
        self.detail_timer.setInterval(120)
        self.detail_timer.timeout.connect(self.run_detail)
        self.ping_timer = QTimer(self)
        self.ping_timer.setInterval(33)
        self.ping_timer.timeout.connect(self._tick_pings)
        # Coalesce rapid GM pan/zoom events to ~60 FPS on the Player Screen so diagonal drags never double-paint
        self._mirror_sync_timer = QTimer(self)
        self._mirror_sync_timer.setSingleShot(True)
        self._mirror_sync_timer.setInterval(16)
        self._mirror_sync_timer.timeout.connect(lambda: self.sync_player_view(fast=True))

        # Background chunk planner (Method 2) + deferred vision flag (Method 3)
        self._chunk_lock = threading.Lock()
        self._chunk_cv = threading.Condition(self._chunk_lock)
        self._chunk_gen = 0
        self._chunk_world = None
        self._chunk_queue = []        # ordered [(cx, cy)] prioritized center-outward
        self._chunk_active_key = None # currently planning key on worker thread
        self._chunk_ready = {}        # {(cx, cy): specs} ready for instant main-thread instantiate()
        self._town_stream_keys = []   # remaining full-town chunks streaming outward from center
        self._town_stream_name = ""
        self._town_stream_total = 0
        self._town_stream_done = 0
        self._streamed_town_uids = set()
        self._last_stream_status_t = 0.0
        self._vision_dirty_from_stream = False
        self._chunk_worker = threading.Thread(
            target=self._chunk_worker_loop, name="InfinityGrid-ChunkPlanner", daemon=True
        )
        self._chunk_worker.start()

        self.scene.changed.connect(self.schedule_vision)
        self.scene.selectionChanged.connect(self.on_selection_changed)
        self.ready = True
        self.on_selection_changed()
        self.schedule_vision()

    def _reset_chunk_streamer(self):
        """Invalidate any in-flight or prefetched chunks when switching/resetting worlds."""
        if not hasattr(self, "_chunk_lock"):
            return
        with self._chunk_lock:
            self._chunk_gen += 1
            self._chunk_world = None
            self._chunk_queue.clear()
            self._chunk_ready.clear()
            self._chunk_active_key = None
        self._town_stream_keys = []
        self._town_stream_name = ""
        self._town_stream_total = 0
        self._town_stream_done = 0
        self._streamed_town_uids = set()
        self._vision_dirty_from_stream = False

    def _chunk_worker_loop(self):
        """Dedicated background thread that runs pure-Python worldgen.plan_chunk() off the GUI thread."""
        while True:
            with self._chunk_cv:
                while not self._chunk_queue or self._chunk_world is None:
                    self._chunk_cv.wait()
                key = self._chunk_queue.pop(0)
                gen = self._chunk_gen
                w = self._chunk_world
                if key in self._chunk_ready:
                    continue
                self._chunk_active_key = key

            specs = None
            try:
                specs = w.plan_chunk(key[0], key[1])
            except Exception:
                specs = None

            with self._chunk_lock:
                self._chunk_active_key = None
                if specs is not None and gen == self._chunk_gen and w is self._chunk_world:
                    # Keep prefetch buffer large enough for a full town (~650 chunks) while capping RAM
                    if len(self._chunk_ready) >= 650:
                        for old_k in list(self._chunk_ready.keys())[:100]:
                            self._chunk_ready.pop(old_k, None)
                    self._chunk_ready[key] = specs

    def trigger_ping(self, scene_pt, color="#38bdf8", label=""):
        add_ping(scene_pt, color=color, label=label)
        if hasattr(self, "ping_timer") and not self.ping_timer.isActive():
            self.ping_timer.start()
        self.refresh_views()

    def _tick_pings(self):
        if has_active_pings():
            self.refresh_views()
        else:
            self.ping_timer.stop()
            self.refresh_views()

    def schedule_vision(self, *_):
        if getattr(self, "_batch_adding", False):
            return
        if not self.vision_timer.isActive():
            self.vision_timer.start()

    def _has_clear_sightline(self, start_pt: QPointF, end_pt: QPointF, ignore_items: set) -> bool:
        ray = QLineF(start_pt, end_pt)
        if ray.length() <= 1e-3:
            return True
        active_floor = Floors.active
        ray_rect = QRectF(start_pt, end_pt).normalized().adjusted(-12.0, -12.0, 12.0, 12.0)
        for it in self.scene.items(ray_rect):
            if it in ignore_items:
                continue
            if (getattr(it, "floor", "1F") or "1F") != active_floor:
                continue
            if isinstance(it, DoorWallItem):
                if not it.blocks_vision():
                    continue
                pts = getattr(it, "pts", None)
                if pts and len(pts) >= 2:
                    pos = it.pos()
                    for i in range(len(pts) - 1):
                        seg = QLineF(pts[i] + pos, pts[i + 1] + pos)
                        if ray.intersects(seg)[0] == QLineF.IntersectionType.BoundedIntersection:
                            return False
                elif it.sceneBoundingRect().intersects(ray_rect):
                    return False
            else:
                cls_name = type(it).__name__
                if "Wall" in cls_name and not isinstance(it, BuildingItem):
                    line_fn = getattr(it, "line", None)
                    if callable(line_fn):
                        seg = line_fn()
                        if ray.intersects(seg)[0] == QLineF.IntersectionType.BoundedIntersection:
                            return False
                    elif it.sceneBoundingRect().intersects(ray_rect):
                        return False
        return True

    def check_building_interiors(self):
        active_floor = Floors.active
        player_toks = [
            it for it in self.scene.items()
            if isinstance(it, TokenItem) and it.player and (getattr(it, "floor", "1F") or "1F") == active_floor
        ]
        prev_inside = getattr(self, "_inside_buildings", set())
        if not player_toks:
            for b in list(prev_inside):
                try:
                    if b.scene() is self.scene and b.has_player_inside:
                        b.has_player_inside = False
                        b.update()
                except RuntimeError:
                    pass
            self._inside_buildings = set()
            return

        max_peek_dist = 14.0 * UNITS_PER_FT
        pad = max_peek_dist + 160.0
        # Spatial BSP-tree queries around each active-floor player token only!
        candidate_buildings = set()
        candidate_openings = set()
        for tok in player_toks:
            t_pos = tok.center() if hasattr(tok, "center") else tok.scenePos()
            qrect = QRectF(t_pos.x() - pad, t_pos.y() - pad, pad * 2.0, pad * 2.0)
            for it in self.scene.items(qrect):
                if (getattr(it, "floor", "1F") or "1F") != active_floor:
                    continue
                if isinstance(it, BuildingItem):
                    candidate_buildings.add(it)
                elif isinstance(it, DoorWallItem) and not it.blocks_vision():
                    candidate_openings.add(it)

        # Also check any previously-open building so it closes cleanly when players walk away
        check_set = candidate_buildings | prev_inside
        new_inside = set()
        for b in check_set:
            try:
                if b.scene() is not self.scene:
                    continue
            except RuntimeError:
                continue
            brect = b.sceneBoundingRect()
            b_center = brect.center()
            inside = False
            can_see_in = False

            if b in candidate_buildings:
                for tok in player_toks:
                    t_pos = tok.center() if hasattr(tok, "center") else tok.scenePos()
                    if b.contains_scene_point(t_pos):
                        inside = True
                        can_see_in = True
                        break

                    for op in candidate_openings:
                        orect = op.sceneBoundingRect()
                        if not brect.adjusted(-24, -24, 24, 24).intersects(orect):
                            continue
                        op_center = orect.center()
                        dist = QLineF(t_pos, op_center).length()
                        if dist > max_peek_dist:
                            continue
                        dir_vec = op_center - t_pos
                        ray_len = max(1.0, dist)
                        aim_pt = QPointF(
                            op_center.x() + (dir_vec.x() / ray_len) * (3.0 * UNITS_PER_FT),
                            op_center.y() + (dir_vec.y() / ray_len) * (3.0 * UNITS_PER_FT),
                        )
                        if not brect.contains(aim_pt):
                            aim_pt = b_center
                        if self._has_clear_sightline(t_pos, aim_pt, {tok, op}):
                            can_see_in = True
                            break
                    if can_see_in:
                        break

            if can_see_in:
                new_inside.add(b)
            if can_see_in != b.has_player_inside:
                b.has_player_inside = can_see_in
                b.update()
            if inside and not b.interior_done:
                self.populate_building_interior(b, force=False)
        self._inside_buildings = new_inside

    def _fallback_interior_specs(self, b, seed, genre):
        bx_ft = b.pos().x() / UNITS_PER_FT
        by_ft = b.pos().y() / UNITS_PER_FT
        bw_ft = b.w / UNITS_PER_FT
        bh_ft = b.h / UNITS_PER_FT
        rng = random.Random(f"{seed}:{b.kind}:{round(bx_ft, 1)}:{round(by_ft, 1)}")
        specs = []
        pad = 6.0
        cx = bx_ft + bw_ft / 2.0
        cy = by_ft + bh_ft / 2.0

        kind_props = {
            "House": ["table", "bed", "chest"],
            "Shop": ["counter", "shelf", "crate"],
            "Inn": ["table", "hearth", "bed"],
            "Barn": ["crate", "wagon", "boulder"],
            "Warehouse": ["crate", "crate", "terminal"],
        }
        pool = kind_props.get(b.kind, ["table", "crate"])
        if genre == "apocalypse" and b.kind in ("Shop", "Warehouse"):
            pool = ["crate", "barricade", "terminal"]

        for idx, pkind in enumerate(pool):
            ox = cx + rng.uniform(-max(2.0, bw_ft * 0.25), max(2.0, bw_ft * 0.25))
            oy = cy + rng.uniform(-max(2.0, bh_ft * 0.25), max(2.0, bh_ft * 0.25))
            ox = max(bx_ft + pad, min(bx_ft + max(pad, bw_ft - pad), ox))
            oy = max(by_ft + pad, min(by_ft + max(pad, bh_ft - pad), oy))
            rot = rng.choice([0, 90, 180, 270])
            specs.append({"t": "prop", "kind": pkind, "x": ox, "y": oy, "rot": rot})
        return specs

    def populate_building_interior(self, b, force=False, undoable=True):
        if b.interior_done and not force:
            return
        prev_done = bool(b.interior_done)
        b.interior_done = True
        b.has_player_inside = True
        self._inside_buildings = getattr(self, "_inside_buildings", set()) | {b}
        b.update()

        seed = Atlas.current.seed if Atlas.current is not None else 42
        genre = Atlas.current.genre if Atlas.current is not None else "apocalypse"
        specs = []

        if worldgen is not None and hasattr(worldgen, "generate_building_interior"):
            try:
                res = worldgen.generate_building_interior(
                    b.pos().x() / UNITS_PER_FT,
                    b.pos().y() / UNITS_PER_FT,
                    b.w / UNITS_PER_FT,
                    b.h / UNITS_PER_FT,
                    b.kind,
                    seed=seed,
                    genre=genre,
                    force=force,
                    angle=b.rotation(),
                )
                if res:
                    specs = list(res)
            except Exception as ex:
                self.statusBar().showMessage(f"Interior generator note ({ex}); using built-in layout.")

        if not specs:
            specs = self._fallback_interior_specs(b, seed, genre)

        before_items = set(self.scene.items())
        self.instantiate(specs, {})
        b_floor = getattr(b, "floor", "1F")
        added = []
        for it in self.scene.items():
            if it not in before_items:
                if it.zValue() <= b.zValue():
                    it.setZValue(b.zValue() + 2)
                if hasattr(it, "floor"):
                    it.floor = b_floor
                added.append(it)
        if undoable and added and hasattr(self, "undo"):
            # Detach briefly so GenerateInteriorCommand.redo() cleanly owns the addition on QUndoStack
            for it in added:
                if it.scene() is self.scene:
                    self.scene.removeItem(it)
            def _after():
                if hasattr(self, "apply_floor_visibility"):
                    self.apply_floor_visibility()
                self.schedule_vision()
            self.undo.push(GenerateInteriorCommand(self.scene, b, added, prev_done=prev_done, on_change=_after))
        else:
            if hasattr(self, "apply_floor_visibility"):
                self.apply_floor_visibility()

        self.statusBar().showMessage(f"Generated interior for {b.label or b.kind}.")

    def run_vision(self):
        self.check_building_interiors()
        update_vision(self.scene)
        self.refresh_token_list()
        self.refresh_views()
        self.update_range_label()

    def refresh_views(self):
        if hasattr(self, "view"):
            self.view.viewport().update()
        if getattr(self, "iso_view", None) is not None and self.iso_view.isVisible():
            self.iso_view.refresh_scene()
        if getattr(self, "player_win", None) is not None:
            self.player_win.view.viewport().update()
            if hasattr(self.player_win, "iso_view") and self.player_win.iso_view.isVisible():
                self.player_win.iso_view.refresh_scene()

    def set_night(self, v):
        Vision.night = v
        self.schedule_vision()
        self.refresh_views()
        self.update_range_label()

    def set_ranges(self, *_):
        Vision.day_ft, Vision.night_ft = self.day_spin.value(), self.night_spin.value()
        self.schedule_vision()
        self.update_range_label()

    def set_vision_flag(self, name, value):
        setattr(Vision, name, value)
        self.schedule_vision()
        self.refresh_views()

    def reset_explored_ui(self):
        reset_explored()
        self.schedule_vision()
        self.refresh_views()

    def set_player_grid(self, v):
        self.player_grid = v
        self.refresh_views()

    def selected_player_token(self):
        toks = [it for it in self.scene.selectedItems() if isinstance(it, TokenItem) and it.player]
        return toks[0] if len(toks) == 1 else None

    def on_selection_changed(self):
        tok = self.selected_player_token()
        self.mod_spin.setEnabled(tok is not None)
        self.mod_spin.blockSignals(True)
        self.mod_spin.setValue(tok.vision_mod if tok is not None else 0)
        self.mod_spin.blockSignals(False)
        self.update_range_label()
        all_sel_toks = [it for it in self.scene.selectedItems() if isinstance(it, TokenItem)]
        if len(all_sel_toks) == 1:
            self.update_token_perk_preview(all_sel_toks[0])
        if hasattr(self, "contagion_gm_dock"):
            sel_blds = [it for it in self.scene.selectedItems() if isinstance(it, BuildingItem)]
            if len(sel_blds) == 1:
                self.contagion_gm_dock.sync_selected_building(sel_blds[0])

    def on_mod_changed(self, v):
        tok = self.selected_player_token()
        if tok is not None:
            tok.vision_mod = v
            tok.update()
            self.schedule_vision()
            self.update_range_label()

    def update_range_label(self):
        tok = self.selected_player_token()
        when = "night" if Vision.night else "day"
        if tok is not None:
            self.range_label.setText(f"{tok.name or 'This token'} sees {vision_range_ft(tok):.0f} ft ({when}).")
        else:
            self.range_label.setText(f"Currently {when}. Select one player token to adjust its vision bonus.")

    def apply_vision_settings(self, data):
        Vision.day_ft, Vision.night_ft = data.get("day_ft", 200), data.get("night_ft", 40)
        Vision.fog_on, Vision.remember = data.get("fog_on", True), data.get("remember", True)
        Atlas.current, Atlas.warned = None, False
        if data.get("world") and worldgen is not None:
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                Atlas.current = worldgen.World.from_dict(data["world"])
            finally:
                QApplication.restoreOverrideCursor()
        _QPATHS.clear()
        self.clear_world_caches()
        Vision.fog_alpha = data.get("fog_alpha", 140)
        Tokens.min_dm, Tokens.min_tv = data.get("min_token_px", [28, 44])
        reset_explored(data.get("explored", []))
        self.fog_slider.blockSignals(True)
        self.fog_slider.setValue(round(Vision.fog_alpha * 100 / 255))
        self.fog_slider.blockSignals(False)
        self.fog_label.setText(f"Player fog darkness: {self.fog_slider.value()}%")
        for widget, val in ((self.min_dm_spin, Tokens.min_dm), (self.min_tv_spin, Tokens.min_tv)):
            widget.blockSignals(True)
            widget.setValue(val)
            widget.blockSignals(False)
        self.refresh_token_geometry()
        for widget, val in ((self.day_spin, Vision.day_ft), (self.night_spin, Vision.night_ft)):
            widget.blockSignals(True)
            widget.setValue(val)
            widget.blockSignals(False)
        for widget, val in ((self.fog_chk, Vision.fog_on), (self.remember_chk, Vision.remember)):
            widget.blockSignals(True)
            widget.setChecked(val)
            widget.blockSignals(False)
        self.night_action.setChecked(data.get("night", False))
        frame = data.get("player_frame")
        if frame:
            self.ensure_frame()
            self.frame.set_view_rect(QRectF(*frame))
        self.schedule_vision()

    # ---- the player window and what it shows
    def fill_screen_menu(self, menu):
        menu.clear()
        for scr in QGuiApplication.screens():
            g = scr.geometry()
            act = menu.addAction(f"{scr.name()}  ({g.width()}x{g.height()})")
            act.triggered.connect(lambda _=False, sc=scr: self.open_player_screen(sc))

    def open_player_screen(self, screen=None):
        if self.player_win is None:
            self.player_win = PlayerWindow(self.scene, self)
        win = self.player_win
        target = screen
        if target is None:
            mine = self.screen().name()
            others = [sc for sc in QGuiApplication.screens() if sc.name() != mine]
            target = others[0] if others else None
        win.show()
        win.raise_()
        if target is not None:
            win.windowHandle().setScreen(target)
            win.move(target.geometry().topLeft())
            win.showFullScreen()
        if hasattr(win, "sync_mirror_state"):
            win.sync_mirror_state(self.mirror)
        self.ensure_frame()
        self.sync_player_view()
        QTimer.singleShot(200, self.sync_player_view)
        self.schedule_vision()

    def close_player_screen(self):
        if self.player_win is not None:
            self.player_win.close()

    def player_closed(self):
        self.player_win = None
        Zoom.tv = 0.0
        self.refresh_token_geometry()

    def set_mirror(self, v):
        self.mirror = bool(v)
        if self.player_win is not None and hasattr(self.player_win, "sync_mirror_state"):
            self.player_win.sync_mirror_state(self.mirror)
        self.update_frame_visibility()
        self.sync_player_view()

    def player_aspect(self):
        if self.player_win is not None:
            vp = self.player_win.view.viewport()
            if vp.height() > 0:
                return vp.width() / vp.height()
        return 16 / 9

    def view_rect(self):
        return self.view.mapToScene(self.view.viewport().rect()).boundingRect()

    def expand_to_aspect(self, r):
        a = self.player_aspect()
        c, w, h = r.center(), r.width(), r.height()
        if w <= 0 or h <= 0:
            w, h = 1600.0, 900.0
        if w / h < a:
            w = h * a
        else:
            h = w / a
        return QRectF(c.x() - w / 2, c.y() - h / 2, w, h)

    def ensure_frame(self):
        if self.frame is None:
            self.frame = PlayerFrame(self.sync_player_view)
            self.scene.addItem(self.frame)
            self.frame.set_view_rect(self.expand_to_aspect(self.view_rect()))
        self.update_frame_visibility()

    def update_frame_visibility(self):
        if self.frame is not None:
            self.frame.setVisible(self.frame_chk.isChecked() and not self.mirror)

    def match_my_view(self):
        self.ensure_frame()
        self.frame.set_view_rect(self.expand_to_aspect(self.view_rect()))
        self.sync_player_view(force_follow=True)

    def zoom_frame(self, factor):
        self.ensure_frame()
        r = QRectF(self.frame.pos(), self.frame.rect().size())
        c, w, h = r.center(), r.width() * factor, r.height() * factor
        self.frame.set_view_rect(QRectF(c.x() - w / 2, c.y() - h / 2, w, h))
        self.sync_player_view()

    def center_player_on_tokens(self, toks):
        if not toks:
            return
        cx = sum(t.center().x() for t in toks) / len(toks)
        cy = sum(t.center().y() for t in toks) / len(toks)
        if self.mirror:
            self.view.centerOn(cx, cy)
            return
        self.ensure_frame()
        size = self.frame.rect().size()
        self.frame.setPos(cx - size.width() / 2, cy - size.height() / 2)
        self.sync_player_view()

    def center_on_party(self):
        toks = [it for it in self.scene.items() if isinstance(it, TokenItem) and it.player]
        self.center_player_on_tokens(toks)

    def sync_player_view(self, fast: bool = False, force_follow: bool = False):
        bridge = getattr(self, "_multiclient_bridge", None)
        if bridge is not None and bridge.is_running:
            bridge.push_camera_realtime(flush=not fast, force_follow=force_follow)
            if not fast:
                bridge.push_state_if_changed(force=True)
        if self.player_win is None or getattr(self, "_syncing", False):
            return
        self._syncing = True
        try:
            if self.mirror:
                rect = self.expand_to_aspect(self.view_rect())
            else:
                self.ensure_frame()
                cur = QRectF(self.frame.pos(), self.frame.rect().size())
                rect = self.expand_to_aspect(cur)
                if (abs(rect.width() - cur.width()) > 1e-6 * cur.width()
                        or abs(rect.height() - cur.height()) > 1e-6 * cur.height()):
                    self.frame.set_view_rect(rect)
            self.player_win.view.show_rect(rect, fast=fast)
            self.schedule_detail()
            if not fast:
                name = LEVELS[level_for_zoom(self.player_win.view.transform().m11())][0]
                lbl_txt = f"Players see {fmt_len(rect.width())} x {fmt_len(rect.height())} (1 sq = {name})."
                if self.frame_label.text() != lbl_txt:
                    self.frame_label.setText(lbl_txt)
        finally:
            self._syncing = False

    # ---- the generated state
    def clear_world_caches(self):
        self._reset_chunk_streamer()
        self.view._world_cache = None
        self.view._cutout_cache = None
        self.view._contour_cache = None
        if self.player_win is not None:
            self.player_win.view._world_cache = None
            self.player_win.view._cutout_cache = None
            self.player_win.view._contour_cache = None

    def generate_state(self):
        if worldgen is None:
            QMessageBox.warning(self, "Worldgen Missing", "worldgen2.py could not be imported.")
            return
        dlg = GenerateDialog(self)
        if dlg.exec() != QDialog.Accepted or not self.confirm_discard():
            return
        opts = dlg.options()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            QApplication.processEvents()
            world = worldgen.World(**opts)
        finally:
            QApplication.restoreOverrideCursor()
        self.reset_scene()
        self.path = None
        Atlas.current, Atlas.warned = world, False
        _QPATHS.clear()
        self.clear_world_caches()
        start_town = None
        is_contagion_world = (
            str(opts.get("genre", "")).strip().lower() == "contagion"
            or "contagion" in str(getattr(self.ruleset_manager, "active_ruleset_name", "") or "").lower()
        )
        if is_contagion_world and hasattr(world, "get_starting_town") and hasattr(self, "contagion_gm_dock"):
            start_town = world.get_starting_town()
            if start_town is not None:
                self.contagion_gm_dock.place_starting_zones_in_town(
                    settlement=start_town,
                    mode="all12",
                    visible_to_players=False,
                    move_party=False,
                    clear_old=True,
                    push_undo=False,
                    center_camera=False,
                )
                # Stream the rest of the entire Starting Town cleanly in the background
                self.queue_full_town_stream(start_town)
        self.undo.setClean()
        self.update_title()
        k = UNITS_PER_FT
        self.view.fitInView(QRectF(world.x0 * k, world.y0 * k, world.W * k, world.H * k), Qt.KeepAspectRatio)
        self.view.refresh_level()
        st = world.stats()
        county_str = f"{st['counties']} counties, " if "counties" in st else ""
        start_str = f" · ★ Starting Town: {start_town.name} (12 zones highlighted for GM)" if start_town is not None else ""
        self.statusBar().showMessage(
            f"Generated {opts['genre']} world ({opts.get('width_mi', 120)}x{opts.get('height_mi', 80)} mi): "
            f"{county_str}{st['cities']} cities, {st['towns']} towns, {st['highways']} routes{start_str}."
        )
        self.refresh_views()

    def generate_dungeon_map(self):
        if worldgen is None:
            QMessageBox.warning(self, "Worldgen Missing", "worldgen2.py could not be imported.")
            return
        dlg = DungeonDialog(self)
        if dlg.exec() != QDialog.Accepted or not self.confirm_discard():
            return
        opts = dlg.options()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            QApplication.processEvents()
            specs, (sx, sy) = worldgen.generate_dungeon(**opts)
        finally:
            QApplication.restoreOverrideCursor()
        self.reset_scene()
        self.path = None
        self.clear_world_caches()
        self.instantiate(specs, {})
        starter = TokenItem("Party", "PT", "#3b82f6", 1, player=True)
        starter.setPos(sx * UNITS_PER_FT - CELL / 2, sy * UNITS_PER_FT - CELL / 2)
        self.scene.addItem(starter)
        self.undo.setClean()
        self.update_title()
        self.view.set_zoom(JUMP_PX / (5 * UNITS_PER_FT))
        self.view.centerOn(sx * UNITS_PER_FT, sy * UNITS_PER_FT)
        self.schedule_vision()
        self.statusBar().showMessage(f"Generated {opts['rooms']}-room dungeon. Click any orange door to open it!")

    def fill_city_menu(self, menu):
        menu.clear()
        w = Atlas.current
        if w is None:
            menu.addAction("(generate a world first)").setEnabled(False)
            return
        style_labels = getattr(worldgen, "COUNTY_STYLE_LABELS", {}).get(getattr(w, "genre", "Contagion"), {})
        start_town = w.get_starting_town() if hasattr(w, "get_starting_town") else None
        if start_town is not None:
            diam_mi = (start_town.radius * 2.0) / 5280.0
            c_name = getattr(start_town, "county_name", "")
            s_lbl = style_labels.get(getattr(start_town, "style", ""), getattr(start_town, "style", ""))
            meta = f"STARTING TOWN · {c_name} · {s_lbl} · {diam_mi:.1f} mi" if c_name else f"STARTING TOWN · {diam_mi:.1f} mi"
            act = menu.addAction(f"★ {start_town.name}  ({meta})")
            act.triggered.connect(lambda _=False, s2=start_town: self.go_to_settlement(s2))
            menu.addSeparator()
        places = sorted(w.cities, key=lambda s: -s.radius) + sorted(w.towns, key=lambda s: -s.radius)[:30]
        for st in places:
            if start_town is not None and st.name == start_town.name:
                continue
            diam_mi = (st.radius * 2.0) / 5280.0
            c_name = getattr(st, "county_name", "")
            s_lbl = style_labels.get(getattr(st, "style", ""), getattr(st, "style", ""))
            meta = f"{st.kind}, {diam_mi:.1f} mi"
            if c_name:
                meta = f"{c_name} · {s_lbl} · {diam_mi:.1f} mi"
            act = menu.addAction(f"{st.name}  ({meta})")
            act.triggered.connect(lambda _=False, s2=st: self.go_to_settlement(s2))

    def preload_town_core(self, st, max_radius_ft: float = 650.0, show_wait_cursor: bool = False) -> int:
        """Cohesively load a town/district core in one clean batch so jumping to a town never checkerboards."""
        w = Atlas.current
        if st is None or w is None or not hasattr(w, "plan_chunk"):
            return 0
        done = getattr(w, "done", None)
        if done is None:
            done = set()
            setattr(w, "done", done)
        bx0, by0, bx1, by1 = st.bbox()
        r_cap = max(350.0, float(max_radius_ft))
        bx0 = max(bx0, st.x - r_cap)
        bx1 = min(bx1, st.x + r_cap)
        by0 = max(by0, st.y - r_cap)
        by1 = min(by1, st.y + r_cap)
        ch = float(getattr(w, "CHUNK_FT", 250))

        todo = []
        for cx in range(math.floor(bx0 / ch), math.floor(bx1 / ch) + 1):
            for cy in range(math.floor(by0 / ch), math.floor(by1 / ch) + 1):
                key = (cx, cy)
                if key not in done:
                    todo.append(key)
        if not todo:
            return 0

        # Prioritize from town center outward
        ccx, ccy = st.x / ch, st.y / ch
        todo.sort(key=lambda key: (key[0] + 0.5 - ccx) ** 2 + (key[1] + 0.5 - ccy) ** 2)

        if show_wait_cursor:
            QApplication.setOverrideCursor(Qt.WaitCursor)
        numbers = {}
        loaded = 0
        self._batch_adding = True
        try:
            for key in todo:
                specs = None
                if hasattr(self, "_chunk_lock"):
                    with self._chunk_lock:
                        specs = self._chunk_ready.pop(key, None)
                if specs is None:
                    specs = w.plan_chunk(key[0], key[1])
                self.instantiate(specs, numbers)
                done.add(key)
                loaded += 1
        finally:
            self._batch_adding = False
            if show_wait_cursor:
                QApplication.restoreOverrideCursor()

        if loaded:
            if Floors.active != "1F" and hasattr(self, "apply_floor_visibility"):
                self.apply_floor_visibility()
            self._vision_dirty_from_stream = False
            self.schedule_vision()
        return loaded

    def queue_full_town_stream(self, st) -> int:
        """Queue ALL remaining chunks of a town/village (or generous 2000ft city core) to stream in the background."""
        w = Atlas.current
        if st is None or w is None or not hasattr(w, "plan_chunk"):
            return 0
        if getattr(st, "kind", "") == "farm":
            return 0
        done = getattr(w, "done", None)
        if done is None:
            done = set()
            setattr(w, "done", done)
        ch = float(getattr(w, "CHUNK_FT", 250))
        # Towns & villages load 100% edge-to-edge; giant metro cities stream a generous 2000ft district core
        raw_r = float(getattr(st, "radius", 800.0) or 800.0)
        stream_r = (raw_r * 1.14) if st.kind in ("town", "village") else min(raw_r * 1.05, 2000.0)
        bx0, by0 = st.x - stream_r, st.y - stream_r
        bx1, by1 = st.x + stream_r, st.y + stream_r
        r_lim_sq = (stream_r + ch * 0.72) ** 2

        existing = set(self._town_stream_keys)
        new_keys = []
        for cx in range(math.floor(bx0 / ch), math.floor(bx1 / ch) + 1):
            ccx = (cx + 0.5) * ch
            dx2 = (ccx - st.x) ** 2
            for cy in range(math.floor(by0 / ch), math.floor(by1 / ch) + 1):
                ccy = (cy + 0.5) * ch
                if dx2 + (ccy - st.y) ** 2 > r_lim_sq:
                    continue
                key = (cx, cy)
                if key not in done and key not in existing:
                    new_keys.append(key)

        uid = getattr(st, "uid", id(st))
        self._streamed_town_uids.add(uid)
        if not new_keys:
            return 0

        # Spiral cleanly outward from town center so downtown -> midtown -> outskirts fill smoothly
        tcx, tcy = st.x / ch, st.y / ch
        new_keys.sort(key=lambda key: (key[0] + 0.5 - tcx) ** 2 + (key[1] + 0.5 - tcy) ** 2)
        self._town_stream_keys = new_keys + self._town_stream_keys
        self._town_stream_name = getattr(st, "name", "Town")
        self._town_stream_total = len(self._town_stream_keys)
        self._town_stream_done = 0

        # Immediately wake the background chunk planner thread
        with self._chunk_cv:
            self._chunk_world = w
            active = self._chunk_active_key
            q_set = set(self._chunk_queue)
            for key in new_keys:
                if key not in self._chunk_ready and key != active and key not in q_set:
                    self._chunk_queue.append(key)
                    q_set.add(key)
            if self._chunk_queue:
                self._chunk_cv.notify()

        self.schedule_detail()
        return len(new_keys)

    def go_to_settlement(self, st):
        # Load the immediate center synchronously so frame 1 is full, then stream the ENTIRE rest of the town!
        self.preload_town_core(st, max_radius_ft=700.0, show_wait_cursor=True)
        self.view.set_zoom(JUMP_PX / (20 * UNITS_PER_FT))
        self.view.centerOn(st.x * UNITS_PER_FT, st.y * UNITS_PER_FT)
        bridge = getattr(self, "_multiclient_bridge", None)
        if bridge is not None and bridge.is_running:
            bridge.push_camera_realtime(force=True)
            bridge.push_state_if_changed(force=True)
        self.queue_full_town_stream(st)

    def schedule_detail(self):
        if Atlas.current is not None and hasattr(self, "detail_timer") and not self.detail_timer.isActive():
            self.detail_timer.setInterval(16)
            self.detail_timer.start()

    def run_detail(self):
        w = Atlas.current
        if w is None or worldgen is None:
            return
        done = getattr(w, "done", None)
        if done is None:
            done = set()
            setattr(w, "done", done)
        ch = getattr(worldgen, "CHUNK_FT", 250)
        k = UNITS_PER_FT

        # Auto-trigger full-town streaming when the DM zooms into town-overview scale (even below DETAIL_ZOOM!)
        TOWN_STREAM_ZOOM = 0.032
        if Zoom.dm >= TOWN_STREAM_ZOOM and hasattr(w, "settlements_in_rect"):
            vr = self.view_rect()
            for st in w.settlements_in_rect(vr.left() / k, vr.top() / k, vr.right() / k, vr.bottom() / k):
                if getattr(st, "kind", "") in ("town", "village"):
                    uid = getattr(st, "uid", id(st))
                    if uid not in self._streamed_town_uids:
                        self.queue_full_town_stream(st)

        rects = []
        if Zoom.dm >= DETAIL_ZOOM:
            rects.append(self.view_rect())
        if self.player_win is not None and Zoom.tv >= DETAIL_ZOOM:
            pv = self.player_win.view
            rects.append(pv.mapToScene(pv.viewport().rect()).boundingRect())

        # Clean already-done keys from any active full-town stream
        if self._town_stream_keys:
            self._town_stream_keys = [key for key in self._town_stream_keys if key not in done]

        if not rects and not self._town_stream_keys:
            return

        vis_set = set()
        vis_todo = []
        halo_set = set()
        halo_todo = []
        centers = [(r.center().x() / k / ch, r.center().y() / k / ch) for r in rects]

        for r in rects:
            cx0 = math.floor(r.left() / k / ch)
            cx1 = math.floor(r.right() / k / ch)
            cy0 = math.floor(r.top() / k / ch)
            cy1 = math.floor(r.bottom() / k / ch)
            for cx in range(cx0, cx1 + 1):
                for cy in range(cy0, cy1 + 1):
                    key = (cx, cy)
                    if key not in done and key not in vis_set:
                        vis_set.add(key)
                        vis_todo.append(key)
            # 1-chunk prefetch halo around viewport so panning hits pre-planned chunks immediately
            for cx in range(cx0 - 1, cx1 + 2):
                for cy in range(cy0 - 1, cy1 + 2):
                    key = (cx, cy)
                    if key not in done and key not in vis_set and key not in halo_set:
                        halo_set.add(key)
                        halo_todo.append(key)

        if centers:
            vis_todo.sort(key=lambda key: min((key[0] + 0.5 - ccx) ** 2 + (key[1] + 0.5 - ccy) ** 2 for ccx, ccy in centers))
            halo_todo.sort(key=lambda key: min((key[0] + 0.5 - ccx) ** 2 + (key[1] + 0.5 - ccy) ** 2 for ccx, ccy in centers))

        # Combine visible chunks first, then full-town background stream chunks (both get instantiated cleanly!)
        inst_targets = list(vis_todo)
        inst_set = set(vis_set)
        for key in self._town_stream_keys:
            if key not in done and key not in inst_set:
                inst_targets.append(key)
                inst_set.add(key)

        # Step A: Instantiate ready visible + full-town chunks within a smooth 14ms UI frame budget
        numbers = {}
        t_start = time.perf_counter()
        loaded = 0
        still_waiting = []
        ready_batch = []
        with self._chunk_lock:
            for key in inst_targets:
                sp = self._chunk_ready.pop(key, None)
                if sp is not None:
                    ready_batch.append((key, sp))
                else:
                    still_waiting.append(key)

        if ready_batch:
            self._batch_adding = True
            try:
                idx = 0
                while idx < len(ready_batch):
                    key, specs = ready_batch[idx]
                    self.instantiate(specs, numbers)
                    done.add(key)
                    loaded += 1
                    idx += 1
                    if loaded >= 48 or (time.perf_counter() - t_start) >= 0.014:
                        break
                # Put any uninstantiated ready chunks back so the next 16ms tick picks them up immediately
                if idx < len(ready_batch):
                    with self._chunk_lock:
                        for key, specs in ready_batch[idx:]:
                            self._chunk_ready[key] = specs
                            still_waiting.insert(0, key)
            finally:
                self._batch_adding = False
            if loaded:
                self._vision_dirty_from_stream = True
                if self._town_stream_keys:
                    prev_len = len(self._town_stream_keys)
                    self._town_stream_keys = [key for key in self._town_stream_keys if key not in done]
                    self._town_stream_done += max(0, prev_len - len(self._town_stream_keys))

        # Step B: Only push new/changed keys to the background worker (avoid rebuilding queue every 16ms!)
        with self._chunk_cv:
            self._chunk_world = w
            active = self._chunk_active_key
            cur_q_set = set(self._chunk_queue)
            # Prioritize any newly-visible chunks at the front; only append missing town/halo keys
            missing_vis = [k2 for k2 in vis_todo if k2 not in done and k2 not in self._chunk_ready and k2 != active and k2 not in cur_q_set]
            missing_bg = [
                k2 for k2 in (still_waiting if vis_todo else self._town_stream_keys)
                if k2 not in done and k2 not in self._chunk_ready and k2 != active and k2 not in cur_q_set
            ]
            missing_halo = [k2 for k2 in halo_todo if k2 not in done and k2 not in self._chunk_ready and k2 != active and k2 not in cur_q_set]
            if missing_vis or missing_bg or missing_halo:
                if missing_vis:
                    vis_s = set(missing_vis)
                    self._chunk_queue = missing_vis + [k2 for k2 in self._chunk_queue if k2 not in vis_s]
                    cur_q_set.update(missing_vis)
                for k2 in missing_bg:
                    if k2 not in cur_q_set:
                        self._chunk_queue.append(k2)
                        cur_q_set.add(k2)
                for k2 in missing_halo:
                    if k2 not in cur_q_set:
                        self._chunk_queue.append(k2)
                        cur_q_set.add(k2)
                self._chunk_cv.notify()

        # Step C: Keep draining until visible + full-town stream completes, then run deferred vision ONCE
        if still_waiting:
            if self._town_stream_name and self._town_stream_total > 0 and loaded:
                now_t = time.monotonic()
                if (now_t - self._last_stream_status_t) >= 0.25:
                    self._last_stream_status_t = now_t
                    pct = min(99, int(100 * self._town_stream_done / max(1, self._town_stream_total)))
                    self.statusBar().showMessage(f"Streaming {self._town_stream_name}... {pct}%")
            self.detail_timer.start(16)
        else:
            if self._town_stream_name and self._town_stream_total > 0:
                self.statusBar().showMessage(f"{self._town_stream_name} fully loaded!")
                self._town_stream_name = ""
                self._town_stream_total = 0
                self._town_stream_done = 0
            if self._vision_dirty_from_stream:
                self._vision_dirty_from_stream = False
                if Floors.active != "1F" and hasattr(self, "apply_floor_visibility"):
                    self.apply_floor_visibility()
                self.schedule_vision()
            self.detail_timer.setInterval(120)

    def instantiate(self, specs, numbers):
        k = UNITS_PER_FT
        prev_batch = getattr(self, "_batch_adding", False)
        self._batch_adding = True
        try:
            for sp in specs:
                t = sp["t"]
                if t == "road":
                    it = RoadItem([QPointF(x * k, y * k) for x, y in sp["pts"]], sp.get("style", "Paved"), sp["width"])
                elif t == "building":
                    it = BuildingItem(
                        sp["kind"], sp["w"] * k, sp["h"] * k,
                        sp.get("label", ""), zone=sp.get("zone", ""), angle=sp.get("angle", 0.0),
                    )
                    it.setPos(sp["x"] * k, sp["y"] * k)
                elif t == "fence":
                    it = FenceItem([QPointF(x * k, y * k) for x, y in sp["pts"]], sp.get("style", "Wood"), 1)
                elif t == "terrain":
                    it = TerrainItem([QPointF(x * k, y * k) for x, y in sp["pts"]], sp["name"], "rect")
                elif t == "wall":
                    it = DoorWallItem([QPointF(x * k, y * k) for x, y in sp["pts"]], kind="wall", is_open=False, is_door=False)
                elif t == "doorwall":
                    it = DoorWallItem([QPointF(x * k, y * k) for x, y in sp["pts"]],
                                      kind=sp.get("kind", "door"), is_open=sp.get("is_open", False),
                                      is_door=sp.get("is_door"),
                                      hp_max=sp.get("hp_max", 0), hp_cur=sp.get("hp_cur"))
                elif t == "prop":
                    fw, fh = _PROP_FT_SOURCE.get(sp["kind"], (10.0, 10.0))
                    pw, ph = sp.get("w", fw) * k, sp.get("h", fh) * k
                    it = PropItem(sp["kind"], pw, ph, sp.get("rot", 0))
                    it.setPos(sp["x"] * k - pw / 2, sp["y"] * k - ph / 2)
                elif t == "token":
                    kind = sp["kind"]
                    color, size = ENEMY_LOOK.get(kind, ("#ef4444", 1))
                    n = numbers.get(kind) or self.next_number(kind)
                    numbers[kind] = n + 1
                    name = f"{kind} {n}"
                    it = TokenItem(name, auto_initials(name), color, size)
                    it.setPos(sp["x"] * k, sp["y"] * k)
                else:
                    continue
                self.scene.addItem(it)
        finally:
            self._batch_adding = prev_batch
        if not prev_batch:
            self.schedule_vision()


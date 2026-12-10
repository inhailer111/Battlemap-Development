"""Vision pipeline orchestrator and Fog-of-War / Dynamic Lighting overlay renderer.

Uses pixel-exact CompositionMode_DestinationOut fog masking instead of Qt QPathClipper
boolean CSG (.united / .subtracted / .simplified), completely eliminating coincident-edge
polygon deletion and fog inversion bugs while accelerating drag updates.
"""
from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import (
    QBrush, QColor, QPainter, QPainterPath, QPixmap, QRadialGradient, QTransform,
)
from core.config import UNITS_PER_FT, Floors
from map_canvas.canvas_items import (
    BuildingItem, DoorWallItem, FenceItem, RevealItem, TokenItem,
)
from map_canvas.vision.environment import gather_environment_walls, owner_shape, query_walls_from_index
from map_canvas.vision.raycast import visibility_cone_polygon, visibility_polygon
from map_canvas.vision.state import (
    Vision, _append_explored_poly, normalize_path_cw, poly_path,
    record_explored, record_explored_light, vision_range_ft,
)


def update_vision(scene):
    """Recompute player vision polygons, dynamic light cones, and explored fog masks for the active floor."""
    active_floor = Floors.active
    tokens, lights, reveals = [], [], []
    # O(active tokens) lookup via WeakSet instead of scanning 5,000+ scene buildings/props!
    for tok in list(TokenItem._instances):
        if tok.scene() is not scene or (getattr(tok, "floor", "1F") or "1F") != active_floor:
            continue
        if tok.player:
            tokens.append(tok)
        if getattr(tok, "light_ft", 0) > 0:
            lights.append(tok)
    for rev in list(RevealItem._instances):
        if rev.scene() is scene and (getattr(rev, "floor", "1F") or "1F") == active_floor:
            reveals.append(rev)

    # Spatial query ONLY the bounding region actually covered by party vision & dynamic lights
    q_x0, q_y0, q_x1, q_y1 = 1e18, 1e18, -1e18, -1e18
    for tok in tokens:
        c = tok.center()
        r = (vision_range_ft(tok) + 25.0) * UNITS_PER_FT
        if c.x() - r < q_x0: q_x0 = c.x() - r
        if c.y() - r < q_y0: q_y0 = c.y() - r
        if c.x() + r > q_x1: q_x1 = c.x() + r
        if c.y() + r > q_y1: q_y1 = c.y() + r
    for ltok in lights:
        c = ltok.center()
        r = (float(ltok.light_ft) + 25.0) * UNITS_PER_FT
        if c.x() - r < q_x0: q_x0 = c.x() - r
        if c.y() - r < q_y0: q_y0 = c.y() - r
        if c.x() + r > q_x1: q_x1 = c.x() + r
        if c.y() + r > q_y1: q_y1 = c.y() + r

    active_buildings = []
    wall_candidates = []
    openings = []
    if q_x0 < q_x1 and q_y0 < q_y1:
        near_items = scene.items(QRectF(q_x0, q_y0, q_x1 - q_x0, q_y1 - q_y0))
        for it in near_items:
            if (getattr(it, "floor", "1F") or "1F") != active_floor:
                continue
            if isinstance(it, BuildingItem):
                sbr = it.sceneBoundingRect()
                bx0, by0, bx1, by1 = sbr.left(), sbr.top(), sbr.right(), sbr.bottom()
                active_buildings.append((bx0, by0, bx1, by1, it))
                if not it.has_player_inside:
                    wall_candidates.append((bx0, by0, bx1, by1, it))
            elif isinstance(it, DoorWallItem):
                if not it.blocks_vision():
                    pos = it.pos()
                    px, py = pos.x(), pos.y()
                    pts = it.pts
                    for i in range(len(pts) - 1):
                        openings.append((
                            pts[i].x() + px, pts[i].y() + py,
                            pts[i + 1].x() + px, pts[i + 1].y() + py,
                        ))
                else:
                    sbr = it.sceneBoundingRect()
                    wall_candidates.append((sbr.left(), sbr.top(), sbr.right(), sbr.bottom(), it))
            elif isinstance(it, FenceItem):
                if it.style != "Wood":
                    sbr = it.sceneBoundingRect()
                    wall_candidates.append((sbr.left(), sbr.top(), sbr.right(), sbr.bottom(), it))

    Vision._active_buildings = active_buildings
    Vision.players = len(tokens)
    Vision.light_glows = []
    seg_cache = {}

    # Cheap environment signature: if walls/doors/buildings/floor didn't change, stationary tokens & lights reuse cached raycasts!
    env_sig = (
        active_floor,
        tuple((id(it), round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)) for x0, y0, x1, y1, it in wall_candidates),
        tuple(openings),
    )
    if Vision._raycast_env_sig != env_sig:
        Vision._raycast_env_sig = env_sig
        Vision._raycast_cache.clear()
        Vision._light_raycast_cache.clear()
    rc_cache = Vision._raycast_cache
    lrc_cache = Vision._light_raycast_cache

    # 1. Compute raycasted dynamic light glows (torches, campfires, flares, directional flashlights)
    light_polys = []
    for ltok in lights:
        lc = ltok.center()
        lR = float(ltok.light_ft) * UNITS_PER_FT
        cone = int(getattr(ltok, "light_cone", 360) or 360)
        facing = float(getattr(ltok, "facing", 0.0) or 0.0)
        tid = id(ltok)
        lkey = (round(lc.x(), 1), round(lc.y(), 1), round(lR, 1), round(facing, 1), cone)
        cached_l = lrc_cache.get(tid)
        if cached_l is not None and cached_l[0] == lkey:
            _, lpts, lhits, lpath = cached_l
        else:
            l_walls = query_walls_from_index(wall_candidates, openings, lc, lR, seg_cache)
            lpts, lhits = visibility_cone_polygon(lc.x(), lc.y(), lR, facing, cone, l_walls)
            lpath = poly_path(lpts)
            lrc_cache[tid] = (lkey, lpts, lhits, lpath)
        Vision.light_glows.append((lpath, QColor(ltok.light_color), lc, lR))
        light_polys.append((ltok, lc, lR, facing, cone, lpts, lhits, lpath))

    if not Vision.fog_on or (not tokens and not reveals and not lights):
        Vision.visible = QPainterPath()
        Vision.visible.setFillRule(Qt.WindingFill)
        Vision.visible_bbox = QRectF()
        Vision.visible_paths = []
        Vision.extra_paths = []
        Vision.show = QPainterPath()
        Vision.show.setFillRule(Qt.WindingFill)
        Vision.seen = QPainterPath(Vision.explored) if Vision.remember else QPainterPath()
        Vision.seen.setFillRule(Qt.WindingFill)
        Vision.shown_ids = set()
        Vision.bump_version()
        return

    # 2. Accumulate all CW-wound polygons cleanly using additive Qt.WindingFill (NO QPathClipper!)
    visible = QPainterPath()
    visible.setFillRule(Qt.WindingFill)
    show_all = QPainterPath()
    show_all.setFillRule(Qt.WindingFill)
    vis_paths = []
    extra_paths = []
    shown = set()

    def _add_visible(p: QPainterPath):
        if p.isEmpty():
            return
        vis_paths.append((p, p.controlPointRect()))
        visible.addPath(p)
        show_all.addPath(p)

    def _add_owner(owner):
        oid = id(owner)
        if oid in shown:
            return
        shown.add(oid)
        oshape = owner_shape(owner)
        if not oshape.isEmpty():
            extra_paths.append((oshape, oshape.controlPointRect()))
            show_all.addPath(oshape)

    for tok in tokens:
        c = tok.center()
        R = vision_range_ft(tok) * UNITS_PER_FT
        tid = id(tok)
        tkey = (round(c.x(), 1), round(c.y(), 1), round(R, 1))
        cached_t = rc_cache.get(tid)
        if cached_t is not None and cached_t[0] == tkey:
            _, pts, hits, tpath = cached_t
        else:
            near_walls = query_walls_from_index(wall_candidates, openings, c, R, seg_cache)
            pts, hits = visibility_polygon(c.x(), c.y(), R, near_walls)
            tpath = poly_path(pts)
            rc_cache[tid] = (tkey, pts, hits, tpath)
        _add_visible(tpath)
        for owner in hits:
            _add_owner(owner)
        if Vision.remember:
            record_explored(tok, c, R, pts, hits)

    for ltok, lc, lR, facing, cone, lpts, lhits, lpath in light_polys:
        _add_visible(lpath)
        for owner in lhits:
            _add_owner(owner)
        if Vision.remember:
            record_explored_light(ltok, lc, lR, facing, cone, lpts)

    for r in reveals:
        area = normalize_path_cw(r.area())
        _add_visible(area)
        for it in scene.items(area.boundingRect()):
            if isinstance(it, (BuildingItem, FenceItem, DoorWallItem)):
                if area.intersects(it.sceneBoundingRect()):
                    shown.add(id(it))

    Vision.visible = visible
    Vision.visible_bbox = visible.controlPointRect()
    Vision.visible_paths = vis_paths
    Vision.extra_paths = extra_paths
    Vision.show = show_all
    if Vision.remember and not Vision.explored.isEmpty():
        seen = QPainterPath(Vision.explored)
        seen.setFillRule(Qt.WindingFill)
        seen.addPath(show_all)
        Vision.seen = seen
    else:
        Vision.seen = show_all
    Vision.shown_ids = shown
    Vision.bump_version()


def ring(rect: QRectF, hole: QPainterPath) -> QPainterPath:
    """Legacy helper retained for compatibility; draw_overlay uses DestinationOut raster masking."""
    outer = QPainterPath()
    outer.setFillRule(Qt.OddEvenFill)
    outer.addRect(rect)
    if hole is None or hole.isEmpty():
        return outer
    outer.addPath(hole)
    return outer


def _fill_fog_buffer(buf: QPixmap, vp_tf, scale_f: float, cull: QRectF, alpha: int, hole_paths, aa: bool, combined_path=None):
    buf.fill(QColor(5, 6, 10, alpha))
    has_combined = combined_path is not None and not combined_path.isEmpty()
    if not hole_paths and not has_combined:
        return
    fp = QPainter(buf)
    if aa:
        fp.setRenderHint(QPainter.Antialiasing, True)
    if abs(scale_f - 1.0) > 1e-3:
        tf = vp_tf * QTransform.fromScale(scale_f, scale_f)
        fp.setTransform(tf)
    else:
        fp.setTransform(vp_tf)
    fp.setPen(Qt.NoPen)
    fp.setBrush(QColor(0, 0, 0, 255))
    fp.setCompositionMode(QPainter.CompositionMode_DestinationOut)
    if has_combined and combined_path.controlPointRect().intersects(cull):
        fp.drawPath(combined_path)
    for path, bbox in hole_paths:
        if bbox.intersects(cull):
            fp.drawPath(path)
    fp.end()


def _draw_combined_fog(p: QPainter, view, is_player: bool, fog: int, mem: int, top: int, show_holes):
    """Build (or reuse cached) single-blit Fog-of-War pixmap with fast-nav downscaling."""
    vp = view.viewport()
    vw, vh = vp.width(), vp.height()
    if vw <= 0 or vh <= 0:
        return

    is_nav = bool(getattr(view, "_is_navigating", False))
    dpr = max(1.0, float(vp.devicePixelRatioF()))
    # During active pan/zoom, rasterize fog at 0.35x resolution (~8x fewer pixels!) and snap to 1:1 on settle
    scale_f = 0.35 if is_nav else dpr
    pw = max(1, int(round(vw * scale_f)))
    ph = max(1, int(round(vh * scale_f)))

    vp_tf = view.viewportTransform()
    cache_key = (
        Vision.version,
        Vision.remember,
        fog,
        mem,
        top,
        is_player,
        is_nav,
        pw,
        ph,
        round(vp_tf.m11(), 5),
        round(vp_tf.dx(), 1),
        round(vp_tf.dy(), 1),
    )

    buf = getattr(view, "_fog_buf", None)
    if getattr(view, "_fog_cache_key", None) != cache_key or buf is None or buf.width() != pw or buf.height() != ph:
        if buf is None or buf.width() != pw or buf.height() != ph:
            buf = QPixmap(pw, ph)
            view._fog_buf = buf

        inv_vp, ok_inv = vp_tf.inverted()
        vp_scene = inv_vp.mapRect(QRectF(0.0, 0.0, float(vw), float(vh))).adjusted(-8.0, -8.0, 8.0, 8.0) if ok_inv else QRectF(-1e9, -1e9, 2e9, 2e9)
        aa = not is_nav

        if Vision.remember:
            _fill_fog_buffer(buf, vp_tf, scale_f, vp_scene, mem, (), aa, combined_path=Vision.show)
            buf_top = getattr(view, "_fog_buf_top", None)
            if buf_top is None or buf_top.width() != pw or buf_top.height() != ph:
                buf_top = QPixmap(pw, ph)
                view._fog_buf_top = buf_top
            _fill_fog_buffer(buf_top, vp_tf, scale_f, vp_scene, top, (), aa, combined_path=Vision.seen)
            cp = QPainter(buf)
            cp.drawPixmap(0, 0, buf_top)
            cp.end()
        else:
            _fill_fog_buffer(buf, vp_tf, scale_f, vp_scene, fog, (), aa, combined_path=Vision.show)

        view._fog_cache_key = cache_key

    inv_vp, ok = vp_tf.inverted()
    if ok:
        p.save()
        p.setTransform(inv_vp, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, False)
        p.drawPixmap(QRectF(0.0, 0.0, float(vw), float(vh)), buf, QRectF(0.0, 0.0, float(pw), float(ph)))
        p.restore()


def draw_overlay(view, p: QPainter, rect: QRectF, is_player: bool):
    """Draw Night Mode tint, raycasted dynamic light glows, and Fog of War onto the map foreground."""
    if Vision.night:
        p.fillRect(rect, QColor(10, 20, 70, 130 if is_player else 95))

    if Vision.light_glows:
        p.save()
        p.setPen(Qt.NoPen)
        alpha_core = 92 if Vision.night else 44
        alpha_mid = 42 if Vision.night else 18
        for lpath, lcol, lc, lR in Vision.light_glows:
            if not lpath.controlPointRect().intersects(rect):
                continue
            grad = QRadialGradient(lc, lR)
            c0 = QColor(lcol)
            c0.setAlpha(alpha_core)
            c1 = QColor(lcol)
            c1.setAlpha(alpha_mid)
            c2 = QColor(lcol)
            c2.setAlpha(0)
            grad.setColorAt(0.0, c0)
            grad.setColorAt(0.55, c1)
            grad.setColorAt(1.0, c2)
            p.fillPath(lpath, QBrush(grad))
        p.restore()

    if not Vision.fog_on or not (is_player or Vision.show_on_dm):
        return

    if is_player:
        fog = Vision.fog_alpha
        mem = int(fog * 150 / 255)
        top = int(round(255 * (1 - (1 - fog / 255) / (1 - mem / 255))))
    else:
        fog, mem, top = 100, 60, 100

    show_holes = Vision.visible_paths + Vision.extra_paths
    _draw_combined_fog(p, view, is_player, fog, mem, top, show_holes)

    if is_player and Vision.players == 0 and Vision.visible.isEmpty():
        p.save()
        p.resetTransform()
        p.setPen(QColor("#9ca3af"))
        p.drawText(
            view.viewport().rect(),
            Qt.AlignCenter,
            "No player tokens yet.\nMark a token as a Player token to give the party vision.",
        )
        p.restore()

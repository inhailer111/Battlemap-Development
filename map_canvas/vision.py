import math
from PySide6.QtCore import Qt, QPointF, QRectF, QLineF
from PySide6.QtGui import QBrush, QColor, QPainterPath, QPolygonF, QRadialGradient
from core.config import UNITS_PER_FT, Floors
from map_canvas.canvas_items import (
    TokenItem, BuildingItem, FenceItem, DoorWallItem, PropItem, StrokeItem, RevealItem,
)

# ----------------------------------------------------------------------------- vision / fog of war
class Vision:
    night = False
    fog_on = True
    show_on_dm = True
    fog_alpha = 140
    remember = True
    day_ft, night_ft = 200, 40
    players = 0
    visible = QPainterPath()
    visible_bbox = QRectF()
    show = QPainterPath()
    seen = QPainterPath()
    explored = QPainterPath()
    explored_polys = []
    last_pos = {}
    seen_owners = set()
    light_glows = []  # list of (QPainterPath, QColor, QPointF, float)
    shown_ids = set()


def vision_range_ft(tok):
    return max(10, (Vision.night_ft if Vision.night else Vision.day_ft) + tok.vision_mod)


def poly_path(pts):
    path = QPainterPath()
    path.addPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))
    path.closeSubpath()
    return path


def reset_explored(polys=()):
    Vision.explored = QPainterPath()
    Vision.explored_polys = []
    Vision.last_pos = {}
    Vision.seen_owners = set()
    for flat in polys:
        pts = [(flat[i], flat[i + 1]) for i in range(0, len(flat) - 1, 2)]
        Vision.explored_polys.append(pts)
        Vision.explored = Vision.explored.united(poly_path(pts))

def _carve_openings_from_edge(x1, y1, x2, y2, openings, tol=15.0):
    """Subtract open doors and windows from a building perimeter edge so rays pass through them."""
    dx, dy = x2 - x1, y2 - y1
    edge_len = math.hypot(dx, dy)
    if edge_len < 1e-6 or not openings:
        return [(x1, y1, x2, y2)]
    ux, uy = dx / edge_len, dy / edge_len
    cuts = []
    for ox1, oy1, ox2, oy2 in openings:
        # Distance from opening endpoints to the line of this building edge
        d1 = abs((ox1 - x1) * uy - (oy1 - y1) * ux)
        d2 = abs((ox2 - x1) * uy - (oy2 - y1) * ux)
        if d1 > tol or d2 > tol:
            continue
        t1 = (ox1 - x1) * ux + (oy1 - y1) * uy
        t2 = (ox2 - x1) * ux + (oy2 - y1) * uy
        lo, hi = min(t1, t2) - 2.0, max(t1, t2) + 2.0
        if hi <= 0.0 or lo >= edge_len:
            continue
        cuts.append((max(0.0, lo), min(edge_len, hi)))
    if not cuts:
        return [(x1, y1, x2, y2)]
    cuts.sort()
    merged = [cuts[0]]
    for lo, hi in cuts[1:]:
        plo, phi = merged[-1]
        if lo <= phi + 1.0:
            merged[-1] = (plo, max(phi, hi))
        else:
            merged.append((lo, hi))
    segs = []
    cur = 0.0
    for lo, hi in merged:
        if lo - cur > 1.0:
            segs.append((x1 + ux * cur, y1 + uy * cur, x1 + ux * lo, y1 + uy * lo))
        cur = max(cur, hi)
    if edge_len - cur > 1.0:
        segs.append((x1 + ux * cur, y1 + uy * cur, x2, y2))
    return segs


def wall_segments(item, openings=()):
    if isinstance(item, BuildingItem):
        if item.has_player_inside:
            return None
        c0, c1, c2, c3 = item.world_corners()
        edges = [
            (c0[0], c0[1], c1[0], c1[1]),
            (c1[0], c1[1], c2[0], c2[1]),
            (c2[0], c2[1], c3[0], c3[1]),
            (c3[0], c3[1], c0[0], c0[1]),
        ]
        out = []
        for ex1, ey1, ex2, ey2 in edges:
            out.extend(_carve_openings_from_edge(ex1, ey1, ex2, ey2, openings))
        return out
    elif isinstance(item, FenceItem) and item.style != "Wood":
        pts = [(p.x() + item.pos().x(), p.y() + item.pos().y()) for p in item.pts]
    elif isinstance(item, DoorWallItem) and item.blocks_vision():
        pts = [(p.x() + item.pos().x(), p.y() + item.pos().y()) for p in item.pts]
    else:
        return None
    return [(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1]) for i in range(len(pts) - 1)]


def segs_near(segs, c, R):
    xs = [v for s in segs for v in (s[0], s[2])]
    ys = [v for s in segs for v in (s[1], s[3])]
    return min(xs) <= c.x() + R and max(xs) >= c.x() - R and min(ys) <= c.y() + R and max(ys) >= c.y() - R


def visibility_polygon(cx, cy, R, walls):
    R2 = R * R
    # Precompute segment deltas & AABBs once outside the ray loop
    segs = []
    two_pi = 2.0 * math.pi
    seen_q = set()
    angles = []
    raw_seg_count = sum(len(s) for s, _ in walls)
    # Use corner rays for crisp shadows up to moderate density; smooth 120-ray sweep in mega-dense blocks
    cast_corners = raw_seg_count < 160
    base_rays = 72 if cast_corners else 120
    for i in range(base_rays):
        a = two_pi * i / base_rays
        q = int(a * 5000.0)
        if q not in seen_q:
            seen_q.add(q)
            angles.append(a)

    for segments, owner in walls:
        for x1, y1, x2, y2 in segments:
            # Skip segments completely outside the vision circle AABB
            minx = x1 if x1 < x2 else x2
            maxx = x2 if x1 < x2 else x1
            miny = y1 if y1 < y2 else y2
            maxy = y2 if y1 < y2 else y1
            if maxx < cx - R or minx > cx + R or maxy < cy - R or miny > cy + R:
                continue
            segs.append((x1, y1, x2 - x1, y2 - y1, minx - cx, maxx - cx, miny - cy, maxy - cy, owner))
            if cast_corners:
                for x, y in ((x1, y1), (x2, y2)):
                    dxp, dyp = x - cx, y - cy
                    if dxp * dxp + dyp * dyp <= R2:
                        a0 = math.atan2(dyp, dxp)
                        for a in ((a0 - 1e-4) % two_pi, a0 % two_pi, (a0 + 1e-4) % two_pi):
                            q = int(a * 5000.0)
                            if q not in seen_q:
                                seen_q.add(q)
                                angles.append(a)

    angles.sort()
    pts, hits = [], set()
    cos_fn, sin_fn = math.cos, math.sin
    for a in angles:
        dx, dy = cos_fn(a), sin_fn(a)
        best, owner_hit = R, None
        for x1, y1, sx, sy, minx, maxx, miny, maxy, owner in segs:
            # Fast half-space rejection before division
            if dx > 0.0:
                if maxx < 0.0:
                    continue
            elif dx < 0.0:
                if minx > 0.0:
                    continue
            if dy > 0.0:
                if maxy < 0.0:
                    continue
            elif dy < 0.0:
                if miny > 0.0:
                    continue
            den = dx * sy - dy * sx
            if -1e-12 < den < 1e-12:
                continue
            rx, ry = x1 - cx, y1 - cy
            t = (rx * sy - ry * sx) / den
            if 1e-6 < t < best:
                u = (rx * dy - ry * dx) / den
                if -1e-9 <= u <= 1.000000001:
                    best, owner_hit = t, owner
        if owner_hit is not None:
            hits.add(owner_hit)
        pts.append((cx + dx * best, cy + dy * best))
    return pts, hits


def visibility_cone_polygon(cx, cy, R, facing_deg, cone_deg, walls):
    """Raycast a directional flashlight/headlamp cone occluded by walls & closed doors."""
    if cone_deg >= 359.0:
        return visibility_polygon(cx, cy, R, walls)
    half_rad = math.radians(max(5.0, min(179.0, cone_deg * 0.5)))
    center_rad = math.radians(facing_deg % 360.0)
    R2 = R * R
    segs = []
    rel_angles = []
    steps = max(18, int(cone_deg / 3.0))
    for i in range(steps + 1):
        rel_angles.append(-half_rad + (2.0 * half_rad) * (i / steps))

    for segments, owner in walls:
        for x1, y1, x2, y2 in segments:
            minx = x1 if x1 < x2 else x2
            maxx = x2 if x1 < x2 else x1
            miny = y1 if y1 < y2 else y2
            maxy = y2 if y1 < y2 else y1
            if maxx < cx - R or minx > cx + R or maxy < cy - R or miny > cy + R:
                continue
            segs.append((x1, y1, x2 - x1, y2 - y1, minx - cx, maxx - cx, miny - cy, maxy - cy, owner))
            for x, y in ((x1, y1), (x2, y2)):
                dxp, dyp = x - cx, y - cy
                if dxp * dxp + dyp * dyp <= R2:
                    a0 = math.atan2(dyp, dxp)
                    da = (a0 - center_rad + math.pi) % (2.0 * math.pi) - math.pi
                    if -half_rad <= da <= half_rad:
                        for off in (-1e-4, 0.0, 1e-4):
                            ra = da + off
                            if -half_rad <= ra <= half_rad:
                                rel_angles.append(ra)

    rel_angles.sort()
    pts = [(cx, cy)]
    hits = set()
    cos_fn, sin_fn = math.cos, math.sin
    for ra in rel_angles:
        a = center_rad + ra
        dx, dy = cos_fn(a), sin_fn(a)
        best, owner_hit = R, None
        for x1, y1, sx, sy, minx, maxx, miny, maxy, owner in segs:
            if dx > 0.0:
                if maxx < 0.0:
                    continue
            elif dx < 0.0:
                if minx > 0.0:
                    continue
            if dy > 0.0:
                if maxy < 0.0:
                    continue
            elif dy < 0.0:
                if miny > 0.0:
                    continue
            den = dx * sy - dy * sx
            if -1e-12 < den < 1e-12:
                continue
            rx, ry = x1 - cx, y1 - cy
            t = (rx * sy - ry * sx) / den
            if 1e-6 < t < best:
                u = (rx * dy - ry * dx) / den
                if -1e-9 <= u <= 1.000000001:
                    best, owner_hit = t, owner
        if owner_hit is not None:
            hits.add(owner_hit)
        pts.append((cx + dx * best, cy + dy * best))
    return pts, hits


def owner_shape(owner):
    if isinstance(owner, BuildingItem):
        return poly_path(owner.world_corners())
    return owner.shape().translated(owner.pos())


def hidden_in_fog(item):
    if not Vision.fog_on:
        return False
    if isinstance(item, BuildingItem):
        if getattr(item, "has_player_inside", False):
            return False
        return id(item) not in Vision.shown_ids
    if isinstance(item, FenceItem) and item.style != "Wood":
        return id(item) not in Vision.shown_ids
    sbr = item.sceneBoundingRect()
    if isinstance(item, (PropItem, DoorWallItem)):
        scene = item.scene()
        if scene is not None:
            ipos = sbr.center()
            # Spatial BSP-tree point query (checks ~1-3 items instead of ALL items in the scene!)
            for b in scene.items(QRectF(ipos.x() - 1.0, ipos.y() - 1.0, 2.0, 2.0)):
                if isinstance(b, BuildingItem) and b.contains_scene_point(ipos):
                    if getattr(b, "has_player_inside", False):
                        return False
                    if Vision.visible_bbox.isEmpty() or not Vision.visible_bbox.intersects(sbr):
                        return True
                    return not Vision.visible.intersects(sbr)
        return not Vision.show.intersects(sbr)
    if isinstance(item, (StrokeItem, FenceItem)):
        return not Vision.show.intersects(sbr)
    return False


def record_explored(tok, c, R, pts, hits):
    last = Vision.last_pos.get(id(tok))
    if last is not None and QLineF(last, c).length() < R / 2:
        return
    if len(Vision.explored_polys) >= 400:
        return
    Vision.last_pos[id(tok)] = QPointF(c)
    simple = pts[::3] if len(pts) > 60 else pts
    Vision.explored_polys.append(simple)
    Vision.explored = Vision.explored.united(poly_path(simple))
    for owner in hits:
        if isinstance(owner, BuildingItem) and id(owner) not in Vision.seen_owners:
            Vision.seen_owners.add(id(owner))
            box = owner.world_corners()
            Vision.explored_polys.append(box)
            Vision.explored = Vision.explored.united(poly_path(box))


def _gather_near_walls(scene, active_floor, c, R, seg_cache):
    pad = R + 120.0
    qrect = QRectF(c.x() - pad, c.y() - pad, pad * 2.0, pad * 2.0)
    nearby_items = scene.items(qrect)
    openings = []
    candidates = []
    for it in nearby_items:
        if getattr(it, "floor", "1F") != active_floor:
            continue
        if isinstance(it, DoorWallItem):
            if not it.blocks_vision():
                pos = it.pos()
                pts = [(p.x() + pos.x(), p.y() + pos.y()) for p in it.pts]
                for i in range(len(pts) - 1):
                    openings.append((pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1]))
            else:
                candidates.append(it)
        elif isinstance(it, (BuildingItem, FenceItem)):
            candidates.append(it)

    near_walls = []
    for it in candidates:
        iid = id(it)
        segs = seg_cache.get(iid)
        if segs is None:
            segs = wall_segments(it, openings) or ()
            seg_cache[iid] = segs
        if segs and segs_near(segs, c, R):
            near_walls.append((segs, it))
    return near_walls


def update_vision(scene):
    # Collect player tokens, light-carrying tokens, and manual reveal shapes on the active floor
    active_floor = Floors.active
    tokens, lights, reveals = [], [], []
    for it in scene.items():
        if getattr(it, "floor", "1F") != active_floor:
            continue
        if isinstance(it, TokenItem):
            if it.player:
                tokens.append(it)
            if getattr(it, "light_ft", 0) > 0:
                lights.append(it)
        elif isinstance(it, RevealItem):
            reveals.append(it)
    Vision.players = len(tokens)
    Vision.light_glows = []
    seg_cache = {}

    # Always compute raycasted dynamic light glows (flashlights, torches, campfires, flares)
    light_polys = []
    for ltok in lights:
        lc = ltok.center()
        lR = float(ltok.light_ft) * UNITS_PER_FT
        l_walls = _gather_near_walls(scene, active_floor, lc, lR, seg_cache)
        cone = int(getattr(ltok, "light_cone", 360) or 360)
        facing = float(getattr(ltok, "facing", 0.0) or 0.0)
        lpts, lhits = visibility_cone_polygon(lc.x(), lc.y(), lR, facing, cone, l_walls)
        lpath = poly_path(lpts)
        Vision.light_glows.append((lpath, QColor(ltok.light_color), lc, lR))
        light_polys.append((ltok, lpts, lhits, lc, lR))

    if not Vision.fog_on or (not tokens and not reveals and not lights):
        Vision.visible = QPainterPath()
        Vision.visible_bbox = QRectF()
        Vision.show = QPainterPath()
        Vision.seen = Vision.explored if Vision.remember else QPainterPath()
        Vision.shown_ids = set()
        return

    visible = QPainterPath()
    visible.setFillRule(Qt.WindingFill)
    show = QPainterPath()
    show.setFillRule(Qt.WindingFill)
    shown = set()
    for tok in tokens:
        c = tok.center()
        R = vision_range_ft(tok) * UNITS_PER_FT
        near_walls = _gather_near_walls(scene, active_floor, c, R, seg_cache)
        pts, hits = visibility_polygon(c.x(), c.y(), R, near_walls)
        visible.addPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))
        visible.closeSubpath()
        for owner in hits:
            oid = id(owner)
            if oid not in shown:
                shown.add(oid)
                show.addPath(owner_shape(owner))
        if Vision.remember:
            record_explored(tok, c, R, pts, hits)

    # Dynamic lights (torches, flares, directional tactical flashlights) pierce darkness & reveal walls/enemies
    for ltok, lpts, lhits, lc, lR in light_polys:
        visible.addPolygon(QPolygonF([QPointF(x, y) for x, y in lpts]))
        visible.closeSubpath()
        for owner in lhits:
            oid = id(owner)
            if oid not in shown:
                shown.add(oid)
                show.addPath(owner_shape(owner))
        if Vision.remember and ltok.player and len(Vision.explored_polys) < 400:
            simple = lpts[::2] if len(lpts) > 40 else lpts
            Vision.explored = Vision.explored.united(poly_path(simple))

    for r in reveals:
        area = r.area()
        area.setFillRule(Qt.WindingFill)
        visible.addPath(area)
        for it in scene.items(area.boundingRect()):
            if isinstance(it, (BuildingItem, FenceItem, DoorWallItem)):
                if area.intersects(it.sceneBoundingRect()):
                    shown.add(id(it))

    # Single C++ simplify() at the end instead of O(K) boolean path.united() calls inside the loop!
    visible_simp = visible.simplified()
    show.addPath(visible_simp)
    show_simp = show.simplified()
    Vision.visible = visible_simp
    Vision.visible_bbox = visible_simp.controlPointRect()
    Vision.show = show_simp
    if Vision.remember:
        comb = QPainterPath(Vision.explored)
        comb.setFillRule(Qt.WindingFill)
        comb.addPath(show_simp)
        Vision.seen = comb.simplified()
    else:
        Vision.seen = show_simp
    Vision.shown_ids = shown


def ring(rect, hole):
    path = QPainterPath()
    path.setFillRule(Qt.OddEvenFill)
    path.addRect(rect)
    path.addPath(hole)
    return path


def draw_overlay(view, p, rect, is_player):
    if Vision.night:
        p.fillRect(rect, QColor(10, 20, 70, 130 if is_player else 95))
    # Render soft raycasted dynamic light glows (torches, campfires, flares, directional flashlights)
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
    r, g, b = 5, 6, 10
    if is_player:
        fog = Vision.fog_alpha
        mem = int(fog * 150 / 255)
        top = int(round(255 * (1 - (1 - fog / 255) / (1 - mem / 255))))
    else:
        fog, mem, top = 100, 60, 100
    if Vision.remember:
        p.fillPath(ring(rect, Vision.show), QBrush(QColor(r, g, b, mem)))
        p.fillPath(ring(rect, Vision.seen), QBrush(QColor(r, g, b, top)))
    else:
        p.fillPath(ring(rect, Vision.show), QBrush(QColor(r, g, b, fog)))
    if is_player and Vision.players == 0 and Vision.visible.isEmpty():
        p.save()
        p.resetTransform()
        p.setPen(QColor("#9ca3af"))
        p.drawText(view.viewport().rect(), Qt.AlignCenter,
                   "No player tokens yet.\nMark a token as a Player token to give the party vision.")
        p.restore()



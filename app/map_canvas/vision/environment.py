"""Environment occlusion & visibility interaction rules (buildings, doors, windows, fences, fog culling)."""
import math
from PySide6.QtCore import QRectF
from map_canvas.canvas_items import (
    BuildingItem, DoorWallItem, FenceItem, PropItem, StrokeItem,
)
from map_canvas.vision.raycast import segs_near
from map_canvas.vision.state import (
    Vision, normalize_path_cw, poly_path, rect_intersects_paths,
)


def _carve_openings_from_edge(x1, y1, x2, y2, openings, tol=15.0):
    """Subtract open doors and windows from a building perimeter edge so rays pass through them."""
    dx, dy = x2 - x1, y2 - y1
    edge_len = math.hypot(dx, dy)
    if edge_len < 1e-6 or not openings:
        return [(x1, y1, x2, y2)]
    ux, uy = dx / edge_len, dy / edge_len
    cuts = []
    for ox1, oy1, ox2, oy2 in openings:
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
    """Extract vision-blocking wall segments for a BuildingItem, opaque FenceItem, or closed DoorWallItem."""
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
        if not openings:
            return edges
        # Pre-filter openings by AABB proximity to this building (~98% skip rate!)
        bminx = min(c0[0], c1[0], c2[0], c3[0]) - 18.0
        bmaxx = max(c0[0], c1[0], c2[0], c3[0]) + 18.0
        bminy = min(c0[1], c1[1], c2[1], c3[1]) - 18.0
        bmaxy = max(c0[1], c1[1], c2[1], c3[1]) + 18.0
        local_openings = []
        for op in openings:
            ox1, oy1, ox2, oy2 = op[0], op[1], op[2], op[3]
            if (ox1 if ox1 > ox2 else ox2) < bminx or (ox1 if ox1 < ox2 else ox2) > bmaxx:
                continue
            if (oy1 if oy1 > oy2 else oy2) < bminy or (oy1 if oy1 < oy2 else oy2) > bmaxy:
                continue
            local_openings.append((ox1, oy1, ox2, oy2))
        if not local_openings:
            return edges
        out = []
        for ex1, ey1, ex2, ey2 in edges:
            out.extend(_carve_openings_from_edge(ex1, ey1, ex2, ey2, local_openings))
        return out
    if isinstance(item, FenceItem) and item.style != "Wood":
        pos = item.pos()
        px, py = pos.x(), pos.y()
        pts = [(p.x() + px, p.y() + py) for p in item.pts]
    elif isinstance(item, DoorWallItem) and item.blocks_vision():
        pos = item.pos()
        px, py = pos.x(), pos.y()
        pts = [(p.x() + px, p.y() + py) for p in item.pts]
    else:
        return None
    return [(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1]) for i in range(len(pts) - 1)]


def query_walls_from_index(wall_candidates, openings, c, R: float, seg_cache: dict):
    """Fast AABB query against pre-collected active-floor walls & openings (zero Qt scene.items calls)."""
    cx = c.x() if hasattr(c, "x") else c[0]
    cy = c.y() if hasattr(c, "y") else c[1]
    lo_x, hi_x = cx - R, cx + R
    lo_y, hi_y = cy - R, cy + R
    near_walls = []
    for x0, y0, x1, y1, it in wall_candidates:
        if x1 < lo_x or x0 > hi_x or y1 < lo_y or y0 > hi_y:
            continue
        iid = id(it)
        segs = seg_cache.get(iid)
        if segs is None:
            segs = wall_segments(it, openings) or ()
            seg_cache[iid] = segs
        if segs:
            near_walls.append((segs, it))
    return near_walls


def gather_environment_walls(scene, active_floor: str, c, R: float):
    """Spatially query active-floor walls, buildings, fences, and carved door/window openings around (c, R).

    Uses a per-query local openings list so small light queries can never poison larger player vision queries.
    """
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
        segs = wall_segments(it, openings) or ()
        if segs and segs_near(segs, c, R):
            near_walls.append((segs, it))
    return near_walls


def owner_shape(owner):
    """Return a CW-wound reveal shape for an illuminated building, fence, or door/wall."""
    if isinstance(owner, BuildingItem):
        return poly_path(owner.world_corners())
    return normalize_path_cw(owner.shape().translated(owner.pos()))


def hidden_in_fog(item) -> bool:
    """Return True if `item` should be hidden from the Player Screen by Fog of War (O(1) cached per vision version)."""
    if not Vision.fog_on:
        return False
    cache = Vision._fog_hide_cache
    iid = id(item)
    cached = cache.get(iid)
    if cached is not None:
        return cached

    res = False
    if isinstance(item, BuildingItem):
        res = (not getattr(item, "has_player_inside", False)) and (iid not in Vision.shown_ids)
    elif isinstance(item, FenceItem) and item.style != "Wood":
        res = iid not in Vision.shown_ids
    elif isinstance(item, (PropItem, DoorWallItem)):
        sbr = item.sceneBoundingRect()
        # Fast AABB early-out: if completely outside both visible & explored/extra regions, skip building lookup!
        in_vis_bbox = (not Vision.visible_bbox.isEmpty()) and Vision.visible_bbox.intersects(sbr)
        if not in_vis_bbox and not Vision.extra_paths:
            cache[iid] = True
            return True
        ipos = sbr.center()
        px, py = ipos.x(), ipos.y()
        inside_building = False
        b_list = Vision._active_buildings
        if b_list is not None and len(b_list) <= 96:
            for bx0, by0, bx1, by1, b in b_list:
                if bx0 <= px <= bx1 and by0 <= py <= by1 and b.contains_scene_point(ipos):
                    inside_building = True
                    if getattr(b, "has_player_inside", False):
                        res = False
                    elif not in_vis_bbox:
                        res = True
                    else:
                        res = not rect_intersects_paths(sbr, Vision.visible_paths)
                    break
        else:
            scene = item.scene()
            if scene is not None:
                for b in scene.items(QRectF(px - 1.0, py - 1.0, 2.0, 2.0)):
                    if isinstance(b, BuildingItem) and b.contains_scene_point(ipos):
                        inside_building = True
                        if getattr(b, "has_player_inside", False):
                            res = False
                        elif not in_vis_bbox:
                            res = True
                        else:
                            res = not rect_intersects_paths(sbr, Vision.visible_paths)
                        break
        if not inside_building:
            vis_hit = in_vis_bbox and rect_intersects_paths(sbr, Vision.visible_paths)
            res = not (vis_hit or rect_intersects_paths(sbr, Vision.extra_paths))
    elif isinstance(item, (StrokeItem, FenceItem)):
        sbr = item.sceneBoundingRect()
        vis_hit = (not Vision.visible_bbox.isEmpty()) and Vision.visible_bbox.intersects(sbr) and rect_intersects_paths(sbr, Vision.visible_paths)
        res = not (vis_hit or rect_intersects_paths(sbr, Vision.extra_paths))

    cache[iid] = res
    return res

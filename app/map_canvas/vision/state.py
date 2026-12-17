"""Player vision radius calculation, polygon winding normalization, and explored memory state.

IMPORTANT: Never call Qt's QPathClipper boolean operations (.united / .subtracted / .simplified)
on visibility polygons + touching building boxes — Qt's clipper degenerates on coincident edges
and can drop the player's vision polygon. All combined paths here use strictly CW-wound subpaths
with Qt.WindingFill (pure additive .addPath) and exact per-polygon lists for culling & rendering.
"""
from PySide6.QtCore import Qt, QPointF, QRectF, QLineF
from PySide6.QtGui import QPainterPath, QPolygonF


class Vision:
    """Shared vision radius, lighting, and fog-of-war state."""
    night = False
    fog_on = True
    show_on_dm = True
    fog_alpha = 140
    remember = True
    day_ft, night_ft = 200, 40
    players = 0

    # Additive Qt.WindingFill paths (all subpaths strictly CW — zero QPathClipper calls!)
    visible = QPainterPath()
    visible_bbox = QRectF()
    show = QPainterPath()
    seen = QPainterPath()
    explored = QPainterPath()

    # Exact individual (QPainterPath, QRectF) polygon lists for DestinationOut fog masking & culling
    visible_paths = []
    extra_paths = []
    explored_paths = []
    explored_polys = []

    last_pos = {}
    last_range = {}
    last_light_state = {}
    seen_owners = set()
    light_glows = []  # list of (QPainterPath, QColor, QPointF, float)
    shown_ids = set()

    # Active-floor building AABB cache populated once per update_vision for O(1) hidden_in_fog checks
    _active_buildings = []
    # Per-token raycast cache keyed by wall-environment signature so stationary players/lights skip raycasting
    _raycast_env_sig = None
    _raycast_cache = {}
    _light_raycast_cache = {}

    # Generation counter & per-vision-frame item-cull cache for O(1) Player Screen paint checks
    version = 0
    _fog_hide_cache = {}
    _last_vision_sig = None

    @classmethod
    def bump_version(cls):
        cls.version += 1
        cls._fog_hide_cache.clear()


def vision_range_ft(tok) -> float:
    """Compute a player token's effective vision radius in feet (minimum 10 ft)."""
    base = Vision.night_ft if Vision.night else Vision.day_ft
    return max(10.0, float(base) + float(getattr(tok, "vision_mod", 0) or 0))


def normalize_polygon_cw(pts):
    """Ensure polygon vertices have consistent positive signed area (+1 winding in Qt coords)."""
    if len(pts) < 3:
        return list(pts)
    area2 = 0.0
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        area2 += (x1 * y2 - x2 * y1)
    if area2 < 0.0:
        return list(reversed(pts))
    return list(pts)


def poly_path(pts) -> QPainterPath:
    """Create a closed, CW-wound QPainterPath from a list of (x, y) tuples."""
    path = QPainterPath()
    path.setFillRule(Qt.WindingFill)
    norm = normalize_polygon_cw(pts)
    if len(norm) >= 3:
        path.addPolygon(QPolygonF([QPointF(x, y) for x, y in norm]))
        path.closeSubpath()
    return path


def normalize_path_cw(src: QPainterPath) -> QPainterPath:
    """Convert any QPainterPath into strictly CW-wound WindingFill subpaths (no clipper)."""
    out = QPainterPath()
    out.setFillRule(Qt.WindingFill)
    if src is None or src.isEmpty():
        return out
    for poly in src.toSubpathPolygons():
        pts = [(pt.x(), pt.y()) for pt in poly]
        if len(pts) >= 3:
            norm = normalize_polygon_cw(pts)
            out.addPolygon(QPolygonF([QPointF(x, y) for x, y in norm]))
            out.closeSubpath()
    return out


def _append_explored_poly(pts):
    if len(pts) < 3:
        return
    p = poly_path(pts)
    if p.isEmpty():
        return
    Vision.explored_polys.append(pts)
    Vision.explored_paths.append((p, p.controlPointRect()))
    Vision.explored.setFillRule(Qt.WindingFill)
    Vision.explored.addPath(p)


def reset_explored(polys=()):
    """Clear (or restore from saved map JSON) the explored fog-of-war memory."""
    Vision.explored = QPainterPath()
    Vision.explored.setFillRule(Qt.WindingFill)
    Vision.explored_paths = []
    Vision.explored_polys = []
    Vision.last_pos = {}
    Vision.last_range = {}
    Vision.last_light_state = {}
    Vision.seen_owners = set()
    Vision._last_vision_sig = None
    for flat in polys:
        pts = [(flat[i], flat[i + 1]) for i in range(0, len(flat) - 1, 2)]
        _append_explored_poly(pts)
    Vision.bump_version()


def record_explored(tok, c: QPointF, R: float, pts, hits):
    """Record a player token's visible area into persistent explored memory."""
    from map_canvas.canvas_items import BuildingItem

    tid = id(tok)
    last = Vision.last_pos.get(tid)
    prev_r = Vision.last_range.get(tid, 0.0)
    # Re-record if the token moved meaningfully OR if its vision radius grew!
    if last is not None and QLineF(last, c).length() < R * 0.45 and R <= prev_r + 1.0:
        return
    if len(Vision.explored_polys) >= 400:
        return
    Vision.last_pos[tid] = QPointF(c)
    Vision.last_range[tid] = float(R)
    simple = pts[::3] if len(pts) > 60 else pts
    _append_explored_poly(simple)
    for owner in hits:
        if isinstance(owner, BuildingItem) and id(owner) not in Vision.seen_owners:
            Vision.seen_owners.add(id(owner))
            _append_explored_poly(owner.world_corners())


def record_explored_light(ltok, c: QPointF, R: float, facing: float, cone: int, pts):
    """Record a player-carried light's illuminated area into explored memory only when moved/rotated/enlarged."""
    if not ltok.player or len(Vision.explored_polys) >= 400:
        return
    tid = id(ltok)
    prev = Vision.last_light_state.get(tid)
    if prev is not None:
        last_c, last_r, last_facing, last_cone = prev
        moved = QLineF(last_c, c).length() >= R * 0.45
        grew = R > last_r + 1.0 or cone > last_cone + 1
        ang_diff = abs(((facing - last_facing + 180.0) % 360.0) - 180.0) if cone < 359 else 0.0
        rotated = ang_diff >= 22.0
        if not (moved or grew or rotated):
            return
    Vision.last_light_state[tid] = (QPointF(c), float(R), float(facing), int(cone))
    simple = pts[::2] if len(pts) > 40 else pts
    _append_explored_poly(simple)


def rect_intersects_paths(sbr: QRectF, path_list) -> bool:
    """Fast AABB-accelerated intersection test against a list of (QPainterPath, QRectF)."""
    for path, bbox in path_list:
        if bbox.intersects(sbr) and path.intersects(sbr):
            return True
    return False

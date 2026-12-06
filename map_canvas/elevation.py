"""Automatic 4-layer elevation, mountain/cliff heightfield, 3D measurement, and 2D contour engine.

Layer 1: Deterministic biome-adaptive terrain height from World.elevation(x, y) + seeded local noise
         (gentle undulations in valleys/plains, terraced bluffs in foothills, craggy 25-80+ ft cliffs in mountains).
Layer 2: Automatic heights for buildings, floors, walls, fences, and flying/climbing token altitude.
Layer 3: Sparse GM sculpt overrides (Smooth Hill, Cliff Plateau, Walkable Ramp) stored only where edited.
Layer 4: Fast cached 2D topographic contour lines & cartographic cliff hachures.
"""
import math
from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from core.config import UNITS_PER_FT, Floors
from core.math_utils import measure_distance_ft


DEFAULT_BUILDING_HEIGHT_FT = {
    "house": 12.0,
    "cottage": 10.0,
    "duplex": 18.0,
    "apartments": 30.0,
    "hab": 16.0,
    "shop": 14.0,
    "market": 15.0,
    "clinic": 16.0,
    "pharmacy": 14.0,
    "medbay": 16.0,
    "police": 18.0,
    "gun_shop": 14.0,
    "fire_station": 20.0,
    "hardware": 16.0,
    "gas_station": 12.0,
    "smith": 14.0,
    "relay": 24.0,
    "inn": 22.0,
    "tavern": 18.0,
    "hall": 22.0,
    "shrine": 20.0,
    "barn": 18.0,
    "granary": 24.0,
    "warehouse": 22.0,
    "depot": 20.0,
    "bunker": 10.0,
    "hangar": 26.0,
}

FLOOR_ELEVATION_FT = {
    "B1": -10.0,
    "1F": 0.0,
    "2F": 10.0,
    "3F": 20.0,
    "Roof": 25.0,
}


class Elevation:
    """Shared elevation display settings and sparse GM terrain sculpt overrides."""
    show_contours = True
    overrides = {}  # {(gx, gy): float_delta_ft} on 5 ft grid cells
    version = 0

    @classmethod
    def bump(cls):
        cls.version += 1

    @classmethod
    def clear_overrides(cls):
        cls.overrides = {}
        cls.version += 1

    @classmethod
    def serialize_overrides(cls):
        return [[gx, gy, round(float(d), 2)] for (gx, gy), d in cls.overrides.items() if abs(d) > 0.05]

    @classmethod
    def load_overrides(cls, items):
        cls.overrides = {}
        for row in (items or []):
            if len(row) >= 3:
                cls.overrides[(int(row[0]), int(row[1]))] = float(row[2])
        cls.version += 1


# ----------------------------------------------------------------------------- deterministic value/fbm noise
def _hash2(ix: int, iy: int, seed: int) -> float:
    n = (ix * 374761393 + iy * 668265263 + seed * 1442695041) & 0xFFFFFFFF
    n = ((n ^ (n >> 13)) * 1274126177) & 0xFFFFFFFF
    n = (n ^ (n >> 16)) & 0xFFFFFFFF
    return n / 4294967296.0


def _vnoise(x: float, y: float, seed: int) -> float:
    ix = math.floor(x)
    iy = math.floor(y)
    fx = x - ix
    fy = y - iy
    ux = fx * fx * (3.0 - 2.0 * fx)
    uy = fy * fy * (3.0 - 2.0 * fy)
    a = _hash2(ix, iy, seed)
    b = _hash2(ix + 1, iy, seed)
    c = _hash2(ix, iy + 1, seed)
    d = _hash2(ix + 1, iy + 1, seed)
    return a + (b - a) * ux + (c - a) * uy + (a - b - c + d) * ux * uy


def _fbm(x: float, y: float, seed: int, octaves: int = 3) -> float:
    val = 0.0
    amp = 0.5
    freq = 1.0
    norm = 0.0
    for i in range(octaves):
        val += _vnoise(x * freq, y * freq, seed + i * 97) * amp
        norm += amp
        amp *= 0.5
        freq *= 2.03
    return val / max(norm, 1e-6)


def _ridged(x: float, y: float, seed: int, octaves: int = 3) -> float:
    """Ridged multifractal noise for craggy mountain cliffs & escarpments (0..1)."""
    val = 0.0
    amp = 0.55
    freq = 1.0
    norm = 0.0
    for i in range(octaves):
        n = 1.0 - abs(_vnoise(x * freq, y * freq, seed + 511 + i * 131) * 2.0 - 1.0)
        val += (n * n) * amp
        norm += amp
        amp *= 0.48
        freq *= 2.1
    return val / max(norm, 1e-6)


def _smooth_terrace(h: float, step: float, sharpness: float) -> float:
    """Blend between smooth slope (sharpness=0) and sheer stepped cliff terraces (sharpness->1)."""
    if sharpness <= 0.01 or step <= 0.1:
        return h
    k = h / step
    base = math.floor(k)
    f = k - base
    # S-curve pushes fractional values toward 0 and 1, creating flat ledges + sheer vertical cliff jumps!
    p = 1.0 + sharpness * 5.0
    if f < 0.5:
        sf = 0.5 * ((2.0 * f) ** p)
    else:
        sf = 1.0 - 0.5 * ((2.0 * (1.0 - f)) ** p)
    return (base + sf) * step


def _override_at_ft(x_ft: float, y_ft: float) -> float:
    ov = Elevation.overrides
    if not ov:
        return 0.0
    gx = x_ft / 5.0
    gy = y_ft / 5.0
    ix = math.floor(gx)
    iy = math.floor(gy)
    fx = gx - ix
    fy = gy - iy
    v00 = ov.get((ix, iy), 0.0)
    v10 = ov.get((ix + 1, iy), 0.0)
    v01 = ov.get((ix, iy + 1), 0.0)
    v11 = ov.get((ix + 1, iy + 1), 0.0)
    if v00 == 0.0 and v10 == 0.0 and v01 == 0.0 and v11 == 0.0:
        return 0.0
    return (v00 * (1.0 - fx) + v10 * fx) * (1.0 - fy) + (v01 * (1.0 - fx) + v11 * fx) * fy


def base_terrain_ft(x_ft: float, y_ft: float, world=None) -> float:
    """Evaluate continuous deterministic ground elevation in feet at world coordinate (x_ft, y_ft)."""
    ov = _override_at_ft(x_ft, y_ft)
    if world is None:
        return ov

    seed = int(getattr(world, "seed", 42))
    has_elev = hasattr(world, "elevation") and callable(world.elevation)
    e = float(world.elevation(x_ft, y_ft)) if has_elev else 0.0

    # Deep water / shoreline carving
    if e < -0.42:
        depth = max(-20.0, (e + 0.42) * 30.0)
        return depth + ov

    # Macro altitude base (so mountains sit genuinely higher than valleys in world coordinates)
    macro_ft = max(0.0, (e + 0.42) * 180.0)

    # Local tactical hills & crags (wavelength ~85 ft)
    local_n = (_fbm(x_ft / 95.0, y_ft / 95.0, seed + 19, octaves=3) - 0.5) * 2.0
    detail_n = (_vnoise(x_ft / 34.0, y_ft / 34.0, seed + 223) - 0.5) * 2.0

    if e < 0.14:
        # Plains & valleys: gentle ±6-10 ft rolling terrain
        h = macro_ft + local_n * 7.5 + detail_n * 1.8
    elif e < 0.34:
        # Foothills & river bluffs: rolling hills + terraced 15-25 ft cliff ledges
        t = (e - 0.14) / 0.20
        raw = macro_ft + local_n * (12.0 + 10.0 * t) + detail_n * 2.5
        h = _smooth_terrace(raw, 15.0, 0.38 + 0.28 * t)
    else:
        # Mountains & alpine ridges: ridged multifractal crags + dramatic 25-75+ ft sheer cliff shelves
        t = min(1.0, (e - 0.34) / 0.45)
        ridge = _ridged(x_ft / 110.0, y_ft / 110.0, seed + 71, octaves=3)
        raw = macro_ft + (ridge - 0.35) * (42.0 + 38.0 * t) + local_n * 14.0 + detail_n * 3.2
        h = _smooth_terrace(raw, 20.0, 0.58 + 0.25 * t)

    # Carve river channels if world defines rivers nearby
    rivers = getattr(world, "rivers", None)
    if rivers:
        for rv in rivers:
            bbox = rv.get("bbox") if isinstance(rv, dict) else getattr(rv, "bbox", None)
            if bbox is not None:
                if x_ft < bbox[0] - 80.0 or x_ft > bbox[2] + 80.0 or y_ft < bbox[1] - 80.0 or y_ft > bbox[3] + 80.0:
                    continue
            pts = rv.get("pts") if isinstance(rv, dict) else getattr(rv, "pts", None)
            r_w = float((rv.get("width", 18.0) if isinstance(rv, dict) else getattr(rv, "width", 18.0)) or 18.0)
            if not pts or len(pts) < 2:
                continue
            min_d2 = 1e18
            for i in range(len(pts) - 1):
                x1, y1 = pts[i]
                x2, y2 = pts[i + 1]
                dx, dy = x2 - x1, y2 - y1
                l2 = dx * dx + dy * dy
                if l2 < 1e-6:
                    d2 = (x_ft - x1) ** 2 + (y_ft - y1) ** 2
                else:
                    u = max(0.0, min(1.0, ((x_ft - x1) * dx + (y_ft - y1) * dy) / l2))
                    px, py = x1 + u * dx, y1 + u * dy
                    d2 = (x_ft - px) ** 2 + (y_ft - py) ** 2
                if d2 < min_d2:
                    min_d2 = d2
            bank_r = r_w * 1.35 + 12.0
            if min_d2 < bank_r * bank_r:
                d = math.sqrt(min_d2)
                carve = max(0.0, 1.0 - d / bank_r)
                h -= (carve * carve) * 10.0
                break

    return h + ov


def building_height_ft(b) -> float:
    """Return a building's vertical wall height in feet (custom height_ft or smart kind default)."""
    custom = float(getattr(b, "height_ft", 0.0) or 0.0)
    if custom > 0.0:
        return custom
    key = str(getattr(b, "kind", "house")).lower()
    return DEFAULT_BUILDING_HEIGHT_FT.get(key, 14.0)


def surface_elevation_ft(scene, x_u: float, y_u: float, world=None, active_floor=None, include_buildings: bool = True) -> float:
    """Return effective surface height in feet at scene coordinate (x_u, y_u) including water, roads & buildings."""
    x_ft = x_u / UNITS_PER_FT
    y_ft = y_u / UNITS_PER_FT
    h = base_terrain_ft(x_ft, y_ft, world)
    if scene is None:
        return h

    from map_canvas.canvas_items import BuildingItem, TerrainItem, RoadItem
    flr = active_floor or Floors.active
    q = QRectF(x_u - 4.0, y_u - 4.0, 8.0, 8.0)
    pt = QPointF(x_u, y_u)
    on_road = False
    in_water = False
    bld_top = None

    for it in scene.items(q):
        if (getattr(it, "floor", "1F") or "1F") != flr:
            continue
        if isinstance(it, BuildingItem) and include_buildings:
            if it.contains_scene_point(pt):
                if getattr(it, "has_player_inside", False):
                    # Inside ground/active floor of building -> floor level
                    bld_top = h + FLOOR_ELEVATION_FT.get(flr, 0.0)
                else:
                    bld_top = h + building_height_ft(it)
        elif isinstance(it, RoadItem):
            if it.shape().translated(it.pos()).contains(pt):
                on_road = True
        elif isinstance(it, TerrainItem):
            if getattr(it, "terrain", "") == "Water" and it.shape().translated(it.pos()).contains(pt):
                in_water = True

    if bld_top is not None:
        return bld_top
    if in_water and not on_road:
        return h - 5.0
    return h


def token_elevation_ft(scene, tok, world=None) -> float:
    """Return total world elevation in feet of a TokenItem (surface + floor + flying/climbing altitude)."""
    c = tok.center() if hasattr(tok, "center") else tok.pos()
    flr = getattr(tok, "floor", "1F") or "1F"
    alt = float(getattr(tok, "altitude_ft", 0.0) or 0.0)
    surf = surface_elevation_ft(scene, c.x(), c.y(), world=world, active_floor=flr, include_buildings=True)
    return surf + alt


def measure_distance_3d_ft(a: QPointF, b: QPointF, za_ft: float, zb_ft: float):
    """Return (xy_ft, dz_ft, d3_ft) between two scene points with elevations za_ft and zb_ft."""
    xy_ft = measure_distance_ft(a, b)
    dz_ft = float(zb_ft) - float(za_ft)
    d3_ft = math.hypot(xy_ft, dz_ft)
    return xy_ft, dz_ft, d3_ft


# ----------------------------------------------------------------------------- GM Terrain Sculpt Brushes
def sculpt_hill(x_ft: float, y_ft: float, delta_ft: float = 5.0, radius_sq: float = 2.6):
    """Apply a smooth Gaussian hill/dip delta around (x_ft, y_ft)."""
    cx = x_ft / 5.0
    cy = y_ft / 5.0
    ir = int(math.ceil(radius_sq)) + 1
    ix0, iy0 = int(math.floor(cx)), int(math.floor(cy))
    for gy in range(iy0 - ir, iy0 + ir + 2):
        for gx in range(ix0 - ir, ix0 + ir + 2):
            d = math.hypot(gx - cx, gy - cy)
            if d < radius_sq:
                w = math.cos((d / radius_sq) * math.pi * 0.5)
                cur = Elevation.overrides.get((gx, gy), 0.0)
                nxt = max(-100.0, min(200.0, cur + delta_ft * (w * w)))
                if abs(nxt) < 0.05:
                    Elevation.overrides.pop((gx, gy), None)
                else:
                    Elevation.overrides[(gx, gy)] = nxt
    Elevation.bump()


def sculpt_plateau(x_ft: float, y_ft: float, delta_ft: float = 15.0, radius_sq: float = 2.2):
    """Stamp a flat-topped cliff/plateau with sheer vertical drop edges."""
    cx = x_ft / 5.0
    cy = y_ft / 5.0
    ir = int(math.ceil(radius_sq)) + 1
    ix0, iy0 = int(math.floor(cx)), int(math.floor(cy))
    for gy in range(iy0 - ir, iy0 + ir + 2):
        for gx in range(ix0 - ir, ix0 + ir + 2):
            d = math.hypot(gx - cx, gy - cy)
            if d <= radius_sq:
                cur = Elevation.overrides.get((gx, gy), 0.0)
                nxt = max(-100.0, min(200.0, cur + delta_ft))
                if abs(nxt) < 0.05:
                    Elevation.overrides.pop((gx, gy), None)
                else:
                    Elevation.overrides[(gx, gy)] = nxt
    Elevation.bump()


def sculpt_ramp(x0_ft: float, y0_ft: float, x1_ft: float, y1_ft: float, world=None, width_sq: float = 1.4):
    """Carve a smooth walkable ramp/switchback connecting (x0_ft, y0_ft) to (x1_ft, y1_ft)."""
    h0 = base_terrain_ft(x0_ft, y0_ft, world)
    h1 = base_terrain_ft(x1_ft, y1_ft, world)
    gx0, gy0 = x0_ft / 5.0, y0_ft / 5.0
    gx1, gy1 = x1_ft / 5.0, y1_ft / 5.0
    dx, dy = gx1 - gx0, gy1 - gy0
    l2 = dx * dx + dy * dy
    if l2 < 0.25:
        return
    min_x = int(math.floor(min(gx0, gx1) - width_sq - 1))
    max_x = int(math.ceil(max(gx0, gx1) + width_sq + 1))
    min_y = int(math.floor(min(gy0, gy1) - width_sq - 1))
    max_y = int(math.ceil(max(gy0, gy1) + width_sq + 1))
    for gy in range(min_y, max_y + 1):
        for gx in range(min_x, max_x + 1):
            u = max(0.0, min(1.0, ((gx - gx0) * dx + (gy - gy0) * dy) / l2))
            px, py = gx0 + u * dx, gy0 + u * dy
            d = math.hypot(gx - px, gy - py)
            if d < width_sq:
                blend = 1.0 - (d / width_sq) * 0.5
                target_h = h0 + (h1 - h0) * u
                cur_base = base_terrain_ft(gx * 5.0, gy * 5.0, world) - Elevation.overrides.get((gx, gy), 0.0)
                cur_ov = Elevation.overrides.get((gx, gy), 0.0)
                wanted_ov = target_h - cur_base
                nxt = cur_ov * (1.0 - blend) + wanted_ov * blend
                Elevation.overrides[(gx, gy)] = max(-100.0, min(200.0, nxt))
    Elevation.bump()


# ----------------------------------------------------------------------------- Cached 2D Contours & Cliff Hachures
def draw_2d_contours(view, p: QPainter, vr: QRectF, z: float, world):
    """Draw subtle cached 5 ft/15 ft topographic contours & sheer cliff hachure ticks onto 2D views."""
    if not Elevation.show_contours:
        return
    if world is None and not Elevation.overrides:
        return
    # Only show tactical contours when zoomed in close enough to read 5 ft / 15 ft terrain
    if z < 0.09:
        return
    if getattr(view, "_is_navigating", False):
        return

    vp = view.viewport()
    vw, vh = vp.width(), vp.height()
    if vw <= 0 or vh <= 0:
        return

    step_ft = 10.0 if z < 0.35 else 5.0
    pad_u = 120.0 / z
    cache = getattr(view, "_contour_cache", None)
    wid = id(world) if world is not None else 0
    if cache is not None:
        c_ver, c_wid, c_z, c_rect, c_pm = cache
        if (c_ver == Elevation.version and c_wid == wid
                and abs(c_z - z) <= 1e-5 * max(1.0, z) and c_rect.contains(vr)):
            p.drawPixmap(c_rect, c_pm, QRectF(0, 0, c_pm.width(), c_pm.height()))
            return

    c_rect = vr.adjusted(-pad_u, -pad_u, pad_u, pad_u)
    cw = max(1, min(2400, int(math.ceil(c_rect.width() * z))))
    ch = max(1, min(1600, int(math.ceil(c_rect.height() * z))))
    pm = QPixmap(cw, ch)
    pm.fill(Qt.transparent)

    x0_ft = math.floor(c_rect.left() / UNITS_PER_FT / step_ft) * step_ft
    y0_ft = math.floor(c_rect.top() / UNITS_PER_FT / step_ft) * step_ft
    x1_ft = math.ceil(c_rect.right() / UNITS_PER_FT / step_ft) * step_ft
    y1_ft = math.ceil(c_rect.bottom() / UNITS_PER_FT / step_ft) * step_ft
    nx = int(round((x1_ft - x0_ft) / step_ft))
    ny = int(round((y1_ft - y0_ft) / step_ft))
    if nx <= 0 or ny <= 0 or nx * ny > 18000:
        return

    # Sample height grid
    grid = []
    for j in range(ny + 1):
        fy = y0_ft + j * step_ft
        row = [base_terrain_ft(x0_ft + i * step_ft, fy, world) for i in range(nx + 1)]
        grid.append(row)

    cp = QPainter(pm)
    cp.setRenderHint(QPainter.Antialiasing, True)
    sx = cw / c_rect.width()
    sy = ch / c_rect.height()
    ox, oy = c_rect.left(), c_rect.top()

    def to_px(fx, fy):
        return QPointF((fx * UNITS_PER_FT - ox) * sx, (fy * UNITS_PER_FT - oy) * sy)

    pen_minor = QPen(QColor(226, 232, 240, 38), 1.0)
    pen_major = QPen(QColor(248, 250, 252, 72), 1.5)
    pen_cliff = QPen(QColor(15, 23, 42, 165), 2.2)
    pen_tick = QPen(QColor(15, 23, 42, 130), 1.3)

    interval = 10.0 if step_ft >= 10.0 else 5.0
    for j in range(ny):
        fy = y0_ft + j * step_ft
        row0 = grid[j]
        row1 = grid[j + 1]
        for i in range(nx):
            fx = x0_ft + i * step_ft
            h00, h10, h01, h11 = row0[i], row0[i + 1], row1[i], row1[i + 1]
            lo = min(h00, h10, h01, h11)
            hi = max(h00, h10, h01, h11)
            span = hi - lo

            # Sheer cliff edge detection (Δh >= 10 ft across cell) -> bold dark cliff hachure!
            if span >= 10.0:
                mid_h = (lo + hi) * 0.5
                pts = _marching_cell(fx, fy, step_ft, h00, h10, h11, h01, mid_h)
                if len(pts) == 2:
                    a = to_px(pts[0][0], pts[0][1])
                    b = to_px(pts[1][0], pts[1][1])
                    cp.setPen(pen_cliff)
                    cp.drawLine(a, b)
                    # Downhill hachure tick pointing toward lower elevation
                    mx = (pts[0][0] + pts[1][0]) * 0.5
                    my = (pts[0][1] + pts[1][1]) * 0.5
                    gx_slope = (h10 + h11) - (h00 + h01)
                    gy_slope = (h01 + h11) - (h00 + h10)
                    glen = math.hypot(gx_slope, gy_slope)
                    if glen > 1e-4:
                        tx = mx - (gx_slope / glen) * (step_ft * 0.42)
                        ty = my - (gy_slope / glen) * (step_ft * 0.42)
                        cp.setPen(pen_tick)
                        cp.drawLine(to_px(mx, my), to_px(tx, ty))
                continue

            if span < 0.25:
                continue
            first_lvl = math.ceil(lo / interval) * interval
            lvl = first_lvl
            while lvl < hi:
                pts = _marching_cell(fx, fy, step_ft, h00, h10, h11, h01, lvl)
                if len(pts) == 2:
                    is_major = (abs(round(lvl / 15.0) * 15.0 - lvl) < 0.1)
                    cp.setPen(pen_major if is_major else pen_minor)
                    cp.drawLine(to_px(pts[0][0], pts[0][1]), to_px(pts[1][0], pts[1][1]))
                lvl += interval

    cp.end()
    view._contour_cache = (Elevation.version, wid, z, c_rect, pm)
    p.drawPixmap(c_rect, pm, QRectF(0, 0, cw, ch))


def _marching_cell(fx: float, fy: float, step: float, h00: float, h10: float, h11: float, h01: float, lvl: float):
    pts = []
    # Top edge (h00 -> h10)
    if (h00 < lvl) != (h10 < lvl):
        t = (lvl - h00) / (h10 - h00)
        pts.append((fx + t * step, fy))
    # Right edge (h10 -> h11)
    if (h10 < lvl) != (h11 < lvl):
        t = (lvl - h10) / (h11 - h10)
        pts.append((fx + step, fy + t * step))
    # Bottom edge (h01 -> h11)
    if (h01 < lvl) != (h11 < lvl):
        t = (lvl - h01) / (h11 - h01)
        pts.append((fx + t * step, fy + step))
    # Left edge (h00 -> h01)
    if (h00 < lvl) != (h01 < lvl):
        t = (lvl - h00) / (h01 - h00)
        pts.append((fx, fy + t * step))
    return pts[:2]

"""Automatic 4-layer elevation, mountain/cliff heightfield, 3D measurement, and 2D contour engine.

Layer 1: Deterministic biome-adaptive terrain height from World.elevation(x, y) + seeded local noise
         (gentle undulations in valleys/plains, terraced bluffs in foothills, craggy 25-80+ ft cliffs in mountains).
Layer 2: Automatic heights for buildings, floors, walls, fences, and flying/climbing token altitude.
Layer 3: Sparse GM sculpt overrides (Smooth Hill, Cliff Plateau, Walkable Ramp) stored only where edited.
Layer 4: Fast cached 2D topographic contour lines & cartographic cliff hachures.
"""
import math
from PySide6.QtCore import Qt, QLineF, QPointF, QRectF
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from core.config import UNITS_PER_FT, Floors
from core.math_utils import measure_distance_ft

try:
    from core._fast_kernels import (
        elev_vnoise as _cy_elev_vnoise,
        elev_fbm as _cy_elev_fbm,
        elev_ridged as _cy_elev_ridged,
        elev_smooth_terrace as _cy_elev_smooth_terrace,
        settlement_flatten_factor_fast as _cy_settlement_flatten_factor,
        eval_grading_blends as _cy_eval_grading_blends,
    )
except ImportError:
    _cy_elev_vnoise = None
    _cy_elev_fbm = None
    _cy_elev_ridged = None
    _cy_elev_smooth_terrace = None
    _cy_settlement_flatten_factor = None
    _cy_eval_grading_blends = None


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


def _vnoise_py(x: float, y: float, seed: int) -> float:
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


def _fbm_py(x: float, y: float, seed: int, octaves: int = 3) -> float:
    val = 0.0
    amp = 0.5
    freq = 1.0
    norm = 0.0
    for i in range(octaves):
        val += _vnoise_py(x * freq, y * freq, seed + i * 97) * amp
        norm += amp
        amp *= 0.5
        freq *= 2.03
    return val / max(norm, 1e-6)


def _ridged_py(x: float, y: float, seed: int, octaves: int = 3) -> float:
    """Ridged multifractal noise for craggy mountain cliffs & escarpments (0..1)."""
    val = 0.0
    amp = 0.55
    freq = 1.0
    norm = 0.0
    for i in range(octaves):
        n = 1.0 - abs(_vnoise_py(x * freq, y * freq, seed + 511 + i * 131) * 2.0 - 1.0)
        val += (n * n) * amp
        norm += amp
        amp *= 0.48
        freq *= 2.1
    return val / max(norm, 1e-6)


def _smooth_terrace_py(h: float, step: float, sharpness: float) -> float:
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


_vnoise = _cy_elev_vnoise if _cy_elev_vnoise is not None else _vnoise_py
_fbm = _cy_elev_fbm if _cy_elev_fbm is not None else _fbm_py
_ridged = _cy_elev_ridged if _cy_elev_ridged is not None else _ridged_py
_smooth_terrace = _cy_elev_smooth_terrace if _cy_elev_smooth_terrace is not None else _smooth_terrace_py


def _smoothstep(edge0: float, edge1: float, x: float) -> float:
    if edge1 <= edge0:
        return 1.0 if x >= edge1 else 0.0
    t = (x - edge0) / (edge1 - edge0)
    if t <= 0.0:
        return 0.0
    if t >= 1.0:
        return 1.0
    return t * t * (3.0 - 2.0 * t)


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


_SETTLEMENT_CACHE = {"wid": None, "data": ()}


def _world_settlements(world):
    if world is None:
        return ()
    wid = id(world)
    if _SETTLEMENT_CACHE["wid"] == wid:
        return _SETTLEMENT_CACHE["data"]
    out = []
    if hasattr(world, "all_settlements") and callable(world.all_settlements):
        for s in world.all_settlements():
            r = max(60.0, float(getattr(s, "radius", 180.0) or 180.0))
            out.append((float(s.x), float(s.y), r * 1.18, r * 1.62))
    data = tuple(out)
    _SETTLEMENT_CACHE["wid"] = wid
    _SETTLEMENT_CACHE["data"] = data
    return data


def settlement_flatten_factor(x_ft: float, y_ft: float, world=None, settlements=None) -> float:
    """Return [0..1] flattening blend inside/around settlements (1.0 = smooth town hills, 0.0 = wilderness)."""
    s_list = _world_settlements(world) if settlements is None else settlements
    if not s_list:
        return 0.0
    if _cy_settlement_flatten_factor is not None:
        return _cy_settlement_flatten_factor(x_ft, y_ft, s_list)
    best = 0.0
    for sx, sy, r_in, r_out in s_list:
        dx = x_ft - sx
        if dx > r_out or dx < -r_out:
            continue
        dy = y_ft - sy
        if dy > r_out or dy < -r_out:
            continue
        d2 = dx * dx + dy * dy
        if d2 <= r_in * r_in:
            return 1.0
        if d2 < r_out * r_out:
            f = 1.0 - _smoothstep(r_in, r_out, math.sqrt(d2))
            if f > best:
                best = f
    return best


def _smooth_grade_ft(x_ft: float, y_ft: float, world=None) -> float:
    """Gentle, cliff-free rolling hillside elevation for towns, building pads, and road centerlines."""
    if world is None:
        return 0.0
    seed = int(getattr(world, "seed", 42))
    has_elev = hasattr(world, "elevation") and callable(world.elevation)
    e = float(world.elevation(x_ft, y_ft)) if has_elev else 0.0
    if e < -0.42:
        return max(-20.0, (e + 0.42) * 30.0)
    macro_ft = max(0.0, (e + 0.42) * 180.0)
    # Long-wavelength gentle rolling hills (±6 ft over ~240 ft — walkable slopes, zero jagged cliffs!)
    gentle_hill = (_fbm(x_ft / 240.0, y_ft / 240.0, seed + 19, octaves=2) - 0.5) * 12.0
    return macro_ft + gentle_hill


def _carve_world_rivers(x_ft: float, y_ft: float, h: float, rivers) -> float:
    if not rivers:
        return h
    for rv in rivers:
        if isinstance(rv, tuple):
            # Pre-filtered river segment tuple: (minx, miny, maxx, maxy, x1, y1, dx, dy, l2, bank_r, bank_r2)
            minx, miny, maxx, maxy, x1, y1, dx, dy, l2, bank_r, bank_r2 = rv
            if x_ft < minx or x_ft > maxx or y_ft < miny or y_ft > maxy:
                continue
            if l2 < 1e-6:
                d2 = (x_ft - x1) ** 2 + (y_ft - y1) ** 2
            else:
                u = ((x_ft - x1) * dx + (y_ft - y1) * dy) / l2
                if u < 0.0:
                    u = 0.0
                elif u > 1.0:
                    u = 1.0
                px, py = x1 + u * dx, y1 + u * dy
                d2 = (x_ft - px) ** 2 + (y_ft - py) ** 2
            if d2 < bank_r2:
                carve = 1.0 - math.sqrt(d2) / bank_r
                return h - (carve * carve) * 10.0
            continue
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
            return h - (carve * carve) * 10.0
    return h


def _wilderness_raw_ft(x_ft: float, y_ft: float, world, rivers=None) -> float:
    """Dramatic wilderness heightfield (plains, terraced foothills, craggy 25-75 ft mountain cliffs)."""
    seed = int(getattr(world, "seed", 42))
    has_elev = hasattr(world, "elevation") and callable(world.elevation)
    e = float(world.elevation(x_ft, y_ft)) if has_elev else 0.0
    if e < -0.42:
        return max(-20.0, (e + 0.42) * 30.0)

    macro_ft = max(0.0, (e + 0.42) * 180.0)
    local_n = (_fbm(x_ft / 95.0, y_ft / 95.0, seed + 19, octaves=3) - 0.5) * 2.0
    detail_n = (_vnoise(x_ft / 34.0, y_ft / 34.0, seed + 223) - 0.5) * 2.0

    if e < 0.14:
        h = macro_ft + local_n * 7.5 + detail_n * 1.8
    elif e < 0.34:
        t = (e - 0.14) / 0.20
        raw = macro_ft + local_n * (12.0 + 10.0 * t) + detail_n * 2.5
        h = _smooth_terrace(raw, 15.0, 0.38 + 0.28 * t)
    else:
        t = min(1.0, (e - 0.34) / 0.45)
        ridge = _ridged(x_ft / 110.0, y_ft / 110.0, seed + 71, octaves=3)
        raw = macro_ft + (ridge - 0.35) * (42.0 + 38.0 * t) + local_n * 14.0 + detail_n * 3.2
        h = _smooth_terrace(raw, 20.0, 0.58 + 0.25 * t)

    rv_list = getattr(world, "rivers", None) if rivers is None else rivers
    return _carve_world_rivers(x_ft, y_ft, h, rv_list)


def collect_grading_context(scene, x0_ft: float, y0_ft: float, x1_ft: float, y1_ft: float, world=None, active_floor=None) -> dict:
    """Collect settlements, roads, buildings, and rivers in a region once for fast content-aware height sampling."""
    pad_ft = 90.0
    qx0, qy0, qx1, qy1 = x0_ft - pad_ft, y0_ft - pad_ft, x1_ft + pad_ft, y1_ft + pad_ft

    # 1. Procedural settlements overlapping query region
    settlements = []
    for sx, sy, r_in, r_out in _world_settlements(world):
        if sx + r_out >= qx0 and sx - r_out <= qx1 and sy + r_out >= qy0 and sy - r_out <= qy1:
            settlements.append((sx, sy, r_in, r_out))

    # 2. World rivers overlapping query region — pre-clip to ONLY individual segments overlapping qx0..qx1!
    rivers = []
    for rv in (getattr(world, "rivers", None) or ()):
        bbox = rv.get("bbox") if isinstance(rv, dict) else getattr(rv, "bbox", None)
        if bbox is not None and (bbox[2] + 80.0 < qx0 or bbox[0] - 80.0 > qx1 or bbox[3] + 80.0 < qy0 or bbox[1] - 80.0 > qy1):
            continue
        pts = rv.get("pts") if isinstance(rv, dict) else getattr(rv, "pts", None)
        if not pts or len(pts) < 2:
            continue
        r_w = float((rv.get("width", 18.0) if isinstance(rv, dict) else getattr(rv, "width", 18.0)) or 18.0)
        bank_r = r_w * 1.35 + 12.0
        bank_r2 = bank_r * bank_r
        for i in range(len(pts) - 1):
            x1, y1 = float(pts[i][0]), float(pts[i][1])
            x2, y2 = float(pts[i + 1][0]), float(pts[i + 1][1])
            minx = (x1 if x1 < x2 else x2) - bank_r
            maxx = (x2 if x1 < x2 else x1) + bank_r
            miny = (y1 if y1 < y2 else y2) - bank_r
            maxy = (y2 if y1 < y2 else y1) + bank_r
            if maxx < qx0 or minx > qx1 or maxy < qy0 or miny > qy1:
                continue
            dx, dy = x2 - x1, y2 - y1
            rivers.append((minx, miny, maxx, maxy, x1, y1, dx, dy, dx * dx + dy * dy, bank_r, bank_r2))

    # 3. Road segments from both world highways and active-floor scene RoadItems
    road_segs = []
    if world is not None and hasattr(world, "roads_in_rect"):
        try:
            for rd in world.roads_in_rect(qx0, qy0, qx1, qy1):
                pts = rd.get("pts", [])
                hw = max(6.0, float(rd.get("width", 20.0) or 20.0) * 0.5)
                sh = hw + 22.0
                for i in range(len(pts) - 1):
                    ax, ay = float(pts[i][0]), float(pts[i][1])
                    bx, by = float(pts[i + 1][0]), float(pts[i + 1][1])
                    minx = (ax if ax < bx else bx) - sh
                    maxx = (bx if ax < bx else ax) + sh
                    miny = (ay if ay < by else by) - sh
                    maxy = (by if ay < by else ay) + sh
                    if maxx < qx0 or minx > qx1 or maxy < qy0 or miny > qy1:
                        continue
                    dx, dy = bx - ax, by - ay
                    ha = _smooth_grade_ft(ax, ay, world)
                    hb = _smooth_grade_ft(bx, by, world)
                    road_segs.append((ax, ay, dx, dy, dx * dx + dy * dy, hw, minx, maxx, miny, maxy, ha, hb))
        except Exception:
            pass

    buildings = []
    if scene is not None:
        from map_canvas.canvas_items import BuildingItem, RoadItem
        flr = active_floor or Floors.active
        upf = UNITS_PER_FT
        qrect_u = QRectF(qx0 * upf, qy0 * upf, (qx1 - qx0) * upf, (qy1 - qy0) * upf)
        for it in scene.items(qrect_u):
            if (getattr(it, "floor", "1F") or "1F") != flr:
                continue
            if isinstance(it, RoadItem):
                pos = it.pos()
                px, py = pos.x(), pos.y()
                hw = max(6.0, float(getattr(it, "width", 20.0) or 20.0) * 0.5)
                sh = hw + 22.0
                pts = it.pts
                for i in range(len(pts) - 1):
                    ax = (pts[i].x() + px) / upf
                    ay = (pts[i].y() + py) / upf
                    bx = (pts[i + 1].x() + px) / upf
                    by = (pts[i + 1].y() + py) / upf
                    minx = (ax if ax < bx else bx) - sh
                    maxx = (bx if ax < bx else ax) + sh
                    miny = (ay if ay < by else by) - sh
                    maxy = (by if ay < by else ay) + sh
                    if maxx < qx0 or minx > qx1 or maxy < qy0 or miny > qy1:
                        continue
                    dx, dy = bx - ax, by - ay
                    ha = _smooth_grade_ft(ax, ay, world)
                    hb = _smooth_grade_ft(bx, by, world)
                    road_segs.append((ax, ay, dx, dy, dx * dx + dy * dy, hw, minx, maxx, miny, maxy, ha, hb))
            elif isinstance(it, BuildingItem):
                sbr = it.sceneBoundingRect()
                bminx = sbr.left() / upf
                bminy = sbr.top() / upf
                bmaxx = sbr.right() / upf
                bmaxy = sbr.bottom() / upf
                bcx = (bminx + bmaxx) * 0.5
                bcy = (bminy + bmaxy) * 0.5
                pad_h = _smooth_grade_ft(bcx, bcy, world)
                buildings.append((bminx, bminy, bmaxx, bmaxy, pad_h, it))

    return {
        "settlements": settlements,
        "rivers": rivers,
        "road_segs": road_segs,
        "buildings": buildings,
        "sig": (len(settlements), len(road_segs), len(buildings), active_floor or Floors.active),
    }


def eval_content_aware_ft(x_ft: float, y_ft: float, world=None, ctx: dict = None) -> float:
    """Evaluate content-aware terrain elevation: smooth hills in towns, flat cross-section roads, graded building pads."""
    ov = _override_at_ft(x_ft, y_ft)
    if world is None:
        return ov

    settlements = ctx["settlements"] if ctx is not None else None
    rivers = ctx["rivers"] if ctx is not None else None
    road_segs = ctx["road_segs"] if ctx is not None else ()
    buildings = ctx["buildings"] if ctx is not None else ()

    # 1. Town, building-cluster & road-corridor flattening + building pads & road decks (fused Cython path!)
    t_flat = settlement_flatten_factor(x_ft, y_ft, world, settlements=settlements)
    if _cy_eval_grading_blends is not None and (buildings or road_segs):
        t_flat, bld_w_max, h_bld, road_w_max, h_road = _cy_eval_grading_blends(
            x_ft, y_ft, t_flat, buildings, road_segs
        )
        h_smooth = _smooth_grade_ft(x_ft, y_ft, world)
        if t_flat >= 0.999:
            h = _carve_world_rivers(x_ft, y_ft, h_smooth, getattr(world, "rivers", None) if rivers is None else rivers)
        elif t_flat <= 0.001:
            h = _wilderness_raw_ft(x_ft, y_ft, world, rivers=rivers)
        else:
            h_wild = _wilderness_raw_ft(x_ft, y_ft, world, rivers=rivers)
            h_town = _carve_world_rivers(x_ft, y_ft, h_smooth, getattr(world, "rivers", None) if rivers is None else rivers)
            h = h_wild * (1.0 - t_flat) + h_town * t_flat
        if bld_w_max > 0.0:
            h = h * (1.0 - bld_w_max) + h_bld * bld_w_max
        if road_w_max > 0.0:
            h = h * (1.0 - road_w_max) + h_road * road_w_max
        return h + ov

    if t_flat < 1.0 and buildings:
        for bminx, bminy, bmaxx, bmaxy, _pad_h, _b in buildings:
            if x_ft < bminx - 110.0 or x_ft > bmaxx + 110.0 or y_ft < bminy - 110.0 or y_ft > bmaxy + 110.0:
                continue
            dx = 0.0 if bminx <= x_ft <= bmaxx else (bminx - x_ft if x_ft < bminx else x_ft - bmaxx)
            dy = 0.0 if bminy <= y_ft <= bmaxy else (bminy - y_ft if y_ft < bminy else y_ft - bmaxy)
            d = math.hypot(dx, dy)
            if d <= 45.0:
                t_flat = 1.0
                break
            elif d < 110.0:
                f = 1.0 - _smoothstep(45.0, 110.0, d)
                if f > t_flat:
                    t_flat = f
    if t_flat < 1.0 and road_segs:
        for seg in road_segs:
            ax, ay, dx, dy, l2, hw = seg[0], seg[1], seg[2], seg[3], seg[4], seg[5]
            corridor_out = hw + 95.0
            if x_ft < (ax if dx >= 0 else ax + dx) - corridor_out or x_ft > (ax + dx if dx >= 0 else ax) + corridor_out:
                continue
            if y_ft < (ay if dy >= 0 else ay + dy) - corridor_out or y_ft > (ay + dy if dy >= 0 else ay) + corridor_out:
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
            corridor_in = hw + 38.0
            if d2 <= corridor_in * corridor_in:
                t_flat = 1.0
                break
            elif d2 < corridor_out * corridor_out:
                f = 1.0 - _smoothstep(corridor_in, corridor_out, math.sqrt(d2))
                if f > t_flat:
                    t_flat = f

    h_smooth = _smooth_grade_ft(x_ft, y_ft, world)
    if t_flat >= 0.999:
        h = _carve_world_rivers(x_ft, y_ft, h_smooth, getattr(world, "rivers", None) if rivers is None else rivers)
    elif t_flat <= 0.001:
        h = _wilderness_raw_ft(x_ft, y_ft, world, rivers=rivers)
    else:
        h_wild = _wilderness_raw_ft(x_ft, y_ft, world, rivers=rivers)
        h_town = _carve_world_rivers(x_ft, y_ft, h_smooth, getattr(world, "rivers", None) if rivers is None else rivers)
        h = h_wild * (1.0 - t_flat) + h_town * t_flat

    # 2. Grade building pads cleanly flat underneath and gently feathered around each building
    if buildings:
        bld_w_sum = 0.0
        bld_h_sum = 0.0
        bld_w_max = 0.0
        for bminx, bminy, bmaxx, bmaxy, pad_h, _b in buildings:
            if x_ft < bminx - 14.0 or x_ft > bmaxx + 14.0 or y_ft < bminy - 14.0 or y_ft > bmaxy + 14.0:
                continue
            dx = 0.0 if bminx <= x_ft <= bmaxx else (bminx - x_ft if x_ft < bminx else x_ft - bmaxx)
            dy = 0.0 if bminy <= y_ft <= bmaxy else (bminy - y_ft if y_ft < bminy else y_ft - bmaxy)
            d = math.hypot(dx, dy)
            if d >= 14.0:
                continue
            w = 1.0 if d <= 2.0 else (1.0 - _smoothstep(2.0, 14.0, d))
            bld_w_sum += w
            bld_h_sum += w * pad_h
            if w > bld_w_max:
                bld_w_max = w
        if bld_w_sum > 1e-6:
            h_bld = bld_h_sum / bld_w_sum
            h = h * (1.0 - bld_w_max) + h_bld * bld_w_max

    # 3. Content-aware road flattening (runs last so road decks stay dead-flat across their entire width!)
    if road_segs:
        road_w_sum = 0.0
        road_h_sum = 0.0
        road_w_max = 0.0
        for seg in road_segs:
            ax, ay, dx, dy, l2, hw, minx, maxx, miny, maxy = seg[:10]
            if x_ft < minx or x_ft > maxx or y_ft < miny or y_ft > maxy:
                continue
            if l2 < 1e-6:
                u = 0.0
                d2 = (x_ft - ax) ** 2 + (y_ft - ay) ** 2
            else:
                u = ((x_ft - ax) * dx + (y_ft - ay) * dy) / l2
                if u < 0.0:
                    u = 0.0
                elif u > 1.0:
                    u = 1.0
                d2 = (x_ft - (ax + u * dx)) ** 2 + (y_ft - (ay + u * dy)) ** 2
            outer = hw + 20.0
            if d2 >= outer * outer:
                continue
            d = math.sqrt(d2)
            inner = hw + 2.5
            w = 1.0 if d <= inner else (1.0 - _smoothstep(inner, outer, d))
            h_c = (seg[10] + u * (seg[11] - seg[10])) if len(seg) >= 12 else _smooth_grade_ft(ax + u * dx, ay + u * dy, world)
            road_w_sum += w
            road_h_sum += w * h_c
            if w > road_w_max:
                road_w_max = w
        if road_w_sum > 1e-6:
            h_road = road_h_sum / road_w_sum
            h = h * (1.0 - road_w_max) + h_road * road_w_max

    return h + ov


def base_terrain_ft(x_ft: float, y_ft: float, world=None) -> float:
    """Evaluate continuous deterministic ground elevation in feet at world coordinate (x_ft, y_ft)."""
    return eval_content_aware_ft(x_ft, y_ft, world=world, ctx=None)


def building_height_ft(b) -> float:
    """Return a building's vertical wall height in feet (custom height_ft or smart kind default)."""
    custom = float(getattr(b, "height_ft", 0.0) or 0.0)
    if custom > 0.0:
        return custom
    key = str(getattr(b, "kind", "house")).lower()
    return DEFAULT_BUILDING_HEIGHT_FT.get(key, 14.0)


def surface_elevation_ft(scene, x_u: float, y_u: float, world=None, active_floor=None, include_buildings: bool = True) -> float:
    """Return effective surface height in feet at scene coordinate (x_u, y_u) including content-aware roads, water & buildings."""
    x_ft = x_u / UNITS_PER_FT
    y_ft = y_u / UNITS_PER_FT
    if scene is None:
        return base_terrain_ft(x_ft, y_ft, world)

    ctx = collect_grading_context(scene, x_ft, y_ft, x_ft, y_ft, world=world, active_floor=active_floor)
    h = eval_content_aware_ft(x_ft, y_ft, world=world, ctx=ctx)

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
                    bld_top = h + FLOOR_ELEVATION_FT.get(flr, 0.0)
                else:
                    bld_top = h + building_height_ft(it)
        elif isinstance(it, RoadItem):
            if it.shape().translated(it.pos()).contains(pt):
                on_road = True
        elif isinstance(it, TerrainItem):
            if getattr(it, "terrain", "") == "Water":
                tpath = it.path().translated(it.pos()) if getattr(it, "mode", "brush") == "rect" else it.shape().translated(it.pos())
                if tpath.contains(pt):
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
        # Reuse existing cached contour pixmap smoothly during zoom/pan so contours never blink out!
        cache = getattr(view, "_contour_cache", None)
        if cache is not None:
            c_sig, _c_z, c_rect, c_pm = cache
            wid = id(world) if world is not None else 0
            if c_sig[1] == wid and c_sig[2] == Floors.active and c_rect.intersects(vr):
                p.drawPixmap(c_rect, c_pm, QRectF(0, 0, c_pm.width(), c_pm.height()))
        return

    vp = view.viewport()
    vw, vh = vp.width(), vp.height()
    if vw <= 0 or vh <= 0:
        return

    # Adaptive grid stride keeps total sample count compact (~1,200-2,800 cells) so contour baking stays < 20 ms!
    step_ft = 20.0 if z < 0.28 else (10.0 if z < 0.55 else 5.0)
    pad_u = 90.0 / z
    scene = view.scene() if hasattr(view, "scene") else None
    main_win = getattr(view, "main", None)
    is_streaming = bool(getattr(main_win, "_town_stream_keys", None))
    # Do NOT invalidate contour cache on every 16 ms chunk-stream tick while a town is loading!
    chunk_cnt = 0 if is_streaming else (len(getattr(world, "done", ())) if world is not None else 0)
    use_grading = (z >= 0.30)
    cache_sig = (Elevation.version, id(world) if world is not None else 0, Floors.active, use_grading, chunk_cnt)
    cache = getattr(view, "_contour_cache", None)
    if cache is not None:
        c_sig, c_z, c_rect, c_pm = cache
        # During active town streaming, reuse any valid same-zoom contour pixmap immediately
        sig_ok = (c_sig == cache_sig) or (is_streaming and c_sig[:4] == cache_sig[:4])
        if sig_ok and abs(c_z - z) <= 1e-5 * max(1.0, z) and c_rect.contains(vr):
            p.drawPixmap(c_rect, c_pm, QRectF(0, 0, c_pm.width(), c_pm.height()))
            return
    if is_streaming and cache is not None:
        # Don't freeze the UI mid-stream; draw stale contours if overlapping, else wait until streaming pauses
        return

    c_rect = vr.adjusted(-pad_u, -pad_u, pad_u, pad_u)
    cw = max(1, min(1800, int(math.ceil(c_rect.width() * z))))
    ch = max(1, min(1200, int(math.ceil(c_rect.height() * z))))
    pm = QPixmap(cw, ch)
    pm.fill(Qt.transparent)

    x0_ft = math.floor(c_rect.left() / UNITS_PER_FT / step_ft) * step_ft
    y0_ft = math.floor(c_rect.top() / UNITS_PER_FT / step_ft) * step_ft
    x1_ft = math.ceil(c_rect.right() / UNITS_PER_FT / step_ft) * step_ft
    y1_ft = math.ceil(c_rect.bottom() / UNITS_PER_FT / step_ft) * step_ft
    nx = int(round((x1_ft - x0_ft) / step_ft))
    ny = int(round((y1_ft - y0_ft) / step_ft))
    while nx * ny > 3600 and step_ft < 80.0:
        step_ft *= 2.0
        x0_ft = math.floor(c_rect.left() / UNITS_PER_FT / step_ft) * step_ft
        y0_ft = math.floor(c_rect.top() / UNITS_PER_FT / step_ft) * step_ft
        x1_ft = math.ceil(c_rect.right() / UNITS_PER_FT / step_ft) * step_ft
        y1_ft = math.ceil(c_rect.bottom() / UNITS_PER_FT / step_ft) * step_ft
        nx = int(round((x1_ft - x0_ft) / step_ft))
        ny = int(round((y1_ft - y0_ft) / step_ft))
    if nx <= 0 or ny <= 0 or nx * ny > 4200:
        return

    # At close tactical zoom (z >= 0.30) use full content-aware building/road grading;
    # at wide town-overview zoom (0.09..0.30) skip per-building grading loops for instant <15ms contours!
    ctx = collect_grading_context(scene, x0_ft, y0_ft, x1_ft, y1_ft, world=world) if use_grading else None
    grid = []
    if ctx is not None:
        for j in range(ny + 1):
            fy = y0_ft + j * step_ft
            row = [eval_content_aware_ft(x0_ft + i * step_ft, fy, world, ctx=ctx) for i in range(nx + 1)]
            grid.append(row)
    else:
        for j in range(ny + 1):
            fy = y0_ft + j * step_ft
            row = [_smooth_grade_ft(x0_ft + i * step_ft, fy, world) + _override_at_ft(x0_ft + i * step_ft, fy) for i in range(nx + 1)]
            grid.append(row)

    sx = cw / c_rect.width()
    sy = ch / c_rect.height()
    ox, oy = c_rect.left(), c_rect.top()
    upf = UNITS_PER_FT

    cliff_lines = []
    tick_lines = []
    major_lines = []
    minor_lines = []

    interval = 10.0 if step_ft >= 10.0 else 5.0
    for j in range(ny):
        fy = y0_ft + j * step_ft
        row0 = grid[j]
        row1 = grid[j + 1]
        for i in range(nx):
            fx = x0_ft + i * step_ft
            h00, h10, h01, h11 = row0[i], row0[i + 1], row1[i], row1[i + 1]
            lo = h00 if h00 < h10 else h10
            if h01 < lo:
                lo = h01
            if h11 < lo:
                lo = h11
            hi = h00 if h00 > h10 else h10
            if h01 > hi:
                hi = h01
            if h11 > hi:
                hi = h11
            span = hi - lo

            # Sheer cliff edge detection (Δh >= 10 ft across cell) -> bold dark cliff hachure!
            if span >= 10.0:
                mid_h = (lo + hi) * 0.5
                pts = _marching_cell(fx, fy, step_ft, h00, h10, h11, h01, mid_h)
                if len(pts) == 2:
                    ax = (pts[0][0] * upf - ox) * sx
                    ay = (pts[0][1] * upf - oy) * sy
                    bx = (pts[1][0] * upf - ox) * sx
                    by = (pts[1][1] * upf - oy) * sy
                    cliff_lines.append(QLineF(ax, ay, bx, by))
                    mx = (pts[0][0] + pts[1][0]) * 0.5
                    my = (pts[0][1] + pts[1][1]) * 0.5
                    gx_slope = (h10 + h11) - (h00 + h01)
                    gy_slope = (h01 + h11) - (h00 + h10)
                    glen = math.hypot(gx_slope, gy_slope)
                    if glen > 1e-4:
                        tx = mx - (gx_slope / glen) * (step_ft * 0.42)
                        ty = my - (gy_slope / glen) * (step_ft * 0.42)
                        tick_lines.append(QLineF(
                            (mx * upf - ox) * sx, (my * upf - oy) * sy,
                            (tx * upf - ox) * sx, (ty * upf - oy) * sy,
                        ))
                continue

            if span < 0.25:
                continue
            lvl = math.ceil(lo / interval) * interval
            while lvl < hi:
                pts = _marching_cell(fx, fy, step_ft, h00, h10, h11, h01, lvl)
                if len(pts) == 2:
                    ln = QLineF(
                        (pts[0][0] * upf - ox) * sx, (pts[0][1] * upf - oy) * sy,
                        (pts[1][0] * upf - ox) * sx, (pts[1][1] * upf - oy) * sy,
                    )
                    if abs(round(lvl / 15.0) * 15.0 - lvl) < 0.1:
                        major_lines.append(ln)
                    else:
                        minor_lines.append(ln)
                lvl += interval

    if minor_lines or major_lines or cliff_lines or tick_lines:
        cp = QPainter(pm)
        cp.setRenderHint(QPainter.Antialiasing, True)
        if minor_lines:
            cp.setPen(QPen(QColor(226, 232, 240, 38), 1.0))
            cp.drawLines(minor_lines)
        if major_lines:
            cp.setPen(QPen(QColor(248, 250, 252, 72), 1.5))
            cp.drawLines(major_lines)
        if cliff_lines:
            cp.setPen(QPen(QColor(15, 23, 42, 165), 2.2))
            cp.drawLines(cliff_lines)
        if tick_lines:
            cp.setPen(QPen(QColor(15, 23, 42, 130), 1.3))
            cp.drawLines(tick_lines)
        cp.end()
    view._contour_cache = (cache_sig, z, c_rect, pm)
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

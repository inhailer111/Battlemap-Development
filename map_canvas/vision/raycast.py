"""Pure 2D raycasting engine for 360° player vision and directional flashlight cones.

Zero Qt scene/item dependencies — operates strictly on numeric coordinates and wall segment tuples
so vision math stays fast, isolated, and straightforward to unit-test.
"""
import math

try:
    from core._fast_kernels import cast_rays_batch as _cy_cast_rays_batch
except ImportError:
    _cy_cast_rays_batch = None


def segs_near(segs, c, R: float) -> bool:
    """Fast AABB test checking whether a list of (x1, y1, x2, y2) segments overlaps circle (c, R)."""
    if not segs:
        return False
    cx = c.x() if hasattr(c, "x") else c[0]
    cy = c.y() if hasattr(c, "y") else c[1]
    s0 = segs[0]
    min_x = s0[0] if s0[0] < s0[2] else s0[2]
    max_x = s0[2] if s0[0] < s0[2] else s0[0]
    min_y = s0[1] if s0[1] < s0[3] else s0[3]
    max_y = s0[3] if s0[1] < s0[3] else s0[1]
    for x1, y1, x2, y2 in segs[1:]:
        if x1 < min_x: min_x = x1
        if x2 < min_x: min_x = x2
        if x1 > max_x: max_x = x1
        if x2 > max_x: max_x = x2
        if y1 < min_y: min_y = y1
        if y2 < min_y: min_y = y2
        if y1 > max_y: max_y = y1
        if y2 > max_y: max_y = y2
    return min_x <= cx + R and max_x >= cx - R and min_y <= cy + R and max_y >= cy - R


def _prepare_segments(cx: float, cy: float, R: float, walls):
    """Pre-filter segments against circle AABB and precompute ray-invariant (rx, ry, cross_rs)."""
    segs = []
    lo_x, hi_x = cx - R, cx + R
    lo_y, hi_y = cy - R, cy + R
    for segments, owner in walls:
        for x1, y1, x2, y2 in segments:
            minx = x1 if x1 < x2 else x2
            maxx = x2 if x1 < x2 else x1
            if maxx < lo_x or minx > hi_x:
                continue
            miny = y1 if y1 < y2 else y2
            maxy = y2 if y1 < y2 else y1
            if maxy < lo_y or miny > hi_y:
                continue
            rx = x1 - cx
            ry = y1 - cy
            sx = x2 - x1
            sy = y2 - y1
            cross_rs = rx * sy - ry * sx
            segs.append((rx, ry, sx, sy, cross_rs, minx - cx, maxx - cx, miny - cy, maxy - cy, owner))
    return segs


def _cast_ray(R: float, dx: float, dy: float, segs):
    best = R
    owner_hit = None
    for rx, ry, sx, sy, cross_rs, minx, maxx, miny, maxy, owner in segs:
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
        t = cross_rs / den
        if 1e-6 < t < best:
            u = (rx * dy - ry * dx) / den
            if -1e-9 <= u <= 1.000000001:
                best, owner_hit = t, owner
    return best, owner_hit


def visibility_polygon(cx: float, cy: float, R: float, walls):
    """Raycast a 360° visibility polygon of radius R centered at (cx, cy), occluded by walls."""
    R = max(1.0, float(R))
    R2 = R * R
    two_pi = 2.0 * math.pi
    segs = _prepare_segments(cx, cy, R, walls)
    cast_corners = len(segs) < 160
    base_rays = 72 if cast_corners else 120

    seen_q = set()
    angles = []
    for i in range(base_rays):
        a = two_pi * i / base_rays
        q = int(a * 5000.0)
        if q not in seen_q:
            seen_q.add(q)
            angles.append(a)

    if cast_corners and segs:
        atan2_fn = math.atan2
        for rx, ry, sx, sy, _crs, _mnx, _mxx, _mny, _mxy, _own in segs:
            for dxp, dyp in ((rx, ry), (rx + sx, ry + sy)):
                if dxp * dxp + dyp * dyp <= R2:
                    a0 = atan2_fn(dyp, dxp)
                    for a in ((a0 - 1e-4) % two_pi, a0 % two_pi, (a0 + 1e-4) % two_pi):
                        q = int(a * 5000.0)
                        if q not in seen_q:
                            seen_q.add(q)
                            angles.append(a)

    angles.sort()
    if _cy_cast_rays_batch is not None:
        return _cy_cast_rays_batch(cx, cy, R, angles, segs)

    pts, hits = [], set()
    cos_fn, sin_fn = math.cos, math.sin
    if not segs:
        for a in angles:
            pts.append((cx + cos_fn(a) * R, cy + sin_fn(a) * R))
        return pts, hits

    for a in angles:
        dx, dy = cos_fn(a), sin_fn(a)
        best, owner_hit = _cast_ray(R, dx, dy, segs)
        if owner_hit is not None:
            hits.add(owner_hit)
        pts.append((cx + dx * best, cy + dy * best))
    return pts, hits


def visibility_cone_polygon(cx: float, cy: float, R: float, facing_deg: float, cone_deg: float, walls):
    """Raycast a directional flashlight/headlamp cone occluded by walls & closed doors."""
    R = max(1.0, float(R))
    if cone_deg >= 359.0:
        return visibility_polygon(cx, cy, R, walls)
    half_rad = math.radians(max(5.0, min(179.0, cone_deg * 0.5)))
    center_rad = math.radians(facing_deg % 360.0)
    R2 = R * R
    two_pi = 2.0 * math.pi
    pi = math.pi

    segs = _prepare_segments(cx, cy, R, walls)
    rel_angles = []
    steps = max(18, int(cone_deg / 3.0))
    for i in range(steps + 1):
        rel_angles.append(-half_rad + (2.0 * half_rad) * (i / steps))

    if segs:
        atan2_fn = math.atan2
        for rx, ry, sx, sy, _crs, _mnx, _mxx, _mny, _mxy, _own in segs:
            for dxp, dyp in ((rx, ry), (rx + sx, ry + sy)):
                if dxp * dxp + dyp * dyp <= R2:
                    a0 = atan2_fn(dyp, dxp)
                    da = (a0 - center_rad + pi) % two_pi - pi
                    if -half_rad <= da <= half_rad:
                        for off in (-1e-4, 0.0, 1e-4):
                            ra = da + off
                            if -half_rad <= ra <= half_rad:
                                rel_angles.append(ra)

    rel_angles.sort()
    if _cy_cast_rays_batch is not None:
        abs_angles = [center_rad + ra for ra in rel_angles]
        ray_pts, hits = _cy_cast_rays_batch(cx, cy, R, abs_angles, segs)
        return [(cx, cy)] + ray_pts, hits

    pts = [(cx, cy)]
    hits = set()
    cos_fn, sin_fn = math.cos, math.sin
    if not segs:
        for ra in rel_angles:
            a = center_rad + ra
            pts.append((cx + cos_fn(a) * R, cy + sin_fn(a) * R))
        return pts, hits

    for ra in rel_angles:
        a = center_rad + ra
        dx, dy = cos_fn(a), sin_fn(a)
        best, owner_hit = _cast_ray(R, dx, dy, segs)
        if owner_hit is not None:
            hits.add(owner_hit)
        pts.append((cx + dx * best, cy + dy * best))
    return pts, hits

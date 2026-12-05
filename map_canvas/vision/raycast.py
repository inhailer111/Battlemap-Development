"""Pure 2D raycasting engine for 360° player vision and directional flashlight cones.

Zero Qt scene/item dependencies — operates strictly on numeric coordinates and wall segment tuples
so vision math stays fast, isolated, and straightforward to unit-test.
"""
import math


def segs_near(segs, c, R: float) -> bool:
    """Fast AABB test checking whether a list of (x1, y1, x2, y2) segments overlaps circle (c, R)."""
    if not segs:
        return False
    cx = c.x() if hasattr(c, "x") else c[0]
    cy = c.y() if hasattr(c, "y") else c[1]
    min_x = min(v for s in segs for v in (s[0], s[2]))
    max_x = max(v for s in segs for v in (s[0], s[2]))
    min_y = min(v for s in segs for v in (s[1], s[3]))
    max_y = max(v for s in segs for v in (s[1], s[3]))
    return min_x <= cx + R and max_x >= cx - R and min_y <= cy + R and max_y >= cy - R


def _prepare_segments(cx: float, cy: float, R: float, walls):
    segs = []
    for segments, owner in walls:
        for x1, y1, x2, y2 in segments:
            minx = x1 if x1 < x2 else x2
            maxx = x2 if x1 < x2 else x1
            miny = y1 if y1 < y2 else y2
            maxy = y2 if y1 < y2 else y1
            if maxx < cx - R or minx > cx + R or maxy < cy - R or miny > cy + R:
                continue
            segs.append((x1, y1, x2 - x1, y2 - y1, minx - cx, maxx - cx, miny - cy, maxy - cy, owner))
    return segs


def _cast_ray(cx: float, cy: float, R: float, dx: float, dy: float, segs):
    best = R
    owner_hit = None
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
    return best, owner_hit


def visibility_polygon(cx: float, cy: float, R: float, walls):
    """Raycast a 360° visibility polygon of radius R centered at (cx, cy), occluded by walls."""
    R = max(1.0, float(R))
    R2 = R * R
    two_pi = 2.0 * math.pi
    raw_seg_count = sum(len(s) for s, _ in walls)
    cast_corners = raw_seg_count < 160
    base_rays = 72 if cast_corners else 120

    seen_q = set()
    angles = []
    for i in range(base_rays):
        a = two_pi * i / base_rays
        q = int(a * 5000.0)
        if q not in seen_q:
            seen_q.add(q)
            angles.append(a)

    segs = _prepare_segments(cx, cy, R, walls)
    if cast_corners:
        for segments, _owner in walls:
            for x1, y1, x2, y2 in segments:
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
        best, owner_hit = _cast_ray(cx, cy, R, dx, dy, segs)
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

    segs = _prepare_segments(cx, cy, R, walls)
    rel_angles = []
    steps = max(18, int(cone_deg / 3.0))
    for i in range(steps + 1):
        rel_angles.append(-half_rad + (2.0 * half_rad) * (i / steps))

    for segments, _owner in walls:
        for x1, y1, x2, y2 in segments:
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
        best, owner_hit = _cast_ray(cx, cy, R, dx, dy, segs)
        if owner_hit is not None:
            hits.add(owner_hit)
        pts.append((cx + dx * best, cy + dy * best))
    return pts, hits

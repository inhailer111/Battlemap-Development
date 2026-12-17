# cython: language_level=3, boundscheck=False, wraparound=False, cdivision=True, initializedcheck=False
"""Native C-speed math kernels for InfinityGrid Tabletop (worldgen, 2D raycast vision, elevation).

Every caller imports from `core._fast_kernels` inside a `try/except ImportError` block so the app
always runs seamlessly in pure Python if the extension has not been compiled on a given platform.
"""

from libc.math cimport floor, sqrt, fabs, sin, cos, exp, atan2, hypot, pow as c_pow
from libc.stdlib cimport malloc, free
from libc.stdint cimport uint64_t, uint32_t, int64_t, uint8_t


# =============================================================================
# 1. WORLDGEN KERNELS (worldgen2.py)
# =============================================================================

cpdef uint64_t mix_fast(tuple vals):
    """Exact bit-for-bit C version of worldgen2.mix(*vals)."""
    cdef uint64_t h = 0x9E3779B97F4A7C15ULL
    cdef uint64_t x
    cdef Py_ssize_t i, n = len(vals)
    cdef object v
    for i in range(n):
        v = vals[i]
        x = <uint64_t>(<int64_t>v)
        x ^= x >> 30
        x = x * 0xBF58476D1CE4E5B9ULL
        x ^= x >> 27
        x = x * 0x94D049BB133111EBULL
        x ^= x >> 31
        h ^= (x + 0x9E3779B97F4A7C15ULL + (h << 6) + (h >> 2))
    return h


cdef inline double _smooth_noise_2d_c(double x, double y, int64_t seed) noexcept nogil:
    cdef int64_t ix = <int64_t>floor(x)
    cdef int64_t iy = <int64_t>floor(y)
    cdef double fx = x - ix
    cdef double fy = y - iy
    cdef double ux = fx * fx * (3.0 - 2.0 * fx)
    cdef double uy = fy * fy * (3.0 - 2.0 * fy)

    cdef uint32_t s_mix = <uint32_t>(<uint64_t>seed * 1442695041ULL)
    cdef uint32_t x0 = <uint32_t>(<uint64_t>ix * 374761393ULL)
    cdef uint32_t x1 = <uint32_t>(<uint64_t>(ix + 1) * 374761393ULL)
    cdef uint32_t y0 = <uint32_t>(<uint64_t>iy * 668265263ULL)
    cdef uint32_t y1 = <uint32_t>(<uint64_t>(iy + 1) * 668265263ULL)

    cdef uint32_t h
    cdef double inv65535 = 1.0 / 65535.0
    cdef double v00, v10, v01, v11, top, bot

    h = s_mix ^ x0 ^ y0
    h = (h ^ (h >> 13)) * 1274126177U
    v00 = <double>((h ^ (h >> 16)) & 0xFFFFU) * inv65535

    h = s_mix ^ x1 ^ y0
    h = (h ^ (h >> 13)) * 1274126177U
    v10 = <double>((h ^ (h >> 16)) & 0xFFFFU) * inv65535

    h = s_mix ^ x0 ^ y1
    h = (h ^ (h >> 13)) * 1274126177U
    v01 = <double>((h ^ (h >> 16)) & 0xFFFFU) * inv65535

    h = s_mix ^ x1 ^ y1
    h = (h ^ (h >> 13)) * 1274126177U
    v11 = <double>((h ^ (h >> 16)) & 0xFFFFU) * inv65535

    top = v00 + (v10 - v00) * ux
    bot = v01 + (v11 - v01) * ux
    return top + (bot - top) * uy


cpdef double smooth_noise_2d(double x, double y, int64_t seed) noexcept nogil:
    return _smooth_noise_2d_c(x, y, seed)


cpdef double fbm_2d(double x, double y, int64_t seed, int octaves=3) noexcept nogil:
    cdef double total = 0.0
    cdef double amp = 0.5
    cdef double freq = 1.0
    cdef double norm = 0.0
    cdef int i
    for i in range(octaves):
        total += amp * _smooth_noise_2d_c(x * freq, y * freq, seed + i * 131)
        norm += amp
        amp *= 0.5
        freq *= 2.05
    if norm < 1e-6:
        norm = 1e-6
    return total / norm


cdef inline double _dist_pt_seg_c(
    double px, double py, double ax, double ay, double bx, double by
) noexcept nogil:
    cdef double vx = bx - ax
    cdef double vy = by - ay
    cdef double l2 = vx * vx + vy * vy
    cdef double t, cx, cy
    if l2 <= 1e-9:
        return hypot(px - ax, py - ay)
    t = ((px - ax) * vx + (py - ay) * vy) / l2
    if t < 0.0:
        t = 0.0
    elif t > 1.0:
        t = 1.0
    cx = ax + t * vx
    cy = ay + t * vy
    return hypot(px - cx, py - cy)


cpdef double dist_point_to_segment(
    double px, double py, double ax, double ay, double bx, double by
) noexcept nogil:
    return _dist_pt_seg_c(px, py, ax, ay, bx, by)


cpdef list rot_rect_corners(double cx, double cy, double w, double h, double angle_deg):
    cdef double rad = angle_deg * 0.017453292519943295
    cdef double ca = cos(rad)
    cdef double sa = sin(rad)
    cdef double hw = w * 0.5
    cdef double hh = h * 0.5
    return [
        (cx + (-hw * ca + hh * sa), cy + (-hw * sa - hh * ca)),
        (cx + (hw * ca + hh * sa), cy + (hw * sa - hh * ca)),
        (cx + (hw * ca - hh * sa), cy + (hw * sa + hh * ca)),
        (cx + (-hw * ca - hh * sa), cy + (-hw * sa + hh * ca)),
    ]


cdef inline bint _sat_overlap_4x4(const double *p1x, const double *p1y,
                                  const double *p2x, const double *p2y,
                                  double pad) noexcept nogil:
    cdef double axes_x[4]
    cdef double axes_y[4]
    cdef int na = 0
    cdef int i, j
    cdef double dx, dy, ln, inv_ln, ax, ay, proj
    cdef double mn1, mx1, mn2, mx2

    for i in range(2):
        dx = p1x[i + 1] - p1x[i]
        dy = p1y[i + 1] - p1y[i]
        ln = hypot(dx, dy)
        if ln > 1e-6:
            inv_ln = 1.0 / ln
            axes_x[na] = -dy * inv_ln
            axes_y[na] = dx * inv_ln
            na += 1
    for i in range(2):
        dx = p2x[i + 1] - p2x[i]
        dy = p2y[i + 1] - p2y[i]
        ln = hypot(dx, dy)
        if ln > 1e-6:
            inv_ln = 1.0 / ln
            axes_x[na] = -dy * inv_ln
            axes_y[na] = dx * inv_ln
            na += 1

    for i in range(na):
        ax = axes_x[i]
        ay = axes_y[i]
        mn1 = mx1 = p1x[0] * ax + p1y[0] * ay
        for j in range(1, 4):
            proj = p1x[j] * ax + p1y[j] * ay
            if proj < mn1:
                mn1 = proj
            elif proj > mx1:
                mx1 = proj
        mn2 = mx2 = p2x[0] * ax + p2y[0] * ay
        for j in range(1, 4):
            proj = p2x[j] * ax + p2y[j] * ay
            if proj < mn2:
                mn2 = proj
            elif proj > mx2:
                mx2 = proj
        if mx1 + pad <= mn2 or mx2 + pad <= mn1:
            return False
    return True


cpdef bint rot_rects_overlap(list c1, list c2, double pad=3.0):
    cdef double p1x[4]
    cdef double p1y[4]
    cdef double p2x[4]
    cdef double p2y[4]
    cdef int i
    cdef tuple pt
    for i in range(4):
        pt = <tuple>c1[i]
        p1x[i] = <double>pt[0]
        p1y[i] = <double>pt[1]
        pt = <tuple>c2[i]
        p2x[i] = <double>pt[0]
        p2y[i] = <double>pt[1]
    return _sat_overlap_4x4(p1x, p1y, p2x, p2y, pad)


cpdef bint check_building_clear(
    double bcx, double bcy, double br, list corners,
    list road_seg_boxes, list placed_polys, double pad=3.0
):
    """Fused C check: road AABB + exact 4-corner distance + placed building circle & SAT overlap."""
    cdef double c1x[4]
    cdef double c1y[4]
    cdef double c2x[4]
    cdef double c2y[4]
    cdef int i, j
    cdef Py_ssize_t k, n_roads = len(road_seg_boxes), n_placed = len(placed_polys)
    cdef tuple tup, pt
    cdef list ocorners
    cdef double rx0, ry0, rx1, ry1, min_d, sx0, sx1, sy0, sy1, reach
    cdef double ocx, ocy, obr, lim, ddx, ddy

    for i in range(4):
        pt = <tuple>corners[i]
        c1x[i] = <double>pt[0]
        c1y[i] = <double>pt[1]

    for k in range(n_roads):
        tup = <tuple>road_seg_boxes[k]
        min_d = <double>tup[4]
        sx0 = <double>tup[5]
        sx1 = <double>tup[6]
        sy0 = <double>tup[7]
        sy1 = <double>tup[8]
        reach = min_d + br + 4.0
        if bcx < sx0 - reach or bcx > sx1 + reach or bcy < sy0 - reach or bcy > sy1 + reach:
            continue
        rx0 = <double>tup[0]
        ry0 = <double>tup[1]
        rx1 = <double>tup[2]
        ry1 = <double>tup[3]
        if _dist_pt_seg_c(bcx, bcy, rx0, ry0, rx1, ry1) > reach:
            continue
        for j in range(4):
            if _dist_pt_seg_c(c1x[j], c1y[j], rx0, ry0, rx1, ry1) < min_d:
                return False

    for k in range(n_placed):
        tup = <tuple>placed_polys[k]
        ocx = <double>tup[0]
        ocy = <double>tup[1]
        obr = <double>tup[2]
        lim = br + obr + 4.0
        ddx = bcx - ocx
        ddy = bcy - ocy
        if ddx * ddx + ddy * ddy < lim * lim:
            ocorners = <list>tup[3]
            for j in range(4):
                pt = <tuple>ocorners[j]
                c2x[j] = <double>pt[0]
                c2y[j] = <double>pt[1]
            if _sat_overlap_4x4(c1x, c1y, c2x, c2y, pad):
                return False
    return True


# =============================================================================
# 2. LIVE 60 FPS 2D VISION RAYCASTER (map_canvas/vision/raycast.py)
# =============================================================================

cpdef tuple cast_rays_batch(
    double cx, double cy, double R, list angles, list segs
):
    """Cast all rays in `angles` against prepared `segs` inside a single pure-C nogil loop.

    `segs` items are tuples: (rx, ry, sx, sy, cross_rs, minx, maxx, miny, maxy, owner_obj).
    Returns (pts_list, hit_owners_set).
    """
    cdef Py_ssize_t n_ang = len(angles)
    cdef Py_ssize_t n_seg = len(segs)
    cdef Py_ssize_t i, j
    cdef tuple st

    if n_ang == 0:
        return ([], set())
    if n_seg == 0:
        pts_empty = []
        for i in range(n_ang):
            a_val = <double>angles[i]
            pts_empty.append((cx + cos(a_val) * R, cy + sin(a_val) * R))
        return (pts_empty, set())

    cdef double *ang_buf = <double *>malloc(n_ang * sizeof(double))
    cdef double *out_x = <double *>malloc(n_ang * sizeof(double))
    cdef double *out_y = <double *>malloc(n_ang * sizeof(double))
    cdef Py_ssize_t *hit_idx = <Py_ssize_t *>malloc(n_ang * sizeof(Py_ssize_t))
    cdef double *seg_buf = <double *>malloc(n_seg * 9 * sizeof(double))

    if ang_buf == NULL or out_x == NULL or out_y == NULL or hit_idx == NULL or seg_buf == NULL:
        if ang_buf != NULL: free(ang_buf)
        if out_x != NULL: free(out_x)
        if out_y != NULL: free(out_y)
        if hit_idx != NULL: free(hit_idx)
        if seg_buf != NULL: free(seg_buf)
        raise MemoryError()

    try:
        for i in range(n_ang):
            ang_buf[i] = <double>angles[i]
        for j in range(n_seg):
            st = <tuple>segs[j]
            seg_buf[j * 9 + 0] = <double>st[0]
            seg_buf[j * 9 + 1] = <double>st[1]
            seg_buf[j * 9 + 2] = <double>st[2]
            seg_buf[j * 9 + 3] = <double>st[3]
            seg_buf[j * 9 + 4] = <double>st[4]
            seg_buf[j * 9 + 5] = <double>st[5]
            seg_buf[j * 9 + 6] = <double>st[6]
            seg_buf[j * 9 + 7] = <double>st[7]
            seg_buf[j * 9 + 8] = <double>st[8]

        with nogil:
            _cast_rays_nogil(cx, cy, R, n_ang, ang_buf, n_seg, seg_buf, out_x, out_y, hit_idx)

        pts = []
        hits = set()
        for i in range(n_ang):
            pts.append((out_x[i], out_y[i]))
            if hit_idx[i] >= 0:
                own = (<tuple>segs[hit_idx[i]])[9]
                if own is not None:
                    hits.add(own)
        return (pts, hits)
    finally:
        free(ang_buf)
        free(out_x)
        free(out_y)
        free(hit_idx)
        free(seg_buf)


cdef void _cast_rays_nogil(
    double cx, double cy, double R,
    Py_ssize_t n_ang, const double *angles,
    Py_ssize_t n_seg, const double *seg_buf,
    double *out_x, double *out_y, Py_ssize_t *hit_idx
) noexcept nogil:
    cdef Py_ssize_t i, j, base, best_j
    cdef double a, dx, dy, best, rx, ry, sx, sy, cross_rs, minx, maxx, miny, maxy, den, t, u
    for i in range(n_ang):
        a = angles[i]
        dx = cos(a)
        dy = sin(a)
        best = R
        best_j = -1
        for j in range(n_seg):
            base = j * 9
            minx = seg_buf[base + 5]
            maxx = seg_buf[base + 6]
            if dx > 0.0:
                if maxx < 0.0:
                    continue
            elif dx < 0.0:
                if minx > 0.0:
                    continue
            miny = seg_buf[base + 7]
            maxy = seg_buf[base + 8]
            if dy > 0.0:
                if maxy < 0.0:
                    continue
            elif dy < 0.0:
                if miny > 0.0:
                    continue
            sx = seg_buf[base + 2]
            sy = seg_buf[base + 3]
            den = dx * sy - dy * sx
            if -1e-12 < den < 1e-12:
                continue
            cross_rs = seg_buf[base + 4]
            t = cross_rs / den
            if 1e-6 < t < best:
                rx = seg_buf[base + 0]
                ry = seg_buf[base + 1]
                u = (rx * dy - ry * dx) / den
                if -1e-9 <= u <= 1.000000001:
                    best = t
                    best_j = j
        out_x[i] = cx + dx * best
        out_y[i] = cy + dy * best
        hit_idx[i] = best_j


# =============================================================================
# 3. LIVE 60 FPS ELEVATION & ISO 2.5D HEIGHTMAP KERNELS (map_canvas/elevation.py)
# =============================================================================

cdef inline double _hash2_c(int64_t ix, int64_t iy, int64_t seed) noexcept nogil:
    cdef uint32_t n = <uint32_t>(
        <uint64_t>ix * 374761393ULL
        + <uint64_t>iy * 668265263ULL
        + <uint64_t>seed * 1442695041ULL
    )
    n = (n ^ (n >> 13)) * 1274126177U
    n = n ^ (n >> 16)
    return <double>n * (1.0 / 4294967296.0)


cdef inline double _elev_vnoise_c(double x, double y, int64_t seed) noexcept nogil:
    cdef int64_t ix = <int64_t>floor(x)
    cdef int64_t iy = <int64_t>floor(y)
    cdef double fx = x - ix
    cdef double fy = y - iy
    cdef double ux = fx * fx * (3.0 - 2.0 * fx)
    cdef double uy = fy * fy * (3.0 - 2.0 * fy)
    cdef double a = _hash2_c(ix, iy, seed)
    cdef double b = _hash2_c(ix + 1, iy, seed)
    cdef double c = _hash2_c(ix, iy + 1, seed)
    cdef double d = _hash2_c(ix + 1, iy + 1, seed)
    return a + (b - a) * ux + (c - a) * uy + (a - b - c + d) * ux * uy


cpdef double elev_vnoise(double x, double y, int64_t seed) noexcept nogil:
    return _elev_vnoise_c(x, y, seed)


cpdef double elev_fbm(double x, double y, int64_t seed, int octaves=3) noexcept nogil:
    cdef double val = 0.0
    cdef double amp = 0.5
    cdef double freq = 1.0
    cdef double norm = 0.0
    cdef int i
    for i in range(octaves):
        val += _elev_vnoise_c(x * freq, y * freq, seed + i * 97) * amp
        norm += amp
        amp *= 0.5
        freq *= 2.03
    if norm < 1e-6:
        norm = 1e-6
    return val / norm


cpdef double elev_ridged(double x, double y, int64_t seed, int octaves=3) noexcept nogil:
    cdef double val = 0.0
    cdef double amp = 0.55
    cdef double freq = 1.0
    cdef double norm = 0.0
    cdef double n
    cdef int i
    for i in range(octaves):
        n = 1.0 - fabs(_elev_vnoise_c(x * freq, y * freq, seed + 511 + i * 131) * 2.0 - 1.0)
        val += (n * n) * amp
        norm += amp
        amp *= 0.48
        freq *= 2.1
    if norm < 1e-6:
        norm = 1e-6
    return val / norm


cpdef double elev_smooth_terrace(double h, double step, double sharpness) noexcept nogil:
    cdef double k, base, f, p, sf
    if sharpness <= 0.01 or step <= 0.1:
        return h
    k = h / step
    base = floor(k)
    f = k - base
    p = 1.0 + sharpness * 5.0
    if f < 0.5:
        sf = 0.5 * c_pow(2.0 * f, p)
    else:
        sf = 1.0 - 0.5 * c_pow(2.0 * (1.0 - f), p)
    return (base + sf) * step


cdef inline double _smoothstep_c(double edge0, double edge1, double x) noexcept nogil:
    cdef double t
    if edge1 <= edge0:
        return 1.0 if x >= edge1 else 0.0
    t = (x - edge0) / (edge1 - edge0)
    if t <= 0.0:
        return 0.0
    if t >= 1.0:
        return 1.0
    return t * t * (3.0 - 2.0 * t)


cpdef double settlement_flatten_factor_fast(double x_ft, double y_ft, object s_list):
    cdef double best = 0.0
    cdef double sx, sy, r_in, r_out, dx, dy, d2, f
    cdef tuple tup
    cdef Py_ssize_t i, n = len(s_list)
    for i in range(n):
        tup = <tuple>s_list[i]
        sx = <double>tup[0]
        sy = <double>tup[1]
        r_in = <double>tup[2]
        r_out = <double>tup[3]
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
            f = 1.0 - _smoothstep_c(r_in, r_out, sqrt(d2))
            if f > best:
                best = f
    return best


cpdef tuple eval_grading_blends(
    double x_ft, double y_ft, double t_flat_in,
    object buildings, object road_segs
):
    """Fused C evaluation of building-cluster flattening, road-corridor flattening,
    building-pad grading, and road-deck flattening with interpolated endpoint heights.

    `buildings` entries: (bminx, bminy, bmaxx, bmaxy, pad_h, ...)
    `road_segs` entries: (ax, ay, dx, dy, l2, hw, minx, maxx, miny, maxy, ha, hb)

    Returns (t_flat, bld_w_max, bld_h, road_w_max, road_h).
    """
    cdef double t_flat = t_flat_in
    cdef double bminx, bminy, bmaxx, bmaxy, pad_h, dx, dy, d, f, w
    cdef double ax, ay, rdx, rdy, l2, hw, minx, maxx, miny, maxy, ha, hb
    cdef double corridor_out, corridor_in, x_lo, x_hi, y_lo, y_hi, u, cx, cy, d2, outer, inner
    cdef double bld_w_sum = 0.0, bld_h_sum = 0.0, bld_w_max = 0.0
    cdef double road_w_sum = 0.0, road_h_sum = 0.0, road_w_max = 0.0
    cdef Py_ssize_t i, nb = len(buildings), nr = len(road_segs)
    cdef tuple tup

    # Single pass over buildings: computes both t_flat (<=110ft) and pad grading (<=14ft)
    for i in range(nb):
        tup = <tuple>buildings[i]
        bminx = <double>tup[0]
        bminy = <double>tup[1]
        bmaxx = <double>tup[2]
        bmaxy = <double>tup[3]
        if x_ft < bminx - 110.0 or x_ft > bmaxx + 110.0 or y_ft < bminy - 110.0 or y_ft > bmaxy + 110.0:
            continue
        if x_ft < bminx:
            dx = bminx - x_ft
        elif x_ft > bmaxx:
            dx = x_ft - bmaxx
        else:
            dx = 0.0
        if y_ft < bminy:
            dy = bminy - y_ft
        elif y_ft > bmaxy:
            dy = y_ft - bmaxy
        else:
            dy = 0.0
        d = hypot(dx, dy)
        if t_flat < 1.0:
            if d <= 45.0:
                t_flat = 1.0
            elif d < 110.0:
                f = 1.0 - _smoothstep_c(45.0, 110.0, d)
                if f > t_flat:
                    t_flat = f
        if d < 14.0:
            pad_h = <double>tup[4]
            w = 1.0 if d <= 2.0 else (1.0 - _smoothstep_c(2.0, 14.0, d))
            bld_w_sum += w
            bld_h_sum += w * pad_h
            if w > bld_w_max:
                bld_w_max = w

    # Single pass over road_segs: computes both t_flat corridor and flat road deck height
    for i in range(nr):
        tup = <tuple>road_segs[i]
        ax = <double>tup[0]
        ay = <double>tup[1]
        rdx = <double>tup[2]
        rdy = <double>tup[3]
        l2 = <double>tup[4]
        hw = <double>tup[5]
        minx = <double>tup[6]
        maxx = <double>tup[7]
        miny = <double>tup[8]
        maxy = <double>tup[9]
        corridor_out = hw + 95.0
        if rdx >= 0.0:
            x_lo = ax - corridor_out
            x_hi = ax + rdx + corridor_out
        else:
            x_lo = ax + rdx - corridor_out
            x_hi = ax + corridor_out
        if x_ft < x_lo or x_ft > x_hi:
            continue
        if rdy >= 0.0:
            y_lo = ay - corridor_out
            y_hi = ay + rdy + corridor_out
        else:
            y_lo = ay + rdy - corridor_out
            y_hi = ay + corridor_out
        if y_ft < y_lo or y_ft > y_hi:
            continue

        if l2 < 1e-6:
            u = 0.0
            d2 = (x_ft - ax) * (x_ft - ax) + (y_ft - ay) * (y_ft - ay)
        else:
            u = ((x_ft - ax) * rdx + (y_ft - ay) * rdy) / l2
            if u < 0.0:
                u = 0.0
            elif u > 1.0:
                u = 1.0
            cx = ax + u * rdx
            cy = ay + u * rdy
            d2 = (x_ft - cx) * (x_ft - cx) + (y_ft - cy) * (y_ft - cy)

        if t_flat < 1.0:
            corridor_in = hw + 38.0
            if d2 <= corridor_in * corridor_in:
                t_flat = 1.0
            elif d2 < corridor_out * corridor_out:
                f = 1.0 - _smoothstep_c(corridor_in, corridor_out, sqrt(d2))
                if f > t_flat:
                    t_flat = f

        outer = hw + 20.0
        if d2 < outer * outer:
            d = sqrt(d2)
            inner = hw + 2.5
            w = 1.0 if d <= inner else (1.0 - _smoothstep_c(inner, outer, d))
            ha = <double>tup[10]
            hb = <double>tup[11]
            road_w_sum += w
            road_h_sum += w * (ha + u * (hb - ha))
            if w > road_w_max:
                road_w_max = w

    return (
        t_flat,
        bld_w_max,
        (bld_h_sum / bld_w_sum) if bld_w_sum > 1e-6 else 0.0,
        road_w_max,
        (road_h_sum / road_w_sum) if road_w_sum > 1e-6 else 0.0,
    )


# =============================================================================
# 4. WORLD MIPMAP TILE RENDERER (world_assets.py) — pure C, nogil!
# =============================================================================

cdef inline double _world_elev_c(
    double x, double y, int64_t seed,
    double cx, double cy, double inv_hw, double inv_hh,
    double freq, int mode_id, double meander_phase, double cos_p, double sin_p,
) noexcept nogil:
    cdef double n = fbm_2d(x * freq, y * freq, seed, 3) * 2.0 - 1.0
    cdef double nx = (x - cx) * inv_hw
    cdef double ny = (y - cy) * inv_hh
    cdef double t, coast, cascade, meander, valley, flanks, basin, lake_carve, ridge, sea_slope, islands
    if mode_id == 0:  # coastal_ridge
        t = -nx - 0.65
        coast = (-0.45 * t * (1.0 / 0.35)) if t > 0.0 else 0.0
        t = (nx + 0.12) * (1.0 / 0.24)
        cascade = 0.55 * exp(-(t * t))
        return n * 0.72 + coast + cascade - 0.06
    elif mode_id == 1:  # inland_river_valley
        meander = 0.28 * sin(ny * 2.4 + meander_phase)
        t = (nx - meander) * (1.0 / 0.32)
        valley = -0.34 * exp(-(t * t))
        t = fabs(nx - meander)
        if t > 0.0:
            t = c_pow(t, 1.3)
        if t > 1.0:
            t = 1.0
        flanks = 0.36 * t
        return n * 0.58 + valley + flanks + 0.06
    elif mode_id == 2:  # highland_lakes
        basin = fbm_2d(x * freq * 1.45, y * freq * 1.45, seed + 313, 2)
        t = 0.34 - basin
        lake_carve = (-0.95 * t * (1.0 / 0.34)) if t > 0.0 else 0.0
        t = (ny + 0.15 * sin(nx * 2.0)) * (1.0 / 0.45)
        ridge = 0.34 * exp(-(t * t))
        return n * 0.62 + ridge + lake_carve + 0.14
    else:  # coast_islands
        t = (nx * cos_p + ny * sin_p) - 0.12
        sea_slope = (-0.42 * t) if t > 0.0 else 0.0
        islands = 0.46 * (fbm_2d(x * freq * 2.1, y * freq * 2.1, seed + 701, 2) - 0.45)
        return n * 0.64 + sea_slope + islands - 0.08


cdef inline double _world_moist_c(
    double x, double y, int64_t seed,
    double cx, double inv_hw, double freq_m, int mode_id,
) noexcept nogil:
    cdef double m = fbm_2d(x * freq_m, y * freq_m, seed + 509, 3)
    cdef double nx = (x - cx) * inv_hw
    cdef double bias, t
    if mode_id == 0:
        bias = -0.22 * nx
    elif mode_id == 1:
        t = nx * (1.0 / 0.45)
        bias = 0.14 * exp(-(t * t))
    elif mode_id == 2:
        bias = 0.08
    else:
        bias = 0.12
    m += bias
    if m < 0.0:
        return 0.0
    if m > 1.0:
        return 1.0
    return m


cdef inline uint32_t _tile_hash_u32(int64_t a, int64_t b, int64_t seed) noexcept nogil:
    cdef uint32_t n = (
        <uint32_t>(<uint64_t>a * 374761393ULL)
        + <uint32_t>(<uint64_t>b * 668265263ULL)
        + <uint32_t>(<uint64_t>seed * 1442695041ULL)
    )
    n = (n ^ (n >> 13)) * 1274126177U
    return n ^ (n >> 16)


cdef inline uint8_t _clamp_u8(double v) noexcept nogil:
    if v <= 0.0:
        return 0
    if v >= 255.0:
        return 255
    return <uint8_t>(v + 0.5)


def render_world_tile_bgra(
    int tile_px,
    double left_ft,
    double top_ft,
    double step_ft,
    int64_t seed,
    double x0,
    double y0,
    double W,
    double H,
    int mode_id,
    double meander_phase,
    double cos_p,
    double sin_p,
    bint bake_dots=True,
):
    """Render a seamless BGRA (QImage.Format_RGB32) world terrain mipmap tile in pure C nogil.

    Computes exact WorldGen elevation + moisture + biome shading + finite-difference hillshading
    + shoreline rims + optional baked forest/scrub/rock micro-canopy dots in a single C pass.
    """
    if tile_px <= 0:
        return b""

    cdef bytearray out_ba = bytearray(tile_px * tile_px * 4)
    cdef unsigned char[:] out = out_ba

    cdef double cx = x0 + W * 0.5
    cdef double cy = y0 + H * 0.5
    cdef double inv_hw = 2.0 / (W if W > 1.0 else 1.0)
    cdef double inv_hh = 2.0 / (H if H > 1.0 else 1.0)
    cdef double scale_w = W if W > 12000.0 else 12000.0
    cdef double freq_e = 3.2 / scale_w
    cdef double freq_m = 3.6 / scale_w
    cdef double water_thr = -0.42
    cdef double fx, fy, e, m, grain, shade, r, g, b, t, u
    cdef double dx_e, dy_e, slope_scale
    cdef int stride = tile_px + 1
    cdef int px, py, off, ox, oy, sx, sy, rad
    cdef int gx, gy, ci, cj, c_step
    cdef double cell_ft, wx, wy, roll, r1, r2, dot_odd
    cdef double dr, dg, db, da, inv_a
    cdef uint32_t h_u32
    cdef int64_t tx_i, ty_i

    cdef double *e_grid = <double *>malloc(stride * stride * sizeof(double))
    if e_grid == NULL:
        raise MemoryError("Failed to allocate elevation tile scratch buffer")

    try:
        with nogil:
            # Pass 1: Sample (tile_px + 1) x (tile_px + 1) elevation grid for exact seamless hillshading
            for py in range(stride):
                fy = top_ft + (<double>py + 0.5) * step_ft
                for px in range(stride):
                    fx = left_ft + (<double>px + 0.5) * step_ft
                    e_grid[py * stride + px] = _world_elev_c(
                        fx, fy, seed, cx, cy, inv_hw, inv_hh,
                        freq_e, mode_id, meander_phase, cos_p, sin_p,
                    )

            # Adaptive slope normalization so hillshading reads crisply at every zoom level
            slope_scale = 26.0 / (step_ft * freq_e * 25.0 + 1.0)
            if slope_scale > 18.0:
                slope_scale = 18.0
            elif slope_scale < 2.5:
                slope_scale = 2.5

            # Pass 2: Shade every pixel (BGRA Format_RGB32) using biome + elevation + hillshade
            off = 0
            for py in range(tile_px):
                fy = top_ft + (<double>py + 0.5) * step_ft
                ty_i = <int64_t>floor(fy / (step_ft if step_ft > 1e-6 else 1.0))
                for px in range(tile_px):
                    fx = left_ft + (<double>px + 0.5) * step_ft
                    tx_i = <int64_t>floor(fx / (step_ft if step_ft > 1e-6 else 1.0))
                    e = e_grid[py * stride + px]
                    h_u32 = _tile_hash_u32(tx_i, ty_i, seed)
                    grain = (<double>h_u32 * (1.0 / 4294967296.0) - 0.5) * 0.085

                    if e + grain * 0.25 < water_thr:
                        # Deep ocean -> cerulean shallows -> bright coastal surf band
                        t = (water_thr - e) * 1.45
                        if t < 0.0:
                            t = 0.0
                        elif t > 1.0:
                            t = 1.0
                        if t < 0.06:
                            # Soft shallow turquoise edge
                            u = t * (1.0 / 0.06)
                            r = 120.0 - u * 44.0
                            g = 172.0 - u * 36.0
                            b = 198.0 - u * 16.0
                        else:
                            r = 66.0 - t * 38.0
                            g = 126.0 - t * 62.0
                            b = 176.0 - t * 72.0
                        r += grain * 36.0
                        g += grain * 42.0
                        b += grain * 48.0
                    else:
                        m = _world_moist_c(fx, fy, seed, cx, inv_hw, freq_m, mode_id)
                        dx_e = e_grid[py * stride + (px + 1)] - e
                        dy_e = e_grid[(py + 1) * stride + px] - e
                        shade = 1.0 - (dx_e + dy_e) * slope_scale
                        if shade < 0.74:
                            shade = 0.74
                        elif shade > 1.24:
                            shade = 1.24

                        if e < water_thr + 0.032:
                            # Warm sandy/earthy coastal beach bank
                            r, g, b = 178.0, 162.0, 118.0
                        elif e < -0.24 and m > 0.54:
                            # Marshland
                            r, g, b = 64.0, 96.0, 68.0
                        elif e > 0.62:
                            # Alpine rock & snow-dusted ridges
                            t = (e - 0.62) * 2.2
                            if t > 1.0:
                                t = 1.0
                            r = 114.0 + t * 88.0
                            g = 118.0 + t * 92.0
                            b = 124.0 + t * 96.0
                        elif e > 0.32 and m < 0.45:
                            # Dry upland scrub / plateau
                            r, g, b = 148.0, 138.0, 96.0
                        elif m > 0.48 or (e > 0.02 and e < 0.56 and m > 0.36):
                            # Lush temperate forest
                            t = (m - 0.36) * 1.4
                            if t < 0.0:
                                t = 0.0
                            elif t > 1.0:
                                t = 1.0
                            r = 56.0 - t * 12.0
                            g = 96.0 - t * 14.0
                            b = 54.0 - t * 6.0
                        else:
                            # Rolling grassland / meadow
                            t = (e - water_thr) * 0.9
                            if t < 0.0:
                                t = 0.0
                            elif t > 1.0:
                                t = 1.0
                            r = 98.0 + t * 28.0
                            g = 132.0 + t * 14.0
                            b = 74.0 + t * 12.0

                        r = r * shade + grain * 54.0
                        g = g * shade + grain * 58.0
                        b = b * shade + grain * 44.0

                    out[off] = _clamp_u8(b)
                    out[off + 1] = _clamp_u8(g)
                    out[off + 2] = _clamp_u8(r)
                    out[off + 3] = 255
                    off += 4

            # Pass 3: Bake crisp biome foliage/rock canopy stipple directly into the tile (zero Qt drawEllipse calls!)
            if bake_dots and step_ft <= 260.0 and step_ft >= 0.4:
                c_step = 7  # one deterministic feature cell per ~7x7 tile pixels
                cell_ft = step_ft * (<double>c_step)
                ci = <int>floor(left_ft / cell_ft) - 1
                cj = <int>floor(top_ft / cell_ft) - 1
                for gy in range(cj, cj + (tile_px // c_step) + 3):
                    for gx in range(ci, ci + (tile_px // c_step) + 3):
                        h_u32 = _tile_hash_u32(gx * 7 + 1, gy * 13 + 5, seed + 77)
                        roll = <double>h_u32 * (1.0 / 4294967296.0)
                        if roll > 0.62:
                            continue
                        r1 = <double>_tile_hash_u32(gx, gy, seed + 31) * (1.0 / 4294967296.0)
                        r2 = <double>_tile_hash_u32(gy, gx, seed + 57) * (1.0 / 4294967296.0)
                        wx = (<double>gx + r1) * cell_ft
                        wy = (<double>gy + r2) * cell_ft
                        px = <int>floor((wx - left_ft) / step_ft)
                        py = <int>floor((wy - top_ft) / step_ft)
                        if px < 1 or px >= tile_px - 1 or py < 1 or py >= tile_px - 1:
                            continue
                        e = e_grid[py * stride + px]
                        if e < water_thr + 0.03:
                            continue
                        m = _world_moist_c(wx, wy, seed, cx, inv_hw, freq_m, mode_id)
                        if e > 0.62:
                            # Alpine rock cluster
                            dot_odd = 0.28
                            dr, dg, db, da, rad = 148.0, 152.0, 160.0, 0.55, 1
                        elif e > 0.32 and m < 0.45:
                            # Scrub bush tuft
                            dot_odd = 0.26
                            dr, dg, db, da, rad = 112.0, 118.0, 66.0, 0.52, 1
                        elif m > 0.48 or (e > 0.02 and e < 0.56 and m > 0.36):
                            # Forest tree canopy crown (rich dark green + sunlit top-left dot!)
                            dot_odd = 0.60
                            dr, dg, db, da, rad = 28.0, 74.0, 36.0, 0.68, 2
                        else:
                            # Meadow shrub / grass tuft
                            dot_odd = 0.14
                            dr, dg, db, da, rad = 74.0, 118.0, 54.0, 0.48, 1

                        if roll > dot_odd:
                            continue
                        inv_a = 1.0 - da
                        for oy in range(-rad, rad + 1):
                            sy = py + oy
                            if sy < 0 or sy >= tile_px:
                                continue
                            for ox in range(-rad, rad + 1):
                                if ox * ox + oy * oy > rad * rad + 1:
                                    continue
                                sx = px + ox
                                if sx < 0 or sx >= tile_px:
                                    continue
                                off = (sy * tile_px + sx) * 4
                                out[off] = _clamp_u8(out[off] * inv_a + db * da)
                                out[off + 1] = _clamp_u8(out[off + 1] * inv_a + dg * da)
                                out[off + 2] = _clamp_u8(out[off + 2] * inv_a + dr * da)
                        # Sunlit canopy highlight dot on forest crowns
                        if rad >= 2 and px - 1 >= 0 and py - 1 >= 0:
                            off = ((py - 1) * tile_px + (px - 1)) * 4
                            out[off] = _clamp_u8(out[off] * 0.55 + 62.0 * 0.45)
                            out[off + 1] = _clamp_u8(out[off + 1] * 0.55 + 132.0 * 0.45)
                            out[off + 2] = _clamp_u8(out[off + 2] * 0.55 + 68.0 * 0.45)
    finally:
        free(e_grid)

    return bytes(out_ba)


# =============================================================================
# 5. WORLDGEN SNAP & CURVE BUILDING PACKER (worldgen2.py) — C speed!
# =============================================================================

def snap_to_nearest_road_fast(double x, double y, double max_snap, list road_entries):
    """Find closest point on any road segment in `road_entries` within `max_snap`.

    Each entry is `(rx0, ry0, rx1, ry1, pts)` where `(rx0, ry0, rx1, ry1)` is the
    road's precomputed AABB and `pts` is a list of `(px, py)` vertices.
    """
    cdef double best_x = x
    cdef double best_y = y
    cdef double best_d = max_snap
    cdef double best_d2 = max_snap * max_snap
    cdef Py_ssize_t i, n_roads = len(road_entries), j, n_pts
    cdef double rx0, ry0, rx1, ry1, x1, y1, x2, y2, dx, dy, l2, t, px, py, ex, ey, d2
    cdef tuple entry
    cdef list pts
    cdef tuple p_prev, p_cur

    for i in range(n_roads):
        entry = <tuple>road_entries[i]
        rx0 = <double>entry[0]
        if x < rx0 - best_d:
            continue
        rx1 = <double>entry[2]
        if x > rx1 + best_d:
            continue
        ry0 = <double>entry[1]
        if y < ry0 - best_d:
            continue
        ry1 = <double>entry[3]
        if y > ry1 + best_d:
            continue

        pts = <list>entry[4]
        n_pts = len(pts)
        if n_pts < 2:
            continue
        p_prev = <tuple>pts[0]
        x1 = <double>p_prev[0]
        y1 = <double>p_prev[1]
        for j in range(1, n_pts):
            p_cur = <tuple>pts[j]
            x2 = <double>p_cur[0]
            y2 = <double>p_cur[1]
            dx = x2 - x1
            dy = y2 - y1
            l2 = dx * dx + dy * dy
            if l2 > 1e-9:
                t = ((x - x1) * dx + (y - y1) * dy) / l2
                if t < 0.0:
                    t = 0.0
                elif t > 1.0:
                    t = 1.0
                px = x1 + t * dx
                py = y1 + t * dy
                ex = x - px
                ey = y - py
                d2 = ex * ex + ey * ey
                if d2 < best_d2:
                    best_d2 = d2
                    best_d = sqrt(d2)
                    best_x = px
                    best_y = py
            x1 = x2
            y1 = y2

    return (best_x, best_y)


cdef inline void _sample_curve_c(
    double *ex, double *ey, double *cum, int n_pts, double total_len,
    double dist_s, double *out_x, double *out_y,
) noexcept nogil:
    cdef int lo = 0, hi = n_pts - 2, mid
    cdef double span, t
    if dist_s <= 0.0:
        out_x[0] = ex[0]
        out_y[0] = ey[0]
        return
    if dist_s >= total_len:
        out_x[0] = ex[n_pts - 1]
        out_y[0] = ey[n_pts - 1]
        return
    while lo < hi:
        mid = (lo + hi) >> 1
        if cum[mid + 1] < dist_s:
            lo = mid + 1
        else:
            hi = mid
    span = cum[lo + 1] - cum[lo]
    t = (dist_s - cum[lo]) / span if span > 1e-6 else 0.0
    out_x[0] = ex[lo] + (ex[lo + 1] - ex[lo]) * t
    out_y[0] = ey[lo] + (ey[lo + 1] - ey[lo]) * t


def pack_curve_buildings_fast(
    list edge_pts,
    double road_w,
    double setback,
    double gap,
    double inward_x,
    double inward_y,
    list candidates,
    list road_seg_boxes,
    list placed_polys,
    int64_t seed,
    double x0,
    double y0,
    double W,
    double H,
    int mode_id,
    double meander_phase,
    double cos_p,
    double sin_p,
):
    """Pack rotated buildings along a curved street polyline in pure C (curve sampling + water + SAT clearance).

    `candidates` is a list of `(skip_flag, bw, bh)` tuples pre-rolled in Python.
    Returns list of `(cand_idx, bcx, bcy, bw, bh, angle_deg, corners)` and mutates `placed_polys` in-place.
    """
    cdef int n_pts = len(edge_pts)
    if n_pts < 2 or not candidates:
        return []

    cdef double *ex = <double *>malloc(n_pts * sizeof(double))
    cdef double *ey = <double *>malloc(n_pts * sizeof(double))
    cdef double *cum = <double *>malloc(n_pts * sizeof(double))
    if ex == NULL or ey == NULL or cum == NULL:
        if ex != NULL: free(ex)
        if ey != NULL: free(ey)
        if cum != NULL: free(cum)
        raise MemoryError("Failed to allocate curve buffers")

    cdef list results = []
    cdef int i, n_cands = len(candidates), ci = 0, k
    cdef double total_len = 0.0, cur = 12.0
    cdef double bw, bh, along, px, py, ax, ay, bx, by, tdx, tdy, tlen, ux, uy, nx, ny
    cdef double off, bcx, bcy, br, angle_deg, rad, ca, sa, hw, hh
    cdef double cx_w = x0 + W * 0.5, cy_w = y0 + H * 0.5
    cdef double inv_hw = 2.0 / (W if W > 1.0 else 1.0)
    cdef double inv_hh = 2.0 / (H if H > 1.0 else 1.0)
    cdef double freq_e = 3.2 / (W if W > 12000.0 else 12000.0)
    cdef tuple pt_t, cand
    cdef bint skip_flag
    cdef list corners

    try:
        for i in range(n_pts):
            pt_t = <tuple>edge_pts[i]
            ex[i] = <double>pt_t[0]
            ey[i] = <double>pt_t[1]
            if i == 0:
                cum[0] = 0.0
            else:
                total_len += hypot(ex[i] - ex[i - 1], ey[i] - ey[i - 1])
                cum[i] = total_len

        if total_len < 42.0:
            return results

        while cur < total_len - 18.0 and ci < n_cands:
            cand = <tuple>candidates[ci]
            ci += 1
            skip_flag = <bint>cand[0]
            if skip_flag:
                cur += 24.0
                continue
            bw = <double>cand[1]
            bh = <double>cand[2]
            if cur + bw > total_len - 8.0:
                break
            along = cur + bw * 0.5
            _sample_curve_c(ex, ey, cum, n_pts, total_len, along, &px, &py)
            _sample_curve_c(ex, ey, cum, n_pts, total_len, (along - bw * 0.42) if along > bw * 0.42 else 0.0, &ax, &ay)
            _sample_curve_c(ex, ey, cum, n_pts, total_len, (along + bw * 0.42) if along + bw * 0.42 < total_len else total_len, &bx, &by)
            tdx = bx - ax
            tdy = by - ay
            tlen = hypot(tdx, tdy)
            if tlen < 1e-4:
                cur += 16.0
                continue
            ux = tdx / tlen
            uy = tdy / tlen
            nx = -uy
            ny = ux
            if (inward_x - px) * nx + (inward_y - py) * ny < 0.0:
                nx = -nx
                ny = -ny
            angle_deg = floor(atan2(uy, ux) * 572.9577951308232 + 0.5) * 0.1

            off = road_w * 0.5 + setback + bh * 0.5
            bcx = px + nx * off
            bcy = py + ny * off

            # Fast inline C elevation water check
            if _world_elev_c(bcx, bcy, seed, cx_w, cy_w, inv_hw, inv_hh, freq_e, mode_id, meander_phase, cos_p, sin_p) < -0.42:
                cur += bw + gap
                continue

            rad = angle_deg * 0.017453292519943295
            ca = cos(rad)
            sa = sin(rad)
            hw = bw * 0.5
            hh = bh * 0.5
            corners = [
                (bcx + (-hw) * ca - (-hh) * sa, bcy + (-hw) * sa + (-hh) * ca),
                (bcx + (hw) * ca - (-hh) * sa,  bcy + (hw) * sa + (-hh) * ca),
                (bcx + (hw) * ca - (hh) * sa,   bcy + (hw) * sa + (hh) * ca),
                (bcx + (-hw) * ca - (hh) * sa,  bcy + (-hw) * sa + (hh) * ca),
            ]
            br = 0.5 * hypot(bw, bh)
            if not check_building_clear(bcx, bcy, br, corners, road_seg_boxes, placed_polys, 3.0):
                cur += 14.0
                continue

            placed_polys.append((bcx, bcy, br, corners))
            results.append((ci - 1, bcx, bcy, bw, bh, angle_deg))
            cur += bw + gap
    finally:
        free(ex)
        free(ey)
        free(cum)

    return results

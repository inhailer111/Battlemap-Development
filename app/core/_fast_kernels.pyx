# cython: language_level=3, boundscheck=False, wraparound=False, cdivision=True, initializedcheck=False
"""Native C-speed math kernels for InfinityGrid Tabletop (worldgen, 2D raycast vision, elevation).

Every caller imports from `core._fast_kernels` inside a `try/except ImportError` block so the app
always runs seamlessly in pure Python if the extension has not been compiled on a given platform.
"""

from libc.math cimport floor, sqrt, fabs, sin, cos, hypot, pow as c_pow
from libc.stdlib cimport malloc, free
from libc.stdint cimport uint64_t, uint32_t, int64_t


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

"""Procedural Illustrated / Hand-Painted VTT Seamless Texture Atlas.

Generates deterministic, tileable (zero-seam wrap-around) QPixmap / QBrush
patterns once lazily and caches them at full-res (192x192) and fast low-res
(64x64) tiers so 2D GM, Local F10 Player, and generated-world views stay
locked at 60 FPS with zero per-frame allocations.
"""

from __future__ import annotations

import math
import random
from typing import Dict, Tuple

from PySide6.QtCore import Qt, QPointF, QRectF, QLineF
from PySide6.QtGui import (
    QBrush, QColor, QLinearGradient, QPainter, QPainterPath, QPen,
    QPixmap, QPixmapCache, QPolygonF, QTransform,
)

TILE_SZ = 192
LOW_SZ = 64

_PIXMAP_CACHE: Dict[tuple, QPixmap] = {}
_BRUSH_CACHE: Dict[tuple, QBrush] = {}
_ROOF_PM_CACHE: Dict[tuple, QPixmap] = {}
_ROOF_PM_MAX = 160
_CACHE_LIMIT_SET = False


def _ensure_qt_pixmap_cache():
    global _CACHE_LIMIT_SET
    if not _CACHE_LIMIT_SET:
        _CACHE_LIMIT_SET = True
        try:
            if QPixmapCache.cacheLimit() < 128 * 1024:
                QPixmapCache.setCacheLimit(128 * 1024)
        except Exception:
            pass

# Edge/rim border colors for illustrated terrain strokes & shorelines
TERRAIN_EDGE_COLORS: Dict[str, Tuple[str, int, float]] = {
    # terrain_name: (edge_hex, alpha, extra_width_units)
    "Grass":    ("#3b5e2b", 155, 16.0),
    "Forest":   ("#1b3a22", 185, 18.0),
    "Water":    ("#c9b88c", 180, 22.0),  # sandy/earthy shoreline bank!
    "Sand":     ("#b39860", 155, 16.0),
    "Farmland": ("#6b5530", 175, 16.0),
    "Scrub":    ("#7b6c46", 155, 16.0),
    "Rock":     ("#3f444c", 195, 16.0),
    "Snow":     ("#94b4d1", 170, 18.0),
}

TERRAIN_INNER_RIM: Dict[str, Tuple[str, int]] = {
    "Water": ("#93d5f5", 130),  # shallow shoreline foam highlight
    "Snow":  ("#ffffff", 145),  # bright snowdrift rim
    "Rock":  ("#cfd6de", 85),   # stone top bevel
}

# Road shoulder/curb look per style
ROAD_EDGE_SPEC: Dict[str, Tuple[str, int, float, str, int, float]] = {
    # style: (outer_hex, outer_alpha, outer_extra_u, inner_bevel_hex, inner_alpha, inner_extra_u)
    "Paved":       ("#232833", 230, 16.0, "#8d96a6", 145, 7.0),
    "Cobblestone": ("#423b32", 225, 14.0, "#bfb098", 135, 6.0),
    "Dirt":        ("#5c4428", 135, 22.0, "#7c603c", 95,  10.0),
}


def _wrap_offsets(sz: int):
    return (-sz, 0, sz)


def _new_tile(base_hex: str | None = None, sz: int = TILE_SZ) -> Tuple[QPixmap, QPainter]:
    pm = QPixmap(sz, sz)
    if base_hex is None:
        pm.fill(Qt.transparent)
    else:
        pm.fill(QColor(base_hex))
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    return pm, p


def _draw_wrap_ellipse(p: QPainter, x: float, y: float, rx: float, ry: float, sz: int = TILE_SZ):
    for ox in _wrap_offsets(sz):
        px = x + ox
        if px + rx < 0 or px - rx > sz:
            continue
        for oy in _wrap_offsets(sz):
            py = y + oy
            if py + ry < 0 or py - ry > sz:
                continue
            p.drawEllipse(QPointF(px, py), rx, ry)


def _draw_wrap_poly(p: QPainter, pts, sz: int = TILE_SZ):
    xs = [pt[0] for pt in pts]
    ys = [pt[1] for pt in pts]
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    for ox in _wrap_offsets(sz):
        if x1 + ox < 0 or x0 + ox > sz:
            continue
        for oy in _wrap_offsets(sz):
            if y1 + oy < 0 or y0 + oy > sz:
                continue
            p.drawPolygon(QPolygonF([QPointF(px + ox, py + oy) for px, py in pts]))


def _draw_wrap_path(p: QPainter, path: QPainterPath, sz: int = TILE_SZ):
    br = path.boundingRect()
    for ox in _wrap_offsets(sz):
        if br.right() + ox < -4 or br.left() + ox > sz + 4:
            continue
        for oy in _wrap_offsets(sz):
            if br.bottom() + oy < -4 or br.top() + oy > sz + 4:
                continue
            p.save()
            p.translate(ox, oy)
            p.drawPath(path)
            p.restore()


# ------------------------------------------------------------------ Ground Terrains
def _make_grass_tile() -> QPixmap:
    rng = random.Random(101)
    pm, p = _new_tile("#7cab59")
    S = TILE_SZ

    # Soft painterly meadow mottling
    p.setPen(Qt.NoPen)
    for _ in range(38):
        x, y = rng.uniform(0, S), rng.uniform(0, S)
        rx, ry = rng.uniform(14, 34), rng.uniform(12, 28)
        col = rng.choice(["#8fc069", "#699648", "#97c872", "#5d873e"])
        c = QColor(col)
        c.setAlpha(rng.randint(36, 68))
        p.setBrush(c)
        _draw_wrap_ellipse(p, x, y, rx, ry, S)

    # Illustrated grass-blade clusters (shadow base + 3-5 curved blades + bright tip)
    for _ in range(72):
        gx, gy = rng.uniform(0, S), rng.uniform(0, S)
        # Soft tuft shadow
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(34, 62, 22, 65))
        _draw_wrap_ellipse(p, gx + 1.5, gy + 2.0, rng.uniform(5, 8), rng.uniform(2.5, 4.0), S)
        blades = rng.randint(3, 5)
        for b in range(blades):
            ang = -math.pi * 0.5 + (b - (blades - 1) * 0.5) * rng.uniform(0.26, 0.36) + rng.uniform(-0.1, 0.1)
            blen = rng.uniform(6.5, 12.5)
            bx = gx + (b - blades * 0.5) * 2.1
            tx = bx + math.cos(ang) * blen
            ty = gy + math.sin(ang) * blen
            cx = (bx + tx) * 0.5 + rng.uniform(-1.8, 1.8)
            cy = (gy + ty) * 0.5
            path = QPainterPath(QPointF(bx, gy))
            path.quadTo(QPointF(cx, cy), QPointF(tx, ty))
            col = rng.choice(["#3d682a", "#4b7b34", "#b4de82", "#a5d46e"])
            p.setPen(QPen(QColor(col), rng.uniform(1.2, 1.9), Qt.SolidLine, Qt.RoundCap))
            p.setBrush(Qt.NoBrush)
            _draw_wrap_path(p, path, S)

    # Tiny clover & buttercup wildflower flecks
    p.setPen(Qt.NoPen)
    for _ in range(18):
        fx, fy = rng.uniform(0, S), rng.uniform(0, S)
        p.setBrush(QColor(rng.choice(["#fef08a", "#fffbeb", "#fde68a"])))
        _draw_wrap_ellipse(p, fx, fy, 1.6, 1.6, S)

    p.end()
    return pm


def _make_forest_tile() -> QPixmap:
    rng = random.Random(202)
    pm, p = _new_tile("#2f6338")
    S = TILE_SZ

    # Dappled canopy shade & deep mossy patches
    p.setPen(Qt.NoPen)
    for _ in range(42):
        x, y = rng.uniform(0, S), rng.uniform(0, S)
        rx, ry = rng.uniform(14, 34), rng.uniform(12, 30)
        c = QColor(rng.choice(["#224a2a", "#3c7542", "#477f45", "#1c3b22", "#3b5932"]))
        c.setAlpha(rng.randint(42, 78))
        p.setBrush(c)
        _draw_wrap_ellipse(p, x, y, rx, ry, S)

    # Small twigs on forest floor
    for _ in range(14):
        x0, y0 = rng.uniform(0, S), rng.uniform(0, S)
        ang = rng.uniform(0, math.tau)
        ln = rng.uniform(8, 16)
        path = QPainterPath(QPointF(x0, y0))
        path.lineTo(x0 + math.cos(ang) * ln, y0 + math.sin(ang) * ln)
        p.setPen(QPen(QColor("#523a24"), 1.4, Qt.SolidLine, Qt.RoundCap))
        p.setBrush(Qt.NoBrush)
        _draw_wrap_path(p, path, S)

    # Illustrated radiating fern rosettes
    for _ in range(22):
        fx, fy = rng.uniform(0, S), rng.uniform(0, S)
        fronds = rng.randint(4, 6)
        base_a = rng.uniform(0, math.tau)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(14, 34, 18, 90))
        _draw_wrap_ellipse(p, fx + 1.5, fy + 2.0, 9.0, 7.5, S)
        for k in range(fronds):
            a = base_a + k * (math.tau / fronds) + rng.uniform(-0.2, 0.2)
            fl = rng.uniform(8.0, 14.0)
            p.setPen(QPen(QColor(rng.choice(["#53944d", "#66ad59", "#3f7d41"])), 2.1, Qt.SolidLine, Qt.RoundCap))
            p.setBrush(Qt.NoBrush)
            path = QPainterPath(QPointF(fx, fy))
            path.quadTo(
                QPointF(fx + math.cos(a + 0.25) * fl * 0.6, fy + math.sin(a + 0.25) * fl * 0.6),
                QPointF(fx + math.cos(a) * fl, fy + math.sin(a) * fl),
            )
            _draw_wrap_path(p, path, S)

    # Fallen russet/ochre leaves & moss specks
    p.setPen(Qt.NoPen)
    for _ in range(34):
        lx, ly = rng.uniform(0, S), rng.uniform(0, S)
        c = QColor(rng.choice(["#8a6332", "#755228", "#6d8c3c", "#9e733b"]))
        c.setAlpha(185)
        p.setBrush(c)
        _draw_wrap_ellipse(p, lx, ly, rng.uniform(1.8, 3.2), rng.uniform(1.2, 2.2), S)

    p.end()
    return pm


def _make_water_tile() -> QPixmap:
    rng = random.Random(303)
    pm, p = _new_tile("#3d7fb8")
    S = TILE_SZ

    # Layered watercolor depth swells
    p.setPen(Qt.NoPen)
    for _ in range(32):
        x, y = rng.uniform(0, S), rng.uniform(0, S)
        rx, ry = rng.uniform(22, 48), rng.uniform(10, 22)
        c = QColor(rng.choice(["#2f699e", "#5399cf", "#2b5c8a", "#60aad9"]))
        c.setAlpha(rng.randint(36, 72))
        p.setBrush(c)
        _draw_wrap_ellipse(p, x, y, rx, ry, S)

    # Gentle dark wave troughs
    p.setBrush(Qt.NoBrush)
    for _ in range(28):
        wx, wy = rng.uniform(0, S), rng.uniform(0, S)
        wl = rng.uniform(20, 42)
        amp = rng.uniform(2.5, 5.0)
        path = QPainterPath(QPointF(wx, wy))
        path.cubicTo(
            QPointF(wx + wl * 0.33, wy - amp),
            QPointF(wx + wl * 0.66, wy + amp),
            QPointF(wx + wl, wy),
        )
        p.setPen(QPen(QColor(24, 62, 102, 105), 2.2, Qt.SolidLine, Qt.RoundCap))
        _draw_wrap_path(p, path, S)

    # Crisp hand-painted sunlit wave crests & foam glints
    for _ in range(34):
        wx, wy = rng.uniform(0, S), rng.uniform(0, S)
        wl = rng.uniform(14, 34)
        amp = rng.uniform(2.0, 4.2)
        path = QPainterPath(QPointF(wx, wy))
        path.quadTo(QPointF(wx + wl * 0.5, wy - amp), QPointF(wx + wl, wy))
        p.setPen(QPen(QColor(214, 242, 255, rng.randint(115, 195)), rng.uniform(1.3, 2.2), Qt.SolidLine, Qt.RoundCap))
        _draw_wrap_path(p, path, S)

    # Subtle bright specular glints
    p.setPen(Qt.NoPen)
    for _ in range(22):
        gx, gy = rng.uniform(0, S), rng.uniform(0, S)
        p.setBrush(QColor(236, 249, 255, 150))
        _draw_wrap_ellipse(p, gx, gy, rng.uniform(2.2, 4.5), 1.0, S)

    p.end()
    return pm


def _make_sand_tile() -> QPixmap:
    rng = random.Random(404)
    pm, p = _new_tile("#d9c58e")
    S = TILE_SZ

    # Soft golden sand blotches
    p.setPen(Qt.NoPen)
    for _ in range(28):
        x, y = rng.uniform(0, S), rng.uniform(0, S)
        rx, ry = rng.uniform(24, 48), rng.uniform(12, 24)
        c = QColor(rng.choice(["#e8d8a8", "#c8b077", "#e2cf98", "#bfa56b"]))
        c.setAlpha(rng.randint(35, 65))
        p.setBrush(c)
        _draw_wrap_ellipse(p, x, y, rx, ry, S)

    # Seamless diagonal wind-swept dune ripple bands (6 periodic rows)
    p.setBrush(Qt.NoBrush)
    rows = 6
    step = S / rows
    for i in range(rows):
        y0 = i * step + step * 0.5
        sh_path = QPainterPath()
        hi_path = QPainterPath()
        segs = 12
        for k in range(segs + 1):
            t = k / segs
            x = t * S
            wave = math.sin(t * math.tau + i * 1.1) * 4.5 + math.sin(t * math.tau * 2 - i) * 1.6
            pt_s = QPointF(x, y0 + wave + 2.4)
            pt_h = QPointF(x, y0 + wave)
            if k == 0:
                sh_path.moveTo(pt_s)
                hi_path.moveTo(pt_h)
            else:
                sh_path.lineTo(pt_s)
                hi_path.lineTo(pt_h)
        p.setPen(QPen(QColor(156, 128, 76, 95), 3.4, Qt.SolidLine, Qt.RoundCap))
        _draw_wrap_path(p, sh_path, S)
        p.setPen(QPen(QColor(250, 241, 208, 125), 2.0, Qt.SolidLine, Qt.RoundCap))
        _draw_wrap_path(p, hi_path, S)

    # Fine sand grain & tiny pebbles
    p.setPen(Qt.NoPen)
    for _ in range(90):
        px, py = rng.uniform(0, S), rng.uniform(0, S)
        col = rng.choice(["#9e834e", "#b59a62", "#f5ebd0", "#8c7243"])
        p.setBrush(QColor(col))
        r = rng.uniform(0.9, 2.0)
        _draw_wrap_ellipse(p, px, py, r, r * 0.85, S)

    p.end()
    return pm


def _make_farmland_tile() -> QPixmap:
    rng = random.Random(505)
    pm, p = _new_tile("#9e8348")
    S = TILE_SZ

    # Neat plowed soil furrows (8 periodic horizontal rows)
    rows = 8
    step = S / rows
    for i in range(rows):
        y = i * step
        # Dark tilled trough
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#735b2e"))
        p.drawRect(QRectF(0, y, S, step * 0.42))
        # Sunlit ridge
        p.setBrush(QColor("#b89c58"))
        p.drawRect(QRectF(0, y + step * 0.42, S, step * 0.58))
        # Crisp ridge highlight & dark furrow crease
        p.setPen(QPen(QColor(68, 48, 22, 130), 1.6))
        p.drawLine(QLineF(0, y + 1.0, S, y + 1.0))
        p.setPen(QPen(QColor(222, 198, 128, 110), 1.4))
        p.drawLine(QLineF(0, y + step * 0.55, S, y + step * 0.55))

        # Organic wavy clods + crop stubble tufts along each furrow ridge
        for k in range(9):
            cx = (k + rng.uniform(0.15, 0.85)) * (S / 9.0)
            cy = y + step * 0.65 + rng.uniform(-1.5, 1.5)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(82, 62, 30, 120))
            _draw_wrap_ellipse(p, cx, cy + 1.8, 3.0, 1.6, S)
            # Golden/green crop tuft
            col = rng.choice(["#d8c25d", "#c7b14a", "#7ea148", "#e5d173"])
            p.setPen(QPen(QColor(col), 1.5, Qt.SolidLine, Qt.RoundCap))
            for dx in (-2.2, 0.0, 2.2):
                p.drawLine(QLineF(cx + dx * 0.5, cy + 1.0, cx + dx * 1.4, cy - rng.uniform(3.5, 6.0)))

    p.end()
    return pm


def _make_scrub_tile() -> QPixmap:
    rng = random.Random(606)
    pm, p = _new_tile("#a99a6c")
    S = TILE_SZ

    # Dry ochre/olive earth patches
    p.setPen(Qt.NoPen)
    for _ in range(36):
        x, y = rng.uniform(0, S), rng.uniform(0, S)
        rx, ry = rng.uniform(14, 34), rng.uniform(10, 26)
        c = QColor(rng.choice(["#bcae7e", "#8f8156", "#968a59", "#c7ba8d"]))
        c.setAlpha(rng.randint(42, 78))
        p.setBrush(c)
        _draw_wrap_ellipse(p, x, y, rx, ry, S)

    # Dry soil cracks
    p.setBrush(Qt.NoBrush)
    for _ in range(18):
        x, y = rng.uniform(0, S), rng.uniform(0, S)
        path = QPainterPath(QPointF(x, y))
        a = rng.uniform(0, math.tau)
        for _seg in range(3):
            a += rng.uniform(-0.7, 0.7)
            ln = rng.uniform(5, 11)
            x += math.cos(a) * ln
            y += math.sin(a) * ln
            path.lineTo(x, y)
        p.setPen(QPen(QColor(96, 82, 52, 125), 1.1, Qt.SolidLine, Qt.RoundCap))
        _draw_wrap_path(p, path, S)

    # Small scattered desert stones
    for _ in range(28):
        sx, sy = rng.uniform(0, S), rng.uniform(0, S)
        rx, ry = rng.uniform(2.2, 4.6), rng.uniform(1.6, 3.4)
        p.setPen(QPen(QColor(74, 65, 48, 150), 0.9))
        p.setBrush(QColor(rng.choice(["#9e9582", "#8a816f", "#b8ae98"])))
        _draw_wrap_ellipse(p, sx, sy, rx, ry, S)

    # Illustrated scrubby sage-olive bush clusters
    for _ in range(24):
        bx, by = rng.uniform(0, S), rng.uniform(0, S)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(56, 48, 30, 80))
        _draw_wrap_ellipse(p, bx + 2.0, by + 2.5, 7.5, 5.0, S)
        for _leaf in range(4):
            lx = bx + rng.uniform(-4.5, 4.5)
            ly = by + rng.uniform(-3.5, 3.5)
            p.setBrush(QColor(rng.choice(["#6f8048", "#5a6b38", "#829156", "#737d44"])))
            p.setPen(QPen(QColor(46, 54, 28, 140), 0.9))
            _draw_wrap_ellipse(p, lx, ly, rng.uniform(3.2, 5.2), rng.uniform(2.6, 4.4), S)

    p.end()
    return pm


def _make_rock_tile() -> QPixmap:
    rng = random.Random(707)
    pm, p = _new_tile("#6d737a")
    S = TILE_SZ

    # Seamless staggered fractured rock slabs (Voronoi-style jittered grid cells)
    cols, rows = 4, 4
    cw, ch = S / cols, S / rows
    pts_grid = []
    for r in range(rows):
        row_pts = []
        for c in range(cols):
            jx = (c + 0.5 + rng.uniform(-0.28, 0.28)) * cw
            jy = (r + 0.5 + rng.uniform(-0.28, 0.28)) * ch
            row_pts.append((jx, jy))
        pts_grid.append(row_pts)

    # Draw angular faceted stone slabs with sunlit top-left bevel & dark crevice outline
    for r in range(rows):
        for c in range(cols):
            cx, cy = pts_grid[r][c]
            verts = []
            nv = rng.randint(5, 7)
            base_a = rng.uniform(0, math.tau)
            for k in range(nv):
                a = base_a + k * (math.tau / nv) + rng.uniform(-0.22, 0.22)
                rad = rng.uniform(16.0, 25.0)
                verts.append((cx + math.cos(a) * rad, cy + math.sin(a) * rad * 0.88))
            col = QColor(rng.choice(["#7d848c", "#70777f", "#8a9199", "#656c75", "#939aa3"]))
            p.setBrush(col)
            p.setPen(QPen(QColor("#383d45"), 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            _draw_wrap_poly(p, verts, S)

            # Sunlit top-left facet highlight
            hi_verts = [
                (cx - 8, cy - 9),
                (cx + 6, cy - 10),
                (cx + 2, cy - 2),
                (cx - 10, cy - 1),
            ]
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(220, 228, 238, 42))
            _draw_wrap_poly(p, hi_verts, S)

    # Crisp dark fracture lines across rock
    p.setBrush(Qt.NoBrush)
    for _ in range(22):
        x, y = rng.uniform(0, S), rng.uniform(0, S)
        path = QPainterPath(QPointF(x, y))
        a = rng.uniform(0, math.tau)
        for _seg in range(3):
            a += rng.uniform(-0.85, 0.85)
            ln = rng.uniform(6, 14)
            x += math.cos(a) * ln
            y += math.sin(a) * ln
            path.lineTo(x, y)
        p.setPen(QPen(QColor(34, 38, 45, 165), 1.4, Qt.SolidLine, Qt.RoundCap))
        _draw_wrap_path(p, path, S)

    # Fine mineral speckles
    p.setPen(Qt.NoPen)
    for _ in range(75):
        px, py = rng.uniform(0, S), rng.uniform(0, S)
        p.setBrush(QColor(rng.choice(["#b7c0c9", "#484e57", "#d3dce6"])))
        _draw_wrap_ellipse(p, px, py, rng.uniform(0.9, 1.8), rng.uniform(0.9, 1.8), S)

    p.end()
    return pm


def _make_snow_tile() -> QPixmap:
    rng = random.Random(808)
    pm, p = _new_tile("#e4eef7")
    S = TILE_SZ

    # Soft powdery snowdrift hollow shadows & bright crests
    p.setPen(Qt.NoPen)
    for _ in range(32):
        x, y = rng.uniform(0, S), rng.uniform(0, S)
        rx, ry = rng.uniform(22, 50), rng.uniform(12, 26)
        c = QColor(rng.choice(["#cfe0f0", "#f4f9ff", "#c2d7ec", "#ffffff"]))
        c.setAlpha(rng.randint(55, 105))
        p.setBrush(c)
        _draw_wrap_ellipse(p, x, y, rx, ry, S)

    # Sweeping ice-blue drift contour arcs
    p.setBrush(Qt.NoBrush)
    for i in range(5):
        y0 = (i + 0.5) * (S / 5.0)
        sh = QPainterPath()
        hi = QPainterPath()
        for k in range(13):
            t = k / 12.0
            x = t * S
            w = math.sin(t * math.tau + i * 1.4) * 7.0
            if k == 0:
                sh.moveTo(x, y0 + w + 2.8)
                hi.moveTo(x, y0 + w)
            else:
                sh.lineTo(x, y0 + w + 2.8)
                hi.lineTo(x, y0 + w)
        p.setPen(QPen(QColor(148, 178, 210, 115), 3.0, Qt.SolidLine, Qt.RoundCap))
        _draw_wrap_path(p, sh, S)
        p.setPen(QPen(QColor(255, 255, 255, 185), 2.2, Qt.SolidLine, Qt.RoundCap))
        _draw_wrap_path(p, hi, S)

    # Subtle snow crystal sparkles
    p.setPen(Qt.NoPen)
    for _ in range(42):
        sx, sy = rng.uniform(0, S), rng.uniform(0, S)
        p.setBrush(QColor(255, 255, 255, 220))
        _draw_wrap_ellipse(p, sx, sy, 1.5, 1.5, S)
    for _ in range(14):
        sx, sy = rng.uniform(0, S), rng.uniform(0, S)
        p.setBrush(QColor(175, 206, 236, 155))
        _draw_wrap_ellipse(p, sx, sy, 2.0, 1.4, S)

    p.end()
    return pm


# ------------------------------------------------------------------ Road Textures
def _make_paved_road_tile() -> QPixmap:
    rng = random.Random(901)
    pm, p = _new_tile("#4a505c")
    S = TILE_SZ

    # Subtle weathered asphalt blotches & oil wear
    p.setPen(Qt.NoPen)
    for _ in range(36):
        x, y = rng.uniform(0, S), rng.uniform(0, S)
        rx, ry = rng.uniform(14, 34), rng.uniform(12, 30)
        c = QColor(rng.choice(["#3f4550", "#565d6b", "#444954", "#5d6473"]))
        c.setAlpha(rng.randint(40, 75))
        p.setBrush(c)
        _draw_wrap_ellipse(p, x, y, rx, ry, S)

    # Fine asphalt aggregate grain (light quartz + dark basalt specks)
    for _ in range(380):
        gx, gy = rng.uniform(0, S), rng.uniform(0, S)
        col = rng.choice(["#6f7785", "#7f8796", "#313640", "#3a3f4a", "#606875"])
        c = QColor(col)
        c.setAlpha(rng.randint(115, 195))
        p.setBrush(c)
        r = rng.uniform(0.7, 1.5)
        _draw_wrap_ellipse(p, gx, gy, r, r, S)

    # Illustrated weathered branching tar cracks
    p.setBrush(Qt.NoBrush)
    for _ in range(9):
        x, y = rng.uniform(0, S), rng.uniform(0, S)
        path = QPainterPath(QPointF(x, y))
        a = rng.uniform(0, math.tau)
        for _seg in range(4):
            a += rng.uniform(-0.75, 0.75)
            ln = rng.uniform(7, 16)
            x += math.cos(a) * ln
            y += math.sin(a) * ln
            path.lineTo(x, y)
        p.setPen(QPen(QColor(24, 27, 34, 165), 1.5, Qt.SolidLine, Qt.RoundCap))
        _draw_wrap_path(p, path, S)
        p.setPen(QPen(QColor(112, 120, 134, 75), 0.9, Qt.SolidLine, Qt.RoundCap))
        path.translate(0.9, 0.9)
        _draw_wrap_path(p, path, S)

    p.end()
    return pm


def _make_cobblestone_road_tile() -> QPixmap:
    rng = random.Random(902)
    # Dark mortar bed underneath every stone
    pm, p = _new_tile("#443e35")
    S = TILE_SZ

    # Staggered interlocking hand-painted rounded cobblestones (8 rows x 8 cols = 64 varied stones!)
    rows = 8
    cols = 8
    rh = S / rows
    cw = S / cols
    stone_palette = [
        "#9d927e", "#8e8473", "#aca08a", "#837b6e",
        "#a89b84", "#948c7e", "#b5aa95", "#7a7265",
    ]
    for r in range(rows):
        row_shift = (cw * 0.5) if (r % 2 == 1) else 0.0
        for c in range(cols):
            cx = (c * cw + row_shift + cw * 0.5 + rng.uniform(-2.0, 2.0)) % S
            cy = (r * rh + rh * 0.5 + rng.uniform(-1.5, 1.5)) % S
            w = cw * rng.uniform(0.76, 0.88)
            h = rh * rng.uniform(0.72, 0.84)
            col = QColor(rng.choice(stone_palette))
            hi = col.lighter(122)
            sh = col.darker(132)

            # Build slightly organic rounded cobble polygon (8-vertex rounded pebble)
            pts = []
            for k in range(8):
                a = k * (math.tau / 8.0)
                # Superellipse-like rounded rectangle stone profile
                ca, sa = math.cos(a), math.sin(a)
                sx = math.copysign(abs(ca) ** 0.72, ca) * (w * 0.5)
                sy = math.copysign(abs(sa) ** 0.72, sa) * (h * 0.5)
                pts.append((cx + sx + rng.uniform(-0.6, 0.6), cy + sy + rng.uniform(-0.6, 0.6)))

            # Stone body + crisp dark mortar outline
            p.setBrush(col)
            p.setPen(QPen(QColor("#2c2721"), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            _draw_wrap_poly(p, pts, S)

            # Top-left sunlit highlight bevel on each cobble
            p.setPen(Qt.NoPen)
            hi_c = QColor(hi)
            hi_c.setAlpha(125)
            p.setBrush(hi_c)
            _draw_wrap_ellipse(p, cx - w * 0.14, cy - h * 0.16, w * 0.28, h * 0.20, S)

            # Bottom-right subtle shadow bevel
            sh_c = QColor(sh)
            sh_c.setAlpha(95)
            p.setBrush(sh_c)
            _draw_wrap_ellipse(p, cx + w * 0.15, cy + h * 0.18, w * 0.26, h * 0.16, S)

    # Occasional tiny moss specks tucked in mortar joints
    p.setPen(Qt.NoPen)
    for _ in range(18):
        mx, my = rng.uniform(0, S), rng.uniform(0, S)
        p.setBrush(QColor(86, 114, 58, 120))
        _draw_wrap_ellipse(p, mx, my, rng.uniform(1.4, 2.8), rng.uniform(1.0, 2.0), S)

    p.end()
    return pm


def _make_dirt_road_tile() -> QPixmap:
    rng = random.Random(903)
    pm, p = _new_tile("#8b6c44")
    S = TILE_SZ

    # Rich organic warm soil blotches
    p.setPen(Qt.NoPen)
    for _ in range(44):
        x, y = rng.uniform(0, S), rng.uniform(0, S)
        rx, ry = rng.uniform(14, 34), rng.uniform(10, 26)
        c = QColor(rng.choice(["#9e7d50", "#755834", "#a9885a", "#6b4f2d", "#84643d"]))
        c.setAlpha(rng.randint(45, 82))
        p.setBrush(c)
        _draw_wrap_ellipse(p, x, y, rx, ry, S)

    # Compacted soil grain & grit
    for _ in range(210):
        gx, gy = rng.uniform(0, S), rng.uniform(0, S)
        col = rng.choice(["#543c20", "#b89a6a", "#664a28", "#c4a778"])
        c = QColor(col)
        c.setAlpha(rng.randint(100, 175))
        p.setBrush(c)
        r = rng.uniform(0.8, 1.8)
        _draw_wrap_ellipse(p, gx, gy, r, r * 0.85, S)

    # Scattered small rounded pebbles with highlight & outline
    for _ in range(42):
        px, py = rng.uniform(0, S), rng.uniform(0, S)
        rx, ry = rng.uniform(1.8, 4.0), rng.uniform(1.4, 3.0)
        p.setPen(QPen(QColor(62, 44, 24, 160), 0.9))
        p.setBrush(QColor(rng.choice(["#a99a82", "#8f806b", "#bfb29b", "#7a6d59"])))
        _draw_wrap_ellipse(p, px, py, rx, ry, S)

    # Tiny sparse dry grass wisps
    p.setBrush(Qt.NoBrush)
    for _ in range(14):
        gx, gy = rng.uniform(0, S), rng.uniform(0, S)
        p.setPen(QPen(QColor(112, 128, 62, 130), 1.2, Qt.SolidLine, Qt.RoundCap))
        path = QPainterPath(QPointF(gx, gy))
        path.lineTo(gx - 2.5, gy - 4.5)
        path.moveTo(gx, gy)
        path.lineTo(gx + 2.5, gy - 4.0)
        _draw_wrap_path(p, path, S)

    p.end()
    return pm


# ------------------------------------------------------------------ Building Roofs & Floors
def roof_style_for_kind(kind: str) -> str:
    k = str(kind or "").lower()
    if any(t in k for t in ("warehouse", "factory", "gas", "garage", "fire", "industrial", "station", "depot", "hangar")):
        return "metal"
    if any(t in k for t in ("shop", "police", "clinic", "hospital", "school", "library", "bank", "office", "store", "commercial", "clinic", "hq", "city")):
        return "slate"
    if any(t in k for t in ("barn", "inn", "tavern", "farm", "mill", "cabin", "stable", "lodge")):
        return "shake"
    return "shingles"


def _make_roof_tile(base_hex: str, style: str, lit: bool) -> QPixmap:
    seed_val = hash((base_hex.lower(), style, lit)) & 0xFFFFFFFF
    rng = random.Random(seed_val)
    base = QColor(base_hex)
    tint = base.lighter(116) if lit else base.darker(118)
    S = 96
    pm = QPixmap(S, S)
    pm.fill(QColor(tint.name()))
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, False)

    if style == "metal":
        # Corrugated standing-seam metal roof panels
        ribs = 6
        step = S / ribs
        for i in range(ribs):
            x = i * step
            grad = QLinearGradient(x, 0, x + step, 0)
            grad.setColorAt(0.0, tint.darker(128))
            grad.setColorAt(0.22, tint.lighter(118))
            grad.setColorAt(0.55, tint)
            grad.setColorAt(0.88, tint.darker(112))
            grad.setColorAt(1.0, tint.darker(136))
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(grad))
            p.drawRect(QRectF(x, 0, step, S))
            # Crisp raised standing-seam rib line
            p.setPen(QPen(tint.darker(155), 1.2))
            p.drawLine(QLineF(x + 0.6, 0, x + 0.6, S))
            p.setPen(QPen(tint.lighter(132), 1.0))
            p.drawLine(QLineF(x + 2.0, 0, x + 2.0, S))

        # Horizontal panel overlap seams + subtle rivets
        for row_y in (S * 0.25, S * 0.75):
            p.setPen(QPen(tint.darker(150), 1.3))
            p.drawLine(QLineF(0, row_y, S, row_y))
            p.setPen(Qt.NoPen)
            p.setBrush(tint.lighter(128))
            for i in range(ribs):
                p.drawEllipse(QPointF(i * step + step * 0.5, row_y - 2.5), 1.2, 1.2)

        # Subtle weathered patina/wear flecks
        p.setPen(Qt.NoPen)
        for _ in range(8):
            wx, wy = rng.uniform(0, S), rng.uniform(0, S)
            c = QColor("#6b4a33") if rng.random() < 0.35 else tint.darker(122)
            c.setAlpha(rng.randint(24, 48))
            p.setBrush(c)
            _draw_wrap_ellipse(p, wx, wy, rng.uniform(5, 12), rng.uniform(4, 10), S)

    elif style == "slate":
        # Architectural interlocking slate tiles
        rows, cols = 4, 3
        rh, cw = S / rows, S / cols
        sh_pen = QPen(tint.darker(152), 1.4)
        jt_pen = QPen(tint.darker(142), 1.0)
        hi_pen = QPen(tint.lighter(122), 1.0)
        for r in range(rows):
            shift = (cw * 0.5) if (r % 2 == 1) else 0.0
            for c in range(-1, cols + 1):
                x = c * cw + shift
                y = r * rh
                v = rng.randint(-10, 10)
                col = tint.lighter(100 + v) if v >= 0 else tint.darker(100 - v)
                p.fillRect(QRectF(x, y, cw, rh), col)
                p.setPen(hi_pen)
                p.drawLine(QLineF(x + 1, y + 1.2, x + cw - 1, y + 1.2))
                p.setPen(sh_pen)
                p.drawLine(QLineF(x, y + rh - 0.8, x + cw, y + rh - 0.8))
                p.setPen(jt_pen)
                p.drawLine(QLineF(x, y, x, y + rh))

    elif style == "shake":
        # Rustic hand-split wood shakes / ribbed barn slats
        rows = 4
        rh = S / rows
        seam_pen = QPen(tint.darker(155), 1.2)
        grain_pen = QPen(tint.darker(120), 0.9)
        for r in range(rows):
            y = r * rh
            x = -((r * 17) % 24)
            while x < S + 24:
                w = rng.uniform(12.0, 22.0)
                v = rng.randint(-14, 14)
                col = tint.lighter(100 + v) if v >= 0 else tint.darker(100 - v)
                p.fillRect(QRectF(x, y, w, rh), col)
                p.setPen(grain_pen)
                gx = x + rng.uniform(3.0, max(4.0, w - 3.0))
                p.drawLine(QLineF(gx, y + 2.0, gx, y + rh - 2.0))
                p.setPen(seam_pen)
                p.drawLine(QLineF(x, y, x, y + rh))
                x += w
            # Bold horizontal course shadow lip
            p.setPen(QPen(tint.darker(168), 2.1))
            p.drawLine(QLineF(0, y + rh - 1.0, S, y + rh - 1.0))
            p.setPen(QPen(tint.lighter(122), 1.0))
            p.drawLine(QLineF(0, y + 1.2, S, y + 1.2))

    else:
        # Illustrated overlapping roof shingles / clay tiles
        rows, cols = 5, 4
        rh, cw = S / rows, S / cols
        gap_pen = QPen(tint.darker(155), 1.1)
        sh_pen = QPen(tint.darker(165), 1.8)
        for r in range(rows):
            y = r * rh
            shift = (cw * 0.5) if (r % 2 == 1) else 0.0
            for c in range(-1, cols + 1):
                x = c * cw + shift
                v = rng.randint(-13, 13)
                col = tint.lighter(100 + v) if v >= 0 else tint.darker(100 - v)
                p.fillRect(QRectF(x, y, cw, rh), col)
                hi = QColor(col.lighter(122))
                hi.setAlpha(95)
                p.fillRect(QRectF(x + 1.5, y + 1.5, cw - 3.0, rh * 0.35), hi)
                p.setPen(gap_pen)
                p.drawLine(QLineF(x, y, x, y + rh))
            # Course overlap drop shadow
            p.setPen(sh_pen)
            p.drawLine(QLineF(0, y + rh - 1.0, S, y + rh - 1.0))

    p.end()
    return pm


def _make_floor_tile(kind: str) -> QPixmap:
    rng = random.Random(950 if kind == "wood" else 951)
    S = TILE_SZ
    if kind == "wood":
        pm, p = _new_tile("#4a3829")
        rows = 8
        rh = S / rows
        for r in range(rows):
            y = r * rh
            x = -((r * 47) % 64)
            while x < S + 64:
                w = rng.uniform(52.0, 96.0)
                v = rng.randint(-10, 10)
                col = QColor("#4e3b2b")
                col = col.lighter(100 + v) if v >= 0 else col.darker(100 - v)
                p.setPen(Qt.NoPen)
                p.setBrush(col)
                p.drawRect(QRectF(x, y, w, rh))
                # Subtle horizontal wood grain
                p.setPen(QPen(col.darker(118), 0.9))
                for _ in range(2):
                    gy = y + rng.uniform(3.0, rh - 3.0)
                    p.drawLine(QLineF(x + 2, gy, x + w - 2, gy))
                # Plank end joint + tiny nail dots
                p.setPen(QPen(QColor("#261c14"), 1.3))
                p.drawLine(QLineF(x, y, x, y + rh))
                p.setPen(Qt.NoPen)
                p.setBrush(QColor("#231912"))
                p.drawEllipse(QPointF(x + 4.5, y + rh * 0.30), 1.1, 1.1)
                p.drawEllipse(QPointF(x + 4.5, y + rh * 0.70), 1.1, 1.1)
                x += w
            p.setPen(QPen(QColor("#291e16"), 1.4))
            p.drawLine(QLineF(0, y, S, y))
        p.end()
        return pm

    # Scuffed industrial concrete slabs
    pm, p = _new_tile("#424b57")
    p.setPen(Qt.NoPen)
    for _ in range(36):
        x, y = rng.uniform(0, S), rng.uniform(0, S)
        c = QColor(rng.choice(["#37404c", "#4f5966", "#3b4450", "#55606e"]))
        c.setAlpha(rng.randint(36, 70))
        p.setBrush(c)
        _draw_wrap_ellipse(p, x, y, rng.uniform(12, 30), rng.uniform(10, 26), S)
    # Expansion-joint grid lines (3x3 slabs)
    step = S / 3.0
    p.setPen(QPen(QColor(28, 34, 42, 160), 1.6))
    for i in range(3):
        p.drawLine(QLineF(i * step, 0, i * step, S))
        p.drawLine(QLineF(0, i * step, S, i * step))
    p.setPen(QPen(QColor(135, 148, 165, 65), 1.0))
    for i in range(3):
        p.drawLine(QLineF(i * step + 1.5, 0, i * step + 1.5, S))
        p.drawLine(QLineF(0, i * step + 1.5, S, i * step + 1.5))
    p.end()
    return pm


def _make_world_detail_tile() -> QPixmap:
    """Subtle transparent painterly micro-texture overlay for tactical zoom on generated worlds."""
    rng = random.Random(999)
    pm, p = _new_tile(None)
    S = TILE_SZ

    # Soft dark/light watercolor grain blotches
    p.setPen(Qt.NoPen)
    for _ in range(42):
        x, y = rng.uniform(0, S), rng.uniform(0, S)
        c = QColor(255, 255, 240, 18) if rng.random() < 0.5 else QColor(12, 20, 14, 22)
        p.setBrush(c)
        _draw_wrap_ellipse(p, x, y, rng.uniform(12, 30), rng.uniform(10, 26), S)

    # Subtle illustrated micro-tufts & pebbles
    for _ in range(48):
        x, y = rng.uniform(0, S), rng.uniform(0, S)
        p.setPen(QPen(QColor(18, 30, 16, 48), 1.3, Qt.SolidLine, Qt.RoundCap))
        p.setBrush(Qt.NoBrush)
        path = QPainterPath(QPointF(x, y))
        path.lineTo(x - 2.6, y - 5.0)
        path.moveTo(x, y)
        path.lineTo(x + 2.4, y - 4.8)
        _draw_wrap_path(p, path, S)

    for _ in range(65):
        x, y = rng.uniform(0, S), rng.uniform(0, S)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 252, 236, 30) if rng.random() < 0.5 else QColor(15, 20, 18, 34))
        _draw_wrap_ellipse(p, x, y, rng.uniform(1.0, 2.2), rng.uniform(0.9, 1.8), S)

    p.end()
    return pm


# ------------------------------------------------------------------ Public Cached Getters
_TERRAIN_BUILDERS = {
    "Grass":    _make_grass_tile,
    "Forest":   _make_forest_tile,
    "Water":    _make_water_tile,
    "Sand":     _make_sand_tile,
    "Farmland": _make_farmland_tile,
    "Scrub":    _make_scrub_tile,
    "Rock":     _make_rock_tile,
    "Snow":     _make_snow_tile,
}

_ROAD_BUILDERS = {
    "Paved":       _make_paved_road_tile,
    "Cobblestone": _make_cobblestone_road_tile,
    "Dirt":        _make_dirt_road_tile,
}

# World-space scale (scene units per tile pixel) so each texture has authentic tabletop scale (CELL = 50 units = 5 ft)
_TERRAIN_SCALE = {
    "Grass":    1.05,
    "Forest":   1.05,
    "Water":    1.15,
    "Sand":     1.05,
    "Farmland": 1.00,
    "Scrub":    1.05,
    "Rock":     1.00,
    "Snow":     1.15,
}

_ROAD_SCALE = {
    "Paved":       1.00,
    "Cobblestone": 0.85,
    "Dirt":        0.95,
}


def _get_pixmap(key: tuple, builder, low_res: bool = False) -> QPixmap:
    _ensure_qt_pixmap_cache()
    hi_key = (key, False)
    hi_pm = _PIXMAP_CACHE.get(hi_key)
    if hi_pm is None:
        hi_pm = builder()
        _PIXMAP_CACHE[hi_key] = hi_pm
    if not low_res:
        return hi_pm
    lo_key = (key, True)
    lo_pm = _PIXMAP_CACHE.get(lo_key)
    if lo_pm is None:
        lo_pm = hi_pm.scaled(LOW_SZ, LOW_SZ, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        _PIXMAP_CACHE[lo_key] = lo_pm
    return lo_pm


def get_terrain_brush(terrain: str, low_res: bool = False) -> QBrush:
    tname = terrain if terrain in _TERRAIN_BUILDERS else "Grass"
    bkey = ("terrain", tname, low_res)
    br = _BRUSH_CACHE.get(bkey)
    if br is None:
        pm = _get_pixmap(("terrain", tname), _TERRAIN_BUILDERS[tname], low_res=low_res)
        br = QBrush(pm)
        base_sc = _TERRAIN_SCALE.get(tname, 1.0)
        sc = base_sc * (TILE_SZ / LOW_SZ) if low_res else base_sc
        br.setTransform(QTransform.fromScale(sc, sc))
        _BRUSH_CACHE[bkey] = br
    return br


def get_road_brush(style: str, low_res: bool = False) -> QBrush:
    sname = style if style in _ROAD_BUILDERS else "Paved"
    bkey = ("road", sname, low_res)
    br = _BRUSH_CACHE.get(bkey)
    if br is None:
        pm = _get_pixmap(("road", sname), _ROAD_BUILDERS[sname], low_res=low_res)
        br = QBrush(pm)
        base_sc = _ROAD_SCALE.get(sname, 1.0)
        sc = base_sc * (TILE_SZ / LOW_SZ) if low_res else base_sc
        br.setTransform(QTransform.fromScale(sc, sc))
        _BRUSH_CACHE[bkey] = br
    return br


def get_roof_brush(base_hex: str, kind: str, lit: bool = True, low_res: bool = False, vertical: bool = False) -> QBrush:
    style = roof_style_for_kind(kind)
    chex = QColor(base_hex).name()
    bkey = ("roof", chex, style, bool(lit), low_res, bool(vertical))
    br = _BRUSH_CACHE.get(bkey)
    if br is None:
        pm = _get_pixmap(("roof", chex, style, bool(lit)), lambda: _make_roof_tile(chex, style, lit), low_res=low_res)
        br = QBrush(pm)
        base_sc = 0.72 if style in ("shingles", "shake") else 0.80
        sc = base_sc * (TILE_SZ / LOW_SZ) if low_res else base_sc
        tf = QTransform()
        if vertical:
            tf.rotate(90.0)
        tf.scale(sc, sc)
        br.setTransform(tf)
        _BRUSH_CACHE[bkey] = br
    return br


def get_floor_brush(kind: str = "wood", low_res: bool = False) -> QBrush:
    fk = "wood" if kind == "wood" else "concrete"
    bkey = ("floor", fk, low_res)
    br = _BRUSH_CACHE.get(bkey)
    if br is None:
        pm = _get_pixmap(("floor", fk), lambda: _make_floor_tile(fk), low_res=low_res)
        br = QBrush(pm)
        base_sc = 0.78
        sc = base_sc * (TILE_SZ / LOW_SZ) if low_res else base_sc
        br.setTransform(QTransform.fromScale(sc, sc))
        _BRUSH_CACHE[bkey] = br
    return br


def get_building_roof_pixmap(base_hex: str, kind: str, w: float, h: float,
                             scale_hint: float = 0.5) -> QPixmap:
    """Return a pre-composited QPixmap of a full two-slope illustrated roof + ridge beam.

    Sized close to the active display scale (power-of-sqrt2 zoom buckets) so blitting
    one cached QPixmap per building avoids per-frame bilinear rescaling and stays 100+ FPS,
    while remaining 100% compatible with peering_in clip paths, GM-only start-zone halos,
    and per-view fog-of-war culling.
    """
    _ensure_qt_pixmap_cache()
    style = roof_style_for_kind(kind)
    chex = QColor(base_hex).name()
    # Quantize zoom into 2 crisp tiers (medium street vs close combat) so zooming inside street view
    # doesn't rebuild roof pixmaps on every tick while keeping shingles/slate razor sharp!
    z_q = 0.35 if scale_hint < 0.45 else 0.70
    qw = max(24, min(320, int(round((w * z_q) / 16.0)) * 16))
    qh = max(24, min(320, int(round((h * z_q) / 16.0)) * 16))
    vert = w < h
    rkey = (chex, style, qw, qh, vert)
    pm = _ROOF_PM_CACHE.get(rkey)
    if pm is not None:
        return pm

    if len(_ROOF_PM_CACHE) >= _ROOF_PM_MAX:
        _ROOF_PM_CACHE.pop(next(iter(_ROOF_PM_CACHE)))

    pm = QPixmap(qw, qh)
    pm.fill(QColor(chex))
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, False)
    b_lit = get_roof_brush(chex, kind, lit=True, low_res=False, vertical=vert)
    b_dark = get_roof_brush(chex, kind, lit=False, low_res=False, vertical=vert)
    sx = qw / max(1.0, float(w))
    sy = qh / max(1.0, float(h))
    p.scale(sx, sy)
    if not vert:
        p.fillRect(QRectF(0, 0, w, h * 0.5), b_lit)
        p.fillRect(QRectF(0, h * 0.5, w, h * 0.5), b_dark)
        base = QColor(chex)
        p.setPen(QPen(base.darker(175), max(2.0, 2.0 / max(0.2, sy))))
        p.drawLine(QLineF(6, h * 0.5, w - 6, h * 0.5))
        p.setPen(QPen(base.lighter(135), max(1.0, 1.0 / max(0.2, sy))))
        p.drawLine(QLineF(6, h * 0.5 - 2.0, w - 6, h * 0.5 - 2.0))
    else:
        p.fillRect(QRectF(0, 0, w * 0.5, h), b_lit)
        p.fillRect(QRectF(w * 0.5, 0, w * 0.5, h), b_dark)
        base = QColor(chex)
        p.setPen(QPen(base.darker(175), max(2.0, 2.0 / max(0.2, sx))))
        p.drawLine(QLineF(w * 0.5, 6, w * 0.5, h - 6))
        p.setPen(QPen(base.lighter(135), max(1.0, 1.0 / max(0.2, sx))))
        p.drawLine(QLineF(w * 0.5 - 2.0, 6, w * 0.5 - 2.0, h - 6))
    p.end()
    _ROOF_PM_CACHE[rkey] = pm
    return pm


_LBL_PM_CACHE: Dict[tuple, QPixmap] = {}
_LBL_PM_MAX = 256


def get_label_pixmap(text: str, fg_hex: str, font) -> QPixmap:
    """Cache crisp pre-rendered building label text as a tiny transparent QPixmap (10x faster than drawText per frame)."""
    key = (text, fg_hex)
    pm = _LBL_PM_CACHE.get(key)
    if pm is not None:
        return pm
    if len(_LBL_PM_CACHE) >= _LBL_PM_MAX:
        _LBL_PM_CACHE.pop(next(iter(_LBL_PM_CACHE)))
    from PySide6.QtGui import QFontMetricsF
    fm = QFontMetricsF(font)
    tw = max(8, int(math.ceil(fm.horizontalAdvance(text))) + 6)
    th = max(12, int(math.ceil(fm.height())) + 4)
    pm = QPixmap(tw, th)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setFont(font)
    # Subtle dark text drop-shadow for crisp legibility over textured roofs!
    p.setPen(QColor(8, 12, 20, 190))
    p.drawText(QRectF(1.0, 1.0, tw, th), Qt.AlignCenter, text)
    p.setPen(QColor(fg_hex))
    p.drawText(QRectF(0.0, 0.0, tw, th), Qt.AlignCenter, text)
    p.end()
    _LBL_PM_CACHE[key] = pm
    return pm


def get_world_detail_brush() -> QBrush:
    bkey = ("world_detail",)
    br = _BRUSH_CACHE.get(bkey)
    if br is None:
        pm = _get_pixmap(("world_detail",), _make_world_detail_tile, low_res=False)
        br = QBrush(pm)
        br.setTransform(QTransform.fromScale(1.15, 1.15))
        _BRUSH_CACHE[bkey] = br
    return br

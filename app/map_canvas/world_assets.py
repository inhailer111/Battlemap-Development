from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import math
import threading
import time
import weakref
from PySide6.QtCore import Qt, QObject, QPointF, QRectF, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtSvg import QSvgRenderer
from core.config import (
    UNITS_PER_FT, TERRAIN, ASSETS_DIR, PROPS_DIR, TOKENS_DIR, worldgen,
)

try:
    from core._fast_kernels import render_world_tile_bgra as _cy_render_world_tile_bgra
except ImportError:
    _cy_render_world_tile_bgra = None

# ----------------------------------------------------------------------------- generated world & assets
DETAIL_ZOOM = 0.08
_DEFAULT_PROP_FT = {
    "car": (15.0, 6.5), "wreck": (15.0, 6.5), "barricade": (12.0, 3.5),
    "rubble": (12.0, 10.0), "overgrowth": (20.0, 16.0), "wagon": (14.0, 7.0),
    "campfire": (6.0, 6.0), "boulder": (10.0, 9.0), "crate": (8.0, 8.0),
    "terminal": (6.0, 4.0), "tree": (12.0, 12.0), "table": (8.0, 5.0),
    "bed": (4.5, 7.0), "chest": (4.5, 3.0), "tent": (10.0, 10.0),
    "counter": (12.0, 3.5), "shelf": (8.0, 2.5), "hearth": (6.0, 4.0),
    "altar": (8.0, 4.5), "pillar": (4.0, 4.0), "brazier": (4.0, 4.0),
}
_PROP_FT_SOURCE = getattr(worldgen, "PROP_FT", _DEFAULT_PROP_FT) if worldgen else _DEFAULT_PROP_FT
PROP_UNITS = {k: (w * UNITS_PER_FT, h * UNITS_PER_FT) for k, (w, h) in _PROP_FT_SOURCE.items()}
ENEMY_LOOK = {
    "Walker": ("#7c8a5a", 1), "Runner": ("#c2410c", 1), "Brute": ("#7f1d1d", 2),
    "Goblin": ("#4d7c0f", 1), "Bandit": ("#dc2626", 1), "Ogre": ("#7f1d1d", 2),
    "Sec-Drone": ("#f97316", 1), "Cyborg": ("#ef4444", 1), "Mech": ("#7f1d1d", 2),
    "Outlaw": ("#ef4444", 1), "Gunslinger": ("#c2410c", 1),
}

_WHEELS = ('<rect x="20" y="1" width="26" height="9" rx="3" fill="#111"/><rect x="104" y="1" width="26" height="9" rx="3" fill="#111"/>'
           '<rect x="20" y="55" width="26" height="9" rx="3" fill="#111"/><rect x="104" y="55" width="26" height="9" rx="3" fill="#111"/>')
PROP_SVGS = {
    "car": ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 150 65">'
            '<ellipse cx="77" cy="35" rx="71" ry="25" fill="#000" fill-opacity="0.28"/>'
            '<rect x="3" y="8" width="144" height="49" rx="14" fill="#6f7f93" stroke="#1f242d" stroke-width="2.5"/>'
            '<rect x="40" y="13" width="62" height="39" rx="7" fill="#8b9bb0" stroke="#1f242d" stroke-width="2"/>'
            '<rect x="104" y="14" width="24" height="37" rx="5" fill="#26303d"/><rect x="22" y="15" width="14" height="35" rx="4" fill="#26303d"/>'
            + _WHEELS + '<rect x="143" y="14" width="6" height="10" rx="2" fill="#f4e7a1"/><rect x="143" y="41" width="6" height="10" rx="2" fill="#f4e7a1"/></svg>'),
    "wreck": ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 150 65">'
              '<ellipse cx="77" cy="35" rx="71" ry="25" fill="#000" fill-opacity="0.28"/>'
              '<rect x="3" y="8" width="144" height="49" rx="14" fill="#8a4b2d" stroke="#1f242d" stroke-width="2.5"/>'
              '<rect x="40" y="13" width="62" height="39" rx="7" fill="#6b4a3a" stroke="#1f242d" stroke-width="2"/>'
              '<polygon points="104,14 128,20 122,34 128,48 104,51" fill="#2a2f36"/>'
              '<path d="M44 16 L70 34 L52 50 M70 34 L98 20" stroke="#cfd6dd" stroke-width="1.5" fill="none"/>'
              '<ellipse cx="62" cy="34" rx="30" ry="16" fill="#1a1410" fill-opacity="0.45"/>'
              + _WHEELS + '</svg>'),
    "barricade": ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 35">'
                  '<rect x="4" y="5" width="114" height="27" rx="3" fill="#000" fill-opacity="0.25"/>'
                  '<rect x="2" y="3" width="116" height="8" rx="2" fill="#8b5e34" stroke="#1f242d" stroke-width="2"/>'
                  '<rect x="2" y="13" width="116" height="8" rx="2" fill="#a07040" stroke="#1f242d" stroke-width="2"/>'
                  '<rect x="2" y="23" width="116" height="8" rx="2" fill="#7a5230" stroke="#1f242d" stroke-width="2"/>'
                  '<path d="M12 2 L42 33 M78 2 L108 33" stroke="#4a3018" stroke-width="5"/>'
                  '<circle cx="8" cy="7" r="1.6" fill="#ddd"/><circle cx="112" cy="27" r="1.6" fill="#ddd"/></svg>'),
    "rubble": ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 100">'
               '<ellipse cx="62" cy="56" rx="50" ry="38" fill="#000" fill-opacity="0.22"/>'
               '<polygon points="10,70 40,40 70,60 60,90 20,92" fill="#8a8680" stroke="#1f242d" stroke-width="2.5"/>'
               '<polygon points="60,50 95,30 112,62 84,82" fill="#6f6a63" stroke="#1f242d" stroke-width="2.5"/>'
               '<polygon points="30,30 55,14 66,38 40,48" fill="#a29c92" stroke="#1f242d" stroke-width="2.5"/>'
               '<polygon points="75,78 100,70 108,92 82,96" fill="#5b5750" stroke="#1f242d" stroke-width="2.5"/></svg>'),
    "overgrowth": ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 160">'
                   '<g fill="#3f7a3a" fill-opacity="0.82" stroke="#1f242d" stroke-width="2.5">'
                   '<circle cx="60" cy="80" r="42"/><circle cx="110" cy="62" r="46"/><circle cx="140" cy="102" r="38"/>'
                   '<circle cx="86" cy="116" r="34"/></g>'
                   '<g fill="#5fa04f" fill-opacity="0.85"><circle cx="70" cy="70" r="16"/><circle cx="118" cy="58" r="18"/>'
                   '<circle cx="132" cy="104" r="14"/></g></svg>'),
    "wagon": ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 140 70">'
              '<ellipse cx="76" cy="37" rx="52" ry="26" fill="#000" fill-opacity="0.28"/>'
              '<rect x="28" y="14" width="96" height="42" rx="4" fill="#8b5e34" stroke="#1f242d" stroke-width="2.5"/>'
              '<rect x="34" y="19" width="84" height="32" rx="2" fill="#e5dec9" stroke="#9c937e" stroke-width="2"/>'
              '<line x1="2" y1="27" x2="28" y2="27" stroke="#5c3a1d" stroke-width="4"/>'
              '<line x1="2" y1="43" x2="28" y2="43" stroke="#5c3a1d" stroke-width="4"/>'
              '<rect x="44" y="6" width="22" height="6" rx="2" fill="#1f242d"/><rect x="92" y="6" width="22" height="6" rx="2" fill="#1f242d"/>'
              '<rect x="44" y="58" width="22" height="6" rx="2" fill="#1f242d"/><rect x="92" y="58" width="22" height="6" rx="2" fill="#1f242d"/></svg>'),
    "campfire": ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 60 60">'
                 '<circle cx="30" cy="30" r="24" fill="#57534e" stroke="#1f242d" stroke-width="2.5" stroke-dasharray="6 4"/>'
                 '<path d="M14 20 L46 40 M46 20 L14 40" stroke="#78350f" stroke-width="5" stroke-linecap="round"/>'
                 '<circle cx="30" cy="30" r="13" fill="#f97316" fill-opacity="0.88"/>'
                 '<circle cx="30" cy="30" r="7" fill="#fde047"/></svg>'),
    "boulder": ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 90">'
                '<ellipse cx="52" cy="50" rx="40" ry="33" fill="#000" fill-opacity="0.28"/>'
                '<polygon points="18,68 12,36 38,14 76,20 88,52 68,78 32,80" fill="#78716c" stroke="#1f242d" stroke-width="2.5"/>'
                '<polygon points="26,34 44,22 68,28 54,48 30,48" fill="#a8a29e" fill-opacity="0.5"/></svg>'),
    "crate": ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 80 80">'
              '<rect x="9" y="9" width="66" height="66" rx="4" fill="#000" fill-opacity="0.28"/>'
              '<rect x="6" y="6" width="68" height="68" rx="4" fill="#a16207" stroke="#1f242d" stroke-width="2.5"/>'
              '<line x1="8" y1="8" x2="72" y2="72" stroke="#713f12" stroke-width="3.5"/>'
              '<line x1="72" y1="8" x2="8" y2="72" stroke="#713f12" stroke-width="3.5"/>'
              '<rect x="14" y="14" width="52" height="52" fill="none" stroke="#451a03" stroke-width="2.5"/></svg>'),
    "terminal": ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 60 40">'
                 '<rect x="6" y="6" width="52" height="32" rx="4" fill="#000" fill-opacity="0.28"/>'
                 '<rect x="4" y="4" width="52" height="32" rx="4" fill="#1e293b" stroke="#1f242d" stroke-width="2.5"/>'
                 '<rect x="10" y="9" width="40" height="14" rx="2" fill="#06b6d4"/>'
                 '<circle cx="16" cy="29" r="2.5" fill="#22c55e"/><circle cx="25" cy="29" r="2.5" fill="#ef4444"/></svg>'),
    "tree": ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 120">'
             '<circle cx="64" cy="64" r="46" fill="#000" fill-opacity="0.26"/>'
             '<circle cx="60" cy="60" r="46" fill="#2d6a3e" stroke="#1f242d" stroke-width="2.5"/>'
             '<circle cx="52" cy="52" r="30" fill="#3f8a52" fill-opacity="0.75"/>'
             '<circle cx="68" cy="66" r="22" fill="#235430" fill-opacity="0.5"/>'
             '<circle cx="60" cy="60" r="7" fill="#5c3a1d" stroke="#1f242d" stroke-width="2"/></svg>'),
    "table": ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 80 50">'
              '<rect x="7" y="7" width="68" height="38" rx="4" fill="#000" fill-opacity="0.28"/>'
              '<rect x="5" y="5" width="70" height="40" rx="4" fill="#92400e" stroke="#1f242d" stroke-width="2.5"/>'
              '<line x1="5" y1="18" x2="75" y2="18" stroke="#78350f" stroke-width="1.5"/>'
              '<line x1="5" y1="32" x2="75" y2="32" stroke="#78350f" stroke-width="1.5"/></svg>'),
    "bed": ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 45 70">'
            '<rect x="5" y="5" width="38" height="63" rx="3" fill="#000" fill-opacity="0.28"/>'
            '<rect x="3" y="3" width="39" height="64" rx="3" fill="#78350f" stroke="#1f242d" stroke-width="2.5"/>'
            '<rect x="6" y="18" width="33" height="46" rx="2" fill="#b91c1c"/>'
            '<rect x="6" y="18" width="33" height="10" fill="#f3f4f6"/>'
            '<rect x="9" y="6" width="27" height="10" rx="3" fill="#ffffff" stroke="#cbd5e1" stroke-width="1.5"/></svg>'),
    "chest": ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 45 30">'
              '<rect x="5" y="5" width="38" height="23" rx="2" fill="#000" fill-opacity="0.28"/>'
              '<rect x="3" y="3" width="39" height="24" rx="2" fill="#854d0e" stroke="#1f242d" stroke-width="2.5"/>'
              '<line x1="3" y1="15" x2="42" y2="15" stroke="#1f242d" stroke-width="2"/>'
              '<rect x="19" y="11" width="7" height="8" rx="1" fill="#eab308" stroke="#1f242d" stroke-width="1.5"/></svg>'),
    "tent": ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
             '<polygon points="52,10 94,88 10,88" fill="#000" fill-opacity="0.25"/>'
             '<polygon points="50,6 92,84 8,84" fill="#d6c7a9" stroke="#1f242d" stroke-width="2.5"/>'
             '<line x1="50" y1="6" x2="50" y2="84" stroke="#78716c" stroke-width="2.5"/>'
             '<polygon points="50,52 62,84 38,84" fill="#44403c"/></svg>'),
    "counter": ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 35">'
                '<rect x="4" y="5" width="114" height="27" rx="3" fill="#000" fill-opacity="0.28"/>'
                '<rect x="2" y="3" width="116" height="28" rx="3" fill="#78350f" stroke="#1f242d" stroke-width="2.5"/>'
                '<rect x="6" y="7" width="108" height="20" rx="2" fill="#92400e"/></svg>'),
    "shelf": ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 80 25">'
              '<rect x="3" y="3" width="74" height="19" rx="2" fill="#713f12" stroke="#1f242d" stroke-width="2.5"/>'
              '<circle cx="16" cy="12" r="4" fill="#22c55e"/><circle cx="32" cy="12" r="4" fill="#3b82f6"/>'
              '<rect x="46" y="8" width="10" height="9" fill="#eab308"/><circle cx="66" cy="12" r="3.5" fill="#ef4444"/></svg>'),
    "hearth": ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 60 40">'
               '<rect x="3" y="3" width="54" height="34" rx="3" fill="#57534e" stroke="#1f242d" stroke-width="2.5"/>'
               '<rect x="12" y="10" width="36" height="22" rx="2" fill="#1c1917"/>'
               '<ellipse cx="30" cy="22" rx="12" ry="7" fill="#f97316"/><ellipse cx="30" cy="23" rx="6" ry="3.5" fill="#fde047"/></svg>'),
    "altar": ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 80 45">'
              '<rect x="5" y="5" width="72" height="37" rx="3" fill="#000" fill-opacity="0.3"/>'
              '<rect x="3" y="3" width="74" height="38" rx="3" fill="#94a3b8" stroke="#1f242d" stroke-width="2.5"/>'
              '<rect x="12" y="10" width="56" height="24" rx="2" fill="#cbd5e1" stroke="#475569" stroke-width="1.5"/>'
              '<circle cx="40" cy="22" r="6" fill="#eab308"/></svg>'),
    "pillar": ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40">'
               '<circle cx="22" cy="22" r="15" fill="#000" fill-opacity="0.3"/>'
               '<circle cx="20" cy="20" r="15" fill="#94a3b8" stroke="#1f242d" stroke-width="2.5"/>'
               '<circle cx="20" cy="20" r="9" fill="#cbd5e1"/></svg>'),
    "brazier": ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40">'
                '<circle cx="20" cy="20" r="15" fill="#334155" stroke="#1f242d" stroke-width="2.5"/>'
                '<circle cx="20" cy="20" r="10" fill="#ea580c"/><circle cx="20" cy="20" r="5" fill="#fef08a"/></svg>'),
}


def ensure_assets():
    ASSETS_DIR.mkdir(exist_ok=True)
    PROPS_DIR.mkdir(exist_ok=True)
    TOKENS_DIR.mkdir(exist_ok=True)
    for name, svg in PROP_SVGS.items():
        f = ASSETS_DIR / f"{name}.svg"
        if not f.exists():
            f.write_text(svg)


_ASSET_CACHE = {}
_PROP_PIXMAP_CACHE = {}
_PROP_ASSET_ALIASES = {
    "rock": "boulder",
    "cabinet": "shelf",
}


def get_prop_asset(kind):
    if kind in _ASSET_CACHE:
        return _ASSET_CACHE[kind]
    resolved = _PROP_ASSET_ALIASES.get(str(kind).lower(), kind)
    for name in (kind, resolved):
        for folder in (PROPS_DIR, ASSETS_DIR):
            for ext in (".svg", ".png", ".jpg", ".jpeg", ".webp"):
                p = folder / f"{name}{ext}"
                if p.exists():
                    obj = QSvgRenderer(str(p)) if ext == ".svg" else QPixmap(str(p))
                    _ASSET_CACHE[kind] = obj
                    return obj
    _ASSET_CACHE[kind] = None
    return None


def get_prop_pixmap(kind):
    """Return a pre-rasterized QPixmap for fast O(1) blitting instead of per-frame SVG rendering."""
    if kind in _PROP_PIXMAP_CACHE:
        return _PROP_PIXMAP_CACHE[kind]
    asset = get_prop_asset(kind)
    if isinstance(asset, QPixmap) and not asset.isNull():
        _PROP_PIXMAP_CACHE[kind] = asset
        return asset
    if isinstance(asset, QSvgRenderer) and asset.isValid():
        ds = asset.defaultSize()
        sw = max(1, ds.width()) if ds.isValid() else 64
        sh = max(1, ds.height()) if ds.isValid() else 64
        scale = 96.0 / max(sw, sh)
        pw = max(16, int(round(sw * scale)))
        ph = max(16, int(round(sh * scale)))
        pm = QPixmap(pw, ph)
        pm.fill(Qt.transparent)
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.Antialiasing, True)
        asset.render(painter, QRectF(0, 0, pw, ph))
        painter.end()
        _PROP_PIXMAP_CACHE[kind] = pm
        return pm
    _PROP_PIXMAP_CACHE[kind] = None
    return None


def list_all_props():
    names = list(_PROP_FT_SOURCE.keys())
    for folder in (PROPS_DIR, ASSETS_DIR):
        if folder.exists():
            for p in sorted(folder.iterdir()):
                if p.suffix.lower() in (".svg", ".png", ".jpg", ".jpeg", ".webp") and p.stem not in names:
                    names.append(p.stem)
    return names


class Atlas:
    current = None
    warned = False


_QPATHS = {}


def world_path(pts):
    path = _QPATHS.get(id(pts))
    if path is None:
        path = QPainterPath(QPointF(pts[0][0] * UNITS_PER_FT, pts[0][1] * UNITS_PER_FT))
        for x, y in pts[1:]:
            path.lineTo(x * UNITS_PER_FT, y * UNITS_PER_FT)
        _QPATHS[id(pts)] = path
    return path


_BIOME_ALIASES = {
    "Grassland": "Grass",
}


def world_palette():
    out = []
    for n in worldgen.BIOMES:
        key = _BIOME_ALIASES.get(n, n)
        col = QColor(TERRAIN.get(key, "#888888"))
        out.append(col.getRgb()[:3])
    return out
def _sample_world_cell(w, fx, fy):
    if hasattr(w, "biome_at"):
        b = w.biome_at(fx, fy)
    elif hasattr(w, "biome_name_at"):
        b = w.biome_name_at(fx, fy)
    else:
        b = None

    if hasattr(w, "elevation_at"):
        h = w.elevation_at(fx, fy)
    elif hasattr(w, "height_at"):
        h = w.height_at(fx, fy)
    else:
        h = 0.5
    return b, h


def render_terrain(w, vr, z, nx, ny, B):
    if nx <= 0 or ny <= 0 or w is None or z == 0:
        return None

    has_elev = hasattr(w, "elevation") and callable(w.elevation)
    elev_fn = w.elevation if has_elev else None
    seed = int(getattr(w, "seed", 1337))
    water_threshold = -0.52

    # Format_RGB32 on little-endian x86_64/arm64 is BGRA byte order
    water_px = [
        bytes((max(0, 114 - i * 6), max(0, 72 - i * 5), max(0, 32 - i * 3), 255))
        for i in range(8)
    ]
    land_px = []
    for i in range(32):
        t = i / 31.0
        if t < 0.35:
            u = t / 0.35
            r, g, b = int(52 + u * 20), int(74 + u * 22), int(48 + u * 10)
        elif t < 0.75:
            u = (t - 0.35) / 0.40
            r, g, b = int(72 + u * 40), int(96 + u * 18), int(58 + u * 20)
        else:
            u = (t - 0.75) / 0.25
            r, g, b = int(112 + u * 36), int(114 + u * 34), int(108 + u * 36)
        land_px.append(bytes((b, g, r, 255)))

    inv_z_ft = 1.0 / (z * UNITS_PER_FT)
    step_ft = B * inv_z_ft
    left_ft = vr.left() / UNITS_PER_FT + 0.5 * step_ft
    top_ft = vr.top() / UNITS_PER_FT + 0.5 * step_ft
    seed_mul = (seed * 1442695041) & 0xFFFFFFFF

    buf = bytearray(nx * ny * 4)
    off = 0
    for py in range(ny):
        fy = top_ft + py * step_ft
        py_mul = (py * 668265263 + seed_mul) & 0xFFFFFFFF
        for px in range(nx):
            fx = left_ft + px * step_ft
            elev = float(elev_fn(fx, fy)) if elev_fn is not None else 0.0
            n = (px * 374761393 + py_mul) & 0xFFFFFFFF
            n = ((n ^ (n >> 13)) * 1274126177) & 0xFFFFFFFF
            grain = (((n ^ (n >> 16)) & 0xFFFFFFFF) / 4294967296.0 - 0.5) * 0.14

            if elev + grain * 0.35 < water_threshold:
                idx = int(((water_threshold - elev) / 0.85) * 8.0)
                if idx < 0:
                    idx = 0
                elif idx > 7:
                    idx = 7
                buf[off:off + 4] = water_px[idx]
            else:
                idx = int(((elev - water_threshold + grain) / 1.85) * 32.0)
                if idx < 0:
                    idx = 0
                elif idx > 31:
                    idx = 31
                buf[off:off + 4] = land_px[idx]
            off += 4

    fmt = getattr(QImage, "Format_RGB32", None) or QImage.Format.Format_RGB32
    return QImage(bytes(buf), nx, ny, nx * 4, fmt).copy()

def _hash2(a, b, seed=0):
    n = (int(a) * 374761393 + int(b) * 668265263 + int(seed) * 1442695041) & 0xFFFFFFFF
    n = ((n ^ (n >> 13)) * 1274126177) & 0xFFFFFFFF
    n = (n ^ (n >> 16)) & 0xFFFFFFFF
    return n / 4294967296.0

def _biome_dot_odds_map():
    biomes = getattr(worldgen, "BIOMES", None) or []
    base_odds = {
        "Forest": 0.80,
        "Scrub": 0.30,
        "Grass": 0.14,
        "Grassland": 0.14,
        "Farmland": 0.30,
        "Farm": 0.30,
        "Water": 0.10,
        "Rock": 0.35,
        "Snow": 0.08,
        "Sand": 0.12,
    }
    odds_by_id = {}
    odds_by_name = dict(base_odds)
    for idx, bname in enumerate(biomes):
        for k, v in base_odds.items():
            if str(bname).lower() == k.lower():
                odds_by_id[idx] = v
                odds_by_name[bname] = v
    return odds_by_id, odds_by_name


def _dot_odds_for_biome(b, odds_by_id, odds_by_name):
    if isinstance(b, int):
        return odds_by_id.get(b, 0.0)
    if isinstance(b, str):
        return odds_by_name.get(b, odds_by_name.get(b.capitalize(), 0.0))
    return 0.0

def _sample_w_terrain_biome(w, x, y):
    if hasattr(w, "terrain") and callable(w.terrain):
        e, m = w.terrain(x, y)
    elif hasattr(w, "terrain_at") and callable(w.terrain_at):
        e, m = w.terrain_at(x, y)
    else:
        if hasattr(w, "elevation_at") and callable(w.elevation_at):
            e = w.elevation_at(x, y)
        elif hasattr(w, "elevation") and callable(w.elevation):
            e = w.elevation(x, y)
        else:
            e = 0.5
        if hasattr(w, "moisture_at") and callable(w.moisture_at):
            m = w.moisture_at(x, y)
        elif hasattr(w, "moisture") and callable(w.moisture):
            m = w.moisture(x, y)
        else:
            m = 0.5

    if hasattr(w, "biome") and callable(w.biome):
        b = w.biome(e, m, x, y)
    elif hasattr(w, "biome_at") and callable(w.biome_at):
        b = w.biome_at(x, y)
    else:
        b = "Grass"
    return e, m, b

def render_dots(w, vr, z):
    if worldgen is None or z < 0.0005:
        return {}
    odds_by_id, odds_by_name = _biome_dot_odds_map()
    cell = 2 ** math.ceil(math.log2(40 / (z * UNITS_PER_FT)))
    fx0, fy0 = vr.left() / UNITS_PER_FT, vr.top() / UNITS_PER_FT
    i0, i1 = math.floor(fx0 / cell), math.floor(vr.right() / UNITS_PER_FT / cell)
    j0, j1 = math.floor(fy0 / cell), math.floor(vr.bottom() / UNITS_PER_FT / cell)
    if (i1 - i0 + 1) * (j1 - j0 + 1) > 3500:
        return {}
    seed, ppf, out = w.seed, z * UNITS_PER_FT, {}
    max_odd = max(odds_by_name.values()) if odds_by_name else 0.80
    for j in range(j0, j1 + 1):
        for i in range(i0, i1 + 1):
            # Reject cells above max biome density BEFORE expensive fBm terrain sampling!
            roll = _hash2(i * 7 + 1, j * 13 + 5, seed + 77)
            if roll > max_odd:
                continue
            r1, r2 = _hash2(i, j, seed + 31), _hash2(j, i, seed + 57)
            x, y = (i + r1) * cell, (j + r2) * cell
            _, _, b = _sample_w_terrain_biome(w, x, y)
            odd = _dot_odds_for_biome(b, odds_by_id, odds_by_name)
            if odd > 0 and roll <= odd:
                out.setdefault(b, []).append(((x - fx0) * ppf, (y - fy0) * ppf, 0.6 + 0.8 * r1))
    return out

_DOT_STYLE_CACHE = None


def _biome_dot_style_map():
    global _DOT_STYLE_CACHE
    if _DOT_STYLE_CACHE is not None:
        return _DOT_STYLE_CACHE
    base_styles = {
        "Forest": ((30, 84, 46, 215), 6, 7, False),
        "Scrub": ((142, 122, 70, 200), 2.5, 2, False),
        "Grass": ((92, 148, 68, 170), 2.0, 1.5, False),
        "Grassland": ((92, 148, 68, 170), 2.0, 1.5, False),
        "Farmland": ((186, 158, 72, 185), 2.5, 2, False),
        "Farm": ((186, 158, 72, 185), 2.5, 2, False),
        "Water": ((65, 130, 195, 175), 2.0, 1.5, False),
        "Rock": ((125, 130, 140, 210), 4.0, 3.5, True),
        "Snow": ((230, 238, 248, 200), 3.0, 2.5, False),
        "Sand": ((214, 192, 122, 185), 2.5, 2, False),
    }
    by_id = {}
    by_name = dict(base_styles)
    biomes = getattr(worldgen, "BIOMES", None) or []
    for idx, bname in enumerate(biomes):
        for k, style in base_styles.items():
            if str(bname).lower() == k.lower():
                by_id[idx] = style
                by_name[bname] = style
    _DOT_STYLE_CACHE = (by_id, by_name)
    return _DOT_STYLE_CACHE


def _dot_style_for_key(key, by_id, by_name):
    if isinstance(key, int):
        return by_id.get(key)
    if isinstance(key, str):
        return by_name.get(key, by_name.get(key.capitalize()))
    return None


def draw_dots(p, dots):
    if not dots:
        return
    by_id, by_name = _biome_dot_style_map()
    for b_key, pts in dots.items():
        style = _dot_style_for_key(b_key, by_id, by_name)
        if style is None:
            continue
        rgba, r_base, r_scale, is_rect = style
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(*rgba))
        for sx, sy, mult in pts:
            rad = max(1.5, r_base + r_scale * (mult - 0.6))
            if is_rect:
                p.drawRect(QRectF(sx - rad, sy - rad, rad * 2, rad * 2))
            else:
                p.drawEllipse(QPointF(sx, sy), rad, rad)


ROAD_LOOK = {
    "highway": ("#4b5160", "#8a90a0", 2.6),
    "paved": ("#4b5160", "#8a90a0", 2.4),
    "county": ("#6b6455", "#b8b09a", 1.5),
    "dirt": ("#6b6455", "#b8b09a", 1.4),
    "spur": ("#6b6455", "#c2b79c", 1.1),
}
SYMBOL_PX = {"city": 6, "town": 4, "village": 3, "farm": 2.5}
SYMBOL_COLOR = {"city": "#374151", "town": "#4b5563", "village": "#6b7280", "farm": "#8b5e34"}

# ----------------------------------------------------------------------------- Mipmap Tile Pyramid & Async Baker
WORLD_TILE_PX = 128
_GEO_MODE_IDS = {
    "coastal_ridge": 0,
    "inland_river_valley": 1,
    "highland_lakes": 2,
    "coast_islands": 3,
}


def _extract_world_params(w):
    """Extract pure scalar parameters from WorldGen so Cython nogil threads never touch Python objects."""
    seed = int(getattr(w, "seed", 1337))
    x0 = float(getattr(w, "x0", 0.0))
    y0 = float(getattr(w, "y0", 0.0))
    W = float(getattr(w, "W", 633600.0))
    H = float(getattr(w, "H", 422400.0))
    mode_name = str(getattr(w, "geography_mode", "coastal_ridge") or "coastal_ridge")
    mode_id = _GEO_MODE_IDS.get(mode_name, 3)
    meander_phase = float(seed % 17)
    phase = (seed % 360) * (math.pi / 180.0)
    return (seed, x0, y0, W, H, mode_id, meander_phase, math.cos(phase), math.sin(phase))


class _TileReadyBridge(QObject):
    """Thread-safe Qt signal bridge that wakes the main GUI thread when background tiles finish."""
    ready = Signal()


class WorldTilePyramid:
    """Slippy-map power-of-2 mipmap tile cache with Cython nogil async baking and zero-flash parent fallback."""

    MAX_TILES = 360

    def __init__(self):
        self._wid = 0
        self._world_params = None
        self._root_mip = 12
        self._tiles: OrderedDict = OrderedDict()   # (mip, tx, ty) -> QPixmap
        self._pinned: set = set()                  # coarse overview tiles never evicted
        self._pending: set = set()                 # (wid, mip, tx, ty) currently queued in worker pool
        self._ready_bufs = []                      # list of (wid, mip, tx, ty, bytes)
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="IG-WorldTile")
        self._views = weakref.WeakSet()
        self._bridge = None
        self._repaint_pending = False

    def _ensure_bridge(self):
        if self._bridge is None:
            self._bridge = _TileReadyBridge()
            self._bridge.ready.connect(self._on_tiles_ready, Qt.QueuedConnection)

    def _on_tiles_ready(self):
        self._drain_ready()
        if not self._repaint_pending:
            self._repaint_pending = True
            QTimer.singleShot(0, self._flush_view_repaints)

    def _flush_view_repaints(self):
        self._repaint_pending = False
        for v in list(self._views):
            try:
                vp = v.viewport()
                if vp is not None:
                    vp.update()
            except RuntimeError:
                pass

    def _reset_for_world(self, w):
        wid = id(w)
        if self._wid == wid:
            return
        with self._lock:
            self._wid = wid
            self._world_params = _extract_world_params(w)
            self._tiles.clear()
            self._pinned.clear()
            self._pending.clear()
            self._ready_bufs.clear()

        # Pre-warm ~9..16 coarse overview tiles covering the whole state (~6 ms in C)
        # so EVERY zoom/pan frame always has an instant parent fallback with zero blank flashes!
        _, x0, y0, W, H, *_ = self._world_params
        root_step = max(32.0, max(W, H) / (WORLD_TILE_PX * 3.2))
        self._root_mip = max(2, min(16, int(math.ceil(math.log2(root_step)))))
        tile_ft = WORLD_TILE_PX * (2.0 ** self._root_mip)
        tx0 = math.floor(x0 / tile_ft)
        tx1 = math.floor((x0 + W) / tile_ft)
        ty0 = math.floor(y0 / tile_ft)
        ty1 = math.floor((y0 + H) / tile_ft)
        if (tx1 - tx0 + 1) * (ty1 - ty0 + 1) <= 36:
            for ty in range(ty0, ty1 + 1):
                for tx in range(tx0, tx1 + 1):
                    pm = self._bake_tile_sync(w, self._root_mip, tx, ty)
                    if pm is not None:
                        key = (self._root_mip, tx, ty)
                        self._tiles[key] = pm
                        self._pinned.add(key)

    @staticmethod
    def _buf_to_pixmap(raw_bytes: bytes) -> QPixmap:
        fmt = getattr(QImage, "Format_RGB32", None) or QImage.Format.Format_RGB32
        img = QImage(raw_bytes, WORLD_TILE_PX, WORLD_TILE_PX, WORLD_TILE_PX * 4, fmt)
        return QPixmap.fromImage(img)

    def _bake_tile_bytes(self, params, mip: int, tx: int, ty: int) -> bytes:
        step_ft = float(2.0 ** mip)
        tile_ft = WORLD_TILE_PX * step_ft
        left_ft = tx * tile_ft
        top_ft = ty * tile_ft
        seed, x0, y0, W, H, mode_id, m_phase, cos_p, sin_p = params
        return _cy_render_world_tile_bgra(
            WORLD_TILE_PX, left_ft, top_ft, step_ft,
            seed, x0, y0, W, H, mode_id, m_phase, cos_p, sin_p,
            True,
        )

    def _bake_tile_sync(self, w, mip: int, tx: int, ty: int):
        if _cy_render_world_tile_bgra is not None and self._world_params is not None:
            raw = self._bake_tile_bytes(self._world_params, mip, tx, ty)
            return self._buf_to_pixmap(raw)
        # Pure-Python fallback if Cython extension isn't compiled
        step_ft = float(2.0 ** mip)
        tile_ft = WORLD_TILE_PX * step_ft
        trect = QRectF(tx * tile_ft * UNITS_PER_FT, ty * tile_ft * UNITS_PER_FT,
                       tile_ft * UNITS_PER_FT, tile_ft * UNITS_PER_FT)
        # Sample at 32x32 in pure Python fallback for responsiveness
        img = render_terrain(w, trect, 1.0 / (step_ft * UNITS_PER_FT), 32, 32, 4)
        return QPixmap.fromImage(img) if img is not None else None

    def _put_tile(self, key, pm: QPixmap):
        self._tiles[key] = pm
        self._tiles.move_to_end(key)
        while len(self._tiles) > self.MAX_TILES:
            evicted = False
            for k in list(self._tiles.keys()):
                if k not in self._pinned:
                    self._tiles.pop(k, None)
                    evicted = True
                    break
            if not evicted:
                break

    def _drain_ready(self):
        with self._lock:
            if not self._ready_bufs:
                return
            items = self._ready_bufs
            self._ready_bufs = []
            cur_wid = self._wid
        for wid, mip, tx, ty, raw in items:
            if wid != cur_wid:
                continue
            self._put_tile((mip, tx, ty), self._buf_to_pixmap(raw))

    def _submit_async(self, mip: int, tx: int, ty: int):
        if _cy_render_world_tile_bgra is None or self._world_params is None:
            return
        with self._lock:
            wid = self._wid
            job = (wid, mip, tx, ty)
            if job in self._pending or len(self._pending) >= 48:
                return
            self._pending.add(job)
            params = self._world_params

        def _worker():
            try:
                raw = self._bake_tile_bytes(params, mip, tx, ty)
                with self._lock:
                    self._pending.discard(job)
                    if self._wid == wid:
                        self._ready_bufs.append((wid, mip, tx, ty, raw))
                if self._bridge is not None:
                    self._bridge.ready.emit()
            except Exception:
                with self._lock:
                    self._pending.discard(job)

        self._pool.submit(_worker)

    def _draw_fallback_tile(self, p: QPainter, tile_rect: QRectF, mip: int, tx: int, ty: int) -> bool:
        # 1. Try any already-cached coarser parent mip tile (instant, zero allocation!)
        for up in range(1, 12):
            pmip = mip + up
            if pmip > 16:
                break
            ptx = tx >> up
            pty = ty >> up
            parent = self._tiles.get((pmip, ptx, pty))
            if parent is not None:
                scale = 1 << up
                sub = WORLD_TILE_PX / scale
                sx = (tx - (ptx << up)) * sub
                sy = (ty - (pty << up)) * sub
                p.drawPixmap(tile_rect, parent, QRectF(sx, sy, sub, sub))
                return True
        # 2. Try 1-level finer child tiles when zooming out
        cmip = mip - 1
        if cmip >= -2:
            hw = tile_rect.width() * 0.5
            hh = tile_rect.height() * 0.5
            drew_any = False
            for dy in (0, 1):
                for dx in (0, 1):
                    child = self._tiles.get((cmip, tx * 2 + dx, ty * 2 + dy))
                    if child is not None:
                        sub_r = QRectF(tile_rect.left() + dx * hw, tile_rect.top() + dy * hh, hw, hh)
                        p.drawPixmap(sub_r, child, QRectF(0, 0, child.width(), child.height()))
                        drew_any = True
            if drew_any:
                return True
        return False

    def draw(self, view, w, p: QPainter, vr: QRectF, z: float, is_nav: bool, no_async: bool = False):
        self._ensure_bridge()
        self._views.add(view)
        self._reset_for_world(w)
        self._drain_ready()

        # Choose power-of-2 mip level: ~1 terrain sample per 2 screen pixels.
        # Clamp minimum mip to 3 (8 ft/px -> 1024 ft tiles) because macro world biomes/elevation vary smoothly
        # over thousands of feet — so town & tactical zoom only blit ~4 tiles (<3ms) instead of 35!
        screen_ft_per_px = 1.0 / max(1e-9, z * UNITS_PER_FT)
        target_step_ft = (6.0 if no_async else (3.5 if is_nav else 2.0)) * screen_ft_per_px
        mip = max(3, min(16, int(math.floor(math.log2(max(8.0, target_step_ft))))))
        step_ft = float(2.0 ** mip)
        tile_ft = WORLD_TILE_PX * step_ft
        tile_u = tile_ft * UNITS_PER_FT

        fx0, fy0 = vr.left() / UNITS_PER_FT, vr.top() / UNITS_PER_FT
        fx1, fy1 = vr.right() / UNITS_PER_FT, vr.bottom() / UNITS_PER_FT
        tx0 = math.floor(fx0 / tile_ft)
        tx1 = math.floor(fx1 / tile_ft)
        ty0 = math.floor(fy0 / tile_ft)
        ty1 = math.floor(fy1 / tile_ft)

        # Safety cap if view is extremely zoomed out beyond root mip
        if (tx1 - tx0 + 1) * (ty1 - ty0 + 1) > 80:
            mip = min(16, self._root_mip)
            step_ft = float(2.0 ** mip)
            tile_ft = WORLD_TILE_PX * step_ft
            tile_u = tile_ft * UNITS_PER_FT
            tx0 = math.floor(fx0 / tile_ft)
            tx1 = math.floor(fx1 / tile_ft)
            ty0 = math.floor(fy0 / tile_ft)
            ty1 = math.floor(fy1 / tile_ft)

        # Sync budget: bake up to 5 ms synchronously on settled frames (7 tiles in C!) so cold jumps snap sharp immediately;
        # during active pan/zoom drags (`is_nav`), keep sync budget at 0 ms and rely on parent mipmaps + async workers!
        t_start = time.perf_counter()
        sync_budget_s = 0.0 if is_nav else (0.0055 if _cy_render_world_tile_bgra is not None else 0.012)
        was_aa = bool(p.renderHints() & QPainter.Antialiasing)
        if was_aa:
            p.setRenderHint(QPainter.Antialiasing, False)
        p.setRenderHint(QPainter.SmoothPixmapTransform, not is_nav)

        # During active zoom bursts (`is_nav` + changing zoom), skip throwing away async bakes for intermediate mip levels;
        # during steady-zoom panning, allow up to 3 in-flight async tiles so panning stays crisp without stealing main-thread CPU!
        last_z = getattr(view, "_pyramid_last_z", 0.0)
        zoom_changing = is_nav and (last_z <= 0.0 or abs(z - last_z) > 0.02 * max(1e-9, last_z))
        view._pyramid_last_z = z

        for ty in range(ty0, ty1 + 1):
            y_u = ty * tile_u
            for tx in range(tx0, tx1 + 1):
                key = (mip, tx, ty)
                tile_rect = QRectF(tx * tile_u, y_u, tile_u, tile_u)
                pm = self._tiles.get(key)
                if pm is not None:
                    self._tiles.move_to_end(key)
                    p.drawPixmap(tile_rect, pm, QRectF(0, 0, pm.width(), pm.height()))
                    continue

                # Cache miss: try small inline bake budget if settled, else instant parent fallback + async worker!
                if sync_budget_s > 0.0 and (time.perf_counter() - t_start) < sync_budget_s:
                    pm = self._bake_tile_sync(w, mip, tx, ty)
                    if pm is not None:
                        self._put_tile(key, pm)
                        p.drawPixmap(tile_rect, pm, QRectF(0, 0, pm.width(), pm.height()))
                        continue

                self._draw_fallback_tile(p, tile_rect, mip, tx, ty)
                if not no_async and not zoom_changing and (not is_nav or len(self._pending) < 3):
                    self._submit_async(mip, tx, ty)

        if was_aa:
            p.setRenderHint(QPainter.Antialiasing, True)


_WORLD_TILE_PYRAMID = WorldTilePyramid()


# ----------------------------------------------------------------------------- Batched Rivers & World Roads (#5)
_STYLE_ALIASES = {"asphalt": "paved", "highway": "paved"}
_LOWER_ROAD_LOOK = {str(k).lower(): v for k, v in ROAD_LOOK.items()}
_FALLBACK_ROAD_LOOK = (
    _LOWER_ROAD_LOOK.get("paved")
    or _LOWER_ROAD_LOOK.get("dirt")
    or next(iter(ROAD_LOOK.values()))
)


class _WorldVectorBatches:
    """Pre-batched spatial & macro QPainterPaths for generated rivers and regional roads.

    Collapses hundreds of per-river / per-road drawPath() calls into ~4-10 merged draw calls!
    """

    def __init__(self):
        self._wid = 0
        self._cell_ft = 4000.0
        self._macro_rivers = {}   # width_bucket -> QPainterPath
        self._river_segs = {}     # (cx, cy) -> list of (minx, miny, maxx, maxy, wb, ax, ay, bx, by)
        self._macro_roads = {}    # (s_key, width_bucket) -> QPainterPath
        self._road_segs = {}      # (cx, cy) -> list of (minx, miny, maxx, maxy, s_key, wb, ax, ay, bx, by)

    @staticmethod
    def _w_bucket(w_ft: float) -> float:
        w = max(4.0, float(w_ft or 12.0))
        if w <= 10.0:
            return 8.0
        if w <= 18.0:
            return 14.0
        if w <= 30.0:
            return 24.0
        if w <= 48.0:
            return 38.0
        return round(w / 12.0) * 12.0

    def ensure(self, w):
        wid = id(w)
        if self._wid == wid:
            return
        self._wid = wid
        # Tight 4,000 ft spatial hash cells so local/town zoom only ever touches segments actually inside the viewport!
        self._cell_ft = 4000.0
        inv_c = 1.0 / self._cell_ft
        self._macro_rivers = {}
        self._river_segs = {}
        self._macro_roads = {}
        self._road_segs = {}

        # Batch rivers (macro simplified merged path + tight 4,000ft spatial segment hash)
        macro_min_sq = (max(600.0, float(getattr(w, "W", 633600.0)) * 0.003)) ** 2
        for rv in (getattr(w, "rivers", None) or []):
            pts = rv.get("pts") if isinstance(rv, dict) else getattr(rv, "pts", None)
            if not pts or len(pts) < 2:
                continue
            width = rv.get("width", 12.0) if isinstance(rv, dict) else getattr(rv, "width", 12.0)
            wb = self._w_bucket(width)
            mp = self._macro_rivers.get(wb)
            if mp is None:
                mp = QPainterPath()
                self._macro_rivers[wb] = mp
            lx, ly = pts[0][0], pts[0][1]
            mp.moveTo(lx * UNITS_PER_FT, ly * UNITS_PER_FT)
            last_i = len(pts) - 1
            for idx_p, (px, py) in enumerate(pts[1:], 1):
                if idx_p == last_i or (px - lx) * (px - lx) + (py - ly) * (py - ly) >= macro_min_sq:
                    mp.lineTo(px * UNITS_PER_FT, py * UNITS_PER_FT)
                    lx, ly = px, py

            for (ax, ay), (bx, by) in zip(pts, pts[1:]):
                xlo, xhi = (ax, bx) if ax <= bx else (bx, ax)
                ylo, yhi = (ay, by) if ay <= by else (by, ay)
                seg = (xlo, ylo, xhi, yhi, wb, ax * UNITS_PER_FT, ay * UNITS_PER_FT, bx * UNITS_PER_FT, by * UNITS_PER_FT)
                for cy in range(int(math.floor(ylo * inv_c)), int(math.floor(yhi * inv_c)) + 1):
                    for cx in range(int(math.floor(xlo * inv_c)), int(math.floor(xhi * inv_c)) + 1):
                        self._river_segs.setdefault((cx, cy), []).append(seg)

        # Batch regional highways/roads (macro simplified merged path + tight 4,000ft spatial segment hash)
        for road in (getattr(w, "highways", None) or []):
            if isinstance(road, dict):
                raw_style = road.get("style") or road.get("kind") or road.get("type")
                pts = road.get("pts") or road.get("points")
                width = road.get("width", 26.0)
            else:
                raw_style = getattr(road, "style", None) or getattr(road, "kind", None) or getattr(road, "type", None)
                pts = getattr(road, "pts", None) or getattr(road, "points", None)
                width = getattr(road, "width", 26.0)
            if not pts or len(pts) < 2:
                continue
            s_key = _STYLE_ALIASES.get(str(raw_style or "").lower(), str(raw_style or "").lower())
            wb = self._w_bucket(width)
            rk = (s_key, wb)
            mp = self._macro_roads.get(rk)
            if mp is None:
                mp = QPainterPath()
                self._macro_roads[rk] = mp
            lx, ly = pts[0][0], pts[0][1]
            mp.moveTo(lx * UNITS_PER_FT, ly * UNITS_PER_FT)
            last_i = len(pts) - 1
            for idx_p, (px, py) in enumerate(pts[1:], 1):
                if idx_p == last_i or (px - lx) * (px - lx) + (py - ly) * (py - ly) >= macro_min_sq:
                    mp.lineTo(px * UNITS_PER_FT, py * UNITS_PER_FT)
                    lx, ly = px, py

            for (ax, ay), (bx, by) in zip(pts, pts[1:]):
                xlo, xhi = (ax, bx) if ax <= bx else (bx, ax)
                ylo, yhi = (ay, by) if ay <= by else (by, ay)
                seg = (xlo, ylo, xhi, yhi, s_key, wb, ax * UNITS_PER_FT, ay * UNITS_PER_FT, bx * UNITS_PER_FT, by * UNITS_PER_FT)
                for cy in range(int(math.floor(ylo * inv_c)), int(math.floor(yhi * inv_c)) + 1):
                    for cx in range(int(math.floor(xlo * inv_c)), int(math.floor(xhi * inv_c)) + 1):
                        self._road_segs.setdefault((cx, cy), []).append(seg)

    def draw_rivers(self, p: QPainter, fx0: float, fy0: float, fx1: float, fy1: float, z: float, is_nav: bool):
        if not self._macro_rivers:
            return
        use_macro = (z < 0.012) or (is_nav and z < 0.06)
        if use_macro:
            for wb, rpath in self._macro_rivers.items():
                rpen = QPen(QColor("#3b86cc"), max(2.2, wb * UNITS_PER_FT * z), Qt.SolidLine, Qt.FlatCap, Qt.BevelJoin)
                rpen.setCosmetic(True)
                p.setPen(rpen)
                p.drawPath(rpath)
            return

        # Local/regional zoom: collect ONLY viewport-intersecting segments into a compact merged path per width bucket!
        pad = 120.0
        qx0, qy0, qx1, qy1 = fx0 - pad, fy0 - pad, fx1 + pad, fy1 + pad
        inv_c = 1.0 / self._cell_ft
        seen = set()
        by_wb = {}
        for cy in range(int(math.floor(qy0 * inv_c)), int(math.floor(qy1 * inv_c)) + 1):
            for cx in range(int(math.floor(qx0 * inv_c)), int(math.floor(qx1 * inv_c)) + 1):
                segs = self._river_segs.get((cx, cy))
                if not segs:
                    continue
                for seg in segs:
                    sid = id(seg)
                    if sid in seen:
                        continue
                    xlo, ylo, xhi, yhi, wb, ax_u, ay_u, bx_u, by_u = seg
                    if xhi < qx0 or xlo > qx1 or yhi < qy0 or ylo > qy1:
                        continue
                    seen.add(sid)
                    rp = by_wb.get(wb)
                    if rp is None:
                        rp = QPainterPath()
                        by_wb[wb] = rp
                    rp.moveTo(ax_u, ay_u)
                    rp.lineTo(bx_u, by_u)

        if not by_wb:
            return
        tex_rivers = (z >= 0.06 and not is_nav)
        water_brush = None
        if tex_rivers:
            from map_canvas.textures import get_terrain_brush
            water_brush = get_terrain_brush("Water", low_res=(z < 0.14))

        for wb, rpath in by_wb.items():
            rw = max(wb * UNITS_PER_FT, 2.4 / z)
            if tex_rivers and rw * z >= 5.0 and water_brush is not None:
                p.setPen(QPen(QColor(154, 134, 94, 175), rw + 18.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.drawPath(rpath)
                p.setPen(QPen(QColor(148, 212, 245, 130), rw + 4.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.drawPath(rpath)
                p.setPen(QPen(water_brush, rw, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.drawPath(rpath)
            else:
                cap = Qt.FlatCap if is_nav else Qt.RoundCap
                join = Qt.BevelJoin if is_nav else Qt.RoundJoin
                p.setPen(QPen(QColor("#4f93c9"), rw, Qt.SolidLine, cap, join))
                p.drawPath(rpath)

    def draw_roads(self, p: QPainter, fx0: float, fy0: float, fx1: float, fy1: float, z: float, is_nav: bool):
        if not self._macro_roads:
            return
        use_macro = (z < 0.012) or (is_nav and z < 0.06)
        if use_macro:
            for (s_key, wb), path in self._macro_roads.items():
                casing, fill, minpx = _LOWER_ROAD_LOOK.get(s_key, _FALLBACK_ROAD_LOOK)
                wd = wb * UNITS_PER_FT
                if not is_nav:
                    cpen = QPen(QColor("#1e2026"), max(wd * 1.25 * z, minpx + 1.6), Qt.SolidLine, Qt.FlatCap, Qt.BevelJoin)
                    cpen.setCosmetic(True)
                    p.setPen(cpen)
                    p.drawPath(path)
                fpen = QPen(QColor(fill), max(wd * z, minpx), Qt.SolidLine, Qt.FlatCap, Qt.BevelJoin)
                fpen.setCosmetic(True)
                p.setPen(fpen)
                p.drawPath(path)
            return

        # Local/regional zoom: collect ONLY viewport-intersecting segments so we never stroke off-screen miles!
        pad = 120.0
        qx0, qy0, qx1, qy1 = fx0 - pad, fy0 - pad, fx1 + pad, fy1 + pad
        inv_c = 1.0 / self._cell_ft
        seen = set()
        by_rk = {}
        for cy in range(int(math.floor(qy0 * inv_c)), int(math.floor(qy1 * inv_c)) + 1):
            for cx in range(int(math.floor(qx0 * inv_c)), int(math.floor(qx1 * inv_c)) + 1):
                segs = self._road_segs.get((cx, cy))
                if not segs:
                    continue
                for seg in segs:
                    sid = id(seg)
                    if sid in seen:
                        continue
                    xlo, ylo, xhi, yhi, s_key, wb, ax_u, ay_u, bx_u, by_u = seg
                    if xhi < qx0 or xlo > qx1 or yhi < qy0 or ylo > qy1:
                        continue
                    seen.add(sid)
                    rk = (s_key, wb)
                    rp = by_rk.get(rk)
                    if rp is None:
                        rp = QPainterPath()
                        by_rk[rk] = rp
                    rp.moveTo(ax_u, ay_u)
                    rp.lineTo(bx_u, by_u)

        if not by_rk:
            return
        tex_roads = (z >= 0.14 and not is_nav)
        road_brush_fn = None
        if tex_roads:
            from map_canvas.textures import get_road_brush
            road_brush_fn = get_road_brush

        # Group by road style so overlapping world highways of the same type fuse seamlessly
        # (all casings first -> all fills/textures second per style)
        by_style = {}
        for (s_key, wb), path in by_rk.items():
            by_style.setdefault(s_key, []).append((wb, path))
        ordered_sk = [s for s in ("dirt", "cobblestone", "paved", "highway") if s in by_style]
        for s in by_style:
            if s not in ordered_sk:
                ordered_sk.append(s)

        for s_key in ordered_sk:
            entries = by_style[s_key]
            casing, fill, minpx = _LOWER_ROAD_LOOK.get(s_key, _FALLBACK_ROAD_LOOK)
            if is_nav:
                for wb, path in entries:
                    wd = wb * UNITS_PER_FT
                    p.setPen(QPen(QColor(fill), max(wd, minpx / z), Qt.SolidLine, Qt.FlatCap, Qt.BevelJoin))
                    p.drawPath(path)
                continue
            # Pass 1: all outer casings for this road style
            for wb, path in entries:
                wd = wb * UNITS_PER_FT
                p.setPen(QPen(QColor(casing), max(wd * 1.25, (minpx + 1.6) / z), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.drawPath(path)
            # Pass 2: all fills / textures for this road style (seamless junctions!)
            r_style = "Paved" if s_key in ("paved", "highway") else ("Cobblestone" if s_key == "cobblestone" else "Dirt")
            for wb, path in entries:
                wd = wb * UNITS_PER_FT
                if tex_roads and wd * z >= 8.0 and road_brush_fn is not None:
                    p.setPen(QPen(road_brush_fn(r_style, low_res=False), max(wd, minpx / z), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                else:
                    p.setPen(QPen(QColor(fill), max(wd, minpx / z), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.drawPath(path)


_WORLD_VECTORS = _WorldVectorBatches()


def draw_world(view, p, rect, scene_rect=None, scale_override=None):
    w = getattr(Atlas, "current", None)
    if w is None or worldgen is None:
        return
    z = float(scale_override) if scale_override is not None else view.transform().m11()
    vp = view.viewport()
    W, H = vp.width(), vp.height()
    if W <= 0 or H <= 0 or z == 0:
        return

    vr = scene_rect if scene_rect is not None else view.mapToScene(vp.rect()).boundingRect()
    fx0, fy0 = vr.left() / UNITS_PER_FT, vr.top() / UNITS_PER_FT
    fx1, fy1 = vr.right() / UNITS_PER_FT, vr.bottom() / UNITS_PER_FT

    is_nav = bool(getattr(view, "_is_navigating", False)) or (scene_rect is not None)
    pad_px = 240 if is_nav else 160
    pad_u = pad_px / z

    # 1. Mipmap Tile Pyramid (Cython nogil + instant parent-mip fallback + baked hillshade & canopy dots!)
    _WORLD_TILE_PYRAMID.draw(view, w, p, vr, z, is_nav)

    # 2 & 3. Macro zoom (< 0.012): cache Counties + Rivers + Highways into a single transparent QPixmap
    # so State Overview frames blit in ~2ms instead of re-stroking 27 county polygons + 200 highways every frame!
    _WORLD_VECTORS.ensure(w)
    if z < 0.012:
        mcache = getattr(view, "_macro_vec_cache", None)
        m_hit = False
        if mcache is not None:
            mc_wid, mc_z, mc_rect, mc_pm = mcache
            if mc_wid == id(w):
                # During active zoom/pan (`is_nav`), IMMEDIATELY scale/blit the cached macro vector pixmap
                # (< 1 ms!) instead of reallocating and re-stroking 27 counties + 200 highways on every wheel tick!
                if is_nav:
                    m_hit = True
                    p.drawPixmap(mc_rect, mc_pm, QRectF(0, 0, mc_pm.width(), mc_pm.height()))
                elif abs(mc_z - z) <= 1e-6 * max(1.0, z) and mc_rect.contains(vr):
                    m_hit = True
                    p.drawPixmap(mc_rect, mc_pm, QRectF(0, 0, mc_pm.width(), mc_pm.height()))
        if not m_hit:
            c_rect = vr.adjusted(-pad_u, -pad_u, pad_u, pad_u)
            cw = max(1, min(2200, int(math.ceil(c_rect.width() * z))))
            ch = max(1, min(1500, int(math.ceil(c_rect.height() * z))))
            mc_pm = QPixmap(cw, ch)
            mc_pm.fill(Qt.transparent)
            mp = QPainter(mc_pm)
            mp.setRenderHint(QPainter.Antialiasing, True)
            sx_m = cw / max(1e-6, c_rect.width())
            sy_m = ch / max(1e-6, c_rect.height())
            vl_u, vt_u = c_rect.left(), c_rect.top()
            cfx0, cfy0 = c_rect.left() / UNITS_PER_FT, c_rect.top() / UNITS_PER_FT
            cfx1, cfy1 = c_rect.right() / UNITS_PER_FT, c_rect.bottom() / UNITS_PER_FT

            counties = getattr(w, "counties", None) or []
            if counties:
                tint_alpha = int(max(0.0, min(52.0, (0.006 - z) / 0.0055 * 52.0))) if z < 0.006 else 0
                border_pen = QPen(QColor(226, 232, 240, 155 if z < 0.006 else 95), 1.5, Qt.DashLine)
                for county in counties:
                    if not worldgen.overlaps(county.bbox, cfx0, cfy0, cfx1, cfy1):
                        continue
                    sp_poly = QPolygonF([
                        QPointF((px * UNITS_PER_FT - vl_u) * sx_m, (py * UNITS_PER_FT - vt_u) * sy_m)
                        for px, py in county.polygon
                    ])
                    if tint_alpha > 0:
                        col = QColor(county.color)
                        col.setAlpha(tint_alpha)
                        mp.setBrush(col)
                    else:
                        mp.setBrush(Qt.NoBrush)
                    mp.setPen(border_pen)
                    mp.drawPolygon(sp_poly)

            mp.setBrush(Qt.NoBrush)
            mp.scale(sx_m, sy_m)
            mp.translate(-vl_u, -vt_u)
            _WORLD_VECTORS.draw_rivers(mp, cfx0, cfy0, cfx1, cfy1, z, False)
            if getattr(w, "highways", None):
                _WORLD_VECTORS.draw_roads(mp, cfx0, cfy0, cfx1, cfy1, z, False)
            mp.end()
            view._macro_vec_cache = (id(w), z, c_rect, mc_pm)
            p.drawPixmap(c_rect, mc_pm, QRectF(0, 0, mc_pm.width(), mc_pm.height()))
    else:
        # Regional/Town zoom (>= 0.012): draw subtle county borders + tightly culled viewport rivers & roads
        counties = getattr(w, "counties", None) or []
        if counties and z < 0.025:
            p.save()
            p.resetTransform()
            p.setRenderHint(QPainter.Antialiasing, not is_nav)
            border_pen = QPen(QColor(226, 232, 240, 95), 1.5, Qt.DashLine)
            vl_u, vt_u = vr.left(), vr.top()
            for county in counties:
                if not worldgen.overlaps(county.bbox, fx0, fy0, fx1, fy1):
                    continue
                sp_poly = QPolygonF([
                    QPointF((px * UNITS_PER_FT - vl_u) * z, (py * UNITS_PER_FT - vt_u) * z)
                    for px, py in county.polygon
                ])
                p.setBrush(Qt.NoBrush)
                p.setPen(border_pen)
                p.drawPolygon(sp_poly)
            p.restore()

        p.setBrush(Qt.NoBrush)
        _WORLD_VECTORS.draw_rivers(p, fx0, fy0, fx1, fy1, z, is_nav)

        if getattr(w, "highways", None):
            town_cutouts = None
            cutout_holes = ()
            if z >= 0.015:
                if hasattr(w, "settlement_cutout_polys_in_rect"):
                    cut_cache = getattr(view, "_cutout_cache", None)
                    if cut_cache is None and hasattr(view, "main") and hasattr(view.main, "view"):
                        cut_cache = getattr(view.main.view, "_cutout_cache", None)
                    if cut_cache is not None and cut_cache[0] == id(w) and (cut_cache[1].contains(vr) or is_nav):
                        town_cutouts = cut_cache[2]
                        cutout_holes = cut_cache[3] if len(cut_cache) > 3 else ()
                    elif not is_nav:
                        crect = vr.adjusted(-pad_u, -pad_u, pad_u, pad_u)
                        cfx0, cfy0 = crect.left() / UNITS_PER_FT, crect.top() / UNITS_PER_FT
                        cfx1, cfy1 = crect.right() / UNITS_PER_FT, crect.bottom() / UNITS_PER_FT
                        polys = w.settlement_cutout_polys_in_rect(cfx0, cfy0, cfx1, cfy1)
                        holes = []
                        if polys:
                            town_cutouts = QPainterPath()
                            town_cutouts.addRect(crect.adjusted(-200, -200, 200, 200))
                            for poly_pts in polys:
                                hole = QPainterPath()
                                hole.addPolygon(QPolygonF([QPointF(px * UNITS_PER_FT, py * UNITS_PER_FT) for px, py in poly_pts]))
                                hole.closeSubpath()
                                holes.append((hole, hole.controlPointRect()))
                                town_cutouts = town_cutouts.subtracted(hole)
                        cutout_holes = tuple(holes)
                        view._cutout_cache = (id(w), crect, town_cutouts, cutout_holes)
                elif (not is_nav) and hasattr(w, "settlement_bboxes_in_rect"):
                    bbs = w.settlement_bboxes_in_rect(fx0, fy0, fx1, fy1)
                    if bbs:
                        town_cutouts = QPainterPath()
                        town_cutouts.addRect(vr.adjusted(-200, -200, 200, 200))
                        holes = []
                        for bx0, by0, bx1, by1 in bbs:
                            hr = QRectF(bx0 * UNITS_PER_FT, by0 * UNITS_PER_FT,
                                        (bx1 - bx0) * UNITS_PER_FT, (by1 - by0) * UNITS_PER_FT)
                            hole = QPainterPath()
                            hole.addRect(hr)
                            holes.append((hole, hr))
                            town_cutouts = town_cutouts.subtracted(hole)
                        cutout_holes = tuple(holes)

            # Fast early-out: if the entire viewport lies strictly inside a town cutout, regional highways
            # are 100% clipped out — skip both setClipPath() and draw_roads() completely (saves ~18 ms/frame!)
            fully_occluded = False
            if cutout_holes:
                for hole, hbbox in cutout_holes:
                    if hbbox.contains(vr) and hole.contains(vr):
                        fully_occluded = True
                        break

            if not fully_occluded:
                if town_cutouts is not None:
                    p.save()
                    p.setClipPath(town_cutouts)

                _WORLD_VECTORS.draw_roads(p, fx0, fy0, fx1, fy1, z, is_nav)

                if town_cutouts is not None:
                    p.restore()

    settlements_fn = getattr(w, "settlements_in_rect", None)
    if z < DETAIL_ZOOM and callable(settlements_fn):
        p.save()
        p.resetTransform()
        for st in settlements_fn(fx0, fy0, fx1, fy1):
            if (st.kind == "village" and z < 3e-4) or (st.kind == "farm" and z < 2e-3) or (st.kind == "town" and z < 6e-5):
                continue
            sx, sy = (st.x * UNITS_PER_FT - vr.left()) * z, (st.y * UNITS_PER_FT - vr.top()) * z
            base = SYMBOL_PX.get(st.kind, 4)
            true_r = st.radius * UNITS_PER_FT * z
            if true_r > base and hasattr(w, "settlement_footprint_poly"):
                poly_pts = getattr(st, "_cached_fp_poly", None)
                if poly_pts is None:
                    poly_pts = w.settlement_footprint_poly(st, segments=22)
                    try:
                        st._cached_fp_poly = poly_pts
                    except Exception:
                        pass
                scr_poly = QPolygonF([
                    QPointF((px * UNITS_PER_FT - vr.left()) * z, (py * UNITS_PER_FT - vr.top()) * z)
                    for px, py in poly_pts
                ])
                p.setPen(QPen(QColor(226, 232, 240, 85), 1.0))
                p.setBrush(QColor(70, 75, 88, 95))
                p.drawPolygon(scr_poly)
            elif true_r > base:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(70, 70, 80, 75))
                p.drawEllipse(QPointF(sx, sy), true_r, true_r)
            p.setPen(QPen(QColor("#ffffff"), 1.2))
            p.setBrush(QColor(SYMBOL_COLOR.get(st.kind, "#e5e7eb")))
            p.drawEllipse(QPointF(sx, sy), base, base)
        p.restore()

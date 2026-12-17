from __future__ import annotations

import math
import random
import threading
from dataclasses import dataclass, field, MISSING
from typing import Dict, Iterable, List, Optional, Set, Tuple

try:
    from core._fast_kernels import (
        mix_fast as _cy_mix_fast,
        smooth_noise_2d as _cy_smooth_noise_2d,
        fbm_2d as _cy_fbm_2d,
        dist_point_to_segment as _cy_dist_point_to_segment,
        rot_rect_corners as _cy_rot_rect_corners,
        rot_rects_overlap as _cy_rot_rects_overlap,
        check_building_clear as _cy_check_building_clear,
        snap_to_nearest_road_fast as _cy_snap_to_nearest_road_fast,
        pack_curve_buildings_fast as _cy_pack_curve_buildings_fast,
    )
    CYTHON_ENABLED = True
except ImportError:
    _cy_mix_fast = None
    _cy_smooth_noise_2d = None
    _cy_fbm_2d = None
    _cy_dist_point_to_segment = None
    _cy_rot_rect_corners = None
    _cy_rot_rects_overlap = None
    _cy_check_building_clear = None
    _cy_snap_to_nearest_road_fast = None
    _cy_pack_curve_buildings_fast = None
    CYTHON_ENABLED = False


CHUNK_FT: int = 250
MILE_FT: float = 5280.0

COUNTY_STYLES: Tuple[str, ...] = (
    "ring",
    "suburban",
    "rural",
    "timber",
    "industrial",
    "metro",
)

COUNTY_STYLE_LABELS: Dict[str, Dict[str, str]] = {
    "Contagion": {
        "ring": "Historic River & Ring",
        "suburban": "Winding Suburbs",
        "rural": "Rural Farming",
        "timber": "Woodland & Valley",
        "industrial": "Freight & Mill",
        "metro": "Urban Metro",
    },
    "Sci-Fi": {
        "ring": "Radial Hub",
        "suburban": "Hab Terraces",
        "rural": "Agri-Basin",
        "timber": "Frontier Ridge",
        "industrial": "Cargo & Foundry",
        "metro": "Core Arcology",
    },
    "Fantasy": {
        "ring": "Ring & Market Town",
        "suburban": "Winding Shire",
        "rural": "Farming Vale",
        "timber": "Woodland March",
        "industrial": "Forge Barony",
        "metro": "Citadel Borough",
    },
    "Western": {
        "ring": "Creekbend Town",
        "suburban": "Valley Settlement",
        "rural": "Ranching Flats",
        "timber": "Timber & Mining",
        "industrial": "Railhead Depot",
        "metro": "Boomtown",
    },
}

COUNTY_PALETTE: Tuple[str, ...] = (
    "#f59e0b",  # warm amber
    "#38bdf8",  # sky blue
    "#c084fc",  # soft lavender
    "#facc15",  # golden yellow
    "#4ade80",  # soft mint
    "#fb923c",  # warm peach
)

COUNTY_NAME_PARTS: Dict[str, Tuple[List[str], List[str]]] = {
    "Contagion": (
        ["Alder", "Black", "Briar", "Cedar", "Clear", "Copper", "Crow", "Deep",
         "Elk", "Fern", "Frost", "Gray", "Green", "Hawk", "High", "Iron",
         "Mist", "Moss", "North", "Oak", "Pine", "Raven", "Red", "Silver",
         "Slate", "Stone", "Sun", "West", "White", "Wild", "Wind", "Wolf"],
        ["bank", "brook", "burn", "creek", "crest", "dale", "fall", "field",
         "ford", "glen", "haven", "hill", "hollow", "land", "marsh", "mere",
         "moor", "pass", "peak", "ridge", "rock", "run", "shore", "vale", "view", "wood"],
    ),
    "Western": (
        ["Red", "Dry", "Mesa", "Cinder", "Iron", "Copper", "Sage", "Dust",
         "Coyote", "Canyon", "Bitter", "Gold", "Silver", "Rattle", "Lone", "Sun",
         "Black", "Dead", "Hawk", "Sand", "Cactus", "High", "Broken", "Wild"],
        ["rock", "gulch", "creek", "bend", "flat", "mesa", "ridge", "basin",
         "wash", "gap", "bluff", "springs", "valley", "trail", "fork", "range"],
    ),
    "Fantasy": (
        ["Alder", "Ashen", "Black", "Briar", "Cedar", "Crown", "Dawn", "Dun",
         "Elder", "Frost", "Gold", "Green", "Grey", "Haw", "High", "Iron",
         "Mist", "Oak", "Raven", "Red", "Silver", "Storm", "Thorn", "Wolf"],
        ["barrow", "brook", "crest", "dale", "fell", "ford", "glen", "haven",
         "hold", "hollow", "keep", "mere", "mire", "moor", "ridge", "vale", "watch", "wood"],
    ),
    "Sci-Fi": (
        ["Aegis", "Apex", "Boreal", "Cobalt", "Cygnus", "Forge", "Helios", "Horizon",
         "Kepler", "Kestrel", "Meridian", "Nexus", "Nova", "Orion", "Solis", "Stratos",
         "Titan", "Vanguard", "Vega", "Vesper", "Zenith", "Calypso", "Hyperion", "Draco"],
        ["Prime", "Reach", "Basin", "Arc", "Drift", "Spire", "Rim", "Gate",
         "Shelf", "Core", "Belt", "Point", "Crest", "Node", "Span", "Verge"],
    ),
}

GENRE_DATA: Dict[str, dict] = {
    "Contagion": {
        "road_style": "Paved",
        "secondary_style": "Dirt",
        "building_kinds": [
            "house",
            "duplex",
            "apartments",
            "warehouse",
            "clinic",
            "pharmacy",
            "police",
            "gun_shop",
            "hardware",
            "gas_station",
            "fire_station",
            "market",
            "barn",
        ],
        "enemies": [("Walker", 0.60), ("Runner", 0.30), ("Brute", 0.10)],
    },
    "Fantasy": {
        "road_style": "Dirt",
        "secondary_style": "Dirt",
        "building_kinds": ["cottage", "tavern", "smith", "granary", "hall", "shrine"],
        "enemies": [("Goblin", 0.55), ("Bandit", 0.35), ("Ogre", 0.10)],
    },
    "Sci-Fi": {
        "road_style": "Paved",
        "secondary_style": "Paved",
        "building_kinds": ["hab", "depot", "relay", "medbay", "bunker", "hangar"],
        "enemies": [("Sec-Drone", 0.55), ("Cyborg", 0.35), ("Mech", 0.10)],
    },
    "Western": {
        "road_style": "Dirt",
        "secondary_style": "Dirt",
        "building_kinds": ["house", "shop", "inn", "barn", "warehouse"],
        "enemies": [("Outlaw", 0.65), ("Gunslinger", 0.35)],
    },
}

_GENRE_ALIASES: Dict[str, str] = {
    "contagion": "Contagion",
    "apocalypse": "Contagion",
    "modern": "Contagion",
    "fantasy": "Fantasy",
    "scifi": "Sci-Fi",
    "sci-fi": "Sci-Fi",
    "cyberpunk": "Sci-Fi",
    "western": "Western",
    "frontier": "Western",
}


def _normalize_genre(genre: str) -> str:
    if genre in GENRE_DATA:
        return genre
    return _GENRE_ALIASES.get(str(genre or "").strip().lower(), "Contagion")


def overlaps(
    bbox: Tuple[float, float, float, float],
    x0: float,
    y0: float,
    x1: float,
    y1: float,
) -> bool:
    bx0, by0, bx1, by1 = bbox
    return max(bx0, x0) <= min(bx1, x1) and max(by0, y0) <= min(by1, y1)

RANK: Dict[str, int] = {
    "city": 4,
    "town": 3,
    "village": 2,
    "farm": 1,
}

BIOMES: Tuple[str, ...] = (
    "Water",
    "Marsh",
    "Grassland",
    "Forest",
    "Scrub",
    "Rock",
)

TOWN_PREFIXES = [
    "Wolf", "Cedar", "Alder", "Spruce", "Rainier", "Bluff",
    "Maple", "Iron", "Crow", "Summit", "Fir", "River", "Bear",
    "Asheford", "Oakridge", "Pinecrest", "Hawthorne", "Ravenswood",
]

TOWN_SUFFIXES = [
    "Junction", "ville", "view", "wood", "Crossing", "creek",
    "burg", "Heights", "haven", "bay", "Ridge", "Hollow",
]


def mix(*vals: int) -> int:
    """Deterministic integer hash mixer for seeded procedural generation."""
    if _cy_mix_fast is not None:
        return _cy_mix_fast(vals)
    h = 0x9E3779B97F4A7C15
    for v in vals:
        x = int(v) & 0xFFFFFFFFFFFFFFFF
        x ^= x >> 30
        x = (x * 0xBF58476D1CE4E5B9) & 0xFFFFFFFFFFFFFFFF
        x ^= x >> 27
        x = (x * 0x94D049BB133111EB) & 0xFFFFFFFFFFFFFFFF
        x ^= x >> 31
        h ^= (x + 0x9E3779B97F4A7C15 + ((h << 6) & 0xFFFFFFFFFFFFFFFF) + (h >> 2))
        h &= 0xFFFFFFFFFFFFFFFF
    return h


def _smooth_noise_2d_py(x: float, y: float, seed: int) -> float:
    ix = math.floor(x)
    iy = math.floor(y)
    fx = x - ix
    fy = y - iy
    ux = fx * fx * (3.0 - 2.0 * fx)
    uy = fy * fy * (3.0 - 2.0 * fy)

    s_mix = (seed * 1442695041) & 0xFFFFFFFF
    x0 = (ix * 374761393) & 0xFFFFFFFF
    x1 = ((ix + 1) * 374761393) & 0xFFFFFFFF
    y0 = (iy * 668265263) & 0xFFFFFFFF
    y1 = ((iy + 1) * 668265263) & 0xFFFFFFFF

    h = (s_mix ^ x0 ^ y0) & 0xFFFFFFFF
    h = ((h ^ (h >> 13)) * 1274126177) & 0xFFFFFFFF
    v00 = ((h ^ (h >> 16)) & 0xFFFF) * (1.0 / 65535.0)

    h = (s_mix ^ x1 ^ y0) & 0xFFFFFFFF
    h = ((h ^ (h >> 13)) * 1274126177) & 0xFFFFFFFF
    v10 = ((h ^ (h >> 16)) & 0xFFFF) * (1.0 / 65535.0)

    h = (s_mix ^ x0 ^ y1) & 0xFFFFFFFF
    h = ((h ^ (h >> 13)) * 1274126177) & 0xFFFFFFFF
    v01 = ((h ^ (h >> 16)) & 0xFFFF) * (1.0 / 65535.0)

    h = (s_mix ^ x1 ^ y1) & 0xFFFFFFFF
    h = ((h ^ (h >> 13)) * 1274126177) & 0xFFFFFFFF
    v11 = ((h ^ (h >> 16)) & 0xFFFF) * (1.0 / 65535.0)

    top = v00 + (v10 - v00) * ux
    bot = v01 + (v11 - v01) * ux
    return top + (bot - top) * uy


def _fbm_2d_py(x: float, y: float, seed: int, octaves: int = 3) -> float:
    total = 0.0
    amp = 0.5
    freq = 1.0
    norm = 0.0
    for i in range(octaves):
        total += amp * _smooth_noise_2d_py(x * freq, y * freq, seed + i * 131)
        norm += amp
        amp *= 0.5
        freq *= 2.05
    return total / max(1e-6, norm)


_smooth_noise_2d = _cy_smooth_noise_2d if _cy_smooth_noise_2d is not None else _smooth_noise_2d_py
_fbm_2d = _cy_fbm_2d if _cy_fbm_2d is not None else _fbm_2d_py


def _safe_float(val: object, default: float) -> float:
    if val is None or isinstance(val, bool):
        return default
    if callable(val):
        try:
            val = val()
        except TypeError:
            return default
    if isinstance(val, (list, tuple)):
        if not val:
            return default
        val = val[0]
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return default
        try:
            num = float(s)
            return num if math.isfinite(num) else default
        except ValueError:
            return default
    try:
        num = float(val)
        return num if math.isfinite(num) else default
    except (TypeError, ValueError):
        return default


def generate_building_interior(
    x: float = 0.0,
    y: float = 0.0,
    w: float = 24.0,
    h: float = 20.0,
    kind: str = "House",
    seed: int = 1337,
    genre: str = "apocalypse",
    force: bool = False,
    angle: float = 0.0,
) -> List[dict]:
    """Generate distinct archetype-tailored room layouts & furniture, rotated to match the building footprint."""
    bx = _safe_float(x, 0.0)
    by = _safe_float(y, 0.0)
    bw = max(14.0, _safe_float(w, 24.0))
    bh = max(14.0, _safe_float(h, 20.0))
    ang_deg = _safe_float(angle, 0.0)
    b_key = str(kind or "House").strip().lower() or "house"

    rng = random.Random(
        mix(seed, int(bx * 10), int(by * 10), int(bw * 10), int(bh * 10), 1 if force else 0)
    )

    x0, y0 = bx + 0.5, by + 0.5
    x1, y1 = bx + bw - 0.5, by + bh - 0.5
    cx, cy = bx + bw * 0.5, by + bh * 0.5
    specs: List[dict] = []

    def add_door(p1, p2, hp=0):
        d = {"t": "doorwall", "pts": [p1, p2], "kind": "door", "is_open": False, "is_door": True}
        if hp > 0:
            d["hp_max"] = hp
            d["hp_cur"] = hp
        specs.append(d)

    def add_window(p1, p2, hp=0):
        d = {"t": "doorwall", "pts": [p1, p2], "kind": "window", "is_window": True, "is_door": False}
        if hp > 0:
            d["hp_max"] = hp
            d["hp_cur"] = hp
        specs.append(d)

    def add_wall(p1, p2):
        specs.append({"t": "wall", "pts": [p1, p2], "kind": "interior"})

    def add_prop(pkind, px, py, rot=0.0):
        # Clamp inside building padding
        px = max(x0 + 2.2, min(x1 - 2.2, px))
        py = max(y0 + 2.2, min(y1 - 2.2, py))
        specs.append({"t": "prop", "kind": pkind, "x": px, "y": py, "rot": rot})

    door_h = min(2.2, bw * 0.09)
    win_h = min(2.2, min(bw, bh) * 0.11)

    # Categorize building archetype
    if b_key in ("clinic", "pharmacy", "medbay", "hospital"):
        # Reception lobby + corridor + 2 exam rooms + locked pharmacy/medbay storage
        add_door((cx - door_h, y1), (cx + door_h, y1), hp=15)
        add_window((bx + bw * 0.25 - win_h, y1), (bx + bw * 0.25 + win_h, y1), hp=5)
        add_window((bx + bw * 0.75 - win_h, y1), (bx + bw * 0.75 + win_h, y1), hp=5)
        lobby_y = by + bh * 0.66
        add_wall((x0, lobby_y), (cx - 2.5, lobby_y))
        add_wall((cx + 2.5, lobby_y), (x1, lobby_y))
        # Upper exam rooms / pharmacy divider
        add_wall((cx, y0), (cx, lobby_y - 3.0))
        add_door((cx - 2.5, lobby_y), (cx + 2.5, lobby_y), hp=8)
        # Reception counter & terminal in lobby
        add_prop("counter", bx + bw * 0.30, by + bh * 0.80, 0)
        add_prop("terminal", bx + bw * 0.30, by + bh * 0.78, 0)
        add_prop("table", bx + bw * 0.74, by + bh * 0.82, 0)
        # Left exam room: beds + supply shelf
        add_prop("bed", bx + bw * 0.22, by + bh * 0.28, 90)
        add_prop("bed", bx + bw * 0.22, by + bh * 0.48, 90)
        add_prop("shelf", bx + bw * 0.36, by + bh * 0.16, 0)
        # Right pharmacy/storage: shelves + chest + counter
        add_prop("shelf", bx + bw * 0.68, by + bh * 0.20, 0)
        add_prop("shelf", bx + bw * 0.82, by + bh * 0.20, 0)
        add_prop("counter", bx + bw * 0.75, by + bh * 0.42, 0)
        add_prop("chest", bx + bw * 0.84, by + bh * 0.54, 0)

    elif b_key in ("police", "gun_shop", "fire_station", "bunker"):
        # Front desk + briefing room + reinforced holding cell / armory
        add_door((cx - door_h, y1), (cx + door_h, y1), hp=18)
        add_window((x0, cy - win_h), (x0, cy + win_h), hp=5)
        add_window((x1, cy - win_h), (x1, cy + win_h), hp=5)
        cell_x = bx + bw * 0.62
        cell_y = by + bh * 0.48
        # Reinforced armory / holding cell in back-right
        add_wall((cell_x, y0), (cell_x, cell_y))
        add_wall((cell_x, cell_y), (x1 - 4.2, cell_y))
        add_door((x1 - 4.2, cell_y), (x1 - 0.8, cell_y), hp=30)
        # Front desk & terminals
        add_prop("counter", bx + bw * 0.34, by + bh * 0.76, 0)
        add_prop("terminal", bx + bw * 0.26, by + bh * 0.74, 0)
        add_prop("table", bx + bw * 0.28, by + bh * 0.34, 0)
        add_prop("shelf", bx + bw * 0.14, by + bh * 0.20, 90)
        # Inside armory / cell
        add_prop("crate", bx + bw * 0.76, by + bh * 0.20, 0)
        add_prop("chest", bx + bw * 0.86, by + bh * 0.22, 0)
        add_prop("shelf", bx + bw * 0.78, by + bh * 0.36, 0)
        if b_key == "fire_station":
            add_prop("barricade", bx + bw * 0.74, by + bh * 0.76, 0)

    elif b_key in ("hardware", "warehouse", "depot", "barn", "hangar"):
        # Open industrial floor, wide bay door, parallel shelving/crate aisles, corner office
        bay_h = min(4.2, bw * 0.16)
        add_door((cx - bay_h, y1), (cx + bay_h, y1), hp=18)
        # Corner manager office (top-left)
        off_x = bx + bw * 0.34
        off_y = by + bh * 0.34
        add_wall((off_x, y0), (off_x, off_y - 3.2))
        add_door((off_x, off_y - 3.2), (off_x, off_y), hp=8)
        add_wall((x0, off_y), (off_x, off_y))
        add_prop("table", bx + bw * 0.17, by + bh * 0.18, 0)
        add_prop("terminal" if genre != "fantasy" else "chest", bx + bw * 0.24, by + bh * 0.18, 0)
        # Storage racks & crate aisles across main floor
        for row_f in (0.24, 0.54, 0.76):
            if row_f > 0.40:
                add_prop("shelf" if b_key == "hardware" else "crate", bx + bw * 0.22, by + bh * row_f, 0)
            add_prop("shelf" if b_key == "hardware" else "crate", bx + bw * 0.56, by + bh * row_f, 0)
            add_prop("crate", bx + bw * 0.82, by + bh * row_f, rng.choice((0, 90)))
        if b_key == "barn":
            add_prop("wagon", bx + bw * 0.52, by + bh * 0.62, 0)

    elif b_key in ("gas_station", "shop", "market", "relay"):
        # Storefront display windows, checkout counter, merchandise aisles, rear storeroom
        add_door((cx - door_h, y1), (cx + door_h, y1), hp=15)
        add_window((bx + bw * 0.22 - win_h, y1), (bx + bw * 0.22 + win_h, y1), hp=5)
        add_window((bx + bw * 0.78 - win_h, y1), (bx + bw * 0.78 + win_h, y1), hp=5)
        back_y = by + bh * 0.30
        add_wall((x0, back_y), (cx - 2.2, back_y))
        add_door((cx - 2.2, back_y), (cx + 2.2, back_y), hp=8)
        add_wall((cx + 2.2, back_y), (x1, back_y))
        # Checkout counter near front-left
        add_prop("counter", bx + bw * 0.22, by + bh * 0.78, 0)
        add_prop("terminal" if genre in ("apocalypse", "scifi") else "chest", bx + bw * 0.18, by + bh * 0.76, 0)
        # Parallel merchandise shelving aisles
        for sx_f in (0.42, 0.64, 0.84):
            add_prop("shelf", bx + bw * sx_f, by + bh * 0.54, 90)
            if bh >= 28:
                add_prop("shelf", bx + bw * sx_f, by + bh * 0.76, 90)
        # Back storeroom crates
        add_prop("crate", bx + bw * 0.22, by + bh * 0.15, 0)
        add_prop("crate", bx + bw * 0.78, by + bh * 0.15, 0)
        add_prop("shelf", bx + bw * 0.50, by + bh * 0.14, 0)

    elif b_key in ("inn", "tavern", "hall", "saloon"):
        # Common taproom with bar counter, tables, hearth, plus back lodging rooms
        add_door((cx - door_h, y1), (cx + door_h, y1), hp=15)
        add_window((x0, by + bh * 0.65 - win_h), (x0, by + bh * 0.65 + win_h), hp=5)
        add_window((x1, by + bh * 0.65 - win_h), (x1, by + bh * 0.65 + win_h), hp=5)
        room_y = by + bh * 0.36
        add_wall((x0, room_y), (cx - 2.0, room_y))
        add_door((cx - 2.0, room_y), (cx + 2.0, room_y), hp=8)
        add_wall((cx + 2.0, room_y), (x1, room_y))
        add_wall((cx, y0), (cx, room_y))
        # Taproom bar, hearth & tables
        add_prop("counter", bx + bw * 0.26, by + bh * 0.50, 0)
        add_prop("hearth", bx + bw * 0.84, by + bh * 0.52, 90)
        add_prop("table", bx + bw * 0.28, by + bh * 0.78, 0)
        add_prop("table", bx + bw * 0.66, by + bh * 0.76, 0)
        # Two lodging rooms at back
        add_prop("bed", bx + bw * 0.22, by + bh * 0.18, 0)
        add_prop("chest", bx + bw * 0.36, by + bh * 0.18, 0)
        add_prop("bed", bx + bw * 0.76, by + bh * 0.18, 0)
        add_prop("chest", bx + bw * 0.62, by + bh * 0.18, 0)

    elif b_key in ("shrine", "church", "temple"):
        # Sanctuary with pillars, altar, braziers, and rear vestry
        add_door((cx - door_h, y1), (cx + door_h, y1), hp=18)
        add_prop("altar", cx, by + bh * 0.24, 0)
        add_prop("brazier", bx + bw * 0.30, by + bh * 0.26, 0)
        add_prop("brazier", bx + bw * 0.70, by + bh * 0.26, 0)
        for py_f in (0.48, 0.72):
            add_prop("pillar", bx + bw * 0.22, by + bh * py_f, 0)
            add_prop("pillar", bx + bw * 0.78, by + bh * py_f, 0)
        add_prop("chest", cx, by + bh * 0.12, 0)

    else:
        # House / Cottage / Duplex / Apartments: multi-room residential floorplan
        door_cx = cx + rng.uniform(-bw * 0.08, bw * 0.08)
        add_door((door_cx - door_h, y1), (door_cx + door_h, y1), hp=15)
        add_window((x0, cy - win_h), (x0, cy + win_h), hp=5)
        add_window((x1, cy - win_h), (x1, cy + win_h), hp=5)
        wall_on_left = rng.choice([True, False])
        div_x = bx + bw * (0.44 if wall_on_left else 0.56)
        hall_y = by + bh * 0.54
        # Living/Kitchen divider + Bedroom partition with interior door
        add_wall((div_x, y0), (div_x, hall_y - 2.4))
        add_door((div_x, hall_y - 2.4), (div_x, hall_y + 1.2), hp=8)
        add_wall((div_x, hall_y + 1.2), (div_x, y1 - 3.6))
        if b_key in ("apartments", "duplex") and bw >= 36:
            add_wall((x0, hall_y), (div_x - 3.0, hall_y))
            add_wall((div_x + 3.0, hall_y), (x1, hall_y))
            add_prop("bed", bx + bw * 0.20, by + bh * 0.24, 0)
            add_prop("bed", bx + bw * 0.80, by + bh * 0.24, 0)
            add_prop("table", bx + bw * 0.22, by + bh * 0.76, 0)
            add_prop("table", bx + bw * 0.78, by + bh * 0.76, 0)
            add_prop("shelf", bx + bw * 0.34, by + bh * 0.16, 0)
            add_prop("chest", bx + bw * 0.66, by + bh * 0.16, 0)
        else:
            k_side = 0.24 if wall_on_left else 0.76
            b_side = 0.76 if wall_on_left else 0.24
            add_prop("table", bx + bw * k_side, by + bh * 0.70, 0)
            add_prop("counter", bx + bw * k_side, by + bh * 0.24, 0)
            add_prop("shelf", bx + bw * k_side, by + bh * 0.44, 0)
            add_prop("bed", bx + bw * b_side, by + bh * 0.28, 0)
            add_prop("chest", bx + bw * b_side, by + bh * 0.68, 0)

    # Rotate all generated interior geometry around building center (cx, cy) if building is rotated!
    if abs(ang_deg) > 0.01:
        rad = math.radians(ang_deg)
        ca, sa = math.cos(rad), math.sin(rad)

        def rot_pt(px, py):
            dx, dy = px - cx, py - cy
            return (cx + dx * ca - dy * sa, cy + dx * sa + dy * ca)

        for sp in specs:
            if "pts" in sp:
                sp["pts"] = [rot_pt(px, py) for px, py in sp["pts"]]
            if "x" in sp and "y" in sp:
                sp["x"], sp["y"] = rot_pt(sp["x"], sp["y"])
                sp["rot"] = (float(sp.get("rot", 0.0)) + ang_deg) % 360.0

    return specs


def chaikin(
    pts: List[Tuple[float, float]], iterations: int = 2
) -> List[Tuple[float, float]]:
    """Corner-cutting polyline smoothing (Chaikin's algorithm) for road curves."""
    if len(pts) < 3 or iterations <= 0:
        return list(pts)

    coords = [(float(x), float(y)) for x, y in pts]
    for _ in range(iterations):
        if len(coords) < 3:
            break
        nxt: List[Tuple[float, float]] = [coords[0]]
        for (x0, y0), (x1, y1) in zip(coords, coords[1:]):
            q = (0.75 * x0 + 0.25 * x1, 0.75 * y0 + 0.25 * y1)
            r = (0.25 * x0 + 0.75 * x1, 0.25 * y0 + 0.75 * y1)
            nxt.extend([q, r])
        nxt.append(coords[-1])
        coords = nxt
    return coords


def _dist_point_to_segment_py(
    px: float, py: float, ax: float, ay: float, bx: float, by: float
) -> float:
    dx, dy = bx - ax, by - ay
    len_sq = dx * dx + dy * dy
    if len_sq <= 1e-9:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / len_sq))
    proj_x = ax + t * dx
    proj_y = ay + t * dy
    return math.hypot(px - proj_x, py - proj_y)


_dist_point_to_segment = (
    _cy_dist_point_to_segment if _cy_dist_point_to_segment is not None else _dist_point_to_segment_py
)


def _clip_polygon_halfplane(
    poly: List[Tuple[float, float]],
    mx: float,
    my: float,
    nx: float,
    ny: float,
) -> List[Tuple[float, float]]:
    """Clip polygon to half-plane (p - m) . n >= 0 (Sutherland-Hodgman)."""
    if not poly:
        return []
    out: List[Tuple[float, float]] = []
    n_pts = len(poly)
    for i in range(n_pts):
        a = poly[i]
        b = poly[(i + 1) % n_pts]
        da = (a[0] - mx) * nx + (a[1] - my) * ny
        db = (b[0] - mx) * nx + (b[1] - my) * ny
        if da >= 0.0:
            out.append(a)
            if db < 0.0:
                t = da / max(1e-9, da - db)
                out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
        elif db >= 0.0:
            t = da / min(-1e-9, da - db)
            out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
    return out


def _point_in_poly(px: float, py: float, poly: List[Tuple[float, float]]) -> bool:
    inside = False
    n = len(poly)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / ((yj - yi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside


@dataclass
class County:
    uid: int
    name: str
    style: str
    color: str
    x: float
    y: float
    polygon: List[Tuple[float, float]]
    bbox: Tuple[float, float, float, float]


@dataclass
class Settlement:
    uid: int
    name: str
    kind: str  # "city", "town", "village", "farm"
    x: float
    y: float
    radius: float
    county_id: int = -1
    county_name: str = ""
    style: str = "suburban"

    def bbox(self) -> Tuple[float, float, float, float]:
        r = self.radius * 1.28
        return (
            self.x - r,
            self.y - r,
            self.x + r,
            self.y + r,
        )


@dataclass
class WorldGen:
    CHUNK_FT: int = 250
    seed: int = 1337
    genre: str = "Contagion"
    density: int = 1  # 0=low, 1=med, 2=high
    width_mi: float = 120.0
    height_mi: float = 80.0
    zombies: Dict[str, bool] = field(
        default_factory=lambda: {
            "cars": True,
            "barricades": True,
            "rubble": True,
            "overgrowth": True,
            "zombies": True,
        }
    )
    include_buildings: bool = True
    state_bounds: Optional[Tuple[float, float, float, float]] = None
    counties: List[County] = field(default_factory=list)
    cities: List[Settlement] = field(default_factory=list)
    towns: List[Settlement] = field(default_factory=list)
    villages: List[Settlement] = field(default_factory=list)
    farms: List[Settlement] = field(default_factory=list)
    highways: List[dict] = field(default_factory=list)
    rivers: List[dict] = field(default_factory=list)
    custom_settlements: List[Settlement] = field(default_factory=list)
    state_tiles: List[Tuple[int, int]] = field(default_factory=list)
    layout: str = "washington"

    def __init__(self, **kwargs) -> None:
        for f in self.__dataclass_fields__.values():
            if f.name in kwargs:
                setattr(self, f.name, kwargs.pop(f.name))
            elif f.default_factory is not MISSING:
                setattr(self, f.name, f.default_factory())
            elif f.default is not MISSING:
                setattr(self, f.name, f.default)
        self._extra_opts = kwargs
        self.done: set = set()
        self._used_names: Set[str] = set()
        self.__post_init__()

    def __post_init__(self) -> None:
        self.genre = _normalize_genre(self.genre)
        self.density = max(0, min(2, int(self.density)))
        self.width_mi = max(10.0, float(self.width_mi))
        self.height_mi = max(10.0, float(self.height_mi))
        # Resolve effective geography mode for Coastal Ridge vs Varied presets
        raw_layout = str(self.layout or "washington").strip().lower()
        if raw_layout in ("washington", "coastal_ridge"):
            self.geography_mode = "coastal_ridge"
        elif raw_layout in ("inland_river_valley", "highland_lakes", "coast_islands"):
            self.geography_mode = raw_layout
        else:
            varied_pool = ("inland_river_valley", "highland_lakes", "coast_islands")
            self.geography_mode = varied_pool[mix(self.seed, 919, 1) % len(varied_pool)]
        if self.state_bounds is None:
            hw = self.width_mi * MILE_FT * 0.5
            hh = self.height_mi * MILE_FT * 0.5
            self.state_bounds = (-hw, -hh, hw, hh)
        self.x0, self.y0, self.x1, self.y1 = self.state_bounds
        self.W = max(1.0, self.x1 - self.x0)
        self.H = max(1.0, self.y1 - self.y0)
        self.done = set()
        self._used_names = set()
        self._plan_lock = threading.RLock()
        self._block_cache: Dict[Tuple[int, int, int], List[dict]] = {}
        self._style_params_cache: Dict[str, dict] = {}
        self._warped_node_cache: Dict[Tuple[int, int, int], Tuple[float, float]] = {}
        self._block_active_cache: Dict[Tuple[int, int, int], bool] = {}
        self._ring_node_cache: Dict[Tuple[int, int, int], Tuple[float, float]] = {}
        self._ring_active_cache: Dict[Tuple[int, int, int], bool] = {}
        self._water_cell_cache: Dict[Tuple[int, int], Optional[bool]] = {}
        self._highway_bboxes: Optional[List[Tuple[float, float, float, float, dict]]] = None
        self._settlement_plans: Dict[int, dict] = {}
        self._build_counties()
        self._build_state_settlements()
        self._build_rivers()
        self.starting_town_name: str = ""
        self._pick_starting_town()

    def _pick_starting_town(self) -> Optional[Settlement]:
        """Deterministically designate one well-centered town as the world's Starting Town."""
        cx = (self.x0 + self.x1) * 0.5
        cy = (self.y0 + self.y1) * 0.5
        pool = list(self.towns) or list(self.cities) or list(self.villages)
        if not pool:
            self.starting_town_name = ""
            return None
        chosen = min(pool, key=lambda s: math.hypot(s.x - cx, s.y - cy))
        self.starting_town_name = chosen.name
        return chosen

    def get_starting_town(self) -> Optional[Settlement]:
        """Return the designated Starting Town settlement (picking one if unset)."""
        if self.starting_town_name:
            for s in self.all_settlements():
                if s.name == self.starting_town_name:
                    return s
        return self._pick_starting_town()

    def stats(self) -> dict:
        return {
            "geography": getattr(self, "geography_mode", "coastal_ridge"),
            "counties": len(self.counties),
            "cities": len(self.cities),
            "towns": len(self.towns),
            "villages": len(self.villages),
            "farms": len(self.farms),
            "highways": len(self.highways),
            "rivers": len(self.rivers),
        }

    def inside(self, x: float, y: float) -> bool:
        return self.x0 <= x <= self.x1 and self.y0 <= y <= self.y1

    @staticmethod
    def overlaps(
        bbox: Tuple[float, float, float, float],
        x0: float,
        y0: float,
        x1: float,
        y1: float,
    ) -> bool:
        bx0, by0, bx1, by1 = bbox
        return max(bx0, x0) <= min(bx1, x1) and max(by0, y0) <= min(by1, y1)

    def elevation(self, x: float, y: float) -> float:
        # Macro geography scaled to state width so coastlines, valleys, and mountain ridges feel state-sized
        freq = 3.2 / max(12000.0, self.W)
        n = _fbm_2d(x * freq, y * freq, self.seed, octaves=3) * 2.0 - 1.0
        nx = (x - (self.x0 + self.x1) * 0.5) / (self.W * 0.5)
        ny = (y - (self.y0 + self.y1) * 0.5) / (self.H * 0.5)
        mode = getattr(self, "geography_mode", "coastal_ridge")
        if mode == "coastal_ridge":
            # Puget/coastal west, Cascade ridge slightly west-of-center, plateau east
            coast = -0.45 * max(0.0, -nx - 0.65) / 0.35
            cascade = 0.55 * math.exp(-((nx + 0.12) / 0.24) ** 2)
            return n * 0.72 + coast + cascade - 0.06
        if mode == "inland_river_valley":
            # Broad lush river basin meandering through center, rising into wooded foothills on both flanks
            meander = 0.28 * math.sin(ny * 2.4 + (self.seed % 17))
            valley = -0.34 * math.exp(-((nx - meander) / 0.32) ** 2)
            flanks = 0.36 * min(1.0, abs(nx - meander) ** 1.3)
            return n * 0.58 + valley + flanks + 0.06
        if mode == "highland_lakes":
            # High alpine ridges carved by deep glacial lake pockets
            basin = _fbm_2d(x * freq * 1.45, y * freq * 1.45, self.seed + 313, octaves=2)
            lake_carve = -0.95 * max(0.0, 0.34 - basin) / 0.34
            ridge = 0.34 * math.exp(-((ny + 0.15 * math.sin(nx * 2.0)) / 0.45) ** 2)
            return n * 0.62 + ridge + lake_carve + 0.14
        # coast_islands: sheltered bays & archipelago islands along south/west seaboard
        phase = (self.seed % 360) * (math.pi / 180.0)
        sea_slope = -0.42 * max(0.0, (nx * math.cos(phase) + ny * math.sin(phase)) - 0.12)
        islands = 0.46 * (_fbm_2d(x * freq * 2.1, y * freq * 2.1, self.seed + 701, octaves=2) - 0.45)
        return n * 0.64 + sea_slope + islands - 0.08

    def moisture(self, x: float, y: float) -> float:
        freq = 3.6 / max(12000.0, self.W)
        m = _fbm_2d(x * freq, y * freq, self.seed + 509, octaves=3)
        nx = (x - (self.x0 + self.x1) * 0.5) / (self.W * 0.5)
        mode = getattr(self, "geography_mode", "coastal_ridge")
        if mode == "coastal_ridge":
            bias = -0.22 * nx
        elif mode == "inland_river_valley":
            bias = 0.14 * math.exp(-((nx) / 0.45) ** 2)
        elif mode == "highland_lakes":
            bias = 0.08
        else:
            bias = 0.12
        return max(0.0, min(1.0, m + bias))

    def is_water(self, x: float, y: float) -> bool:
        # Macro elevation varies over tens of thousands of feet; cache unambiguous 120-ft land/water cells
        # and fall back to exact elevation() only along shoreline transition cells.
        cell_key = (int(math.floor(x * (1.0 / 120.0))), int(math.floor(y * (1.0 / 120.0))))
        cached = self._water_cell_cache.get(cell_key)
        if cached is not None:
            return cached
        if cell_key not in self._water_cell_cache:
            e = self.elevation((cell_key[0] + 0.5) * 120.0, (cell_key[1] + 0.5) * 120.0)
            if len(self._water_cell_cache) >= 16384:
                self._water_cell_cache.clear()
            if e > -0.38:
                self._water_cell_cache[cell_key] = False
                return False
            if e < -0.46:
                self._water_cell_cache[cell_key] = True
                return True
            self._water_cell_cache[cell_key] = None
        return self.elevation(x, y) < -0.42

    def biome_at(self, x: float, y: float) -> str:
        e = self.elevation(x, y)
        if e < -0.42:
            return "Water"
        m = self.moisture(x, y)
        if e < -0.24 and m > 0.54:
            return "Marsh"
        if e > 0.62:
            return "Rock"
        if e > 0.32 and m < 0.45:
            return "Scrub"
        if m > 0.48 or (0.02 < e < 0.56 and m > 0.36):
            return "Forest"
        return "Grassland"

    def _name_for(self, rng: random.Random, kind: str) -> str:
        suffixes = {
            "city": [" Metro", " City", " Crossing", ""],
            "town": ["", " Town", " Junction", " Hollow", " Falls"],
            "village": [" Village", " Corners", " Siding", " Creek"],
            "farm": [" Homestead", " Ranch", " Farmstead"],
        }
        suf_pool = suffixes.get(kind, [""])

        for _ in range(160):
            prefix = rng.choice(TOWN_PREFIXES)
            if kind in ("town", "village") and rng.random() < 0.45:
                ts = rng.choice(TOWN_SUFFIXES)
                base = f"{prefix}{ts}" if ts and ts[0].islower() else f"{prefix} {ts}"
                candidate = base.strip()
            else:
                candidate = f"{prefix}{rng.choice(suf_pool)}".strip()
            if candidate not in self._used_names:
                self._used_names.add(candidate)
                return candidate

        fallback = f"{rng.choice(TOWN_PREFIXES)} {len(self._used_names) + 1}"
        self._used_names.add(fallback)
        return fallback

    def _build_counties(self) -> None:
        """Partition the state into organic named Counties, each with its own town style."""
        self.counties = []
        rng = random.Random(mix(self.seed, 2026, int(self.width_mi), int(self.height_mi)))

        # Choose county count proportional to map size (e.g. 120x80 -> 4x3=12, 240x160 -> 5x3=15, 360x240 -> 6x4=24)
        if self.width_mi <= 150:
            ncols, nrows = 4, 3
        elif self.width_mi <= 280:
            ncols, nrows = 5, 3
        else:
            ncols, nrows = 6, 4

        cell_w = self.W / ncols
        cell_h = self.H / nrows
        seeds: List[Tuple[float, float]] = []
        for r in range(nrows):
            for c in range(ncols):
                sx = self.x0 + (c + rng.uniform(0.24, 0.76)) * cell_w
                sy = self.y0 + (r + rng.uniform(0.24, 0.76)) * cell_h
                seeds.append((sx, sy))

        # Build Voronoi polygons clipped to state_bounds with slight organic edge bends
        base_rect = [(self.x0, self.y0), (self.x1, self.y0), (self.x1, self.y1), (self.x0, self.y1)]
        raw_polys: List[List[Tuple[float, float]]] = []
        for i, (si_x, si_y) in enumerate(seeds):
            poly = list(base_rect)
            for j, (sj_x, sj_y) in enumerate(seeds):
                if i == j:
                    continue
                mx, my = (si_x + sj_x) * 0.5, (si_y + sj_y) * 0.5
                nx, ny = si_x - sj_x, si_y - sj_y
                poly = _clip_polygon_halfplane(poly, mx, my, nx, ny)
                if len(poly) < 3:
                    break
            raw_polys.append(poly)

        # Subdivide interior county borders symmetrically so neighboring counties share organic jagged borders
        def _organic_poly(poly: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
            if len(poly) < 3:
                return poly
            out: List[Tuple[float, float]] = []
            tol = max(10.0, self.W * 0.0005)
            n = len(poly)
            for idx in range(n):
                a = poly[idx]
                b = poly[(idx + 1) % n]
                out.append(a)
                on_border = (
                    (abs(a[0] - self.x0) < tol and abs(b[0] - self.x0) < tol)
                    or (abs(a[0] - self.x1) < tol and abs(b[0] - self.x1) < tol)
                    or (abs(a[1] - self.y0) < tol and abs(b[1] - self.y0) < tol)
                    or (abs(a[1] - self.y1) < tol and abs(b[1] - self.y1) < tol)
                )
                elen = math.hypot(b[0] - a[0], b[1] - a[1])
                if on_border or elen < self.W * 0.03:
                    continue
                # Symmetric canonical ordering so both counties sharing edge (a,b) produce identical vertices
                ka = (round(a[0] / 50.0), round(a[1] / 50.0))
                kb = (round(b[0] / 50.0), round(b[1] / 50.0))
                flipped = kb < ka
                p_start, p_end = (b, a) if flipped else (a, b)
                key = (kb, ka) if flipped else (ka, kb)
                erng = random.Random(mix(self.seed, key[0][0], key[0][1], key[1][0], key[1][1], 8191))
                dx, dy = p_end[0] - p_start[0], p_end[1] - p_start[1]
                nx, ny = -dy / elen, dx / elen
                amp = min(elen * 0.085, self.W * 0.022)
                mids = []
                for frac in (0.28, 0.52, 0.76):
                    off = erng.uniform(-amp, amp)
                    mx = max(self.x0, min(self.x1, p_start[0] + dx * frac + nx * off))
                    my = max(self.y0, min(self.y1, p_start[1] + dy * frac + ny * off))
                    mids.append((mx, my))
                if flipped:
                    mids.reverse()
                out.extend(mids)
            return out

        prefixes, suffixes = COUNTY_NAME_PARTS.get(self.genre, COUNTY_NAME_PARTS["Contagion"])
        used_county_names: Set[str] = set()

        def _make_county_name(idx_i: int) -> str:
            fantasy_titles = ("Shire", "Barony", "March", "Duchy", "Vale")
            for _ in range(120):
                p = rng.choice(prefixes)
                s = rng.choice(suffixes)
                if p.lower() == s.lower():
                    continue
                if self.genre == "Sci-Fi":
                    cand = f"Sector {p} {s}" if rng.random() < 0.45 else f"Sector {p}"
                elif self.genre == "Fantasy":
                    cand = f"{p}{s} {fantasy_titles[idx_i % len(fantasy_titles)]}"
                else:
                    cand = f"{p}{s} County"
                if cand not in used_county_names:
                    used_county_names.add(cand)
                    return cand
            return f"Region {idx_i + 1} County"

        # Assign styles guaranteeing every organic style appears across the state
        style_bag: List[str] = []
        while len(style_bag) < len(seeds):
            batch = list(COUNTY_STYLES)
            rng.shuffle(batch)
            style_bag.extend(batch)

        for i, poly in enumerate(raw_polys):
            if len(poly) < 3:
                continue
            org_poly = _organic_poly(poly)
            xs = [p[0] for p in org_poly]
            ys = [p[1] for p in org_poly]
            cx = sum(xs) / len(xs)
            cy = sum(ys) / len(ys)

            cname = _make_county_name(i)

            # Slight biome nudge while preserving broad organic style variety
            style = style_bag[i]
            biome = self.biome_at(cx, cy)
            if biome in ("Rock",) and rng.random() < 0.45:
                style = "timber"
            elif biome == "Scrub" and rng.random() < 0.4:
                style = "rural"

            color = COUNTY_PALETTE[(i + (i // ncols) * 2) % len(COUNTY_PALETTE)]
            self.counties.append(
                County(
                    uid=i,
                    name=cname,
                    style=style,
                    color=color,
                    x=cx,
                    y=cy,
                    polygon=org_poly,
                    bbox=(min(xs), min(ys), max(xs), max(ys)),
                )
            )

    def county_at(self, x: float, y: float) -> Optional[County]:
        if not self.counties:
            return None
        for c in self.counties:
            bx0, by0, bx1, by1 = c.bbox
            if bx0 <= x <= bx1 and by0 <= y <= by1 and _point_in_poly(x, y, c.polygon):
                return c
        return min(self.counties, key=lambda c: (c.x - x) ** 2 + (c.y - y) ** 2)

    def _build_state_settlements(self) -> None:
        """Populate each County with cities, towns, villages, and farms scaled to real-world miles."""
        rng = random.Random(mix(self.seed, 4040, int(self.width_mi), self.density))
        everyone: List[Settlement] = list(self.custom_settlements)

        # Scale settlement footprints realistically: cities 6-14 mi across, towns 1.5-3.8 mi, villages 0.4-0.9 mi
        # (Gracefully clamped if user passes tiny custom state_bounds)
        scale_cap = min(1.0, self.W / (100.0 * MILE_FT))

        def _pick_point_in_county(c: County, tries: int = 35) -> Optional[Tuple[float, float]]:
            bx0, by0, bx1, by1 = c.bbox
            pad_x = (bx1 - bx0) * 0.10
            pad_y = (by1 - by0) * 0.10
            for _ in range(tries):
                px = rng.uniform(bx0 + pad_x, bx1 - pad_x)
                py = rng.uniform(by0 + pad_y, by1 - pad_y)
                if not self.inside(px, py) or self.is_water(px, py):
                    continue
                if _point_in_poly(px, py, c.polygon):
                    return (px, py)
            if not self.is_water(c.x, c.y):
                return (c.x, c.y)
            return None

        def _try_add(c: County, kind: str, r_min_mi: float, r_max_mi: float, near_center: bool = False) -> bool:
            radius = rng.uniform(r_min_mi, r_max_mi) * MILE_FT * max(0.08, scale_cap)
            min_gap = max(600.0, 0.8 * MILE_FT * scale_cap)
            for attempt in range(28):
                if near_center and attempt == 0 and not self.is_water(c.x, c.y):
                    pt = (c.x + rng.uniform(-0.12, 0.12) * (c.bbox[2] - c.bbox[0]),
                          c.y + rng.uniform(-0.12, 0.12) * (c.bbox[3] - c.bbox[1]))
                    if not (self.inside(pt[0], pt[1]) and not self.is_water(pt[0], pt[1]) and _point_in_poly(pt[0], pt[1], c.polygon)):
                        pt = _pick_point_in_county(c)
                else:
                    pt = _pick_point_in_county(c)
                if pt is None:
                    return False
                sx, sy = pt
                if any(math.hypot(sx - o.x, sy - o.y) < (radius + o.radius + min_gap) for o in everyone):
                    continue
                uid = mix(self.seed, c.uid, len(everyone), RANK[kind]) & 0x7FFFFFFF
                everyone.append(
                    Settlement(
                        uid=uid,
                        name=self._name_for(rng, kind),
                        kind=kind,
                        x=sx,
                        y=sy,
                        radius=radius,
                        county_id=c.uid,
                        county_name=c.name,
                        style=c.style,
                    )
                )
                return True
            return False

        # Populate each county with Playable VTT multi-mile settlements:
        # Cities ~3.0-5.8 mi across, Towns ~0.8-1.8 mi across, Villages ~0.3-0.5 mi, Farms ~0.1 mi
        for c in self.counties:
            if c.style == "metro":
                _try_add(c, "city", 2.0, 2.9, near_center=True)       # 4.0 - 5.8 miles diameter
            elif c.style in ("ring", "industrial", "suburban"):
                if rng.random() < 0.72:
                    _try_add(c, "city", 1.5, 2.4, near_center=True)   # 3.0 - 4.8 miles diameter
                else:
                    _try_add(c, "town", 0.60, 0.90, near_center=True)
            else:  # rural / timber
                if rng.random() < 0.25:
                    _try_add(c, "city", 1.4, 2.0, near_center=True)
                else:
                    _try_add(c, "town", 0.50, 0.85, near_center=True)

            # 2. Secondary Towns (0.8 - 1.8 miles across)
            n_towns = {0: 1, 1: 2, 2: 3}[self.density]
            if c.style in ("rural", "timber"):
                n_towns = max(1, n_towns - 1)
            for _ in range(n_towns):
                _try_add(c, "town", 0.40, 0.90)

            # 3. Villages (0.3 - 0.5 miles across)
            n_villages = {0: 1, 1: 2, 2: 4}[self.density]
            if c.style in ("rural", "timber", "ring"):
                n_villages += 1
            for _ in range(n_villages):
                _try_add(c, "village", 0.15, 0.26)

            # 4. Farms / Homesteads (~0.1 mi)
            n_farms = {0: 1, 1: 2, 2: 4}[self.density] + (2 if c.style == "rural" else 0)
            for _ in range(n_farms):
                _try_add(c, "farm", 0.04, 0.06)

        self.cities = [s for s in everyone if s.kind == "city"]
        self.towns = [s for s in everyone if s.kind == "town"]
        self.villages = [s for s in everyone if s.kind == "village"]
        self.farms = [s for s in everyone if s.kind == "farm"]

        if not self.cities and not self.towns:
            c0 = self.counties[0] if self.counties else None
            self.towns.append(
                Settlement(
                    uid=mix(self.seed, 0, 0, RANK["town"]) & 0x7FFFFFFF,
                    name=self._name_for(rng, "town"),
                    kind="town",
                    x=0.0,
                    y=0.0,
                    radius=1.2 * MILE_FT * max(0.1, scale_cap),
                    county_id=c0.uid if c0 else -1,
                    county_name=c0.name if c0 else "",
                    style=c0.style if c0 else "suburban",
                )
            )

        self._build_state_highways()

    def _make_curved_road(
        self,
        a: Tuple[float, float],
        b: Tuple[float, float],
        width: float,
        style: str,
        curve_amp: Optional[float] = None,
    ) -> dict:
        x1, y1 = a
        x2, y2 = b
        dx, dy = x2 - x1, y2 - y1
        dist = math.hypot(dx, dy)
        if dist < 1e-5:
            return {"pts": [a, b], "width": width, "style": style}
        if curve_amp is None:
            curve_amp = min(dist * 0.14, self.W * 0.025)
        nx, ny = -dy / dist, dx / dist
        freq = 12.0 / max(12000.0, self.W)
        off1 = math.sin((x1 * 0.7 + y1 * 1.3 + self.seed) * freq) * min(curve_amp, dist * 0.14)
        off2 = math.cos((x2 * 1.1 - y2 * 0.8 + self.seed * 2) * freq) * min(curve_amp * 0.85, dist * 0.12)
        p1 = (x1 + dx * 0.33 + nx * off1, y1 + dy * 0.33 + ny * off1)
        p2 = (x1 + dx * 0.67 + nx * off2, y1 + dy * 0.67 + ny * off2)
        smooth_pts = chaikin([a, p1, p2, b], iterations=2)
        return {
            "pts": smooth_pts,
            "width": width,
            "style": style,
        }

    def _build_state_highways(self) -> None:
        self.highways = []
        main_style = GENRE_DATA[self.genre]["road_style"]
        sec_style = GENRE_DATA[self.genre]["secondary_style"]
        hubs = self.cities + self.towns
        loop_max = self.W * 0.28
        vil_snap = self.W * 0.22
        farm_snap = self.W * 0.12

        if len(hubs) >= 2:
            connected = {hubs[0].uid}
            remaining = list(hubs[1:])
            hub_by_id = {h.uid: h for h in hubs}

            while remaining:
                best = None
                best_d = float("inf")
                for u_id in connected:
                    u = hub_by_id[u_id]
                    for v in remaining:
                        d = math.hypot(v.x - u.x, v.y - u.y)
                        if d < best_d:
                            best_d = d
                            best = (u, v)
                if best is None:
                    break
                u, v = best
                connected.add(v.uid)
                remaining.remove(v)
                width = 40.0 if ("city" in (u.kind, v.kind)) else 28.0
                self.highways.append(self._make_curved_road((u.x, u.y), (v.x, v.y), width, main_style))

            extra_per_hub = {0: 1, 1: 2, 2: 2}[self.density]
            for i, a in enumerate(hubs):
                nearest = sorted(
                    (h for j, h in enumerate(hubs) if j != i),
                    key=lambda h: math.hypot(h.x - a.x, h.y - a.y),
                )[:extra_per_hub]
                for b in nearest:
                    if i < hubs.index(b) and math.hypot(b.x - a.x, b.y - a.y) < loop_max:
                        width = 32.0 if ("city" in (a.kind, b.kind)) else 24.0
                        self.highways.append(self._make_curved_road((a.x, a.y), (b.x, b.y), width, main_style))

        for s in self.villages:
            snap_x, snap_y = self.snap_to_nearest_road(s.x, s.y, max_snap=vil_snap)
            if (snap_x, snap_y) != (s.x, s.y):
                self.highways.append(self._make_curved_road((s.x, s.y), (snap_x, snap_y), 18.0, sec_style))

        if self.density >= 1:
            for f in self.farms:
                snap_x, snap_y = self.snap_to_nearest_road(f.x, f.y, max_snap=farm_snap)
                if (snap_x, snap_y) != (f.x, f.y):
                    self.highways.append(self._make_curved_road((f.x, f.y), (snap_x, snap_y), 12.0, "Dirt"))

    def _build_rivers(self) -> None:
        self.rivers = []
        rng = random.Random(mix(self.seed, 777, 1))
        river_count = {0: 2, 1: 3, 2: 4}[self.density]
        step_len = self.W / 32.0
        for idx in range(river_count):
            px = rng.uniform(self.x0 * 0.72, self.x1 * 0.72)
            py = rng.uniform(self.y0 * 0.72, self.y1 * 0.72)
            pts: List[Tuple[float, float]] = [(px, py)]
            angle = rng.uniform(0.0, math.tau)
            for _ in range(28):
                e_c = self.elevation(px, py)
                best_ang = angle
                best_e = e_c
                for cand in (angle - 0.35, angle, angle + 0.35):
                    tx = px + math.cos(cand) * step_len
                    ty = py + math.sin(cand) * step_len
                    te = self.elevation(tx, ty)
                    if te < best_e:
                        best_e = te
                        best_ang = cand
                angle = best_ang + rng.uniform(-0.14, 0.14)
                px += math.cos(angle) * step_len
                py += math.sin(angle) * step_len
                pts.append((px, py))
                if not self.inside(px, py):
                    break
            if len(pts) >= 2:
                smooth_river = chaikin(pts, iterations=2)
                xs = [p[0] for p in smooth_river]
                ys = [p[1] for p in smooth_river]
                self.rivers.append(
                    {
                        "id": idx,
                        "pts": smooth_river,
                        "width": 120.0 + idx * 45.0,
                        "bbox": (min(xs), min(ys), max(xs), max(ys)),
                    }
                )

    def all_settlements(self) -> List[Settlement]:
        return self.cities + self.towns + self.villages + self.farms

    def settlements_in_rect(
        self, x0: float, y0: float, x1: float, y1: float
    ) -> List[Settlement]:
        return [
            s
            for s in self.all_settlements()
            if overlaps(s.bbox(), x0, y0, x1, y1)
        ]

    def to_dict(self) -> dict:
        return {
            "seed": self.seed,
            "layout": self.layout,
            "genre": self.genre,
            "density": self.density,
            "width_mi": self.width_mi,
            "height_mi": self.height_mi,
            "zombies": dict(self.zombies),
            "include_buildings": self.include_buildings,
            "state_bounds": list(self.state_bounds) if self.state_bounds else None,
            "done": sorted([list(k) for k in self.done]),
            "starting_town_name": self.starting_town_name,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "WorldGen":
        bounds = d.get("state_bounds")
        kwargs = {
            "seed": int(d.get("seed", 1337)),
            "layout": d.get("layout", "washington"),
            "genre": d.get("genre", "Contagion"),
            "density": int(d.get("density", 1)),
            "width_mi": float(d.get("width_mi", 120.0)),
            "height_mi": float(d.get("height_mi", 80.0)),
            "include_buildings": bool(d.get("include_buildings", True)),
        }
        if isinstance(d.get("zombies"), dict):
            kwargs["zombies"] = dict(d["zombies"])
        if isinstance(bounds, (list, tuple)) and len(bounds) == 4:
            kwargs["state_bounds"] = tuple(float(v) for v in bounds)
        w = cls(**kwargs)
        w.done = {tuple(k) for k in d.get("done", []) if isinstance(k, (list, tuple)) and len(k) == 2}
        if d.get("starting_town_name"):
            w.starting_town_name = str(d["starting_town_name"])
        return w

    def settlements_near(self, x: float, y: float, max_dist: float) -> List[Settlement]:
        return [s for s in self.all_settlements() if math.hypot(s.x - x, s.y - y) <= max_dist]

    def _ensure_snap_road_cache(self) -> list:
        cache = getattr(self, "_snap_road_cache", None)
        n_hw = len(self.highways)
        if cache is None or len(cache) > n_hw:
            cache = []
            self._snap_road_cache = cache
        # Incrementally index only newly-appended highways (O(1) amortized during _build_state_highways!)
        while len(cache) < n_hw:
            road = self.highways[len(cache)]
            pts = road.get("pts", [])
            if len(pts) >= 2:
                xs = [pt[0] for pt in pts]
                ys = [pt[1] for pt in pts]
                cache.append((min(xs), min(ys), max(xs), max(ys), pts))
            else:
                cache.append((1e18, 1e18, -1e18, -1e18, []))
        return cache

    def snap_to_nearest_road(self, x: float, y: float, max_snap: float = 1200.0) -> Tuple[float, float]:
        entries = self._ensure_snap_road_cache()
        if _cy_snap_to_nearest_road_fast is not None:
            return _cy_snap_to_nearest_road_fast(x, y, max_snap, entries)
        best_pt = (x, y)
        best_dist = max_snap
        best_d2 = max_snap * max_snap
        for rx0, ry0, rx1, ry1, pts in entries:
            if x < rx0 - best_dist or x > rx1 + best_dist or y < ry0 - best_dist or y > ry1 + best_dist:
                continue
            for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
                dx, dy = x2 - x1, y2 - y1
                len_sq = dx * dx + dy * dy
                if len_sq <= 1e-9:
                    continue
                t = ((x - x1) * dx + (y - y1) * dy) / len_sq
                if t < 0.0:
                    t = 0.0
                elif t > 1.0:
                    t = 1.0
                px, py = x1 + t * dx, y1 + t * dy
                ex, ey = x - px, y - py
                d2 = ex * ex + ey * ey
                if d2 < best_d2:
                    best_d2 = d2
                    best_dist = math.sqrt(d2)
                    best_pt = (px, py)
        return best_pt

    def generate_single_town(
        self,
        x: float,
        y: float,
        name: Optional[str] = None,
        kind: str = "town",
        radius: float = 1600.0,
        snap_to_road: bool = True,
        include_buildings: bool = True,
    ) -> Settlement:
        tx, ty = self.snap_to_nearest_road(x, y) if snap_to_road else (x, y)
        rng = random.Random(mix(self.seed, int(tx), int(ty), 888))
        uid = mix(self.seed, int(tx), int(ty), len(self.custom_settlements) + 99) & 0x7FFFFFFF
        town = Settlement(
            uid=uid,
            name=name or self._name_for(rng, kind),
            kind=kind if kind in ("city", "town", "village") else "town",
            x=tx,
            y=ty,
            radius=radius,
        )
        self.custom_settlements.append(town)
        if town.kind == "city":
            self.cities.append(town)
        elif town.kind == "village":
            self.villages.append(town)
        else:
            self.towns.append(town)

        hubs = [h for h in (self.cities + self.towns) if h.uid != town.uid]
        if hubs:
            nearest = min(hubs, key=lambda h: math.hypot(h.x - town.x, h.y - town.y))
            self.highways.append(
                self._make_curved_road(
                    (town.x, town.y),
                    (nearest.x, nearest.y),
                    26.0,
                    GENRE_DATA[self.genre]["road_style"],
                )
            )
            self._highway_bboxes = None
        if include_buildings:
            self.include_buildings = True
        return town

    def roads_in_rect(self, x0: float, y0: float, x1: float, y1: float) -> List[dict]:
        hb = self._highway_bboxes
        if hb is None or len(hb) != len(self.highways):
            hb = []
            for road in self.highways:
                pts = road.get("pts", [])
                if not pts:
                    continue
                xs = [pt[0] for pt in pts]
                ys = [pt[1] for pt in pts]
                hb.append((min(xs), min(ys), max(xs), max(ys), road))
            self._highway_bboxes = hb
        out: List[dict] = []
        for rx0, ry0, rx1, ry1, road in hb:
            if rx1 < x0 or rx0 > x1 or ry1 < y0 or ry0 > y1:
                continue
            pts = road.get("pts", [])
            for (ax, ay), (bx, by) in zip(pts, pts[1:]):
                if (
                    (ax if ax > bx else bx) >= x0
                    and (ax if ax < bx else bx) <= x1
                    and (ay if ay > by else by) >= y0
                    and (ay if ay < by else by) <= y1
                ):
                    out.append(road)
                    break
        return out

    def _collect_road_segments(
        self,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        town_streets: List[Tuple[Tuple[float, float], Tuple[float, float], float]],
    ) -> List[Tuple[float, float, float, float, float]]:
        segs: List[Tuple[float, float, float, float, float]] = [
            (a[0], a[1], b[0], b[1], w) for a, b, w in town_streets
        ]
        for road in self.roads_in_rect(x0 - 240.0, y0 - 240.0, x1 + 240.0, y1 + 240.0):
            w = float(road.get("width", 26.0))
            pts = road.get("pts", [])
            for (ax, ay), (bx, by) in zip(pts, pts[1:]):
                segs.append((ax, ay, bx, by, w))
        return segs

    def _is_clear_of_roads(
        self,
        cx: float,
        cy: float,
        w: float,
        h: float,
        road_segments: Iterable[Tuple[float, float, float, float, float]],
        setback: float = 10.0,
    ) -> bool:
        footprint_radius = 0.5 * math.hypot(w, h)
        for ax, ay, bx, by, r_width in road_segments:
            min_dist = (r_width * 0.5) + setback + footprint_radius * 0.65
            if _dist_point_to_segment(cx, cy, ax, ay, bx, by) < min_dist:
                return False
        return True

    # ------------------------------------------------------------------ realistic settlement planner
    @staticmethod
    def _snap5(v: float) -> float:
        return round(v / 5.0) * 5.0

    @staticmethod
    def _rect_overlaps(
        a: Tuple[float, float, float, float],
        b: Tuple[float, float, float, float],
        pad: float = 0.0,
    ) -> bool:
        return not (
            a[2] + pad <= b[0]
            or a[0] >= b[2] + pad
            or a[3] + pad <= b[1]
            or a[1] >= b[3] + pad
        )

    def _rect_clear_of_segments(
        self,
        rx0: float,
        ry0: float,
        rx1: float,
        ry1: float,
        segments: Iterable[Tuple[float, float, float, float, float]],
        pad: float = 3.0,
    ) -> bool:
        cx = (rx0 + rx1) * 0.5
        cy = (ry0 + ry1) * 0.5
        corners = ((rx0, ry0), (rx1, ry0), (rx1, ry1), (rx0, ry1), (cx, cy))
        for ax, ay, bx, by, rw in segments:
            half_w = rw * 0.5 + pad
            # Fast AABB pre-check
            if max(ax, bx) + half_w < rx0 or min(ax, bx) - half_w > rx1:
                continue
            if max(ay, by) + half_w < ry0 or min(ay, by) - half_w > ry1:
                continue
            # Exact check for axis-aligned streets
            if abs(ax - bx) < 1e-4:
                if rx0 < ax + half_w and rx1 > ax - half_w and ry0 < max(ay, by) + pad and ry1 > min(ay, by) - pad:
                    return False
                continue
            if abs(ay - by) < 1e-4:
                if ry0 < ay + half_w and ry1 > ay - half_w and rx0 < max(ax, bx) + pad and rx1 > min(ax, bx) - pad:
                    return False
                continue
            # General diagonal / curved road check
            for px, py in corners:
                if _dist_point_to_segment(px, py, ax, ay, bx, by) < half_w:
                    return False
        return True

    def _pick_enemy(self, rng: random.Random) -> str:
        table = GENRE_DATA[self.genre].get("enemies", [("Walker", 1.0)])
        r, acc = rng.random(), 0.0
        for name, weight in table:
            acc += weight
            if r < acc:
                return name
        return table[-1][0]

    def _landmark_specs_for(self, settlement_kind: str) -> List[Tuple[str, str, str, float, float]]:
        """Return ordered list of (kind, label, zone, w_ft, h_ft) landmarks for the current genre."""
        if self.genre == "Contagion":
            if settlement_kind == "village":
                return [
                    ("gas_station", "Gas Station", "gas_station", 45.0, 30.0),
                    ("market", "Market", "commercial", 45.0, 35.0),
                    ("clinic", "Clinic", "medical", 40.0, 30.0),
                ]
            if settlement_kind == "town":
                return [
                    ("clinic", "Clinic", "medical", 50.0, 35.0),
                    ("police", "Police", "police", 50.0, 35.0),
                    ("fire_station", "Fire Stn", "commercial", 55.0, 40.0),
                    ("hardware", "Hardware", "hardware", 55.0, 35.0),
                    ("gas_station", "Gas Station", "gas_station", 45.0, 30.0),
                    ("market", "Market", "commercial", 55.0, 40.0),
                    ("pharmacy", "Pharmacy", "medical", 40.0, 30.0),
                    ("hardware", "Auto Repair", "hardware", 50.0, 35.0),
                    ("relay", "Data Center", "commercial", 50.0, 35.0),
                    ("depot", "Sorting Hub", "industrial", 55.0, 35.0),
                    ("hall", "Veterans Hall", "commercial", 50.0, 35.0),
                    ("warehouse", "Cold Storage", "industrial", 60.0, 40.0),
                    ("apartments", "Apartments", "residential", 60.0, 35.0),
                    ("cottage", "Ranger Outpost", "residential", 40.0, 30.0),
                ]
            return [
                ("clinic", "Hospital", "medical", 70.0, 45.0),
                ("police", "Police HQ", "police", 60.0, 40.0),
                ("fire_station", "Fire Stn", "commercial", 60.0, 40.0),
                ("relay", "Data Center", "commercial", 55.0, 35.0),
                ("market", "Mall", "commercial", 70.0, 45.0),
                ("hardware", "Auto Repair", "hardware", 55.0, 35.0),
                ("hardware", "Construction", "hardware", 60.0, 35.0),
                ("depot", "Sorting Hub", "industrial", 60.0, 35.0),
                ("warehouse", "Sanitation Bay", "industrial", 55.0, 35.0),
                ("warehouse", "Cold Storage", "industrial", 65.0, 40.0),
                ("hall", "Veterans Hall", "commercial", 55.0, 35.0),
                ("cottage", "Ranger Outpost", "residential", 45.0, 30.0),
                ("hardware", "Hardware", "hardware", 60.0, 40.0),
                ("gun_shop", "Gun Shop", "police", 45.0, 30.0),
                ("pharmacy", "Pharmacy", "medical", 45.0, 30.0),
                ("gas_station", "Gas Station", "gas_station", 45.0, 30.0),
                ("market", "Supermarket", "commercial", 65.0, 45.0),
                ("apartments", "Apartments", "residential", 65.0, 35.0),
                ("apartments", "Apartments", "residential", 65.0, 35.0),
            ]
        if self.genre == "Sci-Fi":
            if settlement_kind == "village":
                return [
                    ("medbay", "Medbay", "medical", 45.0, 30.0),
                    ("relay", "Relay", "commercial", 40.0, 30.0),
                    ("depot", "Depot", "industrial", 50.0, 35.0),
                ]
            base = [
                ("medbay", "Medbay", "medical", 55.0, 35.0),
                ("bunker", "Security", "police", 50.0, 35.0),
                ("relay", "Comms Hub", "commercial", 50.0, 35.0),
                ("depot", "Supply Depot", "hardware", 60.0, 40.0),
                ("hangar", "Landing Pad", "industrial", 65.0, 45.0),
            ]
            if settlement_kind == "city":
                base += [
                    ("medbay", "Bio Lab", "medical", 60.0, 40.0),
                    ("depot", "Fuel Depot", "gas_station", 55.0, 35.0),
                    ("hangar", "Hangar", "industrial", 70.0, 45.0),
                ]
            return base
        if self.genre == "Western":
            if settlement_kind == "village":
                return [
                    ("inn", "Saloon", "commercial", 45.0, 30.0),
                    ("shop", "General Store", "commercial", 40.0, 30.0),
                    ("barn", "Livery", "industrial", 50.0, 35.0),
                ]
            base = [
                ("inn", "Saloon", "commercial", 50.0, 35.0),
                ("shop", "General Store", "commercial", 45.0, 30.0),
                ("police", "Sheriff", "police", 35.0, 25.0),
                ("shop", "Bank", "commercial", 40.0, 30.0),
                ("clinic", "Doctor", "medical", 35.0, 25.0),
                ("barn", "Livery", "industrial", 55.0, 35.0),
                ("inn", "Hotel", "commercial", 55.0, 35.0),
            ]
            if settlement_kind == "city":
                base += [
                    ("warehouse", "Freight Depot", "industrial", 65.0, 40.0),
                    ("hardware", "Blacksmith", "hardware", 45.0, 30.0),
                    ("shop", "Gunsmith", "police", 40.0, 25.0),
                ]
            return base
        # Fantasy
        if settlement_kind == "village":
            return [
                ("tavern", "Tavern", "commercial", 45.0, 35.0),
                ("smith", "Smithy", "hardware", 35.0, 30.0),
                ("shrine", "Shrine", "medical", 35.0, 30.0),
            ]
        base = [
            ("tavern", "Tavern", "commercial", 55.0, 35.0),
            ("smith", "Blacksmith", "hardware", 40.0, 30.0),
            ("hall", "Guild Hall", "commercial", 60.0, 40.0),
            ("shrine", "Temple", "medical", 50.0, 35.0),
            ("shop", "Apothecary", "medical", 35.0, 30.0),
            ("granary", "Granary", "industrial", 50.0, 35.0),
        ]
        if settlement_kind == "city":
            base += [
                ("tavern", "Inn", "commercial", 55.0, 40.0),
                ("police", "Guardhouse", "police", 50.0, 35.0),
                ("hall", "Market Hall", "commercial", 65.0, 40.0),
                ("warehouse", "Storehouse", "industrial", 60.0, 40.0),
            ]
        return base

    def _bucket_plan_specs(self, raw_specs: List[dict]) -> dict:
        """Assign each spec to a single owner chunk and compute the settlement's overall bbox."""
        ch = float(self.CHUNK_FT)
        by_chunk: Dict[Tuple[int, int], List[dict]] = {}
        min_x = float("inf")
        min_y = float("inf")
        max_x = float("-inf")
        max_y = float("-inf")

        def _expand(px: float, py: float) -> None:
            nonlocal min_x, min_y, max_x, max_y
            if px < min_x:
                min_x = px
            if py < min_y:
                min_y = py
            if px > max_x:
                max_x = px
            if py > max_y:
                max_y = py

        for sp in raw_specs:
            t = sp["t"]
            if t in ("road", "fence", "terrain"):
                pts = sp["pts"]
                if not pts:
                    continue
                for px, py in pts:
                    _expand(px, py)
                ax = sum(p[0] for p in pts) / len(pts)
                ay = sum(p[1] for p in pts) / len(pts)
            elif t == "building":
                x, y, w, h = sp["x"], sp["y"], sp["w"], sp["h"]
                _expand(x, y)
                _expand(x + w, y + h)
                ax, ay = x + w * 0.5, y + h * 0.5
            else:
                ax, ay = sp["x"], sp["y"]
                _expand(ax, ay)
            key = (math.floor(ax / ch), math.floor(ay / ch))
            by_chunk.setdefault(key, []).append(sp)

        if not math.isfinite(min_x):
            bbox = (0.0, 0.0, 0.0, 0.0)
        else:
            bbox = (min_x - 40.0, min_y - 40.0, max_x + 40.0, max_y + 40.0)
        return {"bbox": bbox, "by_chunk": by_chunk}

    def _add_highway_connector(
        self,
        entry_pts: List[Tuple[float, float]],
        style: str,
        width: float,
        specs: List[dict],
        road_segs: List[Tuple[float, float, float, float, float]],
    ) -> None:
        """Connect the closest town road entry cleanly to the nearest regional highway."""
        best_pair = None
        best_dist = 1800.0
        for ex, ey in entry_pts:
            sx, sy = self.snap_to_nearest_road(ex, ey, max_snap=1800.0)
            d = math.hypot(sx - ex, sy - ey)
            if 22.0 < d < best_dist:
                best_dist = d
                best_pair = ((ex, ey), (sx, sy))
        if best_pair is None:
            return
        a, b = best_pair
        dx, dy = b[0] - a[0], b[1] - a[1]
        steps = max(1, int(math.ceil(best_dist / 180.0)))
        if steps == 1:
            pts = [a, b]
        else:
            nx, ny = -dy / best_dist, dx / best_dist
            mid = (a[0] + dx * 0.5 + nx * min(45.0, best_dist * 0.06), a[1] + dy * 0.5 + ny * min(45.0, best_dist * 0.06))
            pts = chaikin([a, mid, b], iterations=1)
        for p0, p1 in zip(pts, pts[1:]):
            specs.append({"t": "road", "pts": [p0, p1], "width": width, "style": style})
            road_segs.append((p0[0], p0[1], p1[0], p1[1], width))

    def _plan_farm(self, s: Settlement, rng: random.Random) -> dict:
        cx, cy = self._snap5(s.x), self._snap5(s.y)
        specs: List[dict] = []
        road_segs: List[Tuple[float, float, float, float, float]] = []
        placed_rects: List[Tuple[float, float, float, float]] = []

        # Farmland clearing behind homestead
        fx0, fy0, fx1, fy1 = cx - 120.0, cy - 95.0, cx + 120.0, cy + 95.0
        specs.append({
            "t": "terrain",
            "name": "Farmland",
            "pts": [(fx0, fy0), (fx1, fy0), (fx1, fy1), (fx0, fy1), (fx0, fy0)],
        })

        # Short dirt lane + highway connector
        lane_a = (cx - 80.0, cy + 45.0)
        lane_b = (cx + 80.0, cy + 45.0)
        specs.append({"t": "road", "pts": [lane_a, lane_b], "width": 12.0, "style": "Dirt"})
        road_segs.append((lane_a[0], lane_a[1], lane_b[0], lane_b[1], 12.0))
        self._add_highway_connector([lane_a, lane_b], "Dirt", 12.0, specs, road_segs)

        # Farmhouse + Barn
        house_kind = "hab" if self.genre == "Sci-Fi" else ("cottage" if self.genre == "Fantasy" else "house")
        barn_kind = "depot" if self.genre == "Sci-Fi" else ("granary" if self.genre == "Fantasy" else "barn")
        hx, hy, hw, hh = self._snap5(cx - 60.0), self._snap5(cy - 15.0), 35.0, 30.0
        bx, by, bw, bh = self._snap5(cx + 15.0), self._snap5(cy - 30.0), 50.0, 35.0
        specs.append({"t": "building", "kind": house_kind, "label": "", "zone": "residential", "x": hx, "y": hy, "w": hw, "h": hh})
        specs.append({"t": "building", "kind": barn_kind, "label": "Barn" if barn_kind == "barn" else "", "zone": "industrial", "x": bx, "y": by, "w": bw, "h": bh})
        placed_rects.extend([(hx, hy, hx + hw, hy + hh), (bx, by, bx + bw, by + bh)])

        # Pasture fence enclosure
        px0, py0, px1, py1 = cx - 95.0, cy - 85.0, cx + 95.0, cy - 45.0
        specs.append({
            "t": "fence",
            "style": "Wood",
            "pts": [(px0, py1), (px0, py0), (px1, py0), (px1, py1)],
        })

        # Vehicle / wagon in driveway
        if self.zombies.get("cars", True):
            vkind = "wagon" if self.genre in ("Fantasy", "Western") else rng.choice(("car", "wreck"))
            specs.append({"t": "prop", "kind": vkind, "x": cx - 25.0, "y": cy + 28.0, "rot": 0})

        # Perimeter shade trees
        for tx, ty in ((cx - 105.0, cy + 15.0), (cx + 100.0, cy + 15.0), (cx - 100.0, cy - 40.0), (cx + 95.0, cy - 60.0)):
            if not self.is_water(tx, ty):
                specs.append({"t": "prop", "kind": "tree", "x": tx, "y": ty, "rot": 0})

        return self._bucket_plan_specs(specs)

    def _plan_grid_town(self, s: Settlement, rng: random.Random) -> dict:
        """American small-town orthogonal block grid (Contagion & Sci-Fi)."""
        cx, cy = self._snap5(s.x), self._snap5(s.y)
        main_style = GENRE_DATA[self.genre]["road_style"]
        sec_style = GENRE_DATA[self.genre]["secondary_style"]

        # Grid dimensions tuned to Balanced VTT density (Village ~10-15, Town ~35-60, City ~80-140)
        if s.kind == "village":
            cols, rows = 2, 2
            bw_blk, bh_blk = 185.0, 155.0
            main_w, ave_w, side_w = 24.0, 20.0, 16.0
        elif s.kind == "town":
            cols = rng.choice((3, 4)) if self.density == 0 else (4 if self.density == 1 else rng.choice((4, 5)))
            rows = 3 if self.density == 0 else (4 if self.density >= 1 else 3)
            bw_blk, bh_blk = 205.0, 165.0
            main_w, ave_w, side_w = 28.0, 22.0, 16.0
        else:  # city
            cols = 5 if self.density == 0 else (6 if self.density == 1 else 6)
            rows = 5 if self.density == 0 else (5 if self.density == 1 else 6)
            bw_blk, bh_blk = 215.0, 175.0
            main_w, ave_w, side_w = 32.0, 26.0, 18.0

        # Street centerline coordinates
        total_w = cols * bw_blk
        total_h = rows * bh_blk
        x_origin = self._snap5(cx - total_w * 0.5)
        y_origin = self._snap5(cy - total_h * 0.5)
        xs = [self._snap5(x_origin + c * bw_blk) for c in range(cols + 1)]
        ys = [self._snap5(y_origin + r * bh_blk) for r in range(rows + 1)]

        main_row = rows // 2      # Horizontal Main Street index
        main_col = cols // 2      # Vertical Central Avenue index

        # Decide which blocks exist (skip water & trim a few outer corners for organic town silhouette)
        active_blocks: Set[Tuple[int, int]] = set()
        for c in range(cols):
            for r in range(rows):
                bcx = (xs[c] + xs[c + 1]) * 0.5
                bcy = (ys[r] + ys[r + 1]) * 0.5
                if self.is_water(bcx, bcy):
                    continue
                is_corner = (c in (0, cols - 1)) and (r in (0, rows - 1))
                if s.kind == "village" and is_corner and rng.random() < 0.35:
                    continue
                if s.kind in ("town", "city") and is_corner and rng.random() < 0.65:
                    continue
                active_blocks.add((c, r))

        # Ensure at least core blocks around downtown exist if terrain was wet
        if not active_blocks:
            active_blocks.add((min(cols - 1, main_col), min(rows - 1, main_row)))

        specs: List[dict] = []
        road_segs: List[Tuple[float, float, float, float, float]] = []
        placed_rects: List[Tuple[float, float, float, float]] = []

        # Collect regional highways near town so buildings never sit on them
        hw_segs: List[Tuple[float, float, float, float, float]] = []
        for road in self.roads_in_rect(xs[0] - 200.0, ys[0] - 200.0, xs[-1] + 200.0, ys[-1] + 200.0):
            rw = float(road.get("width", 26.0))
            pts = road.get("pts", [])
            for p0, p1 in zip(pts, pts[1:]):
                hw_segs.append((p0[0], p0[1], p1[0], p1[1], rw))

        # 1. Emit per-block street segments bordering any active block (no duplicates!)
        entry_pts: List[Tuple[float, float]] = []
        # Horizontal streets
        for r in range(rows + 1):
            is_main = (r == main_row)
            rw = main_w if is_main else (ave_w if abs(r - main_row) == 1 and s.kind == "city" else side_w)
            st = main_style if (is_main or s.kind in ("town", "city")) else sec_style
            for c in range(cols):
                touches = ((c, r) in active_blocks) or ((c, r - 1) in active_blocks)
                if not touches:
                    continue
                p0, p1 = (xs[c], ys[r]), (xs[c + 1], ys[r])
                specs.append({"t": "road", "pts": [p0, p1], "width": rw, "style": st})
                road_segs.append((p0[0], p0[1], p1[0], p1[1], rw))
                if is_main and (c == 0 or c == cols - 1):
                    entry_pts.append(p0 if c == 0 else p1)
        # Vertical streets
        for c in range(cols + 1):
            is_ave = (c == main_col)
            rw = ave_w if is_ave else side_w
            st = main_style if (is_ave or s.kind == "city" or (s.kind == "town" and 0 < c < cols)) else sec_style
            for r in range(rows):
                touches = ((c, r) in active_blocks) or ((c - 1, r) in active_blocks)
                if not touches:
                    continue
                p0, p1 = (xs[c], ys[r]), (xs[c], ys[r + 1])
                specs.append({"t": "road", "pts": [p0, p1], "width": rw, "style": st})
                road_segs.append((p0[0], p0[1], p1[0], p1[1], rw))
                if is_ave and (r == 0 or r == rows - 1):
                    entry_pts.append(p0 if r == 0 else p1)

        # Optional 1-2 short cul-de-sac / suburban spurs on town/city edges
        if s.kind in ("town", "city"):
            spur_candidates = [
                ((xs[0], ys[r]), (xs[0] - 110.0, ys[r])) for r in range(1, rows)
                if (0, r) in active_blocks or (0, r - 1) in active_blocks
            ] + [
                ((xs[-1], ys[r]), (xs[-1] + 110.0, ys[r])) for r in range(1, rows)
                if (cols - 1, r) in active_blocks or (cols - 1, r - 1) in active_blocks
            ]
            rng.shuffle(spur_candidates)
            for p0, p1 in spur_candidates[: (1 if s.kind == "town" else 2)]:
                if not self.is_water(p1[0], p1[1]):
                    specs.append({"t": "road", "pts": [p0, p1], "width": side_w - 2.0, "style": sec_style})
                    road_segs.append((p0[0], p0[1], p1[0], p1[1], side_w - 2.0))

        # Smoothly tie town Main Street / Avenue into the regional highway
        if not entry_pts:
            entry_pts = [(xs[0], ys[main_row]), (xs[-1], ys[main_row]), (xs[main_col], ys[0]), (xs[main_col], ys[-1])]
        self._add_highway_connector(entry_pts, main_style, main_w * 0.9, specs, road_segs)

        # Don't block buildings on regional highways inside the town grid (background highways clip at town edge)
        all_road_segs = road_segs

        # 2. Classify blocks into districts: park, downtown, industrial, residential
        park_block: Optional[Tuple[int, int]] = None
        if s.kind in ("town", "city"):
            park_cands = [
                (c, r) for (c, r) in active_blocks
                if abs(c - (main_col - 0.5)) <= 1.2 and abs(r - (main_row - 0.5)) <= 1.2
            ]
            if park_cands:
                park_block = rng.choice(sorted(park_cands))

        # Find highway side for industrial blocks
        hw_pt = self.snap_to_nearest_road(cx, cy, max_snap=2500.0)
        industrial_blocks: Set[Tuple[int, int]] = set()
        if s.kind in ("town", "city"):
            outer_blocks = [
                (c, r) for (c, r) in active_blocks
                if (c, r) != park_block and (c in (0, cols - 1) or r in (0, rows - 1))
            ]
            outer_blocks.sort(key=lambda cr: math.hypot((xs[cr[0]] + xs[cr[0] + 1]) * 0.5 - hw_pt[0],
                                                        (ys[cr[1]] + ys[cr[1] + 1]) * 0.5 - hw_pt[1]))
            want_ind = 1 if s.kind == "town" else 2
            for bkey in outer_blocks[:want_ind]:
                industrial_blocks.add(bkey)

        downtown_blocks: Set[Tuple[int, int]] = set()
        for (c, r) in active_blocks:
            if (c, r) == park_block or (c, r) in industrial_blocks:
                continue
            touches_main = (r == main_row or r == main_row - 1)
            near_center = abs((c + 0.5) - main_col) <= (1.0 if s.kind == "village" else (1.5 if s.kind == "town" else 2.0))
            if touches_main and near_center:
                downtown_blocks.add((c, r))
        if not downtown_blocks and active_blocks:
            # Fallback: pick closest non-park block to center
            cands = [b for b in active_blocks if b != park_block]
            if cands:
                downtown_blocks.add(min(cands, key=lambda cr: abs(cr[0] - main_col) + abs(cr[1] - main_row)))

        landmarks = list(self._landmark_specs_for(s.kind))
        rng.shuffle(landmarks)
        # Keep top priority landmarks (Clinic, Police, Gas Station, Hardware, Market) first
        landmark_idx = 0

        def _try_place_building(
            bx: float,
            by: float,
            bw: float,
            bh: float,
            kind: str,
            label: str,
            zone: str,
            pad: float = 4.0,
        ) -> bool:
            bx, by = self._snap5(bx), self._snap5(by)
            bw, bh = self._snap5(bw), self._snap5(bh)
            rect = (bx, by, bx + bw, by + bh)
            if self.is_water(bx + bw * 0.5, by + bh * 0.5):
                return False
            if not self._rect_clear_of_segments(rect[0], rect[1], rect[2], rect[3], all_road_segs, pad=3.5):
                return False
            if any(self._rect_overlaps(rect, o, pad=pad) for o in placed_rects):
                return False
            placed_rects.append(rect)
            specs.append({
                "t": "building",
                "kind": kind,
                "label": label,
                "zone": zone,
                "x": bx,
                "y": by,
                "w": bw,
                "h": bh,
            })
            return True

        # 3. Populate each block according to its district
        for (c, r) in sorted(active_blocks):
            bx0, bx1 = xs[c], xs[c + 1]
            by0, by1 = ys[r], ys[r + 1]
            top_w = main_w if r == main_row else (ave_w if abs(r - main_row) == 1 and s.kind == "city" else side_w)
            bot_w = main_w if (r + 1) == main_row else (ave_w if abs((r + 1) - main_row) == 1 and s.kind == "city" else side_w)
            left_w = ave_w if c == main_col else side_w
            right_w = ave_w if (c + 1) == main_col else side_w

            # Inner buildable rectangle inside street rights-of-way
            ix0 = bx0 + left_w * 0.5
            ix1 = bx1 - right_w * 0.5
            iy0 = by0 + top_w * 0.5
            iy1 = by1 - bot_w * 0.5

            if (c, r) == park_block:
                # Green Town Park with perimeter shade trees & hedge corners
                px0, py0, px1, py1 = ix0 + 8.0, iy0 + 8.0, ix1 - 8.0, iy1 - 8.0
                specs.append({
                    "t": "terrain",
                    "name": "Grass",
                    "pts": [(px0, py0), (px1, py0), (px1, py1), (px0, py1), (px0, py0)],
                })
                for tx in (px0 + 18.0, (px0 + px1) * 0.5, px1 - 18.0):
                    for ty in (py0 + 16.0, py1 - 16.0):
                        specs.append({"t": "prop", "kind": "tree", "x": tx + rng.uniform(-5, 5), "y": ty + rng.uniform(-5, 5), "rot": 0})
                if self.zombies.get("overgrowth", True):
                    specs.append({"t": "prop", "kind": "overgrowth", "x": (px0 + px1) * 0.5, "y": (py0 + py1) * 0.5, "rot": rng.choice((0, 90))})
                continue

            if not self.include_buildings:
                continue

            if (c, r) in industrial_blocks:
                # 2 large warehouses / depots with crates & lot space
                ind_kind = "depot" if self.genre == "Sci-Fi" else "warehouse"
                mid_x = (ix0 + ix1) * 0.5
                for lx0, lx1 in ((ix0 + 10.0, mid_x - 8.0), (mid_x + 8.0, ix1 - 10.0)):
                    w_b = min(75.0, max(40.0, self._snap5(lx1 - lx0 - 8.0)))
                    h_b = min(55.0, max(35.0, self._snap5((iy1 - iy0) * 0.52)))
                    by_b = iy0 + 12.0 if rng.random() < 0.5 else iy1 - h_b - 12.0
                    if _try_place_building(lx0 + 4.0, by_b, w_b, h_b, ind_kind, "Warehouse" if ind_kind == "warehouse" else "Depot", "industrial", pad=6.0):
                        # Add crates / truck in loading yard
                        yard_y = by_b + h_b + 14.0 if by_b < (iy0 + iy1) * 0.5 else by_b - 16.0
                        specs.append({"t": "prop", "kind": "crate", "x": lx0 + 14.0, "y": yard_y, "rot": 0})
                        if self.zombies.get("cars", True):
                            specs.append({"t": "prop", "kind": rng.choice(("car", "wreck")), "x": lx0 + w_b - 14.0, "y": yard_y, "rot": 0})
                continue

            if (c, r) in downtown_blocks:
                # Tight commercial / civic buildings fronting North & South sides of the block (near Main St)
                setback = 8.0
                for side_idx, is_top in enumerate((True, False)):
                    cur_x = ix0 + 8.0
                    while cur_x < ix1 - 32.0:
                        if landmark_idx < len(landmarks):
                            kind, label, zone, w_b, h_b = landmarks[landmark_idx]
                            if cur_x + w_b <= ix1 - 6.0:
                                landmark_idx += 1
                            else:
                                # Doesn't fit remaining frontage; place smaller shop/office
                                kind = "hab" if self.genre == "Sci-Fi" else rng.choice(("shop", "duplex", "market"))
                                label = "Shop" if kind == "shop" else ""
                                zone = "commercial"
                                w_b = min(40.0, self._snap5(ix1 - 8.0 - cur_x))
                                h_b = 30.0
                        else:
                            if self.genre == "Sci-Fi":
                                kind, label, zone = rng.choice((("hab", "", "residential"), ("relay", "Relay", "commercial"), ("depot", "Depot", "commercial")))
                            else:
                                kind, label, zone = rng.choice((
                                    ("shop", "Shop", "commercial"),
                                    ("market", "Market", "commercial"),
                                    ("apartments", "Apts", "residential"),
                                    ("duplex", "", "residential"),
                                ))
                            w_b = self._snap5(rng.uniform(35.0, 50.0))
                            h_b = self._snap5(rng.uniform(28.0, 38.0))
                            if cur_x + w_b > ix1 - 6.0:
                                break
                        by_b = (iy0 + setback) if is_top else (iy1 - setback - h_b)
                        placed = _try_place_building(cur_x, by_b, w_b, h_b, kind, label, zone, pad=5.0)
                        cur_x += (w_b + rng.choice((8.0, 10.0, 12.0))) if placed else 20.0
                continue

            # Residential block: evenly spaced houses along North & South frontages with yards & fences
            setback = 12.0
            res_kind = "hab" if self.genre == "Sci-Fi" else "house"
            for is_top in (True, False):
                cur_x = ix0 + 10.0
                row_houses = []
                while cur_x < ix1 - 30.0:
                    w_b = self._snap5(rng.uniform(25.0, 35.0))
                    h_b = self._snap5(rng.uniform(22.0, 30.0))
                    if cur_x + w_b > ix1 - 8.0:
                        break
                    # Leave an occasional vacant/yard lot (10% chance) so neighborhoods breathe naturally
                    if rng.random() < 0.10:
                        if not self.is_water(cur_x + w_b * 0.5, (iy0 + iy1) * 0.5):
                            specs.append({"t": "prop", "kind": "tree", "x": cur_x + w_b * 0.5, "y": (iy0 + 22.0) if is_top else (iy1 - 22.0), "rot": 0})
                        cur_x += w_b + 14.0
                        continue
                    kind_b = rng.choice((res_kind, res_kind, "duplex")) if self.genre == "Contagion" else res_kind
                    by_b = (iy0 + setback) if is_top else (iy1 - setback - h_b)
                    if _try_place_building(cur_x, by_b, w_b, h_b, kind_b, "", "residential", pad=6.0):
                        row_houses.append((cur_x, by_b, w_b, h_b))
                    cur_x += w_b + rng.choice((12.0, 15.0, 18.0))

                # Backyard dividing fences & occasional shade trees between residential rows
                mid_y = (iy0 + iy1) * 0.5
                if is_top and len(row_houses) >= 2 and rng.random() < 0.65:
                    f_x0 = row_houses[0][0]
                    f_x1 = row_houses[-1][0] + row_houses[-1][2]
                    specs.append({"t": "fence", "style": "Wood", "pts": [(f_x0, mid_y), (f_x1, mid_y)]})
                for hx, hy, hw, hh in row_houses:
                    if rng.random() < 0.35:
                        ty = (hy + hh + 10.0) if is_top else (hy - 10.0)
                        if abs(ty - mid_y) > 4.0:
                            specs.append({"t": "prop", "kind": "tree", "x": hx + hw * 0.5 + rng.uniform(-6, 6), "y": ty, "rot": 0})

        # 4. Street-level clutter & enemies (honoring GenerateDialog toggles)
        self._decorate_town_streets(s, rng, road_segs, placed_rects, specs)
        return self._bucket_plan_specs(specs)

    def _plan_frontier_town(self, s: Settlement, rng: random.Random) -> dict:
        """Western frontier layout: wide Dirt Main Street with boardwalk storefronts + loose back lanes."""
        cx, cy = self._snap5(s.x), self._snap5(s.y)
        specs: List[dict] = []
        road_segs: List[Tuple[float, float, float, float, float]] = []
        placed_rects: List[Tuple[float, float, float, float]] = []

        if s.kind == "village":
            half_len, back_rows, cross_n = 210.0, 0, 1
        elif s.kind == "town":
            half_len, back_rows, cross_n = 390.0, 1, 3
        else:
            half_len, back_rows, cross_n = 580.0, 2, 4

        main_w, side_w = 30.0, 16.0
        # Split Main Street into clean ~180 ft segments
        seg_xs = [self._snap5(cx - half_len + i * (2.0 * half_len / max(2, cross_n + 1))) for i in range(max(2, cross_n + 1) + 1)]
        for x0, x1 in zip(seg_xs, seg_xs[1:]):
            specs.append({"t": "road", "pts": [(x0, cy), (x1, cy)], "width": main_w, "style": "Dirt"})
            road_segs.append((x0, cy, x1, cy, main_w))

        # Back streets parallel to Main Street
        row_step = 155.0
        row_ys = [cy]
        for k in range(1, back_rows + 1):
            for sign in (-1.0, 1.0):
                ry = self._snap5(cy + sign * k * row_step)
                row_ys.append(ry)
                for x0, x1 in zip(seg_xs[1:-1], seg_xs[2:]):
                    if x1 <= seg_xs[-1] and not self.is_water((x0 + x1) * 0.5, ry):
                        specs.append({"t": "road", "pts": [(x0, ry), (x1, ry)], "width": side_w, "style": "Dirt"})
                        road_segs.append((x0, ry, x1, ry, side_w))

        # Cross lanes connecting Main St to back streets
        row_ys_sorted = sorted(row_ys)
        for mx in seg_xs[1:-1]:
            for y0, y1 in zip(row_ys_sorted, row_ys_sorted[1:]):
                specs.append({"t": "road", "pts": [(mx, y0), (mx, y1)], "width": side_w, "style": "Dirt"})
                road_segs.append((mx, y0, mx, y1, side_w))

        self._add_highway_connector([(seg_xs[0], cy), (seg_xs[-1], cy)], "Dirt", main_w * 0.85, specs, road_segs)

        landmarks = list(self._landmark_specs_for(s.kind))
        lm_idx = 0

        def _try_place(bx, by, bw, bh, kind, label, zone, pad=4.0):
            bx, by, bw, bh = self._snap5(bx), self._snap5(by), self._snap5(bw), self._snap5(bh)
            rect = (bx, by, bx + bw, by + bh)
            if self.is_water(bx + bw * 0.5, by + bh * 0.5):
                return False
            if not self._rect_clear_of_segments(rect[0], rect[1], rect[2], rect[3], road_segs, pad=3.0):
                return False
            if any(self._rect_overlaps(rect, o, pad=pad) for o in placed_rects):
                return False
            placed_rects.append(rect)
            specs.append({"t": "building", "kind": kind, "label": label, "zone": zone, "x": bx, "y": by, "w": bw, "h": bh})
            return True

        # Tightly packed boardwalk storefronts along both sides of Main Street
        for sign in (-1.0, 1.0):
            cur_x = seg_xs[0] + 20.0
            while cur_x < seg_xs[-1] - 40.0:
                if lm_idx < len(landmarks):
                    kind, label, zone, bw, bh = landmarks[lm_idx]
                    lm_idx += 1
                else:
                    kind, label, zone = rng.choice((("shop", "Shop", "commercial"), ("house", "", "residential"), ("inn", "Inn", "commercial")))
                    bw, bh = self._snap5(rng.uniform(30.0, 45.0)), self._snap5(rng.uniform(25.0, 35.0))
                by = (cy - main_w * 0.5 - 7.0 - bh) if sign < 0 else (cy + main_w * 0.5 + 7.0)
                placed = _try_place(cur_x, by, bw, bh, kind, label, zone, pad=4.0)
                cur_x += (bw + rng.choice((6.0, 8.0, 10.0))) if placed else 22.0

        # Outer cabins / homesteads & corrals along back streets
        for ry in row_ys_sorted:
            if abs(ry - cy) < 1.0:
                continue
            for sign in (-1.0, 1.0):
                cur_x = seg_xs[1] + 12.0 if len(seg_xs) > 2 else seg_xs[0] + 15.0
                end_x = seg_xs[-2] - 12.0 if len(seg_xs) > 2 else seg_xs[-1] - 15.0
                while cur_x < end_x - 30.0:
                    bw, bh = self._snap5(rng.uniform(25.0, 35.0)), self._snap5(rng.uniform(20.0, 28.0))
                    by = (ry - side_w * 0.5 - 12.0 - bh) if sign < 0 else (ry + side_w * 0.5 + 12.0)
                    _try_place(cur_x, by, bw, bh, "house", "", "residential", pad=8.0)
                    cur_x += bw + rng.uniform(16.0, 26.0)

        # Corral fence near edge
        corr_x, corr_y = seg_xs[-1] - 60.0, cy + 75.0
        specs.append({
            "t": "fence",
            "style": "Wood",
            "pts": [(corr_x, corr_y), (corr_x + 70.0, corr_y), (corr_x + 70.0, corr_y + 50.0), (corr_x, corr_y + 50.0), (corr_x, corr_y)],
        })

        self._decorate_town_streets(s, rng, road_segs, placed_rects, specs)
        return self._bucket_plan_specs(specs)

    def _plan_fantasy_town(self, s: Settlement, rng: random.Random) -> dict:
        """Fantasy layout: Cobblestone Market Square + organic radiating Dirt lanes & cottages."""
        cx, cy = self._snap5(s.x), self._snap5(s.y)
        specs: List[dict] = []
        road_segs: List[Tuple[float, float, float, float, float]] = []
        placed_rects: List[Tuple[float, float, float, float]] = []

        # Central Cobblestone Market Square
        sq_half = 75.0 if s.kind == "village" else (105.0 if s.kind == "town" else 130.0)
        sq_pts = [
            (cx - sq_half, cy - sq_half),
            (cx + sq_half, cy - sq_half),
            (cx + sq_half, cy + sq_half),
            (cx - sq_half, cy + sq_half),
        ]
        cob_w = 20.0 if s.kind != "village" else 16.0
        for i in range(4):
            p0, p1 = sq_pts[i], sq_pts[(i + 1) % 4]
            specs.append({"t": "road", "pts": [p0, p1], "width": cob_w, "style": "Cobblestone"})
            road_segs.append((p0[0], p0[1], p1[0], p1[1], cob_w))

        # Market square dressing (central shrine/campfire + market tents)
        specs.append({"t": "prop", "kind": "altar" if s.kind == "city" else "campfire", "x": cx, "y": cy, "rot": 0})
        for tx, ty in ((cx - 32.0, cy - 28.0), (cx + 32.0, cy - 28.0), (cx - 32.0, cy + 28.0)):
            if s.kind != "village" or rng.random() < 0.65:
                specs.append({"t": "prop", "kind": "tent", "x": tx, "y": ty, "rot": rng.choice((0, 90))})

        # Radiating cardinal & outer ring lanes (gently jittered for medieval organic feel)
        lane_len = 160.0 if s.kind == "village" else (340.0 if s.kind == "town" else 520.0)
        lane_w = 15.0
        outer_nodes: List[Tuple[float, float]] = []
        cardinals = [
            ((cx, cy - sq_half), (0.0, -1.0)),
            ((cx + sq_half, cy), (1.0, 0.0)),
            ((cx, cy + sq_half), (0.0, 1.0)),
            ((cx - sq_half, cy), (-1.0, 0.0)),
        ]
        entry_pts: List[Tuple[float, float]] = []
        for start, (dx, dy) in cardinals:
            mid_bend = rng.uniform(-22.0, 22.0)
            nx, ny = -dy, dx
            p1 = (self._snap5(start[0] + dx * lane_len * 0.5 + nx * mid_bend), self._snap5(start[1] + dy * lane_len * 0.5 + ny * mid_bend))
            p2 = (self._snap5(start[0] + dx * lane_len + nx * mid_bend * 0.6), self._snap5(start[1] + dy * lane_len + ny * mid_bend * 0.6))
            specs.append({"t": "road", "pts": [start, p1], "width": cob_w * 0.9, "style": "Cobblestone" if s.kind != "village" else "Dirt"})
            road_segs.append((start[0], start[1], p1[0], p1[1], cob_w * 0.9))
            specs.append({"t": "road", "pts": [p1, p2], "width": lane_w, "style": "Dirt"})
            road_segs.append((p1[0], p1[1], p2[0], p2[1], lane_w))
            outer_nodes.append(p1)
            entry_pts.append(p2)

        # Ring road curving organically around the 4 quadrants on towns & cities
        if s.kind in ("town", "city"):
            ring_r = sq_half + lane_len * 0.52
            for i in range(4):
                a, b = outer_nodes[i], outer_nodes[(i + 1) % 4]
                ang_a = math.atan2(a[1] - cy, a[0] - cx)
                ang_b = math.atan2(b[1] - cy, b[0] - cx)
                da = (ang_b - ang_a + math.pi) % math.tau - math.pi
                p_q1 = (
                    self._snap5(cx + math.cos(ang_a + da * 0.35) * (ring_r + rng.uniform(-18.0, 22.0))),
                    self._snap5(cy + math.sin(ang_a + da * 0.35) * (ring_r + rng.uniform(-18.0, 22.0))),
                )
                p_q2 = (
                    self._snap5(cx + math.cos(ang_a + da * 0.65) * (ring_r + rng.uniform(-18.0, 22.0))),
                    self._snap5(cy + math.sin(ang_a + da * 0.65) * (ring_r + rng.uniform(-18.0, 22.0))),
                )
                arc_pts = [a, p_q1, p_q2, b]
                for pa, pb in zip(arc_pts, arc_pts[1:]):
                    specs.append({"t": "road", "pts": [pa, pb], "width": lane_w, "style": "Dirt"})
                    road_segs.append((pa[0], pa[1], pb[0], pb[1], lane_w))
                if s.kind == "city":
                    ang = ang_a + da * 0.5
                    mx, my = (p_q1[0] + p_q2[0]) * 0.5, (p_q1[1] + p_q2[1]) * 0.5
                    sp_end = (self._snap5(mx + math.cos(ang) * 190.0), self._snap5(my + math.sin(ang) * 190.0))
                    specs.append({"t": "road", "pts": [(mx, my), sp_end], "width": 13.0, "style": "Dirt"})
                    road_segs.append((mx, my, sp_end[0], sp_end[1], 13.0))

        self._add_highway_connector(entry_pts, "Dirt", 18.0, specs, road_segs)

        landmarks = list(self._landmark_specs_for(s.kind))
        lm_idx = 0
        sq_inner_rect = (cx - sq_half + cob_w * 0.5, cy - sq_half + cob_w * 0.5,
                         cx + sq_half - cob_w * 0.5, cy + sq_half - cob_w * 0.5)

        def _try_place(bx, by, bw, bh, kind, label, zone, pad=5.0):
            bx, by, bw, bh = self._snap5(bx), self._snap5(by), self._snap5(bw), self._snap5(bh)
            rect = (bx, by, bx + bw, by + bh)
            if self.is_water(bx + bw * 0.5, by + bh * 0.5):
                return False
            # Keep the central Market Square open for tents, shrine, and gathering!
            if self._rect_overlaps(rect, sq_inner_rect, pad=2.0):
                return False
            if not self._rect_clear_of_segments(rect[0], rect[1], rect[2], rect[3], road_segs, pad=3.5):
                return False
            if any(self._rect_overlaps(rect, o, pad=pad) for o in placed_rects):
                return False
            placed_rects.append(rect)
            specs.append({"t": "building", "kind": kind, "label": label, "zone": zone, "x": bx, "y": by, "w": bw, "h": bh})
            return True

        # Place buildings systematically along both sides of every street segment
        for ax, ay, bx, by, rw in list(road_segs):
            seg_len = math.hypot(bx - ax, by - ay)
            if seg_len < 55.0:
                continue
            ux, uy = (bx - ax) / seg_len, (by - ay) / seg_len
            nx, ny = -uy, ux
            dist_from_sq = math.hypot((ax + bx) * 0.5 - cx, (ay + by) * 0.5 - cy)
            near_sq = dist_from_sq <= sq_half + 95.0
            step = 48.0 if near_sq else 56.0
            n_slots = max(1, int((seg_len - 30.0) // step))
            for i in range(n_slots):
                t = (i + 0.5) / n_slots
                fx = ax + (bx - ax) * t
                fy = ay + (by - ay) * t
                for side in (-1.0, 1.0):
                    if not near_sq and rng.random() < 0.22:
                        continue
                    if near_sq and lm_idx < len(landmarks):
                        kind, label, zone, bw, bh = landmarks[lm_idx]
                        use_lm = True
                    else:
                        use_lm = False
                        kind = rng.choice(("cottage", "cottage", "cottage", "granary", "shop"))
                        label = ""
                        zone = "residential" if kind == "cottage" else "commercial"
                        bw = self._snap5(rng.uniform(25.0, 35.0))
                        bh = self._snap5(rng.uniform(20.0, 30.0))
                    off = rw * 0.5 + 9.0 + 0.5 * (abs(nx) * bw + abs(ny) * bh)
                    px = fx + nx * side * off - bw * 0.5
                    py = fy + ny * side * off - bh * 0.5
                    if _try_place(px, py, bw, bh, kind, label, zone, pad=5.0):
                        if use_lm:
                            lm_idx += 1

        # Stone wall / hedge accents & shade trees
        for _ in range(8 if s.kind == "village" else (18 if s.kind == "town" else 30)):
            ang = rng.uniform(0.0, math.tau)
            rad = rng.uniform(sq_half + 45.0, lane_len + sq_half)
            tx, ty = cx + math.cos(ang) * rad, cy + math.sin(ang) * rad
            if self.is_water(tx, ty):
                continue
            if self._rect_clear_of_segments(tx - 6, ty - 6, tx + 6, ty + 6, road_segs, pad=2.0):
                if not any(self._rect_overlaps((tx - 8, ty - 8, tx + 8, ty + 8), o) for o in placed_rects):
                    specs.append({"t": "prop", "kind": "tree", "x": tx, "y": ty, "rot": 0})

        self._decorate_town_streets(s, rng, road_segs, placed_rects, specs)
        return self._bucket_plan_specs(specs)

    def _decorate_town_streets(
        self,
        s: Settlement,
        rng: random.Random,
        road_segs: List[Tuple[float, float, float, float, float]],
        placed_rects: List[Tuple[float, float, float, float]],
        specs: List[dict],
    ) -> None:
        """Add parked vehicles/wagons, barricades, rubble, overgrowth, and enemies along streets."""
        if not road_segs:
            return
        z_opts = self.zombies or {}
        is_modern = self.genre in ("Contagion", "Sci-Fi")
        scale = {"farm": 0.3, "village": 0.6, "town": 1.0, "city": 1.8}.get(s.kind, 1.0)
        dens = {0: 0.65, 1: 1.0, 2: 1.4}.get(self.density, 1.0)

        # 1. Parked cars / wrecks / wagons neatly parallel to street curbs
        if z_opts.get("cars", True):
            car_target = max(1, int(round(10 * scale * dens)))
            chosen_segs = rng.sample(road_segs, min(len(road_segs), car_target * 2))
            placed_cars = 0
            for ax, ay, bx, by, rw in chosen_segs:
                if placed_cars >= car_target:
                    break
                seg_len = math.hypot(bx - ax, by - ay)
                if seg_len < 65.0:
                    continue
                t = rng.uniform(0.22, 0.78)
                ux, uy = (bx - ax) / seg_len, (by - ay) / seg_len
                nx, ny = -uy, ux
                side = rng.choice((-1.0, 1.0))
                curb_off = max(2.0, rw * 0.5 - 4.5)
                px = ax + (bx - ax) * t + nx * side * curb_off
                py = ay + (by - ay) * t + ny * side * curb_off
                rot = round(math.degrees(math.atan2(by - ay, bx - ax))) % 360
                vkind = ("wreck" if rng.random() < 0.35 else "car") if is_modern else "wagon"
                specs.append({"t": "prop", "kind": vkind, "x": px, "y": py, "rot": rot})
                placed_cars += 1

        # 2. Barricades across occasional side-street chokepoints
        if z_opts.get("barricades", False):
            b_target = max(1, int(round(4 * scale * dens)))
            for ax, ay, bx, by, rw in rng.sample(road_segs, min(len(road_segs), b_target)):
                if math.hypot(bx - ax, by - ay) < 70.0:
                    continue
                t = rng.uniform(0.35, 0.65)
                px = ax + (bx - ax) * t
                py = ay + (by - ay) * t
                rot = (round(math.degrees(math.atan2(by - ay, bx - ax))) + 90) % 360
                specs.append({"t": "prop", "kind": "barricade", "x": px, "y": py, "rot": rot})

        # 3. Rubble piles near intersections/alleys
        if z_opts.get("rubble", False):
            r_target = max(1, int(round(5 * scale * dens)))
            for ax, ay, bx, by, rw in rng.sample(road_segs, min(len(road_segs), r_target)):
                t = rng.uniform(0.2, 0.8)
                px = ax + (bx - ax) * t + rng.uniform(-rw * 0.3, rw * 0.3)
                py = ay + (by - ay) * t + rng.uniform(-rw * 0.3, rw * 0.3)
                specs.append({"t": "prop", "kind": "rubble", "x": px, "y": py, "rot": rng.choice((0, 45, 90, 135))})

        # 4. Wild overgrowth patches
        if z_opts.get("overgrowth", False):
            o_target = max(1, int(round(4 * scale * dens)))
            for ax, ay, bx, by, rw in rng.sample(road_segs, min(len(road_segs), o_target)):
                seg_len = math.hypot(bx - ax, by - ay)
                if seg_len < 40.0:
                    continue
                t = rng.uniform(0.2, 0.8)
                ux, uy = (bx - ax) / seg_len, (by - ay) / seg_len
                nx, ny = -uy, ux
                side = rng.choice((-1.0, 1.0))
                px = ax + (bx - ax) * t + nx * side * (rw * 0.5 + 8.0)
                py = ay + (by - ay) * t + ny * side * (rw * 0.5 + 8.0)
                if not any(self._rect_overlaps((px - 8, py - 8, px + 8, py + 8), o) for o in placed_rects):
                    specs.append({"t": "prop", "kind": "overgrowth", "x": px, "y": py, "rot": rng.choice((0, 90))})

        # 5. Hostile enemy tokens roaming streets
        if z_opts.get("zombies", True):
            e_target = max(2, int(round(7 * scale * dens)))
            for ax, ay, bx, by, rw in rng.sample(road_segs, min(len(road_segs), e_target)):
                t = rng.uniform(0.15, 0.85)
                px = self._snap5(ax + (bx - ax) * t + rng.uniform(-rw * 0.25, rw * 0.25))
                py = self._snap5(ay + (by - ay) * t + rng.uniform(-rw * 0.25, rw * 0.25))
                specs.append({"t": "token", "kind": self._pick_enemy(rng), "x": px, "y": py})

    # ------------------------------------------------------------------ O(1) Organic Curved-Web & Ring-Radial Town Engine
    @staticmethod
    def _rot_rect_corners(cx: float, cy: float, w: float, h: float, angle_deg: float) -> List[Tuple[float, float]]:
        if _cy_rot_rect_corners is not None:
            return _cy_rot_rect_corners(cx, cy, w, h, angle_deg)
        rad = math.radians(angle_deg)
        ca, sa = math.cos(rad), math.sin(rad)
        hw, hh = w * 0.5, h * 0.5
        return [
            (cx + (-hw * ca - -hh * sa), cy + (-hw * sa + -hh * ca)),
            (cx + (hw * ca - -hh * sa), cy + (hw * sa + -hh * ca)),
            (cx + (hw * ca - hh * sa), cy + (hw * sa + hh * ca)),
            (cx + (-hw * ca - hh * sa), cy + (-hw * sa + hh * ca)),
        ]

    @staticmethod
    def _rot_rects_overlap(
        c1: List[Tuple[float, float]],
        c2: List[Tuple[float, float]],
        pad: float = 3.0,
    ) -> bool:
        """Exact 2D SAT overlap test for two rotated rectangles with margin pad."""
        if _cy_rot_rects_overlap is not None:
            return _cy_rot_rects_overlap(c1, c2, pad)
        axes = []
        for poly in (c1, c2):
            for i in range(2):
                dx = poly[i + 1][0] - poly[i][0]
                dy = poly[i + 1][1] - poly[i][1]
                ln = math.hypot(dx, dy)
                if ln > 1e-6:
                    axes.append((-dy / ln, dx / ln))
        for ax, ay in axes:
            p1 = [pt[0] * ax + pt[1] * ay for pt in c1]
            p2 = [pt[0] * ax + pt[1] * ay for pt in c2]
            if max(p1) + pad <= min(p2) or max(p2) + pad <= min(p1):
                return False
        return True

    @staticmethod
    def _inset_polygon(poly: List[Tuple[float, float]], inset_ft: float) -> List[Tuple[float, float]]:
        if len(poly) < 3:
            return poly
        cx = sum(p[0] for p in poly) / len(poly)
        cy = sum(p[1] for p in poly) / len(poly)
        out: List[Tuple[float, float]] = []
        for px, py in poly:
            dx, dy = cx - px, cy - py
            d = math.hypot(dx, dy)
            if d <= inset_ft + 2.0:
                out.append((cx, cy))
            else:
                f = inset_ft / d
                out.append((px + dx * f, py + dy * f))
        return out

    def _curved_edge_pts(
        self,
        a: Tuple[float, float],
        b: Tuple[float, float],
        seed_salt: int,
        bend_amp: float = 16.0,
    ) -> List[Tuple[float, float]]:
        """Symmetrically curve an organic street segment so adjacent cells share identical vertices."""
        elen = math.hypot(b[0] - a[0], b[1] - a[1])
        if elen < 35.0 or bend_amp <= 1.0:
            return [a, b]
        ka = (round(a[0] / 2.0), round(a[1] / 2.0))
        kb = (round(b[0] / 2.0), round(b[1] / 2.0))
        flipped = kb < ka
        p0, p1 = (b, a) if flipped else (a, b)
        key = (kb, ka) if flipped else (ka, kb)
        erng = random.Random(mix(self.seed, seed_salt, key[0][0], key[0][1], key[1][0], key[1][1]))
        dx, dy = p1[0] - p0[0], p1[1] - p0[1]
        nx, ny = -dy / elen, dx / elen
        amp = min(bend_amp, elen * 0.14)
        off1 = erng.uniform(-amp, amp)
        off2 = erng.uniform(-amp * 0.8, amp * 0.8)
        m1 = (p0[0] + dx * 0.35 + nx * off1, p0[1] + dy * 0.35 + ny * off1)
        m2 = (p0[0] + dx * 0.68 + nx * off2, p0[1] + dy * 0.68 + ny * off2)
        pts = chaikin([p0, m1, m2, p1], iterations=1)
        if flipped:
            pts.reverse()
        return pts

    def _style_params(self, s: Settlement) -> dict:
        style = s.style or "suburban"
        cached = self._style_params_cache.get(style)
        if cached is not None:
            return cached
        if self.genre == "Fantasy":
            main_st = "Cobblestone"
            sec_st = "Dirt"
        elif self.genre == "Western":
            main_st = "Dirt"
            sec_st = "Dirt"
        else:
            main_st = GENRE_DATA[self.genre]["road_style"]
            sec_st = GENRE_DATA[self.genre]["secondary_style"]

        presets = {
            "ring": {
                "bw": 205.0, "bh": 195.0, "main_w": 26.0, "ave_w": 20.0, "side_w": 15.0,
                "main_style": main_st, "sec_style": sec_st, "arterial_every": 3,
                "park_prob": 0.08, "ind_prob": 0.08, "res_setback": 8.0, "res_gap": 7.0,
                "tree_prob": 0.42, "fence_prob": 0.45, "high_density": True,
                "flow_amp": 75.0, "node_jitter": 22.0, "edge_bend": 14.0, "drop_prob": 0.12,
            },
            "metro": {
                "bw": 205.0, "bh": 165.0, "main_w": 32.0, "ave_w": 24.0, "side_w": 18.0,
                "main_style": main_st, "sec_style": main_st, "arterial_every": 3,
                "park_prob": 0.07, "ind_prob": 0.10, "res_setback": 8.0, "res_gap": 7.0,
                "tree_prob": 0.22, "fence_prob": 0.30, "high_density": True,
                "flow_amp": 95.0, "node_jitter": 26.0, "edge_bend": 14.0, "drop_prob": 0.14,
            },
            "suburban": {
                "bw": 240.0, "bh": 200.0, "main_w": 26.0, "ave_w": 20.0, "side_w": 15.0,
                "main_style": main_st, "sec_style": main_st, "arterial_every": 4,
                "park_prob": 0.13, "ind_prob": 0.05, "res_setback": 12.0, "res_gap": 13.0,
                "tree_prob": 0.55, "fence_prob": 0.65, "high_density": False,
                "flow_amp": 125.0, "node_jitter": 36.0, "edge_bend": 20.0, "drop_prob": 0.22,
            },
            "rural": {
                "bw": 275.0, "bh": 230.0, "main_w": 22.0, "ave_w": 17.0, "side_w": 13.0,
                "main_style": main_st, "sec_style": "Dirt", "arterial_every": 4,
                "park_prob": 0.05, "ind_prob": 0.06, "res_setback": 15.0, "res_gap": 18.0,
                "tree_prob": 0.45, "fence_prob": 0.72, "high_density": False,
                "flow_amp": 140.0, "node_jitter": 42.0, "edge_bend": 24.0, "drop_prob": 0.26,
            },
            "timber": {
                "bw": 265.0, "bh": 220.0, "main_w": 22.0, "ave_w": 17.0, "side_w": 13.0,
                "main_style": main_st, "sec_style": "Dirt", "arterial_every": 4,
                "park_prob": 0.08, "ind_prob": 0.12, "res_setback": 15.0, "res_gap": 18.0,
                "tree_prob": 0.88, "fence_prob": 0.30, "high_density": False,
                "flow_amp": 145.0, "node_jitter": 44.0, "edge_bend": 26.0, "drop_prob": 0.28,
            },
            "industrial": {
                "bw": 265.0, "bh": 215.0, "main_w": 32.0, "ave_w": 24.0, "side_w": 18.0,
                "main_style": main_st, "sec_style": main_st, "arterial_every": 3,
                "park_prob": 0.04, "ind_prob": 0.56, "res_setback": 10.0, "res_gap": 10.0,
                "tree_prob": 0.14, "fence_prob": 0.40, "high_density": True,
                "flow_amp": 85.0, "node_jitter": 26.0, "edge_bend": 14.0, "drop_prob": 0.18,
            },
        }
        for k_st, v_st in presets.items():
            self._style_params_cache[k_st] = v_st
        res = presets.get(style, presets["suburban"])
        self._style_params_cache[style] = res
        return res

    def _settlement_norm_dist(self, s: Settlement, px: float, py: float) -> float:
        """Return normalized radial distance from settlement center (<= 1.0 is inside organic urban footprint)."""
        dx = px - s.x
        dy = py - s.y
        dist = math.hypot(dx, dy)
        ang = math.atan2(dy, dx)
        lobe = (
            0.86
            + 0.14 * math.sin(3.0 * ang + (s.uid % 17))
            + 0.09 * math.cos(5.0 * ang - (s.uid % 11))
            + 0.05 * math.sin(2.0 * ang + (s.uid % 7))
        )
        return dist / max(120.0, s.radius * lobe)

    def settlement_footprint_poly(self, s: Settlement, segments: int = 28) -> List[Tuple[float, float]]:
        """Return organic world-feet polygon matching the settlement's actual urban boundary."""
        pts: List[Tuple[float, float]] = []
        for i in range(segments):
            ang = math.tau * i / segments
            lobe = (
                0.86
                + 0.14 * math.sin(3.0 * ang + (s.uid % 17))
                + 0.09 * math.cos(5.0 * ang - (s.uid % 11))
                + 0.05 * math.sin(2.0 * ang + (s.uid % 7))
            )
            r = s.radius * lobe
            pts.append((s.x + math.cos(ang) * r, s.y + math.sin(ang) * r))
        return pts

    def _pick_commercial_building(self, rng: random.Random, s: Settlement, is_core: bool, core_slot: int) -> Tuple[str, str, str, float, float]:
        lm_pool = self._landmark_specs_for(s.kind)
        if is_core and 0 <= core_slot < len(lm_pool):
            return lm_pool[core_slot]
        if rng.random() < 0.16:
            if self.genre == "Contagion":
                return rng.choice((
                    ("gas_station", "Gas Stn", "gas_station", 42.0, 28.0),
                    ("hardware", "Hardware", "hardware", 48.0, 32.0),
                    ("pharmacy", "Pharmacy", "medical", 38.0, 28.0),
                    ("clinic", "Clinic", "medical", 44.0, 30.0),
                ))
            if self.genre == "Sci-Fi":
                return rng.choice((("medbay", "Medbay", "medical", 44.0, 30.0), ("depot", "Depot", "hardware", 48.0, 32.0)))
            if self.genre == "Western":
                return rng.choice((("inn", "Saloon", "commercial", 44.0, 30.0), ("shop", "Store", "commercial", 38.0, 26.0)))
            return rng.choice((("tavern", "Tavern", "commercial", 44.0, 30.0), ("smith", "Smithy", "hardware", 38.0, 28.0)))
        if self.genre == "Contagion":
            kind, lbl, zone = rng.choice((("shop", "Shop", "commercial"), ("market", "Market", "commercial"), ("apartments", "Apts", "residential"), ("duplex", "", "residential")))
        elif self.genre == "Sci-Fi":
            kind, lbl, zone = rng.choice((("hab", "", "residential"), ("relay", "Relay", "commercial"), ("depot", "Depot", "commercial")))
        elif self.genre == "Western":
            kind, lbl, zone = rng.choice((("shop", "Shop", "commercial"), ("inn", "Inn", "commercial"), ("house", "", "residential")))
        else:
            kind, lbl, zone = rng.choice((("shop", "Shop", "commercial"), ("tavern", "Tavern", "commercial"), ("cottage", "", "residential")))
        return (kind, lbl, zone, self._snap5(rng.uniform(30.0, 46.0)), self._snap5(rng.uniform(24.0, 34.0)))

    def _populate_buildings_along_curve(
        self,
        s: Settlement,
        rng: random.Random,
        edge_pts: List[Tuple[float, float]],
        road_w: float,
        inward_pt: Tuple[float, float],
        district: str,
        d_norm: float,
        p: dict,
        all_road_segs: List[Tuple[float, float, float, float, float]],
        placed_polys: List[Tuple[float, float, float, List[Tuple[float, float]]]],
        specs: List[dict],
        core_slot_start: int = -1,
    ) -> int:
        """Place rotated buildings hugging the inward side of a curved street polyline without overlaps."""
        if len(edge_pts) < 2 or not self.include_buildings:
            return 0
        is_dt = (district == "downtown")
        is_ind = (district == "industrial")
        is_wood = (district == "woodland")
        setback = 7.0 if is_dt else (10.0 if is_ind else (p["res_setback"] + (4.0 if is_wood else 0.0)))
        gap = 6.0 if is_dt else (10.0 if is_ind else (p["res_gap"] + (6.0 if is_wood else 0.0)))
        res_kind = "hab" if self.genre == "Sci-Fi" else ("cottage" if self.genre == "Fantasy" else "house")
        skip_prob = 0.04 if is_dt else (0.30 if (is_wood or d_norm > 0.78) else (0.06 if p["high_density"] else 0.14))

        placed_count = 0
        slot_i = core_slot_start

        # Precompute cumulative arc lengths so buildings march smoothly along the ENTIRE curve
        cum: List[float] = [0.0]
        for pa, pb in zip(edge_pts, edge_pts[1:]):
            cum.append(cum[-1] + math.hypot(pb[0] - pa[0], pb[1] - pa[1]))
        total_len = cum[-1]
        if total_len < 42.0:
            return 0

        def _sample_curve(dist_s: float) -> Tuple[float, float]:
            if dist_s <= 0.0:
                return edge_pts[0]
            if dist_s >= total_len:
                return edge_pts[-1]
            for idx in range(len(cum) - 1):
                if cum[idx + 1] >= dist_s:
                    span = cum[idx + 1] - cum[idx]
                    t = (dist_s - cum[idx]) / span if span > 1e-6 else 0.0
                    ax, ay = edge_pts[idx]
                    bx, by = edge_pts[idx + 1]
                    return (ax + (bx - ax) * t, ay + (by - ay) * t)
            return edge_pts[-1]

        # Precompute road segment AABBs once per curve for fast rejection before exact segment distance
        road_seg_boxes = [
            (
                rx0, ry0, rx1, ry1, rw * 0.5 + 2.5,
                rx0 if rx0 < rx1 else rx1, rx1 if rx0 < rx1 else rx0,
                ry0 if ry0 < ry1 else ry1, ry1 if ry0 < ry1 else ry0,
            )
            for rx0, ry0, rx1, ry1, rw in all_road_segs
        ]

        # Fast Cython curve building packer (runs binary curve sampling + water + SAT clearance in C!)
        if _cy_pack_curve_buildings_fast is not None:
            est_slots = max(4, int(total_len / 18.0) + 4)
            cands = []
            meta = []
            for _ in range(est_slots):
                if is_dt:
                    kind, lbl, zone, bw, bh = self._pick_commercial_building(rng, s, slot_i >= 0, slot_i)
                    if slot_i >= 0:
                        slot_i += 1
                    cands.append((False, bw, bh))
                    meta.append((kind, lbl, zone))
                elif is_ind:
                    kind = "depot" if self.genre == "Sci-Fi" else ("granary" if self.genre == "Fantasy" else "warehouse")
                    lbl = "Depot" if kind == "depot" else ("Granary" if kind == "granary" else "Warehouse")
                    zone = "industrial"
                    bw, bh = self._snap5(rng.uniform(44.0, 64.0)), self._snap5(rng.uniform(30.0, 42.0))
                    cands.append((False, bw, bh))
                    meta.append((kind, lbl, zone))
                else:
                    if rng.random() < skip_prob:
                        cands.append((True, 0.0, 0.0))
                        meta.append(("", "", ""))
                        continue
                    if p["high_density"] and self.genre == "Contagion" and rng.random() < 0.35:
                        kind, lbl, zone = "apartments", "Apts", "residential"
                        bw, bh = self._snap5(rng.uniform(34.0, 46.0)), self._snap5(rng.uniform(22.0, 28.0))
                    else:
                        kind = rng.choice((res_kind, res_kind, "duplex")) if self.genre == "Contagion" else res_kind
                        lbl, zone = "", "residential"
                        bw, bh = self._snap5(rng.uniform(22.0, 32.0)), self._snap5(rng.uniform(18.0, 25.0))
                    cands.append((False, bw, bh))
                    meta.append((kind, lbl, zone))

            mode_name = str(getattr(self, "geography_mode", "coastal_ridge") or "coastal_ridge")
            mode_id = {"coastal_ridge": 0, "inland_river_valley": 1, "highland_lakes": 2, "coast_islands": 3}.get(mode_name, 3)
            phase = (self.seed % 360) * (math.pi / 180.0)
            placed_res = _cy_pack_curve_buildings_fast(
                edge_pts, road_w, setback, gap, inward_pt[0], inward_pt[1],
                cands, road_seg_boxes, placed_polys,
                int(self.seed), float(self.x0), float(self.y0), float(self.W), float(self.H),
                mode_id, float(self.seed % 17), math.cos(phase), math.sin(phase),
            )
            for ci, bcx, bcy, bw, bh, angle_deg in placed_res:
                kind, lbl, zone = meta[ci]
                specs.append({
                    "t": "building",
                    "kind": kind,
                    "label": lbl,
                    "zone": zone,
                    "x": bcx - bw * 0.5,
                    "y": bcy - bh * 0.5,
                    "w": bw,
                    "h": bh,
                    "angle": angle_deg,
                })
                placed_count += 1
                if is_ind and rng.random() < 0.55:
                    rad_a = math.radians(angle_deg)
                    nx_b, ny_b = -math.sin(rad_a), math.cos(rad_a)
                    if (inward_pt[0] - bcx) * nx_b + (inward_pt[1] - bcy) * ny_b < 0.0:
                        nx_b, ny_b = -nx_b, -ny_b
                    specs.append({"t": "prop", "kind": "crate", "x": bcx + nx_b * (bh * 0.5 + 9.0), "y": bcy + ny_b * (bh * 0.5 + 9.0), "rot": int(angle_deg) % 360})
                elif (not is_dt) and rng.random() < p["tree_prob"]:
                    rad_a = math.radians(angle_deg)
                    nx_b, ny_b = -math.sin(rad_a), math.cos(rad_a)
                    if (inward_pt[0] - bcx) * nx_b + (inward_pt[1] - bcy) * ny_b < 0.0:
                        nx_b, ny_b = -nx_b, -ny_b
                    tx, ty = bcx + nx_b * (bh * 0.5 + 11.0), bcy + ny_b * (bh * 0.5 + 11.0)
                    if not self.is_water(tx, ty):
                        specs.append({"t": "prop", "kind": "tree", "x": tx, "y": ty, "rot": 0})
            return placed_count

        cur = 12.0
        while cur < total_len - 18.0:
            if is_dt:
                kind, lbl, zone, bw, bh = self._pick_commercial_building(rng, s, slot_i >= 0, slot_i)
                if slot_i >= 0:
                    slot_i += 1
            elif is_ind:
                kind = "depot" if self.genre == "Sci-Fi" else ("granary" if self.genre == "Fantasy" else "warehouse")
                lbl = "Depot" if kind == "depot" else ("Granary" if kind == "granary" else "Warehouse")
                zone = "industrial"
                bw, bh = self._snap5(rng.uniform(44.0, 64.0)), self._snap5(rng.uniform(30.0, 42.0))
            else:
                if rng.random() < skip_prob:
                    cur += 24.0
                    continue
                if p["high_density"] and self.genre == "Contagion" and rng.random() < 0.35:
                    kind, lbl, zone = "apartments", "Apts", "residential"
                    bw, bh = self._snap5(rng.uniform(34.0, 46.0)), self._snap5(rng.uniform(22.0, 28.0))
                else:
                    kind = rng.choice((res_kind, res_kind, "duplex")) if self.genre == "Contagion" else res_kind
                    lbl, zone = "", "residential"
                    bw, bh = self._snap5(rng.uniform(22.0, 32.0)), self._snap5(rng.uniform(18.0, 25.0))

            if cur + bw > total_len - 8.0:
                break
            along = cur + bw * 0.5
            px, py = _sample_curve(along)
            p_prev = _sample_curve(max(0.0, along - bw * 0.42))
            p_next = _sample_curve(min(total_len, along + bw * 0.42))
            tdx, tdy = p_next[0] - p_prev[0], p_next[1] - p_prev[1]
            tlen = math.hypot(tdx, tdy)
            if tlen < 1e-4:
                cur += 16.0
                continue
            ux, uy = tdx / tlen, tdy / tlen

            # Pick normal pointing toward inward_pt (block / wedge interior)
            nx, ny = -uy, ux
            if (inward_pt[0] - px) * nx + (inward_pt[1] - py) * ny < 0.0:
                nx, ny = -nx, -ny
            angle_deg = round(math.degrees(math.atan2(uy, ux)), 1)

            off = road_w * 0.5 + setback + bh * 0.5
            bcx = px + nx * off
            bcy = py + ny * off

            if self.is_water(bcx, bcy):
                cur += bw + gap
                continue

            corners = _cy_rot_rect_corners(bcx, bcy, bw, bh, angle_deg) if _cy_rot_rect_corners is not None else self._rot_rect_corners(bcx, bcy, bw, bh, angle_deg)
            br = 0.5 * math.hypot(bw, bh)

            if _cy_check_building_clear is not None:
                if not _cy_check_building_clear(bcx, bcy, br, corners, road_seg_boxes, placed_polys, 3.0):
                    cur += 14.0
                    continue
            else:
                # Guard against all road sub-segments (fast AABB reject + exact corner distance)
                clear = True
                for rx0, ry0, rx1, ry1, min_d, sx0, sx1, sy0, sy1 in road_seg_boxes:
                    reach = min_d + br + 4.0
                    if bcx < sx0 - reach or bcx > sx1 + reach or bcy < sy0 - reach or bcy > sy1 + reach:
                        continue
                    if _dist_point_to_segment(bcx, bcy, rx0, ry0, rx1, ry1) > reach:
                        continue
                    for cpx, cpy in corners:
                        if _dist_point_to_segment(cpx, cpy, rx0, ry0, rx1, ry1) < min_d:
                            clear = False
                            break
                    if not clear:
                        break
                if not clear:
                    cur += 14.0
                    continue

                # Guard against previously placed rotated buildings via fast squared-distance + exact SAT
                for ocx, ocy, obr, ocorners in placed_polys:
                    lim = br + obr + 4.0
                    ddx = bcx - ocx
                    ddy = bcy - ocy
                    if ddx * ddx + ddy * ddy < lim * lim:
                        if self._rot_rects_overlap(corners, ocorners, pad=3.0):
                            clear = False
                            break
                if not clear:
                    cur += 14.0
                    continue

            placed_polys.append((bcx, bcy, br, corners))
            specs.append({
                "t": "building",
                "kind": kind,
                "label": lbl,
                "zone": zone,
                "x": bcx - bw * 0.5,
                "y": bcy - bh * 0.5,
                "w": bw,
                "h": bh,
                "angle": angle_deg,
            })
            placed_count += 1

            # Occasional backyard tree / crates behind building
            if is_ind and rng.random() < 0.55:
                specs.append({"t": "prop", "kind": "crate", "x": bcx + nx * (bh * 0.5 + 9.0), "y": bcy + ny * (bh * 0.5 + 9.0), "rot": int(angle_deg) % 360})
            elif (not is_dt) and rng.random() < p["tree_prob"]:
                tx, ty = bcx + nx * (bh * 0.5 + 11.0), bcy + ny * (bh * 0.5 + 11.0)
                if not self.is_water(tx, ty):
                    specs.append({"t": "prop", "kind": "tree", "x": tx, "y": ty, "rot": 0})

            cur += bw + gap + rng.uniform(-1.5, 4.0)
        return placed_count

    def _add_curved_street_clutter(
        self,
        rng: random.Random,
        road_polylines: List[Tuple[List[Tuple[float, float]], float]],
        district: str,
        specs: List[dict],
    ) -> None:
        z_opts = self.zombies or {}
        if not road_polylines:
            return
        is_modern = self.genre in ("Contagion", "Sci-Fi")
        # Gather flat sub-segments for clutter placement
        segs: List[Tuple[float, float, float, float, float]] = []
        for pts, rw in road_polylines:
            for pa, pb in zip(pts, pts[1:]):
                if math.hypot(pb[0] - pa[0], pb[1] - pa[1]) >= 30.0:
                    segs.append((pa[0], pa[1], pb[0], pb[1], rw))
        if not segs:
            return

        if z_opts.get("cars", True):
            car_p = 0.35 if district in ("downtown", "industrial") else 0.22
            for ax, ay, bx, by, rw in segs:
                if rng.random() < car_p:
                    ln = math.hypot(bx - ax, by - ay)
                    ux, uy = (bx - ax) / ln, (by - ay) / ln
                    nx, ny = -uy, ux
                    side = rng.choice((-1.0, 1.0))
                    t = rng.uniform(0.25, 0.75)
                    off = max(2.0, rw * 0.5 - 4.0)
                    rot = round(math.degrees(math.atan2(by - ay, bx - ax))) % 360
                    vkind = ("wreck" if rng.random() < 0.35 else "car") if is_modern else "wagon"
                    specs.append({"t": "prop", "kind": vkind, "x": ax + (bx - ax) * t + nx * side * off, "y": ay + (by - ay) * t + ny * side * off, "rot": rot})
        if z_opts.get("barricades", False) and rng.random() < (0.24 if district in ("downtown", "industrial") else 0.12):
            ax, ay, bx, by, rw = rng.choice(segs)
            rot = (round(math.degrees(math.atan2(by - ay, bx - ax))) + 90) % 360
            specs.append({"t": "prop", "kind": "barricade", "x": (ax + bx) * 0.5, "y": (ay + by) * 0.5, "rot": rot})
        if z_opts.get("rubble", False) and rng.random() < 0.22:
            ax, ay, bx, by, rw = rng.choice(segs)
            t = rng.uniform(0.2, 0.8)
            specs.append({"t": "prop", "kind": "rubble", "x": ax + (bx - ax) * t, "y": ay + (by - ay) * t, "rot": rng.choice((0, 45, 90))})
        if z_opts.get("overgrowth", False) and rng.random() < (0.28 if district in ("residential", "rural") else 0.16):
            ax, ay, bx, by, rw = rng.choice(segs)
            ln = math.hypot(bx - ax, by - ay)
            if ln > 1.0:
                nx, ny = -(by - ay) / ln, (bx - ax) / ln
                side = rng.choice((-1.0, 1.0))
                t = rng.uniform(0.2, 0.8)
                specs.append({"t": "prop", "kind": "overgrowth", "x": ax + (bx - ax) * t + nx * side * (rw * 0.45), "y": ay + (by - ay) * t + ny * side * (rw * 0.45), "rot": rng.choice((0, 90, 180))})
        if z_opts.get("zombies", True):
            e_prob = {0: 0.22, 1: 0.38, 2: 0.58}.get(self.density, 0.38)
            if district == "downtown":
                e_prob = min(0.80, e_prob + 0.16)
            if rng.random() < e_prob:
                ax, ay, bx, by, rw = rng.choice(segs)
                t = rng.uniform(0.2, 0.8)
                specs.append({"t": "token", "kind": self._pick_enemy(rng), "x": ax + (bx - ax) * t, "y": ay + (by - ay) * t})

    # ---- Mode 1: Concentric Warped Ring & Radial Topology (Oakhaven-style!)
    def _ring_node(self, s: Settlement, ring: int, idx: int) -> Tuple[float, float]:
        if ring <= 0:
            return (s.x, s.y)
        n_spokes = 6 * ring
        j = idx % n_spokes
        ck = (s.uid, ring, j)
        cached = self._ring_node_cache.get(ck)
        if cached is not None:
            return cached
        r_base = 115.0 + (ring - 1) * 195.0
        ang_offset = (s.uid % 360) * (math.pi / 180.0)
        ang = ang_offset + math.tau * j / n_spokes
        bx = s.x + math.cos(ang) * r_base
        by = s.y + math.sin(ang) * r_base
        # Smooth organic terrain warp so concentric rings curve naturally with the landscape!
        s_off = self.seed + (s.uid % 991)
        fx = _fbm_2d(bx * 0.0012, by * 0.0012, s_off, octaves=2) * 2.0 - 1.0
        fy = _fbm_2d(bx * 0.0012, by * 0.0012, s_off + 277, octaves=2) * 2.0 - 1.0
        jrng = random.Random(mix(self.seed, s.uid, ring, j, 619))
        w_amp = min(95.0, 28.0 + ring * 18.0)
        res = (bx + fx * w_amp + jrng.uniform(-16.0, 16.0), by + fy * w_amp + jrng.uniform(-16.0, 16.0))
        if len(self._ring_node_cache) >= 32768:
            self._ring_node_cache.clear()
        self._ring_node_cache[ck] = res
        return res

    def _is_ring_cell_active(self, s: Settlement, ring: int, spoke: int) -> bool:
        if ring == 0:
            return not self.is_water(s.x, s.y)
        n_sp = 6 * ring
        j = spoke % n_sp
        ck = (s.uid, ring, j)
        cached = self._ring_active_cache.get(ck)
        if cached is not None:
            return cached
        a = self._ring_node(s, ring, j)
        b = self._ring_node(s, ring, j + 1)
        mx, my = (a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5
        if self.is_water(mx, my):
            res = False
        else:
            d = self._settlement_norm_dist(s, mx, my)
            if d <= 0.94:
                res = True
            elif d <= 1.06:
                h = (mix(self.seed, s.uid, ring, j, 83) & 0xFFFF) / 65535.0
                res = h < (1.06 - d) / 0.14
            else:
                res = False
        if len(self._ring_active_cache) >= 32768:
            self._ring_active_cache.clear()
        self._ring_active_cache[ck] = res
        return res

    def _get_ring_cell_specs(self, s: Settlement, ring: int, spoke: int) -> List[dict]:
        cache_key = (s.uid, 10000 + ring, spoke)
        cached = self._block_cache.get(cache_key)
        if cached is not None:
            return cached

        p = self._style_params(s)
        rng = random.Random(mix(self.seed, s.uid, ring, spoke, 7717))
        specs: List[dict] = []

        # Ring 0 = Central Town Square / Plaza (organic 6-sided polygon)
        if ring == 0:
            sq_poly = [self._ring_node(s, 1, k) for k in range(6)]
            inset_sq = self._inset_polygon(sq_poly, p["main_w"] * 0.5 + 4.0)
            t_name = "Sand" if self.genre in ("Fantasy", "Western") else "Grass"
            specs.append({"t": "terrain", "name": t_name, "pts": inset_sq + [inset_sq[0]]})
            # Plaza centerpiece
            center_prop = "altar" if (self.genre == "Fantasy" and s.kind == "city") else ("campfire" if self.genre in ("Fantasy", "Western") else "overgrowth")
            specs.append({"t": "prop", "kind": center_prop, "x": s.x, "y": s.y, "rot": 0})
            for k in range(6):
                vx, vy = inset_sq[k]
                px, py = s.x + (vx - s.x) * 0.65, s.y + (vy - s.y) * 0.65
                pk = "tent" if (self.genre == "Fantasy" and k % 2 == 0) else "tree"
                specs.append({"t": "prop", "kind": pk, "x": px, "y": py, "rot": rng.choice((0, 90))})
            return self._cache_block(cache_key, specs)

        if not self._is_ring_cell_active(s, ring, spoke):
            return self._cache_block(cache_key, [])

        n_cur = 6 * ring
        j = spoke % n_cur
        # Inner ring vertices + outer ring vertices forming a curved organic wedge block
        p_out0 = self._ring_node(s, ring, j)
        p_out1 = self._ring_node(s, ring, j + 1)

        road_polylines: List[Tuple[List[Tuple[float, float]], float]] = []
        all_road_segs: List[Tuple[float, float, float, float, float]] = []

        is_inner_ring = (ring <= 2)
        ring_w = p["main_w"] if ring == 1 else (p["ave_w"] if ring % 3 == 0 else p["side_w"])
        ring_st = p["main_style"] if (is_inner_ring or ring % 3 == 0) else p["sec_style"]
        if self.genre == "Western":
            ring_st = "Dirt"

        # 1. Curved ring arc along outer edge of this cell
        arc_pts = self._curved_edge_pts(p_out0, p_out1, s.uid + 11, bend_amp=14.0)
        specs.append({"t": "road", "pts": arc_pts, "width": ring_w, "style": ring_st})
        road_polylines.append((arc_pts, ring_w))
        for pa, pb in zip(arc_pts, arc_pts[1:]):
            all_road_segs.append((pa[0], pa[1], pb[0], pb[1], ring_w))

        # 2. Radial spoke connecting inward to ring - 1 (deterministic monotonic bifurcation!)
        in_pts: List[Tuple[float, float]] = []
        sp_pts: List[Tuple[float, float]] = []
        sp_w = p["side_w"]
        if ring >= 2:
            n_prev = 6 * (ring - 1)
            prev_j = (j * n_prev) // n_cur
            prev_j2 = ((j + 1) * n_prev) // n_cur
            p_in0 = self._ring_node(s, ring - 1, prev_j)
            p_in1 = self._ring_node(s, ring - 1, prev_j2)
            # Keep primary spokes (every ring-th) + most secondary spokes
            keep_spoke = (j % max(1, ring) == 0) or (ring <= 2) or (rng.random() > 0.20)
            if keep_spoke:
                sp_w = p["ave_w"] if (j % max(1, ring) == 0) else p["side_w"]
                sp_st = p["main_style"] if (j % max(1, ring) == 0 or ring <= 2) else p["sec_style"]
                if self.genre == "Western":
                    sp_st = "Dirt"
                sp_pts = self._curved_edge_pts(p_in0, p_out0, s.uid + 23, bend_amp=13.0)
                specs.append({"t": "road", "pts": sp_pts, "width": sp_w, "style": sp_st})
                road_polylines.append((sp_pts, sp_w))
                for pa, pb in zip(sp_pts, sp_pts[1:]):
                    all_road_segs.append((pa[0], pa[1], pb[0], pb[1], sp_w))
            # Guard against right-hand spoke (owned by j+1) so buildings never overhang it
            sp_pts_r = self._curved_edge_pts(p_in1, p_out1, s.uid + 23, bend_amp=13.0)
            for pa, pb in zip(sp_pts_r, sp_pts_r[1:]):
                all_road_segs.append((pa[0], pa[1], pb[0], pb[1], p["side_w"]))
            # Inner ring arc (owned by ring - 1) when wedge spans an inner arc
            if prev_j != prev_j2:
                in_arc = self._curved_edge_pts(p_in0, p_in1, s.uid + 11, bend_amp=14.0)
                in_pts = in_arc
                in_rw = p["main_w"] if ring == 2 else p["ave_w"]
                for pa, pb in zip(in_arc, in_arc[1:]):
                    all_road_segs.append((pa[0], pa[1], pb[0], pb[1], in_rw))
                wedge_poly = [p_in0, p_in1, p_out1, p_out0]
                wcx = (p_in0[0] + p_in1[0] + p_out1[0] + p_out0[0]) * 0.25
                wcy = (p_in0[1] + p_in1[1] + p_out1[1] + p_out0[1]) * 0.25
            else:
                wedge_poly = [p_in0, p_out1, p_out0]
                wcx = (p_in0[0] + p_out1[0] + p_out0[0]) / 3.0
                wcy = (p_in0[1] + p_out1[1] + p_out0[1]) / 3.0
        else:
            # Ring 1 owns the central plaza perimeter road; outer wedges (ring 2) own the buildings outside it!
            self._add_curved_street_clutter(rng, road_polylines, "downtown", specs)
            return self._cache_block(cache_key, specs)

        d_norm = self._settlement_norm_dist(s, wcx, wcy)
        district = "downtown" if ring <= 2 else ("park" if rng.random() < 0.08 else ("farmland" if d_norm > 0.82 and rng.random() < 0.35 else "residential"))

        placed_polys: List[Tuple[float, float, float, List[Tuple[float, float]]]] = []
        if district == "park" and len(wedge_poly) >= 3:
            ins = self._inset_polygon(wedge_poly, ring_w * 0.5 + 8.0)
            specs.append({"t": "terrain", "name": "Grass", "pts": ins + [ins[0]]})
            for vx, vy in ins:
                specs.append({"t": "prop", "kind": "tree", "x": (vx + wcx) * 0.5, "y": (vy + wcy) * 0.5, "rot": 0})
        elif district == "farmland" and len(wedge_poly) >= 3:
            ins = self._inset_polygon(wedge_poly, ring_w * 0.5 + 8.0)
            specs.append({"t": "terrain", "name": "Farmland", "pts": ins + [ins[0]]})
            specs.append({"t": "fence", "style": "Wood", "pts": ins + [ins[0]]})
        else:
            # Place rotated buildings hugging outer ring curve, inner ring curve, AND radial spokes!
            core_slot = (j * 2) if ring == 2 else (-1)
            self._populate_buildings_along_curve(
                s, rng, arc_pts, ring_w, (wcx, wcy), district, d_norm, p, all_road_segs, placed_polys, specs, core_slot_start=core_slot
            )
            if in_pts:
                in_rw = p["main_w"] if ring == 2 else p["side_w"]
                self._populate_buildings_along_curve(
                    s, rng, in_pts, in_rw, (wcx, wcy), district, d_norm, p, all_road_segs, placed_polys, specs
                )
            if sp_pts:
                self._populate_buildings_along_curve(
                    s, rng, sp_pts, sp_w, (wcx, wcy), district, d_norm, p, all_road_segs, placed_polys, specs
                )
            self._populate_buildings_along_curve(
                s, rng, sp_pts_r, p["side_w"], (wcx, wcy), district, d_norm, p, all_road_segs, placed_polys, specs
            )

        self._add_curved_street_clutter(rng, road_polylines, district, specs)
        return self._cache_block(cache_key, specs)

    # ---- Mode 2: Noise-Warped Organic Web Topology (Curved Suburbs, Rural, Timber, Industrial, Hybrid Metro)
    def _warped_node(self, s: Settlement, col: int, row: int) -> Tuple[float, float]:
        ck = (s.uid, col, row)
        cached = self._warped_node_cache.get(ck)
        if cached is not None:
            return cached
        p = self._style_params(s)
        bx = self._snap5(s.x) + col * p["bw"]
        by = self._snap5(s.y) + row * p["bh"]
        # Urban Metro keeps a compact structured downtown core (dist < 360 ft) that bends smoothly into curved suburbs!
        if s.style == "metro":
            dist = math.hypot(bx - s.x, by - s.y)
            t = max(0.0, min(1.0, (dist - 360.0) / 520.0))
            warp_mult = t * t * (3.0 - 2.0 * t)
        else:
            warp_mult = 1.0
        if warp_mult <= 0.0:
            res = (bx, by)
        else:
            # Smooth low-frequency terrain-flow displacement + per-node organic jitter
            s_off = self.seed + (s.uid % 997)
            fx = _fbm_2d(bx * 0.00105, by * 0.00105, s_off, octaves=2) * 2.0 - 1.0
            fy = _fbm_2d(bx * 0.00105, by * 0.00105, s_off + 313, octaves=2) * 2.0 - 1.0
            jrng = random.Random(mix(self.seed, s.uid, col, row, 421))
            jx = jrng.uniform(-1.0, 1.0) * p["node_jitter"]
            jy = jrng.uniform(-1.0, 1.0) * p["node_jitter"]
            res = (bx + (fx * p["flow_amp"] + jx) * warp_mult, by + (fy * p["flow_amp"] + jy) * warp_mult)
        if len(self._warped_node_cache) >= 32768:
            self._warped_node_cache.clear()
        self._warped_node_cache[ck] = res
        return res

    def _is_block_active(self, s: Settlement, col: int, row: int) -> bool:
        ck = (s.uid, col, row)
        cached = self._block_active_cache.get(ck)
        if cached is not None:
            return cached
        n00 = self._warped_node(s, col, row)
        n10 = self._warped_node(s, col + 1, row)
        n11 = self._warped_node(s, col + 1, row + 1)
        n01 = self._warped_node(s, col, row + 1)
        bcx = (n00[0] + n10[0] + n11[0] + n01[0]) * 0.25
        bcy = (n00[1] + n10[1] + n11[1] + n01[1]) * 0.25
        if self.is_water(bcx, bcy):
            res = False
        else:
            d = self._settlement_norm_dist(s, bcx, bcy)
            if d <= 0.92:
                res = True
            elif d <= 1.05:
                h = (mix(self.seed, s.uid, col, row, 71) & 0xFFFF) / 65535.0
                res = h < (1.05 - d) / 0.14
            else:
                res = False
        if len(self._block_active_cache) >= 32768:
            self._block_active_cache.clear()
        self._block_active_cache[ck] = res
        return res

    def _block_district(self, s: Settlement, col: int, row: int, bcx: float, bcy: float, d_norm: float) -> str:
        p = self._style_params(s)
        brng = random.Random(mix(self.seed, s.uid, col, row, 313))
        style = s.style or "suburban"
        dist_ft = math.hypot(bcx - s.x, bcy - s.y)

        if col == 0 and row == 0 and s.kind in ("city", "town") and style != "industrial":
            return "market_square" if self.genre == "Fantasy" else "park"
        if style == "rural":
            if dist_ft <= 360.0 and (row == 0 or col == 0):
                return "downtown"
            if brng.random() < 0.54:
                return "farmland"
            return "residential"
        if style == "timber":
            if dist_ft <= 360.0 and (row == 0 or col == 0):
                return "downtown"
            if brng.random() < 0.14:
                return "industrial"
            if brng.random() < 0.72:
                return "woodland"
            return "residential"
        if style == "industrial":
            if dist_ft <= 320.0 and row == 0:
                return "downtown"
            if brng.random() < 0.66:
                return "industrial"
            if brng.random() < 0.05:
                return "park"
            return "residential"
        if style == "suburban":
            if dist_ft <= 440.0 and row in (0, -1):
                return "downtown"
            if brng.random() < p["park_prob"]:
                return "park"
            if d_norm > 0.72 and brng.random() < 0.12:
                return "farmland"
            return "residential"
        # Urban Metro: compact core downtown + curving suburban rings outside
        if dist_ft <= (650.0 if s.kind == "city" else 420.0):
            if brng.random() < 0.08:
                return "park"
            return "downtown"
        art = p["arterial_every"]
        if s.kind == "city" and (col % art == 0 or row % art == 0) and d_norm < 0.72 and brng.random() < 0.22:
            return "downtown"
        if brng.random() < p["park_prob"]:
            return "park"
        if d_norm > 0.60 and brng.random() < p["ind_prob"]:
            return "industrial"
        return "residential"

    def _edge_exists(self, s: Settlement, is_horiz: bool, c: int, r: int, p: dict) -> bool:
        """Deterministically omit a small fraction of non-arterial cross-edges to form organic L-blocks & cul-de-sacs."""
        art = p["arterial_every"]
        if is_horiz:
            if r == 0 or r % art == 0 or (abs(c) <= 1 and abs(r) <= 1):
                return True
            a_top = self._is_block_active(s, c, r - 1)
            a_bot = self._is_block_active(s, c, r)
            if not (a_top and a_bot):
                return True  # Always keep outer perimeter road closed
        else:
            if c == 0 or c % art == 0 or (abs(c) <= 1 and abs(r) <= 1):
                return True
            a_left = self._is_block_active(s, c - 1, r)
            a_right = self._is_block_active(s, c, r)
            if not (a_left and a_right):
                return True
        h = (mix(self.seed, s.uid, 1 if is_horiz else 2, c, r, 557) & 0xFFFF) / 65535.0
        return h >= p["drop_prob"]

    def _get_block_specs(self, s: Settlement, col: int, row: int) -> List[dict]:
        """Deterministically generate one organic warped quad block with curved streets and rotated buildings."""
        cache_key = (s.uid, col, row)
        cached = self._block_cache.get(cache_key)
        if cached is not None:
            return cached

        if not self._is_block_active(s, col, row):
            # Just outside the town's edge, scatter organic farmland patches or wooded groves to blend into terrain!
            n00 = self._warped_node(s, col, row)
            n10 = self._warped_node(s, col + 1, row)
            n11 = self._warped_node(s, col + 1, row + 1)
            n01 = self._warped_node(s, col, row + 1)
            bcx = (n00[0] + n10[0] + n11[0] + n01[0]) * 0.25
            bcy = (n00[1] + n10[1] + n11[1] + n01[1]) * 0.25
            d_out = self._settlement_norm_dist(s, bcx, bcy)
            fringe_specs: List[dict] = []
            if 0.96 < d_out <= 1.24 and not self.is_water(bcx, bcy):
                frng = random.Random(mix(self.seed, s.uid, col, row, 949))
                if s.style in ("rural", "suburban") and frng.random() < 0.35:
                    ins = self._inset_polygon([n00, n10, n11, n01], 18.0)
                    fringe_specs.append({"t": "terrain", "name": "Farmland", "pts": ins + [ins[0]]})
                    fringe_specs.append({"t": "fence", "style": "Wood", "pts": ins + [ins[0]]})
                elif frng.random() < 0.45:
                    for _ in range(frng.randint(3, 6)):
                        u, v = frng.uniform(0.15, 0.85), frng.uniform(0.15, 0.85)
                        px = n00[0] * (1 - u) * (1 - v) + n10[0] * u * (1 - v) + n11[0] * u * v + n01[0] * (1 - u) * v
                        py = n00[1] * (1 - u) * (1 - v) + n10[1] * u * (1 - v) + n11[1] * u * v + n01[1] * (1 - u) * v
                        if not self.is_water(px, py):
                            fringe_specs.append({"t": "prop", "kind": "tree", "x": px, "y": py, "rot": 0})
            return self._cache_block(cache_key, fringe_specs)

        p = self._style_params(s)
        n00 = self._warped_node(s, col, row)
        n10 = self._warped_node(s, col + 1, row)
        n11 = self._warped_node(s, col + 1, row + 1)
        n01 = self._warped_node(s, col, row + 1)
        quad = [n00, n10, n11, n01]
        bcx = (n00[0] + n10[0] + n11[0] + n01[0]) * 0.25
        bcy = (n00[1] + n10[1] + n11[1] + n01[1]) * 0.25
        d_norm = self._settlement_norm_dist(s, bcx, bcy)
        district = self._block_district(s, col, row, bcx, bcy, d_norm)
        rng = random.Random(mix(self.seed, s.uid, col, row, 9091))

        art = p["arterial_every"]

        def _edge_bend(pa: Tuple[float, float], pb: Tuple[float, float]) -> float:
            if s.style == "metro":
                emx, emy = (pa[0] + pb[0]) * 0.5, (pa[1] + pb[1]) * 0.5
                if math.hypot(emx - s.x, emy - s.y) < 420.0:
                    return 0.0
            return p["edge_bend"]

        def _h_width(r_idx: int) -> float:
            return p["main_w"] if r_idx == 0 else (p["ave_w"] if r_idx % art == 0 else p["side_w"])

        def _v_width(c_idx: int) -> float:
            return p["ave_w"] if (c_idx == 0 or c_idx % art == 0) else p["side_w"]

        def _road_style(is_art: bool) -> str:
            if self.genre == "Western":
                return "Dirt"
            if self.genre == "Fantasy":
                return "Cobblestone" if (district in ("downtown", "market_square") or (is_art and d_norm < 0.45)) else "Dirt"
            return p["main_style"] if (is_art or district in ("downtown", "industrial")) else p["sec_style"]

        top_w, bot_w = _h_width(row), _h_width(row + 1)
        left_w, right_w = _v_width(col), _v_width(col + 1)

        has_top = self._edge_exists(s, True, col, row, p)
        has_bot = self._edge_exists(s, True, col, row + 1, p)
        has_left = self._edge_exists(s, False, col, row, p)
        has_right = self._edge_exists(s, False, col + 1, row, p)

        top_pts = self._curved_edge_pts(n00, n10, s.uid + 101, _edge_bend(n00, n10)) if has_top else []
        bot_pts = self._curved_edge_pts(n01, n11, s.uid + 101, _edge_bend(n01, n11)) if has_bot else []
        left_pts = self._curved_edge_pts(n00, n01, s.uid + 202, _edge_bend(n00, n01)) if has_left else []
        right_pts = self._curved_edge_pts(n10, n11, s.uid + 202, _edge_bend(n10, n11)) if has_right else []

        specs: List[dict] = []
        owned_roads: List[Tuple[List[Tuple[float, float]], float]] = []
        all_road_segs: List[Tuple[float, float, float, float, float]] = []

        # Canonical single ownership: Top & Left always owned; Bottom & Right only if neighbor block inactive
        if has_top:
            specs.append({"t": "road", "pts": top_pts, "width": top_w, "style": _road_style(row == 0 or row % art == 0)})
            owned_roads.append((top_pts, top_w))
            for pa, pb in zip(top_pts, top_pts[1:]):
                all_road_segs.append((pa[0], pa[1], pb[0], pb[1], top_w))
        if has_left:
            specs.append({"t": "road", "pts": left_pts, "width": left_w, "style": _road_style(col == 0 or col % art == 0)})
            owned_roads.append((left_pts, left_w))
            for pa, pb in zip(left_pts, left_pts[1:]):
                all_road_segs.append((pa[0], pa[1], pb[0], pb[1], left_w))
        if has_bot:
            if not self._is_block_active(s, col, row + 1):
                specs.append({"t": "road", "pts": bot_pts, "width": bot_w, "style": _road_style((row + 1) == 0 or (row + 1) % art == 0)})
                owned_roads.append((bot_pts, bot_w))
            for pa, pb in zip(bot_pts, bot_pts[1:]):
                all_road_segs.append((pa[0], pa[1], pb[0], pb[1], bot_w))
        if has_right:
            if not self._is_block_active(s, col + 1, row):
                specs.append({"t": "road", "pts": right_pts, "width": right_w, "style": _road_style((col + 1) == 0 or (col + 1) % art == 0)})
                owned_roads.append((right_pts, right_w))
            for pa, pb in zip(right_pts, right_pts[1:]):
                all_road_segs.append((pa[0], pa[1], pb[0], pb[1], right_w))

        # ---- District interior generation fitting the actual curved quad!
        placed_polys: List[Tuple[float, float, float, List[Tuple[float, float]]]] = []
        inset_quad = self._inset_polygon(quad, max(top_w, left_w) * 0.5 + 8.0)

        if district == "park":
            specs.append({"t": "terrain", "name": "Grass", "pts": inset_quad + [inset_quad[0]]})
            for vx, vy in inset_quad:
                specs.append({"t": "prop", "kind": "tree", "x": vx + (bcx - vx) * 0.28 + rng.uniform(-5, 5), "y": vy + (bcy - vy) * 0.28 + rng.uniform(-5, 5), "rot": 0})
            if self.zombies.get("overgrowth", True):
                specs.append({"t": "prop", "kind": "overgrowth", "x": bcx, "y": bcy, "rot": rng.choice((0, 90))})

        elif district == "market_square":
            specs.append({"t": "terrain", "name": "Sand", "pts": inset_quad + [inset_quad[0]]})
            specs.append({"t": "prop", "kind": "altar" if s.kind == "city" else "campfire", "x": bcx, "y": bcy, "rot": 0})
            for vx, vy in inset_quad:
                specs.append({"t": "prop", "kind": "tent", "x": (vx + bcx) * 0.5, "y": (vy + bcy) * 0.5, "rot": rng.choice((0, 90))})

        elif district == "farmland":
            specs.append({"t": "terrain", "name": "Farmland", "pts": inset_quad + [inset_quad[0]]})
            specs.append({"t": "fence", "style": "Wood", "pts": inset_quad + [inset_quad[0]]})
            if self.include_buildings and rng.random() < 0.55 and has_top:
                self._populate_buildings_along_curve(s, rng, top_pts, top_w, (bcx, bcy), "industrial", d_norm, p, all_road_segs, placed_polys, specs)
            for _ in range(3):
                u, v = rng.uniform(0.2, 0.8), rng.uniform(0.2, 0.8)
                tx = inset_quad[0][0] * (1 - u) * (1 - v) + inset_quad[1][0] * u * (1 - v) + inset_quad[2][0] * u * v + inset_quad[3][0] * (1 - u) * v
                ty = inset_quad[0][1] * (1 - u) * (1 - v) + inset_quad[1][1] * u * (1 - v) + inset_quad[2][1] * u * v + inset_quad[3][1] * (1 - u) * v
                specs.append({"t": "prop", "kind": "tree", "x": tx, "y": ty, "rot": 0})

        else:
            core_slots = [(-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (1, -1), (-1, 1), (1, 1)]
            core_idx = core_slots.index((col, row)) if (district == "downtown" and (col, row) in core_slots) else -1
            # Populate rotated buildings hugging curved Top & Bottom edges (plus Left/Right on wider blocks!)
            frontages = []
            if has_top:
                frontages.append((top_pts, top_w))
            if has_bot:
                frontages.append((bot_pts, bot_w))
            if has_left and district in ("downtown", "residential") and rng.random() < 0.55:
                frontages.append((left_pts, left_w))
            if has_right and district in ("downtown", "residential") and rng.random() < 0.55:
                frontages.append((right_pts, right_w))

            for fi, (fpts, fw) in enumerate(frontages):
                slot_start = (core_idx * 2 + fi) if (core_idx >= 0 and fi < 2) else -1
                self._populate_buildings_along_curve(
                    s, rng, fpts, fw, (bcx, bcy), district, d_norm, p, all_road_segs, placed_polys, specs, core_slot_start=slot_start
                )

            if district == "woodland":
                for _ in range(6):
                    u, v = rng.uniform(0.15, 0.85), rng.uniform(0.15, 0.85)
                    tx = inset_quad[0][0] * (1 - u) * (1 - v) + inset_quad[1][0] * u * (1 - v) + inset_quad[2][0] * u * v + inset_quad[3][0] * (1 - u) * v
                    ty = inset_quad[0][1] * (1 - u) * (1 - v) + inset_quad[1][1] * u * (1 - v) + inset_quad[2][1] * u * v + inset_quad[3][1] * (1 - u) * v
                    if not self.is_water(tx, ty) and not any(math.hypot(tx - ocx, ty - ocy) < obr + 6.0 for ocx, ocy, obr, _ in placed_polys):
                        specs.append({"t": "prop", "kind": "boulder" if rng.random() < 0.2 else "tree", "x": tx, "y": ty, "rot": 0})
            elif district == "residential" and rng.random() < p["fence_prob"]:
                # Organic mid-block dividing fence between front and back yards
                m_l = ((inset_quad[0][0] + inset_quad[3][0]) * 0.5, (inset_quad[0][1] + inset_quad[3][1]) * 0.5)
                m_r = ((inset_quad[1][0] + inset_quad[2][0]) * 0.5, (inset_quad[1][1] + inset_quad[2][1]) * 0.5)
                f_style = "Hedge" if (self.genre == "Fantasy" and rng.random() < 0.5) else "Wood"
                specs.append({"t": "fence", "style": f_style, "pts": [m_l, m_r]})

        self._add_curved_street_clutter(rng, owned_roads, district, specs)
        return self._cache_block(cache_key, specs)

    def _cache_block(self, key: Tuple[int, int, int], specs: List[dict]) -> Dict[Tuple[int, int], List[dict]]:
        """Store specs in bounded _block_cache (FIFO eviction above 6000 blocks so large towns never thrash)."""
        if len(self._block_cache) >= 6000:
            for old_k in list(self._block_cache.keys())[:800]:
                self._block_cache.pop(old_k, None)
        ch = float(self.CHUNK_FT)
        by_ch: Dict[Tuple[int, int], List[dict]] = {}
        for sp in specs:
            ax, ay = self._spec_anchor(sp)
            ck = (math.floor(ax / ch), math.floor(ay / ch))
            by_ch.setdefault(ck, []).append(sp)
        self._block_cache[key] = by_ch
        return by_ch

    def _spec_anchor(self, sp: dict) -> Tuple[float, float]:
        t = sp["t"]
        if t in ("road", "fence", "terrain"):
            pts = sp["pts"]
            return (sum(pt[0] for pt in pts) / len(pts), sum(pt[1] for pt in pts) / len(pts))
        if t == "building":
            return (sp["x"] + sp["w"] * 0.5, sp["y"] + sp["h"] * 0.5)
        return (sp["x"], sp["y"])

    def _plan_settlement_chunk(self, s: Settlement, cx: int, cy: int) -> List[dict]:
        """Return specs from settlement s owned by chunk (cx, cy), generated lazily in O(1)."""
        if s.kind == "farm":
            plan = self._settlement_plans.get(s.uid)
            if plan is None:
                plan = self._plan_farm(s, random.Random(mix(self.seed, s.uid, 5150)))
                self._settlement_plans[s.uid] = plan
            return list(plan["by_chunk"].get((cx, cy), []))

        ch = float(self.CHUNK_FT)
        x0, y0 = cx * ch, cy * ch
        x1, y1 = x0 + ch, y0 + ch
        ck = (cx, cy)
        out: List[dict] = []

        # Concentric Ring & Radial topology for "ring" counties (and Fantasy towns/villages!)
        use_ring = (s.style == "ring") or (self.genre == "Fantasy" and s.style in ("suburban", "ring"))
        if use_ring:
            chunk_cx, chunk_cy = x0 + ch * 0.5, y0 + ch * 0.5
            dist_c = math.hypot(chunk_cx - s.x, chunk_cy - s.y)
            r_min = max(0, int(math.floor((dist_c - 420.0 - 115.0) / 195.0)) + 1)
            r_max = max(1, int(math.ceil((dist_c + 420.0 - 115.0) / 195.0)) + 1)
            if dist_c < 380.0:
                r_min = 0
            ang_c = math.atan2(chunk_cy - s.y, chunk_cx - s.x)
            ang_offset = (s.uid % 360) * (math.pi / 180.0)
            for ring in range(r_min, r_max + 1):
                if ring == 0:
                    by_ch = self._get_ring_cell_specs(s, 0, 0)
                    hit = by_ch.get(ck)
                    if hit:
                        out.extend(hit)
                    continue
                n_sp = 6 * ring
                if dist_c < 450.0 or n_sp <= 18:
                    spokes = range(n_sp)
                else:
                    ang_span = min(math.pi, (450.0 / max(150.0, dist_c)) + 0.35)
                    rel = (ang_c - ang_offset) % math.tau
                    j_center = int(round(rel / math.tau * n_sp))
                    j_half = max(2, int(math.ceil(ang_span / math.tau * n_sp)))
                    spokes = range(j_center - j_half, j_center + j_half + 1)
                seen_j: Set[int] = set()
                for j_raw in spokes:
                    j = j_raw % n_sp
                    if j in seen_j:
                        continue
                    seen_j.add(j)
                    by_ch = self._get_ring_cell_specs(s, ring, j)
                    hit = by_ch.get(ck)
                    if hit:
                        out.extend(hit)
            return out

        # Noise-Warped Organic Web topology (expand search margin by warp amplitude so curved blocks near borders never miss)
        p = self._style_params(s)
        bw, bh = p["bw"], p["bh"]
        ox, oy = self._snap5(s.x), self._snap5(s.y)
        margin = p["flow_amp"] + p["node_jitter"] + 80.0

        c0 = math.floor((x0 - ox - margin) / bw)
        c1 = math.floor((x1 - ox + margin) / bw)
        r0 = math.floor((y0 - oy - margin) / bh)
        r1 = math.floor((y1 - oy + margin) / bh)

        for col in range(c0, c1 + 1):
            for row in range(r0, r1 + 1):
                by_ch = self._get_block_specs(s, col, row)
                hit = by_ch.get(ck)
                if hit:
                    out.extend(hit)
        return out

    def settlement_bboxes_in_rect(
        self, x0: float, y0: float, x1: float, y1: float
    ) -> List[Tuple[float, float, float, float]]:
        """Return urban bounding boxes of settlements overlapping (x0, y0, x1, y1)."""
        out: List[Tuple[float, float, float, float]] = []
        for s in self.all_settlements():
            if s.kind == "farm":
                continue
            bb = s.bbox()
            if overlaps(bb, x0, y0, x1, y1):
                out.append(bb)
        return out

    def settlement_cutout_polys_in_rect(
        self, x0: float, y0: float, x1: float, y1: float
    ) -> List[List[Tuple[float, float]]]:
        """Return organic urban polygons overlapping (x0, y0, x1, y1) for clean highway clipping."""
        out: List[List[Tuple[float, float]]] = []
        for s in self.all_settlements():
            if s.kind == "farm":
                continue
            if overlaps(s.bbox(), x0, y0, x1, y1):
                out.append(self.settlement_footprint_poly(s, segments=24))
        return out

    def plan_chunk(self, cx: int, cy: int) -> List[dict]:
        """Emit deterministic County-styled town/city blocks owned by chunk (cx, cy) plus wilderness props."""
        with self._plan_lock:
            return self._plan_chunk_unlocked(cx, cy)

    def _plan_chunk_unlocked(self, cx: int, cy: int) -> List[dict]:
        ch = float(self.CHUNK_FT)
        x0, y0 = cx * ch, cy * ch
        x1, y1 = x0 + ch, y0 + ch
        chunk_cx, chunk_cy = x0 + ch * 0.5, y0 + ch * 0.5
        rng = random.Random(mix(self.seed, cx, cy, 9001))

        specs: List[dict] = []
        in_urban = False

        for s in self.all_settlements():
            bb = s.bbox()
            if not overlaps(bb, x0 - ch, y0 - ch, x1 + ch, y1 + ch):
                continue
            items = self._plan_settlement_chunk(s, cx, cy)
            if items:
                specs.extend(items)
            if s.kind != "farm" and self._settlement_norm_dist(s, chunk_cx, chunk_cy) <= 1.06:
                in_urban = True
            elif s.kind == "farm" and math.hypot(chunk_cx - s.x, chunk_cy - s.y) <= 220.0:
                in_urban = True

        if not in_urban:
            hw_segs: List[Tuple[float, float, float, float, float]] = []
            for road in self.roads_in_rect(x0 - 60.0, y0 - 60.0, x1 + 60.0, y1 + 60.0):
                rw = float(road.get("width", 26.0))
                pts = road.get("pts", [])
                for p0, p1 in zip(pts, pts[1:]):
                    hw_segs.append((p0[0], p0[1], p1[0], p1[1], rw))

            prop_count = 4 + self.density * 3
            for _ in range(prop_count):
                px = rng.uniform(x0 + 10.0, x1 - 10.0)
                py = rng.uniform(y0 + 10.0, y1 - 10.0)
                if self.is_water(px, py):
                    continue
                if any(_dist_point_to_segment(px, py, ax, ay, bx, by) < rw * 0.5 + 14.0 for ax, ay, bx, by, rw in hw_segs):
                    continue
                biome = self.biome_at(px, py)
                kind = "tree" if biome in ("Forest", "Grassland", "Marsh") else "rock"
                specs.append({
                    "t": "prop",
                    "kind": kind,
                    "x": px,
                    "y": py,
                    "w": 10.0,
                    "h": 10.0,
                    "rot": 0,
                })

        return specs

    @staticmethod
    def _segment_intersects_rect(
        ax: float,
        ay: float,
        bx: float,
        by: float,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
    ) -> bool:
        if max(ax, bx) < x0 or min(ax, bx) > x1 or max(ay, by) < y0 or min(ay, by) > y1:
            return False
        if (x0 <= ax <= x1 and y0 <= ay <= y1) or (x0 <= bx <= x1 and y0 <= by <= y1):
            return True
        cx, cy = (x0 + x1) * 0.5, (y0 + y1) * 0.5
        half_r = math.hypot(x1 - x0, y1 - y0) * 0.5
        return _dist_point_to_segment(cx, cy, ax, ay, bx, by) <= half_r


World = WorldGen


# ----------------------------------------------------------------------------- procedural dungeon generator
def generate_dungeon(
    seed: int = 1,
    rooms: int = 10,
    room_min_ft: float = 20,
    room_max_ft: float = 45,
    genre: str = "fantasy",
):
    """Generate a complete multi-room dungeon with corridors, doors, walls, props, and encounters (in feet)."""
    rng = random.Random(mix(int(seed), int(rooms), 777))
    g = GENRE_DATA[_normalize_genre(genre)]
    specs: List[dict] = []
    placed: List[Tuple[float, float, float, float]] = []

    def snap5(v: float) -> float:
        return round(v / 5.0) * 5.0

    for _ in range(rooms * 8):
        if len(placed) >= rooms:
            break
        rw = snap5(rng.uniform(room_min_ft, room_max_ft))
        rh = snap5(rng.uniform(room_min_ft, room_max_ft))
        if not placed:
            rx, ry = -rw / 2.0, -rh / 2.0
        else:
            px, py, pw, ph = rng.choice(placed)
            angle = rng.uniform(0, 2 * math.pi)
            dist = rng.uniform(55.0, 95.0)
            rx = snap5(px + pw / 2.0 + math.cos(angle) * dist - rw / 2.0)
            ry = snap5(py + ph / 2.0 + math.sin(angle) * dist - rh / 2.0)
        if any(
            not (rx + rw + 15 <= ox or rx >= ox + ow + 15 or ry + rh + 15 <= oy or ry >= oy + oh + 15)
            for ox, oy, ow, oh in placed
        ):
            continue
        placed.append((rx, ry, rw, rh))

    corridors: List[Tuple[float, float, float, float]] = []
    for i in range(1, len(placed)):
        bx, by, bw, bh = placed[i]
        best_j = min(
            range(i),
            key=lambda j: math.hypot(
                (placed[j][0] + placed[j][2] / 2) - (bx + bw / 2),
                (placed[j][1] + placed[j][3] / 2) - (by + bh / 2),
            ),
        )
        ax, ay, aw, ah = placed[best_j]
        c1x, c1y = snap5(ax + aw / 2.0), snap5(ay + ah / 2.0)
        c2x, c2y = snap5(bx + bw / 2.0), snap5(by + bh / 2.0)
        cw = 10.0
        hx0, hx1 = min(c1x, c2x) - cw / 2.0, max(c1x, c2x) + cw / 2.0
        corridors.append((hx0, c1y - cw / 2.0, hx1 - hx0, cw))
        vy0, vy1 = min(c1y, c2y) - cw / 2.0, max(c1y, c2y) + cw / 2.0
        corridors.append((c2x - cw / 2.0, vy0, cw, vy1 - vy0))

    for cx, cy, cw, ch in corridors:
        specs.append({
            "t": "terrain",
            "name": "Rock",
            "pts": [(cx, cy), (cx + cw, cy), (cx + cw, cy + ch), (cx, cy + ch), (cx, cy)],
        })
    for rx, ry, rw, rh in placed:
        specs.append({
            "t": "terrain",
            "name": "Rock",
            "pts": [(rx, ry), (rx + rw, ry), (rx + rw, ry + rh), (rx, ry + rh), (rx, ry)],
        })

    def point_in_corridor(px: float, py: float) -> bool:
        for cx, cy, cw, ch in corridors:
            if cx - 1.0 <= px <= cx + cw + 1.0 and cy - 1.0 <= py <= cy + ch + 1.0:
                return True
        return False

    for idx, (rx, ry, rw, rh) in enumerate(placed):
        edges = [
            [(rx + k * 5.0, ry, rx + (k + 1) * 5.0, ry) for k in range(int(rw // 5))],
            [(rx + rw, ry + k * 5.0, rx + rw, ry + (k + 1) * 5.0) for k in range(int(rh // 5))],
            [(rx + k * 5.0, ry + rh, rx + (k + 1) * 5.0, ry + rh) for k in range(int(rw // 5))],
            [(rx, ry + k * 5.0, rx, ry + (k + 1) * 5.0) for k in range(int(rh // 5))],
        ]
        for segs in edges:
            door_placed_on_edge = False
            for x1, y1, x2, y2 in segs:
                mx, my = (x1 + x2) / 2.0, (y1 + y2) / 2.0
                if point_in_corridor(mx, my):
                    if not door_placed_on_edge:
                        specs.append({
                            "t": "doorwall",
                            "pts": [(x1, y1), (x2, y2)],
                            "is_door": True,
                            "is_open": False,
                        })
                        door_placed_on_edge = True
                else:
                    specs.append({
                        "t": "doorwall",
                        "pts": [(x1, y1), (x2, y2)],
                        "is_door": False,
                        "is_open": False,
                    })

        if idx == 0:
            specs.append({"t": "prop", "kind": "brazier", "x": rx + 4.0, "y": ry + 4.0, "rot": 0})
            specs.append({"t": "prop", "kind": "brazier", "x": rx + rw - 4.0, "y": ry + 4.0, "rot": 0})
            continue

        theme = rng.choice(["shrine", "barracks", "crypt", "armory", "chamber"])
        if theme == "shrine":
            specs.append({"t": "prop", "kind": "altar", "x": rx + rw / 2.0, "y": ry + rh / 2.0, "rot": 0})
            specs.append({"t": "prop", "kind": "brazier", "x": rx + 5.0, "y": ry + 5.0, "rot": 0})
            specs.append({"t": "prop", "kind": "brazier", "x": rx + rw - 5.0, "y": ry + rh - 5.0, "rot": 0})
        elif theme == "barracks":
            specs.append({"t": "prop", "kind": "table", "x": rx + rw / 2.0, "y": ry + rh / 2.0, "rot": 0})
            specs.append({"t": "prop", "kind": "bed", "x": rx + 4.5, "y": ry + 5.0, "rot": 0})
            specs.append({"t": "prop", "kind": "bed", "x": rx + rw - 4.5, "y": ry + 5.0, "rot": 0})
        elif theme == "armory":
            specs.append({"t": "prop", "kind": "crate", "x": rx + 5.0, "y": ry + 5.0, "rot": 0})
            specs.append({"t": "prop", "kind": "crate", "x": rx + 11.0, "y": ry + 5.0, "rot": 15})
            specs.append({"t": "prop", "kind": "chest", "x": rx + rw - 5.0, "y": ry + rh - 4.5, "rot": 0})
        elif theme == "crypt":
            specs.append({"t": "prop", "kind": "chest", "x": rx + rw / 2.0, "y": ry + rh / 2.0, "rot": 0})
            if rw >= 30 and rh >= 30:
                for px in (rx + 8.0, rx + rw - 8.0):
                    for py in (ry + 8.0, ry + rh - 8.0):
                        specs.append({"t": "prop", "kind": "pillar", "x": px, "y": py, "rot": 0})
        else:
            specs.append({"t": "prop", "kind": "rubble", "x": rx + rw * 0.35, "y": ry + rh * 0.6, "rot": rng.uniform(0, 360)})

        enemy_table = g["enemies"]
        for _ in range(rng.randint(1, 3)):
            ex = snap5(rx + rng.uniform(6.0, max(7.0, rw - 6.0)))
            ey = snap5(ry + rng.uniform(6.0, max(7.0, rh - 6.0)))
            r, acc, ekind = rng.random(), 0.0, enemy_table[-1][0]
            for ename, wgt in enemy_table:
                acc += wgt
                if r < acc:
                    ekind = ename
                    break
            specs.append({"t": "token", "kind": ekind, "x": ex, "y": ey})

    def point_in_any_area(px: float, py: float) -> bool:
        for rx, ry, rw, rh in placed:
            if rx - 0.5 <= px <= rx + rw + 0.5 and ry - 0.5 <= py <= ry + rh + 0.5:
                return True
        for cx, cy, cw, ch in corridors:
            if cx - 0.5 <= px <= cx + cw + 0.5 and cy - 0.5 <= py <= cy + ch + 0.5:
                return True
        return False

    for cx, cy, cw, ch in corridors:
        edges = [
            [(cx + k * 5.0, cy, cx + (k + 1) * 5.0, cy) for k in range(int(cw // 5))],
            [(cx + cw, cy + k * 5.0, cx + cw, cy + (k + 1) * 5.0) for k in range(int(ch // 5))],
            [(cx + k * 5.0, cy + ch, cx + (k + 1) * 5.0, cy + ch) for k in range(int(cw // 5))],
            [(cx, cy + k * 5.0, cx, cy + (k + 1) * 5.0) for k in range(int(ch // 5))],
        ]
        for segs in edges:
            for x1, y1, x2, y2 in segs:
                mx, my = (x1 + x2) / 2.0, (y1 + y2) / 2.0
                nx, ny = -(y2 - y1) * 0.4, (x2 - x1) * 0.4
                if not (point_in_any_area(mx + nx, my + ny) and point_in_any_area(mx - nx, my - ny)):
                    specs.append({
                        "t": "doorwall",
                        "pts": [(x1, y1), (x2, y2)],
                        "is_door": False,
                        "is_open": False,
                    })

    start_room = placed[0] if placed else (-15, -15, 30, 30)
    return specs, (start_room[0] + start_room[2] / 2.0, start_room[1] + start_room[3] / 2.0)

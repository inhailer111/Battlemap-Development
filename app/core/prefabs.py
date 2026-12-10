import copy
import json
import math
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from core.config import CELL, UNITS_PER_FT
from core.paths import seed_data_dir


def _slugify(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "_", (name or "prefab").strip()).strip("_").lower()
    return (s[:40] or "prefab")


def _rotate_xy(x: float, y: float, rot_deg: float) -> Tuple[float, float]:
    a = rot_deg % 360.0
    if abs(a) < 1e-6:
        return x, y
    if abs(a - 90.0) < 1e-6:
        return -y, x
    if abs(a - 180.0) < 1e-6:
        return -x, -y
    if abs(a - 270.0) < 1e-6:
        return y, -x
    rad = math.radians(a)
    c, s = math.cos(rad), math.sin(rad)
    return x * c - y * s, x * s + y * c


def _starter_prefabs() -> Dict[str, dict]:
    """Built-in starter prefabs (in scene units, centered at 0,0) for instant map authoring."""
    k = UNITS_PER_FT
    # 1. Fortified Safehouse (40x30 ft)
    bw, bh = 40.0 * k, 30.0 * k
    safehouse = {
        "name": "Fortified Safehouse",
        "category": "Buildings",
        "description": "Barricaded 40x30 ft house with reinforced doors (18/15 HP), windows (5 HP), beds, table & supplies.",
        "width": bw,
        "height": bh,
        "items": [
            {"type": "building", "kind": "house", "label": "Safehouse", "zone": "residential",
             "angle": 0.0, "w": bw, "h": bh, "interior_done": True, "x": -bw / 2, "y": -bh / 2},
            # Front fortified door (18 HP) & rear exit door (15 HP)
            {"type": "doorwall", "kind": "door", "is_door": True, "is_open": False, "hp_max": 18, "hp_cur": 18,
             "x": 0.0, "y": 0.0, "pts": [[-2.5 * k, bh / 2 - 4], [2.5 * k, bh / 2 - 4]]},
            {"type": "doorwall", "kind": "door", "is_door": True, "is_open": False, "hp_max": 15, "hp_cur": 15,
             "x": 0.0, "y": 0.0, "pts": [[6.0 * k, -bh / 2 + 4], [10.0 * k, -bh / 2 + 4]]},
            # Side windows (5 HP)
            {"type": "doorwall", "kind": "window", "is_door": False, "is_open": False, "hp_max": 5, "hp_cur": 5,
             "x": 0.0, "y": 0.0, "pts": [[-bw / 2 + 4, -3 * k], [-bw / 2 + 4, 3 * k]]},
            {"type": "doorwall", "kind": "window", "is_door": False, "is_open": False, "hp_max": 5, "hp_cur": 5,
             "x": 0.0, "y": 0.0, "pts": [[bw / 2 - 4, -3 * k], [bw / 2 - 4, 3 * k]]},
            # Interior divider wall + door
            {"type": "doorwall", "kind": "wall", "is_door": False, "is_open": False,
             "x": 0.0, "y": 0.0, "pts": [[0.0, -bh / 2 + 4], [0.0, 2.0 * k]]},
            {"type": "doorwall", "kind": "door", "is_door": True, "is_open": False, "hp_max": 8, "hp_cur": 8,
             "x": 0.0, "y": 0.0, "pts": [[0.0, 2.0 * k], [0.0, 6.0 * k]]},
            # Furniture & exterior barricade
            {"type": "prop", "kind": "table", "w": 8 * k, "h": 5 * k, "rot": 0, "x": -14 * k, "y": 2 * k},
            {"type": "prop", "kind": "bed", "w": 4.5 * k, "h": 7 * k, "rot": 0, "x": 8 * k, "y": -11 * k},
            {"type": "prop", "kind": "bed", "w": 4.5 * k, "h": 7 * k, "rot": 0, "x": 14 * k, "y": -11 * k},
            {"type": "prop", "kind": "chest", "w": 4.5 * k, "h": 3 * k, "rot": 0, "x": -15 * k, "y": -11 * k},
            {"type": "prop", "kind": "crate", "w": 6 * k, "h": 6 * k, "rot": 0, "x": 10 * k, "y": 6 * k},
            {"type": "prop", "kind": "barricade", "w": 12 * k, "h": 3.5 * k, "rot": 0, "x": -6 * k, "y": bh / 2 + 2.5 * k},
        ],
    }

    # 2. Military Checkpoint / Roadblock (45x25 ft)
    roadblock = {
        "name": "Military Roadblock",
        "category": "Encounters",
        "description": "Fortified highway checkpoint with 18 HP barricades, wrecked car, crates, and comms terminal.",
        "width": 45.0 * k,
        "height": 25.0 * k,
        "items": [
            {"type": "fence", "style": "Stone wall", "width": 1, "hp_max": 18, "hp_cur": 18,
             "x": 0.0, "y": 0.0, "pts": [[-20 * k, -4 * k], [-4 * k, -4 * k]]},
            {"type": "fence", "style": "Stone wall", "width": 1, "hp_max": 18, "hp_cur": 18,
             "x": 0.0, "y": 0.0, "pts": [[4 * k, -4 * k], [20 * k, -4 * k]]},
            {"type": "prop", "kind": "barricade", "w": 12 * k, "h": 3.5 * k, "rot": 0, "x": -6 * k, "y": -6 * k},
            {"type": "prop", "kind": "wreck", "w": 15 * k, "h": 6.5 * k, "rot": 25, "x": -18 * k, "y": 3 * k},
            {"type": "prop", "kind": "crate", "w": 7 * k, "h": 7 * k, "rot": 0, "x": 10 * k, "y": 2 * k},
            {"type": "prop", "kind": "tent", "w": 10 * k, "h": 10 * k, "rot": 0, "x": 11 * k, "y": -14 * k},
            {"type": "prop", "kind": "terminal", "w": 6 * k, "h": 4 * k, "rot": 0, "x": -12 * k, "y": -11 * k},
        ],
    }

    # 3. Field Triage Clinic (45x32 ft)
    cw, ch = 45.0 * k, 32.0 * k
    clinic = {
        "name": "Field Triage Clinic",
        "category": "Buildings",
        "description": "Furnished medical clinic with reception, exam beds, shelves, supply chest & 15 HP front door.",
        "width": cw,
        "height": ch,
        "items": [
            {"type": "building", "kind": "clinic", "label": "Triage Clinic", "zone": "medical",
             "angle": 0.0, "w": cw, "h": ch, "interior_done": True, "x": -cw / 2, "y": -ch / 2},
            {"type": "doorwall", "kind": "door", "is_door": True, "is_open": False, "hp_max": 15, "hp_cur": 15,
             "x": 0.0, "y": 0.0, "pts": [[-2.5 * k, ch / 2 - 4], [2.5 * k, ch / 2 - 4]]},
            {"type": "doorwall", "kind": "wall", "is_door": False, "is_open": False,
             "x": 0.0, "y": 0.0, "pts": [[-cw / 2 + 4, 4 * k], [-3 * k, 4 * k]]},
            {"type": "doorwall", "kind": "door", "is_door": True, "is_open": False, "hp_max": 8, "hp_cur": 8,
             "x": 0.0, "y": 0.0, "pts": [[-3 * k, 4 * k], [3 * k, 4 * k]]},
            {"type": "doorwall", "kind": "wall", "is_door": False, "is_open": False,
             "x": 0.0, "y": 0.0, "pts": [[3 * k, 4 * k], [cw / 2 - 4, 4 * k]]},
            {"type": "prop", "kind": "counter", "w": 12 * k, "h": 3.5 * k, "rot": 0, "x": -18 * k, "y": 8 * k},
            {"type": "prop", "kind": "terminal", "w": 6 * k, "h": 4 * k, "rot": 0, "x": -15 * k, "y": 7.5 * k},
            {"type": "prop", "kind": "bed", "w": 4.5 * k, "h": 7 * k, "rot": 90, "x": -16 * k, "y": -11 * k},
            {"type": "prop", "kind": "bed", "w": 4.5 * k, "h": 7 * k, "rot": 90, "x": -16 * k, "y": -3 * k},
            {"type": "prop", "kind": "shelf", "w": 8 * k, "h": 2.5 * k, "rot": 0, "x": 8 * k, "y": -12 * k},
            {"type": "prop", "kind": "shelf", "w": 8 * k, "h": 2.5 * k, "rot": 0, "x": 8 * k, "y": -6 * k},
            {"type": "prop", "kind": "chest", "w": 4.5 * k, "h": 3 * k, "rot": 0, "x": 14 * k, "y": -1 * k},
        ],
    }

    return {
        "fortified_safehouse.json": safehouse,
        "military_roadblock.json": roadblock,
        "field_triage_clinic.json": clinic,
    }


class PrefabLibrary:
    """Persistent reusable Prefab / Room Stamp library stored as JSON files in prefabs/."""

    def __init__(self, base_dir: Optional[str] = None):
        self.base_dir = Path(base_dir) if base_dir is not None else seed_data_dir("prefabs")
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.ensure_starters()

    def ensure_starters(self):
        for fname, data in _starter_prefabs().items():
            target = self.base_dir / fname
            if not target.exists():
                try:
                    with open(target, "w", encoding="utf-8") as f:
                        json.dump(data, f, indent=2)
                except OSError:
                    pass

    def list_prefabs(self) -> List[dict]:
        out = []
        if not self.base_dir.exists():
            return out
        for p in sorted(self.base_dir.glob("*.json")):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    d = json.load(f)
                if isinstance(d, dict) and isinstance(d.get("items"), list):
                    d["_file"] = str(p)
                    out.append(d)
            except Exception:
                continue
        out.sort(key=lambda d: (str(d.get("category", "")), str(d.get("name", "")).lower()))
        return out

    def save_prefab(self, prefab: dict) -> dict:
        rec = copy.deepcopy(prefab)
        rec.pop("_file", None)
        name = str(rec.get("name") or "Custom Prefab").strip() or "Custom Prefab"
        rec["name"] = name
        rec.setdefault("category", "Custom")
        target = self.base_dir / f"{_slugify(name)}.json"
        with open(target, "w", encoding="utf-8") as f:
            json.dump(rec, f, indent=2)
        rec["_file"] = str(target)
        return rec

    def delete_prefab(self, prefab: dict) -> bool:
        fpath = prefab.get("_file")
        if fpath and Path(fpath).exists():
            try:
                Path(fpath).unlink()
                return True
            except OSError:
                return False
        return False


def extract_prefab_from_items(items, name: str, category: str = "Custom", description: str = "") -> Optional[dict]:
    """Serialize selected canvas items relative to their combined bounding-box center."""
    valid = [it for it in items if hasattr(it, "to_dict")]
    if not valid:
        return None
    min_x = min(it.sceneBoundingRect().left() for it in valid)
    min_y = min(it.sceneBoundingRect().top() for it in valid)
    max_x = max(it.sceneBoundingRect().right() for it in valid)
    max_y = max(it.sceneBoundingRect().bottom() for it in valid)
    cx, cy = (min_x + max_x) * 0.5, (min_y + max_y) * 0.5

    rel_items = []
    for it in valid:
        d = copy.deepcopy(it.to_dict())
        d.pop("floor", None)
        if "pts" in d and isinstance(d["pts"], list):
            ox, oy = float(d.get("x", 0.0)), float(d.get("y", 0.0))
            d["pts"] = [[px + ox - cx, py + oy - cy] for px, py in d["pts"]]
            d["x"], d["y"] = 0.0, 0.0
        else:
            d["x"] = float(d.get("x", 0.0)) - cx
            d["y"] = float(d.get("y", 0.0)) - cy
        rel_items.append(d)

    return {
        "name": name.strip() or "Custom Prefab",
        "category": category or "Custom",
        "description": description or f"{len(rel_items)} items",
        "width": max(CELL, round(max_x - min_x, 1)),
        "height": max(CELL, round(max_y - min_y, 1)),
        "items": rel_items,
    }


def instantiate_prefab_items(prefab: dict, target_x: float, target_y: float, rot_deg: float = 0.0, floor: str = "1F"):
    """Instantiate a prefab dict into live QGraphicsItems positioned at (target_x, target_y) rotated by rot_deg."""
    from map_canvas.canvas_items import item_from_dict

    out = []
    rot = float(rot_deg or 0.0) % 360.0
    for raw in prefab.get("items", []):
        d = copy.deepcopy(raw)
        t = d.get("type")
        d["floor"] = floor

        if "pts" in d and isinstance(d["pts"], list):
            ox, oy = float(d.get("x", 0.0)), float(d.get("y", 0.0))
            new_pts = []
            for px, py in d["pts"]:
                rx, ry = _rotate_xy(px + ox, py + oy, rot)
                new_pts.append([rx + target_x, ry + target_y])
            d["pts"] = new_pts
            d["x"], d["y"] = 0.0, 0.0

        elif t in ("building", "prop"):
            w, h = float(d.get("w", CELL)), float(d.get("h", CELL))
            icx = float(d.get("x", 0.0)) + w * 0.5
            icy = float(d.get("y", 0.0)) + h * 0.5
            rx, ry = _rotate_xy(icx, icy, rot)
            d["x"] = target_x + rx - w * 0.5
            d["y"] = target_y + ry - h * 0.5
            if t == "building":
                d["angle"] = (float(d.get("angle", 0.0)) + rot) % 360.0
            else:
                d["rot"] = (float(d.get("rot", 0.0)) + rot) % 360.0

        elif t == "token":
            sz = float(d.get("size", 1)) * CELL
            icx = float(d.get("x", 0.0)) + sz * 0.5
            icy = float(d.get("y", 0.0)) + sz * 0.5
            rx, ry = _rotate_xy(icx, icy, rot)
            d["x"] = target_x + rx - sz * 0.5
            d["y"] = target_y + ry - sz * 0.5

        else:
            rx, ry = _rotate_xy(float(d.get("x", 0.0)), float(d.get("y", 0.0)), rot)
            d["x"] = target_x + rx
            d["y"] = target_y + ry

        out.append(item_from_dict(d))
    return out

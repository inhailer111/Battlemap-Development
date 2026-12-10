import copy
import datetime
import json
import re
import uuid
from pathlib import Path
from typing import Dict, List, Optional
from core.paths import data_path


LAYOUT_LABELS = {
    "contagion": "Contagion",
    "dnd5e": "D&D 5e (SRD 5.1)",
    "opr": "One-Page Wargame (OPR Style)",
    "pf2e": "Pathfinder 2e (ORC)",
    "brp": "BRP / d100 Horror (ORC)",
    "generic": "Generic Wargame / Freeform",
}


def _slugify(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "_", (name or "character").strip()).strip("_").lower()
    return (s[:36] or "character")


class CharacterLibrary:
    """Persistent per-TTRPG character roster stored as individual JSON files under characters/<layout>/."""

    def __init__(self, base_dir: Optional[str] = None):
        self.base_dir = Path(base_dir) if base_dir is not None else data_path("characters")
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def _dir_for_layout(self, layout: str) -> Path:
        safe = re.sub(r"[^a-z0-9_-]", "", str(layout or "generic").lower()) or "generic"
        d = self.base_dir / safe
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _find_path(self, char_id: str) -> Optional[Path]:
        if not char_id:
            return None
        for p in self.base_dir.rglob("*.json"):
            if p.stem.endswith(f"_{char_id}") or p.stem == char_id:
                return p
            try:
                with open(p, "r", encoding="utf-8") as f:
                    d = json.load(f)
                if d.get("id") == char_id:
                    return p
            except Exception:
                continue
        return None

    def save_character(self, record: dict) -> dict:
        rec = copy.deepcopy(record)
        now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
        cid = str(rec.get("id") or uuid.uuid4().hex[:10])
        rec["id"] = cid
        rec["name"] = str(rec.get("name") or rec.get("sheet", {}).get("concept") or "Unnamed").strip() or "Unnamed"
        rec["layout"] = str(rec.get("layout") or rec.get("sheet", {}).get("_layout") or "generic")
        rec["ruleset"] = str(rec.get("ruleset") or LAYOUT_LABELS.get(rec["layout"], "Generic Wargame / Freeform"))
        rec["initials"] = str(rec.get("initials") or "").strip()[:3]
        rec["color"] = str(rec.get("color") or "#3b82f6")
        rec["image_path"] = str(rec.get("image_path") or "")
        rec["approved"] = bool(rec.get("approved", True))
        rec["created_by"] = str(rec.get("created_by") or "dm")
        rec.setdefault("created_at", now)
        rec["updated_at"] = now

        # Remove old file if name or layout changed
        old = self._find_path(cid)
        folder = self._dir_for_layout(rec["layout"])
        target = folder / f"{_slugify(rec['name'])}_{cid}.json"
        if old is not None and old != target:
            try:
                old.unlink()
            except OSError:
                pass

        with open(target, "w", encoding="utf-8") as f:
            json.dump(rec, f, indent=2)
        return rec

    def load_character(self, char_id: str) -> Optional[dict]:
        p = self._find_path(char_id)
        if p is None or not p.exists():
            return None
        try:
            with open(p, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None

    def list_characters(self, layout: Optional[str] = None, include_pending: bool = True) -> List[dict]:
        out: List[dict] = []
        search_root = self._dir_for_layout(layout) if layout else self.base_dir
        if not search_root.exists():
            return out
        for p in search_root.rglob("*.json"):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    rec = json.load(f)
                if not isinstance(rec, dict) or "id" not in rec:
                    continue
                if not include_pending and not rec.get("approved", True):
                    continue
                out.append(rec)
            except Exception:
                continue
        out.sort(key=lambda r: (bool(r.get("approved", True)), str(r.get("layout", "")), str(r.get("name", "")).lower()))
        return out

    def approve_character(self, char_id: str) -> Optional[dict]:
        rec = self.load_character(char_id)
        if rec is None:
            return None
        rec["approved"] = True
        return self.save_character(rec)

    def delete_character(self, char_id: str) -> bool:
        p = self._find_path(char_id)
        if p is not None and p.exists():
            try:
                p.unlink()
                return True
            except OSError:
                return False
        return False

    def duplicate_character(self, char_id: str) -> Optional[dict]:
        rec = self.load_character(char_id)
        if rec is None:
            return None
        dup = copy.deepcopy(rec)
        dup.pop("id", None)
        dup.pop("created_at", None)
        dup["name"] = f"{rec.get('name', 'Character')} (Copy)"
        if isinstance(dup.get("sheet"), dict):
            dup["sheet"]["concept"] = dup["name"]
        dup["approved"] = True
        return self.save_character(dup)

    def summary_line(self, rec: dict) -> str:
        """Human-readable one-line summary for roster lists."""
        layout = rec.get("layout", "generic")
        s = rec.get("sheet", {}) or {}
        if layout == "contagion":
            st = s.get("stats", {})
            return f"{s.get('job', 'Survivor')} · Tier {s.get('starting_tier', 2)} · HP {s.get('hp_cur', 12)} · B{st.get('brawn',0):+d}/A{st.get('agility',0):+d}/W{st.get('wits',0):+d}/G{st.get('grit',0):+d}"
        if layout == "dnd5e":
            return f"Lv {s.get('level', 1)} {s.get('class_name', 'Adventurer')} ({s.get('background', '')}) · AC {s.get('ac', 14)} · HP {s.get('hp_cur', 12)}/{s.get('hp_max', 12)}"
        if layout == "opr":
            return f"Models {s.get('models_cur', 5)}/{s.get('models_max', 5)} · Qua {s.get('quality', 4)}+ · Def {s.get('defense', 4)}+ · Tough {s.get('tough', 1)}"
        if layout == "pf2e":
            return f"Lv {s.get('level', 1)} {s.get('ancestry', 'Human')} {s.get('class_name', 'Hero')} · AC {s.get('ac', 17)} · HP {s.get('hp_cur', 19)}/{s.get('hp_max', 19)}"
        if layout == "brp":
            return f"{s.get('occupation', 'Investigator')} · HP {s.get('hp_cur', 10)} · SAN {s.get('sanity', 55)} · Luck {s.get('luck', 55)}"
        return f"{s.get('role', 'Unit')} · HP {s.get('hp_cur', 10)}/{s.get('hp_max', 10)}"

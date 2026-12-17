"""Read-only snapshot serializer for InfinityGrid Multi-Client.

Extracts a clean, player-safe JSON snapshot (strictly filtering out fog-hidden enemies,
DM-only pins, and inactive floors) including terrain/rivers, AoE templates, player character
sheets, ruleset quick reference, and live Isometric 2.5D Encounter terrain when active.
"""
import html as _html
import json
import re
from typing import Any, Dict, List

from core.clock_dice import CONTAGION_WEAPON_CLASSES
from core.config import CELL, UNITS_PER_FT, Floors, STATUS_COLORS, TERRAIN
from core.math_utils import Snap
from core.theme import ACTIVE_THEME, DEFAULT_THEME, sanitize_theme
from map_canvas.canvas_items import (
    BuildingItem, DoorWallItem, FenceItem, HazardItem, PinItem, PropItem,
    RoadItem, StrokeItem, TerrainItem, TokenItem,
)
from map_canvas.elevation import Elevation
from map_canvas.overlays import Chalk, Pointer, Ruler, Template
from map_canvas.vision import Vision, hidden_in_fog
from map_canvas.world_assets import Atlas


_VISION_SERIAL_CACHE = {"key": None, "data": None}
_RULESET_REF_CACHE = {"key": None, "data": None}
_STATIC_MAP_CACHE = {"key": None, "qrect": None, "data": None}


def get_gm_live_camera_rect(main_window):
    """Always return the GM's current live viewport QRectF (for Go-to-GM & live tracking)."""
    try:
        return main_window.view_rect()
    except Exception:
        return None


def get_player_camera_rect(main_window):
    """Return the active QRectF the Player Screen should display (visible PlayerFrame or live GM view)."""
    try:
        frame = getattr(main_window, "frame", None)
        use_frame = (
            not getattr(main_window, "mirror", False)
            and frame is not None
            and (frame.isVisible() or getattr(main_window, "player_win", None) is not None)
        )
        if use_frame:
            return frame.rect().translated(frame.pos())
        return main_window.view_rect()
    except Exception:
        return None


def _resolve_profile_sheet(prof: dict, ruleset: str = "") -> dict:
    """Extract the active sheet dict from a token profile (supports both legacy `sheet` and `sheets[layout]`)."""
    if not isinstance(prof, dict):
        return {}
    if isinstance(prof.get("sheet"), dict) and prof["sheet"]:
        return prof["sheet"]
    sheets = prof.get("sheets")
    if isinstance(sheets, dict) and sheets:
        rl = str(ruleset or prof.get("ruleset") or "").lower()
        for key_hint in ("contagion", "dnd5e", "pf2e", "opr", "brp", "generic"):
            if key_hint in rl and isinstance(sheets.get(key_hint), dict):
                return sheets[key_hint]
        for v in sheets.values():
            if isinstance(v, dict) and v:
                return v
    return {}


def compute_state_fingerprint(main_window) -> tuple:
    """Ultra-fast (<0.1 ms) signature to skip full JSON serialization when nothing changed."""
    scene = main_window.scene
    cam_r = get_player_camera_rect(main_window)
    cam_sig = (
        (round(cam_r.left(), 1), round(cam_r.top(), 1), round(cam_r.width(), 1), round(cam_r.height(), 1))
        if cam_r is not None else None
    )

    undo_idx = main_window.undo.index() if hasattr(main_window, "undo") else 0
    chunk_cnt = len(getattr(Atlas.current, "done", ())) if Atlas.current is not None else 0
    # Fast token/door live state tuple via WeakSet + viewport spatial query (0.3ms instead of scanning 5000+ scene items!)
    dyn_sig = []
    flr = Floors.active
    for it in list(TokenItem._instances):
        try:
            if it.scene() is not scene or (getattr(it, "floor", "1F") or "1F") != flr:
                continue
            p = it.pos()
        except RuntimeError:
            TokenItem._instances.discard(it)
            continue
        sh = _resolve_profile_sheet(it.profile, getattr(it, "ruleset", "")) or None
        sh_sig = None
        if it.player and sh is not None:
            try:
                sh_sig = json.dumps(sh, sort_keys=True, default=str)
            except Exception:
                sh_sig = str(sh)
        dyn_sig.append((
            id(it), round(p.x(), 1), round(p.y(), 1),
            round(float(getattr(it, "facing", 0.0) or 0.0), 1),
            round(float(getattr(it, "altitude_ft", 0.0) or 0.0), 1),
            tuple(it.statuses), sh_sig,
        ))
    if cam_sig is not None:
        q_cam = cam_r.adjusted(-120.0, -120.0, 120.0, 120.0)
        for it in scene.items(q_cam):
            if (getattr(it, "floor", "1F") or "1F") != flr:
                continue
            if isinstance(it, DoorWallItem):
                dyn_sig.append((id(it), bool(getattr(it, "is_open", False)), int(getattr(it, "hp_cur", 0) or 0)))
            elif isinstance(it, BuildingItem) and getattr(it, "status_tag", ""):
                dyn_sig.append((id(it), it.status_tag))
    item_cnt = chunk_cnt

    iso_w = getattr(main_window, "iso_view", None)
    stack = getattr(main_window, "central_stack", None)
    iso_sig = None
    if iso_w is not None and stack is not None and stack.currentIndex() == 1:
        ic = iso_w.canvas
        iso_sig = (ic.origin_gx, ic.origin_gy, ic.grid_n, ic.rot, round(float(ic.zoom), 3), ic.ruler_a, ic.ruler_b, Elevation.version)

    clock_sig = main_window.campaign_clock.current_info()[:2] if hasattr(main_window, "campaign_clock") else None
    turn_sig = main_window.combat_dock.active_turn_summary() if hasattr(main_window, "combat_dock") else ""
    ruler_sig = (Ruler.active, (round(Ruler.start.x(), 1), round(Ruler.start.y(), 1), round(Ruler.end.x(), 1), round(Ruler.end.y(), 1)) if (Ruler.active and Ruler.start and Ruler.end) else None)
    tpl_sig = (Template.active, Template.shape, Template.size_ft, (round(Template.start.x(), 1), round(Template.start.y(), 1), round(Template.end.x(), 1), round(Template.end.y(), 1)) if (Template.active and Template.start and Template.end) else None)
    ptr_sig = (Pointer.laser, (round(Pointer.dm.x(), 1), round(Pointer.dm.y(), 1)) if (Pointer.laser and Pointer.dm) else None)
    chalk_sig = (len(Chalk.strokes), len(Chalk.strokes[-1].get("pts", [])) if Chalk.strokes else 0)
    rolls_sig = (len(main_window.roll_history), main_window.roll_history[-1] if main_window.roll_history else "")

    active_theme = ACTIVE_THEME if ACTIVE_THEME.get("sync_players", True) else DEFAULT_THEME
    theme_sig = tuple(active_theme.get(k, "") for k in ("bg_dark", "surface", "card", "input_bg", "border", "accent", "accent_secondary", "text", "text_muted", "danger"))

    return (
        cam_sig, flr, bool(main_window.view.dark), Snap.grid_type, Snap.diag_rule, Snap.unit,
        Vision.version, bool(Vision.night), bool(Vision.fog_on), int(Vision.fog_alpha), bool(Vision.remember),
        Elevation.version, undo_idx, item_cnt, tuple(dyn_sig), iso_sig, clock_sig, turn_sig,
        ruler_sig, tpl_sig, ptr_sig, chalk_sig, rolls_sig, hash(main_window.player_notes or ""),
        getattr(main_window.ruleset_manager, "active_ruleset_name", ""), theme_sig,
    )


def _path_to_polys(path) -> List[List[List[float]]]:
    """Convert a QPainterPath into compact [[x, y], ...] polygon rings."""
    out = []
    if path is None or path.isEmpty():
        return out
    for poly in path.toSubpathPolygons():
        pts = [[round(pt.x(), 1), round(pt.y(), 1)] for pt in poly]
        if len(pts) >= 3:
            out.append(pts)
    return out


def _extract_token_sheet(tok: TokenItem) -> Dict[str, Any]:
    """Extract a clean, ruleset-agnostic character sheet summary (with full Contagion support) for remote browsers."""
    prof = tok.profile if isinstance(tok.profile, dict) else {}
    sheet = _resolve_profile_sheet(prof, getattr(tok, "ruleset", ""))
    layout = str(sheet.get("_layout") or "").lower()
    is_contagion = (layout == "contagion") or ("contagion" in str(tok.ruleset or "").lower())

    vitals = {}
    for k in ("hp_cur", "hp_max", "ac", "defense", "quality", "infection", "exhaustion", "stress", "sanity", "mp_cur", "mp_max"):
        if k in sheet and sheet[k] is not None:
            vitals[k] = sheet[k]
        elif k in prof and prof[k] is not None:
            vitals[k] = prof[k]

    stats = []
    stat_rolls = []
    contagion_weapons = []
    ailments = []
    ammo = {}
    inventory = []
    job = ""
    job_perk = ""
    wound_state = ""
    armor = ""
    move_sq = None

    if is_contagion:
        st_map = sheet.get("stats") if isinstance(sheet.get("stats"), dict) else {}
        br = int(st_map.get("brawn", 1) or 0)
        ag = int(st_map.get("agility", 1) or 0)
        wt = int(st_map.get("wits", 1) or 0)
        gr = int(st_map.get("grit", 1) or 0)
        inf = int(sheet.get("infection", 0) or 0)
        exh = int(sheet.get("exhaustion", 0) or 0)
        stress = int(sheet.get("stress", 0) or 0)
        wound_state = str(sheet.get("wound_state") or "Healthy")
        ailments = [str(a) for a in (sheet.get("ailments") or [])]
        ail_set = set(ailments)

        base_hp = max(1, 10 + 2 * br - (3 if "Poisoned" in ail_set else 0))
        hp_max = max(1, base_hp // 2) if exh >= 3 else base_hp
        vitals["hp_cur"] = int(sheet.get("hp_cur", hp_max) if sheet.get("hp_cur") is not None else hp_max)
        vitals["hp_max"] = hp_max
        vitals["infection"] = inf
        vitals["exhaustion"] = exh
        vitals["stress"] = stress

        if "Grappled" in ail_set:
            move_sq = 0
        else:
            mv = 2 if "Broken Leg" in ail_set else (5 + ag // 2)
            if wound_state == "Wounded (-2)":
                mv -= 1
            if exh >= 2:
                mv -= 1
            if inf >= 5:
                mv = max(1, mv // 2)
            move_sq = max(1, mv)

        job = str(sheet.get("job") or prof.get("name") or "")
        job_perk = str(sheet.get("job_perk") or prof.get("bonus") or "")
        armor = str(sheet.get("armor") or "")

        for skey, slbl, sval in (("brawn", "Brawn", br), ("agility", "Agility", ag), ("wits", "Wits", wt), ("grit", "Grit", gr)):
            pen = 0
            if wound_state == "Wounded (-2)" and skey in ("brawn", "agility"):
                pen -= 2
            if exh >= 1 and skey in ("agility", "wits"):
                pen -= 1
            if inf in (3, 4) and skey in ("brawn", "agility"):
                pen -= 1
            tot = sval + pen
            formula = f"1d20{tot:+d}" if tot != 0 else "1d20"
            stats.append({"label": slbl, "val": f"{sval:+d}"})
            stat_rolls.append({
                "label": slbl,
                "val": f"{sval:+d}",
                "formula": formula,
                "roll_label": f"{slbl}" + (f" (pen {pen:+d})" if pen else ""),
            })
        grit_f = f"1d20{gr:+d}" if gr != 0 else "1d20"
        stat_rolls.append({
            "label": "Infection Save",
            "val": "Grit 11+",
            "formula": grit_f,
            "roll_label": "Infection Resist (Grit 11+)",
        })

        for slot_key, slot_lbl, default_cls in (
            ("primary", "Primary", "Heavy Melee (2H)"),
            ("sidearm", "Sidearm", "Pistols / Small Cal"),
        ):
            wname = str(sheet.get(f"{slot_key}_weapon") or "").strip()
            wcls = str(sheet.get(f"{slot_key}_class") or default_cls)
            wmod = int(sheet.get(f"{slot_key}_mod", 0) or 0)
            st_name = CONTAGION_WEAPON_CLASSES.get(wcls, {}).get("stat", "Brawn")
            st_k = st_name.lower()
            sval = {"brawn": br, "agility": ag, "wits": wt, "grit": gr}.get(st_k, 0)
            pen = -2 if wound_state == "Wounded (-2)" else 0
            if st_k == "agility":
                if exh >= 1:
                    pen -= 1
                if inf in (3, 4):
                    pen -= 2
                if 4 <= stress <= 6:
                    pen -= 1
            elif inf in (3, 4):
                pen -= 1
            tot_hit = sval + pen
            hit_f = f"1d20{tot_hit:+d}" if tot_hit != 0 else "1d20"
            contagion_weapons.append({
                "slot": slot_lbl,
                "name": wname or wcls,
                "weapon_class": wcls,
                "stat": st_name,
                "hit_formula": hit_f,
                "dmg_mod": wmod,
            })

        if isinstance(sheet.get("ammo"), dict):
            ammo = {str(k): int(v or 0) for k, v in sheet["ammo"].items()}

        for container_key in ("grid", "backpack"):
            cobj = sheet.get(container_key)
            if isinstance(cobj, dict) and isinstance(cobj.get("items"), list):
                if container_key == "backpack" and not cobj.get("enabled"):
                    continue
                for gi in cobj["items"]:
                    if isinstance(gi, dict) and gi.get("name"):
                        inventory.append({
                            "name": str(gi["name"]),
                            "size": f"{gi.get('w', 1)}×{gi.get('h', 1)}",
                            "condition": str(gi.get("condition") or ""),
                        })
    elif isinstance(sheet.get("stats"), dict):
        for sk, sv in sheet["stats"].items():
            stats.append({"label": str(sk), "val": str(sv)})
    elif isinstance(sheet.get("stats"), list):
        for item in sheet["stats"]:
            if isinstance(item, dict):
                lbl = item.get("label") or item.get("name") or item.get("stat")
                val = item.get("val", item.get("value", item.get("score", "")))
                if lbl is not None:
                    stats.append({"label": str(lbl), "val": str(val)})
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                stats.append({"label": str(item[0]), "val": str(item[1])})
    elif isinstance(sheet.get("attributes"), dict):
        for sk, sv in sheet["attributes"].items():
            stats.append({"label": str(sk), "val": str(sv)})

    macros = []
    for m in (sheet.get("macros") or prof.get("macros") or []):
        if isinstance(m, dict) and m.get("formula"):
            macros.append({"name": str(m.get("name", m["formula"])), "formula": str(m["formula"])})
    for w in (sheet.get("weapons") or []):
        if isinstance(w, dict) and w.get("name"):
            formula = w.get("damage") or w.get("roll") or "1d20"
            macros.append({"name": str(w["name"]), "formula": str(formula)})

    notes = str(sheet.get("notes") or prof.get("notes") or "")[:400]
    return {
        "token_id": str(id(tok)),
        "name": tok.name or tok.initials,
        "initials": tok.initials,
        "color": tok.color.name(),
        "ruleset": tok.ruleset or "",
        "layout": "contagion" if is_contagion else layout,
        "job": job,
        "job_perk": job_perk,
        "wound_state": wound_state,
        "armor": armor,
        "move_sq": move_sq,
        "ailments": ailments,
        "vitals": vitals,
        "stats": stats[:12],
        "stat_rolls": stat_rolls[:8],
        "contagion_weapons": contagion_weapons,
        "ammo": ammo,
        "inventory": inventory[:30],
        "macros": macros[:10],
        "statuses": list(tok.statuses),
        "notes": notes,
    }


def _extract_iso_snapshot(main_window) -> Any:
    """If the DM has Isometric 2.5D Encounter View active, serialize its live terrain mesh & 3D ruler."""
    iso_w = getattr(main_window, "iso_view", None)
    stack = getattr(main_window, "central_stack", None)
    if iso_w is None or stack is None or stack.currentIndex() != 1:
        return None
    ic = iso_w.canvas
    if not getattr(ic, "_verts", None):
        return None
    n = ic.grid_n
    return {
        "active": True,
        "n": n,
        "origin_gx": ic.origin_gx,
        "origin_gy": ic.origin_gy,
        "rot": ic.rot,
        "zoom": round(float(ic.zoom), 3),
        "base_min_ft": round(float(ic._base_min_ft), 1),
        "verts": [[round(float(v), 1) for v in row] for row in ic._verts],
        "mats": [[t["mat"] for t in row] for row in ic._tiles],
        "ruler_a": list(ic.ruler_a) if ic.ruler_a is not None else None,
        "ruler_b": list(ic.ruler_b) if ic.ruler_b is not None else None,
    }


def build_player_state_snapshot(main_window) -> Dict[str, Any]:
    """Build a complete, player-safe JSON-serializable state dict from MainWindow."""
    scene = main_window.scene
    active_floor = Floors.active
    fog_on = bool(Vision.fog_on)

    cam_r = get_player_camera_rect(main_window)
    camera = (
        [round(cam_r.left(), 1), round(cam_r.top(), 1), round(cam_r.width(), 1), round(cam_r.height(), 1)]
        if cam_r is not None and cam_r.width() > 1 and cam_r.height() > 1
        else [-600.0, -400.0, 1200.0, 800.0]
    )

    terrains, roads, buildings, doors, fences, props, tokens, hazards, pins, strokes = (
        [], [], [], [], [], [], [], [], [], [],
    )
    sheets = []

    qrect = None
    if cam_r is not None:
        pad = max(1400.0, max(cam_r.width(), cam_r.height()) * 1.15)
        qrect = cam_r.adjusted(-pad, -pad, pad, pad)

    undo_idx = main_window.undo.index() if hasattr(main_window, "undo") else 0
    chunk_cnt = len(getattr(Atlas.current, "done", ())) if Atlas.current is not None else 0
    skip_props = bool(cam_r is not None and max(cam_r.width(), cam_r.height()) > 6500.0)
    static_key = (id(scene), id(Atlas.current), active_floor, undo_idx, chunk_cnt, fog_on, Vision.version if fog_on else 0, skip_props)
    cached_q = _STATIC_MAP_CACHE["qrect"]
    static_hit = (
        _STATIC_MAP_CACHE["key"] == static_key
        and _STATIC_MAP_CACHE["data"] is not None
        and (cam_r is None or (cached_q is not None and cached_q.contains(cam_r)))
    )

    if static_hit:
        terrains, roads, buildings, fences, props, strokes, world_bg, world_rivers = _STATIC_MAP_CACHE["data"]
        # Only gather fast dynamic items (tokens, doors, hazards, pins) on cache hit!
        for it in list(TokenItem._instances):
            try:
                if it.scene() is not scene or (getattr(it, "floor", "1F") or "1F") != active_floor:
                    continue
            except RuntimeError:
                TokenItem._instances.discard(it)
                continue
            if fog_on and not it.player and not Vision.visible.contains(it.center()):
                continue
            prof = it.profile if isinstance(it.profile, dict) else {}
            tokens.append({
                "id": str(id(it)),
                "name": it.name,
                "initials": it.initials,
                "color": it.color.name(),
                "x": round(it.pos().x(), 1),
                "y": round(it.pos().y(), 1),
                "size": it.size,
                "player": bool(it.player),
                "statuses": list(it.statuses),
                "light_ft": int(getattr(it, "light_ft", 0) or 0),
                "light_cone": int(getattr(it, "light_cone", 360) or 360),
                "facing": round(float(getattr(it, "facing", 0.0) or 0.0), 1),
                "altitude_ft": round(float(getattr(it, "altitude_ft", 0.0) or 0.0), 1),
                "hp_cur": prof.get("hp_cur"),
                "hp_max": prof.get("hp_max"),
            })
            if it.player:
                sheets.append(_extract_token_sheet(it))
        dyn_items = scene.items(qrect) if qrect is not None else scene.items()
        for it in dyn_items:
            if (getattr(it, "floor", "1F") or "1F") != active_floor:
                continue
            if isinstance(it, DoorWallItem):
                if fog_on and hidden_in_fog(it):
                    continue
                pos = it.pos()
                doors.append({
                    "id": str(id(it)),
                    "kind": getattr(it, "kind", "door"),
                    "is_door": bool(getattr(it, "is_door", False)),
                    "is_open": bool(getattr(it, "is_open", False)),
                    "interactive": bool(getattr(it, "interactive", False)),
                    "hp_cur": int(getattr(it, "hp_cur", 0) or 0),
                    "hp_max": int(getattr(it, "hp_max", 0) or 0),
                    "pts": [[round(p.x() + pos.x(), 1), round(p.y() + pos.y(), 1)] for p in it.pts],
                })
            elif isinstance(it, HazardItem):
                if fog_on and not Vision.show.intersects(it.sceneBoundingRect()):
                    continue
                hazards.append({
                    "kind": getattr(it, "kind", "fire"),
                    "label": getattr(it, "label", ""),
                    "x": round(it.pos().x(), 1),
                    "y": round(it.pos().y(), 1),
                    "size": round(it.size_sq * CELL, 1),
                })
            elif isinstance(it, PinItem):
                if not getattr(it, "visible_to_players", False):
                    continue
                pins.append({
                    "title": getattr(it, "title", "Pin"),
                    "color": it.color.name() if hasattr(it, "color") else "#38bdf8",
                    "x": round(it.pos().x(), 1),
                    "y": round(it.pos().y(), 1),
                })
        scene_items = ()
    else:
        scene_items = scene.items(qrect) if qrect is not None else scene.items()

    for it in scene_items:
        flr = getattr(it, "floor", "1F") or "1F"
        if flr != active_floor:
            continue

        if isinstance(it, TokenItem):
            if fog_on and not it.player and not Vision.visible.contains(it.center()):
                continue
            prof = it.profile if isinstance(it.profile, dict) else {}
            tokens.append({
                "id": str(id(it)),
                "name": it.name,
                "initials": it.initials,
                "color": it.color.name(),
                "x": round(it.pos().x(), 1),
                "y": round(it.pos().y(), 1),
                "size": it.size,
                "player": bool(it.player),
                "statuses": list(it.statuses),
                "light_ft": int(getattr(it, "light_ft", 0) or 0),
                "light_cone": int(getattr(it, "light_cone", 360) or 360),
                "facing": round(float(getattr(it, "facing", 0.0) or 0.0), 1),
                "altitude_ft": round(float(getattr(it, "altitude_ft", 0.0) or 0.0), 1),
                "hp_cur": prof.get("hp_cur"),
                "hp_max": prof.get("hp_max"),
            })
            if it.player:
                sheets.append(_extract_token_sheet(it))
        elif isinstance(it, BuildingItem):
            if fog_on and hidden_in_fog(it):
                continue
            col = it._base_color().name() if hasattr(it, "_base_color") else "#64748b"
            b_entry = {
                "id": str(id(it)),
                "kind": it.kind,
                "label": it.label,
                "x": round(it.pos().x(), 1),
                "y": round(it.pos().y(), 1),
                "w": round(it.w, 1),
                "h": round(it.h, 1),
                "angle": round(float(getattr(it, "angle", 0.0) or 0.0), 1),
                "height_ft": round(float(getattr(it, "height_ft", 0.0) or 0.0), 1),
                "color": col,
                "open": bool(getattr(it, "has_player_inside", False)),
            }
            st_tag = str(getattr(it, "status_tag", "") or "")
            if st_tag:
                b_entry["status_tag"] = st_tag
            buildings.append(b_entry)
        elif isinstance(it, DoorWallItem):
            if fog_on and hidden_in_fog(it):
                continue
            pos = it.pos()
            doors.append({
                "id": str(id(it)),
                "kind": getattr(it, "kind", "door"),
                "is_door": bool(getattr(it, "is_door", False)),
                "is_open": bool(getattr(it, "is_open", False)),
                "interactive": bool(getattr(it, "interactive", False)),
                "hp_cur": int(getattr(it, "hp_cur", 0) or 0),
                "hp_max": int(getattr(it, "hp_max", 0) or 0),
                "pts": [[round(p.x() + pos.x(), 1), round(p.y() + pos.y(), 1)] for p in it.pts],
            })
        elif isinstance(it, RoadItem):
            pos = it.pos()
            rw = getattr(it, "width", None)
            if rw is None:
                rw = getattr(it, "width_ft", 20.0)
            roads.append({
                "width": round(float(rw or 20.0) * UNITS_PER_FT, 1),
                "style": getattr(it, "style", "Paved"),
                "pts": [[round(p.x() + pos.x(), 1), round(p.y() + pos.y(), 1)] for p in it.pts],
            })
        elif isinstance(it, TerrainItem):
            pos = it.pos()
            tname = getattr(it, "terrain", "Grass")
            terrains.append({
                "name": tname,
                "color": TERRAIN.get(tname, "#4d7c4f"),
                "mode": getattr(it, "mode", "brush"),
                "width": round(float(getattr(it, "width_ft", 20.0)) * UNITS_PER_FT, 1),
                "pts": [[round(p.x() + pos.x(), 1), round(p.y() + pos.y(), 1)] for p in it.pts],
            })
        elif isinstance(it, FenceItem):
            if fog_on and hidden_in_fog(it):
                continue
            pos = it.pos()
            fences.append({
                "style": getattr(it, "style", "Wood"),
                "pts": [[round(p.x() + pos.x(), 1), round(p.y() + pos.y(), 1)] for p in it.pts],
            })
        elif isinstance(it, PropItem):
            if skip_props or (fog_on and hidden_in_fog(it)):
                continue
            props.append({
                "kind": getattr(it, "kind", "prop"),
                "x": round(it.pos().x(), 1),
                "y": round(it.pos().y(), 1),
                "w": round(it.w, 1),
                "h": round(it.h, 1),
                "rot": round(float(getattr(it, "rot", 0.0) or 0.0), 1),
            })
        elif isinstance(it, HazardItem):
            if fog_on and not Vision.show.intersects(it.sceneBoundingRect()):
                continue
            hazards.append({
                "kind": getattr(it, "kind", "fire"),
                "label": getattr(it, "label", ""),
                "x": round(it.pos().x(), 1),
                "y": round(it.pos().y(), 1),
                "size": round(it.size_sq * CELL, 1),
            })
        elif isinstance(it, PinItem):
            if not getattr(it, "visible_to_players", False):
                continue
            pins.append({
                "title": getattr(it, "title", "Pin"),
                "color": it.color.name() if hasattr(it, "color") else "#38bdf8",
                "x": round(it.pos().x(), 1),
                "y": round(it.pos().y(), 1),
            })
        elif isinstance(it, StrokeItem):
            if fog_on and hidden_in_fog(it):
                continue
            pos = it.pos()
            strokes.append({
                "color": it.color.name(),
                "width": round(float(it.width), 1),
                "fill": bool(it.fill),
                "pts": [[round(p.x() + pos.x(), 1), round(p.y() + pos.y(), 1)] for p in it.pts],
            })

    # Procedural world biome backdrop & rivers near the camera rect (reused from static cache on cache hit!)
    if not static_hit:
        world_bg = None
        world_rivers = []
        w_obj = Atlas.current
        if w_obj is not None and cam_r is not None:
            cx_ft = cam_r.center().x() / UNITS_PER_FT
            cy_ft = cam_r.center().y() / UNITS_PER_FT
            try:
                bname = w_obj.biome_at(cx_ft, cy_ft) if hasattr(w_obj, "biome_at") else "Grass"
                world_bg = TERRAIN.get(bname, "#384c34") if str(bname) != "Water" else "#244d75"
            except Exception:
                world_bg = "#384c34"
            fx0 = (cam_r.left() - 800.0) / UNITS_PER_FT
            fy0 = (cam_r.top() - 800.0) / UNITS_PER_FT
            fx1 = (cam_r.right() + 800.0) / UNITS_PER_FT
            fy1 = (cam_r.bottom() + 800.0) / UNITS_PER_FT
            for rv in (getattr(w_obj, "rivers", None) or []):
                bbox = rv.get("bbox") if isinstance(rv, dict) else getattr(rv, "bbox", None)
                if bbox is not None and (bbox[2] < fx0 or bbox[0] > fx1 or bbox[3] < fy0 or bbox[1] > fy1):
                    continue
                pts = rv.get("pts") if isinstance(rv, dict) else getattr(rv, "pts", None)
                if pts and len(pts) >= 2:
                    rw = float((rv.get("width", 16.0) if isinstance(rv, dict) else getattr(rv, "width", 16.0)) or 16.0)
                    world_rivers.append({
                        "width": round(rw * UNITS_PER_FT, 1),
                        "pts": [[round(px * UNITS_PER_FT, 1), round(py * UNITS_PER_FT, 1)] for px, py in pts],
                    })
        _STATIC_MAP_CACHE["key"] = static_key
        _STATIC_MAP_CACHE["qrect"] = qrect
        _STATIC_MAP_CACHE["data"] = (terrains, roads, buildings, fences, props, strokes, world_bg, world_rivers)

    # Fog of war & dynamic light glows (cached per Vision.version so panning doesn't re-round polygons!)
    vis_key = (Vision.version, bool(Vision.remember), len(Vision.explored_polys), len(Vision.light_glows))
    if _VISION_SERIAL_CACHE["key"] == vis_key and _VISION_SERIAL_CACHE["data"] is not None:
        vision_payload = _VISION_SERIAL_CACHE["data"]
    else:
        show_polys = []
        for path, _bbox in (Vision.visible_paths + Vision.extra_paths):
            show_polys.extend(_path_to_polys(path))
        explored_polys = []
        if Vision.remember:
            for poly in Vision.explored_polys[-180:]:
                explored_polys.append([[round(pt[0], 1), round(pt[1], 1)] for pt in poly])

        lights = []
        for lpath, lcol, lc, lR in Vision.light_glows:
            rings = _path_to_polys(lpath)
            if rings:
                lights.append({
                    "color": lcol.name(),
                    "cx": round(lc.x(), 1),
                    "cy": round(lc.y(), 1),
                    "r": round(float(lR), 1),
                    "poly": rings[0],
                })
        vision_payload = {
            "show": show_polys,
            "explored": explored_polys,
            "lights": lights,
        }
        _VISION_SERIAL_CACHE["key"] = vis_key
        _VISION_SERIAL_CACHE["data"] = vision_payload

    # Campaign clock, combat turn, ruleset reference, overlays
    clock_text = ""
    if hasattr(main_window, "campaign_clock"):
        day_lbl, blk_lbl, _blk_rng, _ = main_window.campaign_clock.current_info()
        clock_text = f"{day_lbl} · {blk_lbl}"
    turn_text = main_window.combat_dock.active_turn_summary() if hasattr(main_window, "combat_dock") else ""

    rname_key = getattr(main_window.ruleset_manager, "active_ruleset_name", "")
    if _RULESET_REF_CACHE["key"] == rname_key and _RULESET_REF_CACHE["data"] is not None:
        ruleset_ref = _RULESET_REF_CACHE["data"]
    else:
        rprof = main_window.ruleset_manager.get_active_profile() or {}
        ruleset_ref = {
            "name": rprof.get("system_name") or rname_key,
            "quick_rules": (rprof.get("quick_rules") or [])[:8],
            "conditions": (rprof.get("conditions") or [])[:10],
        }
        _RULESET_REF_CACHE["key"] = rname_key
        _RULESET_REF_CACHE["data"] = ruleset_ref

    chalk_out = []
    for st in Chalk.strokes[-50:]:
        chalk_out.append({
            "mode": st.get("mode", "Pen"),
            "color": st["color"].name() if hasattr(st.get("color"), "name") else str(st.get("color", "#facc15")),
            "width": st.get("width", 3),
            "pts": [[round(p.x(), 1), round(p.y(), 1)] for p in st.get("pts", [])],
        })

    ruler_out = None
    if Ruler.active and Ruler.start is not None and Ruler.end is not None:
        ruler_out = [
            round(Ruler.start.x(), 1), round(Ruler.start.y(), 1),
            round(Ruler.end.x(), 1), round(Ruler.end.y(), 1),
        ]

    template_out = None
    if Template.active and Template.start is not None and Template.end is not None:
        template_out = {
            "shape": Template.shape,
            "size_ft": float(Template.size_ft),
            "color": Template.color.name() if hasattr(Template.color, "name") else "#ef4444",
            "x1": round(Template.start.x(), 1),
            "y1": round(Template.start.y(), 1),
            "x2": round(Template.end.x(), 1),
            "y2": round(Template.end.y(), 1),
        }

    pointer_out = None
    if Pointer.laser and Pointer.dm is not None:
        pointer_out = [round(Pointer.dm.x(), 1), round(Pointer.dm.y(), 1)]

    gm_r = get_gm_live_camera_rect(main_window)
    gm_camera = (
        [round(gm_r.left(), 1), round(gm_r.top(), 1), round(gm_r.width(), 1), round(gm_r.height(), 1)]
        if gm_r is not None and gm_r.width() > 1 and gm_r.height() > 1 else camera
    )

    return {
        "type": "state",
        "meta": {
            "floor": active_floor,
            "dark": bool(main_window.view.dark),
            "world_bg": world_bg,
            "grid_type": Snap.grid_type,
            "diag_rule": Snap.diag_rule,
            "unit": Snap.unit,
            "cell": CELL,
            "units_per_ft": UNITS_PER_FT,
            "night": bool(Vision.night),
            "fog_on": fog_on,
            "fog_alpha": int(Vision.fog_alpha),
            "remember": bool(Vision.remember),
            "clock": clock_text,
            "turn": turn_text,
            "ruleset": ruleset_ref["name"],
            "status_colors": dict(STATUS_COLORS),
            "theme": sanitize_theme(ACTIVE_THEME if ACTIVE_THEME.get("sync_players", True) else DEFAULT_THEME),
        },
        "camera": camera,
        "gm_camera": gm_camera,
        "terrains": terrains,
        "rivers": world_rivers,
        "roads": roads,
        "buildings": buildings,
        "doors": doors,
        "fences": fences,
        "props": props,
        "hazards": hazards,
        "pins": pins,
        "strokes": strokes,
        "tokens": tokens,
        "sheets": sheets,
        "ruleset_ref": ruleset_ref,
        "iso": _extract_iso_snapshot(main_window),
        "vision": vision_payload,
        "overlays": {
            "chalk": chalk_out,
            "ruler": ruler_out,
            "template": template_out,
            "pointer": pointer_out,
        },
        "rolls": [
            _html.unescape(re.sub(r"<[^>]+>", "", str(r))).strip()
            for r in main_window.roll_history[-25:]
        ],
        "notes": main_window.player_notes,
    }


def serialize_player_state_json(main_window) -> str:
    return json.dumps(build_player_state_snapshot(main_window), separators=(",", ":"))

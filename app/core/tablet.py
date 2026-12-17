"""Pen Display & Graphics Tablet support (tuned for XP-Pen Artist 13.3 Pro and Wacom/Huion displays).

Provides:
- Persistent tablet preferences under DATA_ROOT/tablet.json
- Smooth pressure curve mapping (8,192-level stylus pressure -> stroke width multiplier)
- Automatic secondary Pen Display detection (XP-Pen / UGTABLET / Artist 13.3 Pro 1920x1080)
"""
import json
from typing import Dict, List

from PySide6.QtGui import QGuiApplication

from core.paths import data_path

PRESSURE_PRESETS = {
    "Soft / Light Touch": (0.62, 0.35, 1.75),
    "Balanced (Artist 13.3 Pro)": (0.85, 0.30, 1.65),
    "Firm / Precision": (1.25, 0.25, 1.50),
}

DEFAULT_TABLET_CFG: Dict[str, object] = {
    "enabled": True,
    "pressure_enabled": True,
    "pressure_preset": "Balanced (Artist 13.3 Pro)",
    "pressure_gamma": 0.85,
    "pressure_min_scale": 0.30,
    "pressure_max_scale": 1.65,
    "auto_eraser": True,
    "jitter_deadzone_px": 6,
    "compact_13_mode": False,
    "preferred_display": "",
}

_TABLET_FILE = data_path("tablet.json")


def sanitize_tablet_cfg(raw: dict) -> dict:
    cfg = dict(DEFAULT_TABLET_CFG)
    if not isinstance(raw, dict):
        return cfg
    cfg["enabled"] = bool(raw.get("enabled", cfg["enabled"]))
    cfg["pressure_enabled"] = bool(raw.get("pressure_enabled", cfg["pressure_enabled"]))
    preset = str(raw.get("pressure_preset", cfg["pressure_preset"]))
    if preset in PRESSURE_PRESETS:
        cfg["pressure_preset"] = preset
    try:
        cfg["pressure_gamma"] = max(0.35, min(2.5, float(raw.get("pressure_gamma", cfg["pressure_gamma"]))))
    except (TypeError, ValueError):
        pass
    try:
        cfg["pressure_min_scale"] = max(0.10, min(1.0, float(raw.get("pressure_min_scale", cfg["pressure_min_scale"]))))
    except (TypeError, ValueError):
        pass
    try:
        cfg["pressure_max_scale"] = max(1.0, min(2.5, float(raw.get("pressure_max_scale", cfg["pressure_max_scale"]))))
    except (TypeError, ValueError):
        pass
    cfg["auto_eraser"] = bool(raw.get("auto_eraser", cfg["auto_eraser"]))
    try:
        cfg["jitter_deadzone_px"] = max(0, min(16, int(raw.get("jitter_deadzone_px", cfg["jitter_deadzone_px"]))))
    except (TypeError, ValueError):
        pass
    cfg["compact_13_mode"] = bool(raw.get("compact_13_mode", False))
    cfg["preferred_display"] = str(raw.get("preferred_display", "") or "")
    return cfg


def load_tablet_cfg() -> dict:
    try:
        if _TABLET_FILE.exists():
            with open(_TABLET_FILE, "r", encoding="utf-8") as f:
                return sanitize_tablet_cfg(json.load(f))
    except Exception:
        pass
    return dict(DEFAULT_TABLET_CFG)


def save_tablet_cfg(cfg: dict) -> dict:
    clean = sanitize_tablet_cfg(cfg)
    try:
        _TABLET_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(_TABLET_FILE, "w", encoding="utf-8") as f:
            json.dump(clean, f, indent=2)
    except Exception:
        pass
    TABLET_CFG.clear()
    TABLET_CFG.update(clean)
    return dict(TABLET_CFG)


TABLET_CFG: dict = load_tablet_cfg()


def pressure_width_multiplier(pressure: float, cfg: dict = None) -> float:
    """Map raw Qt stylus pressure [0.0..1.0] to a stroke width multiplier."""
    c = cfg if cfg is not None else TABLET_CFG
    if not c.get("pressure_enabled", True):
        return 1.0
    p = max(0.0, min(1.0, float(pressure or 0.0)))
    gamma = float(c.get("pressure_gamma", 0.85))
    lo = float(c.get("pressure_min_scale", 0.30))
    hi = float(c.get("pressure_max_scale", 1.65))
    return lo + (hi - lo) * (p ** gamma)


def detect_displays() -> List[dict]:
    """Return all connected screens, automatically tagging likely XP-Pen Artist 13.3 Pro pen displays."""
    screens = QGuiApplication.screens() or []
    primary = QGuiApplication.primaryScreen()
    out = []
    for idx, sc in enumerate(screens):
        name = str(sc.name() or f"Display {idx + 1}")
        model = str(sc.model() or "")
        mfg = str(sc.manufacturer() or "")
        geo = sc.geometry()
        avail = sc.availableGeometry()
        is_primary = (sc is primary)
        hay = f"{name} {model} {mfg}".lower()
        score = 0
        if any(tok in hay for tok in ("xp-pen", "xppen", "artist", "ugtablet", "hanvon", "ugee", "pentablet")):
            score += 100
        elif any(tok in hay for tok in ("wacom", "cintiq", "huion", "kamvas", "gaomon")):
            score += 80
        # Artist 13.3 Pro is a 1920x1080 secondary display (~294x165 mm physical size)
        if not is_primary and geo.width() == 1920 and geo.height() == 1080:
            score += 35
        try:
            ps = sc.physicalSize()
            if 260 <= ps.width() <= 330 and 145 <= ps.height() <= 195:
                score += 25
        except Exception:
            pass
        tag = ""
        if score >= 100:
            tag = " ★ XP-Pen Pen Display"
        elif score >= 80:
            tag = " ★ Pen Display"
        elif score >= 35:
            tag = " ★ Likely 13.3\" Pen Display (1080p)"
        elif is_primary:
            tag = " (Primary)"
        desc_model = f" — {mfg} {model}".strip(" —") if (mfg or model) else ""
        label = f"{idx + 1}. {name}{desc_model} ({geo.width()}×{geo.height()}){tag}"
        out.append({
            "index": idx,
            "screen": sc,
            "name": name,
            "model": model,
            "manufacturer": mfg,
            "geometry": geo,
            "available_geometry": avail,
            "is_primary": is_primary,
            "score": score,
            "label": label,
        })
    return out

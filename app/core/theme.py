"""Customizable theme system for InfinityGrid Tabletop (GM Desktop, F10 Player Screen & Web Clients).

Supports curated presets plus full per-color customization with automatic derived
hover/focus/tint shades and JSON persistence under DATA_ROOT/theme.json.
"""
import json
import re
from pathlib import Path
from typing import Dict

from core.paths import data_path

_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

THEME_FIELDS = (
    ("bg_dark", "Window & Canvas Backdrop", "Deep background behind panels and headers"),
    ("surface", "Panel & Sidebar Surface", "Main dock panels, menus, and drawer background"),
    ("card", "Card & Button Surface", "Group boxes, cards, and secondary buttons"),
    ("input_bg", "Input & List Field", "Text fields, dropdowns, spinboxes, and lists"),
    ("border", "Border & Divider", "Hairline borders around cards, inputs, and splits"),
    ("accent", "Primary Accent", "Primary action buttons, active tools, and selections"),
    ("accent_secondary", "Highlight / Header Accent", "Section headers, badges, and active tab line"),
    ("text", "Primary Text", "Main readable text and labels"),
    ("text_muted", "Muted / Secondary Text", "Subtitles, hints, and inactive tab labels"),
    ("danger", "Danger / Alert Accent", "Delete, reset, and warning actions"),
)

THEME_PRESETS: Dict[str, Dict[str, str]] = {
    "Midnight Tactical (Default)": {
        "bg_dark": "#0d111a",
        "surface": "#131926",
        "card": "#182030",
        "input_bg": "#0c1019",
        "border": "#263147",
        "accent": "#2563eb",
        "accent_secondary": "#38bdf8",
        "text": "#e2e8f0",
        "text_muted": "#94a3b8",
        "danger": "#ef4444",
    },
    "Contagion Biohazard": {
        "bg_dark": "#0b0f0d",
        "surface": "#111814",
        "card": "#17211c",
        "input_bg": "#090d0b",
        "border": "#26382f",
        "accent": "#16a34a",
        "accent_secondary": "#f59e0b",
        "text": "#e5ece8",
        "text_muted": "#8fa699",
        "danger": "#dc2626",
    },
    "Crimson Dungeon": {
        "bg_dark": "#120c0e",
        "surface": "#1a1114",
        "card": "#23171b",
        "input_bg": "#0e090b",
        "border": "#3b242c",
        "accent": "#dc2626",
        "accent_secondary": "#f59e0b",
        "text": "#f3e8ea",
        "text_muted": "#b0939b",
        "danger": "#ef4444",
    },
    "Arcane Violet": {
        "bg_dark": "#0f0c1a",
        "surface": "#161126",
        "card": "#1f1836",
        "input_bg": "#0b0814",
        "border": "#332854",
        "accent": "#7c3aed",
        "accent_secondary": "#c084fc",
        "text": "#ede9fe",
        "text_muted": "#a596c7",
        "danger": "#f43f5e",
    },
    "Cyberpunk Neon": {
        "bg_dark": "#080912",
        "surface": "#101221",
        "card": "#171a30",
        "input_bg": "#070810",
        "border": "#2c2f54",
        "accent": "#db2777",
        "accent_secondary": "#06b6d4",
        "text": "#f1f5f9",
        "text_muted": "#94a3b8",
        "danger": "#fb7185",
    },
    "Forest Ranger": {
        "bg_dark": "#0b1310",
        "surface": "#111d18",
        "card": "#172720",
        "input_bg": "#09100d",
        "border": "#274035",
        "accent": "#059669",
        "accent_secondary": "#a3e635",
        "text": "#e6f2ec",
        "text_muted": "#8da89b",
        "danger": "#ef4444",
    },
    "Parchment & Brass (Light)": {
        "bg_dark": "#e4dccb",
        "surface": "#efe8d8",
        "card": "#f8f3e8",
        "input_bg": "#fffdf7",
        "border": "#cbbda2",
        "accent": "#b45309",
        "accent_secondary": "#1d4ed8",
        "text": "#1f242d",
        "text_muted": "#5c6472",
        "danger": "#b91c1c",
    },
}

DEFAULT_THEME = dict(THEME_PRESETS["Midnight Tactical (Default)"])


def _hex_to_rgb(hex_col: str):
    h = (hex_col or "#000000").lstrip("#")
    if len(h) != 6:
        return (15, 23, 42)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _rgb_to_hex(r: int, g: int, b: int) -> str:
    return f"#{max(0, min(255, int(r))):02x}{max(0, min(255, int(g))):02x}{max(0, min(255, int(b))):02x}"


def mix_hex(a: str, b: str, t: float) -> str:
    """Linearly interpolate between two #RRGGBB colors (`t=0` -> a, `t=1` -> b)."""
    r1, g1, b1 = _hex_to_rgb(a)
    r2, g2, b2 = _hex_to_rgb(b)
    return _rgb_to_hex(r1 + (r2 - r1) * t, g1 + (g2 - g1) * t, b1 + (b2 - b1) * t)


def rgba_str(hex_col: str, alpha_255: int) -> str:
    r, g, b = _hex_to_rgb(hex_col)
    return f"rgba({r}, {g}, {b}, {max(0, min(255, int(alpha_255)))})"


def rgba_css(hex_col: str, alpha_01: float) -> str:
    r, g, b = _hex_to_rgb(hex_col)
    return f"rgba({r}, {g}, {b}, {max(0.0, min(1.0, float(alpha_01))):.2f})"


def is_light_color(hex_col: str) -> bool:
    r, g, b = _hex_to_rgb(hex_col)
    lum = (0.299 * r + 0.587 * g + 0.114 * b) / 255.0
    return lum > 0.56


def contrast_text(bg_hex: str) -> str:
    return "#0f172a" if is_light_color(bg_hex) else "#ffffff"


def sanitize_theme(raw: dict = None) -> dict:
    out = dict(DEFAULT_THEME)
    if isinstance(raw, dict):
        for k, _, _ in THEME_FIELDS:
            v = str(raw.get(k, "")).strip()
            if _HEX_RE.match(v):
                out[k] = v.lower()
        out["sync_players"] = bool(raw.get("sync_players", True))
        if raw.get("preset_name"):
            out["preset_name"] = str(raw["preset_name"])
    else:
        out["sync_players"] = True
        out["preset_name"] = "Midnight Tactical (Default)"
    return out


def theme_file_path() -> Path:
    return data_path("theme.json")


def load_saved_theme() -> dict:
    fp = theme_file_path()
    try:
        if fp.is_file():
            with open(fp, "r", encoding="utf-8") as f:
                return sanitize_theme(json.load(f))
    except Exception:
        pass
    return sanitize_theme(None)


def save_theme(theme: dict) -> dict:
    clean = sanitize_theme(theme)
    fp = theme_file_path()
    try:
        fp.parent.mkdir(parents=True, exist_ok=True)
        with open(fp, "w", encoding="utf-8") as f:
            json.dump(clean, f, indent=2)
    except OSError:
        pass
    return clean


# Active in-memory theme (loaded once on import, updated live via set_active_theme)
ACTIVE_THEME: dict = load_saved_theme()


def set_active_theme(theme: dict, persist: bool = False) -> dict:
    clean = save_theme(theme) if persist else sanitize_theme(theme)
    ACTIVE_THEME.clear()
    ACTIVE_THEME.update(clean)
    return dict(ACTIVE_THEME)


def build_player_hud_stylesheet(theme: dict = None) -> str:
    t = sanitize_theme(theme or ACTIVE_THEME)
    hud_bg = rgba_str(t["bg_dark"], 234)
    hud_border = rgba_str(t["accent_secondary"], 115)
    btn_bg = rgba_str(t["card"], 226)
    btn_hover = mix_hex(t["card"], t["accent"], 0.28)
    btn_border = mix_hex(t["border"], t["accent_secondary"], 0.15)
    acc_txt = contrast_text(t["accent"])
    acc_hi = mix_hex(t["accent"], "#ffffff", 0.32)
    return f"""
QFrame#PlayerHud {{
    background: {hud_bg};
    border: 1px solid {hud_border};
    border-radius: 12px;
}}
QFrame#PlayerHud QPushButton {{
    background: {btn_bg};
    color: {t["text"]};
    border: 1px solid {btn_border};
    border-radius: 7px;
    padding: 5px 9px;
    font-size: 11px;
    font-weight: 700;
}}
QFrame#PlayerHud QPushButton:hover {{
    background: {btn_hover};
    border-color: {t["accent_secondary"]};
    color: {t["text"]};
}}
QFrame#PlayerHud QPushButton:checked {{
    background: {t["accent"]};
    border-color: {acc_hi};
    color: {acc_txt};
}}
QFrame#PlayerHud QLabel {{
    color: {t["text"]};
    font-size: 11px;
}}
"""


def build_player_drawer_stylesheet(theme: dict = None) -> str:
    t = sanitize_theme(theme or ACTIVE_THEME)
    return f"""
QFrame#PlayerDrawer {{
    background: {t["surface"]};
    border-left: 1px solid {t["border"]};
}}
QFrame#PlayerDrawer QGroupBox {{
    background: {t["card"]};
    border: 1px solid {t["border"]};
    border-radius: 9px;
    margin-top: 14px;
    padding: 12px 10px 10px 10px;
    font-weight: 700;
    color: {t["accent_secondary"]};
}}
QFrame#PlayerDrawer QGroupBox::title {{
    subcontrol-origin: margin;
    left: 10px;
    padding: 1px 6px;
    background: {t["surface"]};
}}
"""

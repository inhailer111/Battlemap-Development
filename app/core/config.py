#!/usr/bin/env python3
"""InfinityGrid Tabletop - a universal, nearly infinite grid drawing app for tabletop RPG maps.

Setup (Ubuntu):
    sudo apt install python3-venv libxcb-cursor0
    python3 -m venv .venv && source .venv/bin/activate
    pip install PySide6
Run:
    python3 battlemap2.py [optional_map_file.json]
"""
import json
import math
import random
import re
import shutil
import sys
from pathlib import Path
from core.paths import IS_FROZEN, data_path, seed_data_dir

from PySide6.QtCore import Qt, QPointF, QRectF, QLineF, QTimer, QSize, QByteArray
from PySide6.QtGui import (QAction, QActionGroup, QBrush, QColor, QFont, QFontMetricsF, QIcon,
                           QKeySequence, QPainter, QPainterPath, QPainterPathStroker, QPen, QPixmap, QUndoCommand,
                           QUndoStack, QGuiApplication, QPolygonF, QImage)
from PySide6.QtWidgets import (QApplication, QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox,
                               QDockWidget, QFileDialog, QFormLayout, QGraphicsItem,
                               QGraphicsPathItem, QGraphicsScene, QGraphicsView, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
                               QPushButton, QSpinBox, QVBoxLayout, QWidget, QFrame, QGraphicsRectItem,
                               QStyle, QStyleOptionGraphicsItem, QHBoxLayout, QSlider, QStackedWidget,
                               QGroupBox, QScrollArea, QMenu, QTextEdit)
from PySide6.QtSvg import QSvgRenderer

try:
    import worldgen2 as worldgen
except ImportError:
    try:
        import worldgen   # fallback if saved as worldgen.py
    except ImportError:
        worldgen = None

UNITS_PER_FT = 10         # 1 scene unit = 0.1 ft
CELL = 5 * UNITS_PER_FT   # the base 5 ft square (tokens and old maps are sized in these)
HALF = 20_000_000         # scene extends +/- this far (about 400,000 squares each way)
LIGHT_PEN, DARK_PEN = "#1f2937", "#e5e7eb"

# road style -> (colour, dashed centre line); fence style -> (colour, thickness)
ROAD_STYLES = {"Paved": ("#6b7280", True), "Cobblestone": ("#a8977a", False), "Dirt": ("#9a7b4f", False)}
BUILDING_KINDS = {"House": "#b45f3c", "Shop": "#4f6d8f", "Inn": "#8a6a3b", "Barn": "#9c3d3d",
                  "Warehouse": "#7b8088"}
STANDARD_BUILDING_FT = {
    "House": (35, 30),
    "Shop": (45, 35),
    "Inn": (60, 45),
    "Barn": (50, 35),
    "Warehouse": (80, 50),
}
FENCE_STYLES = {"Wood": ("#7a4f2a", 3), "Stone wall": ("#7f7f7f", 10), "Hedge": ("#3f7d3a", 14)}

DEFAULT_STATUS_COLORS = {
    "Bloodied": "#ef4444",
    "Poisoned": "#22c55e",
    "Stunned": "#eab308",
    "Prone": "#a855f7",
    "Concentrating": "#3b82f6",
    "Hidden": "#9ca3af",
}
STATUS_COLORS = dict(DEFAULT_STATUS_COLORS)


def apply_status_rings(rings: dict = None):
    """Update active STATUS_COLORS in-place from the active ruleset JSON so token rings & menus auto-sync."""
    STATUS_COLORS.clear()
    if isinstance(rings, dict) and rings:
        for k, v in rings.items():
            STATUS_COLORS[str(k)] = str(v)
    else:
        STATUS_COLORS.update(DEFAULT_STATUS_COLORS)

def _ensure_ui_icon_urls(check_color: str = "#ffffff", arrow_color: str = "#94a3b8"):
    """Generate crisp inline-SVG icon files for Qt QSS (checkmarks, chevrons, spin arrows)."""
    from core.paths import IS_FROZEN, data_path
    icon_dir = (data_path("assets") if IS_FROZEN else (Path(__file__).resolve().parent / "assets")) / "_ui_icons"
    tag = f"{check_color.lstrip('#')}_{arrow_color.lstrip('#')}"
    svgs = {
        f"check_{tag}.svg": (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 14 14">'
            f'<path d="M3 7.3L5.8 10.1L11.2 4.1" fill="none" stroke="{check_color}" '
            f'stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"/></svg>'
        ),
        f"chevron_down_{tag}.svg": (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 12 12">'
            f'<path d="M2.6 4.4L6 7.8L9.4 4.4" fill="none" stroke="{arrow_color}" '
            f'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>'
        ),
        f"chevron_up_sm_{tag}.svg": (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
            f'<path d="M2.2 6.6L5 3.6L7.8 6.6" fill="none" stroke="{arrow_color}" '
            f'stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>'
        ),
        f"chevron_down_sm_{tag}.svg": (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
            f'<path d="M2.2 3.4L5 6.4L7.8 3.4" fill="none" stroke="{arrow_color}" '
            f'stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>'
        ),
    }
    keys = ("check.svg", "chevron_down.svg", "chevron_up_sm.svg", "chevron_down_sm.svg")
    urls = {}
    try:
        icon_dir.mkdir(parents=True, exist_ok=True)
        for short_k, (fname, body) in zip(keys, svgs.items()):
            fp = icon_dir / fname
            if not fp.exists():
                fp.write_text(body, encoding="utf-8")
            urls[short_k] = fp.resolve().as_posix()
    except OSError:
        for short_k in keys:
            urls[short_k] = ""
    return urls


def build_app_stylesheet(theme: dict = None) -> str:
    from core.theme import ACTIVE_THEME, contrast_text, is_light_color, mix_hex, sanitize_theme
    t = sanitize_theme(theme or ACTIVE_THEME)
    bg = t["bg_dark"]
    surf = t["surface"]
    card = t["card"]
    inp = t["input_bg"]
    bdr = t["border"]
    acc = t["accent"]
    acc2 = t["accent_secondary"]
    txt = t["text"]
    muted = t["text_muted"]
    dng = t["danger"]

    light = is_light_color(surf)
    bg_deep = mix_hex(bg, "#000000" if not light else "#8c7d63", 0.22)
    rail_bg = mix_hex(bg, surf, 0.32)
    tb_bg = mix_hex(bg, surf, 0.62)
    hover_bg = mix_hex(card, acc, 0.18) if not light else mix_hex(card, bdr, 0.45)
    hover_bdr = mix_hex(bdr, acc2, 0.35)
    btn_bg = mix_hex(card, bdr, 0.25)
    btn_hover = mix_hex(btn_bg, acc, 0.22) if not light else mix_hex(btn_bg, bdr, 0.4)
    acc_hover = mix_hex(acc, "#000000", 0.16)
    acc_border = mix_hex(acc, "#ffffff", 0.30)
    acc_fg = contrast_text(acc)
    pill_bg = mix_hex(surf, acc, 0.18)
    pill_bdr = mix_hex(bdr, acc2, 0.42)
    dng_bg = mix_hex(card, dng, 0.20)
    dng_bdr = mix_hex(bdr, dng, 0.45)
    dng_txt = mix_hex(dng, "#ffffff", 0.45) if not light else mix_hex(dng, "#000000", 0.15)
    dng_hover_bg = mix_hex(dng, "#000000", 0.22)
    dng_hover_fg = contrast_text(dng_hover_bg)
    tab_bg = mix_hex(bg, surf, 0.45)
    scroll_thumb = mix_hex(bdr, muted, 0.25)
    scroll_hover = mix_hex(bdr, acc2, 0.45)

    u = _ensure_ui_icon_urls(check_color=acc_fg, arrow_color=muted)
    chk_rule = f'image: url("{u["check.svg"]}");' if u["check.svg"] else ""
    dd_rule = f'image: url("{u["chevron_down.svg"]}"); width: 11px; height: 11px;' if u["chevron_down.svg"] else ""
    sp_up = f'image: url("{u["chevron_up_sm.svg"]}"); width: 9px; height: 9px;' if u["chevron_up_sm.svg"] else ""
    sp_dn = f'image: url("{u["chevron_down_sm.svg"]}"); width: 9px; height: 9px;' if u["chevron_down_sm.svg"] else ""
    return f"""
QMainWindow, QDialog {{
    background-color: {bg};
    color: {txt};
    font-family: "Inter", "Segoe UI", "Ubuntu", sans-serif;
    font-size: 12px;
}}
QMainWindow::separator {{
    background-color: {bdr};
    width: 2px;
    height: 2px;
}}
QMainWindow::separator:hover {{
    background-color: {acc};
}}
QMenuBar {{
    background-color: {bg_deep};
    color: {txt};
    border-bottom: 1px solid {bdr};
    padding: 2px 6px;
    font-size: 12px;
}}
QMenuBar::item {{
    padding: 5px 9px;
    border-radius: 5px;
}}
QMenuBar::item:selected {{
    background-color: {hover_bg};
    color: {txt};
}}
QMenu {{
    background-color: {surf};
    color: {txt};
    border: 1px solid {bdr};
    border-radius: 8px;
    padding: 5px;
}}
QMenu::item {{
    padding: 6px 24px 6px 12px;
    border-radius: 5px;
}}
QMenu::item:selected {{
    background-color: {acc};
    color: {acc_fg};
}}
QMenu::separator {{
    height: 1px;
    background: {bdr};
    margin: 4px 8px;
}}
QToolBar {{
    background-color: {tb_bg};
    border-bottom: 1px solid {bdr};
    spacing: 5px;
    padding: 5px 8px;
}}
QToolBar::separator {{
    background-color: {bdr};
    width: 1px;
    margin: 5px 6px;
}}
QToolButton {{
    background-color: transparent;
    color: {txt};
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 5px 9px;
    font-size: 12px;
    font-weight: 600;
}}
QToolButton:hover {{
    background-color: {hover_bg};
    border-color: {hover_bdr};
    color: {txt};
}}
QToolButton:checked {{
    background-color: {acc};
    border-color: {acc_border};
    color: {acc_fg};
}}
QToolButton#PanelToggle {{
    background-color: {card};
    color: {muted};
    border: 1px solid {bdr};
    border-radius: 7px;
    padding: 5px 9px;
    font-size: 11px;
    font-weight: 600;
}}
QToolButton#PanelToggle:hover {{
    background-color: {hover_bg};
    border-color: {hover_bdr};
    color: {txt};
}}
QToolButton#PanelToggle:checked {{
    background-color: {pill_bg};
    border-color: {acc};
    color: {acc2};
}}
QPushButton#RulesetPill {{
    background-color: {pill_bg};
    color: {acc2};
    border: 1px solid {pill_bdr};
    border-radius: 11px;
    padding: 4px 11px;
    font-size: 11px;
    font-weight: 700;
}}
QPushButton#RulesetPill:hover {{
    background-color: {hover_bg};
    border-color: {acc2};
    color: {txt};
}}
QFrame#ToolRail {{
    background-color: {rail_bg};
    border-right: 1px solid {bdr};
}}
QLabel#RailHeader {{
    color: {muted};
    font-size: 9px;
    font-weight: 800;
    letter-spacing: 0.9px;
    padding: 6px 0 2px 0;
}}
QToolButton#RailBtn {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 5px;
}}
QToolButton#RailBtn:hover {{
    background-color: {hover_bg};
    border-color: {hover_bdr};
}}
QToolButton#RailBtn:checked {{
    background-color: {acc};
    border-color: {acc_border};
}}
QDockWidget {{
    color: {txt};
    font-weight: 700;
    font-size: 12px;
    titlebar-close-icon: none;
}}
QDockWidget::title {{
    background-color: {tb_bg};
    color: {txt};
    padding: 7px 12px;
    border-bottom: 1px solid {bdr};
    text-align: left;
}}
QDockWidget > QWidget, QScrollArea, QScrollArea > QWidget > QWidget {{
    background-color: {surf};
    color: {txt};
}}
QGroupBox {{
    background-color: {card};
    border: 1px solid {bdr};
    border-radius: 9px;
    margin-top: 15px;
    padding: 12px 10px 10px 10px;
    font-weight: 700;
    font-size: 11px;
    color: {acc2};
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 10px;
    padding: 1px 7px;
    border-radius: 4px;
    background-color: {surf};
    color: {acc2};
}}
QLabel {{
    color: {txt};
    font-size: 12px;
}}
QPushButton {{
    background-color: {btn_bg};
    color: {txt};
    border: 1px solid {bdr};
    border-radius: 7px;
    padding: 6px 11px;
    font-size: 12px;
    font-weight: 600;
}}
QPushButton:hover {{
    background-color: {btn_hover};
    border-color: {hover_bdr};
    color: {txt};
}}
QPushButton:pressed {{
    background-color: {card};
}}
QPushButton:checked {{
    background-color: {acc};
    border-color: {acc_border};
    color: {acc_fg};
}}
QPushButton[variant="primary"] {{
    background-color: {acc};
    border-color: {acc_border};
    color: {acc_fg};
    font-weight: 700;
}}
QPushButton[variant="primary"]:hover {{
    background-color: {acc_hover};
    border-color: {acc2};
}}
QPushButton[variant="success"] {{
    background-color: #15803d;
    border-color: #22c55e;
    color: #ffffff;
    font-weight: 700;
}}
QPushButton[variant="success"]:hover {{
    background-color: #166534;
    border-color: #4ade80;
}}
QPushButton[variant="danger"] {{
    background-color: {dng_bg};
    border-color: {dng_bdr};
    color: {dng_txt};
}}
QPushButton[variant="danger"]:hover {{
    background-color: {dng_hover_bg};
    border-color: {dng};
    color: {dng_hover_fg};
}}
QLineEdit, QSpinBox, QComboBox, QTextEdit {{
    background-color: {inp};
    color: {txt};
    border: 1px solid {bdr};
    border-radius: 6px;
    padding: 4px 8px;
    min-height: 22px;
    font-size: 12px;
}}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QTextEdit:focus {{
    border-color: {acc};
}}
QComboBox {{
    padding-right: 22px;
}}
QComboBox::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 22px;
    border: none;
    border-left: 1px solid {bdr};
    border-top-right-radius: 6px;
    border-bottom-right-radius: 6px;
}}
QComboBox::down-arrow {{
    {dd_rule}
}}
QComboBox QAbstractItemView {{
    background-color: {surf};
    color: {txt};
    border: 1px solid {bdr};
    selection-background-color: {acc};
    selection-color: {acc_fg};
    outline: none;
    padding: 3px;
}}
QSpinBox {{
    padding-right: 20px;
}}
QSpinBox::up-button, QSpinBox::down-button {{
    subcontrol-origin: border;
    width: 18px;
    background-color: {card};
    border-left: 1px solid {bdr};
}}
QSpinBox::up-button {{
    subcontrol-position: top right;
    border-top-right-radius: 5px;
    border-bottom: 1px solid {bdr};
}}
QSpinBox::down-button {{
    subcontrol-position: bottom right;
    border-bottom-right-radius: 5px;
}}
QSpinBox::up-button:hover, QSpinBox::down-button:hover {{
    background-color: {hover_bg};
}}
QSpinBox::up-arrow {{
    {sp_up}
}}
QSpinBox::down-arrow {{
    {sp_dn}
}}
QListWidget {{
    background-color: {inp};
    color: {txt};
    border: 1px solid {bdr};
    border-radius: 7px;
    padding: 4px;
    font-size: 12px;
}}
QListWidget::item {{
    padding: 5px 8px;
    border-radius: 5px;
}}
QListWidget::item:hover {{
    background-color: {hover_bg};
}}
QListWidget::item:selected {{
    background-color: {acc};
    color: {acc_fg};
}}
QCheckBox {{
    color: {txt};
    spacing: 7px;
    font-size: 12px;
}}
QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid {bdr};
    background-color: {inp};
}}
QCheckBox::indicator:hover {{
    border-color: {acc2};
}}
QCheckBox::indicator:checked {{
    background-color: {acc};
    border-color: {acc_border};
    {chk_rule}
}}
QSlider::groove:horizontal {{
    height: 6px;
    background: {inp};
    border: 1px solid {bdr};
    border-radius: 3px;
}}
QSlider::sub-page:horizontal {{
    background: {acc};
    border-radius: 3px;
}}
QSlider::handle:horizontal {{
    background: {acc2};
    border: 2px solid {bg};
    width: 14px;
    height: 14px;
    margin: -5px 0;
    border-radius: 8px;
}}
QSlider::handle:horizontal:hover {{
    background: {acc};
}}
QTabWidget::pane {{
    border: 1px solid {bdr};
    border-radius: 7px;
    background-color: {surf};
    top: -1px;
}}
QTabBar::tab {{
    background-color: {tab_bg};
    color: {muted};
    padding: 7px 10px;
    border: 1px solid {bdr};
    border-bottom: 2px solid transparent;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    margin-right: 2px;
    font-size: 11px;
    font-weight: 600;
}}
QTabBar::tab:hover {{
    background-color: {hover_bg};
    color: {txt};
}}
QTabBar::tab:selected {{
    background-color: {card};
    color: {txt};
    border-color: {hover_bdr};
    border-bottom: 2px solid {acc2};
    font-weight: 700;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 9px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: {scroll_thumb};
    min-height: 28px;
    border-radius: 4px;
}}
QScrollBar::handle:vertical:hover {{
    background: {scroll_hover};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: none;
    height: 0px;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 9px;
    margin: 2px;
}}
QScrollBar::handle:horizontal {{
    background: {scroll_thumb};
    min-width: 28px;
    border-radius: 4px;
}}
QScrollBar::handle:horizontal:hover {{
    background: {scroll_hover};
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    background: none;
    width: 0px;
}}
QStatusBar {{
    background-color: {bg_deep};
    color: {muted};
    border-top: 1px solid {bdr};
    font-size: 11px;
    padding: 2px 6px;
}}
QStatusBar::item {{
    border: none;
}}
QStatusBar QLabel {{
    background-color: {card};
    color: {txt};
    border: 1px solid {bdr};
    border-radius: 5px;
    padding: 2px 9px;
    margin: 1px 3px;
    font-size: 11px;
    font-weight: 600;
}}
"""


APP_STYLESHEET = build_app_stylesheet()

TOOL_ICONS = {
    "select": '<path d="M5 3l12 9-5.5 1.2L14 19l-2.3 1-2.5-5.8L5 18z" fill="#e5e7eb"/>',
    "eraser": '<path d="M15.5 4.5l4 4L10 18H5.5l-2-2 12-11.5zM6.5 16H9l6.5-6.5-2-2L5 16h1.5z" fill="#e5e7eb"/><path d="M12 18h8" stroke="#e5e7eb" stroke-width="2" stroke-linecap="round"/>',
    "measure": '<path d="M3 17L17 3l4 4L7 21H3v-4zm5-5l2 2m3-3l2 2m-8 2l2 2" stroke="#f59e0b" stroke-width="2" stroke-linecap="round" fill="none"/>',
    "template": '<circle cx="12" cy="12" r="8" fill="rgba(239,68,68,0.28)" stroke="#ef4444" stroke-width="2" stroke-dasharray="3 2"/><circle cx="12" cy="12" r="2" fill="#ef4444"/>',
    "pen": '<path d="M15.2 3.8l5 5L8 21H3v-5L15.2 3.8zm-1.4 2.8L5 15.4V19h3.6l8.8-8.8-3.6-3.6z" fill="#e5e7eb"/>',
    "line": '<line x1="4" y1="20" x2="20" y2="4" stroke="#e5e7eb" stroke-width="2.4" stroke-linecap="round"/><circle cx="4" cy="20" r="2.2" fill="#3b82f6"/><circle cx="20" cy="4" r="2.2" fill="#3b82f6"/>',
    "rect": '<rect x="4" y="5" width="16" height="14" rx="1.5" fill="none" stroke="#e5e7eb" stroke-width="2.2"/>',
    "chalk": '<path d="M4 17c3-5 6 3 9-3s4 4 7-1" fill="none" stroke="#22d3ee" stroke-width="2.4" stroke-linecap="round"/><path d="M16 4l4 4-8 8H8v-4l8-8z" fill="#e5e7eb"/>',
    "terrain": '<path d="M2 19l6-10 4.5 6.5L16 11l6 8H2z" fill="#e5e7eb"/><circle cx="17.5" cy="6.5" r="2.2" fill="#e5e7eb"/>',
    "road": '<path d="M7 3L3 21h18L17 3H7zm5 2v3m0 3v3m0 3v3" stroke="#e5e7eb" stroke-width="2" stroke-linecap="round" fill="none"/>',
    "building": '<path d="M3 10.5L12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1v-9.5z" fill="#e5e7eb"/>',
    "fence": '<path d="M5 5v14M12 5v14M19 5v14M3 9h18M3 15h18" stroke="#e5e7eb" stroke-width="2.2" stroke-linecap="round"/>',
    "door": '<rect x="6" y="3" width="12" height="18" rx="1" fill="none" stroke="#f59e0b" stroke-width="2.2"/><circle cx="15" cy="12" r="1.5" fill="#f59e0b"/>',
    "doorwall": '<path d="M3 6h6v12H3z" fill="none" stroke="#60a5fa" stroke-width="2"/><rect x="12" y="4" width="9" height="16" rx="1" fill="none" stroke="#f59e0b" stroke-width="2.2"/><circle cx="19" cy="12" r="1.5" fill="#f59e0b"/>',
    "prop": '<rect x="3" y="8" width="18" height="8" rx="3" fill="#e5e7eb"/><circle cx="7" cy="17" r="2.2" fill="#93c5fd"/><circle cx="17" cy="17" r="2.2" fill="#93c5fd"/>',
    "token": '<circle cx="12" cy="8" r="4" fill="#e5e7eb"/><path d="M5 20c0-3.8 3.1-6.5 7-6.5s7 2.7 7 6.5" fill="#e5e7eb"/>',
    "reveal": '<path d="M2 12s3.8-6 10-6 10 6 10 6-3.8 6-10 6-10-6-10-6z" fill="none" stroke="#22d3ee" stroke-width="2.2"/><circle cx="12" cy="12" r="3" fill="#22d3ee"/>',
    "pin": '<path d="M12 2a6 6 0 0 0-6 6c0 4.5 6 13 6 13s6-8.5 6-13a6 6 0 0 0-6-6z" fill="#f59e0b" stroke="#111827" stroke-width="1.5"/><circle cx="12" cy="8" r="2.2" fill="#111827"/>',
    "hazard": '<path d="M12 3L2 20h20L12 3z" fill="rgba(239,68,68,0.28)" stroke="#ef4444" stroke-width="2" stroke-linejoin="round"/><path d="M12 9v5" stroke="#fde047" stroke-width="2" stroke-linecap="round"/><circle cx="12" cy="17" r="1.2" fill="#fde047"/>',
    "prefab": '<rect x="3" y="3" width="8" height="8" rx="1.5" fill="#60a5fa"/><rect x="13" y="3" width="8" height="8" rx="1.5" fill="#34d399"/><rect x="3" y="13" width="8" height="8" rx="1.5" fill="#f59e0b"/><rect x="13" y="13" width="8" height="8" rx="1.5" fill="none" stroke="#e5e7eb" stroke-width="1.8" stroke-dasharray="2 2"/>',
    "night": '<path d="M19.5 14.5A7.5 7.5 0 0 1 9.5 4.5a7.5 7.5 0 1 0 10 10z" fill="#93c5fd"/>',
    "laser": '<circle cx="12" cy="12" r="4" fill="#ef4444"/><circle cx="12" cy="12" r="8" fill="none" stroke="#ef4444" stroke-width="1.8" stroke-dasharray="3 2"/>',
    "world": '<circle cx="12" cy="12" r="9" fill="none" stroke="#38bdf8" stroke-width="2"/><path d="M3.5 12h17M12 3a13 13 0 0 1 0 18M12 3a13 13 0 0 0 0 18" fill="none" stroke="#38bdf8" stroke-width="1.6"/>',
    "dungeon": '<rect x="3" y="4" width="7" height="7" rx="1" fill="none" stroke="#fbbf24" stroke-width="2"/><rect x="14" y="13" width="7" height="7" rx="1" fill="none" stroke="#fbbf24" stroke-width="2"/><path d="M10 7.5h5v5.5" fill="none" stroke="#fbbf24" stroke-width="2"/>',
    "roster": '<circle cx="9" cy="8" r="3.2" fill="#a78bfa"/><path d="M3.5 19c0-3 2.4-5 5.5-5s5.5 2 5.5 5" fill="#a78bfa"/><circle cx="16.5" cy="9.5" r="2.4" fill="#c4b5fd"/><path d="M15 19c0-2.1 1.5-3.6 3.5-3.6 1 0 1.8.4 2.4 1" fill="none" stroke="#c4b5fd" stroke-width="1.8"/>',
    "tv": '<rect x="2.5" y="4.5" width="19" height="13" rx="2" fill="none" stroke="#34d399" stroke-width="2"/><path d="M8 20.5h8M12 17.5v3" stroke="#34d399" stroke-width="2" stroke-linecap="round"/>',
    "web": '<circle cx="12" cy="12" r="3" fill="#22d3ee"/><path d="M7.8 7.8a6 6 0 0 0 0 8.4M16.2 7.8a6 6 0 0 1 0 8.4M4.8 4.8a10.2 10.2 0 0 0 0 14.4M19.2 4.8a10.2 10.2 0 0 1 0 14.4" fill="none" stroke="#22d3ee" stroke-width="1.9" stroke-linecap="round"/>',
    "panels": '<rect x="3" y="4" width="18" height="16" rx="2" fill="none" stroke="#cbd5e1" stroke-width="2"/><line x1="14.5" y1="4" x2="14.5" y2="20" stroke="#cbd5e1" stroke-width="2"/>',
    "sliders": '<line x1="4" y1="7" x2="20" y2="7" stroke="#cbd5e1" stroke-width="2" stroke-linecap="round"/><circle cx="9" cy="7" r="2.2" fill="#60a5fa"/><line x1="4" y1="17" x2="20" y2="17" stroke="#cbd5e1" stroke-width="2" stroke-linecap="round"/><circle cx="15" cy="17" r="2.2" fill="#60a5fa"/>',
    "palette": '<path d="M12 3a9 9 0 0 0 0 18h1.5a2.5 2.5 0 0 0 0-5H13a1.5 1.5 0 0 1 0-3h3.5A4.5 4.5 0 0 0 21 8.5C21 5.46 16.97 3 12 3z" fill="none" stroke="#cbd5e1" stroke-width="1.8"/><circle cx="7.5" cy="10.5" r="1.4" fill="#38bdf8"/><circle cx="10.5" cy="7.2" r="1.4" fill="#f59e0b"/><circle cx="15" cy="7.5" r="1.4" fill="#ec4899"/><circle cx="7.8" cy="14.8" r="1.4" fill="#4ade80"/>',
}


def make_icon(key):
    body = TOOL_ICONS.get(key, "")
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">{body}</svg>'
    pm = QPixmap(24, 24)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    QSvgRenderer(QByteArray(svg.encode("utf-8"))).render(p)
    p.end()
    return QIcon(pm)




# (label, feet per grid square): the first three are the play scales, the rest are zoom-out levels
LEVELS = [("5 ft", 5), ("10 ft", 10), ("20 ft", 20), ("100 ft", 100), ("500 ft", 500),
          ("1 mile", 5280), ("5 miles", 26400)]
MIN_SQUARE_PX = 24     # the finest scale whose squares are at least this big on screen is used
JUMP_PX = 36           # on-screen square size when jumping to a scale from the toolbar
ZOOM_MIN, ZOOM_MAX = 3e-5, 8.0

TERRAIN = {"Grass": "#9cc77a", "Forest": "#3f7d4a", "Water": "#5b9bd5", "Sand": "#e3d3a1",
           "Farmland": "#cdbb6f", "Scrub": "#c2b280", "Rock": "#8d8d8d", "Snow": "#f1f5f9"}

BASE_DIR = Path(__file__).resolve().parent
if IS_FROZEN:
    MAPS_DIR = data_path("maps")
    ASSETS_DIR = seed_data_dir("assets")
else:
    MAPS_DIR, ASSETS_DIR = BASE_DIR / "maps", BASE_DIR / "assets"
PROPS_DIR, TOKENS_DIR = ASSETS_DIR / "props", ASSETS_DIR / "tokens"


class Zoom:
    dm = 1.0      # the DM view's current zoom (used to size the player-frame grab handle)
    tv = 0.0      # the player view's current zoom (0 while the player screen is closed)
    dm_nav = False  # True while DM view is actively zooming/panning (reliable even when widget=None)
    tv_nav = False  # True while Player view is actively zooming/panning
    painting_player_view = False  # True whenever PlayerView is painting or rendering a proxy (even when widget=None!)
    baking_surround = False       # True while baking the low-res 3x3 off-screen surround buffer


def is_player_paint(widget=None) -> bool:
    """Authoritative check for whether QPainter is currently rendering the Player Screen."""
    return bool(Zoom.painting_player_view) or (widget is not None and bool(widget.property("player_view")))


class Tokens:
    min_dm = 28   # smallest a token is drawn on the DM screen, in pixels
    min_tv = 44   # smallest a token is drawn on the player screen, in pixels


FLOOR_ORDER = ("B1", "1F", "2F", "3F", "Roof")


class Floors:
    active = "1F"
    show_ghost = True


FORTIFICATION_PRESETS = [
    ("Glass Window (5 HP)", 5),
    ("Interior Wood Door (8 HP)", 8),
    ("Exterior Door / Light Barricade (15 HP)", 15),
    ("Boarded Door / Heavy Barricade (18 HP)", 18),
    ("Reinforced Metal / Concrete (30 HP)", 30),
]

HAZARD_PRESETS = {
    "fire":  {"name": "Fire / Molotov (2×2 sq)",      "shape": "square", "size_sq": 2,  "color": "#f97316"},
    "blast": {"name": "Blast / Explosion (2×2 sq)",   "shape": "circle", "size_sq": 2,  "color": "#ef4444"},
    "acid":  {"name": "Bloater Rupture / Acid (3×3)", "shape": "circle", "size_sq": 3,  "color": "#84cc16"},
    "smoke": {"name": "Smoke / Tear Gas (3×3 sq)",    "shape": "circle", "size_sq": 3,  "color": "#94a3b8"},
    "noise": {"name": "Noise Radius Ring (12 sq)",    "shape": "ring",   "size_sq": 12, "color": "#facc15"},
}

PIN_CATEGORIES = {
    "Quest / Objective": "#f59e0b",
    "Safehouse":         "#22c55e",
    "Danger / Horde":    "#ef4444",
    "Loot / Cache":      "#38bdf8",
    "NPC / Faction":     "#a855f7",
    "Note":              "#e2e8f0",
}

LIGHT_PRESETS = [
    ("None (No Light)",                      0,  360, "#fef08a"),
    ("Tactical Flashlight (30 ft · 60°)",   30,   60, "#e0f2fe"),
    ("Torch / Lantern (20 ft)",             20,  360, "#fb923c"),
    ("Campfire / Brazier (30 ft)",          30,  360, "#f97316"),
    ("Road Flare (40 ft)",                  40,  360, "#ef4444"),
]


def level_for_zoom(z):
    for i, (_, ft) in enumerate(LEVELS):
        if ft * UNITS_PER_FT * z >= MIN_SQUARE_PX:
            return i
    return len(LEVELS) - 1


def fmt_len(units):
    ft = units / UNITS_PER_FT
    return f"{ft / 5280:.1f} mi" if ft >= 2640 else f"{ft:,.0f} ft"



GENRE_CATEGORIES = {
    "apocalypse": [
        {"name": "Hero", "color": "#3b82f6", "size": 1, "player": True, "numbered": False},
        {"name": "Ally", "color": "#22c55e", "size": 1, "player": False, "numbered": False},
        {"name": "NPC", "color": "#eab308", "size": 1, "player": False, "numbered": False},
        {"name": "Walker", "color": "#7c8a5a", "size": 1, "player": False, "numbered": True},
        {"name": "Runner", "color": "#c2410c", "size": 1, "player": False, "numbered": True},
        {"name": "Brute", "color": "#7f1d1d", "size": 2, "player": False, "numbered": True},
        {"name": "Raider", "color": "#ef4444", "size": 1, "player": False, "numbered": True},
        {"name": "Object", "color": "#6b7280", "size": 1, "player": False, "numbered": False},
    ],
    "fantasy": [
        {"name": "Adventurer", "color": "#3b82f6", "size": 1, "player": True, "numbered": False},
        {"name": "Companion", "color": "#22c55e", "size": 1, "player": False, "numbered": False},
        {"name": "Townsfolk", "color": "#eab308", "size": 1, "player": False, "numbered": False},
        {"name": "Goblin", "color": "#4d7c0f", "size": 1, "player": False, "numbered": True},
        {"name": "Bandit", "color": "#dc2626", "size": 1, "player": False, "numbered": True},
        {"name": "Ogre", "color": "#7f1d1d", "size": 2, "player": False, "numbered": True},
        {"name": "Dragon", "color": "#991b1b", "size": 3, "player": False, "numbered": False},
        {"name": "Chest / Prop", "color": "#6b7280", "size": 1, "player": False, "numbered": False},
    ],
    "scifi": [
        {"name": "Runner", "color": "#06b6d4", "size": 1, "player": True, "numbered": False},
        {"name": "Contact", "color": "#22c55e", "size": 1, "player": False, "numbered": False},
        {"name": "Citizen", "color": "#eab308", "size": 1, "player": False, "numbered": False},
        {"name": "Sec-Drone", "color": "#f97316", "size": 1, "player": False, "numbered": True},
        {"name": "Cyborg", "color": "#ef4444", "size": 1, "player": False, "numbered": True},
        {"name": "Mech", "color": "#7f1d1d", "size": 2, "player": False, "numbered": True},
        {"name": "Turret", "color": "#64748b", "size": 1, "player": False, "numbered": True},
        {"name": "Terminal", "color": "#6b7280", "size": 1, "player": False, "numbered": False},
    ],
    "western": [
        {"name": "Posse", "color": "#3b82f6", "size": 1, "player": True, "numbered": False},
        {"name": "Deputy", "color": "#22c55e", "size": 1, "player": False, "numbered": False},
        {"name": "Townsfolk", "color": "#eab308", "size": 1, "player": False, "numbered": False},
        {"name": "Outlaw", "color": "#ef4444", "size": 1, "player": False, "numbered": True},
        {"name": "Gunslinger", "color": "#c2410c", "size": 1, "player": False, "numbered": True},
        {"name": "Mount / Horse", "color": "#854d0e", "size": 2, "player": False, "numbered": True},
        {"name": "Stagecoach", "color": "#713f12", "size": 3, "player": False, "numbered": False},
        {"name": "Barrel / Cover", "color": "#6b7280", "size": 1, "player": False, "numbered": False},
    ],
}
DEFAULT_CATEGORIES = GENRE_CATEGORIES["apocalypse"]
CATEGORY_FILE = ASSETS_DIR / "token_categories.json"


def load_categories():
    try:
        with open(CATEGORY_FILE) as f:
            cats = json.load(f)
        cats = [c for c in cats if isinstance(c, dict) and {"name", "color", "size"} <= c.keys()]
        if cats:
            return cats
    except (OSError, ValueError, TypeError):
        pass
    return [dict(c) for c in DEFAULT_CATEGORIES]


def save_categories(cats):
    try:
        ASSETS_DIR.mkdir(exist_ok=True)
        with open(CATEGORY_FILE, "w") as f:
            json.dump(cats, f, indent=2)
    except OSError:
        pass


def spiral_offsets(n):
    """The first n cell offsets of an outward square spiral: (0,0), (1,0), (1,1), (0,1), (-1,1), ..."""
    out, x, y, dx, dy = [], 0, 0, 1, 0
    seg, walked, turns = 1, 0, 0
    while len(out) < n:
        out.append((x, y))
        x, y = x + dx, y + dy
        walked += 1
        if walked == seg:
            walked = 0
            dx, dy = -dy, dx
            turns += 1
            if turns % 2 == 0:
                seg += 1
    return out


def swatch(button, color):
    button.setStyleSheet(
        f"background:{QColor(color).name()}; border:1px solid #6b7280; border-radius:4px; min-height:22px;"
    )


def auto_initials(name):
    words = re.findall(r"[^\W\d_]+", name)
    num = re.search(r"(\d+)\s*$", name)
    if not words:
        ini = ""
    elif len(words) == 1:
        ini = words[0][0].upper() if num else words[0][:2].capitalize()
    else:
        ini = (words[0][0] + words[1][0]).upper()
    return ini + (num.group(1) if num else "")


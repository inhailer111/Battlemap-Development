"""Live Theme Color Customizer dialog for InfinityGrid Tabletop."""
import re
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QDialog, QFrame, QGridLayout, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)
from core.theme import (
    ACTIVE_THEME, DEFAULT_THEME, THEME_FIELDS, THEME_PRESETS,
    contrast_text, sanitize_theme,
)

_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def _make_preset_icon(bg: str, accent: str, accent2: str) -> QIcon:
    pm = QPixmap(34, 16)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    for i, col in enumerate((bg, accent, accent2)):
        p.setPen(QColor("#475569"))
        p.setBrush(QColor(col))
        p.drawEllipse(1 + i * 11, 2, 11, 11)
    p.end()
    return QIcon(pm)


class ThemeCustomizerDialog(QDialog):
    """Allows the GM to pick any preset or customize every UI color with live instant preview."""

    def __init__(self, main, parent=None):
        super().__init__(parent or main)
        self.main = main
        self.setWindowTitle("Customize Theme Colors")
        self.resize(560, 620)
        self._original_theme = sanitize_theme(ACTIVE_THEME)
        self._working = sanitize_theme(ACTIVE_THEME)
        self._swatches = {}
        self._hex_edits = {}
        self._accepted_save = False

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        hdr = QLabel("<b>Theme Color Studio</b> — Pick a preset or customize any color freely. Changes preview live.")
        hdr.setWordWrap(True)
        root.addWidget(hdr)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        body = QWidget()
        blay = QVBoxLayout(body)
        blay.setContentsMargins(2, 2, 6, 4)
        blay.setSpacing(10)

        # ---- 1. Quick Presets
        gb_pre = QGroupBox("Quick Theme Presets")
        pg = QGridLayout(gb_pre)
        pg.setSpacing(6)
        for idx, (pname, pvals) in enumerate(THEME_PRESETS.items()):
            btn = QPushButton(pname.replace("&", "&&"))
            btn.setIcon(_make_preset_icon(pvals["bg_dark"], pvals["accent"], pvals["accent_secondary"]))
            btn.setCursor(Qt.PointingHandCursor)
            btn.setMinimumHeight(32)
            btn.clicked.connect(lambda _=False, n=pname, d=pvals: self._apply_preset(n, d))
            pg.addWidget(btn, idx // 2, idx % 2)
        blay.addWidget(gb_pre)

        # ---- 2. Individual Color Pickers
        gb_cols = QGroupBox("Custom Color Palette (Click Any Swatch or Type #RRGGBB)")
        cg = QGridLayout(gb_cols)
        cg.setHorizontalSpacing(10)
        cg.setVerticalSpacing(7)

        for row, (key, title, desc) in enumerate(THEME_FIELDS):
            lbl = QLabel(f"<b>{title}</b><br><span style='font-size:10px; opacity:0.75;'>{desc}</span>")
            lbl.setWordWrap(True)

            sw = QPushButton()
            sw.setFixedSize(72, 28)
            sw.setCursor(Qt.PointingHandCursor)
            sw.setToolTip(f"Pick color for {title}")
            sw.clicked.connect(lambda _=False, k=key, t=title: self._pick_color(k, t))

            he = QLineEdit()
            he.setMaxLength(7)
            he.setFixedWidth(84)
            he.setPlaceholderText("#000000")
            he.textEdited.connect(lambda txt, k=key: self._on_hex_typed(k, txt))

            cg.addWidget(lbl, row, 0)
            cg.addWidget(sw, row, 1)
            cg.addWidget(he, row, 2)
            self._swatches[key] = sw
            self._hex_edits[key] = he

        blay.addWidget(gb_cols)

        # ---- 3. Player Screen Sync Option
        self.sync_chk = QCheckBox("Sync custom theme colors to Local F10 & Web Player Screens (LAN / Relay)")
        self.sync_chk.setChecked(bool(self._working.get("sync_players", True)))
        self.sync_chk.toggled.connect(self._on_sync_toggled)
        blay.addWidget(self.sync_chk)
        blay.addStretch()

        scroll.setWidget(body)
        root.addWidget(scroll, 1)

        # ---- Footer
        foot = QHBoxLayout()
        foot.setSpacing(8)
        b_reset = QPushButton("Reset to Default")
        b_reset.setProperty("variant", "danger")
        b_reset.setCursor(Qt.PointingHandCursor)
        b_reset.clicked.connect(self._reset_default)
        foot.addWidget(b_reset)
        foot.addStretch()

        b_cancel = QPushButton("Cancel")
        b_cancel.setCursor(Qt.PointingHandCursor)
        b_cancel.clicked.connect(self.reject)
        foot.addWidget(b_cancel)

        b_save = QPushButton("Save Theme")
        b_save.setProperty("variant", "primary")
        b_save.setCursor(Qt.PointingHandCursor)
        b_save.clicked.connect(self._save_and_accept)
        foot.addWidget(b_save)
        root.addLayout(foot)

        self._refresh_controls()

    def _style_swatch(self, key: str, hex_col: str):
        btn = self._swatches[key]
        fg = contrast_text(hex_col)
        btn.setText(hex_col.upper())
        btn.setStyleSheet(
            f"QPushButton {{ background-color: {hex_col}; color: {fg}; "
            f"border: 1px solid #64748b; border-radius: 6px; font-weight: 700; font-size: 10px; }}"
        )

    def _refresh_controls(self):
        for key, _, _ in THEME_FIELDS:
            val = self._working[key]
            self._style_swatch(key, val)
            he = self._hex_edits[key]
            he.blockSignals(True)
            he.setText(val)
            he.blockSignals(False)
        self.sync_chk.blockSignals(True)
        self.sync_chk.setChecked(bool(self._working.get("sync_players", True)))
        self.sync_chk.blockSignals(False)

    def _preview_live(self):
        if hasattr(self.main, "apply_theme"):
            self.main.apply_theme(self._working, persist=False)

    def _apply_preset(self, name: str, vals: dict):
        sync = self._working.get("sync_players", True)
        self._working = sanitize_theme({**vals, "sync_players": sync, "preset_name": name})
        self._refresh_controls()
        self._preview_live()

    def _pick_color(self, key: str, title: str):
        initial = QColor(self._working[key])
        col = QColorDialog.getColor(initial, self, f"Choose {title}")
        if col.isValid():
            self._working[key] = col.name().lower()
            self._working["preset_name"] = "Custom"
            self._style_swatch(key, self._working[key])
            he = self._hex_edits[key]
            he.blockSignals(True)
            he.setText(self._working[key])
            he.blockSignals(False)
            self._preview_live()

    def _on_hex_typed(self, key: str, text: str):
        t = text.strip()
        if not t.startswith("#") and len(t) == 6:
            t = "#" + t
        if _HEX_RE.match(t):
            self._working[key] = t.lower()
            self._working["preset_name"] = "Custom"
            self._style_swatch(key, self._working[key])
            self._preview_live()

    def _on_sync_toggled(self, checked: bool):
        self._working["sync_players"] = bool(checked)
        self._preview_live()

    def _reset_default(self):
        self._working = sanitize_theme({**DEFAULT_THEME, "sync_players": True, "preset_name": "Midnight Tactical (Default)"})
        self._refresh_controls()
        self._preview_live()

    def _save_and_accept(self):
        self._accepted_save = True
        if hasattr(self.main, "apply_theme"):
            self.main.apply_theme(self._working, persist=True)
        self.accept()

    def reject(self):
        if not self._accepted_save and hasattr(self.main, "apply_theme"):
            self.main.apply_theme(self._original_theme, persist=False)
        super().reject()

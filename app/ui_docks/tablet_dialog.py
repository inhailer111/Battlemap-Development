"""XP-Pen Artist 13.3 Pro & Pen Display Setup Dialog with Live Stylus Pressure Test Pad."""
from PySide6.QtCore import Qt, QEvent, QPointF, QRectF
from PySide6.QtGui import QColor, QPainter, QPen, QPointingDevice
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFormLayout, QFrame, QGroupBox,
    QHBoxLayout, QLabel, QProgressBar, QPushButton, QSpinBox,
    QVBoxLayout, QWidget,
)

from core.tablet import (
    PRESSURE_PRESETS,
    TABLET_CFG,
    detect_displays,
    pressure_width_multiplier,
    save_tablet_cfg,
)


class StylusTestPad(QFrame):
    """Live pressure-sensitive drawing pad to verify XP-Pen stylus pressure, tilt, and eraser switch."""

    def __init__(self, on_telemetry=None, parent=None):
        super().__init__(parent)
        self._on_telemetry = on_telemetry
        self._strokes = []  # list of list[(QPointF, float_width_mult, bool_eraser)]
        self._cur = None
        self.setFixedHeight(104)
        self.setAttribute(Qt.WA_TabletTracking, True)
        self.setMouseTracking(True)
        self.setStyleSheet(
            "QFrame { background:#0b101b; border:1px solid #334155; border-radius:8px; }"
        )

    def clear_pad(self):
        self._strokes.clear()
        self._cur = None
        self.update()

    def _emit_info(self, source: str, pressure: float, tx: float = 0.0, ty: float = 0.0, eraser: bool = False):
        if callable(self._on_telemetry):
            self._on_telemetry(source, pressure, tx, ty, eraser)

    def tabletEvent(self, e):
        et = e.type()
        pos = e.position()
        pr = max(0.0, min(1.0, float(e.pressure())))
        tx = float(e.xTilt())
        ty = float(e.yTilt())
        is_er = (e.pointerType() == QPointingDevice.PointerType.Eraser)
        src = "Stylus (Eraser)" if is_er else "XP-Pen Stylus"
        self._emit_info(src, pr, tx, ty, is_er)

        if et == QEvent.TabletPress:
            wm = pressure_width_multiplier(max(0.05, pr))
            self._cur = [(pos, wm, is_er)]
            self._strokes.append(self._cur)
            if len(self._strokes) > 40:
                del self._strokes[:-40]
            self.update()
            e.accept()
            return
        if et == QEvent.TabletMove:
            if self._cur is not None and pr > 0.0:
                wm = pressure_width_multiplier(pr)
                self._cur.append((pos, wm, is_er))
                self.update()
            e.accept()
            return
        if et == QEvent.TabletRelease:
            self._cur = None
            e.accept()
            return
        super().tabletEvent(e)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            pos = e.position()
            self._cur = [(pos, 1.0, False)]
            self._strokes.append(self._cur)
            self._emit_info("Mouse", 1.0, 0.0, 0.0, False)
            self.update()
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._cur is not None and (e.buttons() & Qt.LeftButton):
            self._cur.append((e.position(), 1.0, False))
            self.update()
            e.accept()
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        self._cur = None
        super().mouseReleaseEvent(e)

    def paintEvent(self, e):
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        if not self._strokes:
            p.setPen(QColor("#64748b"))
            p.drawText(
                self.rect(),
                Qt.AlignCenter,
                "Draw here with your XP-Pen Artist 13.3 Pro stylus to test pressure & eraser...",
            )
        for st in self._strokes:
            if len(st) < 2:
                if st:
                    pt, wm, is_er = st[0]
                    col = QColor("#f43f5e") if is_er else QColor("#38bdf8")
                    p.setPen(QPen(col, max(2.0, 6.0 * wm), Qt.SolidLine, Qt.RoundCap))
                    p.drawPoint(pt)
                continue
            for i in range(len(st) - 1):
                a, wa, is_er = st[i]
                b, wb, _ = st[i + 1]
                col = QColor("#f43f5e") if is_er else QColor("#38bdf8")
                w = max(1.5, 6.5 * 0.5 * (wa + wb))
                p.setPen(QPen(col, w, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.drawLine(a, b)
        p.end()


class TabletSetupDialog(QDialog):
    """Dedicated configuration & quick-setup studio for XP-Pen Artist 13.3 Pro and pen displays."""

    def __init__(self, main_window, parent=None):
        super().__init__(parent or main_window)
        self.main = main_window
        self.setWindowTitle("Pen Display & Stylus Setup — XP-Pen Artist 13.3 Pro")
        self.setMinimumWidth(560)
        self._displays = []

        root = QVBoxLayout(self)
        root.setSpacing(10)

        hdr = QLabel(
            "<b style='font-size:14px;'>XP-Pen Artist 13.3 Pro &amp; Pen Display Studio</b><br>"
            "<span style='color:#94a3b8;'>Native 8,192-level stylus pressure, auto-eraser switch, "
            "barrel-button pan, Red Dial zoom/brush size, and one-click pen display routing.</span>"
        )
        hdr.setWordWrap(True)
        root.addWidget(hdr)

        # ---- 1. Pen Display Routing & 13.3" Layout
        gb_disp = QGroupBox('1. Pen Display Screen && 13.3" Workspace')
        dlay = QVBoxLayout(gb_disp)
        row_d = QHBoxLayout()
        self.disp_combo = QComboBox()
        b_ref = QPushButton("Refresh")
        b_ref.setFixedWidth(74)
        b_ref.clicked.connect(self._refresh_displays)
        row_d.addWidget(self.disp_combo, 1)
        row_d.addWidget(b_ref)
        dlay.addLayout(row_d)

        row_act = QHBoxLayout()
        b_move = QPushButton("Move GM Canvas to Pen Display")
        b_move.setStyleSheet("background:#1d4ed8; color:#fff; font-weight:bold; padding:6px 10px;")
        b_move.clicked.connect(lambda: self._move_to_selected_display(maximize=True))
        b_win = QPushButton("Move (Windowed)")
        b_win.clicked.connect(lambda: self._move_to_selected_display(maximize=False))
        row_act.addWidget(b_move, 2)
        row_act.addWidget(b_win, 1)
        dlay.addLayout(row_act)

        self.compact_chk = QCheckBox("13.3\" Compact Canvas Mode (collapse side panels for maximum drawing space)")
        self.compact_chk.setChecked(bool(TABLET_CFG.get("compact_13_mode", False)))
        self.compact_chk.toggled.connect(self._on_compact_toggled)
        dlay.addWidget(self.compact_chk)
        root.addWidget(gb_disp)

        # ---- 2. Stylus Sensitivity & Ergonomics
        gb_sty = QGroupBox("2. Stylus Pressure, Auto-Eraser && Anti-Jitter")
        form = QFormLayout(gb_sty)
        form.setSpacing(6)

        self.enable_chk = QCheckBox("Enable native tablet / stylus input (QTabletEvent)")
        self.enable_chk.setChecked(bool(TABLET_CFG.get("enabled", True)))
        form.addRow(self.enable_chk)

        self.pressure_chk = QCheckBox("Variable pressure stroke width on Pen && Chalk tools")
        self.pressure_chk.setChecked(bool(TABLET_CFG.get("pressure_enabled", True)))
        form.addRow(self.pressure_chk)

        self.preset_combo = QComboBox()
        self.preset_combo.addItems(list(PRESSURE_PRESETS.keys()))
        cur_p = str(TABLET_CFG.get("pressure_preset", "Balanced (Artist 13.3 Pro)"))
        if cur_p in PRESSURE_PRESETS:
            self.preset_combo.setCurrentText(cur_p)
        form.addRow("Pressure Feel:", self.preset_combo)

        self.eraser_chk = QCheckBox("Auto-switch to Eraser when stylus toggles to Eraser mode")
        self.eraser_chk.setChecked(bool(TABLET_CFG.get("auto_eraser", True)))
        form.addRow(self.eraser_chk)

        self.jitter_spin = QSpinBox()
        self.jitter_spin.setRange(0, 16)
        self.jitter_spin.setSuffix(" px")
        self.jitter_spin.setValue(int(TABLET_CFG.get("jitter_deadzone_px", 6)))
        self.jitter_spin.setToolTip(
            "Prevents small stylus hand-tremors from accidentally dragging tokens on tap "
            "or triggering right-click menus while panning with the stylus barrel button."
        )
        form.addRow("Tap Stabilizer:", self.jitter_spin)

        for w in (self.enable_chk, self.pressure_chk, self.eraser_chk):
            w.toggled.connect(self._apply_live)
        self.preset_combo.currentTextChanged.connect(self._apply_live)
        self.jitter_spin.valueChanged.connect(self._apply_live)
        root.addWidget(gb_sty)

        # ---- 3. Live Stylus Pressure Test Pad
        gb_test = QGroupBox("3. Live Stylus Pressure && Tilt Test Pad")
        tlay = QVBoxLayout(gb_test)
        tlay.setSpacing(8)
        self.pad = StylusTestPad(on_telemetry=self._on_telemetry)
        tlay.addWidget(self.pad)
        trow = QHBoxLayout()
        self.tele_lbl = QLabel("Waiting for stylus input...")
        self.tele_lbl.setStyleSheet("color:#94a3b8; font-size:11px;")
        self.pbar = QProgressBar()
        self.pbar.setRange(0, 100)
        self.pbar.setValue(0)
        self.pbar.setFixedWidth(130)
        self.pbar.setTextVisible(True)
        self.pbar.setFormat("%p%")
        b_clr = QPushButton("Clear")
        b_clr.setFixedWidth(60)
        b_clr.clicked.connect(self.pad.clear_pad)
        trow.addWidget(self.tele_lbl, 1)
        trow.addWidget(self.pbar)
        trow.addWidget(b_clr)
        tlay.addLayout(trow)
        root.addWidget(gb_test)

        # ---- 4. XP-Pen Artist 13.3 Pro Hardware Cheat Sheet
        gb_keys = QGroupBox("4. Recommended XP-Pen Artist 13.3 Pro ExpressKeys && Red Dial")
        klay = QVBoxLayout(gb_keys)
        cheat = QLabel(
            "<table cellspacing='4' cellpadding='2' width='100%' style='font-size:11px;'>"
            "<tr><td><b>Red Dial:</b></td><td>Zoom (Scroll Wheel / Ctrl+±) &nbsp;&bull;&nbsp; Brush Size (<b>[</b> / <b>]</b>)</td></tr>"
            "<tr><td><b>Stylus Buttons:</b></td><td>Lower: <b>Right-Click</b> (Hold &amp; Drag to Pan / Tap for Menu) &nbsp;&bull;&nbsp; Upper: <b>Pen/Eraser Toggle</b></td></tr>"
            "<tr><td><b>K1–K4 (Top):</b></td><td><b>V</b> Select &nbsp;|&nbsp; <b>P</b> Pen &nbsp;|&nbsp; <b>C</b> Chalk &nbsp;|&nbsp; <b>E</b> Eraser</td></tr>"
            "<tr><td><b>K5–K8 (Bot):</b></td><td><b>M</b> Ruler &nbsp;|&nbsp; <b>T</b> Token &nbsp;|&nbsp; <b>Space</b> Pan &nbsp;|&nbsp; <b>Ctrl+Z</b> Undo</td></tr>"
            "</table>"
        )
        cheat.setWordWrap(True)
        klay.addWidget(cheat)
        root.addWidget(gb_keys)

        # ---- Bottom Buttons
        brow = QHBoxLayout()
        brow.addStretch(1)
        b_close = QPushButton("Done")
        b_close.setFixedWidth(96)
        b_close.clicked.connect(self.accept)
        brow.addWidget(b_close)
        root.addLayout(brow)

        self._refresh_displays()

    def _refresh_displays(self):
        self._displays = detect_displays()
        self.disp_combo.blockSignals(True)
        self.disp_combo.clear()
        best_idx = 0
        best_score = -1
        pref = str(TABLET_CFG.get("preferred_display", "") or "")
        for i, d in enumerate(self._displays):
            self.disp_combo.addItem(d["label"], i)
            if pref and d["name"] == pref:
                best_idx = i
                best_score = 9999
            elif d["score"] > best_score:
                best_score = d["score"]
                best_idx = i
        if self._displays:
            self.disp_combo.setCurrentIndex(best_idx)
        self.disp_combo.blockSignals(False)

    def _move_to_selected_display(self, maximize: bool = True):
        idx = self.disp_combo.currentIndex()
        if idx < 0 or idx >= len(self._displays):
            return
        d = self._displays[idx]
        cfg = dict(TABLET_CFG)
        cfg["preferred_display"] = d["name"]
        save_tablet_cfg(cfg)
        if hasattr(self.main, "move_to_pen_display"):
            self.main.move_to_pen_display(d["screen"], maximize=maximize)

    def _on_compact_toggled(self, checked: bool):
        self._apply_live()
        if hasattr(self.main, "set_compact_pen_display_mode"):
            self.main.set_compact_pen_display_mode(bool(checked))

    def _apply_live(self, *_):
        preset = self.preset_combo.currentText()
        gamma, pmin, pmax = PRESSURE_PRESETS.get(preset, (0.85, 0.30, 1.65))
        cfg = dict(TABLET_CFG)
        cfg.update({
            "enabled": self.enable_chk.isChecked(),
            "pressure_enabled": self.pressure_chk.isChecked(),
            "pressure_preset": preset,
            "pressure_gamma": gamma,
            "pressure_min_scale": pmin,
            "pressure_max_scale": pmax,
            "auto_eraser": self.eraser_chk.isChecked(),
            "jitter_deadzone_px": self.jitter_spin.value(),
            "compact_13_mode": self.compact_chk.isChecked(),
        })
        save_tablet_cfg(cfg)

    def _on_telemetry(self, source: str, pressure: float, tx: float, ty: float, eraser: bool):
        pct = int(round(max(0.0, min(1.0, pressure)) * 100.0))
        self.pbar.setValue(pct)
        self.tele_lbl.setText(f"{source}  ·  Pressure: {pct}%  ·  Tilt: ({tx:+.0f}°, {ty:+.0f}°)")

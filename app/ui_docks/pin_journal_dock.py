from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QDockWidget,
    QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMessageBox, QPushButton, QTextEdit, QVBoxLayout, QWidget,
)
from core.config import FLOOR_ORDER, Floors, PIN_CATEGORIES, swatch
from map_canvas.authoring_items import PinItem
from map_canvas.overlays import AddCommand, RemoveCommand


def _pin_icon(color_hex: str, visible_to_players: bool) -> QIcon:
    pix = QPixmap(18, 18)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor(color_hex or "#f59e0b"))
    p.setPen(QColor("#22d3ee") if visible_to_players else QColor("#0f172a"))
    p.drawEllipse(2, 2, 14, 14)
    if visible_to_players:
        p.setBrush(QColor("#22d3ee"))
        p.setPen(Qt.NoPen)
        p.drawEllipse(6, 6, 6, 6)
    p.end()
    return QIcon(pix)


class PinDialog(QDialog):
    """Create or edit a GM Map Pin with private DM notes and optional Player Screen visibility."""

    def __init__(self, parent, props: dict = None):
        super().__init__(parent)
        props = props or {}
        self.setWindowTitle("Map Pin & Location Journal Entry")
        self.resize(400, 360)
        self._color = QColor(props.get("color") or PIN_CATEGORIES["Quest / Objective"])

        lay = QVBoxLayout(self)
        form = QFormLayout()

        self.title_edit = QLineEdit(props.get("title", ""))
        self.title_edit.setPlaceholderText("e.g. St. Jude Clinic, Hidden Cache, Ambush Point...")
        form.addRow("Title", self.title_edit)

        crow = QHBoxLayout()
        self.cat_combo = QComboBox()
        self.cat_combo.addItems(list(PIN_CATEGORIES.keys()))
        if props.get("category") in PIN_CATEGORIES:
            self.cat_combo.setCurrentText(props["category"])
        self.cat_combo.currentTextChanged.connect(self._on_cat_changed)

        self.color_btn = QPushButton("Color")
        self.color_btn.setFixedWidth(68)
        swatch(self.color_btn, self._color)
        self.color_btn.clicked.connect(self._pick_color)
        crow.addWidget(self.cat_combo, 1)
        crow.addWidget(self.color_btn)
        form.addRow("Category", crow)

        self.floor_combo = QComboBox()
        self.floor_combo.addItems(list(FLOOR_ORDER))
        cur_f = props.get("floor") or Floors.active
        if cur_f in FLOOR_ORDER:
            self.floor_combo.setCurrentText(cur_f)
        form.addRow("Floor", self.floor_combo)

        self.chk_players = QCheckBox("Show pin && title on Player Screen (notes stay DM-only)")
        self.chk_players.setChecked(bool(props.get("visible_to_players", False)))
        form.addRow(self.chk_players)

        lay.addLayout(form)

        lay.addWidget(QLabel("<b>DM Notes (Private):</b>"))
        self.notes_edit = QTextEdit()
        self.notes_edit.setPlaceholderText("Secret encounter info, loot clues, NPC dialogue, trap DC...")
        self.notes_edit.setPlainText(props.get("notes", ""))
        lay.addWidget(self.notes_edit, 1)

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _on_cat_changed(self, cat: str):
        c = PIN_CATEGORIES.get(cat)
        if c:
            self._color = QColor(c)
            swatch(self.color_btn, self._color)

    def _pick_color(self):
        c = QColorDialog.getColor(self._color, self, "Choose Pin Color")
        if c.isValid():
            self._color = c
            swatch(self.color_btn, c)

    def result_props(self) -> dict:
        return {
            "title": self.title_edit.text().strip() or "Location Pin",
            "category": self.cat_combo.currentText(),
            "color": self._color.name(),
            "floor": self.floor_combo.currentText(),
            "visible_to_players": self.chk_players.isChecked(),
            "notes": self.notes_edit.toPlainText(),
        }


class PinJournalDock(QDockWidget):
    """Searchable DM Location Journal dock listing all Map Pins with one-click camera jump and live DM notes."""

    def __init__(self, main):
        super().__init__("Pins", main)
        self.main = main
        self._pins = []
        self._active_pin = None
        self.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable)
        self.setMinimumWidth(285)
        self.setMaximumWidth(365)

        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(6)

        hint = QLabel("Double-click any pin to jump camera. Notes are DM-only; toggle 👁 to show title to Players.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#9ca3af; font-size:11px;")
        lay.addWidget(hint)

        # Filter row
        frow = QHBoxLayout()
        frow.setSpacing(4)
        self.cat_filter = QComboBox()
        self.cat_filter.addItem("All Categories")
        self.cat_filter.addItems(list(PIN_CATEGORIES.keys()))
        self.cat_filter.currentIndexChanged.connect(self.refresh_pins)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Search pins or notes...")
        self.search_edit.textChanged.connect(self.refresh_pins)
        frow.addWidget(self.cat_filter)
        frow.addWidget(self.search_edit, 1)
        lay.addLayout(frow)

        # Pin List
        self.list_widget = QListWidget()
        self.list_widget.setIconSize(QSize(18, 18))
        self.list_widget.currentRowChanged.connect(self._on_row_selected)
        self.list_widget.itemDoubleClicked.connect(lambda _it: self._jump_selected())
        lay.addWidget(self.list_widget, 2)

        # Inline DM Notes Editor
        lay.addWidget(QLabel("<b>Selected Pin DM Notes:</b>"))
        self.notes_edit = QTextEdit()
        self.notes_edit.setMaximumHeight(110)
        self.notes_edit.setPlaceholderText("Select a pin to read or edit its private DM notes...")
        self.notes_edit.textChanged.connect(self._on_notes_edited)
        lay.addWidget(self.notes_edit, 1)

        # Action Buttons
        r1 = QHBoxLayout()
        r1.setSpacing(4)
        b_drop = QPushButton("+ Drop Pin")
        b_drop.setStyleSheet("background:#1d4ed8; border-color:#3b82f6; font-weight:bold;")
        b_drop.clicked.connect(self._drop_pin_at_center)
        b_jump = QPushButton("Jump")
        b_jump.clicked.connect(self._jump_selected)
        b_edit = QPushButton("Edit...")
        b_edit.clicked.connect(self._edit_selected)
        r1.addWidget(b_drop)
        r1.addWidget(b_jump)
        r1.addWidget(b_edit)
        lay.addLayout(r1)

        r2 = QHBoxLayout()
        r2.setSpacing(4)
        self.btn_vis = QPushButton("Toggle Player View")
        self.btn_vis.clicked.connect(self._toggle_visibility)
        b_del = QPushButton("Delete")
        b_del.clicked.connect(self._delete_selected)
        r2.addWidget(self.btn_vis, 1)
        r2.addWidget(b_del)
        lay.addLayout(r2)

        self.setWidget(w)
        self.refresh_pins()

    def refresh_pins(self, select_pin: PinItem = None):
        if select_pin is None:
            select_pin = self._active_pin
        cat = self.cat_filter.currentText()
        q = self.search_edit.text().strip().lower()

        all_pins = [it for it in self.main.scene.items() if isinstance(it, PinItem)]
        filtered = []
        for p in all_pins:
            if cat != "All Categories" and p.category != cat:
                continue
            if q and q not in p.title.lower() and q not in p.notes.lower() and q not in p.category.lower():
                continue
            filtered.append(p)
        filtered.sort(key=lambda p: (p.floor, p.title.lower()))
        self._pins = filtered

        self.list_widget.blockSignals(True)
        self.list_widget.clear()
        sel_idx = -1
        for i, pin in enumerate(self._pins):
            vis = "👁 " if pin.visible_to_players else ""
            flr = f"[{pin.floor}] " if pin.floor != "1F" else ""
            txt = f"{vis}{flr}{pin.title}  ({pin.category})"
            self.list_widget.addItem(QListWidgetItem(_pin_icon(pin.color.name(), pin.visible_to_players), txt))
            if pin is select_pin:
                sel_idx = i
        self.list_widget.blockSignals(False)

        if sel_idx >= 0:
            self.list_widget.setCurrentRow(sel_idx)
            self._on_row_selected(sel_idx)
        elif self._pins:
            self.list_widget.setCurrentRow(0)
            self._on_row_selected(0)
        else:
            self._on_row_selected(-1)

    def _on_row_selected(self, row: int):
        if row < 0 or row >= len(self._pins):
            self._active_pin = None
            self.notes_edit.blockSignals(True)
            self.notes_edit.setPlainText("")
            self.notes_edit.setEnabled(False)
            self.notes_edit.blockSignals(False)
            return
        self._active_pin = self._pins[row]
        self.notes_edit.blockSignals(True)
        self.notes_edit.setEnabled(True)
        self.notes_edit.setPlainText(self._active_pin.notes)
        self.notes_edit.blockSignals(False)

    def _on_notes_edited(self):
        if self._active_pin is not None:
            self._active_pin.notes = self.notes_edit.toPlainText()

    def _drop_pin_at_center(self):
        c = self.main.view.mapToScene(self.main.view.viewport().rect().center())
        self.main.create_pin_at(c)

    def _jump_selected(self):
        if self._active_pin is None:
            return
        if self._active_pin.floor != Floors.active and hasattr(self.main, "set_active_floor"):
            self.main.set_active_floor(self._active_pin.floor)
        self.main.scene.clearSelection()
        self._active_pin.setSelected(True)
        self.main.view.centerOn(self._active_pin.pos())
        self.main.statusBar().showMessage(f"Jumped to pin: {self._active_pin.title}")

    def _edit_selected(self):
        if self._active_pin is None:
            return
        self.main.edit_pin(self._active_pin)

    def _toggle_visibility(self):
        if self._active_pin is None:
            return
        self._active_pin.visible_to_players = not self._active_pin.visible_to_players
        self._active_pin.update()
        self.main.refresh_views()
        self.refresh_pins(select_pin=self._active_pin)
        state = "visible to Players" if self._active_pin.visible_to_players else "DM-only"
        self.main.statusBar().showMessage(f"Pin \"{self._active_pin.title}\" is now {state}.")

    def _delete_selected(self):
        if self._active_pin is None:
            return
        pin = self._active_pin
        if QMessageBox.question(self, "Delete Pin", f"Remove map pin \"{pin.title}\"?") == QMessageBox.Yes:
            self.main.undo.push(RemoveCommand(self.main.scene, [pin], f"Delete pin {pin.title}"))
            self._active_pin = None
            self.refresh_pins()

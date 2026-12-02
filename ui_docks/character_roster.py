import copy
from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMessageBox, QPushButton, QSplitter,
    QVBoxLayout, QWidget,
)
from core.characters import LAYOUT_LABELS
from map_canvas.canvas_items import TokenItem
from ui_docks.player_sheet import CharacterSheetWidget


SHORT_SYSTEM_TAGS = {
    "contagion": "Contagion",
    "dnd5e": "D&D 5e",
    "opr": "OPR",
    "pf2e": "PF2e",
    "brp": "BRP d100",
    "generic": "Generic",
}


def _swatch_icon(color_hex: str, approved: bool = True) -> QIcon:
    pix = QPixmap(22, 22)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    c = QColor(color_hex or "#3b82f6")
    p.setBrush(c)
    p.setPen(QColor("#f59e0b") if not approved else QColor("#e2e8f0"))
    p.drawEllipse(2, 2, 18, 18)
    if not approved:
        p.setPen(QColor("#111827"))
        p.drawText(pix.rect(), Qt.AlignCenter, "!")
    p.end()
    return QIcon(pix)


class CharacterRosterDialog(QDialog):
    """DM Character Roster & Library Manager: browse by TTRPG, approve player submissions, edit sheets, and spawn on map."""

    def __init__(self, main, parent=None):
        super().__init__(parent or main)
        self.main = main
        self.lib = main.character_library
        self._records = []
        self._current_rec = None
        self._working_sheet = None
        self._dirty = False

        self.setWindowTitle("DM Character Roster & Library")
        self.resize(960, 680)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        # ---- Top filter & pending banner
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(QLabel("TTRPG Filter:"))
        self.filter_combo = QComboBox()
        self.filter_combo.addItem("All Systems", None)
        for layout_key, label in LAYOUT_LABELS.items():
            self.filter_combo.addItem(label, layout_key)
        self.filter_combo.currentIndexChanged.connect(self.refresh_list)
        top.addWidget(self.filter_combo)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Filter by name, class, job...")
        self.search_edit.textChanged.connect(self.refresh_list)
        top.addWidget(self.search_edit, 1)

        self.pending_banner = QLabel("")
        self.pending_banner.setStyleSheet(
            "background:#451a03; color:#fde68a; border:1px solid #f59e0b; "
            "border-radius:5px; padding:3px 8px; font-size:11px; font-weight:bold;"
        )
        self.pending_banner.setVisible(False)
        top.addWidget(self.pending_banner)
        root.addLayout(top)

        # ---- Main Split View: Roster List (Left) | Live Sheet Editor (Right)
        splitter = QSplitter(Qt.Horizontal)
        root.addWidget(splitter, 1)

        # Left Pane
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 4, 0)
        ll.setSpacing(6)

        self.list_widget = QListWidget()
        self.list_widget.setIconSize(QSize(22, 22))
        self.list_widget.setSpacing(3)
        self.list_widget.setWordWrap(True)
        self.list_widget.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list_widget.currentRowChanged.connect(self._on_select_row)
        self.list_widget.itemDoubleClicked.connect(lambda _it: self._spawn_selected())
        ll.addWidget(self.list_widget, 1)

        # Primary Buttons
        row1 = QHBoxLayout()
        row1.setSpacing(6)
        b_new = QPushButton("+ New Character")
        b_new.setStyleSheet(
            "QPushButton { background:#2563eb; border:1px solid #60a5fa; border-radius:5px; "
            "padding:6px 10px; font-weight:bold; color:#ffffff; }"
            "QPushButton:hover { background:#3b82f6; }"
        )
        b_new.clicked.connect(self._create_new)
        self.btn_spawn = QPushButton("Spawn on Map")
        self.btn_spawn.setStyleSheet(
            "QPushButton { background:#065f46; border:1px solid #10b981; border-radius:5px; "
            "padding:6px 10px; font-weight:bold; color:#ecfdf5; }"
            "QPushButton:hover { background:#047857; }"
            "QPushButton:disabled { background:#1e293b; border-color:#334155; color:#64748b; }"
        )
        self.btn_spawn.clicked.connect(self._spawn_selected)
        row1.addWidget(b_new)
        row1.addWidget(self.btn_spawn)
        ll.addLayout(row1)

        # Secondary Buttons
        row2 = QHBoxLayout()
        row2.setSpacing(6)
        self.btn_approve = QPushButton("Approve && Save")
        self.btn_approve.setStyleSheet(
            "QPushButton { background:#78350f; border:1px solid #f59e0b; border-radius:5px; "
            "padding:5px 8px; font-weight:bold; color:#fef3c7; }"
            "QPushButton:hover { background:#92400e; }"
            "QPushButton:disabled { background:#1e293b; border-color:#334155; color:#64748b; }"
        )
        self.btn_approve.clicked.connect(self._approve_selected)
        self.btn_dup = QPushButton("Duplicate")
        self.btn_dup.clicked.connect(self._duplicate_selected)
        self.btn_del = QPushButton("Delete")
        self.btn_del.clicked.connect(self._delete_selected)
        row2.addWidget(self.btn_approve)
        row2.addWidget(self.btn_dup)
        row2.addWidget(self.btn_del)
        ll.addLayout(row2)

        splitter.addWidget(left)

        # Right Pane: Live Sheet Viewer & Editor
        right = QFrame()
        right.setObjectName("RosterDetail")
        right.setStyleSheet("QFrame#RosterDetail { background:#131823; border:1px solid #283246; border-radius:6px; }")
        rl = QVBoxLayout(right)
        rl.setContentsMargins(8, 8, 8, 8)
        rl.setSpacing(6)

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        self.detail_title = QLabel("Select a character to inspect or edit")
        self.detail_title.setStyleSheet("font-size:13px; font-weight:bold; color:#f8fafc; border:none;")
        self.detail_badge = QLabel("")
        self.detail_badge.setStyleSheet(
            "background:#1e3a5f; color:#93c5fd; border:1px solid #3b82f6; "
            "border-radius:4px; padding:2px 7px; font-size:11px; font-weight:bold;"
        )
        self.detail_badge.setVisible(False)
        self.btn_save_sheet = QPushButton("Save Sheet Changes")
        self.btn_save_sheet.setStyleSheet(
            "QPushButton { background:#1e3a5f; border:1px solid #3b82f6; border-radius:5px; "
            "padding:4px 10px; font-weight:bold; color:#e2e8f0; }"
            "QPushButton:hover { background:#2563eb; }"
            "QPushButton:disabled { background:#1e293b; border-color:#334155; color:#64748b; }"
        )
        self.btn_save_sheet.setEnabled(False)
        self.btn_save_sheet.clicked.connect(self._save_sheet_changes)
        hdr.addWidget(self.detail_title, 1)
        hdr.addWidget(self.detail_badge)
        hdr.addWidget(self.btn_save_sheet)
        rl.addLayout(hdr)

        self.sheet_editor = CharacterSheetWidget(self.main, show_save_bar=False)
        self.sheet_editor.sheetModified.connect(self._on_sheet_dirty)
        rl.addWidget(self.sheet_editor, 1)

        splitter.addWidget(right)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([355, 585])

        # ---- Footer
        foot = QHBoxLayout()
        self.path_lbl = QLabel(f"Library folder: {self.lib.base_dir.resolve()}")
        self.path_lbl.setStyleSheet("color:#64748b; font-size:10px;")
        b_close = QPushButton("Close")
        b_close.clicked.connect(self.accept)
        foot.addWidget(self.path_lbl, 1)
        foot.addWidget(b_close)
        root.addLayout(foot)

        self.refresh_list()

    # ------------------------------------------------------------------ Helpers
    def _profile_for_record(self, rec: dict) -> dict:
        rm = self.main.ruleset_manager
        rname = rec.get("ruleset", "")
        if rname in rm.loaded_profiles:
            return rm.loaded_profiles[rname]
        layout = rec.get("layout", "")
        fallback_name = LAYOUT_LABELS.get(layout, "")
        if fallback_name in rm.loaded_profiles:
            return rm.loaded_profiles[fallback_name]
        for pname, prof in rm.loaded_profiles.items():
            if layout and layout in pname.lower().replace("&", "").replace(" ", ""):
                return prof
        return rm.get_active_profile() or {}

    def refresh_list(self, select_id: str = None):
        if select_id is None and self._current_rec is not None:
            select_id = self._current_rec.get("id")
        layout_filter = self.filter_combo.currentData()
        query = self.search_edit.text().strip().lower()

        all_recs = self.lib.list_characters(layout=None, include_pending=True)
        pending_count = sum(1 for r in all_recs if not r.get("approved", True))
        if pending_count > 0:
            self.pending_banner.setText(f"{pending_count} pending player submission(s)")
            self.pending_banner.setVisible(True)
        else:
            self.pending_banner.setVisible(False)

        filtered = self.lib.list_characters(layout=layout_filter, include_pending=True)
        if query:
            filtered = [
                r for r in filtered
                if query in r.get("name", "").lower()
                or query in self.lib.summary_line(r).lower()
                or query in r.get("ruleset", "").lower()
            ]
        self._records = filtered

        self.list_widget.blockSignals(True)
        self.list_widget.clear()
        sel_row = -1
        for idx, rec in enumerate(self._records):
            approved = bool(rec.get("approved", True))
            tag = "[PENDING] " if not approved else ""
            sys_short = SHORT_SYSTEM_TAGS.get(rec.get("layout", ""), rec.get("ruleset", ""))
            summary = self.lib.summary_line(rec)
            text = f"{tag}{rec.get('name', 'Unnamed')}  [{sys_short}]\n{summary}"
            it = QListWidgetItem(_swatch_icon(rec.get("color", "#3b82f6"), approved), text)
            if not approved:
                it.setForeground(QColor("#fde68a"))
            self.list_widget.addItem(it)
            if select_id and rec.get("id") == select_id:
                sel_row = idx
        self.list_widget.blockSignals(False)

        if sel_row >= 0:
            self.list_widget.setCurrentRow(sel_row)
            self._on_select_row(sel_row)
        elif self._records:
            self.list_widget.setCurrentRow(0)
            self._on_select_row(0)
        else:
            self._on_select_row(-1)

    def _on_select_row(self, row: int):
        if row < 0 or row >= len(self._records):
            self._current_rec = None
            self._working_sheet = None
            self._dirty = False
            self.detail_title.setText("No saved characters in this filter yet")
            self.detail_badge.setVisible(False)
            self.btn_spawn.setEnabled(False)
            self.btn_approve.setEnabled(False)
            self.btn_dup.setEnabled(False)
            self.btn_del.setEnabled(False)
            self.btn_save_sheet.setEnabled(False)
            self.sheet_editor._show_empty()
            return

        rec = self._records[row]
        self._current_rec = rec
        self._working_sheet = copy.deepcopy(rec.get("sheet") or {})
        self._working_sheet.setdefault("_layout", rec.get("layout", "generic"))
        self._dirty = False

        approved = bool(rec.get("approved", True))
        status_txt = "Pending DM Approval" if not approved else f"Saved ({rec.get('created_by', 'dm').upper()})"
        self.detail_title.setText(f"{rec.get('name', 'Unnamed')}  —  {status_txt}")
        self.detail_badge.setText(LAYOUT_LABELS.get(rec.get("layout", ""), rec.get("ruleset", "")))
        self.detail_badge.setVisible(True)

        self.btn_spawn.setEnabled(True)
        self.btn_approve.setEnabled(not approved)
        self.btn_dup.setEnabled(True)
        self.btn_del.setEnabled(True)
        self.btn_save_sheet.setEnabled(True)
        self.btn_save_sheet.setText("Save Sheet Changes")

        rprof = self._profile_for_record(rec)
        self.sheet_editor.bind_sheet_dict(self._working_sheet, rprof)

    def _on_sheet_dirty(self):
        self._dirty = True
        self.btn_save_sheet.setText("Save Sheet Changes *")

    # ------------------------------------------------------------------ Actions
    def _save_sheet_changes(self):
        if self._current_rec is None or self._working_sheet is None:
            return
        updated = copy.deepcopy(self._current_rec)
        updated["sheet"] = copy.deepcopy(self._working_sheet)
        new_name = str(self._working_sheet.get("concept") or updated.get("name") or "Unnamed").strip()
        if new_name:
            updated["name"] = new_name
        saved = self.lib.save_character(updated)
        self._dirty = False
        self.btn_save_sheet.setText("Saved ✓")

        # Sync any already-spawned token linked to this char_id on the active map
        cid = saved["id"]
        layout = saved["layout"]
        for it in self.main.scene.items():
            if isinstance(it, TokenItem) and isinstance(it.profile, dict) and it.profile.get("char_id") == cid:
                it.profile.setdefault("sheets", {})[layout] = copy.deepcopy(saved["sheet"])
                it.name = saved["name"]
                it.update()
        if self.main.player_win is not None:
            self.main.player_win.refresh_players()
        self.main.refresh_token_list()
        self.main.statusBar().showMessage(f"Saved roster changes for {saved['name']}.")
        self.refresh_list(select_id=cid)

    def _create_new(self):
        default_sys = self.filter_combo.currentText() if self.filter_combo.currentData() else None
        rec = self.main.open_character_creator(created_by="dm", default_ruleset=default_sys, parent=self)
        if rec:
            self.refresh_list(select_id=rec.get("id"))

    def _approve_selected(self):
        if self._current_rec is None:
            return
        saved = self.lib.approve_character(self._current_rec["id"])
        if saved:
            self.main.statusBar().showMessage(f"Approved & saved {saved['name']} to DM Roster.")
            self.refresh_list(select_id=saved["id"])

    def _spawn_selected(self):
        if self._current_rec is None:
            return
        if self._dirty:
            self._save_sheet_changes()
        rec = self.lib.load_character(self._current_rec["id"]) or self._current_rec
        if not rec.get("approved", True):
            rec = self.lib.approve_character(rec["id"]) or rec
        tok = self.main.spawn_character_record(rec)
        if tok is not None:
            self.refresh_list(select_id=rec["id"])

    def _duplicate_selected(self):
        if self._current_rec is None:
            return
        dup = self.lib.duplicate_character(self._current_rec["id"])
        if dup:
            self.refresh_list(select_id=dup["id"])

    def _delete_selected(self):
        if self._current_rec is None:
            return
        name = self._current_rec.get("name", "this character")
        if QMessageBox.question(
            self, "Delete Saved Character",
            f"Permanently delete \"{name}\" from the characters/ library?"
        ) == QMessageBox.Yes:
            self.lib.delete_character(self._current_rec["id"])
            self._current_rec = None
            self.refresh_list()

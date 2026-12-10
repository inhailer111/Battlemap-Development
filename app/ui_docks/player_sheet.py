from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)
from ui_docks.sheets import (
    build_sheet_for_layout, ensure_sheet_data,
    BoxTrackWidget, GridInventoryWidget,
)


class CharacterSheetWidget(QWidget):
    """Scrollable ruleset-native Character Sheet bound to a TokenItem (or standalone character record)."""
    rollRequested = Signal(str, str)                   # (dice_expr, label)
    contagionDamageRequested = Signal(str, int, str)   # (weapon_class, flat_bonus, label)
    oprPoolRequested = Signal(int, int, int, str)      # (count, target, modifier, label)
    brpRollRequested = Signal(int, int, str)           # (target_pct, bonus_dice, label)
    saveToRosterRequested = Signal()
    sheetModified = Signal()

    def __init__(self, main, show_save_bar: bool = True, parent=None):
        super().__init__(parent)
        self.main = main
        self.token = None
        self.sheet = None
        self._rprof = {}
        self._layout_mode = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(4)

        # Optional compact save-to-roster bar at top of sheet
        self._save_bar = QFrame()
        sbl = QHBoxLayout(self._save_bar)
        sbl.setContentsMargins(6, 4, 6, 2)
        sbl.setSpacing(6)
        self._roster_status = QLabel("")
        self._roster_status.setStyleSheet("color:#94a3b8; font-size:10px;")
        self._btn_save_roster = QPushButton("Save to Roster")
        self._btn_save_roster.setFixedHeight(22)
        self._btn_save_roster.setStyleSheet(
            "QPushButton { background:#1e3a5f; border:1px solid #3b82f6; border-radius:4px; "
            "padding:1px 8px; font-size:11px; font-weight:bold; }"
            "QPushButton:hover { background:#2563eb; }"
        )
        self._btn_save_roster.clicked.connect(self.saveToRosterRequested.emit)
        sbl.addWidget(self._roster_status, 1)
        sbl.addWidget(self._btn_save_roster)
        self._save_bar.setVisible(False)
        self._show_save_bar = show_save_bar
        outer.addWidget(self._save_bar)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setStyleSheet("QScrollArea { background:transparent; }")
        outer.addWidget(self.scroll, 1)

        self._show_empty()

    def _show_empty(self):
        self._save_bar.setVisible(False)
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(14, 24, 14, 14)
        lbl = QLabel(
            "<b>No Player Character Selected</b><br><br>"
            "Click <b>+ New</b> above to create a character for any TTRPG, or spawn a saved character from the DM Roster."
        )
        lbl.setWordWrap(True)
        lbl.setAlignment(Qt.AlignCenter)
        lbl.setStyleSheet("color:#94a3b8; font-size:12px;")
        lay.addWidget(lbl)
        lay.addStretch()
        self.scroll.setWidget(w)

    def bind_token(self, tok):
        self.token = tok
        if tok is None:
            self.sheet = None
            self._layout_mode = None
            self._show_empty()
            return
        rm = self.main.ruleset_manager
        rname = rm.active_ruleset_name or "Contagion"
        rprof = rm.get_active_profile() or {}
        self._rprof = rprof
        self.sheet = ensure_sheet_data(tok.profile, tok.name, rname, rprof)
        self._layout_mode = self.sheet.get("_layout", "generic")
        if self._show_save_bar:
            cid = (tok.profile or {}).get("char_id")
            self._roster_status.setText("Linked to saved Roster" if cid else "Unsaved map token")
            self._save_bar.setVisible(True)
        self.rebuild_current()

    def bind_sheet_dict(self, sheet: dict, ruleset_profile: dict):
        """Bind directly to a standalone character sheet dict (e.g., inside the Roster Editor dialog)."""
        self.token = None
        self.sheet = sheet
        self._rprof = ruleset_profile or {}
        self._layout_mode = sheet.get("_layout", "generic")
        self._save_bar.setVisible(False)
        self.rebuild_current()

    def rebuild_current(self):
        if self.sheet is None or not self._layout_mode:
            self._show_empty()
            return
        widget = build_sheet_for_layout(self._layout_mode, self, self.sheet, self._rprof)
        self.scroll.setWidget(widget)

    def _notify_dirty(self):
        if self.token is not None:
            self.token.update()
        self.sheetModified.emit()

    def _char_label(self) -> str:
        if self.sheet and self.sheet.get("concept"):
            return str(self.sheet["concept"])
        return self.token.name if self.token else "Player"

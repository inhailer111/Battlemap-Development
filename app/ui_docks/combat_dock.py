import random
from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDockWidget, QFormLayout, QGroupBox, QHBoxLayout,
    QLabel, QListWidget, QListWidgetItem, QPushButton, QSpinBox,
    QVBoxLayout, QWidget,
)
from core.config import Floors
from map_canvas.canvas_items import TokenItem
from ui_docks.player_sheet import CharacterSheetWidget
from ui_docks.sheets import ensure_sheet_data, resolve_layout_key


def _tok_icon(tok: TokenItem, active: bool) -> QIcon:
    pix = QPixmap(18, 18)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(tok.color)
    p.setPen(QColor("#facc15") if active else QColor("#0f172a"))
    p.drawEllipse(2, 2, 14, 14)
    p.end()
    return QIcon(pix)


class CombatDock(QDockWidget):
    """Ruleset-aware Initiative / Combat Tracker with live HP/Contagion quick trackers & DM Character Sheet inspector."""

    def __init__(self, main, parent=None):
        super().__init__("Combat", parent or main)
        self.main = main
        self.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable)
        self.setMinimumWidth(285)
        self.setMaximumWidth(365)

        self.round_num = 1
        self.turn_idx = -1
        self.combatants = []  # list of {"token": TokenItem, "init": int, "tie": float}

        root = QWidget()
        lay = QVBoxLayout(root)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(6)

        # ---- Top Round & Turn Bar
        rbar = QHBoxLayout()
        rbar.setSpacing(4)
        self.round_lbl = QLabel("Round 1")
        self.round_lbl.setStyleSheet(
            "background:#1e3a5f; color:#93c5fd; border:1px solid #3b82f6; "
            "border-radius:5px; padding:3px 8px; font-weight:bold;"
        )
        b_prev = QPushButton("◀")
        b_prev.setFixedWidth(28)
        b_prev.setToolTip("Previous turn")
        b_prev.clicked.connect(lambda: self.step_turn(-1))
        b_next = QPushButton("Next Turn ▶")
        b_next.setStyleSheet("background:#1d4ed8; border-color:#3b82f6; font-weight:bold; color:#fff;")
        b_next.clicked.connect(lambda: self.step_turn(1))
        b_rst = QPushButton("Reset")
        b_rst.setFixedWidth(48)
        b_rst.clicked.connect(self.reset_combat)
        rbar.addWidget(self.round_lbl)
        rbar.addWidget(b_prev)
        rbar.addWidget(b_next, 1)
        rbar.addWidget(b_rst)
        lay.addLayout(rbar)

        # ---- Populate & Auto-Roll Row
        pbar = QHBoxLayout()
        pbar.setSpacing(4)
        b_all = QPushButton("+ All")
        b_all.setToolTip("Add all tokens on current floor to Combat")
        b_all.clicked.connect(self.add_all_tokens)
        b_sel = QPushButton("+ Selected")
        b_sel.setToolTip("Add selected map token(s) to Combat")
        b_sel.clicked.connect(self.add_selected_tokens)
        b_roll = QPushButton("Roll / Sort Init")
        b_roll.setStyleSheet("background:#065f46; border-color:#10b981; font-weight:bold;")
        b_roll.setToolTip("Auto-sort/roll initiative using active TTRPG rules (Contagion Agility, 5e/PF2e d20, BRP DEX, OPR)")
        b_roll.clicked.connect(self.roll_and_sort_initiative)
        pbar.addWidget(b_all)
        pbar.addWidget(b_sel)
        pbar.addWidget(b_roll, 1)
        lay.addLayout(pbar)

        # ---- Turn Order List
        self.list_widget = QListWidget()
        self.list_widget.setIconSize(QSize(18, 18))
        self.list_widget.currentRowChanged.connect(self._on_row_selected)
        self.list_widget.itemDoubleClicked.connect(lambda _it: self._focus_selected())
        lay.addWidget(self.list_widget, 2)

        # Row edit controls (Init spinner + Remove)
        erow = QHBoxLayout()
        erow.setSpacing(4)
        erow.addWidget(QLabel("Init:"))
        self.init_spin = QSpinBox()
        self.init_spin.setRange(-20, 999)
        self.init_spin.valueChanged.connect(self._on_init_edited)
        b_sort = QPushButton("Sort")
        b_sort.setFixedWidth(46)
        b_sort.clicked.connect(self.sort_by_init)
        b_rem = QPushButton("Remove")
        b_rem.setFixedWidth(60)
        b_rem.clicked.connect(self._remove_selected)
        erow.addWidget(self.init_spin, 1)
        erow.addWidget(b_sort)
        erow.addWidget(b_rem)
        lay.addLayout(erow)

        # ---- Quick Combatant Vitals & Sheet Inspector
        gb_q = QGroupBox("Selected Combatant Quick Tracker")
        qf = QFormLayout(gb_q)
        qf.setSpacing(5)
        self.q_name = QLabel("Select a combatant above")
        self.q_name.setStyleSheet("font-weight:bold; color:#f8fafc;")
        qf.addRow(self.q_name)

        hprow = QHBoxLayout()
        self.q_hp_cur = QSpinBox()
        self.q_hp_cur.setRange(0, 999)
        self.q_hp_cur.valueChanged.connect(self._apply_quick_vitals)
        self.q_hp_max = QSpinBox()
        self.q_hp_max.setRange(1, 999)
        self.q_hp_max.valueChanged.connect(self._apply_quick_vitals)
        hprow.addWidget(self.q_hp_cur)
        hprow.addWidget(QLabel("/"))
        hprow.addWidget(self.q_hp_max)
        qf.addRow("HP", hprow)

        # Contagion-specific quick tracks (auto-shown when Contagion is active)
        self.cg_box = QWidget()
        cgf = QFormLayout(self.cg_box)
        cgf.setContentsMargins(0, 0, 0, 0)
        cgf.setSpacing(4)
        self.q_wound = QComboBox()
        self.q_wound.addItems(["Healthy", "Wounded (-2)", "Critical / Bleeding"])
        self.q_wound.currentIndexChanged.connect(self._apply_quick_vitals)
        cgf.addRow("Wound", self.q_wound)

        trow = QHBoxLayout()
        self.q_inf = QSpinBox()
        self.q_inf.setRange(0, 6)
        self.q_inf.setPrefix("Inf ")
        self.q_inf.valueChanged.connect(self._apply_quick_vitals)
        self.q_exh = QSpinBox()
        self.q_exh.setRange(0, 4)
        self.q_exh.setPrefix("Exh ")
        self.q_exh.valueChanged.connect(self._apply_quick_vitals)
        self.q_str = QSpinBox()
        self.q_str.setRange(0, 10)
        self.q_str.setPrefix("Str ")
        self.q_str.valueChanged.connect(self._apply_quick_vitals)
        trow.addWidget(self.q_inf)
        trow.addWidget(self.q_exh)
        trow.addWidget(self.q_str)
        cgf.addRow(trow)
        qf.addRow(self.cg_box)

        self.btn_sheet = QPushButton("Inspect Full Sheet / Grid Inventory...")
        self.btn_sheet.setStyleSheet("background:#1e3a5f; border-color:#3b82f6; font-weight:bold;")
        self.btn_sheet.clicked.connect(self.inspect_selected_sheet)
        qf.addRow(self.btn_sheet)
        lay.addWidget(gb_q)

        self._loading_quick = False
        self.setWidget(root)
        self._refresh_list()

    # ------------------------------------------------------------------ Helpers
    def _prune_deleted(self):
        scene = self.main.scene
        alive = []
        for c in self.combatants:
            try:
                if c["token"].scene() is scene:
                    alive.append(c)
            except RuntimeError:
                pass
        self.combatants = alive
        if not self.combatants:
            self.turn_idx = -1
        elif self.turn_idx >= len(self.combatants):
            self.turn_idx = 0

    def _sheet_for(self, tok: TokenItem):
        rm = self.main.ruleset_manager
        rname = rm.active_ruleset_name or "Contagion"
        rprof = rm.get_active_profile() or {}
        if not isinstance(tok.profile, dict):
            tok.profile = {}
        return ensure_sheet_data(tok.profile, tok.name, rname, rprof), resolve_layout_key(rname, rprof)

    def _hp_summary(self, tok: TokenItem) -> str:
        s, layout = self._sheet_for(tok)
        if layout == "opr":
            return f"Mod {s.get('models_cur', 5)}/{s.get('models_max', 5)}"
        hp_c = s.get("hp_cur", tok.profile.get("hp", 10))
        hp_m = s.get("hp_max", hp_c)
        if layout == "contagion":
            st = s.get("stats") if isinstance(s.get("stats"), dict) else {}
            hp_m = 10 + 2 * int(st.get("brawn", 1) or 0)
        return f"HP {hp_c}/{hp_m}"

    def active_turn_summary(self) -> str:
        self._prune_deleted()
        if 0 <= self.turn_idx < len(self.combatants):
            tok = self.combatants[self.turn_idx]["token"]
            return f"R{self.round_num}: {tok.name}"
        return ""

    # ------------------------------------------------------------------ Actions
    def add_tokens(self, tokens):
        self._prune_deleted()
        existing = {id(c["token"]) for c in self.combatants}
        added = 0
        for tok in tokens:
            if isinstance(tok, TokenItem) and id(tok) not in existing:
                self.combatants.append({"token": tok, "init": self._default_init_for(tok), "tie": random.random()})
                existing.add(id(tok))
                added += 1
        if added and self.turn_idx < 0 and self.combatants:
            self.turn_idx = 0
        self._refresh_list()
        self._sync_hud()

    def add_all_tokens(self):
        toks = [
            it for it in self.main.scene.items()
            if isinstance(it, TokenItem) and getattr(it, "floor", "1F") == Floors.active
        ]
        self.add_tokens(toks)

    def add_selected_tokens(self):
        toks = [it for it in self.main.scene.selectedItems() if isinstance(it, TokenItem)]
        self.add_tokens(toks)

    def _default_init_for(self, tok: TokenItem) -> int:
        s, layout = self._sheet_for(tok)
        if layout == "contagion":
            return int((s.get("stats") or {}).get("agility", 1))
        if layout == "brp":
            return int((s.get("characteristics") or {}).get("dex", 50))
        if layout == "dnd5e":
            dex = int((s.get("abilities") or {}).get("dex", 10))
            return random.randint(1, 20) + ((dex - 10) // 2)
        if layout == "pf2e":
            wis = int((s.get("abilities") or {}).get("wis", 0))
            return random.randint(1, 20) + wis + int(s.get("level", 1)) + 2
        if layout == "opr":
            return 10 if tok.player else 5
        return random.randint(1, 20)

    def roll_and_sort_initiative(self):
        self._prune_deleted()
        if not self.combatants:
            self.add_all_tokens()
        for c in self.combatants:
            c["init"] = self._default_init_for(c["token"])
            c["tie"] = random.random()
        self.sort_by_init()
        if self.combatants:
            self.round_num = 1
            self.turn_idx = 0
        self._refresh_list()
        self._sync_hud()
        if hasattr(self.main, "statusBar"):
            self.main.statusBar().showMessage("Rolled & sorted combat initiative.")

    def sort_by_init(self):
        self._prune_deleted()
        active_tok = self.combatants[self.turn_idx]["token"] if (0 <= self.turn_idx < len(self.combatants)) else None
        self.combatants.sort(key=lambda c: (-c["init"], -int(bool(c["token"].player)), -c["tie"]))
        if active_tok is not None:
            for i, c in enumerate(self.combatants):
                if c["token"] is active_tok:
                    self.turn_idx = i
                    break
        self._refresh_list()
        self._sync_hud()

    def step_turn(self, delta: int = 1):
        self._prune_deleted()
        if not self.combatants:
            return
        if self.turn_idx < 0:
            self.turn_idx = 0
        else:
            nxt = self.turn_idx + delta
            if nxt >= len(self.combatants):
                self.round_num += 1
                self.turn_idx = 0
            elif nxt < 0:
                self.round_num = max(1, self.round_num - 1)
                self.turn_idx = len(self.combatants) - 1
            else:
                self.turn_idx = nxt
        self._refresh_list()
        self.list_widget.setCurrentRow(self.turn_idx)
        tok = self.combatants[self.turn_idx]["token"]
        self.main.scene.clearSelection()
        tok.setSelected(True)
        self._sync_hud()
        self.main.statusBar().showMessage(f"Combat Round {self.round_num} — {tok.name}'s turn!")

    def reset_combat(self):
        self.round_num = 1
        self.turn_idx = -1
        self.combatants = []
        self._refresh_list()
        self._sync_hud()

    def _sync_hud(self):
        if hasattr(self.main, "sync_combat_turn_hud"):
            self.main.sync_combat_turn_hud()

    # ------------------------------------------------------------------ UI Sync
    def _refresh_list(self):
        self._prune_deleted()
        self.round_lbl.setText(f"Round {self.round_num}")
        cur_row = self.list_widget.currentRow()
        self.list_widget.blockSignals(True)
        self.list_widget.clear()
        for i, c in enumerate(self.combatants):
            tok = c["token"]
            is_act = (i == self.turn_idx)
            arrow = "▶ " if is_act else "   "
            hp_s = self._hp_summary(tok)
            txt = f"{arrow}[{c['init']}] {tok.name}  ·  {hp_s}"
            it = QListWidgetItem(_tok_icon(tok, is_act), txt)
            if is_act:
                it.setForeground(QColor("#fde047"))
            self.list_widget.addItem(it)
        self.list_widget.blockSignals(False)

        if 0 <= cur_row < len(self.combatants):
            self.list_widget.setCurrentRow(cur_row)
            self._on_row_selected(cur_row)
        elif 0 <= self.turn_idx < len(self.combatants):
            self.list_widget.setCurrentRow(self.turn_idx)
            self._on_row_selected(self.turn_idx)
        else:
            self._on_row_selected(-1)

    def _selected_entry(self):
        row = self.list_widget.currentRow()
        if 0 <= row < len(self.combatants):
            return self.combatants[row]
        return None

    def _on_row_selected(self, row: int):
        self._loading_quick = True
        try:
            if row < 0 or row >= len(self.combatants):
                self.q_name.setText("No combatant selected")
                self.init_spin.setEnabled(False)
                self.q_hp_cur.setEnabled(False)
                self.q_hp_max.setEnabled(False)
                self.cg_box.setVisible(False)
                self.btn_sheet.setEnabled(False)
                return
            entry = self.combatants[row]
            tok = entry["token"]
            s, layout = self._sheet_for(tok)
            self.q_name.setText(f"{tok.name} ({'Player' if tok.player else 'NPC/Enemy'})")
            self.init_spin.setEnabled(True)
            self.init_spin.blockSignals(True)
            self.init_spin.setValue(entry["init"])
            self.init_spin.blockSignals(False)

            self.q_hp_cur.setEnabled(True)
            self.q_hp_max.setEnabled(True)
            self.btn_sheet.setEnabled(True)
            hp_c = int(s.get("hp_cur", 10))
            if layout == "contagion":
                hp_m = 10 + 2 * int((s.get("stats") or {}).get("brawn", 1))
                self.cg_box.setVisible(True)
                self.q_wound.setCurrentIndex(max(0, min(2, int(s.get("wound_idx", 0)))))
                self.q_inf.setValue(max(0, min(6, int(s.get("infection", 0)))))
                self.q_exh.setValue(max(0, min(4, int(s.get("exhaustion", 0)))))
                self.q_str.setValue(max(0, min(10, int(s.get("stress", 0)))))
            else:
                hp_m = int(s.get("hp_max", max(1, hp_c)))
                self.cg_box.setVisible(False)
            self.q_hp_cur.setValue(hp_c)
            self.q_hp_max.setValue(max(1, hp_m))
        finally:
            self._loading_quick = False

    def _on_init_edited(self, val: int):
        if self._loading_quick:
            return
        entry = self._selected_entry()
        if entry is not None:
            entry["init"] = val
            self._refresh_list()

    def _remove_selected(self):
        row = self.list_widget.currentRow()
        if 0 <= row < len(self.combatants):
            del self.combatants[row]
            if self.turn_idx >= len(self.combatants):
                self.turn_idx = 0 if self.combatants else -1
            self._refresh_list()
            self._sync_hud()

    def _focus_selected(self):
        entry = self._selected_entry()
        if entry is not None:
            self.main.view.focus_items([entry["token"]])

    def _apply_quick_vitals(self, *_):
        if self._loading_quick:
            return
        entry = self._selected_entry()
        if entry is None:
            return
        tok = entry["token"]
        s, layout = self._sheet_for(tok)
        s["hp_cur"] = self.q_hp_cur.value()
        if layout != "contagion":
            s["hp_max"] = self.q_hp_max.value()
        else:
            s["wound_idx"] = self.q_wound.currentIndex()
            s["infection"] = self.q_inf.value()
            s["exhaustion"] = self.q_exh.value()
            s["stress"] = self.q_str.value()
        tok.update()
        if self.main.player_win is not None and self.main.player_win._active_token is tok:
            self.main.player_win.sheet_widget.bind_token(tok)
        self._refresh_list()

    def inspect_selected_sheet(self):
        entry = self._selected_entry()
        if entry is None:
            return
        tok = entry["token"]
        dlg = QDialog(self.main)
        dlg.setWindowTitle(f"DM Sheet Inspector — {tok.name}")
        dlg.resize(470, 680)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(6, 6, 6, 6)
        sheet_w = CharacterSheetWidget(self.main, show_save_bar=True, parent=dlg)
        sheet_w.bind_token(tok)
        sheet_w.rollRequested.connect(lambda expr, lbl: self.main.execute_dice_roll(expr, label=lbl))
        sheet_w.contagionDamageRequested.connect(lambda wc, mod, lbl: self.main.execute_contagion_damage_roll(wc, mod, label=lbl))
        sheet_w.oprPoolRequested.connect(lambda c, t, m, lbl: self.main.execute_opr_pool_roll(c, t, m, label=lbl))
        sheet_w.brpRollRequested.connect(lambda pct, b, lbl: self.main.execute_brp_roll(pct, b, label=lbl))
        sheet_w.saveToRosterRequested.connect(lambda: self.main.save_token_to_roster(tok))
        lay.addWidget(sheet_w, 1)
        dlg.exec()
        self._refresh_list()
        if self.main.player_win is not None and self.main.player_win._active_token is tok:
            self.main.player_win.sheet_widget.bind_token(tok)

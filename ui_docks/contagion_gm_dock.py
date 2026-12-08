import html as _html
import random
from PySide6.QtCore import Qt, QPointF
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDockWidget, QFrame, QGridLayout, QGroupBox,
    QHBoxLayout, QLabel, QMainWindow, QMessageBox, QPushButton, QScrollArea,
    QTabWidget, QTextEdit, QVBoxLayout, QWidget,
)
from core.config import CELL, UNITS_PER_FT, auto_initials, spiral_offsets
from core.clock_dice import roll_custom_table
from map_canvas.canvas_items import TokenItem
from map_canvas.overlays import AddCommand
from map_canvas.vision import Vision


SCAVENGE_ZONES = [
    "Residential / Apartments",
    "Medical Clinic / Pharmacy",
    "Hardware Store / Workshop",
    "Police Station / Gun Shop",
    "Gas Station / Convenience Store",
]

ZONE_TO_SCAVENGE = {
    "residential": "Residential / Apartments",
    "medical": "Medical Clinic / Pharmacy",
    "hardware": "Hardware Store / Workshop",
    "police": "Police Station / Gun Shop",
    "gas_station": "Gas Station / Convenience Store",
    "commercial": "Gas Station / Convenience Store",
    "industrial": "Hardware Store / Workshop",
}

KIND_TO_SCAVENGE = {
    "house": "Residential / Apartments",
    "duplex": "Residential / Apartments",
    "apartments": "Residential / Apartments",
    "cottage": "Residential / Apartments",
    "clinic": "Medical Clinic / Pharmacy",
    "pharmacy": "Medical Clinic / Pharmacy",
    "medbay": "Medical Clinic / Pharmacy",
    "hardware": "Hardware Store / Workshop",
    "warehouse": "Hardware Store / Workshop",
    "barn": "Hardware Store / Workshop",
    "depot": "Hardware Store / Workshop",
    "police": "Police Station / Gun Shop",
    "gun_shop": "Police Station / Gun Shop",
    "fire_station": "Hardware Store / Workshop",
    "gas_station": "Gas Station / Convenience Store",
    "shop": "Gas Station / Convenience Store",
    "market": "Gas Station / Convenience Store",
}


def _lookup_band(rows: list, roll: int):
    for row in rows:
        if row[0] <= roll <= row[1]:
            return row
    return rows[-1] if rows else None


class GMOutputWindow(QMainWindow):
    """Detached, resizable separate window for GM Table Output & private GM Notes."""

    def __init__(self, dock: "ContagionGMDock", parent=None):
        super().__init__(parent)
        self.dock = dock
        self.setWindowTitle("InfinityGrid — GM Output & Notes")
        self.resize(520, 660)

        root = QWidget(self)
        lay = QVBoxLayout(root)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        # Quick top action bar
        bar = QHBoxLayout()
        b_scav = QPushButton("Roll Scavenge")
        b_scav.setStyleSheet("QPushButton { background:#1e3a5f; border-color:#3b82f6; font-weight:bold; }")
        b_scav.clicked.connect(dock.roll_scavenge)
        b_haz = QPushButton("Task Hazard")
        b_haz.clicked.connect(dock.roll_task_hazard)
        b_noise = QPushButton("Noise Meter")
        b_noise.setStyleSheet("QPushButton { background:#7f1d1d; border-color:#ef4444; font-weight:bold; }")
        b_noise.clicked.connect(dock.roll_noise_meter)
        b_clr = QPushButton("Clear Output")
        b_clr.clicked.connect(dock.clear_output)
        bar.addWidget(b_scav)
        bar.addWidget(b_haz)
        bar.addWidget(b_noise)
        bar.addStretch()
        bar.addWidget(b_clr)
        lay.addLayout(bar)

        self.tabs = QTabWidget()
        lay.addWidget(self.tabs, 1)

        # Tab 1: Live GM Table Output
        self.output_view = QTextEdit()
        self.output_view.setReadOnly(True)
        self.output_view.setStyleSheet("background:#0f141e; border:1px solid #263043; font-size:12px; padding:4px;")
        self.tabs.addTab(self.output_view, "GM Table Output")

        # Tab 2: Synced Private GM Notes
        notes_wrap = QWidget()
        nl = QVBoxLayout(notes_wrap)
        nl.setContentsMargins(4, 6, 4, 4)
        nl.setSpacing(6)
        nbar = QHBoxLayout()
        ninfo = QLabel("Private DM/GM Notes (never shown on Player Screen; saved with map):")
        ninfo.setStyleSheet("color:#94a3b8; font-size:11px;")
        b_ts = QPushButton("+ Clock Stamp")
        b_ts.setFixedWidth(104)
        b_ts.clicked.connect(dock.insert_clock_stamp_in_notes)
        nbar.addWidget(ninfo, 1)
        nbar.addWidget(b_ts)
        self.notes_edit = QTextEdit()
        self.notes_edit.setPlaceholderText("Plot hooks, hidden caches, NPC secrets, ambush plans, safehouse HP...")
        self.notes_edit.textChanged.connect(self._on_notes_edited)
        nl.addLayout(nbar)
        nl.addWidget(self.notes_edit, 1)
        self.tabs.addTab(notes_wrap, "GM Notes")

        self.setCentralWidget(root)
        self.sync_from_dock()

    def sync_from_dock(self):
        self.output_view.clear()
        for html in self.dock.output_history:
            self.output_view.append(html)
        self.sync_notes(self.dock.main.gm_notes)

    def append_html(self, html: str):
        self.output_view.append(html)
        sb = self.output_view.verticalScrollBar()
        if sb is not None:
            sb.setValue(sb.maximum())

    def sync_notes(self, text: str):
        if self.notes_edit.toPlainText() != text:
            self.notes_edit.blockSignals(True)
            self.notes_edit.setPlainText(text)
            self.notes_edit.blockSignals(False)

    def _on_notes_edited(self):
        self.dock.set_gm_notes(self.notes_edit.toPlainText(), source="window")


class ContagionGMDock(QDockWidget):
    """Dedicated Contagion GM Toolkit: 2-Step Scavenging, Task Hazards, Noise Meter, Field Tables, Zombie Spawner & GM Notes."""

    def __init__(self, main, parent=None):
        super().__init__("GM", parent or main)
        self.main = main
        self.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable)
        self.setMinimumWidth(285)
        self.setMaximumWidth(365)
        self._pending_spawn = []     # list of (enemy_name, count)
        self._pending_weather = None # (day_ft, night_ft, name)
        self.output_history = []
        self.output_window = None

        root = QWidget()
        rlay = QVBoxLayout(root)
        rlay.setContentsMargins(4, 4, 4, 4)
        rlay.setSpacing(4)

        self.tabs = QTabWidget()
        rlay.addWidget(self.tabs, 1)

        # ---- Tab 1: Tables & Spawner
        self.tabs.addTab(self._build_tables_tab(), "GM Tables")
        # ---- Tab 2: Private GM Notes
        self.tabs.addTab(self._build_gm_notes_tab(), "GM Notes")

        self.setWidget(root)

    def _build_tables_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.NoFrame)

        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(4, 6, 4, 8)
        lay.setSpacing(8)

        # ---- Top Broadcast + Vision Preset Bar
        top_row = QHBoxLayout()
        self.chk_broadcast = QCheckBox("Share rolls to Players")
        self.chk_broadcast.setToolTip("When checked, GM table results also appear in the Player Screen Roll Log.")
        self.btn_ruleset_vis = QPushButton("Apply Ruleset Vision")
        self.btn_ruleset_vis.setToolTip("Apply active ruleset's Daylight & Nightfall vision radii")
        self.btn_ruleset_vis.setFixedWidth(134)
        self.btn_ruleset_vis.clicked.connect(self._apply_contagion_vision)
        top_row.addWidget(self.chk_broadcast, 1)
        top_row.addWidget(self.btn_ruleset_vis)
        lay.addLayout(top_row)

        # ---- Universal Data-Driven Ruleset GM Roll Tables (rendered for ANY active JSON ruleset!)
        self.custom_tables_box = QGroupBox("Ruleset GM Roll Tables")
        self._custom_tables_lay = QVBoxLayout(self.custom_tables_box)
        self._custom_tables_lay.setSpacing(5)
        self.custom_tables_box.setVisible(False)
        lay.addWidget(self.custom_tables_box)

        # ---- Contagion-Specific Toolkit Container (shown whenever Contagion is active)
        self.contagion_container = QWidget()
        clay = QVBoxLayout(self.contagion_container)
        clay.setContentsMargins(0, 0, 0, 0)
        clay.setSpacing(8)
        lay.addWidget(self.contagion_container)
        lay_orig = lay
        lay = clay

        # ---- 1. 2-Step Scavenging & Condition
        gb_scav = QGroupBox("2-Step Scavenging (Loot + Condition)")
        vs = QVBoxLayout(gb_scav)
        vs.setSpacing(5)
        self.scav_combo = QComboBox()
        self.scav_combo.addItems(SCAVENGE_ZONES)
        self.scav_zone_hint = QLabel("Tip: Right-click any building on the map to roll loot directly!")
        self.scav_zone_hint.setWordWrap(True)
        self.scav_zone_hint.setStyleSheet("color:#94a3b8; font-size:10px;")
        b_scav = QPushButton("Roll Scavenge (d20 Loot + d20 Condition)")
        b_scav.setStyleSheet("QPushButton { background:#1e3a5f; border-color:#3b82f6; font-weight:bold; }")
        b_scav.clicked.connect(self.roll_scavenge)
        vs.addWidget(self.scav_combo)
        vs.addWidget(b_scav)
        vs.addWidget(self.scav_zone_hint)
        lay.addWidget(gb_scav)

        # ---- 2. Task Hazard & Gunfire / Noise Meter
        gb_haz = QGroupBox("Task Hazards && Noise Escalation")
        vh = QVBoxLayout(gb_haz)
        vh.setSpacing(5)
        self.chk_loud = QCheckBox("Loud action / gunfire (+5 hazard trigger)")
        vh.addWidget(self.chk_loud)
        hrow = QHBoxLayout()
        b_task = QPushButton("Roll Task Hazard")
        b_task.clicked.connect(self.roll_task_hazard)
        b_noise = QPushButton("Roll Noise Meter")
        b_noise.setStyleSheet("QPushButton { background:#7f1d1d; border-color:#ef4444; font-weight:bold; }")
        b_noise.clicked.connect(self.roll_noise_meter)
        hrow.addWidget(b_task, 1)
        hrow.addWidget(b_noise, 1)
        vh.addLayout(hrow)

        self.btn_spawn_pending = QPushButton("Spawn Rolled Encounter on Map")
        self.btn_spawn_pending.setEnabled(False)
        self.btn_spawn_pending.setStyleSheet("QPushButton:enabled { background:#15803d; border-color:#22c55e; font-weight:bold; }")
        self.btn_spawn_pending.clicked.connect(self.spawn_pending_encounter)
        vh.addWidget(self.btn_spawn_pending)
        lay.addWidget(gb_haz)

        # ---- 3. Field GM d20 Tables
        gb_fld = QGroupBox("Field GM Tables (d20)")
        gf = QGridLayout(gb_fld)
        gf.setSpacing(5)
        b_br = QPushButton("Breach / Trap")
        b_br.clicked.connect(lambda: self.roll_simple_table("location_breaches", "Location Breach"))
        b_sv = QPushButton("Survivors / NPC")
        b_sv.clicked.connect(lambda: self.roll_simple_table("survivors", "Survivor Encounter"))
        b_wt = QPushButton("Weather Shift")
        b_wt.clicked.connect(self.roll_weather)
        b_vh = QPushButton("Vehicle / Fuel")
        b_vh.clicked.connect(lambda: self.roll_simple_table("vehicles", "Vehicle Check"))
        gf.addWidget(b_br, 0, 0)
        gf.addWidget(b_sv, 0, 1)
        gf.addWidget(b_wt, 1, 0)
        gf.addWidget(b_vh, 1, 1)

        self.btn_apply_weather = QPushButton("Apply Weather Vision")
        self.btn_apply_weather.setVisible(False)
        self.btn_apply_weather.clicked.connect(self._apply_pending_weather)
        gf.addWidget(self.btn_apply_weather, 2, 0, 1, 2)
        lay.addWidget(gb_fld)

        # ---- 4. 5 Contagion Zombie Archetypes Quick Spawner
        gb_z = QGroupBox("Spawn Infected (Click to Place at View Center)")
        gz = QGridLayout(gb_z)
        gz.setSpacing(4)
        z_defs = [
            ("Shambler", "HP 5 · Spd 2 · Grapple", "#3f6212"),
            ("Runner", "HP 7 · Spd 6 · Ambush", "#9a3412"),
            ("Bloater", "HP 12 · 3×3 Acid Pop", "#581c87"),
            ("Juggernaut", "2×2 · HP 20 · Arm 2", "#991b1b"),
            ("Swarm", "3×3 · HP 25 · Engulf", "#7f1d1d"),
        ]
        for idx, (zname, ztip, zcol) in enumerate(z_defs):
            bz = QPushButton(f"+ {zname}")
            bz.setToolTip(ztip)
            bz.setStyleSheet(f"QPushButton {{ background:{zcol}; border-color:#475569; font-weight:bold; padding:4px; }}")
            bz.clicked.connect(lambda _=False, zn=zname: self.spawn_enemies([(zn, 1)]))
            if idx == 4:
                gz.addWidget(bz, 2, 0, 1, 2)
            else:
                gz.addWidget(bz, idx // 2, idx % 2)
        lay.addWidget(gb_z)

        # ---- 5. GM Result Log + Pop Out Separate Window button
        lay = lay_orig
        gb_out = QGroupBox("GM Table Output")
        vo = QVBoxLayout(gb_out)
        self.gm_log = QTextEdit()
        self.gm_log.setReadOnly(True)
        self.gm_log.setMinimumHeight(140)
        self.gm_log.setStyleSheet("background:#0f141e; border:1px solid #263043; font-size:11px;")
        orow = QHBoxLayout()
        b_pop = QPushButton("Pop Out Window")
        b_pop.setToolTip("Open GM Table Output & GM Notes in a separate resizable window")
        b_pop.setStyleSheet("QPushButton { background:#1e3a5f; border-color:#3b82f6; font-weight:bold; }")
        b_pop.clicked.connect(lambda: self.open_output_window(tab_index=0))
        b_clr = QPushButton("Clear")
        b_clr.setFixedWidth(64)
        b_clr.clicked.connect(self.clear_output)
        orow.addWidget(b_pop, 1)
        orow.addWidget(b_clr)
        vo.addWidget(self.gm_log, 1)
        vo.addLayout(orow)
        lay.addWidget(gb_out, 1)

        scroll.setWidget(body)
        self.sync_ruleset()
        return scroll

    def sync_ruleset(self):
        """Dynamically rebuild GM roll table buttons from the active ruleset JSON."""
        rm = self.main.ruleset_manager
        rname = str(rm.active_ruleset_name or "Contagion")
        rprof = rm.get_active_profile() or {}
        mech = rprof.get("mechanics") or {}
        d_ft = int(mech.get("day_vision_ft", 40))
        n_ft = int(mech.get("night_vision_ft", 15))
        if hasattr(self, "btn_ruleset_vis"):
            self.btn_ruleset_vis.setText(f"{d_ft}/{n_ft} ft Vision")

        is_contagion = "contagion" in rname.lower()
        if hasattr(self, "contagion_container"):
            self.contagion_container.setVisible(is_contagion)

        if hasattr(self, "_custom_tables_lay"):
            while self._custom_tables_lay.count():
                item = self._custom_tables_lay.takeAt(0)
                if item.widget() is not None:
                    item.widget().deleteLater()
            ctables = rprof.get("custom_tables") or []
            if isinstance(ctables, list) and ctables:
                self.custom_tables_box.setTitle(f"{rname.replace('&', '&&')} — GM Tables")
                for tbl in ctables:
                    if not isinstance(tbl, dict):
                        continue
                    tname = str(tbl.get("name") or tbl.get("id") or "Roll Table")
                    b = QPushButton(tname.replace("&", "&&"))
                    b.setStyleSheet("QPushButton { background:#1e3a5f; border-color:#3b82f6; font-weight:bold; }")
                    b.clicked.connect(lambda _=False, t=tbl: self.roll_custom_ruleset_table(t))
                    self._custom_tables_lay.addWidget(b)
                self.custom_tables_box.setVisible(True)
            else:
                self.custom_tables_box.setVisible(False)

    def roll_custom_ruleset_table(self, tbl: dict, show_dialog: bool = False):
        total, breakdown, title, detail = roll_custom_table(tbl)
        tname = str(tbl.get("name") or "GM Table")
        html = (
            f"<div style='margin:3px 0;'>"
            f"<b style='color:#93c5fd;'>{tname}</b> "
            f"<span style='color:#94a3b8;'>({breakdown})</span><br>"
            f"<b>{title}:</b> {detail}"
            f"</div>"
        )
        self._emit_result(html, f"{tname}: {title} ({total})", show_dialog=show_dialog, dialog_title=tname)

    def _build_gm_notes_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 8, 6, 8)
        lay.setSpacing(6)

        lbl = QLabel("Private GM Notes (DM-only, never shown to Players; saved with map):")
        lbl.setWordWrap(True)
        lbl.setStyleSheet("color:#94a3b8; font-size:11px;")
        lay.addWidget(lbl)

        bar = QHBoxLayout()
        b_ts = QPushButton("+ Clock Stamp")
        b_ts.clicked.connect(self.insert_clock_stamp_in_notes)
        b_pop = QPushButton("Pop Out Window")
        b_pop.setStyleSheet("QPushButton { background:#1e3a5f; border-color:#3b82f6; font-weight:bold; }")
        b_pop.clicked.connect(lambda: self.open_output_window(tab_index=1))
        bar.addWidget(b_ts)
        bar.addWidget(b_pop, 1)
        lay.addLayout(bar)

        self.gm_notes_edit = QTextEdit()
        self.gm_notes_edit.setPlaceholderText(
            "Session prep, hidden caches, NPC factions, ambush triggers, safehouse structural HP..."
        )
        self.gm_notes_edit.setStyleSheet("background:#0f141e; border:1px solid #263043; font-size:12px;")
        self.gm_notes_edit.textChanged.connect(lambda: self.set_gm_notes(self.gm_notes_edit.toPlainText(), source="dock"))
        lay.addWidget(self.gm_notes_edit, 1)
        return w

    # ------------------------------------------------------------------ Pop-Out Output Window & GM Notes Sync
    def open_output_window(self, tab_index: int = 0):
        if self.output_window is None:
            self.output_window = GMOutputWindow(self)
        self.output_window.tabs.setCurrentIndex(max(0, min(1, int(tab_index))))
        self.output_window.show()
        self.output_window.raise_()
        self.output_window.activateWindow()

    def close_output_window(self):
        if self.output_window is not None:
            self.output_window.close()
            self.output_window = None

    def clear_output(self):
        self.output_history.clear()
        self.gm_log.clear()
        if self.output_window is not None:
            self.output_window.output_view.clear()

    def set_gm_notes(self, text: str, source: str = "external"):
        self.main.gm_notes = text
        if source != "dock" and self.gm_notes_edit.toPlainText() != text:
            self.gm_notes_edit.blockSignals(True)
            self.gm_notes_edit.setPlainText(text)
            self.gm_notes_edit.blockSignals(False)
        if source != "window" and self.output_window is not None:
            self.output_window.sync_notes(text)

    def insert_clock_stamp_in_notes(self):
        day, tr, lbl, is_night = self.main.campaign_clock.current_info()
        phase = "NIGHT" if is_night else "DAY"
        stamp = f"\n--- Day {day} | {tr} ({lbl} · {phase}) ---\n"
        cur = self.main.gm_notes or ""
        self.set_gm_notes(cur + stamp, source="external")

    # ------------------------------------------------------------------ Helpers
    def scavenge_zones(self):
        return list(SCAVENGE_ZONES)

    def zone_for_building(self, building_item) -> str:
        if building_item is None:
            return self.scav_combo.currentText()
        zone = str(getattr(building_item, "zone", "") or "").strip().lower()
        if zone in ZONE_TO_SCAVENGE:
            return ZONE_TO_SCAVENGE[zone]
        kind = str(getattr(building_item, "kind", "") or "").strip().lower()
        if kind in KIND_TO_SCAVENGE:
            return KIND_TO_SCAVENGE[kind]
        return "Residential / Apartments"

    def _contagion_data(self) -> dict:
        rm = self.main.ruleset_manager
        prof = rm.loaded_profiles.get("Contagion") or rm.get_active_profile() or {}
        return prof

    def _tables(self) -> dict:
        return self._contagion_data().get("gm_tables", {})

    def _enemies_by_name(self) -> dict:
        return {e["name"]: e for e in self._contagion_data().get("enemies", []) if "name" in e}

    def log_player_roll(self, roller: str, entry_html: str, source: str = ""):
        """Post a prominent player dice roll announcement in GM Output without re-broadcasting."""
        safe_roller = _html.escape(str(roller or "Player").strip() or "Player")
        src_clean = str(source or "").strip()
        src_badge = (
            f" <span style='color:#94a3b8; font-size:10px;'>({_html.escape(src_clean)})</span>"
            if src_clean else ""
        )
        card_html = (
            "<table width='100%' cellspacing='0' cellpadding='4' "
            "style='background-color:#132238; margin-top:4px; margin-bottom:4px;'>"
            "<tr>"
            "<td width='4' bgcolor='#38bdf8'></td>"
            "<td style='padding-left:6px;'>"
            f"<span style='color:#38bdf8; font-weight:bold;'>PLAYER ROLL &mdash; {safe_roller}</span>"
            f"{src_badge}<br>"
            f"{entry_html}"
            "</td>"
            "</tr>"
            "</table>"
        )
        self.output_history.append(card_html)
        if len(self.output_history) > 150:
            self.output_history = self.output_history[-150:]
        self.gm_log.append(card_html)
        sb = self.gm_log.verticalScrollBar()
        if sb is not None:
            sb.setValue(sb.maximum())
        if self.output_window is not None:
            self.output_window.append_html(card_html)

    def _emit_result(self, html: str, status: str, show_dialog: bool = False, dialog_title: str = "GM Result"):
        self.output_history.append(html)
        if len(self.output_history) > 150:
            self.output_history = self.output_history[-150:]
        self.gm_log.append(html)
        if self.output_window is not None:
            self.output_window.append_html(html)
        self.main.statusBar().showMessage(status)
        if self.chk_broadcast.isChecked() and hasattr(self.main, "_broadcast_roll_entry"):
            self.main._broadcast_roll_entry(html, status)
        # If triggered directly from map right-click and output window isn't open, show an instant popup!
        if show_dialog and not (self.output_window is not None and self.output_window.isVisible()):
            box = QMessageBox(self.main)
            box.setWindowTitle(dialog_title)
            box.setTextFormat(Qt.RichText)
            box.setText(html)
            b_pop = box.addButton("Pop Out Output Window", QMessageBox.ActionRole)
            box.addButton(QMessageBox.Ok)
            box.exec()
            if box.clickedButton() == b_pop:
                self.open_output_window(tab_index=0)

    def sync_selected_building(self, building_item):
        """Auto-select matching scavenging zone when DM clicks a generated BuildingItem."""
        if building_item is None:
            return
        target = self.zone_for_building(building_item)
        self.scav_combo.setCurrentText(target)
        lbl = getattr(building_item, "label", "") or getattr(building_item, "kind", "Building")
        self.scav_zone_hint.setText(f"Auto-matched '{lbl}' -> {target}")

    def _apply_contagion_vision(self):
        rprof = self.main.ruleset_manager.get_active_profile() or {}
        mech = rprof.get("mechanics") or {}
        day_ft = int(mech.get("day_vision_ft", 40))
        night_ft = int(mech.get("night_vision_ft", 15))
        Vision.day_ft, Vision.night_ft = day_ft, night_ft
        for spin, val in ((getattr(self.main, "day_spin", None), day_ft), (getattr(self.main, "night_spin", None), night_ft)):
            if spin is not None:
                spin.blockSignals(True)
                spin.setValue(val)
                spin.blockSignals(False)
        self.main.schedule_vision()
        self.main.update_range_label()
        self.main.statusBar().showMessage(
            f"Applied {rprof.get('system_name', 'Ruleset')} Vision: Daylight {day_ft} ft / Nightfall {night_ft} ft."
        )

    # ------------------------------------------------------------------ Table Rollers
    def scavenge_building(self, building_item, zone_override: str = None, show_dialog: bool = False):
        """Right-click shortcut: roll 2-step Scavenge Loot + Condition directly for a map building."""
        zone = zone_override or self.zone_for_building(building_item)
        self.scav_combo.setCurrentText(zone)
        b_lbl = getattr(building_item, "label", "") or getattr(building_item, "kind", "Building")
        self.roll_scavenge(zone_override=zone, source_label=b_lbl, show_dialog=show_dialog)

    def roll_scavenge(self, zone_override: str = None, source_label: str = "", show_dialog: bool = False):
        tables = self._tables()
        zone = zone_override or self.scav_combo.currentText()
        loot_rows = tables.get("scavenging", {}).get(zone, [])
        cond_rows = tables.get("item_condition", [])
        if not loot_rows:
            return
        r1 = random.randint(1, 20)
        r2 = random.randint(1, 20)
        loot = _lookup_band(loot_rows, r1)
        cond = _lookup_band(cond_rows, r2)
        loot_txt = loot[2] if loot else "Empty"
        cond_name = cond[2] if cond else "Standard"
        cond_col = cond[3] if cond else "#eab308"
        cond_det = cond[4] if cond else ""
        hdr = f"Scavenge: {source_label} ({zone})" if source_label else f"Scavenge ({zone})"
        html = (
            f"<div style='margin-bottom:4px;'>"
            f"<b style='color:#93c5fd;'>{hdr}</b><br>"
            f"<b>Step 1 Loot [d20={r1}]:</b> {loot_txt}<br>"
            f"<b>Step 2 Condition [d20={r2}]:</b> <span style='color:{cond_col};'><b>{cond_name}</b></span>"
            f" <span style='color:#9ca3af;'>({cond_det})</span></div>"
        )
        self._emit_result(html, f"Scavenged {source_label or zone}: [{r1}] {loot_txt[:48]} ({cond_name})",
                          show_dialog=show_dialog, dialog_title=hdr)

    def roll_task_hazard(self):
        _day, _tr, _lbl, is_night = self.main.campaign_clock.current_info()
        base_trig = 10 if is_night else 6
        loud_bonus = 5 if self.chk_loud.isChecked() else 0
        threshold = min(19, base_trig + loud_bonus)
        r_haz = random.randint(1, 20)
        phase = "Nightfall" if is_night else "Daylight"

        if r_haz > threshold:
            self._pending_spawn = []
            self.btn_spawn_pending.setEnabled(False)
            html = (
                f"<div><b style='color:#22c55e;'>Task Hazard ({phase}, trigger 1–{threshold}):</b> "
                f"d20={r_haz} &rarr; <b>All Clear!</b> No encounter triggered.</div>"
            )
            self._emit_result(html, f"Task Hazard Clear (d20={r_haz} > {threshold})")
            return

        r_comp = random.randint(1, 20)
        comp_rows = self._tables().get("encounter_composition", [])
        row = _lookup_band(comp_rows, r_comp)
        name = row[2] if row else "Wandering Pack"
        desc = row[3] if row else ""
        spawns = row[4] if (row and len(row) > 4) else []
        self._pending_spawn = list(spawns)
        self.btn_spawn_pending.setEnabled(bool(spawns))
        html = (
            f"<div><b style='color:#ef4444;'>ENCOUNTER TRIGGERED ({phase}, 1–{threshold}, d20={r_haz})!</b><br>"
            f"<b>Composition [d20={r_comp}]: {name}</b> — {desc}<br>"
            f"<span style='color:#fbbf24;'>Point guard Wits 11+ to spot first (else ambushed).</span></div>"
        )
        self._emit_result(html, f"Encounter Triggered: {name}!")

    def roll_noise_meter(self):
        _day, _tr, _lbl, is_night = self.main.campaign_clock.current_info()
        night_mod = 2 if is_night else 0
        raw = random.randint(1, 20)
        total = raw + night_mod
        rows = self._tables().get("noise_meter", [])
        row = _lookup_band(rows, total)
        title = row[2] if row else "Silence"
        col = row[3] if row else "#9ca3af"
        desc = row[4] if row else ""
        spawns = row[5] if (row and len(row) > 5) else []
        self._pending_spawn = list(spawns)
        self.btn_spawn_pending.setEnabled(bool(spawns))
        mod_txt = " +2 Night" if night_mod else ""
        html = (
            f"<div><b>Noise Meter [d20={raw}{mod_txt} &rarr; {total}]:</b> "
            f"<span style='color:{col};'><b>{title}</b></span> — {desc}</div>"
        )
        self._emit_result(html, f"Noise Meter ({total}): {title}")

    def roll_simple_table(self, key: str, label: str, show_dialog: bool = False):
        rows = self._tables().get(key, [])
        if not rows:
            return
        r = random.randint(1, 20)
        row = _lookup_band(rows, r)
        text = row[2] if row else ""
        html = f"<div><b style='color:#fbbf24;'>{label} [d20={r}]:</b> {text}</div>"
        self._emit_result(html, f"{label} [{r}]: {text[:60]}", show_dialog=show_dialog, dialog_title=label)

    def roll_weather(self):
        rows = self._tables().get("weather", [])
        if not rows:
            return
        r = random.randint(1, 20)
        row = _lookup_band(rows, r)
        name, desc = row[2], row[3]
        day_ft, night_ft = int(row[4]), int(row[5])
        self._pending_weather = (day_ft, night_ft, name)
        self.btn_apply_weather.setText(f"Apply '{name}' Vision ({day_ft}/{night_ft} ft)")
        self.btn_apply_weather.setVisible(True)
        html = f"<div><b style='color:#38bdf8;'>Weather Shift [d20={r}]: {name}</b> — {desc}</div>"
        self._emit_result(html, f"Weather: {name}")

    def _apply_pending_weather(self):
        if not self._pending_weather:
            return
        day_ft, night_ft, name = self._pending_weather
        Vision.day_ft, Vision.night_ft = day_ft, night_ft
        for spin, val in ((getattr(self.main, "day_spin", None), day_ft), (getattr(self.main, "night_spin", None), night_ft)):
            if spin is not None:
                spin.blockSignals(True)
                spin.setValue(val)
                spin.blockSignals(False)
        self.main.schedule_vision()
        self.main.update_range_label()
        self.main.statusBar().showMessage(f"Applied weather '{name}' vision: Day {day_ft} ft / Night {night_ft} ft.")

    # ------------------------------------------------------------------ Zombie Spawner
    def spawn_pending_encounter(self):
        if self._pending_spawn:
            self.spawn_enemies(self._pending_spawn)
            self._pending_spawn = []
            self.btn_spawn_pending.setEnabled(False)

    def spawn_enemies(self, spawn_list):
        """Spawn Contagion zombie tokens with full archetype stats near the viewport center."""
        enemies = self._enemies_by_name()
        center = self.main.view.mapToScene(self.main.view.viewport().rect().center())
        base_x = round(center.x() / CELL) * CELL
        base_y = round(center.y() / CELL) * CELL
        total_n = sum(max(1, int(cnt)) for _, cnt in spawn_list)
        offsets = spiral_offsets(total_n)
        oi = 0
        created = []
        for ename, count in spawn_list:
            e = enemies.get(ename, {"name": ename, "initials": auto_initials(ename), "color": "#ef4444", "size": 1, "hp": 5, "speed_sq": 2, "damage": "2 DMG", "special": ""})
            n_start = self.main.next_number(ename)
            for i in range(max(1, int(count))):
                dx, dy = offsets[oi] if oi < len(offsets) else (oi, 0)
                oi += 1
                sz = int(e.get("size", 1))
                nm = f"{ename} {n_start + i}"
                prof = {
                    "name": ename,
                    "hp": e.get("hp", 5),
                    "armor": e.get("armor", 0),
                    "speed_sq": e.get("speed_sq", 2),
                    "damage": e.get("damage", ""),
                    "bonus": f"HP {e.get('hp', 5)} · Spd {e.get('speed_sq', 2)} sq · {e.get('damage', '')} · {e.get('special', '')}",
                }
                tok = TokenItem(
                    nm, e.get("initials") or auto_initials(nm), e.get("color", "#ef4444"),
                    sz, player=False, ruleset="Contagion", category="Infected",
                    profile_name=ename, profile=prof,
                )
                tok.setPos(QPointF(base_x + dx * CELL * sz, base_y + dy * CELL * sz))
                created.append(tok)
        if created:
            self.main.undo.push(AddCommand(self.main.scene, created, f"Spawn {len(created)} Infected"))
            self.main.refresh_token_list()
            self.main.statusBar().showMessage(f"Spawned {len(created)} Contagion infected near view center.")

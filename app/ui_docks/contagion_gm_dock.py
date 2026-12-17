import html as _html
import math
import random
from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDockWidget, QFormLayout,
    QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QMainWindow,
    QMessageBox, QPushButton, QScrollArea, QTabWidget, QTextEdit, QVBoxLayout,
    QWidget,
)
from core.config import CELL, UNITS_PER_FT, Floors, auto_initials, spiral_offsets
from core.clock_dice import roll_custom_table
from map_canvas.authoring_items import PinItem
from map_canvas.canvas_items import BuildingItem, RoadItem, TokenItem
from map_canvas.overlays import AddCommand, MoveCommand, RemoveCommand
from map_canvas.vision import Vision
from map_canvas.world_assets import Atlas
from ui_docks.gm_tools import (
    ContagionCheatSheetWindow, PartySurvivalDashboard,
    SurvivorGeneratorDialog, WhisperPlayerDialog,
)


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

# Maps each of the 12 Contagion Job Backgrounds to:
#   (priority_label_or_kind_keywords, fallback_building_(kind, label, zone, w_ft, h_ft), pin_color_hex, prefer_edge)
JOB_START_ZONE_SPECS = {
    "IT / Systems Administrator": (
        ("data center", "relay", "server", "office"),
        ("relay", "Data Center", "commercial", 55.0, 35.0),
        "#38bdf8",
        False,
    ),
    "Paramedic / Nurse": (
        ("hospital", "clinic", "pharmacy", "medbay"),
        ("clinic", "Hospital", "medical", 65.0, 40.0),
        "#fb7185",
        False,
    ),
    "Firefighter": (
        ("fire stn", "fire_station", "firehouse", "fire"),
        ("fire_station", "Fire Stn", "commercial", 60.0, 40.0),
        "#fb923c",
        False,
    ),
    "Patrol Police Officer": (
        ("police hq", "police", "precinct", "gun shop"),
        ("police", "Police HQ", "police", 60.0, 40.0),
        "#60a5fa",
        False,
    ),
    "Military Veteran": (
        ("veterans hall", "bunker", "gun shop", "hall"),
        ("hall", "Veterans Hall", "commercial", 55.0, 35.0),
        "#4ade80",
        False,
    ),
    "Security Guard": (
        ("mall", "supermarket", "market", "security"),
        ("market", "Mall", "commercial", 65.0, 45.0),
        "#818cf8",
        False,
    ),
    "Janitor / Custodian": (
        ("sanitation", "custodial", "maintenance", "school"),
        ("warehouse", "Sanitation Bay", "industrial", 55.0, 35.0),
        "#2dd4bf",
        False,
    ),
    "Construction Worker": (
        ("construction", "hardware", "workshop", "job site"),
        ("hardware", "Construction", "hardware", 60.0, 35.0),
        "#facc15",
        False,
    ),
    "Auto Mechanic": (
        ("auto repair", "repair garage", "garage", "gas station"),
        ("hardware", "Auto Repair", "hardware", 55.0, 35.0),
        "#f59e0b",
        False,
    ),
    "Delivery Driver / Courier": (
        ("sorting hub", "sorting", "depot", "delivery"),
        ("depot", "Sorting Hub", "industrial", 60.0, 35.0),
        "#c084fc",
        False,
    ),
    "Warehouse Worker / Logistics": (
        ("cold storage", "warehouse", "logistics", "depot"),
        ("warehouse", "Cold Storage", "industrial", 65.0, 40.0),
        "#22d3ee",
        False,
    ),
    "Park Ranger / Hunter": (
        ("ranger outpost", "ranger", "cabin", "cottage"),
        ("cottage", "Ranger Outpost", "residential", 45.0, 30.0),
        "#a3e635",
        True,
    ),
}

START_ZONE_PIN_PREFIX = "Start:"


class StartingZonesDialog(QDialog):
    """Session 0 tool to designate a town on the map and place/pin Contagion Starting Zones."""

    def __init__(self, dock: "ContagionGMDock", towns: list, party_count: int, parent=None):
        super().__init__(parent or dock.main)
        self.setWindowTitle("Session 0 — Place Contagion Starting Zones in Town")
        self.resize(450, 290)
        self._towns = towns  # list of (display_label, settlement_or_None)

        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        intro = QLabel(
            "Designate one town on your map as the <b>Outbreak Starting Town</b>. "
            "Matches existing landmarks (Hospital, Police HQ, Fire Stn, etc.), adds any missing "
            "job buildings cleanly on open lots, and drops clickable Map Pins with all Tier 1–4 details."
        )
        intro.setWordWrap(True)
        intro.setStyleSheet("color:#cbd5e1; font-size:11px;")
        lay.addWidget(intro)

        form = QFormLayout()
        form.setSpacing(7)

        self.town_combo = QComboBox()
        for lbl, _s in towns:
            self.town_combo.addItem(lbl)
        form.addRow("Target Town", self.town_combo)

        self.mode_combo = QComboBox()
        self.mode_combo.addItem("All 12 Job Starting Zones (Complete Starting Town)", "all12")
        self.mode_combo.addItem(
            f"Active Party Tokens Only ({party_count} player token{'s' if party_count != 1 else ''})",
            "party",
        )
        form.addRow("Placement Mode", self.mode_combo)
        lay.addLayout(form)

        self.chk_visible = QCheckBox("Show Starting Zone pins on Player Screen (unchecked = GM-only highlight)")
        self.chk_visible.setChecked(False)
        lay.addWidget(self.chk_visible)

        self.chk_move_party = QCheckBox("Move active party tokens to their matched starting buildings")
        self.chk_move_party.setChecked(party_count > 0)
        lay.addWidget(self.chk_move_party)

        self.chk_clear_old = QCheckBox("Clear previous 'Start:' pins before placing")
        self.chk_clear_old.setChecked(True)
        lay.addWidget(self.chk_clear_old)

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Place Starting Zones")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def selected_options(self) -> dict:
        idx = self.town_combo.currentIndex()
        settlement = self._towns[idx][1] if 0 <= idx < len(self._towns) else None
        town_label = self._towns[idx][0] if 0 <= idx < len(self._towns) else "Town"
        return {
            "settlement": settlement,
            "town_label": town_label,
            "mode": self.mode_combo.currentData() or "all12",
            "visible_to_players": self.chk_visible.isChecked(),
            "move_party": self.chk_move_party.isChecked(),
            "clear_old": self.chk_clear_old.isChecked(),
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
        self.cheatsheet_window = None

        root = QWidget()
        rlay = QVBoxLayout(root)
        rlay.setContentsMargins(4, 4, 4, 4)
        rlay.setSpacing(4)

        self.tabs = QTabWidget()
        rlay.addWidget(self.tabs, 1)

        # ---- Tab 1: Tables & Spawner
        self.tabs.addTab(self._build_tables_tab(), "GM Tables")
        # ---- Tab 2: Live Party Survival Dashboard
        self.party_dashboard = PartySurvivalDashboard(self)
        self.tabs.addTab(self.party_dashboard, "Party")
        # ---- Tab 3: Private GM Notes
        self.tabs.addTab(self._build_gm_notes_tab(), "GM Notes")
        self.tabs.currentChanged.connect(self._on_tab_changed)

        self.setWidget(root)

    def _on_tab_changed(self, idx: int):
        if idx == 1 and hasattr(self, "party_dashboard"):
            self.party_dashboard.refresh()

    def refresh_party_dashboard(self):
        if hasattr(self, "party_dashboard"):
            self.party_dashboard.refresh()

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

        # ---- 0. Session 0: Starting Town & Starting Zones
        sz_row = QHBoxLayout()
        sz_row.setSpacing(4)
        b_jump_start = QPushButton("★ Starting Town")
        b_jump_start.setToolTip("Jump the DM camera straight to the world's highlighted Starting Town")
        b_jump_start.setStyleSheet(
            "QPushButton { background:#78350f; border-color:#f59e0b; color:#fef3c7; font-weight:bold; padding:5px 6px; }"
            "QPushButton:hover { background:#92400e; }"
        )
        b_jump_start.clicked.connect(self.jump_to_starting_town)
        b_start_zones = QPushButton("Starting Zones...")
        b_start_zones.setToolTip(
            "Choose a town and place/re-highlight all 12 Contagion job starting zones (or active party start locations)"
        )
        b_start_zones.setStyleSheet(
            "QPushButton { background:#065f46; border-color:#10b981; color:#ecfdf5; font-weight:bold; padding:5px 6px; }"
            "QPushButton:hover { background:#047857; }"
        )
        b_start_zones.clicked.connect(self.open_starting_zones_dialog)
        sz_row.addWidget(b_jump_start, 1)
        sz_row.addWidget(b_start_zones, 1)
        lay.addLayout(sz_row)

        # ---- 0b. Quick GM Productivity Bar (NPC Generator, Rules Cheat-Sheet, Private Web Whisper)
        qtools_row = QHBoxLayout()
        qtools_row.setSpacing(4)
        b_npc = QPushButton("NPC Gen")
        b_npc.setToolTip("Generate a living Contagion survivor NPC (attitude, goal, secret, stats) and spawn on map")
        b_npc.setStyleSheet("QPushButton { background:#1e293b; border-color:#38bdf8; color:#e0f2fe; font-weight:bold; padding:4px; }")
        b_npc.clicked.connect(self.open_survivor_generator)

        b_rules = QPushButton("Rules Ref")
        b_rules.setToolTip("Open searchable Contagion TTRPG GM Quick Reference Cheat-Sheet window")
        b_rules.setStyleSheet("QPushButton { background:#1e293b; border-color:#f59e0b; color:#fef3c7; font-weight:bold; padding:4px; }")
        b_rules.clicked.connect(self.open_cheatsheet_window)

        b_whisp = QPushButton("🔒 Whisper")
        b_whisp.setToolTip("Send a private GM whisper directly to one connected Web Player Client")
        b_whisp.setStyleSheet("QPushButton { background:#3b0764; border-color:#c084fc; color:#f3e8ff; font-weight:bold; padding:4px; }")
        b_whisp.clicked.connect(self.open_whisper_dialog)

        qtools_row.addWidget(b_npc, 1)
        qtools_row.addWidget(b_rules, 1)
        qtools_row.addWidget(b_whisp, 1)
        lay.addLayout(qtools_row)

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
        gb_z = QGroupBox("Spawn Infected")
        gz = QGridLayout(gb_z)
        gz.setSpacing(4)
        self.chk_spawn_in_fog = QCheckBox("Spawn outside Party Vision (in fog, 55–90 ft)")
        self.chk_spawn_in_fog.setToolTip(
            "Automatically places spawned infected in fogged streets/alleys 55–90 ft from the party instead of view center"
        )
        gz.addWidget(self.chk_spawn_in_fog, 0, 0, 1, 2)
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
                gz.addWidget(bz, 3, 0, 1, 2)
            else:
                gz.addWidget(bz, 1 + idx // 2, idx % 2)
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
        if self.cheatsheet_window is not None:
            self.cheatsheet_window.close()
            self.cheatsheet_window = None

    def open_cheatsheet_window(self):
        if self.cheatsheet_window is None:
            self.cheatsheet_window = ContagionCheatSheetWindow(self, parent=self.main)
        self.cheatsheet_window.show()
        self.cheatsheet_window.raise_()
        self.cheatsheet_window.activateWindow()

    def open_survivor_generator(self):
        dlg = SurvivorGeneratorDialog(self, parent=self.main)
        dlg.exec()

    def open_whisper_dialog(self):
        bridge = getattr(self.main, "_multiclient_bridge", None)
        sessions = []
        if bridge is not None and bridge.is_running:
            sessions = bridge.server.list_clients()
        dlg = WhisperPlayerDialog(self, sessions, parent=self.main)
        if dlg.exec() != QDialog.Accepted:
            return
        cid, _lbl, msg = dlg.selected_whisper()
        if bridge is not None and cid and msg:
            bridge.send_whisper(cid, msg)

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

    def _pick_fog_spawn_origin(self):
        """Find a clean street/alley point 55–100 ft from the party strictly outside Vision.visible and buildings."""
        scene = self.main.scene
        flr = Floors.active
        party = [
            it for it in scene.items()
            if isinstance(it, TokenItem) and it.player and (getattr(it, "floor", "1F") or "1F") == flr
        ]
        if not party:
            return None, 0.0
        px = sum(t.sceneBoundingRect().center().x() for t in party) / len(party)
        py = sum(t.sceneBoundingRect().center().y() for t in party) / len(party)
        vis_path = Vision.visible if (Vision.fog_on and not Vision.visible.isEmpty()) else None
        q_rad = 125.0 * UNITS_PER_FT
        qrect = QRectF(px - q_rad, py - q_rad, q_rad * 2.0, q_rad * 2.0)
        b_items = [
            it for it in scene.items(qrect)
            if isinstance(it, BuildingItem) and (getattr(it, "floor", "1F") or "1F") == flr
        ]
        angles = [2.0 * math.pi * k / 24.0 for k in range(24)]
        random.shuffle(angles)
        for dist_ft in (58.0, 72.0, 86.0, 102.0):
            dist_u = dist_ft * UNITS_PER_FT
            for ang in angles:
                cx = round((px + math.cos(ang) * dist_u) / CELL) * CELL
                cy = round((py + math.sin(ang) * dist_u) / CELL) * CELL
                pt = QPointF(cx + CELL * 0.5, cy + CELL * 0.5)
                if vis_path is not None and vis_path.contains(pt):
                    continue
                if any(b.contains_scene_point(pt) for b in b_items):
                    continue
                return QPointF(cx, cy), dist_ft
        # Fallback: 75 ft east of party centroid
        return QPointF(round((px + 75.0 * UNITS_PER_FT) / CELL) * CELL, round(py / CELL) * CELL), 75.0

    def spawn_enemies(self, spawn_list, outside_vision: bool = None):
        """Spawn Contagion zombie tokens with full archetype stats at view center or hidden in fog outside party vision."""
        enemies = self._enemies_by_name()
        use_fog = (
            bool(outside_vision)
            if outside_vision is not None
            else (hasattr(self, "chk_spawn_in_fog") and self.chk_spawn_in_fog.isChecked())
        )
        fog_dist_ft = 0.0
        origin = None
        if use_fog:
            origin, fog_dist_ft = self._pick_fog_spawn_origin()
        if origin is None:
            center = self.main.view.mapToScene(self.main.view.viewport().rect().center())
            base_x = round(center.x() / CELL) * CELL
            base_y = round(center.y() / CELL) * CELL
        else:
            base_x, base_y = origin.x(), origin.y()

        total_n = sum(max(1, int(cnt)) for _, cnt in spawn_list)
        offsets = spiral_offsets(total_n)
        oi = 0
        created = []
        flr = Floors.active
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
                tok.floor = flr
                tok.setPos(QPointF(base_x + dx * CELL * sz, base_y + dy * CELL * sz))
                created.append(tok)
        if created:
            self.main.undo.push(AddCommand(self.main.scene, created, f"Spawn {len(created)} Infected"))
            self.main.refresh_token_list()
            if origin is not None:
                self.main.statusBar().showMessage(
                    f"Spawned {len(created)} Contagion infected in fog (~{fog_dist_ft:.0f} ft from party)."
                )
            else:
                self.main.statusBar().showMessage(f"Spawned {len(created)} Contagion infected near view center.")
        return created

    # ------------------------------------------------------------------ Session 0: Starting Zones in Town
    def jump_to_starting_town(self):
        """Jump the DM view smoothly to the world's designated Starting Town (or first 'Start:' pin)."""
        w = getattr(Atlas, "current", None)
        st = w.get_starting_town() if (w is not None and hasattr(w, "get_starting_town")) else None
        if st is not None and hasattr(self.main, "go_to_settlement"):
            self.main.go_to_settlement(st)
            self.main.statusBar().showMessage(f"Jumped to Starting Town: {st.name} (all starting zones highlighted for GM).")
            return
        # Fallback for manual maps without Atlas: center on the first 'Start:' pin
        pins = [
            it for it in self.main.scene.items()
            if isinstance(it, PinItem) and str(it.title).startswith(START_ZONE_PIN_PREFIX)
        ]
        if pins:
            self.main.view.centerOn(pins[0].pos())
            self.main.statusBar().showMessage(f"Centered on {pins[0].title}.")
        else:
            self.open_starting_zones_dialog()

    def _available_towns(self):
        """Return [(display_label, settlement_or_None)] with designated Starting Town first."""
        view_c = self.main.view.mapToScene(self.main.view.viewport().rect().center())
        vcx_ft = view_c.x() / UNITS_PER_FT
        vcy_ft = view_c.y() / UNITS_PER_FT
        w = getattr(Atlas, "current", None)
        start_name = str(getattr(w, "starting_town_name", "") or "") if w is not None else ""
        towns = []
        if w is not None and hasattr(w, "all_settlements"):
            cands = [s for s in w.all_settlements() if getattr(s, "kind", "") in ("city", "town", "village")]
            # Designated Starting Town first, then Towns, then Cities, then Villages
            kind_order = {"town": 0, "city": 1, "village": 2}
            cands.sort(
                key=lambda s: (
                    0 if (start_name and s.name == start_name) else 1,
                    kind_order.get(s.kind, 3),
                    math.hypot(s.x - vcx_ft, s.y - vcy_ft),
                )
            )
            for s in cands:
                dist_mi = math.hypot(s.x - vcx_ft, s.y - vcy_ft) / 5280.0
                prefix = "★ [STARTING TOWN] " if (start_name and s.name == start_name) else ""
                lbl = f"{prefix}{s.name} ({s.kind.capitalize()} · {dist_mi:.1f} mi)"
                towns.append((lbl, s))
        towns.append(("Current View Center (Manual / Custom Town)", None))
        return towns

    def _materialize_town_chunks(self, settlement, district_r_ft: float = 650.0):
        """Ensure procedural world chunks covering a playable starting district around `settlement` are loaded."""
        if settlement is None:
            return
        if hasattr(self.main, "preload_town_core"):
            self.main.preload_town_core(settlement, max_radius_ft=district_r_ft, show_wait_cursor=False)
            return
        w = getattr(Atlas, "current", None)
        if w is None or not hasattr(w, "plan_chunk"):
            return
        bx0, by0, bx1, by1 = settlement.bbox()
        r_cap = max(350.0, float(district_r_ft))
        bx0 = max(bx0, settlement.x - r_cap)
        bx1 = min(bx1, settlement.x + r_cap)
        by0 = max(by0, settlement.y - r_cap)
        by1 = min(by1, settlement.y + r_cap)
        ch = float(getattr(w, "CHUNK_FT", 250))
        done = getattr(w, "done", None)
        if done is None:
            done = set()
            setattr(w, "done", done)
        numbers = {}
        added_any = False
        self.main._batch_adding = True
        try:
            for cx in range(math.floor(bx0 / ch), math.floor(bx1 / ch) + 1):
                for cy in range(math.floor(by0 / ch), math.floor(by1 / ch) + 1):
                    key = (cx, cy)
                    if key not in done:
                        self.main.instantiate(w.plan_chunk(*key), numbers)
                        done.add(key)
                        added_any = True
        finally:
            self.main._batch_adding = False
        if added_any:
            self.main.schedule_vision()

    def _find_open_lot(self, center_u: QPointF, radius_u: float, w_u: float, h_u: float, prefer_edge: bool, extra_rects: list):
        """Find a clean, grid-snapped, non-overlapping lot inside/around a town clear of buildings and roads."""
        scene = self.main.scene
        flr = Floors.active
        search_r = radius_u * 1.45
        qrect = QRectF(center_u.x() - search_r, center_u.y() - search_r, search_r * 2.0, search_r * 2.0)
        b_rects = list(extra_rects)
        road_shapes = []
        for it in scene.items(qrect):
            if (getattr(it, "floor", "1F") or "1F") != flr:
                continue
            if isinstance(it, BuildingItem):
                b_rects.append(it.sceneBoundingRect())
            elif isinstance(it, RoadItem):
                rp = it.shape().translated(it.pos())
                road_shapes.append((rp, rp.boundingRect()))

        pad = 12.0 * UNITS_PER_FT
        radii = (
            [radius_u * f for f in (0.95, 1.12, 1.28, 0.78, 1.42)]
            if prefer_edge
            else [radius_u * f for f in (0.28, 0.48, 0.68, 0.88, 1.08, 1.26)]
        )
        for rad in radii:
            steps = 20
            for k in range(steps):
                ang = (2.0 * math.pi * k) / steps + 0.17
                tx = round((center_u.x() + math.cos(ang) * rad - w_u * 0.5) / CELL) * CELL
                ty = round((center_u.y() + math.sin(ang) * rad - h_u * 0.5) / CELL) * CELL
                cand = QRectF(tx, ty, w_u, h_u)
                padded = cand.adjusted(-pad, -pad, pad, pad)
                if any(padded.intersects(br) for br in b_rects):
                    continue
                if any(rb.intersects(padded) and rp.intersects(padded) for rp, rb in road_shapes):
                    continue
                return QPointF(tx, ty)
        # Safe perimeter fallback
        tx = round((center_u.x() + radius_u * 1.15) / CELL) * CELL
        ty = round((center_u.y() - h_u * 0.5) / CELL) * CELL
        return QPointF(tx, ty)

    def open_starting_zones_dialog(self):
        towns = self._available_towns()
        party = [it for it in self.main.scene.items() if isinstance(it, TokenItem) and it.player]
        dlg = StartingZonesDialog(self, towns, len(party), parent=self.main)
        if dlg.exec() != QDialog.Accepted:
            return
        opts = dlg.selected_options()
        self.place_starting_zones_in_town(
            settlement=opts["settlement"],
            mode=opts["mode"],
            visible_to_players=opts["visible_to_players"],
            move_party=opts["move_party"],
            clear_old=opts["clear_old"],
        )

    def place_starting_zones_in_town(
        self,
        settlement=None,
        mode: str = "all12",
        visible_to_players: bool = False,
        move_party: bool = False,
        clear_old: bool = True,
        push_undo: bool = True,
        center_camera: bool = True,
    ):
        """Match/stamp Contagion Starting Zone buildings, GM-only roof highlights & Map Pins inside one town."""
        scene = self.main.scene
        flr = Floors.active
        w = getattr(Atlas, "current", None)
        if settlement is not None:
            district_r_ft = max(260.0, min(float(getattr(settlement, "radius", 420.0) or 420.0), 620.0))
            self._materialize_town_chunks(settlement, district_r_ft=district_r_ft)
            center_u = QPointF(settlement.x * UNITS_PER_FT, settlement.y * UNITS_PER_FT)
            radius_u = district_r_ft * UNITS_PER_FT
            town_name = settlement.name
            if w is not None:
                w.starting_town_name = town_name
        else:
            center_u = self.main.view.mapToScene(self.main.view.viewport().rect().center())
            radius_u = 360.0 * UNITS_PER_FT
            town_name = "Current Town"

        jobs = self._contagion_data().get("character_options", {}).get("jobs", [])
        jobs_by_name = {j.get("name", ""): j for j in jobs if j.get("name")}
        party_tokens = [it for it in scene.items() if isinstance(it, TokenItem) and it.player and (getattr(it, "floor", "1F") or "1F") == flr]

        def _resolve_job(raw_name: str):
            if raw_name in jobs_by_name:
                return jobs_by_name[raw_name]
            low = raw_name.lower().strip()
            if low:
                for j in jobs:
                    jn = str(j.get("name", "")).lower()
                    head = jn.split("/")[0].strip()
                    if low in jn or (head and head in low):
                        return j
            return jobs[0] if jobs else {"name": raw_name or "Survivor"}

        # Build list of placement targets: either all 12 Contagion jobs OR active party tokens
        targets = []
        if mode == "party" and party_tokens:
            for tok in party_tokens:
                prof = tok.profile if isinstance(tok.profile, dict) else {}
                sh = prof.get("sheet") if isinstance(prof.get("sheet"), dict) else {}
                jname = str(sh.get("job") or prof.get("name") or "")
                jobj = _resolve_job(jname)
                tier = max(1, min(4, int(sh.get("starting_tier", 2) or 2)))
                targets.append({"job_obj": jobj, "token": tok, "tier": tier})
        else:
            for jobj in jobs:
                targets.append({"job_obj": jobj, "token": None, "tier": None})

        # Remove previous 'Start:' pins & clear old GM building highlights if requested
        if clear_old:
            old_pins = []
            for it in scene.items():
                if isinstance(it, PinItem) and str(it.title).startswith(START_ZONE_PIN_PREFIX):
                    old_pins.append(it)
                elif isinstance(it, BuildingItem) and getattr(it, "start_zone_job", ""):
                    it.prepareGeometryChange()
                    it.start_zone_job = ""
                    it.start_zone_color = ""
                    it._refresh_geom_cache()
                    it.setZValue(2)
                    it.update()
            if old_pins:
                if push_undo:
                    self.main.undo.push(RemoveCommand(scene, old_pins))
                else:
                    for op in old_pins:
                        if op.scene() is scene:
                            scene.removeItem(op)

        # Gather existing buildings cleanly inside this Starting Town's main district
        qrect = QRectF(center_u.x() - radius_u * 1.15, center_u.y() - radius_u * 1.15, radius_u * 2.3, radius_u * 2.3)
        town_buildings = [
            it for it in scene.items(qrect)
            if isinstance(it, BuildingItem) and (getattr(it, "floor", "1F") or "1F") == flr
        ]
        used_bld_ids = set()
        used_centers = []
        new_items = []
        extra_rects = []
        job_to_building = {}
        summary_rows = []
        min_spread_u = 155.0 * UNITS_PER_FT

        for job_idx, tgt in enumerate(targets, 1):
            jobj = tgt["job_obj"]
            jname = str(jobj.get("name") or "Survivor")
            tok = tgt["token"]
            tier = tgt["tier"]

            kws, fallback_spec, pin_col, prefer_edge = JOB_START_ZONE_SPECS.get(
                jname,
                (("house", "shop"), ("shop", jname[:18], "commercial", 45.0, 35.0), "#38bdf8", False),
            )

            # Reuse already-matched building for same job if multiple party members share a job, else find best unused match
            matched_b = None
            if tok is not None and jname in job_to_building:
                matched_b = job_to_building[jname]
            else:
                best_score = -1
                for b in town_buildings:
                    if id(b) in used_bld_ids:
                        continue
                    blbl = str(getattr(b, "label", "") or "").lower()
                    bknd = str(getattr(b, "kind", "") or "").lower()
                    bzn = str(getattr(b, "zone", "") or "").lower()
                    score = -1
                    for rank, kw in enumerate(kws):
                        if kw == blbl or kw == bknd:
                            score = max(score, 100 - rank * 10)
                        elif kw in blbl or kw in bknd or kw == bzn:
                            score = max(score, 70 - rank * 10)
                    if score > 0 and used_centers:
                        c_pt = b.sceneBoundingRect().center()
                        if any(math.hypot(c_pt.x() - ux, c_pt.y() - uy) < min_spread_u for ux, uy in used_centers):
                            score -= 28
                    if score > best_score:
                        best_score = score
                        matched_b = b

            if matched_b is None:
                # Stamp the missing starting facility cleanly on an open lot inside/around this town!
                fk, flbl, fzone, fw_ft, fh_ft = fallback_spec
                w_u, h_u = fw_ft * UNITS_PER_FT, fh_ft * UNITS_PER_FT
                pos = self._find_open_lot(center_u, radius_u, w_u, h_u, prefer_edge, extra_rects)
                nb = BuildingItem(fk, w_u, h_u, label=flbl, zone=fzone)
                nb.floor = flr
                nb.setPos(pos)
                new_items.append(nb)
                town_buildings.append(nb)
                extra_rects.append(QRectF(pos.x(), pos.y(), w_u, h_u))
                matched_b = nb
                placed_tag = "new building"
            else:
                placed_tag = "matched"

            used_bld_ids.add(id(matched_b))
            job_to_building[jname] = matched_b
            br = matched_b.sceneBoundingRect()
            bc = br.center()
            used_centers.append((bc.x(), bc.y()))
            b_name = matched_b.label or matched_b.kind
            short_job = jname.split("/")[0].strip()

            # Apply GM-only glowing roof highlight + numbered job tag on the building itself (only in Starting Town)
            matched_b.start_zone_color = pin_col
            matched_b.start_zone_job = f"{job_idx} · {tok.name} ({short_job})" if tok is not None else f"{job_idx} · {short_job}"
            matched_b.setZValue(3.5)
            matched_b.update()

            locs = jobj.get("tier_locations") or []
            tgear = jobj.get("tier_gear") or []
            tier_names = ("Tier 1 Poor", "Tier 2 Standard", "Tier 3 Prepared", "Tier 4 Specialist")
            if tok is not None and tier is not None:
                ti = max(0, min(3, tier - 1))
                loc_str = locs[ti] if ti < len(locs) else b_name
                gear_str = ", ".join(tgear[ti]) if ti < len(tgear) else ""
                pin_title = f"{START_ZONE_PIN_PREFIX} {tok.name} — {loc_str}"
                pin_notes = (
                    f"Town: {town_name}\n"
                    f"Player: {tok.name} ({jname} · {tier_names[ti]})\n"
                    f"Facility: {b_name}\n"
                    f"Starting Location: {loc_str}\n"
                    f"Starter Gear: {gear_str}\n"
                    f"Job Perk: {jobj.get('bonus', '')}"
                )
            else:
                pin_title = f"{START_ZONE_PIN_PREFIX} {short_job} ({b_name})"
                lines = [f"Town: {town_name} | Facility: {b_name}", f"Job: {jname}", f"Perk: {jobj.get('bonus', '')}", ""]
                for ti, tlbl in enumerate(tier_names):
                    ltxt = locs[ti] if ti < len(locs) else b_name
                    gtxt = ", ".join(tgear[ti]) if ti < len(tgear) else ""
                    lines.append(f"{tlbl}: {ltxt} — {gtxt}")
                pin_notes = "\n".join(lines)

            pin = PinItem(
                title=pin_title,
                notes=pin_notes,
                category="Quest / Objective",
                color=pin_col,
                visible_to_players=visible_to_players,
                floor=flr,
            )
            pin.setPos(QPointF(br.right() - 10.0, br.top() + 10.0))
            new_items.append(pin)
            summary_rows.append(f"<b>{_html.escape(pin_title)}</b> &rarr; {_html.escape(b_name)} <i>({placed_tag})</i>")

        if new_items:
            if push_undo:
                self.main.undo.push(AddCommand(scene, new_items, f"Place Starting Zones in {town_name}"))
            else:
                for it in new_items:
                    if it.scene() is None:
                        scene.addItem(it)

        # Optionally move active party tokens to their matched job starting zones
        moves = []
        if move_party and party_tokens:
            for idx_p, tok in enumerate(party_tokens):
                prof = tok.profile if isinstance(tok.profile, dict) else {}
                sh = prof.get("sheet") if isinstance(prof.get("sheet"), dict) else {}
                jname = str(sh.get("job") or prof.get("name") or "")
                resolved_name = str(_resolve_job(jname).get("name") or jname)
                b = job_to_building.get(resolved_name) or job_to_building.get(jname)
                if b is None and job_to_building:
                    b = list(job_to_building.values())[idx_p % len(job_to_building)]
                if b is not None:
                    br = b.sceneBoundingRect()
                    d_u = tok.size * CELL
                    # Place token cleanly just outside the building's front doorway
                    dest = QPointF(
                        round((br.center().x() - d_u * 0.5) / CELL) * CELL,
                        round((br.bottom() + CELL * 0.5) / CELL) * CELL,
                    )
                    if dest != tok.pos():
                        moves.append((tok, QPointF(tok.pos()), dest))
            if moves:
                self.main.undo.push(MoveCommand(moves))

        # Refresh Pin Journal, vision, and optionally center DM camera on the starting town
        if hasattr(self.main, "pin_journal_dock"):
            self.main.pin_journal_dock.refresh_pins()
        self.main.schedule_vision()
        if center_camera:
            if settlement is not None and hasattr(self.main, "go_to_settlement"):
                self.main.go_to_settlement(settlement)
            else:
                self.main.view.centerOn(center_u)
        self.main.refresh_views()

        vis_tag = "visible to players" if visible_to_players else "GM-only highlight"
        html_out = (
            f"<div style='margin:3px 0;'>"
            f"<b style='color:#facc15;'>★ Starting Town Designated — {_html.escape(town_name)}</b> "
            f"<span style='color:#94a3b8;'>({len(summary_rows)} zones · {vis_tag})</span><br>"
            + "<br>".join(summary_rows)
            + "</div>"
        )
        self._emit_result(html_out, f"Starting Town: {town_name} ({len(summary_rows)} zones · {vis_tag}).")
        return len(summary_rows)

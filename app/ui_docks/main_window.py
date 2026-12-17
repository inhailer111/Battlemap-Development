import copy
import json
import math
import random
import re
import sys
from pathlib import Path
from PySide6.QtCore import Qt, QPointF, QRectF, QSize
from PySide6.QtGui import (
    QAction, QActionGroup, QColor, QIcon, QKeySequence, QPixmap, QUndoStack,
)
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QColorDialog, QComboBox, QDialog, QFileDialog,
    QFrame, QGraphicsItem, QGraphicsScene, QGridLayout, QHBoxLayout,
    QInputDialog, QLabel, QListWidgetItem, QMainWindow, QMessageBox,
    QPushButton, QSizePolicy, QSpinBox, QStackedWidget, QTabBar, QTabWidget,
    QToolButton, QVBoxLayout, QWidget,
)
from core.config import (
    UNITS_PER_FT, CELL, HALF, LIGHT_PEN, DARK_PEN,
    LEVELS, JUMP_PX, GENRE_CATEGORIES, MAPS_DIR, APP_STYLESHEET,
    FLOOR_ORDER, Floors, Zoom, Tokens, level_for_zoom, fmt_len,
    load_categories, save_categories, spiral_offsets, swatch, auto_initials, make_icon,
    apply_status_rings,
)
from core.characters import CharacterLibrary
from core.prefabs import PrefabLibrary, extract_prefab_from_items, instantiate_prefab_items
from core.math_utils import Snap, snap_point_to_grid
from core.rulesets import RulesetManager, RulesetSettingsDialog
from core.clock_dice import CampaignClock
from map_canvas.canvas_items import (
    UnderlayItem, TokenItem, BuildingItem, RoadItem, TerrainItem,
    DoorWallItem, FenceItem, PropItem, PinItem, HazardItem, item_from_dict,
)
from map_canvas.vision import Vision, reset_explored
from map_canvas.elevation import Elevation
from map_canvas.world_assets import Atlas, _ASSET_CACHE, _PROP_PIXMAP_CACHE, ensure_assets, list_all_props
from map_canvas.overlays import Pointer, Ruler, Template, Chalk, AddCommand, RemoveCommand, EditTokenCommand
from map_canvas.views import MapView
from map_canvas.iso_view import IsoEncounterWidget
from ui_docks.dialogs import TokenDialog, CategoryDialog, BuildingDialog
from ui_docks.dock_panels import DockPanelsMixin
from ui_docks.session_controller import SessionControllerMixin
from ui_docks.contagion_gm_dock import ContagionGMDock
from ui_docks.combat_dock import CombatDock
from ui_docks.pin_journal_dock import PinDialog, PinJournalDock
from ui_docks.character_creator import CharacterCreatorDialog
from ui_docks.character_roster import CharacterRosterDialog
from ui_docks.sheets import ensure_sheet_data, resolve_layout_key


class MainWindow(DockPanelsMixin, SessionControllerMixin, QMainWindow):
    def __init__(self):
        super().__init__()
        self.ruleset_manager = RulesetManager()
        self.character_library = CharacterLibrary()
        self.prefab_library = PrefabLibrary()
        self._prefabs = []
        self.campaign_clock = CampaignClock()
        self.resize(1400, 840)
        self.path = None
        self.categories = load_categories()
        self.token_color = QColor(self.categories[0]["color"])
        self.scene = QGraphicsScene(self)
        self.scene.setSceneRect(-HALF, -HALF, 2 * HALF, 2 * HALF)
        self.undo = QUndoStack(self)
        self.view = MapView(self.scene, self.undo, self)
        self.iso_view = IsoEncounterWidget(self.scene, self, is_player=False)
        self.iso_view.exitRequested.connect(lambda: self.toggle_iso_encounter(False))
        self.iso_view.canvas.stateSynced.connect(self.sync_player_iso)
        self.central_stack = QStackedWidget(self)
        self.central_stack.addWidget(self.view)
        self.central_stack.addWidget(self.iso_view)
        self.tool_actions = {}
        self.tool_pages = {}
        self.setCentralWidget(self.central_stack)
        self._tool_rail_host = QFrame(self)
        self._tool_rail_host.setObjectName("ToolRail")
        self._tool_rail_host.setFixedWidth(76)
        self._left_rail_tb = self.addToolBar("Tools Rail")
        self._left_rail_tb.setMovable(False)
        self._left_rail_tb.setFloatable(False)
        self._left_rail_tb.setContentsMargins(0, 0, 0, 0)
        self._left_rail_tb.setStyleSheet("QToolBar { background:#11151d; border:none; border-right:1px solid #232836; padding:0; }")
        self._left_rail_tb.addWidget(self._tool_rail_host)
        self.addToolBar(Qt.LeftToolBarArea, self._left_rail_tb)
        self.player_win, self.frame, self.mirror = None, None, True
        self.player_grid, self.ready = True, False
        self.roll_history = []
        self.player_notes = ""
        self.gm_notes = ""

        self.scale_pill = QLabel("1 sq = 5 ft")
        self.coord_pill = QLabel("X: 0 ft   Y: 0 ft")
        self.statusBar().addPermanentWidget(self.scale_pill)
        self.statusBar().addPermanentWidget(self.coord_pill)

        self.setTabPosition(Qt.RightDockWidgetArea, QTabWidget.North)
        self.build_menus()
        self.build_dock()
        self.build_player_dock()
        self.build_token_dock()
        self.combat_dock = CombatDock(self)
        self.addDockWidget(Qt.RightDockWidgetArea, self.combat_dock)
        self.tabifyDockWidget(self.token_dock, self.combat_dock)
        self.build_clock_and_dice_dock()
        self.contagion_gm_dock = ContagionGMDock(self)
        self.addDockWidget(Qt.RightDockWidgetArea, self.contagion_gm_dock)
        self.tabifyDockWidget(self.clock_dice_dock, self.contagion_gm_dock)
        self.pin_journal_dock = PinJournalDock(self)
        self.addDockWidget(Qt.RightDockWidgetArea, self.pin_journal_dock)
        self.tabifyDockWidget(self.contagion_gm_dock, self.pin_journal_dock)
        self._right_docks = [
            self.player_dock, self.token_dock, self.combat_dock,
            self.clock_dice_dock, self.contagion_gm_dock, self.pin_journal_dock,
        ]
        self.player_dock.raise_()
        for tab_bar in self.findChildren(QTabBar):
            tab_bar.setElideMode(Qt.ElideNone)
            tab_bar.setExpanding(False)
        self.resizeDocks([self.tool_dock, self.player_dock], [256, 352], Qt.Horizontal)
        self.refresh_prefab_list()
        self.set_tool("select")

        self.undo.cleanChanged.connect(self.update_title)
        self.update_title()
        self.statusBar().showMessage("Ready")
        self.view.refresh_level()
        self.setup_vision()
        self.apply_active_ruleset_mechanics(apply_vision=False, reset_clock=False)
        self._build_welcome_overlay()
        self.scene.changed.connect(self._update_welcome_overlay)
        self._update_welcome_overlay()

    def _build_welcome_overlay(self):
        """Subtle centered Quick-Launch card shown only when the GM canvas is completely empty."""
        self._welcome_dismissed = False
        card = QFrame(self.view.viewport())
        card.setObjectName("WelcomeCard")
        card.setStyleSheet(
            "QFrame#WelcomeCard {"
            "  background: rgba(17, 23, 36, 232);"
            "  border: 1px solid rgba(56, 189, 248, 85);"
            "  border-radius: 14px;"
            "}"
        )
        lay = QVBoxLayout(card)
        lay.setContentsMargins(26, 22, 26, 20)
        lay.setSpacing(10)

        title = QLabel("InfinityGrid Tabletop")
        title.setAlignment(Qt.AlignCenter)
        title.setStyleSheet("color:#f8fafc; font-size:18px; font-weight:800; background:transparent;")
        lay.addWidget(title)

        sub = QLabel("Generate a world, roll a dungeon, or load a saved campaign map to begin.")
        sub.setAlignment(Qt.AlignCenter)
        sub.setWordWrap(True)
        sub.setStyleSheet("color:#94a3b8; font-size:12px; background:transparent; margin-bottom:4px;")
        lay.addWidget(sub)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        for lbl, slot, var in (
            ("Generate World", self.generate_state, "primary"),
            ("Generate Dungeon", self.generate_dungeon_map, None),
            ("Open Map...", self.open_file, None),
        ):
            b = QPushButton(lbl)
            if var:
                b.setProperty("variant", var)
            b.setCursor(Qt.PointingHandCursor)
            b.setMinimumHeight(34)
            b.clicked.connect(lambda _=False, sl=slot: sl())
            btn_row.addWidget(b)
        lay.addLayout(btn_row)

        b_dis = QPushButton("Start with blank grid")
        b_dis.setCursor(Qt.PointingHandCursor)
        b_dis.setStyleSheet(
            "QPushButton { background:transparent; border:none; color:#64748b; font-size:11px; padding:2px; }"
            "QPushButton:hover { color:#cbd5e1; }"
        )
        b_dis.clicked.connect(self._dismiss_welcome_overlay)
        lay.addWidget(b_dis, 0, Qt.AlignCenter)

        card.setFixedWidth(495)
        card.adjustSize()
        self.welcome_card = card
        self._position_welcome_card()

    def _dismiss_welcome_overlay(self):
        self._welcome_dismissed = True
        if hasattr(self, "welcome_card"):
            self.welcome_card.hide()

    def _position_welcome_card(self):
        card = getattr(self, "welcome_card", None)
        if card is None:
            return
        vp = self.view.viewport()
        if vp.width() <= 0 or vp.height() <= 0:
            return
        card.adjustSize()
        cw, ch = card.width(), card.height()
        card.move(max(12, (vp.width() - cw) // 2), max(12, (vp.height() - ch) // 2))

    def _update_welcome_overlay(self, *_):
        if getattr(self, "_batch_adding", False):
            return
        card = getattr(self, "welcome_card", None)
        if card is None:
            return
        if getattr(self, "_welcome_dismissed", False) or Atlas.current is not None:
            if card.isVisible():
                card.hide()
            return
        has_items = any(it is not self.frame for it in self.scene.items())
        if has_items:
            if card.isVisible():
                card.hide()
        else:
            self._position_welcome_card()
            card.show()
            card.raise_()

    def act(self, menu, text, slot, shortcut=None, checkable=False, checked=False):
        a = QAction(text, self)
        if shortcut:
            a.setShortcut(QKeySequence(shortcut))
        if checkable:
            a.setCheckable(True)
            a.setChecked(checked)
            a.toggled.connect(slot)
        else:
            a.triggered.connect(lambda _=False: slot())
        menu.addAction(a)
        return a

    def add_spin(self, form, label, rng, val, slot, suffix="", step=1):
        sp = QSpinBox()
        sp.setRange(*rng)
        sp.setSingleStep(step)
        if suffix:
            sp.setSuffix(suffix)
        sp.setValue(val)
        sp.valueChanged.connect(slot)
        form.addRow(label, sp)
        return sp

    def build_menus(self):
        mb = self.menuBar()
        m = mb.addMenu("&File")
        self.act(m, "New", self.new_file, QKeySequence.New)
        self.act(m, "Open...", self.open_file, QKeySequence.Open)
        self.act(m, "Generate World / Region...", self.generate_state, "Ctrl+Shift+G")
        self.act(m, "Generate Dungeon...", self.generate_dungeon_map, "Ctrl+Shift+D")
        m.addSeparator()
        self.act(m, "Import Background Map Image...", self.import_underlay, "Ctrl+I")
        self.act(m, "Calibrate Imported Map Grid...", self.calibrate_underlay)
        self.act(m, "Remove Background Map Image", self.remove_underlay)
        m.addSeparator()
        self.act(m, "Save", self.save_file, QKeySequence.Save)
        self.act(m, "Save As...", self.save_as, QKeySequence.SaveAs)
        m.addSeparator()
        self.act(m, "Export Current View as PNG...", self.export_png)
        m.addSeparator()
        self.act(m, "Quit", self.close, QKeySequence.Quit)

        m = mb.addMenu("&Edit")
        u = self.undo.createUndoAction(self, "Undo")
        u.setShortcut(QKeySequence.Undo)
        r = self.undo.createRedoAction(self, "Redo")
        r.setShortcut(QKeySequence.Redo)
        m.addAction(u)
        m.addAction(r)
        m.addSeparator()
        self.act(m, "Delete Selected", self.view.delete_selected, "Del")
        self.act(m, "Select All", self.select_all, QKeySequence.SelectAll)
        m.addSeparator()
        self.act(m, "Save Selection as Prefab...", self.save_selection_as_prefab)

        m = mb.addMenu("&View")
        self.act(m, "Show Grid", lambda v: self.set_view("show_grid", v), "G", True, True)
        self.act(m, "Snap to Grid", self.set_snap, "S", True, True)

        grid_menu = m.addMenu("Grid Shape")
        grid_grp = QActionGroup(self)
        self._grid_actions = {}
        for label, gtype in (("Square Grid", "square"), ("Hex Grid (Pointy-Top)", "hex_pointy"),
                             ("Hex Grid (Flat-Top)", "hex_flat"), ("Gridless (Freeform)", "none")):
            act = QAction(label, self)
            act.setCheckable(True)
            act.setChecked(gtype == "square")
            act.triggered.connect(lambda _=False, gt=gtype: self.set_grid_type(gt))
            grid_grp.addAction(act)
            grid_menu.addAction(act)
            self._grid_actions[gtype] = act

        diag_menu = m.addMenu("Diagonal Measurement")
        diag_grp = QActionGroup(self)
        self._diag_actions = {}
        for label, drule in (("Standard / 5e (1-1-1)", "5e"), ("Pathfinder / 3.5e (1-2-1-2)", "pf"),
                             ("True Euclidean", "euclidean")):
            act = QAction(label, self)
            act.setCheckable(True)
            act.setChecked(drule == "5e")
            act.triggered.connect(lambda _=False, dr=drule: setattr(Snap, "diag_rule", dr))
            diag_grp.addAction(act)
            diag_menu.addAction(act)
            self._diag_actions[drule] = act

        m.addSeparator()
        self.dark_action = self.act(m, "Dark Canvas", self.set_dark, None, True, True)
        self.night_action = self.act(m, "Night Mode", self.set_night, "N", True, False)
        self.act(m, "Show Grid on Player Screen", self.set_player_grid, None, True, True)
        m.addSeparator()
        self.act(m, "Zoom In", lambda: self.view.zoom(1.25, True), QKeySequence.ZoomIn)
        self.act(m, "Zoom Out", lambda: self.view.zoom(0.8, True), QKeySequence.ZoomOut)
        self.act(m, "Reset Zoom", self.reset_zoom, "Ctrl+0")
        self.act(m, "Go to Origin", lambda: self.view.centerOn(0, 0), "Home")
        self.act(m, "Zoom to Selected Token", self.zoom_to_selected, "Z")
        self.act(m, "Zoom to Party", self.zoom_to_party, "Shift+Z")
        m.addSeparator()
        self.act(m, "Open GM Output & Notes Window", lambda: self.contagion_gm_dock.open_output_window(0), "F9")
        self.act(m, "Open GM Notes Window", lambda: self.contagion_gm_dock.open_output_window(1))
        self.act(m, "Pins && Location Journal", lambda: (self.pin_journal_dock.show(), self.pin_journal_dock.raise_()))
        flr_menu = m.addMenu("Elevation Floor")
        self._floor_menu_actions = {}
        flr_grp = QActionGroup(self)
        for flr in FLOOR_ORDER:
            fa = QAction(flr, self)
            fa.setCheckable(True)
            fa.setChecked(flr == Floors.active)
            fa.triggered.connect(lambda _=False, f=flr: self.set_active_floor(f))
            flr_grp.addAction(fa)
            flr_menu.addAction(fa)
            self._floor_menu_actions[flr] = fa
        flr_menu.addSeparator()
        self.ghost_floor_action = self.act(flr_menu, "Show Dimmed 1F Alignment Ghost", self.set_floor_ghost, None, True, True)
        self.contours_action = self.act(m, "Show 2D Topographic Contours && Cliffs", self.set_show_contours, None, True, Elevation.show_contours)
        self.iso_action = self.act(m, "Isometric 2.5D Encounter View", self.toggle_iso_encounter, "Shift+I", True, False)
        gm = m.addMenu("Go to City or Town")
        gm.aboutToShow.connect(lambda: self.fill_city_menu(gm))

        sm = mb.addMenu("&Settings")
        self.act(sm, "Ruleset Selection...", self.open_ruleset_settings)
        self.act(sm, "Customize Theme Colors...", self.open_theme_customizer)
        sm.addSeparator()
        self.act(sm, "Pen Display / XP-Pen Artist 13.3 Pro...", self.open_tablet_setup)
        self.compact_pen_action = self.act(
            sm,
            '13.3" Compact Pen Display Mode',
            self.set_compact_pen_display_mode,
            "Ctrl+Shift+P",
            True,
            False,
        )

        pm = mb.addMenu("&Player")
        self.act(pm, "Open Player Screen", self.open_player_screen, "F10")
        sub = pm.addMenu("Open on Screen")
        sub.aboutToShow.connect(lambda: self.fill_screen_menu(sub))
        self.act(pm, "Close Player Screen", self.close_player_screen)
        pm.addSeparator()
        self.act(pm, "Host Multi-Client Web Server...", self.open_multiclient_host)
        pm.addSeparator()
        self.act(pm, "Character Roster && Library...", self.open_character_roster, "Ctrl+Shift+C")
        self.act(pm, "Create New Character...", lambda: self.open_character_creator(created_by="dm"))
        pm.addSeparator()
        self.act(pm, "Match Player View to My View", self.match_my_view, "Ctrl+M")
        self.act(pm, "Center Player View on Party", self.center_on_party)
        self.laser_action = self.act(pm, "Laser Pointer (show cursor on player screen)",
                                     self.set_laser, "H", True, False)

        hm = mb.addMenu("&Help")
        self.act(hm, "Controls & Shortcuts", self.show_help_dialog, "F1")
        self.act(hm, "Active Ruleset Quick Reference...", self.show_ruleset_reference)

        # ---- Left 2-Column Compact Vertical Tool Palette (zero overflow on any screen!)
        rail_lay = QVBoxLayout(self._tool_rail_host)
        rail_lay.setContentsMargins(5, 6, 5, 6)
        rail_lay.setSpacing(3)
        group = QActionGroup(self)

        tool_sections = [
            ("VIEW", [("select", "Select", "V"), ("eraser", "Eraser", "E"),
                      ("measure", "Ruler", "M"), ("template", "AoE Template", "A")]),
            ("DRAW", [("pen", "Pen", "P"), ("line", "Line", "L"),
                      ("rect", "Rect", "R"), ("chalk", "Chalk", "C")]),
            ("BUILD", [("terrain", "Terrain", "Y"), ("road", "Road", "O"),
                       ("building", "Building", "B"), ("fence", "Fence", "F"),
                       ("doorwall", "Door / Wall", "D"), ("prop", "Prop", "K")]),
            ("GM", [("token", "Token", "T"), ("reveal", "Fog Reveal", "X"),
                    ("pin", "Map Pin", "I"), ("hazard", "Floor Hazard", "U"),
                    ("prefab", "Prefab Stamp", "J")]),
        ]
        for sec_title, items in tool_sections:
            hdr = QLabel(sec_title)
            hdr.setObjectName("RailHeader")
            hdr.setAlignment(Qt.AlignCenter)
            rail_lay.addWidget(hdr)
            grid = QGridLayout()
            grid.setContentsMargins(0, 0, 0, 2)
            grid.setSpacing(3)
            for idx, (key, label, sc) in enumerate(items):
                a = QAction(make_icon(key), label, self)
                a.setToolTip(f"{label} ({sc})")
                a.setCheckable(True)
                a.setShortcut(sc)
                a.triggered.connect(lambda _=False, k=key: self.set_tool(k))
                group.addAction(a)
                self.addAction(a)
                self.tool_actions[key] = a

                btn = QToolButton()
                btn.setObjectName("RailBtn")
                btn.setDefaultAction(a)
                btn.setIconSize(QSize(18, 18))
                btn.setFixedSize(31, 31)
                btn.setToolButtonStyle(Qt.ToolButtonIconOnly)
                btn.setCursor(Qt.PointingHandCursor)
                grid.addWidget(btn, idx // 2, idx % 2)
            rail_lay.addLayout(grid)
        rail_lay.addStretch()

        # ---- Clean Single Top Session & Map Bar (fits comfortably on 1280px+ screens!)
        tb = self.addToolBar("Session")
        tb.setMovable(False)
        tb.setIconSize(QSize(16, 16))
        tb.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)

        for key, label, tip, slot in (
            ("world", "World", "Generate World / Region (Ctrl+Shift+G)", self.generate_state),
            ("dungeon", "Dungeon", "Generate Dungeon (Ctrl+Shift+D)", self.generate_dungeon_map),
            ("roster", "Characters", "DM Character Roster & Library (Ctrl+Shift+C)", self.open_character_roster),
            ("tv", "Player TV", "Open Local Player Screen (F10)", self.open_player_screen),
            ("web", "Host Web", "Host Multi-Client Web Server (LAN / Port-Forward / Relay)", self.open_multiclient_host),
        ):
            qa = QAction(make_icon(key), label, self)
            qa.setToolTip(tip)
            qa.triggered.connect(lambda _=False, sl=slot: sl())
            tb.addAction(qa)

        tb.addSeparator()
        scale_lbl = QLabel("Scale:")
        scale_lbl.setStyleSheet("color:#94a3b8; font-weight:bold; padding:0 3px;")
        tb.addWidget(scale_lbl)
        self.scale_combo = QComboBox()
        self.scale_combo.addItems([f"1 sq = {name}" for name, _ in LEVELS])
        self.scale_combo.setFixedWidth(124)
        self.scale_combo.activated.connect(self.jump_to_level)
        tb.addWidget(self.scale_combo)

        tb.addSeparator()
        flr_lbl = QLabel("Floor:")
        flr_lbl.setStyleSheet("color:#94a3b8; font-weight:bold; padding:0 3px;")
        tb.addWidget(flr_lbl)
        self.floor_combo = QComboBox()
        self.floor_combo.addItems(list(FLOOR_ORDER))
        self.floor_combo.setCurrentText(Floors.active)
        self.floor_combo.setFixedWidth(76)
        self.floor_combo.setToolTip("Switch vertical elevation layer (B1 / 1F / 2F / 3F / Roof)")
        self.floor_combo.currentTextChanged.connect(self.set_active_floor)
        tb.addWidget(self.floor_combo)
        self.floor_ghost_chk = QCheckBox("1F Ghost")
        self.floor_ghost_chk.setChecked(Floors.show_ghost)
        self.floor_ghost_chk.setToolTip("Keep 1F walls & buildings dimmed underneath for upper/basement alignment")
        self.floor_ghost_chk.toggled.connect(self.set_floor_ghost)
        tb.addWidget(self.floor_ghost_chk)

        tb.addSeparator()
        self.night_action.setIcon(make_icon("night"))
        self.night_action.setText("Night")
        self.night_action.setToolTip("Night Mode (N)")
        self.laser_action.setIcon(make_icon("laser"))
        self.laser_action.setText("Laser")
        self.laser_action.setToolTip("Laser Pointer (H)")
        tb.addAction(self.night_action)
        tb.addAction(self.laser_action)
        self.iso_action.setText("Iso 2.5D")
        self.iso_action.setToolTip("Toggle 2.5D Isometric Encounter View (Shift+I)")
        tb.addAction(self.iso_action)

        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        tb.addWidget(spacer)

        self.ruleset_pill_btn = QPushButton("Ruleset")
        self.ruleset_pill_btn.setObjectName("RulesetPill")
        self.ruleset_pill_btn.setCursor(Qt.PointingHandCursor)
        self.ruleset_pill_btn.setToolTip("Active TTRPG Ruleset — click to switch system")
        self.ruleset_pill_btn.clicked.connect(self.open_ruleset_settings)
        tb.addWidget(self.ruleset_pill_btn)

        self.act_theme = QAction(make_icon("palette"), "Theme", self)
        self.act_theme.setToolTip("Customize UI Theme Colors (GM, F10 & Web Player)")
        self.act_theme.triggered.connect(self.open_theme_customizer)
        tb.addAction(self.act_theme)
        _btn_thm = tb.widgetForAction(self.act_theme)
        if _btn_thm is not None:
            _btn_thm.setObjectName("PanelToggle")
            _btn_thm.setCursor(Qt.PointingHandCursor)

        self.act_toggle_options = QAction(make_icon("sliders"), "Options", self)
        self.act_toggle_options.setCheckable(True)
        self.act_toggle_options.setChecked(True)
        self.act_toggle_options.setToolTip("Show / hide left Tool Options panel")
        self.act_toggle_options.triggered.connect(self.toggle_tool_options_dock)
        tb.addAction(self.act_toggle_options)
        _btn_opt = tb.widgetForAction(self.act_toggle_options)
        if _btn_opt is not None:
            _btn_opt.setObjectName("PanelToggle")
            _btn_opt.setCursor(Qt.PointingHandCursor)

        self.act_toggle_panels = QAction(make_icon("panels"), "GM Panels", self)
        self.act_toggle_panels.setCheckable(True)
        self.act_toggle_panels.setChecked(True)
        self.act_toggle_panels.setToolTip("Show / hide right GM panels for maximum map space")
        self.act_toggle_panels.triggered.connect(self.toggle_gm_panels)
        tb.addAction(self.act_toggle_panels)
        _btn_pan = tb.widgetForAction(self.act_toggle_panels)
        if _btn_pan is not None:
            _btn_pan.setObjectName("PanelToggle")
            _btn_pan.setCursor(Qt.PointingHandCursor)

    def open_theme_customizer(self):
        from ui_docks.theme_dialog import ThemeCustomizerDialog
        dlg = ThemeCustomizerDialog(self, parent=self)
        dlg.exec()

    def open_tablet_setup(self):
        from ui_docks.tablet_dialog import TabletSetupDialog
        dlg = TabletSetupDialog(self, parent=self)
        dlg.exec()

    def move_to_pen_display(self, screen, maximize: bool = True):
        """Move the GM window cleanly onto the chosen Pen Display (e.g. XP-Pen Artist 13.3 Pro)."""
        if screen is None:
            return
        geo = screen.availableGeometry()
        was_max = self.isMaximized()
        if was_max:
            self.showNormal()
        wh = self.windowHandle()
        if wh is not None and hasattr(wh, "setScreen"):
            try:
                wh.setScreen(screen)
            except Exception:
                pass
        if maximize:
            self.setGeometry(geo)
            self.showMaximized()
        else:
            w = min(self.width(), max(960, geo.width() - 40))
            h = min(self.height(), max(640, geo.height() - 40))
            self.setGeometry(
                geo.left() + max(0, (geo.width() - w) // 2),
                geo.top() + max(0, (geo.height() - h) // 2),
                w,
                h,
            )
            self.showNormal()
        if hasattr(self.view, "invalidate_surround_buffer"):
            self.view.invalidate_surround_buffer(rebake=True)
        self.statusBar().showMessage(
            f"Moved GM canvas to {screen.name()} ({geo.width()}×{geo.height()}) for Pen Display mode."
        )

    def set_compact_pen_display_mode(self, enabled: bool):
        """Collapse or restore side docks to maximize drawing canvas area on a 13.3\" 1080p Pen Display."""
        from core.tablet import TABLET_CFG, save_tablet_cfg
        on = bool(enabled)
        if hasattr(self, "compact_pen_action"):
            self.compact_pen_action.blockSignals(True)
            self.compact_pen_action.setChecked(on)
            self.compact_pen_action.blockSignals(False)
        if on:
            self.toggle_tool_options_dock(False)
            self.toggle_gm_panels(False)
            self.statusBar().showMessage('13.3" Compact Pen Display Mode ON (Ctrl+Shift+P to restore panels).')
        else:
            self.toggle_tool_options_dock(True)
            self.toggle_gm_panels(True)
            self.statusBar().showMessage('13.3" Compact Pen Display Mode OFF (side panels restored).')
        cfg = dict(TABLET_CFG)
        cfg["compact_13_mode"] = on
        save_tablet_cfg(cfg)

    def apply_theme(self, theme_dict: dict = None, persist: bool = False):
        from core.config import build_app_stylesheet
        from core.theme import ACTIVE_THEME, DEFAULT_THEME, mix_hex, rgba_str, set_active_theme
        clean = set_active_theme(theme_dict or ACTIVE_THEME, persist=persist)
        qss = build_app_stylesheet(clean)
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(qss)
        rail_bg = mix_hex(clean["bg_dark"], clean["surface"], 0.32)
        if hasattr(self, "_left_rail_tb"):
            self._left_rail_tb.setStyleSheet(
                f"QToolBar {{ background:{rail_bg}; border:none; border-right:1px solid {clean['border']}; padding:0; }}"
            )
        if hasattr(self, "welcome_card"):
            self.welcome_card.setStyleSheet(
                f"QFrame#WelcomeCard {{"
                f"  background: {rgba_str(clean['surface'], 236)};"
                f"  border: 1px solid {rgba_str(clean['accent_secondary'], 120)};"
                f"  border-radius: 14px;"
                f"}}"
            )
        if self.player_win is not None and hasattr(self.player_win, "apply_theme"):
            p_theme = clean if clean.get("sync_players", True) else DEFAULT_THEME
            self.player_win.apply_theme(p_theme)
        bridge = getattr(self, "_multiclient_bridge", None)
        if bridge is not None and bridge.is_running:
            bridge.push_state_if_changed(force=True)
        if persist:
            self.statusBar().showMessage(f"Saved custom theme ({clean.get('preset_name', 'Custom')}).")

    def toggle_tool_options_dock(self, visible: bool):
        if hasattr(self, "tool_dock"):
            self.tool_dock.setVisible(bool(visible))
        self.act_toggle_options.blockSignals(True)
        self.act_toggle_options.setChecked(bool(visible))
        self.act_toggle_options.blockSignals(False)

    def toggle_gm_panels(self, visible: bool):
        show = bool(visible)
        for d in getattr(self, "_right_docks", []):
            d.setVisible(show)
        if show and hasattr(self, "player_dock"):
            self.player_dock.raise_()
        self.act_toggle_panels.blockSignals(True)
        self.act_toggle_panels.setChecked(show)
        self.act_toggle_panels.blockSignals(False)


    def show_help_dialog(self):
        QMessageBox.information(
            self,
            "Controls & Shortcuts",
            "<b>Navigation</b><br>"
            "• <b>Mouse Wheel:</b> Zoom in / out<br>"
            "• <b>Middle / Right-Drag or Space + Drag:</b> Pan canvas<br>"
            "• <b>Z / Shift+Z:</b> Zoom to selected token / party<br>"
            "• <b>Home:</b> Return to origin (0, 0)<br><br>"
            "<b>Tactical & Editing Tools</b><br>"
            "• <b>V:</b> Select &nbsp;|&nbsp; <b>E:</b> Eraser &nbsp;|&nbsp; <b>M:</b> Ruler &nbsp;|&nbsp; <b>A:</b> AoE Template<br>"
            "• <b>P / L / R / C:</b> Pen, Line, Rect, Temporary Chalk<br>"
            "• <b>Y / O / B / F / D / K:</b> Terrain, Road, Building, Fence, Door/Wall, Prop<br>"
            "• <b>T:</b> Place Token &nbsp;|&nbsp; <b>X:</b> Manual Fog Reveal<br>"
            "• <b>Right-Click Token:</b> Toggle Status Rings or Edit<br>"
            "• <b>Click / Double-Click Door:</b> Open or Close (updates Line-of-Sight)<br>"
            "• <b>Ctrl+I:</b> Import Background Map Image &nbsp;|&nbsp; <b>G / S / N:</b> Grid, Snap, Night"
        )

    def set_tool(self, key):
        if key in self.tool_actions:
            self.tool_actions[key].setChecked(True)
        if key in self.tool_pages:
            self.tool_stack.setCurrentIndex(self.tool_pages[key])
            if key != "select" and hasattr(self, "tool_dock") and not self.tool_dock.isVisible():
                self.toggle_tool_options_dock(True)
        self.view.set_tool(key)
        self.view.setFocus()

    def set_view(self, attr, value):
        setattr(self.view, attr, value)
        self.view.viewport().update()

    def set_snap(self, v):
        self.view.snap = v
        Snap.on = v

    def set_grid_type(self, gtype):
        Snap.grid_type = gtype
        if hasattr(self.view, "_on_scene_mutated_invalidate"):
            self.view._on_scene_mutated_invalidate()
        self.refresh_views()

    def set_dark(self, v):
        old_default = DARK_PEN if self.view.dark else LIGHT_PEN
        self.view.dark = v
        if self.view.pen_color.name() == QColor(old_default).name():
            self.view.pen_color = QColor(DARK_PEN if v else LIGHT_PEN)
            swatch(self.pen_btn, self.view.pen_color)
        if hasattr(self.view, "_on_scene_mutated_invalidate"):
            self.view._on_scene_mutated_invalidate()
        self.view.viewport().update()

    def pick_aoe_color(self):
        c = QColorDialog.getColor(Template.color, self, "Template color")
        if c.isValid():
            Template.color = c
            swatch(self.aoe_btn, c)
            self.refresh_views()

    def clear_ruler_template(self):
        Ruler.active = False
        Template.active = False
        self.refresh_views()

    def rescan_prop_assets(self):
        _ASSET_CACHE.clear()
        _PROP_PIXMAP_CACHE.clear()
        cur = self.prop_combo.currentText()
        self.prop_combo.clear()
        self.prop_combo.addItems(list_all_props())
        if cur:
            self.prop_combo.setCurrentText(cur)
        self.statusBar().showMessage("Rescanned assets/props folder.")

    def load_genre_pack(self):
        choice = self.pack_combo.currentText()
        if choice == "Active Ruleset (Auto)":
            self.sync_token_presets_from_ruleset(force=True)
            return
        if choice == "Custom (Saved)":
            self.categories = load_categories()
            self.refresh_categories(0)
            if self.presets.count() > 0:
                self.apply_preset(self.presets.item(0))
            self.statusBar().showMessage("Loaded saved custom token categories.")
            return
        genre_map = {
            "Modern / Apocalypse": "apocalypse",
            "High Fantasy": "fantasy",
            "Sci-Fi / Cyberpunk": "scifi",
            "Western / Frontier": "western",
        }
        gkey = genre_map.get(choice, "apocalypse")
        self.categories = [dict(c) for c in GENRE_CATEGORIES[gkey]]
        save_categories(self.categories)
        self.refresh_categories(0)
        self.apply_preset(self.presets.item(0))
        self.statusBar().showMessage(f"Loaded {choice} token categories.")

    def sync_token_presets_from_ruleset(self, force: bool = False):
        """Auto-populate Token categories & enemy/unit presets from the active ruleset JSON."""
        if not force and hasattr(self, "pack_combo") and self.pack_combo.currentText() == "Custom (Saved)":
            return
        rprof = self.ruleset_manager.get_active_profile() or {}
        rname = str(self.ruleset_manager.active_ruleset_name or rprof.get("system_name", "")).lower()
        presets = []
        if "contagion" in rname:
            presets.append({"name": "Survivor", "color": "#3b82f6", "size": 1, "player": True, "numbered": False})
            presets.append({"name": "Ally", "color": "#22c55e", "size": 1, "player": False, "numbered": False})
            for e in rprof.get("enemies", []):
                presets.append({
                    "name": e.get("name", "Infected"),
                    "initials": e.get("initials", ""),
                    "color": e.get("color", "#ef4444"),
                    "size": int(e.get("size", 1)),
                    "player": False,
                    "numbered": True,
                })
        elif "one-page" in rname or "opr" in rname:
            colors = ("#3b82f6", "#22c55e", "#f59e0b", "#a855f7", "#ef4444", "#dc2626")
            for idx, u in enumerate(rprof.get("character_options", {}).get("unit_types", [])):
                presets.append({
                    "name": u.get("name", "Unit"),
                    "color": colors[idx % len(colors)],
                    "size": 2 if int(u.get("tough", 1)) >= 6 else 1,
                    "player": idx < 4,
                    "numbered": True,
                })
        elif "5e" in rname or "d&d" in rname or "pathfinder" in rname:
            presets = [dict(c) for c in GENRE_CATEGORIES["fantasy"]]
        elif "brp" in rname or "d100" in rname:
            presets = [
                {"name": "Investigator", "color": "#3b82f6", "size": 1, "player": True, "numbered": False},
                {"name": "Witness / NPC", "color": "#eab308", "size": 1, "player": False, "numbered": False},
                {"name": "Cultist", "color": "#dc2626", "size": 1, "player": False, "numbered": True},
                {"name": "Deep One / Ghoul", "color": "#15803d", "size": 1, "player": False, "numbered": True},
                {"name": "Eldritch Horror", "color": "#7e22ce", "size": 2, "player": False, "numbered": True},
            ]
        else:
            unit_opts = rprof.get("character_options", {}).get("unit_types", [])
            if unit_opts:
                colors = ("#3b82f6", "#a855f7", "#f59e0b", "#ef4444")
                for idx, u in enumerate(unit_opts):
                    presets.append({
                        "name": u.get("name", "Unit"),
                        "color": colors[idx % len(colors)],
                        "size": 2 if "Heavy" in str(u.get("name", "")) else 1,
                        "player": idx < 2,
                        "numbered": True,
                    })
            else:
                presets = [dict(c) for c in GENRE_CATEGORIES["apocalypse"]]

        if presets:
            self.categories = presets
            if hasattr(self, "presets"):
                self.refresh_categories(0)
                if self.presets.count() > 0:
                    self.apply_preset(self.presets.item(0))

    def sync_combat_turn_hud(self):
        if self.player_win is not None and hasattr(self.player_win, "sync_turn") and hasattr(self, "combat_dock"):
            self.player_win.sync_turn(self.combat_dock.active_turn_summary())

    def set_token_light(self, tok: TokenItem, light_ft: int, light_cone: int, light_color: str):
        old = tok.props()
        new = dict(old)
        new["light_ft"] = int(light_ft)
        new["light_cone"] = int(light_cone)
        new["light_color"] = str(light_color)
        self.undo.push(EditTokenCommand(tok, old, new))
        self.schedule_vision()
        self.refresh_views()
        if light_ft > 0:
            cone_s = f" ({light_cone}° cone — Q/E to rotate)" if light_cone < 360 else " (360°)"
            self.statusBar().showMessage(f"{tok.name} light: {light_ft} ft{cone_s}")
        else:
            self.statusBar().showMessage(f"Turned off light on {tok.name}.")

    def aim_token_light_at(self, tok: TokenItem, scene_pt):
        c = tok.center()
        ang = math.degrees(math.atan2(scene_pt.y() - c.y(), scene_pt.x() - c.x())) % 360.0
        old = tok.props()
        new = dict(old)
        new["facing"] = ang
        if int(new.get("light_ft", 0) or 0) <= 0:
            new["light_ft"] = 30
            new["light_cone"] = 60
            new["light_color"] = "#e0f2fe"
        self.undo.push(EditTokenCommand(tok, old, new))
        self.schedule_vision()
        self.refresh_views()
        self.statusBar().showMessage(f"Aimed {tok.name}'s light to {round(ang)}°.")

    def rotate_selected_tokens_light(self, delta_deg: float) -> bool:
        toks = [it for it in self.scene.selectedItems() if isinstance(it, TokenItem)]
        if not toks:
            return False
        for tok in toks:
            tok.facing = (float(tok.facing) + delta_deg) % 360.0
            tok.update()
        self.schedule_vision()
        self.refresh_views()
        if len(toks) == 1:
            self.statusBar().showMessage(f"{toks[0].name} facing: {round(toks[0].facing)}° (Q/E to rotate)")
        return True

    def toggle_token_status(self, tok, status_name, checked):
        old = tok.props()
        new = dict(old)
        st = list(new.get("statuses", []))
        if checked and status_name not in st:
            st.append(status_name)
        elif not checked and status_name in st:
            st.remove(status_name)
        new["statuses"] = st
        self.undo.push(EditTokenCommand(tok, old, new))

    # ---- Underlay map image import & calibration
    def import_underlay(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Import Background Map Image", str(MAPS_DIR),
            "Images (*.png *.jpg *.jpeg *.webp *.bmp)"
        )
        if not path:
            return
        pm = QPixmap(path)
        if pm.isNull():
            QMessageBox.warning(self, "Import Failed", "Could not load that image file.")
            return
        self.remove_underlay()
        w_units = (pm.width() / 70.0) * CELL
        h_units = (pm.height() / 70.0) * CELL
        it = UnderlayItem(path, w_units, h_units, 1.0)
        it.setPos(0, 0)
        self.scene.addItem(it)
        self.view.fitInView(QRectF(0, 0, w_units, h_units), Qt.KeepAspectRatio)
        self.view.refresh_level()
        self.statusBar().showMessage("Imported map image. Use File > Calibrate Imported Map Grid to match squares.")

    def calibrate_underlay(self):
        underlays = [it for it in self.scene.items() if isinstance(it, UnderlayItem)]
        if not underlays:
            self.statusBar().showMessage("Import a background map image first (File > Import Background Map Image).")
            return
        self.view._calibrating_underlay = underlays[0]
        self.view.viewport().setCursor(Qt.CrossCursor)
        self.statusBar().showMessage("CALIBRATE GRID: Click and drag a square over ONE grid cell on the image.")

    def remove_underlay(self):
        for it in [i for i in self.scene.items() if isinstance(i, UnderlayItem)]:
            self.scene.removeItem(it)

    # ---- player screen, fog of war and day/night

    def set_laser(self, v):
        Pointer.laser = v
        if not v:
            Pointer.dm = None
        self.update_player_pointer()

    def update_player_pointer(self):
        if self.player_win is not None:
            self.player_win.view.viewport().update()

    def pick_chalk_color(self):
        c = QColorDialog.getColor(Chalk.color, self, "Whiteboard color")
        if c.isValid():
            Chalk.color = c
            swatch(self.chalk_btn, c)

    def chalk_undo(self):
        if Chalk.strokes:
            Chalk.strokes.pop()
            self.refresh_views()

    def chalk_clear(self):
        Chalk.strokes.clear()
        Chalk.cur = None
        self.refresh_views()

    def set_fog_darkness(self, v):
        Vision.fog_alpha = round(255 * v / 100)
        self.fog_label.setText(f"Player fog darkness: {v}%")
        self.refresh_views()

    def set_min_token(self, *_):
        Tokens.min_dm, Tokens.min_tv = self.min_dm_spin.value(), self.min_tv_spin.value()
        self.refresh_token_geometry()
        self.refresh_views()

    def refresh_token_geometry(self):
        for it in list(TokenItem._instances):
            try:
                if it.scene() is self.scene:
                    it.refresh_geometry()
            except RuntimeError:
                TokenItem._instances.discard(it)

    def detach_mirror_for_player_nav(self):
        """Immediately release Follow-GM lock on independent F10 nav without mutating PlayerFrame mid-drag."""
        if not self.mirror:
            return
        self.mirror = False
        if hasattr(self, "mirror_chk"):
            self.mirror_chk.blockSignals(True)
            self.mirror_chk.setChecked(False)
            self.mirror_chk.blockSignals(False)
        if self.player_win is not None and hasattr(self.player_win, "sync_mirror_state"):
            self.player_win.sync_mirror_state(False)
        self.update_frame_visibility()

    def player_navigated(self):
        if self.player_win is None or getattr(self, "_syncing", False):
            return
        view = self.player_win.view
        self._syncing = True
        try:
            rect = view.mapToScene(view.viewport().rect()).boundingRect()
            self.ensure_frame()
            self._set_frame_rect_silent(rect)
            name = LEVELS[level_for_zoom(view.transform().m11())][0]
            lbl_txt = f"Players see {fmt_len(rect.width())} x {fmt_len(rect.height())} (1 sq = {name})."
            if self.frame_label.text() != lbl_txt:
                self.frame_label.setText(lbl_txt)
            if self.mirror:
                self.mirror = False
                if hasattr(self, "mirror_chk"):
                    self.mirror_chk.blockSignals(True)
                    self.mirror_chk.setChecked(False)
                    self.mirror_chk.blockSignals(False)
                if hasattr(self.player_win, "sync_mirror_state"):
                    self.player_win.sync_mirror_state(False)
                self.update_frame_visibility()
        finally:
            self._syncing = False
        self.schedule_detail()
        bridge = getattr(self, "_multiclient_bridge", None)
        if bridge is not None and bridge.is_running:
            bridge.push_camera_realtime()

    def on_dm_view_changed(self):
        if self.ready:
            if self.mirror and self.player_win is not None:
                try:
                    dm_nav = bool(getattr(self.view, "_is_navigating", False))
                    if dm_nav:
                        self.player_win.view._begin_mirror_fast_nav()
                        t = getattr(self, "_mirror_sync_timer", None)
                        if t is not None:
                            if not t.isActive():
                                t.start()
                        else:
                            self.sync_player_view(fast=True)
                    else:
                        self.sync_player_view(fast=False)
                except RuntimeError:
                    self.player_win = None
            bridge = getattr(self, "_multiclient_bridge", None)
            if bridge is not None and bridge.is_running:
                bridge.push_camera_realtime()
            if not getattr(self.view, "_is_navigating", False):
                self.schedule_detail()

    def on_zoom_changed(self):
        if self.ready:
            if self.frame is not None:
                self.frame.refresh()
            if not getattr(self.view, "_is_navigating", False):
                self.refresh_token_geometry()
            self.on_dm_view_changed()

    def update_scale_ui(self, level):
        self.scale_combo.blockSignals(True)
        self.scale_combo.setCurrentIndex(level)
        self.scale_combo.blockSignals(False)

    def jump_to_level(self, index):
        self.view.set_zoom(JUMP_PX / (LEVELS[index][1] * UNITS_PER_FT))
        self.view.setFocus()

    def reset_zoom(self):
        c = self.view.mapToScene(self.view.viewport().rect().center())
        self.view.resetTransform()
        self.view.centerOn(c)
        self.view.refresh_level()

    def select_all(self):
        for it in self.scene.items():
            if not isinstance(it, UnderlayItem):
                it.setSelected(True)

    def pick_pen_color(self):
        c = QColorDialog.getColor(self.view.pen_color, self, "Pen color")
        if c.isValid():
            self.view.pen_color = c
            swatch(self.pen_btn, c)

    # --- tokens
    def pick_token_color(self):
        c = QColorDialog.getColor(self.token_color, self, "Token color")
        if c.isValid():
            self.token_color = c
            swatch(self.tok_btn, c)

    def apply_preset(self, item):
        if item is None:
            return
        cat = self.categories[self.presets.row(item)]
        self.name_edit.setText(cat["name"])
        self.ini_edit.setText(cat.get("initials", ""))
        self.token_color = QColor(cat["color"])
        swatch(self.tok_btn, cat["color"])
        self.size_spin.setValue(cat["size"])
        self.player_chk.setChecked(cat.get("player", False))
        self.number_chk.setChecked(cat.get("numbered", False))

    def refresh_categories(self, select=None):
        self.presets.clear()
        for cat in self.categories:
            pm = QPixmap(14, 14)
            pm.fill(QColor(cat["color"]))
            label = cat["name"] + ("  (player)" if cat.get("player") else "")
            self.presets.addItem(QListWidgetItem(QIcon(pm), label))
        if select is not None and 0 <= select < len(self.categories):
            self.presets.setCurrentRow(select)

    def current_category(self):
        return {"name": self.name_edit.text().strip() or "Token", "initials": self.ini_edit.text().strip(),
                "color": self.token_color.name(), "size": self.size_spin.value(),
                "player": self.player_chk.isChecked(), "numbered": self.number_chk.isChecked()}

    def new_category(self):
        dlg = CategoryDialog(self, self.current_category())
        if dlg.exec() == QDialog.Accepted:
            self.categories.append(dlg.result_cat())
            save_categories(self.categories)
            self.refresh_categories(len(self.categories) - 1)

    def edit_category(self):
        row = self.presets.currentRow()
        if row < 0:
            self.statusBar().showMessage("Pick a category in the list first.")
            return
        dlg = CategoryDialog(self, self.categories[row])
        if dlg.exec() == QDialog.Accepted:
            self.categories[row] = dlg.result_cat()
            save_categories(self.categories)
            self.refresh_categories(row)

    def delete_category(self):
        row = self.presets.currentRow()
        if row < 0:
            self.statusBar().showMessage("Pick a category in the list first.")
            return
        name = self.categories[row]["name"]
        if QMessageBox.question(self, "Delete category", f"Delete the category \"{name}\"?") == QMessageBox.Yes:
            del self.categories[row]
            save_categories(self.categories)
            self.refresh_categories()

    def next_number(self, base):
        rx = re.compile(r"^" + re.escape(base) + r"\s+(\d+)$")
        nums = []
        for t in list(TokenItem._instances):
            try:
                if t.scene() is not self.scene:
                    continue
                m = rx.match(t.name)
            except RuntimeError:
                TokenItem._instances.discard(t)
                continue
            if m:
                nums.append(int(m.group(1)))
        return max(nums, default=0) + 1

    def make_tokens(self, sp):
        count, size = self.count_spin.value(), self.size_spin.value()
        size_units = size * CELL
        numbered = self.number_chk.isChecked()
        base = self.name_edit.text().strip()
        first = 1
        if numbered:
            base = re.sub(r"\s*\d+\s*$", "", base) or "Token"
            first = self.next_number(base)
        ini = self.ini_edit.text().strip()
        snap = self.view.snap and Snap.grid_type != "none"
        pitch = max(size_units, Snap.step) if snap else size_units * 1.1
        if snap and Snap.grid_type == "square":
            ox = math.floor(sp.x() / Snap.step) * Snap.step
            oy = math.floor(sp.y() / Snap.step) * Snap.step
        elif snap:
            snapped = snap_point_to_grid(sp)
            ox, oy = snapped.x() - size_units / 2, snapped.y() - size_units / 2
        else:
            ox, oy = sp.x() - size_units / 2, sp.y() - size_units / 2
        occupied = set()
        for t in list(TokenItem._instances):
            try:
                if t.scene() is self.scene:
                    occupied.add((round(t.pos().x()), round(t.pos().y())))
            except RuntimeError:
                TokenItem._instances.discard(t)
        offsets = []
        if count > 1 and self.arrange_combo.currentText() == "Scatter":
            r = self.spread_spin.value()
            offsets = [(dx, dy) for dx in range(-r, r + 1) for dy in range(-r, r + 1) if dx * dx + dy * dy <= r * r]
            random.shuffle(offsets)
        offsets += spiral_offsets(count * 4 + 25)
        spots, used = [], set()
        for dx, dy in offsets:
            if (dx, dy) in used:
                continue
            used.add((dx, dy))
            x, y = ox + dx * pitch, oy + dy * pitch
            if count > 1 and (round(x), round(y)) in occupied:
                continue
            spots.append((x, y))
            if len(spots) == count:
                break
        toks = []
        for i, (x, y) in enumerate(spots):
            name = f"{base} {first + i}" if numbered else base
            tok = TokenItem(name, ini or auto_initials(name), self.token_color, size, self.player_chk.isChecked())
            tok.setPos(x, y)
            toks.append(tok)
        return toks

    # ---- multi-floor elevation layers, map pins, structural HP & reusable prefabs

    def set_active_floor(self, flr: str):
        if flr not in FLOOR_ORDER:
            flr = "1F"
        Floors.active = flr
        if hasattr(self, "floor_combo") and self.floor_combo.currentText() != flr:
            self.floor_combo.blockSignals(True)
            self.floor_combo.setCurrentText(flr)
            self.floor_combo.blockSignals(False)
        for k, act in getattr(self, "_floor_menu_actions", {}).items():
            act.blockSignals(True)
            act.setChecked(k == flr)
            act.blockSignals(False)
        self.apply_floor_visibility()
        if hasattr(self.view, "_on_scene_mutated_invalidate"):
            self.view._on_scene_mutated_invalidate()
        self.schedule_vision()
        if self.player_win is not None:
            self.player_win.sync_floor()
        self.statusBar().showMessage(f"Active elevation layer: {flr}")

    def set_floor_ghost(self, enabled: bool):
        Floors.show_ghost = bool(enabled)
        if hasattr(self, "floor_ghost_chk") and self.floor_ghost_chk.isChecked() != Floors.show_ghost:
            self.floor_ghost_chk.blockSignals(True)
            self.floor_ghost_chk.setChecked(Floors.show_ghost)
            self.floor_ghost_chk.blockSignals(False)
        if hasattr(self, "ghost_floor_action") and self.ghost_floor_action.isChecked() != Floors.show_ghost:
            self.ghost_floor_action.blockSignals(True)
            self.ghost_floor_action.setChecked(Floors.show_ghost)
            self.ghost_floor_action.blockSignals(False)
        self.apply_floor_visibility()
        if hasattr(self.view, "_on_scene_mutated_invalidate"):
            self.view._on_scene_mutated_invalidate()

    def set_show_contours(self, enabled: bool):
        Elevation.show_contours = bool(enabled)
        if hasattr(self, "contours_action") and self.contours_action.isChecked() != Elevation.show_contours:
            self.contours_action.blockSignals(True)
            self.contours_action.setChecked(Elevation.show_contours)
            self.contours_action.blockSignals(False)
        if hasattr(self.view, "_on_scene_mutated_invalidate"):
            self.view._on_scene_mutated_invalidate()
        self.refresh_views()

    def set_token_altitude(self, tok, alt_ft: float):
        tok.altitude_ft = max(0.0, float(alt_ft or 0.0))
        tok.update()
        self.refresh_views()
        if hasattr(self, "iso_view") and self.iso_view is not None and self.iso_view.isVisible():
            self.iso_view.refresh_scene()
        self.statusBar().showMessage(f"{tok.name or 'Token'} altitude set to +{tok.altitude_ft:.0f} ft.")

    def iso_default_center(self):
        vr = self.view_rect()
        flr = Floors.active
        in_view = [
            it.center() for it in self.scene.items(vr)
            if isinstance(it, TokenItem) and it.player and (getattr(it, "floor", "1F") or "1F") == flr
        ]
        if in_view:
            return QPointF(sum(p.x() for p in in_view) / len(in_view), sum(p.y() for p in in_view) / len(in_view))
        return vr.center()

    def toggle_iso_encounter(self, enabled: bool):
        enabled = bool(enabled)
        if hasattr(self, "iso_action") and self.iso_action.isChecked() != enabled:
            self.iso_action.blockSignals(True)
            self.iso_action.setChecked(enabled)
            self.iso_action.blockSignals(False)
        if enabled:
            self.central_stack.setCurrentIndex(1)
            self.iso_view.canvas.frame_center(self.iso_default_center())
            self.iso_view.canvas.setFocus()
            self.sync_player_iso()
            self.statusBar().showMessage("Isometric 2.5D Encounter View active — drag to measure 3D distance, Q/E to rotate.")
        else:
            self.central_stack.setCurrentIndex(0)
            if self.player_win is not None and hasattr(self.player_win, "set_iso_mode"):
                self.player_win.set_iso_mode(False)
            self.refresh_views()
            self.statusBar().showMessage("Returned to 2D Top-Down Map.")

    def sync_player_iso(self):
        if self.player_win is not None and hasattr(self.player_win, "set_iso_mode"):
            if self.central_stack.currentIndex() == 1:
                self.player_win.set_iso_mode(True, self.iso_view.canvas)
            else:
                self.player_win.set_iso_mode(False)

    def _building_interior_items(self, b: BuildingItem, floor_filter: str = None):
        """Find interior furniture, doors, windows, hazards, and pins belonging to building `b` on its floor."""
        target_floor = floor_filter if floor_filter is not None else (getattr(b, "floor", "1F") or "1F")
        pad = 16.0
        qrect = b.sceneBoundingRect().adjusted(-pad, -pad, pad, pad)
        out = []
        for cand in self.scene.items(qrect):
            if cand is b or not isinstance(cand, (PropItem, DoorWallItem, HazardItem, PinItem)):
                continue
            if (getattr(cand, "floor", "1F") or "1F") != target_floor:
                continue
            # Test in building's local unrotated coordinates with a small perimeter margin so exterior doors/windows move too
            center_lp = b.mapFromScene(cand.sceneBoundingRect().center())
            if -pad <= center_lp.x() <= b.w + pad and -pad <= center_lp.y() <= b.h + pad:
                out.append(cand)
        return out

    def move_items_to_floor(self, items, flr: str):
        if flr not in FLOOR_ORDER:
            return
        targets = []
        seen = set()
        carried_interiors = 0
        for it in items:
            if it is None or id(it) in seen or not hasattr(it, "floor"):
                continue
            seen.add(id(it))
            targets.append(it)
            if isinstance(it, BuildingItem):
                old_flr = getattr(it, "floor", "1F") or "1F"
                for child in self._building_interior_items(it, floor_filter=old_flr):
                    if id(child) not in seen:
                        seen.add(id(child))
                        targets.append(child)
                        carried_interiors += 1
        moved = 0
        for it in targets:
            it.floor = flr
            moved += 1
        self.apply_floor_visibility()
        if hasattr(self.view, "_on_scene_mutated_invalidate"):
            self.view._on_scene_mutated_invalidate()
        self.schedule_vision()
        if hasattr(self, "pin_journal_dock"):
            self.pin_journal_dock.refresh_pins()
        if carried_interiors > 0:
            self.statusBar().showMessage(
                f"Moved {moved} item(s) (including {carried_interiors} interior item(s)) to floor {flr}."
            )
        else:
            self.statusBar().showMessage(f"Moved {moved} item(s) to floor {flr}.")

    def duplicate_building_to_floor(self, b: BuildingItem, flr: str, generate_interior: bool = False):
        """Clone a building's exact footprint onto another floor (e.g. 2F / B1 / Roof) without disturbing 1F."""
        if flr not in FLOOR_ORDER:
            return None
        nb = BuildingItem(
            b.kind,
            b.w,
            b.h,
            label=b.label,
            interior_done=False,
            zone=b.zone,
            angle=b.angle,
        )
        nb.setPos(b.pos())
        nb.floor = flr
        self.undo.push(AddCommand(self.scene, [nb]))
        if Floors.active != flr:
            self.set_active_floor(flr)
        else:
            self.apply_floor_visibility()
        self.scene.clearSelection()
        nb.setSelected(True)
        if generate_interior:
            self.populate_building_interior(nb, force=True, undoable=True)
        self.schedule_vision()
        self.statusBar().showMessage(f"Created {flr} story for {nb.label or nb.kind}.")
        return nb

    def apply_floor_visibility(self):
        active = Floors.active
        ghost_ok = Floors.show_ghost and (active != "1F")
        ghost_types = (BuildingItem, RoadItem, TerrainItem, DoorWallItem, FenceItem)
        for it in self.scene.items():
            if not hasattr(it, "floor"):
                continue
            flr = getattr(it, "floor", "1F") or "1F"
            if flr == active:
                it.setVisible(True)
                it.setOpacity(1.0)
                it.setAcceptedMouseButtons(Qt.AllButtons)
                if not isinstance(it, (UnderlayItem, TerrainItem)):
                    it.setFlag(QGraphicsItem.ItemIsSelectable, True)
                    it.setFlag(QGraphicsItem.ItemIsMovable, True)
            elif ghost_ok and flr == "1F" and isinstance(it, ghost_types):
                it.setVisible(True)
                it.setOpacity(0.24)
                it.setSelected(False)
                it.setFlag(QGraphicsItem.ItemIsSelectable, False)
                it.setFlag(QGraphicsItem.ItemIsMovable, False)
                it.setAcceptedMouseButtons(Qt.NoButton)
            else:
                it.setVisible(False)
                it.setSelected(False)
        self.refresh_views()

    def create_pin_at(self, pt):
        dlg = PinDialog(self, {"floor": Floors.active})
        if dlg.exec() != QDialog.Accepted:
            return None
        pr = dlg.result_props()
        pin = PinItem(
            title=pr["title"],
            notes=pr["notes"],
            category=pr["category"],
            color=pr["color"],
            visible_to_players=pr["visible_to_players"],
            floor=pr["floor"],
        )
        pin.setPos(pt)
        self.undo.push(AddCommand(self.scene, [pin], f"Drop pin {pin.title}"))
        self.apply_floor_visibility()
        if hasattr(self, "pin_journal_dock"):
            self.pin_journal_dock.refresh_pins(select_pin=pin)
        self.statusBar().showMessage(f"Dropped Map Pin: {pin.title}")
        return pin

    def edit_pin(self, pin: PinItem):
        dlg = PinDialog(self, pin.props())
        if dlg.exec() != QDialog.Accepted:
            return
        pin.set_props(dlg.result_props())
        self.apply_floor_visibility()
        if hasattr(self, "pin_journal_dock"):
            self.pin_journal_dock.refresh_pins(select_pin=pin)
        self.refresh_views()
        self.statusBar().showMessage(f"Updated Map Pin: {pin.title}")

    def toggle_pin_visibility(self, pin: PinItem):
        pin.visible_to_players = not pin.visible_to_players
        pin.update()
        if hasattr(self, "pin_journal_dock"):
            self.pin_journal_dock.refresh_pins(select_pin=pin)
        self.refresh_views()
        state = "visible to Players" if pin.visible_to_players else "DM-only"
        self.statusBar().showMessage(f"Pin \"{pin.title}\" is now {state}.")

    def delete_items(self, items):
        if not items:
            return
        self.undo.push(RemoveCommand(self.scene, list(items), "Delete"))
        if hasattr(self, "pin_journal_dock"):
            self.pin_journal_dock.refresh_pins()

    def fortify_structure(self, item, hp_max: int):
        if not hasattr(item, "set_fortification"):
            return
        item.set_fortification(hp_max)
        self.refresh_views()
        if hp_max > 0:
            self.statusBar().showMessage(f"Fortified structure to {hp_max}/{hp_max} HP.")
        else:
            self.statusBar().showMessage("Cleared Structural HP tag.")

    def damage_structure(self, item, dmg: int):
        if not hasattr(item, "apply_damage"):
            return
        breached = item.apply_damage(dmg)
        if breached:
            self.schedule_vision()
            msg = f"Structure BREACHED! (-{dmg} HP -> 0/{item.hp_max} HP)"
            self.statusBar().showMessage(msg)
            if hasattr(self, "_broadcast_roll_entry"):
                self._broadcast_roll_entry(f"<b style='color:#ef4444;'>BREACHED!</b> Structure took {dmg} damage (0/{item.hp_max} HP).", msg)
        else:
            self.statusBar().showMessage(f"Structure took {dmg} damage ({item.hp_cur}/{item.hp_max} HP).")
        self.refresh_views()

    def repair_structure(self, item):
        if not hasattr(item, "repair"):
            return
        item.repair()
        self.refresh_views()
        self.statusBar().showMessage(f"Repaired structure to {item.hp_cur}/{item.hp_max} HP.")

    def refresh_prefab_list(self, select_name: str = None):
        self._prefabs = self.prefab_library.list_prefabs()
        if not hasattr(self, "prefab_list"):
            return
        self.prefab_list.blockSignals(True)
        self.prefab_list.clear()
        sel_idx = 0
        for i, pf in enumerate(self._prefabs):
            lbl = f"{pf.get('name', 'Prefab')}  [{pf.get('category', 'Custom')}]"
            self.prefab_list.addItem(lbl)
            if select_name and pf.get("name") == select_name:
                sel_idx = i
        self.prefab_list.blockSignals(False)
        if self._prefabs:
            self.prefab_list.setCurrentRow(sel_idx)
            self._on_prefab_selected(sel_idx)
        else:
            self._on_prefab_selected(-1)

    def _on_prefab_selected(self, row: int):
        if 0 <= row < len(self._prefabs):
            pf = self._prefabs[row]
            self.view.active_prefab = pf
            if hasattr(self, "prefab_desc"):
                desc = pf.get("description") or f"{len(pf.get('items', []))} items"
                self.prefab_desc.setText(f"<b>{pf.get('name')}</b>: {desc}")
        else:
            self.view.active_prefab = None
            if hasattr(self, "prefab_desc"):
                self.prefab_desc.setText("No prefabs saved yet. Select items and click 'Save Selected as Prefab...'.")
        self.view.viewport().update()

    def save_selection_as_prefab(self):
        sel = [it for it in self.scene.selectedItems() if hasattr(it, "to_dict")]
        if not sel:
            QMessageBox.information(self, "Save Prefab", "Select one or more map items first (buildings, doors, props, walls, fences, hazards).")
            return
        name, ok = QInputDialog.getText(self, "Save Selection as Prefab", "Prefab name:")
        if not ok or not name.strip():
            return
        cat, ok2 = QInputDialog.getItem(self, "Prefab Category", "Category:", ["Buildings", "Rooms", "Encounters", "Safehouses", "Custom"], 0, True)
        if not ok2:
            cat = "Custom"
        pf = extract_prefab_from_items(sel, name.strip(), category=cat.strip() or "Custom")
        if pf:
            saved = self.prefab_library.save_prefab(pf)
            self.refresh_prefab_list(select_name=saved["name"])
            self.statusBar().showMessage(f"Saved prefab \"{saved['name']}\" ({len(saved['items'])} items) to prefabs/.")

    def delete_selected_prefab(self):
        pf = self.view.active_prefab
        if not pf:
            return
        if QMessageBox.question(self, "Delete Prefab", f"Delete prefab \"{pf.get('name')}\" from prefabs/?") == QMessageBox.Yes:
            self.prefab_library.delete_prefab(pf)
            self.refresh_prefab_list()

    def stamp_active_prefab_at(self, pt):
        pf = self.view.active_prefab
        if not pf:
            self.statusBar().showMessage("Pick a prefab in the Tool Options panel first.")
            return []
        items = instantiate_prefab_items(pf, pt.x(), pt.y(), rot_deg=self.view.prefab_rot, floor=Floors.active)
        if not items:
            return []
        self.undo.push(AddCommand(self.scene, items, f"Stamp {pf.get('name', 'Prefab')}"))
        self.apply_floor_visibility()
        if hasattr(self.view, "_on_scene_mutated_invalidate"):
            self.view._on_scene_mutated_invalidate()
        self.schedule_vision()
        if hasattr(self, "pin_journal_dock"):
            self.pin_journal_dock.refresh_pins()
        self.statusBar().showMessage(f"Stamped \"{pf.get('name')}\" ({len(items)} items) on {Floors.active}.")
        return items

    # ---- character library, creator & roster spawning

    def open_character_roster(self):
        dlg = CharacterRosterDialog(self, parent=self)
        dlg.exec()

    def open_character_creator(self, created_by: str = "dm", default_ruleset: str = None, parent=None):
        dlg = CharacterCreatorDialog(self, created_by=created_by, default_ruleset=default_ruleset, parent=parent or self)
        if dlg.exec() != QDialog.Accepted or not dlg.result_record:
            return None
        rec = dlg.result_record
        if created_by == "dm":
            rec["approved"] = True
            saved = self.character_library.save_character(rec)
            self.statusBar().showMessage(f"Saved character \"{saved['name']}\" ({saved['ruleset']}) to characters/ library.")
            if dlg.spawn_after:
                self.spawn_character_record(saved)
            return saved
        else:
            rec["approved"] = False
            saved = self.character_library.save_character(rec)
            self.statusBar().showMessage(
                f"Player submitted \"{saved['name']}\" ({saved['ruleset']}) — awaiting DM approval."
            )
            return self._prompt_dm_character_approval(saved)

    def _prompt_dm_character_approval(self, rec: dict):
        summary = self.character_library.summary_line(rec)
        box = QMessageBox(self)
        box.setWindowTitle("Player Character Submission — DM Approval")
        box.setTextFormat(Qt.RichText)
        box.setText(
            f"<b>A player submitted a new character for approval:</b><br><br>"
            f"<b>Name:</b> {rec.get('name', 'Unnamed')}<br>"
            f"<b>System:</b> {rec.get('ruleset', '')}<br>"
            f"<b>Summary:</b> {summary}<br><br>"
            f"How would you like to handle this character?"
        )
        b_spawn = box.addButton("Approve, Save && Spawn on Map", QMessageBox.AcceptRole)
        b_save = box.addButton("Approve && Save to Roster", QMessageBox.YesRole)
        b_pend = box.addButton("Keep Pending in Roster", QMessageBox.RejectRole)
        box.setDefaultButton(b_spawn)
        box.exec()
        clicked = box.clickedButton()
        if clicked == b_spawn:
            approved = self.character_library.approve_character(rec["id"]) or rec
            self.spawn_character_record(approved)
            return approved
        if clicked == b_save:
            approved = self.character_library.approve_character(rec["id"]) or rec
            self.statusBar().showMessage(f"Approved & saved \"{approved['name']}\" to DM Roster.")
            return approved
        return rec

    def spawn_character_record(self, rec: dict):
        if not rec:
            return None
        c = self.view.mapToScene(self.view.viewport().rect().center())
        snap = self.view.snap and Snap.grid_type != "none"
        pitch = max(CELL, Snap.step) if snap else CELL * 1.1
        if snap and Snap.grid_type == "square":
            ox = math.floor(c.x() / Snap.step) * Snap.step
            oy = math.floor(c.y() / Snap.step) * Snap.step
        elif snap:
            snapped = snap_point_to_grid(c)
            ox, oy = snapped.x() - CELL / 2, snapped.y() - CELL / 2
        else:
            ox, oy = c.x() - CELL / 2, c.y() - CELL / 2

        occupied = {(round(t.pos().x()), round(t.pos().y())) for t in self.scene.items() if isinstance(t, TokenItem)}
        px, py = ox, oy
        for dx, dy in spiral_offsets(40):
            tx, ty = ox + dx * pitch, oy + dy * pitch
            if (round(tx), round(ty)) not in occupied:
                px, py = tx, ty
                break

        name = rec.get("name", "Character")
        initials = rec.get("initials") or auto_initials(name)
        color = rec.get("color") or "#3b82f6"
        layout = rec.get("layout") or (rec.get("sheet") or {}).get("_layout") or "generic"
        ruleset = rec.get("ruleset") or self.ruleset_manager.active_ruleset_name or "Contagion"
        sheet_copy = copy.deepcopy(rec.get("sheet") or {})
        sheet_copy["_layout"] = layout
        profile = {
            "char_id": rec.get("id", ""),
            "name": name,
            "ruleset": ruleset,
            "sheets": {layout: sheet_copy},
        }
        tok = TokenItem(
            name=name,
            initials=initials,
            color=color,
            size=1,
            player=True,
            image_path=rec.get("image_path", ""),
            ruleset=ruleset,
            category="Player",
            profile_name=name,
            profile=profile,
        )
        tok.floor = Floors.active
        tok.setPos(px, py)
        self.undo.push(AddCommand(self.scene, [tok], f"Spawn {name}"))
        self.refresh_token_list()
        if hasattr(self, "on_scene_changed"):
            self.on_scene_changed()
        self.schedule_vision()
        if self.player_win is not None:
            self.player_win.refresh_players()
            if tok in self.player_win._player_tokens:
                idx = self.player_win._player_tokens.index(tok)
                self.player_win.player_combo.setCurrentIndex(idx)
        bridge = getattr(self, "_multiclient_bridge", None)
        if bridge is not None and bridge.is_running:
            bridge.push_state_if_changed(force=True)
        self.statusBar().showMessage(f"Spawned \"{name}\" ({ruleset}) on map.")
        return tok

    def save_token_to_roster(self, tok: TokenItem):
        if tok is None:
            return None
        rm = self.ruleset_manager
        rname = rm.active_ruleset_name or tok.ruleset or "Contagion"
        rprof = rm.get_active_profile() or {}
        if not isinstance(tok.profile, dict):
            tok.profile = {}
        sheet = ensure_sheet_data(tok.profile, tok.name, rname, rprof)
        layout = sheet.get("_layout") or resolve_layout_key(rname, rprof)
        cid = tok.profile.get("char_id")
        existing = self.character_library.load_character(cid) if cid else None
        rec = copy.deepcopy(existing) if existing else {}
        rec.update({
            "name": str(sheet.get("concept") or tok.name or "Unnamed").strip() or "Unnamed",
            "initials": tok.initials or auto_initials(tok.name),
            "color": tok.color.name() if isinstance(tok.color, QColor) else str(tok.color),
            "image_path": tok.image_path or "",
            "ruleset": rname,
            "layout": layout,
            "approved": True,
            "created_by": rec.get("created_by", "dm"),
            "sheet": copy.deepcopy(sheet),
        })
        saved = self.character_library.save_character(rec)
        tok.profile["char_id"] = saved["id"]
        tok.name = saved["name"]
        tok.update()
        self.refresh_token_list()
        self.statusBar().showMessage(f"Saved \"{saved['name']}\" ({saved['ruleset']}) to characters/ library.")
        return saved

    # ---- token list and zooming to tokens

    def zoom_to_selected(self):
        toks = [it for it in self.scene.selectedItems() if isinstance(it, TokenItem)]
        if toks:
            self.view.focus_items(toks)
        else:
            self.statusBar().showMessage("Select a token first, or double-click one in the Tokens tab.")

    def zoom_to_party(self):
        toks = [it for it in self.scene.items() if isinstance(it, TokenItem) and it.player]
        if toks:
            self.view.focus_items(toks)
        else:
            self.statusBar().showMessage("No player tokens on the map yet.")

    def show_selected_to_players(self):
        toks = [it for it in self.scene.selectedItems() if isinstance(it, TokenItem)]
        if not toks:
            self.statusBar().showMessage("Select a token first.")
            return
        self.center_player_on_tokens(toks)

    def edit_selected(self):
        sel = [it for it in self.scene.selectedItems() if isinstance(it, (TokenItem, BuildingItem))]
        if not sel:
            self.statusBar().showMessage("Select a token or building to edit.")
            return
        it = sel[0]
        (self.edit_token if isinstance(it, TokenItem) else self.edit_building)(it)

    def edit_building(self, b):
        dlg = BuildingDialog(self, b.props())
        if dlg.exec() == QDialog.Accepted:
            new = dlg.result_props()
            if new != b.props():
                self.undo.push(EditTokenCommand(b, b.props(), new))

    def edit_token(self, tok):
        dlg = TokenDialog(self, tok.props())
        if dlg.exec() == QDialog.Accepted:
            new = dlg.result_props()
            if new != tok.props():
                self.undo.push(EditTokenCommand(tok, tok.props(), new))
                self.update_token_perk_preview(tok)

    def apply_active_ruleset_mechanics(self, apply_vision: bool = True, reset_clock: bool = False):
        """Auto-apply grid, units, diagonals, vision radii, campaign clock, status rings, and GM tables from ruleset JSON."""
        rprof = self.ruleset_manager.get_active_profile() or {}
        rname = self.ruleset_manager.active_ruleset_name or rprof.get("system_name", "Universal")
        if hasattr(self, "ruleset_pill_btn"):
            short_rn = rname.split("(")[0].strip() if "(" in rname else rname
            self.ruleset_pill_btn.setText(f"● {short_rn[:22]}")
            self.ruleset_pill_btn.setToolTip(f"Active Ruleset: {rname} — click to switch")
        mech = rprof.get("mechanics") or {}

        # 1. Grid shape, measurement unit, and diagonal rule
        gtype = mech.get("grid_type")
        if gtype in ("square", "hex_pointy", "hex_flat", "none"):
            self.set_grid_type(gtype)
            for k, act in getattr(self, "_grid_actions", {}).items():
                act.blockSignals(True)
                act.setChecked(k == gtype)
                act.blockSignals(False)

        drule = mech.get("diagonal_rule")
        if drule in ("5e", "pf", "euclidean"):
            Snap.diag_rule = drule
            for k, act in getattr(self, "_diag_actions", {}).items():
                act.blockSignals(True)
                act.setChecked(k == drule)
                act.blockSignals(False)

        unit = str(mech.get("movement_unit", "feet")).lower()
        Snap.unit = "inches" if "inch" in unit else "feet"

        # 2. Default Day/Night Vision Radii (when explicitly switching rulesets)
        if apply_vision:
            day_ft = mech.get("day_vision_ft")
            night_ft = mech.get("night_vision_ft")
            if isinstance(day_ft, (int, float)) and day_ft > 0:
                Vision.day_ft = int(day_ft)
                if hasattr(self, "day_spin"):
                    self.day_spin.blockSignals(True)
                    self.day_spin.setValue(int(day_ft))
                    self.day_spin.blockSignals(False)
            if isinstance(night_ft, (int, float)) and night_ft > 0:
                Vision.night_ft = int(night_ft)
                if hasattr(self, "night_spin"):
                    self.night_spin.blockSignals(True)
                    self.night_spin.setValue(int(night_ft))
                    self.night_spin.blockSignals(False)
            self.schedule_vision()
            if hasattr(self, "update_range_label"):
                self.update_range_label()

        # 3. Data-driven Status Rings
        apply_status_rings(rprof.get("status_rings"))

        # 4. Data-driven Campaign / Turn Clock
        if hasattr(self, "campaign_clock"):
            self.campaign_clock.load_from_ruleset(rprof, reset_index=reset_clock)
            if hasattr(self, "clock_display"):
                self.refresh_campaign_clock_ui(sync_night=False)

        # 5. Refresh GM Dock tables, Combat & Token Presets, and Player Screen
        self.sync_token_presets_from_ruleset(force=False)
        if hasattr(self, "contagion_gm_dock"):
            self.contagion_gm_dock.sync_ruleset()
        if hasattr(self, "combat_dock"):
            self.combat_dock._refresh_list()
        if self.player_win is not None:
            if hasattr(self.player_win, "sync_ruleset"):
                self.player_win.sync_ruleset()
            if hasattr(self.player_win, "sync_clock"):
                self.player_win.sync_clock()
        self.refresh_views()
        self.statusBar().showMessage(
            f"Ruleset active: {rname} ({Snap.grid_type} · {Snap.unit} · {Snap.diag_rule})"
        )

    def open_ruleset_settings(self):
        dlg = RulesetSettingsDialog(self.ruleset_manager, self)
        if dlg.exec() == QDialog.Accepted:
            selected_sys = dlg.system_combo.currentText()
            self.ruleset_manager.set_active_ruleset(selected_sys)
            self.apply_active_ruleset_mechanics(apply_vision=True, reset_clock=True)
            sel_toks = [it for it in self.scene.selectedItems() if isinstance(it, TokenItem)]
            if sel_toks:
                self.update_token_perk_preview(sel_toks[0])

    def show_ruleset_reference(self):
        from PySide6.QtWidgets import QVBoxLayout, QTextEdit, QDialogButtonBox
        from ui_docks.player_window import format_ruleset_reference_html
        rname = self.ruleset_manager.active_ruleset_name or "Active Ruleset"
        rprof = self.ruleset_manager.get_active_profile() or {}
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Quick Reference — {rname}")
        dlg.resize(520, 620)
        lay = QVBoxLayout(dlg)
        view = QTextEdit()
        view.setReadOnly(True)
        view.setHtml(format_ruleset_reference_html(rprof, rname))
        lay.addWidget(view, 1)
        btns = QDialogButtonBox(QDialogButtonBox.Close)
        btns.rejected.connect(dlg.reject)
        lay.addWidget(btns)
        dlg.exec()

    # --- files
    def update_title(self, *_):
        name = Path(self.path).name if self.path else "Untitled"
        self.setWindowTitle(f"{name}{'' if self.undo.isClean() else ' *'} - InfinityGrid Tabletop")

    def confirm_discard(self):
        if self.undo.isClean():
            return True
        r = QMessageBox.question(self, "Unsaved changes", "Save changes to this map first?",
                                 QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if r == QMessageBox.Save:
            return self.save_file()
        return r == QMessageBox.Discard

    def open_multiclient_host(self):
        try:
            from multiclient import open_host_dialog
            open_host_dialog(self)
        except Exception as ex:
            QMessageBox.warning(self, "Multi-Client Unavailable", f"Could not load multiclient module:\n{ex}")

    def closeEvent(self, e):
        if not self.confirm_discard():
            e.ignore()
            return
        if getattr(self, "_multiclient_bridge", None) is not None:
            try:
                from multiclient import shutdown_host
                shutdown_host(self)
            except Exception:
                pass
        if self.player_win is not None:
            self.player_win.close()
        if hasattr(self, "contagion_gm_dock"):
            self.contagion_gm_dock.close_output_window()
        e.accept()

    def reset_scene(self):
        self.undo.clear()
        self.view._press_pos = {}
        self.scene.clear()
        self.frame = None
        reset_explored()
        Elevation.clear_overrides()
        Chalk.strokes.clear()
        Ruler.active = False
        Template.active = False
        Atlas.current = None
        self.player_notes = ""
        self.gm_notes = ""
        if hasattr(self, "contagion_gm_dock"):
            self.contagion_gm_dock.set_gm_notes("", source="external")
        if hasattr(self, "campaign_clock"):
            self.campaign_clock.day = 1
            self.campaign_clock.block_index = 4
            if hasattr(self, "clock_display"):
                self.refresh_campaign_clock_ui(sync_night=False)
        if self.player_win is not None:
            self.player_win.refresh_players()
            self.player_win.sync_notes()
        if hasattr(self, "pin_journal_dock"):
            self.pin_journal_dock.refresh_pins()
        if hasattr(self, "combat_dock"):
            self.combat_dock.reset_combat()
        if Floors.active != "1F":
            self.set_active_floor("1F")

    def new_file(self):
        if self.confirm_discard():
            self.reset_scene()
            self.path = None
            self.undo.setClean()
            self.update_title()

    def open_file(self):
        if not self.confirm_discard():
            return
        path, _ = QFileDialog.getOpenFileName(self, "Open map", str(MAPS_DIR), "Battle maps (*.json)")
        if path:
            self.load_from(path)

    def load_from(self, path):
        try:
            with open(path) as f:
                data = json.load(f)
            prev, Snap.on = Snap.on, False
            try:
                items = [item_from_dict(d) for d in data["items"]]
            finally:
                Snap.on = prev
        except Exception as ex:
            QMessageBox.warning(self, "Could not open", str(ex))
            return
        self.reset_scene()
        for it in items:
            self.scene.addItem(it)
        self.dark_action.setChecked(data.get("dark", True))
        self.set_grid_type(data.get("grid_type", "square"))
        Snap.diag_rule = data.get("diag_rule", "5e")
        self.view.resetTransform()
        z = data.get("zoom", 1.0)
        self.view.scale(z, z)
        self.view.centerOn(*data.get("center", [0, 0]))
        self.view.refresh_level()
        self.apply_vision_settings(data)
        if "active_ruleset" in data and data["active_ruleset"]:
            self.ruleset_manager.set_active_ruleset(data["active_ruleset"])
            self.apply_active_ruleset_mechanics(apply_vision=False, reset_clock=False)
        self.player_notes = str(data.get("player_notes", "") or "")
        self.gm_notes = str(data.get("gm_notes", "") or "")
        if hasattr(self, "contagion_gm_dock"):
            self.contagion_gm_dock.set_gm_notes(self.gm_notes, source="external")
        if "campaign_clock" in data and hasattr(self, "campaign_clock"):
            self.campaign_clock.from_dict(data["campaign_clock"])
            if hasattr(self, "clock_auto_night_chk"):
                self.clock_auto_night_chk.blockSignals(True)
                self.clock_auto_night_chk.setChecked(self.campaign_clock.auto_night)
                self.clock_auto_night_chk.blockSignals(False)
            self.refresh_campaign_clock_ui(sync_night=False)
        if self.player_win is not None:
            self.player_win.sync_ruleset()
            self.player_win.refresh_players()
            self.player_win.sync_notes()
        self.set_floor_ghost(data.get("floor_ghost", True))
        self.set_active_floor(data.get("active_floor", "1F"))
        Elevation.load_overrides(data.get("elevation_overrides", []))
        self.clear_world_caches()
        if hasattr(self, "pin_journal_dock"):
            self.pin_journal_dock.refresh_pins()
        self.path = path
        self.undo.setClean()
        self.update_title()

    def save_file(self):
        return self.save_to(self.path) if self.path else self.save_as()

    def save_as(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save map", str(MAPS_DIR / "map.json"), "Battle maps (*.json)")
        if not path:
            return False
        if not path.endswith(".json"):
            path += ".json"
        return self.save_to(path)

    def save_to(self, path):
        c = self.view.mapToScene(self.view.viewport().rect().center())
        data = {"app": "infinity-grid-tabletop", "version": 2, "dark": self.view.dark,
                "grid_type": Snap.grid_type, "diag_rule": Snap.diag_rule,
                "center": [c.x(), c.y()], "zoom": self.view.transform().m11(),
                "items": [it.to_dict() for it in self.scene.items(Qt.AscendingOrder)
                          if hasattr(it, "to_dict")],
                "night": Vision.night, "day_ft": Vision.day_ft, "night_ft": Vision.night_ft,
                "fog_on": Vision.fog_on, "remember": Vision.remember, "fog_alpha": Vision.fog_alpha,
                "min_token_px": [Tokens.min_dm, Tokens.min_tv],
                "explored": [[round(v, 1) for pt in poly for v in pt] for poly in Vision.explored_polys],
                "player_frame": ([self.frame.pos().x(), self.frame.pos().y(), self.frame.rect().width(),
                                  self.frame.rect().height()] if self.frame is not None else None),
                "campaign_clock": self.campaign_clock.to_dict(),
                "active_ruleset": self.ruleset_manager.active_ruleset_name,
                "active_floor": Floors.active,
                "floor_ghost": Floors.show_ghost,
                "elevation_overrides": Elevation.serialize_overrides(),
                "player_notes": self.player_notes,
                "gm_notes": self.gm_notes,
                "world": Atlas.current.to_dict() if Atlas.current is not None else None}
        try:
            with open(path, "w") as f:
                json.dump(data, f)
        except OSError as ex:
            QMessageBox.warning(self, "Could not save", str(ex))
            return False
        self.path = path
        self.undo.setClean()
        self.update_title()
        return True

    def export_png(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export PNG", "map.png", "PNG image (*.png)")
        if path:
            self.scene.clearSelection()
            self.view.viewport().grab().save(path)




def main():
    from core.config import build_app_stylesheet
    from core.paths import BUNDLE_ROOT, bundle_path
    from core.theme import ACTIVE_THEME
    MAPS_DIR.mkdir(parents=True, exist_ok=True)
    ensure_assets()
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(build_app_stylesheet(ACTIVE_THEME))
    app.setApplicationName("InfinityGrid Tabletop")
    for ico in (bundle_path("windows", "infinitygrid.ico"), BUNDLE_ROOT.parent / "windows" / "infinitygrid.ico"):
        if ico.exists():
            app.setWindowIcon(QIcon(str(ico)))
            break
    w = MainWindow()
    w.apply_theme(ACTIVE_THEME, persist=False)
    w.show()
    w.view.centerOn(0, 0)
    if len(sys.argv) > 1:
        w.load_from(sys.argv[1])
    sys.exit(app.exec())


if __name__ == "__main__":
    main()

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QFrame, QGridLayout, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QMainWindow, QPushButton, QSpinBox, QStackedWidget,
    QTabWidget, QTextEdit, QVBoxLayout, QWidget,
)
from core.clock_dice import CONTAGION_WEAPON_CLASSES
from map_canvas.canvas_items import TokenItem
from map_canvas.views import PlayerView
from map_canvas.iso_view import IsoEncounterWidget
from ui_docks.player_sheet import CharacterSheetWidget


HUD_STYLE = """
QFrame#PlayerHud {
    background: rgba(13, 19, 32, 232);
    border: 1px solid rgba(100, 116, 139, 115);
    border-radius: 12px;
}
QFrame#PlayerHud QPushButton {
    background: rgba(26, 36, 56, 220);
    color: #e2e8f0;
    border: 1px solid #2e3d59;
    border-radius: 7px;
    padding: 5px 9px;
    font-size: 11px;
    font-weight: 700;
}
QFrame#PlayerHud QPushButton:hover {
    background: #2b3a57;
    border-color: #60a5fa;
    color: #ffffff;
}
QFrame#PlayerHud QPushButton:checked {
    background: #2563eb;
    border-color: #93c5fd;
    color: #ffffff;
}
QFrame#PlayerHud QLabel {
    color: #e2e8f0;
    font-size: 11px;
}
"""

DRAWER_STYLE = """
QFrame#PlayerDrawer {
    background: #101624;
    border-left: 1px solid #243047;
}
QFrame#PlayerDrawer QGroupBox {
    background: #172032;
    border: 1px solid #25334d;
    border-radius: 9px;
    margin-top: 14px;
    padding: 12px 10px 10px 10px;
    font-weight: 700;
    color: #7dd3fc;
}
QFrame#PlayerDrawer QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    padding: 1px 6px;
    background: #101624;
}
"""

TOAST_STYLE = """
QFrame#RollToast {
    background: rgba(13, 19, 32, 240);
    border: 1.5px solid #38bdf8;
    border-radius: 10px;
}
"""


def format_ruleset_reference_html(rprof: dict, system_name: str = "") -> str:
    """Render a clean dark-themed HTML quick reference from any ruleset JSON."""
    rprof = rprof or {}
    title = rprof.get("system_name") or system_name or "Active Ruleset"
    lic = rprof.get("license", "")
    mech = rprof.get("mechanics", {})
    parts = [
        f"<h3 style='color:#93c5fd; margin:2px 0 4px 0;'>{title}</h3>",
    ]
    if lic:
        parts.append(f"<div style='color:#64748b; font-size:10px; margin-bottom:6px;'>License: {lic}</div>")
    if mech:
        unit = mech.get("movement_unit", "feet")
        diag = mech.get("diagonal_rule", "5e")
        eng = mech.get("dice_engine", "1d20")
        parts.append(
            f"<div style='background:#161d2d; padding:5px 7px; border-radius:4px; margin-bottom:8px; color:#cbd5e1;'>"
            f"<b>Units:</b> {unit} &nbsp;|&nbsp; <b>Diagonals:</b> {diag} &nbsp;|&nbsp; <b>Dice:</b> {eng}</div>"
        )

    qrules = rprof.get("quick_rules", [])
    if qrules:
        parts.append("<h4 style='color:#fbbf24; margin:8px 0 4px 0;'>Core Quick Rules</h4>")
        for r in qrules:
            parts.append(
                f"<p style='margin:3px 0 6px 0; color:#e2e8f0;'>"
                f"<b style='color:#f8fafc;'>{r.get('title', '')}:</b> {r.get('text', '')}</p>"
            )

    conds = rprof.get("conditions", [])
    if conds:
        parts.append("<h4 style='color:#f87171; margin:10px 0 4px 0;'>Key Conditions</h4>")
        for c in conds:
            parts.append(
                f"<p style='margin:2px 0 4px 0; color:#cbd5e1;'>"
                f"<b style='color:#fca5a5;'>{c.get('name', '')}:</b> {c.get('effect', '')}</p>"
            )

    refs = rprof.get("reference_items", [])
    if refs:
        parts.append("<h4 style='color:#4ade80; margin:10px 0 4px 0;'>Quick Table (Weapons / Rules / Spells)</h4>")
        for it in refs:
            parts.append(
                f"<p style='margin:2px 0 4px 0; color:#cbd5e1;'>"
                f"<b style='color:#86efac;'>{it.get('name', '')}:</b> {it.get('detail', '')}</p>"
            )

    if not qrules and not conds and not refs:
        parts.append("<p style='color:#94a3b8;'>No quick reference entries defined in this custom ruleset JSON yet.</p>")
    return "".join(parts)


class PlayerWindow(QMainWindow):
    """Optimized Player Screen with floating top HUD, roll toast, and collapsible slide-out tools drawer."""

    def __init__(self, scene, main):
        super().__init__()
        self.main = main
        self.setWindowTitle("InfinityGrid — Player Screen")
        self.resize(1280, 720)
        self._player_tokens = []
        self._active_token = None
        self._drawer_open = False

        # ---- Root horizontal container: Map View + Collapsible Right Drawer
        root = QWidget(self)
        rlay = QHBoxLayout(root)
        rlay.setContentsMargins(0, 0, 0, 0)
        rlay.setSpacing(0)

        self.view = PlayerView(scene, main)
        self.iso_view = IsoEncounterWidget(scene, main, is_player=True)
        self.view_stack = QStackedWidget(root)
        self.view_stack.addWidget(self.view)
        self.view_stack.addWidget(self.iso_view)
        rlay.addWidget(self.view_stack, 1)

        self.drawer = self._build_drawer()
        self.drawer.setVisible(False)
        rlay.addWidget(self.drawer)
        self.setCentralWidget(root)

        # ---- 3-Island Floating HUD overlaid on the map view stack (zero clipping at any size!)
        self.hud_left, self.hud_right, self.hud_bottom = self._build_floating_huds()
        self.hud = self.hud_right  # legacy alias
        for island in (self.hud_left, self.hud_right, self.hud_bottom):
            island.setParent(self.view_stack)
            island.show()

        # ---- Empty-Map Frosted CTA Card (auto-hides once any player token exists)
        self.empty_card = self._build_empty_card()
        self.empty_card.setParent(self.view_stack)
        self.empty_card.hide()

        # ---- Floating Roll Toast overlaid bottom-left of the map view stack
        self.toast = QFrame(self.view_stack)
        self.toast.setObjectName("RollToast")
        self.toast.setStyleSheet(TOAST_STYLE)
        tlay = QVBoxLayout(self.toast)
        tlay.setContentsMargins(12, 8, 12, 8)
        self.toast_label = QLabel()
        self.toast_label.setWordWrap(True)
        self.toast_label.setStyleSheet("color:#f8fafc; font-size:12px;")
        tlay.addWidget(self.toast_label)
        self.toast.hide()

        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.setInterval(4500)
        self._toast_timer.timeout.connect(self.toast.hide)

        # Initial sync from MainWindow state
        self.sync_clock()
        self.sync_floor()
        self.sync_turn(self.main.combat_dock.active_turn_summary() if hasattr(self.main, "combat_dock") else "")
        self.sync_ruleset()
        self.refresh_players()
        self.sync_roll_history()
        self.sync_notes()
        self.apply_theme()
        QTimer.singleShot(0, self._position_overlays)

    def apply_theme(self, theme: dict = None):
        from core.theme import (
            ACTIVE_THEME, DEFAULT_THEME, build_player_drawer_stylesheet,
            build_player_hud_stylesheet, contrast_text, mix_hex, rgba_str, sanitize_theme,
        )
        base = theme if theme is not None else (ACTIVE_THEME if ACTIVE_THEME.get("sync_players", True) else DEFAULT_THEME)
        t = sanitize_theme(base)
        hud_qss = build_player_hud_stylesheet(t)
        for island in (self.hud_left, self.hud_right, self.hud_bottom):
            island.setStyleSheet(hud_qss)
        self.drawer.setStyleSheet(build_player_drawer_stylesheet(t))
        acc_fg = contrast_text(t["accent"])
        acc_hi = mix_hex(t["accent"], "#ffffff", 0.30)
        acc_hov = mix_hex(t["accent"], "#000000", 0.14)
        self.btn_create_char.setStyleSheet(
            f"QPushButton {{ background:{t['accent']}; color:{acc_fg}; border:1px solid {acc_hi}; "
            f"border-radius:7px; padding:5px 10px; font-size:11px; font-weight:700; }}"
            f"QPushButton:hover {{ background:{acc_hov}; }}"
        )
        if hasattr(self, "empty_card"):
            self.empty_card.setStyleSheet(
                f"QFrame#PlayerEmptyCard {{"
                f"  background: {rgba_str(t['surface'], 232)};"
                f"  border: 1px solid {rgba_str(t['accent_secondary'], 115)};"
                f"  border-radius: 14px;"
                f"}}"
            )

    # ------------------------------------------------------------------ 3-Island Floating HUD
    def _build_floating_huds(self):
        # 1. Top-Left Island: Clock, Floor & Combat Turn Spotlight
        hud_left = QFrame()
        hud_left.setObjectName("PlayerHud")
        hud_left.setStyleSheet(HUD_STYLE)
        llay = QHBoxLayout(hud_left)
        llay.setContentsMargins(11, 6, 11, 6)
        llay.setSpacing(7)

        self.hud_clock = QLabel("☀ Day 1 · 08:00–10:00")
        self.hud_clock.setStyleSheet("font-weight:700; color:#fde047;")
        llay.addWidget(self.hud_clock)

        self.hud_floor = QLabel("Floor: 1F")
        self.hud_floor.setStyleSheet(
            "background:#172554; color:#93c5fd; border:1px solid #3b82f6; "
            "border-radius:5px; padding:2px 7px; font-weight:700; font-size:10px;"
        )
        self.hud_floor.setVisible(False)
        llay.addWidget(self.hud_floor)

        self.hud_turn = QLabel("")
        self.hud_turn.setStyleSheet(
            "background:#451a03; color:#fde68a; border:1px solid #f59e0b; "
            "border-radius:5px; padding:2px 8px; font-weight:700; font-size:10px;"
        )
        self.hud_turn.setVisible(False)
        llay.addWidget(self.hud_turn)

        # 2. Top-Right Island: Camera Sync, Create Character & Sheet Drawer Toggle
        hud_right = QFrame()
        hud_right.setObjectName("PlayerHud")
        hud_right.setStyleSheet(HUD_STYLE)
        rlay = QHBoxLayout(hud_right)
        rlay.setContentsMargins(9, 5, 9, 5)
        rlay.setSpacing(6)

        self.btn_go_gm = QPushButton("Go to GM")
        self.btn_go_gm.setToolTip("Quickly pan & zoom to the GM's current screen location (G)")
        self.btn_go_gm.setCursor(Qt.PointingHandCursor)
        self.btn_go_gm.clicked.connect(self._jump_to_gm_view)
        rlay.addWidget(self.btn_go_gm)

        self.btn_follow_gm = QPushButton("Follow GM")
        self.btn_follow_gm.setCheckable(True)
        self.btn_follow_gm.setChecked(bool(getattr(self.main, "mirror", True)))
        self.btn_follow_gm.setToolTip("Lock player camera to mirror the GM's pan and zoom in real time (F)")
        self.btn_follow_gm.setCursor(Qt.PointingHandCursor)
        self.btn_follow_gm.toggled.connect(self._toggle_follow_gm)
        rlay.addWidget(self.btn_follow_gm)

        rlay.addWidget(self._vsep())

        self.btn_create_char = QPushButton("+ Character")
        self.btn_create_char.setToolTip("Create a new character and submit to the GM")
        self.btn_create_char.setCursor(Qt.PointingHandCursor)
        self.btn_create_char.setStyleSheet(
            "QPushButton { background:#2563eb; color:#ffffff; border:1px solid #60a5fa; "
            "border-radius:7px; padding:5px 10px; font-size:11px; font-weight:700; }"
            "QPushButton:hover { background:#1d4ed8; }"
        )
        self.btn_create_char.clicked.connect(lambda: self.main.open_character_creator(created_by="player", parent=self))
        rlay.addWidget(self.btn_create_char)

        self.btn_drawer = QPushButton("Sheet ◀")
        self.btn_drawer.setCheckable(True)
        self.btn_drawer.setToolTip("Toggle Player Character Sheet & Dice Drawer (Tab)")
        self.btn_drawer.setCursor(Qt.PointingHandCursor)
        self.btn_drawer.clicked.connect(lambda checked: self.set_drawer_open(checked))
        rlay.addWidget(self.btn_drawer)

        # 3. Bottom-Center Hotbar: Map Tools + Quick Dice
        hud_bottom = QFrame()
        hud_bottom.setObjectName("PlayerHud")
        hud_bottom.setStyleSheet(HUD_STYLE)
        blay = QHBoxLayout(hud_bottom)
        blay.setContentsMargins(10, 6, 10, 6)
        blay.setSpacing(5)

        self.tool_group = QButtonGroup(self)
        self.tool_group.setExclusive(True)
        self.tool_btns = {}
        for key, label, tip in (
            ("pan", "Pan", "Drag to pan map (Shift+Click or Hold to Ping)"),
            ("ruler", "Ruler", "Drag to measure distance on the map (M)"),
            ("ping", "Ping", "Click anywhere to drop a synced Map Ping (P)"),
        ):
            b = QPushButton(label)
            b.setCheckable(True)
            b.setChecked(key == "pan")
            b.setToolTip(tip)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=key: self.set_map_tool(k))
            self.tool_group.addButton(b)
            blay.addWidget(b)
            self.tool_btns[key] = b

        b_party = QPushButton("Party")
        b_party.setToolTip("Center view on party tokens")
        b_party.setCursor(Qt.PointingHandCursor)
        b_party.clicked.connect(self._center_on_party_local)
        blay.addWidget(b_party)

        blay.addWidget(self._vsep())

        for die in ("d20", "d12", "d10", "d8", "d6", "d4"):
            bd = QPushButton(die)
            bd.setToolTip(f"Quick roll 1{die}")
            bd.setCursor(Qt.PointingHandCursor)
            bd.setStyleSheet("padding: 5px 8px; min-width: 30px;")
            bd.clicked.connect(lambda _=False, d=die: self._roll_from_player(f"1{d}"))
            blay.addWidget(bd)

        return hud_left, hud_right, hud_bottom

    def _build_empty_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("PlayerEmptyCard")
        card.setStyleSheet(
            "QFrame#PlayerEmptyCard {"
            "  background: rgba(15, 22, 36, 228);"
            "  border: 1px solid rgba(56, 189, 248, 85);"
            "  border-radius: 14px;"
            "}"
        )
        lay = QVBoxLayout(card)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(8)
        t = QLabel("Ready to Join the Adventure")
        t.setAlignment(Qt.AlignCenter)
        t.setStyleSheet("color:#f8fafc; font-size:15px; font-weight:800; background:transparent;")
        lay.addWidget(t)
        s = QLabel("No player tokens are on the map yet.\nCreate your character now or wait for the GM to place the party.")
        s.setAlignment(Qt.AlignCenter)
        s.setWordWrap(True)
        s.setStyleSheet("color:#94a3b8; font-size:12px; background:transparent;")
        lay.addWidget(s)
        btn = QPushButton("+ Create Your Character")
        btn.setCursor(Qt.PointingHandCursor)
        btn.setMinimumHeight(34)
        btn.setStyleSheet(
            "QPushButton { background:#2563eb; color:#ffffff; border:1px solid #60a5fa; "
            "border-radius:8px; padding:6px 16px; font-size:12px; font-weight:700; }"
            "QPushButton:hover { background:#1d4ed8; }"
        )
        btn.clicked.connect(lambda: self.main.open_character_creator(created_by="player", parent=self))
        lay.addWidget(btn, 0, Qt.AlignCenter)
        card.setFixedWidth(360)
        card.adjustSize()
        return card

    def _vsep(self) -> QFrame:
        sep = QFrame()
        sep.setFrameShape(QFrame.VLine)
        sep.setFixedHeight(18)
        sep.setStyleSheet("color: rgba(148, 163, 184, 90);")
        return sep

    # ------------------------------------------------------------------ Slide-Out Drawer
    def _build_drawer(self) -> QFrame:
        drawer = QFrame()
        drawer.setObjectName("PlayerDrawer")
        drawer.setStyleSheet(DRAWER_STYLE)
        drawer.setFixedWidth(448)

        lay = QVBoxLayout(drawer)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        # Top Switcher Header
        hdr = QHBoxLayout()
        hdr.setSpacing(6)
        lbl_p = QLabel("Player:")
        lbl_p.setStyleSheet("color:#94a3b8; font-weight:bold;")
        self.player_combo = QComboBox()
        self.player_combo.currentIndexChanged.connect(self._on_player_selected)
        b_new_char = QPushButton("+ New")
        b_new_char.setToolTip("Create a new character for any TTRPG (submits to DM to save)")
        b_new_char.setCursor(Qt.PointingHandCursor)
        b_new_char.setStyleSheet(
            "QPushButton { background:#1d4ed8; color:#ffffff; border:1px solid #60a5fa; "
            "border-radius:5px; padding:2px 7px; font-size:11px; font-weight:bold; }"
            "QPushButton:hover { background:#2563eb; }"
        )
        b_new_char.clicked.connect(lambda: self.main.open_character_creator(created_by="player", parent=self))
        self.ruleset_badge = QLabel("Contagion")
        self.ruleset_badge.setStyleSheet(
            "background:#1e3a5f; color:#93c5fd; border:1px solid #3b82f6; "
            "border-radius:5px; padding:2px 7px; font-size:11px; font-weight:bold;"
        )
        b_close = QPushButton("✕")
        b_close.setFixedWidth(28)
        b_close.setToolTip("Collapse drawer to fullscreen map")
        b_close.clicked.connect(lambda: self.set_drawer_open(False))

        hdr.addWidget(lbl_p)
        hdr.addWidget(self.player_combo, 1)
        hdr.addWidget(b_new_char)
        hdr.addWidget(self.ruleset_badge)
        hdr.addWidget(b_close)
        lay.addLayout(hdr)

        # Tabs: Character Sheet | Dice & Combat | Notes
        self.tabs = QTabWidget()
        lay.addWidget(self.tabs, 1)

        # Tab 1: Ruleset-Adaptive Character Sheet
        self.sheet_widget = CharacterSheetWidget(self.main)
        self.sheet_widget.rollRequested.connect(self._roll_from_sheet)
        self.sheet_widget.contagionDamageRequested.connect(self._roll_contagion_damage)
        self.sheet_widget.oprPoolRequested.connect(self._roll_opr_pool)
        self.sheet_widget.brpRollRequested.connect(self._roll_brp_skill)
        self.sheet_widget.saveToRosterRequested.connect(self._save_active_to_roster)
        self.sheet_widget.sheetModified.connect(self._on_sheet_modified)
        self.tabs.addTab(self.sheet_widget, "Character Sheet")

        # Tab 2: Dice Roller & Shared Log
        self.tabs.addTab(self._build_dice_tab(), "Dice && Log")

        # Tab 3: In-App Quick Rules & Conditions Reference
        self.tabs.addTab(self._build_rules_tab(), "Rules")

        # Tab 4: Party / Player Scratchpad
        self.tabs.addTab(self._build_notes_tab(), "Notes")

        return drawer

    def _build_dice_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 8, 6, 8)
        lay.setSpacing(8)

        # Quick Dice Roller
        gb_d = QGroupBox("Dice Roller")
        vd = QVBoxLayout(gb_d)
        vd.setSpacing(6)

        grid = QGridLayout()
        grid.setSpacing(5)
        for i, die in enumerate(("1d4", "1d6", "1d8", "1d10", "1d12", "1d20", "1d100", "2d6")):
            b = QPushButton(die)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, d=die: self._roll_from_player(d))
            grid.addWidget(b, i // 4, i % 4)
        vd.addLayout(grid)

        adv_row = QHBoxLayout()
        adv_row.addWidget(QLabel("d20 Mode:"))
        self.adv_combo = QComboBox()
        self.adv_combo.addItems(["Normal", "Advantage (2d20 keep high)", "Disadvantage (2d20 keep low)"])
        adv_row.addWidget(self.adv_combo, 1)
        vd.addLayout(adv_row)

        cust_row = QHBoxLayout()
        self.custom_expr = QLineEdit()
        self.custom_expr.setPlaceholderText("Formula (e.g. 1d20+3, 3d6+2)...")
        b_roll = QPushButton("Roll")
        b_roll.setFixedWidth(64)
        b_roll.setStyleSheet("QPushButton { background:#2563eb; border-color:#60a5fa; font-weight:bold; }")
        b_roll.clicked.connect(self._roll_custom)
        self.custom_expr.returnPressed.connect(self._roll_custom)
        cust_row.addWidget(self.custom_expr, 1)
        cust_row.addWidget(b_roll)
        vd.addLayout(cust_row)
        lay.addWidget(gb_d)

        # Contagion Combat & Bare-d20 Damage Helper (auto-visible when active ruleset is Contagion)
        self.contagion_box = QGroupBox("Contagion 2-Step Combat && Bare-d20 Damage")
        vc = QVBoxLayout(self.contagion_box)
        vc.setSpacing(5)
        zone_ref = QLabel(
            "<span style='color:#ef4444;'><b>1–5</b> Disaster</span> · "
            "<span style='color:#f97316;'><b>6–10</b> Fail+Mom</span> · "
            "<span style='color:#eab308;'><b>11–15</b> Cost</span> · "
            "<span style='color:#22c55e;'><b>16–20</b> Clean</span>"
        )
        zone_ref.setAlignment(Qt.AlignCenter)
        zone_ref.setStyleSheet("font-size:11px; background:#0f172a; padding:4px; border-radius:4px;")
        vc.addWidget(zone_ref)

        dmg_row = QHBoxLayout()
        self.weapon_class_combo = QComboBox()
        self.weapon_class_combo.addItems(list(CONTAGION_WEAPON_CLASSES.keys()))
        self.weapon_flat_mod = QSpinBox()
        self.weapon_flat_mod.setRange(-3, 10)
        self.weapon_flat_mod.setPrefix("Mod +")
        self.weapon_flat_mod.setFixedWidth(74)
        self.weapon_flat_mod.valueChanged.connect(
            lambda v: self.weapon_flat_mod.setPrefix("Mod +" if v >= 0 else "Mod ")
        )
        dmg_row.addWidget(self.weapon_class_combo, 1)
        dmg_row.addWidget(self.weapon_flat_mod)
        vc.addLayout(dmg_row)

        b_cdmg = QPushButton("Roll Bare d20 Weapon Damage")
        b_cdmg.setStyleSheet("QPushButton { background:#7f1d1d; border-color:#ef4444; font-weight:bold; } QPushButton:hover { background:#991b1b; }")
        b_cdmg.clicked.connect(lambda: self._roll_contagion_damage(
            self.weapon_class_combo.currentText(),
            self.weapon_flat_mod.value(),
            f"{self.active_player_label() or 'Player'} DMG ({self.weapon_class_combo.currentText()})",
        ))
        vc.addWidget(b_cdmg)
        lay.addWidget(self.contagion_box)

        # One-Page Wargame (OPR) d6 Target Pool Helper
        self.opr_box = QGroupBox("One-Page Wargame d6 Pool Roller")
        vo = QVBoxLayout(self.opr_box)
        vo.setSpacing(5)
        orow = QHBoxLayout()
        self.opr_count = QSpinBox()
        self.opr_count.setRange(1, 50)
        self.opr_count.setSuffix(" d6")
        self.opr_count.setValue(5)
        self.opr_target = QSpinBox()
        self.opr_target.setRange(2, 6)
        self.opr_target.setPrefix("vs ")
        self.opr_target.setSuffix("+")
        self.opr_target.setValue(4)
        self.opr_mod = QSpinBox()
        self.opr_mod.setRange(-4, 3)
        self.opr_mod.setPrefix("Mod ")
        self.opr_mod.setValue(0)
        orow.addWidget(self.opr_count)
        orow.addWidget(self.opr_target)
        orow.addWidget(self.opr_mod)
        vo.addLayout(orow)
        b_opr = QPushButton("Roll d6 Target Pool")
        b_opr.setStyleSheet("QPushButton { background:#1e3a5f; border-color:#3b82f6; font-weight:bold; }")
        b_opr.clicked.connect(lambda: self._roll_opr_pool(
            self.opr_count.value(), self.opr_target.value(), self.opr_mod.value(),
            f"{self.active_player_label() or 'Unit'} Pool",
        ))
        vo.addWidget(b_opr)
        lay.addWidget(self.opr_box)

        # Pathfinder 2e Target DC Helper (±10 4-Degree evaluation!)
        self.pf2e_box = QGroupBox("Pathfinder 2e Target DC (±10 Degrees)")
        vp = QHBoxLayout(self.pf2e_box)
        vp.addWidget(QLabel("Compare d20 vs DC:"))
        self.pf2e_dc = QSpinBox()
        self.pf2e_dc.setRange(0, 60)
        self.pf2e_dc.setSpecialValueText("Off")
        self.pf2e_dc.setValue(15)
        vp.addWidget(self.pf2e_dc)
        vp.addStretch()
        lay.addWidget(self.pf2e_box)

        # BRP / d100 Roll-Under Helper
        self.brp_box = QGroupBox("BRP / d100 Roll-Under Check")
        vb = QVBoxLayout(self.brp_box)
        vb.setSpacing(5)
        brow = QHBoxLayout()
        self.brp_pct = QSpinBox()
        self.brp_pct.setRange(1, 99)
        self.brp_pct.setPrefix("Skill ")
        self.brp_pct.setSuffix("%")
        self.brp_pct.setValue(50)
        self.brp_bp = QComboBox()
        self.brp_bp.addItems(["Normal", "Bonus Die (+1)", "Penalty Die (-1)"])
        brow.addWidget(self.brp_pct)
        brow.addWidget(self.brp_bp, 1)
        vb.addLayout(brow)
        b_brp = QPushButton("Roll d100 Skill Check")
        b_brp.setStyleSheet("QPushButton { background:#581c87; border-color:#a855f7; font-weight:bold; }")
        b_brp.clicked.connect(lambda: self._roll_brp_skill(
            self.brp_pct.value(),
            (0, 1, -1)[self.brp_bp.currentIndex()],
            f"{self.active_player_label() or 'Investigator'} Skill",
        ))
        vb.addWidget(b_brp)
        lay.addWidget(self.brp_box)

        # Shared Roll Log
        gb_log = QGroupBox("Shared Table Roll Log (DM && Players)")
        vl = QVBoxLayout(gb_log)
        self.dice_log = QTextEdit()
        self.dice_log.setReadOnly(True)
        self.dice_log.setStyleSheet("background:#0f141e; border:1px solid #263043; font-size:12px;")
        vl.addWidget(self.dice_log, 1)
        lay.addWidget(gb_log, 1)
        return w

    def _build_rules_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 8, 6, 8)
        self.rules_view = QTextEdit()
        self.rules_view.setReadOnly(True)
        self.rules_view.setStyleSheet("background:#0f141e; border:1px solid #263043; font-size:12px; padding:4px;")
        lay.addWidget(self.rules_view, 1)
        return w

    def _build_notes_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 8, 6, 8)
        lay.setSpacing(6)
        lbl = QLabel("Shared Party Scratchpad (saved automatically with the map):")
        lbl.setStyleSheet("color:#94a3b8; font-size:11px;")
        self.notes_edit = QTextEdit()
        self.notes_edit.setPlaceholderText("Loot list, safehouse coordinates, clues, NPC names...")
        self.notes_edit.textChanged.connect(self._on_notes_changed)
        lay.addWidget(lbl)
        lay.addWidget(self.notes_edit, 1)
        return w

    # ------------------------------------------------------------------ Public Sync API
    def active_player_label(self) -> str:
        if self._active_token is not None:
            sheet = (self._active_token.profile or {}).get("sheets", {}).get(
                self.sheet_widget._layout_mode or "", {}
            )
            return str(sheet.get("concept") or self._active_token.name or "Player")
        return "Player"

    def set_map_tool(self, tool: str):
        self.view.set_player_tool(tool)
        for k, b in self.tool_btns.items():
            b.blockSignals(True)
            b.setChecked(k == self.view.player_tool)
            b.blockSignals(False)

    def set_drawer_open(self, open_flag: bool):
        self._drawer_open = bool(open_flag)
        self.drawer.setVisible(self._drawer_open)
        self.btn_drawer.blockSignals(True)
        self.btn_drawer.setChecked(self._drawer_open)
        self.btn_drawer.setText("Hide ▶" if self._drawer_open else "Sheet ◀")
        self.btn_drawer.blockSignals(False)
        QTimer.singleShot(0, self.sync_clock)

    def sync_clock(self, reposition: bool = True):
        day, time_range, label, is_night = self.main.campaign_clock.current_info()
        icon = "🌙" if is_night else "☀"
        col = "#93c5fd" if is_night else "#fde047"
        tag = "NIGHT" if is_night else "DAY"
        if getattr(self, "_last_clock_night", None) != is_night:
            self._last_clock_night = is_night
            self.hud_clock.setStyleSheet(f"font-weight:700; color:{col};")
        vw = self.view.width()
        if vw > 0 and vw < 760:
            t_short = time_range.split("–")[0].split("-")[0].strip()
            txt = f"{icon} D{day} · {t_short}"
        else:
            txt = f"{icon} Day {day} · {time_range} ({tag})"
        changed = (self.hud_clock.text() != txt)
        if changed:
            self.hud_clock.setText(txt)
            self.hud_clock.setToolTip(f"Day {day} · {time_range} ({label} · {tag})")
        if reposition:
            self._position_overlays()

    def sync_floor(self):
        from core.config import Floors
        flr = Floors.active
        self.hud_floor.setText(f"Floor: {flr}")
        self.hud_floor.setVisible(flr != "1F")
        self._position_overlays()

    def set_iso_mode(self, enabled: bool, dm_canvas=None):
        enabled = bool(enabled)
        self.view_stack.setCurrentIndex(1 if enabled else 0)
        if enabled and dm_canvas is not None:
            self.iso_view.canvas.sync_from(dm_canvas)
        for island in (self.hud_left, self.hud_right, self.hud_bottom):
            island.raise_()
        if self.toast.isVisible():
            self.toast.raise_()
        self._position_overlays()

    def sync_turn(self, turn_summary: str):
        txt = str(turn_summary or "").strip()
        self.hud_turn.setText(f"⚔ {txt}" if txt else "")
        self.hud_turn.setVisible(bool(txt))
        self._position_overlays()

    def sync_ruleset(self):
        rname = self.main.ruleset_manager.active_ruleset_name or "Universal"
        rprof = self.main.ruleset_manager.get_active_profile() or {}
        schema = self.main.ruleset_manager.get_sheet_schema()
        layout = schema.get("layout", "generic")
        short_names = {
            "contagion": "Contagion",
            "dnd5e": "D&&D 5e",
            "opr": "OPR",
            "pf2e": "PF2e",
            "brp": "BRP d100",
            "generic": "Generic",
        }
        self.ruleset_badge.setText(short_names.get(layout, rname[:14]))
        self.ruleset_badge.setToolTip(rname)
        self.contagion_box.setVisible(layout == "contagion")
        self.opr_box.setVisible(layout == "opr")
        self.pf2e_box.setVisible(layout == "pf2e")
        self.brp_box.setVisible(layout == "brp")
        self.rules_view.setHtml(format_ruleset_reference_html(rprof, rname))
        # Re-bind active token to match the newly selected ruleset's native sheet!
        self.sheet_widget.bind_token(self._active_token)

    def refresh_players(self):
        toks = []
        for it in list(TokenItem._instances):
            try:
                if it.scene() is self.main.scene and it.player:
                    toks.append(it)
            except RuntimeError:
                TokenItem._instances.discard(it)
        toks.sort(key=lambda t: (t.name.lower(), id(t)))
        prev_id = id(self._active_token) if self._active_token is not None else None
        self._player_tokens = toks

        self.player_combo.blockSignals(True)
        self.player_combo.clear()
        sel_idx = -1
        for i, t in enumerate(toks):
            self.player_combo.addItem(t.name or f"Player {i + 1}")
            if id(t) == prev_id:
                sel_idx = i
        if not toks:
            self.player_combo.addItem("(No player tokens)")
            self._active_token = None
        else:
            if sel_idx < 0:
                sel_idx = 0
            self.player_combo.setCurrentIndex(sel_idx)
            self._active_token = toks[sel_idx]
        self.player_combo.blockSignals(False)
        self.sheet_widget.bind_token(self._active_token)
        if hasattr(self, "empty_card"):
            self.empty_card.setVisible(not bool(toks))
            self._position_overlays()

    def sync_roll_history(self):
        self.dice_log.clear()
        for entry in getattr(self.main, "roll_history", []):
            self.dice_log.append(entry)

    def append_roll_entry(self, entry_html: str, show_toast: bool = True):
        self.dice_log.append(entry_html)
        if show_toast:
            low = entry_html.lower()
            if "crit" in low or "nat 20" in low or "natural 20" in low:
                bcol = "#22c55e"
            elif "fumble" in low or "disaster" in low or "nat 1" in low or "natural 1" in low:
                bcol = "#ef4444"
            else:
                bcol = "#38bdf8"
            self.toast.setStyleSheet(
                f"QFrame#RollToast {{ background: rgba(13, 19, 32, 244); "
                f"border: 1.5px solid {bcol}; border-radius: 10px; }}"
            )
            self.toast_label.setText(entry_html)
            self.toast.adjustSize()
            self._position_overlays()
            self.toast.show()
            self.toast.raise_()
            self._toast_timer.start()

    def sync_notes(self):
        txt = getattr(self.main, "player_notes", "") or ""
        if self.notes_edit.toPlainText() != txt:
            self.notes_edit.blockSignals(True)
            self.notes_edit.setPlainText(txt)
            self.notes_edit.blockSignals(False)

    # ------------------------------------------------------------------ Internal Handlers
    def _on_player_selected(self, idx: int):
        if 0 <= idx < len(self._player_tokens):
            self._active_token = self._player_tokens[idx]
            self.sheet_widget.bind_token(self._active_token)

    def _on_sheet_modified(self):
        if hasattr(self.main, "undo") and self.main.undo.isClean():
            self.main.update_title()

    def _save_active_to_roster(self):
        if self._active_token is None:
            return
        saved = self.main.save_token_to_roster(self._active_token)
        if saved:
            self.sheet_widget.bind_token(self._active_token)
            self.append_roll_entry(
                f"<b>Roster Saved:</b> {saved['name']} ({saved['ruleset']}) updated in characters/ library.",
                show_toast=True,
            )

    def _on_notes_changed(self):
        self.main.player_notes = self.notes_edit.toPlainText()

    def _adv_mode(self) -> str:
        return ("normal", "adv", "dis")[self.adv_combo.currentIndex()]

    def _active_pf2e_dc(self):
        if hasattr(self, "pf2e_box") and self.pf2e_box.isVisible() and self.pf2e_dc.value() > 0:
            return self.pf2e_dc.value()
        return None

    def _roll_from_player(self, expr: str):
        who = self.active_player_label()
        self.main.execute_dice_roll(
            expr,
            label=who,
            adv_override=self._adv_mode(),
            dc_override=self._active_pf2e_dc(),
            player_roller=who,
            roll_source="Player Screen",
        )

    def _roll_from_sheet(self, expr: str, label: str):
        who = self.active_player_label()
        self.main.execute_dice_roll(
            expr,
            label=label,
            adv_override=self._adv_mode(),
            dc_override=self._active_pf2e_dc(),
            player_roller=who,
            roll_source="Player Screen",
        )

    def _roll_custom(self):
        expr = self.custom_expr.text().strip() or "1d20"
        self._roll_from_player(expr)

    def _roll_contagion_damage(self, weapon_class: str, flat_mod: int, label: str):
        who = self.active_player_label()
        self.main.execute_contagion_damage_roll(
            weapon_class, flat_mod, label=label, player_roller=who, roll_source="Player Screen"
        )

    def _roll_opr_pool(self, count: int, target: int, modifier: int, label: str):
        who = self.active_player_label()
        self.main.execute_opr_pool_roll(
            count, target, modifier, label=label, player_roller=who, roll_source="Player Screen"
        )

    def _roll_brp_skill(self, target_pct: int, bonus_dice: int, label: str):
        who = self.active_player_label()
        self.main.execute_brp_roll(
            target_pct, bonus_dice, label=label, player_roller=who, roll_source="Player Screen"
        )

    def _center_on_party_local(self):
        self.main.center_on_party()

    def _jump_to_gm_view(self):
        """One-click snap/pan to the GM's live screen location (keeps current Follow GM mode)."""
        rect = self.main.expand_to_aspect(self.main.view_rect())
        self.main._syncing = True
        try:
            if not getattr(self.main, "mirror", False):
                self.main.ensure_frame()
                self.main._set_frame_rect_silent(rect)
            self.view.show_rect(rect, fast=False)
        finally:
            self.main._syncing = False
        self.main.schedule_detail()

    def _toggle_follow_gm(self, checked: bool):
        if hasattr(self.main, "mirror_chk"):
            if self.main.mirror_chk.isChecked() != checked:
                self.main.mirror_chk.setChecked(checked)
        else:
            self.main.set_mirror(checked)
        if checked:
            self.main.sync_player_view(fast=False)

    def sync_mirror_state(self, following: bool):
        if hasattr(self, "btn_follow_gm"):
            self.btn_follow_gm.blockSignals(True)
            self.btn_follow_gm.setChecked(bool(following))
            self.btn_follow_gm.blockSignals(False)

    def _position_overlays(self):
        vw = self.view_stack.width()
        vh = self.view_stack.height()
        if vw <= 0 or vh <= 0:
            return
        # Top-Left: Clock, Floor & Turn
        self.hud_left.adjustSize()
        lw = min(vw - 24, self.hud_left.sizeHint().width())
        lh = self.hud_left.sizeHint().height()
        self.hud_left.setGeometry(12, 12, lw, lh)
        self.hud_left.raise_()

        # Top-Right: Go to GM, Follow GM, + Character, Sheet Toggle
        self.hud_right.adjustSize()
        rw = min(vw - 24, self.hud_right.sizeHint().width())
        rh = self.hud_right.sizeHint().height()
        rx = max(12, vw - rw - 12)
        ry = 12 if (12 + lw + 10 <= rx) else (12 + lh + 8)
        self.hud_right.setGeometry(rx, ry, rw, rh)
        self.hud_right.raise_()

        # Bottom-Center Hotbar: Map Tools + Quick Dice
        self.hud_bottom.adjustSize()
        bw = min(vw - 24, self.hud_bottom.sizeHint().width())
        bh = self.hud_bottom.sizeHint().height()
        self.hud_bottom.setGeometry(max(12, (vw - bw) // 2), max(60, vh - bh - 14), bw, bh)
        self.hud_bottom.raise_()

        # Empty-map CTA card
        if hasattr(self, "empty_card") and self.empty_card.isVisible():
            self.empty_card.adjustSize()
            ew, eh = self.empty_card.width(), self.empty_card.height()
            self.empty_card.move(max(12, (vw - ew) // 2), max(64, (vh - eh) // 2))
            self.empty_card.raise_()

        if self.toast.isVisible():
            tw = min(440, max(240, self.toast.sizeHint().width()))
            th = self.toast.sizeHint().height()
            self.toast.setGeometry(14, max(64, vh - bh - th - 26), tw, th)
            self.toast.raise_()

    # ------------------------------------------------------------------ Events
    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.sync_clock(reposition=False)
        self._position_overlays()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_F11:
            self.showNormal() if self.isFullScreen() else self.showFullScreen()
        elif e.key() == Qt.Key_Escape:
            if self.view.player_tool != "pan":
                self.set_map_tool("pan")
            elif self.isFullScreen():
                self.showNormal()
        elif e.key() == Qt.Key_Tab and not isinstance(self.focusWidget(), (QLineEdit, QTextEdit)):
            self.set_drawer_open(not self._drawer_open)
            e.accept()
            return
        elif e.key() == Qt.Key_M and not isinstance(self.focusWidget(), (QLineEdit, QTextEdit)):
            self.set_map_tool("ruler" if self.view.player_tool != "ruler" else "pan")
        elif e.key() == Qt.Key_P and not isinstance(self.focusWidget(), (QLineEdit, QTextEdit)):
            self.set_map_tool("ping" if self.view.player_tool != "ping" else "pan")
        elif e.key() == Qt.Key_G and not isinstance(self.focusWidget(), (QLineEdit, QTextEdit)):
            self._jump_to_gm_view()
        elif e.key() == Qt.Key_F and not isinstance(self.focusWidget(), (QLineEdit, QTextEdit)):
            self.btn_follow_gm.setChecked(not self.btn_follow_gm.isChecked())
        elif e.key() in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down) and not isinstance(self.focusWidget(), (QLineEdit, QTextEdit)):
            dx = {Qt.Key_Left: -80, Qt.Key_Right: 80}.get(e.key(), 0)
            dy = {Qt.Key_Up: -80, Qt.Key_Down: 80}.get(e.key(), 0)
            self.view.nudge(dx, dy)
        elif e.key() in (Qt.Key_Plus, Qt.Key_Equal) and not isinstance(self.focusWidget(), (QLineEdit, QTextEdit)):
            self.view.zoom_by(1.25, True)
        elif e.key() == Qt.Key_Minus and not isinstance(self.focusWidget(), (QLineEdit, QTextEdit)):
            self.view.zoom_by(1 / 1.25, True)
        else:
            super().keyPressEvent(e)

    def closeEvent(self, e):
        self.main.player_closed()
        e.accept()

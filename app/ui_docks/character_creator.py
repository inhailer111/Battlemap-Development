import random
import re
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QColorDialog, QComboBox, QDialog, QFileDialog, QFormLayout, QGridLayout,
    QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSpinBox,
    QStackedWidget, QTabWidget, QVBoxLayout, QWidget,
)
from core.config import auto_initials, swatch
from ui_docks.sheets import (
    ITEM_PALETTE, find_free_slot, make_default_sheet, parse_gear_item,
    resolve_layout_key,
)


class CharacterCreatorDialog(QDialog):
    """Dual-mode Character Creator (Guided Builder + Quick Blank Template) supporting every bundled TTRPG."""

    def __init__(self, main, created_by: str = "dm", default_ruleset: str = None, parent=None):
        super().__init__(parent or main)
        self.main = main
        self.created_by = created_by
        self.result_record = None
        self.spawn_after = False
        self._token_color = QColor("#3b82f6")
        self._image_path = ""
        self._manual_initials = False

        who_tag = "DM" if created_by == "dm" else "Player"
        self.setWindowTitle(f"Character Creator ({who_tag})")
        self.resize(540, 620)

        lay = QVBoxLayout(self)
        lay.setSpacing(8)

        # ---- Top Identity & System Bar
        gb_id = QGroupBox("TTRPG System && Token Identity")
        fi = QFormLayout(gb_id)
        fi.setSpacing(6)

        self.ruleset_combo = QComboBox()
        systems = self.main.ruleset_manager.get_available_systems()
        self.ruleset_combo.addItems(systems)
        target_sys = default_ruleset or self.main.ruleset_manager.active_ruleset_name
        if target_sys in systems:
            self.ruleset_combo.setCurrentText(target_sys)
        fi.addRow("TTRPG System", self.ruleset_combo)

        nrow = QHBoxLayout()
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Character or Unit name...")
        self.name_edit.textChanged.connect(self._on_name_changed)
        self.init_edit = QLineEdit()
        self.init_edit.setPlaceholderText("IN")
        self.init_edit.setMaxLength(3)
        self.init_edit.setFixedWidth(48)
        self.init_edit.textEdited.connect(lambda: setattr(self, "_manual_initials", True))
        self.color_btn = QPushButton("Color")
        self.color_btn.setFixedWidth(68)
        swatch(self.color_btn, self._token_color)
        self.color_btn.clicked.connect(self._pick_color)
        nrow.addWidget(self.name_edit, 1)
        nrow.addWidget(self.init_edit)
        nrow.addWidget(self.color_btn)
        fi.addRow("Name / Token", nrow)

        prow = QHBoxLayout()
        self.img_label = QLabel("(Default colored token)")
        self.img_label.setStyleSheet("color:#94a3b8; font-size:11px;")
        b_img = QPushButton("Portrait...")
        b_img.setFixedWidth(84)
        b_img.clicked.connect(self._pick_portrait)
        prow.addWidget(self.img_label, 1)
        prow.addWidget(b_img)
        fi.addRow("Portrait", prow)
        lay.addWidget(gb_id)

        # ---- Mode Tabs: Guided Builder vs Quick Blank Template
        self.mode_tabs = QTabWidget()
        lay.addWidget(self.mode_tabs, 1)

        # Tab 1: Guided System-Specific Builder
        self.guided_stack = QStackedWidget()
        self._pages = {}
        self._build_contagion_page()
        self._build_dnd5e_page()
        self._build_opr_page()
        self._build_pf2e_page()
        self._build_brp_page()
        self._build_generic_page()
        self.mode_tabs.addTab(self.guided_stack, "Guided Builder")

        # Tab 2: Quick Blank Template
        blank_w = QWidget()
        bl = QVBoxLayout(blank_w)
        bl.setContentsMargins(16, 20, 16, 16)
        bl.setSpacing(10)
        binfo = QLabel(
            "<b>Quick Blank Character Sheet</b><br><br>"
            "Skips the guided setup and creates a clean blank starter sheet for the selected TTRPG "
            "using the Name and Token Color above.<br><br>"
            "You can fill in stats, gear, and notes directly on the live Character Sheet afterward."
        )
        binfo.setWordWrap(True)
        binfo.setStyleSheet("color:#cbd5e1; font-size:12px;")
        bl.addWidget(binfo)
        bl.addStretch()
        self.mode_tabs.addTab(blank_w, "Quick Blank Template")

        self.ruleset_combo.currentTextChanged.connect(self._sync_guided_page)
        self._sync_guided_page()

        # ---- Footer Action Buttons
        brow = QHBoxLayout()
        b_cancel = QPushButton("Cancel")
        b_cancel.clicked.connect(self.reject)
        brow.addStretch()
        brow.addWidget(b_cancel)
        if created_by == "dm":
            b_save = QPushButton("Save to Roster")
            b_save.setStyleSheet("QPushButton { background:#1e3a5f; border-color:#3b82f6; font-weight:bold; }")
            b_save.clicked.connect(lambda: self._finish(spawn=False))
            b_spawn = QPushButton("Save && Spawn on Map")
            b_spawn.setStyleSheet("QPushButton { background:#15803d; border-color:#22c55e; font-weight:bold; }")
            b_spawn.clicked.connect(lambda: self._finish(spawn=True))
            brow.addWidget(b_save)
            brow.addWidget(b_spawn)
        else:
            b_sub = QPushButton("Submit to DM for Save")
            b_sub.setStyleSheet("QPushButton { background:#2563eb; border-color:#60a5fa; font-weight:bold; }")
            b_sub.clicked.connect(lambda: self._finish(spawn=False))
            brow.addWidget(b_sub)
        lay.addLayout(brow)

    # ------------------------------------------------------------------ Helpers
    def _on_name_changed(self, text: str):
        if not self._manual_initials:
            self.init_edit.setText(auto_initials(text) if text.strip() else "")

    def _pick_color(self):
        c = QColorDialog.getColor(self._token_color, self, "Choose Token Color")
        if c.isValid():
            self._token_color = c
            swatch(self.color_btn, c)

    def _pick_portrait(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose Token Portrait", "", "Images (*.png *.jpg *.jpeg *.webp)")
        if path:
            self._image_path = path
            self.img_label.setText(path.split("/")[-1])

    def _selected_profile(self):
        sys_name = self.ruleset_combo.currentText()
        rprof = self.main.ruleset_manager.loaded_profiles.get(sys_name) or {}
        layout = resolve_layout_key(sys_name, rprof)
        return sys_name, rprof, layout

    def _sync_guided_page(self):
        _sys, rprof, layout = self._selected_profile()
        idx = self._pages.get(layout, self._pages["generic"])
        self.guided_stack.setCurrentIndex(idx)
        if layout == "contagion":
            self._refresh_contagion_preview(rprof)
        elif layout == "opr":
            self._populate_opr_presets(rprof)
        elif layout == "pf2e":
            self._refresh_pf2e_preview(rprof)

    # ------------------------------------------------------------------ Guided Page 1: Contagion
    def _build_contagion_page(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)
        rprof = self.main.ruleset_manager.loaded_profiles.get("Contagion") or {}
        jobs = rprof.get("character_options", {}).get("jobs", [])

        f = QFormLayout()
        self.cg_job = QComboBox()
        self.cg_job.addItems([j.get("name", "") for j in jobs] or ["Survivor"])
        self.cg_perk = QLabel()
        self.cg_perk.setWordWrap(True)
        self.cg_perk.setStyleSheet("color:#93c5fd; font-size:11px;")
        f.addRow("Job Background", self.cg_job)
        f.addRow("Perk", self.cg_perk)

        # Tier + Roll
        trow = QHBoxLayout()
        self.cg_tier = QComboBox()
        self.cg_tier.addItems(["Tier 1: Poor", "Tier 2: Standard", "Tier 3: Prepared", "Tier 4: Specialist"])
        self.cg_tier.setCurrentIndex(1)
        b_rt = QPushButton("Roll 1d4")
        b_rt.setFixedWidth(74)
        b_rt.clicked.connect(lambda: self.cg_tier.setCurrentIndex(random.randint(0, 3)))
        trow.addWidget(self.cg_tier, 1)
        trow.addWidget(b_rt)
        f.addRow("Starting Tier", trow)

        self.cg_origin = QLabel()
        self.cg_origin.setWordWrap(True)
        self.cg_origin.setStyleSheet("color:#fbbf24; font-size:11px;")
        f.addRow("Origin && Gear", self.cg_origin)

        self.cg_pack = QComboBox()
        self.cg_pack.addItems([
            "None",
            "Small Daypack (3×3)",
            "Hiking Pack (4×4)",
            "Military Ruck (6×4 · Brawn +1)",
        ])
        f.addRow("Backpack", self.cg_pack)
        lay.addLayout(f)

        # 6-Point Stat Allocator (+1 from Job Primary Stats + 6 Free Points, Max +4)
        gb_st = QGroupBox("Core Stats (Job +1 to 2 Primary Stats + 6 Free Points, Cap +4)")
        gs = QGridLayout(gb_st)
        self.cg_pts_lbl = QLabel()
        self.cg_pts_lbl.setStyleSheet("font-weight:bold; color:#4ade80;")
        gs.addWidget(self.cg_pts_lbl, 0, 0, 1, 4)

        self.cg_spins = {}
        for i, (k, lb) in enumerate((("brawn", "Brawn"), ("agility", "Agility"), ("wits", "Wits"), ("grit", "Grit"))):
            sp = QSpinBox()
            sp.setRange(0, 4)
            sp.setPrefix(f"{lb} +")
            sp.setValue(1)
            sp.valueChanged.connect(lambda _v: self._refresh_contagion_preview())
            gs.addWidget(sp, 1 + i // 2, (i % 2) * 2, 1, 2)
            self.cg_spins[k] = sp

        b_apply_job = QPushButton("Reset to Job Primary (+1/+1) + Balanced 6 Pts")
        b_apply_job.clicked.connect(self._reset_contagion_stats_for_job)
        gs.addWidget(b_apply_job, 3, 0, 1, 4)
        lay.addWidget(gb_st)

        self.cg_job.currentIndexChanged.connect(self._reset_contagion_stats_for_job)
        self.cg_tier.currentIndexChanged.connect(lambda: self._refresh_contagion_preview())
        self._reset_contagion_stats_for_job()
        lay.addStretch()
        self._pages["contagion"] = self.guided_stack.addWidget(w)

    def _contagion_job_obj(self, rprof=None):
        rp = rprof or self.main.ruleset_manager.loaded_profiles.get("Contagion") or {}
        jobs = rp.get("character_options", {}).get("jobs", [])
        return next((j for j in jobs if j.get("name") == self.cg_job.currentText()), jobs[0] if jobs else {})

    def _reset_contagion_stats_for_job(self):
        jobj = self._contagion_job_obj()
        prim = set(jobj.get("primary_stats", []))
        for k, sp in self.cg_spins.items():
            sp.blockSignals(True)
            # +1 primary bonus + balanced spread totaling 8 (2 job + 6 custom)
            sp.setValue(3 if k in prim else 1)
            sp.blockSignals(False)
        self._refresh_contagion_preview()

    def _refresh_contagion_preview(self, rprof=None):
        jobj = self._contagion_job_obj(rprof)
        self.cg_perk.setText(jobj.get("bonus", ""))
        prim = set(jobj.get("primary_stats", []))
        t_idx = self.cg_tier.currentIndex()
        locs = jobj.get("tier_locations", [])
        tgear = jobj.get("tier_gear", [])
        loc_txt = locs[t_idx] if t_idx < len(locs) else "Unknown"
        gear_txt = ", ".join(tgear[t_idx]) if t_idx < len(tgear) else ", ".join(jobj.get("starting_gear", []))
        self.cg_origin.setText(f"Start: {loc_txt}  |  Gear: {gear_txt}")

        # Calculate spent free points (total - job primary bonuses)
        spent = 0
        for k, sp in self.cg_spins.items():
            base = 1 if k in prim else 0
            spent += max(0, sp.value() - base)
        rem = 6 - spent
        br = self.cg_spins["brawn"].value()
        ag = self.cg_spins["agility"].value()
        col = "#4ade80" if rem == 0 else ("#fbbf24" if rem > 0 else "#ef4444")
        self.cg_pts_lbl.setStyleSheet(f"font-weight:bold; color:{col};")
        self.cg_pts_lbl.setText(
            f"Free Points Remaining: {rem} / 6   |   Max HP: {10 + 2 * br}   |   Move: {5 + ag // 2} sq"
        )

    # ------------------------------------------------------------------ Guided Page 2: D&D 5e
    def _build_dnd5e_page(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)
        rprof = self.main.ruleset_manager.loaded_profiles.get("D&D 5e (SRD 5.1)") or {}
        classes = [c.get("name", "") for c in rprof.get("character_options", {}).get("classes", [])] or ["Fighter"]
        bgs = [b.get("name", "") for b in rprof.get("character_options", {}).get("backgrounds", [])] or ["Folk Hero"]

        f = QFormLayout()
        self.d5_cls = QComboBox()
        self.d5_cls.addItems(classes)
        self.d5_bg = QComboBox()
        self.d5_bg.addItems(bgs)
        self.d5_lvl = QSpinBox()
        self.d5_lvl.setRange(1, 20)
        self.d5_lvl.setValue(1)
        f.addRow("Class", self.d5_cls)
        f.addRow("Background", self.d5_bg)
        f.addRow("Level", self.d5_lvl)
        lay.addLayout(f)

        gb_ab = QGroupBox("Ability Scores")
        ga = QGridLayout(gb_ab)
        self.d5_spins = {}
        std = (15, 14, 13, 12, 10, 8)
        for i, (k, lb) in enumerate((("str", "STR"), ("dex", "DEX"), ("con", "CON"), ("int", "INT"), ("wis", "WIS"), ("cha", "CHA"))):
            sp = QSpinBox()
            sp.setRange(3, 20)
            sp.setPrefix(f"{lb} ")
            sp.setValue(std[i])
            ga.addWidget(sp, i // 3, i % 3)
            self.d5_spins[k] = sp

        rrow = QHBoxLayout()
        b_std = QPushButton("Standard Array (15–8)")
        b_std.clicked.connect(lambda: [sp.setValue(std[i]) for i, sp in enumerate(self.d5_spins.values())])
        b_roll = QPushButton("Roll 4d6 Drop Lowest")

        def _roll_4d6():
            for sp in self.d5_spins.values():
                rolls = sorted([random.randint(1, 6) for _ in range(4)], reverse=True)
                sp.setValue(sum(rolls[:3]))

        b_roll.clicked.connect(_roll_4d6)
        rrow.addWidget(b_std)
        rrow.addWidget(b_roll)
        ga.addLayout(rrow, 2, 0, 1, 3)
        lay.addWidget(gb_ab)
        lay.addStretch()
        self._pages["dnd5e"] = self.guided_stack.addWidget(w)

    # ------------------------------------------------------------------ Guided Page 3: One-Page Wargame
    def _build_opr_page(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)
        f = QFormLayout()
        self.opr_preset = QComboBox()
        self.opr_qua = QSpinBox()
        self.opr_qua.setRange(2, 6)
        self.opr_qua.setSuffix("+")
        self.opr_qua.setValue(3)
        self.opr_def = QSpinBox()
        self.opr_def.setRange(2, 6)
        self.opr_def.setSuffix("+")
        self.opr_def.setValue(3)
        self.opr_tgh = QSpinBox()
        self.opr_tgh.setRange(1, 24)
        self.opr_tgh.setValue(1)
        self.opr_models = QSpinBox()
        self.opr_models.setRange(1, 30)
        self.opr_models.setValue(5)
        f.addRow("Unit Preset", self.opr_preset)
        f.addRow("Quality", self.opr_qua)
        f.addRow("Defense", self.opr_def)
        f.addRow("Tough", self.opr_tgh)
        f.addRow("Models", self.opr_models)
        lay.addLayout(f)
        self.opr_preset.currentIndexChanged.connect(self._on_opr_preset_pick)
        lay.addStretch()
        self._pages["opr"] = self.guided_stack.addWidget(w)

    def _populate_opr_presets(self, rprof):
        units = (rprof or {}).get("character_options", {}).get("unit_types", [])
        if self.opr_preset.count() == 0 and units:
            self.opr_preset.blockSignals(True)
            self.opr_preset.addItems([u.get("name", "") for u in units])
            self.opr_preset.blockSignals(False)
            self._on_opr_preset_pick()

    def _on_opr_preset_pick(self):
        rprof = self.main.ruleset_manager.loaded_profiles.get("One-Page Wargame (OPR Style)") or {}
        units = rprof.get("character_options", {}).get("unit_types", [])
        uobj = next((u for u in units if u.get("name") == self.opr_preset.currentText()), None)
        if uobj:
            self.opr_qua.setValue(int(uobj.get("quality", 4)))
            self.opr_def.setValue(int(uobj.get("defense", 4)))
            self.opr_tgh.setValue(int(uobj.get("tough", 1)))
            self.opr_models.setValue(int(uobj.get("models", 5)))

    # ------------------------------------------------------------------ Guided Page 4: Pathfinder 2e
    def _build_pf2e_page(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)
        rprof = self.main.ruleset_manager.loaded_profiles.get("Pathfinder 2e (ORC)") or {}
        ancs = [a.get("name", "") for a in rprof.get("character_options", {}).get("ancestries", [])] or ["Human"]
        clss = [c.get("name", "") for c in rprof.get("character_options", {}).get("classes", [])] or ["Fighter"]

        f = QFormLayout()
        self.pf_anc = QComboBox()
        self.pf_anc.addItems(ancs)
        self.pf_cls = QComboBox()
        self.pf_cls.addItems(clss)
        self.pf_lvl = QSpinBox()
        self.pf_lvl.setRange(1, 20)
        self.pf_lvl.setValue(1)
        self.pf_preview = QLabel()
        self.pf_preview.setStyleSheet("color:#4ade80; font-weight:bold;")
        f.addRow("Ancestry", self.pf_anc)
        f.addRow("Class", self.pf_cls)
        f.addRow("Level", self.pf_lvl)
        f.addRow("Derived", self.pf_preview)
        lay.addLayout(f)

        gb_ab = QGroupBox("Attribute Modifiers (PF2e Remaster)")
        ga = QGridLayout(gb_ab)
        self.pf_spins = {}
        defaults = (3, 1, 1, 0, 1, 0)
        for i, (k, lb) in enumerate((("str", "STR"), ("dex", "DEX"), ("con", "CON"), ("int", "INT"), ("wis", "WIS"), ("cha", "CHA"))):
            sp = QSpinBox()
            sp.setRange(-1, 5)
            sp.setValue(defaults[i])
            sp.setPrefix(f"{lb} +" if defaults[i] >= 0 else f"{lb} ")
            sp.valueChanged.connect(lambda v, sbox=sp, l=lb: (sbox.setPrefix(f"{l} +" if v >= 0 else f"{l} "), self._refresh_pf2e_preview()))
            ga.addWidget(sp, i // 3, i % 3)
            self.pf_spins[k] = sp
        lay.addWidget(gb_ab)
        self.pf_anc.currentIndexChanged.connect(lambda: self._refresh_pf2e_preview())
        self.pf_cls.currentIndexChanged.connect(lambda: self._refresh_pf2e_preview())
        self.pf_lvl.valueChanged.connect(lambda: self._refresh_pf2e_preview())
        self._refresh_pf2e_preview(rprof)
        lay.addStretch()
        self._pages["pf2e"] = self.guided_stack.addWidget(w)

    def _refresh_pf2e_preview(self, rprof=None):
        rp = rprof or self.main.ruleset_manager.loaded_profiles.get("Pathfinder 2e (ORC)") or {}
        ancs = rp.get("character_options", {}).get("ancestries", [])
        clss = rp.get("character_options", {}).get("classes", [])
        a = next((x for x in ancs if x.get("name") == self.pf_anc.currentText()), {"hp": 8, "speed": 25})
        c = next((x for x in clss if x.get("name") == self.pf_cls.currentText()), {"hp_per_lvl": 10})
        lvl = self.pf_lvl.value()
        con = self.pf_spins["con"].value()
        hp = int(a.get("hp", 8)) + lvl * (int(c.get("hp_per_lvl", 10)) + con)
        self.pf_preview.setText(f"Max HP: {hp}   |   Speed: {a.get('speed', 25)} ft")

    # ------------------------------------------------------------------ Guided Page 5: BRP / d100
    def _build_brp_page(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)
        rprof = self.main.ruleset_manager.loaded_profiles.get("BRP / d100 Horror (ORC)") or {}
        occs = [o.get("name", "") for o in rprof.get("character_options", {}).get("occupations", [])] or ["Private Investigator"]

        f = QFormLayout()
        self.brp_occ = QComboBox()
        self.brp_occ.addItems(occs)
        f.addRow("Occupation", self.brp_occ)
        lay.addLayout(f)

        gb_c = QGroupBox("Characteristics (d100 Scale)")
        gc = QGridLayout(gb_c)
        self.brp_spins = {}
        for i, (k, lb, dval) in enumerate((
            ("str", "STR", 50), ("con", "CON", 50), ("siz", "SIZ", 55), ("dex", "DEX", 55),
            ("app", "APP", 50), ("int", "INT", 60), ("pow", "POW", 55), ("edu", "EDU", 65),
        )):
            sp = QSpinBox()
            sp.setRange(15, 95)
            sp.setPrefix(f"{lb} ")
            sp.setValue(dval)
            gc.addWidget(sp, i // 4, i % 4)
            self.brp_spins[k] = sp

        b_roll = QPushButton("Roll Classic BRP Characteristics (3d6×5 / 2d6+6×5)")

        def _roll_brp():
            for k, sp in self.brp_spins.items():
                if k in ("siz", "int", "edu"):
                    val = (random.randint(1, 6) + random.randint(1, 6) + 6) * 5
                else:
                    val = (random.randint(1, 6) + random.randint(1, 6) + random.randint(1, 6)) * 5
                sp.setValue(val)

        b_roll.clicked.connect(_roll_brp)
        gc.addWidget(b_roll, 2, 0, 1, 4)
        lay.addWidget(gb_c)
        lay.addStretch()
        self._pages["brp"] = self.guided_stack.addWidget(w)

    # ------------------------------------------------------------------ Guided Page 6: Generic
    def _build_generic_page(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        f = QFormLayout()
        self.gen_role = QLineEdit("Hero / Unit")
        self.gen_hp = QSpinBox()
        self.gen_hp.setRange(1, 999)
        self.gen_hp.setValue(10)
        f.addRow("Class / Role", self.gen_role)
        f.addRow("Max HP / Wounds", self.gen_hp)
        lay.addLayout(f)
        lay.addStretch()
        self._pages["generic"] = self.guided_stack.addWidget(w)

    # ------------------------------------------------------------------ Build Final Record
    def _finish(self, spawn: bool):
        sys_name, rprof, layout = self._selected_profile()
        name = self.name_edit.text().strip() or f"New {layout.upper()} Character"
        initials = self.init_edit.text().strip() or auto_initials(name)
        is_blank = (self.mode_tabs.currentIndex() == 1)

        sheet = make_default_sheet(layout, {"name": name}, name, rprof)
        sheet["concept"] = name

        if not is_blank:
            if layout == "contagion":
                jobj = self._contagion_job_obj(rprof)
                t_idx = self.cg_tier.currentIndex()
                sheet["job"] = jobj.get("name", self.cg_job.currentText())
                sheet["job_perk"] = jobj.get("bonus", "")
                sheet["starting_tier"] = t_idx + 1
                stats = {k: sp.value() for k, sp in self.cg_spins.items()}
                sheet["stats"] = stats
                sheet["hp_cur"] = 10 + 2 * stats["brawn"]
                # Populate exact tier gear into inventory grid
                t_gear = jobj.get("tier_gear", [])
                gear_list = t_gear[t_idx] if t_idx < len(t_gear) else jobj.get("starting_gear", [])
                t_cond = ("Damaged", "Worn", "Pristine", "Pristine")[t_idx]
                gitems = []
                cols, rows = sheet["grid"]["cols"], sheet["grid"]["rows"]
                for idx_g, g in enumerate(gear_list):
                    nm, iw, ih = parse_gear_item(str(g))
                    pos = find_free_slot(gitems, cols, rows, iw, ih)
                    if pos is not None:
                        gitems.append({
                            "name": nm, "x": pos[0], "y": pos[1], "w": iw, "h": ih,
                            "condition": t_cond, "color": ITEM_PALETTE[idx_g % len(ITEM_PALETTE)],
                        })
                sheet["grid"]["items"] = gitems
                # Backpack preset
                pack_map = {
                    0: (False, "None", 4, 4),
                    1: (True, "Small Daypack (3×3)", 3, 3),
                    2: (True, "Hiking Pack (4×4)", 4, 4),
                    3: (True, "Military Ruck (6×4 · Brawn +1)", 6, 4),
                }
                en, pname, pc, pr = pack_map.get(self.cg_pack.currentIndex(), (False, "None", 4, 4))
                sheet["backpack"] = {"enabled": en, "preset": pname, "cols": pc, "rows": pr, "items": []}

            elif layout == "dnd5e":
                cls_name = self.d5_cls.currentText()
                cobj = next((c for c in rprof.get("character_options", {}).get("classes", []) if c.get("name") == cls_name), {})
                lvl = self.d5_lvl.value()
                ab = {k: sp.value() for k, sp in self.d5_spins.items()}
                con_mod = (ab["con"] - 10) // 2
                hd_max = int(str(cobj.get("hit_die", "d10")).replace("d", "") or 10)
                hp_tot = max(1, hd_max + con_mod + (lvl - 1) * max(1, (hd_max // 2 + 1) + con_mod))
                sheet["class_name"] = cls_name
                sheet["background"] = self.d5_bg.currentText()
                sheet["level"] = lvl
                sheet["prof_bonus"] = 2 + (lvl - 1) // 4
                sheet["abilities"] = ab
                sheet["hp_cur"] = hp_tot
                sheet["hp_max"] = hp_tot
                sheet["ac"] = 10 + (ab["dex"] - 10) // 2
                sheet["equipment"] = ", ".join(cobj.get("starting_gear", []))

            elif layout == "opr":
                units = rprof.get("character_options", {}).get("unit_types", [])
                uobj = next((u for u in units if u.get("name") == self.opr_preset.currentText()), {})
                sheet["preset"] = self.opr_preset.currentText()
                sheet["quality"] = self.opr_qua.value()
                sheet["defense"] = self.opr_def.value()
                sheet["tough"] = self.opr_tgh.value()
                sheet["models_cur"] = self.opr_models.value()
                sheet["models_max"] = self.opr_models.value()
                if uobj.get("weapons"):
                    sheet["weapons"] = [dict(wp) for wp in uobj["weapons"]]
                if uobj.get("special"):
                    sheet["special"] = str(uobj["special"])

            elif layout == "pf2e":
                ancs = rprof.get("character_options", {}).get("ancestries", [])
                clss = rprof.get("character_options", {}).get("classes", [])
                aobj = next((x for x in ancs if x.get("name") == self.pf_anc.currentText()), {"hp": 8, "speed": 25})
                cobj = next((x for x in clss if x.get("name") == self.pf_cls.currentText()), {"hp_per_lvl": 10})
                lvl = self.pf_lvl.value()
                ab = {k: sp.value() for k, sp in self.pf_spins.items()}
                hp_tot = max(1, int(aobj.get("hp", 8)) + lvl * (int(cobj.get("hp_per_lvl", 10)) + ab["con"]))
                sheet["ancestry"] = self.pf_anc.currentText()
                sheet["class_name"] = self.pf_cls.currentText()
                sheet["level"] = lvl
                sheet["abilities"] = ab
                sheet["hp_cur"] = hp_tot
                sheet["hp_max"] = hp_tot
                sheet["speed"] = int(aobj.get("speed", 25))
                sheet["equipment"] = ", ".join(cobj.get("starting_gear", []))

            elif layout == "brp":
                occs = rprof.get("character_options", {}).get("occupations", [])
                oobj = next((o for o in occs if o.get("name") == self.brp_occ.currentText()), {})
                chars = {k: sp.value() for k, sp in self.brp_spins.items()}
                hp_m = max(1, (chars["con"] + chars["siz"]) // 10)
                mp_m = max(1, chars["pow"] // 5)
                sheet["occupation"] = self.brp_occ.currentText()
                sheet["characteristics"] = chars
                sheet["hp_cur"] = hp_m
                sheet["hp_max"] = hp_m
                sheet["mp_cur"] = mp_m
                sheet["mp_max"] = mp_m
                sheet["sanity"] = chars["pow"]
                sheet["luck"] = (random.randint(1, 6) + random.randint(1, 6) + random.randint(1, 6)) * 5
                sheet["equipment"] = ", ".join(oobj.get("starting_gear", []))

            else:
                sheet["role"] = self.gen_role.text().strip() or "Hero"
                sheet["hp_cur"] = self.gen_hp.value()
                sheet["hp_max"] = self.gen_hp.value()

        self.result_record = {
            "name": name,
            "initials": initials,
            "color": self._token_color.name(),
            "image_path": self._image_path,
            "ruleset": sys_name,
            "layout": layout,
            "approved": (self.created_by == "dm"),
            "created_by": self.created_by,
            "sheet": sheet,
        }
        self.spawn_after = bool(spawn)
        self.accept()


# ----------------------------------------------------------------------------- Shared Remote/Local Builders

CONTAGION_BACKPACK_PRESETS = (
    (False, "None", 4, 4),
    (True, "Small Daypack (3×3)", 3, 3),
    (True, "Hiking Pack (4×4)", 4, 4),
    (True, "Military Ruck (6×4 · Brawn +1)", 6, 4),
)

_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def serialize_creator_options(ruleset_manager) -> dict:
    """Return compact JSON-serializable character creation metadata for all loaded TTRPG systems."""
    systems = list(ruleset_manager.get_available_systems())
    active = ruleset_manager.active_ruleset_name or (systems[0] if systems else "Contagion")
    sys_entries = []
    for sys_name in systems:
        rprof = ruleset_manager.loaded_profiles.get(sys_name) or {}
        layout = resolve_layout_key(sys_name, rprof)
        opts = rprof.get("character_options") or {}
        clean_opts = {}
        if layout == "contagion":
            clean_opts["jobs"] = [
                {
                    "name": str(j.get("name", "")),
                    "bonus": str(j.get("bonus", "")),
                    "primary_stats": list(j.get("primary_stats") or []),
                    "tier_locations": list(j.get("tier_locations") or []),
                    "tier_gear": [list(g) for g in (j.get("tier_gear") or [])],
                    "starting_gear": list(j.get("starting_gear") or []),
                }
                for j in (opts.get("jobs") or [])
            ]
            clean_opts["backpacks"] = [p[1] for p in CONTAGION_BACKPACK_PRESETS]
        elif layout == "dnd5e":
            clean_opts["classes"] = [
                {
                    "name": str(c.get("name", "")),
                    "hit_die": str(c.get("hit_die", "d10")),
                    "starting_gear": list(c.get("starting_gear") or []),
                }
                for c in (opts.get("classes") or [])
            ]
            clean_opts["backgrounds"] = [str(b.get("name", "")) for b in (opts.get("backgrounds") or [])]
        elif layout == "opr":
            clean_opts["unit_types"] = [
                {
                    "name": str(u.get("name", "")),
                    "quality": int(u.get("quality", 4) or 4),
                    "defense": int(u.get("defense", 4) or 4),
                    "tough": int(u.get("tough", 1) or 1),
                    "models": int(u.get("models", 5) or 5),
                }
                for u in (opts.get("unit_types") or [])
            ]
        elif layout == "pf2e":
            clean_opts["ancestries"] = [
                {
                    "name": str(a.get("name", "")),
                    "hp": int(a.get("hp", 8) or 8),
                    "speed": int(a.get("speed", 25) or 25),
                }
                for a in (opts.get("ancestries") or [])
            ]
            clean_opts["classes"] = [
                {
                    "name": str(c.get("name", "")),
                    "hp_per_lvl": int(c.get("hp_per_lvl", 10) or 10),
                    "starting_gear": list(c.get("starting_gear") or []),
                }
                for c in (opts.get("classes") or [])
            ]
        elif layout == "brp":
            clean_opts["occupations"] = [
                {
                    "name": str(o.get("name", "")),
                    "starting_gear": list(o.get("starting_gear") or []),
                }
                for o in (opts.get("occupations") or [])
            ]
        sys_entries.append({
            "name": sys_name,
            "layout": layout,
            "options": clean_opts,
        })
    return {
        "active_system": active,
        "systems": sys_entries,
    }


def _clamp_int(val, lo: int, hi: int, default: int) -> int:
    try:
        return max(lo, min(hi, int(val)))
    except (TypeError, ValueError):
        return default


def build_character_record_from_payload(payload: dict, ruleset_manager, created_by: str = "player") -> dict:
    """Build a complete, validated CharacterLibrary record from a web/remote player submission."""
    data = payload if isinstance(payload, dict) else {}
    systems = list(ruleset_manager.get_available_systems())
    req_sys = str(data.get("ruleset") or "").strip()
    sys_name = req_sys if req_sys in systems else (ruleset_manager.active_ruleset_name or (systems[0] if systems else "Contagion"))
    rprof = ruleset_manager.loaded_profiles.get(sys_name) or {}
    layout = resolve_layout_key(sys_name, rprof)

    name = str(data.get("name") or "").strip()[:48] or f"New {layout.upper()} Character"
    initials = str(data.get("initials") or "").strip()[:3] or auto_initials(name)
    raw_col = str(data.get("color") or "#3b82f6").strip()
    color = raw_col if _HEX_COLOR_RE.match(raw_col) else "#3b82f6"
    is_blank = (str(data.get("mode") or "guided").strip().lower() == "blank")

    sheet = make_default_sheet(layout, {"name": name}, name, rprof)
    sheet["concept"] = name
    opts = rprof.get("character_options") or {}

    if not is_blank:
        if layout == "contagion":
            jobs = opts.get("jobs") or []
            req_job = str(data.get("job") or "").strip()
            jobj = next((j for j in jobs if j.get("name") == req_job), jobs[0] if jobs else {})
            t_idx = _clamp_int(data.get("tier_index", 1), 0, 3, 1)
            sheet["job"] = jobj.get("name", req_job or "Survivor")
            sheet["job_perk"] = jobj.get("bonus", "")
            sheet["starting_tier"] = t_idx + 1
            raw_stats = data.get("stats") if isinstance(data.get("stats"), dict) else {}
            prim = set(jobj.get("primary_stats") or [])
            stats = {
                k: _clamp_int(raw_stats.get(k, 3 if k in prim else 1), 0, 4, 1)
                for k in ("brawn", "agility", "wits", "grit")
            }
            sheet["stats"] = stats
            sheet["hp_cur"] = 10 + 2 * stats["brawn"]

            t_gear = jobj.get("tier_gear") or []
            gear_list = t_gear[t_idx] if t_idx < len(t_gear) else (jobj.get("starting_gear") or [])
            t_cond = ("Damaged", "Worn", "Pristine", "Pristine")[t_idx]
            gitems = []
            cols = int((sheet.get("grid") or {}).get("cols", 6))
            rows = int((sheet.get("grid") or {}).get("rows", 4))
            for idx_g, g in enumerate(gear_list):
                nm, iw, ih = parse_gear_item(str(g))
                pos = find_free_slot(gitems, cols, rows, iw, ih)
                if pos is not None:
                    gitems.append({
                        "name": nm, "x": pos[0], "y": pos[1], "w": iw, "h": ih,
                        "condition": t_cond, "color": ITEM_PALETTE[idx_g % len(ITEM_PALETTE)],
                    })
            sheet["grid"]["items"] = gitems

            p_idx = _clamp_int(data.get("backpack_index", 0), 0, len(CONTAGION_BACKPACK_PRESETS) - 1, 0)
            en, pname, pc, pr = CONTAGION_BACKPACK_PRESETS[p_idx]
            sheet["backpack"] = {"enabled": en, "preset": pname, "cols": pc, "rows": pr, "items": []}

        elif layout == "dnd5e":
            classes = opts.get("classes") or []
            req_cls = str(data.get("class_name") or "").strip()
            cobj = next((c for c in classes if c.get("name") == req_cls), classes[0] if classes else {})
            cls_name = cobj.get("name", req_cls or "Fighter")
            lvl = _clamp_int(data.get("level", 1), 1, 20, 1)
            raw_ab = data.get("abilities") if isinstance(data.get("abilities"), dict) else {}
            std = {"str": 15, "dex": 14, "con": 13, "int": 12, "wis": 10, "cha": 8}
            ab = {k: _clamp_int(raw_ab.get(k, std[k]), 3, 20, std[k]) for k in std}
            con_mod = (ab["con"] - 10) // 2
            hd_max = _clamp_int(str(cobj.get("hit_die", "d10")).replace("d", ""), 4, 12, 10)
            hp_tot = max(1, hd_max + con_mod + (lvl - 1) * max(1, (hd_max // 2 + 1) + con_mod))
            sheet["class_name"] = cls_name
            sheet["background"] = str(data.get("background") or "Folk Hero").strip()[:40]
            sheet["level"] = lvl
            sheet["prof_bonus"] = 2 + (lvl - 1) // 4
            sheet["abilities"] = ab
            sheet["hp_cur"] = hp_tot
            sheet["hp_max"] = hp_tot
            sheet["ac"] = 10 + (ab["dex"] - 10) // 2
            sheet["equipment"] = ", ".join(cobj.get("starting_gear") or [])

        elif layout == "opr":
            units = opts.get("unit_types") or []
            req_preset = str(data.get("preset") or "").strip()
            uobj = next((u for u in units if u.get("name") == req_preset), units[0] if units else {})
            sheet["preset"] = uobj.get("name", req_preset or "Unit")
            sheet["quality"] = _clamp_int(data.get("quality", uobj.get("quality", 4)), 2, 6, 4)
            sheet["defense"] = _clamp_int(data.get("defense", uobj.get("defense", 4)), 2, 6, 4)
            sheet["tough"] = _clamp_int(data.get("tough", uobj.get("tough", 1)), 1, 24, 1)
            models = _clamp_int(data.get("models", uobj.get("models", 5)), 1, 30, 5)
            sheet["models_cur"] = models
            sheet["models_max"] = models
            if uobj.get("weapons"):
                sheet["weapons"] = [dict(wp) for wp in uobj["weapons"]]
            if uobj.get("special"):
                sheet["special"] = str(uobj["special"])

        elif layout == "pf2e":
            ancs = opts.get("ancestries") or []
            clss = opts.get("classes") or []
            req_anc = str(data.get("ancestry") or "").strip()
            req_cls = str(data.get("class_name") or "").strip()
            aobj = next((x for x in ancs if x.get("name") == req_anc), ancs[0] if ancs else {"name": "Human", "hp": 8, "speed": 25})
            cobj = next((x for x in clss if x.get("name") == req_cls), clss[0] if clss else {"name": "Fighter", "hp_per_lvl": 10})
            lvl = _clamp_int(data.get("level", 1), 1, 20, 1)
            raw_ab = data.get("abilities") if isinstance(data.get("abilities"), dict) else {}
            defs = {"str": 3, "dex": 1, "con": 1, "int": 0, "wis": 1, "cha": 0}
            ab = {k: _clamp_int(raw_ab.get(k, defs[k]), -1, 5, defs[k]) for k in defs}
            hp_tot = max(1, int(aobj.get("hp", 8)) + lvl * (int(cobj.get("hp_per_lvl", 10)) + ab["con"]))
            sheet["ancestry"] = aobj.get("name", "Human")
            sheet["class_name"] = cobj.get("name", "Fighter")
            sheet["level"] = lvl
            sheet["abilities"] = ab
            sheet["hp_cur"] = hp_tot
            sheet["hp_max"] = hp_tot
            sheet["speed"] = int(aobj.get("speed", 25))
            sheet["equipment"] = ", ".join(cobj.get("starting_gear") or [])

        elif layout == "brp":
            occs = opts.get("occupations") or []
            req_occ = str(data.get("occupation") or "").strip()
            oobj = next((o for o in occs if o.get("name") == req_occ), occs[0] if occs else {})
            raw_ch = data.get("characteristics") if isinstance(data.get("characteristics"), dict) else {}
            defs = {"str": 50, "con": 50, "siz": 55, "dex": 55, "app": 50, "int": 60, "pow": 55, "edu": 65}
            chars = {k: _clamp_int(raw_ch.get(k, defs[k]), 15, 95, defs[k]) for k in defs}
            hp_m = max(1, (chars["con"] + chars["siz"]) // 10)
            mp_m = max(1, chars["pow"] // 5)
            sheet["occupation"] = oobj.get("name", req_occ or "Investigator")
            sheet["characteristics"] = chars
            sheet["hp_cur"] = hp_m
            sheet["hp_max"] = hp_m
            sheet["mp_cur"] = mp_m
            sheet["mp_max"] = mp_m
            sheet["sanity"] = chars["pow"]
            sheet["luck"] = (random.randint(1, 6) + random.randint(1, 6) + random.randint(1, 6)) * 5
            sheet["equipment"] = ", ".join(oobj.get("starting_gear") or [])

        else:
            sheet["role"] = str(data.get("role") or "Hero / Unit").strip()[:40] or "Hero / Unit"
            hp_v = _clamp_int(data.get("hp_max", 10), 1, 999, 10)
            sheet["hp_cur"] = hp_v
            sheet["hp_max"] = hp_v

    return {
        "name": name,
        "initials": initials,
        "color": color,
        "image_path": "",
        "ruleset": sys_name,
        "layout": layout,
        "approved": (created_by == "dm"),
        "created_by": str(created_by or "player"),
        "sheet": sheet,
    }

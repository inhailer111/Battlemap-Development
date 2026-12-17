import random
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QFrame, QGridLayout, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QProgressBar, QPushButton, QSpinBox, QTextEdit, QVBoxLayout, QWidget,
)
from core.clock_dice import CONTAGION_WEAPON_CLASSES
from ui_docks.sheets.base import (
    BoxTrackWidget, GridInventoryWidget, ITEM_PALETTE,
    find_free_slot, parse_gear_item,
)


def default_sheet(token_profile: dict, token_name: str, ruleset_profile: dict) -> dict:
    schema = (ruleset_profile or {}).get("character_sheet", {})
    jobs = (ruleset_profile or {}).get("character_options", {}).get("jobs", [])
    job_name = (token_profile or {}).get("name") or (jobs[0]["name"] if jobs else "Survivor")
    job_obj = next((j for j in jobs if j.get("name") == job_name), jobs[0] if jobs else {})
    inv_cfg = schema.get("inventory_grid", {})
    cols = int(inv_cfg.get("cols", 7))
    rows = int(inv_cfg.get("rows", 7))
    items = []
    for idx, g in enumerate(job_obj.get("starting_gear", [])):
        nm, iw, ih = parse_gear_item(str(g))
        pos = find_free_slot(items, cols, rows, iw, ih)
        if pos is not None:
            items.append({
                "name": nm, "x": pos[0], "y": pos[1], "w": iw, "h": ih,
                "condition": "Worn", "color": ITEM_PALETTE[idx % len(ITEM_PALETTE)],
            })
    return {
        "_layout": "contagion",
        "concept": token_name or "Survivor",
        "job": job_obj.get("name", job_name),
        "job_perk": job_obj.get("bonus", ""),
        "starting_tier": 2,
        "stats": {"brawn": 1, "agility": 1, "wits": 1, "grit": 1},
        "hp_cur": 12,
        "wound_state": "Healthy",
        "infection": 0,
        "exhaustion": 0,
        "stress": 0,
        "ailments": [],
        "primary_weapon": "",
        "primary_class": "Heavy Melee (2H)",
        "primary_mod": 0,
        "sidearm_weapon": "",
        "sidearm_class": "Pistols / Small Cal",
        "sidearm_mod": 0,
        "armor": "",
        "ammo": {"9mm": 12, "shells": 6, "rifle": 10, "arrows": 6},
        "grid": {"cols": cols, "rows": rows, "items": items},
        "backpack": {
            "enabled": False,
            "preset": "None",
            "cols": int(inv_cfg.get("backpack_cols", 4)),
            "rows": int(inv_cfg.get("backpack_rows", 4)),
            "items": [],
        },
        "notes": "",
    }


def build_sheet_widget(host, s: dict, rprof: dict) -> QWidget:
    w = QWidget()
    lay = QVBoxLayout(w)
    lay.setContentsMargins(8, 8, 8, 12)
    lay.setSpacing(10)

    # ---- Header: Concept + Job + Starting Tier + Origin
    gb_id = QGroupBox("Survivor Profile (Contagion)")
    f_id = QFormLayout(gb_id)
    f_id.setSpacing(6)

    ed_name = QLineEdit(str(s.get("concept", "")))
    ed_name.textChanged.connect(lambda v: (s.__setitem__("concept", v), host._notify_dirty()))
    f_id.addRow("Name", ed_name)

    jobs = (rprof or {}).get("character_options", {}).get("jobs", [])
    cb_job = QComboBox()
    job_names = [j.get("name", "") for j in jobs] or ["Survivor"]
    cb_job.addItems(job_names)
    if s.get("job") in job_names:
        cb_job.setCurrentText(s["job"])

    lbl_perk = QLabel(str(s.get("job_perk", "")))
    lbl_perk.setWordWrap(True)
    lbl_perk.setStyleSheet("color:#93c5fd; font-size:11px;")

    lbl_loc = QLabel()
    lbl_loc.setStyleSheet("color:#fbbf24; font-size:11px; font-weight:bold;")

    def _current_job_obj():
        return next((j for j in jobs if j.get("name") == cb_job.currentText()), jobs[0] if jobs else None)

    def _sync_job_loc():
        jobj = _current_job_obj()
        t_idx = max(0, min(3, int(s.get("starting_tier", 2)) - 1))
        if jobj:
            s["job_perk"] = jobj.get("bonus", "")
            lbl_perk.setText(s["job_perk"])
            locs = jobj.get("tier_locations", [])
            loc_name = locs[t_idx] if t_idx < len(locs) else "Unknown"
            pstats = [ps.capitalize() for ps in jobj.get("primary_stats", [])]
            ps_tag = f"  ·  Primary: {' / '.join(pstats)}" if pstats else ""
            lbl_loc.setText(f"Start: {loc_name}{ps_tag}")
        else:
            lbl_loc.setText("")

    cb_job.currentTextChanged.connect(lambda jname: (s.__setitem__("job", jname), _sync_job_loc(), host._notify_dirty()))
    f_id.addRow("Job", cb_job)
    f_id.addRow("Perk", lbl_perk)

    tiers = (rprof or {}).get("character_sheet", {}).get("starting_tiers", [])
    tier_row = QHBoxLayout()
    cb_tier = QComboBox()
    tier_labels = [f"Tier {t['tier']}: {t['name']}" for t in tiers] or [
        "Tier 1: Poor", "Tier 2: Standard", "Tier 3: Prepared", "Tier 4: Specialist"
    ]
    cb_tier.addItems(tier_labels)
    cb_tier.setCurrentIndex(max(0, min(len(tier_labels) - 1, int(s.get("starting_tier", 2)) - 1)))
    cb_tier.currentIndexChanged.connect(lambda i: (s.__setitem__("starting_tier", i + 1), _sync_job_loc(), host._notify_dirty()))
    b_roll_tier = QPushButton("Roll Tier")
    b_roll_tier.setMinimumWidth(84)

    def _roll_tier():
        r = random.randint(1, 4)
        cb_tier.setCurrentIndex(r - 1)
        jobj = _current_job_obj()
        locs = (jobj or {}).get("tier_locations", [])
        loc_str = f" @ {locs[r - 1]}" if r - 1 < len(locs) else ""
        host.rollRequested.emit("1d4", f"{host._char_label()} Tier ({tier_labels[r - 1]}{loc_str})")

    b_roll_tier.clicked.connect(_roll_tier)
    tier_row.addWidget(cb_tier, 1)
    tier_row.addWidget(b_roll_tier)
    f_id.addRow("Tier", tier_row)
    f_id.addRow("Origin", lbl_loc)
    _sync_job_loc()
    lay.addWidget(gb_id)

    # ---- Core Stats (2x2 Interactive Cards — compact, scannable, zero overflow!)
    gb_stats = QGroupBox("Core Stats (Tap to Roll d20 + Stat)")
    grid_st = QGridLayout(gb_stats)
    grid_st.setSpacing(7)
    stats = s.setdefault("stats", {"brawn": 1, "agility": 1, "wits": 1, "grit": 1})

    lbl_hp_max = QLabel()
    lbl_move = QLabel()
    sp_hp_cur = QSpinBox()
    hp_bar = QProgressBar()
    hp_bar.setTextVisible(False)
    hp_bar.setFixedHeight(8)

    def _sync_hp_bar():
        mx = max(1, hp_bar.maximum())
        cur = max(0, min(mx, sp_hp_cur.value()))
        hp_bar.setValue(cur)
        pct = cur / mx
        col = "#22c55e" if pct > 0.5 else ("#f59e0b" if pct > 0.25 else "#ef4444")
        hp_bar.setStyleSheet(
            f"QProgressBar {{ background:#0b101b; border:1px solid #25334d; border-radius:4px; }}"
            f"QProgressBar::chunk {{ background:{col}; border-radius:3px; }}"
        )

    def _sync_derived():
        br = int(stats.get("brawn", 1))
        ag = int(stats.get("agility", 1))
        exh = int(s.get("exhaustion", 0))
        inf = int(s.get("infection", 0))
        ailments = set(s.get("ailments") or [])
        base_hp = max(1, 10 + 2 * br - (3 if "Poisoned" in ailments else 0))
        max_hp = max(1, base_hp // 2) if exh >= 3 else base_hp
        hp_flags = []
        if "Poisoned" in ailments:
            hp_flags.append("-3 Poison")
        if exh >= 3:
            hp_flags.append("Halved")
        hp_note = f" ({', '.join(hp_flags)})" if hp_flags else ""
        lbl_hp_max.setText(f"/ {max_hp}{hp_note}")
        sp_hp_cur.setRange(0, max(30, max_hp + 10))
        hp_bar.setRange(0, max_hp)
        _sync_hp_bar()

        if "Grappled" in ailments:
            lbl_move.setText("Move: 0 sq")
        else:
            mv = 2 if "Broken Leg" in ailments else (5 + (ag // 2))
            if s.get("wound_state") == "Wounded (-2)":
                mv -= 1
            if exh >= 2:
                mv -= 1
            if inf >= 5:
                mv = max(1, mv // 2)
            mv = max(1, mv)
            no_sprint = " · No Sprint" if ("Broken Leg" in ailments or exh >= 2 or inf >= 5) else ""
            lbl_move.setText(f"Move: {mv} sq ({mv * 5} ft{no_sprint})")

    for idx_st, (key, title, hint) in enumerate((
        ("brawn", "Brawn", "Melee · Carry"),
        ("agility", "Agility", "Ranged · Init"),
        ("wits", "Wits", "Craft · Tech"),
        ("grit", "Grit", "Panic · Resist"),
    )):
        card = QFrame()
        card.setStyleSheet(
            "QFrame { background:#111827; border:1px solid #26344f; border-radius:8px; }"
        )
        cl = QVBoxLayout(card)
        cl.setContentsMargins(8, 7, 8, 7)
        cl.setSpacing(5)

        hdr = QLabel(f"<b>{title}</b> <span style='color:#64748b; font-size:10px;'>{hint}</span>")
        hdr.setStyleSheet("border:none; background:transparent;")
        cl.addWidget(hdr)

        ctrl = QHBoxLayout()
        ctrl.setSpacing(6)
        sp = QSpinBox()
        sp.setRange(-3, 8)
        sp.setValue(int(stats.get(key, 1)))
        sp.setPrefix("+" if sp.value() >= 0 else "")
        sp.setFixedWidth(58)

        def _make_stat_cb(k, spin):
            def _cb(val):
                spin.setPrefix("+" if val >= 0 else "")
                stats[k] = val
                _sync_derived()
                host._notify_dirty()
            return _cb

        sp.valueChanged.connect(_make_stat_cb(key, sp))
        b_roll = QPushButton("Roll d20")
        b_roll.setCursor(Qt.PointingHandCursor)
        b_roll.setStyleSheet(
            "QPushButton { background:#1c2d4a; border:1px solid #3b82f6; color:#dbeafe; "
            "border-radius:6px; padding:4px 8px; font-size:11px; font-weight:700; }"
            "QPushButton:hover { background:#2563eb; color:#ffffff; }"
        )

        def _make_roll_cb(k, t):
            def _rcb():
                mod = int(stats.get(k, 0))
                pen = 0
                if s.get("wound_state") == "Wounded (-2)" and k in ("brawn", "agility"):
                    pen -= 2
                if int(s.get("exhaustion", 0)) >= 1 and k in ("agility", "wits"):
                    pen -= 1
                if int(s.get("infection", 0)) in (3, 4) and k in ("brawn", "agility"):
                    pen -= 1
                tot_mod = mod + pen
                expr = f"1d20{tot_mod:+d}" if tot_mod != 0 else "1d20"
                note = f" (pen {pen:+d})" if pen else ""
                host.rollRequested.emit(expr, f"{host._char_label()} · {t}{note}")
            return _rcb

        b_roll.clicked.connect(_make_roll_cb(key, title))
        ctrl.addWidget(sp)
        ctrl.addWidget(b_roll, 1)
        cl.addLayout(ctrl)
        grid_st.addWidget(card, idx_st // 2, idx_st % 2)
    lay.addWidget(gb_stats)

    # ---- Health, Wound, Infection, Exhaustion & Stress (zero horizontal clipping!)
    gb_vit = QGroupBox("Health, Infection, Exhaustion && Stress")
    v_vit = QVBoxLayout(gb_vit)
    v_vit.setSpacing(8)

    # Visual HP gauge + controls
    v_vit.addWidget(hp_bar)
    hp_row = QHBoxLayout()
    hp_row.setSpacing(5)
    lbl_hp_tag = QLabel("<b>HP</b>")
    sp_hp_cur.setValue(int(s.get("hp_cur", 12)))
    sp_hp_cur.setFixedWidth(56)
    sp_hp_cur.valueChanged.connect(lambda v: (s.__setitem__("hp_cur", v), _sync_hp_bar(), host._notify_dirty()))
    b_dmg = QPushButton("−1")
    b_dmg.setFixedWidth(30)
    b_dmg.setStyleSheet("padding:3px;")
    b_dmg.clicked.connect(lambda: sp_hp_cur.setValue(max(0, sp_hp_cur.value() - 1)))
    b_heal = QPushButton("+1")
    b_heal.setFixedWidth(30)
    b_heal.setStyleSheet("padding:3px;")
    b_heal.clicked.connect(lambda: sp_hp_cur.setValue(sp_hp_cur.value() + 1))
    lbl_hp_max.setStyleSheet("color:#94a3b8; font-weight:700; font-size:11px;")
    lbl_move.setStyleSheet(
        "background:#16233a; color:#93c5fd; border:1px solid #2b4470; "
        "border-radius:5px; padding:2px 7px; font-weight:700; font-size:11px;"
    )
    hp_row.addWidget(lbl_hp_tag)
    hp_row.addWidget(b_dmg)
    hp_row.addWidget(sp_hp_cur)
    hp_row.addWidget(b_heal)
    hp_row.addWidget(lbl_hp_max)
    hp_row.addStretch()
    hp_row.addWidget(lbl_move)
    v_vit.addLayout(hp_row)

    f_vit = QFormLayout()
    f_vit.setSpacing(7)
    v_vit.addLayout(f_vit)

    cb_wound = QComboBox()
    cb_wound.addItems(["Healthy", "Wounded (-2)", "Critical / Bleeding Out"])
    if s.get("wound_state") in ("Healthy", "Wounded (-2)", "Critical / Bleeding Out"):
        cb_wound.setCurrentText(s["wound_state"])
    cb_wound.currentTextChanged.connect(lambda v: (s.__setitem__("wound_state", v), _sync_derived(), host._notify_dirty()))
    f_vit.addRow("Wounds", cb_wound)

    trk_inf = BoxTrackWidget(6, int(s.get("infection", 0)), "#a855f7", ["1", "2", "3", "4", "5", "6!"])
    lbl_inf_stage = QLabel()
    lbl_inf_stage.setWordWrap(True)
    lbl_inf_stage.setStyleSheet("color:#d8b4fe; font-size:11px;")

    def _inf_desc(v: int) -> str:
        if v <= 0:
            return "Clean (Uninfected)"
        if v <= 2:
            return "Exposed (Cold sweats)"
        if v <= 4:
            return "Symptomatic (-2 Ranged)"
        if v == 5:
            return "Terminal (Move Halved!)"
        return "TURNED (Reanimates next turn!)"

    lbl_inf_stage.setText(_inf_desc(int(s.get("infection", 0))))
    trk_inf.valueChanged.connect(lambda v: (s.__setitem__("infection", v), lbl_inf_stage.setText(_inf_desc(v)), _sync_derived(), host._notify_dirty()))
    b_grit_inf = QPushButton("Roll Grit (11+)")
    b_grit_inf.setCursor(Qt.PointingHandCursor)
    b_grit_inf.setToolTip("Roll d20 + Grit (11+ resists infection fever)")
    b_grit_inf.setStyleSheet(
        "QPushButton { background:#4c1d95; border:1px solid #a855f7; color:#f3e8ff; "
        "border-radius:6px; padding:3px 9px; font-size:11px; font-weight:700; }"
        "QPushButton:hover { background:#6d28d9; }"
    )
    b_grit_inf.clicked.connect(lambda: host.rollRequested.emit(
        f"1d20{int(stats.get('grit', 0)):+d}" if int(stats.get("grit", 0)) != 0 else "1d20",
        f"{host._char_label()} · Infection Resistance (Grit 11+)",
    ))
    inf_sub = QHBoxLayout()
    inf_sub.setSpacing(6)
    inf_sub.addWidget(lbl_inf_stage, 1)
    inf_sub.addWidget(b_grit_inf)
    inf_wrap = QVBoxLayout()
    inf_wrap.setSpacing(4)
    inf_wrap.addWidget(trk_inf)
    inf_wrap.addLayout(inf_sub)
    f_vit.addRow("Infection", inf_wrap)

    lbl_exh_state = QLabel()
    lbl_exh_state.setStyleSheet("color:#fbbf24; font-size:11px;")
    exh_desc = [
        "Fresh (No penalty)",
        "Fatigued (-1 Agility & Wits)",
        "Exhausted (-1 sq Move, No Sprint)",
        "Debilitated (Disadv All, Max HP Halved)",
        "COLLAPSE (Unconscious until 6h rest)",
    ]
    trk_exh = BoxTrackWidget(4, int(s.get("exhaustion", 0)), "#f59e0b", ["1", "2", "3", "4"])

    def _on_exh(v):
        s["exhaustion"] = v
        lbl_exh_state.setText(exh_desc[min(4, max(0, v))])
        _sync_derived()
        host._notify_dirty()

    trk_exh.valueChanged.connect(_on_exh)
    lbl_exh_state.setText(exh_desc[min(4, max(0, int(s.get("exhaustion", 0))))])
    exh_wrap = QVBoxLayout()
    exh_wrap.setSpacing(2)
    exh_wrap.addWidget(trk_exh)
    exh_wrap.addWidget(lbl_exh_state)
    f_vit.addRow("Exhaustion", exh_wrap)

    stress_row = QHBoxLayout()
    sp_stress = QSpinBox()
    sp_stress.setRange(0, 10)
    sp_stress.setValue(int(s.get("stress", 0)))
    sp_stress.setFixedWidth(56)
    lbl_stress = QLabel()

    def _stress_tag(val):
        if val <= 3:
            return "<span style='color:#22c55e;'>Stable</span>"
        if val <= 6:
            return "<span style='color:#eab308;'>Shaken (-1 Ranged, no complex Craft)</span>"
        if val <= 9:
            return "<span style='color:#f97316;'>Panic (Flee/Freeze on Disaster)</span>"
        return "<span style='color:#ef4444;'><b>PSYCH BREAK (Trauma Quirk -> Reset 5)</b></span>"

    lbl_stress.setText(_stress_tag(sp_stress.value()))
    sp_stress.valueChanged.connect(lambda v: (s.__setitem__("stress", v), lbl_stress.setText(_stress_tag(v)), host._notify_dirty()))
    stress_row.addWidget(sp_stress)
    stress_row.addWidget(lbl_stress, 1)
    f_vit.addRow("Stress (0–10)", stress_row)

    # Tactical Ailments (PDF pp. 11-12)
    ail_list = s.setdefault("ailments", [])
    ail_grid = QGridLayout()
    ail_grid.setSpacing(4)
    ail_defs = (
        ("Bleeding", "1 auto DMG/round or major task; Clean Bandage / Wits 11+"),
        ("Poisoned", "Disadv Brawn & Grit; Max HP -3 until cured"),
        ("Broken Arm", "No 2-handed weapons or heavy objects (Splint w/ Wits 11+)"),
        ("Broken Leg", "Base Move drops to 2 sq; no Sprint (Splint w/ Wits 11+)"),
        ("Concussed", "Acts last in initiative; no reactions for 2 rounds"),
        ("Grappled", "Move 0; no 2H ranged; Brawn/Agility 11+ to break free"),
    )
    for idx_a, (aname, atip) in enumerate(ail_defs):
        chk = QCheckBox(aname)
        chk.setToolTip(atip)
        chk.setChecked(aname in ail_list)

        def _make_ail_cb(nm):
            def _toggled(checked):
                cur = list(s.get("ailments") or [])
                if checked and nm not in cur:
                    cur.append(nm)
                elif not checked and nm in cur:
                    cur.remove(nm)
                s["ailments"] = cur
                _sync_derived()
                host._notify_dirty()
            return _toggled

        chk.toggled.connect(_make_ail_cb(aname))
        ail_grid.addWidget(chk, idx_a // 2, idx_a % 2)
    f_vit.addRow("Ailments", ail_grid)
    lay.addWidget(gb_vit)
    _sync_derived()

    # ---- Equipped Weapons & Ammo
    gb_eq = QGroupBox("Equipped Weapons && Ammo")
    v_eq = QVBoxLayout(gb_eq)
    v_eq.setSpacing(6)
    wclasses = list(CONTAGION_WEAPON_CLASSES.keys())

    for slot_key, slot_title in (("primary", "Primary"), ("sidearm", "Sidearm")):
        row1 = QHBoxLayout()
        ed_w = QLineEdit(str(s.get(f"{slot_key}_weapon", "")))
        ed_w.setPlaceholderText(f"{slot_title} weapon name...")
        ed_w.textChanged.connect(lambda v, k=f"{slot_key}_weapon": (s.__setitem__(k, v), host._notify_dirty()))
        cb_wc = QComboBox()
        cb_wc.addItems(wclasses)
        cur_wc = s.get(f"{slot_key}_class", wclasses[0])
        if cur_wc in wclasses:
            cb_wc.setCurrentText(cur_wc)
        cb_wc.currentTextChanged.connect(lambda v, k=f"{slot_key}_class": (s.__setitem__(k, v), host._notify_dirty()))
        row1.addWidget(ed_w, 1)
        row1.addWidget(cb_wc)
        v_eq.addLayout(row1)

        row2 = QHBoxLayout()
        sp_mod = QSpinBox()
        sp_mod.setRange(-3, 8)
        sp_mod.setValue(int(s.get(f"{slot_key}_mod", 0)))
        sp_mod.setPrefix("DMG +" if sp_mod.value() >= 0 else "DMG ")
        sp_mod.setFixedWidth(82)
        sp_mod.valueChanged.connect(lambda v, k=f"{slot_key}_mod", sp=sp_mod: (
            sp.setPrefix("DMG +" if v >= 0 else "DMG "), s.__setitem__(k, v), host._notify_dirty()
        ))

        def _make_hit(cb_ref, ed_ref):
            def _hit():
                wc = cb_ref.currentText()
                st_name = CONTAGION_WEAPON_CLASSES.get(wc, {}).get("stat", "Brawn")
                st_key = st_name.lower()
                mod = int(stats.get(st_key, 0))
                pen = 0
                if s.get("wound_state") == "Wounded (-2)":
                    pen -= 2
                if st_key == "agility":
                    if int(s.get("exhaustion", 0)) >= 1:
                        pen -= 1
                    if int(s.get("infection", 0)) in (3, 4):
                        pen -= 2
                    if 4 <= int(s.get("stress", 0)) <= 6:
                        pen -= 1
                else:
                    if int(s.get("infection", 0)) in (3, 4):
                        pen -= 1
                tot_mod = mod + pen
                expr = f"1d20{tot_mod:+d}" if tot_mod != 0 else "1d20"
                wnm = ed_ref.text().strip() or wc
                pnote = f", pen {pen:+d}" if pen else ""
                host.rollRequested.emit(expr, f"{host._char_label()} Hit ({wnm} · {st_name}{pnote})")
            return _hit

        def _make_dmg(cb_ref, sp_ref, ed_ref):
            def _dmg():
                wc = cb_ref.currentText()
                wnm = ed_ref.text().strip() or wc
                host.contagionDamageRequested.emit(wc, sp_ref.value(), f"{host._char_label()} DMG ({wnm})")
            return _dmg

        b_hit = QPushButton("1. Roll Hit")
        b_hit.clicked.connect(_make_hit(cb_wc, ed_w))
        b_dmg_btn = QPushButton("2. Roll DMG (d20)")
        b_dmg_btn.setStyleSheet("QPushButton { background:#7f1d1d; border-color:#ef4444; } QPushButton:hover { background:#991b1b; }")
        b_dmg_btn.clicked.connect(_make_dmg(cb_wc, sp_mod, ed_w))
        row2.addWidget(sp_mod)
        row2.addWidget(b_hit, 1)
        row2.addWidget(b_dmg_btn, 1)
        v_eq.addLayout(row2)

    ed_arm = QLineEdit(str(s.get("armor", "")))
    ed_arm.setPlaceholderText("Armor / Vest...")
    ed_arm.textChanged.connect(lambda v: (s.__setitem__("armor", v), host._notify_dirty()))
    v_eq.addWidget(ed_arm)

    ammo = s.setdefault("ammo", {"9mm": 12, "shells": 6, "rifle": 10, "arrows": 6})
    ammo_row = QHBoxLayout()
    for akey, albl in (("9mm", "9mm"), ("shells", "Shells"), ("rifle", "Rifle"), ("arrows", "Arrows")):
        al = QLabel(albl)
        al.setStyleSheet("color:#94a3b8; font-size:11px;")
        asp = QSpinBox()
        asp.setRange(0, 999)
        asp.setValue(int(ammo.get(akey, 0)))
        asp.setFixedWidth(52)
        asp.valueChanged.connect(lambda v, k=akey: (ammo.__setitem__(k, v), host._notify_dirty()))
        ammo_row.addWidget(al)
        ammo_row.addWidget(asp)
    v_eq.addLayout(ammo_row)
    lay.addWidget(gb_eq)

    # ---- Visual Configurable Grid Inventory
    gb_inv = QGroupBox("Grid Inventory (Drag to Move · Right-Click to Rotate/Remove)")
    v_inv = QVBoxLayout(gb_inv)
    v_inv.setSpacing(6)
    gdata = s.setdefault("grid", {"cols": 7, "rows": 7, "items": []})

    size_row = QHBoxLayout()
    sp_cols = QSpinBox()
    sp_cols.setRange(3, 10)
    sp_cols.setPrefix("W:")
    sp_cols.setValue(int(gdata.get("cols", 7)))
    sp_rows = QSpinBox()
    sp_rows.setRange(3, 10)
    sp_rows.setPrefix("H:")
    sp_rows.setValue(int(gdata.get("rows", 7)))
    b_load_gear = QPushButton("Load Tier Gear")
    size_row.addWidget(sp_cols)
    size_row.addWidget(sp_rows)
    size_row.addStretch()
    size_row.addWidget(b_load_gear)
    v_inv.addLayout(size_row)

    grid_w = GridInventoryWidget(gdata, cell_px=34)
    grid_w.changed.connect(host._notify_dirty)
    v_inv.addWidget(grid_w, alignment=Qt.AlignHCenter)

    def _resize_grid():
        gdata["cols"] = sp_cols.value()
        gdata["rows"] = sp_rows.value()
        grid_w.set_grid_data(gdata)
        host._notify_dirty()

    sp_cols.valueChanged.connect(_resize_grid)
    sp_rows.valueChanged.connect(_resize_grid)

    add_row = QHBoxLayout()
    ed_item = QLineEdit()
    ed_item.setPlaceholderText("Item name (e.g. Medkit)")
    sp_iw = QSpinBox()
    sp_iw.setRange(1, 7)
    sp_iw.setPrefix("W")
    sp_iw.setValue(2)
    sp_iw.setFixedWidth(50)
    sp_ih = QSpinBox()
    sp_ih.setRange(1, 7)
    sp_ih.setPrefix("H")
    sp_ih.setValue(1)
    sp_ih.setFixedWidth(50)
    b_add_it = QPushButton("+ Add")
    b_add_it.setFixedWidth(56)

    def _add_item():
        nm = ed_item.text().strip()
        if not nm:
            return
        pos = find_free_slot(gdata["items"], int(gdata["cols"]), int(gdata["rows"]), sp_iw.value(), sp_ih.value())
        if pos is None:
            return
        gdata["items"].append({
            "name": nm, "x": pos[0], "y": pos[1], "w": sp_iw.value(), "h": sp_ih.value(),
            "condition": "Pristine", "color": ITEM_PALETTE[len(gdata["items"]) % len(ITEM_PALETTE)],
        })
        ed_item.clear()
        grid_w.update()
        host._notify_dirty()

    b_add_it.clicked.connect(_add_item)
    ed_item.returnPressed.connect(_add_item)
    add_row.addWidget(ed_item, 1)
    add_row.addWidget(sp_iw)
    add_row.addWidget(sp_ih)
    add_row.addWidget(b_add_it)
    v_inv.addLayout(add_row)

    def _load_job_gear():
        jobj = _current_job_obj()
        if not jobj:
            return
        t_idx = max(0, min(3, int(s.get("starting_tier", 2)) - 1))
        t_gear = jobj.get("tier_gear", [])
        gear_list = t_gear[t_idx] if t_idx < len(t_gear) else jobj.get("starting_gear", [])
        t_cond = ("Damaged", "Worn", "Pristine", "Pristine")[t_idx]
        for g in gear_list:
            nm, iw, ih = parse_gear_item(str(g))
            pos = find_free_slot(gdata["items"], int(gdata["cols"]), int(gdata["rows"]), iw, ih)
            if pos is not None:
                gdata["items"].append({
                    "name": nm, "x": pos[0], "y": pos[1], "w": iw, "h": ih,
                    "condition": t_cond, "color": ITEM_PALETTE[len(gdata["items"]) % len(ITEM_PALETTE)],
                })
        grid_w.update()
        host._notify_dirty()

    b_load_gear.clicked.connect(_load_job_gear)

    bp = s.setdefault("backpack", {"enabled": False, "cols": 4, "rows": 4, "items": [], "preset": "None"})
    pack_presets = (rprof or {}).get("character_sheet", {}).get("pack_presets", [
        {"name": "None", "cols": 0, "rows": 0},
        {"name": "Small Daypack (3×3)", "cols": 3, "rows": 3},
        {"name": "Hiking Pack (4×4)", "cols": 4, "rows": 4},
        {"name": "Military Ruck (6×4 · Brawn +1)", "cols": 6, "rows": 4},
    ])
    bp_row = QHBoxLayout()
    bp_row.addWidget(QLabel("Backpack:"))
    cb_bp = QComboBox()
    cb_bp.addItems([pk["name"] for pk in pack_presets])
    cur_bp_name = bp.get("preset") or ("Hiking Pack (4×4)" if bp.get("enabled") else "None")
    if cur_bp_name in [pk["name"] for pk in pack_presets]:
        cb_bp.setCurrentText(cur_bp_name)
    bp_row.addWidget(cb_bp, 1)
    v_inv.addLayout(bp_row)

    bp_grid = GridInventoryWidget(bp, cell_px=34)
    bp_grid.changed.connect(host._notify_dirty)
    bp_grid.setVisible(bool(bp.get("enabled", False)))

    def _on_pack_changed(idx_p: int):
        pk = pack_presets[idx_p] if 0 <= idx_p < len(pack_presets) else pack_presets[0]
        bp["preset"] = pk["name"]
        if pk["cols"] <= 0 or pk["rows"] <= 0:
            bp["enabled"] = False
            bp_grid.setVisible(False)
        else:
            bp["enabled"] = True
            bp["cols"] = int(pk["cols"])
            bp["rows"] = int(pk["rows"])
            bp_grid.set_grid_data(bp)
            bp_grid.setVisible(True)
        host._notify_dirty()

    cb_bp.currentIndexChanged.connect(_on_pack_changed)
    v_inv.addWidget(bp_grid, alignment=Qt.AlignHCenter)
    lay.addWidget(gb_inv)

    # ---- Notes
    gb_n = QGroupBox("Active Conditions && Notes")
    vn = QVBoxLayout(gb_n)
    ed_notes = QTextEdit(str(s.get("notes", "")))
    ed_notes.setMaximumHeight(88)
    ed_notes.textChanged.connect(lambda: (s.__setitem__("notes", ed_notes.toPlainText()), host._notify_dirty()))
    vn.addWidget(ed_notes)
    lay.addWidget(gb_n)
    lay.addStretch()
    return w

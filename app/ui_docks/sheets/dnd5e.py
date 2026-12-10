from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QFrame, QGridLayout, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QPushButton, QSpinBox, QTextEdit,
    QVBoxLayout, QWidget,
)
from ui_docks.sheets.base import BoxTrackWidget


def default_sheet(token_profile: dict, token_name: str, ruleset_profile: dict) -> dict:
    classes = (ruleset_profile or {}).get("character_options", {}).get("classes", [])
    bgs = (ruleset_profile or {}).get("character_options", {}).get("backgrounds", [])
    cls_name = (token_profile or {}).get("name") or (classes[0]["name"] if classes else "Fighter")
    cls_obj = next((c for c in classes if c.get("name") == cls_name), classes[0] if classes else {})
    gear = ", ".join(cls_obj.get("starting_gear", []))
    return {
        "_layout": "dnd5e",
        "concept": token_name or "Adventurer",
        "class_name": cls_obj.get("name", cls_name),
        "background": bgs[0]["name"] if bgs else "Folk Hero",
        "level": 1,
        "prof_bonus": 2,
        "ac": 14,
        "speed": 30,
        "hp_cur": 12,
        "hp_max": 12,
        "temp_hp": 0,
        "hit_dice": f"1{cls_obj.get('hit_die', 'd10')}",
        "abilities": {"str": 14, "dex": 12, "con": 13, "int": 10, "wis": 11, "cha": 10},
        "save_profs": ["str", "con"],
        "death_success": 0,
        "death_fail": 0,
        "spell_slots": [[0, 2], [0, 0], [0, 0], [0, 0], [0, 0]],
        "attacks": [
            {"name": "Main Weapon", "bonus": "+4", "damage": "1d8+2"},
            {"name": "Ranged / Cantrip", "bonus": "+3", "damage": "1d6+1"},
        ],
        "equipment": gear,
        "features": "",
        "notes": "",
    }


def build_sheet_widget(host, s: dict, rprof: dict) -> QWidget:
    w = QWidget()
    lay = QVBoxLayout(w)
    lay.setContentsMargins(8, 8, 8, 12)
    lay.setSpacing(10)

    gb_id = QGroupBox("Character Profile (D&&D 5e)")
    f_id = QFormLayout(gb_id)
    ed_name = QLineEdit(str(s.get("concept", "")))
    ed_name.textChanged.connect(lambda v: (s.__setitem__("concept", v), host._notify_dirty()))
    f_id.addRow("Name", ed_name)

    classes = [c.get("name", "") for c in (rprof or {}).get("character_options", {}).get("classes", [])] or ["Fighter"]
    bgs = [b.get("name", "") for b in (rprof or {}).get("character_options", {}).get("backgrounds", [])] or ["Folk Hero"]
    cb_cls = QComboBox()
    cb_cls.addItems(classes)
    if s.get("class_name") in classes:
        cb_cls.setCurrentText(s["class_name"])
    cb_cls.currentTextChanged.connect(lambda v: (s.__setitem__("class_name", v), host._notify_dirty()))

    sp_lvl = QSpinBox()
    sp_lvl.setRange(1, 20)
    sp_lvl.setPrefix("Lv ")
    sp_lvl.setValue(int(s.get("level", 1)))
    sp_prof = QSpinBox()
    sp_prof.setRange(2, 6)
    sp_prof.setPrefix("Prof +")
    sp_prof.setValue(int(s.get("prof_bonus", 2)))
    sp_lvl.valueChanged.connect(lambda v: (s.__setitem__("level", v), sp_prof.setValue(2 + (v - 1) // 4), host._notify_dirty()))
    sp_prof.valueChanged.connect(lambda v: (s.__setitem__("prof_bonus", v), host._notify_dirty()))

    row_c = QHBoxLayout()
    row_c.addWidget(cb_cls, 1)
    row_c.addWidget(sp_lvl)
    row_c.addWidget(sp_prof)
    f_id.addRow("Class / Lv", row_c)

    cb_bg = QComboBox()
    cb_bg.addItems(bgs)
    if s.get("background") in bgs:
        cb_bg.setCurrentText(s["background"])
    cb_bg.currentTextChanged.connect(lambda v: (s.__setitem__("background", v), host._notify_dirty()))
    f_id.addRow("Background", cb_bg)
    lay.addWidget(gb_id)

    gb_vit = QGroupBox("Combat Vitals && Death Saves")
    gv = QGridLayout(gb_vit)
    sp_ac = QSpinBox()
    sp_ac.setRange(1, 35)
    sp_ac.setPrefix("AC ")
    sp_ac.setValue(int(s.get("ac", 14)))
    sp_ac.valueChanged.connect(lambda v: (s.__setitem__("ac", v), host._notify_dirty()))

    sp_spd = QSpinBox()
    sp_spd.setRange(0, 120)
    sp_spd.setSingleStep(5)
    sp_spd.setSuffix(" ft")
    sp_spd.setValue(int(s.get("speed", 30)))
    sp_spd.valueChanged.connect(lambda v: (s.__setitem__("speed", v), host._notify_dirty()))

    abilities = s.setdefault("abilities", {"str": 10, "dex": 10, "con": 10, "int": 10, "wis": 10, "cha": 10})
    b_init = QPushButton("Roll Init")
    b_init.clicked.connect(lambda: host.rollRequested.emit(
        f"1d20{(int(abilities.get('dex', 10)) - 10) // 2:+d}",
        f"{host._char_label()} · Initiative",
    ))
    gv.addWidget(sp_ac, 0, 0)
    gv.addWidget(sp_spd, 0, 1)
    gv.addWidget(b_init, 0, 2)

    sp_hp = QSpinBox()
    sp_hp.setRange(0, 999)
    sp_hp.setPrefix("HP ")
    sp_hp.setValue(int(s.get("hp_cur", 12)))
    sp_hp.valueChanged.connect(lambda v: (s.__setitem__("hp_cur", v), host._notify_dirty()))
    sp_hp_max = QSpinBox()
    sp_hp_max.setRange(1, 999)
    sp_hp_max.setPrefix("Max ")
    sp_hp_max.setValue(int(s.get("hp_max", 12)))
    sp_hp_max.valueChanged.connect(lambda v: (s.__setitem__("hp_max", v), host._notify_dirty()))
    sp_tmp = QSpinBox()
    sp_tmp.setRange(0, 200)
    sp_tmp.setPrefix("Tmp ")
    sp_tmp.setValue(int(s.get("temp_hp", 0)))
    sp_tmp.valueChanged.connect(lambda v: (s.__setitem__("temp_hp", v), host._notify_dirty()))
    gv.addWidget(sp_hp, 1, 0)
    gv.addWidget(sp_hp_max, 1, 1)
    gv.addWidget(sp_tmp, 1, 2)

    ds_row = QHBoxLayout()
    ds_row.addWidget(QLabel("Death Saves:"))
    trk_ds = BoxTrackWidget(3, int(s.get("death_success", 0)), "#22c55e", ["S1", "S2", "S3"])
    trk_ds.valueChanged.connect(lambda v: (s.__setitem__("death_success", v), host._notify_dirty()))
    trk_df = BoxTrackWidget(3, int(s.get("death_fail", 0)), "#ef4444", ["F1", "F2", "F3"])
    trk_df.valueChanged.connect(lambda v: (s.__setitem__("death_fail", v), host._notify_dirty()))
    ds_row.addWidget(trk_ds)
    ds_row.addWidget(trk_df)
    gv.addLayout(ds_row, 2, 0, 1, 3)
    lay.addWidget(gb_vit)

    gb_ab = QGroupBox("Ability Scores && Saving Throws")
    ga = QGridLayout(gb_ab)
    ga.setSpacing(6)
    save_profs = set(s.get("save_profs", []))

    for idx, (akey, albl) in enumerate((("str", "STR"), ("dex", "DEX"), ("con", "CON"), ("int", "INT"), ("wis", "WIS"), ("cha", "CHA"))):
        card = QFrame()
        card.setStyleSheet("QFrame { background:#161d2d; border:1px solid #2b364d; border-radius:6px; }")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(6, 5, 6, 5)
        cl.setSpacing(3)

        top_r = QHBoxLayout()
        lb_k = QLabel(f"<b>{albl}</b>")
        lb_k.setStyleSheet("border:none; color:#93c5fd;")
        sp_sc = QSpinBox()
        sp_sc.setRange(1, 30)
        sp_sc.setValue(int(abilities.get(akey, 10)))
        sp_sc.setFixedWidth(50)
        top_r.addWidget(lb_k)
        top_r.addWidget(sp_sc)
        cl.addLayout(top_r)

        mod0 = (sp_sc.value() - 10) // 2
        b_chk = QPushButton(f"Check {mod0:+d}")
        b_chk.setCursor(Qt.PointingHandCursor)
        b_sav = QPushButton(f"Save {mod0 + (sp_prof.value() if akey in save_profs else 0):+d}")
        b_sav.setCursor(Qt.PointingHandCursor)
        chk_p = QCheckBox("Prof")
        chk_p.setChecked(akey in save_profs)
        chk_p.setStyleSheet("border:none; font-size:10px; color:#94a3b8;")

        def _make_ab_sync(k, spin, bc, bs, cp):
            def _upd():
                abilities[k] = spin.value()
                m = (spin.value() - 10) // 2
                bc.setText(f"Check {m:+d}")
                if cp.isChecked():
                    save_profs.add(k)
                else:
                    save_profs.discard(k)
                s["save_profs"] = sorted(save_profs)
                sm = m + (sp_prof.value() if cp.isChecked() else 0)
                bs.setText(f"Save {sm:+d}")
                host._notify_dirty()
            return _upd

        upd_fn = _make_ab_sync(akey, sp_sc, b_chk, b_sav, chk_p)
        sp_sc.valueChanged.connect(lambda _v, fn=upd_fn: fn())
        chk_p.toggled.connect(lambda _v, fn=upd_fn: fn())

        b_chk.clicked.connect(lambda _=False, k=akey, lb=albl: host.rollRequested.emit(
            f"1d20{(int(abilities.get(k, 10)) - 10) // 2:+d}", f"{host._char_label()} · {lb} Check"
        ))
        b_sav.clicked.connect(lambda _=False, k=akey, lb=albl, cp=chk_p: host.rollRequested.emit(
            f"1d20{(int(abilities.get(k, 10)) - 10) // 2 + (sp_prof.value() if cp.isChecked() else 0):+d}",
            f"{host._char_label()} · {lb} Save"
        ))

        cl.addWidget(b_chk)
        cl.addWidget(b_sav)
        cl.addWidget(chk_p)
        ga.addWidget(card, idx // 3, idx % 3)
    lay.addWidget(gb_ab)

    gb_atk = QGroupBox("Attacks && Spells")
    va = QVBoxLayout(gb_atk)
    for atk in s.setdefault("attacks", [{"name": "Longsword", "bonus": "+4", "damage": "1d8+2"}]):
        ar = QHBoxLayout()
        ar.setSpacing(4)
        en = QLineEdit(str(atk.get("name", "")))
        en.textChanged.connect(lambda v, a=atk: (a.__setitem__("name", v), host._notify_dirty()))
        eb = QLineEdit(str(atk.get("bonus", "+0")))
        eb.setFixedWidth(40)
        eb.textChanged.connect(lambda v, a=atk: (a.__setitem__("bonus", v), host._notify_dirty()))
        ed = QLineEdit(str(atk.get("damage", "1d8")))
        ed.setFixedWidth(60)
        ed.textChanged.connect(lambda v, a=atk: (a.__setitem__("damage", v), host._notify_dirty()))
        b_a = QPushButton("Atk")
        b_a.setFixedWidth(42)
        b_a.setStyleSheet("padding:2px 4px;")
        b_a.clicked.connect(lambda _=False, a=atk: host.rollRequested.emit(
            f"1d20{a.get('bonus', '+0')}", f"{host._char_label()} · {a.get('name', 'Attack')} (Hit)"
        ))
        b_d = QPushButton("Dmg")
        b_d.setFixedWidth(44)
        b_d.setStyleSheet("padding:2px 4px;")
        b_d.clicked.connect(lambda _=False, a=atk: host.rollRequested.emit(
            str(a.get("damage", "1d8")), f"{host._char_label()} · {a.get('name', 'Attack')} (Damage)"
        ))
        ar.addWidget(en, 1)
        ar.addWidget(eb)
        ar.addWidget(b_a)
        ar.addWidget(ed)
        ar.addWidget(b_d)
        va.addLayout(ar)
    lay.addWidget(gb_atk)

    gb_sp = QGroupBox("Spell Slots (Used / Max)")
    gs = QHBoxLayout(gb_sp)
    slots = s.setdefault("spell_slots", [[0, 2], [0, 0], [0, 0], [0, 0], [0, 0]])
    for lv in range(5):
        col_l = QVBoxLayout()
        lb = QLabel(f"Lv {lv + 1}")
        lb.setAlignment(Qt.AlignCenter)
        lb.setStyleSheet("color:#c084fc; font-weight:bold; font-size:11px;")
        sp_u = QSpinBox()
        sp_u.setRange(0, 9)
        sp_u.setValue(int(slots[lv][0]))
        sp_m = QSpinBox()
        sp_m.setRange(0, 9)
        sp_m.setValue(int(slots[lv][1]))
        sp_u.valueChanged.connect(lambda v, i=lv: (slots[i].__setitem__(0, v), host._notify_dirty()))
        sp_m.valueChanged.connect(lambda v, i=lv: (slots[i].__setitem__(1, v), host._notify_dirty()))
        col_l.addWidget(lb)
        col_l.addWidget(sp_u)
        col_l.addWidget(sp_m)
        gs.addLayout(col_l)
    lay.addWidget(gb_sp)

    gb_eq = QGroupBox("Equipment, Features && Notes")
    ve = QVBoxLayout(gb_eq)
    ed_eq = QTextEdit(str(s.get("equipment", "")))
    ed_eq.setPlaceholderText("Equipment & coins...")
    ed_eq.setMaximumHeight(68)
    ed_eq.textChanged.connect(lambda: (s.__setitem__("equipment", ed_eq.toPlainText()), host._notify_dirty()))
    ed_ft = QTextEdit(str(s.get("features", "")))
    ed_ft.setPlaceholderText("Class features, traits & notes...")
    ed_ft.setMaximumHeight(82)
    ed_ft.textChanged.connect(lambda: (s.__setitem__("features", ed_ft.toPlainText()), host._notify_dirty()))
    ve.addWidget(ed_eq)
    ve.addWidget(ed_ft)
    lay.addWidget(gb_eq)
    lay.addStretch()
    return w

from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QSpinBox, QTextEdit, QVBoxLayout, QWidget,
)
from ui_docks.sheets.base import BoxTrackWidget


def default_sheet(token_profile: dict, token_name: str, ruleset_profile: dict) -> dict:
    classes = (ruleset_profile or {}).get("character_options", {}).get("classes", [])
    ancestries = (ruleset_profile or {}).get("character_options", {}).get("ancestries", [])
    c0 = classes[0] if classes else {"name": "Fighter", "hp_per_lvl": 10, "starting_gear": ["Longsword (1d8)"]}
    a0 = ancestries[0] if ancestries else {"name": "Human", "hp": 8, "speed": 25}
    hp0 = int(a0.get("hp", 8)) + int(c0.get("hp_per_lvl", 10)) + 1
    return {
        "_layout": "pf2e",
        "concept": token_name or "Hero",
        "ancestry": a0.get("name", "Human"),
        "class_name": c0.get("name", "Fighter"),
        "level": 1,
        "hero_points": 1,
        "actions_used": 0,
        "ac": 17,
        "speed": int(a0.get("speed", 25)),
        "perception_rank": "T",
        "hp_cur": hp0,
        "hp_max": hp0,
        "temp_hp": 0,
        "dying": 0,
        "wounded": 0,
        "abilities": {"str": 3, "dex": 1, "con": 1, "int": 0, "wis": 1, "cha": 0},
        "saves": {"fort": "E", "ref": "T", "will": "T"},
        "attacks": [
            {"name": "Longsword", "bonus": 7, "damage": "1d8+3", "agile": False},
            {"name": "Dagger", "bonus": 7, "damage": "1d4+3", "agile": True},
        ],
        "equipment": ", ".join(c0.get("starting_gear", [])),
        "notes": "",
    }


def build_sheet_widget(host, s: dict, rprof: dict) -> QWidget:
    w = QWidget()
    lay = QVBoxLayout(w)
    lay.setContentsMargins(8, 8, 8, 12)
    lay.setSpacing(10)

    rank_bonus = {"U": 0, "T": 2, "E": 4, "M": 6, "L": 8}

    gb_id = QGroupBox("Character Profile (Pathfinder 2e)")
    fi = QFormLayout(gb_id)
    fi.setSpacing(6)
    ed_name = QLineEdit(str(s.get("concept", "")))
    ed_name.textChanged.connect(lambda v: (s.__setitem__("concept", v), host._notify_dirty()))
    fi.addRow("Name", ed_name)

    ancestries = [a.get("name", "") for a in (rprof or {}).get("character_options", {}).get("ancestries", [])] or ["Human"]
    classes = [c.get("name", "") for c in (rprof or {}).get("character_options", {}).get("classes", [])] or ["Fighter"]
    cb_anc = QComboBox()
    cb_anc.addItems(ancestries)
    if s.get("ancestry") in ancestries:
        cb_anc.setCurrentText(s["ancestry"])
    cb_anc.currentTextChanged.connect(lambda v: (s.__setitem__("ancestry", v), host._notify_dirty()))

    cb_cls = QComboBox()
    cb_cls.addItems(classes)
    if s.get("class_name") in classes:
        cb_cls.setCurrentText(s["class_name"])
    cb_cls.currentTextChanged.connect(lambda v: (s.__setitem__("class_name", v), host._notify_dirty()))

    sp_lvl = QSpinBox()
    sp_lvl.setRange(1, 20)
    sp_lvl.setPrefix("Lv ")
    sp_lvl.setValue(int(s.get("level", 1)))

    row_ac = QHBoxLayout()
    row_ac.addWidget(cb_anc, 1)
    row_ac.addWidget(cb_cls, 1)
    row_ac.addWidget(sp_lvl)
    fi.addRow("Build", row_ac)

    trk_hp = BoxTrackWidget(3, int(s.get("hero_points", 1)), "#eab308", ["HP 1", "HP 2", "HP 3"])
    trk_hp.valueChanged.connect(lambda v: (s.__setitem__("hero_points", v), host._notify_dirty()))
    fi.addRow("Hero Pts", trk_hp)

    trk_act = BoxTrackWidget(3, int(s.get("actions_used", 0)), "#3b82f6", ["◆ 1", "◆ 2", "◆ 3"])
    trk_act.valueChanged.connect(lambda v: (s.__setitem__("actions_used", v), host._notify_dirty()))
    fi.addRow("3-Actions", trk_act)
    lay.addWidget(gb_id)

    gb_vit = QGroupBox("Combat Vitals, Dying && Wounded")
    gv = QGridLayout(gb_vit)
    gv.setSpacing(6)
    sp_ac = QSpinBox()
    sp_ac.setRange(1, 55)
    sp_ac.setPrefix("AC ")
    sp_ac.setValue(int(s.get("ac", 17)))
    sp_ac.valueChanged.connect(lambda v: (s.__setitem__("ac", v), host._notify_dirty()))

    sp_spd = QSpinBox()
    sp_spd.setRange(5, 100)
    sp_spd.setSingleStep(5)
    sp_spd.setSuffix(" ft")
    sp_spd.setValue(int(s.get("speed", 25)))
    sp_spd.valueChanged.connect(lambda v: (s.__setitem__("speed", v), host._notify_dirty()))

    abilities = s.setdefault("abilities", {"str": 2, "dex": 1, "con": 1, "int": 0, "wis": 1, "cha": 0})
    b_perc = QPushButton("Roll Perception")

    def _perc_mod():
        rk = s.get("perception_rank", "T")
        return int(abilities.get("wis", 0)) + (rank_bonus.get(rk, 2) + sp_lvl.value() if rk != "U" else 0)

    b_perc.clicked.connect(lambda: host.rollRequested.emit(
        f"1d20{_perc_mod():+d}", f"{host._char_label()} · Perception (Init)"
    ))
    gv.addWidget(sp_ac, 0, 0)
    gv.addWidget(sp_spd, 0, 1)
    gv.addWidget(b_perc, 0, 2)

    sp_cur = QSpinBox()
    sp_cur.setRange(0, 999)
    sp_cur.setPrefix("HP ")
    sp_cur.setValue(int(s.get("hp_cur", 19)))
    sp_cur.valueChanged.connect(lambda v: (s.__setitem__("hp_cur", v), host._notify_dirty()))
    sp_max = QSpinBox()
    sp_max.setRange(1, 999)
    sp_max.setPrefix("Max ")
    sp_max.setValue(int(s.get("hp_max", 19)))
    sp_max.valueChanged.connect(lambda v: (s.__setitem__("hp_max", v), host._notify_dirty()))
    sp_tmp = QSpinBox()
    sp_tmp.setRange(0, 200)
    sp_tmp.setPrefix("Tmp ")
    sp_tmp.setValue(int(s.get("temp_hp", 0)))
    sp_tmp.valueChanged.connect(lambda v: (s.__setitem__("temp_hp", v), host._notify_dirty()))
    gv.addWidget(sp_cur, 1, 0)
    gv.addWidget(sp_max, 1, 1)
    gv.addWidget(sp_tmp, 1, 2)

    dw_row = QHBoxLayout()
    dw_row.addWidget(QLabel("Dying:"))
    trk_dy = BoxTrackWidget(4, int(s.get("dying", 0)), "#ef4444", ["1", "2", "3", "4"])
    trk_dy.valueChanged.connect(lambda v: (s.__setitem__("dying", v), host._notify_dirty()))
    dw_row.addWidget(trk_dy)
    dw_row.addWidget(QLabel("Wnd:"))
    trk_wd = BoxTrackWidget(3, int(s.get("wounded", 0)), "#f97316", ["1", "2", "3"])
    trk_wd.valueChanged.connect(lambda v: (s.__setitem__("wounded", v), host._notify_dirty()))
    dw_row.addWidget(trk_wd)
    gv.addLayout(dw_row, 2, 0, 1, 3)
    lay.addWidget(gb_vit)

    gb_ab = QGroupBox("Attributes && TEML Saves")
    va = QVBoxLayout(gb_ab)
    ga = QGridLayout()
    ga.setSpacing(5)
    save_refreshers = []

    for idx, (akey, albl) in enumerate((("str", "STR"), ("dex", "DEX"), ("con", "CON"), ("int", "INT"), ("wis", "WIS"), ("cha", "CHA"))):
        sp = QSpinBox()
        sp.setRange(-2, 8)
        sp.setValue(int(abilities.get(akey, 0)))
        sp.setPrefix(f"{albl} +" if sp.value() >= 0 else f"{albl} ")
        sp.valueChanged.connect(lambda v, k=akey, lb=albl, sbox=sp: (
            sbox.setPrefix(f"{lb} +" if v >= 0 else f"{lb} "),
            abilities.__setitem__(k, v),
            [fn() for fn in save_refreshers],
            host._notify_dirty(),
        ))
        ga.addWidget(sp, idx // 3, idx % 3)
    va.addLayout(ga)

    saves = s.setdefault("saves", {"fort": "E", "ref": "T", "will": "T"})
    srow = QHBoxLayout()
    for skey, slbl, stat_k in (("fort", "Fort", "con"), ("ref", "Ref", "dex"), ("will", "Will", "wis")):
        col_s = QVBoxLayout()
        cb_r = QComboBox()
        cb_r.addItems(["U", "T", "E", "M", "L"])
        cb_r.setCurrentText(saves.get(skey, "T"))
        b_sv = QPushButton()

        def _make_sv_upd(k, lb, sk, cb, btn):
            def _u():
                rk = cb.currentText()
                saves[k] = rk
                mod = int(abilities.get(sk, 0)) + (rank_bonus[rk] + sp_lvl.value() if rk != "U" else 0)
                btn.setText(f"{lb} {mod:+d}")
            return _u

        ufn = _make_sv_upd(skey, slbl, stat_k, cb_r, b_sv)
        save_refreshers.append(ufn)
        ufn()
        cb_r.currentTextChanged.connect(lambda _v, fn=ufn: (fn(), host._notify_dirty()))
        b_sv.clicked.connect(lambda _=False, k=skey, lb=slbl, sk=stat_k: host.rollRequested.emit(
            f"1d20{int(abilities.get(sk, 0)) + (rank_bonus[saves.get(k, 'T')] + sp_lvl.value() if saves.get(k, 'T') != 'U' else 0):+d}",
            f"{host._char_label()} · {lb} Save",
        ))
        col_s.addWidget(cb_r)
        col_s.addWidget(b_sv)
        srow.addLayout(col_s)
    sp_lvl.valueChanged.connect(lambda v: (s.__setitem__("level", v), [fn() for fn in save_refreshers], host._notify_dirty()))
    va.addLayout(srow)
    lay.addWidget(gb_ab)

    gb_atk = QGroupBox("Strikes (1st / MAP -5 / MAP -10)")
    vat = QVBoxLayout(gb_atk)
    for atk in s.setdefault("attacks", [{"name": "Longsword", "bonus": 7, "damage": "1d8+3", "agile": False}]):
        r1 = QHBoxLayout()
        r1.setSpacing(4)
        en = QLineEdit(str(atk.get("name", "")))
        en.textChanged.connect(lambda v, a=atk: (a.__setitem__("name", v), host._notify_dirty()))
        sb = QSpinBox()
        sb.setRange(-5, 45)
        sb.setPrefix("+")
        sb.setFixedWidth(54)
        sb.setValue(int(atk.get("bonus", 5)))
        sb.valueChanged.connect(lambda v, a=atk: (a.__setitem__("bonus", v), host._notify_dirty()))
        ed = QLineEdit(str(atk.get("damage", "1d8+2")))
        ed.setFixedWidth(64)
        ed.textChanged.connect(lambda v, a=atk: (a.__setitem__("damage", v), host._notify_dirty()))
        r1.addWidget(en, 1)
        r1.addWidget(sb)
        r1.addWidget(ed)
        vat.addLayout(r1)

        r2 = QHBoxLayout()
        r2.setSpacing(4)
        step = 4 if atk.get("agile") else 5
        for idx_m, m_pen in enumerate((0, -step, -step * 2)):
            lbl_m = "1st Strike" if idx_m == 0 else (f"2nd ({m_pen})" if idx_m == 1 else f"3rd ({m_pen})")
            bm = QPushButton(lbl_m)
            bm.setStyleSheet("padding:2px 4px; font-size:11px;")
            bm.clicked.connect(lambda _=False, a=atk, pen=m_pen: host.rollRequested.emit(
                f"1d20{int(a.get('bonus', 5)) + pen:+d}",
                f"{host._char_label()} · {a.get('name', 'Strike')} (MAP {pen})" if pen else f"{host._char_label()} · {a.get('name', 'Strike')}",
            ))
            r2.addWidget(bm, 1)
        bd = QPushButton("Dmg")
        bd.setFixedWidth(44)
        bd.setStyleSheet("QPushButton { background:#7f1d1d; border-color:#ef4444; padding:2px 4px; }")
        bd.clicked.connect(lambda _=False, a=atk: host.rollRequested.emit(
            str(a.get("damage", "1d8")), f"{host._char_label()} · {a.get('name', 'Strike')} (Damage)"
        ))
        r2.addWidget(bd)
        vat.addLayout(r2)
    lay.addWidget(gb_atk)

    gb_n = QGroupBox("Gear, Spells && Notes")
    vn = QVBoxLayout(gb_n)
    ed_eq = QTextEdit(str(s.get("equipment", "")))
    ed_eq.setMaximumHeight(64)
    ed_eq.textChanged.connect(lambda: (s.__setitem__("equipment", ed_eq.toPlainText()), host._notify_dirty()))
    ed_n = QTextEdit(str(s.get("notes", "")))
    ed_n.setMaximumHeight(72)
    ed_n.textChanged.connect(lambda: (s.__setitem__("notes", ed_n.toPlainText()), host._notify_dirty()))
    vn.addWidget(ed_eq)
    vn.addWidget(ed_n)
    lay.addWidget(gb_n)
    lay.addStretch()
    return w

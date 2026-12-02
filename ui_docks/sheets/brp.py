from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QFrame, QGridLayout, QGroupBox, QLineEdit,
    QPushButton, QSpinBox, QTextEdit, QVBoxLayout, QWidget,
)


def default_sheet(token_profile: dict, token_name: str, ruleset_profile: dict) -> dict:
    schema = (ruleset_profile or {}).get("character_sheet", {})
    occs = (ruleset_profile or {}).get("character_options", {}).get("occupations", [])
    o0 = occs[0] if occs else {"name": "Private Investigator", "starting_gear": [".38 Revolver (1d10)"]}
    ch_defs = schema.get("characteristics", [])
    chars = {c["key"]: int(c.get("default", 50)) for c in ch_defs} if ch_defs else {
        "str": 50, "con": 50, "siz": 55, "dex": 55, "app": 50, "int": 60, "pow": 55, "edu": 65
    }
    sk_defs = schema.get("default_skills", [
        {"name": "Spot Hidden", "val": 55}, {"name": "Listen", "val": 45},
        {"name": "Library Use", "val": 50}, {"name": "Stealth", "val": 40},
        {"name": "Dodge", "val": 35}, {"name": "Fighting (Brawl)", "val": 40},
        {"name": "Firearms (Handgun)", "val": 40}, {"name": "First Aid", "val": 45},
    ])
    hp_m = max(1, (chars.get("con", 50) + chars.get("siz", 55)) // 10)
    mp_m = max(1, chars.get("pow", 55) // 5)
    return {
        "_layout": "brp",
        "concept": token_name or "Investigator",
        "occupation": o0.get("name", "Investigator"),
        "hp_cur": hp_m,
        "hp_max": hp_m,
        "mp_cur": mp_m,
        "mp_max": mp_m,
        "sanity": chars.get("pow", 55),
        "luck": 55,
        "characteristics": chars,
        "skills": [dict(sk) for sk in sk_defs],
        "equipment": ", ".join(o0.get("starting_gear", [])),
        "notes": "",
    }


def build_sheet_widget(host, s: dict, rprof: dict) -> QWidget:
    w = QWidget()
    lay = QVBoxLayout(w)
    lay.setContentsMargins(8, 8, 8, 12)
    lay.setSpacing(10)

    gb_id = QGroupBox("Investigator Profile (BRP / d100)")
    fi = QFormLayout(gb_id)
    fi.setSpacing(6)
    ed_name = QLineEdit(str(s.get("concept", "")))
    ed_name.textChanged.connect(lambda v: (s.__setitem__("concept", v), host._notify_dirty()))
    fi.addRow("Name", ed_name)

    occs = [o.get("name", "") for o in (rprof or {}).get("character_options", {}).get("occupations", [])] or ["Private Investigator"]
    cb_occ = QComboBox()
    cb_occ.addItems(occs)
    if s.get("occupation") in occs:
        cb_occ.setCurrentText(s["occupation"])
    cb_occ.currentTextChanged.connect(lambda v: (s.__setitem__("occupation", v), host._notify_dirty()))
    fi.addRow("Occupation", cb_occ)
    lay.addWidget(gb_id)

    gb_v = QGroupBox("HP, Magic Points, Sanity && Luck")
    gv = QGridLayout(gb_v)
    gv.setSpacing(6)

    sp_hp = QSpinBox()
    sp_hp.setRange(0, 50)
    sp_hp.setPrefix("HP ")
    sp_hp.setValue(int(s.get("hp_cur", 10)))
    sp_hp.valueChanged.connect(lambda v: (s.__setitem__("hp_cur", v), host._notify_dirty()))

    sp_mp = QSpinBox()
    sp_mp.setRange(0, 50)
    sp_mp.setPrefix("MP ")
    sp_mp.setValue(int(s.get("mp_cur", 11)))
    sp_mp.valueChanged.connect(lambda v: (s.__setitem__("mp_cur", v), host._notify_dirty()))

    gv.addWidget(sp_hp, 0, 0)
    gv.addWidget(sp_mp, 0, 1)

    sp_san = QSpinBox()
    sp_san.setRange(0, 99)
    sp_san.setPrefix("SAN ")
    sp_san.setValue(int(s.get("sanity", 55)))
    sp_san.valueChanged.connect(lambda v: (s.__setitem__("sanity", v), host._notify_dirty()))
    b_san = QPushButton("Roll SAN")
    b_san.setStyleSheet("QPushButton { background:#581c87; border-color:#a855f7; font-weight:bold; }")
    b_san.clicked.connect(lambda: host.brpRollRequested.emit(sp_san.value(), 0, f"{host._char_label()} · Sanity Check"))

    sp_lck = QSpinBox()
    sp_lck.setRange(0, 99)
    sp_lck.setPrefix("Luck ")
    sp_lck.setValue(int(s.get("luck", 55)))
    sp_lck.valueChanged.connect(lambda v: (s.__setitem__("luck", v), host._notify_dirty()))
    b_lck = QPushButton("Roll Luck")
    b_lck.clicked.connect(lambda: host.brpRollRequested.emit(sp_lck.value(), 0, f"{host._char_label()} · Luck Roll"))

    gv.addWidget(sp_san, 1, 0)
    gv.addWidget(b_san, 1, 1)
    gv.addWidget(sp_lck, 2, 0)
    gv.addWidget(b_lck, 2, 1)
    lay.addWidget(gb_v)

    gb_ch = QGroupBox("Characteristics (Click to Roll d100)")
    gc = QGridLayout(gb_ch)
    gc.setSpacing(5)
    chars = s.setdefault("characteristics", {
        "str": 50, "con": 50, "siz": 55, "dex": 55, "app": 50, "int": 60, "pow": 55, "edu": 65
    })
    for idx, (ck, clbl) in enumerate((("str", "STR"), ("con", "CON"), ("siz", "SIZ"), ("dex", "DEX"),
                                      ("app", "APP"), ("int", "INT"), ("pow", "POW"), ("edu", "EDU"))):
        box = QFrame()
        box.setStyleSheet("QFrame { background:#161d2d; border:1px solid #2b364d; border-radius:5px; }")
        bl = QVBoxLayout(box)
        bl.setContentsMargins(4, 4, 4, 4)
        bl.setSpacing(2)
        sp = QSpinBox()
        sp.setRange(5, 99)
        sp.setValue(int(chars.get(ck, 50)))
        btn = QPushButton(f"{clbl} ({sp.value() // 2}/{sp.value() // 5})")
        btn.setStyleSheet("padding:2px 3px; font-size:10px;")
        sp.valueChanged.connect(lambda v, k=ck, lb=clbl, b=btn: (
            chars.__setitem__(k, v), b.setText(f"{lb} ({v // 2}/{v // 5})"), host._notify_dirty()
        ))
        btn.clicked.connect(lambda _=False, k=ck, lb=clbl: host.brpRollRequested.emit(
            int(chars.get(k, 50)), 0, f"{host._char_label()} · {lb}"
        ))
        bl.addWidget(sp)
        bl.addWidget(btn)
        gc.addWidget(box, idx // 4, idx % 4)
    lay.addWidget(gb_ch)

    gb_sk = QGroupBox("Skills (d100 Roll-Under · Reg / Hard / Extreme)")
    gsk = QGridLayout(gb_sk)
    gsk.setSpacing(4)
    for row_i, sk in enumerate(s.setdefault("skills", [])):
        en = QLineEdit(str(sk.get("name", "")))
        en.textChanged.connect(lambda v, obj=sk: (obj.__setitem__("name", v), host._notify_dirty()))
        sp = QSpinBox()
        sp.setRange(1, 99)
        sp.setSuffix("%")
        sp.setFixedWidth(58)
        sp.setValue(int(sk.get("val", 40)))
        sp.valueChanged.connect(lambda v, obj=sk: (obj.__setitem__("val", v), host._notify_dirty()))
        br = QPushButton("Roll")
        br.setFixedWidth(44)
        br.setStyleSheet("padding:2px 4px;")
        br.clicked.connect(lambda _=False, obj=sk: host.brpRollRequested.emit(
            int(obj.get("val", 40)), 0, f"{host._char_label()} · {obj.get('name', 'Skill')}"
        ))
        gsk.addWidget(en, row_i, 0)
        gsk.addWidget(sp, row_i, 1)
        gsk.addWidget(br, row_i, 2)
    lay.addWidget(gb_sk)

    gb_n = QGroupBox("Gear, Weapons && Clues")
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

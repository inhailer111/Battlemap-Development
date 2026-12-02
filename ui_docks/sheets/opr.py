from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QLineEdit,
    QPushButton, QSpinBox, QTextEdit, QVBoxLayout, QWidget,
)


def default_sheet(token_profile: dict, token_name: str, ruleset_profile: dict) -> dict:
    units = (ruleset_profile or {}).get("character_options", {}).get("unit_types", [])
    u0 = units[0] if units else {}
    return {
        "_layout": "opr",
        "concept": token_name or u0.get("name", "Squad"),
        "preset": u0.get("name", "Battle Brothers (5)"),
        "models_cur": int(u0.get("models", 5)),
        "models_max": int(u0.get("models", 5)),
        "quality": int(u0.get("quality", 4)),
        "defense": int(u0.get("defense", 4)),
        "tough": int(u0.get("tough", 1)),
        "wounds_taken": 0,
        "status": "Ready",
        "weapons": [dict(wp) for wp in u0.get("weapons", [
            {"name": "Rifles", "range": "24\"", "attacks": 5, "ap": 0, "special": ""},
            {"name": "Close Combat", "range": "Melee", "attacks": 5, "ap": 0, "special": ""},
        ])],
        "special": str(u0.get("special", "")),
        "notes": "",
    }


def build_sheet_widget(host, s: dict, rprof: dict) -> QWidget:
    w = QWidget()
    lay = QVBoxLayout(w)
    lay.setContentsMargins(8, 8, 8, 12)
    lay.setSpacing(10)

    gb_id = QGroupBox("Unit Card (One-Page Wargame)")
    fi = QFormLayout(gb_id)
    fi.setSpacing(6)

    ed_name = QLineEdit(str(s.get("concept", "")))
    ed_name.textChanged.connect(lambda v: (s.__setitem__("concept", v), host._notify_dirty()))
    fi.addRow("Unit Name", ed_name)

    units = (rprof or {}).get("character_options", {}).get("unit_types", [])
    if units:
        prow = QHBoxLayout()
        cb_pre = QComboBox()
        cb_pre.addItems([u.get("name", "") for u in units])
        if s.get("preset") in [u.get("name", "") for u in units]:
            cb_pre.setCurrentText(s["preset"])
        b_load = QPushButton("Load Preset")
        b_load.setFixedWidth(98)

        def _apply_preset():
            uobj = next((u for u in units if u.get("name") == cb_pre.currentText()), None)
            if not uobj:
                return
            s["preset"] = uobj.get("name", "")
            s["models_cur"] = int(uobj.get("models", 5))
            s["models_max"] = int(uobj.get("models", 5))
            s["quality"] = int(uobj.get("quality", 4))
            s["defense"] = int(uobj.get("defense", 4))
            s["tough"] = int(uobj.get("tough", 1))
            s["wounds_taken"] = 0
            s["weapons"] = [dict(wp) for wp in uobj.get("weapons", [])]
            s["special"] = str(uobj.get("special", ""))
            host._notify_dirty()
            host.rebuild_current()

        b_load.clicked.connect(_apply_preset)
        prow.addWidget(cb_pre, 1)
        prow.addWidget(b_load)
        fi.addRow("Preset", prow)

    cb_st = QComboBox()
    cb_st.addItems(["Ready", "Activated", "Shaken", "Fatigued"])
    if s.get("status") in ("Ready", "Activated", "Shaken", "Fatigued"):
        cb_st.setCurrentText(s["status"])
    cb_st.currentTextChanged.connect(lambda v: (s.__setitem__("status", v), host._notify_dirty()))
    fi.addRow("Status", cb_st)
    lay.addWidget(gb_id)

    gb_st = QGroupBox("Quality, Defense && Models")
    gs = QGridLayout(gb_st)
    gs.setSpacing(6)

    sp_qua = QSpinBox()
    sp_qua.setRange(2, 6)
    sp_qua.setPrefix("Qua ")
    sp_qua.setSuffix("+")
    sp_qua.setValue(int(s.get("quality", 4)))
    sp_qua.valueChanged.connect(lambda v: (s.__setitem__("quality", v), host._notify_dirty()))

    sp_def = QSpinBox()
    sp_def.setRange(2, 6)
    sp_def.setPrefix("Def ")
    sp_def.setSuffix("+")
    sp_def.setValue(int(s.get("defense", 4)))
    sp_def.valueChanged.connect(lambda v: (s.__setitem__("defense", v), host._notify_dirty()))

    sp_tgh = QSpinBox()
    sp_tgh.setRange(1, 24)
    sp_tgh.setPrefix("Tough ")
    sp_tgh.setValue(int(s.get("tough", 1)))
    sp_tgh.valueChanged.connect(lambda v: (s.__setitem__("tough", v), host._notify_dirty()))

    gs.addWidget(sp_qua, 0, 0)
    gs.addWidget(sp_def, 0, 1)
    gs.addWidget(sp_tgh, 0, 2)

    sp_mc = QSpinBox()
    sp_mc.setRange(0, 30)
    sp_mc.setPrefix("Models ")
    sp_mc.setValue(int(s.get("models_cur", 5)))
    sp_mc.valueChanged.connect(lambda v: (s.__setitem__("models_cur", v), host._notify_dirty()))

    sp_mm = QSpinBox()
    sp_mm.setRange(1, 30)
    sp_mm.setPrefix("/ ")
    sp_mm.setValue(int(s.get("models_max", 5)))
    sp_mm.valueChanged.connect(lambda v: (s.__setitem__("models_max", v), host._notify_dirty()))

    sp_wnd = QSpinBox()
    sp_wnd.setRange(0, 24)
    sp_wnd.setPrefix("Wounds ")
    sp_wnd.setValue(int(s.get("wounds_taken", 0)))
    sp_wnd.valueChanged.connect(lambda v: (s.__setitem__("wounds_taken", v), host._notify_dirty()))

    gs.addWidget(sp_mc, 1, 0)
    gs.addWidget(sp_mm, 1, 1)
    gs.addWidget(sp_wnd, 1, 2)
    lay.addWidget(gb_st)

    gb_chk = QGroupBox("Quick Saves && Morale Test")
    vc = QVBoxLayout(gb_chk)
    vc.setSpacing(6)
    srow = QHBoxLayout()
    sp_hits = QSpinBox()
    sp_hits.setRange(1, 40)
    sp_hits.setPrefix("Hits: ")
    sp_hits.setValue(3)
    sp_in_ap = QSpinBox()
    sp_in_ap.setRange(0, 6)
    sp_in_ap.setPrefix("AP ")
    sp_in_ap.setValue(0)
    b_save = QPushButton("Roll Defense Saves")
    b_save.setStyleSheet("QPushButton { background:#1e3a5f; border-color:#3b82f6; font-weight:bold; }")
    b_save.clicked.connect(lambda: host.oprPoolRequested.emit(
        sp_hits.value(), sp_def.value(), -sp_in_ap.value(),
        f"{host._char_label()} · Defense Save (Def {sp_def.value()}+ vs AP{sp_in_ap.value()})",
    ))
    srow.addWidget(sp_hits)
    srow.addWidget(sp_in_ap)
    srow.addWidget(b_save, 1)
    vc.addLayout(srow)

    b_mor = QPushButton("Roll Morale / Quality Test (1d6 vs Qua)")
    b_mor.clicked.connect(lambda: host.oprPoolRequested.emit(
        1, sp_qua.value(), 0, f"{host._char_label()} · Quality / Morale Test ({sp_qua.value()}+)"
    ))
    vc.addWidget(b_mor)
    lay.addWidget(gb_chk)

    gb_wp = QGroupBox("Weapons (Click Roll for d6 vs Quality)")
    vw = QVBoxLayout(gb_wp)
    vw.setSpacing(6)
    for wp in s.setdefault("weapons", [{"name": "Rifles", "range": "24\"", "attacks": 5, "ap": 0, "special": ""}]):
        r1 = QHBoxLayout()
        r1.setSpacing(4)
        en = QLineEdit(str(wp.get("name", "")))
        en.textChanged.connect(lambda v, obj=wp: (obj.__setitem__("name", v), host._notify_dirty()))
        er = QLineEdit(str(wp.get("range", "24\"")))
        er.setFixedWidth(52)
        er.textChanged.connect(lambda v, obj=wp: (obj.__setitem__("range", v), host._notify_dirty()))
        sa = QSpinBox()
        sa.setRange(1, 40)
        sa.setPrefix("A")
        sa.setFixedWidth(52)
        sa.setValue(int(wp.get("attacks", 1)))
        sa.valueChanged.connect(lambda v, obj=wp: (obj.__setitem__("attacks", v), host._notify_dirty()))
        sap = QSpinBox()
        sap.setRange(0, 6)
        sap.setPrefix("AP")
        sap.setFixedWidth(56)
        sap.setValue(int(wp.get("ap", 0)))
        sap.valueChanged.connect(lambda v, obj=wp: (obj.__setitem__("ap", v), host._notify_dirty()))
        br = QPushButton("Roll")
        br.setFixedWidth(44)
        br.setStyleSheet("QPushButton { background:#7f1d1d; border-color:#ef4444; padding:2px 4px; font-weight:bold; }")
        br.clicked.connect(lambda _=False, obj=wp: host.oprPoolRequested.emit(
            int(obj.get("attacks", 1)), sp_qua.value(), 0,
            f"{host._char_label()} · {obj.get('name', 'Weapon')} (A{obj.get('attacks', 1)}, AP{obj.get('ap', 0)})",
        ))
        r1.addWidget(en, 1)
        r1.addWidget(er)
        r1.addWidget(sa)
        r1.addWidget(sap)
        r1.addWidget(br)
        vw.addLayout(r1)
    lay.addWidget(gb_wp)

    gb_sp = QGroupBox("Special Rules && Notes")
    vsp = QVBoxLayout(gb_sp)
    ed_sp = QLineEdit(str(s.get("special", "")))
    ed_sp.setPlaceholderText("e.g. Fearless, Furious, Tough(3), Ambush...")
    ed_sp.textChanged.connect(lambda v: (s.__setitem__("special", v), host._notify_dirty()))
    ed_n = QTextEdit(str(s.get("notes", "")))
    ed_n.setMaximumHeight(80)
    ed_n.textChanged.connect(lambda: (s.__setitem__("notes", ed_n.toPlainText()), host._notify_dirty()))
    vsp.addWidget(ed_sp)
    vsp.addWidget(ed_n)
    lay.addWidget(gb_sp)
    lay.addStretch()
    return w

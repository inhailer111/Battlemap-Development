from PySide6.QtWidgets import (
    QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QSpinBox, QTextEdit, QVBoxLayout, QWidget,
)
from ui_docks.sheets.base import BoxTrackWidget


def _stat_formula(st: dict) -> str:
    """Resolve optional JSON stat roll template (e.g. '2d6+{val}' or '1d20+{val}') with current stat value."""
    tmpl = str(st.get("roll") or "").strip()
    if not tmpl:
        return ""
    val = str(st.get("value", "0")).strip()
    if "{val}" in tmpl:
        return tmpl.replace("{val}", val).replace("+-", "-").replace("++", "+")
    return tmpl


def default_sheet(token_profile: dict, token_name: str, ruleset_profile: dict) -> dict:
    schema = (ruleset_profile or {}).get("character_sheet", {}) or {}
    schema_stats = schema.get("stats", [
        {"key": "move", "label": "Move", "default": "6\""},
        {"key": "skill", "label": "Skill", "default": "3+"},
        {"key": "armor", "label": "Save", "default": "4+"},
        {"key": "morale", "label": "Morale", "default": "7+"},
    ])
    schema_tracks = schema.get("tracks", [])
    schema_macros = schema.get("macros", [
        {"name": "Standard Attack", "formula": "3d6"},
        {"name": "Heavy Attack", "formula": "2d6+1"},
    ])
    return {
        "_layout": "generic",
        "concept": token_name or "Unit",
        "role": (token_profile or {}).get("name") or "Troops",
        "hp_cur": int(schema.get("default_hp", 10)),
        "hp_max": int(schema.get("default_hp", 10)),
        "stats": [
            {
                "key": st.get("key", st.get("label", "stat")),
                "label": st.get("label", st.get("key", "Stat")),
                "value": str(st.get("default", "0")),
                "roll": str(st.get("roll", "")),
            }
            for st in schema_stats
        ],
        "tracks": [
            {
                "key": tr.get("key", tr.get("label", f"track_{i}")),
                "label": tr.get("label", tr.get("key", "Track")),
                "max": max(1, int(tr.get("max", 6))),
                "val": int(tr.get("default", 0)),
                "color": str(tr.get("color", "#38bdf8")),
            }
            for i, tr in enumerate(schema_tracks)
            if isinstance(tr, dict)
        ],
        "weapons": [
            {"name": m.get("name", "Roll"), "formula": str(m.get("formula", "2d6"))}
            for m in schema_macros
            if isinstance(m, dict)
        ],
        "equipment": "",
        "notes": "",
    }


def build_sheet_widget(host, s: dict, rprof: dict) -> QWidget:
    w = QWidget()
    lay = QVBoxLayout(w)
    lay.setContentsMargins(8, 8, 8, 12)
    lay.setSpacing(10)

    sys_name = (rprof or {}).get("system_name", "Universal TTRPG")
    gb_id = QGroupBox(f"Unit / Character Sheet ({sys_name})")
    fi = QFormLayout(gb_id)
    ed_name = QLineEdit(str(s.get("concept", "")))
    ed_name.textChanged.connect(lambda v: (s.__setitem__("concept", v), host._notify_dirty()))
    ed_role = QLineEdit(str(s.get("role", "")))
    ed_role.textChanged.connect(lambda v: (s.__setitem__("role", v), host._notify_dirty()))
    fi.addRow("Name", ed_name)
    fi.addRow("Class / Role", ed_role)

    hp_row = QHBoxLayout()
    sp_hp = QSpinBox()
    sp_hp.setRange(0, 999)
    sp_hp.setValue(int(s.get("hp_cur", 10)))
    sp_hp.valueChanged.connect(lambda v: (s.__setitem__("hp_cur", v), host._notify_dirty()))
    sp_max = QSpinBox()
    sp_max.setRange(1, 999)
    sp_max.setValue(int(s.get("hp_max", 10)))
    sp_max.valueChanged.connect(lambda v: (s.__setitem__("hp_max", v), host._notify_dirty()))
    hp_row.addWidget(sp_hp)
    hp_row.addWidget(QLabel("/"))
    hp_row.addWidget(sp_max)
    fi.addRow("Wounds / HP", hp_row)
    lay.addWidget(gb_id)

    gb_st = QGroupBox("Attributes && Stats")
    gs = QGridLayout(gb_st)
    for i, st in enumerate(s.setdefault("stats", [])):
        el = QLineEdit(str(st.get("label", "")))
        ev = QLineEdit(str(st.get("value", "")))
        ev.setFixedWidth(74)
        el.textChanged.connect(lambda v, obj=st: (obj.__setitem__("label", v), host._notify_dirty()))
        ev.textChanged.connect(lambda v, obj=st: (obj.__setitem__("value", v), host._notify_dirty()))
        gs.addWidget(el, i, 0)
        gs.addWidget(ev, i, 1)
        if st.get("roll"):
            br = QPushButton("Roll")
            br.setFixedWidth(46)
            br.clicked.connect(lambda _=False, obj=st: host.rollRequested.emit(
                _stat_formula(obj), f"{host._char_label()} · {obj.get('label', 'Stat')}"
            ))
            gs.addWidget(br, i, 2)
    lay.addWidget(gb_st)

    # Custom JSON-defined resource tracks (e.g. Stress, Corruption, Mana, Shields)
    tracks = s.setdefault("tracks", [])
    if tracks:
        gb_tr = QGroupBox("Resource && Condition Tracks")
        vt = QFormLayout(gb_tr)
        for tr in tracks:
            tw = BoxTrackWidget(
                count=max(1, int(tr.get("max", 6))),
                value=int(tr.get("val", 0)),
                active_color=str(tr.get("color", "#38bdf8")),
            )
            tw.valueChanged.connect(lambda v, obj=tr: (obj.__setitem__("val", v), host._notify_dirty()))
            vt.addRow(str(tr.get("label", "Track")), tw)
        lay.addWidget(gb_tr)

    gb_w = QGroupBox("Weapons && Dice Macros")
    vw = QVBoxLayout(gb_w)
    for wp in s.setdefault("weapons", []):
        wr = QHBoxLayout()
        en = QLineEdit(str(wp.get("name", "")))
        ef = QLineEdit(str(wp.get("formula", "2d6")))
        ef.setFixedWidth(76)
        en.textChanged.connect(lambda v, obj=wp: (obj.__setitem__("name", v), host._notify_dirty()))
        ef.textChanged.connect(lambda v, obj=wp: (obj.__setitem__("formula", v), host._notify_dirty()))
        br = QPushButton("Roll")
        br.setFixedWidth(48)
        br.clicked.connect(lambda _=False, obj=wp: host.rollRequested.emit(
            str(obj.get("formula", "2d6")), f"{host._char_label()} · {obj.get('name', 'Roll')}"
        ))
        wr.addWidget(en, 1)
        wr.addWidget(ef)
        wr.addWidget(br)
        vw.addLayout(wr)
    lay.addWidget(gb_w)

    gb_n = QGroupBox("Equipment && Notes")
    vn = QVBoxLayout(gb_n)
    ed_n = QTextEdit(str(s.get("notes", "")))
    ed_n.setMaximumHeight(110)
    ed_n.textChanged.connect(lambda: (s.__setitem__("notes", ed_n.toPlainText()), host._notify_dirty()))
    vn.addWidget(ed_n)
    lay.addWidget(gb_n)
    lay.addStretch()
    return w

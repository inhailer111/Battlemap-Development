"""Contagion GM Productivity Tools:
1. PartySurvivalDashboard — At-a-glance live HP, Stress, Infection, Exhaustion, Ammo & Ailments + Survival Tick buttons.
2. SurvivorGeneratorDialog — Quick living-survivor NPC generator with 1-click map token spawning.
3. ContagionCheatSheetWindow — Searchable non-modal Contagion TTRPG quick-reference pop-out.
4. WhisperPlayerDialog — Send a private GM whisper directly to a single connected Web Player Client.
"""
import html as _html
import random
from PySide6.QtCore import Qt, QPointF
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QFrame, QGroupBox,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow, QPushButton,
    QTableWidget, QTableWidgetItem, QTabWidget, QTextBrowser, QTextEdit,
    QVBoxLayout, QWidget,
)
from core.config import CELL, Floors, auto_initials
from map_canvas.canvas_items import TokenItem
from map_canvas.overlays import AddCommand


# =============================================================================
# 1. PARTY SURVIVAL DASHBOARD (At-a-Glance GM Tab)
# =============================================================================

def _contagion_max_hp(sheet: dict) -> int:
    stats = sheet.get("stats") or {}
    brawn = int(stats.get("brawn", 1) or 1)
    base = 10 + brawn * 2
    ailments = [str(a).lower() for a in (sheet.get("ailments") or [])]
    if any("poison" in a for a in ailments):
        base = max(4, base - 2)
    return base


class PartySurvivalDashboard(QWidget):
    """Live at-a-glance GM overview of every Player token's survival vitals + 1-click tick helpers."""

    def __init__(self, dock, parent=None):
        super().__init__(parent or dock)
        self.dock = dock
        self.main = dock.main
        self._tokens = []

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(6)

        hdr = QHBoxLayout()
        title = QLabel("<b>Party Survival Dashboard</b>")
        title.setStyleSheet("color:#e2e8f0; font-size:12px;")
        b_ref = QPushButton("Refresh")
        b_ref.setFixedWidth(68)
        b_ref.clicked.connect(self.refresh)
        hdr.addWidget(title, 1)
        hdr.addWidget(b_ref)
        lay.addLayout(hdr)

        # Quick Survival Tick Action Row
        act1 = QHBoxLayout()
        act1.setSpacing(4)
        b_bleed = QPushButton("Tick Bleed (-1 HP)")
        b_bleed.setToolTip("Apply 1 Bleeding damage to all currently Bleeding player tokens")
        b_bleed.setStyleSheet("QPushButton { background:#7f1d1d; border-color:#ef4444; font-weight:bold; padding:4px; }")
        b_bleed.clicked.connect(self.tick_bleeding)

        b_rest = QPushButton("Short Rest (-1 Stress)")
        b_rest.setToolTip("Reduce Stress by 1 (min 0) on all player tokens")
        b_rest.setStyleSheet("QPushButton { background:#1e3a5f; border-color:#3b82f6; font-weight:bold; padding:4px; }")
        b_rest.clicked.connect(self.apply_short_rest)
        act1.addWidget(b_bleed, 1)
        act1.addWidget(b_rest, 1)
        lay.addLayout(act1)

        act2 = QHBoxLayout()
        act2.setSpacing(4)
        b_hr = QPushButton("Tick +1 Hour (Check Vitals)")
        b_hr.setToolTip("Advance the Campaign Clock by 1 hour and summarize active Bleeding / Infection / Exhaustion alerts")
        b_hr.setStyleSheet("QPushButton { background:#3b2f0b; border-color:#f59e0b; color:#fef3c7; font-weight:bold; padding:4px; }")
        b_hr.clicked.connect(self.tick_survival_hour)
        act2.addWidget(b_hr, 1)
        lay.addLayout(act2)

        # Compact Live Table
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Survivor", "HP", "Str", "Inf", "Exh", "Ailments"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setStyleSheet(
            "QTableWidget { background:#0f141e; border:1px solid #263043; font-size:11px; gridline-color:#1e293b; }"
            "QHeaderView::section { background:#1e293b; color:#cbd5e1; padding:3px; border:none; font-weight:bold; font-size:10px; }"
        )
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        for col_i, w_px in ((1, 48), (2, 30), (3, 30), (4, 30)):
            hh.setSectionResizeMode(col_i, QHeaderView.Fixed)
            self.table.setColumnWidth(col_i, w_px)
        hh.setSectionResizeMode(5, QHeaderView.Stretch)
        self.table.cellDoubleClicked.connect(self._on_row_activated)
        lay.addWidget(self.table, 1)

        self.summary_lbl = QLabel("Double-click any survivor row to center & open their sheet.")
        self.summary_lbl.setWordWrap(True)
        self.summary_lbl.setStyleSheet("color:#94a3b8; font-size:10px;")
        lay.addWidget(self.summary_lbl)

    def _player_tokens(self):
        sc = getattr(self.main, "scene", None)
        if sc is None:
            return []
        toks = [it for it in sc.items() if isinstance(it, TokenItem) and it.player]
        toks.sort(key=lambda t: str(t.name or "").lower())
        return toks

    def refresh(self):
        toks = self._player_tokens()
        self._tokens = toks
        self.table.setRowCount(len(toks))
        alerts = []

        for row, tok in enumerate(toks):
            prof = tok.profile if isinstance(tok.profile, dict) else {}
            sh = prof.get("sheet") if isinstance(prof.get("sheet"), dict) else {}
            hp_max = _contagion_max_hp(sh)
            hp_cur = int(sh.get("hp_cur", hp_max) if "hp_cur" in sh else hp_max)
            stress = int(sh.get("stress", 0) or 0)
            inf = int(sh.get("infection", 0) or 0)
            exh = int(sh.get("exhaustion", 0) or 0)

            ail_list = list(sh.get("ailments") or [])
            for st_s in (tok.statuses or []):
                if st_s not in ail_list:
                    ail_list.append(st_s)
            ail_txt = ", ".join(ail_list) if ail_list else "—"

            ammo = sh.get("ammo") if isinstance(sh.get("ammo"), dict) else {}
            ammo_tot = sum(int(v or 0) for v in ammo.values()) if ammo else 0
            job_short = str(sh.get("job") or prof.get("name") or "").split("/")[0].strip()

            it_name = QTableWidgetItem(tok.name)
            it_name.setToolTip(f"{tok.name} ({job_short}) · Ammo total: {ammo_tot}")
            it_hp = QTableWidgetItem(f"{hp_cur}/{hp_max}")
            it_hp.setTextAlignment(Qt.AlignCenter)
            if hp_cur <= max(2, hp_max // 4):
                it_hp.setForeground(Qt.red)
                alerts.append(f"{tok.name}: Critical HP ({hp_cur}/{hp_max})")
            elif hp_cur <= hp_max // 2:
                it_hp.setForeground(Qt.yellow)

            it_str = QTableWidgetItem(str(stress))
            it_str.setTextAlignment(Qt.AlignCenter)
            if stress >= 4:
                it_str.setForeground(Qt.yellow)
            it_inf = QTableWidgetItem(str(inf))
            it_inf.setTextAlignment(Qt.AlignCenter)
            if inf >= 3:
                it_inf.setForeground(Qt.red)
                alerts.append(f"{tok.name}: Infection Stage {inf}")
            elif inf >= 1:
                it_inf.setForeground(Qt.yellow)
            it_exh = QTableWidgetItem(str(exh))
            it_exh.setTextAlignment(Qt.AlignCenter)
            if exh >= 3:
                it_exh.setForeground(Qt.yellow)
            it_ail = QTableWidgetItem(ail_txt)
            it_ail.setToolTip(ail_txt)
            if ail_list:
                it_ail.setForeground(Qt.yellow)

            self.table.setItem(row, 0, it_name)
            self.table.setItem(row, 1, it_hp)
            self.table.setItem(row, 2, it_str)
            self.table.setItem(row, 3, it_inf)
            self.table.setItem(row, 4, it_exh)
            self.table.setItem(row, 5, it_ail)

        if not toks:
            self.summary_lbl.setText("No player tokens on the map yet. Add player tokens to track live vitals here.")
        elif alerts:
            self.summary_lbl.setText("Alerts: " + " | ".join(alerts))
            self.summary_lbl.setStyleSheet("color:#fbbf24; font-size:10px; font-weight:bold;")
        else:
            self.summary_lbl.setText(f"{len(toks)} active survivor(s). Double-click a row to focus & open sheet.")
            self.summary_lbl.setStyleSheet("color:#94a3b8; font-size:10px;")

    def _on_row_activated(self, row: int, _col: int):
        if 0 <= row < len(self._tokens):
            tok = self._tokens[row]
            if tok.scene() is not None:
                self.main.view.centerOn(tok.sceneBoundingRect().center())
                if hasattr(self.main, "open_character_sheet"):
                    self.main.open_character_sheet(tok)

    def tick_bleeding(self) -> int:
        hit_rows = []
        for tok in self._player_tokens():
            prof = tok.profile if isinstance(tok.profile, dict) else {}
            sh = prof.get("sheet") if isinstance(prof.get("sheet"), dict) else None
            ails = [str(a).lower() for a in ((sh.get("ailments") if sh else []) or [])]
            stats_s = [str(s).lower() for s in (tok.statuses or [])]
            if any("bleed" in x for x in ails + stats_s):
                if sh is not None:
                    hp_max = _contagion_max_hp(sh)
                    old_hp = int(sh.get("hp_cur", hp_max))
                    new_hp = max(0, old_hp - 1)
                    sh["hp_cur"] = new_hp
                    if new_hp == 0:
                        sh["wound_state"] = "Incapacitated"
                    elif new_hp <= hp_max // 2:
                        sh["wound_state"] = "Wounded"
                    tok.update()
                    hit_rows.append(f"<b>{_html.escape(tok.name)}</b>: {old_hp} &rarr; {new_hp}/{hp_max} HP")
                else:
                    hit_rows.append(f"<b>{_html.escape(tok.name)}</b>: Bleeding (-1 HP)")
        self.refresh()
        if hasattr(self.main, "refresh_views"):
            self.main.refresh_views()
        if hit_rows:
            html = "<div><b style='color:#ef4444;'>Bleeding Tick (-1 HP):</b><br>" + "<br>".join(hit_rows) + "</div>"
            self.dock._emit_result(html, f"Applied Bleeding tick to {len(hit_rows)} survivor(s).")
        else:
            self.dock._emit_result("<div><span style='color:#94a3b8;'>Bleeding Tick: No player tokens are currently Bleeding.</span></div>", "No bleeding players.")
        return len(hit_rows)

    def apply_short_rest(self) -> int:
        changed = []
        for tok in self._player_tokens():
            prof = tok.profile if isinstance(tok.profile, dict) else {}
            sh = prof.get("sheet") if isinstance(prof.get("sheet"), dict) else None
            if sh is not None:
                old_s = int(sh.get("stress", 0) or 0)
                if old_s > 0:
                    sh["stress"] = old_s - 1
                    changed.append(f"<b>{_html.escape(tok.name)}</b> Stress {old_s} &rarr; {old_s - 1}")
        self.refresh()
        if changed:
            html = "<div><b style='color:#38bdf8;'>Short Rest (-1 Stress):</b> " + ", ".join(changed) + "</div>"
            self.dock._emit_result(html, f"Short Rest applied to {len(changed)} survivor(s).")
        else:
            self.dock._emit_result("<div><span style='color:#94a3b8;'>Short Rest: All survivors are already at 0 Stress.</span></div>", "All survivors at 0 Stress.")
        return len(changed)

    def tick_survival_hour(self):
        if hasattr(self.main, "step_campaign_clock"):
            try:
                self.main.step_campaign_clock(1)
            except Exception:
                pass
        elif hasattr(self.main, "campaign_clock") and hasattr(self.main.campaign_clock, "advance_blocks"):
            try:
                self.main.campaign_clock.advance_blocks(1)
            except Exception:
                pass
        day, tr, lbl, is_night = self.main.campaign_clock.current_info()
        phase = "NIGHTFALL" if is_night else "DAYLIGHT"
        notes = []
        for tok in self._player_tokens():
            prof = tok.profile if isinstance(tok.profile, dict) else {}
            sh = prof.get("sheet") if isinstance(prof.get("sheet"), dict) else {}
            inf = int(sh.get("infection", 0) or 0)
            exh = int(sh.get("exhaustion", 0) or 0)
            ails = list(sh.get("ailments") or [])
            flags = []
            if inf > 0:
                flags.append(f"Infection Stage {inf} (Grit check?)")
            if exh >= 3:
                flags.append(f"Exhaustion {exh}")
            if ails:
                flags.append(", ".join(ails))
            if flags:
                notes.append(f"<b>{_html.escape(tok.name)}</b>: {_html.escape(' · '.join(flags))}")
        self.refresh()
        body = "<br>".join(notes) if notes else "All survivors stable — remind party of water/food & vision range."
        html = f"<div><b style='color:#f59e0b;'>Survival Tick — Day {day} {tr} ({lbl} · {phase}):</b><br>{body}</div>"
        self.dock._emit_result(html, f"Survival Tick: Day {day} {tr} ({phase})")


# =============================================================================
# 2. QUICK LIVING-SURVIVOR / NPC GENERATOR
# =============================================================================

_FIRST_NAMES = (
    "Alex", "Maya", "Devon", "Elena", "Marcus", "Hannah", "Caleb", "Nadia",
    "Tessa", "Owen", "Priya", "Sam", "Jules", "Victor", "Renee", "Gabe",
    "Kira", "Dante", "Claire", "Miles", "Sonia", "Noah", "Toby", "Iris",
)
_LAST_NAMES = (
    "Reyes", "Kowalski", "Mercer", "Patel", "Okafor", "Chen", "Vargas", "Hollis",
    "Kim", "Delgado", "Bates", "Novak", "Sato", "Brooks", "Alvarez", "Hanson",
    "Fletcher", "Moreno", "Cross", "Pritchett",
)
_ATTITUDES = (
    ("Hostile", "#ef4444", "Weapons raised; treats strangers as raiders until proven otherwise."),
    ("Wary", "#f59e0b", "Keeps cover & distance; will talk only if the party lowers weapons."),
    ("Neutral", "#38bdf8", "Pragmatic scavenger; open to fair barter or trading local intel."),
    ("Friendly", "#22c55e", "Relieved to see living people; willing to share a tip or shelter briefly."),
)
_GOALS = (
    "Looking for insulin / antibiotics for a sick relative nearby.",
    "Hunting for a working siphon hose and 5 gallons of clean gas.",
    "Trying to reach the radio tower on the ridge to contact survivors.",
    "Scavenging canned food to haul back to a 4-person basement safehouse.",
    "Searching for a missing family member last seen near the hospital.",
    "Looking for heavy tools to reinforce a breached storefront barricade.",
    "Trading extra 9mm rounds for clean water and bandages.",
    "Mapping out safe rooftop routes away from a Bloater nest down the block.",
)
_SECRETS = (
    "Hiding a fresh scratch under a taped-up jacket sleeve (Infection Stage 1).",
    "Knows the passcode to a locked supply locker two buildings over.",
    "Has two armed partners watching from a second-story window across the street.",
    "Accidentally triggered a car alarm 10 minutes ago — a small pack is trailing them.",
    "Carrying a stolen police radio still picking up sporadic emergency chatter.",
    "Actually trustworthy — has a hidden clean-water rain barrel behind a hardware shop.",
    "Desperate and starving; will try to pocket unattended rations if given a chance.",
    "Saw a Juggernaut smash through the barricade near the town's north exit.",
)
_NPC_WEAPONS = (
    ("Crowbar (Light/Med Melee)", "2–3 DMG"),
    ("9mm Pistol (6 rds)", "3–4 DMG"),
    ("Pump Shotgun (3 shells)", "4–5 DMG"),
    ("Baseball Bat (Heavy Melee)", "3 DMG"),
    ("Kitchen Cleaver (Light Melee)", "2 DMG"),
    ("Hunting Rifle (4 rds)", "4–5 DMG"),
)


def generate_survivor_npc(jobs_list: list = None) -> dict:
    name = f"{random.choice(_FIRST_NAMES)} {random.choice(_LAST_NAMES)}"
    job_names = [j.get("name", "Survivor") for j in (jobs_list or []) if isinstance(j, dict) and j.get("name")]
    job = random.choice(job_names) if job_names else "Civilian Scavenger"
    att_name, att_col, att_desc = random.choice(_ATTITUDES)
    weap_name, weap_dmg = random.choice(_NPC_WEAPONS)
    hp = random.randint(9, 14)
    armor = random.choice((0, 0, 1, 1, 2))
    return {
        "name": name,
        "job": job,
        "attitude": att_name,
        "color": att_col,
        "attitude_desc": att_desc,
        "goal": random.choice(_GOALS),
        "secret": random.choice(_SECRETS),
        "weapon": weap_name,
        "damage": weap_dmg,
        "hp": hp,
        "armor": armor,
        "speed_sq": 5,
    }


class SurvivorGeneratorDialog(QDialog):
    """Interactive Living-Survivor / NPC Generator with 1-click map token spawn & GM Output logging."""

    def __init__(self, dock, parent=None):
        super().__init__(parent or dock.main)
        self.dock = dock
        self.main = dock.main
        self.setWindowTitle("Contagion — Living Survivor / NPC Generator")
        self.resize(440, 340)
        self.current_npc = None

        lay = QVBoxLayout(self)
        lay.setSpacing(8)

        self.card = QTextBrowser()
        self.card.setStyleSheet("background:#0f141e; border:1px solid #263043; font-size:12px; padding:8px;")
        lay.addWidget(self.card, 1)

        row = QHBoxLayout()
        b_reroll = QPushButton("Re-Roll Survivor")
        b_reroll.setStyleSheet("QPushButton { background:#1e3a5f; border-color:#3b82f6; font-weight:bold; padding:6px; }")
        b_reroll.clicked.connect(self.reroll)

        b_log = QPushButton("Log to GM Output")
        b_log.clicked.connect(self.log_to_output)

        b_spawn = QPushButton("Spawn NPC Token")
        b_spawn.setStyleSheet("QPushButton { background:#065f46; border-color:#10b981; color:#ecfdf5; font-weight:bold; padding:6px; }")
        b_spawn.clicked.connect(self.spawn_token)

        row.addWidget(b_reroll)
        row.addWidget(b_log)
        row.addWidget(b_spawn)
        lay.addLayout(row)

        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

        self.reroll()

    def _npc_html(self, npc: dict) -> str:
        return (
            f"<div style='line-height:1.45;'>"
            f"<div style='font-size:15px; font-weight:bold; color:#f8fafc;'>{_html.escape(npc['name'])}</div>"
            f"<div style='color:#93c5fd; margin-bottom:6px;'>{_html.escape(npc['job'])} &nbsp;·&nbsp; "
            f"<span style='color:{npc['color']}; font-weight:bold;'>{npc['attitude'].upper()}</span></div>"
            f"<div><b>Attitude:</b> {_html.escape(npc['attitude_desc'])}</div>"
            f"<div><b>Stats:</b> HP {npc['hp']} · Armor {npc['armor']} · Speed {npc['speed_sq']} sq · {_html.escape(npc['weapon'])} ({npc['damage']})</div>"
            f"<div style='margin-top:6px;'><b>Immediate Goal / Trade:</b> {_html.escape(npc['goal'])}</div>"
            f"<div style='margin-top:4px; color:#fbbf24;'><b>GM Secret / Hook:</b> {_html.escape(npc['secret'])}</div>"
            f"</div>"
        )

    def reroll(self):
        jobs = self.dock._contagion_data().get("character_options", {}).get("jobs", [])
        self.current_npc = generate_survivor_npc(jobs)
        self.card.setHtml(self._npc_html(self.current_npc))
        return self.current_npc

    def log_to_output(self):
        if not self.current_npc:
            return
        npc = self.current_npc
        self.dock._emit_result(self._npc_html(npc), f"Generated Survivor NPC: {npc['name']} ({npc['attitude']})")

    def spawn_token(self):
        if not self.current_npc:
            return None
        npc = self.current_npc
        center = self.main.view.mapToScene(self.main.view.viewport().rect().center())
        px = round(center.x() / CELL) * CELL
        py = round(center.y() / CELL) * CELL
        prof = {
            "name": npc["job"],
            "hp": npc["hp"],
            "armor": npc["armor"],
            "speed_sq": npc["speed_sq"],
            "damage": f"{npc['weapon']} ({npc['damage']})",
            "bonus": f"{npc['attitude']} · {npc['goal']} | Secret: {npc['secret']}",
        }
        tok = TokenItem(
            npc["name"], auto_initials(npc["name"]), npc["color"], 1,
            player=False, ruleset="Contagion", category="Survivor NPC",
            profile_name=npc["job"], profile=prof,
        )
        tok.floor = Floors.active
        tok.setPos(QPointF(px, py))
        self.main.undo.push(AddCommand(self.main.scene, [tok], f"Spawn Survivor NPC {npc['name']}"))
        self.main.refresh_token_list()
        self.log_to_output()
        self.main.statusBar().showMessage(f"Spawned Survivor NPC '{npc['name']}' ({npc['attitude']}) at view center.")
        return tok


# =============================================================================
# 3. IN-APP CONTAGION RULES CHEAT-SHEET POP-OUT
# =============================================================================

_CHEATSHEET_SECTIONS = [
    (
        "Core & TNs",
        """<h3>Core Resolution (d20 + Stat)</h3>
        <ul>
          <li><b>Target Numbers:</b> Routine <b>6+</b> · Standard <b>11+</b> · Hard <b>16+</b> · Extreme <b>21+</b></li>
          <li><b>Natural 20:</b> Critical Success (bonus effect / extra damage).</li>
          <li><b>Natural 1:</b> Critical Failure (jam, noise spike, or complication).</li>
          <li><b>Core Stats:</b> <b>Brawn</b> (melee, force, Max HP = 10 + 2×Brawn), <b>Agility</b> (ranged, stealth, dodge), <b>Wits</b> (scavenge, spot ambush, med/tech), <b>Grit</b> (infection, stress, endurance).</li>
          <li><b>Vision Defaults:</b> Daylight <b>40 ft</b> (8 sq) · Nightfall <b>15 ft</b> (3 sq).</li>
        </ul>""",
    ),
    (
        "Combat & Damage",
        """<h3>Combat &amp; 2-Step Bare-d20 Damage</h3>
        <ul>
          <li><b>Step 1 — Attack Roll:</b> Roll <b>d20 + Stat</b> (Brawn for Melee, Agility for Ranged) vs target TN / defense.</li>
          <li><b>Step 2 — Bare d20 Damage:</b> Roll a <b>bare d20 (no stat modifiers)</b> and read weapon class band:
            <ul>
              <li><b>Light Melee / Improvised:</b> 1–10: 1 DMG · 11–18: 2 DMG · 19–20: 3 DMG</li>
              <li><b>Heavy Melee (2H):</b> 1–6: 2 DMG · 7–15: 3 DMG · 16–19: 4 DMG · 20: 5 DMG</li>
              <li><b>Pistols / Small Cal:</b> 1–6: 2 DMG · 7–14: 3 DMG · 15–19: 4 DMG · 20: 5 DMG</li>
              <li><b>Rifles / Shotguns:</b> 1–5: 3 DMG · 6–13: 4 DMG · 14–18: 5 DMG · 19–20: 6 DMG</li>
              <li><b>Bows / Crossbows:</b> 1–8: 2 DMG · 9–16: 3 DMG · 17–19: 4 DMG · 20: 5 DMG (Silent!)</li>
            </ul>
          </li>
          <li><b>Armor:</b> Subtract Armor rating from incoming damage (min 1 on clean hit unless blocked).</li>
        </ul>""",
    ),
    (
        "Ailments & Infection",
        """<h3>5 Common Tactical Ailments &amp; Tracks</h3>
        <ul>
          <li><b>Bleeding:</b> Lose <b>1 HP</b> at the start of each turn/scene until bandaged (Wits 11+).</li>
          <li><b>Poisoned:</b> <b>-2 Max HP</b> and <b>-2</b> to physical rolls until treated/purged.</li>
          <li><b>Broken Arm:</b> Cannot use 2-handed weapons; <b>-2</b> to tasks requiring both hands.</li>
          <li><b>Broken Leg:</b> Movement halved (min 2 sq); cannot Sprint or climb safely.</li>
          <li><b>Concussed:</b> <b>-2 Wits &amp; Agility</b>; no Reactions until rested/medicated.</li>
          <li><b>Grappled:</b> Move = 0 until escaping (Brawn or Agility 11+).</li>
          <li><b>Wound States:</b> <b>Wounded</b> (&le;50% HP, -1 rolls) · <b>Critical</b> (&le;25% HP, -2 rolls).</li>
          <li><b>Infection (0–6):</b> Stage 1–2 Latent · Stage 3–4 Symptomatic (-1/-2 rolls) · Stage 5 Critical · Stage 6 Turned.</li>
        </ul>""",
    ),
    (
        "Hazards & Noise",
        """<h3>Task Hazards, Noise &amp; Scavenging</h3>
        <ul>
          <li><b>Task Hazard Trigger (d20):</b> Daylight <b>1–6</b> · Nightfall <b>1–10</b> · Loud action / gunfire adds <b>+5</b> to trigger range.</li>
          <li><b>Ambush Check:</b> On encounter, point guard rolls <b>Wits 11+</b> to spot infected first; failure = surprised.</li>
          <li><b>Noise Meter:</b> Roll <b>d20</b> (+2 at Nightfall) after gunfire, explosions, or alarms to see how many infected converge.</li>
          <li><b>2-Step Scavenging:</b> Roll <b>d20 Loot</b> for building zone + <b>d20 Item Condition</b> (Ruined / Damaged / Worn / Standard / Pristine).</li>
        </ul>""",
    ),
]


class ContagionCheatSheetWindow(QMainWindow):
    """Non-modal, searchable Contagion TTRPG GM Quick Reference pop-out."""

    def __init__(self, dock, parent=None):
        super().__init__(parent or dock.main)
        self.dock = dock
        self.setWindowTitle("Contagion TTRPG — GM Quick Reference Cheat-Sheet")
        self.resize(620, 520)

        root = QWidget()
        lay = QVBoxLayout(root)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        sbar = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Filter rules (e.g. Bleeding, Noise, Damage, Shotgun, Runner)...")
        self.search_edit.textChanged.connect(self._apply_filter)
        sbar.addWidget(QLabel("Search:"))
        sbar.addWidget(self.search_edit, 1)
        lay.addLayout(sbar)

        self.tabs = QTabWidget()
        self._browsers = []
        self._raw_htmls = []

        for title, body_html in _CHEATSHEET_SECTIONS:
            tb = QTextBrowser()
            tb.setStyleSheet("background:#0f141e; color:#e2e8f0; border:1px solid #263043; font-size:12px; padding:8px;")
            tb.setHtml(body_html)
            self.tabs.addTab(tb, title)
            self._browsers.append(tb)
            self._raw_htmls.append(body_html)

        # Dynamic Infected Bestiary tab pulled live from contagion.json
        enemies = self.dock._contagion_data().get("enemies", [])
        rows = []
        for e in enemies:
            rows.append(
                f"<tr>"
                f"<td><b>{_html.escape(str(e.get('name', '')))}</b></td>"
                f"<td>{e.get('hp', 5)}</td>"
                f"<td>{e.get('armor', 0)}</td>"
                f"<td>{e.get('speed_sq', 2)} sq</td>"
                f"<td>{_html.escape(str(e.get('damage', '')))}</td>"
                f"<td>{_html.escape(str(e.get('special', '')))}</td>"
                f"</tr>"
            )
        bestiary_html = (
            "<h3>Infected Bestiary</h3>"
            "<table width='100%' cellspacing='0' cellpadding='5' border='1' style='border-collapse:collapse; border-color:#334155;'>"
            "<tr style='background:#1e293b;'><th>Type</th><th>HP</th><th>Arm</th><th>Spd</th><th>Damage</th><th>Special</th></tr>"
            + "".join(rows)
            + "</table>"
        )
        tb_b = QTextBrowser()
        tb_b.setStyleSheet("background:#0f141e; color:#e2e8f0; border:1px solid #263043; font-size:12px; padding:8px;")
        tb_b.setHtml(bestiary_html)
        self.tabs.addTab(tb_b, "Bestiary")
        self._browsers.append(tb_b)
        self._raw_htmls.append(bestiary_html)

        lay.addWidget(self.tabs, 1)
        self.setCentralWidget(root)

    def _apply_filter(self, query: str):
        q = query.strip().lower()
        first_hit = -1
        for idx, (tb, raw) in enumerate(zip(self._browsers, self._raw_htmls)):
            if not q:
                tb.setHtml(raw)
                continue
            plain = raw.lower()
            if q in plain:
                if first_hit < 0:
                    first_hit = idx
                # Highlight matching keyword softly without breaking HTML tags
                import re as _re
                parts = _re.split(r"(<[^>]+>)", raw)
                pat = _re.compile(_re.escape(query.strip()), _re.IGNORECASE)
                highlighted = "".join(
                    p if p.startswith("<") else pat.sub(r"<span style='background:#854d0e; color:#fef08a;'>\g<0></span>", p)
                    for p in parts
                )
                tb.setHtml(highlighted)
            else:
                tb.setHtml(raw)
        if first_hit >= 0:
            self.tabs.setCurrentIndex(first_hit)


# =============================================================================
# 4. PRIVATE GM -> SINGLE-PLAYER WHISPER DIALOG (WEB CLIENT)
# =============================================================================

_WHISPER_PRESETS = (
    "(Custom message)",
    "Roll Wits (TN 11) — you think you heard movement nearby.",
    "You notice a glint of metal / supply stash nobody else spotted.",
    "Your character feels a sudden wave of nausea — roll Grit (TN 11).",
    "You catch an NPC quietly sliding a hand toward a concealed weapon.",
    "Only you recognize the symbol spray-painted on the door ahead.",
)


class WhisperPlayerDialog(QDialog):
    """Send a private GM whisper directly to one connected Web Player Client."""

    def __init__(self, dock, sessions: list, parent=None):
        super().__init__(parent or dock.main)
        self.dock = dock
        self.setWindowTitle("Private GM Whisper (Single Web Player)")
        self.resize(430, 260)
        self._sessions = list(sessions)

        lay = QVBoxLayout(self)
        lay.setSpacing(8)

        info = QLabel(
            "Send a secret prompt or clue to <b>one specific connected Web Player</b>. "
            "Only that player sees the whisper banner and private log entry."
        )
        info.setWordWrap(True)
        info.setStyleSheet("color:#cbd5e1; font-size:11px;")
        lay.addWidget(info)

        form = QFormLayout()
        self.target_combo = QComboBox()
        for sess in self._sessions:
            if isinstance(sess, dict):
                sname = str(sess.get("name") or "Player")
                cid = str(sess.get("client_id") or "")
                tok_txt = ""
            else:
                sname = str(getattr(sess, "name", "Player"))
                cid = str(getattr(sess, "client_id", ""))
                tok_txt = f" ({sess.token_name})" if getattr(sess, "token_name", "") else ""
            self.target_combo.addItem(f"{sname}{tok_txt}", cid)
        if not self._sessions:
            self.target_combo.addItem("(No connected Web Players — start Multi-Client Host)", "")
        form.addRow("Recipient", self.target_combo)

        self.preset_combo = QComboBox()
        self.preset_combo.addItems(_WHISPER_PRESETS)
        self.preset_combo.currentIndexChanged.connect(self._on_preset)
        form.addRow("Quick Prompt", self.preset_combo)
        lay.addLayout(form)

        self.msg_edit = QTextEdit()
        self.msg_edit.setPlaceholderText("Type your private whisper to this player...")
        self.msg_edit.setMaximumHeight(95)
        self.msg_edit.setStyleSheet("background:#0f141e; border:1px solid #263043; font-size:12px;")
        lay.addWidget(self.msg_edit, 1)

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        ok_btn = bb.button(QDialogButtonBox.Ok)
        ok_btn.setText("Send Whisper")
        ok_btn.setEnabled(bool(self._sessions))
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _on_preset(self, idx: int):
        if idx > 0:
            self.msg_edit.setPlainText(self.preset_combo.currentText())

    def selected_whisper(self):
        cid = self.target_combo.currentData() or ""
        label = self.target_combo.currentText()
        msg = self.msg_edit.toPlainText().strip()
        return cid, label, msg

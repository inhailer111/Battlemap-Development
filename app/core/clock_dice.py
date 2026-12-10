import random
import re

# ----------------------------------------------------------------------------- campaign clock & dice engine
class CampaignClock:
    """Data-driven campaign/turn clock supporting per-ruleset blocks and automatic Day/Night vision transitions."""
    DEFAULT_BLOCKS = [
        ("00:00 – 02:00", "Midnight Watch", True),
        ("02:00 – 04:00", "Deep Night", True),
        ("04:00 – 06:00", "Pre-Dawn", True),
        ("06:00 – 08:00", "Early Morning", False),
        ("08:00 – 10:00", "Morning", False),
        ("10:00 – 12:00", "Late Morning", False),
        ("12:00 – 14:00", "Midday", False),
        ("14:00 – 16:00", "Afternoon", False),
        ("16:00 – 18:00", "Late Afternoon", False),
        ("18:00 – 20:00", "Dusk / Nightfall", True),
        ("20:00 – 22:00", "Night Watch", True),
        ("22:00 – 24:00", "Late Night", True),
    ]
    BLOCKS = DEFAULT_BLOCKS

    def __init__(self):
        self.day = 1
        self.blocks = list(self.DEFAULT_BLOCKS)
        self.name = "2-Hour Activity Block Clock"
        self.step_label = "+1 Block (2h)"
        self.default_index = 4
        self.block_index = 4  # Default: 08:00 - 10:00 (Morning)
        self.auto_night = True

    def load_from_ruleset(self, rprof: dict, reset_index: bool = False):
        clk = (rprof or {}).get("clock") if isinstance(rprof, dict) else None
        if isinstance(clk, dict) and isinstance(clk.get("blocks"), list) and clk["blocks"]:
            parsed = []
            for b in clk["blocks"]:
                if isinstance(b, dict):
                    parsed.append((
                        str(b.get("range", "Phase")),
                        str(b.get("label", "")),
                        bool(b.get("night", False)),
                    ))
                elif isinstance(b, (list, tuple)) and len(b) >= 3:
                    parsed.append((str(b[0]), str(b[1]), bool(b[2])))
            if parsed:
                self.blocks = parsed
                self.name = str(clk.get("name") or "Campaign Clock")
                self.step_label = str(clk.get("step_label") or "+1 Step")
                self.default_index = int(clk.get("default_index", 0)) % len(self.blocks)
                if reset_index or self.block_index >= len(self.blocks):
                    self.block_index = self.default_index
                return
        self.blocks = list(self.DEFAULT_BLOCKS)
        self.name = "2-Hour Activity Block Clock"
        self.step_label = "+1 Block (2h)"
        self.default_index = 4
        if reset_index or self.block_index >= len(self.blocks):
            self.block_index = self.default_index

    def advance_blocks(self, n=1):
        n_blocks = max(1, len(self.blocks))
        total = self.block_index + n
        self.day = max(1, self.day + (total // n_blocks))
        self.block_index = total % n_blocks

    def current_info(self):
        idx = self.block_index % max(1, len(self.blocks))
        time_range, label, is_night = self.blocks[idx]
        return self.day, time_range, label, is_night

    def to_dict(self):
        return {"day": self.day, "block_index": self.block_index, "auto_night": self.auto_night}

    def from_dict(self, d):
        if not isinstance(d, dict):
            return
        self.day = max(1, int(d.get("day", 1)))
        self.block_index = int(d.get("block_index", self.default_index)) % max(1, len(self.blocks))
        self.auto_night = bool(d.get("auto_night", True))


def roll_dice_expression(expr: str, adv_mode: str = "normal"):
    """Evaluate tabletop dice expressions like '1d20+2', '2d6+3', 'd20', '4d6-1'.
    adv_mode: 'normal', 'adv', or 'dis' (applies when rolling 1d20).
    Returns (total_int, breakdown_str, is_crit, is_fumble).
    """
    cleaned = expr.strip().lower().replace(" ", "")
    if not cleaned:
        cleaned = "1d20"
    if cleaned.startswith("d"):
        cleaned = "1" + cleaned

    tokens = re.findall(r"[+-]?[^+-]+", cleaned)
    total = 0
    parts = []
    is_crit = False
    is_fumble = False

    for tok in tokens:
        sign = -1 if tok.startswith("-") else 1
        body = tok[1:] if tok[0] in "+-" else tok
        if "d" in body:
            n_str, s_str = body.split("d", 1)
            count = int(n_str) if n_str else 1
            sides = int(s_str)
            count = max(1, min(100, count))
            sides = max(2, min(1000, sides))

            if count == 1 and sides == 20 and adv_mode in ("adv", "dis"):
                r1 = random.randint(1, 20)
                r2 = random.randint(1, 20)
                chosen = max(r1, r2) if adv_mode == "adv" else min(r1, r2)
                tag = "ADV" if adv_mode == "adv" else "DIS"
                total += sign * chosen
                prefix = "-" if sign < 0 else ("+" if parts else "")
                parts.append(f"{prefix}[{chosen} ({tag}: {r1},{r2})]")
                if sign > 0:
                    is_crit = (chosen == 20)
                    is_fumble = (chosen == 1)
            else:
                rolls = [random.randint(1, sides) for _ in range(count)]
                sub = sum(rolls)
                total += sign * sub
                prefix = "-" if sign < 0 else ("+" if parts else "")
                rolls_fmt = ",".join(str(r) for r in rolls)
                parts.append(f"{prefix}{count}d{sides}[{rolls_fmt}]")
                if count == 1 and sides == 20 and sign > 0:
                    is_crit = (rolls[0] == 20)
                    is_fumble = (rolls[0] == 1)
        else:
            val = int(body)
            total += sign * val
            prefix = "-" if sign < 0 else ("+" if parts else "")
            parts.append(f"{prefix}{val}")

    return total, " ".join(parts), is_crit, is_fumble


CONTAGION_OUTCOME_ZONES = [
    (-99, 5, "Critical Disaster", "#ef4444", "Miss + severe complication"),
    (6, 10, "Fail w/ Momentum", "#f97316", "Fail, gain positioning / safe 1-sq retreat"),
    (11, 15, "Success at Cost", "#eab308", "Hit/succeed, pay a price (ammo, scratch, or noise)"),
    (16, 99, "Clean Success", "#22c55e", "Clean success with zero drawbacks"),
]

CONTAGION_WEAPON_CLASSES = {
    "Light Melee (1H)": {"stat": "Brawn", "brackets": ((1, 7, 1), (8, 14, 3), (15, 19, 5), (20, 20, 8))},
    "Heavy Melee (2H)": {"stat": "Brawn", "brackets": ((1, 7, 3), (8, 14, 5), (15, 19, 8), (20, 20, 12))},
    "Pistols / Small Cal": {"stat": "Agility", "brackets": ((1, 7, 2), (8, 14, 4), (15, 19, 7), (20, 20, 10))},
    "Shotguns (12-Ga)": {"stat": "Agility", "brackets": ((1, 7, 4), (8, 14, 7), (15, 19, 11), (20, 20, 15))},
    "Shotgun Slugs": {"stat": "Agility", "brackets": ((1, 7, 6), (8, 14, 9), (15, 19, 12), (20, 20, 16))},
    "Rifles / High-Cal": {"stat": "Agility", "brackets": ((1, 7, 3), (8, 14, 6), (15, 19, 10), (20, 20, 14))},
    "Bows (Recurve/Comp)": {"stat": "Agility", "brackets": ((1, 7, 2), (8, 14, 5), (15, 19, 8), (20, 20, 11))},
    "Hunting Crossbow": {"stat": "Agility", "brackets": ((1, 7, 3), (8, 14, 6), (15, 19, 9), (20, 20, 13))},
}


def evaluate_contagion_outcome(total: int, is_crit: bool = False, outcome_zones=None):
    """Map a roll total to (zone_name, hex_color, detail) using active ruleset JSON outcome_zones or Contagion defaults."""
    if is_crit and not outcome_zones:
        return ("Clean Success (NAT 20!)", "#22c55e", "Maximum lethality — deal max weapon damage!")
    if isinstance(outcome_zones, list) and outcome_zones:
        for z in outcome_zones:
            if isinstance(z, dict):
                lo, hi = int(z.get("min", -999)), int(z.get("max", 999))
                if lo <= total <= hi:
                    name = str(z.get("name", "Result"))
                    if is_crit:
                        name = f"{name} (NAT 20!)"
                    return (name, str(z.get("color", "#38bdf8")), str(z.get("detail", "")))
            elif isinstance(z, (list, tuple)) and len(z) >= 5:
                lo, hi, name, color, detail = z[:5]
                if lo <= total <= hi:
                    return (str(name), str(color), str(detail))
    if is_crit:
        return ("Clean Success (NAT 20!)", "#22c55e", "Maximum lethality — deal max weapon damage!")
    for lo, hi, name, color, detail in CONTAGION_OUTCOME_ZONES:
        if lo <= total <= hi:
            return (name, color, detail)
    return ("Clean Success", "#22c55e", "Clean success with zero drawbacks")


def roll_contagion_damage(weapon_class: str, flat_bonus: int = 0, weapon_table: dict = None):
    """Step 2 of Contagion/bracket combat: roll bare d20 and look up weapon bracket damage from JSON or defaults.
    Returns (damage_total, raw_d20, tier_name, tier_color, breakdown_str).
    """
    table = weapon_table if (isinstance(weapon_table, dict) and weapon_table) else CONTAGION_WEAPON_CLASSES
    entry = table.get(weapon_class) or next(iter(table.values()))
    brackets = entry.get("brackets", ((1, 7, 1), (8, 14, 3), (15, 19, 5), (20, 20, 8)))
    raw = random.randint(1, 20)
    tier_meta = [
        ("Glancing", "#9ca3af"),
        ("Solid Impact", "#38bdf8"),
        ("Heavy Strike", "#f59e0b"),
        ("CRITICAL / HEADSHOT", "#ef4444"),
    ]
    base_dmg = brackets[0][2]
    tier_name, tier_color = tier_meta[0]
    for idx, (lo, hi, dmg) in enumerate(brackets):
        if lo <= raw <= hi:
            base_dmg = dmg
            tier_name, tier_color = tier_meta[min(idx, len(tier_meta) - 1)]
            break
    total_dmg = max(0, int(base_dmg) + int(flat_bonus))
    mod_txt = f" {flat_bonus:+d} mod" if flat_bonus else ""
    breakdown = f"bare d20[{raw}] -> {tier_name}: {base_dmg}{mod_txt}"
    return total_dmg, raw, tier_name, tier_color, breakdown


def roll_custom_table(table_dict: dict):
    """Roll any data-driven JSON GM table: {name, die, rows: [[lo, hi, title, detail], ...]}.
    Returns (roll_total, breakdown_str, title, detail).
    """
    die = str((table_dict or {}).get("die") or "1d20")
    total, breakdown, _, _ = roll_dice_expression(die)
    rows = (table_dict or {}).get("rows") or []
    for row in rows:
        if isinstance(row, (list, tuple)) and len(row) >= 3:
            if int(row[0]) <= total <= int(row[1]):
                title = str(row[2])
                detail = str(row[3]) if len(row) >= 4 else ""
                return total, breakdown, title, detail
    if rows:
        last = rows[-1]
        return total, breakdown, str(last[2]), str(last[3]) if len(last) >= 4 else ""
    return total, breakdown, "No matching row", ""


def roll_d6_target_pool(count: int, target: int = 4, modifier: int = 0):
    """One-Page Wargame (OPR) d6 pool roller: count dice >= target (unmodified 6 always succeeds, 1 always fails).
    Returns (successes, sixes, rolls, breakdown_str).
    """
    n = max(1, min(60, int(count)))
    tgt = max(2, min(6, int(target)))
    mod = int(modifier)
    rolls = [random.randint(1, 6) for _ in range(n)]
    successes = 0
    sixes = 0
    for r in rolls:
        if r == 6:
            successes += 1
            sixes += 1
        elif r == 1:
            continue
        elif (r + mod) >= tgt:
            successes += 1
    rolls_sorted = sorted(rolls, reverse=True)
    mod_txt = f" ({mod:+d} mod)" if mod else ""
    breakdown = f"{n}d6 vs {tgt}+{mod_txt}: [{', '.join(str(r) for r in rolls_sorted)}]"
    return successes, sixes, rolls_sorted, breakdown


def evaluate_pf2e_degree(total: int, dc: int, is_crit: bool = False, is_fumble: bool = False):
    """Pathfinder 2e 4-degree resolution (±10 rule + Nat 20/1 step shift). Returns (label, hex_color)."""
    if total >= dc + 10:
        deg = 3
    elif total >= dc:
        deg = 2
    elif total <= dc - 10:
        deg = 0
    else:
        deg = 1
    if is_crit:
        deg = min(3, deg + 1)
    elif is_fumble:
        deg = max(0, deg - 1)
    return [
        ("Critical Failure", "#ef4444"),
        ("Failure", "#f97316"),
        ("Success", "#38bdf8"),
        ("Critical Success!", "#22c55e"),
    ][deg]


def roll_d100_skill(target_pct: int, bonus_dice: int = 0):
    """BRP / Call of Cthulhu d100 roll-under skill check with optional Bonus (+1) / Penalty (-1) tens die.
    Returns (roll, outcome_label, color_hex, breakdown_str).
    """
    tgt = max(1, min(99, int(target_pct)))
    units = random.randint(0, 9)
    tens_rolls = [random.randint(0, 9)]
    if bonus_dice != 0:
        tens_rolls.append(random.randint(0, 9))
        chosen_tens = min(tens_rolls) if bonus_dice > 0 else max(tens_rolls)
    else:
        chosen_tens = tens_rolls[0]
    roll = 100 if (chosen_tens == 0 and units == 0) else (chosen_tens * 10 + units)

    hard = tgt // 2
    extreme = tgt // 5
    fumble_lo = 100 if tgt >= 50 else 96

    if roll == 1:
        outcome, col = "CRITICAL (01!)", "#22c55e"
    elif roll >= fumble_lo:
        outcome, col = "FUMBLE!", "#ef4444"
    elif roll <= extreme:
        outcome, col = f"EXTREME (≤{extreme})", "#22c55e"
    elif roll <= hard:
        outcome, col = f"HARD (≤{hard})", "#38bdf8"
    elif roll <= tgt:
        outcome, col = f"REGULAR (≤{tgt})", "#eab308"
    else:
        outcome, col = f"FAIL (>{tgt})", "#f97316"

    bp_txt = ""
    if bonus_dice > 0:
        bp_txt = f" [Bonus tens: {tens_rolls[0]}0/{tens_rolls[1]}0]"
    elif bonus_dice < 0:
        bp_txt = f" [Penalty tens: {tens_rolls[0]}0/{tens_rolls[1]}0]"
    breakdown = f"d100[{roll:02d}] vs {tgt}% (H:{hard} / E:{extreme}){bp_txt}"
    return roll, outcome, col, breakdown




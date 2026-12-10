from ui_docks.sheets import contagion, dnd5e, opr, pf2e, brp, generic
from ui_docks.sheets.base import (
    BoxTrackWidget, GridInventoryWidget,
    ITEM_CONDITIONS, CONDITION_COLORS, ITEM_PALETTE,
    parse_gear_item, find_free_slot, can_place, resolve_layout_key,
)

SHEET_MODULES = {
    "contagion": contagion,
    "dnd5e": dnd5e,
    "opr": opr,
    "pf2e": pf2e,
    "brp": brp,
    "generic": generic,
}


def make_default_sheet(layout: str, token_profile: dict, token_name: str, ruleset_profile: dict) -> dict:
    mod = SHEET_MODULES.get(layout, generic)
    return mod.default_sheet(token_profile, token_name, ruleset_profile)


def ensure_sheet_data(token_profile: dict, token_name: str, ruleset_name: str, ruleset_profile: dict) -> dict:
    """Ensure a token's profile dict contains a valid, JSON-serializable sheet matching the active ruleset."""
    if not isinstance(token_profile, dict):
        token_profile = {}
    layout = resolve_layout_key(ruleset_name, ruleset_profile)
    sheets = token_profile.setdefault("sheets", {})
    sheet = sheets.get(layout)
    if isinstance(sheet, dict) and sheet.get("_layout") == layout:
        return sheet
    sheet = make_default_sheet(layout, token_profile, token_name, ruleset_profile)
    sheets[layout] = sheet
    return sheet


def build_sheet_for_layout(layout: str, host, sheet: dict, ruleset_profile: dict):
    mod = SHEET_MODULES.get(layout, generic)
    return mod.build_sheet_widget(host, sheet, ruleset_profile)

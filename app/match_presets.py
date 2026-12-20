"""Built-in custom match presets for BAR AI Studio headless matches and experiments."""

from __future__ import annotations

import copy
import re
from pathlib import Path

_MOD_PRESETS_DIR = Path(__file__).resolve().parent / "mod_presets"
_URLSAFE_B64_RE = re.compile(r"^[A-Za-z0-9_\-]+=*$")


def load_mod_preset_base64(filename: str) -> str:
    """Load the URL-safe base64 payload from a formatted mod preset Lua file."""
    path = _MOD_PRESETS_DIR / filename
    lines = path.read_text(encoding="ascii").splitlines()
    in_block = False
    payload_lines: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped == "-- BEGIN BASE64":
            in_block = True
            continue
        if stripped == "-- END BASE64":
            break
        if in_block and stripped.startswith("--"):
            value = stripped[2:].strip()
            if value:
                payload_lines.append(value)
    payload = "".join(payload_lines)
    if not payload or not _URLSAFE_B64_RE.fullmatch(payload):
        raise ValueError(f"Invalid or missing base64 payload in {path}.")
    return payload


VIBES_TWEAKDEFS = load_mod_preset_base64("vibes_tweakdefs.lua")
VIBES_TWEAKUNITS = load_mod_preset_base64("vibes_tweakunits.lua")

# Note: experimentallegionfaction=1 is always emitted by app/headless.py and
# reserved in app/settings.py:_RESERVED_MODOPTION_KEYS, so it must not appear
# inside modoptions here.
VIBES_MOD_OPTION_FIELDS: dict[str, object] = {
    "extra_units": True,
    "deathmode": "com",
    "tweakdefs": VIBES_TWEAKDEFS,
    "tweakunits": VIBES_TWEAKUNITS,
    "modoptions": {
        "proposed_unit_reworks": 1,
        "naval_balance_tweaks": 1,
    },
}

CUSTOM_MATCH_PRESETS: dict[str, dict] = {
    "vibes": {
        "id": "vibes",
        "label": "Vibes",
        "default_button_label": "Vibes default",
        "description": (
            "Vibes custom tweakdefs + fixed tweakunits (droneairtime=60), Legion & Extra Units, "
            "deathmode=com, and replay modoptions. Vibes default also sets 2000M/5000E and Base Builder Turret on."
        ),
        "mod_option_fields": copy.deepcopy(VIBES_MOD_OPTION_FIELDS),
        "start_options": {
            "starting_metal": 2000,
            "starting_energy": 5000,
            "starter_base": False,
            "build_turret": True,
            "start_box": "default",
            **copy.deepcopy(VIBES_MOD_OPTION_FIELDS),
        },
    },
}


def get_match_preset(preset_id: str) -> dict:
    """Return a deep copy of a custom match preset by id."""
    if preset_id not in CUSTOM_MATCH_PRESETS:
        raise KeyError(f"Unknown match preset: {preset_id!r}")
    return copy.deepcopy(CUSTOM_MATCH_PRESETS[preset_id])


def list_match_presets() -> list[dict]:
    """Return deep copies of all built-in custom match presets."""
    return [copy.deepcopy(preset) for preset in CUSTOM_MATCH_PRESETS.values()]

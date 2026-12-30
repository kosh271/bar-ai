"""Portable application settings."""

from __future__ import annotations

import json
import math
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

FACTIONS = ("Armada", "Cortex", "Legion")
TOURNAMENT_FACTIONS = (*FACTIONS, "Rotate", "Random")


class SettingsError(Exception):
    """Settings could not be read or saved."""


QUICKSTART_DEFAULTS = {
    "starting_metal": 2000, "starting_energy": 5000,
    "starter_base": True, "build_turret": True,
}
DEFAULT_START_BOX = "default"
START_BOX_MODES = (
    "default",
    "north_south",
    "east_west",
    "nw_se",
    "ne_sw",
    "random",
    "full_map",
)
DEATH_MODES = ("killall", "com", "neverend")
MAX_TWEAK_LENGTH = 65536
MAX_CUSTOM_MODOPTIONS = 64
MAX_MODOPTION_VALUE_LENGTH = 256
_TWEAK_RE = re.compile(r"^[A-Za-z0-9_\-+=]*$")
_MODOPTION_KEY_RE = re.compile(r"^[A-Za-z0-9_]{1,64}$")
_RESERVED_MODOPTION_KEYS = frozenset({
    "debugcommands", "minspeed", "maxspeed", "tweakdefs", "tweakunits",
    "deathmode", "startmetal", "startenergy", "quick_start",
    "commanderbuildersenabled", "experimentallegionfaction",
})
_START_OPTION_REQUIRED = frozenset(QUICKSTART_DEFAULTS)
_START_OPTION_ALLOWED = _START_OPTION_REQUIRED | {
    "start_box", "extra_units", "deathmode", "game_start_delay", "tweakdefs", "tweakunits", "modoptions",
}


def validate_start_options(options: object) -> None:
    if not isinstance(options, dict) or not _START_OPTION_REQUIRED <= options.keys() <= _START_OPTION_ALLOWED:
        raise SettingsError("Supply starting metal, starting energy, starter base, and build turret settings.")
    for key, label in (("starting_metal", "Starting metal"), ("starting_energy", "Starting energy")):
        if type(options[key]) is not int or not 0 <= options[key] <= 10000:
            raise SettingsError(f"{label} must be a whole number from 0 to 10,000.")
    if any(type(options[key]) is not bool for key in ("starter_base", "build_turret")):
        raise SettingsError("Starter base and build turret must be on or off.")
    if "start_box" in options and (
        type(options["start_box"]) is not str or options["start_box"] not in START_BOX_MODES
    ):
        raise SettingsError("Choose a valid start box configuration.")
    if "extra_units" in options and type(options["extra_units"]) is not bool:
        raise SettingsError("Extra units must be on or off.")
    if "deathmode" in options and (
        type(options["deathmode"]) is not str or options["deathmode"] not in DEATH_MODES
    ):
        raise SettingsError("Choose a valid death mode (killall, com, or neverend).")
    if "game_start_delay" in options and (
        type(options["game_start_delay"]) is not int or not 0 <= options["game_start_delay"] <= 60
    ):
        raise SettingsError("Game start delay must be an integer between 0 and 60 seconds.")
    for key in ("tweakdefs", "tweakunits"):
        if key in options:
            val = options[key]
            if type(val) is not str or len(val) > MAX_TWEAK_LENGTH or not _TWEAK_RE.fullmatch(val):
                raise SettingsError(f"{key} must be a base64 string up to {MAX_TWEAK_LENGTH:,} characters.")
    if "modoptions" in options:
        custom = options["modoptions"]
        if not isinstance(custom, dict) or len(custom) > MAX_CUSTOM_MODOPTIONS:
            raise SettingsError(f"modoptions must be an object with at most {MAX_CUSTOM_MODOPTIONS} entries.")
        for k, v in custom.items():
            if type(k) is not str or not _MODOPTION_KEY_RE.fullmatch(k):
                raise SettingsError(f"Invalid modoption key: {k!r}.")
            if k.lower() in _RESERVED_MODOPTION_KEYS:
                raise SettingsError(f"Modoption key {k!r} is managed by Studio and cannot be overridden here.")
            if type(v) is bool:
                continue
            if type(v) is int:
                continue
            if type(v) is float:
                if not math.isfinite(v):
                    raise SettingsError(f"Modoption {k!r} must be a finite number.")
                continue
            if type(v) is str:
                if len(v) > MAX_MODOPTION_VALUE_LENGTH or any(c in v for c in ";\r\n[]{}"):
                    raise SettingsError(f"Invalid value for modoption {k!r}.")
                continue
            raise SettingsError(f"Modoption {k!r} must be a string, number, or boolean.")


@dataclass(frozen=True)
class Settings:
    bar_root: str
    engine: str


@dataclass(frozen=True)
class EditorState:
    project: str
    profile: str
    file: str
    source: str = ""
    source_suggested: bool = False


def load_settings(path: Path) -> Settings | None:
    if not path.exists():
        return None
    try:
        with path.open(encoding="utf-8") as source:
            data = json.load(source)
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise SettingsError(f"Cannot read settings {path}: {error}") from error
    if not isinstance(data, dict):
        raise SettingsError(f"Invalid settings in {path}: expected an object.")
    root, engine = data.get("bar_root"), data.get("engine")
    if not isinstance(root, str) or not root or not isinstance(engine, str) or not engine:
        raise SettingsError(f"Invalid settings in {path}: BAR root and engine are required.")
    return Settings(root, engine)


def load_editor_state(path: Path) -> EditorState | None:
    if not path.exists():
        return None
    try:
        with path.open(encoding="utf-8") as source:
            data = json.load(source)
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise SettingsError(f"Cannot read editor state {path}: {error}") from error
    if not isinstance(data, dict):
        raise SettingsError(f"Invalid editor state in {path}: expected an object.")
    project, profile, file = data.get("project"), data.get("profile"), data.get("file")
    source = data.get("source", "")
    source_suggested = data.get("source_suggested", False)
    if any(not isinstance(value, str) for value in (project, profile, file, source)):
        raise SettingsError(f"Invalid editor state in {path}: selection fields must be strings.")
    if not isinstance(source_suggested, bool):
        raise SettingsError(f"Invalid editor state in {path}: source_suggested must be a boolean.")
    if (profile and not project) or (file and not profile):
        raise SettingsError(f"Invalid editor state in {path}: incomplete selection.")
    if source_suggested and not source:
        raise SettingsError(f"Invalid editor state in {path}: suggested source is missing.")
    return EditorState(project, profile, file, source, source_suggested)


def _save_json(path: Path, data: dict[str, object], label: str) -> None:
    temporary: str | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False, suffix=".tmp"
        ) as output:
            temporary = output.name
            json.dump(data, output, indent=2)
            output.write("\n")
        os.replace(temporary, path)
        temporary = None
    except OSError as error:
        raise SettingsError(f"Cannot save {label} {path}: {error}") from error
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass


def save_settings(path: Path, settings: Settings) -> None:
    _save_json(path, {"bar_root": settings.bar_root, "engine": settings.engine}, "settings")


def save_editor_state(path: Path, state: EditorState) -> None:
    _save_json(path, {
        "project": state.project, "profile": state.profile, "file": state.file,
        "source": state.source, "source_suggested": state.source_suggested,
    }, "editor state")


def load_match_map(path: Path) -> str | None:
    if not path.exists():
        return None
    try:
        with path.open(encoding="utf-8") as source:
            data = json.load(source)
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise SettingsError(f"Cannot read match state {path}: {error}") from error
    if not isinstance(data, dict) or not isinstance(data.get("map"), str) or not data["map"]:
        raise SettingsError(f"Invalid match state in {path}: map must be a nonempty string.")
    return data["map"]


def save_match_map(path: Path, map_name: str) -> None:
    if not map_name:
        raise SettingsError("Cannot save an empty match map.")
    _save_json(path, {"map": map_name}, "match state")


def _preference_text(value: object, *, allow_empty: bool = False) -> bool:
    return (isinstance(value, str) and len(value) <= 256 and (bool(value.strip()) or allow_empty)
            and not any(ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF for char in value))


def _preference_ai(player: object) -> bool:
    return (isinstance(player, list) and len(player) == 3
            and all(_preference_text(item, allow_empty=i == 2) for i, item in enumerate(player)))


def _studio_preferences(value: object) -> dict:
    if not isinstance(value, dict) or not value or value.keys() - {"workspace", "match", "tournament", "sweep"}:
        raise SettingsError("Supply workspace, match, tournament, or sweep preferences.")
    if "workspace" in value:
        workspace = value["workspace"]
        if (not isinstance(workspace, dict) or workspace.keys() != {"project", "profile"}
                or not isinstance(workspace["project"], str) or not isinstance(workspace["profile"], str)
                or not re.fullmatch(r"[A-Za-z0-9]{0,64}", workspace["project"])
                or not re.fullmatch(r"[A-Za-z0-9_-]{0,64}", workspace["profile"])
                or (workspace["profile"] and not workspace["project"])):
            raise SettingsError("Invalid Studio workspace selection.")
    if "match" in value:
        match = value["match"]
        fields = {"game", "map", "first", "second", "faction1", "faction2", "minutes", "skip_smoke"}
        if (not isinstance(match, dict) or not fields <= match.keys() <= fields | {"rosters", "start_options"}
                or not all(_preference_text(match[key]) for key in ("game", "map"))
                or type(match["minutes"]) is not int or not 1 <= match["minutes"] <= 2147483647 // 1800
                or type(match["skip_smoke"]) is not bool
                or any(match[key] not in FACTIONS for key in ("faction1", "faction2"))):
            raise SettingsError("Invalid Studio match preferences.")
        if "start_options" in match:
            validate_start_options(match["start_options"])
        if not all(_preference_ai(match[key]) for key in ("first", "second")):
            raise SettingsError("Invalid Studio AI selection.")
        if "rosters" in match:
            rosters = match["rosters"]
            if (not isinstance(rosters, list) or len(rosters) != 2
                    or not all(isinstance(team, list) and team for team in rosters)
                    or sum(map(len, rosters)) > 16
                    or not all(isinstance(slot, dict) and slot.keys() == {"ai", "faction"}
                               and _preference_ai(slot["ai"]) and slot["faction"] in FACTIONS
                               for team in rosters for slot in team)):
                raise SettingsError("Invalid Studio roster selection.")
    for mode in ("tournament", "sweep"):
        if mode not in value:
            continue
        draft = value[mode]
        fields = {"game", "maps", "minutes", "game_limit", "seconds_limit"}
        fields |= {"players"} if mode == "tournament" else {"baseline", "values"}
        extras = {"start_options", "seed", "game_selected"}
        if mode == "tournament":
            extras |= {"limit_mode", "win_rate_step", "games_per_faction_pair"}
        if (not isinstance(draft, dict)
                or not fields <= draft.keys() <= fields | extras
                or not _preference_text(draft["game"])
                or ("game_selected" in draft and type(draft["game_selected"]) is not bool)
                or ("seed" in draft and draft["seed"] is not None
                    and (type(draft["seed"]) is not int or not 0 <= draft["seed"] < 2**32))
                or not all(type(draft[key]) is int and 1 <= draft[key] <= limit for key, limit in
                           (("minutes", 2147483647 // 1800), ("game_limit", 100)))
                or ((mode == "sweep" or draft["seconds_limit"] is not None)
                    and (type(draft["seconds_limit"]) is not int or not 1 <= draft["seconds_limit"] <= 21600))):
            raise SettingsError(f"Invalid Studio {mode} preferences.")
        limit_mode = draft.get("limit_mode", "max_games")
        win_rate_step = draft.get("win_rate_step", 5)
        games_per_faction_pair = draft.get("games_per_faction_pair", 2)
        if (limit_mode not in ("max_games", "coverage", "full_coverage", "resolution", "faction_pairings")
                or type(win_rate_step) is not int or not 1 <= win_rate_step <= 100
                or type(games_per_faction_pair) is not int or not 1 <= games_per_faction_pair <= 100):
            raise SettingsError("Invalid Studio tournament game budget.")
        if "start_options" in draft:
            validate_start_options(draft["start_options"])
        maps = draft["maps"]
        if (not isinstance(maps, list) or len(maps) > 32 or not all(map(_preference_text, maps))
                or len(set(maps)) != len(maps)):
            raise SettingsError(f"Invalid Studio {mode} map selection.")
        if mode == "sweep":
            if (not _preference_ai(draft["baseline"]) or not isinstance(draft["values"], str)
                    or len(draft["values"]) > 512):
                raise SettingsError("Invalid Studio sweep opponent or candidate values.")
            continue
        players = draft["players"]
        if (not isinstance(players, list) or len(players) > 16
                or not all(isinstance(player, dict) and player.keys() == {"ai", "faction"}
                           and _preference_ai(player["ai"]) and player["faction"] in TOURNAMENT_FACTIONS
                           for player in players)
                or len({tuple(player["ai"]) for player in players}) != len(players)):
            raise SettingsError("Invalid Studio tournament profile selection.")
    return value


def load_studio_preferences(path: Path) -> dict:
    _check_preferences_path(path)
    if not path.exists():
        return {}
    try:
        with path.open(encoding="utf-8") as source:
            return _studio_preferences(json.load(source))
    except (OSError, ValueError, SettingsError):
        return {}


def _check_preferences_path(path: Path) -> None:
    for candidate in (path.parent, path):
        if candidate.is_symlink() or getattr(candidate, "is_junction", lambda: False)():
            raise SettingsError("Studio preferences paths cannot contain links.")


def save_studio_preferences(path: Path, update: object) -> None:
    data = {**load_studio_preferences(path), **_studio_preferences(update)}
    _save_json(path, data, "Studio preferences")


def _content_valid(content: object) -> bool:
    if not isinstance(content, dict):
        return False
    maps, games, ais, warnings = (content.get(key) for key in ("maps", "games", "ais", "warnings"))
    if (not isinstance(maps, list) or not isinstance(games, list)
            or not isinstance(ais, list) or not isinstance(warnings, list)):
        return False
    if not all(
        isinstance(item, dict) and isinstance(item.get("name"), str) and bool(item["name"])
        and type(item.get("width")) is int and item["width"] >= 0
        and type(item.get("height")) is int and item["height"] >= 0
        for item in maps
    ):
        return False
    if not all(isinstance(value, str) and value for value in games):
        return False
    if not all(isinstance(value, str) for value in warnings):
        return False
    return all(
        isinstance(ai, dict)
        and all(isinstance(ai.get(key), str) and ai[key] for key in ("short_name", "version", "name"))
        and isinstance(ai.get("profiles"), list)
        and all(
            isinstance(profile, dict)
            and all(isinstance(profile.get(key), str) and profile[key] for key in ("key", "name"))
            for profile in ai["profiles"]
        )
        for ai in ais
    )


def load_content_cache(path: Path, data_dir: Path, engine: str) -> dict | None:
    if not path.exists():
        return None
    try:
        with path.open(encoding="utf-8") as source:
            data = json.load(source)
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise SettingsError(f"Cannot read content cache {path}: {error}") from error
    if (not isinstance(data, dict) or data.get("version") != 1
            or not isinstance(data.get("data_dir"), str)
            or os.path.normcase(data["data_dir"]) != os.path.normcase(str(data_dir))
            or not isinstance(data.get("engine"), str) or data["engine"].casefold() != engine.casefold()
            or not _content_valid(data.get("content"))):
        raise SettingsError(f"Invalid content cache {path}; refresh installed content.")
    return data["content"]


def save_content_cache(path: Path, data_dir: Path, engine: str, content: dict) -> None:
    if not _content_valid(content):
        raise SettingsError("Invalid content scan result; it was not cached.")
    _save_json(path, {"version": 1, "data_dir": str(data_dir), "engine": engine, "content": content}, "content cache")
